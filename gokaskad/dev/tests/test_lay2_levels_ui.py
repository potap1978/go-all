"""LAYOUT-2LEVELS (owner 13.11: «шаблон разъехался… было более лаконично»): the levels of «Выходы › Группы»
(pages/exits-groups.js tiersBlock, real functions through tests/jsparts.py, elements — stubs). A level of one rank (all
its exits «equal») has no rank row and no «Р1» labels: the reason stands muted in the level header after the number of
exits («Поровну» — not repeated: the method says it); the type and place of an exit is one line, the full text in its
title. Variant Б (owner 13.11: «ранг заголовком группы, выходы с отступом под ним»): two ranks and more — each rank is a
group (li.ko-grp: header «Р1» + reason, then its rows in a nested ul.ko-grp__l), the same for «Сняты сторожем · N» and the
other «не участвуют», and for the steps of a Russian group; rows of a one-rank level stay rows of the level list; every
group keeps one row indent (no «ko-nolab»). The compact table (owner 13.11): one column header above all the levels of
a group (not in each level), a «Нода» column (the node's name, else its IPv4; a hand-added key — its server address;
stream mode masks addresses, names stay), no «Уровень» field in the rows (another level — «Перенести в уровень…» in the
row «⋯»), ↑↓ only inside the level. The pixels — tools/k3_layout_check.mjs (egcols)."""

import shutil
import unittest

from tests import jsparts
from tests import test_panel_order as PO
from tests import test_ru_groups_card as RG
from tests.test_ru_groups_card import run, read

HAS_NODE = shutil.which("node") is not None

