// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advlive.js: what the Live view does with the answers of GET /api/advanced/live, when it asks again, and how it
// words what came. Every answer here is constructed; the example files are only held to their shape.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const {load, plain, example, WEB} = require("./load.js");

const RB = load(["app.js", "charts.js", "advcore.js", "advlive.js"]);
const live = RB.adv.live;
const RUN = "20261224T080000Z-alder-a";
const NB = "\u00a0";
const stretch = (seq, s, more) => Object.assign(
  {seq, kind: "stretch", source: "game", pass: 2, s, run_s: 100 + s, len_s: 5, n: 150, fps: 30, mean_ms: 33.3,
   min_ms: 30, p25_ms: null, p50_ms: 33.3, p75_ms: null, p95_ms: 36.7, p99_ms: 40, max_ms: 46.7, never_shown: null,
   stutters: 0, stutter_lost_ms: null, draws: 3600, being_made: 0, draws_dropped: 0}, more);
const measured = (seq, s, more) => stretch(seq, s, Object.assign(
  {source: "measured", len_s: 1, n: 30, p25_ms: 32.1, p75_ms: 34.9, p95_ms: null, p99_ms: null, never_shown: 2,
   stutters: 1, stutter_lost_ms: 13.4, draws: null, being_made: null, draws_dropped: null}, more));
const hitch = (seq, at, ms, more) => Object.assign(
  {seq, kind: "hitch", source: "game", pass: 2, s: at - ms / 1000, run_s: 100 + at, len_s: ms / 1000, ms,
   shaders: false}, more);
const stall = (seq, at, ms) => hitch(seq, at, ms, {kind: "stall", shaders: true});
const look = (seq, s, more) => Object.assign(
  {seq, kind: "memory", source: "counters", pass: 2, s, run_s: 100 + s, len_s: 0, vram_mb: 7232, card_used_mb: 8256,
   ram_mb: 9280, private_mb: 12352}, more);
const PASS = {pass: 2, zone: 1, name: "island-road", measured: true, planned_s: 60, window_s: 6, phase: "half",
              flight_s: null, elapsed_s: 3.02};
const row = (pass, more) => Object.assign(
  {pass, zone: pass, name: pass === 1 ? "island-road" : "downtown", measured: true, planned_s: 60, window_s: 60,
   phase: null, flight_s: null, game_reports: 0, game_fps: null, shader_reports: null, shader_most: null,
   hitch_lines: 0, hitch_longest_ms: null, stall_lines: 0}, more);
const answer = (points, more) => Object.assign(
  {schema: "rbench-advanced-live-1", state: "flying", job: "J20261224T080000Z", run: RUN, practice: true, speed: 10,
   capture: "fake", estimate_left_s: null, run_s: 109, pass: PASS, passes: [], game: {lines: 2, lag_ms: 20},
   memory: {card_mb: 12288}, frames: {state: "off", note: null}, first: 1,
   last: points.length ? points[points.length - 1].seq : null, dropped: 0, more: false, points, next_s: 2,
   cost: {asked: 1}}, more);
const holding = (points, more) => {
  const state = live.fresh();
  live.take(state, answer(points, more));
  return state;
};

test("an answer is laid over what the view holds, each point once", () => {
  const state = live.fresh();
  assert.deepStrictEqual(plain(state.points), []);
  let done = live.take(state, answer([stretch(7, 0), stretch(8, 5)]));
  assert.deepStrictEqual([done.reset, done.added.length, state.after, state.run, state.state],
                         [true, 2, 8, RUN, "flying"]);
  done = live.take(state, answer([stretch(8, 5), stretch(9, 10)]));
  assert.deepStrictEqual([done.reset, done.added.length, state.after, state.points.length], [false, 1, 9, 3]);
  done = live.take(state, answer([], {last: null, state: "ended", next_s: null}));
  assert.deepStrictEqual([done.added.length, state.after, state.state, state.points.length], [0, 9, "ended", 3]);
  done = live.take(state, answer([], {last: 12, state: "ended", next_s: null}));
  assert.strictEqual(state.after, 12, "an answer without a point: on from the newest number the engine keeps");
  live.take(state, answer([], {last: 3}));
  assert.strictEqual(state.after, 12, "never back");
});

test("a cut answer is followed by the rest", () => {
  // The engine holds 3,000 points and sends 2,000 at a time. `last` names the newest it keeps: a view that went on
  // from there would never get the 1,000 between.
  const all = [];
  for (let seq = 41; seq <= 3040; seq += 1) all.push(look(seq, seq / 1000));
  const engine = after => {
    const fresh = all.filter(point => point.seq > after), points = fresh.slice(0, 2000);
    const more = fresh.length > points.length;
    return answer(points, {last: 3040, more, next_s: more ? 0 : 2});
  };
  const state = live.fresh();
  const first = engine(state.after);
  let done = live.take(state, first);
  assert.deepStrictEqual([done.added.length, state.after, live.askIn(first, true, true)], [2000, 2040, 0]);
  const second = engine(state.after);
  done = live.take(state, second);
  assert.deepStrictEqual([done.added.length, state.after, second.more, live.askIn(second, true, true)],
                         [1000, 3040, false, 2000]);
  assert.deepStrictEqual(plain(state.points.map(point => point.seq)), all.map(point => point.seq));
  assert.strictEqual(live.take(state, engine(state.after)).added.length, 0);
});

test("another run starts a new picture; its points carry on counting", () => {
  const state = live.fresh();
  live.take(state, answer([stretch(7, 0)]));
  const done = live.take(state, answer([stretch(12, 0)], {run: "20261224T082000Z-birch-a", state: "starting"}));
  assert.deepStrictEqual([done.reset, state.points.length, state.points[0].seq, state.after], [true, 1, 12, 12]);
});

