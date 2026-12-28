// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advcharts.js, the drawing parts the charts of the Advanced screen share: what is drawn for an answer. The
// elements a drawing function makes keep their tag, attributes and children here (tests/web/load.js), so a test
// reads the drawing itself: a filled box where a stretch holds a stutter and nowhere else, a tick in the lane, a
// larger dot, a dot for a line of one point, the words of a strip that has nothing to draw.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain, example} = require("./load.js");

const RB = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js"]);
const A = RB.adv, D = A.draw;

/** Every element under `el` with this tag, in the order they were drawn. */
const all = (el, tag) => [].concat(...(el.kids || []).map(kid => (kid.tag === tag ? [kid] : []).concat(all(kid, tag))));
/** How many closed shapes ("M...Z") or open lines ("M...") a path's d holds. */
const shapes = d => (d.match(/M/g) || []).length;
const words = el => (el.kids || []).map(kid => typeof kid.text === "string" ? kid.text : words(kid)).join("");
const x = t => t * 10, scale = {y: v => 200 - v, cut: v => v > 100};

test("a filled box holds a stutter: as many filled boxes as stretches with stutters, the others hollow", () => {
  for (const name of ["candles", "candles-whole"]) {
    const data = example(name).answer;
    const withFrames = data.n.filter(Boolean).length, withStutters = data.stutters.filter(Boolean).length;
    assert.ok(withStutters > 0 && withStutters < withFrames, name + " has both kinds of stretch");
    const g = RB.s("g");
    D.candles(g, data, x, scale, "#338ced");
    const [wick, hollow, solid] = all(g, "path");
    assert.strictEqual(shapes(wick.attrs.d), withFrames, "a thin line for every stretch with a frame");
    assert.strictEqual(shapes(solid.attrs.d), withStutters, name + ": filled boxes");
    assert.strictEqual(shapes(hollow.attrs.d), withFrames - withStutters, name + ": hollow boxes");
    // filled is the run's colour, hollow the ground's with an edge in the run's colour
    assert.deepStrictEqual([solid.attrs.fill, hollow.attrs.fill, hollow.attrs.stroke],
      ["#338ced", RB.SURFACE, "#338ced"]);
    // the lane of ticks says the same where the boxes are thin: one tick a stretch that holds a stutter
    assert.strictEqual(shapes(D.stutterTicks(data, x, 0)), withStutters, name + ": ticks of the lane");
  }
  // a stretch without a frame draws nothing at all
  const empty = {s: [0, 1], len_s: [1, 1], n: [0, 0], stutters: [0, 0], min_ms: [null, null], p25_ms: [null, null],
                 p50_ms: [null, null], p75_ms: [null, null], max_ms: [null, null]};
  const g = RB.s("g");
  D.candles(g, empty, x, scale, "#338ced");
  assert.deepStrictEqual(all(g, "path").map(path => path.attrs.d), ["", "", "", "", "", ""]);
  assert.strictEqual(D.stutterTicks(empty, x, 0), "");
});

test("single frames: a larger dot is a stutter, a hollow dot a frame that never reached the screen", () => {
  const frames = example("frames").answer;
  assert.ok(frames.stutters.length > 0 && frames.stutters.length < frames.t_s.length);
  const g = RB.s("g");
  D.dots(g, frames, x, {y: v => 500 - v, cut: () => false}, "#338ced");
  const dots = all(g, "circle");
  assert.strictEqual(dots.length, frames.t_s.length);
  dots.forEach((dot, i) => assert.strictEqual(dot.attrs.r, frames.stutters.includes(i) ? "4" : "3", "frame " + i));
  // a frame that was never shown: hollow (the ground's fill, the run's edge), whatever its size
  const some = {t_s: [1, 2, 3], ms: [16, 150, 16], stutters: [1], never_shown: [2]};
  const h = RB.s("g");
  D.dots(h, some, x, {y: v => 500 - v, cut: () => false}, "#338ced");
  assert.deepStrictEqual(all(h, "circle").map(dot => [dot.attrs.r, dot.attrs.fill, dot.attrs.stroke]),
    [["3", "#338ced", RB.SURFACE], ["4", "#338ced", RB.SURFACE], ["3", RB.SURFACE, "#338ced"]]);
});

