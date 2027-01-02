// k3_node_primary_check.mjs — владелец 12.11: нода выхода — первый путь, ключ или подписка — второй. Панель на заглушке
// (index.html?mock=1) в настоящем Chrome; tests/panel/test_node_primary.py читает JSON последней строкой:
//   keys   — «Выходы › Ключи и подписки» (1440): «Ноды выхода» выше поля ключа, «Добавить ноду выхода» — главной кнопкой;
//   list   — «Все выходы» (1440): в полосе над таблицей первой — главная «Добавить ноду выхода», рядом — «Добавить ключ»
//            второстепенной;
//   empty  — пул пуст (?empty=1, 1440 и 390): в заглушке первой — главная «Добавить ноду выхода», за ней «Добавить ключ»;
//   phone  — 390, «Ключи и подписки»: первая строка списка действий — «Добавить ноду выхода»;
//   plus   — 390: зелёный «+» шапки «Выходов» открывает окно «Добавить ноду выхода»;
//   errors — ошибки страницы.
// node tools/k3_node_primary_check.mjs <адрес статики панели> <chrome> [ru|en]
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3], LANG = process.argv[4] || "ru";
const prof = mkdtempSync(join(tmpdir(), "k3npc-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic", "--remote-debugging-port=0",
  "--user-data-dir=" + prof, "--no-first-run", "--hide-scrollbars", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_node_primary_check: время вышло"); process.exit(3); }, 180000).unref();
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
let seq = 0; const wait = new Map(), errors = [];
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errors.push(String((m.params.exceptionDetails.exception && m.params.exceptionDetails.exception.description) || m.params.exceptionDetails.text).slice(0, 300));
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push(m.params.args.map((a) => a.value || a.description).join(" ").slice(0, 300));
});
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* грузится */ } await sleep(120); } throw new Error("не дождался: " + expr); }
await cdp("Runtime.enable");
const view = (w, h) => cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: w < 600 });
const SEC = 'section[data-page="exits"]';
async function open(qs, tab, w = 1440, ready = "") {
  await view(w, w < 600 ? 844 : 900);
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(80);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1&lang=${LANG}${qs}#exits?tab=${tab}` });
  await until(`!!window.KASKAD_MOCK && !!document.querySelector('${SEC}:not([hidden])')`, 20000);
  if (ready) await until(ready, 15000);
  await sleep(500);
}
// видимые кнопки: [вид (primary | tertiary | …), подпись]
const BTNS = (sel) => `[...document.querySelectorAll(${JSON.stringify(sel)})].filter((b) => b.offsetParent).map((b) => [((b.className.match(/ga-btn--(primary|tertiary|ghost|secondary|dsoft)/) || [])[1] || ""), b.textContent.replace(/\\s+/g, " ").trim()])`;

// keys: «Ноды выхода» (её главная кнопка) — до поля ключа (.ux-ei)
await open("", "keys", 1440, `!!document.querySelector('${SEC} .ux-ei') && [...document.querySelectorAll('${SEC} .ga-btn--primary')].some((b) => b.offsetParent)`);
const keys = await js(`(() => {
  const sec = document.querySelector('${SEC}'), field = sec.querySelector('.ux-ei');
  const nodeBtn = [...sec.querySelectorAll('.ga-btn')].find((b) => b.offsetParent && b.textContent.trim() === window.KaskadPanel.t('nd.add'));
  return { btns: ${BTNS(SEC + " .ga-btn")}.filter((x, i, a) => i < 2), nodeFirst: !!nodeBtn && !!(nodeBtn.compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING),
    nodeKind: nodeBtn ? ((nodeBtn.className.match(/ga-btn--(\\w+)/) || [])[1] || "") : "" };
})()`);

// list: полоса над таблицей
await open("", "list", 1440, `!!document.querySelector('${SEC} .kk-ex__end .ga-btn')`);
const list = await js(`(${BTNS(SEC + " .kk-ex__end > .ga-btn")})`);

// empty: заглушка пустого пула (1440 и 390)
await open("&empty=1", "list", 1440, `!!document.querySelector('${SEC} .gx-xt__empty .ga-btn')`);
const empty = await js(`(${BTNS(SEC + " .gx-xt__empty .ga-btn")})`);
await open("&empty=1", "list", 390, `[...document.querySelectorAll('${SEC} .ga-btn')].some((b) => b.offsetParent && b.closest('.gx-empty, [class*=empty]'))`);
const emptyPhone = await js(`(${BTNS(SEC + " [class*=empty] .ga-btn")})`);

// phone: «Ключи и подписки» — строки действий
await open("", "keys", 390, `!!document.querySelector('${SEC} .gx-mrow--nav')`);
const phone = await js(`[...document.querySelectorAll('${SEC} .gx-mrow--nav')].filter((r) => r.offsetParent).map((r) => r.textContent.replace(/\\s+/g, " ").trim())`);

// plus: 390, «Все выходы» — зелёный «+» шапки открывает окно ноды (заголовок окна)
await open("", "list", 390, `!!document.querySelector('.kk-mhead__act')`);
const plus = { aria: await js(`(document.querySelector('.kk-mhead__act') || { getAttribute: () => "" }).getAttribute('aria-label') || ""`) };
await js(`(() => { document.querySelector('.kk-mhead__act').click(); return true; })()`);
await until(`!!document.querySelector('.gx-dlg .gx-sheet__title')`, 15000).catch(() => null);
plus.win = await js(`((document.querySelector('.gx-dlg .gx-sheet__title') || {}).textContent || "").trim()`);

console.log(JSON.stringify({ keys, list, empty, emptyPhone, phone, plus, errors }));
process.exit(0);
