// k3_b24_check.mjs — the layout items of backlog 3.3.7.24 in a real headless Chrome on the mock (?mock=1), one JSON line
// per check in stdout (tests/test_3724_ui.py reads them):
//   exa  — «Выходы › Все выходы» in stream mode at 2560 and 1440: in the «Адрес» column the eye is on the line of the
//          dots (it went under them: the eye is gx-kv__copy, display: grid — a block in the cell's block box);
//   live — the wizard, stage «Готово» on a phone (390): after «Выдать» the live region of the issue window (.gs-live)
//          does not stretch the page (its containing block was the page, not #qs-scroll: the root grew to its place);
//   hdr  — the header mark of an installing exit node (nodes=hdr) while the polls bring a new part of the stage and a
//          new fact (the words stay «ставится · 3 из 5»): the words of the mark are not rebuilt, no layout shift.
// node tools/k3_b24_check.mjs <static base url> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3b24-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,1000", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } }
  try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* gone */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_b24_check: time is up"); process.exit(3); }, 170000).unref();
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
let seq = 0; const wait = new Map();
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); } });
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq;
  const dead = setTimeout(() => bad(new Error("no answer in 45 s: " + method)), 45000);
  wait.set(id, (m) => { clearTimeout(dead); return m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result); });
  ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(120); } return false; }
async function open(url, w, h, phone = false) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: phone });
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(60);
  await cdp("Page.navigate", { url: BASE + url });
}
const emit = (o) => console.log(JSON.stringify(o));
const READY = `(() => { const p = document.querySelector('.gx-page:not([hidden])'); return !!p && p.children.length > 0 && !document.querySelector('.gx-skel'); })()`;
await cdp("Page.enable"); await cdp("Runtime.enable");
// before any page: stream mode by ?k3stream=1; ?k3poll=1 — every answer of /api/gw/nodes brings a new part of the stage
// and a new fact of the node (the words of the mark stay: «ставится · 3 из 5»)
await cdp("Page.addScriptToEvaluateOnNewDocument", { source: `(() => {
  const q = new URLSearchParams(location.search);
  try { if (q.get("k3stream") === "1") localStorage.setItem("kaskad.stream", "1"); else localStorage.removeItem("kaskad.stream"); } catch (e) {}
  if (q.get("k3poll") !== "1") return;
  window.__k3polls = 0;
  const walk = (o, n) => { if (!o || typeof o !== "object") return; if (o.ring && typeof o.ring === "object" && o.ring.stage) {
    o.ring.part = ((n % 9) + 1) / 10; o.ring.stage_part = o.ring.part; o.ring.fact = "шаг продукта " + n + " из 12"; }
    Object.keys(o).forEach((k) => walk(o[k], n)); };
  const wrap = (f) => function (url, init) {
    return Promise.resolve(f.call(this, url, init)).then((r) => {
      if (!/\\/api\\/gw\\/nodes(\\?|$)/.test(String(url))) return r;
      return r.clone().text().then((t) => { let d; try { d = JSON.parse(t); } catch (e) { return r; }
        walk(d, ++window.__k3polls); return new Response(JSON.stringify(d), { status: r.status, headers: r.headers }); });
    });
  };
  let real;
  Object.defineProperty(window, "KASKAD_MOCK", { configurable: true, enumerable: true, get() { return real; },
    set(x) { real = x && typeof x === "object" ? new Proxy(x, { get(t, k) { const v = t[k]; return k === "fetch" && typeof v === "function" ? wrap(v) : v; } }) : x; } });
})();` });

// exa: the eye on the line of the dots, inside its cell
for (const w of [2560, 1440]) {
  await open(`/index.html?mock=1&host=203.0.113.77&exits=5&lang=ru&k3stream=1#exits?tab=list`, w, 1000);
  const ok = await until(READY, 20000) && await until(`document.querySelectorAll('section[data-page="exits"] .gx-xt__r .kk-exa .ks-eye').length > 0`, 10000);
  await sleep(400);
  const rows = await js(`(() => [...document.querySelectorAll('section[data-page="exits"] .gx-xt__r .kk-exa')].map((c) => {
    const m = c.querySelector('.ks-mask'), e = c.querySelector('.ks-eye'); if (!m || !e) return null;
    const a = m.getBoundingClientRect(), b = e.getBoundingClientRect(), cr = c.getBoundingClientRect();
    return { dy: Math.round(Math.abs((a.top + a.height / 2) - (b.top + b.height / 2))), after: Math.round(b.left - a.right), out: Math.round(b.right - cr.right) };
  }).filter(Boolean))()`);
  emit({ kind: "exa", w, ok, rows });
}

// live: the wizard's stage 6 on a phone, after «Выдать»
{
  await open(`/setup/index.html?mock=1&step=done&lang=ru`, 390, 844, true);
  await sleep(900);
  await js(`(() => { const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "Скрыть"); if (b) b.click(); return true; })()`);
  const btn = await until(`!!document.querySelector('[data-k="issue"]')`, 20000);
  if (btn) await js(`(() => { document.querySelector('[data-k="issue"]').click(); return true; })()`);
  const gs = await until(`!!document.querySelector('.qs-give .gs .gs-step')`, 20000);
  await sleep(800);
  const m = await js(`(() => { const d = document.documentElement, app = document.getElementById('app'), l = document.querySelector('.gs-live');
    const lr = l ? l.getBoundingClientRect() : null, ab = app.getBoundingClientRect().bottom + scrollY;
    return { sw: d.scrollWidth, cw: d.clientWidth, sh: d.scrollHeight, appBottom: Math.ceil(ab), live: lr && [Math.round(lr.left), Math.round(lr.top), Math.round(lr.right), Math.round(lr.bottom)], vw: innerWidth }; })()`);
  emit({ kind: "live", btn, gs, ...m });
}

// hdr: polls change the part of the stage and the fact only
{
  await open(`/index.html?mock=1&nodes=hdr&lang=ru&k3poll=1#overview`, 1440, 900);
  const ok = await until(READY, 20000) && await until(`(() => { const b = document.getElementById('ndHdr'); return !!b && !b.hidden && !!b.querySelector('.kk-ndh__t'); })()`, 15000);
  await sleep(1200);
  await js(`(() => { const b = document.getElementById('ndHdr'); window.__nh = { t: b.querySelector('.kk-ndh__t'), fit: b.dataset.fit, falls: 0, shift: 0, p0: window.__k3polls, ring: 0 };
    new MutationObserver((ms) => ms.forEach((m) => { if (m.attributeName === 'data-fit' && b.dataset.fit !== window.__nh.fit) window.__nh.falls++; if (m.attributeName === 'data-ring') window.__nh.ring++; }))
      .observe(b, { attributes: true, attributeFilter: ['data-fit', 'data-ring'] });
    new PerformanceObserver((l) => l.getEntries().forEach((e) => { window.__nh.shift += e.value; })).observe({ type: 'layout-shift' });
    return true; })()`);
  await until(`window.__k3polls - window.__nh.p0 >= 3`, 15000);
  await sleep(400);
  const r = await js(`(() => { const b = document.getElementById('ndHdr'), n = window.__nh; return { polls: window.__k3polls - n.p0, same: b.querySelector('.kk-ndh__t') === n.t,
    text: b.querySelector('.kk-ndh__t').textContent + ' ' + b.querySelector('.kk-ndh__w').textContent, title: b.title, falls: n.falls, ring: n.ring, shift: Math.round(n.shift * 1e5) / 1e5, fit: b.dataset.fit }; })()`);
  emit({ kind: "hdr", ok, ...r });
}
process.exit(0);
