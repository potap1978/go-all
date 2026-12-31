"""Wave 1 UX & UI unit tests for effortless 1-click exit-node onboarding (3.5.8):
1. Smart SSH target paste & parsing (parseSshTarget + Step 1 onInput/paste/blur/start)
   - root@host, ssh root@host -p 2222, ssh -p 2222 root@host, ssh -p2222 root@host,
     ssh -i/-o/-l flags, host:port, [ipv6]:port, [ipv6], https://node.example.com/, ssh://...
   - non-root username hint (RU/EN) while keeping submit non-blocking
   - raw IPv6 incremental typing (2001:db8::1, 2001:1234, 2001:) never stripped or cursor-jumped
2. Keyboard & focus ergonomics:
   - auto-focus nw.addr when Step 1 opens in SSH mode on desktop (!isPhone)
   - auto-focus nw.fpYes when st.step === "fp" on desktop (!isPhone)
   - no auto-focus on phone (isPhone)
   - Step 2 domainField onEnter submits what(W) iff ok() is true
3. Step 2 readiness hint, prominent nw.noDomain CTA, and enriched summary(c, f):
   - live readiness hint explains missing domain/Reality and/or terms, updates live, hides when ready
   - nw.noDomain rendered as tertiary CTA right under domain field
   - summary(c, f) shows product modes (AWG 3.1 / VLESS TLS / VLESS Reality) in RU & EN
4. Partner Browser/AI 1-click UX polish:
   - loadPartners(W) prefers first connected (signedIn || api, non-paused) partner, falls back to ids[0]
   - browserStep (!signedIn && !api) offers 1-click SSH switch link (nw.haveServerSsh)
   - pilotView (state === "done") with valid node_id offers 1-click nw.openNode button opening node card
5. Strict CSP (zero inline style attributes), RU/EN i18n key & placeholder parity, no Cyrillic in EN.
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
HAS_NODE = shutil.which("node") is not None


def _read(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


def _run_node(script):
    res = subprocess.run(
        ["node", "-"],
        input=script.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
    )
    if res.returncode != 0:
        raise AssertionError(
            "node failed (rc=%d):\nSTDOUT:\n%s\nSTDERR:\n%s"
            % (res.returncode, res.stdout.decode("utf-8", "replace")[-2000:], res.stderr.decode("utf-8", "replace")[-2000:])
        )
    lines = res.stdout.decode("utf-8").strip().splitlines()
    return json.loads(lines[-1])


def _dom_harness(lang="ru"):
    nw_file = os.path.join(STATIC, "pages", "nodes-i18n-%s.js" % lang)
    nw_prop = "KASKAD_I18N_ADD" if lang == "ru" else "KASKAD_I18N_ADD_EN"
    main_file = os.path.join(STATIC, "i18n-%s.js" % lang)
    main_prop = "KASKAD_I18N" if lang == "ru" else "KASKAD_I18N_EN"
    nodes_js = os.path.join(STATIC, "pages", "nodes.js")
    return r"""
