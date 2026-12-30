// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Compare (design 6, 7.3.8): the chosen runs as chips (none chosen: each runner with the runs of its last job), the
// comparability banner (blocking differences, caveats, information), the ranking of runner builds with the lead
// sentence, the runs not ranked and excluded with their reason, per-zone bars, the repeat spread and Export.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;

  let includeInvalid = false;

  const fieldText = ([field, value]) => `${field}: ${Array.isArray(value) ? value.join(" / ") : value}`;

  function banner(data) {
    // Without a run that is used there are no conditions to speak of: "Comparable." would be said of nothing.
    if (!(data.runs || []).some(r => r.used)) return null;
    const key = data.key || {};
    const blocking = (key.blocking && key.blocking.different) || [];
    const caveats = (key.caveat && key.caveat.different) || [];
    const notRecorded = (key.caveat && key.caveat.not_recorded) || [];
    const same = (key.blocking && key.blocking.same) || [];
    const info = key.information || [];
    const kind = blocking.length ? "bad" : caveats.length || notRecorded.length ? "warn" : "ok";
    const head = blocking.length ? h("div", null, h("b", null, "Not comparable as a whole."), ` Blocking differences: ${blocking.map(b => b[0]).join(", ")}. Builds that differ are shown but not ranked.`)
      : h("div", null, h("b", null, caveats.length || notRecorded.length ? "Comparable, with caveats." : "Comparable."), ` Blocking conditions: all ${same.length} recorded ones are equal${same.length ? " (" + same.slice(0, 6).map(s => s[0]).join(", ") + (same.length > 6 ? ", ..." : "") + ")" : ""}.`);
    return h("div", {class: "banner " + kind}, RB.icon(kind === "bad" ? "crit" : kind, 18), h("div", {class: "t"}, head,
      blocking.length ? h("div", {class: "muted small mt4"}, blocking.map(fieldText).join("; ")) : null,
      caveats.length ? h("div", {class: "muted small mt4"}, "Caveats: ", caveats.map(fieldText).join("; "), ".") : null,
      notRecorded.length ? h("div", {class: "muted small mt4"}, "Not recorded in some runs: ", notRecorded.map(n => `${n[0]} (${[].concat(n[1]).length} run${[].concat(n[1]).length === 1 ? "" : "s"})`).join(", "), ".") : null,
      info.length ? h("div", {class: "muted small mt4"}, "Information: ", info.map(fieldText).join("; "), ".") : null,
      same.length ? h("details", {class: "mt6"}, h("summary", {class: "sub small"}, "Show conditions"), h("div", {class: "mt8"}, RB.kv(same.map(([f, v]) => [f, String(v)])))) : null));
  }

  function rankingCard(data) {
    const rank = new Map((data.ranking || []).map(r => [`${r.runner}|${r.build}`, r]));
    const notRanked = new Map((data.not_ranked || []).map(r => [`${r.runner}|${r.build}`, r]));
    const builds = (data.builds || []).slice().sort((a, b) => {
      const ra = rank.get(`${a.runner}|${a.build}`), rb = rank.get(`${b.runner}|${b.build}`);
      return (ra ? ra.rank : 99) - (rb ? rb.rank : 99) || (b.fps || 0) - (a.fps || 0);
    });
    const lead = data.lead || null;
    return h("section", {class: "card mt16"}, h("div", {class: "card-h"}, h("h2", null, "Ranking"),
        h("span", {class: "sub small"}, "one row per runner build: the median of its valid runs; a lead needs max(3 %, repeat spread) in the mean of zones AND the runner-up's median frame time that much longer")),
      builds.length ? h("div", {class: "table-wrap"}, h("table", null,
        h("thead", null, h("tr", null, h("th", null, "#"), h("th", null, "Runner"), h("th", null, "Build"), h("th", {class: "num"}, "Mean of zones (fps)"),
          h("th", null, "Valid runs"), h("th", {class: "num"}, "Spread"), h("th", {class: "num"}, "vs leader"), h("th", {class: "num"}, "Median frame time (ms)"),
          h("th", {class: "num"}, "1 % low (fps)"), h("th", null, "Verdict"), h("th", null, "Note"))),
        h("tbody", null, builds.map(b => {
          const r = rank.get(`${b.runner}|${b.build}`), nr = notRanked.get(`${b.runner}|${b.build}`);
          // The build's verdict: invalid without a valid run (or how its runs ended, when none got to its end), else
          // the weakest verdict of the runs it uses.
          const own = (data.runs || []).filter(x => x.runner === b.runner && x.build === b.build);
          const used = own.filter(x => x.used !== false), ended = !b.n_valid && own.every(x => RB.endedAs(x.status))
            && (own.find(x => x.status === "failed") || own[0]);
          const verdict = !b.n_valid ? "invalid" : used.some(x => x.verdict === "valid_with_warnings") ? "valid_with_warnings" : "valid";
          return h("tr", null, h("td", null, r ? String(r.rank) : "-"), h("td", null, RB.rn(b.runner)), h("td", null, RB.buildText(b.runner, b.label) || b.build),
            h("td", {class: "num"}, RB.fmt(b.fps, 2)), h("td", {class: "sub"}, `${b.n_valid} of ${b.n_runs}`),
            h("td", {class: "num"}, RB.num(b.spread_pct) ? `${RB.fmt(b.spread_pct, 1)} %` : "-"),
            h("td", {class: "num"}, r ? (r.rank === 1 ? "leader" : RB.pct(r.delta_pct)) : "-"),
            h("td", {class: "num"}, RB.fmt(b.p50_ms, 2)), h("td", {class: "num"}, RB.fmt(b.low_1pct_fps, 1)),
            h("td", null, RB.verdictBadge(verdict, ended ? ended.status : null)),
            h("td", {class: "sub small"}, r ? "" : nr ? RB.notRankedWords(nr) : "not ranked"));
        })))) : RB.empty("No run to rank.", "Run a benchmark", () => RB.go("run")),
      lead && lead.text ? h("div", {class: "banner mt14 " + (lead.winner ? "ok" : "warn")}, RB.icon(lead.winner ? "good" : "warn", 18), h("div", {class: "t"},
        h("div", null, lead.text),
        // The caveats are already in the lead's own sentence: only the warnings are said below it.
        (lead.warnings || []).length ? h("div", {class: "muted small"}, lead.warnings.join(". "), ".") : null,
        // With fewer than two builds that have figures there is no noise to tell.
        !RB.num(lead.noise_mean_pct) ? null : h("div", {class: "muted small"},
          `Noise: ${RB.fmt(lead.noise_mean_pct, 1)} % in the mean of zones, `
          + `${RB.fmt(lead.noise_median_pct, 1)} % in the median frame time. The pooled frame rate (all frames of all `
          + "zones) is in the report as information; it never decides."))) : null,
      (data.not_ranked || []).map(n => h("div", {class: "banner bad mt10"}, RB.icon("crit", 18), h("div", {class: "t"},
        h("div", null, `${n.label || RB.nameOf(n.runner)} is shown but not ranked.`),
        h("div", {class: "muted small"}, RB.notRankedWords(n))))),
      // Open while it is short: a long job that was stopped names every run it did not fly.
      (data.excluded || []).length ? h("details", {class: "mt10", open: data.excluded.length <= 8},
        h("summary", {class: "sub small"}, `${RB.plural(data.excluded.length, "run")} left out`),
        h("div", {class: "mt8"}, data.excluded.map(e => RB.statusLine("info", leftOutName(data, e), e.reason,
          e.run ? RB.button("Open", () => RB.go("results", e.run), "ghost small") : null)))) : null);
  }

  // Which run was left out: its runner, build and repeat, and when it was made. A run that its job never came to has
  // no run folder and brings its names itself.
  function leftOutName(data, e) {
    const run = e.run ? (data.runs || []).find(r => r.id === e.run)
      : {runner: e.runner, build_label: e.label, repeat: e.repeat};
    if (!run) return RB.stamp(e.run);
    return [`${RB.nameOf(run.runner)} ${RB.buildText(run.runner, run.build_label)}`.trim(),
            run.repeat ? `repeat ${run.repeat}` : null, e.run ? RB.stamp(e.run) : null].filter(Boolean).join(", ");
  }

  // What each build needs of the graphics card's memory and the PC's; nothing when no compared run recorded it.
  function memoryCard(data) {
    const builds = (data.builds || []).filter(b => b.vram_mb || b.ram_mb);
    if (!builds.length) return null;
    // A build none of whose runs is used has no figures of any kind: the ranking says so.
    const missing = (data.builds || []).filter(b => b.n_used !== 0).length - builds.length;
    return h("section", {class: "card mt16"}, h("div", {class: "card-h"}, h("h2", null, "Memory"),
        h("span", {class: "sub small"}, "the most the game used in the measured lap, median of the valid runs; it never decides the ranking")),
      h("div", {class: "table-wrap"}, h("table", null,
        h("thead", null, h("tr", null, h("th", null, "Runner"), h("th", null, "Build"), h("th", {class: "num"}, "Video memory"), h("th", {class: "num"}, "RAM"))),
        h("tbody", null, builds.map(b => h("tr", null, h("td", null, RB.rn(b.runner)), h("td", null, RB.buildText(b.runner, b.label) || b.build),
          h("td", {class: "num"}, RB.gb(b.vram_mb)), h("td", {class: "num"}, RB.gb(b.ram_mb))))))),
      missing ? h("p", {class: "note mt8"}, `${RB.plural(missing, "build")} without figures: `
        + `${missing === 1 ? "its" : "their"} runs were made before rbench read the game's memory.`) : null);
  }

  function zoneChart(data) {
    const builds = (data.builds || []).filter(b => (b.zones || []).length);
    const rank = new Set((data.ranking || []).map(r => `${r.runner}|${r.build}`));
    const zones = [];
    for (const b of builds) for (const z of b.zones || []) if (!zones.some(x => x.zone === z.zone)) zones.push({zone: z.zone, name: z.name});
    zones.sort((a, b) => a.zone - b.zone);
    if (!zones.length || !builds.length) return null;
    const series = builds.map(b => {
      const hollow = !rank.has(`${b.runner}|${b.build}`);
      const name = `${RB.nameOf(b.runner)} ${RB.buildText(b.runner, b.label)}`.trim();
      return {name, color: RB.colorOf(b.runner), hollow,
              values: zones.map(z => { const f = (b.zones || []).find(x => x.zone === z.zone); return f ? f.fps : null; }),
              tips: zones.map(z => { const f = (b.zones || []).find(x => x.zone === z.zone) || {};
                return [`${name}, zone ${z.zone} ${z.name || ""}`,
                        `${RB.fmt(f.fps, 2)} fps (${f.n === 1 ? "1 run" : `median of ${f.n || 0} runs`})`,
                        RB.num(f.p50_ms) ? `median frame time ${RB.fmt(f.p50_ms, 2)} ms` : null, hollow ? "not ranked" : null]; })};
    });
    const legend = RB.charts.legend(series.map(s => ({name: s.name, color: s.color, dashed: s.hollow})),
      series.some(s => s.hollow) ? h("span", null, h("span", {class: "dot dashed", "aria-hidden": "true"}), "dashed outline = not ranked") : null);
    const table = RB.charts.table(["Zone"].concat(series.map(s => ({text: s.name + " (fps)", num: true}))),
      zones.map((z, i) => [`${z.zone} ${z.name || ""}`].concat(series.map(s => ({text: RB.fmt(s.values[i], 2), num: true})))));
    const leads = (data.zone_leads || []).filter(z => z.text);
    return h("div", {class: "mt16"}, RB.charts.card("Frame rate per zone", "Mean frame rate per zone, median of each build's valid runs; higher is better.",
      RB.charts.grouped(zones, series), table, legend),
      leads.length ? h("p", {class: "note mt8"}, "Per zone: ", leads.map(z => `zone ${z.zone}: ${z.text}`).join("; "), ".") : null);
  }

  function spreadChart(data) {
    const order = [];
    for (const r of data.runs || []) {
      const key = `${r.runner}|${r.build}`;
      if (!order.includes(key)) order.push(key);
    }
    if (!order.length) return null;
    const builds = new Map((data.builds || []).map(b => [`${b.runner}|${b.build}`, b]));
    const groups = order.map(key => {
      const [runner] = key.split("|");
      const b = builds.get(key) || {};
      const runs = (data.runs || []).filter(r => `${r.runner}|${r.build}` === key);
      const several = order.filter(k => k.split("|")[0] === runner).length > 1;
      return {name: `${RB.nameOf(runner)}${several ? " " + RB.buildText(runner, b.label).split(" ")[0] : ""}`,
              runner, color: RB.colorOf(runner), runs,
              points: runs.map(r => ({value: r.fps_mean_of_zones, hollow: r.verdict === "invalid" || !r.used,
                tip: [`${RB.nameOf(runner)} ${r.build_label || ""}`, `${RB.stamp(r.id)}, repeat ${r.repeat || "-"}`, `${RB.fmt(r.fps_mean_of_zones, 2)} fps`,
                      `${RB.endedAs(r.status) || RB.words(r.verdict || "not checked")}${r.used ? "" : ", not used"}`]}))};
    });
    const table = RB.charts.table(["Runner", "Run", {text: "fps", num: true}, "Verdict", "Used"],
      groups.flatMap(g => g.runs.map(r => [RB.rn(g.runner), h("span", {class: "mono"}, RB.stamp(r.id)), {text: RB.fmt(r.fps_mean_of_zones, 2), num: true},
        RB.verdictBadge(r.verdict, r.status), r.used ? "yes" : "no"])));
    const runners = [...new Set(groups.map(g => g.runner))];
    return RB.charts.card("Repeat spread", "Every run of each runner build, mean of zones; the build's figure is the median of its valid runs; hollow = invalid or left out.",
      RB.charts.dots(groups), table, RB.charts.legend(runners.map(r => ({name: RB.nameOf(r), color: RB.colorOf(r)})),
        h("span", null, h("span", {class: "dot hollow", "aria-hidden": "true"}), "invalid or left out")));
  }

  function rankBars(data) {
    const rows = RB.rankRows(data);
    if (!rows.length) return null;
    const runners = [...new Set(rows.map(r => r.runner))];
    return RB.charts.card("Ranking", "Mean of zones per runner build; outlined = not ranked.", RB.charts.bars(rows, {width: 570}), RB.rankTable(rows),
      RB.charts.legend(runners.map(r => ({name: RB.nameOf(r), color: RB.colorOf(r)}))));
  }

  function addRunsDialog(current, onDone) {
    const chosen = new Set(current);
    const list = slot();
    let count = () => {};
    RB.api.get("/api/runs").then(runs => {
      fill(list, runs.length ? h("div", {class: "table-wrap"}, h("table", null,
        h("thead", null, h("tr", null, h("th", null, ""), h("th", null, "Date (UTC)"), h("th", null, "Runner"), h("th", null, "Build"), h("th", null, "Preset"),
          h("th", null, "Label"), h("th", null, "Verdict"), h("th", {class: "num"}, "fps"))),
        h("tbody", null, runs.map(r => {
          const box = h("input", {type: "checkbox", "aria-label": `${RB.nameOf(r.runner)} ${RB.stamp(r.id)}`});
          box.checked = chosen.has(r.id);
          box.addEventListener("change", () => { if (box.checked) chosen.add(r.id); else chosen.delete(r.id); count(); });
          return h("tr", null, h("td", null, box), h("td", {class: "mono"}, RB.stamp(r.id)), h("td", null, RB.rn(r.runner, null, RB.nameOf(r.runner, r.runner_name))),
            h("td", {class: "sub"}, r.build_label || r.build || "-"), h("td", null, (r.preset || "-") + (r.weather ? ", " + r.weather : "")), h("td", {class: "sub"}, r.label || ""),
            h("td", null, RB.verdictBadge(r.verdict, r.status)), h("td", {class: "num"}, RB.fmt(r.fps_mean_of_zones, 2)));
        })))) : h("p", {class: "sub"}, "No runs yet."));
    }).catch(error => fill(list, RB.errorBox(error, "The runs could not be listed")));
    // The button that applies the ticks is at the top and at the bottom of the list (it can be long), and says how
    // many runs it will compare; leaving without it is called Cancel, never Close.
    const apply = () => { RB.closeModal(); onDone([...chosen]); };
    const buttons = [RB.button("Compare", apply, "primary"), RB.button("Compare", apply, "primary")];
    count = () => { for (const b of buttons) b.textContent = `Compare ${chosen.size} run${chosen.size === 1 ? "" : "s"}`; };
    count();
    RB.modal(h("div", null, h("div", {class: "card-h flat"}, h("h1", null, "Choose runs to compare"),
        h("div", {class: "row"}, RB.button("Cancel", RB.closeModal, "ghost"), buttons[0])),
      h("p", {class: "sub"}, "Ticked runs are compared; repeats of the same build are combined into one row."), list,
      h("div", {class: "row end mt14"}, RB.button("Cancel", RB.closeModal, "ghost"), buttons[1])), {label: "Choose runs to compare"});
  }

  RB.views.compare = async ctx => {
    let ids = ctx.route.parts[0] ? ctx.route.parts[0].split(",").filter(Boolean) : RB.compareSelection();
    RB.setCompareSelection(ids);
    const choose = next => {
      RB.setCompareSelection(next);
      RB.go("compare", next.join(","));
    };
    const data = await RB.api.post("/api/compare", {runs: ids, include_invalid: includeInvalid});
    if (!ctx.alive) return;
    const picked = data.picked || ids;
    const runsById = new Map((data.runs || []).map(r => [r.id, r]));
    const chips = picked.map(id => {
      const r = runsById.get(id) || {id, runner: (id.split("-")[1] || "")};
      const dot = h("span", {class: "dot", "aria-hidden": "true"});
      dot.style.background = RB.colorOf(r.runner);
      return h("button", {type: "button", class: "chip", "aria-pressed": "true", title: ids.length ? "Remove from the comparison" : "Picked automatically: click to remove",
        "aria-label": `${RB.nameOf(r.runner)} ${RB.stamp(id)}: remove`, onclick: () => choose(picked.filter(x => x !== id))},
        dot, `${RB.nameOf(r.runner)} ${r.build_label || ""}`.trim(), h("span", {class: "muted small"}, RB.stamp(id).slice(0, 16)),
        r.verdict === "invalid" ? h("span", {class: "tag warn"}, RB.endedAs(r.status) || "invalid") : null, h("span", {class: "x", "aria-hidden": "true"}, "x"));
    });
    const presetSame = ((data.key && data.key.blocking && data.key.blocking.same) || []).find(f => f[0] === "preset");
    const zonesSame = ((data.key && data.key.blocking && data.key.blocking.same) || []).find(f => f[0] === "zones");
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Compare"), h("div", {class: "sub"},
          `${presetSame ? "Preset " + String(presetSame[1]).split(" ")[0] + ", " : ""}${RB.weatherOf(data) ? "weather " + RB.weatherOf(data) + ", " : ""}${zonesSame ? "zones " + zonesSame[1] + ". " : ""}Higher frame rate and shorter frame times are better.`)),
        picked.length ? RB.exportMenu("Export report", fmt => RB.api.post("/api/compare/export", {runs: ids, include_invalid: includeInvalid, fmt})) : null),
      h("section", {class: "card mb16"}, h("div", {class: "row"}, chips,
        RB.button("+ Add runs", () => addRunsDialog(picked, choose), "ghost"),
        RB.button("Last job of each runner", () => choose([]), "ghost", {"aria-pressed": ids.length ? "false" : "true"}),
        RB.switchEl("Include invalid runs", includeInvalid, value => { includeInvalid = value; RB.render(); })),
        !ids.length ? h("p", {class: "note mt8"}, "No runs chosen: each runner is compared with all repeats of its "
          + "last job that has a valid run.") : null),
      picked.length ? [banner(data), rankingCard(data), zoneChart(data),
        h("div", {class: "grid g2e mt16"}, spreadChart(data), rankBars(data)), memoryCard(data), RB.shots.compareCard(data)]
        : h("section", {class: "card"}, RB.empty("No valid run to compare yet.", "Run a benchmark", () => RB.go("run"))));
  };
})();
