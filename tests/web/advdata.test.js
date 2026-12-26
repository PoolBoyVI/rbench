// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// advdata.js: what the Advanced screen asks rbench's engine, when it saves its settings, and how its parts hear of
// a change. The engine is a stand-in that writes down what it was asked; the clock is the test's own.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, plain} = require("./load.js");

const RUN = "20261201T102000Z-alder-a";
const SETTINGS = () => ({
  schema: "rbench-advanced-page-1", table: {rows: "runs", columns: [], sort: [], filters: [], q: ""}, screens: [],
  chart: {type: "candles", scale: "usual", scope: "zone", step_s: null, panes: ["stutters"], marks: []},
  watch: [], base: null,
  layout: {panes: [{id: "chart", size: null, open: true}, {id: "table", size: null, open: true}]},
  colours: {change: "blue-orange"}, live: {open_on_start: false, measured: false}});

/** A clock the test moves: tick(ms) runs what fell due, in order. */
function clock() {
  let now = 0, seq = 0;
  const timers = new Map();
  return {
    set: (fn, ms) => { timers.set(++seq, {fn, at: now + ms}); return seq; },
    clear: id => { timers.delete(id); },
    waiting: () => timers.size,
    tick(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...timers].filter(entry => entry[1].at <= end).sort((a, b) => a[1].at - b[1].at)[0];
        if (!due) break;
        timers.delete(due[0]);
        now = due[1].at;
        due[1].fn();
      }
      now = end;
    }};
}
/** Lets the answers of the stand-in engine arrive. */
const settle = () => new Promise(resolve => setImmediate(resolve));

/** The page with a stand-in engine. answers: "METHOD path" -> the answer, or a function of the body. */
function page(answers = {}) {
  const time = clock();
  const RB = load(["app.js", "charts.js", "advcore.js", "advdata.js"],
                  {setTimeout: time.set, clearTimeout: time.clear});
  const asked = [], heard = [], hashes = [], toasts = [];
  const answer = async (method, path, body) => {
    asked.push(body === undefined ? [method, path] : [method, path, plain(body)]);
    const found = answers[method + " " + path.split("?")[0]];
    if (found instanceof Error) throw found;
    return typeof found === "function" ? found(body) : found === undefined ? {} : found;
  };
  RB.api = {get: path => answer("GET", path), post: (path, body) => answer("POST", path, body),
            put: (path, body) => answer("PUT", path, body)};
  RB.subscribe = fn => { heard.push(fn); return () => {}; };
  RB.setHash = (...parts) => hashes.push(parts);
  RB.toast = (kind, words) => toasts.push(words);
  let job = false;
  RB.jobRunning = () => job;
  const events = (...types) => heard.forEach(fn => fn(types.map(type => ({type}))));
  return {RB, data: RB.adv.data, time, asked, hashes, toasts, events, setJob: flag => { job = flag; }};
}
/** RB.live.job with a measured pass on its way, and the same job when the game has been stopped. */
const flying = () => ({id: "J1", status: "running",
                       current: {stopped: null, finished: null, passes: new Map([[2, {pass: 2, measured: true}]])}});
const puts = asked => asked.filter(entry => entry[0] === "PUT");

test("every question goes to its path, with its body", async () => {
  const {data, asked} = page({["GET /api/advanced/runs/" + RUN + "/marks"]: {left_out: 0, marks: []}});
  await data.columns();
  await data.table({rows: "zones", columns: ["zone", "fps"], limit: 30});
  await data.read();
  await data.read([RUN]);
  await data.run(RUN);
  await data.candles(RUN, {pass: 4}, {from: 20, to: 32.5, step: 0.25});
  await data.candles(RUN, {whole: true}, {step: 5});
  await data.frames(RUN, {pass: 4}, {from: 21, to: 21.6});
  await data.marks(RUN, {pass: 4});
  await data.overlay({runs: [RUN], zone: 2, lap: "measured", step: 1});
  await data.page();
  await data.liveOffered();
  const run = "/api/advanced/runs/" + RUN;
  assert.deepStrictEqual(asked, [
    ["GET", "/api/advanced/columns"],
    ["POST", "/api/advanced/table", {rows: "zones", columns: ["zone", "fps"], limit: 30}],
    ["POST", "/api/advanced/read", {}],
    ["POST", "/api/advanced/read", {runs: [RUN]}],
    ["GET", run],
    ["GET", run + "/candles?pass=4&from=20&to=32.5&step=0.25"],
    ["GET", run + "/candles?whole=1&step=5"],
    ["GET", run + "/frames?pass=4&from=21&to=21.6"],
    ["GET", run + "/marks?pass=4"],
    ["POST", "/api/advanced/overlay", {runs: [RUN], zone: 2, lap: "measured", step: 1}],
    ["GET", "/api/advanced/page"],
    ["GET", "/api/advanced/live?after=2147483647&measured=0"]]);
});

