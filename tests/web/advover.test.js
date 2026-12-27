// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advover.js, the card "Runs on one chart": the read-out's words, the words of the list "Seconds that stand out",
// the tags of the legend, the table view and what the engine is asked. The overlay answer here is made by the
// test, in the engine's shape; no value of an example file is asserted.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain} = require("./load.js");

const RB = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js", "advover.js"]);
const A = RB.adv, O = A.over;
const STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60];

const candles = (p50, stutters) => ({s: [23.0, 24.0, 25.0], len_s: [1.0, 1.0, 1.04],
                                     n: p50.map(v => v === null ? 0 : 50), p50_ms: p50, stutters});
const run = (label, id, more) => Object.assign({
  label, id, base: false, pass: 4, duration_s: 60.04, left_out: null, verdict: "valid", status: "complete",
  against_base: {marked: false, why: []}, place: {known: true, track: "pass", timing: "pass", text: ""}}, more);
/** An overlay answer: A is the base, B an invalid run, C a slower runner, D a run the engine left out. The
    differences are the engine's own figures: B's at 24 s is NOT what the two medians give when subtracted. */
const OVERLAY = () => ({zone: 2, name: "downtown", lap: "measured", step_s: 1.0, difference_step_s: 1.0, base: "A",
  runs: [
    run("A", "20261201T100000Z-alder-a", {base: true, candles: candles([16.38, 16.6, 16.5], [0, 0, 0])}),
    run("B", "20261201T102000Z-alder-a", {
      verdict: "invalid", against_base: {marked: true, why: ["This run is invalid: Compare would leave it out."]},
      candles: candles([18.718, 18.9, 16.52], [0, 1, 2])}),
    run("C", "20261201T104000Z-birch-a", {
      verdict: "valid_with_warnings", candles: candles([21.0, 21.2, null], [0, 0, 0]),
      place: {known: false, track: "unknown", timing: "unknown",
              text: "The camera checks of this flight did not pass or could not be decided, so it is not proven "
                + "that the same second is the same place."}}),
    run("D", "20261201T110000Z-spruce-a", {candles: null,
      left_out: "This run did not fly zone 2 in its measured lap."})],
  differences: [
    {label: "B", against: "A", step_s: 1.0, usual_diff_ms: -1.821, spread_ms: 0.122, stands_out_over_ms: 0.61,
     s: [23.0, 24.0, 25.0], diff_ms: [2.338, 2.5, 0.02], diff_pct: [14.3, 15.1, 0.1], unusual_more: 0,
     unusual: [{from_s: 20.0, to_s: 30.0, stretches: 10, s: 23.0, len_s: 1.0, base_ms: 16.38, ms: 18.718,
                diff_ms: 2.338, diff_pct: 14.3, word: "slower", stands_out_ms: 4.159}]},
    {label: "C", against: "A", step_s: 1.0, usual_diff_ms: 4.532, spread_ms: 0.142, stands_out_over_ms: 0.71,
     s: [23.0, 24.0, 25.0], diff_ms: [4.62, 4.6, null], diff_pct: [28.2, 27.7, null], unusual: [], unusual_more: 0}],
  only_one_stuttered: [{s: 24.0, len_s: 1.0, label: "B", stutters: 1}, {s: 8.0, len_s: 1.0, label: "A", stutters: 1},
                       {s: 8.0, len_s: 1.0, label: "A", stutters: 1}, {s: 24.0, len_s: 1.0, label: "B", stutters: 1}],
  place: {tolerance_s: 0.5,
          text: "The same second is about the same place on the route in every run: to within half a second."},
  notes: []});