test("the view keeps a bounded number of points", () => {
  const state = live.fresh();
  const many = [];
  for (let seq = 1; seq <= live.MAX_POINTS + 10; seq += 1) many.push(stretch(seq, seq));
  live.take(state, answer(many));
  assert.deepStrictEqual([state.points.length, state.points[0].seq], [live.MAX_POINTS, 11]);
});

test("when the view asks again", () => {
  assert.strictEqual(live.askIn(answer([], {next_s: 2}), true, true), 2000);
  assert.strictEqual(live.askIn(answer([], {next_s: 0.2}), true, true), 1000, "never more often than once a second");
  assert.strictEqual(live.askIn(answer([], {next_s: 500}), true, true), 30000);
  assert.strictEqual(live.askIn(answer([], {more: true}), true, true), 0, "more points are waiting");
  assert.strictEqual(live.askIn(answer([], {next_s: 2}), false, true), null, "a view nobody sees asks nothing");
  assert.strictEqual(live.askIn(answer([], {next_s: null}), true, false), null, "the run has ended and no job runs");
  assert.strictEqual(live.askIn(answer([], {next_s: null}), true, true), 5000, "the next run of the job has not begun");
  assert.strictEqual(live.askIn(null, true, true), 5000, "the engine did not answer");
  assert.strictEqual(live.askIn(null, true, false), null);
});

test("the view draws for an answer that brought something, and for no other", () => {
  const state = live.fresh();
  assert.strictEqual(live.take(state, answer([stretch(1, 0)])).changed, true, "another run");
  assert.strictEqual(live.take(state, answer([], {last: 1, run_s: 111})).changed, false, "only the clock went on");
  assert.strictEqual(live.take(state, answer([stretch(2, 5)])).changed, true, "a point");
  const next = Object.assign({}, PASS, {phase: "three_quarters"});
  assert.strictEqual(live.take(state, answer([], {last: 2, pass: next})).changed, true, "another phase of the pass");
  assert.strictEqual(live.take(state, answer([], {last: 2, pass: next})).changed, false);
  assert.strictEqual(live.take(state, answer([], {last: 2, pass: Object.assign({}, next, {pass: 3})})).changed, true);
  assert.strictEqual(live.take(state, answer([], {last: 2, pass: null, state: "ended"})).changed, true, "the state");
  const told = {state: "locked", note: "The frame file cannot be read while the recorder writes it."};
  assert.strictEqual(live.take(state, answer([], {last: 2, pass: null, state: "ended", frames: told})).changed, true);
});

test("the points of a pass, by what they are and in the flight's order", () => {
  const state = holding([stretch(3, 5), stretch(1, 0), stretch(2, 0, {pass: 1}), measured(4, 2), hitch(5, 3, 155),
                         stall(6, 2, 54), look(7, 0.005), look(8, 2.005, {vram_mb: null})], {last: 8});
  const parts = live.ofPass(state, 2);
  const numbers = [parts.game, parts.measured, parts.marks, parts.memory].map(list => list.map(point => point.seq));
  assert.deepStrictEqual(plain(numbers), [[1, 3], [4], [6, 5], [7, 8]]);
  // ... and the same as the lists the shared drawing parts take (the engine's shapes of a finished run)
  assert.deepStrictEqual(plain(parts.series.game), {known: true, t_s: [5, 10], len_s: [5, 5], fps: [30, 30],
                                                    frame_ms: [33.3, 33.3], being_made: [0, 0]});
  assert.deepStrictEqual(plain(parts.series.memory), {known: true, t_s: [0.005, 2.005], vram_mb: [7232, null],
                                                      ram_mb: [9280, 9280]});
  assert.deepStrictEqual(plain(parts.candles), {
    s: [2], len_s: [1], n: [30], min_ms: [30], p25_ms: [32.1], p50_ms: [33.3], p75_ms: [34.9], max_ms: [46.7],
    never_shown: [2], stutters: [1], stutter_lost_ms: [13.4], fps: [30]});
  assert.deepStrictEqual(plain(live.ofPass(state, 9).game), []);
  // A report whose fps line did not come is drawn at its median.
  const alone = holding([stretch(1, 0, {fps: null, mean_ms: null, being_made: null})]);
  assert.deepStrictEqual(plain(live.ofPass(alone, 2).series.game.frame_ms), [33.3]);
});

test("the read-out says whose figures they are", () => {
  assert.deepStrictEqual(plain(live.readout(stretch(1, 5))),
    ["5.0-10.0 s, as the game reports it", "150 frames, 30.0 fps", "longest 46.7 ms", "99th percentile 40.0 ms",
     "95th percentile 36.7 ms", "median 33.3 ms", "shortest 30.0 ms"]);
  assert.deepStrictEqual(plain(live.readout(stretch(2, 20, {min_ms: null, p50_ms: null, p95_ms: null, p99_ms: null,
                                                           max_ms: null, n: null, fps: 51.1, mean_ms: 19.6,
                                                           being_made: 14}))),
    ["20.0-25.0 s, as the game reports it", "51.1 fps", "mean 19.6 ms", "14 shaders being built"]);
  assert.deepStrictEqual(plain(live.readout(measured(4, 2))),
    ["2.0-3.0 s, measured (preview)", "30 frames, 30.0 fps", "longest 46.7 ms", "middle half 32.1-34.9 ms",
     "median 33.3 ms", "shortest 30.0 ms", "1 stutter, 13 ms lost", "2 frames never reached the screen"]);
  assert.strictEqual(live.readout(measured(4, 2, {n: 1, fps: null}))[1], "1 frame");
  // The filled box of the chart, in words; a second without a stutter says nothing of it, as its hollow box.
  const lines = more => plain(live.readout(measured(8, 3, more)));
  assert.ok(lines({stutters: 3, stutter_lost_ms: 52.4}).includes("3 stutters, 52 ms lost"));
  assert.ok(!lines({stutters: 0, stutter_lost_ms: 0}).some(line => line.includes("stutter")));
  assert.deepStrictEqual(plain(live.readout(hitch(5, 3, 155, {shaders: true}))),
    ["3.0 s", "one frame of 155.0 ms, as the game reports it", "it waited for shaders"]);
  assert.deepStrictEqual(plain(live.readout(stall(6, 2, 54))),
    ["2.0 s", "a draw waited 54.0 ms for a shader, as the game reports it"]);
  assert.deepStrictEqual(plain(live.readout(look(7, 0.005))),
    ["0.0 s", "video memory 7.1 GB (game)", "RAM 9.1 GB (game)", "video memory 8.1 GB (all programs)"]);
});

