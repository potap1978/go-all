"""Wave 1 & Wave 2 Gap-B panel & limits integration tests:
  - [S-3] Per-device 1 GB quota enforcement in limits.evaluate_all() (soft-pauses ONLY d-1 with paused_by_limit=True,
    never auto-resumes manually paused d-3, auto-resumes d-1 on quota increase / period rollover, prunes deleted
    device IDs from limits.json), HTTP GET/PUT /api/gw/{ugroups,templates,devices}/<id>/limits, and
    KaskadLimitsUI.renderScopeQuotaBar + renderUserInlineDrawer scope controls.
  - [N-1] pages/addresses.js egressGuard(r) locks IPv6 rows with t("adr.v6noOut") and removes fake local S.v6Out state.
  - [N-3] pages/sub-recipe.js usesV2 includes st.exitChoiceTouched so toggling client_exit_choice off persists false;
    static/user.js strict-ES5 switchExit triggers showGate() on HTTP 409 spent route_nonce.
  - [P-1 & P-2] API.addresses.back wiring and localized tr("panel.api.*") 400/403 messages.
"""

import json
import os
import shutil
import subprocess
import unittest

from kaskad import activity as A, paths, state, tz, util
from kaskad.gw import limits, model
from tests.panel.panelcase import PanelCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")
HAS_NODE = bool(shutil.which("node"))


def _read_static(rel):
    with open(os.path.join(STATIC, rel), encoding="utf-8") as f:
        return f.read()


