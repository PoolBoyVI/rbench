// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Runners (design 4, 6): one card per runner with its builds, and the Add runner dialog with its ways in (pick a
// program, download a release, find a project on a site and look at its releases, build from source). Adding, updating
// and building run as tasks with progress and Cancel. A release comes from GitHub or from another site; of such a site
// the user reads which hosts give the file and agrees to them before anything is downloaded.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;
  const enc = RB.enc;

  // The NVIDIA profile of a build: what its program itself said last (by: "runner", library.look_nvprofile), else what
  // "Apply NVIDIA profile" last did (library.apply_nvprofile). Of a profile that the runner or the user has set rbench
  // knows only from the runner. Another build whose program has the same file name shares the profile: with names the
  // one that is known to have it.
  const NV_WORDS = {set: "set by rbench", needs_admin: "not set by rbench", declined: "administrator prompt declined",
                    timeout: "not known", unknown: "not known"};
  const nvWords = (runner, build) => {
    const last = (build && (runner.nvprofile || {})[build.key]) || {};
    if (!last.state) return "not set by rbench";
    if (last.state === "unset") return "not set when last asked";          // it may have been set since
    if (last.state === "set" && last.with) return `set with ${last.with}`;
    return (last.by === "runner" && last.state === "set" ? "set" : NV_WORDS[last.state]) || RB.words(last.state);
  };
  const applyNvidia = (id, key) => RB.api.post(`/api/runners/${enc(id)}/builds/${enc(key)}/nvprofile`);
  const applied = answer => answer.state === "set" || answer.state === "nothing_to_do";
  const nvLines = {};                           // the line below that was drawn last for a build
  const nvShown = new Set();                    // the tasks whose end in the dialog had that line

  /** The line that offers "Apply NVIDIA profile" for a build before its start, or null: text is what the engine says
   *  of it (library.nvprofile_hint), by default that of the runner's list. While Windows asks, whoever draws the line
   *  anew gets the same one. What came of it takes the text's place; the button stays only when it did not work, and
   *  else the keys go to the line. When the line is gone by then (the dialog closed, another plan) a message says it,
   *  and the cards show it. line.holds(): whether it is still true of the runners as they are now, which gives it the
   *  runner's name of now. */
  RB.nvidiaLine = (id, key, text) => {
    text = text || (RB.buildOf(RB.runner(id), key) || {}).nvprofile_hint;
    if (!text) return null;
    let good = null;                            // what the last press here brought: true, false, or none yet
    const build = `${id} ${key}`, before = nvLines[build];
    if (before && before.button.getAttribute("aria-busy")) return before;
    const title = () => `NVIDIA profile (${RB.nameOf(id)})`;
    const words = (kind, said, ...more) => RB.statusLine(kind, title(), [said, more]);
    const button = RB.action("Apply NVIDIA profile", async () => {
      const answer = await applyNvidia(id, key), keys = document.activeElement === button;
      good = applied(answer);
      fill(line, [...words(good ? "good" : "warn", answer.text, good ? null : again).children]);
      line.setAttribute("role", "status");
      if (keys) (good ? line : button).focus({preventScroll: true});
      const gone = !line.isConnected;
      if (gone) RB.toast(good ? "good" : "warn", `${RB.nameOf(id)}: ${answer.text}`);
      await runnersChanged();
    }, "small", {"data-nvidia": id});
    const again = h("div", {class: "row mt8"}, button), line = nvLines[build] = words("info", text, again);
    const holds = () => {
      const runner = RB.runner(id), now = RB.buildOf(runner, key);
      line.children[1].children[0].textContent = title();
      if (!now) return false;
      // That a press did not work holds until the card or another window has set the profile.
      const failed = good === false && !applied((runner.nvprofile || {})[key] || {});
      return !!(good || failed || button.getAttribute("aria-busy") || now.nvprofile_hint);
    };
    return Object.assign(line, {button, holds, tabIndex: -1});
  };

  // ------------------------------------------------------------------ the page stays while its parts change

  let cardsAgain = () => {};                    // what the page's cards show, brought up to date where they are
  // The user changed a runner on its card: the cards say so, and what is open on the page stays open.
  // (When the list cannot be read they stay as they were, so the page says why.)
  const runnersChanged = () => RB.loadRunners().catch(RB.toastError).then(() => cardsAgain());
  // How large each runner's shader cache is. It is counted for this page alone, which does not wait for it: caches can
  // hold hundreds of thousands of files. One count at a time, or slow ones take all the browser's connections: what
  // changes during one asks for one more, and only what the last one found is shown. While a benchmark, a timed run or
  // Play runs nothing is counted: who asks then gets no size.
  let caches = {}, counting = false, countAgain = false;
  const countCaches = async () => {
    countAgain = counting;
    if (counting) return;
    counting = true;
    let answer = {};
    do {
      countAgain = false;
      answer = await RB.api.get("/api/runners/caches").catch(() => ({}));
    } while (countAgain);
    counting = false;
    caches = answer.caches || {};
    cardsAgain();
  };
  // Of what stood in this order, the nearest to one that is still there: itself, what came after it, what came before.
  const nearest = (order, one, there) => {
    const i = order.indexOf(one);
    return [one, ...order.slice(i + 1), ...order.slice(0, i).reverse()].find(other => there.includes(other));
  };
  // Draw a list of rows again (each button names its row in data-row). The button that has the keys keeps them. When it
  // goes, the nearest that is left takes them, the same one of another row if there is one, or else instead().
  const redraw = (box, draw, instead) => {
    const buttons = () => [...box.querySelectorAll("button")], rowsOf = list => list.map(el => el.dataset.row);
    const before = buttons(), keys = before.find(el => el === document.activeElement);
    draw();
    if (!keys) return;
    const now = buttons(), row = nearest([...new Set(rowsOf(before))], keys.dataset.row, rowsOf(now));
    const left = now.filter(el => el.dataset.row === row);
    (left.find(el => el.textContent === keys.textContent) || left[0] || instead()).focus({preventScroll: true});
  };

  // ------------------------------------------------------------------ the Add runner dialog

  // A refusal is one text (rbench/inspect_exe.py): what is the case and what to do, then "Details: " and the
  // technical reasons. The details stand in a line of their own, so that the plain sentences are read first; a
  // short notice leaves them out (the task's box keeps the whole text).
  const detailsAt = text => text.indexOf(" Details: ");
  const plainPart = text => detailsAt(text) < 0 ? text : text.slice(0, detailsAt(text));
  const refusalLines = text => detailsAt(text) < 0 ? text
    : [h("div", null, plainPart(text)), h("div", {class: "mt4"}, text.slice(detailsAt(text) + 1))];
  const withStop = text => `${text}${/[.!?]$/.test(text) ? "" : "."}`;
  // A reason that starts in lower case, as a sentence of its own.
  const asSentence = text => withStop(`${text[0].toUpperCase()}${text.slice(1)}`);

  // An answer's runtime is what the page has told of another Direct3D 12 runtime that rbench downloads when the runner
  // needs it. The press of the button then agrees to that download.
  const readOf = answer => answer.runtime ? {runtime: true} : {};

  function inspectLines(found) {
    if (!found) return null;
    const lines = [];
    if (found.ok) {
      lines.push(RB.statusLine("good", "Runner of the supported family",
        [found.machine ? `${found.machine === "x64" || found.machine === "AMD64" ? "64-bit" : found.machine} ${found.subsystem || ""} program`.trim() : null,
         found.d3d12_sdk_version ? `D3D12 SDK ${found.d3d12_sdk_version}` : null,
         found.imports_xinput ? "controller input from xinput" : null, found.prefix ? `prefix ${found.prefix}` : null].filter(Boolean).join(", ")));
      lines.push(RB.statusLine("good", "Build", found.build_id ? `build id ${found.build_id}` : "no build id in the program"));
      lines.push(found.shader_dir ? RB.statusLine("good", "Shader folder found", found.shader_dir) : RB.statusLine("info", "No shader folder next to the program", "This program runs without one."));
      if (!found.build_id && !found.git_commit) lines.push(RB.statusLine("warn", "No build id in the program", "The build is named by its program's hash."));
      if (found.runtime) lines.push(RB.statusLine("info", "One more download", found.runtime));
    } else {
      lines.push(RB.statusLine("crit", "This program cannot be added", refusalLines(found.reason || (found.problems || []).join("; "))));
    }
    for (const w of found.warnings || []) lines.push(RB.statusLine("warn", w));
    if (found.ok) for (const p of found.problems || []) lines.push(RB.statusLine("crit", p));
    return lines;
  }

  // The Version of a picked program (its build's name): optional, required when the program carries no build id.
  function versionInput() {
    const input = h("input", {type: "text", "aria-label": "Version", placeholder: "for example 1.4.2 or 2026-03-01", maxlength: 60});
    const hint = h("p", {class: "note"}, "Optional: names the build in results (else its build id or its program's hash).");
    input.field = h("div", {class: "field mt8"}, h("label", null, "Version"), input, hint);
    input.need = flag => {
      input.setAttribute("aria-required", flag ? "true" : "false");
      input.classList.toggle("need", flag && !input.value.trim());
      hint.textContent = flag ? "Required: this program carries no build id, so its version names the build in results."
        : "Optional: names the build in results (else its build id or its program's hash).";
    };
    input.addEventListener("input", () => input.classList.toggle("need", input.getAttribute("aria-required") === "true" && !input.value.trim()));
    return input;
  }

  // What is filled in and picked in the dialog is noted when a task starts there. When it is something else at the end
  // of the task, or the task's box is not on show, the user has gone on: what is open then stays.
  const formOf = ctx => JSON.stringify(
    [...ctx.body.querySelectorAll("input, select")].map(el => [el.value, el.checked]));
  const inPlace = (ctx, box) => box.isConnected && box.form === formOf(ctx);
  // The box of the dialog's task, below the button that started it. In a small window that is below the edge: the box
  // is brought into sight, and the keys stay on the button. Only after the time of a double click, whose second click
  // must not land on the box's Cancel. what: what it adds; the box of a try that failed before goes.
  const showTask = (ctx, taskSlot, box, what) => {
    for (const old of [...ctx.left.children].filter(one => one.what === what)) {
      RB.dismissTask(old.getAttribute("data-task"));
      old.remove();
    }
    fill(taskSlot, box);
    Object.assign(box, {what, form: formOf(ctx)});
    taskSlot.style.scrollMarginBottom = "80px";                 // room for the lines that its log gets later
    ctx.later(600, () => taskSlot.scrollIntoView({block: "nearest"}));
  };

  // A try that failed because it needs another Direct3D 12 runtime of which the answer had not told: that one was
  // removed or damaged since. The page tells of it now (show), and the next press agrees to it.
  const tellOfRuntime = (ctx, record, box, answer, show) => {
    const words = record && record.status === "failed" && (record.result || {}).runtime;
    if (!words || !answer || answer.runtime || !inPlace(ctx, box)) return;
    answer.runtime = words;
    show();
  };

  function pickTab(ctx, body, done, prefill, go) {
    const path = h("input", {type: "text", "aria-label": "Runner program", placeholder: "full path of the runner's .exe"});
    const name = h("input", {type: "text", "aria-label": "Name", value: (prefill && prefill.name) || ""});
    const shader = h("input", {type: "text", "aria-label": "Shader folder", placeholder: "found automatically"});
    const version = versionInput(), fields = [path, name, shader, version];
    const checks = slot(), taskSlot = slot();
    let found = null;
    // A program without a build id (and not in a git checkout) is named by its version: then the field is required.
    const versionNeeded = () => !!(found && found.ok && !found.build_id && !found.git_commit);
    const update = () => {
      version.need(versionNeeded());
      addButton.disabled = !(found && found.ok) || (versionNeeded() && !version.value.trim());
    };
    const inspect = async () => {
      if (!path.value.trim()) return;
      fill(checks, RB.loading("Reading the program..."));
      try {
        found = await RB.api.post("/api/runners/inspect", {path: path.value.trim(), shader_dir: shader.value.trim() || null});
        if (!name.value && found.suggested_name) name.value = found.suggested_name;
        if (!shader.value && found.shader_dir) shader.placeholder = found.shader_dir;
        fill(checks, inspectLines(found));
      } catch (error) { found = null; fill(checks, RB.errorBox(error, "The program could not be read")); }
      update();
    };
    path.addEventListener("change", inspect);
    version.addEventListener("input", update);
    const addButton = RB.action("Add runner", async () => {
      const answer = await RB.api.post("/api/runners", Object.assign({kind: "picked", path: path.value.trim(),
        display_name: name.value.trim() || null, shader_dir: shader.value.trim() || null,
        version: version.value.trim() || null}, readOf(found)));
      const filled = fields.map(el => el.value), back = () => go("pick", Object.assign({}, prefill, {filled}));
      showTask(ctx, taskSlot, RB.taskPanel(ctx, answer.task, {kind: "unpack", title: "Adding the runner",
        onDone: (record, box) => {
          tellOfRuntime(ctx, record, box, found, () => fill(checks, inspectLines(found)));
          return done(record, box, filled[0].trim().split(/[\\/]/).pop(), back);
        }}), filled[0]);
    }, "primary", {disabled: true});
    // A game that is running now: its program is found for the user, who then closes the game (rbench starts it
    // itself for a flight, with the camera route loaded).
    const running = slot();
    const findRunning = RB.action("Use a game that is running", async () => {
      fill(running, RB.loading("Looking for running programs..."));
      let data;
      try { data = await RB.api.get("/api/runners/running"); } catch (error) { fill(running, RB.errorBox(error, "The running programs could not be listed")); return; }
      const programs = (data.programs || []).filter(p => p.path && p.runner);
      if (!programs.length) {
        fill(running, RB.statusLine("info", "No running game that rbench can fly was found", data.fake ? "Fake mode: there is no real program to pick." : "Start the game through its runner, wait for its window, then press the button again. Other open programs are not listed. Or pick the runner's program with Browse."));
        return;
      }
      fill(running, h("div", {class: "sub small mt8 mb6"}, "Running now and of a kind rbench can fly. Pick the game:"),
        h("div", {class: "table-wrap"}, h("table", {class: "compact"}, h("tbody", null, programs.map(p => h("tr", null,
          h("td", null, p.exe, p.front ? h("span", {class: "tag"}, " in front") : null), h("td", {class: "sub small break"}, p.path),
          h("td", null, RB.action("Use this", async () => {
            path.value = p.path;
            await inspect();
            fill(running, RB.statusLine("info", `${p.exe} is picked`, "Check the result below and press Add runner. Then close the game: rbench starts it itself for each flight."));
          }, "small"))))))));
    }, "ghost");
    fill(body,
      h("div", {class: "row mb10"}, findRunning, h("span", {class: "sub small"}, "or pick its program yourself:")), running,
      h("div", {class: "field"}, h("label", null, "Runner program"), h("div", {class: "input-row"}, path,
        RB.action("Browse", async () => {
          const picked = await RB.pickFile("runner_exe");
          if (picked) { path.value = picked; await inspect(); }
        }), RB.action("Check", inspect, "ghost"))),
      checks,
      h("div", {class: "grid g2e mt12"}, h("div", {class: "field"}, h("label", null, "Name"), name),
        h("div", {class: "field"}, h("label", null, "Shader folder (optional)"), h("div", {class: "input-row"}, shader,
          RB.action("Browse", async () => { const picked = await RB.pickFolder("shader_dir"); if (picked) { shader.value = picked; await inspect(); } })))),
      version.field,
      h("p", {class: "note"}, "rbench copies the program and its folders into its library; the original folder is only read."),
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), addButton),
      taskSlot);      // below the button: a progress box that appears must not move the button from under the pointer
    if (prefill && prefill.filled) {
      fields.forEach((el, i) => { el.value = prefill.filled[i]; });
      inspect();
    }
  }

  const REPOSITORY = "Repository address";
  const repositoryNote = () => h("p", {class: "note"},
    "The address of the project's page, on GitHub or on a public site that runs Forgejo or Gitea, such as codefloe.com.");
  const inWords = names => names.length > 1
    ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names.join("");
  const fileName = name => h("code", {class: "mono break"}, name);
  const NOT_KNOWN = "rbench does not check who is behind such a site: add only what you trust.";

  // go(tab, prefill): another tab of the dialog, for a project without a usable release or a site rbench cannot ask.
  function releaseTab(ctx, body, done, prefill, go) {
    const repo = h("input", {type: "text", "aria-label": REPOSITORY, placeholder: "https://github.com/owner/name"});
    const again = (prefill && prefill.again) || {};     // the download that the user comes back to (startDownload)
    let waits = false;                    // for a press of Look up, before a site is asked for the first time
    const pre = RB.switchEl("Include pre-releases", !!again.pre, () => { if (!waits) lookUp(); });
    const list = slot(), taskSlot = slot(), runtimeSlot = slot();
    // hosts: what the user agrees to with the button, for a file of another site than GitHub; its place on the page.
    let chosen = null, chosenAsset = null, answer = null, hosts = null, hostsSlot = slot();
    let led = again.led || null;          // {to, by}: the repository whose release text led the user to another one
    const startDownload = async (wanted, exe) => {
      const started = await RB.api.post("/api/runners", Object.assign({kind: "release"}, wanted, exe ? {exe} : {}));
      const from = {wanted, led, pre: pre.getAttribute("aria-checked") === "true"};
      const what = `${wanted.repo} ${wanted.tag}`;
      RB.hold(addButton, true);          // one download at a time: the button waits until this one has ended
      showTask(ctx, taskSlot, RB.taskPanel(ctx, started.task, {kind: "download", title: `Download of ${wanted.tag}`, onDone: (record, box) => {
        RB.hold(addButton, false);
        const result = (record && record.status === "failed" && record.result) || {};
        const asked = inPlace(ctx, box) ? result : {}, programs = asked.choices || [];
        const askHere = asked.hosts && chosen && asked.site === RB.hostOf(answer.repo)
          && chosen.tag === asked.tag && chosenAsset === asked.asset;
        tellOfRuntime(ctx, record, box, answer, () => fill(runtimeSlot, answer.runtime));
        // It asked a question, answered here: no failed box on the Runners page.
        if (programs.length || askHere) RB.dismissTask(started.task);
        if (programs.length) pickProgram(wanted, programs);
        else if (askHere) {
          fill(taskSlot);
          showHosts(asked.hosts, "The file comes from another host than rbench was told before. ");
        } else done(record, box, what, () => go("release", Object.assign({}, prefill,
          {repo: wanted.repo, wait: false, again: Object.assign({programs: result.choices}, from)})));
      }}), what);
    };
    // The release holds several runner programs (for example one per processor family): nothing failed, the user
    // picks one and the same release is added with it. The download is kept, so it is not fetched twice.
    const pickProgram = (wanted, programs) => {
      let program = null;
      const add = RB.action("Add this program", () => startDownload(wanted, program), "primary", {disabled: true});
      fill(taskSlot, h("fieldset", {class: "choices mt12"},
        h("legend", null, `${wanted.tag} holds several runner programs: pick the one to add`),
        programs.map(path => {
          const radio = h("input", {type: "radio", name: "program", value: path});
          radio.addEventListener("change", () => { program = path; add.disabled = false; });
          return h("label", {class: "row"}, radio, h("span", {class: "mono"}, path));
        }),
        h("p", {class: "note mt8"}, "The runner's own page says which program fits your PC, for example by processor. Updates take the same program again."),
        h("div", {class: "row end mt8"}, add)));
    };
    const addButton = RB.action("Download and add", async () => {
      if (!chosen || !chosenAsset) return;
      await startDownload(Object.assign({repo: answer.repo, tag: chosen.tag, asset: chosenAsset}, readOf(answer),
        RB.hostOf(answer.repo) ? {hosts} : {},
        led && led.to === answer.repo ? {named_by: led.by} : {}));
    }, "primary", {disabled: true});
    const sourceButton = () => h("div", {class: "row mt8"},
      RB.button("Build it from source instead", () => go("source", {repo: repo.value.trim()}), "small"));
    const fileWords = file => `${file.name}${file.size ? " (" + RB.bytes(file.size) + ")" : ""}`;
    const hasChecks = file => !!(file && file.checks && [].concat(file.checks).length);
    const checksWords = file => hasChecks(file) ? [].concat(file.checks).join(", ") : "no published SHA-256";
    // The hosts that give the file, to be read before the press that agrees to them. first: what else there is to say.
    // What the site names the file stands by itself, so that it cannot add to what rbench says.
    const showHosts = (names, first) => {
      const site = RB.hostOf(answer.repo), others = names.filter(name => name !== site);
      const file = (chosen.asset ? [chosen.asset] : chosen.choices).find(item => item.name === chosenAsset) || {};
      hosts = names;
      addButton.disabled = false;
      fill(hostsSlot,
        h("div", null, fileName(file.name), file.size ? ` (${RB.bytes(file.size)})` : null),
        h("div", null, first || "", others.length ? `${site} sends rbench to ${inWords(others)} for this file.`
          : `This file comes from ${site} itself.`),
        h("div", null, hasChecks(file)
          ? `rbench checks its size, and its SHA-256 against ${checksWords(file)} of this release.`
          : file.size ? "rbench checks its size. The release gives no SHA-256 to check the file itself against."
          : "The release gives neither a size nor a SHA-256, so rbench cannot check that the file is the right one."),
        h("div", null, h("b", null, NOT_KNOWN)),
        h("div", {class: "muted small"},
          `Download and add allows the download of this file from ${inWords(names)}, and from nowhere else.`));
    };
    const askHosts = async () => {
      const rel = chosen, asset = chosenAsset, into = hostsSlot;
      hosts = null;
      addButton.disabled = true;
      fill(into, RB.loading(`Asking ${RB.hostOf(answer.repo)} where the file is...`));
      let found = null, problem = null;
      try {
        found = await RB.api.get(
          `/api/github/file-hosts?repo=${enc(answer.repo)}&tag=${enc(rel.tag)}&asset=${enc(asset)}`);
      } catch (error) { problem = error; }
      if (chosen !== rel || chosenAsset !== asset || hostsSlot !== into) return;  // another one was picked meanwhile
      if (!problem) { showHosts(found.hosts); return; }
      fill(into, RB.errorBox(problem, "This file cannot be downloaded now"),
        h("div", {class: "row mt8"}, RB.action("Ask again", askHosts, "small")));
    };
    const lookUp = async () => {
      if (!repo.value.trim()) return;
      waits = false;
      fill(list, RB.loading("Looking up the releases..."));
      chosen = null;
      chosenAsset = null;
      addButton.disabled = true;
      try {
        answer = await RB.api.get(`/api/github/releases?repo=${enc(repo.value.trim())}${pre.getAttribute("aria-checked") === "true" ? "&pre=1" : ""}`);
      } catch (error) {
        fill(list, RB.errorBox(error, "The releases could not be listed"),
          error.extra && error.extra.way === "pick" ? h("div", {class: "row mt8"},
            RB.button("Pick a program you downloaded", () => go("pick", prefill), "small")) : null);
        return;
      }
      const releases = answer.releases || [];
      const site = RB.hostOf(answer.repo);
      const info = answer.repo_info || {};
      const detail = slot();
      // Several Windows builds of equal standing: the user picks one (sent as asset).
      const choiceList = rel => h("fieldset", {class: "choices mt8"}, h("legend", {class: "small"}, "This release has several Windows builds: pick the one to add"),
        rel.choices.map(file => {
          const radio = h("input", {type: "radio", name: "asset", value: file.name});
          radio.addEventListener("change", () => {
            chosenAsset = file.name;
            if (site) askHosts(); else addButton.disabled = false;
          });
          return h("label", {class: "row"}, radio, h("span", {class: "mono"}, file.name),
            h("span", {class: "sub small"}, [file.size ? RB.bytes(file.size) : null, checksWords(file)].filter(Boolean).join(", ")));
        }));
      const choose = rel => {
        chosen = rel;
        chosenAsset = rel.asset ? rel.asset.name : null;
        addButton.disabled = !chosenAsset;
        const choices = rel.choices || [];
        const known = rel.in_library || [];
        const there = rel.elsewhere;
        hostsSlot = slot();
        if (site && chosenAsset) askHosts();
        fill(runtimeSlot, answer.runtime || null);
        fill(detail, h("div", {class: "banner mt12"}, RB.icon(rel.asset || choices.length ? "info" : "warn", 18), h("div", {class: "t"},
          site && (rel.asset || choices.length) ? null
            : rel.asset ? h("div", null, hasChecks(rel.asset) ? `Download ${fileWords(rel.asset)} from github.com, check it against ${checksWords(rel.asset)}, and keep only the runner program and its folders.`
            : `Download ${fileWords(rel.asset)} from github.com and keep only the runner program and its folders. The publisher gives no SHA-256 to check the file against.`)
            : choices.length ? h("div", null, "Download the build you pick from github.com, check it against the release's SHA-256 values, and keep only the runner program and its folders.")
            : h("div", null, rel.reason ? refusalLines(asSentence(rel.reason)) : "This release has no Windows build rbench can use."),
          there ? [h("div", null, "rbench does not go there by itself.",
            answer.runner ? " A runner from there gets a card of its own; the one you have stays." : null),
            h("div", {class: "row mt8"}, RB.button(`Look on ${there.host}`, () => {
              led = {to: there.repo, by: answer.repo};
              repo.value = there.address;
              repo.focus();                 // this button goes with the list
              lookUp();
            }, "primary small"))] : null,
          choices.length && !rel.asset ? choiceList(rel) : null,
          hostsSlot,
          rel.asset || choices.length ? runtimeSlot : sourceButton(),
          known.length ? RB.statusLine("info", "Already in the library", `as ${known.join(", ")}`) : null,
          rel.note ? RB.statusLine(rel.replaced ? "warn" : "info", rel.replaced ? "The publisher replaced this release" : "Note", rel.note) : null,
          h("div", {class: "muted small"}, "Installers and scripts in the release are never run, and a launcher only "
            + "when you press Open launcher.", info.license_name || info.license
            ? ` Licence: ${info.license_name || info.license}.` : null))));
      };
      const left = again.wanted || {};
      const first = releases.find(rel => answer.repo === left.repo && rel.tag === left.tag) || releases[0];
      const rows = releases.map((rel, i) => {
        const radio = h("input", {type: "radio", name: "rel", "aria-label": rel.tag});
        radio.addEventListener("change", () => choose(rel));
        if (rel === first) radio.checked = true;
        const choices = rel.choices || [];
        return h("tr", {class: "click", onclick: ev => { if (ev.target !== radio) { radio.checked = true; choose(rel); } }},
          h("td", null, radio), h("td", null, rel.tag, " ", i === 0 ? h("span", {class: "tag"}, "newest") : null,
            rel.prerelease ? h("span", {class: "tag warn"}, "pre-release") : null,
            (rel.in_library || []).length ? h("span", {class: "tag"}, "in library") : null),
          h("td", {class: "sub"}, RB.time(rel.date)),
          h("td", {class: "mono"}, rel.asset ? rel.asset.name : choices.length ? `${choices.length} builds to pick from` : "-"),
          h("td", {class: "sub small"}, rel.asset ? checksWords(rel.asset)
            : rel.elsewhere ? `files on ${rel.elsewhere.host}` : rel.reason || "-"));
      });
      fill(list, info.description ? h("p", {class: "sub small"}, info.description) : null,
        answer.fake ? h("p", {class: "note"}, "Fake mode: constructed releases; the download is simulated.") : null,
        releases.length ? h("div", {class: releases.length > 6 ? "table-wrap tall half" : "table-wrap"}, h("table", null, h("thead", null, h("tr", null, h("th", null, ""),
          h("th", null, "Release"), h("th", null, "Date"), h("th", null, "File"), h("th", null, "Checks"))), h("tbody", null, rows)))
          : RB.statusLine("warn", "No release found", answer.note ? `${answer.note[0].toUpperCase()}${answer.note.slice(1)}.` : "This repository has no release with a Windows build."),
        releases.length ? null : sourceButton(),
        releases.length && answer.note ? h("p", {class: "note"}, answer.note) : null,
        detail);
      if (releases.length) choose(first);
    };
    repo.addEventListener("keydown", ev => { if (ev.key === "Enter") lookUp(); });
    fill(body,
      h("div", {class: "field"}, h("label", null, REPOSITORY),
        h("div", {class: "input-row"}, repo, RB.action("Look up", lookUp)), repositoryNote()),
      h("div", {class: "row mb10"}, pre), list,
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), addButton),
      taskSlot);      // below the button: a second click of a double click must not land on the box's Cancel
    // Opened for a runner that is already in the library (its Update has a question): the repository is filled in and
    // its releases are listed at once. prefill.wait: a site that was never asked before is asked when the user says so.
    if (prefill && prefill.repo) {
      repo.value = prefill.repo;
      waits = !!prefill.wait;
      if (again.programs) pickProgram(again.wanted, again.programs);
      else if (waits) fill(list, RB.statusLine("info", `This runner is on ${RB.hostOf(prefill.repo)}`,
        `rbench asks that site when you press Look up. ${NOT_KNOWN}`));
      else lookUp();
    }
  }

  // Find on a site: what is set there stays for the next time the dialog is opened (not over a reload). list is what a
  // site gave, while the dialog is open; run is the search that was started last, with the list it reads for. That is
  // another one until the site has answered: a site that does not answer takes nothing away that was read. draw shows
  // both.
  const LINES = 50, ASKS = 4;             // a press adds this many lines, or reads so many parts of a site's list
  const SITES = ["git.gtahub.st", "codefloe.com"];
  const SORTS = [["updated", "Newest change first"], ["stars", "Most stars first"], ["name", "By name"]];
  const finding = {site: SITES[0], typed: "", words: "", sort: "updated", released: true, list: null, run: null,
                   draw() {}};
  const sameText = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();
  const up = (a, b) => (a < b ? -1 : a > b ? 1 : 0);
  // The site sorts what it sends, by rules of its own (capital letters first, for example), and its list moves on
  // between two answers. So what was read is put in order here, and a project that comes twice is one line.
  const ORDER = {updated: (a, b) => up(b.updated_utc, a.updated_utc), stars: (a, b) => b.stars - a.stars,
                 name: (a, b) => up(a.name.toLowerCase(), b.name.toLowerCase())};
  const readSoFar = list => [...list.projects.values()].sort(ORDER[finding.sort]);
  const linesOf = list => readSoFar(list).filter(p => !finding.released || p.releases);

  // One search at a time: the one before it is given up, and so is the last one when the dialog closes.
  const stopFinding = () => {
    if (finding.run) finding.run.stop.abort();
    finding.run = null;
  };

  // The next lines of a list. The site cannot leave out projects without releases, so one answer may bring few lines
  // or none: it is asked for the next part of its list until there are enough.
  async function readOn(list) {
    stopFinding();
    const run = finding.run = {list, stop: new AbortController(), busy: true, problem: null};
    const wanted = linesOf(list).length + LINES;
    finding.draw();
    try {
      for (let i = 0; i < ASKS && list.more && linesOf(list).length < wanted; i += 1) {
        const answer = await RB.api.get(`/api/github/projects?site=${enc(list.site)}&words=${enc(list.words)}`
          + `&sort=${list.sort}&page=${list.pages + 1}&word=${enc(list.word)}`, run.stop.signal);
        if (finding.run !== run) return;
        for (const p of answer.projects) {
          const key = p.repo.toLowerCase();
          if (!list.projects.has(key)) list.projects.set(key, p);
        }
        Object.assign(list, {site: answer.site, word: answer.word, total: answer.total, more: answer.more,
                             fake: answer.fake, pages: list.pages + 1, read: list.read + answer.read});
        finding.list = list;
        finding.draw();
      }
    } catch (error) { run.problem = error; }
    run.busy = false;
    if (finding.run === run) finding.draw();
  }

  // What the list holds and what it leaves out, in one line.
  function foundWords(list, lines) {
    const {site, word, words, read, total, more} = list, left = list.projects.size - lines.length;
    if (!read) return word ? `${site} finds no project for "${word}".` : `${site} lists no project.`;
    const several = words.split(/[\s,]+/).filter(Boolean).length > 1;
    const part = !more ? `the ${read}` : `the first ${read}${RB.num(total) ? ` of ${total}` : ""}`;
    return `${RB.plural(lines.length, "project")}${several ? " with all your words" : ""}, from ${part} `
      + `${word ? `that ${site} finds for "${word}"` : `on ${site}`}.`
      + (left ? ` ${left} without a release ${left === 1 ? "is" : "are"} left out.` : "");
  }

  function findTab(ctx, body, _done, prefill, go) {
    const hosts = (RB.data.runners || []).map(r => RB.hostOf((r.source || {}).repo)).filter(Boolean);
    const sites = [...new Set(SITES.concat(hosts))].map(host => [host, host]).concat([["", "another site"]]);
    if (!sites.some(([host]) => host === finding.site)) finding.site = SITES[0];     // its runner was removed
    const typed = h("input", {type: "text", "aria-label": "Name of the site", placeholder: "name of the site",
                              value: finding.typed, oninput: () => { finding.typed = typed.value; }});
    const site = RB.select("Site", sites, finding.site, value => {
      finding.site = value;
      typed.classList.toggle("hidden", !!value);
      if (!value) typed.focus();
    });
    typed.classList.toggle("hidden", !!finding.site);
    const words = h("input", {type: "text", "aria-label": "Words to look for", maxlength: 100, value: finding.words,
                              placeholder: "words to look for, or nothing for all",
                              oninput: () => { finding.words = words.value; }});
    const start = (at, text) => {
      const wanted = {site: at.trim(), words: text.trim(), sort: finding.sort}, {run} = finding;
      if (!wanted.site) { typed.focus(); return; }
      if (run && run.busy && Object.keys(wanted).every(key => run.list[key] === wanted[key])) return;  // a double click
      readOn(Object.assign(wanted, {word: "", projects: new Map(), pages: 0, read: 0, more: true}));
    };
    const search = () => start(finding.site || finding.typed, finding.words);
    for (const input of [typed, words]) input.addEventListener("keydown", ev => { if (ev.key === "Enter") search(); });
    const sort = RB.select("Order", SORTS, finding.sort, value => {
      const {list, run} = finding, last = run ? run.list : list;
      finding.sort = value;
      if (!last) return;
      // What was read is put in the new order at once. When there is more, the site has the beginning in that order.
      if (list && ["site", "words"].every(key => list[key] === last[key]) && (!list.more || list.sort === value)) {
        stopFinding();
        finding.draw();
      } else start(last.site, last.words);
    });
    const released = RB.switchEl("Only projects with releases", finding.released,
      value => { finding.released = value; finding.draw(); });

    // A line of a list stays the same one when others come before it or after it, and keeps the keys.
    const rows = new Map();
    let drawn = null;
    const mine = p => (RB.data.runners || []).some(r => sameText((r.source || {}).repo, p.repo));
    const rowOf = p => h("tr", null,
      h("td", null, h("div", {class: "row tight"}, h("b", {class: "break"}, p.name),
        p.fork ? h("span", {class: "tag", title: "Made from another project"}, "fork") : null,
        p.copy ? h("span", {class: "tag", title: "A copy of a project on another site"}, "copy") : null,
        p.archived ? h("span", {class: "tag", title: "Its owner has closed it: nothing new comes"}, "archived") : null,
        mine(p) ? h("span", {class: "tag"}, "in your library") : null),
        p.about ? h("div", {class: "sub small break"}, p.about) : null),
      h("td", {class: "num"}, String(p.stars)), h("td", {class: "sub"}, RB.time(p.updated_utc)),
      h("td", {class: "num"}, p.releases ? String(p.releases) : h("span", {class: "tag warn"}, "none")),
      h("td", null, RB.button("Look", () => {
        go("release", Object.assign({}, prefill, {repo: p.address, wait: false}));
        const [first] = body.querySelectorAll("input");         // this button goes with the list
        if (first) first.focus();
      }, "small", {"aria-label": `Look at the releases of ${p.name}`})));
    const count = h("p", {class: "muted small", "aria-live": "polite"}), tbody = h("tbody");
    const above = slot(), said = slot("mt8");
    const table = h("div", {class: "table-wrap"}, h("table", null, h("thead", null, h("tr", null,
      h("th", null, "Project"), h("th", {class: "num"}, "Stars"), h("th", null, "Changed"),
      h("th", {class: "num"}, "Releases"), h("th", null, ""))), tbody));
    const more = RB.button("Show more", () => { if (!finding.run || !finding.run.busy) readOn(finding.list); });
    const asking = h("span", {class: "muted small"}), below = h("div", {class: "row mt12"}, more, asking);
    const problemOf = (run, title, then) => (run && run.problem ? [RB.errorBox(run.problem, title),
      run.problem.extra && run.problem.extra.way === "pick" ? h("div", {class: "row mt8"},
        RB.button("Pick a program you downloaded", () => go("pick", prefill), "small")) : null,
      then ? h("p", {class: "small mt8"}, then) : null] : null);
    finding.draw = () => {
      // anew: a search without an answer yet. What is to say of it stands above the list, which is the one before it.
      const {list, run} = finding, anew = run && run.list !== list ? run : null;
      const lines = list ? linesOf(list) : [], keys = document.activeElement, inside = tbody.contains(keys);
      if (drawn !== list) rows.clear();
      drawn = list;
      for (const p of lines) if (!rows.has(p.repo)) rows.set(p.repo, rowOf(p));
      fill(tbody, lines.map(p => rows.get(p.repo)));
      table.hidden = !lines.length;
      const busy = run && run.busy ? `Asking ${run.list.site}...` : "";
      count.textContent = [list ? foundWords(list, lines) : "", anew ? busy : ""].filter(Boolean).join(" ");
      more.hidden = !list || !list.more || !!anew;
      RB.hold(more, !!busy);
      asking.textContent = more.hidden ? "" : busy || "New lines take their place in the order you chose.";
      fill(above, problemOf(anew, "The projects could not be listed",
        lines.length ? "The list below is what was read before, in the order you chose." : null));
      fill(said,
        list && list.fake ? h("p", {class: "note"}, "Fake mode: a constructed list; no site was asked.") : null,
        problemOf(anew ? null : run, "The list could not be read on"));
      // The keys stay on their line. When its list is gone they go to the first one of the new list, and at the end of
      // a list, where "Show more" goes, to the last one.
      if (tbody.contains(keys)) keys.focus({preventScroll: true});
      else if (lines.length && (inside || (keys === more && more.hidden))) {
        tbody.children[inside ? 0 : lines.length - 1].querySelectorAll("button")[0].focus({preventScroll: true});
      }
    };
    table.hidden = more.hidden = true;
    fill(body,
      h("div", {class: "field"}, h("label", null, "Site"), h("div", {class: "input-row"}, site, typed, words,
        RB.button("Search", search, "primary")),
        h("p", {class: "note"}, "A public site that runs Forgejo or Gitea. rbench asks it nothing before you press "
          + "Search. Words are looked for in the names and descriptions of projects, and an owner's name is found "
          + "only together with such a word. Most projects there are no runners.")),
      h("div", {class: "row"}, sort, released),
      h("p", {class: "small mt12"}, h("b", null, NOT_KNOWN)),
      above, count, table, said, below);
    finding.draw();
  }

  const SOURCE_NOTICE = "Building runs this project's own build scripts on this PC with your rights; build only projects you trust. git downloads from GitHub, rustup from static.rust-lang.org and cargo from crates.io.";
  const noticeOf = plan => (plan && typeof plan.notice === "string" && plan.notice) || SOURCE_NOTICE;
  // A plan's commands are {step, argv, cwd, network, text} (older answers: a string or an argv list).
  const commandText = line => typeof line === "string" ? line : Array.isArray(line) ? line.join(" ")
    : line && typeof line.text === "string" ? line.text : line && Array.isArray(line.argv) ? line.argv.join(" ") : String(line);
  const commandLog = plan => h("div", {class: "log"}, (plan.commands || []).map(line => h("div", null,
    line && typeof line === "object" && !Array.isArray(line) && line.step ? h("span", {class: "t"}, line.step) : null,
    commandText(line),
    line && typeof line === "object" && !Array.isArray(line) ? h("span", {class: "muted"},
      [line.cwd ? `  (in ${line.cwd})` : null, line.network ? "  [network]" : null].filter(Boolean).join("")) : null)));
  const envList = plan => plan.env && typeof plan.env === "object" && Object.keys(plan.env).length
    ? h("div", {class: "mt8"}, h("div", {class: "sub small mb6"}, "With these variables set:"),
        h("div", {class: "log short"}, Object.entries(plan.env).map(([key, value]) => h("div", null, `${key}=${value}`)))) : null;
  // Where a missing tool comes from: its installer's address as text to copy (it may be off GitHub) and its winget id.
  const whereToGet = need => {
    const parts = [];
    if (need.winget) {
      const command = `winget install ${need.winget}`;
      parts.push(h("div", {class: "row nowrap"}, h("code", {class: "mono copyable"}, command),
        RB.button("Copy", () => RB.copy(command, "winget command copied"), "ghost small", {"aria-label": `Copy the winget command for ${need.name}`})));
    }
    if (typeof need.url === "string" && need.url) {
      parts.push(h("div", {class: "row nowrap"}, h("span", {class: "sub small"}, "Installer:"), h("code", {class: "mono copyable break"}, need.url),
        RB.button("Copy", () => RB.copy(need.url, "Address copied"), "ghost small", {"aria-label": `Copy the installer address for ${need.name}`})));
    }
    return parts.length ? h("div", {class: "where"}, parts) : null;
  };

  // What builds from source left behind without adding anything ({id, repo, name, in_library, bytes}): no card shows
  // it, so it has a line of its own, on the page and in the box of the build that failed. gone(): after it is removed.
  const leftovers = () => RB.api.get("/api/runners/leftovers").then(answer => answer.leftovers || [], () => []);
  const leftLine = (item, gone) => {
    const name = item.in_library ? RB.nameOf(item.id) : item.name;
    return RB.statusLine("info", `A build of ${name} from source left ${RB.bytes(item.bytes)}`,
      `${item.repo && item.repo !== name ? `${item.repo}. ` : ""}The source and what was built of it so far. rbench `
        + "keeps it, because another try is faster with it.",
      RB.action("Remove", async () => {
        if (!await RB.confirm(`Remove what the build of ${name} left?`, `It goes to the Recycle Bin${item.in_library
          ? "" : ", and so does the build's log"}. The next build of this project starts from the beginning. The space `
          + "is free when you empty the Recycle Bin.", "Remove", {danger: true})) return;
        const told = setTimeout(
          () => RB.toast("info", "It goes to the Recycle Bin, which can take a moment", 15000), 700);
        try { await RB.api.del(`/api/runners/${enc(item.id)}/leftover`); } finally { clearTimeout(told); }
        RB.toast("good", "Moved to the Recycle Bin");
        await gone();
      }, "small", {"aria-label": `Remove what the build of ${name} left`, "data-row": item.id}));
  };

  function sourceTab(ctx, body, done, prefill, go) {
    const repo = h("input", {type: "text", "aria-label": REPOSITORY, placeholder: "https://github.com/owner/name"});
    const other = h("input", {type: "text", "aria-label": "Tag, branch or commit", placeholder: "tag, branch or commit", class: "hidden"});
    const ref = RB.select("Version to build", [["", "newest release tag"], ["@head", "default branch (newest commit)"], ["@other", "other tag, branch or commit"]], "",
      value => { other.classList.toggle("hidden", value !== "@other"); });
    const planSlot = slot(), taskSlot = slot(), fields = [repo, ref, other];
    let plan = null;
    const buildButton = RB.action("Build and add", async () => {
      if (!plan) return;
      const ok = await RB.confirm("Build this project?", noticeOf(plan), "Build and add", {extra: h("div", null,
        h("h3", {class: "mt6"}, "What will run"), commandLog(plan), envList(plan))});
      if (!ok) return;
      const from = plan.repo, filled = fields.map(el => el.value);
      const started = await RB.api.post("/api/runners", Object.assign({kind: "source", plan}, readOf(plan)));
      const back = () => go("source", Object.assign({}, prefill, {filled}));
      showTask(ctx, taskSlot, RB.taskPanel(ctx, started.task, {kind: "build", title: "Source build",
        onDone: (record, box) => {
          tellOfRuntime(ctx, record, box, plan, () => { plan.notice = `${noticeOf(plan)} ${plan.runtime}`; });
          const same = item => String(item.repo).toLowerCase() === from.toLowerCase();
          leftovers().then(list => list.filter(same).forEach(item => {
            const line = leftLine(item, () => line.remove());
            box.append(line);
          }));
          return done(record, box, from, back);
        }}), from);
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
        (plan.needs || []).map(need => RB.statusLine(need.blocking ? "crit" : "warn", `Needed: ${need.name}`, need.detail || null, whereToGet(need))),
        h("h3", {class: "mt12"}, "What will run"),
        commandLog(plan),
        envList(plan),
        (plan.warnings || []).map(w => RB.statusLine("warn", w)),
        h("div", {class: "banner warn mt12"}, RB.icon("warn", 18), h("div", {class: "t"},
          h("div", null, noticeOf(plan)),
          h("div", {class: "muted small"}, "Builds never run during a benchmark; Cancel stops the whole build."))));
      buildButton.disabled = !plan.ready;
    };
    fill(body,
      h("div", {class: "field"}, h("label", null, REPOSITORY),
        h("div", {class: "input-row"}, repo, ref, other, RB.action("Check", makePlan)), repositoryNote()),
      planSlot,
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), buildButton),
      taskSlot);
    if (prefill && prefill.repo) repo.value = prefill.repo;
    if (prefill && prefill.filled) {
      fields.forEach((el, i) => { el.value = prefill.filled[i]; });
      other.classList.toggle("hidden", ref.value !== "@other");
    }
  }

  // tab: "pick" | "release" | "find" | "source"; onAdded() after a runner was added. prefill: {repo, name} to fill in,
  // the dialog's title, and next {text, go(id), fits(id)}: what the end of the dialog offers with the runner that was
  // added, when that is one it fits.
  RB.openAddRunner = (tab, onAdded, prefill) => {
    // The dialog's tasks follow the event stream through a context of their own, closed with the dialog.
    const ctx = {alive: true, offs: [], on(fn) { const off = RB.subscribe(batch => { if (this.alive) fn(batch); }); this.offs.push(off); return off; },
                 later(ms, fn) { setTimeout(() => { if (this.alive) fn(); }, ms); }};
    const body = ctx.body = h("div");
    const leftSlot = ctx.left = slot();     // what a task left to do when the user had gone on: it stays on every tab
    const next = (prefill && prefill.next) || null;
    const names = [["pick", "Pick program"], ["release", "Download release"], ["find", "Find on a site"],
                   ["source", "Build from source"]];
    // from: what the task was to add; back(): opens the tab again that it was started on, as it was filled in.
    const done = async (record, box, from, back) => {
      await RB.loadRunners().catch(() => {});       // first, so that the end box can say the runner's own name
      const here = inPlace(ctx, box);
      if (record && record.status === "failed" && !here) {
        RB.toast("crit", `${from} is not added: ${withStop(plainPart(record.message || "it failed"))} `
          + "To go back to it, see the end of this window.", 10000);
        leftSlot.append(box);
        box.append(h("div", {class: "row mt8"}, RB.button(`Go back to ${from}`, () => {
          RB.dismissTask(record.id);
          box.remove();
          back();
          const inputs = [...body.querySelectorAll("input")];
          (inputs.find(el => el.name === "program") || inputs[0]).focus();
        }, "small")));
      }
      if (record && record.status === "ok") {
        const result = record.result || {};
        const id = result.runner || result.id || null;
        const name = result.display_name || (id ? RB.nameOf(id) : null) || result.name || id;
        const said = result.added === false ? `${name || "This build"} was already in your library`
          : name ? `${name} is added` : "The runner is added";
        const onward = next && id && (!next.fits || next.fits(id));
        const nvidia = ctx.alive && id ? RB.nvidiaLine(id, result.build) : null;
        if (nvidia) nvShown.add(record.id);
        if (nvidia && !here) leftSlot.append(nvidia);
        RB.toast("good", !here ? said + (nvidia ? ". To set its NVIDIA profile, see the end of this window." : "")
          : result.added === false ? "Already in your library" : "Runner added");
        // A clear end in the dialog itself: the form goes, so its button cannot be pressed a second time.
        if (here) fill(body, h("div", {class: "banner ok mt12", role: "status"}, RB.icon("good", 20), h("div", {class: "t"},
          h("h2", null, said),
          h("div", {class: "sub"}, result.added === false
            ? `${result.same || "This exact build is there already, so nothing was added."} You can close this window.`
            : result.unchecked ? `It is in your library. ${asSentence(result.unchecked)} You can close this window.`
            : "It is checked and in your library. You can close this window."))),
          nvidia,
          h("div", {class: "row end mt12"}, onward ? null : RB.button("Add another runner", () => show(current), "ghost"),
            RB.button(onward ? "Close" : "Done", RB.closeModal, onward ? "ghost" : "primary"),
            onward ? RB.button(next.text, () => { RB.closeModal(); next.go(id); }, "primary") : null));
        if (onAdded) onAdded(record);
      }
    };
    let current = "pick";
    const show = (id, filled) => {
      current = id;
      for (const b of buttons) b.setAttribute("aria-selected", b.dataset.tab === id ? "true" : "false");
      for (const b of buttons) b.tabIndex = b.dataset.tab === id ? 0 : -1;
      const tabs = {pick: pickTab, release: releaseTab, find: findTab, source: sourceTab};
      tabs[id](ctx, body, done, filled || prefill, show);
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
    RB.modal(h("div", null, h("div", {class: "card-h flat"}, h("h1", null, (prefill && prefill.title) || "Add runner"), RB.button("Close", RB.closeModal, "ghost", {"aria-label": "Close"})),
      h("div", {class: "mtabs", role: "tablist", "aria-label": "How to add the runner"}, buttons), body, leftSlot),
      {label: "Add runner", onClose: () => {
        ctx.alive = false;
        for (const off of ctx.offs) off();
        stopFinding();
        finding.list = null;                // the next time it would no longer be what the site has
      }});
    show(names.some(n => n[0] === tab) ? tab : "pick");
    buttons.find(b => b.dataset.tab === (tab || "pick")).focus();
  };

  // ------------------------------------------------------------------ runner cards

  function updateBadge(runner) {
    const update = runner.update || {};
    if (runner.unavailable_since) return RB.badge("warn", `no longer on ${RB.siteOf((runner.source || {}).repo)}`);
    if (update.available) return RB.badge("info", `${update.available} available`);
    // Looked for and not learned: the site did not answer, or the picked program is gone. That is not "up to date".
    const found = update.results || [];
    const known = found.length > 0 && !found.some(item => item.error);
    if (update.checked_utc) return known ? RB.badge("good", "up to date") : RB.badge("warn", "updates not known");
    return null;
  }

  // The buttons of a build stand in a row of their own below it, as wide as the card (app.css, .builds): beside the
  // other columns they lay outside of it, where nobody saw them.
  function buildsTable(ctx, runner) {
    const library = RB.isLibrary(runner);
    return h("div", {class: "table-wrap builds"}, h("table", null,
      h("thead", null, h("tr", null, h("th", null, "Build"), h("th", null, "From"), h("th", null, "Added"), h("th", null, "NVIDIA profile"))),
      h("tbody", null, (runner.builds || []).map(build => {
        const row = {"data-row": build.key};
        return [h("tr", {"data-build": build.key},
          h("td", null, build.label || build.key, build.key === runner.default_build ? h("span", {class: "tag"}, " default") : null,
            h("div", {class: "muted small mono"}, build.exe_sha256 ? `exe ${RB.short(build.exe_sha256, 12)}` : build.key || "")),
          h("td", {class: "sub small"}, [RB.sourceWords(build.kind, (runner.source || {}).repo), build.tag, build.commit ? RB.short(build.commit, 10) : null].filter(Boolean).join(", ")),
          h("td", {class: "sub small"}, RB.time(build.added_utc)),
          h("td", {class: "sub small"}, nvWords(runner, build))),
        library ? h("tr", {"data-build": build.key, class: "acts"}, h("td", {colspan: 4},
          h("div", {class: "row", role: "group", "aria-label": build.label || build.key},
            build.key !== runner.default_build ? RB.action("Set default", async () => {
              await RB.api.put(`/api/runners/${enc(runner.id)}`, {default_build: build.key});
              RB.toast("good", `${build.label} is the default build`);
              await runnersChanged();
            }, "ghost small", row) : null,
            RB.action("Apply NVIDIA profile", async () => {
              const ok = await RB.confirm("Apply the NVIDIA profile?", "The runner's own program writes its setting into NVIDIA's driver, under the program's name. Windows asks once for administrator rights, unless the runner says that the setting is there already.", "Apply");
              if (!ok) return;
              const answer = await applyNvidia(runner.id, build.key);
              RB.toast(applied(answer) ? "good" : "warn", answer.text || RB.words(answer.state));
              await runnersChanged();
            }, "ghost small", row),
            (runner.builds || []).length > 1 ? RB.action("Remove", async () => {
              const ok = await RB.confirm(`Remove ${build.label}?`, "Its folder goes to the Recycle Bin. Runs made with it keep their results.", "Remove build", {danger: true});
              if (!ok) return;
              await RB.api.del(`/api/runners/${enc(runner.id)}/builds/${enc(build.key)}`);
              RB.toast("good", "Build removed");
              await runnersChanged();
            }, "ghost small", row) : null))) : null];
      }))));
  }

  const dialogOpen = () => document.getElementById("modalBack").classList.contains("open");
  const ADDING = ["download", "build", "unpack"];                          // the tasks that add a build
  // What a task does, as the card's button that starts it says it.
  const TASK_TITLES = {download: "Update of", build: "Rebuild of", unpack: "New build of", play: "Play:",
                       launcher: "Launcher of"};
  const taskTitle = task => TASK_TITLES[task.kind] && (RB.runner(task.runner) || RB.removedName(task.runner))
    ? `${TASK_TITLES[task.kind]} ${RB.nameOf(task.runner)}` : RB.taskWords(task.kind);

  // A card's button whose dialog needs an answer first, which can take a while. waiting() is called at the press; what
  // it gives says at the answer whether the user still waits, or went on: to another such button, a dialog or a page.
  let asked = 0;
  const waiting = () => {
    const mine = ++asked, page = window.location.hash;
    return () => mine === asked && !dialogOpen() && window.location.hash === page;
  };
  // Enter held down on such a button goes on pressing in the dialog, and started the game from the menu of Play: on the
  // button that has the keys there only a new press counts. So it does on the card's Open launcher, which starts a
  // program without a dialog, and has the keys again when its dialog closes.
  const NEW_PRESS = {onkeydown: ev => { if (ev.repeat && ev.key === "Enter") ev.preventDefault(); }};

  // ------------------------------------------------------------------ Play and its saves

  const newestWords = (newest, at = RB.stamp) => !newest ? "no save yet"
    : `${newest.title || "a save"}${newest.utc ? ", " + at(newest.utc) : ""}`;
  const utcOf = save => RB.utc(((save && save.newest) || {}).utc);           // when a line about a save is pointed at
  const playedWith = (id, words) => id ? `, ${words} ${RB.nameOf(id)}` : "";
  const backupWords = item => `Backup of ${RB.stamp(item.utc)}${item.damaged ? ", damaged" : ""}`;
  const inIt = ({newest, backups}) => newest || !backups.length ? newestWords(newest)
    : "No save is in it now, but it has backups";
  const ownSave = id => `${RB.nameOf(id)}'s own save`;
  const COPIED = "rbench makes a copy. The original stays as it is.";
  const PICK_ONE = "Pick the folder 7952987A, the one that holds it, or one a little above.";
  const isFolder = one => !!one.start && one.start.folder === null;

  // What the Play menu offers a runner for the saves there are (GET .../playthrough), the one to go on with first:
  // [{id, title, detail, from}]. from: what it can start from, [{words, save, start, hint, utc}] (save and start: the
  // body of the POST; utc: what the entry says when it is pointed at); more than one, or one with a hint, is a list to
  // pick from. What is not possible now is not there. A save that was found says in which folder it lies: two launchers
  // may have one of the same name.
  RB.playChoices = (state, id) => {
    const {main, own, sources} = state, name = RB.nameOf(id);
    const to = (save, list) => list.filter(Boolean).map(item => Object.assign({save}, item));
    const saves = [
      ...sources.runners.map(s => ({start: {runner: s.runner}, hint: COPIED, utc: utcOf(s),
                                    words: `${ownSave(s.runner)}: ${newestWords(s.newest)}`})),
      ...sources.earlier.map(s => ({start: {earlier: s.id}, utc: utcOf(s),
                                    words: `Earlier main save: ${s.newest ? newestWords(s.newest) : "only its backups"}`
                                      + playedWith(s.runner, "last played with"),
                                    hint: "It is the main save again as you left it, with its backups."})),
      ...sources.found.map(s => ({start: {folder: s.path}, hint: `${COPIED} It lies in ${s.path}`, utc: utcOf(s),
                                  words: newestWords(s.newest) + playedWith(s.runner, "played with")
                                    + (s.where ? `, in ${s.where}` : "")}))];
    const folder = {start: {folder: null}, words: "A save from a folder"};
    const mine = own && own.newest
      ? {start: {runner: id}, hint: COPIED, utc: utcOf(own),
         words: `${ownSave(id)}: ${newestWords(own.newest)}`} : null;
    // A backup of a save that a session had damaged comes after those that can be read.
    const backups = (save, settings) => !state[save] ? [] : to(save, [false, true].flatMap(damaged =>
      state[save].backups.filter(item => !!item.damaged === damaged).map(item => ({
        start: {backup: item.id}, hint: `What you have now is backed up first. ${settings}`, utc: RB.utc(item.utc),
        words: (!main || !own ? "" : save === "main" ? "Main save. " : `${ownSave(id)}. `) + backupWords(item)
          + `: ${newestWords(item.newest)}` + playedWith(save === "main" && item.runner, "played with")}))));
    const back = [...backups("main", "Each runner keeps its settings."),
                  ...backups("own", `The settings of ${name} go back too.`)];
    const shared = "It becomes your main save, which all runners share.";
    const goOn = {
      main: main && {id: "main", title: "Continue my main save", from: to("main", [{start: null}]),
                     detail: `${inIt(main)}${playedWith(main.runner, "last played with")}. `
                       + "All runners share it."},
      own: own && {id: "own", title: `Continue ${ownSave(id)}`, from: to("own", [{start: null}]),
                   detail: `${inIt(own)}. Only ${name} plays on it.`}};
    const other = {id: "other", detail: shared, from: to("main", [main && mine, ...saves, folder]),
                   title: main || own ? "Play another save" : saves.length ? "Play a save I have"
                     : "Play a save from a folder"};
    const fresh = {id: "new", title: "Start a new game", detail: shared, from: to("main", [{start: "new"}])};
    return [
      goOn[state.choice], state.choice === "own" ? goOn.main : goOn.own,
      !main && mine && {id: "share", title: "Make it the main save of all runners",
        detail: `rbench makes a copy, and you go on from there with any runner. ${ownSave(id)} stays as it is.`,
        from: to("main", [{start: mine.start}])},
      ...(main || own || saves.length ? [other, fresh] : [fresh, other]),
      !own && {id: "separate", title: `Keep a separate save for ${name}`, detail: `Only ${name} plays on it.`,
        from: to("own", [
          main && main.newest && {start: {main: true}, utc: utcOf(main),
                                  words: `A copy of the main save: ${newestWords(main.newest)}`},
          ...saves.map(item => item.start.earlier ? Object.assign({}, item, {hint: COPIED}) : item),
          {start: "new", words: "A new game"}, folder])},
      back.length > 0 && {id: "back", title: "Go back to a backup",
        detail: "The save as it was before an earlier session.", from: back},
    ].filter(Boolean);
  };

  // look: also for saves on this PC that one can start from. That can take a moment, so only the menu asks for it.
  const savesOf = (id, look) => RB.api.get(`/api/runners/${enc(id)}/playthrough?look=${look ? 1 : 0}`);
  // Play, or go back. state: what the page showed of the saves; with another main save by now nothing is done. What the
  // box of an earlier session says of the save no longer holds then.
  const boxLines = [];
  const actOnSave = async (id, state, body) => {
    const answer = await RB.api.post(`/api/runners/${enc(id)}/playthrough`,
      Object.assign({main: state.main ? state.main.id : null}, body));
    for (const line of boxLines.splice(0)) line.remove();
    return answer;
  };

  // What a session left worse than it found it (playthrough.trouble), in words: [title, detail]. A time in them has the
  // form of the engine's sentences, which the line shows as the PC's own (RB.said).
  RB.troubleWords = (trouble, save, id) => {
    const whose = save === "main" ? "your main save" : ownSave(id);
    const session = `session${trouble.runner ? ` with ${RB.nameOf(trouble.runner)}` : ""}`;
    const at = utc => RB.utc(utc) || RB.stamp(utc);
    const named = list => list.filter(item => item.slot).map(item => newestWords(item, at)).join("; ");
    const lost = named(trouble.lost), damaged = named(trouble.damaged);
    const part = [...trouble.lost, ...trouble.damaged].some(item => !item.slot);
    const deleted = !part && !damaged;                                // the player may have done that in the game
    const one = trouble.lost.length === 1;
    return [
      deleted ? `Since a ${session} ${one ? "a save is" : "saves are"} missing in ${whose}`
        : `A ${session} left ${whose} damaged`,
      [damaged && `Cannot be read any more: ${damaged}.`, lost && `Missing: ${lost}.`,
       part && "A part that the game needs is missing or cannot be read.",
       deleted && `If you deleted ${one ? "it" : "them"} in the game, all is well.`,
       `"Go back" makes it what it was on ${at(trouble.utc)}, before that session.`,
       save === "own" && `The settings of ${RB.nameOf(id)} go back too.`,
       "What is there now is kept as a backup."].filter(Boolean).join(" ")];
  };
  // done(kind, words): what came of "Go back". It is asked anew, because the line may have stood there for a while.
  const troubleLine = (trouble, save, id, done) => {
    const [title, detail] = RB.troubleWords(trouble, save, id);
    return RB.statusLine("warn", title, detail, RB.action("Go back", async () => {
      const state = await savesOf(id), now = state[save] && state[save].trouble;
      const same = !!now && now.backup === trouble.backup;
      if (same) await actOnSave(id, state, {action: "restore", save, backup: trouble.backup});
      const said = same ? ["good", "Your save is as it was before that session"]
        : ["info", "Nothing was done: the save was played or changed since. Play has \"Go back to a backup\"."];
      RB.toast(...said);
      await done(...said);
    }, "small"));
  };
  // The end of a Play: when its session left the save worse, its box says so, with the way back. Asked anew, because a
  // box of a while ago is drawn again with the page, and the user may have gone back since.
  RB.playEnded = async (record, box) => {
    const {trouble, save, runner} = (record && record.result) || {};
    if (!trouble) return;
    const now = (await savesOf(runner).catch(() => ({})))[save];
    if (!now || !now.trouble || now.trouble.backup !== trouble.backup) return;
    const line = troubleLine(now.trouble, save, runner, (kind, words) => {
      line.remove();
      box.append(RB.statusLine(kind, words));
      const next = box.querySelector("button");
      if (next) next.focus({preventScroll: true});
    });
    box.append(line);
    boxLines.push(line);
  };

  // Play: a menu that asks which save to play on. The one to go on with is picked and the button has the keys, so
  // that Play and Enter go on.
  async function playMain(runner, startTask) {
    let picked = null, close = null, saves = null;
    const waits = waiting();
    const list = h("div", {role: "radiogroup", "aria-label": "Which save to play on"});
    const kept = h("p", {class: "small mt8", hidden: true});
    const looking = h("p", {class: "small mt8", hidden: true}, "rbench is still looking for saves on this PC. If yours "
      + "is missing, open this menu again in a moment.");
    const play = RB.action("Play", async () => {
      if (picked.asks() && !await picked.browse()) return;
      const {save, start} = picked.item();
      // The default build of now: an update may have ended under the open menu, and the card names what it brought.
      const build = (RB.runner(runner.id) || runner).default_build;
      const answer = await actOnSave(runner.id, saves, {action: "play", build, save, start});
      close();
      startTask(answer, () => `Play: ${RB.nameOf(runner.id)}`);
    }, "primary", NEW_PRESS);
    const row = (choice, state, first) => {
      const listed = choice.from.length > 1 || !!choice.from[0].hint;
      let at = 0, folder = null, said = PICK_ONE;
      const hint = h("div", {class: "muted small break mt6"}), more = h("div", {class: "pick-more", hidden: true});
      const inFolder = () => isFolder(choice.from[at]);
      const item = () => inFolder() && folder ? Object.assign({}, choice.from[at], {start: {folder}}) : choice.from[at];
      // The folder is read when it is picked: a folder without a save is said at once and not after Play.
      const browse = async () => {
        const path = await RB.pickFolder("data_folder");
        if (!path) return false;
        folder = null;
        try {
          const data = await RB.api.post("/api/setup/save", {action: "import", folder: path});
          folder = path;
          said = `${newestWords(data.slots[0])}, in ${path}. ${COPIED}`;
        } catch (error) {
          said = error.code === "not_found" ? `No save was found in ${path}. ${PICK_ONE}`
            : asSentence(RB.errorText(error));
        }
        show();
        return !!folder;
      };
      const button = RB.action("Browse", browse, "small mt6");
      const show = () => {
        button.classList.toggle("hidden", !inFolder());
        hint.textContent = inFolder() ? said : choice.from[at].hint || "";
      };
      const pick = () => {
        if (picked) picked.more.hidden = true;
        picked = {item, browse, more, asks: () => inFolder() && !folder};
        more.hidden = !listed && !inFolder();
        const now = state.main, {save, start} = item();
        const replaced = now && save === "main" && start && !start.backup && (now.newest || now.backups.length);
        kept.hidden = !replaced;
        kept.textContent = !replaced ? "" : `Your main save now (${newestWords(now.newest)}) stays whole as an earlier `
          + "main save. You find it under \"Play another save\".";
      };
      const radio = h("input", {type: "radio", name: "play-save", onchange: pick,
                                onkeydown: ev => { if (ev.key === "Enter") play.click(); }});
      if (listed) {
        more.append(RB.select(choice.title, choice.from.map((one, i) => [i, one.words, one.utc]), 0,
          value => { at = Number(value); show(); pick(); }));
      }
      if (choice.from.some(isFolder)) more.append(button);
      more.append(hint);
      show();
      if (first) { radio.checked = true; pick(); }
      return h("div", {class: "pick"}, h("label", null, radio, h("div", {class: "t"}, h("div", null, choice.title),
        h("div", {class: "muted small break", title: utcOf(state[choice.id])}, choice.detail))), more);
    };
    const load = async () => {
      const state = saves = await savesOf(runner.id, true);
      picked = null;
      looking.hidden = !state.sources.looking;
      fill(list, ["main", "own"].filter(save => state[save] && state[save].trouble)
        .map(save => troubleLine(state[save].trouble, save, runner.id, async () => { await load(); play.focus(); })),
        RB.playChoices(state, runner.id).map((choice, i) => row(choice, state, i === 0)));
    };
    await load();
    if (!waits()) return;
    const title = `Play ${runner.display_name}`;
    close = RB.modal(h("div", null, h("h1", null, title), list, looking, kept,
      h("p", {class: "note mt8"}, "Each runner keeps its own settings. rbench backs the save up before each session, "
        + "and benchmarks never use it."),
      h("div", {class: "row end mt12"}, RB.button("Cancel", () => close(), "ghost"), play)),
      {narrow: true, label: title});
    play.focus();
  }

  RB.playMain = playMain;

  // "Main save" under More: the backups of the main save and of the runner's own, and where the saves lie.
  async function mainSave(runner) {
    const state = await savesOf(runner.id);
    if (!state.main && !state.own) {
      RB.toast("info", `There is no main save yet, and ${runner.display_name} has none of its own. Play makes one.`);
      return;
    }
    let close = null;
    const part = save => {
      const {newest, runner: last, backups} = state[save], main = save === "main";
      const restored = (main
        ? "Your main save becomes what it was then, for all runners. Each runner keeps its settings."
        : "Your save and settings become what they were then.") + " What you have now is backed up first.";
      const restore = item => RB.action("Restore", async () => {
        if (!await RB.confirm("Go back to this backup?", restored, "Restore")) return;
        await actOnSave(runner.id, state, {action: "restore", save, backup: item.id});
        RB.toast("good", "Backup restored");
        close();
      }, "small");
      return h("section", {class: "mt16"},
        h("div", {class: "row between"}, h("h2", null, main ? "The main save of all runners" : ownSave(runner.id)),
          RB.action("Open folder", () => RB.api.post(`/api/runners/${enc(runner.id)}/playthrough`,
            {action: "open", save}), "ghost small")),
        h("p", {class: "sub", title: utcOf(state[save])}, (newest || !backups.length ? "Newest save: " : "")
          + inIt(state[save]) + playedWith(main && last, "last played with")),
        backups.map(item => h("div", {class: "row between mt8"},
          h("div", null, h("div", {title: RB.utc(item.utc)}, backupWords(item)),
            h("div", {class: "muted small", title: utcOf(item)},
            newestWords(item.newest) + playedWith(main && item.runner, "played with"),
            ` · ${RB.bytes(item.bytes || 0)}`)),
          restore(item))),
        backups.length ? null : h("p", {class: "muted small"}, "No backup yet: rbench makes one before each session."));
    };
    close = RB.modal(h("div", null, h("h1", null, "Main save"), ["main", "own"].filter(save => state[save]).map(part),
      h("div", {class: "row end mt16"}, RB.button("Close", () => close(), "primary"))),
      {narrow: true, label: "Main save"});
  }

  // ------------------------------------------------------------------ the runner's own launcher

  // rbench knows which launcher a runner has, or looks for one: the page sends the runner's id and never a path.
  const postLauncher = (id, body) => RB.api.post(`/api/runners/${enc(id)}/launcher`, body);
  const tellOpened = ({opened, again, simulated}) => RB.toast(again || simulated ? "info" : "good",
    simulated ? `Fake mode: ${opened} would start now. Nothing was started.`
      : again ? `${opened} is open already. rbench has asked Windows to bring it to the front.`
      : `Started ${opened}. Its window can take a moment.`);
  const sizeOf = bytes => bytes ? ` (${RB.bytes(bytes)})` : "";
  // Why rbench's copy of a launcher stays on this PC.
  const STAYS = {save: "a save is in its folder", game: "the game file that rbench uses is in its folder",
                 kept: "its folder could not be moved"};
  // One that stayed when another took its place, and that nothing keeps any more (`older` of the route's answers).
  const OLDER = "older launcher that rbench took from a release goes to the Recycle Bin with everything in its folder: "
    + "its settings, and game files that it put there.";

  // Open launcher: the known one starts. Without one, or to take another one (look), a dialog says what was found.
  async function openLauncher(runner, startTask, look) {
    const waits = waiting();
    const told = look || !runner.launcher ? setTimeout(() => RB.toast("info",
      `Looking for the launcher of ${runner.display_name}. That can take a moment.`), 700) : null;
    let answer;
    try { answer = await postLauncher(runner.id, {action: look ? "look" : "open"}); } finally { clearTimeout(told); }
    if (answer.opened) tellOpened(answer);
    else if (waits()) launcherDialog(runner, answer.ask, startTask);
  }

  // What the dialog says of a launcher that was found: offer.kind "zip" (it is in the release's zip) or "file" (the
  // release has it as a file of its own). pick: the list to pick from when there are several, else null.
  const offerLines = (offer, pick) => {
    const file = offer.kind === "file", release = `Release ${offer.tag}`, [first] = offer.programs, {hosts} = offer;
    return [
      pick ? [h("p", null, file ? `${release} has more than one launcher as a file of its own.`
        : `${release} brings more than one program that can be its launcher.`,
        " Pick one; you can change it later under More, Launcher."),
        h("div", {class: "field"}, h("label", null, "Launcher"), pick)]
      : h("p", null, file ? `${release} has the launcher as a file of its own: `
        : `${release} brings ${first.named ? "a launcher" : "a program that looks like its launcher"}: `,
        fileName(first.name), file ? sizeOf(first.bytes) : null, "."),
      file ? [h("p", null, `rbench downloads it from ${hosts ? `${inWords(hosts)}, and from nowhere else` : "GitHub"}`,
        offer.checked ? `${hosts ? "," : ""} and checks it against the SHA-256 that is published for it.`
          : offer.sized ? ". No SHA-256 is published for it, so rbench can check only its size."
          : ". The release gives neither a size nor a SHA-256, so rbench cannot check that the file is the right one."),
        hosts ? h("p", null, h("b", null, NOT_KNOWN)) : null,
        h("p", null, "If the launcher asks for the runner's program, let it install one of its own. Do not give it the "
          + "one in rbench's library: it would change what you measure.")]
      : h("p", null, `rbench unpacks the whole release once more${sizeOf(offer.bytes)}, into a folder for the `
        + "launcher alone, because launchers change files beside them. Your builds here stay as they are.")];
  };
  // ... and why none was found.
  const noLauncher = (name, {why, tag, detail}) => ({
    none: `${tag ? `Release ${tag} has` : "Its releases have"} no launcher that rbench can recognise.`,
    unknown: `${name} was added as a program, so rbench does not know where to look for its launcher.`,
    source: `${name} has no build from a release here, and its releases have no launcher as a file of its own. To take `
      + "one out of a release, add that release first: Add runner, Download release.",
    "no-zip": `rbench no longer has the file of release ${tag}, so it cannot look into it. Adding that release again `
      + "brings the file back.",
    site: `rbench could not look for one: ${withStop(detail || "the site did not answer")}`}[why]);

  // ask: what rbench found (the route's answer). It is asked once: from then on the card's button starts it.
  function launcherDialog(runner, ask, startTask) {
    const name = runner.display_name, {offer, gone, renamed} = ask;
    const title = offer ? `Open ${name}'s launcher?` : `No launcher found for ${name}`;
    const told = {copy: ask.copy, older: ask.older};
    const programs = offer ? offer.programs : [], several = programs.length > 1;
    let close = null, picked = programs[0];
    const choose = async () => {
      let answer;
      try { answer = await postLauncher(runner.id, Object.assign({action: "choose"}, told)); } catch (error) {
        if (error.extra && error.extra.chosen) { close(); runnersChanged(); }          // only its start failed
        throw error;
      }
      if (!answer.opened) return;                             // Cancel in Windows' dialog leads back to this one
      close();
      tellOpened(answer);
      await runnersChanged();
    };
    const take = async () => {
      const started = await postLauncher(runner.id, Object.assign({action: "take", program: picked.program}, told,
        offer.take, offer.hosts ? {hosts: offer.hosts} : {}));
      close();
      startTask(started, () => `Launcher of ${RB.nameOf(runner.id)}`);
    };
    const labelOf = item => (programs.filter(one => one.name === item.name).length > 1 ? item.program : item.name)
      + (offer.kind === "file" ? sizeOf(item.bytes) : "");
    const pick = several ? RB.select("Launcher", programs.map((item, i) => [i, labelOf(item)]), 0,
      value => { picked = programs[Number(value)]; }) : null;
    const cancel = RB.button("Cancel", () => close(), "ghost", NEW_PRESS);
    close = RB.modal(h("div", null, h("h1", null, title),
      gone ? h("p", null, "rbench does not find ", fileName(gone), " where it was. ",
        ask.copy ? "An update" : "Its drive may be off, an update",
        " may have given it another name, or a virus scanner may have removed it.") : null,
      offer ? [offerLines(offer, pick),
        h("p", null, "Do you use this launcher on this PC already? Then press \"Use the one I have\": a second copy "
          + "could change the settings of yours.")]
      : renamed ? h("p", null, "Its folder is still there, with its settings. \"Choose the launcher\" opens it: pick "
        + "the program there if it has another name now.")
      : [h("p", null, RB.said(noLauncher(name, ask))),
        h("p", null, "If you have its launcher on this PC, choose the program (.exe) once. From then on \"Open "
          + "launcher\" starts it where it is.")],
      ask.copy ? h("p", null, offer ? "The" : "If you choose a program from another folder, the", " launcher you have "
        + "now goes to the Recycle Bin with everything in its folder: its settings, and game files that it put there. "
        + "It stays when a save is in its folder, or the game file that rbench uses.",
        offer ? " The new one starts afresh." : null) : null,
      ask.older ? h("p", null, offer ? "An " : "When you choose a program, an ", OLDER) : null,
      h("p", {class: "note mt12"}, "It is a program of the runner's own project, not a part of rbench, and Windows may "
        + "ask before it starts. At its first start it may ask where your game is and download more files. A game you "
        + "start there plays on the launcher's own save, not on your main save."),
      h("div", {class: "row end mt12"},
        offer ? RB.action("Use the one I have", choose, "ghost") : null,
        renamed ? RB.action("Look in the release again", () => {
          close();
          return openLauncher(runner, startTask, true);
        }, "ghost") : null,
        cancel,
        offer ? RB.action(offer.kind === "file" ? "Download and open" : "Open launcher", take, "primary")
          : RB.action("Choose the launcher", choose, "primary"))),
      {narrow: true, label: title});
    (pick || cancel).focus();                    // a second Enter must not start what the user has not read of yet
  }

  // "Launcher" under More: which one the button starts, where it lies, and the way to another one or to none.
  async function launcherInfo(runner, startTask) {
    const waits = waiting(), {name, tag, copy, bytes} = await postLauncher(runner.id, {action: "info"});
    if (!waits()) return;
    const title = `Launcher of ${runner.display_name}`;
    let close = null, open = true;
    // What becomes of the folder, or null when rbench only forgets where the user's own program is.
    const question = ({holds, older, bytes}) => {
      const too = older ? ` An ${OLDER}` : "";
      if (holds) return ["Forget the launcher?", `It stays on this PC, because ${STAYS[holds]}. `
        + (holds === "save" ? "The menu of Play still lists the save. " : "") + "If you want to delete the folder, "
        + `press Open folder first and do that yourself.${too}`, "Forget"];
      if (copy) return ["Remove the launcher?", "Its folder goes to the Recycle Bin with everything in it "
        + `(${RB.bytes(bytes)} now): its settings, and game files that it put there.${too}`, "Remove"];
      return older ? ["Remove the launcher?", `rbench forgets it, and the program stays where it is.${too}`, "Remove"]
        : null;
    };
    const remove = async () => {
      // Asked again: "Open folder" leads there, and what kept the folder may be out of it since the dialog was opened.
      const now = await postLauncher(runner.id, {action: "info"}), {holds, older} = now;
      if (!open) return;                                              // the user closed the dialog meanwhile
      if (now.name !== name || now.copy !== copy) {                   // another window took another launcher
        close();
        return launcherInfo(runner, startTask);
      }
      const asks = question(now);
      if (asks && !await RB.confirm(...asks, {danger: !holds || older})) return;
      const {left} = await postLauncher(runner.id, {action: "remove", copy: copy && !holds, older});
      RB.toast(left === "kept" ? "warn" : "good",
        !copy ? "rbench has forgotten this launcher. The program stays where it is."
          : !STAYS[left] ? "Launcher removed"
          : `${left === "kept" ? "The launcher" : "rbench has forgotten this launcher. It"} stays on this PC, because `
            + `${STAYS[left]}.`);
      close();
      await runnersChanged();
    };
    close = RB.modal(h("div", null, h("h1", null, title),
      h("p", null, "Open launcher starts ", fileName(name), copy ? `${tag ? ` from release ${tag}` : ""}. It lies in a `
        + `folder of its own (${RB.bytes(bytes)} now). Update on the card changes only the builds here. If the `
        + "launcher cannot update itself, \"Use another\" looks for one again."
        : ", which you chose on this PC. rbench made no copy of it."),
      h("p", {class: "note mt12"}, "A game you start there plays on the launcher's own save. To go on with that save "
        + "here, quit the game, press Play and pick it there."),
      h("div", {class: "row end mt12"},
        RB.action("Open folder", () => postLauncher(runner.id, {action: "folder"}), "ghost", NEW_PRESS),
        RB.action("Use another", () => { close(); return openLauncher(runner, startTask, true); }, "ghost"),
        RB.action("Remove", remove, "ghost danger"),
        RB.button("Close", () => close(), "primary"))),
      {narrow: true, label: title, onClose: () => { open = false; }});
  }

  function runnerCard(ctx, runner, startTask) {
    const library = RB.isLibrary(runner);
    const source = runner.source || {};
    const kind = RB.runnerSource(runner);
    const elsewhere = RB.hostOf(source.repo);     // on another site than GitHub: its address gets a line of its own
    const badge = slot("row"), facts = slot(), main = slot("row"), buildsBox = slot("hidden mt8");
    const name = h("span"), address = elsewhere
      ? RB.addressText(source.address || source.repo, runner.display_name || runner.id, source.repo) : null;
    // The card's first button does what its badge offers, and else what fits where the runner came from. While a press
    // is under way it stays as it is, and takes no second one; what a look found meanwhile shows when the press ends.
    // Nor does it take one while a task adds a build to this runner: that would fetch or build the same again.
    let mainKind = null, mainButton = null, latest = null;
    const mainAction = (label, press, attrs) => RB.action(label,
      () => press().finally(() => ctx.later(0, () => showMain(latest))), "", attrs);
    const mainActions = {source: () => mainAction("Rebuild", async () => {
      startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`, {kind: "rebuild"}), () => `Rebuild of ${runner.display_name}`);
    }), picked: () => mainAction("Add new build", async () => {
      const version = versionInput();
      version.need(false);
      const ok = await RB.confirm(`Add a new build of ${runner.display_name}?`, "rbench adds the program at its original place again, as a new build. Name its version so results can tell the builds apart.", "Add build", {extra: version.field});
      if (!ok) return;
      startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`, {kind: "picked", version: version.value.trim() || null}), () => `New build of ${runner.display_name}`);
    }, {title: "Adds the program at its original place again, as a new build"}), release: () => mainAction("Update", async () => {
      startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`, {kind: "release"}), () => `Update of ${runner.display_name}`);
    })};
    const showMain = update => {
      latest = update;
      if (mainButton && mainButton.getAttribute("aria-busy") === "true") return;
      const newer = Boolean(update && update.available);
      const wanted = [newer ? {release: "release", rebuild: "source", "picked-changed": "picked"}[update.kind] : null, kind]
        .find(name => mainActions[name]) || "release";
      // Not under a dialog, which may give the keys back to it: it changes when the dialog has closed.
      if (wanted !== mainKind && !(mainButton && dialogOpen())) {
        const keys = mainButton && mainButton === document.activeElement;
        mainKind = wanted;
        fill(main, mainButton = mainActions[wanted]());
        if (keys) mainButton.focus({preventScroll: true});
      }
      mainButton.classList.toggle("primary", newer || wanted !== "release");
      RB.hold(mainButton, RB.tasksRunning().some(task => task.runner === runner.id && ADDING.includes(task.kind)));
    };
    const play = library ? RB.action("Play", () => playMain(runner, startTask), "",
      {title: "Play your own game with this runner: pick the save, or go on with the last one"}) : null;
    const launch = library ? RB.action("Open launcher", () => openLauncher(runner, startTask), "",
      Object.assign({title: "Starts the runner's own launcher, a program from the runner's project"}, NEW_PRESS)) : null;
    const launcherMore = library ? RB.action("Launcher", () => launcherInfo(runner, startTask), "ghost hidden") : null;
    const buildsButton = RB.button("Builds", ev => {
      const open = buildsBox.classList.toggle("hidden") === false;
      ev.currentTarget.setAttribute("aria-expanded", open ? "true" : "false");
      if (open) showBuilds();
    }, "", {"aria-expanded": "false"});
    const more = library ? h("summary", {class: "sub small"}, "More") : null;
    // The open table of builds, drawn again when they have changed; the button that has the keys keeps them, and the
    // table stays where it was moved to. Not under a dialog, which gives the keys back to the button it was opened
    // with.
    let shownBuilds = null;
    const showBuilds = () => {
      const builds = JSON.stringify([runner.builds, runner.default_build, runner.nvprofile]);
      if (buildsBox.classList.contains("hidden") || builds === shownBuilds || dialogOpen()) return;
      shownBuilds = builds;
      const moved = buildsBox.children.length ? buildsBox.children[0].scrollLeft : 0;
      redraw(buildsBox, () => fill(buildsBox, buildsTable(ctx, runner)), () => buildsButton);
      buildsBox.children[0].scrollLeft = moved;
    };
    // What a look for updates, a task or the user can change of a runner. The rest of the card stays, with what is open
    // on it and the focus.
    const show = now => {
      runner = now;
      const build = RB.defaultBuild(runner);
      const same = ((now.update || {}).results || []).find(item => item.same);     // why it is no update
      name.textContent = runner.display_name || runner.id;
      if (address) address.children[1].setAttribute("aria-label", `Copy the address of ${name.textContent}`);
      fill(badge, updateBadge(now));
      if (library) {
        showMain(now.update);
        play.classList.toggle("hidden", !build);
        // Not under a dialog: that of this button gives the keys back to it, and only then they go to "More" beside it.
        if (now.launcher || !dialogOpen()) {
          if (!now.launcher && launcherMore === document.activeElement) more.focus({preventScroll: true});
          launcherMore.classList.toggle("hidden", !now.launcher);
        }
        if (launch.getAttribute("aria-busy") !== "true") {               // while one is made ready it takes no press
          RB.hold(launch, RB.tasksRunning().some(task => task.runner === runner.id && task.kind === "launcher"));
        }
      }
      showBuilds();
      fill(facts, RB.kv([["Default build", build ? build.label || build.key : "none"],
                         ["Executable", build && build.exe_sha256 ? h("span", {class: "mono"}, `sha256 ${RB.short(build.exe_sha256, 12)}...`) : "-"],
                         ["Profile", runner.profile || "-"], ["Builds", String((runner.builds || []).length)],
                         ["Cache", RB.num(caches[runner.id]) ? RB.bytes(caches[runner.id]) : "-"],
                         ["NVIDIA profile", nvWords(runner, build)], same ? ["Newest release", same.text] : null,
                         now.unavailable_since ? ["Unavailable since", RB.time(now.unavailable_since)] : null]));
    };
    show(runner);
    return Object.assign(h("section", {class: "card rcard"},
      h("div", {class: "top"}, h("div", null, h("div", {class: "rn big"}, RB.swatch(runner.color || RB.colorOf(runner.id)), name),
        h("div", {class: "sub small mt4"}, elsewhere && kind === "release" ? "release" : RB.sourceWords(kind),
          source.repo ? ": " : "", source.repo && !elsewhere
            ? RB.githubLink(`https://github.com/${source.repo}`, source.repo) : null)),
        badge),
      address ? h("div", {class: "sub small"}, address) : null,
      facts,
      !library ? h("p", {class: "note"}, runner.kind === "fake" ? "Fake runner of the test mode: nothing to manage." : "Configured in the settings file; manage it there.") : null,
      h("div", {class: "row"}, library ? main : null,
        play, launch, buildsButton,
        library ? RB.action("Open folder", () => RB.api.post(`/api/runners/${enc(runner.id)}/open-folder`), "ghost") : null),
      buildsBox,
      library ? h("details", null, more, h("div", {class: "row mt8"},
        RB.action("Rename", async () => {
          const input = h("input", {type: "text", value: runner.display_name || runner.id, "aria-label": "New name"});
          const ok = await RB.confirm("Rename runner", "The new name shows in every screen; runs keep their runner id.", "Rename", {extra: h("div", {class: "field"}, input)});
          if (!ok || !input.value.trim()) return;
          await RB.api.put(`/api/runners/${enc(runner.id)}`, {display_name: input.value.trim()});
          await runnersChanged();
        }, "ghost"),
        RB.action("Main save", () => mainSave(runner), "ghost"),
        launcherMore,
        RB.action("Play once", async () => {
          // What the game starts with: a new game, a copy of the benchmark save (where the flights start), or a
          // copy of a save from a folder. The game always plays on a copy.
          let start = "new", folder = null;
          const picked = h("div", {class: "muted small break mt6"});
          // The folder is checked when it is picked, so that a folder without a save is said at once and not
          // after Start; without a usable folder the choice goes back to a new game.
          const pickFolder = async () => {
            const path = await RB.pickFolder("data_folder");
            if (!path) return;
            try {
              await RB.api.post("/api/setup/save", {action: "import", folder: path});
              folder = path;
              picked.textContent = path;
            } catch (error) {
              folder = null;
              picked.textContent = `No save was found in ${path}: pick the folder that holds the save.`;
            }
          };
          const browse = RB.action("Browse", pickFolder, "ghost small hidden");
          const choice = RB.select("Start with", [["new", "A new game"], ["benchmark", "The benchmark save (a copy)"], ["folder", "A save from a folder (a copy)"]], "new",
            value => {
              start = value;
              browse.classList.toggle("hidden", value !== "folder");
              picked.classList.toggle("hidden", value !== "folder");
              if (value === "folder" && !folder) pickFolder();
            });
          const ok = await RB.confirm("Play once", `rbench starts ${runner.display_name} normally: no benchmark and no hook, in a data folder of the play's own. Quit the game when you are done.`, "Start",
            {extra: h("div", {class: "field mt10"}, h("label", null, "Start with"), h("div", {class: "row"}, choice, browse), picked,
              h("p", {class: "note mt8"}, "The benchmark save and the folder you pick are only read: what you do in this play is kept in the play's own folder and never changes them."))});
          if (!ok) return;
          if (start === "folder" && !folder) { RB.toast("warn", "No folder with a save was picked, so nothing was started"); return; }
          startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/play`, {build: runner.default_build, purpose: "profile", data_dir: null,
            start: start === "folder" ? {folder} : start}), () => `Play once: ${runner.display_name}`);
        }, "ghost"),
        RB.action("Clear cache", async () => {
          const ok = await RB.confirm("Clear the shader cache?", "The next run of this runner builds its pipelines again (a slower first start).", "Clear cache");
          if (!ok) return;
          const answer = await RB.api.post(`/api/runners/${enc(runner.id)}/clear-cache`);
          delete caches[runner.id];                          // the size of before: a dash until it is counted anew
          show(runner);
          // It lies in the Recycle Bin (rbench cannot tell when Windows asked and deleted it for good instead).
          RB.toast("good", answer.bytes_freed ? `Cache cleared: ${RB.bytes(answer.bytes_freed)}. Empty the Recycle Bin `
            + "to get the space back." : "There was no cache to clear");
        }, "ghost"),
        RB.action("Remove runner", async () => {
          const launcher = runner.launcher && runner.launcher.copy
            ? "The launcher that rbench took for it goes there too, with everything in its folder, unless a save or "
              + "the game file that rbench uses is in it. " : "";
          const ok = await RB.confirm(`Remove ${runner.display_name}?`, `Its builds go to the Recycle Bin. ${launcher}`
            + "Runs made with it keep their results, and your saves and their backups stay on this PC.",
            "Remove runner", {danger: true});
          if (!ok) return;
          // A refusal comes at once. Said only when there is none: that the files are on their way.
          const told = setTimeout(() => RB.toast("info", `Removing ${runner.display_name}: its files go to the Recycle `
            + "Bin, which can take a moment", 15000), 700);
          let left = null;
          try { left = (await RB.api.del(`/api/runners/${enc(runner.id)}`)).launcher; } finally { clearTimeout(told); }
          const why = STAYS[left];
          RB.toast("good", `Runner removed${why ? `. Its launcher stays on this PC, because ${why}.` : ""}`);
          await Promise.all([runnersChanged(), RB.refreshState()]);
        }, "ghost danger"))) : null), {show, rest: more || buildsButton});
  }

  const TASKS = ["download", "unpack", "build", "nvprofile", "play", "launcher"];     // they have a box on the page
  const RECENT_MS = 60000;                                     // a box of a task that has ended is news for so long

  RB.views.runners = async ctx => {
    const opened = Date.now();
    const lookSlot = slot("tasks"), tasksSlot = slot("tasks"), cardsSlot = slot(), leftSlot = slot();
    const grid = h("div", {class: "grid g3"});
    let cards = null, drawn = false;                // by runner id, once they are drawn; whether the page is
    caches = {};                                    // those of the last visit are old: a dash until they are counted
    // Where the keys go when what had them has left the page: on a card to what does no harm when it is pressed once
    // too often (card.rest: "More", beside "Remove runner"), and without any card to the button of the empty page.
    const restOf = card => card ? card.rest : cardsSlot.querySelectorAll("button")[0];
    // What the boxes of tasks offer (offerNvidia) goes when the profile was set on the card, or the build is gone.
    const showOffers = () => {
      for (const {offer} of [...tasksSlot.children]) {
        if (!offer || !offer.parentNode || offer.holds()) continue;
        const box = offer.parentNode, keys = offer.contains(document.activeElement);
        offer.remove();
        if (keys) box.querySelectorAll("button")[0].focus({preventScroll: true});
      }
    };
    const showCards = () => {
      if (!ctx.alive) return;
      const list = RB.data.runners, had = cards || new Map(), order = [...had.keys()];
      for (const r of list) if (had.has(r.id)) had.get(r.id).show(r);
      if (!dialogOpen()) showOffers();
      const gone = order.filter(id => !list.some(r => r.id === id));
      if (cards && !gone.length && order.length === list.length) return;
      // No card goes under a dialog, which gives the keys back to the button it was opened with: it goes after it.
      if (gone.length && dialogOpen()) return;
      const lost = gone.find(id => had.get(id).contains(document.activeElement));
      cards = new Map(list.map(r => [r.id, had.get(r.id) || runnerCard(ctx, r, startTask)]));
      if (!list.length) {
        fill(cardsSlot, h("section", {class: "card"}, RB.empty("No runner yet. Add the runners you want to compare.", "Add your first runner", () => RB.openAddRunner("pick"))));
      } else if (!order.length) fill(cardsSlot, grid);
      // A card that stays is not touched: off the page for a moment it would lose the keys, and its table its place.
      for (const id of gone) had.get(id).remove();
      [...cards.values()].forEach((card, i) => {
        if (grid.children[i] !== card) grid.insertBefore(card, grid.children[i] || null);
      });
      if (lost) restOf(cards.get(nearest(order, lost, [...cards.keys()]))).focus({preventScroll: true});
    };
    const drawCards = () => RB.loadRunners().then(showCards);
    cardsAgain = showCards;
    // The box of a task that added a build offers the build's NVIDIA profile, unless the dialog did at the task's end:
    // the first start of that build comes next. Two boxes of one build have the line once, in the newer one.
    const offerNvidia = (record, box) => {
      const added = record && record.status === "ok" && ADDING.includes(record.kind) && record.result;
      if (!added || !added.build || nvShown.has(record.id) || !box.isConnected) return;
      const before = nvLines[`${added.runner} ${added.build}`], line = RB.nvidiaLine(added.runner, added.build);
      if (line && before && tasksSlot.contains(before)) before.remove();
      if (line) box.append(box.offer = line);
    };
    // A size that is still not known is asked for again when nothing runs any more: a run that was started from the
    // command line tells nobody that it has ended, and one count may have failed.
    ctx.every(30000, () => {
      const known = counting || RB.data.runners.every(r => !RB.isLibrary(r) || RB.num(caches[r.id]));
      if (!known && !RB.reconnecting() && !(RB.data.app && RB.data.app.busy)) countCaches();
    });
    let leftAsked = 0, left = [], shownLeft = "[]";
    // Drawn when it has changed, or a runner's name in it. Not under a dialog, as the builds of a card.
    const drawLeft = () => {
      const now = JSON.stringify(left.map(item => [item, RB.nameOf(item.id)]));
      if (now === shownLeft || dialogOpen()) return;
      shownLeft = now;
      redraw(leftSlot, () => fill(leftSlot, left.length ? h("section", {class: "card mt16"},
        h("h2", null, "Left over from builds"), left.map(item => leftLine(item, showLeft))) : null),
      () => restOf([...cards.values()].pop()));
    };
    const showLeft = async () => {
      const mine = ++leftAsked, list = await leftovers();
      if (mine !== leftAsked) return;                          // what was asked later knows better
      left = list;
      drawLeft();
    };
    // A task that has ended: a toast says how. What it changed the cards show by themselves (below). title(): what it
    // did, with the name that the runner has then. agreed: what the user has said yes to already, when it was started
    // by a question.
    const taskEnded = (title, record, box, agreed) => {
      const status = (record && record.status) || "ended";
      RB.playEnded(record, box);
      RB.loadRunners().catch(() => {}).then(() => offerNvidia(record, box));
      const known = record && ADDING.includes(record.kind) && RB.runner(record.runner);
      const asked = (status === "failed" && ctx.alive && !dialogOpen() && known && record.result) || {};
      if (asked.hosts || asked.elsewhere || asked.runtime) {  // an update that needs the user's word
        RB.dismissTask(record.id);
        box.remove();
        if (asked.hosts) otherHosts(known, asked, title, agreed);
        else if (asked.runtime) furtherRuntime(known, asked, title);
        else filesElsewhere(known);
        return;
      }
      // A release that offers several builds cannot be updated blindly: the user picks the build, in the same dialog
      // that adds a runner (the new build joins this runner, since it comes from the same repository). Not over
      // another page or another dialog: then the box says where to pick it.
      const files = (status === "failed" && record.result && record.result.choices) || [];
      const runner = files.length && files.every(name => /\.zip$/i.test(name)) ? RB.runner(record.runner) : null;
      if (runner && ctx.alive && !dialogOpen()) {
        RB.dismissTask(record.id);
        box.remove();
        RB.openAddRunner("release", null,
          {repo: runner.source.repo, title: `Update ${runner.display_name}: pick the build`});
        return;
      }
      if (record && record.runner && !RB.runner(record.runner)) return;      // the user removed the runner meanwhile
      const worse = record && record.result && record.result.trouble;
      RB.toast(worse ? "warn" : status === "ok" ? "good" : status === "cancelled" ? "info" : "crit",
        worse ? RB.troubleWords(worse, record.result.save, record.runner)[0] : `${title()}: ${RB.words(status)}${record && record.message ? ". " + plainPart(record.message) : ""}`, 9000);
    };
    // The hosts that the user agreed to with the last download do not give this one: they are named and asked about.
    const otherHosts = async (runner, asked, title, agreed) => {
      const before = runner.source.hosts || [], others = asked.hosts.filter(name => !before.includes(name));
      const last = before.length ? ` The last download of ${runner.display_name} came from ${inWords(before)}.` : "";
      await RB.confirm(`Download from ${inWords(others)}?`,
        `The file of the newest release comes from ${inWords(others)} now.${last} ${NOT_KNOWN}`, "Download",
        {extra: h("div", {class: "mt8"}, fileName(asked.asset), h("p", {class: "note mt8"},
          `Download allows the download of this file from ${inWords(asked.hosts)}, and from nowhere else.`)),
         act: async () => startTask(await RB.api.post(`/api/runners/${enc(runner.id)}/update`,
           Object.assign({kind: "release", tag: asked.tag, hosts: asked.hosts}, agreed)), title, agreed)});
    };
    // The new build needs another Direct3D 12 runtime than the setup's, and the card's button did not say so.
    const furtherRuntime = (runner, asked, title) => RB.confirm("Download Microsoft's Direct3D 12 runtime too?",
      asked.runtime, "Download", {act: async () => startTask(await RB.api.post(
        `/api/runners/${enc(runner.id)}/update`, Object.assign({runtime: true}, asked.again)), title,
        {runtime: true})});
    // The newest release has no files and says where they are: its page of the dialog says so and offers to look there.
    const filesElsewhere = runner => RB.openAddRunner("release", null,
      {repo: runner.source.repo, title: `Update ${runner.display_name}`});
    const boxed = id => [...tasksSlot.children].some(box => box.getAttribute("data-task") === id);
    // The boxes of what ended well a while ago make room for a new one, but for one that tells of a damaged save.
    const clearDone = () => {
      for (const box of [...tasksSlot.children]) {
        const task = RB.live.tasks.get(box.getAttribute("data-task")) || {};
        if (task.status === "ok" && Date.now() - task.ended > RECENT_MS && !boxLines.some(line => box.contains(line))) {
          box.remove();
        }
      }
    };
    // here: it was started in this window, so its box comes into sight. A page that only hears of it stays where it is.
    const startTask = (answer, title, agreed, here = true) => {
      if (!boxed(answer.task)) {
        clearDone();
        tasksSlot.prepend(RB.taskPanel(ctx, answer.task,
          {title, onDone: (record, box) => taskEnded(title, record, box, agreed)}));
      }
      if (here) tasksSlot.scrollIntoView({block: "nearest"});
    };
    ctx.on(batch => {
      const has = type => batch.some(ev => ev.type === type), changed = has("task_started") || has("closed");
      // A task that a dialog started goes on when the dialog is closed: its box, with Cancel, is on the page then. So
      // is that of a task the page hears of late, because it was loaded again. Until the page is drawn it makes none:
      // the boxes of all tasks come with it (below).
      const running = drawn && changed && !dialogOpen()
        ? RB.tasksRunning().filter(task => TASKS.includes(task.kind)) : [];
      for (const task of running) {
        if (!boxed(task.id)) startTask({task: task.id}, () => taskTitle(task), null, has("closed"));
      }
      // "runners": they were read anew, also because another window has changed one.
      if (has("task_finished")) drawCards().catch(showCards); else if (changed || has("runners")) showCards();
      if (has("task_finished") || has("runners_changed")) showLeft(); else if (changed || has("runners")) drawLeft();
      if (has("task_finished") || has("runners_changed") || has("job_finished")) countCaches();
    });
    await drawCards();
    // The box says what was found; of the rest only what the cards say of updates changes: the button keeps the keys.
    const looking = {kind: "updates", title: "Check for updates", answer: true};
    const route = ctx.route.parts;
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Runners"), h("div", {class: "sub"}, "Each runner keeps its builds side by side. Results always name the exact build.")),
        h("div", {class: "row"}, RB.action("Check for updates", async () => {
          const answer = await RB.api.post("/api/runners/check-updates");
          // One box, that of the newest look: what an earlier one found no longer holds.
          for (const task of RB.live.tasks.values()) if (task.kind === "updates" && task.id !== answer.task) RB.dismissTask(task.id);
          fill(lookSlot, RB.taskPanel(ctx, answer.task, looking));
        }), RB.button("Add runner", () => RB.openAddRunner("pick"), "primary"))),
      lookSlot, tasksSlot, cardsSlot, leftSlot);
    showLeft();
    countCaches();
    fill(lookSlot, RB.runningTaskPanels(ctx, ["updates"], Object.assign({recentMs: RECENT_MS}, looking))[0]);
    // The box of a task that ended before the page was opened says so, and nothing more comes of it.
    const running = {recentMs: RECENT_MS, title: taskTitle, onDone: (record, box) => {
      if (RB.live.tasks.get(record.id).ended >= opened) taskEnded(() => taskTitle(record), record, box);
      else {
        RB.playEnded(record, box);
        offerNvidia(record, box);
      }
    }};
    for (const panel of RB.runningTaskPanels(ctx, TASKS, running)) tasksSlot.append(panel);
    drawn = true;
    if (route[0] === "add") RB.openAddRunner(route[1] || "pick", () => { RB.setHash("runners"); RB.render(); });
  };
})();