test("the table view has a row for every point of the pass", () => {
  const state = holding([stretch(1, 0), stretch(2, 5, {pass: 1}), measured(3, 2), hitch(4, 3, 155), stall(5, 2.5, 54),
                         look(6, 2.005), stretch(7, -2)], {last: 7});
  assert.deepStrictEqual(plain(live.rows(state, 2)), [
    ["0.0-5.0 s", "the game's report", "150 frames, 30.0 fps, longest 46.7 ms, 99th percentile 40.0 ms, "
      + "95th percentile 36.7 ms, median 33.3 ms, shortest 30.0 ms"],
    ["0.0-3.0 s", "the game's report", "150 frames, 30.0 fps, longest 46.7 ms, 99th percentile 40.0 ms, "
      + "95th percentile 36.7 ms, median 33.3 ms, shortest 30.0 ms"],
    ["2.0-3.0 s", "measured second (preview)", "30 frames, 30.0 fps, longest 46.7 ms, middle half 32.1-34.9 ms, "
      + "median 33.3 ms, shortest 30.0 ms, 1 stutter, 13 ms lost, 2 frames never reached the screen"],
    ["2.0 s", "memory reading", "video memory 7.1 GB (game), RAM 9.1 GB (game), video memory 8.1 GB (all programs)"],
    ["2.5 s", "a draw waited for a shader", "a draw waited 54.0 ms for a shader, as the game reports it"],
    ["3.0 s", "hitch the game reported", "one frame of 155.0 ms, as the game reports it"]]);
  assert.deepStrictEqual(plain(live.rows(state, 3)), []);
});

test("where the run is, in a few words", () => {
  const state = live.fresh();
  assert.strictEqual(live.stateWords(state),
                     "No run is flying. Start a job on the Run tab: this view then follows it.");
  assert.strictEqual(live.stateWords(state, {job: "J1", run: null}), live.stateWords(state), "this window's own job");
  assert.strictEqual(live.stateWords(state, {job: null, run: null, pid: 4242, what: "run"}),
    "A run is flying in another rbench program. This view follows only runs started in this window.");
  live.take(state, answer([], {state: "starting", pass: null}));
  assert.strictEqual(live.stateWords(state), "The game is starting.");
  const reports = (seq, fps, being_made) => {
    live.take(state, answer([stretch(seq, null, {pass: null, fps, being_made})], {state: "starting", pass: null}));
    return live.stateWords(state);
  };
  assert.strictEqual(reports(1, 62.3, 14), "The game reports 62.3 fps; 14 shaders are being built.");
  assert.strictEqual(reports(2, 61, 1), "The game reports 61.0 fps; 1 shader is being built.");
  assert.strictEqual(reports(3, 60, 0), "The game reports 60.0 fps.");
  live.take(state, answer([]));
  assert.strictEqual(live.stateWords(state), "island-road, measured lap");
  live.take(state, answer([], {pass: Object.assign({}, PASS, {measured: false})}));
  assert.strictEqual(live.stateWords(state), "island-road, warm lap: not measured");
  const between = phase => {
    live.take(state, answer([], {state: "between", passes: [row(1, {phase: "finished"}), row(2, {phase})]}));
    return live.stateWords(state);
  };
  assert.deepStrictEqual([null, "started", "teleport", "warm-up"].map(between),
    ["in the world", "the camera is being put at the zone's start", "the camera is being put at the zone's start",
     "the wait before the flight"]);
  assert.strictEqual(between("failed"), "the last flight is over");
  live.take(state, answer([], {state: "ended", next_s: null}));
  assert.strictEqual(live.stateWords(state), "its measured figures come with the analysis");
});

test("the flights are over: what the tile says follows how the run ended", () => {
  const state = holding([], {state: "ended", next_s: null});
  const run = status => ({id: RUN, finished: status ? {status} : null});
  // Until the run's end is told its analysis is on its way; then its figures are there, or none will come.
  assert.strictEqual(live.stateWords(state, null, null, run(null)), "its measured figures come with the analysis");
  assert.strictEqual(live.stateWords(state, null, null, null), "its measured figures come with the analysis");
  assert.strictEqual(live.stateWords(state, null, null, run("complete")), "its measured figures are in Runs");
  assert.strictEqual(live.stateWords(state, null, null, run("failed")), "the run failed");
  assert.strictEqual(live.stateWords(state, null, null, run("aborted")), "the run was stopped");
  assert.strictEqual(live.stateWords(state, null, null, run("running")), "the run did not end");
  for (const status of ["failed", "aborted"]) {
    const whole = Object.assign(run(status), {index: 1, of: 2, runner: "alder", preset: "a"});
    const tile = plain(live.tiles(state, whole))[1];
    assert.deepStrictEqual([tile.label, /figures/.test(tile.note)], ["Flights over", false], "no promise of figures");
  }
});

