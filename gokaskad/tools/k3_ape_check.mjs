// Проверка контекстной видеопомощи на локальной статике панели в отдельном профиле Chrome.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3ape-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_ape_check: время вышло"); process.exit(3); }, 240000).unref();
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
const gotoTab = async (hash, stage) => {
  await js("location.hash = " + JSON.stringify(hash));
  await until(has('#head .kk-ape-btn[data-ape-stage="' + stage + '"]'), 4000);
};
const close = async () => {
  await click(".kk-ape-open .gx-close");
  await until("!" + has(".kk-ape-open"));
};
const hook = `(() => {
  const original = window.KASKAD_MOCK.fetch;
  window.apeCalls = [];
  window.KASKAD_MOCK.fetch = async (url, init) => {
    const u = new URL(url, location.href);
    if (!u.pathname.endsWith("/api/gw/media")) return original(url, init);
    const {stage, check, lang} = Object.fromEntries(u.searchParams);
    window.apeCalls.push([stage, check || "", lang]);
    if (stage === "device") await new Promise((ok) => setTimeout(ok, 250));
    const clips = stage === "ape" ? [{ stage:"limits", title:"Test quota", ready:false }] :
      [{stage, ready:stage !== "limits", sources:[{src:"api/gw/media/q42-" + lang + "-h264?v=fed123", type:"video/mp4"}]}];
    return new Response(JSON.stringify({clips}), {status:200});
  };
})()`;
// The hosting dialog must keep provider errors distinct from a transport outage.
// A quote is read-only, even while the panel is switching tabs or accounts.
async function checkEstimate(lang) {
  const primary = ".gx-dlg__foot button:last-child";
  await until(has(".hp-aeza .hp-cta .hp-buttons button:nth-child(2)"));
  await click(".hp-aeza .hp-cta .hp-buttons button:nth-child(2)");
  await js(String.raw`(() => {
    const original = window.KASKAD_MOCK.fetch;
    window.estimateCalls = [];
    window.KASKAD_MOCK.fetch = (url, init) => {
      const path = new URL(url, location.href).pathname;
      if (/exit-providers\/(request|decision|estimate)$/.test(path)) {
        window.estimateCalls.push(path.split("/").pop());
        if (window.estimateCalls.length === 1)
          return Promise.resolve(new Response(JSON.stringify({ok:false,code:"login_required"}), {status:200}));
      }
      return original(url, init);
    };
    const task = [...document.querySelectorAll(".hp-form button")].find(b=>/Тарифы и заказ VPS|VPS plans and orders/.test(b.textContent));
    if (!task) throw Error("No VPS plan action in the Aeza account menu");
    task.click();
  })()`);
  await click(primary);
  await until(has(".hp-estimate .gx-hint--bad"));
  const txt = () => js("document.querySelector('.hp-estimate').textContent");
  assert.match(await txt(), lang === "ru" ? /ключ API Aeza/ : /Aeza API key/);
  await click(primary);
  await until(has(".hp-estimate select"));
  await click(primary);
  await until("document.querySelector('.hp-estimate').textContent.includes('EUR')");
  assert.equal(await js("document.querySelectorAll('.hp-estimate select')[1].value"), "hour");
  assert.match(await txt(), lang === "ru" ? /0,02 EUR/ : /0\.02 EUR/);
  await js("const term = document.querySelectorAll('.hp-estimate select')[1]; term.value='month'; term.dispatchEvent(new Event('change'))");
  assert.doesNotMatch(await txt(), /EUR/);
  await click(primary);
  await until("document.querySelector('.hp-estimate').textContent.includes('EUR')");
  assert.match(await txt(), lang === "ru" ? /4,75 EUR/ : /4\.75 EUR/);
  await js("document.querySelector('.hp-estimate input').dispatchEvent(new Event('input'))");
  assert.doesNotMatch(await txt(), /EUR/);
  assert.deepEqual(await js("window.estimateCalls"), ["estimate", "estimate", "estimate", "estimate"]);
  await click(".gx-dlg .gx-close");
  await until("!" + has(".hp-estimate"));
}