const fs = require("fs");
const vm = require("vm");
function loadDict(file, prop, sub) {
  const c = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, "utf8"), c);
  return sub ? c.window[prop][sub] : c.window[prop];
}
const dict = Object.assign({}, loadDict(%s, %s), loadDict(%s, %s, "nodes"));
function fmt(k, vars) {
  let s = Object.prototype.hasOwnProperty.call(dict, k) ? dict[k] : k;
  if (vars) for (const [vk, vv] of Object.entries(vars)) s = s.replaceAll("{" + vk + "}", String(vv));
  return s;
}
function fmtN(k, n) {
  const forms = (dict[k] || k).split("|");
  const idx = forms.length === 3
    ? (n %% 10 === 1 && n %% 100 !== 11 ? 0 : n %% 10 >= 2 && n %% 10 <= 4 && (n %% 100 < 10 || n %% 100 >= 20) ? 1 : 2)
    : (n === 1 ? 0 : 1);
  return (forms[idx] || forms[0]).replaceAll("{n}", String(n));
}
const focusLog = [];
let activeEl = null;
class El {
  constructor(tag) {
    this.nodeType = 1;
    this.nodeName = String(tag || "DIV").toUpperCase();
    this.tagName = this.nodeName;
    this._attrs = new Map();
    this.childNodes = [];
    this._text = "";
    this.value = "";
    this.type = "";
    this.hidden = false;
    this.disabled = false;
    this.isConnected = true;
    this._handlers = {};
    this.classList = {
      add: (...cs) => {
        const cur = new Set(String(this.getAttribute("class") || "").split(/\s+/).filter(Boolean));
        cs.forEach((c) => cur.add(c));
        this.setAttribute("class", Array.from(cur).join(" "));
      },
      contains: (c) => String(this.getAttribute("class") || "").split(/\s+/).includes(c),
      toggle: (c, on) => {
        const cur = new Set(String(this.getAttribute("class") || "").split(/\s+/).filter(Boolean));
        if (on === undefined ? !cur.has(c) : !!on) cur.add(c); else cur.delete(c);
        this.setAttribute("class", Array.from(cur).join(" "));
      },
    };
  }
  get textContent() {
    if (this.nodeType === 3) return this.nodeValue || "";
    return this.childNodes.map((c) => (c && c.textContent ? c.textContent : "")).join("");
  }
  set textContent(v) {
    const s = v === null || v === undefined ? "" : String(v);
    if (this.nodeType === 3) { this.nodeValue = s; return; }
    this.childNodes = s ? [{ nodeType: 3, nodeName: "#text", nodeValue: s, textContent: s }] : [];
  }
  get attributes() {
    const out = Array.from(this._attrs.entries()).map(([name, value]) => ({ name, localName: name, namespaceURI: null, value }));
    if (this.disabled && !this._attrs.has("disabled")) out.push({ name: "disabled", localName: "disabled", namespaceURI: null, value: "" });
    if (this.hidden && !this._attrs.has("hidden")) out.push({ name: "hidden", localName: "hidden", namespaceURI: null, value: "" });
    return out;
  }
  setAttribute(k, v) {
    this._attrs.set(k, String(v));
    if (k === "disabled") this.disabled = true;
    if (k === "hidden") this.hidden = true;
  }
  removeAttribute(k) {
    this._attrs.delete(k);
    if (k === "disabled") this.disabled = false;
    if (k === "hidden") this.hidden = false;
  }
  getAttribute(k) {
    if (k === "disabled" && this.disabled) return "";
    if (k === "hidden" && this.hidden) return "";
    return this._attrs.has(k) ? this._attrs.get(k) : null;
  }
  getAttributeNS(_ns, k) { return this.getAttribute(k); }
  addEventListener(ev, fn) { (this._handlers[ev] = this._handlers[ev] || []).push(fn); }
  dispatch(ev, payload) {
    const e = Object.assign({ type: ev, stopPropagation() {}, preventDefault() {} }, payload || {});
    (this._handlers[ev] || []).forEach((fn) => fn(e));
  }
  click() { if (!this.disabled) this.dispatch("click"); }
  focus() {
    activeEl = this;
    focusLog.push(this.getAttribute("data-nw-addr") ? "addr" : (this.getAttribute("aria-label") || this.textContent || this.nodeName));
  }
  contains(node) {
    if (node === this) return true;
    return this.childNodes.some((c) => c && typeof c.contains === "function" && c.contains(node));
  }
  getClientRects() { return [{ width: 400, height: 400 }]; }
  append(...ks) { ks.flat().forEach((k) => { if (k) this.childNodes.push(k); }); }
  replaceChildren(...ks) {
    this.childNodes.forEach((c) => { if (c && c.nodeType === 1) c.isConnected = false; });
    this.childNodes = [];
    this.append(...ks);
    const mark = (n) => { if (n && n.nodeType === 1) { n.isConnected = true; (n.childNodes || []).forEach(mark); } };
    this.childNodes.forEach(mark);
  }
  querySelector(sel) {
    if (sel === ".gx-sheet__sub") return this._subEl || null;
    return this.querySelectorAll(sel)[0] || null;
  }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      if (n.nodeType !== 1) return false;
      const parts = sel.split(",").map((s) => s.trim());
      return parts.some((p) => {
        const am = /^\[([^=\]]+)=["']?([^"'\]]+)["']?\]$/.exec(p);
        if (am) return n.getAttribute(am[1]) === am[2];
        if (p.startsWith(".")) return String(n.getAttribute("class") || "").split(/\s+/).includes(p.slice(1));
        return n.nodeName === p.toUpperCase();
      });
    };
    const walk = (n) => {
      for (const c of n.childNodes || []) {
        if (match(c)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  getElementsByTagName() { return []; }
  text() { return this.nodeType === 3 ? (this.nodeValue || "") : this.childNodes.map((c) => (c && c.text ? c.text() : (c && c.nodeValue) || "")).filter(Boolean).join(" "); }
  hasInlineStyle() {
    if (this._attrs.has("style")) return true;
    return this.childNodes.some((c) => c && c.hasInlineStyle && c.hasInlineStyle());
  }
}
function mkEl(tag, a, ...kids) {
  const e = new El(tag);
  Object.entries(a || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === "text") e.textContent = String(v);
    else if (k === "hidden") e.hidden = !!v;
    else if (k === "value") e.value = String(v);
    else if (k.startsWith("on") && typeof v === "function") e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? "" : String(v));
  });
  e.append(...kids);
  return e;
}
function makeHost(opts = {}) {
  let lastDlg = null;
  const dialogs = [];
  const host = {
    el: mkEl,
    t: fmt,
    tn: fmtN,
    icon: (name) => mkEl("i", { "data-icon": name }),
    isPhone: () => !!opts.phone,
    fmtDur: (s) => s + "s",
    exits: () => opts.exits || [],
    loadExits: () => Promise.resolve(),
    groups: () => opts.groups || [],
    onClosed: () => { if (opts.onClosed) opts.onClosed(); },
    onRefused: () => {},
    U: {
      skel: (n) => mkEl("div", { class: "gx-skel", text: "SKEL:" + n }),
      btn: (label, kind, onClick) => {
        const b = mkEl("button", { class: "ga-btn ga-btn--" + (kind || "tertiary"), "data-kind": kind || "tertiary", text: label });
        if (onClick) b.addEventListener("click", onClick);
        return b;
      },
      copyBtn: (_val, label) => mkEl("button", { class: "ga-btn", text: label }),
      p: (txt) => mkEl("p", { class: "gx-p", text: txt }),
      al: (tone, title, text, o = {}) => {
        const box = mkEl("div", { class: "gx-al gx-al--" + tone, "data-tone": tone, "data-title": title || "", "data-body": text || "" });
        if (title) box.append(mkEl("b", { text: title }));
        if (text) box.append(mkEl("span", { text }));
        (o.btns || []).filter(Boolean).forEach((b) => box.append(b));
        return box;
      },
      chip: (txt, tone) => mkEl("span", { class: "gx-chip gx-chip--" + (tone || "default"), text: txt }),
      list: (rows) => mkEl("ul", { class: "gx-list" }, ...rows.map((r) => mkEl("li", { text: r.title }, ...(r.chips || [])))),
      kv: (rows) => mkEl("div", { class: "gx-kv" }, ...rows.filter(Boolean).map((r) => mkEl("div", { text: r.k + ": " + r.v }, ...(r.btns || [])))),
      code: (txt) => mkEl("code", { text: txt }),
      field: (label, input, b = {}) => {
        const f = mkEl("label", { class: "gx-field" }, mkEl("span", { class: "gx-field__l", text: label }), input);
        if (b.hint !== undefined) f.append(mkEl("span", { class: "gx-hint", text: b.hint || "" }));
        return f;
      },
      input: (b = {}) => {
        const tag = b.tag || "input";
        const i = mkEl(tag, { class: "gx-input" + (b.mono ? " gx-input--mono" : ""), type: tag === "select" ? null : (b.type || "text"), "aria-label": b.aria || null, placeholder: b.ph || null });
        if (b.value !== undefined && b.value !== null) i.value = String(b.value);
        if (b.onInput) i.addEventListener("input", () => b.onInput(i.value, i));
        if (b.onEnter) i.addEventListener("keydown", (ev) => { if (ev.key === "Enter") { ev.preventDefault(); b.onEnter(i.value, i); } });
        return i;
      },
      select: (options, value, onChange, b = {}) => {
        const s = host.U.input(Object.assign({}, b, { tag: "select" }));
        options.forEach((op) => s.append(mkEl("option", { value: op.v, text: op.l })));
        if (value !== undefined && value !== null) s.value = String(value);
        if (onChange) s.addEventListener("change", () => onChange(s.value, s));
        return s;
      },
      radio: (items) => {
        const g = mkEl("div", { class: "gx-radio", role: "radiogroup" });
        items.filter(Boolean).forEach((it) => {
          const b = mkEl("button", { class: "gx-radio__i", role: "radio", "aria-checked": String(!!it.on), text: it.title });
          if (it.pick && !it.dis) b.addEventListener("click", () => it.pick());
          g.append(b);
        });
        return g;
      },
      check: (items) => {
        const g = mkEl("div", { class: "gx-radio", role: "group" });
        items.filter(Boolean).forEach((it) => {
          const b = mkEl("button", { class: "gx-checkcard", role: "checkbox", "aria-checked": String(!!it.on), text: it.title });
          if (it.pick && !it.dis) b.addEventListener("click", () => it.pick(!it.on, b));
          g.append(b);
        });
        return g;
      },
      seg: (items) => {
        const g = mkEl("div", { class: "gx-seg" });
        items.filter(Boolean).forEach((it) => {
          const b = mkEl("button", { "aria-pressed": String(!!it.on), text: it.label });
          if (it.pick && !it.dis) b.addEventListener("click", () => it.pick());
          g.append(b);
        });
        return g;
      },
    },
    api: Object.assign({
      list: () => Promise.resolve({ kaskad_v6: true, nodes: [] }),
      add: () => Promise.resolve({ sid: "s1", state: { step: "starting", lines: [] } }),
      state: () => new Promise(() => {}),
      answer: () => Promise.resolve({ state: { step: "started", node: "n-1234abcd" } }),
      password: () => Promise.resolve({ state: { step: "probe" } }),
      cancel: () => Promise.resolve({ ok: true }),
    }, opts.api || {}),
    openDialog: (d) => {
      const box = new El("div");
      box._subEl = mkEl("div", { class: "gx-sheet__sub", text: d.sub || "" });
      const body = new El("div");
      const foot = new El("div");
      const dlg = { title: d.title, box, body, foot, entry: {}, isTop: () => true,
        setFoot: (fs) => foot.replaceChildren(...fs),
        close: () => { box.isConnected = false; if (d.onClose) d.onClose(); } };
      lastDlg = dlg;
      dialogs.push(dlg);
      return dlg;
    },
    getDlg: () => lastDlg,
    getDialogs: () => dialogs,
  };
  if (opts.providers) host.providers = opts.providers;
  if (opts.login) host.login = opts.login;
  if (opts.pilotViewed) host.pilotViewed = opts.pilotViewed;
  return host;
}
const ctx = {
  window: { addEventListener: () => {}, removeEventListener: () => {} },
  document: {
    hidden: false,
    get activeElement() { return activeEl; },
    addEventListener: () => {},
    removeEventListener: () => {},
    createTextNode: (s) => { const n = new El("#text"); n.nodeType = 3; n.nodeValue = String(s); n.textContent = String(s); return n; },
    createElementNS: (_ns, tag) => new El(tag),
  },
  requestAnimationFrame: (fn) => fn(),
  Date, Math, Number, String, Array, Object, Promise, Map, Set, URL, BigInt, JSON, setTimeout, clearTimeout,
};
ctx.window.window = ctx.window;
ctx.window.document = ctx.document;
vm.runInNewContext(fs.readFileSync(%s, "utf8"), ctx);
""" % (json.dumps(main_file), json.dumps(main_prop), json.dumps(nw_file), json.dumps(nw_prop), json.dumps(nodes_js))


@unittest.skipUnless(HAS_NODE, "node is required")
class Wave1UxTest(unittest.TestCase):

    def test_parse_ssh_target_matrix(self):
        """parseSshTarget handles all real-world pasted SSH targets while keeping raw IPv6 untouched."""
        src = _read("pages/nodes.js")
        fn = jsparts.function(src, "parseSshTarget")
        cases = [
            ("203.0.113.10", {"host": "203.0.113.10", "port": None, "user": "", "parsed": False}),
            ("node.example.com", {"host": "node.example.com", "port": None, "user": "", "parsed": False}),
            ("root@203.0.113.10", {"host": "203.0.113.10", "port": None, "user": "root", "parsed": True}),
            ("ubuntu@203.0.113.10", {"host": "203.0.113.10", "port": None, "user": "ubuntu", "parsed": True}),
            ("ssh root@203.0.113.10 -p 2222", {"host": "203.0.113.10", "port": "2222", "user": "root", "parsed": True}),
            ("ssh -p 2222 root@203.0.113.10", {"host": "203.0.113.10", "port": "2222", "user": "root", "parsed": True}),
            ("ssh -p2222 root@203.0.113.10", {"host": "203.0.113.10", "port": "2222", "user": "root", "parsed": True}),
            ("ssh -i ~/.ssh/id_ed25519 -o StrictHostKeyChecking=no -p 2200 root@203.0.113.10",
             {"host": "203.0.113.10", "port": "2200", "user": "root", "parsed": True}),
            ("ssh -l debian -p 2222 203.0.113.10", {"host": "203.0.113.10", "port": "2222", "user": "debian", "parsed": True}),
            ("$ ssh root@203.0.113.10 -p 2222", {"host": "203.0.113.10", "port": "2222", "user": "root", "parsed": True}),
            ("203.0.113.10:2222", {"host": "203.0.113.10", "port": "2222", "user": "", "parsed": True}),
            ("node.example.com:2222", {"host": "node.example.com", "port": "2222", "user": "", "parsed": True}),
            ("[2001:db8::1]:2222", {"host": "2001:db8::1", "port": "2222", "user": "", "parsed": True}),
            ("[2001:db8::1]", {"host": "2001:db8::1", "port": None, "user": "", "parsed": True}),
            ("https://node.example.com/", {"host": "node.example.com", "port": None, "user": "", "parsed": True}),
            ("https://node.example.com:8443/panel/", {"host": "node.example.com", "port": None, "user": "", "parsed": True}),
            ("http://[2001:db8::1]/", {"host": "2001:db8::1", "port": None, "user": "", "parsed": True}),
            ("ssh://ubuntu@203.0.113.10:2222", {"host": "203.0.113.10", "port": "2222", "user": "ubuntu", "parsed": True}),
            ("ssh root@2001:db8::1 -p 2222", {"host": "2001:db8::1", "port": "2222", "user": "root", "parsed": True}),
            # Raw IPv6 & incremental typing must NEVER strip the last segment as port
            ("2001:db8::1", {"host": "2001:db8::1", "port": None, "user": "", "parsed": False}),
            ("2001:1234", {"host": "2001:1234", "port": None, "user": "", "parsed": False}),
            ("2001:", {"host": "2001:", "port": None, "user": "", "parsed": False}),
            ("::1", {"host": "::1", "port": None, "user": "", "parsed": False}),
            # Invalid ports stay untouched
            ("203.0.113.10:0", {"host": "203.0.113.10:0", "port": None, "user": "", "parsed": False}),
            ("203.0.113.10:99999", {"host": "203.0.113.10:99999", "port": None, "user": "", "parsed": False}),
        ]
        script = fn + "\nconst cases = %s;\nconsole.log(JSON.stringify(cases.map(([raw]) => parseSshTarget(raw))));\n" % json.dumps(cases)
        got = _run_node(script)
        for (raw, want), actual in zip(cases, got):
            self.assertEqual(actual, want, "raw=%r" % raw)

    def test_step1_smart_paste_non_root_hint_auto_expand_and_ipv6_typing(self):
        """Step 1 parses pasted SSH targets, auto-expands port != 22, shows non-blocking non-root hint (RU/EN),
        and never disrupts incremental raw IPv6 typing."""
        for lang, user_hint_sub in [
            ("ru", "Пользователь «ubuntu» не используется"),
            ("en", "Username “ubuntu” is ignored"),
        ]:
            script = _dom_harness(lang) + r"""