test("no job of this window flies: a timed run and a game of Play are not another rbench program", () => {
  const state = live.fresh();
  // A timed run started in this window holds the run lock with this process's own id.
  const own = {job: null, run: "20261225T012605Z-rbench-fake-game-timed", pid: 12219, what: "run"};
  assert.strictEqual(live.stateWords(state, own, ["timed"]),
    "A timed run is being recorded. This view follows only the flights of a job.");
  assert.strictEqual(live.stateWords(state, {job: null, run: null, play: "alder", what: "play"}, ["play"]),
    "A game that Play started is running. This view follows only the flights of a job.");
  assert.strictEqual(live.stateWords(state, {job: null, run: null, play: "alder", what: "play"}, []),
    "A game that Play started is running. This view follows only the flights of a job.");
  // Another task of this window says nothing here; a run of another program is still told as that.
  assert.strictEqual(live.stateWords(state, null, ["frames", "download"]),
    "No run is flying. Start a job on the Run tab: this view then follows it.");
  assert.strictEqual(live.stateWords(state, own, ["frames"]),
    "A run is flying in another rbench program. This view follows only runs started in this window.");
});

test("the line at a job's end counts the runs as the Run tab does", () => {
  const job = (planned, ...statuses) => ({id: "J1", planned: Array(planned).fill({}),
                                         done: statuses.map(status => ({status}))});
  assert.strictEqual(live.overWords(job(3, "complete", "complete", "complete")), "The job is over: 3 of 3 runs flown.");
  assert.strictEqual(live.overWords(job(1, "complete")), "The job is over: 1 of 1 run flown.");
  // Both runs failed in the warm lap: they were not "flown", and the Run tab says "0 of 2 runs complete".
  assert.strictEqual(live.overWords(job(2, "failed", "failed")), "The job is over: 0 of 2 runs complete; 2 failed.");
  // Stopped in the first run: one stopped, one never begun.
  assert.strictEqual(live.overWords(job(2, "aborted")),
    "The job is over: 0 of 2 runs complete; 1 stopped, 1 not flown.");
  assert.strictEqual(live.overWords(job(4, "complete", "failed", "aborted")),
    "The job is over: 1 of 4 runs complete; 1 failed, 1 stopped, 1 not flown.");
  assert.strictEqual(live.overWords(job(1, "running")), "The job is over: 0 of 1 run complete; 1 did not end.");
  // A job whose plan the stream did not bring: the runs that are done are all there is to count.
  assert.strictEqual(live.overWords({id: "J1", planned: [], done: [{status: "complete"}, {status: "complete"}]}),
    "The job is over: 2 of 2 runs flown.");
});

test("the card's sentence promises the run's figures only until the run's end is told", () => {
  // While a run flies, and while its analysis is on its way: what is to come is said.
  assert.strictEqual(live.cardWords(false, false), "These are the game's own figures, as the game reports them "
    + "about every 5 seconds. rbench's measured figures come when the run ends.");
  assert.strictEqual(live.cardWords(true, false), "The coloured candles are the frames rbench has measured so far, "
    + "one candle a second. The grey lines are the game's own figures. The run's figures and its verdict come when "
    + "the run ends.");
  // The run's end is told (it is complete, it failed or it was stopped): nothing is to come any more.
  for (const candles of [false, true]) {
    const told = live.cardWords(candles, true);
    assert.ok(!/come when/.test(told), told);
    assert.ok(live.cardWords(candles, false).startsWith(told + " "), told);
  }
});

test("a real run: the frame file's sentence stands once, in the card's own, and no candle is promised", () => {
  const locked = "The frame file cannot be read while the recorder writes it. Measured frames come when the run ends.";
  // What the engine answers for a real run, also while the settings still say "on" from a fake-mode session.
  const state = holding([stretch(7, 0)], {practice: false, capture: "broker", frames: {state: "locked", note: locked}});
  for (const wanted of [false, true]) {
    const candles = live.candles(state, wanted);
    assert.strictEqual(candles, false, "no measured candle, whatever the switch still says");
    assert.strictEqual(live.cardWords(candles, false, state.frames.note),
      "These are the game's own figures, as the game reports them about every 5 seconds. " + locked);
    assert.strictEqual(live.noteUnder(candles, state.frames.note), null, "not a second time under the chart");
    // Once the run's end is told nothing is to come: the sentence goes with the promise.
    assert.strictEqual(live.cardWords(candles, true, state.frames.note),
      "These are the game's own figures, as the game reports them about every 5 seconds.");
  }
  assert.strictEqual((live.cardWords(false, false, locked).match(/when the run ends/g) || []).length, 1);
  // Nothing in it reads like a fault of the run or sends the user to a setting.
  assert.ok(!/could not|failed|error|this PC|Settings|administrator|helper/i.test(locked), locked);
  // Fake mode with a frame file that grows: candles while the switch is on, and a reading that stopped is said
  // under the chart, beside the candles drawn so far.
  const on = holding([stretch(7, 0), measured(8, 0)], {frames: {state: "on", note: null}});
  assert.deepStrictEqual([live.candles(on, true), live.candles(on, false)], [true, false]);
  assert.strictEqual(live.noteUnder(true, null), null);
  const slow = "Reading the frame file took too long, so rbench stopped reading it for this run. Measured frames "
    + "come when the run ends.";
  const stopped = holding([stretch(7, 0), measured(8, 0)], {frames: {state: "slow", note: slow}});
  assert.strictEqual(live.candles(stopped, true), true, "the candles read so far stay");
  assert.strictEqual(live.noteUnder(true, slow), slow);
  assert.ok(!live.cardWords(true, false, slow).includes(slow));
  // Fake mode without one: the switch is not offered, and the view says why no measured frame shows.
  const fake = "In fake mode the frame file is written when the run ends, so there are no measured frames to show "
    + "before that.";
  const plainRun = holding([stretch(7, 0)], {frames: {state: "practice", note: fake}});
  assert.strictEqual(live.cardWords(live.candles(plainRun, true), false, fake),
    "These are the game's own figures, as the game reports them about every 5 seconds. " + fake);
  // The view draws with these three and nothing else decides where the sentence stands.
  const source = fs.readFileSync(path.join(WEB, "advlive.js"), "utf8");
  assert.ok(source.includes("const candles = live.candles(now, wanted());"));
  assert.ok(source.includes("!!run && !!run.finished, now.frames.note);"));
  assert.ok(source.includes("say(frameNote, live.noteUnder(candles, now.frames.note));"));
});