for (const [width, lang, theme] of [[1280,"ru","light"],[390,"en","dark"]]) {
  await cdp("Emulation.setDeviceMetricsOverride", {width, height:844, deviceScaleFactor:1, mobile:width < 700});
  await cdp("Page.navigate", {url: BASE + "/index.html?mock=1&still=1&init=" + lang});
  await until("!!window.KASKAD_MOCK");
  await js(`localStorage.clear(); localStorage.setItem("kaskad-appearance-v1", JSON.stringify({ v:3, theme:"${theme}" }))`);
  await cdp("Page.navigate", {url: BASE + "/index.html?mock=1&still=1&lang=" + lang + "#settings?tab=look"});
  await until(has('.kk-ape-toggle[aria-checked="true"]'));
  await js(hook);
  assert.equal(await js("document.documentElement.scrollWidth <= innerWidth"), true);
  assert.equal(await js("document.querySelector('#head .kk-ape-btn').dataset.apeStage"), "look");
  assert.equal(await js("document.querySelector('#head .kk-ape-btn svg').getBoundingClientRect().width > 0"), true);
  await click("#head .kk-ape-btn");
  await until(has(".kk-ape-player video"));
  assert.deepEqual(await js("apeCalls"), [["ape","0",lang],["look","",lang]]);
  assert.equal(await js("document.querySelector('.kk-ape-player video').paused && document.querySelector('.kk-ape-player video').preload === 'none'"), true);
  assert.equal(await js("new Set([...document.querySelectorAll('.kk-ape-row')].map(b=>b.dataset.apeStage)).size"), 49);
  assert.equal(await js("document.querySelector('.kk-ape-row').getAttribute('aria-current')"), "true");
  assert.equal(await js("document.querySelector('.kk-ape-title').textContent"), lang === "ru" ? "Вид и режим новичка" : "Customize your panel");
  assert.equal(await js("[...document.querySelectorAll('.kk-ape-grid,.kk-ape-open .gx-dlg__body')].every(n => n.scrollWidth <= n.clientWidth+1)"), true);
  await click('.kk-ape-row[data-ape-stage="device"]');
  await js("const s = document.querySelector('.kk-ape-search'); s.value = 'Test quota'; s.dispatchEvent(new Event('input'))");
  assert.equal(await js("document.querySelectorAll('.kk-ape-row:not([hidden])').length"), 1);
  await click('.kk-ape-row[data-ape-stage="limits"]');
  await sleep(400);
  assert.equal(await js(has(".kk-ape-player video")), false);
  assert.equal(await js("document.querySelector('.kk-ape-steps').textContent.length > 40"), true);
  await click(".kk-ape-player button");
  assert.deepEqual(await js("apeCalls.slice(-2)"), [["limits","",lang],["limits","",lang]]);
  await close();
  await click(".kk-ape-toggle");
  assert.equal(await js("document.querySelector('#head .kk-ape-btn').getClientRects().length"), 0);
  await cdp("Page.reload");
  await sleep(300);
  await until(has('.kk-ape-toggle[aria-checked="false"]'));
  await js(hook);
  await click(".kk-ape-toggle");
  await gotoTab("settings?tab=bot", "bot");
  await until(has(".w2-aio-toggle"));
  assert.equal(await js("document.querySelectorAll('.w2-aio-toggle[aria-expanded=false]').length"), 3);
  for (const id of ["assistant", "clients", "voice"]) {
    const toggle = '.w2-aio-toggle[aria-controls^="aio-' + id + '-body"]';
    const body = 'document.getElementById("aio-' + id + '-body")';
    await click(toggle);
    assert.equal(await js(body + ".getClientRects().length > 0"), true);
    if (id === "clients") {
      await until(has(".w2-mcp-table__act button"));
      await js(`document.querySelector(".w2-mcp-table strong").textContent = "client".repeat(10)`);
      await until(`(() => {
        const wrap = document.querySelector(".w2-mcp-table-wrap");
        const revoke = wrap.querySelector(".w2-mcp-table__act button");
        if (!revoke || wrap.scrollWidth > wrap.clientWidth + 1) return false;
        const box = wrap.getBoundingClientRect(), btn = revoke.getBoundingClientRect();
        return btn.width > 0 && revoke.offsetHeight >= 44 && btn.left >= box.left && btn.right <= box.right;
      })()`, 3000);
    }
    await click(toggle);
    assert.equal(await js(body + ".getClientRects().length"), 0);
  }
  await until(has('.kk-ape[data-ape-stage="mcp"] button'));
  assert.deepEqual(await js("apeCalls"), []);
  await click('.kk-ape[data-ape-stage="mcp"] button');
  await until(has(".kk-ape-player video"));
  assert.deepEqual(await js("apeCalls.at(-1)"), ["mcp","",lang]);
  await close();
  await gotoTab("settings?tab=integrations", "api");
  await until(has('.kk-ape[data-ape-stage="webhooks"] button'));
  await click('.kk-ape[data-ape-stage="webhooks"] button');
  await until(has(".kk-ape-player video"));
  assert.deepEqual(await js("apeCalls.at(-1)"), ["webhooks","",lang]);
  await close();
  await gotoTab("settings?tab=backup", "backup");
  await js(`window.apeForm = KaskadPanel.openDialog({ape:"restore",title:"Copy",blocks:[KaskadPanel.el("input",{id:"draft",value:"unsaved"})]}); true`);
  await click(".gx-dlg .kk-ape-btn");
  await until(has(".kk-ape-player video"));
  assert.deepEqual(await js("apeCalls.at(-1)"), ["restore","",lang]);
  await cdp("Input.dispatchKeyEvent",{type:"keyDown",key:"Escape",code:"Escape",windowsVirtualKeyCode:27});
  await until("!" + has(".kk-ape-open"));
  assert.equal(await js("document.querySelector('#draft').value"), "unsaved");
  await js("apeForm.close()");
  await click('[data-find="settings.import"]');
  await until(has('.gx-dlg .kk-ape-btn[data-ape-stage="restore"]'));
  await click(".gx-dlg .gx-close");
  await js("KaskadPanel.loadPart('auto-migrate').then(pt => {pt.open(); return true;})");
  await until(has('#migrateDialog .kk-ape-btn[data-ape-stage="migrate"]'));
  await click("#migrateDialog .kk-ape-btn");
  await until(has(".kk-ape-player video"));
  assert.deepEqual(await js("apeCalls.at(-1)"), ["migrate","",lang]);
  await close();
  await click("#migrateDialog .gx-close");
  for (const [section, tabs] of Object.entries({
    overview: {sum:"summary",health:"health",events:"events",now:"check",history:"history"},
    forwards: {"":"forwards"}, inbounds: {"":"inbounds"},
    people: {"":"people",pgroups:"people-groups",templates:"templates"},
    exits: {keys:"keys",partners:"partners",default:"default",list:"exitlist",groups:width < 700 ? "exitlist" : "groups",ru:"internal"},
    rules: {profile:"profile",block:"blocking","rules-lists":"rules",trace:"trace"},
    scheme: {"":"map"},
    settings: {gateway:"gateway",addresses:"addresses",site:"site",health:"monitor",time:"time",
      storage:"storage",notify:"notifications",github:"github",look:"look",access:"access",about:"about"}
  })) {
    for (const [tab, stage] of Object.entries(tabs)) {
      await gotoTab(section + (tab ? "?tab=" + tab : ""), stage);
      if (stage === "partners") await checkEstimate(lang);
      assert.equal(await js("document.documentElement.scrollWidth <= innerWidth"), true, section + "/" + tab);
    }
  }
  await gotoTab("inbounds?focus=vless", "xray");
}
assert.deepEqual(errs, []);
console.log("OK");
process.exit(0);
