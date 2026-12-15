// Run with node and Playwright. The entire mock panel is served from disk, no sockets to hosters or AI.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "../lib/kaskad/panel/static");

async function check(browser, lang, width) {
  const page = await browser.newPage({ viewport: { width, height: 760 }, colorScheme: lang === "ru" ? "dark" : "light" });
  const errors = [];
  page.setDefaultTimeout(6000);
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== "http://localhost" || url.pathname.includes("/api/")) return route.abort();
    if (url.pathname === "/pages/partner-window.js") {
      return route.fulfill({ contentType: "text/javascript", body: "window.KaskadPartnerWindow = window.mockLogin;" });
    }
    return route.fulfill({ path: path.join(root, url.pathname) });
  });
  await page.goto("http://localhost/index.html?mock=1&still=1&nodes=1&lang=" + lang);
  await page.waitForFunction(() => window.KaskadPanel && document.querySelector("#head button"));
  await page.evaluate(async () => {
    const K = window.KaskadPanel;
    window.calls = [];
    window.submitted = [];
    const sessions = [], web_sessions = [];
    const active = (provider, account_id) => ({ provider, account_id, status: "active", enabled: true });
    const connect = (provider, key, refresh) => {
      calls.push([provider, key]);
      (provider === "aeza" ? web_sessions : sessions).push(active(provider, key));
      refresh();
    };
    window.ops = [];
    window.repeats = [];
    window.viewerCalls = [];
    window.trust = false;
    const api = {
      ...K.API.exitProviders,
      list: async () => ({ ...await K.API.exitProviders.list(), sessions, web_sessions }),
      enqueue: async body => {
        repeats.push(body);
        const { job } = await K.API.exitProviders.enqueue(body);
        return { ok: true, job: { ...job, state: "queued" } };
      },
      pilot: async body => {
        if (body.op === "status") readIds.push(body.job_id);
        else if (body.op !== "results") ops.push(body);
        if (window.reviewJob && ["status", "reviewed"].includes(body.op)) {
          if (body.op === "reviewed") window.reviewJob.reviewed = true;
          return { ok: true, job: { ...window.reviewJob } };
        }
        if (body.op === "trust") {
          window.complete = true;
          Object.assign(window.trust, { code: "linked", shield_ok: true, goinstall_ok: true, traffic_ok: true });
          return { ok: true, job: { ...window.trust, state: "done", exits_count: 1 } };
        }
        if (window.trust && body.op === "status") return { ok: true, job: window.complete ? { ...window.trust, state: "done" } : window.trust };
        const result = await K.API.exitProviders.pilot(body);
        if (body.op === "approve") window.trust = { ...result.job, state: "trust", step: "ssh",
          host: "192.0.2.123", host_key: "SHA256:" + "a".repeat(43), approval_id: "demo-key" };
        return result;
      },
    };
    window.KaskadPanel = { ...K, openPartnerViewer: (...args) => viewerCalls.push(args), req: async (method, path, body) => {
      if (method === "POST" && path === "/api/gw/ai/chat") {
        submitted.push(body.text);
        return { ok: true, reply: "OK" };
      }
      return K.req(method, path, body);
    }, API: { ...K.API, exitProviders: api } };
    window.mockLogin = {
      open: connect,
      connect: (key, refresh) => { sessions.push(active("aeza", key)); refresh(); }
    };
    window.extra = () => sessions.push(active("cloudvps", "second"));
    window.readIds = [];
    const part = await K.loadPart("nodes");
    window.add = opts => part.open(opts);
    window.hosting = async () => {
      await K.API.exitProviders.enqueue({ action: "balance", provider: "cloudvps", account_id: "default", visual: true });
      const page = await K.loadPart("partners");
      const root = document.createElement("section");
      root.id = "pilot-test";
      document.body.prepend(root);
      page.build(root);
      window.leaveHosting = () => { page.leave(); root.remove(); };
    };
    K.openNodeAdd();
  });
  const dlg = page.locator(".gx-dlg").last();
  const button = key => dlg.getByRole("button", { name: dict["nw." + key], exact: true });
  const dict = await page.evaluate(() => (KaskadPanel.lang === "en" ? KASKAD_I18N_ADD_EN : KASKAD_I18N_ADD).nodes);
  const host = dlg.locator("input").first();
  const provider = dlg.locator("select").first();
  const checkFit = async () => assert.ok(await dlg.evaluate(d => [d, ...d.querySelectorAll(".gx-dlg__body,.gx-dlg__foot")].every(x => x.scrollWidth <= x.clientWidth + 1)));
  await provider.selectOption("cloudvps");
  await button("join").click();
  await dlg.getByText(dict["nw.lite"], { exact: true }).click();
  await button("vStart").click();
  await button("vSelect").waitFor();
  assert.deepEqual(await page.evaluate(() => calls), [["cloudvps", "default"]]);
  assert.deepEqual(await page.evaluate(() => ops), [{ op: "start", provider: "cloudvps", account_id: "default", auto_pick: true }]);
  assert.equal(await page.evaluate(() => submitted.length), 0);
  await checkFit();
  await button("vWatch").click();
  assert.equal(await page.evaluate(() => viewerCalls[0][1]), "pilot");
  await button("vHour").click();
  await button("vSelect").click();
  const pay = dlg.getByRole("button", { name: /0[.,]02 EUR/ });
  await pay.waitFor();
  assert.equal(await pay.isDisabled(), true);
  await checkFit();
  await button("vMin").click();
  await page.evaluate(() => hosting());
  const hp = await page.evaluate(() => (KaskadPanel.lang === "en" ? KASKAD_I18N_ADD_EN : KASKAD_I18N_ADD).partners);
  await page.locator("#pilot-test").getByRole("button", { name: hp["hp.watchBalance"], exact: true }).evaluate(b => b.click());
  await page.waitForFunction(() => viewerCalls.length === 2);
  assert.deepEqual(await page.evaluate(() => repeats), [{ action: "balance", provider: "cloudvps", account_id: "default", visual: true }]);
  assert.equal(await page.evaluate(() => viewerCalls[1][1]), "read");
  const resume = page.locator("#pilot-test").getByRole("button", { name: await page.evaluate(() => KaskadPanel.t("pt.toConfirm")), exact: true });
  await resume.evaluate(b => b.click());
  await pay.waitFor();
  assert.equal(await pay.isDisabled(), true);
  await dlg.getByRole("button", {name: await page.evaluate(() => KaskadPanel.t("pt.decline")), exact:true}).click();
  await dlg.getByText(dict["nw.vCancelled"]).waitFor();
  await page.evaluate(() => KaskadNodeAdd.close());
  for (const id of ["adminvps", "cloudvps", "aeza"]) {
    const login = page.locator("#pilot-test .hp-" + id).getByRole("button", {name: id === "cloudvps" ? await page.evaluate(() => KaskadPanel.t("pt.browser")) : hp["hp.signIn"], exact:true});
    await login.evaluate(b => b.click());
  }
  await page.waitForFunction(() => calls.length === 4);
  assert.deepEqual(await page.evaluate(() => ops.map(b => b.op)), ["start", "select", "cancel"]);
  await page.evaluate(() => { leaveHosting(); add({}); });
  await provider.selectOption("aeza");
  await dlg.getByText(dict["nw.vAeza"], { exact: true }).waitFor();
  await provider.selectOption("adminvps");
  const domain = dlg.getByPlaceholder("k3-test.example.com");
  for (const invalid of ["demo.example.local", "host.example.internal", "demo.zone.a1", "bad.sub.arpa"]) {
    await domain.fill(invalid);
    await button("vStart").click();
    assert.equal(await domain.evaluate(i => i.validationMessage), dict["nw.domainInvalid"]);
    assert.equal(await page.evaluate(() => ops.length), 3);
  }
  await domain.fill("Test.Example.com");
  await button("vStart").click();
  await button("vSelect").waitFor();
  assert.deepEqual(await page.evaluate(() => [ops.at(-1).mode, ops.at(-1).domain]), ["pro", "test.example.com"]);
  await button("vSelect").click();
  const monthly = dlg.getByRole("button", { name: /7[.,]90 EUR/ });
  await monthly.waitFor();
  await dlg.getByText(dict["nw.terms"].replace("{names}", "goAmnezia Pro"), {exact:true}).click();
  assert.equal(await monthly.isDisabled(), true);
  await dlg.getByText(dict["nw.dnsAllow"].replace("{domain}", "test.example.com"), {exact:true}).click();
  assert.equal(await monthly.isDisabled(), false);
  await monthly.click();
  assert.ok(await page.evaluate(() => ops.at(-1).accept_terms === true && ops.at(-1).dns_consent === true && ops.at(-1).ip_consent === false));
  assert.equal(await button("vCancel").count(), 0);
  const trust = button("vTrust");
  await trust.waitFor();
  assert.ok(await trust.isDisabled());
  await dlg.getByText(dict["nw.vVerified"], { exact: true }).click();
  await trust.click();
  await dlg.getByText(dict["nw.vDone"], { exact: true }).waitFor();
  assert.deepEqual(await page.evaluate(() => ops.map(b => b.op)), ["start", "select", "cancel", "start", "select", "approve", "trust"]);
  assert.equal(await button("vWatch").count(), 0);
  await page.evaluate(() => {
    KaskadNodeAdd.close();
    window.reviewJob = { ...window.trust, state: "review", step: "order", reviewed: false, code: "order_uncertain" };
    add({});
  });
  await button("vReviewed").waitFor();
  assert.equal(await button("vStart").count(), 0);
  assert.equal(await button("vWatch").count(), 0);
  await button("vReviewed").click();
  await dlg.getByText(dict["nw.vChecked"], { exact: true }).waitFor();
  await page.evaluate(() => { KaskadNodeAdd.close(); add({}); });
  await button("vStart").waitFor();
  await page.evaluate(() => {
    KaskadNodeAdd.close();
    window.reviewJob = { ...window.trust, state: "failed", code: "ssh_failed", paid_risk: true, order_id: "42" };
    add({ pilotId: window.reviewJob.job_id });
  });
  await dlg.getByText(dict["nw.vPurchased"], { exact: true }).waitFor();
  // The newest pending order belongs to another profile of the SAME provider.
  // Exercise the actual profile picker, not just the wizard entry point.
  await page.evaluate(async () => {
    KaskadNodeAdd.close();
    extra();
    window.reviewJob = { provider: "cloudvps", account_id: "default", product: "goamnezia", mode: "lite",
      job_id: "f000000000000007", state: "awaiting", step: "order", auto_pick: true, approval_id: "fixture",
      quote: { name: "test", label: "Test VPS", term: "month", price: "99.00", currency: "EUR", os: "Ubuntu 24.04" } };
    await hosting();
  });
  const card = page.locator("#pilot-test .hp-cloudvps");
  await card.getByRole("button", {name: hp["hp.open"], exact:true}).evaluate(b => b.click());
  await dlg.getByText(hp["hp.profiles"], {exact:true}).click();
  await dlg.getByRole("button", {name:"second",exact:true}).click();
  await page.keyboard.press("Escape");
  await dlg.waitFor({state:"hidden"});
  const browserLabel = await page.evaluate(() => KaskadPanel.t("pt.browser"));
  await card.getByRole("button", {name: browserLabel, exact:true}).evaluate(b => b.click());
  await page.waitForFunction(() => calls.length === 5);
  assert.deepEqual(await page.evaluate(() => calls.at(-1)), ["cloudvps", "second"]);
  await card.getByRole("button", {name: hp["hp.addExit"], exact:true}).evaluate(b => b.click());
  await button("openOrder").waitFor();
  const otherPay = dlg.getByRole("button", { name: /99[.,]00 EUR/ });
  assert.equal(await otherPay.count(), 0);
  assert.equal(await dlg.getByRole("checkbox").count(), 0);
  assert.match(await dlg.innerText(), /second[\s\S]*default/);
  await checkFit();
  await button("openOrder").click();
  await otherPay.waitFor();
  assert.ok(await page.evaluate(() => readIds.includes(reviewJob.job_id)));
  assert.match(await dlg.locator(".nw-pilot-name").innerText(), /default/);
  const consent = dlg.getByRole("checkbox");
  const ipTerms = dlg.getByText(dict["nw.termsWithIp"].replace("{names}", "goAmnezia Pro"), {exact:true});
  await ipTerms.waitFor();
  assert.equal(await consent.nth(0).getAttribute("aria-checked"), "false");
  assert.equal(await consent.nth(1).getAttribute("aria-checked"), "true");
  assert.ok(await otherPay.isDisabled());
  await ipTerms.click();
  assert.ok(await otherPay.isEnabled());
  await consent.nth(1).click();
  assert.ok(await otherPay.isDisabled());
  assert.equal(await ipTerms.count(), 0);
  await consent.nth(0).click();
  assert.ok(await otherPay.isEnabled());
  await consent.nth(1).click();
  await ipTerms.waitFor();
  assert.ok(await otherPay.isDisabled());
  await checkFit();
  assert.deepEqual(await page.evaluate(() => ops.map(b => b.op)), ["start", "select", "cancel", "start", "select", "approve", "trust", "reviewed"]);
  await page.evaluate(() => { leaveHosting(); KaskadNodeAdd.close(); add({ existing: true }); });
  await host.fill("192.0.2.10");
  await button("browser").click();
  await button("haveVps").click();
  await provider.selectOption("cloudvps");
  await dlg.locator("select").nth(1).selectOption("second");
  await button("toChat").click();
  assert.equal(await page.evaluate(() => submitted.length), 1);
  assert.match(await page.evaluate(() => submitted[0]), /Cloud VPS.*second/);
  assert.ok(!(await page.evaluate(() => submitted[0])).includes("192.0.2.10"));
  await page.getByRole("button", { name: dict["nw.toSsh"], exact: true }).click();
  await host.waitFor();
  await page.evaluate(() => { document.querySelector("#aiInput").value = "unsent"; });
  await button("browser").click();
  await provider.selectOption("aeza");
  await button("toChat").click();
  assert.equal(await page.locator("#aiInput").inputValue(), "unsent");
  assert.equal(await page.evaluate(() => submitted.length), 1);
  assert.ok((await dlg.innerText()).includes(dict["nw.chatBusy"]));
  await page.evaluate(() => { KaskadNodeAdd.close(); KaskadAiPopup.close(); add({ resume: true }); });
  assert.equal(await button("browser").count(), 0);
  assert.deepEqual(errors, []);
  console.log(lang, width, "OK");
  await page.close();
}

(async () => {
  const browser = await chromium.launch(process.env.CHROME_CHANNEL ? { channel: process.env.CHROME_CHANNEL } : {});
  try {
    await check(browser, "ru", 360);
    await check(browser, "en", 1280);
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
