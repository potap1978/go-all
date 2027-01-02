// Видео-подсказки мастера «Быстрый старт» (vid.js + setup.js videoPlaques) в настоящем Chrome. Страница — мок мастера
// (?mock=1&media=1), список и ролики отдаёт стенд разработки tools/qs_media.py serve (настоящий kaskad.panel.media).
//   buttons  — у этапа с двумя роликами две плашки (обложка, название, длина); HEVC в списке первым; без media=1 плашек нет;
//   open     — настоящее нажатие: окно (role=dialog, не модальное), фокус в окне, ролик загрузился и играет, окно справа
//              внизу по openGeo, целиком в экране и выше нижней панели страницы;
//   drag     — за шапку мышью: окно едет; за край экрана не уходит; место помнит localStorage;
//   size     — за угол мышью: шире, кадр остаётся 16:9; меньше минимума и больше экрана не становится;
//   keys     — «рука» и угол со стрелок; Esc закрывает, фокус возвращается кнопке этапа; под окном страницы Esc не наш;
//   min      — свернуть: полоска 44 px, кадра нет, «смотреть / пауза» в шапке; развернуть;
//   swap     — вторая кнопка этапа меняет ролик в том же окне;
//   reload   — после перезагрузки окно открывается на прежнем месте и той же ширины; у другого экрана — своё место;
//   phone    — 390 px, палец: плашки столбиком; ролик во весь экран (страница под ним inert и не прокручивается, своя
//              запись в истории); Esc, «Назад» браузера и × закрывают, запись истории снята, фокус — плашке; лёжа — тоже;
//   tablet   — 1024 × 768, палец: во весь экран; narrow — окно компьютера 1000 px: во весь экран, без полного экрана браузера;
//   fail     — ролик не загрузился: строка и «Повторить» в окне, исключений нет; декодер отказал — следующий источник;
//   quiet    — close({ quiet }) (экран «мастер закрыт») не зовёт onChange; обычное закрытие зовёт;
//   en       — английский мастер: английские подписи и английский ролик.
// node vid_check.mjs <base> — вывод: JSON последней строкой (решает tests/setup/test_setup_media_js.py).
// VID_SHOTS=<папка> — снимки: desktop-dark.png, desktop-min.png, phone.png, phone-full.png, phone-land.png, tablet.png, fail.png.
import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, existsSync, rmSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE] = process.argv.slice(2);
const SHOTS = process.env.VID_SHOTS || "";
const CHROME = [process.env.CHROME, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "/snap/bin/chromium"].find((p) => p && existsSync(p));
if (!CHROME) { console.log(JSON.stringify({ skip: "пропущено: нет Chrome" })); process.exit(0); }

