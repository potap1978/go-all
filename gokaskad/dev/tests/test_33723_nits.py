"""Stand 3.3.7.23 nits (k3/stand/logs/T-release-33723-2026-11-14.md, §4–§6) — the real pieces of the panel's scripts
(tests/jsparts) run in node with the components stubbed, plus the server's words:

§5c  stream mode — the node window's «Пароль root» has no «Показать»: the password is never shown on screen.
§5a  «already there» refusals: words that say what to do, no raw code line in the window.
§5e  a refusal by Kaskad's own record of the address (a reinstalled server) says it is the record and offers to delete
     it («Удалить ноду» — the panel's dialog of that node); the window is back at the address once it is gone.
§5d  the header mark and the held row of a node whose add window still asks (no task, no ring) — «подключается»,
     not «ставится · 1 из 5»."""

import json
import os
import shutil
import subprocess
import unittest
import unittest.mock

from tests import jsparts
from tests import test_nodes_flow as nodes_flow

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def read(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


def run_node(script):
    res = subprocess.run(["node", "-"], input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    if res.returncode != 0:
        raise AssertionError(res.stderr.decode("utf-8", "replace")[-3000:])
    return json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])


# the window «Добавить ноду выхода» (pages/nodes.js), step 1, with the components stubbed
STEP1_STUBS = """
const arr = (v) => (Array.isArray(v) ? v : []);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const H = { isPhone: () => true };
const btn = (l) => ({ btn: l, replaceChildren() {}, setAttribute() {}, click() {} });
const U = { btn, kv: (x) => ({ kv: x }), p: (x) => ({ p: x }), al: (k, a, b, o) => ({ al: [k, a, b], code: (o || {}).code || "", btns: ((o || {}).btns || []).filter(Boolean).map((b) => b.btn) }),
  input: (o) => ({ input: 1, type: o.type, value: "", isConnected: false }), field: (l, x, o) => ({ field: l, x, btns: ((o || {}).btns || []).filter(Boolean).map((b) => b.btn) }),
  radio: () => ({ radio: 1 }), code: () => ({ code: 1 }) };
const el = (tag, a, ...kids) => ({ tag, a, kids });
const lab = (text) => ({ lab: text });
const change = () => {}, answer = () => {}, password = () => {}, start = () => {}, cancelOther = () => {}, busyLine = (x) => ({ busy: x });
globalThis.setTimeout = () => 0;
const window = {};
"""


def step1_parts():
    src = read("pages/nodes.js")
    c = lambda n: jsparts.const(src, n)
    return "\n".join([c("FINAL"), c("lastLine"), c("codeOf"), c("refusal"), c("dropBtn"), c("hostOf"), c("streamOn"), c("keyType"),
                      c("fpBody"), c("fpGroups"), c("fpShort"), jsparts.function(src, "step1")])


@unittest.skipUnless(shutil.which("node"), "no node")
class NodeWindowStreamTest(unittest.TestCase):

    def test_5c_stream_mode_never_shows_the_root_password(self):
        """§5c: «Пароль root» with stream mode on — no «Показать» next to the field, and a «shown» left from before the
        mode (W.pwShow) is dropped: the field is a password field (dots). Stream mode off — «Показать» as before."""
        out = run_node(STEP1_STUBS + step1_parts() + """
const W = { host: "192.0.2.10", pwShow: false, st: { step: "password", host: "192.0.2.10", fp: "SHA256:abcdefghijklmnop", key_type: "ssh-ed25519" } };
const frame = () => { const body = []; step1(W, body); const f = body.find((x) => x && x.field === "nw.password"); return { type: f.x.type, btns: f.btns }; };
const off = frame();
W.pwShow = true;
const offShown = frame();
window.KaskadStream = { on: true };
const on = frame();
const onW = W.pwShow;
console.log(JSON.stringify({ off, offShown, on, onW }));
""")
        self.assertEqual(out["off"], {"type": "password", "btns": ["nw.show"]})
        self.assertEqual(out["offShown"], {"type": "text", "btns": ["nw.hide"]})
        self.assertEqual(out["on"], {"type": "password", "btns": []})
        self.assertFalse(out["onW"])

    def test_5a_the_refusal_has_no_raw_code_when_its_words_say_what_to_do(self):
        """§5a: the window refuses an address that is already a node / a product that is already there — the words of
        the server only, no «E_PRODUCT_PRESENT» line under them; a failure (wrong password) keeps its code."""
        out = run_node(STEP1_STUBS + step1_parts() + """
const W = { host: "192.0.2.10", other: false, auth: "password", port: "22" };
const frame = (code) => { W.st = { step: "refused", code, text: "words of " + code, host: "192.0.2.10" }; const body = []; step1(W, body); return body.find((x) => x && x.al); };
console.log(JSON.stringify(["E_PRODUCT_PRESENT", "E_NODE_PRESENT", "E_SSH_AUTH", "E_USAGE"].map((c) => [frame(c).al[1], frame(c).code])));
""")
        self.assertEqual(out, [["words of E_PRODUCT_PRESENT", ""], ["words of E_NODE_PRESENT", ""],
                               ["words of E_SSH_AUTH", "E_SSH_AUTH"], ["words of E_USAGE", ""]])


