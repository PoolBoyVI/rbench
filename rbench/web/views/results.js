// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// Results (design 6): every run on this PC with filters, and the chosen run's page: KPI tiles, verdict and checks,
// zones, frame-time chart per zone, histogram, the conditions that must match for a comparison, files; Export,
// Open folder, Edit label, the report.
"use strict";
(function () {
  const RB = window.RB;
  const {h, slot, fill} = RB;
  const enc = RB.enc;

  const filters = {runner: "", preset: "", verdict: "", q: ""};
  const VERDICTS = [["", "All verdicts"], ["valid", "valid"], ["valid_with_warnings", "valid with warnings"],
                    ["invalid", "invalid or failed"]];
  const CLASS_WORDS = {blocking: "must match", caveat: "should match", information: "information"};

  // The comparison's chosen runs live in the session (Compare reads them).
  RB.compareSelection = () => { try { return JSON.parse(sessionStorage.getItem("rb.compare") || "[]"); } catch (_e) { return []; } };
  RB.setCompareSelection = ids => sessionStorage.setItem("rb.compare", JSON.stringify([...new Set(ids)]));

  function exportMenu(label, run) {
    const fmt = {value: "md"};
    return h("div", {class: "row"}, RB.seg("Export format", [["md", "Markdown"], ["csv", "CSV"], ["json", "JSON"]], "md", v => { fmt.value = v; }),
      RB.action(label, async () => {
        const answer = await run(fmt.value);
        if (answer && answer.path) RB.toast("good", `Exported to ${answer.path}`, 10000);
        else RB.toast("info", "Export cancelled: no folder was chosen");
      }));
  }
  RB.exportMenu = exportMenu;

  // A timed run as a report for the PortWatch Lab: the numbers its form asks for, what stands in the way, and the
  // frame-time log to pick in the form (POST /api/runs/<id>/export with fmt "lab"). rbench sends nothing itself.
  function labCard(detail, id) {
    const lab = detail.lab;
    if (!lab) return null;
    const n = lab.numbers || {};
    const save = RB.action("Save the frame-time log", async () => {
      const answer = await RB.api.post(`/api/runs/${enc(id)}/export`, {fmt: "lab"});
      if (answer && answer.path) RB.toast("good", `Saved as ${answer.path}: pick this file in the Lab's form`, 12000);
      else RB.toast("info", "Not saved: no folder was chosen");
    }, lab.usable ? "primary" : "");
    return h("section", {class: "card mt16"},
      h("div", {class: "card-h"}, h("h2", null, `Report for the ${lab.title}`), save),
      h("p", {class: "sub"}, "rbench sends nothing. Type these numbers into the Lab's \"Report a test\" form yourself and pick the saved log there; its server works the frame rates out again from the log."),
      RB.statusLine(lab.usable ? "good" : "warn", lab.usable ? "This recording can back a report" : "Not a report for the Lab as it is",
        lab.usable ? [lab.standard ? `You said you played to its standard, with ${lab.standard.upscaler_words}.` : "Send it only if you played by the rule below.",
          (lab.seen || {}).frame_generation === "off" ? "The game's log says that frame generation was off." : "rbench could not see whether frame generation was off: with it on, do not send this."].join(" ") : null),
      (lab.problems || []).map(text => RB.statusLine("crit", text)),
      RB.kv([["Average fps", RB.fmt(n.avg_fps, 1)], ["Lowest fps (a whole second)", RB.fmt(n.lowest_fps, 0)],
             ["Highest fps (a whole second)", RB.fmt(n.highest_fps, 0)], ["1% low fps (the Lab's own figure)", RB.fmt(n.low_1pct_fps, 1)],
             ["RAM used by the game", n.ram_gb === null || n.ram_gb === undefined ? "not measured" : `${RB.fmt(n.ram_gb, 1)} GB (peak)`],
             ["Video memory used", n.vram_gb === null || n.vram_gb === undefined ? "not measured" : `${RB.fmt(n.vram_gb, 1)} GB (peak)`],
             ["Log", `${n.frames || 0} frames over ${RB.fmt(n.seconds, 1)} s`]], "mt10"),
      h("details", {class: "mt10"}, h("summary", {class: "sub"}, "The Lab's testing rule, and what rbench cannot see"),
        h("p", {class: "small"}, lab.rule || ""),
        h("ul", {class: "small"}, (lab.notes || []).map(text => h("li", null, text)))));
  }

  // A timed run's extras: how smooth the recording was and the program's memory while it was recorded.
  function timedCard(detail) {
    const extra = detail.timed;
    if (!extra) return null;
    const s = extra.smoothness, m = extra.memory || {};
    return h("section", {class: "card mt16"},
      h("h2", null, "Smoothness and memory"),
      s ? RB.kv([["Stutters", String(s.stutters)], ["Frames over 16.7 ms (under 60 fps)", String(s.over_16_67ms)],
                 ["Frames over 33.3 ms (under 30 fps)", String(s.over_33_3ms)], ["Frames over 50 ms", String(s.over_50ms)],
                 ["Frames over 100 ms", String(s.over_100ms)],
                 ["Time lost beyond the 60 fps budget", `${RB.fmt(s.over_60fps_budget_pct, 1)} %`],
                 ["RAM used by the game (peak)", RB.gb(m.working_set_peak_mb)],
                 ["Video memory used by the game (peak)", RB.gb(m.vram_peak_mb)]]) :
        RB.statusLine("info", "No frames to judge", extra.problem || null),
      h("p", {class: "sub small mt8"}, `${extra.stutter_rule ? extra.stutter_rule.charAt(0).toUpperCase() + extra.stutter_rule.slice(1) + ". " : ""}Memory is the program's own, read once a second during the recording.`));
  }

  // A flight's memory (a timed run has it on its own card above).
  function memoryCard(detail) {
    if (detail.timed) return null;
    const m = detail.memory;
    return h("section", {class: "card mt16"},
      h("h2", null, "Memory"),
      m ? h("div", {class: "mt8"}, RB.kv([["Video memory (game)", RB.gb(m.vram_mb)], ["RAM (game)", RB.gb(m.ram_mb)],
        ["Video memory (all programs)", m.card_mb && m.card_used_mb ? `${RB.gb(m.card_used_mb)} of the card's ${RB.gb(m.card_mb)}` : "not measured"]])) :
        RB.statusLine("info", "Not measured in this run", "Runs made before rbench read the game's memory have no figures."),
      m ? h("p", {class: "sub small mt8"}, "The highest values in the measured lap, read every two seconds. They never decide a ranking.") : null);
  }

  function kpis(detail) {
    const o = detail.overall || {};
    const tiles = [["Mean of zones", RB.fmt(detail.fps_mean_of_zones, 2), "fps"], ["1 % low", RB.fmt(o.low_1pct_fps, 1), "fps"],
                   ["Median frame time", RB.fmt(o.p50_ms, 1), "ms"], ["99th percentile", RB.fmt(o.p99_ms, 1), "ms"],
                   ["Frames over 100 ms", RB.num(o.frames_over_100ms) ? String(o.frames_over_100ms) : "-", ""],
                   ["Worst frame", RB.fmt(o.worst_ms, 0), "ms"]];
    return h("div", {class: "grid g6"}, tiles.map(([l, v, u]) => h("div", {class: "kpi"}, h("div", {class: "l"}, l),
      h("div", {class: "v"}, v, u && v !== "-" ? h("span", {class: "u"}, u) : null))));
  }

  function checksCard(detail) {
    const checks = detail.checks || {};
    const counts = checks.counts || {};
    const verdict = detail.verdict || {};
    const order = {fail: 0, warn: 1, unknown: 2};
    const all = (checks.issues || []).slice().sort((a, b) => (order[a.status] ?? 3) - (order[b.status] ?? 3));
    const issues = all.filter(c => c.status === "fail" || c.status === "warn");
    const unknown = all.filter(c => c.status !== "fail" && c.status !== "warn");
    // What went wrong in one plain sentence and what to do; the proof (expected, found, evidence, the check's
    // name) is behind "Details".
    const line = c => {
      const kind = c.status === "fail" ? "crit" : c.status === "warn" ? "warn" : "info";
      if (!c.headline) {
        return RB.statusLine(kind, c.text ? c.text.replace(/\s*\[[^\]]+\]$/, "") : `${c.id} in ${String(c.scope || "").replace("pass:", "pass ")}`,
          c.text ? null : [c.observed ? `observed ${c.observed}` : null, c.expected ? `expected ${c.expected}` : null].filter(Boolean).join(", ") || null);
      }
      const where = c.where && c.where !== "whole run" ? ` (${c.where})` : "";
      return h("div", {class: "check"}, RB.icon(kind, 16), h("div", {class: "t"},
        h("div", null, `${c.headline}${where}`),
        c.advice ? h("div", {class: "muted small"}, RB.said(c.advice)) : null,
        c.details ? h("details", {class: "mt4"}, h("summary", {class: "sub small"}, "Details"),
          h("p", {class: "small muted break"}, RB.said(RB.counted(c.details)))) : null));
    };
    // How a run ended that failed or was stopped is told like a check: what it recorded quotes logs.
    const ended = detail.failure || {};
    const flagCheck = all.find(c => c.id === "run.flags" && c.status !== "pass");
    const flagsCovered = Boolean(flagCheck);
    // With a single flag that check says it whole, so the verdict's warning about the same flag is left out; with
    // several it only counts them (or tells of two as one, plainwords.py), and the warnings stay.
    const flagTexts = flagCheck && !String(flagCheck.observed || "").includes("; ") ? (detail.flags || []).map(f => f.text) : [];
    return h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, "Checks"),
        h("span", {class: "sub small"}, `${counts.pass || 0} passed, ${RB.plural(counts.warn || 0, "warning")}, `
          + `${counts.fail || 0} failed${counts.unknown ? ", " + counts.unknown + " could not be decided" : ""}`)),
      (verdict.reasons || []).map(r => r === ended.reason ? line(Object.assign({status: "fail"}, ended))
        : RB.statusLine("crit", r)),
      issues.length ? issues.map(line)
        : checks.present === false ? h("p", {class: "sub"}, "This run has no checks.") : h("p", {class: "sub"}, "No check failed or warned."),
      // The checks above already say these in plain words: a count with the checks' internal names, and a flag
      // that a check of its own reports, would only repeat them.
      (verdict.warnings || []).filter(w => !/^\d+ check\(s\) gave a warning/.test(w) && !flagTexts.includes(w)).map(w => RB.statusLine("warn", w)),
      flagsCovered ? null : (detail.flags || []).map(f => RB.statusLine("info", f.text || f.flag)),
      unknown.length ? h("details", {class: "mt8"},
        h("summary", {class: "sub small"}, `${RB.plural(unknown.length, "check")} could not be decided`),
        h("div", {class: "mt8"}, unknown.map(line))) : null,
      verdict.verdict === "invalid" ? h("p", {class: "note mt8"},
        "This run is shown but never ranked. The lines above say why.") : null);
  }

  function zonesCard(detail) {
    const zones = detail.zones || [];
    const timing = detail.timing || {};
    return h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, "Zones"),
        h("span", {class: "sub small"}, [RB.num(timing.world_reached_s) ? `world reached ${RB.fmt(timing.world_reached_s, 1)} s after start` : null,
          RB.num(timing.run_s) ? `run ${Math.round(timing.run_s)} s` : null].filter(Boolean).join(", "))),
      zones.length ? h("div", {class: "table-wrap"}, h("table", null,
        h("thead", null, h("tr", null, h("th", null, "Zone"), h("th", {class: "num"}, "Seconds"), h("th", {class: "num"}, "Frames"), h("th", {class: "num"}, "fps"),
          h("th", {class: "num"}, "1 % low"), h("th", {class: "num"}, "Median ms"), h("th", {class: "num"}, "p99 ms"), h("th", {class: "num"}, "Worst ms"))),
        h("tbody", null, zones.map(z => h("tr", null, h("td", null, `${z.zone} ${z.name || ""}`), h("td", {class: "num"}, RB.fmt(z.seconds, 1)),
          h("td", {class: "num"}, RB.num(z.frames) ? String(z.frames) : "-"), h("td", {class: "num"}, RB.fmt(z.fps, 2)), h("td", {class: "num"}, RB.fmt(z.low_1pct_fps, 1)),
          h("td", {class: "num"}, RB.fmt(z.p50_ms, 1)), h("td", {class: "num"}, RB.fmt(z.p99_ms, 1)), h("td", {class: "num"}, RB.fmt(z.worst_ms, 1))))))) :
        h("p", {class: "sub"}, "No zone was measured."));
  }

  function framesCard(ctx, id, detail, color) {
    const zones = (detail.zones || []).map(z => z.zone);
    const box = slot();
    if (!zones.length) return null;
    let zone = zones[0];
    const load = async () => {
      fill(box, h("section", {class: "card"}, h("h2", null, `Frame times, zone ${zone}`), RB.loading()));
      try {
        // Mean and worst per 1.25 s of flight (design 6), at least 8 steps.
        const seconds = ((detail.zones || []).find(z => z.zone === zone) || {}).seconds;
        const buckets = Math.max(8, Math.min(240, Math.round((Number(seconds) || 60) / 1.25)));
        const frames = await RB.api.get(`/api/runs/${enc(id)}/frames?zone=${enc(zone)}&buckets=${buckets}`);
        if (!ctx.alive) return;
        const legend = h("div", {class: "row between mb10"}, RB.charts.legend([{name: "mean", color, line: "solid"}, {name: "worst", color, line: "dashed"},
          {name: "spike above the scale", color: RB.STATUS_COLORS.crit}]), picker);
        fill(box, RB.charts.card(`Frame times, zone ${frames.zone} ${frames.name || ""}`,
          `Mean and worst frame per ${RB.fmt(frames.bucket_s, 2)} s step of the flight; lower is better. Red marks are spikes above the scale.`,
          RB.charts.lines(frames, color), RB.charts.linesTable(frames), legend));
      } catch (error) {
        fill(box, h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, `Frame times, zone ${zone}`), picker),
          error.status === 404 ? h("p", {class: "sub"}, error.message) : RB.errorBox(error, "No frame times for this zone")));
      }
    };
    const picker = RB.seg("Zone", (detail.zones || []).map(z => [z.zone, `${z.zone} ${z.name || ""}`]), zone, value => { zone = value; load(); });
    load();
    return box;
  }

  function histogramCard(ctx, id, detail, color) {
    const box = slot();
    // A run that was analysed and has no measured zone has no frames to show: nothing to ask for. One that rbench did
    // not get to analyse, because it was ended or the PC went down, or whose analysis failed, may have them.
    if (!(detail.zones || []).length && (detail.files || []).some(f => f.name === "results.json")
        && !(detail.flags || []).some(f => f.flag === "analysis_failed")) {
      return h("section", {class: "card"}, h("h2", null, "Frame-time distribution"),
        h("p", {class: "sub mt8"}, "No frames were measured."));
    }
    fill(box, h("section", {class: "card"}, h("h2", null, "Frame-time distribution"), RB.loading()));
    RB.api.get(`/api/runs/${enc(id)}/histogram`).then(hist => {
      if (!ctx.alive) return;
      fill(box, RB.charts.card("Frame-time distribution", `All ${RB.num(hist.frames) ? hist.frames + " " : ""}measured frames of the zones, ${hist.bin_ms || 1} ms steps.`,
        RB.charts.histogram(hist, color), RB.charts.histogramTable(hist)));
    }).catch(error => fill(box, h("section", {class: "card"}, h("h2", null, "Frame-time distribution"),
      error.status === 404 ? h("p", {class: "sub mt8"}, error.message) : RB.errorBox(error, "No histogram"))));
    return box;
  }

  function conditionsCard(detail) {
    const conditions = detail.conditions || [];
    const capture = detail.capture || {};
    return h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, "Conditions"), h("span", {class: "sub small"}, "what must match for a comparison")),
      conditions.length ? h("div", {class: "kv"}, conditions.map(c => [h("div", null, c.field, c.class && c.class !== "blocking" ? h("span", {class: "muted small"}, ` (${CLASS_WORDS[c.class] || c.class})`) : null),
        h("div", {class: c.value === null || c.value === undefined ? "muted" : null}, c.value === null || c.value === undefined ? "not recorded" : String(c.value))]))
        : h("p", {class: "sub"}, "No condition was recorded."),
      h("h3", {class: "mt14"}, "Capture"),
      RB.kv([["Frame source", capture.backend || "-"], ["Tool", capture.tool || "-"], capture.broker_version ? ["Capture helper", capture.broker_version] : null], "narrow"));
  }

  function filesCard(id, detail) {
    return h("section", {class: "card"}, h("div", {class: "card-h"}, h("h2", null, "Files"),
        h("div", {class: "row"}, RB.action("Show report", async () => {
          const text = await RB.api.text(`/api/runs/${enc(id)}/report.md`);
          const area = h("textarea", {readonly: true, "aria-label": "Report"});
          area.value = String(text);
          RB.modal(h("div", null, h("div", {class: "card-h flat"}, h("h1", null, "Report"), h("div", {class: "row"},
            RB.button("Copy", () => RB.copy(String(text), "Report copied")), RB.button("Close", RB.closeModal, "ghost"))), h("div", {class: "mt12"}, area)), {label: "Report"});
        }, "ghost"), RB.action("Open folder", () => RB.api.post(`/api/runs/${enc(id)}/open-folder`), "ghost"))),
      (detail.files || []).length ? h("table", null, h("tbody", null, detail.files.map(f => h("tr", null, h("td", {class: "mono"}, f.name), h("td", {class: "num sub"}, RB.bytes(f.bytes))))))
        : h("p", {class: "sub"}, "No file."));
  }

  async function showRun(ctx, box, id) {
    fill(box, RB.loading("Loading the run..."));
    let detail;
    try { detail = await RB.api.get(`/api/runs/${enc(id)}`); } catch (error) { fill(box, RB.errorBox(error, "This run could not be read")); return; }
    if (!ctx.alive) return;
    const sum = detail.summary || {};
    const color = RB.colorOf(sum.runner);
    const head = h("div", {class: "head mt26"}, h("div", null, h("div", {class: "muted small mono"}, sum.id || id),
        h("h1", {class: "mt4"}, RB.rn(sum.runner, `${sum.build_label || sum.build || ""} - ${sum.mode === "timed" ? "timed run, " + (sum.scene || "scene not named") : "preset " + (sum.preset || "-")}${sum.label ? " - " + sum.label : ""}`, RB.nameOf(sum.runner, sum.runner_name)))),
      h("div", {class: "row"}, RB.verdictBadge(sum.verdict, sum.status),
        RB.button("Add to comparison", () => {
          const ids = RB.compareSelection().concat([sum.id || id]);
          RB.setCompareSelection(ids);
          RB.go("compare", ids.join(","));
        }),
        RB.action("Edit label", async () => {
          const input = h("input", {type: "text", value: sum.label || "", "aria-label": "Label", maxlength: 120});
          const ok = await RB.confirm("Edit label", "The label shows in the history and in comparisons.", "Save", {extra: h("div", {class: "field"}, input)});
          if (!ok) return;
          await RB.api.put(`/api/runs/${enc(id)}`, {label: input.value.trim()});
          RB.toast("good", "Label saved");
          RB.render();
        }, "ghost")));
    fill(box, head,
      h("div", {class: "row end mb12"}, exportMenu("Export", fmt => RB.api.post(`/api/runs/${enc(id)}/export`, {fmt}))),
      kpis(detail),
      h("div", {class: "grid g2 mt16"}, zonesCard(detail), checksCard(detail)),
      timedCard(detail),
      memoryCard(detail),
      labCard(detail, id),
      RB.shots.runCard(sum.id || id, detail.screenshots),
      h("div", {class: "mt16"}, framesCard(ctx, id, detail, color)),
      h("div", {class: "grid g2 mt16"}, histogramCard(ctx, id, detail, color), conditionsCard(detail)),
      h("div", {class: "mt16"}, filesCard(id, detail)));
  }

  RB.views.results = async ctx => {
    let selected = ctx.route.parts[0] || null;
    const tableBox = slot(), runBox = slot();
    const runs0 = await RB.api.get("/api/runs");
    const runnerIds = [...new Set(runs0.map(r => r.runner))];
    const presets = [...new Set(runs0.map(r => r.preset).filter(Boolean))].sort();
    const search = h("input", {type: "text", placeholder: "Search labels", "aria-label": "Search labels", value: filters.q});
    let timer = null;
    search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => { filters.q = search.value.trim(); load(); }, 250); });
    let box = null, shown = null;                        // the list's own box, and the question its rows answer
    const load = async () => {
      const query = Object.entries(filters).filter(([, v]) => v).map(([k, v]) => `${k}=${enc(v)}`).join("&");
      let runs;
      try { runs = await RB.api.get("/api/runs" + (query ? "?" + query : "")); } catch (error) { fill(tableBox, RB.errorBox(error, "The runs could not be listed")); return; }
      if (!ctx.alive) return;
      if (!runs0.length) {
        fill(tableBox, RB.empty("No runs yet.", "Run a benchmark", () => RB.go("run")));
        return;
      }
      if (!runs.length) { fill(tableBox, h("p", {class: "sub"}, "No run matches these filters.")); return; }
      const pick = id => {
        selected = id;
        RB.setHash("results", id);
        for (const tr of tableBox.querySelectorAll("tr[data-id]")) tr.classList.toggle("sel", tr.dataset.id === id);
        showRun(ctx, runBox, id);
      };
      // The same question again (a run has ended): the list stays where it was moved to and its row keeps the keys,
      // as in the tables of the Advanced tab (advtable.js, drawRows).
      const [top, left] = box && query === shown ? [box.scrollTop, box.scrollLeft] : [0, 0];
      const had = box && box.contains(document.activeElement) ? document.activeElement : null;
      const seen = !!had && Math.abs(RB.adv.draw.outBy(had)) < 2;
      shown = query;
      box = h("div", {class: "table-wrap tall"}, h("table", null,
        h("thead", null, h("tr", null, h("th", null, "Date"), h("th", null, "Runner"), h("th", null, "Build"), h("th", null, "Preset"), h("th", null, "Zones"),
          h("th", null, "Label"), h("th", null, "Verdict"), h("th", {class: "num"}, "Mean of zones (fps)"))),
        h("tbody", null, runs.map(r => h("tr", {class: "click" + (r.id === selected ? " sel" : ""), "data-id": r.id, tabindex: 0,
          onclick: () => pick(r.id), onkeydown: ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(r.id); } }},
          h("td", {class: "mono"}, RB.time(r.id)), h("td", null, RB.rn(r.runner, null, RB.nameOf(r.runner, r.runner_name))), h("td", null, r.build_label || r.version || r.build || "-"),
          h("td", null, r.mode === "timed" ? "timed" : r.preset || "-"), h("td", null, r.mode === "timed" ? r.scene || "-" : RB.zoneText(r.zones) + (r.weather ? ", " + r.weather : "")), h("td", {class: "sub"}, r.label || ""),
          h("td", null, RB.verdictBadge(r.verdict, r.status)),
          h("td", {class: "num"}, RB.fpsOf(r.fps_mean_of_zones, r.verdict)))))));
      fill(tableBox, box);
      box.scrollTop = top;
      box.scrollLeft = left;
      const again = had && [...box.querySelectorAll("tr[data-id]")].find(tr => tr.dataset.id === had.dataset.id);
      if (again) {
        again.focus({preventScroll: true});
        if (seen) RB.adv.draw.reveal(again);
      }
      if (!selected || !runs0.some(r => r.id === selected)) selected = runs[0].id;
      if (!runBox.firstChild) pick(selected);
    };
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "Results"), h("div", {class: "sub"}, "Every run on this PC. Select one to see its details."))),
      h("section", {class: "card"},
        h("div", {class: "row mb12"},
          RB.select("Runner", [["", "All runners"]].concat(runnerIds.map(id => [id, RB.nameOf(id)])), filters.runner, v => { filters.runner = v; load(); }),
          RB.select("Preset", [["", "All presets"]].concat(presets.map(p => [p, `preset ${p}`])), filters.preset, v => { filters.preset = v; load(); }),
          RB.select("Verdict", VERDICTS, filters.verdict, v => { filters.verdict = v; load(); }),
          search),
        tableBox),
      runBox);
    await load();
    // A finished run, job or timed recording: the list is read again at once, and once more when the run's report
    // (written just after) is in place.
    ctx.on(batch => {
      if (!batch.some(ev => ev.type === "run_finished" || ev.type === "job_finished" || ev.type === "task_finished")) return;
      load();
      ctx.later(2500, load);
    });
  };
})();
