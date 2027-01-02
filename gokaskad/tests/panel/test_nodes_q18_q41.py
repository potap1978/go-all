"""[q18] Panel API & UI tests for IPv4-only domain nodes + 3X-UI access reveal (no-store, CSRF, Origin, masked UI);
[q41] Panel API & UI tests for opt-in DOCKER-USER UDP port protection toggle + dev-mock + RU/EN i18n parity."""

import json
import os
import subprocess
import unittest
from unittest import mock

from kaskad.gw.nodes import flow, manage, store
from tests.panel.panelcase import PanelCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "lib", "kaskad", "panel", "static")


class PanelNodesQ18XuiAccessTest(PanelCase):
    """[q18]: Admin-only 3X-UI access reveal with CSRF/Origin/no-store and zero password leak in GET /api/gw/nodes."""

    def _seed_govless_node(self, nid="n-aabbcc11", with_xui=True):
        rec = {
            "id": nid,
            "host": "198.51.100.18",
            "port": 22,
            "addr4": "198.51.100.18",
            "addr6": None,
            "state": "ready",
            "enrolled": True,
            "bound": True,
            "name": "IPv4-VLESS",
            "products": [{"id": "govless", "mode": "pro", "version": "1.5.0", "domain": "v4.example.test"}],
            "exits": [{"id": "e-vless1", "kind": "vless", "port": 443, "family": 4}],
            "has_xui_access": with_xui,
            "xui_panel_port": 2096 if with_xui else None,
            "docker_user_lock": False,
            "updated": 1000,
        }
        store.add_node(rec)
        if with_xui:
            store.set_xui_access(nid, {
                "url": "https://v4.example.test:2096/panel-77aa/",
                "username": "xuiadmin",
                "password": "Very-Secret-Xui-Pass-9876",
                "panel_port": 2096,
                "web_base_path": "/panel-77aa/",
            })
        return rec

    def test_get_nodes_exposes_metadata_without_leaking_xui_password(self):
        self._seed_govless_node()
        r = self.call("GET", "/api/gw/nodes")
        self.assertEqual(r.status, 200, r)
        self.assertNotIn("Very-Secret-Xui-Pass-9876", r.text)
        row = r.json()["nodes"][0]
        self.assertIs(row["has_xui_access"], True)
        self.assertEqual(row["xui_panel_port"], 2096)
        self.assertIsNone(row["addr6"])
        self.assertIs(row["docker_user_lock"], False)

    def test_post_access_xui_auth_csrf_origin_no_store_and_reveal(self):
        self._seed_govless_node()

        # Unauthenticated non-tunnel request -> 401
        r_unauth = self.call("POST", "/api/gw/nodes/n-aabbcc11/access", {"kind": "xui"}, tunnel=False)
        self.assertEqual(r_unauth.status, 401, r_unauth)
        self.assertNotIn("Very-Secret-Xui-Pass-9876", r_unauth.text)

        # Missing CSRF header -> 403
        r_nocsrf = self.call("POST", "/api/gw/nodes/n-aabbcc11/access", {"kind": "xui"}, csrf=False)
        self.assertEqual(r_nocsrf.status, 403, r_nocsrf)
        self.assertNotIn("Very-Secret-Xui-Pass-9876", r_nocsrf.text)

        # Foreign Origin -> 403
        r_origin = self.call("POST", "/api/gw/nodes/n-aabbcc11/access", {"kind": "xui"},
                             headers={"Origin": "https://evil.example"})
        self.assertEqual(r_origin.status, 403, r_origin)
        self.assertNotIn("Very-Secret-Xui-Pass-9876", r_origin.text)

        # Invalid body -> 400
        self.assertEqual(self.call("POST", "/api/gw/nodes/n-aabbcc11/access", {"kind": "ssh"}).status, 400)
        self.assertEqual(self.call("POST", "/api/gw/nodes/n-aabbcc11/access", {"kind": "xui", "extra": 1}).status, 400)

        # Unknown node -> 404
        self.assertEqual(self.call("POST", "/api/gw/nodes/n-00000000/access", {"kind": "xui"}).status, 404)

        # Authenticated admin reveal -> 200 + Cache-Control: no-store + structured 3X-UI credentials
        for body in ({"kind": "xui"}, {}):
            r = self.call("POST", "/api/gw/nodes/n-aabbcc11/access", body)
            self.assertEqual(r.status, 200, r)
            cc = r.headers.get("cache-control", "")
            self.assertIn("no-store", cc)
            doc = r.json()
            self.assertTrue(doc["ok"])
            self.assertTrue(doc["has_xui"])
            self.assertTrue(doc["shown"])
            self.assertEqual(doc["xui"], {
                "url": "https://v4.example.test:2096/panel-77aa/",
                "username": "xuiadmin",
                "password": "Very-Secret-Xui-Pass-9876",
                "panel_port": 2096,
                "web_base_path": "/panel-77aa/",
            })

    def test_post_access_xui_on_node_without_xui_returns_empty(self):
        self._seed_govless_node(nid="n-aabbcc22", with_xui=False)
        r = self.call("POST", "/api/gw/nodes/n-aabbcc22/access", {"kind": "xui"})
        self.assertEqual(r.status, 200, r)
        doc = r.json()
        self.assertFalse(doc["has_xui"])
        self.assertIsNone(doc["xui"])
        self.assertFalse(doc["shown"])