const added = [];
const host = makeHost({
  api: { add: (body) => { added.push(body); return Promise.resolve({ sid: "s1", state: { step: "starting", lines: [] } }); } },
});
(async () => {
  ctx.window.KaskadNodeAdd.open(host, {});
  const dlg = host.getDlg();
  const getAddr = () => dlg.body.querySelector('[data-nw-addr="1"]');
  const getPort = () => dlg.body.querySelectorAll("input").find((x) => x.getAttribute("aria-label") === fmt("nw.port"));
  const getHint = () => (dlg.body.querySelector(".gx-hint") || {}).textContent || "";
  const getNext = () => dlg.foot.querySelectorAll("button")[0];

  // 1) Incremental raw IPv6 typing (including all-digit second hextet 2001:1234)
  const ipv6 = "2001:1234::1";
  let cur = "";
  for (const ch of ipv6) {
    cur += ch;
    const inp = getAddr();
    inp.value = cur;
    inp.dispatch("input");
  }
  const afterIpv6 = { val: getAddr().value, portVisible: !!getPort(), nextDisabled: getNext().disabled };

  // 2) Paste ssh command with port != 22
  const a1 = getAddr();
  a1.focus();
  a1.dispatch("paste");
  a1.value = "ssh -p 2222 root@203.0.113.10";
  a1.dispatch("input");
  const afterSsh = {
    val: getAddr().value,
    portVal: getPort() ? getPort().value : null,
    nextDisabled: getNext().disabled,
    hint: getHint(),
    keptFocus: ctx.document.activeElement === getAddr(),
  };

  // 3) Paste non-root user@host -> non-blocking hint mentioning user & root
  const a2 = getAddr();
  a2.dispatch("paste");
  a2.value = "ubuntu@203.0.113.11";
  a2.dispatch("input");
  const afterNonRoot = {
    val: getAddr().value,
    hint: getHint(),
    nextDisabled: getNext().disabled,
  };

  // 4) Click Next -> N.add receives cleaned host + extracted port
  getNext().click();
  await new Promise((r) => setTimeout(r, 15));
  ctx.window.KaskadNodeAdd.close();

  // 5) Manual char-by-char host:port without paste still parses on start(W)
  ctx.window.KaskadNodeAdd.open(host, {});
  const d2 = host.getDlg();
  let typed = "";
  for (const ch of "203.0.113.20:2202") {
    typed += ch;
    const inp = d2.body.querySelector('[data-nw-addr="1"]');
    inp.value = typed;
    inp.dispatch("input");
  }
  const midTypingVal = d2.body.querySelector('[data-nw-addr="1"]').value;
  d2.foot.querySelectorAll("button")[0].click();
  await new Promise((r) => setTimeout(r, 15));
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ afterIpv6, afterSsh, afterNonRoot, added, midTypingVal }));
})();
"""
            res = _run_node(script)
            self.assertEqual(res["afterIpv6"], {"val": "2001:1234::1", "portVisible": False, "nextDisabled": False}, lang)
            self.assertEqual(res["afterSsh"]["val"], "203.0.113.10", lang)
            self.assertEqual(res["afterSsh"]["portVal"], "2222", lang)
            self.assertFalse(res["afterSsh"]["nextDisabled"], lang)
            self.assertTrue(res["afterSsh"]["keptFocus"], lang)
            self.assertNotIn("ubuntu", res["afterSsh"]["hint"], lang)
            self.assertEqual(res["afterNonRoot"]["val"], "203.0.113.11", lang)
            self.assertIn(user_hint_sub, res["afterNonRoot"]["hint"], lang)
            self.assertIn("root", res["afterNonRoot"]["hint"], lang)
            self.assertFalse(res["afterNonRoot"]["nextDisabled"], lang)
            self.assertEqual(res["added"][0], {"host": "203.0.113.11", "port": 2222, "auth": "password"}, lang)
            self.assertEqual(res["midTypingVal"], "203.0.113.20:2202", lang)
            self.assertEqual(res["added"][1], {"host": "203.0.113.20", "port": 2202, "auth": "password"}, lang)

    def test_keyboard_and_focus_ergonomics_desktop_vs_phone(self):
        """Desktop auto-focuses nw.addr on Step 1 & nw.fpYes on fp; phone skips auto-focus;
        Step 2 domainField onEnter submits what(W) iff ok() is true."""
        script = _dom_harness("ru") + r"""
