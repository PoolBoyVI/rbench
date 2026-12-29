// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Home (design 6): what is ready, the latest comparison, recent runs, the runners and their updates.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;

  // Why a build is not ranked, in the engine's words but for a pointer to a list that no page has under that name.
  RB.notRankedWords = build => String(build.reason || "").replace(" (see excluded)", "");
  // The ranking bars of a comparison (rbench-compare-1): ranked builds first, then those not ranked (outlined).
  function rankRows(data) {
    const rank = new Map((data.ranking || []).map(r => [`${r.runner}|${r.build}`, r]));
    const notRanked = new Map((data.not_ranked || []).map(r => [`${r.runner}|${r.build}`, r]));
    const rows = (data.builds || []).filter(b => RB.num(b.fps)).map(b => {
      const key = `${b.runner}|${b.build}`;
      const ranked = rank.get(key), missing = notRanked.get(key);
      return {runner: b.runner, name: RB.nameOf(b.runner), sub: RB.buildText(b.runner, b.label), value: b.fps, color: RB.colorOf(b.runner),
              hollow: !ranked, hollowWord: "not ranked", rank: ranked ? ranked.rank : null, build: b,
              tip: [b.label, `${RB.fmt(b.fps, 2)} fps, mean of zones (${(b.n_used || b.n_valid) === 1 ? "1 run" : `median of ${b.n_used || b.n_valid} runs`})`,
                    ranked ? `rank ${ranked.rank}` : (missing ? RB.notRankedWords(missing) : "not ranked")]};
    });
    rows.sort((a, b) => (a.rank || 99) - (b.rank || 99) || b.value - a.value);
    return rows;
  }
  RB.rankRows = rankRows;
  RB.rankTable = rows => RB.charts.table(["#", "Runner", "Build", {text: "Mean of zones (fps)", num: true}, "Valid runs", "Note"],
    rows.map(r => [r.rank ? String(r.rank) : "-", RB.rn(r.runner), r.sub, {text: RB.fmt(r.value, 2), num: true},
                   `${r.build.n_valid} of ${r.build.n_runs}`, r.rank ? "" : "not ranked"]));

  function readinessCard(data) {
    const items = data.items || [];
    const ready = items.filter(i => i.state === "ok" || i.state === "info").length;
    return h("section", {class: "card"},
      h("div", {class: "card-h"}, h("h2", null, "Ready to run"),
        RB.badge(ready === items.length ? "good" : "warn", `${ready} of ${items.length}`)),
      items.map(item => RB.statusLine(item.state, item.title, item.detail)),
      data.fake ? h("p", {class: "note mt8"}, "Fake mode: runs use the fake runner and synthetic frames; nothing is measured.") : null);
  }

  function leadBanner(data) {
    const lead = data.lead;
    if (!lead || !lead.text) return null;
    const notes = [].concat(lead.warnings || [],
      // By its build, as Compare names it: another build of the same runner may be ranked above.
      (data.not_ranked || []).map(r => `${r.label || RB.nameOf(r.runner)}: ${RB.notRankedWords(r)}`));
    return h("div", {class: "banner mt16 " + (lead.winner ? "ok" : "warn")}, RB.icon(lead.winner ? "good" : "warn", 18),
      h("div", {class: "t"}, h("div", null, lead.text), notes.length ? h("div", {class: "muted small"}, notes.join(". ")) : null));
  }

  function runnersCard(ctx) {
    const list = RB.data.runners || [];
    const rows = list.map(r => {
      const build = RB.defaultBuild(r);
      const update = r.update && r.update.available ? r.update : null;
      return h("div", {class: "check"}, RB.swatch(r.color || RB.colorOf(r.id), "mt"),
        h("div", {class: "t"}, h("div", null, h("b", null, r.display_name || r.id), " ",
          h("span", {class: "sub"}, [build ? RB.buildText(r.id, build.label) : "no build",
            RB.sourceWords((build && build.kind) || RB.runnerSource(r), (r.source || {}).repo)]
            .filter((part, i, all) => i === 0 || !all[0].includes(part.split(" ")[0])).join(", "))),
          h("div", {class: "muted small"}, build && build.exe_sha256 ? `exe ${RB.short(build.exe_sha256)}` : `profile ${r.profile || "-"}`)),
        update ? h("div", {class: "row"}, RB.badge("info", `${update.available} available`),
          RB.action("Update", async () => {
            const kind = update.kind === "rebuild" ? "rebuild" : update.kind === "picked-changed" ? "picked" : "release";
            await RB.api.post(`/api/runners/${RB.enc(r.id)}/update`, {kind});
            RB.toast("info", `Updating ${r.display_name || r.id}: follow it in Runners`);
            RB.go("runners");
          }, "ghost small")) : null);
    });
    return h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, "Runners"),
      RB.button("Manage", () => RB.go("runners"), "ghost")),
      rows.length ? rows : RB.empty("No runner yet.", "Add your first runner", () => RB.go("runners", "add", "pick")));
  }

  function recentCard(runs) {
    return h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, "Recent runs"),
      RB.button("All results", () => RB.go("results"), "ghost")),
      runs.length ? h("div", {class: "table-wrap"}, h("table", null,
        h("thead", null, h("tr", null, h("th", null, "Date (UTC)"), h("th", null, "Runner"), h("th", null, "Label"),
          h("th", {class: "num"}, "fps"), h("th", null, "Verdict"))),
        h("tbody", null, runs.map(r => h("tr", {class: "click", tabindex: 0, onclick: () => RB.go("results", r.id),
          onkeydown: ev => { if (ev.key === "Enter") RB.go("results", r.id); }},
          h("td", null, RB.stamp(r.id)), h("td", null, RB.rn(r.runner, null, RB.nameOf(r.runner, r.runner_name))),
          h("td", {class: "sub"}, r.label || ""), h("td", {class: "num"}, RB.fpsOf(r.fps_mean_of_zones, r.verdict)),
          h("td", null, RB.verdictBadge(r.verdict, r.status))))))) :
        RB.empty("No runs yet.", "Run a benchmark", () => RB.go("run")));
  }

  RB.views.home = async ctx => {
    const sub = h("div", {class: "sub"}, "Checking what is ready...");
    const chartSlot = slot(), readySlot = slot(), leadSlot = slot(), recentSlot = slot(), runnersSlot = slot(), setupSlot = slot();
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Home"), sub),
        h("div", {class: "row"}, RB.button("Compare runs", () => RB.go("compare")),
          RB.button("New benchmark", () => RB.go("run"), "primary"))),
      setupSlot,
      h("div", {class: "grid g2"}, chartSlot, readySlot),
      leadSlot,
      h("div", {class: "grid g2 mt16"}, recentSlot, runnersSlot));
    fill(chartSlot, h("section", {class: "card"}, h("h2", null, "Latest comparison"), RB.loading()));
    const app = RB.data.app;
    if (app && !app.setup_done) {
      fill(setupSlot, h("div", {class: "banner warn mb16"}, RB.icon("warn", 18), h("div", {class: "t"},
        h("div", null, "The setup is not finished."), h("div", {class: "muted small"}, "A benchmark needs the steps marked as required.")),
        RB.button("Continue setup", () => RB.go("setup"), "primary")));
    }
    const jobs = [
      RB.api.get("/api/readiness").then(data => {
        fill(readySlot, readinessCard(data));
        const items = data.items || [];
        const open = items.filter(i => i.state !== "ok" && i.state !== "info").length;
        sub.textContent = !open ? "Everything needed for a benchmark is in place."
          : `${RB.plural(open, "item")} ${open === 1 ? "needs" : "need"} attention before a benchmark.`;
      }).catch(error => fill(readySlot, RB.errorBox(error, "Readiness could not be checked"))),
      RB.api.post("/api/compare", {runs: [], include_invalid: false}).then(data => {
        const rows = rankRows(data);
        if (!rows.length) {
          fill(chartSlot, h("section", {class: "card"}, h("h2", null, "Latest comparison"),
            RB.empty("No valid run yet: the comparison takes the runs of each runner's last job.", "Run a benchmark", () => RB.go("run"))));
          return;
        }
        const preset = ((data.key && data.key.blocking && data.key.blocking.same) || []).find(f => f[0] === "preset");
        fill(chartSlot, RB.charts.card("Latest comparison",
          `${preset ? "Preset " + preset[1].split(" ")[0] + ". " : ""}${RB.weatherOf(data) ? "Weather: " + RB.weatherOf(data) + ". " : ""}Each runner with all repeats of its last job; mean frame rate of the zones, higher is better.`,
          RB.charts.bars(rows, {label: "Mean frame rate of the zones per runner build"}), RB.rankTable(rows),
          RB.charts.legend(rows.map(r => ({name: r.name, color: r.color})).filter((v, i, a) => a.findIndex(x => x.name === v.name) === i),
            rows.some(r => r.hollow) ? h("span", null, h("span", {class: "dot dashed", "aria-hidden": "true"}), "not ranked") : null),
          // The runs shown here are the last job of each runner: Compare must not keep runs chosen there earlier.
          RB.button("Open comparison", () => { RB.setCompareSelection([]); RB.go("compare"); }, "ghost small")));
        fill(leadSlot, leadBanner(data));
      }).catch(error => fill(chartSlot, RB.errorBox(error, "The comparison could not be made"))),
      RB.api.get("/api/runs?limit=5").then(runs => fill(recentSlot, recentCard(runs)))
        .catch(error => fill(recentSlot, RB.errorBox(error, "The runs could not be listed"))),
      RB.loadRunners().then(() => fill(runnersSlot, runnersCard(ctx)))
        .catch(error => fill(runnersSlot, RB.errorBox(error, "The runners could not be listed"))),
    ];
    await Promise.all(jobs);
  };
})();
