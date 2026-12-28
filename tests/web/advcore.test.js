// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advcore.js: the Advanced screen's pure functions.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain, example} = require("./load.js");

const RB = load(["app.js", "charts.js", "advcore.js"]);
const A = RB.adv;
const STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60];          // the engine's ladder (limits.steps_s)

test("ticks are tidy and lie inside the range", () => {
  assert.deepStrictEqual(Array.from(A.ticks(14, 20, 4).ticks), [14, 16, 18, 20]);
  assert.deepStrictEqual(Array.from(A.timeTicks(0, 60, 900).ticks),
    [0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55, 60]);
});

test("every tick is labelled with its own value", () => {
  // A label that is rounded puts a wrong number on a grid line ("18" at 17.5 ms beside "57" fps).
  const steps = new Set();
  const check = (ticks, step) => {
    steps.add(step);
    for (const tick of ticks) {
      assert.strictEqual(Number(tick.label), tick.v, "the label " + tick.label + " of the tick " + tick.v);
      if (tick.v > 0) assert.strictEqual(tick.rate, String(Math.round(1000 / tick.v)), "the same line as a rate");
    }
  };
  const ranges = [[14, 15, 4], [14, 16, 4], [14, 18, 4], [14, 22, 4], [14, 24, 4], [10, 30, 4], [0, 100, 4],
                  [15.1, 15.28, 4], [15.1, 15.2, 4]];
  for (const [lo, hi, count] of ranges) {
    const found = A.ticks(lo, hi, count);
    check(plain(found.ticks).map(v => A.tick(v, found.step)), found.step);
  }
  for (const step of [0.025, 0.05, 0.25, 0.5, 1, 2, 2.5, 5, 25]) {
    assert.ok([...steps].some(found => Math.abs(found - step) < 1e-9), "a range that gives the step " + step);
  }
  assert.strictEqual(A.tickLabel(17.5, 2.5), "17.5");
  assert.strictEqual(A.tickLabel(20, 2.5), "20.0");
  assert.strictEqual(A.tickLabel(18, 2), "18");
  assert.strictEqual(A.tickLabel(15.25, 0.25), "15.25");
  // Every scale of the page labels through the one rule. Several runs with medians from 14.6 to 23.3 ms on a plot
  // 220 px high: the step is 2.5.
  const lines = A.scaleLines([14.6, 16.6, 18.9, 21.2, 23.3], 220);
  assert.deepStrictEqual(plain(lines.ticks).map(tick => tick.label), ["15.0", "17.5", "20.0", "22.5"]);
  assert.deepStrictEqual(plain(lines.ticks).map(tick => tick.rate), ["67", "57", "50", "44"]);
  const data = {min_ms: [], p25_ms: [], p50_ms: [], p75_ms: [], max_ms: []};
  for (let i = 0; i < 60; i++) {
    data.min_ms.push(10 + (i % 3)); data.p25_ms.push(13); data.p50_ms.push(15);
    data.p75_ms.push(17 + (i % 5)); data.max_ms.push(21 + (i % 4));
  }
  const live = A.scaleLive([15, 15.2, 15.5, 19.3], [16, 16.4, 16.2, 22.4], 196);
  for (const scale of [A.scaleFit(data, 196), A.scaleAll(data, 196), live, A.scaleLive([], [], 196), lines]) {
    assert.ok(scale.ticks.length >= 2);
    for (const tick of plain(scale.ticks)) {
      assert.strictEqual(Number(tick.label), tick.v);
      if (tick.v > 0) assert.strictEqual(tick.rate, String(Math.round(1000 / tick.v)));
    }
  }
});

test("two neighbouring grid lines never carry the same rate", () => {
  // 40 and 40.5 ms are both 25 fps as whole numbers: the whole scale then says one decimal more.
  const rates = scale => plain(scale.ticks).map(tick => tick.rate);
  const close = A.scaleLines([40.1, 41.6], 220);
  assert.deepStrictEqual(plain(close.ticks).map(tick => tick.label), ["40.0", "40.5", "41.0", "41.5"]);
  assert.deepStrictEqual(rates(close), ["25.0", "24.7", "24.4", "24.1"]);
  assert.deepStrictEqual(plain(A.tickRow([34, 35], 1)).map(tick => tick.rate), ["29.4", "28.6"]);
  assert.deepStrictEqual(plain(A.tickRow([40, 40.025, 40.05], 0.025)).map(tick => tick.rate),
    ["25.00", "24.98", "24.97"]);
  // Where the whole numbers differ they stay, and a line at 0 has no rate.
  assert.deepStrictEqual(plain(A.tickRow([0, 10, 20, 30, 40], 10)).map(tick => tick.rate),
    ["", "100", "50", "33", "25"]);
  // Every scale of the page: one number of decimals, each rate the line's own, no two neighbours the same.
  const flat = {min_ms: [39.8, 40.1], p25_ms: [40.2, 40.4], p50_ms: [40.5, 40.7], p75_ms: [40.9, 41.2],
                max_ms: [41.6, 42.4]};
  for (const scale of [A.scaleFit(flat, 196), A.scaleAll(flat, 196), A.scaleLive([34.2, 34.6], [35.1, 35.4], 196),
                       close]) {
    const ticks = plain(scale.ticks).filter(tick => tick.v > 0);
    const decimals = new Set(ticks.map(tick => (tick.rate.split(".")[1] || "").length));
    assert.strictEqual(decimals.size, 1, "one number of decimals on " + scale.kind);
    ticks.forEach((tick, i) => {
      assert.strictEqual(tick.rate, (1000 / tick.v).toFixed([...decimals][0]));
      if (i) assert.notStrictEqual(tick.rate, ticks[i - 1].rate, "the lines at " + ticks[i - 1].v + " and " + tick.v);
    });
  }
});

test("what the lower charts' series say for one stretch", () => {
  const series = {memory: {every_s: 2, t_s: [0.005, 2.007, 4.009], vram_mb: [7582.9, 7583.2, 7585.5],
                           ram_mb: [9545.0, 9549.1, 9553.1]},
                  game: {t_s: [4.923, 9.923], len_s: [5.0, 5.0], fps: [63.0, 64.6], frame_ms: [15.9, 15.5],
                         being_made: [0, 14]}};
  // the newest reading at or before the stretch's end, less than one reading's distance before its start
  assert.strictEqual(A.seriesAt(series, 2, 3).memory.t_s, 2.007);
  assert.strictEqual(A.seriesAt(series, 3, 4).memory.t_s, 2.007);
  assert.strictEqual(A.seriesAt(series, 4, 5).memory.ram_mb, 9553.1);
  assert.strictEqual(A.seriesAt(series, 7, 8).memory, null);          // the newest reading is 3 s before it began
  // the report whose own span holds the stretch's middle
  assert.strictEqual(A.seriesAt(series, 4, 5).game.fps, 63.0);
  assert.strictEqual(A.seriesAt(series, 5, 6).game.being_made, 14);
  assert.deepStrictEqual([A.seriesAt(series, 5, 6).game.from_s, A.seriesAt(series, 5, 6).game.to_s], [4.923, 9.923]);
  assert.strictEqual(A.seriesAt(series, 10, 11).game, null);
  // the edges of a report's own span (t_s - len_s, t_s]: a middle on its stamp is its own, one on its beginning
  // is the report's before it, and nobody's when there is none before (whole numbers: no rounding decides it)
  const whole = {game: {t_s: [5, 10], len_s: [5, 5], fps: [63.0, 64.6], frame_ms: [15.9, 15.5], being_made: [0, 14]}};
  assert.strictEqual(A.seriesAt(whole, 4.5, 5.5).game.fps, 63.0);               // middle 5: the first's stamp
  assert.strictEqual(A.seriesAt(whole, 9.5, 10.5).game.fps, 64.6);              // middle 10: the second's stamp
  assert.strictEqual(A.seriesAt(whole, -0.5, 0.5).game, null);                  // middle 0: where the first begins
  assert.deepStrictEqual(plain(A.seriesAt({}, 0, 1)), {memory: null, game: null});
  assert.deepStrictEqual(plain(A.seriesAt(null, 0, 1)), {memory: null, game: null});
  // the read-out names a value only while its lower chart is ticked
  const found = A.seriesAt(series, 5, 6);
  assert.deepStrictEqual(plain(A.seriesWords(found, [])), []);
  assert.deepStrictEqual(plain(A.seriesWords(found, ["memory", "ram", "rate", "shaders"])),
    ["video memory 7.4 GB", "RAM 9.3 GB", "the game's own frame rate 64.6 fps (its report of 5-10 s)",
     "14 shaders being built (the game's report)"]);
});