HELP = r"""
const ONE = { t1: { by: "rtt", queue: true, order: "auto", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: 11, share: 0.5 }, { id: "k3", v: 12, share: 0.5 }]], out: [] } };
const head = (box, tid) => find(box, (x) => x.a && x.a["data-ord-head"] === tid)[0];
const descH = (box, tid) => find(head(box, tid), (x) => cls(x, "gx-desc"))[0].a;
const lines = (box) => find(box, (x) => cls(x, "kk-eg-exit")).map((x) => x.a.class.split(" ").filter((c) => /^ko-(in|in0|end|lab)$/.test(c)).join(" "));
const shown = (box) => find(box, (x) => cls(x, "kk-eg-rk") && !cls(x, "gx-vh")).map((x) => x.a.text);
const tierCls = (box) => find(box, (x) => x.a && x.a["data-ord-sec"]).map((x) => x.a.class);
// вариант Б: что лежит в списке уровня — строка выхода (id), группа {h: заголовок, rows: id её строк, ca: строк «Вернуть»,
// other: чужие узлы во вложенном списке} или класс узла (шапка колонок)
const ghead = (h) => (cls(h, "ko-why") ? h.kids.map((k) => k.a.class + "=" + (k.a.text || "")).join(" | ") : h.a.class + "=" + h.a.text);
const shape = (box, tid) => { const sec = find(box, (x) => x.a && x.a["data-ord-sec"] === tid)[0], ul = find(sec, (x) => cls(x, "kk-eg-exits"))[0];
  return ul.kids.map((li) => (cls(li, "ko-grp") ? { h: ghead(li.kids[0]), n: li.kids.length, ul: li.kids[1].tag + "." + li.kids[1].a.class,
    rows: li.kids[1].kids.filter((r) => r.a["data-ord-row"]).map((r) => r.a["data-ord-row"]), ca: li.kids[1].kids.filter((r) => cls(r, "ge-ca")).length,
    other: li.kids[1].kids.filter((r) => !r.a["data-ord-row"] && !cls(r, "ge-ca")).length }
    : li.a["data-ord-row"] || li.a.class)); };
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
        """The line under the name — the kind, full text in its title; where the exit is (Н-129) — the «Нода» column now,
        not a second time under the name: a long IPv6 of a node without a name — whole in the cell's title."""
        out = run(self.scope(), r"""
K.R = {};
ROWS.k1 = Object.assign({}, ROWS.k1, { name: "AmneziaWG 2.0 · [2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff]:51820", nameShort: "AmneziaWG 2.0", kind: "AmneziaWG 1.5",
  node: { id: "n-1", name: "2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff", host: "2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff" }, addr: "[2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff]:51820" });
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
const box = tiersBlock("main");
const d = find(rowEl(box, "k1"), (x) => x.tag === "button" && x.a.class === "kk-eg-exit__n")[0].kids[1].a;
const nd = find(rowEl(box, "k1"), (x) => cls(x, "ko-node"))[0].a;
console.log(JSON.stringify({ d, nd }));
""")
        self.assertEqual(out["d"]["text"], "AmneziaWG 1.5")
        self.assertEqual(out["d"]["title"], out["d"]["text"])
        self.assertEqual((out["nd"]["text"], out["nd"]["title"], out["nd"]["class"]),
                         ("2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff", "2001:db8:aaaa:bbbb:cccc:dddd:eeee:ffff", "ko-node gx-mono"))

    def test_russian_group_one_indent_for_all_steps_and_groups(self):
        """Variant Б: the rows of every step of every group stand at one indent (the group line lives in it) — no
        «ko-nolab» even for a group of one-key steps (before: its rows jumped to the level grip, other groups did not)."""
        out = run(self.scope(), r"""
form(grp("g-0a0b0c", "ru", [tier("t1", ["k1", "k3"]), tier("t2", ["k4"])])); const a = tierCls(tiersBlock("g-0a0b0c"));
form(grp("g-0a0b0d", "ru", [tier("t1", ["k1"]), tier("t2", ["k4"])])); const b = tierCls(tiersBlock("g-0a0b0d"));
console.log(JSON.stringify({ a, b }));
""")
        self.assertEqual(out["a"], ["kk-eg-tier is-ru"] * 2)
        self.assertEqual(out["b"], ["kk-eg-tier is-ru"] * 2)

    # ── вариант Б (владелец 13.11: «ранг заголовком группы, выходы с отступом под ним») ──────────────────────────────
    def test_ranks_are_groups_a_header_then_their_rows_nested(self):
        """Two ranks and a watchdog-removed exit: the level list holds the column header and three groups — «Р1 · равны…»
        (k1, k3, k4), «Р2 · очередь…» (k2), «Сняты сторожем · 1» (k5 and its «Вернуть» line); every row of a rank is in its
        group's nested list, none in the level list; no row shows a rank label (the header does), the hidden tag stays."""
        out = run(self.scope(), r"""
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
const box = tiersBlock("main");
console.log(JSON.stringify({ t1: shape(box, "t1"), t2: shape(box, "t2"), shown: shown(box), tags: tags(box).slice(0, 5),
  rowCls: find(box, (x) => cls(x, "kk-eg-exit")).map((x) => x.a.class.split(" ").filter((c) => /^ko-/.test(c)).join(" ")) }));
""")
        self.assertEqual(out["t1"], [
            {"h": 'ko-rk=ep.ord.st.active | ko-why__t=ep.ord.rw.rtt{"ms":"30"}', "n": 2, "ul": "ul.ko-grp__l", "rows": ["k1", "k3", "k4"], "ca": 0, "other": 0},
            {"h": 'ko-rk ko-rk--2=ep.ord.st.standby | ko-why__t=ep.ord.rw.queue{"n":1}', "n": 2, "ul": "ul.ko-grp__l", "rows": ["k2"], "ca": 0, "other": 0},
            {"h": 'kk-eg-outh=ep.ord.taken{"n":"1"}', "n": 2, "ul": "ul.ko-grp__l", "rows": ["k5"], "ca": 1, "other": 0}])
        self.assertEqual(out["t2"], ["r2"])                                       # рядов у сервера нет — строки уровня
        self.assertEqual(out["shown"], [])
        self.assertEqual(out["tags"], ["ep.ord.st.active"] * 3 + ["ep.ord.st.standby", "—"])   # экранному диктору — как было
        self.assertEqual(set(out["rowCls"]), {"", "ko-chip"})                    # ни ko-lab, ни линий ko-in в строках

    def test_one_rank_rows_in_the_level_list_out_groups_after_them(self):
        """One rank: no rank header (its reason is in the level header), its rows are rows of the level list itself; the
        exits out of the rank follow as groups in the order of the server — taken by the watchdog, waiting for the first
        check, out (off by hand)."""
        out = run(self.scope(), r"""
ROWS.k5 = Object.assign({}, ROWS.k5, { enabled: false });
form(grp("main", "abroad", [tier("t1", ["k1", "k3", "k4", "k2", "k5"], "best_rtt")]));
LIVE = { main: { active_tier: "t1", ranks: { t1: { by: "rtt", queue: true, order: "auto", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: 11, share: 0.5 }, { id: "k3", v: 12, share: 0.5 }]], out: [{ id: "k5", why: "off" }, { id: "k2", why: "unknown" }, { id: "k4", why: "degraded" }] } } } };
const box = tiersBlock("main");
console.log(JSON.stringify({ t1: shape(box, "t1"), whys: whys(box), d: descH(box, "t1").text }));
""")
        self.assertEqual([x if isinstance(x, str) else (x["h"], x["rows"]) for x in out["t1"]], ["k1", "k3",
            ('kk-eg-outh=ep.ord.taken{"n":"1"}', ["k4"]), ('kk-eg-outh=ep.ord.firstT{"n":"1"}', ["k2"]), ('kk-eg-outh=ep.ord.out{"n":"1"}', ["k5"])])
        self.assertEqual(out["whys"], [])
        self.assertEqual(out["d"], 'ep.exitsN#5 · ep.ord.one.inUse{"n":"2"} · ep.ord.rw.rtt{"ms":"30"}')

    def test_a_rank_without_reason_has_its_badge_as_the_header(self):
        """«По весам» Р2 has no reason words: before, its «Р2» stood in its first row with a tree line; now it is a group
        header of the badge alone (no empty reason span), the rows nested under it like any rank."""
        out = run(self.scope(), r"""
form(grp("main", "abroad", [tier("t1", ["k1", "k3", "k4"], "weights")]));
LIVE = { main: { active_tier: "t1", ranks: { t1: { by: "weights", queue: false, order: "auto", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: null, share: 0.6 }], [{ id: "k3", v: null, share: 0.3 }, { id: "k4", v: null, share: 0.1 }]], out: [] } } } };
const box = tiersBlock("main");
console.log(JSON.stringify({ t1: shape(box, "t1"), shown: shown(box) }));
""")
        self.assertEqual([x if isinstance(x, str) else (x["h"], x["rows"]) for x in out["t1"]], [
            ('ko-rk=ep.ord.st.active | ko-why__t=ep.ord.rw.shares', ["k1"]), ('ko-rk ko-rk--2=ep.ord.st.standby', ["k3", "k4"])])
        self.assertEqual(out["shown"], [])

    def test_manual_order_has_no_groups_the_place_stays_in_the_row(self):
        out = run(self.scope(), r"""
form(grp("main", "abroad", [Object.assign(tier("t1", ["k1", "k3", "k4"], "best_rtt"), { order: "manual" })]));
LIVE = { main: { active_tier: "t1", ranks: { t1: { by: "rtt", queue: true, order: "manual", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: 11, share: 1 }], [{ id: "k3", v: 12, share: 0 }], [{ id: "k4", v: 13, share: 0 }]], out: [] } } } };
const box = tiersBlock("main");
console.log(JSON.stringify({ t1: shape(box, "t1"), shown: shown(box), tier: tierCls(box) }));
""")
        self.assertEqual(out["t1"], ["k1", "k3", "k4"])
        self.assertEqual(out["shown"], ["1", "2", "3"])                          # место в очереди — в строке
        self.assertIn("ko-hasrk", out["tier"][0])

    def test_russian_step_ranks_are_groups_one_key_step_plain(self):
        """A Russian group: a step of two keys with ranks — the same groups as a foreign level; a one-key step — its row
        alone, no header, at the same indent; a key that does not work — «Не участвуют · 1» group."""
        out = run(self.scope(), r"""
form(grp("g-0a0b0c", "ru", [tier("t1", ["k1", "k3", "k5"], "best_rtt"), tier("t2", ["k4"])]));
LIVE = { "g-0a0b0c": { active_tier: "t1", ranks: { t1: { by: "rtt", queue: true, order: "auto", klass: "ok", nodata: false,
  rows: [[{ id: "k1", v: 11, share: 1 }], [{ id: "k3", v: 95, share: 0 }]], out: [{ id: "k5", why: "off" }] },
  t2: { by: "even", queue: false, order: "auto", klass: "ok", nodata: false, rows: [[{ id: "k4", share: 1 }]], out: [] } } } };
const box = tiersBlock("g-0a0b0c");
console.log(JSON.stringify({ t1: shape(box, "t1"), t2: shape(box, "t2") }));
""")
        self.assertEqual([x if isinstance(x, str) else (x["h"], x["rows"]) for x in out["t1"]], [
            ('ko-rk=ep.ord.st.active | ko-why__t=ep.ord.rw.rtt{"ms":"30"}', ["k1"]), ('ko-rk ko-rk--2=ep.ord.st.standby | ko-why__t=ep.ord.rw.queue{"n":1}', ["k3"]),
            ('kk-eg-outh=ep.ord.out{"n":"1"}', ["k5"])])
        self.assertEqual(out["t2"], ["k4"])


