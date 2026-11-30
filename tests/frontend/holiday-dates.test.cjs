const { chromium } = require("playwright");
const path = require("node:path");
const { dialogConfig } = require("./support/dialog-texts.cjs");
const assert = require("node:assert/strict");

// X57.1: the holiday dates of an iCom system (whole days) and of a K40 (date
// and time), with the length of the holiday and the return of normal
// operation below the last field. The form around the fields stands in for
// Home Assistant's: it keeps the data and announces it after every change.
(async () => {
  const browser = await chromium.launch({
    headless: true,
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 760, height: 900 } });
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.setContent("<ha-form></ha-form>");
    await page.addScriptTag({
      path: path.join(
        __dirname,
        "../../custom_components/bosch_buderus_heating/www/holiday-dialog.js",
      ),
    });
    await page.evaluate((dialog) => {
      window.dialog = dialog;
    }, dialogConfig("holiday"));

    // Two fields of one form, each of the given selector type.
    const open = (type, language, data) =>
      page.evaluate(
        ({ type, language, data }) => {
          const old = document.querySelector("ha-form");
          const form = document.createElement("ha-form");
          old.replaceWith(form);
          form.data = { ...data };
          form.announced = 0;
          form.addEventListener("value-changed", (event) => {
            if (event.target === form) return;
            form.data = { ...form.data, [event.target.dataset.name]: event.detail.value };
            form.announced++;
            form.dispatchEvent(
              new CustomEvent("value-changed", {
                detail: { value: form.data },
                bubbles: true,
                composed: true,
              }),
            );
          });
          for (const name of ["holiday_start", "holiday_end"]) {
            const field = document.createElement(`ha-selector-${type}`);
            field.dataset.name = name;
            form.append(field);
            field.hass = { language, locale: { language } };
            field.label = name;
            field.selector = {
              [type]: { ...window.dialog, last: name === "holiday_end" },
            };
            field.value = data[name];
          }
        },
        { type, language, data },
      );
    const summary = (name) =>
      page.evaluate(
        (name) =>
          [
            ...document
              .querySelector(`[data-name="${name}"]`)
              .shadowRoot.querySelectorAll(".summary div"),
          ].map((line) => line.textContent),
        name,
      );
    const dateInput = (name) => page.locator(`[data-name="${name}"] input[type="date"]`);

    // iCom: whole days, both days count.
    const icom = "bosch-buderus-holiday-date";
    await open(icom, "de", { holiday_start: "2030-11-01", holiday_end: "2030-11-03" });
    assert.deepEqual(await summary("holiday_end"), [
      "Urlaubsdauer: 3 Tage",
      "Normalbetrieb ab: Montag, 4. November 2030",
    ]);
    assert.deepEqual(await summary("holiday_start"), []);
    // The last day offers the days from the first day on.
    assert.equal(await dateInput("holiday_end").evaluate((input) => input.min), "2030-11-01");

    // A holiday of one day.
    await dateInput("holiday_end").fill("2030-11-01");
    assert.deepEqual(await summary("holiday_end"), [
      "Urlaubsdauer: 1 Tag",
      "Normalbetrieb ab: Samstag, 2. November 2030",
    ]);
    assert.equal(await page.evaluate(() => document.querySelector("ha-form").data.holiday_end), "2030-11-01");

    // A new first day: the last field follows the form's announcement.
    await dateInput("holiday_start").fill("2030-10-30");
    assert.equal(await dateInput("holiday_end").evaluate((input) => input.min), "2030-10-30");
    assert.deepEqual(await summary("holiday_end"), [
      "Urlaubsdauer: 3 Tage",
      "Normalbetrieb ab: Samstag, 2. November 2030",
    ]);

    // An end before the start shows nothing; the server explains it.
    await dateInput("holiday_end").fill("2030-10-29");
    assert.deepEqual(await summary("holiday_end"), []);

    // Another language, an empty new holiday.
    await open(icom, "en", { holiday_start: "", holiday_end: "" });
    assert.deepEqual(await summary("holiday_end"), []);
    await dateInput("holiday_start").fill("2030-12-24");
    await dateInput("holiday_end").fill("2030-12-26");
    assert.deepEqual(await summary("holiday_end"), [
      "Holiday duration: 3 days",
      "Normal operation from: Friday, December 27, 2030",
    ]);

    // K40: date and time; normal operation returns at the end.
    const k40 = "bosch-buderus-holiday-datetime";
    await open(k40, "de", {
      holiday_start: "2030-08-01T08:00",
      holiday_end: "2030-08-09T00:00",
    });
    let lines = await summary("holiday_end");
    assert.equal(lines.length, 1);
    assert.match(lines[0], /^Normalbetrieb ab: Freitag, 9\. August 2030.*00:00$/);
    assert.deepEqual(await summary("holiday_start"), []);
    // Quarter hours in the time picker.
    const time = page.locator('[data-name="holiday_end"] input[type="time"]');
    assert.equal(await time.getAttribute("step"), "900");
    await time.fill("18:30");
    lines = await summary("holiday_end");
    assert.match(lines[0], /9\. August 2030.*18:30$/);
    assert.equal(
      await page.evaluate(() => document.querySelector("ha-form").data.holiday_end),
      "2030-08-09T18:30",
    );
    // An end before the start shows nothing.
    await dateInput("holiday_end").fill("2030-07-30");
    assert.deepEqual(await summary("holiday_end"), []);

    // The iCom availability calendar uses two native form values, but
    // renders one range picker. Use the same shadow boundaries as HA.
    await page.evaluate(() => {
      const form = document.createElement("ha-form");
      document.querySelector("ha-form").replaceWith(form);
      form.attachShadow({ mode: "open" });
      form.data = {
        holiday_start: "2030-11-18",
        holiday_end: "2030-11-22",
        holiday_assigned_to: ["hc2", "dhw1"],
        holiday_heating_mode: "eco",
      };
      form.addEventListener("value-changed", (event) => {
        const host = event.composedPath().find((node) => node.localName === "ha-selector");
        if (!host) return;
        form.data = { ...form.data, [host.dataset.name]: event.detail.value };
        form.dispatchEvent(new CustomEvent("value-changed", {
          detail: { value: form.data }, bubbles: true, composed: true,
        }));
      });
      const addField = (name, type, config = {}) => {
        const host = document.createElement("ha-selector");
        host.name = name;
        host.style.display = "block";
        host.dataset.name = name;
        host.attachShadow({ mode: "open" });
        form.shadowRoot.append(host);
        if (!type) return host;
        const field = document.createElement("ha-selector-" + type);
        host.shadowRoot.append(field);
        field.hass = { language: "de", locale: { language: "de" } };
        field.label = name;
        field.selector = { [type]: { ...window.dialog, ...config } };
        field.value = form.data[name];
        return host;
      };
      const range = "bosch-buderus-holiday-date-range";
      const calendar = {
        today: "2030-11-05",
        occupied: [
          { start: "2030-11-10", end: "2030-11-16" },
          { start: "2030-12-01", end: "2030-12-03" },
        ],
        original_start: "2030-11-18",
      };
      addField("holiday_start", range, { last: false, calendar });
      addField("holiday_end", range, { last: true, calendar });
      addField("holiday_assigned_to", "bosch-buderus-holiday-assignment", {
        options: [{ value: "hc2", label: "Heizkreis 2" }, { value: "dhw1", label: "Warmwasser 1" }],
      });
      for (const name of ["holiday_heating_mode", "holiday_fix_temperature", "holiday_dhw_mode"]) {
        const host = addField(name);
        host.shadowRoot.append(document.createElement("div"));
        host.shadowRoot.firstChild.textContent = name;
      }
    });
    const startHost = page.locator('[data-name="holiday_start"]');
    const endHost = page.locator('[data-name="holiday_end"]');
    await endHost.waitFor({ state: "hidden" });
    await startHost.locator(".open").click();
    const day = (n) => startHost.locator(".days button").filter({ hasText: new RegExp("^" + n + "$") });
    // Past days are refused; the days of another holiday are only marked,
    // since two holidays may cover different circuits on the same days.
    assert.equal(await day(4).isDisabled(), true);
    assert.equal(await day(5).isDisabled(), false);
    assert.equal(await day(10).isDisabled(), false);
    assert.equal(await day(10).getAttribute("class"), "occupied");
    assert.equal(await day(18).getAttribute("class"), "edge");
    assert.equal(await day(18).getAttribute("aria-pressed"), "true");
    await day(8).click();
    assert.equal(await day(17).isDisabled(), false);
    assert.equal(await day(7).isDisabled(), false);
    await day(9).click();
    await startHost.locator(".cancel").click();
    assert.equal(await page.evaluate(() => document.querySelector("ha-form").data.holiday_start), "2030-11-18");

    // Cross-month range, also across the days of another holiday.
    await startHost.locator(".open").click();
    await day(28).click();
    await startHost.locator(".next").click();
    assert.equal(await day(2).getAttribute("class"), "occupied");
    assert.equal(await day(4).isDisabled(), false);
    await startHost.locator(".prev").click();
    await day(30).click();
    await startHost.locator(".apply").click();
    assert.deepEqual(await page.evaluate(() => {
      const { holiday_start, holiday_end } = document.querySelector("ha-form").data;
      return [holiday_start, holiday_end];
    }), ["2030-11-28", "2030-11-30"]);

    // A range over occupied days keeps both marks and is applied.
    await startHost.locator(".open").click();
    await day(8).click();
    await day(12).click();
    assert.equal(await day(8).getAttribute("class"), "edge");
    assert.equal(await day(10).getAttribute("class"), "inside occupied");
    assert.equal(await day(12).getAttribute("class"), "edge occupied");
    await startHost.locator(".apply").click();
    assert.deepEqual(await page.evaluate(() => {
      const { holiday_start, holiday_end } = document.querySelector("ha-form").data;
      return [holiday_start, holiday_end];
    }), ["2030-11-08", "2030-11-12"]);

    // A holiday that is over, or a first day that became past while the
    // dialog stayed open, gets a new first day; a started holiday keeps its
    // own first day, only its last day is picked.
    const setDates = (start, end, original) => page.evaluate(([start, end, original]) => {
      const root = document.querySelector("ha-form").shadowRoot;
      for (const [name, value] of [["holiday_start", start], ["holiday_end", end]]) {
        const field = root.querySelector(`[data-name="${name}"]`).shadowRoot.firstChild;
        field._config.calendar.original_start = original;
        field.value = value;
      }
    }, [start, end, original]);
    await setDates("2030-10-01", "2030-10-03", "2030-10-01");
    await startHost.locator(".open").click();
    assert.match(await startHost.locator(".hint").textContent(), /Ersten Urlaubstag/);
    await startHost.locator(".cancel").click();
    await setDates("2030-11-01", "2030-11-08", null);
    await startHost.locator(".open").click();
    assert.match(await startHost.locator(".hint").textContent(), /Ersten Urlaubstag/);
    await startHost.locator(".cancel").click();
    await setDates("2030-11-01", "2030-11-08", "2030-11-01");
    await startHost.locator(".open").click();
    assert.match(await startHost.locator(".hint").textContent(), /Letzten Urlaubstag/);
    await startHost.locator(".cancel").click();

    // Changing circuits never clears the hidden mode values.
    const assignment = page.locator('[data-name="holiday_assigned_to"]');
    const heatingMode = page.locator('[data-name="holiday_heating_mode"]');
    const fixed = page.locator('[data-name="holiday_fix_temperature"]');
    const waterMode = page.locator('[data-name="holiday_dhw_mode"]');
    await fixed.waitFor({ state: "hidden" });
    await assignment.locator('input[value="hc2"]').uncheck();
    await heatingMode.waitFor({ state: "hidden" });
    assert.equal(await waterMode.isVisible(), true);
    await assignment.locator('input[value="hc2"]').check();
    await heatingMode.waitFor({ state: "visible" });
    await page.evaluate(() => {
      const form = document.querySelector("ha-form");
      form.data.holiday_heating_mode = "fix_temperature";
      form.dispatchEvent(new CustomEvent("value-changed", { detail: { value: form.data } }));
    });
    await fixed.waitFor({ state: "visible" });
    await assignment.locator('input[value="dhw1"]').uncheck();
    await waterMode.waitFor({ state: "hidden" });
    await assignment.locator('input[value="hc2"]').uncheck();
    await fixed.waitFor({ state: "hidden" });
    assert.equal(await assignment.locator("ha-selector-bosch-buderus-holiday-assignment").evaluate(el => el.reportValidity()), false);
    assert.equal(await page.evaluate(() => document.querySelector("ha-form").data.holiday_heating_mode), "fix_temperature");

    assert.deepEqual(errors, []);
    console.log("holiday dates: ok");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