test("the stretch length follows the width", () => {
  assert.strictEqual(A.stepFor(60, 900, 5, STEPS), 0.5);        // 120 candles of 7.5 px
  assert.strictEqual(A.stepFor(172, 900, 5, STEPS), 1);
  assert.strictEqual(A.stepFor(1120, 900, 5, STEPS), 10);
  assert.strictEqual(A.stepFor(13, 900, 5, STEPS), 0.1);
  // the ladder is the engine's: a window too long for every step gets the longest, and without a ladder none
  assert.strictEqual(A.stepFor(86400, 900, 5, STEPS), 60);
  assert.strictEqual(A.stepFor(60, 900, 5), null);
  // candles exactly as far apart as asked are far enough: 60 s on 300 px are 5 px a second
  assert.strictEqual(A.stepFor(60, 300, 5, STEPS), 1);
  assert.strictEqual(A.stepFor(60, 299, 5, STEPS), 2);
});

test("the three ways the page asks for a step", () => {
  // a whole pass: one second a candle at every window size, longer only when they would be under 3.5 px apart
  assert.strictEqual(Math.max(1, A.stepFor(60, 830, 3.5, STEPS)), 1);
  assert.strictEqual(Math.max(1, A.stepFor(172, 830, 3.5, STEPS)), 1);
  assert.strictEqual(Math.max(1, A.stepFor(172, 300, 3.5, STEPS)), 5);
  // the whole flight: 19 minutes on 830 px are 5 s a candle
  assert.strictEqual(A.stepFor(1120, 830, 3.5, STEPS), 5);
  // a zoomed window: 13 s on 830 px are a quarter of a second
  assert.strictEqual(A.stepFor(13, 830, 8, STEPS), 0.25);
});

test("the fitted scale cuts what is longer than its top and keeps the boxes in sight", () => {
  const data = {min_ms: [14, 14.2, 14.1, 14.3, 14], p25_ms: [15, 15, 15, 15, 15],
                p50_ms: [15.5, 15.5, 15.6, 15.4, 15.5], p75_ms: [16, 16, 16.1, 16, 16],
                max_ms: [17, 17, 150, 17.2, 17.1]};
  const scale = A.scaleFit(data, 200);
  assert.strictEqual(scale.kind, "usual");
  assert.ok(scale.cut(150) && !scale.cut(17.2));
  assert.ok(scale.y(14) > scale.y(16) && scale.y(150) === scale.y(scale.hi));
  assert.ok(Math.abs(scale.y(15) - scale.y(16)) >= 6);
  const all = A.scaleAll(data, 200);
  assert.strictEqual(all.lo, 0);
  assert.ok(!all.cut(150));
  assert.strictEqual(A.scaleOf("all", data, 200).kind, "all");
  assert.strictEqual(A.scaleOf("usual", data, 200).kind, "usual");
  // a stretch without a frame has no figures (null) and takes no part in the scale
  const holes = {min_ms: [14, null, 14.1], p25_ms: [15, null, 15], p50_ms: [15.5, null, 15.6],
                 p75_ms: [16, null, 16.1], max_ms: [17, null, 18]};
  assert.ok(Number.isFinite(A.scaleFit(holes, 200).hi) && Number.isFinite(A.scaleAll(holes, 200).hi));
});

test("the top of Usual frames: at most one stretch in ten is cut, and a frame on the top itself is not", () => {
  // Twenty stretches whose longest frames rise from 20 to 39 ms: the 90th percentile is 37, the median 29. (The
  // boxes are high enough for the room rule not to bind.)
  const data = {min_ms: [], p25_ms: [], p50_ms: [], p75_ms: [], max_ms: []};
  for (let i = 0; i < 20; i++) {
    data.min_ms.push(10); data.p25_ms.push(12); data.p50_ms.push(14); data.p75_ms.push(16); data.max_ms.push(20 + i);
  }
  const scale = A.scaleFit(data, 200);
  assert.ok(Math.abs(scale.hi - 38.62) < 0.001, "the top is the 90th percentile and a little room: " + scale.hi);
  assert.deepStrictEqual(data.max_ms.filter(v => scale.cut(v)), [39]);
  // exactly on the top is still inside: only what is longer is cut and marked
  assert.strictEqual(scale.cut(scale.hi), false);
  assert.strictEqual(scale.cut(scale.hi + 0.001), true);
});

test("the live chart with measured candles: an ordinary second's longest frame is inside the scale", () => {
  // Ten measured seconds: boxes from 15 to 17 ms, longest frames of 21 to 23 ms, one of 150 ms. The game's own
  // level lines lie at 16 and 31 ms.
  const measured = {min_ms: [], p25_ms: [], p50_ms: [], p75_ms: [], max_ms: []};
  for (let i = 0; i < 10; i++) {
    measured.min_ms.push(13); measured.p25_ms.push(15); measured.p50_ms.push(16); measured.p75_ms.push(17);
    measured.max_ms.push(i === 4 ? 150 : 21 + (i % 3));
  }
  const levels = [16, 31];
  const boxes = A.scaleLive(levels.concat(measured.p25_ms), levels.concat(measured.p75_ms), 220);
  assert.ok(boxes.cut(31.2 + 3), "fitted to the boxes and the level lines alone");
  const scale = A.scaleLive(levels.concat(measured.p25_ms), levels.concat(measured.p75_ms), 220, measured);
  assert.deepStrictEqual(measured.max_ms.filter(v => scale.cut(v)), [150], "only the frame that stands out is cut");
  assert.ok(!scale.cut(31) && scale.lo <= 13 && scale.hi < 60);
  for (const tick of plain(scale.ticks)) assert.strictEqual(Number(tick.label), tick.v);
  // Fast seconds whose longest frames all lie far above their boxes: without the candles' own fit every one of
  // them would wear the sign, which then says nothing.
  const fast = {min_ms: [], p25_ms: [], p50_ms: [], p75_ms: [], max_ms: []};
  for (let i = 0; i < 8; i++) {
    fast.min_ms.push(28); fast.p25_ms.push(30); fast.p50_ms.push(31); fast.p75_ms.push(32); fast.max_ms.push(44 + i);
  }
  const before = A.scaleLive([31].concat(fast.p25_ms), [31].concat(fast.p75_ms), 220);
  assert.strictEqual(fast.max_ms.filter(v => before.cut(v)).length, 8);
  const after = A.scaleLive([31].concat(fast.p25_ms), [31].concat(fast.p75_ms), 220, fast);
  assert.ok(fast.max_ms.filter(v => after.cut(v)).length <= 1);
  // no measured second yet, or none with a frame: the scale is the game's own
  const none = {min_ms: [null], p25_ms: [null], p50_ms: [null], p75_ms: [null], max_ms: [null]};
  assert.strictEqual(A.scaleLive(levels, levels, 220, none).hi, A.scaleLive(levels, levels, 220).hi);
});

test("a pixel finds its stretch, also when the last one is longer", () => {
  const data = {s: [0, 1, 2], len_s: [1, 1, 1.04]};
  assert.strictEqual(A.hit(data, 0.5), 0);
  // a time exactly on a stretch's start belongs to that stretch, not to the one before
  assert.deepStrictEqual([0, 1, 2].map(t => A.hit(data, t)), [0, 1, 2]);
  assert.strictEqual(A.hit(data, -0.001), -1);
  assert.strictEqual(A.hit(data, 2.99), 2);
  assert.strictEqual(A.hit(data, 3.03), 2);
  assert.strictEqual(A.hit(data, 3.2), -1);
  assert.strictEqual(A.xOf(10, 20, 500)(15), 250);
});

