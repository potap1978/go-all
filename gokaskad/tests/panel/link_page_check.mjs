// The page of a one-time link in a real (headless) Chrome against the real panel server (tests/panel/test_link_page.py;
// lib/kaskad/panel/linkpage.py, HUNT-security 2026-11-15 S-1): the GET shows the page with the button and the token
// leaves the address bar; a click made by a script opens nothing (isTrusted); a real press (CDP input) logs in and the
// page goes to the panel. node link_page_check.mjs <link> [screenshot.png] — JSON on the last line.
import { spawn } from "node:child_process";
import { readFileSync, writeFileSync, mkdtempSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [URL0, SHOT] = process.argv.slice(2);
const CHROME = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"].find((p) => p && existsSync(p));
if (!CHROME) { console.log(JSON.stringify({ skip: "no Chrome" })); process.exit(0); }
const prof = mkdtempSync(join(tmpdir(), "k3link-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic", "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--mute-audio", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* busy */ } };
process.on("exit", stop);
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try { const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]); const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch (e) { /* not up yet */ }
    await sleep(150);
  }
  throw new Error("chrome did not start");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let pendingScript = null;
let seq = 0; const wait = new Map(); const errors = [], loads = [];
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.method === "Fetch.requestPaused") pendingScript = m.params.requestId;
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); return; }
  if (m.method === "Runtime.exceptionThrown") { const d = m.params.exceptionDetails || {}; errors.push(((d.exception && d.exception.description) || d.text || "exception").split("\n")[0]); }
  else if (m.method === "Log.entryAdded" && /Content Security Policy|Refused to/.test(m.params.entry.text || "")) errors.push("csp: " + m.params.entry.text);
  else if (m.method === "Network.responseReceived") { const r = m.params.response; loads.push([r.url.replace(/^[a-z]+:\/\/[^/]+/, "").replace(/t=[A-Za-z0-9_-]+/, "t=…"), r.status]); }
});
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 20000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* the page is changing */ } await sleep(100); } throw new Error("timed out: " + expr); }
const mouse = (type, x, y, buttons) => cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons, clickCount: 1 });

await cdp("Page.enable"); await cdp("Runtime.enable"); await cdp("Network.enable"); await cdp("Log.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
// Slow network: the form is already visible while the deferred script is pending.
await cdp("Fetch.enable", { patterns: [{ urlPattern: "*/linkin.js*" }] });
await cdp("Page.navigate", { url: URL0 });
await until(`!!document.querySelector("#kk-link button")`);
const out = { errors, loads, disabledBeforeScript: await js('document.querySelector("#kk-link button").disabled') };
for (let i = 0; i < 100 && !pendingScript; i++) await sleep(50);
if (!pendingScript) throw new Error("login script not requested");
await cdp("Fetch.continueRequest", { requestId: pendingScript });
await cdp("Fetch.disable");
await until('!!document.querySelector("#kk-link button:enabled") && !location.search');
out.page = await js(`({ address: location.pathname + location.search, title: document.querySelector(".kk-lk__t").textContent,
  button: document.querySelector("#kk-link button").textContent, styled: getComputedStyle(document.querySelector(".kk-lk__box")).borderRadius !== "0px",
  errorShown: !document.getElementById("kk-link-err").hidden })`);
out.options = await js(`Array.from(document.querySelectorAll("select[name=session_ttl] option"), o => o.value)`);
out.initial = await js(`document.querySelector("select[name=session_ttl]").value`);
await js(`document.querySelector("select[name=session_ttl]").value = "604800"`);
if (SHOT) { const s = await cdp("Page.captureScreenshot", { format: "png" }); writeFileSync(SHOT, Buffer.from(s.data, "base64")); }
await js(`document.querySelector("#kk-link button").click(), true`);
await sleep(600);                                       // a negative check: nothing may happen in this time
out.scriptClick = await js(`document.querySelector("#kk-link button") ? "stayed" : "went"`);
const p = await js(`(() => { const r = document.querySelector("#kk-link button").getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()`);
await mouse("mouseMoved", p[0], p[1], 0); await mouse("mousePressed", p[0], p[1], 1); await mouse("mouseReleased", p[0], p[1], 0);
await until(`!document.querySelector("#kk-link") && document.readyState === "complete"`);
out.after = await js(`location.pathname + location.search`);
out.session = await js(`fetch("api/session", { credentials: "same-origin" }).then((r) => r.json()).then((j) => ({ auth: j.auth, via: j.via }))`);
out.remaining = await js(`fetch("api/session").then((r) => r.json()).then((j) => j.expires_in)`);
console.log(JSON.stringify(out));
process.exit(0);
