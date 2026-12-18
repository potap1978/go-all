// Run by test_proxy_ui.py. Test data and API are local to the disposable PanelCase node.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const book = JSON.parse(require("node:fs").readFileSync(0, "utf8"));
const [, , port, executablePath, lang, width] = process.argv;
const base = "http://127.0.0.1:" + Number(port);
const add = "/api/gw/exits/proxy";
const preview = add + "/preview";

async function exercise(browser) {
  const phone = Number(width) < 500;
  const page = await browser.newPage({ viewport: { width: Number(width), height: 820 } });
  page.setDefaultTimeout(7500);
  const errors = [], writes = [];
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const req = route.request(), url = new URL(req.url());
    if (url.origin !== base) return route.abort();
    if (req.method() === "POST" && url.pathname.startsWith("/api/gw/exit")) writes.push(url.pathname);
    return route.continue();
  });
  const dlg = page.locator(".gx-dlg[role=dialog]");
  const proxy = dlg.locator(".kk-proxy");
  const area = proxy.locator("textarea");
  const upload = proxy.locator("input[type=file]");
  const primary = dlg.locator(".gx-dlg__foot .ga-btn--primary");
  const rows = proxy.locator(".kk-proxy__list > li");
  const mode = proxy.locator("select").nth(1);
  const protocol = proxy.locator("select").first();
  const response = path => page.waitForResponse(r => r.url() === base + path).then(async r => {
    assert.equal(r.status(), 200, path);
    return r.json();
  });
  const fit = async () => assert.ok(await dlg.evaluate(d =>
    [d, ...d.querySelectorAll(".gx-dlg__body,.gx-dlg__foot,.gx-segwrap,.kk-proxy__list")]
      .every(n => n.scrollWidth <= n.clientWidth + 1)), "dialog overflow");
  const noSecrets = async () => assert.equal(await page.evaluate(() =>
    /synthetic(User|Password)/.test(document.body.outerHTML + location.href + JSON.stringify(localStorage) + JSON.stringify(sessionStorage))), false);
  const pick = async (format, buffer) => {
    const result = response(preview);
    await upload.setInputFiles({ name: "syntheticPassword." + format, mimeType: "application/octet-stream", buffer });
    const doc = await result;
    await rows.first().waitFor();
    await noSecrets();
    return doc.items;
  };
  await page.goto(base + "/#exits?tab=keys");
  await page.waitForFunction(() => window.KaskadPanel?.R.policy.loaded);
  const open = page.getByText(lang === "ru" ? "Добавить прокси" : "Add proxies", { exact: true });
  await open.click();
  await fit();
  assert.equal(await primary.isDisabled(), true);
  await upload.setInputFiles({ name: "large.txt", mimeType: "text/plain", buffer: Buffer.alloc(700 * 1024 + 1) });
  await proxy.getByText(/700/).last().waitFor();
  assert.deepEqual(writes, []);
  const xlsx = await pick("xlsx", Buffer.from(book.file_b64, "base64"));
  assert.deepEqual(xlsx.map(x => [x.row, x.proto, x.udp]), [[4, "socks5", true]]);
  await mode.selectOption("off");
  assert.equal(await rows.count(), 0);
  const again = response(preview);
  await primary.click();
  assert.equal((await again).items[0].udp, false);
  await rows.first().waitFor();
  await mode.selectOption("auto");
  const csv = await pick("csv", Buffer.from("IP,Port,Protocol,UDP\n198.51.100.39,80,HTTP,0\n198.51.100.40,1080,SOCKS5,1"));
  assert.deepEqual(csv.map(x => [x.proto, x.udp]), [["http", false], ["socks5", true]]);
  await protocol.selectOption("http");
  assert.equal(await mode.locator("option[value=on]").evaluate(n => n.disabled), true);
  const txt = await pick("txt", Buffer.from("198.51.100.40:3128:syntheticUser:syntheticPassword"));
  assert.deepEqual(txt.map(x => [x.proto, x.udp]), [["http", false]]);
  await dlg.locator(".kk-dest [data-role=ru] .gx-radio__o").click();
  assert.equal(await rows.count(), 0);
  const multi = Array.from({length: 40}, (_, i) => "198.51.100." + (i + 20) + ":1080").join("\n");
  const batch = await pick("txt", Buffer.from(multi));
  assert.equal(batch.filter(x => !x.problem && !x.in_pool).length, 32);
  assert.match(await primary.innerText(), /\(32\)/);
  await fit();
  await dlg.locator(".gx-close").click();
  const value = "http://syntheticUser:syntheticPassword@198.51.100.38:8080\n" +
    "socks5://syntheticUser:syntheticPassword@198.51.100.37:1080?udp=1\n" +
    "198.51.100.37:1080:syntheticUser:syntheticPassword\nbad-syntheticPassword";
  const pasted = response(preview);
  if (phone) {
    await open.click();
    await area.fill(value);
    await primary.click();
  } else {
    const keyArea = page.locator(".ux-ei textarea");
    await keyArea.pressSequentially("http://example.org:8080/sub");
    assert.equal(await dlg.count(), 0);
    await keyArea.fill(value);
    assert.equal(await page.locator(".ux-ei textarea").inputValue(), "");
  }
  const items = (await pasted).items;
  await rows.nth(3).waitFor();
  assert.equal(await area.evaluate(x => getComputedStyle(x).webkitTextSecurity), "disc");
  assert.match(await rows.nth(0).innerText(), /HTTP.*TCP/);
  assert.match(await rows.nth(1).innerText(), /SOCKS5.*TCP \+ UDP/);
  assert.equal(items[2].in_pool, true);
  assert.ok(items[3].problem);
  assert.match(await primary.innerText(), /\(2\)/);
  assert.ok(writes.every(x => x === preview));
  await fit();
  await noSecrets();
  const handle = await area.elementHandle();
  const saved = response(add);
  await primary.click();
  const res = await saved;
  assert.equal(res.added.length, 2);
  await page.locator("[role=alertdialog]").waitFor();
  assert.equal(await handle.evaluate(x => x.value), "");
  await noSecrets();
  await page.locator("[role=alertdialog] .ga-btn--primary").click();
  assert.deepEqual(writes.filter(x => x !== preview), [add]);
  await open.click();
  await pick("xlsx", Buffer.from(book.file_b64, "base64"));
  const workbook = response(add);
  await primary.click();
  assert.equal((await workbook).added.length, 1);
  await dlg.waitFor({ state: "hidden" });
  await noSecrets();
  const id = items[1].id;
  const navigate = (pageName, opts) => page.evaluate(([name, o]) => window.KaskadPanel.goNav(name, o), [pageName, opts]);
  await navigate("exits", { tab: "list" });
  const list = page.locator('section[data-page="exits"]');
  await list.getByText(/SOCKS5 · TCP\+UDP/).first().waitFor();
  await list.getByText(/HTTP · TCP/).first().waitFor();
  if (!phone) {
    await page.evaluate(id => window.KaskadPanel.loadPart("exits-groups").then(pt => pt.openExit(id)), id);
    await page.locator(".gx-sheet").getByText(/Изменить адрес или ключ/).click();
    const sw = dlg.getByRole("switch");
    assert.equal(await sw.getAttribute("aria-checked"), "true");
    await sw.click();
    const endpoint = "/api/gw/exits/" + id + "/edit";
    const dry = response(endpoint + "?dry=1");
    await dlg.locator(".kk-ca__btn").click();
    await dry;
    const result = response(endpoint);
    await dlg.locator(".kk-ca__acts .ga-btn--primary").click();
    const edited = await result;
    assert.equal(edited.changed, true);
    assert.equal(edited.old_id, id);
    items[1].id = edited.id;
    await list.getByText("SOCKS5 · TCP", { exact: true }).first().waitFor();
    await dlg.waitFor({ state: "hidden" });
    await page.locator(".gx-sheet .gx-close").first().click();
    await navigate("exits", { tab: "groups" });
    const main = page.locator('button[aria-controls="eg-b-main"]');
    if (await main.getAttribute("aria-expanded") === "false") await main.click();
    assert.match(await page.locator('[data-ord-row="' + items[0].id + '"]').innerText(), /HTTP · TCP/);
    assert.match(await page.locator('[data-ord-row="' + edited.id + '"]').innerText(), /SOCKS5 · TCP(?!\+)/);
    await noSecrets();
  }
  await navigate("scheme", phone ? { view: "list" } : {});
  for (const x of items.slice(0, 2)) {
    const node = phone ? page.locator("#schemeBox") : page.locator('.kg-nd[data-id="exit:' + x.id + '"] .kg-nd__eb');
    await node.filter({ hasText: new RegExp(x.proto, "i") }).waitFor({ state: "attached" });
  }
  await noSecrets();
  await navigate("exits", { tab: "default" });
  if (phone) await page.locator('[data-find="exits.route"] button').first().click();
  const route = page.locator(".kk-route").first();
  await route.locator("select").first().selectOption("exit:" + items[0].id);
  assert.match(await route.innerText(), phone ? /Only TCP.*HTTP/ : /HTTP.*только TCP/);
  await page.reload();
  await page.waitForFunction(() => window.KaskadPanel?.R.policy.loaded);
  await page.evaluate(() => window.KaskadStream.set(true));
  await navigate("exits", { tab: "keys" });
  const secret = "syntheticUser:syntheticPassword@host.example:8443";
  const samples = ["http://" + secret, "http-proxy://" + secret, "socks5://%40" + secret, secret,
    "host.example:8443:syntheticUser:syntheticPassword"];
  assert.ok(await page.evaluate(samples => {
    const ks = window.KaskadStream;
    const hidden = () => samples.every(s => ks.scrub(s) === ks.MASK);
    if (!hidden() || ks.scrub("http://example.org") !== "http://example.org") return false;
    ks.note("host.example", "host");
    return hidden();
  }, samples));
  if (!phone) assert.equal(await page.locator(".ux-ei textarea").evaluate(n => getComputedStyle(n).webkitTextSecurity), "disc");
  await open.click();
  await area.fill("http://" + secret.replace("host.example", "private.example"));
  const safe = response(preview);
  await primary.click();
  await safe;
  await rows.first().waitFor();
  assert.doesNotMatch(await rows.first().innerText(), /private\.example/);
  await dlg.locator(".gx-close").click();
  await navigate("exits", { tab: "list" });
  await list.getByText(/HTTP · TCP/).first().waitFor();
  assert.doesNotMatch(await list.first().innerText(), /198\.51\.100\.(37|38)/);
  await noSecrets();
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch({ executablePath, headless: true });
  try { await exercise(browser); } finally { await browser.close(); }
  console.log("OK");
})().catch(e => { console.error(e); process.exitCode = 1; });
