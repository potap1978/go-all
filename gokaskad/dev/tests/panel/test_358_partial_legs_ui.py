"""UI/DOM unit tests for partial-legs handling (3.5.8):
- Step 3 modal: 2 IPv4 down + 2 IPv6 up -> ready, nw.doneSome, yellow warning (nw.someDownV4),
  [Check again] retryDoneNode with disabled/aria-busy, DOCKER-USER toggle, 3X-UI access, [Done]
- Step 3 modal: generic partial down -> nw.someDownB
- Step 3 modal: 0/4 leg_down -> STILL shows nw.manage, one-time access, 3X-UI access, DOCKER-USER toggle
- Step 3 modal: checking (unknown) does not fire warning early; W.k6no avoids duplicate warning
- app.js ndSub: shows nd.someDownT/B on usable+down, ignores unknown, skips v6-only when v6no
- RU/EN i18n parity for both pages/nodes-i18n-{ru,en}.js and i18n-{ru,en}.js
- dev-mock-nodes.js ?nodes=partial scenario contract
- Zero inline style attributes introduced (strict CSP)
"""

import json
import os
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


@unittest.skipUnless(HAS_NODE, "node is required")
class PartialLegsUiTest(unittest.TestCase):

    def _step3_harness(self, lang="ru"):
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
class El {
  constructor(tag) {
    this.nodeType = 1;
    this.nodeName = String(tag || "DIV").toUpperCase();
    this.tagName = this.nodeName;
    this._attrs = new Map();
    this.childNodes = [];
    this.textContent = "";
    this.hidden = false;
    this.disabled = false;
    this.isConnected = true;
    this._handlers = {};
  }
  get attributes() {
    const out = Array.from(this._attrs.entries()).map(([name, value]) => ({ name, localName: name, namespaceURI: null, value }));
    if (this.disabled && !this._attrs.has("disabled")) out.push({ name: "disabled", localName: "disabled", namespaceURI: null, value: "" });
    return out;
  }
  setAttribute(k, v) { this._attrs.set(k, String(v)); if (k === "disabled") this.disabled = true; }
  getAttribute(k) {
    if (k === "disabled" && this.disabled) return "";
    return this._attrs.has(k) ? this._attrs.get(k) : null;
  }
  getAttributeNS(_ns, k) { return this.getAttribute(k); }
  addEventListener(ev, fn) { (this._handlers[ev] = this._handlers[ev] || []).push(fn); }
  click() { (this._handlers.click || []).forEach((fn) => fn({ stopPropagation() {} })); }
  append(...ks) { ks.flat().forEach((k) => { if (k) this.childNodes.push(k); }); }
  replaceChildren(...ks) { this.childNodes = []; this.append(...ks); }
  querySelector(sel) {
    if (sel === ".gx-sheet__sub") return this._subEl || null;
    return this.querySelectorAll(sel)[0] || null;
  }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      if (n.nodeType !== 1) return false;
      if (sel.startsWith(".")) return String(n.getAttribute("class") || "").split(/\s+/).includes(sel.slice(1));
      return n.nodeName === sel.toUpperCase();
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
  text() { return [this.textContent || "", ...this.childNodes.map((c) => (c && c.text ? c.text() : ""))].filter(Boolean).join(" "); }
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
    else e.setAttribute(k, v === true ? "" : String(v));
  });
  e.append(...kids);
  return e;
}
function makeHost(state) {
  let lastDlg = null;
  const host = {
    el: mkEl,
    t: fmt,
    tn: fmtN,
    icon: (name) => mkEl("i", { "data-icon": name }),
    isPhone: () => false,
    fmtDur: (s) => s + "s",
    exits: () => state.exits,
    loadExits: () => { state.loadExitsCalls += 1; return Promise.resolve(); },
    groups: () => [],
    onClosed: () => {},
    U: {
      skel: (n) => mkEl("div", { class: "gx-skel", text: "SKEL:" + n }),
      btn: (label, kind, onClick) => {
        const b = mkEl("button", { class: "ga-btn ga-btn--" + (kind || "tertiary"), text: label });
        if (onClick) b.addEventListener("click", onClick);
        return b;
      },
      copyBtn: (_val, label) => mkEl("button", { class: "ga-btn", text: label }),
      p: (txt) => mkEl("p", { class: "gx-p", text: txt }),
      al: (tone, title, text, o = {}) => {
        const box = mkEl("div", { class: "gx-al gx-al--" + tone, "data-tone": tone, "data-title": title || "", "data-body": text || "", "data-code": o.code || "" });
        if (title) box.append(mkEl("b", { text: title }));
        if (text) box.append(mkEl("span", { text }));
        if (o.code) box.append(mkEl("code", { text: o.code }));
        (o.btns || []).filter(Boolean).forEach((b) => box.append(b));
        return box;
      },
      chip: (txt, tone) => mkEl("span", { class: "gx-chip gx-chip--" + (tone || "default"), text: txt }),
      list: (rows) => mkEl("ul", { class: "gx-list" }, ...rows.map((r) => mkEl("li", { text: r.title }, ...(r.chips || [])))),
      kv: (rows) => mkEl("div", { class: "gx-kv" }, ...rows.map((r) => mkEl("div", { text: r.k + ": " + r.v }))),
      code: (txt) => mkEl("code", { text: txt }),
    },
    api: {
      list: () => Promise.resolve(state.listDoc()),
      retry: (id) => { state.retryCalls.push(id); return state.onRetry ? state.onRetry(id) : Promise.resolve({ ok: true }); },
      label: (id, body) => Promise.resolve({ ok: true, node: { docker_user_lock: !!body.docker_user_lock, docker_user_ports: [] } }),
      access: () => Promise.resolve({ ok: true, shown: true, has_xui: true, xui: { url: "https://de.example.com:2096/p/", username: "admin", password: "secret", panel_port: 2096, web_base_path: "/p/" }, lines: [] }),
      cancel: () => Promise.resolve({ ok: true }),
    },
    openDialog: (opts) => {
      const box = new El("div");
      box._subEl = mkEl("div", { class: "gx-sheet__sub", text: opts.sub || "" });
      const body = new El("div");
      const foot = new El("div");
      lastDlg = { box, body, foot, setFoot: (fs) => foot.replaceChildren(...fs), close: () => { box.isConnected = false; if (opts.onClose) opts.onClose(); } };
      return lastDlg;
    },
    getDlg: () => lastDlg,
  };
  return host;
}
const ctx = {
  window: { addEventListener: () => {}, removeEventListener: () => {} },
  document: {
    createTextNode: (s) => { const n = new El("#text"); n.nodeType = 3; n.nodeValue = String(s); n.textContent = String(s); return n; },
    createElementNS: (_ns, tag) => new El(tag),
  },
  Date, Math, Number, String, Array, Object, Promise, Map, Set, setTimeout, clearTimeout,
};
ctx.window.window = ctx.window;
ctx.window.document = ctx.document;
vm.runInNewContext(fs.readFileSync(%s, "utf8"), ctx);
""" % (json.dumps(main_file), json.dumps(main_prop), json.dumps(nw_file), json.dumps(nw_prop), json.dumps(nodes_js))

    def test_step3_v4_down_v6_up_ru_and_en(self):
        """Step 3 with 2 IPv4 down + 2 IPv6 up renders nw.doneSome, yellow warning nw.someDownV4,
        [Проверить снова], DOCKER-USER toggle, 3X-UI access, and [Готово] (NOT stopped / E_LEG_DOWN)."""
        for lang, want in [
            ("ru", {
                "head": "Готово: работают 2 из 4",
                "warn_t": "Не отвечают выходы: 2 из 4",
                "warn_b": "Выходы по IPv4 не отвечают, но IPv6 работает. Установка и защита ноды завершены — трафик пойдёт по IPv6.",
                "retry": "Проверить снова",
                "stopped": "Установка остановлена",
                "finish": "Готово",
                "xui": "Показать доступ 3X-UI",
                "lock": "Защита UDP-портов (DOCKER-USER)",
            }),
            ("en", {
                "head": "Done: 2 of 4 work",
                "warn_t": "Exits not answering: 2 of 4",
                "warn_b": "IPv4 exits do not answer, while IPv6 works. Node installation and protection are complete — traffic will use IPv6.",
                "retry": "Check again",
                "stopped": "Setup stopped",
                "finish": "Done",
                "xui": "Show 3X-UI access",
                "lock": "UDP port protection (DOCKER-USER)",
            }),
        ]:
            script = self._step3_harness(lang) + r"""
