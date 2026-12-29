// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// "Watched runs", "Newest runs" and the map of the Advanced screen: RB.adv.panes.watch, .tape and .map. Each is an
// answer of the table's question (RB.adv.data.table) drawn as rows and cells: none has a timer or a file of its
// own. Every figure and every word of a change is the engine's; what is worked out here is where a row goes.
"use strict";
(function () {
  const RB = window.RB;
  const {h} = RB;
  const A = RB.adv, data = A.data, D = A.draw;
  const X = A.extra = {};

  const MOST_WATCH = 50;                // what the settings' file takes of watched runs
  const NEWEST = 30;                    // rows of "Newest runs"
  const MAP_RUNS = 150;                 // rows of the map
  const MOST_ROWS = 1000;               // the engine's most rows in one answer
  const SPARK = [66, 22];               // a tiny line, in px
  const VERSION_PX = "48px";            // a longer build label is cut in "Newest runs", which is narrow
  const FOLLOW_AFTER_MS = 150;          // the chart follows a cell chosen by keyboard when the keys have rested
  const MOVES = ["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End"];
  const KEY = [["slower-3", "-12"], ["slower-2", "-6"], ["slower-1", "-3"], ["level", "0"], ["faster-1", "+3"],
               ["faster-2", "+6"], ["faster-3", "+12"]];

  const T = {
    watched: "Watched runs",
    watchedSub: "Runs you keep an eye on. The tiny line is the median frame time along one zone of the measured "
      + "lap. All lines share one scale: a flatter line is a steadier run.",
    noWatched: "No watched run yet. Select a run in the table and choose Watch.",
    gone: "This run is no longer there.",
    reading: index => "Reading runs: " + A.count(index.read) + " of " + A.count(index.runs),
    stop: "Stop watching",
    newest: "Newest runs",
    newestSub: "Each against the run before it of the same build; a timed run against none. A hollow sign: "
      + "Compare would not rank the two together.",
    map: "Map",
    // With "No colour" no cell has a colour: the sentence speaks of the dashed edge alone then.
    mapSub: colours => "Zones against runs: each cell is the change of the zone's frame rate against the base, in "
      + "percent. A cell that compares runs whose conditions differ has "
      + (colours === "none" ? "" : "no colour and ") + "a dashed edge.",
    mapLabel: "Zones against runs",
    // What stands above a map in which no cell has a figure, by the base's kind.
    mapEmpty: {
      build_before: "No cell has a figure: each run is set against the build before it of the same runner, and none "
        + "of these runs has an older build with a valid flight. Choose another base at the top of this page, for "
        + "example \u201cThis run\u201d.",
      previous: "No cell has a figure: each run is set against the run before it of the same build, and none of these "
        + "runs has one. Choose another base at the top of this page, for example \u201cThis run\u201d.",
    },
    // "about": the first step is the engine's word, which follows Compare's margin (a cell that shows -2.9 % can
    // be called slower). With "No colour" the steps are shades of grey: the key does not speak of colours then.
    faster: colours => "faster (% against the base; the " + (colours === "none" ? "shades" : "colours")
      + " change at about 3, 6 and 12 %)",
    before: "the run before",
    notFlown: zone => "This run did not fly zone " + zone,
    timed: row => "A timed run has no zones: it recorded " + (row.scene ? "the scene " + row.scene
      : "a scene that was not named") + ".",
    more: (shown, matched) => A.count(shown) + " of " + A.count(matched)
      + " runs are shown. Narrow the filters to see the others.",
    noMatch: "No row matches these filters.",
  };

  // ------------------------------------------------------------------ pure: questions, rows, cells

  /** The rows of a table answer as objects: what every row carries, and its cells by column id under `cell`. */
  X.rowsOf = answer => {
    const ids = ((answer && answer.columns) || []).map(column => (column && column.id) || column);
    return ((answer && answer.data) || []).map(row => {
      const cell = {};
      ids.forEach((id, at) => { cell[id] = (row.cells || [])[at]; });
      return {run: row.run, zone: A.num(row.zone) ? Number(row.zone) : null, runner: row.runner,
              verdict: row.verdict, status: row.status, frames_state: row.frames_state,
              problem: row.problem || null, change: row.change || null,
              mode: row.mode || null, scene: row.scene || null, cell};
    });
  };
  /** Why a figure of such a row is not there (id: its column), and why the row has no change; null for a change that
      is there, or a figure whose reason the page does not know. opts: A.whyUnknown's. */
  X.whyNot = (row, id, opts) => A.whyUnknown(id, row, other => row.cell[other], opts);
  X.whyNoChange = (row, opts) => row.change && row.change.word ? null
    : A.whyNoChange(row, other => row.cell[other], opts);
  /** A build's label in few words: "v1.1.0" for "v1.1.0 (release, exe 1a1a1a1a)". */
  X.version = (runner, label) => {
    const text = RB.buildText(runner, label);
    return text.includes(" (") ? text.slice(0, text.indexOf(" (")) : text;
  };

  // What a row of the two lists shows. The median is asked too: it tells a run without results from one that lost
  // frames, and with it what a "-" says.
  const ROW_COLUMNS = ["created_utc", "runner", "build_label", "fps", "p50_ms"];
  /** The question for the watched runs' own rows: each against the page's base. */
  X.watchRequest = (watch, base) => ({rows: "runs", runs: watch.slice(0, MOST_WATCH), columns: ROW_COLUMNS, base,
                                     limit: MOST_WATCH});
  /** The question for their tiny lines: every zone's row, because each run may need another zone's. */
  X.sparkRequest = (watch, zones) => ({rows: "zones", runs: watch.slice(0, MOST_WATCH), columns: ["zone", "spark_ms"],
                                      limit: Math.min(MOST_ROWS, Math.min(watch.length, MOST_WATCH) * zones)});
  /** For every run the zone row its tiny line is drawn from: the zone the chart shows when the run flew it, else
      the run's lowest zone. rows: X.rowsOf of zone rows. Gives {<run id>: {zone, spark_ms}}. */
  X.sparkRows = (rows, zone) => {
    const out = {};
    for (const row of rows) {
      if (!A.num(row.zone)) continue;
      const have = out[row.run];
      if (have && (have.zone === zone || (row.zone !== zone && row.zone > have.zone))) continue;
      out[row.run] = {zone: row.zone, spark_ms: Array.isArray(row.cell.spark_ms) ? row.cell.spark_ms : []};
    }
    return out;
  };
  /** The one scale of all tiny lines of a list: the largest (highest minus lowest) among them; 0 without a value. */
  X.sparkSpan = lists => {
    let span = 0;
    for (const list of lists) {
      const known = (list || []).filter(A.num);
      if (known.length) span = Math.max(span, Math.max(...known) - Math.min(...known));
    }
    return span;
  };
  /** A run's time in the two narrow lists, which have no room for the year. */
  const shortTime = row => RB.stamp(row.cell.created_utc).replace(/^\d{4}-(?=\d\d-\d\d )/, "");
  /** The second line of a watched run: its day and time, and the zone its tiny line is of; of a timed run the
      scene it recorded. */
  X.whenWords = (row, zone) => shortTime(row)
    + (A.timed(row) ? " \u00b7 " + (row.scene || "timed run") : zone === null ? "" : " \u00b7 zone " + zone);
  /** The rows of "Watched runs", the run watched last first. watch: the ids as the settings keep them, in the
      order they were added. runs: X.rowsOf of the run rows; picked: X.sparkRows. reading: the engine has not read
      every run folder yet, so a run it did not give may still come; else such a run is gone. */
  X.watchRows = (watch, runs, picked, reading) => {
    const found = new Map(runs.map(row => [row.run, row]));
    return watch.slice(0, MOST_WATCH).reverse().map(id => {
      const row = found.get(id) || null, line = picked[id] || null;
      return {id, state: row ? "there" : reading ? "reading" : "gone", row, zone: line ? line.zone : null,
              spark_ms: line ? line.spark_ms : []};
    });
  };

  /** The question of "Newest runs": the engine's own first order is the newest run first. */
  X.tapeRequest = () => ({rows: "runs", columns: ROW_COLUMNS, base: {kind: "previous"}, limit: NEWEST});
  X.tapeRows = answer => X.rowsOf(answer).slice(0, NEWEST);

  /** The map's question for its rows: the runs the table's question matches, in the table's order. request: the
      table's question for run rows; base: the page's base, for a question that names none. */
  X.mapRequest = (request, base) => {
    const out = {rows: "runs", columns: ["created_utc", "runner", "build_label"],
                 base: (request && request.base) || base, limit: MAP_RUNS};
    for (const key of ["filters", "sort", "q"]) if (request && request[key] !== undefined) out[key] = request[key];
    return out;
  };
  /** ... and for its cells: the zone rows of those runs, each with its change against the base. */
  X.mapZonesRequest = (runs, base) => ({rows: "zones", runs, columns: ["zone"], base, limit: MOST_ROWS});
  /** The map: one entry per run row, with one cell per zone of `zones`. A zone the run did not fly has `flown`
      false; `change` is the engine's change of that zone's row (null: nothing to set against). A timed run flew
      no zone of the route (it recorded a scene the player named): none of its zone cells is flown, and the entry
      says so (`timed`, `scene`). A run without a row for any zone has no results, whatever it flew: `why` says it. */
  X.mapRows = (runs, zoneRows, zones) => {
    const flown = new Map();
    for (const row of zoneRows) {
      if (!A.num(row.zone) || A.timed(row)) continue;
      if (!flown.has(row.run)) flown.set(row.run, new Map());
      flown.get(row.run).set(row.zone, row.change);
    }
    return runs.map(row => {
      const own = flown.get(row.run) || new Map();
      return {run: row.run, runner: row.runner, created_utc: row.cell.created_utc,
              build_label: row.cell.build_label, change: row.change, timed: A.timed(row), scene: row.scene || null,
              why: A.timed(row) || flown.has(row.run) ? null : A.whyUnknown("p50_ms", row, () => null),
              cells: zones.map(zone => ({zone, flown: own.has(zone), change: own.has(zone) ? own.get(zone) : null}))};
    });
  };
  /** The sentence above a map in which no run has anything to be set against, else null. rows: X.mapRows; base:
      what the engine's answer says of the base. A map of timed runs alone says it in its cells. */
  X.mapEmpty = (rows, base) => rows.some(entry => !entry.timed)
    && !rows.some(entry => entry.change && entry.change.against) && T.mapEmpty[(base || {}).kind] || null;
  /** The words at the key's end: what the figures are, and where the colours (or, with "No colour", the shades)
      change. colours: the page's setting, "blue-orange" or "none". */
  X.keyWords = colours => T.faster(colours);
  /** The map card's own sentence, by the same setting. */
  X.mapWords = colours => T.mapSub(colours);
  /** The page's setting of the moment for the colours of faster and slower: "blue-orange" or "none". */
  const coloursOf = () => ((data.settings || {}).colours || {}).change === "none" ? "none" : "blue-orange";
  /** What a row of "Newest runs" stands against: the run before it, whatever the page's base is. Its words say so
      ("22.3 % slower than the run before"). */
  X.TAPE_AGAINST = T.before;
  // The engine's sentences beside a change speak of the base. This list has none, so two of them say here what is
  // true here. What is looked for are the engine's own words (rbench/advindex.py); a test holds them against it.
  const TAPE_TIMED = ["A timed run is not set against the run or the build before it: choose a run as the base.",
                      "A timed run is not set against the run before it."];
  const TAPE_BEFORE = [/^The base run is (.+): Compare would leave it out\.$/,
                       "The run before is $1: Compare would leave it out."];
  /** A change as "Newest runs" says it: the engine's, with those two sentences in the list's own words. */
  X.tapeChange = change => !change || !Array.isArray(change.why) ? change : Object.assign({}, change, {
    why: change.why.map(said => said === TAPE_TIMED[0] ? TAPE_TIMED[1] : String(said).replace(...TAPE_BEFORE))});
  /** How a cell of the map reads: {cls, text, title}. The step of the colour follows the engine's word first and
      then the figure's size; a pair that Compare would not rank together loses the colour ("differs"). why: what
      the page knows of a change that is not there (else the engine's sentence says it). */
  X.mapCell = (change, why) => {
    // A cell is not a row: where the engine's sentence speaks of "this row", the cell says "this".
    const mark = A.changeMark(change), words = A.changeWords(change).replace(" this row ", " this ");
    if (change && change.word === "the base") return {cls: "none", text: "base", title: words};
    if (!mark) return {cls: "none", text: "-", title: why || words};
    const step = A.changeStep(change), marked = !!change.marked;
    return {cls: (step ? (mark === "up" ? "faster-" : "slower-") + step : "level") + (marked ? " differs" : ""),
            text: RB.pct(change.fps_pct).replace(" %", ""),
            title: words + (marked && (change.why || []).length ? ". " + change.why.join(" ") : "")};
  };
  /** Where an arrow key leads in the map. rows: X.mapRows; at: {run, zone}, zone null for "Mean of zones". Up,
      Down, Home and End go to another run and keep the zone when that run flew it; Left and Right go along the
      zones the run flew, with "Mean of zones" last. Null when the key leads nowhere. */
  X.mapMove = (rows, at, key) => {
    const row = rows.findIndex(entry => entry.run === at.run);
    if (row < 0 || !MOVES.includes(key)) return null;
    const stops = entry => entry.cells.filter(cell => cell.flown).map(cell => cell.zone).concat([null]);
    if (key === "ArrowLeft" || key === "ArrowRight") {
      const list = stops(rows[row]);
      const here = list.includes(at.zone) ? list.indexOf(at.zone) : list.length - 1;
      const next = Math.max(0, Math.min(list.length - 1, here + (key === "ArrowLeft" ? -1 : 1)));
      return next === here ? null : {run: at.run, zone: list[next]};
    }
    const to = key === "Home" ? 0 : key === "End" ? rows.length - 1
      : Math.max(0, Math.min(rows.length - 1, row + (key === "ArrowUp" ? -1 : 1)));
    if (to === row) return null;
    return {run: rows[to].run, zone: stops(rows[to]).includes(at.zone) ? at.zone : null};
  };

  // ------------------------------------------------------------------ what the three parts share

  const cardHead = (title, sub) => h("div", {class: "card-h"},
    h("div", null, h("h2", null, title), h("div", {class: "sub small"}, sub)));
  /** Show this run in the chart of one run. zone null: the zone the chart showed last, if the run flew it. */
  const choose = (run, zone) => data.select(run, zone);
  /** Fills a list again and gives the focus back to the part that had it (its data-key). The list's own box
      stays where it is: the row that was clicked must not move away under the pointer. */
  function refill(box, kids) {
    const active = document.activeElement;
    const key = active && box.contains(active) ? active.getAttribute("data-key") : null;
    RB.fill(box, kids);
    if (!key) return;
    const again = [...box.querySelectorAll("[data-key]")].find(el => el.getAttribute("data-key") === key);
    if (again) again.focus({preventScroll: true});
  }
  /** The frame rate of a row; one that is not there says why. */
  const fpsCell = row => A.unknown(row.cell.fps) ? D.dash(X.whyNot(row, "fps")) : RB.fpsOf(row.cell.fps, row.verdict);
  /** While the engine still reads the runs folder, what a row stands against may still come. */
  const readingOf = index => ({reading: !!(index && index.building)});
  /** Asks again after a notice. A question that fails then leaves on screen what was there. */
  const later = promise => promise.catch(error => console.error(error));

  // ------------------------------------------------------------------ "Watched runs"

  async function mountWatch(ctx) {
    const list = h("ul", {class: "adv-watch"}), none = h("p", {class: "sub small"}, T.noWatched);
    const card = h("section", {class: "card"}, cardHead(T.watched, T.watchedSub), list, none);
    let runs = [], lines = [], index = null, states = {}, seq = 0;
    let span = 0;                                        // the one scale of the tiny lines on screen

    const unwatch = run => data.set(settings => {
      settings.watch = (settings.watch || []).filter(id => id !== run);
    });
    const tinyLine = entry => {
      if (entry.spark_ms.some(A.num)) return D.spark(entry.spark_ms, RB.colorOf(entry.row.runner), ...SPARK, span);
      // No line yet: the place stays, so that the figures of every row stand in one column.
      return h("span", {class: "adv-spark", title: X.whyNot(entry.row, "spark_ms", {states})});
    };
    const rowOf = entry => {
      const row = entry.row, there = entry.state === "there";
      const name = there ? RB.nameOf(row.runner) + " " + X.version(row.runner, row.cell.build_label) + ", "
        + RB.stamp(row.cell.created_utc) : entry.id;
      const stop = h("button", {type: "button", class: "adv-x", "data-key": "x " + entry.id, title: T.stop,
                                "aria-label": T.stop + " " + name, onclick: () => unwatch(entry.id)}, "x");
      if (!there) {
        // No line and no figure: the id and the sentence take the whole width of the row.
        const wide = {gridColumn: "1 / -1"};
        return h("li", null, h("div", {class: "adv-watch-row", style: {cursor: "default"}},
          h("span", {class: "adv-w1 mono small", style: wide}, entry.id),
          h("span", {class: "adv-w2 muted small", style: wide},
            entry.state === "gone" ? T.gone : T.reading(index))), stop);
      }
      const selected = !!data.sel && data.sel.run === entry.id, letter = data.onChart.indexOf(entry.id);
      const when = X.whenWords(row, entry.zone), noChange = X.whyNoChange(row, readingOf(index));
      const utc = RB.utc(row.cell.created_utc);
      return h("li", {class: selected ? "sel" : null},
        h("button", {type: "button", class: "adv-watch-row", "data-key": "row " + entry.id,
                     "aria-current": selected ? "true" : null, onclick: () => choose(entry.id, entry.zone)},
          h("span", {class: "adv-w1", title: RB.nameOf(row.runner)}, RB.rn(row.runner),
            h("span", {class: "small"}, X.version(row.runner, row.cell.build_label)),
            letter >= 0 ? D.letterBox(A.LETTERS[letter]) : null),
          // cut where the list is narrow
          h("span", {class: "adv-w2 muted small", title: when + (utc ? " (" + utc + ")" : "")}, when),
          tinyLine(entry),
          h("span", {class: "adv-w3 num"}, fpsCell(row), h("span", {class: "muted small"}, " fps")),
          h("span", {class: "adv-w4 num"}, noChange ? D.dash(noChange) : D.changeCell(row.change, true))),
        stop);
    };
    function draw() {
      const watch = data.settings.watch || [];
      const picked = X.sparkRows(lines, data.sel ? data.sel.zone : null);
      const rows = X.watchRows(watch, runs, picked, !!(index && index.building));
      span = X.sparkSpan(rows.map(entry => entry.spark_ms));
      none.hidden = rows.length > 0;
      list.hidden = !rows.length;
      refill(list, rows.map(rowOf));
      if (!card.isConnected) ctx.set(card);              // also after a first question that failed
    }
    async function ask() {
      const mine = ++seq, watch = (data.settings.watch || []).slice();
      if (watch.length) {
        const [own, zones, info] = await Promise.all([data.table(X.watchRequest(watch, data.base())),
          data.table(X.sparkRequest(watch, RB.ZONES.length)), data.columns()]);
        if (!ctx.alive || mine !== seq) return;
        runs = X.rowsOf(own);
        lines = X.rowsOf(zones);
        index = own.index || null;
        states = info.frames_states || {};
      } else {
        runs = lines = [];
      }
      draw();
    }
    ctx.offs.push(data.on(what => {
      if (!ctx.alive) return;
      if (what === "watch" || what === "base" || what === "rows") later(ask());
      else if ((what === "sel" || what === "chart") && card.isConnected) draw();
    }));
    await ask();
  }

  // ------------------------------------------------------------------ "Newest runs"

  async function mountTape(ctx) {
    const body = h("tbody");
    const card = h("section", {class: "card"}, cardHead(T.newest, T.newestSub),
      h("div", {class: "table-wrap"}, h("table", {class: "adv-table adv-tape"},
        h("thead", null, h("tr", null, h("th", null, "Date"), h("th", null, "Runner"),
          h("th", {class: "num"}, "fps"),
          h("th", {class: "num"}, "vs run", h("span", {class: "adv-unit"}, "before (%)")))), body)));
    let rows = [], index = null, seq = 0;

    // Four columns in a narrow list leave no room for the tag of a pair that Compare would not rank together (it
    // would cost every row its build): the hollow sign says it here, the card's sentence says what a hollow sign
    // is, and the cell's own words say why.
    const changeOf = row => {
      const change = X.tapeChange(row.change), why = X.whyNoChange(Object.assign({}, row, {change}), readingOf(index));
      if (why) return D.dash(why);
      const cell = D.changeCell(change, true, X.TAPE_AGAINST), tag = cell.querySelector(".tag");
      if (tag && cell.classList.contains("differs")) tag.remove();
      return cell;
    };
    const rowOf = row => {
      const selected = !!data.sel && data.sel.run === row.run;
      return h("tr", {class: "click" + (selected ? " sel" : ""), tabindex: 0, "data-key": row.run,
                      "aria-current": selected ? "true" : null, onclick: () => choose(row.run, null),
                      onkeydown: ev => {
                        if (ev.key !== "Enter" && ev.key !== " ") return;
                        ev.preventDefault();
                        choose(row.run, null);
                      }},
        h("td", null, h("time", {title: RB.utc(row.cell.created_utc)}, shortTime(row))),
        // The runner's cell takes the room the other three leave, and the style cuts a long name there with "...":
        // so the swatch and the name are plain words of the cell, not one box that cannot be cut.
        h("td", {class: "adv-who", title: RB.nameOf(row.runner)},
          RB.swatch(RB.colorOf(row.runner)), h("b", null, RB.nameOf(row.runner)), " ",
          h("span", {class: "muted small adv-clip", style: {maxWidth: VERSION_PX}, title: row.cell.build_label || null},
            X.version(row.runner, row.cell.build_label))),
        h("td", {class: "num"}, fpsCell(row)), h("td", {class: "num"}, changeOf(row)));
    };
    function draw() {
      refill(body, rows.map(rowOf));
      if (!card.isConnected) ctx.set(card);
    }
    async function ask() {
      const mine = ++seq, answer = await data.table(X.tapeRequest());
      if (!ctx.alive || mine !== seq) return;
      rows = X.tapeRows(answer);
      index = answer.index || null;
      draw();
    }
    ctx.offs.push(data.on(what => {
      if (!ctx.alive) return;
      if (what === "rows") later(ask());
      else if (what === "sel" && card.isConnected) draw();
    }));
    await ask();
  }

  // ------------------------------------------------------------------ the map: zones against runs

  /** request: the table's question of the moment for run rows. The table's card mounts the map anew when that
      question changes (the filters, the sorting, the search, the base). */
  async function mountMap(ctx, box, request) {
    const zones = RB.ZONES.map(entry => entry.zone);
    const body = h("tbody"), note = h("p", {class: "note"});
    const table = h("table", {class: "adv-table adv-map", role: "grid", "aria-label": T.mapLabel},
      h("thead", null, h("tr", null, h("th", null, "Date"), h("th", null, "Runner"), h("th", null, "Build"),
        RB.ZONES.map(entry => h("th", {class: "num", title: "Zone " + entry.zone + " " + entry.name},
          entry.zone + " " + entry.name)),
        h("th", {class: "num"}, "Mean of", h("span", {class: "adv-unit"}, "zones")))), body);
    // The key reads without colour too: every sample holds its figure, as every cell does.
    const pair = (cls, text, words) => h("span", {class: "adv-pair"}, h("span", {class: "adv-cell " + cls}, text),
      h("span", {class: "muted small"}, words));
    const keyWords = h("span", {class: "muted small"}, X.keyWords(coloursOf()));
    const key = h("div", {class: "adv-scale"}, h("span", {class: "muted small"}, "slower"),
      KEY.map(([cls, text]) => h("span", {class: "adv-cell " + cls}, text)), keyWords,
      pair("differs", "+3", "conditions differ"), pair("none", "-", "nothing to set against"));
    const scroll = h("div", {class: "table-wrap adv-scroll"}, table);
    const none = h("p", {class: "sub adv-note"}, T.noMatch), empty = h("p", {class: "sub", hidden: true});
    let rows = [], drawn = null, seq = 0, timer = null, reading = false, against = null;
    let at = null;                                       // the cell the keys stand on: {run, zone}
    const cells = new Map();                             // "<run> <zone>" -> its cell
    const name = where => where.run + " " + (where.zone === null ? "mean" : where.zone);
    ctx.offs.push(() => clearTimeout(timer));

    /** The chart follows: at once after a click or Enter, after a rest while the arrow keys move. */
    function follow(ms) {
      clearTimeout(timer);
      const go = () => { if (ctx.alive && at) choose(at.run, at.zone); };
      if (ms) timer = setTimeout(go, ms); else go();
    }
    /** One cell of the map takes the Tab key: the one the keys stand on. */
    function stand(next, focus) {
      const old = at && cells.get(name(at)), now = cells.get(name(next));
      if (!now) return;
      if (old) old.setAttribute("tabindex", "-1");
      now.setAttribute("tabindex", "0");
      at = next;
      if (focus) now.focus();
    }
    function mark() {
      for (const tr of body.children) {
        const selected = !!data.sel && tr.getAttribute("data-run") === data.sel.run;
        tr.classList.toggle("sel", selected);
        tr.setAttribute("aria-selected", selected ? "true" : "false");
      }
    }
    const cellOf = (entry, zone, change, flown) => {
      if (!flown) {
        return h("td", {class: "adv-cell none", title: entry.timed ? T.timed(entry) : entry.why || T.notFlown(zone)},
          h("span", {class: "sr-only"}, entry.timed ? "no zone" : entry.why || "not flown"));
      }
      const toCome = reading && !entry.timed && !(change && change.against) ? A.WHY.reading : null;
      const look = X.mapCell(change, entry.why || toCome), where = {run: entry.run, zone};
      const td = h("td", {class: "adv-cell " + look.cls, title: look.title, tabindex: -1, "data-key": name(where),
                          "aria-label": look.title,      // the words hold the figure: a colour says nothing aloud
                          onclick: ev => { ev.stopPropagation(); stand(where, true); follow(0); }}, look.text);
      cells.set(name(where), td);
      return td;
    };
    const rowOf = entry => h("tr", {class: "click", "data-run": entry.run, onclick: () => {
      stand({run: entry.run, zone: null}, false);
      choose(entry.run, null);
    }},
      h("td", {class: "mono"}, RB.time(entry.created_utc)), h("td", null, RB.rn(entry.runner)),
      h("td", null, X.version(entry.runner, entry.build_label)),
      entry.cells.map(cell => cellOf(entry, cell.zone, cell.change, cell.flown)),
      cellOf(entry, null, entry.change, true));

    function draw(matched) {
      const fresh = JSON.stringify([rows, matched, reading]);
      if (fresh !== drawn) {                             // the same answer again: the map stays as it is
        drawn = fresh;
        cells.clear();
        const had = document.activeElement && body.contains(document.activeElement) ? document.activeElement : null;
        const seen = !!had && Math.abs(D.outBy(had.parentNode)) < 2;
        RB.fill(body, rows.map(rowOf));
        none.hidden = rows.length > 0;
        key.hidden = scroll.hidden = !rows.length;
        note.hidden = !(matched > rows.length);
        note.textContent = matched > rows.length ? T.more(rows.length, matched) : "";
        empty.textContent = reading ? "" : X.mapEmpty(rows, against) || "";
        empty.hidden = !empty.textContent;
        // The keys stand where they stood, else on the selected run's row, else on the first.
        const flew = where => !!where && cells.has(name(where));
        const selected = data.sel && rows.find(entry => entry.run === data.sel.run);
        const first = flew(at) ? at : selected ? {run: selected.run, zone: flew(data.sel) ? data.sel.zone : null}
          : rows.length ? {run: rows[0].run, zone: null} : null;
        at = null;
        if (first) stand(first, false);
        if (first && had) {                              // as the table does it (advtable.js, drawRows)
          cells.get(name(first)).focus({preventScroll: true});
          if (seen) D.reveal(cells.get(name(first)).parentNode);
        }
      }
      mark();
      if (!key.isConnected) ctx.set(empty, key, scroll, note, none);
    }
    async function ask() {
      const mine = ++seq, base = (request && request.base) || data.base();
      const own = await data.table(X.mapRequest(request, base));
      if (!ctx.alive || mine !== seq) return;
      const runs = X.rowsOf(own);
      const cellRows = runs.length ? await data.table(X.mapZonesRequest(runs.map(row => row.run), base)) : null;
      if (!ctx.alive || mine !== seq) return;
      rows = X.mapRows(runs, X.rowsOf(cellRows), zones);
      reading = !!(own.index && own.index.building);
      against = own.base || null;
      draw(A.num(own.matched) ? own.matched : runs.length);
    }
    body.addEventListener("keydown", ev => {
      if (!at || !ev.target.closest || !ev.target.closest("td.adv-cell")) return;
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        return follow(0);
      }
      if (!MOVES.includes(ev.key)) return;
      ev.preventDefault();                               // the arrow keys move in the map, not the page
      const next = X.mapMove(rows, at, ev.key);
      if (!next) return;
      stand(next, true);
      D.reveal(cells.get(name(next)).parentNode);
      follow(FOLLOW_AFTER_MS);
    });
    ctx.offs.push(data.on(what => {
      if (!ctx.alive) return;
      if (what === "rows") later(ask());
      else if (what === "settings") keyWords.textContent = X.keyWords(coloursOf());     // "No colour" was chosen
      else if (what === "sel" && key.isConnected) {
        mark();
        // A run chosen elsewhere: the keys stand on it the next time the map is entered.
        const inside = document.activeElement && body.contains(document.activeElement);
        const row = data.sel && rows.find(entry => entry.run === data.sel.run);
        if (row && !inside) {
          const zone = cells.has(name(data.sel)) ? data.sel.zone : null;
          stand({run: row.run, zone}, false);
        }
      }
    }));
    await ask();
  }

  A.panes.watch = {title: T.watched, mount: mountWatch};
  A.panes.tape = {title: T.newest, mount: mountTape};
  // sub: the card's sentence as the page's settings of the moment have it; the table's card, which shows the map,
  // asks for it again when the settings change.
  A.panes.map = {title: T.map, sub: () => X.mapWords(coloursOf()), mount: mountMap};
})();
