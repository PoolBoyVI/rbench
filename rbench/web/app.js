// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// rbench's page (design 2.3, 6): router, state, the API client, the event stream and the parts every screen uses.
// The page talks only to rbench's own local API (design 7.3.9) and its event stream (7.3.4). Every value goes into
// the page as text (text nodes, textContent): runner names, labels and log lines are untrusted. No inline script or
// style: computed looks (a runner's colour, a bar's width) are set through the element's style object.
"use strict";
(function () {
  const RB = window.RB = {views: {}, data: {app: null, runners: null, settings: null}};

  // ------------------------------------------------------------------ constants

  RB.TABS = [["home", "Home"], ["setup", "Setup"], ["runners", "Runners"], ["lab", "Lab testing"], ["run", "Run"], ["results", "Results"],
             ["compare", "Compare"], ["advanced", "Advanced"], ["settings", "Settings"], ["about", "About"]];
  RB.EVENT_TYPES = ["job_started", "run_created", "preflight", "elevation", "capture_ready", "runner_started",
                    "runner_log", "loading", "world_reached", "pass", "stop_requested", "runner_stopped", "analysis",
                    "run_finished", "job_finished", "stage", "error", "task_started", "task_progress",
                    "task_finished", "runners_changed"];
  // The presets and the route's zones the Run screen offers. The API has no list of them (see the work package's
  // open points); the plan (POST /api/jobs/plan) names the preset it will use and refuses an unknown one.
  RB.PRESETS = [
    {name: "a", title: "4K output, DLSS Quality (render 2560x1440), frame generation off", vendor: "nvidia"},
    {name: "b", title: "4K output, upscaler off (the title's own), frame generation off", vendor: "other"},
    {name: "a-taa1", title: "preset a with the title's temporal anti-aliasing at 1 in every runner", advanced: true},
  ];
  RB.ZONES = [{zone: 1, name: "island-road", s: 60}, {zone: 2, name: "downtown", s: 60}, {zone: 3, name: "coast", s: 60},
              {zone: 4, name: "port-road", s: 51}, {zone: 5, name: "house", s: 46}, {zone: 6, name: "fast-drive", s: 172}];
  // The weathers a flight can have (rbench/weather.py); the first one is the route's own.
  RB.WEATHERS = [["sunny", "Sunny"], ["overcast", "Overcast"], ["fog", "Fog"], ["rain", "Rain"]];
  RB.NEUTRAL = "#a6adbb";
  RB.SURFACE = "#16181d";
  RB.GRID = "#2a2e37";
  RB.STATUS_COLORS = {good: "#0aac23", warn: "#fbb315", crit: "#dc3c3d", info: "#a6adbb"};
  const SVGNS = "http://www.w3.org/2000/svg";

  // ------------------------------------------------------------------ DOM helpers

  function setAttrs(el, attrs) {
    let late = null;
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") el.setAttribute("class", value);
      else if (key === "style") {
        for (const [name, v] of Object.entries(value)) {
          if (v === null || v === undefined) continue;
          if (name.startsWith("--")) el.style.setProperty(name, v); else el.style[name] = v;
        }
      } else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
      else if (key === "value" && (el.tagName === "SELECT" || el.tagName === "INPUT" || el.tagName === "TEXTAREA")) late = value;
      else if (key === "checked") el.checked = true;
      else el.setAttribute(key, value === true ? "" : String(value));
    }
    return late;
  }
  function append(el, kids) {
    for (const kid of kids.flat(Infinity)) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
  }
  function h(tag, attrs, ...kids) {
    const el = document.createElement(tag);
    const late = setAttrs(el, attrs);
    append(el, kids);
    if (late !== null) el.value = String(late);
    return el;
  }
  function s(tag, attrs, ...kids) {
    const el = document.createElementNS(SVGNS, tag);
    setAttrs(el, attrs);
    append(el, kids);
    return el;
  }
  function slot(cls) { return h("div", cls ? {class: cls} : null); }
  function fill(el, ...kids) { el.replaceChildren(); append(el, kids); return el; }
  RB.h = h; RB.s = s; RB.slot = slot; RB.fill = fill;

  // ------------------------------------------------------------------ formatting

  const num = v => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
  RB.num = num;
  RB.fmt = (v, d = 1) => num(v) ? Number(v).toFixed(d) : "-";
  RB.gb = mb => num(mb) ? `${RB.fmt(mb / 1024, 1)} GB` : "not measured";
  // The sign is that of the figure as it is shown: a change that rounds to zero reads "0.0 %", never "+0.0 %" or
  // "-0.0 %" beside each other.
  RB.pct = v => {
    if (!num(v)) return "-";
    const shown = Number(Number(v).toFixed(1));
    return (shown > 0 ? "+" : "") + (shown === 0 ? "0.0" : shown.toFixed(1)) + " %";
  };
  // Every time in the window is this PC's own: "2026-01-31 13:00". rbench keeps times in UTC: 2026-01-31T12:00:00Z,
  // and 20260131T120000Z at the front of a run's id. A text that is no such time (31 February is none) stays as it is.
  const KEPT_TIME = /^(\d{4})-?(\d\d)-?(\d\d)T(\d\d):?(\d\d)(?::?(\d\d)(?:\.\d+)?)?(?:Z|$)/;
  const timeOf = text => {
    const m = KEPT_TIME.exec(String(text || ""));
    if (!m) return null;
    const iso = `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6] || "00"}`, at = new Date(iso + "Z");
    return !Number.isNaN(at.getTime()) && at.toISOString().startsWith(iso) ? at : null;
  };
  RB.stamp = text => {
    const at = timeOf(text), two = n => String(n).padStart(2, "0");
    if (!at) return String(text || "-");
    const day = [at.getFullYear(), two(at.getMonth() + 1), two(at.getDate())].join("-");
    return `${day} ${two(at.getHours())}:${two(at.getMinutes())}`;
  };
  // The same time in UTC, as the folders and ids of runs have it: what a time says when it is pointed at.
  RB.utc = text => {
    const at = timeOf(text);
    return at ? at.toISOString().slice(0, 16).replace("T", " ") + " UTC" : null;
  };
  RB.time = text => h("time", {title: RB.utc(text)}, RB.stamp(text));
  // A sentence of the engine says a time as RB.utc does (events.utc_words). On the page it is a time like any other.
  RB.said = text => typeof text !== "string" ? text : text.split(/\b(\d{4}-\d\d-\d\d \d\d:\d\d) UTC\b/)
    .map((part, i) => i % 2 ? RB.time(part.replace(" ", "T")) : part);
  RB.hm = seconds => {
    if (!num(seconds)) return "-";
    const m = Math.max(0, Math.round(seconds / 60));
    return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
  };
  RB.bytes = n => {
    if (!num(n)) return "-";
    const units = ["bytes", "KB", "MB", "GB", "TB"];
    let v = Number(n), i = 0;
    while (v >= 1000 && i < units.length - 1) { v /= 1000; i += 1; }
    return i === 0 ? `${v} bytes` : `${v.toFixed(1)} ${units[i]}`;
  };
  RB.words = text => String(text || "").replace(/_/g, " ");
  // A count and its noun agree: "1 run", "2 runs", "0 runs".
  RB.plural = (n, noun) => `${n} ${noun}${Number(n) === 1 ? "" : "s"}`;
  // The engine leaves it open ("1 check(s) failed"), also in what is kept with every old run: said here with the count.
  // Where a word after the noun would have to change too ("1 row(s) do not ..."), the sentence stays as it is, and so
  // does a line of the runner's or the hook's log. It stands between two back-ticks (\x60), behind "runner: ", or at
  // the sentence's end ("its log: ...", "the hook's log ends: ...", "Its last lines: ...").
  const COUNTED =
    /\x60[^\x60]*\x60|^runner: .*|\b(?:log(?: ends)?|last lines): .*|\b(\d+)((?: [A-Za-z-]+)+)\(s\)(?! (?:do|hold)\b)/g;
  RB.counted = text => typeof text !== "string" ? text
    : text.replace(COUNTED, (all, n, noun) => (n ? RB.plural(n, noun.trim()) : all));
  RB.zoneText = zones => {
    if (!Array.isArray(zones) || !zones.length) return "-";
    const sorted = zones.slice().sort((a, b) => a - b);
    const run = sorted.every((z, i) => i === 0 || z === sorted[i - 1] + 1);
    return run && sorted.length > 2 ? `${sorted[0]}-${sorted[sorted.length - 1]}` : sorted.join(", ");
  };
  // The weather all runs of a comparison were flown in, when it is not the route's own ("" otherwise).
  RB.weatherOf = data => {
    const route = ((data.key && data.key.blocking && data.key.blocking.same) || []).find(f => f[0] === "route");
    const name = route && /, (\w+) \(fingerprint /.exec(String(route[1]));
    return name ? name[1] : "";
  };
  RB.short = (hex, n = 8) => hex ? String(hex).slice(0, n) : "-";

  // ------------------------------------------------------------------ icons and small parts

  const ICON_OF = {good: "good", ok: "good", pass: "good", done: "good", valid: "good", complete: "good",
                   warn: "warn", warning: "warn", optional: "info", caveat: "warn",
                   crit: "crit", fail: "crit", failed: "crit", bad: "crit", invalid: "crit", blocked: "crit",
                   aborted: "crit", refused: "crit",
                   info: "info", skip: "info", unknown: "info", information: "info",
                   todo: "todo", busy: "busy", running: "busy", stop: "stop"};
  function icon(kind, size = 14) {
    const name = ICON_OF[kind] || "info";
    return s("svg", {class: `ic ic-${name === "stop" ? "crit" : name}`, width: size, height: size, "aria-hidden": "true",
                     focusable: "false"}, s("use", {href: `#i-${name}`}));
  }
  RB.icon = icon;
  RB.badge = (kind, word) => h("span", {class: "badge"}, icon(kind), word);
  // A run's frame rate in a table. That of an invalid run is struck through: it is there to read, not to use.
  RB.fpsOf = (value, verdict) => verdict === "invalid" && RB.num(value) ?
    h("s", {class: "muted", title: "This run does not count: do not use this figure"}, RB.fmt(value, 2))
    : RB.fmt(value, 2);
  // How a run ended that did not get to its end ("failed"), else "". Every page says it in the verdict's place: a run
  // that failed is always invalid too, and one page must not say the one and another page the other.
  RB.endedAs = status => status && status !== "complete" && status !== "running" ? RB.words(status) : "";
  RB.verdictBadge = (verdict, status) => {
    if (RB.endedAs(status)) return RB.badge("crit", RB.endedAs(status));
    const map = {valid: ["good", "valid"], valid_with_warnings: ["warn", "valid with warnings"],
                 invalid: ["crit", "invalid"]};
    const [kind, word] = map[verdict] || ["info", verdict ? RB.words(verdict) : "not checked"];
    return RB.badge(kind, word);
  };
  RB.statusLine = (kind, title, detail, extra) => h("div", {class: "check"}, icon(kind, 16),
    h("div", {class: "t"}, h("div", null, RB.said(RB.counted(title))),
      detail ? h("div", {class: "muted small break"}, RB.said(RB.counted(detail))) : null), extra || null);
  RB.swatch = (color, cls) => h("span", {class: "sw" + (cls ? " " + cls : ""), style: {background: color || RB.NEUTRAL},
                                         "aria-hidden": "true"});
  RB.rn = (runnerId, extra, name) => h("span", {class: "rn"}, RB.swatch(RB.colorOf(runnerId)),
    name || RB.nameOf(runnerId), extra ? h("span", {class: "muted small"}, " " + extra) : null);
  RB.empty = (text, label, action) => h("div", {class: "empty"}, h("div", null, text),
    label ? h("button", {class: "btn primary", onclick: action}, label) : null);
  RB.loading = text => h("p", {class: "loading"}, text || "Loading...");

  // A switch (role=switch): Enter and Space toggle it; onChange gets the new value.
  // A switch says its label as its name itself: left to the browser, a screen reader may be told the tip instead
  // (the title, as "Needs the warm lap" of Screenshots). The tip stays what it is: the switch's description.
  RB.switchEl = (label, checked, onChange, opts = {}) => {
    const el = h("div", {class: "switch", role: "switch", "aria-checked": checked ? "true" : "false",
                         tabindex: opts.disabled ? -1 : 0, "aria-disabled": opts.disabled ? "true" : null,
                         "aria-label": typeof label === "string" && label ? label : null,
                         title: opts.title || null}, h("span", {class: "knob"}), label);
    const toggle = () => {
      if (el.getAttribute("aria-disabled") === "true") return;
      const now = el.getAttribute("aria-checked") !== "true";
      el.setAttribute("aria-checked", now ? "true" : "false");
      if (onChange) onChange(now);
    };
    el.addEventListener("click", toggle);
    el.addEventListener("keydown", ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); toggle(); } });
    el.setDisabled = flag => { el.setAttribute("aria-disabled", flag ? "true" : "false"); el.tabIndex = flag ? -1 : 0; };
    el.setChecked = flag => el.setAttribute("aria-checked", flag ? "true" : "false");
    return el;
  };
  // A segmented choice: options [[value, text]]; onChange(value).
  RB.seg = (label, options, value, onChange) => {
    const el = h("div", {class: "seg", role: "group", "aria-label": label});
    const buttons = options.map(([v, text]) => {
      const button = h("button", {type: "button", "aria-pressed": v === value ? "true" : "false"}, text);
      button.addEventListener("click", () => {
        for (const other of buttons) other.setAttribute("aria-pressed", other === button ? "true" : "false");
        onChange(v);
      });
      return button;
    });
    append(el, buttons);
    return el;
  };
  RB.select = (label, options, value, onChange, attrs) => {
    const el = h("select", Object.assign({"aria-label": label}, attrs || {}),
      options.map(([v, text, title]) => h("option", {value: v, title}, text)));
    el.value = value === null || value === undefined ? "" : String(value);
    if (onChange) el.addEventListener("change", () => onChange(el.value));
    return el;
  };
  RB.kv = (pairs, cls) => h("div", {class: "kv" + (cls ? " " + cls : "")},
    pairs.filter(Boolean).map(([k, v]) => [h("div", null, k), h("div", null, v === null || v === undefined || v === "" ? "-" : v)]));
  RB.button = (label, onclick, cls, attrs) => h("button", Object.assign({type: "button", class: "btn" + (cls ? " " + cls : ""),
    onclick}, attrs || {}), label);

  // A button that runs an async action once at a time: marked busy and unavailable (aria-disabled, not disabled,
  // so a keyboard user keeps the focus on it) while it runs; errors go to a toast. A button that is disabled or
  // aria-disabled="true" does nothing.
  RB.action = (label, fn, cls, attrs) => {
    let running = false;
    const button = RB.button(label, async () => {
      if (running || button.disabled || button.getAttribute("aria-disabled") === "true") return;
      running = true;
      button.setAttribute("aria-disabled", "true");
      button.setAttribute("aria-busy", "true");
      try { await fn(button); } catch (error) { RB.toastError(error); } finally {
        running = false;
        button.removeAttribute("aria-busy");
        if (button.getAttribute("aria-disabled") === "true" && !button.dataset.held) button.removeAttribute("aria-disabled");
      }
    }, cls, attrs);
    return button;
  };
  // Make a button unavailable or available again while it keeps its place and the keyboard focus.
  RB.hold = (button, flag) => {
    if (flag) { button.dataset.held = "1"; button.setAttribute("aria-disabled", "true"); }
    else { delete button.dataset.held; button.removeAttribute("aria-disabled"); }
  };
  // The capture answers as one shape: status (capture.status) has ready and presentmon, the test (capture.check_now)
  // has ok and hello.presentmon. {ok, tested, detail, presentmon, leftover_session}.
  RB.captureResult = data => {
    data = data || {};
    const tested = data.ready === undefined && data.ok !== undefined;
    return {ok: !!(tested ? data.ok : data.ready), tested, detail: data.detail || null,
            presentmon: data.presentmon || (data.hello && data.hello.presentmon) || null,
            leftover_session: data.leftover_session};
  };

  // ------------------------------------------------------------------ the API client (design 7.3.9)

  class ApiError extends Error {
    constructor(status, body, method, path) {
      const error = body && typeof body === "object" && body.error ? body.error : null;
      super(error ? error.message : (typeof body === "string" && body ? body.slice(0, 300) : `request failed (${status})`));
      this.status = status;
      this.code = error ? error.code : (status === 0 ? "offline" : "internal");
      this.body = body;
      this.extra = error || {};
      this.method = method;
      this.path = path;
    }
  }
  RB.ApiError = ApiError;

  const UNREAD = "rbench's engine gave an answer that cannot be read";
  async function call(method, path, body, signal) {
    const init = {method, headers: {}, credentials: "same-origin", cache: "no-store", signal};
    if (method !== "GET") init.headers["X-Rbench"] = "1";
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (error) {
      throw new ApiError(0, {error: {code: "offline", message: "rbench's engine does not answer (" + error.message + ")"}}, method, path.split("?")[0]);
    }
    if (response.ok) reached(response.headers.get("X-Rbench-Start"));
    const type = response.headers.get("Content-Type") || "";
    let unread = false;
    const data = !type.startsWith("application/json") ? await response.text()
      : await response.json().catch(() => { unread = true; return null; });
    if (!response.ok) throw new ApiError(response.status, data, method, path.split("?")[0]);
    // An answer that says it is JSON and cannot be read is an error: taken for "nothing", the part that asked
    // would wait for ever or fail on a null.
    if (unread) {
      throw new ApiError(response.status, {error: {code: "internal", message: UNREAD}}, method, path.split("?")[0]);
    }
    return data;
  }
  // Every call of the page goes through these, with the path written out (tests/test_web_static.py checks each
  // path against api.ROUTES).
  RB.api = {
    // signal: an AbortSignal, for a question whose answer may take long and may no longer be wanted. The browser has
    // only a few connections to rbench, and one that waits for nothing keeps the other parts of the page waiting.
    get: (path, signal) => call("GET", path, undefined, signal),
    text: path => call("GET", path),
    post: (path, body) => call("POST", path, body),
    put: (path, body) => call("PUT", path, body),
    del: path => call("DELETE", path),
    src: path => path,                      // the address of a picture, for an <img>: the page asks for it itself
  };
  const enc = value => encodeURIComponent(String(value));
  RB.enc = enc;

  // ------------------------------------------------------------------ messages: toasts, errors, copy

  RB.toast = (kind, text, ms = 6000) => {
    const box = document.getElementById("toasts");
    const el = h("div", {class: "toast", role: kind === "crit" ? "alert" : "status"}, icon(kind, 16),
      h("div", {class: "t break"}, RB.said(text)));
    box.append(el);
    setTimeout(() => el.remove(), ms);
  };
  RB.toastError = error => RB.toast("crit", errorText(error), 10000);
  function errorText(error) {
    if (!error) return "something failed";
    if (error instanceof ApiError) return error.message;
    return error.message || String(error);
  }
  RB.errorText = errorText;
  function errorDetails(error) {
    if (error instanceof ApiError) {
      return JSON.stringify({request: `${error.method} ${error.path}`, status: error.status, answer: error.body}, null, 1);
    }
    return String(error && error.stack ? error.stack : error);
  }
  // An error where it happened: the plain sentence, and "Copy details" (the request and the answer).
  RB.errorBox = (error, title) => {
    const details = errorDetails(error);
    return h("div", {class: "banner bad", role: "alert"}, icon("crit", 18), h("div", {class: "t"},
      h("div", null, title || "This did not work"),
      h("div", {class: "muted small break"}, RB.said(errorText(error))),
      h("div", {class: "row mt8"}, RB.button("Copy details", () => RB.copy(details, "Details copied"), "small"))));
  };
  RB.copy = async (text, done) => {
    try {
      await navigator.clipboard.writeText(text);
      RB.toast("good", done || "Copied");
    } catch (_error) {
      const area = h("textarea", {readonly: true, "aria-label": "Text to copy"});
      area.value = text;
      RB.modal(h("div", null, h("h1", null, "Copy this text"),
        h("p", {class: "sub"}, "The clipboard could not be reached: select the text and copy it."), area), {narrow: false});
      area.select();
    }
  };

  // ------------------------------------------------------------------ modal dialogs

  // Dialogs stack: a confirmation asked from inside a dialog hides that dialog until it is answered.
  const modals = [];
  // A double click on the button that opens a dialog: its second press comes down on whatever the dialog has there, or
  // beside it, where a click closes it. It was meant for neither: it does nothing, and the keys stay where they are.
  // The same for the dialog that comes back when a question that was asked from it is answered, and for the page when
  // the last dialog closes: a card's button that lay below its Cancel began an update, or started a launcher.
  let unseen = false;                                    // a dialog came or went, and no new press was made since
  for (const type of ["mousedown", "click"]) {
    document.addEventListener(type, ev => {
      if (!(ev.detail > 1)) unseen = false;
      else if (unseen) { ev.preventDefault(); ev.stopPropagation(); }
    }, true);
  }
  // Enter held down on a button presses it again and again: it opened a runner's folder 46 times in two seconds, and
  // started the game from the menu of Play, which has the keys by then. On buttons and links only a new press counts.
  document.addEventListener("keydown", ev => {
    if (ev.repeat && ev.key === "Enter" && ["BUTTON", "A"].includes(ev.target.tagName)) ev.preventDefault();
  });
  RB.modal = (content, opts = {}) => {
    const back = document.getElementById("modalBack");
    const before = document.activeElement;
    const box = h("div", {class: "modal" + (opts.narrow ? " narrow" : "") + (opts.wide ? " wide" : ""), role: "dialog", "aria-modal": "true",
                          "aria-label": opts.label || null}, content);
    for (const entry of modals) entry.box.hidden = true;
    back.append(box);
    back.classList.add("open");
    const entry = {box};
    modals.push(entry);
    unseen = true;
    const close = () => {
      const i = modals.indexOf(entry);
      if (i < 0) return;
      modals.splice(i, 1);
      box.remove();
      unseen = true;
      const top = modals[modals.length - 1];
      if (top) top.box.hidden = false;
      else { back.classList.remove("open"); notify({type: "closed", data: {}}); }
      if (opts.onClose) opts.onClose();
      if (before && before.focus && before.isConnected) before.focus();
      else if (!top) document.getElementById("main").focus({preventScroll: true});      // its button went meanwhile
    };
    entry.close = close;
    const first = box.querySelector("[autofocus], button, input, select, textarea, [tabindex='0']");
    if (first) first.focus();
    return close;
  };
  RB.closeModal = () => { const top = modals[modals.length - 1]; if (top) top.close(); };
  document.addEventListener("keydown", ev => {
    const top = modals[modals.length - 1];
    if (!top) return;
    if (ev.key === "Escape") { ev.preventDefault(); top.close(); return; }
    if (ev.key === "Tab") {                              // keep the focus inside the dialog
      const items = [...top.box.querySelectorAll("button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea, a[href], [tabindex='0']")]
        .filter(el => el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
      else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
      else if (!top.box.contains(document.activeElement)) { ev.preventDefault(); first.focus(); }
    }
  });
  // Ask before something that cannot be undone or that changes the PC; resolves true on OK. opts.act: what OK does.
  // When that is refused, the reason is said and the dialog stays, so that OK can be pressed again later.
  RB.confirm = (title, text, okLabel, opts = {}) => new Promise(resolve => {
    let answered = false;
    const done = value => { if (!answered) { answered = true; resolve(value); } close(); };
    const content = h("div", null, h("h1", null, title), text ? h("p", {class: "sub"}, text) : null,
      opts.extra || null,
      h("div", {class: "row end mt16"}, RB.button("Cancel", () => done(false), "ghost"),
        RB.action(okLabel || "OK", async () => { if (opts.act) await opts.act(); done(true); },
          opts.danger ? "danger" : "primary")));
    const close = RB.modal(content, {narrow: true, label: title, onClose: () => { if (!answered) { answered = true; resolve(false); } }});
  });

  // ------------------------------------------------------------------ tooltip

  const tipEl = () => document.getElementById("tip");
  RB.showTip = (ev, lines) => {
    const tip = tipEl();
    tip.replaceChildren(...lines.filter(line => line !== null && line !== undefined && line !== "")
      .map((line, i) => h("div", {class: i === 0 ? "tip-h" : null}, line)));
    tip.classList.add("on");
    const pad = 14, r = tip.getBoundingClientRect();
    let x, y;
    if (ev && ev.clientX !== undefined && ev.type && ev.type.startsWith("mouse")) { x = ev.clientX + pad; y = ev.clientY + pad; }
    else {
      const box = ev && ev.target && ev.target.getBoundingClientRect ? ev.target.getBoundingClientRect() : {right: 40, top: 40};
      x = box.right + 6; y = box.top;
    }
    if (x + r.width > innerWidth - 8) x = Math.max(8, x - r.width - 2 * pad);
    if (y + r.height > innerHeight - 8) y = Math.max(8, y - r.height - 2 * pad);
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  };
  RB.hideTip = () => tipEl().classList.remove("on");

  // ------------------------------------------------------------------ runners: names and colours

  let listsAsked = 0, listTaken = 0;
  RB.loadRunners = async () => {
    const mine = ++listsAsked, runners = await RB.api.get("/api/runners");
    // Two that are asked for at nearly the same time can be answered the other way round: the older list is dropped.
    if (mine < listTaken) return RB.data.runners;
    listTaken = mine;
    const had = new Set((RB.data.runners || []).map(r => r.color));
    // A runner that is gone has its last name here, until the state of the app says it too (RB.removedName).
    for (const r of RB.data.runners || []) {
      if (!RB.data.app || runners.some(now => now.id === r.id)) continue;
      RB.data.app.removed = Object.assign({[r.id]: r.display_name || r.id}, RB.data.app.removed);
    }
    RB.data.runners = runners;
    // A colour lent to a runner outside the library that the library has now given to one of its own goes back:
    // the borrower is lent another at its next use.
    for (const [id, color] of [...looseColors]) {
      if (!had.has(color) && RB.data.runners.some(r => r.color === color)) looseColors.delete(id);
    }
    notify({type: "runners", data: {}});
    return RB.data.runners;
  };
  RB.runner = id => (RB.data.runners || []).find(r => r.id === id) || null;
  // The name that a runner had when it was removed: its runs and saves are still there. Else null.
  RB.removedName = id => new Map(Object.entries((RB.data.app && RB.data.app.removed) || {})).get(id) || null;
  RB.nameOf = (id, fallback) => {
    const found = RB.runner(id);
    if (found) return found.display_name || found.id;
    return fallback || RB.removedName(id) || String(id || "-");
  };
  // A runner of the library has the colour the library gave it, and keeps it. A runner that has runs but is not
  // in the library (runs kept after it was removed, or copied from another PC) is lent a colour of the same set
  // for as long as the page is open: the first one that no runner has, of the library or not, so that every runner
  // has its own. The rule when there are more runners than colours: it shares the colour that the fewest runners
  // have by then, the earliest of the set among equals. Every part of every tab asks RB.colorOf.
  const LOOSE_PALETTE = ["#338ced", "#e76624", "#00a888", "#c46fd6", "#c9a227", "#e05d8b"];
  const looseColors = new Map();
  function looseColor(id) {
    const key = String(id || "");
    if (!key) return RB.NEUTRAL;
    if (!looseColors.has(key)) {
      const library = RB.data.runners || [];
      // What is taken: the library's colours, and what is lent to runners that are still outside the library.
      const taken = library.map(r => r.color).filter(Boolean).concat(
        [...looseColors].filter(([other]) => !library.some(r => String(r.id) === other)).map(([, color]) => color));
      const users = color => taken.filter(other => other === color).length;
      looseColors.set(key, LOOSE_PALETTE.reduce((best, color) => (users(color) < users(best) ? color : best)));
    }
    return looseColors.get(key);
  }
  RB.colorOf = id => {
    const found = RB.runner(id);
    if (found && found.color) return found.color;
    return looseColor(id);
  };
  // A repository's text says where it is (rbench/github.py): "owner/name" on GitHub, "host/owner/name" on another site.
  RB.hostOf = repo => {
    const parts = String(repo || "").split("/");
    return parts.length === 3 ? parts[0] : null;
  };
  RB.siteOf = repo => RB.hostOf(repo) || "GitHub";
  const SOURCE_WORDS = {source: "built here",
                        picked: "picked program", fake: "fake runner (test mode)", configured: "configured runner",
                        library: "library"};
  // How a runner (or build) came into the library, in words; repo: its repository.
  RB.sourceWords = (kind, repo) => kind === "release" ? `${RB.siteOf(repo)} release`
    : SOURCE_WORDS[kind] || RB.words(kind || "unknown source");
  // The library's names for where a runner comes from, and those its builds have (rbench/library.py, source_build.py).
  const RUNNER_SOURCES = {"github-release": "release", "github-source": "source"};
  RB.runnerSource = runner => {
    const kind = (runner && runner.source && runner.source.kind) || (runner && runner.kind) || null;
    return RUNNER_SOURCES[kind] || kind;
  };
  RB.isLibrary = runner => !!runner && runner.kind === "library";
  RB.buildOf = (runner, key) => ((runner && runner.builds) || []).find(b => b.key === key) || null;
  RB.defaultBuild = runner => RB.buildOf(runner, runner && runner.default_build) || ((runner && runner.builds) || [])[0] || null;
  // A build's label without the runner's name in front (the API's labels often start with it).
  RB.buildText = (runnerId, label) => {
    const name = RB.nameOf(runnerId);
    const text = String(label || "");
    return text.toLowerCase().startsWith(name.toLowerCase() + " ") ? text.slice(name.length + 1) : text;
  };
  RB.benchRunners = () => (RB.data.runners || []).filter(r => (r.builds || []).length);

  // ------------------------------------------------------------------ the event stream (design 7.3.4)

  // live: the job of this app session (rebuilt from the stream), the tasks, the connection.
  const live = RB.live = {job: null, tasks: new Map(), seq: 0, connected: false, everConnected: false};
  const listeners = new Set();
  // fn(batch) gets the engine's events, and four of the page's own: {type: "reconnected"} when the stream is open
  // again after a break, {type: "trouble"} when the page says at its top that rbench is not there or not the same,
  // {type: "closed"} when the last open dialog was closed, and {type: "runners"} when the runners were read anew.
  RB.subscribe = fn => { listeners.add(fn); return () => listeners.delete(fn); };
  let notifyTimer = null;
  const pending = [];
  function notify(ev) {
    pending.push(ev);
    if (notifyTimer) return;
    notifyTimer = setTimeout(() => {
      notifyTimer = null;
      const batch = pending.splice(0);
      for (const fn of [...listeners]) {
        try { fn(batch); } catch (error) { console.error(error); }
      }
    }, 60);
  }

  const MAX_LOG = 400;
  function newRun(ev) {
    return {id: ev.run, t0: ev.t, created: ev.data, index: ev.data.index, of: ev.data.of, runner: ev.data.runner,
            display_name: ev.data.display_name, build: ev.data.build, build_label: ev.data.build_label,
            preset: ev.data.preset, zones: ev.data.zones || [], weather: ev.data.weather || null, warm: ev.data.warm, preflight: null, elevation: null,
            capture: null, started: null, loading: null, world: null, passes: new Map(), stopped: null,
            analysis: {}, finished: null, log: [], errors: [], stop: null};
  }
  function runOf(job, ev) {
    if (!job || !ev.run) return null;
    if (job.current && job.current.id === ev.run) return job.current;
    return job.runs.get(ev.run) || null;
  }
  function pushLog(run, entry) {
    run.log.push(entry);
    if (run.log.length > MAX_LOG) run.log.splice(0, run.log.length - MAX_LOG);
  }
  function reduce(ev) {
    live.seq = Math.max(live.seq, ev.seq || 0);
    const d = ev.data || {};
    const job = live.job;
    switch (ev.type) {
      case "job_started":
        live.job = {id: ev.job, seq: ev.seq, t0: ev.t, utc: ev.utc, planned: d.runs || [], estimate_s: d.estimate_s,
                    status: "running", current: null, runs: new Map(), done: [], stop: null,
                    result: null, errors: [], label: null};
        try { sessionStorage.setItem("rb.job", JSON.stringify({id: ev.job, seq: ev.seq})); } catch (_e) { /* private */ }
        return;
      case "task_started": {
        // A page that is loaded again hears of every task once more: one that it knows has ended does not run again.
        const known = live.tasks.get(d.task);
        live.tasks.set(d.task, {id: d.task, kind: d.kind, runner: d.runner, status: known ? known.status : "running",
                                progress: {}, lines: [], message: null, started: ev.utc});
        return;
      }
      case "task_progress": {
        const task = live.tasks.get(d.task);
        if (!task) return;
        for (const key of ["bytes", "total", "compiled"]) if (d[key] !== undefined) task.progress[key] = d[key];
        if (d.line) { task.lines.push(d.line); if (task.lines.length > 200) task.lines.splice(0, task.lines.length - 200); }
        return;
      }
      case "task_finished": {
        const task = live.tasks.get(d.task) || {id: d.task, progress: {}, lines: []};
        Object.assign(task, {status: d.status, message: d.message, build: d.build, ended: Date.parse(ev.utc) || Date.now()});
        live.tasks.set(d.task, task);
        return;
      }
      default:
        break;
    }
    if (!job || ev.job !== job.id) return;          // events of a Play once or of an older job
    if (ev.type === "run_created") {
      const run = newRun(ev);
      job.current = run;
      job.runs.set(run.id, run);
      return;
    }
    if (ev.type === "job_finished") {
      job.status = d.status || "complete";
      job.result = d;
      return;
    }
    if (ev.type === "stop_requested") {
      job.stop = Object.assign({}, d, {at: Date.now()});
    }
    if (ev.type === "error") job.errors.push(d);
    const run = runOf(job, ev);
    if (!run) return;
    const t = ev.t - run.t0;
    switch (ev.type) {
      case "preflight": run.preflight = d.checks || []; break;
      case "elevation": run.elevation = Object.assign({t}, d); break;
      case "capture_ready": run.capture = Object.assign({t}, d); break;
      case "runner_started": run.started = Object.assign({t}, d); break;
      case "runner_log": pushLog(run, {t, text: d.text, level: d.level, line: d.line}); break;
      case "loading": run.loading = Object.assign({t}, d); break;
      case "world_reached": run.world = Object.assign({t}, d); break;
      case "pass": {
        const was = run.passes.get(d.pass) || {t_started: t};
        run.passes.set(d.pass, Object.assign(was, d, {t}));
        if (d.phase === "flight") was.t_flight = t;
        break;
      }
      case "stop_requested": run.stop = Object.assign({t}, d); break;
      case "runner_stopped": run.stopped = Object.assign({t}, d); break;
      case "analysis": run.analysis[d.step] = d.done ? "done" : "running"; run.analysis_t = t; break;
      case "run_finished":
        run.finished = Object.assign({t}, d);
        job.done.push({id: run.id, runner: run.runner, display_name: run.display_name, build_label: run.build_label,
                       preset: run.preset, status: d.status, verdict: d.verdict, counts: d.counts,
                       fps: d.fps_mean_of_zones});
        break;
      case "stage":
        // supervise.log writes each runner line as a stage "runner: <text>" too; runner_log already has it.
        if (typeof d.text === "string" && d.text.startsWith("runner: ")) break;
        pushLog(run, {t, text: RB.counted(d.text), stage: true});     // rbench's own line
        break;
      case "error":
        run.errors.push(d);
        pushLog(run, {t, text: RB.counted(`error ${d.code || ""}: ${d.message || ""}`), level: "warning"});
        break;
      default: break;
    }
  }
  RB.jobRunning = () => !!(live.job && live.job.status === "running");
  RB.tasksRunning = () => [...live.tasks.values()].filter(task => task.status === "running");

  // ---- the event stream breaks when rbench ends (a page left open in a browser) or the PC sleeps. Left to
  // itself the browser asks for it again every two seconds for ever, so the page does the asking: quickly at first,
  // so that a short break heals within a second or two, then less and less often, up to once in 30 seconds. For
  // that long nothing else of the page asks on its own (RB.reconnecting). The first good answer, the stream's or
  // that of any other request, puts everything back: the stream is asked for at once, and every part that listens
  // (RB.subscribe) hears the page's own event "reconnected".
  // A stream can also open and break at once, time after time (an error in it, a program that cuts long answers).
  // Only one that has held for STEADY_MS starts the count of tries again, and after one that has not, a good answer
  // of another request brings no try forward: the page's own questions at each return would make it ask on and on.
  RB.RETRY_MS = [1000, 2000, 4000, 8000, 16000, 30000];
  const STEADY_MS = 5000;
  let source = null, streamFrom = 0, away = false, tries = 0, retryTimer = null, steadyTimer = null, brief = false;
  // What the page then says at its top (drawBanner). "silent": nobody has answered for longer than SILENT_MS, said
  // at a try that fails, so that a PC that slept for hours hears nothing of it when the first try is answered.
  // "refused": rbench answers and does not know this page: it was started again, or another rbench was opened in this
  // browser and its cookie took the place of this page's. No asking helps then, so the page stops.
  // "old": the page's cookie is good again (rbench was opened anew in this browser), but what it holds is of the
  // start before, and it would hear no event: its event numbers are higher than those of the new engine.
  const SILENT_MS = 60000, ANEW_MS = 60000;
  let trouble = null, quietSince = null, there = null, startSeen = null, leaving = false;
  function say(what) {
    if (trouble === what) return;
    trouble = what;
    updateChrome();
    notify({type: "trouble", data: {}});
  }
  /** True while the page says so at its top: nothing on it may then speak of a run that flies now. */
  RB.outOfTouch = () => trouble !== null;
  /** True from the stream's break until it is open again: the page cannot reach rbench. */
  RB.reconnecting = () => away;
  function connect(after) {
    if (source) source.close();
    source = new EventSource(after > 0 ? `/api/events?last=${after}` : "/api/events");
    const handle = message => {
      let ev;
      try { ev = JSON.parse(message.data); } catch (_e) { return; }
      if (!ev || ev.seq <= live.seq) return;          // a replayed event this page already has
      reduce(ev);
      notify(ev);
    };
    for (const type of RB.EVENT_TYPES) source.addEventListener(type, handle);
    source.onopen = () => {
      const back = away;
      away = false;
      quietSince = there = null;
      if (trouble !== "old") trouble = null;
      steadyTimer = setTimeout(() => { steadyTimer = null; tries = 0; }, STEADY_MS);
      live.connected = true;
      live.everConnected = true;
      updateChrome();
      if (back) notify({type: "reconnected", data: {}});
    };
    source.onerror = () => {
      const refused = source.readyState === 2;        // somebody answered and said no (0: nobody answered)
      source.close();                                 // the browser's own asking again ends here
      source = null;
      // "Reconnecting" is said when the break has lasted three seconds: once, not after every try.
      if (live.connected) setTimeout(updateChrome, 3000);
      live.connected = false;
      away = true;
      brief = steadyTimer !== null;                   // it was open, and not for long
      clearTimeout(steadyTimer);
      steadyTimer = null;
      retryTimer = setTimeout(retry, RB.RETRY_MS[Math.min(tries, RB.RETRY_MS.length - 1)]);
      tries += 1;
      if (quietSince === null) quietSince = Date.now();
      if (!refused) there = null;
      if (refused && there === null) whyRefused();
      else if (!there && Date.now() - quietSince >= SILENT_MS) say("silent");
    };
  }
  /** The stream does not tell why it was refused, so the state is asked for, once in a break. there: rbench is, and
      only its stream is not. */
  async function whyRefused() {
    there = false;
    try {
      await RB.api.get("/api/state");
      there = true;
    } catch (error) {
      if (error.status !== 403 || !away) return;
      if (source) source.close();
      source = null;
      clearTimeout(retryTimer);
      retryTimer = there = null;
      say("refused");
    }
  }
  /** Ask for the stream again, from the newest event this page has. */
  function retry() {
    clearTimeout(retryTimer);
    retryTimer = null;
    connect(Math.max(streamFrom, live.seq));
  }
  /** rbench answered a request while the stream waits for its next try: that try is made now, unless the stream was
      open a moment ago and broke again: then it is not rbench that was missing. start: which start of rbench it was
      (server.py, START_HEADER). */
  function reached(start) {
    quietSince = null;
    if (startSeen === null) startSeen = start || null;
    else if (start && start !== startSeen) otherStart();
    if (leaving) return;
    if ((retryTimer !== null && !brief) || (trouble === "refused" && !source)) retry();
  }
  // What was filled in or chosen on a screen is lost when the page is loaded, also when the user has left the field or
  // the screen since (the Run tab keeps its form while other tabs are looked at).
  const FORM = "#main :is(input, select, textarea, .field, .switch, [aria-pressed])";
  let filledIn = false;
  for (const type of ["input", "click", "keydown"]) {
    document.addEventListener(type, ev => {
      if (ev.target && ev.target.closest && ev.target.closest(FORM)) filledIn = true;
    }, true);
  }
  /** Another start of rbench answers than the one this page was loaded from: the page loads itself anew. Not under
      the user's hands (something filled in, an open dialog, a field that has the keys), and not twice within a minute,
      whatever comes: then it says so and leaves it to the user. */
  function otherStart() {
    if (leaving || trouble === "old") return;
    const at = document.activeElement;
    const busy = filledIn || modals.length > 0 || !!(at && at.matches && at.matches("input, select, textarea"));
    try {
      if (!busy && Date.now() - Number(sessionStorage.getItem("rb.anew")) >= ANEW_MS) {
        sessionStorage.setItem("rb.anew", String(Date.now()));
        leaving = true;
      }
    } catch (_e) { /* private: nothing would stop a second time */ }
    if (leaving) location.reload(); else say("old");
  }
  // A page that is left (another address, "back") may be kept by the browser as it stands, to be shown again at once.
  // Its stream stayed open for as long, and a browser opens only six connections to one server: after six such pages
  // the next one got no answer. So the stream ends with the page, and is asked for when the kept page is shown again.
  window.addEventListener("pagehide", () => {
    if (!source && retryTimer === null) return;       // none was asked for yet: startEvents goes on by itself
    if (source) source.close();
    source = null;
    clearTimeout(retryTimer);
    clearTimeout(steadyTimer);
    retryTimer = steadyTimer = null;
    away = true;
  });
  window.addEventListener("pageshow", () => {
    if (!away || source || retryTimer !== null) return;
    there = null;
    retry();
  });
  async function startEvents() {
    // After a full reload, replay from the start of the job this tab followed (?last=<seq>) when that job is
    // still the engine's current one; otherwise from the start of what the engine keeps.
    let after = 0;
    try {
      const stored = JSON.parse(sessionStorage.getItem("rb.job") || "null");
      if (stored && stored.id && stored.seq) {
        const current = await RB.api.get("/api/jobs/current");
        if (current && current.job === stored.id) after = Math.max(0, stored.seq - 1);
      }
    } catch (_e) { after = 0; }
    streamFrom = after;
    connect(after);
  }
  // What the engine has done already, before the first screen is drawn: it then shows what the page before it showed.
  async function loadTasks() {
    try {
      for (const task of await RB.api.get("/api/tasks")) {
        live.tasks.set(task.id, {id: task.id, kind: task.kind, runner: task.runner, status: task.status,
                                 progress: task.progress || {}, lines: task.progress && task.progress.line ? [task.progress.line] : [],
                                 message: task.message, build: task.result && task.result.build, result: task.result,
                                 ended: Date.parse(task.finished_utc) || undefined});
      }
    } catch (_e) { /* the stream brings them */ }
  }

  // A task's own record with its result (GET /api/tasks), once it has ended.
  RB.taskRecord = async id => {
    const all = await RB.api.get("/api/tasks");
    return all.find(task => task.id === id) || null;
  };

  // ------------------------------------------------------------------ app state, status pill, banner

  RB.refreshState = async () => {
    try {
      RB.data.app = await RB.api.get("/api/state");
    } catch (error) {
      RB.data.appError = error;
    }
    updateChrome();
    return RB.data.app;
  };
  // ---- the tab row. Ten tabs do not fit a narrow window: the row then moves sideways under the pointer's wheel,
  // fades out at an edge that cuts tabs off (app.css, .tabs.cut-left and .cut-right) and keeps the open tab in
  // sight. Where every tab fits, nothing of this shows.
  const TAB_PEEK = 28;                  // px of the next tab that stay in sight beside it: the fade lies on them
  const WHEEL_LINE_PX = 40;             // one notch of a wheel that counts in lines
  /** Which edges of the row cut tabs off: [left, right]. The browser rounds each of the three figures by itself, so
      a row at its very end can seem to lack almost two pixels (Windows at 125 %); no tab is as narrow as that. */
  RB.tabCuts = (scrollLeft, clientWidth, scrollWidth) =>
    [scrollLeft > 1, scrollLeft + clientWidth < scrollWidth - 2];
  /** How far the row must move so that a tab is in sight whole, clear of the fade (0: it is). row and tab:
      {left, right} on the screen; before, after: the tab has a neighbour on that side. */
  RB.tabShift = (row, tab, before, after) => {
    const left = tab.left - (before ? TAB_PEEK : 0), right = tab.right + (after ? TAB_PEEK : 0);
    return left < row.left ? left - row.left : right > row.right ? right - row.right : 0;
  };
  /** How far a turn of the wheel moves the row sideways; 0 when the page should move as ever: every tab fits, the
      user zooms (Ctrl), or the turn is sideways already, which the row follows by itself. */
  RB.tabWheel = (ev, clientWidth, scrollWidth) => {
    if (scrollWidth <= clientWidth || ev.ctrlKey || Math.abs(ev.deltaY) <= Math.abs(ev.deltaX)) return 0;
    return ev.deltaY * (ev.deltaMode === 1 ? WHEEL_LINE_PX : ev.deltaMode === 2 ? clientWidth : 1);
  };
  function tabEdges() {
    const row = document.getElementById("tabs");
    const [left, right] = RB.tabCuts(row.scrollLeft, row.clientWidth, row.scrollWidth);
    row.classList.toggle("cut-left", left);
    row.classList.toggle("cut-right", right);
  }
  /** Bring a tab of the row into sight (the open one without an argument). Only the row moves, never the page. */
  function showTab(tab) {
    const row = document.getElementById("tabs");
    tab = tab || row.querySelector('[aria-selected="true"]');
    if (tab && tab.parentNode === row) {
      row.scrollLeft += RB.tabShift(row.getBoundingClientRect(), tab.getBoundingClientRect(),
                                    !!tab.previousElementSibling, !!tab.nextElementSibling);
    }
    tabEdges();
  }
  // The row's own width changes without the window's: the page's scroll bar comes and goes with what a tab shows
  // and takes its 15 or 17 px from the row, and the words beside the row change. So does the width of what is in
  // it (a tab's own). Either way the open tab is brought into sight and the cut edges are worked out again.
  let tabSizes = null;                  // made once (watchTabs), told of the row and its tabs by every renderTabs
  function watchTabs() {
    const row = document.getElementById("tabs");
    window.addEventListener("resize", () => showTab());             // another width: the open tab stays in sight
    tabSizes = new ResizeObserver(() => showTab());
    row.addEventListener("scroll", tabEdges, {passive: true});
    row.addEventListener("wheel", ev => {
      const by = RB.tabWheel(ev, row.clientWidth, row.scrollWidth);
      if (!by) return;
      ev.preventDefault();                                           // the row moves in the page's place
      row.scrollLeft += by;
    }, {passive: false});
    // A tab the keyboard reaches is brought into sight. Not after a click: the row would move under the pointer.
    row.addEventListener("focusin", ev => { if (ev.target.matches(":focus-visible")) showTab(ev.target); });
  }
  const TROUBLE = {
    silent: ["rbench does not answer.", "What you see here is from before. If you closed rbench, open it again: it "
      + "comes up in a new page, and you can close this one. If it is still open, this page goes on by itself."],
    refused: ["rbench does not know this page any more.", "Most likely rbench was started again. Open rbench again: "
      + "choose \u201cOpen in browser again\u201d in its small window. Then close this page."],
    old: ["rbench was started again. This page is from before that.", "Load it again to see what is there now."],
  };
  let bannerIs = "";
  /** The place at the top of the page: what stands between the page and rbench, else the notice of an update. Drawn
      only when it changes: a button in it keeps the keys, and a screen reader says it once. */
  function drawBanner() {
    const banner = document.getElementById("topBanner");
    const update = RB.data.app && RB.data.app.update, words = TROUBLE[trouble];
    const now = words ? trouble : update && update.available ? JSON.stringify(update) : "";
    if (now === bannerIs) return;
    bannerIs = now;
    banner.hidden = !now;
    // Where the page was scrolled down the sentence is out of sight and the pill is not: pointed at, it says it.
    document.getElementById("statusPill").title = words ? words.join(" ") : "";
    fill(banner, words ? h("div", {class: "banner warn", role: "alert"}, icon("warn", 18), h("div", {class: "t"},
      h("div", null, words[0]), h("div", {class: "muted small"}, words[1])),
      trouble === "old" ? RB.button("Load this page again", () => location.reload()) : null)
      : now ? h("div", {class: "banner ok"}, icon("info", 18), h("div", {class: "t"},
        h("div", null, `rbench ${update.version} is available.`),
        h("div", {class: "muted small"}, update.in_app ? "It can be installed from Settings."
          : "Download the new setup program from the release page and run it. Your runs, runners and settings are "
            + "kept.")),
        // Without an in-app install the notice leads straight to the download: the release page, in the browser.
        !update.in_app && update.notes_url ? RB.githubLink(update.notes_url, "Open the release page") : null,
        RB.button(update.in_app ? "Show" : "Details", () => RB.go("settings"), "ghost")) : null);
  }
  let besideTabs = "", pillIs = "";
  function updateChrome() {
    const app = RB.data.app;
    const pill = document.getElementById("statusPill");
    const job = live.job;
    const busyTasks = RB.tasksRunning();
    let kind = "good", text = "Ready";
    if (RB.data.appError && !app) { kind = "crit"; text = "Engine not reachable"; }
    else if (job && job.status === "running") {
      kind = "busy";
      const index = job.current ? job.current.index : 0;
      text = job.stop ? "Stopping" : `Running ${index || 1} of ${job.planned.length || (job.current && job.current.of) || "?"}`;
    } else if (app && app.busy) { kind = "busy"; text = app.busy.play ? "Play running" : "Busy"; }
    else if (busyTasks.length) {
      // Reading frames and looking for updates say what they do; every other task keeps "Working: <its kind>".
      const task = busyTasks[0].kind;
      kind = "busy"; text = ["frames", "updates"].includes(task) ? RB.taskWords(task) : `Working: ${RB.words(task)}`;
    }
    else if (app && !app.setup_done) { kind = "warn"; text = "Setup incomplete"; }
    if (live.everConnected && !live.connected) { kind = "warn"; text = "Reconnecting"; }
    if (trouble === "refused" || trouble === "old") { kind = "warn"; text = "Out of date"; }
    if (pillIs !== kind + text) {
      pillIs = kind + text;
      pill.replaceChildren(kind === "busy" ? h("span", {class: "dot busy", "aria-hidden": "true"}) : icon(kind, 12),
        text);
    }
    document.getElementById("modeTag").hidden = !(app && app.fake);
    // Other words in the pill change its width and so the room of the tab row: the chosen tab stays in sight.
    const beside = `${text}|${!!(app && app.fake)}`;
    if (beside !== besideTabs) {
      besideTabs = beside;
      showTab();
    }
    drawBanner();
  }
  RB.updateChrome = updateChrome;

  // ------------------------------------------------------------------ router and screens

  const TAB_IDS = RB.TABS.map(t => t[0]);
  function parseHash() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, query] = raw.split("?");
    const parts = path.split("/").filter(Boolean).map(part => { try { return decodeURIComponent(part); } catch (_e) { return part; } });
    const tab = TAB_IDS.includes(parts[0]) ? parts[0] : null;
    return {tab, parts: parts.slice(1), query: new URLSearchParams(query || "")};
  }
  RB.route = parseHash;
  RB.go = (tab, ...parts) => {
    const hash = "#/" + [tab].concat(parts.filter(p => p !== null && p !== undefined && p !== "").map(enc)).join("/");
    if (location.hash === hash) render(); else location.hash = hash;
  };
  // Change the address without drawing the screen again (a screen that keeps its own state, e.g. the chosen run).
  RB.setHash = (tab, ...parts) => {
    const hash = "#/" + [tab].concat(parts.filter(p => p !== null && p !== undefined && p !== "").map(enc)).join("/");
    if (location.hash !== hash) history.replaceState(null, "", hash);
  };

  // A mounted screen's context: its listeners and timers end when another screen is shown.
  class Ctx {
    constructor(route, main) {
      this.route = route;
      this.main = main;
      this.alive = true;
      this.offs = [];
    }
    on(fn) { const off = RB.subscribe(batch => { if (this.alive) fn(batch); }); this.offs.push(off); return off; }
    every(ms, fn) { const id = setInterval(() => { if (this.alive) fn(); }, ms); this.offs.push(() => clearInterval(id)); }
    later(ms, fn) { const id = setTimeout(() => { if (this.alive) fn(); }, ms); this.offs.push(() => clearTimeout(id)); }
    set(...kids) { if (this.alive) fill(this.main, kids); }
    close() { this.alive = false; for (const off of this.offs.splice(0)) off(); }
  }
  let mounted = null;
  function renderTabs(active) {
    const tabs = document.getElementById("tabs");
    tabs.replaceChildren(...RB.TABS.map(([id, title]) => h("button", {class: "tab", role: "tab", id: "tab-" + id,
      "aria-selected": id === active ? "true" : "false", "aria-controls": "main", tabindex: id === active ? 0 : -1,
      onclick: () => RB.go(id)}, title)));
    tabSizes.disconnect();                                           // the tabs of the screen before are gone
    for (const el of [tabs, ...tabs.children]) tabSizes.observe(el);
    // Ten tabs do not fit a narrow window: the row moves so that the chosen tab is in sight.
    showTab(document.getElementById("tab-" + active));
  }
  function render() {
    const route = parseHash();
    if (!route.tab) {
      const app = RB.data.app;
      location.replace("#/" + (app && !app.setup_done ? "setup" : "home"));
      return;
    }
    RB.hideTip();
    if (mounted) mounted.close();
    const tabFocused = !!(document.activeElement && document.activeElement.closest && document.activeElement.closest("#tabs"));
    renderTabs(route.tab);
    if (tabFocused) document.getElementById("tab-" + route.tab).focus();
    const main = document.getElementById("main");
    main.setAttribute("role", "tabpanel");
    main.setAttribute("aria-labelledby", "tab-" + route.tab);
    const ctx = mounted = new Ctx(route, main);
    fill(main, RB.loading());
    const view = RB.views[route.tab];
    if (!view) { ctx.set(RB.errorBox(new Error("this screen is missing"), "Screen not found")); return; }
    Promise.resolve().then(() => view(ctx)).catch(error => {
      console.error(error);
      ctx.set(RB.errorBox(error, "This screen could not be shown"));
    }).then(() => {
      // The page that was drawn may have brought the window's scroll bar, or taken it away.
      if (mounted === ctx) showTab();
    });
  }
  RB.render = render;
  RB.rerender = () => render();

  document.addEventListener("keydown", ev => {
    const target = ev.target;
    if (!target || target.getAttribute("role") !== "tab" || !target.closest("#tabs")) return;
    if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(ev.key)) return;
    ev.preventDefault();
    const i = TAB_IDS.indexOf(parseHash().tab);
    let j = ev.key === "Home" ? 0 : ev.key === "End" ? TAB_IDS.length - 1 :
      (i + (ev.key === "ArrowRight" ? 1 : TAB_IDS.length - 1)) % TAB_IDS.length;
    RB.go(TAB_IDS[j]);
  });
  document.addEventListener("click", ev => {
    if (ev.target && ev.target.id === "modalBack") RB.closeModal();
  });
  window.addEventListener("error", ev => {
    RB.toast("crit", "The page hit an error: " + (ev.message || "unknown") + ". Copy details from Settings > Diagnostics.", 12000);
  });
  window.addEventListener("unhandledrejection", ev => {
    console.error(ev.reason);
  });

  // ------------------------------------------------------------------ tasks shown where they were started

  const TASK_WORDS = {download: "Download", unpack: "Adding", build: "Source build", runtimes: "Runtime download",
                      snapshot: "Snapshot", play: "Play", move: "Data move", nvprofile: "NVIDIA profile",
                      vise: "VISE download", cleanup: "Clean-up", timed: "Timed run", frames: "Reading frames",
                      updates: "Looking for updates", launcher: "Launcher"};
  // The tasks whose box the user dismissed: it stays away also after the page was loaded again.
  const dismissed = () => {
    try { return JSON.parse(sessionStorage.getItem("rb.dismissed")) || []; } catch (_e) { return []; }
  };
  // A task whose outcome was dealt with where it was started: no other screen shows its box any more.
  RB.dismissTask = id => {
    const task = live.tasks.get(id);
    if (task) task.dismissed = true;
  };
  RB.taskWords = kind => TASK_WORDS[kind] || RB.words(kind || "task");
  // A task's progress with Cancel (POST /api/tasks/<id>/cancel); onDone(record, box) once it has ended. The panel is
  // built once: a progress event changes its text, bar and log in place, so Cancel keeps the keyboard focus and a
  // screen reader hears only the short status line (aria-live), not the whole panel again. Cancel becomes Dismiss
  // when the task ends (the focus moves along when Cancel had it). opts.answer: the user waits for the sentence at
  // the end, so the log goes when it is there. opts.title: a text, or a function that gives it: it is asked again when
  // the runners were read anew, because one of them may have another name.
  RB.taskPanel = (ctx, taskId, opts = {}) => {
    const titleOf = kind => (typeof opts.title === "function" ? opts.title() : opts.title) || RB.taskWords(kind);
    const statusIcon = h("span", {class: "row"});
    const what = h("b");
    const counts = h("span", {class: "sub small"});
    const status = h("span", {class: "row", role: "status", "aria-live": "polite"}, statusIcon, what, counts);
    const fillBar = h("div");
    const bar = h("div", {class: "prog mt8", role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100,
                          "aria-label": titleOf(opts.kind)}, fillBar);
    const log = h("div", {class: "log short mt8", hidden: true});
    const message = h("p", {class: "small mt8", hidden: true});
    const cancel = RB.action("Cancel", async () => {
      await RB.api.post(`/api/tasks/${enc(taskId)}/cancel`);
      RB.hold(cancel, true);
      RB.toast("info", "Cancel requested");
    }, "ghost small");
    const dismiss = RB.button("Dismiss", () => {
      RB.dismissTask(taskId);
      try {
        sessionStorage.setItem("rb.dismissed", JSON.stringify([...dismissed(), taskId].slice(-50)));
      } catch (_e) { /* private: until the page is loaded again */ }
      box.remove();
    }, "ghost small");
    const buttonSlot = h("div", {class: "row"}, cancel);
    const box = h("div", {class: "task", "data-task": taskId}, h("div", {class: "row between"}, status, buttonSlot), bar, log, message);
    let finished = false, shownKind = null, shownLines = 0, shownMessage = null;
    const draw = () => {
      const task = live.tasks.get(taskId) || {id: taskId, kind: opts.kind, status: "running", progress: {}, lines: []};
      const p = task.progress || {};
      const share = num(p.bytes) && num(p.total) && p.total > 0 ? Math.min(1, p.bytes / p.total) : null;
      const running = task.status === "running";
      const kind = running ? "busy" : task.status === "ok" ? "good" : task.status === "cancelled" ? "info" : "crit";
      if (kind !== shownKind) { statusIcon.replaceChildren(icon(kind, 16)); shownKind = kind; }
      const title = titleOf(task.kind), words = [title, running ? "running" : RB.words(task.status)].join(": ");
      if (what.textContent !== words) { what.textContent = words; bar.setAttribute("aria-label", title); }
      // A finished task says what it fetched, not a part of a total that was only an estimate.
      const amount = [share !== null ? (!running && task.status === "ok" ? RB.bytes(p.bytes) : `${RB.bytes(p.bytes)} of ${RB.bytes(p.total)}`) : null,
                      num(p.compiled) ? `${p.compiled} compiled` : null].filter(Boolean).join(", ");
      if (counts.textContent !== amount) counts.textContent = amount;
      fillBar.style.width = !running && task.status === "ok" ? "100%"      // done is a full bar, whatever was counted
        : share === null ? (running ? "8%" : "100%") : `${Math.round(share * 100)}%`;
      if (share === null) bar.removeAttribute("aria-valuenow");
      else bar.setAttribute("aria-valuenow", String(Math.round(share * 100)));
      const lines = task.lines || [];
      if (lines.length !== shownLines) {
        // The lines of a source build are those of its tools, word by word; every other task's are rbench's own.
        const own = task.kind === "build" ? line => line : line => RB.said(RB.counted(line));
        log.replaceChildren(...lines.slice(-8).map(line => h("div", null, own(line))));
        log.hidden = !lines.length;
        shownLines = lines.length;
      }
      if (!running) {
        bar.hidden = task.status !== "ok";       // a bar that stands still partway says nothing: the words do
        if (opts.answer) log.hidden = true;
        message.hidden = !task.message;
        message.className = "small mt8" + (task.status === "ok" ? " sub" : "");
        if (task.message && shownMessage !== task.message) fill(message, RB.said(RB.counted(task.message)));
        shownMessage = task.message;
        if (buttonSlot.contains(cancel)) {       // also for a box drawn after its task ended (not yet on the page)
          const hadFocus = document.activeElement === cancel;
          buttonSlot.replaceChildren(dismiss);
          if (hadFocus) dismiss.focus({preventScroll: true});      // the task ended by itself: the page stays
        }
      }
      if (!running && !finished) {
        finished = true;
        const done = record => opts.onDone(record || task, box);
        if (opts.onDone) RB.taskRecord(taskId).then(done, () => done(null));
      }
    };
    draw();
    ctx.on(batch => { if (batch.some(ev => ev.type === "runners" || ev.data && ev.data.task === taskId)) draw(); });
    return box;
  };
  // The running tasks of these kinds; with recentMs also those that ended that recently, so a screen drawn again after
  // a task keeps its outcome on show (opts.recentOf(task): only these of them). opts.title may be a function of the
  // task.
  RB.runningTaskPanels = (ctx, kinds, opts = {}) => {
    const now = Date.now(), gone = dismissed();
    const recent = opts.recentMs ? [...live.tasks.values()]
      .filter(task => task.status !== "running" && !task.dismissed && !gone.includes(task.id)
        && task.ended && now - task.ended < opts.recentMs && (!opts.recentOf || opts.recentOf(task)))
      .sort((a, b) => b.ended - a.ended) : [];
    const panelOpts = Object.assign({}, opts);
    delete panelOpts.recentMs;
    delete panelOpts.recentOf;
    return RB.tasksRunning().concat(recent)
      .filter(task => !kinds || kinds.includes(task.kind))
      .map(task => RB.taskPanel(ctx, task.id, Object.assign({kind: task.kind}, panelOpts,
        typeof opts.title === "function" ? {title: () => opts.title(task)} : null)));
  };

  // ------------------------------------------------------------------ host dialogs (design 7.3.10)

  RB.pickFile = async purpose => (await RB.api.post("/api/dialog/file", {purpose})).path;
  RB.pickFolder = async purpose => (await RB.api.post("/api/dialog/folder", {purpose})).path;
  // An address that rbench does not open: text to copy. shown: a shorter way to write it.
  RB.addressText = (address, of, shown) => h("span", {class: "row nowrap top"},
    h("code", {class: "mono copyable break"}, shown || address),
    RB.button("Copy", () => RB.copy(address, "Address copied"), "ghost small",
      {"aria-label": `Copy the address of ${of}`}));
  // An address on GitHub, opened by the window in the default browser (the window confirms first).
  RB.githubLink = (url, text) => {
    if (typeof url !== "string" || !url.startsWith("https://github.com/")) return h("span", null, text || "");
    return h("a", {href: url, target: "_blank", rel: "noopener noreferrer"}, text || url);
  };

  // A page of the PortWatch Lab (its list, its report form), opened the same way.
  RB.labLink = (url, text, cls) => {
    if (typeof url !== "string" || !url.startsWith("https://portwatch-vi.xyz/lab/")) return h("span", null, text || "");
    return h("a", {href: url, target: "_blank", rel: "noopener noreferrer", class: cls || null}, text || url);
  };

  // ------------------------------------------------------------------ start

  async function boot() {
    watchTabs();
    renderTabs(parseHash().tab || "home");
    await RB.refreshState();
    try { await RB.loadRunners(); } catch (_e) { RB.data.runners = []; }
    await loadTasks();
    window.addEventListener("hashchange", render);
    render();
    startEvents();
    RB.subscribe(batch => {
      if (batch.some(ev => ["job_started", "job_finished", "task_started", "task_finished", "run_created",
                            "runners_changed", "reconnected"].includes(ev.type))) {
        RB.refreshState();
      } else {
        updateChrome();
      }
      // A benchmark too: each run asks its runner about the NVIDIA profile, and the card says what it answered.
      if (batch.some(ev => ["task_finished", "runners_changed", "job_finished"].includes(ev.type))) {
        RB.loadRunners().catch(() => {});
      }
    });
    setInterval(() => { if (!RB.reconnecting()) RB.refreshState(); }, 30000);
  }
  document.addEventListener("DOMContentLoaded", () => { boot().catch(error => {
    fill(document.getElementById("main"), RB.errorBox(error, "rbench could not start its window"));
  }); });
})();