const state = {
  loadExitsCalls: 0,
  retryCalls: [],
  exits: [
    { id: "e-v4-awg", name: "AmneziaWG · 192.0.2.80", usable: false, pstate: "off" },
    { id: "e-v6-awg", name: "AmneziaWG · 2001:db8::80", usable: true, pstate: "ok" },
    { id: "e-v4-vl", name: "VLESS · 192.0.2.80", usable: false, pstate: "off" },
    { id: "e-v6-vl", name: "VLESS · 2001:db8::80", usable: true, pstate: "ok" },
  ],
  listDoc: () => ({
    kaskad_v6: true,
    nodes: [{
      id: "n-35800001", host: "192.0.2.80", step: "done", state: "ready",
      code: "E_LEGS_SOME", detail: { down: 2, total: 4 },
      managed: true, has_xui_access: true, xui_panel_port: 2096, docker_user_lock: true,
      products: [{ id: "goamnezia" }, { id: "govless" }],
      exits: [
        { id: "e-v4-awg", family: 4, where: "AmneziaWG · 192.0.2.80" },
        { id: "e-v6-awg", family: 6, where: "AmneziaWG · 2001:db8::80" },
        { id: "e-v4-vl", family: 4, where: "VLESS · 192.0.2.80" },
        { id: "e-v6-vl", family: 6, where: "VLESS · 2001:db8::80" },
      ],
      ring: { stage: 5, stage_part: 1.0, error: false, fact: "Done, exits: 4" },
    }],
  }),
};
const host = makeHost(state);
(async () => {
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800001", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const dlg = host.getDlg();
  const bodyText = dlg.body.text();
  const footText = dlg.foot.text();
  const warns = dlg.body.querySelectorAll(".gx-al--warning").map((w) => ({
    title: w.getAttribute("data-title"),
    body: w.getAttribute("data-body"),
    btns: w.querySelectorAll("button").map((b) => ({ text: b.textContent, disabled: b.disabled, busy: b.getAttribute("aria-busy") })),
  }));
  const dangers = dlg.body.querySelectorAll(".gx-al--danger").map((w) => w.text());
  const ringDone = dlg.body.querySelectorAll(".gx-nring__s").filter((p) => String(p.getAttribute("class") || "").includes("is-done")).length;
  const ringBad = dlg.body.querySelectorAll(".gx-nring__s").filter((p) => String(p.getAttribute("class") || "").includes("is-bad")).length;
  const childClasses = dlg.body.childNodes.map((c) => c.getAttribute("class") || c.nodeName);
  const inlineStyle = dlg.body.hasInlineStyle() || dlg.foot.hasInlineStyle();
  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ bodyText, footText, warns, dangers, ringDone, ringBad, childClasses, inlineStyle }));
})();
"""
            res = _run_node(script)
            self.assertIn(want["head"], res["bodyText"], lang)
            self.assertNotIn(want["stopped"], res["bodyText"], lang)
            self.assertNotIn("E_LEG_DOWN", res["bodyText"], lang)
            self.assertEqual(res["dangers"], [], lang)
            self.assertEqual(res["ringDone"], 5, lang)
            self.assertEqual(res["ringBad"], 0, lang)
            self.assertEqual(len(res["warns"]), 1, res["warns"])
            self.assertEqual(res["warns"][0]["title"], want["warn_t"])
            self.assertEqual(res["warns"][0]["body"], want["warn_b"])
            self.assertEqual(res["warns"][0]["btns"], [{"text": want["retry"], "disabled": False, "busy": None}])
            self.assertIn(want["xui"], res["bodyText"])
            self.assertIn(want["lock"], res["bodyText"])
            self.assertIn(want["finish"], res["footText"])
            self.assertFalse(res["inlineStyle"])
            # Warning sits right below ring and above exits list
            ring_idx = res["childClasses"].index("gx-nring")
            warn_idx = next(i for i, c in enumerate(res["childClasses"]) if "gx-al--warning" in c)
            list_idx = res["childClasses"].index("gx-list")
            self.assertEqual(warn_idx, ring_idx + 1, res["childClasses"])
            self.assertEqual(list_idx, warn_idx + 1, res["childClasses"])

    def test_step3_generic_partial_down_uses_someDownB(self):
        """When down exits are not strictly IPv4-down + IPv6-up (e.g. IPv6 down or mixed), Step 3 uses nw.someDownB."""
        script = self._step3_harness("ru") + r"""
