// k3_nodes_tree_check.mjs — NODE-W5: «Все выходы» — нода выхода деревом (как «Пользователи»), её название и теги, в
// настоящем Chrome на заглушке панели (dev-mock-nodes.js: ?nodes=1 — две ноды, готова одна; ?nodes=12 — двенадцать).
// Что проверяется (tests/test_node_w5_tree.py читает JSON из stdout):
//   tree    — по умолчанию свёрнута; раскрыта — линия от значка ноды, её выходы — обычные строки выходов с узлом дерева
//             (последний — углом), подложки у раскрытой ноды нет, сдвиг под имя; помнится после перезагрузки;
//             название и теги в строке;
//   twelve  — 12 нод свёрнуты; «Развернуть все / Свернуть все»; тегов 16 — список, у двух нод (3 тега) — кнопки;
//             фильтр по тегу; поиск по названию (найденные раскрыты, подсветка) и по тегу; «Ничего не найдено»;
//             переход к выходу свёрнутой ноды (?focus=) её раскрывает;
//   edit    — «⋯» ноды: «Переименовать», «Теги» и прежние действия; название и теги записаны (PATCH заглушки), отказ —
//             его словами в окне; название — в «Ключи и подписки» и в выборе выхода маршрута;
//   phone   — 390: строка ноды с названием, два тега и «+N», нижний лист с «Переименовать» и «Теги», поиск;
//   en      — EN: поле поиска, «Развернуть все», «Все теги», название ноды;
//   errors  — ошибки страницы.
// node tools/k3_nodes_tree_check.mjs <адрес статики панели> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3ndt-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_nodes_tree_check: время вышло"); process.exit(3); }, 240000).unref();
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
await view(1440, 900);
const SEC = 'section[data-page="exits"]';
async function open(qs, hash = "exits?tab=list", fresh = true) {
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(80);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1${qs}#${hash}` });
  await until(`!!window.KASKAD_MOCK && !!document.querySelector('${SEC}:not([hidden])')`, 20000);
  if (fresh) {
    await js(`(localStorage.removeItem("kaskad-exits-nodes-open"), localStorage.removeItem("kaskad-exits-filter"), true)`);
    await cdp("Page.reload"); await sleep(300);
    await until(`!!document.querySelector('${SEC}:not([hidden])')`, 20000);
  }
  await sleep(900);
}
// группы нод (по названию), их состояние
const NODES = `[...document.querySelectorAll('${SEC} .gx-xt__g.gx-xt--tree')]`;
const G = (name) => `${NODES}.find((g) => g.querySelector(':scope > .gx-xt__r .gx-xt__n').textContent === ${JSON.stringify(name)})`;
const names = () => js(`${NODES}.filter((g) => g.offsetHeight > 0).map((g) => g.querySelector(':scope > .gx-xt__r .gx-xt__n').textContent)`);
const openN = () => js(`${NODES}.filter((g) => g.classList.contains('is-open')).length`);
const typeQ = async (v) => { await js(`(() => { const q = document.querySelector('${SEC} input[data-keep="exq"]'); q.value = ${JSON.stringify(v)}; q.dispatchEvent(new Event('input')); return true; })()`); await sleep(500); };
const key = async (k, code) => { await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: k, code, windowsVirtualKeyCode: { Enter: 13, Escape: 27 }[k] }); await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: { Enter: 13, Escape: 27 }[k] }); await sleep(150); };
const menuOf = async (name) => {
  await js(`(() => { (${G(name)}).querySelector(':scope > .gx-xt__r .gx-menu-btn').click(); return true; })()`);
  await until(`!!document.querySelector('#layers .gx-menu')`, 3000);
  return js(`[...document.querySelectorAll('#layers .gx-menu__item')].map((b) => b.querySelector('span:not(.gi):not(.gx-menu__k)').textContent)`);
};
const pick = async (label) => { await js(`(() => { [...document.querySelectorAll('#layers .gx-menu__item')].find((b) => b.textContent.includes(${JSON.stringify(label)})).click(); return true; })()`); await sleep(300); };
const out = { errors };
// Н-105 (круг 14): у поля поиска одна рамка фокуса — у поля (:focus-within), у самого input контура нет
// (сначала клавиша — фокус «с клавиатуры», как у человека с Tab: тогда :focus-visible и у программного focus())
const ring = async () => { for (const type of ["keyDown", "keyUp"]) await cdp("Input.dispatchKeyEvent", { type, key: "Shift", code: "ShiftLeft", windowsVirtualKeyCode: 16 });
  return js(`(() => { const q = document.querySelector('${SEC} input[data-keep="exq"]'); q.focus();
  const r = { fv: q.matches(':focus-visible'), input: getComputedStyle(q).outlineStyle, field: q.parentElement.className.split(' ')[0], within: q.parentElement.matches(':focus-within') };
  q.blur(); return r; })()`); };

