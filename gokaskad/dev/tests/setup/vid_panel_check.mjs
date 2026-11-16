// Видео-подсказка через НАСТОЯЩУЮ панель: страница мастера под секретным путём (вход по одноразовой ссылке), список
// и ролик — маршруты api/setup/media настоящего сервера, CSP панели как есть. Chrome открывает ссылку, нажимает кнопку
// этапа «Вход», ролик играет и перематывается; все ответы роликов — 200/206 своего сервера, наружу страница не ходит.
// node vid_panel_check.mjs <ссылка мастера с ?t=> [секунда перемотки] — вывод: JSON последней строкой.
import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [URL0, SEEK = "1.2"] = process.argv.slice(2);
const CHROME = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"].find((p) => p && existsSync(p));
if (!CHROME) { console.log(JSON.stringify({ skip: "пропущено: нет Chrome" })); process.exit(0); }
const prof = mkdtempSync(join(tmpdir(), "k3vidp-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic", "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--mute-audio", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* уже */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* занято */ } };
process.on("exit", stop);
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try { const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]); const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl; } catch (e) { /* ещё не поднялся */ }
    await sleep(150);
  }
  throw new Error("chrome не поднялся");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0; const wait = new Map(); const errors = [], media = [], outside = [], csp = [];
const ORIGIN = new URL(URL0).origin;
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); return; }
  if (m.method === "Runtime.exceptionThrown") { const d = m.params.exceptionDetails || {}; errors.push(((d.exception && d.exception.description) || d.text || "exception").split("\n").slice(0, 3).join(" | ")); }
  else if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push("console.error: " + (m.params.args || []).map((a) => (a.value !== undefined ? String(a.value) : (a.description || ""))).join(" "));
  else if (m.method === "Log.entryAdded" && /Content Security Policy|Refused to/.test(m.params.entry.text || "")) errors.push("csp: " + m.params.entry.text);
  else if (m.method === "Network.requestWillBeSent") { const u = m.params.request.url; if (!u.startsWith(ORIGIN) && !/^(data|blob|about):/.test(u)) outside.push(u.slice(0, 80)); }
  else if (m.method === "Network.responseReceived") {
    const r = m.params.response, h = {}; for (const k of Object.keys(r.headers || {})) h[k.toLowerCase()] = r.headers[k];
    if (/\/api\/setup\/media\//.test(r.url)) media.push({ key: r.url.replace(/^.*\/api\/setup\/media\//, "").replace(/\?.*$/, ""), status: r.status, type: h["content-type"] || "", range: h["content-range"] || "", cache: h["cache-control"] || "" });
    if (m.params.type === "Document") csp.push(h["content-security-policy"] || "");
  }
});
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 20000) { const end = Date.now() + ms; while (Date.now() < end) { if (await js(expr)) return true; await sleep(100); } throw new Error("не дождался: " + expr); }
const mouse = (type, x, y, buttons) => cdp("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons, clickCount: 1 });

await cdp("Page.enable"); await cdp("Runtime.enable"); await cdp("Network.enable"); await cdp("Log.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: URL0 });
// The GET of the link is the page of the button «Войти» (lib/kaskad/panel/linkpage.py, HUNT-security S-1): a click made
// by a script opens nothing (isTrusted), a real press (CDP input) spends the link and opens the wizard.
await until(`!!document.querySelector("#kk-link button")`, 30000);
const linkPage = await js(`({ address: location.pathname + location.search, field: !!document.querySelector("#kk-link input[name=t]"), title: document.querySelector(".kk-lk__t").textContent })`);
await js(`document.querySelector("#kk-link button").click(), true`);
await sleep(600);                                       // a negative check: nothing may happen in this time
linkPage.scriptClick = await js(`document.querySelector("#kk-link button") && !document.querySelector(".qs-h1") ? "stayed" : "went"`);
const lp = await js(`(() => { const r = document.querySelector("#kk-link button").getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()`);
await mouse("mouseMoved", lp[0], lp[1], 0); await mouse("mousePressed", lp[0], lp[1], 1); await mouse("mouseReleased", lp[0], lp[1], 0);
await until(`!!document.querySelector(".qs-h1")`, 30000);
const out = { errors, media, outside, csp, linkPage };
out.address = await js(`location.pathname + location.search`);
await until(`!!document.querySelector("[data-k=vid-q1]")`, 20000).catch(() => {});
out.button = await js(`(() => { const b = document.querySelector("[data-k=vid-q1]"); return b ? b.textContent.trim() : null; })()`);
if (out.button) {
  const p = await js(`(() => { const r = document.querySelector("[data-k=vid-q1]").getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()`);
  await mouse("mouseMoved", p[0], p[1], 0); await mouse("mousePressed", p[0], p[1], 1); await mouse("mouseReleased", p[0], p[1], 0);
  await until(`!!document.querySelector(".qs-vid video")`);
  out.canPlay = await js(`[...document.querySelectorAll(".qs-vid source")].length`);
  await until(`document.querySelector(".qs-vid__body").getAttribute("data-state") !== "load"`, 30000).catch(() => {});
  await sleep(800);
  const V = `document.querySelector(".qs-vid video")`;
  out.play = await js(`(() => { const v = ${V}; return { state: document.querySelector(".qs-vid__body").getAttribute("data-state"), src: (v.currentSrc || "").replace(/^.*\\/api\\/setup\\/media\\//, "").replace(/\\?.*$/, ""),
    time: v.currentTime, dur: v.duration, ready: v.readyState, w: v.videoWidth, err: v.error ? v.error.code : 0, poster: (v.getAttribute("poster") || "").replace(/\\?.*$/, "") }; })()`);
  // перемотка: ролик встаёт на новую секунду и играет дальше
  await js(`(() => { const v = ${V}; v.pause(); v.currentTime = Math.min(${Number(SEEK)}, Math.max(0, v.duration - 0.5)); return true; })()`);
  await until(`(() => { const v = ${V}; return !v.seeking && v.readyState >= 2; })()`, 30000).catch(() => {});
  out.seek = await js(`(() => { const v = ${V}; return { time: v.currentTime, seeking: v.seeking, ready: v.readyState, err: v.error ? v.error.code : 0 }; })()`);
  out.session = await js(`fetch("api/setup/media?stage=welcome", { credentials: "omit" }).then((r) => r.status)`);
}
console.log(JSON.stringify(out));
process.exit(0);