class PanelNodesQ41DockerLockTest(PanelCase):
    """[q41]: PATCH /api/gw/nodes/<id> toggles opt-in docker_user_lock with auth/CSRF/Origin and error handling."""

    def _seed_awg_node(self, nid="n-ddeeff41"):
        rec = {
            "id": nid,
            "host": "198.51.100.41",
            "port": 22,
            "addr4": "198.51.100.41",
            "addr6": None,
            "state": "ready",
            "enrolled": True,
            "bound": True,
            "name": "AWG-Exit",
            "products": [{"id": "goamnezia", "mode": "lite", "version": "1.0.14"}],
            "exits": [{"id": "e-awg1", "kind": "awg", "port": 51820, "family": 4}],
            "docker_user_lock": False,
            "updated": 1000,
        }
        store.add_node(rec)
        return rec

    def test_patch_docker_user_lock_auth_validation_toggle_and_refusal(self):
        self._seed_awg_node()

        # Auth / CSRF / Origin guards
        self.assertEqual(self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": True}, tunnel=False).status, 401)
        self.assertEqual(self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": True}, csrf=False).status, 403)
        self.assertEqual(self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": True},
                                   headers={"Origin": "https://evil.example"}).status, 403)

        # Non-bool rejected with 400
        for bad in ("true", 1, None, []):
            r_bad = self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": bad})
            self.assertEqual(r_bad.status, 400, (bad, r_bad))

        # Toggle ON -> calls manage.set_docker_user_lock and reflects in GET /api/gw/nodes
        def fake_set(nid, enabled, gw_ips=None):
            store.update_node(nid, docker_user_lock=bool(enabled),
                              docker_user_ports=[51820] if enabled else [])
            return {"node": nid, "enabled": bool(enabled), "ports": [51820] if enabled else []}

        with mock.patch.object(manage, "set_docker_user_lock", side_effect=fake_set) as m_set:
            r_on = self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": True})
            self.assertEqual(r_on.status, 200, r_on)
            self.assertIn("no-store", r_on.headers.get("cache-control", ""))
            self.assertIs(r_on.json()["node"]["docker_user_lock"], True)
            self.assertEqual(r_on.json()["node"]["docker_user_ports"], [51820])
            m_set.assert_called_once_with("n-ddeeff41", True)

            row = self.call("GET", "/api/gw/nodes").json()["nodes"][0]
            self.assertIs(row["docker_user_lock"], True)

            # Toggle OFF
            r_off = self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": False})
            self.assertEqual(r_off.status, 200, r_off)
            self.assertIs(r_off.json()["node"]["docker_user_lock"], False)

        # Refusal from node returns 409 with error code
        with mock.patch.object(manage, "set_docker_user_lock",
                               side_effect=flow.NodeError("E_NO_UDP_PORTS")):
            r_ref = self.call("PATCH", "/api/gw/nodes/n-ddeeff41", {"docker_user_lock": True})
            self.assertEqual(r_ref.status, 409, r_ref)
            self.assertEqual(r_ref.json()["code"], "E_NO_UDP_PORTS")


class NodesJsQ18Q41Test(unittest.TestCase):
    """[q18]/[q41]: JS unit checks for nodes-i18n RU/EN parity, pages/nodes.js UI logic, and dev-mock-nodes.js."""

    def _run_node(self, script):
        p = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, 0, "node failed:\nSTDOUT:\n%s\nSTDERR:\n%s" % (p.stdout, p.stderr))
        return json.loads(p.stdout)

    def test_nodes_i18n_ru_en_parity_and_new_keys(self):
        script = r"""
const fs = require('fs');
const vm = require('vm');
function load(file, prop) {
  const ctx = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, 'utf8'), ctx);
  return ctx.window[prop].nodes;
}
const ru = load(%s, 'KASKAD_I18N_ADD');
const en = load(%s, 'KASKAD_I18N_ADD_EN');
const rk = Object.keys(ru).sort();
const ek = Object.keys(en).sort();
console.log(JSON.stringify({
  sameKeys: JSON.stringify(rk) === JSON.stringify(ek),
  onlyRu: rk.filter(k => !Object.prototype.hasOwnProperty.call(en, k)),
  onlyEn: ek.filter(k => !Object.prototype.hasOwnProperty.call(ru, k)),
  emptyRu: rk.filter(k => typeof ru[k] !== 'string' || !ru[k].trim()),
  emptyEn: ek.filter(k => typeof en[k] !== 'string' || !en[k].trim()),
  hasNew: ['nw.domainHintV4', 'nw.xuiTitle', 'nw.xuiReveal', 'nw.xuiHide', 'nw.xuiMaskedDesc',
           'nw.dockerLockTitle', 'nw.dockerLockOn', 'nw.dockerLockOff', 'nw.dockerLockWarn']
    .every(k => ru[k] && en[k])
}));
""" % (json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-ru.js")),
       json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-en.js")))
        res = self._run_node(script)
        self.assertTrue(res["sameKeys"], (res["onlyRu"], res["onlyEn"]))
        self.assertEqual(res["emptyRu"], [])
        self.assertEqual(res["emptyEn"], [])
        self.assertTrue(res["hasNew"])

    def test_pages_nodes_js_domain_hint_xui_masking_and_docker_lock(self):
        script = r"""
const fs = require('fs');
const src = fs.readFileSync(%s, 'utf8');
const hasDomainHintV4 = src.includes("nw.domainHintV4");
const hasXuiMask = src.includes("has_xui_access") && src.includes("W.xuiPwShow") &&
  src.includes("nw.xuiReveal") && src.includes("nw.xuiHide") && src.includes("••••••••••••");
const hasDockerLockUi = src.includes("toggleDockerLock") && src.includes("docker_user_lock") &&
  src.includes("nw.dockerLockTitle") && src.includes("nw.dockerLockWarn");
const wipesOnClose = /function closed[\s\S]*?W\.xui\s*=\s*null[\s\S]*?W\.xuiPwShow\s*=\s*false/.test(src);
const defaultOptInFalse = src.includes("docker_user_lock: false") &&
  src.includes("if (c.docker_user_lock === true) out.docker_user_lock = true;");
const noStreamWrapOnMaskedDots = src.includes('sec: showPw ? "stm.w.pass" : undefined');
console.log(JSON.stringify({ hasDomainHintV4, hasXuiMask, hasDockerLockUi, wipesOnClose, defaultOptInFalse, noStreamWrapOnMaskedDots }));
""" % json.dumps(os.path.join(STATIC, "pages", "nodes.js"))
        res = self._run_node(script)
        for k, v in res.items():
            self.assertTrue(v, (k, res))

    def test_dev_mock_nodes_v4dom_xui_and_docker_lock(self):
        script = r"""
const fs = require('fs');
const vm = require('vm');
const mockSrc = fs.readFileSync(%s, 'utf8');
const mockObj = {
  fetch: () => Promise.resolve(new Response(JSON.stringify({}), { status: 404, headers: { 'Content-Type': 'application/json' } })),
};
const ctx = {
  window: {
    location: { search: '?nodes=v4dom', origin: 'http://127.0.0.1:8080', href: 'http://127.0.0.1:8080/?nodes=v4dom' },
    KASKAD_MOCK: mockObj,
  },
  document: { documentElement: { lang: 'en' } },
  URL,
  URLSearchParams,
  Response,
  Date,
  Math,
  Promise,
  setTimeout,
  clearTimeout,
};
ctx.window.window = ctx.window;
ctx.location = ctx.window.location;
vm.runInNewContext(mockSrc, ctx);
(async () => {
  const f = mockObj.fetch;
  const rList = await f('/api/gw/nodes', { method: 'GET' });
  const list = await rList.json();
  const n = list.nodes[0];
  const rXui = await f('/api/gw/nodes/' + n.id + '/access', {
    method: 'POST',
    body: JSON.stringify({ kind: 'xui' }),
  });
  const xui = await rXui.json();
  const rLock = await f('/api/gw/nodes/' + n.id, {
    method: 'PATCH',
    body: JSON.stringify({ docker_user_lock: true }),
  });
  const lockDoc = await rLock.json();
  console.log(JSON.stringify({
    addr6: n.addr6,
    has_xui_access: n.has_xui_access,
    docker_user_lock_before: n.docker_user_lock,
    xui_has: xui.has_xui,
    xui_url_matches_path: !!(xui.xui && xui.xui.url && xui.xui.web_base_path && xui.xui.url.endsWith(xui.xui.web_base_path)),
    docker_user_lock_after: lockDoc.node.docker_user_lock,
  }));
})();
""" % json.dumps(os.path.join(STATIC, "dev-mock-nodes.js"))
        res = self._run_node(script)
        self.assertIsNone(res["addr6"])
        self.assertTrue(res["has_xui_access"])
        self.assertFalse(res["docker_user_lock_before"])
        self.assertTrue(res["xui_has"])
        self.assertTrue(res["xui_url_matches_path"])
        self.assertTrue(res["docker_user_lock_after"])

    def test_kt1_m3_open_node_shows_skeleton_without_wizard_1_of_5_flash(self):
        """KT1-M3: openNode(id, host) displays neutral loading skeleton & 'Нода выхода' title instead of '1 из 5' flash."""
        script = r"""
const fs = require('fs');
const vm = require('vm');
function loadI18n(file, prop) {
  const c = { window: {} };
  vm.runInNewContext(fs.readFileSync(file, 'utf8'), c);
  return c.window[prop].nodes;
}
const nwRu = loadI18n(%s, 'KASKAD_I18N_ADD');
const dict = Object.assign({ "nd.node": "Нода выхода", "c.close": "Закрыть", "c.cancel": "Отмена" }, nwRu);

class El {
  constructor(tag) {
    this.nodeType = 1;
    this.nodeName = String(tag || 'DIV').toUpperCase();
    this.tagName = this.nodeName;
    this._attrs = new Map();
    this.childNodes = [];
    this.textContent = '';
    this.hidden = false;
    this.isConnected = true;
  }
  get attributes() {
    return Array.from(this._attrs.entries()).map(([name, value]) => ({ name, localName: name, namespaceURI: null, value }));
  }
  setAttribute(k, v) { this._attrs.set(k, String(v)); }
  getAttribute(k) { return this._attrs.has(k) ? this._attrs.get(k) : null; }
  getAttributeNS(_ns, k) { return this.getAttribute(k); }
  append(...ks) { ks.forEach(k => { if (k) this.childNodes.push(k); }); }
  replaceChildren(...ks) { this.childNodes = []; this.append(...ks); }
  querySelector(sel) {
    if (sel === '.gx-sheet__sub') return this._subEl || null;
    return null;
  }
  querySelectorAll() { return []; }
  getElementsByTagName() { return []; }
  text() { return (this.textContent || '') + this.childNodes.map(c => (c && c.text ? c.text() : '')).join(' '); }
}
function mkEl(tag, a, ...kids) {
  const e = new El(tag);
  Object.entries(a || {}).forEach(([k, v]) => {
    if (v === null || v === undefined || v === false) return;
    if (k === 'text') e.textContent = String(v);
    else if (k === 'hidden') e.hidden = !!v;
    else e.setAttribute(k, v === true ? '' : String(v));
  });
  kids.flat().forEach(c => { if (c) e.childNodes.push(c); });
  return e;
}
let resolveList;
const listPromise = new Promise(r => { resolveList = r; });
let openedTitle = '';
let subEl = null;
const host = {
  el: mkEl,
  t: (k, v) => {
    let s = dict[k] || k;
    if (v) Object.entries(v).forEach(([vk, vv]) => { s = s.replace('{' + vk + '}', String(vv)); });
    return s;
  },
  tn: (k, n) => (dict[k] || k).split('|')[0].replace('{n}', String(n)),
  icon: (name) => mkEl('i', { 'data-icon': name }),
  isPhone: () => false,
  fmtDur: (s) => s + 's',
  exits: () => [{ id: 'e-1', name: 'AWG · nl.example.com', usable: true, pstate: 'ok' }],
  loadExits: () => Promise.resolve(),
  groups: () => [],
  onClosed: () => {},
  U: {
    skel: (n) => mkEl('div', { class: 'gx-skel', 'data-rows': String(n), text: 'SKEL:' + n }),
    btn: (label) => mkEl('button', { text: label }),
    p: (txt) => mkEl('p', { text: txt }),
    al: (_t, a, b) => mkEl('div', { text: [a, b].filter(Boolean).join(' ') }),
    chip: (txt) => mkEl('span', { text: txt }),
    list: (rows) => mkEl('ul', {}, ...rows.map(r => mkEl('li', { text: r.title }))),
    kv: (rows) => mkEl('div', {}, ...rows.map(r => mkEl('div', { text: r.k + ':' + r.v }))),
    code: (txt) => mkEl('code', { text: txt }),
  },
  api: {
    list: () => listPromise,
    label: () => Promise.resolve({}),
    access: () => Promise.resolve({ shown: false }),
    cancel: () => Promise.resolve({}),
  },
  openDialog: (opts) => {
    openedTitle = opts.title;
    const box = new El('div');
    subEl = mkEl('div', { class: 'gx-sheet__sub', text: opts.sub || '' });
    box._subEl = subEl;
    const body = new El('div');
    const foot = new El('div');
    return { box, body, foot, setFoot: (fs) => foot.replaceChildren(...fs), close: () => { box.isConnected = false; if (opts.onClose) opts.onClose(); } };
  },
};

const ctx = {
  window: { addEventListener: () => {}, removeEventListener: () => {} },
  document: {
    createTextNode: (s) => { const n = new El('#text'); n.nodeType = 3; n.nodeValue = String(s); n.textContent = String(s); return n; },
    createElementNS: (_ns, tag) => new El(tag),
  },
  Date, Math, Number, String, Array, Object, Promise, Map, setTimeout, clearTimeout,
};
ctx.window.window = ctx.window;
ctx.window.document = ctx.document;
vm.runInNewContext(fs.readFileSync(%s, 'utf8'), ctx);

(async () => {
  ctx.window.KaskadNodeAdd.open(host, { node: 'n-d5ff82ab', host: 'nl.example.com' });
  // Inspect synchronous initial state BEFORE /api/gw/nodes resolves
  // Find body text via the dialog captured through cur
  const initialTitle = openedTitle;
  const initialSub = subEl.textContent;
  // Trigger list resolution with an enrolled ready node
  // Capture pre-resolve body by intercepting replaceChildren or inspecting subEl's owner
  resolveList({
    kaskad_v6: true,
    nodes: [{
      id: 'n-d5ff82ab', host: 'nl.example.com', step: 'done', state: 'ready',
      managed: true, has_xui_access: true, xui_panel_port: 2096, docker_user_lock: true,
      products: [{ id: 'goamnezia' }], exits: [{ id: 'e-1', family: 4, where: 'AWG' }],
    }],
  });
  await new Promise(r => setImmediate(r));
  await new Promise(r => setImmediate(r));
  ctx.window.KaskadNodeAdd.close();
  console.log(JSON.stringify({ initialTitle, initialSub }));
})();
""" % (json.dumps(os.path.join(STATIC, "pages", "nodes-i18n-ru.js")),
       json.dumps(os.path.join(STATIC, "pages", "nodes.js")))
        # Also capture pre-resolve and post-resolve body texts cleanly
        script = script.replace(
            "return { box, body, foot,",
            "host._lastDlg = { box, body, foot }; return { box, body, foot,"
        ).replace(
            "const initialSub = subEl.textContent;",
            "const initialSub = subEl.textContent;\n  const initialBody = host._lastDlg.body.text();\n  const initialFoot = host._lastDlg.foot.text();"
        ).replace(
            "ctx.window.KaskadNodeAdd.close();\n  console.log(JSON.stringify({ initialTitle, initialSub }));",
            "const readyBody = host._lastDlg.body.text();\n  const readyFoot = host._lastDlg.foot.text();\n  ctx.window.KaskadNodeAdd.close();\n  console.log(JSON.stringify({ initialTitle, initialSub, initialBody, initialFoot, readyBody, readyFoot }));"
        )
        res = self._run_node(script)
        self.assertEqual(res["initialTitle"], "Нода выхода")
        self.assertEqual(res["initialSub"], "nl.example.com")
        self.assertIn("SKEL:2", res["initialBody"])
        self.assertNotIn("1 из 5", res["initialBody"])
        self.assertNotIn("Знакомлюсь", res["initialBody"])
        self.assertNotIn("Что ставим", res["initialBody"])
        self.assertIn("DOCKER-USER", res["readyBody"])
        self.assertIn("3X-UI", res["readyBody"])
        self.assertNotIn("Что ставим", res["readyBody"])
        self.assertIn("Готово", res["readyFoot"])


if __name__ == "__main__":
    unittest.main()
