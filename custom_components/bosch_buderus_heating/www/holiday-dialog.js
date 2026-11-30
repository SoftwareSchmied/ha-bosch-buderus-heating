// Only holiday selectors are registered. No existing element is patched.
// The server sends the texts of every language that has a data file
// (i18n/<code>.json); the profile language picks one, else English.
const holidayLanguage = (language, texts, aliases) => {
  const tag = String(language || "")
    .trim()
    .toLowerCase()
    .replace("_", "-");
  const base = tag.split("-")[0];
  const known = new Map(
    Object.keys(texts || {}).map((code) => [code.toLowerCase(), code]),
  );
  for (const candidate of [tag, aliases?.[tag], base, aliases?.[base]]) {
    if (candidate && known.has(candidate)) return known.get(candidate);
  }
  return "en";
};
const holidayText = (hass, config, key) => {
  const texts = config?.texts || {};
  const code = holidayLanguage(hass?.language, texts, config?.aliases);
  return texts[code]?.[key] ?? texts.en?.[key] ?? "";
};

// X57.1: the native form around a selector, found from the selector only.
const holidayForm = (element) => {
  for (let node = element; node; node = node.parentElement || node.getRootNode()?.host) {
    if (node.localName === "ha-form") return node;
  }
  return undefined;
};
const holidayDay = (text) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(text || ""));
  return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : undefined;
};
const holidayMoment = (text) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(String(text || ""));
  return match
    ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]), Number(match[4]), Number(match[5]))
    : undefined;
};
// The length of the holiday and when normal operation returns, below the
// last field: whole days count both the first and the last day; with clock
// times normal operation returns at the end.
const holidaySummary = (hass, config, data, wholeDays) => {
  const language = hass?.locale?.language || hass?.language || undefined;
  const format = (date, withTime) => {
    try {
      return new Intl.DateTimeFormat(language, {
        weekday: "long", year: "numeric", month: "long", day: "numeric",
        ...(withTime ? { hour: "2-digit", minute: "2-digit" } : {}),
      }).format(date);
    } catch (_err) {
      return date.toLocaleString();
    }
  };
  if (wholeDays) {
    const first = holidayDay(data?.holiday_start);
    const last = holidayDay(data?.holiday_end);
    if (!first || !last || last < first) return [];
    const days = Math.round((last - first) / 86400000) + 1;
    const back = new Date(last.getFullYear(), last.getMonth(), last.getDate() + 1);
    return [
      days === 1
        ? holidayText(hass, config, "durationOne")
        : holidayText(hass, config, "durationMany").replace("{days}", String(days)),
      holidayText(hass, config, "normalFrom").replace("{date}", format(back, false)),
    ];
  }
  const start = holidayMoment(data?.holiday_start);
  const end = holidayMoment(data?.holiday_end);
  if (!start || !end || end <= start) return [];
  return [holidayText(hass, config, "normalFrom").replace("{date}", format(end, true))];
};

