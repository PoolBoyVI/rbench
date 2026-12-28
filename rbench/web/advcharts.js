// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The drawing parts the charts of the Advanced screen share (RB.adv.draw): the grid of a frame-time plot, the time
// axis, candles, the line view, single frames, the lane of marks, the lower charts, and the small signs of the
// tables (a change's sign, a run's key, the tiny line of a row). SVG is drawn for the real width of its box: text
// never scales. Nothing here asks the engine or works a figure out; the charts themselves are the panes' files.
//
// The shapes drawn from are the engine's: `data` is a candles answer (the lists s, len_s, n, min_ms, p25_ms,
// p50_ms, p75_ms, max_ms, never_shown, stutters, stutter_lost_ms, fps; from_s, to_s). Where a lower chart needs
// the game's reports or the memory readings, the pane lays the `series` of the marks answer on it as data.series.
"use strict";
(function () {
  const RB = window.RB;
  const {h, s} = RB;
  const A = RB.adv;
  const D = A.draw = {};
  // The plot's margins: left (ms), right (the same lines as fps), the marks' lane above, the time axis below; a
  // lower chart's height and the room above it; the lane of stutter ticks under the marks.
  const LEFT = 44, RIGHT = 50, LANE = 20, AXIS = 22, PANE = 46, PANE_GAP = 16, STUTTER_LANE = 10;
  Object.assign(D, {LEFT, RIGHT, LANE, AXIS, PANE, PANE_GAP, STUTTER_LANE});

  const px = v => Math.round(v) + 0.5;
  const text = (x, y, anchor, words, cls) => s("text", {x, y, "text-anchor": anchor, class: cls || null}, words);
  const known = v => v !== null && v !== undefined;
  D.px = px;
  D.text = text;

  /** The lower charts, in the order they are drawn and offered. chip: the tick chip's words; title: the name
      above the strip. bars: one bar a stretch from 0, of the candles' list `list`; steps: the game's reports as a
      stepped line; looks: rbench's memory readings as a line (`field`, MB, shown as GB); rate: the measured
      frame rate of each stretch as a line, the game's own reports as short grey level lines. */
  D.PANES = {
    stutters: {chip: "Stutters", title: "Time lost to stutters (ms)", form: "bars", list: "stutter_lost_ms",
               none: "No stutter in this part of the flight."},
    never_shown: {chip: "Never shown", title: "Frames never shown", form: "bars", list: "never_shown",
                  none: "Every frame of this part reached the screen."},
    shaders: {chip: "Shaders being built", title: "Shaders being built (the game's own reports)", form: "steps",
              none: "No report of the game said that shaders were being built in this part of the flight."},
    memory: {chip: "Video memory", title: "Video memory of the game (GB)", form: "looks", field: "vram_mb",
             none: "This run has no memory figures."},
    ram: {chip: "RAM", title: "RAM of the game (GB)", form: "looks", field: "ram_mb",
          none: "This run has no memory figures."},
    rate: {chip: "Frame rate", title: "Frame rate (fps)", form: "rate", list: "fps",
           none: "No frame in this part of the flight."},
  };
  /** A sentence of the chart for this data: a timed run is a recording, not a flight (data.mode is the run's). */
  const partOf = (words, data) => data && data.mode === "timed"
    ? words.replace(" of the flight.", " of the recording.") : words;
  /** The words of a lower chart that has nothing to draw: its name, and why (D.paneHas says whether it is so). */
  D.emptyWords = (key, data) => D.PANES[key].title + ": " + partOf(noneWords(D.PANES[key], data), data);
  /** The plot's own words when the stretches hold no frame at all: "No frame in this part of the flight.", and
      "... of the recording." for a timed run. */
  D.noFrameWords = data => partOf(D.PANES.rate.none, data);

  /** The grid of a frame-time plot. ONE scale, read two ways: the left label is the tick's value in ms, the
      right label the same grid line as a frame rate (tick.rate = 1000 / ms, rounded). The right side has no
      ticks, no grid lines and no range of its own, and nothing in the plot is placed by it. */
  D.grid = (g, scale, width, height, unit) => {
    for (const tick of scale.ticks) {
      const y = px(scale.y(tick.v));
      g.append(s("line", {x1: 0, x2: width, y1: y, y2: y, stroke: RB.GRID, "stroke-width": 1}));
      g.append(text(-8, y + 4, "end", tick.label));
      if (tick.rate) g.append(text(width + 8, y + 4, "start", tick.rate, "small"));
    }
    g.append(text(-8, -8, "end", unit, "small"));
    const as = text(width + 8, -8, "start", "as fps", "small");
    as.append(s("title", null, "The same grid lines as a frame rate: 1000 / ms. 20 ms is 50 fps."));
    g.append(as);
  };

  /** The time axis under a plot: seconds since the pass began, or (clock) minutes and seconds of the recording. */
  D.timeAxis = (g, from, to, width, y, clock) => {
    const x = A.xOf(from, to, width);
    for (const tick of A.timeTicks(from, to, width).ticks) {
      g.append(s("line", {x1: px(x(tick)), x2: px(x(tick)), y1: y, y2: y + 4, stroke: RB.GRID, "stroke-width": 1}));
      g.append(text(x(tick), y + 16, "middle", clock ? A.clock(tick) : Number(tick.toFixed(2)) + " s"));
    }
  };

  const cutMark = cx => `M${cx - 4} 5L${cx} -1L${cx + 4} 5Z`;       // the sign "longer than the scale", at the top

  /** Candles: a thin line from the shortest to the longest frame, a box for the middle half, a tick at the
      median. The box is filled when the stretch holds a stutter, hollow when not. Six nodes whatever the count. */
  D.candles = (g, data, x, scale, color) => {
    const wick = [], hollow = [], solid = [], tickHollow = [], tickSolid = [], cut = [];
    for (let i = 0; i < data.s.length; i++) {
      if (!data.n[i]) continue;
      const x0 = x(data.s[i]), x1 = x(data.s[i] + data.len_s[i]);
      const cx = px((x0 + x1) / 2), half = (A.bodyWidth(x1 - x0) - 1) / 2;
      const top = scale.y(data.max_ms[i]), bottom = scale.y(data.min_ms[i]);
      wick.push(`M${cx} ${Math.round(top)}V${Math.round(bottom)}`);
      if (scale.cut(data.max_ms[i])) cut.push(cutMark(cx));
      const b0 = Math.round(scale.y(data.p75_ms[i])), b1 = Math.max(b0 + 2, Math.round(scale.y(data.p25_ms[i])));
      const left = cx - half - 0.5, right = cx + half + 0.5, mid = Math.round(scale.y(data.p50_ms[i])) + 0.5;
      if (data.stutters[i]) {
        solid.push(`M${left} ${b0}H${right}V${b1}H${left}Z`);
        if (b1 - b0 >= 3) tickSolid.push(`M${left} ${mid}H${right}`);
      } else {
        hollow.push(`M${left + 0.5} ${b0 + 0.5}H${right - 0.5}V${b1 - 0.5}H${left + 0.5}Z`);
        if (b1 - b0 >= 3) tickHollow.push(`M${left + 1} ${mid}H${right - 1}`);
      }
    }
    const crisp = {"shape-rendering": "crispEdges"};
    g.append(s("path", {d: wick.join(""), stroke: color, "stroke-width": 1, fill: "none", "stroke-opacity": 0.85,
                        ...crisp}));
    g.append(s("path", {d: hollow.join(""), stroke: color, "stroke-width": 1, fill: RB.SURFACE, ...crisp}));
    g.append(s("path", {d: solid.join(""), fill: color, ...crisp}));
    g.append(s("path", {d: tickHollow.join(""), stroke: color, "stroke-width": 1, fill: "none", ...crisp}));
    g.append(s("path", {d: tickSolid.join(""), stroke: RB.SURFACE, "stroke-width": 1, fill: "none", ...crisp}));
    g.append(s("path", {d: cut.join(""), fill: color}));
  };

  /** The line view: the median as a line, the middle half as a wash, the longest frame as a thin solid line (a
      dashed one would say "does not count", as everywhere in this app). */
  D.line = (g, data, x, scale, color) => {
    const mid = i => x(data.s[i] + data.len_s[i] / 2);
    const points = [], upper = [], lower = [], worst = [], cut = [];
    for (let i = 0; i < data.s.length; i++) {
      if (!data.n[i]) continue;
      points.push(`${mid(i).toFixed(1)} ${scale.y(data.p50_ms[i]).toFixed(1)}`);
      upper.push(`${mid(i).toFixed(1)} ${scale.y(data.p75_ms[i]).toFixed(1)}`);
      lower.unshift(`${mid(i).toFixed(1)} ${scale.y(data.p25_ms[i]).toFixed(1)}`);
      worst.push(`${mid(i).toFixed(1)} ${scale.y(data.max_ms[i]).toFixed(1)}`);
      if (scale.cut(data.max_ms[i])) cut.push(cutMark(px(mid(i))));
    }
    if (!points.length) return;
    g.append(s("path", {d: "M" + upper.concat(lower).join("L") + "Z", fill: color, "fill-opacity": 0.16}));
    g.append(s("path", {d: "M" + worst.join("L"), stroke: color, "stroke-width": 1, fill: "none",
                        "stroke-opacity": 0.6, "stroke-linejoin": "round"}));
    g.append(s("path", {d: "M" + points.join("L"), stroke: color, "stroke-width": 2, fill: "none",
                        "stroke-linejoin": "round", "stroke-linecap": "round"}));
    g.append(s("path", {d: cut.join(""), fill: color}));
  };

  /** Single frames (the finest zoom), from a frames answer: one dot a frame on a thin line; a stutter is a
      larger dot, a frame that never reached the screen a hollow one. `stutters` and `never_shown` of the answer
      are places in its lists. */
  D.dots = (g, data, x, scale, color) => {
    if (!data.t_s.length) return;
    const stutter = new Set(data.stutters || []), never = new Set(data.never_shown || []);
    const points = data.t_s.map((t, i) => `${x(t).toFixed(1)} ${scale.y(data.ms[i]).toFixed(1)}`);
    g.append(s("path", {d: "M" + points.join("L"), stroke: color, "stroke-width": 1.5, fill: "none",
                        "stroke-linejoin": "round", "stroke-opacity": 0.7}));
    data.t_s.forEach((t, i) => g.append(scale.cut(data.ms[i]) ? s("path", {d: cutMark(px(x(t))), fill: color})
      : s("circle", {cx: x(t), cy: scale.y(data.ms[i]), r: stutter.has(i) ? 4 : 3,
                     fill: never.has(i) ? RB.SURFACE : color, stroke: never.has(i) ? color : RB.SURFACE,
                     "stroke-width": never.has(i) ? 1.5 : 1})));
  };

  /** The marks of the time line (the engine's: kind, at_s, from_s, about, ms), in time order: a letter in a
      small box, never a colour alone. A mark with from_s tells of a state that lasted until at_s: a bar in the
      lane, the letter at its start. Marks whose boxes would lie on each other (closer than 16 px) share one box:
      their letter when they are of one kind, else their number. A "~" stands before a mark that is placed to
      about a tenth of a second only. opts.lift: the lane stands this many px higher (a stutter lane lies under
      it). opts.lengths: a box also reads the longest length of its marks in ms ("H 140"; joined within 44 px,
      because such a box is wider: "2 \u00b7 140"), for a chart in which nothing can be pointed at. */
  D.marksLane = (g, marks, x, width, plotHeight, opts) => {
    const lift = (opts && opts.lift) || 0, lengths = !!(opts && opts.lengths), top = -LANE - lift;
    const groups = [];
    // The engine's order is by at_s, where a lasting state ends; the boxes stand where each begins.
    const begins = mark => known(mark.from_s) ? mark.from_s : mark.at_s;
    for (const mark of (marks || []).slice().sort((a, b) => begins(a) - begins(b))) {
      const kind = A.MARKS[mark.kind];
      const lasts = known(mark.from_s);
      const began = x(begins(mark));
      if (!kind || began > width + 1 || (lasts ? x(mark.at_s) : began) < -1) continue;
      // A state that began before the window is still on: its bar and its letter start at the window's edge.
      const at = Math.max(0, began);
      if (mark.kind === "checkpoint") {
        g.append(s("line", {x1: px(at), x2: px(at), y1: 0, y2: plotHeight, stroke: RB.GRID, "stroke-width": 1,
                            "stroke-dasharray": "1 5"}));
        continue;
      }
      if (lasts) {
        const end = Math.min(width, x(mark.at_s));
        g.append(s("rect", {x: at, y: top + 14, width: Math.max(2, end - at), height: 3, rx: 1.5,
                            class: "adv-mark-span"}));
      }
      if (began >= -1) {
        g.append(s("line", {x1: px(at), x2: px(at), y1: top + 15, y2: plotHeight, class: "adv-mark-stem"}));
      }
      const last = groups[groups.length - 1];
      if (last && at - last.at < (lengths ? 44 : 16)) last.marks.push(mark); else groups.push({at, marks: [mark]});
    }
    for (const group of groups) {
      const kinds = new Set(group.marks.map(mark => mark.kind));
      const several = group.marks.length > 1;
      let words = (group.marks.some(mark => mark.about) ? "~" : "")
        + (several && (lengths || kinds.size > 1) ? String(group.marks.length) : A.MARKS[group.marks[0].kind].letter);
      const longest = lengths ? Math.max(0, ...group.marks.map(mark => A.num(mark.ms) ? mark.ms : 0)) : 0;
      if (longest) words += (several ? " \u00b7 " : " ") + Math.round(longest);
      const wide = Math.max(14, Math.round(words.length * 6.4) + 7);
      const left = Math.max(0, Math.min(width - wide, group.at - 7));
      g.append(s("g", {class: "adv-mark", transform: `translate(${Math.round(left)} ${top})`},
        s("rect", {x: 0.5, y: 0.5, width: wide, height: 14, rx: 3}),
        text(wide / 2 + 0.5, 11, "middle", words)));
    }
  };

  /** The ticks of a stutter lane as one path: one in every stretch that holds a stutter (3 px wide, 8 px high
      from y). Thin candles cannot show filled against hollow; this lane then says the same. */
  D.stutterTicks = (data, x, y) => {
    const ticks = [];
    data.s.forEach((start, i) => {
      if (data.stutters[i]) ticks.push(`M${px(x(start + data.len_s[i] / 2)) - 1.5} ${y}h3v8h-3Z`);
    });
    return ticks.join("");
  };

  // ---------- the lower charts ----------
  const gameOf = data => (data.series && data.series.game) || {};
  const memoryOf = data => (data.series && data.series.memory) || {};
  // How long a report covers: the engine's len_s; 5 s (how often the game reports) where an answer has none.
  const lenOf = (game, k) => game.len_s && known(game.len_s[k]) ? game.len_s[k] : 5;
  /** The places of the game's reports whose own span (t_s - len_s, t_s] meets the window. */
  function reportsOf(data) {
    const game = gameOf(data), out = [];
    for (let k = 0; k < (game.t_s || []).length; k++) {
      if (game.t_s[k] > data.from_s && game.t_s[k] - lenOf(game, k) < data.to_s) out.push(k);
    }
    return out;
  }
  /** [place, x0, x1] of the reports that have room in the plot: each from where its span begins to its stamp, cut
      to the plot and drawn `inset` px shorter at both ends. A report that only touches the window (it tells of
      the seconds before a flight) has no room: it is not drawn, and so it must not stretch a strip's scale. */
  function spansOf(data, x, width, inset) {
    const game = gameOf(data);
    return reportsOf(data).map(k => [k, Math.max(0, x(game.t_s[k] - lenOf(game, k))) + inset,
                                     Math.min(width, x(game.t_s[k])) - inset]).filter(([, x0, x1]) => x1 > x0);
  }
  /** The places of the memory readings inside the window that hold `field`. */
  function looksOf(data, field) {
    const memory = memoryOf(data), out = [];
    for (let k = 0; k < (memory.t_s || []).length; k++) {
      if (memory.t_s[k] >= data.from_s && memory.t_s[k] <= data.to_s && A.num((memory[field] || [])[k])) out.push(k);
    }
    return out;
  }
  /** Whether a lower chart has anything to draw for this data (an empty one is one line of words). */
  D.paneHas = (key, data) => {
    const pane = D.PANES[key];
    if (pane.form === "bars") return (data[pane.list] || []).some(v => v);
    if (pane.form === "rate") return (data[pane.list] || []).some(known);
    if (pane.form === "steps") return reportsOf(data).some(k => (gameOf(data).being_made || [])[k]);
    return looksOf(data, pane.field).length > 0;
  };
  D.paneHeight = (key, data) => D.paneHas(key, data) ? PANE + PANE_GAP : PANE_GAP + 2;
  /** Whether the stretches of this data hold no frame at all (a zone whose frames the capture lost, a window in a
      gap of the capture): nothing can be said of stutters or of frames that were never shown then. */
  D.noFrames = data => Array.isArray(data.n) && !data.n.some(Boolean);
  /** Why a lower chart is empty: the engine's sentence for its source whenever it gives a reason (a log that waits
      for the benchmark's end, a run that kept no readings, a part of the flight in which memory is not read),
      else the chart's own. The text of a log that IS known names where the reports come from: no reason. A strip
      of the frames' own figures says that there is no frame when there is none: "No stutter" would comfort
      where nothing was recorded. */
  function noneWords(pane, data) {
    if (pane.form === "bars" && D.noFrames(data)) return D.PANES.rate.none;
    if (pane.form === "steps") {
      const game = gameOf(data);
      return game.known === false && game.text ? game.text : pane.none;
    }
    if (pane.form !== "looks") return pane.none;
    const memory = memoryOf(data);
    // looks: the readings of the whole time frame. Some, and none in this window: it is shorter than their distance.
    return memory.text || (memory.looks > 0 ? "No reading in this part of the flight." : pane.none);
  }
  /** One line of words that stays inside the drawing of a plot `width` px wide (SVG text does not wrap; a letter
      of this size takes about 5.6 px, and the room right of the plot is the line's too): whole sentences while
      they fit, and a first sentence that is too long cut at a word. */
  function fitted(words, width) {
    const most = Math.max(24, Math.floor((width + RIGHT - 4) / 5.6));
    if (words.length <= most) return words;
    const sentence = words.lastIndexOf(". ", most - 1);
    if (sentence > 0) return words.slice(0, sentence + 1);
    const word = words.lastIndexOf(" ", most - 4);
    return words.slice(0, word > 0 ? word : most - 3) + "...";
  }
  /** A line through points [x, y, joined: whether it goes on from the point before], as a path, and the points
      that stand alone ([x, y]: one memory reading in a pass, one second between two gaps): each of those is drawn
      as a dot, because a line of one point draws nothing. */
  D.linePath = points => {
    let d = "";
    const alone = [];
    points.forEach(([x, y, joined], n) => {
      const next = points[n + 1];
      if (!(n && joined) && !(next && next[2])) alone.push([x, y]);
      d += (n && joined ? "L" : "M") + `${x.toFixed(1)} ${y.toFixed(1)}`;
    });
    return {d, alone};
  };
  const lineAndDots = (box, points, color) => {
    const found = D.linePath(points);
    box.append(s("path", {d: found.d, stroke: color, "stroke-width": 2, fill: "none", "stroke-linejoin": "round",
                          "stroke-linecap": "round"}));
    for (const [x, y] of found.alone) {
      box.append(s("circle", {cx: x.toFixed(1), cy: y.toFixed(1), r: 2.5, fill: color}));
    }
  };
  /** One lower chart: a strip of its own on the plot's time axis (x), with its own scale and one unit. top: where
      the strip begins under the plot; color: the run's. */
  D.lowerPane = (g, key, data, x, width, top, color) => {
    const pane = D.PANES[key];
    const box = s("g", {transform: `translate(0 ${top})`});
    if (!D.paneHas(key, data)) {
      const whole = D.emptyWords(key, data), shown = fitted(whole, width);
      const line = text(0, -4, "start", shown, "small");
      if (shown !== whole) line.append(s("title", null, whole));         // the rest is said to who points at it
      box.append(line);
      g.append(box);
      return;
    }
    box.append(s("line", {x1: 0, x2: width, y1: PANE + 0.5, y2: PANE + 0.5, stroke: RB.GRID, "stroke-width": 1}));
    const ends = (low, high, d) => box.append(text(-8, 12, "end", A.fix(high, d)),
                                              text(-8, PANE + 2, "end", A.fix(low, d)));
    let words = pane.title;
    if (pane.form === "bars") {                 // bars from 0; the free end is rounded, as the bars of RB.charts
      const values = data[pane.list];
      const high = Math.max(0, ...values.map(v => v || 0));
      const found = A.ticks(0, high || 1, 2), max = Math.max(high, found.ticks[found.ticks.length - 1] || 1);
      const bars = [];
      for (let i = 0; i < data.s.length; i++) {
        if (!values[i]) continue;
        const x0 = x(data.s[i]), x1 = x(data.s[i] + data.len_s[i]);
        const wide = Math.max(2, A.bodyWidth(x1 - x0)), tall = Math.max(2, values[i] / max * (PANE - 4));
        const r = Math.min(4, wide / 2, tall), left = Math.round((x0 + x1) / 2 - wide / 2);
        bars.push(`M${left} ${PANE}v${-(tall - r).toFixed(1)}q0 ${-r} ${r} ${-r}h${wide - 2 * r}q${r} 0 ${r} ${r}`
          + `v${(tall - r).toFixed(1)}Z`);
      }
      box.append(s("path", {d: bars.join(""), fill: color}));
      ends(0, max, max < 10 ? 1 : 0);
    } else if (pane.form === "steps") {         // the game's own: grey. A stepped line with a light wash
      const game = gameOf(data), reports = spansOf(data, x, width, 0);
      const high = Math.max(1, ...reports.map(([k]) => game.being_made[k] || 0));
      const y = v => PANE - v / high * (PANE - 4);
      let line = "", wash = "", last = null;
      for (const [k, x0, x1] of reports) {
        const level = y(game.being_made[k] || 0).toFixed(1);
        const joined = last !== null && Math.abs(x0 - last) < 1.5;
        line += (joined ? "V" + level : `M${x0.toFixed(1)} ${level}`) + "H" + x1.toFixed(1);
        if (game.being_made[k]) wash += `M${x0.toFixed(1)} ${PANE}V${level}H${x1.toFixed(1)}V${PANE}Z`;
        last = x1;
      }
      box.append(s("path", {d: wash, fill: RB.NEUTRAL, "fill-opacity": 0.12}));
      box.append(s("path", {d: line, stroke: RB.NEUTRAL, "stroke-width": 2, fill: "none",
                            "stroke-linejoin": "round"}));
      ends(0, high, 0);
    } else if (pane.form === "looks") {         // rbench's own readings: the run's colour, open where none is
      const memory = memoryOf(data), looks = looksOf(data, pane.field);
      const gb = k => memory[pane.field][k] / 1024;
      const lo = Math.min(...looks.map(gb)), hi = Math.max(...looks.map(gb));
      const a = Math.floor(lo * 10 - 1) / 10, b = Math.ceil(hi * 10 + 1) / 10;
      const y = v => PANE - (v - a) / (b - a) * (PANE - 4);
      const every = A.num(memory.every_s) ? memory.every_s : 2;
      lineAndDots(box, looks.map((k, n) => [x(memory.t_s[k]), y(gb(k)),
        n > 0 && memory.t_s[k] - memory.t_s[looks[n - 1]] <= every * 2.5]), color);
      ends(a, b, 1);
    } else {                                    // rate: what rbench measured, the game's reports beside it
      const game = gameOf(data), reports = spansOf(data, x, width, 3).filter(([k]) => A.num((game.fps || [])[k]));
      const values = data[pane.list];
      const all = values.filter(known).concat(reports.map(([k]) => game.fps[k]));
      const lo = Math.min(...all), hi = Math.max(...all), pad = (hi - lo) * 0.08 || 1;
      const a = Math.max(0, Math.floor(lo - pad)), b = Math.ceil(hi + pad);
      const y = v => PANE - (v - a) / (b - a) * (PANE - 4);
      const points = [];
      let open = true;
      values.forEach((v, i) => {
        if (!known(v)) { open = true; return; }
        points.push([x(data.s[i] + data.len_s[i] / 2), y(v), !open]);
        open = false;
      });
      const levels = reports.map(([k, x0, x1]) => `M${x0.toFixed(1)} ${Math.round(y(game.fps[k]))}H${x1.toFixed(1)}`);
      lineAndDots(box, points, color);
      box.append(s("path", {d: levels.join(""), stroke: RB.NEUTRAL, "stroke-width": 2, fill: "none",
                            "shape-rendering": "crispEdges"}));
      ends(a, b, 0);
      words += reports.length ? ": the line is what rbench measured, the grey lines are the game's own reports"
        : ": what rbench measured";
    }
    box.append(text(0, -4, "start", words, "small"));
    g.append(box);
  };

  // ---------- runs on one chart: a marker shape each ----------
  D.shapeAt = (shape, x, y, color) => {
    const ring = {fill: color, stroke: RB.SURFACE, "stroke-width": 1.5};
    if (shape === "square") return s("rect", {x: x - 3.5, y: y - 3.5, width: 7, height: 7, ...ring});
    if (shape === "triangle") return s("path", {d: `M${x} ${y - 4.5}L${x + 4.5} ${y + 3.5}H${x - 4.5}Z`, ...ring});
    if (shape === "diamond") {
      return s("path", {d: `M${x} ${y - 5}L${x + 5} ${y}L${x} ${y + 5}L${x - 5} ${y}Z`, ...ring});
    }
    return s("circle", {cx: x, cy: y, r: 4, ...ring});
  };
  /** The key of one run in a legend: its marker shape in its runner's colour on a short line. */
  D.key = (shape, color) => s("svg", {class: "adv-key", width: 26, height: 12, viewBox: "0 0 26 12",
                                      "aria-hidden": "true"},
    s("line", {x1: 0, x2: 26, y1: 6, y2: 6, stroke: color, "stroke-width": 2}), D.shapeAt(shape, 13, 6, color));
  /** The letter of a run that is on the chart of several runs. */
  D.letterBox = letter => h("span", {class: "adv-letter", "aria-label": "On the chart as " + letter}, letter);

  // ---------- small parts of the tables and lists ----------
  /** The tiny line of a row: no axis, no figures (they stand beside it). Longer frames are up, as in the charts.
      span: the largest (highest minus lowest) among the rows of the list, the same for every row, so that a
      flatter line is a steadier run; each line is centred on its own middle. Without span the line fills its own
      box. A null value leaves the line open. */
  D.spark = (values, color, width = 84, height = 22, span = null) => {
    const clean = values.filter(known);
    const lo = Math.min(...clean), hi = Math.max(...clean), middle = (lo + hi) / 2;
    const room = Math.max(span || hi - lo, 1e-9);
    let d = "", open = true;
    values.forEach((v, i) => {
      if (!known(v)) { open = true; return; }
      d += (open ? "M" : "L") + `${(i / Math.max(1, values.length - 1) * (width - 2) + 1).toFixed(1)} `
        + `${(height / 2 - (v - middle) / room * (height - 4)).toFixed(1)}`;
      open = false;
    });
    return s("svg", {class: "adv-spark", width, height, viewBox: `0 0 ${width} ${height}`, "aria-hidden": "true"},
      s("path", {d, stroke: color, "stroke-width": 1.5, fill: "none", "stroke-linejoin": "round"}));
  };
  /** The sign of a change: a triangle that points up (faster) or down (slower), two short level bars for "about
      the same" (one bar beside a signed figure would read as a minus). kind: A.changeMark's. */
  D.changeMark = kind => s("svg", {class: "adv-chg adv-chg-" + kind, width: 9, height: 9, viewBox: "0 0 9 9",
                                   "aria-hidden": "true"},
    s("path", {d: kind === "up" ? "M4.5 0.5L9 8.5H0Z" : kind === "down" ? "M4.5 8.5L9 0.5H0Z"
      : "M1 2h7v1.6h-7ZM1 5.4h7v1.6h-7Z"}));
  /** A figure that is not there: "-", and why (null: the page does not know) for who points at it or listens. */
  D.dash = why => h("span", {class: "muted adv-dash", title: why || null}, "-",
    why ? h("span", {class: "sr-only"}, " " + why) : null);
  /** A change against the base in a table cell: the sign (a shape), the signed figure, and before both the tag
      "differs" when Compare would not rank the two together (so every figure ends at one edge; the sign is
      hollow then). compact: the tag is a sign of its own, for a narrow list. than: what the row stands against,
      where that is not the page's base (A.changeWords). The sign and the words are the engine's judgement of the
      frame rate; the page never judges a figure. */
  D.changeCell = (change, compact, than) => {
    const mark = A.changeMark(change);
    if (change && change.word === "the base") {
      return h("span", {class: "adv-change", title: A.changeWords(change)}, h("span", {class: "tag"}, "base"));
    }
    if (!mark) return D.dash(A.changeWords(change));
    const marked = !!change.marked;
    const words = A.changeWords(change, undefined, undefined, than)
      + (marked && (change.why || []).length ? ". " + change.why.join(" ") : "");
    return h("span", {class: "adv-change" + (marked ? " differs" : ""), title: words},
      marked ? h("span", {class: "tag"}, compact ? "\u2260" : "differs") : null,
      D.changeMark(mark), h("span", {class: "adv-fig"}, RB.pct(change.fps_pct)),
      h("span", {class: "sr-only"}, words));
  };
  /** The cell of a change column that is not the frame rate's ("Median vs base", "1 % low vs base"): its own
      figure with its plus or minus, and no sign of faster, slower or level. The engine's word judges the frame
      rate; a triangle beside another figure reads as a judgement of that figure (a 1 % low that fell by 18 % in
      a faster run stood beside the sign of faster). which: the figure's key in the change ("p50_pct",
      "low_pct"); the words name it. The tag "differs" is said of the pair and stays. */
  D.figureCell = (change, which) => {
    if (change && change.word === "the base") return D.changeCell(change, false);
    const pct = change ? change[which] : null;
    if (!change || !change.word) return D.dash(A.changeWords(change, pct, which));
    const marked = !!change.marked;
    const words = A.changeWords(change, pct, which)
      + (marked && (change.why || []).length ? ". " + change.why.join(" ") : "");
    return h("span", {class: "adv-change" + (marked ? " differs" : ""), title: words},
      marked ? h("span", {class: "tag"}, "differs") : null, h("span", {class: "adv-fig"}, RB.pct(pct)),
      h("span", {class: "sr-only"}, words));
  };
  /** The table view of a chart: the same figures, in a box of its own height (a long flight has hundreds of rows). */
  D.tallTable = table => {
    table.classList.add("adv-table");
    return h("div", {class: "table-wrap tall"}, table);
  };
  const TABLE_BOX = ".adv-scroll,.table-wrap.tall";              // the second one: the list of runs in Results
  /** How far a table's own box must move so that a row stands whole in it, under the head (0: it does). */
  D.outBy = row => {
    const box = row.closest(TABLE_BOX), head = box && box.querySelector("thead tr");
    if (!head) return 0;
    const at = row.getBoundingClientRect();
    const top = head.getBoundingClientRect().bottom + 1;         // 1: the browser moves the box by whole pixels
    // What lies under the rows inside the box (a scroll bar across) shows none of them.
    const bottom = box.getBoundingClientRect().bottom - (box.offsetHeight - box.clientHeight - box.clientTop);
    return at.top < top ? at.top - top : Math.max(0, at.bottom - bottom);
  };
  /** Moves the table's own box, never the page, so that a row is in sight under the head. */
  D.reveal = row => {
    const by = D.outBy(row);
    if (by) row.closest(TABLE_BOX).scrollTop += by;
  };
})();
