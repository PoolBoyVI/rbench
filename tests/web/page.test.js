// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The page as a whole: every script loads in the order of index.html, every screen is registered, and the helpers
// every screen formats its figures with answer as the screens expect.
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const {load, scripts, plain, touched} = require("./load.js");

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
