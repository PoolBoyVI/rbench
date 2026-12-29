// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// The screenshots of a run's warm lap (rbench/shots.py): the gallery on the run page with a viewer, and on the Compare
// page two runs' pictures of the same place on top of each other, with a line to slide between them.
"use strict";
(function () {
  const RB = window.RB;
  const {h, fill, slot} = RB;
  const shots = RB.shots = {};

  const spotOf = shot => `${shot.zone}-${shot.at}`;
  const light = shot => typeof shot.hour !== "number" ? "" : shot.hour >= 6 && shot.hour < 20 ? "day, " : "night, ";
  const spotName = shot => `Zone ${shot.zone} ${shot.name || ""}, ${light(shot)}${shot.at} %`;
  const bySpot = (a, b) => a.zone - b.zone || a.at - b.at;
  const url = (run, file) => RB.api.src(`/api/runs/${RB.enc(run)}/screenshots/${RB.enc(file)}`);
  const picture = (run, shot, small, who) => h("img", {src: url(run, small ? shot.small : shot.file), draggable: "false",
    alt: `${who ? who + ": " : ""}${spotName(shot)} of the flight`, loading: small ? "lazy" : null});

  // How two pictures of one place lie on each other: {width, height} of the part to show, in the first one's pixels,
  // and for each picture the box [left, top, width, height] of its whole file in there. The black bars a runner draws
  // around its picture are left out (shot.picture, where they were measured). Pictures as wide or as high as each other
  // keep their scale, others are scaled to fit; the middles meet, and only what both have is shown. Never stretched.
  function layout(a, b) {
    const inside = s => s.picture || [0, 0, s.width, s.height];
    const [ax, ay, aw, ah] = inside(a), [bx, by, bw, bh] = inside(b);
    const near = (x, y) => Math.abs(x - y) <= 0.01 * Math.max(x, y);
    const scale = near(aw / ah, bw / bh) ? aw / bw : near(aw, bw) || near(ah, bh) ? 1 : Math.min(aw / bw, ah / bh);
    const width = Math.min(aw, bw * scale), height = Math.min(ah, bh * scale);
    return {width, height, same: near(aw / ah, bw / bh),
      boxes: [[(width - aw) / 2 - ax, (height - ah) / 2 - ay, a.width, a.height],
              [(width - bw * scale) / 2 - bx * scale, (height - bh * scale) / 2 - by * scale, b.width * scale, b.height * scale]]};
  }

  function lay(img, box, area) {
    img.style.left = `${box[0] / area.width * 100}%`;
    img.style.top = `${box[1] / area.height * 100}%`;
    img.style.width = `${box[2] / area.width * 100}%`;
    img.style.height = `${box[3] / area.height * 100}%`;
    return img;
  }

  // ------------------------------------------------------------------ one run

  function viewer(run, list, start) {
    let at = start;
    const stage = h("div", {class: "shot-stage"}), title = h("h1");
    const show = step => {
      at = (at + step + list.length) % list.length;
      title.textContent = spotName(list[at]);
      stage.replaceChildren(picture(run, list[at], false));
    };
    const box = h("div", {onkeydown: ev => { if (ev.key === "ArrowRight") show(1); if (ev.key === "ArrowLeft") show(-1); }},
      h("div", {class: "card-h"}, title, h("div", {class: "row"}, RB.button("Previous", () => show(-1), "ghost"),
        RB.button("Next", () => show(1), "ghost"), RB.button("Close", RB.closeModal, "primary"))), stage);
    show(0);
    RB.modal(box, {label: "Screenshot", wide: true});
  }

  // The card of the run page; null for a run that was not asked for screenshots.
  shots.runCard = (run, block) => {
    if (!block) return null;
    const list = (block.taken || []).slice().sort(bySpot);
    const missed = block.missed || [];
    const reasons = [...new Set(missed.map(m => m.reason))].join("; ");
    return h("section", {class: "card mt16"}, h("div", {class: "card-h"}, h("h2", null, "Screenshots"),
        h("span", {class: "sub small"}, "from the warm lap, which is not measured; the figure says how far into the flight")),
      list.length ? h("div", {class: "shots"}, list.map((shot, i) => h("button", {type: "button", class: "shot",
        onclick: () => viewer(run, list, i)}, picture(run, shot, true), h("span", {class: "small muted"}, spotName(shot)))))
        : h("p", {class: "sub"}, "This run has no screenshot."),
      missed.length ? h("div", {class: "mt8"}, RB.statusLine("info", `${missed.length} could not be taken`, reasons + ".")) : null);
  };

  // ------------------------------------------------------------------ two runs

  // What was chosen on the Compare page; it survives a change of the compared runs as long as the runs are there.
  const chosen = {left: null, right: null, spot: null, full: false};

  // The card of the Compare page; null when none of the compared runs has screenshots.
  shots.compareCard = data => {
    const runs = (data.runs || []).filter(r => (r.screenshots || []).length);
    if (!runs.length) return null;
    const nameOf = r => `${RB.nameOf(r.runner)} ${r.build_label || ""}`.trim();
    const label = r => `${nameOf(r)}, ${RB.stamp(r.id)}${r.used === false ? ", left out" : ""}`;
    const byId = new Map(runs.map(r => [r.id, r]));
    // By itself: the newest run of the two best builds, or two runs of the only build there is. A run that is left out
    // of the comparison comes last: a flight that broke off has no picture of the places behind that.
    const newest = runs.slice().sort((a, b) => (a.used === false) - (b.used === false) || (a.id < b.id ? 1 : -1));
    const order = (data.ranking || []).map(b => `${b.runner}|${b.build}`);
    const place = r => { const i = order.indexOf(`${r.runner}|${r.build}`); return i < 0 ? 99 : i; };
    const firsts = newest.filter((r, i) => newest.findIndex(x => x.runner === r.runner && x.build === r.build) === i)
      .sort((a, b) => place(a) - place(b));
    if (!byId.has(chosen.left)) chosen.left = firsts[0].id;
    if (!byId.has(chosen.right) || chosen.right === chosen.left) {
      const other = firsts.concat(newest).find(r => r.id !== chosen.left);
      chosen.right = other ? other.id : null;
    }
    const box = slot();
    let split = 50;
    const draw = () => {
      const left = byId.get(chosen.left), right = byId.get(chosen.right);
      const spots = new Map();
      for (const r of [left, right]) for (const shot of (r && r.screenshots) || []) spots.set(spotOf(shot), shot);
      const list = [...spots.values()].sort(bySpot);
      if (!spots.has(chosen.spot)) chosen.spot = spotOf(list[0]);
      const of = r => r && r.screenshots.find(shot => spotOf(shot) === chosen.spot);
      const a = of(left), b = of(right);
      const area = layout(a || b, b || a);
      const pair = h("div", {class: "shot-pair"});
      pair.style.aspectRatio = `${area.width} / ${area.height}`;
      // Full size: one pixel of the picture on one of the screen, whatever Windows' scaling is.
      if (chosen.full) pair.style.width = `${area.width / (window.devicePixelRatio || 1)}px`;
      const line = h("div", {class: "shot-line", "aria-hidden": "true"});
      let over = null;
      pair.append(lay(picture(a ? left.id : right.id, a || b, false, nameOf(a ? left : right)), area.boxes[0], area));
      const slider = h("input", {type: "range", min: "0", max: "100", step: "0.5", value: String(split),
        "aria-label": "Slide between the left and the right picture"});
      const setSplit = value => {
        split = Math.min(100, Math.max(0, value));
        slider.value = String(split);
        if (over) over.style.clipPath = `inset(0 0 0 ${split}%)`;
        line.style.left = `${split}%`;
      };
      if (a && b) {
        over = h("div", {class: "over"}, lay(picture(right.id, b, false, nameOf(right)), area.boxes[1], area));
        pair.append(over, line);
        const drag = ev => { const r = pair.getBoundingClientRect(); setSplit((ev.clientX - r.left) / r.width * 100); };
        pair.addEventListener("pointerdown", ev => { pair.setPointerCapture(ev.pointerId); drag(ev); });
        pair.addEventListener("pointermove", ev => { if (pair.hasPointerCapture(ev.pointerId)) drag(ev); });
        slider.addEventListener("input", () => setSplit(Number(slider.value)));
        setSplit(split);
      }
      const move = step => {
        const i = list.findIndex(shot => spotOf(shot) === chosen.spot);
        chosen.spot = spotOf(list[(i + step + list.length) % list.length]);
        draw();
      };
      const options = runs.map(r => [r.id, label(r), RB.utc(r.id)]);
      fill(box,
        h("div", {class: "row"},
          RB.select("Place", list.map(shot => [spotOf(shot), spotName(shot)]), chosen.spot, value => { chosen.spot = value; draw(); }),
          RB.button("Previous", () => move(-1), "ghost small"), RB.button("Next", () => move(1), "ghost small"),
          RB.seg("Size", [["fit", "Fit"], ["full", "Full size"]], chosen.full ? "full" : "fit", value => { chosen.full = value === "full"; draw(); })),
        h("div", {class: "shot-heads mt12"},
          runs.length > 1 ? RB.select("Left picture", options, chosen.left, value => {
            if (value === chosen.right) chosen.right = chosen.left;
            chosen.left = value; draw(); }) : h("span", {class: "sub"}, label(left)),
          right ? RB.select("Right picture", options, chosen.right, value => {
            if (value === chosen.left) chosen.left = chosen.right;
            chosen.right = value; draw(); }) : null),
        h("div", {class: "shot-stage mt8" + (chosen.full ? " full" : "")}, pair),
        a && b && !area.same && a.picture && b.picture ? h("p", {class: "note mt8"}, "The two runners show pictures of different shapes. Only the part that both have is shown.") : null,
        a && b ? h("div", {class: "mt8"}, slider)
          : h("p", {class: "note mt8"}, right ? `Only ${label(a ? left : right)} has a picture of this place.`
            : "Only one of the compared runs has screenshots. Fly another one with them to see both here."));
    };
    draw();
    return h("section", {class: "card mt16"}, h("div", {class: "card-h"}, h("h2", null, "Screenshots"),
      h("span", {class: "sub small"}, "the same place in two runs, from the warm lap; drag the line to compare")), box);
  };
})();
