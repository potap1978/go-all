// k3_users_hint_check.mjs — «Пользователи»: device rows with the «ждёт настроек» hint (fix-22; owner's 3.3.7.22 panel,
// «Средне», 2000 px: the 3-line device row — name, platform, hint — sat in a fixed 40 px row, the hint of one device lay
// over the name of the next, and the hint was cut mid-word instead of an ellipsis).
// Mock scene ?ps=waitrows (dev-mock.js): users with 1, 2 and 5 devices, long names, one / several reasons, several
// protocols, rows without a hint in between. All groups open. Three densities × 1920 / 1440 / 1280, RU and EN, dark (and
// light on 1920); phone 390 and tablet 768 (device list under the user). Problems:
//   rowout  — visible text of a row lies outside its row (the row does not grow to its lines);
//   overlap — visible text boxes of two different elements of one user group intersect;
//   noell   — text clipped without its own ellipsis (cut mid-word: the clip is done by a flex box or an ancestor);
//   notitle — text with an ellipsis and no title on it or its ancestors in the row (full text is lost);
//   tree    — a tree connector line (vertical, elbow) crosses visible text;
//   hidden  — a shown text element is cut away entirely (clip of an ancestor with overflow hidden);
//   gap     — device rows of a group are not edge to edge (the tree line breaks);
//   scene   — the scene did not load as expected (hint count, users with 1 / 2 / 5 devices);
//   noact   — the action of a hint («выдайте заново», «лучше выдать заново», "issue again") is under the ellipsis or cut away
//             (review 3.3.7.23: several protocols showed «WireGuard: не подкл…» — what to do was lost).
//   cutroom — a hint or a chip of a device row is cut while its cell has room to the right of the name block (stand
//             3.3.7.23 §4a: the block shrink-wrapped — the hint stopped at ≈211 px, «нет выхо…» with 170 px free); also
//             checked on a device made like the stand's «ttcli» (short name, a chip, no hint) in each desktop view.
// stats: hints — hint lines seen, act — of them with the action visible, cut / cutOk — hints cut, of them with their
// own ellipsis and the full text in a title.
// hintW — the widest visible hint text (px): it follows the name column (§4a: wider on a wide window).
// Output — JSON {problems: [[kind, view, where, what]], stats: {...}} on stdout; code 0 (the test decides).
// node tools/k3_users_hint_check.mjs <panel static base URL> <chrome> [--shots <dir>]
// Headless Chrome only with --use-mock-keychain --password-store=basic (no keychain prompts, no secd load).
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const A = process.argv.slice(2);
const BASE = A[0], CHROME = A[1];
const SHOTS = A.indexOf("--shots") > 0 ? A[A.indexOf("--shots") + 1] : "";
if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const prof = mkdtempSync(join(tmpdir(), "k3hint-"));
const ROOTARGS = process.getuid && process.getuid() === 0 ? ["--no-sandbox"] : [];
const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", ...ROOTARGS, "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* gone */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_users_hint_check: timed out"); process.exit(3); }, 300000).unref();
const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
async function target() {
  for (let i = 0; i < 100; i++) {
    try {
      const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]);
      const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json(); const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl;
    } catch (e) { /* still starting */ }
    await sleep(150);
  }
  throw new Error("chrome did not start");
}
const ws = new WebSocket(await target());
await new Promise((ok) => ws.addEventListener("open", ok));
let seq = 0; const wait = new Map();
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); } });
const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + JSON.stringify(r.exceptionDetails).slice(0, 400)); return r.result.value; };
async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* loading */ } await sleep(120); } throw new Error("did not wait for: " + expr); }
const view = (w, h) => cdp("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: w < 600 });

// users of the scene that have devices — all open (the open set lives in sessionStorage, app.js PP_OPEN)
const OPEN = ["u-1a2b3c4d", "u-5e6f7a8b", "u-3c3c3c3c", "u-7d7d7d7d"];
async function open(w, h, dn, lang, theme) {
  await view(w, h);
  await cdp("Page.navigate", { url: "about:blank" }); await sleep(60);
  await cdp("Page.navigate", { url: `${BASE}/index.html?mock=1&still=1&lang=${lang}&ps=waitrows#people` });
  await until(`!!window.KASKAD_MOCK && !!document.querySelector('section[data-page="people"]:not([hidden])')`, 20000);
  await js(`(sessionStorage.clear(), sessionStorage.setItem("kaskad-people-open", ${JSON.stringify(JSON.stringify(OPEN))}),
    localStorage.setItem("kaskad-density-people", ${JSON.stringify(dn)}), localStorage.removeItem("kaskad-font"),
    localStorage.setItem("kaskad-appearance-v1", JSON.stringify({ v: 3, theme: ${JSON.stringify(theme)} })), true)`);
  await cdp("Page.reload"); await sleep(300);
  // phone and tablet — the list .kk-pg (devices under the user's row), computer — the table
  await until(`!!document.querySelector('.kk-pg .kk-mdev, .gx-xt__r--sub') && !!document.querySelector('.gx-wait, .gx-waiti')`, 20000);
  await js(`(document.querySelectorAll('.kk-prow__exp[aria-expanded="false"]').forEach((b) => b.click()), true)`);
  await until(`!document.querySelector('.kk-prow__exp[aria-expanded="false"]') || !document.querySelector('.kk-pg')`, 4000);
  // fonts, then the fits of the name line (psWaitFit, ugTagFit: requestAnimationFrame and fonts.ready) — two frames after
  await js(`document.fonts.ready.then(() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(() => ok(true)))))`);
}

// the measure runs in the page: groups — desktop .gx-xt__g of the users table, phone .kk-pg
// in a frame after the next one: a live redraw of the list (mock frames) has its rAF fits done before the measure
const MEASURE = String.raw`new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(() => ok((() => {
  const out = [], phone = !!document.querySelector('.kk-pg');
  const cs = (e) => getComputedStyle(e);
  const shown = (e) => !!e && e.getClientRects().length > 0 && cs(e).visibility !== 'hidden';
  const txt = (e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
  const r1 = (x) => Math.round(x * 10) / 10;
  // text box of an element: its own text (Range), clipped by every ancestor that clips (overflow other than visible)
  function box(e) {
    const rg = document.createRange(); rg.selectNodeContents(e);
    const rs = [...rg.getClientRects()].filter((x) => x.width > 0.5 && x.height > 0.5);
    if (!rs.length) return null;
    const full = { L: Math.min(...rs.map((x) => x.left)), T: Math.min(...rs.map((x) => x.top)), R: Math.max(...rs.map((x) => x.right)), B: Math.max(...rs.map((x) => x.bottom)) };
    const v = Object.assign({}, full); let clipX = null;
    for (let a = e; a && a !== document.documentElement; a = a.parentElement) {
      // a scroll box (auto / scroll) does not cut — it scrolls: rows below the window are measured too
      const s = cs(a), cx = /hidden|clip/.test(s.overflowX), cy = /hidden|clip/.test(s.overflowY);
      // В 3.4 открытые блоки лимитов выходят за окно по высоте. Проверяем все строки в пределах
      // их скроллера. За ним отсечение по вертикали ограничивает область прокрутки, не текст.
      if (/auto|scroll/.test(s.overflowY) && a.scrollHeight > a.clientHeight && a !== e) break;
      if (!cx && !cy) continue;
      const b = a.getBoundingClientRect();
      if (cx) { if (b.right < v.R - 0.5 && !clipX) clipX = a; v.L = Math.max(v.L, b.left); v.R = Math.min(v.R, b.right); }
      if (cy) { v.T = Math.max(v.T, b.top); v.B = Math.min(v.B, b.bottom); }
    }
    return { full, vis: v.R - v.L > 0.5 && v.B - v.T > 0.5 ? v : null, clipX };
  }
  const name = (e) => (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/)[0] : e.tagName.toLowerCase()) + ' «' + e.textContent.trim().slice(0, 28) + '»';
  const hit = (a, b, pad) => Math.min(a.R, b.R) - Math.max(a.L, b.L) > pad && Math.min(a.B, b.B) - Math.max(a.T, b.T) > pad;
  const groups = phone ? [...document.querySelectorAll('.kk-pg.is-open')] : [...document.querySelectorAll('.gx-xt--k1 .gx-xt__g.is-open')];
  const st = { groups: groups.length, devs: [], hints: 0, cut: 0, act: 0, hcut: 0, hcutOk: 0, rowsH: [], hintW: 0 };
  const cv = document.createElement('canvas').getContext('2d');
  for (const g of groups) {
    const rows = phone ? [g.querySelector('.kk-prow'), ...g.querySelectorAll('.kk-mdev')] : [...g.querySelectorAll(':scope > .gx-xt__r, :scope > .gx-xt__sub > .gx-xt__r')];
    const subs = rows.slice(1);
    st.devs.push(subs.length);
    const items = [];
    rows.forEach((r, ri) => {
      const rb = r.getBoundingClientRect();
      if (ri) st.rowsH.push([Math.round(rb.height), shown(r.querySelector('.gx-waitl')) ? 1 : 0]);   // device row: height, hint shown
      for (const e of r.querySelectorAll('*')) {
        if (!txt(e) || !shown(e)) continue;
        const b = box(e); if (!b) continue;
        if (!b.vis) { out.push(['hidden', name(e), 'text cut away entirely by its row part']); continue; }
        items.push({ e, ri, b });
        const hint = !!e.closest('.gx-waitl'), hcut = b.full.R - b.vis.R > 1;
        if (hint) {
          st.hints++;
          st.hintW = Math.max(st.hintW, Math.round(b.vis.R - b.vis.L));
          // the action: its last letter left of the visible edge less the ellipsis (letters under it are not drawn)
          const tn = [...e.childNodes].find((n) => n.nodeType === 3), m = tn ? /заново|again/i.exec(tn.textContent) : null;
          cv.font = cs(e).font;
          const ell = hcut ? cv.measureText('\u2026').width : 0;
          if (!m) out.push(['noact', name(e), 'no action word in the hint']);
          else { const rg = document.createRange(); rg.setStart(tn, m.index); rg.setEnd(tn, m.index + m[0].length);
            const wr = rg.getBoundingClientRect();
            if (wr.width > 0 && wr.right <= b.vis.R - ell + 0.5) st.act++;
            else out.push(['noact', name(e), 'the action «' + m[0] + '» ends at ' + r1(wr.right - b.full.L) + ' px, ' + r1(b.vis.R - b.full.L - ell) + ' px drawn']); }
        }
        // the row grows to its lines: no visible text above or below its row
        if (b.vis.T < rb.top - 1 || b.vis.B > rb.bottom + 1) out.push(['rowout', name(e), 'text ' + r1(b.vis.T - rb.top) + '…' + r1(b.vis.B - rb.top) + ' px, row 0…' + r1(rb.height)]);
        // clipped across: only by its own ellipsis (a block box with text-overflow: ellipsis), and then with a title
        if (b.full.R - b.vis.R > 1) {
          const own = b.clipX === e && cs(e).textOverflow === 'ellipsis' && !/flex|grid/.test(cs(e).display);
          if (!own) out.push(['noell', name(e), 'cut by ' + (b.clipX ? name(b.clipX) : '?') + ': ' + r1(b.vis.R - b.full.L) + ' of ' + r1(b.full.R - b.full.L) + ' px, no own ellipsis']);
          else {
            // the full words: in a title of the text or its row part, or (a whole-row button — phone) in its aria-label
            st.cut++; const full = e.textContent.trim(), tt = e.closest('[title]'), al = e.closest('button[aria-label]');
            const titled = (tt && tt.title.includes(full)) || (al && al.getAttribute('aria-label').includes(full));
            if (!titled) out.push(['notitle', name(e), 'ellipsis without the full text in a title']);
            else if (hint) st.hcutOk++; }
          if (hint) st.hcut++;
        }
      }
    });
    // two different elements of one group: their visible text boxes do not intersect (ancestor/descendant — not a pair)
    for (let i = 0; i < items.length; i++) for (let j = i + 1; j < items.length; j++) {
      const a = items[i], b = items[j];
      if (a.e.contains(b.e) || b.e.contains(a.e)) continue;
      if (hit(a.b.vis, b.b.vis, 1)) out.push(['overlap', name(a.e) + ' × ' + name(b.e), 'rows ' + a.ri + ' and ' + b.ri]);
    }
    // tree connectors: vertical line and elbow of every row — not across visible text
    rows.forEach((r) => {
      for (const t of r.querySelectorAll('.gx-xt__tr')) {
        if (!shown(t) || cs(t).display === 'none') continue;
        const b = t.getBoundingClientRect(), bw = parseFloat(cs(t).borderLeftWidth) || 0, segs = [];
        if (bw) segs.push({ L: b.left, R: b.left + bw, T: b.top, B: b.bottom });
        if (t.classList.contains('gx-xt__tr--end')) segs.push({ L: b.left, R: b.right, T: b.bottom - (parseFloat(cs(t).borderBottomWidth) || 0), B: b.bottom });
        else { const a = getComputedStyle(t, '::after'); if (a.content && a.content !== 'none' && cs(t).display !== 'none' && t.classList.contains('gx-xt__tr--d')) {
          const y = b.top + parseFloat(a.top), l = b.left + bw + parseFloat(a.left); segs.push({ L: l, R: l + parseFloat(a.width), T: y, B: y + (parseFloat(a.borderTopWidth) || 0) }); } }
        for (const s of segs) for (const it of items) if (hit(s, it.b.vis, 0.5)) out.push(['tree', name(it.e), 'connector line through the text']);
      }
    });
    // device rows edge to edge (the tree line has no break)
    for (let i = 1; i < subs.length; i++) { const d = subs[i].getBoundingClientRect().top - subs[i - 1].getBoundingClientRect().bottom; if (Math.abs(d) > 0.5 && !phone) out.push(['gap', name(subs[i]), r1(d) + ' px between device rows']); }
  }
  // §4a: a hint or a chip of a device row cut while the cell has room right of the name block (it shrink-wrapped)
  const room = (r) => { const x = r.querySelector('.gx-xt__x--sub'), nb = x && x.querySelector(':scope > .gx-xt__nb');
    return nb ? x.getBoundingClientRect().right - parseFloat(cs(x).paddingRight || 0) - nb.getBoundingClientRect().right : 0; };
  const cutIn = (r) => [...r.querySelectorAll('.gx-xt__nl > .gx-chip:not(.gx-wait), .gx-waitl > span:not(.gi)')].filter((e) => shown(e) && e.scrollWidth > e.clientWidth + 1);
  if (!phone) for (const r of document.querySelectorAll('.gx-xt--k1 .gx-xt__r--sub')) {
    const free = room(r);
    if (free > 4) for (const e of cutIn(r)) out.push(['cutroom', name(e), 'cut ' + e.clientWidth + '/' + e.scrollWidth + ' px with ' + r1(free) + ' px free in the cell']);
  }
  return { out: out.filter((x, i, a) => a.findIndex((y) => y.join('|') === x.join('|')) === i), st };
})()))))`;

// §4a, the stand's «ttcli»: a device with a short name, a chip and no hint — made from a device row of the scene (its
// hint and platform taken off) after the measure and the shot; the next view loads the page anew
const TTCLI = String.raw`(() => {
  const cs = (e) => getComputedStyle(e), shown = (e) => !!e && e.getClientRects().length > 0 && cs(e).visibility !== 'hidden';
  const tc = [...document.querySelectorAll('.gx-xt--k1 .gx-xt__x--sub .gx-xt__nl > .gx-chip:not(.gx-wait)')].find(shown);
  if (!tc) return null;
  const x = tc.closest('.gx-xt__x--sub'), nb = tc.closest('.gx-xt__nb');
  nb.querySelectorAll(':scope > .gx-waitl, :scope > .gx-xt__os').forEach((e) => e.remove());
  const n = nb.querySelector('.gx-xt__n'); if (n) n.textContent = 'ttcli';
  tc.textContent = document.documentElement.lang === 'en' ? 'no exit' : 'нет выхода';
  const free = x.getBoundingClientRect().right - parseFloat(cs(x).paddingRight || 0) - nb.getBoundingClientRect().right;
  return { cut: tc.scrollWidth > tc.clientWidth + 1, w: tc.clientWidth + '/' + tc.scrollWidth, free: Math.round(free) };
})()`;

const problems = [], stats = {};
const runs = [];
for (const w of [1920, 1440, 1280]) for (const dn of ["md", "lg", "row"]) for (const lang of ["ru", "en"]) {
  runs.push([w, 1600, dn, lang, "dark"]);                        // tall: every open group in the window
  if (w === 1920) runs.push([w, 1600, dn, lang, "light"]);
}
for (const lang of ["ru", "en"]) for (const theme of ["dark", "light"]) runs.push([390, 1800, "md", lang, theme]);
for (const lang of ["ru", "en"]) runs.push([768, 1800, "md", lang, "dark"]);                  // tablet: the same list rows
for (const [w, h, dn, lang, theme] of runs) {
  const v = `${w < 1000 ? "list" : dn}-${w} ${lang} ${theme}`;
  try {
    // a page that did not load (a static file lost under load) — once more, then a «run» problem
    await open(w, h, dn, lang, theme).catch(() => open(w, h, dn, lang, theme));
    const r = await js(MEASURE);
    stats[v] = r.st;
    // noact everywhere: at 1280 the name column is at its minimum and the soft action is «Лучше выдать заново» (125 px;
    // «Желательно выдать заново», 157 px, did not fit there — stand 3.3.7.23)
    for (const [kind, where, what] of r.out) problems.push([kind, v, where, what]);
    // the scene: groups with 1, 2 and 5 devices open; hints visible where the density shows them («Строка» — no hint line)
    const devs = r.st.devs.slice().sort((a, b) => a - b);
    if (!(devs.includes(1) && devs.includes(2) && devs.includes(5))) problems.push(["scene", v, "groups", "devices per open group " + JSON.stringify(r.st.devs)]);
    if (dn !== "row" && r.st.hints < 8) problems.push(["scene", v, ".gx-waitl", r.st.hints + " visible hint lines, want 8"]);
    if (SHOTS && w === 1920 && theme === "dark" && dn === "md") {
      const box = await js(`(() => { const b = document.querySelector('.gx-xt--k1').getBoundingClientRect(); return { x: 0, y: 0, width: ${w}, height: Math.min(${h}, Math.ceil(b.bottom) + 16), scale: 1 }; })()`);
      const s = await cdp("Page.captureScreenshot", { format: "png", clip: box });
      writeFileSync(join(SHOTS, `users-md-1920-dark-${lang}.png`), Buffer.from(s.data, "base64"));
    }
    if (w >= 1000) {
      const tt = await js(TTCLI);
      if (!tt) problems.push(["scene", v, "ttcli", "no device row with a chip at the name"]);
      else if (tt.cut && tt.free > 4) problems.push(["cutroom", v, "ttcli «нет выхода»", "cut " + tt.w + " px with " + tt.free + " px free in the cell"]);
    }
  } catch (e) {
    problems.push(["run", v, "", String(e && e.message || e).slice(0, 300)]);
  }
}
// stdout — канал процесса unittest. Дожидаемся записи всего JSON, в том числе при размере больше буфера.
process.stdout.write(JSON.stringify({ problems, stats }) + "\n", () => process.exit(0));