let stepState = { step: "fp", phase: "fp", host: "203.0.113.10", port: 22, auth: "password", fp: "SHA256:" + "A".repeat(43), key_type: "ssh-ed25519", lines: [] };
const answers = [];
const hostDesktop = makeHost({
  phone: false,
  api: {
    add: () => Promise.resolve({ sid: "s1", state: stepState }),
    state: () => new Promise(() => {}),
    answer: (body) => { answers.push(body); return Promise.resolve({ state: { step: "started", node: "n-11223344" } }); },
  },
});
const hostPhone = makeHost({
  phone: true,
  api: { add: () => Promise.resolve({ sid: "s2", state: stepState }), state: () => new Promise(() => {}) },
});
(async () => {
  // Desktop Step 1 open -> focuses addr
  ctx.window.KaskadNodeAdd.open(hostDesktop, {});
  await new Promise((r) => setTimeout(r, 45));
  const focusedStep1 = focusLog.slice();

  // Submit address -> reaches st.step === "fp" -> focuses nw.fpYes ("Совпадает")
  const d = hostDesktop.getDlg();
  const addr = d.body.querySelector('[data-nw-addr="1"]');
  addr.value = "203.0.113.10";
  addr.dispatch("input");
  d.foot.querySelectorAll("button")[0].click();
  await new Promise((r) => setTimeout(r, 45));
  const focusedFp = focusLog.slice();
  ctx.window.KaskadNodeAdd.close();

  // Step 2 domainField onEnter submits ONLY when ok() is true
  stepState = { step: "what", phase: "what", host: "203.0.113.10", port: 22, auth: "password",
    facts: { os: "Debian 12", mem_mb: 2048, v4: ["203.0.113.10"], v6: ["2001:db8::10"],
      products: { goinstaller: null, goamnezia: null, govless: null }, ufw: {} } };
  ctx.window.KaskadNodeAdd.open(hostDesktop, { again: { host: "203.0.113.10", port: 22 } });
  await new Promise((r) => setTimeout(r, 30));
  const d2 = hostDesktop.getDlg();
  const domIn = d2.body.querySelectorAll("input").find((x) => x.getAttribute("aria-label") === fmt("nw.domain"));
  domIn.value = "vpn.example.com";
  domIn.dispatch("input");
  // Terms unchecked -> Enter must NOT submit
  domIn.dispatch("keydown", { key: "Enter" });
  const answersBeforeTerms = answers.length;
  // Check terms -> Enter MUST submit what(W)
  const termsChk = d2.body.querySelectorAll("button").find((b) => b.getAttribute("role") === "checkbox");
  termsChk.click();
  const domIn2 = d2.body.querySelectorAll("input").find((x) => x.getAttribute("aria-label") === fmt("nw.domain"));
  domIn2.dispatch("keydown", { key: "Enter" });
  await new Promise((r) => setTimeout(r, 20));
  const answersAfterTerms = answers.slice();
  ctx.window.KaskadNodeAdd.close();

  // Phone: must NOT auto-focus addr or fpYes
  focusLog.length = 0;
  stepState = { step: "fp", phase: "fp", host: "203.0.113.10", port: 22, auth: "password", fp: "SHA256:" + "A".repeat(43), key_type: "ssh-ed25519", lines: [] };
  ctx.window.KaskadNodeAdd.open(hostPhone, {});
  await new Promise((r) => setTimeout(r, 45));
  const phoneFocusStep1 = focusLog.slice();
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ focusedStep1, focusedFp, answersBeforeTerms, answersAfterTerms, phoneFocusStep1 }));
})();
"""
        res = _run_node(script)
        self.assertIn("addr", res["focusedStep1"])
        self.assertIn("Совпадает", res["focusedFp"])
        self.assertEqual(res["answersBeforeTerms"], 0)
        self.assertEqual(len(res["answersAfterTerms"]), 1)
        self.assertEqual(res["answersAfterTerms"][0]["step"], "what")
        self.assertEqual(res["answersAfterTerms"][0]["value"]["domain"], "vpn.example.com")
        self.assertEqual(res["phoneFocusStep1"], [])

    def test_step2_readiness_hint_nodomain_cta_and_enriched_summary(self):
        """Step 2 displays live readiness hint when CTA disabled, hides it when ready, renders prominent nw.noDomain,
        and enriches summary(c, f) with selected product modes (RU & EN, zero inline styles)."""
        for lang, want in [
            ("ru", {
                "sum_tls": "AWG 3.1 + VLESS TLS",
                "sum_reality": "AWG 3.1 + VLESS Reality",
                "dom_terms": "Нет домена — поставить goVLESS с Reality",
                "terms_only": "Отметьте согласие с условиями выше",
                "no_dom_btn": "Нет домена — поставить goVLESS с Reality",
            }),
            ("en", {
                "sum_tls": "AWG 3.1 + VLESS TLS",
                "sum_reality": "AWG 3.1 + VLESS Reality",
                "dom_terms": "No domain — install goVLESS with Reality",
                "terms_only": "Check the terms box above",
                "no_dom_btn": "No domain — install goVLESS with Reality",
            }),
        ]:
            script = _dom_harness(lang) + r"""
