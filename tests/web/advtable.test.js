// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advtable.js, the table "All runs and zones" of the Advanced screen: the question it builds from its state, the
// sorting after a click on a head, whether the table equals a filter set, the order of columns after Up and Down,
// and its words (the count, the last line of a long table, a change column's head, a filter's chip, a cell).
// The columns are the test's own; the example answers are held to shapes only.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain, example} = require("./load.js");

const FILES = ["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js", "advtable.js"];
const column = (id, type, level, unit, title) => (
  {id, title: title || id, unit: unit || null, type, level, group: "run", better: null});
/** A columns answer in small: what the engine says of its columns, and which it shows at first. */
const INFO = {
  columns: [
    column("created_utc", "time", "run", null, "Date"), column("runner", "text", "run", null, "Runner"),
    column("build_label", "text", "run"), column("label", "text", "run"), column("zones", "list", "run"),
    column("zone", "number", "zone"), column("pass", "number", "zone"), column("verdict", "text", "run"),
    column("warm_lap", "bool", "run"), column("fps", "number", "both", "fps", "Frame rate"),
    column("change_fps_pct", "number", "both", "%"), column("change_p50_pct", "number", "both", "%"),
    column("stutters", "number", "both"), column("frames", "number", "both"),
    column("vram_mb", "number", "both", "MB", "Video memory (game)"), column("spark_ms", "series", "both", "ms"),
    column("cond_display", "text", "run", null, "Display"),
  ],
  defaults: {runs: ["created_utc", "runner", "zones", "fps", "change_fps_pct"],
             zones: ["created_utc", "runner", "zone", "fps", "change_fps_pct"]},
  limits: {rows: 1000, default_rows: 200, filters: 30, sort: 3},
};
const byId = id => INFO.columns.find(found => found.id === id);
const TABLE = () => ({rows: "runs", columns: [], sort: [], filters: [], q: ""});
const BEFORE = {kind: "build_before"};

function page() {
  const RB = load(FILES);
  return {RB, own: RB.adv.table};
}

test("the pane is registered, with the card's title", () => {
  const {RB} = page();
  assert.strictEqual(RB.adv.panes.table.title, "All runs and zones");
  assert.strictEqual(typeof RB.adv.panes.table.mount, "function");
});

test("the question is built from the table's state", () => {
  const {own} = page();
  // The first state: the engine's usual columns for run rows, the first 200 rows, the base. The count of frames is
  // asked beside the shown columns (the next test).
  assert.deepStrictEqual(plain(own.request(TABLE(), INFO, BEFORE, 0, 200)),
    {rows: "runs", columns: INFO.defaults.runs.concat("frames"), offset: 0, limit: 200, base: BEFORE});
  // Zone rows: a run's zones become the zone; without kept columns the usual ones of zone rows.
  assert.deepStrictEqual(plain(own.request(Object.assign(TABLE(), {rows: "zones"}), INFO, BEFORE, 0, 200)).columns,
    INFO.defaults.zones.concat("frames"));
  const kept = Object.assign(TABLE(), {columns: ["runner", "zones", "pass", "fps", "price", "runner"]});
  // A column only a zone has is left out of a question for run rows; an id the engine does not know and a
  // second mention are dropped.
  assert.deepStrictEqual(plain(own.request(kept, INFO, BEFORE, 0, 200)).columns, ["runner", "zones", "fps", "frames"]);
  assert.deepStrictEqual(plain(own.request(Object.assign(kept, {rows: "zones"}), INFO, BEFORE, 0, 200)).columns,
    ["runner", "zone", "pass", "fps", "frames"]);
  // Filters, the search text, the sorting, the place and the base.
  const filters = [{key: "stutters", op: "ge", value: 1}, {key: "runner", op: "in", value: ["alder", "birch"]}];
  const full = {rows: "zones", columns: ["runner", "fps"], filters, q: "  v1.1 ",
                sort: [{key: "zones", dir: "asc"}, {key: "fps", dir: "desc"}]};
  const base = {kind: "run", id: "20261201T100000Z-alder-a"};
  const request = own.request(full, INFO, base, 400, 200);
  assert.deepStrictEqual(plain(request), {
    rows: "zones", columns: ["runner", "fps", "frames"], offset: 400, limit: 200, base, filters, q: "v1.1",
    sort: [{key: "zone", dir: "asc"}, {key: "fps", dir: "desc"}]});
  // The question is the table's own copy: changing it does not change the settings.
  request.filters[0].value = 99;
  assert.strictEqual(filters[0].value, 1);
  // Nothing that is as at first is sent, and the pane never says `fresh` itself.
  assert.deepStrictEqual(Object.keys(plain(own.request(TABLE(), INFO, BEFORE, 0, 200))).sort(),
    ["base", "columns", "limit", "offset", "rows"]);
});

