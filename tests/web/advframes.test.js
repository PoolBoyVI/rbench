// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advframes.js, the card "Frames of one run": what it shows of a run, the step it asks for, how marks share a box,
// what a window keeps of the marks and the lower charts' series, the read-out and the table view. Every answer of
// the engine here is made by the test, in the engine's shapes; no value of an example file is asserted.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain} = require("./load.js");

const RB = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js", "advframes.js"]);
const A = RB.adv, F = A.frames;
const STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60];

/** A run answer: two zones, each flown in the warm lap and in the measured lap. */
const RUN = () => ({run: "20261201T102000Z-alder-a", runner: "alder", passes: [
  {pass: 1, zone: 1, name: "island-road", measured: false, planned_s: 60, duration_s: 60.04},
  {pass: 2, zone: 2, name: "downtown", measured: false, planned_s: 60, duration_s: 60.04},
  {pass: 3, zone: 1, name: "island-road", measured: true, planned_s: 60, duration_s: 60.04},
  {pass: 4, zone: 2, name: "downtown", measured: true, planned_s: 60, duration_s: 60.04}],
  start: [{step: "capture_started", text: "the frame capture started", at_s: -0.002, took_s: null},
          {step: "runner_started", text: "the game was started", at_s: 0.0, took_s: 0.002},
          {step: "hook_ready", text: "the flight code was ready", at_s: 2.998, took_s: 2.998},
          {step: "first_event", text: "the game was in the world", at_s: null, took_s: null},
          {step: "runner_exited", text: "the game had closed", at_s: 342.168, took_s: 2.0}]});

/** A marks answer of one pass: a state that lasted, hitches, a stall, a warning, quarter lines, and the series. */
const MARKS = () => ({left_out: 0, marks: [
  {kind: "checkpoint", source: "route", at_s: 15.0, about: false, text: "a quarter of the flight"},
  {kind: "hitch", source: "game", at_s: 21.448, from_s: 21.328, about: false, ms: 120.0,
   text: "the game reported a hitch of 120 ms; it waited for shaders"},
  {kind: "stall", source: "game", at_s: 25.6, from_s: 25.546, about: false, ms: 54.0,
   text: "a draw waited 54 ms for a shader"},
  {kind: "shaders", source: "game", from_s: 14.923, at_s: 29.923, about: false, count: 3, most: 14,
   text: "the game reported shaders being built in 3 reports in a row, up to 14 at once"},
  {kind: "checkpoint", source: "route", at_s: 30.0, about: false, text: "half of the flight"},
  {kind: "warning", source: "rbench", at_s: 41.3, about: true, text: "WARNING: the window lost the front"},
  {kind: "weather", source: "route", at_s: 44.0, about: false,
   text: "the weather is not the one the flight began with"}],
  sources: {route: {known: true, text: ""}, game: {known: true, text: ""}, rbench: {known: true, text: ""}},
  series: {
    game: {known: true, text: "as the game reports it, about every 5 seconds", t_s: [19.923, 24.923, 29.923, 34.923],
           len_s: [5.0, 5.0, 5.0, 5.0], fps: [66.6, 51.4, 51.8, 64.8], frame_ms: [15.0, 19.5, 19.3, 15.4],
           being_made: [14, 14, 14, 0], draws_dropped: [0, 0, 0, 0]},
    memory: {known: true, text: "", every_s: 2.0, looks: 4, card_mb: 12288.0, t_s: [20.005, 22.007, 24.009, 31.2],
             vram_mb: [7680.0, 7690.0, 7700.0, 7710.0], ram_mb: [9625.6, 9630.0, 9640.0, 9650.0]}}});

/** A candles answer of the measured pass of zone 2: the three seconds 23 to 26. */
const CANDLES = () => ({scope: "pass", from_s: 23.0, to_s: 26.0, span_s: [0.0, 60.04], step_s: 1.0,
  parts: [{kind: "pass", pass: 4, zone: 2, name: "downtown", measured: true, from_s: 0.0, to_s: 60.04}],
  notes: [], part: [0, 0, 0], s: [23.0, 24.0, 25.0], len_s: [1.0, 1.0, 1.0], n: [53, 49, 0],
  min_ms: [17.5, 17.5, null], p25_ms: [18.1, 18.3, null], p50_ms: [18.7, 18.9, null], p75_ms: [19.2, 19.4, null],
  max_ms: [19.7, 106.25, null], mean_ms: [18.7, 20.4, null], never_shown: [0, 2, 0], stutters: [0, 1, 0],
  stutter_lost_ms: [0.0, 90.631, 0.0], fps: [53.0, 49.0, null]});

/** A candles answer of a whole flight, cut to two stretches: one in the measured pass of zone 2, one after it. */
const FLIGHT = () => ({scope: "run", from_s: 0.0, to_s: 1121.5, span_s: [0.0, 1121.5], step_s: 5.0,
  parts: [{kind: "pass", pass: 8, zone: 2, name: "downtown", measured: true, from_s: 669.0, to_s: 729.0},
          {kind: "between", pass: null, zone: null, name: "", measured: false, from_s: 729.0, to_s: 744.0}],
  notes: ["warm lap: not measured"], part: [0, 1], s: [690.0, 730.0], len_s: [5.0, 5.0], n: [335, 160],
  min_ms: [14.0, 24.1], p25_ms: [14.4, 26.9], p50_ms: [14.9, 29.8], p75_ms: [15.3, 32.8], max_ms: [15.8, 35.9],
  mean_ms: [14.9, 29.9], never_shown: [0, 0], stutters: [0, null], stutter_lost_ms: [0.0, null], fps: [67.0, 32.0]});