// ── дерево: две ноды, готова одна ──
await open("&lang=ru&nodes=1");
{
  const r = { closed: [await js(`${NODES}.length`), await openN()] };
  await js(`(() => { (${G("Хельсинки · основная")}).querySelector(':scope > .gx-xt__r > .gx-xt__x').click(); return true; })()`);
  await sleep(400);
  r.open = await js(`(() => {
    const g = ${G("Хельсинки · основная")}, row = g.querySelector(':scope > .gx-xt__r'), up = row.querySelector('.gx-xt__tr--u');
    const kids = [...g.querySelectorAll(':scope > .gx-xt__sub > .gx-xt__g')];
    const plain = document.querySelector('${SEC} .gx-xt__list .gx-xt__g.kk-exit:not(.gx-xt--tree):not(.gx-xt__sub .gx-xt__g) > .gx-xt__r');
    const cls = (r) => [...r.children].map((c) => c.className.replace(/\\s*kk-exst--\\w+/, '')).join('|');
    const ic = row.querySelector('.gx-xt__dev').getBoundingClientRect(), ln = up.getBoundingClientRect();
    return { isOpen: g.classList.contains('is-open'), up: getComputedStyle(up).display, exits: kids.length,
      branches: kids.map((k) => { const d = k.querySelector(':scope > .gx-xt__r .gx-xt__tr--d'); return d && getComputedStyle(d).display === 'block' ? (d.classList.contains('gx-xt__tr--end') ? 'end' : 'mid') : 'none'; }),
      sameRow: !!plain && cls(plain) === cls(kids[0].querySelector(':scope > .gx-xt__r')),
      noTint: getComputedStyle(g).backgroundColor === 'rgba(0, 0, 0, 0)',
      indent: parseFloat(getComputedStyle(kids[0].querySelector(':scope > .gx-xt__r > .gx-xt__x')).paddingLeft),
      lineX: ln.left + ln.width / 2, iconX: ic.left + ic.width / 2 };
  })()`);
  await open("&lang=ru&nodes=1", "exits?tab=list", false);                 // перезагрузка: раскрытая — раскрыта
  r.reload = await js(`(${G("Хельсинки · основная")}).classList.contains('is-open')`);
  r.name = await js(`(${G("Хельсинки · основная")}).querySelector(':scope > .gx-xt__r .gx-xt__n').textContent`);
  r.tags = await js(`[...(${G("Хельсинки · основная")}).querySelectorAll(':scope > .gx-xt__r .kk-ndtags [data-si]')].map((c) => c.getAttribute('data-full'))`);
  out.tree = r;
}
const tagTwo = await js(`document.querySelector('${SEC} .kk-ex__tagsel') ? 'select' : ([...document.querySelectorAll('${SEC} .kk-ex__fbar .gx-seg')].length === 3 ? 'seg' : 'none')`);
const noFoldFor2 = await js(`!document.querySelector('${SEC} .kk-ex__fold')`);

