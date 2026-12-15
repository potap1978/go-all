"""Stand round 15 (k3/stand/logs/T-exit-node-key-2026-11-11.md, «Round 15»): the findings of the panel, the wizard and the
node window — the real pieces of the scripts (tests/jsparts) run in node with the components stubbed, and the server's
side of the names (flow.exit_where, purged_pub). The server findings Н-118, Н-121, Н-122 — tests/test_r15_server.py.

Н-111 a node with exits not checked yet is «проверяются» (neutral), not a green «работают 3 из 4»
Н-112 the exits of a node are «Продукт · адрес» from the start, never the inner «k-<iid8>-awg2-v4»
Н-113 the domain hint is a requirement, not a checked fact
Н-114 «Добавить выход» with nothing to add says why
Н-115 bundle: EN «working» once; focus back on «⋯»; the rename window; the route option of a node's exit; «Было:
      Выход удалён» instead of a raw id; the subtitle of «Добавить выход ноды»; an exit row being deleted says so
Н-116 the stale «выход удалён» chip and its reason without «через»
Н-117 «Взять выходы с установленного» says «подключаем», and is chosen first when a product is already there
Н-119 the counters over the list wait while a press holds the list — in Chrome: tests/test_335_hold (exits-seg-press)
Н-120 a question in place does not close by itself while the pointer is over it (Chrome: test_335_hold exits-hover)
Н-123 the end of «Удалить всё с ноды» names the node; the rows of its exits have the pool's names meanwhile
Н-125 390 «Все выходы»: one search field (the list's), the panel's search — an icon
Н-126 one EN name of the mode «Россия напрямую»
Н-127 after a change of the language the page comes back to «Язык»"""

import glob
import json
import os
import re
import shutil
import unittest
from unittest import mock

from tests import jsparts
from tests.test_r14_nodes_ui import APP_STUBS, WIN_STUBS, app_parts, i18n, read, run_node, win_parts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))
APP_T = 'const t = (k, v) => k + (v ? JSON.stringify(v) : "");\n'
assert APP_T in APP_STUBS


def dict_t(*rels):
    """``t`` of the real dictionaries (later files over earlier ones), placeholders filled."""
    d = {}
    for rel in rels:
        d.update(i18n(rel))
    return ("const DICT = %s;\nconst t = (k, v) => String(k in DICT ? DICT[k] : k).replace(/\\{(\\w+)\\}/g, "
            "(m, x) => (v && v[x] !== undefined ? String(v[x]) : m));\n" % json.dumps(d, ensure_ascii=False))


@unittest.skipUnless(HAS_NODE, "no node")
class StaleMarkTest(unittest.TestCase):

    def run_lang(self, *rels):
        return run_node(dict_t(*rels) + """
const S = { liveOk: true }, DASH = "—";
const routeGroups = () => [{ id: "main", label: "Основная" }];
const routeGroupLabel = (g) => (g ? g.label : "");
const fmtTs = () => "12:00";
%s
const dev = { enabled: true, net: { group: "main", missing: true, step: "exit", since: 1 } };
const fresh = netMarks(dev, true)[0];
S.liveOk = false;
const stale = netMarks(dev, true)[0];
console.log(JSON.stringify({ fresh: [fresh.rowS, fresh.why], stale: [stale.rowS, stale.why] }));
""" % jsparts.function(read("app.js"), "netMarks"))

    def test_h116_the_stale_mark_names_the_exit_and_claims_no_way(self):
        """Н-116: stale data of the collector — the chip at the name says «выход удалён» (not «удалён»: «u15a • удалён»
        read as «the user is deleted»), and its reason has no «через группу» (where the traffic goes is not known)."""
        ru = self.run_lang("i18n-ru.js")
        self.assertEqual(ru["stale"][0], "выход удалён")
        self.assertNotIn("через", ru["stale"][1])
        self.assertIn("удалён", ru["stale"][1])
        self.assertEqual(ru["fresh"], ["через «Основная»", "Выбранный выход удалён — идёт через группу «Основная». Выберите другой маршрут."])
        en = self.run_lang("i18n-ru.js", "i18n-en.js")
        self.assertEqual(en["stale"][0], "exit deleted")
        self.assertNotIn("through", en["stale"][1])