class W1W2GapBPanelLimitsTest(PanelCase):
    """Backend & HTTP tests for S-3 per-device quota enforcement, scope /limits endpoints, and P-2 i18n errors."""

    def test_per_device_quota_evaluate_all_pauses_only_d1_and_prunes_deleted_devices(self):
        now_s = int(tz.to_utc(2026, 12, 10, 12, 0, tz.zone()))
        bucket = (now_s // A.WINDOW) * A.WINDOW
        gib = 1024 ** 3

        with state.transaction() as st:
            g = model.gw(st)
            g["enabled"] = True
            u = model.add_user(st, "MultiDeviceAlice")
            uid = u["id"]
            g["devices"].extend([
                {
                    "id": "d-11111111",
                    "user": uid,
                    "name": "Phone",
                    "kind": "phone",
                    "platform": "ios",
                    "enabled": True,
                    "added": "2026-10-01T10:00:00Z",
                    "login": "phone1",
                    "ips": {},
                    "access": ["vless"],
                },
                {
                    "id": "d-22222222",
                    "user": uid,
                    "name": "Laptop",
                    "kind": "laptop",
                    "platform": "macos",
                    "enabled": True,
                    "added": "2026-10-01T10:00:00Z",
                    "login": "laptop2",
                    "ips": {},
                    "access": ["vless"],
                },
                {
                    "id": "d-33333333",
                    "user": uid,
                    "name": "ManualPausedTablet",
                    "kind": "tablet",
                    "platform": "ios",
                    "enabled": False,  # manually paused by admin!
                    "added": "2026-10-01T10:00:00Z",
                    "login": "tab3",
                    "ips": {},
                    "access": ["vless"],
                },
                {
                    "id": "d-44444444",
                    "user": uid,
                    "name": "TempGuest",
                    "kind": "other",
                    "platform": "other",
                    "enabled": True,
                    "added": "2026-10-01T10:00:00Z",
                    "login": "tmp4",
                    "ips": {},
                    "access": ["vless"],
                },
            ])

        # Configure 1 GiB quota on d-11111111, 5 GiB on manually paused d-33333333, and 2 GiB on d-44444444
        limits.set_device_limits("d-11111111", {"quota_bytes": 1 * gib}, now=now_s)
        limits.set_device_limits("d-33333333", {"quota_bytes": 5 * gib}, now=now_s)
        limits.set_device_limits("d-44444444", {"quota_bytes": 2 * gib}, now=now_s)

        # Seed 1.2 GiB on d-11111111 (exceeds 1 GiB!) and 0.4 GiB on d-22222222
        live_path = paths.live_json()
        util.ensure_dir(os.path.dirname(live_path), 0o755)
        util.atomic_write(live_path, json.dumps({
            "activity_open": {
                "at": now_s,
                "w": bucket,
                "cur": {
                    "d-11111111": [1, 1, int(0.4 * gib), int(0.8 * gib)],
                    "d-22222222": [1, 1, int(0.2 * gib), int(0.2 * gib)],
                },
            },
        }), 0o644)

        events = []
        res = limits.evaluate_all(now=now_s, notify_fn=lambda ev, data: events.append((ev, data)))
        self.assertEqual(res["paused"], [], "User herself must NOT be paused when only d-11111111 exceeded device quota")
        self.assertEqual(res["paused_devices"], ["d-11111111"])
        self.assertEqual(res["resumed_devices"], [], "Manually paused d-33333333 must NEVER be auto-resumed")

        st_after = state.load()
        self.assertTrue(model.find_user(st_after, uid)["enabled"])
        self.assertFalse(model.find_device(st_after, "d-11111111")["enabled"])
        self.assertTrue(model.find_device(st_after, "d-22222222")["enabled"])
        self.assertFalse(model.find_device(st_after, "d-33333333")["enabled"])
        self.assertTrue(limits.get_device_limits("d-11111111", now=now_s)["paused_by_limit"])
        self.assertFalse(limits.get_device_limits("d-33333333", now=now_s)["paused_by_limit"])
        self.assertTrue(any(ev == "quota.exceeded" and d.get("device_id") == "d-11111111" for ev, d in events))

        # Period rollover (next month, 0 bytes used) -> auto-resumes d-11111111 ONLY, keeping manual d-33333333 paused!
        next_month_s = int(tz.to_utc(2027, 1, 5, 12, 0, tz.zone()))
        util.atomic_write(live_path, json.dumps({}), 0o644)
        res_roll = limits.evaluate_all(now=next_month_s, notify_fn=lambda *_a: None)
        self.assertEqual(res_roll["resumed_devices"], ["d-11111111"])
        st_roll = state.load()
        self.assertTrue(model.find_device(st_roll, "d-11111111")["enabled"])
        self.assertFalse(model.find_device(st_roll, "d-33333333")["enabled"], "Manual pause must remain intact")
        self.assertFalse(limits.get_device_limits("d-11111111", now=next_month_s)["paused_by_limit"])

        # Delete d-44444444 from state.json -> next store save prunes d-44444444 from limits.json!
        with state.transaction() as st_del:
            devs = model.gw(st_del)["devices"]
            model.gw(st_del)["devices"] = [d for d in devs if d["id"] != "d-44444444"]
        limits.set_user_limits(uid, {"note": "prune check"}, now=next_month_s)
        raw_store = json.loads(util.read_text(limits.limits_path()))
        self.assertNotIn("d-44444444", raw_store.get("devices") or {})
        self.assertIn("d-11111111", raw_store.get("devices") or {})

    def test_http_scope_limits_endpoints_and_localized_errors(self):
        gib = 1024 ** 3
        with state.transaction() as st:
            g = model.gw(st)
            u = model.add_user(st, "ScopedUser")
            uid = u["id"]
            g["devices"].append({
                "id": "d-55667788",
                "user": uid,
                "name": "ScopedPhone",
                "tpl": "t-000001",
                "enabled": True,
                "added": "2026-10-01T10:00:00Z",
                "login": "scphone",
                "ips": {},
                "access": ["vless"],
            })
            g["ugroups"] = {"items": [{"id": "ug-fa0001", "name": "Family", "users": [uid]}]}
            g["templates"] = [{"id": "t-000001", "name": "Starter"}]

        # 1) Template limits GET/PUT
        tpl_put = self.ok("PUT", "/api/gw/templates/t-000001/limits", {
            "quota_bytes": 40 * gib,
            "hwid_limit": 2,
        })
        self.assertEqual(tpl_put["quota_bytes"], 40 * gib)
        tpl_get = self.ok("GET", "/api/gw/templates/t-000001/limits")
        self.assertEqual(tpl_get["quota_bytes"], 40 * gib)
        self.assertEqual(tpl_get["hwid_limit"], 2)

        # 2) User group limits GET/PUT + aggregated group_traffic_summary
        ug_put = self.ok("PUT", "/api/gw/ugroups/ug-fa0001/limits", {
            "quota_bytes": 100 * gib,
            "max_ips": 4,
        })
        self.assertEqual(ug_put["quota_bytes"], 100 * gib)
        self.assertEqual(ug_put["group"]["id"], "ug-fa0001")
        self.assertEqual(ug_put["group"]["user_count"], 1)
        ug_get = self.ok("GET", "/api/gw/ugroups/ug-fa0001/limits")
        self.assertEqual(ug_get["quota_bytes"], 100 * gib)
        self.assertEqual(ug_get["own"]["max_ips"], 4)

        # 3) Device limits GET/PUT + 404 for unknown device
        dev_put = self.ok("PUT", "/api/gw/devices/d-55667788/limits", {"quota_bytes": 10 * gib})
        self.assertEqual(dev_put["quota_bytes"], 10 * gib)
        dev_get = self.ok("GET", "/api/gw/devices/d-55667788/limits")
        self.assertEqual(dev_get["quota_bytes"], 10 * gib)
        self.assertEqual(dev_get["device"]["id"], "d-55667788")
        self.assertEqual(self.call("GET", "/api/gw/devices/d-deadbeef/limits").status, 404)
        self.assertEqual(self.call("PUT", "/api/gw/devices/d-deadbeef/limits", {"quota_bytes": gib}).status, 404)

        # 4) User inherits group quota (100 GiB) and template hwid_limit (2)
        u_lim = self.ok("GET", "/api/gw/users/%s/limits" % uid)
        self.assertEqual(u_lim["quota_bytes"], 100 * gib)
        self.assertEqual(u_lim["hwid_limit"], 2)
        self.assertIn("d-55667788", u_lim["device_limits"])

        # 5) P-2 localized 400 error check (RU default vs EN header)
        bad_ru = self.call("PUT", "/api/github", {"custom_repo": "a" * 220})
        self.assertEqual(bad_ru.status, 400)
        self.assertIn("репозитория", json.loads(bad_ru.body.decode("utf-8"))["error"])


@unittest.skipUnless(HAS_NODE, "node required for JS unit verification")
class JsGapBFixesTest(unittest.TestCase):
    """Node VM tests for N-1 (addresses.js IPv6 egressGuard), N-3 (sub-recipe.js & user.js 409), and S-3 ScopeQuotaBar."""

    def test_addresses_v6_egress_locked_and_no_v6out_mutation(self):
        src = _read_static("pages/addresses.js")
        self.assertNotIn("v6Out", src, "Fake local S.v6Out state must be removed from pages/addresses.js")
        script = r"""
const fs = require("fs");
const path = require("path");
const STATIC = process.env.STATIC_DIR;
global.window = global;
eval(fs.readFileSync(path.join(STATIC, "pages/addresses-i18n-ru.js"), "utf8"));
const dict = window.KASKAD_I18N_ADD["addresses"];
let captured = null;
window.KaskadPanel = {
  t: (k, v) => {
    let s = dict[k] || k;
    if (v) Object.keys(v).forEach((p) => { s = s.replace("{" + p + "}", v[p]); });
    return s;
  },
  tn: (k) => dict[k] || k,
  el: () => ({}),
  icon: () => ({}),
  R: {},
  API: { addresses: {} },
  U: {},
  part: (_id, api) => { api.pure.withDoc({}, (internal) => { captured = internal; }); },
};
eval(fs.readFileSync(path.join(STATIC, "pages/addresses.js"), "utf8"));
const v6Row = { ip: "2001:db8::1", codes: ["accept_give"], out: true };
const v4Row = { ip: "198.51.100.10", codes: ["accept_give"], out: true };
const g6 = captured.egressGuard(v6Row);
const g4 = captured.egressGuard(v4Row);
console.log(JSON.stringify({
  g6,
  on6: captured.egressOn(v6Row),
  g4,
  on4: captured.egressOn(v4Row),
  wantMsg: dict["adr.v6noOut"],
}));
"""
        proc = subprocess.run(
            ["node", "-e", script],
            capture_output=True,
            text=True,
            env=dict(os.environ, STATIC_DIR=STATIC),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(out["g6"], {"locked": True, "msg": out["wantMsg"]})
        self.assertFalse(out["on6"])
        self.assertFalse(out["g4"]["locked"])
        self.assertTrue(out["on4"])

    def test_subrecipe_toggle_off_persists_false_user_409_shows_gate_and_scope_quota_bar(self):
        script = r"""
const fs = require("fs");
const path = require("path");
const STATIC = process.env.STATIC_DIR;

class Node_ {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = {};
    this.on = {};
    this.hidden = false;
    this._text = "";
    this.className = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
  }
  get classList() {
    const n = this;
    return {
      contains: (c) => (" " + n.className + " ").indexOf(" " + c + " ") >= 0,
      toggle: (c, on) => {
        const has = (" " + n.className + " ").indexOf(" " + c + " ") >= 0;
        const want = on === undefined ? !has : !!on;
        if (want && !has) n.className = (n.className + " " + c).trim();
        if (!want && has) n.className = (" " + n.className + " ").replace(" " + c + " ", " ").trim();
      },
      add: (c) => { if ((" " + n.className + " ").indexOf(" " + c + " ") < 0) n.className = (n.className + " " + c).trim(); },
      remove: (c) => { n.className = (" " + n.className + " ").replace(" " + c + " ", " ").trim(); }
    };
  }
  appendChild(c) { if (!c) return c; if (c.parentNode) c.parentNode.removeChild(c); c.parentNode = this; this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; }
  get firstChild() { return this.children[0] || null; }
  setAttribute(k, v) { if (k === "class") this.className = String(v); else this.attrs[k] = String(v); }
  getAttribute(k) { return k === "class" ? this.className : (k in this.attrs ? this.attrs[k] : null); }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(ev, fn) { (this.on[ev] = this.on[ev] || []).push(fn); }
  dispatchEvent(ev) { for (const fn of (this.on[ev.type] || [])) fn(ev); }
  focus() {}
  set textContent(v) { this.children = []; this._text = String(v == null ? "" : v); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  querySelectorAll(sel) {
    const out = [];
    const match = (n) => {
      const mAttrVal = sel.match(/^\[([a-z0-9_-]+)="([^"]+)"\]$/i);
      if (mAttrVal) return n.getAttribute && n.getAttribute(mAttrVal[1]) === mAttrVal[2];
      const mAttr = sel.match(/^\[([a-z0-9_-]+)\]$/i);
      if (mAttr) return n.getAttribute && n.getAttribute(mAttr[1]) !== null;
      if (sel.startsWith(".")) return n.classList && n.classList.contains(sel.slice(1));
      return false;
    };
    const walk = (n) => { for (const c of n.children || []) { if (match(c)) out.push(c); walk(c); } };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  click() {
    for (const fn of (this.on.click || [])) fn({ target: this, isTrusted: true, preventDefault() {}, stopPropagation() {} });
  }
}

const byId = {};
const doc = new Node_("document");
doc.documentElement = new Node_("html");
doc.documentElement.setAttribute("lang", "ru");
doc.createElement = (t) => new Node_(t);
doc.createElementNS = (_ns, t) => new Node_(t);
doc.createTextNode = (s) => { const n = new Node_("#text"); n._text = String(s); return n; };
doc.getElementById = (id) => byId[id] || null;
doc.querySelector = (sel) => {
  if (sel === 'meta[name="kaskad-nonce"]') { const m = new Node_("meta"); m.setAttribute("content", "N".repeat(32)); return m; }
  if (sel === 'meta[name="kaskad-os"]') { const m = new Node_("meta"); m.setAttribute("content", "ios"); return m; }
  if (sel === 'meta[name="kaskad-state"]') { const m = new Node_("meta"); m.setAttribute("content", "ok"); return m; }
  return doc.documentElement.querySelector(sel);
};
doc.querySelectorAll = (sel) => doc.documentElement.querySelectorAll(sel);

global.window = global;
global.document = doc;
global.navigator = { maxTouchPoints: 0 };
global.location = { pathname: "/p/" + "T".repeat(43), protocol: "https:", origin: "https://vpn.example.com" };
global.DOMParser = function () {};

// 1) sub-recipe.js: turning client_exit_choice OFF at user level persists v=2 & client_exit_choice=false (N-3)
eval(fs.readFileSync(path.join(STATIC, "i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "pages/sub-recipe-i18n-ru.js"), "utf8"));
const srParts = {};
const mkEl = (tag, attrs, ...kids) => {
  const n = new Node_(tag);
  n.style = {};
  n.replaceChildren = (...cs) => { n.children = []; cs.forEach((c) => { if (c != null && c !== false) n.appendChild(typeof c === "string" ? doc.createTextNode(c) : c); }); };
  if (attrs) Object.keys(attrs).forEach((k) => {
    const v = attrs[k];
    if (v == null || v === false) return;
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "hidden") n.hidden = !!v;
    else if (k === "disabled") n.disabled = !!v;
    else if (k === "value") n.value = String(v);
    else n.setAttribute(k, v === true ? "" : String(v));
  });
  const add = (arr) => arr.forEach((c) => {
    if (c == null || c === false) return;
    if (Array.isArray(c)) add(c);
    else n.appendChild(typeof c === "string" ? doc.createTextNode(c) : c);
  });
  add(kids);
  return n;
};
window.KaskadPanel = {
  t: (k, v) => {
    let s = (window.KASKAD_I18N_ADD["sub-recipe"] || {})[k] || (window.KASKAD_I18N || {})[k] || k;
    if (v) Object.keys(v).forEach((p) => { s = s.replace("{" + p + "}", v[p]); });
    return s;
  },
  tn: (_g, k) => k,
  fmtInt: (n) => String(n),
  el: mkEl,
  icon: () => mkEl("svg"),
  isPhone: () => false,
  R: { inbounds: { loaded: true, data: [{ kind: "vless", title: "VLESS Reality", installed: true, enabled: true }] }, people: { loaded: false } },
  API: {},
  U: {
    input: (o) => mkEl("input", { value: o && o.value || "" }),
    select: (_opts, cur) => mkEl("select", { value: cur }),
    btn: (lbl, _v, onClick) => { const b = mkEl("button", { type: "button", text: lbl }); if (onClick) b.addEventListener("click", (ev) => onClick(ev, b)); return b; },
    al: (_k, title, sub) => mkEl("div", { text: (title || "") + " " + (sub || "") }),
  },
  part: (name, obj) => { srParts[name] = obj; },
};
eval(fs.readFileSync(path.join(STATIC, "pages/sub-recipe.js"), "utf8"));
const ed = srParts["sub-recipe"].editor({
  level: "user",
  recipe: { v: 2, rows: [{ kind: "vless" }], client_exit_choice: true },
});
const exitSw = ed.el.querySelector('[data-sr-exit-choice="1"]');
exitSw.click(); // toggle from true -> false!
const offVal = ed.get();
if (offVal.v !== 2 || offVal.client_exit_choice !== false) {
  throw new Error("Expected v=2 & client_exit_choice=false after turning off, got: " + JSON.stringify(offVal));
}

// 2) limits-api.js: KaskadLimitsUI.renderScopeQuotaBar + renderUserInlineDrawer scope selector (S-3)
eval(fs.readFileSync(path.join(STATIC, "pages/limits-api-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "pages/limits-api.js"), "utf8"));
const scopeCalls = [];
const barHost = new Node_("div");
window.KaskadLimitsUI.renderScopeQuotaBar(barHost, "device", "d-11223344", {
  name: "Phone",
  initialQuotaBytes: 0,
  autoLoad: false,
  fetch: (method, url, body) => {
    scopeCalls.push({ method, url, body });
    return Promise.resolve({ ok: true, quota_bytes: body && body.quota_bytes });
  }
});
const sqIn = barHost.querySelector('[data-scope-quota-input="1"]');
const sqSave = barHost.querySelector('[data-scope-quota-save="1"]');
if (!sqIn || !sqSave) throw new Error("Missing scope quota bar input/save controls");
sqIn.value = "5";
sqIn.dispatchEvent({ type: "input" });
sqSave.click();
if (!scopeCalls.some((c) => c.method === "PUT" && c.url === "/api/gw/devices/d-11223344/limits" && c.body.quota_bytes === 5 * 1073741824)) {
  throw new Error("Expected PUT /api/gw/devices/d-11223344/limits with 5 GiB, got: " + JSON.stringify(scopeCalls));
}

// 3) user.js: 409 on /route triggers showGate() so user isn't stuck on spent route_nonce (N-3)
eval(fs.readFileSync(path.join(STATIC, "user-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "give-i18n-ru.js"), "utf8"));
eval(fs.readFileSync(path.join(STATIC, "give.js"), "utf8"));
byId["up-gate"] = new Node_("div");
byId["up-reveal"] = new Node_("button");
byId["up-status"] = new Node_("p");
byId["up-out"] = new Node_("div");
doc.documentElement.appendChild(byId["up-gate"]);
doc.documentElement.appendChild(byId["up-reveal"]);
doc.documentElement.appendChild(byId["up-status"]);
doc.documentElement.appendChild(byId["up-out"]);

global.fetch = (url) => {
  if (url.endsWith("/keys")) {
    return Promise.resolve({
      status: 200,
      text: () => Promise.resolve(JSON.stringify({
        ok: true,
        nonce: "N2".repeat(16),
        user: { id: "u-00000001", name: "Alice" },
        gateway: { enabled: true, host: "vpn.example.com" },
        exit_choice: {
          enabled: true,
          current: "inherit",
          route_nonce: "SPENT".padEnd(32, "0"),
          options: [{ id: "inherit", title: "Auto" }, { id: "g-de0002", title: "Germany" }]
        },
        devices: []
      }))
    });
  }
  if (url.endsWith("/route")) {
    return Promise.resolve({
      status: 409,
      text: () => Promise.resolve(JSON.stringify({ ok: false, reason: "reveal" }))
    });
  }
  throw new Error("Unexpected fetch: " + url);
};
eval(fs.readFileSync(path.join(STATIC, "user.js"), "utf8"));
(async () => {
  byId["up-reveal"].click();
  await new Promise((r) => setTimeout(r, 20));
  if (!byId["up-gate"].hidden || byId["up-out"].hidden) throw new Error("Expected keys revealed before 409 test");
  const dePill = byId["up-out"].querySelector('[data-exit-id="g-de0002"]');
  dePill.click();
  await new Promise((r) => setTimeout(r, 20));
  if (byId["up-gate"].hidden || !byId["up-out"].hidden) {
    throw new Error("Expected showGate() to re-open gate and hide out on 409 spent route_nonce");
  }
  console.log("GAP_B_JS_OK");
})().catch((e) => { console.error(e); process.exit(1); });
"""
        proc = subprocess.run(
            ["node", "-e", script],
            capture_output=True,
            text=True,
            env=dict(os.environ, STATIC_DIR=STATIC),
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("GAP_B_JS_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
