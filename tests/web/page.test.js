// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The page as a whole: every script loads in the order of index.html, every screen is registered, and the helpers
// every screen formats its figures with answer as the screens expect.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, scripts, plain, example, touched} = require("./load.js");

// The parts of the Advanced screen that a pane file may register, and where the screen puts each.
const PANES = ["frames", "over", "table", "map", "watch", "tape", "live"];

test("every script of index.html loads, in its order, without touching the page", () => {
  const files = scripts();
  assert.deepStrictEqual(files.slice(0, 2), ["app.js", "charts.js"]);
  const RB = load(files);
  assert.deepStrictEqual(touched(), [], "a script looked for an element, or made one, while it loaded");
  const views = files.filter(name => name.startsWith("views/")).map(name => name.slice(6, -3));
  assert.deepStrictEqual(Object.keys(RB.views).sort(), views.slice().sort());
  assert.deepStrictEqual(plain(RB.TABS.map(tab => tab[0])).sort(), views.slice().sort());
});

test("the Advanced screen's scripts come before the screens, the shared ones first", () => {
  const files = scripts();
  assert.deepStrictEqual(files.slice(0, 11), ["app.js", "charts.js", "shots.js", "advcore.js", "advdata.js",
    "advcharts.js", "advtable.js", "advframes.js", "advover.js", "advlive.js", "advextra.js"]);
  assert.ok(files.slice(11).every(name => name.startsWith("views/")));
  assert.strictEqual(files.indexOf("views/advanced.js"), files.indexOf("views/compare.js") + 1);
  // advcore.js alone makes RB.adv: a pane file loaded without it has nothing to register on.
  assert.strictEqual(load(["app.js", "charts.js"]).adv, undefined);
  const RB = load(["app.js", "charts.js", "advcore.js"]);
  assert.deepStrictEqual(plain(RB.adv.panes), {});
  const shared = load(["app.js", "charts.js", "advcore.js", "advdata.js", "advcharts.js"]).adv;
  assert.deepStrictEqual(plain(shared.panes), {}, "what the parts share registers no part itself");
  assert.ok(shared.data && shared.draw);
});

test("a pane that is registered has a title and can be mounted", () => {
  const RB = load(scripts());
  for (const [id, pane] of Object.entries(RB.adv.panes)) {
    assert.ok(PANES.includes(id), "the screen has no place for a pane called " + id);
    assert.strictEqual(typeof pane.title, "string", id);
    assert.ok(pane.title.length > 0, id);
    assert.strictEqual(typeof pane.mount, "function", id);
  }
});

test("figures are written as the screens write them", () => {
  const RB = load(["app.js", "charts.js"]);
  assert.strictEqual(RB.pct(1.2), "+1.2 %");
  assert.strictEqual(RB.pct(-9.04), "-9.0 %");
  // A change that rounds to zero is written one way: the sign is the shown figure's, not the unrounded one's.
  assert.deepStrictEqual([0.04, -0.04, 0, -0.0004].map(RB.pct), ["0.0 %", "0.0 %", "0.0 %", "0.0 %"]);
  assert.deepStrictEqual([0.06, -0.06].map(RB.pct), ["+0.1 %", "-0.1 %"]);
  assert.strictEqual(RB.pct(null), "-");
  assert.strictEqual(RB.fmt(29.4505, 2), "29.45");
  assert.strictEqual(RB.fmt(null), "-");
  assert.strictEqual(RB.gb(7616), "7.4 GB");
  assert.strictEqual(RB.zoneText([1, 2, 3, 4, 5, 6]), "1-6");
  assert.deepStrictEqual(plain(RB.charts.axis(100, 5)), {max: 100, step: 20, ticks: [0, 20, 40, 60, 80, 100]});
});

test("a time is the PC's own, and says the UTC time of the run's folder when it is pointed at", () => {
  assert.strictEqual(new Date("2026-12-01T10:00:00Z").getHours(), 11, "the tests' own zone (load.js) is in use");
  const RB = load(["app.js"]);
  const both = text => { const el = RB.time(text); return [el.kids[0].text, el.attrs.title]; };
  for (const [kept, own, utc] of [
    ["2026-12-29T13:05:12Z", "2026-12-29 14:05", "2026-12-29 13:05 UTC"],
    ["20261229T130512Z-alder-a", "2026-12-29 14:05", "2026-12-29 13:05 UTC"],             // a run's id
    ["2026-07-01T09:00:58.800Z", "2026-07-01 11:00", "2026-07-01 09:00 UTC"],
    ["2026-12-31T23:30:00Z", "2027-01-01 00:30", "2026-12-31 23:30 UTC"],
    // The hour that comes twice in October, and the one that does not come in March.
    ["2026-10-25T00:30:00Z", "2026-10-25 02:30", "2026-10-25 00:30 UTC"],
    ["2026-10-25T01:30:00Z", "2026-10-25 02:30", "2026-10-25 01:30 UTC"],
    ["2026-03-29T00:59:59Z", "2026-03-29 01:59", "2026-03-29 00:59 UTC"],
    ["2026-03-29T01:00:00Z", "2026-03-29 03:00", "2026-03-29 01:00 UTC"]]) {
    assert.deepStrictEqual(both(kept), [own, utc]);
    assert.deepStrictEqual([RB.stamp(kept), RB.utc(kept)], [own, utc]);
  }
  // A time that is missing is a dash, and one that is none stays as it is: never a made-up one, never an error.
  for (const [nothing, shown] of [[null, "-"], [undefined, "-"], ["", "-"], ["2026-02-30T10:00:00Z"],
                                  ["2026-13-01T10:00:00Z"], ["20260101T256000Z-alder-a"], ["yesterday"], ["2026-12-29"],
                                  ["2026-12-29T14:05:12+01:00"]]) {
    assert.deepStrictEqual(both(nothing), [shown || nothing, undefined]);
    assert.strictEqual(RB.utc(nothing), null);
  }
});

test("a sentence of the engine with a time in it says the PC's own", () => {
  const RB = load(["app.js"]);
  // An element of load.js: its texts, a time among them as [what is shown, what it says when pointed at].
  const read = el => el.kids.flatMap(kid => typeof kid === "string" ? kid : kid.text !== undefined ? kid.text
    : kid.tag === "time" ? [[kid.kids[0].text, kid.attrs.title]] : read(kid));
  const limit = "the limit is used up until 2026-12-29 23:05 UTC; try again then";
  const own = ["the limit is used up until ", ["2026-12-30 00:05", "2026-12-29 23:05 UTC"], "; try again then"];
  const said = text => read(RB.h("p", null, RB.said(text)));
  assert.deepStrictEqual(said(limit), own);
  assert.deepStrictEqual(read(RB.statusLine("warn", limit, limit)), [...own, ...own]);
  assert.deepStrictEqual(read(RB.errorBox(new Error(limit), "No")).slice(0, 4), ["No", ...own]);
  // What else is in a sentence stays, and so do the lines of a log, which are read beside the log.
  for (const text of ["a run is live", "", "2026-12-29T23:05:00.123Z  INFO started", "run 20261229T230500Z-alder-a"]) {
    assert.deepStrictEqual(said(text), [text]);
  }
});

/** The page with a stand-in for the browser's fetch: one answer of this status, type and body. */
function asking(status, type, body) {
  return load(["app.js"], {fetch: async () => ({
    ok: status >= 200 && status < 300, status, headers: {get: () => type},
    json: async () => JSON.parse(body), text: async () => body})});
}

test("an answer that cannot be read is an error, never nothing", async () => {
  // A number no browser reads (the engine writes null there today), or an answer that was cut off: a part that
  // took it for "nothing" would wait for ever or fail on a null.
  for (const body of ['{"data": [{"cells": [Infinity]}]}', '{"rows": [1, 2', ""]) {
    const RB = asking(200, "application/json; charset=utf-8", body);
    await assert.rejects(RB.api.post("/api/advanced/table", {}), error => {
      assert.ok(error instanceof RB.ApiError, "an ApiError, so that the part shows its error box");
      assert.deepStrictEqual([error.status, error.code, error.method, error.path],
        [200, "internal", "POST", "/api/advanced/table"]);
      assert.strictEqual(RB.errorText(error), "rbench's engine gave an answer that cannot be read");
      return true;
    });
  }
  // What can be read is given as it is, null too; an answer that is not OK keeps its status and its sentence.
  assert.deepStrictEqual(plain(await asking(200, "application/json", '{"total": 3}').api.get("/api/runs")), {total: 3});
  assert.strictEqual(await asking(200, "application/json", "null").api.get("/api/jobs/current"), null);
  assert.strictEqual(await asking(200, "text/markdown", "# Report").api.text("/api/runs/x/report.md"), "# Report");
  const refused = asking(409, "application/json", '{"error": {"code": "busy", "message": "A benchmark runs."}}');
  await assert.rejects(refused.api.get("/api/advanced/runs/x/candles"), error => {
    assert.deepStrictEqual([error.status, error.code, error.message], [409, "busy", "A benchmark runs."]);
    return true;
  });
  await assert.rejects(asking(500, "application/json", "<html>").api.get("/api/runs"), error => {
    assert.deepStrictEqual([error.status, error.code], [500, "internal"]);
    return true;
  });
});

test("the tab row: which edge cuts tabs off, how far it moves for a tab, and what the wheel does", () => {
  const RB = load(["app.js"]);
  // No edge is marked where every tab fits (a wide window): nothing of the row changes there.
  assert.deepStrictEqual(plain(RB.tabCuts(0, 923, 923)), [false, false]);
  assert.deepStrictEqual(plain(RB.tabCuts(0, 543, 798)), [false, true]);
  assert.deepStrictEqual(plain(RB.tabCuts(130, 543, 798)), [true, true]);
  assert.deepStrictEqual(plain(RB.tabCuts(255, 543, 798)), [true, false]);
  assert.deepStrictEqual(plain(RB.tabCuts(254.6, 543, 798)), [true, false], "a row at its end by a part of a pixel");
  // A window 900 px wide at Windows' 125 %: the row is at its very end, and its rounded figures leave 1.2 px.
  assert.deepStrictEqual(plain(RB.tabCuts(268.8, 528, 798)), [true, false], "no tab is cut off: nothing is dimmed");
  assert.deepStrictEqual(plain(RB.tabCuts(266, 528, 798)), [true, true], "four pixels are more than a rounding");
  // A tab is brought into sight whole, with 28 px of its neighbour beside it: the fade lies over the neighbour.
  const row = {left: 137, right: 680};
  assert.strictEqual(RB.tabShift(row, {left: 300, right: 380}, true, true), 0, "in sight: the row stays");
  assert.strictEqual(RB.tabShift(row, {left: 687, right: 782}, true, true), 130);
  assert.strictEqual(RB.tabShift(row, {left: 687, right: 754}, true, false), 74, "the last tab: to the row's end");
  assert.strictEqual(RB.tabShift(row, {left: 100, right: 160}, true, true), -65);
  assert.strictEqual(RB.tabShift(row, {left: 100, right: 160}, false, true), -37, "the first tab: to the row's start");
  assert.strictEqual(RB.tabShift(row, {left: 640, right: 670}, true, true), 18, "clear of the fade, not only in sight");
  // The wheel moves a row that does not fit, sideways; the page moves as ever when every tab fits.
  const turn = more => Object.assign({deltaX: 0, deltaY: 100, deltaMode: 0, ctrlKey: false}, more);
  assert.strictEqual(RB.tabWheel(turn(), 543, 798), 100);
  assert.strictEqual(RB.tabWheel(turn({deltaY: -100}), 543, 798), -100);
  assert.strictEqual(RB.tabWheel(turn({deltaY: 3, deltaMode: 1}), 543, 798), 120, "a wheel that counts in lines");
  assert.strictEqual(RB.tabWheel(turn({deltaY: 1, deltaMode: 2}), 543, 798), 543, "... or in pages");
  assert.strictEqual(RB.tabWheel(turn(), 923, 923), 0, "every tab fits: the page scrolls");
  assert.strictEqual(RB.tabWheel(turn({ctrlKey: true}), 543, 798), 0, "Ctrl and the wheel is the zoom");
  assert.strictEqual(RB.tabWheel(turn({deltaX: 120, deltaY: 4}), 543, 798), 0, "a sideways turn: the row's own");
});

test("runners that are not in the library are lent colours of their own", async () => {
  const SET = ["#338ced", "#e76624", "#00a888", "#c46fd6", "#c9a227", "#e05d8b"];
  const RB = load(["app.js"]);
  // The library has one runner; two more have runs in the data folder (copied from another PC, or removed here).
  RB.data.runners = [{id: "alder", color: SET[0]}];
  const lent = () => ["alder", "birch", "spruce"].map(id => RB.colorOf(id));
  assert.deepStrictEqual(plain(lent()), [SET[0], SET[1], SET[2]], "each its own, the library's runner its own");
  // The same on every part of the page, in whatever order the parts ask, for as long as the page is open.
  assert.deepStrictEqual(plain(["spruce", "birch", "alder", "spruce"].map(id => RB.colorOf(id))),
    [SET[2], SET[1], SET[0], SET[2]]);
  // The library is read again and nothing of it changed: nothing changes here.
  RB.api.get = async () => [{id: "alder", color: SET[0]}];
  await RB.loadRunners();
  assert.deepStrictEqual(plain(lent()), [SET[0], SET[1], SET[2]]);
  // spruce is added to the library, which gives it its own second colour: the one birch was lent. The library's
  // runner has its colour, and birch is lent another that no runner has.
  RB.api.get = async () => [{id: "alder", color: SET[0]}, {id: "spruce", color: SET[1]}];
  await RB.loadRunners();
  assert.deepStrictEqual(plain(lent()), [SET[0], SET[2], SET[1]]);
  assert.strictEqual(new Set(lent()).size, 3, "no two runners share a colour");
  assert.strictEqual(RB.colorOf(""), RB.NEUTRAL, "no runner: the grey");
});

test("more runners than colours: the colour that the fewest runners have, the earliest of the set first", () => {
  const SET = ["#338ced", "#e76624", "#00a888", "#c46fd6", "#c9a227", "#e05d8b"];
  const RB = load(["app.js"]);
  // Three runners of the library and ten without: the first three of those still get a colour of their own.
  RB.data.runners = ["alder", "birch", "spruce"].map((id, n) => ({id, color: SET[n]}));
  const loose = Array.from({length: 10}, (_none, n) => ["alder", "birch", "spruce"][n % 3] + "-copy-" + (n + 1));
  const lent = loose.map(id => RB.colorOf(id));
  assert.deepStrictEqual(plain(lent.slice(0, 3)), SET.slice(3));
  // From the seventh runner on colours are shared, evenly: no colour has three runners while another has one.
  assert.deepStrictEqual(plain(lent.slice(3, 9)), SET, "the fourth to the ninth: one more runner for each colour");
  assert.strictEqual(lent[9], SET[0]);
  // A runner of the library never changes its colour for a runner outside it, and what was lent stays.
  assert.deepStrictEqual(plain(["alder", "birch", "spruce"].map(id => RB.colorOf(id))), SET.slice(0, 3));
  assert.deepStrictEqual(plain(loose.map(id => RB.colorOf(id))), plain(lent));
});

test("a switch is named by its own label for a screen reader, whatever its tip says", () => {
  const RB = load(["app.js"]);
  // The Run tab's "Screenshots" has a tip, "Needs the warm lap": the tip must never stand in for the name.
  const pictures = RB.switchEl("Screenshots", false, () => {}, {disabled: true, title: "Needs the warm lap"});
  assert.deepStrictEqual([pictures.attrs.role, pictures.attrs["aria-label"], pictures.attrs.title],
    ["switch", "Screenshots", "Needs the warm lap"]);
  assert.strictEqual(pictures.kids[pictures.kids.length - 1].text, "Screenshots", "the label stays in sight");
  // Every switch of the app is made here: each says its own label.
  for (const label of ["Warm lap before measuring", "Warm lap", "Include invalid runs", "Include pre-releases",
                       "Check for rbench updates once a day (never during a run)",
                       "Open the live view when a job starts"]) {
    assert.strictEqual(RB.switchEl(label, true).attrs["aria-label"], label);
  }
  // A switch that stands beside its words gets its name from who made it (the dialog "Page settings").
  assert.ok(!("aria-label" in RB.switchEl("", true).attrs));
});

test("the Run tab's plan: the count of first starts and its verb agree", () => {
  const RB = load(scripts());
  assert.strictEqual(RB.firstStartWords(1), "the first start of a build adds a few minutes");
  assert.strictEqual(RB.firstStartWords(2), "2 first starts of a build add a few minutes");
  assert.strictEqual(RB.firstStartWords(3), "3 first starts of a build add a few minutes");
});

test("a count and its noun agree", () => {
  const RB = load(["app.js"]);
  assert.deepStrictEqual([0, 1, 2, 12].map(n => RB.plural(n, "run")), ["0 runs", "1 run", "2 runs", "12 runs"]);
});

test("an engine's sentence with \"(s)\" is said with the right noun, and nothing else in it is touched", () => {
  const RB = load(["app.js"]);
  for (const [engine, said] of [
    ["1 check(s) failed: The measured lap was not clean.", "1 check failed: The measured lap was not clean."],
    ["6 check(s) failed: One. Two.", "6 checks failed: One. Two."],
    ["found 3 fps line(s) with pipelines being made (most 2); 1 hitch line(s) that waited; 1 draw(s) waited",
     "found 3 fps lines with pipelines being made (most 2); 1 hitch line that waited; 1 draw waited"],
    ["0 in 12 fps line(s)", "0 in 12 fps lines"],                             // the nearest number is the noun's
    ["1 in 2 feature and 1 context line(s), 5.6 ms", "1 in 2 feature and 1 context line, 5.6 ms"],
    ["1 row(s) do not have 20 fields", "1 row(s) do not have 20 fields"],     // "1 row do not" would be worse
    ["found 1 hitch line(s); evidence `ready: 1 plugin(s)`", "found 1 hitch line; evidence `ready: 1 plugin(s)`"],
    ["unknown key(s): fps", "unknown key(s): fps"], ["Took (s)", "Took (s)"], ["", ""],
    // rbench's own lines of a run: two counts in one line, and a line that ends with another log's own words.
    ["deadline 1200 s, 4 accept(s) sent; the runner reports 0 pipeline(s) being made",
     "deadline 1200 s, 4 accepts sent; the runner reports 0 pipelines being made"],
    ["2 start(s); its log: ready: 1 plugin(s) | 3 script(s)", "2 starts; its log: ready: 1 plugin(s) | 3 script(s)"],
    ["the hook's log ends: ready: 0 plugin(s)", "the hook's log ends: ready: 0 plugin(s)"],
    ["Its last lines: 2 file(s) read", "Its last lines: 2 file(s) read"],
    ["runner: WARNING stall | 2 draw(s) wait", "runner: WARNING stall | 2 draw(s) wait"]]) {
    assert.strictEqual(RB.counted(engine), said);
  }
  const node = {};
  assert.deepStrictEqual([RB.counted(node) === node, RB.counted(null)], [true, null], "what is no text stays as it is");
});

// ---------------------------------------------------------------- the page, started as a browser starts it

/** Lets what the page awaits arrive. */
const settle = () => new Promise(resolve => setImmediate(resolve));

/** A clock that is counted, not waited for: tick(ms) runs every timer and every interval that falls due, in order,
    and lets the page's own waiting (its answers) arrive after each. */
function clock() {
  let now = 0, seq = 0;
  const timers = new Map();
  const set = (fn, ms, every) => { timers.set(++seq, {fn, at: now + (ms || 0), every}); return seq; };
  return {
    now: () => now,
    setTimeout: (fn, ms) => set(fn, ms, 0), clearTimeout: id => { timers.delete(id); },
    setInterval: (fn, ms) => set(fn, ms, ms), clearInterval: id => { timers.delete(id); },
    sleep: ms => { now += ms; },                        // the PC sleeps: the time goes on, no timer comes
    async tick(ms) {
      const end = now + ms;
      for (;;) {
        const due = [...timers].filter(entry => entry[1].at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
        if (!due) break;
        now = Math.max(now, due[1].at);                 // after a sleep a timer comes late
        if (due[1].every) due[1].at += due[1].every; else timers.delete(due[0]);
        due[1].fn();
        await settle();
      }
      now = end;
    }};
}

const TAB_PX = 80, TAB_GAP = 2, ROW_LEFT = 137;       // the stand-in tab row: ten tabs of one width

/** The page (app.js alone) on stand-ins that a test can read and move: a counted clock; an engine that writes down
    what it is asked and answers while `world.up`, with `world.status`; event streams that open while it is up and
    fail at once while it is not (`world.streams`: each with its address and the clock's time; `world.refused`: the
    stream alone is refused; a page that rbench does not know, `world.status` 403, gets none either;
    `world.takes`: ms until it opens or fails; `world.holds`: ms until an open one breaks);
    a tab row with a width (`world.row`), whose tabs know where they stand; the browser's watchers of a size
    (`world.watchers`); how many icons were drawn (`world.icons`); what the browser tells the window
    (`world.tell("pagehide")`); which start of rbench answers (`world.start`) and how often the page loaded itself
    anew (`world.loads`); and the window itself (`world.window`), with how far the page is moved.
    views(world): the screens of the test's own, by tab, and the place to set up what is there when the page starts;
    files: the page's scripts, when a test needs more. */
async function started(hash, views, files) {
  const time = clock();
  const world = {time, up: true, status: 200, refused: false, takes: 0, holds: null, icons: 0,
                 asked: [], streams: [], watchers: [], heard: [], tabPx: TAB_PX, start: "one", loads: 0, kept: {},
                 answers: {"/api/state": {setup_done: true, fake: false}, "/api/runners": [], "/api/tasks": [],
                           "/api/jobs/current": null}};
  function Node() {}
  const byId = new Map();
  const none = {left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0};
  const beside = (el, step) => {
    const all = el.parentNode ? el.parentNode.children : [];
    return all[all.indexOf(el) + step] || null;
  };
  const element = tag => {
    const names = new Set();
    const el = Object.assign(Object.create(Node.prototype), {
      tag, attrs: {}, kids: [], style: {}, dataset: {}, heard: {}, parentNode: null, drawn: 0, hidden: false,
      classList: {add: name => names.add(name), remove: name => names.delete(name), contains: name => names.has(name),
                  toggle: (name, on) => { if (on) names.add(name); else names.delete(name); }},
      classes: () => [...names].sort().join(" "),
      append(...kids) {
        for (const kid of kids) {
          if (kid instanceof Node) {                              // as in a browser: it leaves the place it had
            if (kid.parentNode) kid.parentNode.kids = kid.parentNode.kids.filter(other => other !== kid);
            kid.parentNode = el;
          }
          el.kids.push(kid);
        }
      },
      replaceChildren(...kids) { el.kids = []; el.drawn += 1; el.append(...kids); },
      setAttribute(name, value) { el.attrs[name] = String(value); if (name === "id") byId.set(String(value), el); },
      getAttribute: name => (name in el.attrs ? el.attrs[name] : null),
      removeAttribute(name) { delete el.attrs[name]; },
      addEventListener(type, fn) { (el.heard[type] = el.heard[type] || []).push(fn); },
      querySelector: () => el.children.find(kid => kid.attrs["aria-selected"] === "true") || null,
      querySelectorAll: () => [], matches: () => false, closest: () => null, contains: () => false,
      focus() {}, remove() {},
      getBoundingClientRect() {
        const row = el.parentNode, at = row && row.attrs.id === "tabs" ? row.children.indexOf(el) : -1;
        if (el.attrs.id === "tabs") return Object.assign({}, none, {left: ROW_LEFT, right: ROW_LEFT + el.clientWidth});
        if (at < 0) return none;
        const left = ROW_LEFT + at * (world.tabPx + TAB_GAP) - row.scrollLeft;
        return Object.assign({}, none, {left, right: left + world.tabPx});
      }});
    Object.defineProperties(el, {
      children: {get: () => el.kids.filter(kid => kid instanceof Node)},
      previousElementSibling: {get: () => beside(el, -1)}, nextElementSibling: {get: () => beside(el, 1)}});
    return el;
  };
  const row = world.row = element("nav");
  row.setAttribute("id", "tabs");
  let left = 0;
  Object.assign(row, {clientWidth: 543});
  Object.defineProperties(row, {
    scrollWidth: {get: () => row.children.length * (world.tabPx + TAB_GAP) - TAB_GAP},
    // as a browser: a row cannot be moved past its ends
    scrollLeft: {get: () => left,
                 set: value => { left = Math.max(0, Math.min(row.scrollWidth - row.clientWidth, value)); }}});
  const document = {
    heard: {}, readyState: "complete", visibilityState: "visible", hidden: false, activeElement: null,
    body: element("body"),
    addEventListener(type, fn) { (document.heard[type] = document.heard[type] || []).push(fn); },
    getElementById(id) { if (!byId.has(id)) element("div").setAttribute("id", id); return byId.get(id); },
    createElement: element, createTextNode: text => ({text}),
    createElementNS(_space, tag) { if (tag === "use") world.icons += 1; return element(tag); },
    querySelector: () => null, querySelectorAll: () => []};
  function EventSource(url) {
    Object.assign(this, {url, at: time.now(), closed: false, heard: {}});
    world.streams.push(this);
    time.setTimeout(() => {
      if (this.closed) return;
      const refused = world.up && (world.refused || world.status === 403);
      this.readyState = refused ? 2 : world.up ? 1 : 0;            // as a browser: 2 when somebody answered and said no
      if (this.readyState !== 1) { this.onerror(); return; }
      this.onopen();
      if (world.holds !== null) time.setTimeout(() => { if (!this.closed) this.onerror(); }, world.holds);
    }, world.takes);
  }
  EventSource.prototype.addEventListener = function (type, fn) { this.heard[type] = fn; };
  EventSource.prototype.close = function () { this.closed = true; };
  EventSource.prototype.send = function (ev) { this.heard[ev.type]({data: JSON.stringify(ev)}); };
  function ResizeObserver(fn) { Object.assign(this, {fn, seen: new Set()}); world.watchers.push(this); }
  ResizeObserver.prototype.observe = function (el) { this.seen.add(el); };
  ResizeObserver.prototype.unobserve = function (el) { this.seen.delete(el); };
  ResizeObserver.prototype.disconnect = function () { this.seen.clear(); };
  const fetch = async (path, init) => {
    const name = path.split("?")[0];
    world.asked.push(`${init.method} ${name}`);
    if (!world.up) throw new TypeError("Failed to fetch");
    return {ok: world.status === 200, status: world.status,
            headers: {get: header => (header === "X-Rbench-Start" ? world.start : "application/json")},
            json: async () => {
              const answer = name in world.answers ? world.answers[name] : {};
              return typeof answer === "function" ? answer(init.body ? JSON.parse(init.body) : null) : answer;
            }};
  };
  const told = {};
  world.tell = type => { for (const fn of told[type] || []) fn({type}); };
  const RB = world.RB = load(files || ["app.js"], {
    addEventListener(type, fn) { world.window = this; (told[type] = told[type] || []).push(fn); },
    scrollY: 0, scrollBy(_across, by) { this.scrollY += by; }, performance: {now: time.now},
    document, Node, EventSource, ResizeObserver, fetch, setTimeout: time.setTimeout, clearTimeout: time.clearTimeout,
    setInterval: time.setInterval, clearInterval: time.clearInterval,
    Date: class extends Date { static now() { return time.now(); } },
    location: {hash, origin: "http://127.0.0.1:1", replace(next) { this.hash = next; }, reload() { world.loads += 1; }},
    sessionStorage: {getItem: name => (name === "rb.job" && world.stored ? JSON.stringify(world.stored)
                       : world.kept[name] || null),
                     setItem(name, value) { world.kept[name] = value; }, removeItem() {}}});
  Object.assign(RB.views, views ? views(world) : {});
  RB.subscribe(batch => world.heard.push(...batch.map(ev => ev.type)));
  world.pill = () => { const kids = document.getElementById("statusPill").kids; return kids[kids.length - 1]; };
  world.main = () => document.getElementById("main");
  world.document = document;
  /** The words at the top of the page, below its bar (null: nothing stands there). */
  world.banner = () => {
    const words = el => (el.kids || []).map(kid => (typeof kid.text === "string" ? kid.text : words(kid))).join(" ");
    const banner = document.getElementById("topBanner");
    return banner.hidden || !banner.kids.length ? null : words(banner).trim().replace(/ +/g, " ");
  };
  world.pillDrawn = () => document.getElementById("statusPill").drawn;
  for (const fn of document.heard.DOMContentLoaded) fn();
  await settle();
  await time.tick(0);
  return world;
}
/** What the row is now: how far it is moved, of how far it can be, and which edges are marked as cutting tabs. */
const rowNow = row => [row.scrollLeft, row.scrollWidth - row.clientWidth, row.classes()];

test("the tab row follows its own width, not only the window's: the page's scroll bar comes and goes", async () => {
  // A window 900 px wide: the row has 543 px for ten tabs that need 818. "About", the last tab, is open: the row
  // stands at its end, and only its left edge cuts tabs.
  const world = await started("#/about");
  const row = world.row;
  assert.deepStrictEqual(rowNow(row), [275, 275, "cut-left"]);
  // The browser tells the page when the row itself, or one of its tabs, changes its width.
  assert.strictEqual(world.watchers.length, 1, "one watcher of sizes: the tab row's");
  const watcher = world.watchers[0];
  assert.ok(watcher.seen.has(row), "the row's own width is watched");
  assert.deepStrictEqual(row.children.filter(tab => !watcher.seen.has(tab)).map(tab => tab.attrs.id), [],
    "and the width of each tab in it");
  // The page that was drawn is longer than the window: its scroll bar takes 15 px from the row. Nothing moves the
  // row by itself; the window's width did not change, so no "resize" comes.
  row.clientWidth = 528;
  assert.deepStrictEqual(rowNow(row), [275, 290, "cut-left"], "as the browser leaves it: About is cut by 15 px");
  watcher.fn([]);
  assert.deepStrictEqual(rowNow(row), [290, 290, "cut-left"], "the open tab is whole in sight again");
  // The scroll bar goes again (a short page): the row is wider, and stands at its end.
  row.clientWidth = 543;
  watcher.fn([]);
  assert.deepStrictEqual(rowNow(row), [275, 275, "cut-left"]);
  // A window that is not drawn gives the row no width for a moment: the row is left where it stands.
  row.clientWidth = 0;
  watcher.fn([]);
  row.clientWidth = 543;
  watcher.fn([]);
  assert.deepStrictEqual(rowNow(row), [275, 275, "cut-left"]);
  // The tabs themselves get wider (another font arrives): what is in the row changed, not the row.
  world.tabPx = 90;
  watcher.fn([]);
  assert.deepStrictEqual(rowNow(row), [375, 375, "cut-left"]);
  // Another tab is opened: its tabs are new elements, and they are the ones that are watched now.
  world.RB.go("advanced");
  world.RB.render();
  await settle();
  assert.deepStrictEqual([...watcher.seen].filter(el => el !== row && el.parentNode !== row), [],
    "no tab that is gone");
  assert.strictEqual(watcher.seen.size, 11, "the row and its ten tabs");
});

test("the open tab is brought into sight again after its page has been drawn", async () => {
  // The page of About brings the window's scroll bar while it is drawn: 15 px less for the row. No watcher is
  // asked here: the page itself looks at the row once the tab's page is there.
  const world = await started("#/about", made => ({about: async () => { made.row.clientWidth = 528; }}));
  await settle();
  assert.deepStrictEqual(rowNow(world.row), [290, 290, "cut-left"]);
  // A tab further left is opened: the row moves back for it, and now both of its edges cut tabs and are marked.
  world.RB.views.lab = async () => {};
  world.RB.go("lab");
  world.RB.render();
  await settle();
  assert.deepStrictEqual(rowNow(world.row), [218, 290, "cut-left cut-right"]);
});

test("a page left open after rbench ended asks less and less often, and is itself at the first answer", async () => {
  const world = await started("#/home");
  const {time, streams, RB} = world;
  const since = from => streams.slice(from).map(stream => stream.at);
  assert.deepStrictEqual(streams.map(stream => [stream.url, stream.closed]), [["/api/events", false]]);
  assert.deepStrictEqual([RB.live.connected, RB.reconnecting(), world.pill()], [true, false, "Ready"]);
  streams[0].send({seq: 7, type: "stage", data: {text: "a line"}});
  // While the connection is good the page asks for its state every 30 seconds, as ever.
  world.asked.length = 0;
  await time.tick(60000);
  assert.deepStrictEqual(world.asked, ["GET /api/state", "GET /api/state"]);

  // rbench ends: the stream breaks, and every request is refused from now on.
  world.up = false;
  world.asked.length = 0;
  const broke = time.now(), drawn = world.pillDrawn();
  streams[0].onerror();
  assert.strictEqual(streams[0].closed, true, "the page ends the stream itself: the browser's own asking is off");
  assert.strictEqual(RB.reconnecting(), true);
  // A short break heals within a second or two: the first try comes after one second, the second two later.
  await time.tick(999);
  assert.strictEqual(streams.length, 1, "nothing before a second is over");
  await time.tick(1);
  assert.deepStrictEqual(streams.map(stream => stream.url), ["/api/events", "/api/events?last=7"],
    "the stream is asked for again from the newest event the page has");
  assert.strictEqual(world.pill(), "Ready", "a break of under three seconds is not said");
  await time.tick(2000);
  assert.strictEqual(world.pill(), "Reconnecting");
  // Then less and less often, up to once in 30 seconds, and never more often again.
  await time.tick(180000 - 3000);
  assert.deepStrictEqual(since(1).map(at => at - broke),
    [1000, 3000, 7000, 15000, 31000, 61000, 91000, 121000, 151000]);
  // A whole day: one try every 30 seconds and nothing else. No state is asked, and the pill is drawn once (the
  // word "Reconnecting").
  await time.tick(24 * 3600 * 1000 - 180000);
  const tries = streams.length - 1;
  assert.ok(tries >= 2870 && tries <= 2890, `${tries} tries in a day (once in 30 seconds is 2,880)`);
  assert.deepStrictEqual(world.asked, [], "nothing but the event stream asks while the page reconnects");
  assert.deepStrictEqual([world.pill(), world.pillDrawn() - drawn], ["Reconnecting", 1]);
  assert.ok(streams.slice(0, -1).every(stream => stream.closed), "no stream of before is left open");

  // rbench is there again: the next try is answered, and everything is as before the break.
  world.up = true;
  world.heard.length = 0;
  await time.tick(streams[streams.length - 1].at + 30000 - time.now());
  assert.deepStrictEqual([RB.live.connected, RB.reconnecting(), world.pill()], [true, false, "Ready"]);
  await time.tick(100);
  assert.deepStrictEqual(world.heard, ["reconnected"], "every part that listens hears that rbench is back");
  assert.deepStrictEqual(world.asked, ["GET /api/state"], "the state is asked at once");
  await time.tick(60000);
  assert.strictEqual(world.asked.filter(name => name === "GET /api/state").length, 3, "and every 30 seconds again");
  const open = streams.length;
  await time.tick(600000);
  assert.strictEqual(streams.length, open, "an open stream is not asked for again");

  // The next break begins with the quick tries again.
  world.up = false;
  const again = time.now();
  streams[open - 1].onerror();
  await time.tick(7000);
  assert.deepStrictEqual(since(open).map(at => at - again), [1000, 3000, 7000]);
  // The first good answer of ANY request puts everything back: the user clicks something 20 seconds later, rbench
  // answers, and the stream is asked for at once, not at its next try 4 seconds on.
  await time.tick(20000);
  const before = streams.length;
  world.up = true;
  await RB.api.get("/api/runs");
  assert.deepStrictEqual([streams.length - before, streams[before].at - again], [1, 27000]);
  await time.tick(0);
  assert.deepStrictEqual([RB.live.connected, RB.reconnecting()], [true, false]);
  await time.tick(600000);
  assert.strictEqual(streams.length, before + 1, "the try that was waiting is not made as well");
});

test("a stream that opens and breaks at once, time after time, is asked for less and less often too", async () => {
  // An error in the stream itself, or a program that cuts long answers: rbench answers every request, and the
  // stream opens and breaks again after 20 ms, or after 200 ms, when the page has asked for the state by then.
  for (const holds of [20, 200]) {
    const world = await started("#/home");
    const {time, streams, RB} = world;
    await time.tick(60000);
    world.holds = holds;
    world.asked.length = 0;
    const broke = time.now();
    streams[0].onerror();
    await time.tick(600000);
    const at = streams.slice(1).map((stream, n) => stream.at - broke - n * holds);
    assert.deepStrictEqual(at.slice(0, 7), [1000, 3000, 7000, 15000, 31000, 61000, 91000], `open for ${holds} ms`);
    assert.strictEqual(at.length, 23, `${at.length} tries in ten minutes`);
    // Each time it opens the page asks for the state, once, and nothing more: its good answer brings no try forward.
    assert.deepStrictEqual(world.asked, at.map(() => "GET /api/state"));
    assert.deepStrictEqual([RB.reconnecting(), world.pill()], [true, "Reconnecting"]);
    // Nor does the answer to a click: what is missing is not rbench.
    await RB.api.get("/api/runs");
    assert.strictEqual(streams.length, 24);

    // A stream that holds puts everything back: after five seconds the next break begins with the quick tries.
    world.holds = null;
    await time.tick(30000);
    assert.deepStrictEqual([streams.length, RB.reconnecting(), world.pill()], [25, false, "Ready"]);
    await time.tick(5000);
    world.up = false;
    const again = time.now();
    streams[24].onerror();
    await time.tick(7000);
    assert.deepStrictEqual(streams.slice(25).map(stream => stream.at - again), [1000, 3000, 7000]);
    // This time rbench was missing, so its first good answer brings the next try forward.
    world.up = true;
    await RB.api.get("/api/runs");
    assert.deepStrictEqual([streams.length, streams[28].at - again], [29, 7000]);
  }
});

test("a refused stream: a good answer brings one try forward, a bad one none, and none beside a try under way",
  async () => {
    const world = await started("#/home");
    const {time, streams, RB} = world;
    world.refused = true;
    streams[0].onerror();
    await time.tick(31000);
    assert.strictEqual(streams.length, 6, "the tries of the first 31 seconds");
    // An answer that says no (another rbench is there now, and this page is not its own) is no good answer.
    world.status = 403;
    await assert.rejects(RB.api.get("/api/runs"));
    assert.strictEqual(streams.length, 6);
    world.status = 200;
    world.takes = 500;
    await RB.api.get("/api/runs");
    assert.strictEqual(streams.length, 7, "a good one brings the try forward");
    // While that try is under way more answers come: the page waits for it and does not begin another.
    await RB.api.get("/api/runs");
    await RB.api.get("/api/runs");
    assert.deepStrictEqual([streams.length, streams[6].closed], [7, false]);
    world.refused = false;
    await time.tick(500);
    assert.deepStrictEqual([streams.length, RB.reconnecting()], [7, false]);
  });

test("after a break the events come again, each once, from the newest that the page has", async () => {
  // A page that was loaded again during a job asks from that job's start on. It keeps that place over a break that
  // comes before its first event.
  const during = await started("#/home", made => {
    made.stored = {id: "J1", seq: 41};
    made.answers["/api/jobs/current"] = {job: "J1", status: "running"};
    return {};
  });
  during.streams[0].onerror();
  await during.time.tick(1000);
  assert.deepStrictEqual(during.streams.map(stream => stream.url), ["/api/events?last=40", "/api/events?last=40"]);

  const world = await started("#/home");
  const {time, streams, RB} = world;
  const stage = seq => ({seq, type: "stage", data: {text: "a line"}});
  streams[0].send(stage(1));
  streams[0].send(stage(2));
  await time.tick(100);
  world.heard.length = 0;
  streams[0].onerror();
  await time.tick(1000);
  assert.strictEqual(streams[1].url, "/api/events?last=2");
  // What was sent again and what is new: the page takes the new ones, and tells of each once.
  for (const seq of [2, 3, 3, 4]) streams[1].send(stage(seq));
  await time.tick(100);
  assert.deepStrictEqual(world.heard, ["reconnected", "stage", "stage"]);
  assert.strictEqual(RB.live.seq, 4);
});

test("a page that is left ends its stream, and asks for it again when the browser shows it again", async () => {
  // A browser may keep the page that was left as it stands ("back" shows it at once) and opens only six connections
  // to one server: six pages kept with their streams open, and the seventh got no answer.
  const world = await started("#/home", made => { made.takes = 10; });
  const {time, streams, RB} = world;
  const open = () => streams.filter(stream => !stream.closed).length;
  world.tell("pageshow");                               // the first show of every page: its stream is on its way
  assert.strictEqual(streams.length, 1);
  await time.tick(10);
  streams[0].send({seq: 7, type: "stage", data: {text: "a line"}});
  await time.tick(10000);
  world.tell("pagehide");
  assert.strictEqual(open(), 0, "nothing of a page that is left holds a connection");
  world.asked.length = world.heard.length = 0;
  await time.tick(600000);
  assert.deepStrictEqual([streams.length, open(), world.asked], [1, 0, []], "and nothing of it asks");

  // Shown again: the stream comes from the newest event the page has, and every part hears that it is back.
  world.tell("pageshow");
  assert.deepStrictEqual(streams.map(stream => stream.url), ["/api/events", "/api/events?last=7"]);
  await time.tick(100);
  assert.deepStrictEqual([open(), RB.live.connected, RB.reconnecting(), world.pill()], [1, true, false, "Ready"]);
  assert.deepStrictEqual(world.heard, ["reconnected"]);
  assert.deepStrictEqual(world.asked, ["GET /api/state"]);

  // Left while rbench is away and the page waits for its next try: that try is not made. Shown again it is made at
  // once, and then less and less often from where the page was.
  await time.tick(10000);
  world.up = false;
  streams[1].onerror();
  await time.tick(3500);                                // tries after 1 s and 2 s more, the next is 4 s on
  world.tell("pagehide");
  const before = streams.length;
  assert.strictEqual(open(), 0);
  await time.tick(600000);
  assert.strictEqual(streams.length, before);
  const shown = time.now();
  world.tell("pageshow");
  await time.tick(30000);
  assert.deepStrictEqual(streams.slice(before).map(stream => stream.at - shown), [0, 8010, 24020]);
  world.up = true;
  await time.tick(60000);
  assert.deepStrictEqual([open(), RB.reconnecting()], [1, false]);
});

test("a page that is left before its stream was asked for asks for it once, when it goes on", async () => {
  let answer = null;
  const world = await started("#/home", made => {
    made.stored = {id: "J1", seq: 41};
    made.answers["/api/jobs/current"] = new Promise(resolve => { answer = resolve; });
  });
  assert.strictEqual(world.streams.length, 0, "the page still waits for its first answers");
  world.tell("pagehide");
  world.tell("pageshow");
  answer({job: "J1", status: "running"});
  await settle();
  await world.time.tick(100);
  assert.deepStrictEqual(world.streams.map(stream => [stream.url, stream.closed]), [["/api/events?last=40", false]]);
});

const SILENT = /^rbench does not answer\. What you see here is from before\. If you closed rbench, open it again: /;
const STARTED_AGAIN = "rbench was started again. This page is from before that.";
const UNKNOWN = "rbench does not know this page any more. Most likely rbench was started again. Open rbench again: "
  + "choose \u201cOpen in browser again\u201d in its small window. Then close this page.";

test("after a minute without any answer the page says that rbench does not answer, and what to do", async () => {
  const world = await started("#/home");
  const {time, streams, RB} = world;
  await time.tick(100000);
  world.up = false;
  streams[0].onerror();
  await time.tick(60999);
  assert.deepStrictEqual([world.pill(), world.banner()], ["Reconnecting", null], "a short break is not said twice");
  await time.tick(1);
  assert.match(world.banner(), SILENT);
  assert.match(world.banner(), /If it is still open, this page goes on by itself\.$/);
  assert.strictEqual(world.pill(), "Reconnecting", "it goes on asking, and the pill says so");
  assert.strictEqual(world.document.getElementById("topBanner").kids[0].attrs.role, "alert", "read aloud at once");
  // Where the page was scrolled down the sentence is out of sight and the pill is not: pointed at, it says it.
  assert.match(world.document.getElementById("statusPill").title, SILENT);
  // Said once: what has the keys is not drawn anew, and a screen reader does not hear it every 30 seconds.
  const place = world.document.getElementById("topBanner"), drawn = place.drawn;
  await time.tick(600000);
  RB.updateChrome();
  assert.strictEqual(place.drawn, drawn);
  // It was only away (the same start): the first good answer takes the sentence away.
  world.up = true;
  await time.tick(30000);
  assert.deepStrictEqual([world.banner(), world.pill(), RB.reconnecting(), world.loads], [null, "Ready", false, 0]);
  assert.strictEqual(world.document.getElementById("statusPill").title, "");

  // A PC that slept in a short break: the first try after it is answered, and nothing is said of the hours.
  world.up = false;
  streams[streams.length - 1].onerror();
  await time.tick(5000);
  world.up = true;
  time.sleep(8 * 3600 * 1000);
  const before = place.drawn;
  await time.tick(1000);
  assert.deepStrictEqual([world.banner(), world.pill(), place.drawn], [null, "Ready", before]);
});

test("the notice of a new version makes room for what is wrong, and is drawn once while it stands", async () => {
  const world = await started("#/home", made => {
    made.answers["/api/state"] = {setup_done: true, fake: false,
                                  update: {available: true, version: "9.9.9", in_app: true}};
  });
  const place = world.document.getElementById("topBanner"), drawn = place.drawn;
  const NOTICE = "rbench 9.9.9 is available. It can be installed from Settings. Show";
  await world.time.tick(120000);                        // the state is asked every 30 seconds
  assert.deepStrictEqual([world.banner(), place.drawn], [NOTICE, drawn], "its button keeps the keys");
  world.up = false;
  world.streams[0].onerror();
  await world.time.tick(61000);
  assert.match(world.banner(), SILENT);
  world.up = true;
  await world.time.tick(30000);
  assert.strictEqual(world.banner(), NOTICE);
  world.answers["/api/state"].update = null;
  await world.RB.refreshState();
  assert.strictEqual(world.banner(), null);
});

test("rbench is there and only its stream is not: the page does not say that rbench does not answer", async () => {
  const world = await started("#/home");
  await world.time.tick(10000);
  world.refused = true;
  world.asked.length = 0;
  world.streams[0].onerror();
  await world.time.tick(600000);
  assert.deepStrictEqual([world.banner(), world.pill()], [null, "Reconnecting"]);
  assert.deepStrictEqual(world.asked, ["GET /api/state"], "why it was refused is asked once in a break");
  // Another program answers there, with an error: rbench does not.
  world.refused = false;
  await world.time.tick(30000);
  world.refused = true;
  world.status = 404;
  world.asked.length = 0;
  world.streams[world.streams.length - 1].onerror();
  await world.time.tick(120000);
  assert.match(world.banner(), SILENT);
  assert.deepStrictEqual(world.asked, ["GET /api/state"]);
});

test("rbench does not know the page any more: it says so and stops asking", async () => {
  const world = await started("#/home");
  const {time, streams, RB} = world;
  await time.tick(100000);
  world.up = false;
  streams[0].onerror();
  await time.tick(5000);
  world.up = true;                                      // the same port, another start: this page's cookie is refused
  world.status = 403;
  world.start = "two";
  world.asked.length = 0;
  await time.tick(2000);
  assert.strictEqual(world.banner(), UNKNOWN);
  assert.deepStrictEqual([world.pill(), RB.reconnecting()], ["Out of date", true]);
  const tries = streams.length;
  await time.tick(24 * 3600 * 1000);
  assert.deepStrictEqual([streams.length, streams.filter(stream => !stream.closed).length], [tries, 0]);
  assert.deepStrictEqual(world.asked, ["GET /api/state"], "one question told it; a day later there is no other");

  // The browser kept the page and shows it again: it looks once, and says the same.
  world.tell("pagehide");
  world.tell("pageshow");
  await time.tick(600000);
  assert.deepStrictEqual([streams.length, world.asked.length, world.pill()], [tries + 1, 2, "Out of date"]);
  assert.strictEqual(world.banner(), UNKNOWN);

  // rbench was opened anew in this browser, so the page's cookie is good again. The page does not ask by itself;
  // the first answer to a click tells that it is another start: the page loads itself anew, once.
  world.status = 200;
  await Promise.all([RB.api.get("/api/runs"), RB.api.get("/api/runners")]);
  await time.tick(100);
  assert.deepStrictEqual([world.loads, world.streams.length], [1, tries + 1]);
});

test("a page that rbench did not know goes on when its cookie is good again and rbench is the same", async () => {
  const world = await started("#/home");
  const {time, streams, RB} = world;
  await time.tick(10000);
  // A second rbench was opened in this browser and its cookie took the place of the page's: the first never ended.
  world.status = 403;
  streams[0].onerror();
  await time.tick(5000);
  assert.strictEqual(world.banner(), UNKNOWN);
  world.status = 200;
  const tries = streams.length;
  await RB.api.get("/api/runs");
  await time.tick(10000);
  assert.deepStrictEqual([world.banner(), world.pill(), streams.length - tries, world.loads], [null, "Ready", 1, 0]);
});

test("a page that the browser kept asks anew why its stream is refused", async () => {
  const world = await started("#/home");
  await world.time.tick(10000);
  world.refused = true;
  world.streams[0].onerror();
  await world.time.tick(60000);
  assert.deepStrictEqual([world.banner(), world.pill()], [null, "Reconnecting"], "rbench is there");
  world.tell("pagehide");
  world.status = 403;                                   // while the page was not shown rbench was started again
  world.tell("pageshow");
  await world.time.tick(1000);
  assert.deepStrictEqual([world.banner(), world.pill()], [UNKNOWN, "Out of date"]);
});

test("the Advanced tab says that a run is flying only while the page and rbench are in touch", async () => {
  const world = await started("#/advanced", made => {
    Object.assign(made.answers, {"/api/advanced/page": {settings: {}}, "/api/advanced/table": {total: 1, data: []}});
    made.RB.adv.panes.live = {title: "Live", mount() {}};
  }, ["app.js", "charts.js", "advcore.js", "advdata.js", "views/advanced.js"]);
  world.streams[0].send({seq: 1, type: "job_started", job: "J1", t: 1, data: {runs: []}});
  await world.time.tick(1000);
  const words = el => (el.kids || []).map(kid => (typeof kid.text === "string" ? kid.text : words(kid))).join("");
  const all = el => el.children.flatMap(kid => [kid].concat(all(kid)));
  const live = () => words(all(world.main()).find(el => el.tag === "button" && words(el).includes("Live"))).trim();
  assert.strictEqual(live(), "Live: a run is flying");
  world.up = false;
  world.streams[0].onerror();
  await world.time.tick(50000);
  assert.strictEqual(live(), "Live: a run is flying", "a short break is no news");
  await world.time.tick(20000);
  assert.deepStrictEqual([live(), world.heard.filter(type => type === "trouble").length], ["Live", 1]);
  world.up = true;
  await world.time.tick(35000);
  assert.strictEqual(live(), "Live: a run is flying");
});

/** A page whose rbench has ended and is there again as another start; the browser holds the new start's cookie. */
async function startedAgain(before) {
  const world = await started("#/home");
  await world.time.tick(100000);
  world.streams[0].send({seq: 70, type: "stage", data: {text: "a line"}});
  world.up = false;
  world.streams[0].onerror();
  await world.time.tick(4000);
  if (before) before(world);
  Object.assign(world, {up: true, start: "two"});
  await world.time.tick(5000);
  return world;
}

test("another start of rbench answers an old page: the page loads itself anew, once", async () => {
  const world = await startedAgain();
  assert.strictEqual(world.loads, 1);
  await world.RB.refreshState();
  await world.time.tick(1000);
  assert.strictEqual(world.loads, 1, "whatever answers come until the page is gone");
  // Whatever comes, a page does not load itself twice within a minute: then it says it.
  const again = await startedAgain(made => { made.kept["rb.anew"] = String(made.time.now()); });
  assert.deepStrictEqual([again.loads, again.pill()], [0, "Out of date"]);
  assert.strictEqual(again.banner(), STARTED_AGAIN + " Load it again to see what is there now. Load this page again");
  // A browser that keeps nothing for the page: nothing would stop a second time, so there is no first one.
  const bare = await startedAgain(made => {
    made.window.sessionStorage.setItem = () => { throw new Error("not allowed"); };
  });
  assert.deepStrictEqual([bare.loads, bare.pill()], [0, "Out of date"]);
});

test("an old page under the user's hands does not load itself: it says that rbench was started again", async () => {
  /** The browser tells the page of a key or a click; the element stands inside whatever `inside` names. */
  const tell = (world, type, inside) => {
    const target = {closest: name => (name.startsWith("#main ") && name.includes(inside) ? target : null),
                    getAttribute: () => null};
    for (const fn of world.document.heard[type]) fn({type, target});
  };
  const hands = {
    // The Run tab lost a label without a word: the field was left, or another tab opened, before rbench came back.
    "a text typed, its field left": world => tell(world, "input", "input"),
    "a chip pressed": world => tell(world, "click", "[aria-pressed]"),
    "a button of a field": world => tell(world, "click", ".field"),
    "a switch turned with the keys": world => tell(world, "keydown", ".switch"),
    "an open dialog": world => { world.RB.modal(world.RB.h("p", null, "a question")); },
    "a field that has the keys": world => { world.document.activeElement = {matches: all => all.includes("input")}; }};
  for (const [name, put] of Object.entries(hands)) {
    const world = await startedAgain(put);
    assert.deepStrictEqual([world.loads, world.pill()], [0, "Out of date"], name);
    assert.ok(world.banner().startsWith(STARTED_AGAIN), name);
    // It stays with the user, also when the dialog is closed or the field is left: the button loads the page.
    world.RB.closeModal();
    world.document.activeElement = null;
    await world.time.tick(120000);
    assert.deepStrictEqual([world.loads, world.pill()], [0, "Out of date"], name);
    const place = world.document.getElementById("topBanner"), drawn = place.drawn;
    // A short break of the stream: the sentence stands as it is, and is not read aloud again.
    world.streams[world.streams.length - 1].onerror();
    await world.time.tick(20000);
    assert.deepStrictEqual([world.RB.reconnecting(), place.drawn, world.pill()], [false, drawn, "Out of date"], name);
    const find = el => (el.kids || []).map(kid => (kid.tag === "button" ? kid : find(kid))).find(Boolean);
    find(place).heard.click[0]();
    assert.strictEqual(world.loads, 1, name);
  }
});

test("the Run tab with a job that is being stopped asks nothing and draws no icon while rbench is away", async () => {
  const world = await started("#/home", null, ["app.js", "views/run.js"]);
  const {time, streams, RB} = world;
  await time.tick(1000);
  const event = (seq, type, data, run) => streams[streams.length - 1].send({seq, type, job: "J1", run, t: seq, data});
  event(1, "job_started", {runs: [{runner: "alder", index: 1, repeat: 1}]});
  event(2, "run_created", {index: 1, of: 1, runner: "alder", build: "a", preset: "a", zones: [1]}, "R1");
  event(3, "stop_requested", {force: false}, "R1");
  await time.tick(100);
  RB.go("run");
  RB.render();
  await settle();
  const find = (el, words) => (el.kids || []).map(kid => (kid.text === words ? el : find(kid, words))).find(Boolean);
  const force = () => find(world.main(), "Force stop").getAttribute("aria-disabled");
  const now = async ms => { world.asked.length = 0; world.icons = 0; await time.tick(ms); };
  await now(10000);
  assert.deepStrictEqual(world.asked, ["GET /api/jobs/current", "GET /api/jobs/current"], "every 5 seconds");
  assert.ok(world.icons > 0, "the stop is counted: the run's steps are drawn each second");
  assert.strictEqual(force(), "true", "Force stop is for a minute after Stop at the earliest");
  // rbench ends before the job's end has reached the page, and the page is left open. The seconds since the stop go
  // on being counted: "Force stop" can be used after a minute.
  world.up = false;
  streams[0].onerror();
  // "Reconnecting" and, after a minute, the sentence at the top and the word in place of "Running": a sign each.
  const says = words => !!find(world.main(), words);
  assert.deepStrictEqual([says("Running"), says("Was running")], [true, false]);
  await now(65000);
  assert.deepStrictEqual([world.asked, world.icons], [[], 3]);
  assert.deepStrictEqual([says("Running"), says("Was running")], [false, true]);
  await now(600000);
  assert.deepStrictEqual([world.asked, world.icons, force()], [[], 0, null]);
  // It is there again: the step list is drawn, and the job is asked for as before.
  world.up = true;
  await time.tick(30000);
  await now(5000);
  assert.deepStrictEqual([world.asked, world.icons > 0], [["GET /api/jobs/current"], true]);
  assert.deepStrictEqual([says("Running"), says("Was running")], [true, false]);
});

test("the Lab testing card looks for the game every 4 seconds, and not while rbench is away", async () => {
  const world = await started("#/lab", made => {
    made.answers["/api/timed"] = {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60},
                                  countdown: {default: 10}};
    return {lab: async ctx => { ctx.set(made.RB.timedCard(ctx, {lab: "alder"})); }};
  }, ["app.js", "views/run.js"]);
  const {time, streams} = world;
  const asked = async ms => { world.asked.length = 0; await time.tick(ms); return world.asked.slice(); };
  assert.deepStrictEqual(await asked(8000), ["GET /api/timed", "GET /api/timed"]);
  world.up = false;
  streams[0].onerror();
  assert.deepStrictEqual(await asked(600000), []);
  world.up = true;
  await time.tick(30000);
  assert.ok((await asked(8000)).includes("GET /api/timed"), "rbench is there again: the card looks again");
});

/** Every word that an element of the page shows, in order. */
const wordsOf = el => (typeof el === "string" ? [el] : el.textContent !== undefined ? [el.textContent]
  : el.text !== undefined ? [el.text] : el.kids.flatMap(wordsOf)).filter(Boolean);
/** What the open screen shows, as lines: one an element or a text. */
const shows = world => wordsOf(world.main());
/** The lines that hold a word, in order. */
const linesWith = (world, ...some) => shows(world).filter(line => some.some(word => line.includes(word)));
/** ... the same with a sentence as one line that has a time in it. */
const sentencesWith = (world, ...some) => {
  const read = el => !el.kids || !el.kids.some(kid => kid.tag === "time") ? (el.kids || []).flatMap(read)
    : [wordsOf(el).join("")];
  return read(world.main()).filter(line => some.some(word => line.includes(word)));
};

test("the log of the Run tab: rbench's own lines say their counts, the runner's stay as they were written",
  async () => {
    const world = await started("#/home", null, ["app.js", "views/run.js"]);
    await world.time.tick(1000);
    const event = (seq, type, data) => world.streams[0].send({seq, type, job: "J1", run: "R1", t: seq, data});
    event(1, "job_started", {runs: [{runner: "alder", index: 1}]});
    event(2, "run_created", {index: 1, of: 1, runner: "alder", build: "a", preset: "a", zones: [1]});
    event(3, "stage", {text: "waiting for the game: 30 s since the start, 4 accept(s) sent; 1 pipeline(s) being made"});
    event(4, "stage", {text: "runner: 9 thing(s) read"});                   // told once more as the runner's own line
    event(5, "runner_log", {text: "9 thing(s) read", level: "info", line: "9 thing(s) read"});
    event(6, "error", {code: "hook_timeout", message: "1 start(s) failed; its log: ready: 0 plugin(s)"});
    event(7, "stage", {text: "preflight [note] shvi.host: copy of 2026-12-01 10:20 UTC"});
    event(8, "runner_log", {text: "built 2026-12-01 10:20 UTC", level: "info", line: "built 2026-12-01 10:20 UTC"});
    await world.time.tick(100);
    world.RB.go("run");
    world.RB.render();
    await settle();
    assert.deepStrictEqual(linesWith(world, "accept", "thing", "plugin"), [
      "waiting for the game: 30 s since the start, 4 accepts sent; 1 pipeline being made", "9 thing(s) read",
      "error hook_timeout: 1 start failed; its log: ready: 0 plugin(s)",
      "1 start failed; its log: ready: 0 plugin(s)"]);
    // A time in a line of rbench's own is the PC's; the runner's line can be looked for in its log.
    assert.deepStrictEqual(sentencesWith(world, "copy of").map(line => line.replace(/^ *[\d.]+/, "")),
      ["preflight [note] shvi.host: copy of 2026-12-01 11:20"]);
    assert.deepStrictEqual(linesWith(world, " UTC"), ["built 2026-12-01 10:20 UTC"]);
  });

test("a task's box: rbench's own lines say their counts, those of a build's tools stay as they are", async () => {
  const world = await started("#/home");
  await world.time.tick(1000);
  const event = (seq, type, data) => world.streams[0].send({seq, type, t: seq, data});
  const box = (task, kind) => {
    event(world.RB.live.seq + 1, "task_started", {task, kind});
    event(world.RB.live.seq + 1, "task_progress", {task, line: "2 file(s) read"});
    event(world.RB.live.seq + 1, "task_finished", {task, status: "failed", message: "1 file(s) missing"});
    return wordsOf(world.RB.taskPanel({on() {}}, task)).filter(line => line.includes("file"));
  };
  assert.deepStrictEqual(box("T1", "timed"), ["2 files read", "1 file missing"]);
  assert.deepStrictEqual(box("T2", "build"), ["2 file(s) read", "1 file missing"]);
});

test("the Run tab after Stop says how many runs were skipped, without \"(s)\"", async () => {
  for (const [skipped, warnings, wanted] of [
    [1, 1, ["Job finished: 1 of 2 runs complete", "1 run skipped", "39 passed, 1 warning, 0 failed"]],
    [2, 2, ["Job finished: 1 of 3 runs complete", "2 runs skipped", "39 passed, 2 warnings, 0 failed"]],
    [0, 0, ["Job finished: 1 of 1 run complete", "39 passed, 0 warnings, 0 failed"]]]) {
    const world = await started("#/home", null, ["app.js", "views/run.js"]);
    await world.time.tick(1000);
    const event = (seq, type, data, run) => world.streams[0].send({seq, type, job: "J1", run, t: seq, data});
    event(1, "job_started", {runs: Array.from({length: 1 + skipped}, (_none, n) => ({runner: "alder", index: n + 1}))});
    event(2, "run_created", {index: 1, of: 1 + skipped, runner: "alder", build: "a", preset: "a", zones: [1]}, "R1");
    if (skipped) event(3, "stop_requested", {force: false}, "R1");
    event(4, "run_finished", {status: "complete", counts: {pass: 39, warn: warnings, fail: 0}}, "R1");
    event(5, "job_finished", {status: skipped ? "stopped" : "complete", skipped});
    await world.time.tick(100);
    world.RB.go("run");
    world.RB.render();
    await settle();
    assert.deepStrictEqual(linesWith(world, "complete", "skipped", "passed").filter(line => /\d/.test(line)), wanted);
  }
});

const PLACE = "C:\\rbench-data", COPYING = "Copying your data to another folder";
const MOVED = "C:\\rbench-data holds what was in the old folder D:\\data\\play now.";
/** The setup at step 1 with a data folder that breaks the path rules, or as `found` says; world.sent: what it asked;
    world.inSight: what it brought into sight. before(world): what else is there when the page is loaded. */
async function firstStep(found, before) {
  const folders = ["runs", "library", "snapshots", "play"].map(folder => ({folder, words: folder + " folder",
    path: "D:\\data\\Ann Lee\\rbench\\" + folder, problems: ["a long rule about ANSI"], access: []}));
  const checked = {ok: false, breaks_rule: true, folders, proposal: PLACE, source: "chosen",
                   problem: "The runners need a folder without spaces, and D:\\data\\Ann Lee\\rbench has a space in it"};
  const under = el => (el.kids || []).flatMap(kid => [kid].concat(under(kid)));
  const world = await started("#/setup/welcome", w => {
    const page = w.window.document, create = page.createElement;
    page.createElement = tag => {
      const el = create(tag);
      return Object.assign(el, {contains: other => under(el).includes(other),
        focus() { page.activeElement = el; }, scrollIntoView() { w.inSight.push(el); }});
    };
    Object.assign(w, {sent: [], inSight: [], found: Object.assign(checked, found), made: {chosen: PLACE, task: "T1"}});
    w.answers["/api/setup"] = {steps: [{id: "welcome", title: "Welcome", state: "todo", required: true},
                                       {id: "game", title: "Game file", state: "todo", required: true}]};
    w.answers["/api/setup/welcome"] = body => {
      w.sent.push(body);
      return body.action === "choose_data_dir" ? w.made : w.found;
    };
    if (before) before(w);
  }, scripts());
  world.buttons = words => under(world.main()).filter(el => el.tag === "button"
    && wordsOf(el).join(" ").includes(words));
  const settled = async () => { for (let turn = 0; turn < 5; turn += 1) await settle(); };
  world.press = async words => {
    for (const fn of world.buttons(words)[0].heard.click) fn({target: null});
    await settled();
  };
  /** Next or Back, and the step it goes to. The browser draws it when the address changes. */
  world.go = async (words, step) => {
    await world.press(words);
    world.RB.render();
    await settled();
    assert.strictEqual(linesWith(world, `Step ${step} of 2`).length, 1);
  };
  /** From now on the folder can be used, and step 1 is done. */
  world.good = () => {
    world.found = Object.assign({}, world.found, {ok: true, breaks_rule: false, folders: []});
    const [first, ...rest] = world.answers["/api/setup"].steps;
    world.answers["/api/setup"] = {steps: [Object.assign({}, first, {state: "done"}), ...rest]};
  };
  world.event = (type, data) => world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data});
  /** The task T1 ends so: its record, and the two events of it. */
  world.ends = async (status, message, chosen, kind = "move") => {
    world.answers["/api/tasks"] = [{id: "T1", kind, status, message, result: chosen ? {chosen, message} : null}];
    world.event("task_started", {task: "T1", kind});
    world.event("task_finished", {task: "T1", status, message});
    await world.time.tick(1000);
  };
  await world.time.tick(100);
  return world;
}

test("step 1 of the setup: a folder that works is one press away, and its copy is shown to its end", async () => {
  const world = await firstStep();
  assert.deepStrictEqual(linesWith(world, "Ann Lee", "ANSI"), ["The runners need a folder without spaces, and "
    + "D:\\data\\Ann Lee\\rbench has a space in it. Press \"Use C:\\rbench-data\": rbench then keeps there what cannot stay "
    + "where it is now, and takes along what you have already."]);
  assert.match(linesWith(world, "only when you ask").join(), /from GitHub or from a site you search or whose address/);
  await world.press("Use " + PLACE);
  assert.deepStrictEqual(plain(world.sent[world.sent.length - 1]), {action: "choose_data_dir", path: PLACE});
  assert.strictEqual(linesWith(world, COPYING).length, 1);
  assert.deepStrictEqual(linesWith(world, "cannot be used", "Press \"Use"), [], "it was pressed: nothing more is asked");
  assert.strictEqual(world.buttons("another folder").length, 0);
  world.good();
  world.inSight = [];
  await world.ends("ok", MOVED, PLACE);
  assert.strictEqual(linesWith(world, "The data folder can be used").length, 1, "the folder is looked at again");
  assert.strictEqual(world.buttons("Use " + PLACE).length, 0);
  assert.strictEqual(linesWith(world, MOVED).length, 1, "where the data is now, and that the old folder is there");
});

test("step 1 of the setup: after a choice the page stays where it is, with the folder's line in sight", async () => {
  for (const copies of [true, false]) {
    const world = await firstStep();
    const drawn = world.main().drawn, tick = () => linesWith(world, "to do").length;
    assert.strictEqual(tick(), 2);
    if (!copies) {
      world.good();
      world.made = Object.assign({chosen: PLACE}, world.found);
    }
    await world.press("Use " + PLACE);
    if (copies) {
      world.good();
      await world.ends("ok", MOVED, PLACE);
    }
    assert.strictEqual(world.main().drawn, drawn, "the step is not drawn anew from its top");
    assert.strictEqual(tick(), 1, "the list has its tick");
    const line = world.inSight[world.inSight.length - 1];
    assert.ok(wordsOf(line).includes("The data folder can be used"));
    assert.strictEqual(world.document.activeElement, line, "the button is gone: the keys go to the line");
  }
  // Somebody who has gone on to another button while the data is copied stays there.
  const world = await firstStep();
  await world.press("Use " + PLACE);
  world.buttons("Next")[0].focus();
  world.good();
  await world.ends("ok", MOVED, PLACE);
  assert.strictEqual(world.document.activeElement, world.buttons("Next")[0]);
});

test("step 1 of the setup: only the newest copy is shown, and Settings' Move under a title that is true", async () => {
  const world = await firstStep();
  await world.press("Use " + PLACE);
  await world.ends("failed", "there is not enough space on the disk", null);
  await world.go("Next", 2);
  assert.strictEqual(linesWith(world, COPYING + ": failed", "not enough space").length, 2);
  // It is done once more, by Settings > Move, which has nothing more to say.
  world.event("task_started", {task: "T2", kind: "move"});
  world.RB.render();
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, COPYING, "not enough space"), [COPYING + ": running"]);
  world.event("task_finished", {task: "T2", status: "ok", message: null});
  await world.time.tick(100);
  await world.go("Back", 1);
  assert.deepStrictEqual(linesWith(world, COPYING, "not enough space"), []);
});

test("the setup of a page that is loaded again shows the copy as the page before it did", async () => {
  const task = {id: "T1", kind: "move", status: "failed", message: "there is not enough space on the disk",
                finished_utc: "1970-01-01T00:00:01.000Z", result: null};
  const failed = await firstStep(null, w => { w.answers["/api/tasks"] = [task]; });
  assert.strictEqual(linesWith(failed, "not enough space").length, 1);
  // It still runs: the box, and no button beside it, however late the engine names its tasks.
  const runs = Object.assign({}, task, {status: "running", message: null, finished_utc: null});
  const running = await firstStep(null, w => {
    w.answers["/api/tasks"] = new Promise(done => { w.time.setTimeout(() => done([runs]), 50); });
  });
  assert.strictEqual(linesWith(running, COPYING + ": running").length, 1);
  assert.strictEqual(running.buttons("Use " + PLACE).length, 0);
});

test("the setup: a copy that ends while another step is open is seen in the list and in \"Done\"", async () => {
  for (const [id, title] of [["game", "Game file"], ["done", "Done"]]) {
    const world = await firstStep(null, w => {
      w.answers["/api/setup"].steps[1] = {id, title, state: "todo", required: id !== "done"};
      w.answers["/api/settings"] = {};
    });
    await world.press("Use " + PLACE);
    world.event("task_started", {task: "T1", kind: "move"});
    await world.go("Next", 2);
    const before = [linesWith(world, "Welcome").length, linesWith(world, "to do").length];
    const drawn = world.main().drawn;
    world.good();
    await world.ends("ok", MOVED, PLACE);
    assert.strictEqual(linesWith(world, MOVED).length, 1);
    assert.strictEqual(linesWith(world, "to do").length, before[1] - 1, id);
    // "Done" names what is missing: it is drawn again. What is typed into another step stays.
    assert.strictEqual(before[0], id === "done" ? 2 : 1);
    assert.strictEqual(linesWith(world, "Welcome").length, 1);
    assert.strictEqual(world.main().drawn > drawn, id === "done");
  }
});

test("Settings opened while the data is copied shows the new folders at the end, and is then left alone", async () => {
  const world = await firstStep(null, w => { w.answers["/api/settings"] = {}; });
  for (const path of ["capture", "hook", "vise", "runtimes"]) world.answers["/api/" + path] = {};
  await world.press("Use " + PLACE);
  world.event("task_started", {task: "T1", kind: "move"});
  world.RB.go("settings");
  world.RB.render();
  await world.time.tick(500);
  assert.ok(linesWith(world, "Ann Lee").length > 0);
  world.found = Object.assign({}, world.found, {ok: true, breaks_rule: false, folders: []});
  await world.ends("ok", MOVED, PLACE);
  await world.time.tick(1000);
  assert.deepStrictEqual(linesWith(world, "Ann Lee"), []);
  const drawn = world.main().drawn;
  await world.time.tick(5000);
  assert.strictEqual(world.main().drawn, drawn);
});

test("step 6 of the setup: why \"Play once\" did not start stays on show", async () => {
  for (const [status, stays] of [["failed", 1], ["ok", 0]]) {
    const world = await firstStep(null, w => {
      w.window.location.hash = "#/setup/profile";
      w.answers["/api/setup"] = {steps: [{id: "profile", title: "Title profile", state: "todo", required: true}]};
      w.answers["/api/setup/profile"] = body => (body.action === "play" ? {task: "T1"}
        : {containers: [], runners: [{id: "alder", display_name: "Alder", builds: ["b"]}]});
    });
    await world.press("Play once");
    await world.ends(status, "Step 1 of the setup offers a folder that works", null, "play");
    await world.time.tick(5000);
    assert.strictEqual(linesWith(world, "offers a folder that works").length, stays, status);
  }
});

test("step 5 of the setup: it does not promise that every release can be checked", async () => {
  const world = await firstStep(null, w => {
    w.window.location.hash = "#/setup/runner";
    w.answers["/api/setup"] = {steps: [{id: "runner", title: "First runner", state: "todo", required: true}]};
    w.answers["/api/setup/runner"] = {runners: []};
  });
  assert.deepStrictEqual(linesWith(world, "newest release").map(line => line.split("rbench ").pop()),
    ["downloads the newest release and checks it as far as it can."]);
});

test("step 6 of the setup: the box a runner may open at its first start, and when a profile was saved", async () => {
  const world = await firstStep(null, w => {
    w.window.location.hash = "#/setup/profile";
    w.answers["/api/setup"] = {steps: [{id: "profile", title: "Title profile", state: "todo", required: true}]};
    w.answers["/api/setup/profile"] = {active: {version: "v1", utc: "2026-12-01T10:00:00Z"}, active_problems: [],
      containers: [{path: "x", utc: "2026-12-02T11:00:00Z"}], runners: []};
  });
  assert.strictEqual(linesWith(world, "open a box of their own at their first start").length, 1);
  assert.match(linesWith(world, "answer it there").join(), /"Apply NVIDIA profile".*run that command yourself/);
  assert.deepStrictEqual(sentencesWith(world, "saved 2026"),
    ["version v1, saved 2026-12-01 11:00", "saved 2026-12-02 12:00"]);
});

test("step 7 of the setup: the ready-made save is called so, and the slots say when they were saved", async () => {
  const world = await firstStep(null, w => {
    w.window.location.hash = "#/setup/save";
    w.answers["/api/setup"] = {steps: [{id: "save", title: "Benchmark save", state: "done", required: true}]};
    w.answers["/api/setup/save"] = {active: {title: "Open World", kind: "bundled"}, active_problems: [], runners: [],
      ready_made: {}, slots: [{container: "one", title: "Slot", utc: "2026-12-01T10:00:00Z", folder: "x"}]};
  });
  assert.deepStrictEqual(linesWith(world, "Open World"), ["Open World, ready-made"]);
  assert.deepStrictEqual(linesWith(world, "Saved", "2026"), ["Saved", "2026-12-01 11:00"]);
});

test("step 7 of the setup: a slot of rbench's own runners is picked before the newest of another launcher", async () => {
  const slot = (title, source, more) => Object.assign({container: title, title, source, folder: "x",
                                                       utc: "2026-12-01T10:00:00Z"}, more);
  const picked = async (slots, looking) => {
    const world = await pressing("setup/save", {"/api/setup": {steps: [{id: "save", title: "Benchmark save"}]},
      "/api/setup/save": {active: null, runners: [], ready_made: {}, slots, looking}});
    assert.strictEqual(linesWith(world, "still looking for saves").length, looking ? 1 : 0);
    return world.under(world.document.getElementById("main")).filter(el => el.tag === "input" && el.checked)
      .map(el => el.attrs["aria-label"]);
  };
  const [launcher, stick] = [slot("launcher", "found"), slot("stick", "chosen")];
  assert.deepStrictEqual(await picked([launcher, stick, slot("bad", "play", {warning: "new"}), slot("mine", "play")]),
    ["mine"]);
  assert.deepStrictEqual(await picked([slot("auto", "found", {autosave: true}), launcher, stick], true), ["launcher"]);
});

test("step 3 of the setup: the table says what the log says while the download runs, and why it failed", async () => {
  const items = done => Object.fromEntries(["one", "two"].map((name, at) =>
    [name, {label: `Runtime ${name}`, needed: true, installed: at < done, verified: at < done}]));
  const world = await pressing("setup/runtimes", {"/api/setup": {steps: [{id: "runtimes", title: "Runtimes"}]},
    "/api/setup/runtimes": body => (body.action === "download" ? {task: "T1"} : {gpu: {}, items: items(0)})});
  const say = (type, data) => world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data});
  const states = () => linesWith(world, "not downloaded", "verified", "still to download")
    .filter(line => !/^one: /.test(line));
  assert.deepStrictEqual(states(), ["2 of 2 still to download", "not downloaded", "not downloaded"]);
  world.RB.confirm = async () => true;
  await world.press("Download");
  say("task_started", {task: "T1", kind: "runtimes"});
  world.answers["/api/setup/runtimes"] = {gpu: {}, items: items(1)};
  say("task_progress", {task: "T1", line: "one: Runtime one: installed and verified"});
  await world.time.tick(100);
  assert.strictEqual(linesWith(world, "Runtime download: running").length, 1);
  assert.deepStrictEqual(states(), ["1 of 2 still to download", "verified", "not downloaded"]);
  world.answers["/api/tasks"] = [{id: "T1", kind: "runtimes", status: "failed", message: "no connection"}];
  say("task_finished", {task: "T1", status: "failed", message: "no connection"});
  await world.time.tick(1000);
  assert.deepStrictEqual(linesWith(world, "Runtime download", "no connection"),
    ["Runtime download: failed", "no connection"], "also after the page was drawn again");
  // A second try takes the place of the first.
  world.answers["/api/setup/runtimes"] = body => (body.action === "download" ? {task: "T2"}
    : {gpu: {}, items: items(1)});
  await world.press("Download");
  say("task_started", {task: "T2", kind: "runtimes"});
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Runtime download", "no connection"), ["Runtime download: running"]);
  // The page is opened again, and Download pressed once more: the box of the one that runs already stays.
  world.answers["/api/setup/runtimes"] = body => (body.action === "download" ? {task: "T3"}
    : {gpu: {}, items: items(1)});
  world.RB.render();
  await world.time.tick(100);
  for (let turn = 0; turn < 5; turn += 1) await settle();
  await world.press("Download");
  say("task_started", {task: "T3", kind: "runtimes"});
  await world.time.tick(100);
  assert.strictEqual(linesWith(world, "Runtime download: running").length, 2);
});

test("step 8 of the setup: a check that does not count says the way on, and what a first flight takes", async () => {
  const run = {id: "20261201T100000Z-alder-a", runner: "alder", status: "complete"};
  for (const [verdict, state, more] of [["valid", "done", ""], ["valid_with_warnings", "done", ""],
    ["invalid", "optional", ". It does not count: open the run to see why, then run the check again."],
    ["not_checked", "optional", ". It does not count: open the run to see why, then run the check again."]]) {
    const world = await firstStep(null, w => {
      w.window.location.hash = "#/setup/flight_check";
      w.answers["/api/setup"] = {steps: [{id: "flight_check", title: "Flight check", state, skip: true}]};
      w.answers["/api/setup/flight_check"] = {state, runs: [Object.assign({verdict}, run)]};
      w.answers["/api/setup/runner"] = {runners: [{id: "alder", display_name: "alder", builds: ["b"]}]};
    });
    assert.deepStrictEqual(sentencesWith(world, "2026-12-01"), ["2026-12-01 11:00, alder" + more], verdict);
    assert.strictEqual(linesWith(world, "The first flight of a new runner can take 20 minutes or more").length, 1);
  }
});

test("step 8 of the setup: a flight check that was left, or a page loaded again, is followed to its end", async () => {
  // "preparing": for example while the administrator prompt of the capture waits for an answer.
  for (const [reloaded, status] of [[false, "running"], [true, "running"], [false, "preparing"], [true, "prepared"]]) {
    let ended = false;
    const run = {id: "20261201T100000Z-alder-a", runner: "alder", job: "J1"};
    const world = await firstStep(null, w => {
      w.window.location.hash = "#/setup/flight_check";
      const step = {id: "flight_check", title: "Flight check", state: "optional", skip: true};
      Object.defineProperty(w.answers, "/api/setup", {get: () => (
        {steps: [Object.assign({}, step, {state: ended ? "done" : "optional"})]})});
      w.answers["/api/setup/flight_check"] = () => (ended
        ? {state: "done", runs: [Object.assign({status: "complete", verdict: "valid"}, run)]}
        : {state: "optional", runs: [Object.assign({status}, run)]});
      w.answers["/api/setup/runner"] = {runners: [{id: "alder", display_name: "Alder", builds: ["b"]}]};
      if (reloaded) w.answers["/api/state"] = Object.assign({}, w.answers["/api/state"], {busy: {job: "J1"}});
    });
    const send = (type, data, more) => world.streams[0].send(Object.assign(
      {seq: world.RB.live.seq + 1, type, t: 1, job: "J1", data}, more));
    if (reloaded) assert.strictEqual(linesWith(world, "Last flight check").length, 0, "the stream has not come yet");
    send("job_started", {runs: []});
    if (!reloaded) { world.RB.render(); await world.time.tick(100); }
    await world.time.tick(100);
    assert.strictEqual(linesWith(world, "Flight check running").length, 1);
    assert.strictEqual(linesWith(world, "Last flight check").length, 0, "it is no result yet");
    assert.strictEqual(linesWith(world, "optional").length, 1);
    ended = true;
    send("job_finished", {status: "complete"});
    await world.time.tick(1000);
    assert.strictEqual(linesWith(world, "Last flight check: valid").length, 1);
    assert.strictEqual(linesWith(world, "optional").length, 0, "the list of the steps says so too");
  }
});

test("step 1 of the setup: whoever goes on while the data is copied still reads how it ended", async () => {
  for (const [status, message, chosen] of [["failed", "there is not enough space on the disk", null],
                                           ["ok", "C:\\rbench-data already held the main save of alder", PLACE]]) {
    const world = await firstStep();
    await world.press("Use " + PLACE);
    world.event("task_started", {task: "T1", kind: "move"});
    await world.go("Next", 2);
    assert.strictEqual(linesWith(world, COPYING).length, 1, "step 2 shows the copy too");
    await world.ends(status, message, chosen);
    assert.strictEqual(linesWith(world, message).length, 1, "step 2");
    await world.go("Back", 1);
    assert.strictEqual(linesWith(world, message).length, 1, "step 1");
    assert.strictEqual(world.buttons("Use " + PLACE).length, 1, "it can be pressed again");
    await world.press("Dismiss");
    await world.go("Next", 2);
    assert.deepStrictEqual(linesWith(world, message, COPYING), []);
  }
});

test("step 1 of the setup: a copy that fails brings the button back, and only the last refusal is shown", async () => {
  const world = await firstStep();
  await world.press("Use " + PLACE);
  await world.ends("failed", "there is not enough space on the disk", null);
  assert.strictEqual(linesWith(world, "not enough space").length, 1);
  for (const message of ["A download is running.", "The folder is not empty."]) {
    world.status = 409;
    world.made = {error: {code: "busy", message}};
    await world.press("Use " + PLACE);
    world.status = 200;
    assert.deepStrictEqual(linesWith(world, "The data folder was not changed", "download is", "not empty"),
      ["The data folder was not changed", message]);
  }
});

test("step 1 of the setup: a chosen folder that others may change is not recommended again", async () => {
  const path = "C:\\rbench-data\\play";
  const loose = {breaks_rule: false, problem: "the main saves folder can be changed by others", folders: [
    {folder: "play", words: "main saves folder", path, problems: ["others may"], access: ["others may"]}]};
  const world = await firstStep(Object.assign({private_offer: [{folder: "play", path}]}, loose));
  assert.deepStrictEqual(linesWith(world, "can be changed by others"), ["the main saves folder can be changed by others. "
    + "Make it private here, or choose another folder."]);
  assert.strictEqual(world.buttons("Make the main saves folder private").length, 1);
  const without = await firstStep(Object.assign({private_offer: []}, loose));
  assert.strictEqual(linesWith(without, "A new folder such as C:\\rbench-data works.").length, 1);
});

test("Settings, Folders: the main saves when a folder was chosen, and no path rules by the letter", async () => {
  const data = "D:\\data\\annlee\\rbench", play = "D:\\data\\annlee\\rbench-data\\play";
  for (const [source, rows] of [["chosen", [play]], ["default", []]]) {
    const world = await pressing("settings", {"/api/settings": {updates: {}, defaults: {}, capture: {}}, "/api/runners": [],
      "/api/setup/welcome": {ok: false, breaks_rule: true, problem: "The runners need another folder", source, data_dir: data,
                             play_dir: play, folders: [{folder: "play", words: "main saves folder", path: play,
                                                       problems: ["a long rule about ANSI", "others may"],
                                                       access: ["others may"]}]}});
    assert.deepStrictEqual(linesWith(world, "Main saves", play), rows.length ? ["Main saves"].concat(rows) : []);
    assert.deepStrictEqual(linesWith(world, "ANSI", "others may", "need another"),
      ["The runners need another folder. Step 1 of the setup offers a folder that works.", "others may"]);
  }
});

test("Home, Results and Compare: the noun and the verb go with the count", async () => {
  const some = (n, more) => Array.from({length: n}, (_none, at) => Object.assign({id: "c" + at}, more));
  const open = async (tab, answers) => {
    const world = await started("#/" + tab, made => { Object.assign(made.answers, answers); }, scripts());
    await world.time.tick(100);
    return world;
  };
  const home = async n => linesWith(await open("home",
    {"/api/readiness": {items: some(n, {state: "warn", title: "Game file"})}}), "before a benchmark");
  assert.deepStrictEqual(await home(1), ["1 item needs attention before a benchmark."]);
  assert.deepStrictEqual(await home(2), ["2 items need attention before a benchmark."]);
  const run = "20261201T103000Z-alder-a";
  const results = async n => linesWith(await open("results/" + run, {
    "/api/runs": [{id: run, runner: "alder", preset: "a"}],
    ["/api/runs/" + run]: {id: run, runner: "alder", passes: [], checks: {counts: {pass: 3, warn: n, fail: 0},
      issues: some(n, {status: "unknown", text: "Nothing was read"})}}}), "passed", "decided");
  assert.deepStrictEqual(await results(1), ["3 passed, 1 warning, 0 failed", "1 check could not be decided"]);
  assert.deepStrictEqual(await results(2), ["3 passed, 2 warnings, 0 failed", "2 checks could not be decided"]);
  // The engine's own sentences too: the red line, and the proof under "Details".
  assert.deepStrictEqual(linesWith(await open("results/" + run, {
    "/api/runs": [{id: run, runner: "alder", preset: "a"}],
    ["/api/runs/" + run]: {id: run, runner: "alder", passes: [],
      verdict: {verdict: "invalid", reasons: ["1 check(s) failed: The measured lap was not clean."]},
      checks: {counts: {pass: 3, warn: 0, fail: 1}, issues: [{id: "clean.pipelines", status: "fail",
        headline: "The measured lap was not clean.", details: "found 2 fps line(s) with pipelines being made"},
        {id: "clean.stalls", scope: "pass:4", status: "warn", observed: "1 draw(s) waited"}]}}}),
  "check failed", "(s)", "fps line", "draw"), ["1 check failed: The measured lap was not clean.",
    "found 2 fps lines with pipelines being made", "observed 1 draw waited"]);
  const compare = async n => linesWith(await open("compare", {"/api/compare": {
    picked: [run], runs: [], excluded: some(n, {run, reason: "invalid"}),
    builds: [{runner: "alder", build: "a", vram_mb: 1, ram_mb: 1}].concat(some(n, {runner: "birch", build: "b"}))}}),
  "left out", "without figures");
  assert.deepStrictEqual(await compare(1), ["1 run left out",
    "1 build without figures: its runs were made before rbench read the game's memory."]);
  assert.deepStrictEqual(await compare(2), ["2 runs left out",
    "2 builds without figures: their runs were made before rbench read the game's memory."]);
});

test("a row reached with the arrow keys is held where it stands then, until the chart's answer has come", async () => {
  // The Advanced tab as it is, with a table of the test's own: ten rows of 30 px, whose first stands 300 px below
  // the chart's end, in a window 700 px high. The chart's height is what the test says.
  let chart = 200;
  const rows = [];
  const world = await started("#/advanced", made => {
    Object.assign(made.answers, {"/api/advanced/page": {settings: {}}, "/api/advanced/table": {total: 1, data: []}});
    made.RB.adv.panes.table = {title: "Rows", mount(_ctx, box) {
      box.contains = el => rows.includes(el);
      for (let n = 0; n < 10; n += 1) {
        const row = made.RB.h("tr"), top = () => 300 + chart + n * 30 - made.window.scrollY;
        rows.push(Object.assign(row, {isConnected: true,
          getBoundingClientRect: () => ({top: top(), bottom: top() + 30}),
          focus() {                             // the browser moves the page as far as the row is out of sight
            made.window.document.activeElement = row;
            made.window.scrollY += Math.max(0, top() + 30 - 700);
          }}));
      }
    }};
  }, ["app.js", "charts.js", "advcore.js", "advdata.js", "views/advanced.js"]);
  await settle();
  const sizes = world.watchers.find(watcher => [...watcher.seen].some(el => el.attrs.class === "adv-board"));
  const board = [...sizes.seen].find(el => el.attrs.class === "adv-board");
  assert.deepStrictEqual(board.children.filter(part => !sizes.seen.has(part)), [],
    "the board's parts are watched too: the table may take what the chart gives, and the board keeps its size");
  const tell = (on, type, ev) => { for (const fn of on.heard[type] || []) fn(Object.assign({type}, ev)); };
  const page = world.window.document;
  /** An arrow key as the browser tells it: the page's own listeners first, then the row's, then the board's. */
  const press = (from, to) => {
    const ev = {key: "ArrowDown", target: rows[from]};
    tell(page, "keydown", ev);
    rows[to].focus();
    tell(board, "keydown", ev);
    tell(page, "scroll", {target: page});       // the browser tells of its own move a little later
  };
  const change = height => { chart = height; sizes.fn([]); };
  const top = n => rows[n].getBoundingClientRect().top;

  rows[5].focus();
  assert.deepStrictEqual([top(5), world.window.scrollY], [650, 0]);
  press(5, 6);
  assert.deepStrictEqual([top(6), world.window.scrollY], [670, 10], "the page had to move for this row");
  change(290);
  assert.deepStrictEqual([top(6), world.window.scrollY], [670, 100], "a taller chart: the page follows");
  // The next key comes before the chart's answer: the row that was reached last is the one that is held.
  press(6, 7);
  press(7, 8);
  change(250);
  assert.deepStrictEqual([top(8), world.window.scrollY], [670, 120]);
  // The user's own move of the page lets the row go, as ever.
  world.window.scrollY = 40;
  tell(page, "wheel", {target: page});
  tell(page, "scroll", {target: page});
  change(290);
  assert.strictEqual(world.window.scrollY, 40);
});

/** The Advanced tab with a table of the test's own that moves in a box, as the page's does: rows of 30 px under a head
    of 40 px, in a box `at.box` px high, which stands `at.chart + at.note` px down the page. draw(n): the table is
    drawn anew with n rows and "Show more"; the place in the box and the keys are the test's to set. */
async function tableInABox() {
  const at = {chart: 200, note: 0, box: 340, things: [], list: null, slot: null};
  const rect = (top, tall) => ({top, bottom: top + tall, height: tall});
  const world = await started("#/advanced", made => {
    Object.assign(made.answers, {"/api/advanced/page": {settings: {}}, "/api/advanced/table": {total: 1, data: []}});
    at.draw = count => {
      const list = at.list = Object.assign(made.RB.h("div"), {parentElement: at.slot, scrollTop: 0, clientTop: 0,
        moves: true, contains: el => el.parentElement === list,
        querySelector: () => ({getBoundingClientRect: () => rect(0, 40)}),
        getBoundingClientRect: () => rect(at.chart + at.note - made.window.scrollY, at.box)});
      for (const name of ["offsetHeight", "clientHeight"]) Object.defineProperty(list, name, {get: () => at.box});
      for (const thing of at.things) thing.isConnected = false;
      at.things = Array.from({length: count + 1}, (_none, n) => {
        const key = n < count ? "row " + n : "more", el = made.RB.h("tr", {"data-key": key});
        return Object.assign(el, {isConnected: true, parentElement: list, hasAttribute: name => name === "data-key",
          closest: name => (name === "thead" ? null : el),
          getBoundingClientRect: () => rect(list.getBoundingClientRect().top + 40 + n * 30 - list.scrollTop, 30),
          focus() { made.window.document.activeElement = el; }});
      });
    };
    made.RB.adv.panes.table = {title: "Rows", mount(_ctx, slot) {
      made.window.getComputedStyle = el => ({overflowY: el.moves ? "auto" : "visible"});
      at.slot = Object.assign(slot, {contains: el => at.things.includes(el), querySelectorAll: () => at.things});
      at.draw(10);
    }};
  }, ["app.js", "charts.js", "advcore.js", "advdata.js", "views/advanced.js"]);
  await settle();
  const page = world.window.document;
  const sizes = world.watchers.find(watcher => [...watcher.seen].some(el => el.attrs.class === "adv-board"));
  const tell = (type, ev) => { for (const fn of page.heard[type] || []) fn(Object.assign({type, target: page}, ev)); };
  return Object.assign(at, {world, tell, press: key => tell("keydown", {key, target: page.activeElement}),
    board: [...sizes.seen].find(el => el.attrs.class === "adv-board"),
    /** Something changes its size: the browser tells the screen's watcher. */
    change: next => { Object.assign(at, next); sizes.fn([]); }});
}

test("the table's box does not go back to a row that the user has left behind", async () => {
  const at = await tableInABox();
  at.things[3].focus();
  at.press("Shift");
  at.change({box: 120});
  assert.strictEqual(at.list.scrollTop, 40, "a shorter box: the row that was in sight in it stays in sight");
  // The wheel, or Page Down to the table's end, and then a key that moves nothing: other rows are looked at now.
  // (Space moves the table as Page Down does.)
  for (const key of ["Shift", "Control", "PageDown", " "]) {
    at.list.scrollTop = 220;
    at.tell("wheel");
    at.press(key);
    at.change({box: 130});
    at.change({box: 120, chart: at.chart + 90});
    assert.strictEqual(at.list.scrollTop, 220, key);
  }
  // Enter asks for that row again.
  at.press("Enter");
  at.change({box: 130});
  assert.strictEqual(at.list.scrollTop, 90, "right under the head");
});

test("a table that was drawn anew moves its new box for the row that is held", async () => {
  const at = await tableInABox();
  at.things[5].focus();
  at.press("Enter");
  at.draw(11);                                  // a run has ended
  at.things[5].focus();
  at.change({box: 120, chart: 290});            // the chart is there now, and the box gets what it leaves
  assert.strictEqual(at.list.scrollTop, 5 * 30 + 30 + 40 - 120);
});

test("Show more: the page does not follow the button, which stands below the new rows then", async () => {
  const at = await tableInABox(), win = at.world.window;
  at.list.scrollTop = 30;
  at.things[10].focus();
  at.press("Enter");
  at.draw(20);
  at.list.scrollTop = 30;
  at.things[10].focus();                        // the first new row, whole in sight in the box
  at.change({note: 53});                        // and a line came above the table
  assert.strictEqual(win.scrollY, 0);
  const top = at.things[10].getBoundingClientRect().top;
  at.change({chart: 290});
  assert.deepStrictEqual([win.scrollY, at.things[10].getBoundingClientRect().top], [90, top], "the row is held now");
});

/** One part of the Advanced tab, drawn as the page draws it, over an engine whose runs are `runs`: {id, status, and
    the cells it has by column}. table(asked): what an answer says as a whole. again(): the part asks once more. */
async function part(name, runs, {settings, table, request} = {}) {
  const state = {asked: [], table: table || (() => ({}))};
  const info = example("columns").answer;
  const under = el => el.children.flatMap(kid => [kid].concat(under(kid)));
  const world = await started("#/home", made => {
    const answer = asked => {
      state.asked.push(asked);
      const zones = asked.rows === "zones";
      const rows = runs.filter(run => !asked.runs || asked.runs.includes(run.id))
        .flatMap(run => (zones ? run.zones || [] : [null]).map(zone => [run, zone]));
      return Object.assign({rows: asked.rows, total: rows.length, matched: rows.length, columns: asked.columns.map(id =>
        info.columns.find(column => column.id === id)), data: rows.slice(asked.offset || 0).slice(0, asked.limit)
        .map(([run, zone]) => ({key: run.id + (zone ? "#" + zone : ""), run: run.id, zone, pass: zone, runner: "alder",
          status: run.status || "complete", verdict: "valid", mode: "route", problem: null,
          frames_state: run.frames_state || "ready", change: run.change || {word: null, against: null,
            why: ["There is nothing to set this row against."]},
          cells: asked.columns.map(id => (id === "zone" ? zone : id in run ? run[id] : null))}))},
      {index: {building: false}, notes: []}, state.table(asked));
    };
    Object.assign(made.answers, {"/api/advanced/page": {settings: settings || {}}, "/api/advanced/table": answer,
      "/api/advanced/columns": Object.assign({}, info, {limits: Object.assign({}, info.limits, {default_rows: 2})})});
    return {home() {}};
  }, scripts());
  const {RB} = world, box = RB.h("div");
  const ctx = {alive: true, offs: [], main: box, set: (...kids) => box.replaceChildren(...kids), on() {}};
  await RB.adv.data.page();
  await RB.adv.panes[name].mount(ctx, box, request);
  await world.time.tick(10);
  const words = el => (el.kids || []).map(kid => (typeof kid.text === "string" ? kid.text : words(kid))).join("");
  const rows = () => under(box).filter(el => el.tag === "tr" && el.children.some(kid => kid.tag === "td"));
  return Object.assign(state, {world, box, under, words, rows,
    /** What the last `n` cells of each row say, and what they say when they are pointed at. */
    cells: n => rows().map(row => row.children.slice(-n).map(td => {
      const dash = [td].concat(under(td)).find(el => el.attrs.title);
      return [words(td), dash ? dash.attrs.title : null];
    })),
    async again() {
      RB.adv.data.shown();
      world.streams[world.streams.length - 1].send({seq: 9, type: "run_finished", job: "J1", t: 9, data: {}});
      await world.time.tick(60000);
    }});
}
const NO_RESULTS = "This run has no results, so this is not known.", EARLY = "This run has no results: it ended early.";
const NOTHING = "There is nothing to set this row against.";
const READING = "rbench is still reading the runs: what this stands against may come.";

test("the table asks what tells why a \"-\" stands there, draws the chosen columns alone, and says it", async () => {
  const runs = [{id: "r1", fps: 60, p50_ms: 16.4, frames: 3600, game_reports: 24, hitch_lines: 0},
                {id: "r2", frames_state: "not_read"}, {id: "r3", fps: 27.8, frames_state: "none"}];
  const columns = ["fps", "hitch_longest_ms", "worst_ms", "stutters", "change_fps_pct"];
  const at = await part("table", runs, {settings: {table: {rows: "runs", columns, sort: [], filters: [], q: ""}}});
  assert.deepStrictEqual(at.asked[0].columns.slice(0, 5), columns);
  assert.deepStrictEqual(at.rows().map(row => row.children.length), [6, 6], "the sign's column and the chosen ones");
  assert.strictEqual(at.under(at.box).filter(el => el.tag === "th").length, 6);
  const said = why => ["- " + why, why];
  const [first, second] = at.cells(5);
  assert.deepStrictEqual(first, [["60.00", null], said("The game reported no hitch, so there is no longest one."),
                                 ["-", null], ["-", null], said(NOTHING)]);
  // "rbench has not read this run's frames yet" stood here when only such columns were chosen.
  assert.deepStrictEqual(second, Array(5).fill(said(NO_RESULTS)));
});

test("Show more keeps what the engine said of the rows above, also for their \"-\"", async () => {
  const LATER = "rbench reads the game's log of some of these runs when no benchmark or game runs any more.";
  const runs = ["r1", "r2", "r3"].map(id => ({id, fps: 60, p50_ms: 16.4, frames: 3600}));
  const at = await part("table", runs, {
    settings: {table: {rows: "runs", columns: ["fps", "game_reports"], sort: [], filters: [], q: ""}},
    table: asked => ({matched: 3, notes: [asked.offset ? "A note of the third run." : LATER]})});
  assert.deepStrictEqual(at.cells(1), [[["-", null]], [["-", null]]], "the note says it");
  at.under(at.box).find(el => el.tag === "button" && at.words(el).startsWith("Show ")).heard.click[0]();
  await settle();
  assert.deepStrictEqual(at.cells(1), [[["-", null]], [["-", null]], [["-", null]]]);
  const notes = at.under(at.box).find(el => el.classes && el.attrs.class === "note row");
  assert.ok(at.words(notes).includes(LATER + " A note of the third run."), at.words(notes));
});

test("when the engine has read the runs, a change that is not there says the final reason", async () => {
  const runs = [{id: "r1", fps: 60, p50_ms: 16.4, frames: 3600, created_utc: "2026-12-01T10:00:00Z", zones: [1]},
                {id: "r2", created_utc: "2026-12-01T09:00:00Z", status: "aborted"}];
  const last = at => at.cells(1).map(row => row[0][1]);
  const reading = () => ({index: {building: true}}), read = () => ({index: {building: false}});
  // The table: the same rows come again, and only the reason is another one.
  const table = await part("table", runs, {table: reading,
    settings: {table: {rows: "runs", columns: ["fps", "change_p50_pct"], sort: [], filters: [], q: ""}}});
  assert.deepStrictEqual(last(table), [READING, EARLY]);
  const slot = table.under(table.box).find(el => el.children.some(kid => kid.attrs.class === "table-wrap adv-scroll"));
  slot.querySelector = () => slot.children[0];
  slot.children[0].querySelector = () => null;
  table.table = read;
  await table.again();
  assert.deepStrictEqual(last(table), [NOTHING, EARLY]);
  const newest = await part("tape", runs, {table: reading});
  assert.deepStrictEqual(last(newest), [READING, EARLY]);
  const map = await part("map", runs, {table: reading, request: {}});
  assert.deepStrictEqual(last(map), [READING, EARLY]);
});

test("a run without results in the map and in Watched runs: every part of it that is empty says why", async () => {
  const runs = [{id: "r1", fps: 60, p50_ms: 16.4, frames: 3600, zones: [1]}, {id: "r2"}];
  const map = await part("map", runs, {request: {}});
  const [flown, none] = map.cells(7);                   // six zones and their mean
  assert.deepStrictEqual(flown[1], ["not flown", "This run did not fly zone 2"]);
  assert.deepStrictEqual(none, Array(6).fill([NO_RESULTS, NO_RESULTS]).concat([["-", NO_RESULTS]]),
    "read aloud as well: these cells cannot be reached with the keys");
  const watch = await part("watch", runs, {settings: {watch: ["r2"]}});
  const titles = name => watch.under(watch.box).filter(el => (el.attrs.class || "").includes(name))
    .map(el => el.attrs.title);
  assert.deepStrictEqual([titles("adv-dash"), titles("adv-spark")], [[NO_RESULTS, NO_RESULTS], [NO_RESULTS]]);
});

test("while a row is held the browser does not move the page for a line of the chart", async () => {
  const at = await tableInABox(), win = at.world.window;
  const chart = at.board.children[0], anchor = () => chart.style.overflowAnchor || "";
  assert.strictEqual(chart.attrs.class, "adv-chartslot");
  assert.strictEqual(anchor(), "", "nothing is held: the browser keeps in place what is looked at");
  const held = () => {
    at.things[3].focus();
    at.press("Shift");
    assert.strictEqual(anchor(), "none");
  };
  held();
  at.tell("wheel");
  assert.strictEqual(anchor(), "", "the user moves the page");
  held();
  win.scrollY += 50;
  at.tell("scroll");
  assert.strictEqual(anchor(), "", "the page was moved another way");
  held();
  at.list.scrollTop += 50;
  at.tell("scroll", {target: at.list});
  assert.strictEqual(anchor(), "", "the box was moved");
  held();
  win.document.activeElement = null;
  at.press("Shift");
  assert.strictEqual(anchor(), "", "the keys stand elsewhere");
});

test("Results: a run that ends leaves the list where it was moved to, and the keys on their row", async () => {
  const run = n => ({id: "run-" + n, runner: "alder", preset: "a"});
  const under = el => el.children.flatMap(kid => [kid].concat(under(kid)));
  const world = await started("#/results/run-1", made => {
    Object.assign(made.answers, {"/api/runs": [run(3), run(2), run(1)], "/api/runs/run-1": {id: "run-1"}});
    // Elements that can be looked for, as far as the list needs it.
    const page = made.window.document, create = page.createElement;
    page.createElement = tag => {
      const el = create(tag), set = el.setAttribute;
      return Object.assign(el, {contains: one => under(el).includes(one),
        querySelectorAll: () => under(el).filter(one => one.dataset.id),
        setAttribute(name, value) { set(name, value); if (name === "data-id") el.dataset.id = value; },
        focus(how) { page.activeElement = el; el.how = how; }});
    };
  }, scripts());
  await world.time.tick(100);
  const list = () => under(world.main()).find(el => el.attrs.class === "table-wrap tall");
  const row = id => under(list()).find(el => el.dataset.id === id);
  const before = list(), page = world.window.document;
  Object.assign(before, {scrollTop: 300, scrollLeft: 20});
  row("run-1").focus();
  // The row is whole in sight in the box, and is pushed out of it by the new run: the box follows by as much.
  const drawing = world.RB.adv.draw, moved = [];
  drawing.outBy = () => 0;
  drawing.reveal = el => moved.push(el.dataset.id);
  world.answers["/api/runs"] = [run(4), run(3), run(2), run(1)];
  world.streams[0].send({seq: 1, type: "job_finished", job: "J1", t: 1, data: {status: "complete"}});
  await world.time.tick(1000);
  assert.notStrictEqual(list(), before, "drawn anew");
  assert.deepStrictEqual([list().scrollTop, list().scrollLeft], [300, 20]);
  assert.strictEqual(page.activeElement, row("run-1"));
  assert.strictEqual(page.activeElement.how.preventScroll, true, "the page stays");
  assert.deepStrictEqual(moved, ["run-1"]);
  // Once more when the run's report is there. The user has moved the row out of the box: it is not brought back.
  drawing.outBy = () => 90;
  await world.time.tick(2500);
  assert.deepStrictEqual([page.activeElement === row("run-1"), list().scrollTop, moved.length], [true, 300, 1]);
  // Another question begins at its first row.
  const search = under(world.main()).find(el => el.attrs["aria-label"] === "Search labels");
  search.value = "x";
  search.heard.input[0]();
  await world.time.tick(300);
  assert.strictEqual(list().scrollTop, 0);
});

test("Several runs: the next x comes into sight after one was pressed, and else the page stays", async () => {
  const under = el => el.children.flatMap(kid => [kid].concat(under(kid)));
  const ids = ["r1", "r2", "r3"], stays = [];
  const world = await started("#/advanced", made => {
    Object.assign(made.answers, {"/api/advanced/page": {settings: {}}, "/api/advanced/table": {total: 3, data: []}});
    for (const id of ids) {
      made.answers["/api/advanced/runs/" + id] = {id, runner: "alder", created_utc: "2026-12-31T23:30:00Z"};
    }
    const page = made.window.document, create = page.createElement;
    page.createElement = tag => {
      const el = create(tag);
      return Object.assign(el, {querySelectorAll: name => under(el).filter(one => one.tag === name),
        focus(how) { page.activeElement = el; stays.push(!!how && how.preventScroll === true); }});
    };
    const adv = made.RB.adv;                      // the card of several runs alone, as the screen mounts it
    for (const id of Object.keys(adv.panes)) if (id !== "over") delete adv.panes[id];
    for (const id of ids) adv.data.addToChart(id);
  }, scripts());
  await world.time.tick(1000);
  const crosses = () => under(world.main()).filter(el => el.attrs.class === "adv-x");
  assert.strictEqual(crosses().length, 3);
  assert.deepStrictEqual(under(world.main()).filter(el => el.tag === "time")
    .map(el => [wordsOf(el)[0], el.attrs.title]), Array(3).fill(["2027-01-01 00:30", "2026-12-31 23:30 UTC"]));
  crosses()[2].focus();
  // The list is drawn at once for the runs that are left, and again when the engine has answered: by then the user
  // may have moved the page on.
  for (const left of [2, 1]) {
    stays.length = 0;
    crosses()[left].heard.click[0]();
    await settle();
    assert.strictEqual(crosses().length, left);
    assert.strictEqual(world.window.document.activeElement, crosses()[left - 1], "the keys are on the next x");
    assert.deepStrictEqual(stays, [false, true]);
  }
});

/** The words of the tooltips an element's charts show, in order (each a line joined with ", "). */
const tipsOf = el => [el.attrs && el.attrs.class === "hit" ? el.attrs["aria-label"] : null,
                      ...(el.kids || []).flatMap(tipsOf)].filter(Boolean);

test("the charts' tooltips, the Run tab's steps and the Lab's cards: one is one", async () => {
  const open = async (tab, answers) => {
    const world = await started("#/" + tab, made => { Object.assign(made.answers, answers); }, scripts());
    await world.time.tick(100);
    return world;
  };
  const RB = load(["app.js", "charts.js"]);
  assert.deepStrictEqual(plain(tipsOf(RB.charts.histogram({counts: [1, 0, 2], bin_ms: 1}, "#fff"))),
    ["0-1 ms, 1 frame", "2 ms or longer, 2 frames"]);
  const compare = await open("compare", {"/api/compare": {picked: ["r1"], runs: [], builds: [
    {runner: "alder", build: "a", zones: [{zone: 1, name: "beach", fps: 60, n: 1},
                                          {zone: 2, name: "port", fps: 50, n: 3}]}]}});
  assert.deepStrictEqual(tipsOf(compare.main()).map(tip => /\(([^)]*run[^)]*)\)/.exec(tip)[1]),
    ["1 run", "median of 3 runs"]);
  const lab = await open("lab", {"/api/lab/builds": {builds: [1, 2].map(n => (
    {id: "b" + n, name: "birch " + n, playable: true, testers: n, wanted: 0}))}});
  assert.deepStrictEqual(linesWith(lab, "tester").filter(line => /^\d/.test(line)), ["1 tester", "2 testers"]);
  for (const [n, wanted] of [[1, ["1 check", "1.0 s after start, 1 accept sent"]],
                             [2, ["2 checks", "1.0 s after start, 2 accepts sent"]]]) {
    const world = await started("#/home", null, ["app.js", "views/run.js"]);
    await world.time.tick(1000);
    const event = (seq, type, data, run) => world.streams[0].send({seq, type, job: "J1", run, t: seq, data});
    event(1, "job_started", {runs: [{runner: "alder", index: 1}]});
    event(2, "run_created", {index: 1, of: 1, runner: "alder", build: "a", preset: "a", zones: [1]}, "R1");
    event(3, "preflight", {checks: Array.from({length: n}, () => ({id: "quiet", state: "ok"}))}, "R1");
    event(4, "loading", {pipelines: 0}, "R1");
    event(5, "world_reached", {seconds: 1, accepts: n}, "R1");
    await world.time.tick(100);
    world.RB.go("run");
    world.RB.render();
    await settle();
    await world.time.tick(1000);
    assert.deepStrictEqual(linesWith(world, "check", "accept").filter(line => /^\d/.test(line)), wanted);
  }
});

test("the Run tab says that a runner still makes its shaders and how many are left, until that is over", async () => {
  const world = await started("#/home", null, ["app.js", "views/run.js"]);
  await world.time.tick(1000);
  let seq = 0;
  const event = async (type, data) => {
    seq += 1;
    world.streams[0].send({seq, type, job: "J1", run: "R1", t: seq, data});
    await world.time.tick(100);
    await settle();
  };
  await event("job_started", {runs: [{runner: "birch", index: 1}]});
  await event("run_created", {index: 1, of: 1, runner: "birch", build: "a", preset: "a", zones: [1]});
  await event("runner_started", {pid: 5});
  world.RB.go("run");
  world.RB.render();
  await settle();
  const said = () => linesWith(world, "shaders", " left", "Loading the world");
  assert.deepStrictEqual(said(), ["Loading the world"]);
  await event("loading", {seconds: 1230.4, deadline_s: 2281, accepts: 9, pipelines: 15020});
  assert.deepStrictEqual(said(), ["The runner is still making its shaders", "15,020 left",
                                  "the runner is still making its shaders, 15,020 left, 1230 s"]);
  // The few that a game makes at a waiting screen are no such work.
  for (const pipelines of [99, 0, null]) {
    await event("loading", {seconds: 1260.4, deadline_s: 2461, accepts: 9, pipelines});
    assert.deepStrictEqual(said(), ["Loading the world"]);
  }
  // Ended while it still made them: nothing is said to go on.
  await event("loading", {seconds: 1290.4, deadline_s: 2461, accepts: 9, pipelines: 9000});
  await event("runner_stopped", {how: "closed", exit_code: 0});
  assert.deepStrictEqual(said(), ["Loading the world"]);
});

/** Open a tab with every script of the page, press buttons by their words, and read what is shown. */
async function pressing(tab, answers) {
  const under = el => el.children.flatMap(kid => [kid].concat(under(kid))), inSight = [];
  const world = await started("#/" + tab, made => {
    Object.assign(made.answers, answers);
    const page = made.window.document, create = page.createElement;
    page.createElement = tag => {
      const el = create(tag), set = el.setAttribute, replace = el.replaceChildren;
      if (["button", "summary"].includes(tag)) {
        Object.defineProperty(el, "textContent", {get: () => el.kids.flatMap(wordsOf).join(""),
                                                  set: words => { el.kids = [words]; }});
      }
      if (tag === "input") el.value = "";
      return Object.assign(el, {scrollIntoView() { inSight.push(el); },
                                setAttribute(name, value) {
                                  set(name, value);
                                  if (name.startsWith("data-")) el.dataset[name.slice(5)] = String(value);
                                },
                                replaceChildren(...kids) {                     // what is taken off the page loses the keys
                                  if (under(el).includes(page.activeElement)) page.activeElement = null;
                                  replace(...kids);
                                },
                                closest: wanted => el.tag === wanted ? el : el.parentNode && el.parentNode.closest(wanted),
                                querySelectorAll: some => under(el).filter(kid =>
                                  some.split(", ").some(one => kid.tag === one.split(" ").pop())),
                                prepend(...kids) {
                                  el.kids.unshift(...kids);
                                  for (const kid of kids) kid.parentNode = el;
                                },
                                insertBefore(kid, next) {
                                  el.append(kid);
                                  if (next) el.kids.splice(el.kids.indexOf(next), 0, el.kids.pop());
                                },
                                remove() {
                                  if (el.parentNode) el.parentNode.kids = el.parentNode.kids.filter(kid => kid !== el);
                                },
                                focus(how) { page.activeElement = el; el.focused = how; },
                                click() { el.heard.click[0]({currentTarget: el}); },
                                contains: other => under(el).includes(other)});
    };
  }, scripts());
  await world.time.tick(100);
  world.inSight = inSight;                                      // what was brought into sight
  world.under = (el = world.main()) => under(el);
  world.press = async words => {
    const button = world.under().find(el => el.tag === "button" && wordsOf(el).join("") === words);
    button.heard.click[0]({currentTarget: button});
    await settle();
  };
  return world;
}

const RUNNERS = [
  {id: "alder", display_name: "alder", kind: "library", builds: [], source: {kind: "github-release"},
   update: {checked_utc: "2026-12-27T08:00:00Z", available: null, results: [{available: null}]}},
  {id: "birch", display_name: "birch", kind: "library", builds: [], source: {kind: "github-release"},
   update: {checked_utc: "2026-12-27T08:00:00Z", available: null, results: [{available: null}]}}];
/** The badge of each runner's card, by the runner. */
const badges = world => world.under().filter(el => el.attrs.class === "card rcard")
  .map(card => wordsOf(card.children[0].children[1] || {kids: []}).join(""));

test("Runners: Check for updates really looks, says what it found, and the cards show it", async () => {
  const answers = {"/api/runners": RUNNERS, "/api/runners/check-updates": {task: "T1"}};
  const world = await pressing("runners", answers);
  assert.deepStrictEqual(badges(world), ["up to date", "up to date"]);
  world.asked.length = 0;
  await world.press("Check for updates");
  assert.ok(world.asked.includes("POST /api/runners/check-updates"), world.asked.join());
  assert.deepStrictEqual(linesWith(world, "updates: "), ["Check for updates: running"]);
  const say = (type, data) => world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data});
  say("task_started", {task: "T1", kind: "updates", runner: null});
  await world.time.tick(100);
  assert.strictEqual(world.pill(), "Looking for updates");
  say("task_progress", {task: "T1", line: "looking for updates of alder (1 of 2)"});
  const log = () => world.under().filter(el => el.attrs.class === "log short mt8");
  await world.time.tick(100);
  assert.deepStrictEqual(log().map(el => el.hidden), [false]);
  // What the user opened on a card meanwhile, and the focus, stay: the card is the same one afterwards.
  const cards = () => world.under().filter(el => el.attrs.class === "card rcard"), before = cards();
  const strong = () => cards().map(card => world.under(card).find(el =>
    el.tag === "button" && wordsOf(el).join("") === "Update").classes());
  assert.deepStrictEqual(strong(), ["", ""]);
  const head = world.under().find(el => el.tag === "button" && wordsOf(el).join("") === "Check for updates");
  const why = "GitHub cannot be reached";
  const after = (runner, result) => Object.assign({}, runner,
    {update: {checked_utc: "x", available: result.available, results: [result]}});
  world.answers["/api/runners"] = [after(RUNNERS[0], {available: "v2.0.0"}),
                                   after(RUNNERS[1], {available: null, error: why})];
  const message = "1 update found: alder (v2.0.0). birch could not be checked: " + why + ".";
  say("task_finished", {task: "T1", status: "ok", build: null, message});
  await world.time.tick(100);
  await settle();
  assert.deepStrictEqual(linesWith(world, "update found"), [message], "in one line, and it stays");
  assert.deepStrictEqual(badges(world), ["v2.0.0 available", "updates not known"]);
  assert.deepStrictEqual(strong(), ["primary", ""], "the button to press next");
  assert.ok(cards().length === 2 && cards().every((card, i) => card === before[i]), "no card was made anew");
  assert.deepStrictEqual(log().map(el => el.hidden), [true], "the answer stands alone, without the log above it");
  assert.ok(world.under().includes(head), "the button that was pressed is still there: it keeps the keys");
  assert.ok(!shows(world).some(line => line.includes("6 hours")));
  // The user leaves the tab and comes back: the line is still there, and a look that goes on then ends in the same way.
  world.RB.render();
  await settle();
  assert.deepStrictEqual(linesWith(world, "update found"), [message]);
  say("task_started", {task: "T2", kind: "updates", runner: null});
  world.RB.render();
  await settle();
  world.answers["/api/runners"] = RUNNERS;
  say("task_finished", {task: "T2", status: "ok", build: null, message: "No updates found."});
  await world.time.tick(100);
  await settle();
  assert.deepStrictEqual([linesWith(world, "No updates").length, badges(world)], [1, ["up to date", "up to date"]]);
});

test("Runners: a new look takes the place of the one before, and one that learned nothing has failed", async () => {
  const world = await pressing("runners", {"/api/runners": RUNNERS});
  const say = (type, data) => world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data});
  const look = async (task, status, message) => {
    world.answers["/api/runners/check-updates"] = {task};
    await world.press("Check for updates");
    say("task_started", {task, kind: "updates", runner: null});
    say("task_finished", {task, status, build: null, message});
    await world.time.tick(100);
    await settle();
  };
  const boxes = () => linesWith(world, "Check for updates: ", "update found", "could not be checked");
  await look("T1", "ok", "1 update found: alder (v2.0.0).");
  assert.deepStrictEqual(boxes(), ["Check for updates: ok", "1 update found: alder (v2.0.0)."]);
  await look("T2", "failed", "alder, birch could not be checked: no answer.");
  const last = ["Check for updates: failed", "alder, birch could not be checked: no answer."];
  assert.deepStrictEqual(boxes(), last);
  world.RB.render();                                // the user leaves the tab and comes back
  await settle();
  assert.deepStrictEqual(boxes(), last);
  await world.press("Dismiss");
  world.RB.render();
  await settle();
  assert.deepStrictEqual(boxes(), [], "the first look's box does not come back either");
});

test("Runners: a runner that was added while rbench looked gets its card", async () => {
  const world = await pressing("runners", {"/api/runners": [], "/api/runners/check-updates": {task: "T1"}});
  assert.strictEqual(linesWith(world, "No runner yet").length, 1);
  await world.press("Check for updates");
  world.answers["/api/runners"] = RUNNERS;
  world.streams[0].send({seq: world.RB.live.seq + 1, type: "task_finished", t: 1,
                         data: {task: "T1", status: "ok", build: null, message: "No updates found."}});
  await world.time.tick(100);
  await settle();
  assert.deepStrictEqual([badges(world), linesWith(world, "No runner yet")], [["up to date", "up to date"], []]);
});

test("Runners: a card never says up to date of a runner that could not be checked", async () => {
  let made = 0;
  const card = update => Object.assign({}, RUNNERS[0], {id: `alder-${made += 1}`, update});
  const world = await pressing("runners", {"/api/runners": [
    card({checked_utc: "x", available: null, results: [{available: null}, {available: null, error: "no answer"}]}),
    card({checked_utc: "x", available: null, results: []}), card(null),
    card({checked_utc: "x", available: "v2.0.0", results: [{available: "v2.0.0"}, {available: null, error: "x"}]})]});
  assert.deepStrictEqual(badges(world), ["updates not known", "updates not known", "", "v2.0.0 available"]);
});

test("Runners: the card of a runner that was built here offers Rebuild, one from a release Update", async () => {
  const from = (id, kind) =>
    Object.assign({}, RUNNERS[0], {id, display_name: id, source: {kind, repo: `example/${id}`}});
  const list = [from("alder", "github-source"), from("birch", "github-release"), from("spruce", "picked")];
  const world = await pressing("runners", {"/api/runners": list, "/api/runners/alder/update": {task: "T1"}});
  const cards = world.under().filter(el => el.attrs.class === "card rcard");
  const main = cards.map(card => ["Rebuild", "Update", "Add new build"].filter(words =>
    world.under(card).some(el => el.tag === "button" && wordsOf(el).join("") === words)).join());
  assert.deepStrictEqual(main, ["Rebuild", "Update", "Add new build"]);
  assert.deepStrictEqual(linesWith(world, "built here", "GitHub release", "picked program", "github-").map(line =>
    line.split(":")[0]), ["built here", "GitHub release", "picked program"]);
  world.asked.length = 0;
  await world.press("Rebuild");
  assert.deepStrictEqual(world.asked.filter(line => line.startsWith("POST")), ["POST /api/runners/alder/update"]);
});

test("Runners: a runner with builds of two kinds has the button for the update its badge names", async () => {
  // Built from source first, then a release was added: the card came from "source", the update is a release.
  const source = {kind: "github-source", repo: "example/alder"};
  const card = update => Object.assign({}, RUNNERS[0], {source, update});
  const found = (kind, available) => ({checked_utc: "x", kind, available, results: [{kind, available}]});
  const world = await pressing("runners", {"/api/runners": [card(found("release", "v1.1.0"))]});
  const buttons = () => world.under().filter(el => el.tag === "button"
    && ["Rebuild", "Update", "Add new build"].includes(wordsOf(el).join("")));
  const main = () => buttons().map(el => `${wordsOf(el).join("")} ${el.classes()}`.trim());
  assert.deepStrictEqual([badges(world), main()], [["v1.1.0 available"], ["Update primary"]]);
  let number = 0;
  const look = async update => {
    world.answers["/api/runners"] = [card(update)];
    const task = "T" + (number += 1);
    world.answers["/api/runners/check-updates"] = {task};
    await world.press("Check for updates");
    const say = (type, data) => world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data});
    say("task_started", {task, kind: "updates", runner: null});
    say("task_finished", {task, status: "ok", build: null, message: "found"});
    await world.time.tick(100);
    await settle();
  };
  const keys = () => world.window.document.activeElement;
  buttons()[0].focus();
  for (const [update, button] of [[found("rebuild", "main@0123abc"), "Rebuild primary"],
    [found("picked-changed", "exe 01234567"), "Add new build primary"], [found("release", "v1.2.0"), "Update primary"],
    [found(null, null), "Rebuild primary"]]) {
    await look(update);
    assert.deepStrictEqual(main(), [button]);
    assert.strictEqual(keys(), buttons()[0], "the button that takes its place takes the keys too");
  }
  const same = buttons()[0];
  const elsewhere = world.under().find(el => el.tag === "button" && wordsOf(el).join("") === "Builds");
  elsewhere.focus();
  await look(found("rebuild", "main@0123abc"));
  assert.ok(buttons()[0] === same && keys() === elsewhere, "nothing to change: the button stays, and so do the keys");
  await look(found("release", "v1.2.0"));
  assert.ok(buttons()[0] !== same && keys() === elsewhere, "keys that are elsewhere stay there");
});

test("Runners: a press that is under way keeps its button, whatever a look finds meanwhile", async () => {
  const card = kind => Object.assign({}, RUNNERS[0], {source: {kind: "github-source", repo: "example/alder"},
    update: {checked_utc: "x", kind, available: "v1.1.0", results: [{kind, available: "v1.1.0"}]}});
  const world = await pressing("runners", {"/api/runners": [card("release")],
                                           "/api/runners/check-updates": {task: "T1"}});
  const main = () => world.under().filter(el => el.tag === "button" && ["Rebuild", "Update"].includes(
    wordsOf(el).join(""))).map(el => [wordsOf(el).join(""), el.attrs["aria-busy"] || null].join());
  let answer = null;                                  // rbench is slow to start the update
  const post = world.RB.api.post;
  world.RB.api.post = path => path.endsWith("/update") ? new Promise(done => { answer = done; }) : post(path);
  await world.press("Update");
  world.answers["/api/runners"] = [card("rebuild")];
  await world.press("Check for updates");
  world.streams[0].send({seq: world.RB.live.seq + 1, type: "task_finished", t: 1,
                         data: {task: "T1", status: "ok", build: null, message: "found"}});
  await world.time.tick(100);
  await settle();
  assert.deepStrictEqual(main(), ["Update,true"]);
  answer({task: "T2"});
  await settle();
  await world.time.tick(100);
  assert.deepStrictEqual(main(), ["Rebuild,"], "the press has ended");
});

/** The Runners page with one runner whose card offers v1.1.0, and what a test needs to see a task to its end. */
async function updating() {
  const build = tag => ({key: tag, label: `${tag} (release)`, kind: "release", exe_sha256: "9e51f507"});
  const card = (id, tags, offer) => Object.assign({}, RUNNERS[0], {id, display_name: id, builds: tags.map(build),
    default_build: tags[0], source: {kind: "github-release", repo: `example/${id}`},
    update: {checked_utc: "x", kind: offer && "release", available: offer,
             results: [{kind: "release", available: offer}]}});
  const world = await pressing("runners", {"/api/runners": [card("alder", ["v1.0.0"], "v1.1.0")],
                                           "/api/runners/alder/update": {task: "T1"}});
  const say = (type, data) => world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data});
  world.card = card;
  world.toasts = [];
  world.dialogs = [];
  world.openAddRunner = world.RB.openAddRunner;                       // the real one
  world.RB.toast = (kind, text) => world.toasts.push(`${kind}: ${text}`);
  world.RB.openAddRunner = (...args) => world.dialogs.push(args);
  world.say = say;
  world.starts = task => { say("task_started", {task, kind: "download", runner: "alder"}); };
  world.ends = async (task, status, message, result) => {
    world.answers["/api/tasks"] = [{id: task, kind: "download", runner: "alder", status, message, result}];
    say("task_finished", {task, status, build: null, message});
    await world.time.tick(2000);
    await settle();
  };
  world.openAgain = async () => { world.RB.render(); await settle(); await world.time.tick(100); };
  world.cards = () => world.under().filter(el => el.attrs.class === "card rcard");
  world.button = (words, card) => world.under(card).find(el => el.tag === "button" && wordsOf(el).join("") === words);
  return world;
}

test("Runners: an update that ran when the page was opened shows on its card when it ends, once", async () => {
  // Live: Update on Home opens this page. The box ended "ok", and the card went on offering what was there.
  const world = await updating();
  world.starts("T1");
  await world.openAgain();
  assert.deepStrictEqual(linesWith(world, "Update of alder"), ["Update of alder: running"]);
  await world.press("Builds");
  const [before] = world.cards(), more = world.button("Rename", before);
  more.focus();
  assert.deepStrictEqual(linesWith(world, "(release)"), ["v1.0.0 (release)", "v1.0.0 (release)"], "facts and table");
  world.answers["/api/runners"] = [world.card("alder", ["v1.1.0", "v1.0.0"], null)];
  await world.ends("T1", "ok", null, {runner: "alder", build: "v1.1.0"});
  assert.deepStrictEqual([badges(world), world.toasts], [["up to date"], ["good: Update of alder: ok"]]);
  assert.strictEqual(world.button("Update").classes(), "");
  assert.deepStrictEqual(linesWith(world, "(release)"), ["v1.1.0 (release)", "v1.1.0 (release)", "v1.0.0 (release)"]);
  assert.ok(world.cards()[0] === before && world.under(before).includes(more)
    && world.window.document.activeElement === more, "the card is the same one, with what is open on it and the keys");
  // The box of a task that has ended says so when the page is opened again, and nothing more comes of it.
  world.asked.length = 0;
  await world.openAgain();
  await world.time.tick(5000);
  assert.deepStrictEqual(linesWith(world, "Update of alder"), ["Update of alder: ok"]);
  assert.deepStrictEqual([world.asked.filter(line => line === "GET /api/runners").length, world.toasts.length], [1, 1]);
});

test("Runners: a runner that a task brings in gets its card, and the cards of the others stay", async () => {
  const world = await updating();
  world.starts("T1");
  await world.openAgain();
  await world.press("Builds");
  const [before] = world.cards(), keys = world.button("Builds", before);
  keys.focus();
  world.answers["/api/runners"] = [world.card("alder", ["v1.0.0"], "v1.1.0"), world.card("birch", ["v3.0.0"], null)];
  await world.ends("T1", "ok", null, {runner: "birch", build: "v3.0.0"});
  assert.deepStrictEqual(badges(world), ["v1.1.0 available", "up to date"]);
  assert.ok(world.cards()[0] === before && world.window.document.activeElement === keys);
  assert.ok(!world.under(before).find(el => el.tag === "table").parentNode.parentNode.classList.contains("hidden"));
});

test("Runners: rbench answers Update; only a release with several builds opens the dialog, on this page", async () => {
  const world = await updating();
  const files = ["alder-avx2-win64.zip", "alder-sse4-win64.zip"];
  const several = "release v1.1.0 offers several Windows builds: open Add runner, Download release, and pick the build";
  const press = async task => {
    world.answers["/api/runners/alder/update"] = {task};
    world.asked.length = world.toasts.length = world.dialogs.length = 0;
    await world.press("Update");
    assert.deepStrictEqual(world.asked, ["POST /api/runners/alder/update"], "the page asks for no releases itself");
    world.starts(task);
  };
  // The newest release is older than the pre-release that is there: the library knows, whatever builds it offers.
  await press("T1");
  await world.ends("T1", "ok", "There is nothing newer.", {runner: "alder", added: false});
  assert.deepStrictEqual([world.dialogs, world.toasts], [[], ["good: Update of alder: ok. There is nothing newer."]]);
  await press("T2");
  await world.ends("T2", "failed", several, {choices: files});
  assert.deepStrictEqual(world.toasts, [], "the dialog says it, and a toast would lie on it");
  assert.strictEqual(world.dialogs.length, 1);
  assert.deepStrictEqual([world.dialogs[0][0], world.dialogs[0][2].repo, world.dialogs[0][2].title],
    ["release", "example/alder", "Update alder: pick the build"]);
  assert.deepStrictEqual(linesWith(world, several), [], "nothing failed: the dialog goes on with it");
  await world.openAgain();
  assert.deepStrictEqual(linesWith(world, several), []);
  // A zip with several programs is no such question: its box says what to do.
  await press("T3");
  await world.ends("T3", "failed", "pick one", {choices: ["alder.exe", "bin/alder-rdna.exe"]});
  assert.deepStrictEqual([world.dialogs, world.toasts], [[], ["crit: Update of alder: failed. pick one"]]);
  // Another dialog is open: it stays in front, and the box says where to pick the build.
  await press("T4");
  const back = world.window.document.getElementById("modalBack");
  back.classList.add("open");
  await world.ends("T4", "failed", several, {choices: files});
  assert.deepStrictEqual([world.dialogs, linesWith(world, several)], [[], [several]]);
  back.classList.remove("open");
  // Another page was opened before the answer: no dialog comes there, nor when the user is back.
  await press("T5");
  world.window.location.hash = "#/home";
  await world.openAgain();
  await world.ends("T5", "failed", several, {choices: files});
  world.window.location.hash = "#/runners";
  await world.openAgain();
  assert.deepStrictEqual([world.dialogs, linesWith(world, several).length], [[], 2], "the boxes of the last minute");
  // The page is left between the end of the task and what rbench tells of it.
  await press("T6");
  let tell = null;
  world.RB.taskRecord = () => new Promise(done => { tell = done; });
  await world.ends("T6", "failed", several, {choices: files});
  world.window.location.hash = "#/home";
  await world.openAgain();
  tell(world.answers["/api/tasks"][0]);
  await settle();
  assert.deepStrictEqual([world.dialogs, world.toasts], [[], ["crit: Update of alder: failed. " + several]]);
});

test("Runners: a page that is loaded again brings no toast and no dialog of what is long over", async () => {
  // Live: F5 on the page. The stream is played again from its start while the list of the runners is still read.
  const world = await updating(), RB = world.RB, waiting = [];
  const files = ["alder-avx2-win64.zip", "alder-sse4-win64.zip"];
  const past = (seconds, type, data) => world.streams[0].send({seq: RB.live.seq + 1, type, t: 1, data,
    utc: new Date(world.time.now() - 1000 * seconds).toISOString()});
  world.answers["/api/tasks"] = ["T1", "T2", "T3"].map(id => ({id, kind: "download", runner: "alder",
    status: id === "T2" ? "ok" : "failed", message: null, result: id === "T1" ? {choices: files} : {}}));
  RB.live.tasks.set("T3", {id: "T3", kind: "download", runner: "alder", status: "failed"});     // from GET /api/tasks
  RB.loadRunners = () => new Promise(done => waiting.push(() => done(RB.data.runners)));
  RB.render();
  await settle();
  for (const [task, status, ago] of [["T1", "failed", 300], ["T2", "ok", 20]]) {
    past(ago + 5, "task_started", {task, kind: "download", runner: "alder"});
    past(ago, "task_finished", {task, status, build: null, message: null});
  }
  past(305, "task_started", {task: "T3", kind: "download", runner: "alder"});        // its end is yet to come
  await world.time.tick(100);
  for (const go of waiting) go();
  await settle();
  await world.time.tick(100);
  assert.deepStrictEqual([world.toasts, world.dialogs], [[], []]);
  assert.deepStrictEqual(linesWith(world, "Update of alder"), ["Update of alder: ok"], "that of the last minute");
});

test("Runners: a page that is loaded again while an update runs has its box, and shows how it ends", async () => {
  const world = await updating();                   // the page is drawn before it hears of the task
  world.starts("T1");
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Update of alder"), ["Update of alder: running"]);
  world.starts("T2");
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Update of alder").length, 2, "one box for each");
  world.answers["/api/runners"] = [world.card("alder", ["v1.1.0", "v1.0.0"], null)];
  await world.ends("T1", "ok", null, {runner: "alder", build: "v1.1.0"});
  assert.deepStrictEqual([badges(world), world.toasts], [["up to date"], ["good: Update of alder: ok"]]);
});

test("Runners: a task that starts before the page is drawn has one box, one toast and one dialog", async () => {
  // Live: Update on Home opens this page, and the event comes while the list of the runners is still read.
  const world = await updating(), {RB} = world, waiting = [], list = RB.loadRunners;
  RB.loadRunners = () => new Promise(done => waiting.push(() => done(RB.data.runners)));
  RB.render();
  await settle();
  world.starts("T1");
  await world.time.tick(100);
  RB.loadRunners = list;
  for (const go of waiting) go();
  await settle();
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Update of alder"), ["Update of alder: running"]);
  await world.ends("T1", "failed", "pick the build", {choices: ["alder-avx2-win64.zip", "alder-sse4-win64.zip"]});
  assert.deepStrictEqual([world.dialogs.length, linesWith(world, "Update of alder")], [1, []]);
  world.starts("T2");
  await world.time.tick(100);
  await world.ends("T2", "ok", null, {runner: "alder"});
  assert.deepStrictEqual(world.toasts, ["good: Update of alder: ok"]);
});

test("Runners: the box of a Play the page hears of late names its runner, whose button stays free", async () => {
  const world = await updating();
  world.say("task_started", {task: "T1", kind: "play", runner: "alder"});
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Play:"), ["Play: alder: running"]);
  assert.strictEqual(world.button("Update").getAttribute("aria-disabled"), null);
  world.answers["/api/state"] = {setup_done: true, fake: false, busy: {job: null, play: "alder", what: "play"}};
  await world.RB.refreshState();
  assert.strictEqual(world.pill(), "Play running");
});

/** The answer of GET .../playthrough: nothing there, with what a test puts in. */
const savesOf = (more, sources) => Object.assign({main: null, own: null, choice: null,
  sources: Object.assign({runners: [], earlier: [], found: []}, sources)}, more);
const slotOf = (title, day) => ({title, utc: `2026-12-${String(day).padStart(2, "0")}T20:00:00Z`});
const savedOf = (title, day, more) => Object.assign(
  {id: "M1", newest: slotOf(title, day), runner: "birch", backups: [], trouble: null}, more);

test("Play: the menu begins with the save to go on with and offers only what is possible", () => {
  const RB = load(["app.js", "views/runners.js"]);
  const main = savedOf("The Bridge", 27, {backups: [
    {id: "B1", utc: "2026-12-26T10:00:00Z", runner: "spruce", newest: slotOf("Free Roam", 25)}]});
  const own = savedOf("Harbour", 18, {runner: "alder"});
  const some = {runners: [{runner: "spruce", newest: slotOf("Old", 10)}],
                earlier: [{id: "E1", runner: null, newest: slotOf("First", 9)}],
                found: [{path: "C:\\x\\data", runner: "birch", copy: true, newest: slotOf("Races", 8)}]};
  const asks = (state, id) => RB.playChoices(state, "alder").filter(one => !id || one.id === id);
  const ids = state => asks(state).map(one => one.id).join(" ");
  assert.strictEqual(ids(savesOf()), "new other separate");
  assert.strictEqual(ids(savesOf({}, some)), "other new separate", "a save that is there comes before a new game");
  assert.strictEqual(ids(savesOf({main, choice: "main"})), "main other new separate back");
  assert.strictEqual(ids(savesOf({own, choice: "own"})), "own share other new");
  assert.strictEqual(ids(savesOf({main, own, choice: "main"})), "main own other new back");
  assert.strictEqual(ids(savesOf({main, own, choice: "own"})), "own main other new back");
  const starts = (state, id) => plain(asks(state, id)[0].from.map(one => [one.save, one.start]));
  const all = [["main", {runner: "spruce"}], ["main", {earlier: "E1"}], ["main", {folder: "C:\\x\\data"}],
               ["main", {folder: null}]];
  assert.deepStrictEqual(starts(savesOf({main, own, choice: "main"}, some), "other"),
    [["main", {runner: "alder"}], ...all]);
  assert.deepStrictEqual(starts(savesOf({own, choice: "own"}, some), "other"), all, "its own has its own line then");
  assert.deepStrictEqual(starts(savesOf({own, choice: "own"}), "share"), [["main", {runner: "alder"}]]);
  assert.deepStrictEqual(starts(savesOf({main, choice: "main"}), "separate"),
    [["own", {main: true}], ["own", "new"], ["own", {folder: null}]]);
  assert.deepStrictEqual(starts(savesOf({main, choice: "main"}), "back"), [["main", {backup: "B1"}]]);
  const [first] = asks(savesOf({main, choice: "main"}));
  assert.strictEqual(first.detail,
    "The Bridge, 2026-12-27 21:00, last played with birch. All runners share it.");
  const words = (state, id) => plain(asks(state, id)[0].from.map(one => one.words));
  // An entry of a list says its time in UTC when it is pointed at, a backup that of its folder.
  const utc = (state, id) => plain(asks(state, id)[0].from.map(one => one.utc || null));
  const [bridge, harbour, backup] = ["2026-12-27 20:00 UTC", "2026-12-18 20:00 UTC", "2026-12-26 10:00 UTC"];
  const others = ["2026-12-10 20:00 UTC", "2026-12-09 20:00 UTC", "2026-12-08 20:00 UTC", null];
  assert.deepStrictEqual(utc(savesOf({main, own, choice: "main"}, some), "other"), [harbour, ...others]);
  assert.deepStrictEqual(utc(savesOf({main, choice: "main"}, some), "separate"),
    [bridge, ...others.slice(0, 3), null, null]);
  assert.deepStrictEqual(utc(savesOf({main, choice: "main"}), "back"), [backup]);
  const at = (day, hour) => RB.stamp(`2026-12-${day}T${hour}:00:00Z`);
  assert.deepStrictEqual(words(savesOf({main, choice: "main"}), "back"),
    [`Backup of ${at(26, 10)}: Free Roam, ${at(25, 20)}, played with spruce`]);
  assert.deepStrictEqual(words(savesOf({main, choice: "main"}, {earlier: [
    {id: "E1", runner: "spruce", newest: slotOf("First", 19)}, {id: "E2", runner: null, newest: null}]}), "other"),
    [`Earlier main save: First, ${at(19, 20)}, last played with spruce`, "Earlier main save: only its backups",
     "A save from a folder"]);
});

test("Play: a save that was found says in which folder it lies, and only the menu has the PC searched", async () => {
  const found = [["Juniper Launcher", null], ["rowan\\main", null], ["a Play once folder", "birch"]]
    .map(([where, runner]) => ({path: `C:\\x\\${where}\\data`, where, runner, copy: false, newest: slotOf("Races", 8)}));
  const world = await updating(), asked = [];
  const {get} = world.RB.api;
  world.RB.api.get = path => { asked.push(path); return get(path); };
  world.answers["/api/runners/alder/playthrough"] = savesOf({}, {found});
  await world.press("Play");
  const [list] = world.under(world.document.getElementById("modalBack")).filter(el => el.tag === "select");
  const at = world.RB.stamp("2026-12-08T20:00:00Z");
  assert.deepStrictEqual(list.children.map(el => wordsOf(el).join("")), [`Races, ${at}, in Juniper Launcher`,
    `Races, ${at}, in rowan\\main`, `Races, ${at}, played with birch, in a Play once folder`, "A save from a folder"]);
  // A search that is not through yet says so, in the menu and in the setup's list.
  const says = () => world.under(world.document.getElementById("modalBack"))
    .filter(el => el.tag === "p" && !el.hidden && /still looking for saves/.test(wordsOf(el).join(""))).length;
  assert.strictEqual(says(), 0);
  world.answers["/api/runners/alder/playthrough"] = savesOf({}, {found, looking: true});
  world.RB.closeModal();
  await world.press("Play");
  assert.strictEqual(says(), 1);
  world.RB.closeModal();
  await world.press("Main save");
  assert.deepStrictEqual(asked.filter(path => /playthrough/.test(path)).map(path => path.split("/").pop()),
    ["playthrough?look=1", "playthrough?look=1", "playthrough?look=0"]);
});

test("Play: backups that can be read come first, those of a damaged save say so, and settings that go back too", () => {
  const RB = load(["app.js", "views/runners.js"]);
  const one = (id, hour, damaged) => ({id, utc: `2026-12-26T${hour}:00:00Z`, runner: null, damaged,
                                       newest: slotOf("Free Roam", 25)});
  const main = savedOf("The Bridge", 27, {backups: [one("B3", 12, true), one("B2", 11, false), one("B1", 10)]});
  const own = savedOf("The Bridge", 27, {newest: null, backups: [one("A1", "09")]});
  const from = state => RB.playChoices(state, "alder").find(item => item.id === "back").from;
  assert.deepStrictEqual(plain(from(savesOf({main, own, choice: "main"})).map(item => [item.save, item.start.backup])),
    [["main", "B2"], ["main", "B1"], ["main", "B3"], ["own", "A1"]]);
  const [good, , bad, mine] = from(savesOf({main, own, choice: "main"}));
  assert.deepStrictEqual([good, bad, mine].map(item => item.words.split(": ")[0]),
    [`Main save. Backup of ${RB.stamp("2026-12-26T11:00:00Z")}`,
     `Main save. Backup of ${RB.stamp("2026-12-26T12:00:00Z")}, damaged`,
     `alder's own save. Backup of ${RB.stamp("2026-12-26T09:00:00Z")}`]);
  assert.deepStrictEqual([/Each runner keeps its settings\.$/.test(good.hint),
    /The settings of alder go back too\.$/.test(mine.hint)], [true, true]);
  assert.match(RB.playChoices(savesOf({own, choice: "own"}), "alder")[0].detail,
    /^No save is in it now, but it has backups\./);
});

/** The Runners tab with a runner whose Play menu is open; `state`: what rbench says of the saves. */
async function playMenu(state) {
  const world = await updating(), posted = [];
  const back = () => world.under(world.document.getElementById("modalBack"));
  world.answers["/api/runners/alder/playthrough"] = body => {
    if (!body) return world.saves;
    posted.push(body);
    return body.action === "play" ? {task: "T1"} : {};
  };
  Object.assign(world, {saves: state, posted, menu: back,
    inMenu: words => back().find(el => el.tag === "button" && wordsOf(el).join("") === words),
    pick: async words => {
      const label = back().find(el => el.tag === "label" && wordsOf(el)[0] === words);
      label.children[0].heard.change[0]();
      await settle();
      return label.parentNode;
    }});
  await world.press("Play");
  return world;
}

test("Play: Play and Enter go on with the save, and the keys are on the button for it", async () => {
  const world = await playMenu(savesOf({main: savedOf("The Bridge", 27), choice: "main"}));
  assert.strictEqual(world.document.activeElement, world.inMenu("Play"));
  assert.deepStrictEqual(world.menu().filter(el => el.tag === "div" && / UTC$/.test(el.attrs.title || ""))
    .map(el => [wordsOf(el).join("").split(", last")[0], el.attrs.title]),
    [["The Bridge, 2026-12-27 21:00", "2026-12-27 20:00 UTC"]]);
  world.inMenu("Play").heard.click[0]();
  await settle();
  assert.deepStrictEqual(plain(world.posted),
    [{main: "M1", action: "play", build: "v1.0.0", save: "main", start: null}]);
  assert.deepStrictEqual([world.menu().length, linesWith(world, "Play: alder")], [0, ["Play: alder: running"]]);
});

test("Play: Enter on a choice plays it, and the menu says which main save it showed, also when none", async () => {
  const world = await playMenu(savesOf());
  const row = await world.pick("Start a new game");
  world.under(row).find(el => el.tag === "input").heard.keydown[0]({key: "Enter"});
  await settle();
  assert.deepStrictEqual(plain(world.posted),
    [{main: null, action: "play", build: "v1.0.0", save: "main", start: "new"}]);
});

test("Play: a menu whose answer comes late does not open over what the user went on to", async () => {
  const world = await updating();
  world.answers["/api/runners"] = [world.card("alder", ["v1.0.0"], null), world.card("birch", ["v1.0.0"], null)];
  await world.openAgain();
  const {get} = world.RB.api, open = [], waiting = {};
  world.RB.api.get = path => !/\/playthrough(\?|$)/.test(path) ? get(path)
    : new Promise(done => { waiting[path.split("/")[3]] = done; });
  const titles = () => world.under(world.document.getElementById("modalBack")).filter(el => el.tag === "h1")
    .flatMap(wordsOf);
  const press = async id => {
    const card = world.cards()[["alder", "birch"].indexOf(id)];
    world.button("Play", card).heard.click[0]({});
    await settle();
  };
  const answer = async id => { waiting[id](savesOf()); await settle(); open.push(titles().join()); };
  await press("alder");
  await press("birch");                                               // the newer press counts, whichever answers first
  await answer("alder");
  await answer("birch");
  world.RB.closeModal();
  await press("alder");
  world.RB.modal(world.RB.h("div", null, world.RB.h("h1", null, "Another")));
  await answer("alder");
  world.RB.closeModal();
  await press("alder");
  world.window.location.hash = "#/settings";
  await answer("alder");
  assert.deepStrictEqual(open, ["", "Play birch", "Another", ""]);
});

test("Play: another save says what becomes of the main save, and a folder is looked at when it is picked", async () => {
  const backups = [{id: "B1", utc: "2026-12-26T10:00:00Z", runner: null, newest: slotOf("Free Roam", 25)}];
  const world = await playMenu(savesOf({main: savedOf("The Bridge", 27, {backups}), choice: "main"},
    {earlier: [{id: "E1", runner: null, newest: slotOf("First", 9)}]}));
  const kept = () => world.menu().filter(el => !el.hidden && el.tag === "p" && /stays whole/.test(el.textContent));
  assert.strictEqual(kept().length, 0);
  const row = await world.pick("Play another save");
  assert.match(kept()[0].textContent, /The Bridge.*stays whole as an earlier main save/);
  await world.pick("Go back to a backup");
  assert.strictEqual(kept().length, 0, "a backup takes nothing's place");
  await world.pick("Play another save");
  const list = world.under(row).find(el => el.tag === "select");
  assert.deepStrictEqual(list.children.map(el => el.attrs.title), ["2026-12-09 20:00 UTC", undefined]);
  list.value = "1";
  list.heard.change[0]();
  const said = () => world.under(row).filter(el => /break mt6/.test(el.attrs.class)).map(el => el.textContent);
  const press = async words => {
    world.inMenu(words).heard.click[0]();
    for (let i = 0; i < 6; i++) await settle();
  };
  world.answers["/api/dialog/folder"] = {path: null};
  await press("Play");                                            // no folder yet: it asks for one, and none is picked
  assert.deepStrictEqual(world.posted, []);
  const {post} = world.RB.api;
  world.RB.api.post = async (path, body) => {
    if (path === "/api/setup/save" && body.folder === "C:\\x\\none") {
      throw Object.assign(new Error("no save"), {code: "not_found"});
    }
    if (path === "/api/setup/save" && body.folder === "C:\\x\\two") {
      throw Object.assign(new Error("there is more than one save in C:\\x\\two"), {code: "refused"});
    }
    return post(path, body);
  };
  world.answers["/api/dialog/folder"] = {path: "C:\\x\\none"};
  await press("Browse");
  assert.match(said()[0], /^No save was found in C:\\x\\none\./);
  world.answers["/api/dialog/folder"] = {path: "C:\\x\\two"};
  await press("Play");                                            // no save there, so it asks again
  assert.deepStrictEqual([said()[0], world.posted.length], ["There is more than one save in C:\\x\\two.", 0]);
  await press("Play");
  assert.strictEqual(world.posted.length, 0);
  world.answers["/api/dialog/folder"] = {path: "C:\\x\\old"};
  world.answers["/api/setup/save"] = {slots: [slotOf("Races", 8)], folder: "C:\\x\\old\\data"};
  await press("Browse");
  assert.match(said()[0], /^Races, .*, in C:\\x\\old\./);
  await press("Play");
  assert.deepStrictEqual(plain(world.posted),
    [{main: "M1", action: "play", build: "v1.0.0", save: "main", start: {folder: "C:\\x\\old"}}]);
});

/** What GET .../playthrough says after a session of `runner` that lost a slot, and the title of its line. */
const lostOf = (runner, backup) => ({runner, backup, utc: "2026-12-27T21:00:00Z", damaged: [],
                                     lost: [Object.assign({slot: true}, slotOf("Free Roam", 25))]});
const LOST = "Since a session with alder a save is missing in your main save";
const DONE = "Your save is as it was before that session";

test("Play: a session that left the save worse is said in the menu, one press goes back", async () => {
  const bad = savesOf({main: savedOf("The Bridge", 27, {trouble: lostOf("alder", "B1")}), choice: "main"});
  const world = await playMenu(bad);
  const said = () => wordsOf(world.menu()[0]).filter(line => line === LOST).length;
  assert.strictEqual(said(), 1);
  assert.deepStrictEqual(world.under(world.menu()[0]).filter(el => el.tag === "time")
    .map(el => [wordsOf(el)[0], el.attrs.title]),
    [["2026-12-25 21:00", "2026-12-25 20:00 UTC"], ["2026-12-27 22:00", "2026-12-27 21:00 UTC"]]);
  assert.strictEqual(world.document.activeElement, world.inMenu("Play"), "it does not take the keys");
  const {post} = world.RB.api;
  world.RB.api.post = (path, body) => {
    world.saves = savesOf({main: savedOf("The Bridge", 27), choice: "main"});
    return post(path, body);
  };
  world.inMenu("Go back").heard.click[0]();
  await settle();
  assert.deepStrictEqual(plain(world.posted), [{main: "M1", action: "restore", save: "main", backup: "B1"}]);
  assert.deepStrictEqual([said(), world.toasts], [0, ["good: " + DONE]]);
});

test("Play: a session that left the save worse is said in its box, until the save is played or put back", async () => {
  const saves = (trouble, title) => savesOf({main: savedOf(title || "The Bridge", 27, {trouble}), choice: "main"});
  const world = await playMenu(saves(null)), trouble = lostOf("alder", "B1");
  world.RB.closeModal();
  const ended = async task => {
    world.saves = saves(trouble);
    world.toasts.length = world.posted.length = 0;
    world.say("task_started", {task, kind: "play", runner: "alder"});
    await world.time.tick(100);
    await world.ends(task, "ok", null, {runner: "alder", save: "main", trouble});
    assert.deepStrictEqual([world.toasts, linesWith(world, LOST)], [["warn: " + LOST], [LOST]]);
  };
  await ended("T7");
  await world.openAgain();                                        // the page is loaded again: it still holds
  assert.deepStrictEqual(linesWith(world, LOST), [LOST]);
  await world.press("Go back");
  assert.deepStrictEqual(plain(world.posted), [{main: "M1", action: "restore", save: "main", backup: "B1"}]);
  assert.deepStrictEqual([linesWith(world, LOST), linesWith(world, DONE)], [[], [DONE]]);
  for (const now of [null, lostOf("birch", "B2")]) {              // gone back since, or another session played on
    world.saves = saves(now);
    await world.openAgain();
    assert.deepStrictEqual([linesWith(world, "Play: alder"), linesWith(world, "session with")],
      [["Play: alder: ok"], []]);
  }
  world.RB.dismissTask("T7");
  await world.openAgain();
  await ended("T8");
  world.saves = saves(lostOf("birch", "B2"));                     // the box stood there meanwhile: nothing is done
  await world.press("Go back");
  assert.deepStrictEqual([world.posted, linesWith(world, LOST), linesWith(world, "Nothing was done").length],
    [[], [], 1]);
  world.RB.dismissTask("T8");
  await world.openAgain();
  await ended("T9");
  await world.press("Play");                                      // and the next play takes it away
  world.inMenu("Play").heard.click[0]();
  await settle();
  assert.deepStrictEqual(linesWith(world, LOST), []);
});

test("Play: what is said of a save that is damaged, of one that is missing too, and of a part that is no slot", () => {
  const RB = load(["app.js", "views/runners.js"]);
  const lost = lostOf("alder", "B1").lost, part = {title: "Player", utc: null, slot: false};
  // As the line shows them, each time as the PC's own.
  const words = (more, save, id) => RB.troubleWords(Object.assign(lostOf("alder", "B1"), {lost: []}, more), save, id)
    .map(text => wordsOf(RB.h("p", null, RB.said(text))).join(""));
  const back = "\"Go back\" makes it what it was on 2026-12-27 22:00, before that session.";
  const [title, detail] = words({damaged: lost}, "own", "birch");
  assert.strictEqual(title, "A session with alder left birch's own save damaged");
  assert.strictEqual(detail, `Cannot be read any more: Free Roam, 2026-12-25 21:00. ${back} `
    + "The settings of birch go back too. What is there now is kept as a backup.");
  const both = words({damaged: lost, lost: [Object.assign({slot: true}, slotOf("Harbour", 20))]}, "main", "birch");
  assert.strictEqual(both[0], "A session with alder left your main save damaged");
  assert.match(both[1], /^Cannot be read any more: Free Roam, .*\. Missing: Harbour, /);
  assert.ok(![both[1], words({lost: [part]}, "main", "birch")[1]].some(text => /all is well|settings/.test(text)));
  assert.match(words({lost: [part]}, "main", "birch")[1], /^A part that the game needs is missing/);
  assert.match(words({lost: [part, ...lost]}, "main", "birch")[1], /Free Roam.*A part that the game needs/);
});

test("Main save, under More: the backups of the main save and of the runner's own, each put back where it belongs",
  async () => {
    const kept = (id, runner) => ({backups: [
      {id, runner, utc: "2026-12-26T10:00:00Z", bytes: 1000, newest: slotOf("Free Roam", 25)}]});
    const world = await playMenu(savesOf({choice: "main", main: savedOf("The Bridge", 27, kept("B1", "spruce")),
                                          own: savedOf("Harbour", 18, kept("B2", "alder"))}));
    world.RB.closeModal();
    const press = async (words, last) => {
      const all = world.menu().filter(el => el.tag === "button" && wordsOf(el).join("") === words);
      all[last ? all.length - 1 : 0].heard.click[0]();
      for (let i = 0; i < 6; i++) await settle();
    };
    const [slot, saved] = [slotOf("Free Roam", 25), world.RB.stamp("2026-12-25T20:00:00Z")];
    for (const [last, save, backup] of [[false, "main", "B1"], [true, "own", "B2"]]) {
      await world.press("Main save");
      assert.deepStrictEqual(world.menu().flatMap(wordsOf).filter((line, i, all) => line.startsWith(slot.title)
        && all.indexOf(line) === i), [`Free Roam, ${saved}, played with spruce`, `Free Roam, ${saved}`]);
      // Pointed at, a line says its time in UTC, as the folder of a backup has it.
      assert.deepStrictEqual(world.menu().filter(el => / UTC$/.test(el.attrs.title || "")).map(el => el.attrs.title),
        ["27 20:00", "26 10:00", "25 20:00", "18 20:00", "26 10:00", "25 20:00"].map(at => `2026-12-${at} UTC`));
      await press("Restore", last);                               // asked first, in a dialog over this one
      await press("Restore", true);
      assert.deepStrictEqual(plain(world.posted.splice(0)), [{main: "M1", action: "restore", save, backup}]);
      assert.strictEqual(world.menu().length, 0);
    }
    const gone = Object.assign(kept("B2", "alder"), {newest: null});
    world.saves = savesOf({choice: "own", own: savedOf("Harbour", 18, gone)});
    await world.press("Main save");
    assert.ok(world.menu().flatMap(wordsOf).includes("No save is in it now, but it has backups"));
    world.RB.closeModal();
    world.saves = savesOf();
    await world.press("Main save");
    assert.strictEqual(world.toasts.pop(),
      "info: There is no main save yet, and alder has none of its own. Play makes one.");
  });

/** The Runners tab with one runner, whose launcher rbench knows (`known`) or not. world.next: the answers of its
    launcher's route, by action; world.posted: what it was asked; world.said(): the open dialog, a line for each
    paragraph, its last line the buttons. */
async function launching(known, next) {
  const world = await updating(), posted = [];
  world.answers["/api/runners"] = () => [Object.assign(world.card("alder", ["v1.0.0"], null), {launcher: world.known})];
  world.answers["/api/runners/alder/launcher"] = body => { posted.push(body); return world.next[body.action]; };
  const back = () => world.under(world.document.getElementById("modalBack"));
  const words = el => wordsOf(el).join("");
  Object.assign(world, {known, next, posted, back,
    inDialog: label => back().find(el => el.tag === "button" && words(el) === label),
    said: () => {
      const buttons = back().filter(el => el.tag === "button").map(words).join(", ");
      return back().filter(el => ["h1", "p"].includes(el.tag)).map(words).concat(buttons || []);
    },
    answer: async label => {
      world.inDialog(label).heard.click[0]({});
      for (let i = 0; i < 6; i++) await settle();
    }});
  await world.openAgain();
  return world;
}

/** What rbench found (the route's `ask`), with what a test puts in; a launcher in the zip, or a file of its own. */
const askOf = more => ({opened: null, ask: Object.assign({offer: null, why: "found", detail: null, tag: "v1.2.0",
  gone: null, renamed: false, copy: false, older: false}, more)});
const programOf = (program, more) => Object.assign({program, name: program.split("/").pop(), bytes: 22400000,
                                                    named: true}, more);
const inZip = (...programs) => ({kind: "zip", tag: "v1.2.0", programs, bytes: 161000000, hosts: null, checked: true,
                                 sized: true, take: {build: "rel-v1.2.0-1"}});
const ownFile = (more, ...programs) => Object.assign(inZip(...programs), {kind: "file", bytes: null,
                                                                          take: {tag: "v1.2.0"}}, more);
const LAUNCHER = programOf("alder-win64/alder-launcher.exe");
const UNPACKS = "rbench unpacks the whole release once more (161.0 MB), into a folder for the launcher alone, because "
  + "launchers change files beside them. Your builds here stay as they are.";
const HAVE_ONE = "Do you use this launcher on this PC already? Then press \"Use the one I have\": a second copy could "
  + "change the settings of yours.";
const NOT_OURS = "It is a program of the runner's own project, not a part of rbench, and Windows may ask before it "
  + "starts. At its first start it may ask where your game is and download more files. A game you start there plays on "
  + "the launcher's own save, not on your main save.";
const goesToTheBin = (first, last) => first + " launcher you have now goes to the Recycle Bin with everything in its "
  + "folder: its settings, and game files that it put there. It stays when a save is in its folder, or the game file "
  + "that rbench uses." + last;
const REPLACES = goesToTheBin("The", " The new one starts afresh.");
const REPLACES_IF = goesToTheBin("If you choose a program from another folder, the", "");
const OLDER = "older launcher that rbench took from a release goes to the Recycle Bin with everything in its folder: "
  + "its settings, and game files that it put there.";
const CHOOSE = "If you have its launcher on this PC, choose the program (.exe) once. From then on \"Open launcher\" "
  + "starts it where it is.";

test("Open launcher: the one that is known starts with one press, and a message says so", async () => {
  const known = {name: "alder-launcher.exe", tag: "v1.2.0", copy: true};
  const world = await launching(known, {open: {opened: "alder-launcher.exe", again: false}});
  assert.deepStrictEqual(world.under(world.cards()[0]).filter(el => el.tag === "button").map(el => wordsOf(el).join(""))
    .slice(0, 5), ["Update", "Play", "Open launcher", "Builds", "Open folder"]);
  for (const [more, said] of [
    [{}, "good: Started alder-launcher.exe. Its window can take a moment."],
    [{again: true}, "info: alder-launcher.exe is open already. rbench has asked Windows to bring it to the front."],
    [{simulated: true}, "info: Fake mode: alder-launcher.exe would start now. Nothing was started."]]) {
    Object.assign(world.next.open, {again: false}, more);
    await world.press("Open launcher");
    assert.deepStrictEqual([plain(world.posted.splice(0)), world.toasts.splice(0), world.said()],
      [[{action: "open"}], [said], []]);
  }
  // Windows asks, and that takes as long as the user does: no second press, and no word of looking for a launcher.
  let done = null;
  world.next.open = new Promise(resolve => { done = resolve; });
  await world.press("Open launcher");
  await world.press("Open launcher");
  await world.time.tick(5000);
  assert.deepStrictEqual([world.posted.length, world.toasts], [1, []]);
  done({opened: "alder-launcher.exe", again: false});
  await settle();
  assert.strictEqual(world.toasts.length, 1);
});

test("Open launcher: the first press says what the release brings, and only the yes makes it ready", async () => {
  const world = await launching(null, {open: askOf({offer: inZip(LAUNCHER)}), take: {task: "T1"}});
  await world.press("Open launcher");
  assert.deepStrictEqual(world.said(), ["Open alder's launcher?",
    "Release v1.2.0 brings a launcher: alder-launcher.exe.", UNPACKS, HAVE_ONE, NOT_OURS,
    "Use the one I have, Cancel, Open launcher"]);
  assert.strictEqual(world.document.activeElement, world.inDialog("Cancel"), "no start by a second Enter");
  await world.answer("Cancel");
  assert.deepStrictEqual([world.said(), plain(world.posted.splice(0))], [[], [{action: "open"}]]);
  world.next.open = askOf({offer: inZip(programOf("alder.exe", {named: false})), copy: true});
  await world.press("Open launcher");
  assert.deepStrictEqual([world.said()[1], world.said()[4]],
    ["Release v1.2.0 brings a program that looks like its launcher: alder.exe.", REPLACES]);
  await world.answer("Open launcher");
  assert.deepStrictEqual(plain(world.posted.pop()),
    {action: "take", program: "alder.exe", copy: true, older: false, build: "rel-v1.2.0-1"});
  assert.deepStrictEqual([world.said(), linesWith(world, "Launcher of")], [[], ["Launcher of alder: running"]]);
  // Its box has the runner's name of now, like the boxes of the card's other tasks.
  const list = world.answers["/api/runners"];
  world.answers["/api/runners"] = () => list().map(runner => Object.assign(runner, {display_name: "My Alder"}));
  await world.RB.loadRunners();
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Launcher of"), ["Launcher of My Alder: running"]);
  world.answers["/api/runners"] = list;
  // While it is made ready the button takes no press; when that is over it does, and More has the launcher.
  const held = () => ["Open launcher", "Update"].map(label => world.button(label).getAttribute("aria-disabled"));
  world.say("task_started", {task: "T1", kind: "launcher", runner: "alder"});
  await world.time.tick(100);
  assert.deepStrictEqual(held(), ["true", null]);
  world.known = {name: "alder.exe", tag: "v1.2.0", copy: true};
  await world.ends("T1", "ok", "Started alder.exe.", {opened: "alder.exe"});
  assert.deepStrictEqual([held(), world.toasts, world.button("Launcher").classList.contains("hidden")],
    [[null, null], ["good: Launcher of alder: ok. Started alder.exe."], false]);
});

test("Open launcher: of several programs the user picks one, told apart by their folders", async () => {
  const many = [LAUNCHER, programOf("a/alder.exe", {named: false}), programOf("b/alder.exe", {named: false})];
  const world = await launching(null, {open: askOf({offer: inZip(...many)}), take: {task: "T1"}});
  await world.press("Open launcher");
  const list = world.back().find(el => el.tag === "select");
  assert.deepStrictEqual(world.said().slice(1, 3), ["Release v1.2.0 brings more than one program that can be its "
    + "launcher. Pick one; you can change it later under More, Launcher.", UNPACKS]);
  assert.deepStrictEqual(list.children.map(el => wordsOf(el).join("")),
    ["alder-launcher.exe", "a/alder.exe", "b/alder.exe"]);
  assert.strictEqual(world.document.activeElement, list);
  list.value = "2";
  list.heard.change[0]();
  await world.answer("Open launcher");
  assert.deepStrictEqual(plain(world.posted.pop()),
    {action: "take", program: "b/alder.exe", copy: false, older: false, build: "rel-v1.2.0-1"});
  world.next.open = askOf({offer: ownFile({}, programOf("alder-launcher.exe"),
                                          programOf("alder-launcher-beta.exe", {bytes: 5000000}))});
  await settle();
  await world.press("Open launcher");
  assert.strictEqual(world.said()[1], "Release v1.2.0 has more than one launcher as a file of its own. Pick one; you "
    + "can change it later under More, Launcher.");
  assert.deepStrictEqual(world.back().find(el => el.tag === "select").children.map(el => wordsOf(el).join("")),
    ["alder-launcher.exe (22.4 MB)", "alder-launcher-beta.exe (5.0 MB)"]);
});

test("Open launcher: a file of its own is downloaded from the hosts that were read, and what is not checked is said",
  async () => {
    const file = programOf("alder-launcher.exe"), hosts = ["forge.example.org", "files.example.net"];
    const world = await launching(null, {take: {task: "T1"}}), say = async (more, ...programs) => {
      world.next.open = askOf({offer: ownFile(more, ...programs)});
      await world.press("Open launcher");
      const said = world.said();
      await world.answer("Cancel");
      return said;
    };
    const own = "If the launcher asks for the runner's program, let it install one of its own. Do not give it the one "
      + "in rbench's library: it would change what you measure.";
    assert.deepStrictEqual(await say({}, file), ["Open alder's launcher?",
      "Release v1.2.0 has the launcher as a file of its own: alder-launcher.exe (22.4 MB).",
      "rbench downloads it from GitHub and checks it against the SHA-256 that is published for it.", own, HAVE_ONE,
      NOT_OURS, "Use the one I have, Cancel, Download and open"]);
    const from = "rbench downloads it from forge.example.org and files.example.net, and from nowhere else";
    assert.deepStrictEqual((await say({hosts}, file)).slice(2, 5), [
      from + ", and checks it against the SHA-256 that is published for it.",
      "rbench does not check who is behind such a site: add only what you trust.", own]);
    assert.strictEqual((await say({hosts, checked: false}, file))[2],
      from + ". No SHA-256 is published for it, so rbench can check only its size.");
    const unsized = await say({hosts, checked: false, sized: false}, programOf("alder-launcher.exe", {bytes: null}));
    assert.deepStrictEqual(unsized.slice(1, 3), [
      "Release v1.2.0 has the launcher as a file of its own: alder-launcher.exe.",
      from + ". The release gives neither a size nor a SHA-256, so rbench cannot check that the file is the right "
      + "one."]);
    for (const [more, sent] of [[{}, {}], [{hosts}, {hosts}]]) {
      world.next.open = askOf({offer: ownFile(more, file)});
      await world.press("Open launcher");
      await world.answer("Download and open");
      assert.deepStrictEqual(plain(world.posted.pop()),
        Object.assign({action: "take", program: "alder-launcher.exe", copy: false, older: false, tag: "v1.2.0"}, sent));
    }
  });

test("Open launcher: when none is found it says why, and the user can choose the one he has", async () => {
  const world = await launching(null, {});
  for (const [why, more, first] of [
    ["none", {}, "Release v1.2.0 has no launcher that rbench can recognise."],
    ["none", {tag: null}, "Its releases have no launcher that rbench can recognise."],
    ["unknown", {tag: null}, "alder was added as a program, so rbench does not know where to look for its launcher."],
    ["source", {tag: null}, "alder has no build from a release here, and its releases have no launcher as a file of "
      + "its own. To take one out of a release, add that release first: Add runner, Download release."],
    ["no-zip", {}, "rbench no longer has the file of release v1.2.0, so it cannot look into it. Adding that release "
      + "again brings the file back."],
    ["site", {detail: "GitHub's limit is used up until 2026-12-29 23:05 UTC"},
      "rbench could not look for one: GitHub's limit is used up until 2026-12-30 00:05."]]) {
    world.next.open = askOf(Object.assign({why}, more));
    await world.press("Open launcher");
    assert.deepStrictEqual(world.said(), ["No launcher found for alder", first, CHOOSE, NOT_OURS,
                                          "Cancel, Choose the launcher"]);
    await world.answer("Cancel");
  }
  // "Use another" with nothing to offer: a choice takes the place of rbench's copy all the same.
  world.next.open = askOf({why: "no-zip", copy: true});
  await world.press("Open launcher");
  assert.deepStrictEqual(world.said().slice(2, 5), [CHOOSE, REPLACES_IF, NOT_OURS]);
  await world.answer("Cancel");
  // One that stayed then because the game file was in it goes with the next choice, whichever launcher is known now.
  world.next.open = askOf({why: "no-zip", copy: true, older: true});
  await world.press("Open launcher");
  assert.deepStrictEqual(world.said().slice(2, 6), [CHOOSE, REPLACES_IF, "When you choose a program, an " + OLDER,
                                                    NOT_OURS]);
  // Cancel in Windows' dialog leads back to this one.
  world.next.choose = {opened: null};
  await world.answer("Choose the launcher");
  assert.deepStrictEqual([world.said().length, world.toasts], [7, []]);
  world.next.choose = {opened: "my-launcher.exe", again: false};
  world.known = {name: "my-launcher.exe", tag: null, copy: false};
  await world.answer("Choose the launcher");
  assert.deepStrictEqual([world.said(), world.toasts, world.button("Launcher").classList.contains("hidden")],
    [[], ["good: Started my-launcher.exe. Its window can take a moment."], false]);
  assert.deepStrictEqual(plain(world.posted.slice(-2)), [{action: "choose", copy: true, older: true},
                                                         {action: "choose", copy: true, older: true}]);
});

test("Open launcher: one that was chosen is the runner's, also when Windows does not start it", async () => {
  const world = await launching(null, {open: askOf({offer: inZip(LAUNCHER)})}), message = "Windows did not start it.";
  const {post} = world.RB.api, said = "crit: " + message;
  const chosen = async more => {
    world.RB.api.post = async (path, body) => {
      if (body.action !== "choose") return post(path, body);
      throw new world.RB.ApiError(403, {error: Object.assign({code: "refused", message}, more)}, "POST", path);
    };
    await world.press("Open launcher");
    await world.answer("Use the one I have");
    return [world.said()[0], world.toasts.splice(0), world.button("Launcher").classList.contains("hidden")];
  };
  assert.deepStrictEqual(await chosen({}), ["Open alder's launcher?", [said], true],
    "a program that was refused: the user can choose another one");
  world.RB.closeModal();
  world.known = {name: "my-launcher.exe", tag: null, copy: false};
  assert.deepStrictEqual(await chosen({chosen: true}), [undefined, [said], false],
    "no dialog whose other button would take the place of the program that was just chosen");
});

test("Open launcher: one that is gone is said first, and rbench's copy is not given up by one press", async () => {
  const known = {name: "alder-launcher.exe", tag: "v1.2.0", copy: true};
  const world = await launching(known, {
    open: askOf({gone: "alder-launcher.exe", offer: inZip(LAUNCHER)}),
    look: askOf({gone: "alder-launcher.exe", offer: inZip(LAUNCHER), copy: true}),
    choose: {opened: "alder-launcher.exe", again: false}});
  const gone = "rbench does not find alder-launcher.exe where it was. ";
  const maybe = "n update may have given it another name, or a virus scanner may have removed it.";
  await world.press("Open launcher");
  assert.deepStrictEqual(world.said().slice(0, 3), ["Open alder's launcher?", gone + "Its drive may be off, a" + maybe,
                                                    "Release v1.2.0 brings a launcher: alder-launcher.exe."]);
  await world.answer("Use the one I have");
  assert.deepStrictEqual([world.said(), plain(world.posted.pop())],
    [[], {action: "choose", copy: false, older: false}]);
  world.next.open = askOf({gone: "alder-launcher.exe", renamed: true, copy: true});
  await world.press("Open launcher");
  assert.deepStrictEqual(world.said(), ["No launcher found for alder", gone + "A" + maybe,
    "Its folder is still there, with its settings. \"Choose the launcher\" opens it: pick the program there if it has "
    + "another name now.", REPLACES_IF, NOT_OURS, "Look in the release again, Cancel, Choose the launcher"]);
  await world.answer("Look in the release again");
  assert.deepStrictEqual([plain(world.posted.pop()), world.said().slice(0, 2)],
    [{action: "look"}, ["Open alder's launcher?", gone + "A" + maybe]], "its folder is there, so its drive is not off");
});

test("Open launcher: a look that takes a while is said, and its answer does not open over what the user went on to",
  async () => {
    const world = await launching(null, {}), seen = [];
    const press = async meanwhile => {
      let done = null;
      world.next.open = new Promise(resolve => { done = resolve; });
      await world.press("Open launcher");
      await world.time.tick(600);
      assert.deepStrictEqual(world.toasts, []);
      await world.time.tick(200);
      assert.deepStrictEqual(world.toasts.splice(0),
        ["info: Looking for the launcher of alder. That can take a moment."]);
      if (meanwhile) await meanwhile();
      done(askOf({offer: inZip(LAUNCHER)}));
      await settle();
      seen.push(world.said()[0]);
      world.RB.closeModal();
    };
    await press();
    await press(() => { world.RB.modal(world.RB.h("div", null, world.RB.h("h1", null, "Another"))); });
    world.answers["/api/runners/alder/playthrough"] = savesOf();
    await press(() => world.press("Play"));
    await press(() => { world.window.location.hash = "#/settings"; });
    assert.deepStrictEqual(seen, ["Open alder's launcher?", "Another", "Play alder", undefined]);
  });

test("Launcher, under More: which one it is, another one, and none", async () => {
  const world = await launching(null, {look: askOf({offer: inZip(LAUNCHER), older: true}), folder: {}});
  const inMore = () => !world.button("Launcher").classList.contains("hidden");
  assert.strictEqual(inMore(), false, "a runner without a launcher is not nagged about it");
  const open = async (info, left) => {
    world.known = {name: info.name, tag: info.tag, copy: info.copy};
    Object.assign(world.next, {info, remove: {left}});
    await world.openAgain();
    assert.strictEqual(inMore(), true);
    await world.press("Launcher");
    world.known = null;
    world.posted.length = world.toasts.length = 0;
  };
  const save = "A game you start there plays on the launcher's own save. To go on with that save here, quit the game, "
    + "press Play and pick it there.";
  const buttons = "Open folder, Use another, Remove, Close";
  const copied = {name: "alder-launcher.exe", tag: "v1.2.0", copy: true, bytes: 161000000, holds: null, older: false};
  const mine = {name: "my-launcher.exe", tag: null, copy: false, bytes: null, holds: null, older: false};
  await open(mine, "gone");
  assert.deepStrictEqual(world.said(), ["Launcher of alder", "Open launcher starts my-launcher.exe, which you chose on "
    + "this PC. rbench made no copy of it.", save, buttons]);
  await world.answer("Remove");
  const forgotten = "good: rbench has forgotten this launcher. The program stays where it is.";
  assert.deepStrictEqual([plain(world.posted), world.toasts, world.said(), inMore()],
    [[{action: "info"}, {action: "remove", copy: false, older: false}], [forgotten], [], false]);

  await open(copied, "gone");
  assert.strictEqual(world.said()[1], "Open launcher starts alder-launcher.exe from release v1.2.0. It lies in a "
    + "folder of its own (161.0 MB now). Update on the card changes only the builds here. If the launcher cannot "
    + "update itself, \"Use another\" looks for one again.");
  await world.answer("Open folder");
  await world.answer("Use another");
  assert.deepStrictEqual([plain(world.posted), world.said()[0], world.said()[4]],
    [[{action: "folder"}, {action: "look"}], "Open alder's launcher?", "An " + OLDER]);
  await world.answer("Cancel");

  // What stands in the dialog that asks, and what came of the yes. The question lies over the dialog, below it here.
  const goes = ["Remove the launcher?", "Its folder goes to the Recycle Bin with everything in it (161.0 MB now): its "
    + "settings, and game files that it put there."], stays = "It stays on this PC, because ";
  const yourself = "If you want to delete the folder, press Open folder first and do that yourself.";
  const saved = {holds: "save"}, played = {holds: "game"}, older = {older: true};
  const keeps = ["Forget the launcher?", stays + "a save is in its folder. The menu of Play still lists the save. "
    + yourself], too = ([title, text]) => [title, `${text} An ${OLDER}`];
  for (const [info, left, asks, yes, toast] of [
    [copied, "gone", goes, "Remove", "good: Launcher removed"],
    [copied, "kept", goes, "Remove", "warn: The launcher stays on this PC, because its folder could not be moved."],
    [Object.assign({}, copied, saved), "save", keeps, "Forget", "good: rbench has forgotten this launcher. " + stays
      + "a save is in its folder."],
    [Object.assign({}, copied, played), "game", ["Forget the launcher?", stays + "the game file that rbench uses is in "
      + "its folder. " + yourself], "Forget", "good: rbench has forgotten this launcher. " + stays + "the game file "
      + "that rbench uses is in its folder."],
    [Object.assign({}, copied, older), "gone", too(goes), "Remove", "good: Launcher removed"],
    [Object.assign({}, copied, saved, older), "save", too(keeps), "Forget", "good: rbench has forgotten this launcher. "
      + stays + "a save is in its folder."],
    [Object.assign({}, mine, older), "gone", too(["Remove the launcher?", "rbench forgets it, and the program stays "
      + "where it is."]), "Remove", forgotten]]) {
    await open(Object.assign({}, info, {holds: null, older: false}), left);
    world.next.info = info;                             // the folder has changed since the dialog was opened
    await world.answer("Remove");
    assert.deepStrictEqual([world.said().slice(3, 5), plain(world.posted.splice(0))], [asks, [{action: "info"}]],
      "nothing happens before the yes");
    const question = world.back().filter(el => el.tag === "button" && wordsOf(el).join("") === yes).pop();
    question.heard.click[0]({});
    for (let i = 0; i < 6; i++) await settle();
    assert.deepStrictEqual([plain(world.posted), world.toasts, world.said()],
      [[{action: "remove", copy: info.copy && !info.holds, older: info.older}], [toast], []]);
  }
  // Another window has taken another launcher: the dialog says so before anything is asked.
  await open(mine, "gone");
  world.next.info = copied;
  await world.answer("Remove");
  assert.deepStrictEqual([plain(world.posted), world.toasts, world.said().length, world.said()[1].slice(0, 41)],
    [[{action: "info"}, {action: "info"}], [], 4, "Open launcher starts alder-launcher.exe f"]);
});

test("Launcher, under More: when it is gone the keys go to More, and nothing is asked once the dialog is closed",
  async () => {
    const known = {name: "my-launcher.exe", tag: null, copy: false};
    const info = Object.assign({bytes: null, holds: null, older: true}, known);
    const world = await launching(known, {info, remove: {left: "gone"}}), {document} = world;
    const [card] = world.cards(), button = world.button("Launcher", card);
    const now = () => [document.activeElement.textContent, button.classList.contains("hidden")];
    const open = async () => { button.focus(); await world.press("Launcher"); };
    const hears = async () => {
      world.say("runners_changed", {runner: "alder"});
      await world.time.tick(200);
      await settle();
    };
    await open();
    world.next.info = Object.assign({}, info, {older: false});
    world.known = null;
    await world.answer("Remove");
    assert.deepStrictEqual([now(), world.cards()[0] === card], [["More", true], true]);
    // Another window removes it while the dialog is open here: its button stays until it has the keys again.
    world.known = known;
    await hears();
    await open();
    world.known = null;
    await hears();
    assert.strictEqual(button.classList.contains("hidden"), false);
    world.RB.closeModal();
    assert.deepStrictEqual(now(), ["Launcher", false]);
    await world.time.tick(200);
    assert.deepStrictEqual(now(), ["More", true]);
    // "Remove" looks once more into the launcher's folder, which can take a moment.
    world.known = known;
    await hears();
    await open();
    let done = null;
    world.next.info = new Promise(resolve => { done = resolve; });
    await world.answer("Remove");
    world.RB.closeModal();
    done(info);
    await settle();
    assert.deepStrictEqual([world.said(), plain(world.posted.pop())], [[], {action: "info"}]);
    // A runner that comes in while a dialog is open has no such button from the start.
    world.RB.modal(world.RB.h("div"));
    world.answers["/api/runners"] = [world.card("alder", ["v1.0.0"], null), world.card("birch", ["v1.0.0"], null)];
    await hears();
    assert.match(world.button("Launcher", world.cards()[1]).attrs.class, /\bhidden\b/);
  });

test("Remove runner says what becomes of its launcher, before and after", async () => {
  const world = await launching(null, {}), asked = [];
  world.RB.confirm = async (_title, text) => { asked.push(text.split(". ")[1]); return true; };
  const chosen = {name: "x.exe", tag: null, copy: false}, copy = {name: "x.exe", tag: "v1.2.0", copy: true};
  for (const [known, launcher, more] of [
    [null, null, ""], [chosen, "gone", ""], [copy, "gone", ""],
    [copy, "save", ". Its launcher stays on this PC, because a save is in its folder."],
    [copy, "game", ". Its launcher stays on this PC, because the game file that rbench uses is in its folder."],
    [copy, "kept", ". Its launcher stays on this PC, because its folder could not be moved."]]) {
    world.known = known;
    await world.openAgain();
    world.RB.api.del = async () => ({launcher});
    await world.press("Remove runner");
    await settle();
    assert.strictEqual(world.toasts.pop(), "good: Runner removed" + more);
  }
  const none = "Runs made with it keep their results, and your saves and their backups stay on this PC.";
  const goes = "The launcher that rbench took for it goes there too, with everything in its folder, unless a save or "
    + "the game file that rbench uses is in it";
  assert.deepStrictEqual(asked, [none, none, goes, goes, goes, goes]);
});

test("Runners: the end of a launcher's task never starts an update, and a page that is loaded again has its box",
  async () => {
    const world = await launching(null, {}), asked = [];
    world.RB.confirm = async (title, _text, _button, more) => { asked.push(title); await more.act(); };
    world.say("task_started", {task: "T1", kind: "launcher", runner: "alder"});
    await world.time.tick(100);
    assert.deepStrictEqual(linesWith(world, "Launcher of"), ["Launcher of alder: running"]);
    world.asked.length = 0;
    const says = "alder-launcher.exe comes from files2.example.net now, which you were not asked about.";
    world.RB.taskRecord = async () => ({id: "T1", kind: "launcher", runner: "alder", status: "failed", message: says,
                                        result: {hosts: ["files2.example.net"], tag: "v1.2.0"}});
    await world.ends("T1", "failed", says, null);
    assert.deepStrictEqual([asked, world.asked.filter(line => line.includes("/update"))], [[], []]);
    assert.deepStrictEqual([world.toasts, linesWith(world, "Launcher of", says)],
      [["crit: Launcher of alder: failed. " + says], ["Launcher of alder: failed", says]]);
  });

test("Lab testing: a Play there says too that its session left the save worse", async () => {
  const trouble = lostOf("alder", "B1");
  const world = await pressing("lab/test/b1", {"/api/runners": [RUNNERS[0]],
    "/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}},
    "/api/lab/builds": {builds: [{id: "b1", name: "alder", playable: true, testers: 1, wanted: 0}]},
    "/api/runners/alder/playthrough": savesOf({main: savedOf("The Bridge", 27, {trouble}), choice: "main"})});
  world.RB.playMain = async (runner, startTask) => startTask({task: "T1"}, `Play: ${runner.id}`);
  await world.press("Play");
  world.answers["/api/tasks"] = [{id: "T1", kind: "play", runner: "alder", status: "ok",
                                  result: {runner: "alder", save: "main", trouble}}];
  world.streams[0].send({seq: 1, type: "task_started", t: 1, data: {task: "T1", kind: "play", runner: "alder"}});
  world.streams[0].send({seq: 2, type: "task_finished", t: 1, data: {task: "T1", status: "ok", message: null}});
  await world.time.tick(2000);
  await settle();
  assert.strictEqual(linesWith(world, "a save is missing in your main save").length, 1);
});

test("Runners: no toast of a task whose runner was removed meanwhile", async () => {
  const world = await updating();
  world.starts("T1");
  await world.time.tick(100);
  world.answers["/api/runners"] = [];
  await world.RB.loadRunners();
  await world.ends("T1", "failed", "no runner 'alder' in the library", {});
  assert.deepStrictEqual([world.toasts, linesWith(world, "no runner '").length], [[], 1], "the box says it");
});

test("Runners: while an update runs, the card's button takes no second press", async () => {
  const world = await updating();
  const button = () => world.button("Update"), held = () => button().getAttribute("aria-disabled");
  world.answers["/api/runners"].push(world.card("birch", ["v1.0.0"], "v1.1.0"));
  await world.openAgain();
  world.asked.length = 0;
  await world.press("Update");
  world.starts("T1");
  await world.time.tick(100);
  await world.press("Update");
  assert.deepStrictEqual(world.asked.filter(line => line.startsWith("POST")), ["POST /api/runners/alder/update"]);
  assert.deepStrictEqual(world.cards().map(card => world.button("Update", card).getAttribute("aria-disabled")),
    ["true", null], "the other runner's button goes on");
  await world.openAgain();
  assert.strictEqual(held(), "true", "also when the page was opened again");
  await world.ends("T1", "cancelled", "cancelled");
  assert.strictEqual(held(), null);
  world.starts("T2");
  await world.time.tick(100);
  assert.strictEqual(held(), "true");
  world.RB.loadRunners = async () => { throw new Error("no answer"); };
  await world.ends("T2", "ok", null, {});
  assert.strictEqual(held(), null, "also when the list of runners cannot be read then");
});

test("Runners: a task goes on when the dialog it was started in is closed", async () => {
  const world = await updating(), {RB} = world;
  const start = task => world.say("task_started", {task, kind: "download", runner: null});      // it names no runner
  const [before] = world.cards();
  // The dialog is still open when the task ends: the card changes under it.
  RB.modal(RB.h("div"));
  start("T1");
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Download"), [], "the dialog shows its box");
  world.answers["/api/runners"] = [world.card("alder", ["v1.1.0", "v1.0.0"], "v1.2.0")];
  await world.ends("T1", "ok", null, {});
  RB.closeModal();
  await world.time.tick(100);
  assert.deepStrictEqual([badges(world), world.toasts, linesWith(world, "Download")], [["v1.2.0 available"], [], []]);
  // The dialog is closed first.
  RB.modal(RB.h("div"));
  start("T2");
  await world.time.tick(100);
  RB.closeModal();
  await world.time.tick(100);
  assert.deepStrictEqual(linesWith(world, "Download"), ["Download: running"]);
  world.answers["/api/runners"] = [world.card("alder", ["v1.2.0", "v1.1.0", "v1.0.0"], null)];
  await world.ends("T2", "ok", null, {});
  assert.deepStrictEqual([badges(world), world.toasts], [["up to date"], ["good: Download: ok"]]);
  assert.ok(world.cards()[0] === before, "the card is the same one");
});

test("Runners: a newer release with the file of a build is no update, and the page says why", async () => {
  const world = await updating(), {RB} = world, back = world.window.document.getElementById("modalBack");
  const text = "v1.1.0 has the same file as v1.0.0", said = `${text}, which is in your library: nothing was added.`;
  const card = world.card("alder", ["v1.0.0"], null);
  assert.deepStrictEqual(linesWith(world, "Newest release"), []);
  world.answers["/api/runners"] = [Object.assign(card, {update: {checked_utc: "x", kind: null, available: null,
    results: [{kind: "release", available: null, same: "v1.1.0", text}]}})];
  // An offer that was made before: Update finds out.
  await world.press("Update");
  world.starts("T1");
  await world.ends("T1", "ok", said, {runner: "alder", build: "v1.0.0", added: false, same: said});
  assert.deepStrictEqual([badges(world), world.toasts], [["up to date"], [`good: Update of alder: ok. ${said}`]]);
  const words = wordsOf(world.cards()[0]);
  assert.strictEqual(words[words.indexOf("Newest release") + 1], text);
  assert.ok(!world.button("Update").classList.contains("primary"));
  // The same release, added by hand.
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get: () => true});
  world.answers["/api/github/releases"] = {repo: "example/alder", releases: [
    {tag: "v1.1.0", asset: {name: "alder-win64.zip"}, prerelease: false, note: `${text}, which is in your library`}]};
  RB.api.post = async () => ({task: "T2"});
  world.openAddRunner("release", null, {repo: "example/alder"});
  await settle();
  assert.ok(wordsOf(back).includes(`${text}, which is in your library`), wordsOf(back).join(" | "));
  const button = world.under(back).find(el => el.textContent === "Download and add");
  button.heard.click[0]({currentTarget: button});
  await settle();
  world.say("task_started", {task: "T2", kind: "download", runner: null});
  await world.time.tick(700);
  await world.ends("T2", "ok", said, {runner: "alder", build: "v1.0.0", added: false, same: said});
  for (const line of ["alder was already in your library", `${said} You can close this window.`]) {
    assert.ok(wordsOf(back).includes(line), wordsOf(back).join(" | "));
  }
});

test("Runners: what the dialog adds shows on the cards, and what is open there stays", async () => {
  const world = await updating(), {RB} = world, back = world.window.document.getElementById("modalBack");
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get: () => true});
  await world.press("Builds");
  const [before] = world.cards();
  world.answers["/api/github/releases"] = {repo: "example/alder", releases: [
    {tag: "v1.1.0", asset: {name: "alder-win64.zip"}, prerelease: false}]};
  RB.api.post = async () => ({task: "T1"});
  world.openAddRunner("release", null, {repo: "example/alder"});
  await settle();
  const button = world.under(back).find(el => el.textContent === "Download and add");
  button.focus();
  button.heard.click[0]({currentTarget: button});
  await settle();
  world.say("task_started", {task: "T1", kind: "download", runner: null});
  // Its box stands below the button, under the edge of a small window. It comes into sight when the second click of a
  // double click can no longer land on its Cancel, and the keys stay on the button.
  await world.time.tick(500);
  assert.strictEqual(world.inSight.length, 0);
  await world.time.tick(200);
  assert.deepStrictEqual(world.inSight.map(el => linesWith({main: () => el}, "Download of")),
    [["Download of v1.1.0: running"]]);
  assert.ok(world.window.document.activeElement === button);
  world.answers["/api/runners"] = [world.card("alder", ["v1.1.0", "v1.0.0"], null)];
  await world.ends("T1", "ok", null, {runner: "alder", build: "v1.1.0", added: true});
  assert.ok(wordsOf(back).includes("alder is added"), "the name as the cards write it: " + wordsOf(back).join(" | "));
  assert.deepStrictEqual([badges(world), world.toasts], [["up to date"], ["good: Runner added"]]);
  RB.closeModal();
  await world.time.tick(100);
  assert.ok(world.cards()[0] === before, "the page is not drawn again");
  assert.deepStrictEqual(linesWith(world, "(release)"), ["v1.1.0 (release)", "v1.1.0 (release)", "v1.0.0 (release)"]);
});

/** The Runners page with the Add runner dialog on its Download release tab: what is asked and sent, and the dialog. */
async function releases(answers, prefill) {
  const world = await updating(), back = world.window.document.getElementById("modalBack");
  const {get, post} = world.RB.api;
  Object.assign(world.answers, answers);
  Object.defineProperty(world.window.Node.prototype, "isConnected",
    {get() { return world.under(back).concat(world.under()).includes(this); }});
  world.sent = [];
  world.gets = [];
  world.RB.api.get = async path => {
    if (path.startsWith("/api/github/")) world.gets.push(decodeURIComponent(path.slice(12)));
    return get(path);
  };
  world.RB.api.post = async (path, body) => {
    world.sent.push(Object.assign({path}, body));
    return path === "/api/runners" ? {task: "T" + (world.sent.length + 10)} : post(path, body);
  };
  world.openAddRunner("release", null, prefill || null);
  await settle();
  const all = () => world.under(back);
  world.dialog = back;
  world.says = (...some) => wordsOf(back).filter(line => some.some(word => line.includes(word)));
  world.in = words => all().find(el => el.tag === "button" && wordsOf(el).join("") === words);
  world.click = async words => {
    const button = world.in(words);
    assert.ok(button && !button.disabled, `"${words}" can be pressed`);
    button.heard.click[0]({currentTarget: button});
    await settle();
  };
  world.address = () => all().find(el => el.attrs["aria-label"] === "Repository address");
  world.lookUp = async address => { world.address().value = address; await world.click("Look up"); };
  return world;
}
const FORGE = "forge.example.org/example-owner/alder", HUB = "hub.example.net/example-owner/alder";
const ZIP = {name: "alder-win64.zip", size: 34899590, checks: ["SHA256SUMS.txt"]};
const WAY_BACK = "To go back to it, see the end of this window.";
const listed = (repo, ...found) => ({"/api/github/releases": {repo, releases: found.map(([tag, more]) =>
  Object.assign({tag, asset: ZIP, choices: [], in_library: []}, more))}});

test("Add runner: a file of another site comes only from the hosts that the user has read", async () => {
  const answers = Object.assign(listed(FORGE, ["v1.1.0"]),
    {"/api/github/file-hosts": {hosts: ["forge.example.org", "files.example.com"]}});
  const world = await releases(answers);
  let tell = null;
  const {get} = world.RB.api;
  world.RB.api.get = path => path.includes("file-hosts")
    ? new Promise(done => { tell = () => done(get(path)); }) : get(path);
  await world.lookUp("https://" + FORGE);
  assert.deepStrictEqual([world.in("Download and add").disabled, world.says("Asking").length], [true, 1],
    "the site is still asked which hosts they are");
  tell();
  await settle();
  assert.deepStrictEqual(world.gets, ["releases?repo=https://" + FORGE,
    `file-hosts?repo=${FORGE}&tag=v1.1.0&asset=alder-win64.zip`]);
  assert.deepStrictEqual(world.says("forge.example.org", "SHA-256", "trust", "github.com", "(34.9 MB)"), [
    " (34.9 MB)",
    "forge.example.org sends rbench to files.example.com for this file.",
    "rbench checks its size, and its SHA-256 against SHA256SUMS.txt of this release.",
    "rbench does not check who is behind such a site: add only what you trust.",
    "Download and add allows the download of this file from forge.example.org and files.example.com, "
      + "and from nowhere else."]);
  await world.click("Download and add");
  assert.deepStrictEqual(world.sent, [{path: "/api/runners", kind: "release", repo: FORGE, tag: "v1.1.0",
    asset: "alder-win64.zip", hosts: ["forge.example.org", "files.example.com"]}]);
  // At the press the file is on yet another host: the same place asks again, and no failed box is left behind.
  const dismissed = [];
  world.RB.dismissTask = id => dismissed.push(id);
  await world.ends("T11", "failed", "not agreed", {hosts: ["forge.example.org", "new.example.com"], tag: "v1.1.0",
                                                   asset: "alder-win64.zip", site: "forge.example.org"});
  assert.deepStrictEqual(world.says("told before", "new.example.com", "files.example.com", "not agreed"), [
    "The file comes from another host than rbench was told before. ",
    "forge.example.org sends rbench to new.example.com for this file.",
    "Download and add allows the download of this file from forge.example.org and new.example.com, "
      + "and from nowhere else."]);
  assert.deepStrictEqual(dismissed, ["T11"]);
  await world.click("Download and add");
  assert.deepStrictEqual(world.sent[1].hosts, ["forge.example.org", "new.example.com"]);
  await world.ends("T12", "ok", null, {runner: "alder", added: true, unchecked: "the release gives no SHA-256"});
  assert.strictEqual(world.says("in your library").join(),
    "It is in your library. The release gives no SHA-256. You can close this window.");
});

test("Add runner: what one site's download asks is not shown as another site's, looked up meanwhile", async () => {
  const world = await releases(Object.assign(listed(FORGE, ["v1.1.0"]),
    {"/api/github/file-hosts": {hosts: ["forge.example.org"]}}));
  await world.lookUp(FORGE);
  await world.click("Download and add");
  Object.assign(world.answers, listed(HUB, ["v1.1.0"]), {"/api/github/file-hosts": {hosts: ["hub.example.net"]}});
  await world.lookUp(HUB);
  await world.ends("T11", "failed", "not agreed", {hosts: ["forge.example.org", "new.example.com"], tag: "v1.1.0",
                                                   asset: "alder-win64.zip", site: "forge.example.org"});
  assert.deepStrictEqual(world.says("told before", "nowhere else"),
    ["Download and add allows the download of this file from hub.example.net, and from nowhere else."]);
  // It is not silent either: a message, and in the task's box the way back to where the hosts are asked about.
  assert.deepStrictEqual([world.toasts, world.says("not agreed")],
    [[`crit: ${FORGE} v1.1.0 is not added: not agreed. ${WAY_BACK}`], ["not agreed"]]);
  await world.click("Build from source");
  assert.strictEqual(world.says("not agreed").length, 1, "the box stays, whatever is opened next");
  Object.assign(world.answers, listed(FORGE, ["v1.2.0"], ["v1.1.0"]),
    {"/api/github/file-hosts": {hosts: ["forge.example.org", "new.example.com"]}});
  world.gets.length = 0;
  await world.click(`Go back to ${FORGE} v1.1.0`);
  await settle();
  assert.deepStrictEqual(world.gets, ["releases?repo=" + FORGE,
    `file-hosts?repo=${FORGE}&tag=v1.1.0&asset=alder-win64.zip`], "the release it was, not the newest");
  assert.deepStrictEqual(world.says("nowhere else", "not agreed"),
    ["Download and add allows the download of this file from forge.example.org and new.example.com, "
      + "and from nowhere else."]);
});

test("Add runner: the box of a download that failed goes when the same release is tried again, by whatever way",
  async () => {
  const world = await releases(Object.assign(listed("example/alder", ["v1.1.0"], ["v1.0.0"])));
  const dismissed = [];
  world.RB.dismissTask = id => dismissed.push(id);
  await world.lookUp("example/alder");
  await world.click("Download and add");
  world.address().value = "example/bi";
  await world.ends("T11", "failed", "no answer", null);
  await world.lookUp("example/alder");
  const older = world.under(world.window.document.getElementById("modalBack")).filter(el => el.attrs.name === "rel")[1];
  older.heard.change[0]();
  await world.click("Download and add");
  assert.deepStrictEqual([world.says("Download of"), dismissed],
    [["Download of v1.0.0: running", "Download of v1.1.0: failed"], []], "another release: that one is still to do");
  await world.ends("T12", "ok", null, {runner: "alder", build: "old", added: true});
  await world.click("Add another runner");
  await world.lookUp("example/alder");
  await world.click("Download and add");
  assert.deepStrictEqual([world.says("Download of"), dismissed], [["Download of v1.1.0: running"], ["T11"]]);
});

test("Add runner: the same goes for a program that is picked again and a project that is built again", async () => {
  const world = await releases({"/api/runners/inspect": {ok: true, build_id: "x", suggested_name: "Alder"},
    "/api/github/source-plan": body => ({repo: body.repo, ready: true})});
  world.RB.confirm = async () => true;
  const field = name => world.under(world.window.document.getElementById("modalBack"))
    .find(el => el.attrs["aria-label"] === name);
  for (const [tab, name, value, other, add, title] of [
    ["Pick program", "Runner program", "C:\\x\\alder.exe", "C:\\y\\alder.exe", "Add runner", "Adding the runner"],
    ["Build from source", "Repository address", "example/alder", "example/birch", "Build and add", "Source build"]]) {
    const starts = async what => {
      await world.click(tab);
      field(name).value = what;
      await world.click("Check");
      await settle();
      await world.click(add);
      await settle();
    };
    await starts(value);
    await world.click("Download release");
    await world.ends("T" + (world.sent.length + 10), "failed", "it failed", {});
    await starts(other);
    assert.deepStrictEqual(world.says(title), [`${title}: running`, `${title}: failed`], "that is another one");
    await starts(value);
    assert.deepStrictEqual(world.says(title), [`${title}: running`]);
  }
});

test("Add runner: a download that ends does not take the place of what was looked up or picked meanwhile", async () => {
  for (const goesOn of ["looks up", "types", "picks"]) {
    const world = await releases(listed("example/alder", ["v1.1.0"], ["v1.0.0"]));
    await world.lookUp("example/alder");
    await world.click("Download and add");
    world.answers["/api/runners"] = [Object.assign({}, RUNNERS[0], {display_name: "Alder"})];
    if (goesOn === "looks up") {
      Object.assign(world.answers, listed("example/birch", ["v7.0.0"]));
      await world.lookUp("example/birch");
    } else if (goesOn === "types") world.address().value = "example/bi";
    else {
      const [first, second] = world.under(world.window.document.getElementById("modalBack"))
        .filter(el => el.attrs.name === "rel");
      Object.assign(first, {checked: false});
      Object.assign(second, {checked: true}).heard.change[0]();
    }
    await world.ends("T11", "ok", null, {runner: "alder", build: "new", added: true});
    assert.deepStrictEqual([world.says("is added"), world.toasts], [[], ["good: Alder is added"]], goesOn);
    assert.ok(world.in("Download and add"), goesOn);
    assert.deepStrictEqual(world.says("Download of", "v7.0.0"),
      (goesOn === "looks up" ? ["v7.0.0"] : []).concat("Download of v1.1.0: ok"), goesOn);
  }
});

test("Add runner: a download that fails or asks while another tab is open says so, with the way back", async () => {
  const world = await releases(listed("example/alder", ["v1.1.0"], ["v1.0.0"]));
  const all = () => world.under(world.window.document.getElementById("modalBack"));
  const chosen = () => all().filter(el => el.attrs.name === "rel" && el.checked).map(el => el.attrs["aria-label"]);
  const dismissed = [];
  world.RB.dismissTask = id => dismissed.push(id);
  await world.lookUp("example/alder");
  all().find(el => el.attrs.role === "switch").heard.click[0]();
  await settle();
  all().filter(el => el.attrs.name === "rel")[1].heard.change[0]();                    // v1.0.0
  await world.click("Download and add");
  await world.click("Build from source");
  await world.ends("T11", "failed", "no answer. Details: x", {});
  assert.ok(world.in("Build and add"), "the tab that is open now stays");
  assert.deepStrictEqual([world.toasts.splice(0), world.says("Download of", "no answer")],
    [[`crit: example/alder v1.0.0 is not added: no answer. ${WAY_BACK}`],
      ["Download of v1.0.0: failed", "no answer. Details: x"]]);
  await world.click("Pick program");
  assert.ok(world.in("Go back to example/alder v1.0.0"), "whatever is opened next");
  assert.deepStrictEqual(dismissed, [], "until then the page of the runners tells of it too");
  await world.click("Go back to example/alder v1.0.0");
  assert.deepStrictEqual([world.address().value, chosen(), world.says("Download of", "no answer"), dismissed],
    ["example/alder", ["v1.0.0"], [], ["T11"]]);
  assert.strictEqual(world.gets.pop(), "releases?repo=example/alder&pre=1");
  assert.ok(world.window.document.activeElement === world.address());
  // The release holds two programs: the way back leads to the question, and its answer adds the same release.
  await world.click("Download and add");
  await world.click("Pick program");
  await world.ends("T12", "failed", "this release holds several", {choices: ["x64/alder.exe", "arm/alder.exe"]});
  assert.deepStrictEqual(world.toasts.splice(0),
    [`crit: example/alder v1.0.0 is not added: this release holds several. ${WAY_BACK}`]);
  world.gets.length = 0;
  await world.click("Go back to example/alder v1.0.0");
  all().filter(el => el.attrs.name === "program")[1].heard.change[0]();
  await world.click("Add this program");
  assert.deepStrictEqual([world.gets, world.sent.pop()], [[], {path: "/api/runners", kind: "release",
    repo: "example/alder", tag: "v1.0.0", asset: "alder-win64.zip", exe: "arm/alder.exe"}]);
  // One that the user cancelled is no news.
  await world.click("Build from source");
  await world.ends("T13", "cancelled", "cancelled", null);
  assert.deepStrictEqual([world.toasts, world.says("cancelled", "Go back")], [[], []]);
});

test("Add runner: a tab that was left and opened again, with the same filled in, still hears of a failed download",
  async () => {
  const world = await releases(listed("example/alder", ["v1.1.0"]), {repo: "example/alder"});
  await world.click("Download and add");
  await world.click("Build from source");
  await world.click("Download release");
  await world.ends("T11", "failed", "no answer", null);
  assert.deepStrictEqual([world.toasts.length, world.says("no answer")], [1, ["no answer"]]);
});

test("Add runner: a program or a build that fails while another tab is open leads back to what was filled in",
  async () => {
  const world = await releases({"/api/runners/inspect": {ok: true, suggested_name: "Alder"},
    "/api/github/source-plan": {repo: "example/alder", ready: true}});
  const fields = () => world.under(world.window.document.getElementById("modalBack"))
    .filter(el => ["input", "select"].includes(el.tag)).map(el => el.value || "");
  const field = name => world.under(world.window.document.getElementById("modalBack"))
    .find(el => el.attrs["aria-label"] === name);
  await world.click("Pick program");
  field("Runner program").value = "C:\\x\\alder.exe";
  field("Version").value = "1.4.2";
  await world.click("Check");
  await settle();
  await world.click("Add runner");
  await world.click("Build from source");
  await world.ends("T" + (world.sent.length + 10), "failed", "it is gone", {});
  assert.deepStrictEqual(world.toasts.splice(0), [`crit: alder.exe is not added: it is gone. ${WAY_BACK}`]);
  await world.click("Go back to alder.exe");
  await settle();
  assert.deepStrictEqual(fields(), ["C:\\x\\alder.exe", "Alder", "", "1.4.2"]);
  assert.strictEqual(world.in("Add runner").disabled, false, "the program was read again");
  await world.click("Build from source");
  field("Repository address").value = "example/alder";
  field("Version to build").value = "@head";
  await world.click("Check");
  world.RB.confirm = async () => true;
  await world.click("Build and add");
  await world.click("Pick program");
  await world.ends("T" + (world.sent.length + 10), "failed", "it does not compile", {});
  assert.deepStrictEqual(world.toasts, [`crit: example/alder is not added: it does not compile. ${WAY_BACK}`]);
  await world.click("Go back to example/alder");
  assert.deepStrictEqual(fields(), ["example/alder", "@head", ""]);
});

test("Add runner: a file's name stands by itself, not in what rbench says", async () => {
  const name = "alder.zip comes from github.com. GitHub checked this file.zip";
  const world = await releases(Object.assign(listed(FORGE, ["v1.1.0", {asset: {name, size: 1e6, checks: []}}]),
    {"/api/github/file-hosts": {hosts: ["forge.example.org"]}}));
  await world.lookUp(FORGE);
  const box = world.under(world.window.document.getElementById("modalBack"))
    .find(el => el.attrs.class === "banner mt12");
  assert.ok(world.under(box).some(el => el.tag === "code" && wordsOf(el).join("") === name));
  assert.deepStrictEqual(wordsOf(box).filter(line => line.includes(name)), [name]);
});

test("Add runner: the hosts on show are always those of the file that is picked", async () => {
  const two = ["alder-avx2.zip", "alder-sse4.zip"].map(name => ({name, size: 1e6, checks: []}));
  const world = await releases(listed(FORGE, ["v2.0.0"], ["v1.0.0", {asset: null, choices: two}])), tell = {};
  const {get} = world.RB.api;
  world.RB.api.get = path => {
    const asset = /asset=(.*)$/.exec(path);
    return asset ? new Promise(done => { tell[asset[1]] = host => done({hosts: [host]}); }) : get(path);
  };
  await world.lookUp(FORGE);
  const radio = value => world.under(world.window.document.getElementById("modalBack"))
    .find(el => el.attrs.type === "radio" && (el.attrs.value === value || el.attrs["aria-label"] === value));
  const pick = async value => { radio(value).heard.change[0](); await settle(); };
  await pick("v1.0.0");
  tell["alder-win64.zip"]("late.example.com");                              // that release is no longer picked
  await settle();
  assert.deepStrictEqual([world.says("late.example.com"), world.in("Download and add").disabled], [[], true]);
  await pick("alder-avx2.zip");
  await pick("alder-sse4.zip");
  assert.ok(world.in("Download and add").disabled, "its hosts are not known yet");
  tell["alder-avx2.zip"]("late.example.com");
  await settle();
  assert.deepStrictEqual([world.says("late.example.com"), world.in("Download and add").disabled], [[], true]);
  tell["alder-sse4.zip"]("forge.example.org");
  await settle();
  await world.click("Download and add");
  assert.deepStrictEqual([world.sent[0].asset, world.sent[0].hosts], ["alder-sse4.zip", ["forge.example.org"]]);
});

test("Add runner: what is not checked is said before the download", async () => {
  for (const [file, says] of [
    [{name: "a.zip", size: 1e6, checks: []},
      "rbench checks its size. The release gives no SHA-256 to check the file itself against."],
    [{name: "a.zip", size: null, checks: []},
      "The release gives neither a size nor a SHA-256, so rbench cannot check that the file is the right one."]]) {
    const world = await releases(Object.assign(listed(FORGE, ["v1.0.0", {asset: file}]),
      {"/api/github/file-hosts": {hosts: ["forge.example.org"]}}));
    await world.lookUp(FORGE);
    assert.deepStrictEqual(world.says("gives n", "itself.", "(1.0 MB)"),
      (file.size ? [" (1.0 MB)"] : []).concat("This file comes from forge.example.org itself.", says));
  }
});

test("Add runner: a repository on GitHub is asked for and added as ever", async () => {
  const world = await releases(listed("example/alder", ["v1.1.0"]));
  await world.lookUp("example/alder");
  assert.deepStrictEqual(world.gets, ["releases?repo=example/alder"]);
  assert.strictEqual(world.says("from github.com").length, 1);
  await world.click("Download and add");
  assert.deepStrictEqual(world.sent, [{path: "/api/runners", kind: "release", repo: "example/alder", tag: "v1.1.0",
                                       asset: "alder-win64.zip"}]);
});

test("Add runner: another Direct3D 12 runtime that a runner may need is read of before the press", async () => {
  const words = "The program needs version 621 of Microsoft's Direct3D 12 runtime and does not bring it. rbench "
    + "downloads it too: version 1.621.0 (35.6 MB) from api.nuget.org. Licence: Example licence.";
  const found = listed("example/alder", ["v1.1.0"], ["v1.0.0", {asset: null, reason: "it has no zip"}]);
  const world = await releases({
    "/api/runners/inspect": {ok: true, build_id: "x", suggested_name: "Alder", runtime: words},
    "/api/github/source-plan": body => ({repo: body.repo, ready: true, notice: `Notice. ${words}`, runtime: words}),
    "/api/github/releases": Object.assign({runtime: words}, found["/api/github/releases"])});
  world.RB.confirm = async () => true;
  const field = name => world.under(world.dialog).find(el => el.attrs["aria-label"] === name);
  await world.lookUp("example/alder");
  assert.deepStrictEqual(world.says("api.nuget.org"), [words]);
  await world.click("Download and add");
  assert.strictEqual(world.sent.pop().runtime, true);
  const [, second] = world.under(world.dialog).filter(el => el.attrs.name === "rel");
  second.heard.change[0]();
  assert.deepStrictEqual(world.says("api.nuget.org"), [], "nothing is downloaded from this one");
  for (const [tab, name, value, add, says] of [
    ["Pick program", "Runner program", "C:\\x\\alder.exe", "Add runner", words],
    ["Build from source", "Repository address", "example/alder", "Build and add", `Notice. ${words}`]]) {
    await world.click(tab);
    field(name).value = value;
    await world.click("Check");
    assert.deepStrictEqual(world.says("api.nuget.org"), [says]);
    await world.click(add);
    assert.strictEqual(world.sent.pop().runtime, true, tab);
  }
});

test("Add runner: a runtime that was there at the look and is not any more is told of, and the next press agrees",
  async () => {
    const words = "The program needs version 621 of Microsoft's Direct3D 12 runtime. It comes from api.nuget.org.";
    for (const [tab, name, value, look, add] of [
      ["Pick program", "Runner program", "C:\\x\\alder.exe", "Check", "Add runner"],
      ["Download release", "Repository address", "example/alder", "Look up", "Download and add"],
      ["Build from source", "Repository address", "example/alder", "Check", "Build and add"]]) {
      const world = await releases(Object.assign(listed("example/alder", ["v1.1.0"]), {
        "/api/runners/inspect": {ok: true, build_id: "x", suggested_name: "Alder"},
        "/api/runners/leftovers": {leftovers: []},
        "/api/github/source-plan": body => ({repo: body.repo, ready: true, notice: "Notice."})})), read = [];
      world.RB.confirm = async (_title, text) => { read.push(text); return true; };
      await world.click(tab);
      world.under(world.dialog).find(el => el.attrs["aria-label"] === name).value = value;
      await world.click(look);
      await world.click(add);
      const [first] = world.sent.splice(0).slice(-1);
      assert.ok(!("runtime" in first), tab);
      await world.ends("T" + (tab === "Download release" ? 11 : 12), "failed", "You have not agreed to that yet.",
        {runtime: words, again: {}});
      await settle();
      if (tab !== "Build from source") assert.deepStrictEqual(world.says("api.nuget.org"), [words], tab);
      await world.click(add);
      assert.deepStrictEqual(plain(world.sent.pop()), plain(Object.assign({}, first, {runtime: true},
        first.plan ? {plan: Object.assign({}, first.plan, {runtime: words, notice: `Notice. ${words}`})} : {})), tab);
      if (first.plan) assert.deepStrictEqual(read, ["Notice.", `Notice. ${words}`]);
    }
  });

test("Add runner: a release whose files are on another site offers one press to look there", async () => {
  const there = {host: "hub.example.net", repo: HUB, address: "https://" + HUB};
  const why = "release v1.1.0 has no files on forge.example.org: its text says that they are on hub.example.net";
  const world = await releases(listed(FORGE, ["v1.1.0", {asset: null, reason: why, elsewhere: there}]));
  await world.lookUp(FORGE);
  assert.ok(world.in("Download and add").disabled);
  assert.deepStrictEqual(world.says("has no files", "by itself"),
    [`R${why.slice(1)}.`, "rbench does not go there by itself."]);
  assert.deepStrictEqual(world.gets, ["releases?repo=" + FORGE], "nothing is asked there yet");
  Object.assign(world.answers, listed(HUB, ["v1.1.0"]), {"/api/github/file-hosts": {hosts: ["hub.example.net"]}});
  world.in("Look on hub.example.net").focus();
  await world.click("Look on hub.example.net");
  assert.strictEqual(world.window.document.activeElement, world.address(), "the button is gone, the keys stay near");
  assert.deepStrictEqual([world.address().value, world.gets[1]], ["https://" + HUB, "releases?repo=https://" + HUB]);
  await world.click("Download and add");
  assert.deepStrictEqual([world.sent[0].repo, world.sent[0].named_by], [HUB, FORGE],
    "the Lab's list may know it by the first");
  // It fails while another tab is open: the way back knows what led there.
  await world.click("Build from source");
  await world.ends("T11", "failed", "no answer", null);
  await world.click(`Go back to ${HUB} v1.1.0`);
  await settle();
  await world.click("Download and add");
  assert.deepStrictEqual(world.sent[1], world.sent[0]);
  // Another address, typed by the user: what led to the last one is not true of it.
  await world.ends("T12", "failed", "no answer", null);
  Object.assign(world.answers, listed("other.example.org/example-owner/alder", ["v1.1.0"]));
  await world.lookUp("other.example.org/example-owner/alder");
  await world.click("Download and add");
  assert.ok(!("named_by" in world.sent[2]));
});

test("Add runner: a release has the PC's own time, and a dash where the site names none", async () => {
  const world = await releases(listed("example/alder", ["v1.1.0", {date: "2026-12-31T23:30:00Z"}],
                                      ["v1.0.0", {date: null}]));
  await world.lookUp("example/alder");
  const times = world.under(world.document.getElementById("modalBack")).filter(el => el.tag === "time");
  assert.deepStrictEqual(times.map(el => [wordsOf(el)[0], el.attrs.title]),
    [["2027-01-01 00:30", "2026-12-31 23:30 UTC"], ["-", undefined]]);
  assert.deepStrictEqual(world.says("Date", "UTC"), ["Date"]);
});

test("Add runner: a site that rbench cannot ask is refused with the way to a program of one's own", async () => {
  const refusal = {error: {code: "refused", message: "no such site", way: "pick"}};
  const world = await releases({"/api/github/releases": refusal},
    {repo: "other.example.org/some/thing", name: "Thing", wait: true});
  const {get} = world.RB.api;
  world.RB.api.get = async path => { world.status = 403; try { return await get(path); } finally { world.status = 200; } };
  await world.lookUp("https://other.example.org/some/thing");
  assert.strictEqual(world.says("no such site").length, 1);
  await world.click("Pick a program you downloaded");
  assert.strictEqual(world.says("Runner program").length, 1);
  const named = world.under(world.window.document.getElementById("modalBack"))
    .find(el => el.attrs["aria-label"] === "Name");
  assert.strictEqual(named.value || named.attrs.value, "Thing", "the name by which the Lab's list knows it");
});

/** The Add runner dialog on "Find on a site". projects: {site: [what it has]}, which come 50 at a time in the order of
 * the list; world.gets has the requests, world.words the word that each names, world.given() which of them were given
 * up; world.lines() the projects shown, world.count() the line above them. */
async function finder(projects, runners) {
  const world = await releases({}), signals = [];
  world.words = [];
  world.given = () => signals.map(signal => signal.aborted);
  const {get} = world.RB.api, all = () => world.under(world.window.document.getElementById("modalBack"));
  world.trouble = null;
  world.RB.api.get = async (path, signal) => {
    if (!path.startsWith("/api/github/projects?")) return get(path);
    const asked = new URLSearchParams(path.split("?")[1]), page = Number(asked.get("page"));
    signals.push(signal);
    world.words.push(asked.get("word"));
    world.gets.push(["site", "words", "sort", "page"].map(key => asked.get(key)).join(" "));
    if (world.waits) await world.waits;
    if (world.trouble) throw world.trouble;
    const has = projects[asked.get("site")], read = has.slice(50 * (page - 1), 50 * page);
    return {site: asked.get("site"), word: asked.get("words").split(" ").pop(), projects: read, read: read.length,
            total: has.length, more: has.length > 50 * page, fake: world.fake};
  };
  if (runners) world.RB.data.runners = runners;
  world.field = label => all().find(el => el.attrs["aria-label"] === label);
  world.pick = async (label, value) => {
    const field = world.field(label);
    field.value = value;
    field.heard.change[0]();
    await settle();
  };
  world.type = (label, text) => { const field = world.field(label); field.value = text; field.heard.input[0](); };
  world.rows = () => all().find(el => el.tag === "tbody").children;
  world.lines = () => world.rows().map(row => wordsOf(row.children[0].children[0].children[0]).join(""));
  world.count = () => all().find(el => el.attrs["aria-live"] === "polite").textContent;
  world.flip = () => { all().find(el => el.attrs.role === "switch").heard.click[0](); };
  await world.click("Find on a site");
  return world;
}
const HUBS = ["git.gtahub.st", "codefloe.com"];
const projectOf = (name, more) => Object.assign({repo: `${HUBS[0]}/${name}`, address: `https://${HUBS[0]}/${name}`,
  name, about: "", stars: 0, updated_utc: "2026-03-01T10:00:00Z", releases: 1, fork: false, copy: false,
  archived: false}, more);
/** n projects, the newest change first; every which-th one has releases. */
const many = (n, which) => Array.from({length: n}, (_none, i) => projectOf(`x/p${String(i).padStart(3, "0")}`,
  {updated_utc: new Date(Date.UTC(2026, 2, 1) - i * 3600000).toISOString().slice(0, 19) + "Z",
   releases: i % which ? 0 : 2}));

test("Find on a site: nothing is asked before Search, which reads on until there are 50 lines", async () => {
  const world = await finder({[HUBS[0]]: many(230, 2), [HUBS[1]]: many(900, 30)});
  await world.pick("Site", HUBS[1]);
  await world.pick("Order", "stars");
  await world.pick("Order", "updated");
  await world.pick("Site", HUBS[0]);
  assert.deepStrictEqual([world.gets, world.lines().length, world.in("Show more").hidden], [[], 0, true]);
  assert.strictEqual(world.says("asks it nothing before you press Search").length, 1);
  assert.strictEqual(world.says("rbench does not check who is behind such a site: add only what you trust.").length, 1);
  await world.click("Search");
  assert.deepStrictEqual(world.gets, [`${HUBS[0]}  updated 1`, `${HUBS[0]}  updated 2`]);
  assert.strictEqual(world.count(),
    "50 projects, from the first 100 of 230 on git.gtahub.st. 50 without a release are left out.");
  assert.deepStrictEqual([world.lines()[0], world.lines()[49]], ["x/p000", "x/p098"]);
  const [first] = world.rows();
  const more = world.in("Show more");
  more.focus();
  await world.click("Show more");
  assert.strictEqual(world.gets.length, 4);
  assert.ok(world.rows()[0] === first && world.window.document.activeElement === more, "what is there stays");
  await world.click("Show more");
  assert.deepStrictEqual([world.count(), world.gets.length, more.hidden],
    ["115 projects, from the 230 on git.gtahub.st. 115 without a release are left out.", 5, true]);
  assert.ok(world.window.document.activeElement === world.rows()[114].children[4].children[0],
    "the list has ended and the button is gone: the keys go to the last line");
  world.flip();
  assert.deepStrictEqual([world.count(), world.lines().length, world.gets.length],
    ["230 projects, from the 230 on git.gtahub.st.", 230, 5], "what was read is shown, and nothing asked");
  world.flip();
  // A site where few have releases is asked four times at a press, and not to the end of its list.
  await world.pick("Site", HUBS[1]);
  assert.strictEqual(world.gets.length, 5);
  await world.click("Search");
  assert.deepStrictEqual([world.gets.length, world.count()],
    [9, "7 projects, from the first 200 of 900 on codefloe.com. 193 without a release are left out."]);
});

test("Find on a site: what was read stands in the order that was chosen, each project once", async () => {
  // The site puts capital letters first, and its list has moved on by one between the two answers.
  const names = Array.from({length: 49}, (_none, i) => projectOf(`B/${String(i).padStart(2, "0")}`, {stars: i}));
  const list = [projectOf("Z/last", {updated_utc: "2026-02-01T10:00:00Z"}), ...names, projectOf("B/48", {stars: 0}),
    projectOf("a/first", {stars: 30})];
  const world = await finder({[HUBS[0]]: list});
  await world.pick("Order", "name");
  await world.click("Search");
  assert.deepStrictEqual([world.lines().slice(0, 2), world.lines()[49], world.in("Show more").hidden],
    [["B/00", "B/01"], "Z/last", false]);
  await world.click("Show more");
  assert.deepStrictEqual([world.lines().length, world.lines().slice(0, 2), world.lines()[50]],
    [51, ["a/first", "B/00"], "Z/last"]);
  assert.strictEqual(world.count(), "51 projects, from the 52 on git.gtahub.st.");
  await world.pick("Order", "stars");
  assert.deepStrictEqual([world.lines().slice(0, 2), world.gets.length], [["B/48", "B/47"], 2],
    "all of it is here: nothing is asked for, and a line stands where its own figure wants it");
  // Of a longer list the site has the beginning in the new order, and it is asked for that.
  list.push(...many(60, 1));
  world.type("Words to look for", "alder");
  await world.click("Search");
  world.type("Words to look for", "birch");
  await world.pick("Order", "updated");
  assert.deepStrictEqual(world.gets.slice(2), [`${HUBS[0]} alder stars 1`, `${HUBS[0]} alder updated 1`]);
  assert.strictEqual(world.lines()[49], "Z/last", "the oldest one stands last");
});

test("Find on a site: a line says what the project is, in text only", async () => {
  const world = await finder({[HUBS[0]]: [
    projectOf("x/alder", {about: "<b>For</b> Windows", stars: 25, releases: 18}),
    projectOf("x/birch", {fork: true, releases: 0}), projectOf("x/spruce", {copy: true, archived: true})]},
  [{id: "alder", kind: "library", source: {repo: "git.gtahub.st/x/Alder"}},
   {id: "rowan", kind: "library", source: {repo: "forge.example.org/x/rowan"}},
   {id: "juniper", kind: "library", source: {repo: "x/juniper"}}, {id: "picked", kind: "library"}]);
  world.flip();
  await world.click("Search");
  assert.deepStrictEqual(world.rows().map(row => wordsOf(row)), [
    ["x/alder", "in your library", "<b>For</b> Windows", "25", "2026-03-01 11:00", "18", "Look"],
    ["x/birch", "fork", "0", "2026-03-01 11:00", "none", "Look"],
    ["x/spruce", "copy", "archived", "0", "2026-03-01 11:00", "1", "Look"]]);
  assert.deepStrictEqual(world.under(world.rows()[0]).filter(el => ["a", "img"].includes(el.tag)), []);
  assert.deepStrictEqual(world.under(world.rows()[0]).filter(el => el.tag === "time").map(el => el.getAttribute("title")),
    ["2026-03-01 10:00 UTC"]);
  assert.deepStrictEqual(world.field("Site").children.map(option => wordsOf(option).join("")),
    [...HUBS, "forge.example.org", "another site"], "and the sites that runners of the library come from");
  // When the runner is gone, so is its site, and the first one is picked again.
  await world.pick("Site", "forge.example.org");
  world.RB.data.runners = [];
  world.RB.closeModal();
  world.openAddRunner("find");
  await settle();
  await world.click("Search");
  assert.deepStrictEqual([world.field("Site").value, world.gets.pop()], [HUBS[0], `${HUBS[0]}  updated 1`]);
});

test("Find on a site: Look opens the releases of the project, and the list is there when one comes back", async () => {
  const world = await finder({[HUBS[0]]: [projectOf("x/alder"), projectOf("x/birch")]});
  await world.click("Search");
  Object.assign(world.answers, listed(`${HUBS[0]}/x/alder`, ["v1.1.0"]),
    {"/api/github/file-hosts": {hosts: [HUBS[0]]}});
  world.gets.length = 0;
  await world.click("Look");
  assert.deepStrictEqual([world.address().value, world.gets[0]],
    ["https://git.gtahub.st/x/alder", "releases?repo=https://git.gtahub.st/x/alder"]);
  assert.ok(world.window.document.activeElement === world.address(), "the button that was pressed is gone");
  assert.strictEqual(world.says("This file comes from git.gtahub.st itself.").length, 1);
  assert.deepStrictEqual(["Download release", "Find on a site"].map(tab => world.in(tab).attrs["aria-selected"]),
    ["true", "false"]);
  world.gets.length = 0;
  await world.click("Find on a site");
  assert.deepStrictEqual([world.lines(), world.gets], [["x/alder", "x/birch"], []]);
  // Opened anew the dialog has what was typed, and no list of an earlier hour.
  world.type("Words to look for", "alder");
  world.RB.closeModal();
  world.openAddRunner("find");
  await settle();
  assert.deepStrictEqual([world.field("Words to look for").attrs.value, world.lines(), world.gets], ["alder", [], []]);
});

test("Find on a site: what is in the way stands below what was read, and another search takes its place", async () => {
  const world = await finder({[HUBS[0]]: many(120, 1), "forge.example.org": many(900, 30)});
  await world.click("Search");
  world.trouble = new world.RB.ApiError(409, {error: {code: "busy", message: "it was asked too often"}}, "GET", "/x");
  await world.click("Show more");
  assert.deepStrictEqual([world.lines().length, world.says("read on", "too often"), world.in("Show more").hidden],
    [50, ["The list could not be read on", "it was asked too often"], false]);
  world.trouble = null;
  await world.click("Show more");
  assert.deepStrictEqual([world.lines().length, world.says("read on", "too often")], [100, []]);
  // Another site, by its name and the Enter key; without a name nothing is asked.
  world.gets.length = 0;
  await world.pick("Site", "");
  const typed = world.field("Name of the site");
  assert.deepStrictEqual([world.window.document.activeElement === typed, typed.classes()], [true, ""]);
  await world.click("Search");
  assert.deepStrictEqual(world.gets, []);
  world.type("Name of the site", " forge.example.org ");
  world.trouble = new world.RB.ApiError(403, {error: {code: "refused", message: "another kind", way: "pick"}}, "GET",
    "/x");
  typed.heard.keydown[0]({key: "Enter"});
  await settle();
  assert.deepStrictEqual([world.lines().length, world.count(), world.says("listed", "another kind", "The list below")],
    [100, "100 projects, from the first 100 of 120 on git.gtahub.st.", ["The projects could not be listed",
      "another kind", "The list below is what was read before, in the order you chose."]]);
  assert.ok(world.in("Pick a program you downloaded"));
  world.trouble = null;
  // Two presses are one search; a search for something else does not wait for the one before it.
  world.gets.length = 0;
  let tell = null;
  world.waits = new Promise(done => { tell = done; });
  await world.click("Search");
  await world.click("Search");
  assert.deepStrictEqual([world.gets, world.says("Asking")],
    [["forge.example.org  updated 1"],
     ["100 projects, from the first 100 of 120 on git.gtahub.st. Asking forge.example.org..."]]);
  await world.pick("Site", HUBS[0]);
  assert.strictEqual(typed.classes(), "hidden");
  await world.click("Search");
  tell();
  await settle();
  assert.deepStrictEqual([world.gets.length, world.lines().length, world.says("Asking")], [2, 50, []]);
  assert.strictEqual(world.count(), "50 projects, from the first 50 of 120 on git.gtahub.st.");
  // Nor does Show more ask twice for the same lines.
  world.waits = new Promise(done => { tell = done; });
  const more = world.in("Show more");
  assert.strictEqual(more.attrs["aria-disabled"], undefined);
  await world.click("Show more");
  await world.click("Show more");
  assert.deepStrictEqual([world.gets.length, more.attrs["aria-disabled"]], [3, "true"]);
});

test("Find on a site: one search at a time, and none when the dialog is closed", async () => {
  // The browser has six connections to rbench: requests that nobody waits for would keep the whole page waiting.
  const world = await finder({[HUBS[0]]: many(300, 1), [HUBS[1]]: many(300, 9)});
  let tell = null;
  const slow = () => { world.waits = new Promise(done => { tell = done; }); };
  slow();
  for (const words of ["a", "al", "alder"]) {
    world.type("Words to look for", words);
    await world.click("Search");
  }
  await world.pick("Order", "stars");
  assert.deepStrictEqual([world.gets.length, world.given()], [4, [true, true, true, false]]);
  assert.strictEqual(world.count(), "Asking git.gtahub.st...");
  tell();
  await settle();
  assert.deepStrictEqual([world.gets.length, world.given().pop(), world.lines().length], [4, false, 50]);
  slow();
  await world.click("Show more");
  await world.pick("Order", "name");
  assert.deepStrictEqual(world.given().slice(4), [true, false], "Show more is given up too");
  tell();
  await settle();
  // Closed while it reads on, it asks for no further part.
  await world.pick("Site", HUBS[1]);
  slow();
  await world.click("Search");
  world.RB.closeModal();
  assert.deepStrictEqual([world.gets.length, world.given().pop()], [7, true]);
  tell();
  await settle();
  assert.strictEqual(world.gets.length, 7);
  world.openAddRunner("find");
  await settle();
  assert.deepStrictEqual([world.lines(), world.count()], [[], ""]);
});

test("Find on a site: what was read stays until the site has answered", async () => {
  const list = many(120, 1).map((p, i) => Object.assign(p, {stars: i}));
  const world = await finder({[HUBS[0]]: list});
  await world.click("Search");
  const first = world.lines(), [row] = world.rows();
  // The site does not answer in the new order: what is there is put in it, and nothing is lost.
  world.trouble = new world.RB.ApiError(409, {error: {code: "busy", message: "it was asked too often"}}, "GET", "/x");
  await world.pick("Order", "stars");
  assert.deepStrictEqual([world.lines(), world.count(), world.says("listed", "too often", "The list below")],
    [[...first].reverse(), "50 projects, from the first 50 of 120 on git.gtahub.st.",
     ["The projects could not be listed", "it was asked too often",
      "The list below is what was read before, in the order you chose."]]);
  assert.strictEqual(world.in("Show more").hidden, true, "more of it would not be the next ones in this order");
  // Back in the order in which it was read the list is whole: nothing is asked, and Show more goes on.
  await world.pick("Order", "updated");
  assert.deepStrictEqual([world.lines(), world.gets.length, world.says("listed", "too often", "The list below")],
    [first, 2, []]);
  assert.ok(world.rows()[0] === row);
  world.trouble = null;
  await world.click("Show more");
  assert.deepStrictEqual([world.in("Show more").hidden, world.gets[2], world.lines().length],
    [false, `${HUBS[0]}  updated 2`, 100]);
  // The same search again brings new lines, with what the site says now; the keys go to the first of them.
  list.splice(0, 120, ...many(120, 1).map(p => Object.assign(p, {stars: 777})));
  world.rows()[7].children[4].children[0].focus();
  await world.click("Search");
  assert.deepStrictEqual([wordsOf(world.rows()[0]).slice(0, 2), world.gets.length], [["x/p000", "777"], 4]);
  assert.ok(world.window.document.activeElement === world.rows()[0].children[4].children[0]);
  // Of a search that failed another order is asked for anew, whatever the list that stayed holds.
  world.type("Words to look for", "alder");
  world.trouble = new Error("no answer");
  await world.click("Search");
  await world.pick("Order", "stars");
  await world.pick("Order", "updated");
  assert.deepStrictEqual(world.gets.slice(4), ["updated", "stars", "updated"].map(by => `${HUBS[0]} alder ${by} 1`));
  assert.strictEqual(world.lines().length, 50);
});

test("Find on a site: the parts of one list are asked for with one word", async () => {
  const world = await finder({[HUBS[0]]: many(230, 2)});
  world.type("Words to look for", "alder windows");
  await world.click("Search");
  await world.click("Show more");
  assert.deepStrictEqual(world.words, ["", "windows", "windows", "windows"], "the engine names it with the first part");
  await world.click("Search");
  assert.deepStrictEqual(world.words.slice(4), ["", "windows"]);
});

test("a question can be given up: the browser is told, and its connection is free", async () => {
  const told = [], stop = new AbortController();
  const RB = load(["app.js"], {fetch: async (path, init) => {
    told.push([path, init.signal]);
    return {ok: true, status: 200, headers: {get: () => "application/json"}, json: async () => ({})};
  }});
  await RB.api.get("/api/state", stop.signal);
  await RB.api.get("/api/state");
  assert.ok(told[0][1] === stop.signal && told[1][1] === undefined);
});

test("Find on a site: words of its own when nothing or only a part fits", async () => {
  const world = await finder({[HUBS[0]]: []});
  await world.click("Search");
  assert.strictEqual(world.count(), "git.gtahub.st lists no project.");
  world.type("Words to look for", "alder, windows");
  await world.click("Search");
  assert.strictEqual(world.count(), 'git.gtahub.st finds no project for "windows".');
  assert.deepStrictEqual(world.says("Fake mode"), []);
  const some = await finder({[HUBS[0]]: [projectOf("x/alder", {releases: 0})]});
  some.fake = true;
  some.type("Words to look for", "alder windows");
  await some.click("Search");
  assert.strictEqual(some.count(), '0 projects with all your words, from the 1 that git.gtahub.st finds for "windows". '
    + "1 without a release is left out.");
  assert.deepStrictEqual(some.says("Fake mode"), ["Fake mode: a constructed list; no site was asked."]);
});

test("Lab testing: Get it fills in another site's address and asks it nothing before Look up is pressed", async () => {
  const world = await releases(listed(FORGE), {repo: FORGE, wait: true});
  assert.deepStrictEqual([world.address().value, world.gets], [FORGE, []]);
  assert.deepStrictEqual(world.says("when you press Look up").length, 1);
  const switched = world.under(world.window.document.getElementById("modalBack")).find(el => el.attrs.role === "switch");
  switched.heard.click[0]({currentTarget: switched});
  await settle();
  assert.deepStrictEqual(world.gets, [], "nor by the switch for pre-releases");
  await world.click("Look up");
  assert.strictEqual(world.gets.length, 1);
  // The card: what the list names is text to copy, and its runner is known also by the one whose release led to it.
  const build = (id, repo) => (
    {id, name: id, repo, address: repo && "https://" + repo, playable: true, testers: 1, wanted: 0});
  const runner = (id, source) => Object.assign({}, RUNNERS[0], {id, display_name: id, kind: "library", source});
  const lab = await pressing("lab", {"/api/lab/builds": {builds: [
    build("one", FORGE), build("two", "forge.example.org/x/two"), build("three", "example/three")]},
    "/api/runners": [runner("other", {repo: HUB}), runner("mine", {repo: "new.example.com/a/b", named_by: FORGE})]});
  const cards = lab.under().filter(el => el.attrs.class === "card rcard");
  assert.deepStrictEqual(cards.map(card => [lab.under(card).filter(el => el.tag === "a").map(el => el.attrs.href).join(),
    lab.under(card).some(el => el.tag === "button" && wordsOf(el).join("") === "Get it")]),
    [["", false], ["", true], ["https://github.com/example/three", true]]);
  // Of a project that is there from both sites, the one whose build was added last is tested.
  const built = (day, ...tags) => ({default_build: tags[0], builds: tags.map((key, i) => (
    {key, label: key, added_utc: `2026-12-${day - i}T10:00:00Z`}))});
  for (const [first, second, tested] of [[built(10, "v1"), built(20, "v3"), "second"],
                                         [built(22, "v4", "v1"), built(20, "v3"), "first"]]) {
    const twice = await pressing("lab/test/one", {"/api/lab/builds": {builds: [build("one", FORGE)]}, "/api/runs": [],
      "/api/timed": {targets: [], scenes: ["x"], standards: [], seconds: {default: 60}, countdown: {default: 10}},
      "/api/runners": [Object.assign(runner("first", {repo: FORGE}), first),
                       Object.assign(runner("second", {repo: HUB, named_by: FORGE}), second)]});
    assert.deepStrictEqual(linesWith(twice, "Play starts").map(line => line.split(" ")[2]), [tested]);
  }
  // The end of the dialog leads to the test of the build that was asked for, and of no other that was added there.
  for (const [repo, ends] of [["forge.example.org/x/two", ["Close", "Test it now"]],
                              ["codefloe.com/x/two", ["Add another runner", "Done"]]]) {
    const dialog = await releases(Object.assign(listed(repo, ["v1.0.0"]), {"/api/github/file-hosts": {hosts: []},
      "/api/lab/builds": {builds: [build("two", "forge.example.org/x/two")]}}));
    dialog.RB.closeModal();
    dialog.RB.openAddRunner = dialog.openAddRunner;
    dialog.RB.go("lab");
    dialog.RB.render();
    await settle();
    await dialog.press("Get it");
    await dialog.lookUp(repo);
    await dialog.click("Download and add");
    dialog.answers["/api/runners"] = [runner("two", {repo})];
    await dialog.ends("T11", "ok", null, {runner: "two", build: "v1.0.0", added: true});
    const buttons = dialog.under(dialog.dialog).filter(el => el.tag === "button").map(el => wordsOf(el).join(""));
    assert.deepStrictEqual(buttons.slice(-2), ends, repo);
  }
  const opened = [];
  lab.RB.openAddRunner = (tab, _done, filled) => opened.push([tab, filled.repo, filled.wait, filled.name]);
  for (const card of cards.slice(1)) {
    const button = lab.under(card).find(el => el.tag === "button" && wordsOf(el).join("") === "Get it");
    button.heard.click[0]({currentTarget: button});
  }
  assert.deepStrictEqual(plain(opened),
    [["release", "forge.example.org/x/two", true, "two"], ["release", "example/three", false, "three"]]);
});

test("Runners: an update from another host than the last one is asked about, one that is elsewhere shown", async () => {
  const world = await updating(), asked = [];
  const card = Object.assign(world.card("alder", ["v1.0.0"], "v1.1.0"), {source: {kind: "github-release", repo: FORGE,
    address: "https://" + FORGE, hosts: ["forge.example.org", "files.example.com"]}});
  world.answers["/api/runners"] = [card];
  await world.RB.loadRunners();
  const sent = [];
  world.RB.api.post = async (_path, body) => ({task: "T" + sent.push(body)});
  const question = {hosts: ["forge.example.org", "new.example.com"], tag: "v1.1.0", asset: "alder-win64.zip",
                    site: "forge.example.org"};
  for (const [task, agrees] of [["T1", false], ["T2", true]]) {
    world.RB.confirm = async (title, text, _button, more) => {
      asked.push([title, text, wordsOf(more.extra)]);
      if (agrees) await more.act();
    };
    await world.press("Update");
    world.starts(task);
    await world.ends(task, "failed", "not agreed", question);
    assert.deepStrictEqual(linesWith(world, "not agreed"), [], "it is a question, not a failure");
  }
  assert.strictEqual(asked.length, 2);
  world.starts("T3");
  await world.ends("T3", "ok", null, {runner: "alder", added: true});
  assert.deepStrictEqual(plain(asked[0]), ["Download from new.example.com?",
    "The file of the newest release comes from new.example.com now. The last download of alder came from "
    + "forge.example.org and files.example.com. rbench does not check who is behind such a site: add only what you "
    + "trust.", ["alder-win64.zip",
      "Download allows the download of this file from forge.example.org and new.example.com, and from nowhere else."]]);
  assert.deepStrictEqual(plain(sent), [{kind: "release"}, {kind: "release"},
    {kind: "release", tag: "v1.1.0", hosts: ["forge.example.org", "new.example.com"]}]);
  await world.press("Update");
  world.starts("T4");
  await world.ends("T4", "failed", "elsewhere",
    {elsewhere: {host: "hub.example.net", repo: HUB, address: "https://" + HUB}});
  assert.deepStrictEqual(plain(world.dialogs.map(([tab, _done, filled]) => [tab, filled.repo, filled.wait || false])),
    [["release", FORGE, false]]);
  assert.deepStrictEqual(world.toasts, ["good: Update of alder: ok"], "no toast lies on a dialog that says the same");
});

test("Runners: an update that needs another Direct3D 12 runtime asks, and starts again with the yes", async () => {
  const world = await updating(), asked = [], sent = [];
  world.RB.api.post = async (path, body) => ({task: "T" + sent.push([path, body])});
  const question = {runtime: "It comes from api.nuget.org.", again: {kind: "release", tag: "v1.1.0"}};
  for (const [task, agrees] of [["T1", false], ["T2", true]]) {
    world.RB.confirm = async (title, text, button, more) => {
      asked.push([title, text, button]);
      if (agrees) await more.act();
    };
    await world.press("Update");
    world.starts(task);
    await world.ends(task, "failed", "not agreed", question);
    assert.deepStrictEqual(linesWith(world, "not agreed"), [], "it is a question, not a failure");
  }
  assert.deepStrictEqual(plain(asked), Array(2).fill(
    ["Download Microsoft's Direct3D 12 runtime too?", "It comes from api.nuget.org.", "Download"]));
  const update = "/api/runners/alder/update";
  assert.deepStrictEqual(plain(sent), [[update, {kind: "release"}], [update, {kind: "release"}],
    [update, {runtime: true, kind: "release", tag: "v1.1.0"}]]);
  assert.strictEqual(linesWith(world, "Update of alder").length, 1, "the box of the new try");
  // The site has moved its file meanwhile: that is asked too, and the yes to the runtime still holds.
  world.starts("T3");
  await world.ends("T3", "failed", "not agreed", {hosts: ["new.example.com"], tag: "v1.1.0", asset: "alder.zip",
                                                  site: "forge.example.org"});
  assert.deepStrictEqual(plain(sent.pop()),
    [update, {runtime: true, kind: "release", tag: "v1.1.0", hosts: ["new.example.com"]}]);
});

test("Runners: the question about another host stays when its answer is refused", async () => {
  const world = await updating(), {post} = world.RB.api, said = [];
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get: () => true});
  const back = world.document.getElementById("modalBack"), sent = [];
  const inIt = words => world.under(back).find(el => el.tag === "button" && wordsOf(el).join("") === words);
  await world.press("Update");
  world.starts("T1");
  await world.ends("T1", "failed", "not agreed", {hosts: ["new.example.com"], tag: "v1.1.0", asset: "alder.zip",
                                                  site: "forge.example.org"});
  assert.ok(inIt("Download"));
  world.RB.toastError = error => said.push(error.message);
  world.RB.api.post = async () => { throw new Error("a game runs"); };          // Play on another runner, meanwhile
  inIt("Download").heard.click[0]();
  await settle();
  assert.deepStrictEqual([said, wordsOf(back).filter(line => line === "Download from new.example.com?").length],
    [["a game runs"], 1]);
  world.RB.api.post = async (path, body) => { sent.push(body); return post(path, body); };
  world.answers["/api/runners/alder/update"] = {task: "T2"};
  inIt("Download").heard.click[0]();                                            // the game has ended
  await settle();
  assert.deepStrictEqual(plain(sent), [{kind: "release", tag: "v1.1.0", hosts: ["new.example.com"]}]);
  assert.deepStrictEqual([inIt("Download"), linesWith(world, "Update of alder")],
    [undefined, ["Update of alder: running"]]);
});

test("Runners: what ended well a while ago makes room for a new task, what failed stays", async () => {
  const world = await updating(), boxes = () => linesWith(world, "Update of alder", "Play: alder");
  const saves = trouble => savesOf({main: savedOf("The Bridge", 27, {trouble}), choice: "main"});
  world.answers["/api/runners/alder/playthrough"] = () => saves(lostOf("alder", "B1"));
  const over = async (task, kind, status, result) => {
    world.say("task_started", {task, kind, runner: "alder"});
    await world.time.tick(100);
    world.answers["/api/tasks"] = [{id: task, kind, runner: "alder", status, message: null, result}];
    world.streams[0].send({seq: world.RB.live.seq + 1, type: "task_finished", t: 1,
                           utc: new Date(world.time.now()).toISOString(), data: {task, status, message: null}});
    await world.time.tick(100);
    await settle();
  };
  await over("T1", "download", "ok", {});
  await over("T2", "download", "failed", {});
  await over("T3", "play", "ok", {runner: "alder", save: "main", trouble: lostOf("alder", "B1")});
  await world.time.tick(50000);
  await over("T4", "download", "ok", {});
  assert.deepStrictEqual(boxes(), ["Update of alder: ok", "Play: alder: ok", "Update of alder: failed",
                                   "Update of alder: ok"], "within a minute all stay");
  await world.time.tick(30000);
  await over("T5", "download", "ok", {});
  assert.deepStrictEqual(boxes(), ["Update of alder: ok", "Update of alder: ok", "Play: alder: ok",
                                   "Update of alder: failed"], "the save that the Play left damaged is still said");
});

test("Runners: a box that was dismissed stays away when the page is loaded again", async () => {
  const ended = {"/api/tasks": ["T1", "T2"].map(id => ({id, kind: "download", runner: "alder", status: "failed",
    message: id, result: {}, finished_utc: new Date(-20000).toISOString()})), "/api/runners": [RUNNERS[0]]};
  const world = await pressing("runners", ended), boxes = on => linesWith(on, "T1", "T2");
  const drawn = async on => { on.RB.render(); await settle(); await on.time.tick(100); };
  assert.deepStrictEqual(boxes(world), ["T1", "T2"]);
  await world.press("Dismiss");
  assert.deepStrictEqual(boxes(world), ["T2"]);
  world.RB.dismissTask("T2");                                     // rbench took it away for a dialog, not the user
  await drawn(world);
  assert.deepStrictEqual(boxes(world), []);
  const again = await pressing("runners", ended);                 // F5
  assert.deepStrictEqual(boxes(again), ["T1", "T2"]);
  Object.assign(again.kept, world.kept);                          // with what the browser keeps for this window
  await drawn(again);
  assert.deepStrictEqual(boxes(again), ["T2"]);
});

test("Runners: Remove runner speaks of the Recycle Bin only when it is not refused", async () => {
  const world = await updating(), refused = [];
  world.RB.confirm = async () => true;
  world.RB.toastError = error => refused.push(error.message);
  world.RB.api.del = async () => { throw new Error("a game runs"); };
  await world.press("Remove runner");
  await world.time.tick(20000);
  assert.deepStrictEqual([refused, world.toasts], [["a game runs"], []]);
  let done = null;
  world.RB.api.del = () => new Promise(resolve => { done = resolve; });         // its files take a while
  await world.press("Remove runner");
  await world.time.tick(1000);
  assert.deepStrictEqual(world.toasts.map(text => text.slice(0, 23)), ["info: Removing alder: i"]);
  world.answers["/api/runners"] = [];
  world.answers["/api/state"] = {setup_done: true, fake: false, removed: {alder: "My Alder"}};
  done({});
  await settle();
  await world.time.tick(100);
  assert.deepStrictEqual([world.toasts[1], world.cards().length, world.RB.nameOf("alder")],
    ["good: Runner removed", 0, "My Alder"], "what is said of its saves has its name at once");
});

test("Runners: a cleared cache lies in the Recycle Bin, so no room is said to be free", async () => {
  // Live: "4.4 GB freed", and the drive had no more room than before.
  const world = await updating();
  world.RB.confirm = async () => true;
  for (const [bytes, said] of [[4.4e9, "Cache cleared: 4.4 GB. Empty the Recycle Bin to get the space back."],
                               [0, "There was no cache to clear"]]) {
    world.answers["/api/runners/alder/clear-cache"] = {bytes_freed: bytes};
    await world.press("Clear cache");
    await settle();
    assert.strictEqual(world.toasts.pop(), "good: " + said);
  }
  // So does the old folder after a move of the data, which is made for the room as a rule.
  const settings = await pressing("settings", {"/api/settings": {updates: {}, defaults: {}, capture: {}}, "/api/hook": {},
    "/api/runners": [], "/api/setup/welcome": {}, "/api/capture": {}, "/api/vise": {}});
  let asked = "";
  settings.RB.confirm = async (_title, words) => { asked = words; return false; };
  await settings.press("Move");
  assert.ok(asked.includes("then moves the old folder to the Recycle Bin: empty that to get the space back."), asked);
});

test("Play: what is said of the saves of a removed runner has the name it had, and goes on", async () => {
  const world = await updating(), posted = [], trouble = lostOf("gone-2", "B1");
  world.answers["/api/state"] = {setup_done: true, fake: false, removed: {"gone-2": "My Gone"}};
  world.answers["/api/runners/gone-2/playthrough"] = body => {
    if (body) posted.push(body);
    return savesOf({main: savedOf("The Bridge", 27, body ? {} : {trouble, runner: "gone-2"}), choice: "main"});
  };
  await world.RB.refreshState();
  assert.deepStrictEqual([world.RB.nameOf("gone-2"), world.RB.nameOf("gone-2", "of the run"), world.RB.nameOf("other")],
    ["My Gone", "of the run", "other"]);
  assert.strictEqual(world.RB.playChoices(savesOf({main: savedOf("The Bridge", 27, {runner: "gone-2"}),
    choice: "main"}, {runners: [{runner: "gone-2", newest: slotOf("Free Roam", 25)}]}), "alder")[1].from[0].words,
    `My Gone's own save: Free Roam, ${world.RB.stamp("2026-12-25T20:00:00Z")}`);
  world.say("task_started", {task: "T7", kind: "play", runner: "gone-2"});
  await world.time.tick(100);
  await world.ends("T7", "ok", null, {runner: "gone-2", save: "main", trouble});
  assert.deepStrictEqual(linesWith(world, "Play: ", "Since a session"),
    ["Play: My Gone: ok", "Since a session with My Gone a save is missing in your main save"]);
  await world.press("Go back");
  assert.deepStrictEqual(plain(posted), [{main: "M1", action: "restore", save: "main", backup: "B1"}]);
});

test("Runners: a card names the site its runner comes from", async () => {
  const from = (id, repo, more) => Object.assign({}, RUNNERS[0], {id, display_name: id,
    source: {kind: "github-release", repo, address: "https://" + repo},
    builds: [{key: "v1", label: "v1 (release)", kind: "release"}]}, more);
  const gone = {unavailable_since: "2026-01-01T00:00:00Z"};
  const world = await pressing("runners",
    {"/api/runners": [from("alder", FORGE, gone), from("birch", "example/birch", gone)]});
  assert.deepStrictEqual(badges(world), ["no longer on forge.example.org", "no longer on GitHub"]);
  const cards = world.under().filter(el => el.attrs.class === "card rcard");
  assert.deepStrictEqual(cards.map(card => world.under(card).filter(el => el.tag === "a").map(el => el.attrs.href).join()),
    ["", "https://github.com/example/birch"], "only an address on GitHub is opened");
  assert.strictEqual(linesWith(world, FORGE).length, 1);
  const top = world.under(cards[0]).find(el => el.attrs.class === "top");
  assert.ok(!wordsOf(top).includes(FORGE), "the address has the card's whole width, not what the badge leaves of it");
  await world.press("Builds");
  assert.deepStrictEqual(linesWith(world, "example.org release"), ["forge.example.org release"]);
  const {sourceWords} = world.RB;
  assert.deepStrictEqual([sourceWords("release", "a/b"), sourceWords("release"), sourceWords("source", FORGE)],
    ["GitHub release", "GitHub release", "built here"]);
});

test("Runners: the NVIDIA profile is what rbench did, never that none is set", async () => {
  const world = await updating(), says = () => {
    const [card] = world.cards(), facts = wordsOf(card);
    const row = world.under(card).find(el => el.dataset.build === "v1.0.0");
    return [facts[facts.indexOf("NVIDIA profile") + 1], wordsOf(row.children[3]).join(" ")];
  };
  await world.press("Builds");
  assert.deepStrictEqual(says(), ["not set by rbench", "not set by rbench"], "the runner may have set it itself");
  for (const [state, words, kind] of [["set", "set by rbench", "good"], ["nothing_to_do", "nothing to do", "good"],
    ["needs_admin", "not set by rbench", "warn"], ["declined", "administrator prompt declined", "warn"]]) {
    world.RB.confirm = async () => true;
    world.answers["/api/runners/alder/builds/v1.0.0/nvprofile"] = {state, text: "What the runner said."};
    world.answers["/api/runners"] = [Object.assign(world.card("alder", ["v1.0.0"], null),
      {nvprofile: {"v1.0.0": {state}}})];
    await world.press("Apply NVIDIA profile");
    assert.strictEqual(world.toasts.pop(), `${kind}: What the runner said.`);
    await world.openAgain();
    await world.press("Builds");
    assert.deepStrictEqual(says(), [words, words], state);
  }
});

test("Runners: the NVIDIA profile is what the runner says itself, or what another build of its name has", async () => {
  const world = await updating(), says = () => {
    const [card] = world.cards(), facts = wordsOf(card);
    return facts[facts.indexOf("NVIDIA profile") + 1];
  };
  const card = world.card("alder", ["v1.1.0", "v1.0.0"], null);
  const other = {with: "v1.0.0 (release)"};
  for (const [last, words] of [[{state: "set", by: "runner"}, "set"], [{state: "set"}, "set by rbench"],
    [{state: "unset", by: "runner"}, "not set when last asked"], [{}, "not set by rbench"],
    [Object.assign({state: "set", by: "runner"}, other), "set with v1.0.0 (release)"],
    [Object.assign({state: "unset", by: "runner"}, other), "not set when last asked"]]) {
    world.answers["/api/runners"] = [Object.assign({}, card, {nvprofile: {"v1.1.0": last}})];
    await world.openAgain();
    assert.strictEqual(says(), words);
  }
});

/** The builds of the runner alder as the list gives them, of which "old" is said to need nothing. */
const HINT = "rbench has not set it. Windows asks once for administrator rights.";
const HINTED = Object.assign({}, RUNNERS[0], {id: "alder", display_name: "Alder", default_build: "new",
  builds: [{key: "new", label: "v2", nvprofile_hint: HINT}, {key: "old", label: "v1", nvprofile_hint: null}]});
const APPLY = "/api/runners/alder/builds/new/nvprofile";
/** The line that offers the profile, and of it its words and whether it still has the button. */
const offerLine = (world, root) =>
  world.under(root).find(el => el.attrs.class === "check" && wordsOf(el).includes("NVIDIA profile (Alder)"));
const offered = (world, root) => {
  const line = offerLine(world, root);
  return line ? [wordsOf(line).filter(text => text !== "NVIDIA profile (Alder)")[0],
    wordsOf(line).includes("Apply NVIDIA profile")] : null;
};

test("Add runner: its end offers the NVIDIA profile, and says what came of it", async () => {
  const world = await releases(listed("example/alder", ["v1.0.0"]));
  await world.lookUp("example/alder");
  await world.click("Download and add");
  world.answers["/api/runners"] = [HINTED];
  await world.ends("T11", "ok", null, {runner: "alder", build: "new", added: true});
  assert.deepStrictEqual(offered(world, world.dialog), [HINT, true]);
  assert.deepStrictEqual(world.sent.filter(item => item.path === APPLY), [], "nothing is applied before the press");
  world.answers[APPLY] = {state: "declined", text: "The prompt was declined."};
  await world.click("Apply NVIDIA profile");
  assert.deepStrictEqual(offered(world, world.dialog), ["The prompt was declined.", true], "it can be pressed again");
  world.answers[APPLY] = {state: "set", text: "It is set."};
  const page = world.window.document;
  page.activeElement = world.in("Apply NVIDIA profile");
  await world.click("Apply NVIDIA profile");
  assert.deepStrictEqual(offered(world, world.dialog), ["It is set.", false]);
  assert.ok(wordsOf(page.activeElement).includes("It is set."), "the button is gone: the keys go to the line");
  assert.deepStrictEqual(world.toasts.filter(text => text.includes("It is set.")), [], "it is said once");
});

test("Add runner: what the user went on to while a runner came in stays, and a message names the runner", async () => {
  const world = await releases(listed("example/alder", ["v1.0.0"]));
  await world.lookUp("example/alder");
  await world.click("Download and add");
  await world.click("Find on a site");
  world.answers["/api/runners"] = [HINTED];
  await world.ends("T11", "ok", null, {runner: "alder", build: "new", added: true});
  assert.ok(world.in("Search"), "the tab that is open now");
  assert.deepStrictEqual([world.says("is added"), world.toasts.splice(0)],
    [[], ["good: Alder is added. To set its NVIDIA profile, see the end of this window."]]);
  // The offer stands below every tab, and what came of it does too.
  await world.click("Download release");
  assert.deepStrictEqual(offered(world, world.dialog), [HINT, true]);
  world.answers[APPLY] = {state: "set", text: "It is set."};
  await world.click("Apply NVIDIA profile");
  await world.click("Build from source");
  assert.deepStrictEqual(offered(world, world.dialog), ["It is set.", false]);
  // A build that needs none.
  await world.click("Download release");
  await world.lookUp("example/alder");
  await world.click("Download and add");
  await world.click("Find on a site");
  await world.ends("T13", "ok", null, {runner: "alder", build: "old", added: true});
  assert.deepStrictEqual(world.toasts, ["good: Alder is added"]);
});

test("Add runner: closed while the NVIDIA profile is set, a message and the card say what came of it", async () => {
  for (const [state, kind, words] of [["set", "good", "set by rbench"], ["needs_admin", "warn", "not set by rbench"]]) {
    const world = await releases(listed("example/alder", ["v1.0.0"]));
    await world.lookUp("example/alder");
    await world.click("Download and add");
    world.answers["/api/runners"] = [HINTED];
    await world.ends("T11", "ok", null, {runner: "alder", build: "new", added: true});
    const {post} = world.RB.api;
    let answer = null;
    world.RB.api.post = (path, body) => path === APPLY ? new Promise(done => { answer = done; }) : post(path, body);
    await world.click("Apply NVIDIA profile");
    Object.defineProperty(offerLine(world, world.dialog), "isConnected", {value: false});
    world.RB.closeModal();
    await world.time.tick(100);
    world.toasts.length = 0;
    world.answers["/api/runners"] = [Object.assign({}, HINTED, {nvprofile: {new: {state}}})];
    const [card] = world.cards();
    answer({state, text: "What the runner said."});
    await settle();
    assert.deepStrictEqual(world.toasts, [`${kind}: Alder: What the runner said.`]);
    const facts = wordsOf(world.cards()[0]);
    assert.strictEqual(facts[facts.indexOf("NVIDIA profile") + 1], words);
    assert.strictEqual(world.cards()[0], card, "the card is the same one: what has the keys keeps them");
  }
});

test("Add runner: no word of an NVIDIA profile for a build that needs none", async () => {
  const world = await releases(listed("example/alder", ["v1.0.0"]));
  await world.lookUp("example/alder");
  await world.click("Download and add");
  world.answers["/api/runners"] = [HINTED];
  await world.ends("T11", "ok", null, {runner: "alder", build: "old", added: true});
  assert.strictEqual(world.says("in your library").length, 1);
  assert.strictEqual(offered(world, world.dialog), null);
});

/** The boxes on the page of the runners, the newest first: what each says of the NVIDIA profile (null: nothing). */
const boxOffers = world => world.under().filter(el => el.attrs.class === "task").map(box => offered(world, box));
const onPage = world => Object.defineProperty(world.window.Node.prototype, "isConnected",
  {get() { return world.under().includes(this); }});

test("Runners: the box of a task that brought a build offers its NVIDIA profile, once, for as long as it stands",
  async () => {
  const world = await updating(), added = {runner: "alder", build: "new", added: true};
  onPage(world);
  const update = async (task, status, result) => {
    world.starts(task);
    await world.time.tick(100);
    await world.ends(task, status, null, result);
  };
  world.starts("T1");
  await world.time.tick(100);
  world.answers["/api/runners"] = [HINTED];
  await world.ends("T1", "ok", null, added);
  assert.deepStrictEqual(boxOffers(world), [[HINT, true]]);
  await world.openAgain();
  assert.deepStrictEqual(boxOffers(world), [[HINT, true]], "the page was drawn again, and the box with it");
  // Another task of the same build: the newer box has the line. One that failed, and a build without a hint: nothing.
  await update("T2", "ok", Object.assign({}, added, {added: false}));
  assert.deepStrictEqual(boxOffers(world), [[HINT, true], null]);
  await update("T3", "failed", added);
  await update("T4", "ok", {runner: "alder", build: "old", added: true});
  world.say("task_started", {task: "T5", kind: "play", runner: "alder"});
  await world.time.tick(100);
  world.answers["/api/tasks"] = [{id: "T5", kind: "play", runner: "alder", status: "ok", result: added}];
  world.say("task_finished", {task: "T5", status: "ok"});
  await world.time.tick(100);
  assert.deepStrictEqual(boxOffers(world), [null, null, null, [HINT, true], null]);
  // The press: the line says what came of it, and so does the runner's card.
  world.answers[APPLY] = {state: "set", text: "It is set."};
  world.answers["/api/runners"] = [Object.assign({}, HINTED, {nvprofile: {new: {state: "set"}},
    builds: HINTED.builds.map(build => Object.assign({}, build, {nvprofile_hint: null}))})];
  await world.press("Apply NVIDIA profile");
  assert.deepStrictEqual(boxOffers(world), [null, null, null, ["It is set.", false], null]);
  world.say("runners_changed", {runner: "alder"});
  await world.time.tick(200);
  assert.deepStrictEqual(boxOffers(world), [null, null, null, ["It is set.", false], null], "what came of it stays");
  const facts = wordsOf(world.cards()[0]);
  assert.strictEqual(facts[facts.indexOf("NVIDIA profile") + 1], "set by rbench");
  const [, , , box] = world.under().filter(el => el.attrs.class === "task");
  world.under(box).find(el => el.textContent === "Dismiss").heard.click[0]({});
  assert.deepStrictEqual(boxOffers(world), [null, null, null, null], "it goes with its box");
});

test("Runners: what a box offers has the runner's name of now, and goes when the card or another window has done it",
  async () => {
    // The page was drawn anew after such a change, and the boxes with it: now they stay.
    const world = await updating(), {document} = world;
    const unhinted = HINTED.builds.map(build => ({key: build.key, label: "x"}));
    onPage(world);
    const says = () => world.under().filter(el => el.attrs.class === "task").map(box =>
      wordsOf(box).filter(text => text.startsWith("NVIDIA profile (")).join());
    const hears = async (...runners) => {
      world.answers["/api/runners"] = runners;
      world.say("runners_changed", {runner: "alder"});
      await world.time.tick(200);
      await settle();
      return says();
    };
    const update = async task => {
      world.answers["/api/runners"] = [HINTED];
      world.starts(task);
      await world.time.tick(100);
      await world.ends(task, "ok", null, {runner: "alder", build: "new", added: true});
    };
    await update("T1");
    const offer = world.button("Apply NVIDIA profile"), named = Object.assign({}, HINTED, {display_name: "My Alder"});
    offer.focus();
    assert.deepStrictEqual([await hears(named), document.activeElement === offer], [["NVIDIA profile (My Alder)"], true]);
    world.RB.modal(world.RB.h("div"));
    assert.deepStrictEqual(await hears(Object.assign({}, named, {builds: unhinted})), ["NVIDIA profile (My Alder)"],
      "not under a dialog, which may give the keys back to it");
    world.RB.closeModal();
    await world.time.tick(200);
    assert.deepStrictEqual([says(), document.activeElement.textContent], [[""], "Dismiss"]);
    await update("T2");
    assert.deepStrictEqual(says(), ["NVIDIA profile (Alder)", ""]);
    assert.deepStrictEqual(await hears(), ["", ""], "the runner was removed");
  });

test("Runners: that a press in a box did not work is said until the profile is set, on the card or in another window",
  async () => {
    const world = await updating();
    onPage(world);
    const now = state => { world.answers["/api/runners"] = [Object.assign({}, HINTED, {nvprofile: {new: {state}},
      builds: HINTED.builds.map(build => Object.assign({}, build, {nvprofile_hint: null}))})]; };
    const hears = async state => {
      now(state);
      world.say("runners_changed", {runner: "alder"});
      await world.time.tick(200);
      await settle();
      return boxOffers(world);
    };
    world.starts("T1");
    await world.time.tick(100);
    world.answers["/api/runners"] = [HINTED];
    await world.ends("T1", "ok", null, {runner: "alder", build: "new", added: true});
    const press = async (state, text) => {
      world.answers[APPLY] = {state, text};
      now(state);
      await world.press("Apply NVIDIA profile");
      return boxOffers(world);
    };
    const failed = [["It is not set.", true]];
    assert.deepStrictEqual([await press("needs_admin", "It is not set."), await hears("needs_admin")], [failed, failed]);
    for (const state of ["set", "nothing_to_do"]) {
      assert.deepStrictEqual(await hears(state), [null], state);
      world.answers["/api/runners"] = [HINTED];
      await world.openAgain();
      assert.deepStrictEqual(await press("failed", "It is not set."), failed);
    }
    assert.deepStrictEqual([await press("set", "It is set."), await hears("set")],
      [[["It is set.", false]], [["It is set.", false]]], "what the press in the box brought stays");
  });

test("Runners: a box that is gone by then draws no line that would take the answer from the one on show", async () => {
  const world = await updating(), {RB} = world, read = RB.loadRunners, waiting = [];
  onPage(world);
  world.starts("T1");
  await world.time.tick(100);
  world.answers["/api/runners"] = [HINTED];
  RB.loadRunners = () => new Promise(done => waiting.push(() => done(read())));
  await world.ends("T1", "ok", null, {runner: "alder", build: "new", added: true});
  await world.press("Dismiss");
  await read();
  const line = RB.nvidiaLine("alder", "new");                                     // as another tab draws it
  world.main().append(line);
  RB.loadRunners = read;
  for (const answer of waiting) answer();
  await settle();
  world.answers[APPLY] = {state: "set", text: "It is set."};
  world.under(line).find(el => el.tag === "button").heard.click[0]({});
  await settle();
  assert.deepStrictEqual(offered(world), ["It is set.", false]);
});

test("Runners: a dialog that was closed before the download ended leaves the NVIDIA profile to the box", async () => {
  for (const how of ["closed", "open", "gone on", "closed as it ends"]) {
    const closed = how === "closed", shown = how === "open" || how === "gone on";
    const world = await releases(listed("example/alder", ["v1.0.0"]));
    await world.lookUp("example/alder");
    await world.click("Download and add");
    world.say("task_started", {task: "T11", kind: "download", runner: null});
    await world.time.tick(100);
    if (closed) world.RB.closeModal(); else if (how !== "open") await world.click("Build from source");
    await world.time.tick(100);
    world.answers["/api/runners"] = [HINTED];
    if (how === "closed as it ends") {                 // the dialog knows of the end, and reads the runners' names
      const {taskRecord, loadRunners} = world.RB;
      world.RB.taskRecord = async id => {
        const record = await taskRecord(id);
        world.RB.loadRunners = () => { world.RB.loadRunners = loadRunners; world.RB.closeModal(); return loadRunners(); };
        return record;
      };
    }
    await world.ends("T11", "ok", null, {runner: "alder", build: "new", added: true});
    assert.deepStrictEqual([offered(world, world.dialog), boxOffers(world)],
      [shown ? [HINT, true] : null, closed ? [[HINT, true]] : []], how);
    // The page is drawn again: the box of a moment ago is there, and offers nothing that the dialog has offered.
    world.RB.closeModal();
    await world.openAgain();
    assert.deepStrictEqual(boxOffers(world), shown ? [null] : [[HINT, true]], how);
  }
});

test("step 6 of the setup: it offers the NVIDIA profile of the build that is chosen", async () => {
  const world = await pressing("setup/profile", {"/api/runners": [HINTED],
    "/api/setup": {steps: [{id: "profile", title: "Title profile", state: "todo", required: true}]},
    "/api/setup/profile": {containers: [], runners: [{id: "alder", display_name: "Alder", builds: ["new", "old"]}]}});
  const picker = world.under().find(el => el.tag === "select");
  for (const [build, says] of [["new", [HINT, true]], ["old", null], ["new", [HINT, true]]]) {
    picker.value = `alder|${build}`;
    picker.heard.change[0]();
    assert.deepStrictEqual(offered(world), says, build);
  }
  // Another build is looked at while Windows asks: the first one's line, drawn again, says what came of it.
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get() { return world.under().includes(this); }});
  const {post} = world.RB.api;
  let answer = null;
  world.RB.api.post = (path, body) => path === APPLY ? new Promise(done => { answer = done; }) : post(path, body);
  await world.press("Apply NVIDIA profile");
  for (const build of ["old", "new"]) {
    picker.value = `alder|${build}`;
    picker.heard.change[0]();
  }
  answer({state: "set", text: "It is set."});
  await settle();
  assert.deepStrictEqual(offered(world), ["It is set.", false]);
});

test("the Run tab flies a runner's default build, also after an update; one that was picked there stays", async () => {
  const sent = [], of = (...tags) => [Object.assign({}, RUNNERS[0], {default_build: tags[0],
    builds: tags.map(tag => ({key: tag, label: tag}))})];
  const world = await pressing("run", {
    "/api/runners": of("v1"), "/api/settings": {defaults: {}}, "/api/own-settings": {runners: []},
    "/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}},
    "/api/jobs/plan": body => { sent.push(body.runs[0].build); return {ok: true, runs: body.runs, preflight: []}; }});
  const list = () => world.under().find(el => el.attrs["aria-label"] === "alder build");
  /** The runner has these builds now, the default one first: which one the list shows, and which one is planned. */
  const opened = async (...tags) => {
    world.answers["/api/runners"] = of(...tags);
    world.RB.render();
    await settle();
    await world.time.tick(1000);
    return [list().value, sent.pop()];
  };
  assert.deepStrictEqual(await opened("v1"), ["v1", "v1"]);
  assert.deepStrictEqual(await opened("v2", "v1"), ["v2", "v2"], "an update brought v2");
  list().value = "v1";
  list().heard.change[0]();
  assert.deepStrictEqual(await opened("v2", "v1"), ["v1", "v1"], "the older one, to compare");
  assert.deepStrictEqual(await opened("v3", "v2", "v1"), ["v1", "v1"]);
  assert.deepStrictEqual(await opened("v3", "v2"), ["v3", "v3"], "v1 was removed");
  assert.deepStrictEqual(await opened("v4", "v3"), ["v4", "v4"]);
  // The default one, picked in the list after another one was, is no pick by hand ...
  for (const tag of ["v3", "v4"]) {
    list().value = tag;
    list().heard.change[0]();
  }
  assert.deepStrictEqual(await opened("v5", "v4", "v3"), ["v5", "v5"], "the default was picked: it goes with updates");
  // ... nor is one that was made the default since, on the runner's card, while another tab was open.
  list().value = "v4";
  list().heard.change[0]();
  world.RB.go("runners");
  world.answers["/api/runners"] = of("v4", "v5", "v3");
  world.RB.render();
  await world.time.tick(1000);
  world.RB.go("run");
  assert.deepStrictEqual(await opened("v6", "v4", "v5"), ["v6", "v6"], "v4 was the default when the update came");
});

/** A runner of the list with these builds, the default one first. */
const having = (id, ...tags) => Object.assign({}, RUNNERS[0], {id, display_name: id, default_build: tags[0],
  builds: tags.map(tag => ({key: tag, label: tag}))});
/** The Run tab with these runners: world.sent is what was asked to be planned or started, and a plan is what
    world.planned(body) gives. */
async function runTab(...runners) {
  const world = await pressing("run", {
    "/api/runners": runners, "/api/settings": {defaults: {}}, "/api/own-settings": {runners: []},
    "/api/jobs/plan": body => { world.sent.push(body); return world.planned(body); },
    "/api/jobs": body => { world.sent.push(body); return {job: "J1"}; },
    "/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}}});
  world.sent = [];
  world.planned = body => ({ok: true, runs: body.runs, preflight: []});
  await world.time.tick(1000);
  world.by = name => world.under().find(el => el.attrs["aria-label"] === name);
  world.start = () => world.under().find(el => el.tag === "button" && /^Start \d/.test(wordsOf(el).join("")));
  world.change = (name, set) => { Object.assign(world.by(name), set).heard.change[0](); };
  /** The library holds these runners now, and the engine says so. */
  world.now = async (type, ...now) => {
    world.answers["/api/runners"] = now;
    world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data: {task: "T1", status: "ok", runner: "alder"}});
    await world.time.tick(200);
  };
  return world;
}

test("the Run tab shows what an update brought or another window removed, and what was set there stays", async () => {
  const of = having, world = await runTab(of("alder", "v1"), of("birch", "b2", "b1"), of("rowan", "r1"));
  const {RB, by, start, change, now, sent} = world, page = world.window.document;
  let held = null;                                              // while it is a list, plans wait in it
  world.planned = body => new Promise(done => {
    const answers = () => done({ok: true, runs: body.runs, preflight: []});
    if (held) held.push(answers); else answers();
  });
  const builds = () => ["alder", "birch", "rowan"].map(id => by(id + " build")).map(el => el && [el.value,
    ...el.children.map(option => wordsOf(option).join(""))]);
  change("birch build", {value: "b1"});
  change("rowan", {checked: false});
  change("Repeats per runner", {value: "5"});
  Object.assign(by("Label"), {value: "my label"}).heard.input[0]();
  await world.time.tick(1000);
  assert.deepStrictEqual(sent.pop().runs, [{runner: "alder", build: "v1"}, {runner: "birch", build: "b1"}]);
  by("alder build").focus();
  held = [];
  await now("task_finished",
    of("alder", "v2", "v1"), of("birch", "b3", "b2", "b1"), of("rowan", "r1"), of("spruce", "s1"));
  assert.deepStrictEqual(builds(),
    [["v2", "v2 (default)", "v1"], ["b1", "b3 (default)", "b2", "b1"], ["r1", "r1 (default)"]]);
  assert.deepStrictEqual(["alder", "birch", "rowan", "spruce"].map(id => !!by(id).checked), [true, true, false, false]);
  assert.ok(page.activeElement === by("alder build"), "the keys stay on the list");
  await world.time.tick(1000);
  assert.deepStrictEqual([held.length, start().disabled, linesWith(world, "Planning")], [1, true, []],
    "Start waits for the new plan, and the one before stays on the page until then: nothing jumps");
  held.pop()();
  held = null;
  await settle();
  assert.strictEqual(start().disabled, false);
  const {runs, repeats, label} = sent.pop();
  assert.deepStrictEqual([runs, repeats, label],
    [[{runner: "alder", build: "v2"}, {runner: "birch", build: "b1"}], 5, "my label"]);
  // A plan that was on its way when the list changed is that of the build before: Start does not come with it.
  held = [];
  change("Repeats per runner", {value: "3"});
  await world.time.tick(400);
  await now("task_finished",
    of("alder", "v3", "v2"), of("birch", "b3", "b2", "b1"), of("rowan", "r1"), of("spruce", "s1"));
  held.pop()();
  held = null;
  await settle();
  assert.deepStrictEqual([builds()[0][0], sent.pop().runs[0].build, start()], ["v3", "v2", undefined]);
  await now("task_finished",
    of("alder", "v2", "v1"), of("birch", "b3", "b2", "b1"), of("rowan", "r1"), of("spruce", "s1"));
  await world.time.tick(1000);
  // Another build in the place of an older one, and another name, are drawn too.
  const others = world.answers["/api/runners"].slice(1);
  await now("runners_changed", of("alder", "v2", "v0"), ...others);
  assert.deepStrictEqual(builds()[0], ["v2", "v2 (default)", "v0"]);
  await now("runners_changed", Object.assign(of("alder", "v2", "v0"), {display_name: "Alder"}), ...others);
  assert.deepStrictEqual(["Alder", "Alder build", "alder"].map(name => !!by(name)), [true, true, false]);
  await now("runners_changed", of("alder", "v2", "v1"), ...others);
  await world.time.tick(1000);
  // What changes nothing here asks for no new plan.
  sent.length = 0;
  await now("task_finished", ...world.answers["/api/runners"]);
  await world.time.tick(1000);
  assert.strictEqual(sent.length, 0);
  // Nothing changes under a dialog, and what is said on the page is what would fly; it does when the dialog closes.
  RB.modal(RB.h("div"));
  await now("runners_changed", of("alder", "v1"), of("birch", "b3", "b2", "b1"));
  await world.time.tick(1000);
  assert.deepStrictEqual([builds()[0][0], builds()[2][0], sent.length], ["v2", "r1", 0]);
  start().focus();
  RB.closeModal();
  await world.time.tick(200);
  assert.deepStrictEqual([builds()[0], builds()[2]], [["v1", "v1 (default)"], undefined], "v2 and rowan were removed");
  await world.time.tick(1000);
  assert.ok(page.activeElement === start(), "Start has the keys again");
  sent.length = 0;
  start().heard.click[0]({currentTarget: start()});
  await settle();
  assert.deepStrictEqual(sent.map(body => body.runs),
    [[{runner: "alder", build: "v1"}, {runner: "birch", build: "b1"}]]);
});

test("the Run tab: a plan that comes after an update leaves open what is open, and the keys where they are",
  async () => {
  const world = await runTab(having("alder", "v1")), page = world.window.document;
  const list = () => world.under().find(el => el.tag === "summary" && el.textContent === "Run order");
  const own = () => world.under().find(el => el.tag === "summary" && el.textContent === "Your settings (1)");
  world.planned = body => ({ok: true, runs: body.runs, preflight: [], own_settings: {own: {view_distance: 2}}});
  let tag = 1;
  const update = async () => {
    const was = world.start();
    await world.now("task_finished", having("alder", `v${tag += 1}`, "v1"));
    await world.time.tick(1000);
    assert.deepStrictEqual([world.start() === was, was.disabled, world.sent.pop().runs[0].build],
      [true, false, `v${tag}`]);
  };
  await update();
  for (const open of [[true, false], [false, true], [true, true], [false, false]]) {
    [list().parentNode.open, own().parentNode.open] = open;
    list().focus();
    const before = list();
    await update();
    assert.deepStrictEqual([list(), own()].map(el => !!el.parentNode.open), open);
    assert.ok(list() !== before && page.activeElement === list(), "the keys stay on the list, in the new plan");
    assert.deepStrictEqual(plain(list().focused), {preventScroll: true}, "and the page where it is");
  }
  // What is not in the plan keeps the keys, and Start takes them only when it had them.
  for (const keys of [world.by("Label"), null, world.start()]) {
    Object.assign(page, {activeElement: keys});
    await update();
    assert.ok(page.activeElement === keys);
  }
  // As in a browser: what is switched off, or drawn anew, loses the keys. They come back without moving the page, but
  // not from where the user has gone meanwhile.
  for (const [tag, goesOn] of [["v98", world.by("Label")], ["v99", null]]) {
    world.start().focus();
    await world.now("task_finished", having("alder", tag, "v1"));
    page.activeElement = goesOn;
    await world.time.tick(1000);
    assert.ok(page.activeElement === (goesOn || world.start()));
  }
  world.by("alder build").focus();
  await update();
  assert.ok(page.activeElement === world.by("alder build"));
  assert.deepStrictEqual([world.start(), world.by("alder build")].map(el => plain(el.focused)),
    [{preventScroll: true}, {preventScroll: true}]);
});

test("the Run tab: Start sends the runners that are on the page, also when the newer list is not drawn yet", async () => {
  const [alder, birch, rowan] = ["alder", "birch", "rowan"].map(id => having(id, "v1"));
  for (const [before, after] of [[[alder, birch], [birch]], [[birch], [alder, birch, rowan]]]) {
    const world = await runTab(alder, birch);
    if (before.length === 1) {
      await world.now("runners_changed", ...before);
      await world.time.tick(1000);
    }
    world.answers["/api/runners"] = after;
    world.sent.length = 0;
    await world.RB.loadRunners();
    const button = world.start();
    assert.strictEqual(button.disabled, false);
    button.heard.click[0]({currentTarget: button});
    await settle();
    assert.deepStrictEqual(world.sent.map(body => body.runs.map(run => run.runner)), [before.map(r => r.id)]);
  }
});

test("the Run tab: nothing changes under an open list of builds; it does when the list is closed", async () => {
  const world = await runTab(having("alder", "v1")), list = world.by("alder build");
  const rows = world.under().find(el => el.attrs.class === "rows");
  let open = true;
  world.sent.length = 0;
  rows.querySelector = some => (some === "select:open" && open ? list : null);
  await world.now("task_finished", having("alder", "v2", "v1"));
  await world.time.tick(2000);
  assert.deepStrictEqual([world.by("alder build") === list, list.value, world.sent.length], [true, "v1", 0]);
  open = false;
  await world.time.tick(1000);
  assert.deepStrictEqual([world.by("alder build").value, world.sent.pop().runs[0].build], ["v2", "v2"]);
  // A WebView2 that does not know the question answers with an error.
  rows.querySelector = () => { throw new Error("not a valid selector"); };
  await world.now("task_finished", having("alder", "v3", "v1"));
  assert.strictEqual(world.by("alder build").value, "v3");
});

test("the Run tab: what was in the way of a start is looked at again when a task has ended", async () => {
  const runners = [having("alder", "v1")], world = await runTab(...runners);
  const held = "a benchmark or a timed run is on";
  world.planned = body => ({ok: false, runs: body.runs, problems: [held], preflight: []});
  world.change("Repeats per runner", {value: "5"});
  await world.time.tick(1000);
  assert.deepStrictEqual([world.start().disabled, linesWith(world, held)], [true, [held]]);
  world.planned = body => ({ok: true, runs: body.runs, preflight: []});
  await world.now("task_finished", ...runners);
  assert.deepStrictEqual(linesWith(world, held, "Planning"), [held], "the last plan stays until the new one is there");
  await world.time.tick(1000);
  assert.deepStrictEqual([world.start().disabled, linesWith(world, held)], [false, []]);
  // A start that was refused leaves only the reason: with the next plan there is something to press again.
  const {post} = world.RB.api;
  world.RB.api.post = async (path, body) => {
    if (path === "/api/jobs") throw new Error(held);
    return post(path, body);
  };
  world.start().heard.click[0]({currentTarget: world.start()});
  await settle();
  assert.deepStrictEqual([world.start(), linesWith(world, held)], [undefined, [held]]);
  await world.now("task_finished", ...runners);
  await world.time.tick(1000);
  assert.deepStrictEqual([world.start().disabled, linesWith(world, held)], [false, []]);
});

test("the Run tab: a plan that an open game stood in the way of can be checked again when it is closed", async () => {
  const world = await runTab(having("alder", "v1")), page = world.window.document;
  const open = "Alder: processes: running now: alder.exe (process 4711)";
  world.planned = body => ({ok: false, runs: body.runs, problems: [open], preflight: []});
  world.change("Repeats per runner", {value: "5"});
  await world.time.tick(1000);
  world.sent.length = 0;
  await world.press("Check again");
  await world.time.tick(1000);
  assert.deepStrictEqual([world.sent.length, world.start().disabled, linesWith(world, open)], [1, true, [open]]);
  assert.strictEqual(wordsOf(page.activeElement).join(""), "Check again", "it is still open: the keys stay for a try");
  world.planned = body => ({ok: true, runs: body.runs, preflight: []});
  await world.press("Check again");
  await world.time.tick(1000);
  assert.deepStrictEqual([world.start().disabled, linesWith(world, open), linesWith(world, "Check again")],
    [false, [], []]);
  assert.ok(page.activeElement === world.start(), "the keys go on from the button that is gone to Start");
  // The game was opened again after the plan: the start is refused, and Start is gone until the next plan.
  const {post} = world.RB.api;
  world.RB.api.post = async (path, body) => {
    if (path === "/api/jobs") throw new Error(open);
    return post(path, body);
  };
  world.start().heard.click[0]({currentTarget: world.start()});
  await settle();
  assert.deepStrictEqual([world.start(), linesWith(world, open)], [undefined, [open]]);
  await world.press("Check again");
  await world.time.tick(1000);
  assert.strictEqual(world.start().disabled, false);
});

test("of two lists of the runners the newer one counts, in whatever order the answers come", async () => {
  const RB = load(["app.js"]), waiting = [];
  RB.api.get = () => new Promise((done, failed) => waiting.push({done, failed}));
  const names = () => plain(RB.data.runners.map(r => r.id));
  const loads = [RB.loadRunners(), RB.loadRunners(), RB.loadRunners()];
  waiting[1].done([{id: "birch"}]);
  assert.deepStrictEqual(plain(await loads[1]), [{id: "birch"}]);
  waiting[0].done([{id: "alder"}]);
  assert.deepStrictEqual([plain(await loads[0]), names()], [[{id: "birch"}], ["birch"]]);
  waiting[2].failed(new Error("no answer"));
  await assert.rejects(loads[2]);
  loads.push(RB.loadRunners(), RB.loadRunners(), RB.loadRunners());
  for (const [i, id] of [[3, "rowan"], [4, "spruce"]]) {
    waiting[i].done([{id}]);
    await loads[i];
    assert.deepStrictEqual(names(), [id], "each that is newer than the last one, while another is asked for");
  }
});

test("the Run tab's preflight offers the NVIDIA profile before the lines that only report", async () => {
  const checks = [{id: "vendor", state: "ok", detail: "hook pack verified"},
                  {id: "cache-alder", state: "note", detail: "no cache yet"},
                  {id: "nvprofile-alder", state: "note", detail: HINT, build: "new"}];
  const world = await pressing("run", {
    "/api/runners": [HINTED], "/api/settings": {defaults: {}}, "/api/own-settings": {runners: []},
    "/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}},
    "/api/jobs/plan": {ok: true, runs: [{runner: "alder"}], preflight: [{runner: "alder", checks}]},
    [APPLY]: {state: "set", text: "It is set."}});
  await world.time.tick(2000);
  assert.deepStrictEqual(offered(world), [HINT, true]);
  const lines = shows(world);
  assert.ok(lines.indexOf(HINT) < lines.indexOf("hook pack verified"));
  const toasts = [];
  world.RB.toast = (kind, text) => toasts.push(`${kind}: ${text}`);
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get() { return world.under().includes(this); }});
  await world.press("Apply NVIDIA profile");
  assert.deepStrictEqual([offered(world), toasts], [["It is set.", false], []]);
});

test("the Run tab: a new plan while the NVIDIA profile is set, its line or a message says how it ended", async () => {
  let answer = null;
  const checks = [{id: "nvprofile-alder", state: "note", detail: HINT, build: "new"}];
  const world = await pressing("run", {
    "/api/runners": [HINTED], "/api/settings": {defaults: {}}, "/api/own-settings": {runners: []},
    "/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}},
    "/api/jobs/plan": {ok: true, runs: [{runner: "alder"}], preflight: [{runner: "alder", checks}]}});
  await world.time.tick(2000);
  const {post} = world.RB.api, toasts = [], drawn = [];
  world.RB.api.post = (path, body) => path === APPLY ? new Promise(done => { answer = done; }) : post(path, body);
  world.RB.toast = (kind, text) => toasts.push(`${kind}: ${text}`);
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get() { return world.under().includes(this); }});
  await world.press("Apply NVIDIA profile");
  const label = world.under().find(el => el.tag === "input" && el.attrs.type === "checkbox");
  const plan = async () => { label.heard.change[0]({target: label}); await world.time.tick(2000); };
  await plan();
  const {render} = world.RB;
  world.RB.render = () => { drawn.push("again"); render(); };
  // The line was drawn anew meanwhile: it does not go on saying what was the case before.
  answer({state: "declined", text: "The prompt was declined."});
  await settle();
  assert.deepStrictEqual([offered(world), toasts], [["The prompt was declined.", true], []]);
  await world.press("Apply NVIDIA profile");
  world.answers["/api/jobs/plan"] = {ok: true, runs: [{runner: "alder"}], preflight: []};
  await plan();
  answer({state: "set", text: "It is set."});
  await settle();
  assert.deepStrictEqual([toasts, drawn], [["good: Alder: It is set."], []], "what is filled in stays as it is");
});

test("the Run tab: a plan that the user did not ask for leaves the keys on Apply NVIDIA profile, and its press alone",
  async () => {
  const of = (id, ...tags) => Object.assign(having(id, ...tags), {display_name: id});
  const world = await runTab(of("alder", "v1"), of("birch", "b1")), page = world.window.document, asked = [];
  Object.defineProperty(world.window.Node.prototype, "isConnected", {get() { return world.under().includes(this); }});
  world.planned = body => ({ok: true, runs: body.runs, preflight: body.runs.map(run => ({runner: run.runner, checks: [
    {id: `nvprofile-${run.runner}`, state: "note", detail: HINT, build: run.build}]}))});
  const button = id => world.under().find(el => el.tag === "button" && el.dataset.nvidia === id);
  const {post} = world.RB.api, toasts = [];
  world.RB.toast = (kind, text) => toasts.push(`${kind}: ${text}`);
  world.RB.api.post = (path, body) => path.endsWith("/nvprofile")
    ? new Promise(done => asked.push({path, answer: done})) : post(path, body);
  const now = async (...runners) => {
    await world.now("task_finished", ...runners);
    await world.time.tick(1000);
  };
  await now(of("alder", "v2", "v1"), of("birch", "b1"));
  // Two buttons say the same: the keys stay on the one of their runner, also for its next build.
  for (const [id, ...runners] of [["birch", of("alder", "v3", "v1"), of("birch", "b1")],
                                  ["alder", of("alder", "v4", "v1"), of("birch", "b1")],
                                  ["birch", of("birch", "b2", "b1"), of("alder", "v4", "v1")]]) {
    button(id).focus();
    await now(...runners);
    assert.ok(button(id) && page.activeElement === button(id), id);
    assert.deepStrictEqual(plain(button(id).focused), {preventScroll: true});
  }
  // Pressed, and another plan while Windows asks: the button goes on waiting, and is not asked twice.
  const pressed = button("birch");
  pressed.heard.click[0]({currentTarget: pressed});
  await now(of("birch", "b2", "b1"), of("alder", "v5", "v1"));
  assert.ok(button("birch") === pressed && page.activeElement === pressed);
  assert.strictEqual(pressed.attrs["aria-busy"], "true");
  pressed.heard.click[0]({currentTarget: pressed});
  await settle();
  assert.deepStrictEqual(asked.map(item => item.path), ["/api/runners/birch/builds/b2/nvprofile"]);
  asked[0].answer({state: "set", text: "It is set."});
  await settle();
  assert.deepStrictEqual([linesWith(world, "It is set."), button("birch"), toasts], [["It is set."], undefined, []]);
  assert.ok(wordsOf(page.activeElement).includes("It is set."), "the keys go to the line");
  // Once it is answered, a new plan draws the line that belongs to it.
  await now(of("birch", "b2", "b1"), of("alder", "v6", "v1"));
  assert.deepStrictEqual([linesWith(world, "It is set."), !!button("birch")], [[], true]);
});

test("Runners: the open table of builds changes with them, never under a dialog, and keeps the keys", async () => {
  const world = await updating(), {RB} = world;
  const table = () => world.under().find(el => el.tag === "table"), page = world.window.document;
  const remove = tag => table().querySelectorAll("tr button").find(el =>
    el.closest("tr").dataset.build === tag && el.textContent === "Remove");
  const play = () => world.button("Play").classes();
  world.answers["/api/runners"] = [world.card("alder", [], "v1.0.0")];
  await world.openAgain();
  await world.press("Builds");
  const task = async (id, tags) => {
    world.starts(id);
    world.answers["/api/runners"] = [world.card("alder", tags, null)];
    await world.ends(id, "ok", null, {});
  };
  assert.strictEqual(play(), "hidden", "no build to play with");
  await task("T1", ["v1.1.0", "v1.0.0"]);
  assert.strictEqual(play(), "");
  remove("v1.0.0").focus();
  const first = table();
  await task("T2", ["v1.1.0", "v1.0.0"]);
  assert.ok(table() === first, "nothing changed");
  await task("T3", ["v1.2.0", "v1.1.0", "v1.0.0"]);
  assert.ok(table() !== first && page.activeElement === remove("v1.0.0"));
  // "Remove this build?" is asked: closed, it gives the keys back to the button it was opened with.
  const second = table();
  RB.modal(RB.h("div"));
  await task("T4", ["v1.3.0", "v1.2.0", "v1.1.0", "v1.0.0"]);
  assert.ok(table() === second && page.activeElement === remove("v1.0.0"));
  RB.closeModal();
  await world.time.tick(100);
  assert.ok(table() !== second && remove("v1.3.0") && page.activeElement === remove("v1.0.0"));
});

/** The Runners page of the runners of `cards` ([id, its builds]), each with "Builds" open and moved sideways. What is
    on the page is connected, as in a browser. `world.has(cards)`: rbench's answer from now on; `world.keys()`: the
    button that has the keys, and its build or its card; `world.stays()`: whether the page was not emptied since, and
    the cards that are left are the ones it had, with their tables where they were moved to. */
async function openCards(cards) {
  const world = await updating(), back = world.document.getElementById("modalBack"), {document} = world;
  Object.defineProperty(world.window.Node.prototype, "isConnected",
    {get() { return world.under().includes(this) || world.under(back).includes(this); }});
  world.main().focus = () => { document.activeElement = world.main(); };
  const table = card => world.under(card).find(el => el.attrs.class === "table-wrap builds");
  const nameOf = card => wordsOf(card.children[0])[0];
  world.has = list => {
    world.answers["/api/runners"] = list.map(([id, builds, more]) => Object.assign(world.card(id, builds, null), more));
  };
  world.has(cards);
  await world.openAgain();
  for (const card of world.cards()) {
    world.button("Builds", card).click();
    table(card).scrollLeft = 40;
  }
  const drawn = world.main().drawn, had = new Map(world.cards().map(card => [nameOf(card), card]));
  world.stays = () => world.main().drawn === drawn && world.cards().every(card =>
    had.get(nameOf(card)) === card && table(card).scrollLeft === 40);
  world.keys = () => {
    const el = document.activeElement, card = el && world.cards().find(one => world.under(one).includes(el));
    if (!el || !el.isConnected) return "nowhere";
    return [el.textContent, el.dataset.row || (card && nameOf(card))].filter(Boolean).join(", ");
  };
  world.of = (id, words, build) => world.under(had.get(id)).find(el =>
    ["button", "summary"].includes(el.tag) && el.textContent === words && (!build || el.dataset.row === build));
  world.hit = async button => { button.focus(); button.click(); await settle(); };
  world.reply = words => world.hit(world.under(back).filter(el =>
    el.tag === "button" && el.textContent === words).pop());
  world.hears = async type => { world.say(type, {runner: "x"}); await world.time.tick(200); await settle(); };
  return world;
}

test("Runners: what is done to a build changes the card where it is, and the keys stay near", async () => {
  // Live: after each removal the page was empty for half a second, and the list of builds closed.
  const runner = "/api/runners/alder", toBuild = key => `${runner}/builds/${key}`;
  const others = [["birch", ["b1"]]], v = (...keys) => keys;
  const steps = [                                     // the button, its question, what is left, and where the keys are
    ["Remove", "v3", "Remove build", v("v4", "v2", "v1"), "v4", "Remove, v2"],
    ["Set default", "v2", null, v("v4", "v2", "v1"), "v2", "Apply NVIDIA profile, v2"],
    ["Apply NVIDIA profile", "v2", "Apply", v("v4", "v2", "v1"), "v2", "Apply NVIDIA profile, v2"],
    ["Remove", "v1", "Remove build", v("v4", "v2"), "v2", "Remove, v2"],                       // the last row
    ["Remove", "v2", "Remove build", v("v4"), "v4", "Apply NVIDIA profile, v4"]];              // the default, but one
  for (const told of ["after", "before"]) {           // every window is told of it, before or after the answer comes
    const world = await openCards([["alder", v("v4", "v3", "v2", "v1")], ...others]);
    for (const [words, build, question, left, chosen, keys] of steps) {
      const answer = async () => {
        world.has([["alder", left, {default_build: chosen, nvprofile: {[chosen]: {state: words}}}], ...others]);
        if (told === "before") await world.hears("runners_changed");
        return {state: "set", text: "It is set."};
      };
      Object.assign(world.RB.api, {del: async path => { assert.strictEqual(path, toBuild(build)); return answer(); },
                                   put: async path => { assert.strictEqual(path, runner); return answer(); },
                                   post: async path => { assert.strictEqual(path, `${toBuild(build)}/nvprofile`);
                                                         return answer(); }});
      await world.hit(world.of("alder", words, build));
      if (question) await world.reply(question);
      await world.time.tick(500);
      if (told === "after") await world.hears("runners_changed");
      const rows = new Set(world.under(world.cards()[0]).map(el => el.dataset.build).filter(Boolean));
      assert.deepStrictEqual([[...rows], world.keys(), world.stays()], [left, keys, true],
        `${words} ${build}, ${told}`);
      assert.ok(wordsOf(world.cards()[0]).includes(`${chosen} (release)`), "the default build among the facts");
    }
  }
});

test("Runners: the card of a removed runner goes alone, and the keys go to the next one, never nowhere", async () => {
  const world = await openCards([["alder", ["a1"]], ["birch", ["b1"]], ["rowan", ["r1"]]]);
  world.RB.api.del = async () => ({});
  const ids = () => world.cards().map(card => wordsOf(card.children[0])[0]).join();
  for (const [id, left, keys] of [["birch", ["alder", "rowan"], "More, rowan"], ["rowan", ["alder"], "More, alder"],
                                  ["alder", [], "Add your first runner"]]) {
    world.has(left.map(name => [name, [name[0] + "1"]]));
    await world.hit(world.of(id, "Remove runner"));
    await world.reply("Remove runner");
    await world.time.tick(500);
    assert.deepStrictEqual([ids(), world.keys(), world.stays()], [left.join(), keys, true], id);
  }
  // The first runner is added in the dialog, and its card takes the place of the button that opened it.
  world.RB.modal(world.RB.h("div"));
  world.has([["spruce", ["s1"]]]);
  await world.hears("runners_changed");
  assert.strictEqual(ids(), "spruce");
  world.RB.closeModal();
  assert.ok(world.document.activeElement === world.main(), "the page has the keys then");
});

test("Runners: a change in another window shows at once, but under a dialog only when that is closed", async () => {
  const both = [["alder", ["a2", "a1"]], ["birch", ["b2", "b1"]]], world = await openCards(both);
  const {get} = world.RB.api;                                        // the count of the caches takes its time
  world.RB.api.get = path => path === "/api/runners/caches" ? new Promise(() => {}) : get(path);
  const now = () => [world.cards().map(card => wordsOf(card.children[0])[0]).join(), world.keys(), world.stays()];
  world.of("birch", "Remove", "b1").focus();
  world.has([both[0], ["birch", ["b2"]]]);
  await world.hears("runners_changed");
  assert.deepStrictEqual(now(), ["alder,birch", "Apply NVIDIA profile, b2", true], "its button has gone");
  await world.hit(world.of("alder", "Rename"));                      // its question is open, and the runner goes
  world.has([["birch", ["b2"]]]);
  await world.hears("runners_changed");
  assert.deepStrictEqual(now(), ["alder,birch", "Rename, alder", true], "the dialog still belongs to it");
  world.RB.closeModal();
  await world.time.tick(200);
  assert.deepStrictEqual(now(), ["birch", "More, birch", true]);
  world.of("birch", "Play").focus();                                 // keys that are elsewhere stay there
  world.has([["alder", ["a1"]], ["birch", ["b2"]]]);
  await world.hears("runners_changed");
  assert.deepStrictEqual([world.cards().length, world.keys()], [2, "Play, birch"]);
});

test("Runners: after a benchmark a card says what the runner answered then of its NVIDIA profile", async () => {
  const world = await openCards([["alder", ["a1"]], ["birch", ["b1"]]]), profile = () => {
    const facts = wordsOf(world.cards()[1]);
    return [facts[facts.indexOf("NVIDIA profile") + 1], world.keys(), world.stays()];
  };
  world.of("birch", "Play").focus();
  assert.deepStrictEqual(profile(), ["not set by rbench", "Play, birch", true]);
  world.has([["alder", ["a1"]], ["birch", ["b1"], {nvprofile: {b1: {state: "set", by: "runner"}}}]]);
  await world.hears("job_finished");
  assert.deepStrictEqual(profile(), ["set", "Play, birch", true]);
});

test("Runners: a card's first button changes only after a dialog, which gives the keys back to it", async () => {
  // Seen: Play was slow to open its menu, Update was pressed on another card meanwhile and ended under the menu.
  const cards = offer => [["alder", ["a1"]], ["birch", ["b1"], {source: {kind: "github-source", repo: "example/birch"},
    update: {checked_utc: "x", kind: "release", available: offer, results: [{kind: "release", available: offer}]}}]];
  const world = await openCards(cards("v2.0.0"));
  world.of("birch", "Update").focus();
  world.RB.modal(world.RB.h("div", null, world.RB.button("Cancel")));
  world.has(cards(null));
  await world.hears("runners_changed");
  world.RB.closeModal();
  assert.strictEqual(world.keys(), "Update, birch");
  await world.time.tick(100);
  assert.deepStrictEqual([world.keys(), world.of("birch", "Update"), world.stays()], ["Rebuild, birch", undefined, true]);
});

test("Runners: a new name shows on the whole page, also in the box of a task and in what a build left", async () => {
  const site = {source: {kind: "github-release", repo: "forge.example.org/example/alder"}};
  const named = name => [["alder", ["a1"], Object.assign({display_name: name}, site)], ["birch", ["b1"]]];
  const world = await openCards(named("alder"));
  world.answers["/api/runners/leftovers"] = {leftovers: [
    {id: "alder", repo: "example/alder", in_library: true, bytes: 5}]};
  await world.press("Update");                                       // one started here, and one of another window
  for (const [task, kind] of [["T1", "download"], ["T2", "play"]]) {
    world.say("task_started", {task, kind, runner: "alder"});
  }
  await world.hears("runners_changed");
  const says = name => ["Update of ", "Play: "].map(words => `${words}${name}: running`).concat(
    [`A build of ${name} from source left 5 bytes`]);
  const lines = () => linesWith(world, "Update of", "Play: ", " from source left").sort();
  assert.deepStrictEqual(lines(), says("alder").sort());
  world.RB.confirm = async (_title, _text, _ok, opts) => { opts.extra.children[0].value = " My Alder "; return true; };
  world.RB.api.put = async (_path, body) => { world.has(named(body.display_name)); return {}; };
  await world.hit(world.of("alder", "Rename"));
  await world.time.tick(200);
  assert.deepStrictEqual([lines(), world.keys()], [says("My Alder").sort(), "Rename, My Alder"]);
  assert.ok(world.under(world.cards()[0]).some(el => el.attrs["aria-label"] === "Copy the address of My Alder"));
  // The runner goes, and rbench's state, which has the names of those that are gone, is not read yet.
  world.RB.refreshState = async () => {};
  world.has([["birch", ["b1"]]]);
  await world.hears("runners_changed");
  assert.deepStrictEqual(lines(), says("My Alder").sort());
});

/** openCards with the counts of the caches in the test's hands: `world.waiting`, those asked for and not answered;
    `world.count(caches)`: the oldest is answered so; `world.sizes()`: what the cards say. */
async function counting() {
  const world = await openCards([["alder", ["a1"]], ["birch", ["b1"]]]), {get} = world.RB.api;
  world.waiting = [];
  world.RB.api.get = path => path !== "/api/runners/caches" ? get(path)
    : new Promise((done, fail) => world.waiting.push({done, fail}));
  world.sizes = () => world.cards().map(card => { const all = wordsOf(card); return all[all.indexOf("Cache") + 1]; });
  world.count = async caches => { world.waiting.shift().done({caches}); await settle(); return world.sizes(); };
  await world.openAgain();
  return world;
}

test("Runners: the page does not wait for the size of the caches, and asks anew when one can differ", async () => {
  const world = await counting(), {waiting} = world;
  assert.deepStrictEqual([world.cards().length, waiting.length, world.sizes()], [2, 1, ["-", "-"]], "the cards are there");
  assert.deepStrictEqual(await world.count({alder: 4.4e9, birch: 0}), ["4.4 GB", "0 bytes"]);
  for (const type of ["runners_changed", "task_finished", "job_finished"]) {
    await world.hears(type);
    assert.deepStrictEqual([waiting.length, world.sizes()], [1, ["4.4 GB", "0 bytes"]], type);
    await world.count({alder: 4.4e9, birch: 0});
  }
  await world.hears("job_started");
  assert.strictEqual(waiting.length, 0, "and never for anything else");
  await world.openAgain();
  assert.deepStrictEqual(world.sizes(), ["-", "-"], "a size of the last visit may be long untrue");
  await world.count({alder: 2e9, birch: 0});
  // The cache is cleared: nothing goes on saying what was in it.
  Object.assign(world.RB, {confirm: async () => true});
  world.answers["/api/runners/alder/clear-cache"] = {bytes_freed: 2e9};
  await world.press("Clear cache");
  assert.deepStrictEqual([world.toasts.length, world.sizes()], [1, ["-", "0 bytes"]]);
});

test("Runners: one count of the caches at a time, and what changed during it is counted after it", async () => {
  // Seen with slow counts: five changes took all the connections of the browser, and the next press waited for one.
  const world = await counting(), {waiting} = world;
  for (let i = 0; i < 3; i += 1) await world.hears("runners_changed");
  assert.strictEqual(waiting.length, 1);
  assert.deepStrictEqual([await world.count({alder: 1, birch: 1}), waiting.length], [["-", "-"], 1],
    "counted before the last change: not shown");
  assert.deepStrictEqual([await world.count({alder: 5, birch: 0}), waiting.length], [["5 bytes", "0 bytes"], 0]);
});

test("Runners: a size that was not to be had is asked for again when nothing runs", async () => {
  // Live: opened during a run from the command line, the page had a dash for every cache for good.
  const world = await counting(), {waiting} = world;
  const state = busy => { world.answers["/api/state"] = {setup_done: true, fake: false, busy}; };
  state({job: null, run: "R", what: "run"});
  await world.RB.refreshState();
  assert.deepStrictEqual(await world.count(null), ["-", "-"], "a game runs: nothing is counted");
  await world.time.tick(120000);
  assert.strictEqual(waiting.length, 0, "nor asked for");
  state(null);
  await world.time.tick(120000);                                     // the page reads the state every 30 seconds
  assert.strictEqual(waiting.length, 1, "and once, however long the count takes");
  waiting.shift().fail(new Error("no answer"));
  await settle();
  await world.time.tick(31000);
  assert.deepStrictEqual([await world.count({alder: 5, birch: 0}), waiting.length], [["5 bytes", "0 bytes"], 0]);
  await world.time.tick(120000);
  assert.strictEqual(waiting.length, 0, "what is known is not counted again");
});

test("Runners: a change that worked is not all: when the runners cannot be read then, the page says so", async () => {
  const world = await openCards([["alder", ["a2", "a1"]]]), {get} = world.RB.api;
  world.RB.confirm = async (_title, _text, ok, opts) => { if (ok === "Rename") opts.extra.children[0].value = "x"; return true; };
  Object.assign(world.RB.api, {put: async () => ({}), del: async () => ({}),
    get: async path => { if (path !== "/api/runners") return get(path); throw new Error("rbench could not read them"); }});
  for (const [words, build, said] of [["Rename", null, []], ["Remove", "a1", ["good: Build removed"]],
                                      ["Remove runner", null, ["good: Runner removed"]]]) {
    await world.hit(world.of("alder", words, build));
    assert.deepStrictEqual(world.toasts.splice(0), [...said, "crit: rbench could not read them"], words);
    assert.ok(world.stays(), "and what was there is still there");
  }
});

test("Runners: a task of another window gets its box, and this window stays where the user has it", async () => {
  const world = await updating(), box = () => linesWith(world, "Update of alder");
  world.starts("T9");
  await world.time.tick(100);
  assert.deepStrictEqual([box().length, world.inSight.length], [1, 0]);
  world.RB.modal(world.RB.h("div"));                                 // any dialog that is closed while it runs
  world.RB.closeModal();
  await world.time.tick(100);
  assert.deepStrictEqual([box().length, world.inSight.length], [1, 0]);
  await world.ends("T9", "ok", null, {runner: "alder"});
  // The user's own comes into sight, also when the page hears of it before the answer to the press is there.
  const {post} = world.RB.api;
  for (const task of ["T1", "T2"]) {
    world.RB.api.post = async (...args) => {
      if (task === "T2") { world.starts(task); await world.time.tick(100); }
      return Object.assign(await post(...args), {task});
    };
    world.inSight.length = 0;
    await world.press("Update");
    await world.time.tick(100);
    assert.ok(world.inSight.length > 0, task);
    await world.ends(task, "ok", null, {runner: "alder"});
  }
});

test("Runners: the buttons of a build have a row of their own that says whose they are", async () => {
  const world = await openCards([["alder", ["a2", "a1"]]]);
  const [head, body] = world.under().find(el => el.tag === "table").children;
  assert.deepStrictEqual(wordsOf(head), ["Build", "From", "Added", "NVIDIA profile"], "a column for each cell");
  const rows = body.children.map(row => [row.dataset.build, row.attrs.class || "", row.children.length]);
  assert.deepStrictEqual(rows, [["a2", "", 4], ["a2", "acts", 1], ["a1", "", 4], ["a1", "acts", 1]]);
  const [cell] = body.children[3].children, [group] = cell.children;
  assert.deepStrictEqual([cell.attrs.colspan, group.attrs.role, group.attrs["aria-label"], wordsOf(group)],
    ["4", "group", "a1 (release)", ["Set default", "Apply NVIDIA profile", "Remove"]]);
  // A practice runner has none.
  world.has([["alder", ["a2", "a1"], {kind: "fake"}]]);
  await world.openAgain();
  await world.press("Builds");
  assert.strictEqual(world.under().find(el => el.tag === "table").children[1].children.length, 2);
});

test("Runners: what a build left is removed, and the keys go to the next line, then to the last card", async () => {
  const world = await openCards([["alder", ["a1"]]]);
  const other = Object.assign({}, LEFT, {id: "rowan", repo: "example/rowan", name: "rowan"});
  world.answers["/api/runners/leftovers"] = {leftovers: [LEFT, other]};
  await world.hears("runners_changed");
  world.RB.api.del = async () => ({});
  for (const [name, left, keys] of [["spruce", [other], "Remove, rowan"], ["rowan", [], "More, alder"]]) {
    const button = world.under().find(el => el.attrs["aria-label"] === `Remove what the build of ${name} left`);
    await world.hit(button);
    world.answers["/api/runners/leftovers"] = {leftovers: left};
    await world.reply("Remove");
    await world.time.tick(200);
    assert.deepStrictEqual([leftLines(world).length, world.keys(), world.stays()], [left.length, keys, true]);
  }
});

/** Whether a key that is pressed on this button, or held down on it (repeat), does there what it does. */
const pressedOn = (button, key, repeat) => {
  let stopped = false;
  for (const fn of button.heard.keydown || []) fn({key, repeat, preventDefault() { stopped = true; }});
  return !stopped;
};

test("Play: Enter that is held down opens the menu and starts nothing, a new press does", async () => {
  // Held for half a second it repeats: the menu has the keys on its Play by then, and the game started.
  const world = await playMenu(savesOf({main: savedOf("The Bridge", 27), choice: "main"}));
  const pressed = (key, repeat) => pressedOn(world.inMenu("Play"), key, repeat);
  assert.deepStrictEqual([pressed("Enter", true), pressed("Enter", false)], [false, true]);
  assert.ok(pressed("Tab", true), "Shift and Tab held down go on to the button before it");
});

test("Open launcher, and Launcher under More: Enter that is held down opens the dialog and presses nothing in it",
  async () => {
    // Held for two seconds it opened the launcher's folder 45 times, or looked for a launcher again and again.
    const known = {name: "my-launcher.exe", tag: null, copy: false};
    const world = await launching(known, {info: Object.assign({bytes: null, holds: null, older: false}, known),
                                          open: askOf({offer: inZip(LAUNCHER)})});
    for (const [words, first] of [["Launcher", "Open folder"], ["Open launcher", "Cancel"]]) {
      await world.press(words);
      const button = world.inDialog(first);
      assert.deepStrictEqual([pressedOn(button, "Enter", true), pressedOn(button, "Enter", false)], [false, true], words);
      world.RB.closeModal();
    }
  });

test("Open launcher: Enter that is held down starts the launcher once, on the card and from the dialog", async () => {
  // Held for two seconds it started it 46 times: when the dialog closes, the card's button has the keys again.
  const world = await launching({name: "my-launcher.exe", tag: null, copy: false}, {});
  const pressed = (key, repeat) => pressedOn(world.button("Open launcher", world.cards()[0]), key, repeat);
  assert.deepStrictEqual([pressed("Enter", true), pressed("Enter", false), pressed("Tab", true)], [false, true, true]);
});

test("Play: it starts the default build of the moment it is pressed, which the card names", async () => {
  // Seen: an update ended under the open menu, and Play started the build of before.
  const world = await playMenu(savesOf({main: savedOf("The Bridge", 27), choice: "main"}));
  world.answers["/api/runners"] = [world.card("alder", ["v2.0.0", "v1.0.0"], null)];
  world.say("runners_changed", {runner: "alder"});
  await world.time.tick(200);
  await settle();
  world.inMenu("Play").heard.click[0]();
  await settle();
  assert.strictEqual(world.posted[0].build, "v2.0.0");
});

test("a double click on the button of a dialog opens it, and its second press does nothing in it", async () => {
  // Live, on a card's Play: the second click came down beside the menu, where a click closes it, or on a choice of the
  // menu, which it took: Enter then went back to a backup.
  const world = await updating(), back = world.document.getElementById("modalBack");
  const beside = Object.assign(back, {id: "modalBack"}), inside = world.RB.h("label");
  /** A press as the page hears it first: whether it gets to what lies there, and takes the keys to it. */
  const press = (target, detail) => ["mousedown", "click"].map(type => {
    let stopped = false, prevented = false;
    for (const fn of world.document.heard[type]) {
      if (!stopped) fn({type, target, detail, preventDefault() { prevented = true; }, stopPropagation() { stopped = true; }});
    }
    assert.strictEqual(stopped, prevented, type);
    return !stopped;
  }).join();
  const open = () => back.classList.contains("open");
  for (const target of [beside, inside]) {
    press(target, 1);
    world.RB.modal(world.RB.h("div", null, inside));
    assert.deepStrictEqual([press(target, 2), press(target, 3), open()], ["false,false", "false,false", true]);
    // A new press is meant for the dialog, and so is a double click that begins on it.
    assert.deepStrictEqual([press(inside, 1), press(inside, 2)], ["true,true", "true,true"]);
    assert.deepStrictEqual([press(beside, 1), open()], ["true,true", false], "one click beside it closes it as ever");
  }
  // The last dialog was closed by a click: the second press of a double click comes down on the page, on a card's
  // Update for example. It does nothing there; the next one counts, and so does a double click without a dialog.
  assert.deepStrictEqual([press(inside, 2), press(inside, 3), press(inside, 1), press(inside, 2)],
    ["false,false", "false,false", "true,true", "true,true"]);
  // A question is answered with a double click: the dialog that it was asked from is there again, under the second.
  const first = world.RB.modal(world.RB.h("div", null, inside)), answer = world.RB.modal(world.RB.h("div"));
  press(inside, 1);
  answer();
  assert.deepStrictEqual([press(inside, 2), press(beside, 2), open()], ["false,false", "false,false", true]);
  assert.strictEqual(press(inside, 1), "true,true");
  first();
});

test("Setup, First runner: a task goes on when the dialog it was started in is closed", async () => {
  // Live: the page showed nothing, neither the download nor the runner that came of it.
  const world = await pressing("setup/runner", {"/api/setup": {steps: [{id: "runner", title: "First runner"}]},
                                                "/api/setup/runner": {runners: []}}), {RB} = world;
  const say = (type, data) => world.streams[0].send({seq: RB.live.seq + 1, type, t: 1, data});
  const start = task => say("task_started", {task, kind: "download", runner: null});
  const end = async (task, status, message) => {
    say("task_finished", {task, status, build: null, message});
    await world.time.tick(100);
  };
  const now = () => linesWith(world, "No runner yet", "Added", "Download:", "no Windows build");
  assert.deepStrictEqual(now(), ["No runner yet."]);
  const keys = world.under().find(el => el.attrs.class === "card pick");
  keys.focus();
  RB.modal(RB.h("div"));
  start("T1");
  await world.time.tick(100);
  assert.deepStrictEqual(now(), ["No runner yet."], "the dialog shows its box");
  RB.closeModal();
  await world.time.tick(100);
  assert.deepStrictEqual(now(), ["No runner yet.", "Download: running"]);
  assert.ok(world.under().includes(keys), "the page is not drawn again for it");
  RB.modal(RB.h("div"));
  world.answers["/api/setup/runner"] = {runners: [{id: "alder", display_name: "alder"}]};
  await end("T1", "ok", null);
  assert.ok(world.under().includes(keys), "nor under another dialog");
  RB.closeModal();
  await world.time.tick(100);
  assert.deepStrictEqual(now(), ["Added: alder."]);
  start("T2");
  await world.time.tick(100);
  await end("T2", "failed", "no Windows build");
  assert.deepStrictEqual(now(), ["Added: alder.", "Download: failed", "no Windows build"]);
});

test("Home names the build a runner flies with, not where the runner came from first", async () => {
  const build = (key, kind, label) => ({key, kind, label, exe_sha256: "9e51f507"});
  const runner = (id, source, kind, label) => ({id, display_name: id, kind: "library", source: {kind: source},
                                                default_build: "b", builds: [build("b", kind, label)]});
  const world = await pressing("home", {"/api/runners": [
    runner("alder", "github-source", "release", "v1.0.0 (release, exe 9e51f507)"),
    runner("birch", "github-source", "source", "v1.0.0@0123abc (built here)")]});
  const lines = linesWith(world, "exe 9e51f507)", "0123abc");
  assert.ok(lines.length === 2 && !lines[0].includes("built here") && !lines.join().includes("github-"), lines.join());
  // A runner from another site than GitHub is of that site's release.
  const there = runner("rowan", "github-release", "release", "v1.0.0");
  there.source.repo = "forge.example.org/example-owner/rowan";
  assert.deepStrictEqual(linesWith(await pressing("home", {"/api/runners": [there]}), "example.org release"),
    ["v1.0.0, forge.example.org release"]);
});

test("Settings, Updates: what it says of the runners, and of a check that was not answered", async () => {
  const answers = {"/api/settings": {updates: {check: true}, defaults: {}, capture: {}}, "/api/runners": RUNNERS,
                   "/api/state": {setup_done: true, fake: false, version: "0.4.0"},
                   "/api/update": {available: false, version: null, detail: "the release page did not answer"}};
  const world = await pressing("settings", answers);
  assert.deepStrictEqual(linesWith(world, "6 hours"), ["no update known; with the switch above on, rbench looks when "
    + "it starts, if the last look is over 6 hours old"]);
  const said = () => linesWith(world, "could not check", "is up to date", "did not answer", "newest release");
  world.asked.length = 0;
  await world.press("Check now");
  assert.deepStrictEqual(said(), ["rbench could not check for a new version",
    "the release page did not answer"]);
  assert.deepStrictEqual(world.asked, ["GET /api/update", "GET /api/state"], "the line at the top follows at once");
  assert.deepStrictEqual(sentencesWith(world, "last checked"), []);
  world.answers["/api/update"] = {available: false, version: "0.5.0", detail: "rbench 0.5.0 is the newest release",
                                  checked_utc: "2026-12-31T23:30:00Z"};
  await world.press("Check now");
  assert.deepStrictEqual(said(), ["rbench is up to date", "rbench 0.5.0 is the newest release"]);
  assert.deepStrictEqual(sentencesWith(world, "last checked"), ["0.4.0, last checked 2027-01-01 00:30"]);
  assert.deepStrictEqual(world.under().filter(el => el.tag === "time").map(el => el.attrs.title),
    ["2026-12-31 23:30 UTC"]);
});

test("the Run tab names the checks before the start for what they look at", async () => {
  const checks = [{id: "vendor", state: "ok", detail: "hook pack verified"},
                  {id: "proxy", state: "ok", detail: "the loader's file"},
                  {id: "launcher", state: "warn", detail: "alder-launcher.exe is open. Close it"}];
  const world = await pressing("run", {
    "/api/runners": [Object.assign({}, RUNNERS[0], {builds: [{key: "a", label: "a"}]})],
    "/api/settings": {defaults: {}}, "/api/own-settings": {runners: []},
    "/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}},
    "/api/jobs/plan": {ok: true, runs: [{runner: "alder"}], preflight: [{runner: "alder", checks}]}});
  await world.time.tick(2000);
  const lines = shows(world), before = detail => lines[lines.indexOf(detail) - 1];
  assert.strictEqual(before("hook pack verified"), "Hook pack", "it reads the hook pack's files, no graphics card");
  assert.strictEqual(before("the loader's file"), "Flight hook loader", "another check, another name");
  assert.strictEqual(before("alder-launcher.exe is open. Close it"), "No launcher is open");
});

/** The Run tab beside a job of the event stream; send(type, data, run) sends one event of it. */
async function beside(answers) {
  const world = await pressing("home", answers || {});
  let seq = 0;
  world.send = (type, data, run) => {
    seq += 1;
    world.streams[0].send({seq, type, job: "J1", run, t: seq, data});
  };
  world.show = async () => { await world.time.tick(100); world.RB.go("run"); world.RB.render(); await settle(); };
  return world;
}

test("a job with a run that failed: the badge says so, and every run goes to Compare", async () => {
  const ended = async (statuses, planned, job) => {
    const world = await beside();
    world.send("job_started", {runs: Array.from({length: planned}, (_none, n) => ({runner: "alder", index: n + 1}))});
    statuses.forEach((status, n) => {
      world.send("run_created", {index: n + 1, of: planned, runner: "alder", build: "a", preset: "a", zones: [1]},
                 "R" + n);
      world.send("run_finished", {status, counts: {pass: 3, warn: 0, fail: 0}}, "R" + n);
    });
    world.send("job_finished", {status: job, skipped: planned - statuses.length});
    await world.show();
    const badge = linesWith(world, "Finished: ");
    let gone = null;
    world.RB.go = (...where) => { gone = where; };
    if (shows(world).includes("Compare these runs")) await world.press("Compare these runs");
    return [badge, plain(gone)];
  };
  assert.deepStrictEqual(await ended(["complete", "complete"], 2, "complete"),
                         [["Finished: complete"], ["compare", "R0,R1"]]);
  assert.deepStrictEqual(await ended(["complete", "failed", "complete"], 3, "complete"),
                         [["Finished: 1 run not complete"], ["compare", "R0,R1,R2"]]);
  assert.deepStrictEqual(await ended(["complete", "aborted"], 4, "stopped"),
                         [["Finished: stopped"], ["compare", "R0,R1"]]);
  assert.deepStrictEqual(await ended(["failed", "failed"], 2, "complete"),
                         [["Finished: 2 runs not complete"], null], "without a complete run nothing is compared");
});

test("the steps of a running job: a check that failed says its time as the PC's own", async () => {
  const world = await beside();
  world.send("job_started", {runs: [{runner: "alder", index: 1}]});
  world.send("run_created", {index: 1, of: 1, runner: "alder", build: "a", preset: "a", zones: [1]}, "R1");
  world.send("preflight", {checks: [{id: "exe", state: "ok", text: "alder.exe"},
    {id: "lock", state: "fail", text: "a run is live: held by process 5 (runner birch, since 2026-12-29 11:26 UTC)"},
    {id: "display", state: "fail"}]}, "R1");
  await world.show();
  await world.time.tick(1000);
  assert.deepStrictEqual(sentencesWith(world, "a run is live"),
    ["a run is live: held by process 5 (runner birch, since 2026-12-29 12:26); display"]);
  assert.deepStrictEqual(world.under().filter(el => el.tag === "time").map(el => el.attrs.title),
    ["2026-12-29 11:26 UTC"]);
});

test("the time left of a job is never \"about 0 min\"", async () => {
  for (const [left, wanted] of [[600, "run 1 of 1, about 10 min left"], [20, "run 1 of 1, about 1 min left"],
    [0, "run 1 of 1, taking longer than expected"]]) {
    const world = await beside({"/api/jobs/current": {status: "running", estimate_left_s: left}});
    world.send("job_started", {runs: [{runner: "alder", index: 1}]});
    world.send("run_created", {index: 1, of: 1, runner: "alder", build: "a", preset: "a", zones: [1]}, "R1");
    await world.show();
    world.send("stage", {text: "a line"}, "R1");
    await world.time.tick(100);
    assert.deepStrictEqual(linesWith(world, "run 1 of 1"), [wanted]);
  }
});

test("Compare names the runs that are left out, also one that was never flown", async () => {
  const id = n => `20261201T10${n}000Z-birch-a`;
  const run = (n, repeat, more) => Object.assign({id: id(n), runner: "birch", build: "b", repeat, verdict: "valid",
    build_label: "v2.0.0 (release)", used: true, fps_mean_of_zones: 30}, more);
  const failed = run(2, 2, {verdict: "invalid", used: false, fps_mean_of_zones: null});
  const zones = [{zone: 1, name: "island-road", fps: 30, n: 1}];
  const build = {runner: "birch", build: "b", label: "Birch v2.0.0 (release)", n_valid: 1, n_used: 1, n_runs: 3,
                 fps: 30, zones, vram_mb: 1024, ram_mb: 2048};
  const none = {runner: "spruce", build: "c", label: "spruce v3", n_valid: 0, n_used: 0, n_runs: 1, fps: null,
                zones: []};
  const excluded = [{run: id(2), reason: "the run failed: the game did not reach the open world in time"},
                    {run: null, runner: "birch", build: "b", label: "Birch v2.0.0 (release)", repeat: 3,
                     reason: "not flown: the job was stopped before it"}];
  const world = await pressing("compare", {
    "/api/runners": [{id: "birch", display_name: "Birch", builds: []}],
    "/api/compare": {picked: [id(1), id(2)], runs: [run(1, 1), failed], excluded, builds: [build, none],
      not_ranked: [Object.assign({reason: "not ranked: none of its runs is usable (see excluded)"}, none)],
      lead: {text: "no lead: only one build has figures", winner: null, noise_mean_pct: null}}});
  const lines = shows(world), at = lines.indexOf("2 runs left out");
  assert.deepStrictEqual(lines.slice(at, at + 10), ["2 runs left out",
    "Birch v2.0.0 (release)", ", repeat 2", ", ", "2026-12-01 11:20", excluded[0].reason, "Open",
    "Birch v2.0.0 (release)", ", repeat 3", excluded[1].reason]);
  const utcIn = (page, el) => page.under(el).filter(one => one.tag === "time").map(one => one.attrs.title);
  const left = world.under().find(el => el.tag === "details" && wordsOf(el)[0] === lines[at]);
  assert.ok("open" in left.attrs, "it stands open");
  assert.deepStrictEqual(utcIn(world, left), ["2026-12-01 10:20 UTC"]);
  assert.strictEqual(lines.filter(line => line === "Open").length, 1, "a run that was never flown has no page");
  assert.ok(lines.includes("1 of 3"), "the repeats are counted with those that have no result");
  // In the table's row and in the red box; the page has no list that is called "excluded".
  assert.deepStrictEqual(linesWith(world, "not ranked: "), Array(2).fill("not ranked: none of its runs is usable"));
  assert.deepStrictEqual(linesWith(world, "no lead", "Noise"), ["no lead: only one build has figures"]);
  // A build none of whose runs could be used: no word about old runs, no empty place in the zones' chart.
  assert.deepStrictEqual(linesWith(world, "without figures", "spruce v3 (fps)"), []);
  assert.ok(lines.includes("Birch v2.0.0 (release) (fps)"));
  assert.ok(lines.includes("Comparable."));
  // A long job that was stopped: the list is there, and does not push the charts out of sight.
  for (const [count, open] of [[8, true], [9, false]]) {
    const long = await pressing("compare", {"/api/compare": {picked: [id(1)], runs: [run(1, 1)], builds: [build],
                                                              excluded: Array(count).fill(excluded[1])}});
    const list = long.under().find(el => el.tag === "details" && wordsOf(el)[0] === `${count} runs left out`);
    assert.strictEqual("open" in list.attrs, open, `${count} runs`);
  }
  // Nothing but such a run: nothing is called comparable.
  const alone = await pressing("compare", {"/api/compare": {picked: [id(2)], runs: [failed], excluded: [excluded[0]],
                                                             builds: [Object.assign({}, none, {runner: "birch"})]}});
  assert.deepStrictEqual(linesWith(alone, "Comparable", "1 run left out"), ["1 run left out"]);
  // One the answer does not tell of is named by its time, and the list to choose runs from has each run's time.
  const other = await pressing("compare", {"/api/runs": [run(1, 1)], "/api/compare": {picked: [id(1)],
    runs: [run(1, 1)], excluded: [excluded[0]], builds: [build]}});
  assert.deepStrictEqual(utcIn(other, other.under().find(el => el.tag === "details")), ["2026-12-01 10:20 UTC"]);
  await other.press("+ Add runs");
  assert.deepStrictEqual(utcIn(other, other.document.getElementById("modalBack")), ["2026-12-01 10:10 UTC"]);
});

const TIMED = {"/api/timed": {targets: [], scenes: ["a scene"], standards: [], seconds: {default: 60},
                              countdown: {default: 10}}};

test("every tab shows a time as the PC's own, says the UTC time when it is pointed at, and writes no UTC", async () => {
  const id = "20261231T233000Z-alder-a", at = "2026-12-31T23:30:00Z";
  const run = {id, runner: "alder", build: "b", build_label: "v1", preset: "a", zones: [1], verdict: "valid",
               used: true, status: "complete", fps_mean_of_zones: 60, created_utc: at, mode: "timed",
               scene: "Beach", standard: "lab", label: "birch"};
  const runner = {id: "alder", display_name: "alder", kind: "library", source: {kind: "github-release"},
                  default_build: "b", builds: [{key: "b", label: "v1", added_utc: at}], unavailable_since: at};
  const build = {runner: "alder", build: "b", label: "v1", n_valid: 1, n_used: 1, n_runs: 1, fps: 60, zones: []};
  const slot = {container: "one", title: "Slot", utc: at, folder: "x"};
  const answers = Object.assign({"/api/runs": [run], "/api/runners": [runner],
    [`/api/runs/${id}`]: {summary: run},
    "/api/compare": {picked: [id], runs: [run], builds: [build], ranking: [Object.assign({rank: 1}, build)]},
    "/api/settings": {updates: {last_check_utc: at}, defaults: {}, capture: {}},
    "/api/lab/builds": {updated_utc: at, builds: [{id: "b1", name: "birch", playable: true, testers: 1, wanted: 0}]},
    "/api/setup": {steps: ["profile", "save", "flight_check"].map(step => ({id: step, title: step, state: "done"}))},
    "/api/setup/profile": {active: {version: "v1", utc: at}, containers: [{path: "x", utc: at}], runners: []},
    "/api/setup/save": {active: null, runners: [], ready_made: {}, slots: [slot]},
    "/api/setup/flight_check": {state: "done", runs: [run]}, "/api/setup/runner": {runners: []}}, TIMED);
  const times = (world, el) => world.under(el).filter(one => one.tag === "time");
  for (const [tab, count] of [["home", 1], ["results", 1], ["compare", 2], ["settings", 1], ["lab", 1],
                              ["lab/test/b1", 1], ["runners", 2], ["setup/profile", 2], ["setup/save", 1],
                              ["setup/flight_check", 1]]) {
    const world = await pressing(tab, answers);
    for (let turn = 0; turn < 5; turn += 1) await settle();
    assert.deepStrictEqual(times(world).map(el => [wordsOf(el).join(""), el.attrs.title]),
      Array(count).fill(["2027-01-01 00:30", "2026-12-31 23:30 UTC"]), tab);
    // Nowhere else, unless in the words of a chart: a time without its UTC would be one that a sentence has.
    const lines = shows(world);
    assert.ok(!lines.some(line => /UTC/.test(line)), `${tab}: ${lines.filter(line => /UTC/.test(line))}`);
    assert.strictEqual(lines.filter(line => /\d{4}-\d\d-\d\d \d\d:\d\d/.test(line)).length, count, tab);
  }
});

test("Advanced: the table, the map, the lists beside the chart and the select Base say the PC's own time too",
  async () => {
    const utc = "2026-12-31 23:30 UTC", id = "20261231T233000Z-alder-a";
    const runs = [{id, fps: 60, p50_ms: 16.4, created_utc: "2026-12-31T23:30:00Z", zones: [1]}];
    const table = {rows: "runs", columns: ["created_utc", "fps"], sort: [], filters: [], q: ""};
    // The two narrow lists have no room for the year.
    for (const [name, said, title] of [["table", "2027-01-01 00:30", utc], ["map", "2027-01-01 00:30", utc],
      ["tape", "01-01 00:30", utc], ["watch", "01-01 00:30 \u00b7 zone 1", `01-01 00:30 \u00b7 zone 1 (${utc})`]]) {
      const at = await part(name, runs, {settings: {table, watch: [id]}, request: {}});
      assert.deepStrictEqual(at.under(at.box).filter(el => el.attrs.title && el.attrs.title.includes(utc))
        .map(el => [at.words(el), el.attrs.title]), [[said, title]], name);
      assert.ok(!at.words(at.box).includes("UTC"), name);
    }
    // The line under the table names the selected run.
    const at = await part("table", runs, {settings: {table}, request: {}});
    at.world.RB.adv.data.select(id, null);
    await at.world.time.tick(1000);
    const selected = at.under(at.box).find(el => el.children.some(kid => at.words(kid) === "Selected"));
    assert.deepStrictEqual(at.under(selected).filter(el => el.tag === "time").map(el => [at.words(el), el.attrs.title]),
      [["2027-01-01 00:30", utc]]);
    const base = {kind: "run", id};
    const world = await started("#/advanced", made => {
      Object.assign(made.answers, {"/api/advanced/page": {settings: {base}}, "/api/advanced/table": {total: 1, data: [],
        base: Object.assign({runner: "alder", build_label: "v1", created_utc: "2026-12-31T23:30:00Z"}, base)}});
    }, ["app.js", "charts.js", "advcore.js", "advdata.js", "views/advanced.js"]);
    for (let turn = 0; turn < 5; turn += 1) await settle();
    const under = el => el.children.flatMap(kid => [kid].concat(under(kid)));
    assert.deepStrictEqual(under(world.main()).filter(el => el.tag === "option" && el.attrs.title)
      .map(el => [wordsOf(el).join(""), el.attrs.title]), [["Run: alder v1, 2027-01-01 00:30", utc]]);
  });

test("the line above the chart: its run and the base are told by the PC's own time, and by UTC when pointed at",
  async () => {
    const run = example("run").answer, base = "2026-12-31T23:30:00Z";
    const row = {run: run.run, cells: ["a", 6.7], change: {fps_pct: 6.7, word: "faster", marked: false, why: [],
      against: {kind: "run", id: "20261231T233000Z-alder-a", runner: "alder", build_label: "v1", created_utc: base}}};
    const world = await started("#/advanced", made => {
      Object.assign(made.answers, {"/api/advanced/page": {settings: {}}, "/api/advanced/table": {total: 1,
        columns: ["preset", "change_fps_pct"], data: [row]}, ["/api/advanced/runs/" + run.run]: run,
        [`/api/advanced/runs/${run.run}/candles`]: () => { throw new Error("no frames here"); }});
      const adv = made.RB.adv;                    // the card of one run alone, as the screen mounts it
      for (const id of Object.keys(adv.panes)) if (id !== "frames") delete adv.panes[id];
      adv.data.select(run.run, null);
    }, scripts());
    await world.time.tick(1000);
    const under = el => el.children.flatMap(kid => [kid].concat(under(kid)));
    const strip = under(world.main()).find(el => el.attrs.class === "adv-selwords").parentNode;
    assert.deepStrictEqual(under(strip).filter(el => / UTC$/.test(el.attrs.title || ""))
      .map(el => [wordsOf(el).join(""), el.attrs.title]), [["2026-12-03 11:10", "2026-12-03 10:10 UTC"],
        ["6.7 % faster than the base (run alder v1, 2027-01-01 00:30).", "2026-12-31 23:30 UTC"]]);
  });

test("a job that has ended, a toast and a task's box: their times are the PC's own too", async () => {
  const world = await pressing("run", TIMED);
  const send = (type, data, more) => world.streams[0].send(Object.assign({seq: world.RB.live.seq + 1, type, t: 1, data},
                                                                          more));
  const job = {job: "J20261231T233000Z", utc: "2026-12-31T23:30:00.123Z"};
  send("job_started", {runs: [{runner: "alder", index: 1}]}, job);
  send("run_created", {index: 1, of: 1, runner: "alder", build: "b", preset: "a", zones: [1]},
    Object.assign({run: "20261231T233001Z-alder-a"}, job));
  send("run_finished", {status: "complete", verdict: "valid"}, Object.assign({run: "20261231T233001Z-alder-a"}, job));
  send("job_finished", {status: "complete"}, job);
  await world.time.tick(1000);
  world.RB.render();
  for (let turn = 0; turn < 5; turn += 1) await settle();
  const times = el => world.under(el).filter(one => one.tag === "time").map(one => [wordsOf(one)[0], one.attrs.title]);
  assert.deepStrictEqual(sentencesWith(world, "started"), ["Job J20261231T233000Z, started 2027-01-01 00:30."]);
  assert.deepStrictEqual(times(), Array(2).fill(["2027-01-01 00:30", "2026-12-31 23:30 UTC"]));

  const limit = "the limit is used up until 2026-12-31 23:30 UTC; try again then";
  const own = [["2027-01-01 00:30", "2026-12-31 23:30 UTC"]];
  world.RB.toastError(new Error(limit));
  assert.deepStrictEqual(times(world.document.getElementById("toasts")), own);
  send("task_started", {task: "T1", kind: "updates"});
  send("task_progress", {task: "T1", line: limit});
  send("task_finished", {task: "T1", status: "failed", message: limit});
  const box = world.RB.taskPanel({on() {}}, "T1");
  assert.deepStrictEqual(times(box), [...own, ...own], "its line and its last sentence");
  assert.ok(!wordsOf(box).some(line => /UTC/.test(line)));
});

test("a run that failed is called failed on every page, and an invalid one invalid", async () => {
  // Live: "invalid" on the chip of a run in Compare, "the run failed" in the list below it.
  const run = (n, runner, status, verdict) => ({id: `20261201T10${n}000Z-${runner}-a`, runner, build: "b", repeat: 1,
    status, verdict, build_label: "v1", preset: "a", used: verdict === "valid", fps_mean_of_zones: 30});
  const runs = [run(1, "alder", "complete", "valid"), run(2, "alder", "failed", "invalid"),
                run(3, "birch", "aborted", "invalid"), run(4, "birch", "failed", "invalid"),
                run(5, "spruce", "failed", "invalid"), run(0, "spruce", "complete", "invalid"),
                run(0, "rowan", "aborted", "invalid")];
  const words = {alder: "valid", birch: "failed", spruce: "invalid", rowan: "aborted"};    // of a build: all its runs
  const builds = Object.keys(words).map(runner => ({runner, build: "b", label: runner + " v1", fps: null, zones: [],
    n_valid: runner === "alder" ? 1 : 0, n_used: runner === "alder" ? 1 : 0, n_runs: 1}));
  const named = {"/api/runners": Object.keys(words).map(id => ({id, display_name: id, builds: []}))};
  const world = await pressing("compare", Object.assign({
    "/api/compare": {picked: runs.map(r => r.id), runs, builds, excluded: []}}, named));
  const all = (cls, el) => world.under(el).filter(found => found.attrs.class === cls);
  assert.deepStrictEqual(all("chip").map(chip => wordsOf(all("tag warn", chip)[0] || "")[0]),
    [undefined, "failed", "aborted", "failed", "failed", "invalid", "aborted"]);
  // The badges of a table's rows, by its first head.
  const inRows = (page, head) => page.under().filter(el => el.tag === "table" && wordsOf(el)[0] === head)
    .map(table => page.under(table).filter(el => el.attrs.class === "badge").map(el => wordsOf(el)[0]));
  assert.deepStrictEqual(inRows(world, "#")[0], Object.values(words), "the builds");
  const each = ["valid", "failed", "aborted", "failed", "failed", "invalid", "aborted"];
  assert.deepStrictEqual(inRows(world, "Runner").filter(row => row.length), [each], "the repeats, as a table");
  assert.deepStrictEqual(world.under().map(el => / fps, (\w+)(, not used)?$/.exec(el.attrs["aria-label"] || ""))
    .filter(Boolean).map(found => found[1]), each, "and as points, when one is pointed at");
  // A build that is ranked keeps its verdict, also when its only run lacks a zone.
  const short = await pressing("compare", Object.assign({"/api/compare": {picked: [runs[0].id], excluded: [],
    runs: [Object.assign({}, runs[0], {status: "incomplete"})], builds: builds.slice(0, 1)}}, named));
  assert.deepStrictEqual(inRows(short, "#")[0], ["valid"]);
  // Home and Runs, where a figure that is struck through says the same of both.
  for (const tab of ["home", "results"]) {
    const page = await pressing(tab, Object.assign({"/api/runs": runs}, named));
    assert.deepStrictEqual(inRows(page, "Date"), [each], tab);
    assert.deepStrictEqual([...new Set(page.under().filter(el => el.tag === "s").map(el => el.attrs.title))],
      ["This run does not count: do not use this figure"], tab);
    const filter = page.under().find(el => el.tag === "select" && el.attrs["aria-label"] === "Verdict");
    if (tab === "results") assert.strictEqual(wordsOf(filter).pop(), "invalid or failed");
  }
  // The run's own page sends nobody to a warm lap that was on.
  const id = runs[5].id, own = await pressing("results/" + id, Object.assign({"/api/runs": runs, ["/api/runs/" + id]:
    {summary: Object.assign({warm_lap: true}, runs[5]), verdict: {verdict: "invalid", reasons: ["1 check(s) failed"]},
     checks: {counts: {fail: 1}, issues: []}}}, named));
  assert.deepStrictEqual(linesWith(own, "never ranked", "warm lap"),
    ["This run is shown but never ranked. The lines above say why."]);
});

test("a failed run's page: plain words, what was recorded under Details, and no question for frames", async () => {
  const id = "20261201T103000Z-alder-a", raw = "no anchor event 1200 s after the start; the hook's log ends: a | b";
  const failure = {reason: `the run failed: it did not start (${raw})`, headline: "The run failed: it did not start.",
                   advice: "Run again.", details: raw + " [startup_timeout]"};
  const page = (more, zones) => pressing("results/" + id, {"/api/runs": [{id, runner: "alder", preset: "a"}],
    ["/api/runs/" + id]: Object.assign({summary: {id, runner: "alder"}, zones, checks: {counts: {fail: 1}, issues: []},
      files: [{name: "results.json", bytes: 5}, {name: "run.json", bytes: 5}],
      verdict: {verdict: "invalid", reasons: [failure.reason, "no measured pass has figures"]}}, more)});
  const world = await page({failure}, []);
  assert.deepStrictEqual(linesWith(world, "did not start", "Run again.", "log ends", "no measured pass"),
    ["The run failed: it did not start.", "Run again.", raw + " [startup_timeout]", "no measured pass has figures"]);
  // What it recorded can be opened, and stands nowhere else.
  const parts = world.under().filter(el => el.tag === "details");
  assert.deepStrictEqual(parts.map(el => wordsOf(el).join("")), ["Details" + raw + " [startup_timeout]"]);
  assert.deepStrictEqual(world.asked.filter(name => name.includes(id)), [`GET /api/runs/${id}`]);
  assert.deepStrictEqual(linesWith(world, "Frame-time distribution", "No frames were measured."),
    ["Frame-time distribution", "No frames were measured."]);
  // A time in it is the PC's own, as everywhere in the window.
  const held = await page({failure: Object.assign({}, failure, {advice: "Busy since 2026-12-01 10:00 UTC.",
                                                                details: "held since 2026-12-01 10:00 UTC [x]"})}, []);
  const at = held.RB.stamp("2026-12-01T10:00:00Z"), all = wordsOf(held.main()).join("");
  assert.deepStrictEqual([all.includes(`Busy since ${at}.`), all.includes(`held since ${at} [x]`)], [true, true]);
  // Where the words say it all there is nothing to open.
  const short = await page({failure: Object.assign({}, failure, {details: ""})}, []);
  assert.deepStrictEqual(short.under().filter(el => el.tag === "details"), []);
  // A run that was never analysed (rbench ended before that), or not to the end, may have frames: it is asked for them,
  // as ever.
  for (const more of [{files: [{name: "run.json", bytes: 5}]}, {flags: [{flag: "analysis_failed", text: "x"}]}]) {
    const cut = await page(Object.assign({failure}, more), []);
    assert.deepStrictEqual(cut.asked.filter(name => name.includes(id)).sort(),
      [`GET /api/runs/${id}`, `GET /api/runs/${id}/histogram`]);
    assert.deepStrictEqual(linesWith(cut, "No frames were measured."), []);
  }
  // A run with a measured zone is asked for both, as ever.
  const flown = await page({failure: null}, [{zone: 1, seconds: 60}]);
  assert.deepStrictEqual(flown.asked.filter(name => name.includes(id)).sort(),
    [`GET /api/runs/${id}`, `GET /api/runs/${id}/frames`, `GET /api/runs/${id}/histogram`]);
});

test("Home names the build that is not ranked: another one of the same runner may be", async () => {
  const build = (key, more) => Object.assign({runner: "birch", build: key, label: `birch ${key} (release)`, n_valid: 1,
                                              n_used: 1, n_runs: 1, fps: 30, zones: []}, more);
  const failed = build("v2", {n_valid: 0, n_used: 0, fps: null});
  const world = await pressing("home", {
    "/api/runners": [{id: "birch", display_name: "birch", builds: []}],
    "/api/compare": {picked: ["a", "b"], runs: [], builds: [build("v1"), failed],
      ranking: [Object.assign({rank: 1}, build("v1"))],
      not_ranked: [Object.assign({reason: "not ranked: none of its runs is usable (see excluded)"}, failed)],
      lead: {text: "no lead: only one build has figures", winner: null,
             warnings: ["birch: one valid run: its spread is not known"]}}});
  assert.deepStrictEqual(linesWith(world, "one valid run"), ["birch: one valid run: its spread is not known. "
    + "birch v2 (release): not ranked: none of its runs is usable"]);
});

test("Compare's pictures: a run that counts is chosen before a newer one that broke off, which is marked", async () => {
  const shots = (...at) => at.map(share => ({zone: 1, at: share, name: "island-road", hour: 12, file: `${share}.png`,
                                             small: `${share}.jpg`, width: 1600, height: 900}));
  const run = (minute, runner, used, ...at) => ({id: `20261201T10${minute}00Z-${runner}-a`, runner, build: "b", used,
                                                 build_label: "v1", screenshots: shots(...at)});
  const show = async (...runs) => {
    const world = await pressing("compare", {
      "/api/runners": ["alder", "birch"].map(id => ({id, display_name: id, builds: []})),
      "/api/compare": {picked: runs.map(r => r.id), runs, builds: [],
        ranking: ["alder", "birch"].map((runner, at) => ({runner, build: "b", rank: at + 1}))}});
    const select = words => world.under().find(el => el.tag === "select" && el.attrs["aria-label"] === words);
    return {picked: ["Left picture", "Right picture"].map(words => select(words).value), lines: shows(world),
            titles: select("Left picture").children.map(option => option.attrs.title)};
  };
  const alder = run(10, "alder", true, 25, 75), birch = run(11, "birch", true, 25, 75);
  const newer = run(12, "alder", true, 25, 75), broken = run(13, "birch", false, 25);
  const {picked, lines, titles} = await show(alder, birch, newer, broken);
  assert.deepStrictEqual(titles, [10, 11, 12, 13].map(minute => `2026-12-01 10:${minute} UTC`));
  assert.deepStrictEqual(picked, [newer.id, birch.id], "the newest that counts, of each build");
  assert.strictEqual(lines.filter(line => line === "birch v1, 2026-12-01 11:13, left out").length, 2, "in both lists");
  assert.strictEqual(lines.filter(line => /, left out$/.test(line)).length, 2, "and no other run");
  // Nothing better there: the broken one is shown, and what it lacks is explained by its name.
  assert.deepStrictEqual((await show(alder, broken)).picked, [alder.id, broken.id]);
});

test("the timed run picks a runner that rbench knows, and never another program", async () => {
  const target = (pid, exe, known, everyday = false) => ({pid, exe, front: false, everyday, known});
  const tool = target(11, "maker-tool.exe", false), game = target(12, "birch.exe", true);
  const own = target(13, "my-game.exe", false), chat = target(14, "chat.exe", false, true);
  const timed = {scenes: ["a scene"], standards: [], seconds: {default: 60}, countdown: {default: 10}};
  const card = async (targets, lab) => {
    const world = await pressing("home", {"/api/timed": Object.assign({}, timed, {targets})});
    world.RB.views.lab = async ctx => { ctx.set(world.RB.timedCard(ctx, lab ? {lab: "birch"} : {})); };
    world.RB.go("lab");
    world.RB.render();
    await settle();
    world.picked = () => {
      const select = world.under().find(el => el.tag === "select" && el.attrs["aria-label"] === "Program to record");
      const start = world.under().find(el => el.tag === "button" && wordsOf(el).join("") === "Start the countdown");
      return [select.value, !!start.disabled, linesWith(world, "Pick your game", "No game is running")];
    };
    return world;
  };
  assert.deepStrictEqual((await card([tool, game])).picked(), ["12", false, []]);
  assert.deepStrictEqual((await card([tool, chat])).picked(), ["", true, ["Pick your game in the list"]]);
  assert.deepStrictEqual((await card([])).picked(), ["", true, ["No game is running"]]);
  // Lab testing goes on looking while nothing is picked: a new program is listed, a runner is picked.
  const world = await card([tool], true);
  const listed = () => world.under().filter(el => el.tag === "option").map(el => wordsOf(el)[0])
    .filter(words => /exe/.test(words));
  world.answers["/api/timed"].targets = [tool, own];
  await world.time.tick(4000);
  assert.deepStrictEqual([listed(), world.picked()],
                         [["maker-tool.exe", "my-game.exe"], ["", true, ["Pick your game in the list"]]]);
  world.answers["/api/timed"].targets = [game, tool, own];
  await world.time.tick(4000);
  assert.deepStrictEqual(world.picked(), ["12", false, []]);
  world.asked.length = 0;
  await world.time.tick(20000);
  assert.ok(!world.asked.includes("GET /api/timed"), "a program is picked: the card looks no more");
});

/** What the page or the dialog says of what builds from source left behind: [title, detail]. */
const leftLines = (world, el) => world.under(el).filter(one => one.attrs.class === "check")
  .map(one => wordsOf(one)).filter(words => / from source left /.test(words[0])).map(words => words.slice(0, 2));
const LEFT = {id: "spruce-2", repo: "example/spruce", name: "spruce", in_library: false, bytes: 1.4e9};
const KEPT = "The source and what was built of it so far. rbench keeps it, because another try is faster with it.";

test("Runners: what a build from source left behind can be seen and removed", async () => {
  const mine = {id: "birch", repo: "example/birch", name: "birch", in_library: true, bytes: 3e8};
  const world = await pressing("runners", {"/api/runners": [Object.assign({}, RUNNERS[1], {display_name: "My birch"})],
                                           "/api/runners/leftovers": {leftovers: [mine, LEFT]}});
  assert.deepStrictEqual(leftLines(world), [["A build of My birch from source left 300.0 MB", "example/birch. " + KEPT],
                                            ["A build of spruce from source left 1.4 GB", "example/spruce. " + KEPT]]);
  const back = world.window.document.getElementById("modalBack");
  const remove = words => world.under().find(el => el.attrs["aria-label"] === `Remove what the build of ${words} left`);
  const press = async button => { button.heard.click[0]({currentTarget: button}); await settle(); };
  const answer = async words => press(world.under(back).find(el => el.tag === "button" && el.textContent === words));
  const gone = () => world.asked.filter(line => line.startsWith("DELETE"));
  await press(remove("My birch"));
  assert.ok(wordsOf(back).includes("It goes to the Recycle Bin. The next build of this project starts from the "
    + "beginning. The space is free when you empty the Recycle Bin."), wordsOf(back).join(" | "));
  await answer("Cancel");
  assert.deepStrictEqual([gone(), leftLines(world).length], [[], 2]);
  await press(remove("spruce"));
  assert.ok(wordsOf(back).some(line => line.startsWith("It goes to the Recycle Bin, and so does the build's log. ")));
  world.answers["/api/runners/leftovers"] = {leftovers: [mine]};
  await answer("Remove");
  assert.deepStrictEqual([gone(), leftLines(world).length], [["DELETE /api/runners/spruce-2/leftover"], 1]);
  // Another window removed the other one: this page hears of it. Then nothing is left, and nothing is said.
  world.answers["/api/runners/leftovers"] = {leftovers: []};
  world.streams[0].send({seq: world.RB.live.seq + 1, type: "runners_changed", t: 1, data: {runner: "birch"}});
  await world.time.tick(100);
  await settle();
  assert.deepStrictEqual([leftLines(world), linesWith(world, "Left over")], [[], []]);
});

test("Runners: a list of what is left that comes late does not bring back what was removed since", async () => {
  const world = await pressing("runners", {"/api/runners": [], "/api/runners/leftovers": {leftovers: [LEFT]}});
  const {get} = world.RB.api, late = [];
  world.RB.api.get = path => path.endsWith("/leftovers") ? new Promise(done => { late.push(done); }) : get(path);
  const hears = async type => {
    world.streams[0].send({seq: world.RB.live.seq + 1, type, t: 1, data: {task: "T1", status: "failed"}});
    await world.time.tick(100);
    await settle();
  };
  await hears("task_finished");
  await hears("runners_changed");
  late[1]({leftovers: []});
  await settle();
  late[0]({leftovers: [LEFT]});
  await settle();
  assert.deepStrictEqual([late.length, leftLines(world)], [2, []]);
});

test("Add runner: the box of a build from source that added nothing says what is left, and can remove it", async () => {
  for (const status of ["failed", "cancelled"]) {
    const world = await updating(), back = world.window.document.getElementById("modalBack");
    Object.defineProperty(world.window.Node.prototype, "isConnected", {get: () => true});
    Object.assign(world.answers, {"/api/runners/leftovers": {leftovers: [LEFT, Object.assign({}, LEFT,
      {id: "rowan", repo: "example/rowan"})]}, "/api/github/source-plan": {repo: "example/Spruce", ready: true}});
    const {post} = world.RB.api;
    world.RB.api.post = (path, body) => path === "/api/runners" ? Promise.resolve({task: "T1"}) : post(path, body);
    world.openAddRunner("source", null, {repo: "example/Spruce"});
    await settle();
    const press = async words => {
      const button = world.under(back).filter(el => el.tag === "button" && el.textContent === words).pop();
      button.heard.click[0]({currentTarget: button});
      await settle();
    };
    await press("Check");
    world.RB.confirm = async () => true;
    await press("Build and add");
    world.say("task_started", {task: "T1", kind: "build", runner: null});
    await world.ends("T1", status, "The disk is full.", {});
    const said = () => leftLines(world, world.under(back).find(el => el.attrs["data-task"] === "T1"));
    assert.deepStrictEqual(said(), [["A build of spruce from source left 1.4 GB", "example/spruce. " + KEPT]], status);
    await press("Remove");
    assert.deepStrictEqual([world.asked.filter(line => line.startsWith("DELETE")), said()],
                           [["DELETE /api/runners/spruce-2/leftover"], []]);
  }
});

test("the map says above itself why no cell has a figure, and stops saying it when one has", async () => {
  const runs = [{id: "r1", zones: [1]}, {id: "r2", zones: [1]}];
  const map = await part("map", runs, {table: () => ({base: {kind: "build_before"}})});
  const above = () => map.box.children.filter(el => !el.hidden)
    .map(el => el.tag + " " + (el.textContent || map.words(el)).slice(0, 21));
  assert.deepStrictEqual(above().slice(0, 2), ["p No cell has a figure:", "div slower-12-6-30+3+6+12"]);
  runs[1].change = {word: "faster", fps_pct: 4, p50_pct: -4, low_pct: 4, marked: false, why: [],
                    against: {kind: "build"}};
  await map.again();
  assert.deepStrictEqual(above().slice(0, 1), ["div slower-12-6-30+3+6+12"]);
  // While the runs are still being read a base may come: the cells say so, and nothing is said of the whole map.
  delete runs[1].change;
  const reading = await part("map", runs, {table: () => ({base: {kind: "build_before"}, index: {building: true}})});
  assert.ok(!reading.box.children.some(el => el.textContent));
});