const stepState = { step: "what", phase: "what", host: "203.0.113.10", port: 22, auth: "password",
  facts: { os: "Debian 12", mem_mb: 2048, v4: ["203.0.113.10"], v6: ["2001:db8::10"],
    products: { goinstaller: null, goamnezia: null, govless: null }, ufw: {} } };
const host = makeHost({
  api: { add: () => Promise.resolve({ sid: "s1", state: stepState }), state: () => new Promise(() => {}) },
});
(async () => {
  ctx.window.KaskadNodeAdd.open(host, { again: { host: "203.0.113.10", port: 22 } });
  await new Promise((r) => setTimeout(r, 25));
  const d = host.getDlg();
  const snap = () => {
    const rh = d.body.querySelector(".nw-ready-hint");
    const sr = d.body.querySelector(".nw-sumrow");
    const nd = d.body.querySelector(".nw-nodomain");
    const ndBtn = nd ? nd.querySelector("button") : null;
    const go = d.foot.querySelectorAll("button")[1];
    return {
      goDisabled: !!go.disabled,
      hintHidden: rh ? !!rh.hidden : null,
      hintText: rh ? rh.textContent : null,
      sumText: sr ? sr.text() : "",
      noDomBtn: ndBtn ? { text: ndBtn.textContent, kind: ndBtn.getAttribute("data-kind") } : null,
      inlineStyle: d.body.hasInlineStyle() || d.foot.hasInlineStyle(),
    };
  };
  const s0 = snap();

  // Typing domain live updates hint to terms-only without redrawing
  const domIn = d.body.querySelectorAll("input").find((x) => x.getAttribute("aria-label") === fmt("nw.domain"));
  domIn.value = "vpn.example.com";
  domIn.dispatch("input");
  const sTyped = snap();

  // Clear domain -> hint returns to domain+terms
  domIn.value = "";
  domIn.dispatch("input");
  const sCleared = snap();

  // Click nw.noDomain -> switches to Reality, updates summary, hint becomes terms-only
  d.body.querySelector(".nw-nodomain").querySelector("button").click();
  const sReality = snap();

  // Check terms -> CTA enabled, hint disappears
  d.body.querySelectorAll("button").find((b) => b.getAttribute("role") === "checkbox").click();
  const sReady = snap();

  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ s0, sTyped, sCleared, sReality, sReady }));
})();
"""
            res = _run_node(script)
            self.assertTrue(res["s0"]["goDisabled"], lang)
            self.assertFalse(res["s0"]["hintHidden"], lang)
            self.assertIn(want["dom_terms"], res["s0"]["hintText"], lang)
            self.assertIn(want["sum_tls"], res["s0"]["sumText"], lang)
            self.assertEqual(res["s0"]["noDomBtn"], {"text": want["no_dom_btn"], "kind": "tertiary"}, lang)
            self.assertFalse(res["s0"]["inlineStyle"], lang)

            self.assertTrue(res["sTyped"]["goDisabled"], lang)
            self.assertFalse(res["sTyped"]["hintHidden"], lang)
            self.assertIn(want["terms_only"], res["sTyped"]["hintText"], lang)

            self.assertIn(want["dom_terms"], res["sCleared"]["hintText"], lang)

            self.assertTrue(res["sReality"]["goDisabled"], lang)
            self.assertFalse(res["sReality"]["hintHidden"], lang)
            self.assertIn(want["sum_reality"], res["sReality"]["sumText"], lang)
            self.assertIn(want["terms_only"], res["sReality"]["hintText"], lang)

            self.assertFalse(res["sReady"]["goDisabled"], lang)
            self.assertTrue(res["sReady"]["hintHidden"], lang)
            self.assertEqual(res["sReady"]["hintText"], "", lang)
            self.assertFalse(res["sReady"]["inlineStyle"], lang)

    def test_partner_default_selection_ssh_link_and_done_open_node(self):
        """loadPartners prefers first connected non-paused partner; unsigned browserStep offers 1-click SSH link;
        pilotView done with valid node_id offers 1-click nw.openNode opening the exit node card."""
        script = _dom_harness("ru") + r"""
