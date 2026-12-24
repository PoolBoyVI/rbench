// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Loads the page's own scripts (rbench/web) in plain Node, exactly as they are, so that their pure functions can be
// tested: load(["app.js", "charts.js", "advcore.js"]) gives the page's RB. The scripts are classic scripts that
// hang everything on window.RB; here they run in a vm context with stand-ins for the few things of a browser they
// touch while loading. Nothing is drawn: a function that needs the page (a view, a chart) is not for these tests.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const WEB = process.env.RBENCH_WEB || path.join(__dirname, "..", "..", "rbench", "web");
const EXAMPLES = process.env.RBENCH_EXAMPLES || path.join(__dirname, "..", "fixtures", "advanced", "examples");

// What the scripts of the last load() did to the page while they loaded (the names of the calls). A script may
// listen (addEventListener); it may not look for an element or make one before a screen is shown.
let touches = [];

function element() {
  return {classList: {add() {}, remove() {}, toggle() {}}, style: {}, append() {}, setAttribute() {},
          addEventListener() {}, replaceChildren() {}, querySelector: () => null, querySelectorAll: () => []};
}

// extra: stand-ins of the test's own, laid over the ones below before the first script runs (a clock a test can
// move: {setTimeout, clearTimeout}).
function load(files, extra) {
  const seen = touches = [];
  const touch = (name, value) => (...args) => { seen.push(name); return value(...args); };
  const document = {addEventListener() {}, getElementById: touch("getElementById", element),
                    createElement: touch("createElement", element),
                    createElementNS: touch("createElementNS", element),
                    createTextNode: touch("createTextNode", text => ({text})),
                    querySelector: touch("querySelector", () => null),
                    querySelectorAll: touch("querySelectorAll", () => []),
                    hidden: false, visibilityState: "visible", body: element()};
  const window = {document, addEventListener() {}, location: {hash: "", origin: "http://127.0.0.1:1"},
                  sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}}, history: {replaceState() {}},
                  navigator: {}, setTimeout() {}, clearTimeout() {}, setInterval() {}, clearInterval() {},
                  console, URLSearchParams, Map, Set, Node: function Node() {}, EventSource: function EventSource() {},
                  fetch: async () => { throw new Error("no network in a test"); }};
  Object.assign(window, extra || {});
  window.window = window;
  const context = vm.createContext(window);
  for (const file of files) vm.runInContext(fs.readFileSync(path.join(WEB, file), "utf8"), context, {filename: file});
  touches = seen.slice();                 // what a test calls afterwards is the test's own doing
  seen.length = 0;
  return context.RB;
}

// Every script of the page in the order index.html loads them.
function scripts() {
  const html = fs.readFileSync(path.join(WEB, "index.html"), "utf8");
  return [...html.matchAll(/<script src="([^"]+)" defer><\/script>/g)].map(found => found[1]);
}

// A value as plain data: what a function of the page returns belongs to the page's own context.
const plain = value => JSON.parse(JSON.stringify(value));

// One example answer of the engine (tests/fixtures/advanced/examples/<name>.json): {request, status, answer}. The
// engine's tests hold the same files against the real answers, so page and engine are tested on one shape.
const example = name => JSON.parse(fs.readFileSync(path.join(EXAMPLES, name + ".json"), "utf8"));

module.exports = {load, scripts, plain, example, touched: () => touches.slice(), WEB, EXAMPLES};