test("marks closer than 16 px share one box: their letter when of one kind, else their number", () => {
  const xOf = t => t * 10;                                      // ten pixels a second
  const mark = (kind, at_s, more) => Object.assign({kind, at_s, about: false, text: kind}, more);
  const boxes = F.joinMarks([
    mark("hitch", 1.0), mark("hitch", 2.0),                     // 10 px apart, one kind: "H"
    mark("hitch", 5.0), mark("stall", 6.0),                     // two kinds: their number
    mark("shaders", 30.0, {from_s: 9.0}),                       // a state that lasted stands where it began
    mark("checkpoint", 9.2),                                    // a dotted line: no box, and it joins nothing
    mark("hitch", 20.0), mark("hitch", 21.0), mark("hitch", 22.0),
    mark("hitch", 40.0, {about: true})], xOf);
  assert.deepStrictEqual(plain(boxes.map(box => [box.at, box.words, box.marks.length])),
    [[10, "H", 2], [50, "2", 2], [90, "S", 1], [200, "H", 2], [220, "H", 1], [400, "~H", 1]]);
  // A box is counted from its first mark: 20 px from it is a box of its own, also when its neighbour is 10 px away.
  assert.deepStrictEqual(plain(boxes[3].marks.map(item => item.at_s)), [20.0, 21.0]);
  // The rule is the pixels' alone: the same marks, twice as wide, share no box.
  assert.strictEqual(F.joinMarks([mark("hitch", 1.0), mark("hitch", 2.0)], t => t * 20).length, 2);
  assert.strictEqual(F.joinMarks([mark("hitch", 1.0), mark("hitch", 2.0)], t => t * 20, 30).length, 1);
  assert.deepStrictEqual(plain(F.joinMarks([], xOf)), []);
});

test("the lane of stutter ticks is drawn where the boxes are too thin to show filled against hollow", () => {
  assert.strictEqual(F.laneNeeded(830, 60), false);             // a 60 s zone, a second a candle: 9 px boxes
  assert.strictEqual(F.laneNeeded(830, 172), true);             // zone 6: 3 px boxes
  assert.strictEqual(F.laneNeeded(830, 224), true);             // the whole flight in 5 s stretches
  assert.strictEqual(F.laneNeeded(750, 100), false);            // 7.5 px apart
  assert.strictEqual(F.laneNeeded(700, 100), true);             // 7.0 px apart
  assert.strictEqual(F.laneNeeded(830, 0), false);
});

test("what the chart shows of a run: the zone, the lap, the whole flight", () => {
  const run = RUN();
  assert.deepStrictEqual(plain(F.zonesOf(run)), [1, 2]);
  const zone = F.choice(run, "zone", 2, null);
  assert.deepStrictEqual([zone.scope, zone.zone, zone.pass.pass, plain(zone.query), zone.seconds],
    ["zone", 2, 4, {pass: 4}, 60.04]);
  const warm = F.choice(run, "warm", 2, null);
  assert.deepStrictEqual([warm.scope, warm.pass.pass, plain(warm.query)], ["warm", 2, {pass: 2}]);
  // A run's row names no zone: the zone shown last if the run flew it, else its first.
  assert.strictEqual(F.choice(run, "zone", null, 2).zone, 2);
  assert.strictEqual(F.choice(run, "zone", null, 6).zone, 1);
  assert.strictEqual(F.choice(run, "zone", 5, null).zone, 1);
  // The whole flight: its length is what the steps of the start say (the first to the last that was reached).
  const flight = F.choice(run, "flight", 2, null);
  assert.deepStrictEqual([flight.scope, flight.zone, flight.pass, plain(flight.query)],
    ["flight", 2, null, {whole: true}]);
  assert.ok(Math.abs(flight.seconds - 342.17) < 0.001);
  // No warm lap: "Warm lap" shows the measured pass. A zone flown in the warm lap only is shown as that.
  const cold = {passes: run.passes.filter(pass => pass.measured)};
  assert.deepStrictEqual([F.choice(cold, "warm", 1, null).scope, F.choice(cold, "warm", 1, null).pass.pass],
    ["zone", 3]);
  const stopped = {passes: run.passes.slice(0, 2)};
  assert.deepStrictEqual([F.choice(stopped, "zone", 2, null).scope, F.choice(stopped, "zone", 2, null).pass.pass],
    ["warm", 2]);
  // A run that flew nothing has its whole recording and no length the page could know.
  const none = F.choice({passes: [], start: []}, "zone", null, null);
  assert.deepStrictEqual([none.scope, none.zone, none.seconds], ["flight", null, null]);
});

/** The run answers of a run that was stopped after its warm lap, and of one whose game closed in the warm lap: the
    engine lists every pass of the plan, also those that never flew. */
const STOPPED = () => ({run: "20261225T023415Z-alder-a", status: "aborted", passes: [
  {pass: 1, zone: 1, name: "island-road", measured: false, planned_s: 60, duration_s: 15.002, complete: true,
   frames: 444},
  {pass: 2, zone: 1, name: "island-road", measured: true, planned_s: 60, duration_s: null, complete: false,
   frames: null}],
  start: [{step: "runner_started", at_s: 0}, {step: "runner_exited", at_s: 29.693}]});
const FAILED = () => ({run: "20261225T023709Z-birch-a", status: "failed", passes: [
  {pass: 1, zone: 1, name: "island-road", measured: false, planned_s: 60, duration_s: null, complete: false,
   frames: null},
  {pass: 2, zone: 1, name: "island-road", measured: true, planned_s: 60, duration_s: null, complete: false,
   frames: null}],
  start: [{step: "runner_started", at_s: 0}, {step: "runner_exited", at_s: 7.441}]});