@unittest.skipUnless(HAS_NODE, "no node")
class CheckingRowsTest(unittest.TestCase):

    def test_h111_the_wizard_row_of_exits_partly_checked_is_neutral(self):
        """Н-111: 3 of 4 exits work, the 4th not checked yet — «работают 3 из 4, остальные проверяются», neutral (wait),
        not the green «работают 3 из 4»; the 4th found dead — «работают 3 из 4» as before."""
        src = read("setup/setup.js")
        out = run_node(dict_t("setup/setup-i18n-ru.js") + """
const arr = (v) => (Array.isArray(v) ? v : []);
const tn = (k, n) => t(k).split("|")[0].replace("{n}", n);
const NODE_API = {}, reload = () => {}, toast = () => {}, openNodeWin = () => {};
%s
const node = { id: "n-1", host: "192.0.2.44", state: "ready", running: false, halted: false, products: [],
  exits: [1, 2, 3, 4].map((i) => ({ id: "e" + i, name: "k-1-awg2-v" + i, where: "AmneziaWG 2.0 · 192.0.2.44:44" + i })) };
const pool = (h) => ({ exits: [1, 2, 3].map((i) => ({ id: "e" + i, name: "AmneziaWG 2.0 · 192.0.2.44:44" + i, usable: true, health: "ok" })).concat([Object.assign({ id: "e4", name: "AmneziaWG 2.0 · 192.0.2.44:444", usable: false }, h)]) });
const row = (h) => { const r = nodeUxRow(node, pool(h)); return [r.status, r.statusText]; };
console.log(JSON.stringify({ checking: row({ health: "unknown" }), dead: row({ health: "off" }) }));
""" % "\n".join([jsparts.const(src, "ND_GOING"), jsparts.const(src, "nodeBad"), jsparts.function(src, "nodeUxRow")]))
        self.assertEqual(out["checking"], ["wait", "работают 3 из 4, остальные проверяются"])
        self.assertEqual(out["dead"], ["ok", "работают 3 из 4"])

    def test_h111_the_panel_node_row_is_neutral_too(self):
        """Н-111 (the same in «Все выходы», 15.3: «1 из 2» with a yellow dot for 6 s): the rest only not checked — no
        «warn» dot, the full text says they are being checked; one dead — «warn» as before."""
        out = run_node(dict_t("i18n-ru.js") + """
const fmtInt = (n) => String(n);
const exitOwn = () => true, exitGwOff = () => false;
%s
const r = (state) => ({ id: "x", enabled: true, state, hasPolicy: false });
console.log(JSON.stringify({ chk: exNodeSt([r("alive"), r("unknown")]), dead: exNodeSt([r("alive"), r("dead")]), all: exNodeSt([r("alive")]) }));
""" % app_parts(("f", "exRowSt"), ("f", "exNodeSt")))
        self.assertEqual((out["chk"]["dot"], out["chk"]["w"], out["chk"]["full"]), ("", "1 из 2", "работают 1 из 2, остальные проверяются"))
        self.assertEqual((out["dead"]["dot"], out["dead"]["full"]), ("warn", "работают 1 из 2"))
        self.assertEqual(out["all"]["dot"], "on")


class ExitNamesServerTest(unittest.TestCase):

    def test_h112_exit_where_is_the_pool_name(self):
        from kaskad.gw.nodes import flow
        self.assertEqual(flow.exit_where({"kind": "awg", "line": "2.0", "host": "192.0.2.10", "port": 443}), "AmneziaWG 2.0 · 192.0.2.10:443")
        self.assertEqual(flow.exit_where({"kind": "vless", "host": "2001:db8::1", "port": 443}), "VLESS · [2001:db8::1]:443")
        self.assertEqual(flow.exit_where({"kind": "awg", "line": "9.9", "host": "192.0.2.10"}), "AmneziaWG · 192.0.2.10")   # an old record
        odd = flow.exit_where({"kind": "awg", "host": "a\x1b[31m<script>x", "port": True})                   # foreign input
        self.assertTrue(odd.startswith("AmneziaWG · a"), odd)
        self.assertFalse(set(odd) & {"<", ">", "\x1b"}, odd)

    def test_h112_the_record_has_the_name_from_the_start(self):
        """Н-112, Н-123: the node's record names each exit by the pool's name from the moment it is made (the coming id
        is written with it), and the list gives it — the panel and the wizard never fall back to «k-…-v4»."""
        from tests.test_nodes_flow import FlowCase
        from kaskad.gw.nodes import flow, store
        from tests import nodes_world as nw

        class Case(FlowCase):
            def runTest(self):
                hooks, seen = flow.HOOKS, []
                real = hooks.exit_add

                def spy(text, group):
                    n = [x for x in store.load()["nodes"]][0]
                    seen.append([e.get("where") for e in n["exits"]])
                    return real(text, group)
                with mock.patch.object(hooks, "exit_add", spy):
                    res, _ui = self.add(families=[4, 6])
                n = self.node(res["node"])
                # owner 17.11: a new node is installed with AmneziaWG 3.1 — its exits are named so from the start
                wh = ["AmneziaWG 3.1 · %s:443" % nw.ADDR4 if hasattr(nw, "ADDR4") else None, "AmneziaWG 3.1 · [%s]:443" % nw.ADDR6]
                self.assertEqual(seen[0][-1:], [e["where"] for e in n["exits"]][:1])           # named before the pool add
                self.assertTrue(all(re.match(r"^AmneziaWG 3\.1 · ", e["where"]) for e in n["exits"]), n["exits"])
                self.assertEqual(n["exits"][1]["where"], wh[1])
                pub = flow.public(n, {})
                self.assertEqual([e["where"] for e in pub["exits"]], [e["where"] for e in n["exits"]])
                old = dict(n, exits=[{"name": "k-1-vless-v4", "id": "e-1", "family": 4, "kind": "vless"}])
                self.assertEqual(flow.public(old, {})["exits"][0]["where"], "VLESS · " + n["addr4"])   # a record of 3.3.7.20
        c = Case()
        c.setUp()
        try:
            c.runTest()
        finally:
            c.doCleanups()

    def test_h123_the_panel_end_of_a_purge_has_no_address(self):
        """Н-123: the panel's window names the node in its title (and the address under it, none in the stream mode) —
        the first line of the end has no address; the CLI's words keep it."""
        from kaskad.gw.nodes import flow
        from kaskad.i18n import use_lang
        note = {"id": "n-0000000a", "host": "192.0.2.10", "products": ["goamnezia"], "kept": []}
        with use_lang("ru"):
            self.assertNotIn("192.0.2.10", flow.purged_pub(note)["lines"][0])
            self.assertIn("192.0.2.10", flow.purge_lines(note)[0])
            self.assertTrue(flow.purged_pub(note)["lines"][0].startswith("Удалено: goAmnezia Pro"))
        with use_lang("en"):
            self.assertTrue(flow.purged_pub(note)["lines"][0].startswith("Removed: goAmnezia Pro"))


