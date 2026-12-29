// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The table "All runs and zones" of the Advanced screen: one row per run or per zone, with the columns, the
// sorting, the filters and the filter sets the user chose, and each row's change against the base. rbench's engine
// filters, sorts and works out every figure (RB.adv.data.table); this file builds the question from the table's
// state and draws the answer. RB.adv.table holds its pure functions (tested with Node), RB.adv.panes.table is
// the card with its filter editor and its two dialogs, "Columns" and "Save filter set".
"use strict";
(function () {
  const RB = window.RB;
  const {h} = RB;
  const A = RB.adv, data = A.data, D = A.draw;
  const own = A.table = {};

  // The engine's limits, for a columns answer that names none.
  const STEP = 200, MOST = 1000, MOST_FILTERS = 30, MOST_SORT = 3;
  // What the settings' file takes: columns, filter sets, watched runs, the length of a name and of a value.
  const MOST_COLUMNS = 100, MOST_SETS = 30, MOST_WATCH = 50, NAME_CHARS = 60, VALUE_CHARS = 200;
  const SEARCH_AFTER_MS = 250;          // the search text is sent when the keys have rested
  const CHART_AFTER_MS = 150;           // the chart follows a row chosen by keyboard when it has rested
  const NAME_AFTER_MS = 200;            // ... and so does the name of the selected run
  const GB = 1024;                      // memory comes in MB and is shown, and typed into a filter, in GB
  const NEWEST = {key: "created_utc", dir: "desc"};
  const LIVE = ["preparing", "prepared", "running"];     // a run that is still being flown
  // The figures rbench has only when it has read every frame of a run (the engine's note names them).
  const FRAME_FIGURES = ["stutters", "stutter_lost_ms", "stutter_longest_ms", "unevenness_pct", "spark_ms"];
  // The change columns, and the figure of a row's change each shows.
  const CHANGES = {change_fps_pct: "fps_pct", change_p50_pct: "p50_pct", change_low_pct: "low_pct"};
  const VERDICTS = ["valid", "valid_with_warnings", "invalid"];
  const CHANGE_WORDS = ["faster", "slower", "within the noise", "no clear change", "the base"];

  const W = {
    title: "All runs and zones",
    sub: "One row per run, or per zone. Click a column head to sort. A change is against the base; under about "
      + "3 %, or inside what the base's own repeats differ by, it counts as the same. \u201cdiffers\u201d and a "
      + "hollow sign mark two that Compare would not rank together: point at the figure to read why.",
    search: "Search label, build or runner",
    noMatch: "No row matches these filters.",
    noRuns: "No runs yet. This page lists every run with all its figures, draws each flight frame by frame and "
      + "lays runs over each other.",
    busy: "Reading frames is not possible while a benchmark runs.",
    columns: "Tick what the table shows. The list \u201cShown, in this order\u201d is the order of the columns; "
      + "the first one stays in sight when the table is moved sideways.",
    zoneOnly: "Only a zone's row has it.",
    set: "A filter set keeps the filters, the kind of row, the sorting and the columns under a name of yours.",
    setExists: "A filter set with this name exists. Saving replaces it.",
    setRbench: "This name belongs to a filter set of rbench. Choose another.",
    setMost: count => count + " filter sets are kept, which is the most. Delete one first.",
    filtersMost: count => count + " filters are set, which is the most. Remove one first.",
    onChartMost: "Four runs are on the chart. Take one off first.",
    watchMost: count => count + " runs are watched, which is the most. Stop watching one first.",
  };

  // ------------------------------------------------------------------ the table's state and its question

  const copy = value => JSON.parse(JSON.stringify(value));
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const kindOfRows = table => table && table.rows === "zones" ? "zones" : "runs";
  /** The settings' table with every key (an older file may lack one). */
  const tableOf = settings => Object.assign({rows: "runs", columns: [], sort: [], filters: [], q: ""},
                                            settings && settings.table);
  // "zones" (a run's zones) and "zone" (a zone row's zone) are one column of the table.
  const zoneKey = (id, rows) => id === "zones" || id === "zone" ? (rows === "zones" ? "zone" : "zones") : id;
  const isMb = column => !!column && column.unit === "MB";
  const unknown = A.unknown;
  // The engine's note that it left the logs of some runs for later (rbench/advindex.py, NOTE_LOG_LATER).
  const LOG_LATER = "rbench reads the game's log of some of these runs when no benchmark or game runs any more.";

  /** The columns of the table as the settings keep them: the kept list, or the engine's usual columns for this
      kind of row when none is kept (info: the columns answer). Ids the engine does not know are left out. */
  own.listOf = (rows, kept, info) => {
    const known = new Set(info.columns.map(column => column.id)), out = [];
    for (const id of (kept && kept.length ? kept : (info.defaults || {})[rows] || [])) {
      const key = zoneKey(id, rows);
      if (known.has(key) && !out.includes(key)) out.push(key);
    }
    return out;
  };
  /** The columns to ask for: a column only a zone has is left out of a question for run rows. */
  own.columnsFor = (rows, kept, info) => {
    const level = new Map(info.columns.map(column => [column.id, column.level]));
    return own.listOf(rows, kept, info).filter(id => rows === "zones" || level.get(id) !== "zone")
      .slice(0, MOST_COLUMNS);
  };
  /** What the table is sorted by: the kept keys, at first the newest run first. */
  own.sortOf = table => table.sort && table.sort.length ? table.sort : [NEWEST];
  /** A text a user typed or pasted, as the settings' file takes it: a tab or a line break (two cells copied from
      a table hold one) is a blank. */
  own.plain = text => String(text === null || text === undefined ? "" : text).replace(/[\u0000-\u001f\u007f]+/g, " ");
  /** A day of this PC as the engine's stamps have it, which are UTC: its first second (end false) or its last. The
      clocks' change makes some days an hour shorter or longer: a day ends where the next one begins. What is no day
      is asked as it is, and so is one whose edge is in a year that no stamp can have. */
  const dayEdge = (day, end) => {
    const at = new Date(String(day).slice(0, 10) + "T12:00:00");
    if (Number.isNaN(at.getTime())) return day;
    at.setDate(at.getDate() + (end ? 1 : 0));
    at.setHours(0, 0, 0, 0);
    const edge = new Date(at.getTime() - (end ? 1000 : 0)).toISOString();
    return /^\d{4}-/.test(edge) ? edge.slice(0, 19) : day;
  };
  /** A kept filter as the engine is asked. "is exactly" on a number is asked as the span of figures that are
      SHOWN as that number: the table shows rounded figures (65.18 fps, 7.6 GB) and the engine compares the
      unrounded ones, so the figure a user reads and types would never be found. The span is half of the last
      decimal that is shown or typed, to both sides. A day is asked as the seconds from its start to its end. */
  own.asked = (filter, column) => {
    if (A.kindOf(column) === "time" && !unknown(filter.value)) {
      const value = filter.value;
      return {key: filter.key, op: filter.op, value: Array.isArray(value)
        ? [dayEdge(value[0], false), dayEdge(value[1], true)] : dayEdge(value, filter.op === "le")};
    }
    if (filter.op !== "eq" || A.kindOf(column) !== "number" || !A.num(filter.value)) return copy(filter);
    const shown = own.shown(filter, column).value, typed = String(shown);
    if (typed.includes("e")) return copy(filter);
    const d = Math.max(A.headOf(column).d, typed.includes(".") ? typed.length - typed.indexOf(".") - 1 : 0);
    const half = 0.5 * Math.pow(10, -d), unit = isMb(column) ? GB : 1;
    const end = v => Number((v * unit).toFixed(d + 3));
    return {key: filter.key, op: "between", value: [end(shown - half), end(shown + half)]};
  };
  /** The question for the engine. table: the settings' table; base: what every change is worked out against. After the
      shown columns come those that tell why a "-" stands in one: they are not drawn.
      The first question after the tab is shown gets its `fresh` from RB.adv.data.table, not here. */
  own.request = (table, info, base, offset, limit) => {
    const rows = kindOfRows(table);
    const shown = own.columnsFor(rows, table.columns, info), known = new Set(info.columns.map(column => column.id));
    const request = {rows, columns: shown.concat(A.askedBeside(shown).filter(id => known.has(id))),
                     offset: offset || 0, limit, base};
    if (table.filters && table.filters.length) {
      const columns = new Map(info.columns.map(column => [column.id, column]));
      request.filters = table.filters.map(filter => own.asked(filter, columns.get(filter.key)));
    }
    if (table.sort && table.sort.length) {
      request.sort = table.sort.map(entry => ({key: zoneKey(entry.key, rows), dir: entry.dir}));
    }
    if (table.q && own.plain(table.q).trim()) request.q = own.plain(table.q).trim();
    return request;
  };
  /** The sorting after a click on a column's head. A plain click sorts by this column alone: numbers and dates
      from the largest down, text from A to Z, and the other way round at the next click. add (Shift): the column
      becomes one key more (at most `most`; a fourth takes the last one's place), or turns round where it is. */
  own.sortAfter = (sort, column, add, most = MOST_SORT) => {
    const first = ["number", "time"].includes(column.type) ? "desc" : "asc";
    const turn = dir => dir === "desc" ? "asc" : "desc";
    const now = (sort && sort.length ? sort : [NEWEST]).map(entry => ({key: entry.key, dir: entry.dir}));
    const at = now.findIndex(entry => zoneKey(entry.key, "runs") === zoneKey(column.id, "runs"));
    if (!add) return [{key: column.id, dir: at === 0 ? turn(now[0].dir) : first}];
    if (at >= 0) {
      now[at].dir = turn(now[at].dir);
      return now;
    }
    if (now.length >= most) now.pop();
    return now.concat([{key: column.id, dir: first}]);
  };
  /** The head of a column. The frame rate's change says what the base is: every row stands against another
      thing when the base is "the build before" or "the run before". */
  own.headFor = (column, base) => {
    if (column.id !== "change_fps_pct") return A.headOf(column).head;
    const kind = base && base.kind;
    return kind === "previous" ? "vs run\nbefore (%)" : kind === "run" || kind === "build" ? "vs base (%)"
      : "vs build\nbefore (%)";
  };
  /** A column's full name with its unit, as the chooser and the filter editor list it. */
  own.fullName = column => {
    const unit = isMb(column) ? "GB" : column.unit;
    if (!unit) return column.title;
    return column.title.endsWith(")") ? column.title.slice(0, -1) + ", " + unit + ")"
      : column.title + " (" + unit + ")";
  };
  /** A list with one entry moved by `by` places (Up is -1, Down is 1); as it was where that cannot be. */
  own.moved = (list, id, by) => {
    const out = list.slice(), at = out.indexOf(id), to = at + by;
    if (at < 0 || to < 0 || to >= out.length) return out;
    out.splice(at, 1);
    out.splice(to, 0, id);
    return out;
  };

  // ------------------------------------------------------------------ words

  /** How many rows: "35 runs", with filters "12 of 86 zones"; while the engine still reads the runs folder
      "Reading runs: 1,200 of 5,000". */
  own.countWords = answer => {
    const index = answer.index || {};
    if (index.building) return "Reading runs: " + A.count(index.read) + " of " + A.count(index.runs);
    const noun = (answer.rows === "zones" ? "zone" : "run") + (answer.total === 1 ? "" : "s");
    return (answer.matched === answer.total ? "" : A.count(answer.matched) + " of ") + A.count(answer.total)
      + " " + noun;
  };
  /** The last line of a table that does not show every row that matches: {text, more: how many the button
      brings (0: none, the most is shown)}; null when every row is shown. */
  own.moreWords = (shown, matched, most = MOST, step = STEP) => {
    if (!(shown < matched)) return null;
    const more = Math.max(0, Math.min(step, matched - shown, most - shown));
    const text = A.count(shown) + " of " + A.count(matched) + " rows are shown.";
    return more ? {text, more} : {text: text + " Narrow the filters to see the others.", more: 0};
  };
  /** A cell as plain text: a number with its column's decimals (memory in GB, thousands' commas for a whole
      number), yes or no, a date, a list joined with commas; "-" for what the engine does not know. */
  own.cellWords = (column, value) => {
    if (unknown(value)) return "-";
    if (column.type === "number" && A.num(value)) {
      const shown = isMb(column) ? value / GB : Number(value), d = A.headOf(column).d;
      return d === 0 ? A.count(shown) : RB.fmt(shown, d);
    }
    if (column.type === "bool") return value ? "yes" : "no";
    if (column.type === "time") return RB.stamp(value);
    if (Array.isArray(value)) return column.id === "zones" ? RB.zoneText(value) : value.join(", ");
    return String(value);
  };
  /** What an answer as a whole says of the figures that are not there (the opts of A.whyUnknown). */
  own.about = (answer, info) => ({states: info.frames_states, reading: !!(answer.index && answer.index.building),
                                  logLater: (answer.notes || []).includes(LOG_LATER)});
  /** What a "-" of a row says when it is pointed at or read aloud; null where the page does not know the reason. */
  own.missing = (id, row, columns, about) => {
    const cell = other => row.cells[columns.findIndex(column => column.id === other)];
    return CHANGES[id] || id === "change_word" ? A.whyNoChange(row, cell, about) : A.whyUnknown(id, row, cell, about);
  };
  /** Whether a row is the selected one. sel: {run, zone}; a zone of null is every zone row of the run. */
  own.selected = (row, sel) => !!sel && row.run === sel.run
    && (!A.num(row.zone) || !A.num(sel.zone) || Number(row.zone) === Number(sel.zone));
  /** Whether "Read the frames of N runs" is offered: a figure that needs every frame is shown, a row's frames
      were never read, and the engine has runs to read. */
  own.needsFrames = answer => !!answer && !!answer.index && answer.index.frames_to_read > 0
    && (answer.columns || []).some(column => FRAME_FIGURES.includes(column.id))
    && (answer.data || []).some(row => row.frames_state === "not_read");

  // ------------------------------------------------------------------ filters: the page's units and the engine's

  /** A kept filter with its values as the page shows and edits them: memory in GB, a time as its day. */
  own.shown = (filter, column) => {
    const kind = A.kindOf(column);
    const one = value => kind === "number" && isMb(column) && A.num(value) ? Number((value / GB).toFixed(3))
      : kind === "time" && typeof value === "string" ? value.slice(0, 10) : value;
    return {key: filter.key, op: filter.op, value: Array.isArray(filter.value) ? filter.value.map(one)
      : one(filter.value)};
  };
  /** The filter that is kept of what the editor holds: numbers as numbers (GB as MB), a day as the day, yes or no
      as true or false. */
  own.kept = (edited, column) => {
    const kind = A.kindOf(column), key = edited.key, op = edited.op, value = edited.value;
    if (["unknown", "known"].includes(op)) return {key, op, value: null};
    if (kind === "number") {
      const number = v => isMb(column) ? Number((Number(v) * GB).toFixed(1)) : Number(v);
      return {key, op, value: op === "between" ? value.map(number) : number(value)};
    }
    if (kind === "time") {
      const day = v => String(v).slice(0, 10);
      return {key, op, value: op === "between" ? [day(value[0]), day(value[1])] : day(value)};
    }
    if (kind === "bool") return {key, op, value: value === true || value === "yes"};
    if (kind === "few") return {key, op, value: Array.isArray(value) ? value.slice() : value};
    if (kind === "list" && key === "zones") return {key, op, value: Number(value)};
    return {key, op, value: own.plain(value).trim()};
  };
  /** A filter as its chip says it: "Stutters is at least 1", "Video memory (GB) is at least 8". */
  own.filterWords = (filter, column) => {
    const shown = own.shown(filter, column);
    const word = value => typeof value === "string" && A.kindOf(column) === "few" && filter.key !== "runner"
      ? RB.words(value) : value;
    shown.value = Array.isArray(shown.value) ? shown.value.map(word) : word(shown.value);
    return A.filterWords(shown, column);
  };

  // ------------------------------------------------------------------ filter sets

  /** One line of text as the settings' file keeps a name: outer blanks cut, runs of blanks made one. */
  own.tidyName = text => String(text === null || text === undefined ? "" : text).split(/\s+/).filter(Boolean).join(" ");
  /** A set as the table takes it and as the file keeps it (the file refuses any other key). */
  const setTable = set => ({rows: kindOfRows(set), columns: (set.columns || []).slice(), sort: copy(set.sort || []),
                            filters: copy(set.filters || []), q: set.q || ""});
  /** Whether the table is as a filter set has it: the kind of row, the columns, the sorting, the filters and the
      search text (no kept columns are the usual ones, no kept sorting is the newest first). */
  own.sameAsSet = (table, set, info) => {
    const rows = kindOfRows(set);
    if (kindOfRows(table) !== rows) return false;
    const sort = from => own.sortOf(from).map(entry => [zoneKey(entry.key, rows), entry.dir]);
    return same(own.listOf(rows, table.columns, info), own.listOf(rows, set.columns, info))
      && same(sort(table), sort(set)) && same(table.filters || [], set.filters || [])
      && (table.q || "").trim() === (set.q || "").trim();
  };
  /** The sets the select offers: those of rbench first, then the user's own (`screens` of the settings). */
  own.setsOf = screens => A.SETS.map((set, i) => ({id: "rbench:" + i, mine: false, set}))
    .concat((screens || []).map(set => ({id: "own:" + set.name, mine: true, set})));
  /** The set the select shows. remembered: the id of the set chosen last. A set the table equals is shown as it
      is (the remembered one before any other); else the remembered one, or "All runs" or "All zones", with
      changed true: the select then reads "<name> (changed)". */
  own.chosenSet = (table, screens, remembered, info) => {
    const all = own.setsOf(screens), equal = entry => own.sameAsSet(table, entry.set, info);
    const last = all.find(entry => entry.id === remembered);
    const found = (last && equal(last) ? last : all.find(equal)) || last
      || all.find(entry => !entry.mine && !entry.set.filters.length && entry.set.rows === kindOfRows(table)) || all[0];
    return {id: found.id, mine: found.mine, name: found.set.name, title: found.set.title || null,
            changed: !equal(found)};
  };
  /** What the dialog "Save filter set" says of a name: {can, label: "Save" or "Replace", note, at: the place of
      the user's set this name replaces, or -1}. */
  own.saveState = (name, screens, most = MOST_SETS) => {
    const tidy = own.tidyName(name), low = tidy.toLowerCase();
    const at = (screens || []).findIndex(set => String(set.name).toLowerCase() === low);
    if (A.SETS.some(set => set.name.toLowerCase() === low)) {
      return {can: false, label: "Save", note: W.setRbench, at: -1};
    }
    if (at >= 0) return {can: true, label: "Replace", note: W.setExists, at};
    if ((screens || []).length >= most) return {can: false, label: "Save", note: W.setMost(most), at: -1};
    return {can: tidy.length > 0 && tidy.length <= NAME_CHARS, label: "Save", note: null, at: -1};
  };

  // ------------------------------------------------------------------ the card

  // What this card keeps while the app is open and no file holds: whether the map is shown in place of the rows
  // (the map is a look at the same rows, not a kind of row), and which filter set was chosen last.
  const moment = {map: false, set: null};

  /** The context of a part that is mounted inside this card (the map): the card's own in small, ended when the
      part is taken away. */
  function childCtx(ctx, box) {
    const child = {route: ctx.route, main: ctx.main, alive: true, offs: []};
    child.on = fn => {
      const off = RB.subscribe(batch => { if (child.alive) fn(batch); });
      child.offs.push(off);
      return off;
    };
    child.every = (ms, fn) => {
      const id = setInterval(() => { if (child.alive) fn(); }, ms);
      child.offs.push(() => clearInterval(id));
    };
    child.later = (ms, fn) => {
      const id = setTimeout(() => { if (child.alive) fn(); }, ms);
      child.offs.push(() => clearTimeout(id));
    };
    child.set = (...kids) => { if (child.alive) RB.fill(box, kids); };
    child.close = () => { child.alive = false; for (const off of child.offs.splice(0)) off(); };
    return child;
  }

  /** The element of `slot` that carries this data-key (a row, a head's button), or null. */
  const keyed = (slot, key) => key === null || key === undefined ? null
    : [...slot.querySelectorAll("[data-key]")].find(el => el.dataset.key === key) || null;
  /** The data-key of the element inside `slot` that has the keyboard focus, or null. */
  const focusedKey = slot => {
    const active = document.activeElement;
    return active && slot.contains(active) && active.dataset ? active.dataset.key || null : null;
  };

  async function mount(ctx) {
    const info = await data.columns();
    if (!ctx.alive) return;
    const byId = new Map(info.columns.map(column => [column.id, column]));
    const limits = info.limits || {};
    const step = limits.default_rows || STEP, most = limits.rows || MOST;
    const mostFilters = limits.filters || MOST_FILTERS, mostSort = limits.sort || MOST_SORT;
    const hasMap = () => !!A.panes.map;
    const mapShown = () => moment.map && hasMap();
    const table = () => tableOf(data.settings);
    /** Every change of the table goes through the settings: the card hears of it as every part does. */
    const change = fn => data.set(settings => {
      const next = tableOf(settings);
      fn(next);
      settings.table = next;
    });

    let answer = null, rows = [], failed = null, seq = 0;
    let shown = 0;                                       // how many of the answer's columns are drawn: the first ones
    let editor = null;                  // the filter being made or changed: {index, key, op, value}
    let rowEls = [];                    // the rows on screen: [{tr, lead, row}]
    let pending = null, selectTimer = null, searchTimer = null, nameTimer = null;
    let reading = null;                 // the task that reads frames, from its start until it has ended
    let mapCtx = null, mapKey = null, drawnKey = null, askedKey = null, shownAsked = null;
    let actionsKey = null, notesKey = null;
    const names = new Map();            // run id -> {runner, build_label, created_utc}, for the word "Selected"
    const values = new Map();           // column id -> the values a column of few values has

    // ---------------------------------------------------------------- the card's frame

    const subEl = h("div", {class: "sub small"});
    const setSelect = h("select", {"aria-label": "Filter set"});
    const deleteButton = RB.action("Delete", deleteSet, "small");
    const rowsOptions = [["runs", "Runs"], ["zones", "Zones"]].concat(hasMap() ? [["map", "Map"]] : []);
    const rowsSeg = RB.seg("Rows", rowsOptions, "runs", chooseRows);
    const addButton = RB.button("+ Add filter", () => {
      if (addButton.getAttribute("aria-disabled") !== "true") openEditor(-1);
    }, "small");
    const search = h("input", {type: "text", class: "adv-search", placeholder: W.search, "aria-label": W.search,
                               maxlength: VALUE_CHARS, value: table().q || ""});
    const countEl = h("span", {class: "muted small", "aria-live": "polite"});
    const actions = h("span", {class: "adv-actions"});
    const filtersRow = h("div", {class: "adv-filters"});
    const editorSlot = RB.slot(), notesSlot = RB.slot("adv-notes"), taskSlot = RB.slot(), bodySlot = RB.slot();
    ctx.set(h("section", {class: "card adv-tablepane"},
      h("div", {class: "card-h"}, h("div", null, h("h2", null, W.title), subEl),
        h("div", {class: "row"}, h("label", {class: "adv-field"}, h("span", null, "Filter set"), setSelect),
          RB.button("Save set", saveDialog, "small"), deleteButton,
          RB.button("Choose columns", columnsDialog, "small"), rowsSeg)),
      filtersRow, editorSlot, notesSlot, taskSlot, bodySlot));
    RB.fill(bodySlot, RB.loading());

    // ---------------------------------------------------------------- the head: filter sets and the kind of row

    const chosen = () => own.chosenSet(table(), data.settings.screens, moment.set, info);
    function drawHead() {
      const now = chosen();
      moment.set = now.id;
      RB.fill(setSelect, now.changed ? h("option", {value: "changed"}, now.name + " (changed)") : null,
        own.setsOf(data.settings.screens).map(entry => h("option", {value: entry.id, title: entry.set.title || null},
          entry.set.name)));
      setSelect.value = now.changed ? "changed" : now.id;
      if (now.title) setSelect.title = now.title; else setSelect.removeAttribute("title");
      deleteButton.classList.toggle("hidden", !now.mine);
      const rowsNow = mapShown() ? "map" : table().rows;
      [...rowsSeg.children].forEach((button, i) => {
        button.setAttribute("aria-pressed", String(rowsOptions[i][0] === rowsNow));
      });
      subEl.textContent = mapShown() ? A.panes.map.sub() : W.sub;
    }
    setSelect.addEventListener("change", () => {
      const entry = own.setsOf(data.settings.screens).find(found => found.id === setSelect.value);
      if (!entry) return;
      const was = mapShown();
      moment.set = entry.id;
      moment.map = false;               // a set names its kind of row: the rows are shown again
      editor = null;
      drawEditor();
      data.set(settings => { settings.table = setTable(entry.set); });
      if (was) refresh(); else drawHead();
    });
    function chooseRows(value) {
      const was = mapShown();
      moment.map = value === "map";
      if (!moment.map && table().rows !== value) change(next => { next.rows = value; });
      if (was !== mapShown()) refresh();
    }
    async function deleteSet() {
      const now = chosen();
      if (!now.mine) return;
      const sure = await RB.confirm(`Delete the filter set "${now.name}"?`, "", "Delete", {danger: true});
      if (!sure || !ctx.alive) return;
      moment.set = null;
      data.set(settings => { settings.screens = (settings.screens || []).filter(set => set.name !== now.name); });
      setSelect.focus();                // "Delete" is hidden now: the keyboard stays with the sets
    }

    function saveDialog() {
      const now = chosen();
      const input = h("input", {type: "text", id: "adv-set-name", maxlength: NAME_CHARS,
                                placeholder: "Alder, newest builds", value: now.mine ? now.name : ""});
      const note = h("p", {class: "note", role: "status"});
      const state = () => own.saveState(input.value, data.settings.screens);
      const save = RB.button("Save", () => {
        const found = state();
        if (!found.can) return;
        const kept = Object.assign({name: own.tidyName(input.value)}, setTable(table()));
        moment.set = "own:" + kept.name;
        data.set(settings => {
          const screens = (settings.screens || []).slice();
          if (found.at >= 0) screens[found.at] = kept; else screens.push(kept);
          settings.screens = screens;
        });
        close();
      }, "primary");
      const say = () => {
        const found = state();
        save.textContent = found.label;
        RB.hold(save, !found.can);
        note.textContent = found.note || "";
      };
      input.addEventListener("input", say);
      input.addEventListener("keydown", ev => {
        if (ev.key !== "Enter") return;
        ev.preventDefault();
        save.click();
      });
      const close = RB.modal(h("div", null, h("h1", null, "Save filter set"), h("p", {class: "sub"}, W.set),
        h("div", {class: "field"}, h("label", {for: "adv-set-name"}, "Name"), input), note,
        h("div", {class: "row end mt16"}, RB.button("Cancel", () => close(), "ghost"), save)),
        {narrow: true, label: "Save filter set"});
      say();
      input.focus();
    }

    // ---------------------------------------------------------------- the dialog "Columns"

    function columnsDialog() {
      const offered = info.columns.filter(column => !A.NOT_OFFERED.includes(column.id) && column.id !== "zone");
      // In the dialog a run's zones and a zone row's zone are the one entry "Zones".
      const list = () => own.listOf(table().rows, table().columns, info).map(id => zoneKey(id, "runs"));
      const put = next => change(now => { now.columns = next; });
      const picks = new Map();
      const order = h("ol", {class: "adv-order"});
      const draw = focus => {
        const now = list();
        for (const [id, box] of picks) {
          box.checked = now.includes(id);
          // The last column stays (no column kept means the usual ones), and the file takes 100 at most.
          box.disabled = box.checked ? now.length === 1 : now.length >= MOST_COLUMNS;
        }
        RB.fill(order, now.map((id, n) => {
          const name = own.fullName(byId.get(id));
          const move = (words, by, off) => RB.button(words, () => {
            if (off) return;
            put(own.moved(list(), id, by));
            draw(id + (by < 0 ? " up" : " down"));
          }, "small ghost", {"aria-label": "Move " + name + (by < 0 ? " up" : " down"),
                             "aria-disabled": off ? "true" : null, "data-key": id + (by < 0 ? " up" : " down")});
          return h("li", null, h("div", null, h("span", null, name), move("Up", -1, n === 0),
            move("Down", 1, n === now.length - 1)));
        }));
        // The button that moved a column keeps the focus; at an end of the list its neighbour takes it.
        const wanted = keyed(order, focus);
        if (wanted && wanted.getAttribute("aria-disabled") === "true") {
          const other = [...wanted.parentNode.querySelectorAll("button")].find(el => el !== wanted);
          if (other) other.focus();
        } else if (wanted) wanted.focus();
      };
      const groups = (info.groups || []).map(([id, title]) => {
        const columns = offered.filter(column => column.group === id);
        return columns.length ? h("fieldset", {class: "choices"}, h("legend", null, title), columns.map(column => {
          const box = h("input", {type: "checkbox"});
          picks.set(column.id, box);
          box.addEventListener("change", () => {
            const now = list();
            put(box.checked ? now.concat([column.id]) : now.filter(id => id !== column.id));
            draw();
          });
          // What the head's tooltip says: the sentence, and which way is better.
          const about = [(info.explain || {})[column.id], column.better === "higher" ? "Higher is better."
            : column.better === "lower" ? "Lower is better." : null, column.level === "zone" ? W.zoneOnly : null]
            .filter(Boolean).join(" ");
          return h("label", {class: "adv-colpick"}, box, h("span", null, own.fullName(column),
            about ? h("span", {class: "muted small"}, " " + about) : null));
        })) : null;
      });
      // A hundred columns are a long list: the two lists move inside the dialog, each in a box of its own, and the
      // buttons stand in the dialog's head, as in the app's other long dialogs, so that they are always in sight.
      const close = RB.modal(h("div", null, h("div", {class: "card-h flat"}, h("h1", null, "Columns"),
          h("div", {class: "row"}, RB.button("Use the usual columns", () => { put([]); draw(); }, "ghost"),
            RB.button("Close", () => close(), "primary"))),
        h("p", {class: "sub"}, W.columns),
        h("div", {class: "adv-cols"}, h("div", {class: "adv-colbox"}, groups),
          h("div", null, h("h3", null, "Shown, in this order"), h("div", {class: "adv-colbox"}, order)))),
        {label: "Columns"});
      draw();
    }

    // ---------------------------------------------------------------- the filter row: chips, search, the count

    function drawFilters() {
      const filters = table().filters || [];
      const full = filters.length >= mostFilters;
      RB.hold(addButton, full);
      if (full) addButton.title = W.filtersMost(mostFilters); else addButton.removeAttribute("title");
      RB.fill(filtersRow, filters.map((filter, n) => {
        const words = own.filterWords(filter, byId.get(filter.key));
        return h("span", {class: "adv-fchip"},
          h("button", {type: "button", title: "Change this filter", "data-key": "chip " + n,
                       "aria-expanded": editor && editor.index === n ? "true" : "false",
                       onclick: () => openEditor(n)}, words),
          h("button", {type: "button", class: "adv-x", "aria-label": "Remove the filter " + words,
                       title: "Remove this filter", onclick: () => {
                         editor = null;
                         drawEditor();
                         change(next => { next.filters = (next.filters || []).filter((_f, i) => i !== n); });
                         addButton.focus();
                       }}, "x"));
      }), addButton, search, countEl, actions);
    }
    const sendSearch = () => {
      clearTimeout(searchTimer);
      const typed = own.plain(search.value);
      if (ctx.alive && typed !== (table().q || "")) change(next => { next.q = typed; });
    };
    search.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(sendSearch, SEARCH_AFTER_MS);
    });
    search.addEventListener("change", sendSearch);          // the field was left, or Enter: at once
    function drawCount() {
      const words = answer ? own.countWords(answer) : "";
      if (countEl.textContent !== words) countEl.textContent = words;
    }

    // ---------------------------------------------------------------- the filter editor

    const fits = column => A.kindOf(column) && !A.NOT_FILTERED.includes(column.id)
      && (table().rows === "zones" || column.level !== "zone");
    const conditionsOf = (column, op) => {
      const found = (A.CONDITIONS[A.kindOf(column)] || []).slice();
      if (!op || found.some(entry => entry[0] === op)) return found;
      // A filter that was not made here (an older file) keeps its own condition, in the words of its chip.
      const name = A.headText(A.headOf(column).head), chip = A.filterWords({key: column.id, op, value: ""}, column);
      return found.concat([[op, chip.startsWith(name + " ") ? chip.slice(name.length + 1).trim() : RB.words(op)]]);
    };
    /** The empty value of a column's kind and condition; `was` is carried where the kind of value stays. */
    function blankValue(column, op, was) {
      const kind = A.kindOf(column);
      if (["unknown", "known"].includes(op)) return null;
      if (kind === "number" || kind === "time") {
        const one = Array.isArray(was) ? was[0] : was;
        return op === "between" ? [unknown(one) ? "" : one, ""] : unknown(one) ? "" : one;
      }
      if (kind === "few") {
        const list = Array.isArray(was) ? was : unknown(was) ? [] : [was];
        return op === "in" ? list : list.length ? list[0] : "";
      }
      if (kind === "bool") return was === false ? false : true;
      if (kind === "list" && column.id === "zones") return A.num(was) ? Number(was) : RB.ZONES[0].zone;
      return typeof was === "string" ? was : "";
    }
    function openEditor(index) {
      const filter = index >= 0 ? (table().filters || [])[index] : null;
      editor = filter ? Object.assign({index}, own.shown(filter, byId.get(filter.key)))
        : {index: -1, key: "", op: "", value: ""};
      // "is" with one value (a set of rbench has it so) is the one ticked value here, and is kept as it was.
      if (filter && filter.op === "is" && A.kindOf(byId.get(filter.key)) === "few") {
        Object.assign(editor, {op: "in", value: [filter.value], one: true});
      }
      drawFilters();
      drawEditor("column");
    }
    function closeEditor() {
      editor = null;
      drawEditor();
      drawFilters();
      addButton.focus();
    }
    const valueWords = (column, value) => column.id === "runner" ? RB.nameOf(value) : RB.words(value);
    /** The values a column of few values has: those rbench names itself, and those found in the runs. */
    function valuesNow(column) {
      const fixed = column.id === "change_word" ? CHANGE_WORDS : column.id === "verdict" ? VERDICTS
        : column.id === "runner" ? (RB.data.runners || []).map(runner => runner.id) : [];
      return values.has(column.id) ? values.get(column.id) : fixed;
    }
    async function findValues(column) {
      if (values.has(column.id) || column.id === "change_word") return valuesNow(column);
      let found = [];
      try {
        const got = await data.table({rows: column.level === "zone" ? "zones" : table().rows,
                                      columns: [column.id], limit: most});
        found = (got.data || []).map(row => row.cells[0]).filter(value => typeof value === "string" && value);
      } catch (_error) { /* the values rbench names itself stand */ }
      values.set(column.id, [...new Set(valuesNow(column).concat(found.sort()))]);
      return values.get(column.id);
    }
    function valueControls(e, column, check) {
      const kind = A.kindOf(column);
      if (!kind || ["unknown", "known"].includes(e.op)) return null;
      const field = (label, at, type) => {
        const input = h("input", {type, "aria-label": label, value: at === null ? e.value : e.value[at],
                                  maxlength: type === "text" ? VALUE_CHARS : null,
                                  step: type === "number" ? "any" : null,
                                  style: type === "date" ? {width: "132px"} : null});
        input.addEventListener("input", () => {
          if (at === null) e.value = input.value; else e.value[at] = input.value;
          check();
        });
        return input;
      };
      if (kind === "number" || kind === "time") {
        // A kept value of another form than its condition wants (a file changed by hand) is brought into it.
        if ((e.op === "between") !== Array.isArray(e.value)) e.value = blankValue(column, e.op, e.value);
        const type = kind === "number" ? "number" : "date";
        const unit = isMb(column) ? "GB" : column.unit;
        return h("span", {class: "row tight"}, e.op === "between"
          ? [field("Value", 0, type), h("span", {class: "muted"}, "and"), field("Second value", 1, type)]
          : field("Value", null, type), kind === "number" && unit ? h("span", {class: "muted small"}, unit) : null);
      }
      if (kind === "few") {
        const box = h("span", {class: "row tight"});
        const draw = found => {
          if (e.op === "in") {
            if (!Array.isArray(e.value)) e.value = unknown(e.value) ? [] : [e.value];
            const all = [...new Set(found.concat(e.value))];
            RB.fill(box, all.map(value => {
              const chip = h("button", {type: "button", class: "chip tick",
                                        "aria-pressed": e.value.includes(value) ? "true" : "false"},
                valueWords(column, value));
              chip.addEventListener("click", () => {
                e.value = e.value.includes(value) ? e.value.filter(other => other !== value) : e.value.concat([value]);
                chip.setAttribute("aria-pressed", e.value.includes(value) ? "true" : "false");
                check();
              });
              return chip;
            }));
          } else {
            const all = [...new Set(found.concat(unknown(e.value) ? [] : [e.value]))];
            if (unknown(e.value) && all.length) e.value = all[0];
            RB.fill(box, RB.select("Value", all.map(value => [value, valueWords(column, value)]), e.value, value => {
              e.value = value;
              check();
            }));
          }
          check();
        };
        draw(valuesNow(column));
        findValues(column).then(found => { if (ctx.alive && editor === e && box.isConnected) draw(found); });
        return box;
      }
      if (kind === "bool") {
        return RB.select("Value", [["yes", "yes"], ["no", "no"]], e.value === false ? "no" : "yes", value => {
          e.value = value === "yes";
          check();
        });
      }
      if (kind === "list" && column.id === "zones") {
        return RB.select("Value", RB.ZONES.map(zone => [String(zone.zone), zone.zone + " " + zone.name]),
          String(e.value), value => {
            e.value = Number(value);
            check();
          });
      }
      return field("Value", null, "text");
    }
    /** The editor in place, under the filter row. focus: "column" or "condition" takes the keyboard focus. */
    function drawEditor(focus) {
      const e = editor;
      if (!e) return RB.fill(editorSlot);
      const column = byId.get(e.key);
      const title = e.index < 0 ? "New filter" : "Change the filter";
      const note = h("span", {class: "note", role: "status"});
      const apply = RB.button(e.index < 0 ? "Add" : "Apply", () => {
        if (A.filterProblem(e, column)) return;
        const filter = own.kept(e, column), index = e.index;
        if (e.one && filter.op === "in" && filter.value.length === 1) {
          Object.assign(filter, {op: "is", value: filter.value[0]});
        }
        editor = null;
        drawEditor();
        change(next => {
          const filters = (next.filters || []).slice();
          if (index >= 0 && index < filters.length) filters[index] = filter; else filters.push(filter);
          next.filters = filters;
        });
        addButton.focus();
      }, "small primary");
      const check = () => {
        const problem = A.filterProblem(e, column);
        RB.hold(apply, !!problem);
        note.textContent = problem || (column && (info.explain || {})[column.id]) || "";
      };
      const groups = (info.groups || []).map(([id, name]) => {
        const columns = info.columns.filter(found => found.group === id && (fits(found) || found.id === e.key));
        return columns.length ? h("optgroup", {label: name},
          columns.map(found => h("option", {value: found.id}, own.fullName(found)))) : null;
      });
      const columnSelect = h("select", {"aria-label": "Column"},
        column ? null : h("option", {value: ""}, "Choose a column"), groups);
      columnSelect.value = e.key;
      columnSelect.addEventListener("change", () => {
        const next = byId.get(columnSelect.value);
        if (!next) return;
        const op = conditionsOf(next)[0][0];
        editor = {index: e.index, key: next.id, op, value: blankValue(next, op)};
        drawEditor("column");
      });
      const conditions = conditionsOf(column, e.op);
      const conditionSelect = conditions.length ? RB.select("Condition", conditions, e.op, op => {
        editor = {index: e.index, key: e.key, op, value: blankValue(column, op, e.value)};
        drawEditor("condition");
      }) : null;
      const row = h("div", {class: "adv-fedit", role: "group", "aria-label": title},
        h("span", {class: "adv-lab"}, title), columnSelect, conditionSelect, valueControls(e, column, check), apply,
        RB.button("Cancel", closeEditor, "small ghost"), note);
      row.addEventListener("keydown", ev => {
        if (ev.key === "Escape") {
          ev.preventDefault();
          closeEditor();
        } else if (ev.key === "Enter" && ev.target.tagName === "INPUT") {
          ev.preventDefault();
          apply.click();
        }
      });
      RB.fill(editorSlot, row);
      check();
      const first = focus === "condition" ? conditionSelect : focus === "column" ? columnSelect : null;
      if (first) first.focus();
    }

    // ---------------------------------------------------------------- the selected run and what can be done with it

    function nameOnScreen(run) {
      const row = rows.find(found => found.run === run);
      const at = id => answer ? answer.columns.findIndex(column => column.id === id) : -1;
      if (!row || at("build_label") < 0) return null;
      return {runner: row.runner, build_label: row.cells[at("build_label")],
              created_utc: at("created_utc") < 0 ? null : row.cells[at("created_utc")]};
    }
    /** The runner and the build of the selected run: from its row when the table shows it, else asked. */
    async function nameSelected() {
      const sel = data.sel;
      if (!sel || names.has(sel.run)) return;
      let found = nameOnScreen(sel.run);
      if (!found) {
        try {
          const got = await data.table({rows: "runs", columns: ["runner", "build_label", "created_utc"],
                                        runs: [sel.run], limit: 1});
          const row = (got.data || [])[0];
          if (row) found = {runner: row.cells[0], build_label: row.cells[1], created_utc: row.cells[2]};
        } catch (_error) { /* a run that is gone: its date, from its name, stands alone */ }
      }
      if (!ctx.alive) return;
      if (found) names.set(sel.run, found);
      drawActions();
    }
    function nameLater() {
      clearTimeout(nameTimer);
      nameTimer = setTimeout(() => { if (ctx.alive) nameSelected(); }, NAME_AFTER_MS);
    }
    function addToChart(run) {
      if (!data.addToChart(run)) RB.toast("info", W.onChartMost);
    }
    function toggleWatch(run) {
      const now = data.settings.watch || [];
      if (!now.includes(run) && now.length >= MOST_WATCH) return RB.toast("info", W.watchMost(MOST_WATCH));
      data.set(settings => {
        settings.watch = now.includes(run) ? now.filter(id => id !== run) : now.concat([run]);
      });
    }
    /** Drawn only when something of it changed: the rows are asked again once a second while the engine still
        reads the runs folder, and a button must not be replaced under the pointer. */
    function drawActions() {
      const sel = data.sel, focus = focusedKey(actions);
      const named = sel ? names.get(sel.run) || nameOnScreen(sel.run) : null;
      const watch = data.settings.watch || [], watched = !!sel && watch.includes(sel.run);
      const key = JSON.stringify([sel, named, watched, watch.length >= MOST_WATCH]);
      if (key === actionsKey) return;
      actionsKey = key;
      if (!sel) return RB.fill(actions);
      const build = named ? RB.buildText(named.runner, named.build_label) : "";
      RB.fill(actions, h("span", {class: "muted small"}, "Selected"), named ? RB.rn(named.runner) : null,
        build ? h("span", null, build.includes(" (") ? build.slice(0, build.indexOf(" (")) : build) : null,
        h("span", {class: "mono muted"}, RB.time((named && named.created_utc) || sel.run)),
        A.panes.over ? RB.button("Add to chart", () => addToChart(sel.run), "small", {"data-key": "chart"}) : null,
        A.panes.watch ? h("button", {type: "button", class: "btn small", "data-key": "watch",
                                     "aria-pressed": watched ? "true" : "false", onclick: () => toggleWatch(sel.run)},
          watched ? "Stop watching" : "Watch") : null,
        RB.button("Use as base", () => data.set(settings => { settings.base = {kind: "run", id: sel.run}; }),
          "small", {"data-key": "base"}),
        RB.button("Open in Results", () => RB.go("results", sel.run), "small", {"data-key": "results"}));
      const again = keyed(actions, focus);
      if (again) again.focus({preventScroll: true});       // drawn anew by itself too: the page stays
    }

    // ---------------------------------------------------------------- the notes, and reading frames

    /** The task's progress with Cancel, in a place of its own: the notes are drawn again with every answer. */
    function showTask(id) {
      reading = id;
      RB.fill(taskSlot, RB.taskPanel(ctx, id, {kind: "frames", onDone: () => {
        if (reading === id) reading = null;
        if (ctx.alive) ask();
      }}));
      drawNotes();
    }
    function drawNotes() {
      const index = (answer && answer.index) || {};
      const lines = [...new Set(((answer && answer.notes) || []).concat(index.problem ? [index.problem] : []))];
      const offered = !reading && own.needsFrames(answer), count = index.frames_to_read;
      const key = JSON.stringify([lines, offered, offered && count, offered && RB.jobRunning()]);
      if (key === notesKey) return;
      notesKey = key;
      let read = null;
      if (offered) {
        read = RB.action("Read the frames of " + A.count(count) + (count === 1 ? " run" : " runs"), async () => {
          const got = await data.read();
          if (!ctx.alive) return;
          if (got && got.task) showTask(got.task); else ask();
        }, "small", {"data-key": "read"});
        if (RB.jobRunning()) {
          RB.hold(read, true);
          read.title = W.busy;
        }
      }
      const focus = focusedKey(notesSlot);
      notesSlot.classList.toggle("mb6", !!(lines.length || read));
      RB.fill(notesSlot, lines.length || read ? h("p", {class: "note row"},
        lines.length ? h("span", null, lines.join(" ")) : null, read) : null);
      const again = keyed(notesSlot, focus);
      if (again) again.focus({preventScroll: true});       // a run began or ended: the page stays
    }

    // ---------------------------------------------------------------- the rows

    const current = () => pending || data.sel;
    function mark() {
      let stop = null;
      for (const entry of rowEls) {
        const on = own.selected(entry.row, current());
        entry.tr.classList.toggle("sel", on);
        entry.tr.setAttribute("aria-selected", on ? "true" : "false");
        entry.tr.tabIndex = -1;
        if (on && !stop) stop = entry;
      }
      // The table is one stop of the Tab key: the selected row, or the first one.
      if (stop || rowEls.length) (stop || rowEls[0]).tr.tabIndex = 0;
    }
    function letters() {
      for (const entry of rowEls) {
        const at = data.onChart.indexOf(entry.row.run);
        RB.fill(entry.lead, at >= 0 && A.LETTERS[at] ? D.letterBox(A.LETTERS[at]) : null);
      }
    }
    function commit() {
      clearTimeout(selectTimer);
      const next = pending;
      pending = null;
      if (next && ctx.alive) data.select(next.run, next.zone);
    }
    /** A row chosen by keyboard is marked at once; the chart follows when the keys have rested. */
    function walk(entry) {
      clearTimeout(selectTimer);
      pending = {run: entry.row.run, zone: A.num(entry.row.zone) ? entry.row.zone : null};
      mark();
      entry.tr.focus();
      D.reveal(entry.tr);
      selectTimer = setTimeout(commit, CHART_AFTER_MS);
    }
    function onRowKey(ev) {
      const at = rowEls.findIndex(entry => entry.tr === ev.target);
      if (at < 0) return;
      const to = {ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: rowEls.length - 1}[ev.key];
      if (to !== undefined) {
        ev.preventDefault();
        if (to >= 0 && to < rowEls.length && to !== at) walk(rowEls[to]);
      } else if (ev.key === "Enter") {
        ev.preventDefault();
        const row = rowEls[at].row;
        commit();
        data.select(row.run, row.zone);
        if (A.panes.over) addToChart(row.run);
      }
    }

    const numeric = column => column.type === "number" && column.id !== "zone";
    function cellOf(column, value, row, span, about) {
      const num = numeric(column);
      const td = (kid, cls) => h("td", {class: cls || (num ? "num" : null)}, kid);
      const dash = () => td(D.dash(own.missing(column.id, row, answer.columns, about)));
      if (CHANGES[column.id]) {
        if (!row.change || !row.change.word) return dash();
        // The engine's word, and with it the sign, judges the frame rate: that cell alone wears the sign. The
        // two other change columns show their own figure with its plus or minus, and their words name it.
        return td(column.id === "change_fps_pct" ? D.changeCell(row.change || null, false)
          : D.figureCell(row.change || null, CHANGES[column.id]), "num");
      }
      if (unknown(value) || (column.type === "series" && !(Array.isArray(value) && value.some(A.num)))) return dash();
      if (column.type === "series") {
        return td(D.spark(value.map(v => A.num(v) ? Number(v) : null), RB.colorOf(row.runner), 84, 22, span));
      }
      // A timed run recorded a scene the player named: its row has no zone of the route to show. A long name is
      // cut, as a long build is.
      const scene = () => td(h("span", {class: "adv-clip", title: "The scene of a timed run: " + A.sceneWords(row)},
        A.sceneWords(row)));
      switch (column.id) {
        // A long name or label is cut (its title holds all of it): it must not push the figures out of sight.
        case "runner": return td(RB.rn(value), "adv-runner");
        case "label": return td(h("span", {class: "adv-clip wide", title: value}, String(value)));
        case "build_label":
          return td(h("span", {class: "adv-clip", title: value}, RB.buildText(row.runner, value)));
        case "zones": return A.timed(row) ? scene() : td(own.cellWords(column, value));
        case "zone": {
          if (A.timed(row)) return scene();
          const zone = RB.ZONES.find(found => found.zone === Number(value));
          return td(value + (zone ? " " + zone.name : ""));
        }
        case "verdict":
          return td(LIVE.includes(row.status) ? RB.badge("busy", "running") : RB.verdictBadge(value, row.status));
        case "fps": return td(RB.fpsOf(value, row.verdict));
        case "job": return td(String(value), "mono");
        default: return column.type === "time" ? td(RB.time(value), "mono") : td(own.cellWords(column, value));
      }
    }
    function sortBy(column, add) {
      change(next => { next.sort = own.sortAfter(next.sort, column, add, mostSort); });
    }
    function headOf(column, sort, kind) {
      const lines = A.headLines(own.headFor(column, data.base()));
      const words = h("span", null, lines[0], lines[1] ? h("span", {class: "adv-unit"}, lines[1]) : null);
      const tip = A.columnTip(column, info.explain);
      const cls = numeric(column) ? "num" : null;
      if (column.type === "series") return h("th", {class: cls, title: tip}, words);       // cannot be sorted by
      const at = sort.findIndex(entry => zoneKey(entry.key, kind) === column.id);
      const mark = at < 0 ? null : h("span", {class: "adv-sortmark", "aria-hidden": "true"},
        sort[at].dir === "desc" ? "\u25bc" : "\u25b2", sort.length > 1 ? String(at + 1) : null);
      return h("th", {class: cls, "aria-sort": at !== 0 ? null : sort[0].dir === "desc" ? "descending" : "ascending"},
        h("button", {type: "button", class: "adv-sort", title: tip, "data-key": "sort " + column.id,
                     onclick: ev => sortBy(column, ev.shiftKey)}, words, mark));
    }
    /** The table fills what is left of the window (never less than a few rows) and moves inside itself. */
    function fit() {
      const scroll = bodySlot.querySelector(".adv-scroll");
      if (!scroll) return;
      const room = window.innerHeight - scroll.getBoundingClientRect().top - window.scrollY - 38;
      scroll.style.maxHeight = Math.max(window.innerWidth <= 1100 ? 300 : 230, room) + "px";
    }

    function closeMap() {
      if (mapCtx) mapCtx.close();
      mapCtx = null;
      mapKey = null;
    }
    /** The map draws itself into a box of this card. It gets the question the table would ask for run rows, and
        is mounted anew when that question changes. */
    function drawMap() {
      const request = own.request(Object.assign(table(), {rows: "runs"}), info, data.base(), 0, step);
      const key = JSON.stringify(request);
      if (mapCtx && key === mapKey) return;
      closeMap();
      const box = RB.slot();
      const mine = mapCtx = childCtx(ctx, box);
      mapKey = key;
      rowEls = [];
      drawnKey = null;
      RB.fill(bodySlot, box);
      const pane = A.panes.map;
      const fail = error => {
        console.error(error);
        mine.set(RB.errorBox(error, `"${pane.title}" could not be shown`));
      };
      try { Promise.resolve(pane.mount(mine, box, request)).catch(fail); } catch (error) { fail(error); }
    }
    function drawRows(focusRow) {
      const now = table(), kind = answer.rows, sort = own.sortOf(now);
      const columns = answer.columns.slice(0, shown);
      const more = own.moreWords(rows.length, answer.matched, most, step);
      // Nothing changed (the engine is asked again whenever the runs folder may have changed): nothing is drawn.
      const about = own.about(answer, info);
      const key = JSON.stringify([columns.map(column => column.id), rows, data.base(), sort, more, about]);
      if (key === drawnKey && bodySlot.querySelector(".adv-scroll")) return;
      drawnKey = key;
      const old = bodySlot.querySelector(".adv-scroll");
      // The same question again (more rows, a look at the runs folder): the table stays where it was moved to.
      const same = !!old && askedKey === shownAsked;
      const place = same ? [old.scrollTop, old.scrollLeft] : [0, 0];
      shownAsked = askedKey;
      const focus = focusRow ? "row " + focusRow : focusedKey(bodySlot);
      const had = rowEls.find(entry => entry.tr === document.activeElement);
      const seen = !!had && Math.abs(D.outBy(had.tr)) < 2;
      const at = columns.findIndex(column => column.type === "series");
      // The tiny lines of the rows share one scale: a flatter line is a steadier run.
      const span = at < 0 ? null : Math.max(0, ...rows.map(row => {
        const known = (Array.isArray(row.cells[at]) ? row.cells[at] : []).filter(A.num);
        return known.length ? Math.max(...known) - Math.min(...known) : 0;
      })) || null;
      rowEls = rows.map(row => {
        const lead = h("td", {class: "adv-lead"});
        const tr = h("tr", {class: "click", tabindex: -1, "data-key": "row " + row.key},
          lead, columns.map((column, i) => cellOf(column, row.cells[i], row, span, about)));
        tr.addEventListener("click", () => {
          clearTimeout(selectTimer);
          pending = null;
          data.select(row.run, row.zone);
        });
        return {tr, lead, row};
      });
      const body = h("tbody", null, rowEls.map(entry => entry.tr));
      body.addEventListener("keydown", onRowKey);
      const heads = h("thead", null, h("tr", null,
        h("th", {class: "adv-lead"}, h("span", {class: "sr-only"}, "On the chart")),
        columns.map(column => headOf(column, sort, kind))));
      const scroll = h("div", {class: "table-wrap adv-scroll"},
        h("table", {class: "adv-table", "aria-label": W.title}, heads, body),
        more ? h("div", {class: "adv-more"}, h("span", {class: "muted small"}, more.text),
          more.more ? RB.action("Show " + A.count(more.more) + " more", showMore, "small", {"data-key": "more"})
            : null) : null);
      RB.fill(bodySlot, scroll);
      mark();
      letters();
      fit();
      scroll.scrollTop = place[0];
      scroll.scrollLeft = place[1];
      // Tab through the column heads moves the box sideways to show each head. When a row takes the keys after
      // them, the box goes back to where it stood: else the row's first cells lie under the sticky ones.
      let rested = place[1];
      scroll.addEventListener("scroll", () => {
        if (!heads.contains(document.activeElement)) rested = scroll.scrollLeft;
      });
      body.addEventListener("focusin", ev => {
        if (ev.relatedTarget && heads.contains(ev.relatedTarget)) scroll.scrollLeft = rested;
      });
      const again = keyed(bodySlot, focus);
      if (again) {
        // Drawn anew by itself (a run has ended): the page stays where the user has moved it to, and the box moves
        // only for a row that was in sight in it, which the new run above has pushed down.
        again.focus({preventScroll: same && !focusRow});
        if (focusRow || seen) D.reveal(again);
      }
    }
    function drawBody(focusRow) {
      if (failed) {
        closeMap();
        rowEls = [];
        drawnKey = null;
        return RB.fill(bodySlot, RB.errorBox(failed, "The rows could not be listed"));
      }
      if (!answer) return;
      const building = !!(answer.index && answer.index.building);
      if (!answer.total && !building) {
        closeMap();
        rowEls = [];
        drawnKey = null;
        return RB.fill(bodySlot, RB.empty(W.noRuns, "Run a benchmark", () => RB.go("run")));
      }
      if (mapShown()) return drawMap();
      closeMap();
      if (rows.length) return drawRows(focusRow);
      rowEls = [];
      drawnKey = null;
      RB.fill(bodySlot, building ? RB.loading() : RB.empty(W.noMatch));
    }
    function draw(focusRow) {
      drawCount();
      drawNotes();
      drawBody(focusRow);
      drawActions();
      if (data.sel && !names.has(data.sel.run)) nameLater();
    }

    // ---------------------------------------------------------------- asking

    /** Asks the rows. The same question again (the runs folder may have changed) asks as many rows as are on
        screen; another question begins with the first ones. The map asks its own rows: the card then asks for
        the count alone. */
    async function ask() {
      const mine = ++seq, now = table();
      const request = mapShown() ? own.request(Object.assign(now, {rows: "runs"}), info, data.base(), 0, 0)
        : own.request(now, info, data.base(), 0, step);
      const asked = JSON.stringify(Object.assign({}, request, {limit: null}));
      if (!mapShown() && asked === askedKey) request.limit = Math.min(most, Math.max(step, rows.length));
      let got = null, error = null;
      try { got = await data.table(request); } catch (caught) { error = caught; }
      if (!ctx.alive || mine !== seq) return;
      failed = error;
      answer = got;
      shown = own.columnsFor(request.rows, now.columns, info).length;
      rows = (got && got.data) || [];
      askedKey = asked;
      draw();
    }
    async function showMore() {
      const mine = ++seq, offset = rows.length;
      const got = await data.table(own.request(table(), info, data.base(), offset, Math.min(step, most - offset)));
      if (!ctx.alive || mine !== seq) return;
      const have = new Set(rows.map(row => row.key));
      const added = (got.data || []).filter(row => !have.has(row.key));
      rows = rows.concat(added);
      // The rows that were there stay, and with them what the engine said of them.
      answer = Object.assign({}, got, {data: rows, notes: [...new Set((answer.notes || []).concat(got.notes || []))]});
      failed = null;
      draw(added.length ? added[0].key : null);
    }
    /** The look changed (the map is shown, or the rows again): the head and the body follow, the engine is asked. */
    function refresh() {
      drawHead();
      if (mapShown()) drawMap();
      else if (mapCtx) {
        closeMap();
        RB.fill(bodySlot, RB.loading());
      }
      ask();
    }

    // ---------------------------------------------------------------- what the card hears

    let keptTable = JSON.stringify([data.settings.table, data.settings.screens]);
    let keptFilters = JSON.stringify(table().filters);
    ctx.offs.push(data.on(what => {
      if (!ctx.alive) return;
      if (what === "settings") {
        if (mapShown()) subEl.textContent = A.panes.map.sub();          // "No colour" changes the map's sentence
        const now = JSON.stringify([data.settings.table, data.settings.screens]);
        if (now === keptTable) return;              // a change of another part: the chart's options, the layout
        keptTable = now;
        drawHead();
        if (JSON.stringify(table().filters) !== keptFilters) {
          keptFilters = JSON.stringify(table().filters);
          drawFilters();
        }
        if (document.activeElement !== search && search.value !== (table().q || "")) search.value = table().q || "";
        else if (own.plain(search.value) !== search.value) search.value = own.plain(search.value);
        ask();
      } else if (what === "base") {
        ask();
      } else if (what === "rows") {
        names.clear();
        values.clear();
        ask();
      } else if (what === "sel") {
        mark();
        drawActions();
        nameLater();
        const entry = rowEls.find(found => found.tr.classList.contains("sel"));
        if (entry && document.activeElement !== entry.tr) D.reveal(entry.tr);
      } else if (what === "watch") {
        drawActions();
      } else if (what === "chart") {
        letters();
      }
    }));
    ctx.on(batch => {
      if (batch.some(ev => ev.type === "job_started" || ev.type === "job_finished")) drawNotes();
    });
    window.addEventListener("resize", fit);
    // The chart above grew or shrank: the room left is another. Not inside the observer's own call: a size
    // changed there is reported by the browser as an error.
    let fitting = 0;
    const watcher = typeof ResizeObserver === "function" ? new ResizeObserver(() => {
      cancelAnimationFrame(fitting);
      fitting = requestAnimationFrame(() => { if (ctx.alive) fit(); });
    }) : null;
    if (watcher) watcher.observe(ctx.main);
    ctx.offs.push(() => {
      window.removeEventListener("resize", fit);
      if (watcher) watcher.disconnect();
      cancelAnimationFrame(fitting);
      for (const timer of [selectTimer, searchTimer, nameTimer]) clearTimeout(timer);
      closeMap();
    });

    const running = RB.tasksRunning().find(task => task.kind === "frames");
    if (running) showTask(running.id);
    drawHead();
    drawFilters();
    drawActions();
    await ask();
  }

  A.panes.table = {title: W.title, mount};
})();