const prof = mkdtempSync(join(tmpdir(), "k3vid-"));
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
let seq = 0; const wait = new Map(); const errors = [];
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); return; }
  if (m.method === "Runtime.exceptionThrown") { const d = m.params.exceptionDetails || {}; errors.push(((d.exception && d.exception.description) || d.text || "exception").split("\n").slice(0, 3).join(" | ")); }
  else if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") errors.push("console.error: " + (m.params.args || []).map((a) => (a.value !== undefined ? String(a.value) : (a.description || ""))).join(" "));
});
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { if (await js(expr)) return true; await sleep(100); } throw new Error("не дождался: " + expr); }
const key = async (k, code, vk, mods = 0) => { await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: k, code, windowsVirtualKeyCode: vk, modifiers: mods }); await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: k, code, windowsVirtualKeyCode: vk, modifiers: mods }); };
const mouse = (type, x, y, extra = {}) => cdp("Input.dispatchMouseEvent", Object.assign({ type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1 }, extra));
const mid = async (sel) => {
  const p = await js(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return null; const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()`);
  if (!p) throw new Error("нет " + sel);
  return p;
};
async function click(sel) {
  const p = await mid(sel);
  await mouse("mouseMoved", p[0], p[1], { buttons: 0 }); await mouse("mousePressed", p[0], p[1]); await mouse("mouseReleased", p[0], p[1]);
  await sleep(120);
}
async function tap(sel) {                                    // палец: касание, из него браузер делает click
  const p = await mid(sel);
  await cdp("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: p[0], y: p[1] }] });
  await cdp("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await sleep(250);
}
async function dragBy(sel, dx, dy, at) {
  const p = await js(`(() => { const r = document.querySelector(${JSON.stringify(sel)}).getBoundingClientRect(); return [r.left + ${at ? at[0] : "r.width / 2"}, r.top + ${at ? at[1] : "r.height / 2"}]; })()`);
  await mouse("mouseMoved", p[0], p[1], { buttons: 0 }); await mouse("mousePressed", p[0], p[1]);
  for (let i = 1; i <= 8; i++) await mouse("mouseMoved", p[0] + dx * i / 8, p[1] + dy * i / 8);
  await mouse("mouseReleased", p[0] + dx, p[1] + dy);
  await sleep(120);
}
async function shot(name) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  const r = await cdp("Page.captureScreenshot", { format: "png" });
  writeFileSync(join(SHOTS, name), Buffer.from(r.data, "base64"));
}
const desktop = () => cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
const page = async (query) => {
  await cdp("Page.navigate", { url: `${BASE}/setup/index.html?mock=1&bar=0&${query}` });
  await until(`!!(window.KaskadSetup && window.KaskadSetup.S.rail && document.querySelector(".qs-h1"))`, 30000);
};
// окно, кадр, нижняя панель и главная кнопка этапа — прямоугольники; что под серединой главной кнопки
const GEO = `(() => {
  const r = (e) => { if (!e) return null; const b = e.getBoundingClientRect(); return { x: Math.round(b.left), y: Math.round(b.top), w: Math.round(b.width), h: Math.round(b.height), r: Math.round(b.right), b: Math.round(b.bottom) }; };
  const w = document.querySelector(".qs-vid"), v = w && w.querySelector("video"), body = w && w.querySelector(".qs-vid__body");
  const foot = document.querySelector(".qs-foot"), main = document.querySelector(".qs-foot .ga-btn--primary"), sc = document.getElementById("qs-scroll");
  const mr = main ? main.getBoundingClientRect() : null, hit = mr ? document.elementFromPoint(mr.left + mr.width / 2, mr.top + mr.height / 2) : null;
  return { st: window.KaskadVid.state(), win: r(w), body: body && body.offsetParent ? r(body) : null, foot: r(foot), scroll: r(sc), vw: innerWidth, vh: innerHeight,
    mainFree: !main || (!!hit && (hit === main || main.contains(hit))), dock: w ? w.getAttribute("data-dock") : null, min: !!w && w.hasAttribute("data-min"),
    html: document.documentElement.getAttribute("data-qsv"), scrollOv: getComputedStyle(sc).overflowY, appInert: document.getElementById("app").inert,
    layersInert: document.getElementById("layers").inert, hist: history.length, histOwn: !!(history.state && history.state.qsv), fs: !!document.fullscreenElement,
    coarse: matchMedia("(pointer: coarse)").matches,
    role: w ? w.getAttribute("role") : null, modal: w ? w.getAttribute("aria-modal") : null, label: w ? w.getAttribute("aria-label") : null,
    title: w ? w.querySelector(".qs-vid__title").textContent : null, focusIn: !!w && w.contains(document.activeElement),
    focusK: (document.activeElement && document.activeElement.getAttribute("data-k")) || "",
    state: body ? body.getAttribute("data-state") : null, src: v ? (v.currentSrc || "").replace(/^.*\\/api\\/setup\\/media\\//, "").replace(/\\?.*$/, "") : null,
    paused: v ? v.paused : null, time: v ? v.currentTime : null, poster: v ? (v.getAttribute("poster") || "").replace(/\\?.*$/, "") : null,
    nsrc: v ? v.querySelectorAll("source").length : 0, saved: localStorage.getItem("kaskad.vid.win") };
})()`;
// плашки этапа: название, длина, обложка (ok — загружена; адрес без ?v=), место
const BTNS = `[...document.querySelectorAll(".qs-vcard")].map((b) => { const i = b.querySelector("img"), r = b.getBoundingClientRect(); return { k: b.getAttribute("data-k"),
  title: b.querySelector(".qs-vcard__t").textContent, dur: b.querySelector(".qs-vcard__d").textContent, aria: b.getAttribute("aria-label"), exp: b.getAttribute("aria-expanded"), tag: b.tagName,
  img: i ? { ok: i.complete && i.naturalWidth > 0, src: (i.getAttribute("src") || "").replace(/\\?.*$/, ""), alt: i.getAttribute("alt") } : null,
  r: { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) } }; })`;
const PLAQ = (n) => `document.querySelectorAll(".qs-vcard").length === ${n}`;
// ряд плашек против сетки карточек под ним (владелец 14.11 «не выровнено»): края, столбцы, зазор; цвета плашки
const ROW = `(() => { const row = document.querySelector(".qs-vcards"), grid = document.querySelector(".qs-grid-modes"), h1 = document.querySelector(".qs-h1");
  const e = (x) => { const r = x.getBoundingClientRect(); return { l: Math.round(r.left), r: Math.round(r.right) }; }, cs = (x) => getComputedStyle(x);
  const b = document.querySelector(".qs-vcard"), play = b.querySelector(".qs-vcard__play");
  return { row: e(row), grid: e(grid), h1: e(h1), cols: cs(row).gridTemplateColumns, gcols: cs(grid).gridTemplateColumns, gap: cs(row).columnGap, ggap: cs(grid).columnGap,
    bg: cs(b).backgroundColor, fg: cs(b).color, d: cs(b.querySelector(".qs-vcard__d")).color, play: cs(play).backgroundColor, playFg: cs(play).color }; })()`;

await cdp("Page.enable"); await cdp("Runtime.enable");
await desktop();
const out = { errors };

// 0. без media=1 (у сервера нет сети / нет ключа — список пуст): кнопок нет, ошибок нет
await page("lang=ru&step=protocols&theme=dark");
await sleep(600);
out.none = { btns: await js(BTNS), win: await js(`!!document.querySelector(".qs-vid")`) };

// 1. этап с двумя роликами
await page("media=1&lang=ru&step=protocols&theme=dark");
await until(PLAQ(2));
out.buttons = await js(BTNS);
out.row = await js(ROW);
out.list =await js(`fetch("api/setup/media?stage=protocols", { headers: { "X-Kaskad-Lang": "ru" } }).then((r) => r.json()).then((d) => d.clips.map((c) => ({ id: c.id, ready: c.ready, types: c.sources.map((s) => s.type.split('"')[1].slice(0, 4)) })))`);
out.canHevc = await js(`document.createElement("video").canPlayType('video/mp4; codecs="hvc1.1.6.L30.90, mp4a.40.2"') !== ""`);
out.canH264 = await js(`document.createElement("video").canPlayType('video/mp4; codecs="avc1.64000a, mp4a.40.2"') !== ""`);

// 2. открыть настоящим нажатием
await js(`(() => { document.querySelector("[data-k=vid-q2]").focus(); return true; })()`);
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
if (out.canH264) await until(`document.querySelector(".qs-vid__body").getAttribute("data-state") === "ok"`).catch(() => {});
await sleep(500);
out.open = await js(GEO);
out.open.btn = (await js(BTNS)).find((b) => b.k === "vid-q2");
await shot("desktop-dark.png");

// 3. за шапку мышью; за край экрана
const g0 = out.open.st.geo;
await dragBy(".qs-vid__title", -300, -200);
out.drag = { from: g0, to: (await js(GEO)).st.geo };
await dragBy(".qs-vid__title", -3000, -3000);
out.dragOut = await js(GEO);
await dragBy(".qs-vid__title", 5000, 5000);
out.dragOut2 = await js(GEO);
await dragBy(".qs-vid__title", -500, -300);

// 4. размер за угол
const s0 = await js(GEO);
await dragBy(".qs-vid__size", 160, 40);
out.size = { from: s0.st.geo, to: (await js(GEO)) };
await dragBy(".qs-vid__size", -3000, -3000);
out.sizeMin = (await js(GEO)).st.geo;
await dragBy(".qs-vid__size", 4000, 4000);
out.sizeMax = await js(GEO);
await dragBy(".qs-vid__size", -700, 0);

// 5. клавиатура: «рука» и угол
const k0 = (await js(GEO)).st.geo;
await js(`(() => { document.querySelector("[data-k=vid-move]").focus(); return true; })()`);
await key("ArrowLeft", "ArrowLeft", 37); await key("ArrowDown", "ArrowDown", 40); await key("ArrowRight", "ArrowRight", 39, 8);
const k1 = (await js(GEO)).st.geo;
await js(`(() => { document.querySelector("[data-k=vid-size]").focus(); return true; })()`);
await key("ArrowRight", "ArrowRight", 39);
const k2 = (await js(GEO));
out.keys = { k0, k1, k2: k2.st.geo, saved: k2.saved, labels: await js(`["vid-move", "vid-size", "vid-min", "vid-close", "vid-play"].map((k) => document.querySelector("[data-k=" + k + "]").getAttribute("aria-label"))`) };

// 6. свернуть, «смотреть / пауза», развернуть
await click("[data-k=vid-min]");
out.min = await js(GEO);
out.min.exp = await js(`document.querySelector("[data-k=vid-min]").getAttribute("aria-expanded")`);
out.min.playShown = await js(`!!document.querySelector("[data-k=vid-play]").offsetParent`);
await shot("desktop-min.png");
const p0 = await js(`document.querySelector(".qs-vid video").paused`);
await click("[data-k=vid-play]");
await sleep(400);
out.min.toggled = (await js(`document.querySelector(".qs-vid video").paused`)) !== p0;
out.min.playLabel = await js(`document.querySelector("[data-k=vid-play]").getAttribute("aria-label")`);
await click("[data-k=vid-min]");
out.unmin = await js(GEO);

// 7. вторая кнопка этапа — другой ролик в том же окне
await click("[data-k=vid-q3]");
await sleep(600);
out.swap = await js(GEO);
out.swap.wins = await js(`document.querySelectorAll(".qs-vid").length`);
out.swap.btns = await js(BTNS);

// 8. Esc: под окном страницы — не наш; в поле ввода — дело поля; иначе закрывает и возвращает фокус кнопке
await js(`(() => { window.KaskadVid.sync({ inert: true }); return true; })()`);
await key("Escape", "Escape", 27);
out.escInert = await js(`!!document.querySelector(".qs-vid")`);
await js(`(() => { window.KaskadVid.sync({ inert: false }); document.querySelector("[data-k=vid-close]").focus(); return true; })()`);
await key("Escape", "Escape", 27);
await sleep(300);
out.esc = await js(GEO);

// 9. перезагрузка: место и ширина прежние
const before = out.swap.st.geo;
await page("media=1&lang=ru&step=protocols&theme=dark");
await until(PLAQ(2));
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
out.reload = { before, after: (await js(GEO)).st.geo };
await click("[data-k=vid-close]");
out.closed = await js(GEO);
// тот же браузер на другом мониторе (экран 2560 × 1440): у него своё место — пока не выбрано, по openGeo
const SK = await js(`screen.width + "x" + screen.height`);
await cdp("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false, screenWidth: 2560, screenHeight: 1440 });
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
out.otherScreen = { sk: SK, sk2: await js(`screen.width + "x" + screen.height`), g: await js(GEO) };
await click("[data-k=vid-close]");
await desktop();
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
out.otherScreen.back = (await js(GEO)).st.geo;
await click("[data-k=vid-close]");

// 10. испорченная запись места в браузере (и прежняя, 3.3.7.21: одно место без экрана) — окно по openGeo, без ошибок
out.badSaved = [];
for (const junk of ['{"x":"<script>","y":null,"w":1e999}', "not json", '{"x":100,"y":100,"w":300}', JSON.stringify({ [SK]: { x: -99999, y: 99999, w: 50 } })]) {
  await js(`(() => { localStorage.setItem("kaskad.vid.win", ${JSON.stringify(junk)}); return true; })()`);
  await page("media=1&lang=ru&step=protocols&theme=dark");
  await until(PLAQ(2));
  await click("[data-k=vid-q2]");
  await until(`!!document.querySelector(".qs-vid")`);
  out.badSaved.push(await js(GEO));
}
await js(`(() => { localStorage.removeItem("kaskad.vid.win"); return true; })()`);

// 11. ролик не загрузился: строка и «Повторить»
await js(`(() => { window.KaskadVid.open({ id: "zz", title: "Нет такого", sources: [{ src: "api/setup/media/zz-ru-h264", type: 'video/mp4; codecs="avc1.64000a, mp4a.40.2"' }] },
  { texts: { fail: "не загрузилось", retry: "Повторить", loading: "грузим" }, avoid: ".qs-foot" }); return true; })()`);
await until(`document.querySelector(".qs-vid__body").getAttribute("data-state") === "fail"`, 10000).catch(() => {});
out.fail = { state: await js(`document.querySelector(".qs-vid__body").getAttribute("data-state")`), text: await js(`document.querySelector(".qs-vid__msg").textContent`),
  retry: await js(`!!document.querySelector("[data-k=vid-retry]")`) };
await shot("fail.png");
await js(`(() => { window.KaskadVid.close(); return true; })()`);

// 12. телефон: палец — во весь экран; закрывают Esc, «Назад» браузера и ×
const SHOWN = `["vid-move", "vid-size", "vid-min", "vid-play", "vid-close"].map((k) => !!document.querySelector("[data-k=" + k + "]").offsetParent)`;
// сколько раз окно просило полный экран браузера (headless его не даёт — окно и так во весь экран страницы)
const SPY = `(() => { const f = Element.prototype.requestFullscreen; window.__fsAsk = 0; Element.prototype.requestFullscreen = function () { window.__fsAsk++; return f.apply(this, arguments); }; return true; })()`;
// окно закрыто и его запись истории снята («Назад» браузера — асинхронно)
const GONE = `!document.querySelector(".qs-vid") && !(history.state && history.state.qsv)`;
const CLOSE = `(() => { const r = document.querySelector("[data-k=vid-close]").getBoundingClientRect(); return { w: Math.round(r.width), h: Math.round(r.height), r: Math.round(r.right), t: Math.round(r.top) }; })()`;
await cdp("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 5 });
await cdp("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
await page("media=1&lang=ru&step=protocols&theme=dark");
await until(PLAQ(2));
out.phoneBefore = await js(GEO);
out.phoneBefore.btns = await js(BTNS);
out.phoneBefore.row = await js(ROW);
await shot("phone.png");
await js(SPY);
await tap("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
await sleep(700);
out.phone = await js(GEO);
out.phone.fsAsk = await js(`window.__fsAsk`);
out.phone.shown = await js(SHOWN);
out.phone.close = await js(CLOSE);
await shot("phone-full.png");
await key("Escape", "Escape", 27);
await until(GONE, 5000).catch(() => {});
out.phoneEsc = await js(GEO);
await tap("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
out.phoneBack = { open: await js(GEO) };
await js(`(() => { history.back(); return true; })()`);
await until(GONE, 5000).catch(() => {});
out.phoneBack.closed = await js(GEO);
await tap("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
await tap("[data-k=vid-close]");
await until(GONE, 5000).catch(() => {});
out.phoneX = await js(GEO);
// ревью 3.3.7.22 F2: перезагрузка, пока ролик во весь экран, — запись истории ролика без пометки qsv
await tap("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
out.phoneReload = { before: await js(`(window.__old = 1, !!(history.state && history.state.qsv))`) };
await cdp("Page.reload");
await until(`!window.__old && !!(window.KaskadSetup && window.KaskadSetup.S.rail && document.querySelector(".qs-h1"))`, 30000);
await until(PLAQ(2));
out.phoneReload.after = await js(`({ qsv: !!(history.state && history.state.qsv), win: !!document.querySelector(".qs-vid") })`);
// лёжа: во весь экран, кадр по высоте
await cdp("Emulation.setDeviceMetricsOverride", { width: 844, height: 390, deviceScaleFactor: 2, mobile: true });
await sleep(300);
await tap("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
await sleep(500);
out.phoneLand = await js(GEO);
await shot("phone-land.png");
await key("Escape", "Escape", 27);
await sleep(300);
// планшет 1024 × 768, палец — во весь экран
await cdp("Emulation.setDeviceMetricsOverride", { width: 1024, height: 768, deviceScaleFactor: 1, mobile: false });
await page("media=1&lang=ru&step=protocols&theme=dark");
await until(PLAQ(2));
await tap("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
await sleep(500);
out.tablet = await js(GEO);
out.tablet.shown = await js(SHOWN);
await shot("tablet.png");
await key("Escape", "Escape", 27);
await sleep(300);
// компьютер, узкое окно браузера (1000 px, мышь): во весь окно, без полного экрана браузера
await cdp("Emulation.setTouchEmulationEnabled", { enabled: false });
await cdp("Emulation.setDeviceMetricsOverride", { width: 1000, height: 800, deviceScaleFactor: 1, mobile: false });
await page("media=1&lang=ru&step=protocols&theme=dark");
await until(PLAQ(2));
await js(SPY);
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
await sleep(300);
out.narrow = await js(GEO);
out.narrow.fsAsk = await js(`window.__fsAsk`);
// ревью 3.3.7.22 F1: полный экран самого <video> (его кнопка) и выход из него — окно остаётся; полный экран окна и
// выход из него — окно закрыто (как Esc на телефоне). Настоящий полный экран headless не даёт — подставляем элемент
const FS = (sel) => `(() => { const e = ${sel ? `document.querySelector(${JSON.stringify(sel)})` : "null"}; Object.defineProperty(document, "fullscreenElement", { configurable: true, get: () => e });
  document.dispatchEvent(new Event("fullscreenchange")); return true; })()`;
await js(FS(".qs-vid video"));
out.narrowVideoFs = { in: await js(`window.KaskadVid.state()`) };
await js(FS(null));
await sleep(200);
out.narrowVideoFs.out = await js(`window.KaskadVid.state()`);
await js(`(() => { delete document.fullscreenElement; return true; })()`);
if (out.narrowVideoFs.out.open) await click("[data-k=vid-close]");   // закрылось само (F1) — тест скажет, проход идёт дальше
await until(GONE, 5000).catch(() => {});
out.narrowClosed = await js(GEO);
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
await js(FS(".qs-vid"));
out.narrowOwnFs = { in: await js(`window.KaskadVid.state()`) };
await js(FS(null));
await until(GONE, 5000).catch(() => {});
out.narrowOwnFs.out = await js(GEO);
await js(`(() => { delete document.fullscreenElement; return true; })()`);
await desktop();

// 13. экран «мастер закрыт» — ролику там не место
await page("media=1&lang=ru&step=protocols&theme=dark");
await until(PLAQ(2));
await click("[data-k=vid-q2]");
await until(`!!document.querySelector(".qs-vid")`);
// декодер отказал посреди ролика (браузер обещал HEVC) — окно берёт следующий источник, H.264
const fb0 = await js(GEO);
await js(`(() => { document.querySelector(".qs-vid video").dispatchEvent(new Event("error")); return true; })()`);
await sleep(700);
const fb1 = await js(GEO);
await js(`(() => { document.querySelector(".qs-vid video").dispatchEvent(new Event("error")); return true; })()`);
await sleep(300);
out.fallback = { from: [fb0.src, fb0.nsrc], to: [fb1.src, fb1.nsrc, fb1.state], last: (await js(GEO)).state };
await js(`(() => { window.KaskadSetup.showSys("closed"); return true; })()`);
await sleep(400);
out.sys = await js(`!!document.querySelector(".qs-vid")`);
// close({ quiet }) — окно закрывает сама страница посреди своей отрисовки: onChange не зовётся (лишней отрисовки нет)
out.quiet = await js(`(() => {
  const n = [], c = { id: "q3", title: "t", sources: [{ src: "api/setup/media/q3-ru-h264", type: "" }] };
  window.KaskadVid.open(c, { onChange: (id) => n.push(id) });
  window.KaskadVid.close({ quiet: true });
  const quiet = n.slice();
  window.KaskadVid.open(c, { onChange: (id) => n.push(id) });
  window.KaskadVid.close();
  return { quiet, all: n, open: !!document.querySelector(".qs-vid") };
})()`);

// 14. английский мастер, этап «Вход»: один ролик — подпись без названия
await page("media=1&lang=en&theme=dark");
await until(PLAQ(1)).catch(() => {});
out.en = { btns: await js(BTNS) };
if (out.en.btns.length) {
  await click("[data-k=vid-q1]");
  await until(`!!document.querySelector(".qs-vid")`);
  await sleep(500);
  const g = await js(GEO);
  out.en.win = { label: g.label, title: g.title, src: g.src, poster: g.poster };
  out.en.labels = await js(`["vid-move", "vid-size", "vid-min", "vid-close"].map((k) => document.querySelector("[data-k=" + k + "]").getAttribute("aria-label"))`);
}

console.log(JSON.stringify(out));
process.exit(0);
