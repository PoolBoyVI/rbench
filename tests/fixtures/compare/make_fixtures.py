# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Writes the synthetic comparison fixtures beside this file (design 7.3.8, WP-R acceptance 1, 2 and 4).

Every value is constructed: run ids, builds, hashes (short hex, never a real file's), the graphics card and every
figure. Each set is a folder of run folders with run.json (rbench-run-2), results.json and checks.json, the three
files report.compare_data reads. tests/test_report.py checks that the committed folders equal what this writes.

    python -I tests/fixtures/compare/make_fixtures.py [target folder]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FRAME_SOURCE = "PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents"
ROUTE = {"name": "virage-reference", "sha256": "0123456789abcdef", "fingerprint": "a1b2c3d4e5f60718"}
SAVE = "5a7e00000001"
OWN_SAVE = "5a7e00000002"
SCREEN = {"lid": "open", "console_display": "on", "monitor_power": "on",
          "monitors": [{"technology": "internal", "internal": True, "name": None, "width": 1920, "height": 1080,
                        "refresh_hz": 60.0}],
          "shown": True, "shown_reason": "the lid is open and the display is on", "reasons": {}, "source": "windows",
          "utc": "2026-11-02T09:00:00Z"}
BUILDS = {
    "alder": {"runner": "alder", "display_name": "alder", "profile": "alder", "prefix": "LARP", "version": "v1.0.0",
              "key": "rel-v1.0.0-0a0a0a0a", "label": "v1.0.0 (release, exe 0a0a0a0a)", "exe": "0a0a0a0a0a0a"},
    "birch": {"runner": "birch", "display_name": "Birch", "profile": "birch", "prefix": "BIRCH", "version": "v2.0.0",
              "key": "rel-v2.0.0-0b0b0b0b", "label": "v2.0.0 (release, exe 0b0b0b0b)", "exe": "0b0b0b0b0b0b"},
    "spruce": {"runner": "spruce", "display_name": "spruce", "profile": "spruce", "prefix": "SPRUCE",
               "version": "v3.0.0", "key": "rel-v3.0.0-0c0c0c0c", "label": "v3.0.0 (release, exe 0c0c0c0c)",
               "exe": "0c0c0c0c0c0c"},
}
ZONE_NAMES = {1: "island-road", 2: "downtown"}


def run_record(run_id, build, preset="a", save=SAVE, kelvaroq=False, repeat=None, created=None, warm=True,
               parity=False):
    """run.json of a synthetic rbench-run-2 run. parity: a library run of a Kelvaroq parity job, which flies the
    snapshot of Kelvaroq's bundled save (save kind kelvaroq-bundled); every other library run flies the player's
    own benchmark save (kind own)."""
    record = {
        "schema": "rbench-run-2", "tool_version": "0.1.0", "id": run_id,
        "created_utc": created or "%s-%s-%sT%s:%s:%sZ" % (run_id[:4], run_id[4:6], run_id[6:8], run_id[9:11],
                                                           run_id[11:13], run_id[13:15]),
        "label": "synthetic", "preset": {"name": preset, "sha256": "pr%s" % preset},
        "route": dict(ROUTE, zones=[1, 2], warm_lap=warm), "provider": "shvi", "input": "keys",
        "passes": [{"pass": index + 1, "zone": zone, "name": ZONE_NAMES[zone], "seconds": 60, "measured": True}
                   for index, zone in enumerate((1, 2))],
        "env": {}, "vendor": {},
        "machine": {"gpu": "Example GPU", "gpu_vendor": "nvidia", "driver": "100.00", "display": "3840x2160@60",
                    "on_battery": False, "power_plan": "Balanced", "quiet": True},
        "display_state": {"start": SCREEN, "end": SCREEN},
        "profile_container": {"in_place": True, "versions": ["v8"], "sha256": "c0c0c0c0c0c0"},
        "status": "complete", "failure": None, "flags": [],
        "job": {"id": "J20261102T090000Z", "index": 1, "of": 1, "repeat": repeat, "parity": None},
        "capture": {"backend": "fake", "tool": "PresentMon 2.6.1"},
    }
    if kelvaroq:
        record["runner"] = {"name": "kelvaroq", "exe_name": "kelvaroq-engine.exe", "version": "0.3.9",
                            "source_commit": "0a1b2c3d4e5f", "kelvaroq": {"pure": True}}
        record["build"] = {"key": None, "kind": "kelvaroq", "label": "Kelvaroq"}
        record["hook_pack"] = {"kelvaroq_own": True}
        record["save"] = {"kind": "kelvaroq-bundled", "sha256": save, "snapshot": None}
        record["provider"] = record["input"] = "kelvaroq"
        record["flags"] = ["kelvaroq_warm_by_separate_game"]
        record["route"]["warm_lap"] = False
    else:
        item = BUILDS[build]
        record["runner"] = {"name": item["runner"], "display_name": item["display_name"], "profile": item["profile"],
                            "prefix": item["prefix"], "generic": False, "exe_name": item["runner"] + ".exe",
                            "integrity": "medium", "rights_setting": "standard", "nvprofile": "set",
                            "version": item["version"], "exe_sha256": item["exe"]}
        record["build"] = {"key": item["key"], "kind": "release", "label": item["label"], "exe_sha256": item["exe"]}
        record["hook_pack"] = {"version": 1, "provider": "shvi", "kelvaroq_own": False, "hook_sha256": "d0d0d0d0",
                               "plugin_sha256": "e0e0e0e0"}
        record["save"] = {"kind": "kelvaroq-bundled" if parity and save == SAVE else "own", "sha256": save,
                          "snapshot": "S1"}
    return record


def results_record(run_id, zones, p50_zones, mean=None, p50=None):
    """results.json: two zones; mean of zones is their mean unless given; p50 of all frames."""
    entries = []
    for index, (fps, zone_p50) in enumerate(zip(zones, p50_zones)):
        entries.append({"pass": index + 1, "zone": index + 1, "name": ZONE_NAMES[index + 1], "window_s": 60.0,
                        "samples": int(fps * 60), "fps_mean": fps, "frametime_p50_ms": zone_p50,
                        "low_1pct_fps": round(fps * 0.7, 3),
                        "diagnostics": {"present_modes": ["Hardware: Independent Flip"]}})
    mean = mean if mean is not None else round(sum(zones) / len(zones), 6)
    return {"schema": "rbench-results-1", "run": run_id, "frame_source": FRAME_SOURCE, "zones": entries,
            "overall": {"fps_mean": round(mean * 0.99, 4), "frametime_p50_ms": p50 if p50 is not None else
                        round(sum(p50_zones) / len(p50_zones), 4), "low_1pct_fps": round(mean * 0.6, 3),
                        "zones": [1, 2]},
            "fps_mean_of_zones": mean, "capture_health": {"ok": True, "problems": [], "warnings": []}}


def checks_record(run_id, failed=(), kelvaroq=False, taa="1"):
    checks = [{"id": "conditions.output_size", "scope": "run", "status": "pass", "expected": "3840x2160",
               "observed": "3840x2160", "evidence": "synthetic"}]
    if kelvaroq:
        checks.append({"id": "title.file_applied", "scope": "run", "status": "unknown", "expected": "",
                       "observed": "", "evidence": "synthetic"})
    else:
        checks.append({"id": "title.settings_file", "scope": "run", "status": "pass", "expected": "",
                       "observed": "", "evidence": "synthetic"})
    for name, scope in failed:
        checks.append({"id": name, "scope": scope, "status": "fail", "expected": "none", "observed": "one",
                       "evidence": "synthetic"})
    return {"schema": "rbench-checks-1", "run": run_id, "checks": checks,
            "verdict": "invalid" if failed else "valid", "title_settings": {"temporal_aa": {"value": taa}}}


def plain(mean, p50, spread=2.0):
    """Two zone figures around a mean of zones (zone 1 faster), with their p50 values."""
    return [round(mean + spread, 4), round(mean - spread, 4)], [round(p50 - 1.0, 4), round(p50 + 1.0, 4)]


# Each set: [(run id, build, figures, options)]; figures = (zone fps, zone p50, mean of zones, overall p50).
SETS = {
    # Acceptance 1: two builds x three repeats, the third alder repeat invalid (and fastest, so it would show).
    "repeats": [
        ("20261102T090000Z-alder-a", "alder", plain(40.0, 24.6) + (None, 24.6), {"repeat": 1}),
        ("20261102T091000Z-alder-a", "alder", plain(40.6, 24.8) + (None, 24.8), {"repeat": 2}),
        ("20261102T092000Z-alder-a", "alder", plain(46.0, 21.0) + (None, 21.0),
         {"repeat": 3, "failed": [("clean.pipelines", "pass:2")]}),
        ("20261102T093000Z-birch-a", "birch", plain(36.0, 27.2) + (None, 27.2), {"repeat": 1}),
        ("20261102T094000Z-birch-a", "birch", plain(36.4, 27.6) + (None, 27.6), {"repeat": 2}),
        ("20261102T095000Z-birch-a", "birch", plain(36.2, 27.4) + (None, 27.4), {"repeat": 3}),
    ],
    # Acceptance 1: alder's repeats spread 5.0 % (39, 40, 41 around 40); the 3.9 % margin is inside that spread.
    "spread": [
        ("20261103T090000Z-alder-a", "alder", plain(39.0, 25.0) + (None, 25.0), {}),
        ("20261103T091000Z-alder-a", "alder", plain(40.0, 25.1) + (None, 25.1), {}),
        ("20261103T092000Z-alder-a", "alder", plain(41.0, 25.2) + (None, 25.2), {}),
        ("20261103T093000Z-birch-a", "birch", plain(38.4, 26.3) + (None, 26.3), {}),
        ("20261103T094000Z-birch-a", "birch", plain(38.5, 26.4) + (None, 26.4), {}),
        ("20261103T095000Z-birch-a", "birch", plain(38.6, 26.5) + (None, 26.5), {}),
    ],
    # Acceptance 1: one valid run per build gives the figures of the example in design 7.3.8 (made-up numbers
    # that round to it): mean of zones 39.23 and 31.53 (+24.4 %), median frame time 25.38 and 31.79 ms (25.3 %
    # longer), zone 1 at +29.0 %, Birch 19.6 % behind.
    "single": [
        ("20261104T090000Z-alder-a", "alder", ([42.57, 35.892], [23.5, 27.9], 39.231, 25.381), {}),
        ("20261104T091000Z-birch-a", "birch", ([33.0, 29.94], [30.3, 33.3], 31.47, 31.8),
         {"failed": [("clean.dropped_draws", "pass:1"), ("clean.pipelines", "pass:1")]}),
        ("20261104T092000Z-birch-a", "birch", ([33.0, 30.16], [30.3, 33.3], 31.58, 31.8),
         {"failed": [("clean.pipelines", "pass:2")]}),
        ("20261104T093000Z-birch-a", "birch", ([33.0, 30.054], [30.3, 33.3], 31.527, 31.794), {}),
        ("20261104T094000Z-spruce-a", "spruce", ([31.0, 24.62], [32.2, 38.7], 27.81, 35.02),
         {"failed": [("clean.pipelines", "pass:1"), ("clean.pipelines", "pass:2")]}),
    ],
    # Acceptance 2: Kelvaroq beside two hook-pack builds, all with the same save and preset a-taa1; and two Kelvaroq
    # runs that are not on equal terms: its own save, and preset a.
    "kelvaroq": [
        ("20261105T090000Z-alder-a-taa1", "alder", plain(40.0, 25.0) + (None, 25.0), {"preset": "a-taa1"}),
        ("20261105T091000Z-birch-a-taa1", "birch", plain(36.0, 27.8) + (None, 27.8), {"preset": "a-taa1"}),
        ("20261105T092000Z-kelvaroq-a-taa1", "kelvaroq", plain(34.0, 29.4) + (None, 29.4),
         {"preset": "a-taa1", "kelvaroq": True}),
        ("20261105T093000Z-kelvaroq-a-taa1", "kelvaroq", plain(34.2, 29.3) + (None, 29.3),
         {"preset": "a-taa1", "kelvaroq": True, "save": OWN_SAVE}),
        ("20261105T094000Z-kelvaroq-a", "kelvaroq", plain(34.1, 29.2) + (None, 29.2),
         {"preset": "a", "kelvaroq": True}),
    ],
}


def write_json(path, value):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, indent=1, sort_keys=True)
        handle.write("\n")


def write(target=HERE):
    """Write every set below target; returns {set: [run folder]}."""
    written = {}
    for name, runs in SETS.items():
        for run_id, build, (zones, p50_zones, mean, p50), options in runs:
            folder = os.path.join(target, name, run_id)
            os.makedirs(folder, exist_ok=True)
            kelvaroq = options.get("kelvaroq", False)
            write_json(os.path.join(folder, "run.json"),
                       run_record(run_id, build, options.get("preset", "a"), options.get("save", SAVE), kelvaroq,
                                  options.get("repeat"), parity=name == "kelvaroq"))
            write_json(os.path.join(folder, "results.json"), results_record(run_id, zones, p50_zones, mean, p50))
            write_json(os.path.join(folder, "checks.json"),
                       checks_record(run_id, options.get("failed", ()), kelvaroq))
            written.setdefault(name, []).append(folder)
    return written


if __name__ == "__main__":
    write(sys.argv[1] if len(sys.argv) > 1 else HERE)
