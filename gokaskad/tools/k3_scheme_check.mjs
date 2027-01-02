// k3_scheme_check.mjs — «Схема» в настоящем Chrome на заглушке панели (FIND-scheme 14.11; tests/panel/test_scheme_chrome.py
// читает JSON из stdout). Сцены заглушки: ?sg=1 — вторая зарубежная группа «Стриминг» (устройство «l2tp-g3» и «Папа»
// ведутся в неё), sg=dead — её выход не работает; rug=last — внутренняя группа на последнем шаге.
//   groups  — 1440×900: карточка группы (F1), строки пула — только выходы «Основной», строки группы — её (F2), уровни
//             пула со «сейчас» (LV3, LV9), линия маршрута к карточке группы, сырых ключей graph.* нет, масштаб первого
//             вида (LV4), подписи линий не лежат на карточках (LV6);
//   labels  — 1440×900 и 1920×1080: подписи пучков (маршрут, правила, «Сайты России») на своём месте между колонками,
//             не на карточках и не друг на друге, единицы не рвутся (LV6, проверка 14.11);
//   insp    — карточка справа переживает перечитывание схемы: прокрутка и фокус на месте (S2);
//   repin   — сборщик переставил устройство (только pins.json, событие state «pins»): строки пула меняются без
//             перезагрузки (F3, LV11);
//   quiet   — у работающего выхода последняя проверка без ответа: жёлтая метка «нет ответа n из m» (LV7);
//   dead    — sg=dead: линия отказа группы к «Блоку», в карточке группы 0 живых (F1 G4);
//   kpi     — rug=last: в KPI «внутренние: n из m» (LV13);
//   phone   — 390×844: список путей — две строки, имя группы не срезано (LV10).
// node tools/k3_scheme_check.mjs <адрес статики панели> <chrome>
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3scheme-"));
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--disable-background-networking", "--disable-sync", "--disable-component-update", "--disable-extensions",
  "--host-resolver-rules=MAP * ~NOTFOUND,EXCLUDE localhost,EXCLUDE 127.0.0.1", "--proxy-server=http://127.0.0.1:1",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_scheme_check: время вышло"); process.exit(3); }, 240000).unref();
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
let seq = 0; const wait = new Map();
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); } });
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* грузится */ } await sleep(120); } throw new Error("не дождался: " + expr); }
async function size(w, h) { await cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: w < 768 }); }
async function open(qs, hash, ready) {
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(80);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1${qs || ""}#${hash}` });
  await until(`!!window.KASKAD_MOCK && !!window.KaskadPanel`, 20000);
  await until(ready, 20000);
  await sleep(1500);                                   // раскладка, подписи линий (scheduleEdges) и первое живое событие
}
const POOL = `!!document.querySelector('.kg-nd[data-id="pool"]')`;
const MEMS = (sel) => `[...document.querySelectorAll('${sel} .kg-nd__mem[data-exit]')].map((m) => m.dataset.exit)`;
const out = {};