test("what tells why a \"-\" stands in a column is asked with it, after the shown columns", () => {
  const {own} = page();
  const info = example("columns").answer;
  const asked = (columns, rows) => plain(own.request(Object.assign(TABLE(), {columns, rows: rows || "runs"}), info,
    BEFORE, 0, 200)).columns;
  // Whether the run has results at all: the page said so of runs that have some, or did not know it.
  assert.deepStrictEqual(asked(["runner", "worst_ms"]), ["runner", "worst_ms", "fps", "p50_ms", "frames"]);
  // Whether the game reported no hitch, or nothing at all.
  assert.deepStrictEqual(asked(["fps", "hitch_longest_ms"]),
    ["fps", "hitch_longest_ms", "p50_ms", "frames", "hitch_lines"]);
  assert.deepStrictEqual(asked(["stutter_longest_ms", "repeat"], "zones").slice(2),
    ["fps", "p50_ms", "frames", "stutters", "job"]);
  // Nothing twice, and never more columns than the engine has.
  const every = info.columns.map(column => column.id);
  assert.deepStrictEqual(asked(every, "zones").sort(), every.filter(id => id !== "zones").sort());
});

test("the first question after the tab is shown carries fresh, the table's own question does not", async () => {
  const {RB, own} = page();
  const bodies = [];
  RB.api = {post: async (path, body) => {
    bodies.push([path, plain(body)]);
    return {index: {building: false}, data: []};
  }};
  RB.subscribe = () => () => {};
  const request = own.request(TABLE(), INFO, BEFORE, 0, 200);
  RB.adv.data.shown();
  await RB.adv.data.table(request);
  await RB.adv.data.table(request);
  assert.strictEqual(bodies[0][0], "/api/advanced/table");
  assert.strictEqual(bodies[0][1].fresh, true);
  assert.ok(!("fresh" in bodies[1][1]));
  assert.ok(!("fresh" in request));
  const but = body => Object.assign({}, body, {fresh: undefined});
  assert.deepStrictEqual(but(bodies[0][1]), but(bodies[1][1]));
});

test("the usual columns of the engine's example can all be asked for", () => {
  const {own} = page();
  const info = example("columns").answer;
  for (const rows of ["runs", "zones"]) {
    assert.deepStrictEqual(plain(own.columnsFor(rows, [], info)), info.defaults[rows], rows);
    assert.ok(own.columnsFor(rows, [], info).length > 0, rows);
  }
  // A kept list reads the same for both kinds of row, but for the one column that is the zones or the zone.
  const kept = info.defaults.runs;
  assert.deepStrictEqual(plain(own.listOf("zones", kept, info)), kept.map(id => id === "zones" ? "zone" : id));
});