test("zooming keeps the place under the pointer and stays inside the pass", () => {
  const view = A.zoom({from: 0, to: 60}, 0.5, 30, 60);
  assert.deepStrictEqual([view.from, view.to], [15, 45]);
  const edge = A.zoom({from: 0, to: 60}, 0.5, 0, 60);
  assert.deepStrictEqual([edge.from, edge.to], [0, 30]);
  const least = A.zoom({from: 20, to: 21}, 0.5, 20.5, 60, 0.5);
  assert.deepStrictEqual([least.from, least.to], [20.25, 20.75]);
  assert.deepStrictEqual(plain(A.zoom({from: 20.25, to: 20.75}, 0.5, 20.5, 60, 0.5)), {from: 20.25, to: 20.75});
  assert.deepStrictEqual(Object.values(A.pan({from: 40, to: 60}, 30, 60)), [40, 60]);
  assert.deepStrictEqual(Object.values(A.pan({from: 10, to: 30}, -4, 60)), [6, 26]);
});

test("words", () => {
  assert.strictEqual(A.span(24, 25), "24-25 s");
  assert.strictEqual(A.span(25, 25.25), "25-25.25 s");
  assert.strictEqual(A.span(24.5, 25), "24.5-25 s");
  assert.strictEqual(A.span(690, 695, true), "11:30-11:35");
  assert.strictEqual(A.count(24000), "24,000");
  assert.strictEqual(A.ms(18.94), "18.9 ms");
  assert.strictEqual(A.fps(null), "-");
  assert.deepStrictEqual(plain(A.headLines("Lost to\nstutters (ms)")), ["Lost to", "stutters (ms)"]);
  assert.deepStrictEqual(plain(A.headLines("Median (ms)")), ["Median", "(ms)"]);
  assert.deepStrictEqual(plain(A.headLines("Stutters")), ["Stutters"]);
  assert.strictEqual(A.headText("Video memory,\nall programs (GB)"), "Video memory, all programs (GB)");
  assert.strictEqual(A.bodyWidth(4), 3);
  assert.strictEqual(A.bodyWidth(10), 6);
  assert.strictEqual(A.bodyWidth(60), 11);
});

// A candles answer of the engine, cut to three stretches of the zone in which shaders were built.
const zone = () => ({
  scope: "pass", from_s: 20.0, to_s: 23.0,
  parts: [{kind: "pass", pass: 4, zone: 2, name: "downtown", measured: true, from_s: 0.0, to_s: 60.04}],
  part: [0, 0, 0], s: [20.0, 21.0, 22.0], len_s: [1.0, 1.0, 1.0], n: [54, 46, 0],
  min_ms: [14.487, 17.585, null], p25_ms: [18.212, 18.077, null], p50_ms: [18.564, 18.667, null],
  p75_ms: [19.221, 19.309, null], max_ms: [19.758, 150.0, null], never_shown: [0, 2, 0], stutters: [0, 1, 0],
  stutter_lost_ms: [0.0, 134.381, 0.0], fps: [54.0, 46.0, null]});

test("the read-out says every figure of a stretch in words", () => {
  const data = zone();
  assert.deepStrictEqual(plain(A.readout(data, 0, null, [])),
    ["20-21 s of zone 2", "54 frames", "longest 19.8 ms", "middle half 18.2-19.2 ms",
     "median 18.6 ms (as a rate: 53.9 fps)", "shortest 14.5 ms", "no stutter"]);
  const scale = {cut: v => v > 30};
  assert.deepStrictEqual(plain(A.readout(data, 1, scale, [])),
    ["21-22 s of zone 2", "46 frames", "longest 150.0 ms (above the scale)", "middle half 18.1-19.3 ms",
     "median 18.7 ms (as a rate: 53.6 fps)", "shortest 17.6 ms", "1 stutter, 134 ms lost", "2 never shown"]);
  assert.deepStrictEqual(plain(A.readout(data, 2, scale, [])), ["22-23 s of zone 2", "no frame in these seconds"]);
  assert.deepStrictEqual(plain(A.readout(data, -1, scale, [])), []);
  // the warm lap is never taken for a measured one
  data.parts[0].measured = false;
  assert.strictEqual(A.readout(data, 0, null, [])[0], "20-21 s of zone 2 (warm lap: not measured)");
  // the lower charts that are ticked add their values; the pane lays the marks answer's series on the data
  data.series = {game: {t_s: [24.923], len_s: [5.0], fps: [51.4], frame_ms: [19.5], being_made: [14]}};
  assert.deepStrictEqual(plain(A.readout(data, 1, null, ["rate", "shaders"]).slice(-2)),
    ["the game's own frame rate 51.4 fps (its report of 20-25 s)", "14 shaders being built (the game's report)"]);
  assert.strictEqual(A.readout(data, 1, null, []).length, 8);
});

test("the read-out of the whole flight says where a stretch lies", () => {
  const flight = {
    scope: "run", from_s: 0.05, to_s: 345.0,
    parts: [{kind: "before", pass: null, zone: null, measured: false, from_s: 0.05, to_s: 55.0},
            {kind: "pass", pass: 1, zone: 1, name: "island-road", measured: false, from_s: 55.0, to_s: 115.04},
            {kind: "between", pass: null, zone: null, measured: false, from_s: 115.04, to_s: 280.0},
            {kind: "pass", pass: 4, zone: 2, name: "downtown", measured: true, from_s: 280.0, to_s: 340.04},
            {kind: "after", pass: null, zone: null, measured: false, from_s: 340.04, to_s: 345.0}],
    part: [0, 1, 2, 3, 4], s: [10.05, 75.0, 120.04, 300.0, 340.04], len_s: [10.0, 10.0, 10.0, 10.0, 4.96],
    n: [334, 640, 600, 600, 100], min_ms: [24, 14, 15, 14, 15], p25_ms: [26, 15, 16, 15, 16],
    p50_ms: [29, 15.5, 16.5, 15.6, 16.6], p75_ms: [32, 16, 17, 16, 17], max_ms: [35, 17, 18, 150, 18],
    never_shown: [0, 0, 0, 0, 0], stutters: [null, 0, null, 2, null], stutter_lost_ms: [null, 0.0, null, 240.4, null]};
  const heads = [0, 1, 2, 3, 4].map(i => A.readout(flight, i, null, [])[0]);
  assert.deepStrictEqual(heads, [
    "0:10-0:20 of the recording: before the first flight, not measured",
    "1:15-1:25 of the recording: zone 1, warm lap, not measured, 20-30 s of the zone",
    "2:00-2:10 of the recording: between two zones, not measured",
    "5:00-5:10 of the recording: zone 2, measured lap, 20-30 s of the zone",
    "5:40-5:45 of the recording: after the last flight, not measured"]);
  // between two flights there is no zone and no stutter rule: nothing is said about stutters
  assert.ok(!A.readout(flight, 2, null, []).some(line => line.includes("stutter")));
  assert.ok(A.readout(flight, 3, null, []).includes("2 stutters, 240 ms lost"));
  assert.ok(A.readout(flight, 1, null, []).includes("no stutter"));
});