const state = {
  loadExitsCalls: 0,
  retryCalls: [],
  exits: [
    { id: "e-v4-awg", name: "AmneziaWG · 192.0.2.80", usable: true, pstate: "ok" },
    { id: "e-v6-awg", name: "AmneziaWG · 2001:db8::80", usable: false, pstate: "off" },
  ],
  listDoc: () => ({
    kaskad_v6: true,
    nodes: [{
      id: "n-35800002", host: "192.0.2.80", step: "done", state: "ready",
      code: "E_LEGS_SOME", detail: { down: 1, total: 2 },
      managed: true, products: [{ id: "goamnezia" }],
      exits: [
        { id: "e-v4-awg", family: 4, where: "AmneziaWG · 192.0.2.80" },
        { id: "e-v6-awg", family: 6, where: "AmneziaWG · 2001:db8::80" },
      ],
      ring: { stage: 5, stage_part: 1.0, error: false, fact: "" },
    }],
  }),
};
const host = makeHost(state);
(async () => {
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800002", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const warns = host.getDlg().body.querySelectorAll(".gx-al--warning").map((w) => [w.getAttribute("data-title"), w.getAttribute("data-body")]);
  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ warns }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["warns"], [[
            "Не отвечают выходы: 1 из 2",
            "Установка и защита ноды завершены. Трафик пойдёт через работающие выходы — можно продолжать.",
        ]])

    def test_step3_retry_button_disables_and_repolls_and_handles_error(self):
        """Clicking [Проверить снова] runs retryDoneNode: sets disabled + aria-busy, guards double-click, reloads exits, repolls, and clears on error."""
        script = self._step3_harness("ru") + r"""
let resolveRetry, rejectRetry;
let mode = "ok";
const state = {
  loadExitsCalls: 0,
  retryCalls: [],
  exits: [
    { id: "e-v4", name: "AWG · 192.0.2.80", usable: false, pstate: "off" },
    { id: "e-v6", name: "AWG · 2001:db8::80", usable: true, pstate: "ok" },
  ],
  onRetry: () => new Promise((res, rej) => { resolveRetry = res; rejectRetry = rej; }),
  listDoc: () => ({
    kaskad_v6: true,
    nodes: [{
      id: "n-35800003", host: "192.0.2.80", step: "done", state: "ready",
      code: mode === "recovered" ? null : "E_LEGS_SOME",
      managed: true, products: [{ id: "goamnezia" }],
      exits: [
        { id: "e-v4", family: 4, where: "AWG · 192.0.2.80" },
        { id: "e-v6", family: 6, where: "AWG · 2001:db8::80" },
      ],
      ring: { stage: 5, stage_part: 1.0, error: false, fact: "" },
    }],
  }),
};
const host = makeHost(state);
(async () => {
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800003", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const dlg = host.getDlg();
  const findRetry = () => { const w = dlg.body.querySelectorAll(".gx-al--warning")[0]; return w ? (w.querySelectorAll("button")[0] || null) : null; };
  const b1 = findRetry();
  b1.click();
  // Second click while retrying must be ignored
  const bBusy = findRetry();
  const busyState = { disabled: bBusy.disabled, ariaBusy: bBusy.getAttribute("aria-busy") };
  bBusy.click();
  const callsWhileBusy = state.retryCalls.length;
  // First reject -> W.retrying resets and error banner appears
  rejectRetry(new Error("SSH timeout"));
  await new Promise((r) => setTimeout(r, 20));
  const bAfterErr = findRetry();
  const afterErr = {
    disabled: bAfterErr.disabled,
    ariaBusy: bAfterErr.getAttribute("aria-busy"),
    errText: dlg.body.querySelectorAll(".gx-al--danger").map((x) => x.text()),
  };
  // Now retry succeeds and IPv4 exit recovers
  bAfterErr.click();
  mode = "recovered";
  state.exits[0].usable = true;
  state.exits[0].pstate = "ok";
  resolveRetry({ ok: true });
  await new Promise((r) => setTimeout(r, 30));
  const afterRecover = {
    warnCount: dlg.body.querySelectorAll(".gx-al--warning").length,
    bodyText: dlg.body.text(),
    retryCalls: state.retryCalls,
    loadExitsCalls: state.loadExitsCalls,
  };
  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ busyState, callsWhileBusy, afterErr, afterRecover }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["busyState"], {"disabled": True, "ariaBusy": "true"})
        self.assertEqual(res["callsWhileBusy"], 1)
        self.assertFalse(res["afterErr"]["disabled"])
        self.assertIsNone(res["afterErr"]["ariaBusy"])
        self.assertIn("SSH timeout", res["afterErr"]["errText"][0])
        self.assertEqual(res["afterRecover"]["warnCount"], 0)
        self.assertIn("Готово: 2 выхода работают", res["afterRecover"]["bodyText"])
        self.assertEqual(res["afterRecover"]["retryCalls"], ["n-35800003", "n-35800003"])
        self.assertGreaterEqual(res["afterRecover"]["loadExitsCalls"], 2)

    def test_step3_leg_down_0_of_4_still_shows_post_install_controls(self):
        """When 0/4 exits answer (state=leg_down, ring.error=true, step=access/done), user STILL gets
        nw.manage, one-time access / 3X-UI access, and DOCKER-USER toggle."""
        script = self._step3_harness("ru") + r"""
