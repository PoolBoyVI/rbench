// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// rbench's charts, drawn as SVG from the API's figures: ranking bars, grouped per-zone bars, frame-time lines,
// the frame-time histogram and the repeat-spread dot plot. Every chart sits in a card with a Chart / Table switch
// (the table holds the same figures), a legend when it shows two or more series, and a tooltip on hover and focus.
"use strict";
(function () {
  const RB = window.RB;
  const {h, s} = RB;
  const charts = RB.charts = {};

  // A tidy axis: 0 .. max in about `count` steps of 1, 2, 2.5 or 5 x 10^n.
  function axis(maxValue, count = 5) {
    const top = Math.max(Number(maxValue) || 0, 1e-9);
    const raw = top / count;
    const power = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(f => f * power).find(v => v >= raw) || 10 * power;
    const max = Math.ceil(top / step - 1e-9) * step;
    const ticks = [];
    for (let v = 0; v <= max + step / 2; v += step) ticks.push(Number(v.toFixed(6)));
    return {max, step, ticks};
  }
  charts.axis = axis;
  const label = v => Number.isInteger(v) ? String(v) : String(Number(v.toFixed(2)));

  function barH(x, y, w, ht, r = 4) {
    r = Math.min(r, ht / 2, Math.max(w, 0));
    return `M${x},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + ht - r}Q${x + w},${y + ht} ${x + w - r},${y + ht}H${x}Z`;
  }
  function barV(x, y, w, ht, r = 4) {
    r = Math.min(r, w / 2, Math.max(ht, 0));
    return `M${x},${y + ht}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + ht}Z`;
  }
  // A transparent area that shows the tooltip on hover and on keyboard focus.
  function hit(attrs, lines) {
    const el = s("rect", Object.assign({class: "hit", tabindex: 0, role: "img", "aria-label": lines.filter(Boolean).join(", ")}, attrs));
    el.addEventListener("mousemove", ev => RB.showTip(ev, lines));
    el.addEventListener("mouseleave", RB.hideTip);
    el.addEventListener("focus", ev => RB.showTip(ev, lines));
    el.addEventListener("blur", RB.hideTip);
    return el;
  }

  // ------------------------------------------------------------------ card, legend, table

  charts.card = (title, sub, chartEl, tableEl, legendEl, extra) => {
    if (!tableEl) throw new Error("a chart needs its table view");
    const chartBox = h("div", {class: "chart"}, chartEl);
    const tableBox = h("div", {class: "hidden table-wrap"}, tableEl);
    const view = RB.seg("View", [["chart", "Chart"], ["table", "Table"]], "chart", value => {
      chartBox.classList.toggle("hidden", value !== "chart");
      tableBox.classList.toggle("hidden", value !== "table");
      RB.hideTip();
    });
    return h("section", {class: "card"},
      h("div", {class: "card-h"}, h("div", null, h("h2", null, title), sub ? h("div", {class: "sub small"}, sub) : null),
        h("div", {class: "row"}, extra || null, view)),
      legendEl || null, chartBox, tableBox);
  };
  // items: [{name, color, dashed (outline only), line ("solid" | "dashed")}]
  charts.legend = (items, extra) => h("div", {class: "legend"}, items.map(item => {
    if (item.line) {
      return h("span", null, s("svg", {width: 22, height: 6, "aria-hidden": "true"}, s("line", {x1: 0, x2: 22, y1: 3, y2: 3,
        stroke: item.color, "stroke-width": 2, "stroke-dasharray": item.line === "dashed" ? "5 4" : null})), item.name);
    }
    const dot = h("span", {class: "dot" + (item.dashed ? " dashed" : ""), "aria-hidden": "true"});
    if (!item.dashed) dot.style.background = item.color || RB.NEUTRAL;
    else if (item.color) dot.style.borderColor = item.color;
    return h("span", null, dot, item.name);
  }), extra || null);
  charts.table = (head, rows) => h("table", null,
    h("thead", null, h("tr", null, head.map(cell => typeof cell === "string" ? h("th", null, cell) : h("th", {class: cell.num ? "num" : null}, cell.text)))),
    h("tbody", null, rows.map(row => h("tr", null, row.map(cell => cell && typeof cell === "object" && !(cell instanceof Node) && "text" in cell
      ? h("td", {class: cell.num ? "num" : null}, cell.text) : h("td", null, cell))))));

  // ------------------------------------------------------------------ ranking bars

  // rows: [{name, sub, value, color, hollow, tip: [lines]}]; higher is better.
  charts.bars = (rows, opts = {}) => {
    const W = opts.width || 700, rowH = 40, left = 170, right = 90, top = 6;
    const H = top + rows.length * rowH + 22;
    const {max, ticks} = axis(Math.max(...rows.map(r => Number(r.value) || 0), 1) * 1.02, 5);
    const x = v => left + (W - left - right) * Math.max(0, v) / max;
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.label || "Ranking"});
    for (const t of ticks) {
      svg.append(s("line", {x1: x(t), x2: x(t), y1: top, y2: H - 20, stroke: RB.GRID, "stroke-width": 1}),
                 s("text", {x: x(t), y: H - 6, "text-anchor": "middle"}, label(t)));
    }
    rows.forEach((r, i) => {
      const y = top + i * rowH + 10, bh = 20;
      const name = String(r.name || "");
      svg.append(s("text", {x: 0, y: y + 12, class: "val"}, name.length > 24 ? name.slice(0, 23) + "..." : name),
                 s("text", {x: 0, y: y + 26, class: "small"}, String(r.sub || "").slice(0, 32)));
      if (RB.num(r.value)) {
        svg.append(s("path", {d: barH(left, y, Math.max(1, x(r.value) - left), bh), fill: r.hollow ? "none" : r.color,
                              stroke: r.hollow ? r.color : RB.SURFACE, "stroke-width": r.hollow ? 1.6 : 0,
                              "stroke-dasharray": r.hollow ? "4 3" : null}),
                   s("text", {x: x(r.value) + 8, y: y + 15, class: "val"}, RB.fmt(r.value, 1) + (r.hollow ? " (" + (r.hollowWord || "invalid") + ")" : "")));
      } else {
        svg.append(s("text", {x: left, y: y + 15}, "no figure"));
      }
      svg.append(hit({x: left, y: y - 6, width: W - left, height: bh + 12}, r.tip || [name, RB.fmt(r.value, 2)]));
    });
    svg.append(s("text", {x: W - 4, y: H - 6, "text-anchor": "end"}, opts.unit || "fps"));
    return svg;
  };

  // ------------------------------------------------------------------ grouped bars per zone

  // zones: [{zone, name}]; series: [{name, color, hollow, values: [number|null per zone], tips: [[lines] per zone]}]
  charts.grouped = (zones, series, opts = {}) => {
    const W = 1190, H = 320, L = 44, R = 10, T = 26, B = 46;
    const values = series.flatMap(sr => sr.values.filter(RB.num).map(Number));
    const {max, ticks} = axis(Math.max(1, ...values) * 1.05, 5);
    const y = v => T + (H - T - B) * (1 - Math.max(0, v) / max);
    const gw = (W - L - R) / Math.max(1, zones.length), n = Math.max(1, series.length);
    const bw = Math.max(6, Math.min(28, (gw - 16) / n - 2)), gap = 2;
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.label || "Frame rate per zone"});
    for (const t of ticks) {
      svg.append(s("line", {x1: L, x2: W - R, y1: y(t), y2: y(t), stroke: RB.GRID, "stroke-width": 1}),
                 s("text", {x: L - 8, y: y(t) + 4, "text-anchor": "end"}, label(t)));
    }
    svg.append(s("text", {x: L - 8, y: 12, "text-anchor": "end"}, opts.unit || "fps"));
    zones.forEach((zone, i) => {
      const cx = L + gw * i + gw / 2, x0 = cx - (n * bw + (n - 1) * gap) / 2;
      series.forEach((sr, j) => {
        const v = sr.values[i];
        const bx = x0 + j * (bw + gap);
        if (RB.num(v)) {
          svg.append(s("path", {d: barV(bx, y(v), bw, y(0) - y(v)), fill: sr.hollow ? "none" : sr.color,
                                stroke: sr.hollow ? sr.color : null, "stroke-width": sr.hollow ? 1.5 : null,
                                "stroke-dasharray": sr.hollow ? "3 2" : null}));
        }
        svg.append(hit({x: bx - 1, y: T, width: bw + 2, height: H - T - B},
          (sr.tips && sr.tips[i]) || [`${sr.name}, zone ${zone.zone} ${zone.name || ""}`, `${RB.fmt(v, 2)} fps`]));
      });
      svg.append(s("text", {x: cx, y: H - B + 18, "text-anchor": "middle"}, `${zone.zone} ${zone.name || ""}`));
    });
    return svg;
  };

  // ------------------------------------------------------------------ frame times of one zone (rbench-frames-1)

  charts.lines = (frames, color, opts = {}) => {
    const mean = frames.mean_ms || [], peak = frames.max_ms || [];
    const n = Math.max(mean.length, 1), W = 1190, H = 290, L = 44, R = 12, T = 26, B = 34;
    const finite = arr => arr.filter(RB.num).map(Number);
    const top = Math.max(1, ...finite(mean)), worst = Math.max(1, ...finite(peak));
    const max = Math.min(100, Math.ceil(Math.max(top * 1.5, Math.min(worst, 100)) / 10) * 10);
    const duration = Number(frames.duration_s) || n;
    const x = i => L + (W - L - R) * (i + 0.5) / n;
    const y = v => T + (H - T - B) * (1 - Math.min(Math.max(v, 0), max) / max);
    const dt = duration / n;
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.label || `Frame times in zone ${frames.zone}`});
    for (let t = 0; t <= max; t += max > 60 ? 20 : 10) {
      svg.append(s("line", {x1: L, x2: W - R, y1: y(t), y2: y(t), stroke: RB.GRID, "stroke-width": 1}),
                 s("text", {x: L - 8, y: y(t) + 4, "text-anchor": "end"}, t));
    }
    svg.append(s("text", {x: L - 8, y: 12, "text-anchor": "end"}, "ms"));
    const tickStep = axis(duration, 8).step;
    for (let sec = 0; sec <= duration + 1e-9; sec += tickStep) {
      svg.append(s("text", {x: L + (W - L - R) * sec / duration, y: H - 10, "text-anchor": "middle"}, `${label(sec)} s`));
    }
    // A step without a frame is skipped (the next frame's time carries the gap).
    const path = arr => {
      let d = "";
      arr.forEach((v, i) => {
        if (!RB.num(v)) return;
        d += `${d ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      });
      return d || "M0,0";
    };
    svg.append(s("path", {d: path(peak), fill: "none", stroke: color, "stroke-width": 2, "stroke-dasharray": "5 4", "stroke-opacity": 0.75}),
               s("path", {d: path(mean), fill: "none", stroke: color, "stroke-width": 2}));
    peak.forEach((v, i) => {
      if (RB.num(v) && v > max) svg.append(s("path", {d: `M${x(i) - 5},${T + 1}L${x(i) + 5},${T + 1}L${x(i)},${T + 9}Z`, fill: RB.STATUS_COLORS.crit}));
    });
    const cross = s("line", {y1: T, y2: H - B, stroke: "#7f8798", "stroke-width": 1, visibility: "hidden"});
    const d1 = s("circle", {r: 4, fill: color, stroke: RB.SURFACE, "stroke-width": 2, visibility: "hidden"});
    const d2 = s("circle", {r: 4, fill: color, stroke: RB.SURFACE, "stroke-width": 2, visibility: "hidden"});
    svg.append(cross, d1, d2);
    const area = s("rect", {class: "hit", x: L, y: T, width: W - L - R, height: H - T - B, tabindex: 0,
                            "aria-label": "Frame-time chart: use the Table view for every figure"});
    let focusIndex = 0;
    const show = (i, ev) => {
      i = Math.max(0, Math.min(n - 1, i));
      focusIndex = i;
      for (const [el, v] of [[d1, mean[i]], [d2, peak[i]]]) {
        if (RB.num(v)) { el.setAttribute("cx", x(i)); el.setAttribute("cy", y(v)); el.setAttribute("visibility", "visible"); }
        else el.setAttribute("visibility", "hidden");
      }
      cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
      RB.showTip(ev, [`${RB.fmt(i * dt, 1)}-${RB.fmt((i + 1) * dt, 1)} s of zone ${frames.zone}`, `mean ${RB.fmt(mean[i], 1)} ms`,
                      `worst ${RB.fmt(peak[i], 1)} ms` + (RB.num(peak[i]) && peak[i] > max ? " (off scale)" : "")]);
    };
    const hide = () => { RB.hideTip(); for (const el of [cross, d1, d2]) el.setAttribute("visibility", "hidden"); };
    area.addEventListener("mousemove", ev => {
      const r = svg.getBoundingClientRect(), px = (ev.clientX - r.left) * W / r.width;
      show(Math.round((px - L) / ((W - L - R) / n) - 0.5), ev);
    });
    area.addEventListener("mouseleave", hide);
    area.addEventListener("focus", ev => show(focusIndex, ev));
    area.addEventListener("blur", hide);
    area.addEventListener("keydown", ev => {
      if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") { ev.preventDefault(); show(focusIndex + (ev.key === "ArrowRight" ? 1 : -1), ev); }
    });
    svg.append(area);
    return svg;
  };
  charts.linesTable = frames => {
    const n = (frames.mean_ms || []).length, dt = (Number(frames.duration_s) || n) / Math.max(n, 1);
    return charts.table(["Seconds", {text: "Mean (ms)", num: true}, {text: "Worst (ms)", num: true}, {text: "Best (ms)", num: true}],
      (frames.mean_ms || []).map((v, i) => [`${RB.fmt(i * dt, 1)}-${RB.fmt((i + 1) * dt, 1)}`, {text: RB.fmt(v, 1), num: true},
        {text: RB.fmt((frames.max_ms || [])[i], 1), num: true}, {text: RB.fmt((frames.min_ms || [])[i], 1), num: true}]));
  };

  // ------------------------------------------------------------------ histogram (rbench-histogram-1)

  charts.histogram = (hist, color) => {
    const counts = hist.counts || [], n = Math.max(counts.length, 1), bin = Number(hist.bin_ms) || 1;
    const W = 700, H = 240, L = 52, R = 10, T = 10, B = 34;
    const {max, ticks} = axis(Math.max(1, ...counts), 5);
    const bw = (W - L - R) / n, y = v => T + (H - T - B) * (1 - v / max);
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Frame-time histogram"});
    for (const t of ticks) {
      svg.append(s("line", {x1: L, x2: W - R, y1: y(t), y2: y(t), stroke: RB.GRID, "stroke-width": 1}),
                 s("text", {x: L - 8, y: y(t) + 4, "text-anchor": "end"}, label(t)));
    }
    const binText = i => i < n - 1 ? `${label(i * bin)}-${label((i + 1) * bin)} ms` : `${label(i * bin)} ms or longer`;
    counts.forEach((v, i) => {
      const bx = L + i * bw + 1;
      if (v > 0) svg.append(s("path", {d: barV(bx, y(v), Math.max(bw - 2, 1), y(0) - y(v), 2), fill: color}));
      if (v > 0) svg.append(hit({x: L + i * bw, y: T, width: bw, height: H - T - B},
                                [binText(i), RB.plural(v, "frame")]));
    });
    const every = axis((n - 1) * bin, 8).step;
    for (let ms = 0; ms <= (n - 1) * bin + 1e-9; ms += every) {
      svg.append(s("text", {x: L + (ms / bin) * bw, y: H - 12, "text-anchor": "middle"}, label(ms) + (Math.abs(ms - (n - 1) * bin) < 1e-9 ? "+ ms" : "")));
    }
    return svg;
  };
  charts.histogramTable = hist => {
    const counts = hist.counts || [], n = counts.length, bin = Number(hist.bin_ms) || 1;
    return charts.table(["Frame time", {text: "Frames", num: true}], counts.map((v, i) => v ? [
      i < n - 1 ? `${label(i * bin)}-${label((i + 1) * bin)} ms` : `${label(i * bin)} ms or longer`, {text: String(v), num: true}] : null).filter(Boolean));
  };

  // ------------------------------------------------------------------ repeat spread (one dot per run)

  // groups: [{name, color, points: [{value, hollow, tip: [lines]}]}]
  charts.dots = (groups, opts = {}) => {
    const W = opts.width || 570, rowH = 56, L = 130, R = 40, T = 8;
    const H = T + groups.length * rowH + 30;
    const values = groups.flatMap(g => g.points.map(p => p.value)).filter(RB.num).map(Number);
    let lo = values.length ? Math.min(...values) : 0, hi = values.length ? Math.max(...values) : 1;
    const pad = Math.max((hi - lo) * 0.15, hi * 0.02, 0.5);
    lo = Math.max(0, lo - pad); hi = hi + pad;
    const step = axis(hi - lo, 5).step;
    lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
    const x = v => L + (W - L - R) * (v - lo) / (hi - lo);
    const svg = s("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.label || "Repeat spread per runner build"});
    for (let t = lo; t <= hi + step / 2; t += step) {
      svg.append(s("line", {x1: x(t), x2: x(t), y1: T, y2: H - 26, stroke: RB.GRID, "stroke-width": 1}),
                 s("text", {x: x(t), y: H - 8, "text-anchor": "middle"}, label(Number(t.toFixed(6)))));
    }
    svg.append(s("text", {x: W, y: H - 8, "text-anchor": "end"}, opts.unit || "fps"));
    groups.forEach((g, i) => {
      const cy = T + i * rowH + rowH / 2;
      const name = String(g.name || "");
      svg.append(s("text", {x: 0, y: cy + 4, class: "val"}, name.length > 18 ? name.slice(0, 17) + "..." : name));
      const pts = g.points.filter(p => RB.num(p.value));
      pts.forEach((p, j) => {
        const dy = (j - (pts.length - 1) / 2) * Math.min(10, 36 / Math.max(1, pts.length - 1));
        svg.append(s("circle", {cx: x(p.value), cy: cy + dy, r: 6.5, fill: p.hollow ? RB.SURFACE : g.color,
                                stroke: p.hollow ? g.color : RB.SURFACE, "stroke-width": 2}));
        const target = s("circle", {class: "hit", cx: x(p.value), cy: cy + dy, r: 12, tabindex: 0, role: "img",
                                    "aria-label": (p.tip || []).join(", ")});
        target.addEventListener("mousemove", ev => RB.showTip(ev, p.tip || []));
        target.addEventListener("mouseleave", RB.hideTip);
        target.addEventListener("focus", ev => RB.showTip(ev, p.tip || []));
        target.addEventListener("blur", RB.hideTip);
        svg.append(target);
      });
      if (!pts.length) svg.append(s("text", {x: L, y: cy + 4}, "no figure"));
    });
    return svg;
  };
})();
