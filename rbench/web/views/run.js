// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Run (design 5, 6): three states. Before start: what to run, and the plan with its preflight from
// POST /api/jobs/plan. Running: the job's progress rebuilt from the event stream (stage timeline, zone timer, log),
// Stop and Force stop. Finished: each run's verdict, with links to the run and to the comparison.
// Below the job form: the timed run (GET and POST /api/timed), which records a game that is already running for a
// fixed time while it is played; it works with every runner and is a task of kind "timed".
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;

  const CHECK_WORDS = {runner: "Runner build", modules: "Engine modules", elevated: "Administrator rights",
                       lock: "No other run holds the data folder", processes: "No other runner or build is running",
                       launcher: "No launcher is open",
                       "work-folder": "Work folder", display: "Display on and shown", game: "Game file",
                       presentmon: "PresentMon", vendor: "Hook pack", host: "Runner host folder",
                       profile: "Title profile", save: "Benchmark save", capture: "Frame capture", power: "Power",
                       "capture-leftover": "No frame capture left over from an earlier run", job: "No other job is running",
                       "analysis-modules": "Analysis modules", proxy: "Flight hook loader"};
  // Checks made once per runner carry its id after a fixed start: "host-<runner>" is that runner's host folder.
  const CHECK_PREFIXES = [["host-", "Runner host folder"], ["first-start-", "First start of this build"], ["cache-", "Shader cache"], ["nvprofile-", "NVIDIA profile"]];
  const checkTitle = id => {
    if (CHECK_WORDS[id]) return CHECK_WORDS[id];
    for (const [start, words] of CHECK_PREFIXES) if (String(id).startsWith(start)) return `${words} (${RB.nameOf(String(id).slice(start.length))})`;
    return RB.words(String(id).replace(/-/g, " "));
  };
  const STATE_ORDER = {fail: 4, warn: 3, todo: 2, ok: 1, info: 0, skip: 0};
  const PHASE_SHARE = {started: 0, teleport: 0, "warm-up": 0, flight: 0.02, quarter: 0.25, half: 0.5, three_quarters: 0.75, finished: 1};
  const PHASE_WORDS = {started: "starting", teleport: "teleport", "warm-up": "warm-up", flight: "flight",
                       quarter: "flight, a quarter", half: "flight, half way", three_quarters: "flight, three quarters",
                       finished: "flown"};
  const FORCE_AFTER_S = 60;

  // The form's state survives a change of screen (not a reload).
  let form = null;
  const dismissedKey = "rb.run.dismissed";

  function defaultForm(settings) {
    const d = (settings && settings.defaults) || {};
    const picked = {};
    for (const r of RB.benchRunners()) picked[r.id] = {on: true};
    let zones = [1, 2, 3, 4, 5, 6];
    if (typeof d.zones === "string" && d.zones !== "all") zones = d.zones.split(",").map(Number).filter(Boolean);
    return {picked, preset: d.preset || "", repeats: d.repeats || 3,
            zones, warm: d.warm !== false, order: d.order || "interleaved", provider: d.provider || "shvi",
            input: d.input || "keys", weather: RB.WEATHERS[0][0], screenshots: false, label: ""};
  }

  // A build that was picked here and is its runner's default by now is no pick any more: the runner flies what its next
  // update brings. It can become that while another tab is open.
  RB.subscribe(batch => {
    if (!form || !batch.some(ev => ev.type === "runners")) return;
    for (const r of RB.benchRunners()) {
      const p = form.picked[r.id];
      if (p && p.build === r.default_build) p.chosen = false;
    }
  });

  // The runners whose rows are on the page. Start sends these: a newer list can have come that is not drawn yet.
  let shown = [];

  function request() {
    const runs = [];
    for (const r of shown) {
      const p = form.picked[r.id];
      if (p && p.on) runs.push({runner: r.id, build: p.build || null});
    }
    const zones = form.zones.slice().sort((a, b) => a - b);
    return {schema: "rbench-job-1", runs, preset: form.preset.startsWith("from:") ? null : form.preset || null,
            ...(form.preset.startsWith("from:") ? {settings_from: form.preset.slice(5)} : {}),
            zones: zones.length === RB.ZONES.length ? "all" : zones.join(","), repeats: Number(form.repeats),
            warm: !!form.warm, order: form.order, provider: form.provider, input: form.input, label: form.label,
            ...(form.weather !== RB.WEATHERS[0][0] ? {weather: form.weather} : {}),
            ...(form.screenshots && form.warm ? {screenshots: true} : {}),
            ...(form.streamline === "always" ? {streamline: "always"} : {})};
  }

  // ------------------------------------------------------------------ before start

  function preflightLines(plan) {
    const byId = new Map();
    for (const runner of plan.preflight || []) {
      for (const check of runner.checks || []) {
        const entry = byId.get(check.id) || {id: check.id, state: "skip", details: []};
        if ((STATE_ORDER[check.state] || 0) > (STATE_ORDER[entry.state] || 0) || entry.state === "skip" && check.state !== "skip") entry.state = check.state;
        entry.details.push({runner: runner.runner, state: check.state, detail: check.detail, build: check.build});
        byId.set(check.id, entry);
      }
    }
    const lines = [];
    for (const entry of byId.values()) {
      // A line with something to press stands before the ones that only report.
      if (String(entry.id).startsWith("nvprofile-")) {
        const {runner, build, detail} = entry.details[0];
        lines.push({order: STATE_ORDER.todo, line: RB.nvidiaLine(runner, build, detail)});
        continue;
      }
      const distinct = [...new Set(entry.details.map(d => d.detail))];
      const detail = distinct.length <= 1 ? distinct[0] : entry.details.filter(d => d.state !== "skip" || entry.state === "skip")
        .map(d => `${RB.nameOf(d.runner)}: ${d.detail}`).join("; ");
      const kind = {ok: "good", fail: "crit", warn: "warn", skip: "info"}[entry.state] || "info";
      lines.push({order: STATE_ORDER[entry.state] || 0, line: RB.statusLine(kind,
        `${checkTitle(entry.id)}${entry.state === "skip" ? " (not checked)" : ""}`, detail)});
    }
    lines.sort((a, b) => b.order - a.order);
    return lines.map(l => l.line);
  }

  // "Some Runner v1.0.1 (release, ...)"; a picked program's build label already starts with its own name, which is
  // then not said twice.
  const runLabel = r => {
    const name = r.display_name || RB.nameOf(r.runner), build = r.build_label || "";
    return build.toLowerCase().startsWith(String(name).toLowerCase()) ? build : `${name} ${build}`.trim();
  };

  const settingWords = key => key.replace(/_/g, " ");

  // What "My settings" gives to every runner, and what the benchmark keeps as it is.
  function ownSettings(plan) {
    const own = plan.own_settings;
    if (!own) return null;
    const kept = Object.entries(own.kept || {});
    return h("details", {class: "mt6"}, h("summary", {class: "sub small"}, `Your settings (${Object.keys(own.own).length})`),
      RB.kv(Object.entries(own.own).map(([key, value]) => [settingWords(key), value])),
      kept.length ? h("p", {class: "note mt8"}, `Kept as the benchmark needs them, not as you set them: ${kept.map(([key, value]) => `${settingWords(key)} ${value}`).join(", ")}.`) : null,
      h("p", {class: "note mt8"}, "Everything you left at default is the same as in rbench's own preset. Settings from the game's own graphics menu are not included."));
  }

  /** What the plan says of its runs that are the first start of a build: the count and the verb agree. */
  RB.firstStartWords = count => count === 1 ? "the first start of a build adds a few minutes"
    : `${count} first starts of a build add a few minutes`;

  function planCard(plan, startButton) {
    const runs = plan.runs || [];
    const runners = new Set(runs.map(r => r.runner)).size;
    const repeats = Math.max(1, ...runs.map(r => r.repeat || 1));
    const firsts = runs.filter(r => r.first_start).length;
    // "Each run about 4 min" is only true when they are alike: a slow first run is named apart.
    const longest = runs.reduce((a, r) => Math.max(a, r.estimate_s || 0), 0);
    const usual = runs.length ? runs[runs.length - 1].estimate_s || 0 : 0;
    const eachWords = runs.length > 1 && longest > usual * 1.5
      ? `the slowest run about ${RB.hm(longest)}, the others about ${RB.hm(usual)} each` : `each run about ${RB.hm(usual)}`;
    const cold = [...new Set(runs.filter(r => r.cold_cache).map(r => r.display_name || RB.nameOf(r.runner)))];
    return h("div", null,
      RB.statusLine(plan.ok ? "good" : "crit", `${runs.length} run${runs.length === 1 ? "" : "s"}, about ${RB.hm(plan.estimate_s)}`,
        [`${runners} runner${runners === 1 ? "" : "s"} x ${repeats} repeat${repeats === 1 ? "" : "s"}`,
         `, preset ${plan.preset}${plan.preset_title ? " (" + plan.preset_title + ")" : ""}`,
         runs[0] && runs[0].weather ? ", weather " + runs[0].weather : "", "; ", eachWords,
         firsts && !cold.length ? "; " + RB.firstStartWords(firsts) : ""].join("")),
      // A runner without a shader cache: said before the start, not found out after a quarter of an hour.
      cold.length ? RB.statusLine("warn", `The first flight of ${cold.join(", ")} will probably not count`,
        `${cold.length === 1 ? "This runner has" : "These runners have"} no shader cache yet. The game builds its shaders first (about 10 to 15 minutes at the loading screen, included in the time above; on some PCs longer) and may still build some during the lap, which makes the run invalid. Fly once to fill the cache, then fly again for a result. With 2 or more repeats, only the first one is affected.`) : null,
      ownSettings(plan),
      (plan.differences || []).map(item => RB.statusLine("warn", item.text, item.detail)),
      (plan.problems || []).map(p => RB.statusLine("crit", p)),
      h("details", {class: "mt6"}, h("summary", {class: "sub small"}, "Run order"), h("ol", {class: "timeline"}, runs.map(r =>
        h("li", null, h("span", {class: "tl-t"}, `${r.index}.`), RB.swatch(RB.colorOf(r.runner)),
          h("div", null, h("div", null, `${runLabel(r)}, repeat ${r.repeat}`),
            h("div", {class: "muted small"}, `zones ${RB.zoneText(r.zones)}${r.weather ? ", " + r.weather : ""}${r.warm ? ", warm lap" : ""}, about ${RB.hm(r.estimate_s)}${r.cold_cache ? ", fills the shader cache (slow, may not count)" : r.first_start ? ", first start" : ""}`)))))),
      h("h3", {class: "mt12"}, "Preflight"),
      preflightLines(plan),
      startButton);
  }

  async function viewSetupState(ctx, settings) {
    if (!form) form = defaultForm(settings);
    const planSlot = slot(), rowsSlot = slot("rows");
    let timer = null, generation = 0, shownRows = null, keys = false;
    const startButton = RB.action("Start", async () => {
      try {
        const answer = await RB.api.post("/api/jobs", request());
        sessionStorage.removeItem(dismissedKey);
        RB.toast("good", `Job ${answer.job} started`);
        // One question at Start, before the game is on screen: does the Advanced tab's live view open by itself
        // (its Page settings)? The job has started either way, so a failure here only leaves this screen shown.
        const page = RB.adv.panes.live ? await RB.adv.data.page().catch(() => null) : null;
        const live = page && page.settings ? page.settings.live : null;
        if (live && live.open_on_start) RB.go("advanced", "live");
        else ctx.later(200, () => RB.render());
      } catch (error) {
        startButton.disabled = true;        // it goes from the page until there is a new plan
        fill(planSlot, RB.errorBox(error, "The job did not start"),
             error.extra && error.extra.plan ? planCard(error.extra.plan, null) : null, again);
      }
    }, "primary full mt14");
    startButton.disabled = true;
    // For a reason that ends without a word to rbench: a game that was running and is closed now. The keys go on to
    // Start, or stay here.
    const again = RB.button("Check again", () => { replan(); keys = true; }, "ghost full mt14");
    // The new plan in the place of the last one: a list that was open in that one is open again, and the keys stay. A
    // button "Apply NVIDIA profile" is known by its runner.
    const showPlan = plan => {
      const parts = () => [...planSlot.querySelectorAll("summary, button")], at = document.activeElement;
      const nameOf = el => el.dataset.nvidia || el.textContent, had = parts().includes(at);
      const open = parts().filter(el => el.parentNode.open).map(nameOf);
      fill(planSlot, planCard(plan, startButton), plan.ok ? null : again);
      for (const el of parts()) {
        if (open.includes(nameOf(el))) el.parentNode.open = true;
        if (had && nameOf(el) === nameOf(at)) el.focus({preventScroll: true});
      }
    };
    // quiet: not the user has changed something but the library. The plan stays then until the new one is there, and
    // Start, which waits for it, gets the keys back.
    const replan = quiet => {
      clearTimeout(timer);
      keys = !!quiet && (keys || document.activeElement === startButton);
      startButton.disabled = true;
      const mine = ++generation;            // from now on: a plan on its way is that of what was set before
      timer = setTimeout(async () => {
        const req = request();
        if (!req.runs.length) { fill(planSlot, RB.statusLine("info", "Tick at least one runner")); return; }
        if (!form.zones.length) { fill(planSlot, RB.statusLine("info", "Pick at least one zone")); return; }
        if (!quiet) fill(planSlot, RB.loading("Planning..."));
        try {
          const plan = await RB.api.post("/api/jobs/plan", req);
          if (mine !== generation || !ctx.alive) return;
          startButton.replaceChildren(`Start ${plan.runs.length} run${plan.runs.length === 1 ? "" : "s"}`);
          startButton.disabled = !plan.ok || RB.jobRunning();
          showPlan(plan);
          if (keys && [null, document.body].includes(document.activeElement)) {
            (plan.ok ? startButton : again).focus({preventScroll: true});
          }
          keys = false;
        } catch (error) {
          if (mine !== generation || !ctx.alive) return;
          fill(planSlot, RB.errorBox(error, "No plan for this choice"));
        }
      }, 300);
    };
    const rowOf = r => {
      const p = form.picked[r.id] || (form.picked[r.id] = {on: false}), all = r.builds || [];
      // The runner's default build, also after an update, unless another one was picked here and is still there.
      if (!p.chosen || !all.some(b => b.key === p.build)) {
        Object.assign(p, {build: r.default_build || (all[0] && all[0].key), chosen: false});
      }
      const box = h("input", {type: "checkbox", id: `run-${r.id}`, "aria-label": r.display_name || r.id});
      box.checked = !!p.on;
      box.addEventListener("change", () => { p.on = box.checked; replan(); });
      const builds = RB.select(`${r.display_name || r.id} build`,
        all.map(b => [b.key, `${b.label}${b.key === r.default_build ? " (default)" : ""}`]), p.build,
        value => { Object.assign(p, {build: value, chosen: value !== r.default_build}); replan(); },
        {id: `build-${r.id}`});
      return h("div", {class: "check"}, box, h("div", {class: "t"}, RB.rn(r.id, null, r.display_name)), builds);
    };
    // The runners and builds as they are now; what was set for them here stays, and so do the keys. True when they are
    // others than before.
    const showRows = () => {
      const runners = RB.benchRunners();
      const now = JSON.stringify(runners.map(r => [r.id, r.display_name, r.default_build,
                                                   r.builds.map(b => [b.key, b.label])]));
      if (now === shownRows) return false;
      shownRows = now;
      shown = runners;
      const at = rowsSlot.contains(document.activeElement) ? document.activeElement.getAttribute("id") : null;
      fill(rowsSlot, runners.length ? runners.map(rowOf)
        : RB.empty("No runner to run.", "Add your first runner", () => RB.go("runners", "add", "pick")));
      const same = at && document.getElementById(at);
      if (same) same.focus({preventScroll: true});
      return true;
    };
    // Each zone is a chip with a check box drawn in it: ticked and bright when it will be flown, empty and dim when not.
    const zoneCount = h("span", {class: "muted small", "aria-live": "polite"});
    const countZones = () => {
      const n = form.zones.length;
      zoneCount.textContent = n ? `${n} of ${RB.ZONES.length} zones will be flown` : "No zone selected: pick at least one";
    };
    const zoneChips = RB.ZONES.map(z => {
      const chip = h("button", {type: "button", class: "chip tick", "aria-pressed": form.zones.includes(z.zone) ? "true" : "false"}, `${z.zone} ${z.name}`);
      chip.addEventListener("click", () => {
        const on = chip.getAttribute("aria-pressed") !== "true";
        chip.setAttribute("aria-pressed", on ? "true" : "false");
        form.zones = on ? form.zones.concat([z.zone]) : form.zones.filter(x => x !== z.zone);
        countZones();
        replan();
      });
      return chip;
    });
    const setZones = all => {
      form.zones = all ? RB.ZONES.map(z => z.zone) : [];
      for (const chip of zoneChips) chip.setAttribute("aria-pressed", all ? "true" : "false");
      countZones();
      replan();
    };
    countZones();
    const pictures = RB.switchEl("Screenshots", form.screenshots, value => { form.screenshots = value; replan(); },
      {disabled: !form.warm, title: "Needs the warm lap"});
    // One weather for the whole job, drawn like the zones: the ticked chip is the one that will be flown.
    const weatherChips = RB.WEATHERS.map(([name, title]) => {
      const chip = h("button", {type: "button", class: "chip tick", "aria-pressed": form.weather === name ? "true" : "false"}, title);
      chip.addEventListener("click", () => {
        form.weather = name;
        for (const other of weatherChips) other.setAttribute("aria-pressed", other === chip ? "true" : "false");
        replan();
      });
      return chip;
    });
    const label = h("input", {type: "text", value: form.label, "aria-label": "Label", placeholder: "for example: after driver update", maxlength: 120});
    label.addEventListener("input", () => { form.label = label.value; replan(); });
    // The runners the user has set up through Play; a choice that is gone falls back to the usual preset.
    const own = await RB.api.get("/api/own-settings").then(a => a.runners || []).catch(() => []);
    if (!ctx.alive) return;
    if (form.preset.startsWith("from:") && !own.some(o => "from:" + o.runner === form.preset)) form.preset = "";
    const presets = [["", "by graphics card (a on NVIDIA, b elsewhere)"]].concat(RB.PRESETS.map(p => [p.name, `${p.name}: ${p.title}`]))
      .concat(own.map(o => ["from:" + o.runner, `My settings from ${RB.nameOf(o.runner)}`]));
    const repeatOptions = [1, 2, 3, 4, 5, 7, 10].map(n => [String(n), String(n)]);
    if (!repeatOptions.some(o => o[0] === String(form.repeats))) repeatOptions.push([String(form.repeats), String(form.repeats)]);
    showRows();
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Run"), h("div", {class: "sub"}, "One job runs at a time. Runs of several runners are interleaved so slow drift hits all of them alike.")),
        RB.badge("info", "Before start")),
      h("div", {class: "grid g2"},
        h("section", {class: "card"},
          h("h3", null, "Runners and builds"),
          rowsSlot,
          h("div", {class: "grid g2e mt14"},
            h("div", {class: "field"}, h("label", null, "Preset"), RB.select("Preset", presets, form.preset, value => { form.preset = value; replan(); }),
              own.length ? null : h("p", {class: "note mt6"}, "To use your own settings: press Play on the Runners page, set the graphics in the runner's menu, and quit.")),
            h("div", {class: "field"}, h("label", null, "Repeats per runner"), RB.select("Repeats per runner", repeatOptions, String(form.repeats), value => { form.repeats = Number(value); replan(); }))),
          h("div", {class: "field"}, h("span", {class: "label"}, "Zones"), h("div", {class: "row", role: "group", "aria-label": "Zones"}, zoneChips),
            h("div", {class: "row mt6"}, zoneCount, RB.button("All", () => setZones(true), "ghost small"), RB.button("None", () => setZones(false), "ghost small"))),
          h("div", {class: "field"}, h("span", {class: "label"}, "Weather"),
            h("div", {class: "row", role: "group", "aria-label": "Weather"}, weatherChips),
            h("p", {class: "note mt6"}, "Sunny is the route's own. Runs are ranked only with runs in the same weather.")),
          h("div", {class: "row wide"}, RB.switchEl("Warm lap before measuring", form.warm, value => { form.warm = value; pictures.setDisabled(!value); replan(); }), pictures,
            h("div", {class: "field m0"}, RB.select("Order", [["interleaved", "Interleaved: each runner once, then again"], ["grouped", "Grouped by runner"]], form.order, value => { form.order = value; replan(); }))),
          h("p", {class: "note mt6"}, "Screenshots: three of every zone, taken in the warm lap so that the measured lap is not disturbed. Compare then shows two runs' pictures of the same place on top of each other."),
          h("div", {class: "field mt14"}, h("label", null, "Label (optional)"), label),
          h("details", {class: "mt10"}, h("summary", {class: "sub"}, "Advanced"), h("div", {class: "grid g2e mt10"},
            h("div", {class: "field"}, h("label", null, "Flight hook"), RB.select("Flight hook", [["shvi", "Hook pack (default)"], ["vise", "VISE fallback"]], form.provider, value => { form.provider = value; replan(); })),
            h("div", {class: "field"}, h("label", null, "Input"), RB.select("Input", [["keys", "virtual controller (keys)"], ["script", "flight script"]], form.input, value => { form.input = value; replan(); })),
            h("div", {class: "field"}, h("label", null, "Streamline"), RB.select("Streamline", [["runner", "as each runner does it (default)"], ["always", "at every start, where a runner can"]], form.streamline || "runner", value => { form.streamline = value; replan(); }),
              h("p", {class: "note mt6"}, "NVIDIA's Streamline is for frame generation, which rbench's presets switch off. Some runners then leave it out because it costs a little speed. Such runs are ranked only against runs with the same choice."))))),
        h("section", {class: "card"}, h("h3", null, "Before start"), planSlot)),
      timedCard(ctx));
    replan();
    // An update that ended, a runner that was removed in another window: not under a dialog, whose end is told too, and
    // not under a list of builds that is open (an older WebView2 cannot tell). While Start is off a new plan is asked
    // for in any case: what was in its way can have ended, a timed run for example.
    const listOpen = () => { try { return !!rowsSlot.querySelector("select:open"); } catch (_e) { return false; } };
    const follow = () => {
      if (document.getElementById("modalBack").classList.contains("open")) return;
      if (listOpen()) ctx.later(300, follow);
      else if (showRows() || startButton.disabled) replan(true);
    };
    ctx.on(batch => { if (batch.some(ev => ev.type === "runners" || ev.type === "closed")) follow(); });
  }

  // ------------------------------------------------------------------ the timed run

  // What the card's form holds; it survives a change of screen (not a reload).
  let timedForm = null;
  const OWN_SCENE = "__own__";

  function timedResult(record) {
    const result = (record && record.result) || {};
    if (!result.run) return null;
    return h("div", {class: "row mt8"},
      RB.verdictBadge(result.verdict, result.status),
      h("span", null, result.fps === null || result.fps === undefined ? "no figures" : `${RB.fmt(result.fps, 2)} fps`),
      RB.button("Open the result", () => RB.go("results", result.run), "primary small"));
  }

  // opts (the Lab testing screen): lab: the name of the Lab's build this is for (the Lab's standard is switched on
  // and the label filled in), title, text, onRun() after a recording ended.
  const timedFor = new Map();          // a recording's task -> the Lab's build it was started for
  function timedCard(ctx, opts = {}) {
    const body = slot();
    const section = h("section", {class: "card mt16"},
      h("h3", null, opts.title || "Timed run: any runner, played by hand"),
      h("p", {class: "sub"}, opts.text || "Start the game the way you always do, then record it from here: a countdown, then a fixed time while you play the scene you name. No hook and no route are used, so it works with every runner. A played scene repeats less exactly than the flight above, and the game's settings are not checked: compare timed runs only with timed runs of the same scene."),
      body);
    const panels = h("div", null, RB.runningTaskPanels(ctx, ["timed"], {title: task => task.runner ? `Timed run of ${task.runner}` : "Timed run", recentMs: 10 * 60 * 1000,
      recentOf: task => !opts.lab || timedFor.get(task.id) === opts.lab}));
    let looking = false, listed = "";  // listed: the programs the card was drawn with that could be a game
    const couldBeGames = info => (info.targets || []).filter(t => !t.everyday).map(t => t.pid).join(" ");
    const draw = async () => {
      fill(body, RB.loading("Looking for running programs..."));
      let info;
      try { info = await RB.api.get("/api/timed"); } catch (error) { fill(body, RB.errorBox(error, "The running programs could not be listed")); return; }
      if (!ctx.alive) return;
      if (!timedForm) timedForm = {pid: null, scene: info.scenes[0] || "", own: "", seconds: info.seconds.default, countdown: info.countdown.default, label: "", lab: false, labFor: null, upscaler: ""};
      const standard = (info.standards || [])[0] || null;
      if ((opts.lab || null) !== timedForm.labFor) {
        // Another build of the Lab, or none any more: its name does not stay behind as the label of other runs.
        if (opts.lab || timedForm.label === timedForm.labFor) timedForm.label = opts.lab || "";
        timedForm.labFor = opts.lab || null;
        timedForm.lab = !!(opts.lab && standard);
        if (timedForm.lab) timedForm.seconds = Math.max(Number(timedForm.seconds), standard.default_seconds);
      }
      const targets = info.targets || [];
      // A program that rbench knows as a runner is picked for the user, any other never is: a tool of the PC's maker
      // looks like a game from outside. Without a runner nothing is picked and the card says what to do.
      const runner = targets.find(t => t.known);
      listed = couldBeGames(info);
      if (!targets.some(t => String(t.pid) === String(timedForm.pid))) timedForm.pid = runner ? runner.pid : null;
      const refresh = RB.button("Look again", () => { draw(); }, "ghost small");
      const result = slot();
      const own = h("input", {type: "text", value: timedForm.own, "aria-label": "Your own name for the scene", placeholder: "your own name for the scene", maxlength: info.scene_max_chars || 60});
      own.hidden = timedForm.scene !== OWN_SCENE;
      own.addEventListener("input", () => { timedForm.own = own.value; });
      const scenes = (info.scenes || []).map(name => [name, name]).concat([[OWN_SCENE, "My own name"]]);
      const numbers = (list, value, unit) => {
        const options = list.map(n => [String(n), `${n} ${unit}`]);
        if (!options.some(o => o[0] === String(value))) options.push([String(value), `${value} ${unit}`]);
        return options;
      };
      const label = h("input", {type: "text", value: timedForm.label, "aria-label": "Label", placeholder: "for example: after driver update", maxlength: 120});
      label.addEventListener("input", () => { timedForm.label = label.value; });
      const start = RB.action("Start the countdown", async () => {
        const scene = timedForm.scene === OWN_SCENE ? timedForm.own : timedForm.scene;
        const target = targets.find(t => String(t.pid) === String(timedForm.pid));
        fill(result);
        try {
          const answer = await RB.api.post("/api/timed", {pid: target ? target.pid : null, process: target ? target.exe : null,
            scene, seconds: Number(timedForm.seconds), countdown: Number(timedForm.countdown), label: timedForm.label,
            standard: standard && timedForm.lab ? standard.name : null, upscaler: standard && timedForm.lab ? timedForm.upscaler || null : null});
          timedFor.set(answer.task, opts.lab || null);
          RB.toast("good", `Go back to the game: recording starts in ${answer.countdown} s`);
          panels.prepend(RB.taskPanel(ctx, answer.task, {kind: "timed", title: `Timed run of ${answer.process}`,
            onDone: record => { if (ctx.alive) { fill(result, timedResult(record)); if (opts.onRun) opts.onRun(); } }}));
        } catch (error) {
          fill(result, RB.errorBox(error, "The timed run did not start"));
        }
      }, "primary mt14");
      const syncStart = () => { start.disabled = timedForm.pid === null || timedForm.pid === ""; };
      syncStart();
      // To the PortWatch Lab's standard: the player says which upscaler they use; the run is then long enough for
      // the Lab's frame-time log and its page offers the numbers and the log for the Lab's form.
      let labPart = null;
      if (standard) {
        const upscaler = RB.select("Upscaler you play with", [["", "choose..."]].concat(standard.upscalers), timedForm.upscaler, value => { timedForm.upscaler = value; });
        const rule = h("div", {class: "mt8"}, h("p", {class: "small sub"}, `${standard.rule} You set this in the game yourself. Of a game that rbench's Play started, rbench reads in the game's log whether frame generation was off; the rest it cannot check. The recording is ${standard.min_seconds} s or longer.`),
          h("div", {class: "field"}, h("label", null, "Upscaler you play with"), upscaler));
        rule.hidden = !timedForm.lab;
        labPart = h("div", {class: "mt10"}, RB.switchEl(`I play to the ${standard.title}'s testing standard`, timedForm.lab, value => {
          timedForm.lab = value;
          rule.hidden = !value;
          if (value && Number(timedForm.seconds) < standard.min_seconds) { timedForm.seconds = standard.default_seconds; draw(); }
        }), rule);
      }
      fill(body,
        timedForm.pid !== null ? null : targets.length
          ? RB.statusLine("info", "Pick your game in the list", "rbench picks a program for you only when it knows it "
            + "as a runner. Is your game not in the list? Start it, wait until you can play, then press Look again.")
          : RB.statusLine("info", "No game is running",
            "Start the game, wait until you can play, then press Look again."),
        h("div", {class: "grid g2e mt10"},
          h("div", {class: "field"}, h("label", null, "Program to record"),
            h("div", {class: "row"}, RB.select("Program to record", (timedForm.pid === null ? [["", "pick a program"]] : []).concat(targets.map(t => [String(t.pid), `${t.exe}${t.front ? " (in front)" : ""}`])),
              timedForm.pid === null ? "" : String(timedForm.pid), value => { timedForm.pid = value === "" ? null : value; syncStart(); }), refresh)),
          h("div", {class: "field"}, h("label", null, "Scene you are going to play"),
            RB.select("Scene you are going to play", scenes, timedForm.scene, value => { timedForm.scene = value; own.hidden = value !== OWN_SCENE; if (!own.hidden) own.focus(); }), own),
          h("div", {class: "field"}, h("label", null, "Record for"),
            RB.select("Record for", numbers([30, 60, 120, 300], timedForm.seconds, "s"), String(timedForm.seconds), value => { timedForm.seconds = Number(value); })),
          h("div", {class: "field"}, h("label", null, "Countdown before it starts"),
            RB.select("Countdown before it starts", numbers([5, 10, 15, 30], timedForm.countdown, "s"), String(timedForm.countdown), value => { timedForm.countdown = Number(value); }))),
        labPart,
        h("div", {class: "field mt10"}, h("label", null, "Label (optional)"), label),
        h("p", {class: "sub small"}, "A tone sounds when the recording starts and again when it ends. Keep the game in front until the second tone."),
        start, result, panels);
    };
    draw();
    // On the Lab testing screen the game is about to be started: the card finds it by itself.
    if (opts.lab) ctx.every(4000, async () => {
      // ... but not while the page cannot reach rbench: only the event stream asks then.
      if (looking || !timedForm || timedForm.pid !== null) return;
      if (document.hidden || body.contains(document.activeElement) || RB.reconnecting()) return;
      looking = true;
      const info = await RB.api.get("/api/timed").catch(() => null);
      looking = false;
      if (ctx.alive && info && couldBeGames(info) !== listed) draw();
    });
    return section;
  }
  RB.timedCard = timedCard;

  // ------------------------------------------------------------------ running

  /** How many shaders the runner says it still has to make before the game can load, or 0. A game that only waits at
      a screen makes a few now and then: fewer than 100 are not told (supervise.SHADERS_AT_WORK). */
  function shadersLeft(run) {
    const waits = run.loading && !run.world && !run.stopped;
    return waits && Number(run.loading.pipelines) >= 100 ? Number(run.loading.pipelines) : 0;
  }
  const shadersWords = run => `${shadersLeft(run).toLocaleString("en-US")} left`;

  function passTitle(p) {
    return `${p.measured === false ? "Warm lap, " : ""}Pass ${p.pass}, zone ${p.zone} ${p.name || ""}`;
  }

  function timeline(run) {
    const items = [];
    const add = (t, kind, title, detail) => items.push({t, kind, title, detail});
    add(0, "good", "Prepared", `${run.build_label || run.build}, preset ${run.preset}, zones ${RB.zoneText(run.zones)}${run.weather ? ", " + run.weather : ""}${run.warm ? ", warm lap" : ""}`);
    if (run.preflight) {
      const failed = run.preflight.filter(c => (c.state || c.status) === "fail");
      add(null, failed.length ? "crit" : "good", "Preflight",
        failed.length ? RB.said(failed.map(c => c.text || c.id).join("; ")) : RB.plural(run.preflight.length, "check"));
    }
    if (run.elevation && run.elevation.state !== "not_needed") add(run.elevation.t, run.elevation.state === "declined" ? "crit" : "good", "Administrator rights", RB.words(run.elevation.state));
    if (run.capture) add(run.capture.t, "good", "Capture ready", [run.capture.backend, run.capture.presentmon ? `PresentMon ${run.capture.presentmon.version || run.capture.presentmon}` : null].filter(Boolean).join(", "));
    else items.push({t: null, kind: "todo", title: "Capture ready"});
    if (run.started) add(run.started.t, "good", "Runner started", `process ${run.started.pid}${run.started.first_start ? ", first start of this build" : ""}`);
    else items.push({t: null, kind: run.capture ? "busy" : "todo", title: "Runner started"});
    if (run.loading || run.world) {
      const l = run.loading || {};
      add(run.world ? (run.loading ? run.loading.t : run.world.t) : l.t, run.world ? "good" : "busy", "Loading",
        [shadersLeft(run) ? `the runner is still making its shaders, ${shadersWords(run)}` : null,
         RB.num(l.seconds) ? `${RB.fmt(l.seconds, 0)} s` : null].filter(Boolean).join(", "));
    } else items.push({t: null, kind: "todo", title: "Loading"});
    if (run.world) add(run.world.t, "good", "World reached", `${RB.fmt(run.world.seconds, 1)} s after start`
      + (RB.num(run.world.accepts) ? `, ${RB.plural(run.world.accepts, "accept")} sent` : ""));
    else items.push({t: null, kind: "todo", title: "World reached"});
    const seen = new Set();
    for (const p of run.passes.values()) {
      seen.add(`${p.measured === false ? "w" : "m"}${p.zone}`);
      add(p.t_started !== undefined ? p.t_started : p.t, p.phase === "finished" ? "good" : "busy", passTitle(p),
        p.phase === "finished" ? `flown ${RB.fmt(p.flight_s, 2)} s` : PHASE_WORDS[p.phase] || RB.words(p.phase));
    }
    const plannedZones = run.zones || [];
    if (run.warm && !run.passes.size) items.push({t: null, kind: "todo", title: `Warm lap, zones ${RB.zoneText(plannedZones)}`, detail: "not measured"});
    for (const z of plannedZones) {
      if (!seen.has(`m${z}`)) items.push({t: null, kind: "todo", title: `Zone ${z} ${(RB.ZONES.find(x => x.zone === z) || {}).name || ""}`});
    }
    if (run.stopped) add(run.stopped.t, run.stopped.exit_code && run.stopped.how !== "closed" ? "warn" : "good", "Runner stopped", `${RB.words(run.stopped.how)}${run.stopped.exit_code !== undefined && run.stopped.exit_code !== null ? ", exit code " + run.stopped.exit_code : ""}`);
    const steps = Object.entries(run.analysis);
    if (steps.length) add(run.analysis_t, run.finished ? "good" : "busy", "Analysis", steps.map(([step, state]) => `${RB.words(step)}${state === "done" ? "" : " (running)"}`).join(", "));
    else items.push({t: null, kind: "todo", title: "Analysis", detail: "frames, checks, report"});
    if (run.finished) add(run.finished.t, run.finished.status !== "complete" || run.finished.verdict === "invalid" ? "crit" : run.finished.verdict === "valid" ? "good" : "warn",
      `Run ${run.finished.status === "complete" ? RB.words(run.finished.verdict) : RB.words(run.finished.status)}`,
      RB.num(run.finished.fps_mean_of_zones) ? `${RB.fmt(run.finished.fps_mean_of_zones, 2)} fps, mean of zones` : null);
    return h("ol", {class: "timeline"}, items.map(item => h("li", null,
      h("span", {class: "tl-t"}, RB.num(item.t) ? `${RB.fmt(item.t, 1)} s` : ""),
      item.kind === "todo" ? h("span", {class: "num-c sm", "aria-hidden": "true"}) : RB.icon(item.kind, 16),
      h("div", null, h("div", {class: item.kind === "todo" ? "muted" : null}, item.title), item.detail ? h("div", {class: "muted small"}, item.detail) : null))));
  }

  function zoneProgress(run) {
    const passes = [...run.passes.values()];
    const live = passes.filter(p => p.phase !== "finished").pop() || null;
    if (!live) {
      if (shadersLeft(run)) {
        return {text: "The runner is still making its shaders", detail: shadersWords(run), share: 0};
      }
      const text = !run.world ? (run.started ? "Loading the world" : "Starting") : run.finished ? "Run finished" : run.stopped ? "Analysis" : "Between passes";
      return {text, detail: "", share: run.finished ? 1 : 0};
    }
    const planned = Number(live.planned_s) || (RB.ZONES.find(z => z.zone === live.zone) || {}).s || 0;
    const share = PHASE_SHARE[live.phase] !== undefined ? PHASE_SHARE[live.phase] : 0;
    return {text: `${live.measured === false ? "Warm lap, zone" : "Zone"} ${live.zone} ${live.name || ""}: ${PHASE_WORDS[live.phase] || RB.words(live.phase)}`,
            detail: planned ? `${RB.fmt(share * planned, 1)} s of ${RB.fmt(planned, 0)} s` : "", share};
  }

  function bar(share, label) {
    const inner = h("div");
    const el = h("div", {class: "prog", role: "progressbar", "aria-label": label, "aria-valuemin": 0, "aria-valuemax": 100}, inner);
    el.set = value => {
      const percent = Math.round(Math.max(0, Math.min(1, value)) * 100);
      inner.style.width = `${percent}%`;
      el.setAttribute("aria-valuenow", String(percent));
    };
    el.set(share);
    return el;
  }
  const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };
  // How long the job still takes, by the estimate. The estimate can be over before the job is.
  const leftWords = s => s > 0 ? `about ${RB.hm(Math.max(60, s))} left` : "taking longer than expected";

  // The running job. The card is built once; each event batch (and each second while stopping) changes its text,
  // bars, timeline and log in place, so Stop and Force stop keep the keyboard focus and a screen reader its place.
  function viewRunning(ctx) {
    const left = {s: null};
    const runLabel = h("div", {class: "muted small"});
    const title = h("div");
    const zoneText = h("span"), zoneDetail = h("span", {class: "sub small"});
    const zoneBar = bar(0, "Zone progress"), jobBar = bar(0, "Job progress");
    const jobText = h("span", {class: "sub small"});
    const timelineSlot = slot();
    const logBox = h("div", {class: "log", id: "runLog", hidden: true});
    const noLine = h("p", {class: "muted"}, "No line yet.");
    const errorSlot = slot();
    const badge = h("span");
    let shown = {run: null, title: null, logLast: null, logCount: -1, errors: -1, timeline: null, lost: null};
    const stopButton = RB.action("Stop", async () => {
      const job = RB.live.job;
      const ok = await RB.confirm("Stop the job?", "Stop closes the runner's window, stops the capture and marks the run aborted. Remaining runs are skipped.", "Stop", {danger: true});
      if (!ok) return;
      await RB.api.post("/api/jobs/current/stop", {force: false});
      if (job && !job.stop) job.stop = {at: Date.now()};
      draw();
    }, "danger");
    const forceButton = RB.action("Force stop", async () => {
      await RB.api.post("/api/jobs/current/stop", {force: true});
      RB.toast("warn", "Force stop sent: the runner is ended at once");
    });
    const card = h("div", {class: "grid g2"},
      h("section", {class: "card"},
        h("div", {class: "card-h"}, h("div", null, runLabel, title), h("div", {class: "row"}, stopButton, forceButton)),
        h("div", {class: "row between mb6"}, zoneText, zoneDetail),
        zoneBar,
        h("div", {class: "row between mt14 mb6"}, h("span", null, "Job"), jobText),
        jobBar,
        timelineSlot),
      h("section", {class: "card"}, h("h3", null, "Runner and harness log"), logBox, noLine, errorSlot,
        h("p", {class: "note mt10"}, "rbench's measured figures come when the run ends. While a run flies, the "
          + "Advanced tab shows the game's own figures about every 5 seconds."),
        h("p", {class: "note"}, "Do not click in rbench once the game is on screen: the game must stay in front."),
        h("p", {class: "note"}, "Stop closes the runner's window, stops the capture and marks the run aborted. Remaining runs are skipped.")));
    const draw = () => {
      const job = RB.live.job;
      if (!job || !ctx.alive) return;
      if (job.status !== "running") { RB.render(); return; }
      const run = job.current, lost = RB.outOfTouch();
      if (shown.lost !== lost) fill(badge, lost ? RB.badge("info", "Was running") : RB.badge("busy", "Running"));
      shown.lost = lost;
      const of = job.planned.length || (run && run.of) || 1;
      const index = run ? run.index : 0;
      const planned = run ? job.planned.find(p => p.index === run.index) : null;
      const zone = run ? zoneProgress(run) : {text: "Starting", detail: "", share: 0};
      const stopAt = job.stop ? job.stop.at : null;
      const forceIn = stopAt ? Math.max(0, FORCE_AFTER_S - (Date.now() - stopAt) / 1000) : null;
      const doneShare = (Math.max(0, index - 1) + (run && run.finished ? 1 : 0)) / of;
      setText(runLabel, `Run ${index || 1} of ${of}${planned ? ", repeat " + planned.repeat : ""}`);
      const titleKey = run ? `${run.id}|${run.build_label || run.build}|${run.preset}` : "";
      if (shown.title !== titleKey) {
        fill(title, run ? h("h2", {class: "mt4"}, RB.rn(run.runner, `${run.build_label || run.build}, preset ${run.preset}`, run.display_name)) : h("h2", null, "Starting"));
        shown.title = titleKey;
      }
      setText(stopButton, job.stop ? "Stopping..." : "Stop");
      RB.hold(stopButton, !!job.stop);
      RB.hold(forceButton, !stopAt || forceIn > 0);
      forceButton.title = stopAt ? (forceIn > 0 ? `available in ${Math.ceil(forceIn)} s` : "ends the runner at once") : "available 60 s after Stop";
      setText(zoneText, zone.text);
      setText(zoneDetail, zone.detail);
      zoneBar.set(zone.share);
      setText(jobText, `run ${index || 1} of ${of}${RB.num(left.s) ? ", " + leftWords(left.s) : ""}`);
      jobBar.set(doneShare);
      if (!run) {
        if (shown.timeline !== "none") { fill(timelineSlot, RB.loading("Waiting for the first run...")); shown.timeline = "none"; }
      } else if (shown.timeline !== run.id || !RB.reconnecting()) {
        // No event comes while the page cannot reach rbench: there is nothing new to draw.
        fill(timelineSlot, timeline(run));
        shown.timeline = run.id;
      }
      const lines = run ? run.log : [];
      const last = lines.length ? lines[lines.length - 1] : null;
      if (shown.run !== (run && run.id) || shown.logCount !== lines.length || shown.logLast !== last) {
        const atEnd = logBox.hidden || logBox.scrollTop + logBox.clientHeight >= logBox.scrollHeight - 8;
        logBox.replaceChildren(...lines.slice(-200).map(l => h("div", {class: l.level === "warning" || l.level === "error" ? "warn" : null},
          // the runner's own lines (they name a line of its log) stay as they were written
          h("span", {class: "t"}, `${RB.fmt(l.t, 1)}`.padStart(6, " ")), l.line === undefined ? RB.said(l.text) : l.text)));
        logBox.hidden = !lines.length;
        noLine.hidden = !!lines.length;
        if (atEnd) logBox.scrollTop = logBox.scrollHeight;
        shown.run = run && run.id;
        shown.logCount = lines.length;
        shown.logLast = last;
      }
      const errors = job.errors || [];
      if (shown.errors !== errors.length) {
        fill(errorSlot, errors.map(e => RB.errorBox(new Error(RB.counted(e.message) || RB.words(e.code)),
          `Error: ${RB.words(e.code || "")}`)));
        shown.errors = errors.length;
      }
    };
    ctx.set(h("div", {class: "head"}, h("div", null, h("h1", null, "Run"), h("div", {class: "sub"}, "One job runs at a time. Runs of several runners are interleaved so slow drift hits all of them alike.")),
      badge), card);
    const poll = () => RB.api.get("/api/jobs/current").then(cur => { if (cur && cur.status === "running") left.s = cur.estimate_left_s; }).catch(() => {});
    poll();
    // Not while the page cannot reach rbench (a page left open after rbench ended): only the event stream asks then.
    ctx.every(5000, () => { if (!RB.reconnecting()) poll(); });
    ctx.every(1000, () => { if (RB.live.job && RB.live.job.stop) draw(); });
    ctx.on(draw);
    draw();
  }

  // ------------------------------------------------------------------ finished

  function viewFinished(ctx, job) {
    const done = job.done;
    const complete = done.filter(r => r.status === "complete").length;
    const of = job.planned.length || done.length;
    const result = job.result || {};
    // A job that went to its end is "complete" also with a run in it that failed: the badge says that instead.
    const whole = job.status !== "complete" || complete === of;
    // Every run goes along, so that Compare names the one that failed or was stopped.
    const ids = done.map(r => r.id);
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Run"), h("div", {class: "sub"}, `Job ${job.id}, started `, RB.time(job.utc), ".")),
        RB.badge(job.status === "complete" && whole ? "good" : "warn",
          `Finished: ${whole ? RB.words(job.status) : RB.plural(of - complete, "run") + " not complete"}`)),
      h("section", {class: "card"}, h("div", {class: "card-h"},
          h("h2", null, `Job finished: ${complete} of ${RB.plural(of, "run")} complete`),
          h("div", {class: "row"}, RB.button("New benchmark", () => { sessionStorage.setItem(dismissedKey, job.id); RB.render(); }),
            complete ? RB.button("Compare these runs", () => RB.go("compare", ids.join(",")), "primary") : null)),
        result.skipped ? RB.statusLine("warn", `${RB.plural(result.skipped, "run")} skipped`,
          job.stop ? "the job was stopped" : null) : null,
        (job.errors || []).map(e => RB.statusLine("crit", RB.words(e.code || "error"), e.message)),
        done.length ? h("div", {class: "table-wrap"}, h("table", null,
          h("thead", null, h("tr", null, h("th", null, "Run"), h("th", null, "Runner"), h("th", {class: "num"}, "Mean of zones (fps)"), h("th", null, "Verdict"), h("th", null, "Checks"))),
          h("tbody", null, done.map(r => h("tr", {class: "click", tabindex: 0, onclick: () => RB.go("results", r.id),
            onkeydown: ev => { if (ev.key === "Enter") RB.go("results", r.id); }},
            h("td", {class: "mono"}, RB.time(r.id)), h("td", null, RB.rn(r.runner, r.build_label, r.display_name)),
            h("td", {class: "num"}, RB.fpsOf(r.fps, r.verdict)), h("td", null, RB.verdictBadge(r.verdict, r.status)),
            h("td", {class: "sub small"}, !r.counts ? ""
              : `${r.counts.pass || 0} passed, ${RB.plural(r.counts.warn || 0, "warning")}, `
                + `${r.counts.fail || 0} failed`)))))) :
          h("p", {class: "sub"}, "No run was made.")));
  }

  // ------------------------------------------------------------------ the screen

  RB.views.run = async ctx => {
    const job = RB.live.job;
    if (job && job.status === "running") { viewRunning(ctx); return; }
    // #/run/only/<runner>: the form with that runner alone ticked (from the Lab testing screen).
    const only = ctx.route.parts[0] === "only" ? ctx.route.parts[1] : null;
    if (only && job) sessionStorage.setItem(dismissedKey, job.id);
    if (job && job.status !== "running" && sessionStorage.getItem(dismissedKey) !== job.id) {
      viewFinished(ctx, job);
      ctx.on(batch => { if (batch.some(ev => ev.type === "job_started")) RB.render(); });
      return;
    }
    const [settings, current] = await Promise.all([RB.api.get("/api/settings").catch(() => null), RB.api.get("/api/jobs/current").catch(() => null)]);
    await RB.loadRunners();
    if (!ctx.alive) return;
    if (only) {
      if (!form) form = defaultForm(settings);
      for (const r of RB.benchRunners()) {
        (form.picked[r.id] || (form.picked[r.id] = {})).on = r.id === only;
      }
      RB.setHash("run");
    }
    await viewSetupState(ctx, settings);
    if (current && current.status === "running" && !RB.jobRunning()) {
      ctx.main.prepend(h("div", {class: "banner warn mb16"}, RB.icon("warn", 18), h("div", {class: "t"},
        h("div", null, `Job ${current.job} is running (run ${current.index} of ${current.of}).`),
        h("div", {class: "muted small"}, "Its progress shows here as its events arrive."))));
    }
    ctx.on(batch => { if (batch.some(ev => ev.type === "job_started")) RB.render(); });
  };
})();
