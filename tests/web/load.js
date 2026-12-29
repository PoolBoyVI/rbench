// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Loads the page's own scripts (rbench/web) in plain Node, exactly as they are, so that their pure functions can be
// tested: load(["app.js", "charts.js", "advcore.js"]) gives the page's RB. The scripts are classic scripts that
// hang everything on window.RB; here they run in a vm context with stand-ins for the few things of a browser they
// touch while loading. Nothing is drawn on a screen, but an element that a drawing function makes keeps what it was
// given (its tag, its attributes, its children: `tag`, `attrs`, `kids`), so that a test can read what was drawn.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

// The page shows the PC's own time. The tests have one zone, whatever the machine's is: one that is never at UTC, so
// that a time which is still in UTC is seen, and whose clocks change.
process.env.TZ = "Europe/Berlin";

const WEB = process.env.RBENCH_WEB || path.join(__dirname, "..", "..", "rbench", "web");
const EXAMPLES = process.env.RBENCH_EXAMPLES || path.join(__dirname, "..", "fixtures", "advanced", "examples");

// What the scripts of the last load() did to the page while they loaded (the names of the calls). A script may
// listen (addEventListener); it may not look for an element or make one before a screen is shown.
let touches = [];

// The page tells an element from a text by `instanceof Node`: every stand-in element is one.
function Node() {}
function element(tag) {
  const el = Object.assign(Object.create(Node.prototype), {
    tag: typeof tag === "string" ? tag : "", attrs: {}, kids: [], style: {}, dataset: {},
    classList: {add() {}, remove() {}, toggle() {}},
    append(...kids) { el.kids.push(...kids); },
    replaceChildren(...kids) { el.kids = kids; },
    setAttribute(name, value) { el.attrs[name] = String(value); },
    getAttribute: name => (name in el.attrs ? el.attrs[name] : null),
    addEventListener() {}, querySelector: () => null, querySelectorAll: () => []});
  return el;
}

// extra: stand-ins of the test's own, laid over the ones below before the first script runs (a clock a test can
// move: {setTimeout, clearTimeout}).
function load(files, extra) {
  const seen = touches = [];
  const touch = (name, value) => (...args) => { seen.push(name); return value(...args); };
  const document = {addEventListener() {}, getElementById: touch("getElementById", element),
                    createElement: touch("createElement", element),
                    createElementNS: touch("createElementNS", (_space, tag) => element(tag)),
                    createTextNode: touch("createTextNode", text => ({text})),
                    querySelector: touch("querySelector", () => null),
                    querySelectorAll: touch("querySelectorAll", () => []),
                    hidden: false, visibilityState: "visible", body: element()};
  const window = {document, addEventListener() {}, location: {hash: "", origin: "http://127.0.0.1:1"},
                  sessionStorage: {getItem: () => null, setItem() {}, removeItem() {}}, history: {replaceState() {}},
                  navigator: {}, setTimeout() {}, clearTimeout() {}, setInterval() {}, clearInterval() {},
                  console, URLSearchParams, AbortController, Map, Set, Node, EventSource: function EventSource() {},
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
