// STILL (3.3.7.22) — a frame of the same state keeps the nodes on screen. Headless Chrome by CDP on the mocks:
//   stages   — every stage of the wizard: poll cycles (reload of its data + render) with nothing new → no element of the
//              page replaced, no layout shift (CLS), scroll and focus (the same node) kept;
//   wizard   — the window «Добавить ноду выхода» over the wizard: the address; the fingerprint and the root password
//              while the session poll answers (mock: every 0.7 s, server: every ≤ 4 s) — what is typed stays, focus and
//              caret in the same field, nothing in the window replaced, the window does not move (±1 px); «Показать»
//              too; step 2 «Настроить» — a port typed across the polls stays, a DNS list typed with a trailing space
//              (the state keeps it trimmed) stays as typed;
//   forward  — «Пробросы»: the state keeps digits only — a letter typed into the kept port field goes away in place;
//   panel    — the same window in the panel («Выходы» → «Добавить ноду выхода»): the root password; nothing else of the
//              page replaced (but the table of exits — its own poll, not this step); «Показать», then the session ends
//              without «Дальше» (another tab cancels it) — the next session asks the password hidden;
//   stream   — the panel with «Режим стрима» on (the address of the node masked on screen): the same as panel.
// node still_check.mjs <base> [--demo]  — the public demo must work without development flags.
import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE, MODE] = process.argv.slice(2);
const demo = MODE === "--demo";
const CHROME = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"].find((p) => p && existsSync(p));
if (!CHROME) { console.log(JSON.stringify({ skip: "пропущено: нет Chrome" })); process.exit(0); }
const prof = mkdtempSync(join(tmpdir(), "k3still-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic", "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* уже */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* пусть */ } };
process.on("exit", stop);
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try { const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]); const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch (e) { /* ещё нет */ }
    await sleep(150);
  }
  throw new Error("chrome не поднялся");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0; const wait = new Map(); const errors = [];
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); return; }
  if (m.method === "Runtime.exceptionThrown") { const d = m.params.exceptionDetails || {}; errors.push(((d.exception && d.exception.description) || d.text || "exception").split("\n").slice(0, 3).join(" | ")); }
  else if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push("console.error: " + (m.params.args || []).map((a) => a.value !== undefined ? String(a.value) : (a.description || a.type)).join(" ").slice(0, 300));
});
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* грузится */ } await sleep(100); } throw new Error("не дождался: " + expr); }