await size(1440, 900);
await open("&sg=1", "scheme", POOL);
out.groups = await js(`(() => {
  const pol = KASKAD_MOCK.db().policy, ex = (g) => [].concat(...g.tiers.map((t) => t.exits));
  const main = pol.groups.find((g) => g.id === "main"), sg = pol.groups.find((g) => g.id === "g-5f1a2b");
  const card = document.querySelector('.kg-nd--group[data-id="group:g-5f1a2b"]');
  const lv = [...document.querySelectorAll('.kg-nd[data-id="pool"] .kg-nd__lvl')].map((x) => ({ text: x.textContent, cur: x.classList.contains('is-cur') }));
  const m = /scale\\(([0-9.]+)\\)/.exec(document.querySelector('.kg-world').style.transform);
  const R = (e) => e.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  const cards = [...document.querySelectorAll('.kg-nd')].map((n) => ({ id: n.dataset.id, r: R(n) }));
  const labs = [...document.querySelectorAll('.kg-elab')].filter((l) => !l.hidden && !l.classList.contains('is-nospot'));
  const over = [];
  labs.forEach((l) => { const r = R(l); cards.forEach((c) => { if (hit(r, c.r)) over.push(l.dataset.k + ' = ' + l.textContent + ' @ ' + c.id); }); });
  const nospot = [...document.querySelectorAll('.kg-elab.is-nospot')].filter((l) => !l.hidden).map((l) => l.dataset.k + ' = ' + l.textContent);
  return { card: !!card, cardName: card ? card.querySelector('.kg-nd__name').textContent : null,
    pool: ${MEMS('.kg-nd[data-id="pool"]')}, group: ${MEMS('.kg-nd--group[data-id="group:g-5f1a2b"]')},
    mainExits: ex(main).filter((id) => document.querySelector('.kg-nd[data-id="exit:' + id + '"]')), sgExits: ex(sg),
    lv, route: !!document.querySelector('g[data-k$=":group:g-5f1a2b"][data-k^="route:"]'),
    member: !!document.querySelector('g[data-k="member:e-0f0f0f0f0f"]'),
    raw: (document.querySelector('.kg').innerText.match(/\\bgraph\\.[a-z][\\w.]*/g) || []).slice(0, 5),
    zoom: m ? Number(m[1]) : null, labels: labs.length, over, nospot };
})()`);

// repin: устройство с выходом «Вена» — к «Хельсинки»; пул перечитан по событию state «pins»
out.repin = await js(`(async () => {
  const doc = await (await KASKAD_MOCK.fetch('/api/scheme')).json();
  const devs = [].concat(...doc.nodes.filter((n) => n.type === 'user').map((n) => n.data.devices));
  const d = devs.find((x) => x.now && x.now.exit === 'e-41a19b9cbe' && !x.now.balancer);
  if (!d) return { err: 'no device on Vienna' };
  const row = () => (document.querySelector('.kg-nd[data-id="pool"] .kg-nd__mem[data-exit="e-7c2d8e0f13"]') || {}).textContent || '';
  const before = row(), t0 = Date.now();
  KASKAD_MOCK.repin(d.id, 'e-7c2d8e0f13');
  while (Date.now() - t0 < 8000 && row() === before) await new Promise((r) => setTimeout(r, 100));
  return { did: d.id, before, after: row(), ms: Date.now() - t0 };
})()`);

// quiet: «Хельсинки» работает, последняя проверка без ответа
out.quiet = await js(`(async () => {
  KASKAD_MOCK.db().exits.find((e) => e.id === 'e-7c2d8e0f13').fails = 1;
  const chip = () => document.querySelector('.kg-nd[data-id="exit:e-7c2d8e0f13"] .kg-chip--warn');
  const t0 = Date.now();
  while (Date.now() - t0 < 12000 && !chip()) await new Promise((r) => setTimeout(r, 200));
  return { warn: chip() ? chip().textContent : null };
})()`);

// labels: заглушка по умолчанию на 1440×900 и 1920×1080 — каждая показанная подпись линии: ключ линии, текст, без места ли
// она (is-nospot: видна только при наведении), сколько в ней строк и на какие карточки она легла (LV6, проверка 14.11)
const LABELS = `(() => {
  const R = (e) => e.getBoundingClientRect();
  const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
  const cards = [...document.querySelectorAll('.kg-nd')].map((n) => ({ id: n.dataset.id, r: R(n) }));
  const labs = [...document.querySelectorAll('.kg-elab')].filter((l) => !l.hidden);
  const rows = labs.map((l) => ({ k: l.dataset.k || '', text: l.textContent, nospot: l.classList.contains('is-nospot'),
    over: cards.filter((c) => hit(R(l), c.r)).map((c) => c.id),
    broken: [...l.querySelectorAll('.kg-elab__w')].filter((w) => w.getClientRects().length > 1).map((w) => w.textContent) }));
  const ok = rows.filter((r) => !r.nospot), lover = [];
  ok.forEach((a, i) => ok.forEach((b, j) => { if (i < j && hit(R(labs[rows.indexOf(a)]), R(labs[rows.indexOf(b)]))) lover.push(a.k + ' x ' + b.k); }));
  return { shown: rows.length, rows, lover };
})()`;
out.labels = {};
for (const [w, hh] of [[1440, 900], [1920, 1080]]) {
  await size(w, hh);
  await open("", "scheme", POOL);
  await sleep(2500);                                   // живые цифры заглушки — подписи с цифрами, места им
  out.labels["v" + w] = await js(LABELS);
}
await size(1440, 900);

