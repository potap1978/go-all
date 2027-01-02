// k3_lang_switch_check.mjs — Н-89: смена языка RU → EN (перезагрузка страницы, как после POST /api/lang) — «Обзор» без
// сырых ключей ovb.* в настоящем Chrome на заглушке панели. Гонка стенда воспроизводится нарочно: сервер теста отдаёт
// i18n-en.js с задержкой, а страница шлёт себе resize, пока идёт boot() (окно браузера в момент загрузки меняет размер —
// полоса прокрутки, панель разработчика): раньше resize рисовал «Обзор» до словаря EN, часть ovb вливала свой словарь, а
// словарь ядра EN потом его затирал.
// Что выводит (tests/test_n89_lang_switch.py читает JSON из stdout):
//   ru     — первая загрузка по-русски: сырые ключи ovb.* в тексте страницы;
//   en     — RUNS загрузок по-английски: сырые ключи ovb.*, язык страницы, раздел на экране, текст «Обзора» не пуст;
//   errors — ошибки страницы.
// node tools/k3_lang_switch_check.mjs <адрес статики панели> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3], RUNS = 4;
const prof = mkdtempSync(join(tmpdir(), "k3lng-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_lang_switch_check: время вышло"); process.exit(3); }, 150000).unref();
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
async function until(expr, ms = 20000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* грузится */ } await sleep(120); } throw new Error("не дождался: " + expr); }
await cdp("Runtime.enable");
await cdp("Page.enable");
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
// resize, пока страница грузится (2,5 с с начала документа) — как смена размера окна в момент загрузки
await cdp("Page.addScriptToEvaluateOnNewDocument", { source:
  "(() => { let n = 0; const iv = setInterval(() => { window.dispatchEvent(new Event('resize')); if (++n > 50) clearInterval(iv); }, 50); })();" });
const SEC = 'section[data-page="overview"]';
const RAW = String.raw`(document.body.innerText.match(/\bovb\.[A-Za-z][\w.]*/g) || [])`;
async function open(lang) {
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(80);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1&lang=${lang}#overview` });
  await until(`!!window.KASKAD_MOCK && !!document.querySelector('${SEC}:not([hidden]) .kb')`);
  await sleep(2500);                                              // часть ovb дорисовалась (сводка, здоровье)
  return { raw: await js(RAW), lang: await js("document.documentElement.lang"),
    page: await js("location.hash"), text: await js(`(document.querySelector('${SEC} .kb') || {}).innerText || ""`) };
}
const out = { errors };
const ru = await open("ru");
out.ru = { raw: ru.raw, lang: ru.lang };
out.en = [];
for (let i = 0; i < RUNS; i++) {
  const r = await open("en");
  out.en.push({ raw: r.raw.slice(0, 40), n: r.raw.length, lang: r.lang, page: r.page, filled: r.text.trim().length > 20 });
}
console.log(JSON.stringify(out));
process.exit(0);