let stepVal = "done", accessVal = "";
const state = {
  loadExitsCalls: 0,
  retryCalls: [],
  exits: [
    { id: "e-1", name: "AWG · 192.0.2.80", usable: false, pstate: "off" },
    { id: "e-2", name: "VLESS · 192.0.2.80", usable: false, pstate: "off" },
  ],
  listDoc: () => ({
    kaskad_v6: true,
    nodes: [{
      id: "n-35800004", host: "192.0.2.80", step: stepVal, access: accessVal,
      state: "leg_down", code: "E_LEG_DOWN", text: "выходы не отвечают: ни один выход не ответил",
      managed: true, running: false, has_xui_access: true, xui_panel_port: 2096, docker_user_lock: true,
      products: [{ id: "goamnezia" }, { id: "govless" }],
      exits: [
        { id: "e-1", family: 4, where: "AWG · 192.0.2.80" },
        { id: "e-2", family: 4, where: "VLESS · 192.0.2.80" },
      ],
      ring: { stage: 5, stage_part: 1.0, error: true, fact: "" },
    }],
  }),
};
const host = makeHost(state);
(async () => {
  // Case A: step=done (has_xui_access + DOCKER-USER + nw.manage)
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800004", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const doneText = host.getDlg().body.text();
  const doneDangers = host.getDlg().body.querySelectorAll(".gx-al--danger").map((x) => x.getAttribute("data-code"));
  const doneWarns = host.getDlg().body.querySelectorAll(".gx-al--warning").length;
  ctx.window.KaskadNodeAdd.close();

  // Case B: step=access, access=pending (one-time access button + DOCKER-USER + nw.manage)
  stepVal = "access";
  accessVal = "pending";
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800004", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const accessText = host.getDlg().body.text();
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ doneText, doneDangers, doneWarns, accessText }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["doneDangers"], ["E_LEG_DOWN"])
        self.assertEqual(res["doneWarns"], 0)
        self.assertIn("Защита UDP-портов (DOCKER-USER)", res["doneText"])
        self.assertIn("Показать доступ 3X-UI", res["doneText"])
        self.assertIn("goamnezia / govless", res["doneText"])
        self.assertIn("Доступ в панель продукта показывается один раз.", res["accessText"])
        self.assertIn("Защита UDP-портов (DOCKER-USER)", res["accessText"])
        self.assertIn("goamnezia / govless", res["accessText"])

    def test_step3_suppressions_checking_k6no_and_code_fallback(self):
        """Step 3 suppresses someDown while checking (unknown) or when W.k6no=true,
        and shows fallback warning when !upXs && !downXs && code === E_LEGS_SOME."""
        script = self._step3_harness("ru") + r"""
let k6 = true;
let curExits = [];
let curNodeExits = [];
let curCode = "E_LEGS_SOME";
const state = {
  loadExitsCalls: 0,
  retryCalls: [],
  get exits() { return curExits; },
  listDoc: () => ({
    kaskad_v6: k6,
    nodes: [{
      id: "n-35800005", host: "192.0.2.80", step: "done", state: "ready",
      code: curCode, managed: true, products: [{ id: "goamnezia" }],
      exits: curNodeExits,
      ring: { stage: 5, stage_part: 1.0, error: false, fact: "" },
    }],
  }),
};
const host = makeHost(state);
(async () => {
  // 1) checking=true (one exit unknown) -> NO warning yet
  k6 = true;
  curNodeExits = [{ id: "e1", family: 4, where: "AWG · 192.0.2.80" }, { id: "e2", family: 6, where: "AWG · 2001:db8::80" }];
  curExits = [{ id: "e1", name: "AWG · 192.0.2.80", usable: false, pstate: "unknown" }, { id: "e2", name: "AWG · 2001:db8::80", usable: true, pstate: "ok" }];
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800005", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const checkingWarns = host.getDlg().body.querySelectorAll(".gx-al--warning").map((w) => w.getAttribute("data-title"));
  ctx.window.KaskadNodeAdd.close();

  // 2) kaskad_v6=false (W.k6no=true) with ONLY IPv6 down -> only nw.k6T warning, NO nw.someDownT duplicate
  k6 = false;
  curExits = [{ id: "e1", name: "AWG · 192.0.2.80", usable: true, pstate: "ok" }, { id: "e2", name: "AWG · 2001:db8::80", usable: false, pstate: "off" }];
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800005", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const k6noWarns = host.getDlg().body.querySelectorAll(".gx-al--warning").map((w) => w.getAttribute("data-title"));
  ctx.window.KaskadNodeAdd.close();

  // 2b) P1: kaskad_v6=false (W.k6no=true) when down exit is IPv4 -> DO show nw.someDownT (do not suppress IPv4 warning!)
  k6 = false;
  curExits = [{ id: "e1", name: "AWG · 192.0.2.80", usable: false, pstate: "off" }, { id: "e2", name: "AWG · 2001:db8::80", usable: true, pstate: "ok" }];
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800005", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const k6noV4DownWarns = host.getDlg().body.querySelectorAll(".gx-al--warning").map((w) => w.getAttribute("data-title"));
  ctx.window.KaskadNodeAdd.close();

  // 3) !upXs && !downXs (exits without id, so not checking) && code === E_LEGS_SOME -> fallback warning
  k6 = true;
  curNodeExits = [{ id: "", family: 4, where: "AWG · 192.0.2.80" }, { id: "", family: 6, where: "AWG · 2001:db8::80" }];
  curExits = [];
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800005", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const fallbackWarns = host.getDlg().body.querySelectorAll(".gx-al--warning").map((w) => [w.getAttribute("data-title"), w.getAttribute("data-body")]);
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ checkingWarns, k6noWarns, k6noV4DownWarns, fallbackWarns }));
})();
"""
        res = _run_node(script)
        self.assertEqual(res["checkingWarns"], [])
        self.assertEqual(res["k6noWarns"], ["У сервера goKaskad K-3 нет IPv6"])
        self.assertIn("Не отвечают выходы: 1 из 2", res["k6noV4DownWarns"])
        self.assertEqual(res["fallbackWarns"], [[
            "Не отвечают выходы: 2 из 2",
            "Установка и защита ноды завершены. Трафик пойдёт через работающие выходы — можно продолжать.",
        ]])

    def test_step3_s2_retry_settles_past_stale_exits_snapshot_and_bad_retry_busy(self):
        """S2: After [Check again], pollNode keeps polling when N.retry clears node.code while collector snapshot
        still has pstate=off until a later poll tick; danger retry button also routes through retryDoneNode."""
        script = self._step3_harness("ru").replace(
            "Date, Math, Number, String, Array, Object, Promise, Map, Set, setTimeout, clearTimeout,",
            "Date, Math, Number, String, Array, Object, Promise, Map, Set, setTimeout: (fn, ms) => setTimeout(fn, ms >= 1000 ? 25 : ms), clearTimeout,",
        ) + r"""
let retried = false;
let pollsAfterRetry = 0;
const state = {
  loadExitsCalls: 0,
  retryCalls: [],
  exits: [
    { id: "e-v4", name: "AWG · 192.0.2.80", usable: false, pstate: "off" },
    { id: "e-v6", name: "AWG · 2001:db8::80", usable: true, pstate: "ok" },
  ],
  onRetry: () => { retried = true; return Promise.resolve({ ok: true }); },
  listDoc: () => {
    if (retried) {
      pollsAfterRetry += 1;
      if (pollsAfterRetry >= 2) {
        state.exits[0].usable = true;
        state.exits[0].pstate = "ok";
      }
    }
    return {
      kaskad_v6: true,
      nodes: [{
        id: "n-35800009", host: "192.0.2.80", step: "done", state: "ready",
        code: retried ? null : "E_LEGS_SOME",
        managed: true, running: false, products: [{ id: "goamnezia" }],
        exits: [
          { id: "e-v4", family: 4, where: "AWG · 192.0.2.80" },
          { id: "e-v6", family: 6, where: "AWG · 2001:db8::80" },
        ],
        ring: { stage: 5, stage_part: 1.0, error: false, fact: "" },
      }],
    };
  },
};
const host = makeHost(state);
(async () => {
  ctx.window.KaskadNodeAdd.open(host, { node: "n-35800009", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const dlg = host.getDlg();
  const warnBtn = dlg.body.querySelectorAll(".gx-al--warning")[0].querySelectorAll("button")[0];
  warnBtn.click();
  // Wait for 2nd poll tick (25ms each) after stale tick 1
  await new Promise((r) => setTimeout(r, 120));
  const settled = {
    pollsAfterRetry,
    warnCount: dlg.body.querySelectorAll(".gx-al--warning").length,
    bodyText: dlg.body.text(),
  };
  ctx.window.KaskadNodeAdd.close();

  // Also check 0/2 leg_down danger retry button routes through retryDoneNode (disabled + aria-busy while pending)
  let resolveBad;
  const state2 = {
    loadExitsCalls: 0,
    retryCalls: [],
    exits: [
      { id: "e-1", name: "AWG · 192.0.2.80", usable: false, pstate: "off" },
      { id: "e-2", name: "AWG · 2001:db8::80", usable: false, pstate: "off" },
    ],
    onRetry: () => new Promise((res) => { resolveBad = res; }),
    listDoc: () => ({
      kaskad_v6: true,
      nodes: [{
        id: "n-35800010", host: "192.0.2.80", step: "done", state: "leg_down",
        code: "E_LEG_DOWN", text: "выходы не отвечают",
        managed: true, running: false, products: [{ id: "goamnezia" }],
        exits: [
          { id: "e-1", family: 4, where: "AWG · 192.0.2.80" },
          { id: "e-2", family: 6, where: "AWG · 2001:db8::80" },
        ],
        ring: { stage: 5, stage_part: 1.0, error: true, fact: "" },
      }],
    }),
  };
  const host2 = makeHost(state2);
  ctx.window.KaskadNodeAdd.open(host2, { node: "n-35800010", host: "192.0.2.80" });
  await new Promise((r) => setTimeout(r, 20));
  const badBtn = host2.getDlg().body.querySelectorAll(".gx-al--danger")[0].querySelectorAll("button")[0];
  badBtn.click();
  const badBusyBtn = host2.getDlg().body.querySelectorAll(".gx-al--danger")[0].querySelectorAll("button")[0];
  const badBusy = { disabled: badBusyBtn.disabled, ariaBusy: badBusyBtn.getAttribute("aria-busy") };
  resolveBad({ ok: true });
  await new Promise((r) => setTimeout(r, 20));
  ctx.window.KaskadNodeAdd.close();

  console.log(JSON.stringify({ settled, badBusy }));
})();
"""
        res = _run_node(script)
        self.assertGreaterEqual(res["settled"]["pollsAfterRetry"], 2)
        self.assertEqual(res["settled"]["warnCount"], 0)
        self.assertIn("Готово: 2 выхода работают", res["settled"]["bodyText"])
        self.assertEqual(res["badBusy"], {"disabled": True, "ariaBusy": "true"})

    def test_ndsub_partial_legs_warning_unknown_and_v6no_dedup(self):
        """ndSub renders nd.someDownT/B above exits list when live>0 && badCount>0,
        ignores unknown exits, and skips duplicating when nodesData().v6no and all bad rows are IPv6."""
        app_js = _read("app.js")
        parts = "\n".join(
            jsparts.const(app_js, n) if n != "ndSub" else jsparts.function(app_js, n)
            for n in ("ND_PURGE", "ND_DELETING", "ndDeleting", "ndLabelable", "ndWord", "ndWhy",
                      "ndCodeShown", "ndCanProbe", "ND_COMPAT_HEALED", "ndSub")
        )
        script = r"""
const fs = require("fs");
const vm = require("vm");
function loadDict(file, prop) {
  const c = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, "utf8"), c);
  return c.window[prop];
}
const ru = loadDict(%s, "KASKAD_I18N");
const en = loadDict(%s, "KASKAD_I18N_EN");
let D = ru;
const t = (k, v) => {
  let s = D[k] || k;
  if (v) for (const [vk, vv] of Object.entries(v)) s = s.replaceAll("{" + vk + "}", String(vv));
  return s;
};
const arr = (v) => (Array.isArray(v) ? v : []);
const SM = () => false;
const U = {
  al: (tone, title, text) => ({ u: "al", tone, title, text }),
  p: (x) => ({ u: "p", x }),
  list: (items) => ({ u: "list", items }),
  chip: (x, tone) => ({ u: "chip", x, tone }),
  kv: (rows) => ({ u: "kv", rows }),
  btn: (label) => ({ u: "btn", label }),
  btns: (xs) => ({ u: "btns", xs }),
};
let LIVE = { all: 0, live: 0, rows: [] };
let BAD = false;
let NODES_DATA = { v6no: false };
const ndLive = () => LIVE;
const ndBad = () => BAD;
const nodesData = () => NODES_DATA;
const exRowSt = (r) => ({ w: r.usable ? "ok" : "bad", dot: r.usable ? "on" : "bad" });
const exNameOf = (r) => r.name;
const exTypeText = () => "";
const exIpWord = () => "";
const ndCanAdd = () => false;
%s
const baseNode = {
  id: "n-1", host: "192.0.2.80", state: "ready", running: false, halted: false,
  managed: true, hasXuiAccess: false, access: "", reachText: "", left: [], kept: [],
  exits: [
    { id: "e1", where: "AWG · 192.0.2.80", addr: "192.0.2.80", family: 4 },
    { id: "e2", where: "AWG · 2001:db8::80", addr: "2001:db8::80", family: 6 },
    { id: "e3", where: "VLESS · 192.0.2.80", addr: "192.0.2.80", family: 4 },
    { id: "e4", where: "VLESS · 2001:db8::80", addr: "2001:db8::80", family: 6 },
  ],
};
// 1) 2 IPv4 down + 2 IPv6 up -> warning above list (RU & EN)
LIVE = {
  all: 4, live: 2,
  rows: [
    { id: "e1", name: "AWG v4", usable: false, pstate: "off", ip: "v4" },
    { id: "e2", name: "AWG v6", usable: true, pstate: "ok", ip: "v6" },
    { id: "e3", name: "VLESS v4", usable: false, pstate: "off", ip: "v4" },
    { id: "e4", name: "VLESS v6", usable: true, pstate: "ok", ip: "v6" },
  ],
};
const ruOut = ndSub(baseNode);
D = en;
const enOut = ndSub(baseNode);
D = ru;

// 2) unknown exits must NOT trigger warning
LIVE = {
  all: 2, live: 1,
  rows: [
    { id: "e1", name: "AWG v4", usable: false, pstate: "unknown", ip: "v4" },
    { id: "e2", name: "AWG v6", usable: true, pstate: "ok", ip: "v6" },
  ],
};
const unkOut = ndSub(baseNode).filter((x) => x.u === "al");

// 3) v6no=true and ALL bad rows are IPv6 -> skip duplicate warning
NODES_DATA = { v6no: true };
LIVE = {
  all: 2, live: 1,
  rows: [
    { id: "e1", name: "AWG v4", usable: true, pstate: "ok", ip: "v4" },
    { id: "e2", name: "AWG v6", usable: false, pstate: "off", ip: "v6" },
  ],
};
const v6OnlySkip = ndSub(baseNode).filter((x) => x.u === "al");

// 4) v6no=true but an IPv4 row is bad -> DO show warning
LIVE = {
  all: 2, live: 1,
  rows: [
    { id: "e1", name: "AWG v4", usable: false, pstate: "off", ip: "v4" },
    { id: "e2", name: "AWG v6", usable: true, pstate: "ok", ip: "v6" },
  ],
};
const v4BadWithV6No = ndSub(baseNode).filter((x) => x.u === "al");

console.log(JSON.stringify({
  ruWarn: ruOut.filter((x) => x.u === "al"),
  ruOrder: ruOut.map((x) => x.u),
  enWarn: enOut.filter((x) => x.u === "al"),
  unkOut,
  v6OnlySkip,
  v4BadWithV6No,
}));
""" % (
            json.dumps(os.path.join(STATIC, "i18n-ru.js")),
            json.dumps(os.path.join(STATIC, "i18n-en.js")),
            parts,
        )
        res = _run_node(script)
        self.assertEqual(res["ruWarn"], [{
            "u": "al",
            "tone": "warning",
            "title": "Не отвечают выходы: 2 из 4",
            "text": "Нода и защита настроены — трафик идёт через работающие выходы.",
        }])
        self.assertEqual(res["enWarn"], [{
            "u": "al",
            "tone": "warning",
            "title": "Exits not answering: 2 of 4",
            "text": "The exit node and its protection are configured — traffic uses the working exits.",
        }])
        self.assertLess(res["ruOrder"].index("al"), res["ruOrder"].index("list"))
        self.assertEqual(res["unkOut"], [])
        self.assertEqual(res["v6OnlySkip"], [])
        self.assertEqual(len(res["v4BadWithV6No"]), 1)

    def test_ru_en_i18n_parity_and_exact_keys(self):
        """Both pages/nodes-i18n-{ru,en}.js and i18n-{ru,en}.js keep exact RU/EN key parity and exact new strings."""
        script = r"""
const fs = require("fs");
const vm = require("vm");
function load(file, prop, sub) {
  const c = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, "utf8"), c);
  return sub ? c.window[prop][sub] : c.window[prop];
}
function check(ru, en) {
  const rk = Object.keys(ru).sort(), ek = Object.keys(en).sort();
  return {
    same: JSON.stringify(rk) === JSON.stringify(ek),
    onlyRu: rk.filter((k) => !Object.prototype.hasOwnProperty.call(en, k)),
    onlyEn: ek.filter((k) => !Object.prototype.hasOwnProperty.call(ru, k)),
  };
}
const nRu = load(%s, "KASKAD_I18N_ADD", "nodes");
const nEn = load(%s, "KASKAD_I18N_ADD_EN", "nodes");
const mRu = load(%s, "KASKAD_I18N");
const mEn = load(%s, "KASKAD_I18N_EN");
console.log(JSON.stringify({
  nodesParity: check(nRu, nEn),
  mainParity: check(mRu, mEn),
  nwRu: [nRu["nw.someDownT"], nRu["nw.someDownB"], nRu["nw.someDownV4"]],
  nwEn: [nEn["nw.someDownT"], nEn["nw.someDownB"], nEn["nw.someDownV4"]],
  ndRu: [mRu["nd.someDownT"], mRu["nd.someDownB"]],
  ndEn: [mEn["nd.someDownT"], mEn["nd.someDownB"]],
}));
""" % (
            json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-ru.js")),
            json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-en.js")),
            json.dumps(os.path.join(STATIC, "i18n-ru.js")),
            json.dumps(os.path.join(STATIC, "i18n-en.js")),
        )
        res = _run_node(script)
        self.assertTrue(res["nodesParity"]["same"], res["nodesParity"])
        self.assertTrue(res["mainParity"]["same"], res["mainParity"])
        self.assertEqual(res["nwRu"], [
            "Не отвечают выходы: {down} из {n}",
            "Установка и защита ноды завершены. Трафик пойдёт через работающие выходы — можно продолжать.",
            "Выходы по IPv4 не отвечают, но IPv6 работает. Установка и защита ноды завершены — трафик пойдёт по IPv6.",
        ])
        self.assertEqual(res["nwEn"], [
            "Exits not answering: {down} of {n}",
            "Node installation and protection are complete. Traffic will use the working exits — you can continue.",
            "IPv4 exits do not answer, while IPv6 works. Node installation and protection are complete — traffic will use IPv6.",
        ])
        self.assertEqual(res["ndRu"], [
            "Не отвечают выходы: {down} из {n}",
            "Нода и защита настроены — трафик идёт через работающие выходы.",
        ])
        self.assertEqual(res["ndEn"], [
            "Exits not answering: {down} of {n}",
            "The exit node and its protection are configured — traffic uses the working exits.",
        ])

    def test_dev_mock_nodes_partial_scenario(self):
        """dev-mock-nodes.js ?nodes=partial exposes state=ready, code=E_LEGS_SOME, 2 IPv4 down + 2 IPv6 up, docker_user_lock=true."""
        script = r"""
const fs = require("fs");
const vm = require("vm");
const baseExits = { ok: true, exits: [{ id: "e-base000001", index: 1, name: "Base", health: "ok", state: "alive", alive: true, usable: true }] };
const mockObj = {
  fetch: (url) => {
    if (String(url).includes("/api/gw/exits")) {
      return Promise.resolve(new Response(JSON.stringify(JSON.parse(JSON.stringify(baseExits))), { status: 200, headers: { "Content-Type": "application/json" } }));
    }
    return Promise.resolve(new Response(JSON.stringify({}), { status: 404, headers: { "Content-Type": "application/json" } }));
  },
};
const ctx = {
  window: {
    location: { search: "?nodes=partial", origin: "http://127.0.0.1:8080", href: "http://127.0.0.1:8080/?nodes=partial" },
    KASKAD_MOCK: mockObj,
  },
  document: { documentElement: { lang: "ru" } },
  URL, URLSearchParams, Response, Date, Math, Promise, setTimeout, clearTimeout,
};
ctx.window.window = ctx.window;
ctx.location = ctx.window.location;
vm.runInNewContext(fs.readFileSync(%s, "utf8"), ctx);
(async () => {
  const nDoc = await (await mockObj.fetch("/api/gw/nodes", { method: "GET" })).json();
  const eDoc = await (await mockObj.fetch("/api/gw/exits", { method: "GET" })).json();
  const n = nDoc.nodes[0];
  const nodeExits = eDoc.exits.filter((e) => e.node && e.node.id === n.id);
  console.log(JSON.stringify({
    state: n.state,
    code: n.code,
    detail: n.detail,
    docker_user_lock: n.docker_user_lock,
    has_xui_access: n.has_xui_access,
    ring: n.ring,
    families: n.exits.map((e) => e.family),
    exitStatuses: nodeExits.map((e) => ({ ip: e.ip, usable: e.usable, health: e.health, state: e.state })),
  }));
})();
""" % json.dumps(os.path.join(STATIC, "dev-mock-nodes.js"))
        res = _run_node(script)
        self.assertEqual(res["state"], "ready")
        self.assertEqual(res["code"], "E_LEGS_SOME")
        self.assertEqual(res["detail"], {"down": 2, "total": 4})
        self.assertTrue(res["docker_user_lock"])
        self.assertTrue(res["has_xui_access"])
        self.assertEqual(res["ring"]["stage"], 5)
        self.assertEqual(res["ring"]["stage_part"], 1)
        self.assertFalse(res["ring"]["error"])
        self.assertEqual(res["families"], [4, 6, 4, 6])
        v4 = [x for x in res["exitStatuses"] if x["ip"] == "v4"]
        v6 = [x for x in res["exitStatuses"] if x["ip"] == "v6"]
        self.assertEqual(len(v4), 2)
        self.assertEqual(len(v6), 2)
        self.assertTrue(all(not x["usable"] and x["health"] == "off" and x["state"] == "dead" for x in v4))
        self.assertTrue(all(x["usable"] and x["health"] == "ok" and x["state"] == "alive" for x in v6))


if __name__ == "__main__":
    unittest.main()