// insp: открыта карточка устройства, прокручена, у списка фокус; сборщик переставил другое устройство — схема
// перечитана, карточка та же: прокрутка и фокус на месте (S2, проверка 14.11)
await open("&sg=1", "scheme", POOL);
const dp = await js(`(() => { const e = document.querySelector('.kg-dv[data-dev]'); if (!e) return null; const r = e.getBoundingClientRect(); return [r.left + 30, r.top + r.height / 2, e.dataset.dev]; })()`);
if (dp) { for (const type of ["mousePressed", "mouseReleased"]) await cdp("Input.dispatchMouseEvent", { type, x: dp[0], y: dp[1], button: "left", clickCount: 1 }); await sleep(600); }
out.insp = !dp ? { err: "no device row" } : await js(`(async () => {
  const b0 = document.querySelector('.kg-insp__body'); if (!b0 || document.querySelector('.kg-insp').hidden) return { err: 'no card' };
  b0.scrollTop = 240; const want = b0.scrollTop; const s = b0.querySelector('select'); if (!s) return { err: 'no select' };
  s.focus(); const act = s.getAttribute('data-act');
  const doc = await (await KASKAD_MOCK.fetch('/api/scheme')).json();
  const devs = [].concat(...doc.nodes.filter((n) => n.type === 'user').map((n) => n.data.devices));
  const d = devs.find((x) => x.id !== '${dp && dp[2]}' && x.now && /^e-(41a19b9cbe|7c2d8e0f13)$/.test(x.now.exit || '') && !x.now.balancer);
  if (!d) return { err: 'no other pinned device' };
  const to = d.now.exit === 'e-7c2d8e0f13' ? 'e-41a19b9cbe' : 'e-7c2d8e0f13';
  const row = () => (document.querySelector('.kg-nd[data-id="pool"] .kg-nd__mem[data-exit="' + to + '"]') || {}).textContent || '';
  const before = row(), t0 = Date.now();
  KASKAD_MOCK.repin(d.id, to);
  while (Date.now() - t0 < 8000 && row() === before) await new Promise((r) => setTimeout(r, 100));
  await new Promise((r) => setTimeout(r, 300));
  const b1 = document.querySelector('.kg-insp__body'), a = document.activeElement;
  return { want, repinned: row() !== before, top: b1 ? b1.scrollTop : null, focus: a ? a.tagName : null, act: a ? a.getAttribute('data-act') === act : false };
})()`);

await open("&sg=dead", "scheme", POOL);
out.dead = await js(`(() => {
  const card = document.querySelector('.kg-nd--group[data-id="group:g-5f1a2b"]');
  return { fail: !!document.querySelector('g[data-k*=":group:g-5f1a2b:block"][data-k^="fail:"]'), card: card ? card.textContent : null };
})()`);

await open("&rug=last", "scheme", POOL);
out.kpi = await js(`(() => { const k = document.querySelectorAll('.kg-kpis .kg-chip'); const c = k[k.length - 1]; return { text: c.textContent, cls: c.className }; })()`);