test("a run's id is written into the path as one part of it", async () => {
  const {data, asked} = page();
  await data.run("a run/with?signs");
  assert.deepStrictEqual(asked, [["GET", "/api/advanced/runs/a%20run%2Fwith%3Fsigns"]]);
});

test("... in every question that names a run: the stretches, single frames, the marks and their window", async () => {
  const id = "a run/with?signs", part = "/api/advanced/runs/a%20run%2Fwith%3Fsigns";
  const {data, asked} = page({["GET " + part + "/marks"]: {left_out: 2, marks: []}});
  await data.candles(id, {pass: 4}, {step: 1});
  await data.frames(id, {whole: true}, {from: 1, to: 2});
  await data.marks(id, {pass: 4}, {from: 1, to: 2});
  assert.deepStrictEqual(asked.map(entry => entry[1]), [part + "/candles?pass=4&step=1",
    part + "/frames?whole=1&from=1&to=2", part + "/marks?pass=4", part + "/marks?pass=4&from=1&to=2"]);
});

test("what is asked once is kept", async () => {
  const {data, asked} = page({"GET /api/advanced/live": {frames: {state: "off", note: null}},
                              "GET /api/advanced/page": {settings: SETTINGS(), problem: null, saved: false}});
  await data.columns();
  await data.columns();
  assert.strictEqual((await data.page()).settings, (await data.page()).settings);
  assert.strictEqual(await data.liveOffered(), true);
  assert.strictEqual(await data.liveOffered(), true);
  assert.strictEqual(asked.length, 3);
  // the document in use is the answer's own: what a part changes, the next reader of page() sees
  assert.strictEqual(data.settings, (await data.page()).settings);
  assert.deepStrictEqual(plain(data.base()), {kind: "build_before"});
});

test("the switch of measured frames is offered only where a run can show them", async () => {
  const offered = frames => page({"GET /api/advanced/live": {state: "idle", frames}}).data.liveOffered();
  // A real rbench (its recorder keeps the frame file for itself), fake mode whose frame file is written at the
  // run's end, a rbench without the reader: no switch.
  for (const state of ["locked", "practice", "absent"]) {
    assert.strictEqual(await offered({state, note: null}), false, state);
  }
  // Fake mode with a frame file that grows: at rest, and when the dialog is first opened while such a run flies.
  for (const state of ["off", "waiting", "on", "ended", "slow", "unreadable"]) {
    assert.strictEqual(await offered({state, note: null}), true, state);
  }
  assert.strictEqual(await offered(undefined), false);
  const absent = page({"GET /api/advanced/live": {state: "idle", frames: {state: "absent", note: null}}});
  assert.strictEqual(await absent.data.liveOffered(), false);
  const failing = page({"GET /api/advanced/live": new Error("no such route")});
  assert.strictEqual(await failing.data.liveOffered(), false);
  assert.strictEqual(await failing.data.liveOffered(), false);
  assert.strictEqual(failing.asked.length, 2, "an answer that did not come is asked for again");
});

test("the marks of a time frame are asked once, and a window only when marks were left out", async () => {
  const path = "GET /api/advanced/runs/" + RUN + "/marks";
  const whole = page({[path]: {left_out: 0, marks: [{kind: "hitch", at_s: 21.4}]}});
  const first = await whole.data.marks(RUN, {pass: 4});
  assert.strictEqual(await whole.data.marks(RUN, {pass: 4}, {from: 19, to: 32}), first);
  await whole.data.marks(RUN, {whole: true});
  assert.deepStrictEqual(whole.asked.map(entry => entry[1].split("?")[1]), ["pass=4", "whole=1"]);
  // a run that has flown, a log that was read after the job: the marks are asked anew
  whole.data.on(() => {});
  whole.events("job_finished");
  await whole.data.marks(RUN, {pass: 4});
  assert.strictEqual(whole.asked.length, 3);
  const cut = page({[path]: {left_out: 12, marks: []}});
  await cut.data.marks(RUN, {pass: 4});
  await cut.data.marks(RUN, {pass: 4}, {from: 19, to: 32});
  await cut.data.marks(RUN, {pass: 4}, {from: 20, to: 25});
  assert.deepStrictEqual(cut.asked.map(entry => entry[1].split("?")[1]),
    ["pass=4", "pass=4&from=19&to=32", "pass=4&from=20&to=25"]);
});

