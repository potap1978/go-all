"""Wave 1 · Round 2 · Stream 1D tests:
  - [q05]+[q06] Forwards UI: Edit modal (PUT /api/forwards/<proto>/<port>), iOS inputmode="url", IPv6 validation & badge
  - [q33] Onboarding tour auto-close on outside click (preserving Back/Next/Skip and Escape)
  - [q36] Calm temporary self-signed IP-certificate copy (i18n + setup-i18n)
  - [q10] Quick Start Keenetic / Netcraze native AmneziaWG 3.1 on KeeneticOS 5.2+
  - [q43] Server sizing formula (1+1 min, 1+2 recommended) in AGENT_GUIDE.md, guide.{ru,en}.sh, GUIDE-44-UPDATES-34.md,
          plus humanized CLI error messages in catalog/{ru,en}/cli.json.
"""

import json
import os
import re
import shutil
import subprocess
import unittest

from tests import jsparts

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def _run_node(code):
    r = subprocess.run(["node", "-"], input=code.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    if r.returncode != 0:
        raise AssertionError("node failed (%d): %s" % (r.returncode, r.stderr.decode("utf-8", "replace")))
    lines = [ln for ln in r.stdout.decode("utf-8").splitlines() if ln.strip()]
    return json.loads(lines[-1])


def _load_js_dict(rel_path, var_name):
    src = _read(*rel_path)
    if not HAS_NODE:
        raise unittest.SkipTest("node is required")
    return _run_node("global.window = {};\n%s\nconsole.log(JSON.stringify(window.%s));" % (src, var_name))


class ForwardsUiTest(unittest.TestCase):
    def setUp(self):
        self.app = _read("lib", "kaskad", "panel", "static", "app.js")
        self.mock = _read("lib", "kaskad", "panel", "static", "dev-mock.js")
        self.setup = _read("lib", "kaskad", "panel", "static", "setup", "setup.js")
        self.css = _read("lib", "kaskad", "panel", "static", "styles.css")

    def test_api_edit_route_and_mock_handler(self):
        self.assertIn(
            'edit: (proto, port, b) => request("PUT", "/api/forwards/" + enc(proto) + "/" + enc(port), b)',
            self.app,
        )
        self.assertIn('method === "PUT" && (m = /^\\/api\\/forwards\\/(tcp|udp)\\/([0-9]{1,5})$/.exec(path))', self.mock)
        self.assertIn("2001:db8::50", self.mock)

    def test_edit_action_and_ipv6_badge_in_desktop_and_phone(self):
        self.assertIn("function openEditForward(f)", self.app)
        self.assertIn("API.forwards.edit(f.proto, f.port, payload)", self.app)
        self.assertGreaterEqual(self.app.count("openEditForward(f)"), 2)
        self.assertIn('U.btn(t("fw.edit"), "tertiary", () => openEditForward(f))', self.app)
        self.assertIn('title: t("fw.edit")', self.app)
        self.assertIn("function fwV6Chip()", self.app)
        self.assertIn('U.chip("IPv6"', self.app)
        self.assertIn(".gx-fw-dest", self.css)
        self.assertIn(".gx-fw-v6", self.css)

    def test_ios_ip_inputs_never_use_numeric_or_decimal(self):
        # Forwards add + edit IP inputs must use type="text" + inputmode="url" (dots and colons on iOS)
        add_block = self.app[self.app.index("function openAddForward()"):self.app.index("function openEditForward(f)")]
        edit_block = self.app[self.app.index("function openEditForward(f)"):self.app.index("function delForward(f)")]
        for name, blk in (("add", add_block), ("edit", edit_block)):
            m = re.search(r"const toIn = U\.input\(\{([^\n]+)\}\);", blk)
            self.assertIsNotNone(m, name)
            opts = m.group(1)
            self.assertIn('type: "text"', opts, name)
            self.assertIn('im: "url"', opts, name)
            self.assertNotIn('im: "numeric"', opts, name)
            self.assertNotIn('im: "decimal"', opts, name)
            self.assertIn("max: 48", opts, name)
        # Quick Start forward IP input also uses inputmode="url"
        m_qs = re.search(r'input\("fw-to",[^\n]+\{([^\n]+)\}\)', self.setup)
        self.assertIsNotNone(m_qs)
        self.assertIn('mode: "url"', m_qs.group(1))
        self.assertNotIn('mode: "decimal"', m_qs.group(1))
        self.assertNotIn('mode: "numeric"', m_qs.group(1))
        # Panel host/IP inputs also use inputmode="url"
        self.assertIn('aria: t("ov.hostLabel"), ph: t("ov.hostPh"), max: 253, mono: true, im: "url"', self.app)
        self.assertIn('value: v.host, mono: true, im: "url", ph: "203.0.113.5"', self.app)

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_ipv4_and_ipv6_validators_in_app_and_setup(self):
        # Extract the exact validator helpers from app.js and execute them in Node.js
        i = self.app.index("const IPV4 =")
        j = self.app.index("function fwV6Chip()", i)
        helpers = self.app[i:j]
        code = helpers + """
const validCases = [
  "203.0.113.5",
  "192.0.2.1",
  "2001:db8::1",
  "2001:db8::50",
  "::1",
  "::ffff:203.0.113.5",
  "2001:0db8:85a3:0000:0000:8a2e:0370:7334",
  "fe80::1",
  "fd00:1234::abcd"
];
const invalidCases = [
  "",
  "999.0.0.1",
  "203.0.113",
  "203.0.113.5:443",
  "example.com",
  "2001:db8:::1",
  "2001:db8::1::2",
  "2001:db8::1:2:3:4:5:6",
  ":2001:db8::1",
  "2001:db8::1:",
  "2001:db8::/64",
  "fe80::1%eth0",
  "::ffff:999.0.0.1",
  "gggg::1",
  "[2001:db8::1]"
];
const out = {
  valid: validCases.map((x) => [x, validForwardIp(x)]),
  invalid: invalidCases.map((x) => [x, validForwardIp(x)]),
  v6Only: [isIpv6("203.0.113.5"), isIpv6("2001:db8::50"), isIpv6("::1")],
  norm: [normFwIp("[2001:db8::50]"), normFwIp(" 203.0.113.5 "), normFwIp("[bad]")],
  dest: [fwDest("203.0.113.5", 443), fwDest("2001:db8::50", 443)]
};
console.log(JSON.stringify(out));
"""
        res = _run_node(code)
        for ip, ok in res["valid"]:
            self.assertTrue(ok, "expected valid IP: %s" % ip)
        for ip, ok in res["invalid"]:
            self.assertFalse(ok, "expected invalid IP: %s" % ip)
        self.assertEqual(res["v6Only"], [False, True, True])
        self.assertEqual(res["norm"], ["2001:db8::50", "203.0.113.5", "[bad]"])
        self.assertEqual(res["dest"], ["203.0.113.5:443", "[2001:db8::50]:443"])

        # Also execute setup.js IPv4/IPv6 helpers in Node.js
        si = self.setup.index("const isIpv4 =")
        sj = self.setup.index("const isPort =", si)
        shelpers = self.setup[si:sj]
        sres = _run_node(shelpers + """
const ip = () => "192.0.2.67";
console.log(JSON.stringify({
  ingress: [fwEntrance("192.0.2.4", 443), fwEntrance("2001:db8::4", 8443, {data: {ip6: "2001:db8::67"}}),
            fwEntrance("2001:db8::4", 8443, {data: {ip6: ""}}), fwEntrance("2001:db8::4", 8443)],
  v4: isIp("192.0.2.4"),
  v6: isIp("2001:db8::4"),
  bad: isIp("2001:db8:::4"),
  dest: [fwDest("192.0.2.4", 443), fwDest("2001:db8::4", 443)]
}));
""")
        self.assertTrue(sres["v4"])
        self.assertEqual(sres["ingress"], ["192.0.2.67:443", "[2001:db8::67]:8443", "", ""])
        self.assertTrue(sres["v6"])
        self.assertFalse(sres["bad"])
        self.assertEqual(sres["dest"], ["192.0.2.4:443", "[2001:db8::4]:443"])

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_dev_mock_put_forward_updates_and_validates(self):
        i = self.mock.index('if (method === "PUT" && (m = /^\\/api\\/forwards\\/(tcp|udp)\\/([0-9]{1,5})$/.exec(path)))')
        j = self.mock.index('if (method === "DELETE" && (m = /^\\/api\\/forwards\\/(tcp|udp)\\/(\\d+)$/.exec(path)))', i)
        handler = self.mock[i:j]
        code = """
var LEGACY = false;
var VL_EN = false;
var ML = function (ru, en) { return VL_EN ? en : ru; };
function httpErr(status, text, code, data) { var e = new Error(text); e.http = status; e.code = code; e.data = data; return e; }
var bumped = 0;
function bump() { bumped++; }
var db = { forwards: [{ proto: "tcp", port: 443, to: "203.0.113.50", to_port: 443, name: "Old", origin: "k3", added: "2026-09-10T10:00:00Z" }] };
function callPut(path, body) {
  var method = "PUT", m;
""" + handler + """
  return null;
}
var okV6 = callPut("/api/forwards/tcp/443", { to: "2001:db8::99", to_port: 8443, name: "New v6" });
var badIpErr = null;
try { callPut("/api/forwards/tcp/443", { to: "bad:ip", to_port: 443 }); } catch (e) { badIpErr = e.http; }
var badPortErr = null;
try { callPut("/api/forwards/tcp/443", { to: "2001:db8::99", to_port: 70000 }); } catch (e) { badPortErr = e.http; }
var goneErr = null;
try { callPut("/api/forwards/udp/9999", { to: "203.0.113.5", to_port: 443 }); } catch (e) { goneErr = [e.http, !!(e.data && e.data.gone)]; }
console.log(JSON.stringify({ okV6: okV6, row: db.forwards[0], bumped: bumped, badIpErr: badIpErr, badPortErr: badPortErr, goneErr: goneErr }));
"""
        res = _run_node(code)
        self.assertTrue(res["okV6"]["ok"])
        self.assertEqual(res["okV6"]["warnings"], [])
        self.assertEqual(res["okV6"]["previous"]["to"], "203.0.113.50")
        self.assertTrue(res["okV6"]["changed"])
        self.assertNotIn("apply", res["okV6"])
        self.assertEqual(res["row"]["to"], "2001:db8::99")
        self.assertEqual(res["row"]["to_port"], 8443)
        self.assertEqual(res["row"]["name"], "New v6")
        self.assertEqual(res["bumped"], 1)
        self.assertEqual(res["badIpErr"], 400)
        self.assertEqual(res["badPortErr"], 400)
        self.assertEqual(res["goneErr"], [404, True])

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_add_confirms_existing_destination_before_put_and_keeps_force_for_listeners(self):
        start = self.app.index("async function submit()", self.app.index("function openAddForward()"))
        end = self.app.index("function openEditForward(f)", start)
        submit = jsparts.const(self.app, "fwExpected") + "\n" + self.app[start:end].rsplit("}", 1)[0]
        start = self.mock.index('if (method === "POST" && path === "/api/forwards") {')
        end = self.mock.index('if (method === "DELETE"', start)
        handlers = self.mock[start:end]
        result = _run_node("""
const ML = (ru, en) => en, LEGACY = false, bump = () => {};
const t = (key, args) => args || key, fwDest = (to, p) => (to.includes(":") ? "[" + to + "]" : to) + ":" + p;
const db = { forwards: [{ proto: "tcp", port: 9443, to: "2001:db8::50", to_port: 443, name: "Keep" }] };
const calls = [], prompts = [], messages = [], choices = [false, true, true];
let expected;
const confirmDialog = async o => { prompts.push(o); return choices.shift(); };
const d = { close() {} };
const act = async (fn, opts) => {
  try { const r = await fn(); messages.push(opts.ok); return r; }
  catch (e) { if (!await opts.onError(e)) throw e; return null; }
};
const httpErr = (http, msg, code, data) => ({ http, code, data, message: msg });
function request(method, path, body) {
  calls.push([method, path, !!body.force]);
  if (method === "PUT") expected = body.expected;
  let m;
""" + handlers + """
}
const API = {forwards: {
  add: b => request("POST", "/api/forwards", b),
  edit: (proto, port, b) => request("PUT", "/api/forwards/" + proto + "/" + port, b)
}};
const body = {proto: "tcp", port: "9443", to: "203.0.113.8", to_port: "8844", name: ""};
""" + submit + """
(async () => {
  await submit();
  const cancelled = db.forwards[0].to;
  await submit();
  body.port = "22";
  await submit();
  console.log(JSON.stringify({calls, prompts, messages, expected, cancelled, rows: db.forwards}));
})();
""")
        self.assertEqual(result["cancelled"], "2001:db8::50")
        self.assertEqual(result["expected"], {"to": "2001:db8::50", "to_port": 443, "name": "Keep"})
        self.assertEqual(result["calls"], [
            ["POST", "/api/forwards", False], ["POST", "/api/forwards", False],
            ["PUT", "/api/forwards/tcp/9443", False],
            ["POST", "/api/forwards", False], ["POST", "/api/forwards", True],
        ])
        self.assertEqual(result["messages"], ["fw.saved", "fw.added"])
        self.assertEqual([p["okLabel"] for p in result["prompts"]], ["fw.replace", "fw.replace", "fw.force"])
        self.assertEqual(result["prompts"][0]["text"]["old"], "[2001:db8::50]:443")
        self.assertEqual(result["prompts"][0]["text"]["next"], "203.0.113.8:8844")
        self.assertEqual(result["rows"][1]["name"], "Keep")

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_forwards_i18n_keys_ru_en(self):
        ru = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-ru.js"), "KASKAD_I18N")
        en = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-en.js"), "KASKAD_I18N_EN")
        for k in ("fw.edit", "fw.editTitle", "fw.editSub", "fw.saved", "fw.comment", "fw.toPh", "fw.badIp",
                  "fw.replace", "fw.replaceTitle", "fw.replaceText"):
            self.assertTrue(ru.get(k), k)
            self.assertTrue(en.get(k), k)
        self.assertEqual(ru["fw.edit"], "Редактировать")
        self.assertEqual(en["fw.edit"], "Edit")
        self.assertIn("IPv6", ru["fw.badIp"])
        self.assertIn("IPv6", en["fw.badIp"])
        for d in (ru, en):
            self.assertIn("{p}", d["fw.editSub"])
            self.assertIn("{port}", d["fw.editSub"])


class TourAutoCloseTest(unittest.TestCase):
    def setUp(self):
        self.app = _read("lib", "kaskad", "panel", "static", "app.js")

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_tour_auto_closes_on_outside_click_and_keeps_inside_and_escape(self):
        i = self.app.index("  function tourOpen(")
        j = self.app.index("  async function tourFinish()", i)
        # Extract tourOpen, tourKey, tourOutClick, tourClose
        op = self.app[self.app.index("  function tourOpen("):self.app.index("  function tourStep(")]
        tail = self.app[self.app.index("  function tourKey("):j]
        code = """
const listeners = { doc: [], win: [] };
function makeNode(cls, children) {
  const node = {
    className: cls || "",
    children: children || [],
    style: {},
    removed: false,
    focused: false,
    classList: { add() {}, remove() {} },
    append(...xs) { this.children.push(...xs); },
    remove() { this.removed = true; },
    focus() { this.focused = true; },
    contains(t) {
      if (t === this) return true;
      return this.children.some((c) => c && typeof c.contains === "function" && c.contains(t));
    },
    closest(sel) {
      if (sel === ".kk-tour" && String(this.className).indexOf("kk-tour") >= 0) return this;
      return this._parent ? this._parent.closest(sel) : null;
    }
  };
  node.children.forEach((c) => { if (c && typeof c === "object") c._parent = node; });
  return node;
}
function el(tag, attrs, ...kids) {
  const flat = kids.flat().filter(Boolean);
  const n = makeNode((attrs && attrs.class) || "", flat);
  n.tag = tag;
  n.onclick = attrs && attrs.onclick;
  return n;
}
const txt = (s) => ({ text: s, contains: () => false });
const icon = () => makeNode("gi", []);
const t = (k) => k;
const apeButton = () => makeNode("kk-ape", []);
const TOUR = [["overview", "t1", "d1"], ["forwards", "t2", "d2"]];
const layerStack = [];
let tour = null;
let stepCalls = [];
let doneCalls = [];
const API = { intro: { done: (v) => { doneCalls.push(v); return Promise.resolve(); } } };
const $ = () => null;
const tourPlace = () => {};
const tourFit = () => {};
const tourStep = (idx) => { stepCalls.push(idx); if (tour) tour.i = idx; };
const tourFinish = () => {};
const tourBtn = (cls, kind, onClick) => el("button", { class: cls, onclick: onClick });
global.window = {
  addEventListener(ev, fn, cap) { listeners.win.push([ev, fn, !!cap]); },
  removeEventListener(ev, fn, cap) { listeners.win = listeners.win.filter((x) => !(x[0] === ev && x[1] === fn && x[2] === !!cap)); }
};
global.document = {
  body: makeNode("body", []),
  documentElement: { classList: { add() {}, remove() {} } },
  fonts: { ready: Promise.resolve() },
  addEventListener(ev, fn, cap) { listeners.doc.push([ev, fn, !!cap]); },
  removeEventListener(ev, fn, cap) { listeners.doc = listeners.doc.filter((x) => !(x[0] === ev && x[1] === fn && x[2] === !!cap)); }
};
""" + op + "\n" + tail + """
function fireClick(target) {
  let prevented = false, stopped = false;
  const ev = { target, defaultPrevented: false, preventDefault() { prevented = true; this.defaultPrevented = true; }, stopPropagation() { stopped = true; } };
  listeners.doc.slice().filter((x) => x[0] === "click").forEach((x) => x[1](ev));
  return { prevented, stopped };
}
function fireKey(key) {
  let prevented = false;
  const ev = { key, defaultPrevented: false, preventDefault() { prevented = true; this.defaultPrevented = true; } };
  listeners.doc.slice().filter((x) => x[0] === "keydown").forEach((x) => x[1](ev));
  return { prevented };
}
// 1. Open tour; clicking Back/Next inside .kk-tour keeps tour open
tourOpen({});
const openBox = tour.box;
const insideBtn = tour.parts.next;
insideBtn._parent = openBox;
const insideRes = fireClick(insideBtn);
const stayedOpenAfterInside = !!tour;

// 2. Clicking a nav item outside .kk-tour closes tour cleanly without blocking the click
const navItem = makeNode("kk-nav-item", []);
const outsideRes = fireClick(navItem);
const closedAfterOutside = !tour && openBox.removed === true;
const listenersAfterClose = listeners.doc.length;
const doneAfterOutside = doneCalls.length;

// 3. Re-open and verify Escape still closes the tour
tourOpen({});
const escRes = fireKey("Escape");
const closedAfterEsc = !tour && doneCalls.length === 2 && listeners.doc.length === 0;

console.log(JSON.stringify({
  stayedOpenAfterInside,
  insideRes,
  closedAfterOutside,
  outsideRes,
  listenersAfterClose,
  doneAfterOutside,
  escRes,
  closedAfterEsc
}));
"""
        res = _run_node(code)
        self.assertTrue(res["stayedOpenAfterInside"])
        self.assertFalse(res["insideRes"]["prevented"])
        self.assertTrue(res["closedAfterOutside"])
        self.assertFalse(res["outsideRes"]["prevented"])
        self.assertFalse(res["outsideRes"]["stopped"])
        self.assertEqual(res["listenersAfterClose"], 0)
        self.assertEqual(res["doneAfterOutside"], 1)
        self.assertTrue(res["escRes"]["prevented"])
        self.assertTrue(res["closedAfterEsc"])


class CalmIpCertCopyTest(unittest.TestCase):
    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_no_alarming_not_secure_copy_in_panel_and_setup(self):
        panel_ru = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-ru.js"), "KASKAD_I18N")
        panel_en = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-en.js"), "KASKAD_I18N_EN")
        setup_ru = _load_js_dict(("lib", "kaskad", "panel", "static", "setup", "setup-i18n-ru.js"), "KASKAD_SETUP_I18N")
        setup_en = _load_js_dict(("lib", "kaskad", "panel", "static", "setup", "setup-i18n-en.js"), "KASKAD_SETUP_I18N_EN")

        for text in (panel_ru["site.certSelf"], setup_ru["dm.moveLate"]):
            lo = text.lower()
            self.assertNotIn("не защищено", lo)
            self.assertIn("зашифрован", lo)
            self.assertIn("временн", lo)
        for text in (panel_en["site.certSelf"], setup_en["dm.moveLate"]):
            lo = text.lower()
            self.assertNotIn("not secure", lo)
            self.assertNotIn("isn’t secure", lo)
            self.assertNotIn("isn't secure", lo)
            self.assertNotIn("not private", lo)
            self.assertIn("encrypted", lo)
            self.assertIn("temporary", lo)
        self.assertIn("{d}", setup_ru["dm.moveLate"])
        self.assertIn("{d}", setup_en["dm.moveLate"])


class KeeneticQuickStartTest(unittest.TestCase):
    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_keenetic_52_awg31_hints_in_setup_and_panel(self):
        setup_js = _read("lib", "kaskad", "panel", "static", "setup", "setup.js")
        setup_ru = _load_js_dict(("lib", "kaskad", "panel", "static", "setup", "setup-i18n-ru.js"), "KASKAD_SETUP_I18N")
        setup_en = _load_js_dict(("lib", "kaskad", "panel", "static", "setup", "setup-i18n-en.js"), "KASKAD_SETUP_I18N_EN")
        panel_ru = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-ru.js"), "KASKAD_I18N")
        panel_en = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-en.js"), "KASKAD_I18N_EN")

        self.assertIn('t("pr.awg3Keenetic")', setup_js)
        self.assertIn('t("d.keeneticHint")', setup_js)
        for d in (setup_ru, setup_en):
            for k in ("pr.awg3Keenetic", "d.keeneticHint"):
                self.assertIn("Keenetic / Netcraze", d[k])
                self.assertIn("AmneziaWG 3.1", d[k])
                self.assertIn("KeeneticOS 5.2+", d[k])
        for d in (panel_ru, panel_en):
            self.assertIn("Keenetic / Netcraze", d["ibd.awg3"])
            self.assertIn("KeeneticOS 5.2+", d["ibd.awg3"])


class DocsAndCliErrorsTest(unittest.TestCase):
    def test_server_sizing_formula_in_agent_guide_and_sh_guides(self):
        ag = _read("lib", "kaskad", "mcp", "AGENT_GUIDE.md")
        self.assertIn("1 + 1", ag)
        self.assertIn("1 + 2", ag)
        self.assertIn("1 RU-шлюз", ag)
        self.assertIn("1 RU gateway", ag)

        for lang in ("ru", "en"):
            txt = _read("lib", "kaskad", "i18n", "sh", "guide.%s.sh" % lang)
            m = re.search(r"^M_%s_GUIDE_P1='(.*)'$" % lang, txt, re.M)
            self.assertIsNotNone(m, lang)
            p1 = m.group(1)
            self.assertIn("1 + 1", p1, lang)
            self.assertIn("1 + 2", p1, lang)
            lines = p1.split("\\n")
            self.assertLessEqual(len(lines) + 1, 16, (lang, len(lines) + 1))
            for ln in lines:
                self.assertLessEqual(len(ln.replace("%s", "")), 78, (lang, ln))
            self.assertEqual(p1.count("%s"), 2, lang)

    def test_guide_44_handoff_doc_complete(self):
        candidates = (
            os.path.join(ROOT, "k3", "handoff", "GUIDE-44-UPDATES-34.md"),
            os.path.join(os.path.dirname(ROOT), "handoff", "GUIDE-44-UPDATES-34.md"),
        )
        p = next((c for c in candidates if os.path.isfile(c)), None)
        if p is None and not any(os.path.isdir(os.path.dirname(c)) for c in candidates):
            self.skipTest("k3/handoff workspace directory not present")
        self.assertIsNotNone(p, "missing GUIDE-44-UPDATES-34.md in %r" % (candidates,))
        with open(p, encoding="utf-8") as f:
            txt = f.read()
        for needle in ("1 + 1", "1 + 2", "WhiteVPN v0.9", "KeeneticOS 5.2+", "AmneziaWG 3.1", "IPv6", "Telegram"):
            self.assertIn(needle, txt)

    def test_cli_catalog_errors_humanized_and_paired(self):
        ru = json.loads(_read("lib", "kaskad", "i18n", "catalog", "ru", "cli.json"))
        en = json.loads(_read("lib", "kaskad", "i18n", "catalog", "en", "cli.json"))
        self.assertEqual(sorted(ru), sorted(en))
        self.assertIn("IPv6", ru["cli.fwd.help.to"])
        self.assertIn("IPv6", en["cli.fwd.help.to"])
        for k in ("cli.net.restore_failed", "cli.update.check_failed", "cli.update.check_no_answer",
                  "cli.update.failed", "cli.update.rolled_back", "cli.update.not_found"):
            self.assertGreater(len(ru[k]), 45, (k, ru[k]))
            self.assertGreater(len(en[k]), 45, (k, en[k]))
            self.assertEqual(set(re.findall(r"\{[a-z_]+\}", ru[k])), set(re.findall(r"\{[a-z_]+\}", en[k])), k)


class ReviewFixesW1R2Test(unittest.TestCase):
    """Regression coverage for REV-34-w1-r2 findings S1, S5 (part 2), S6, Z1 (UI), and Z3 (part 1)."""

    def setUp(self):
        self.app = _read("lib", "kaskad", "panel", "static", "app.js")

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_s1_norm_nodes_and_node_access_lock_wiring(self):
        i = self.app.index("  const ndTagsOf =")
        j = self.app.index("  function normExits(", i)
        fn = self.app[i:j]
        code = """
const arr = (v) => (Array.isArray(v) ? v : []);
const isObj = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const num = (v) => (v === null || v === undefined || v === "" ? null : Number(v));
""" + fn + """
const out = normNodes({
  nodes: [{
    id: "n-12345678", host: "203.0.113.20", state: "ready", managed: true,
    has_xui_access: true, xui_panel_port: 2053,
    docker_user_lock: true, docker_user_ports: [51820, 443]
  }]
});
console.log(JSON.stringify(out.nodes[0]));
"""
        node = _run_node(code)
        self.assertTrue(node["hasXuiAccess"])
        self.assertEqual(node["xuiPanelPort"], 2053)
        self.assertTrue(node["dockerUserLock"])
        self.assertEqual(node["dockerUserPorts"], [51820, 443])

        self.assertIn("function openNodeCard(n)", self.app)
        self.assertIn('if (pt && typeof pt.openNode === "function") pt.openNode(n.id, n.host);', self.app)
        self.assertIn("else openNodeAdd({ node: n.id, host: n.host });", self.app)
        nd_sub = self.app[self.app.index("  function ndSub(n)"):self.app.index("  function ndRow(n)")]
        self.assertIn('t("nd.accessLock")', nd_sub)
        self.assertIn("openNodeCard(n)", nd_sub)
        ex_row = self.app[self.app.index("  function exNodeXRow("):self.app.index("  function exitXSub(")]
        self.assertIn('t("nd.accessLock")', ex_row)
        self.assertIn("openNodeCard(n)", ex_row)
        self.assertIn("ndUdpChip()", ex_row)
        nd_row = self.app[self.app.index("  function ndRow(n)"):self.app.index("  function nodesBlock()")]
        self.assertIn("ndUdpChip()", nd_row)

        ru = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-ru.js"), "KASKAD_I18N")
        en = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-en.js"), "KASKAD_I18N_EN")
        self.assertEqual(ru["nd.accessLock"], "Доступ и защита ноды")
        self.assertIn("access & protection", en["nd.accessLock"])
        self.assertEqual(ru["nd.udpLocked"], "UDP закрыт")
        self.assertEqual(en["nd.udpLocked"], "UDP locked")

    @unittest.skipUnless(HAS_NODE, "node is required")
    def test_s5_people_device_sheet_wires_device_subscription(self):
        self.assertIn("function openDeviceSub(d, onSaved)", self.app)
        self.assertIn('if (sr && typeof sr.openDevice === "function") sr.openDevice(d.id, { device: d, onSaved });', self.app)
        od = self.app[self.app.index("  function openDevice(id)"):self.app.index("  async function setAccess(")]
        self.assertIn('t("pp.devSub")', od)
        self.assertIn("openDeviceSub(d,", od)
        ru = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-ru.js"), "KASKAD_I18N")
        en = _load_js_dict(("lib", "kaskad", "panel", "static", "i18n-en.js"), "KASKAD_I18N_EN")
        self.assertEqual(ru["pp.devSub"], "Подписка устройства")
        self.assertEqual(en["pp.devSub"], "Device subscription")

    def test_s6_setup_forward_check_accepts_ipv6_and_brackets_messages(self):
        import ipaddress
        from unittest import mock
        from kaskad import state
        from kaskad.setup import model, steps

        def parse_v4_or_v6(val):
            s = str(val or "").strip()
            if s.startswith("[") and s.endswith("]"):
                s = s[1:-1]
            ip = ipaddress.ip_address(s)
            if ip.is_loopback or ip.is_unspecified:
                raise state.StateError("not allowed")
            return str(ip)

        calls = []
        with mock.patch.object(model, "load", lambda: {"password_set": True, "answers": {"domain_plan": "none"}}), \
                mock.patch.object(model, "update", lambda fn: None), \
                mock.patch.object(state, "parse_target_ip", side_effect=parse_v4_or_v6):
            # UDP IPv6 succeeds (no hardcoded IPv4Address rejection)
            r_udp = steps.run("forward-check", {"to": "2001:db8::5", "to_port": "443", "proto": "udp"}, None)
            self.assertTrue(r_udp["ok"], r_udp)
            self.assertFalse(r_udp["data"]["checked"])

            # TCP IPv6 reachable passes raw IPv6 to socket and brackets [ip6]:port in text
            with mock.patch.object(steps, "_tcp_ms", lambda h, p, timeout=3.0: calls.append((h, p)) or 11):
                r_ok = steps.run("forward-check", {"to": "2001:db8::5", "to_port": "443", "proto": "tcp"}, None)
            self.assertTrue(r_ok["ok"], r_ok)
            self.assertEqual(calls, [("2001:db8::5", 443)])
            self.assertIn("[2001:db8::5]:443", r_ok["text"])

            # TCP IPv6 unreachable brackets [ip6]:port in error text
            def fail_conn(h, p, timeout=3.0):
                raise OSError("refused")
            with mock.patch.object(steps, "_tcp_ms", fail_conn):
                r_err = steps.run("forward-check", {"to": "2001:db8::5", "to_port": "443", "proto": "tcp"}, None)
            self.assertFalse(r_err["ok"])
            self.assertEqual(r_err["error"]["code"], "unreachable")
            self.assertIn("[2001:db8::5]:443", r_err["text"])

            # Non-IP still fails cleanly as bad_input on field "to"
            r_bad = steps.run("forward-check", {"to": "not-an-ip", "to_port": "443", "proto": "tcp"}, None)
            self.assertFalse(r_bad["ok"])
            self.assertEqual((r_bad["error"]["code"], r_bad["error"]["field"]), ("bad_input", "to"))

            # s_forward formats IPv6 destination with brackets in text while storing raw IP
            with mock.patch("kaskad.forwards.add_forward",
                            lambda proto, port, to, to_port, name="", force=False, new_only=False:
                            {"forward": {"proto": proto, "port": int(port), "to": to, "to_port": int(to_port)}}):
                fw = steps.run("forward", {"proto": "tcp", "port": "8443", "to": "2001:db8::5", "to_port": "443"}, None)
        self.assertTrue(fw["ok"], fw)
        self.assertIn("[2001:db8::5]:443", fw["text"])
        self.assertEqual(fw["data"]["forward"]["to"], "2001:db8::5")

    def test_z3_k_req_exposed_and_api_routes_parse_in_contract_scanner(self):
        from tests import test_panel_contract as pc

        self.assertIn("API, req: request, R,", self.app)
        block = pc.api_block(self.app)
        found = [(m.group(1), pc.build_path(m.group(2))) for m in pc.CALL.finditer(block)]
        self.assertEqual(len(found), block.count("request("), "every request() in API must parse in test_panel_contract")
        for expected in (
            ("PUT", "/api/forwards/tcp/17000"),
            ("PUT", "/api/gw/exits/e-41a19b9cbe/edit"),
            ("GET", "/api/gw/media"),
            ("GET", "/api/gw/devices/d-1a2b3c4d/sub"),
            ("POST", "/api/gw/devices/d-1a2b3c4d/sub"),
            ("GET", "/api/gw/devices/d-1a2b3c4d/sub/plan"),
        ):
            self.assertIn(expected, found)


if __name__ == "__main__":
    unittest.main()
