"""NODE-W5 (владелец 12.11): «Все выходы» — нода выхода деревом, как «Пользователи», её название и теги.

Нода — строка-группа gx-xt--tree: под ней её выходы обычными строками выходов с линией дерева от значка ноды (последний —
углом); по умолчанию свёрнута, раскрытие помнится в браузере (localStorage ``kaskad-exits-nodes-open``, только id нод,
не больше 64; приватное окно — до перезагрузки). Поиск — по названию, тегу и адресу ноды (найденная — со всеми своими
выходами, раскрыта) и по имени и адресу выхода; в режиме стрима то, что похоже на адрес, не ищется. Тег — фильтром:
меньше 10 тегов — кнопками раздела, иначе выпадающим списком. «Свернуть все / Развернуть все» — когда нод больше трёх.
Название и теги меняются в «⋯» ноды (PATCH /api/gw/nodes/<id>; на телефоне — в нижнем листе ноды) и видны в «Ключи и
подписки» и в выборе выхода маршрута. Логика — кусками app.js в node; вид и поведение — в настоящем Chrome на заглушке
панели (tools/k3_nodes_tree_check.mjs, сцены ?nodes=1 и ?nodes=12 из dev-mock-nodes.js)."""
import functools
import json
import os
import re
import shutil
import subprocess
import threading
import unittest

from tests import jsparts
from tests.test_333q_layout import ChromeServer, _Static, chrome_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
CHECK = os.path.join(ROOT, "tools", "k3_nodes_tree_check.mjs")
HAS_NODE = bool(shutil.which("node"))


def read(*parts):
    with open(os.path.join(STATIC, *parts), encoding="utf-8") as f:
        return f.read()


def app_parts(*names):
    """The source of these functions / constants of app.js (tests/jsparts: brackets, strings and regex literals)."""
    app, out = read("app.js"), []
    for name in names:
        try:
            out.append(jsparts.function(app, name))
        except KeyError:
            out.append(jsparts.const(app, name))
    return "\n".join(out) + "\n"


def run_js(case, script):
    r = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    case.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace")[:800])
    return json.loads(r.stdout.decode().strip().splitlines()[-1])


# строки «Все выходы» (normExits): выход без ноды, две ноды — с названием и тегами и без названия
ROWS = r"""
const N1 = { id: "n-0a0a0a0a", name: "Хельсинки", host: "192.0.2.10", tags: ["FI", "Aeza"] };
const N2 = { id: "n-0b0b0b0b", name: "exit.example.com", host: "exit.example.com", tags: ["aeza", "стрим"] };
const ROWS = [{ id: "e-1", name: "Вена", addr: "vienna.example.net:51820", ip: "v4", k: "ok", node: null },
  { id: "e-2", name: "AmneziaWG", addr: "192.0.2.10", ip: "v4", k: "ok", node: N1 },
  { id: "e-3", name: "VLESS", addr: "192.0.2.10", ip: "v4", k: "bad", node: N1 },
  { id: "e-4", name: "AmneziaWG", addr: "198.51.100.7", ip: "v4", k: "ok", node: N2 }];
"""


