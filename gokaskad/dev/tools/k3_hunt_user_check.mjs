// k3_hunt_user_check.mjs — HUNT-user 15.11 (k3/handoff/HUNT-user-2026-11-15.md): what a person saw on the stand, on the
// panel mock (dev-mock.js) in a real Chrome, 1440 px, RU.
//   hist  — U-17: the sidebar pushes a history entry per section; «Назад» returns to the section before, not past the panel
//   spin  — U-10: «Применить» of the device card does not spin while its confirm is open
//   xoff  — U-16: a turned-off exit's row in «Все выходы» shows no handshake; its switch is told apart by the address
//   off   — U-16 / U-8: every foreign exit turned off (a state event, as after the toggle) — the devices of «Основная» get
//           «нет выхода» at once, the card says the Russian sites still work
//   empty — U-7: a group without exits with a device — its card on «Выходы › Группы» is red, the device says «нет выходов»;
//           its only device paused — no red mark (REV-26-user П-2)
//   ov    — REV-26-user З-1: the «Обзор» row of the devices with no exit — the words of the people page
//   since — REV-26-user З-2 / П-1: «недоступны с …» — the latest of the group's exits and the collector's step time
//   add   — U-3: «Добавить пользователя», «Добавить устройство» and «Выдать настройки» warn before the key is issued
//   live  — U-10 / U-16: a change of live.no_exit (the collector's tick, no state event) re-reads the people; a patch
//           without it does not
//   copy  — U-2: the first press of «Скопировать» of a new subscription link puts the link into the clipboard
// Output — one JSON line on stdout (the test decides); code 0.
// node tools/k3_hunt_user_check.mjs <panel static base URL> <chrome>
// Headless Chrome only with --use-mock-keychain --password-store=basic (no keychain prompts, no secd load).
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE, CHROME] = process.argv.slice(2);
const prof = mkdtempSync(join(tmpdir(), "k3hunt-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* gone */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_hunt_user_check: timed out"); process.exit(3); }, 240000).unref();
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]);
      const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl;
    } catch (e) { /* still starting */ }
    await sleep(150);
  }
  throw new Error("chrome did not start");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0; const wait = new Map(); const errors = [];
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errors.push(String(((m.params || {}).exceptionDetails || {}).exception && m.params.exceptionDetails.exception.description || "").slice(0, 300));
});
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(120); } throw new Error("did not wait for: " + expr); }
const shown = (page) => `!!document.querySelector('section[data-page="${page}"]:not([hidden])') && document.querySelector('section[data-page="${page}"]').children.length > 0`;
async function open(hash) {
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(60);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1&lang=ru${hash}` });
  await until(`!!window.KASKAD_MOCK && ${shown(hash.replace(/^#/, "").split("?")[0])}`, 20000);
  await sleep(400);
}
// a real press (user activation for the clipboard): the middle of the element
async function press(sel) {
  const r = await js(`(() => { const b = ${sel}; if (!b) return null; b.scrollIntoView({ block: "center" }); const q = b.getBoundingClientRect(); return [q.left + q.width / 2, q.top + q.height / 2]; })()`);
  if (!r) throw new Error("no element: " + sel);
  for (const type of ["mousePressed", "mouseReleased"]) await cdp("Input.dispatchMouseEvent", { type, x: r[0], y: r[1], button: "left", clickCount: 1 });
}
const visText = (sel) => `(() => { const n = document.querySelector(${JSON.stringify(sel)}); return n && !n.hidden && n.offsetParent !== null ? n.textContent : null; })()`;
const closeAll = async () => { for (let i = 0; i < 4; i++) { await js(`(document.activeElement && document.activeElement.blur && document.activeElement.blur(), document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })), true)`); await sleep(150); } };
// every foreign exit of the mock off / an empty group with a device — as the server would answer after it (state event)
const STATE = `(KASKAD_MOCK.emit("state", { gen: ++KASKAD_MOCK.db().gen, parts: ["state", "exits"] }), true)`;

await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Emulation.setFocusEmulationEnabled", { enabled: true });
const out = { errors };

// ── U-17: «Назад» ──
try {
  await open("#overview");
  const h0 = await js("history.length");
  for (const p of ["exits", "scheme", "rules"]) { await js(`(document.querySelector('#side [data-goto="${p}"]').click(), true)`); await until(shown(p)); await sleep(250); }
  const h1 = await js("history.length");
  await js(`(document.querySelector('#side [data-goto="rules"]').click(), true)`); await sleep(300);
  const same = await js("history.length");
  await js("(history.back(), true)"); await until(`location.hash === "#scheme" && ${shown("scheme")}`, 8000);
  const back1 = await js("location.hash");
  await js("(history.back(), true)"); await until(`location.hash.indexOf("#exits") === 0 && ${shown("exits")}`, 8000);
  const back2 = await js("location.hash");
  await js("(history.back(), true)"); await until(`location.hash.indexOf("#overview") === 0 && ${shown("overview")}`, 8000);
  out.hist = { pushed: h1 - h0, same: same - h1, back1, back2, back3: await js("location.hash") };
} catch (e) { out.hist = { err: String(e.message || e) }; }

// ── U-16 / U-8: every foreign exit off ──
const OFF = `(KASKAD_MOCK.db().exits.forEach((e) => { if (e.role !== "ru") e.enabled = false; }), KASKAD_MOCK.db().gw.route = { via: "pool", fail: "block" }, true)`;
try {
  await open("#people");
  const n0 = await js(`document.querySelectorAll('section[data-page="people"] .gx-chip--danger').length`);
  await js(OFF); await js(STATE);
  await until(`document.querySelectorAll('section[data-page="people"] .gx-chip--danger').length > ${n0}`, 6000);
  const n1 = await js(`document.querySelectorAll('section[data-page="people"] .gx-chip--danger').length`);
  await open("#people?focus=d-7ae67ae0&open=settings");
  await js(OFF); await js(STATE);
  await until(`[...document.querySelectorAll('.gx-sheet .gx-al--danger')].some((a) => /российские/.test(a.textContent))`, 8000);
  out.off = { before: n0, after: n1, card: await js(`[...document.querySelectorAll('.gx-sheet .gx-al--danger')].map((a) => a.textContent).join(" | ")`) };
} catch (e) { out.off = { err: String(e.message || e) }; }

// ── U-16: the row of a turned-off exit in «Все выходы» — no handshake; the switches tell the exits apart ──
const XE = "e-41a19b9cbe", XROW = `document.querySelector('.kk-exit[data-eid="${XE}"]')`;
try {
  await open("#exits");
  await until(`!!${XROW}`, 10000);
  await js(`(KASKAD_MOCK.db().exits.forEach((e) => { if (e.id === "${XE}") e.enabled = false; }), true)`); await js(STATE);
  await until(`!!document.querySelector('.gx-xt__r.is-off[data-eid="${XE}"]')`, 8000);
  await press(`${XROW}.querySelector(".gx-xt__x")`);
  await until(`/Рукопожатие/.test(${XROW}.textContent)`, 6000);
  const sw = await js(`[...document.querySelectorAll('section[data-page="exits"] .gx-xt__sw')].map((b) => b.getAttribute("aria-label"))`);
  out.xoff = { text: await js(`${XROW}.textContent`), sw, swUnique: new Set(sw).size === sw.length };
} catch (e) { out.xoff = { err: String(e.message || e) }; }

// ── U-7: a group without exits, one device on it ──
const EMPTY = `(() => { const db = KASKAD_MOCK.db(), pol = db.policy, g = JSON.parse(JSON.stringify(pol.groups[0]));
  g.id = "g-e0e0e0"; g.name = "Пустая"; g.label = "Пустая"; g.fail = "block"; g.tiers = [Object.assign({}, g.tiers[0], { id: "t1", exits: [] })];
  if (!pol.groups.some((x) => x.id === g.id)) pol.groups.push(g);
  db.devices.find((d) => d.id === "d-f5a6b7c8").route = { via: "group:g-e0e0e0", fail: "block" }; return true; })()`;
try {
  await open("#people?focus=d-f5a6b7c8&open=settings");
  await js(EMPTY); await js(STATE);
  await until(`[...document.querySelectorAll('.gx-sheet .gx-al--danger')].some((a) => /нет выходов/.test(a.textContent))`, 8000);
  const card = await js(`[...document.querySelectorAll('.gx-sheet .gx-al--danger')].map((a) => a.textContent).join(" | ")`);
  await open("#exits?tab=groups");
  await js(EMPTY); await js(STATE);
  await until(`/нет выходов — 1 устройство/.test(document.querySelector('section[data-page="exits"]').textContent)`, 8000);
  const chip = `(() => { const c = [...document.querySelectorAll('section[data-page="exits"] .gx-chip--danger')].find((x) => /нет выходов/.test(x.textContent)); return c ? c.textContent : null; })()`;
  const group = await js(chip);
  // REV-26-user П-2: its only device paused — a choice, not a red «нет выходов — 1 устройство»
  await js(`(KASKAD_MOCK.db().devices.find((d) => d.id === "d-f5a6b7c8").enabled = false, true)`); await js(STATE);
  await until(`${chip} === null`, 8000).catch(() => null);
  out.empty = { card, group, paused: await js(chip) };
} catch (e) { out.empty = { err: String(e.message || e) }; }

// ── REV-26-user З-1: the «Обзор» row of the devices with no exit says what the people page says ──
const OVR = `(() => { const n = document.querySelector('[data-ovs="noexit"]'); return n ? n.textContent : null; })()`;
try {
  await open("#overview");
  await until(`!!document.querySelector('[data-ovs="noexit"]')`, 10000);
  const one = await js(OVR);                                    // «socks-g3»: no exit, no Russian sites
  await js(OFF); await js(STATE);
  await until(`/российские/.test(${OVR} || "")`, 8000).catch(() => null);
  const mix = await js(OVR);
  await js(`(KASKAD_MOCK.db().devices.find((d) => d.id === "d-3c3c0003").enabled = false, true)`); await js(STATE);
  await until(`/только российские/.test(${OVR} || "")`, 8000).catch(() => null);
  out.ov = { one, mix, ru: await js(OVR) };
} catch (e) { out.ov = { err: String(e.message || e) }; }

// ── REV-26-user З-2 / П-1: one outage start (groupDownSince) — the latest of the exits of «Основная» and the
// collector's (socks-g3: last_block of «Основная» since now − 780 s); the device card and the panel's own fmtTs ──
const SINCE = (a, b) => `(() => { const db = KASKAD_MOCK.db(), now = Math.floor(Date.now() / 1000), main = db.policy.groups.find((g) => g.id === "main");
  const ids = [].concat(...main.tiers.map((t) => t.exits)); let k = 0;
  db.exits.forEach((e) => { if (ids.indexOf(e.id) >= 0) e.since = now - (k++ === 0 ? ${a} : ${b}); }); return now; })()`;
const CARD = `[...document.querySelectorAll('.gx-sheet .gx-al--danger')].map((a) => a.textContent).join(" | ")`;
try {
  const since = {};
  for (const [k, a, b, want] of [["exits", 7200, 300, 300], ["collector", 7200, 3600, 780]]) {
    // The mock regenerates last_block from Date.now() on each read. Start the
    // test page early in a minute so the state refresh and the fixture agree.
    const clock = await cdp("Page.addScriptToEvaluateOnNewDocument", {
      source: "(() => { const real = Date.now, offset = 10000 - real() % 60000; Date.now = () => real() + offset; })()"
    });
    try { await open("#people?focus=d-3c3c0003&open=settings"); }
    finally { await cdp("Page.removeScriptToEvaluateOnNewDocument", { identifier: clock.identifier }); }
    const now = await js(SINCE(a, b)); await js(STATE);
    const t = await js(`KaskadPanel.fmtTs(${now - want})`);
    await until(`(${CARD}).indexOf(${JSON.stringify("с " + t)}) >= 0`, 8000).catch(() => null);
    since[k] = { want: t, card: await js(CARD) };
  }
  out.since = since;
} catch (e) { out.since = { err: String(e.message || e) }; }

// ── U-3: the three windows warn before the key ──
try {
  const add = {};
  await open("#people");
  await js(OFF); await js(STATE); await sleep(1200);
  await js(`(location.hash = "#people?open=add", true)`);
  await until(`!!document.querySelector('.gx-dlg .kk-route, [role="dialog"] .kk-route')`, 8000);
  add.user = await js(visText(".kk-route__down"));
  add.userBtn = await js(`!![...document.querySelectorAll('.kk-route__down button')].find((b) => /Выходы/.test(b.textContent))`);
  await js(`(() => { const s = document.querySelector('.kk-route select'); s.value = "block"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await sleep(200);
  add.userBlock = await js(visText(".kk-route__down"));
  await closeAll();
  await open("#people");
  await js(OFF); await js(STATE); await sleep(1200);
  await js(`(location.hash = "#people?open=device", true)`);
  await until(`!!document.querySelector('.kk-route')`, 8000);
  add.devFirst = await js(visText(".kk-route__down"));          // the first owner of the list — «Гости», route «Блокировка»
  await js(`(() => { const s = [...document.querySelectorAll('select')].find((x) => [...x.options].some((o) => o.value === "u-1a2b3c4d")); s.value = "u-1a2b3c4d"; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await sleep(200);
  add.device = await js(visText(".kk-route__down"));
  await closeAll();
  await open("#people?focus=d-7ae67ae0&open=settings");
  await js(OFF); await js(STATE);
  await until(`[...document.querySelectorAll('.gx-sheet .gx-al--danger')].length > 0`, 8000);
  await js(`([...document.querySelectorAll('.gx-sheet button')].find((b) => b.textContent.trim() === "Выдать настройки").click(), true)`);
  await until(`!!document.querySelector('.kk-iss')`, 8000);
  await sleep(300);
  add.issue = await js(visText(".kk-iss__down"));
  out.add = add;
} catch (e) { out.add = { err: String(e.message || e) }; }

// ── U-10 / U-16: live.no_exit re-reads the people ──
try {
  await open("#people");
  await sleep(2500);
  await js(`(() => { window.__pp = 0; const f = KASKAD_MOCK.fetch; KASKAD_MOCK.fetch = (u, i) => { if (/\\/api\\/gw\\/people(\\?|$)/.test(String(u)) && !(i && i.method && i.method !== "GET")) window.__pp += 1; return f(u, i); }; return true; })()`);
  await js(`(KASKAD_MOCK.emit("live", { seq: 99 }), true)`); await sleep(1500);
  const quiet = await js("window.__pp");
  await js(`(KASKAD_MOCK.emit("live", { no_exit: { "d-7ae67ae0": { step: "last_block", group: "main", since: Math.floor(Date.now() / 1000) } } }), true)`);
  await until("window.__pp > " + quiet, 4000).catch(() => null);
  const after = await js("window.__pp");
  await js(`(KASKAD_MOCK.emit("live", { no_exit: { "d-7ae67ae0": null } }), true)`);
  await until("window.__pp > " + after, 4000).catch(() => null);
  out.live = { quiet, set: after - quiet, cleared: (await js("window.__pp")) - after };
} catch (e) { out.live = { err: String(e.message || e) }; }

// Match an authenticated public mock panel, with a subscription still to create.
async function preparePublicUser() {
  await open("#people?focus=d-7ae67ae0&open=settings");
  const ok = await js(`(async () => {
    const m = KASKAD_MOCK, d = m.db(), headers = { "X-Kaskad-Admin": "1", "Content-Type": "application/json" };
    delete d.subs["u-1a2b3c4d"];
    const a = await m.fetch("/api/panel/public", { method: "PUT", headers, body: JSON.stringify({ on: true }) });
    const b = await m.fetch("/api/login", { method: "POST", headers, body: JSON.stringify({ password: d.panel.pw }) });
    return a.ok && b.ok;
  })()`);
  if (!ok) throw new Error("public panel mock login failed");
}

// ── U-2: one press copies a new subscription link ──
try {
  const origin = new URL(BASE).origin;
  await cdp("Browser.grantPermissions", { origin, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] });
  await preparePublicUser();
  await until(`!![...document.querySelectorAll('.gx-sheet button')].find((b) => b.textContent.trim() === "Выдать настройки")`, 8000);
  await js(`([...document.querySelectorAll('.gx-sheet button')].find((b) => b.textContent.trim() === "Выдать настройки").click(), true)`);
  await until(`!!document.querySelector('[data-qr-pick="sub"]')`, 8000);
  await js(`(document.querySelector('[data-qr-pick="sub"]').click(), true)`);
  await until(`!!document.querySelector('.kk-iss__kb')`, 8000);
  // the tab draws its columns as its answers come (apps, the plan): press once the button stays where it is
  const CP = `[...document.querySelectorAll('.kk-iss__kb button')].find((b) => b.textContent.trim() === "Скопировать")`;
  let at = "";
  for (let i = 0; i < 40; i++) { await sleep(150); const q = await js(`(() => { const b = ${CP}; if (!b) return ""; const r = b.getBoundingClientRect(); return [r.left, r.top, document.querySelectorAll('.kk-iss .gx-skel, .kk-iss [aria-busy="true"]').length].join(","); })()`); if (q && q === at) break; at = q; }
  await js(`(navigator.clipboard.writeText("-"), true)`).catch(() => null);
  await press(CP);
  await until(`!!document.querySelector('.kk-subu')`, 8000);
  await sleep(500);
  const url = await js(`document.querySelector('.kk-subu').textContent`);
  const clip = await js(`navigator.clipboard.readText().catch((e) => "ERR " + e.message)`);
  out.copy = { same: !!url && clip === url, url: !!url, clip: clip === url ? "url" : String(clip).slice(0, 60) };
} catch (e) { out.copy = { err: String(e.message || e), key: await js(`[document.querySelector('.kk-iss__key') && document.querySelector('.kk-iss__key').textContent.slice(0, 200), [...document.querySelectorAll('[class*=toast]')].map((x) => x.textContent.slice(0, 100)).join(" | "), location.hash, [...document.querySelectorAll('[role=dialog]')].map((d) => d.className).join(";")]`).catch((x) => String(x)) }; }

// ── REV-26-user П-3: creating the subscription fails (network error on POST) — the clipboard's text promise still
// settles ──
try {
  await preparePublicUser();
  await js(`(() => { const f = KASKAD_MOCK.fetch; KASKAD_MOCK.fetch = async (u, i) => {
    if (i && i.method === "POST" && /\\/api\\/gw\\/users\\/u-1a2b3c4d\\/sub(\\/|\\?|$)/.test(String(u))) throw new TypeError("Failed to fetch"); return f(u, i); };
    window.__cw = "none"; const w = navigator.clipboard.write.bind(navigator.clipboard);
    navigator.clipboard.write = (items) => { window.__cw = "pending"; items[0].getType("text/plain").then(() => { window.__cw = "text"; }, () => { window.__cw = "settled"; }); return w(items); }; return true; })()`);
  await until(`!![...document.querySelectorAll('.gx-sheet button')].find((b) => b.textContent.trim() === "Выдать настройки")`, 8000);
  await js(`([...document.querySelectorAll('.gx-sheet button')].find((b) => b.textContent.trim() === "Выдать настройки").click(), true)`);
  await until(`!!document.querySelector('[data-qr-pick="sub"]')`, 8000);
  await js(`(document.querySelector('[data-qr-pick="sub"]').click(), true)`);
  await until(`!!document.querySelector('.kk-iss__kb')`, 8000);
  const CP = `[...document.querySelectorAll('.kk-iss__kb button')].find((b) => b.textContent.trim() === "Скопировать")`;
  let at = "";
  for (let i = 0; i < 40; i++) { await sleep(150); const q = await js(`(() => { const b = ${CP}; if (!b) return ""; const r = b.getBoundingClientRect(); return [r.left, r.top, document.querySelectorAll('.kk-iss .gx-skel, .kk-iss [aria-busy="true"]').length].join(","); })()`); if (q && q === at) break; at = q; }
  await press(CP);
  await until(`window.__cw === "settled" || window.__cw === "text"`, 8000).catch(() => null);
  out.copyFail = { cw: await js("window.__cw") };
} catch (e) { out.copyFail = { err: String(e.message || e) }; }

// ── U-10: «Применить» of the route of the device card opens its confirm — the button does not spin over it ──
try {
  await open("#people?focus=d-7ae67ae0&open=settings");
  await until(`!!document.querySelector('.gx-sheet .kk-route select')`, 8000);
  await js(`(() => { const s = document.querySelector('.gx-sheet .kk-route select'); const o = [...s.options].find((o) => o.value !== s.value && o.value !== "inherit"); s.value = o.value; s.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
  await sleep(300);
  const btn = `[...document.querySelectorAll('.gx-sheet button')].find((b) => b.textContent.trim() === "Применить")`;
  await press(btn);
  const seen = [];
  for (let i = 0; i < 5; i++) { await sleep(150); seen.push(await js(`[${btn}.getAttribute("aria-busy"), document.querySelectorAll('[role=alertdialog]').length]`)); }
  out.spin = { busy: seen.filter((x) => x[0] === "true").length, confirm: seen.every((x) => x[1] > 0) };
} catch (e) { out.spin = { err: String(e.message || e) }; }

console.log(JSON.stringify(out));
ws.close();
process.exit(0);