// before any script of the page: layout shifts (not after input) and elements taken off the page (moved — not counted)
await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Browser.grantPermissions", { permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] }).catch(() => {});   // «Скопировать»
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
  const st = window.__still = { cls: 0, rem: 0, dlg: 0, xt: 0, hdr: 0, where: {} };
  const name = (n) => { if (!n || n.nodeType !== 1) return "?"; const k = n.getAttribute("data-k"); return n.tagName.toLowerCase() + (k ? "[" + k + "]" : "") + (n.className && typeof n.className === "string" ? "." + n.className.split(" ")[0] : ""); };
  st.src = [];
  try { new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) { st.cls += e.value; st.src.push(Math.round(e.value * 10000) / 10000 + " " + (e.sources || []).slice(0, 3).map((x) => name(x.node) + ":" + Math.round(x.previousRect.top) + "→" + Math.round(x.currentRect.top)).join(", ")); } }).observe({ type: "layout-shift", buffered: true }); } catch (e) { /* нет */ }
  const mo = new MutationObserver((rs) => { for (const r of rs) for (const n of r.removedNodes) { if (n.nodeType !== 1 || n.isConnected) continue;
    const c = 1 + n.getElementsByTagName("*").length; st.rem += c; if (r.target.closest && r.target.closest(".gx-dlg-bd")) st.dlg += c;
    // not of this check: the exits page (its own poll: the table and its filters) and a toast going (the copy above)
    if ((n.matches && n.matches(".gx-xt, .gx-toast")) || (r.target.closest && r.target.closest(".gx-xt, .kk-ex__segs"))) st.xt += c;
    if (r.target.closest && r.target.closest("#ndHdr")) st.hdr += c; const w = name(r.target) + " > " + name(n); st.where[w] = (st.where[w] || 0) + c; } });
  const go = () => mo.observe(document.documentElement, { childList: true, subtree: true });
  if (document.documentElement) go(); else document.addEventListener("DOMContentLoaded", go);
  window.__stillReset = () => { st.cls = 0; st.rem = 0; st.dlg = 0; st.xt = 0; st.hdr = 0; st.where = {}; st.src = []; return true; };
})()` });
const counts = () => js(`(() => { const s = window.__still; return { rem: s.rem, dlg: s.dlg, xt: s.xt, hdr: s.hdr, cls: Math.round(s.cls * 10000) / 10000, shift: s.src.slice(0, 3), where: Object.entries(s.where).sort((a, b) => b[1] - a[1]).slice(0, 3).map((x) => x[1] + " " + x[0]) }; })()`);

// ── 1. stages of the wizard ──
await cdp("Page.navigate", { url: demo ? `${BASE}/setup/?lang=ru` : `${BASE}/setup/index.html?mock=1&bar=0&lang=ru` });
await until(`!!(window.KaskadSetup && window.KaskadSetup.S.rail && window.KASKAD_SETUP_MOCK)`, 30000);
const demoVersion = demo ? await js("window.KaskadSetup.S.product.version") : null;
const GO = `async (kind, mode) => {
  const M = window.KASKAD_SETUP_MOCK, st = M.state, A = window.KaskadSetup;
  st.mode = mode;
  const kinds = M.stages[st.mode];
  st.auth = st.auth || "password"; st.reason = null; st.pw = true; st.stages = {};
  const i = kinds.indexOf(kind);
  kinds.forEach((k, n) => { if (n < i) st.stages[k] = "done"; });
  if (kind !== "welcome" && i >= kinds.indexOf("exits") && kinds.indexOf("exits") >= 0) ["awg2", "awg3", "wg", "l2tp"].forEach((k) => { if (M.installed.indexOf(k) < 0) M.installed.push(k); });
  st.current = kind; A.S.sys = null; A.S.noConn = false; A.setOffline(false);
  await A.loadState();
  if (kind === "exits") { A.ui("exits").choice = "exits"; await A.reload("exits"); await A.reload("nodes"); }
  return kinds;
}`;
const stages = {};
for (const mode of ["node", "classic"]) {
  const kinds = await js(`KASKAD_SETUP_MOCK.stages[${JSON.stringify(mode)}]`);
  for (const k of ["welcome", ...kinds]) {
    if (stages[k]) continue;
    await js(`(${GO})(${JSON.stringify(k)}, ${JSON.stringify(mode)}).then(() => true)`);
    await sleep(1500);
    await js(`(() => { const sc = document.getElementById("qs-scroll"); sc.scrollTop = Math.max(0, (sc.scrollHeight - sc.clientHeight) / 2) | 0;
      const f = document.querySelector(".qs-main input:not([type=hidden]), .qs-main textarea, .qs-main button"); window.__f = f; if (f) f.focus({ preventScroll: true });
      window.__sc = sc.scrollTop; return __stillReset(); })()`);
    // three poll cycles with nothing new: the data of the stage again (exits and nodes as the poll of «Выходы»), a frame
    for (let i = 0; i < 3; i++) {
      await js(`(async () => { const A = window.KaskadSetup; if (A.S.timers.exits || ${JSON.stringify(k)} === "exits") { await A.reload("exits"); await A.reload("nodes"); } A.render(); return true; })()`);
      await sleep(400);
    }
    await sleep(1200);
    const c = await counts();
    const s = await js(`(() => { const sc = document.getElementById("qs-scroll"); return { scroll: Math.abs(sc.scrollTop - window.__sc) <= 1, focus: !window.__f || (document.activeElement === window.__f && window.__f.isConnected) }; })()`);
    stages[k] = Object.assign(c, s);
  }
}

// ── 1b. «Пробросы»: the state keeps digits only — a letter typed into the kept port field goes away in place ──
await js(`(${GO})("forward", "classic").then(() => true)`);
await until(`!!document.querySelector("[data-k=fw-port]")`, 10000);
await sleep(300);
await js(`(() => { const i = document.querySelector("[data-k=fw-port]"); i.focus(); i.select(); return true; })()`);
for (const ch of "8443") { await cdp("Input.insertText", { text: ch }); await sleep(80); }
await sleep(300);
await js(`(() => { window.__fi = document.querySelector("[data-k=fw-port]"); return true; })()`);
await cdp("Input.insertText", { text: "a" });
await sleep(400);
await js(`(async () => { await window.KaskadSetup.render(); return true; })()`);   // and a poll frame after it
await sleep(300);
const forward = await js(`(() => { const i = document.querySelector("[data-k=fw-port]"); return { screen: i.value, state: String(window.KaskadSetup.ui("forward").port),
  same: i === window.__fi, focus: document.activeElement === i, caret: i.selectionStart }; })()`);

// typing one key at a time into a field of the window while the poll runs: the same node, its value, focus, the window
async function type(sel, text, gap) {
  const v0 = await js(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); i.focus(); i.setSelectionRange(i.value.length, i.value.length); window.__ti = i; window.__d0 = document.querySelector(".gx-dlg").getBoundingClientRect(); __stillReset(); return i.value; })()`);
  let lost = 0, blur = 0, swapped = 0, moved = 0;
  for (let n = 0; n < text.length; n++) {
    await cdp("Input.insertText", { text: text[n] });
    await sleep(gap);
    const s = await js(`(() => { const i = document.querySelector(${JSON.stringify(sel)}), r = document.querySelector(".gx-dlg").getBoundingClientRect();
      return { same: i === window.__ti, v: i ? i.value : "", act: document.activeElement === window.__ti, dy: Math.max(Math.abs(r.top - __d0.top), Math.abs(r.height - __d0.height)) }; })()`);
    if (!s.same) swapped++;
    if (s.v !== v0 + text.slice(0, n + 1)) lost++;
    if (!s.act) blur++;
    if (s.dy > 1) moved++;
    if (!s.same || !s.act) await js(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); if (i) { i.focus(); window.__ti = i; } return true; })()`);
  }
  const c = await counts();
  return { lost, blur, swapped, moved, rem: c.rem, xt: c.xt, hdr: c.hdr, dlg: c.dlg, cls: c.cls, shift: c.shift, where: c.where };
}
async function idle(ms) {
  await js(`(() => { window.__d0 = document.querySelector(".gx-dlg").getBoundingClientRect(); return __stillReset(); })()`);
  await sleep(ms);
  const c = await counts();
  c.moved = await js(`(() => { const r = document.querySelector(".gx-dlg").getBoundingClientRect(); return Math.max(Math.abs(r.top - __d0.top), Math.abs(r.height - __d0.height)) > 1; })()`);
  return c;
}
const next = (txt) => js(`(() => { const b = [...document.querySelectorAll(".gx-dlg__foot .ga-btn--primary")].pop(); if (b && !b.disabled) b.click(); return !!b; })()`);
// the step of the fingerprint: the address and the key, two rows, no field (the text — masked by the stream mode)
const FP = `document.querySelectorAll(".gx-dlg .gx-dlg__body .gx-kv").length >= 2 && !document.querySelector(".gx-dlg input")`;
async function nodeWin(addr, o = {}) {
  const r = {};
  // The panel opens the provider chooser first. Its own inputs do not belong to the SSH form.
  if (o.panel) {
    const ssh = `[...document.querySelectorAll(".gx-dlg .gx-seg button")].find(b => b.textContent.trim() === "По SSH")`;
    await until(`!!(${ssh})`);
    await js(`(${ssh}).click(), true`);
  }
  const selector = '.gx-dlg input[aria-label="Адрес ноды"]';
  await until(`!!document.querySelector(${JSON.stringify(selector)})`);
  await sleep(300);
  r.addr = await type(selector, addr || "192.0.2.10", 120);
  await next();
  await until(FP, 15000);
  await sleep(300);
  r.fp = await idle(2500);                                         // 3 answers of the poll with the same state
  if (o.copy) {                                                    // «Скопировать» ticks for 1.6 s: not a new frame
    r.copy = await js(`(async () => { const b = document.querySelector(".gx-dlg .gx-kv__copy"); if (!b) return { no: true }; window.__cb = b; b.click();
      await new Promise((ok) => setTimeout(ok, 200)); __stillReset(); return { done: b.classList.contains("is-done") }; })()`);
    await sleep(1100);                                             // answers of the poll while the tick is on
    Object.assign(r.copy, await js(`(() => ({ same: document.querySelector(".gx-dlg .gx-kv__copy") === window.__cb, dlg: window.__still.dlg }))()`));
    await sleep(600);
  }
  await next();
  await until(`!!document.querySelector(".gx-dlg input[type=password]")`, 15000);
  await sleep(300);
  r.pw = await type(".gx-dlg input[type=password]", "correct-horse-9", 300);   // 4.5 s: six answers of the poll
  // «Показать»: the field is text now, still the same and full; «Режим стрима» has no «Показать» (stand r23 §5c) —
  // the same hidden field takes the rest
  r.eye = await js(`(() => { const b = document.querySelector(".gx-dlg .gx-field__row .ga-btn"); if (b) b.click(); return !!b; })()`);
  r.show = await type(".gx-dlg .gx-field__row input, .gx-dlg input[type=password]", "-ok", 600);
  r.shown = await js(`(() => { const i = document.querySelector(".gx-dlg .gx-field__row input, .gx-dlg input[type=password]"); return i.type + ":" + i.value.length; })()`);
  return r;
}

// ── 2. the window over the wizard (step 1 and the tuning of step 2) ──
await js(`(${GO})("exits", "node").then(() => true)`);
await until(`!!document.querySelector("[data-k=ex-node-go]")`);
await js(`document.querySelector("[data-k=ex-node-go]").click(), true`);
const wizard = await nodeWin("192.0.2.10", { copy: true });
await next();                                                     // «Дальше» with what was typed (before the fix: empty)
const step2 = `!!document.querySelector(".gx-dlg .gx-radio") && !document.querySelector(".gx-dlg input[type=password]")`;
wizard.sent = await until(step2, 5000).then(() => true, () => false);
if (!wizard.sent) {                                               // the old code: put the password and press at once
  await js(`(() => { const i = document.querySelector(".gx-dlg input[type=password], .gx-dlg .gx-field__row input"); i.value = "x"; [...document.querySelectorAll(".gx-dlg__foot .ga-btn--primary")].pop().click(); return true; })()`);
  await until(step2, 15000);
}
await js(`(() => { const b = [...document.querySelectorAll(".gx-dlg .gx-link[aria-expanded=false]")].pop(); if (b) b.click(); return !!b; })()`);
await until(`!!document.querySelector('.gx-dlg input[placeholder="443"]')`, 8000);
await sleep(800);                                                 // the window grew by the press (a shift of the press, not of a poll)
wizard.port = await type('.gx-dlg input[placeholder="443"]', "8443", 900);  // 3.6 s of polls
// DNS: the state keeps the list trimmed; «9.9.9.9, » typed in one go — the poll answers with the state «9.9.9.9,»
const DNS = '.gx-dlg input[placeholder="1.1.1.1, 1.0.0.1"]';
await js(`(() => { const i = document.querySelector(${JSON.stringify(DNS)}); i.value = ""; i.dispatchEvent(new Event("input", { bubbles: true })); i.focus(); return true; })()`);
await sleep(1600);
await js(`(() => { const i = document.querySelector(${JSON.stringify(DNS)}); i.focus(); window.__ti = i; return __stillReset(); })()`);
await cdp("Input.insertText", { text: "9.9.9.9, " });
await sleep(1700);                                                // two answers of the poll
wizard.dns = await js(`(() => { const i = document.querySelector(${JSON.stringify(DNS)}); return { same: i === window.__ti, focus: document.activeElement === i, value: i.value, dlg: window.__still.dlg }; })()`);
await js(`(() => { if (window.KaskadNodeAdd) window.KaskadNodeAdd.close(); return true; })()`);

// ── 3. the same window in the panel ──
await cdp("Page.navigate", { url: demo ? `${BASE}/?lang=ru#exits` : `${BASE}/index.html?mock=1&nodes=1&lang=ru#exits` });
await until(`document.readyState === "complete" && [...document.querySelectorAll("button")].some((n) => /Добавить ноду выхода/.test(n.textContent))`, 30000);
await sleep(800);
await js(`[...document.querySelectorAll("button")].find((n) => /Добавить ноду выхода/.test(n.textContent)).click(), true`);
const panel = await nodeWin("192.0.2.10", { panel: true, copy: true });
// «Показать» is on; the session ends without «Дальше» (another tab cancels it); a new session in the same window
await js(`(window.KASKAD_MOCK || window.KASKAD_SETUP_MOCK).fetch("/api/gw/nodes/add/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ other: true }) }).then(() => true)`);
await until(`!document.querySelector(".gx-dlg .gx-field__row input") && !!document.querySelector(".gx-dlg input")`, 8000);
await next();
await until(FP, 15000);
await sleep(400);
await next();
await until(`!!document.querySelector(".gx-dlg .gx-field__row input")`, 15000);
await sleep(300);
panel.again = await js(`(() => { const i = document.querySelector(".gx-dlg .gx-field__row input"), b = document.querySelector(".gx-dlg .gx-field__row .ga-btn"); return i.type + ":" + b.textContent; })()`);
await js(`(() => { if (window.KaskadNodeAdd) window.KaskadNodeAdd.close(); return true; })()`);

