// Chromium, a loopback HTTPS K3 panel, the fake node from the API test suite,
// and synthetic Telegram initData. No Telegram or AI network calls.
const assert = require("node:assert/strict");
const path = require("node:path");
const { spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { chromium } = require("playwright");

const fixture = String.raw`
import json, sys
from tests.panel.panelcase import PanelCase
from tests.mcp.test_ai_operations import signed,TOKEN
from kaskad.bot import config
from kaskad.panel import auth
from kaskad import i18n
t=PanelCase()
t.setUp()
try:
    t.scenario()
    t.w.runner.on(["/usr/sbin/nginx","-V"], (127,"","not installed"))
    auth.set_password("temporary-fixture-access")
    port=t.public_on()
    config.save_value("BOT_TOKEN",TOKEN)
    config.save_value("BOT_CHAT_ID","321")
    config.save_value("BOT_ADMINS","322")
    print(json.dumps([t.port,port]),flush=True)
    for n,line in enumerate(sys.stdin):
        code,uid=line.split()
        i18n.set_lang(code)
        # The user's Telegram language can differ from the language chosen for K3.
        user = json.dumps({"id":int(uid), "language_code":"ru" if code == "en" else "en"})
        print(json.dumps(signed(user=user,query_id="ui"+str(n))),flush=True)
finally:
    t.tearDown()
`;
const activity = { mode: "helper", model: "K3", runs: [], events: [], grants: [] };
const admin = {"X-Kaskad-Admin": "1"};
const themeControl = '[data-look="theme"] button';
async function theme(frame, mode, index) {
  await frame.waitForFunction(([mode, index]) => {
    const button = document.querySelectorAll('[data-look="theme"] button')[index];
    return document.documentElement.dataset.theme === mode && button?.getAttribute("aria-pressed") === "true";
  }, [mode, index], {timeout:7000});
}

// iOS Telegram may leave a requested subframe at about:blank. Exercise the
// initial document without any frame navigation or second initData login.
async function checkIOS(browser, {base,sign}) {
  const page = await browser.newPage({locale:"ru", viewport:{width:393,height:775}, isMobile:true,
    userAgent:"Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148",
    hasTouch:true, ignoreHTTPSErrors:true, reducedMotion:"reduce"});
  const errors = [];
  page.on("pageerror", err=>errors.push(err.message));
  let navigations = 0, attempts = 0, logins = 0;
  page.on("request", req=>{
    if (req.url()===base+"api" && req.headers()["x-k3-action"]==="login") logins++;
  });
  await page.route(base+"panel/", route=>{ navigations++; return route.abort(); });
  await page.route("**/panel/k3.js*", route=>++attempts===1 ? route.abort() : route.continue());
  await page.goto(base+"#tgWebAppData="+encodeURIComponent(await sign("ru",321)));
  await page.locator("#gate button").click({timeout:10000});
  const frame = page.frameLocator("#admin");
  await frame.locator("#aiToggleBtn").waitFor();
  await frame.locator("#k3Splash").waitFor({state:"detached"});
  await frame.locator('#tabs [data-goto="exits"]').click();
  const exits = frame.locator('[data-page="exits"]:visible');
  await exits.waitFor();
  const hash = await exits.evaluate(el=>el.ownerDocument.location.hash);
  await frame.locator("#aiToggleBtn").click();
  await page.locator("#text").waitFor();
  await page.locator("#home").click();
  await exits.waitFor();
  assert.equal(await exits.evaluate(el=>el.ownerDocument.location.hash),hash);
  assert.equal(await exits.evaluate(el=>el.ownerDocument.compatMode),"CSS1Compat");
  assert.equal(page.url(),base);
  assert.deepEqual(await page.context().cookies(),[]);
  assert.equal(attempts,2);
  // Exercise real WebKit writes against the fixture's strict origin check.
  await frame.locator("html").evaluate(el=>el.ownerDocument.location.hash="#settings?tab=look");
  const save = async (selector,method,name) => {
    const response = page.waitForResponse(r=>r.request().method()===method &&
      r.url()===base+"panel/api/"+name, {timeout:10000});
    await selector.click();
    const result = await response;
    assert.equal(result.status(),200);
    const headers = await result.request().allHeaders();
    assert.equal(headers.origin,new URL(base).origin);
    assert.ok(!headers.referer || headers.referer===new URL(base).origin+"/");
  };
  const themes = frame.locator(themeControl);
  await themes.first().waitFor();
  const themeIndex = await themes.first().getAttribute("aria-pressed")==="true" ? 1 : 0;
  await save(themes.nth(themeIndex),"PUT","appearance");
  for (const lang of ["en","ru"]) {
    await save(frame.locator('[data-look="lang"] button').nth(lang==="en"?1:0),"POST","lang");
    await frame.locator('html[lang="'+lang+'"] #aiToggleBtn').waitFor();
    await page.locator('html[lang="'+lang+'"]').waitFor();
    await page.locator("#gate").waitFor({state:"hidden"});
  }
  assert.deepEqual({navigations,logins,errors},{navigations:0,logins:1,errors:[]});
  await page.close();
  console.log("iOS Mini App: retry, one login, exits, chat, back, theme and RU/EN OK");
}

async function check(browser, node, locale, width) {
  const {base, web, sign} = node;
  const errors = [];
  const mobile = width < 700;
  const viewport = {width, height: 820};
  const opts = {viewport, locale, isMobile:mobile, hasTouch:mobile, ignoreHTTPSErrors:true, reducedMotion:"reduce"};
  const page = await browser.newPage({...opts, colorScheme:"light"});
  const native = await browser.newPage({...opts, colorScheme:"dark"});
  const user = width === 320 ? 322 : 321;
  const data = await sign(locale, user);
  const api = native.context().request;
  assert.ok((await api.post(web + "api/login", {headers: admin, data:{password:"temporary-fixture-access"}})).ok());
  assert.ok((await api.put(web + "api/appearance", {headers:admin, data:{theme:"dark",accent:"mint"}})).ok());
  for (const target of [page,native]) {
    target.setDefaultTimeout(7000);
    target.on("pageerror", e => errors.push(e.message));
    target.on("console", e => { if (e.type()==="error" && /Content Security Policy|Refused to frame/.test(e.text())) errors.push(e.text()); });
    target.on("response", r => {if (r.status() >= 400) errors.push(r.status()+" "+new URL(r.url()).pathname);});
  }
  let watch,complete,allowLogin,confirmRequest,turns=0;
  const languages = [];
  const other = locale === "ru" ? "en" : "ru";
  const firstLogin = new Promise(resolve => {allowLogin=resolve;});
  let lastSession;
  const wrapper = "https://web.telegram.org/test";
  const posted = [];
  const pollingOnly = width===320 && locale==="en";
  let streamUsed = false;
  if (pollingOnly) await page.addInitScript(() => {
    if (location.pathname.endsWith("/panel/")) window.ReadableStream = undefined;
  });
  await page.exposeFunction("telegramEvent", (type, payload) => posted.push([type,payload]));
  await page.addInitScript(() => {
    if (location.hostname === "web.telegram.org") {
      window.addEventListener("message", event => {
        const {eventType,eventData} = JSON.parse(event.data);
        window.telegramEvent(eventType,eventData);
      });
    } else if (window === window.parent) {
      window.TelegramWebviewProxy = {
        postEvent(kind, data){ window.telegramEvent(kind, JSON.parse(data)); }
      };
    }
  });
  const launch = base + "#tgWebAppData=" + encodeURIComponent(data) +
    "&tgWebAppThemeParams=" + encodeURIComponent(JSON.stringify({bg_color:"#ffffff"}));
  await page.route("**/*", async route => {
    const req = route.request();
    if (req.url() === wrapper) {
      return route.fulfill({contentType:"text/html",body:'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{margin:0}iframe{display:block;border:0;width:100%;height:100vh}</style><iframe src="'+launch+'"></iframe>'});
    }
    const file = req.url().split("?")[0];
    const token = req.headers()["x-k3-session"];
    if (file===base+"panel/api/events") streamUsed = true;
    if (token) {
      lastSession = token;
      if (req.url().includes(token) || req.headers().cookie || !(file === base+"api" || file.startsWith(base+"panel/api/"))) errors.push("session boundary");
    }
    if (!req.url().startsWith(base)) {
      errors.push("unexpected request " + new URL(req.url()).pathname);
      return route.abort();
    }
    if (file.startsWith(base+"panel/api/") && !token) errors.push("missing Telegram session");
    if (file === base+"panel/api/site/staging") errors.push("web-only staging request");
    if (file !== base+"api") return route.continue();
    const op = req.headers()["x-k3-action"];
    languages.push([op,req.headers()["x-k3-lang"]]);
    switch (op) {
      case "login": await firstLogin; return route.continue();
      case "activity": return route.fulfill({json:activity});
      case "terminal": return route.fulfill({json:{...activity,terminal:[]}});
      case "confirm":
        confirmRequest = req.postDataJSON();
        return route.fulfill({json:{ok:true,reply:"Cancelled"}});
      case "chat":
        turns++;
        watch = req.postDataJSON().watch;
        await new Promise(resolve => { complete = resolve; });
        return route.fulfill({ json: { ok: true, reply: "OK", briefs: ["Check <b>status</b>"],
          confirm_card: {cid:"ui",summary:"Fixture decision",phrase:"OK",once:true,can_remember:true},
          swap_offers: [{target:"k3",size_gib:4,max_gib:4},{target:"n-1234abcd",size_gib:2,max_gib:2},
                        {target:"n-01234567",size_gib:4,max_gib:2}] } });
      case "progress":
        return route.fulfill({ json: { ok:true, briefs:["Checking"], steps:["Step 1"] } });
      case "logout": return route.continue();
      default: errors.push(op); return route.abort();
    }
  });
  await native.route("**/*",route=>route.request().url().startsWith(web) ? route.continue() : route.abort());
  const embedded = width === 393;
  // Only the fixture embeds a loopback origin in the mocked Telegram Web page.
  if (embedded) await page.context().grantPermissions(["local-network-access"],{origin:new URL(wrapper).origin});
  const shell = () => embedded ? page.frames().find(f=>f.url().startsWith(base)) : page.mainFrame();
  const panelFrame = () => page.frames().find(f=>f.url().startsWith(base+"panel/"));
  await Promise.all([native.goto(web), page.goto(embedded ? wrapper : launch)]);
  const host = shell();
  assert.ok(host, JSON.stringify(errors));
  await host.waitForSelector("#gate .start-mark .still");
  assert.equal(await host.isVisible("#workspace"), false);
  assert.equal(await host.isVisible("#admin"), false);
  assert.equal(new URL(host.url()).hash,"");
  const frameReady = page.waitForResponse(r => r.url().endsWith("/panel/api/session"));
  allowLogin();
  await frameReady;
  const panel = panelFrame();
  const both = [panel,native.mainFrame()];
  for (const f of both) {
    await f.waitForSelector("#aiToggleBtn:visible");
    await f.waitForSelector("#k3Splash", {state:"detached"});
    assert.equal(await f.locator("html").getAttribute("lang"), locale);
    assert.equal(await f.locator("html").getAttribute("data-theme"), "dark");
    assert.equal(await f.locator("html").getAttribute("data-device"), mobile?"phone":"desktop");
  }
  const geometry = f => f.evaluate(()=>({
    rows:[...document.querySelectorAll("#tabs button, #side [data-goto]")].map(b=>[b.dataset.goto, b.innerText]),
    surface:getComputedStyle(document.body).backgroundColor,
    accent:getComputedStyle(document.documentElement).getPropertyValue("--accent"),
    overflow:[...document.querySelectorAll("#head, #main, #tabs, .gx-page:not([hidden])")].filter(e=>e.scrollWidth > e.clientWidth+1).map(e=>e.id || e.className)
  }));
  const snapshot = await geometry(panel);
  assert.deepEqual(posted,[["web_app_ready",{}],["web_app_expand",{}]]);
  assert.ok(snapshot.rows.length > 0);
  assert.deepEqual(snapshot,await geometry(native));
  if (process.env.K3_MINI_SHOTS) {
    for (const [target, name] of [[native,"native"],[page,"telegram"]])
      await target.screenshot({path:path.join(process.env.K3_MINI_SHOTS,locale+"-"+width+"-dark-"+name+".png")});
  }
  assert.deepEqual(snapshot.overflow, []);
  assert.ok(lastSession && !(await panel.evaluate(() => {
    try {return JSON.stringify([location.href,localStorage,sessionStorage]);} catch (_) {return location.href;}
  })).includes(lastSession));
  if (mobile) {
    await panel.click('#tabs [data-goto="people"]');
    await panel.waitForSelector('[data-page="people"]:visible');
    const label = locale==="ru"?"Добавить пользователя":"Add user";
    const name = "UI " + locale + " " + width;
    await panel.locator('#head [title="'+label+'"], #head [aria-label="'+label+'"]').first().click();
    await panel.locator('[role="dialog"] input[aria-label="'+(locale==="ru"?"Имя":"Name")+'"]').fill(name);
    const created = page.waitForResponse(r=>r.url().endsWith("/panel/api/gw/users") && r.request().method()==="POST");
    await panel.locator('[role="dialog"]').getByRole("button",{name:locale==="ru"?"Добавить":"Add",exact:true}).click();
    assert.equal((await created).status(),200);
    await panel.getByText(name,{exact:true}).first().waitFor();
    assert.ok((await (await api.get(web+"api/gw/people",{headers: admin})).text()).includes(name));
    await panel.click('#tabs [data-goto="exits"]');
    await panel.waitForSelector('[data-page="exits"]:visible');
  }
  // Browser Back from the shell must never change the hidden panel's page.
  if (!mobile) {
    for (const id of ["people","exits"]) {
      await panel.click('#side [data-goto="'+id+'"]');
      await panel.waitForSelector('[data-page="'+id+'"]:visible');
    }
  }
  const exitsHash = await panel.evaluate(()=>location.hash);
  const telegramBack = () => embedded ?
    page.evaluate(origin=>document.querySelector("iframe").contentWindow.postMessage(
      JSON.stringify({eventType:"back_button_pressed"}),origin),new URL(base).origin) :
    host.evaluate(()=>window.Telegram.WebView.receiveEvent("back_button_pressed"));
  await panel.click("#aiToggleBtn");
  await host.waitForSelector("#text");
  assert.equal(await host.locator("html").getAttribute("lang"),locale);
  await host.fill("#text","Draft");
  await host.locator(".welcome .entry").nth(1).click();
  assert.equal(await host.inputValue("#text"),"Draft");
  await host.click("#terminal");
  await host.waitForSelector("#terminal-foot button");
  await page.evaluate(()=>history.back());
  await host.waitForSelector("#composer");
  assert.equal(await panel.evaluate(()=>location.hash),exitsHash);
  assert.equal(await host.inputValue("#text"),"Draft");
  await page.evaluate(()=>history.forward());
  await host.waitForSelector("#console");
  const terminalLength = await host.evaluate(()=>history.length);
  for (let i=0;i<3;i++) {
    await host.click("#activity");
    await host.waitForSelector("#events");
    await host.click("#terminal");
    await host.waitForSelector("#console");
  }
  assert.ok(await host.evaluate(()=>history.length)<=terminalLength+1);
  await telegramBack();
  await host.waitForSelector("#composer");
  await host.click("#account");
  await telegramBack();
  await host.waitForSelector("#popup",{state:"hidden"});
  await telegramBack();
  await panel.waitForSelector('[data-page="exits"]:visible');
  assert.equal(await panel.evaluate(()=>location.hash),exitsHash);
  assert.deepEqual(posted.slice(-2),[["web_app_setup_back_button",{is_visible:true}],["web_app_setup_back_button",{is_visible:false}]]);
  assert.ok(languages.filter(([op])=>op!=="login").every(([,lang])=>lang===locale));
  await panel.evaluate(()=>{location.hash="#settings?tab=gateway";});
  await panel.waitForSelector("#stGwAddr input[readonly]");
  assert.equal(await panel.locator("#stGwAddr button:not([aria-pressed])").count(),0);
  await panel.evaluate(()=>{location.hash="#settings?tab=site";});
  await panel.waitForSelector("[data-tg-site]:visible");
  // Release notes are common to both clients. Links to web-only settings stay in the web panel.
  for (const f of both) {
    await f.evaluate(()=>{location.hash="#settings?open=whatsnew";});
    const notes=f.locator(".kk-wn:visible");
    await notes.waitFor();
    const rows=notes.locator("details");
    const count=await rows.count();
    assert.ok(count>=20);
    const toggle=notes.locator(".kk-wn__heading button");
    await toggle.click();
    assert.equal(await notes.locator("details[open]").count(),count);
    assert.ok(await notes.locator("li").count()>=60);
    const expanded=await notes.innerText();
    assert.equal(expanded.includes("Caps Lock"), f!==panel);
    assert.equal(/[«“]\+[»”]/.test(expanded), f===panel);
    assert.match(expanded,/SSTP.*OpenConnect/);
    assert.equal(await notes.locator(".kk-wn__note").count()>1, f===panel);
    assert.ok(await notes.evaluate(el=>el.scrollWidth<=el.clientWidth+1 && !el.innerText.includes("wn.")));
    await toggle.click();
    assert.equal(await notes.locator("details[open]").count(),0);
    await rows.first().locator("summary").press("Enter");
    assert.equal(await rows.first().locator("button").count(),f===panel?0:1);
    // The 30-day strip lives on the checks tab, not the daily resource charts.
    const history=rows.filter({hasText:/30 дней|30.day/i}).filter({hasText:/провер|check/i});
    await history.locator("summary").click();
    await history.locator("button").click();
    await notes.waitFor({state:"hidden"});
    await f.waitForFunction(()=>location.hash.split("?")[0]==="#overview" &&
      new URLSearchParams(location.hash.split("?")[1]).get("tab")==="now");
    await f.waitForSelector(".gx-now",{state:"attached"});
  }
  for (const f of both) {
    await f.evaluate(()=>{location.hash="#settings?tab=look";});
    await theme(f,"dark",0);
  }
  assert.equal(await panel.locator('[data-look="lang"]').count(), user===321?1:0);
  // Separate browser contexts, opposite OS schemes. Sync must work both ways without reload.
  await native.locator(themeControl).nth(1).click();
  await theme(panel,"light",1);
  await panel.locator(themeControl).nth(2).click();
  await theme(native,"dark",2);
  await theme(panel,"light",2);
  await page.emulateMedia({colorScheme:"dark"});
  await theme(panel,"dark",2);
  await panel.locator(themeControl).nth(1).click();
  await theme(native,"light",1);
  await page.emulateMedia({colorScheme:"light"});
  await page.emulateMedia({colorScheme:"dark"});
  await theme(panel,"light",1);
  if (process.env.K3_MINI_SHOTS) {
    for (const [target, name] of [[native,"native"],[page,"telegram"]])
      await target.screenshot({path:path.join(process.env.K3_MINI_SHOTS,locale+"-"+width+"-"+name+".png")});
  }
  const background = () => host.evaluate(() => getComputedStyle(document.body).backgroundColor);
  const fits = async () => assert.deepEqual(await host.evaluate(() =>
    [...document.querySelectorAll("header, nav, #workspace, #composer, .controls")]
      .filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.id || e.tagName)), []);
  const back = await background();
  await panel.click("#aiToggleBtn");
  await host.fill("#text","Draft");
  assert.notEqual(await background(),back);
  await fits();
  await host.click("#home");
  assert.equal(await background(),back);
  await theme(panel,"light",1);
  await panel.click("#aiToggleBtn");
  assert.equal(await host.inputValue("#text"),"Draft");
  const pending = page.waitForRequest(r => r.headers()["x-k3-action"]==="progress");
  if (mobile) await host.click("#send");
  else {
    await host.focus("#mode");
    await page.keyboard.press("Enter");
    await page.keyboard.press("Tab");
    assert.equal(await host.evaluate(()=>document.activeElement===document.querySelectorAll("#popup button")[1]),true);
    await page.keyboard.press("Escape");
    assert.equal(await host.evaluate(()=>document.activeElement.id),"mode");
    await host.focus("#text");
    await page.keyboard.press("Enter");
    assert.equal(await host.evaluate(()=>document.activeElement.id),"text");
    await page.keyboard.type("Next");
    await page.keyboard.press("Enter");
    assert.equal(await host.isDisabled("#send"),true);
  }
  const first = await pending;
  await host.waitForSelector(".chat-progress details[open] p");
  assert.match(watch, /^[a-f0-9]{32}$/);
  assert.equal(first.postDataJSON().watch, watch);
  assert.equal(await host.textContent(".chat-progress details p"),"Checking");
  if (mobile) {
    await host.click("#home");
    await panel.waitForSelector("#aiToggleBtn:visible");
  }
  complete();
  if (mobile) {
    await panel.waitForSelector("#aiToggleBtn.w2-ai-trig--pending");
    await panel.click("#aiToggleBtn");
  }
  await host.waitForSelector("#thread article .explanations:not([open]) summary");
  assert.equal(turns,1);
  if (!mobile) {
    await page.keyboard.type(" draft");
    assert.equal(await host.inputValue("#text"),"Next draft");
  }
  assert.equal(await host.locator("#thread .actions:not(.decision) button").count(),2);
  assert.match(await host.locator("#thread .actions:not(.decision) button").last().textContent(),/2 .*n-1234abcd/);
  assert.equal(await host.locator(".chat-progress").count(),0);
  await host.click("#thread article summary");
  assert.equal(await host.textContent("#thread article .explanations p"),"Check <b>status</b>");
  assert.equal(await host.locator("#thread article b").count(),0);
  await fits();
  for (const [id, target] of [["terminal", "#terminal-foot button"], ["activity", "#journal details"]]) {
    await host.click("#" + id);
    await host.waitForSelector(target);
    assert.equal(await background(), back);
    assert.equal(await host.isVisible("#composer"), false);
  }
  await host.click("#home");
  await panel.waitForSelector('#aiToggleBtn.w2-ai-trig--pending');
  await theme(panel,"light",1);
  const switchLanguage = async code=>{
    const saved = page.waitForResponse(r=>r.url().endsWith("/panel/api/lang") && r.request().method()==="POST");
    await panel.locator('[data-look="lang"] button').nth(code==="ru"?0:1).click();
    assert.equal((await saved).status(),200);
    await panel.waitForSelector('html[lang="'+code+'"] #aiToggleBtn:visible');
    await panel.waitForSelector("#k3Splash",{state:"detached"});
    await host.waitForSelector('html[lang="'+code+'"]');
  };
  await panel.click("#aiToggleBtn");
  await host.fill("#text","Preserved");
  await host.fill(".decision textarea","O");
  await host.click("#home");
  await panel.waitForSelector('#aiToggleBtn.w2-ai-trig--pending');
  const code = user===321 ? other : locale;
  if (user===321) await switchLanguage(other);
  await panel.waitForSelector("#aiToggleBtn.w2-ai-trig--pending");
  const opened = page.waitForRequest(r=>r.headers()["x-k3-action"]==="activity");
  await panel.click("#aiToggleBtn");
  assert.equal((await opened).headers()["x-k3-lang"],code);
  assert.equal(await host.inputValue("#text"),"Preserved");
  assert.equal(await host.inputValue(".decision textarea"),"O");
  assert.equal(await host.locator(".decision button").first().isDisabled(),true);
  assert.equal(await host.locator(".decision button").first().innerText(),code==="ru"?"Разрешить раз":"Allow once");
  assert.equal(await host.locator("#mode").getAttribute("aria-label"),code==="ru"?"Помощник":"Helper");
  await host.click("#account");
  assert.match(await host.innerText("#popup"), code==="ru"?/Журнал и разрешения/:/Activity and permissions/);
  await telegramBack();
  await host.waitForSelector("#popup",{state:"hidden"});
  await host.fill(".decision textarea","OK");
  assert.equal(await host.locator(".decision button").first().isDisabled(),false);
  await host.locator(".decision button").nth(1).click();
  await host.getByText("Cancelled",{exact:true}).waitFor();
  assert.equal(confirmRequest.approve,false);
  assert.deepEqual(languages.find(([op])=>op==="confirm"),["confirm",code]);
  await host.click("#home");
  await panel.waitForSelector("#aiToggleBtn:not(.w2-ai-trig--pending)");
  if (user===321) await switchLanguage(locale);
  const sessionCount = await page.context().cookies();
  assert.equal(sessionCount.length,0);
  assert.equal(streamUsed,!pollingOnly);
  assert.deepEqual(errors,[]);
  if (!embedded) {
    assert.ok((await api.put(web+"api/appearance",{headers:admin,data:{theme:"system"}})).ok());
    await page.emulateMedia({colorScheme:"light"});
    await page.goto(base + "?view=ai#tgWebAppData=" + encodeURIComponent(await sign(locale,user)));
    await page.waitForSelector("#composer");
    assert.equal(await page.locator("html").getAttribute("lang"),locale);
    await page.click("#activity");
    await page.waitForSelector("body.k3-light #events");
    await page.emulateMedia({colorScheme:"dark"});
    await page.waitForSelector("body:not(.k3-light) #events");
    await page.emulateMedia({colorScheme:"light"});
    await page.waitForSelector("body.k3-light #events");
    await page.click("#home");
    await page.waitForSelector("#admin");
    await page.frameLocator("#admin").locator("#aiToggleBtn").waitFor();
    assert.equal(await panelFrame().locator("html").getAttribute("data-theme"), "light");
  }
  const exitFrame = panelFrame();
  if (mobile) {
    await exitFrame.click('#tabs [data-goto="more"]');
    await exitFrame.getByText(locale==="ru"?"Выйти":"Sign out",{exact:true}).click();
  } else {
    await exitFrame.click(".gx-sess__out");
  }
  await host.waitForSelector("#gate p");
  assert.equal(await host.locator("#admin").count(),0);
  assert.deepEqual(errors,[]);
  await page.close();
  await native.close();
  console.log("OK",locale,width,embedded?"Telegram Web":"WebView");
}

(async()=>{
  const root = path.resolve(__dirname,"..");
  const server = spawn(process.env.PYTHON || "python3",["-B","-u","-c",fixture],
    {cwd:root, env:{...process.env,PYTHONPATH:path.join(root,"lib")}, stdio:["pipe","pipe","inherit"]});
  const lines = createInterface({input:server.stdout})[Symbol.asyncIterator]();
  const read = async()=>JSON.parse((await lines.next()).value);
  const done = new Promise(resolve=>server.once("exit",resolve));
  let browser;
  try {
    const [desk,mini]=await read();
    const node={web:"http://127.0.0.1:"+desk+"/", base:"https://127.0.0.1:"+mini+"/p/k3-ai/",
      sign(locale,uid){server.stdin.write(locale+" "+uid+"\n");return read();}};
    if (process.env.K3_MINI_WEBKIT==="1") {
      browser=await require("playwright").webkit.launch();
      await checkIOS(browser,node);
      await browser.close();
    }
    browser=await chromium.launch({channel:process.env.CHROME_CHANNEL});
    for (const locale of ["ru","en"]) for (const width of [320,1280,393]) await check(browser,node,locale,width);
  } finally {
    await browser?.close();
    server.stdin.end();
    assert.equal(await done,0);
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