test("the first table question after the screen is shown tells the engine to look now", async () => {
  const {data, asked} = page({"POST /api/advanced/table": {index: {building: false}}});
  await data.table({rows: "runs"});
  data.shown();
  const request = {rows: "runs", limit: 30};
  await data.table(request);
  await data.table(request);
  assert.deepStrictEqual(asked.map(entry => entry[2]),
    [{rows: "runs"}, {rows: "runs", limit: 30, fresh: true}, {rows: "runs", limit: 30}]);
  assert.deepStrictEqual(request, {rows: "runs", limit: 30}, "the part's own request is not changed");
});

test("two changes within half a second are one save, of the whole document", async () => {
  const {data, time, asked} = page({"GET /api/advanced/page": {settings: SETTINGS(), problem: "x", saved: false}});
  data.set(settings => { settings.watch.push(RUN); });
  assert.strictEqual(time.waiting(), 0, "nothing to change before the settings are there");
  await data.page();
  data.set(settings => { settings.table.rows = "zones"; });
  time.tick(300);
  data.set(settings => { settings.chart.type = "line"; });
  time.tick(499);
  assert.deepStrictEqual(puts(asked), []);
  time.tick(1);
  await settle();
  const sent = SETTINGS();
  sent.table.rows = "zones";
  sent.chart.type = "line";
  assert.deepStrictEqual(puts(asked), [["PUT", "/api/advanced/page", sent]]);
  time.tick(5000);
  await settle();
  assert.strictEqual(puts(asked).length, 1);
  // once it is saved, the sentence about a file that could not be read no longer holds
  assert.deepStrictEqual([(await data.page()).problem, (await data.page()).saved], [null, true]);
});

test("a save asked for while a measured pass flies is held, and sent once when it is over", async () => {
  const {RB, data, time, asked, events} = page({"GET /api/advanced/page": {settings: SETTINGS(), problem: null}});
  await data.page();
  RB.live.job = flying();
  data.set(settings => { settings.layout.panes[1].open = false; });
  time.tick(600);
  data.set(settings => { settings.colours.change = "none"; });
  time.tick(600);
  events("pass", "runner_log");
  time.tick(60000);
  await settle();
  assert.deepStrictEqual(puts(asked), [], "nothing is written while a measured pass flies");
  RB.live.job.current.stopped = {t: 400};
  events("runner_stopped");
  await settle();
  assert.strictEqual(puts(asked).length, 1);
  assert.strictEqual(puts(asked)[0][2].colours.change, "none");
  assert.strictEqual(puts(asked)[0][2].layout.panes[1].open, false);
  events("run_finished", "job_finished");
  time.tick(60000);
  await settle();
  assert.strictEqual(puts(asked).length, 1, "it is sent once");
});

test("a save the engine refuses is tried again with the next change only", async () => {
  const refusal = new Error("the page's settings cannot be saved by this build of rbench");
  const {data, time, asked, toasts, events} = page({
    "GET /api/advanced/page": {settings: SETTINGS(), problem: null}, "PUT /api/advanced/page": refusal});
  await data.page();
  data.set(settings => { settings.table.q = "alder"; });
  time.tick(500);
  await settle();
  events("runner_log");
  time.tick(60000);
  await settle();
  assert.strictEqual(puts(asked).length, 1);
  data.set(settings => { settings.table.q = "birch"; });
  time.tick(500);
  await settle();
  assert.strictEqual(puts(asked).length, 2);
  assert.strictEqual(toasts[0], "The settings of this page were not saved: " + refusal.message);
});