test("Show its runs: the job's runs, and nothing of the table that could hide one", () => {
  const table = {rows: "zones", columns: ["created_utc", "fps"], sort: [{key: "fps", dir: "desc"}],
                 filters: [{key: "fps", op: "ge", value: 20}], q: "v1.1.0"};
  assert.deepStrictEqual(plain(live.jobTable(table, {id: "J20261225T013321Z"})), {
    rows: "runs", columns: ["created_utc", "fps"], sort: [{key: "fps", dir: "desc"}],
    filters: [{key: "job", op: "is", value: "J20261225T013321Z"}], q: ""});
  assert.strictEqual(table.q, "v1.1.0", "the settings' own table is not changed here");
  assert.deepStrictEqual(plain(live.jobTable(undefined, {id: "J1"})),
    {rows: "runs", filters: [{key: "job", op: "is", value: "J1"}], q: ""});
});

test("measured frames are asked for only while the user's switch is on", () => {
  // This flag is all that lets rbench open the growing frame file of a flying run.
  const settings = measured => ({live: {open_on_start: false, measured}});
  assert.strictEqual(live.query(0, null), "after=0&measured=0");
  assert.strictEqual(live.query(0, undefined), "after=0&measured=0");
  assert.strictEqual(live.query(7, {}), "after=7&measured=0");
  assert.strictEqual(live.query(7, {live: {open_on_start: true}}), "after=7&measured=0");
  assert.strictEqual(live.query(7, settings(false)), "after=7&measured=0");
  assert.strictEqual(live.query(31, settings(true)), "after=31&measured=1");
  for (const odd of ["1", "true", 1, "yes", {}]) assert.strictEqual(live.query(0, settings(odd)), "after=0&measured=0");
  assert.deepStrictEqual([null, {}, settings(false), settings(true)].map(live.wanted), [false, false, false, true]);
  // The view asks through this function and through nothing else: the route's path stands once in its file.
  const source = fs.readFileSync(path.join(WEB, "advlive.js"), "utf8");
  const asks = source.split("/api/advanced/live?").slice(1);
  assert.strictEqual(asks.length, 1, "the live route is asked in one place of advlive.js");
  assert.ok(asks[0].startsWith("${live.query(state.after, data.settings)}`"), asks[0].slice(0, 60));
});

test("the app's events are ahead of the engine's answer: the view is the new run's", () => {
  const job = (status, current) => ({id: "J1", status, current: current ? {id: current} : null});
  const ended = holding([], {state: "ended", next_s: null});
  // Between two runs: the answer still tells of the run that ended, the app's pill says "Running 2 of 2".
  assert.strictEqual(live.ahead(ended, job("running", "20261224T081000Z-birch-a")), true);
  assert.strictEqual(live.ahead(ended, job("running", RUN)), false, "the run that ended is still the job's run");
  assert.strictEqual(live.ahead(ended, job("complete", "20261224T081000Z-birch-a")), false, "the job is over");
  // Before the engine has anything to say of the first run.
  assert.strictEqual(live.ahead(live.fresh(), job("running", null)), true);
  assert.strictEqual(live.ahead(live.fresh(), job("complete", RUN)), false);
  assert.strictEqual(live.ahead(live.fresh(), null), false);
  // While the answer tells of a run that flies, it is the view.
  assert.strictEqual(live.ahead(holding([]), job("running", "20261224T081000Z-birch-a")), false);
});

