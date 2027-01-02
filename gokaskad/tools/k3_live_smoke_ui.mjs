// k3_live_smoke_ui.mjs — the main screens of a LIVE goKaskad K-3 panel in headless Chrome: check 5 of
// tools/k3_live_smoke.py (owner 16.11). Not shipped in the payload.
//
//   node tools/k3_live_smoke_ui.mjs --access-file <file> --out <dir> [--chrome <path>] [--user <name>] [--keep <version>]
//        [--timeout <s>] [--explore]
//
// The panel address, the login and the password are read from <file> («Адрес панели: …», «Логин: …», «Пароль: …»,
// or the English labels) — never from argv or the environment, never printed. Chrome: --headless=new with
// --use-mock-keychain --password-store=basic (Mac: no keychain prompts, no secd), a temp profile removed on exit.
// «Режим стрима» of the panel is switched on in that temp profile only (localStorage "kaskad.stream" — the panel's own
// mask of addresses, keys and links on the screen; the server is not touched). Before each screenshot the visible text
// is checked (``leakReasons``) for the panel's host, public IPv4/IPv6, domains, /p/ tokens and key links — found, the
// screenshot is withheld. Each width change waits for the panel's own phone/desktop switch before the page is opened.
// Pages: Обзор, Пользователи, Выходы › Все выходы, Правила, Схема, Настройки at 1440 and 390, then «Выдать
// настройки» › «Подписка» of the first user that has it (never «QR-код» or «Скопировать»: the link is a secret and a
// press would switch a subscription on). One JSON document on stdout; the session is closed (POST api/logout) at the end,
// on a stop signal and on the timeout too; Chrome is stopped and its temp profile removed on every way out.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const argv = process.argv.slice(2);
const arg = (name, dflt = "") => { const i = argv.indexOf(name); return i >= 0 && i + 1 < argv.length ? argv[i + 1] : dflt; };
const ACCESS = arg("--access-file"), OUT = arg("--out"), EXPLORE = argv.includes("--explore"), WANT_USER = arg("--user");
const KEEP = arg("--keep").split(",").filter((x) => /^\d+(\.\d+){2,3}$/.test(x));       // versions: no IP to withhold
const TIMEOUT = Math.max(5, Number(arg("--timeout", "150")) || 150);
const CHROME = arg("--chrome") || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BRAND = "goKaskad K-3";
const WIDTHS = [1440, 390];
const result = { ok: false, login: null, pages: [], version: null, errors: [], users_shown: null };