class BoschBuderusHolidayDateTime extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; }
        .label { display: block; margin: 0 0 8px; color: var(--primary-text-color); }
        .fields { display: grid; grid-template-columns: minmax(0, 1fr) minmax(108px, .65fr); gap: 8px; }
        input {
          box-sizing: border-box; width: 100%; min-width: 0; min-height: 56px;
          font: inherit; padding: 12px; border: 0;
          border-radius: 4px 4px 0 0; border-bottom: 1px solid var(--secondary-text-color, #666);
          color: var(--primary-text-color, #212121); background: var(--input-fill-color, #f1f1f1);
          color-scheme: var(--ha-color-scheme, light);
        }
        input:focus { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: -2px; }
        input:disabled { opacity: .5; }
        .summary { margin: 8px 0 0; color: var(--secondary-text-color, #666); }
        .summary:empty { display: none; }
      </style>
      <span class="label"></span>
      <div class="fields"><input type="date"><input type="time" step="900"></div>
      <div class="summary" aria-live="polite"></div>`;
    this._date = this.shadowRoot.querySelector('input[type="date"]');
    this._time = this.shadowRoot.querySelector('input[type="time"]');
    for (const input of [this._date, this._time]) {
      input.addEventListener("input", () => {
        this._value = this._date.value && this._time.value
          ? `${this._date.value}T${this._time.value}` : "";
        this.dispatchEvent(new CustomEvent("value-changed", {
          detail: { value: this._value }, bubbles: true, composed: true,
        }));
        this._summary();
      });
    }
  }
  set value(value) {
    if (value === this._value) return;
    this._value = value;
    const [date = "", time = ""] = String(value || "").split("T");
    this._date.value = date;
    this._time.value = time || this._defaultTime || "";
    this._summary();
  }
  get value() { return this._value; }
  set selector(value) {
    this._config = value?.["bosch-buderus-holiday-datetime"];
    this._defaultTime = this._config?.default_time || "";
    this._last = Boolean(this._config?.last);
    if (!this._value && !this._time.value) this._time.value = this._defaultTime;
    this._labels();
    this._summary();
  }
  set hass(value) { this._hass = value; this._labels(); this._summary(); }
  set label(value) { this._label = value || ""; this._labels(); }
  set required(value) { this._date.required = this._time.required = Boolean(value); }
  set disabled(value) { this._date.disabled = this._time.disabled = Boolean(value); }
  _labels() {
    this.shadowRoot.querySelector(".label").textContent = this._label || "";
    this._date.setAttribute("aria-label", `${this._label || ""}: ${holidayText(this._hass, this._config, "date")}`);
    this._time.setAttribute("aria-label", `${this._label || ""}: ${holidayText(this._hass, this._config, "time")}`);
  }
  focus() { this._date.focus(); }
  reportValidity() { return this._date.reportValidity() && this._time.reportValidity(); }
  get _wholeDays() { return false; }
  connectedCallback() {
    // The selector may be set before or after the field joins the form.
    this._form = holidayForm(this);
    // The form announces its whole data; a field's own announcement (a
    // text) is left to the form.
    this._onForm = (event) => {
      const data = event.detail?.value;
      if (event.target === this._form && data && typeof data === "object") this._summary(data);
    };
    this._form?.addEventListener("value-changed", this._onForm);
    this._summary(this._form?.data);
  }
  disconnectedCallback() {
    this._form?.removeEventListener("value-changed", this._onForm);
    this._form = undefined;
  }
  _summary(data) {
    const box = this.shadowRoot.querySelector(".summary");
    if (!this._last) { box.textContent = ""; return; }
    // The field's own value is the newest; the form holds the first day.
    const current = { ...(data || this._form?.data || {}), holiday_end: this._value };
    const first = String(current.holiday_start || "").split("T")[0];
    this._date.min = first;
    box.replaceChildren(...holidaySummary(this._hass, this._config, current, this._wholeDays)
      .map((line) => Object.assign(document.createElement("div"), { textContent: line })));
  }
}

// X57.1: one day of a holiday of whole days. The last day offers days from
// the first day on and shows the length and the return of normal operation.
class BoschBuderusHolidayDate extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; }
        .label { display: block; margin: 0 0 8px; color: var(--primary-text-color); }
        input {
          box-sizing: border-box; width: 100%; min-width: 0; min-height: 56px;
          font: inherit; padding: 12px; border: 0;
          border-radius: 4px 4px 0 0; border-bottom: 1px solid var(--secondary-text-color, #666);
          color: var(--primary-text-color, #212121); background: var(--input-fill-color, #f1f1f1);
          color-scheme: var(--ha-color-scheme, light);
        }
        input:focus { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: -2px; }
        input:disabled { opacity: .5; }
        .summary { margin: 8px 0 0; color: var(--secondary-text-color, #666); }
        .summary:empty { display: none; }
        .calendar-toggle { margin-top: 6px; }
        .calendar { margin-top: 8px; border: 1px solid var(--divider-color); padding: 8px; border-radius: 8px; }
        .calendar[hidden], .calendar-toggle[hidden] { display: none; }
        .month { display: flex; align-items: center; justify-content: space-between; }
        .days { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 2px; margin-top: 8px; }
        .days button { min-height: 36px; border: 0; border-radius: 4px; background: transparent; color: var(--primary-text-color); font: inherit; }
        .days button:disabled { opacity: .45; }
        .days button.occupied { background: var(--error-color, #db4437); color: white; opacity: .85; }
        .days button.selected { background: var(--primary-color, #03a9f4); color: var(--text-primary-color, white); }
        .days span { text-align: center; font-size: .85em; }
        .calendar button:focus-visible { outline: 2px solid var(--primary-color); }
        .calendar button { cursor: pointer; }
        .calendar button:disabled { cursor: default; }
      </style>
      <span class="label"></span>
      <input type="date">
      <button class="calendar-toggle" type="button" aria-expanded="false" hidden>▦</button>
      <div class="calendar" hidden>
        <div class="month"><button type="button" class="prev">‹</button><strong></strong><button type="button" class="next">›</button></div>
        <div class="days"></div>
      </div>
      <div class="summary" aria-live="polite"></div>`;
    this._date = this.shadowRoot.querySelector("input");
    this._calendar = this.shadowRoot.querySelector(".calendar");
    this._toggle = this.shadowRoot.querySelector(".calendar-toggle");
    this._toggle.addEventListener("click", () => this._openCalendar());
    this.shadowRoot.querySelector(".prev").addEventListener("click", () => this._moveMonth(-1));
    this.shadowRoot.querySelector(".next").addEventListener("click", () => this._moveMonth(1));
    this.shadowRoot.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && event.target instanceof HTMLButtonElement) event.stopPropagation();
      if (event.key === "Escape" && !this._calendar.hidden) {
        event.stopPropagation();
        this._closeCalendar();
        this._toggle.focus();
      }
    });
    this._date.addEventListener("input", () => {
      this._value = this._date.value;
      this.dispatchEvent(new CustomEvent("value-changed", {
        detail: { value: this._value }, bubbles: true, composed: true,
      }));
      this._summary();
    });
  }
  set value(value) {
    if (value === this._value) return;
    this._value = value || "";
    this._date.value = this._value;
    this._summary();
  }
  get value() { return this._value; }
  set selector(value) {
    this._config = value?.["bosch-buderus-holiday-date"];
    this._last = Boolean(this._config?.last);
    this._toggle.hidden = !this._config?.calendar;
    if (!this._config?.calendar) this._closeCalendar();
    this._labels();
    this._summary();
  }
  set hass(value) { this._hass = value; this._labels(); this._summary(); }
  set label(value) { this._label = value || ""; this._labels(); }
  set required(value) { this._date.required = Boolean(value); }
  set disabled(value) { this._date.disabled = this._toggle.disabled = Boolean(value); }
  _labels() {
    this.shadowRoot.querySelector(".label").textContent = this._label || "";
    this._date.setAttribute("aria-label", this._label || "");
    this._toggle.setAttribute("aria-label", this._label || holidayText(this._hass, this._config, "date"));
  }
  focus() { this._date.focus(); }
  reportValidity() { return this._date.reportValidity(); }
  _isoDay(day) {
    return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}-${String(day.getDate()).padStart(2, "0")}`;
  }
  _occupied(start, end = start) {
    return (this._config?.calendar?.occupied || []).some((period) => period.start <= end && period.end >= start);
  }
  _available(day, first) {
    const today = this._config?.calendar?.today;
    return (!today || day >= today) && !this._occupied(day) &&
      (!this._last || !first || (day >= first && !this._occupied(first, day)));
  }
  _closeCalendar() {
    this._calendar.hidden = true;
    this._toggle.setAttribute("aria-expanded", "false");
  }
  _openCalendar() {
    if (!this._calendar.hidden) { this._closeCalendar(); return; }
    const anchor = holidayDay(this._value) || holidayDay(this._form?.data?.holiday_start) ||
      holidayDay(this._config?.calendar?.today) || new Date();
    this._month = new Date(anchor.getFullYear(), anchor.getMonth(), 1);
    this._calendar.hidden = false;
    this._toggle.setAttribute("aria-expanded", "true");
    this._renderCalendar();
  }
  _moveMonth(delta) {
    this._month.setMonth(this._month.getMonth() + delta);
    this._renderCalendar();
  }
  _renderCalendar() {
    if (this._calendar.hidden || !this._month) return;
    const language = this._hass?.locale?.language || this._hass?.language;
    const monthFormat = new Intl.DateTimeFormat(language, { month: "long", year: "numeric" });
    const dayFormat = new Intl.DateTimeFormat(language, { dateStyle: "full" });
    const weekFormat = new Intl.DateTimeFormat(language, { weekday: "short" });
    const year = this._month.getFullYear(), month = this._month.getMonth();
    this._calendar.querySelector("strong").textContent = monthFormat.format(this._month);
    this._calendar.querySelector(".prev").setAttribute("aria-label", monthFormat.format(new Date(year, month - 1, 1)));
    this._calendar.querySelector(".next").setAttribute("aria-label", monthFormat.format(new Date(year, month + 1, 1)));
    const grid = this._calendar.querySelector(".days");
    grid.replaceChildren();
    for (let i = 0; i < 7; i++) {
      grid.append(Object.assign(document.createElement("span"), { textContent: weekFormat.format(new Date(2024, 0, i + 1)) }));
    }
    const offset = (this._month.getDay() + 6) % 7;
    for (let i = 0; i < offset; i++) grid.append(document.createElement("span"));
    const first = this._form?.data?.holiday_start || "";
    for (let day = 1; day <= new Date(year, month + 1, 0).getDate(); day++) {
      const date = new Date(year, month, day), iso = this._isoDay(date);
      const button = Object.assign(document.createElement("button"), { type: "button", textContent: String(day) });
      button.setAttribute("aria-label", dayFormat.format(date));
      button.disabled = !this._available(iso, first);
      if (this._occupied(iso)) button.className = "occupied";
      else if (iso === this._value) button.className = "selected";
      button.addEventListener("click", () => {
        this._date.value = iso;
        this._date.dispatchEvent(new Event("input"));
        this._closeCalendar();
        this._toggle.focus();
      });
      grid.append(button);
    }
  }
  get _wholeDays() { return true; }
  connectedCallback() {
    // The selector may be set before or after the field joins the form.
    this._form = holidayForm(this);
    // The form announces its whole data; a field's own announcement (a
    // text) is left to the form.
    this._onForm = (event) => {
      const data = event.detail?.value;
      if (event.target === this._form && data && typeof data === "object") this._summary(data);
    };
    this._form?.addEventListener("value-changed", this._onForm);
    this._summary(this._form?.data);
  }
  disconnectedCallback() {
    this._form?.removeEventListener("value-changed", this._onForm);
    this._form = undefined;
  }
  _summary(data) {
    const box = this.shadowRoot.querySelector(".summary");
    const calendar = this._config?.calendar;
    const today = calendar?.today || "";
    const firstDay = String((data || this._form?.data)?.holiday_start || "");
    const original = this._config?.calendar?.original_start;
    this._date.min = !this._last && original && original < today ? original :
      this._last && firstDay > today ? firstDay : today;
    const first = this._last ? firstDay : this._value;
    const last = this._value;
    const invalid = calendar && this._value && (this._occupied(first || last, last) ||
      (this._value < today && (this._last || this._value !== original)));
    this._date.setCustomValidity(invalid ? this._label || holidayText(this._hass, this._config, "date") : "");
    this._renderCalendar();
    if (!this._last) { box.textContent = ""; return; }
    // The field's own value is the newest; the form holds the first day.
    const current = { ...(data || this._form?.data || {}), holiday_end: this._value };
    const lower = String(current.holiday_start || "").split("T")[0];
    if (lower > this._date.min) this._date.min = lower;
    box.replaceChildren(...holidaySummary(this._hass, this._config, current, this._wholeDays)
      .map((line) => Object.assign(document.createElement("div"), { textContent: line })));
  }
}

class BoschBuderusHolidayDelete extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; }
        button {
          display: inline-flex; align-items: center; gap: 8px;
          padding: 12px 16px; min-height: 44px;
          border: 1px solid var(--error-color, #db4437); border-radius: 8px;
          color: var(--error-color, #db4437); background: transparent;
          font: inherit; text-align: start; cursor: pointer;
        }
        button:focus-visible { outline: 2px solid currentColor; outline-offset: 3px; }
        button:disabled { opacity: .5; cursor: default; }
        svg { flex: 0 0 20px; width: 20px; height: 20px; fill: currentColor; }
        p { color: var(--error-color, #db4437); margin: 8px 0 0; }
        p:empty { display: none; }
      </style>
      <button type="button">
        <svg aria-hidden="true" viewBox="0 0 24 24"><path d="M6 19a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V7H6v12M19 4h-3.5l-1-1h-5l-1 1H5v2h14V4Z"/></svg>
        <span></span>
      </button>
      <p role="alert"></p>`;
    this._button = this.shadowRoot.querySelector("button");
    this._button.addEventListener("click", () => this._openConfirmation());
    // HA submits its outer form on every Enter keydown, which would save the
    // holiday instead of deleting it. The key opens the confirmation here and
    // never reaches the form; the native activation is suppressed so it
    // cannot ask a second time.
    for (const type of ["keydown", "keyup"]) {
      this._button.addEventListener(type, (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        event.stopPropagation();
        if (type === "keydown" && !event.repeat) this._openConfirmation();
      });
    }
  }

  set label(value) {
    this.shadowRoot.querySelector("span").textContent = value || "";
  }

  set selector(value) {
    this._config = value?.["bosch-buderus-holiday-delete"];
  }

  set disabled(value) {
    this._disabled = Boolean(value);
    this._button.disabled = this._disabled || this._busy;
  }

  focus() { this._button.focus(); }
  reportValidity() { return true; }

  async _openConfirmation() {
    if (this._busy || this._disabled) return;
    let form;
    let flow;
    // Use the native form's public data and flow handler. Shadow roots are
    // traversed only from this selector, never through unrelated dialogs.
    for (let node = this; node; node = node.parentElement || node.getRootNode()?.host) {
      if (node.localName === "ha-form") form = node;
      if (node.localName === "step-flow-form") { flow = node; break; }
    }
    const message = this.shadowRoot.querySelector("p");
    const error = holidayText(this.hass, this._config, "deleteFailed");
    if (!form || flow?.domain !== "bosch_buderus_heating" ||
        !["holiday", "legacy_holiday"].includes(flow.step?.step_id) || !flow.flowConfig?.handleFlowStep) {
      message.textContent = error;
      return;
    }
    // HA manages both disabled states itself: the request only blocks the
    // button and afterwards keeps what HA set, before or meanwhile.
    const formWasDisabled = form.disabled;
    this._busy = true;
    this._button.disabled = true;
    form.disabled = true;
    message.textContent = "";
    const fire = (name, detail) => this.dispatchEvent(new CustomEvent(name, {
      detail, bubbles: true, composed: true,
    }));
    fire("flow-step-footer-state-changed", { loading: true });
    const flowId = flow.step.flow_id;
    try {
      const step = await flow.flowConfig.handleFlowStep(flow.hass, flowId, {
        ...form.data, holiday_delete: true,
      });
      if (this.isConnected && flow.step.flow_id === flowId) fire("flow-update", { step });
    } catch (err) {
      // D53: a flow HA no longer knows (404, e.g. after a restart) needs a
      // new dialog, not another try.
      message.textContent =
        err?.status_code === 404 || err?.status === 404
          ? holidayText(this.hass, this._config, "reopen")
          : error;
    } finally {
      this._busy = false;
      this.disabled = this._disabled;
      form.disabled = formWasDisabled;
      if (this.isConnected) fire("flow-step-footer-state-changed", { loading: false });
    }
  }
}

if (!customElements.get("ha-selector-bosch-buderus-holiday-delete")) {
  customElements.define("ha-selector-bosch-buderus-holiday-delete", BoschBuderusHolidayDelete);
}
if (!customElements.get("ha-selector-bosch-buderus-holiday-datetime")) {
  customElements.define("ha-selector-bosch-buderus-holiday-datetime", BoschBuderusHolidayDateTime);
}
if (!customElements.get("ha-selector-bosch-buderus-holiday-date")) {
  customElements.define("ha-selector-bosch-buderus-holiday-date", BoschBuderusHolidayDate);
}