test("the seven tiles say what the answer and the event stream say", () => {
  const words = (state, run) => plain(live.tiles(state, run)).map(tile =>
    [tile.label, tile.value + (tile.unit ? " " + tile.unit : ""), tile.note]);
  const run = {id: RUN, index: 2, of: 3, runner: "alder", display_name: null, preset: "a",
               build_label: "v1.1.0 (release, exe 1a1a1a1a)"};
  const passes = [row(1, {measured: false, phase: "finished", hitch_lines: 1, hitch_longest_ms: 83.2}),
                  row(2, {phase: "half", game_reports: 2, game_fps: 51.8, hitch_lines: 4, hitch_longest_ms: 140.4}),
                  row(3)];
  const pass = Object.assign({}, PASS, {zone: 2, name: "downtown", window_s: 60, elapsed_s: 34.2});
  // The measured lap: a report 4 s old, a memory reading, the job's time left.
  const flying = holding([stretch(1, 20, {fps: 51.8, mean_ms: 19.3, being_made: 14, run_s: 120}), look(2, 30)],
                         {pass, passes, run_s: 129.2, estimate_left_s: 1440});
  assert.deepStrictEqual(words(flying, run), [
    ["Run", "2 of 3", `v1.1.0, preset${NB}a`],
    ["Flying now", "Zone 2", "downtown, measured lap"],
    ["In this pass", "34 of 60 s", `about 24${NB}min left in the job`],
    ["The game's own frame rate", "51.8 fps", `19.3${NB}ms a frame, reported 4${NB}s ago`],
    ["Shaders being built", "14", `in the game's last report, 4${NB}s ago`],
    ["Hitches in this pass", "4", `longest 140${NB}ms, as the game reports it`],
    ["Video memory", "7.1 GB", `RAM 9.1${NB}GB \u00b7 all programs' video memory 8.1${NB}GB`]]);
  assert.deepStrictEqual(plain(live.tiles(flying, run)[0]).runner, "alder", "the runner stands there with its colour");
  // Under a minute by the estimate, which the job may outlast: never "about 0 min"; and it is over before the job.
  for (const [left, said] of [[89, `about 1${NB}min left in the job`], [20, `about 1${NB}min left in the job`],
    [0, "the job takes longer than expected"]]) {
    assert.strictEqual(words(Object.assign({}, flying, {estimate_left_s: left}), run)[2][2], said);
  }
  // The warm lap: no memory is read; no shader in the game's last report; no hitch line came.
  const warm = holding([stretch(1, 20, {pass: 1, run_s: 120})], {
    pass: Object.assign({}, pass, {pass: 1, zone: 1, name: "island-road", measured: false}),
    passes: [row(1, {measured: false, phase: "quarter"}), row(2)], run_s: 126, estimate_left_s: 4000});
  assert.deepStrictEqual(words(warm, null).slice(0, 3), [
    ["Run", "-", null], ["Flying now", "Zone 1", "island-road, warm lap: not measured"],
    ["In this pass", "34 of 60 s", `about 1${NB}h${NB}7${NB}min left in the job`]]);
  assert.deepStrictEqual(words(warm, null).slice(4), [
    ["Shaders being built", "0", "none in the game's last report"], ["Hitches in this pass", "0", "none reported"],
    ["Video memory", "-", "read in the measured lap only"]]);
  // Between two flights the next zone is named; before the first report and reading the tiles say so.
  const between = holding([], {state: "between", pass: Object.assign({}, pass, {elapsed_s: null}), last: null,
                               passes: [passes[0], row(2, {phase: "finished"}), row(3, {phase: "teleport"})]});
  assert.deepStrictEqual(words(between, run).slice(1), [
    ["Flying now", "Zone 3 next", "the camera is being put at the zone's start"], ["In this pass", "-", null],
    ["The game's own frame rate", "-", "no report yet"], ["Shaders being built", "-", "no report yet"],
    ["Hitches in this pass", "0", "none reported"], ["Video memory", "-", "no reading yet"]]);
  const starting = holding([], {state: "starting", pass: null, last: null, passes: [row(1), row(2)]});
  assert.deepStrictEqual(words(starting, run).slice(1, 3).concat(words(starting, run).slice(5)), [
    ["Flying now", "Starting", "The game is starting."], ["In this pass", "-", null],
    ["Hitches in this pass", "-", null], ["Video memory", "-", "read in the measured lap only"]]);
  // The flights are over: the last pass stays, nothing is "in this pass" and no time is left to tell.
  live.take(flying, answer([], {state: "ended", last: 2, pass: Object.assign({}, pass, {elapsed_s: null}), passes,
                                run_s: 140, estimate_left_s: 30, next_s: null}));
  assert.deepStrictEqual(words(flying, run).slice(1, 3), [
    ["Flights over", "Zone 2", "its measured figures come with the analysis"], ["In this pass", "-", null]]);
  assert.deepStrictEqual(words(flying, run)[6][1], "7.1 GB", "the last reading stays");
  // ... and the game's last report is no longer "N s ago": the game reports no more, the count would run on.
  assert.deepStrictEqual(words(flying, run).slice(3, 5), [
    ["The game's own frame rate", "51.8 fps", `19.3${NB}ms a frame`],
    ["Shaders being built", "14", "in the game's last report"]]);
  live.take(flying, answer([], {state: "ended", last: 2, pass, passes, run_s: 1421, next_s: null}));
  assert.ok(!words(flying, run).some(tile => /ago/.test(tile[2] || "")), "also long after the job");
});

