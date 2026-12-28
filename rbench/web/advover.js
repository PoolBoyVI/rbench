// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// "Runs on one chart", the second chart of the Advanced screen (RB.adv.panes.over): up to four runs of one zone on
// "seconds since this pass began", each a line of its medians in its runner's colour with a letter and a marker
// shape; under them the difference of every run to a base run, and the list "Seconds that stand out". Which run
// is marked, what differs, the differences and the rows of the list are the engine's; the page draws and words
// them. The pure functions hang on RB.adv.over and are tested with Node (tests/web).
"use strict";
(function () {
  const RB = window.RB;
  const {h, s} = RB;
  const A = RB.adv, D = A.draw, data = A.data;
  const O = A.over = {};

  // The sentences of this card.
  const T = {
    title: "Runs on one chart",
    hint: "Point at the chart, or click it and use the arrow keys, to read a second.",
    add: "Add a run from the table: select its row and choose Add to chart (four at most).",
    none: "No run is on this chart yet.",
    off: "Take off the chart",
    most: "Seconds that stand out",
    row: "A row is a second, or seconds in a row, where the difference is far from the usual one. Select a row to "
      + "move the read-out line there.",
    only: "Stutters only one of them had",
    label: "Runs on one chart: the arrow keys move along the zone",
  };
  const DIFF = 54;                      // a difference chart's height
  const WHY = 13;                       // one more line of words above a difference whose pair is marked
  const num = text => ({text, num: true});

  // ------------------------------------------------------------------ what an answer says, in words

  /** The runs of an overlay answer that have a line: the engine left them in. */
  O.drawn = answer => ((answer && answer.runs) || []).filter(run => !run.left_out && run.candles);
  /** The base run of the chart among them. */
  O.baseOf = answer => {
    const runs = O.drawn(answer);
    return runs.find(run => run.base) || runs[0] || null;
  };
  /** The difference of the run `label` to the base at second t: the engine's figure, null where it has none. */
  O.diffAt = (answer, label, t) => {
    const found = ((answer && answer.differences) || []).find(entry => entry.label === label);
    if (!found) return null;
    let at = -1;
    for (let k = 0; k < found.s.length && found.s[k] <= t; k++) at = k;
    return at < 0 ? null : found.diff_ms[at];
  };
  /** The card's sentence: what a line is, then the engine's sentence about the place, then which way is better. */
  O.sentence = answer => {
    const step = answer && answer.step_s;
    return "The median frame time of " + (!A.num(step) || step === 1 ? "each second" : "every " + step + " seconds")
      + ", one line per run. " + (answer && answer.place && answer.place.text ? answer.place.text + " " : "")
      + "Shorter is better.";
  };
  /** The read-out of stretch i of the base run, as lines: "24-25 s of zone 2", then one line a run. timed: the
      base run is a timed run, which recorded a scene and flew no zone: "24-25 s of the recording". */
  O.readout = (answer, i, timed) => {
    const base = O.baseOf(answer);
    if (!base || i < 0 || i >= base.candles.s.length) return [];
    const from = base.candles.s[i], to = from + base.candles.len_s[i], middle = (from + to) / 2;
    const lines = [A.span(from, to) + (timed ? " of the recording" : " of zone " + answer.zone)];
    for (const run of O.drawn(answer)) {
      const j = run === base ? i : A.hit(run.candles, middle);
      const median = j >= 0 ? run.candles.p50_ms[j] : null;
      let words = run.label + ": " + (A.num(median) ? "median " + A.ms(median) : "no frame in these seconds");
      const diff = run === base ? null : O.diffAt(answer, run.label, middle);
      if (A.num(diff) && A.num(median)) {
        words += Math.abs(diff) < 0.05 ? ", the same as " + base.label
          : ", " + (diff > 0 ? "slower" : "faster") + " than " + base.label + " by " + A.ms(Math.abs(diff));
      }
      const stutters = j >= 0 ? run.candles.stutters[j] : 0;
      if (stutters) words += ", " + stutters + (stutters === 1 ? " stutter" : " stutters");
      lines.push(words);
    }
    return lines;
  };
  /** One line a run that is not the base: "B against A: usually faster by 1.8 ms." (the engine's usual_diff_ms),
      and that no second stands out when the engine lists none. */
  O.usualWords = difference => {
    const usual = difference.usual_diff_ms, head = difference.label + " against " + difference.against + ": ";
    if (!A.num(usual)) return head + "no second holds frames of both.";
    return head + (Math.abs(usual) < 0.05 ? "usually the same."
      : "usually " + (usual > 0 ? "slower" : "faster") + " by " + A.ms(Math.abs(usual)) + ".")
      + ((difference.unusual || []).length ? "" : " No second stands out from that.");
  };
  /** A row of the engine's `unusual` in words: "slower by 2.3 ms"; for seconds in a row "slower by 2.3 ms at
      23-24 s", the stretch that stands out most, whose two figures the row shows. */
  O.rowWords = row => (row.word === "slower" || row.word === "faster"
    ? row.word + " by " + A.ms(Math.abs(row.diff_ms)) : String(row.word || "the same"))
    + (row.stretches > 1 ? " at " + A.span(row.s, row.s + row.len_s) : "");
  /** The tags of a run's entry in the legend: "base"; its verdict when that is not "valid"; "differs" when Compare
      would not rank it with the base run (title: the engine's reasons); "place not proven" when its camera checks
      did not pass or are not known (title: the engine's sentence). */
  O.tagsOf = run => [
    run.base ? {kind: "base", words: "base"} : null,
    run.verdict !== undefined && run.verdict !== "valid"
      ? {kind: "verdict", verdict: run.verdict, status: run.status} : null,
    run.against_base && run.against_base.marked
      ? {kind: "differs", words: "differs", title: (run.against_base.why || []).join(" ")} : null,
    run.place && run.place.known === false
      ? {kind: "place", words: "place not proven", title: run.place.text || ""} : null,
  ].filter(Boolean);
  /** The engine's only_one_stuttered, each second of a run once (it lists a second for every pair it is in). */
  O.onlyOne = list => {
    const seen = new Set();
    return (list || []).filter(entry => {
      const key = entry.s + " " + entry.label;
      return seen.has(key) ? false : !!seen.add(key);
    }).sort((a, b) => a.s - b.s || String(a.label).localeCompare(String(b.label)));
  };
  /** The table view: a row a stretch of the base run, every run's median and stutters, and each difference. */
  O.tableOf = answer => {
    const runs = O.drawn(answer), base = O.baseOf(answer);
    if (!base) return {head: ["Seconds"], rows: []};
    const others = runs.filter(run => run !== base);
    const head = ["Seconds"].concat(...runs.map(run => [num(run.label + " median (ms)"), num(run.label + " stutters")]),
      others.map(run => num(run.label + " against " + base.label + " (ms)")));
    const rows = base.candles.s.map((start, i) => {
      const end = start + base.candles.len_s[i], middle = (start + end) / 2;
      const cells = [A.span(start, end)];
      for (const run of runs) {
        const j = run === base ? i : A.hit(run.candles, middle);
        const stutters = j >= 0 ? run.candles.stutters[j] : null;
        cells.push(num(j >= 0 ? A.fix(run.candles.p50_ms[j]) : "-"), num(A.num(stutters) ? String(stutters) : "-"));
      }
      for (const run of others) {
        const diff = O.diffAt(answer, run.label, middle);
        cells.push(num(A.num(diff) ? (diff > 0 ? "+" : "") + A.fix(diff) : "-"));
      }
      return cells;
    });
    return {head, rows};
  };

  // ------------------------------------------------------------------ what is asked

  /** The zones a run flew in its measured lap (the run answer's passes), in order. */
  O.zonesOf = run => [...new Set(((run && run.passes) || []).filter(pass => pass.measured).map(pass => pass.zone)
    .filter(A.num))].sort((a, b) => a - b);
  /** The zone the chart shows: the one asked for when the base run flew it, else the one shown last, else the
      base run's first. */
  O.zoneFor = (zones, wanted, last) => zones.includes(wanted) ? wanted : zones.includes(last) ? last
    : zones.length ? zones[0] : null;
  /** The question to the engine. Only the measured lap is laid over; the step is the page's: one second, longer
      only when such stretches would be under 3.5 px apart. seconds: how long the base run's pass is. */
  O.request = (runs, base, zone, seconds, width, steps) => ({
    runs: runs.slice(), zone, lap: "measured", base,
    step: Math.max(1, (A.num(seconds) && seconds > 0 ? A.stepFor(seconds, width, 3.5, steps) : null) || 1)});
  /** The plot's height: by the window's height; in the layout "Chart" what the window and the difference charts
      leave. */
  O.plotHeight = (layout, tall, others) => layout === "chart"
    ? Math.max(180, Math.min(500, tall - 470 - others * 74)) : tall >= 1000 ? 196 : tall >= 860 ? 176 : 156;

  // ------------------------------------------------------------------ the card

  let zoneLast = null;                  // the zone shown last (not kept)

  function tagEl(tag) {
    if (tag.kind === "verdict") return RB.verdictBadge(tag.verdict, tag.status);
    return h("span", {class: "tag" + (tag.kind === "place" ? " warn" : ""), title: tag.title || null}, tag.words,
      tag.kind === "differs" && tag.title ? h("span", {class: "sr-only"}, ": " + tag.title) : null);
  }

  /** What stands in a run's entry of the legend, the last of it and the button that takes the run off held together
      (.adv-keep): where an entry goes onto a second line, in a narrow pane, no "x" stands there alone. */
  O.keepLast = (parts, button) => {
    const shown = parts.flat(Infinity).filter(part => part);
    return [shown.slice(0, -1), h("span", {class: "adv-keep"}, shown[shown.length - 1], button)];
  };

  function mount(ctx, box) {
    // infos: the run answers of the runs on the chart (who flew it, its zones); answer: the overlay; picked: the
    // zone chosen in this card (null: the selected run's zone); index: the stretch of the read-out line (-1: none).
    const st = {infos: new Map(), answer: null, problem: null, zone: null, picked: null, index: -1, geo: null,
                asked: 0, steps: [], states: {}, controlsFor: null, shown: null};
    const subEl = h("span"), legendEl = h("div", {class: "adv-strip"}), controls = h("div", {class: "adv-controls"});
    const read = h("div", {class: "adv-read"}), message = h("p", {class: "sub adv-note hidden"});
    const host = h("div", {class: "adv-plot", tabindex: 0, role: "slider", "aria-orientation": "horizontal",
                           "aria-label": T.label, style: {userSelect: "none"}});
    const most = h("div", {class: "adv-most"}), tableBox = h("div");
    const chart = h("div", null, read, h("div", {class: "adv-over"}, host, most));
    // The table view is the chart's twin: every median, every stutter count and every difference the chart draws.
    const fillTable = () => {
      const table = O.tableOf(st.problem ? null : st.answer);
      RB.fill(tableBox, D.tallTable(RB.charts.table(table.head, table.rows)));
    };
    // The legend and the controls stand above both views: zone and base run choose the table's rows too. So does
    // the sentence that stands in the plot's place when the runs cannot be laid over each other.
    const card = RB.charts.card(T.title, subEl, chart, tableBox, h("div", null, legendEl, controls, message),
                                data.modeSwitch());
    card.classList.add("adv-chart");

    // The plot's width: that of its box; while the table view hides the box, the width it had last.
    let wide = 0, late = false;
    const plotWidth = () => Math.max(320, Math.floor(host.clientWidth || wide)) - D.LEFT - D.RIGHT;
    const infoOf = id => st.infos.get(id) || {};
    const colorOf = id => infoOf(id).runner ? RB.colorOf(infoOf(id).runner) : RB.NEUTRAL;
    const shapeOf = id => A.SHAPES[Math.max(0, data.onChart.indexOf(id)) % A.SHAPES.length];
    const nameOf = id => {
      const info = infoOf(id);
      return info.runner ? RB.nameOf(info.runner, info.runner_name) + " " + RB.buildText(info.runner, info.build_label)
        : id;
    };

    let pressed = false;                                 // an "x" was pressed, and the entries are not made anew yet
    /** One entry a run on the chart, also while the engine has not answered: the letter, the key of its line, who
        flew it, the tags, and the button that takes it off. A run the engine left out keeps its entry, muted,
        with the engine's sentence. */
    function fillLegend() {
      const answer = st.problem ? null : st.answer;
      // The entries are made anew: a "take off" button that had the keyboard hands it to the one in its place.
      const had = [...legendEl.querySelectorAll("button")].indexOf(document.activeElement);
      RB.fill(legendEl, data.onChart.map((id, n) => {
        const info = infoOf(id), run = ((answer && answer.runs) || []).find(entry => entry.id === id) || {};
        const entry = Object.assign({verdict: info.verdict, status: info.status}, run, {base: id === data.chartBase});
        return h("span", {class: "adv-runkey" + (run.left_out ? " muted" : "")}, O.keepLast([
          D.letterBox(run.label || A.LETTERS[n]), run.left_out ? null : D.key(shapeOf(id), colorOf(id)),
          info.runner ? [h("b", null, RB.nameOf(info.runner, info.runner_name)),
                         RB.buildText(info.runner, info.build_label)] : h("b", {class: "mono"}, id),
          info.created_utc ? h("span", {class: "muted small"}, RB.stamp(info.created_utc)) : null,
          O.tagsOf(entry).map(tagEl), run.left_out ? h("span", {class: "small"}, run.left_out) : null,
          // which run it is that has no frames to lay over the others (the engine's sentence for that state)
          ["none", "live"].includes(info.frames_state) && st.states[info.frames_state]
            ? h("span", {class: "muted small"}, st.states[info.frames_state]) : null],
          h("button", {type: "button", class: "adv-x", title: T.off,
                       "aria-label": "Take " + nameOf(id) + " off the chart",
                       onclick: () => { pressed = true; data.takeOff(id); }}, "x")));
      }), h("span", {class: "muted small"}, T.add));
      const buttons = legendEl.querySelectorAll("button");
      // Drawn anew by itself (the answer has come, a run has ended): the page stays. After an "x" was pressed the next
      // one is brought into sight: it stands a line higher then, and could lie under the page's top bar.
      if (had >= 0 && buttons.length) buttons[Math.min(had, buttons.length - 1)].focus({preventScroll: !pressed});
      pressed = false;
    }

    /** "Zone" (the zones the base run flew) and "Base run of the chart": one flight, which a difference second by
        second needs to stand against. It is not the page's Base, which may be a build. */
    function fillControls(zones) {
      const ids = data.onChart, timed = A.timed(infoOf(data.chartBase));
      const key = JSON.stringify([zones, ids, ids.map(nameOf), timed]);
      if (key !== st.controlsFor) {
        st.controlsFor = key;
        st.zoneSeg = RB.seg("Zone", zones.map(zone => [zone, String(zone)]), st.zone, value => {
          st.picked = zoneLast = value;
          load();
        });
        const base = infoOf(data.chartBase);
        [...st.zoneSeg.children].forEach((button, n) => {
          const pass = (base.passes || []).find(entry => entry.zone === zones[n]);
          button.title = "Zone " + zones[n] + (pass && pass.name ? " " + pass.name : "");
        });
        st.baseSelect = RB.select("Base run of the chart", ids.map((id, n) => {
          const info = infoOf(id);
          return [id, A.LETTERS[n] + ": " + (info.runner ? A.buildWords(info.runner, info.build_label) : id)];
        }), data.chartBase, value => data.setChartBase(value));
        // a label stays with its control when the row breaks in a narrow window; a timed run recorded a scene the
        // player named, no zone: there is nothing to choose
        const place = timed ? [h("span", {class: "adv-lab"}, "Scene"), h("span", null, A.sceneWords(base))]
          : zones.length ? [h("span", {class: "adv-lab"}, "Zone"), st.zoneSeg] : null;
        RB.fill(controls, place ? h("span", {class: "adv-field"}, place) : null,
          h("label", {class: "adv-field"}, h("span", null, "Base run of the chart"), st.baseSelect));
      }
      [...st.zoneSeg.children].forEach((button, n) =>
        button.setAttribute("aria-pressed", String(zones[n] === st.zone)));
      st.baseSelect.value = data.chartBase || "";
    }

    /** The list under the chart: what is usual between each run and the base, and the engine's rows. */
    function fillMost() {
      const answer = st.problem ? null : st.answer, base = O.baseOf(answer);
      const differences = (answer && answer.differences) || [];
      if (!base || !differences.length) return RB.fill(most);
      const rows = [].concat(...differences.map(entry =>
        (entry.unusual || []).map(row => ({label: entry.label, row}))));
      const more = differences.reduce((sum, entry) => sum + (entry.unusual_more || 0), 0);
      const only = O.onlyOne(answer.only_one_stuttered);
      const head = cells => h("thead", null, h("tr", null, cells.map(cell => typeof cell === "string"
        ? h("th", null, cell) : h("th", {class: "num"}, cell.text))));
      RB.fill(most, h("h3", null, T.most),
        differences.map(entry => h("p", {class: "adv-usual"}, O.usualWords(entry))),
        rows.length ? h("table", {class: "adv-table"},
          head(["Run", "Seconds", "Against " + base.label, num(base.label + " (ms)"), num("Run (ms)")]),
          h("tbody", null, rows.map(({label, row}) => h("tr", {
            class: "click", tabindex: 0, onclick: () => showAt(row.s + row.len_s / 2),
            onkeydown: ev => { if (ev.key === "Enter") showAt(row.s + row.len_s / 2); }},
          h("td", null, D.letterBox(label)), h("td", null, A.span(row.from_s, row.to_s)),
          // these words may break: beside the chart the list is narrow, and its table must stay inside the card
          h("td", {class: "adv-wrap"}, O.rowWords(row)), h("td", {class: "num"}, A.fix(row.base_ms)),
          h("td", {class: "num"}, A.fix(row.ms)))))) : null,
        rows.length ? h("p", {class: "note"}, T.row) : null,
        more ? h("p", {class: "note"}, more + (more === 1 ? " more stands out less and is not listed."
          : " more stand out less and are not listed.")) : null,
        // a list that can be long (a run that stutters every few seconds): in a box of its own height
        only.length ? [h("h3", {class: "mt12"}, T.only), h("div", {class: "table-wrap tall half"},
          h("table", {class: "adv-table"}, head(["Seconds", "Run", num("Stutters")]),
            h("tbody", null, only.map(entry => h("tr", null, h("td", null, A.span(entry.s, entry.s + entry.len_s)),
              h("td", null, D.letterBox(entry.label)), h("td", {class: "num"}, String(entry.stutters)))))))] : null);
    }

    // -------------------------------------------------------------- the read-out

    // The strip of the read-out only grows: when the read-out goes away, nothing below it moves under the pointer.
    let readTall = 0;
    const keepTall = () => {
      const tall = read.offsetHeight;
      if (tall > readTall) {
        readTall = tall;
        read.style.minHeight = tall + "px";
      }
    };
    function hide() {
      st.index = -1;
      if (st.geo) st.geo.cross.setAttribute("visibility", "hidden");
      host.removeAttribute("aria-valuetext");
      RB.fill(read, h("span", {class: "muted"}, T.hint));
    }
    function show(i) {
      const geo = st.geo, base = O.baseOf(st.answer);
      if (!geo || !base || i < 0 || i >= base.candles.s.length) return hide();
      st.index = i;
      const cx = D.px(geo.x(base.candles.s[i] + base.candles.len_s[i] / 2));
      geo.cross.setAttribute("x1", cx);
      geo.cross.setAttribute("x2", cx);
      geo.cross.setAttribute("visibility", "visible");
      const lines = O.readout(st.answer, i, A.timed(infoOf(data.chartBase || data.onChart[0])));
      host.setAttribute("aria-valuenow", String(i));
      host.setAttribute("aria-valuetext", lines.join(", "));
      RB.fill(read, h("b", null, lines[0]), lines.slice(1).map(line => h("span", null, line)));
      keepTall();
    }
    /** The read-out line at a second (a row of the list was selected). */
    function showAt(t) {
      const base = O.baseOf(st.answer);
      if (base) show(A.hit(base.candles, t));
    }

    // -------------------------------------------------------------- the drawing

    function draw() {
      const answer = st.answer, base = O.baseOf(answer);
      if (st.problem) return;
      if (!base) return void RB.fill(host);              // the engine left every run out: the legend says why
      late = !host.clientWidth;                          // not in sight (the table view is): drawn when it is again
      if (late) return;
      wide = host.clientWidth;
      const runs = O.drawn(answer), others = runs.filter(run => run !== base);
      const differences = others.map(run => ({
        run, found: (answer.differences || []).find(entry => entry.label === run.label),
        why: run.against_base && run.against_base.marked ? run.against_base.why || [] : []}))
        .filter(item => item.found);
      const width = plotWidth();
      const height = O.plotHeight(data.layout(), window.innerHeight, differences.length);
      const lanes = runs.length * 12 + 26;
      const gaps = differences.map(item => DIFF + D.PANE_GAP + 4 + (item.why.length ? WHY : 0));
      const below = gaps.reduce((sum, v) => sum + v, 0);
      const full = width + D.LEFT + D.RIGHT, total = lanes + 10 + height + D.AXIS + below + 6;
      const end = run => run.candles.s.length
        ? run.candles.s[run.candles.s.length - 1] + run.candles.len_s[run.candles.s.length - 1] : 0;
      const t1 = Math.max(1, ...runs.map(end));
      const x = A.xOf(0, t1, width);
      const medians = [].concat(...runs.map(run => run.candles.p50_ms.filter(A.num)));
      const scale = medians.length ? A.scaleLines(medians, height) : A.scaleLive([], [], height);
      const svg = s("svg", {viewBox: `0 0 ${full} ${total}`, width: full, height: total, "aria-hidden": "true"});
      const plot = s("g", {transform: `translate(${D.LEFT} ${lanes + 10})`});
      // One thin lane a run: a tick in every second that holds a stutter.
      plot.append(D.text(0, -lanes + 2, "start", "Stutters of each run", "small"));
      runs.forEach((run, n) => {
        const y = -lanes + 6 + n * 12;
        plot.append(D.text(-8, y + 9, "end", run.label, "small"));
        plot.append(s("line", {x1: 0, x2: width, y1: y + 5.5, y2: y + 5.5, stroke: RB.GRID, "stroke-width": 1}));
        plot.append(s("path", {d: D.stutterTicks(run.candles, x, y + 1), fill: colorOf(run.id)}));
      });
      D.grid(plot, scale, width, height, "ms");
      // The lines. Two builds of one runner wear one colour: the marker's shape and the letter at the line's end
      // tell them apart. A marker about every 34 px, shifted from run to run so that two never lie on each other.
      const ends = [];
      runs.forEach((run, n) => {
        const color = colorOf(run.id), candles = run.candles;
        const every = Math.max(2, Math.round(34 / (width / Math.max(1, candles.s.length))));
        const marks = s("g", null);
        let line = "", open = true;
        candles.s.forEach((start, i) => {
          if (!A.num(candles.p50_ms[i])) { open = true; return; }
          const cx = x(start + candles.len_s[i] / 2), cy = scale.y(candles.p50_ms[i]);
          line += (open ? "M" : "L") + cx.toFixed(1) + " " + cy.toFixed(1);
          open = false;
          if ((i + n * 2) % every === Math.floor(every / 2)) marks.append(D.shapeAt(shapeOf(run.id), cx, cy, color));
          ends[n] = cy;
        });
        plot.append(s("path", {d: line, stroke: color, "stroke-width": 2, fill: "none", "stroke-linejoin": "round",
                               "stroke-linecap": "round"}));
        plot.append(marks);
      });
      // The letters at the lines' ends, kept 13 px apart.
      const order = runs.map((run, n) => ({run, y: ends[n]})).filter(item => A.num(item.y)).sort((a, b) => a.y - b.y);
      order.forEach((item, n) => { if (n && item.y < order[n - 1].y + 13) item.y = order[n - 1].y + 13; });
      for (const item of order) plot.append(D.text(width + 30, item.y + 4, "start", item.run.label, "val"));
      D.timeAxis(plot, 0, t1, width, height, false);
      // One difference chart a run that is not the base, all on one scale: above the zero line the run is slower.
      const sizes = [].concat(...differences.map(item => item.found.diff_ms.filter(A.num).map(Math.abs)));
      const limit = Math.max(0.5, ...sizes);
      let above = height + D.AXIS;
      differences.forEach((item, n) => {
        const {run, found, why} = item, marked = why.length > 0;
        const top = above + D.PANE_GAP + 4 + (marked ? WHY : 0), mid = top + DIFF / 2;
        above += gaps[n];
        plot.append(D.text(0, top - 5 - (marked ? WHY : 0), "start", run.label + " against " + base.label
          + ": difference of the medians (ms). Above the line " + run.label + " is slower.", "small"));
        if (marked) plot.append(D.text(0, top - 5, "start", why.join(" "), "small"));
        plot.append(s("line", {x1: 0, x2: width, y1: D.px(mid), y2: D.px(mid), "stroke-width": 1,
                               style: {stroke: "var(--line-strong)"}}));
        plot.append(D.text(-8, top + 9, "end", "+" + A.fix(limit, 1)), D.text(-8, mid + 4, "end", "0"),
                    D.text(-8, top + DIFF, "end", "-" + A.fix(limit, 1)));
        plot.append(D.text(width + 8, top + 9, "start", "slower", "small"),
                    D.text(width + 8, top + DIFF, "start", "faster", "small"));
        const step = found.step_s || answer.difference_step_s || 1, bars = [];
        found.diff_ms.forEach((v, i) => {
          if (!A.num(v) || !v) return;
          const x0 = x(found.s[i]), x1 = x(found.s[i] + step), across = Math.max(2, A.bodyWidth(x1 - x0));
          const high = Math.max(1, Math.abs(v) / limit * (DIFF / 2 - 2));
          // the free end is rounded, the end at the zero line square, as every bar of the app
          const r = Math.min(4, across / 2, high), up = v > 0 ? -1 : 1;
          const left = Math.round((x0 + x1) / 2 - across / 2);
          bars.push(`M${left} ${mid}v${(up * (high - r)).toFixed(1)}q0 ${up * r} ${r} ${up * r}h${across - 2 * r}`
            + `q${r} 0 ${r} ${-up * r}v${(-up * (high - r)).toFixed(1)}Z`);
        });
        plot.append(s("path", {d: bars.join(""), fill: colorOf(run.id)}));
      });
      const cross = s("line", {y1: -lanes + 6, y2: above, class: "adv-cross", visibility: "hidden"});
      plot.append(cross);
      svg.append(plot);
      RB.fill(host, svg);
      st.geo = {width, full, top: lanes + 10, bottom: above, x, t1, cross};
      host.setAttribute("aria-valuemin", "0");
      host.setAttribute("aria-valuemax", String(Math.max(0, base.candles.s.length - 1)));
      if (st.index >= 0) show(st.index); else hide();
    }

    function render() {
      const none = !!st.problem;
      host.style.opacity = "";
      for (const el of [read, host, most]) el.classList.toggle("hidden", none);
      message.classList.toggle("hidden", !none);
      RB.fill(subEl, none ? null : O.sentence(st.answer));
      RB.fill(message, st.problem);
      if (none) RB.fill(host);
      fillLegend();
      fillTable();
      fillMost();
      if (!none) draw();
    }

    // -------------------------------------------------------------- asking the engine

    /** The runs on the chart, their zone and their base: asked anew whenever one of them changes. */
    async function load() {
      const mine = ++st.asked;
      const ids = data.onChart.slice();
      const stale = () => !ctx.alive || mine !== st.asked;
      if (!ids.length) {
        st.shown = "none";
        return ctx.set(h("section", {class: "card adv-chart"},
          h("div", {class: "card-h"}, h("h2", null, T.title), h("div", {class: "row"}, data.modeSwitch())),
          h("p", {class: "sub adv-note"}, T.none + " " + T.add)));
      }
      if (st.shown !== "card") {
        RB.fill(host, RB.loading());
        ctx.set(card);                                   // in the page first: the step is chosen by its width
        st.shown = "card";
      } else {
        host.style.opacity = "0.55";                     // the last drawing stays, dimmed, until the new one is there
      }
      const [columns] = await Promise.all([data.columns().catch(() => null)].concat(
        ids.filter(id => !st.infos.has(id)).map(async id => {
          const info = await data.run(id).catch(() => null);       // a run that is gone: the engine says so below
          if (info) st.infos.set(id, info);
        })));
      if (stale()) return;
      st.steps = (columns && columns.limits && columns.limits.steps_s) || [];
      st.states = (columns && columns.frames_states) || {};
      const baseId = data.chartBase || ids[0], base = infoOf(baseId), zones = O.zonesOf(base);
      const sel = data.sel;
      st.zone = O.zoneFor(zones, st.picked !== null ? st.picked : sel ? sel.zone : null, zoneLast);
      if (st.zone !== null) zoneLast = st.zone;
      fillLegend();
      fillControls(zones);
      const pass = (base.passes || []).find(entry => entry.zone === st.zone && entry.measured) || {};
      const seconds = A.num(pass.duration_s) ? pass.duration_s : pass.planned_s;
      let answer = null, problem = null;
      try {
        answer = await data.overlay(O.request(ids, baseId, st.zone, seconds, plotWidth(), st.steps));
      } catch (error) {
        problem = error;
      }
      if (stale()) return;
      st.answer = answer;
      st.problem = problem ? RB.errorText(problem) : null;
      st.asks = problem ? null : {width: plotWidth(), seconds};
      render();
    }

    // -------------------------------------------------------------- pointing and the keys

    host.addEventListener("pointermove", ev => {
      const geo = st.geo, base = O.baseOf(st.answer), rect = host.getBoundingClientRect();
      if (!geo || !base || !rect.width) return;
      const k = geo.full / rect.width;                   // a box narrower than the drawing shows it smaller
      const px = (ev.clientX - rect.left) * k - D.LEFT, py = (ev.clientY - rect.top) * k - geo.top;
      if (px < 0 || px > geo.width || py < -geo.top || py > geo.bottom) {
        if (document.activeElement !== host) hide();
        return;
      }
      show(A.hit(base.candles, px / geo.width * geo.t1));
    });
    host.addEventListener("pointerleave", () => { if (document.activeElement !== host) hide(); });
    host.addEventListener("blur", () => hide());
    host.addEventListener("keydown", ev => {
      const base = O.baseOf(st.answer);
      if (ev.ctrlKey || ev.metaKey || ev.altKey || !base || st.problem) return;
      const count = base.candles.s.length, key = ev.key;
      const far = ev.shiftKey ? 10 : 1;
      const step = {ArrowRight: far, ArrowLeft: -far, PageDown: 10, PageUp: -10}[key];
      if (key === "Home") show(0);
      else if (key === "End") show(count - 1);
      else if (step) {
        show(Math.max(0, Math.min(count - 1, (st.index < 0 ? (step > 0 ? -1 : count) : st.index) + step)));
      } else if (key === "Escape" && st.index >= 0) hide();
      else return;
      ev.preventDefault();
    });

    // -------------------------------------------------------------- what changes around the card

    let layoutWas = data.layout();
    ctx.offs.push(data.on(what => {
      if (what === "chart") {
        load();
      } else if (what === "settings" && data.layout() !== layoutWas) {
        layoutWas = data.layout();                       // the plot's height goes by the layout
        if (st.answer && !st.problem) draw();
      }
    }));
    // Frames that rbench did not read beside a benchmark: asked again when that is over.
    ctx.on(batch => {
      const over = ["run_finished", "job_finished", "task_finished"];
      if (!st.problem || !batch.some(ev => over.includes(ev.type))) return;
      st.infos.clear();
      load();
    });
    // A chart is drawn for the width it has: a new width is a new drawing, and a new step when it asks for one.
    const resized = () => {
      const now = host.clientWidth;
      if (!now || !(late || Math.abs(now - wide) > 1) || !ctx.alive || !st.answer || st.problem) return;
      readTall = 0;                                      // another width breaks the lines elsewhere
      read.style.minHeight = "";
      draw();
      const step = O.request([], null, st.zone, st.asks && st.asks.seconds, plotWidth(), st.steps).step;
      if (step !== st.answer.step_s) load();
    };
    // Not inside the observer's own call: the drawing changes the box's height, and a size changed there is reported
    // by the browser as an error of the page.
    if (window.ResizeObserver) {
      let sizing = 0;
      const watch = new ResizeObserver(() => {
        cancelAnimationFrame(sizing);
        sizing = requestAnimationFrame(resized);
      });
      watch.observe(host);
      ctx.offs.push(() => { cancelAnimationFrame(sizing); watch.disconnect(); });
    }
    const tall = () => { if (ctx.alive && st.answer && !st.problem) draw(); };
    window.addEventListener("resize", tall);
    ctx.offs.push(() => window.removeEventListener("resize", tall));

    return load();
  }

  A.panes.over = {title: T.title, mount};
})();
