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
