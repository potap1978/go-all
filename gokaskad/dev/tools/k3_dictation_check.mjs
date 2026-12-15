// Browser-only speech input check. An oscillator supplies the audio, HTTP stays on loopback.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.argv[2], CHROME = process.argv[3];
const prof = mkdtempSync(join(tmpdir(), "k3dictation-"));
const chrome = spawn(CHROME, ["--headless=new", "--autoplay-policy=no-user-gesture-required", "--use-fake-device-for-media-stream", "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1", "--use-mock-keychain", "--password-store=basic",
  "--remote-debugging-port=0", "--user-data-dir=" + prof, "--no-first-run",
  "--hide-scrollbars", "--window-size=1440,900", "about:blank"], { stdio: "ignore", detached: true });
const stop = () => { try { process.kill(-chrome.pid, "SIGKILL"); } catch (e) { try { chrome.kill("SIGKILL"); } catch (x) { /* нет */ } } try { rmSync(prof, { recursive: true, force: true }); } catch (e) { /* нет */ } };
process.on("exit", stop);
setTimeout(() => { console.error("k3_dictation_check: время вышло"); process.exit(3); }, 240000).unref();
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

const timings = [];
const click = (sel) => js("document.querySelector(" + JSON.stringify(sel) + ").click()");
const hook = `(async () => {
  window.testSpeech = {uploads: [], prompts: [], delay: 25};
  const st = window.testSpeech;
  const original = window.KASKAD_MOCK.fetch;
  window.KASKAD_MOCK.fetch = async (url, init) => {
    const path = new URL(url, location.href).pathname;
    if (path.endsWith("/ai/chat")) {
      st.prompts.push(JSON.parse(init.body));
      return Response.json({ok:true, reply:"ok"});
    }
    if (path.endsWith("/ai/status")) {
      return Response.json({ok:true, configured:true, config:{provider:"openai",mode:"helper"},
        voice:{available:true,chatgpt_dictation:window.innerWidth > 700}});
    }
    return original(url, init);
  };
  const get = window.fetch;
  window.fetch = async (url, init) => {
    const u = new URL(url,location.href);
    if (!u.pathname.endsWith("/ai/transcribe")) return get(url,init);
    const b = init.body;
    st.uploads.push([u.searchParams.get("draft"), b.type, await b.slice(0,4).text()]);
    const text = "phrase " + st.uploads.length;
    await new Promise(ok => setTimeout(ok,st.delay));
    return Response.json({ok:true,text});
  };
  const audio = new AudioContext();
  const tone = audio.createOscillator();
  tone.start();
  navigator.mediaDevices.getUserMedia = async () => {
    const sink = audio.createMediaStreamDestination();
    tone.connect(sink);
    st.stream = sink.stream;
    return sink.stream;
  };
  window.KaskadAiPopup.open();
  await window.KaskadAiPopup.refreshStatus(false);
})()`;
for (const [width,lang] of [[1440,"ru"],[390,"en"]]) {
  await cdp("Emulation.setDeviceMetricsOverride", {width,height:844,deviceScaleFactor:1,mobile:width < 700});
  await cdp("Page.navigate", {url: BASE + "/index.html?mock=1&still=1&lang=" + lang + "#settings?tab=bot"});
  await until("!!window.KaskadAiPopup && !!document.querySelector('#aiToggleBtn') && !!window.KASKAD_MOCK");
  await js(hook);
  await js("document.querySelector('#aiInput').value='Start'");
  const started = Date.now();
  await click("#aiMicBtn");
  await until("document.querySelector('#aiInput').value === 'Start phrase 1'", 7000);
  timings.push(["panel",lang,Date.now()-started]);
  assert.equal(await js("document.querySelector('#aiInput').readOnly"),false);
  assert.equal(await js("testSpeech.stream.active"),true);
  assert.equal(await js("document.querySelector('#aiSendBtn').disabled"),true);
  assert.deepEqual(await js("testSpeech.uploads[0]"),["1","audio/wav","RIFF"]);
  await sleep(220);
  await click("#aiMicBtn");
  await until("!document.querySelector('#aiSendBtn').disabled");
  assert.equal(await js("document.querySelector('#aiInput').value"),"Start phrase 2");
  assert.equal(await js("testSpeech.prompts.length"),0);
  assert.equal(await js("testSpeech.stream.active"),false);
  await js("document.querySelector('#aiInput').value += ' edited'");
  await click("#aiSendBtn");
  await until("testSpeech.prompts.length===1 && !document.querySelector('#aiSendBtn').disabled");
  const request = await js("testSpeech.prompts[0]");
  assert.equal(request.text,"Start phrase 2 edited");
  assert.equal(request.source,"voice");
  assert.equal(request.voice_draft,true);
  await js("testSpeech.delay=750; document.querySelector('#aiInput').value='Keep'");
  await click("#aiMicBtn");
  await until("testSpeech.uploads.length>=3");
  await js("window.KaskadAiPopup.close()");
  await sleep(950);
  assert.equal(await js("document.querySelector('#aiInput').value"),"Keep");
  assert.equal(await js("testSpeech.stream.active"),false);
  assert.equal(await js("testSpeech.prompts.length"),1);
}