test("the passes of the run: to come, flying, flown, failed", () => {
  const passes = [row(1, {measured: false, phase: "finished", game_reports: 12, game_fps: 62.66, shader_reports: 0,
                          hitch_lines: 1, hitch_longest_ms: 88.4}),
                  row(2, {phase: "half", game_reports: 0}), row(3, {phase: "failed", game_reports: 1, game_fps: 40,
                                                                    shader_reports: 1}),
                  row(4, {phase: "warm-up"}), row(5)];
  const state = holding([], {passes, last: null});
  assert.deepStrictEqual(plain(live.passRows(state)), [
    {pass: 1, zone: "1 island-road", lap: "warm lap", state: "flown", flying: false, fps: "62.7", shaders: "0",
     hitches: "1", longest: "88"},
    {pass: 2, zone: "2 downtown", lap: "measured", state: "flying", flying: true, fps: "-", shaders: "-", hitches: "0",
     longest: "-"},
    {pass: 3, zone: "3 downtown", lap: "measured", state: "failed", flying: false, fps: "40.0", shaders: "1",
     hitches: "0", longest: "-"},
    {pass: 4, zone: "4 downtown", lap: "measured", state: "to come", flying: false, fps: "-", shaders: "-",
     hitches: "-", longest: "-"},
    {pass: 5, zone: "5 downtown", lap: "measured", state: "to come", flying: false, fps: "-", shaders: "-",
     hitches: "-", longest: "-"}]);
  for (const phase of ["flight", "quarter", "half", "three_quarters"]) {
    assert.strictEqual(live.passRows(holding([], {passes: [row(1, {phase})], last: null}))[0].state, "flying", phase);
  }
  for (const phase of [null, "started", "teleport", "warm-up"]) {
    assert.strictEqual(live.passRows(holding([], {passes: [row(1, {phase})], last: null}))[0].state, "to come");
  }
  // When the run's flights are over nothing is to come any more.
  live.take(state, answer([], {state: "ended", passes, last: null}));
  assert.deepStrictEqual(plain(live.passRows(state).map(entry => entry.state)),
                         ["flown", "not flown", "failed", "not flown", "not flown"]);
  // A run that was stopped: the pass that was being flown did not fail. The stop is known from the moment it
  // was asked for, and from the run's end ("aborted" is the record's word for a stopped run).
  const states = run => plain(live.passRows(state, run).map(entry => entry.state));
  const stopped = ["flown", "not flown", "stopped", "not flown", "not flown"];
  assert.deepStrictEqual(states({stop: {by: "user"}, finished: null}), stopped);
  assert.deepStrictEqual(states({stop: null, finished: {status: "aborted"}}), stopped);
  // A pass that failed by itself stays failed, also when a stop came after it: the run's end says which it was.
  const failed = {status: "failed"};
  for (const run of [null, {stop: null, finished: null}, {stop: null, finished: failed},
                     {stop: {by: "user"}, finished: failed}, {stop: null, finished: {status: "complete"}}]) {
    assert.strictEqual(states(run)[2], "failed");
  }
  assert.deepStrictEqual([{stop: {by: "deadline"}}, {finished: {status: "aborted"}}, {finished: {status: "failed"}},
                          null].map(live.stopped), [true, true, false, false]);
});

// A page that keeps what is drawn, for the one test that looks at the shared lane of marks.
class Drawn {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.kids = []; this.style = {}; }
  setAttribute(name, value) { this.attrs[name] = value; }
  append(...kids) { this.kids.push(...kids); }
  addEventListener() {}
}
const paper = () => ({createElement: tag => new Drawn(tag), createElementNS: (_ns, tag) => new Drawn(tag),
                      createTextNode: text => ({text}), addEventListener() {}, getElementById: () => new Drawn("div"),
                      querySelector: () => null, querySelectorAll: () => [], visibilityState: "visible", hidden: false,
                      body: new Drawn("body")});

test("the words of a mark's box: its letter and its length, or how many and the longest", () => {
  const marks = [{kind: "hitch", at_s: 21.4, ms: 120.4}, {kind: "hitch", at_s: 22, ms: 88}];
  assert.strictEqual(live.markWords([marks[0]]), "H 120");
  assert.strictEqual(live.markWords([{kind: "stall", at_s: 40, ms: 54}]), "W 54");
  assert.strictEqual(live.markWords(marks), "2 \u00b7 120");
  assert.strictEqual(live.markWords([marks[1], {kind: "stall", at_s: 23, ms: 140.2}, marks[0]]), "3 \u00b7 140");
  assert.strictEqual(live.markWords([{kind: "hitch", at_s: 1, ms: null}]), "H");
  // The marks of a pass as the shared lane takes them: each where its long frame ended, and the three quarters.
  const state = holding([hitch(1, 21.4, 120.4), hitch(2, 22, 88), stall(3, 40, 54), hitch(4, 55, 140.4)], {last: 4});
  const lane = plain(live.marksOf(live.ofPass(state, 2), 60));
  assert.deepStrictEqual(lane.map(mark => [mark.kind, Number(mark.at_s.toFixed(3))]),
    [["hitch", 21.4], ["hitch", 22], ["stall", 40], ["hitch", 55], ["checkpoint", 15], ["checkpoint", 30],
     ["checkpoint", 45]]);
  // ... and what that lane then writes into its boxes is what markWords says: marks closer than 44 px share one.
  const page = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js", "advlive.js"],
                    {document: paper(), Node: Drawn});
  const group = page.s("g", null);
  page.adv.draw.marksLane(group, lane, page.adv.xOf(0, 60, 600), 600, 200, {lengths: true});
  const boxes = group.kids.filter(kid => kid.attrs.class === "adv-mark").map(kid => kid.kids[1].kids[0].text);
  assert.deepStrictEqual(boxes, [page.adv.live.markWords(lane.slice(0, 2)), page.adv.live.markWords([lane[2]]),
                                 page.adv.live.markWords([lane[3]])]);
  assert.deepStrictEqual(boxes, ["2 \u00b7 120", "W 54", "H 140"]);
});

test("what the view cost, in the engine's counts", () => {
  assert.strictEqual(live.costWords(null), "");
  assert.strictEqual(live.costWords({asked: 1, frames: null}), "This view asked rbench 1 time in this run.");
  assert.strictEqual(live.costWords({asked: 1200, frames: null}), "This view asked rbench 1,200 times in this run.");
  assert.strictEqual(live.costWords({asked: 31, frames: {looks: 19, bytes: 383542, wall_ms: 6.495, state: "on"}}),
    `This view asked rbench 31 times in this run. It read the frame file 19 times: 0.4${NB}MB in 6.5${NB}ms.`);
  // A frame file its writer keeps for itself was never read: the view says what it tried, not what it read.
  assert.strictEqual(live.costWords({asked: 17, frames: {looks: 3, opens: 0, failed_opens: 3, bytes: 0, wall_ms: 0.144,
                                                         state: "locked"}}),
    "This view asked rbench 17 times in this run. It tried to read the frame file 3 times and could not open it.");
  assert.strictEqual(live.costWords({asked: 9, frames: {looks: 6, opens: 5, failed_opens: 1, bytes: 90112, wall_ms: 2.2,
                                                        state: "on"}}),
    `This view asked rbench 9 times in this run. It read the frame file 6 times: 0.1${NB}MB in 2.2${NB}ms.`);
});