test("a timed run is a recording of a scene: no zone, no lap, no flight in its read-out", () => {
  assert.strictEqual(A.timed({mode: "timed"}), true);
  assert.deepStrictEqual([{mode: "route"}, {}, null].map(A.timed), [false, false, false]);
  assert.strictEqual(A.sceneWords({mode: "timed", scene: "Beach"}), "Beach");
  assert.strictEqual(A.sceneWords({mode: "timed", scene: null}), "scene not named");      // as Results says it
  // one recording: the engine's part is a pass of "zone 1", which is no zone of the route
  const data = zone();
  data.mode = "timed";
  data.parts[0].name = "Beach";
  assert.strictEqual(A.readout(data, 0, null, [])[0], "20-21 s of the recording");
  assert.deepStrictEqual(plain(A.readout(data, 2, null, [])),
    ["22-23 s of the recording", "no frame in these seconds"]);
  // the whole run: the countdown before the recording, the recording, and what came after
  const whole = {
    scope: "run", mode: "timed", from_s: 0, to_s: 80,
    parts: [{kind: "before", pass: null, zone: null, measured: false, from_s: 0.03, to_s: 10.0},
            {kind: "pass", pass: 1, zone: 1, name: "Beach", measured: true, from_s: 10.0, to_s: 70.0},
            {kind: "after", pass: null, zone: null, measured: false, from_s: 70.0, to_s: 80.0}],
    part: [0, 1, 2], s: [5, 30, 75], len_s: [5, 5, 5], n: [150, 150, 150], min_ms: [30, 30, 30], p25_ms: [31, 31, 31],
    p50_ms: [32, 32, 32], p75_ms: [33, 33, 33], max_ms: [36, 36, 36], never_shown: [0, 0, 0],
    stutters: [null, 0, null], stutter_lost_ms: [null, 0.0, null]};
  assert.deepStrictEqual([0, 1, 2].map(i => A.readout(whole, i, null, [])[0]), [
    "0:05-0:10 of the run: before the recording, not measured",
    "0:30-0:35 of the run: 20-25 s of the recording",
    "1:15-1:20 of the run: after the recording, not measured"]);
  assert.strictEqual(A.partWords(whole.parts[1], null, null, true), "the recording");
  assert.strictEqual(A.partWords(null, null, null, true), "before the recording, not measured");
  for (const line of [0, 1, 2].map(i => A.readout(whole, i, null, []).join(" "))) {
    assert.ok(!/zone|lap|flight/.test(line), line);
  }
  // a flight of the route reads as before
  delete data.mode;
  assert.strictEqual(A.readout(data, 0, null, [])[0], "20-21 s of zone 2");
});

const CHANGES = {
  faster: {fps_pct: 13.2, p50_pct: -11.7, low_pct: 9.0, word: "faster", marked: false, why: []},
  slower: {fps_pct: -4.1, p50_pct: 4.3, low_pct: -7.2, word: "slower", marked: false, why: []},
  noise: {fps_pct: 0.6, p50_pct: -0.5, low_pct: 1.0, word: "within the noise", marked: false, why: []},
  unclear: {fps_pct: 3.4, p50_pct: -0.2, low_pct: 2.0, word: "no clear change", marked: false, why: []},
  base: {fps_pct: 0.0, p50_pct: 0.0, low_pct: 0.0, word: "the base", marked: false, why: []},
  none: {fps_pct: null, p50_pct: null, low_pct: null, word: null, marked: false,
         why: ["There is nothing to set this row against."]}};

test("a change reads as the engine's word says, never as the page judges the figure", () => {
  assert.strictEqual(A.changeWords(CHANGES.faster), "13.2 % faster than the base");
  assert.strictEqual(A.changeWords(CHANGES.slower), "4.1 % slower than the base");
  assert.strictEqual(A.changeWords(CHANGES.noise), "within the noise (+0.6 %)");
  assert.strictEqual(A.changeWords(CHANGES.unclear),
    "no clear change (+3.4 % in frame rate, but the median frame time does not move with it)");
  assert.strictEqual(A.changeWords(CHANGES.base), "this is the base");
  // A list that stands against something else than the page's base names it.
  assert.strictEqual(A.changeWords(CHANGES.slower, undefined, undefined, "the run before"),
    "4.1 % slower than the run before");
  assert.strictEqual(A.changeWords(CHANGES.noise, undefined, undefined, "the run before"), "within the noise (+0.6 %)");
  assert.strictEqual(A.changeWords(CHANGES.none), "There is nothing to set this row against.");
  assert.strictEqual(A.changeWords(null), "There is nothing to set this against.");
  // a row that shows -2.95 % can be called slower: the engine counts on the slower of the two
  assert.strictEqual(A.changeWords({fps_pct: -2.95, word: "slower"}), "3.0 % slower than the base");
  assert.strictEqual(A.changeMark({fps_pct: -2.95, word: "slower"}), "down");
});

test("a change cell of another figure names its figure: the engine's word judges the frame rate", () => {
  // The word is the frame rate's. Glued to the median's or the 1 % low's figure it said "18.0 % faster" of a 1 %
  // low that fell by 18 %.
  const hitchy = {fps_pct: 9.79, p50_pct: -10.05, low_pct: -18.03, word: "faster", marked: true,
                  why: ["This run is invalid: Compare would leave it out."]};
  assert.strictEqual(A.changeWords(hitchy), "9.8 % faster than the base");
  assert.strictEqual(A.changeWords(hitchy, hitchy.p50_pct, "p50_pct"),
    "median frame time 10.1 % shorter than the base's; by the frame rate: 9.8 % faster than the base");
  assert.strictEqual(A.changeWords(hitchy, hitchy.low_pct, "low_pct"),
    "1 % low 18.0 % lower than the base's; by the frame rate: 9.8 % faster than the base");
  // within the noise, with a 1 % low that moved far: the noise is said of the frame rate, with its own figure
  const calm = {fps_pct: 2.47, p50_pct: -2.4, low_pct: 44.3, word: "within the noise", marked: false, why: []};
  assert.strictEqual(A.changeWords(calm, calm.low_pct, "low_pct"),
    "1 % low 44.3 % higher than the base's; by the frame rate: within the noise (+2.5 %)");
  assert.strictEqual(A.changeWords(calm, calm.p50_pct, "p50_pct"),
    "median frame time 2.4 % shorter than the base's; by the frame rate: within the noise (+2.5 %)");
  assert.strictEqual(A.changeWords(CHANGES.slower, CHANGES.slower.p50_pct, "p50_pct"),
    "median frame time 4.3 % longer than the base's; by the frame rate: 4.1 % slower than the base");
  assert.strictEqual(A.changeWords(CHANGES.unclear, 0.04, "low_pct"), "1 % low the same as the base's; by the "
    + "frame rate: no clear change (+3.4 % in frame rate, but the median frame time does not move with it)");
  assert.strictEqual(A.changeWords(CHANGES.faster, null, "low_pct"),
    "1 % low not known; by the frame rate: 13.2 % faster than the base");
  // the base itself, and nothing to set against, read as in every change cell
  assert.strictEqual(A.changeWords(CHANGES.base, 0, "low_pct"), "this is the base");
  assert.strictEqual(A.changeWords(CHANGES.none, null, "p50_pct"), "There is nothing to set this row against.");
  // the sign stays the word's in every change cell (the design's rule for the median's column)
  assert.strictEqual(A.changeMark(hitchy), "up");
});

test("a change inside the noise says how far the base's own runs lie apart, when that is the reason", () => {
  const against = (runs, spread) => ({kind: "build", runner: "alder", build: "rel-v1.0.0-0a0a0a0a",
                                      build_label: "v1.0.0 (release, exe 0a0a0a0a)", runs, spread_fps_pct: spread,
                                      spread_p50_pct: spread});
  const noise = (pct, base) => ({fps_pct: pct, p50_pct: -pct, low_pct: pct, word: "within the noise", marked: false,
                                 why: [], against: base});
  // one old flight of the base build: a gain of 13 % counts as nothing, and the words say why
  assert.strictEqual(A.spreadWords(noise(13.23, against(3, 32.6))), "the base's 3 runs differ by 32.6 %");
  assert.strictEqual(A.changeWords(noise(13.23, against(3, 32.6))),
    "within the noise (+13.2 %): the base's 3 runs differ by 32.6 %");
  // under the 3 % of the rule itself, with one run, against a run, and for another word: nothing is added
  assert.strictEqual(A.changeWords(noise(0.6, against(4, 2.9))), "within the noise (+0.6 %)");
  assert.strictEqual(A.changeWords(noise(0.6, against(1, null))), "within the noise (+0.6 %)");
  assert.strictEqual(A.changeWords(noise(0.6, {kind: "run", id: "20261201T100000Z-alder-a"})),
    "within the noise (+0.6 %)");
  assert.strictEqual(A.changeWords(noise(0.6, null)), "within the noise (+0.6 %)");
  const faster = Object.assign(noise(61.9, against(8, 47.1)), {word: "faster"});
  assert.strictEqual(A.spreadWords(faster), "");
  assert.strictEqual(A.changeWords(faster), "61.9 % faster than the base");
  assert.strictEqual(A.spreadWords(null), "");
  // A change that is not inside the frame rate's spread is noise by the median frame time's: said without it, a
  // gain of 45 % would read as inside 32.6 %.
  const both = Object.assign(against(3, 32.6), {spread_p50_pct: 47.2});
  assert.strictEqual(A.changeWords(noise(45.54, both)),
    "within the noise (+45.5 %): the base's 3 runs differ by 32.6 %, and by 47.2 % in the median frame time");
  assert.strictEqual(A.changeWords(noise(13.23, both)),
    "within the noise (+13.2 %): the base's 3 runs differ by 32.6 %");
  assert.strictEqual(A.spreadWords(noise(4.0, Object.assign(against(2, 2.0), {spread_p50_pct: 6.5}))),
    "the base's 2 runs differ by 6.5 % in the median frame time");
  // in a cell of another figure the reason stands with the frame rate's words
  assert.strictEqual(A.changeWords(noise(13.23, against(3, 32.6)), 44.3, "low_pct"), "1 % low 44.3 % higher than "
    + "the base's; by the frame rate: within the noise (+13.2 %): the base's 3 runs differ by 32.6 %");
});