test("a click on a head sorts, a second one turns it round, Shift adds a key", () => {
  const {own} = page();
  const fps = byId("fps"), runner = byId("runner"), date = byId("created_utc"), stutters = byId("stutters");
  // Numbers and dates from the largest down, text from A to Z.
  assert.deepStrictEqual(plain(own.sortAfter([], fps, false)), [{key: "fps", dir: "desc"}]);
  assert.deepStrictEqual(plain(own.sortAfter([], runner, false)), [{key: "runner", dir: "asc"}]);
  assert.deepStrictEqual(plain(own.sortAfter([{key: "fps", dir: "desc"}], fps, false)), [{key: "fps", dir: "asc"}]);
  assert.deepStrictEqual(plain(own.sortAfter([{key: "fps", dir: "asc"}], fps, false)), [{key: "fps", dir: "desc"}]);
  // No kept sorting is the newest first: a click on the date turns that round.
  assert.deepStrictEqual(plain(own.sortOf({sort: []})), [{key: "created_utc", dir: "desc"}]);
  assert.deepStrictEqual(plain(own.sortAfter([], date, false)), [{key: "created_utc", dir: "asc"}]);
  // A plain click on another column sorts by that one alone.
  assert.deepStrictEqual(plain(own.sortAfter([{key: "fps", dir: "asc"}, {key: "runner", dir: "asc"}], runner, false)),
    [{key: "runner", dir: "asc"}]);
  // Shift: one key more, three at most; a column that is a key already turns round where it is.
  const two = own.sortAfter([{key: "fps", dir: "desc"}], runner, true);
  assert.deepStrictEqual(plain(two), [{key: "fps", dir: "desc"}, {key: "runner", dir: "asc"}]);
  assert.deepStrictEqual(plain(own.sortAfter(two, fps, true)),
    [{key: "fps", dir: "asc"}, {key: "runner", dir: "asc"}]);
  const three = own.sortAfter(two, stutters, true);
  assert.strictEqual(three.length, 3);
  assert.deepStrictEqual(plain(own.sortAfter(three, date, true)).map(entry => entry.key),
    ["fps", "runner", "created_utc"]);
  assert.deepStrictEqual(plain(own.sortAfter([], fps, true)),
    [{key: "created_utc", dir: "desc"}, {key: "fps", dir: "desc"}]);
  // The zones of a run and the zone of a zone row are one column.
  assert.deepStrictEqual(plain(own.sortAfter([{key: "zones", dir: "asc"}], byId("zone"), false)),
    [{key: "zone", dir: "desc"}]);
});

test("whether the table equals the chosen filter set", () => {
  const {RB, own} = page();
  const sets = RB.adv.SETS;
  const named = name => sets.find(set => set.name === name);
  // At first the table is the set "All runs"; with zone rows it is "All zones".
  assert.strictEqual(own.sameAsSet(TABLE(), named("All runs"), INFO), true);
  assert.strictEqual(own.sameAsSet(TABLE(), named("All zones"), INFO), false);
  assert.strictEqual(own.sameAsSet(Object.assign(TABLE(), {rows: "zones"}), named("All zones"), INFO), true);
  // The usual columns written out, and the first sorting written out, are still the set.
  const written = Object.assign(TABLE(), {columns: INFO.defaults.runs.slice(),
                                          sort: [{key: "created_utc", dir: "desc"}]});
  assert.strictEqual(own.sameAsSet(written, named("All runs"), INFO), true);
  // Another order of the columns, a filter, a search text or another sorting is not.
  assert.strictEqual(own.sameAsSet(Object.assign(TABLE(), {columns: INFO.defaults.runs.slice().reverse()}),
    named("All runs"), INFO), false);
  assert.strictEqual(own.sameAsSet(Object.assign(TABLE(), {q: "alder"}), named("All runs"), INFO), false);
  assert.strictEqual(own.sameAsSet(Object.assign(TABLE(), {sort: [{key: "fps", dir: "desc"}]}),
    named("All runs"), INFO), false);
  const stutters = named("Stutters first");
  const asSet = {rows: stutters.rows, columns: [], sort: plain(stutters.sort), filters: plain(stutters.filters), q: ""};
  assert.strictEqual(own.sameAsSet(asSet, stutters, INFO), true);
  asSet.filters[0].value = 2;
  assert.strictEqual(own.sameAsSet(asSet, stutters, INFO), false);

  // What the select shows. A set the table equals is shown as it is, whichever was chosen last.
  const mine = {name: "Alder, newest builds", rows: "runs", columns: ["runner", "fps"], sort: [],
                filters: [{key: "runner", op: "in", value: ["alder"]}], q: ""};
  const first = own.chosenSet(TABLE(), [mine], null, INFO);
  assert.deepStrictEqual([first.name, first.changed, first.mine], ["All runs", false, false]);
  const zones = own.chosenSet(Object.assign(TABLE(), {rows: "zones"}), [mine], first.id, INFO);
  assert.deepStrictEqual([zones.name, zones.changed], ["All zones", false]);
  const own1 = own.chosenSet(plain(mine), [mine], first.id, INFO);
  assert.deepStrictEqual([own1.name, own1.changed, own1.mine, own1.id], [mine.name, false, true, "own:" + mine.name]);
  // The table was changed: the set chosen last is named, and said to be changed.
  const changed = own.chosenSet(Object.assign(plain(mine), {q: "v1.1"}), [mine], own1.id, INFO);
  assert.deepStrictEqual([changed.name, changed.changed, changed.mine], [mine.name, true, true]);
  // Nothing was chosen (a new session) and no set is equal: the plain set of the same kind of row, changed.
  const fresh = own.chosenSet({rows: "zones", columns: [], sort: [], filters: [], q: "birch"}, [mine], null, INFO);
  assert.deepStrictEqual([fresh.name, fresh.changed], ["All zones", true]);
  // The set chosen last was deleted meanwhile.
  const gone = own.chosenSet(Object.assign(TABLE(), {q: "x"}), [], "own:" + mine.name, INFO);
  assert.deepStrictEqual([gone.name, gone.changed, gone.mine], ["All runs", true, false]);
  // The sets of rbench come first, then the user's own.
  assert.deepStrictEqual(plain(own.setsOf([mine]).map(entry => entry.set.name)),
    plain(sets.map(set => set.name)).concat([mine.name]));
  assert.strictEqual(sets.find(set => set.title).title, own.chosenSet(
    {rows: "runs", columns: [], sort: [{key: "change_fps_pct", dir: "asc"}],
     filters: [{key: "change_word", op: "is", value: "slower"}], q: ""}, [], null, INFO).title);
});

