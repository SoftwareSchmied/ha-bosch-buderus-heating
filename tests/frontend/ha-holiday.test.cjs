// Called by ha_dialog.py (test_icom_holiday_dialog) against its isolated
// Home Assistant test server: the iCom holiday form in the real frontend.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { collectPageError } = require("./support/ha-page-errors.cjs");

const {
  HOLIDAY_URL, HOLIDAY_TOKEN, HOLIDAY_TODAY, HOLIDAY_YESTERDAY, HOLIDAY_OCCUPIED, HOLIDAY_FIRST, HOLIDAY_LAST,
} = process.env;

// HA's flow button: "Weiter" before the last step, else "Absenden"/"Senden".
const SUBMIT = /^(Weiter|Absenden|Senden|Speichern|OK)$/;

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
    page.on("pageerror", collectPageError(errors));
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
    const findForm = () => page.evaluate(() => {
      const find = (root) => {
        for (const node of root.querySelectorAll("*")) {
          if (node.localName === "ha-form" &&
              (node.schema || []).some((item) => item.name === "holiday_period")) return true;
          if (node.shadowRoot && find(node.shadowRoot)) return true;
        }
        return false;
      };
      return find(document);
    });
    for (let i = 0; i < 100 && !(await findForm()); i++) await page.waitForTimeout(200);
    if (!(await findForm())) {
      console.log("DIALOG:", await page.locator("ha-dialog, dialog-data-entry-flow").first().innerText().catch(() => "-"));
      throw new Error("no holiday selection form");
    }
    await page.evaluate(() => {
      const find = (root) => {
        for (const node of root.querySelectorAll("*")) {
          if (node.localName === "ha-form" &&
              (node.schema || []).some((item) => item.name === "holiday_period")) return node;
          const inner = node.shadowRoot && find(node.shadowRoot);
          if (inner) return inner;
        }
        return null;
      };
      find(document).dispatchEvent(new CustomEvent("value-changed", {
        detail: { value: { holiday_period: "create" } }, bubbles: true, composed: true,
      }));
    });
    await page.getByRole("button", { name: SUBMIT }).click();

    const range = page.locator("ha-selector-bosch-buderus-holiday-date-range");
    try {
      await range.first().waitFor({ state: "attached", timeout: 15000 });
    } catch (error) {
      console.log("DIALOG:", await page.locator("dialog-data-entry-flow").first().innerText().catch(() => "-"));
      throw error;
    }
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
    await host("holiday_end").waitFor({ state: "hidden" });
    assert.equal(await shown("holiday_start"), true);
    // A new holiday starts with every circuit: both mode fields show; ECO:
    // the fixed temperature (without a valid stored value) stays hidden.
    const assignment = page.locator("ha-selector-bosch-buderus-holiday-assignment");
    const circuit = (value) => assignment.locator(`input[value="${value}"]`);
    assert.equal(await circuit("hc2").isChecked(), true);
    assert.equal(await circuit("dhw1").isChecked(), true);
    await host("holiday_heating_mode").waitFor({ state: "visible" });
    await host("holiday_dhw_mode").waitFor({ state: "visible" });
    assert.equal(await shown("holiday_fix_temperature"), false);
    // Only the heating circuit: the hot water field hides, its value stays.
    await circuit("dhw1").uncheck();
    await host("holiday_dhw_mode").waitFor({ state: "hidden" });
    await circuit("hc2").uncheck();
    await host("holiday_heating_mode").waitFor({ state: "hidden" });
    await assignment.getByText("Bitte wähle mindestens einen Kreis.").waitFor();
    await circuit("hc2").check();
    await host("holiday_heating_mode").waitFor({ state: "visible" });

    const picker = range.first();
    const open = picker.locator(".open");
    // The month the calendar shows, read from its 15th (never a day of a
    // neighbouring month), counted from today's month. The calendar opens at
    // the month of the chosen first day, which on the 1st of a month can be
    // the month before (the dialog left open over midnight below).
    const shownMonth = async () => {
      const label = await picker.locator(".days button").filter({ hasText: /^15$/ }).first().getAttribute("aria-label");
      const [, month, year] = label.split(".");
      return months(HOLIDAY_TODAY, year + "-" + month + "-01");
    };
    const day = async (iso) => {
      const wanted = months(HOLIDAY_TODAY, iso);
      while (await shownMonth() < wanted) await picker.locator(".next").click();
      while (await shownMonth() > wanted) await picker.locator(".prev").click();
      return picker.locator(".days button").filter({ hasText: new RegExp("^" + Number(iso.slice(8)) + "$") });
    };
    await open.click();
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
    await page.getByRole("button", { name: SUBMIT }).click();
    const past = page.getByText("Der erste Tag liegt in der Vergangenheit. Bitte wähle heute oder einen späteren Tag.");
    await past.waitFor();
    assert.equal(await past.isVisible(), true);
    assert.equal(await shown("holiday_start"), true);
    // The calendar then picks the first day again.
    await open.click();
    assert.match(await picker.locator(".hint").textContent(), /Ersten Urlaubstag/);
    await (await day(HOLIDAY_FIRST)).click();
    await (await day(HOLIDAY_LAST)).click();
    await picker.locator(".apply").click();
    await picker.locator("dialog").waitFor({ state: "hidden" });
    await page.getByRole("button", { name: SUBMIT }).click();
    try {
      await range.first().waitFor({ state: "detached", timeout: 15000 });
    } catch (error) {
      console.log("ALERTS:", await page.evaluate(() => {
        const found = [];
        const walk = (root) => {
          for (const node of root.querySelectorAll("*")) {
            if (node.localName === "ha-alert") found.push(node.textContent.trim());
            if (node.shadowRoot) walk(node.shadowRoot);
          }
        };
        walk(document);
        return found.join(" | ");
      }));
      throw error;
    }
    assert.deepEqual(errors, []);
    console.log("HOLIDAY_CREATED");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