test("the sign and the map's step of a change", () => {
  const marks = Object.keys(CHANGES).map(name => A.changeMark(CHANGES[name]));
  assert.deepStrictEqual(marks, ["up", "down", "level", "level", null, null]);
  assert.strictEqual(A.changeMark(null), null);
  const steps = Object.keys(CHANGES).map(name => A.changeStep(CHANGES[name]));
  assert.deepStrictEqual(steps, [3, 1, 0, 0, 0, 0]);
  assert.strictEqual(A.changeStep({fps_pct: -7.2, word: "slower"}), 2);
  assert.strictEqual(A.changeStep({fps_pct: 5.99, word: "faster"}), 1);
  assert.strictEqual(A.changeStep({fps_pct: 6.0, word: "faster"}), 2);
  assert.strictEqual(A.changeStep({fps_pct: -12.0, word: "slower"}), 3);
  assert.strictEqual(A.changeStep(null), 0);
});

const column = (id, type, title, unit) => ({id, title: title || id, unit: unit || null, type, level: "both",
                                            group: "run", better: null});
const COLUMNS = {
  stutters: column("stutters", "number", "Stutters"), fps: column("fps", "number", "Frame rate", "fps"),
  lost: column("stutter_lost_ms", "number", "Time lost to stutters", "ms"),
  date: column("created_utc", "time", "Date (UTC)"), runner: column("runner", "text", "Runner"),
  preset: column("preset", "text", "Preset"), label: column("label", "text", "Label"),
  zones: column("zones", "list", "Zones flown"), warm: column("warm_lap", "bool", "Warm lap"),
  word: column("change_word", "text", "Against the base"), weather: column("cond_weather", "text", "Weather"),
  spark: column("spark_ms", "series", "Frame time along the flight", "ms")};

test("a filter reads as its chip says it, for every condition the editor offers", () => {
  const words = (key, op, value, col) => A.filterWords({key, op, value}, col);
  assert.strictEqual(words("stutters", "ge", 1, COLUMNS.stutters), "Stutters is at least 1");
  assert.strictEqual(words("stutters", "le", 3, COLUMNS.stutters), "Stutters is at most 3");
  assert.strictEqual(words("fps", "between", [40, 60], COLUMNS.fps), "Frame rate (fps) is between 40 and 60");
  assert.strictEqual(words("stutters", "eq", 0, COLUMNS.stutters), "Stutters is exactly 0");
  assert.strictEqual(words("stutters", "unknown", null, COLUMNS.stutters), "Stutters is not known");
  assert.strictEqual(words("created_utc", "ge", "2026-12-01", COLUMNS.date), "Date (UTC) is from 2026-12-01");
  assert.strictEqual(words("created_utc", "le", "2026-12-24", COLUMNS.date), "Date (UTC) is until 2026-12-24");
  assert.strictEqual(words("created_utc", "between", ["2026-12-01", "2026-12-24"], COLUMNS.date),
    "Date (UTC) is between 2026-12-01 and 2026-12-24");
  assert.strictEqual(words("runner", "in", ["alder", "birch"], COLUMNS.runner), "Runner is alder or birch");
  assert.strictEqual(words("preset", "is_not", "b", COLUMNS.preset), "Preset is not b");
  assert.strictEqual(words("label", "contains", "night", COLUMNS.label), "Label contains night");
  assert.strictEqual(words("label", "is", "constructed", COLUMNS.label), "Label is constructed");
  assert.strictEqual(words("label", "unknown", null, COLUMNS.label), "Label is not known");
  assert.strictEqual(words("zones", "has", 3, COLUMNS.zones), "Zones include 3");
  assert.strictEqual(words("zones", "has_not", 6, COLUMNS.zones), "Zones do not include 6");
  assert.strictEqual(words("warm_lap", "is", true, COLUMNS.warm), "Warm lap is yes");
  assert.strictEqual(words("warm_lap", "is", false, COLUMNS.warm), "Warm lap is no");
  // the set of rbench "Slower than the base" filters by the engine's word
  assert.strictEqual(words("change_word", "is", "slower", COLUMNS.word), "Against the base is slower");
  // a head's line break is a blank in running text
  assert.strictEqual(words("stutter_lost_ms", "ge", 100, COLUMNS.lost), "Lost to stutters (ms) is at least 100");
  // a column the page has no head for takes the engine's title; an op the editor does not offer still reads
  assert.strictEqual(words("cond_weather", "contains", "rain", COLUMNS.weather), "Weather contains rain");
  assert.strictEqual(words("fps", "gt", 60, COLUMNS.fps), "Frame rate (fps) is more than 60");
  assert.strictEqual(words("fps", "ge", 60), "Frame rate (fps) is at least 60");
  // every condition has its words, and no kind says one thing twice
  for (const [kind, conditions] of Object.entries(plain(A.CONDITIONS))) {
    assert.strictEqual(new Set(conditions.map(entry => entry[1])).size, conditions.length, kind);
    assert.strictEqual(new Set(conditions.map(entry => entry[0])).size, conditions.length, kind);
  }
});

test("what is wrong with a filter that is being edited", () => {
  const problem = (op, value, col) => A.filterProblem({key: col ? col.id : null, op, value}, col);
  assert.strictEqual(problem("ge", 1, null), "Choose a column.");
  assert.strictEqual(problem("ge", 1, COLUMNS.spark), "Choose a column.");
  assert.strictEqual(problem("ge", "", COLUMNS.stutters), "Type a number.");
  assert.strictEqual(problem("ge", "many", COLUMNS.stutters), "Type a number.");
  assert.strictEqual(problem("between", [40], COLUMNS.fps), "Type a number.");
  assert.strictEqual(problem("between", [60, 40], COLUMNS.fps), "The first number must not be larger than the second.");
  assert.strictEqual(problem("between", [40, 60], COLUMNS.fps), null);
  assert.strictEqual(problem("ge", "1", COLUMNS.stutters), null);
  assert.strictEqual(problem("eq", 0, COLUMNS.stutters), null);
  assert.strictEqual(problem("unknown", null, COLUMNS.stutters), null);
  assert.strictEqual(problem("ge", "", COLUMNS.date), "Give a value.");
  assert.strictEqual(problem("between", ["2026-12-01", ""], COLUMNS.date), "Give a value.");
  assert.strictEqual(problem("le", "2026-12-24", COLUMNS.date), null);
  assert.strictEqual(problem("in", [], COLUMNS.runner), "Give a value.");
  assert.strictEqual(problem("in", ["alder"], COLUMNS.runner), null);
  assert.strictEqual(problem("is_not", "", COLUMNS.preset), "Give a value.");
  assert.strictEqual(problem("contains", "", COLUMNS.label), "Give a value.");
  assert.strictEqual(problem("contains", "night", COLUMNS.label), null);
  assert.strictEqual(problem("unknown", null, COLUMNS.label), null);
  assert.strictEqual(problem("has", null, COLUMNS.zones), "Give a value.");
  assert.strictEqual(problem("has", 3, COLUMNS.zones), null);
  assert.strictEqual(problem("is", undefined, COLUMNS.warm), "Give a value.");
  assert.strictEqual(problem("is", false, COLUMNS.warm), null);
});