test("a line of one point is a dot", () => {
  // joined: the point goes on from the one before. A point that stands alone would draw nothing as a line.
  const found = D.linePath([[0, 5, false], [10, 6, true], [40, 7, false], [70, 8, false], [80, 9, true]]);
  assert.strictEqual(found.d, "M0.0 5.0L10.0 6.0M40.0 7.0M70.0 8.0L80.0 9.0");
  assert.deepStrictEqual(plain(found.alone), [[40, 7]]);
  assert.deepStrictEqual(plain(D.linePath([[3, 4, false]])), {d: "M3.0 4.0", alone: [[3, 4]]});
  assert.deepStrictEqual(plain(D.linePath([])), {d: "", alone: []});
  // The strip "Video memory" with ONE reading in the pass (a short run): an axis and no line before.
  const strip = (t_s, vram_mb) => {
    const data = {from_s: 0, to_s: 10, s: [], len_s: [],
                  series: {memory: {known: true, every_s: 2, looks: t_s.length, t_s, vram_mb, ram_mb: vram_mb}}};
    assert.strictEqual(D.paneHas("memory", data), true);
    const g = RB.s("g");
    D.lowerPane(g, "memory", data, x, 100, 0, "#338ced");
    return g;
  };
  const one = strip([4.0], [7400]);
  assert.strictEqual(all(one, "circle").length, 1, "the single reading is drawn");
  assert.deepStrictEqual([all(one, "circle")[0].attrs.cx, all(one, "circle")[0].attrs.fill], ["40.0", "#338ced"]);
  const three = strip([2.0, 4.0, 6.0], [7400, 7410, 7420]);
  assert.strictEqual(all(three, "circle").length, 0, "readings that follow each other are a line");
  // readings further apart than 2.5 times their distance are not joined: each of them stands alone
  assert.strictEqual(all(strip([1.0, 9.0], [7400, 7410]), "circle").length, 2);
  // The strip "Frame rate": one second with frames between two without.
  const rate = {from_s: 0, to_s: 3, s: [0, 1, 2], len_s: [1, 1, 1], fps: [null, 60, null], series: {}};
  const g = RB.s("g");
  D.lowerPane(g, "rate", rate, x, 100, 0, "#338ced");
  assert.strictEqual(all(g, "circle").length, 1);
});

test("a window without a frame says so in every strip of the frames' own figures", () => {
  // The capture lost the frames of a zone: "No stutter" and "Every frame reached the screen" would comfort
  // where nothing was recorded.
  const none = {from_s: 0, to_s: 3, s: [0, 1, 2], len_s: [1, 1, 1], n: [0, 0, 0], stutter_lost_ms: [0, 0, 0],
                never_shown: [0, 0, 0], fps: [null, null, null], series: {}};
  const NO_FRAME = "No frame in this part of the flight.";
  assert.strictEqual(D.noFrames(none), true);
  assert.strictEqual(D.emptyWords("stutters", none), "Time lost to stutters (ms): " + NO_FRAME);
  assert.strictEqual(D.emptyWords("never_shown", none), "Frames never shown: " + NO_FRAME);
  assert.strictEqual(D.emptyWords("rate", none), "Frame rate (fps): " + NO_FRAME);
  // With frames and nothing to show, the strips say what they said.
  const calm = Object.assign({}, none, {n: [60, 0, 61], fps: [60, null, 61]});
  assert.strictEqual(D.noFrames(calm), false);
  assert.strictEqual(D.emptyWords("stutters", calm),
    "Time lost to stutters (ms): No stutter in this part of the flight.");
  assert.strictEqual(D.emptyWords("never_shown", calm),
    "Frames never shown: Every frame of this part reached the screen.");
  // The live chart's strips carry no stretches of frames: the engine's own sentences stand, as before.
  const live = {from_s: 0, to_s: 60, s: [], len_s: [], series: {memory: {known: false, text: "No reading yet."}}};
  assert.strictEqual(D.noFrames(live), false);
  assert.strictEqual(D.emptyWords("memory", live), "Video memory of the game (GB): No reading yet.");
  // What is drawn: the strip's one line of words.
  const g = RB.s("g");
  D.lowerPane(g, "stutters", none, x, 600, 0, "#338ced");
  assert.strictEqual(words(g), "Time lost to stutters (ms): " + NO_FRAME);
});