@unittest.skipUnless(HAS_NODE, "нет node")
class FilterTest(unittest.TestCase):
    def run_filter(self, body):
        src = app_parts("ndNamed", "exIpOk", "exQ", "exHas", "exNodeHit", "exRowHit", "exTagKey", "exTagOn", "exTagList",
                        "exTagNow", "exFiltered", "exHeldShown")
        return run_js(self, r"""
const arr = (v) => (Array.isArray(v) ? v : []), LANG = "ru";
let STREAM = false;
const SM = () => STREAM, KS = { looks: (s) => /\d+\.\d+\.\d+\.\d+|example\.(com|net)/.test(s) };
const hitSafe = (s) => !SM() || !KS.looks(String(s));
const P = { exits: { f: "all", ip: [], q: "", tag: "" } }, EX_F = ["all", "ok", "bad"];
const exRowSt = (r) => ({ k: r.k }), exNameOf = (r) => r.name, countryInfo = () => null;
let HELD = [];
const exHeld = () => HELD;
%s
%s
const ids = () => exFiltered(ROWS).map((r) => r.id);
%s
""" % (ROWS, src, body))

    def test_the_search_finds_a_node_by_its_name_tag_and_address(self):
        out = self.run_filter(r"""
const got = {};
for (const q of ["хельс", "AEZA", "стрим", "192.0.2.10", "vless", "вен", "198.51", "нет такого", "  Хельсинки  "]) { P.exits.q = q; got[q] = ids(); }
STREAM = true;
for (const q of ["192.0.2", "хельс", "example"]) { P.exits.q = q; got["sm " + q] = ids(); }
console.log(JSON.stringify(got));
""")
        self.assertEqual(out, {
            "хельс": ["e-2", "e-3"],                 # the name of the node: all its exits
            "AEZA": ["e-2", "e-3", "e-4"],           # a tag, any case — both nodes
            "стрим": ["e-4"],
            "192.0.2.10": ["e-2", "e-3"],            # the address of the node (and of its exits)
            "vless": ["e-3"],                        # the name of an exit: only that exit of the node
            "вен": ["e-1"],                          # an exit outside the nodes
            "198.51": ["e-4"],                       # the address of an exit
            "нет такого": [],
            "  Хельсинки  ": ["e-2", "e-3"],
            "sm 192.0.2": [],                        # stream mode: what looks like an address is not searched
            "sm хельс": ["e-2", "e-3"],
            "sm example": []})                       # a name that looks like an address (no own name) — neither

    def test_the_tag_filter(self):
        out = self.run_filter(r"""
const got = { list: exTagList(ROWS) };
P.exits.tag = "aeza"; got.aeza = ids();
P.exits.tag = "fi"; got.fi = ids();
P.exits.tag = "fi"; P.exits.q = "vless"; got.fiq = ids(); P.exits.q = "";
P.exits.tag = "fi"; P.exits.f = "ok"; got.fiok = ids(); P.exits.f = "all";
P.exits.tag = "снят"; got.stale = [exTagNow(ROWS), ids().length];        // the tag left all nodes — no filter
P.exits.tag = "";
HELD = [{ id: "n-0c0c0c0c", host: "192.0.2.30", name: "", tags: ["DE"] }];
got.heldList = exTagList(ROWS).map((x) => x.l);
P.exits.tag = "de"; got.heldDe = [ids(), exHeldShown(ROWS).map((n) => n.id)];
P.exits.tag = "fi"; got.heldFi = exHeldShown(ROWS).map((n) => n.id);
P.exits.tag = ""; P.exits.q = "192.0.2.30"; got.heldQ = exHeldShown(ROWS).map((n) => n.id);
P.exits.q = ""; P.exits.f = "ok"; got.heldOk = exHeldShown(ROWS).map((n) => n.id);
console.log(JSON.stringify(got));
""")
        # by the alphabet of the page (LANG ru: Cyrillic first), one per case
        self.assertEqual(out["list"], [{"k": "стрим", "l": "стрим"}, {"k": "aeza", "l": "Aeza"}, {"k": "fi", "l": "FI"}])
        self.assertEqual(out["aeza"], ["e-2", "e-3", "e-4"])
        self.assertEqual(out["fi"], ["e-2", "e-3"])                       # an exit outside the nodes — hidden
        self.assertEqual(out["fiq"], ["e-3"])
        self.assertEqual(out["fiok"], ["e-2"])
        self.assertEqual(out["stale"], ["", 4])
        self.assertEqual(out["heldList"], ["стрим", "Aeza", "DE", "FI"])  # a node being removed — its tags too
        self.assertEqual(out["heldDe"], [[], ["n-0c0c0c0c"]])
        self.assertEqual(out["heldFi"], [])
        self.assertEqual(out["heldQ"], ["n-0c0c0c0c"])
        self.assertEqual(out["heldOk"], [])                               # «Работают» hides it, as before

    def test_stream_mode_shows_no_tag_like_an_address(self):
        """A tag is foreign input like a name: in stream mode one that looks like an address is neither a label, nor a
        button of the filter, nor searched (as the address itself)."""
        out = self.run_filter(r"""
const ndTagsShown = """ + app_parts("ndTagsShown").split("=", 1)[1].strip().rstrip(";") + r""";
N1.tags = ["FI", "192.0.2.99"];
const got = [exTagList(ROWS).map((x) => x.l), ndTagsShown(N1)];
STREAM = true;
got.push(exTagList(ROWS).map((x) => x.l), ndTagsShown(N1));
P.exits.q = "192.0.2.99"; got.push(ids());
console.log(JSON.stringify(got));
""")
        self.assertEqual(out, [["192.0.2.99", "стрим", "aeza", "FI"], ["FI", "192.0.2.99"],
                               ["стрим", "aeza", "FI"], ["FI"], []])

    def test_the_filter_is_remembered_with_the_tag(self):
        src = app_parts("exFilterLoad", "exFilterSave")
        out = run_js(self, r"""
const arr = (v) => (Array.isArray(v) ? v : []), isObj = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
const LS = new Map(), lsGet = (k) => (LS.has(k) ? LS.get(k) : null), lsSet = (k, v) => LS.set(k, v);
const EX_FK = "kaskad-exits-filter", EX_F = ["all", "ok", "bad"];
let P = { exits: {} };
%s
const got = [];
for (const v of [JSON.stringify({ f: "bad", ip: ["v6"], tag: "fi" }), JSON.stringify({ f: "ok", tag: "x".repeat(21) }), JSON.stringify({ tag: 5 }), "{"]) {
  LS.set(EX_FK, v); P = { exits: {} }; exFilterLoad(); got.push([P.exits.f, P.exits.ip, P.exits.tag]);
}
P.exits.tag = "aeza"; exFilterSave(); got.push(JSON.parse(LS.get(EX_FK)));
console.log(JSON.stringify(got));
""" % src)
        self.assertEqual(out, [["bad", ["v6"], "fi"], ["ok", [], ""], ["all", [], ""], ["all", [], ""],
                               {"f": "all", "ip": [], "tag": "aeza"}])