@unittest.skipUnless(HAS_NODE, "no node")
class ExitNamesClientTest(unittest.TestCase):

    def test_h123_a_node_exit_without_a_pool_row_has_its_pool_name(self):
        """Н-123: «Удалить всё с ноды» takes the pool rows away first — the node's window listed its exits by «k-…-v4»;
        now by the name the pool gave them (where)."""
        out = run_node(APP_STUBS + app_parts(("c", "ND_DELETING"), ("c", "ndDeleting"), ("c", "ndLabelable"), ("c", "ndWord"),
                                             ("c", "ndWhy"), ("c", "ndCanProbe"), ("c", "ND_COMPAT_HEALED"), ("f", "ndSub")) + """
const U = { al: () => ({}), p: (x) => ({ p: x }), list: (items) => ({ list: items }), chip: (x) => x, kv: () => ({}), btn: () => null, btns: () => ({}) };
const ndLive = () => ({ rows: [null] }), ndBad = () => false, exRowSt = () => ({}), exNameOf = (r) => r.name, exTypeText = () => "", exIpWord = () => "", ndCanAdd = () => false;
const n = { id: "n-1", state: "purging", running: true, exits: [{ id: "e-1", name: "k-e5e86dda-awg2-v4", where: "AmneziaWG 2.0 · 192.0.2.10:443" }], left: [], kept: [], reachText: "" };
const rows = () => ndSub(n).find((x) => x && x.list).list.map((x) => [x.title, x.meta]);
const a = rows();
SM_ON = true;
console.log(JSON.stringify([a, rows()]));
""")
        self.assertEqual(out, [[["AmneziaWG 2.0", "192.0.2.10:443"]], [["AmneziaWG 2.0", ""]]])     # the stream mode: no address

    def test_h112_the_window_and_the_wizard_use_the_pool_name(self):
        out = run_node(WIN_STUBS + win_parts() + """
ROWS = [];
const node = { id: "n-1", step: "exits", exits: [{ id: "e1", name: "k-1-vless-v4", where: "VLESS · 192.0.2.10:443" }], products: [] };
console.log(JSON.stringify(exitsOf(node).map((x) => x.name)));
""")
        self.assertEqual(out, ["VLESS · 192.0.2.10:443"])
        src = read("setup/setup.js")
        out = run_node("""
const arr = (v) => (Array.isArray(v) ? v : []);
const t = (k, v) => k, tn = (k, n) => k;
const NODE_API = {}, reload = () => {}, toast = () => {}, openNodeWin = () => {};
%s
const node = { id: "n-1", host: "192.0.2.44", state: "binding", running: true, halted: false, products: [], ring: { stage: 4 },
  exits: [{ id: "e1", name: "k-1-vless-v4", where: "VLESS · 192.0.2.44:443" }] };
console.log(JSON.stringify(nodeUxRow(node, { exits: [] }).host));
""" % "\n".join([jsparts.const(src, "ND_GOING"), jsparts.const(src, "nodeBad"), jsparts.function(src, "nodeUxRow")]))
        self.assertEqual(out, "VLESS · 192.0.2.44:443")

    def test_h123_the_end_window_names_the_node(self):
        """Н-123: «Установка Kaskad снята с ноды выхода «Хельсинки»», the address under it; in the stream mode — no
        address; a node without a name — its address in the title. REV-RC-33721 N6: in the stream mode a node without
        a safe name (none, or one that looks like an address) — the title without a name, not «…«Нода выхода»»."""
        out = run_node(APP_STUBS.replace(APP_T, "") + dict_t("i18n-ru.js") + app_parts(("c", "ndPurgeOf"), ("f", "ndPurgedNotice"), ("c", "ndNamed"), ("c", "ndShown")) + """
const said = [];
const noticeDialog = (o) => said.push([o.title, o.sub]);
const end = { lines: ["Удалено: goAmnezia Pro …"], kept: 0 };
ndPurgedNotice(ndPurgeOf({ host: "192.0.2.10", name: "Хельсинки" }), end);
ndPurgedNotice({ host: "192.0.2.11", name: "" }, end);
ndPurgedNotice("192.0.2.12", end);                                      // a value of an older tab: the address
SM_ON = true;
ndPurgedNotice({ host: "192.0.2.10", name: "Хельсинки" }, end);
ndPurgedNotice({ host: "192.0.2.10", name: "192.0.2.10" }, end);
ndPurgedNotice({ host: "192.0.2.10", name: "" }, end);
ndPurgedNotice({ host: "192.0.2.10", name: "192.0.2.77" }, end);           // a name that looks like an address
console.log(JSON.stringify(said));
""")
        self.assertEqual(out, [["Установка goKaskad K-3 снята с ноды выхода «Хельсинки»", "192.0.2.10"],
                               ["Установка goKaskad K-3 снята с ноды выхода «192.0.2.11»", None],
                               ["Установка goKaskad K-3 снята с ноды выхода «192.0.2.12»", None],
                               ["Установка goKaskad K-3 снята с ноды выхода «Хельсинки»", None],
                               ["Установка goKaskad K-3 снята с ноды выхода", None],
                               ["Установка goKaskad K-3 снята с ноды выхода", None],
                               ["Установка goKaskad K-3 снята с ноды выхода", None]])
        self.assertEqual((i18n("i18n-ru.js")["nd.purgedT0"], i18n("i18n-en.js")["nd.purgedT0"]),
                         ("Установка goKaskad K-3 снята с ноды выхода", "goKaskad K-3’s installation removed from the exit node"))