// Много устройств на одном входе. Реальные mount и live, без записи раскладки на сервер.
out.many = await js(`(async () => {
  const doc = await (await KASKAD_MOCK.fetch('/api/scheme')).json();
  const user = doc.nodes.find(n => n.type === 'user' && n.data.devices.some(d => d.active));
  const d = user.data.devices.find(d => d.active);
  const [a, b] = doc.nodes.filter(n => n.type === 'inbound' && n.data.enabled).map(n => n.data.kind);
  const ex = doc.nodes.find(n => n.type === 'exit' && n.data.enabled && !n.data.problem);
  ex.data.enabled = false;
  doc.nodes = doc.nodes.filter(n => n.type !== 'user' || n === user);
  doc.live.devices = {};
  user.data.devices = Array.from({length: 80}, (_, i) => {
    const id = 'd-cc' + i.toString(16).padStart(6, '0');
    doc.live.devices[id] = {online:true, inbound:a, rx:0, tx:0};
    return {...d, id, access:[a, b]};
  });
  const first = user.data.devices[0].id, box = document.createElement('div');
  KaskadGraph.unmount(); document.body.replaceChildren(box);
  let send, stale;
  const frame = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  KaskadGraph.mount(box, {api: () => new Promise(resolve => { stale = resolve; })});
  KaskadGraph.mount(box, {api: async method => method === 'GET' ? doc : {ok:true,version:1}, onLive: fn => {send = fn;}});
  await frame();
  const el = box.querySelector('.kg-nd[data-id="in:' + a + '"]');
  const dots = [...box.querySelectorAll('g[data-k^="access:"] .kg-e__dot')];
  const outside = dots.filter(c => Math.abs(+c.getAttribute('cy') - el.offsetTop - el.offsetHeight / 2) > el.offsetHeight / 2).length;
  box.style.width = '690px'; await frame();
  box.style.width = '674px'; await frame();
  const narrow = box.querySelector('.kg').dataset.view;
  box.style.width = '690px'; await frame();
  const wide = box.querySelector('.kg').dataset.view;
  const push = inbound => send({ts:++doc.live.ts, devices:{[first]:{inbound}}});
  const chips = () => [...box.querySelectorAll('.kg-dv[data-dev="' + first + '"] .kg-pc')];
  const pathTip = chips().find(x => x.classList.contains('is-path')).title;
  const otherTip = chips().find(x => x.dataset.kind === b).title;
  push(b);
  const marked = chips().every(x => x.classList.contains('is-path') === (x.dataset.kind === b) &&
    x.classList.contains('is-on') === (x.dataset.kind === b) && x.title === (x.dataset.kind === b ? pathTip : otherTip));
  const switched = !!box.querySelector('g[data-k="access:' + first + ':' + b + '"]');
  box.querySelector('[data-v="list"]').click();
  const protocol = () => box.querySelector('.kg-lr[data-dev="' + first + '"] .kg-pp--in').firstChild.textContent;
  const before = protocol(), observer = new MutationObserver(() => {});
  observer.observe(box.querySelector('.kg-stage'), {subtree:true,attributes:true,childList:true});
  push(a);
  const changed = protocol() !== before, writes = observer.takeRecords().length;
  observer.disconnect();
  // В скрытой вкладке события продолжают приходить. На экране нужен только итог после возврата.
  Object.defineProperty(document, 'hidden', {value:true, configurable:true});
  const asleep = new MutationObserver(() => {});
  asleep.observe(box, {subtree:true,attributes:true,childList:true,characterData:true});
  push(b);
  send({ts:++doc.live.ts, devices:{[first]:{rx:97}}});
  const hiddenWrites = asleep.takeRecords().length;
  asleep.disconnect();
  delete document.hidden;
  document.dispatchEvent(new Event('visibilitychange'));
  const resumed = protocol() === before;
  const off = box.querySelector('[data-live="lexit-' + ex.data.id + '"]').textContent;
  stale({...doc, nodes:doc.nodes.filter(n => n.type !== 'user')});
  await frame();
  const kept = !!box.querySelector('.kg-lr[data-dev="' + first + '"]');
  KaskadGraph.unmount();
  return {outside, total:dots.length, switched, marked, changed, writes, hiddenWrites, resumed, off, kept, narrow, wide};
})()`);

