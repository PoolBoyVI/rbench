// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Runners (design 4, 6): one card per runner with its builds, the Kelvaroq card, and the Add runner dialog with its
// three ways in (pick a program, a GitHub release, a build from source). Adding, updating and building run as
// tasks with progress and Cancel.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;
  const enc = RB.enc;

  const NV_WORDS = {applied: "applied", unchanged: "already set", declined: "administrator prompt declined",
                    failed: "failed", not_nvidia: "not an NVIDIA card", missing: "not set"};

  // ------------------------------------------------------------------ the Add runner dialog

  function inspectLines(found) {
    if (!found) return null;
    const lines = [];
    if (found.ok) {
      lines.push(RB.statusLine("good", "Runner of the supported family",
        [found.machine ? `${found.machine === "x64" || found.machine === "AMD64" ? "64-bit" : found.machine} ${found.subsystem || ""} program`.trim() : null,
         found.d3d12_sdk_version ? `D3D12 SDK ${found.d3d12_sdk_version}` : null,
         found.imports_xinput ? "controller input from xinput" : null, found.prefix ? `prefix ${found.prefix}` : null].filter(Boolean).join(", ")));
      lines.push(RB.statusLine("good", `Profile: ${found.profile || "generic"}`, found.build_id ? `build id ${found.build_id}` : null));
      lines.push(found.shader_dir ? RB.statusLine("good", "Shader folder found", found.shader_dir) : RB.statusLine("info", "No shader folder next to the program"));
      if (!found.build_id && !found.git_commit) lines.push(RB.statusLine("warn", "No build id in the program", "The build is named by its program's hash."));
    } else {
      lines.push(RB.statusLine("crit", "This program cannot be added", found.reason || (found.problems || []).join("; ")));
    }
    for (const w of found.warnings || []) lines.push(RB.statusLine("warn", w));
    if (found.ok) for (const p of found.problems || []) lines.push(RB.statusLine("crit", p));
    return lines;
  }

  function pickTab(ctx, body, done) {
    const path = h("input", {type: "text", "aria-label": "Runner program", placeholder: "full path of the runner's .exe"});
    const name = h("input", {type: "text", "aria-label": "Name"});
    const shader = h("input", {type: "text", "aria-label": "Shader folder", placeholder: "found automatically"});
    const checks = slot(), taskSlot = slot();
    let found = null;
    const inspect = async () => {
      if (!path.value.trim()) return;
      fill(checks, RB.loading("Reading the program..."));
      try {
        found = await RB.api.post("/api/runners/inspect", {path: path.value.trim(), shader_dir: shader.value.trim() || null});
        if (!name.value && found.suggested_name) name.value = found.suggested_name;
        if (!shader.value && found.shader_dir) shader.placeholder = found.shader_dir;
        fill(checks, inspectLines(found));
        addButton.disabled = !found.ok;
      } catch (error) { found = null; fill(checks, RB.errorBox(error, "The program could not be read")); addButton.disabled = true; }
    };
    path.addEventListener("change", inspect);
    const addButton = RB.action("Add runner", async () => {
      const answer = await RB.api.post("/api/runners", {kind: "picked", path: path.value.trim(),
        display_name: name.value.trim() || null, shader_dir: shader.value.trim() || null});
      fill(taskSlot, RB.taskPanel(ctx, answer.task, {kind: "unpack", title: "Adding the runner", onDone: done}));
    }, "primary", {disabled: true});
    fill(body,
      h("div", {class: "field"}, h("label", null, "Runner program"), h("div", {class: "input-row"}, path,
        RB.action("Browse", async () => {
          const picked = await RB.pickFile("runner_exe");
          if (picked) { path.value = picked; await inspect(); }
        }), RB.action("Check", inspect, "ghost"))),
      checks,
      h("div", {class: "grid g2e mt12"}, h("div", {class: "field"}, h("label", null, "Name"), name),
        h("div", {class: "field"}, h("label", null, "Shader folder (optional)"), h("div", {class: "input-row"}, shader,
          RB.action("Browse", async () => { const picked = await RB.pickFolder("shader_dir"); if (picked) { shader.value = picked; await inspect(); } })))),
      h("p", {class: "note"}, "rbench copies the program and its folders into its library; the original folder is only read."),
      taskSlot,
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), addButton));
  }

  function releaseTab(ctx, body, done) {
    const repo = h("input", {type: "text", "aria-label": "GitHub repository", placeholder: "https://github.com/owner/name"});
    const pre = RB.switchEl("Include pre-releases", false, () => lookUp());
    const list = slot(), taskSlot = slot();
    let chosen = null, answer = null;
    const addButton = RB.action("Download and add", async () => {
      if (!chosen) return;
      const started = await RB.api.post("/api/runners", {kind: "release", repo: answer.repo, tag: chosen.tag,
        asset: chosen.asset ? chosen.asset.name : null});
      fill(taskSlot, RB.taskPanel(ctx, started.task, {kind: "download", title: `Download of ${chosen.tag}`, onDone: done}));
    }, "primary", {disabled: true});
    const lookUp = async () => {
      if (!repo.value.trim()) return;
      fill(list, RB.loading("Asking GitHub..."));
      chosen = null;
      addButton.disabled = true;
      try {
        answer = await RB.api.get(`/api/github/releases?repo=${enc(repo.value.trim())}${pre.getAttribute("aria-checked") === "true" ? "&pre=1" : ""}`);
      } catch (error) { fill(list, RB.errorBox(error, "The releases could not be listed")); return; }
      const releases = answer.releases || [];
      const info = answer.repo_info || {};
      const detail = slot();
      const choose = rel => {
        chosen = rel;
        addButton.disabled = !rel.asset;
        fill(detail, h("div", {class: "banner mt12"}, RB.icon(rel.asset ? "info" : "warn", 18), h("div", {class: "t"},
          rel.asset ? h("div", null, `Download ${rel.asset.name}${rel.asset.size ? " (" + RB.bytes(rel.asset.size) + ")" : ""} from github.com, check it against the release's SHA-256 values, and keep only the runner program and its folders.`)
            : h("div", null, "This release has no Windows build rbench can use."),
          h("div", {class: "muted small"}, `Launchers, installers and scripts in the release are never run.${info.license_name || info.license ? " Licence: " + (info.license_name || info.license) + "." : ""}`))));
      };
      const rows = releases.map((rel, i) => {
        const radio = h("input", {type: "radio", name: "rel", "aria-label": rel.tag});
        radio.addEventListener("change", () => choose(rel));
        if (i === 0) radio.checked = true;
        return h("tr", {class: "click", onclick: ev => { if (ev.target !== radio) { radio.checked = true; choose(rel); } }},
          h("td", null, radio), h("td", null, rel.tag, " ", i === 0 ? h("span", {class: "tag"}, "newest") : null,
            rel.prerelease ? h("span", {class: "tag warn"}, "pre-release") : null),
          h("td", {class: "sub"}, RB.stamp(rel.date)),
          h("td", {class: "mono"}, rel.asset ? rel.asset.name : "-"),
          h("td", {class: "sub small"}, rel.asset && rel.asset.checks ? [].concat(rel.asset.checks).join(", ") : "-"));
      });
      fill(list, info.description ? h("p", {class: "sub small"}, info.description) : null,
        answer.fake ? h("p", {class: "note"}, "Fake mode: constructed releases; the download is simulated.") : null,
        releases.length ? h("div", {class: "table-wrap"}, h("table", null, h("thead", null, h("tr", null, h("th", null, ""),
          h("th", null, "Release"), h("th", null, "Date"), h("th", null, "File"), h("th", null, "Checks"))), h("tbody", null, rows)))
          : RB.statusLine("warn", "No release found", "This repository has no release with a Windows build."),
        detail);
      if (releases.length) choose(releases[0]);
    };
    repo.addEventListener("keydown", ev => { if (ev.key === "Enter") lookUp(); });
    fill(body,
      h("div", {class: "field"}, h("label", null, "GitHub repository"), h("div", {class: "input-row"}, repo, RB.action("Look up", lookUp))),
      h("div", {class: "row mb10"}, pre), list, taskSlot,
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), addButton));
  }

  function sourceTab(ctx, body, done) {
    const repo = h("input", {type: "text", "aria-label": "GitHub repository", placeholder: "https://github.com/owner/name"});
    const other = h("input", {type: "text", "aria-label": "Tag, branch or commit", placeholder: "tag, branch or commit", class: "hidden"});
    const ref = RB.select("Version to build", [["", "newest release tag"], ["@head", "default branch (newest commit)"], ["@other", "other tag, branch or commit"]], "",
      value => { other.classList.toggle("hidden", value !== "@other"); });
    const planSlot = slot(), taskSlot = slot();
    let plan = null;
    const buildButton = RB.action("Build and add", async () => {
      if (!plan) return;
      const ok = await RB.confirm("Build this project?", "Building runs this project's own build scripts on your PC with your rights. Build only projects you trust.", "Build and add");
      if (!ok) return;
      const started = await RB.api.post("/api/runners", {kind: "source", plan});
      fill(taskSlot, RB.taskPanel(ctx, started.task, {kind: "build", title: "Source build", onDone: done}));
    }, "primary", {disabled: true});
    const makePlan = async () => {
      if (!repo.value.trim()) return;
      const value = ref.value === "@other" ? other.value.trim() : ref.value === "@head" ? "HEAD" : null;
      fill(planSlot, RB.loading("Checking the tools on this PC and the repository..."));
      buildButton.disabled = true;
      try {
        plan = await RB.api.post("/api/github/source-plan", {repo: repo.value.trim(), ref: value});
      } catch (error) { plan = null; fill(planSlot, RB.errorBox(error, "No build plan")); return; }
      fill(planSlot,
        h("p", {class: "sub"}, `Builds ${plan.ref || "the newest release"}${plan.ref_kind ? " (" + RB.words(plan.ref_kind) + ")" : ""}${plan.commit ? ", commit " + RB.short(plan.commit, 12) : ""}.`),
        h("h3", {class: "mt6"}, "Tools on this PC"),
        (plan.preflight || []).map(item => RB.statusLine(item.ok ? "good" : "crit", item.name, [item.found, item.detail].filter(Boolean).join(", "))),
        (plan.needs || []).map(need => RB.statusLine(need.blocking ? "crit" : "warn", `Needed: ${need.name}`,
          [need.detail, need.winget ? `winget install ${need.winget}` : null].filter(Boolean).join(". "),
          RB.githubLink(need.url, "Where to get it"))),
        h("h3", {class: "mt12"}, "What will run"),
        h("div", {class: "log"}, (plan.commands || []).map(line => h("div", null, Array.isArray(line) ? line.join(" ") : String(line)))),
        (plan.warnings || []).map(w => RB.statusLine("warn", w)),
        h("div", {class: "banner warn mt12"}, RB.icon("warn", 18), h("div", {class: "t"},
          h("div", null, "Building runs this project's own build scripts on your PC with your rights."),
          h("div", {class: "muted small"}, "Build only projects you trust. Builds never run during a benchmark; Cancel stops the whole build."))));
      buildButton.disabled = !plan.ready;
    };
    fill(body,
      h("div", {class: "field"}, h("label", null, "GitHub repository"), h("div", {class: "input-row"}, repo, ref, other, RB.action("Check", makePlan))),
      planSlot, taskSlot,
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), buildButton));
  }

  // tab: "pick" | "release" | "source"; onAdded() after a runner was added.
  RB.openAddRunner = (tab, onAdded) => {
    // The dialog's tasks follow the event stream through a context of their own, closed with the dialog.
    const ctx = {alive: true, offs: [], on(fn) { const off = RB.subscribe(batch => { if (this.alive) fn(batch); }); this.offs.push(off); return off; },
                 later(ms, fn) { setTimeout(() => { if (this.alive) fn(); }, ms); }};
    const body = h("div");
    const names = [["pick", "Pick program"], ["release", "GitHub release"], ["source", "Build from source"]];
    const done = record => {
      RB.loadRunners().catch(() => {});
      if (record && record.status === "ok") {
        RB.toast("good", "Runner added");
        if (onAdded) onAdded(record);
        else if (RB.route().tab === "runners") RB.render();
      }
    };
    const show = id => {
      for (const b of buttons) b.setAttribute("aria-selected", b.dataset.tab === id ? "true" : "false");
      for (const b of buttons) b.tabIndex = b.dataset.tab === id ? 0 : -1;
      ({pick: pickTab, release: releaseTab, source: sourceTab})[id](ctx, body, done);
    };
    const buttons = names.map(([id, text]) => {
      const b = h("button", {type: "button", role: "tab", "data-tab": id, "aria-selected": "false"}, text);
      b.addEventListener("click", () => show(id));
      b.addEventListener("keydown", ev => {
        if (ev.key !== "ArrowRight" && ev.key !== "ArrowLeft") return;
        const i = names.findIndex(n => n[0] === id), j = (i + (ev.key === "ArrowRight" ? 1 : names.length - 1)) % names.length;
        show(names[j][0]);
        buttons[j].focus();
      });
      return b;
    });
    RB.modal(h("div", null, h("div", {class: "card-h flat"}, h("h1", null, "Add runner"), RB.button("Close", RB.closeModal, "ghost", {"aria-label": "Close"})),
      h("div", {class: "mtabs", role: "tablist", "aria-label": "How to add the runner"}, buttons), body),
      {label: "Add runner", onClose: () => { ctx.alive = false; for (const off of ctx.offs) off(); }});
    show(names.some(n => n[0] === tab) ? tab : "pick");
    buttons.find(b => b.dataset.tab === (tab || "pick")).focus();
  };

  // ------------------------------------------------------------------ runner cards

  function updateBadge(runner) {
    const update = runner.update || {};
    if (update.available) return RB.badge("info", `${update.available} available`);
    if (update.checked_utc) return RB.badge("good", "up to date");
    return null;
  }

  function buildsTable(ctx, runner) {
    const library = RB.isLibrary(runner);
    const nv = runner.nvprofile || {};
    return h("div", {class: "table-wrap"}, h("table", null,
      h("thead", null, h("tr", null, h("th", null, "Build"), h("th", null, "From"), h("th", null, "Added"), h("th", null, "NVIDIA profile"), h("th", null, ""))),
      h("tbody", null, (runner.builds || []).map(build => {
        const state = nv[build.key];
        return h("tr", null,
          h("td", null, build.label || build.key, build.key === runner.default_build ? h("span", {class: "tag"}, " default") : null,
            h("div", {class: "muted small mono"}, build.exe_sha256 ? `exe ${RB.short(build.exe_sha256, 12)}` : build.key || "")),
          h("td", {class: "sub small"}, [RB.sourceWords(build.kind), build.tag, build.commit ? RB.short(build.commit, 10) : null].filter(Boolean).join(", ")),
          h("td", {class: "sub small"}, build.added_utc ? RB.stamp(build.added_utc) : "-"),
          h("td", {class: "sub small"}, state ? NV_WORDS[state.state] || RB.words(state.state) : "not set"),
          h("td", null, library ? h("div", {class: "row end nowrap"},
            build.key !== runner.default_build ? RB.action("Set default", async () => {
              await RB.api.put(`/api/runners/${enc(runner.id)}`, {default_build: build.key});
              RB.toast("good", `${build.label} is the default build`);
              RB.render();
            }, "ghost small") : null,
            RB.action("Apply NVIDIA profile", async () => {
              const ok = await RB.confirm("Apply the NVIDIA profile?", "rbench sets this build's NVIDIA driver profile (the runner's program name and its settings). Windows asks for administrator rights once.", "Apply");
              if (!ok) return;
              const answer = await RB.api.post(`/api/runners/${enc(runner.id)}/builds/${enc(build.key)}/nvprofile`);
              RB.toast(answer.state === "applied" || answer.state === "unchanged" ? "good" : "warn", answer.text || RB.words(answer.state));
              RB.render();
            }, "ghost small"),
            (runner.builds || []).length > 1 ? RB.action("Remove", async () => {
              const ok = await RB.confirm(`Remove ${build.label}?`, "Its folder goes to the Recycle Bin. Runs made with it keep their results.", "Remove build", {danger: true});
              if (!ok) return;
              await RB.api.del(`/api/runners/${enc(runner.id)}/builds/${enc(build.key)}`);
              RB.toast("good", "Build removed");
              await RB.loadRunners();
              RB.render();
            }, "ghost small") : null) : null));
      }))));
  }

  function runnerCard(ctx, runner, tasksSlot) {
    const build = RB.defaultBuild(runner);
    const library = RB.isLibrary(runner);
    const source = runner.source || {};
    const kind = RB.runnerSource(runner);
    const update = runner.update || {};
    const buildsBox = slot("hidden mt8");
    const startTask = (answer, title) => {
      tasksSlot.prepend(RB.taskPanel(ctx, answer.task, {title, onDone: record => {
        const status = (record && record.status) || "ended";
        RB.toast(status === "ok" ? "good" : status === "cancelled" ? "info" : "crit",
          `${title}: ${RB.words(status)}${record && record.message ? ". " + record.message : ""}`, 9000);
        ctx.later(1500, () => RB.loadRunners().then(() => { if (ctx.alive) RB.render(); }).catch(() => {}));
      }}));
      tasksSlot.scrollIntoView({block: "nearest"});
    };
    const mainAction = !library ? null : kind === "source" ? RB.action("Rebuild", async () => {
      startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`, {kind: "rebuild"}), `Rebuild of ${runner.display_name}`);
    }, "primary") : kind === "picked" ? RB.action("Add new build", async () => {
      startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`, {kind: "picked"}), `New build of ${runner.display_name}`);
    }, "primary", {title: "Adds the program at its original place again, as a new build"}) : RB.action("Update", async () => {
      startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`, {kind: "release"}), `Update of ${runner.display_name}`);
    }, update.available ? "primary" : "");
    const nv = build && runner.nvprofile ? runner.nvprofile[build.key] : null;
    return h("section", {class: "card rcard"},
      h("div", {class: "top"}, h("div", null, h("div", {class: "rn big"}, RB.swatch(runner.color || RB.colorOf(runner.id)), runner.display_name || runner.id),
        h("div", {class: "sub small mt4"}, RB.sourceWords(kind), source.repo ? ": " : "", source.repo ? RB.githubLink(`https://github.com/${source.repo}`, source.repo) : null)),
        updateBadge(runner)),
      RB.kv([["Default build", build ? build.label || build.key : "none"],
             ["Executable", build && build.exe_sha256 ? h("span", {class: "mono"}, `sha256 ${RB.short(build.exe_sha256, 12)}...`) : "-"],
             ["Profile", runner.profile || "-"], ["Builds", String((runner.builds || []).length)],
             ["Cache", RB.num(runner.cache_bytes) ? RB.bytes(runner.cache_bytes) : "-"],
             ["NVIDIA profile", nv ? NV_WORDS[nv.state] || RB.words(nv.state) : "not set"],
             runner.unavailable_since ? ["Unavailable since", RB.stamp(runner.unavailable_since)] : null]),
      !library ? h("p", {class: "note"}, runner.kind === "fake" ? "Fake runner of the test mode: nothing to manage." : "Configured in the settings file; manage it there.") : null,
      h("div", {class: "row"}, mainAction,
        RB.button("Builds", ev => {
          const open = buildsBox.classList.toggle("hidden") === false;
          ev.currentTarget.setAttribute("aria-expanded", open ? "true" : "false");
          if (open) fill(buildsBox, buildsTable(ctx, runner));
        }, "", {"aria-expanded": "false"}),
        library ? RB.action("Open folder", () => RB.api.post(`/api/runners/${enc(runner.id)}/open-folder`), "ghost") : null),
      buildsBox,
      library ? h("details", null, h("summary", {class: "sub small"}, "More"), h("div", {class: "row mt8"},
        RB.action("Rename", async () => {
          const input = h("input", {type: "text", value: runner.display_name || runner.id, "aria-label": "New name"});
          const ok = await RB.confirm("Rename runner", "The new name shows in every screen; runs keep their runner id.", "Rename", {extra: h("div", {class: "field"}, input)});
          if (!ok || !input.value.trim()) return;
          await RB.api.put(`/api/runners/${enc(runner.id)}`, {display_name: input.value.trim()});
          await RB.loadRunners();
          RB.render();
        }, "ghost"),
        RB.action("Play once", async () => {
          const ok = await RB.confirm("Play once", `rbench starts ${runner.display_name} normally (no benchmark, no hook, a fresh data folder). Accept the terms, set the brightness, quit; rbench keeps a copy of the profile.`, "Start");
          if (!ok) return;
          startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/play`, {build: runner.default_build, purpose: "profile", data_dir: null}), `Play once: ${runner.display_name}`);
        }, "ghost"),
        RB.action("Clear cache", async () => {
          const ok = await RB.confirm("Clear the shader cache?", "The next run of this runner builds its pipelines again (a slower first start).", "Clear cache");
          if (!ok) return;
          const answer = await RB.api.post(`/api/runners/${enc(runner.id)}/clear-cache`);
          RB.toast("good", `${RB.bytes(answer.bytes_freed)} freed`);
          await RB.loadRunners();
          RB.render();
        }, "ghost"),
        RB.action("Remove runner", async () => {
          const ok = await RB.confirm(`Remove ${runner.display_name}?`, "Its builds go to the Recycle Bin. Runs made with it keep their results.", "Remove runner", {danger: true});
          if (!ok) return;
          await RB.api.del(`/api/runners/${enc(runner.id)}`);
          RB.toast("good", "Runner removed");
          await RB.loadRunners();
          RB.render();
        }, "ghost danger"))) : null);
  }

  function kelvaroqCard(kel, settings) {
    const shown = !settings || !settings.kelvaroq || settings.kelvaroq.mode !== "off";
    const sw = RB.switchEl("Show in Run and Compare", shown && kel.installed, async value => {
      try {
        await RB.api.put("/api/settings", {kelvaroq: {mode: value ? "auto" : "off"}});
        await RB.loadRunners();
        RB.render();
      } catch (error) { RB.toastError(error); sw.setChecked(!value); }
    }, {disabled: !kel.installed && shown});
    return h("section", {class: "card mt16"}, h("div", {class: "card-h"},
      h("div", null, h("div", {class: "rn big"}, RB.swatch(kel.color || RB.colorOf("kelvaroq")), "Kelvaroq",
          h("span", {class: "badge"}, RB.icon(kel.installed && kel.supported !== false ? "good" : kel.installed ? "warn" : "info"), kel.state)),
        h("div", {class: "sub small mt4"}, kel.installed ? `Optional runner, found on this PC. Version ${kel.version || "unknown"}. rbench only starts its command line; it never changes Kelvaroq's files.`
          : `Optional runner. ${kel.detail || "Not found on this PC."}`),
        kel.stand_in ? h("div", {class: "note mt4"}, "Fake mode: a stand-in for Kelvaroq's command line.") : null,
        (kel.problems || []).map(p => RB.statusLine("warn", p))),
      sw),
      h("div", {class: "note"}, "Stop closes its game window; its own launcher then restores its files. Its runs use Kelvaroq's own hook, plugin and save: to rank it, run the parity job (preset a-taa1 and Kelvaroq's save for every runner); otherwise it is shown but not ranked."));
  }

  RB.views.runners = async ctx => {
    const tasksSlot = slot("tasks");
    const [runners, settings] = await Promise.all([RB.loadRunners(), RB.api.get("/api/settings").catch(() => null)]);
    const list = runners.filter(r => r.kind !== "kelvaroq");
    const kel = runners.find(r => r.kind === "kelvaroq");
    const route = ctx.route.parts;
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Runners"), h("div", {class: "sub"}, "Each runner keeps its builds side by side. Results always name the exact build.")),
        h("div", {class: "row"}, RB.action("Check for updates", async () => {
          await RB.loadRunners();
          RB.render();
          RB.toast("info", "Runner list read again. Update checks run every 6 hours in the background.");
        }), RB.button("Add runner", () => RB.openAddRunner("pick"), "primary"))),
      tasksSlot,
      list.length ? h("div", {class: "grid g3"}, list.map(r => runnerCard(ctx, r, tasksSlot)))
        : h("section", {class: "card"}, RB.empty("No runner yet. Add the runners you want to compare.", "Add your first runner", () => RB.openAddRunner("pick"))),
      kel ? kelvaroqCard(kel, settings) : null);
    for (const panel of RB.runningTaskPanels(ctx, ["download", "unpack", "build", "nvprofile", "play"], {recentMs: 60000})) tasksSlot.append(panel);
    if (route[0] === "add") RB.openAddRunner(route[1] || "pick", () => { RB.setHash("runners"); RB.render(); });
  };
})();