@unittest.skipUnless(HAS_NODE, "no node")
class NodeWindowWordsTest(unittest.TestCase):

    def test_h113_the_domain_hint_is_a_requirement(self):
        self.assertEqual(i18n("pages/nodes-i18n-ru.js")["nw.domainHint"], "Запись A домена должна вести на эту ноду выхода")
        self.assertEqual(i18n("pages/nodes-i18n-en.js")["nw.domainHint"], "The domain’s A record must point to this exit node")

    def test_p2_what_stayed_reads_as_words(self):
        """REV-RC-33721 P2: «После отката осталось» of the node window showed the words of W_LEFT as they are
        («pkg:docker.io, image-used:x»); now by kind, RU and EN, as the end of «Удалить всё с ноды»; a word of an
        unknown kind (or «constructor:x» — no kind of the object's own) — as it is; ndSub says it so."""
        src = read("app.js")
        self.assertIn('{ k: t("nd.kept"), v: ndKeptText(n.kept) }', jsparts.function(src, "ndSub"))
        kept = ["pkg:docker.io", "pkg:nginx", "image:old/x", "image-used:amneziavpn/amneziawg-go", "image-failed:a2",
                "dir:/opt/x", "file:/etc/y", "odd thing", "constructor:x", "image-used:"]
        got = {}
        for lang in ("ru", "en"):
            got[lang] = run_node(dict_t("i18n-%s.js" % lang) + app_parts(("c", "ND_KEPT_KINDS"), ("f", "ndKeptText")) + """
console.log(JSON.stringify([ndKeptText(%s), ndKeptText([])]));
""" % json.dumps(kept))
        self.assertEqual(got["ru"], ["пакеты docker.io, nginx; образы Docker old/x; образы Docker amneziavpn/amneziawg-go "
                                     "(заняты контейнером на ноде); образы Docker a2 (удалить не удалось); папки /opt/x; "
                                     "файлы /etc/y; odd thing; constructor:x; image-used:", ""])
        self.assertEqual(got["en"], ["packages docker.io, nginx; Docker images old/x; Docker images amneziavpn/amneziawg-go "
                                     "(in use by a container on the exit node); Docker images a2 (could not be removed); "
                                     "folders /opt/x; files /etc/y; odd thing; constructor:x; image-used:", ""])

    def test_h117_take_says_connecting_and_is_chosen_first(self):
        """Н-117: the window of «Взять выходы» while it runs — «Подключаем 2 выхода», «подключение продолжится», step 3
        «Подключение выходов» (it installs nothing); a node with goVLESS installed opens with the take chosen even when
        the default choice was goAmnezia Pro."""
        out = run_node(WIN_STUBS + win_parts() + """
ROWS = [];
const node = (step) => ({ id: "n-1", step, exits: [{ id: "e1", name: "a" }, { id: "e2", name: "b" }], products: [] });
const W = (take, n, byNode) => ({ st: { step: "started", facts: {} }, node: n, byNode, choice: { take, products: ["govless"], families: null }, at: Date.now(), d: { close() {} }, err: "" });
const s3 = (w) => { const body = []; step3(w, body); return [body[0].lab, body.filter((x) => x && x.p).map((x) => x.p).pop(), takingOf(w)]; };
const facts = { products: { govless: "1.5.0" } };
const W2 = { st: { step: "what", phase: "what", facts }, more: false, err: "",
  choice: { products: ["goamnezia"], take: null, ga_mode: "lite", gv_mode: "pro", domain: "", families: null, group: "", shield: { scan: true, vk: true }, addr6: "", accept_terms: false } };
step2(W2, []);
console.log(JSON.stringify({ take: s3(W(true, node("take"))), byNode: s3(W(null, node("take"), true)), inst: s3(W(false, node("exits"))), pre: [W2.choice.take, W2.choice.products] }));
""")
        self.assertEqual(out["take"], ["nw.taking:2", "nw.canCloseTake", True])
        self.assertEqual(out["byNode"], ["nw.taking:2", "nw.canCloseTake", True])
        self.assertEqual(out["inst"], ["nw.going:2", "nw.canClose", False])
        self.assertEqual(out["pre"], [True, ["govless"]])
        for lang, want in (("ru", ("Подключаем {n} выход", "подключение продолжится")), ("en", ("Connecting {n} exit", "the connection goes on"))):
            d = i18n("pages/nodes-i18n-%s.js" % lang)
            self.assertTrue(d["nw.taking"].startswith(want[0]), d["nw.taking"])
            self.assertIn(want[1], d["nw.canCloseTake"])
            self.assertTrue(d["nw.s3take"])