// ── двенадцать нод ──
await open("&lang=ru&nodes=12");
{
  const w = { nodes: await js(`${NODES}.length`), openAtStart: await openN(), tagTwo, noFoldFor2 };
  const fold = () => js(`document.querySelector('${SEC} .kk-ex__fold').textContent.trim()`);
  const click = async () => { await js(`(document.querySelector('${SEC} .kk-ex__fold').click(), true)`); await sleep(600); };
  w.fold = [await fold()]; await click(); w.fold.push(await fold(), await openN()); await click(); w.fold.push(await fold(), await openN());
  w.tagCtl = await js(`document.querySelector('${SEC} .kk-ex__tagsel') ? 'select' : 'seg'`);
  await js(`(() => { const s = document.querySelector('${SEC} .kk-ex__tagsel'); s.value = 'резерв'; s.dispatchEvent(new Event('change')); return true; })()`); await sleep(600);
  w.byTag = await names();
  await js(`(() => { const s = document.querySelector('${SEC} .kk-ex__tagsel'); s.value = ''; s.dispatchEvent(new Event('change')); return true; })()`); await sleep(600);
  await typeQ("хельс");
  w.search = { nodes: await names(), open: await openN(), mark: await js(`!!(${G("Хельсинки · основная")}).querySelector(':scope > .gx-xt__r .gx-xt__n mark.gx-hit')`) };
  await typeQ("игры");
  w.searchTag = { nodes: await names(), open: await openN() };
  await typeQ("нет такого");
  w.nothing = await js(`(document.querySelector('${SEC} .gx-xt__empty') || {}).textContent.includes('Ничего не найдено') ? 'Ничего не найдено' : ''`);
  await typeQ("");
  // переход к выходу свёрнутой ноды (поиск по панели, ?focus=): нода раскрывается, строка выхода видна
  const eid = await js(`(${G("Варшава")}).querySelector(':scope > .gx-xt__sub > .gx-xt__g').getAttribute('data-eid')`);
  w.focusShut = await js(`(${G("Варшава")}).classList.contains('is-open')`);
  await js(`(location.hash = '#exits?tab=list&focus=' + ${JSON.stringify(eid)}, true)`);
  await until(`(${G("Варшава")}).classList.contains('is-open')`, 8000);
  w.focus = await js(`(() => { const r = document.querySelector('${SEC} [data-hold-row="exit:${eid}"] > .gx-xt__r'); return !!r && r.offsetHeight > 0; })()`);
  w.ring = await ring();
  out.twelve = w;
}

// ── название и теги: «⋯» ноды, запись, где видно ──
{
  const e = { menu: await menuOf("Стокгольм") };
  await pick("Переименовать");
  await until(`!!document.querySelector('#layers .kk-rn__in')`, 3000);
  await js(`(() => { const i = document.querySelector('#layers .kk-rn__in'); i.value = 'Стокгольм · запас'; i.dispatchEvent(new Event('input')); i.focus(); return true; })()`);
  await key("Enter", "Enter");
  await until(`!!${G("Стокгольм · запас")}`, 8000);
  e.renamed = "Стокгольм · запас";
  await menuOf("Стокгольм · запас");
  await pick("Теги");
  const tagsIn = `[...document.querySelectorAll('#layers .gx-field input')].pop()`;
  const save = `[...document.querySelectorAll('#layers button')].find((b) => b.textContent.trim() === 'Сохранить')`;
  await until(`!!${tagsIn}`, 3000);
  await js(`(() => { const i = ${tagsIn}; i.value = 'SE, тест'; i.dispatchEvent(new Event('input')); ${save}.click(); return true; })()`);
  await until(`!document.querySelector('#layers .gx-field input') && [...(${G("Стокгольм · запас")}).querySelectorAll(':scope > .gx-xt__r .kk-ndtags [data-si]')].map((c) => c.getAttribute('data-full')).join() === 'SE,тест'`, 8000);
  e.tagged = await js(`[...(${G("Стокгольм · запас")}).querySelectorAll(':scope > .gx-xt__r .kk-ndtags [data-si]')].map((c) => c.getAttribute('data-full'))`);
  await menuOf("Стокгольм · запас");
  await pick("Теги");
  await until(`!!${tagsIn}`, 3000);
  await js(`(() => { const i = ${tagsIn}; i.value = '1,2,3,4,5,6'; ${save}.click(); return true; })()`);
  await until(`[...document.querySelectorAll('#layers *')].some((x) => /Тегов у ноды/.test(x.textContent))`, 5000);
  e.refused = await js(`[...document.querySelectorAll('#layers .gx-al *, #layers [role="alert"] *')].map((x) => x.textContent.trim()).find((s) => /^Тегов у ноды/.test(s)) || ''`);
  await key("Escape", "Escape"); await sleep(300);
  await js(`(location.hash = '#exits?tab=keys', true)`);
  await until(`[...document.querySelectorAll('${SEC} .ux-ei__t')].some((x) => x.textContent.includes('Стокгольм · запас'))`, 8000);
  e.keys = await js(`(() => { const t = [...document.querySelectorAll('${SEC} .ux-ei__t')].find((x) => x.textContent.includes('Стокгольм · запас')); return [t.querySelector('b').textContent, t.querySelector('.gx-mono').textContent].join(' · '); })()`);
  await js(`(location.hash = '#exits?tab=default', true)`); await sleep(1200);
  e.route = await js(`[...document.querySelectorAll('${SEC} select option')].map((o) => o.textContent).find((s) => s.includes('Стокгольм · запас')) || ''`);
  // Н-109: «Удалить ноду» — название в заголовке, адрес строкой под ним (настоящий openDialog)
  await js(`(location.hash = '#exits?tab=list', true)`);
  await until(`!!${G("Стокгольм · запас")}`, 8000);
  await menuOf("Стокгольм · запас");
  await pick("Удалить ноду");
  await until(`!!document.querySelector('#layers .gx-dlg .gx-dlg__title')`, 3000);
  e.del = await js(`(() => { const b = document.querySelector('#layers .gx-dlg'), s = b.querySelector('.gx-sheet__sub'), r = s && s.getBoundingClientRect();
    return [b.querySelector('.gx-dlg__title').textContent, s ? s.textContent : null, !!r && r.height > 0 && r.top >= b.querySelector('.gx-dlg__title').getBoundingClientRect().bottom - 1]; })()`);
  await key("Escape", "Escape"); await sleep(300);
  out.edit = e;
}

