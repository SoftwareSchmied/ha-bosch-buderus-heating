// D53: status texts of the controls dialog and the holiday delete button.
const { chromium } = require("playwright");
const path = require("node:path");
const { dialogConfig } = require("./support/dialog-texts.cjs");
const assert = require("node:assert/strict");

const WWW = path.join(__dirname, "../../custom_components/bosch_buderus_heating/www");

(async () => {
  const browser = await chromium.launch({
    headless: true,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
  });
  const page = await browser.newPage({ locale: "de-DE" });
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.setContent(
    "<step-flow-form><ha-selector-bosch-buderus-controls></ha-selector-bosch-buderus-controls></step-flow-form>",
  );
  await page.addScriptTag({ path: path.join(WWW, "controls-dialog.js") });
  await page.evaluate((dialog) => {
    window.dialog = dialog;
  }, dialogConfig("controls"));
  const setup = (language, status, failure) =>
    page.evaluate(
      ([language, status, failure]) => {
        const selector = document.querySelector(
          "ha-selector-bosch-buderus-controls",
        );
        const rows = ["a", "b"].map((key) => ({
          key,
          group: "system",
          kind: "number",
          label: { de: "Wert " + key, en: "Value " + key },
          value: 20,
          minimum: 5,
          maximum: 30,
          step: 1,
          unit: "°C",
          available: true,
        }));
        selector.hass = { language };
        selector.selector = {
          "bosch-buderus-controls": { ...window.dialog, rows, status },
        };
        selector.value = { changes: {} };
        const form = document.querySelector("step-flow-form");
        form.domain = "bosch_buderus_heating";
        form.step = { step_id: "operate", flow_id: "example" };
        form.hass = {};
        form.flowConfig = {
          handleFlowStep: async () => {
            if (failure === "gone")
              throw { status_code: 404, body: { message: "Invalid flow specified" } };
            if (failure === "offline") throw new Error("offline");
            return { step_id: "operate" };
          },
        };
      },
      [language, status, failure],
    );
  const ui = page.locator("ha-selector-bosch-buderus-controls");
  const status = () => ui.locator(".status").textContent();

  await setup("de", "", null);
  await ui.getByLabel("Wert a", { exact: true }).fill("21");
  assert.equal(await status(), "1 ungespeicherte Änderung");
  await ui.getByLabel("Wert b", { exact: true }).fill("22");
  assert.equal(await status(), "2 ungespeicherte Änderungen");

  await setup("en", "", null);
  await ui.getByLabel("Value a", { exact: true }).fill("21");
  assert.equal(await status(), "1 unsaved change");
  await ui.getByLabel("Value b", { exact: true }).fill("22");
  assert.equal(await status(), "2 unsaved changes");

  // Languages that put the count after a label keep their one form.
  await setup("cs", "", null);
  await ui.getByLabel("Value a", { exact: true }).fill("21");
  assert.equal(await status(), "Neuložené změny: 1");

  // A room influence of 0 shows "off" (empty, value null): typing 0 is no
  // change, any other value is one.
  await page.evaluate(() => {
    const selector = document.querySelector(
      "ha-selector-bosch-buderus-controls",
    );
    const rows = [
      {
        key: "/heatingCircuits/hc1/roomInfluence",
        group: "heatingCircuits/hc1",
        kind: "number",
        label: { de: "Raumeinfluss", en: "Room influence" },
        value: null,
        off: true,
        minimum: 0,
        maximum: 10,
        step: 1,
        unit: "K",
        available: true,
      },
    ];
    selector.hass = { language: "de" };
    selector.selector = {
      "bosch-buderus-controls": { ...window.dialog, rows, status: "" },
    };
    selector.value = { changes: {} };
  });
  const influence = ui.getByLabel("Raumeinfluss", { exact: true });
  assert.equal(await influence.getAttribute("placeholder"), "Aus");
  const pending = "Änderungen werden erst mit Übernehmen geschrieben.";
  await influence.fill("0");
  assert.equal(await status(), pending);
  await influence.fill("2");
  assert.equal(await status(), "1 ungespeicherte Änderung");
  await influence.fill("0");
  assert.equal(await status(), pending);
  await influence.fill("");
  assert.equal(await status(), pending);

  // Where the gateway reports the minimum 1, 0 is no value to choose: typing
  // it is a change, which applying refuses as an invalid input.
  await page.evaluate(() => {
    const selector = document.querySelector(
      "ha-selector-bosch-buderus-controls",
    );
    const row = {
      key: "/heatingCircuits/hc1/roomInfluence",
      group: "heatingCircuits/hc1",
      kind: "number",
      label: { de: "Raumeinfluss", en: "Room influence" },
      value: null,
      off: true,
      minimum: 1,
      maximum: 10,
      step: 1,
      unit: "K",
      available: true,
    };
    selector.hass = { language: "de" };
    selector.selector = {
      "bosch-buderus-controls": { ...window.dialog, rows: [row], status: "" },
    };
    selector.value = { changes: {} };
  });
  const limited = ui.getByLabel("Raumeinfluss", { exact: true });
  assert.equal(await limited.getAttribute("placeholder"), "Aus");
  await limited.fill("0");
  assert.equal(await status(), "1 ungespeicherte Änderung");
  await limited.fill("");
  assert.equal(await status(), pending);

  // Only a value shown as "off" is 0: a number whose value is unknown (no
  // "off", value null) with the minimum 0 takes typing 0 as a change, so 0
  // can be written (RV095B TESTS T-B3).
  await page.evaluate(() => {
    const selector = document.querySelector(
      "ha-selector-bosch-buderus-controls",
    );
    const row = {
      key: "/heatingCircuits/hc1/roomInfluence",
      group: "heatingCircuits/hc1",
      kind: "number",
      label: { de: "Raumeinfluss", en: "Room influence" },
      value: null,
      minimum: 0,
      maximum: 10,
      step: 1,
      unit: "K",
      available: true,
    };
    selector.hass = { language: "de" };
    selector.selector = {
      "bosch-buderus-controls": { ...window.dialog, rows: [row], status: "" },
    };
    selector.value = { changes: {} };
  });
  const unknown = ui.getByLabel("Raumeinfluss", { exact: true });
  assert.notEqual(await unknown.getAttribute("placeholder"), "Aus");
  await unknown.fill("0");
  assert.equal(await status(), "1 ungespeicherte Änderung");
  await unknown.fill("");
  assert.equal(await status(), pending);

  await setup("de", "unchanged", null);
  assert.equal(await status(), "Keine Änderungen, nichts wurde geschrieben.");
  await setup("de", "saved", null);
  assert.equal(await status(), "Änderungen bestätigt.");

  // A flow HA no longer knows asks for a new dialog, not another try.
  await setup("de", "", "gone");
  await ui.getByRole("button", { name: "Werte neu laden", exact: true }).click();
  await page.waitForFunction(() =>
    document
      .querySelector("ha-selector-bosch-buderus-controls")
      .shadowRoot.querySelector(".error").textContent,
  );
  assert.equal(
    await ui.locator(".error").textContent(),
    "Bitte schließe den Dialog und öffne ihn erneut.",
  );
  await setup("de", "", "offline");
  await ui.locator(".error").evaluate((node) => (node.textContent = ""));
  await ui.getByRole("button", { name: "Werte neu laden", exact: true }).click();
  await page.waitForFunction(() =>
    document
      .querySelector("ha-selector-bosch-buderus-controls")
      .shadowRoot.querySelector(".error").textContent,
  );
  assert.equal(
    await ui.locator(".error").textContent(),
    "Die Werte konnten nicht neu geladen werden.",
  );

  // HA 2026.5 gives the flow form no domain: the options flow handler must
  // then be the config entry the server named, else the dialog stays put.
  const withoutDomain = async (handler) => {
    await setup("de", "", null);
    await page.evaluate((handler) => {
      const form = document.querySelector("step-flow-form");
      delete form.domain;
      form.step = { step_id: "operate", flow_id: "example", handler };
      window.refreshed = 0;
      const handle = form.flowConfig.handleFlowStep;
      form.flowConfig.handleFlowStep = async (...args) => {
        window.refreshed += 1;
        return handle(...args);
      };
      const selector = document.querySelector("ha-selector-bosch-buderus-controls");
      selector.selector = {
        "bosch-buderus-controls": {
          ...selector._config,
          entry_id: "entry-1",
        },
      };
    }, handler);
    await ui.locator(".error").evaluate((node) => (node.textContent = ""));
    await ui.getByRole("button", { name: "Werte neu laden", exact: true }).click();
  };
  await withoutDomain("entry-1");
  await page.waitForFunction(() => window.refreshed === 1);
  assert.equal(await ui.locator(".error").textContent(), "");
  await withoutDomain("entry-2");
  assert.equal(
    await ui.locator(".error").textContent(),
    "Bitte schließe den Dialog und öffne ihn erneut.",
  );
  assert.equal(await page.evaluate(() => window.refreshed), 0);

  // The holiday delete button: a lost flow asks for a new dialog as well.
  const holiday = await browser.newPage({ locale: "de-DE" });
  holiday.on("pageerror", (error) => errors.push(error.message));
  await holiday.setContent(
    "<step-flow-form><ha-form><ha-selector-bosch-buderus-holiday-delete></ha-selector-bosch-buderus-holiday-delete></ha-form></step-flow-form>",
  );
  await holiday.addScriptTag({ path: path.join(WWW, "holiday-dialog.js") });
  const deleteWith = async (failure, handler = null) => {
    await holiday.evaluate(
      ([dialog, failure, handler]) => {
        const button = document.querySelector(
          "ha-selector-bosch-buderus-holiday-delete",
        );
        button.hass = { language: "de" };
        button.selector = {
          "bosch-buderus-holiday-delete": { ...dialog, entry_id: "entry-1" },
        };
        button.label = "Löschen";
        const form = document.querySelector("step-flow-form");
        if (handler) delete form.domain;
        else form.domain = "bosch_buderus_heating";
        form.step = { step_id: "holiday", flow_id: "example", handler };
        form.hass = {};
        document.querySelector("ha-form").data = {};
        form.flowConfig = {
          handleFlowStep: async () => {
            throw failure === "gone" ? { status_code: 404 } : new Error("offline");
          },
        };
      },
      [dialogConfig("holiday"), failure, handler],
    );
    const button = holiday.locator("ha-selector-bosch-buderus-holiday-delete");
    await button.getByRole("button").click();
    await holiday.waitForFunction(() =>
      document
        .querySelector("ha-selector-bosch-buderus-holiday-delete")
        .shadowRoot.querySelector("p").textContent,
    );
    const text = await button.locator("p").textContent();
    await button.locator("p").evaluate((node) => (node.textContent = ""));
    return text;
  };
  assert.equal(
    await deleteWith("gone"),
    "Bitte schließe den Dialog und öffne ihn erneut.",
  );
  assert.match(await deleteWith("offline"), /Löschbestätigung/);
  // Without a domain (HA 2026.5) the handler names the flow.
  assert.equal(
    await deleteWith("gone", "entry-1"),
    "Bitte schließe den Dialog und öffne ihn erneut.",
  );
  assert.match(await deleteWith("gone", "entry-2"), /Löschbestätigung/);

  assert.deepEqual(errors, []);
  await browser.close();
  console.log(
    "Controls status: singular and plural counts, unchanged, lost flow and holiday reopen passed.",
  );
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