@unittest.skipUnless(HAS_NODE, "no node")
class AddExitWindowTest(unittest.TestCase):

    def run_add(self, caps, node, sm=False):
        return run_node(APP_STUBS + app_parts(("c", "ND_XDEL"), ("f", "ndExitAdd"), ("c", "ndNamed"), ("c", "ndShown")) + """
SM_ON = %s;
const API = { nodes: { caps: () => Promise.resolve(%s) } };
const shown = [];
const U = { p: (x) => ({ p: x }), btn: () => ({ setAttribute() {} }), radio: (items) => ({ radio: items.map((x) => [x.title, !!x.dis]) }), al: (k, x) => ({ al: [k, x] }) };
const ndErr = () => ({}), toast = () => {}, loadAll = () => {}, ndTitle = (x) => ({ goamnezia: "goAmnezia Pro", govless: "goVLESS" })[x] || x;
let sub = null, body = [];
const openDialog = (o) => { sub = o.sub; return { box: { isConnected: true }, body: { replaceChildren: (...k) => { body = k; } }, setFoot() {}, close() {} }; };
(async () => {
  await ndExitAdd(%s);
  await new Promise((r) => setTimeout(r, 20));
  console.log(JSON.stringify({ sub, al: body.filter((x) => x && x.al).map((x) => x.al) }));
})();
""" % ("true" if sm else "false", json.dumps(caps), json.dumps(node)))

    def test_h114_nothing_to_add_says_why(self):
        """Н-114: every address of goAmnezia Pro has its exit — one line why (and what to do), not only grey choices."""
        full = {"products": [{"id": "goamnezia", "version": "1.0.14", "can": True, "profiles": ["awg2"]}],
                "addrs": [{"family": 4, "addr": "192.0.2.10", "have": {"goamnezia:awg2": True}},
                          {"family": 6, "addr": "2001:db8::10", "have": {"goamnezia:awg2": True}}]}
        node = {"id": "n-1", "host": "192.0.2.10", "name": "Хельсинки"}
        out = self.run_add(full, node)
        self.assertEqual(out["al"], [["accent", 'nd.exitAllHave{"p":"goAmnezia Pro · ibt.awg2"}']])
        free = json.loads(json.dumps(full))
        free["addrs"][1]["have"] = {}
        self.assertEqual(self.run_add(free, node)["al"], [])
        for lang in ("ru", "en"):
            self.assertIn("{p}", i18n("i18n-%s.js" % lang)["nd.exitAllHave"])

    def test_h115_the_subtitle_names_the_node_and_hides_the_address_in_the_stream(self):
        caps = {"products": [], "addrs": []}
        self.assertEqual(self.run_add(caps, {"id": "n-1", "host": "192.0.2.10", "name": "Хельсинки"})["sub"], "Хельсинки · 192.0.2.10")
        self.assertEqual(self.run_add(caps, {"id": "n-1", "host": "192.0.2.10", "name": ""})["sub"], "192.0.2.10")
        self.assertEqual(self.run_add(caps, {"id": "n-1", "host": "192.0.2.10", "name": "Хельсинки"}, sm=True)["sub"], "Хельсинки")
        self.assertEqual(self.run_add(caps, {"id": "n-1", "host": "192.0.2.10", "name": ""}, sm=True)["sub"], "nd.node")


