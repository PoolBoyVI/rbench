// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advextra.js: "Watched runs", "Newest runs" and the map of the Advanced screen. What is tested is where a row
// goes: the questions the three parts ask, which zone's tiny line a watched run gets, the one scale of all tiny
// lines, a watched run that is gone, the map's cells and where its arrow keys lead. The rows are constructed
// here; of an example answer only the shape is read.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain, example} = require("./load.js");

const RB = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js", "advextra.js"]);
const X = RB.adv.extra;
const A1 = "20261201T100000Z-alder-a", A2 = "20261201T102000Z-alder-a", B1 = "20261201T105000Z-birch-a";
const S1 = "20261201T111000Z-spruce-a";

const column = id => ({id, title: id, unit: null, type: "text", level: "both", group: "run", better: null});
/** A table answer as the engine gives it: rows are [run, zone, cells, change]. */
const answer = (ids, rows, more) => Object.assign({
  schema: "rbench-advanced-table-1", rows: "runs", total: rows.length, matched: rows.length, offset: 0,
  limit: 200, columns: ids.map(column), base: null, notes: [],
  index: {runs: rows.length, read: rows.length, building: false, frames_read: 0, frames_to_read: 0, problem: null},
  data: rows.map(([run, zone, cells, change]) => ({
    key: zone === null ? run : run + "#" + zone, run, zone, pass: zone, runner: run.split("-")[1],
    verdict: "valid", status: "complete", frames_state: "ready", problem: null, cells,
    change: change === undefined ? undefined : change}))}, more || {});
const change = (pct, word, why) => ({fps_pct: pct, p50_pct: pct === null ? null : -pct, low_pct: pct, word,
                                     marked: !!(why && word), why: why ? [why] : [], against: null});
const DIFFER = "Compare would not rank these two together. They differ in: preset.";