test("the page's heads, conditions and filter sets name columns and conditions the engine has", () => {
  const answer = example("columns").answer;
  const byId = new Map(answer.columns.map(entry => [entry.id, entry]));
  for (const id of Object.keys(A.HEADS)) assert.ok(byId.has(id), "the engine has no column " + id);
  for (const id of [...A.NOT_OFFERED, ...A.NOT_FILTERED, ...A.FEW]) assert.ok(byId.has(id), id);
  for (const id of A.FEW) assert.strictEqual(A.kindOf(byId.get(id)), "few", id);
  // every column of the engine has a kind for the editor, but the tiny line; every condition is an op of its type
  for (const entry of answer.columns) {
    const kind = A.kindOf(entry);
    assert.strictEqual(kind === null, entry.type === "series", entry.id);
    for (const [op] of kind ? A.CONDITIONS[kind] : []) {
      assert.ok(answer.ops[entry.type].includes(op), entry.id + " " + op);
    }
    const shown = A.headOf(entry);
    assert.ok(shown.head && A.headLines(shown.head).length <= 2 && Number.isInteger(shown.d), entry.id);
  }
  // the columns shown at first all have a head of the page's own
  for (const id of [...answer.defaults.runs, ...answer.defaults.zones]) assert.ok(A.HEADS[id], id);
  assert.strictEqual(A.SETS.length, 5);
  for (const set of plain(A.SETS)) {
    assert.ok(["runs", "zones"].includes(set.rows) && set.name && set.q === "", set.name);
    assert.deepStrictEqual(set.columns, [], "a set of rbench uses the usual columns");
    assert.ok(set.sort.length >= 1 && set.sort.length <= answer.limits.sort);
    for (const key of set.sort) {
      assert.ok(byId.has(key.key) && ["asc", "desc"].includes(key.dir), set.name + ": " + key.key);
    }
    for (const filter of set.filters) {
      const entry = byId.get(filter.key);
      assert.ok(entry, set.name + ": " + filter.key);
      assert.ok(answer.ops[entry.type].includes(filter.op), set.name + ": " + filter.op);
      assert.ok(set.rows === "zones" || entry.level !== "zone", set.name + ": " + filter.key + " on run rows");
      assert.strictEqual(A.filterProblem(filter, entry), null, set.name);
    }
  }
  const slower = A.SETS[4];
  assert.strictEqual(A.filterWords(slower.filters[0], byId.get("change_word")), "Against the base is slower");
  assert.strictEqual(A.SETS[3].name, "Shaders being built in the measured lap");
  // a head's tooltip: the engine's full name, its sentence, and which way is better
  const reports = byId.get("shader_reports");
  const sentence = "How many of the game's reports in this zone said that shaders were being built.";
  assert.strictEqual(A.columnTip(reports, {shader_reports: sentence}),
    "Reports with shaders being built. " + sentence + " Lower is better.");
  assert.strictEqual(A.columnTip(byId.get("fps"), null), "Frame rate. Higher is better.");
  assert.strictEqual(A.columnTip(byId.get("runner"), {}), "Runner.");
});

test("a figure that is not there: why, where the engine's answer tells it, and else nothing", () => {
  const STATES = {ready: "", not_read: "Not read yet.", none: "No frame file."};
  const flown = {run: "r", zone: null, pass: null, runner: "alder", status: "complete", verdict: "valid",
                 mode: "route", frames_state: "ready", problem: null};
  const usual = {fps: 60.1, p50_ms: 16.4, frames: 3600, stutters: 2, vram_mb: 7000};
  /** row: what differs from a run that was flown well; cells: what differs in the asked cells (undefined: a cell
      that was not asked). */
  const why = (id, row, cells, opts) => {
    const have = Object.assign({}, usual, {[id]: null}, cells);
    return A.whyUnknown(id, Object.assign({}, flown, row), other => have[other],
                        Object.assign({states: STATES}, opts));
  };
  const zone = {zone: 2, pass: 4}, timed = {mode: "timed", scene: "Beach"};
  const bare = {fps: null, p50_ms: null, frames: null, stutters: null};       // the cells of a run without results

  // A run without results. That is told by its figures, never by the frames: with a frame file the page said
  // "rbench has not read this run's frames yet", and nothing at all when they were read.
  const none = "This run has no results, so this is not known.", early = "This run has no results: it ended early.";
  for (const id of ["fps", "p50_ms", "worst_ms", "never_shown_pct", "stutters", "stutter_longest_ms", "spark_ms",
                    "shader_reports", "hitch_longest_ms", "camera", "clean", "start_first_flight_s"]) {
    for (const frames_state of ["ready", "not_read", "none"]) {
      assert.strictEqual(why(id, {verdict: "invalid", frames_state}, bare), none, id);
      for (const status of ["failed", "aborted", "did_not_end"]) {
        assert.strictEqual(why(id, {verdict: "invalid", status, frames_state}, bare), early, `${id} ${status}`);
      }
    }
    assert.strictEqual(why(id, {status: "running", frames_state: "live"}, bare), "This run is still being flown.", id);
  }
  // Where no measured figure was asked nobody knows whether there are results: the frames alone are told. (The table
  // and the lists ask some with every question: A.askedBeside.)
  const alone = {fps: undefined, p50_ms: undefined, frames: undefined};
  assert.strictEqual(why("stutters", {frames_state: "not_read"}, alone), STATES.not_read);
  assert.strictEqual(why("stutters", {status: "aborted"}, alone), null);
  // One frame rate is a result: a run that holds nothing else has results, and why the rest is missing is not known.
  const rate = {fps: 27.8, p50_ms: null, frames: null, stutters: null};
  assert.strictEqual(why("worst_ms", {}, rate), null);
  assert.strictEqual(why("worst_ms", {}, Object.assign({}, rate, {fps: undefined})), null, "not even asked");
  assert.strictEqual(why("stutters", {frames_state: "none"}, rate), STATES.none);

  // The figures that need every frame.
  assert.strictEqual(why("stutters", {frames_state: "not_read"}), STATES.not_read);
  assert.strictEqual(why("spark_ms", {frames_state: "none"}), STATES.none);
  assert.strictEqual(why("stutters", {}), null, "the frames were read and gave none: the page does not know why");
  assert.strictEqual(why("stutter_longest_ms", {}, {stutters: 0}), "There was no stutter, so there is no longest one.");
  assert.strictEqual(why("stutter_longest_ms", {}, {stutters: undefined}), null);
  // No other figure waits for the frames: each of these said that rbench had not read them yet.
  for (const id of ["vram_mb", "memory_looks", "live_asked", "game_reports", "start_world_s", "repeat"]) {
    assert.notStrictEqual(why(id, {frames_state: "not_read"}), STATES.not_read, id);
  }

  // A frame rate alone that is missing, and a zone without a frame.
  assert.strictEqual(why("fps", {}), "Too few frames were recorded to give a frame rate.");
  assert.strictEqual(why("p95_ms", {}), null);
  assert.strictEqual(why("p95_ms", zone, {frames: 0}), "No frame was recorded here.");
  assert.strictEqual(why("stutters", Object.assign({frames_state: "not_read"}, zone), bare), STATES.not_read,
    "a zone's row is made from the results: they are there");

  // Memory: of the run, of a zone, of a run that is older than the readings, of a timed run.
  const older = " Runs made by older versions of rbench have none.";
  assert.strictEqual(why("vram_mb", {}), "This run holds no reading of it." + older);
  assert.strictEqual(why("vram_mb", {status: "aborted"}), "This run holds no reading of it.");
  assert.strictEqual(why("memory_looks", {}), "This run kept no list of its memory readings." + older);
  assert.strictEqual(why("vram_mb", zone), "This run holds no memory reading of this zone.");
  assert.strictEqual(why("memory_looks", timed), "A timed run keeps no list of its memory readings.");
  assert.strictEqual(why("card_share_pct", {}, {card_mb: null}), "This run holds no reading of it." + older);
  assert.strictEqual(why("card_share_pct", {}, {card_mb: 8192, card_used_mb: 400}), null);

  // The game's log.
  const report = "rbench has no report of the game from the measured lap.";
  assert.deepStrictEqual([why("shader_reports", {}), why("hitch_lines", zone)], [report, report]);
  assert.strictEqual(why("shader_reports", {}, {}, {logLater: true}), null, "the note above the table says it then");
  assert.strictEqual(why("hitch_longest_ms", {}, {hitch_lines: 0}),
    "The game reported no hitch, so there is no longest one.");
  // It has reports, as far as the answer tells: "no report of the game" stood beside "24 reports".
  assert.strictEqual(why("hitch_longest_ms", {}, {hitch_lines: undefined}), null);
  assert.strictEqual(why("hitch_longest_ms", {}, {hitch_lines: null}), report);
  assert.strictEqual(why("game_reports", timed), "A timed run keeps no log of the game.");

  // What a run says of itself, and what an empty list means.
  assert.strictEqual(why("label", {}), "This run has no label.");
  assert.strictEqual(why("weather", {}), "No weather was asked for.");
  assert.strictEqual(why("flags", {}), "Nothing unusual was noted.");
  assert.strictEqual(why("job", {}), "No job is noted for this run.");
  assert.deepStrictEqual([why("repeat", {}, {job: null}), why("repeat", {}, {job: "J1"}), why("repeat", {})],
    ["No job is noted for this run.", null, null]);
  assert.strictEqual(why("job", timed), "A timed run belongs to no job.");
  assert.strictEqual(why("cond_lid", {}), "This run's files do not tell.");
  assert.strictEqual(why("fails", {}), "No check failed.");
  assert.strictEqual(why("fails", {verdict: "invalid"}), null, "invalid for another reason, or never checked");
  assert.strictEqual(why("fails", {verdict: "invalid"}, {checks_passed: 12}), "No check failed.");
  assert.deepStrictEqual([why("fails", {verdict: "not_checked"}), why("clean", {verdict: "not_checked"})],
    ["This run was not checked.", "This run was not checked."]);
  assert.deepStrictEqual([why("camera", {}), why("camera", timed)], [null, "A timed run flies no camera path."]);
  assert.strictEqual(why("live_asked", {}), "This run was made before rbench noted this.");
  assert.strictEqual(why("live_asked", {status: "failed"}), null);
  assert.strictEqual(why("live_asked", timed), "The Live view does not follow a timed run.");
  assert.deepStrictEqual([why("run_s", {}), why("run_s", timed)],
    [null, "rbench does not start the game of a timed run."]);
  for (const id of ["start_world_s", "events_lost", "present_modes", "gpu_p50_ms", "a_new_column"]) {
    assert.strictEqual(why(id, {}), null, id + ": the answer does not tell why");
  }
  // A folder the engine could not read: every column.
  for (const id of ["fps", "label", "created_utc", "cond_lid", "vram_mb"]) {
    assert.strictEqual(why(id, {problem: "ValueError: x", runner: null, status: null}, bare),
      "rbench could not read this run's files.", id);
    assert.strictEqual(why(id, {runner: null, status: null, verdict: "invalid"}, bare),
      "rbench could not read this run's files.", id);
  }
});