// Устройство, его линия, редактор и шаги используют одно и то же решение шлюза.
await open("&rug=ok&lat=0", "scheme", POOL);
out.routes = await js(`(async () => {
  const db = KASKAD_MOCK.db(), d = db.devices.find(x => x.access.includes('awg2') && x.access.includes('l2tp'));
  const box = document.getElementById('schemeBox');
  const show = async via => {
    d.route = {via, fail:'block'}; d.rules = 'ru_direct'; d.ru_via = 'direct';
    const doc = await (await KASKAD_MOCK.fetch('/api/scheme')).json();
    KaskadGraph.unmount();
    KaskadGraph.mount(box, {api: async method => method === 'GET' ? doc : {ok:true,version:1}});
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const row = box.querySelector('.kg-dv[data-dev="' + d.id + '"]');
    const canvas = row.innerText;
    row.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
    const sel = box.querySelector('[data-act="route-dev"]'), value = sel.value, label = sel.selectedOptions[0].text;
    box.querySelector('[data-act="trace-dev"]').click();
    const steps = box.querySelector('.kg-sim__out').innerText;
    const edges = [...box.querySelectorAll('g.is-trace[data-k]')].map(e => e.dataset.k);
    const nodes = [...box.querySelectorAll('.kg-nd.is-trace')].map(e => e.dataset.id);
    box.querySelector('[data-v="list"]').click();
    const list = box.querySelector('.kg-lr[data-dev="' + d.id + '"]').innerText;
    return {canvas, value, label, steps, edges, nodes, list, home:doc.all_ru_group};
  };
  const domestic = await show('all_ru_group');
  db.exits.find(e => e.id === 'e-41a19b9cbe').state = 'dead';
  const evicted = await show('exit:e-41a19b9cbe');
  db.exits.filter(e => e.role !== 'ru').forEach(e => { e.state = 'dead'; });
  const blocked = await show('pool');
  KaskadGraph.unmount();
  return {domestic, evicted, blocked};
})()`);

await open("&ge=1", "scheme", POOL);
out.ping = await js(`[...document.querySelectorAll('.kg-nd--exit')].map(el => ({
  kind:el.querySelector('.kg-nd__eb').textContent, title:el.querySelector('.kg-chip').title
})).filter(x => /Trojan|Hysteria2|VLESS/.test(x.kind))`);

await size(390, 844);
await open("&sg=1", "scheme", `!!document.querySelector('button.gx-mrow')`);
out.phone = await js(`(() => {
  const rows = [...document.querySelectorAll('.kk-mrow2 .gx-mrow__s')];
  return { rows: rows.length, cut: rows.filter((s) => s.scrollHeight > s.clientHeight + 1 || s.scrollWidth > s.clientWidth + 1).map((s) => s.textContent),
    group: rows.filter((s) => /Стриминг/.test(s.textContent)).map((s) => s.textContent) };
})()`);

// В краткой сводке на телефоне — текущий вход, когда выдано несколько.
out.phone.switched = await js(`(async () => {
  const d = KASKAD_MOCK.db().devices.find(x => x.access[0] === 'awg2' && x.access.includes('l2tp'));
  const rows = () => [...document.querySelectorAll('.kk-mrow2 .gx-mrow__s')].map(s => s.textContent);
  const i = rows().findIndex(x => x.startsWith('AWG 2.0 →'));
  if (!d || i === -1) return false;
  d._live.inbound = 'l2tp';
  KASKAD_MOCK.emit('live', {devices:{[d.id]:{inbound:'l2tp', online:true}}});
  for (let n = 0; n < 20; n++) {
    await new Promise(resolve => setTimeout(resolve, 100));
    if ((rows()[i] || '').startsWith('L2TP →')) return true;
  }
  return false;
})()`);

console.log(JSON.stringify(out));
process.exit(0);
