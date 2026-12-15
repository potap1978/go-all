// k3_egnames_check.mjs — имена выходов в таблице уровней «Выходы › Группы» в настоящем Chrome на заглушке панели
// (владелец 14.11, 3.3.7.22 на 4K: «K3_FI_itgar_3_1 · AmneziaWG …» срезано, таблица 850 px из 2000, уменьшение масштаба
// браузера и «A A A» места не прибавляли; tests/panel/test_groups_names_chrome.py читает JSON из stdout).
// Сцена ?ge=long — длинные имена (слово без пробелов, кириллица со значками и флагом, ~100 знаков). На каждой ширине:
//   rows   — по строке выхода: ширина имени одной строкой (natural), срезано ли (cut: шире или ниже своей ячейки),
//            строк текста, есть ли подсказка (title); «Нода» — срезана ли;
//   col    — ширина колонки «Выход» (от начала имени до начала «Ноды» без зазора), rem — размер rem;
//   table  — ширина таблицы (шапка колонок), avail — ширина блока «Уровни» (места у таблицы);
//   need   — колонка «Выход», в которую входят все имена, типы под ними и подпись шапки одной строкой.
// Виды: 3840, 3840 при масштабе 80 % (4800 × 0,8), 2560, 1920 (тёмная, EN, без стрима), 1440, 1600 и 1600 с «A»,
// 1280, 1280 при 80 %,
// 1280 с «A» (мелкий текст), 1100 (узкая часть: уровни карточками, шапки колонок нет); 390 — «Внутренние группы»
// (у телефона части «Группы» нет); ge=1 на 2560 (короткие имена: таблица без дыр), «Внутренние группы» (rug=tier).
// node tools/k3_egnames_check.mjs <адрес статики панели> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3egn-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_egnames_check: время вышло"); process.exit(3); }, 240000).unref();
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

// открыть раздел: тема, стрим и размер текста — в localStorage до загрузки; карточка первой группы раскрыта
async function open(o) {
  await cdp("Emulation.setDeviceMetricsOverride", { width: o.w, height: o.h || 1100, deviceScaleFactor: o.dpr || 1, mobile: o.w < 768 });
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1` }); await sleep(150);
  await js(`localStorage.clear(); localStorage.setItem("kaskad-appearance-v1", JSON.stringify({ v: 3, theme: "${o.theme || "light"}" }));
    ${o.stream === false ? "" : 'localStorage.setItem("kaskad.stream", "1");'} ${o.fs ? `localStorage.setItem("kaskad-font", "${o.fs}");` : ""} true`);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1&lang=${o.lang || "ru"}&${o.q || "ge=long"}#${o.hash || "exits?tab=groups"}` });
  await until(`!!window.KASKAD_MOCK && !!window.KaskadPanel && !!document.querySelector('.kk-eg-tog')`, 20000);
  await js(`(async () => { const t = document.querySelector('.kk-eg-tog[aria-expanded="false"]'); if (t) t.click();
    for (let i = 0; i < 60 && !document.querySelector('.ko-blk .kk-eg-exit'); i++) await new Promise((r) => setTimeout(r, 100));
    document.querySelector('.ko-blk').scrollIntoView({ block: 'start' }); return true; })()`);
  await sleep(900);                                        // шрифты, замер в следующем кадре
}
const MEASURE = `(() => {
  const blk = document.querySelector('.ko-blk'), R = (e) => e.getBoundingClientRect();
  const one = (e) => { if (!e) return 0; const cs = getComputedStyle(e), s = document.createElement('span');
    s.style.cssText = 'position:absolute;left:-9999px;top:0;visibility:hidden;white-space:nowrap;font:' + cs.font + ';letter-spacing:' + cs.letterSpacing;
    s.textContent = e.textContent; document.body.append(s); const w = R(s).width; s.remove(); return w; };
  const cut = (e) => e.scrollWidth > e.clientWidth + 0.5 || e.scrollHeight > e.clientHeight + 0.5;
  const ch = [...blk.children].find((x) => x.classList.contains('ko-ch'));
  const shown = (e) => !!e && e.getClientRects().length > 0;
  const rows = [...blk.querySelectorAll('.kk-eg-exit')].filter(shown).map((r) => {
    const n = r.querySelector(':scope > .kk-eg-exit__n'), b = n.querySelector(':scope > b'), d = n.querySelector(':scope > .gx-desc'), nd = r.querySelector(':scope > .ko-node');
    const lh = parseFloat(getComputedStyle(b).lineHeight) || 20;
    return { text: b.textContent, title: b.title || '', natural: Math.round(one(b)), desc: d && !r.classList.contains('is-dirty') ? Math.round(one(d)) : 0,
      cut: cut(b), lines: Math.round(R(b).height / lh), nodeCut: shown(nd) && !nd.children.length && cut(nd), nodeTitle: shown(nd) ? nd.title || '' : '',
      col: shown(nd) ? Math.round(R(nd).left - R(n).left - 8) : Math.round(R(n).width) };
  });
  const head = ch && shown(ch) ? Math.round(one(ch.children[1])) : 0;
  const need = Math.max(head, ...rows.map((r) => Math.max(r.natural, r.desc)));
  return { avail: Math.round(R(blk).width), table: ch && shown(ch) ? Math.round(R(ch).width) : null, rem: parseFloat(getComputedStyle(document.documentElement).fontSize),
    col: rows.length ? rows[0].col : 0, need, rows, hscroll: document.documentElement.scrollWidth > innerWidth + 1 };
})()`;
const VIEWS = [
  ["w3840", { w: 3840 }], ["w3840z80", { w: 4800, dpr: 0.8 }], ["w2560", { w: 2560 }],
  ["w1920dark", { w: 1920, theme: "dark", lang: "en", stream: false }], ["w1440", { w: 1440 }],
  ["w1600", { w: 1600 }], ["w1600s", { w: 1600, fs: "s" }],
  ["w1280", { w: 1280 }], ["w1280z80", { w: 1600, dpr: 0.8 }], ["w1280s", { w: 1280, fs: "s" }],
  ["w1100", { w: 1100 }], ["w390", { w: 390, h: 844, q: "rug=tier", hash: "exits?tab=ru" }],
  ["ge1", { w: 2560, q: "ge=1" }], ["ru", { w: 2560, q: "rug=tier", hash: "exits?tab=ru" }]];