test("saving a filter set: what its name may be", () => {
  const {own} = page();
  const screens = [{name: "Alder, newest builds"}, {name: "Rough zones"}];
  assert.deepStrictEqual(plain(own.saveState("", screens)), {can: false, label: "Save", note: null, at: -1});
  assert.deepStrictEqual(plain(own.saveState("  Birch   only ", screens)),
    {can: true, label: "Save", note: null, at: -1});
  assert.strictEqual(own.tidyName("  Birch   only "), "Birch only");
  const again = own.saveState("alder,  NEWEST builds", screens);
  assert.deepStrictEqual([again.can, again.label, again.at], [true, "Replace", 0]);
  assert.strictEqual(again.note, "A filter set with this name exists. Saving replaces it.");
  const taken = own.saveState("all runs", screens);
  assert.deepStrictEqual([taken.can, taken.label], [false, "Save"]);
  assert.strictEqual(taken.note, "This name belongs to a filter set of rbench. Choose another.");
  const many = Array.from({length: 30}, (_unused, n) => ({name: "set " + n}));
  const full = own.saveState("one more", many);
  assert.strictEqual(full.can, false);
  assert.strictEqual(full.note, "30 filter sets are kept, which is the most. Delete one first.");
  assert.strictEqual(own.saveState("SET 7", many).label, "Replace");          // replacing needs no room
  assert.strictEqual(own.saveState("x".repeat(61), screens).can, false);
  assert.strictEqual(own.saveState("x".repeat(60), screens).can, true);
});

test("the order of columns after Up and Down", () => {
  const {own} = page();
  const list = ["created_utc", "runner", "fps", "stutters"];
  assert.deepStrictEqual(plain(own.moved(list, "fps", -1)), ["created_utc", "fps", "runner", "stutters"]);
  assert.deepStrictEqual(plain(own.moved(list, "fps", 1)), ["created_utc", "runner", "stutters", "fps"]);
  assert.deepStrictEqual(plain(own.moved(own.moved(list, "stutters", -1), "stutters", -1)),
    ["created_utc", "stutters", "runner", "fps"]);
  // The first cannot go up, the last cannot go down, and a column that is not shown moves nothing.
  assert.deepStrictEqual(plain(own.moved(list, "created_utc", -1)), list);
  assert.deepStrictEqual(plain(own.moved(list, "stutters", 1)), list);
  assert.deepStrictEqual(plain(own.moved(list, "label", 1)), list);
  assert.deepStrictEqual(list, ["created_utc", "runner", "fps", "stutters"], "the list handed in stays as it was");
});