test("a refused save is said once while its words are on screen, and again for a later change", async () => {
  // Said once only, a user went on changing the page (a layout, a watched run) and found none of it kept.
  const refusal = new Error("the page's settings: table: the search text holds a control character");
  const words = "The settings of this page were not saved: " + refusal.message;
  let refuse = true;
  const {data, time, asked, toasts} = page({
    "GET /api/advanced/page": {settings: SETTINGS(), problem: null},
    "PUT /api/advanced/page": () => { if (refuse) throw refusal; return {settings: SETTINGS(), problem: null}; }});
  await data.page();
  const change = async text => {
    data.set(settings => { settings.table.q = text; });
    time.tick(500);
    await settle();
  };
  await change("a");
  assert.deepStrictEqual(toasts, [words]);
  await change("ab");                                   // two seconds later the first words still stand: not twice
  time.tick(1500);
  await change("abc");
  assert.deepStrictEqual([puts(asked).length, toasts.length], [3, 1]);
  time.tick(20000);                                     // long after they went: the next refusal is said again
  await change("abcd");
  assert.deepStrictEqual([puts(asked).length, toasts.length], [4, 2]);
  // a save that went through ends it: a later refusal is new, also right away
  refuse = false;
  await change("abcde");
  refuse = true;
  await change("abcdef");
  assert.deepStrictEqual([puts(asked).length, toasts.length], [6, 3]);
});

test("a base that is no longer there: the rows are asked against the build before, and the page says why", async () => {
  const kept = SETTINGS();
  kept.base = {kind: "run", id: RUN};
  const gone = base => Object.assign(new Error(base.kind === "run" ? "no run '" + base.id + "'"
    : "The build unknown of alder has no valid flight to set rows against."), {status: 404});
  let broken = null;
  const {data, time, asked, toasts} = page({
    "GET /api/advanced/page": {settings: kept, problem: null},
    "PUT /api/advanced/page": body => ({settings: body, problem: null}),
    "POST /api/advanced/table": body => {
      if (broken) throw broken;
      if (body.base && ["run", "build"].includes(body.base.kind) && !body.base.fine) throw gone(body.base);
      return {data: [{run: "r1"}], base: body.base || null, index: {building: false}};
    }});
  await data.page();
  const heard = [];
  data.on(what => heard.push(what));
  assert.strictEqual(data.baseProblem(), null);
  // The table's question, with the settings' base: refused, asked again against the first base, answered.
  const answer = await data.table({rows: "runs", columns: ["fps"], base: data.base()});
  assert.deepStrictEqual(plain(answer.data), [{run: "r1"}]);
  const posts = asked.filter(entry => entry[0] === "POST").map(entry => entry[2].base);
  assert.deepStrictEqual(posts, [{kind: "run", id: RUN}, {kind: "build_before"}]);
  assert.deepStrictEqual(heard, ["base"], "every part that shows a change asks again");
  assert.deepStrictEqual(plain(data.base()), {kind: "build_before"});
  assert.match(data.baseProblem(), /^The run that is the base is no longer there\. .* against the build before /);
  assert.ok(!data.baseProblem().includes(RUN), "no raw run id in the sentence");
  // The settings keep the user's base (the folder may come back), and nothing is written or shown as an error.
  assert.deepStrictEqual(plain(data.settings.base), {kind: "run", id: RUN});
  time.tick(5000);
  await settle();
  assert.deepStrictEqual([puts(asked).length, toasts.length], [0, 0]);
  // A second part that asked with the old base at the same moment is answered too, without a second notice.
  await data.table({rows: "runs", runs: [RUN], base: {kind: "run", id: RUN}});
  assert.deepStrictEqual(heard, ["base"]);
  // The tab is shown again: the kept base is tried once more (and refused again here).
  data.shown();
  assert.deepStrictEqual(plain(data.base()), {kind: "run", id: RUN});
  await data.table({rows: "runs", base: data.base()});
  assert.deepStrictEqual(plain(data.base()), {kind: "build_before"});
  // A build without a valid flight has its own sentence; choosing another base ends the note.
  data.set(settings => { settings.base = {kind: "build", runner: "alder", build: "unknown"}; });
  assert.strictEqual(data.baseProblem(), null);
  await data.table({rows: "runs", base: data.base()});
  assert.match(data.baseProblem(), /^The build that is the base has no valid flight\. /);
  data.set(settings => { settings.base = null; });
  assert.strictEqual(data.baseProblem(), null);
  assert.deepStrictEqual(plain(data.base()), {kind: "build_before"});
  // Every other failure is the asker's to show: a fault of the engine, and a 404 that is not about the base.
  broken = Object.assign(new Error("TypeError: unhashable type: 'list'"), {status: 500});
  data.set(settings => { settings.base = {kind: "run", id: RUN, fine: true}; });
  await assert.rejects(data.table({rows: "runs", base: data.base()}), /unhashable/);
  broken = Object.assign(new Error("no such thing"), {status: 404});
  await assert.rejects(data.table({rows: "runs", base: {kind: "previous"}}), /no such thing/);
  await assert.rejects(data.table({rows: "runs"}), /no such thing/);
  assert.strictEqual(data.baseProblem(), null);
});

