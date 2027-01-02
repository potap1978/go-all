// k3_exfit_check.mjs — REV-26 (15.11) in a real Chrome on the panel mock: what the layout of «Выходы › Все выходы» and
// the desktop header really measure, not a model. tests/panel/test_exfit_chrome.py reads the JSON last line.
//   ex  — «Все выходы» (nodes=1, tt=1) at 1280 and 1440, RU and EN: data-exl / data-exh, the «Отклик» header shown,
//         names cut (as the detector's exname), the slack of the column «Адрес» (cell − its longest address; A: it was
//         estimated at 7.3 px a char — 5 px too wide, «Отклик» hid at 1440 RU for a 3 px name shortfall);
//   cc  — B: 1440 RU, a click folds «Тип» (24 px) — the name check measures that grid: «Отклик» stays; after a reload too;
//   long — C: 1440 RU, an exit renamed to 39 chars (more than 20rem with the tree): it gets an ellipsis and its title,
//         «Тип», «Группа», «Отклик» stay for every row;
//   mark — D: 1440 «Пользователи» and 1100 «Выходы › RU» with a node installing (nodes=1): when the node mark goes away
//         («готово» timed out) the header is fitted again at once — data-hfit "", the title one 26 px line.
// One tab, one view after another (a background tab stops the polls: document.hidden; another tab of the origin shares
// the node memory of the panel, localStorage kaskad-node-help).
// node tools/k3_exfit_check.mjs <panel static base> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3exf-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* leave */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_exfit_check: timed out"); process.exit(3); }, 200000).unref();
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
let port = 0;
for (let i = 0; i < 100 && !port; i++) { try { port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]); } catch (e) { await sleep(150); } }
if (!port) throw new Error("chrome did not start");
const errors = [];
let NAV = 0;
// the connection to the tab: cdp, js, until; a script error of the page — into errors
async function tab() {
  let url = null;
  for (let i = 0; i < 60 && !url; i++) {
    try { url = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((x) => x.type === "page").webSocketDebuggerUrl; } catch (e) { await sleep(150); }
  }
  const ws = new WebSocket(url);
  await new Promise((ok) => ws.addEventListener("open", ok));
  let seq = 0; const wait = new Map();
  ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); }
    if (m.method === "Runtime.exceptionThrown") errors.push(String((m.params.exceptionDetails.exception || {}).description || m.params.exceptionDetails.text).slice(0, 300)); });
  const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
  const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
  const until = async (expr, ms = 15000) => { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(150); } throw new Error("not reached: " + expr); };
  await cdp("Page.enable"); await cdp("Runtime.enable");
  // the dark theme as the detector's; the folded columns of «Все выходы» — from a clean browser
  await cdp("Page.addScriptToEvaluateOnNewDocument", { source: `try { const a = JSON.parse(localStorage.getItem("kaskad-appearance-v1") || "{}") || {}; a.v = 3; a.theme = "dark"; localStorage.setItem("kaskad-appearance-v1", JSON.stringify(a)); } catch (e) { /* private */ }` });
  const go = async (w, h, path) => {
    await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
    // a page of its own each time (_k): the same address but the hash would only move the route in the page on screen
    const k = path.indexOf("#");
    await cdp("Page.navigate", { url: BASE + "/index.html?" + path.slice(0, k) + "&_k=" + (++NAV) + path.slice(k) });
  };
  return { cdp, js, until, go, close: () => ws.close() };
}
const TABLE = 'section[data-page="exits"] .gx-xt--exa';
// the table on screen, its fonts and fits done (fonts.ready → fitSlots; two frames after)
const SETTLED = `(async () => { const t = document.querySelector('${TABLE}'); if (!t || t.getAttribute('data-exh') === null || !t.querySelector('.gx-xt__list .gx-xt__r')) return false;
  await document.fonts.ready; await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))); return true; })()`;
const MEASURE = `(() => {
  const tb = document.querySelector('${TABLE}'), vis = (e) => !!e && e.getClientRects().length > 0;
  const head = tb.querySelector(':scope > .gx-xt__hw > .gx-xt__h:not([aria-hidden])');
  const hc = (cls) => { const c = head.querySelector(':scope > .' + cls); return vis(c) ? (c.classList.contains('is-cc') ? 'cc' : 'on') : 'off'; };
  const cut = [...tb.querySelectorAll('.gx-xt__list .gx-xt__r > .gx-xt__x .gx-xt__n, .gx-xt__list .gx-xt__r > .gx-xt__c > .gx-xt__t')]
    .filter((e) => vis(e) && e.clientWidth && !e.closest('.gx-xt__c--cc') && e.scrollWidth > e.clientWidth + 1)
    .map((e) => ({ t: e.textContent.trim(), sw: e.scrollWidth, cw: e.clientWidth, title: e.title || '' }));
  const ac = [...tb.querySelectorAll('.gx-xt__list .gx-xt__r > .kk-exa')].filter(vis);
  const aw = ac.length ? ac[0].getBoundingClientRect().width : 0, tw = Math.max(0, ...ac.map((c) => (c.querySelector('.kk-exa__t') || c).scrollWidth));
  // the longest names: what the column «Выход» needs for them (from the edge of the cell), for the report
  const need = [...tb.querySelectorAll('.gx-xt__list .gx-xt__r > .gx-xt__x')].map((x) => [x, x.querySelector('.gx-xt__n')]).filter(([, n]) => vis(n))
    .map(([x, n]) => [Math.round(n.getBoundingClientRect().left - x.getBoundingClientRect().left + n.scrollWidth + 2), n.textContent.trim().slice(0, 30)]).sort((a, b) => b[0] - a[0]).slice(0, 2);
  return { exl: tb.getAttribute('data-exl'), exh: tb.getAttribute('data-exh'), type: hc('kk-xwt'), grp: hc('kk-xwg'), rtt: hc('kk-xwr'), act: hc('kk-xwa'),
    name: Math.round(head.querySelector(':scope > .gx-xt__hf').getBoundingClientRect().width), cut, addr: +aw.toFixed(1), addrText: tw, slack: +(aw - tw).toFixed(1),
    need, cc: (() => { try { return localStorage.getItem('kaskad-cols-exits'); } catch (e) { return null; } })() };
})()`;
const LIST = (lang) => `mock=1&nodes=1&tt=1&lang=${lang}#exits?tab=list`;
const out = { errors };