test("the count's words", () => {
  const {own} = page();
  const answer = (rows, matched, total, index) => ({rows, matched, total, index: index || {building: false}});
  assert.strictEqual(own.countWords(answer("runs", 35, 35)), "35 runs");
  assert.strictEqual(own.countWords(answer("zones", 86, 86)), "86 zones");
  assert.strictEqual(own.countWords(answer("zones", 12, 86)), "12 of 86 zones");
  assert.strictEqual(own.countWords(answer("runs", 0, 35)), "0 of 35 runs");
  assert.strictEqual(own.countWords(answer("runs", 1, 1)), "1 run");
  assert.strictEqual(own.countWords(answer("zones", 4800, 24000)), "4,800 of 24,000 zones");
  // While the engine still reads the runs folder, the count says how far it is.
  assert.strictEqual(own.countWords(answer("runs", 1200, 1200, {building: true, read: 1200, runs: 5000})),
    "Reading runs: 1,200 of 5,000");
});

test("the last line of a table that does not show every row", () => {
  const {own} = page();
  assert.strictEqual(own.moreWords(35, 35), null);
  assert.deepStrictEqual(plain(own.moreWords(200, 1250)), {text: "200 of 1,250 rows are shown.", more: 200});
  assert.deepStrictEqual(plain(own.moreWords(200, 250)), {text: "200 of 250 rows are shown.", more: 50});
  assert.deepStrictEqual(plain(own.moreWords(800, 24000)), {text: "800 of 24,000 rows are shown.", more: 200});
  assert.deepStrictEqual(plain(own.moreWords(1000, 24000)),
    {text: "1,000 of 24,000 rows are shown. Narrow the filters to see the others.", more: 0});
  assert.strictEqual(own.moreWords(1000, 1000), null);
});

test("the change column's head says what the base is", () => {
  const {RB, own} = page();
  const change = byId("change_fps_pct");
  assert.strictEqual(own.headFor(change, {kind: "build_before"}), "vs build\nbefore (%)");
  assert.strictEqual(own.headFor(change, null), "vs build\nbefore (%)");           // no kept base is the build before
  assert.strictEqual(own.headFor(change, {kind: "previous"}), "vs run\nbefore (%)");
  assert.strictEqual(own.headFor(change, {kind: "run", id: "20261201T100000Z-alder-a"}), "vs base (%)");
  assert.strictEqual(own.headFor(change, {kind: "build", runner: "alder", build: "rel-v1.0.0-0a0a0a0a"}),
    "vs base (%)");
  assert.deepStrictEqual(plain(RB.adv.headLines(own.headFor(change, {kind: "previous"}))), ["vs run", "before (%)"]);
  // Every other column keeps its own head.
  assert.strictEqual(own.headFor(byId("fps"), {kind: "previous"}), RB.adv.HEADS.fps.head);
  assert.strictEqual(own.headFor(byId("cond_display"), null), "Display");
});

