// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Settings (design 6): folders (moved as a task with Cancel), frame capture, the flight hook, VISE and runtimes,
// run defaults, runner rights, updates, privacy, logs and diagnostics. Changes apply at once
// (PUT /api/settings with only the changed part).
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;

  const row = (label, value, action) => h("div", {class: "check"}, h("div", {class: "t"}, h("div", null, label),
    value instanceof Node ? value : h("div", {class: "muted small break"}, value)), action || null);
  const card = (title, ...body) => h("section", {class: "card"}, h("h3", null, title), body);
  const put = async change => {
    try {
      const saved = await RB.api.put("/api/settings", change);
      RB.toast("good", "Saved");
      return saved;
    } catch (error) { RB.toastError(error); return null; }
  };

  function foldersCard(ctx, paths, tasksSlot) {
    const move = what => RB.action("Move", async () => {
      const ok = await RB.confirm(`Move the ${what === "runs" ? "runs" : "runner library"} folder?`,
        "Choose the new folder next. rbench copies everything there, checks the copy and then moves the old folder to the "
          + "Recycle Bin: empty that to get the space back. It runs as a task you can cancel; no job can run meanwhile.",
        "Choose folder");
      if (!ok) return;
      const answer = await RB.api.post("/api/data/move", {what});
      if (!answer.task) { RB.toast("info", "No folder was chosen"); return; }
      tasksSlot.prepend(RB.taskPanel(ctx, answer.task, {kind: "move", title: `Moving the ${what} folder`, onDone: () => ctx.later(500, RB.render)}));
    });
    // Explorer on one of rbench's folders (the window's host bridge; nothing opens in a plain browser session).
    const open = (folder, label) => RB.action(label || "Open", async () => {
      try { await RB.api.post("/api/setup/welcome", {action: "open_folder", folder}); }
      catch (error) { RB.toast(error.code === "not_found" ? "info" : "crit", RB.errorText(error)); }
    }, "ghost", {"aria-label": `Open the ${folder} folder`});
    const sizes = paths.sizes || {};
    const size = key => RB.num(sizes[key]) ? `, ${RB.bytes(sizes[key])}` : "";
    const makePrivate = (folder, path) => RB.action("Make private", async () => {
      const ok = await RB.confirm(`Make ${path} private?`, "rbench replaces the folder's permissions: only you, SYSTEM and Administrators keep access, and everything inside takes them.", "Make private");
      if (!ok) return;
      try {
        await RB.api.post("/api/setup/welcome", {action: "make_private", folder});
        RB.toast("good", `${path} is now private`);
        RB.render();
      } catch (error) { RB.toastError(error); }
    }, "small");
    const rule = paths.ok ? RB.badge("good", "ok") : RB.badge("crit", "breaks the rule");
    return card("Folders",
      row("Data folder", `${paths.data_dir || "-"}${size("data")}`, open("data")),
      row("Runs folder", `${paths.runs_dir || "-"}${size("runs")}`, h("div", {class: "row"}, open("runs"), move("runs"))),
      row("Runner library", `${paths.library_dir || "-"}${size("library")}`, h("div", {class: "row"}, open("library"), move("library"))),
      row("Snapshots", `${paths.snapshots_dir || "-"}${size("snapshots")}`, open("snapshots")),
      // Where they are is a question only when a folder was chosen: step 1 of the setup may have placed them there.
      paths.source === "chosen" ? row("Main saves", `${paths.play_dir}${size("play")}`, open("play")) : null,
      row("Path rule", paths.ok ? "plain ASCII, no spaces, at most 120 characters (the engine's and the flight plugin's rule); a folder you chose can be changed only by you, SYSTEM and Administrators" : `${paths.problem}.${paths.breaks_rule ? " Step 1 of the setup offers a folder that works." : ""}`, rule),
      (paths.folders || []).filter(f => (f.access || []).length).map(f => {
        const offer = (paths.private_offer || []).find(o => o.folder === f.folder);
        return RB.statusLine("warn", f.words, f.access.join("; "), offer ? makePrivate(f.folder, offer.path) : null);
      }),
      row("Setup", "the wizard's steps: data folder, game file, runtimes, capture, runners, profile and save", RB.button("Run setup again", () => RB.go("setup"), "ghost")));
  }

  function captureCard(settings, capture) {
    const result = slot();
    const backend = RB.select("Capture backend", [["auto", "Automatic"], ["broker", "Helper (administrator prompt)"], ["direct", "Direct (rbench runs as administrator)"]],
      (settings.capture && settings.capture.backend) || "auto", value => put({capture: {backend: value}}));
    const pm = capture.presentmon || {};
    return card("Frame capture",
      row("Backend", `Now: ${capture.backend || "-"}. ${capture.detail || ""}`, backend),
      row("PresentMon", [pm.version, pm.signature ? `signature ${pm.signature}` : null, pm.sha256_ok === true ? "hash checked" : pm.sha256_ok === false ? "hash differs" : null].filter(Boolean).join(", ") || "-",
        RB.action("Test", async () => {
          try {
            // The test answers as capture.check_now: {ok, hello: {presentmon}, detail}.
            const answer = RB.captureResult(await RB.api.post("/api/capture/test"));
            fill(result, RB.statusLine(answer.ok ? "good" : "crit", answer.ok ? "Capture test passed" : "Capture test failed",
              [answer.detail, answer.presentmon ? `PresentMon ${answer.presentmon.version || "?"}` : null].filter(Boolean).join(", ")));
          } catch (error) { fill(result, RB.errorBox(error, "The capture test failed")); }
        })),
      row("Leftover capture session", capture.leftover_session ? "a capture session of an earlier run is still open" : "none",
        capture.leftover_session ? RB.action("Clean up", async () => {
          const answer = await RB.api.post("/api/capture/cleanup");
          RB.toast("good", answer && answer.detail ? answer.detail : "Cleaned up");
          RB.render();
        }) : null),
      result);
  }

  function runtimeLines(items) {
    return Object.entries(items || {}).map(([name, item]) => RB.statusLine(!item.needed ? "info" : item.verified ? "good" : item.installed ? "warn" : "todo",
      `${item.label || name} ${item.version || ""}`, `${!item.needed ? "not needed on this card" : item.verified ? "verified" : item.detail || (item.installed ? "not verified" : "not installed")}${item.signer ? ", signer " + item.signer : ""}`));
  }

  function flightCard(ctx, hook, vise, runtimes, fake, tasksSlot) {
    const hookSlot = slot(), rtSlot = slot();
    const drawHook = data => fill(hookSlot, row("Hook pack", data.ok ? `version ${data.version || "?"}, ${Object.keys(data.files || {}).length} files, hashes verified` : (data.problems || []).join("; ") || "not verified",
      RB.action("Verify", async () => { drawHook(await RB.api.post("/api/hook/verify")); RB.toast(data.ok ? "good" : "info", "Hook pack checked"); })));
    drawHook(hook);
    const drawRuntimes = items => fill(rtSlot, h("div", {class: "check"}, h("div", {class: "t"}, h("div", null, "Runtimes"),
      h("div", {class: "mt4"}, runtimeLines(items))), h("div", {class: "row"},
      RB.action("Verify", async () => { drawRuntimes(await RB.api.post("/api/runtimes/verify")); RB.toast("good", "Runtimes checked"); }),
      RB.action(Object.values(items || {}).some(item => item.needed && item.installed) ? "Download again" : "Download", async () => {
        const list = Object.entries(items || {}).filter(([, item]) => item.needed);
        const again = list.some(([, item]) => item.installed);
        const ok = await RB.confirm(again ? "Download the runtimes again?" : "Download the runtimes?", again ? "rbench downloads them, checks each file's hash and signer and replaces the copies in its library." : "rbench downloads them, checks each file's hash and signer and keeps them in its library.", "Download",
          {extra: h("div", null, list.map(([name, item]) => RB.statusLine("info", item.label || name, `${item.license ? "licence " + item.license.name : ""}${item.hosts ? ", from " + item.hosts.join(", ") : ""}`)),
            fake ? h("p", {class: "note"}, "Fake mode: the download is simulated.") : null)});
        if (!ok) return;
        const answer = await RB.api.post("/api/runtimes/install", {names: list.map(([name]) => name)});
        tasksSlot.prepend(RB.taskPanel(ctx, answer.task, {kind: "runtimes", title: "Runtime download"}));
      }, "ghost"))));
    drawRuntimes(runtimes);
    return card("Flight",
      hookSlot,
      row("VISE fallback", vise.installed ? `VISE ${vise.version}${vise.verified ? ", verified" : ", not verified"}` : `not downloaded (VISE ${vise.version || ""}, MIT)`,
        vise.installed && vise.verified ? RB.badge("good", "installed") : RB.action("Download", async () => {
          const ok = await RB.confirm("Download VISE?", `rbench downloads VISE ${vise.version || ""} from GitHub and checks its SHA-256. It is used only when you pick the VISE fallback.`, "Download",
            {extra: fake ? h("p", {class: "note"}, "Fake mode: the download is simulated.") : null});
          if (!ok) return;
          const answer = await RB.api.post("/api/vise/install");
          tasksSlot.prepend(RB.taskPanel(ctx, answer.task, {kind: "vise", title: "VISE download", onDone: () => ctx.later(500, RB.render)}));
        })),
      rtSlot);
  }

  function runsCard(settings) {
    const d = settings.defaults || {};
    const zones = d.zones || "all";
    return card("Runs",
      row("Preset", "the preset a new job starts with", RB.select("Default preset", [["", "by graphics card"]].concat(RB.PRESETS.map(p => [p.name, `${p.name}: ${p.title.split(",")[0]}...`])), d.preset || "",
        value => put({defaults: {preset: value || null}}))),
      row("Repeats", "runs of each runner build per job", RB.select("Default repeats", [1, 2, 3, 4, 5, 7, 10].map(n => [String(n), String(n)]), String(d.repeats || 3), value => put({defaults: {repeats: Number(value)}}))),
      row("Zones", zones === "all" ? "all six zones" : `zones ${zones}`, RB.select("Default zones", [["all", "all"], ["1", "1 (short check)"], ["1,2,3", "1-3"]].concat(zones !== "all" && !["1", "1,2,3"].includes(zones) ? [[zones, zones]] : []), zones,
        value => put({defaults: {zones: value}}))),
      row("Order", "interleaved spreads slow drift over every runner", RB.select("Default order", [["interleaved", "Interleaved"], ["grouped", "Grouped by runner"]], d.order || "interleaved", value => put({defaults: {order: value}}))),
      row("Warm lap", "fly the zones once before measuring", RB.switchEl("Warm lap", d.warm !== false, value => put({defaults: {warm: value}}))),
      h("details", {class: "mt8"}, h("summary", {class: "sub"}, "Advanced"),
        row("Input", "how the flight is driven", RB.select("Input method", [["keys", "virtual controller (keys)"], ["script", "flight script"]], d.input || "keys", value => put({defaults: {input: value}}))),
        row("Flight hook", "hook pack (default) or the VISE fallback", RB.select("Flight hook", [["shvi", "Hook pack"], ["vise", "VISE"]], d.provider || "shvi", value => put({defaults: {provider: value}}))),
        row("Runner rights", "Standard rights (default). Matters only when rbench itself runs as administrator; the NVIDIA runner profile is applied per runner in Runners.",
          // The values are the server's own (config.RUNNER_RIGHTS): "inherit" starts a runner with the app's rights.
          RB.select("Runner rights", [["standard", "Standard rights"], ["inherit", "The app's rights"]],
            (settings.advanced && settings.advanced.runner_rights) || "standard",
            value => put({advanced: {runner_rights: value}})))));
  }

  const RUNNERS_LOOK = "no update known; with the switch above on, rbench looks when it starts, if the last look is "
    + "over 6 hours old";

  function updatesCard(ctx, settings, app, runners) {
    const result = slot();
    const updates = settings.updates || {};
    const runnerUpdates = runners.filter(r => r.update && r.update.available).length;
    const showUpdate = data => fill(result, data.available && !data.in_app
      // The notice alone: rbench says there is a new version and where to get it; the user installs it.
      ? RB.statusLine("info", `rbench ${data.version} is available`, "Download the new setup program from the release page and run it. Your runs, runners and settings are kept.",
          data.notes_url ? RB.githubLink(data.notes_url, "Open the release page") : null)
      : data.available ? RB.statusLine("info", `rbench ${data.version} is available`, "It can be installed here.",
      RB.action("Update", async () => {
        try {
          const answer = await RB.api.post("/api/update/install");
          if (answer && answer.task) result.append(RB.taskPanel(ctx, answer.task, {kind: "download", title: "rbench update"}));
        } catch (error) {
          if (error.extra && error.extra.url) result.append(h("p", {class: "small mt8"}, "Release page: ", RB.githubLink(error.extra.url)));
          else result.append(RB.errorBox(error, "No update"));
        }
      }, "primary"))
      // An answered check names the newest version. Without one nothing was learned: no network, or a run is on.
      : data.version ? RB.statusLine("good", "rbench is up to date", data.detail || null)
      : RB.statusLine("info", "rbench could not check for a new version", data.detail || data.error || null));
    const checkedWords = utc => [app ? app.version : "-", utc ? [", last checked ", RB.time(utc)] : null];
    const checked = h("div", {class: "muted small break"}, checkedWords(updates.last_check_utc));
    return card("Updates",
      RB.switchEl("Check for rbench updates once a day (never during a run)", updates.check !== false, value => put({updates: {check: value}})),
      row("rbench", checked,
        RB.action("Check now", async () => {
          const data = await RB.api.get("/api/update?force=1");
          // The line beside the button follows the check just made (the page's own copy is from when it opened).
          if (data && data.checked_utc) fill(checked, checkedWords(data.checked_utc));
          showUpdate(data);
          RB.refreshState();                     // the line above every tab comes or goes with this answer
        })),
      result,
      row("Runners", runnerUpdates ? `${runnerUpdates} update${runnerUpdates === 1 ? "" : "s"} available` : RUNNERS_LOOK, RB.button("Show", () => RB.go("runners"))));
  }

  function privacyCard() {
    return card("Privacy and logs",
      row("Telemetry", "none. Network only for what you ask, plus the update checks: GitHub (runners, VISE, update checks), other sites you search or get runners from and the hosts that keep their files, portwatch-vi.xyz (the Lab testing list), Microsoft NuGet and NVIDIA's GitHub (runtimes)", null),
      row("Logs", "app.log, api.log, broker.log", RB.action("Open logs", () => RB.api.post("/api/logs/open"))),
      row("Diagnostics", "versions and checks without paths or names", RB.action("Copy", async () => {
        const data = await RB.api.get("/api/diagnostics");
        await RB.copy(data.text || "", "Diagnostics copied");
      })));
  }

  RB.views.settings = async ctx => {
    const tasksSlot = slot("tasks");
    const [settings, paths, capture, hook, vise, runtimes, runners] = await Promise.all([
      RB.api.get("/api/settings"), RB.api.post("/api/setup/welcome", {action: "check_paths", sizes: true}), RB.api.get("/api/capture"),
      RB.api.get("/api/hook"), RB.api.get("/api/vise"), RB.api.get("/api/runtimes").catch(() => ({})), RB.loadRunners()]);
    if (!ctx.alive) return;
    const app = RB.data.app || {};
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Settings"), h("div", {class: "sub"}, "Changes apply at once. Nothing here is sent anywhere.")),
        app.fake ? RB.badge("info", "fake mode") : null),
      tasksSlot,
      h("div", {class: "grid g2e"},
        foldersCard(ctx, paths, tasksSlot),
        captureCard(settings, capture),
        flightCard(ctx, hook, vise, runtimes, app.fake, tasksSlot),
        runsCard(settings),
        updatesCard(ctx, settings, app, runners),
        privacyCard()));
    // A copy of the data that runs already (step 1 of the setup, or a "Move" before the page was opened again) changes
    // the folders above when it ends.
    const moving = RB.tasksRunning().some(task => task.kind === "move");
    const onDone = record => { if (moving && record.kind === "move") ctx.later(500, RB.render); };
    for (const panel of RB.runningTaskPanels(ctx, ["move", "runtimes", "vise"], {recentMs: 60000, onDone})) tasksSlot.append(panel);
  };
})();