test("the frame rate's cell wears the sign; the cells of the median and the 1 % low wear none", () => {
  // A faster run with hitches: its 1 % low runs against its frame rate.
  const change = {fps_pct: 9.79, p50_pct: -10.05, low_pct: -18.03, word: "faster", marked: false, why: []};
  const rate = D.changeCell(change, false);
  const low = D.figureCell(change, "low_pct"), median = D.figureCell(change, "p50_pct");
  assert.strictEqual(rate.attrs.title, "9.8 % faster than the base");
  assert.deepStrictEqual(all(rate, "svg").map(svg => svg.attrs.class), ["adv-chg adv-chg-up"]);
  assert.match(words(rate), /^\+9\.8 %9\.8 % faster than the base$/);
  // "-18.0 %" beside the sign of faster read as "the 1 % low got better": no sign of faster, slower or level.
  assert.deepStrictEqual([all(low, "svg").length, all(median, "svg").length], [0, 0]);
  assert.strictEqual(low.attrs.title,
    "1 % low 18.0 % lower than the base's; by the frame rate: 9.8 % faster than the base");
  assert.strictEqual(median.attrs.title,
    "median frame time 10.1 % shorter than the base's; by the frame rate: 9.8 % faster than the base");
  assert.match(words(low), /^-18\.0 %1 % low 18\.0 % lower than the base's; /, "the figure, then the words read aloud");
  assert.match(words(median), /^-10\.1 %median frame time 10\.1 % shorter than the base's; /);
  // ... also when the frame rate is within the noise, or slower, and the other figure moved the other way
  const noise = {fps_pct: 2.47, p50_pct: -2.1, low_pct: 44.3, word: "within the noise", marked: false, why: []};
  const slower = {fps_pct: -4.1, p50_pct: 4.3, low_pct: 6.2, word: "slower", marked: false, why: []};
  for (const one of [noise, slower]) {
    assert.strictEqual(all(D.changeCell(one, false), "svg").length, 1);
    for (const which of ["low_pct", "p50_pct"]) assert.strictEqual(all(D.figureCell(one, which), "svg").length, 0);
  }
  assert.match(words(D.figureCell(noise, "low_pct")), /^\+44\.3 %1 % low 44\.3 % higher than the base's; by the /);
  assert.match(words(D.figureCell(slower, "low_pct")), /^\+6\.2 %1 % low 6\.2 % higher than the base's; by the /);
  // A pair Compare would not rank together keeps its tag and its reasons; there is no sign to be hollow.
  const differs = Object.assign({}, change, {marked: true, why: ["This run is invalid: Compare would leave it out."]});
  const tagged = D.figureCell(differs, "low_pct");
  assert.strictEqual(tagged.attrs.class, "adv-change differs");
  assert.match(words(tagged), /^differs-18\.0 %1 % low 18\.0 % lower .* than the base\. This run is invalid: /);
  assert.strictEqual(all(tagged, "svg").length, 0);
  assert.strictEqual(all(D.changeCell(differs, false), "svg").length, 1);
  // the base itself, a figure that is not known, and nothing to set against
  assert.strictEqual(words(D.figureCell({fps_pct: 0, p50_pct: 0, low_pct: 0, word: "the base"}, "low_pct")), "base");
  const unknown = D.figureCell(Object.assign({}, change, {low_pct: null}), "low_pct");
  assert.match(words(unknown), /^-1 % low not known; by the frame rate: 9\.8 % faster than the base$/);
  const none = D.figureCell({word: null, why: ["The base did not fly zone 3."]}, "low_pct");
  assert.deepStrictEqual([words(none), none.attrs.title],
    ["- The base did not fly zone 3.", "The base did not fly zone 3."]);
  assert.deepStrictEqual([words(D.figureCell(null, "p50_pct")), D.figureCell(null, "p50_pct").attrs.title],
    ["- There is nothing to set this against.", "There is nothing to set this against."]);
});

test("a figure that is not there says why to who points at it and to who listens", () => {
  const dash = D.dash("This run has no label.");
  assert.deepStrictEqual([dash.attrs.title, words(dash)], ["This run has no label.", "- This run has no label."]);
  const aloud = all(dash, "span").find(el => el.attrs.class === "sr-only");
  assert.strictEqual(words(aloud).trim(), "This run has no label.");
  // A reason the page does not know is not made up: the dash alone.
  assert.deepStrictEqual([D.dash(null).attrs.title, words(D.dash(null))], [undefined, "-"]);
});

test("a change against the run before says so, not 'than the base'", () => {
  const change = {fps_pct: -22.3, p50_pct: 28.7, low_pct: -30.1, word: "slower", marked: true,
                  why: ["Compare would not rank these two together. They differ in: zones and preset."]};
  const before = D.changeCell(change, true, "the run before");
  assert.strictEqual(before.attrs.title, "22.3 % slower than the run before. Compare would not rank these two "
    + "together. They differ in: zones and preset.");
  assert.match(words(before), /22\.3 % slower than the run before\. Compare/, "read aloud the same way");
  assert.match(D.changeCell(change, true).attrs.title, /^22\.3 % slower than the base\. /);
  const noise = {fps_pct: 0.6, word: "within the noise", marked: false, why: []};
  assert.strictEqual(D.changeCell(noise, true, "the run before").attrs.title, "within the noise (+0.6 %)");
});

test("how far a table's own box moves so that a row is whole in sight in it", () => {
  const rect = (top, bottom) => ({getBoundingClientRect: () => ({top, bottom})});
  // The box: 100 to 400 on the screen, its head ends at 141, and a scroll bar across takes its last 15 px.
  const box = Object.assign(rect(100, 400), {scrollTop: 500, offsetHeight: 300, clientHeight: 283, clientTop: 1,
    querySelector: name => (name === "thead tr" ? rect(101, 141) : null)});
  const row = (top, bottom) => Object.assign(rect(top, bottom),
    {closest: name => (name === ".adv-scroll,.table-wrap.tall" ? box : null)});
  assert.deepStrictEqual([D.outBy(row(142, 171)), D.outBy(row(355, 384))], [0, 0], "whole in sight: it stays");
  assert.strictEqual(D.outBy(row(130, 159)), -12, "a pixel below the head, for the box moves by whole pixels");
  assert.strictEqual(D.outBy(row(371, 400)), 16, "clear of the scroll bar, not only of the box's edge");
  assert.strictEqual(D.outBy(Object.assign(rect(0, 29), {closest: () => null})), 0, "a row in no such box");
  for (const [at, moved] of [[[142, 171], 500], [[130, 159], 488], [[371, 400], 516]]) {
    box.scrollTop = 500;
    D.reveal(row(...at));
    assert.strictEqual(box.scrollTop, moved);
  }
});

test("a timed run is a recording: a part without a frame is not a part 'of the flight'", () => {
  const none = {from_s: 0, to_s: 30, s: [0, 10, 20], len_s: [10, 10, 10], n: [0, 0, 0],
                stutter_lost_ms: [0, 0, 0], never_shown: [0, 0, 0], fps: [null, null, null]};
  const timed = Object.assign({}, none, {mode: "timed"}), route = Object.assign({}, none, {mode: "route"});
  const RECORDING = "No frame in this part of the recording.";
  assert.strictEqual(D.noFrameWords(timed), RECORDING);
  assert.strictEqual(D.noFrameWords(route), "No frame in this part of the flight.");
  assert.strictEqual(D.noFrameWords(none), "No frame in this part of the flight.");
  assert.strictEqual(D.emptyWords("stutters", timed), "Time lost to stutters (ms): " + RECORDING);
  assert.strictEqual(D.emptyWords("never_shown", timed), "Frames never shown: " + RECORDING);
  assert.strictEqual(D.emptyWords("rate", timed), "Frame rate (fps): " + RECORDING);
  assert.strictEqual(D.emptyWords("rate", route), "Frame rate (fps): No frame in this part of the flight.");
  // With frames and no stutter the strip speaks of the recording too; a flight's strip says what it said.
  const calm = {n: [60, 61, 59], fps: [60, 61, 59]};
  assert.strictEqual(D.emptyWords("stutters", Object.assign({}, timed, calm)),
    "Time lost to stutters (ms): No stutter in this part of the recording.");
  assert.strictEqual(D.emptyWords("stutters", Object.assign({}, route, calm)),
    "Time lost to stutters (ms): No stutter in this part of the flight.");
  // What is drawn in the strip is that sentence.
  const g = RB.s("g");
  D.lowerPane(g, "rate", timed, v => v * 20, 600, 0, "#338ced");
  assert.strictEqual(words(g), "Frame rate (fps): " + RECORDING);
});