test("the read-out's words: one line a run, the difference in the engine's own figure", () => {
  const answer = OVERLAY();
  assert.deepStrictEqual(plain(O.readout(answer, 1)), [
    "24-25 s of zone 2", "A: median 16.6 ms",
    "B: median 18.9 ms, slower than A by 2.5 ms, 1 stutter",    // 2.5 is the engine's, the medians are 2.3 apart
    "C: median 21.2 ms, slower than A by 4.6 ms"]);
  assert.deepStrictEqual(plain(O.readout(answer, 0)), [
    "23-24 s of zone 2", "A: median 16.4 ms", "B: median 18.7 ms, slower than A by 2.3 ms",
    "C: median 21.0 ms, slower than A by 4.6 ms"]);
  // A difference that rounds to 0.0 is "the same"; a run without a frame there has no figure and no difference.
  assert.deepStrictEqual(plain(O.readout(answer, 2)), [
    "25-26 s of zone 2", "A: median 16.5 ms", "B: median 16.5 ms, the same as A, 2 stutters",
    "C: no frame in these seconds"]);
  // A run that is faster than the base says so; the run the engine left out has no line at all.
  answer.differences[0].diff_ms[0] = -1.24;
  assert.strictEqual(O.readout(answer, 0)[2], "B: median 18.7 ms, faster than A by 1.2 ms");
  assert.ok(!O.readout(answer, 0).some(line => line.startsWith("D:")));
  assert.deepStrictEqual(plain(O.readout(answer, -1)), []);
  assert.deepStrictEqual(plain(O.readout(answer, 3)), []);
  // Timed runs on the chart: the engine numbers their one part 1, which is no zone of the route.
  assert.strictEqual(O.readout(answer, 0, true)[0], "23-24 s of the recording");
  assert.strictEqual(O.readout(answer, 0, false)[0], "23-24 s of zone 2");
  assert.deepStrictEqual(plain(O.readout(null, 0)), []);
  // The base is the run the engine marks; without a mark the first that has a line.
  assert.strictEqual(O.baseOf(answer).label, "A");
  assert.deepStrictEqual(plain(O.drawn(answer).map(entry => entry.label)), ["A", "B", "C"]);
  assert.strictEqual(O.diffAt(answer, "C", 24.5), 4.6);
  assert.strictEqual(O.diffAt(answer, "C", 5.0), null);
  assert.strictEqual(O.diffAt(answer, "A", 24.5), null);
});

test("a row of the list in words", () => {
  const row = OVERLAY().differences[0].unusual[0];
  assert.strictEqual(O.rowWords(row), "slower by 2.3 ms at 23-24 s");       // ten seconds in a row: where it is most
  assert.strictEqual(O.rowWords(Object.assign({}, row, {stretches: 1})), "slower by 2.3 ms");
  const other = (stretches, diff_ms, word) => ({stretches, s: 39.0, len_s: 1.0, diff_ms, word});
  assert.strictEqual(O.rowWords(other(1, -1.04, "faster")), "faster by 1.0 ms");
  assert.strictEqual(O.rowWords(other(2, 0.0, "the same")), "the same at 39-40 s");
});

test("the usual line's words", () => {
  const [b, c] = OVERLAY().differences;
  assert.strictEqual(O.usualWords(b), "B against A: usually faster by 1.8 ms.");
  assert.strictEqual(O.usualWords(c), "C against A: usually slower by 4.5 ms. No second stands out from that.");
  assert.strictEqual(O.usualWords(Object.assign({}, b, {usual_diff_ms: 0.04})), "B against A: usually the same.");
  assert.strictEqual(O.usualWords(Object.assign({}, c, {usual_diff_ms: -0.02})),
    "C against A: usually the same. No second stands out from that.");
  assert.strictEqual(O.usualWords({label: "B", against: "A", usual_diff_ms: null, unusual: []}),
    "B against A: no second holds frames of both.");
});

test("the legend's tags from the verdict, from what Compare would say and from the camera checks", () => {
  const [a, b, c] = OVERLAY().runs;
  assert.deepStrictEqual(plain(O.tagsOf(a)), [{kind: "base", words: "base"}]);
  assert.deepStrictEqual(plain(O.tagsOf(b)), [
    {kind: "verdict", verdict: "invalid", status: "complete"},
    {kind: "differs", words: "differs", title: "This run is invalid: Compare would leave it out."}]);
  const tags = plain(O.tagsOf(c));
  assert.deepStrictEqual(tags.map(tag => tag.kind), ["verdict", "place"]);
  assert.deepStrictEqual([tags[1].words, tags[1].title.startsWith("The camera checks of this flight")],
    ["place not proven", true]);
  // A valid run that is like the base and whose place is proven has no tag; nor has an entry nothing is known of yet.
  assert.deepStrictEqual(plain(O.tagsOf(run("B", "x", {}))), []);
  assert.deepStrictEqual(plain(O.tagsOf({})), []);
  // A run that was never checked says so.
  assert.deepStrictEqual(plain(O.tagsOf({verdict: null, status: "complete"})),
    [{kind: "verdict", verdict: null, status: "complete"}]);
  // Two reasons are one title.
  assert.strictEqual(O.tagsOf({against_base: {marked: true, why: ["One.", "Two."]}})[0].title, "One. Two.");
});

