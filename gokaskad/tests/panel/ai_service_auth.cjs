// Real K3 API. Only the provider is simulated by test_ai_service_auth.py.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const [, , port, executablePath] = process.argv;
const base = "http://127.0.0.1:" + Number(port);

async function exercise(browser) {
  const page = await browser.newPage({ locale: "ru-RU" });
  page.setDefaultTimeout(7000);
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", route => new URL(route.request().url()).origin === base ? route.continue() : route.abort());
  const models = base + "/api/gw/ai/models";
  const badge = page.locator(".w2-aio-toggle .w2-badge-104").first();
  const bot = base + "/#settings?tab=bot";
  const first = page.waitForResponse(models);
  await page.goto(bot);
  assert.equal((await first).status(), 502);
  await page.getByText("Нужен вход в ИИ", { exact: true }).waitFor();
  await badge.click();
  await page.locator(".w2-aio-root .w2-notice--err").filter({ hasText: "Сервис ИИ отклонил" }).waitFor();

  // Let the second real response reach the tab only after leaving the bot section.
  let release;
  const hold = new Promise(resolve => { release = resolve; });
  await page.route(models, async route => {
    const response = await route.fetch();
    await hold;
    await route.fulfill({ response });
  }, { times: 1 });
  const pending = page.waitForRequest(models);
  const late = page.waitForResponse(models);
  await page.reload({ waitUntil: "domcontentloaded" });
  await pending;
  await page.getByText("Адреса", { exact: true }).first().click();
  await page.locator(".w2-aio-root").waitFor({ state: "detached" });
  release();
  const delayed = await late;
  assert.equal(delayed.status(), 502);
  await delayed.finished();
  const recovered = page.waitForResponse(models);
  await page.getByText("Бот и ИИ-агент", { exact: true }).first().click();
  const ok = await recovered;
  assert.equal(ok.status(), 200);
  assert.equal((await ok.json()).ok, true);
  await badge.filter({ hasText: "Активен" }).waitFor();
  assert.equal(await page.locator(".w2-aio-root .w2-notice--err").count(), 0);
  assert.equal(await page.evaluate(async () => (await window.KaskadPanel.API.session()).auth), true);
  // PanelCase treats loopback as a trusted SSH tunnel. Send the next request
  // from outside that tunnel without a cookie, so the panel itself requires login.
  await page.route(models, route => route.continue({
    headers: { ...route.request().headers(), "X-Forwarded-For": "198.51.100.9" },
  }), { times: 1 });
  const challenge = page.waitForResponse(models);
  await page.reload({ waitUntil: "domcontentloaded" });
  assert.equal((await challenge).status(), 401);
  await page.getByText("Вход в панель", { exact: true }).first().waitFor();
  assert.deepEqual(errors, []);
}

(async () => {
  const browser = await chromium.launch({ executablePath, headless: true });
  try { await exercise(browser); } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
