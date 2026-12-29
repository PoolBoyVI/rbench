// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The Advanced screen's view "Live": what is known while a run flies. It asks rbench's engine (GET
// /api/advanced/live) only while it is on screen, at the pace the answer names, one request at a time, and draws
// once for an answer that brought something: nothing moves by itself and nothing here needs a click. What the game
// says of itself is grey and is called the game's own; what rbench measured wears the runner's colour. Every
// figure comes from the engine: the functions on RB.adv.live below only keep, sort and word what came (they are
// pure and tested with Node); the drawing follows them.
"use strict";
(function () {
  const RB = window.RB;
  const {h, s} = RB;
  const A = RB.adv;
  const live = A.live = {};

  // The sentences of this view.
  const T = {
    hands: "Do not click in rbench while a run flies: the game must stay in front, or the run gets a warning. Put "
      + "this window on a second screen before you start.",
    handsMore: "With \u201cOpen the live view when a job starts\u201d in Page settings, rbench shows this view by "
      + "itself after Start. To stop a job, use the Run tab.",
    noJob: "No run is flying. Start a job on the Run tab: this view then follows it.",
    otherProgram: "A run is flying in another rbench program. This view follows only runs started in this window.",
    timedRun: "A timed run is being recorded. This view follows only the flights of a job.",
    playOnce: "A game that Play started is running. This view follows only the flights of a job.",
    liveWill: "While a run flies you see here which zone is being flown, the game's own frame rate about every 5 "
      + "seconds, shaders being built, hitches and the video memory.",
    openLive: "Open the live view when a job starts",
    gameOwn: "These are the game's own figures, as the game reports them about every 5 seconds.",
    gameOwnNext: "rbench's measured figures come when the run ends.",
    withMeasured: "The coloured candles are the frames rbench has measured so far, one candle a second. The grey "
      + "lines are the game's own figures.",
    withMeasuredNext: "The run's figures and its verdict come when the run ends.",
    gameKey: "the game's own frame time: one level line for each of its reports (about every 5 seconds); a thin "
      + "line up is a hitch the game reported",
    measuredKey: "measured frames (preview): one candle a second, read as in Frames of one run; a filled box holds "
      + "a stutter, judged by the median so far",
    marks: [["H", "hitch the game reported, with its length in ms"], ["W", "waited for a shader"],
            ["2", "marks that lie close together: their number and the longest in ms"]],
    cut: "longer than the scale",
    title: "This pass, live",
    waiting: "Waiting for the first flight...",
    warmMemory: "Memory is read in the measured lap only.",
    noReading: "No reading yet.",
    dropped: "The oldest points of this run are no longer shown.",
    passesSub: "The game's own figures of every pass so far. A pass is one flight through one zone.",
    flying: "The pass that is flying, as far as it has come",
    flown: "The pass that flew last",
  };
  const NB = "\u00a0";                  // a figure and its unit never part at a line's end
  const unit = (figure, name) => figure + NB + name;

  // ------------------------------------------------------------------ pure: what the view keeps

  live.MAX_POINTS = 6000;
  live.MIN_ASK_MS = 1000;
  live.MAX_ASK_MS = 30000;
  /** What the view holds between two answers. */
  live.fresh = () => ({run: null, job: null, state: "idle", after: 0, points: [], pass: null, passes: [],
                       practice: false, speed: 1, capture: null, frames: {state: "absent", note: null},
                       game: {lines: 0, lag_ms: null}, card_mb: null, cost: null, dropped: 0, run_s: null,
                       estimate_left_s: null});
  /** Lay one answer of GET /api/advanced/live over the state. Returns {reset, added, changed}: reset when another
      run flies now (the old points are gone); added: the points that are new; changed: there is something to draw
      (a new point, another state, another pass or another phase of it). */
  live.take = (state, answer) => {
    const reset = answer.run !== state.run;
    if (reset) state.points = [];
    const came = answer.points || [];
    const added = came.filter(point => point.seq > state.after);
    for (const point of added) state.points.push(point);
    if (state.points.length > live.MAX_POINTS) state.points.splice(0, state.points.length - live.MAX_POINTS);
    // On from the highest number that CAME. `last` is the newest number the engine keeps: in an answer that was
    // cut it lies beyond the points sent, and going on from there would leave the rest out for good.
    if (came.length) for (const point of came) state.after = Math.max(state.after, point.seq);
    else if (A.num(answer.last)) state.after = Math.max(state.after, answer.last);
    const was = state.pass || {}, now = answer.pass || {};
    const frames = answer.frames || {state: "absent", note: null};
    const changed = reset || added.length > 0 || answer.state !== state.state || was.pass !== now.pass
      || was.phase !== now.phase || frames.note !== state.frames.note;
    Object.assign(state, {run: answer.run, job: answer.job, state: answer.state, pass: answer.pass || null,
                          passes: answer.passes || [], practice: !!answer.practice, speed: answer.speed || 1,
                          capture: answer.capture, frames, game: answer.game || state.game,
                          card_mb: (answer.memory || {}).card_mb || null, cost: answer.cost || null,
                          dropped: answer.dropped || 0, run_s: A.num(answer.run_s) ? answer.run_s : null,
                          estimate_left_s: A.num(answer.estimate_left_s) ? answer.estimate_left_s : null});
    return {reset, added, changed};
  };
  /** Whether the user switched measured frames on (the page's settings; off at first, and off without settings). */
  live.wanted = settings => !!settings && !!settings.live && settings.live.measured === true;
  /** The view's question to the engine, after the "?": the points after this number, and measured=1 only while
      the user's switch is on. Without that flag rbench opens no growing frame file; with it, only the file of a
      fake-mode run that can be read while it is written (a real run's is never looked at while it is recorded). */
  live.query = (after, settings) => `after=${after}&measured=${live.wanted(settings) ? 1 : 0}`;
  /** Whether measured candles belong to the view now: the user's switch is on, and the engine reads the frame file
      or has read some of this pass. A real run has neither, whatever the switch still says from a fake-mode
      session. */
  live.candles = (state, wanted) => {
    const pass = state.pass ? state.pass.pass : null;
    return !!wanted && (["waiting", "on"].includes(state.frames.state) || state.points.some(
      point => point.pass === pass && point.kind === "stretch" && point.source === "measured"));
  };
  /** Whether the app's own events are ahead of the engine's answer: a job runs, and its run of the moment is not
      the one the answer tells of (before the first run's game is started, and between two runs, while the answer
      still tells of the run that ended). The view then is the new run's, which is starting. */
  live.ahead = (state, job) => {
    if (!job || job.status !== "running") return false;
    if (state.state === "idle") return true;
    return state.state === "ended" && !!job.current && !!state.run && job.current.id !== state.run;
  };
  /** In how many milliseconds the view asks again; null: it does not. shown: the view is on screen and the window
      is not hidden. jobRunning: the event stream says a job runs. */
  live.askIn = (answer, shown, jobRunning) => {
    if (!shown) return null;
    if (answer && answer.more) return 0;
    const seconds = answer ? answer.next_s : null;
    if (seconds === null || seconds === undefined) return jobRunning ? 5000 : null;
    return Math.min(live.MAX_ASK_MS, Math.max(live.MIN_ASK_MS, Math.round(seconds * 1000)));
  };
  // The frame time a report of the game is drawn at: its fps line's; its median when that line did not come.
  const levelOf = point => A.num(point.mean_ms) ? point.mean_ms : point.p50_ms;
  /** The points of one pass by what they are, each list in the flight's order, and the same in the shapes the
      shared drawing parts take: `series` (the lower charts: the game's reports and the memory readings as lists
      side by side) and `candles` (the measured stretches as the lists of a candles answer). */
  live.ofPass = (state, pass) => {
    const mine = state.points.filter(point => point.pass === pass).sort((a, b) => a.s - b.s || a.seq - b.seq);
    const of = (kind, source) => mine.filter(point => point.kind === kind && (!source || point.source === source));
    const game = of("stretch", "game"), measured = of("stretch", "measured"), memory = of("memory");
    const list = (points, key) => points.map(point => point[key] === undefined ? null : point[key]);
    const candles = {};
    for (const key of ["s", "len_s", "n", "min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "never_shown", "stutters",
                       "stutter_lost_ms", "fps"]) candles[key] = list(measured, key);
    return {game, measured, marks: mine.filter(point => point.kind === "hitch" || point.kind === "stall"), memory,
            series: {game: {known: true, t_s: game.map(point => point.s + point.len_s), len_s: list(game, "len_s"),
                            fps: list(game, "fps"), frame_ms: game.map(levelOf), being_made: list(game, "being_made")},
                     memory: {known: true, t_s: list(memory, "s"), vram_mb: list(memory, "vram_mb"),
                              ram_mb: list(memory, "ram_mb")}},
            candles};
  };
  /** The newest report of the game in the run, whatever pass it belongs to (also from before the first flight). */
  live.newest = state => {
    for (let i = state.points.length - 1; i >= 0; i--) {
      if (state.points[i].kind === "stretch" && state.points[i].source === "game") return state.points[i];
    }
    return null;
  };

  // ------------------------------------------------------------------ pure: the words

  const ms = v => `${RB.fmt(v, 1)} ms`;
  const span = point => `${RB.fmt(Math.max(0, point.s), 1)}-${RB.fmt(point.s + point.len_s, 1)} s`;
  /** One point in words: lines of text, the first says where it stands and whose figure it is. */
  live.readout = point => {
    if (point.kind === "memory") {
      return [`${RB.fmt(point.s, 1)} s`, `video memory ${RB.gb(point.vram_mb)} (game)`,
              `RAM ${RB.gb(point.ram_mb)} (game)`, `video memory ${RB.gb(point.card_used_mb)} (all programs)`];
    }
    if (point.kind === "hitch") {
      return [`${RB.fmt(point.s + point.len_s, 1)} s`, `one frame of ${ms(point.ms)}, as the game reports it`,
              point.shaders ? "it waited for shaders" : ""].filter(Boolean);
    }
    if (point.kind === "stall") {
      return [`${RB.fmt(point.s + point.len_s, 1)} s`,
              `a draw waited ${ms(point.ms)} for a shader, as the game reports it`];
    }
    const own = point.source === "game";
    const lines = [`${span(point)}, ${own ? "as the game reports it" : "measured (preview)"}`];
    const fps = RB.num(point.fps) ? `${RB.fmt(point.fps, 1)} fps` : "";
    if (RB.num(point.n)) lines.push([RB.plural(point.n, "frame"), fps].filter(Boolean).join(", "));
    else if (fps) lines.push(fps);
    if (RB.num(point.max_ms)) lines.push(`longest ${ms(point.max_ms)}`);
    if (RB.num(point.p99_ms)) lines.push(`99th percentile ${ms(point.p99_ms)}`);
    if (RB.num(point.p95_ms)) lines.push(`95th percentile ${ms(point.p95_ms)}`);
    if (RB.num(point.p25_ms) && RB.num(point.p75_ms)) {
      lines.push(`middle half ${RB.fmt(point.p25_ms, 1)}-${ms(point.p75_ms)}`);
    }
    if (RB.num(point.p50_ms)) lines.push(`median ${ms(point.p50_ms)}`);
    else if (RB.num(point.mean_ms)) lines.push(`mean ${ms(point.mean_ms)}`);
    if (RB.num(point.min_ms)) lines.push(`shortest ${ms(point.min_ms)}`);
    // A measured second that holds a stutter is a filled box in the chart: the words say the same.
    if (!own && RB.num(point.stutters) && point.stutters > 0) {
      const lost = RB.num(point.stutter_lost_ms) && point.stutter_lost_ms > 0
        ? `, ${RB.fmt(point.stutter_lost_ms, 0)} ms lost` : "";
      lines.push(`${point.stutters} ${point.stutters === 1 ? "stutter" : "stutters"}${lost}`);
    }
    if (RB.num(point.being_made) && point.being_made > 0) {
      lines.push(`${point.being_made} ${point.being_made === 1 ? "shader" : "shaders"} being built`);
    }
    if (RB.num(point.never_shown) && point.never_shown > 0) {
      lines.push(`${point.never_shown} ${point.never_shown === 1 ? "frame" : "frames"} never reached the screen`);
    }
    return lines;
  };
  const WHAT = {hitch: "hitch the game reported", stall: "a draw waited for a shader", memory: "memory reading"};
  // Where a point stands in the table: a mark where its long frame ended, as its first cell says.
  const standsAt = point => point.kind === "hitch" || point.kind === "stall" ? point.s + point.len_s
    : Math.max(0, point.s);
  /** The table view of the chart: one row per point of the pass, [Seconds, What, Figures]. */
  live.rows = (state, pass) => state.points.filter(point => point.pass === pass)
    .sort((a, b) => standsAt(a) - standsAt(b) || a.seq - b.seq).map(point => {
      const lines = live.readout(point);
      const what = point.kind !== "stretch" ? WHAT[point.kind]
        : point.source === "game" ? "the game's report" : "measured second (preview)";
      return [lines[0].split(",")[0], what, lines.slice(1).join(", ")];
    });
  /** The pass the run will fly next: the first that is neither flown nor failed. */
  const nextPass = state => state.passes.find(pass => pass.phase !== "finished" && pass.phase !== "failed") || null;
  const NEXT_WORDS = {started: "the camera is being put at the zone's start",
                      teleport: "the camera is being put at the zone's start", "warm-up": "the wait before the flight"};
  const ENDED = {complete: "its measured figures are in Runs", failed: "the run failed",
                 aborted: "the run was stopped"};
  /** Where the run is, in a few words: the small line of the tile "Flying now", and the sentence of the card
      that stands in the view's place while no run of this window flies. busy: `busy` of GET /api/state. tasks:
      the kinds of the tasks that run in this window (a timed run and Play once hold the PC too, and this view
      does not follow them). run: the run of the event stream, whose `finished` says how it ended. */
  live.stateWords = (state, busy, tasks, run) => {
    const pass = state.pass;
    if (state.state === "flying" && pass) {
      return `${pass.name}, ${pass.measured ? "measured lap" : "warm lap: not measured"}`;
    }
    if (state.state === "between") {
      const next = nextPass(state);
      return !next ? "the last flight is over" : NEXT_WORDS[next.phase] || "in the world";
    }
    if (state.state === "starting") {
      const report = live.newest(state);
      if (!report || !RB.num(report.fps)) return "The game is starting.";
      const made = report.being_made;
      return `The game reports ${RB.fmt(report.fps, 1)} fps` + (made > 0
        ? `; ${made} ${made === 1 ? "shader is" : "shaders are"} being built.` : ".");
    }
    if (state.state === "ended") {
      // Until the run's end is told, its analysis is on its way. Then: where its figures are, or that none come.
      const status = run && run.finished ? run.finished.status : null;
      return !status ? "its measured figures come with the analysis" : ENDED[status] || "the run did not end";
    }
    if ((tasks || []).includes("timed")) return T.timedRun;
    if ((tasks || []).includes("play") || (busy && busy.play)) return T.playOnce;
    return busy && busy.pid ? T.otherProgram : T.noJob;
  };
  /** The line at a job's end: "The job is over: 3 of 3 runs flown."; when not every run flew to its end, how many
      are complete and what became of the others, as the Run tab counts them. job: RB.live.job. */
  live.overWords = job => {
    const done = job.done || [], of = (job.planned || []).length || done.length;
    const count = status => done.filter(run => run.status === status).length;
    const complete = count("complete"), failed = count("failed"), stopped = count("aborted");
    const runs = of === 1 ? "run" : "runs";
    if (complete === of) return `The job is over: ${of} of ${of} ${runs} flown.`;
    const other = done.length - complete - failed - stopped, left = Math.max(0, of - done.length);
    const rest = [failed ? `${failed} failed` : "", stopped ? `${stopped} stopped` : "",
                  other ? `${other} did not end` : "", left ? `${left} not flown` : ""].filter(Boolean);
    return `The job is over: ${complete} of ${of} ${runs} complete` + (rest.length ? `; ${rest.join(", ")}` : "") + ".";
  };
  /** The sentence of the chart's card. candles: measured frames are drawn. told: the run's end is told (the
      event stream has its `finished`): nothing is to come any more, so the half that promises the run's figures
      goes (a run that failed or was stopped gets none, and a complete run has them already). note: the engine's
      sentence about the frame file, or null. Without candles it stands here, where the candles would be explained,
      and is itself what says when the measured figures come: said once, and never as a fault of the run. */
  live.cardWords = (candles, told, note) => (candles ? T.withMeasured : T.gameOwn)
    + (told ? "" : " " + (candles ? T.withMeasuredNext : note || T.gameOwnNext));
  /** The engine's sentence about the frame file as a line under the chart: only beside candles, when the reading
      stopped during the run. Without candles the card's own sentence says it (cardWords). */
  live.noteUnder = (candles, note) => (candles && note) || null;
  /** The table's settings for "Show its runs": the job's runs and nothing that could hide one of them (the
      user's filters and search text go; the columns and the sorting stay). */
  live.jobTable = (table, job) => Object.assign({}, table,
    {rows: "runs", filters: [{key: "job", op: "is", value: job.id}], q: ""});
  /** The seven tiles: [{label, value, unit, note}]. run: the run of the event stream that the answer names
      ({index, of, runner, build_label, preset}), or null; its tile also carries `runner` and `name`, so that the
      runner stands there with its colour. The engine's figures as they came; nothing is worked out. */
  live.tiles = (state, run) => {
    const pass = state.pass, flying = state.state === "flying", ended = state.state === "ended";
    const row = pass ? state.passes.find(entry => entry.pass === pass.pass) : null;
    const report = live.newest(state);
    // Not when the flights are over: the game reports no more, and "reported 1301 s ago" would count on for ever.
    const ago = report && !ended && A.num(state.run_s)
      ? Math.max(0, Math.round(state.run_s - report.run_s - report.len_s)) : null;
    const agoWords = ago === null ? "" : `${unit(ago, "s")} ago`;
    const out = [];
    const build = run ? RB.buildText(run.runner, run.build_label || run.build || "") : "";
    out.push(!run ? {label: "Run", value: "-", unit: null, note: null}
      : {label: "Run", value: `${run.index} of ${run.of}`, unit: null, runner: run.runner, name: run.display_name,
         // "preset" and its letter stay together: the letter must not stand alone on the tile's second line.
         note: (build.includes(" (") ? build.slice(0, build.indexOf(" (")) : build) + `, preset${NB}${run.preset}`});
    const next = state.state === "between" ? nextPass(state) : null;
    out.push({label: ended ? "Flights over" : "Flying now", unit: null, note: live.stateWords(state, null, null, run),
              value: state.state === "starting" ? "Starting" : next ? `Zone ${next.zone} next`
                : pass && state.state !== "between" ? `Zone ${pass.zone}` : "-"});
    // The estimate can be over before the job is: "about 0 min" is never said of a job that goes on.
    const left = ended || !A.num(state.estimate_left_s) ? null : state.estimate_left_s > 0
      ? `about ${RB.hm(Math.max(60, state.estimate_left_s)).replace(/ /g, NB)} left in the job`
      : "the job takes longer than expected";
    out.push(flying && pass && A.num(pass.elapsed_s)
      ? {label: "In this pass", unit: "s", note: left,
         value: Math.round(pass.elapsed_s) + (A.num(pass.window_s) ? ` of ${Math.round(pass.window_s)}` : "")}
      : {label: "In this pass", value: "-", unit: null, note: left});
    const level = report ? levelOf(report) : null;
    out.push(!report ? {label: "The game's own frame rate", value: "-", unit: null, note: "no report yet"}
      : {label: "The game's own frame rate", value: A.fix(report.fps), unit: A.num(report.fps) ? "fps" : null,
         note: [A.num(level) ? unit(A.fix(level), "ms") + " a frame" : "", agoWords ? "reported " + agoWords : ""]
           .filter(Boolean).join(", ") || null});
    const made = report ? report.being_made : null;
    out.push({label: "Shaders being built", value: A.num(made) ? String(made) : "-", unit: null,
              note: !A.num(made) ? "no report yet" : made <= 0 ? "none in the game's last report"
                : "in the game's last report" + (agoWords ? ", " + agoWords : "")});
    out.push(!row ? {label: "Hitches in this pass", value: "-", unit: null, note: null}
      : {label: "Hitches in this pass", value: String(row.hitch_lines), unit: null,
         note: row.hitch_lines && A.num(row.hitch_longest_ms)
           ? `longest ${unit(A.fix(row.hitch_longest_ms, 0), "ms")}, as the game reports it` : "none reported"});
    if (!pass || !pass.measured) {
      out.push({label: "Video memory", value: "-", unit: null, note: "read in the measured lap only"});
    } else {
      const looks = state.points.filter(point => point.kind === "memory" && point.pass === pass.pass);
      const look = looks[looks.length - 1];
      const gb = mb => unit(A.fix(mb / 1024), "GB");
      const more = !look ? [] : [A.num(look.ram_mb) ? `RAM ${gb(look.ram_mb)}` : null,
                                 A.num(look.card_used_mb) ? `all programs' video memory ${gb(look.card_used_mb)}`
                                   : null].filter(Boolean);
      const known = look && A.num(look.vram_mb);
      out.push({label: "Video memory", value: known ? A.fix(look.vram_mb / 1024) : "-", unit: known ? "GB" : null,
                note: more.length ? more.join(" \u00b7 ") : "no reading yet"});
    }
    return out;
  };
  const FLYING = ["flight", "quarter", "half", "three_quarters"];
  /** Whether the run was stopped. Once its end is told, that says it ("aborted" is the record's word for a
      stopped run); until then, that a stop was asked for (by the user, or by rbench's own deadline or shutdown).
      run: the run of the event stream, or null. */
  live.stopped = run => !!run && (run.finished ? run.finished.status === "aborted" : !!run.stop);
  /** The rows of "Passes of this run": {pass, zone, lap, state, fps, shaders, hitches, longest, flying}. state is
      "to come", "flying", "flown", "failed" or "stopped" (the pass that was being flown when the run was
      stopped: it did not fail, and the tile beside it says "the run was stopped"); a pass that never flew before
      the run's flights were over is "not flown". A pass that has not flown has "-" in its four figures. run: the
      run of the event stream (it knows of a stop), or null. */
  live.passRows = (state, run) => state.passes.map(pass => {
    const over = state.state === "ended";
    const ended = live.stopped(run) ? "stopped" : "failed";
    const kind = pass.phase === "finished" ? "flown" : pass.phase === "failed" ? ended
      : over ? "not flown" : FLYING.includes(pass.phase) ? "flying" : "to come";
    const none = kind === "to come" || kind === "not flown";
    return {pass: pass.pass, zone: `${pass.zone} ${pass.name}`, lap: pass.measured ? "measured" : "warm lap",
            state: kind, flying: kind === "flying",
            fps: none ? "-" : A.fix(pass.game_fps),
            shaders: none || !A.num(pass.shader_reports) ? "-" : String(pass.shader_reports),
            hitches: none ? "-" : String(pass.hitch_lines),
            longest: none || !A.num(pass.hitch_longest_ms) ? "-" : A.fix(pass.hitch_longest_ms, 0)};
  });
  /** The marks of the lane above the plot, in the shape the shared lane draws: a hitch (H) and a draw that waited
      for a shader (W) where its long frame ended, with its length; the dotted lines at the quarters of the pass. */
  live.marksOf = (parts, window_s) => parts.marks.map(point => (
    {kind: point.kind, at_s: point.s + point.len_s, ms: point.ms}))
    .concat([0.25, 0.5, 0.75].map(share => ({kind: "checkpoint", at_s: window_s * share})));
  /** The words of one box of the lane: of one mark its letter and its length in ms ("H 140"); of marks that lie
      close together their number and the longest ("2 \u00b7 140"). Nothing on this chart can be pointed at, so the
      box says the length itself. */
  live.markWords = marks => {
    const several = marks.length > 1;
    const longest = Math.max(0, ...marks.map(mark => A.num(mark.ms) ? mark.ms : 0));
    return (several ? String(marks.length) : A.MARKS[marks[0].kind].letter)
      + (longest ? (several ? " \u00b7 " : " ") + Math.round(longest) : "");
  };
  /** What the view cost this run, in the engine's own counts: one or two sentences. */
  live.costWords = cost => {
    if (!cost || !A.num(cost.asked)) return "";
    const times = n => `${A.count(n)} ${n === 1 ? "time" : "times"}`;
    const frames = cost.frames;
    const asked = `This view asked rbench ${times(cost.asked)} in this run.`;
    if (!frames || !A.num(frames.looks)) return asked;
    // A file that never let rbench in was not read: the view says what it tried.
    if (!frames.opens && frames.failed_opens > 0) {
      return `${asked} It tried to read the frame file ${times(frames.failed_opens)} and could not open it.`;
    }
    return `${asked} It read the frame file ${times(frames.looks)}: ${unit(A.fix(frames.bytes / 1e6), "MB")} in `
      + `${unit(A.fix(frames.wall_ms), "ms")}.`;
  };

  // ------------------------------------------------------------------ the chart "This pass, live"

  /** The plot's height: what the window leaves under the banner and the tiles, within limits. */
  const plotHeight = () => Math.max(170, Math.min(300, window.innerHeight - 710));
  /** view: {pass, parts, now, color, measured, height, words}. pass: the answer's pass, or null before the first
      flight (the chart's place then says `words`). now: seconds into the pass while it flies, else null. A report
      of the game is ONE frame time for the seconds since its last report: a grey level line; the newest carries
      its value. A hitch the game reported is a thin grey line up from the level to its length, cut and marked at
      the scale's top. Measured stretches are candles in the runner's colour, under the grey lines. Returns
      the colour of the sign "longer than the scale" when one was drawn (the legend then explains it), else null. */
  function drawChart(host, view) {
    const D = A.draw;
    const {LEFT, RIGHT, LANE, AXIS, PANE_GAP} = D;
    const width = Math.max(320, Math.floor(host.clientWidth)) - LEFT - RIGHT;
    const height = view.height, pass = view.pass;
    const parts = view.parts, measured = view.measured && parts && parts.measured.length ? parts.candles : null;
    // The lower charts: the game's reports of shaders being built, and rbench's memory readings. Each is a strip
    // when it has something to show and one line of words when not (a pass that is not measured has no reading).
    const series = !pass ? {} : {game: parts.series.game, memory: parts.series.memory};
    if (pass && !pass.measured) series.memory = {known: false, text: T.warmMemory};
    else if (pass && !parts.memory.some(point => A.num(point.vram_mb))) {
      series.memory = {known: false, text: T.noReading};
    }
    const strips = {series, from_s: 0, to_s: 0, s: [], len_s: []};
    const frame = (label, lower) => {
      const total = LANE + 12 + height + AXIS + PANE_GAP + lower + 4;
      return s("svg", {viewBox: `0 0 ${width + LEFT + RIGHT} ${total}`, width: width + LEFT + RIGHT, height: total,
                       role: "img", "aria-label": label});
    };
    if (!pass) {
      const svg = frame(view.words, 2 * (PANE_GAP + 2));
      svg.append(D.text(LEFT + width / 2, LANE + 12 + height / 2, "middle", view.words));
      RB.fill(host, svg);
      return null;
    }
    const ends = parts.game.concat(parts.measured, parts.marks).map(point => point.s + point.len_s);
    const window_s = A.num(pass.window_s) && pass.window_s > 0 ? pass.window_s
      : Math.max(1, view.now || 0, ...ends);
    const x = A.xOf(0, window_s, width);
    strips.to_s = window_s;
    const svg = frame(view.now === null ? T.flown : T.flying,
                      D.paneHeight("shaders", strips) + D.paneHeight("memory", strips));
    const levels = parts.game.map(levelOf).filter(A.num);
    // With measured candles the scale is "Usual frames"' (an ordinary second's longest frame is inside it), widened
    // to hold the game's level lines.
    const scale = A.scaleLive(levels.concat(measured ? measured.p25_ms.filter(A.num) : []),
                              levels.concat(measured ? measured.p75_ms.filter(A.num) : []), height, measured);
    const plot = s("g", {transform: `translate(${LEFT} ${LANE + 12})`});
    const now = view.now === null ? null : Math.max(0, Math.min(window_s, view.now));
    if (now !== null) {
      plot.append(s("rect", {x: x(now), y: 0, width: width - x(now), height, class: "adv-band-tocome"}));
    }
    D.grid(plot, scale, width, height, "ms");
    D.marksLane(plot, live.marksOf(parts, window_s), x, width, height, {lengths: true});
    const level = [], stems = [], cut = [];
    for (const report of parts.game) {
      const x0 = x(Math.max(0, report.s)) + 3, x1 = x(Math.min(window_s, report.s + report.len_s)) - 3;
      if (A.num(levelOf(report)) && x1 > x0) {
        level.push(`M${x0.toFixed(1)} ${Math.round(scale.y(levelOf(report)))}H${x1.toFixed(1)}`);
      }
    }
    const newest = parts.game.filter(report => A.num(levelOf(report))).pop();
    // With measured candles the long frame is the candle's own thin line: no second line is laid over it.
    if (!measured) {
      for (const mark of parts.marks) {
        if (mark.kind !== "hitch" || !A.num(mark.ms)) continue;
        const at = mark.s + mark.len_s, cx = D.px(x(Math.min(window_s, at)));
        const report = parts.game.find(entry => at > entry.s && at <= entry.s + entry.len_s) || newest;
        const from = report ? Math.round(scale.y(levelOf(report))) : height;
        stems.push(`M${cx} ${from}V${Math.round(scale.y(mark.ms))}`);
        if (scale.cut(mark.ms)) cut.push(`M${cx - 4} 5L${cx} -1L${cx + 4} 5Z`);
      }
    } else {
      const inside = {};
      for (const key of Object.keys(measured)) inside[key] = measured[key].filter((_v, i) => measured.s[i] < window_s);
      // The scale is fitted to the boxes, so a shortest frame can lie under it: the thin lines end at the plot's edge.
      svg.append(s("defs", null,
                   s("clipPath", {id: "adv-live-clip"}, s("rect", {x: 0, y: -2, width, height: height + 2}))));
      const clipped = s("g", {"clip-path": "url(#adv-live-clip)"});
      D.candles(clipped, inside, x, scale, view.color);
      plot.append(clipped);
      if (inside.max_ms.some(v => A.num(v) && scale.cut(v))) cut.push("");
    }
    const crisp = {fill: "none", "shape-rendering": "crispEdges"};
    plot.append(s("path", {d: stems.join(""), stroke: RB.NEUTRAL, "stroke-width": 1, ...crisp}),
                s("path", {d: level.join(""), stroke: RB.NEUTRAL, "stroke-width": 2, ...crisp}),
                s("path", {d: cut.join(""), fill: RB.NEUTRAL}));
    // The newest report carries its value: under its line where hitch lines go up from it, above it where
    // measured candles lie under it.
    if (newest) {
      const y = Math.round(scale.y(levelOf(newest))), words = A.ms(levelOf(newest));
      const right = x(Math.min(window_s, newest.s + newest.len_s)) - 3;
      if (measured) {
        // Over candles the value stands in a box of its own ground, as the chart's value at the pointer does: a
        // candle's thin line behind bare figures would make them hard to read.
        const wide = Math.round(words.length * 6.2) + 10, top = y - 21 < 0 ? y + 5 : y - 21;
        plot.append(s("g", {class: "adv-level", transform: `translate(${Math.round(right - wide)} ${top})`},
          s("rect", {x: 0.5, y: 0.5, width: wide, height: 16, rx: 4}), D.text(wide / 2, 12, "middle", words)));
      } else {
        plot.append(D.text(right, y + (y > height - 18 ? -6 : 14), "end", words, "small adv-inplot"));
      }
    }
    if (now !== null) {
      const at = D.px(x(now)), right = x(now) > width - 70;
      plot.append(s("line", {x1: at, x2: at, y1: 0, y2: height, stroke: RB.NEUTRAL, "stroke-width": 1.5,
                             "stroke-dasharray": "6 4"}),
                  D.text(at + (right ? -6 : 6), 12, right ? "end" : "start", `now: ${Math.round(now)} s`, "small"));
    }
    D.timeAxis(plot, 0, window_s, width, height, false);
    const top = height + AXIS + PANE_GAP;
    D.lowerPane(plot, "shaders", strips, x, width, top, view.color);
    D.lowerPane(plot, "memory", strips, x, width, top + D.paneHeight("shaders", strips), view.color);
    svg.append(plot);
    RB.fill(host, svg);
    return !cut.length ? null : measured ? view.color : RB.NEUTRAL;
  }

  // ------------------------------------------------------------------ the view

  const BADGES = {flown: "good", flying: "busy", failed: "crit", stopped: "crit"};   // as a stopped run's badge
  const tileEl = tile => h("div", {class: "kpi"}, h("div", {class: "l"}, tile.label),
    h("div", {class: "v"}, tile.value, tile.unit ? h("span", {class: "u"}, tile.unit) : null),
    !tile.note ? null : h("div", {class: "muted small"},
      tile.runner ? [RB.rn(tile.runner, null, tile.name), " "] : null, tile.note));
  const number = text => h("td", {class: "num"}, text);
  const passRow = row => h("tr", {class: row.flying ? "sel" : null}, number(String(row.pass)), h("td", null, row.zone),
    h("td", null, row.lap), h("td", null, RB.badge(BADGES[row.state] || "todo", row.state)), number(row.fps),
    number(row.shaders), number(row.hitches), number(row.longest));
  const note = () => h("p", {class: "note hidden"});
  const say = (el, words) => {
    el.textContent = words || "";
    el.classList.toggle("hidden", !words);
  };

  A.panes.live = {
    title: "Live",
    mount(ctx, box) {
      const data = A.data;
      const state = live.fresh();
      const wanted = () => live.wanted(data.settings);
      let asking = false, queued = false, forced = false, timer = null, mode = null, drawn = false, tried = false;
      let chartWidth = 0, chartStale = false;

      // Built once; a draw fills what changes. Nothing is built again while a pass flies.
      const hands = h("div", {class: "banner"}, RB.icon("info", 16),
        h("div", {class: "t"}, T.hands, " ", h("span", {class: "muted"}, T.handsMore)));
      const idleWords = h("div", null, T.noJob);
      const openSwitch = RB.switchEl(T.openLive, !!(data.settings && data.settings.live
        && data.settings.live.open_on_start), on => data.set(settings => {
        settings.live = Object.assign({open_on_start: false, measured: false}, settings.live, {open_on_start: on});
      }));
      const idleCard = h("section", {class: "card mb12"},
        h("div", {class: "empty"}, idleWords, RB.button("Go to Run", () => RB.go("run"), "primary")),
        h("p", {class: "sub small adv-centre-text"}, T.liveWill), h("div", {class: "row adv-centre"}, openSwitch));
      const over = RB.slot(), tiles = h("div", {class: "adv-tiles"});
      const host = h("div", {class: "adv-plot"}), sub = h("span", null, live.cardWords(false, false));
      const legend = RB.slot(), tableBox = h("div", {class: "table-wrap tall"});
      const frameNote = note(), droppedNote = note(), costNote = note();
      // The sign at the plot's top for a frame longer than the scale: explained only while one is drawn.
      const cutKey = h("span", {class: "hidden"},
        h("span", {class: "adv-uparrow", "aria-hidden": "true"}, "\u25b2"), T.cut);
      const marksLegend = h("div", {class: "adv-marks"}, h("span", {class: "muted"}, "Marks:"),
        T.marks.map(([letter, name]) => h("span", null,
          h("span", {class: "adv-letter mark", "aria-hidden": "true"}, letter), name)), cutKey);
      // The table view: the dense table of the page's other table views. Its last column is a sentence of figures
      // and may break; the two before it stay on one line. Its box stays (and with it how far it was scrolled); a
      // draw puts a new table into it.
      const table = rows => {
        const el = RB.charts.table(["Seconds", "What", "Figures"], rows);
        el.classList.add("adv-table");
        for (const row of el.tBodies[0].rows) row.cells[2].classList.add("adv-wrap");
        return el;
      };
      RB.fill(tableBox, table([]));
      const chartCard = RB.charts.card(T.title, sub,
        h("div", null, host, marksLegend, frameNote, droppedNote, costNote), tableBox, legend);
      const chartTitle = chartCard.querySelector("h2");
      const passesBody = h("tbody");
      const head = (words, cls) => h("th", cls ? {class: cls} : null, words);
      const passesCard = h("section", {class: "card"},
        h("div", {class: "card-h"}, h("div", null, h("h2", null, "Passes of this run"),
                                      h("div", {class: "sub small"}, T.passesSub))),
        h("div", {class: "table-wrap"}, h("table", {class: "adv-table"},
          h("thead", null, h("tr", null, head("Pass", "num"), head("Zone"), head("Lap"), head("State"),
                             head("Game's own fps", "num"), head("Reports with shaders", "num"),
                             head("Hitches", "num"), head("Longest hitch (ms)", "num"))), passesBody)));
      const flight = h("div", {class: "adv-live"}, chartCard, passesCard);

      // While a job runs the view is the run's, also in the moments before the engine has anything to say of it
      // (rbench is still getting the run ready, the first one or the next one after a run that ended): the game
      // is starting then, and the view says so, as the app's own pill does.
      const early = () => live.ahead(state, RB.live.job);
      const shown = () => early() ? Object.assign(live.fresh(), {state: "starting", frames: state.frames}) : state;
      // The run of the event stream that the answer names: its place in the job, its runner, its build.
      const runOf = () => {
        const job = RB.live.job;
        if (!job) return null;
        if (early()) return job.current || null;
        if (!state.run) return null;
        return (job.runs && job.runs.get(state.run)) || (job.current && job.current.id === state.run ? job.current
          : null);
      };
      /** A chart is drawn for the width it has. While it is not in sight (the table view is shown) it has none:
          it is drawn when it is seen again. */
      const chart = () => {
        chartStale = !host.clientWidth;
        if (chartStale) return;
        chartWidth = host.clientWidth;
        const now = shown(), pass = now.pass, run = runOf();
        const cut = drawChart(host, {pass, parts: pass ? live.ofPass(now, pass.pass) : null, height: plotHeight(),
                                     words: T.waiting, color: run ? RB.colorOf(run.runner) : RB.NEUTRAL,
                                     measured: wanted(), now: pass && now.state === "flying"
                                       && A.num(pass.elapsed_s) ? pass.elapsed_s : null});
        cutKey.classList.toggle("hidden", !cut);
        if (cut) cutKey.firstChild.style.color = cut;
      };
      /** The end of a job: its last run stays on screen, under one line and one button. */
      const overLine = () => {
        const job = RB.live.job;
        if (state.state !== "ended" || !job || job.status === "running" || (state.job && job.id !== state.job)) {
          return null;
        }
        return h("div", {class: "banner adv-over-line"}, h("div", {class: "t"}, live.overWords(job)),
          RB.button("Show its runs", () => {
            data.set(settings => { settings.table = live.jobTable(settings.table, job); });
            RB.go("advanced");
          }, "small"));
      };
      // Another rbench program, a timed run or Play once may begin or end while this card is shown: its sentence
      // follows the app's own look at the state and at its tasks (no request of this view's).
      const idle = () => {
        idleWords.textContent = live.stateWords(state, RB.data.app && RB.data.app.busy,
                                                RB.tasksRunning().map(task => task.kind));
      };
      ctx.every(5000, () => { if (mode === "idle") idle(); });
      const draw = () => {
        if (!ctx.alive) return;
        const next = state.state === "idle" && !early() ? "idle" : "run";
        if (next !== mode) {
          mode = next;
          ctx.set(...(mode === "idle" ? [idleCard, hands] : [hands, over, tiles, flight]));
        }
        if (mode === "idle") return idle();
        const now = shown();
        RB.fill(over, overLine());
        RB.fill(tiles, live.tiles(now, runOf()).map(tileEl));
        chart();
        // Once the flights are over nothing here is live any more: the card says what it shows.
        chartTitle.textContent = now.state === "ended" ? T.flown : T.title;
        const candles = live.candles(now, wanted());
        const run = runOf();
        sub.textContent = live.cardWords(candles, now.state === "ended" && !!run && !!run.finished, now.frames.note);
        const game = {name: T.gameKey, color: RB.NEUTRAL, line: "solid"};
        RB.fill(legend, RB.charts.legend(candles
          ? [{name: T.measuredKey, color: run ? RB.colorOf(run.runner) : RB.NEUTRAL}, game] : [game]));
        RB.fill(tableBox, table(now.pass ? live.rows(now, now.pass.pass) : []));
        RB.fill(passesBody, live.passRows(now, run).map(passRow));
        say(frameNote, live.noteUnder(candles, now.frames.note));
        say(droppedNote, now.dropped > 0 ? T.dropped : null);
        say(costNote, live.costWords(now.cost));
      };

      const failed = error => {
        if (mode === null && ctx.alive) ctx.set(RB.errorBox(error, "The live view could not be shown"));
      };
      /** One request at a time; none while the window is hidden. force: draw also when the answer brought nothing
          (the job's end is told by the event stream, not by the answer). */
      const ask = async force => {
        if (force) forced = true;
        if (!ctx.alive) return;
        if (asking) { queued = true; return; }
        // A window nobody sees asks nothing (but for the first answer, which fills the view); it asks when it is
        // seen again.
        if (mode !== null && document.visibilityState !== "visible") return;
        // Nor does a page that cannot reach rbench ask again and again (but for the question that opens the
        // view): the event stream's own tries are all that asks then, and its return brings the view back.
        if (tried && RB.reconnecting()) return;
        tried = true;
        clearTimeout(timer);
        asking = true;
        let answer = null;
        try {
          answer = await RB.api.get(`/api/advanced/live?${live.query(state.after, data.settings)}`);
        } catch (error) {
          failed(error);
        }
        asking = false;
        if (!ctx.alive) return;
        if (answer) {
          try {
            const done = live.take(state, answer);
            if (done.changed || forced || !drawn) draw();
            drawn = true;
          } catch (error) {
            console.error(error);                         // a fault of the drawing must not end the asking
            if (!drawn) throw error;                      // ... but the first one is shown in the view's place
          }
          forced = false;
        }
        if (queued) { queued = false; ask(); return; }
        const wait = live.askIn(answer, document.visibilityState === "visible", RB.jobRunning());
        if (wait !== null) timer = setTimeout(() => { if (ctx.alive) ask(); }, wait);
      };
      ctx.offs.push(() => clearTimeout(timer));
      // The app's own events tell when the job moves on: the view asks at once then, and draws what the events say
      // also when the answer brought nothing. runner_started: the game of a run was started, from then on the
      // engine has that run to tell of. A timed run and Play once are tasks: the idle card's sentence follows.
      // "reconnected" is the page's own: rbench answers again after a break, and the view asks as before it.
      const TELLS = ["job_started", "run_created", "runner_started", "run_finished", "job_finished"];
      const TASKS = ["task_started", "task_finished"];
      ctx.on(batch => {
        if (batch.some(ev => TELLS.includes(ev.type))) ask(true);
        else if (batch.some(ev => ev.type === "reconnected")) ask();
        else if (mode === "idle" && batch.some(ev => TASKS.includes(ev.type))) idle();
      });
      const seen = () => { if (document.visibilityState === "visible") ask(); };
      document.addEventListener("visibilitychange", seen);
      ctx.offs.push(() => document.removeEventListener("visibilitychange", seen));
      // Another width, another drawing; and a chart that was out of sight is drawn when it is seen again. Not inside
      // the observer's own call: the drawing changes the box's height, and a size changed there is reported by the
      // browser as an error of the page.
      let sizing = 0;
      const sized = new ResizeObserver(() => {
        cancelAnimationFrame(sizing);
        sizing = requestAnimationFrame(() => {
          const wide = host.clientWidth;
          if (ctx.alive && mode === "run" && wide && (chartStale || wide !== chartWidth)) chart();
        });
      });
      sized.observe(host);
      ctx.offs.push(() => { cancelAnimationFrame(sizing); sized.disconnect(); });
      ctx.offs.push(data.on(what => {
        if (what !== "settings") return;
        openSwitch.setChecked(!!(data.settings.live && data.settings.live.open_on_start));
        if (mode !== null) draw();
      }));
      return ask();
    },
  };
})();