class ProductPresentWordsTest(unittest.TestCase):

    def test_5a_the_words_say_what_to_do(self):
        """§5a: «На ноде уже стоит …» says what to do next — take its exits or pick another server (RU and EN)."""
        from kaskad.gw.nodes import flow
        from kaskad.i18n import use_lang
        want = {"ru": ("На ноде уже стоит goAmnezia Pro 1.0.14.", "возьмите выходы", "другой сервер"),
                "en": ("goAmnezia Pro 1.0.14 is already on the exit node.", "take the exits", "another server")}
        for lang, words in want.items():
            with use_lang(lang):
                text = flow.text("E_PRODUCT_PRESENT", {"product": "goamnezia", "version": "1.0.14", "mode": "?"})
            for w in words:
                self.assertIn(w, text, (lang, text))
            self.assertNotIn("E_PRODUCT_PRESENT", text)


class RecordRefusalTest(unittest.TestCase):
    """§5e: flow._same_host refuses by the record of the address (the server is not asked) — the words say so (RU/EN),
    the state for the window carries the id of the record; the probe's «product found on the node» keeps its words."""

    def setUp(self):
        from kaskad.gw.nodes import flow, store
        self.flow = flow
        rec = {"id": "n-c9a5bfac", "host": "192.0.2.10", "state": "ready", "enrolled": True, "name": "Стокгольм",
               "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}]}
        p = unittest.mock.patch.object(store, "load", lambda: {"nodes": [dict(rec)]})
        p.start()
        self.addCleanup(p.stop)

    def refused(self, products):
        with self.assertRaises(self.flow.NodeError) as cm:
            self.flow._same_host("192.0.2.10", products)
        return cm.exception

    def test_the_words_say_it_is_the_record(self):
        """Review 3.3.7.23 (b, e): the words of the record — chosen by the record and the place, never by the detail
        (a node's answer may carry «node»); the node by its name (no id); the panel — «нажмите «Удалить ноду»» (the
        button below the words), the CLI — the command that deletes it, the wizard — where (the panel)."""
        from kaskad.i18n import use_lang
        from kaskad import cli
        from kaskad.gw import cli_nodes
        q = {"ru": "«%s»", "en": "“%s”"}
        want = {"ru": ("goKaskad K-3 уже знает этот адрес — это нода выхода «Стокгольм»", "по его записи на ней goAmnezia Pro 1.0.14",
                       "иначе выберите другой сервер"),
                "en": ("goKaskad K-3 already knows this address — it is the exit node “Стокгольм”",
                       "its record says goAmnezia Pro 1.0.14 is there", "otherwise pick another server")}
        where = {"ru": "в панели («Выходы»)", "en": "in the panel (“Exits”)"}
        for lang, words in want.items():
            with use_lang(lang):
                e = self.refused(["goamnezia"])
                said = {p: self.flow.text(e.ncode, e.detail, rec=p) for p in ("panel", "cli", True)}
                plain = self.flow.text(e.ncode, e.detail)
                probe = self.flow.text("E_PRODUCT_PRESENT", {"product": "goamnezia", "version": "1.0.14", "mode": "?"})
            self.assertEqual((e.ncode, e.detail.get("node"), e.record), ("E_PRODUCT_PRESENT", "n-c9a5bfac", "n-c9a5bfac"))
            button = q[lang] % read("i18n-%s.js" % lang).split('"nd.del": "', 1)[1].split('"', 1)[0]
            for p, text in said.items():
                for w in words:
                    self.assertIn(w, text, (lang, p, text))
                self.assertNotIn("уже стоит", text)
                self.assertNotIn("is already on the exit node", text)
                self.assertEqual(button in text, p == "panel", (lang, p, text))
                self.assertEqual("n-c9a5bfac" in text, p == "cli", (lang, p, text))     # the id — only in the command
                self.assertEqual(where[lang] in text, p is True, (lang, p, text))
            self.assertEqual(str(e), said["cli"])                # the CLI prints the error's own words
            self.assertEqual(plain, probe)                       # no record — the probe's words, whatever the detail
            # the command is the CLI's own: «gw exit-node del NODE»
            cmd = said["cli"].split("kaskadctl ", 1)[1].split(" ")[:4]
            self.assertEqual(cmd, ["gw", "exit-node", "del", "n-c9a5bfac"])
            args = cli.build_parser().parse_args(cmd)
            self.assertEqual((args.func, args.node), (cli_nodes.cmd_del, "n-c9a5bfac"))
        # a node without a name — its address, as the panel shows it (ndShown)
        from kaskad.gw.nodes import store
        with unittest.mock.patch.object(store, "load", lambda: {"nodes": [{"id": "n-c9a5bfac", "host": "192.0.2.10", "state": "ready",
                                                                             "enrolled": True, "products": [{"id": "goamnezia"}]}]}):
            e = self.refused(["goamnezia"])
        with use_lang("ru"):
            self.assertIn("это нода выхода «192.0.2.10»", self.flow.text(e.ncode, e.detail, rec="panel"))

    def test_the_window_state_carries_the_record(self):
        from kaskad.gw.nodes import web
        e = self.refused(["goamnezia"])
        self.assertEqual(e.record, "n-c9a5bfac")
        st = {"step": "refused", "code": e.ncode, "detail": web._detail(e.detail), "record": e.record, "opts": {"host": "192.0.2.10"}}
        self.assertEqual(web.public(st)["record"], "n-c9a5bfac")
        e2 = self.refused(["govless"])                           # another product: «уже добавлена» — the same record
        self.assertEqual((e2.ncode, e2.record), ("E_NODE_PRESENT", "n-c9a5bfac"))
        # the place: the panel's window — the button; the wizard's (None) — the panel named
        self.assertIn("«Удалить ноду»", web.public(st, "panel")["text"])
        self.assertNotIn("Удалить ноду", web.public(st)["text"])
        # no record: a refusal whose detail a node wrote (never NodeError.record), another step, not an id
        self.assertNotIn("record", web.public(dict(st, record=None, detail={"node": "n-c9a5bfac"})))
        self.assertNotIn("goKaskad K-3 уже знает", web.public(dict(st, record=None), "panel")["text"])
        self.assertNotIn("record", web.public(dict(st, step="password")))
        self.assertNotIn("record", web.public(dict(st, record="../etc")))
        self.assertIsNone(getattr(self.flow.NodeError("E_PRODUCT_PRESENT", {"node": "n-c9a5bfac"}), "record", None))
        # the session process keeps it from the error itself
        with open(web.__file__, encoding="utf-8") as f:
            self.assertIn('"record": getattr(e, "record", None)}', f.read())


@unittest.skipUnless(shutil.which("node"), "no node")
class RecordButtonTest(unittest.TestCase):

    def test_the_refusal_offers_to_delete_the_record(self):
        """§5e: the refusal with a record — «Удалить ноду» (the panel: H.delNode); the record went — the window is back at
        the address, without the refusal; it stayed (cancelled) — the refusal stays; the wizard (no H.delNode) — no button."""
        src = read("pages/nodes.js")
        out = run_node(STEP1_STUBS + step1_parts() + "\n"
                       + jsparts.const(src, "fresh") + "\n" + jsparts.function(src, "dropRecord") + """
const freeProducts = () => ["goamnezia", "govless"];
let GONE = true, ASKED = [];
H.delNode = async (id) => { ASKED.push(id); return GONE; };
let cur = null, DRAWN = 0;
const draw = () => { DRAWN++; };
const W = { host: "192.0.2.10", other: false, auth: "password", port: "22", d: { box: { isConnected: true } } };
const ref = () => ({ step: "refused", code: "E_PRODUCT_PRESENT", text: "Kaskad уже знает…", record: "n-c9a5bfac", host: "192.0.2.10" });
const frame = () => { const body = []; step1(W, body); const a = body.find((x) => x && x.al); return a ? a.btns : null; };
(async () => {
  cur = W; W.st = ref();
  const btns = frame();
  GONE = false; await dropRecord("n-c9a5bfac");
  const kept = [W.st && W.st.step, DRAWN];
  GONE = true; await dropRecord("n-c9a5bfac");
  const back = [W.st, W.host, DRAWN, frame()];
  W.st = Object.assign(ref(), { record: undefined });
  const noRec = frame();
  delete H.delNode; W.st = ref();
  const wizard = frame();
  console.log(JSON.stringify({ btns, kept, back, noRec, wizard, asked: ASKED }));
})();
""")
        self.assertEqual(out["btns"], ["nd.del"])
        self.assertEqual(out["kept"], ["refused", 0])
        self.assertEqual(out["back"], [None, "192.0.2.10", 1, None])
        self.assertEqual(out["noRec"], [])
        self.assertEqual(out["wizard"], [])
        self.assertEqual(out["asked"], ["n-c9a5bfac", "n-c9a5bfac"])
        app = read("app.js")
        self.assertIn("async function ndDelId(id, o) {", app)
        self.assertIn("    ndDelId,\n", app)
        self.assertIn("delNode: K.ndDelId ? (id, o) => K.ndDelId(id, o) : null", src)


@unittest.skipUnless(shutil.which("node"), "no node")
class PreInstallMarkTest(unittest.TestCase):

    def test_5d_the_mark_says_connecting_until_the_install_starts(self):
        """§5d: the add window on its password step (a record «check», running, no ring; the add session alive) — the
        mark «Нода «…» · подключается», no «1 из 5», no stage form, the ring spins; once the task has a ring — «ставится ·
        2 из 5» as before."""
        from tests import test_node_hdr as hdr
        out = run_node(hdr.script("""
const one = (n, add) => { set([n], add); const it = ndHdrItems()[0]; const b = ndHdrNode(false);
  return [it.st, ndHdrLabel(it), ndHdrRing(it).spin === true, b.dataset.forms, b.children.slice(2).map((x) => x.textContent)]; };
const r = {
  password: one(node("n-0000000a", { state: "check", running: true }), { step: "password", host: "192.0.2.a" }),
  started: one(going("n-0000000a", 2), null) };
console.log(JSON.stringify(r));
"""))
        self.assertEqual(out["password"], ["inst", "Нода «192.0.2.a» · подключается", True, "full,what,ring", ["подключается"]])
        self.assertEqual(out["started"], ["inst", "Нода «192.0.2.a» · ставится · 2 из 5", False, "full,what,stage,ring",
                                          ["ставится · 2 из 5", "2 из 5"]])


# ── review 3.3.7.23 (k3/wt-23m, fix-23-nits2): a–f ────────────────────────────────────────────────────────────────


@unittest.skipUnless(shutil.which("node"), "no node")
class DelFromRefusalTest(unittest.TestCase):

    def test_a_the_refusal_never_offers_purge(self):
        """(a) «Удалить ноду» of the add window's refusal (ndDelId: a record of a server that may be another one now) —
        «Убрать из Kaskad» and «Оставить выходы ключами», never «Удалить всё с ноды»; the node's own row keeps all three
        (a node Kaskad installed and manages)."""
        from tests.test_r14_nodes_ui import APP_STUBS, app_parts
        out = run_node(APP_STUBS + app_parts(("c", "ndNamed"), ("c", "ndShown"), ("f", "ndDelChoice"), ("c", "ND_DELETING"),
                                             ("f", "ndDel"), ("f", "ndDelId")) + """
const exitPinned = () => [];
let WAYS = null, CLOSE = null;
const U = { radio: (items) => { WAYS = items.map((x) => x.title); return {}; }, al: () => ({}), btn: () => ({}) };
const openDialog = (o) => { CLOSE = o.onClose; return { body: { replaceChildren() {} }, setFoot() {}, close() {} }; };
const toast = () => {}, scheduleRefresh = () => {}, loadAll = () => {}, ndHdrSync = () => {}, noticeDialog = () => {}, showError = () => {};
const API = { nodes: { del: () => { throw new Error("asked the server"); } } };
const load = () => Promise.resolve();
const node = { id: "n-c9a5bfac", host: "192.0.2.10", name: "Хельсинки", exits: [{ id: "e1" }, { id: "e2" }], byKaskad: true, managed: true };
NODES = { nodes: [node] };
const ask = async (fn) => { WAYS = null; const p = fn(); await new Promise((r) => setTimeout(r, 0)); const w = WAYS; CLOSE(); return [w, await p]; };
(async () => {
  const row = await ask(() => ndDel(node));
  const refusal = await ask(() => ndDelId("n-c9a5bfac"));
  console.log(JSON.stringify({ row: row[0], refusal: refusal[0], gone: refusal[1] }));
})();
""")
        self.assertEqual(out["row"], ["nd.delKaskad", "nd.delKeep", "nd.delPurge"])
        self.assertEqual(out["refusal"], ["nd.delKaskad", "nd.delKeep"])
        self.assertFalse(out["gone"])                          # cancelled: the record stays, the refusal stays


class NodeAnswerWordsTest(nodes_flow.FlowCase):

    def test_b_a_node_answer_with_a_node_key_says_the_plain_words(self):
        """(b) the check of goInstaller refuses E_PRODUCT_PRESENT with a detail that has «node» (a node writes what it
        likes) — the plain words «На ноде уже стоит …», never the words of Kaskad's own record; no record for the window."""
        from kaskad.gw.nodes import flow, store, web
        from tests import nodes_world as nw
        self.w.set_scenario(check="E_PRODUCT_PRESENT", detail={"product": "goamnezia", "version": "1.0.14", "mode": "lite",
                                                                "node": "n-c9a5bfac", "name": "x"})
        with self.assertRaises(flow.NodeError) as cm:
            flow.add(nw.opts(), nw.ui())
        e = cm.exception
        self.assertEqual((e.ncode, e.detail.get("node"), e.record), ("E_PRODUCT_PRESENT", "n-c9a5bfac", None))
        st = {"step": "refused", "code": e.ncode, "detail": web._detail(e.detail), "record": getattr(e, "record", None)}
        n = store.load()["nodes"][0]
        for words in (str(e), web.public(st, "panel")["text"], web.public(st)["text"], flow.public(n)["text"]):
            self.assertIn("На ноде уже стоит goAmnezia Pro 1.0.14", words)
            self.assertNotIn("goKaskad K-3 уже знает", words)
            self.assertNotIn("Удалить ноду", words)
        self.assertNotIn("record", web.public(st, "panel"))


@unittest.skipUnless(shutil.which("node"), "no node")
class NodeRowCodeTest(unittest.TestCase):
    WORDS_ONLY = '["E_USAGE", "E_NODE_PRESENT", "E_PRODUCT_PRESENT"]'

    def test_c_the_rows_show_no_code_for_words_that_say_what_to_do(self):
        """(c) the expanded row of a refused node (the panel's «Ноды выхода») and the wizard's row: «уже стоит» / «уже
        добавлена» — the words only, no raw code; another code (a failure) — as before. One list in the three places
        (the add window's codeOf, the panel's row, the wizard's row)."""
        from tests.test_r14_nodes_ui import APP_STUBS, app_parts
        out = run_node(APP_STUBS + app_parts(("c", "ND_DELETING"), ("c", "ndDeleting"), ("c", "ndLabelable"), ("c", "ndWord"),
                                             ("c", "ndWhy"), ("c", "ndCodeShown"), ("c", "ndCanProbe"), ("c", "ND_COMPAT_HEALED"), ("f", "ndSub")) + """
let CODE = null;
const U = { al: (k, a, b, o) => { if (k === "danger") CODE = o.code; return {}; }, p: (x) => ({ p: x }), list: () => ({}), chip: (x) => x, kv: () => ({}), btn: () => null, btns: () => ({}) };
const ndLive = () => ({ rows: [] }), ndBad = () => true, exRowSt = () => ({}), exNameOf = (r) => r.name, exTypeText = () => "", exIpWord = () => "", ndCanAdd = () => false;
const row = (code) => { CODE = null; ndSub({ id: "n-1", state: "refused", code, text: "words", exits: [], left: [], kept: [], reachText: "" }); return CODE; };
console.log(JSON.stringify(["E_PRODUCT_PRESENT", "E_NODE_PRESENT", "E_USAGE", "E_PKG_CHECKSUM", ""].map(row)));
""")
        self.assertEqual(out, ["", "", "", "E_PKG_CHECKSUM", ""])
        with open(os.path.join(STATIC, "setup", "setup.js"), encoding="utf-8") as f:
            wiz = f.read()
        out = run_node("""
const arr = (v) => (Array.isArray(v) ? v : []);
const t = (k) => k, tn = (k, n) => k + ":" + n;
const NODE_API = {}, reload = () => {}, toast = () => {}, openNodeWin = () => {};
""" + "\n".join([jsparts.const(wiz, "ND_GOING"), jsparts.const(wiz, "nodeBad"), jsparts.function(wiz, "nodeUxRow")]) + """
const row = (code) => nodeUxRow({ id: "n-1", host: "192.0.2.10", port: 22, state: "refused", code, running: false, halted: false, exits: [], products: [], text: "words" }, { exits: [] }).statusText;
console.log(JSON.stringify(["E_PRODUCT_PRESENT", "E_NODE_PRESENT", "E_PKG_CHECKSUM"].map(row)));
""")
        self.assertEqual(out, ["words", "words", "words · E_PKG_CHECKSUM"])
        app = read("app.js")
        self.assertIn(self.WORDS_ONLY, jsparts.const(app, "ndCodeShown"))
        self.assertIn(self.WORDS_ONLY, jsparts.const(read("pages/nodes.js"), "codeOf"))
        self.assertIn(self.WORDS_ONLY, jsparts.function(wiz, "nodeUxRow"))
        self.assertIn("{ code: ndCodeShown(n.code), btns: [one] }", jsparts.function(app, "ndSub"))


class NoTakeWordsTest(unittest.TestCase):

    def test_d_no_advice_to_take_what_cannot_be_taken(self):
        """(d) the window's step «Что ставим»: a product already there whose exits cannot be taken (facts.take_no —
        flow.take_why) — the refusal does not say «возьмите выходы»; they can be taken — it does (RU/EN)."""
        from kaskad.errors import KaskadError
        from kaskad.gw.nodes import flow, web
        from kaskad.i18n import use_lang
        why = flow.take_why({"caps": {"goinstaller": "ok", "products": {"goamnezia": []}}}, ["goamnezia"])
        self.assertEqual(why, ("E_CAPS_OLD", {"product": "goamnezia"}))
        no = {"products": {"goamnezia": "1.0.13"}, "v6": [], "take_no": {"code": why[0], "text": flow.text(*why)}}
        ok = dict(no, take_no=None)
        v = {"products": ["goamnezia"], "accept_terms": True}
        advice = {"ru": "возьмите выходы", "en": "take the exits"}
        cannot = {"ru": "взять его выходы нельзя", "en": "its exits can’t be taken"}
        for lang in ("ru", "en"):
            said = {}
            for k, facts in (("no", no), ("ok", ok)):
                with use_lang(lang), self.assertRaises(KaskadError) as cm:
                    web.what_opts(v, facts)
                said[k] = str(cm.exception)
            self.assertNotIn(advice[lang], said["no"])
            self.assertIn(cannot[lang], said["no"])
            self.assertIn(advice[lang], said["ok"])
            self.assertIn("1.0.13", said["no"])


class SoftReissueWordsTest(unittest.TestCase):

    def test_f_one_soft_word_everywhere(self):
        """(f) the soft mark is «лучше выдать заново» wherever it is said (the panel's hint, chips and row, the
        protocol settings — the server's words and the panel's spare copy, the CLI, «IPv6 для устройств», the demo);
        EN «better to issue … again» the same way."""
        from tests.test_r14_nodes_ui import i18n

        def cat(lang, name):
            with open(os.path.join(ROOT, "lib", "kaskad", "i18n", "catalog", lang, name + ".json"), encoding="utf-8") as f:
                return json.load(f)
        for lang, word, old in (("ru", "лучше выдать", "желательно"), ("en", "better to issue", "suggested")):
            core, v6 = i18n("i18n-%s.js" % lang), i18n("pages/v6-i18n-%s.js" % lang)
            ops, cli = cat(lang, "gw_ops"), cat(lang, "gw_cli")
            for w in (core["ps.waitSoft"], core["ps.devAgainSoft"], core["ps.rowWaitSoft"], core["ps.reSoft"], v6["v6.soft"],
                      ops["gw_ops.settings.reissue_soft"], cli["gw_cli.settings.soft"]):
                self.assertIn(word, w.lower(), (lang, w))
                self.assertNotIn(old, w.lower(), (lang, w))
            self.assertEqual(core["ps.reSoft"], ops["gw_ops.settings.reissue_soft"])   # the panel's spare copy
        mock = read("dev-mock.js")
        self.assertIn('" лучше выдать настройки заново: "', mock)
        self.assertNotIn("желательно", mock)



@unittest.skipUnless(shutil.which("node"), "no node")
class RestandDTest(unittest.TestCase):
    """Re-stand 3.3.7.23 (k3/stand/logs/T-release-33723-2026-11-14.md, section D)."""

    def test_da_the_window_waits_for_the_deletion(self):
        """D-a: «Удалить ноду» of the refusal — while the choice is asked nothing changes; from the choice to the end
        (tens of seconds) «Удаляю ноду…», the button and «Дальше» off, a second press asks nothing; a failure — the
        refusal back with the error under it; the record gone — the address step."""
        src = read("pages/nodes.js")
        out = run_node(STEP1_STUBS + step1_parts() + "\n" + jsparts.const(src, "fresh") + "\n" + jsparts.function(src, "dropRecord") + """
U.btn = (l, k, fn) => ({ btn: l, fn, replaceChildren() {}, setAttribute() {}, click() {} });
U.al = (k, a, b, o) => ({ al: [k, a, b], btns: ((o || {}).btns || []).filter(Boolean).map((x) => [x.btn, !!x.disabled]) });
const freeProducts = () => ["goamnezia", "govless"];
let cur = null, ASKED = 0, GO = null, END = null;
const draw = () => {};
H.delNode = (id, o) => { ASKED++; return new Promise((ok) => { GO = o; END = ok; }); };
const W = { host: "192.0.2.10", other: false, auth: "password", port: "22", d: { box: { isConnected: true } } };
const frame = () => { const body = []; const foot = step1(W, body);
  return { btns: body.find((x) => x && x.al && x.btns.length).btns, busy: body.filter((x) => x && x.busy).map((x) => x.busy),
    err: body.filter((x) => x && x.al && x.al[1] === "boom").length, next: !!foot[0].disabled }; };
(async () => {
  cur = W; W.st = { step: "refused", code: "E_PRODUCT_PRESENT", text: "Kaskad уже знает…", record: "n-c9a5bfac", host: "192.0.2.10" };
  const before = frame();
  const p = dropRecord("n-c9a5bfac");
  const choosing = frame();
  GO.onGo("kaskad");
  const during = frame();
  await dropRecord("n-c9a5bfac");
  const asked = ASKED;
  GO.onFail(new Error("boom")); END(false); await p;
  const failed = frame();
  const p2 = dropRecord("n-c9a5bfac"); GO.onGo("kaskad"); END(true); await p2;
  console.log(JSON.stringify({ before, choosing, during, asked, failed, after: [W.st, W.err, W.dropping] }));
})();
""")
        idle = {"btns": [["nd.del", False]], "busy": [], "err": 0, "next": False}
        self.assertEqual(out["before"], idle)
        self.assertEqual(out["choosing"], idle)
        self.assertEqual(out["during"], {"btns": [["nd.del", True]], "busy": ["nw.dropping"], "err": 0, "next": True})
        self.assertEqual(out["asked"], 1)
        self.assertEqual(out["failed"], dict(idle, err=1))
        self.assertEqual(out["after"], [None, "", None])
        for lang, w in (("ru", "Удаляю ноду…"), ("en", "Removing the node…")):
            from tests.test_r14_nodes_ui import i18n
            self.assertEqual(i18n("pages/nodes-i18n-%s.js" % lang)["nw.dropping"], w)

    def test_da_the_panel_says_when_the_deletion_begins_and_how_it_failed(self):
        """D-a: ndDelId(id, {onGo, onFail}) — onGo after the choice (not when the dialog opens), a failure to onFail (the
        window says it) instead of the panel's error window; the node's own row keeps the panel's error window."""
        from tests.test_r14_nodes_ui import APP_STUBS, app_parts
        out = run_node(APP_STUBS + app_parts(("c", "ndNamed"), ("c", "ndShown"), ("f", "ndDelChoice"), ("c", "ND_DELETING"),
                                             ("f", "ndDel"), ("f", "ndDelId")) + """
const exitPinned = () => [];
let FOOT = null, REJ = null;
const EV = [];
const U = { radio: () => ({}), al: () => ({}), btn: (l, k, fn) => ({ l, fn }) };
const openDialog = () => ({ body: { replaceChildren() {} }, setFoot(b) { FOOT = b; }, close() {} });
const toast = () => {}, scheduleRefresh = () => {}, loadAll = () => {}, ndHdrSync = () => {}, noticeDialog = () => {};
const showError = (e) => EV.push("panel:" + e.message);
const API = { nodes: { del: () => new Promise((ok, bad) => { REJ = bad; }) } };
const load = () => Promise.resolve();
const node = { id: "n-c9a5bfac", host: "192.0.2.10", name: "", exits: [], byKaskad: true, managed: true };
NODES = { nodes: [node] };
const tick = () => new Promise((r) => setTimeout(r, 0));
(async () => {
  const p = ndDelId("n-c9a5bfac", { onGo: () => EV.push("go"), onFail: (e) => EV.push("fail:" + e.message) });
  await tick(); EV.push("asked");
  FOOT[1].fn(); await tick();
  REJ(new Error("boom"));
  const gone = await p;
  const q = ndDel(node); await tick(); FOOT[1].fn(); await tick(); REJ(new Error("x")); await q;
  console.log(JSON.stringify({ EV, gone }));
})();
""")
        self.assertEqual(out, {"EV": ["asked", "go", "fail:boom", "panel:x"], "gone": False})
        self.assertIn("delNode: K.ndDelId ? (id, o) => K.ndDelId(id, o) : null", read("pages/nodes.js"))

    def test_db_stream_mode_masks_the_short_key_too(self):
        """D-b: the key of the node — masked in stream mode at «Сверьте» (full) and, the same way, in its short form on
        the steps after it (password, key, retake): the row carries the mark the panel's kv masks by."""
        out = run_node(STEP1_STUBS + step1_parts() + """
const W = { host: "192.0.2.10", pwShow: false };
const rows = (step) => { W.st = { step, host: "192.0.2.10", fp: "SHA256:abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG", key_type: "ssh-ed25519", line: "ssh-ed25519 AAAA kaskad", was: "" };
  const body = []; step1(W, body);
  return body.filter((x) => x && x.kv).map((x) => x.kv.filter(Boolean).filter((r) => /SHA256/.test(String(r.v))).map((r) => [r.k, r.sec || null])).filter((x) => x.length); };
console.log(JSON.stringify(["fp", "password", "key", "retake"].map(rows)));
""")
        self.assertEqual(out[0], [[['nw.fpOf{"type":"ED25519"}', "stm.w.fp"]]])
        for o in out[1:]:
            self.assertEqual(o, [[["nw.keyOf", "stm.w.fp"]]])
        self.assertIn("const sec = r.sec && has && SM() ? KS.secret(String(r.v), { what: t(r.sec) }) : null;", read("app.js"))


if __name__ == "__main__":
    unittest.main()
