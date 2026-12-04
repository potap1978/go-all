// 3.3.7.28 UI headless Chrome verification on mocks (UI-1, UI-3, UI-8, UI-9, UI-11):
//   node ui28_check.mjs <base> [shot_dir]
import { spawn } from "node:child_process";
import { readFileSync, writeFileSync, mkdtempSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE, SHOT_DIR] = process.argv.slice(2);
const CHROME = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"].find((p) => p && existsSync(p));
if (!CHROME) { console.log(JSON.stringify({ skip: "пропущено: нет Chrome" })); process.exit(0); }
const prof = mkdtempSync(join(tmpdir(), "k3ui28-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic", "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* already exited */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* ignore */ } };
process.on("exit", stop);
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try { const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]); const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch (e) { /* starting */ }
    await sleep(150);
  }
  throw new Error("chrome failed to start");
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
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(80); } throw new Error("timeout: " + expr); }
async function shot(name) {
  if (!SHOT_DIR) return null;
  const png = await cdp("Page.captureScreenshot", { format: "png" });
  const file = join(SHOT_DIR, name);
  writeFileSync(file, Buffer.from(png.data, "base64"));
  return file;
}

await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

// ── 1. Wizard: UI-3 («Напрямую» confirmation modal with devices) + UI-1 (re-run «Дальше» when later stages done) + UI-11 (poll race) ──
await cdp("Page.navigate", { url: `${BASE}/setup/index.html?mock=1&bar=0&lang=ru` });
await until(`!!(window.KaskadSetup && window.KaskadSetup.S.rail && window.KASKAD_SETUP_MOCK)`, 30000);

await js(`(async () => {
  const M = window.KASKAD_SETUP_MOCK, st = M.state, A = window.KaskadSetup;
  st.auth = "password"; st.reason = null; st.pw = true; st.mode = "node";
  ["awg2", "awg3", "wg", "l2tp"].forEach((k) => { if (M.installed.indexOf(k) < 0) M.installed.push(k); });
  M.demoExits();
  st.route = { via: "pool", fail: "block" };
  st.devices = [{ id: "d-1", name: "iPhone", user: "Алексей", platform: "ios" }];
  // Simulate completed first run: every stage already done/skipped.
  st.stages = { import: "done", protocols: "done", exits: "done", domain: "done", extras: "skipped", done: "done" };
  st.current = "exits";
  await A.loadState();
  A.ui("exits").choice = "exits";
  await A.reload("exits");
  return true;
})()`);
await until(`!!document.querySelector('[data-k="rt-direct"]')`, 10000);

// Click «Напрямую» pill -> modal must open with default focus on Cancel («direct-no») and list affected device
await js(`document.querySelector('[data-k="rt-direct"]').click(); true`);
await until(`!!document.querySelector('[data-k="direct-yes"]')`, 10000);
await sleep(150);
const modalShot = await shot("wizard-direct-confirm-1440.png");
const modalInfo = await js(`(() => {
  const dlg = document.getElementById("layers");
  const txt = dlg ? dlg.innerText : "";
  const active = document.activeElement ? document.activeElement.getAttribute("data-k") : "";
  return { open: true, focus: active, hasDevice: txt.includes("iPhone (Алексей)"), routeBefore: KASKAD_SETUP_MOCK.state.route.via };
})()`);

// Cancel modal -> route stays "pool"
await js(`document.querySelector('[data-k="direct-no"]').click(); true`);
await until(`!document.querySelector('[data-k="direct-yes"]')`, 5000);
const afterCancel = await js(`KASKAD_SETUP_MOCK.state.route.via`);

// Click «Напрямую» again and confirm -> route becomes "direct"
await js(`document.querySelector('[data-k="rt-direct"]').click(); true`);
await until(`!!document.querySelector('[data-k="direct-yes"]')`, 10000);
await js(`document.querySelector('[data-k="direct-yes"]').click(); true`);
await until(`KASKAD_SETUP_MOCK.state.route.via === "direct" && !document.querySelector('[data-k="direct-yes"]')`, 10000);

// Switch back to pool so we can test UI-11 stale RELOAD.exits poll not overwriting a route mutation
await js(`document.querySelector('[data-k="rt-pool"]').click(); true`);
await until(`KASKAD_SETUP_MOCK.state.route.via === "pool"`, 10000);
const pollRace = await js(`(async () => {
  const M = window.KASKAD_SETUP_MOCK, A = window.KaskadSetup, orig = M.fetch;
  let releaseExits = null;
  M.fetch = (url, init) => {
    if (String(url).endsWith("api/setup/step/exits") && !releaseExits) {
      return new Promise((resolve) => {
        releaseExits = () => resolve({
          ok: true, status: 200, headers: { get: () => "application/json" },
          json: () => Promise.resolve({ ok: true, state: "ok", step: "exits", text: "", items: [],
            data: { exits: M.state.exits, sub_rows: [], route: { via: "pool", fail: "block" } } })
        });
      });
    }
    return orig(url, init);
  };
  try {
    const staleP = A.reload("exits");
    M.state.devices = []; // 0 devices so route change goes straight through
    document.querySelector('[data-k="rt-direct"]').click();
    while (M.state.route.via !== "direct") await new Promise((r) => setTimeout(r, 20));
    await new Promise((r) => setTimeout(r, 80));
    releaseExits();
    await staleP;
    return A.S.res.exits.data.route.via;
  } finally {
    M.fetch = orig;
  }
})()`);

// UI-1: Click «Дальше» on Step 3 (exits) when all later stages are already marked done/skipped -> must advance to Step 4 (domain)!
await js(`document.querySelector('[data-k="foot-next"]').click(); true`);
await until(`window.KaskadSetup.S.rail.current === "domain"`, 10000);
await sleep(150);
const rerunShot = await shot("wizard-rerun-step4-domain-1440.png");
const afterNext = await js(`window.KaskadSetup.S.rail.current`);

// ── 2. Panel: UI-8 (viewport 390 -> 1440 + immediate hashchange race) & UI-9 (crafted ?focus="] CSS selector escaping) ──
await cdp("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1` });
await until(`document.documentElement.dataset.device === "phone" && !!document.querySelector('.gx-page:not([hidden])')`, 30000);

// Switch viewport to 1440 AND navigate hash immediately to test renderShell/onLayout synchronization without reload
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await js(`location.hash = "#people"; true`);
await until(`document.documentElement.dataset.device === "desktop" && document.getElementById("app").classList.contains("has-side") && !!document.getElementById("verText")`, 5000);
const layoutSwitch = await js(`({
  device: document.documentElement.dataset.device,
  hasSide: document.getElementById("app").classList.contains("has-side"),
  hasVer: !!(document.getElementById("verText") && document.getElementById("verText").textContent.trim()),
})`);

// Navigate crafted hashes with quotes/brackets/backslashes in ?focus= — zero DOMException / console.error allowed
for (const h of ['#settings?focus="]', '#inbounds?focus="]', '#exits?focus="]', '#people?focus="]', '#people?focus=d-"]\\']) {
  await js(`location.hash = ${JSON.stringify(h)}; true`);
  await sleep(220);
}

console.log(JSON.stringify({
  errors,
  modalInfo,
  afterCancel,
  pollRace,
  afterNext,
  layoutSwitch,
  shots: { modalShot, rerunShot },
}));
process.exit(0);