@unittest.skipUnless(HAS_NODE, "нет node")
class OpenStateTest(unittest.TestCase):
    def test_nodes_are_closed_by_default_and_remembered(self):
        src = app_parts("exQ", "EX_NO", "exNodeOpens", "exNodeOpenSave", "exNodeShut", "exNodeOpen", "exNodeOpenSet")
        out = run_js(self, r"""
const arr = (v) => (Array.isArray(v) ? v : []);
const LS = new Map(), lsGet = (k) => (LS.has(k) ? LS.get(k) : null), lsSet = (k, v) => LS.set(k, v);
let P = { exits: {} }, refresh = 0;
const scheduleRefresh = () => { refresh += 1; };
const ndHdrAckId = () => {};                              // NODE-HDR: opening a row acknowledges its failure
%s
const A = "n-0a0a0a0a", B = "n-0b0b0b0b", C = "n-0c0c0c0c";
const got = {};
LS.set("kaskad-exits-nodes-open", JSON.stringify([A, "bad", 5, "<img>", B, "n-0A0A0A0A"]));
got.read = [exNodeOpen(A), exNodeOpen(B), exNodeOpen(C)];
exNodeOpenSet(C, true); exNodeOpenSet(A, false);
got.saved = JSON.parse(LS.get("kaskad-exits-nodes-open"));
P = { exits: {} }; got.reload = [exNodeOpen(A), exNodeOpen(B), exNodeOpen(C)];
// a search: the found are open; closing one keeps the store; a new query opens all again
P.exits.q = "хель"; got.q = [exNodeOpen(A), exNodeOpen(B)];
exNodeOpenSet(A, false); got.qShut = [exNodeOpen(A), exNodeOpen(B), JSON.parse(LS.get("kaskad-exits-nodes-open"))];
P.exits.q = "хельс"; got.q2 = exNodeOpen(A);
P.exits.q = ""; got.back = [exNodeOpen(A), exNodeOpen(B)];
// «Свернуть все»: a list of nodes, the list is built anew (epoch)
const e0 = P.exits.nEpoch || 0; exNodeOpenSet([B, C], false, true);
got.fold = [exNodeOpen(B), exNodeOpen(C), (P.exits.nEpoch || 0) - e0, refresh > 0];
// not more than 64 ids are kept: the latest
P = { exits: {} }; LS.clear();
for (let i = 0; i < 70; i++) exNodeOpenSet("n-" + ("0000000" + i.toString(16)).slice(-8), true);
const kept = JSON.parse(LS.get("kaskad-exits-nodes-open"));
got.max = [kept.length, kept[0], kept[63]];
LS.set("kaskad-exits-nodes-open", "{"); P = { exits: {} }; got.broken = exNodeOpen(A);
console.log(JSON.stringify(got));
""" % src)
        self.assertEqual(out["read"], [True, True, False])                 # foreign values are dropped
        self.assertEqual(out["saved"], ["n-0b0b0b0b", "n-0c0c0c0c"])
        self.assertEqual(out["reload"], [False, True, True])
        self.assertEqual(out["q"], [True, True])
        self.assertEqual(out["qShut"], [False, True, ["n-0b0b0b0b", "n-0c0c0c0c"]])
        self.assertTrue(out["q2"])
        self.assertEqual(out["back"], [False, True])
        self.assertEqual(out["fold"], [False, False, 1, True])
        self.assertEqual(out["max"], [64, "n-00000006", "n-00000045"])
        self.assertFalse(out["broken"])