test("a pass that is planned and never flew is not what the chart shows", () => {
  // Stopped after the warm lap: the measured pass has no frames ("This run has no pass 2."), the warm lap has.
  const stopped = F.choice(STOPPED(), "zone", 1, null);
  assert.deepStrictEqual([stopped.scope, stopped.pass.pass, plain(stopped.query)], ["warm", 1, {pass: 1}]);
  assert.strictEqual(F.choice(STOPPED(), "warm", 1, null).pass.pass, 1);
  // The game closed in the warm lap: no pass was flown to its end, the whole run still has its frames.
  for (const wanted of ["zone", "warm", "flight"]) {
    const failed = F.choice(FAILED(), wanted, 1, null);
    assert.deepStrictEqual([failed.scope, failed.zone, failed.pass, plain(failed.query)],
      ["flight", 1, null, {whole: true}], wanted);
    assert.ok(Math.abs(failed.seconds - 7.441) < 0.001);
  }
  // Told by `complete`, never by `frames`: a complete run whose frames were never read has no frame count yet.
  const unread = RUN();
  for (const pass of unread.passes) Object.assign(pass, {complete: true, frames: null});
  assert.deepStrictEqual([F.choice(unread, "zone", 2, null).scope, F.choice(unread, "zone", 2, null).pass.pass],
    ["zone", 4]);
  assert.deepStrictEqual([F.choice(unread, "warm", 2, null).scope, F.choice(unread, "warm", 2, null).pass.pass],
    ["warm", 2]);
  assert.deepStrictEqual([true, false, undefined].map(complete => F.flown({complete, duration_s: 60})),
    [true, false, true]);
  assert.deepStrictEqual([F.flown({complete: true, duration_s: null}), F.flown({duration_s: null}), F.flown(null)],
    [true, false, false]);
  // A time frame that has no frames for the zone in view is held, with its reason; the whole run never is.
  assert.strictEqual(F.scopeOff(STOPPED(), "zone", 1), "The measured lap of this zone was not flown.");
  assert.strictEqual(F.scopeOff(STOPPED(), "warm", 1), null);
  assert.strictEqual(F.scopeOff(FAILED(), "zone", 1), "The measured lap of this zone was not flown.");
  assert.strictEqual(F.scopeOff(FAILED(), "warm", 1), "The warm lap of this zone was not flown.");
  assert.strictEqual(F.scopeOff(FAILED(), "flight", 1), null);
  assert.deepStrictEqual(["zone", "warm"].map(id => F.scopeOff(RUN(), id, 2)), [null, null]);
  const cold = {passes: RUN().passes.filter(pass => pass.measured)};
  assert.strictEqual(F.scopeOff(cold, "warm", 1), "This run has no warm lap.");
  assert.strictEqual(F.scopeOff({passes: []}, "zone", null), "This run flew no zone.");
});

/** The run answer of a timed run: one recording of a scene the player named. */
const TIMED = () => ({run: "20261225T001423Z-rbench-fake-game-timed", mode: "timed", scene: "Beach", passes: [
  {pass: 1, zone: 1, name: "Beach", measured: true, planned_s: 60, duration_s: 60.0, complete: true}],
  start: [{step: "capture_started", text: "the frame capture started", at_s: 0, took_s: null},
          {step: "first_event", text: "the countdown began", at_s: 0.0, took_s: 0.0},
          {step: "first_flight", text: "the recording began", at_s: 10.0, took_s: 10.0},
          {step: "finished", text: "the recording ended", at_s: 70.0, took_s: 60.0}]});

test("a timed run: its recording and its whole run, in a recording's words", () => {
  const run = TIMED();
  assert.deepStrictEqual(plain(F.scopesOf(run)), [["zone", "Recording"], ["flight", "Whole run"]]);
  assert.deepStrictEqual(plain(F.scopesOf(RUN())),
    [["zone", "One zone"], ["warm", "Warm lap"], ["flight", "Whole run"]]);
  assert.deepStrictEqual([F.choice(run, "zone", 1, null).scope, F.choice(run, "warm", 1, null).scope,
                          F.choice(run, "flight", 1, null).scope], ["zone", "zone", "flight"]);
  assert.strictEqual(F.scopeOff(run, "zone", 1), null);
  run.passes[0].complete = false;
  assert.strictEqual(F.scopeOff(run, "zone", 1), "The recording of this run did not end.");
  // The card's sentence: a recording, and a whole run that began with the frame capture and a countdown.
  assert.match(F.sentence("candles", 1, "zone", true), /^Each candle is one second of the recording: /);
  const whole = F.sentence("candles", 5, "flight", true);
  assert.match(whole, /^Each candle is 5 seconds of the run: .* from the start of the frame capture to its end\. /);
  assert.match(whole, /Shaded parts are not measured: the countdown and what came after the recording\.$/);
  assert.ok(!/game|zone|warm lap|flight/.test(whole.slice(whole.indexOf("Every frame"))), whole);
  // The steps of the start count from the frame capture's start: the game was running before.
  assert.strictEqual(F.startHead(run), "Since the frame capture started (s)");
  assert.strictEqual(F.startHead(RUN()), "Since the game was started (s)");
  assert.deepStrictEqual(plain(F.startRows(run.start)).map(row => row[0]),
    ["The frame capture started", "The countdown began", "The recording began", "The recording ended"]);
  // Single frames and the table view of the whole run.
  const frames = {scope: "pass", mode: "timed", t_s: [0.28], ms: [35.8], part: [0], stutters: [], never_shown: [],
                  parts: [{kind: "pass", pass: 1, zone: 1, name: "Beach", measured: true}]};
  assert.deepStrictEqual(plain(F.frameWords(frames, 0, null)),
    ["0.28 s of the recording", "one frame of 35.8 ms", "no stutter"]);
  const all = {scope: "run", mode: "timed", t_s: [4.0, 12.5], ms: [33.0, 32.0], part: [0, 1], stutters: [],
               never_shown: [],
               parts: [{kind: "before", zone: null, measured: false, from_s: 0.03, to_s: 10.0},
                       {kind: "pass", zone: 1, name: "Beach", measured: true, from_s: 10.0, to_s: 70.0}]};
  assert.strictEqual(F.frameWords(all, 0, null)[0], "4.00 s of the run (0:04): before the recording, not measured");
  assert.strictEqual(F.frameWords(all, 1, null)[0], "12.50 s of the run (0:13): the recording");
});

