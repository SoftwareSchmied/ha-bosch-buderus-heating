// Called by ha_dialog.py (test_icom_holiday_dialog) against its isolated
// Home Assistant test server: the iCom holiday form in the real frontend.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");

const {
  HOLIDAY_URL, HOLIDAY_TOKEN, HOLIDAY_TODAY, HOLIDAY_YESTERDAY, HOLIDAY_OCCUPIED, HOLIDAY_FIRST, HOLIDAY_LAST,
} = process.env;

const months = (from, to) =>
  (Number(to.slice(0, 4)) - Number(from.slice(0, 4))) * 12 +
  Number(to.slice(5, 7)) - Number(from.slice(5, 7));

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
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "error") console.log(message.text());
    });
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
      { url: HOLIDAY_URL, token: HOLIDAY_TOKEN },
    );
    await page.goto(HOLIDAY_URL + "config/integrations/integration/bosch_buderus_heating");
    await page.getByRole("button", { name: "Konfigurieren", exact: true }).click();
    await page.getByText("Urlaubszeiten verwalten", { exact: true }).click();
    // Choosing "Neue Urlaubszeit" in HA's own dropdown is not under test:
    // hand the choice to the flow form as the dropdown would.
    await page.getByText("Urlaub", { exact: true }).first().waitFor();
    await page.evaluate(() => {
      const find = (root) => {
        for (const node of root.querySelectorAll("*")) {
          if (node.localName === "ha-form") return node;
          const inner = node.shadowRoot && find(node.shadowRoot);
          if (inner) return inner;
        }
        return null;
      };
      find(document).dispatchEvent(new CustomEvent("value-changed", {
        detail: { value: { holiday_period: "create" } }, bubbles: true, composed: true,
      }));
    });
    await page.getByRole("button", { name: /^(Weiter|Absenden)$/ }).click();

    const range = page.locator("ha-selector-bosch-buderus-holiday-date-range");
    await range.first().waitFor();
    assert.equal(await range.count(), 2);
    // One picker for both dates: the end's own field is hidden.
    // HA sets the field name as a property only: mark the fields to find them.
    // (again after each answer of the server: HA may draw the fields anew).
    const markFields = () => page.evaluate(() => {
      const mark = (root) => {
        for (const node of root.querySelectorAll("*")) {
          if (node.localName === "ha-selector" && node.name) node.dataset.field = node.name;
          if (node.shadowRoot) mark(node.shadowRoot);
        }
      };
      mark(document);
    });
    await markFields();
    const host = (name) => page.locator(`ha-selector[data-field="${name}"]`);
    const shown = async (name) => {
      await markFields();
      return host(name).evaluate((el) => getComputedStyle(el).display !== "none");
    };
    assert.equal(await shown("holiday_end"), false);
    assert.equal(await shown("holiday_start"), true);
    // No circuit chosen yet: the mode fields wait for one.
    assert.equal(await shown("holiday_heating_mode"), false);
    assert.equal(await shown("holiday_dhw_mode"), false);
    assert.equal(await shown("holiday_fix_temperature"), false);
    const assignment = page.locator("ha-selector-bosch-buderus-holiday-assignment");
    const circuit = (value) => assignment.locator(`input[value="${value}"]`);
    await circuit("hc2").check();
    await host("holiday_heating_mode").waitFor({ state: "visible" });
    assert.equal(await shown("holiday_dhw_mode"), false);
    // ECO: the fixed temperature (without a valid stored value) stays hidden.
    assert.equal(await shown("holiday_fix_temperature"), false);
    await circuit("dhw1").check();
    await host("holiday_dhw_mode").waitFor({ state: "visible" });
    await circuit("dhw1").uncheck();
    await host("holiday_dhw_mode").waitFor({ state: "hidden" });

    const picker = range.first();
    const open = picker.locator(".open");
    let shownMonth = 0;
    const day = async (iso) => {
      const wanted = months(HOLIDAY_TODAY, iso);
      while (shownMonth < wanted) { await picker.locator(".next").click(); shownMonth += 1; }
      while (shownMonth > wanted) { await picker.locator(".prev").click(); shownMonth -= 1; }
      return picker.locator(".days button").filter({ hasText: new RegExp("^" + Number(iso.slice(8)) + "$") });
    };
    await open.click();
    shownMonth = 0;
    // Another holiday's day is marked but can be chosen; yesterday cannot.
    const busy = await day(HOLIDAY_OCCUPIED);
    assert.match(await busy.getAttribute("class"), /occupied/);
    assert.equal(await busy.isDisabled(), false);
    if (HOLIDAY_TODAY.slice(8) !== "01") {
      const yesterday = await day(HOLIDAY_TODAY.slice(0, 8) + String(Number(HOLIDAY_TODAY.slice(8)) - 1).padStart(2, "0"));
      assert.equal(await yesterday.isDisabled(), true);
    }
    await (await day(HOLIDAY_FIRST)).click();
    await (await day(HOLIDAY_LAST)).click();
    await picker.locator(".apply").click();
    await picker.locator("dialog").waitFor({ state: "hidden" });
    assert.match(await open.textContent(), / – /);

    // A dialog left open over midnight: the first day is now yesterday. The
    // server refuses it with its own message at the visible calendar field.
    await picker.evaluate((element, day) => {
      element.value = day;
      element.dispatchEvent(new CustomEvent("value-changed", {
        detail: { value: day }, bubbles: true, composed: true,
      }));
    }, HOLIDAY_YESTERDAY);
    await page.getByRole("button", { name: "Absenden", exact: true }).click();
    const past = page.getByText("Der erste Tag liegt in der Vergangenheit. Bitte wähle heute oder einen späteren Tag.");
    await past.waitFor();
    assert.equal(await past.isVisible(), true);
    assert.equal(await shown("holiday_start"), true);
    // The calendar then picks the first day again.
    await open.click();
    shownMonth = 0;
    assert.match(await picker.locator(".hint").textContent(), /Ersten Urlaubstag/);
    await (await day(HOLIDAY_FIRST)).click();
    await (await day(HOLIDAY_LAST)).click();
    await picker.locator(".apply").click();
    await picker.locator("dialog").waitFor({ state: "hidden" });
    await page.getByRole("button", { name: "Absenden", exact: true }).click();
    await range.first().waitFor({ state: "detached" });
    assert.deepEqual(errors, []);
    console.log("HOLIDAY_CREATED");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
