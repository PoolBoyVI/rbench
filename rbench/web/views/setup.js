// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Setup (design 3.13, 6): the nine wizard steps as a list with their state, and the chosen step's panel. Every step
// talks to POST /api/setup/<step> with {action, ...}; long actions (downloads, Play once) answer a task shown with
// its progress and Cancel; the flight check answers a job followed on the event stream.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;

  const STEP_IDS = ["welcome", "game", "runtimes", "capture", "runner", "profile", "save", "flight_check", "done"];
  const act = (step, body) => RB.api.post(`/api/setup/${RB.enc(step)}`, body || {});
  const stateIcon = state => ({done: "good", todo: "todo", optional: "info", blocked: "crit"}[state] || "info");

  function panel(index, count, title, sub, ...body) {
    return h("section", {class: "card"}, h("div", {class: "muted small"}, `Step ${index + 1} of ${count}`),
      h("h1", {class: "mt4"}, title), sub ? h("p", {class: "sub"}, sub) : null, body);
  }
  // A runner and build to start (Play once, flight check): the runners setup lists, as a select.
  // onPick() after another one was chosen.
  function runnerPicker(entries, label, onPick) {
    const options = [];
    for (const entry of entries || []) {
      for (const build of entry.builds || []) {
        const runner = RB.runner(entry.id);
        const info = RB.buildOf(runner, build);
        options.push([`${entry.id}|${build}`, `${entry.display_name || entry.id} ${info ? info.label : build}${build === entry.default_build ? " (default)" : ""}`]);
      }
    }
    const select = RB.select(label || "Runner and build", options.length ? options : [["", "no runner yet"]], options.length ? options[0][0] : "", onPick);
    select.pick = () => {
      if (!select.value) return null;
      const [runner, build] = select.value.split("|");
      return {runner, build};
    };
    return select;
  }

  // A copy of the data (step 1 starts one, and "Move" in Settings), shown on every step: while it runs, and afterwards
  // the newest one, until it is dismissed, when it failed or has something to say.
  const COPYING = {kind: "move", title: "Copying your data to another folder"};
  const copyPanels = (ctx, onDone) => {
    const running = RB.runningTaskPanels(ctx, ["move"], Object.assign({onDone}, COPYING));
    if (running.length) return running;
    const copies = [...RB.live.tasks.values()].filter(task => task.kind === "move");
    const newest = copies.sort((a, b) => b.ended - a.ended)[0];
    return RB.runningTaskPanels(ctx, ["move"], Object.assign({recentMs: 3600000, recentOf: task => task === newest
      && (task.status === "failed" || (task.status === "ok" && task.message))}, COPYING));
  };

  // ------------------------------------------------------------------ the steps' panels

  const PANELS = {};

  PANELS.welcome = async (ctx, box, info) => {
    const folderSlot = slot(), errorSlot = slot(), taskSlot = slot();
    const look = async () => draw(await act("welcome", {action: "check_paths"}));
    // After a choice or a copy only the folder's part and the list of the steps are drawn again: the page stays where
    // it is, with the folder's line in sight. The button that was pressed is gone, so the keys go to that line.
    const settled = async result => {
      try {
        if (result) draw(result); else await look();
        const line = folderSlot.children[0];
        line.setAttribute("tabindex", "-1");
        line.style.scrollMarginTop = "70px";                    // below the bar at the top of the window
        for (const part of [taskSlot, line]) part.scrollIntoView({block: "nearest"});
        if (!document.activeElement || document.activeElement === document.body) line.focus({preventScroll: true});
        await info.refresh();
      } catch (error) { RB.toastError(error); }
    };
    // What the old folder holds is copied first when it cannot stay there: a task, whose box says how it ended.
    const copied = () => settled();
    const chosen = result => {
      if (result.task) {
        fill(folderSlot);
        fill(taskSlot, RB.taskPanel(ctx, result.task, Object.assign({onDone: copied}, COPYING)));
        return;
      }
      RB.toast("good", `Data folder set to ${result.chosen}${result.made_private ? " (now private)" : ""}`);
      settled(result);
    };
    // A folder others may change is refused with what they may do; when rbench can give it the private permissions
    // (only you, SYSTEM and Administrators), it asks, then tries again with make_private.
    const failed = (error, title) => fill(errorSlot, RB.errorBox(error, title || "The data folder was not changed"));
    const choose = async path => {
      fill(errorSlot);
      try {
        chosen(await act("welcome", {action: "choose_data_dir", path}));
      } catch (error) {
        const extra = (error && error.extra) || {};
        if (extra.can_make_private) {
          const yes = await RB.confirm("Make this folder private?",
            "Other users of this PC can change this folder. rbench starts the runner programs kept in its data folder, so only you, SYSTEM and Administrators may change it.",
            "Make private and use", {extra: h("div", null, (extra.access || []).map(text => RB.statusLine("warn", text)),
              h("p", {class: "note mt8"}, "rbench replaces the folder's permissions: only you, SYSTEM and Administrators keep access, and everything inside takes them."))});
          if (!yes) { failed(error); return; }
          try {
            chosen(await act("welcome", {action: "choose_data_dir", path, make_private: true}));
          } catch (again) {
            failed(again);
          }
          return;
        }
        failed(error);
      }
    };
    const makePrivate = (folder, words, path) => RB.action(`Make the ${words} private`, async () => {
      const yes = await RB.confirm(`Make ${path} private?`, "rbench replaces the folder's permissions: only you, SYSTEM and Administrators keep access, and everything inside takes them.", "Make private");
      if (!yes) return;
      fill(errorSlot);
      try { draw(await act("welcome", {action: "make_private", folder})); RB.toast("good", `${path} is now private`); }
      catch (error) { failed(error, "This folder cannot be made private"); }
    }, "small");
    const draw = data => fill(folderSlot,
      data.ok ? RB.statusLine("good", "The data folder can be used", `${data.source === "default" ? "rbench's default folder" : "chosen folder"}: runs in ${data.runs_dir}, runner library in ${data.library_dir}. Plain ASCII, no spaces, short enough for the flight plugin${data.source === "default" ? "" : "; only you, SYSTEM and Administrators can change it"}.`)
        : RB.statusLine("crit", "The data folder cannot be used", data.breaks_rule
          ? `${data.problem}. Press "Use ${data.proposal}": rbench then keeps there what cannot stay where it is now, and takes along what you have already.`
          : `${data.problem}. ${(data.private_offer || []).length ? "Make it private here, or choose another folder." : `A new folder such as ${data.proposal} works.`}`),
      (data.folders || []).filter(f => (f.access || []).length).map(f => {
        const offer = (data.private_offer || []).find(o => o.folder === f.folder);
        return RB.statusLine("warn", f.words, f.access.join("; "), offer ? makePrivate(f.folder, f.words, offer.path) : null);
      }),
      h("div", {class: "row mt6 mb10"},
        data.breaks_rule ? RB.action(`Use ${data.proposal}`, () => choose(data.proposal), "primary") : null,
        RB.action("Choose another folder", async () => {
          const path = await RB.pickFolder("data_dir");
          if (path) await choose(path);
        }, "ghost")));
    fill(box, panel(info.index, info.count, "Welcome to rbench",
      "rbench flies the same camera route through the same title in several runners, records every frame and tells you which one is faster, and whether the difference is larger than the noise.",
      RB.statusLine("info", "rbench ships no game files", "You need your own copy of the game and runners you trust."),
      h("h3", {class: "mt12"}, "Before you start"),
      RB.statusLine("info", "A manual save made in free roam", "Saved in any runner, outside a mission. No such save yet? Step 7 starts a runner for you to play until free roam and save. No other program is needed."),
      RB.statusLine("info", "Graphics card", "Verified on NVIDIA cards. On AMD and Intel cards rbench uses preset b (the game's own upscaler) and marks results as not verified."),
      RB.statusLine("info", "Time", "Setup 10-15 minutes. One six-zone run with the warm lap takes about 19 minutes; 3 runners x 3 repeats about 3 hours."),
      h("h3", {class: "mt12"}, "Data folder"), folderSlot, errorSlot, taskSlot,
      RB.statusLine("info", "Your data stays here", "Nothing is sent anywhere. Downloads happen only when you ask: runners from GitHub or from a site you search or whose address you paste, app updates from GitHub, the Direct3D 12 runtime from Microsoft (NuGet), DLSS and Streamline from NVIDIA's GitHub.")));
    fill(taskSlot, copyPanels(ctx, copied));
    if (!RB.tasksRunning().some(task => task.kind === "move")) await look();
  };

  PANELS.game = async (ctx, box, info) => {
    const settings = await RB.api.get("/api/settings");
    const input = h("input", {type: "text", value: settings.game_exe || "", "aria-label": "Game executable", placeholder: "game_scarlett_master.exe"});
    const result = slot();
    const show = data => fill(result,
      data.ok ? [RB.statusLine("good", "64-bit Windows program", data.name),
                 RB.statusLine("good", "Build matches the route", "Image build stamp and image size match the build rbench's route was made for.")]
        : (data.problems || []).map(p => RB.statusLine("crit", p)),
      (data.warnings || []).map(w => RB.statusLine("warn", w)),
      data.saved !== undefined ? RB.statusLine("good", "Saved as the game file") : null);
    const check = async set => {
      try { show(await act("game", {action: set ? "set" : "check", path: input.value.trim()})); }
      catch (error) { fill(result, RB.errorBox(error, set ? "This file cannot be used" : "The file could not be checked")); }
    };
    fill(box, panel(info.index, info.count, "Game file", "Pick the game executable. rbench reads it, never changes it.",
      h("div", {class: "field"}, h("label", null, "Game executable"), h("div", {class: "input-row"}, input,
        RB.action("Browse", async () => {
          const path = await RB.pickFile("game_exe");
          if (path) { input.value = path; await check(false); }
        }))),
      h("div", {class: "row mb10"}, RB.action("Check", () => check(false), "ghost"), RB.action("Use this file", () => check(true), "primary")),
      result,
      RB.data.app && RB.data.app.fake ? h("p", {class: "note mt8"}, "Fake mode: the game file is not needed.") : null));
    if (input.value) await check(false);
  };

  const siteOf = source => {
    if (!source) return null;
    try { return new URL(source).hostname.replace(/^www\./, ""); } catch (_e) { return String(source); }
  };

  PANELS.runtimes = async (ctx, box, info) => {
    const data = await act("runtimes", {action: "status"});
    const taskSlot = slot(), tableSlot = slot(), leftSlot = slot(), earlierSlot = slot();
    const gpu = data.gpu || {};
    const itemsOf = answer => answer.items ? Object.entries(answer.items).map(([name, item]) => Object.assign({name}, item)) : [];
    const missing = list => list.filter(item => item.needed && !item.verified);
    const items = itemsOf(data), needed = missing(items);
    const drawTable = list => {
      const left = missing(list).length, skipped = list.filter(item => !item.needed).length;
      fill(leftSlot, list.length ? h("span", {class: "sub small"}, left ? `${left} of ${list.filter(item => item.needed).length} still to download`
        : skipped ? `Everything this graphics card needs is downloaded and verified (${list.length - skipped} of ${list.length}; the other${skipped === 1 ? " is" : "s are"} only for NVIDIA cards and ${skipped === 1 ? "was" : "were"} not downloaded)`
        : "Everything needed is downloaded and verified") : null);
      fill(tableSlot, list.length ? h("div", {class: "table-wrap mt10"}, h("table", {class: "compact"},
        h("thead", null, h("tr", null, h("th", null, "Runtime"), h("th", null, "Version"), h("th", null, "State"), h("th", null, "From and licence"))),
        h("tbody", null, list.map(item => h("tr", null, h("td", null, item.label || item.name), h("td", {class: "mono"}, item.version || "-"),
          h("td", {class: "state"}, !item.needed ? RB.badge("info", "not for this card, not downloaded") : item.verified ? RB.badge("good", "verified")
            : item.installed ? RB.badge("warn", "not verified") : RB.badge("todo", "not downloaded")),
          // The site's name is enough to read; the whole address is there on hover.
          h("td", {class: "sub small", title: item.source || ""}, [siteOf(item.source), item.license ? item.license.name : null].filter(Boolean).join(", ") || "-")))))) :
        RB.statusLine("info", data.fake ? "Fake mode: no runtime is needed" : "No runtime list", data.fake ? "The download below is simulated; use it to try the progress and Cancel." : null));
    };
    drawTable(items);
    // While a download runs, the table is read again after each line of its log: it never says less than the log.
    let asked = 0;
    ctx.on(batch => {
      if (!batch.some(ev => ev.type === "task_progress" && ev.data.line && (RB.live.tasks.get(ev.data.task) || {}).kind === "runtimes")) return;
      const turn = asked += 1;
      act("runtimes", {action: "status"}).then(now => { if (turn === asked && ctx.alive) drawTable(itemsOf(now)); }).catch(() => {});
    });
    const download = names => RB.action(data.fake ? "Download (simulated)" : names && names.length ? "Download" : "Download again", async () => {
      const list = items.filter(item => !names || names.includes(item.name));
      const ok = await RB.confirm("Download runtimes", "rbench downloads these files, checks each file's hash and signer and keeps them in its library.",
        "Download", {extra: h("div", null, list.map(item => RB.statusLine("info", `${item.label || item.name} ${item.version || ""}`,
          `${item.source || ""}${item.license ? ", licence " + item.license.name : ""}${item.bytes ? ", " + RB.bytes(item.bytes) : ""}`)),
          data.fake ? h("p", {class: "note mt8"}, "Fake mode: the download is simulated; nothing is fetched.") : null)});
      if (!ok) return;
      const answer = await act("runtimes", {action: "download", names: names && names.length ? names : null});
      for (const task of RB.live.tasks.values()) if (task.kind === "runtimes" && task.status === "failed") RB.dismissTask(task.id);
      // The box of a download that failed goes, that of one that still runs stays.
      fill(earlierSlot, RB.runningTaskPanels(ctx, ["runtimes"]).filter(box => box.getAttribute("data-task") !== answer.task));
      fill(taskSlot, RB.taskPanel(ctx, answer.task, {kind: "runtimes", title: "Runtime download",
        onDone: () => ctx.later(300, () => RB.views.setup.reload())}));
    }, names && names.length ? "primary" : "");
    fill(box, panel(info.index, info.count, "Runtimes",
      "The runners need runtime libraries. rbench downloads the exact versions they were built for and checks each file's hash and signer.",
      RB.statusLine(gpu.vendor === "nvidia" ? "good" : gpu.vendor && gpu.vendor !== "unknown" ? "warn" : "info",
        `Graphics card: ${gpu.name || "not identified"}`,
        `${gpu.vendor === "nvidia" ? "Direct3D 12, DLSS and Streamline are needed" : "Direct3D 12 is needed"}; default preset ${data.preset || "-"}.${data.note ? " " + data.note + "." : ""}`),
      // The download and its progress come first; the list below is one short line per runtime.
      h("div", {class: "row mt6"}, download(needed.map(item => item.name)), leftSlot),
      taskSlot,
      // A download that failed says why here, also after the page was drawn again at its end.
      fill(earlierSlot, RB.runningTaskPanels(ctx, ["runtimes"],
        {recentMs: 60000, recentOf: task => task.status === "failed"})),
      tableSlot,
      h("p", {class: "note mt10"}, "Licences are shown before the download. Nothing is downloaded without your yes; Cancel stops a download. Third-party frame-generation unlockers are never downloaded.")));
  };

  PANELS.capture = async (ctx, box, info) => {
    const result = slot();
    // status answers {ready, presentmon, leftover_session}; the test (capture.check_now) {ok, hello: {presentmon}}.
    const show = answer => {
      const data = RB.captureResult(answer);
      fill(result, RB.statusLine(data.ok ? "good" : "crit", data.ok ? (data.tested ? "Capture test passed" : "Capture ready") : (data.tested ? "Capture test failed" : "Capture not ready"),
        [data.detail, data.presentmon ? `PresentMon ${data.presentmon.version || "?"}` : null,
         data.leftover_session === undefined ? null : data.leftover_session ? "a leftover capture session exists" : "no leftover capture session"].filter(Boolean).join(", ")));
    };
    fill(box, panel(info.index, info.count, "Frame capture",
      "rbench records frame times with PresentMon (bundled, signed by Intel). Recording needs administrator rights, so Windows asks once per rbench session. Only PresentMon runs with those rights.",
      h("div", {class: "row mt6 mb12"}, RB.action("Test capture", async () => {
        try { show(await act("capture", {action: "test"})); } catch (error) { fill(result, RB.errorBox(error, "The capture test failed")); }
      }, "primary")), result));
    show(await act("capture", {action: "status"}));
  };

  PANELS.runner = async (ctx, box, info) => {
    // A task goes on when the dialog it was started in is closed: its box, with Cancel, is here then, and at its end
    // the runner, or why there is none. While a dialog is open it says that itself.
    const kinds = ["download", "unpack", "build"], tasksSlot = slot();
    const showTasks = () => fill(tasksSlot, RB.runningTaskPanels(ctx, kinds,
      {recentMs: 60000, recentOf: task => task.status !== "ok"}));
    const ended = () => [...RB.live.tasks.values()]
      .filter(task => kinds.includes(task.kind) && task.status !== "running").length;
    const before = ended();
    ctx.on(batch => {
      if (document.getElementById("modalBack").classList.contains("open")) return;
      if (ended() !== before) RB.views.setup.reload();
      else if (batch.some(ev => ev.type === "closed" || ev.type === "task_started")) showTasks();
    });
    const data = await act("runner", {action: "status"});
    const names = (data.runners || []).map(r => r.display_name || r.id);
    fill(box, panel(info.index, info.count, "First runner", "Add the runners you want to compare. You can add more later.",
      h("div", {class: "grid g3"}, [["pick", "Pick program", "Choose a runner .exe you already have, or a game that is running now."],
        ["release", "Download release", "Paste the address of a runner's repository, on GitHub or on a site like codefloe.com; rbench downloads the newest release and checks it as far as it can."],
        ["source", "Build from source", "Paste a repository URL; rbench builds it with your installed tools."]].map(([tab, title, text]) =>
        h("button", {type: "button", class: "card pick", onclick: () => RB.openAddRunner(tab, () => RB.views.setup.reload())},
          h("h2", null, title), h("p", {class: "sub small mt6"}, text)))),
      h("p", {class: "sub mt12"}, names.length ? `Added: ${names.join(", ")}.` : "No runner yet."),
      tasksSlot));
    showTasks();
  };

  PANELS.profile = async (ctx, box, info) => {
    const data = await act("profile", {action: "scan"});
    const taskSlot = slot(), result = slot(), nvidiaSlot = slot();
    const picker = runnerPicker(data.runners, "Runner to play once", () => offer());
    const offer = () => {
      const pick = picker.pick();
      fill(nvidiaSlot, pick ? RB.nvidiaLine(pick.runner, pick.build) : null);
    };
    offer();
    const active = data.active;
    fill(box, panel(info.index, info.count, "Title profile",
      "The game asks for its terms and brightness on the first start. rbench needs a profile in which you answered them yourself.",
      active ? RB.statusLine((data.active_problems || []).length ? "warn" : "good", "Profile snapshot in use",
        [`version ${active.version || "?"}`, active.utc ? [", saved ", RB.time(active.utc)] : null,
         (data.active_problems || []).length ? `, ${data.active_problems.join("; ")}` : null]) : null,
      active && (active.motion_blur !== undefined || active.sharpen !== undefined) ? RB.kv([["Motion blur", RB.fmt(active.motion_blur, 0)], ["Sharpening", RB.fmt(active.sharpen, 1)]], "mt10") : null,
      (data.containers || []).length ? h("div", {class: "mt10"}, h("h3", null, "Profiles found"), data.containers.map(c =>
        RB.statusLine((c.problems || []).length ? "warn" : "info", `Settings profile${c.version ? ", version " + c.version : ""}${c.runner ? " in the " + RB.nameOf(c.runner) + " data folder" : ""}`,
          [c.utc ? ["saved ", RB.time(c.utc)] : null, c.utc && (c.problems || []).length ? ", " : null,
           (c.problems || []).join("; ")],
          RB.action("Use", async () => {
            try { await act("profile", {action: "use", path: c.path}); RB.toast("good", "Profile snapshot taken; your folder was only read"); RB.views.setup.reload(); }
            catch (error) { fill(result, RB.errorBox(error, "This profile cannot be used")); }
          }, "small")))) : RB.statusLine("info", "No profile found", data.help),
      result,
      h("p", {class: "note mt10"}, "No profile yet? \"Play once\" starts a runner normally (no benchmark, no hook, a fresh data folder): accept the terms, set brightness, quit."),
      RB.statusLine("info", "Some runners open a box of their own at their first start", "For example about an NVIDIA setting they need. Read it and answer it there. If its button does not work, quit the runner and press \"Apply NVIDIA profile\" (Runners, \"Builds\" on its card). If that does not help and the box names a command, run that command yourself: the user guide says how, under Troubleshooting."),
      nvidiaSlot,
      h("div", {class: "row mt10"}, picker, RB.action("Play once", async () => {
        const pick = picker.pick();
        if (!pick) { RB.toast("warn", "Add a runner first (step 5)"); return; }
        const answer = await act("profile", {action: "play", runner: pick.runner, build: pick.build});
        fill(taskSlot, RB.taskPanel(ctx, answer.task, {kind: "play", title: "Play once (profile)", onDone: record => {
          const res = record && record.result;
          if (res && res.snapshot) RB.toast("good", "Profile snapshot taken from the played folder");
          else if (res && res.problem) RB.toast("warn", res.problem);
          // A refusal or a failure stays on show in its box.
          if (record && record.status === "ok") ctx.later(500, () => RB.views.setup.reload());
        }}));
      })),
      taskSlot, RB.runningTaskPanels(ctx, ["play"])));
  };

  function slotTable(slots, onPick) {
    // Never suggested: an autosave, a brand-new save, a broken slot, and the played-on copy of a save that a
    // "Play once" started from (choosing it by accident would replace the benchmark save with a changed one). A slot
    // made with a runner of rbench comes before the newest of another launcher, which may stand in a mission.
    const good = slots.filter(s => !s.autosave && !s.warning && !s.played_copy && !(s.problems || []).length);
    let chosen = good.find(s => !["chosen", "found"].includes(s.source)) || good[0] || null;
    const warned = h("div", {class: "mt10"});
    const pick = s => { chosen = s; fill(warned, s && s.warning ? RB.statusLine("warn", "Brand-new save", s.warning) : null); onPick(s); };
    const rows = slots.map((s, i) => {
      const radio = h("input", {type: "radio", name: "slot", "aria-label": s.title || s.container});
      if (s === chosen) radio.checked = true;
      radio.addEventListener("change", () => pick(s));
      const note = (s.problems || []).length ? s.problems.join("; ") : s.played_copy ? "a played-on copy of another save" : s.warning ? "brand new: do not use" : s.autosave ? "autosave: often a mission checkpoint, poor choice" : "";
      return h("tr", {class: "click", onclick: ev => { if (ev.target !== radio) { radio.checked = true; pick(s); } }},
        h("td", null, radio), h("td", null, s.title || s.container), h("td", {class: "sub"}, RB.time(s.utc)),
        h("td", {class: "sub small break"}, s.source === "play"
          ? `Play once folder${s.runner ? " of " + RB.nameOf(s.runner) : ""}${s.play_start === "benchmark" ? ", started from the benchmark save" : s.play_start === "folder" ? ", started from a folder's save" : ""}`
          : s.runner ? `${RB.nameOf(s.runner)} data` : s.folder),
        h("td", {class: "sub small"}, note), h("td", {class: "mono small"}, s.version || "")) ;
    });
    if (chosen) pick(chosen);
    return h("div", null, h("div", {class: "table-wrap"}, h("table", null, h("thead", null, h("tr", null, h("th", null, ""), h("th", null, "Slot"),
      h("th", null, "Saved"), h("th", null, "Found in"), h("th", null, "Note"), h("th", null, "Version"))), h("tbody", null, rows))), warned);
  }

  PANELS.save = async (ctx, box, info) => {
    const data = await act("save", {action: "scan"});
    const slots = data.slots || [];
    let chosen = null;
    const result = slot(), taskSlot = slot(), played = slot();
    const picker = runnerPicker(data.runners, "Runner to play once");
    const useSlot = async s => {
      if (!s) { RB.toast("warn", "Pick a save slot first"); return; }
      try {
        await act("save", {action: "use", folder: s.folder, container: s.container});
        RB.toast("good", "Save snapshot taken");
        RB.views.setup.reload();
      } catch (error) { fill(result, RB.errorBox(error, "This slot cannot be used")); }
    };
    const playForSave = RB.action("Play once to make a save", async () => {
      const pick = picker.pick();
      if (!pick) { RB.toast("warn", "Add a runner first (step 5)"); return; }
      const answer = await act("save", {action: "play", runner: pick.runner, build: pick.build});
      fill(taskSlot, RB.taskPanel(ctx, answer.task, {kind: "play", title: "Play once (save)", onDone: record => {
        const res = (record && record.result) || {};
        const found = res.slots || [];
        let pickedSlot = null;
        fill(played, h("h3", {class: "mt12"}, "Slots in the played folder"),
          found.length ? [slotTable(found, s => { pickedSlot = s; }), h("div", {class: "row mt10"},
            RB.action("Use this slot", () => useSlot(pickedSlot), "primary"))]
            : RB.statusLine("warn", res.message || "No usable save slot was found in the folder of this play", res.help || data.help));
      }}));
    });
    // A save from somewhere else (a friend's, a download, a backup): pick its folder, then one of its slots.
    const imported = slot();
    const importSave = RB.action("Import a save from a folder", async () => {
      const path = await RB.pickFolder("data_folder");
      if (!path) return;
      try {
        const found = await act("save", {action: "import", folder: path});
        let pickedSlot = null;
        fill(imported, h("h3", {class: "mt12"}, "Slots in the folder you picked"),
          slotTable(found.slots || [], s => { pickedSlot = s; }),
          h("div", {class: "row mt10"}, RB.action("Use this slot", () => useSlot(pickedSlot), "primary")));
      } catch (error) { fill(imported, RB.errorBox(error, "No save could be imported from that folder")); }
    }, "ghost");
    // The ready-made save of this build: one small download, checked against the hash rbench was built with.
    const ready = data.ready_made || {};
    const readySlot = slot();
    const useReady = RB.action("Use the ready-made save", async () => {
      try {
        const answer = await act("save", {action: "ready_made"});
        fill(readySlot, RB.taskPanel(ctx, answer.task, {kind: "download", title: "Ready-made save", onDone: record => {
          if (record && record.status === "ok") { RB.toast("good", "The ready-made save is in use"); RB.views.setup.reload(); }
        }}));
      } catch (error) { fill(readySlot, RB.errorBox(error, "The ready-made save could not be fetched")); }
    }, "primary");
    const active = data.active;
    fill(box, panel(info.index, info.count, "Benchmark save",
      "Every pass teleports to its zone, so any save that loads into free roam works. Pick a manual save made outside a mission. Use the same snapshot for every run you compare.",
      active ? RB.statusLine((data.active_problems || []).length ? "warn" : "good", "Save snapshot in use",
        [active.title || active.container, active.kind === "bundled" ? "ready-made" : active.kind ? RB.words(active.kind) : null, (data.active_problems || []).join("; ")].filter(Boolean).join(", ")) : null,
      ready.available ? h("div", {class: "banner mt12"}, RB.icon("info", 18), h("div", {class: "t"},
        h("div", null, "Not far into the game yet? Use the ready-made save: it loads straight into the open world."),
        h("div", {class: "muted small"}, `${ready.title ? "\"" + ready.title + "\", " : ""}${ready.bytes ? RB.bytes(ready.bytes) + ", " : ""}downloaded from the project's page on GitHub and checked before use. Everyone who uses it starts from the same place, which makes results easier to compare.`)),
        useReady) : null,
      readySlot,
      slots.length ? slotTable(slots, s => { chosen = s; }) : null,
      data.looking ? h("p", {class: "small mt8"}, "rbench is still looking for saves on this PC. If yours is missing, "
        + "open this step again in a moment.") : null,
      // Only while no benchmark save is in use: with one in use, slots that are all "do not use" are no problem.
      !data.usable && !active ? h("div", {class: "banner mt12"}, RB.icon("info", 18), h("div", {class: "t"},
        h("div", null, "No usable save? rbench needs a manual save made in free roam, outside a mission."),
        h("div", {class: "muted small"}, "\"Play once to make a save\" starts a runner normally: play until free roam, save in the pause menu, quit. The new slot then appears here. Or import a save you have from somewhere else: pick the folder that holds its 7952987A folder."))) : null,
      result,
      h("div", {class: "row mt14"}, slots.length ? RB.action("Use this slot", () => useSlot(chosen), "primary") : null, picker, playForSave, importSave),
      imported, taskSlot, played, RB.runningTaskPanels(ctx, ["play"])));
  };

  PANELS.flight_check = async (ctx, box, info) => {
    const data = await act("flight_check", {action: "status"});
    const runnerData = await act("runner", {action: "status"});
    const picker = runnerPicker((runnerData.runners || []).filter(r => (r.builds || []).length), "Runner for the flight check");
    const live = slot(), result = slot(), lastSlot = slot();
    const follow = jobId => {
      fill(lastSlot);
      const draw = () => {
        const job = RB.live.job;
        if (!job || job.id !== jobId) { fill(live, RB.statusLine("busy", "Flight check starting")); return; }
        const run = job.current;
        const lines = [];
        if (run) {
          lines.push(RB.statusLine(run.started ? "good" : "busy", run.started ? "Runner started" : "Starting the runner"));
          if (run.world || run.loading) lines.push(RB.statusLine(run.world ? "good" : "busy", run.world ? `World reached in ${RB.fmt(run.world.seconds, 1)} s` : "Loading"));
          for (const p of run.passes.values()) {
            lines.push(RB.statusLine(p.phase === "finished" ? "good" : "busy", `Zone ${p.zone} ${p.name || ""}`, p.phase === "finished" ? `${RB.fmt(p.flight_s, 1)} s flown` : RB.words(p.phase)));
          }
          if (run.finished) lines.push(RB.statusLine(run.finished.verdict === "invalid" || run.finished.status !== "complete" ? "crit" : "good",
            `Flight check ${run.finished.status === "complete" ? RB.words(run.finished.verdict) : RB.words(run.finished.status)}`, run.errors.map(e => e.message).join("; ")));
        }
        fill(live, h("div", {class: "row between mb6"}, h("b", null, job.status === "running" ? "Flight check running" : "Flight check finished"),
          h("div", {class: "row"}, RB.button("Open in Run", () => RB.go("run"), "ghost small"),
            job.done.length ? RB.button("Open run", () => RB.go("results", job.done[0].id), "ghost small") : null)), lines);
        if (job.status !== "running" && !lastSlot.dataset.done) {
          lastSlot.dataset.done = "1";
          ctx.later(400, () => act("flight_check", {action: "status"}).then(s => {
            if (s.state === "done") RB.toast("good", "Flight check passed");
            fill(lastSlot, lastLine(s));
            return info.refresh();                          // the step's tick in the list
          }).catch(() => {}));
        }
      };
      draw();
      ctx.on(batch => { if (batch.some(ev => ev.job === jobId)) draw(); });
    };
    const lastLine = status => {
      const last = (status.runs || [])[0], counts = status.state === "done";
      return last ? RB.statusLine(counts ? "good" : "crit",
        `Last flight check: ${RB.words(last.status && last.status !== "complete" ? last.status : last.verdict || "done")}`,
        [RB.time(last.id || last.created_utc), `, ${RB.nameOf(last.runner)}${counts ? "" : ". It does not count: open the run to see why, then run the check again."}`],
        last.id ? RB.button("Open run", () => RB.go("results", last.id), "ghost small") : null) :
        RB.statusLine(status.state === "done" ? "good" : "info", status.state === "done" ? "Flight check passed" : "Not checked yet");
    };
    // A check goes on when the page is left or loaded again: it is followed on, by the job that runs now.
    const running = RB.live.job ? RB.jobRunning() && RB.live.job.id : ((RB.data.app || {}).busy || {}).job;
    if (running && (data.runs || []).some(run => run.job === running
        && ["preparing", "prepared", "running"].includes(run.status))) follow(running);
    else fill(lastSlot, lastLine(data));
    fill(box, panel(info.index, info.count, "Flight check",
      "One short flight in zone 1 checks the hook, the plugin, the save and the capture. About 3 minutes. The first flight of a new runner can take 20 minutes or more, because its shaders are built first; if that flight does not count, run the check again.",
      h("div", {class: "row mb10"}, picker, RB.action("Run flight check", async () => {
        const pick = picker.pick();
        if (!pick) { RB.toast("warn", "Add a runner first (step 5)"); return; }
        try {
          const answer = await act("flight_check", {action: "run", runner: pick.runner, build: pick.build});
          fill(result);
          follow(answer.job);
        } catch (error) { fill(result, RB.errorBox(error, "The flight check could not start")); }
      }, "primary")),
      result, live, lastSlot));
  };

  PANELS.done = async (ctx, box, info, steps) => {
    const missing = steps.filter(s => s.required && s.state !== "done" && s.id !== "done");
    const result = slot();
    fill(box, panel(info.index, info.count, "Done", missing.length ? "A few required steps are still open." : "rbench is ready.",
      missing.map(s => RB.statusLine(stateIcon(s.state), s.title, s.detail, RB.button("Open", () => RB.go("setup", s.id), "ghost small"))),
      result,
      h("div", {class: "row mt12"},
        RB.action("Finish", async () => {
          try {
            await act("done", {action: "finish"});
            await RB.refreshState();
            RB.toast("good", "Setup finished");
            RB.go("home");
          } catch (error) { fill(result, RB.errorBox(error, "The setup cannot finish yet")); }
        }, "primary"),
        RB.button("Run a benchmark", () => RB.go("run")),
        RB.button("Add more runners", () => RB.openAddRunner("pick"), "ghost"),
        RB.data.app && RB.data.app.setup_done ? RB.action("Mark setup as not done", async () => {
          await act("done", {action: "reset"}); await RB.refreshState(); RB.views.setup.reload();
        }, "ghost") : null)));
  };

  // ------------------------------------------------------------------ the screen

  let current = null;
  RB.views.setup = async ctx => {
    const data = await RB.api.get("/api/setup");
    let steps = data.steps || [];
    const ids = steps.map(s => s.id);
    let id = ctx.route.parts[0];
    if (!ids.includes(id)) {
      const open = steps.find(s => s.required && s.state !== "done" && s.id !== "done") ||
        steps.find(s => s.state === "todo" && s.id !== "done");
      id = open ? open.id : "done";
    }
    const index = Math.max(0, ids.indexOf(id));
    const step = steps[index] || {id, title: id};
    const box = slot();
    current = ctx;
    const list = h("ol", {class: "steps"});
    const drawList = () => fill(list, steps.map((s, i) => h("li", null, h("button", {type: "button",
      "aria-current": i === index ? "step" : null, onclick: () => RB.go("setup", s.id)},
      s.state === "done" ? RB.icon("good", 22) : h("span", {class: "num-c"}, String(i + 1)), h("span", {class: "flex1"}, s.title),
      s.state === "optional" ? h("span", {class: "tag"}, "optional") : s.state === "blocked" ? h("span", {class: "tag warn"}, "blocked")
        : s.state === "todo" && s.required ? h("span", {class: "tag"}, "to do") : null))));
    drawList();
    // The states once more, without the step beside them: what is typed there stays, and the keys where they are.
    const refresh = async () => {
      steps = (await RB.api.get("/api/setup")).steps || [];
      const at = [...list.children].findIndex(item => item.contains(document.activeElement));
      drawList();
      if (at >= 0) list.children[at].children[0].focus({preventScroll: true});
    };
    // A copy that ends while another step is open: only "Done" shows what is missing.
    const copied = record => {
      if (!record || record.status !== "ok") return;
      if (step.id === "done") RB.views.setup.reload(); else refresh().catch(RB.toastError);
    };
    const next = ids[Math.min(ids.length - 1, index + 1)];
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Setup"), h("div", {class: "sub"},
        data.setup_done ? "The setup is finished. Every step can be revisited from here." : "Shown on the first start. Every step can be revisited from here.")),
        data.fake ? RB.badge("info", "fake mode: steps 2-4, 6 and 7 are optional") : null),
      h("div", {class: "grid gsetup"}, h("section", {class: "card tight"}, list),
        h("div", null, step.state === "blocked" && step.detail ? h("div", {class: "banner warn mb12"}, RB.icon("warn", 18), h("div", {class: "t"}, step.detail)) : null,
          step.id === "welcome" ? null : h("div", {class: "tasks"}, copyPanels(ctx, copied)), box,
          h("div", {class: "row between mt14"},
            RB.button("Back", () => RB.go("setup", ids[Math.max(0, index - 1)]), "", {disabled: index === 0}),
            h("div", {class: "row"},
              step.skip ? RB.action("Skip (not checked)", async () => {
                await act(step.id, {action: "skip"});
                RB.go("setup", next);
              }, "ghost") : null,
              step.id !== "done" ? RB.button("Next", () => RB.go("setup", next), "primary") : null)))));
    try {
      await PANELS[step.id](ctx, box, {index, count: steps.length, refresh}, steps);
    } catch (error) {
      fill(box, RB.errorBox(error, `${step.title || "This step"} could not be shown`));
    }
  };
  RB.views.setup.reload = () => {
    if (current && current.alive && RB.route().tab === "setup") RB.render();
  };
})();
