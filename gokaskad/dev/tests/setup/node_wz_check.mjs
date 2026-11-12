// NODE-WZ — мастер «Быстрый старт», этап «Выходы»: кнопка «Поставить выход на свой сервер» открывает окно панели
// «Добавить ноду выхода» (pages/nodes.js) поверх мастера. Headless Chrome по CDP на моке (?mock=1, dev-mock-nodes.js):
//   layout   — нода первой (владелец 12.11): карточка ноды с главной кнопкой → хостинги → «Уже есть ключ или подписка?»
//              строкой (поле свёрнуто, нажатие раскрывает; ключи уже есть — раскрыто само, keyed);
//   open     — настоящее нажатие кнопки этапа: окно, его заголовок, три шага, страница под ним недоступна (inert);
//   esc      — Esc закрывает окно, страница снова доступна, фокус вернулся на кнопку;
//   password — пароль root ушёл телом text/plain на …/ux/nodes/add/password (X-Kaskad-Admin, первая строка — sid);
//   what     — окно дошло до «Что ставим»;
//   run/done — нода ставится: «Дальше» закрыта, подсказка «ставится»; выходы ноды в пуле: «Дальше» открыта.
//   refused  — Н-99: отказ до установки — строка с причиной и кодом, «Проверить снова» (окно на тот же адрес), «Дальше» не ждёт.
// node node_wz_check.mjs <base> <ru|en>  — вывод: JSON последней строкой (решает tests/setup/test_setup_nodes.py)
import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE, LANG = "ru"] = process.argv.slice(2);
const CHROME = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"].find((p) => p && existsSync(p));
if (!CHROME) { console.log(JSON.stringify({ skip: "пропущено: нет Chrome" })); process.exit(0); }