test("a selection that is dropped: no run is selected, the address is the screen's own", () => {
  const {data, hashes} = page();
  const heard = [];
  data.on(what => heard.push(what));
  data.unselect();
  assert.deepStrictEqual([heard.length, hashes.length], [0, 0], "nothing was selected: nothing changes");
  data.select(RUN, 9);
  data.unselect();
  assert.strictEqual(data.sel, null);
  assert.deepStrictEqual(plain(hashes), [["advanced", "runs", RUN, 9], ["advanced"]]);
  assert.deepStrictEqual(heard, ["sel", "sel"]);
});

test("the settings as they were at first", async () => {
  const kept = SETTINGS();
  kept.watch = [RUN];
  kept.base = {kind: "previous"};
  const {data, time, asked} = page({"GET /api/advanced/page": {settings: kept, problem: null, saved: true},
                                    "PUT /api/advanced/page": {settings: SETTINGS(), problem: null, saved: true}});
  await data.page();
  const heard = [];
  data.on(what => heard.push(what));
  data.set(settings => { settings.table.q = "alder"; });
  await data.reset();
  time.tick(5000);
  await settle();
  assert.deepStrictEqual(puts(asked), [["PUT", "/api/advanced/page", {schema: "rbench-advanced-page-1"}]]);
  assert.deepStrictEqual(plain(data.settings), SETTINGS());
  assert.strictEqual((await data.page()).settings, data.settings);
  assert.deepStrictEqual(heard, ["settings", "settings", "base", "watch"]);
});

test("on and its off, and what each change is called", async () => {
  const {data, hashes} = page({"GET /api/advanced/page": {settings: SETTINGS(), problem: null}});
  await data.page();
  const heard = [];
  const off = data.on(what => heard.push(what));
  const other = [];
  data.on(what => other.push(what));
  data.select(RUN, 2);
  data.select(RUN, 2);                                   // the same again: no notice
  data.select(RUN);
  assert.deepStrictEqual(plain(data.sel), {run: RUN, zone: null});
  assert.deepStrictEqual(hashes, [["advanced", "runs", RUN, 2], ["advanced", "runs", RUN, null]]);
  data.setMode("several");
  data.setMode("several");
  data.set(settings => { settings.chart.scale = "all"; });
  data.set(settings => { settings.base = {kind: "previous"}; });
  data.set(settings => { settings.watch.push(RUN); });
  assert.deepStrictEqual(plain(data.base()), {kind: "previous"});
  assert.deepStrictEqual(heard, ["sel", "sel", "mode", "settings", "settings", "base", "settings", "watch"]);
  off();
  data.setMode("one");
  assert.strictEqual(heard.length, 8, "after off() nothing is heard");
  assert.strictEqual(other.length, 9);
  // a listener that fails does not keep the others from hearing
  data.on(() => { throw new Error("a part broke"); });
  const error = console.error;
  console.error = () => {};
  try { data.setMode("several"); } finally { console.error = error; }
  assert.strictEqual(other.length, 10);
});

test("a new selection brings One run back, whichever part selected it", async () => {
  const {data} = page({"GET /api/advanced/page": {settings: SETTINGS(), problem: null}});
  await data.page();
  data.select(RUN, 2);
  assert.strictEqual(data.mode, "one");
  assert.strictEqual(data.addToChart(RUN), true);        // "Add to chart" shows several runs
  assert.strictEqual(data.mode, "several");
  const heard = [];
  data.on(what => heard.push(what));
  data.select(RUN, 2);                                   // the selection that is made already: nothing changes
  assert.deepStrictEqual([data.mode, heard], ["several", []]);
  data.select(RUN, 1);
  assert.deepStrictEqual([data.mode, heard], ["one", ["sel", "mode"]]);
  assert.deepStrictEqual(plain(data.onChart), [RUN], "the runs on the chart stay on it");
});