test("a filter in the page's units and in the engine's", () => {
  const {own} = page();
  const vram = byId("vram_mb"), date = byId("created_utc"), verdict = byId("verdict"), zones = byId("zones");
  // Memory is typed and shown in GB and asked in MB.
  assert.deepStrictEqual(plain(own.kept({key: "vram_mb", op: "ge", value: "8"}, vram)),
    {key: "vram_mb", op: "ge", value: 8192});
  assert.deepStrictEqual(plain(own.kept({key: "vram_mb", op: "between", value: ["7.5", "9"]}, vram)).value,
    [7680, 9216]);
  assert.deepStrictEqual(plain(own.shown({key: "vram_mb", op: "between", value: [7680, 9216]}, vram)).value,
    [7.5, 9]);
  assert.strictEqual(own.filterWords({key: "vram_mb", op: "ge", value: 8192}, vram),
    "Video memory (GB) is at least 8");
  // A number stays a number, whatever the field handed over.
  assert.deepStrictEqual(plain(own.kept({key: "stutters", op: "ge", value: "4"}, byId("stutters"))),
    {key: "stutters", op: "ge", value: 4});
  assert.strictEqual(own.filterWords({key: "stutters", op: "ge", value: 1}, byId("stutters")),
    "Stutters is at least 1");
  // A day is kept as the day, whatever the field handed over.
  assert.strictEqual(own.kept({key: "created_utc", op: "ge", value: "2026-12-01"}, date).value, "2026-12-01");
  assert.strictEqual(own.kept({key: "created_utc", op: "le", value: "2026-12-01"}, date).value, "2026-12-01");
  assert.strictEqual(own.kept({key: "created_utc", op: "le", value: "2026-12-01T10:00:00Z"}, date).value, "2026-12-01");
  const days = {key: "created_utc", op: "between", value: ["2026-12-01", "2026-12-03"]};
  assert.deepStrictEqual(plain(own.kept(days, date).value), ["2026-12-01", "2026-12-03"]);
  const until = {key: "created_utc", op: "le", value: "2026-12-01"};
  assert.strictEqual(own.shown(until, date).value, "2026-12-01");
  assert.strictEqual(own.filterWords(until, date), "Date is until 2026-12-01");
  // What was kept comes back into the editor as it was typed, and out of it as it was kept.
  const between = {key: "created_utc", op: "between", value: ["2026-12-01", "2026-12-03"]};
  for (const [filter, of] of [[until, date], [{key: "vram_mb", op: "ge", value: 7782.4}, vram], [between, date]]) {
    assert.deepStrictEqual(plain(own.kept(own.shown(filter, of), of)), filter);
  }
  // Text of few values, a list, yes or no, and a condition without a value.
  const valid = {key: "verdict", op: "in", value: ["valid", "valid_with_warnings"]};
  assert.deepStrictEqual(plain(own.kept(valid, verdict)).value, ["valid", "valid_with_warnings"]);
  assert.strictEqual(own.filterWords(valid, verdict), "Verdict is valid or valid with warnings");
  assert.strictEqual(own.kept({key: "zones", op: "has", value: "3"}, zones).value, 3);
  assert.strictEqual(own.kept({key: "warm_lap", op: "is", value: false}, byId("warm_lap")).value, false);
  assert.strictEqual(own.kept({key: "warm_lap", op: "is", value: "yes"}, byId("warm_lap")).value, true);
  assert.strictEqual(own.kept({key: "label", op: "contains", value: " night "}, byId("label")).value, "night");
  assert.deepStrictEqual(plain(own.kept({key: "fps", op: "unknown", value: "12"}, byId("fps"))),
    {key: "fps", op: "unknown", value: null});
});

test("a day of a filter is the PC's own day, from its first second to its last, asked in UTC as the engine has it",
  () => {
    const {own} = page();
    const asked = (op, value) => plain(own.asked({key: "created_utc", op, value}, byId("created_utc"))).value;
    assert.strictEqual(asked("ge", "2026-12-01"), "2026-11-30T23:00:00");
    assert.strictEqual(asked("le", "2026-12-01"), "2026-12-01T22:59:59");
    assert.deepStrictEqual(asked("between", ["2026-07-01", "2026-07-03"]),
      ["2026-06-30T22:00:00", "2026-07-03T21:59:59"]);
    // The clocks change: a day of 23 hours and one of 25.
    assert.deepStrictEqual(asked("between", ["2026-03-29", "2026-03-29"]),
      ["2026-03-28T23:00:00", "2026-03-29T21:59:59"]);
    assert.deepStrictEqual(asked("between", ["2026-10-25", "2026-10-25"]),
      ["2026-10-24T22:00:00", "2026-10-25T22:59:59"]);
    // The table and the filter say the same day of a run: the engine cuts its stamp to the length it is asked with.
    const inDay = (stamp, day) => stamp.slice(0, 19) >= asked("ge", day) && stamp.slice(0, 19) <= asked("le", day);
    for (const [stamp, day] of [["2026-11-30T22:59:59Z", "2026-11-30"], ["2026-11-30T23:00:00Z", "2026-12-01"],
                                ["2026-12-01T22:59:59Z", "2026-12-01"], ["2026-12-01T23:00:00Z", "2026-12-02"]]) {
      assert.ok(own.cellWords(byId("created_utc"), stamp).startsWith(day), stamp);
      for (const other of ["2026-11-30", "2026-12-01", "2026-12-02"]) {
        assert.strictEqual(inDay(stamp, other), other === day, `${stamp} on ${other}`);
      }
    }
    // A file changed by hand: the day is what the chip says, and what is no day is asked as it is.
    assert.strictEqual(asked("le", "2026-12-01T10:00:00Z"), "2026-12-01T22:59:59");
    assert.strictEqual(asked("ge", "winter"), "winter");
    assert.strictEqual(asked("known", null), null);
    // West of UTC the last day of all ends in the year 10000, which would come before every run's stamp as a text.
    const zone = process.env.TZ;
    process.env.TZ = "America/New_York";
    try {
      assert.deepStrictEqual([asked("le", "9999-12-30"), asked("le", "9999-12-31")],
        ["9999-12-31T04:59:59", "9999-12-31"]);
    } finally {
      process.env.TZ = zone;
    }
  });