@unittest.skipUnless(HAS_NODE, "нет node")
class LabelTest(unittest.TestCase):
    def test_the_label_of_a_node(self):
        src = app_parts("ndNamed", "ndShown", "exPickNode")
        out = run_js(self, r"""
let STREAM = false;
const SM = () => STREAM, KS = { looks: (s) => /\d+\.\d+\.\d+\.\d+|example\.com/.test(s) };
const hitSafe = (s) => !SM() || !KS.looks(String(s));
const t = (k, o) => k + (o ? ":" + JSON.stringify(o) : "");
%s
const named = { id: "n-1", name: "Хельсинки", host: "192.0.2.10" }, bare = { id: "n-2", name: "192.0.2.20", host: "192.0.2.20" };
const ip = { id: "n-3", name: "198.51.100.1", host: "exit.example.com" };
const got = [ndShown(named), ndShown(bare), ndNamed(bare), ndShown(ip), exPickNode({ name: "k", node: named }), exPickNode({ name: "k", node: bare }), exPickNode({ name: "k", node: null })];
STREAM = true;
got.push(ndShown(named), ndShown(bare), ndShown(ip), exPickNode({ name: "k", node: named }), exPickNode({ name: "k", node: bare }));
console.log(JSON.stringify(got));
""" % src)
        self.assertEqual(out, ["Хельсинки", "192.0.2.20", "", "198.51.100.1",
                               ' · route.ofNode:{"name":"Хельсинки"}', ' · route.ofNode:{"name":"192.0.2.20"}', "",
                               "Хельсинки", "nd.node", "nd.node",               # stream mode: no address, no name like one
                               ' · route.ofNode:{"name":"Хельсинки"}', ""])

    def test_the_tags_window_sends_a_list(self):
        src = app_parts("ndTags")
        out = run_js(self, r"""
const arr = (v) => (Array.isArray(v) ? v : []), t = (k) => k;
const inp = { value: "", on: {}, addEventListener(k, f) { this.on[k] = f; }, focus() {}, select() {} };
let foot = null, closed = 0, sent = [], fail = null, errs = [];
const U = { input: (o) => { inp.value = o.value; inp.max = o.max; return inp; }, field: (l, i, o) => ({ l, hint: o.hint }), btn: (l, k, fn) => ({ l, fn }) };
const el = () => ({ replaceChildren(...a) { if (a.length) errs.push(a[0]); } });
const openDialog = (o) => ({ title: o.title, close: () => { closed += 1; }, setFoot: (b) => { foot = b; } });
const API = { nodes: { label: async (id, b) => { sent.push([id, b]); if (fail) throw fail; return { ok: true }; } } };
const loads = [], loadAll = (x) => loads.push(x), ndErr = (e) => "err:" + e.message, showError = () => {};
const ndFocusBack = () => {};                                          // round 15 Н-115: focus back on «⋯» (tests/test_round15_ui.py)
%s
(async () => {
  const d = ndTags({ id: "n-0a0a0a0a", tags: ["FI", "Aeza"] });
  const first = inp.value;
  inp.value = " SE, , Aeza ,стрим,";
  await foot[1].fn();
  fail = Object.assign(new Error("Тегов у ноды — не больше 5"), { status: 400 });
  ndTags({ id: "n-0a0a0a0a", tags: [] });
  inp.value = "1,2,3,4,5,6";
  await foot[1].fn();
  console.log(JSON.stringify([d.title, first, inp.max, sent, closed, loads, errs]));
})();
""" % src)
        self.assertEqual(out, ["nd.tagsTitle", "FI, Aeza", 140,
                               [["n-0a0a0a0a", {"tags": ["SE", "Aeza", "стрим"]}], ["n-0a0a0a0a", {"tags": ["1", "2", "3", "4", "5", "6"]}]],
                               1, [["nodes", "exits"]], ["err:Тегов у ноды — не больше 5"]])  # refused — the window stays, the reason under the field

    def test_texts_both_languages(self):
        for lang in ("ru", "en"):
            src = read("i18n-%s.js" % lang)
            for key in ("nd.rename", "nd.renameTitle", "nd.nameAria", "nd.nameReset", "nd.tags", "nd.tagsTitle", "nd.tagsL",
                        "nd.tagsHint", "ex.xt.search", "ex.xt.searchAria", "ex.xt.tagWho", "ex.xt.tagTip", "ex.xt.tagAll",
                        "ex.xt.nodesFold", "ex.xt.nodesOpen", "ex.xt.nothingQ", "ex.xt.nothingQText", "route.ofNode"):
                self.assertRegex(src, r'\n  "%s": "[^"]+",' % re.escape(key), (lang, key))
        self.assertIn('"nd.tagsHint": "До 5 тегов, каждый до 20 знаков — например страна, хостинг, назначение."', read("i18n-ru.js"))
        self.assertIn('"nd.renameTitle": "Exit node name"', read("i18n-en.js"))


