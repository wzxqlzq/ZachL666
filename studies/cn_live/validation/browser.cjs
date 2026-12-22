// Run via the isolated test harness. Never run against the real ledger.
const { chromium } = require("playwright-core");
const fs = require("node:fs");
const assert = require("node:assert/strict");
const path = require("node:path");
const dir = process.env.TMPDIR;
async function test() {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME,
    args: ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"],
  });
  const page = await browser.newPage({ viewport: { width: 1380, height: 1040 } });
  const errors = [];
  page.setDefaultTimeout(4800);
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (msg) => {
    if (msg.type() === "error") console.error(msg.text());
  });
  const fonts = process.env.FONT_DIR;
  if (fonts) {
    await page.route("**/style.css", async (route) => {
      const response = await route.fetch();
      const css = fs.readFileSync(path.join(fonts, "400.css"), "utf8");
      await route.fulfill({ response, body: css + "\n" + (await response.text()) });
    });
    await page.route("**/files/*.woff2", (route) =>
      route.fulfill({ path: path.join(fonts, "files", path.basename(route.request().url())) }),
    );
  }
  const snap = async (name) => {
    if (["confirm", "pending", "funds", "funds-mobile"].includes(name))
      await page.waitForSelector("#toast", { state: "hidden" });
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(150);
    await page.screenshot({
      path: path.join(dir, "..", name + ".png"),
      fullPage: !["confirm", "calibrate"].includes(name),
    });
  };
  try {
    const click = (sel) => page.locator(sel).first().click();
    const fill = (field, value) => page.fill("#form [name=" + field + "]", value);
    const metric = (name) => page.innerText("[data-metric=" + name + "]");
    const fund = (name) => click("[data-do=fund][data-key=" + name + "]");
    const submit = async () => {
      await click("#form [type=submit]");
      await page.locator("dialog").waitFor({ state: "hidden" });
    };
    await page.goto(process.argv[2]);
    await page.waitForSelector(".watch tbody tr");
    assert.equal(await page.locator(".watch tbody tr").count(), 8);
    await snap("desktop");
    await page.setViewportSize({ width: 390, height: 844 });
    await snap("mobile");
    assert.equal(await metric("cash"), "未校准");
    assert.equal(await metric("assets"), "未校准");
    await click("nav a[href='#funds']");
    assert.ok(await page.isDisabled("[data-do=fund][data-key=withdraw]"));
    await snap("funds-initial");
    await click("nav a[href='#home']");
    await fund("calibrate");
    await fill("amount", "0");
    await submit();
    await click(".fund-link");
    await fund("deposit");
    await fill("amount", "10000");
    await fill("note", "测试入金 <b>文本</b>");
    assert.match(await page.innerText("#cash-preview"), /10,000.00/);
    await submit();
    assert.equal(await metric("cash"), "10,000.00");
    assert.equal(await page.locator(".flow-note b").count(), 0);
    assert.match(await page.locator(".flow-note").first().innerText(), /<b>文本<\/b>/);
    await click("nav a[href='#home']");
    await click("#sync");
    await page.waitForSelector("#form [name=number]");
    await click("#form [data-do=dismiss]");
    await click(".watch .stock button");
    await click("#form [data-do=new]");
    await fill("price", "6.5");
    await fill("qty", "500");
    await submit();
    await page.waitForSelector("[data-do=resolve]");
    await click("nav a[href='#home']");
    await page.waitForSelector(".forecast");
    assert.match(await page.innerText(".forecast"), /500 股/);
    assert.equal(await metric("value"), "0.00");
    assert.equal(await metric("cash"), "10,000.00");
    await click("[data-do=resolve]");
    await fill("qty", "300");
    await fill("price", "6.40");
    await fill("fee", "5");
    assert.match(await page.innerText("#estimate"), /8,075.00/);
    await snap("confirm");
    await submit();
    await page.reload();
    await page.waitForSelector(".num");
    assert.equal(await metric("value"), "2,016.00");
    assert.equal(await metric("pnl"), "+91.00");
    assert.equal(await metric("cash"), "8,075.00");
    assert.equal(await metric("assets"), "10,091.00");
    await click("nav a[href='#positions']");
    await page.waitForSelector("[data-do=sell]");
    await snap("positions");
    await click("[data-do=sell]");
    await fill("qty", "100");
    await submit();
    await click("[data-do=resolve]");
    await fill("price", "6.70");
    await submit();
    await click("nav a[href='#home']");
    await page.waitForSelector(".num");
    assert.equal(await metric("value"), "1,344.00");
    assert.equal(await metric("pnl"), "+89.00");
    assert.equal(await metric("cash"), "8,745.00");
    assert.equal(await metric("assets"), "10,089.00");
    await click("nav a[href='#funds']");
    await fund("withdraw");
    await fill("amount", "745.50");
    await fill("note", "转出至银行卡");
    await submit();
    assert.equal(await metric("cash"), "7,999.50");
    await fund("calibrate");
    await fill("amount", "8001.00");
    await fill("note", "按账户可用余额核对");
    assert.match(await page.innerText("#cash-preview"), /\+1\.50/);
    await snap("calibrate");
    await submit();
    await page.reload();
    assert.equal(await metric("cash"), "8,001.00");
    assert.equal(await metric("assets"), "9,345.00");
    assert.equal(await metric("pnl"), "+89.00");
    assert.equal(await page.locator(".funds tbody tr").count(), 6);
    await snap("funds-mobile");
    await click("[data-do=flowFilter][data-key=trade]");
    assert.equal(await page.locator(".funds tbody tr").count(), 2);
    await click("[data-do=flowFilter][data-key=all]");
    for (const width of [320, 360, 390, 430, 720, 760, 825, 980, 1120, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert.equal(
        await page.evaluate(() => document.body.scrollWidth > innerWidth),
        false,
        "资金页 " + width,
      );
    }
    await page.setViewportSize({ width: 1380, height: 1030 });
    await snap("funds");
    await click("#new");
    await fill("qty", "200");
    await submit();
    await click("nav a[href='#home']");
    await page.waitForSelector(".forecast");
    await snap("pending");
    await click("[data-do=resolve]");
    await click("[data-do=skip]");
    await submit();
    await click("nav a[href='#trades']");
    await click("[data-do=filter][data-key=skipped]");
    await page.waitForSelector(".pill.skipped");
    await click("#privacy");
    await page.waitForSelector("#privacy[title='显示金额']");
    await click("nav a[href='#funds']");
    await page.waitForSelector(".funds tbody");
    assert.equal(await metric("assets"), "••••");
    assert.doesNotMatch(await page.innerText(".funds"), /入金|8,001|9,345/);
    await click("#privacy");
    await fund("calibrate");
    await fill("amount", "9999");
    const other = await browser.newPage({ viewport: { width: 390, height: 844 } });
    other.setDefaultTimeout(6000);
    await other.goto(process.argv[2] + "#funds");
    await other.click("[data-do=fund][data-key=deposit]");
    await other.fill("#form [name=amount]", "25");
    await other.click("#form [type=submit]");
    await other.locator("dialog").waitFor({ state: "hidden" });
    await other.close();
    await page.waitForFunction(
      () => document.querySelector("[data-metric=cash]").textContent === "8,026.00",
      null,
      { timeout: 11000 },
    );
    await click("#form [type=submit]");
    assert.match(await page.innerText("#form .error"), /已更新/);
    await click("#form [data-do=dismiss]");
    await page.reload();
    assert.equal(await metric("cash"), "8,026.00");
    await click("nav a[href='#watch']");
    await page.waitForSelector(".watch");
    for (const width of [360, 390, 430, 760, 990, 1120, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert.equal(await page.evaluate(() => document.body.scrollWidth > innerWidth), false);
    }
    await page.goto(process.argv[3] + "#trades");
    await page.waitForSelector(".alert-panel");
    assert.match(await page.innerText(".alert-panel"), /未开启/);
    assert.match(await page.innerText(".trades tbody"), /1,000/);
    assert.doesNotMatch(await page.innerText(".trades tbody"), /999,999/);
    await click("[data-do=alerts]");
    assert.doesNotMatch(await page.innerText("#form"), /journal@example/);
    await submit();
    await page.reload();
    assert.match(await page.innerText(".alert-panel"), /已开启/);
    await page.setViewportSize({ width: 390, height: 844 });
    await snap("trade-alert");
    await click("[data-do=resolve]");
    assert.match(await page.innerText("#form"), /实盘建议/);
    assert.match(await page.innerText("#form"), /10,010.10/);
    await click("#form [data-do=dismiss]");
    await click("nav a[href='#funds']");
    await fund("calibrate");
    await fill("amount", "50000");
    await submit();
    await click("nav a[href='#home']");
    await page.waitForSelector(".forecast");
    assert.match(await page.innerText(".forecast"), /500 股/);
    await click("nav a[href='#trades']");
    await click("[data-do=alerts]");
    await submit();
    assert.match(await page.innerText(".alert-panel"), /未开启/);
    assert.deepEqual(errors, []);
    console.log(
      "PASS browser interaction, cash flows, reconciliation, portfolio, partial sale, privacy and responsive widths",
    );
  } catch (err) {
    console.error(errors, await page.locator("body").innerText());
    await snap("failure");
    throw err;
  } finally {
    await browser.close();
  }
}
test().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