test("the layout is kept as two panes that are open or not", async () => {
  const {data, time, asked} = page({"GET /api/advanced/page": {settings: SETTINGS(), problem: null}});
  assert.strictEqual(data.layout(), "all", "before the settings are there");
  await data.page();
  assert.strictEqual(data.layout(), "all");
  const heard = [];
  data.on(what => heard.push(what));
  data.setLayout("chart");
  assert.strictEqual(data.layout(), "chart");
  assert.deepStrictEqual(plain(data.settings.layout), {panes: [{id: "chart", size: null, open: true},
                                                                {id: "table", size: null, open: false}]});
  data.setLayout("table");
  assert.strictEqual(data.layout(), "table");
  data.setLayout("all");
  assert.strictEqual(data.layout(), "all");
  assert.deepStrictEqual(heard, ["settings", "settings", "settings"]);
  time.tick(500);
  await settle();
  assert.strictEqual(puts(asked).length, 1);
  // a file with no pane, or with panes this page does not know, is the first layout
  data.settings.layout = {panes: []};
  assert.strictEqual(data.layout(), "all");
  data.settings.layout = {panes: [{id: "side", size: 30, open: false}]};
  assert.strictEqual(data.layout(), "all");
});

test("the runs on the chart: four at most, one of them the base run", () => {
  const {data} = page();
  const heard = [];
  data.on(what => heard.push(what));
  assert.strictEqual(data.addToChart("a"), true);
  assert.deepStrictEqual([data.mode, data.chartBase], ["several", "a"]);
  assert.deepStrictEqual(heard, ["chart", "mode"]);
  for (const run of ["b", "c", "d"]) assert.strictEqual(data.addToChart(run), true);
  assert.strictEqual(data.addToChart("e"), false);
  assert.strictEqual(data.addToChart("b"), true, "a run that is on the chart already");
  assert.deepStrictEqual(plain(data.onChart), ["a", "b", "c", "d"]);
  data.setChartBase("c");
  data.setChartBase("x");
  assert.strictEqual(data.chartBase, "c");
  data.takeOff("c");
  assert.deepStrictEqual([plain(data.onChart), data.chartBase], [["a", "b", "d"], "a"]);
  data.takeOff("x");
  for (const run of ["a", "b", "d"]) data.takeOff(run);
  assert.deepStrictEqual([plain(data.onChart), data.chartBase], [[], null]);
});

test("while the engine reads the runs folder the rows are asked again: each second, each 5 beside a job", async () => {
  let building = true;
  const {data, time, events, setJob} = page({"POST /api/advanced/table": () => ({index: {building}})});
  let rows = 0;
  const off = data.on(what => { if (what === "rows") { rows += 1; data.table({rows: "runs"}); } });
  await data.table({rows: "runs"});
  await data.table({rows: "runs", runs: [RUN]});              // a second part asks: still one notice a second
  time.tick(999);
  assert.strictEqual(rows, 0);
  time.tick(1);
  await settle();
  assert.strictEqual(rows, 1);
  time.tick(1000);
  await settle();
  assert.strictEqual(rows, 2);
  // beside a job the engine reads a little at a time: every 5 seconds
  setJob(true);
  time.tick(1000);
  await settle();
  assert.strictEqual(rows, 3);
  time.tick(4999);
  await settle();
  assert.strictEqual(rows, 3);
  time.tick(1);
  await settle();
  assert.strictEqual(rows, 4);
  // an answer says the reading is over: the notices stop
  building = false;
  time.tick(5000);
  await settle();
  assert.strictEqual(rows, 5);
  time.tick(60000);
  await settle();
  assert.strictEqual(rows, 5);
  assert.strictEqual(time.waiting(), 0);
  // the end of a run, of a job or of a task is a change of the rows too; other events are not
  events("pass", "runner_log");
  assert.strictEqual(rows, 5);
  events("run_finished");
  events("task_finished");
  await settle();
  assert.strictEqual(rows, 7);
  // nobody shows rows any more (the tab was left): no notice, no question
  building = true;
  await data.table({rows: "runs"});
  off();
  time.tick(60000);
  await settle();
  assert.strictEqual(rows, 7);
  assert.strictEqual(time.waiting(), 0);
});