test("the step the page asks for: a pass, the whole flight, a zoomed window", () => {
  assert.strictEqual(F.stepOf(60.04, 830, "pass", STEPS), 1);            // a second a candle at every width
  assert.strictEqual(F.stepOf(60.04, 300, "pass", STEPS), 1);
  assert.strictEqual(F.stepOf(172, 830, "pass", STEPS), 1);              // zone 6: 4.8 px apart
  assert.strictEqual(F.stepOf(172, 400, "pass", STEPS), 2);              // only when a second would be too thin
  assert.strictEqual(F.stepOf(19 * 60, 830, "flight", STEPS), 5);
  assert.strictEqual(F.stepOf(13, 830, "window", STEPS), 0.25);
  assert.strictEqual(F.stepOf(2, 830, "window", STEPS), 0.05);
  // What the page cannot know is left to the engine: no length yet, no ladder yet.
  assert.strictEqual(F.stepOf(null, 830, "flight", STEPS), null);
  assert.strictEqual(F.stepOf(60, 830, "flight", []), null);
  // Single frames: at most a quarter as many frames as the plot is wide, never more than the engine gives.
  assert.strictEqual(F.singleFrames(116, 830, 6000), true);
  assert.strictEqual(F.singleFrames(232, 830, 6000), false);
  assert.strictEqual(F.singleFrames(0, 830, 6000), false);
  assert.strictEqual(F.singleFrames(150, 830, 100), false);
});

test("zooming and moving a window stay inside the time frame, wherever it begins", () => {
  const span = [100, 160];
  const zoomed = F.zoomed({from: 100, to: 160}, 0.5, 130, span);
  assert.deepStrictEqual(plain(zoomed), {from: 115, to: 145});           // the place under the line stays
  assert.deepStrictEqual(plain(F.zoomed(zoomed, 4, 130, span)), {from: 100, to: 160});
  let small = {from: 100, to: 160};
  for (let i = 0; i < 12; i++) small = F.zoomed(small, 0.5, 101, span);
  assert.ok(Math.abs((small.to - small.from) - 0.5) < 1e-9, "never shorter than half a second");
  assert.ok(small.from >= 100 && small.to <= 160);
  assert.deepStrictEqual(plain(F.panned({from: 115, to: 145}, 40, span)), {from: 130, to: 160});
  assert.deepStrictEqual(plain(F.panned({from: 115, to: 145}, -40, span)), {from: 100, to: 130});
  // The plot's height follows the window's; in the layout "Chart" it takes what the lower charts leave.
  assert.deepStrictEqual([F.plotHeight("all", 1080, 1), F.plotHeight("all", 900, 1), F.plotHeight("all", 600, 1)],
    [216, 196, 176]);
  assert.ok(F.plotHeight("chart", 1080, 1) > F.plotHeight("chart", 1080, 6));
  assert.strictEqual(F.plotHeight("chart", 600, 6), 200);
});