// D: the header after the node mark goes (the mock install ends by itself, then «готово» for 5 s)
const HEAD = `(() => { const h = document.querySelector('.gx-frame > header.gx-head'), t = h && h.querySelector('.gx-h1'), nd = h && h.querySelector('#ndHdr');
  return h && t ? { mark: !!nd && !nd.hidden, hfit: h.dataset.hfit || '', fs: getComputedStyle(t).fontSize, h: t.clientHeight, lh: parseFloat(getComputedStyle(t).lineHeight) || 0,
    cut: t.scrollWidth > t.clientWidth + 1, title: t.textContent.trim() } : null; })()`;
async function markView(p, w, path) {
  try {
    await p.go(w, 900, path);
    await p.until(`(() => { const b = document.querySelector('.gx-frame > header.gx-head #ndHdr'); return !!b && !b.hidden && !!document.querySelector('.gx-frame > header.gx-head .gx-h1'); })()`, 15000);
    await sleep(600);
    const start = await p.js(HEAD);
    await p.until(`(() => { const b = document.querySelector('.gx-frame > header.gx-head #ndHdr'); return !b || b.hidden; })()`, 60000);
    await sleep(400);                                             // no rehead, no resize: what the page did by itself
    return { start, gone: await p.js(HEAD) };
  } catch (e) { return { err: String(e.message || e) }; }
}

const p = await tab();
// A: the address measured, «Отклик» at 1440; nothing cut at 1280 and 1440, RU and EN
out.ex = {};
for (const lang of ["ru", "en"]) {
  for (const w of [1280, 1440]) {
    try {
      await p.go(w, 900, LIST(lang));
      await p.until(SETTLED);
      await sleep(500);
      out.ex[lang + w] = await p.js(MEASURE);
    } catch (e) { out.ex[lang + w] = { err: String(e.message || e) }; }
  }
}
// B: «Тип» folded by a click, then the same after a reload
try {
  await p.go(1440, 900, LIST("ru"));
  await p.until(SETTLED);
  await sleep(400);
  const at = await p.js(`(() => { const b = document.querySelector('${TABLE} > .gx-xt__hw > .gx-xt__h:not([aria-hidden]) > .gx-xt__hc.kk-xwt'); if (!b) return null; const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()`);
  if (!at) throw new Error("no «Тип» header button");
  for (const type of ["mousePressed", "mouseReleased"]) await p.cdp("Input.dispatchMouseEvent", { type, x: at[0], y: at[1], button: "left", clickCount: 1 });
  await sleep(900);
  const click = await p.js(MEASURE);
  await p.cdp("Page.reload", {});
  await sleep(300);
  await p.until(SETTLED);
  await sleep(500);
  out.cc = { click, reload: await p.js(MEASURE) };
  await p.js(`localStorage.removeItem('kaskad-cols-exits')`);
} catch (e) { out.cc = { err: String(e.message || e) }; }
// C: one exit renamed to 39 chars (the mock takes ≤ 40)
const LONG = "Нидерланды, Амстердам · VLESS · Премиум";
try {
  await p.go(1440, 900, LIST("ru"));
  await p.until(SETTLED);
  await p.js(`(async () => { await window.KaskadPanel.API.exits.set("e-41a19b9cbe", { name: ${JSON.stringify(LONG)} }); await window.KaskadPanel.load("exits"); return true; })()`);
  await p.until(`[...document.querySelectorAll('${TABLE} .gx-xt__list .gx-xt__n')].some((e) => e.textContent.indexOf("Амстердам") >= 0)`, 10000);
  await sleep(800);
  out.long = Object.assign(await p.js(MEASURE), { full: LONG });
} catch (e) { out.long = { err: String(e.message || e) }; }
out.mark = { people1440: await markView(p, 1440, "mock=1&nodes=1&lang=ru#people"), exru1100: await markView(p, 1100, "mock=1&nodes=1&lang=ru#exits?tab=ru") };
p.close();
console.log(JSON.stringify(out));
process.exit(0);
