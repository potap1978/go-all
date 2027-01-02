// Run with node and Playwright. Serve the panel from disk and simulate only the browser API.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "../lib/kaskad/panel/static");

async function check(browser, scenario, provider, lang, width) {
  const page = await browser.newPage({ viewport: { width, height: 844 }, locale: lang, reducedMotion: "reduce" });
  const errors = [];
  page.setDefaultTimeout(9000);
  page.on("pageerror", e => errors.push(e.message));
  await page.route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin !== "http://localhost" || url.pathname.includes("/api/")) return route.abort();
    return route.fulfill({ path: path.join(root, url.pathname) });
  });
  await page.goto("http://localhost/index.html?mock=1&lang=" + lang + "#exits?tab=partners");
  const card = page.locator("[data-partner=" + provider + "]");
  await card.waitFor();
  await page.evaluate(scenario => {
    const ops = window.ops = [];
    window.KaskadPanel.API.exitProviders.browser = async body => {
      ops.push({ ...body });
      if (body.op === "prepare") {
        if (scenario.startsWith("setup_") && ops.length === 2) return { code: scenario };
        return { code: "preparing" };
      }
      if (body.op === "prepare_status") return { ok: true, code: "prepared" };
      if (body.op === "open") {
        if (scenario === "low_memory") return { code: scenario };
        if (scenario === "repeated" || (scenario !== "ready" && ops.length === 1)) return { code: "browser_missing" };
      }
      return { ok: true, code: "waiting", window: "test", seq: ops.length };
    };
  }, scenario);
  const wizard = scenario === "wizard";
  const action = wizard ? card.getByRole("button", { name: /Добавить выход|Add exit/ }) : card.locator(".hp-buttons button");
  await action.first().click();
  const dialog = page.locator('[role="dialog"]:visible').last();
  const retry = dialog.getByRole("button", { name: /^(Подготовить браузер|Set up browser)$/ });
  let expected = ["open", "prepare", "prepare_status", "open"];
  if (scenario === "close") {
    await page.waitForFunction(() => window.ops.some(x => x.op === "prepare"));
    await dialog.getByText(/^(Закрыть|Close)$/).last().click();
    await page.waitForTimeout(2800); // One poll interval must elapse without reopening.
    expected = ["open", "prepare"];
  } else if (scenario === "low_memory") {
    await dialog.getByRole("button", { name: /^(Повторить|Retry)$/ }).waitFor();
    expected = ["open"];
  } else if (scenario === "repeated") {
    await retry.waitFor();
  } else {
    if (scenario.startsWith("setup_")) {
      await retry.click();
      expected.splice(2, 0, "prepare");
    }
    if (scenario === "ready") expected = ["open"];
    await page.waitForFunction(() => window.ops.some(x => x.op === "frame"));
  }
  const ops = await page.evaluate(() => window.ops.filter(x => x.op !== "frame"));
  assert.deepEqual(ops.map(x => x.op), expected, scenario);
  assert.equal(ops[0].provider, provider);
  assert.equal(ops[0].device, width < 620 ? "mobile" : "desktop");
  if (wizard) assert.equal(ops[0].mode, "wizard");
  if (expected.length >= 4) assert.deepEqual(ops[0], ops[ops.length - 1]);
  assert.deepEqual(errors, []);
  await page.close();
  console.log("OK", scenario, provider, lang, width);
}

(async () => {
  const browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || undefined });
  try {
    await check(browser, "missing", "adminvps", "en", 1440);
    await check(browser, "wizard", "cloudvps", "ru", 390);
    await check(browser, "close", "aeza", "ru", 1440);
    await check(browser, "setup_failed", "adminvps", "en", 390);
    await check(browser, "setup_busy", "aeza", "ru", 1440);
    await check(browser, "repeated", "cloudvps", "ru", 390);
    await check(browser, "low_memory", "aeza", "ru", 390);
    await check(browser, "ready", "adminvps", "en", 1440);
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