// Bootstrap the real Mini App HTML, styles, script and worklet with a signed-session fixture.
await cdp("Page.enable");
await cdp("Page.addScriptToEvaluateOnNewDocument", {source:`(() => {
  if (location.pathname !== "/p/k3-ai/") return;
  const st = window.testSpeech = {uploads:[], prompts:[], delay:25};
  const get = window.fetch;
  window.fetch = async (url,init) => {
    if (new URL(url,location.href).pathname !== "/p/k3-ai/api") return get(url,init);
    const headers = new Headers(init.headers);
    const action = headers.get("X-K3-Action");
    if (action === "login") return Response.json({ok:true,session:"fixture",mode:"helper",voice:{available:true}});
    if (action === "voice") {
      const b = init.body;
      st.uploads.push([headers.get("X-K3-Session"),headers.get("X-K3-Lang"),init.credentials,
        b.type,await b.slice(0,4).text(),b.size]);
      const text = "part " + st.uploads.length;
      if (st.offline) throw TypeError("offline");
      await new Promise(ok => setTimeout(ok,st.delay));
      return Response.json({ok:true,text});
    }
    if (action === "chat") st.prompts.push(JSON.parse(init.body));
    return Response.json({ok:true,reply:"OK",runs:[],events:[],grants:[],mode:"helper",model:"K3"});
  };
  const audio = new AudioContext();
  const tone = audio.createOscillator();
  tone.start();
  navigator.mediaDevices.getUserMedia = async () => {
    if (st.denied) throw new DOMException("denied","NotAllowedError");
    const sink = audio.createMediaStreamDestination();
    tone.connect(sink);
    st.stream = sink.stream;
    return st.stream;
  };
})()`});
for (const [width,lang] of [[320,"ru"],[390,"en"]]) {
  await cdp("Emulation.setDeviceMetricsOverride", {width,height:844,deviceScaleFactor:1,mobile:true});
  const data = new URLSearchParams({user:JSON.stringify({language_code:lang})});
  await cdp("Page.navigate", {url: BASE + "/p/k3-ai/?view=ai#tgWebAppData=" + encodeURIComponent(data)});
  await until("document.documentElement.lang === '"+lang+"' && !document.querySelector('#workspace').hidden");
  await js("document.querySelector('#text').value='Draft'");
  const started = Date.now();
  await click("#mic");
  await until("document.querySelector('#text').value === 'Draft part 1'",7000);
  timings.push(["mini",lang,Date.now()-started]);
  assert.equal(await js("testSpeech.stream.active"),true);
  assert.equal(await js("document.querySelector('#send').disabled"),true);
  assert.equal(await js("document.querySelector('#text').disabled || document.querySelector('#text').readOnly"),false);
  assert.deepEqual(await js("testSpeech.uploads[0].slice(0,5)"),["fixture",lang,"omit","audio/wav","RIFF"]);
  assert.equal(await js("document.documentElement.scrollWidth <= innerWidth"),true);
  await js(`(() => {
    const field = document.querySelector("#text");
    field.value = "Edited draft part 1";
    field.dispatchEvent(new Event("input"));
    field.dispatchEvent(new KeyboardEvent("keydown",{key:"Enter"}));
  })()`);
  await sleep(230);
  await click("#mic");
  await until("!document.querySelector('#send').disabled");
  assert.equal(await js("document.querySelector('#text').value"),"Edited draft part 2");
  assert.equal(await js("testSpeech.prompts.length"),0);
  assert.equal(await js("testSpeech.stream.active"),false);
  await click("#send");
  await until("testSpeech.prompts.length === 1 && !document.querySelector('#mic').disabled");
  const sent = await js("testSpeech.prompts[0]");
  assert.equal(sent.voice,true);
  assert.equal(sent.text,"Edited draft part 2");

  await js("document.querySelector('#text').value='Keep'");
  await click("#mic");
  await until("document.querySelector('#text').value === 'Keep part 3'");
  await click("#hint button");
  assert.equal(await js("document.querySelector('#text').value"),"Keep");
  assert.equal(await js("testSpeech.stream.active"),false);

  await js("testSpeech.denied=true");
  await click("#mic");
  await until("document.querySelector('#hint').textContent.includes('" + (lang === "ru"?"запрещён":"denied") + "')");
  assert.equal(await js("document.querySelector('#text').value"),"Keep");
  assert.equal(await js("testSpeech.uploads.length"),3);
  if (lang === "ru") {
    await js("testSpeech.denied=false; testSpeech.offline=true");
    await click("#mic");
    await until("document.querySelector('#hint').textContent.includes('после остановки')");
    await click("#mic");
    await until("document.querySelector('#hint').textContent.includes('Нет связи')");
    assert.equal(await js("document.querySelector('#text').value"),"Keep");
    assert.equal(await js("testSpeech.stream.active"),false);
  } else {
    await js("testSpeech.denied=false; window.AudioWorkletNode=undefined");
    await click("#mic");
    await until("document.querySelector('#hint').textContent.includes('Text after stopping')");
    await sleep(600);
    assert.equal(await js("testSpeech.uploads.length"),3);
    await click("#mic");
    await until("document.querySelector('#text').value === 'Keep part 4'");
    assert.equal(await js("testSpeech.stream.active"),false);
  }
  assert.equal(await js("testSpeech.prompts.length"),1);
}
assert.deepEqual(errs,[]);
console.log(JSON.stringify(timings));
process.exit(0);