// ── 4. the panel with «Режим стрима» on: a public address, masked on screen ──
await js(`(() => { localStorage.setItem("kaskad.stream", "1"); return true; })()`);
await cdp("Page.reload", {});                                     // the same address: a navigation would only move to #exits
await sleep(500);
await until(`document.readyState === "complete" && [...document.querySelectorAll("button")].some((n) => /Добавить ноду выхода/.test(n.textContent))`, 30000);
await sleep(800);
await js(`[...document.querySelectorAll("button")].find((n) => /Добавить ноду выхода/.test(n.textContent)).click(), true`);
const stream = await nodeWin("45.67.89.10", { panel: true });
stream.on = await js(`!!(window.KaskadStream && window.KaskadStream.on)`);
stream.masked = await js(`(() => { const t = document.querySelector(".gx-dlg .gx-dlg__body").textContent; return t.indexOf("\\u2022\\u2022\\u2022\\u2022") >= 0 && t.indexOf("45.67.89.10") < 0; })()`);

if (demo) {
  // A missing mock must stop the demo, even if the browser could reach a server under the same URL.
  await cdp("Network.enable");
  await cdp("Network.setCacheDisabled", { cacheDisabled: true });
  await cdp("Network.setBlockedURLs", { urls: ["*dev-mock.js*", "*dev-mock-setup.js*"] });
  for (const page of ["/", "/setup/"]) {
    await cdp("Page.navigate", { url: "about:blank" });
    await until("location.href === 'about:blank'");
    await cdp("Page.navigate", { url: BASE + page + "?lang=en" });
    await until('!!document.querySelector(".kd-bar") && document.body.innerText.includes("Could not load the demo")');
  }
}
console.log(JSON.stringify({ stages, forward, wizard, panel, stream, errors, demoVersion }));
process.exit(0);