test("a change that is not there: what the row lacks first, then what it stands against", () => {
  const nothing = "There is nothing to set this row against.";
  const left = "This run is invalid: Compare would leave it out.";
  const why = (row, cells, opts) => A.whyNoChange(Object.assign({run: "r", zone: null, runner: "alder",
    status: "complete", mode: "route", frames_state: "ready", problem: null}, row), id => cells[id], opts);
  const change = (against, said) => ({fps_pct: null, p50_pct: null, low_pct: null, word: null, marked: true,
                                      why: said, against});
  const base = {kind: "build", runner: "alder", build: "b"}, has = {fps: 60.1, p50_ms: 16.4};
  assert.strictEqual(why({change: change(null, [nothing])}, has), nothing);
  // While the engine still reads the runs folder that is not certain; of a timed run it is.
  assert.strictEqual(why({change: change(null, [nothing])}, has, {reading: true}),
    "rbench is still reading the runs: what this stands against may come.");
  const alone = "A timed run is not set against the run or the build before it: choose a run as the base.";
  assert.strictEqual(why({mode: "timed", change: change(null, [alone])}, has, {reading: true}), alone);
  // There is something to stand against, and the row has no figure: "Compare would leave it out" is not the reason.
  assert.strictEqual(why({change: change(base, [left])}, {fps: null, p50_ms: null}),
    "This run has no results, so this is not known.");
  assert.strictEqual(why({status: "running", frames_state: "live", change: change(base, [left])}, {fps: null}),
    "This run is still being flown.");
  assert.strictEqual(why({change: change(base, [left])}, has), "What this stands against has no frame rate.");
  assert.strictEqual(why({zone: 3, change: change(base, ["The base did not fly zone 3."])}, has),
    "The base did not fly zone 3.");
});

test("the entries of the select Base", () => {
  const selected = {run: "20261201T102000Z-alder-a", runner: "alder", build: "rel-v1.1.0-1a1a1a1a",
                    build_label: "v1.1.0 (release, exe 1a1a1a1a)", created_utc: "2026-12-01T10:20:00Z"};
  assert.strictEqual(A.buildWords("alder", "v1.1.0 (release, exe 1a1a1a1a)"), "alder v1.1.0");
  assert.strictEqual(A.buildWords("alder", "alder v1.1.0"), "alder v1.1.0");
  assert.strictEqual(A.buildWords("alder", null), "alder");
  // the first state: the settings hold no base, which is "the build before"
  const first = plain(A.baseChoices(null, null, selected));
  assert.strictEqual(first.value, "build_before");
  assert.deepStrictEqual(first.options, [
    ["build_before", "The build before (same runner)"], ["previous", "The run before (same build)"],
    ["this_run", "This run: alder v1.1.0, 2026-12-01 10:20"], ["this_build", "This build: alder v1.1.0"]]);
  assert.deepStrictEqual(first.bases.this_run, {kind: "run", id: selected.run});
  assert.deepStrictEqual(first.bases.this_build, {kind: "build", runner: "alder", build: "rel-v1.1.0-1a1a1a1a"});
  assert.deepStrictEqual(first.bases.build_before, {kind: "build_before"});
  assert.strictEqual(A.baseChoices({kind: "previous"}, null, null).value, "previous");
  assert.strictEqual(A.baseChoices({kind: "previous"}, null, null).options.length, 2);
  // a run is the base: the engine's answer names it; the selected run is still offered
  const run = {kind: "run", id: "20261201T100000Z-alder-a"};
  const named = {kind: "run", id: run.id, runner: "alder", build: "rel-v1.0.0-0a0a0a0a",
                 build_label: "v1.0.0 (release, exe 0a0a0a0a)", created_utc: "2026-12-01T10:00:00Z"};
  const chosen = plain(A.baseChoices(run, named, selected));
  assert.strictEqual(chosen.value, "run");
  assert.deepStrictEqual(chosen.options.map(entry => entry[1]).slice(2),
    ["Run: alder v1.0.0, 2026-12-01 10:00", "This run: alder v1.1.0, 2026-12-01 10:20", "This build: alder v1.1.0"]);
  assert.deepStrictEqual(chosen.bases.run, run);
  // the selected run is the base itself: it is not offered a second time; before the answer came, its id stands
  const own = plain(A.baseChoices({kind: "run", id: selected.run}, null, selected));
  assert.deepStrictEqual(own.options.map(entry => entry[0]), ["build_before", "previous", "run", "this_build"]);
  assert.strictEqual(own.options[2][1], "Run: " + selected.run);
  // a build is the base
  const build = {kind: "build", runner: "alder", build: "rel-v1.1.0-1a1a1a1a"};
  const understood = Object.assign({build_label: "v1.1.0 (release, exe 1a1a1a1a)", runs: 4}, build);
  const ofBuild = plain(A.baseChoices(build, understood, selected));
  assert.deepStrictEqual(ofBuild.options.map(entry => entry[1]).slice(2),
    ["Build: alder v1.1.0", "This run: alder v1.1.0, 2026-12-01 10:20"]);
  assert.strictEqual(ofBuild.value, "build");
  // while the engine still reads the runs it has no label for the build yet: the build's key stands, nothing breaks
  const unread = plain(A.baseChoices(build, Object.assign({build_label: null, runs: 0}, build), selected));
  assert.deepStrictEqual(unread.options.map(entry => entry[1]).slice(2),
    ["Build: alder rel-v1.1.0-1a1a1a1a", "This run: alder v1.1.0, 2026-12-01 10:20"]);
  assert.strictEqual(unread.value, "build");
});