test("the three parts are registered, each with its title", () => {
  const panes = RB.adv.panes;
  assert.deepStrictEqual(Object.keys(panes).sort(), ["map", "tape", "watch"]);
  assert.deepStrictEqual([panes.watch.title, panes.tape.title, panes.map.title],
                         ["Watched runs", "Newest runs", "Map"]);
  for (const id of ["watch", "tape", "map"]) assert.strictEqual(typeof panes[id].mount, "function", id);
  assert.match(panes.map.sub(), /^Zones against runs: each cell is the change of the zone's frame rate /);
});

test("the rows of a table answer, each cell under its column's id", () => {
  const rows = plain(X.rowsOf(answer(["runner", "zone", "fps"], [[A1, 2, ["alder", 2, 57.5], change(1.5, "faster")],
                                                                [B1, null, ["birch", null, 46.25]]])));
  assert.deepStrictEqual(rows[0], {run: A1, zone: 2, runner: "alder", verdict: "valid", status: "complete",
                                   frames_state: "ready", problem: null, change: change(1.5, "faster"), mode: null,
                                   scene: null,
                                   cell: {runner: "alder", zone: 2, fps: 57.5}});
  assert.strictEqual(rows[1].zone, null);
  assert.strictEqual(rows[1].change, null, "a question without a base brings no change");
  assert.deepStrictEqual(plain(X.rowsOf(null)), []);
  // The engine's own answer has this shape: every row gets every column of the answer.
  const real = example("table-base").answer;
  const read = plain(X.rowsOf(real));
  assert.strictEqual(read.length, real.data.length);
  for (const row of read) {
    assert.deepStrictEqual(Object.keys(row.cell), real.columns.map(entry => entry.id));
    assert.strictEqual(typeof row.run, "string");
  }
});

test("a build's label in few words", () => {
  assert.strictEqual(X.version("alder", "v1.1.0 (release, exe 1a1a1a1a)"), "v1.1.0");
  assert.strictEqual(X.version("alder", "alder v1.1.0 (release, exe 1a1a1a1a)"), "v1.1.0");
  assert.strictEqual(X.version("alder", "fake build"), "fake build");
  assert.strictEqual(X.version("alder", null), "");
});

test("the questions of the watched runs: their rows against the base, and every zone's tiny line", () => {
  const base = {kind: "build_before"};
  assert.deepStrictEqual(plain(X.watchRequest([A1, B1], base)), {
    rows: "runs", runs: [A1, B1], columns: ["created_utc", "runner", "build_label", "fps", "p50_ms"], base,
    limit: 50});
  assert.deepStrictEqual(plain(X.sparkRequest([A1, B1], 6)), {
    rows: "zones", runs: [A1, B1], columns: ["zone", "spark_ms"], limit: 12});
  // The settings' file takes 50 watched runs; the engine is never asked for more.
  const many = Array.from({length: 60}, (_, n) => "run-" + n);
  assert.strictEqual(X.watchRequest(many, base).runs.length, 50);
  assert.deepStrictEqual([X.sparkRequest(many, 6).runs.length, X.sparkRequest(many, 6).limit], [50, 300]);
  assert.strictEqual(X.sparkRequest(many, 40).limit, 1000, "one answer holds 1,000 rows at most");
});

test("each watched run's zone row, and the one span of all tiny lines", () => {
  const rows = X.rowsOf(answer(["zone", "spark_ms"], [
    [A1, 1, [1, [16.0, 16.5, 16.2]]], [A1, 2, [2, [18.0, 19.0, 18.5]]],
    [B1, 3, [3, [21.0, null, 22.5]]], [B1, 1, [1, [20.0, 20.2, 20.1]]],
    [S1, 4, [4, null]]]));
  // The zone the chart shows where the run flew it; else the run's lowest zone.
  assert.deepStrictEqual(plain(X.sparkRows(rows, 2)), {
    [A1]: {zone: 2, spark_ms: [18.0, 19.0, 18.5]}, [B1]: {zone: 1, spark_ms: [20.0, 20.2, 20.1]},
    [S1]: {zone: 4, spark_ms: []}});
  assert.deepStrictEqual(plain(X.sparkRows(rows, 3))[B1], {zone: 3, spark_ms: [21.0, null, 22.5]});
  // No zone chosen yet: every run's lowest zone.
  assert.deepStrictEqual(Object.values(plain(X.sparkRows(rows, null))).map(row => row.zone), [1, 1, 4]);
  // One scale for every line of the list: the largest (highest minus lowest), a missing value left out.
  assert.strictEqual(X.sparkSpan([[18.0, 19.0, 18.5], [21.0, null, 22.5], []]), 1.5);
  assert.strictEqual(X.sparkSpan([[16.0], [], [null, null]]), 0);
  assert.strictEqual(X.sparkSpan([]), 0);
});

test("the rows of Watched runs: the run watched last first, and a watched run that is gone", () => {
  const runs = X.rowsOf(answer(["created_utc", "fps"], [[A1, null, ["2026-12-01T10:00:00Z", 57.5]],
                                                       [B1, null, ["2026-12-01T10:50:00Z", 46.25]]]));
  const picked = {[A1]: {zone: 2, spark_ms: [18.0, 19.0]}};
  const rows = plain(X.watchRows([A1, "20261120T180000Z-alder-a", B1], runs, picked, false));
  assert.deepStrictEqual(rows.map(row => [row.id, row.state]),
                         [[B1, "there"], ["20261120T180000Z-alder-a", "gone"], [A1, "there"]]);
  assert.deepStrictEqual([rows[2].zone, rows[2].spark_ms, rows[2].row.cell.fps], [2, [18.0, 19.0], 57.5]);
  assert.deepStrictEqual([rows[0].zone, rows[0].spark_ms], [null, []], "a run without a zone row has no line");
  assert.strictEqual(rows[1].row, null);
  // While the engine still reads the runs folder a run it did not give may still come.
  const early = plain(X.watchRows([A1, "20261120T180000Z-alder-a"], runs, picked, true));
  assert.deepStrictEqual(early.map(row => row.state), ["reading", "there"]);
  assert.deepStrictEqual(plain(X.watchRows([], runs, picked, false)), []);
});

test("Newest runs: the 30 newest, each against the run before it", () => {
  assert.deepStrictEqual(plain(X.tapeRequest()), {
    rows: "runs", columns: ["created_utc", "runner", "build_label", "fps", "p50_ms"], base: {kind: "previous"},
    limit: 30});
  // No sorting is asked: the engine's own first order is the newest run first. The page keeps that order.
  const many = Array.from({length: 35}, (_, n) => ["run-" + String(n).padStart(2, "0") + "-alder-a", null,
                                                   ["2026-12-05T18:30:00Z", "alder", "v1.1.0", 60 + n]]);
  const rows = plain(X.tapeRows(answer(["created_utc", "runner", "build_label", "fps"], many)));
  assert.strictEqual(rows.length, 30);
  assert.deepStrictEqual([rows[0].run, rows[29].run], ["run-00-alder-a", "run-29-alder-a"]);
  assert.strictEqual(rows[29].cell.fps, 89);
});

test("the map's questions: the table's runs in the table's order, then their zones", () => {
  const table = {rows: "runs", columns: ["created_utc", "fps", "stutters"], offset: 0, limit: 200,
                 base: {kind: "run", id: A1}, filters: [{key: "runner", op: "in", value: ["alder"]}],
                 sort: [{key: "fps", dir: "desc"}], q: "v1.1"};
  assert.deepStrictEqual(plain(X.mapRequest(table, {kind: "build_before"})), {
    rows: "runs", columns: ["created_utc", "runner", "build_label"], base: {kind: "run", id: A1}, limit: 150,
    filters: [{key: "runner", op: "in", value: ["alder"]}], sort: [{key: "fps", dir: "desc"}], q: "v1.1"});
  // A question without filters, sorting, search or base: the page's base, and nothing made up.
  assert.deepStrictEqual(plain(X.mapRequest({rows: "runs", columns: [], limit: 200}, {kind: "build_before"})), {
    rows: "runs", columns: ["created_utc", "runner", "build_label"], base: {kind: "build_before"}, limit: 150});
  assert.deepStrictEqual(plain(X.mapZonesRequest([A1, B1], {kind: "previous"})), {
    rows: "zones", runs: [A1, B1], columns: ["zone"], base: {kind: "previous"}, limit: 1000});
});

/** Two runs of the map: alder flew zones 1 and 2, birch zone 2 only. */
function twoRuns() {
  const runs = X.rowsOf(answer(["created_utc", "runner", "build_label"], [
    [A2, null, ["2026-12-01T10:20:00Z", "alder", "v1.1.0 (release, exe 1a1a1a1a)"], change(9.8, "faster")],
    [B1, null, ["2026-12-01T10:50:00Z", "birch", "v2.0.0 (release, exe 0b0b0b0b)"], change(-4.1, "slower", DIFFER)]]));
  const zones = X.rowsOf(answer(["zone"], [
    [A2, 1, [1], change(12.1, "faster")], [A2, 2, [2], change(7.5, "faster")],
    [B1, 2, [2], change(null, null, "The base did not fly zone 2.")]]));
  return X.mapRows(runs, zones, [1, 2, 3]);
}

test("the map's cells from rows by run and zone, and a zone that was not flown", () => {
  const rows = plain(twoRuns());
  assert.deepStrictEqual(rows.map(row => [row.run, row.runner, row.created_utc, row.build_label]), [
    [A2, "alder", "2026-12-01T10:20:00Z", "v1.1.0 (release, exe 1a1a1a1a)"],
    [B1, "birch", "2026-12-01T10:50:00Z", "v2.0.0 (release, exe 0b0b0b0b)"]]);
  assert.deepStrictEqual(rows[0].cells.map(cell => [cell.zone, cell.flown, cell.change && cell.change.fps_pct]),
                         [[1, true, 12.1], [2, true, 7.5], [3, false, null]]);
  assert.deepStrictEqual(rows[1].cells.map(cell => [cell.zone, cell.flown]), [[1, false], [2, true], [3, false]]);
  assert.strictEqual(rows[1].cells[1].change.why[0], "The base did not fly zone 2.");
  assert.strictEqual(rows[0].change.fps_pct, 9.8, "the run's own change stands under Mean of zones");
  // A run whose zone rows the engine has not given yet: no zone flown, its own change still there.
  const alone = plain(X.mapRows(X.rowsOf(answer(["created_utc"], [[S1, null, ["2026-12-01T11:10:00Z"], null]])),
                                [], [1, 2]));
  assert.deepStrictEqual(alone[0].cells, [{zone: 1, flown: false, change: null},
                                          {zone: 2, flown: false, change: null}]);
});

test("a map in which nothing is set against anything says why, and what to do", () => {
  const nothing = Array.from(twoRuns(), row => Object.assign({}, row, {change: change(null, null)}));
  const said = base => X.mapEmpty(nothing, base);
  assert.strictEqual(said({kind: "build_before"}), "No cell has a figure: each run is set against the build before it "
    + "of the same runner, and none of these runs has an older build with a valid flight. Choose another base at the "
    + "top of this page, for example \u201cThis run\u201d.");
  assert.match(said({kind: "previous"}),
               /against the run before it of the same build, and none of these runs has one\./);
  assert.strictEqual(said({kind: "run"}), null);
  assert.strictEqual(said(null), null);
  // One run that has something to stand against is enough: the map is not empty.
  const one = Object.assign({}, nothing[1], {change: Object.assign(change(null, null), {against: {kind: "build"}})});
  assert.strictEqual(X.mapEmpty([nothing[0], one], {kind: "build_before"}), null);
  // Timed runs alone, or no run at all: the cells and the line below say it.
  assert.strictEqual(X.mapEmpty(nothing.map(row => Object.assign({}, row, {timed: true})), {kind: "previous"}), null);
  assert.strictEqual(X.mapEmpty([], {kind: "build_before"}), null);
});

test("a run without results: its row in the side lists and its cells in the map say so", () => {
  const ids = ["created_utc", "runner", "build_label", "fps", "p50_ms"];
  const why = "This run is invalid: Compare would leave it out.";
  const answered = answer(ids, [
    [A1, null, ["2026-12-01T10:00:00Z", "alder", "v1.1.0", null, null], change(null, null, why)],
    [A2, null, ["2026-12-01T10:20:00Z", "alder", "v1.1.0", null, null], change(null, null, why)],
    [B1, null, ["2026-12-01T10:50:00Z", "birch", "v2.0.0", null, 21.4], change(null, null, why)],
    [S1, null, ["2026-12-01T11:10:00Z", "spruce", "v3.0.0", 40.1, 25.0], change(null, null)]]);
  for (const row of answered.data) row.change.against = {kind: "run", id: A1};
  answered.data[1].status = "aborted";
  answered.data[3].change.against = null;
  const rows = X.rowsOf(answered);
  const said = row => [X.whyNot(row, "fps"), X.whyNoChange(row)];
  const none = "This run has no results, so this is not known.", early = "This run has no results: it ended early.";
  assert.deepStrictEqual(rows.slice(0, 2).map(said), [[none, none], [early, early]]);
  // It has results and no frame rate: a zone lost its frames.
  const few = "Too few frames were recorded to give a frame rate.";
  assert.deepStrictEqual(said(rows[2]), [few, few]);
  assert.strictEqual(X.whyNoChange(rows[3]), "There is nothing to set this against.");
  assert.strictEqual(X.whyNoChange(rows[3], {reading: true}),
    "rbench is still reading the runs: what this stands against may come.");
  assert.strictEqual(X.whyNoChange({change: change(3.4, "faster")}), null, "a change that is there has its own words");
  // The map: the engine gives no row for any zone. "This run did not fly zone 1" would be a guess.
  const zones = X.rowsOf(answer(["zone"], [[B1, 2, [2], change(-4.1, "slower")], [S1, 1, [1], change(null, null)]]));
  const map = X.mapRows(rows, zones, [1, 2]);
  assert.deepStrictEqual(Array.from(map, row => row.why), [none, early, null, null]);
  assert.deepStrictEqual(plain(X.mapCell(rows[0].change, none)), {cls: "none", text: "-", title: none});
  assert.strictEqual(X.mapCell(rows[2].change, null).title, why, "else the engine's own sentence");
});

/** A table answer whose rows say what kind of run they are of, as the engine's do. */
const kinds = (ids, rows) => {
  const out = answer(ids, rows.map(row => row.slice(0, 4)));
  out.data.forEach((row, n) => Object.assign(row, {mode: rows[n][4], scene: rows[n][5] || null}));
  return out;
};
const T1 = "20261225T001423Z-rbench-fake-game-timed";

test("a timed run in the map and in Watched runs: a scene the player named, no zone of the route", () => {
  // The engine gives a timed run one part, numbered 1. Under the head "1 island-road" it would be told as a
  // flight of that zone.
  const why = "A timed run is not set against the run or the build before it: choose a run as the base.";
  const runs = X.rowsOf(kinds(["created_utc", "runner", "build_label"], [
    [T1, null, ["2026-12-25T00:14:23Z", "rbench-fake-game", "attached"], change(null, null, why), "timed", "Beach"],
    [A2, null, ["2026-12-01T10:20:00Z", "alder", "v1.1.0"], change(9.8, "faster"), "route"]]));
  const zones = X.rowsOf(kinds(["zone"], [[T1, 1, [1], change(null, null, why), "timed", "Beach"],
                                          [A2, 1, [1], change(12.1, "faster"), "route"]]));
  const rows = plain(X.mapRows(runs, zones, [1, 2]));
  assert.deepStrictEqual([rows[0].timed, rows[0].scene, rows[1].timed], [true, "Beach", false]);
  assert.deepStrictEqual(rows[0].cells, [{zone: 1, flown: false, change: null}, {zone: 2, flown: false, change: null}]);
  assert.strictEqual(rows[0].change.why[0], why, "its own change still stands under Mean of zones");
  assert.deepStrictEqual(rows[1].cells.map(cell => cell.flown), [true, false]);
  // The arrow keys find no zone cell in its row: only "Mean of zones".
  assert.deepStrictEqual(plain(X.mapMove(X.mapRows(runs, zones, [1, 2]), {run: A2, zone: 1}, "ArrowUp")),
                         {run: T1, zone: null});
  // Watched runs: the second line names the scene where a flight's names its zone.
  assert.strictEqual(X.whenWords(runs[0], 1), "12-25 01:14 \u00b7 Beach");
  assert.strictEqual(X.whenWords(Object.assign({}, runs[0], {scene: null}), 1), "12-25 01:14 \u00b7 timed run");
  assert.strictEqual(X.whenWords(runs[1], 2), "12-01 11:20 \u00b7 zone 2");
  assert.strictEqual(X.whenWords(runs[1], null), "12-01 11:20");
  assert.strictEqual(X.whenWords(Object.assign({}, runs[1], {cell: {created_utc: null}}), null), "-");
});

test("how a cell of the map reads: the step by the size, no colour where the conditions differ", () => {
  const cell = (...args) => plain(X.mapCell(change(...args)));
  assert.deepStrictEqual(cell(3.4, "faster"), {cls: "faster-1", text: "+3.4", title: "3.4 % faster than the base"});
  assert.deepStrictEqual([cell(6.0, "faster").cls, cell(13.5, "faster").cls], ["faster-2", "faster-3"]);
  assert.deepStrictEqual(cell(-4.1, "slower"), {cls: "slower-1", text: "-4.1", title: "4.1 % slower than the base"});
  assert.deepStrictEqual([cell(-11.9, "slower").cls, cell(-12.0, "slower").cls], ["slower-2", "slower-3"]);
  // The engine's word decides, not the figure: +3.4 % can be no clear change, and -2.95 % can be slower.
  assert.deepStrictEqual([cell(0.6, "within the noise").cls, cell(3.4, "no clear change").cls], ["level", "level"]);
  assert.strictEqual(cell(0.6, "within the noise").title, "within the noise (+0.6 %)");
  assert.strictEqual(cell(-2.95, "slower").cls, "slower-1");
  assert.deepStrictEqual(cell(13.5, "faster", DIFFER), {
    cls: "faster-3 differs", text: "+13.5", title: "13.5 % faster than the base. " + DIFFER});
  // Nothing to set against: the engine's own sentence where it gives one.
  assert.deepStrictEqual(cell(null, null, "The base did not fly zone 3."), {
    cls: "none", text: "-", title: "The base did not fly zone 3."});
  assert.deepStrictEqual(plain(X.mapCell(null)), {
    cls: "none", text: "-", title: "There is nothing to set this against."});
  // A cell is not a row: the engine's sentence for a row without a base reads as the page's own here.
  assert.strictEqual(cell(null, null, "There is nothing to set this row against.").title,
                     "There is nothing to set this against.");
  assert.deepStrictEqual(cell(0, "the base"), {cls: "none", text: "base", title: "this is the base"});
});

test("the map's key: with No colour it does not speak of colours, and the first step is about 3 %", () => {
  assert.strictEqual(X.keyWords("blue-orange"),
    "faster (% against the base; the colours change at about 3, 6 and 12 %)");
  assert.strictEqual(X.keyWords("none"), "faster (% against the base; the shades change at about 3, 6 and 12 %)");
  assert.doesNotMatch(X.keyWords("none"), /colour/i);
  // The first step follows the engine's word: a cell that shows -2.95 % can have the colour of "slower".
  assert.strictEqual(X.mapCell(change(-2.95, "slower")).cls, "slower-1");
});

test("the map card's own sentence: with No colour it speaks of the dashed edge alone", () => {
  const cells = "Zones against runs: each cell is the change of the zone's frame rate against the base, in percent. "
    + "A cell that compares runs whose conditions differ has ";
  assert.strictEqual(X.mapWords("blue-orange"), cells + "no colour and a dashed edge.");
  assert.strictEqual(X.mapWords("none"), cells + "a dashed edge.");
  assert.doesNotMatch(X.mapWords("none"), /colour/i);
  // The pane gives the sentence of the moment: the table's card, which shows it, asks again when a setting changes.
  const data = RB.adv.data, kept = data.settings;
  try {
    data.settings = {colours: {change: "none"}};
    assert.strictEqual(RB.adv.panes.map.sub(), X.mapWords("none"));
    data.settings = {colours: {change: "blue-orange"}};
    assert.strictEqual(RB.adv.panes.map.sub(), X.mapWords("blue-orange"));
    data.settings = {};
    assert.strictEqual(RB.adv.panes.map.sub(), X.mapWords("blue-orange"), "a file without the setting: the colours");
  } finally {
    data.settings = kept;
  }
});

test("Newest runs stands against the run before, and its words say so", () => {
  const D = RB.adv.draw;
  const slower = change(-22.3, "slower", DIFFER);
  assert.strictEqual(X.TAPE_AGAINST, "the run before");
  assert.strictEqual(D.changeCell(slower, true, X.TAPE_AGAINST).attrs.title,
    "22.3 % slower than the run before. " + DIFFER);
  // "Watched runs" stands against the page's base, as the table does.
  assert.strictEqual(D.changeCell(slower, true).attrs.title, "22.3 % slower than the base. " + DIFFER);
});

test("Newest runs has no base: the engine's two sentences that name one say what is true in the list", () => {
  const D = RB.adv.draw;
  const tip = found => D.changeCell(X.tapeChange(found), true, X.TAPE_AGAINST).attrs.title;
  const INVALID = "The base run is invalid: Compare would leave it out.";
  const OWN = "This run is invalid: Compare would leave it out.";
  const TIMED = "A timed run is not set against the run or the build before it: choose a run as the base.";
  assert.strictEqual(tip(change(39.5, "faster", INVALID)),
    "39.5 % faster than the run before. The run before is invalid: Compare would leave it out.");
  // Beside the other sentences, which stay as the engine says them.
  const both = Object.assign(change(0.3, "within the noise", OWN), {why: [DIFFER, OWN, INVALID]});
  assert.strictEqual(tip(both), "within the noise (+0.3 %). " + DIFFER + " " + OWN
    + " The run before is invalid: Compare would leave it out.");
  // Without a frame rate on one side there is no figure: the first sentence is the cell's whole word.
  assert.strictEqual(tip(change(null, null, INVALID)), "The run before is invalid: Compare would leave it out.");
  assert.strictEqual(tip(change(null, null, "The base run failed: Compare would leave it out.")),
    "The run before failed: Compare would leave it out.");
  // A timed run: no advice to choose a base, which this list does not have.
  assert.strictEqual(tip(change(null, null, TIMED)), "A timed run is not set against the run before it.");
  assert.strictEqual(tip(change(null, null, "There is nothing to set this row against.")),
    "There is nothing to set this row against.");
  for (const found of [change(39.5, "faster", INVALID), both, change(null, null, TIMED)]) {
    assert.doesNotMatch(tip(found), /\bbase\b/);
  }
  // The change itself is left as the engine gave it, and what is no change stays what it is.
  const given = change(39.5, "faster", INVALID);
  X.tapeChange(given);
  assert.deepStrictEqual(given.why, [INVALID]);
  assert.strictEqual(X.tapeChange(null), null);
  assert.strictEqual(tip(null), "There is nothing to set this against.");
  // The table, the map and "Watched runs" stand against the page's base: there the engine's words are right.
  assert.strictEqual(D.changeCell(change(39.5, "faster", INVALID), true).attrs.title,
    "39.5 % faster than the base. " + INVALID);
  assert.strictEqual(D.changeCell(change(null, null, TIMED), false).attrs.title, TIMED);
  assert.strictEqual(X.mapCell(change(39.5, "faster", INVALID)).title, "39.5 % faster than the base. " + INVALID);
});

test("where the arrow keys lead in the map", () => {
  const rows = twoRuns();
  const move = (run, zone, key) => plain(X.mapMove(rows, {run, zone}, key));
  // Along the zones a run flew, with Mean of zones last.
  assert.deepStrictEqual(move(A2, 1, "ArrowRight"), {run: A2, zone: 2});
  assert.deepStrictEqual(move(A2, 2, "ArrowRight"), {run: A2, zone: null});
  assert.strictEqual(move(A2, null, "ArrowRight"), null);
  assert.deepStrictEqual(move(A2, null, "ArrowLeft"), {run: A2, zone: 2});
  assert.strictEqual(move(A2, 1, "ArrowLeft"), null);
  // To another run: the same zone where that run flew it, else its Mean of zones.
  assert.deepStrictEqual(move(A2, 2, "ArrowDown"), {run: B1, zone: 2});
  assert.deepStrictEqual(move(A2, 1, "ArrowDown"), {run: B1, zone: null});
  assert.deepStrictEqual(move(B1, null, "ArrowUp"), {run: A2, zone: null});
  assert.strictEqual(move(B1, 2, "ArrowDown"), null);
  assert.deepStrictEqual(move(B1, 2, "Home"), {run: A2, zone: 2});
  assert.deepStrictEqual(move(A2, 1, "End"), {run: B1, zone: null});
  // Another key, or a run that is not in the map, leads nowhere.
  assert.strictEqual(move(A2, 1, "Enter"), null);
  assert.strictEqual(move(S1, 1, "ArrowDown"), null);
});