// ── телефон ──
await view(390, 844);
await open("&lang=ru&nodes=12");
{
  const ROW = `[...document.querySelectorAll('.gx-mrow')].find((x) => (x.querySelector('.gx-mrow__t') || x).textContent.trim().startsWith('Хельсинки · основная'))`;
  await until(`!!${ROW}`, 8000);
  const p = await js(`(() => { const r = ${ROW}; return { title: r.querySelector('.gx-mrow__t').textContent.trim(), chips: [...r.querySelectorAll('.kk-exm2 .kk-exip')].map((c) => c.textContent),
    more: (r.querySelector('.kk-exm2 .gx-xt__more') || {}).textContent || '' }; })()`);
  await js(`(${ROW}.click(), true)`); await sleep(700);
  p.sheetBtns = await js(`[...document.querySelectorAll('#layers .ga-btn')].map((b) => b.textContent.trim()).filter((s) => s && !/^(Закрыть|×)$/.test(s))`);
  await key("Escape", "Escape"); await sleep(400);
  await js(`(() => { const q = document.querySelector('input[data-keep="exq"]'); q.value = 'хельс'; q.dispatchEvent(new Event('input')); return true; })()`); await sleep(700);
  p.search = await js(`[...document.querySelectorAll('.gx-mrow')].filter((x) => /^Хельсинки · /.test(((x.querySelector('.gx-mrow__t') || x).textContent || '').trim())).length`);
  p.ring = await ring();
  // другие части на телефоне: поле поиска — только у «Список», и никакого «null» текстом (append(… : null) так пишет)
  p.parts = {};
  for (const tab of ["keys", "default", "ru"]) {
    await js(`(location.hash = '#exits?tab=${tab}', true)`); await sleep(1200);
    p.parts[tab] = await js(`(() => { const s = document.querySelector('${SEC}'), w = document.createTreeWalker(s, NodeFilter.SHOW_TEXT); let n, nul = 0;
      while ((n = w.nextNode())) if (n.nodeValue.trim() === 'null') nul += 1; return { nul, search: !!s.querySelector('input[data-keep="exq"]') }; })()`);
  }
  out.phone = p;
}

// ── EN ──
await view(1440, 900);
await open("&lang=en&nodes=12");
out.en = await js(`[document.querySelector('${SEC} input[data-keep="exq"]').placeholder, document.querySelector('${SEC} .kk-ex__fold').textContent.trim(),
  document.querySelector('${SEC} .kk-ex__tagsel').options[0].textContent, ${NODES}[0].querySelector(':scope > .gx-xt__r .gx-xt__n').textContent]`);

console.log(JSON.stringify(out));
process.exit(0);
