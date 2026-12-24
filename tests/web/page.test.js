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
  assert.strictEqual(RB.fmt(29.4505, 2), "29.45");
  assert.strictEqual(RB.fmt(null), "-");
  assert.strictEqual(RB.gb(7616), "7.4 GB");
  assert.strictEqual(RB.zoneText([1, 2, 3, 4, 5, 6]), "1-6");
  assert.deepStrictEqual(plain(RB.charts.axis(100, 5)), {max: 100, step: 20, ticks: [0, 20, 40, 60, 80, 100]});
});