let sessions = [], web_sessions = [], pilotJob = null;
const nodePolls = [];
const host = makeHost({
  login: () => {},
  pilotViewed: () => {},
  providers: {
    list: async () => ({
      partners: [{ id: "adminvps" }, { id: "cloudvps" }, { id: "aeza" }],
      sessions,
      web_sessions,
    }),
    pilot: async (body) => ({ ok: true, job: pilotJob }),
  },
  api: {
    list: () => {
      nodePolls.push("list");
      return Promise.resolve({
        kaskad_v6: true,
        nodes: [{
          id: "n-1234abcd", host: "203.0.113.55", step: "done", state: "ready",
          managed: true, products: [{ id: "goamnezia" }],
          exits: [{ id: "e1", family: 4, where: "AWG · 203.0.113.55" }],
          ring: { stage: 5, stage_part: 1, error: false, fact: "" },
        }],
      });
    },
  },
});
(async () => {
  // 1) No connected partner -> falls back to ids[0] ("adminvps") + shows nw.haveServerSsh link
  ctx.window.KaskadNodeAdd.open(host, {});
  await new Promise((r) => setTimeout(r, 25));
  const d1 = host.getDlg();
  const sel1 = d1.body.querySelector("select").value;
  const sshLink = d1.body.querySelector(".nw-ssh-alt") ? d1.body.querySelector(".nw-ssh-alt").querySelector("button") : null;
  const sshLinkText = sshLink ? sshLink.textContent : "";
  // Clicking the link switches straight to SSH form
  sshLink.click();
  await new Promise((r) => setTimeout(r, 45));
  const switchedToSsh = !!d1.body.querySelector('[data-nw-addr="1"]');
  const focusedAfterSwitch = focusLog.includes("addr");
  ctx.window.KaskadNodeAdd.close();

  // 2) Only cloudvps active -> auto-selects cloudvps
  sessions = [{ provider: "cloudvps", account_id: "default", status: "active", enabled: true }];
  ctx.window.KaskadNodeAdd.open(host, {});
  await new Promise((r) => setTimeout(r, 25));
  const sel2 = host.getDlg().body.querySelector("select").value;
  ctx.window.KaskadNodeAdd.close();

  // 3) adminvps paused + aeza API active -> prefers non-paused aeza
  sessions = [
    { provider: "adminvps", account_id: "default", status: "active", enabled: false },
    { provider: "aeza", account_id: "default", status: "active", enabled: true },
  ];
  ctx.window.KaskadNodeAdd.open(host, {});
  await new Promise((r) => setTimeout(r, 25));
  const sel3 = host.getDlg().body.querySelector("select").value;
  ctx.window.KaskadNodeAdd.close();

  // 4) pilotView done with valid node_id -> renders nw.openNode primary button, click opens node card
  pilotJob = {
    job_id: "j-done-1", provider: "cloudvps", account_id: "default", product: "goamnezia",
    state: "done", code: "linked", node_id: "n-1234abcd", host: "203.0.113.55",
    exits_count: 2, shield_ok: true, goinstall_ok: true, traffic_ok: true,
  };
  ctx.window.KaskadNodeAdd.open(host, { pilotId: "j-done-1", provider: "cloudvps", profile: "default" });
  await new Promise((r) => setTimeout(r, 25));
  const d4 = host.getDlg();
  const openBtn = d4.foot.querySelectorAll("button").find((b) => b.textContent === fmt("nw.openNode"));
  const hasOpenValid = !!(openBtn && openBtn.getAttribute("data-kind") === "primary");
  openBtn.click();
  await new Promise((r) => setTimeout(r, 30));
  const openedCard = host.getDlg();
  const cardState = {
    isNewDlg: openedCard !== d4,
    title: openedCard.title,
    polled: nodePolls.length > 0,
    bodyText: openedCard.body.text(),
  };
  ctx.window.KaskadNodeAdd.close();

  // 5) pilotView done with legacy/invalid node_id -> no nw.openNode button
  pilotJob = Object.assign({}, pilotJob, { job_id: "j-done-2", node_id: "n-legacy" });
  ctx.window.KaskadNodeAdd.open(host, { pilotId: "j-done-2", provider: "cloudvps", profile: "default" });
  await new Promise((r) => setTimeout(r, 25));
  const hasOpenLegacy = !!host.getDlg().foot.querySelectorAll("button").find((b) => b.textContent === fmt("nw.openNode"));
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ sel1, sshLinkText, switchedToSsh, focusedAfterSwitch, sel2, sel3, hasOpenValid, cardState, hasOpenLegacy }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["sel1"], "adminvps")
        self.assertEqual(res["sshLinkText"], "Уже есть сервер? Подключить по SSH")
        self.assertTrue(res["switchedToSsh"])
        self.assertTrue(res["focusedAfterSwitch"])
        self.assertEqual(res["sel2"], "cloudvps")
        self.assertEqual(res["sel3"], "aeza")
        self.assertTrue(res["hasOpenValid"])
        self.assertTrue(res["cardState"]["isNewDlg"])
        self.assertEqual(res["cardState"]["title"], "Нода выхода")
        self.assertTrue(res["cardState"]["polled"])
        self.assertIn("203.0.113.55", res["cardState"]["bodyText"])
        self.assertFalse(res["hasOpenLegacy"])

    def test_i18n_parity_no_cyrillic_in_en_and_strict_csp(self):
        """New i18n keys match 1:1 in RU/EN with identical placeholders, zero Cyrillic in EN, zero inline style attrs."""
        script = r"""
const fs = require("fs");
const vm = require("vm");
function load(file, prop) {
  const c = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, "utf8"), c);
  return c.window[prop].nodes;
}
const ru = load(%s, "KASKAD_I18N_ADD");
const en = load(%s, "KASKAD_I18N_ADD_EN");
const rk = Object.keys(ru).sort(), ek = Object.keys(en).sort();
console.log(JSON.stringify({
  sameKeys: JSON.stringify(rk) === JSON.stringify(ek),
  onlyRu: rk.filter((k) => !Object.prototype.hasOwnProperty.call(en, k)),
  onlyEn: ek.filter((k) => !Object.prototype.hasOwnProperty.call(ru, k)),
  enCyrillic: ek.filter((k) => /[А-Яа-яЁё]/.test(en[k])),
  phMismatch: rk.filter((k) => {
    const ph = (s) => Array.from(new Set(String(s || "").match(/\{\w+\}/g) || [])).sort().join(",");
    return ph(ru[k]) !== ph(en[k]);
  }),
  expected: ["nw.addrHint", "nw.sshRootHint", "nw.haveServerSsh", "nw.openNode",
             "nw.sumGaLite", "nw.sumGaSite", "nw.sumGaPro", "nw.sumGvPro", "nw.sumGvLite",
             "nw.needDomTermsGv", "nw.needDomTerms", "nw.needDomGv", "nw.needDom", "nw.needTerms"]
    .every((k) => typeof ru[k] === "string" && ru[k].trim() && typeof en[k] === "string" && en[k].trim()),
}));
""" % (
            json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-ru.js")),
            json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-en.js")),
        )
        res = _run_node(script)
        self.assertTrue(res["sameKeys"], (res["onlyRu"], res["onlyEn"]))
        self.assertEqual(res["enCyrillic"], [])
        self.assertEqual(res["phMismatch"], [])
        self.assertTrue(res["expected"])

        nodes_src = _read("pages/nodes.js")
        self.assertIsNone(re.search(r'style\s*=\s*["\']', nodes_src))
        css = _read("components.css")
        for cls in (".nw-sumrow", ".nw-nodomain", ".nw-ready-hint", ".nw-ready-hint[hidden]", ".nw-ssh-alt"):
            self.assertIn(cls, css)


if __name__ == "__main__":
    unittest.main()
