// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// What the parts of the Advanced screen share besides drawing (RB.adv.data): the screen's questions to rbench's
// engine, each with its path written out; the screen's own settings and their saving; the choice of the moment
// (which run and zone, one run or several, the runs on the chart); and the notice of a change, which is the one
// way the parts talk to each other. A part reads this object and changes it only through its functions.
"use strict";
(function () {
  const RB = window.RB;
  const A = RB.adv;
  const enc = RB.enc;

  const SCHEMA = "rbench-advanced-page-1";
  const SAVE_AFTER_MS = 500;            // one save for a burst of changes
  const ROWS_EVERY_MS = 1000;           // while the engine still reads the runs folder: ask the rows again
  const ROWS_EVERY_BUSY_MS = 5000;      // ... and beside a job, where the engine reads a little at a time
  const MARKS_KEPT = 12;                // time frames whose marks are kept (a run of six zones with a warm lap)
  const ROWS_EVENTS = ["run_finished", "job_finished", "task_finished"];
  const TOAST_MS = 10000;               // how long the words of a refused save stay on screen
  const firstBase = () => ({kind: "build_before"});
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  // What the screen says while the base of the settings cannot be used.
  const BASE_GONE = {
    run: "The run that is the base is no longer there. Every change is shown against the build before until you "
      + "choose another base.",
    build: "The build that is the base has no valid flight. Every change is shown against the build before until "
      + "you choose another base.",
  };

  // settings: the document in use (null until page() has answered). sel: {run, zone} or null; a zone of null
  // means the chart shows the zone it showed last if the run flew it, else the run's first. mode: "one" or
  // "several". onChart: up to four run ids; chartBase: one of them. baseOff: the base of the settings that the
  // engine refused (its run is gone, its build has no valid flight), or null. None of the five is kept in the
  // settings.
  const data = A.data = {settings: null, sel: null, mode: "one", onChart: [], chartBase: null, baseOff: null};

  // ---------- the notice of a change ----------
  const listeners = new Set();
  function notify(what) {
    for (const fn of [...listeners]) {
      try { fn(what); } catch (error) { console.error(error); }
    }
  }
  /** fn(what) after a change; what is one of "sel", "mode", "chart", "base", "watch", "settings", "rows" (the
      runs folder changed, or the engine has read more of it). Returns off(): a part pushes it onto ctx.offs. */
  data.on = fn => {
    hear();
    listeners.add(fn);
    return () => listeners.delete(fn);
  };

  // ---------- the questions ----------
  let columnsAsked = null;
  /** The engine's columns, groups, conditions, limits and sentences. Asked once and kept. */
  data.columns = () => {
    if (!columnsAsked) {
      columnsAsked = RB.api.get("/api/advanced/columns").catch(error => { columnsAsked = null; throw error; });
    }
    return columnsAsked;
  };

  let fresh = false, rowsTimer = null, rowsHeld = false;
  // The runs whose frames the page knows as read: by a row of the table, or by a chart that got their frames.
  const framesKnown = new Set();
  /** A chart got the frames of these runs. Of a run that the page did not know as read, the engine may have read
      the frame file just now: the parts that show rows ask again (notice "rows"), so that the table's "Read the
      frames of N runs" counts what is still to read without the user doing anything. Once for a run. */
  function gotFrames(runs) {
    const news = runs.filter(run => !framesKnown.has(run));
    for (const run of news) framesKnown.add(run);
    if (news.length) notify("rows");
  }
  /** The screen was shown: the next table question tells the engine to look at the runs folder now. A base that
      was refused is tried again (its run folder may be back). */
  data.shown = () => {
    fresh = true;
    data.baseOff = null;
  };
  /** The rows of the table. While the answer says that the engine still reads the runs folder, the notice "rows"
      comes after a second (after five beside a job): every part that shows rows then asks again. A question
      whose base the engine refuses as not there (its run folder was deleted, its build has no valid flight) is
      asked again against the first base: the rows are listed, and data.baseProblem() says why (notice "base"). */
  data.table = async request => {
    const body = Object.assign({}, request);
    const first = fresh;
    if (first) { body.fresh = true; fresh = false; }
    let answer;
    try {
      answer = await RB.api.post("/api/advanced/table", body);
    } catch (error) {
      if (first) fresh = true;
      const base = body.base;
      if (!error || error.status !== 404 || !base || !["run", "build"].includes(base.kind)) throw error;
      if (data.settings && same(base, data.settings.base) && !(data.baseOff && same(data.baseOff, base))) {
        data.baseOff = JSON.parse(JSON.stringify(base));
        notify("base");
      }
      return data.table(Object.assign({}, request, {base: firstBase()}));
    }
    for (const row of (answer && answer.data) || []) {
      if (row.frames_state === "ready") framesKnown.add(row.run); else framesKnown.delete(row.run);
    }
    const building = !!(answer && answer.index && answer.index.building);
    if (!building) {
      clearTimeout(rowsTimer);
      rowsTimer = null;
    } else if (rowsTimer === null) {                     // one timer, however many parts asked
      rowsTimer = setTimeout(() => {
        rowsTimer = null;
        // A page that cannot reach rbench asks nothing on its own: the rows are asked again when it can (hear()).
        rowsHeld = RB.reconnecting();
        if (!rowsHeld) notify("rows");
      }, RB.jobRunning() ? ROWS_EVERY_BUSY_MS : ROWS_EVERY_MS);
    }
    return answer;
  };
  /** Read the frames of these runs (of every run whose frames were never read, without a list): a task. */
  data.read = runs => RB.api.post("/api/advanced/read", runs ? {runs} : {});
  /** One run for the chart: its passes, whether its frames can be shown, the steps of its start. */
  data.run = id => RB.api.get(`/api/advanced/runs/${enc(id)}`);

  /** scope: {pass: n} or {whole: true}. win: {from, to, step} in seconds; a key that is left out is not sent. */
  function queryOf(scope, win, names) {
    const query = new URLSearchParams();
    if (scope && scope.whole) query.set("whole", "1");
    else if (scope && A.num(scope.pass)) query.set("pass", String(scope.pass));
    for (const name of names) if (win && A.num(win[name])) query.set(name, String(win[name]));
    return query.toString();
  }
  /** The stretches of a window, at the step the page chose. */
  data.candles = async (id, scope, win) => {
    const query = queryOf(scope, win, ["from", "to", "step"]);
    const answer = await RB.api.get(`/api/advanced/runs/${enc(id)}/candles?${query}`);
    gotFrames([id]);
    return answer;
  };
  /** Every frame of a small window. */
  data.frames = (id, scope, win) => {
    const query = queryOf(scope, win, ["from", "to"]);
    return RB.api.get(`/api/advanced/runs/${enc(id)}/frames?${query}`);
  };

  const marksKept = new Map();
  /** The marks and the lower charts' series. Asked once for a run's whole time frame and kept; the page cuts them
      to its window itself. Only when the engine left marks out of the whole (left_out above 0) is the window
      asked: the answer always covers at least `win`. */
  data.marks = async (id, scope, win) => {
    const key = id + " " + queryOf(scope, null, []);
    if (!marksKept.has(key)) {
      const query = queryOf(scope, null, []);
      const asked = RB.api.get(`/api/advanced/runs/${enc(id)}/marks?${query}`);
      marksKept.set(key, asked);
      asked.catch(() => marksKept.delete(key));
      while (marksKept.size > MARKS_KEPT) marksKept.delete(marksKept.keys().next().value);
    }
    const whole = await marksKept.get(key);
    if (!win || !(whole.left_out > 0)) return whole;
    const query = queryOf(scope, win, ["from", "to"]);
    return RB.api.get(`/api/advanced/runs/${enc(id)}/marks?${query}`);
  };
  /** Up to four runs of one zone on one time axis, and the difference of each to the base run. */
  data.overlay = async request => {
    const answer = await RB.api.post("/api/advanced/overlay", request);
    gotFrames((request && request.runs) || []);
    return answer;
  };

  let pageAsked = null;
  /** The screen's settings as rbench keeps them: {settings, problem, saved}. Asked once in an app session;
      `settings` is the document in use from then on, with every change made since. */
  data.page = () => {
    if (!pageAsked) {
      hear();
      pageAsked = RB.api.get("/api/advanced/page").then(answer => {
        data.settings = answer.settings;
        return answer;
      }, error => { pageAsked = null; throw error; });
    }
    return pageAsked;
  };

  let liveAsked = null;
  // The engine's states of measured frames in which a run shows none: no reader, a real run (its recorder keeps
  // the frame file for itself while it writes), a fake-mode run whose frame file is written at its end.
  const NO_MEASURED = ["absent", "locked", "practice"];
  /** Whether a run of this rbench can show measured frames while it flies (the dialog offers its switch only
      then): today that is fake mode with a frame file that grows, never a real run. Asked once in an app session,
      with a number no live point has, so that the answer brings no point. */
  data.liveOffered = () => {
    if (!liveAsked) {
      liveAsked = RB.api.get("/api/advanced/live?after=2147483647&measured=0")
        .then(answer => !!(answer && answer.frames && !NO_MEASURED.includes(answer.frames.state)),
              () => { liveAsked = null; return false; });
    }
    return liveAsked;
  };

  // ---------- the settings: changed here, saved half a second after the last change ----------
  let saveTimer = null, unsaved = false, saving = false, held = false, refused = null;
  let told = null, toldTimer = null;    // the words of a refused save that are on screen
  /** Nothing is written while a measured pass flies: the change stays in the page (held) and goes out when the
      game has been stopped (hear() below sees that). */
  function save() {
    saveTimer = null;
    if (!unsaved || saving) return;
    held = A.measuredFlying(RB.live.job);
    if (held) return;
    unsaved = false;
    saving = true;
    RB.api.put("/api/advanced/page", data.settings).then(() => {
      refused = told = null;
      if (pageAsked) pageAsked.then(kept => { kept.problem = null; kept.saved = true; });
    }, error => {
      unsaved = true;                                  // the next change tries again; nothing else does
      const words = RB.errorText(error);
      // Said once while its words are on screen, and again for a later change that is refused too: who goes on
      // changing the page must not take it for kept.
      if (words !== told) {
        RB.toast("crit", "The settings of this page were not saved: " + words, TOAST_MS);
        told = words;
        clearTimeout(toldTimer);
        toldTimer = setTimeout(() => { told = null; }, TOAST_MS);
      }
      refused = words;
    }).then(() => {
      saving = false;
      if (unsaved && saveTimer === null && refused === null && !held) saveTimer = setTimeout(save, SAVE_AFTER_MS);
    });
  }
  /** change(settings) changes the document in use. Notice "settings", and "base" or "watch" when that changed. */
  data.set = change => {
    if (!data.settings) return;
    hear();
    const before = [JSON.stringify(data.settings.base), JSON.stringify(data.settings.watch)];
    change(data.settings);
    unsaved = true;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, SAVE_AFTER_MS);
    notify("settings");
    if (JSON.stringify(data.settings.base) !== before[0]) {
      data.baseOff = null;                             // another base: the refusal of the one before is past
      notify("base");
    }
    if (JSON.stringify(data.settings.watch) !== before[1]) notify("watch");
  };
  /** The settings as they were at first. The engine holds them: a document of the schema alone gets every default. */
  data.reset = async () => {
    clearTimeout(saveTimer);
    saveTimer = null;
    unsaved = held = false;
    const answer = await RB.api.put("/api/advanced/page", {schema: SCHEMA});
    data.settings = answer.settings;
    refused = told = null;
    data.baseOff = null;
    if (pageAsked) pageAsked.then(kept => Object.assign(kept, answer));
    for (const what of ["settings", "base", "watch"]) notify(what);
    return answer;
  };
  /** What every change on the screen is worked out against: the settings' base, at first the build before; the
      build before also while the settings' base cannot be used. */
  data.base = () => {
    const kept = (data.settings && data.settings.base) || firstBase();
    return data.baseOff && same(data.baseOff, kept) ? firstBase() : kept;
  };
  /** The sentence while the settings' base cannot be used (the settings keep it: a run folder may come back, and
      the user chooses what takes its place); null when it can. */
  data.baseProblem = () => {
    const off = data.baseOff;
    return off && data.settings && same(off, data.settings.base) ? BASE_GONE[off.kind] : null;
  };
  /** The layout that is kept as two panes that are open or not: "all", "chart" (the table is closed) or "table". */
  data.layout = () => {
    const panes = (data.settings && data.settings.layout && data.settings.layout.panes) || [];
    const open = id => !panes.some(pane => pane.id === id && pane.open === false);
    return open("chart") && !open("table") ? "chart" : open("table") && !open("chart") ? "table" : "all";
  };
  data.setLayout = layout => data.set(settings => {
    settings.layout = {panes: [{id: "chart", size: null, open: layout !== "table"},
                               {id: "table", size: null, open: layout !== "chart"}]};
  });

  // ---------- the choice of the moment ----------
  /** Show this run (and this zone of it) in the chart of one run: a new selection also brings "One run" back when
      several runs were shown, whichever part selected it. The address follows, without a new entry in the history
      and without drawing the screen again. The selection that is already made changes nothing. */
  data.select = (run, zone) => {
    const next = {run, zone: A.num(zone) ? Number(zone) : null};
    if (data.sel && data.sel.run === next.run && data.sel.zone === next.zone) return;
    data.sel = next;
    RB.setHash("advanced", "runs", next.run, next.zone);
    notify("sel");
    data.setMode("one");
  };
  /** No run is selected any more (the selected one is gone): the address is the screen's own again. */
  data.unselect = () => {
    if (!data.sel) return;
    data.sel = null;
    RB.setHash("advanced");
    notify("sel");
  };
  data.setMode = mode => {
    const next = mode === "several" ? "several" : "one";
    if (next === data.mode) return;
    data.mode = next;
    notify("mode");
  };
  /** Put a run on the chart of several runs and show that chart. False when four are on it already. */
  data.addToChart = run => {
    if (!data.onChart.includes(run)) {
      if (data.onChart.length >= A.MAX_ON_CHART) return false;
      data.onChart.push(run);
      if (!data.onChart.includes(data.chartBase)) data.chartBase = data.onChart[0];
      notify("chart");
    }
    data.setMode("several");
    return true;
  };
  data.takeOff = run => {
    const at = data.onChart.indexOf(run);
    if (at < 0) return;
    data.onChart.splice(at, 1);
    if (data.chartBase === run) data.chartBase = data.onChart.length ? data.onChart[0] : null;
    notify("chart");
  };
  data.setChartBase = run => {
    if (!data.onChart.includes(run) || data.chartBase === run) return;
    data.chartBase = run;
    notify("chart");
  };
  /** The control "One run / Several runs" for a chart card's head; null when only one of the two charts is there. */
  data.modeSwitch = () => A.panes.frames && A.panes.over
    ? RB.seg("Runs in the chart", [["one", "One run"], ["several", "Several runs"]], data.mode, data.setMode) : null;

  // ---------- what the app's events mean here ----------
  let hearing = false;
  /** Listens to the app's events from the first use on, for as long as the app is open: a save that was held
      back must go out when the measured pass is over, also when another tab is shown by then. */
  function hear() {
    if (hearing) return;
    hearing = true;
    RB.subscribe(batch => {
      if (held && !A.measuredFlying(RB.live.job)) save();
      if (batch.some(ev => ROWS_EVENTS.includes(ev.type))) {
        marksKept.clear();                             // a run that flew, or a log read after the job: ask anew
        rowsHeld = false;
        notify("rows");
      } else if (rowsHeld && batch.some(ev => ev.type === "reconnected")) {
        rowsHeld = false;                              // rbench answers again: the rows that were held back
        notify("rows");
      }
    });
  }
})();