test("a chart that got a run's frames lets the rows be asked again: the table counts what is left", async () => {
  const OTHER = "20261201T103000Z-alder-a", THIRD = "20261201T104000Z-birch-a";
  const rows = [{run: RUN, frames_state: "not_read"}, {run: OTHER, frames_state: "ready"}];
  const {data} = page({"POST /api/advanced/table": {data: rows, index: {building: false, frames_to_read: 5}},
                       ["GET /api/advanced/runs/" + RUN + "/candles"]: {n: [1]},
                       ["GET /api/advanced/runs/" + RUN + "/marks"]: {left_out: 0, marks: []},
                       ["GET /api/advanced/runs/" + OTHER + "/candles"]: {n: [1]},
                       ["GET /api/advanced/runs/" + THIRD + "/candles"]: new Error("no frames to show"),
                       "POST /api/advanced/overlay": {runs: []}});
  const heard = [];
  data.on(what => heard.push(what));
  await data.table({rows: "runs"});
  assert.deepStrictEqual(heard, []);
  // A run the table knows as read: its chart reads nothing new.
  await data.candles(OTHER, {pass: 2}, {step: 1});
  assert.deepStrictEqual(heard, []);
  // A run whose frames were never read: the engine read them for this chart. The notice "rows" comes once, with
  // the answer, and nothing else of the user's is needed.
  const answer = await data.candles(RUN, {pass: 2}, {step: 1});
  assert.deepStrictEqual(plain(answer), {n: [1]}, "the chart gets its answer as before");
  assert.deepStrictEqual(heard, ["rows"]);
  await data.candles(RUN, {pass: 2}, {step: 0.5});
  await data.marks(RUN, {pass: 2});
  assert.deepStrictEqual(heard, ["rows"], "the same run again, at another step: nothing new was read");
  // Frames that did not come were not read.
  await assert.rejects(data.candles(THIRD, {pass: 2}, {step: 1}));
  assert.deepStrictEqual(heard, ["rows"]);
  // Runs on one chart: the engine reads the frames of each run that was never read.
  await data.overlay({runs: [RUN, OTHER], zone: 1});
  assert.deepStrictEqual(heard, ["rows"]);
  await data.overlay({runs: [RUN, THIRD], zone: 1});
  assert.deepStrictEqual(heard, ["rows", "rows"]);
  // A table that says "never read" again (the kept frames were deleted): the next chart counts again.
  rows[1].frames_state = "not_read";
  await data.table({rows: "runs"});
  await data.candles(OTHER, {pass: 2}, {step: 1});
  assert.deepStrictEqual(heard, ["rows", "rows", "rows"]);
});

test("a page that cannot reach rbench does not ask the rows again by itself; it does when rbench is back", async () => {
  const {RB, data, time, events} = page({"POST /api/advanced/table": {index: {building: true}}});
  let away = false, rows = 0;
  RB.reconnecting = () => away;
  data.on(what => { if (what === "rows") { rows += 1; data.table({rows: "runs"}); } });
  // The engine still reads the runs folder: the rows are asked again each second.
  await data.table({rows: "runs"});
  time.tick(1000);
  await settle();
  assert.strictEqual(rows, 1);
  // rbench ends (the page was left open in a browser). The second that was counting runs out and nothing is asked:
  // the event stream's own tries are all that asks then.
  away = true;
  time.tick(60000);
  await settle();
  assert.deepStrictEqual([rows, time.waiting()], [1, 0], "no notice, and no timer that would bring one");
  // Another event of the page's own changes nothing ...
  events("pass");
  assert.strictEqual(rows, 1);
  // ... and rbench answering again brings the rows that were held back: once, and then each second as before.
  away = false;
  events("reconnected");
  await settle();
  assert.strictEqual(rows, 2);
  time.tick(1000);
  await settle();
  assert.strictEqual(rows, 3);
  // The run that flew during a break ends as the first thing the page hears: that asks for the rows, once.
  away = true;
  time.tick(60000);
  await settle();
  assert.strictEqual(rows, 3);
  away = false;
  events("run_finished");
  events("reconnected");
  await settle();
  assert.strictEqual(rows, 4);
  // A break during which no rows were waited for asks nothing when it ends.
  const quiet = page({"POST /api/advanced/table": {index: {building: false}}});
  let heard = 0;
  quiet.RB.reconnecting = () => false;
  quiet.data.on(what => { if (what === "rows") heard += 1; });
  await quiet.data.table({rows: "runs"});
  quiet.events("reconnected");
  assert.strictEqual(heard, 0);
});
