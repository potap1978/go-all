"""NODE-WZ: «Поставить выход на свой сервер» of the wizard's stage «Выходы» — the panel's window «Добавить ноду выхода»
(pages/nodes.js, one file) on the wizard's page. The API: /api/setup/ux/nodes… — the panel's handlers
(kaskad.panel.nodes) behind the wizard's session, with the same checks as the panel's: the session (the wizard's, its
password set), X-Kaskad-Admin, the Origin — a write needs it present and our own; the root password only as a
text/plain body streamed into a buffer. A real panel server and a real session process (tests/nodes_world.py) as in
tests/panel/test_panel_nodes.py; the window itself in a real Chrome on the mock (tests/setup/node_wz_check.mjs)."""

import json
import os
import re
import shutil
import subprocess
import unittest
from unittest import mock

from kaskad.gw.nodes import web as nweb
from kaskad.i18n import tr
from kaskad.panel import nodes as pnodes
from kaskad.setup import model, steps, web
from tests import nodes_world as nw
from tests.panel.test_panel_nodes import NodesWebCase, WHAT
from tests.setup.test_setup_web import PW, SetupWebCase, slurp
from tests.test_qs330_e import WizardCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


def dict_of(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return dict((k, json.loads('"%s"' % v)) for k, v in re.findall(r'(?m)^\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)"', f.read()))


class WizardNodesCase(SetupWebCase, NodesWebCase):
    """The wizard's session and the node world together (both are PanelCase: one server)."""

    def origin(self):
        return "http://127.0.0.1:%d" % self.port

    def wcall(self, method, path, body=None, tok=None, origin=True, **kw):
        h = dict(kw.pop("headers", {}) or {})
        if origin is True:
            h["Origin"] = self.origin()
        elif origin:
            h["Origin"] = origin
        return self.scall(method, path, body, cookie=tok, headers=h, **kw)

    def signed_in(self, tok=None):
        if tok is None:
            tok, _, _ = self.enter()
        tok, _ = self.setup_cookie(self.scall("POST", "/api/setup/step/password", {"password": PW}, cookie=tok))
        self.assertTrue(tok)
        return tok

    def wstate(self, tok, sid, step, timeout=30.0):
        import time
        end = time.time() + timeout
        while True:
            r = self.wcall("POST", "/api/setup/ux/nodes/add/state", {"sid": sid}, tok)
            self.assertEqual(r.status, 200, r)
            st = r.json()["state"]
            if st["step"] == step or st["step"] in nweb.FINAL or time.time() > end:
                self.assertEqual(st["step"], step, (st, self.child_err()))
                return st
            time.sleep(0.05)


class RoutesTest(WizardNodesCase):

    def test_the_checks_of_the_panel(self):
        add = "/api/setup/ux/nodes/add"
        body = {"host": nw.HOST, "port": 22, "auth": "password"}
        # no session of the wizard — nothing (the tunnel of the panel is no session here)
        self.assertEqual(self.wcall("POST", add, body).status, 401)
        self.assertEqual(self.wcall("GET", "/api/setup/ux/nodes").status, 401)
        # the session of the link, the password of the panel not set yet — as every long step: «Вход» first
        link_tok, _, _ = self.enter()
        r = self.wcall("POST", add, body, link_tok)
        self.assertEqual((r.status, r.json()["data"]["reason"]), (409, "password_first"))
        tok = self.signed_in(link_tok)
        # the session, X-Kaskad-Admin — but no Origin: refused (the panel's page always sends one with a POST)
        r = self.wcall("POST", add, body, tok, origin=False)
        self.assertEqual(r.status, 403, r)
        r = self.wcall("POST", add, body, tok, origin="null")
        self.assertEqual(r.status, 403, r)
        r = self.wcall("POST", add, body, tok, origin="https://evil.example.com")
        self.assertEqual(r.status, 403, r)
        r = self.wcall("POST", add, body, tok, csrf=False)
        self.assertEqual(r.status, 403, r)
        r = self.wcall("POST", "/api/setup/ux/nodes/add/password", tok=tok, origin=False, raw_body=b"x\ny",
                       headers={"Content-Type": "text/plain"})
        self.assertEqual(r.status, 403, r)
        self.assertEqual(self.launched, [])                       # none of these started an add session
        # the panel's own routes are not under the secret path of the wizard
        self.assertEqual(self.wcall("POST", "/api/gw/nodes/add", body, tok).status, 404)
        self.assertEqual(self.wcall("GET", "/api/gw/nodes", None, tok).status, 404)
        # what the window may not do from the wizard: the access of the products (secrets), the removal
        self.assertEqual(self.wcall("POST", "/api/setup/ux/nodes/n-0000abcd/access", {}, tok).status, 404)
        self.assertEqual(self.wcall("POST", "/api/setup/ux/nodes/n-0000abcd/del", {}, tok).status, 404)
        # all right — the session of the add starts
        r = self.wcall("POST", add, body, tok)
        self.assertEqual(r.status, 200, r)
        self.assertRegex(r.json()["sid"], r"\A[0-9a-f]{64}\Z")
        self.assertEqual(len(self.launched), 1)
        self.assertEqual(self.wcall("GET", "/api/setup/ux/nodes", None, tok, origin=False).json()["add"]["host"], nw.HOST)

    def test_the_password_streams_and_the_node_is_installed(self):
        tok = self.signed_in()
        r = self.wcall("POST", "/api/setup/ux/nodes/add", {"host": nw.HOST, "port": 22, "auth": "password"}, tok)
        self.assertEqual(r.status, 200, r)
        sid = r.json()["sid"]
        self.wstate(tok, sid, "fp")
        pw = lambda s: self.wcall("POST", "/api/setup/ux/nodes/add/password", tok=tok, raw_body=s.encode("utf-8"),
                                  headers={"Content-Type": "text/plain; charset=utf-8"})
        self.assertEqual(pw(sid + "\n" + nw.PASSWORD).json()["code"], "password_first")      # before «Совпадает»
        r = self.wcall("POST", "/api/setup/ux/nodes/add/answer", {"sid": sid, "step": "fp", "value": 1}, tok)
        self.assertEqual(r.status, 200, r)
        self.wstate(tok, sid, "password")
        bufs, real = [], pnodes._read_body

        def spy(req):
            self.assertIsNotNone(req.rfile)                   # streamed: the server did not read it into a str
            buf, n = real(req)
            bufs.append(buf)
            return buf, n
        with mock.patch.object(pnodes, "_read_body", spy):
            r = pw(sid + "\n" + nw.PASSWORD)
        self.assertEqual(r.status, 200, r)
        self.assertEqual([b for b in bufs if any(b)], [])     # zeroed
        self.wstate(tok, sid, "what")
        r = self.wcall("POST", "/api/setup/ux/nodes/add/answer", {"sid": sid, "step": "what", "value": WHAT}, tok)
        self.assertEqual(r.status, 200, r)
        st = self.wstate(tok, sid, "started")
        from kaskad.gw.nodes import flow
        flow.run(st["iid"])
        n = self.wcall("GET", "/api/setup/ux/nodes", None, tok, origin=False).json()["nodes"][0]
        self.assertEqual((n["state"], n["ring"]["stage"]), ("ready", 5))
        self.assertEqual(len(n["exits"]), 1)
        # the exit of the node is in the step «exits» of the wizard: «Дальше» opens as after a key. The pool of the node
        # world is FakeHooks (the node's service gave it the ids) — the rows of the pool are made of them here, the
        # mark of the node (source) comes from the real store of the nodes
        from kaskad.gw import ops as gops
        from kaskad.gw.nodes import store as nstore
        ids = ["e-%010x" % (i + 1) for i in range(self.nw.hooks.n)]
        rows = lambda runner, st=None, roles=("abroad",): [
            {"id": i, "usable": True, "enabled": True, "source": nstore.owners().get(i)} for i in ids]
        with mock.patch.object(gops, "exits_view", rows):
            ex = self.wcall("POST", "/api/setup/step/exits", {}, tok).json()
        self.assertEqual([e["id"] for e in ex["data"]["exits"]], [n["exits"][0]["id"]])
        self.assertEqual(ex["data"]["exits"][0]["source"], {"kind": "node", "id": n["id"]})
        for blob in (slurp(model.path()), slurp(os.path.join(self.path("/var/log"), "kaskad.log")), self.child_err()):
            self.assertNotIn(nw.PASSWORD, blob)
        r = self.wcall("POST", "/api/setup/ux/nodes/%s/retry" % n["id"], {}, tok, origin=False)
        self.assertEqual(r.status, 403)                        # «Проверить снова» — the same checks

    def test_a_refusal_by_the_record_names_no_button(self):
        """Review 3.3.7.23 (e): the address is a node of Kaskad already — the wizard's window has no «Удалить ноду» (no
        H.delNode): its words say where the node is deleted (the panel), never «нажмите «Удалить ноду»»."""
        from kaskad.gw.nodes import store
        store.add_node({"id": "n-c9a5bfac", "host": nw.HOST, "port": 22, "state": "ready", "enrolled": True, "code": None,
                        "detail": {}, "products": [{"id": "goamnezia", "version": "1.0.14", "mode": "lite"}], "exits": [],
                        "name": "Стокгольм"})
        tok = self.signed_in()
        r = self.wcall("POST", "/api/setup/ux/nodes/add", {"host": nw.HOST, "port": 22, "auth": "password"}, tok)
        self.assertEqual(r.status, 200, r)
        st = self.wstate(tok, r.json()["sid"], "refused")
        self.assertEqual((st["code"], st["record"]), ("E_PRODUCT_PRESENT", "n-c9a5bfac"))
        self.assertIn("«Стокгольм»", st["text"])
        self.assertIn("в панели («Выходы»)", st["text"])
        self.assertNotIn("Удалить ноду", st["text"])
        self.assertNotIn("n-c9a5bfac", st["text"])

    def test_retake_in_the_wizard(self):
        """NODE-RETAKE: the wizard's window asks the same «Забрать её?»; its answer goes by the wizard's route with
        the same checks (its session, X-Kaskad-Admin, our Origin) and takes the node."""
        self.nw.other_gateway()
        tok = self.signed_in()
        sid = self.wcall("POST", "/api/setup/ux/nodes/add", {"host": nw.HOST, "port": 22, "auth": "password"}, tok).json()["sid"]
        self.wstate(tok, sid, "fp")
        self.wcall("POST", "/api/setup/ux/nodes/add/answer", {"sid": sid, "step": "fp", "value": 1}, tok)
        self.wstate(tok, sid, "password")
        self.wcall("POST", "/api/setup/ux/nodes/add/password", tok=tok, raw_body=(sid + "\n" + nw.PASSWORD).encode("utf-8"),
                   headers={"Content-Type": "text/plain; charset=utf-8"})
        st = self.wstate(tok, sid, "retake")
        self.assertEqual(st["options"][0], tr("gw_nodes.ui.retake_yes"))
        yes = {"sid": sid, "step": "retake", "value": 1}
        for kw in ({"origin": False}, {"origin": "https://evil.example.com"}, {"csrf": False}):
            self.assertEqual(self.wcall("POST", "/api/setup/ux/nodes/add/answer", yes, tok, **kw).status, 403, kw)
        self.assertEqual(self.wcall("POST", "/api/setup/ux/nodes/add/answer", yes).status, 401)    # no session
        self.assertEqual(self.wstate(tok, sid, "retake")["step"], "retake")
        r = self.wcall("POST", "/api/setup/ux/nodes/add/answer", yes, tok)
        self.assertEqual(r.status, 200, r)
        self.wstate(tok, sid, "what")
        self.wcall("POST", "/api/setup/ux/nodes/add/answer", {"sid": sid, "step": "what", "value": WHAT}, tok)
        st = self.wstate(tok, sid, "started")
        with open(self.nw.R + "/etc/kaskad-node/node.json") as f:
            self.assertEqual(json.load(f)["nid"], st["node"])

    def test_the_files_of_the_window_answer(self):
        # setup.js loads them on the first press (nodeFiles): «../pages/…» — at the root (_SETUP_SHARED), nodes-host.js —
        # next to the page; as every file of index.html — 200 to a stranger of the public listener
        from urllib.parse import urljoin, urlsplit
        for ref in ("../pages/nodes.js", "../pages/nodes-i18n-ru.js", "../pages/nodes-i18n-en.js", "nodes-host.js"):
            path = urlsplit(urljoin(self.base + "/", ref)).path
            r = self.call("GET", path, tunnel=False)
            self.assertEqual(r.status, 200, ref)
            self.assertIn("javascript", r.headers.get("content-type", ""), ref)
        # the closed root of the open port (3.3.7.5) lets out only the window's files of the panel's pages
        from kaskad.panel import server
        for name in ("/pages/nodes.js", "/pages/nodes-i18n-ru.js", "/pages/nodes-i18n-en.js"):
            self.assertTrue(server._setup_shared(name), name)
        for name in ("/pages/addresses.js", "/pages/nodes-x.js", "/app.js", "/i18n-ru.js"):
            self.assertFalse(server._setup_shared(name), name)

    def test_one_body_limit(self):
        self.assertEqual(web._NODE_PW_MAX, pnodes.PW_BODY_MAX)


class RouteAfterNodeTest(WizardCase):
    """«Через выходы» when the route was «напрямую» and the pool empty: the first exit turns the route to the pool — a key
    (steps «exits-add») and so the exits of a node the window put (they come by its service; the step «exits» sees them)."""

    def test_the_exits_of_a_node_turn_the_route_to_the_pool(self):
        steps.run("exits-choice", {"choice": "direct"}, self.runner)
        steps.run("exits-choice", {"choice": "exits"}, self.runner)
        self.assertTrue(model.load()["answers"]["route_pool_on_add"])
        out = steps.run("exits", {}, self.runner)
        self.assertEqual(self.routed, ["direct"])                         # nothing yet — nothing changes
        self.exits = [{"id": "e-1", "usable": True, "enabled": True, "source": {"kind": "node", "id": "n-0000abcd"}}]
        out = steps.run("exits", {}, self.runner)
        self.assertEqual(self.routed, ["direct", "pool"])
        self.assertEqual(out["data"]["route"]["via"], "pool")
        self.assertFalse(model.load()["answers"]["route_pool_on_add"])
        steps.run("exits", {}, self.runner)
        self.assertEqual(self.routed, ["direct", "pool"])                 # once

    def test_a_route_chosen_by_hand_stays(self):
        self.exits = [{"id": "e-1", "usable": True, "enabled": True}]
        steps.run("exits-choice", {"choice": "direct"}, self.runner)
        steps.run("exits", {}, self.runner)
        self.assertEqual(self.routed, ["direct"])


class SourceTest(unittest.TestCase):
    """One window: the wizard's host gives every component the window calls; the files it loads answer under the secret
    path of the open mode; the texts of the stage RU/EN."""

    def read(self, rel):
        with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
            return f.read()

    def test_the_host_gives_what_the_window_calls(self):
        win, host = self.read("pages/nodes.js"), self.read("setup/nodes-host.js")
        called = set(re.findall(r"\bU\.(\w+)\(", win))
        given = set(re.findall(r"\n      (\w+)\([^)]*\) \{", host))
        self.assertTrue(called)
        self.assertEqual(called - given, set())
        used = set(re.findall(r"\bH\.(\w+)\b", win))
        # onRefused — round 16 (Н-138): the panel puts out its header mark of the refused node; the wizard has none (a no-op).
        # delNode — stand r23 §5e: the panel deletes the node record a refusal names; the wizard has none (no button)
        # Only the panel can offer the provider chooser. The installer starts straight on the SSH form.
        panel_only = {"delNode", "providers", "login", "viewer", "billing", "confirm", "openSsh", "connectAeza",
                      "ipTerms", "ipReport", "pilotViewed"}
        common = {"openDialog", "onClosed", "icon", "isPhone", "groups", "tn", "exits", "fmtDur", "loadExits", "onRefused"}
        self.assertEqual(used, common | panel_only)
        panel = win[win.index("  const panelHost = "):win.index("  window.KaskadNodeAdd = ")]
        for k in used:
            self.assertRegex(panel, r"\b%s:" % k)
        self.assertIn("W.methods = !!(H.providers && H.login &&", win)
        self.assertIn('typeof H.delNode === "function"', win)    # optional: a host without it gets no button
        wiz = self.read("setup/setup.js")
        host_of = wiz[wiz.index("  function nodeHostOf() {"):wiz.index("  function openNodeWin(")]
        for k in panel_only:
            self.assertNotRegex(host_of, r"\b%s:" % k)
        for k in common - {"openDialog", "icon", "isPhone", "fmtDur"}:  # these four — from the kit
            self.assertRegex(host_of, r"\b%s:" % k)
        api = wiz[wiz.index("  const NODE_API = {"):wiz.index("  let nodeHost = null")]
        self.assertEqual(set(re.findall(r"\n    (\w+):", api)), {"list", "add", "state", "answer", "password", "cancel", "retry"})
        self.assertNotIn("access", api)                       # the products' sign-in — shown by the panel only
        self.assertIn('nodeCall("/add/password", text, { text: true })', api)

    def test_shared_files_and_texts(self):
        from kaskad.panel import server
        for f in ("/pages/nodes.js", "/pages/nodes-i18n-ru.js", "/pages/nodes-i18n-en.js"):
            self.assertIn(f, server._SETUP_SHARED)
        self.assertNotIn("/app.js", server._SETUP_SHARED)
        for lang in ("ru", "en"):
            wiz, nodes = dict_of("setup/setup-i18n-%s.js" % lang), dict_of("pages/nodes-i18n-%s.js" % lang)
            for k in ("ex.nodeH", "ex.nodeS", "ex.keysT", "ex.nodeGo", "ex.nodeType", "ex.nodeRun", "ex.nodeFail", "ex.nodeDown", "ex.nodeUp",
                      "ex.nodeSome", "ex.hintNodeRun"):
                self.assertTrue(wiz.get(k), (lang, k))
            self.assertNotIn("ex.nodeT", wiz)                     # the old small row under the key field is gone
            self.assertIn("goAmnezia Pro", wiz["ex.nodeS"])
            self.assertIn("goVLESS", wiz["ex.nodeS"])
            for k in ("nw.retry", "nw.accessPanel"):
                self.assertTrue(nodes.get(k), (lang, k))
        self.assertIn("goAmnezia Pro и goVLESS на нём goKaskad K-3 поставит сам", self.read("ux-i18n-ru.js"))
        self.assertIn("goKaskad K-3 will install goAmnezia Pro and goVLESS on it by itself", self.read("ux-i18n-en.js"))
        self.assertNotIn("это и будет выход", self.read("ux-i18n-ru.js"))


class RefusedRowTest(unittest.TestCase):
    """Н-99 (круг 14): after a refusal the wizard's row said «ставится… 1 из 5» forever (no exits → «ставится»), while
    GET api/setup/ux/nodes said ``state: refused, running: false``. A node that stopped — as the panel's ndBad: halted, or a
    state that is neither the installation nor «ready» — is shown so: the server's words and the code, «Проверить снова»;
    a refusal or a rolled-back installation (nothing of Kaskad left on the node) opens the window on the same address (a
    new session; flow._same_host drops the record of the refusal), a halted service is retried (flow.retry); the hint of
    «Дальше» never waits for such a node."""

    @unittest.skipUnless(shutil.which("node"), "нет node")
    def test_the_row_of_a_node_that_stopped(self):
        from tests import jsparts
        with open(os.path.join(STATIC, "setup", "setup.js"), encoding="utf-8") as f:
            src = f.read()
        parts = [jsparts.const(src, "ND_GOING"), jsparts.const(src, "nodeBad"), jsparts.function(src, "nodeUxRow")]
        script = """
const arr = (v) => (Array.isArray(v) ? v : []);
const t = (k, v) => k + (v ? JSON.stringify(v) : "");
const tn = (k, n) => k + ":" + n;
const calls = [];
const NODE_API = { retry: (id) => { calls.push(["retry", id]); return Promise.resolve(); } };
const reload = () => {}, toast = () => {};
const openNodeWin = (o) => { calls.push(["win", o]); };
%s
const pool = { exits: [{ id: "e1", usable: true }] };
const rows = [
  { id: "n-00000001", host: "192.0.2.40", port: 22, state: "refused", code: "E_PKG_CHECKSUM", running: false, halted: false, ring: null, exits: [], products: [],
    text: "отказ, на ноде ничего не менялось: Установочные файлы повреждены (goinstaller)." },
  { id: "n-00000002", host: "192.0.2.41", port: 2222, state: "failed", code: "E_INSTALL_FAILED", running: false, halted: false, exits: [], products: [], text: "не поставилась: x" },
  { id: "n-00000003", host: "192.0.2.42", port: 22, state: "stuck", code: "E_ROLLBACK_FAILED", running: false, halted: true, exits: [], products: [], text: "нужна помощь: y" },
  { id: "n-00000004", host: "192.0.2.43", port: 22, state: "installing", running: true, halted: false, ring: { stage: 3 }, exits: [], products: [] },
  { id: "n-00000005", host: "192.0.2.44", port: 22, state: "ready", running: false, halted: false, exits: [{ id: "e1", name: "AWG" }], products: [] },
  { id: "n-00000006", host: "192.0.2.45", port: 22, state: "refused", code: "E_X", running: false, halted: false, exits: [], products: [], text: "" },
].map((n) => nodeUxRow(n, pool));
rows.forEach((r) => { if (r.retry) r.retry(); });
console.log(JSON.stringify({ rows: rows.map((r) => [r.status, r.statusText, r.retryText || "", !!r.retry]), calls,
  bad: [{ state: "refused" }, { state: "failed" }, { state: "installing" }, { state: "ready" }, { state: "purging" }, { halted: true, state: "legs" }, {}].map(nodeBad) }));
""" % "\n".join(parts)
        res = subprocess.run(["node", "-e", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(res.returncode, 0, res.stderr.decode("utf-8", "replace")[-1500:])
        out = json.loads(res.stdout.decode("utf-8").strip().splitlines()[-1])
        refused, failed, stuck, going, ready, bare = out["rows"]
        self.assertEqual(refused, ["err", "отказ, на ноде ничего не менялось: Установочные файлы повреждены (goinstaller). · E_PKG_CHECKSUM",
                                   "ex.nodeAgain", True])
        self.assertEqual(failed[0], "err")
        self.assertTrue(failed[1].endswith(" · E_INSTALL_FAILED"), failed)
        self.assertEqual(stuck[:3], ["err", "нужна помощь: y · E_ROLLBACK_FAILED", "ex.nodeAgain"])
        self.assertEqual(going[:2], ["wait", 'ex.nodeRun{"n":3}'])
        self.assertEqual(ready[0], "ok")
        self.assertEqual(bare[:2], ["err", "ex.nodeFail · E_X"])
        # refused / failed — the window on the same address (port kept); halted — the service's «Проверить снова»
        self.assertEqual(out["calls"], [["win", {"again": {"host": "192.0.2.40", "port": 22}}],
                                        ["win", {"again": {"host": "192.0.2.41", "port": 2222}}],
                                        ["retry", "n-00000003"],
                                        ["win", {"again": {"host": "192.0.2.45", "port": 22}}]])
        self.assertEqual(out["bad"], [True, True, False, False, False, True, False])
        # «Дальше»: its hint waits only for a node that is going and has not stopped
        self.assertIn("const nodeRun = nodesList().some((n) => n.running && !nodeBad(n));", src)
        for lang in ("ru", "en"):
            wiz = dict_of("setup/setup-i18n-%s.js" % lang)
            self.assertEqual(wiz["ex.nodeAgain"], {"ru": "Проверить снова", "en": "Check again"}[lang])
        # the list row takes its own label of the link (ux.js), the window takes {again: {host, port}} and starts
        with open(os.path.join(STATIC, "ux.js"), encoding="utf-8") as f:
            ux = f.read()
        self.assertIn("text: row.retryText || t(lang, 'ei.retry')", ux)
        with open(os.path.join(STATIC, "pages", "nodes.js"), encoding="utf-8") as f:
            win = f.read()
        self.assertIn("if (again) start(W);", win)
        self.assertIn('window.KaskadNodeAdd.open(nodeHost, again);', src)


CHECK = os.path.join(ROOT, "tests", "setup", "node_wz_check.mjs")


@unittest.skipUnless(shutil.which("node"), "нет node")
class BrowserTest(unittest.TestCase):
    """The wizard on the mock in a real Chrome: the button of the stage opens the panel's window (three steps, the page
    under it inert, Esc closes, the focus back on the button); the root password goes text/plain to …/add/password;
    a node installing — «Дальше» closed with its hint; its exits in the pool — «Дальше» open."""

    def test_the_wizard_opens_the_window_and_the_exits_open_next(self):
        from tests.test_qs333_layout import _server, browser_missing
        why = browser_missing()
        if why:
            self.skipTest(why)
        for lang in ("ru", "en"):
            r = subprocess.run(["node", CHECK, _server(), lang], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
            out = r.stdout.decode("utf-8", "replace").strip().splitlines()
            self.assertTrue(out, r.stderr.decode("utf-8", "replace")[-800:])
            got = json.loads(out[-1])
            if got.get("skip"):
                self.skipTest(got["skip"])
            nodes, wiz = dict_of("pages/nodes-i18n-%s.js" % lang), dict_of("setup/setup-i18n-%s.js" % lang)
            self.assertEqual(got["errors"], [], lang)
            # owner 12.11: the node first — its card with the primary button, the hostings, then «Уже есть ключ или
            # подписка?» as one row; the key field collapsed, a press opens it; keys added already — open by itself
            lay = got["layout"]
            self.assertEqual((lay["order"], lay["goInCard"], lay["primary"], lay["oldRow"]), (True, True, True, False), lang)
            self.assertEqual((lay["title"], lay["keysT"]), (wiz["ex.nodeH"], wiz["ex.keysT"]), lang)
            self.assertEqual((lay["aria"], lay["closed"]), ("false", True), lang)
            self.assertEqual(lay["expand"], {"shown": True, "aria": "true"}, lang)
            self.assertEqual(got["keyed"], {"open": True, "aria": "true"}, lang)
            self.assertTrue(got["done"]["inCard"], lang)                  # the list «Добавлено» — in the node's card
            o = got["open"]
            self.assertEqual((o["dlg"], o["title"], o["steps"], o["inert"]), (True, nodes["nw.title"], 3, True), lang)
            self.assertEqual(o["button"], wiz["ex.nodeGo"])
            self.assertEqual((got["esc"]["dlg"], got["esc"]["inert"], got["esc"]["focus"]), (False, False, "ex-node-go"), lang)
            pw = got["password"]
            self.assertEqual((pw["ct"], pw["admin"], pw["sid"]), ("text/plain; charset=utf-8", "1", True), lang)
            self.assertTrue(pw["url"].endswith("api/setup/ux/nodes/add/password"), pw)
            self.assertTrue(got["what"], lang)                           # the window went on to «Что ставим»
            run, done = got["run"], got["done"]
            self.assertEqual((run["next"], run["hint"]), (True, wiz["ex.hintNodeRun"]), lang)
            self.assertIn(wiz["ex.nodeType"], run["row"])
            self.assertEqual(done["next"], False, lang)
            self.assertEqual(done["hint"], "", lang)
            # Н-99: a refusal — its words and code, «Проверить снова» opens the window on the same address; «Дальше» does not
            # wait for the node
            ref = got["refused"]
            self.assertEqual((ref["next"], ref["hint"]), (True, wiz["ex.hintNoKeys"]), lang)
            self.assertIn("E_PKG_CHECKSUM", ref["row"])
            self.assertNotIn(wiz["ex.nodeRun"].split("…")[0], ref["row"])
            self.assertEqual(ref["link"], wiz["ex.nodeAgain"], lang)
            self.assertEqual(ref["win"], {"addr": True, "fp": True}, lang)
