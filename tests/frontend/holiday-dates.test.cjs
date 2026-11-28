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

    assert.deepEqual(errors, []);
    console.log("holiday dates: ok");
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