@unittest.skipUnless(HAS_NODE, "no node")
class SmallThingsTest(unittest.TestCase):

    def test_h115a_one_en_word_for_working(self):
        en = i18n("i18n-en.js")
        self.assertEqual(en["nd.up"], en["ex.alive"])
        self.assertEqual(i18n("pages/nodes-i18n-en.js")["nw.xUp"], en["ex.alive"])

    def test_h115_the_route_of_a_deleted_exit_is_said_so(self):
        """Н-115 (e): «Было: Выход «e-c470c822fd»» — the raw id of a deleted exit; now «Выход удалён»; the exits not read
        yet — the id as before (nothing is known)."""
        out = run_node(dict_t("i18n-ru.js") + """
const DASH = "—", arr = (v) => (Array.isArray(v) ? v : []);
const R = { exits: { loaded: true, data: { rows: [{ id: "e-1", name: "Вена" }] } }, people: { loaded: false } };
const routeGroups = () => null, routeGroupLabel = () => "", routeGroupOf = () => null, effFail = () => "block";
const exitName = (id) => { const r = R.exits.loaded ? R.exits.data.rows.find((x) => x.id === id) : null; return r ? r.name : id; };
%s
const a = [routeText({ via: "exit:e-1" }), routeText({ via: "exit:e-c470c822fd" })];
R.exits.loaded = false;
a.push(routeText({ via: "exit:e-c470c822fd" }));
console.log(JSON.stringify(a));
""" % jsparts.function(read("app.js"), "routeText"))
        self.assertEqual(out, ["Выход «Вена»", "Выход удалён", "Выход «e-c470c822fd»"])

    def test_h115_the_route_option_of_a_node_exit_is_short(self):
        """Н-115 (d): «Выход «AmneziaWG 2.0 · 192.0.2.27:443» · нода «Хельсинки»» was cut in the closed list; a node's
        exit without a name of its own — «AmneziaWG 2.0 · IPv4» (the node names the address); a named one — its name."""
        out = run_node("""
%s
const exIpWord = (r) => (r.ip === "v6" ? "IPv6" : r.ip === "v4" ? "IPv4" : "");
console.log(JSON.stringify([exPickName({ node: { id: "n" }, unnamed: true, name: "AmneziaWG 2.0 · 192.0.2.27:443", nameShort: "AmneziaWG 2.0", ip: "v4" }),
  exPickName({ node: { id: "n" }, unnamed: false, name: "Хельсинки-1", nameShort: "Хельсинки-1", ip: "v4" }),
  exPickName({ unnamed: true, name: "AmneziaWG 2.0 · 203.0.113.1:51820", nameShort: "AmneziaWG 2.0", ip: "v4" })]));
""" % jsparts.const(read("app.js"), "exPickName"))
        self.assertEqual(out, ["AmneziaWG 2.0 · IPv4", "Хельсинки-1", "AmneziaWG 2.0 · 203.0.113.1:51820"])

    def test_h115_focus_back_on_the_node_menu(self):
        """Н-115 (b): after «Теги» the list is drawn anew and the focus fell on the page title; it comes back to «⋯» of the
        same node — only when it was lost (another place the person went to keeps it)."""
        out = run_node("""
const focused = [];
const btn = { focus: () => focused.push("menu") };
const title = { matches: (s) => /h1/.test(s) }, other = { matches: () => false };
const document = { activeElement: null, body: {}, querySelector: (s) => (s.indexOf('data-node="n-1"') >= 0 ? btn : null) };
const CSS = { escape: (x) => x };
const requestAnimationFrame = (f) => f();
const timers = [];
const setTimeout = (f) => timers.push(f);
%s
document.activeElement = title; ndFocusBack("n-1");
document.activeElement = other; timers.forEach((f) => f());
const a = focused.length;
document.activeElement = document.body; ndFocusBack("n-1");
console.log(JSON.stringify([a, focused.length]));
""" % jsparts.function(read("app.js"), "ndFocusBack"))
        self.assertEqual(out, [1, 2])

    def test_h115_the_rename_window_has_its_controls(self):
        """Н-115 (c): the rename window — «Показывать адрес» is a button with an icon (it read as plain text), the window's
        buttons are marked for their own row (components.css .kk-rn-dlg)."""
        out = run_node("""
const mk = (tag, a, kids) => ({ tag, a: a || {}, kids: kids || [], classList: { list: [], add(c) { this.list.push(c); } } });
const h = { el: (tag, a, ...kids) => mk(tag, a, kids), t: (k) => k, layers: {},
  U: { btn: (label, kind, on, o) => Object.assign(mk("button"), { label, kind, o: o || {} }), input: () => Object.assign(mk("input"), { value: "", addEventListener() {}, focus() {}, select() {} }) } };
const need = () => h, errKind = () => "", NAME_MAX = 40;
const setTimeout = () => {};
let root = null;
%s
const r = rename({ edit: true, value: "Хельсинки", reset: { label: "Показывать адрес" }, save: () => Promise.resolve({}) });
const edit = r.el.kids[0];
console.log(JSON.stringify(edit.kids.filter((x) => x && x.tag === "button").map((b) => [b.label, b.classList.list.concat(b.o.cls ? [b.o.cls] : []), b.o.icon || null])));
""" % jsparts.function(read("kit.js"), "rename").replace("root.replaceChildren(", "(root.kids = []).push(").replace(
            'const root = h.el("span", { class: "kk-rn" });', 'const root = h.el("span", { class: "kk-rn" }); root.replaceChildren = (...k) => { root.kids = k; };'))
        self.assertEqual(out, [["c.cancel", ["kk-rn__no"], None], ["kit.renameSave", ["kk-rn__ok"], None],
                               ["Показывать адрес", ["kk-rn__reset"], "arrow-rotate-left"]])
        css = read("components.css")
        for c in ("kk-rn__no", "kk-rn__ok", "kk-rn__reset", "kk-rn__n"):
            self.assertIn(".kk-rn-dlg .%s" % c, css)

    def test_h126_one_en_name_of_the_mode(self):
        """Н-126: EN «Russian sites direct» (the profile) and «Russia direct» (the next block) — one name everywhere."""
        files = [os.path.join(STATIC, x) for x in ("i18n-en.js", "setup/setup-i18n-en.js", "pages/exits-groups-i18n-en.js", "graph-i18n-en.js")]
        files += glob.glob(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", "en", "*.json"))
        for p in files:
            with open(p, encoding="utf-8") as f:
                self.assertIsNone(re.search(r"Russia direct(?!ly)", f.read()), p)


@unittest.skipUnless(HAS_NODE, "no node")
class ExitRowDeletingTest(unittest.TestCase):

    def test_h115_an_exit_being_deleted_is_marked_until_the_answer(self):
        """Н-115: the row of an exit of a node said «работает» for 5–10 s after «Удалить выход»: its id is kept while the
        deletion runs (the row: «удаляется»), and let go on success and on refusal."""
        out = run_node(APP_STUBS + app_parts(("c", "ND_XDEL"), ("c", "ND_XDEL_IDS"), ("f", "ndExitDel")) + """
let end = null, redraws = 0;
const scheduleRefresh = () => { redraws += 1; };
const ndExitDelNow = () => new Promise((ok, no) => { end = [ok, no]; });
(async () => {
  const p = ndExitDel({ id: "e-1", node: { id: "n-1" } }, 3);
  const during = ND_XDEL_IDS.has("e-1");
  end[0]({ ok: true }); await p; await new Promise((r) => setTimeout(r, 5));
  const after = ND_XDEL_IDS.has("e-1");
  const q = ndExitDel({ id: "e-2", node: { id: "n-1" } }, 3);
  end[1](new Error("refused")); await q.catch(() => null); await new Promise((r) => setTimeout(r, 5));
  console.log(JSON.stringify({ during, after, refused: ND_XDEL_IDS.has("e-2"), redraws }));
})();
""")
        self.assertEqual((out["during"], out["after"], out["refused"]), (True, False, False))
        self.assertGreaterEqual(out["redraws"], 4)
        self.assertIn('ND_XDEL_IDS.has(r.id) ? { w: t("nd.purgingW")', jsparts.function(read("app.js"), "exitXRow"))


@unittest.skipUnless(HAS_NODE, "no node")
class FollowTest(unittest.TestCase):

    def test_h119_the_counters_wait_only_when_the_list_waits_whole(self):
        """Н-119: the counters over «Все выходы» follow the list — the list waits whole (a press in it, a question without a
        row key), they wait; the list holds only a row (it is drawn by the new data), they are drawn too and never touch
        its rows (taking a held row out and back loses its focus — tests/test_335_hold exits-focus)."""
        src = read("app.js")
        out = run_node("""
const HOLD_SEL = ".is-confirm", HOLD_ROW = "[data-hold-row]";
let pressed = null, pressedAt = 0;
const PRESS_MAX_MS = 5000, SENT = new Set();
const HOLD_TYPE = "input";
const document = { activeElement: null };
%s
%s
const row = { tag: "row" };
let held = [];
const list = { isConnected: true, contains: (x) => x === row || x === pressed, querySelectorAll: (s) => (s === HOLD_SEL ? held : []) };
const segNode = { isConnected: true, contains: () => false, querySelectorAll: () => [] };
const listB = { node: list, hold: null }, seg = { node: segNode, hold: null, follow: listB };
const w = (b) => { const r = blkHold(b); return r === true || r === null ? r : "rows"; };
const a = [w(seg)];
held = [{ closest: () => row }];   a.push([w(listB), w(seg)]);        // a question in a keyed row
held = [{ closest: () => null }];  a.push([w(listB), w(seg)]);        // a question without a row key
held = []; pressed = { isConnected: true }; pressedAt = Date.now();  a.push([w(listB), w(seg)]);   // a press in the list
console.log(JSON.stringify(a));
""" % (jsparts.const(src, "pressHolds"), jsparts.function(src, "blkHold")))
        self.assertEqual(out, [None, ["rows", None], [True, True], [True, True]])


@unittest.skipUnless(HAS_NODE, "no node")
class ConfirmHoverTest(unittest.TestCase):
    """Н-120: the question «Удалить выход» closed by itself after 30 s while the person read it with the pointer on it
    — the rows below jumped up under the pointer and «Удалить» hit empty space."""

    SCRIPT = """
const L = {};
const document = { activeElement: null, addEventListener: (k, fn) => { (L[k] = L[k] || []).push(fn); },
  removeEventListener: (k, fn) => { L[k] = (L[k] || []).filter((x) => x !== fn); }, dispatchEvent: (ev) => { (L[ev.type] || []).slice().forEach((fn) => fn(ev)); return true; } };
globalThis.CustomEvent = class { constructor(type, o) { this.type = type; this.detail = o && o.detail; } };
const CONFIRM_IDLE_MS = 40, CONFIRM_HOVER_MAX_MS = 400, TOUCH_DOWN_MS = 700;
var CONFIRM_IDLE_MS_ = 0;
const MAC = false, ctrlMenu = () => false;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
%s
(async () => {
  let hover = true;
  const yes = { isConnected: true, contains: (x) => x === yes };
  const box = { isConnected: true, contains: (x) => x === box || x === yes, matches: (s) => s === ":hover" && hover };
  const closed = [];
  const off = LIFE(box, () => { closed.push(1); box.isConnected = false; });
  document.activeElement = yes;
  await sleep(150);
  const held = closed.length;
  hover = false;
  await sleep(90);
  const gone = closed.length;
  off();
  // the pointer left on it — not for ever: CONFIRM_HOVER_MAX_MS without a press or a key
  hover = true; box.isConnected = true;
  const off2 = LIFE(box, () => { closed.push(2); box.isConnected = false; });
  await sleep(560);
  off2();
  console.log(JSON.stringify({ held, gone, capped: closed.indexOf(2) >= 0 }));
})();
"""

    def test_panel(self):
        fn = jsparts.function(read("app.js"), "confirmLife")
        out = run_node(self.SCRIPT % (fn + "\nconst LIFE = (box, close) => confirmLife([box], close);"))
        self.assertEqual(out, {"held": 0, "gone": 1, "capped": True})

    def test_components(self):
        fn = jsparts.function(read("ux.js"), "confirmLife")
        out = run_node(self.SCRIPT.replace("const CONFIRM_IDLE_MS = 40, CONFIRM_HOVER_MAX_MS = 400, TOUCH_DOWN_MS = 700;",
                                           "var CONFIRM_IDLE_MS = 40, CONFIRM_HOVER_MAX_MS = 400, TOUCH_DOWN_MS = 700;")
                       % (fn + "\nconst LIFE = confirmLife;"))
        self.assertEqual(out, {"held": 0, "gone": 1, "capped": True})


@unittest.skipUnless(HAS_NODE, "no node")
class LanguageBackTest(unittest.TestCase):

    def run_back(self, where):
        return run_node("""
const store = { "kaskad-lang-back": %s };
const sessionStorage = { getItem: (k) => (k in store ? store[k] : null), removeItem: (k) => { delete store[k]; } };
const log = [];
const pressed = { focus: () => log.push("focus") };
const sec = { getClientRects: () => [1], scrollIntoView: (o) => log.push("scroll:" + o.block), querySelector: (s) => (s.indexOf("aria-pressed") >= 0 ? pressed : null) };
const document = { querySelectorAll: () => [sec] };
const requestAnimationFrame = (f) => f();
const openLook = () => log.push("sheet");
%s
%s
langBack();
langBack();                                                              // said once: the mark is gone
console.log(JSON.stringify({ log, left: Object.keys(store) }));
""" % (json.dumps(where), jsparts.const(read("app.js"), "LANG_BACK"), jsparts.function(read("app.js"), "langBack")))

    def test_h127_back_to_the_language_control(self):
        """Н-127: the page reloads after the language changed and opened at the top of «Вид» — the control the person
        used was off-screen. Now it comes back to it (the sheet opened again), centred, with the focus on the language."""
        self.assertEqual(self.run_back("page"), {"log": ["scroll:center", "focus"], "left": []})
        self.assertEqual(self.run_back("sheet"), {"log": ["sheet", "scroll:center", "focus"], "left": []})
        self.assertEqual(self.run_back(None), {"log": [], "left": []})


@unittest.skipUnless(HAS_NODE, "no node")
class UserRouteWaitsForGroupsTest(unittest.TestCase):

    def test_the_window_waits_for_the_policy_in_flight(self):
        """REV-RC-33721 (full run, tools/k3_writes_check.mjs user-route-409): the route window of a user lists the
        groups of GET policy; opened by #people?…&open=route while that load still ran, it listed none and never got
        them. Now it opens when the load ends (no new request); a failed load — it opens as before; loaded — at once."""
        out = run_node("""
let opened = [];
const findUser = (id) => { opened.push(id); return null; };
const R = { policy: { loaded: false, run: null } };
%s
(async () => {
  let done; R.policy.run = new Promise((res) => { done = res; });
  openUserRoute("u-1");
  const waiting = opened.length;
  R.policy.loaded = true; R.policy.run = null; done();
  await new Promise((r) => setTimeout(r, 5));
  const after = opened.length;
  R.policy.loaded = false; let fail; R.policy.run = new Promise((res, rej) => { fail = rej; }); R.policy.run.catch(() => null);
  openUserRoute("u-2");
  R.policy.run = null; fail(new Error("500"));
  await new Promise((r) => setTimeout(r, 5));
  R.policy.loaded = true;
  openUserRoute("u-3");
  console.log(JSON.stringify([waiting, after, opened]));
})();
""" % jsparts.function(read("app.js"), "openUserRoute"))
        self.assertEqual(out, [0, 1, ["u-1", "u-2", "u-3"]])


if __name__ == "__main__":
    unittest.main()