# ── компактная таблица уровней (владелец 13.11) ────────────────────────────────────────────────────────────────────────
KS_STUB = r"""globalThis.KaskadStream = { on: false, looks: (s) => /\d{1,3}(\.\d{1,3}){3}|:/.test(String(s)),
  secret: (v, o) => ({ el: { tag: "span", a: { class: "ks-mask", text: "••••••••" }, kids: [] }, eye: { tag: "button", a: { class: "ks-eye", what: o && o.what }, kids: [] } }) };"""
TABLE = r"""
const chWords = (h) => h.kids.map((k) => k.a.text || (k.kids && k.kids[0] && k.kids[0].a ? k.kids[0].a.text : "") || "");
const secs = (box) => find(box, (x) => x.a && x.a["data-ord-sec"]);
const menuOf = (box, id) => find(rowEl(box, id), (x) => x.menu)[0].menu;
const arrows = (box, id) => ["ep.upName", "ep.downName"].map((k) => btnOf(box, k + JSON.stringify({ name: exitName(id) })).disabled);
const nodeOf = (box, id) => { const c = find(rowEl(box, id), (x) => cls(x, "ko-node"))[0]; return c ? c.a.text : null; };
const NODES = { loaded: true, missing: false, data: { nodes: [
  { id: "n-rec", name: "", host: "exit.example.com", addr4: "192.0.2.7", addr6: "2001:db8::7" },
  { id: "n-v6r", name: "", host: "2001:db8:6::1", addr4: "", addr6: "2001:db8:6::1" },
  { id: "n-ren", name: "Швеция", host: "192.0.2.30", addr4: "192.0.2.30", addr6: "" }] } };
const NROWS = {
  a: { id: "a", name: "Хельсинки", node: { id: "n-named", name: "Финляндия", host: "192.0.2.10" }, host: "2001:db8::2", addr: "[2001:db8::2]:2430", ip: "v6" },
  b: { id: "b", name: "AmneziaWG 2.0 · [2001:db8::7]:443", node: { id: "n-rec", name: "exit.example.com", host: "exit.example.com" }, host: "2001:db8::7", addr: "[2001:db8::7]:443", ip: "v6" },
  c: { id: "c", name: "Франкфурт", node: { id: "n-v6", name: "2001:db8:9::3", host: "2001:db8:9::3" }, host: "2001:db8:9::3", addr: "[2001:db8:9::3]:51820", ip: "v6" },
  c2: { id: "c2", name: "Осло", node: { id: "n-v6r", name: "2001:db8:6::1", host: "2001:db8:6::1" }, host: "2001:db8:6::1", addr: "[2001:db8:6::1]:443", ip: "v6" },
  r: { id: "r", name: "Стокгольм", node: { id: "n-ren", name: "192.0.2.30", host: "192.0.2.30" }, host: "192.0.2.30", addr: "192.0.2.30:443", ip: "v4" },
  d: { id: "d", name: "Мой ключ", node: null, source: null, host: "198.51.100.1", addr: "198.51.100.1:443", ip: "v4" },
  e: { id: "e", name: "Ключ v6", node: null, source: null, host: "2001:db8::5", addr: "[2001:db8::5]:443", ip: "v6" },
  f: { id: "f", name: "Из подписки", node: null, source: { sub: "s1", name: "Подписка" }, host: "", addr: "vpn.example.net:443", ip: "name" },
  g: { id: "g", name: "Без адреса", node: null, source: null, host: "", addr: "", ip: null },
  h: { id: "h", name: "Похоже на адрес", node: { id: "n-h", name: "10.0.0.1", host: "203.0.113.5" }, host: "203.0.113.5", addr: "203.0.113.5:443", ip: "v4" } };
"""