test("is exactly finds the figure the table shows", () => {
  const {own} = page();
  const asked = (key, value) => plain(own.asked({key, op: "eq", value}, byId(key)));
  // The table shows 65.18 fps for 65.18297...: asked as "eq 65.18" the engine found no row.
  assert.deepStrictEqual(asked("fps", 65.18), {key: "fps", op: "between", value: [65.175, 65.185]});
  const fps = asked("fps", 65.18).value;
  assert.ok(fps[0] <= 65.18297867810094 && 65.18297867810094 <= fps[1]);
  // Memory is typed in GB with one decimal and compared in MB.
  assert.deepStrictEqual(asked("vram_mb", own.kept({key: "vram_mb", op: "eq", value: "7.6"}, byId("vram_mb")).value),
    {key: "vram_mb", op: "between", value: [7731.2, 7833.6]});
  // A whole number shown as a whole number: half to both sides holds that number alone.
  assert.deepStrictEqual(asked("stutters", 8), {key: "stutters", op: "between", value: [7.5, 8.5]});
  // More decimals typed than shown: the span is as fine as what was typed.
  assert.deepStrictEqual(asked("fps", 65.183), {key: "fps", op: "between", value: [65.1825, 65.1835]});
  assert.deepStrictEqual(asked("stutters", 8.5), {key: "stutters", op: "between", value: [8.45, 8.55]});
  // Every other condition, and "is" on text, goes to the engine as it is kept.
  for (const filter of [{key: "fps", op: "ge", value: 65.18}, {key: "fps", op: "between", value: [60, 70]},
                        {key: "fps", op: "unknown", value: null}, {key: "label", op: "is", value: "65.18"},
                        {key: "price", op: "eq", value: 3}]) {
    assert.deepStrictEqual(plain(own.asked(filter, byId(filter.key))), filter);
  }
  // The settings keep what the user chose: the chip still reads "is exactly 65.18", only the question differs.
  const table = Object.assign(TABLE(), {filters: [{key: "fps", op: "eq", value: 65.18}]});
  assert.deepStrictEqual(plain(own.request(table, INFO, BEFORE, 0, 200)).filters,
    [{key: "fps", op: "between", value: [65.175, 65.185]}]);
  assert.deepStrictEqual(table.filters, [{key: "fps", op: "eq", value: 65.18}]);
  assert.strictEqual(own.filterWords(table.filters[0], byId("fps")), "Frame rate (fps) is exactly 65.18");
});

test("a pasted text with tabs or line breaks is plain text before it is searched for and kept", () => {
  const {own} = page();
  // Two cells copied from the page's own table: the settings' file refuses a control character, and with it
  // every later change of the page.
  assert.strictEqual(own.plain("birch\tfake build\t"), "birch fake build ");
  assert.strictEqual(own.plain("a\r\nb\u0000c\u007fd"), "a b c d");
  assert.strictEqual(own.plain("night flight"), "night flight");
  assert.deepStrictEqual([own.plain(null), own.plain(undefined), own.plain(7)], ["", "", "7"]);
  const table = Object.assign(TABLE(), {q: "birch\tfake build\t"});
  assert.strictEqual(own.request(table, INFO, BEFORE, 0, 200).q, "birch fake build");
  assert.strictEqual(own.request(Object.assign(TABLE(), {q: "\t \n"}), INFO, BEFORE, 0, 200).q, undefined);
  assert.strictEqual(own.kept({key: "label", op: "contains", value: "night\tflight\n"}, byId("label")).value,
    "night flight");
});

