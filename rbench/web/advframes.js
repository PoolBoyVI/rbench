// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// "Frames of one run", the frame chart of the Advanced screen (RB.adv.panes.frames): one flight as candles (one a
// stretch), as a line or, zoomed far in, frame by frame; the marks of the route, of the game's log and of rbench on
// the same time line; six lower charts; the longest frames of the zone and the steps of the start. The page chooses
// the window and its step, draws and reads out. Every figure and every sentence about a run is the engine's and is
// shown as it comes. The pure functions hang on RB.adv.frames and are tested with Node (tests/web).
"use strict";
(function () {
  const RB = window.RB;
  const {h, s} = RB;
  const A = RB.adv, D = A.draw, data = A.data;
  const F = A.frames = {};

  // The sentences of this card.
  const T = {
    title: "Frames of one run",
    candles: (step, of) => "Each candle is " + step + " of " + of + ": the thin line runs from the shortest to the "
      + "longest frame, the box holds the middle half, the tick is the median (half of the frames were shorter). A "
      + "filled box holds a stutter. Shorter is better.",
    line: step => "The line is the median frame time, " + step + " (half of the frames were shorter); the band is "
      + "the middle half of the frames, the thin line the longest frame. Shorter is better.",
    dots: "Every dot is one frame. A larger dot is a stutter, a hollow dot a frame that never reached the screen. "
      + "Shorter is better.",
    flight: "Every frame of the recording, from the start of the game to the last zone. Shaded parts are not "
      + "measured: loading, the warm lap and the waits between zones.",
    flightTimed: "Every frame from the start of the frame capture to its end. Shaded parts are not measured: the "
      + "countdown and what came after the recording.",
    warm: "The warm lap is flown before measuring. Its frames help to find a fault and never enter a figure.",
    hint: "Point at the chart, or click it and use the arrow keys, to read a second. With + and - you zoom.",
    select: "Select a row of the table below to see its frames.",
    inTable: "Its figures are in the table below.",
    noWarm: "This run has no warm lap.",
    noZone: "This run flew no zone.",
    noMeasured: "The measured lap of this zone was not flown.",
    warmNotFlown: "The warm lap of this zone was not flown.",
    noRecording: "The recording of this run did not end.",
    gone: "This run is no longer there.",
    startRoute: "Since the game was started (s)",
    startTimed: "Since the frame capture started (s)",
    usual: "The scale fits the usual frame times. Longer frames are cut off at the top and marked.",
    all: "The scale reaches from 0 to the longest frame.",
    showAll: "Show the whole time frame again (key 0)",
    toSecond: "Move the read-out line to this second",
    oneLook: "This window is shown frame by frame.",
  };
  // "Whole run", not "whole flight": a flight is one pass through one zone, here and in the steps of the start.
  const SCOPES = [["zone", "One zone"], ["warm", "Warm lap"], ["flight", "Whole run"]];
  // A timed run has one recording, played by hand: no zone and no warm lap.
  const TIMED_SCOPES = [["zone", "Recording"], ["flight", "Whole run"]];
  const TYPES = [["candles", "Candles"], ["line", "Line"]];
  const SCALES = [["usual", "Usual frames"], ["all", "Everything"]];
  const ASK_AFTER_MS = 150;             // the engine is asked when the window has rested this long
  const LEAST_S = 0.5;                  // the shortest window
  const NEAR_PX = 16;                   // marks closer than this share one box

  // ------------------------------------------------------------------ words

  const STEP_WORDS = {0.05: "a twentieth of a second", 0.1: "a tenth of a second", 0.25: "a quarter of a second",
                      0.5: "half a second", 1: "one second", 60: "one minute"};
  /** A stretch's length in words: "one second", "a quarter of a second", "5 seconds". */
  F.stepWords = step => STEP_WORDS[step] || step + " seconds";
  /** The card's sentence. kind: "candles", "line" or "frames" (single frames); scope: "zone", "warm", "flight";
      timed: the run is a timed run (a recording, no flight). */
  F.sentence = (kind, step, scope, timed) => {
    const first = kind === "frames" ? T.dots
      : kind === "line" ? T.line(step === 1 ? "second by second" : "in steps of " + F.stepWords(step))
        : T.candles(F.stepWords(step), scope === "flight" ? "the run" : timed ? "the recording" : "the flight");
    const more = scope === "flight" ? (timed ? T.flightTimed : T.flight) : scope === "warm" ? T.warm : "";
    return first + (more ? " " + more : "");
  };
  /** The time frames a run offers: [[id, words]]. */
  F.scopesOf = run => A.timed(run) ? TIMED_SCOPES : SCOPES;
  /** A mark's sentence for the read-out and the table view: the engine's text with a capital and a full stop;
      "About here: " before one that is placed only roughly. rbench's own lines say their counts as everywhere. */
  F.markSentence = mark => {
    const said = String(mark.text || "").trim(), text = mark.source === "rbench" ? RB.counted(said) : said;
    const whole = /[.!?]$/.test(text) ? text : text + ".";
    return mark.about ? "About here: " + whole : whole.charAt(0).toUpperCase() + whole.slice(1);
  };
  /** What stands in the place of a marks answer that did not come. A chart without marks is still a chart, and
      most reasons need no word (the next answer says what the engine could not place). One does: a file of the
      run holds something rbench cannot use (the engine's answer says `unusable`). Its sentence is kept as
      {problem} and shown under the chart; null for every other error. */
  F.withoutMarks = error => error && error.extra && error.extra.unusable ? {problem: RB.errorText(error)} : null;
  /** Whether a run's answer of status 404 is of a run that is gone (its folder was deleted). A run that is there
      and has a file rbench cannot use is answered 404 too, with `unusable`: its sentence is shown instead. */
  F.gone = error => !!error && error.status === 404 && !(error.extra && error.extra.unusable);
  /** The change of the run against the base as the line above the chart says it: "9.8 % faster than the base
      (build alder v1.0.0, median of 4 runs)." and, for a pair Compare would not rank together, the engine's
      reasons. change: the row's {word, fps_pct, marked, why, against}, or null. */
  F.changeLine = change => {
    // What the base's own runs differ by is a sentence of its own here, after the base is named.
    const spread = A.spreadWords(change);
    // A card is no row: where the engine's sentence speaks of "this row", the line says "this".
    const said = A.changeWords(change).replace(" this row ", " this ");
    const words = spread ? said.replace(": " + spread, "") : said;
    const capital = text => text.charAt(0).toUpperCase() + text.slice(1);
    if (!change || !change.word || change.word === "the base") {
      return capital(words) + (/[.!?]$/.test(words) ? "" : ".");
    }
    const against = change.against || {};
    const name = A.buildWords(against.runner, against.build_label);
    const base = against.kind === "build" ? "build " + name
      + (!A.num(against.runs) ? "" : against.runs === 1 ? ", 1 run" : ", median of " + against.runs + " runs")
      : against.kind === "run" ? "run " + name + ", " + RB.stamp(against.created_utc) : "";
    const clear = change.word === "faster" || change.word === "slower";
    const line = words + (!base ? "" : clear ? " (" + base + ")" : ", against the base (" + base + ")") + ".";
    return capital(line) + (spread ? " " + capital(spread) + "." : "")
      + (change.marked && (change.why || []).length ? " " + change.why.join(" ") : "");
  };

  // ------------------------------------------------------------------ what is shown of a run

  /** The zones a run flew (the run answer's passes), in order. */
  F.zonesOf = run => [...new Set(((run && run.passes) || []).map(pass => pass.zone).filter(A.num))]
    .sort((a, b) => a - b);
  /** Whether a pass of the run answer was flown to its end. The answer lists every pass of the run's plan; one
      that never flew, or did not end (the game closed, the run was stopped), has no frames of its own to show.
      Told by `complete`, not by `frames`: a run whose frames were never read has no frame count yet. */
  F.flown = pass => !!pass && (pass.complete === true || (pass.complete !== false && A.num(pass.duration_s)));
  /** What the chart shows of a run: {scope, zone, pass, query, seconds}. wanted: the setting chart.scope; zone: the
      selected zone (null: none); last: the zone shown last. A run's row that names no zone shows the zone shown
      last if the run flew it, else its first. A zone that was only flown in the warm lap is shown as that; a
      zone of which no pass was flown to its end is shown in the whole run, which still has its frames. query is
      the scope the engine is asked with; seconds is how long the time frame is, as far as the run answer says. */
  F.choice = (run, wanted, zone, last) => {
    const passes = (run && run.passes) || [], zones = F.zonesOf(run);
    const z = zones.includes(zone) ? zone : zones.includes(last) ? last : zones.length ? zones[0] : null;
    const of = measured => passes.find(pass => pass.zone === z && !!pass.measured === measured) || null;
    const warm = of(false), measured = of(true);
    const pass = [wanted === "warm" && warm ? warm : measured || warm, measured, warm].find(F.flown) || null;
    if (z === null || wanted === "flight" || !pass) {
      const stamps = ((run && run.start) || []).map(step => step.at_s).filter(A.num);
      return {scope: "flight", zone: z, pass: null, query: {whole: true},
              seconds: stamps.length > 1 ? Math.max(...stamps) - Math.min(...stamps) : null};
    }
    return {scope: pass.measured ? "zone" : "warm", zone: z, pass, query: {pass: pass.pass},
            seconds: A.num(pass.duration_s) ? pass.duration_s : A.num(pass.planned_s) ? pass.planned_s : null};
  };
  /** Why a time frame cannot be chosen for the zone in view (the title of its held button); null when it can.
      id: "zone" or "warm". */
  F.scopeOff = (run, id, zone) => {
    const passes = (run && run.passes) || [];
    const flew = measured => passes.some(pass => pass.zone === zone && !!pass.measured === measured && F.flown(pass));
    if (id === "zone") {
      return !F.zonesOf(run).length ? T.noZone : flew(true) ? null : A.timed(run) ? T.noRecording : T.noMeasured;
    }
    if (id !== "warm") return null;
    return !passes.some(pass => pass.measured === false) ? T.noWarm : flew(false) ? null : T.warmNotFlown;
  };
  /** The step the page asks for. how: "pass" (a whole pass: one second a candle, longer only when such candles
      would be under 3.5 px apart), "flight" (the whole flight: 3.5 px), "window" (a zoomed window: 8 px). */
  F.stepOf = (seconds, width, how, steps) => {
    if (!A.num(seconds) || !(seconds > 0)) return null;
    if (how === "window") return A.stepFor(seconds, width, 8, steps);
    const step = A.stepFor(seconds, width, 3.5, steps);
    return how === "pass" && step !== null ? Math.max(1, step) : step;
  };
  /** The plot's height: by the window's height; in the layout "Chart" what the window leaves. */
  F.plotHeight = (layout, tall, panes) => layout === "chart" ? Math.max(200, Math.min(520, tall - 430 - panes * 62))
    : tall >= 1000 ? 216 : tall >= 860 ? 196 : 176;
  /** Whether the lane of stutter ticks is drawn: the boxes are under 5 px wide, so that a filled box and a hollow
      one cannot be told apart. width: the plot's; stretches: how many are in view. */
  F.laneNeeded = (width, stretches) => stretches > 0 && A.bodyWidth(width / stretches) < 5;
  /** Whether a window is shown frame by frame: it holds at most a quarter as many frames as the plot is wide in
      pixels, and never more than the engine gives at once. frames: the sum of the stretches' n. */
  F.singleFrames = (frames, width, limit) => frames > 0 && frames <= Math.min(width / 4, limit);
  /** A window {from, to} zoomed around `at`, and moved by seconds; both stay inside the time frame span [lo, hi]. */
  F.zoomed = (view, factor, at, span) => {
    const lo = span[0], total = span[1] - lo;
    const next = A.zoom({from: view.from - lo, to: view.to - lo}, factor, at - lo, total, Math.min(LEAST_S, total));
    return {from: next.from + lo, to: next.to + lo};
  };
  F.panned = (view, seconds, span) => {
    const lo = span[0];
    const next = A.pan({from: view.from - lo, to: view.to - lo}, seconds, span[1] - lo);
    return {from: next.from + lo, to: next.to + lo};
  };
  /** How far a wheel event turned, in notches of a mouse wheel (one notch is 100 px), at most one a event. mode:
      the event's deltaMode (0 px, 1 lines, 2 pages). A precision touchpad sends dozens of events of a few px for
      one short move: each then counts for that little, not for a whole notch. */
  F.wheelNotches = (delta, mode) => {
    const px = !A.num(delta) ? 0 : mode === 1 ? delta * 100 / 3 : mode === 2 ? delta * 100 : Number(delta);
    return Math.max(-1, Math.min(1, px / 100));
  };
  /** The factor a wheel event zooms the window by: a fifth for a whole notch (1.25 out, 0.8 in). */
  F.wheelZoom = (delta, mode) => Math.pow(1.25, F.wheelNotches(delta, mode));

  // ------------------------------------------------------------------ a window of the answers

  const CANDLE_LISTS = ["part", "s", "len_s", "n", "min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms",
                        "never_shown", "stutters", "stutter_lost_ms", "fps"];
  /** A candles answer with only the stretches whose middle lies in [from_s, to_s]; its from_s and to_s are the
      window's. The lower charts are drawn from this, so that no bar stands outside the plot. */
  F.cut = (candles, from_s, to_s) => {
    const inside = i => {
      const middle = candles.s[i] + candles.len_s[i] / 2;
      return middle >= from_s && middle <= to_s;
    };
    let first = 0, end = candles.s.length;
    while (first < end && !inside(first)) first++;
    while (end > first && !inside(end - 1)) end--;
    const out = Object.assign({}, candles, {from_s, to_s});
    for (const name of CANDLE_LISTS) if (Array.isArray(candles[name])) out[name] = candles[name].slice(first, end);
    return out;
  };
  const begins = mark => A.num(mark.from_s) ? mark.from_s : mark.at_s;
  /** Whether a mark lies in [from_s, to_s). A state that lasted (from_s to at_s) counts wherever it reaches in. */
  F.touches = (mark, from_s, to_s) => A.num(mark.from_s) ? mark.from_s < to_s && mark.at_s >= from_s
    : mark.at_s >= from_s && mark.at_s < to_s;
  /** One list of a series cut to the points `keep` says yes to: every list that is as long as t_s. */
  function pointsOf(series, keep) {
    if (!series || !Array.isArray(series.t_s)) return series || null;
    const count = series.t_s.length, places = series.t_s.map((_t, k) => k).filter(keep);
    const out = {};
    for (const [name, value] of Object.entries(series)) {
      out[name] = Array.isArray(value) && value.length === count ? places.map(k => value[k]) : value;
    }
    return out;
  }
  // The legend's names for the letters several kinds of mark share.
  const SHARED = {"!": "warning (the read-out says of what)", "\u00b7": "steps of the start and the end"};
  /** A marks answer cut to a window. off: the kinds of mark that are switched off (the setting chart.marks).
      marks: those in the window that are shown; letters: [{letter, name, kinds, shown}] of every letter that has a
      mark in the window, in the legend's order, so that one that is switched off can be switched on again;
      quarters: whether a dotted quarter line is in the window; series: the lower charts' series with only the
      game's reports whose own span meets the window and the memory readings inside it. */
  F.inWindow = (answer, from_s, to_s, off) => {
    const hidden = off || [];
    const all = ((answer && answer.marks) || []).filter(mark => A.MARKS[mark.kind]
      && (F.touches(mark, from_s, to_s) || mark.at_s === to_s));
    const letters = [];
    for (const [kind, entry] of Object.entries(A.MARKS)) {
      if (!entry.letter || !all.some(mark => mark.kind === kind)) continue;
      let found = letters.find(item => item.letter === entry.letter);
      if (!found) letters.push(found = {letter: entry.letter, name: SHARED[entry.letter] || entry.name, kinds: []});
      found.kinds.push(kind);
    }
    for (const item of letters) item.shown = item.kinds.some(kind => !hidden.includes(kind));
    const series = (answer && answer.series) || {}, game = series.game, memory = series.memory;
    const length = k => game.len_s && A.num(game.len_s[k]) ? game.len_s[k] : 5;
    return {
      marks: all.filter(mark => mark.kind === "checkpoint" || !hidden.includes(mark.kind))
        .sort((a, b) => begins(a) - begins(b)),          // as the lane shows them: where each begins
      letters,
      quarters: all.some(mark => mark.kind === "checkpoint"),
      series: {game: pointsOf(game, k => game.t_s[k] > from_s && game.t_s[k] - length(k) < to_s),
               memory: pointsOf(memory, k => memory.t_s[k] >= from_s && memory.t_s[k] <= to_s)},
    };
  };
  /** Every kind of mark that wears this letter (what a legend chip switches on and off). */
  F.kindsOf = letter => Object.keys(A.MARKS).filter(kind => A.MARKS[kind].letter === letter);
  /** The boxes of the marks' lane, by pixels only: marks whose letters would lie on each other (closer than `near`
      px to the first mark of a box) share one box. xOf: seconds to pixels. Gives [{at, marks, words}] in time
      order; words is the letter when the marks are of one kind, else their number, with "~" before it when one of
      them is placed only roughly. A dotted quarter line has no box. */
  F.joinMarks = (marks, xOf, near = NEAR_PX) => {
    const boxes = [];
    const lettered = (marks || []).filter(mark => A.MARKS[mark.kind] && A.MARKS[mark.kind].letter);
    for (const mark of lettered.sort((a, b) => begins(a) - begins(b))) {
      const at = Math.max(0, xOf(begins(mark)));
      const last = boxes[boxes.length - 1];
      if (last && at - last.at < near) last.marks.push(mark); else boxes.push({at, marks: [mark]});
    }
    for (const box of boxes) {
      const kinds = new Set(box.marks.map(mark => mark.kind));
      box.words = (box.marks.some(mark => mark.about) ? "~" : "")
        + (kinds.size > 1 ? String(box.marks.length) : A.MARKS[box.marks[0].kind].letter);
    }
    return boxes;
  };

  /** What the legend must explain of the lane's boxes (F.joinMarks) besides the letters: number, a box that
      holds a number because marks of several kinds lie close together; rough, a box with "~". */
  F.boxKinds = boxes => ({number: (boxes || []).some(box => /\d/.test(box.words)),
                          rough: (boxes || []).some(box => box.words.startsWith("~"))});
  /** The notes of a chart answer that the run's line shows as tags. In the whole run none: "warm lap: not
      measured" would stand there as if the whole view were the warm lap, and the plot labels each lap itself. */
  F.notesOf = answer => !answer || answer.scope === "run" ? [] : answer.notes || [];

  // ------------------------------------------------------------------ the read-out and the table view

  /** The read-out of one frame of a frames answer, as lines; the first is the head ("27.26 s of zone 2"). */
  F.frameWords = (frames, i, scale) => {
    const t = frames.t_s[i], ms = frames.ms[i];
    const part = (frames.parts || [])[frames.part ? frames.part[i] : 0];
    const pass = part && part.kind === "pass", timed = A.timed(frames);
    const zone = A.partWords(part, null, null, timed);
    const of = !pass ? "" : timed ? " of the recording"
      : " of zone " + part.zone + (part.measured ? "" : " (warm lap: not measured)");
    const head = frames.scope === "run"
      ? A.fix(t, 2) + " s of the " + (timed ? "run" : "recording") + " (" + A.clock(t) + "): " + zone
      : A.fix(t, 2) + " s" + of;
    return [head, "one frame of " + A.ms(ms) + (scale && scale.cut(ms) ? " (above the scale)" : ""),
            // outside a zone there is no stutter rule, so nothing is said
            !pass ? null : (frames.stutters || []).includes(i) ? "a stutter" : "no stutter",
            (frames.never_shown || []).includes(i) ? "never shown" : null].filter(Boolean);
  };
  /** What the read-out says of stretch i of a candles answer: the lines, and the marks that lie in the stretch.
      marks: those of the window that are shown. */
  F.readOf = (candles, i, scale, panes, marks) => {
    const from = candles.s[i], to = from + candles.len_s[i];
    return {lines: A.readout(candles, i, scale, panes),
            marks: (marks || []).filter(mark => mark.kind !== "checkpoint" && F.touches(mark, from, to))};
  };
  const num = text => ({text, num: true});
  const marksWords = marks => marks.filter(mark => A.MARKS[mark.kind] && A.MARKS[mark.kind].letter)
    .map(mark => A.MARKS[mark.kind].letter + ": " + F.markSentence(mark)).join(" ");
  /** The table view of the candles: every value the chart and its read-out show, a row a stretch. candles: the
      answer with the lower charts' series laid on it (candles.series); marks: those of the window that are shown.
      Gives {head, rows} for RB.charts.table. */
  F.tableOf = (candles, marks) => {
    const flight = candles.scope === "run";
    const head = [flight ? "Time of the recording" : "Seconds", flight ? "Part of the run" : null, num("Frames"),
                  num("Shortest (ms)"), num("Middle half from (ms)"), num("Median (ms)"), num("Middle half to (ms)"),
                  num("Longest (ms)"), num("Stutters"), num("Lost to stutters (ms)"), num("Never shown"),
                  num("Frame rate (fps)"), num("Video memory (GB)"), num("RAM (GB)"),
                  num("Game's own frame rate (fps)"), num("Shaders being built"), "Marks"].filter(Boolean);
    const list = name => candles[name] || [];
    const whole = v => A.num(v) ? String(v) : "-";
    const rows = candles.s.map((start, i) => {
      const end = start + candles.len_s[i];
      const found = A.seriesAt(candles.series, start, end);
      const where = A.readout(candles, i)[0];            // "... of the recording: zone 2, measured lap, ..."
      const gb = name => found.memory && A.num(found.memory[name]) ? A.fix(found.memory[name] / 1024) : "-";
      return [A.span(start, end, flight), flight ? where.slice(where.indexOf(": ") + 2) : null,
              num(whole(candles.n[i])), num(A.fix(list("min_ms")[i])), num(A.fix(list("p25_ms")[i])),
              num(A.fix(list("p50_ms")[i])), num(A.fix(list("p75_ms")[i])), num(A.fix(list("max_ms")[i])),
              num(whole(list("stutters")[i])), num(A.fix(list("stutter_lost_ms")[i], 0)),
              num(whole(list("never_shown")[i])), num(A.fix(list("fps")[i])), num(gb("vram_mb")), num(gb("ram_mb")),
              num(found.game ? A.fix(found.game.fps) : "-"), num(found.game ? whole(found.game.being_made) : "-"),
              marksWords((marks || []).filter(mark => F.touches(mark, start, end)))].filter(cell => cell !== null);
    });
    return {head, rows};
  };
  /** The table view of single frames: a row a frame. */
  F.frameTable = (frames, marks) => {
    const stutters = new Set(frames.stutters || []), never = new Set(frames.never_shown || []);
    return {
      head: ["Second", num("Frame time (ms)"), "Stutter", "Never shown", "Marks"],
      rows: frames.t_s.map((t, i) => [A.fix(t, 3), num(A.fix(frames.ms[i])), stutters.has(i) ? "yes" : "",
        never.has(i) ? "yes" : "",
        // a frame is the time that ended at its stamp
        marksWords((marks || []).filter(mark => F.touches(mark, t - frames.ms[i] / 1000, t + 1e-6)))]),
    };
  };
  /** The head of the start table's second column: a route flight counts from the game's start, a timed run (whose
      game was running already) from the start of the frame capture. */
  F.startHead = run => A.timed(run) ? T.startTimed : T.startRoute;
  /** The steps of the start as the rows of their table: [step, seconds since the game was started, how long it
      took], one decimal, "-" where the engine has no figure. */
  F.startRows = start => (start || []).map(step => {
    const one = v => A.num(v) ? A.fix(Math.round(v * 10) / 10 + 0) : "-";       // + 0: never "-0.0"
    const text = String(step.text || step.step || "");
    return [text.charAt(0).toUpperCase() + text.slice(1), one(step.at_s), one(step.took_s)];
  });
  /** Of a table answer, what the run's line needs: {preset, change}; null when the run has no row. */
  F.rowOf = (answer, run) => {
    const row = ((answer && answer.data) || []).find(entry => entry.run === run);
    if (!row) return null;
    const at = ((answer.columns || []).findIndex(column => (column.id || column) === "preset"));
    return {preset: at >= 0 ? row.cells[at] : null, change: row.change || null};
  };

  // ------------------------------------------------------------------ the card

  let lastZone = null;                  // the zone shown last, for a run's row that names none (not kept)
  let clips = 0;                        // every drawing has a clip path of its own name

  const press = (seg, options, value) => [...seg.children].forEach((button, n) =>
    button.setAttribute("aria-pressed", String(options[n][0] === value)));
  const chartOf = () => Object.assign({type: "candles", scale: "usual", scope: "zone", step_s: null, panes: [],
                                       marks: []}, data.settings && data.settings.chart);
  const setChart = change => data.set(settings => {
    settings.chart = chartOf();
    change(settings.chart);
  });
  const letterBox = (letter, about) => h("span", {class: "adv-letter mark", "aria-hidden": "true"},
    (about ? "~" : "") + letter);

  /** The card without a chart: nothing is selected. */
  function plainCard(words) {
    return h("section", {class: "card adv-chart"},
      h("div", {class: "card-h"}, h("h2", null, T.title), h("div", {class: "row"}, data.modeSwitch())),
      h("p", {class: "sub adv-note"}, words));
  }

  function mount(ctx, box) {
    // run: the run answer; row: {preset, change}; chosen: F.choice; span: the time frame [from, to]; view: the
    // window; candles, frames, marks: the answers in use; at: the second of the read-out line (null: none), y: the
    // pointer's height there; waits: the frames come when the benchmark has finished; geo: the last drawing's
    // measures.
    const st = {id: null, run: null, row: null, chosen: null, steps: [], limit: 6000, span: null, view: null,
                candles: null, frames: null, marks: null, problem: null, waits: false, at: null, y: null, geo: null,
                asked: 0, loads: 0, rows: 0, first: true, drag: null, controlsFor: null, segs: {}, gone: false};
    let timer = null, pending = false, shownCard = false;
    ctx.offs.push(() => clearTimeout(timer));

    const subEl = h("span"), strip = h("div", {class: "adv-strip"}), controls = h("div", {class: "adv-controls"});
    const read = h("div", {class: "adv-read"}), message = h("p", {class: "sub adv-note hidden"});
    const host = h("div", {class: "adv-plot", tabindex: 0, role: "slider", "aria-orientation": "horizontal",
                           "aria-label": "Frame chart", style: {userSelect: "none"}});
    const chips = h("div", {class: "adv-panes"}), small = h("div", {class: "adv-small"});
    const notes = h("div", {class: "adv-notes"}), tableBox = h("div");
    const chart = h("div", null, read, host, chips, small, notes);
    // The table view is the chart's twin: the same window, every value the chart and its read-out show.
    const fillTable = () => {
      const off = chartOf().marks || [];
      const marks = st.candles ? F.inWindow(st.marks, st.candles.from_s, st.candles.to_s, off).marks : [];
      const table = st.problem || !st.candles ? {head: ["Seconds", num("Frames")], rows: []}
        : st.frames ? F.frameTable(st.frames, marks) : F.tableOf(st.candles, marks);
      RB.fill(tableBox, D.tallTable(RB.charts.table(table.head, table.rows)));
    };
    // The run's line and the controls stand above both views: zone, time frame and zoom choose the table's rows
    // too. So does the sentence that stands in the plot's place when there are no frames to show.
    const card = RB.charts.card(T.title, subEl, chart, tableBox, h("div", null, strip, controls, message),
                                data.modeSwitch());
    card.classList.add("adv-chart");

    // The plot's width: that of its box; while the table view hides the box, the width it had last.
    let wide = 0, late = false;
    const plotWidth = () => Math.max(320, Math.floor(host.clientWidth || wide)) - D.LEFT - D.RIGHT;
    const whole = () => !st.view || !st.span
      || (st.view.from <= st.span[0] + 1e-6 && st.view.to >= st.span[1] - 1e-6);
    const panesOf = () => st.frames ? [] : Object.keys(D.PANES).filter(key => (chartOf().panes || []).includes(key));

    // -------------------------------------------------------------- the run's line, the controls, the chips

    function fillStrip() {
      const run = st.run;
      if (!run) return RB.fill(strip);
      const row = st.row, change = row ? row.change : null, mark = A.changeMark(change);
      const on = data.onChart.indexOf(run.run);
      const letter = on >= 0 ? D.letterBox(A.LETTERS[on]) : null;
      if (letter) letter.title = "On the chart as " + A.LETTERS[on];
      const answer = st.frames || st.candles;
      RB.fill(strip, RB.rn(run.runner, null, RB.nameOf(run.runner, run.runner_name)),
        h("span", null, RB.buildText(run.runner, run.build_label)),
        h("span", {class: "muted small"}, row && row.preset ? "preset " + row.preset + " \u00b7 " : null,
          RB.time(run.created_utc)),
        RB.verdictBadge(run.verdict, run.status),
        F.notesOf(answer).map(note => h("span", {class: "tag warn"}, note)), letter,
        // the sign of a change that Compare would not rank is hollow here too, as in every table of the page
        row ? h("span", {class: "adv-selwords", title: RB.utc(((change || {}).against || {}).created_utc)}, !mark ? null
          : h("span", {class: "adv-change" + (change.marked ? " differs" : "")}, D.changeMark(mark)),
          F.changeLine(change)) : null);
    }

    function buildControls() {
      const run = st.run, zones = F.zonesOf(run), chosen = st.chosen, kept = chartOf(), timed = A.timed(run);
      const zoneSeg = RB.seg("Zone", zones.map(zone => [zone, String(zone)]), chosen.zone,
                             value => data.select(st.id, value));
      [...zoneSeg.children].forEach((button, n) => {
        const pass = run.passes.find(entry => entry.zone === zones[n]);
        button.title = "Zone " + zones[n] + (pass && pass.name ? " " + pass.name : "");
      });
      const scopes = F.scopesOf(run);
      const scopeSeg = RB.seg("Time frame", scopes, chosen.scope, value => setChart(now => { now.scope = value; }));
      const typeSeg = RB.seg("Chart type", TYPES, kept.type === "line" ? "line" : "candles",
                             value => setChart(now => { now.type = value; }));
      const scaleSeg = RB.seg("Scale", SCALES, kept.scale === "all" ? "all" : "usual",
                              value => setChart(now => { now.scale = value; }));
      scaleSeg.children[0].title = T.usual;
      scaleSeg.children[1].title = T.all;
      const zoom = h("div", {class: "adv-zoom", role: "group", "aria-label": "Zoom"},
        RB.button("\u2212", () => zoomBy(2), "small", {"aria-label": "Zoom out", title: "Zoom out"}),
        RB.button("+", () => zoomBy(0.5), "small", {"aria-label": "Zoom in", title: "Zoom in"}),
        RB.button("Show all", () => showAll(), "small", {title: T.showAll}));
      st.segs = {zone: zoneSeg, zones, scope: scopeSeg, scopes, type: typeSeg, scale: scaleSeg};
      // A label stays with its control when the row breaks in a narrow window.
      const named = (label, control) => h("span", {class: "adv-field"}, h("span", {class: "adv-lab"}, label), control);
      // rest: what a run without a chart does not show. It keeps "Zone" and "Time frame": another zone or another
      // time frame may have the frames that the one in view lacks.
      st.rest = [typeSeg, named("Scale", scaleSeg), zoom];
      // A timed run recorded a scene the player named, no zone of the route: there is nothing to choose.
      const place = timed ? named("Scene", h("span", null, A.sceneWords(run))) : zones.length ? named("Zone", zoneSeg)
        : null;
      RB.fill(controls, place, named("Time frame", scopeSeg), st.rest);
      st.controlsFor = st.id;
    }
    /** The controls say what is shown, also after a change that was not made here ("Reset this page"). */
    function syncControls() {
      const kept = chartOf(), segs = st.segs;
      if (!segs.scope) return;
      press(segs.zone, segs.zones.map(zone => [zone]), st.chosen.zone);
      press(segs.scope, segs.scopes, st.chosen.scope);
      // A time frame that has no frames for the zone in view is held, and says why.
      segs.scopes.forEach(([id], n) => {
        const why = F.scopeOff(st.run, id, st.chosen.zone);
        segs.scope.children[n].disabled = !!why;
        segs.scope.children[n].title = why || "";
      });
      press(segs.type, TYPES, kept.type === "line" ? "line" : "candles");
      press(segs.scale, SCALES, kept.scale === "all" ? "all" : "usual");
      for (const button of segs.type.children) {         // single frames have one look
        button.disabled = !!st.frames;
        button.title = st.frames ? T.oneLook : "";
      }
      [...chips.querySelectorAll("button")].forEach(button =>
        button.setAttribute("aria-pressed", String((kept.panes || []).includes(button.dataset.pane))));
    }
    function buildChips() {
      const ticked = chartOf().panes || [];
      RB.fill(chips, h("span", {class: "adv-lab"}, "Lower charts"), Object.keys(D.PANES).map(key =>
        h("button", {type: "button", class: "chip tick", "data-pane": key,
                     "aria-pressed": String(ticked.includes(key)), onclick: () => setChart(now => {
                       const had = (now.panes || []).includes(key);
                       // kept in the order the charts are drawn in
                       now.panes = Object.keys(D.PANES).filter(pane => pane === key ? !had
                         : (now.panes || []).includes(pane));
                     })}, D.PANES[key].chip)));
    }

    /** Under the chips, no chart: the longest frames of the pass in view, each a button that moves the read-out
        line to its second; in the whole flight the steps of the start and how long each took. */
    function fillSmall() {
      const chosen = st.chosen, run = st.run;
      if (chosen.scope === "flight") {
        const rows = F.startRows(run.start);
        return RB.fill(small, rows.length ? h("div", {class: "adv-start"}, h("h3", null, "Start of this run"),
          h("div", {class: "table-wrap"}, h("table", {class: "adv-table"},
            h("thead", null, h("tr", null, h("th", null, "Step"),
              h("th", {class: "num"}, F.startHead(run)), h("th", {class: "num"}, "Took (s)"))),
            h("tbody", null, rows.map(row => h("tr", null, h("td", null, row[0]), h("td", {class: "num"}, row[1]),
              h("td", {class: "num"}, row[2]))))))) : null);
      }
      const worst = (chosen.pass && chosen.pass.worst) || [];
      RB.fill(small, worst.length ? h("div", {class: "adv-worst"},
        h("span", {class: "adv-lab"}, "Longest frames of this " + (A.timed(run) ? "recording" : "zone")
          + (chosen.pass.measured ? "" : " (warm lap: not measured)")),
        worst.map(([second, ms]) => h("button", {type: "button", class: "chip", title: T.toSecond,
                                                 onclick: () => showAt(second)},
          A.ms(ms), h("span", {class: "muted"}, "at " + A.fix(second, 2) + "\u00a0s")))) : null);
    }

    /** What the engine says it could not place or did not keep, each sentence once. */
    function fillNotes() {
      const out = [], answer = st.marks || {};
      if (answer.problem) out.push(answer.problem);        // the marks could not be made: the engine's sentence
      for (const name of ["route", "game", "rbench"]) {
        const source = (answer.sources || {})[name];
        if (source && source.known === false && source.text && !out.includes(source.text)) out.push(source.text);
      }
      const memory = (answer.series || {}).memory, ticked = panesOf();
      if (memory && memory.known === false && memory.text && (ticked.includes("memory") || ticked.includes("ram"))) {
        const peaks = memory.peaks || {};
        const highest = [A.num(peaks.vram_mb) ? "video memory " + RB.gb(peaks.vram_mb) : null,
                         A.num(peaks.ram_mb) ? "RAM " + RB.gb(peaks.ram_mb) : null].filter(Boolean);
        out.push(memory.text + (highest.length ? " Highest: " + highest.join(", ") + "." : ""));
      }
      RB.fill(notes, out.map(words => h("p", {class: "note"}, words)));
    }

    // -------------------------------------------------------------- the legend and the read-out

    function markChip(item) {
      return h("button", {type: "button", class: "chip adv-markchip", "data-letter": item.letter,
                          "aria-pressed": String(item.shown),
                          title: (item.shown ? "Hide" : "Show") + " the marks: " + item.name,
                          onclick: () => {
                            const kinds = F.kindsOf(item.letter);
                            setChart(now => {
                              const rest = (now.marks || []).filter(kind => !kinds.includes(kind));
                              now.marks = item.shown ? rest.concat(kinds) : rest;
                            });
                            // the legend was drawn anew: the chip that was used keeps the keyboard
                            const again = [...read.querySelectorAll("button")]
                              .find(button => button.dataset.letter === item.letter);
                            if (again) again.focus();
                          }}, letterBox(item.letter), item.name);
    }
    function legend() {
      const geo = st.geo;
      if (!geo) return h("span", {class: "muted"}, T.hint);
      const color = geo.color;
      const lineKey = thin => s("svg", {width: 22, height: 6, "aria-hidden": "true"},
        s("line", {x1: 0, x2: 22, y1: 3, y2: 3, stroke: color, "stroke-width": thin ? 1 : 2,
                   "stroke-opacity": thin ? 0.6 : null}));
      const sign = (cls, style, words) => h("span", null, h("span", {class: cls, "aria-hidden": "true", style}), words);
      return [
        geo.kind !== "line" ? null : [h("span", null, lineKey(false), "median"),
          h("span", null, lineKey(true), "longest frame (thin line)"),
          sign("adv-band", {background: color}, "middle half")],
        geo.letters.length ? h("span", {class: "muted"}, "Marks:") : null, geo.letters.map(markChip),
        // A box can hold a number or a "~" in place of a letter: no chip (they switch nothing), but a key.
        geo.boxKinds.number ? h("span", null, letterBox("2"), "marks close together: their number") : null,
        geo.boxKinds.rough ? h("span", null, letterBox("~"), "placed only roughly") : null,
        geo.cut ? h("span", null, h("span", {class: "adv-uparrow", "aria-hidden": "true", style: {color}}, "\u25b2"),
          "longer than the scale") : null,
        geo.lane ? sign("adv-stut", {background: color}, "holds a stutter") : null,
        geo.quarters ? sign("adv-dots", null, "quarters of the " + (A.timed(st.run) ? "recording" : "zone")) : null,
        h("span", {class: "muted"}, T.hint)];
    }
    // The strip of the legend and the read-out only grows while one time frame is shown: when the read-out goes
    // away, nothing below it moves under the pointer that is on its way there.
    let reading = true, readTall = 0;
    const keepTall = () => {
      const tall = read.offsetHeight;
      if (tall > readTall) {
        readTall = tall;
        read.style.minHeight = tall + "px";
      }
    };
    const freeTall = () => {
      readTall = 0;
      read.style.minHeight = "";
    };
    /** The read-out goes away: the legend stands in its place. anew: the legend is drawn again also when it stands
        already (a new drawing may show other marks). A legend that stands is otherwise left alone: its chips
        must not be made anew under a click, which also takes the keyboard from the plot. */
    function clear(anew) {
      st.at = null;
      const geo = st.geo;
      if (geo) for (const el of [geo.cross, geo.level, geo.levelText]) el.setAttribute("visibility", "hidden");
      host.removeAttribute("aria-valuetext");
      host.setAttribute("aria-valuenow", String(st.view ? Number(st.view.from.toFixed(3)) : 0));
      if (!reading && !anew) return;
      reading = false;
      RB.fill(read, legend());
      keepTall();
    }
    /** The read-out line at second t; false when the page has no stretch (or frame) of the window there. y: the
        pointer's height in the plot (with the keys: the stretch's median); boxed: the marks of the box the pointer
        is on, which the read-out then lists each. */
    function show(t, y, boxed) {
      const geo = st.geo, candles = st.candles, frames = st.frames, view = st.view;
      if (!geo || !candles) return false;
      let found, middle, median;                         // middle: where the line stands
      if (frames) {
        if (!frames.t_s.length) return false;
        const i = frames.t_s.reduce((best, v, k) => Math.abs(v - t) < Math.abs(frames.t_s[best] - t) ? k : best, 0);
        const ends = frames.t_s[i];
        if (ends < view.from || ends > view.to) return false;
        found = {lines: F.frameWords(frames, i, geo.scale),
                 marks: geo.marks.filter(mark => mark.kind !== "checkpoint"
                   && F.touches(mark, ends - frames.ms[i] / 1000, ends + 1e-6))};
        middle = ends;
        median = frames.ms[i];
      } else {
        const i = A.hit(candles, t);
        if (i < 0 || candles.s[i] > view.to || candles.s[i] + candles.len_s[i] < view.from) return false;
        found = F.readOf(candles, i, geo.scale, geo.panes, geo.marks);
        // a stretch that is half in the window is read at the part of it that is in sight
        middle = Math.max(view.from, Math.min(view.to, candles.s[i] + candles.len_s[i] / 2));
        median = candles.p50_ms[i];
      }
      // The second that was asked for is kept, not the stretch's middle: zooming around the line does not drift.
      st.at = Math.max(view.from, Math.min(view.to, t));
      const cx = D.px(geo.x(middle));
      geo.cross.setAttribute("x1", cx);
      geo.cross.setAttribute("x2", cx);
      geo.cross.setAttribute("visibility", "visible");
      const cy = A.num(y) ? y : A.num(median) ? geo.scale.y(median) : null;
      const level = cy !== null && cy >= 0 && cy <= geo.height;
      if (level) {
        const value = geo.scale.lo + (geo.height - cy) / geo.height * (geo.scale.hi - geo.scale.lo);
        geo.level.setAttribute("y1", D.px(cy));
        geo.level.setAttribute("y2", D.px(cy));
        geo.levelText.setAttribute("transform", `translate(0 ${Math.round(cy)})`);
        geo.levelText.lastChild.textContent = A.fix(value, 1);
      }
      for (const el of [geo.level, geo.levelText]) el.setAttribute("visibility", level ? "visible" : "hidden");
      const marks = boxed || found.marks;
      host.setAttribute("aria-valuenow", String(Number(middle.toFixed(3))));
      host.setAttribute("aria-valuetext", found.lines.concat(marks.map(F.markSentence)).join(", "));
      RB.fill(read, h("b", null, found.lines[0]), found.lines.slice(1).map(line => h("span", null, line)),
        marks.map(mark => h("span", {class: "adv-read-mark"},
          letterBox(A.MARKS[mark.kind].letter, mark.about), F.markSentence(mark))));
      reading = true;
      keepTall();
      return true;
    }
    /** The pointer reads a second. Its height is kept, so that a new drawing puts the level line back there. */
    const point = (t, y, boxed) => {
      st.y = A.num(y) ? y : null;
      if (!show(t, y, boxed)) clear();
    };

    // -------------------------------------------------------------- the drawing

    function scaleFor(shown, frames, kind, height) {
      if (frames) {                                      // single frames: fitted to their own middle half
        if (!frames.ms.length) return A.scaleLive([], [], height);
        const sorted = frames.ms.slice().sort((a, b) => a - b);
        const q = p => sorted[Math.max(0, Math.ceil(p * sorted.length) - 1)];
        return A.scaleOf(kind, {min_ms: frames.ms, max_ms: frames.ms, p25_ms: frames.ms.map(() => q(0.25)),
                                p75_ms: frames.ms.map(() => q(0.75))}, height);
      }
      return shown.n.some(Boolean) ? A.scaleOf(kind, shown, height) : A.scaleLive([], [], height);
    }

    /** Draws the window from the answers the page has. While the window moves this is all that happens; the engine
        is asked when it rests, and the scale is worked out anew only for new answers. */
    function draw() {
      const candles = st.candles, frames = st.frames, view = st.view;
      if (st.problem || !candles || !view) return;
      late = !host.clientWidth;                          // not in sight (the table view is): drawn when it is again
      if (late) return;
      wide = host.clientWidth;
      const kept = chartOf(), run = st.run;
      const color = RB.colorOf(run.runner);
      const width = plotWidth(), panes = panesOf();
      const height = F.plotHeight(data.layout(), window.innerHeight, panes.length);
      const shown = F.cut(candles, view.from, view.to);
      const cut = F.inWindow(st.marks, view.from, view.to, kept.marks || []);
      // A strip without anything to draw says why in one line (D.lowerPane); the whole sentence of a run that kept
      // no readings stands under the chips.
      shown.series = cut.series;
      const kind = frames ? "frames" : kept.type === "line" ? "line" : "candles";
      const lane = kind === "candles" && F.laneNeeded(width, (view.to - view.from) / candles.step_s);
      const lift = lane ? D.STUTTER_LANE : 0, top = D.LANE + lift + 12;
      const below = panes.reduce((sum, key) => sum + D.paneHeight(key, shown), 0);
      const total = top + height + D.AXIS + below + 6;
      const x = A.xOf(view.from, view.to, width);
      const key = [kept.scale, height, frames ? "f" : "c"].join(" ");
      if (!st.scale || st.scaleFor !== candles || st.scaleKey !== key) {
        st.scale = scaleFor(shown, frames, kept.scale, height);
        st.scaleFor = candles;
        st.scaleKey = key;
      }
      const scale = st.scale;
      const full = width + D.LEFT + D.RIGHT;
      const svg = s("svg", {viewBox: `0 0 ${full} ${total}`, width: full, height: total, "aria-hidden": "true"});
      const clip = "adv-frames-clip-" + (++clips);
      svg.append(s("defs", null, s("clipPath", {id: clip}, s("rect", {x: 0, y: -2, width, height: height + 2}))));
      const plot = s("g", {transform: `translate(${D.LEFT} ${top})`});
      // What is not measured is shaded: the warm lap, and in the whole flight everything outside the measured zones.
      const flight = candles.scope === "run", parts = candles.parts || [];
      const warm = !flight && parts.length > 0 && parts.every(part => part.measured === false);
      if (flight || warm) plot.append(s("rect", {x: 0, y: 0, width, height, class: "adv-band-off"}));
      const words = [], timed = A.timed(run);
      let lap = null;
      for (const part of flight ? parts : []) {
        const b0 = Math.max(0, x(part.from_s)), b1 = Math.min(width, x(part.to_s));
        if (part.kind !== "pass" || b1 <= b0) continue;
        if (part.measured) plot.append(s("rect", {x: b0, y: 0, width: b1 - b0, height, fill: RB.SURFACE}));
        if (b1 - b0 > 16 && !timed) {                     // a timed run has no zone to name
          words.push(D.text((b0 + b1) / 2, height - 5, "middle", String(part.zone), "small adv-inplot"));
        }
        if (part.measured !== lap) {                     // said once, where each lap comes into view
          lap = part.measured;
          words.push(D.text(b0 + 4, 12, "start", timed ? "the recording" : part.measured ? "measured lap"
            : "warm lap: not measured", "small adv-inplot"));
        }
      }
      if (warm) words.push(D.text(4, 12, "start", "warm lap: not measured", "small adv-inplot"));
      D.grid(plot, scale, width, height, "ms");
      D.marksLane(plot, cut.marks, x, width, height, {lift});
      if (lane) {
        plot.append(s("line", {x1: 0, x2: width, y1: -D.STUTTER_LANE + 2.5, y2: -D.STUTTER_LANE + 2.5,
                               stroke: RB.GRID, "stroke-width": 1}));
        plot.append(s("path", {d: D.stutterTicks(shown, x, -D.STUTTER_LANE - 1), fill: color}));
      }
      const inner = s("g", {"clip-path": `url(#${clip})`});
      if (frames) D.dots(inner, frames, x, scale, color);
      else if (kind === "line") D.line(inner, candles, x, scale, color);
      else D.candles(inner, candles, x, scale, color);
      plot.append(inner);
      for (const word of words) plot.append(word);
      // A window without a frame (a zone whose frames the capture lost) says so: an empty grid says nothing.
      if (!frames && D.noFrames(shown)) {
        plot.append(D.text(width / 2, height / 2, "middle", D.noFrameWords(shown)));
      }
      D.timeAxis(plot, view.from, view.to, width, height, flight);
      let paneTop = height + D.AXIS + D.PANE_GAP;
      for (const pane of panes) {
        D.lowerPane(plot, pane, shown, x, width, paneTop, color);
        paneTop += D.paneHeight(pane, shown);
      }
      const bottom = height + D.AXIS + below;
      const cross = s("line", {y1: -4 - lift, y2: bottom, class: "adv-cross", visibility: "hidden"});
      const level = s("line", {x1: 0, x2: width, class: "adv-cross", visibility: "hidden"});
      const levelText = s("g", {class: "adv-level", visibility: "hidden"},
        s("rect", {x: -D.LEFT + 2, y: -9, width: D.LEFT - 6, height: 17, rx: 4}), D.text(-8, 4, "end", ""));
      plot.append(cross, level, levelText);
      svg.append(plot);
      RB.fill(host, svg);
      // Where the lane's boxes stand (as D.marksLane lays them out): the pointer on one reads each of its marks.
      const joined = F.joinMarks(cut.marks, x);
      const boxes = joined.map(item => {
        const across = Math.max(14, Math.round(item.words.length * 6.4) + 7);
        return {left: Math.max(0, Math.min(width - across, item.at - 7)), wide: across, marks: item.marks};
      });
      const tops = frames ? frames.ms : shown.max_ms;
      st.geo = {width, height, top, bottom, lift, full, x, scale, color, kind, lane, panes, marks: cut.marks, boxes,
                boxKinds: F.boxKinds(joined), letters: cut.letters, quarters: cut.quarters,
                cut: tops.some(v => A.num(v) && scale.cut(v)), cross, level, levelText};
      host.setAttribute("aria-valuemin", String(st.span[0]));
      host.setAttribute("aria-valuemax", String(st.span[1]));
      // The line stays where it was; while the stretches of a new window are on their way it only hides.
      const at = st.at;
      if (at === null || !show(at, st.y)) {
        clear(true);
        if (pending) st.at = at;
      }
    }

    /** Everything that follows the answers: the sentence, the run's line, the table view, the small parts. */
    function render() {
      const kept = chartOf();
      host.style.opacity = "";
      const none = !!st.problem;
      for (const el of [read, host, chips, small, notes].concat(st.rest || [])) el.classList.toggle("hidden", none);
      message.classList.toggle("hidden", !none);
      fillStrip();
      fillTable();
      if (none) {
        st.geo = null;
        RB.fill(host);
        RB.fill(subEl);
        // a run without a frame file has its figures in the table of all runs; the page adds only where
        return RB.fill(message, st.problem, st.run && st.run.frames_state === "none" ? " " + T.inTable : null);
      }
      if (!st.candles) return;
      const kind = st.frames ? "frames" : kept.type === "line" ? "line" : "candles";
      RB.fill(subEl, F.sentence(kind, st.candles.step_s, st.chosen.scope, A.timed(st.run)));
      chips.classList.toggle("hidden", !!st.frames);          // with single frames no lower chart is drawn
      syncControls();
      fillSmall();
      fillNotes();
      draw();
    }

    // -------------------------------------------------------------- asking the engine

    function fail(error) {
      st.problem = RB.errorText(error);
      st.waits = error && error.status === 409;          // "busy": the frames come when the benchmark has finished
      st.candles = st.frames = st.marks = null;
      render();
    }

    /** The window as the engine is asked for it: {step} for the whole time frame, {from, to, step} zoomed. A step
        the page cannot choose yet (no ladder, a length nobody knows) is left to the engine. */
    function windowOf(width) {
      const total = st.span ? st.span[1] - st.span[0] : st.chosen.seconds;
      const stepAll = F.stepOf(total, width, st.chosen.scope === "flight" ? "flight" : "pass", st.steps);
      if (whole()) return stepAll === null ? {} : {step: stepAll};
      const step = F.stepOf(st.view.to - st.view.from, width, "window", st.steps);
      // zooming in never makes the stretches longer than those of the whole time frame
      return {from: Number(st.view.from.toFixed(3)), to: Number(st.view.to.toFixed(3)),
              step: stepAll !== null && step !== null ? Math.min(step, stepAll) : step};
    }

    /** Asks the stretches of the window at the page's step, the marks of the time frame (kept by RB.adv.data) and,
        when the window holds few enough frames, every frame of it. */
    async function ask() {
      const mine = ++st.asked, id = st.id, chosen = st.chosen;
      const width = plotWidth(), all = whole();
      const how = chosen.scope === "flight" ? "flight" : "pass";
      const win = windowOf(width);
      const stale = () => !ctx.alive || mine !== st.asked;
      let candles, marks, frames = null;
      // A chart without marks is still a chart: what the engine could not place, its next answer says in words.
      const marksOf = () => data.marks(id, chosen.query, all ? null : {from: win.from, to: win.to})
        .catch(F.withoutMarks);
      try {
        if (st.run.frames_state === "ready") {
          [candles, marks] = await Promise.all([data.candles(id, chosen.query, win), marksOf()]);
        } else {
          // Frames that were never read, or are not there: the stretches first. When they do not come, one
          // question was asked and its answer is the engine's sentence.
          candles = await data.candles(id, chosen.query, win);
          if (stale()) return;
          marks = await marksOf();
        }
      } catch (error) {
        if (!stale()) fail(error);
        return;
      }
      if (stale()) return;
      const span = candles.span_s || [candles.from_s, candles.to_s];
      if (all && st.first) {
        // The time frame's true length is known now: when it asks for another step than the guess did, ask again.
        st.first = false;
        const right = F.stepOf(span[1] - span[0], width, how, st.steps);
        if (right !== null && right !== win.step && right !== candles.step_s) {
          st.span = span;
          return ask();
        }
      }
      st.first = false;
      st.span = span;
      if (!st.view) st.view = {from: span[0], to: span[1]};
      const inView = F.cut(candles, st.view.from, st.view.to).n.reduce((sum, n) => sum + (n || 0), 0);
      if (F.singleFrames(inView, width, st.limit)) {
        const from = Math.max(span[0], st.view.from), to = Math.min(span[1], st.view.to);
        frames = await data.frames(id, chosen.query, {from: Number(from.toFixed(4)), to: Number(to.toFixed(4))})
          .catch(() => null);                            // the candles stay when the frames do not come
        if (stale()) return;
      }
      candles.series = (marks && marks.series) || null;  // the read-out and the table view read the series here
      candles.mode = st.run.mode;                        // ... and whether these are a timed run's frames
      if (frames) frames.mode = st.run.mode;
      pending = false;
      Object.assign(st, {candles, frames, marks, problem: null, waits: false});
      render();
      // A run whose frames were read for this chart: its passes' own figures (the longest frames) are known now.
      if (st.run.frames_state !== "ready" && !st.reread) {
        st.reread = true;
        const run = await data.run(id).catch(() => null);
        if (!run || !ctx.alive || st.id !== id) return;
        st.run = run;                                    // for what is shown by now, which may be another zone
        st.chosen = F.choice(run, st.chosen.scope, st.chosen.zone, st.chosen.zone);
        if (st.candles) fillSmall();
      }
    }
    function askSoon() {
      clearTimeout(timer);
      pending = true;
      timer = setTimeout(() => { if (ctx.alive && st.candles) ask(); }, ASK_AFTER_MS);
    }

    /** A time frame of the run: the pass or the whole flight that is shown, from its beginning. */
    function frame() {
      const sel = data.sel;
      st.chosen = F.choice(st.run, chartOf().scope, sel && sel.run === st.id ? sel.zone : null, lastZone);
      if (st.chosen.zone !== null) lastZone = st.chosen.zone;
      // An address that names a zone the run did not fly follows what is shown (the zone in view is st.chosen's
      // from here on, so the notice of this selection asks nothing).
      if (sel && sel.run === st.id && A.num(sel.zone) && sel.zone !== st.chosen.zone) {
        data.select(st.id, st.chosen.zone);
      }
      Object.assign(st, {span: null, view: null, at: null, candles: null, frames: null, marks: null, problem: null,
                         waits: false, first: true, scale: null});
      clearTimeout(timer);
      pending = false;
      freeTall();
      if (st.controlsFor !== st.id) {
        buildControls();
        buildChips();
      }
      syncControls();
      fillStrip();
      if (!shownCard) {
        RB.fill(host, RB.loading());
        ctx.set(card);                                   // in the page first: the step is chosen by its width
        shownCard = true;
      } else {
        host.style.opacity = "0.55";                     // the last drawing stays, dimmed, until the new one is there
      }
      return ask();
    }

    async function askRow() {
      const id = st.id, mine = ++st.rows;
      let answer = null;
      try {
        answer = await data.table({rows: "runs", runs: [id], columns: ["preset", "change_fps_pct"], limit: 1,
                                   base: data.base()});
      } catch (_error) { /* a base that is no longer there: the line stands without the change */ }
      // An older answer (the base was changed again meanwhile) must not write the line of the base before.
      if (!ctx.alive || id !== st.id || mine !== st.rows) return;
      st.row = F.rowOf(answer, id);
      fillStrip();
    }

    /** The selected run: its passes, then its chart. */
    async function loadRun() {
      const sel = data.sel, mine = ++st.loads;
      if (!sel) {
        st.id = null;
        shownCard = false;
        const words = st.gone ? T.gone + " " + T.select : T.select;
        st.gone = false;
        return ctx.set(plainCard(words));
      }
      st.asked++;                                        // an answer that is still on its way belongs to the run before
      if (shownCard) host.style.opacity = "0.55";        // the last drawing stays, dimmed, until the new one is there
      let run = null, problem = null, columns = null;
      try {
        [run, columns] = await Promise.all([data.run(sel.run), data.columns().catch(() => null)]);
      } catch (error) {
        problem = error;
      }
      if (!ctx.alive || mine !== st.loads) return;
      if (problem) {
        st.id = null;
        shownCard = false;
        // A run whose folder is gone (it was deleted while the page kept it selected, or an old address names it):
        // the selection is dropped, so that no part offers to do something with it, and the card says so.
        if (F.gone(problem) && data.sel && data.sel.run === sel.run) {
          st.gone = true;
          return data.unselect();
        }
        return ctx.set(plainCard(RB.errorText(problem)));
      }
      const limits = (columns && columns.limits) || {};
      st.steps = limits.steps_s || [];
      st.limit = A.num(limits.frames) ? limits.frames : 6000;
      if (sel.run !== st.id) st.row = null;
      Object.assign(st, {id: sel.run, run, reread: false});
      askRow();
      return frame();
    }

    // -------------------------------------------------------------- moving: zoom, pan, the read-out line

    /** The window changes: drawn at once from what the page has, asked when it rests. */
    function move(view) {
      if (!st.candles || !st.span) return;
      st.view = view;
      draw();
      askSoon();
    }
    function zoomBy(factor, at) {
      if (!st.candles || !st.span) return;
      const middle = A.num(at) ? at : st.at !== null ? st.at : (st.view.from + st.view.to) / 2;
      move(F.zoomed(st.view, factor, middle, st.span));
    }
    function showAll() {
      if (st.span) move({from: st.span[0], to: st.span[1]});
    }
    /** The read-out line at a second. When the second is outside the window, the window moves: so that the second
        is in its middle, or (room: half a stretch, for a step with the keys) just far enough to hold the stretch. */
    function showAt(t, room) {
      if (!st.candles || !st.span) return;
      const view = st.view, length = view.to - view.from;
      if (t < view.from || t > view.to) {
        const by = !A.num(room) ? t - (view.from + length / 2)
          : t < view.from ? t - room - view.from : t + room - view.to;
        st.view = F.panned(view, by, st.span);
        askSoon();
      }
      st.at = Math.max(st.span[0], Math.min(st.span[1], t));
      st.y = null;                                       // not the pointer's doing: the level line is the median's
      draw();
    }
    /** The read-out line by n stretches (or frames); at the window's edge the window moves with it. */
    function stepBy(n) {
      const candles = st.candles, frames = st.frames, view = st.view;
      if (frames && frames.t_s.length) {
        const count = frames.t_s.length;
        const now = st.at === null ? (n > 0 ? -1 : count)
          : frames.t_s.reduce((best, v, k) => Math.abs(v - st.at) < Math.abs(frames.t_s[best] - st.at) ? k : best, 0);
        const next = now + n;
        if (next >= 0 && next < count) return showAt(frames.t_s[next], 0);
        // past the frames the page has: the window moves on by a fifth, the next frames come with the answer
        return showAt(n > 0 ? view.to + (view.to - view.from) / 5 : view.from - (view.to - view.from) / 5, 0);
      }
      const count = candles.s.length;
      let now = st.at === null ? -1 : A.hit(candles, st.at);
      if (now < 0) {                                     // no line yet: it starts at the window's edge
        now = n > 0 ? candles.s.findIndex((start, i) => start + candles.len_s[i] > view.from) - 1
          : count - [...candles.s].reverse().findIndex(start => start < view.to);
      }
      const next = now + n, half = candles.step_s / 2;
      if (next >= 0 && next < count) return showAt(candles.s[next] + candles.len_s[next] / 2, half);
      const edge = next < 0 ? candles.s[0] : candles.s[count - 1] + candles.len_s[count - 1];
      showAt(edge + (next < 0 ? next + 0.5 : next - count + 0.5) * candles.step_s, half);
    }

    /** Where the pointer is: {x, y} in the plot's own pixels and the second under it; null outside the plot. */
    function where(ev) {
      const geo = st.geo, rect = host.getBoundingClientRect();
      // No window while the frames of another run, zone or time frame are on their way: the last drawing stays on
      // screen, dimmed, and a press on it reads nothing and starts no drag.
      if (!geo || !st.view || !rect.width) return null;
      const k = geo.full / rect.width;                   // a box narrower than the drawing shows it smaller
      const x = (ev.clientX - rect.left) * k - D.LEFT, y = (ev.clientY - rect.top) * k - geo.top;
      if (x < 0 || x > geo.width || y < -geo.top || y > geo.bottom) return null;
      return {x, y, t: st.view.from + x / geo.width * (st.view.to - st.view.from)};
    }
    host.addEventListener("pointerdown", ev => {
      if (ev.button !== 0 || !where(ev)) return;
      st.drag = {x: ev.clientX, view: st.view, moved: false};
      host.setPointerCapture(ev.pointerId);
    });
    host.addEventListener("pointermove", ev => {
      const geo = st.geo, drag = st.drag;
      if (!geo || !st.candles) return;
      if (drag) {
        const dx = ev.clientX - drag.x;
        if (!drag.moved && Math.abs(dx) < 4) return;     // a click is not a drag
        drag.moved = true;
        const seconds = -dx * (geo.full / host.getBoundingClientRect().width) / geo.width
          * (drag.view.to - drag.view.from);
        st.view = F.panned(drag.view, seconds, st.span);
        return draw();
      }
      const at = where(ev);
      if (!at) {
        if (document.activeElement !== host) clear();
        return;
      }
      const boxed = at.y < -geo.lift - 4 ? geo.boxes.find(item => at.x >= item.left && at.x <= item.left + item.wide)
        : null;
      point(at.t, at.y, boxed ? boxed.marks.filter(mark => A.MARKS[mark.kind].letter) : null);
    });
    const drop = ev => {
      const drag = st.drag;
      st.drag = null;
      if (drag && host.hasPointerCapture(ev.pointerId)) host.releasePointerCapture(ev.pointerId);
      if (drag && drag.moved) askSoon();
    };
    host.addEventListener("pointerup", drop);
    host.addEventListener("pointercancel", drop);
    host.addEventListener("pointerleave", () => { if (!st.drag && document.activeElement !== host) clear(); });
    host.addEventListener("blur", () => clear());
    // The wheel belongs to the page until the plot was clicked: turning it over the page still moves the page.
    host.addEventListener("wheel", ev => {
      if (document.activeElement !== host || !st.candles || !st.span) return;
      ev.preventDefault();
      // By the distance turned, not by the event: a touchpad sends many small ones for one short move. Up and down
      // zoom; sideways (a touchpad, or Shift with a wheel) moves the window, a fifth of it for a whole notch.
      const zoom = F.wheelNotches(ev.deltaY, ev.deltaMode), across = F.wheelNotches(ev.deltaX, ev.deltaMode);
      if (!zoom && !across) return;
      const length = st.view.to - st.view.from;
      if (ev.shiftKey || !zoom) return move(F.panned(st.view, (zoom || across) * length / 5, st.span));
      const at = where(ev);
      zoomBy(F.wheelZoom(ev.deltaY, ev.deltaMode), at ? at.t : undefined);
    }, {passive: false});
    host.addEventListener("keydown", ev => {
      if (ev.ctrlKey || ev.metaKey || ev.altKey || !st.candles || !st.span || st.problem) return;
      const key = ev.key, length = st.view.to - st.view.from;
      const first = () => st.view.from + (st.frames ? 0 : st.candles.step_s / 2);
      if (key === "ArrowRight" || key === "ArrowLeft") {
        stepBy((key === "ArrowRight" ? 1 : -1) * (ev.shiftKey ? 10 : 1));
      } else if (key === "Home") point(first());
      else if (key === "End") point(st.view.to - (st.frames ? 0 : st.candles.step_s / 2));
      else if (key === "PageDown" || key === "PageUp") {
        move(F.panned(st.view, (key === "PageDown" ? 0.8 : -0.8) * length, st.span));
      } else if (key === "+" || key === "=") zoomBy(0.5);
      else if (key === "-") zoomBy(2);
      else if (key === "0") showAll();
      else if (key === "Escape" && st.at !== null) clear();
      else return;
      ev.preventDefault();
    });

    // -------------------------------------------------------------- what changes around the card

    let chartWas = JSON.stringify(chartOf()), layoutWas = data.layout();
    ctx.offs.push(data.on(what => {
      if (what === "sel") {
        const sel = data.sel;
        if (!sel || sel.run !== st.id) loadRun();
        else if (A.num(sel.zone) && st.chosen && sel.zone !== st.chosen.zone) {
          if (st.chosen.scope !== "flight") return void frame();
          // a zone the run did not fly: the address follows what is shown
          if (!F.zonesOf(st.run).includes(sel.zone)) return void data.select(st.id, st.chosen.zone);
          // the whole run is the same for every zone: nothing is asked, the zone is the one shown next
          st.chosen.zone = lastZone = sel.zone;
          syncControls();
        }
      } else if (what === "settings") {
        const now = JSON.stringify(chartOf());
        if (!st.id || !st.chosen) return;
        syncControls();                                  // a click that changed nothing leaves no button pressed
        if (data.layout() !== layoutWas) {               // the plot's height goes by the layout
          layoutWas = data.layout();
          draw();
        }
        if (now === chartWas) return;                    // a setting of another part of the screen
        chartWas = now;
        const scope = F.choice(st.run, chartOf().scope, st.chosen.zone, lastZone).scope;
        if (scope !== st.chosen.scope) frame(); else if (!st.problem) render();
      } else if (what === "base") {
        if (st.id) askRow();
      } else if (what === "chart") {
        fillStrip();
      }
    }));
    // Frames that rbench did not read beside a benchmark, and a log it did not read: asked again when that is over.
    ctx.on(batch => {
      const over = ["run_finished", "job_finished", "task_finished"];
      if (!st.id || !batch.some(ev => over.includes(ev.type))) return;
      const game = st.marks && st.marks.sources && st.marks.sources.game;
      if (st.waits || st.problem) loadRun();
      else if (st.candles && game && game.known === false) ask();
    });
    // A chart is drawn for the width it has: a new width is a new drawing, and a new step when it asks for one.
    const resized = () => {
      const now = host.clientWidth;
      if (!now || !(late || Math.abs(now - wide) > 1) || !ctx.alive || !st.candles) return;
      freeTall();                                        // another width breaks the lines elsewhere
      draw();
      const width = plotWidth(), step = windowOf(width).step;
      const frames = F.cut(st.candles, st.view.from, st.view.to).n.reduce((sum, n) => sum + (n || 0), 0);
      if ((A.num(step) && step !== st.candles.step_s) || F.singleFrames(frames, width, st.limit) !== !!st.frames) {
        askSoon();
      }
    };
    // Not inside the observer's own call: the drawing changes the box's height, and a size changed there is reported
    // by the browser as an error of the page.
    if (window.ResizeObserver) {
      let sizing = 0;
      const watch = new ResizeObserver(() => {
        cancelAnimationFrame(sizing);
        sizing = requestAnimationFrame(resized);
      });
      watch.observe(host);
      ctx.offs.push(() => { cancelAnimationFrame(sizing); watch.disconnect(); });
    }
    const tall = () => { if (ctx.alive && st.candles) draw(); };
    window.addEventListener("resize", tall);
    ctx.offs.push(() => window.removeEventListener("resize", tall));

    return loadRun();
  }

  A.panes.frames = {title: T.title, mount};
})();
