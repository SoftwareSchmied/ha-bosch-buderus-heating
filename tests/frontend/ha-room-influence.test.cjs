// Called by ha_room_influence.py against its isolated Home Assistant test server.
// The room influence of a heating circuit in the controls dialog: 0 shows as
// "Aus" (off) and can be chosen only where the gateway reports the minimum 0.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { collectPageError } = require("./support/ha-page-errors.cjs");

(async () => {
  const browser = await chromium.launch({
    headless: true,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
  });
  try {
    const page = await browser.newPage({
      locale: "de-DE",
      viewport: { width: 1000, height: 1100 },
    });
    const errors = [];
    page.on("pageerror", collectPageError(errors));
    await page.addInitScript(
      ({ url, token }) => {
        localStorage.setItem(
          "hassTokens",
          JSON.stringify({
            hassUrl: new URL(url).origin,
            access_token: token,
            token_type: "Bearer",
            expires: Date.now() + 3600000,
            expires_in: 3600,
            clientId: new URL(url).origin + "/",
          }),
        );
        localStorage.setItem("selectedLanguage", JSON.stringify("de"));
      },
      { url: process.env.CONTROLS_URL, token: process.env.CONTROLS_TOKEN },
    );
    await page.goto(
      process.env.CONTROLS_URL +
        "config/integrations/integration/bosch_buderus_heating",
    );
    await page.getByRole("button", { name: "Konfigurieren", exact: true }).click();
    await page.getByText("Anlage bedienen", { exact: true }).click();
    const ui = page.locator("ha-selector-bosch-buderus-controls");
    const apply = page.getByRole("button", { name: "Übernehmen", exact: true });
    const saved = ui.getByText("Änderungen bestätigt.", { exact: true });
    const target = ui.getByLabel("Manueller Sollwert", { exact: true });
    const field = ui.getByLabel("Raumeinfluss", { exact: true });
    await target.waitFor({ timeout: 30000 });
    await field.waitFor({ timeout: 5000 });
    const state = async () => ({
      value: await field.inputValue(),
      placeholder: await field.getAttribute("placeholder"),
      min: await field.getAttribute("min"),
      disabled: await field.isDisabled(),
    });
    const first = await state();
    console.log("INITIAL", JSON.stringify(first));
    // The gateway reports 0: an empty field with the placeholder "Aus".
    assert.equal(first.value, "");
    assert.equal(first.placeholder, "Aus");
    assert.equal(first.disabled, false);
    const scenario = process.env.SCENARIO;
    if (scenario === "other") {
      // Another setting is applied while the room influence shows "Aus".
      await target.fill("20");
      await apply.click();
      await saved.waitFor({ timeout: 15000 });
      const after = await state();
      console.log("AFTER_OTHER", JSON.stringify(after));
      assert.equal(after.value, "");
      assert.equal(after.placeholder, "Aus");
      assert.equal(await target.inputValue(), "20");
    } else if (scenario === "min1") {
      // The gateway reports the minimum 1: 0 is refused before any write.
      assert.equal(first.min, "1");
      await field.fill("0");
      assert.equal(await field.evaluate((element) => element.checkValidity()), false);
      await apply.click();
      await page.getByText(/Eine Eingabe ist ungültig/).waitFor({ timeout: 15000 });
      console.log("REFUSED_0");
    } else {
      // The gateway reports the minimum 0: 3, then 0 ("Aus") again.
      assert.equal(scenario, "min0");
      assert.equal(first.min, "0");
      await field.fill("3");
      await apply.click();
      await saved.waitFor({ timeout: 15000 });
      const three = await state();
      console.log("AFTER_3", JSON.stringify(three));
      assert.equal(three.value, "3");
      await field.fill("0");
      assert.equal(await field.evaluate((element) => element.checkValidity()), true);
      await apply.click();
      await saved.waitFor({ timeout: 15000 });
      const off = await state();
      console.log("AFTER_0", JSON.stringify(off));
      assert.equal(off.value, "");
      assert.equal(off.placeholder, "Aus");
    }
    assert.deepEqual(errors, []);
    console.log("DONE", scenario);
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