test("a cell's words", () => {
  const {own} = page();
  assert.strictEqual(own.cellWords(byId("fps"), 65.63442), "65.63");
  assert.strictEqual(own.cellWords(byId("frames"), 7851), "7,851");
  assert.strictEqual(own.cellWords(byId("stutters"), 0), "0");
  assert.strictEqual(own.cellWords(byId("vram_mb"), 7782.4), "7.6");              // MB, shown in GB
  assert.strictEqual(own.cellWords(byId("warm_lap"), true), "yes");
  assert.strictEqual(own.cellWords(byId("warm_lap"), false), "no");
  assert.strictEqual(own.cellWords(byId("created_utc"), "2026-12-05T18:30:00Z"), "2026-12-05 19:30");
  assert.strictEqual(own.cellWords(byId("zones"), [1, 2, 3, 4, 5, 6]), "1-6");
  assert.strictEqual(own.cellWords(byId("label"), "night flight"), "night flight");
  // What the engine does not know is a dash, whatever the column.
  for (const nothing of [null, undefined, "", []]) assert.strictEqual(own.cellWords(byId("fps"), nothing), "-");
  // A column's full name, for the chooser and the filter editor: memory is shown in GB.
  assert.strictEqual(own.fullName(byId("fps")), "Frame rate (fps)");
  assert.strictEqual(own.fullName(byId("vram_mb")), "Video memory (game, GB)");
  assert.strictEqual(own.fullName(byId("created_utc")), "Date");
});

test("what a cell without a figure says, from the answer the row stands in", () => {
  const {own} = page();
  const columns = ["fps", "p50_ms", "stutters", "shader_reports", "change_p50_pct", "change_word"].map(id => ({id}));
  const row = {run: "r", zone: null, pass: null, runner: "alder", status: "complete", verdict: "invalid", mode: "route",
               frames_state: "not_read", problem: null, cells: [null, null, null, null, null, null],
               change: {fps_pct: null, word: null, why: ["There is nothing to set this row against."], against: null}};
  const info = {frames_states: {ready: "", not_read: "Not read yet."}};
  const about = own.about({index: {building: false}, notes: []}, info);
  const none = "This run has no results, so this is not known.";
  for (const {id} of columns) assert.strictEqual(own.missing(id, row, columns, about), none, id);
  // A run that has results: every column its own reason.
  const flown = Object.assign({}, row, {verdict: "valid", cells: [60.1, 16.4, null, null, null, null]});
  const said = (id, answer) => own.missing(id, flown, columns, answer ? own.about(answer, info) : about);
  assert.strictEqual(said("stutters"), "Not read yet.");
  assert.strictEqual(said("shader_reports"), "rbench has no report of the game from the measured lap.");
  for (const id of ["change_p50_pct", "change_word"]) {
    assert.strictEqual(said(id), "There is nothing to set this row against.", id);
    assert.strictEqual(said(id, {index: {building: true}}),
      "rbench is still reading the runs: what this stands against may come.", id);
  }
  // The engine left some logs for later: which run's, only its note above the table knows.
  assert.strictEqual(said("shader_reports", {notes: [
    "rbench reads the game's log of some of these runs when no benchmark or game runs any more."]}), null);
});

test("which row is the selected one, and when reading frames is offered", () => {
  const {own} = page();
  const run = "20261201T102000Z-alder-a";
  assert.strictEqual(own.selected({run, zone: null}, {run, zone: 2}), true);        // a run's row
  assert.strictEqual(own.selected({run, zone: 2}, {run, zone: 2}), true);
  assert.strictEqual(own.selected({run, zone: 1}, {run, zone: 2}), false);
  assert.strictEqual(own.selected({run, zone: 1}, {run, zone: null}), true);        // the zone is not chosen yet
  assert.strictEqual(own.selected({run: "20261201T100000Z-alder-a", zone: 2}, {run, zone: 2}), false);
  assert.strictEqual(own.selected({run, zone: 2}, null), false);

  const answer = (columns, states, toRead) => ({columns: columns.map(byId), index: {frames_to_read: toRead},
                                                data: states.map(state => ({frames_state: state}))});
  assert.strictEqual(own.needsFrames(answer(["fps", "stutters"], ["ready", "not_read"], 5)), true);
  assert.strictEqual(own.needsFrames(answer(["fps", "spark_ms"], ["not_read"], 1)), true);
  assert.strictEqual(own.needsFrames(answer(["fps"], ["not_read"], 5)), false, "no figure that needs frames is shown");
  assert.strictEqual(own.needsFrames(answer(["stutters"], ["ready", "none", "live"], 5)), false, "no row lacks them");
  assert.strictEqual(own.needsFrames(answer(["stutters"], ["not_read"], 0)), false);
  assert.strictEqual(own.needsFrames(null), false);
});
