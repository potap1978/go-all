// k3_vh_check.mjs — visually hidden boxes (.gx-vh .ux-vh .qs-vh .ks-sr .up-vh .gs-live, an empty
// .gx-hint[role=status|alert]) in a real headless Chrome on the mock (?mock=1), at the 8 widths of the layout detector.
// 3.3.7.25: such a box has position: absolute; when its containing block lies outside the scroller of the page
// (.gx-main in the panel — the containing block is .gx-app, overflow: hidden; #qs-scroll in the wizard — the page),
// at its own static place (the end of a long page or stage) it grew .gx-app or the page past the screen, and a focus
// inside scrolled them (3.3.7.24: .gs-live grew the wizard to 2742 px of 928 at 390). One JSON line per scene and width:
//   grow  — a probe of each class put after a 3000 px block at the end of the page (.gx-page) or the stage (#qs-main),
//           inside the scroller: which ancestor boxes grew
//           (scrollWidth/scrollHeight; [] — none);
//   moved — the probe focused (tabindex -1): which ancestor boxes scrolled ([] — none);
//   size  — the probe's box is not 1×1 or not clipped (the class is not defined on this page);
//   real  — the boxes of these classes already on the page: hiding them all changes the scroll size of an ancestor.
// node tools/k3_vh_check.mjs <static base url> <chrome> [widths]
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const WIDTHS = (process.argv[4] || "390,768,1024,1280,1440,1680,2000,2560").split(",").map(Number);
const prof = mkdtempSync(join(tmpdir(), "k3vh-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } }
  try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* gone */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_vh_check: time is up"); process.exit(3); }, 240000).unref();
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
let seq = 0; const wait = new Map(); const errors = [];
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data);
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); return; }
  if (m.method === "Runtime.exceptionThrown") { const d = m.params.exceptionDetails || {}; errors.push(((d.exception && d.exception.description) || d.text || "exception").split("\n")[0]); } });
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq;
  const dead = setTimeout(() => bad(new Error("no answer in 45 s: " + method)), 45000);
  wait.set(id, (m) => { clearTimeout(dead); return m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result); });
  ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 20000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(120); } return false; }
const emit = (o) => console.log(JSON.stringify(o));
await cdp("Page.enable"); await cdp("Runtime.enable");

const CLS = ["gx-vh", "ux-vh", "qs-vh", "ks-sr", "up-vh", "gs-live", "hint-status", "hint-alert"];
const SEL = ".gx-vh, .ux-vh, .qs-vh, .ks-sr, .up-vh, .gs-live, .gx-hint[role=status]:empty, .gx-hint[role=alert]:empty";
const SCENES = [
  ["panel", "index.html?mock=1&lang=ru#inbounds", ".gx-page:not([hidden])", `(() => { const p = document.querySelector('.gx-page:not([hidden])'); return !!p && p.children.length > 0 && !document.querySelector('.gx-skel'); })()`],
  ["wizard", "setup/index.html?mock=1&step=done&lang=ru", "#qs-main", `(() => { const s = document.getElementById('qs-scroll'); return !!s && s.querySelectorAll('button').length > 0; })()`],
];
// in the page: the boxes from the scroller up to the root, their scroll sizes and offsets
const LIB = `window.__vh = window.__vh || (() => {
  const name = (x) => x === document.documentElement ? "html" : x.id ? "#" + x.id : x.tagName.toLowerCase() + "." + String(x.className || "").split(" ")[0];
  const up = (x) => { const a = []; for (; x; x = x.parentElement) a.push(x); return a; };
  const size = (a) => a.map((x) => [x.scrollWidth, x.scrollHeight]);
  const pos = (a) => a.map((x) => [x.scrollLeft, x.scrollTop]);
  const diff = (a, b, c) => { const o = []; a.forEach((x, i) => { const dw = c[i][0] - b[i][0], dh = c[i][1] - b[i][1]; if (dw || dh) o.push(name(x) + " " + dw + "/" + dh); }); return o; };
  return { name, up, size, pos, diff };
})()`;
const PROBE = (sel) => `(() => { ${LIB}; const V = window.__vh, host = document.querySelector(${JSON.stringify(sel)}); if (!host) return { error: "no host" };
  const pad = document.createElement("div"); pad.style.height = "3000px"; host.append(pad);
  const anc = V.up(host), out = {};
  for (const c of ${JSON.stringify(CLS)}) {
    const p = document.createElement(c.startsWith("hint") ? "p" : "span");
    if (c.startsWith("hint")) { p.className = "gx-hint"; p.setAttribute("role", c.slice(5)); }
    else { p.className = c; p.textContent = "probe text long enough to wrap inside a narrow box of the page"; }
    p.tabIndex = -1;
    const b = V.size(anc); host.append(p); const a = V.size(anc);
    const r = p.getBoundingClientRect(), cs = getComputedStyle(p);
    const clipped = cs.position === "absolute" && cs.overflow === "hidden" && cs.whiteSpace === "nowrap" && (cs.clipPath.includes("inset") || cs.clip.startsWith("rect"));
    const box = Math.round(r.width) + "x" + Math.round(r.height) + " " + cs.position + " " + cs.overflow;
    const s0 = V.pos(anc); p.focus({ preventScroll: false }); const s1 = V.pos(anc);
    anc.forEach((x, i) => { x.scrollLeft = s0[i][0]; x.scrollTop = s0[i][1]; });
    p.remove();
    out[c] = { grow: V.diff(anc, b, a), moved: V.diff(anc, s0, s1), size: Math.round(r.width) <= 1 && Math.round(r.height) <= 1 && clipped ? "" : box };
  }
  pad.remove();
  return { host: V.name(host), out };
})()`;
const REAL = () => `(() => { ${LIB}; const V = window.__vh;
  const els = [...document.querySelectorAll(${JSON.stringify(SEL)})]; if (!els.length) return { n: 0, grow: [] };
  const anc = [...new Set(els.flatMap((e) => V.up(e.parentElement)))];
  const a = V.size(anc); const was = els.map((e) => e.style.display); els.forEach((e) => { e.style.display = "none"; });
  const b = V.size(anc); els.forEach((e, i) => { e.style.display = was[i]; });
  return { n: els.length, cls: [...new Set(els.map((e) => e.tagName.toLowerCase() + "." + String(e.className).split(" ").join(".")))], grow: V.diff(anc, b, a) };
})()`;

for (const [scene, url, host, ready] of SCENES) for (const w of WIDTHS) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: 900, deviceScaleFactor: 1, mobile: w < 700 });
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(60);
  await cdp("Page.navigate", { url: BASE + "/" + url });
  const ok = await until(ready);
  await sleep(1200);
  let probe = null, real = null;
  try { probe = await js(PROBE(host)); real = await js(REAL()); } catch (e) { probe = { error: String(e.message || e) }; }
  emit({ scene, w, ok, probe, real, errors: errors.splice(0) });
}
process.exit(0);
