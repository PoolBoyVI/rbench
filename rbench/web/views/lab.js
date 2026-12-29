// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Lab testing: the builds the PortWatch Lab (a community tracker of players' test reports) is testing now, read from
// its site (GET /api/lab/builds), and the way from a build to a report: get it, start it, record it to the Lab's
// standard, type the numbers into the Lab's form. rbench names no runner itself: every name here comes from that
// list, is other people's text and is shown as text only. rbench sends nothing to the Lab.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;
  const enc = RB.enc;

  const REACHED = {groundwork: "not shown to start yet", loads: "loads", boots: "boots", menu: "reaches the menu",
                   world: "reaches the world", playable: "playable", complete: "playable"};
  const same = (a, b) => String(a || "").trim().toLowerCase() === String(b || "").trim().toLowerCase();

  // What the list shows; it survives a change of screen (not a reload).
  const shown = {which: "playable", q: ""};

  // The runner of the library that is this build: the same repository, or one whose files that repository named on
  // another site (of the two, the one whose build was added last); by its name only where one of the two names no
  // repository (a picked program, a project the list gives no address for), since a copy may share a name.
  const runnerOf = build => {
    const runners = (RB.data.runners || []).filter(RB.isLibrary), source = r => r.source || {};
    const added = r => String((RB.defaultBuild(r) || {}).added_utc || "");
    const from = r => build.repo && (same(source(r).repo, build.repo) || same(source(r).named_by, build.repo));
    return runners.filter(from).sort((a, b) => added(b).localeCompare(added(a)))[0]
      || runners.find(r => !(source(r).repo && build.repo) && same(r.display_name, build.name)) || null;
  };

  const WHICH = [["playable", "Playable", b => b.playable], ["wanted", "Wants testers", b => b.wanted > 0],
                 ["mine", "In my library", b => !!runnerOf(b)], ["all", "All", () => true]];

  // ------------------------------------------------------------------ getting a build

  // The Add runner dialog with the build filled in; its end leads to the test when it is this build that was added
  // (another tab adds any other). Another site than GitHub is asked only when the user presses Look up there. A project
  // whose address names no repository, or one that rbench cannot ask, is downloaded by the user, who then picks the
  // program: under the build's name, which the list knows it by.
  function get(build, redraw) {
    const next = {text: "Test it now", go: () => RB.go("lab", "test", build.id),
                  fits: id => (runnerOf(build) || {}).id === id};
    if (build.repo) RB.openAddRunner("release", redraw,
      {repo: build.repo, name: build.name, wait: !!RB.hostOf(build.repo), title: `Get ${build.name}`, next});
    else RB.openAddRunner("pick", redraw, {name: build.name, title: `Add ${build.name}`, next});
  }

  const address = build => build.repo && !RB.hostOf(build.repo)
    ? RB.githubLink(`https://github.com/${build.repo}`, build.repo)
    : build.address ? RB.addressText(build.address, build.name) : "The Lab's list names no address for it.";

  // ------------------------------------------------------------------ the list

  function buildCard(build, redraw) {
    const mine = runnerOf(build);
    const yours = build.yours;
    const test = RB.button("Test it", () => RB.go("lab", "test", build.id), mine ? "primary" : "");
    return h("section", {class: "card rcard", "aria-label": build.name},
      h("div", {class: "top"},
        h("div", null, h("div", {class: "rn big break"}, mine ? RB.swatch(mine.color || RB.colorOf(mine.id)) : null, build.name),
          h("div", {class: "sub small mt4 break"}, address(build))),
        RB.num(build.score) ? h("div", {class: "lab-score", title: "The Lab's own score, of 100"}, h("b", null, RB.fmt(build.score, 0)), h("span", {class: "muted small"}, "score")) : null),
      h("div", {class: "row tight"},
        mine ? h("span", {class: "tag"}, "in your library") : null,
        h("span", {class: "tag"}, REACHED[build.reached] || "not scored yet"),
        RB.num(build.fps) ? h("span", {class: "tag"}, `${RB.fmt(build.fps, 1)} fps`) : null,
        h("span", {class: "tag"}, RB.plural(build.testers, "tester")),
        build.wanted ? h("span", {class: "tag"}, `${build.wanted} more wanted`) : null,
        build.under_review ? h("span", {class: "tag warn", title: "Many new accounts reported on this build: the Lab's staff are checking"}, "under review") : null),
      h("p", {class: "sub small m0"}, yours
        ? `On ${yours.vendor} cards like yours: ${RB.plural(yours.reports, "report")}`
          + `${RB.num(yours.fps) ? `, about ${RB.fmt(yours.fps, 1)} fps` : ""}.`
        : "No report from a card like yours yet."),
      build.playable ? null : h("p", {class: "note m0"}, "Testers do not get to play with it yet, so there is little to measure. A report of how far it gets still helps the Lab."),
      h("div", {class: "row"}, mine ? test : RB.button(build.repo ? "Get it" : "Add a downloaded copy", () => get(build, redraw), "primary"), mine ? null : test));
  }

  const when = data => data.updated_utc ? `The Lab's figures of ${RB.local(data.updated_utc)}, your time.` : "";

  async function viewList(ctx) {
    const listSlot = slot(), noteSlot = slot("mb12"), count = h("span", {class: "muted small", "aria-live": "polite"});
    let data = null;
    const search = h("input", {type: "text", value: shown.q, placeholder: "Search names", "aria-label": "Search names"});
    const seg = h("div", {class: "seg", role: "group", "aria-label": "Which builds to show"}, WHICH.map(([id, text]) => {
      const button = h("button", {type: "button", "aria-pressed": shown.which === id ? "true" : "false"}, text);
      button.addEventListener("click", () => {
        shown.which = id;
        for (const other of seg.children) other.setAttribute("aria-pressed", other === button ? "true" : "false");
        draw();
      });
      return button;
    }));
    const draw = () => {
      if (!ctx.alive || !data) return;
      const wanted = WHICH.find(item => item[0] === shown.which)[2];
      const found = data.builds.filter(b => wanted(b) && (!shown.q || b.name.toLowerCase().includes(shown.q.toLowerCase()) || String(b.repo || "").toLowerCase().includes(shown.q.toLowerCase())));
      count.textContent = data.builds.length ? `${found.length} of ${RB.plural(data.builds.length, "build")}` : "";
      fill(noteSlot,
        data.problem ? RB.statusLine("warn", data.builds.length ? "This is the last list rbench read" : "No list", `${data.problem[0].toUpperCase()}${data.problem.slice(1)}.`) : null,
        data.fake ? h("p", {class: "note"}, "Fake mode: a constructed list; nothing was asked for.") : null);
      fill(listSlot, found.length ? h("div", {class: "grid g3"}, found.map(b => buildCard(b, draw)))
        : data.builds.length ? h("section", {class: "card"}, h("p", {class: "muted m0"}, shown.which === "mine" && !shown.q
          ? "None of the Lab's builds is in your library yet. Get one from the other lists." : "No build fits.")) : null,
        data.builds.length ? h("p", {class: "note mt12"}, `${when(data)} Scores, frame rates and testers are the Lab's, reported by its players on their own PCs. They are not rbench measurements.`) : null);
    };
    search.addEventListener("input", () => { shown.q = search.value.trim(); draw(); });
    const load = async refresh => {
      if (!data) fill(listSlot, RB.loading("Reading the Lab's list..."));
      const [answer] = await Promise.all([refresh ? RB.api.get("/api/lab/builds?refresh=1") : RB.api.get("/api/lab/builds"),
                                          RB.loadRunners().catch(() => null)]);
      data = answer;
      if (refresh && !answer.problem && RB.num(answer.kept_s)) RB.toast("info", answer.kept_s < 60
        ? "This list is less than a minute old. rbench asks the Lab's site at most once a minute." : "The Lab's site is not asked while something is being recorded.");
      draw();
    };
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Lab testing"),
        h("div", {class: "sub"}, "Runners the PortWatch Lab, a community tracker, is testing now. Get one, play it, and rbench records the numbers for your report.")),
        h("div", {class: "row"}, RB.labLink("https://portwatch-vi.xyz/lab/", "Open the Lab's site"), RB.action("Refresh", () => load(true)))),
      h("div", {class: "banner mb16"}, RB.icon("info", 18), h("div", {class: "t"},
        h("div", null, "Anyone can put a runner on this list, and rbench checks none of them. Get only what you trust."),
        h("div", {class: "muted small"}, "rbench reads the list from portwatch-vi.xyz when you open this screen and sends nothing about you or your runs."))),
      h("div", {class: "row between mb12"}, h("div", {class: "row"}, seg, search), count),
      noteSlot, listSlot);
    try { await load(false); } catch (error) { if (ctx.alive) fill(listSlot, RB.errorBox(error, "The Lab's list could not be shown")); }
  }

  // ------------------------------------------------------------------ testing one build

  function startCard(ctx, build, mine, redraw) {
    const tasksSlot = slot();
    const startTask = (answer, title) => {
      tasksSlot.replaceChildren(RB.taskPanel(ctx, answer.task, {kind: "play", title, onDone: RB.playEnded}));
      RB.toast("good", "The game starts. Come back here when you can play.");
    };
    const recent = {recentMs: 60000, onDone: RB.playEnded};
    for (const panel of RB.runningTaskPanels(ctx, ["play"], recent)) tasksSlot.append(panel);
    return h("section", {class: "card"}, h("h3", null, "1. Start the game"),
      mine ? [h("p", {class: "sub"}, `Play starts ${mine.display_name} with your own save and settings, and the next step finds the game by itself. Starting it the way you always do works too.`),
              h("div", {class: "row"}, RB.action("Play", () => RB.playMain(mine, startTask), "primary"))]
        : [h("p", {class: "sub"}, "This build is not in your library. Get it, or start your own copy the way you always do: the next step records any running game."),
           h("div", {class: "row"}, RB.button(build.repo ? "Get it" : "Add a downloaded copy", () => get(build, redraw), "primary"))],
      tasksSlot);
  }

  // The recordings made for this build: of its program (by the program's hash), or labelled with its name.
  async function runsOf(build, mine) {
    const programs = new Set(((mine && mine.builds) || []).filter(b => b.exe_sha256).map(b => "exe-" + b.exe_sha256.slice(0, 12)));
    return (await RB.api.get("/api/runs")).filter(r => r.mode === "timed" && r.standard && (programs.has(r.build) || same(r.label, build.name)));
  }

  function reportCard(ctx, build, mine) {
    const list = slot();
    const refresh = async () => {
      let runs;
      try { runs = await runsOf(build, mine); } catch (error) { if (ctx.alive) fill(list, RB.errorBox(error, "Your recordings could not be listed")); return; }
      if (!ctx.alive) return;
      fill(list, runs.length ? h("div", {class: "table-wrap"}, h("table", {class: "compact"}, h("tbody", null, runs.slice(0, 5).map(r => h("tr", null,
        h("td", {class: "mono"}, RB.stamp(r.id)), h("td", null, r.scene || "-"), h("td", null, RB.verdictBadge(r.verdict, r.status)),
        h("td", {class: "num"}, RB.fpsOf(r.fps_mean_of_zones, r.verdict), " fps"),
        h("td", null, RB.button("Open the report", () => RB.go("results", r.id), "small")))))))
        : h("p", {class: "muted small"}, "Your recording appears here when it is done."));
    };
    refresh();
    const card = h("section", {class: "card mt16"}, h("h3", null, "3. Report it"),
      h("p", {class: "sub"}, "Open your recording: its card \"Report for the PortWatch Lab\" has the numbers and the frame-time log the Lab's form asks for. You type them in and send the form yourself; rbench sends nothing."),
      list, h("p", {class: "mt12"}, RB.labLink(build.page, `Open the Lab's report form for ${build.name}`)));
    return {card, refresh};
  }

  async function viewTest(ctx, id) {
    const [data] = await Promise.all([RB.api.get("/api/lab/builds"), RB.loadRunners().catch(() => null)]);
    if (!ctx.alive) return;
    const back = RB.button("Back to the list", () => RB.go("lab"), "ghost");
    const build = (data.builds || []).find(b => b.id === id);
    if (!build) {
      ctx.set(h("div", {class: "head"}, h("h1", null, "Lab testing"), back), h("section", {class: "card"},
        RB.statusLine("warn", "This build is not on the Lab's list now", data.problem ? `${data.problem[0].toUpperCase()}${data.problem.slice(1)}.` : "It may have been retired or renamed.")));
      return;
    }
    const mine = runnerOf(build);
    const redraw = () => { if (ctx.alive) RB.render(); };
    const report = reportCard(ctx, build, mine);
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", {class: "break"}, `Test ${build.name}`),
        h("div", {class: "sub"}, "Start it, record two minutes of play, and report the numbers to the PortWatch Lab.")), back),
      startCard(ctx, build, mine, redraw),
      RB.timedCard(ctx, {lab: build.name, title: "2. Record it",
        text: "When you can play, start the countdown and go back to the game. rbench records it while you play the scene you name.", onRun: report.refresh}),
      report.card,
      h("section", {class: "card mt16"}, h("h3", null, "Compare it with your other runners"),
        h("p", {class: "sub"}, "Playing by hand is what the Lab counts. To see which runner is faster on your PC, fly them all over the same camera route."),
        h("div", {class: "row"}, mine ? RB.button("Fly the camera route", () => RB.go("run", "only", mine.id))
          : h("span", {class: "muted small"}, "For this the build must be in your library."))));
  }

  RB.views.lab = ctx => ctx.route.parts[0] === "test" && ctx.route.parts[1] ? viewTest(ctx, ctx.route.parts[1]) : viewList(ctx);
})();
