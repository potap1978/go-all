// k3_exits_still_check.mjs — STILL of «Выходы › Все выходы» (3.3.7.25, backlog of 3.3.7.23) in a real Chrome on the
// panel mock (still=1: devices do not go on and off by themselves; the traffic and the handshakes still tick every 2 s).
// tests/panel/test_exits_still_chrome.py reads the JSON last line. Views: 1440 «Средне», 1024 «Крупно», 1440 «Строка»
// with «Режим стрима». In each:
//   idle   — a node row and an AmneziaWG exit expanded, a name selected, the mouse over another row; 7 s of polls:
//            rows, table, selection, hover — the same nodes; elements taken off the table (but the lines of the day,
//            swapped when the traffic grows) — 0; layout shift 0; every line on screen drawn;
//   menu   — «⋯» of a third row open (the second node row): it stays open, nothing taken off, no scroll; the handshake gets
//            10 min older — the same value node shows it;
//   change — one exit stops working (the mock's state): its row is new, every other row and the open menu stay.
// The node the mock installs ends and its exits are read before the marks are put (a new set of rows — a new table).
// node tools/k3_exits_still_check.mjs <panel static base> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3exs-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* leave */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_exits_still_check: timed out"); process.exit(3); }, 280000).unref();
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]);
      const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl;
    } catch (e) { /* starting */ }
    await sleep(150);
  }
  throw new Error("chrome did not start");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0; const wait = new Map(), errs = [];
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(String((m.params.exceptionDetails.exception || {}).description || m.params.exceptionDetails.text).slice(0, 300)); });
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(120); } throw new Error("not reached: " + expr); }
await cdp("Page.enable"); await cdp("Runtime.enable");
// elements taken off the table (the lines of the day apart) and layout shifts — from the first script of the page
await cdp("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
  const st = window.__xs = { rem: 0, spark: 0, cls: 0, where: {} };
  try { new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) st.cls += e.value; }).observe({ type: "layout-shift", buffered: true }); } catch (e) { /* none */ }
  const mo = new MutationObserver((rs) => { for (const r of rs) for (const n of r.removedNodes) {
    if (n.nodeType !== 1 || n.isConnected || !((n.matches && n.matches(".gx-xt--exa")) || (r.target.closest && r.target.closest(".gx-xt")))) continue;
    const c = 1 + n.getElementsByTagName("*").length;
    if (n.matches(".gx-spark") || r.target.closest(".gx-spark")) { st.spark += c; continue; }
    st.rem += c; const w = String(r.target.className || r.target.tagName).split(" ")[0] + " > " + String(n.className || n.tagName).split(" ")[0]; st.where[w] = (st.where[w] || 0) + c; } });
  const go = () => mo.observe(document.documentElement, { childList: true, subtree: true });
  if (document.documentElement) go(); else document.addEventListener("DOMContentLoaded", go);
  window.__xsReset = () => { st.rem = 0; st.spark = 0; st.cls = 0; st.where = {}; return true; };
})()` });

const TABLE = 'section[data-page="exits"] .gx-xt--exa';
async function view(o) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: o.w, height: 900, deviceScaleFactor: 1, mobile: false });
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&nodes=1&still=1` }); await sleep(150);
  await js(`localStorage.clear(); ${o.stream ? 'localStorage.setItem("kaskad.stream", "1");' : ""} ${o.dn ? `localStorage.setItem("kaskad-density-exits", "${o.dn}");` : ""} true`);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&nodes=1&still=1&lang=ru#exits?tab=list` });
  await until(`!!window.KASKAD_MOCK && !!document.querySelector('${TABLE} .gx-xt__g')`, 20000);
  // the node the mock installs (≈ 20 s from the load) ends first: its exits join the pool — a new set of rows, a new table
  await until(`![...document.querySelectorAll('${TABLE} .gx-xt__r[data-node] .kk-exst')].some((c) => /ставится|подключается|удаляется/.test(c.textContent))`, 40000);
  // its exits come with the next GET gw/exits (the panel's slow poll — up to 30 s later): read now, not in the middle
  await js(`window.KaskadPanel.loadAll(["exits", "nodes"]).then(() => true)`);
  await sleep(2500);
  // roles among the top rows: a node row and an AmneziaWG exit with a handshake — expanded; an alive exit — stops later;
  // three more — a selected name, the mouse over it, an open «⋯»
  const prep = await js(`(async () => {
    const T = document.querySelector('${TABLE}');
    const top = [...T.querySelectorAll(".gx-xt__col > .gx-xt__g")], key = (g) => g.getAttribute("data-hold-row");
    const node = top.find((g) => g.matches(".gx-xt--tree[data-node]"));
    const hsRow = (g) => [...g.querySelectorAll(".kk-exd__r")].find((r) => (r.querySelector(".kk-exd__k") || {}).textContent === "Рукопожатие" && /назад/.test(r.textContent));
    const ex = top.find((g) => /^exit:/.test(key(g)) && hsRow(g));
    if (!node || !ex) return { err: "no node row or no exit with a handshake", rows: top.map(key) };
    const db = window.KASKAD_MOCK.db().exits;
    const victim = top.find((g) => g !== ex && /^exit:/.test(key(g)) && db.some((x) => "exit:" + x.id === key(g) && x.state === "alive" && x.enabled !== false));
    // the rest of the top rows, then the exits inside the node row
    const rest = top.filter((g) => g !== node && g !== ex && g !== victim).concat([...node.querySelectorAll(':scope > .gx-xt__sub > .gx-xt__g[data-hold-row^="exit:"]')]);
    if (!victim || rest.length < 3) return { err: "need an alive exit and three more rows", rows: top.map(key) };
    for (const g of [node, ex]) if (!g.classList.contains("is-open")) { g.querySelector(":scope > .gx-xt__r .gx-xt__x").click(); await new Promise((ok) => setTimeout(ok, 300)); }
    return { node: key(node), exit: key(ex), victim: key(victim), sel: key(rest[0]), hov: key(rest[1]), menu: key(rest[2]) };
  })()`);
  if (prep.err) return prep;
  await sleep(2500);                                                  // the table settles (fitting, the next frames)
  // marks: every row group, the table, the handshake value, a selected name, a hovered row, an open «⋯»
  const setup = await js(`(() => {
    const T = document.querySelector('${TABLE}'), gs = [...T.querySelectorAll(".gx-xt__g")], row = (k) => T.querySelector('[data-hold-row="' + k + '"]');
    window.__xg = gs; window.__xt = T;
    const hs = [...row(${JSON.stringify(prep.exit)}).querySelectorAll(".kk-exd__r")].find((r) => r.querySelector(".kk-exd__k").textContent === "Рукопожатие").querySelector(".kk-exd__v");
    window.__hs = hs; window.__hsSeen = new Set([hs.textContent]);
    window.__hsTm = setInterval(() => { if (window.__hs.isConnected) window.__hsSeen.add(window.__hs.textContent); }, 250);
    const nm = row(${JSON.stringify(prep.sel)}).querySelector(":scope > .gx-xt__r .gx-xt__n");
    getSelection().selectAllChildren(nm);
    window.__sel = getSelection().toString(); window.__selNode = nm;
    window.__hov = row(${JSON.stringify(prep.hov)}).querySelector(":scope > .gx-xt__r");
    window.__menuBtn = row(${JSON.stringify(prep.menu)}).querySelector(":scope > .gx-xt__r .gx-menu-btn");
    const r = window.__hov.querySelector(".kk-exst").getBoundingClientRect();
    return { rows: gs.length, sel: window.__sel, x: r.left + 4, y: r.top + r.height / 2 };
  })()`);
  if (setup.err) return setup;
  // phase 1 — a selected name and the mouse over a row (an open menu covers the page: those two first)
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: setup.x, y: setup.y });
  await sleep(200);
  const before = await js(`(() => ({ hov: window.__hov.matches(":hover"), sel: getSelection().toString() }))()`);
  await js(`__xsReset()`);
  await sleep(7000);                                                  // 3+ answers of the poll (the mock: every 2 s)
  const idle = await js(`(() => {
    const T = document.querySelector('${TABLE}'), s = window.__xs;
    const sparks = [...T.querySelectorAll(".gx-spark")].filter((x) => x.getClientRects().length);
    return { rows: window.__xg.length, kept: window.__xg.filter((g) => g.isConnected).length, table: T === window.__xt,
      rem: s.rem, where: Object.entries(s.where).slice(0, 4), spark: s.spark, cls: Math.round(s.cls * 10000) / 10000,
      hov: window.__hov.isConnected && window.__hov.matches(":hover"), sel: getSelection().toString() === window.__sel && window.__selNode.isConnected,
      drawn: sparks.length, undrawn: sparks.filter((x) => !x.querySelector("svg")).length };
  })()`);
  // phase 2 — «⋯» of a row open: it stays open, nothing taken off the table, the page does not scroll
  const at = await js(`(() => { window.__menuBtn.scrollIntoView({ block: "center" }); const b = window.__menuBtn.getBoundingClientRect(), m = document.getElementById("main");
    window.__scr = [window.scrollY, m ? m.scrollTop : 0]; return { x: b.left + b.width / 2, y: b.top + b.height / 2, scr: window.__scr }; })()`);
  await sleep(200);
  await cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: at.x, y: at.y });
  await cdp("Input.dispatchMouseEvent", { type: "mousePressed", x: at.x, y: at.y, button: "left", clickCount: 1 });
  await cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: at.x, y: at.y, button: "left", clickCount: 1 });
  await sleep(300);
  await js(`__xsReset()`);
  const menuAt = await js(`window.__menuBtn.getAttribute("aria-expanded")`);
  await sleep(2500);
  // the handshake of the expanded exit gets older (the mock: 10 min): the same value node shows it
  await js(`(() => { const id = ${JSON.stringify(prep.exit)}.slice(5); window.KASKAD_MOCK.db().exits.find((x) => x.id === id)._hs = 600; return true; })()`);
  await until(`window.__hs.isConnected ? /^10\\sмин\\sназад$/.test(window.__hs.textContent) : /^10\\sмин\\sназад$/.test([...document.querySelectorAll('${TABLE} [data-hold-row=${JSON.stringify(prep.exit)}] .kk-exd__v')].map((x) => x.textContent).join("|"))`, 8000).catch(() => {});
  await sleep(500);
  const menu = Object.assign({ at: menuAt }, await js(`(() => {
    clearInterval(window.__hsTm);
    return { open: window.__menuBtn.isConnected && window.__menuBtn.getAttribute("aria-expanded") === "true" && !!document.querySelector('[role="menu"]'),
      kept: window.__xg.filter((g) => g.isConnected).length, table: document.querySelector('${TABLE}') === window.__xt, rem: window.__xs.rem,
      hsSame: window.__hs.isConnected, hsSeen: [...window.__hsSeen], hsNow: window.__hs.textContent,
      scroll: (() => { const m = document.getElementById("main"); return window.scrollY === window.__scr[0] && (m ? m.scrollTop : 0) === window.__scr[1]; })() };
  })()`), { scr: at.scr });
  // one exit stops working: only its row is new
  const victim = await js(`(() => {
    const id = ${JSON.stringify(prep.victim)}.slice(5), e = window.KASKAD_MOCK.db().exits.find((x) => x.id === id);
    e.state = "dead"; e._silent = 30; e.fails = 3;
    window.__victim = document.querySelector('${TABLE} [data-hold-row="exit:' + id + '"]');
    return id;
  })()`);
  let change = { err: "no alive exit to stop" };
  if (victim) {
    await until(`!!document.querySelector('${TABLE} [data-hold-row="exit:${victim}"] > .gx-xt__r .kk-exst--bad')`, 12000);
    await sleep(300);
    change = await js(`(() => {
      const others = window.__xg.filter((g) => g !== window.__victim && !g.contains(window.__victim));
      return { victimNew: !window.__victim.isConnected, others: others.length, othersKept: others.filter((g) => g.isConnected).length,
        table: document.querySelector('${TABLE}') === window.__xt, menu: window.__menuBtn.isConnected && window.__menuBtn.getAttribute("aria-expanded") === "true" };
    })()`);
  }
  return { prep, setup: { rows: setup.rows, sel: setup.sel }, before, idle, menu, change };
}

const out = {};
// densities: «Средне» (default), «Крупно» (the line under the name), «Строка» (two columns) with «Режим стрима»
for (const o of [{ k: "w1440", w: 1440 }, { k: "w1024", w: 1024, dn: "lg" }, { k: "stream", w: 1440, dn: "row", stream: true }]) {
  try { out[o.k] = await view(o); } catch (e) { out[o.k] = { err: String(e.message || e).slice(0, 300) }; }
}
out.errors = errs;
console.log(JSON.stringify(out));
process.exit(0);