@unittest.skipUnless(HAS_NODE and chrome_path(), "нет node или Chrome: дерево нод «Все выходы» не проверено (K3_CHROME=…)")
class ChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        srv = ChromeServer(("127.0.0.1", 0), functools.partial(_Static, directory=STATIC))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            r = subprocess.run(["node", CHECK, "http://127.0.0.1:%d" % srv.server_address[1], chrome_path()],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        finally:
            srv.shutdown()
            srv.server_close()
        if r.returncode:
            raise AssertionError(r.stderr.decode("utf-8", "replace")[-3000:])
        cls.r = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])

    def test_no_errors(self):
        self.assertEqual(self.r["errors"], [])

    def test_the_tree(self):
        t = self.r["tree"]
        self.assertEqual(t["closed"], [1, 0])                            # one node in the pool, collapsed by default
        n = t["open"]
        self.assertTrue(n["isOpen"])
        self.assertEqual(n["up"], "block")                               # the line from the icon of the node
        self.assertEqual(n["exits"], 3)
        self.assertEqual(n["branches"], ["mid", "mid", "end"])           # the last exit — the corner
        self.assertTrue(n["sameRow"])                                    # an exit of the node is an ordinary exit row
        self.assertEqual(n["noTint"], True)                              # no fill of the open group (as «Пользователи»)
        self.assertGreater(n["indent"], 40)                              # the exit starts under the name of the node
        self.assertLess(abs(n["lineX"] - n["iconX"]), 2.5)               # the line goes down from the centre of its icon
        self.assertEqual(t["reload"], True)                              # remembered after the reload
        self.assertEqual(t["name"], "Хельсинки · основная")
        self.assertEqual(t["tags"], ["FI", "Aeza", "стрим"])

    def test_twelve_nodes(self):
        w = self.r["twelve"]
        self.assertEqual(w["nodes"], 12)
        self.assertEqual(w["openAtStart"], 0)
        self.assertEqual(w["fold"], ["Развернуть все", "Свернуть все", 12, "Развернуть все", 0])
        self.assertEqual(w["tagCtl"], "select")                          # 16 tags — the dropdown
        self.assertEqual(w["tagTwo"], "seg")                             # 3 tags (the scene of two nodes) — buttons
        self.assertEqual(w["byTag"], ["Франкфурт · резерв", "Хельсинки · запасная"])
        self.assertEqual(w["search"], {"nodes": ["Хельсинки · основная", "Хельсинки · запасная"], "open": 2, "mark": True})
        self.assertEqual(w["searchTag"], {"nodes": ["Амстердам"], "open": 1})
        self.assertEqual(w["nothing"], "Ничего не найдено")
        self.assertEqual(w["noFoldFor2"], True)                          # 3 nodes or fewer — no «Свернуть все»
        self.assertEqual((w["focusShut"], w["focus"]), (False, True))    # the panel search to an exit of a shut node

    def test_name_and_tags_are_written(self):
        e = self.r["edit"]
        self.assertEqual(e["menu"], ["Переименовать", "Теги", "Доступ и защита ноды", "Проверить IP", "Добавить выход", "Проверить снова", "Удалить ноду"])
        self.assertEqual(e["renamed"], "Стокгольм · запас")
        self.assertEqual(e["tagged"], ["SE", "тест"])
        self.assertEqual(e["refused"], "Тегов у ноды — не больше 5 (указано 6).")
        self.assertEqual(e["keys"], "Стокгольм · запас · 192.0.2.21")     # «Ключи и подписки»: the name, then the address
        self.assertIn("нода «Стокгольм · запас»", e["route"])            # the route exit picker

    def test_the_phone(self):
        p = self.r["phone"]
        self.assertEqual(p["title"], "Хельсинки · основная")
        self.assertEqual(p["chips"], ["FI", "Aeza"])
        self.assertEqual(p["more"], "+1")
        self.assertEqual(p["sheetBtns"], ["Проверить IP", "Добавить выход", "Переименовать", "Теги", "Проверить снова", "Удалить ноду"])
        self.assertEqual(p["search"], 2)                                  # the search finds the nodes on the phone too
        for tab in ("keys", "default", "ru"):                               # other parts: no search field, no "null" text
            self.assertEqual(p["parts"][tab], {"nul": 0, "search": False}, tab)

    def test_h105_one_focus_ring(self):
        """Н-105 (круг 14): the search field of «Все выходы» focused — the ring of the field only (:focus-within); the
        input inside has no outline of its own ([data-hero] :focus-visible drew a second rectangle) — computer and phone."""
        for where, r in (("desktop", self.r["twelve"]["ring"]), ("phone", self.r["phone"]["ring"])):
            self.assertTrue(r["fv"], where)                              # the input is :focus-visible …
            self.assertEqual(r["input"], "none", where)                   # … and draws no outline
            self.assertTrue(r["within"], where)
            self.assertIn(r["field"], ("gx-search-in", "kk-msearch"), where)

    def test_h109_the_delete_window_names_the_node(self):
        """Н-109 (круг 14): «Удалить ноду» of a named node — the name in the title, the address on a line under it."""
        self.assertEqual(self.r["edit"]["del"], ["Удалить ноду выхода «Стокгольм · запас»?", "192.0.2.21", True])

    def test_english(self):
        self.assertEqual(self.r["en"], ["Exit node, tag, address or exit", "Expand all", "All tags", "Helsinki · main"])


if __name__ == "__main__":
    unittest.main()