// ── the access file: only here, never echoed ──
export function parseAccess(text) {
  const out = { url: "", login: "", password: "" };
  for (const raw of String(text || "").split(/\r?\n/)) {
    const m = /^\s*([^:=]{1,40}?)\s*[:=]\s*(.*?)\s*$/.exec(raw);
    if (!m) continue;
    const k = m[1].toLowerCase(), v = m[2];
    if (!out.url && /адрес|address|url|panel|панел/.test(k) && /^https?:\/\//i.test(v)) out.url = v;
    else if (!out.login && /^(логин|login|user(name)?|пользователь)$/.test(k)) out.login = v;
    else if (!out.password && /^(пароль|password|pass)$/.test(k)) out.password = v;
  }
  if (!out.url) { const m = /https?:\/\/[^\s"'<>]+/i.exec(String(text || "")); if (m) out.url = m[0]; }
  return out;
}

// the masks of what may leave this process (the Python part masks again)
export function maskText(s, known = []) {
  let t = String(s == null ? "" : s);
  for (const k of known.filter((x) => x && x.length >= 4).sort((a, b) => b.length - a.length)) t = t.split(k).join("<masked>");
  return t.replace(/\b(https?|vless|vmess|trojan|ss|hy2|hysteria2|amneziawg|vpn|wg|awg|tt):\/\/[^\s"'<>]+/gi, "$1://<masked>")
    .replace(/\/p\/[A-Za-z0-9_-]{8,}/g, "/p/<masked>")
    .replace(/(^|[^\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])/g, (m, a, ip, off, str) => (/(?:верси\S*|version|K-3|\bv)\s*:?\s*$/i.test(str.slice(Math.max(0, off - 24), off + a.length)) ? m : a + "<ip>"))
    .replace(/\b(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}\b/g, (m) => (/\.(js|css|json|html|png|svg|mjs|woff2?)$/i.test(m) ? m : "<domain>"));
}

// What on a screen would leak → the reasons (none: the screenshot may be saved). Every occurrence is judged:
//  - a public IPv4 — a dotted quad is a version only right after «версия/version/выпуск/release/обновлен/update»,
//    «v» as a word or «K-3», after a version and an arrow («3.3.7.25 → 3.3.7.26»), or when it is one of `versions`;
//    «узел → 203.0.113.5» is an IP;
//  - a public IPv6 (2000::/3);
//  - a domain, but not a file name and not one of `allow` (the domains written in the panel's own scripts: the
//    product's words — stores, docs — never the owner's data); the reason names the TLDs only;
//  - the panel host, a /p/ token, a key link, a private key.
// Self-contained: it runs in the page as `(${leakReasons})(...)`.
export function leakReasons(txt, host = "", allow = [], versions = []) {
  const t = String(txt == null ? "" : txt), why = [];
  if (host && t.toLowerCase().includes(String(host).toLowerCase())) why.push("panel host");
  if (/\/p\/[A-Za-z0-9_-]{20,}/.test(t)) why.push("/p/ token");
  if (/\b(vless|vmess|trojan|hysteria2|hy2|tuic|amneziawg|wireguard|vpn|ss|tt|socks5?):\/\/[A-Za-z0-9]/i.test(t)) why.push("key link");
  if (/PrivateKey\s*=\s*\S/.test(t)) why.push("private key");
  const VER = /(?:верси\p{L}*|version|выпуск\p{L}*|release|обновлен\p{L}*|update\p{L}*|(?<![\p{L}\p{N}_])v|K-3)\s*:?\s*$/iu;
  const ARROW = /^\s*(?:→|->|—|–|-|\/|,)?\s*$/;
  let pub4 = 0, lastVerEnd = -1;
  for (const m of t.matchAll(/(?<!\d|\d\.)(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\d|\.\d)/g)) {
    const o = m.slice(1, 5).map(Number), at = m.index;
    if (o.some((x) => x > 255)) continue;
    const isVer = versions.includes(m[0]) || VER.test(t.slice(Math.max(0, at - 30), at)) ||
      (lastVerEnd >= 0 && at - lastVerEnd <= 6 && ARROW.test(t.slice(lastVerEnd, at)));
    if (isVer) { lastVerEnd = at + m[0].length; continue; }
    const priv = o[0] === 10 || o[0] === 127 || o[0] === 0 || (o[0] === 172 && o[1] >= 16 && o[1] <= 31) ||
      (o[0] === 192 && o[1] === 168) || (o[0] === 100 && o[1] >= 64 && o[1] <= 127) || (o[0] === 169 && o[1] === 254) || o[0] >= 224;
    if (!priv) pub4++;
  }
  if (pub4) why.push("public IP");
  let pub6 = 0;
  for (const m of t.matchAll(/(?<![\p{L}\p{N}_:.])((?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4})(?![\p{L}\p{N}_:]|\.\d)/giu)) {
    let h;
    try { h = new URL("http://[" + m[1] + "]/").hostname.replace(/^\[|\]$/g, ""); } catch (e) { continue; }
    const first = parseInt(h.split(":")[0] || "0", 16);
    if (first >= 0x2000 && first <= 0x3fff) pub6++;
  }
  if (pub6) why.push("public IPv6");
  const FILE = /\.(m?js|css|json|html?|png|svg|jpe?g|gif|webp|ico|woff2?|ttf|conf|service|timer|socket|target|log|txt|py|sh|md|ya?ml|toml|zip|gz|tgz|tar|deb|rpm|apk|exe|msi|dmg|pkg|ipa|bin|csv|pdf|lock|pid|env|ini|cfg|bak|key|pem|crt|sock)$/i;
  const ok = new Set(allow.map((x) => String(x).toLowerCase()));
  const tlds = new Set();
  for (const m of t.matchAll(/(?<![\p{L}\p{N}_-])((?:[a-z0-9а-яё](?:[a-z0-9а-яё-]{0,61}[a-z0-9а-яё])?\.)+([a-z]{2,24}|рф|рус|онлайн|сайт|москва|xn--[a-z0-9-]{2,30}))(?![\p{L}\p{N}_-]|\.[\p{L}\p{N}])/giu)) {
    const d = m[1].toLowerCase();
    if (FILE.test(d) || ok.has(d)) continue;
    tlds.add("." + m[2].toLowerCase());
  }
  if (tlds.size) why.push("domain (" + [...tlds].slice(0, 4).join(", ") + ")");
  return why;
}

if (process.argv[1] && process.argv[1].endsWith("k3_live_smoke_ui.mjs")) await main();

async function main() {
  let said = false;
  const say = () => { if (!said) { said = true; process.stdout.write(JSON.stringify(result) + "\n"); } };
  let acc;
  try { acc = parseAccess(readFileSync(ACCESS, "utf8")); } catch (e) { result.errors.push("access file unreadable"); say(); process.exit(2); }
  if (!acc.url || !acc.password) { result.errors.push("access file: no panel address or password"); say(); process.exit(2); }
  const u = new URL(acc.url);
  const known = [u.host, u.hostname, u.pathname.length > 2 ? u.pathname : "", acc.password, u.href].filter(Boolean);
  const mask = (s) => maskText(s, known);
  if (OUT) mkdirSync(OUT, { recursive: true });
  const prof = mkdtempSync(join(tmpdir(), "k3smoke-ui-"));
  const chrome = spawn(CHROME, ["--headless=new", "--use-mock-keychain", "--password-store=basic", "--remote-debugging-port=0",
    "--user-data-dir=" + prof, "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
    "--disable-background-networking", "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
  // B8: Chrome dies with its whole group; the profile is removed only after Chrome has exited (it writes until then),
  // with pauses between tries; the session is closed on every way out that had a login (end, signal, timeout)
  let chromeGone = false, stopped = false, closing = false, logout = null;
  chrome.on("exit", () => { chromeGone = true; });
  const sleepSync = (ms) => Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
  const killChrome = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* gone */ } } };
  const stop = () => {                                       // sync: also the last word of process "exit"
    if (stopped) return; stopped = true;
    killChrome();
    for (let i = 0; i < 25 && existsSync(prof); i++) {
      try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* Chrome still writing */ }
      if (existsSync(prof)) sleepSync(200);
    }
    if (existsSync(prof)) result.errors.push("the temp Chrome profile could not be removed");
  };
  process.on("exit", stop);
  const sleep = (ms) => new Promise((ok) => setTimeout(ok, ms));
  async function finish(code, why) {
    if (closing) return; closing = true;
    if (why) result.errors.push(why);
    if (logout && result.login && result.logout === undefined) {
      result.logout = await Promise.race([logout().catch(() => null), sleep(5000).then(() => null)]);
    }
    killChrome();
    if (!chromeGone) await Promise.race([new Promise((ok) => chrome.once("exit", ok)), sleep(3000)]);
    stop();
    say();
    process.exit(code);
  }
  for (const s of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(s, () => { finish(3, "stopped by " + s); });
  setTimeout(() => { finish(3, `timeout ${TIMEOUT} s`); }, TIMEOUT * 1000).unref();
  async function target() {
    for (let i = 0; i < 100; i++) {
      try {
        const port = Number(readFileSync(join(prof, "DevToolsActivePort"), "utf8").split("\n")[0]);
        const l = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
        const p = l.find((x) => x.type === "page"); if (p) return p.webSocketDebuggerUrl;
      } catch (e) { /* still starting */ }
      await sleep(150);
    }
    throw new Error("chrome did not start");
  }
  let wsUrl;
  try { wsUrl = await target(); } catch (e) { await finish(2, mask(e.message)); return; }
  const ws = new WebSocket(wsUrl);
  await new Promise((ok) => ws.addEventListener("open", ok));
  let seq = 0; const wait = new Map(); let consoleErr = [];
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && wait.has(m.id)) { wait.get(m.id)(m); wait.delete(m.id); return; }
    if (m.method === "Runtime.consoleAPICalled" && (m.params.type === "error" || m.params.type === "assert")) {
      consoleErr.push("console: " + (m.params.args || []).map((a) => a.value !== undefined ? String(a.value) : (a.description || "")).join(" ").slice(0, 200));
    } else if (m.method === "Runtime.exceptionThrown") {
      const d = m.params.exceptionDetails || {};
      consoleErr.push("exception: " + String((d.exception && d.exception.description) || d.text || "").split("\n")[0].slice(0, 200));
    } else if (m.method === "Log.entryAdded" && m.params.entry && m.params.entry.level === "error") {
      consoleErr.push("log: " + String(m.params.entry.text || "").slice(0, 200));
    }
  });
  const cdp = (method, params = {}) => new Promise((ok, bad) => { const id = ++seq; wait.set(id, (m) => (m.error ? bad(new Error(method + ": " + m.error.message)) : ok(m.result))); ws.send(JSON.stringify({ id, method, params })); });
  const js = async (expr) => { const r = await cdp("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) throw new Error("js: " + String(r.exceptionDetails.text || "").slice(0, 120)); return r.result.value; };
  async function until(expr, ms = 15000) { const end = Date.now() + ms; while (Date.now() < end) { try { if (await js(expr)) return true; } catch (e) { /* navigating */ } await sleep(150); } return false; }
  async function untilValue(expr, ms = 5000) { const end = Date.now() + ms; while (Date.now() < end) { try { const v = await js(expr); if (v) return v; } catch (e) { /* navigating */ } await sleep(150); } return null; }
  // close the session on the node (the cookie of a temp profile would die anyway; the server forgets it now)
  logout = () => js(`(async () => { const base = location.pathname.replace(/[^/]*$/, "") || "/";
    const r = await fetch(base + "api/logout", { method: "POST", headers: { "X-Kaskad-Admin": "1", "Content-Type": "application/json", Accept: "application/json" }, body: "{}", credentials: "same-origin" });
    return r.status; })()`);
  const metrics = (w) => cdp("Emulation.setDeviceMetricsOverride", { width: w, height: w < 768 ? 844 : 900, deviceScaleFactor: 1, mobile: w < 768 });
  try {
    await cdp("Page.enable"); await cdp("Runtime.enable"); await cdp("Log.enable");
    // «Режим стрима» in this temp profile only: the panel masks addresses, keys and links itself
    await cdp("Page.addScriptToEvaluateOnNewDocument", { source: 'try { localStorage.setItem("kaskad.stream", "1"); } catch (e) {}' });
    await metrics(1440);
    await cdp("Page.navigate", { url: acc.url });
    const LOGIN = `!!document.querySelector('#loginHost:not([hidden]) input[name="password"]')`;
    const APP = `(() => { const p = document.querySelector('.gx-page:not([hidden])'); const h = document.querySelector('#loginHost'); return !!p && p.children.length > 0 && (!h || h.hidden); })()`;
    if (!(await until(`${LOGIN} || ${APP}`, 30000))) throw new Error("the panel did not load (no login form, no page)");
    if (await js(LOGIN)) {
      const focus = (sel) => js(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return false; e.focus(); e.value = ""; return true; })()`);
      if (acc.login && await focus('#loginHost input[name="username"]')) await cdp("Input.insertText", { text: acc.login });
      if (!(await focus('#loginHost input[name="password"]'))) throw new Error("no password field");
      await cdp("Input.insertText", { text: acc.password });
      await cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
      await cdp("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13 });
      const okLogin = await until(APP, 25000);
      if (!okLogin) {
        const why = await js(`(() => { const e = document.querySelector('.kk-login__err:not([hidden])'); return e ? e.textContent.trim().slice(0, 120) : ""; })()`).catch(() => "");
        result.login = { ok: false, detail: why ? "refused: " + mask(why) : "no page after the login" };
        throw new Error("login failed (one attempt only: the panel bans repeated misses)");
      }
      result.login = { ok: true, detail: "logged in" };
    } else {
      result.login = { ok: true, detail: "no password asked" };
    }
    await sleep(800);
    consoleErr = [];
    const READY = `(() => { const p = document.querySelector('.gx-page:not([hidden])'); return !!p && p.children.length > 0 && !p.querySelector('.gx-skel, .gx-loader, #schemeBox:empty, .kg-loading:not([hidden])'); })()`;
    // the screen text (with the values of the fields) judged by leakReasons in the page itself
    const LEAK = (host) => `(${leakReasons.toString()})(document.body.innerText + " " + [...document.querySelectorAll("input,textarea")].map((e) => e.value).join(" "), ${JSON.stringify(host)}, window.__k3allow || [], ${JSON.stringify([...KEEP, result.version].filter(Boolean))})`;
    // the domains written in the panel's own scripts (same origin, static files) → window.__k3allow; new scripts only
    const ALLOW = `(async () => {
      const seen = window.__k3seen || (window.__k3seen = new Set()), allow = new Set(window.__k3allow || []);
      const urls = [...document.scripts].map((e) => e.src).concat(performance.getEntriesByType("resource").filter((e) => e.initiatorType === "script").map((e) => e.name))
        .filter((x) => { try { const q = new URL(x); return q.origin === location.origin && /\\.m?js$/.test(q.pathname); } catch (e) { return false; } });
      for (const x of urls) {
        if (seen.has(x)) continue; seen.add(x);
        try { const t = await (await fetch(x, { credentials: "same-origin" })).text();
          for (const m of t.matchAll(/(?:[a-z0-9а-яё](?:[a-z0-9а-яё-]{0,61}[a-z0-9а-яё])?\\.)+(?:[a-z]{2,24}|рф|рус|онлайн|сайт|москва)(?![a-z0-9а-яё-])/giu)) allow.add(m[0].toLowerCase());
        } catch (e) { /* not this one */ }
      }
      window.__k3allow = [...allow]; return window.__k3allow.length; })()`;
    const HSCROLL = `(() => { const w = window.innerWidth; const sw = Math.max(document.documentElement.scrollWidth, document.body.scrollWidth); return sw > w + 1 ? sw - w : 0; })()`;
    const VERSION = `(() => { const m = /(?:Версия|Version)\\s+(\\d+\\.\\d+\\.\\d+(?:\\.\\d+)?)/.exec(document.body.innerText) || /(?:Версия|Version)\\s+(\\d+\\.\\d+\\.\\d+(?:\\.\\d+)?)/.exec(document.body.textContent); return m ? m[1] : null; })()`;
    const BRANDQ = `(() => document.body.innerText.includes(${JSON.stringify(BRAND)}) || document.title.includes(${JSON.stringify(BRAND)}))()`;
    // the key element of each page (visible text of the page itself, not of the menu)
    const PAGE_TXT = `(() => { const p = document.querySelector('.gx-page:not([hidden])'); return p ? p.innerText : ""; })()`;
    const KEYS = {
      overview: `(() => { const t = ${PAGE_TXT}; const ok = t.length > 200; return { ok, detail: ok ? "overview drawn" : "overview nearly empty" }; })()`,
      people: `(() => { const p = document.querySelector('.gx-page:not([hidden])'); if (!p) return { ok: false, detail: "no page" };
        const rows = [...p.querySelectorAll('[data-uid], [data-user], .kk-pp-row, .kk-person, tr[data-id^="u-"], [data-id^="u-"]')].filter((e) => e.offsetParent);
        const ids = new Set(rows.map((e) => e.dataset.uid || e.dataset.user || e.dataset.id).filter(Boolean));
        return { ok: ids.size > 0, count: ids.size, detail: ids.size + " users shown" }; })()`,
      exits: `(() => { const t = ${PAGE_TXT}; const work = (t.match(/работает|works|working/gi) || []).length; const labelled = (t.match(/\\b\\d{1,4}[\\s\\u00a0]?(мс|ms)(?![\\w\\u0400-\\u04ff])/g) || []).length;
        // Current table: TCP / HTTP, with units in the heading. Only actual latency cells count.
        const pairs = [...document.querySelectorAll('.gx-page:not([hidden]) .gx-xt__c[data-ck="rtt"]')].filter((e) =>
          e.offsetWidth && /^(?:UDP|—|\\d+)\\s*\\/\\s*(?:—|\\d+)$/.test(e.innerText.trim()) && /\\d/.test(e.innerText)).length;
        const rtt = pairs || labelled;
        const phone = window.innerWidth < 768;   // the phone list is dense by design: the RTT is in the exit's sheet
        return { ok: work > 0 && (rtt > 0 || phone), detail: work + " «работает», " + (phone ? "list rows" : rtt + " RTT values") }; })()`,
      rules: `(() => { const t = ${PAGE_TXT}; const ok = /Россия напрямую|Russia direct/i.test(t); return { ok, detail: ok ? "«Россия напрямую» shown" : "no profile «Россия напрямую» on the page" }; })()`,
      scheme: `(() => { const p = document.querySelector('.gx-page:not([hidden])'); if (!p) return { ok: false, detail: "no page" };
        const phone = window.innerWidth < 768;
        // The current phone view is a list on the scheme page itself, outside #schemeBox.
        if (phone && p.dataset?.page === 'scheme' && p.querySelector('.kk-msearch')) {
          const count = p.querySelectorAll('.gx-msec .kk-mrow2').length;
          if (count && p.querySelector('.gx-mlist .gx-mrow')) return { ok: true, detail: "scheme phone list (" + count + " devices)" };
        }
        const mlist = phone && p.querySelector('#schemeBox .gx-mlist, #schemeBox .gx-empty');
        if (mlist) return { ok: true, detail: "scheme phone list (" + p.querySelectorAll('#schemeBox .gx-mlist__i').length + " chains)" };
        const g = p.querySelector('svg, canvas'); const n = p.querySelectorAll('svg *').length; return { ok: !!g && n > 20, detail: g ? "scheme drawn (" + n + " svg nodes)" : "no scheme graphic" }; })()`,
      settings: `(() => { const t = ${PAGE_TXT}; const ok = t.length > 200; return { ok, detail: ok ? "settings drawn" : "settings nearly empty" }; })()`,
    };
    const PAGES = [["overview", "Обзор", "#overview"], ["people", "Пользователи", "#people"], ["exits", "Выходы › Все выходы", "#exits?tab=list"],
      ["rules", "Правила", "#rules"], ["scheme", "Схема", "#scheme"], ["settings", "Настройки", "#settings"]];
    const shot = async (name, rec) => {
      await js(ALLOW);
      const leak = await js(LEAK(u.hostname));
      if (leak.length) { rec.shot = null; rec.withheld = leak; return; }
      if (!OUT) return;
      const png = await cdp("Page.captureScreenshot", { format: "png" });
      const file = join(OUT, `ui-${name}.png`);
      writeFileSync(file, Buffer.from(png.data, "base64"));
      rec.shot = `ui-${name}.png`;
    };
    const explore = async () => (EXPLORE ? mask(await js(`(() => { const p = document.querySelector('.gx-page:not([hidden])'); if (!p) return "";
      const cls = {}; p.querySelectorAll('*').forEach((e) => { for (const c of e.classList) cls[c] = (cls[c] || 0) + 1; if (e.dataset) for (const k of Object.keys(e.dataset)) cls['data-' + k] = (cls['data-' + k] || 0) + 1; });
      return JSON.stringify(Object.entries(cls).sort((a, b) => b[1] - a[1]).slice(0, 60)) + " || " + p.innerText.slice(0, 500); })()`)) : undefined);
    // B3: the panel's own race (app.js renderShell() takes lastLayout from matchMedia before the resize handler runs
    // applyLook()): a page opened right after a width change can stay in the old layout (at 1440 a phone layout has no
    // sidebar — no «Версия»). So: the width set → wait for the width AND the panel's phone/desktop flag; not switched
    // in 5 s → noted (WARN) and the page reloaded at this width.
    const layoutIs = (w) => `(innerWidth === ${w} && document.documentElement.dataset.device === ${JSON.stringify(w < 700 ? "phone" : "desktop")})`;
    async function setWidth(w, rec, canReload = true) {
      await metrics(w);
      if (await until(layoutIs(w), 5000)) return;
      rec.layout = `did not switch to ${w < 700 ? "phone" : "desktop"} in 5 s`;
      if (!canReload) return;
      await cdp("Page.reload", {});
      await sleep(300);
      rec.layout += (await until(`${layoutIs(w)} && ${APP}`, 20000)) ? ", reloaded" : ", not even after a reload";
    }
    for (const [id, title, hash] of PAGES) {
      for (const w of WIDTHS) {
        consoleErr = [];
        const rec = { id, title, width: w };
        await setWidth(w, rec);
        await js(`location.hash = ${JSON.stringify(hash)}; true`);
        await sleep(300);
        rec.ready = await until(READY, 15000);
        await sleep(900);
        try {
          rec.key = await js(KEYS[id]);
          if (w === 1440) { rec.brand = await js(BRANDQ); rec.version = await untilValue(VERSION, 5000); if (rec.version && !result.version) result.version = rec.version; }
          rec.hscroll = await js(HSCROLL);
          if (id === "people" && rec.key && typeof rec.key.count === "number" && w === 1440) result.users_shown = rec.key.count;
          rec.explore = await explore();
          await shot(`${id}-${w}`, rec);
        } catch (e) { rec.error = mask(e.message); }
        rec.console = [...new Set(consoleErr.map(mask))].slice(0, 6);
        result.pages.push(rec);
      }
    }
    // «Выдать настройки» › «Подписка» of the first user who has it
    {
      consoleErr = [];
      const rec = { id: "give-sub", title: "Выдать настройки › Подписка", width: 1440 };
      await setWidth(1440, rec);
      await js(`location.hash = "#people"; true`);
      await until(READY, 15000); await sleep(800);
      const opened = await js(`(() => {
        const p = document.querySelector('.gx-page:not([hidden])'); if (!p) return "no page";
        const b = [...p.querySelectorAll('button')].filter((x) => x.offsetParent && !x.disabled && /Выдать настройки|Give settings|Issue settings/i.test((x.getAttribute('aria-label') || '') + ' ' + (x.title || '') + ' ' + x.textContent));
        if (!b.length) return "no «Выдать настройки» button";
        const want = ${JSON.stringify(WANT_USER)};
        const row = (x) => x.closest('[data-id], tr, li, .gx-xt__r') || x.parentElement;
        const pick = (want && b.find((x) => (row(x).innerText || "").split("\\n").some((l) => l.trim() === want))) || b[0];
        pick.click(); return ""; })()`);
      if (opened) { rec.key = { ok: false, detail: opened }; }
      else {
        const SUB_READY = `!document.querySelector('.kk-iss .gx-skel, .kk-iss .gx-skel__r, .kk-iss .gx-loader')`;
        const dlg = await until(`!!document.querySelector('.kk-iss [data-qr-pick="sub"][aria-selected="true"]')`, 15000);
        if (dlg) await until(SUB_READY, 15000);
        await sleep(300);
        // Desktop detection may select Other or Linux. Check the iOS order on the iOS tab.
        const IOS = '.kk-iss [data-plat="ios"]';
        if (dlg && await until(`!!document.querySelector('${IOS}:not(:disabled)')`, 5000)) {
          await js(`(() => { const b = document.querySelector('${IOS}'); if (b.getAttribute("aria-checked") !== "true") b.click(); })()`);
          await until(`!!document.querySelector('${IOS}[aria-checked="true"]') && (${SUB_READY})`, 10000);
        }
        const SUBQ = `(() => { const d = document.querySelector('.kk-iss'); if (!d) return { ok: false, detail: "no dialog" };
          const sel = d.querySelector('[data-qr-pick="sub"][aria-selected="true"]');
          if (!d.querySelector('[data-plat="ios"][aria-checked="true"]')) return { ok: false, detail: "iOS platform not selected" };
          const panel = d.querySelector('.kk-iss__tb') || d;
          const names = [...panel.querySelectorAll('.gs-app')].filter((e) => e.offsetParent).map((e) => ((e.querySelector('.gs-app__n b') || e).innerText || "").trim().split("\\n")[0].trim().slice(0, 30)).filter(Boolean);
          const low = names.map((x) => x.toLowerCase()), incy = low.indexOf("incy"), karing = low.indexOf("karing");
          const ok = !!sel && incy === 0 && (karing < 0 || karing === 1);
          return { ok, names: names.slice(0, 8),
            detail: (sel ? "tab «Подписка» open" : "tab «Подписка» not selected") + ", apps: " + (names.slice(0, 4).join(" → ") || "none") +
              (ok ? "" : incy !== 0 ? " (incy is not first)" : " (Karing is not right after incy)") }; })()`;
        rec.key = dlg ? await js(SUBQ) : { ok: false, detail: "the dialog did not open on «Подписка»" };
        rec.hscroll = await js(HSCROLL);
        rec.explore = EXPLORE ? mask(await js(`(() => { const d = document.querySelector('.kk-iss'); if (!d) return ""; const cls = {}; d.querySelectorAll('*').forEach((e) => { for (const c of e.classList) cls[c] = (cls[c] || 0) + 1; }); return JSON.stringify(Object.entries(cls).sort((a, b) => b[1] - a[1]).slice(0, 50)) + " || " + d.innerText.slice(0, 600); })()`)) : undefined;
        await shot("give-sub-1440", rec);
        rec.console = [...new Set(consoleErr.map(mask))].slice(0, 6);
        result.pages.push(rec);
        consoleErr = [];
        const rec2 = { id: "give-sub", title: "Выдать настройки › Подписка", width: 390 };
        await setWidth(390, rec2, false);                        // the dialog stays open: no reload here
        await until(SUB_READY, 15000); await sleep(300);
        rec2.key = await js(SUBQ);
        rec2.hscroll = await js(HSCROLL);
        await shot("give-sub-390", rec2);
        rec2.console = [...new Set(consoleErr.map(mask))].slice(0, 6);
        result.pages.push(rec2);
      }
      if (opened) { rec.console = [...new Set(consoleErr.map(mask))].slice(0, 6); result.pages.push(rec); }
    }
    result.ok = true;
  } catch (e) {
    result.errors.push(mask(e.message));
  }
  await finish(result.ok ? 0 : 1);                           // logout, Chrome stopped, profile removed, JSON
}
