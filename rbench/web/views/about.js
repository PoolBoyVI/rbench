// SPDX-License-Identifier: GPL-3.0-or-later
// Copyright (C) 2026 The rbench contributors
// About (design 6): version, licence, where the source is, the third-party components of this installation, and
// the diagnostics to copy (sanitized by the engine).
"use strict";
(function () {
  const RB = window.RB;
  const {h} = RB;

  RB.views.about = async ctx => {
    const about = await RB.api.get("/api/about");
    if (!ctx.alive) return;
    const docs = about.documents || {};
    const build = about.build || {};
    const open = (doc, label, available) => RB.action(label, async () => {
      await RB.api.post("/api/about/open", {doc});
    }, doc === "source" ? "ghost" : "", available ? null : {disabled: true, title: "not part of this build"});
    ctx.set(
      h("div", {class: "head"}, h("div", null, h("h1", null, "About rbench"), h("div", {class: "sub"}, [`Version ${about.version}`,
        build.commit ? `build ${String(build.commit).slice(0, 10)}` : null,
        build.release === false ? "test build, not a release" : null].filter(Boolean).join(", ")))),
      h("div", {class: "grid g2"},
        h("section", {class: "card"}, h("h3", null, "Licence"),
          h("p", null, "Copyright (C) 2026 The rbench contributors."),
          h("p", {class: "sub"}, "rbench is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version. It is distributed WITHOUT ANY WARRANTY. The complete source code of this version, including its build files, is on the release page next to the installer."),
          about.warranty ? h("p", {class: "note"}, about.warranty) : null,
          h("div", {class: "row mt10"}, open("licence", "Show licence", docs.licence), open("notices", "Third-party notices", docs.notices),
            open("source", "Source code", !!about.source_url),
            RB.action("Copy diagnostics", async () => {
              const data = await RB.api.get("/api/diagnostics");
              await RB.copy(data.text || "", "Diagnostics copied (no paths or names)");
            }, "ghost")),
          about.source_url ? h("p", {class: "small mt8"}, "Source: ", RB.githubLink(about.source_url)) : null),
        h("section", {class: "card"}, h("h3", null, "Not included"),
          h("p", {class: "sub"}, "rbench ships no game files and is not affiliated with the game's publisher or the runners' authors. Runtimes, the VISE fallback and runners are downloaded or built only when you ask for them."),
          h("h3", {class: "mt12"}, "Hook pack source"),
          h("p", {class: "sub"}, "The hook pack's complete source (ScriptHook VI core, its libraries and the flight plugin) is in hook-pack-1-source.zip next to the installer."))),
      h("section", {class: "card mt16"}, h("h3", null, "Third-party components in this installation"),
        h("div", {class: "table-wrap"}, h("table", null, h("thead", null, h("tr", null, h("th", null, "Component"), h("th", null, "Version"), h("th", null, "Licence"), h("th", null, "Source"))),
          h("tbody", null, (about.components || []).map(c => h("tr", null, h("td", null, c.component), c.version ? h("td", {class: "mono"}, c.version) : h("td", {class: "muted small"}, "not pinned in this build"),
            h("td", null, c.licence || "-"), h("td", {class: "sub"}, c.source ? (String(c.source).startsWith("https://github.com/") ? RB.githubLink(c.source) : String(c.source)) : "-")))))),
        about.pins ? null : h("p", {class: "note mt8"}, "This is a development build: the component versions are pinned in the release build.")));
  };
})();
