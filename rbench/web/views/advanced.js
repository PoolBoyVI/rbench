// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Advanced: every run and every zone in one table, each flight frame by frame, runs laid over each other, and what
// is known while a run flies. This file is the screen itself: the page head, the board with its three places, the
// dialog "Page settings" and the mounting of the parts. A part (a card, or the Live view) is a file of its own that
// registers on RB.adv.panes; what is not registered is not shown, and nothing here names a part's inside.
// The page asks and draws: every figure, the filtering and the sorting are the engine's.
"use strict";
(function () {
  const RB = window.RB;
  const {h} = RB;
  const A = RB.adv, data = A.data;

  // The sentences of the screen's own (the parts have theirs).
  const T = {
    sub: "Every run and every zone in one table, each flight frame by frame, and runs laid over each other. "
      + "Select a row of the table below to see its frames.",
    subLive: "What is known while a run flies. Nothing here needs a click.",
    noRuns: "No runs yet. This page lists every run with all its figures, draws each flight frame by frame and "
      + "lays runs over each other.",
    base: "The base is what every change on this page is worked out against.",
    baseFirst: "Use the build before",
    settings: "These settings belong to the Advanced tab alone. rbench keeps them in its data folder, in the file "
      + "advanced-page.json.",
    colours: "A change always has its sign and its figure too: a triangle that points up is faster, one that "
      + "points down is slower, two level bars are about the same. A hollow sign marks two that Compare would not "
      + "rank together.",
    openLive: "Open the live view when a job starts",
    openLiveSub: "Then no click is needed after Start: rbench shows this tab's live view by itself.",
    measured: "Measured frames while a run flies",
    measuredSub: "Fake mode only. With this on, the Live view also shows measured frames while a run flies: "
      + "rbench reads the newest part of the frame file about once a second. The table's column "
      + "\u201cFrame file read during the run\u201d shows which runs were flown with it.",
    // Said always, on or off: the switch is offered in fake mode alone, and this is why.
    measuredWhen: "A real run cannot show them: the frame file cannot be read while the recorder writes it, so "
      + "its measured frames come when the run ends.",
    reset: "Your filter sets, watched runs, columns and layout go back to how they were at first.",
    resetAsk: "Your filter sets and your watched runs are deleted.",
    resetHeld: "A measured lap is being flown: rbench writes nothing until it is over.",
  };
  const BASE_AFTER_MS = 200;            // the select "Base" follows a selection that rests (rows by keyboard)
  const FIRST_ROWS = 30;                // the newest runs looked at for the run the chart shows first

  // ------------------------------------------------------------------ a part's own context

  /** What a part gets as ctx: the screen's own context in small. Its listeners and timers end when its place is
      given to another part (One run / Several runs, a layout that hides it) or the screen is left. */
  function paneCtx(ctx, box) {
    const own = {route: ctx.route, main: ctx.main, alive: true, offs: []};
    own.on = fn => {
      const off = RB.subscribe(batch => { if (own.alive) fn(batch); });
      own.offs.push(off);
      return off;
    };
    own.every = (ms, fn) => {
      const id = setInterval(() => { if (own.alive) fn(); }, ms);
      own.offs.push(() => clearInterval(id));
    };
    own.later = (ms, fn) => {
      const id = setTimeout(() => { if (own.alive) fn(); }, ms);
      own.offs.push(() => clearTimeout(id));
    };
    own.set = (...kids) => { if (own.alive) RB.fill(box, kids); };          // a part draws into its box only
    own.close = () => { own.alive = false; for (const off of own.offs.splice(0)) off(); };
    return own;
  }

  /** The places of the screen, each holding one part at a time. show(place, box, id, ...more) mounts the part
      `id` into `box` (null: none); a part that is there already stays as it is. A part's mount may be async: after
      an await it looks at ctx.alive before it draws, as every screen does. */
  function places(ctx) {
    const held = {};
    const leave = place => {
      if (!held[place]) return;
      held[place].ctx.close();
      RB.fill(held[place].box);
      delete held[place];
    };
    ctx.offs.push(() => { for (const place of Object.keys(held)) leave(place); });
    return {
      show(place, box, id, ...more) {
        if (held[place] && held[place].id === id && held[place].box === box) return;
        leave(place);
        const pane = id ? A.panes[id] : null;
        if (!pane || !ctx.alive) return;
        const own = paneCtx(ctx, box);
        held[place] = {id, box, ctx: own};
        RB.fill(box, h("section", {class: "card"}, h("h2", null, pane.title), RB.loading()));
        const failed = error => {
          console.error(error);
          own.set(RB.errorBox(error, `"${pane.title}" could not be shown`));
        };
        try { Promise.resolve(pane.mount(own, box, ...more)).catch(failed); } catch (error) { failed(error); }
      },
      leave,
    };
  }

  // ------------------------------------------------------------------ the head of the page

  /** "Show: Runs | Live". While a job flies the Live button says so, with the app's busy dot before the words. */
  function showControl(ctx, view) {
    const live = h("button", {type: "button", "aria-pressed": view === "live" ? "true" : "false",
                              onclick: () => { if (view !== "live") RB.go("advanced", "live"); }});
    const words = () => RB.fill(live, RB.jobRunning() && !RB.outOfTouch()
      ? [h("span", {class: "dot busy", "aria-hidden": "true"}), " Live: a run is flying"] : "Live");
    words();
    const TELLS = ["job_started", "job_finished", "trouble", "reconnected"];
    ctx.on(batch => { if (batch.some(ev => TELLS.includes(ev.type))) words(); });
    return h("div", {class: "seg", role: "group", "aria-label": "Show"},
      h("button", {type: "button", "aria-pressed": view === "runs" ? "true" : "false",
                   onclick: () => { if (view !== "runs") RB.go("advanced"); }}, "Runs"), live);
  }

  /** The select "Base": the build before, the run before, a run or a build. The names of a chosen run or build,
      and of the selected run, come with a small table answer; until it is there the two fixed entries stand. */
  function baseControl(ctx) {
    const select = h("select", {"aria-label": "Base"});
    let choices = null, asked = 0;
    const fill = (understood, selected) => {
      // While the settings' base cannot be used, the select shows what the rows are set against instead.
      choices = A.baseChoices(data.baseProblem() ? null : data.settings.base, understood, selected);
      RB.fill(select, choices.options.map(([value, words]) =>
        h("option", {value, title: RB.utc(choices.bases[value].id)}, words)));
      select.value = choices.value;
    };
    const ask = async () => {
      const mine = ++asked, base = data.base(), sel = data.sel;
      const runs = sel ? [sel.run] : base.kind === "run" ? [base.id] : null;
      if (!runs && base.kind !== "build") return fill(null, null);     // nothing to name: no question
      let answer = null;
      try {
        answer = await data.table({rows: "runs", columns: ["runner", "build", "build_label", "created_utc"],
                                   runs, limit: 1, base});
      } catch (_error) { /* a base that is no longer there: its id stands in the select, the table says why */ }
      if (!ctx.alive || mine !== asked) return;
      const row = answer && sel ? (answer.data || []).find(entry => entry.run === sel.run) : null;
      const cells = row ? row.cells : null;
      fill(answer ? answer.base : null, cells ? {run: sel.run, runner: cells[0], build: cells[1],
                                                 build_label: cells[2], created_utc: cells[3]} : null);
    };
    select.addEventListener("change", () => {
      const next = choices.bases[select.value];
      if (next) data.set(settings => { settings.base = next; });
    });
    fill(null, null);
    ask();
    let timer = null;
    ctx.offs.push(() => clearTimeout(timer));
    ctx.offs.push(data.on(what => {
      if (what !== "sel" && what !== "base") return;
      if (what === "base") fill(null, null);                       // the choice shows at once, its name follows
      clearTimeout(timer);
      timer = setTimeout(() => { if (ctx.alive) ask(); }, BASE_AFTER_MS);
    }));
    return h("label", {class: "adv-field", title: T.base}, h("span", null, "Base"), select);
  }

  function layoutControl(ctx) {
    const options = [["all", "All"], ["chart", "Chart"], ["table", "Table"]];
    const seg = RB.seg("Layout", options, data.layout(), data.setLayout);
    // The layout also changes without a click here ("Reset this page"): the control follows the settings.
    ctx.offs.push(data.on(what => {
      if (what !== "settings") return;
      const layout = data.layout();
      [...seg.children].forEach((button, i) => button.setAttribute("aria-pressed", String(options[i][0] === layout)));
    }));
    return h("span", {class: "adv-field"}, h("span", {class: "adv-lab"}, "Layout"), seg);
  }

  /** view: "runs" or "live". controls: what stands before "Page settings" on the right (the view Runs, with runs). */
  function head(ctx, view, controls) {
    return h("div", {class: "adv-head"},
      h("div", {class: "adv-head-row"},
        h("div", {class: "row"}, h("h1", null, "Advanced"), A.panes.live ? showControl(ctx, view) : null),
        h("div", {class: "row"}, controls || null, RB.button("Page settings", settingsDialog, "ghost small"))),
      h("div", {class: "sub"}, view === "live" ? T.subLive : T.sub));
  }

  /** The line above the board when the settings' file could not be used: the engine's sentence, as it comes. */
  function problemLine(page) {
    return page.problem ? h("div", {class: "banner warn mb12", role: "status"}, RB.icon("warn", 18),
      h("div", {class: "t"}, page.problem)) : null;
  }
  /** The line above the board while the base cannot be used: why, and what the rows are set against meanwhile.
      It goes when another base is chosen in the select above, or the build before is taken with the button. */
  function baseLine(ctx) {
    const box = RB.slot();
    const fill = () => {
      const words = data.baseProblem();
      RB.fill(box, words ? h("div", {class: "banner warn mb12", role: "status"}, RB.icon("warn", 18),
        h("div", {class: "t"}, words),
        RB.button(T.baseFirst, () => data.set(settings => { settings.base = null; }), "small")) : null);
    };
    fill();
    ctx.offs.push(data.on(what => { if (what === "base") fill(); }));
    return box;
  }

  // ------------------------------------------------------------------ the dialog "Page settings"

  /** One setting: its name, its sentence (and a second one of its own line, when there is one), its control. */
  const row = (title, sub, control, more) => h("div", {class: "check"},
    h("div", {class: "t"}, h("div", null, title), h("div", {class: "muted small"}, sub),
      more ? h("div", {class: "muted small mt4"}, more) : null), control);

  function settingsDialog() {
    const settings = data.settings;
    const live = Object.assign({open_on_start: false, measured: false}, settings.live);
    const setLive = (key, value) => data.set(now => {
      now.live = Object.assign({open_on_start: false, measured: false}, now.live, {[key]: value});
    });
    const flip = (label, checked, key) => {
      const el = RB.switchEl("", checked, value => setLive(key, value));
      el.setAttribute("aria-label", label);
      return el;
    };
    const colours = RB.seg("Colours of faster and slower", [["blue-orange", "Blue and orange"], ["none", "No colour"]],
      settings.colours && settings.colours.change === "none" ? "none" : "blue-orange",
      value => data.set(now => { now.colours = Object.assign({}, now.colours, {change: value}); }));
    // The two switches belong to the Live view: without it there is nothing to open and nothing to measure for.
    const openRow = !A.panes.live ? null
      : row(T.openLive, T.openLiveSub, flip(T.openLive, live.open_on_start, "open_on_start"));
    const measuredRow = !A.panes.live ? null
      : row(T.measured, T.measuredSub, flip(T.measured, live.measured, "measured"), T.measuredWhen);
    if (measuredRow) {
      // Offered only where a run can show measured frames while it flies: in fake mode with a frame file that
      // grows (the live answer says so). A real rbench has no such switch.
      measuredRow.classList.add("hidden");
      data.liveOffered().then(offered => measuredRow.classList.toggle("hidden", !offered));
    }
    const reset = RB.action("Reset this page", async () => {
      const sure = await RB.confirm("Reset the Advanced page?", T.resetAsk, "Reset", {danger: true});
      if (!sure) return;
      await data.reset();
      close();
    }, "danger");
    if (A.measuredFlying(RB.live.job)) {                           // the page writes nothing while a measured lap flies
      RB.hold(reset, true);
      reset.title = T.resetHeld;
    }
    // In a short window the settings move in a box of their own, as the lists of the dialog "Columns" do: the
    // head, "Start again" and "Close" stay in sight.
    const box = h("div", {class: "adv-setbox"}, row("Colours of faster and slower", T.colours, colours), openRow,
      measuredRow);
    // A control that the keyboard reaches brings its whole row into sight, not only itself (of a row taller than
    // the box, its start). Not after a click: the row would move away under the pointer.
    box.addEventListener("focusin", ev => {
      const line = ev.target.matches(":focus-visible") ? ev.target.closest(".check") : null;
      if (line) line.scrollIntoView({block: "nearest"});
    });
    const close = RB.modal(h("div", null, h("h1", null, "Page settings"), h("p", {class: "sub"}, T.settings), box,
      row("Start again", T.reset, reset),
      h("div", {class: "row end mt16"}, RB.button("Close", () => close(), "primary"))),
      {narrow: true, label: "Page settings"});
  }

  // ------------------------------------------------------------------ a clicked row stays under the pointer

  const QUIET_MS = 100;                 // after the board changed its size, a scroll of the page is not the user's
  /** Selecting a row changes the chart above it, and the two charts differ in height by a hundred pixels and more:
      without this the table moves away under the pointer and the next click lands on another thing. So what was
      clicked (or has the keyboard) in the table or a side list is held: when the board changes its size, now or
      when the chart's answer comes, the page scrolls by as much as the thing moved. It is let go when the user
      scrolls the page or the list, or presses a button or a key anywhere else. side: the slot of the side lists,
      whose own box moves before the page does (showInBox). */
  function holdClicked(ctx, board, slots, side) {
    const stay = A.stay();
    let marks = [], boxes = [], list = null, beside = false, quietUntil = 0, high = 0;
    const tops = () => marks.map(find => {
      const el = find();
      return el ? el.getBoundingClientRect().top : null;
    });
    /** While something is held this screen moves the page for it. The browser's own scroll anchoring would follow a
        line of the chart as well, and where the chart's card kept its height that passed for the user's scroll. */
    const anchor = () => { board.children[0].style.overflowAnchor = stay.holding() ? "none" : ""; };
    const drop = () => {
      stay.drop();
      anchor();
    };
    /** The box of its list that a thing moves in. */
    const boxOf = el => {
      let box = el.parentElement;
      while (box && box !== board && !["auto", "scroll"].includes(getComputedStyle(box).overflowY)) {
        box = box.parentElement;
      }
      return box === board ? null : box;
    };
    const hold = el => {
      const slot = slots.find(one => one.contains(el));
      if (!slot) return drop();
      // The lists are drawn anew when the selection changes: the row is then found again by its key.
      const keyed = el.closest("[data-key], [data-run]");
      const name = keyed && keyed.hasAttribute("data-key") ? "data-key" : "data-run";
      const key = keyed ? keyed.getAttribute(name) : null;
      const again = () => [...slot.querySelectorAll(`[${name}]`)].find(one => one.getAttribute(name) === key);
      marks = [() => (el.isConnected ? el : null), () => (keyed ? again() || null : null), () => slot];
      // The lists' own boxes that the row moves in: scrolled by the user, they move it too.
      boxes = [];
      for (let box = el.parentElement; box && box !== board; box = box.parentElement) boxes.push([box, box.scrollTop]);
      list = el.closest("thead") ? null : boxOf(el);
      beside = slot === side;
      high = board.offsetHeight;
      stay.hold(tops(), window.scrollY);
      anchor();
    };
    /** How far the list's box must move so that the row is whole in sight in it (wanted: and stands there). */
    const outBy = (row, wanted) => {
      const head = list.querySelector("thead"), shown = list.getBoundingClientRect();
      const top = shown.top + list.clientTop + (head ? head.getBoundingClientRect().height : 0);
      // What lies under the rows inside the box (a scroll bar across) shows none of them.
      const bottom = shown.bottom - (list.offsetHeight - list.clientHeight - list.clientTop);
      return A.listShift(row.getBoundingClientRect(), {top, bottom}, wanted);
    };
    /** A side list is as tall as the chart beside it, and the table as what the chart leaves of a tall window: when
        the chart changes, the box may end above the row that is held. The box moves first, so that the row is in
        sight in it (in a side list, where the box can do it, where it was); the page then follows. */
    const showInBox = () => {
      const row = list ? marks[1]() : null;
      if (row && !list.contains(row)) list = boxOf(row);          // the table was drawn anew: it has another box
      if (!row || !list) return;
      const by = outBy(row, beside ? stay.wanted(1) : null);
      if (!by) return;
      list.scrollTop += by;
      for (const entry of boxes) if (entry[0] === list) entry[1] = list.scrollTop;      // no scroll of the user's
    };
    const keep = () => {
      if (!stay.holding()) return;
      // "Show more" gives the keys to the first new row, and the new button stands far below it: the row is held.
      const now = document.activeElement;
      if (!marks[0]() && now !== marks[1]() && slots.some(slot => slot.contains(now))) hold(now);
      high = board.offsetHeight;
      showInBox();
      const by = stay.shift(tops());
      if (by) window.scrollBy(0, by);
      // The browser's own scroll anchoring may have moved the page in this same change, and tells of it later.
      quietUntil = performance.now() + QUIET_MS;
      stay.scrolled(window.scrollY, true);
    };
    const scrolled = ev => {
      if (!stay.holding()) return;
      if (ev.target !== document) {
        if (boxes.some(([box, top]) => box === ev.target && Math.abs(box.scrollTop - top) > 1)) drop();
      } else if (board.offsetHeight !== high) {
        keep();       // the browser moved the page because the board changed (a shorter page ends earlier)
      } else {
        stay.scrolled(window.scrollY, performance.now() < quietUntil);
        anchor();
      }
    };
    const on = (target, type, fn) => {
      target.addEventListener(type, fn, {capture: true, passive: true});
      ctx.offs.push(() => target.removeEventListener(type, fn, {capture: true}));
    };
    on(document, "pointerdown", drop);
    on(document, "wheel", drop);
    on(document, "touchmove", drop);
    on(document, "keydown", ev => {
      hold(document.activeElement);
      // The user has gone on to other rows (Page Down, or the wheel and then Shift): the box does not go back to a
      // row that was left behind. Enter asks for that row.
      const row = list && ev.key !== "Enter" ? marks[1]() : null;
      if (row && Math.abs(outBy(row, null)) >= 2) list = null;
    });
    // An arrow key goes on to another row, and the page or the table's box moves with it: from there that row is held.
    // The key's own move was taken for one of the user's, and the chart that came later pushed the row out of sight.
    board.addEventListener("keydown", ev => {
      if (document.activeElement !== ev.target) hold(document.activeElement);
    });
    on(document, "scroll", scrolled);
    // Before the row's own listener changes the chart: where the row stands now is where it is wanted.
    on(board, "click", ev => hold(ev.target));
    const sized = new ResizeObserver(keep);
    // Its parts too: the table's box may take in one step what the chart gives, and the board keeps its size.
    for (const el of [board, ...board.children]) sized.observe(el);
    ctx.offs.push(() => sized.disconnect());
  }

  // ------------------------------------------------------------------ the two views

  /** Live: the head and the part "live", which shows itself and needs no click. */
  function viewLive(ctx, page) {
    const box = RB.slot();
    ctx.set(head(ctx, "live", null), problemLine(page), box);
    places(ctx).show("live", box, "live");
  }

  /** Runs: the head and the board: the chart's place, the side column, the table's place. */
  async function viewRuns(ctx, page) {
    // The first question: is there a run at all, and which one does the chart show when none was chosen? It is
    // also the question that lets the engine look at the runs folder (the first one after the screen is shown).
    // It names no base: a base that is no longer there must not keep the screen, and its select, from showing.
    const newest = {rows: "runs", columns: ["created_utc", "zones"], limit: FIRST_ROWS};
    const first = await data.table(newest);
    if (!ctx.alive) return;
    const reading = !!(first.index && first.index.building);
    if (!first.total && !reading) {
      ctx.set(head(ctx, "runs", null), problemLine(page),
        h("section", {class: "card"}, RB.empty(T.noRuns, "Run a benchmark", () => RB.go("run"))));
      // The first run that ends, or is found, brings the board.
      ctx.offs.push(data.on(what => { if (what === "rows") RB.render(); }));
      return;
    }
    const named = ctx.route.parts[0] === "runs" && ctx.route.parts[1] ? ctx.route.parts : null;
    const choose = answer => {
      const found = data.sel ? null : A.firstChoice(answer);
      if (found) data.select(found.run, found.zone);
    };
    if (named) data.select(named[1], named[2]);
    else if (data.sel) RB.setHash("advanced", "runs", data.sel.run, data.sel.zone);
    else choose(first);

    const chartSlot = RB.slot("adv-chartslot"), sideSlot = RB.slot("adv-side"), tableSlot = RB.slot("adv-tableslot");
    const watchBox = RB.slot("adv-part"), tapeBox = RB.slot("adv-part");
    const side = ["watch", "tape"].filter(id => A.panes[id]);
    const board = h("div", {class: "adv-board", "data-layout": data.layout(), "data-side": side.length ? null : "none"},
      chartSlot, sideSlot, tableSlot);
    const parts = places(ctx);
    // A part that is not in sight is not mounted: it would ask the engine for what nobody looks at.
    const lay = () => {
      const layout = data.layout();
      board.setAttribute("data-layout", layout);
      const chart = data.mode === "several" && A.panes.over ? "over" : A.panes.frames ? "frames"
        : A.panes.over ? "over" : null;
      parts.show("chart", chartSlot, layout === "table" ? null : chart);
      parts.show("table", tableSlot, layout === "chart" ? null : "table");
    };
    if (A.panes.watch) sideSlot.append(watchBox);
    if (A.panes.tape) sideSlot.append(tapeBox);
    ctx.set(head(ctx, "runs", [baseControl(ctx), layoutControl(ctx)]), problemLine(page), baseLine(ctx), board);
    holdClicked(ctx, board, [tableSlot, sideSlot], sideSlot);
    lay();
    if (A.panes.watch) parts.show("watch", watchBox, "watch");
    if (A.panes.tape) parts.show("tape", tapeBox, "tape");
    let choosing = reading && !data.sel;                 // the engine had read no run yet: choose when it has
    ctx.offs.push(data.on(what => {
      if (what === "mode" || what === "settings") lay();
      if (what === "rows" && choosing) {
        data.table(newest).then(answer => {
          if (!ctx.alive) return;
          if (!answer.total && !(answer.index && answer.index.building)) return RB.render();     // no run after all
          choose(answer);
          choosing = !data.sel;
        }, () => {});
      }
    }));
  }

  const coloursOf = () => data.settings.colours && data.settings.colours.change === "none" ? "none" : "blue-orange";

  // ------------------------------------------------------------------ the tab

  RB.views.advanced = async ctx => {
    // The whole width of the window while this tab is shown, and the page's scheme for faster and slower.
    ctx.main.classList.add("adv");
    ctx.offs.push(() => {
      ctx.main.classList.remove("adv");
      ctx.main.removeAttribute("data-colours");
    });
    const page = await data.page();
    if (!ctx.alive) return;
    const colour = () => ctx.main.setAttribute("data-colours", coloursOf());
    colour();
    ctx.offs.push(data.on(what => { if (what === "settings") colour(); }));
    data.shown();
    // #/advanced and #/advanced/runs/<run id>/<zone> are the view Runs, #/advanced/live the view Live; anything
    // else is shown as #/advanced.
    if (ctx.route.parts[0] === "live" && A.panes.live) return viewLive(ctx, page);
    return viewRuns(ctx, page);
  };
})();