const prof = mkdtempSync(join(tmpdir(), "k3nwz-"));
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
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { if (await js(expr)) return true; await sleep(100); } throw new Error("не дождался: " + expr); }
const key = (k, code, vk) => cdp("Input.dispatchKeyEvent", { type: "keyDown", key: k, code, windowsVirtualKeyCode: vk }).then(() => cdp("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: vk }));

await cdp("Page.enable"); await cdp("Runtime.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
await cdp("Page.navigate", { url: `${BASE}/setup/index.html?mock=1&bar=0&lang=${LANG}` });
await until(`!!(window.KaskadDev && window.KaskadSetup && window.KaskadSetup.S.rail)`, 30000);
// этап «Выходы», «Через выходы», без ключей (сцена exits.empty); запросы окна к мосту мастера записываются (пароль —
// только вид тела: тип, заголовок, есть ли первой строкой sid)
await js(`Promise.resolve(window.KaskadDev.run("exits.empty")).then(() => true)`);
await js(`(() => {
  const M = window.KASKAD_SETUP_MOCK, real = M.fetch;
  window.__nwz = [];
  M.fetch = function (url, init) {
    if (/ux\\/nodes\\/add\\/password/.test(String(url))) {
      const hd = (init && init.headers) || {}, b = String((init && init.body) || "");
      window.__nwz.push({ url: String(url), ct: hd["Content-Type"] || "", admin: hd["X-Kaskad-Admin"] || "", sid: /^[0-9a-z-]{8,}\\n./.test(b) });
    }
    return real.apply(this, arguments);
  };
  return true;
})()`);
await until(`!!document.querySelector("[data-k=ex-node-go]") && !!document.querySelector("[data-k=ex-noserver]")`);

// 0. порядок этапа (владелец 12.11): карточка ноды с главной кнопкой → хостинги → «Уже есть ключ или подписка?» строкой,
// поле ключа свёрнуто; нажатие строки его раскрывает
const layout = await js(`(() => {
  const q = (k) => document.querySelector("[data-k=" + k + "]"), area = document.querySelector(".ux-ei textarea");
  const before = (a, b) => !!(a && b && (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING));
  const go = q("ex-node-go"), tg = q("ex-keys-t"), body = q("ex-keys-b");
  return { order: before(q("ex-node"), q("ex-noserver")) && before(q("ex-noserver"), q("ex-keys")), goInCard: !!(go && go.closest("[data-k=ex-node]")),
    primary: !!go && go.classList.contains("ga-btn--primary"), title: (q("ex-node").querySelector(".qs-card__title") || {}).textContent || "",
    keysT: tg ? tg.textContent.trim() : "", aria: tg ? tg.getAttribute("aria-expanded") : "", closed: !!body && body.hidden && !!area && !area.offsetParent,
    oldRow: !!document.querySelector(".qs-row[data-k=ex-node]") };
})()`);
await js(`(() => { document.querySelector("[data-k=ex-keys-t]").click(); return true; })()`);
await sleep(250);
layout.expand = await js(`(() => { const a = document.querySelector(".ux-ei textarea"), tg = document.querySelector("[data-k=ex-keys-t]");
  return { shown: !!(a && a.offsetParent), aria: tg ? tg.getAttribute("aria-expanded") : "" }; })()`);

// 1. настоящее нажатие кнопки этапа
const button = await js(`(() => { const b = document.querySelector("[data-k=ex-node-go]"); b.focus(); b.click(); return b.textContent.replace(/\\s+/g, " ").trim(); })()`);
await until(`!!document.querySelector("[data-k=node-win] .gx-dlg")`);
await sleep(200);
const open = await js(`(() => { const d = document.querySelector("[data-k=node-win] .gx-dlg"), t = d && d.querySelector(".gx-sheet__title");
  return { dlg: !!d, title: t ? t.textContent.trim() : "", steps: d ? d.querySelectorAll(".gx-steps .gx-step").length : 0, inert: !!(document.getElementById("qs") || {}).inert }; })()`);
open.button = button;

// 2. Esc
await key("Escape", "Escape", 27);
await sleep(300);
const esc = await js(`(() => ({ dlg: !!document.querySelector("[data-k=node-win]"), inert: !!(document.getElementById("qs") || {}).inert,
  focus: (document.activeElement && document.activeElement.getAttribute("data-k")) || "" }))()`);

// 3. адрес → отпечаток → пароль → «Что ставим» (как сцена exits.nodewhat, но с настоящей кнопкой этапа)
await js(`(async () => {
  const w = (ms) => new Promise((ok) => setTimeout(ok, ms));
  const next = async (ms) => { const b = document.querySelector(".gx-dlg__foot .ga-btn--primary"); if (b && !b.disabled) b.click(); await w(ms); };
  document.querySelector("[data-k=ex-node-go]").click(); await w(250);
  const a = document.querySelector(".gx-dlg input"); a.value = "192.0.2.10"; a.dispatchEvent(new Event("input")); await w(100);
  await next(1500); await next(500);
  const pw = document.querySelector(".gx-dlg input[type=password]"); if (pw) { pw.value = "demo"; pw.dispatchEvent(new Event("input")); }
  await next(2600);
  return true;
})()`);
const password = await js(`window.__nwz[0] || { ct: "", admin: "", sid: false, url: "" }`);
const what = await js(`(() => { const d = document.querySelector("[data-k=node-win] .gx-dlg"); return !!d && !!d.querySelector(".gx-steps .gx-step:nth-child(3).is-on, .gx-steps .gx-step:nth-child(2).is-on") && !d.querySelector("input[type=password]"); })()`);
await js(`(() => { if (window.KaskadNodeAdd) window.KaskadNodeAdd.close(); return true; })()`);
await sleep(200);

// 4. нода ставится / готова — строки нод мастера и «Дальше»
const foot = `(() => { const n = document.querySelector("[data-k=foot-next]"), h = document.querySelector(".qs-foot__hint");
  const r = document.querySelector(".ux-ei__item[data-id^='node:']");
  return { next: !!(n && n.disabled), hint: h ? h.textContent.replace(/\\s+/g, " ").trim() : "", row: r ? r.textContent.replace(/\\s+/g, " ").trim() : "" }; })()`;
await js(`Promise.resolve(window.KaskadDev.run("exits.noderun", { keep: true })).then(() => true)`);
await sleep(300);
const run = await js(foot);
await js(`Promise.resolve(window.KaskadDev.run("exits.nodedone", { keep: true })).then(() => true)`);
await sleep(300);
const done = await js(foot);
// строка ноды — в карточке ноды (список «Добавлено» над полем ключа)
done.inCard = await js(`!!document.querySelector("[data-k=ex-node] .ux-ei__list .ux-ei__item[data-id^='node:']") && !document.querySelector(".ux-ei .ux-ei__list")`);

// 4b. Н-99: отказ до установки — строка «отказ… · код» и «Проверить снова», «Дальше» не ждёт ноду; ссылка открывает окно
// на тот же адрес и сразу новую сессию (отпечаток)
await js(`Promise.resolve(window.KaskadDev.run("exits.noderefused", { keep: true })).then(() => true)`);
await sleep(300);
const refused = await js(foot);
refused.link = await js(`(() => { const a = document.querySelector(".ux-ei__item[data-id^='node:'] .ux-link"); return a ? a.textContent.trim() : ""; })()`);
await js(`(() => { const a = document.querySelector(".ux-ei__item[data-id^='node:'] .ux-link"); if (a) a.click(); return true; })()`);
await until(`!!document.querySelector("[data-k=node-win] .gx-dlg")`);
await until(`/SHA256:/.test((document.querySelector("[data-k=node-win] .gx-dlg") || {}).textContent || "")`, 8000).catch(() => false);
refused.win = await js(`(() => { const d = document.querySelector("[data-k=node-win] .gx-dlg"), i = d && d.querySelector("input");
  const all = d ? d.textContent + " " + (i ? i.value : "") : "";
  return { addr: all.indexOf("192.0.2.40") >= 0, fp: /SHA256:/.test(all) }; })()`);
await js(`(() => { if (window.KaskadNodeAdd) window.KaskadNodeAdd.close(); return true; })()`);
await sleep(200);

// 5. ключи уже добавлены (сцена exits.keys) — поле ключа раскрыто само
await js(`Promise.resolve(window.KaskadDev.run("exits.keys")).then(() => true)`);
await until(`!!document.querySelector("[data-k=ex-node] .ux-ei__item")`);
await sleep(300);
const keyed = await js(`(() => { const body = document.querySelector("[data-k=ex-keys-b]"), a = document.querySelector(".ux-ei textarea");
  return { open: !!body && !body.hidden && !!(a && a.offsetParent), aria: (document.querySelector("[data-k=ex-keys-t]") || { getAttribute: () => "" }).getAttribute("aria-expanded") }; })()`);

console.log(JSON.stringify({ errors, layout, open, esc, password, what, run, done, refused, keyed }));
process.exit(0);