test("the card's sentence says the step in words", () => {
  assert.match(F.sentence("candles", 1, "zone"), /^Each candle is one second of the flight: /);
  assert.match(F.sentence("candles", 0.25, "zone"), /^Each candle is a quarter of a second of the flight: /);
  // The whole run is not "the flight": a flight is one pass through one zone, as the steps of the start say it.
  assert.match(F.sentence("candles", 5, "flight"), /^Each candle is 5 seconds of the run: .* Shaded parts are not /);
  assert.match(F.sentence("candles", 5, "flight"), /Every frame of the recording, from the start of the game to /);
  assert.match(F.sentence("line", 1, "zone"), /^The line is the median frame time, second by second \(half /);
  assert.match(F.sentence("line", 0.5, "warm"),
    /in steps of half a second .* The warm lap is flown before measuring\./);
  assert.match(F.sentence("frames", null, "zone"), /^Every dot is one frame\./);
  assert.match(F.sentence("candles", 1, "zone"), /A filled box holds a stutter\. Shorter is better\.$/);
});

test("a run with a file rbench cannot use: it is there, and its marks say why they are missing", () => {
  const error = (status, extra) => Object.assign(new RB.ApiError(status, {error: Object.assign(
    {code: "not_found", message: "the engine's sentence"}, extra)}, "GET", "/api/advanced/runs/x"), {});
  const odd = error(404, {unusable: true});
  // 404 alone is a run whose folder is gone: the selection is dropped. This run is there.
  assert.deepStrictEqual([F.gone(error(404)), F.gone(odd), F.gone(error(409)), F.gone(null)],
                         [true, false, false, false]);
  // Marks that did not come: no word for a hiccup, the engine's sentence for a run whose files are odd.
  assert.deepStrictEqual(plain(F.withoutMarks(odd)), {problem: "the engine's sentence"});
  assert.strictEqual(F.withoutMarks(error(404)), null);
  assert.strictEqual(F.withoutMarks(new Error("offline")), null);
  // What stands in the marks' place is read like an answer without marks.
  const cut = F.inWindow(F.withoutMarks(odd), 0, 60, []);
  assert.deepStrictEqual(plain([cut.marks, cut.letters, cut.quarters]), [[], [], false]);
});

test("the change against the base, as the line above the chart says it", () => {
  const build = {kind: "build", runner: "alder", build: "rel-v1.0.0-0a0a0a0a",
                 build_label: "v1.0.0 (release, exe 0a0a0a0a)", runs: 4};
  const faster = {fps_pct: 9.8, word: "faster", marked: false, why: [], against: build};
  assert.strictEqual(F.changeLine(faster), "9.8 % faster than the base (build alder v1.0.0, median of 4 runs).");
  assert.strictEqual(F.changeLine(Object.assign({}, faster, {against: Object.assign({}, build, {runs: 1})})),
    "9.8 % faster than the base (build alder v1.0.0, 1 run).");
  const run = {kind: "run", id: "20261201T100000Z-alder-a", runner: "alder",
               build_label: "v1.0.0 (release, exe 0a0a0a0a)", created_utc: "2026-12-01T10:00:00Z"};
  assert.strictEqual(F.changeLine({fps_pct: -4.1, word: "slower", marked: true, against: run,
                                   why: ["Compare would not rank these two together. They differ in: zones."]}),
    "4.1 % slower than the base (run alder v1.0.0, 2026-12-01 10:00). "
    + "Compare would not rank these two together. They differ in: zones.");
  // The word is the engine's; a word that is no direction names the base after it.
  assert.strictEqual(F.changeLine({fps_pct: 0.6, word: "within the noise", marked: false, why: [], against: build}),
    "Within the noise (+0.6 %), against the base (build alder v1.0.0, median of 4 runs).");
  // Inside the noise because the base's own runs lie far apart: a sentence of its own says how far.
  const wide = Object.assign({}, build, {runs: 3, spread_fps_pct: 32.6, spread_p50_pct: 30.1});
  assert.strictEqual(F.changeLine({fps_pct: 13.23, word: "within the noise", marked: false, why: [], against: wide}),
    "Within the noise (+13.2 %), against the base (build alder v1.0.0, median of 3 runs). "
    + "The base's 3 runs differ by 32.6 %.");
  // ... and by the median frame time's spread, where the change is not inside the frame rate's.
  const median = Object.assign({}, wide, {spread_p50_pct: 47.2});
  assert.strictEqual(F.changeLine({fps_pct: 45.54, word: "within the noise", marked: false, why: [], against: median}),
    "Within the noise (+45.5 %), against the base (build alder v1.0.0, median of 3 runs). "
    + "The base's 3 runs differ by 32.6 %, and by 47.2 % in the median frame time.");
  const tight = Object.assign({}, build, {spread_fps_pct: 1.4, spread_p50_pct: 1.2});
  assert.strictEqual(F.changeLine({fps_pct: 0.6, word: "within the noise", marked: false, why: [], against: tight}),
    "Within the noise (+0.6 %), against the base (build alder v1.0.0, median of 4 runs).");
  assert.strictEqual(F.changeLine(Object.assign({}, faster, {against: wide})),
    "9.8 % faster than the base (build alder v1.0.0, median of 3 runs).");
  assert.strictEqual(F.changeLine({word: "the base", marked: false, why: []}), "This is the base.");
  // A card is no row: the engine's sentence for a row without a base reads as the page's own above the chart.
  assert.strictEqual(F.changeLine({word: null, marked: false, why: ["There is nothing to set this row against."]}),
    "There is nothing to set this against.");
  assert.strictEqual(F.changeLine(null), "There is nothing to set this against.");
  // Another sentence of the engine stands as it came.
  assert.strictEqual(F.changeLine({word: null, marked: true, why: ["The base did not fly zone 3."]}),
    "The base did not fly zone 3.");
  // The run's line takes the preset and the change from the run's row of a table answer.
  const answer = {columns: [{id: "created_utc"}, {id: "preset"}], data: [
    {run: "other", cells: ["2026-12-01T10:00:00Z", "b"], change: null},
    {run: "20261201T102000Z-alder-a", cells: ["2026-12-01T10:20:00Z", "a"], change: faster}]};
  assert.deepStrictEqual(plain(F.rowOf(answer, "20261201T102000Z-alder-a")), {preset: "a", change: plain(faster)});
  assert.strictEqual(F.rowOf(answer, "20261201T999999Z-alder-a"), null);
  assert.strictEqual(F.rowOf(null, "x"), null);
});

test("marks and series cut to a window", () => {
  const cut = F.inWindow(MARKS(), 20, 30, []);
  // In the window, or reaching into it; in the order they begin (the lane's order).
  assert.deepStrictEqual(plain(cut.marks.map(mark => mark.kind)), ["shaders", "hitch", "stall", "checkpoint"]);
  assert.strictEqual(cut.quarters, true);
  assert.deepStrictEqual(plain(cut.letters.map(item => [item.letter, item.name, item.shown])),
    [["S", "shaders being built", true], ["H", "hitch the game reported", true], ["W", "waited for a shader", true]]);
  // The game's reports whose own span meets the window; the memory readings inside it.
  assert.deepStrictEqual(plain(cut.series.game.t_s), [24.923, 29.923, 34.923]);
  assert.deepStrictEqual(plain(cut.series.game.being_made), [14, 14, 0]);
  assert.strictEqual(cut.series.game.text, "as the game reports it, about every 5 seconds");
  assert.deepStrictEqual(plain(cut.series.memory.t_s), [20.005, 22.007, 24.009]);
  assert.deepStrictEqual(plain(cut.series.memory.ram_mb), [9625.6, 9630.0, 9640.0]);
  assert.strictEqual(cut.series.memory.every_s, 2.0);
  // A window without a mark, and a run whose memory was not read over the flight (no lists): as they come.
  const late = F.inWindow(MARKS(), 50, 60, []);
  assert.deepStrictEqual([late.marks.length, late.letters.length, late.quarters], [0, 0, false]);
  const old = {marks: [], series: {game: {known: false, text: "This run has no log of the game."},
                                   memory: {known: false, peaks: {vram_mb: 7350.0}, text: "Only the highest."}}};
  assert.deepStrictEqual(plain(F.inWindow(old, 0, 60, []).series), plain(old.series));
  assert.deepStrictEqual(plain(F.inWindow(null, 0, 60).series), {game: null, memory: null});
  // A state that lasted counts wherever it reaches in; a moment only where it lies.
  const lasting = {kind: "shaders", from_s: 14.9, at_s: 29.9};
  assert.deepStrictEqual([F.touches(lasting, 20, 21), F.touches(lasting, 29.9, 31), F.touches(lasting, 30, 31)],
    [true, true, false]);
  const moment = {kind: "hitch", at_s: 21.0};
  assert.deepStrictEqual([F.touches(moment, 20, 21), F.touches(moment, 21, 22)], [false, true]);
});

test("the kinds switched off are not drawn, and can be switched on again", () => {
  const cut = F.inWindow(MARKS(), 0, 60, ["hitch", "warning"]);
  assert.ok(!cut.marks.some(mark => mark.kind === "hitch" || mark.kind === "warning"));
  assert.deepStrictEqual(plain(cut.marks.map(mark => mark.kind)),
    ["shaders", "checkpoint", "stall", "checkpoint", "weather"]);          // the quarter lines have no switch
  const letters = Object.fromEntries(cut.letters.map(item => [item.letter, item]));
  assert.strictEqual(letters.H.shown, false);                   // named, so that its chip can switch it on again
  assert.strictEqual(letters.S.shown, true);
  // One letter for several kinds: shown while one of them is; its chip names them together.
  assert.deepStrictEqual(plain(letters["!"]), {letter: "!", name: "warning (the read-out says of what)",
                                               kinds: ["warning", "weather"], shown: true});
  assert.strictEqual(F.inWindow(MARKS(), 0, 60, ["warning", "weather"]).letters.find(item => item.letter === "!").shown,
    false);
  assert.deepStrictEqual(plain(F.kindsOf("!")), ["warning", "weather", "route_error", "route_wait"]);
  assert.deepStrictEqual(plain(F.kindsOf("H")), ["hitch"]);
  // A kind the page does not know is neither drawn nor named.
  const odd = F.inWindow({marks: [{kind: "new_kind", at_s: 3}]}, 0, 60, []);
  assert.deepStrictEqual([odd.marks.length, odd.letters.length], [0, 0]);
});

test("a window of the candles keeps the stretches whose middle lies in it", () => {
  const all = Object.assign(CANDLES(), {series: {game: null, memory: null}});
  const cut = F.cut(all, 23.6, 25.2);
  assert.deepStrictEqual(plain(cut.s), [24.0]);
  assert.deepStrictEqual([cut.from_s, cut.to_s, cut.step_s], [23.6, 25.2, 1.0]);
  for (const name of ["part", "len_s", "n", "min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms",
                      "never_shown", "stutters", "stutter_lost_ms", "fps"]) {
    assert.strictEqual(cut[name].length, 1, name);
  }
  assert.strictEqual(cut.parts.length, 1);                      // what is not a list of the stretches stays whole
  assert.deepStrictEqual(plain(all.s), [23.0, 24.0, 25.0], "the answer itself is not changed");
  assert.deepStrictEqual(plain(F.cut(all, 0, 60).s), [23.0, 24.0, 25.0]);
  assert.deepStrictEqual(plain(F.cut(all, 40, 50).s), []);
  // By the middle, at both ends: a stretch whose middle is the window's edge is in, one that only reaches in is out.
  assert.deepStrictEqual(plain(F.cut(all, 23.5, 25.5).s), [23.0, 24.0, 25.0]);
  assert.deepStrictEqual(plain(F.cut(all, 23.51, 25.49).s), [24.0]);
  assert.deepStrictEqual(plain(F.cut(all, 23.2, 24.7).s), [23.0, 24.0]);
});

test("the read-out of a stretch, and of a whole-flight stretch", () => {
  const marks = F.inWindow(MARKS(), 0, 60, []).marks;
  const candles = Object.assign(CANDLES(), {series: MARKS().series});
  const found = F.readOf(candles, 1, {cut: v => v > 30}, ["memory", "ram", "rate", "shaders"], marks);
  assert.deepStrictEqual(plain(found.lines), ["24-25 s of zone 2", "49 frames", "longest 106.3 ms (above the scale)",
    "middle half 18.3-19.4 ms", "median 18.9 ms (as a rate: 52.9 fps)", "shortest 17.5 ms", "1 stutter, 91 ms lost",
    "2 never shown", "video memory 7.5 GB", "RAM 9.4 GB",
    "the game's own frame rate 51.4 fps (its report of 20-25 s)", "14 shaders being built (the game's report)"]);
  assert.deepStrictEqual(plain(found.marks.map(mark => mark.kind)), ["shaders"]);     // no quarter line in words
  const empty = F.readOf(candles, 2, null, [], marks);
  assert.deepStrictEqual(plain(empty.lines), ["25-26 s of zone 2", "no frame in these seconds"]);
  assert.deepStrictEqual(plain(empty.marks.map(mark => mark.kind)), ["shaders", "stall"]);
  // The whole flight: minutes and seconds of the recording, the zone and its lap, the seconds of the zone.
  const flight = FLIGHT();
  const inZone = F.readOf(flight, 0, null, [], []);
  assert.strictEqual(inZone.lines[0], "11:30-11:35 of the recording: zone 2, measured lap, 21-26 s of the zone");
  assert.ok(inZone.lines.includes("no stutter"));
  const between = F.readOf(flight, 1, null, [], []);
  assert.strictEqual(between.lines[0], "12:10-12:15 of the recording: between two zones, not measured");
  assert.ok(!between.lines.some(line => line.includes("stutter")), "between two flights there is no stutter rule");
  // A mark's sentence: the engine's text with a capital and a full stop; "About here: " when placed only roughly.
  assert.strictEqual(F.markSentence(marks[0]),
    "The game reported shaders being built in 3 reports in a row, up to 14 at once.");
  assert.strictEqual(F.markSentence({text: "WARNING: the window lost the front", about: true}),
    "About here: WARNING: the window lost the front.");
  assert.strictEqual(F.markSentence({text: "It ends already.", about: false}), "It ends already.");
  // Only rbench's own line leaves its count open; a line of the game's log is shown as it was written.
  assert.strictEqual(F.markSentence({source: "rbench", text: "the game is in the world (6 accept(s) sent)"}),
    "The game is in the world (6 accepts sent).");
  assert.strictEqual(F.markSentence({source: "game", text: "a warning of the game: 2 draw(s) wait"}),
    "A warning of the game: 2 draw(s) wait.");
});

test("the wheel zooms by the distance it turned, not by the number of its events", () => {
  // One notch of a mouse wheel (100 px) is a fifth, as before.
  assert.strictEqual(F.wheelZoom(100, 0), 1.25);
  assert.ok(Math.abs(F.wheelZoom(-100, 0) - 0.8) < 1e-12);
  // A precision touchpad: twenty events of 3 px for one short move are 60 px, less than one notch. One full step
  // an event took a zone of 60 s down to 0.7 s (0.8 twenty times over).
  let length = 60;
  for (let n = 0; n < 20; n++) length *= F.wheelZoom(-3, 0);
  assert.ok(Math.abs(length / 60 - Math.pow(1.25, -0.6)) < 1e-9 && length > 52, "60 s became " + length + " s");
  // One event never counts for more than a notch (a wheel that spins free), whatever its unit.
  assert.deepStrictEqual([F.wheelNotches(480, 0), F.wheelNotches(-480, 0)], [1, -1]);
  // lines (three are a notch), pages
  assert.deepStrictEqual([F.wheelNotches(3, 1), F.wheelNotches(1, 2), F.wheelNotches(-1, 2)], [1, 1, -1]);
  assert.ok(Math.abs(F.wheelNotches(1, 1) - 1 / 3) < 1e-12);
  assert.deepStrictEqual([F.wheelNotches(0, 0), F.wheelNotches(undefined, 0), F.wheelZoom(0, 0)], [0, 0, 1]);
});

test("what the legend explains of the lane's boxes besides the letters, and which notes the run's line shows", () => {
  const x = t => t * 10;                                  // 10 px a second
  const at = (kind, at_s, about) => ({kind, at_s, about: !!about, text: kind});
  // one kind in a box: its letter; several kinds close together: their number; a rough mark: "~"
  assert.deepStrictEqual(plain(F.boxKinds(F.joinMarks([at("hitch", 1), at("hitch", 1.5), at("stall", 9)], x))),
    {number: false, rough: false});
  assert.deepStrictEqual(plain(F.boxKinds(F.joinMarks([at("hitch", 1), at("stall", 1.5)], x))),
    {number: true, rough: false});
  assert.deepStrictEqual(plain(F.boxKinds(F.joinMarks([at("note", 1, true), at("stall", 9)], x))),
    {number: false, rough: true});
  assert.deepStrictEqual(plain(F.boxKinds(F.joinMarks([at("note", 1, true), at("start_step", 1.2)], x))),
    {number: true, rough: true});
  assert.deepStrictEqual(plain(F.boxKinds([])), {number: false, rough: false});
  assert.deepStrictEqual(plain(F.boxKinds(null)), {number: false, rough: false});
  // "warm lap: not measured" is a tag of the run's line in the warm lap. In the whole run, where the engine sends
  // the note for every run with a warm lap, it would mark the whole view; the plot labels each lap there.
  const note = "warm lap: not measured";
  assert.deepStrictEqual(plain(F.notesOf({scope: "pass", notes: [note]})), [note]);
  assert.deepStrictEqual(plain(F.notesOf({scope: "run", notes: [note]})), []);
  assert.deepStrictEqual(plain(F.notesOf({scope: "pass", notes: []})), []);
  assert.deepStrictEqual([plain(F.notesOf(null)), plain(F.notesOf({scope: "pass"}))], [[], []]);
});

test("the rows of the table view, with the lower charts' series and the marks' sentences", () => {
  const marks = F.inWindow(MARKS(), 0, 60, ["stall"]).marks;
  const table = F.tableOf(Object.assign(CANDLES(), {series: MARKS().series}), marks);
  const head = table.head.map(cell => typeof cell === "string" ? cell : cell.text);
  assert.deepStrictEqual(plain(head), ["Seconds", "Frames", "Shortest (ms)", "Middle half from (ms)", "Median (ms)",
    "Middle half to (ms)", "Longest (ms)", "Stutters", "Lost to stutters (ms)", "Never shown", "Frame rate (fps)",
    "Video memory (GB)", "RAM (GB)", "Game's own frame rate (fps)", "Shaders being built", "Marks"]);
  const rows = table.rows.map(row => row.map(cell => typeof cell === "string" ? cell : cell.text));
  assert.deepStrictEqual(plain(rows[1]), ["24-25 s", "49", "17.5", "18.3", "18.9", "19.4", "106.3", "1", "91", "2",
    "49.0", "7.5", "9.4", "51.4", "14",
    "S: The game reported shaders being built in 3 reports in a row, up to 14 at once."]);
  // A stretch without a frame: a dash for every figure it does not have; the stall is switched off.
  assert.deepStrictEqual(plain(rows[2].slice(0, 7)), ["25-26 s", "0", "-", "-", "-", "-", "-"]);
  assert.strictEqual(rows[2][10], "-");
  assert.ok(!rows[2][15].includes("W:"));
  assert.ok(table.rows.every(row => row.length === table.head.length));
  // Without series (a run without a log of the game, readings not in this part): dashes, not zeros.
  const bare = F.tableOf(CANDLES(), []).rows[0].map(cell => typeof cell === "string" ? cell : cell.text);
  assert.deepStrictEqual(plain(bare.slice(11)), ["-", "-", "-", "-", ""]);
  // The whole flight: the time of the recording, and where the stretch lies.
  const flight = F.tableOf(FLIGHT(), []);
  assert.deepStrictEqual(plain(flight.head.slice(0, 2)), ["Time of the recording", "Part of the run"]);
  assert.deepStrictEqual(plain(flight.rows.map(row => row.slice(0, 2))),
    [["11:30-11:35", "zone 2, measured lap, 21-26 s of the zone"], ["12:10-12:15", "between two zones, not measured"]]);
  assert.strictEqual(flight.rows[1][8].text, "-", "no stutter count between two flights");
});

test("single frames: the read-out and the table view", () => {
  const frames = {scope: "pass", from_s: 27.0, to_s: 27.5,
    parts: [{kind: "pass", pass: 4, zone: 2, name: "downtown", measured: true, from_s: 0.0, to_s: 60.04}],
    t_s: [27.0871, 27.2621, 27.2801], ms: [18.5, 175.0, 18.0], part: [0, 0, 0], stutters: [1], never_shown: [2],
    notes: []};
  const scale = {cut: v => v > 30};
  assert.deepStrictEqual(plain(F.frameWords(frames, 1, scale)),
    ["27.26 s of zone 2", "one frame of 175.0 ms (above the scale)", "a stutter"]);
  assert.deepStrictEqual(plain(F.frameWords(frames, 2, scale)),
    ["27.28 s of zone 2", "one frame of 18.0 ms", "no stutter", "never shown"]);
  const warm = Object.assign({}, frames, {parts: [Object.assign({}, frames.parts[0], {measured: false})]});
  assert.strictEqual(F.frameWords(warm, 0, scale)[0], "27.09 s of zone 2 (warm lap: not measured)");
  // In the whole flight: the second of the recording; outside a zone there is no stutter rule.
  const flight = {scope: "run", parts: [{kind: "before", zone: null, measured: false, from_s: 0.05, to_s: 55.0},
                                        {kind: "pass", zone: 1, measured: false, from_s: 55.0, to_s: 115.0}],
                  t_s: [54.9, 690.5], ms: [30.1, 15.0], part: [0, 1], stutters: [], never_shown: []};
  assert.deepStrictEqual(plain(F.frameWords(flight, 0, null)),
    ["54.90 s of the recording (0:55): before the first flight, not measured", "one frame of 30.1 ms"]);
  assert.deepStrictEqual(plain(F.frameWords(flight, 1, null)),
    ["690.50 s of the recording (11:31): zone 1, warm lap, not measured", "one frame of 15.0 ms", "no stutter"]);
  // The table view: a row a frame; a mark stands in the row of the frame it fell into.
  const hitch = {kind: "hitch", at_s: 27.262, from_s: 27.122, about: false,
                 text: "the game reported a hitch of 140 ms; it waited for shaders"};
  const table = F.frameTable(frames, [hitch]);
  const rows = table.rows.map(row => row.map(cell => typeof cell === "string" ? cell : cell.text));
  assert.deepStrictEqual(plain(table.head.map(cell => typeof cell === "string" ? cell : cell.text)),
    ["Second", "Frame time (ms)", "Stutter", "Never shown", "Marks"]);
  assert.deepStrictEqual(plain(rows), [
    ["27.087", "18.5", "", "", ""],
    ["27.262", "175.0", "yes", "", "H: The game reported a hitch of 140 ms; it waited for shaders."],
    ["27.280", "18.0", "", "yes", ""]]);
});

test("the steps of the start: one decimal, a dash where the engine has no figure", () => {
  assert.deepStrictEqual(plain(F.startRows(RUN().start)), [
    ["The frame capture started", "0.0", "-"],                  // -0.002 s is not "-0.0"
    ["The game was started", "0.0", "0.0"],
    ["The flight code was ready", "3.0", "3.0"],
    ["The game was in the world", "-", "-"],                    // a step that was not reached
    ["The game had closed", "342.2", "2.0"]]);
  assert.deepStrictEqual(plain(F.startRows(null)), []);
});

test("the card registers itself and touches nothing while it loads", () => {
  assert.strictEqual(A.panes.frames.title, "Frames of one run");
  assert.strictEqual(typeof A.panes.frames.mount, "function");
  // Every kind of mark of the page has a letter or is the dotted quarter line: the legend can name each.
  for (const [kind, entry] of Object.entries(A.MARKS)) assert.ok(entry.letter || kind === "checkpoint", kind);
});