test("the example answers are read as they come", () => {
  // The shape only: an engine package may put its own answers into these files.
  for (const name of ["live-idle", "live-flying", "live-measured", "live-ended"]) {
    const found = example(name).answer;
    const state = live.fresh();
    const done = live.take(state, found);
    assert.strictEqual(done.added.length, found.points.length, name);
    assert.strictEqual(state.state, found.state, name);
    assert.strictEqual(live.tiles(state, null).length, 7, name);
    assert.strictEqual(live.passRows(state).length, found.passes.length, name);
    for (const tile of live.tiles(state, null)) {
      assert.strictEqual(typeof tile.label, "string", name);
      assert.strictEqual(typeof String(tile.value), "string", name);
    }
    if (found.pass) {
      const parts = live.ofPass(state, found.pass.pass);
      const mine = found.points.filter(point => point.pass === found.pass.pass);
      assert.strictEqual(live.rows(state, found.pass.pass).length, mine.length, name);
      assert.strictEqual(parts.series.game.t_s.length, parts.game.length, name);
      assert.strictEqual(parts.candles.s.length, parts.measured.length, name);
    }
    assert.strictEqual(typeof live.stateWords(state), "string", name);
    assert.strictEqual(typeof live.costWords(state.cost), "string", name);
  }
});

test("a page that cannot reach rbench: the view asks once to open, then waits for the event stream", async () => {
  // A clock that is counted: tick(ms) runs what fell due, in order, and lets the engine's answers arrive.
  let now = 0, seq = 0;
  const timers = new Map();
  const settle = () => new Promise(resolve => setImmediate(resolve));
  const tick = async ms => {
    const end = now + ms;
    for (;;) {
      const due = [...timers].filter(entry => entry[1].at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      timers.delete(due[0]);
      now = due[1].at;
      due[1].fn();
      await settle();
    }
    now = end;
  };
  // The view builds its cards when it is mounted: elements that take what they are given and find what is asked.
  function Node() {}
  const element = tag => Object.assign(Object.create(Node.prototype), {
    tag, attrs: {}, kids: [], style: {}, dataset: {}, tBodies: [{rows: []}],
    classList: {add() {}, remove() {}, toggle() {}},
    append() {}, replaceChildren() {}, addEventListener() {}, setAttribute() {}, getAttribute: () => null,
    querySelector: () => element("found"), querySelectorAll: () => []});
  const document = {addEventListener() {}, removeEventListener() {}, getElementById: () => element("div"),
                    createElement: element, createElementNS: (_space, tag) => element(tag),
                    createTextNode: text => ({text}), visibilityState: "visible", hidden: false};
  const page = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js", "advlive.js"], {
    document, Node,
    setTimeout: (fn, ms) => { timers.set(++seq, {fn, at: now + (ms || 0)}); return seq; },
    clearTimeout: id => { timers.delete(id); },
    ResizeObserver: function ResizeObserver() { this.observe = () => {}; this.disconnect = () => {}; },
    cancelAnimationFrame() {}});
  // The engine: it answers "no run is flying", or not at all. A job runs by the event stream's last word, as on
  // a page whose rbench ended during a flight: the view would ask every 5 seconds for ever.
  let up = false, away = true;
  const asked = [], heard = [], shown = [];
  page.api = {get: async address => {
    asked.push(address.split("?")[0]);
    if (!up) throw new Error("rbench's engine does not answer");
    return {schema: "rbench-advanced-live-1", state: "idle", job: null, run: null, pass: null, passes: [], points: [],
            frames: {state: "practice", note: null}, last: null, more: false, next_s: null};
  }};
  page.reconnecting = () => away;
  page.jobRunning = () => true;
  const ctx = {alive: true, offs: [], on: fn => heard.push(fn), every() {}, later() {},
               set: (...kids) => { shown.push(kids.length); }};
  // The user opens the view while rbench is away: one question, so that the view can say what is wrong.
  await page.adv.panes.live.mount(ctx, {});
  assert.deepStrictEqual([asked, shown], [["/api/advanced/live"], [1]], "one question, and the error in its place");
  await tick(60000);
  assert.strictEqual(asked.length, 1, "no question in a minute: only the event stream asks while rbench is away");
  // rbench answers again: the page's own event brings the view back, and it asks at its pace as before.
  up = true;
  away = false;
  for (const fn of heard) fn([{type: "reconnected", data: {}}]);
  await settle();
  assert.deepStrictEqual([asked.length, shown], [2, [1, 2]], "asked at once, and the view is drawn");
  await tick(15000);
  assert.strictEqual(asked.length, 5, "every 5 seconds while a job runs, as ever");
  // rbench ends while the view is open: the question that was waiting is not asked, and none after it.
  up = false;
  away = true;
  await tick(600000);
  assert.strictEqual(asked.length, 5);
  assert.strictEqual(timers.size, 0, "no timer is left that would ask");
  // An event of the engine that the page still holds does not make it ask either; its return does.
  for (const fn of heard) fn([{type: "task_finished", data: {}}]);
  await settle();
  assert.strictEqual(asked.length, 5);
  up = true;
  away = false;
  for (const fn of heard) fn([{type: "reconnected", data: {}}]);
  await settle();
  assert.strictEqual(asked.length, 6);
});