def run_real_move(parts, script):
    """The card stub's moveTo is a no-op: here the real one (pages/exits-groups.js) moves the exit."""
    saved = RG.STUB
    RG.STUB = saved.replace("moveTo = () => {}, ", "")
    try:
        return run(parts + [jsparts.function(read("pages/exits-groups.js"), "moveTo")], script)
    finally:
        RG.STUB = saved


@unittest.skipUnless(HAS_NODE, "нет node")
class LevelsTableTest(unittest.TestCase):
    def scope(self):
        return [KS_STUB] + PO.TiersOrderTest.scope(self) + [HELP, TABLE]

    def test_one_column_header_above_all_the_levels(self):
        """One header row for the whole group: a direct child of the levels block, before the first level, none inside
        a level; columns «Выход · Нода · <число> · Устройства» (no «Уровень»). The number's caption is the levels' common
        one, «Отклик · доля» when they differ; a level whose rows show no number (all out) does not decide it; a group
        with no exits has no header. A Russian group: «Ключ · Нода · Состояние · Отклик · Устройства»."""
        out = run(self.scope(), r"""
const T2 = { by: "even", queue: false, order: "auto", klass: "ok", nodata: false, rows: [[{ id: "k2", v: null, share: 1 }]], out: [] };
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt"), tier("t2", ["k2"], "even")]));
LIVE = { main: { active_tier: "t1", ranks: { t1: ONE.t1, t2: T2 } } };
const box = tiersBlock("main");
const top = box.kids.filter((x) => cls(x, "ko-ch")), all = find(box, (x) => cls(x, "ko-ch"));
const at = (p) => box.kids.findIndex(p), chAt = at((x) => cls(x, "ko-ch")), secAt = at((x) => x.a && x.a["data-ord-sec"]);
const inSecs = secs(box).map((s) => find(s, (x) => cls(x, "ko-ch")).length);
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt"), tier("t2", ["k4"], "best_rtt")]));
LIVE = { main: { active_tier: "t1", ranks: { t1: ONE.t1, t2: { by: "rtt", queue: true, order: "auto", klass: "ok", nodata: false, rows: [[{ id: "k4", v: 12, share: 1 }]], out: [] } } } };
const same = chWords(find(tiersBlock("main"), (x) => cls(x, "ko-ch"))[0]);
// уровень 2 — только снятый выход: числа в его строках нет — подпись по уровню 1
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt"), tier("t2", ["k5"], "even")]));
LIVE = { main: { active_tier: "t1", ranks: { t1: ONE.t1, t2: { by: "even", queue: false, order: "auto", klass: "ok", nodata: true, rows: [], out: [{ id: "k5", why: "off" }] } } } };
const outOnly = chWords(find(tiersBlock("main"), (x) => cls(x, "ko-ch"))[0]);
form(grp("main", "abroad", [tier("t1", [], "best_rtt")])); LIVE = { main: { active_tier: "t1", ranks: {} } };
const empty = find(tiersBlock("main"), (x) => cls(x, "ko-ch")).length;
form(grp("g-0a0b0c", "ru", [tier("t1", ["r1", "r2"], "best_rtt"), tier("t2", ["r3"])])); LIVE = { "g-0a0b0c": { active_tier: "t1", ranks: {} } };
const rb = tiersBlock("g-0a0b0c");
console.log(JSON.stringify({ top: top.length, all: all.length, order: chAt >= 0 && chAt < secAt, inSecs, words: chWords(top[0]), same, outOnly, empty,
  ru: find(rb, (x) => cls(x, "ko-ch")).map(chWords), ruTop: rb.kids.filter((x) => cls(x, "ko-ch")).length, cls: [box.a.class, rb.a.class] }));
""")
        self.assertEqual((out["top"], out["all"], out["order"], out["inSecs"]), (1, 1, True, [0, 0]))
        self.assertEqual(out["words"], ["", "ep.ord.col.exit", "ep.ord.col.node", "ep.ord.col.mix", "ep.ord.col.dev"])
        self.assertEqual(out["same"], ["", "ep.ord.col.exit", "ep.ord.col.node", "ep.rtt", "ep.ord.col.dev"])
        self.assertEqual(out["outOnly"], ["", "ep.ord.col.exit", "ep.ord.col.node", "ep.rtt", "ep.ord.col.dev"])
        self.assertEqual(out["empty"], 0)
        self.assertEqual((out["ru"], out["ruTop"]), ([["", "ep.ru.key", "ep.ord.col.node", "ep.chStates", "ep.rtt", "ep.ord.col.dev"]], 1))
        self.assertEqual(out["cls"], ["kk-eg-blk ko-blk", "kk-eg-blk ko-blk ko-ru"])

    def test_no_level_field_in_a_row_arrows_only_inside_the_level(self):
        """The rows have no «Уровень» select (the only selects are the levels' method fields); ↑↓ move inside the level
        only: the first row has no ↑, the last no ↓ (before ↓ took it into the next level), a one-exit level has none;
        the row «⋯» says «Перенести в уровень…» when the group has two levels or more, not with one level."""
        out = run(self.scope(), r"""
SELECTS.length = 0;
form(home()); LIVE = { main: { active_tier: "t1", ranks: RANKS } };
const box = tiersBlock("main");
const sel = SELECTS.map((s) => s.o.aria);
const arr = { k1: arrows(box, "k1"), k3: arrows(box, "k3"), k5: arrows(box, "k5"), r2: arrows(box, "r2") };
const menu = menuOf(box, "k1").map((x) => x.label);
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt")])); LIVE = { main: { active_tier: "t1", ranks: { t1: ONE.t1 } } };
const one = menuOf(tiersBlock("main"), "k1").map((x) => x.label);
console.log(JSON.stringify({ sel, arr, menu, one }));
""")
        self.assertEqual(out["sel"], ['ep.methodName{"n":"ep.tierN{\\"n\\":1}"}', 'ep.methodName{"n":"ep.tierN{\\"n\\":2}"}'])
        self.assertEqual(out["arr"], {"k1": [True, False], "k3": [False, False], "k5": [False, True], "r2": [True, True]})
        self.assertEqual(out["menu"], ["ep.details", "ep.editExit", "ep.tierMove", "ep.moveTo", "ep.removeFrom"])
        self.assertEqual(out["one"], ["ep.details", "ep.editExit", "ep.tierMove", "ep.moveTo", "ep.removeFrom"])

    def test_move_to_a_level_from_the_row_menu(self):
        """«Перенести в уровень…»: the levels of the group as a list, the current one disabled «сейчас здесь»; «Перенести»
        is off until a level is picked; picking level 2 and «Перенести» puts the exit last in level 2, edits the draft
        (before «Сохранить»), closes the window. Keyboard: the menu item and the list are buttons."""
        out = run_real_move(self.scope(), r"""
const DIALOGS = [];
U.radio = (items, o) => ({ radio: true, aria: o.aria, children: items.map((it) => ({ it, a: {}, on: {}, addEventListener(ev, fn) { this.on[ev] = fn; }, setAttribute(k, v) { this.a[k] = v; } })) });
K.openDialog = (o) => { const d = { o, closed: 0, close() { this.closed++; }, setFoot(f) { this.foot = f; } }; DIALOGS.push(d); return d; };
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt"), Object.assign(tier("t2", ["k2"], "even"), { name: "Резерв" })]));
LIVE = { main: { active_tier: "t1", ranks: { t1: ONE.t1 } } };
menuOf(tiersBlock("main"), "k1").find((x) => x.label === "ep.tierMove").on();
const d = DIALOGS[0], list = d.o.blocks[0], go = d.foot[1];
const items = list.children.map((b) => [b.it.title, b.it.desc, !!b.it.dis]);
// U.btn with dis:true skips click registration. Check the actual disabled state separately.
const bound = !go.o.dis && typeof go.fn === "function";
const off0 = go.disabled === true;
list.children[0].on.click(); const stillOff = go.disabled === true;
list.children[1].on.click(); const checked = list.children.map((b) => b.a["aria-checked"]);
go.fn();
const res = { title: d.o.title, aria: list.aria, items, bound, off0, stillOff, checked, on: go.disabled, closed: d.closed,
  tiers: forms.main.draft.tiers.map((x) => x.exits), base: forms.main.base.tiers.map((x) => x.exits), edits: EDITS.filter((e) => e[0] === "edited").length };
// окно открыто, а черновик перечитали (409): уровни в другом порядке — выход идёт в выбранный уровень по id, не по месту
const pick = (id, i) => { menuOf(tiersBlock("main"), id).find((x) => x.label === "ep.tierMove").on(); const dd = DIALOGS[DIALOGS.length - 1];
  dd.o.blocks[0].children[i].on.click(); return dd; };
let dd = pick("k3", 1);
forms.main.draft = Object.assign(copy(forms.main.draft), { tiers: copy(forms.main.draft.tiers).reverse() });
dd.foot[1].fn();
res.reread = forms.main.draft.tiers.map((x) => x.id + ":" + x.exits.join(","));
// выход тем временем убрали из группы — назад его окно не возвращает, только закрывается
dd = pick("k2", 1);
forms.main.draft.tiers.forEach((x) => { x.exits = x.exits.filter((e) => e !== "k2"); });
dd.foot[1].fn();
res.gone = [forms.main.draft.tiers.map((x) => x.id + ":" + x.exits.join(",")), dd.closed];
console.log(JSON.stringify(res));
""")
        self.assertEqual(out["title"], 'ep.tierMoveTitle{"name":"Ключ 1"}')
        self.assertEqual(out["aria"], "ep.tierMove")
        self.assertEqual(out["items"], [['ep.tierN{"n":1}', "ep.tierMoveHere", True], ['ep.tierHead{"n":2,"name":"Резерв"}', "ep.exitsN#1", False], ["ep.tierMoveNew", "ep.tierMoveNewD", False]])
        self.assertTrue(out["bound"])
        self.assertEqual((out["off0"], out["stillOff"]), (True, True))     # текущий уровень не выбирается
        self.assertEqual(out["checked"], ["false", "true", "false"])
        self.assertEqual((out["on"], out["closed"]), (False, 1))
        self.assertEqual(out["tiers"], [["k3"], ["k2", "k1"]])
        self.assertEqual(out["base"], [["k1", "k3"], ["k2"]])                  # до «Сохранить» — только правка
        self.assertEqual(out["edits"], 1)
        # выбран уровень 2 (t2); после перечитывания он — первым: выход — в t2 (по месту ушёл бы в t1, где он и был)
        self.assertEqual(out["reread"], ["t2:k2,k1,k3", "t1:"])
        self.assertEqual(out["gone"], [["t2:k1,k3", "t1:"], 1])

    def test_the_node_column(self):
        """«Нода»: a named node — its name (also renamed in the nodes list); a node without a name — its IPv4 from the
        nodes list (not the exit's IPv6 address), else the node's address (IPv6 only when there is no v4); a key added by
        hand or from a subscription — the server address of the key (host part, no port); nothing known — «—». Addresses
        mono, full value in the title. Stream mode: names stay, addresses (and a name that looks like one) — the mask
        with the eye (KS.secret), no address in the cell, no title."""
        out = run(self.scope(), r"""
K.R = { nodes: NODES };
const ids = ["a", "b", "c", "c2", "r", "d", "e", "f", "g", "h"];
const cell = (id) => { const c = nodeCell(NROWS[id]); return { text: c.a.text, title: c.a.title, cls: c.a.class, kids: c.kids.map((k) => k.a.class) }; };
const plain = ids.map(cell);
window.KaskadStream.on = true;
const sm = ids.map(cell), smRaw = JSON.stringify(ids.map((id) => nodeCell(NROWS[id])));
window.KaskadStream.on = false;
// в строке уровня — колонкой; под именем выхода ноды с автоименем («AmneziaWG 3.1») — пусто: тип и есть имя, а где он
// (Н-129) — в колонке
Object.assign(ROWS, { k1: Object.assign({}, ROWS.k1, NROWS.c, { id: "k1", name: "AmneziaWG 3.1 · [2001:db8:9::3]:51820", nameShort: "AmneziaWG 3.1", kind: "AmneziaWG 3.1" }),
  k3: Object.assign({}, ROWS.k3, NROWS.d, { id: "k3" }) });
form(grp("main", "abroad", [tier("t1", ["k1", "k3"], "best_rtt")])); LIVE = { main: { active_tier: "t1", ranks: { t1: ONE.t1 } } };
const box = tiersBlock("main");
console.log(JSON.stringify({ plain, sm, smRaw, row: [nodeOf(box, "k1"), nodeOf(box, "k3")], desc: descOf(box, "k1") }));
""")
        P = out["plain"]
        self.assertEqual([x["text"] for x in P], ["Финляндия", "192.0.2.7", "2001:db8:9::3", "2001:db8:6::1", "Швеция", "198.51.100.1",
                                                  "2001:db8::5", "vpn.example.net", "—", "10.0.0.1"])
        self.assertEqual([x.get("title") for x in P], ["Финляндия", "192.0.2.7", "2001:db8:9::3", "2001:db8:6::1", "Швеция", "198.51.100.1",
                                                       "2001:db8::5", "vpn.example.net", None, "10.0.0.1"])
        self.assertEqual([x["cls"] for x in P], ["ko-node", "ko-node gx-mono", "ko-node gx-mono", "ko-node gx-mono", "ko-node", "ko-node gx-mono",
                                                 "ko-node gx-mono", "ko-node gx-mono", "ko-node is-none", "ko-node"])
        S = out["sm"]
        self.assertEqual([x.get("text") for x in S], ["Финляндия", None, None, None, "Швеция", None, None, None, "—", None])
        self.assertEqual([x["kids"] for x in S], [[], ["ks-mask", "ks-eye"], ["ks-mask", "ks-eye"], ["ks-mask", "ks-eye"], [], ["ks-mask", "ks-eye"],
                                                  ["ks-mask", "ks-eye"], ["ks-mask", "ks-eye"], [], ["ks-mask", "ks-eye"]])
        for raw in ("192.0.2.7", "2001:db8", "198.51.100.1", "vpn.example.net", "10.0.0.1"):
            self.assertNotIn(raw, out["smRaw"])
        self.assertEqual(out["row"], ["2001:db8:9::3", "198.51.100.1"])
        self.assertEqual(out["desc"], "")                                       # было: «[2001:db8:9::3]:51820» под именем


if __name__ == "__main__":
    unittest.main()
