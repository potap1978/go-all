// Local browser-only product review regression. All provider and billing operations use in-page fixtures.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const dir = path.resolve(__dirname, "../lib/kaskad/panel/static");

async function check(browser, lang, width) {
  const page = await browser.newPage({ viewport: { width, height: 844 } });
  const errors = [];
  page.on("pageerror", e => errors.push(e.message));
  page.setDefaultTimeout(5500);
  await page.route("**/*", route => {
    const u = new URL(route.request().url());
    if (u.origin !== "http://localhost" || u.pathname.includes("/api/")) return route.abort();
    return route.fulfill({ path: path.join(dir, u.pathname) });
  });
  await page.goto("http://localhost/index.html?mock=1&still=1&nodes=1&lang=" + lang);
  await page.waitForFunction(() => window.KaskadPanel && document.querySelector("#head button"));
  await page.evaluate(async () => {
    const K = KaskadPanel;
    window.logOps = [];
    window.logins = [];
    window.polls = [];
    window.auth = "expired";
    window.signed = false;
    const common = { job_id: "f000000000000123", account_id: "work", provider: "cloudvps", product: "govless",
      name: "k3-demo", expires_at: Math.floor(Date.now() / 1000) + 180, events: [] };
    const a = { id: "a", label: "Helsinki A", term: "month", price: "499.00", currency: "RUB", ram_mb: 2048 };
    const b = { ...a, id: "b", label: "Helsinki B", price: "749.00" };
    window.fixture = extra => { window.job = { ...common, ...extra }; };
    window.job = null;
    const canvas = document.createElement("canvas");
    canvas.width = 800; canvas.height = 480;
    const jpg = canvas.toDataURL("image/jpeg").split(",")[1];
    const api = {
      ...K.API.exitProviders,
      billing: async () => ({ok:true,balance:"0.00",currency:"RUB"}),
      connectKey: () => new Promise(resolve => { window.resolveKey = resolve; }),
      list: async () => ({ ...await K.API.exitProviders.list(), web_sessions: [], sessions: [
        { provider: "cloudvps", account_id: "work", status: "active" },
        { provider: "adminvps", account_id: "default", status: window.auth },
        { provider: "adminvps", account_id: "another", status: "active" },
      ] }),
      browser: async body => {
        if (body.op === "open") {
          logins.push([body.provider, body.account_id, body.mode]);
          window.signed = body.provider === "cloudvps";
        }
        if (body.op === "close") return { ok:true, code:"closed" };
        if (window.signed) return { ok:true, code:"signed" };
        return { ok:true, code:"waiting", window:"e".repeat(48), seq:1 };
      },
      view: async () => ({ ok: true, active: true, has_frame: true, step: job.step, state: job.state, can_cancel: true,
        frames: [{ image: jpg, focus: [25, 35], seq: 1 }], trail: [{ step: "order", ts: Math.floor(Date.now() / 1000) }] }),
      pilot: async body => {
        if (body.op === "results") return {ok:true, results:[job]};
        if (body.op !== "status") logOps.push(body); else polls.push(body.job_id);
        if (body.op === "start") fixture({ state: "choose", plans: [b, a], step: "catalog" });
        if (body.op === "select") fixture({ state: "awaiting", step: "order", approval_id: "approval",
          quote: { ...a, name: common.name, os: "Ubuntu 24.04", promo: "applied", renewal: "599.00" } });
        if (body.op === "cancel") fixture({ state: "cancelled" });
        if (body.op === "recover" && window.requireLogin) { window.requireLogin = false; throw { code: "login_required" }; }
        if (body.op === "recover") fixture({ state: "done", code: "linked", node_id: "n-test", goinstall_ok: true, shield_ok: true, traffic_ok: true });
        if (body.op === "resume") fixture({ state: "running", step: "catalog" });
        if (body.op === "status" && body.job_id === "f000000000000124" && job?.has_next) fixture({ state: "choose", job_id: "f000000000000124", count: 2, position: 2, plans: [a], step: "catalog" });
        return { ok: true, job: structuredClone(job) };
      },
    };
    window.KaskadPanel = { ...K, API: { ...K.API, exitProviders: api } };
    const nodes = await K.loadPart("nodes"), partners = await K.loadPart("partners");
    const root = document.createElement("section");
    root.id = "pilot-review";
    document.body.prepend(root);
    partners.build(root);
    window.openJob = extra => { KaskadNodeAdd.close(); fixture(extra); nodes.open({ pilotId: job.job_id }); };
  });
  const wizard = page.locator(".gx-dlg:not(.pv-dialog)").last();
  const viewer = page.locator(".pv-dialog").last();
  const key = k => page.evaluate(k => KaskadPanel.t(k), k);
  const button = async (k, where = wizard) => where.getByRole("button", { name: await key(k), exact: true });
  const click = async (k, where) => (await button(k, where)).click();
  const fit = async area => assert.ok(await area.evaluate(d => [d, ...d.querySelectorAll(".gx-dlg__body,.gx-dlg__foot")].every(x => x.scrollWidth <= x.clientWidth + 1)));
  const cta = page.locator("#pilot-review").getByRole("button", { name: await key("hp.addExit"), exact: true });
  await cta.nth(3).waitFor();
  await page.waitForFunction(() => {
    const icons = [...document.querySelectorAll("#pilot-review img.hp-logo")];
    return icons.length === 3 && icons.every(img=>img.complete && img.naturalWidth>=96);
  });
  assert.equal(await cta.count(), 4);
  assert.ok((await cta.first().boundingBox()).y < 500);
  // Cancel registration, then test an expired profile and a delayed session refresh.
  await cta.nth(3).evaluate(el => el.click());
  await viewer.waitFor();
  assert.deepEqual(await page.evaluate(() => logins.pop()), ["aeza", "default", "wizard"]);
  await click("c.close", viewer.locator(".gx-dlg__foot"));
  await viewer.waitFor({ state:"detached" });
  assert.equal(await wizard.count(), 0);
  await cta.nth(1).evaluate(el => el.click());
  await viewer.waitFor();
  assert.deepEqual(await page.evaluate(() => logins.pop()), ["adminvps", "default", "wizard"]);
  assert.equal(await wizard.count(), 0);
  await page.evaluate(() => { window.signed = true; });
  await (await button("nw.join")).waitFor();
  assert.equal(await wizard.getByText(await key("nw.newVps"), { exact: true }).count(), 0);
  assert.equal(await wizard.locator("input").count(), 0);
  await fit(wizard);
  await click("nw.join");
  await viewer.waitFor();
  assert.deepEqual(await page.evaluate(() => logins.pop()), ["adminvps", "default", "wizard"]);
  // The hosting page also refreshes the global job status on its own timer.
  assert.deepEqual(await page.evaluate(() => [polls.filter(Boolean), logOps]), [[], []]);
  await page.evaluate(() => { window.auth = "active"; window.signed = true; });
  await wizard.getByText(await key("nw.newVps"), { exact: true }).waitFor();
  await wizard.getByText(await key("nw.haveVps"), { exact: true }).click();
  await wizard.getByText(await key("nw.haveVps"), { exact: true }).waitFor();
  assert.equal(await wizard.locator("select").first().inputValue(), "adminvps");
  assert.equal(await page.evaluate(() => logOps.length), 0);
  await page.evaluate(() => KaskadNodeAdd.close());
  await cta.nth(2).evaluate(el => el.click());
  assert.equal(await wizard.locator("select").first().inputValue(), "cloudvps");
  await wizard.locator('select:has(option[value="govless"])').selectOption("govless");
  const domain = wizard.getByPlaceholder("k3-test.example.com");
  await domain.fill("example.com");
  await click("nw.vStart");
  assert.equal(await page.evaluate(() => logOps.length), 0);
  await fit(wizard);
  await wizard.getByText(await key("nw.lite"), { exact: true }).click();
  await wizard.getByText(await key("nw.filters"), { exact: true }).click();
  await wizard.getByText(await key("nw.pickManual"), { exact: true }).click();
  await wizard.locator('input[inputmode="numeric"]').fill("101");
  await click("nw.vStart");
  await wizard.locator(".nw-plan").waitFor();
  assert.equal(await page.evaluate(() => logOps[0].product), "govless");
  assert.equal(await page.evaluate(() => "auto_pick" in logOps[0]), false);
  assert.equal(await page.evaluate(() => "mode" in logOps[0] || "domain" in logOps[0]), false);
  assert.equal(await page.evaluate(() => logOps[0].count), 101);
  assert.equal(await page.evaluate(() => logOps[0].account_id), "work");
  assert.match(await wizard.locator(".nw-plan").innerText(), /499.00/);
  await page.evaluate(() => { job.suggested = "b"; job.comment = { plan: "Helsinki B", reasons: ["memory"] }; });
  await wizard.locator(".pt-comment").waitFor();
  assert.match(await wizard.locator(".nw-plan").innerText(), /499.00/);
  await fit(wizard);
  await click("nw.vSelect");
  assert.equal(await page.evaluate(() => logOps.at(-1).plan_id), "a");
  await wizard.locator(".nw-deadline").waitFor();
  assert.ok(await wizard.getByRole("button", { name: /499.00 RUB/ }).isDisabled());
  assert.ok((await wizard.innerText()).includes("goInstaller"));
  await (await button("pt.decline")).waitFor();
  await fit(wizard);
  await click("nw.vWatch");
  await viewer.locator(".pk-screen").waitFor();
  await fit(viewer);
  await (await button("pt.return", viewer)).waitFor();
  assert.ok(!(await viewer.innerText()).includes(await key("pt.approved")));
  await click("pt.decline", viewer);
  await wizard.getByText(await key("nw.vCancelled"), { exact: true }).waitFor();
  await page.evaluate(() => openJob({ state: "recoverable", node_id: "n-test", code: "protection_failed", paid_risk: true }));
  await click("nw.recheck");
  await wizard.getByText(await key("nw.vDone"), { exact: true }).waitFor();
  await wizard.getByText(await key("nw.shieldOk"), { exact: true }).waitFor();
  assert.deepEqual(await page.evaluate(() => logOps.map(e => e.op)), ["start", "select", "cancel", "recover"]);
  await page.evaluate(() => {
    window.requireLogin = true;
    openJob({ state: "recoverable", code: "expired", host: "192.0.2.44", paid_risk: true });
  });
  await click("pt.resume");
  await click("nw.login");
  await wizard.getByText(await key("nw.goOk"), { exact: true }).waitFor();
  assert.deepEqual(await page.evaluate(() => logOps.slice(-2).map(o => o.op)), ["recover", "recover"]);
  await page.evaluate(() => openJob({ state: "awaiting", api_exit: true, provider: "aeza", step: "order", auto_pick: true,
    approval_id: "fixture", comment: {plan:"Helsinki", reasons:["hourly"]}, quote: {label:"Helsinki", price:"1.00", term:"hour",
      os:"Ubuntu 24.04", currency:"RUB", renewal:"2.00", estimate:"143.00"} }));
  await wizard.locator(".pt-comment").waitFor();
  assert.match(await wizard.innerText(), /143.00/);
  const checks = wizard.getByRole("checkbox");
  assert.equal(await checks.count(), 3);
  assert.equal(await checks.nth(2).getAttribute("aria-checked"), "true");
  await checks.nth(2).click();
  const pay = wizard.getByRole("button", { name: /1[.,]00 RUB/ });
  await checks.nth(0).click();
  await checks.nth(1).click();
  assert.ok(await pay.isDisabled());
  await checks.nth(2).click();
  assert.ok(await pay.isEnabled());
  await checks.nth(2).click();
  assert.ok(await pay.isDisabled());
  await page.evaluate(() => openJob({ ...job, mode: "pro", domain: "tls.example.com" }));
  await wizard.getByText("tls.example.com", { exact: true }).waitFor();
  assert.match(await wizard.innerText(), /goVLESS Pro TLS/);
  assert.equal(await checks.count(), 4);
  await checks.nth(0).click();
  await checks.nth(2).click();
  assert.ok(await pay.isDisabled());
  await checks.nth(1).click();
  await fit(wizard);
  await pay.click();
  assert.deepEqual(await page.evaluate(() => [logOps.at(-1).op, logOps.at(-1).dns_consent]), ["approve_hourly", true]);
  await page.evaluate(() => openJob({ state: "recoverable", code: "dns_pending", mode: "pro", step: "dns",
    domain: "tls.example.com", host: "192.0.2.3", paid_risk: true, order_id: "demo" }));
  await wizard.getByText("tls.example.com → 192.0.2.3", {exact: true}).waitFor();
  await fit(wizard);
  await click("pt.resume");
  await wizard.getByText(await key("nw.goOk"), { exact: true }).waitFor();
  assert.equal(await page.evaluate(() => logOps.at(-1).op), "recover");
  await page.evaluate(() => openJob({ state: "done", node_id: "n-legacy" }));
  await wizard.getByText(await key("nw.unverified"), { exact: true }).waitFor();
  assert.equal(await wizard.getByText(await key("nw.vDone"), { exact: true }).count(), 0);
  await page.evaluate(() => openJob({ state: "login" }));
  await click("nw.login");
  await page.waitForFunction(() => logOps.at(-1).op === "resume");
  assert.deepEqual(await page.evaluate(() => logins), [["cloudvps", "work", "wizard"], ["cloudvps", "work", "wizard"]]);
  assert.deepEqual(await page.evaluate(() => logOps.at(-1)), { op: "resume", job_id: "f000000000000123" });
  await page.evaluate(() => openJob({ state: "ready", job_id: "f000000000000128", account_id: "alternate" }));
  assert.match(await wizard.locator(".nw-pilot-name").innerText(), /alternate/);
  await click("nw.vStart");
  assert.deepEqual(await page.evaluate(() => logOps.at(-1)), { op: "resume", job_id: "f000000000000128" });
  assert.equal(await page.evaluate(() => logOps.filter(x => x.op === "start").length), 1);
  await page.evaluate(() => openJob({ state: "done", has_next: true, next_id: "f000000000000124", count: 2, position: 1 }));
  await wizard.locator(".nw-plan").waitFor();
  assert.match(await wizard.locator(".nw-work").innerText(), /f000000000000124/);
  await page.evaluate(() => { KaskadNodeAdd.close(); fixture({state:"failed",code:"expired",updated_at:101}); });
  const banner = page.locator("#pilot-review .hp-pilot").first();
  await click("hp.resultVps",banner);
  await wizard.getByText(await key("nw.failed"), { exact:true }).waitFor();
  await banner.waitFor({state:"hidden"});
  await page.evaluate(() => KaskadNodeAdd.close());
  await page.locator("#pilot-review .hp-archive summary").click();
  await page.locator("#pilot-review .hp-archive .hp-job").click();
  await wizard.getByText(await key("nw.failed"), {exact:true}).waitFor();
  await page.evaluate(() => { KaskadNodeAdd.close(); job.updated_at++; });
  await (await button("hp.resultVps",banner)).waitFor();
  await page.evaluate(() => openJob({state:"review",updated_at:103,paid_risk:true}));
  await (await button("nw.vReviewed")).waitFor();
  await page.evaluate(() => KaskadNodeAdd.close());
  await banner.getByText(await key("xp.review"),{exact:true}).waitFor();
  assert.equal(await page.evaluate(() => logOps.filter(o=>o.op==="reviewed").length),0);
  // The wizard can finish behind a billing dialog. The result stays unread until revealed.
  await page.evaluate(() => openJob({state:"funding",step:"catalog",code:"payment_required",updated_at:104,
    expires_at:Math.floor(Date.now()/1000)+2,quote:{label:"Test",price:"20.00",currency:"BYN",term:"month"}}));
  await click("pb.methods");
  await page.locator(".hp-billing").waitFor();
  await page.evaluate(() => { job.state = "failed"; job.code = "expired"; job.updated_at++; delete job.expires_at; });
  await page.locator(".gx-dlg:not(.pv-dialog)").first().getByText(await key("nw.failed"),{exact:true}).waitFor();
  await page.waitForTimeout(100);
  assert.equal(await page.evaluate(() => KaskadPanel.pilotViewed(job)),false);
  await page.keyboard.press("Escape");
  await page.waitForFunction(() => KaskadPanel.pilotViewed(job));
  await page.evaluate(() => {
    KaskadNodeAdd.close();
    window.resumed = false;
    KaskadPanel.connectAeza("work", () => { window.resumed = true; });
  });
  await wizard.locator("input[type=password]").fill("x".repeat(40));
  await click("pb.save");
  await page.waitForFunction(() => !!window.resolveKey);
  await click("c.cancel");
  await page.evaluate(() => window.resolveKey({ok:true}));
  assert.equal(await page.evaluate(() => window.resumed),false);
  assert.deepEqual(errors, []);
  console.log(lang, width, "OK");
  await page.close();
}

(async () => {
  const browser = await chromium.launch(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {});
  try {
    await check(browser, "ru", 390);
    await check(browser, "en", 1440);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