test("the button that takes a run off is held together with the last thing its entry shows", () => {
  const button = RB.h("button", null, "x");
  const [before, kept] = O.keepLast(["A", null, ["birch", "v2.0"], [], "2026-12-01 10:20", false, null], button);
  assert.deepStrictEqual(plain(before), ["A", "birch", "v2.0"], "the others in order, what is not shown left out");
  assert.strictEqual(kept.attrs.class, "adv-keep");
  assert.deepStrictEqual([kept.kids.length, kept.kids[0].text, kept.kids[1]], [2, "2026-12-01 10:20", button]);
});

test("the table view: every run's median and stutters, and each difference", () => {
  const table = O.tableOf(OVERLAY());
  const text = cell => typeof cell === "string" ? cell : cell.text;
  assert.deepStrictEqual(plain(table.head.map(text)), ["Seconds", "A median (ms)", "A stutters", "B median (ms)",
    "B stutters", "C median (ms)", "C stutters", "B against A (ms)", "C against A (ms)"]);
  assert.deepStrictEqual(plain(table.rows.map(row => row.map(text))), [
    ["23-24 s", "16.4", "0", "18.7", "0", "21.0", "0", "+2.3", "+4.6"],
    ["24-25 s", "16.6", "0", "18.9", "1", "21.2", "0", "+2.5", "+4.6"],
    ["25-26 s", "16.5", "0", "16.5", "2", "-", "0", "+0.0", "-"]]);
  assert.deepStrictEqual(plain(O.tableOf(null)), {head: ["Seconds"], rows: []});
});

test("stutters only one of them had: each second of a run once, in time order", () => {
  assert.deepStrictEqual(plain(O.onlyOne(OVERLAY().only_one_stuttered).map(entry => [entry.s, entry.label])),
    [[8.0, "A"], [24.0, "B"]]);
  assert.deepStrictEqual(plain(O.onlyOne(null)), []);
});

test("the card's sentence carries the engine's sentence about the place", () => {
  assert.strictEqual(O.sentence(OVERLAY()), "The median frame time of each second, one line per run. The same second "
    + "is about the same place on the route in every run: to within half a second. Shorter is better.");
  assert.match(O.sentence(Object.assign(OVERLAY(), {step_s: 2.0})), /^The median frame time of every 2 seconds, /);
  assert.strictEqual(O.sentence(null), "The median frame time of each second, one line per run. Shorter is better.");
});

test("what the engine is asked: the measured lap, the page's step, never finer than a second", () => {
  const ids = ["20261201T100000Z-alder-a", "20261201T102000Z-alder-a"];
  assert.deepStrictEqual(plain(O.request(ids, ids[0], 2, 60.04, 830, STEPS)),
    {runs: ids, zone: 2, lap: "measured", base: ids[0], step: 1});
  assert.strictEqual(O.request(ids, ids[0], 6, 172, 830, STEPS).step, 1);
  assert.strictEqual(O.request(ids, ids[0], 6, 172, 400, STEPS).step, 2);
  assert.strictEqual(O.request(ids, ids[0], 2, null, 830, STEPS).step, 1);
  assert.strictEqual(O.request(ids, ids[0], 2, 60, 830, []).step, 1);
  // The zone: the one asked for when the base run flew it, else the one shown last, else its first.
  const base = {passes: [{pass: 1, zone: 1, measured: false}, {pass: 2, zone: 3, measured: false},
                         {pass: 3, zone: 1, measured: true}, {pass: 4, zone: 3, measured: true},
                         {pass: 5, zone: 6, measured: false}]};
  assert.deepStrictEqual(plain(O.zonesOf(base)), [1, 3]);       // only the measured lap is laid over
  assert.deepStrictEqual([O.zoneFor([1, 3], 3, 1), O.zoneFor([1, 3], 2, 3), O.zoneFor([1, 3], 2, 6)], [3, 3, 1]);
  assert.strictEqual(O.zoneFor([], 2, 6), null);
  assert.deepStrictEqual(plain(O.zonesOf(null)), []);
  // The plot's height follows the window's; in the layout "Chart" it takes what the difference charts leave.
  assert.deepStrictEqual([O.plotHeight("all", 1080, 2), O.plotHeight("all", 900, 2), O.plotHeight("all", 600, 2)],
    [196, 176, 156]);
  assert.ok(O.plotHeight("chart", 1080, 1) > O.plotHeight("chart", 1080, 3));
  assert.strictEqual(O.plotHeight("chart", 600, 3), 180);
});

test("the card registers itself", () => {
  assert.strictEqual(A.panes.over.title, "Runs on one chart");
  assert.strictEqual(typeof A.panes.over.mount, "function");
  assert.strictEqual(A.LETTERS.length, A.MAX_ON_CHART);
  assert.strictEqual(A.SHAPES.length, A.MAX_ON_CHART);
});
