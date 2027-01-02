// Local mock only. Same Chrome DevTools setup as tools/k3_dictation_check.mjs.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3-memory-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("ai_memory_dialog: время вышло"); process.exit(3); }, 70000).unref();
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]);
      const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl;
    } catch (e) { /* ещё поднимается */ }
    await sleep(150);
  }
  throw new Error("chrome не поднялся");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0; const wait = new Map(), errs = [];
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(String((m.params.exceptionDetails.exception || {}).description || m.params.exceptionDetails.text).slice(0, 300)); });
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* грузится */ } await sleep(120); } throw new Error("не дождался: " + expr); }
await cdp("Runtime.enable");

const has = (sel) => "!!document.querySelector(" + JSON.stringify(sel) + ")";
const click = (sel) => js("document.querySelector(" + JSON.stringify(sel) + ").click()");
async function press(key, modifiers = 0) {
  const windowsVirtualKeyCode = { Tab: 9, Enter: 13, Escape: 27 }[key];
  for (const type of ["keyDown", "keyUp"]) {
    await cdp("Input.dispatchKeyEvent", { type, key, code: key, windowsVirtualKeyCode, modifiers });
  }
}

const open = ".w2-mem-bar__acts button";
const input = ".w2-mem-search input";
const inDialog = "!!document.activeElement.closest('[role=dialog]')";
for (const width of [1440, 390]) {
  await cdp("Emulation.setDeviceMetricsOverride", { width, height: 840, deviceScaleFactor: 1, mobile: false });
  await cdp("Page.navigate", { url: "about:blank" });
  await until("location.href==='about:blank'");
  await cdp("Page.navigate", { url: BASE + "/index.html?mock=1&still=1&lang=ru#settings?tab=bot" });
  await until(has(open));
  await js("window.KaskadAiOperator.reload()");
  await click(".w2-aio-toggle");
  await click(open);
  await until(has(input));
  await until(inDialog);
  const original = await js("document.querySelector('.w2-mode-card.is-active').textContent");
  // Before the fix the third Tab reached the background Helper button, and Enter changed the mode.
  for (const modifiers of [0, 8]) {
    for (let n = 0; n < 8; n++) {
      await press("Tab", modifiers);
      assert(await js(inDialog), "Focus left the memory dialog at width " + width);
    }
  }
  await js("document.querySelector('.w2-mem-search input').focus()");
  await cdp("Input.insertText", { text: "sample" });
  await press("Enter");
  await js("window.KaskadAiOperator.reload()");
  assert(await js("document.activeElement.matches('.w2-mem-search input') && document.activeElement.value==='sample'"));
  await press("Escape");
  await until("!document.querySelector('.w2-mem-search input')");
  assert(await js("document.activeElement.matches('.w2-mem-bar__acts button')"));
  await js("window.KaskadAiOperator.reload()");
  assert(await js("document.activeElement.matches('.w2-mem-bar__acts button')"));
  assert.equal(await js("document.querySelector('.w2-mode-card.is-active').textContent"), original);
}
assert.deepEqual(errs, []);
ws.close();
process.exit(0);