test("what the chart shows first: the newest run that has a frame file", () => {
  const row = (run, frames_state, zones) => ({key: run, run, zone: null, frames_state, cells: [run, zones]});
  const answer = {columns: [{id: "created_utc"}, {id: "zones"}],
                  data: [row("r4", "live", [1, 2]), row("r3", "none", [1]), row("r2", "not_read", [3, 2]),
                         row("r1", "ready", [1])]};
  assert.deepStrictEqual(plain(A.firstChoice(answer)), {run: "r2", zone: 2});
  answer.data = answer.data.slice(0, 2);
  assert.deepStrictEqual(plain(A.firstChoice(answer)), {run: "r4", zone: 1}, "no run with frames: the newest");
  assert.deepStrictEqual(plain(A.firstChoice({columns: ["created_utc"], data: [row("r1", "ready", null)]})),
    {run: "r1", zone: null});
  assert.strictEqual(A.firstChoice({columns: [], data: []}), null);
  assert.strictEqual(A.firstChoice(null), null);
});

test("a measured pass is flying: from its first event until the game was stopped", () => {
  const job = (status, run) => ({id: "J1", status, current: run});
  const run = passes => ({id: "r", stopped: null, finished: null, passes: new Map(passes)});
  assert.strictEqual(A.measuredFlying(null), false);
  assert.strictEqual(A.measuredFlying(job("running", null)), false);
  assert.strictEqual(A.measuredFlying(job("running", run([]))), false);
  // the warm lap is flying: saves go out
  assert.strictEqual(A.measuredFlying(job("running", run([[1, {pass: 1, measured: false, phase: "flight"}]]))), false);
  const measured = [[1, {pass: 1, measured: false, phase: "finished"}],
                    [2, {pass: 2, measured: true, phase: "started"}]];
  assert.strictEqual(A.measuredFlying(job("running", run(measured))), true);
  // between two measured passes too: the camera is being put at the next zone's start
  const between = [[2, {pass: 2, measured: true, phase: "finished"}]];
  assert.strictEqual(A.measuredFlying(job("running", run(between))), true);
  const stopped = run(measured);
  stopped.stopped = {t: 400};
  assert.strictEqual(A.measuredFlying(job("running", stopped)), false);
  const finished = run(measured);
  finished.finished = {t: 420};
  assert.strictEqual(A.measuredFlying(job("running", finished)), false);
  assert.strictEqual(A.measuredFlying(job("complete", run(measured))), false);
});

test("a clicked row is held where it is while the board above it changes its height", () => {
  const stay = A.stay();
  assert.strictEqual(stay.holding(), false);
  assert.strictEqual(stay.shift([900, 900, 400]), 0, "nothing is held: the page is never moved");
  // The marks of a row: the row itself, the row found again by its key, its part of the board.
  stay.hold([708, 708, 406], 234);
  assert.strictEqual(stay.shift([708, 708, 406]), 0);
  // The chart above became 131 px taller: the page follows by as much.
  assert.strictEqual(stay.shift([838.9, 838.9, 537]), 131);
  assert.strictEqual(stay.scrolled(365, true), true, "the page was put there for the row: it is still held");
  // The chart's answer comes later and the card shrinks: back by as much.
  assert.strictEqual(stay.shift([646, 646, 344]), -62);
  // The list was drawn anew: the clicked element is gone, the row with its key stands for it; without that, its part.
  assert.strictEqual(stay.shift([null, 737.4, 435]), 29);
  assert.strictEqual(stay.shift([null, null, 506]), 100);
  assert.strictEqual(stay.shift([null, null, null]), 0);
  assert.strictEqual(stay.shift([undefined, 708]), 0);
  // A page at its end could not follow all the way: where it was left is not the user's doing, and the place
  // that is wanted stays for the next change.
  assert.strictEqual(stay.scrolled(336, true), true);
  assert.strictEqual(stay.shift([737, 737, 435]), 29);
  assert.strictEqual(stay.scrolled(336.4, false), true, "a part of a pixel is no scroll");
  // The user scrolls the page: the place is theirs now, and a later change of the board moves nothing.
  assert.strictEqual(stay.scrolled(216, false), false);
  assert.deepStrictEqual([stay.holding(), stay.shift([900, 900, 600])], [false, 0]);
  stay.hold([500, null, 300], 0);
  stay.drop();
  assert.deepStrictEqual([stay.holding(), stay.shift([600, null, 400]), stay.scrolled(50, true)], [false, 0, false]);
  // A mark that was not there when the row was clicked is never measured against.
  stay.hold([null, null, 300], 0);
  assert.strictEqual(stay.shift([700, 700, 340]), 40);
});

test("a row of a side list: the list's own box brings it into sight, the page does the rest", () => {
  // "Newest runs" is as tall as the chart beside it. Its rows show between 300 px (under its head) and 664 px; the
  // 16th row is clicked at 712 px, where the list has been moved to before.
  const row = (top, tall = 26) => ({top, bottom: top + tall});
  assert.strictEqual(A.listShift(row(500), {top: 300, bottom: 664}, 500), 0, "in sight where it is wanted: nothing");
  // The chart gets shorter by 219 px and the list with it: it ends at 446 px now, above the row. The box moves
  // by as much as shows the row whole, at its end.
  assert.strictEqual(A.listShift(row(712), {top: 300, bottom: 446}, 712), 292);
  // ... and the page then follows by what is left: A.stay says how far (the row stands 292 px above its place).
  const stay = A.stay();
  assert.strictEqual(stay.wanted(1), null, "nothing is held");
  stay.hold([712.5, 712, 96], 250);
  assert.deepStrictEqual([stay.wanted(0), stay.wanted(1), stay.wanted(2), stay.wanted(3)], [712.5, 712, 96, null]);
  assert.strictEqual(stay.shift([null, 420, 96]), -292);
  // The page could follow all the way: the box stands 292 px lower and the row is where it was clicked.
  assert.strictEqual(A.listShift(row(712), {top: 592, bottom: 738}, stay.wanted(1)), 0);
  // The page was at its top and could not: the row stays at the list's end, in sight.
  assert.strictEqual(A.listShift(row(420), {top: 300, bottom: 446}, stay.wanted(1)), 0);
  // The chart's answer comes and the card is tall again: the box goes back, and the row is where it was clicked.
  assert.strictEqual(A.listShift(row(420), {top: 300, bottom: 664}, 712), -218, "only as far as it is whole in sight");
  assert.strictEqual(A.listShift(row(420), {top: 300, bottom: 764}, 712), -292);
  // A list that was moved while its row was drawn anew goes back by as much (the row is 109 px too high).
  assert.strictEqual(A.listShift(row(467), {top: 300, bottom: 638}, 576), -109);
  // The row is never put under the head that stays, and of a row taller than the box the beginning shows.
  assert.strictEqual(A.listShift(row(320), {top: 300, bottom: 664}, 250), 20);
  assert.strictEqual(A.listShift(row(500, 80), {top: 300, bottom: 360}, 500), 200);
  // Parts of a pixel: the box moves by whole pixels, to the side that shows the row whole.
  assert.strictEqual(A.listShift({top: 712.6, bottom: 738.9}, {top: 300.4, bottom: 446.5}, 712.6), 293);
  assert.strictEqual(A.listShift({top: 310.2, bottom: 336.5}, {top: 300.4, bottom: 446.5}, 250), 9);
  assert.strictEqual(A.listShift({top: 500.3, bottom: 526.6}, {top: 300.4, bottom: 664.5}, 500.6), 0);
  // A mark that was not there when the row was clicked is wanted nowhere: the row is only brought into sight.
  stay.hold([700, null, 96], 0);
  assert.strictEqual(stay.wanted(1), null);
  assert.strictEqual(A.listShift(row(712), {top: 300, bottom: 446}, stay.wanted(1)), 292);
  assert.strictEqual(A.listShift(row(400), {top: 300, bottom: 446}, null), 0);
  stay.drop();
  assert.strictEqual(stay.wanted(0), null);
});
