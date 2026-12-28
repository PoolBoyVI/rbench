// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The Advanced screen's own logic as small pure functions (no page, no network): scales, ticks, the step of a
// window, hit tests, zoom, the wording of figures, the columns' heads, how a filter and a change read. Every
// FIGURE is worked out by rbench's engine; nothing here measures. This file makes RB.adv, and it alone does:
// the screen's parts register on RB.adv.panes. The functions are loaded as they are by the Node tests.
"use strict";
(function () {
  const RB = window.RB;
  // panes: <id> -> {title, mount(ctx, box)}. A part of the screen that is not registered is not shown.
  const A = RB.adv = {panes: {}};

  // ---------- words and figures ----------
  A.num = v => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
  A.fix = (v, d = 1) => A.num(v) ? Number(v).toFixed(d) : "-";
  A.ms = v => A.num(v) ? Number(v).toFixed(1) + " ms" : "-";
  A.fps = v => A.num(v) ? Number(v).toFixed(1) + " fps" : "-";
  A.count = v => A.num(v) ? String(Math.round(Number(v))).replace(/\B(?=(\d{3})+(?!\d))/g, ",") : "-";
  /** A span of seconds as the axis words it: "24-25 s", "24.25-24.5 s"; for the whole flight "14:05-14:10". */
  A.span = (from, to, clock) => {
    if (clock) return A.clock(from) + "-" + A.clock(to);
    const tenths = Number.isInteger(from * 10) && Number.isInteger(to * 10);
    const d = (to - from) < 0.999 ? ((to - from) < 0.0999 || !tenths ? 2 : 1) : 0;
    const one = v => d ? String(Number(v.toFixed(d))) : String(Math.round(v));
    return one(from) + "-" + one(to) + " s";
  };
  A.clock = seconds => {
    const whole = Math.max(0, Math.round(seconds));
    return Math.floor(whole / 60) + ":" + String(whole % 60).padStart(2, "0");
  };

  // ---------- ticks ----------
  /** Tidy ticks inside [lo, hi] (not from 0): steps of 1, 2, 2.5 or 5 times a power of ten. */
  A.ticks = (lo, hi, count = 5) => {
    const raw = (hi - lo) / Math.max(1, count);
    const power = Math.pow(10, Math.floor(Math.log10(raw || 1)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * power).find(s => s >= raw) || 10 * power;
    const out = [];
    for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-6; v += step) out.push(Number(v.toFixed(6)));
    return {step, ticks: out};
  };
  /** A tick's label: the tick's own value, with the fewest decimals (0 to 4) that show the step exactly. A step
      of 2.5 gives "17.5" and "22.5", never "18" and "23": a rounded label puts a wrong number on a grid line. */
  A.tickLabel = (v, step) => {
    let d = 0;
    while (d < 4 && Math.abs(step * Math.pow(10, d) - Math.round(step * Math.pow(10, d))) > 1e-9) d++;
    return A.fix(v, d);
  };
  /** One grid line of a frame-time scale: its value in ms, its label, and the SAME line read as a frame rate
      (1000 / ms, rounded to `decimals` places): the right-hand side of a plot prints `rate` and has no ticks of
      its own. */
  A.tick = (v, step, decimals = 0) => ({
    v, label: A.tickLabel(v, step),
    rate: !(v > 0) ? "" : decimals ? (1000 / v).toFixed(decimals) : String(Math.round(1000 / v))});
  /** The grid lines of one scale. Their rates are whole numbers, unless two neighbouring lines would then carry
      the same one (40 and 40.5 ms are both "25"): the whole scale then gets as many decimals, 3 at most, as tell
      every line from its neighbours ("25.0", "24.7"). */
  A.tickRow = (values, step) => {
    let decimals = 0;
    const rate = v => A.tick(v, step, decimals).rate;
    const repeats = () => values.some((v, i) => i > 0 && v > 0 && values[i - 1] > 0 && rate(v) === rate(values[i - 1]));
    while (decimals < 3 && repeats()) decimals++;
    return values.map(v => A.tick(v, step, decimals));
  };
  const TIME_STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
  /** Ticks of a time window: at least `gap` pixels apart. */
  A.timeTicks = (from, to, width, gap = 70) => {
    const step = TIME_STEPS.find(s => (to - from) / s * gap <= width) || 600;
    const out = [];
    for (let v = Math.ceil(from / step - 1e-9) * step; v <= to + 1e-9; v += step) out.push(Number(v.toFixed(3)));
    return {step, ticks: out};
  };
  /** The stretch length a window gets: the shortest of the engine's steps (`limits.steps_s` of the columns
      answer) whose candles are at least `slot` px apart; the longest when none is. */
  A.stepFor = (seconds, width, slot = 5, steps = []) => {
    const found = steps.find(s => width / (seconds / s) >= slot);
    return found !== undefined ? found : steps.length ? steps[steps.length - 1] : null;
  };

  // ---------- value scales (frame time in ms; longer is up) ----------
  // A scale: {kind, lo, hi, y(ms) -> pixel, cut(ms) -> whether it is above the top, ticks: A.tickRow}.
  const rankOf = (ordered, p) => ordered[Math.max(0, Math.min(ordered.length - 1, Math.ceil(p * ordered.length) - 1))];
  const column = (data, name) => data[name].filter(v => v !== null && v !== undefined);
  const inside = (found, lo, hi) => A.tickRow(found.ticks.filter(v => v >= lo && v <= hi), found.step);
  /** "Usual frames": fitted to the stretches (the lists of a candles answer). The top is the 90th percentile of
      the stretches' longest frames (so at most one stretch in ten is cut), never under the highest box, and never
      so far up that the usual box (the median height of the middle halves) would be under 6 pixels. Longer frames
      are cut and marked at the top. */
  A.scaleFit = (data, height) => {
    const highs = column(data, "max_ms").slice().sort((a, b) => a - b);
    const low = Math.min(...column(data, "min_ms"));
    const boxes = [];
    for (let i = 0; i < data.p75_ms.length; i++) {
      if (data.p75_ms[i] !== null && data.p75_ms[i] !== undefined) boxes.push(data.p75_ms[i] - data.p25_ms[i]);
    }
    boxes.sort((a, b) => a - b);
    const usualBox = boxes.length ? Math.max(0.05, rankOf(boxes, 0.5)) : 1;
    const roomForBoxes = low + usualBox * height / 6 / 1.14;       // 1.14: the room above and below comes on top
    const top = Math.max(Math.min(rankOf(highs, 0.9), roomForBoxes), Math.max(...column(data, "p75_ms")) * 1.04);
    const pad = (top - low) * 0.06;
    const found = A.ticks(Math.max(0, low - pad), top + pad, Math.max(3, Math.round(height / 48)));
    const lo = Math.max(0, Math.min(low - pad, found.ticks[0])), hi = top + pad;
    return {kind: "usual", lo, hi, y: v => height - (Math.min(v, hi) - lo) / (hi - lo) * height, cut: v => v > hi,
            ticks: inside(found, lo, hi)};
  };
  /** "Everything": from 0 to the longest frame. */
  A.scaleAll = (data, height) => {
    const top = Math.max(...column(data, "max_ms"));
    const found = A.ticks(0, top * 1.04, Math.max(3, Math.round(height / 48)));
    const hi = Math.max(top * 1.04, found.ticks[found.ticks.length - 1]);
    return {kind: "all", lo: 0, hi, y: v => height - v / hi * height, cut: () => false,
            ticks: A.tickRow(found.ticks, found.step)};
  };
  /** The live chart: fitted to what is usual so far (`lows` and `highs`: the frame times of the game's reports,
      the boxes of measured stretches); longer frames are cut and marked, as in "Usual frames". measured: the
      measured stretches as the lists of a candles answer, when they are drawn: the scale then also holds what
      "Usual frames" would show of them (A.scaleFit), so that an ordinary second's longest frame is inside it and
      the sign "longer than the scale" marks the few that stand out. */
  A.scaleLive = (lows, highs, height, measured) => {
    if (!lows.length) {
      return {kind: "usual", lo: 0, hi: 40, y: v => height - Math.min(v, 40) / 40 * height, cut: v => v > 40,
              ticks: A.tickRow([0, 10, 20, 30, 40], 10)};
    }
    const low = Math.min(...lows), top = Math.max(...highs), pad = Math.max(0.5, (top - low) * 0.18);
    let lo = Math.max(0, low - pad), hi = top + pad;
    if (measured && column(measured, "max_ms").length && column(measured, "p75_ms").length) {
      const fit = A.scaleFit(measured, height);
      lo = Math.min(lo, fit.lo);
      hi = Math.max(hi, fit.hi);
    }
    const found = A.ticks(lo, hi, Math.max(3, Math.round(height / 48)));
    return {kind: "usual", lo, hi, y: v => height - (Math.min(v, hi) - lo) / (hi - lo) * height, cut: v => v > hi,
            ticks: inside(found, lo, hi)};
  };
  /** Several runs on one chart: fitted to the medians of all runs with 12 % of room; nothing is cut. */
  A.scaleLines = (values, height) => {
    const low = Math.min(...values), high = Math.max(...values), pad = (high - low) * 0.12 || 1;
    const lo = Math.max(0, low - pad), hi = high + pad;
    const found = A.ticks(lo, hi, Math.max(3, Math.round(height / 48)));
    return {kind: "lines", lo, hi, y: v => height - (v - lo) / (hi - lo) * height, cut: () => false,
            ticks: inside(found, lo, hi)};
  };
  /** The scale of the setting chart.scale: "usual" or "all". */
  A.scaleOf = (kind, data, height) => kind === "all" ? A.scaleAll(data, height) : A.scaleFit(data, height);

  // ---------- the time axis of a plot: the window [from, to] on `width` pixels ----------
  A.xOf = (from, to, width) => t => (t - from) / (to - from) * width;
  /** Which stretch lies under a time: the index whose [s, s + len_s) holds it; -1 outside. */
  A.hit = (data, t) => {
    let lo = 0, hi = data.s.length - 1;
    if (!data.s.length || t < data.s[0] || t > data.s[hi] + data.len_s[hi]) return -1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >> 1;
      if (data.s[mid] <= t) lo = mid; else hi = mid - 1;
    }
    return lo;
  };
  /** A window {from, to} zoomed by `factor` around the time `at`, kept inside [0, total] and never shorter than
      `least` seconds. */
  A.zoom = (view, factor, at, total, least = 1) => {
    const length = Math.min(total, Math.max(least, (view.to - view.from) * factor));
    const share = (at - view.from) / (view.to - view.from);
    const from = Math.max(0, Math.min(total - length, at - share * length));
    return {from, to: from + length};
  };
  A.pan = (view, seconds, total) => {
    const length = view.to - view.from;
    const from = Math.max(0, Math.min(total - length, view.from + seconds));
    return {from, to: from + length};
  };
  /** A candle's box for a slot: 0.62 of it, never wider than 11 px, never under 3. */
  A.bodyWidth = slot => Math.max(3, Math.min(11, Math.round(slot * 0.62)));

  // ---------- what the lower charts' series say for one stretch (the engine's lists; nothing is worked out) ----
  /** series: the `series` of a marks answer, {memory: {every_s, t_s, vram_mb, ram_mb}, game: {t_s, len_s, fps,
      frame_ms, being_made}} (each may be missing). Gives {memory: {t_s, vram_mb, ram_mb} | null, game: {from_s,
      to_s, fps, frame_ms, being_made} | null}: the newest memory reading at or before the stretch's end and less
      than one reading's distance before its start; the game's report whose own span (t_s - len_s, t_s] holds the
      stretch's middle. */
  A.seriesAt = (series, from_s, to_s) => {
    const out = {memory: null, game: null};
    const memory = series && series.memory, game = series && series.game;
    if (memory && memory.t_s) {
      const every = A.num(memory.every_s) ? memory.every_s : 2;
      for (let k = 0; k < memory.t_s.length && memory.t_s[k] <= to_s; k++) {
        if (memory.t_s[k] <= from_s - every) continue;
        out.memory = {t_s: memory.t_s[k], vram_mb: memory.vram_mb[k], ram_mb: (memory.ram_mb || [])[k]};
      }
    }
    if (game && game.t_s) {
      const middle = (from_s + to_s) / 2;
      for (let k = 0; k < game.t_s.length; k++) {
        const begins = game.t_s[k] - game.len_s[k];
        if (middle > begins && middle <= game.t_s[k]) {
          out.game = {from_s: Math.max(0, begins), to_s: game.t_s[k], fps: game.fps[k],
                      frame_ms: game.frame_ms[k], being_made: game.being_made[k]};
          break;
        }
      }
    }
    return out;
  };
  /** The read-out's parts for the lower charts that are ticked (panes: their ids). */
  A.seriesWords = (found, panes) => {
    const out = [], memory = found.memory, game = found.game;
    if (memory && panes.includes("memory") && A.num(memory.vram_mb)) {
      out.push("video memory " + A.fix(memory.vram_mb / 1024) + " GB");
    }
    if (memory && panes.includes("ram") && A.num(memory.ram_mb)) {
      out.push("RAM " + A.fix(memory.ram_mb / 1024) + " GB");
    }
    if (game && panes.includes("rate") && A.num(game.fps)) {
      out.push("the game's own frame rate " + A.fps(game.fps) + " (its report of "
        + A.span(game.from_s, game.to_s) + ")");
    }
    if (game && panes.includes("shaders") && A.num(game.being_made)) {
      out.push(game.being_made + (game.being_made === 1 ? " shader" : " shaders") + " being built (the game's report)");
    }
    return out;
  };

  // ---------- a timed run: a scene the player named and played by hand, no zone of the route ----------
  /** Whether a run answer, a table row or an answer the pane laid the run's kind on is of a timed run. */
  A.timed = thing => !!thing && thing.mode === "timed";
  /** The scene of a timed run, in the words of the Results tab. */
  A.sceneWords = thing => (thing && thing.scene) || "scene not named";

  // ---------- the read-out of one stretch, as lines of text ----------
  const PART_WORDS = {before: "before the first flight", between: "between two zones", after: "after the last flight",
                      all: "no zone was flown"};
  /** Where a part of the whole run lies (an entry of an answer's `parts`): in a zone, or outside every zone.
      With the seconds of a stretch (from, to) the words also say which seconds of the zone these are. timed: the
      run is a timed run, which has one recording and no zone, no lap and no flight. */
  A.partWords = (part, from, to, timed) => {
    if (timed) {
      if (!part || part.kind !== "pass") {
        return (part && part.kind === "after" ? "after the recording" : "before the recording") + ", not measured";
      }
      return A.num(from) && A.num(to) ? A.span(Math.max(0, from - part.from_s), to - part.from_s) + " of the recording"
        : "the recording";
    }
    if (!part) return "between two zones, not measured";
    if (part.kind !== "pass") return (PART_WORDS[part.kind] || PART_WORDS.between) + ", not measured";
    const lap = "zone " + part.zone + ", " + (part.measured ? "measured lap" : "warm lap, not measured");
    return A.num(from) && A.num(to)
      ? lap + ", " + A.span(Math.max(0, from - part.from_s), to - part.from_s) + " of the zone" : lap;
  };
  /** data: a candles answer; when the chart has lower charts, the pane lays the `series` of the marks answer of
      the same time frame on it as data.series, and the run's kind as data.mode. i: the stretch; scale: the plot's
      (may be missing); panes: the ids of the lower charts that are ticked. The first line is the head ("24-25 s
      of zone 2"; of a timed run "24-25 s of the recording"). */
  A.readout = (data, i, scale, panes) => {
    if (i < 0) return [];
    const clock = data.scope === "run";                  // the whole run: minutes and seconds of the recording
    const from = data.s[i], to = data.s[i] + data.len_s[i], timed = A.timed(data);
    const part = (data.parts || [])[data.part ? data.part[i] : 0];
    const zone = () => !part || !part.zone ? ""
      : " of zone " + part.zone + (part.measured === false ? " (warm lap: not measured)" : "");
    const where = clock ? (timed ? " of the run: " : " of the recording: ") + A.partWords(part, from, to, timed)
      : timed ? " of the recording" : zone();
    const head = A.span(from, to, clock) + where;
    if (!data.n[i]) return [head, "no frame in these seconds"];
    const stutters = data.stutters[i], lost = (data.stutter_lost_ms || [])[i];
    const cut = scale && scale.cut(data.max_ms[i]);
    return [head,
      data.n[i] + (data.n[i] === 1 ? " frame" : " frames"),
      "longest " + A.ms(data.max_ms[i]) + (cut ? " (above the scale)" : ""),
      "middle half " + A.fix(data.p25_ms[i]) + "-" + A.ms(data.p75_ms[i]),
      "median " + A.ms(data.p50_ms[i]) + " (as a rate: " + A.fps(1000 / data.p50_ms[i]) + ")",
      "shortest " + A.ms(data.min_ms[i]),
      // between two flights there is no zone and so no stutter rule: the engine gives null and nothing is said
      stutters === null || stutters === undefined ? null : !stutters ? "no stutter"
        : stutters + (stutters === 1 ? " stutter" : " stutters") + (lost ? ", " + A.fix(lost, 0) + " ms lost" : ""),
      data.never_shown[i] ? data.never_shown[i] + " never shown" : null]
      .concat(panes && data.series ? A.seriesWords(A.seriesAt(data.series, from, to), panes) : []).filter(Boolean);
  };

  // ---------- marks on the time line: a letter each, never a colour alone (the engine's kinds) ----------
  A.MARKS = {
    shaders: {letter: "S", name: "shaders being built"},
    hitch: {letter: "H", name: "hitch the game reported"},
    stall: {letter: "W", name: "waited for a shader"},
    left_out: {letter: "D", name: "parts of the picture left out"},
    error: {letter: "E", name: "error report in the game's log"},
    warning: {letter: "!", name: "warning of the game or of rbench"},
    weather: {letter: "!", name: "the weather changed"},
    route_error: {letter: "!", name: "the flight code reported an error"},
    route_wait: {letter: "!", name: "the flight code waited"},
    clock_change: {letter: "C", name: "the route changes the game's clock"},
    checkpoint: {letter: "", name: "quarters of the zone"},
    screenshot: {letter: "P", name: "picture taken"},
    note: {letter: "N", name: "rbench's own note"},
    start_step: {letter: "\u00b7", name: "a step of the start"},
    end_step: {letter: "\u00b7", name: "a step of the end"},
    in_world: {letter: "\u00b7", name: "the game is in the world"},
    teleport: {letter: "\u00b7", name: "the camera is put at the zone's start"},
    warmup: {letter: "\u00b7", name: "the wait before a flight"},
    session_end: {letter: "\u00b7", name: "the last flight is over"},
  };

  // ---------- runs on one chart: a letter and a marker shape each ----------
  A.LETTERS = ["A", "B", "C", "D"];
  A.SHAPES = ["circle", "square", "triangle", "diamond"];
  A.MAX_ON_CHART = 4;

  // ---------- the table's columns: what only a screen needs ----------
  // The engine owns the list of columns (GET /api/advanced/columns: id, title, unit, type, level, group, better,
  // and a sentence for each in `explain`). Here stand the short head of a column and its decimals. A head may
  // hold ONE line break: its second line then stands where the unit stands, so a long name does not widen its
  // column. A column without an entry gets its title (the unit in brackets) and one decimal: A.headOf.
  const head = (text, d = 0) => ({head: text, d});
  A.HEADS = {
    created_utc: head("Date (UTC)"), runner: head("Runner"), build_label: head("Build"), preset: head("Preset"),
    zones: head("Zones"), zone: head("Zone"), verdict: head("Verdict"), label: head("Label"), repeat: head("Repeat"),
    warm_lap: head("Warm lap"), status: head("Status"), mode: head("Kind of run"), start: head("Start"),
    job: head("Job"), weather: head("Weather"), practice: head("Fake mode run"), pass: head("Pass"),
    fps: head("Frame rate (fps)", 2), change_fps_pct: head("vs base (%)", 1), fps_pooled: head("Pooled (fps)", 2),
    seconds: head("Seconds measured", 1), frames: head("Frames"), change_p50_pct: head("Median vs base (%)", 1),
    change_low_pct: head("1 % low vs base (%)", 1), change_word: head("Against the base"),
    low_1pct_fps: head("1 % low (fps)", 2), low_0_1pct_fps: head("0.1 % low (fps)", 2),
    p50_ms: head("Median (ms)", 1), worst_ms: head("Worst (ms)", 1), stutters: head("Stutters"),
    stutter_lost_ms: head("Lost to\nstutters (ms)"), unevenness_pct: head("Unevenness (%)", 1),
    p95_ms: head("p95 (ms)", 1), p99_ms: head("p99 (ms)", 1), p99_9_ms: head("p99.9 (ms)", 1),
    frames_over_100ms: head("Over 100 ms"), stutter_longest_ms: head("Longest stutter (ms)", 1),
    spark_ms: head("Along the flight"),
    vram_mb: head("Video memory (GB)", 1), ram_mb: head("RAM (GB)", 1),
    card_used_mb: head("Video memory,\nall programs (GB)", 1), card_mb: head("Card (GB)"),
    card_share_pct: head("Card in use (%)"), memory_looks: head("Memory readings"),
    shader_reports: head("Shader\nreports"), game_reports: head("Game reports"), shader_most: head("Most at once"),
    hitch_lines: head("Game hitches"), hitch_longest_ms: head("Longest hitch (ms)"), stall_lines: head("Shader waits"),
    never_shown_pct: head("Never shown (%)", 2), cap_share_pct: head("At the 60 fps limit (%)", 1),
    gpu_p50_ms: head("Graphics card, median (ms)", 1), present_modes: head("How frames reached the screen"),
    camera: head("Camera path"), clean: head("Clean flight"), checks_failed: head("Failed checks"),
    checks_warned: head("Warnings"), checks_unknown: head("Not decided"), checks_passed: head("Passed checks"),
    fails: head("Which checks failed"), flags: head("Unusual things"), events_lost: head("Lost by capture"),
    capture_backend: head("Capture"), start_flight_code_s: head("Flight code ready (s)", 1),
    start_world_s: head("In the world (s)", 1), start_first_flight_s: head("First flight (s)", 1),
    run_s: head("Whole run (s)"), live_frames_read: head("Frame file read"), live_asked: head("Live requests"),
    preset_title: head("Preset's settings"),
  };
  /** The head and the decimals of one of the engine's columns. */
  A.headOf = column => A.HEADS[column.id] || {head: column.title + (column.unit ? " (" + column.unit + ")" : ""), d: 1};
  /** The two lines of a column head: the name, and under it the unit (or the second line of a head with a line
      break). */
  A.headLines = text => text.includes("\n") ? text.split("\n")
    : text.includes(" (") ? [text.slice(0, text.indexOf(" (")), text.slice(text.indexOf(" (") + 1)] : [text];
  /** A head as running text (a filter chip, a table view's head). */
  A.headText = text => text.replace("\n", " ");
  // Columns the chooser does not offer: other columns' cells are made of them, or they are the sign of a change.
  A.NOT_OFFERED = ["runner_name", "build", "zone_name", "change_word"];
  // Columns the filter editor does not offer (it does offer change_word: "Against the base is slower").
  A.NOT_FILTERED = ["runner_name", "build", "zone_name"];
  /** What a head's tooltip says: the full name, the engine's sentence (explain: the columns answer's map of
      them), and which way is better. */
  A.columnTip = (column, explain) => {
    const about = explain && explain[column.id];
    const better = column.better === "higher" ? " Higher is better."
      : column.better === "lower" ? " Lower is better." : "";
    return column.title + "." + (about ? " " + about : "") + better;
  };

  // ---------- filters: which conditions a column takes, and how one reads ----------
  // Text columns of few values: the editor offers their values to tick.
  A.FEW = ["runner", "preset", "verdict", "status", "mode", "capture_backend", "change_word"];
  /** The kind of a column for the filter editor: "number", "time", "few", "text", "list" or "bool" (null for a
      column that cannot be filtered: the tiny line). */
  A.kindOf = column => {
    if (!column || !["number", "time", "text", "list", "bool"].includes(column.type)) return null;
    return column.type === "text" && A.FEW.includes(column.id) ? "few" : column.type;
  };
  // By kind: [the engine's op, the words of the page]. The engine knows more ops (gt, lt, ne, known); five ways
  // to say "more than" would make the editor harder and add nothing.
  A.CONDITIONS = {
    number: [["ge", "is at least"], ["le", "is at most"], ["between", "is between"], ["eq", "is exactly"],
             ["unknown", "is not known"]],
    time: [["ge", "is from"], ["le", "is until"], ["between", "is between"]],
    few: [["in", "is"], ["is_not", "is not"]],
    text: [["contains", "contains"], ["is", "is"], ["unknown", "is not known"]],
    list: [["has", "include"], ["has_not", "do not include"]],
    bool: [["is", "is"]],
  };
  // The engine's other ops, for a filter that was not made in the editor (a set of rbench, an older file).
  const OTHER_OPS = {gt: "is more than", lt: "is less than", ne: "is not", eq: "is exactly", is: "is", in: "is",
                     is_not: "is not", contains: "contains", known: "is known", unknown: "is not known",
                     has: "include", has_not: "do not include", ge: "is at least", le: "is at most",
                     between: "is between"};
  const NO_VALUE = ["known", "unknown"];
  /** A filter {key, op, value} as its chip says it: "Stutters is at least 1", "Runner is alder or birch".
      column: the engine's column of that key (may be missing: the key's own head, or the key, is used). */
  A.filterWords = (filter, column) => {
    const name = A.headText((A.HEADS[filter.key] || (column ? A.headOf(column) : {head: filter.key})).head);
    const found = (A.CONDITIONS[A.kindOf(column)] || []).find(entry => entry[0] === filter.op);
    const op = found ? found[1] : OTHER_OPS[filter.op] || filter.op;
    if (NO_VALUE.includes(filter.op)) return name + " " + op;
    const one = v => v === true ? "yes" : v === false ? "no" : filter.key === "runner" ? RB.nameOf(v) : String(v);
    const value = Array.isArray(filter.value) ? filter.value.map(one).join(filter.op === "between" ? " and " : " or ")
      : one(filter.value);
    return name + " " + op + " " + value;
  };
  /** What is wrong with a filter that is being edited (null: it can be applied). */
  A.filterProblem = (filter, column) => {
    const kind = A.kindOf(column);
    if (!kind) return "Choose a column.";
    if (NO_VALUE.includes(filter.op)) return null;
    const empty = v => v === "" || v === null || v === undefined;
    const values = filter.op === "between" ? filter.value : [filter.value];
    if (kind === "number") {
      if (!Array.isArray(values) || values.length < (filter.op === "between" ? 2 : 1) || values.some(v => !A.num(v))) {
        return "Type a number.";
      }
      if (filter.op === "between" && Number(values[0]) > Number(values[1])) {
        return "The first number must not be larger than the second.";
      }
      return null;
    }
    if (!Array.isArray(values) || values.length < (filter.op === "between" ? 2 : 1) || values.some(empty)) {
      return "Give a value.";
    }
    return Array.isArray(filter.value) && !filter.value.length ? "Give a value." : null;
  };

  // ---------- the filter sets of rbench: each as a saved set is kept (empty columns: the usual ones) ----------
  const newest = [{key: "created_utc", dir: "desc"}];
  const set = (name, rows, filters, sort, title) => (
    {name, rows, columns: [], sort, filters, q: "", title: title || null});
  A.SETS = [
    set("All runs", "runs", [], newest),
    set("All zones", "zones", [], newest),
    set("Stutters first", "zones", [{key: "stutters", op: "ge", value: 1}], [{key: "stutter_lost_ms", dir: "desc"}]),
    set("Shaders being built in the measured lap", "zones", [{key: "shader_reports", op: "ge", value: 1}],
        [{key: "shader_reports", dir: "desc"}]),
    // By the engine's word, not by the figure: a row that shows -2.95 % can be called slower.
    set("Slower than the base", "runs", [{key: "change_word", op: "is", value: "slower"}],
        [{key: "change_fps_pct", dir: "asc"}],
        "Runs that are slower than what the base gives them to stand against, by Compare's rule."),
  ];

  // ---------- a change against the base: its words, its sign and its step of the map ----------
  // change: the engine's {fps_pct, p50_pct, low_pct, word, marked, why[], against}, or null. The engine decides
  // the word ("faster", "slower", "within the noise", "no clear change", "the base", null); the page never does.
  const NOTHING = "There is nothing to set this against.";
  // The engine's rule: under about 3 % (Compare's margin measures the faster of the two against the slower, so a
  // row that shows -2.9 % can be called slower), or inside what the base's runs differ by.
  const NOISE_PCT = 3;
  // The two change columns that are not the frame rate's: the figure's own name, and its own words for up and down.
  const OWN_FIGURES = {p50_pct: {name: "median frame time", up: "longer", down: "shorter"},
                       low_pct: {name: "1 % low", up: "higher", down: "lower"}};
  /** Why a change counts as noise, when the reason is how far the base's own runs lie apart (the engine's
      against.spread_fps_pct and against.spread_p50_pct, of a build as base): "the base's 3 runs differ by 32.6 %".
      A change that does not lie inside the frame rate's spread is noise by the median frame time's, which is
      then said too: "... differ by 32.6 %, and by 47.2 % in the median frame time" (without it a change of 45 %
      would read as inside 32.6 %). Empty where the 3 % rule alone decided. */
  A.spreadWords = change => {
    const against = change && change.against;
    if (!change || change.word !== "within the noise" || !against || against.kind !== "build") return "";
    const over = value => A.num(value) && value > NOISE_PCT;
    const rate = over(against.spread_fps_pct), median = over(against.spread_p50_pct);
    if (!rate && !median) return "";
    const runs = "the base's " + (A.num(against.runs) ? against.runs + " " : "") + "runs differ by ";
    const inside = rate && Math.abs(Number(change.fps_pct) || 0) < against.spread_fps_pct;
    if (inside || !median) return runs + A.fix(against.spread_fps_pct) + " %";
    return runs + (rate ? A.fix(against.spread_fps_pct) + " %, and by " : "") + A.fix(against.spread_p50_pct)
      + " % in the median frame time";
  };
  /** A change in words, for a title and a screen reader. The engine's word judges the FRAME RATE. A cell of
      another figure (which: "p50_pct" for the median frame time's change, "low_pct" for the 1 % low's; pct: that
      figure) names its figure with words of its own, and then says what the word is said of: a 1 % low that fell
      by 18 % in a run that is 9.8 % faster reads "1 % low 18.0 % lower than the base's; by the frame rate: 9.8 %
      faster than the base". than: what the row stands against, where that is not the page's base ("the run
      before" in the list of the newest runs). */
  A.changeWords = (change, pct, which, than) => {
    if (!change || !change.word) return (change && change.why && change.why[0]) || NOTHING;
    if (change.word === "the base") return "this is the base";
    const spread = A.spreadWords(change);
    const moved = RB.pct(change.fps_pct);
    const rate = change.word === "within the noise" ? "within the noise (" + moved + ")" + (spread ? ": " + spread : "")
      : change.word === "no clear change"
        ? "no clear change (" + moved + " in frame rate, but the median frame time does not move with it)"
        : (A.num(change.fps_pct) ? Math.abs(change.fps_pct).toFixed(1) + " % " : "") + change.word + " than "
          + (than || "the base");
    const own = OWN_FIGURES[which];
    if (!own) return rate;
    const size = A.num(pct) ? Math.abs(Number(pct)).toFixed(1) : null;
    const words = size === null ? " not known" : Number(size) === 0 ? " the same as the base's"
      : " " + size + " % " + (pct > 0 ? own.up : own.down) + " than the base's";
    return own.name + words + "; by the frame rate: " + rate;
  };
  /** "up" (faster), "down" (slower), "level" (within the noise, or no clear change); null for the base itself and
      where there is nothing to set against. */
  A.changeMark = change => {
    const word = change && change.word;
    return word === "faster" ? "up" : word === "slower" ? "down"
      : word === "within the noise" || word === "no clear change" ? "level" : null;
  };
  /** The step of the map: 0 for level and for no change at all, 1 to 3 by the size (from 3 %, 6 % and 12 %). */
  A.changeStep = change => {
    const mark = A.changeMark(change);
    if (!mark || mark === "level" || !A.num(change.fps_pct)) return 0;
    const size = Math.abs(change.fps_pct);
    return size >= 12 ? 3 : size >= 6 ? 2 : 1;
  };

  // ---------- why something is not there: what a "-" says ----------
  // Only what the engine's answer proves is said: the run's status and kind, the state of its frames, its other
  // figures in the same answer. Where none of them gives the reason, the "-" stays without a sentence.
  const WHY = A.WHY = {
    unreadable: "rbench could not read this run's files.",
    live: "This run is still being flown.",
    early: "This run has no results: it ended early.",
    none: "This run has no results, so this is not known.",
    noFrame: "No frame was recorded here.",
    fewFrames: "Too few frames were recorded to give a frame rate.",
    noStutter: "There was no stutter, so there is no longest one.",
    noHitch: "The game reported no hitch, so there is no longest one.",
    noReport: "rbench has no report of the game from the measured lap.",
    memory: "This run holds no reading of it.",
    older: "Runs made by older versions of rbench have none.",
    looks: "This run kept no list of its memory readings.",
    zoneMemory: "This run holds no memory reading of this zone.",
    label: "This run has no label.",
    weather: "No weather was asked for.",
    flags: "Nothing unusual was noted.",
    fails: "No check failed.",
    notChecked: "This run was not checked.",
    job: "No job is noted for this run.",
    condition: "This run's files do not tell.",
    liveView: "This run was made before rbench noted this.",
    timedJob: "A timed run belongs to no job.",
    timedLooks: "A timed run keeps no list of its memory readings.",
    timedLog: "A timed run keeps no log of the game.",
    timedStart: "rbench does not start the game of a timed run.",
    timedCamera: "A timed run flies no camera path.",
    timedLive: "The Live view does not follow a timed run.",
    reading: "rbench is still reading the runs: what this stands against may come.",
    noRate: "What this stands against has no frame rate.",
  };
  const ENDED_BADLY = ["failed", "aborted", "did_not_end"];
  // What a column is made from. The first list: every run that has results has these, but for fps, which can be
  // missing alone.
  const MADE_FROM = {
    results: ["fps_pooled", "p50_ms", "seconds", "frames", "low_1pct_fps", "low_0_1pct_fps", "p95_ms", "p99_ms",
              "p99_9_ms", "worst_ms", "frames_over_100ms", "never_shown_pct", "fps"],
    frames: ["stutters", "stutter_lost_ms", "stutter_longest_ms", "unevenness_pct", "spark_ms"],
    memory: ["vram_mb", "ram_mb", "card_used_mb", "card_mb", "card_share_pct", "memory_looks"],
    log: ["game_reports", "shader_reports", "shader_most", "hitch_lines", "hitch_longest_ms", "stall_lines"],
    zones: ["camera", "clean", "start_first_flight_s"],
    start: ["start_flight_code_s", "run_s"],
    view: ["live_frames_read", "live_asked"],
  };
  const madeFrom = id => Object.keys(MADE_FROM).find(name => MADE_FROM[name].includes(id)) || null;
  A.unknown = value => value === null || value === undefined || value === ""
    || (Array.isArray(value) && !value.length);
  const ofZone = row => A.num(row.zone) || A.num(row.pass);
  // Which other columns tell why a "-" stands in one. (Those of READS_ALWAYS tell whether there are results.)
  const READS_ALWAYS = ["fps", "p50_ms", "frames"];
  const READS = {stutter_longest_ms: ["stutters"], hitch_longest_ms: ["hitch_lines"], fails: ["checks_passed"],
                 repeat: ["job"], card_share_pct: ["card_used_mb", "card_mb"]};
  /** The columns to ask for beside the shown ones (ids), so that A.whyUnknown knows the reason of every "-". */
  A.askedBeside = ids => [...new Set(READS_ALWAYS.concat(...ids.map(id => READS[id] || [])))]
    .filter(id => !ids.includes(id));
  /** Whether a run's row proves that the run has no results: its frame rate and every other measured figure that was
      asked are missing. (The frame rate alone proves nothing: it can be missing alone. A zone's row is made from the
      results.) */
  const noResults = (row, cell) => {
    const asked = MADE_FROM.results.filter(id => id !== "fps").map(cell).filter(value => value !== undefined);
    return !ofZone(row) && cell("fps") === null && asked.length > 0 && asked.every(value => A.unknown(value));
  };
  /** Why the column `id` of a row is not known: one sentence, or null where the answer does not tell. row: a row of
      a table answer; cell(id): its value of another column, undefined for one that was not asked. opts.states: the
      engine's sentences for a run's frames (`frames_states` of the columns answer); opts.logLater: the engine left
      the game's logs of some runs for later. */
  A.whyUnknown = (id, row, cell, opts = {}) => {
    const timed = A.timed(row), from = madeFrom(id);
    if (row.problem || (!row.runner && !row.status)) return WHY.unreadable;
    if (id.startsWith("cond_")) return WHY.condition;
    if (["label", "weather", "flags"].includes(id)) return WHY[id];
    if (id === "job" || id === "repeat") {
      return timed ? WHY.timedJob : id === "job" || cell("job") === null ? WHY.job : null;
    }
    if (id === "fails") {
      return row.verdict === "not_checked" ? WHY.notChecked
        : ["valid", "valid_with_warnings"].includes(row.verdict) || cell("checks_passed") > 0 ? WHY.fails : null;
    }
    if (!from) return null;
    if (row.frames_state === "live") return WHY.live;
    if (["results", "frames", "log", "zones"].includes(from) && noResults(row, cell)) {
      return ENDED_BADLY.includes(row.status) ? WHY.early : WHY.none;
    }
    if (["results", "frames"].includes(from) && ofZone(row) && cell("frames") === 0) return WHY.noFrame;
    switch (from) {
      // The engine gives no mean for a run with a zone that lost its frames; the other figures are there.
      case "results": return id === "fps" && !ofZone(row) && cell("fps") === null
        && MADE_FROM.results.some(other => !A.unknown(cell(other))) ? WHY.fewFrames : null;
      case "frames": return row.frames_state !== "ready" ? (opts.states || {})[row.frames_state] || null
        : id === "stutter_longest_ms" && cell("stutters") === 0 ? WHY.noStutter : null;
      case "memory":
        if (id === "card_share_pct" && cell("card_mb") !== null && cell("card_used_mb") !== null) return null;
        if (timed && (ofZone(row) || id === "memory_looks") && id !== "card_mb") return WHY.timedLooks;
        return ofZone(row) && !["card_mb", "card_share_pct"].includes(id) ? WHY.zoneMemory
          : (id === "memory_looks" ? WHY.looks : WHY.memory)
            + (timed || ENDED_BADLY.includes(row.status) ? "" : " " + WHY.older);
      case "log": return timed ? WHY.timedLog : id === "hitch_longest_ms" && cell("hitch_lines") === 0 ? WHY.noHitch
        : opts.logLater || (id === "hitch_longest_ms" && cell("hitch_lines") !== null) ? null : WHY.noReport;
      case "zones": return id === "start_first_flight_s" ? null : timed && id === "camera" ? WHY.timedCamera
        : row.verdict === "not_checked" ? WHY.notChecked : null;
      case "start": return timed ? WHY.timedStart : null;
      default: return timed ? WHY.timedLive : row.status === "complete" ? WHY.liveView : null;
    }
  };
  /** Why a row has no change (its change has no word): what the row itself lacks first, then what it stands
      against, then the engine's own sentence. opts.reading: the engine still reads the runs folder. */
  A.whyNoChange = (row, cell, opts = {}) => {
    const change = row.change || null, against = change && change.against;
    const own = A.unknown(cell("fps")) ? A.whyUnknown("fps", row, cell, opts) : null;
    if (own) return own;
    if (!against && opts.reading && !A.timed(row)) return WHY.reading;
    if (against && change.fps_pct === null && !ofZone(row) && A.num(cell("fps"))) return WHY.noRate;
    return A.changeWords(change);
  };

  // ---------- the base: the entries of its select ----------
  /** A runner and its build in few words: "alder v1.1.0" for the label "v1.1.0 (release, exe 1a1a1a1a)". */
  A.buildWords = (runner, label) => {
    const text = RB.buildText(runner, label);
    const short = text.includes(" (") ? text.slice(0, text.indexOf(" (")) : text;
    return RB.nameOf(runner) + (short ? " " + short : "");
  };
  /** The select "Base". base: the settings' base (null: the build before). understood: the `base` of a table
      answer, which names a chosen run or build ({kind, id, runner, build, build_label, created_utc}), or null.
      selected: {run, runner, build, build_label, created_utc} of the selected run, or null. Gives {value: the
      entry that is chosen, options: [[value, words]], bases: the base each entry stands for}. A run or a build
      is offered as "This run" and "This build" until it is the base; then it reads "Run: ..." or "Build: ...". */
  A.baseChoices = (base, understood, selected) => {
    const kind = base && ["previous", "run", "build"].includes(base.kind) ? base.kind : "build_before";
    const options = [["build_before", "The build before (same runner)"], ["previous", "The run before (same build)"]];
    const bases = {build_before: {kind: "build_before"}, previous: {kind: "previous"}};
    const named = understood && understood.kind === kind ? understood : null;
    if (kind === "run") {
      options.push(["run", "Run: " + (named ? A.buildWords(named.runner, named.build_label) + ", "
        + RB.stamp(named.created_utc) : base.id)]);
      bases.run = base;
    }
    if (kind === "build") {
      // While the engine still reads the runs, a build's answer has no label yet (build_label null, 0 runs): the
      // build's key stands, as before the answer came.
      options.push(["build", "Build: " + (named && named.build_label ? A.buildWords(named.runner, named.build_label)
        : RB.nameOf(base.runner) + " " + base.build)]);
      bases.build = base;
    }
    if (selected && !(kind === "run" && base.id === selected.run)) {
      options.push(["this_run", "This run: " + A.buildWords(selected.runner, selected.build_label) + ", "
        + RB.stamp(selected.created_utc)]);
      bases.this_run = {kind: "run", id: selected.run};
    }
    const same = kind === "build" && selected && base.runner === selected.runner && base.build === selected.build;
    if (selected && selected.runner && selected.build && !same) {
      options.push(["this_build", "This build: " + A.buildWords(selected.runner, selected.build_label)]);
      bases.this_build = {kind: "build", runner: selected.runner, build: selected.build};
    }
    return {value: kind, options, bases};
  };

  // ---------- what the screen shows first ----------
  /** The run and zone the chart shows when none was chosen: of the rows of a table answer (run rows, newest
      first) the first whose frames can be shown ("the newest run that has a frame file"), else the first; its
      lowest zone when the answer has the column `zones`. Null without a row. */
  A.firstChoice = answer => {
    const rows = (answer && answer.data) || [];
    const row = rows.find(entry => ["ready", "not_read"].includes(entry.frames_state)) || rows[0];
    if (!row) return null;
    const at = (answer.columns || []).findIndex(entry => (entry.id || entry) === "zones");
    const zones = at >= 0 && Array.isArray(row.cells[at]) ? row.cells[at].filter(A.num) : [];
    return {run: row.run, zone: zones.length ? Math.min(...zones) : null};
  };

  // ---------- a clicked row stays where it is on the screen ----------
  /** What the screen keeps of the thing that was clicked in the table or a side list, so that it stays under the
      pointer while a card above it changes its height (the chart of another kind, an answer that comes later).
      The screen says where the thing's marks stand (their tops in the window; null for a mark that is not there:
      the row itself, the row found again by its key after the list was drawn anew, its part of the board) and
      how far the page is scrolled, and scrolls the page by what shift() answers. Pure: no element is touched. */
  A.stay = () => {
    let held = null;                    // {tops: where the thing is wanted, y: where the page was left}
    return {
      hold(tops, y) { held = {tops, y}; },
      drop() { held = null; },
      holding: () => held !== null,
      /** The top at which mark n is wanted (null: nothing is held, or that mark was not there). */
      wanted: n => (held && A.num(held.tops[n]) ? held.tops[n] : null),
      /** The board changed its size: how far the page must scroll (0: not at all). A page at its top or its end
          cannot follow all the way: the place that is wanted stays, for the next change. */
      shift(tops) {
        const i = held ? held.tops.findIndex((top, n) => top !== null && A.num(tops[n])) : -1;
        return i < 0 ? 0 : Math.round(tops[i] - held.tops[i]);
      },
      /** The page stands at y. own: this screen or the browser put it there while the board changed its size.
          Anywhere else it was the user: the place is theirs now. Returns whether the thing is still held. */
      scrolled(y, own) {
        if (held && own) held.y = y;
        else if (held && Math.abs(y - held.y) > 1) held = null;
        return held !== null;
      },
    };
  };

  /** A row of a side list moves in the list's own box, and that box is as tall as the chart beside it: when the
      chart gets shorter the box may end above the row that was clicked. How far the box must scroll (down is
      plus) so that the row stands at the top it is wanted at, as far as the row is then whole in sight in the box
      (of a row taller than the box, its beginning). row: {top, bottom} of the row; box: {top, bottom} of what the
      box shows of its rows, under a head that stays; wanted: the top the row is wanted at (null: where it is).
      What the box cannot do the page does (A.stay). */
  A.listShift = (row, box, wanted) => {
    // Whole pixels, rounded to the side that shows the row whole: a box moves by whole pixels.
    const most = Math.floor(row.top - box.top), least = Math.min(most, Math.ceil(row.bottom - box.bottom));
    return Math.max(least, Math.min(most, A.num(wanted) ? Math.round(row.top - wanted) : 0)) || 0;
  };

  // ---------- is a measured pass flying? (the page holds its saves back for that long) ----------
  /** job: RB.live.job. True from the first event of the first measured pass until the game has been stopped. */
  A.measuredFlying = job => {
    const run = job && job.status === "running" ? job.current : null;
    if (!run || run.stopped || run.finished || !run.passes) return false;
    for (const pass of run.passes.values()) if (pass && pass.measured === true) return true;
    return false;
  };
})();