const out = {};
for (const [name, o] of VIEWS) { try { await open(o); out[name] = await js(MEASURE); } catch (e) { throw new Error(name + ": " + e.message); } }
// 3.4, ge=1: запас ширины у «Ноды». Показ IPv6 не сдвигает действия от правого края.
// col — ширина колонки, need — самая широкая ячейка.
await open({ w: 2560, q: "ge=1" });
out.reveal = await js(`(async () => {
  const w = (ms) => new Promise((ok) => setTimeout(ok, ms)), blk = document.querySelector('.ko-blk'), R = (e) => e.getBoundingClientRect();
  const ch = [...blk.children].find((x) => x.classList.contains('ko-ch'));
  const tw = (e) => { const g = document.createRange(); g.selectNodeContents(e); return R(g).width; };
  const look = () => { const cells = [...blk.querySelectorAll('.kk-eg-exit > .ko-node')].filter((x) => x.getClientRects().length);
    const row = blk.querySelector('.kk-eg-exit');
    return { actions: Math.round(R(ch.children[3]).left), rightGap: Math.round(R(blk).right - R(row).right),
      col: Math.round(R(ch.children[3]).left - R(ch.children[2]).left - 8), need: Math.round(Math.max(tw(ch.children[2]), ...cells.map(tw))) }; };
  const row = [...blk.querySelectorAll('.kk-eg-exit')].find((r) => /Франкфурт/.test(r.textContent)), nd = row.querySelector(':scope > .ko-node');
  const before = look(); nd.querySelector('.ks-eye').click(); await w(500);
  const shown = Object.assign(look(), { cell: Math.round(R(nd).width), text: Math.round(tw(nd)), value: (nd.querySelector('.ks-sv__v') || {}).textContent || '' });
  nd.querySelector('.ks-eye').click(); await w(500);
  return { before, shown, after: look() }; })()`);
out.errs = errs;
// stdout — канал процесса unittest. Дожидаемся записи всего JSON, в том числе при размере больше буфера.
process.stdout.write(JSON.stringify(out) + "\n", () => process.exit(0));
