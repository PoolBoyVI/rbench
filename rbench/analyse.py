# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Turn a finished run folder into results.json: the capture cut into the flight's zones, with Hawthorn's figures.

analyse_run never raises on a missing or damaged input. Whatever is wrong is
written into the result: a reason for every pass without figures, and a
capture_health record that names each defect of the capture.
"""
import bisect
import csv
import json
import os

from rbench import display, fileio, frames, scenario, stats

SCHEMA = "rbench-results-1"
RESULTS_NAME = "results.json"
FRAME_SOURCE = "PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents"
FRAME_SOURCE_FAKE = "synthetic frames written by FakeCapture in the PresentMon 2.6.1 file format; not a measurement"
FRAME_INTERVAL_MS = 16.667
FRAME_INTERVAL_TOLERANCE_MS = 0.5
DROPPED_SHARE_WARNING = 0.5
# Cross-check of a Hawthorn run: what counts as agreement between PresentMon and the engine's own frame file.
CROSS_MAX_COUNT_DIFFERENCE = 1
CROSS_MAX_FPS_RELATIVE_DIFFERENCE = 0.001
CROSS_MATCH_TOLERANCE_MS = 4.0


def _load_json(path):
    """Return (object or None, problem text or None)."""
    name = os.path.basename(path)
    if not os.path.isfile(path):
        return None, "%s does not exist" % name
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle), None
    except (OSError, ValueError) as error:
        return None, "%s cannot be read: %s" % (name, error)


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _median_rank(values):
    return stats.nearest_rank(sorted(values), 0.5) if values else None


def _empty_figures():
    figures = stats.frame_figures([])
    figures["displayed_fps"] = None
    return figures


# Frame times that fill less than this share of a window are no measurement of it (a capture that lost frames).
FRAMES_COVER_MIN = 0.5


def _zone_entry(window, capture, hz):
    figures = stats.zone_figures(capture["qpc"], window["start_qpc"], window["end_qpc"], hz)
    lo, hi = figures["first_index"], figures["end_index"]
    presents = hi - lo
    frametimes = figures["frametimes_ms"]
    samples = len(frametimes)
    qpc = capture["qpc"]
    in_present = capture["ms_in_present"]
    between = capture["ms_between_presents"]
    others = capture["other_swap_chain_qpc"]
    at_interval = sum(1 for value in frametimes if abs(value - FRAME_INTERVAL_MS) <= FRAME_INTERVAL_TOLERANCE_MS)
    diagnostics = {
        "dropped_share": (sum(capture["dropped"][lo:hi]) / presents) if presents else 0.0,
        "present_modes": sorted(set(capture["present_mode"][lo:hi])),
        "allows_tearing": sorted(set(capture["allows_tearing"][lo:hi])),
        "frame_interval_share": (at_interval / samples) if samples else 0.0,
        "gpu_active_p50_ms": _median_rank(capture["ms_gpu_active"][lo + 1:hi]),
        "in_present_p50_ms": _median_rank(in_present[lo + 1:hi]),
        "cpu_busy_p50_ms": _median_rank([between[i] - in_present[i - 1] for i in range(lo + 1, hi)]),
        "sync_intervals": sorted(set(capture["sync_interval"][lo:hi])),
        "present_flags": sorted(set(capture["present_flags"][lo:hi])),
        "other_swap_chain_presents": (bisect.bisect_right(others, window["end_qpc"])
                                      - bisect.bisect_left(others, window["start_qpc"])),
        "first_present_after_start_ms": ((qpc[lo] - window["start_qpc"]) * 1000.0 / hz) if presents else None,
        "last_present_before_end_ms": ((window["end_qpc"] - qpc[hi - 1]) * 1000.0 / hz) if presents else None,
        # How much of the window the frame times fill: 1.0 for a whole capture, next to 0 when frames are missing.
        "frames_cover_share": (min(1.0, sum(frametimes) / 1000.0 / figures["window_s"])
                               if samples and figures["window_s"] else 0.0),
    }
    entry = {
        "pass": window["pass"], "zone": window["zone"], "name": window["name"],
        "window_qpc": [window["start_qpc"], window["end_qpc"]], "window_s": figures["window_s"],
        "presents": presents,
    }
    for key in stats.FIGURE_KEYS:
        entry[key] = figures[key]
    entry["checkpoints_qpc"] = window["checkpoints_qpc"]
    entry["diagnostics"] = diagnostics
    return entry, figures


def _capture_record_problems(record):
    """Problems of the capture session, from the record the harness stored in run.json."""
    if not record:
        return ["run.json holds no capture record: PresentMon's exit codes and loss counters are not known"]
    if isinstance(record.get("problems"), list):
        return [str(item) for item in record["problems"]]
    problems = []
    if record.get("error"):
        problems.append("the capture was not stopped in order: %s" % record["error"])
    if record.get("aborted"):
        problems.append("the capture was aborted, not stopped in order")
    for key, words in (("capture_exit", "PresentMon"), ("stop_exit", "the stop command")):
        if key not in record or record[key] is None:
            problems.append("how %s ended was not recorded" % words)
        elif record[key] != 0:
            problems.append("%s ended with exit code %s instead of 0" % (words, record[key]))
    for key, words in (("events_lost", "trace events"), ("buffers_lost", "trace buffers"),
                       ("realtime_buffers_lost", "real-time trace buffers")):
        value = record.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            problems.append("the count of lost %s was not read" % words)
        elif value:
            problems.append("%s %s were lost: presents may be missing" % (value, words))
    if record.get("stderr"):
        problems.append("PresentMon wrote messages to stderr: %s" % str(record["stderr"])[:200])
    if record.get("csv_exists") is False:
        problems.append("PresentMon wrote no capture file")
    return problems


def _capture_health(run, capture, windows, zone_entries, hz):
    record = run.get("capture") if isinstance(run.get("capture"), dict) else {}
    file_health = capture["health"]
    problems = list(_capture_record_problems(record))
    for item in file_health["problems"]:
        if item not in problems:
            problems.append(item)
    if not file_health["file_exists"] or record.get("csv_exists") is False:
        # PresentMon writes its file with the first row: with no frame shown on any screen there is none (display.py).
        reason = display.not_shown_explanation(run)
        if reason and "no capture file: %s" % reason not in problems:
            problems.insert(0, "no capture file: %s" % reason)
    warnings = []
    notes = []
    health = {
        "ok": False,
        "rows": file_health["rows"],
        "swap_chains": file_health["swap_chains"],
        "qpc_monotonic": file_health["qpc_monotonic"],
        "ms_between_presents_consistent": file_health["ms_between_presents_consistent"],
        "covers_first_marker": None,
        "covers_last_marker": None,
        "events_lost": record.get("events_lost"),
        "buffers_lost": record.get("buffers_lost"),
        "realtime_buffers_lost": record.get("realtime_buffers_lost"),
        "capture_exit": record.get("capture_exit"),
        "stop_exit": record.get("stop_exit"),
        "stderr": record.get("stderr"),
        "killed": bool(record.get("killed")),
        "aborted": bool(record.get("aborted")),
        "fake": bool(record.get("fake")),
        "csv_exists": file_health["file_exists"],
        "header_ok": file_health["header_ok"],
        "usable": file_health["usable"],
        "rows_total": file_health["rows_total"],
        "short_rows": file_health["short_rows"],
        "bad_rows": file_health["bad_rows"],
        "truncated_last_row": file_health["truncated_last_row"],
        "ms_between_presents_worst_ms": file_health["ms_between_presents_worst_ms"],
        "process_id": file_health["process_id"],
        "process_id_given": file_health["process_id_given"],
        "process_ids": file_health["process_ids"],
        "applications": file_health["applications"],
        "chosen_swap_chain": capture["chosen_swap_chain"],
        "swap_chain_rows": capture["swap_chains"],
        "rows_other_swap_chains": file_health["rows_other_swap_chains"],
        "first_qpc": file_health["first_qpc"],
        "last_qpc": file_health["last_qpc"],
        "span_s": None,
        "first_row_before_first_marker_s": None,
        "last_row_after_last_marker_s": None,
        "problems": problems,
        "warnings": warnings,
        "notes": notes,
    }
    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    if file_health["rows"]:
        health["span_s"] = (file_health["last_qpc"] - file_health["first_qpc"]) / hz
        if not file_health["process_id_given"]:
            text = ("run.json names no process id of the runner: the process with the most rows (%s) was taken"
                    % file_health["process_id"])
            # With one process in the file there is nothing to choose between.
            (warnings if len(file_health["process_ids"]) > 1 else notes).append(text)
        expected = str(runner.get("exe_name") or "").lower()
        seen = [name.lower() for name in file_health["applications"]]
        if expected and seen and seen != [expected]:
            problems.append("the capture's rows are from %s, not from the runner's exe %s"
                            % (", ".join(file_health["applications"]), runner.get("exe_name")))
        if file_health["swap_chains"] > 1:
            # Harmless outside the flight windows (Hawthorn's splash window is one); inside a window it is a problem, below.
            notes.append("the process presented on %d swap chains; the one with the most presents was taken"
                         % file_health["swap_chains"])
    if windows and file_health["rows"]:
        first_marker = min(window["start_qpc"] for window in windows)
        last_marker = max(window["end_qpc"] for window in windows)
        health["covers_first_marker"] = file_health["first_qpc"] < first_marker
        health["covers_last_marker"] = file_health["last_qpc"] > last_marker
        health["first_row_before_first_marker_s"] = (first_marker - file_health["first_qpc"]) / hz
        health["last_row_after_last_marker_s"] = (file_health["last_qpc"] - last_marker) / hz
        if not health["covers_first_marker"]:
            problems.append("the capture's first row is not older than the first flight mark: "
                            "frames at the start of the flight are missing")
        if not health["covers_last_marker"]:
            problems.append("the capture's last row is not newer than the last finish mark: "
                            "frames at the end of the flight are missing")
    for entry in zone_entries:
        label = "zone %s (pass %d)" % (entry["zone"], entry["pass"])
        diagnostics = entry["diagnostics"]
        if diagnostics["other_swap_chain_presents"]:
            problems.append("%s: %d presents of another swap chain of the runner lie inside the window; "
                            "the frame times of this zone may be from the wrong picture"
                            % (label, diagnostics["other_swap_chain_presents"]))
        if entry["samples"] == 0:
            problems.append("%s: the capture has no frame time inside the window" % label)
        elif diagnostics.get("frames_cover_share", 1.0) < FRAMES_COVER_MIN:
            problems.append("%s: the capture's %d frame time(s) fill only %.0f %% of the window, so its figures "
                            "say nothing about the pass" % (label, entry["samples"],
                                                            100.0 * diagnostics["frames_cover_share"]))
        if diagnostics["dropped_share"] > DROPPED_SHARE_WARNING:
            warnings.append("%s: %.0f %% of the presents were flagged as not displayed: "
                            "was the game window covered or minimised?" % (label, 100.0 * diagnostics["dropped_share"]))
        if len(diagnostics["present_modes"]) > 1:
            warnings.append("%s: the way frames reached the screen changed inside the window, as when another "
                            "window or an overlay comes over the game (present modes %s)"
                            % (label, "; ".join(diagnostics["present_modes"])))
    health["ok"] = not problems
    return health


# ---- Hawthorn's own files

def _read_hawthorn_presents(path):
    """Return (rows or None, problem or None, info or None).

    rows are the (qpc, generated) pairs of the swap chain with the most rows, ascending.
    """
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            chains = {}
            for row in reader:
                try:
                    stamp = int(row["qpc_ticks"])
                except (KeyError, TypeError, ValueError):
                    continue
                generated = 0 if (row.get("generated") or "0") == "0" else 1
                chains.setdefault(row.get("swap_chain") or "", []).append((stamp, generated))
    except (OSError, csv.Error) as error:
        return None, "hawthorn/presents.csv cannot be read: %s" % error, None
    if not chains:
        return None, "hawthorn/presents.csv has no row", None
    chosen = max(sorted(chains), key=lambda name: len(chains[name]))
    rows = sorted(chains[chosen])
    return rows, None, {"swap_chain": chosen, "swap_chains": len(chains), "rows": len(rows)}


def _relative(ours, theirs):
    if isinstance(ours, bool) or isinstance(theirs, bool):
        return None
    if not isinstance(ours, (int, float)) or not isinstance(theirs, (int, float)):
        return None
    if theirs == 0:
        return 0.0 if ours == 0 else None
    return (ours - theirs) / theirs


def _figure_comparison(ours, theirs):
    ours = ours or {}
    theirs = theirs or {}
    return {
        "hawthorn": {key: theirs.get(key) for key in stats.FIGURE_KEYS},
        "ours": {key: ours.get(key) for key in stats.FIGURE_KEYS},
        "relative_difference": {key: _relative(ours.get(key), theirs.get(key)) for key in stats.FIGURE_KEYS},
    }


def _hawthorn_own(own, measured_windows, zone_entries, overall, mean_of_zones, engine_presents):
    by_pass = {entry["pass"]: entry for entry in zone_entries}
    their_zones = own.get("zones") if isinstance(own.get("zones"), list) else []
    block = {
        "source": "hawthorn/results.json",
        "launcher": own.get("launcher"),
        "status": own.get("status"),
        "failure": own.get("failure"),
        "frame_source": own.get("frame_source"),
        "zones": [],
        "overall": _figure_comparison(overall, own.get("summary") if isinstance(own.get("summary"), dict) else None),
        "fps_mean_of_zones": {"hawthorn": own.get("fps_mean_of_zones"), "ours": mean_of_zones,
                              "relative_difference": _relative(mean_of_zones, own.get("fps_mean_of_zones"))},
        "notes": [],
    }
    if len(their_zones) != len(measured_windows):
        block["notes"].append("the launcher runner's results hold %d zone(s), the events give %d measured window(s); "
                              "they are paired in order" % (len(their_zones), len(measured_windows)))
    for window, theirs in zip(measured_windows, their_zones):
        item = {"pass": window["pass"], "zone": window["zone"], "name": window["name"]}
        item.update(_figure_comparison(by_pass.get(window["pass"]), theirs if isinstance(theirs, dict) else None))
        block["zones"].append(item)
    if engine_presents is not None:
        block["stats_check"] = _stats_check(own, measured_windows, engine_presents)
    return block


def _stats_check(own, measured_windows, engine_presents):
    """Our statistics applied to Hawthorn's own frame file must give Hawthorn's own figures exactly."""
    check = {"exact": None, "values_compared": 0, "largest_relative_error": None, "differences": [], "note": None}
    if any(generated for _, generated in engine_presents):
        check["note"] = ("the engine's frame file holds generated frames; how the launcher runner treats them was never "
                         "observed, so its figures are not recomputed")
        return check
    stamps = [stamp for stamp, _ in engine_presents]
    their_zones = own.get("zones") if isinstance(own.get("zones"), list) else []
    recomputed = [stats.zone_figures(stamps, window["start_qpc"], window["end_qpc"], window["qpc_hz"])
                  for window in measured_windows]
    worst = 0.0

    def compare(scope, mine, theirs):
        nonlocal worst
        if not isinstance(theirs, dict):
            return
        for key in stats.FIGURE_KEYS:
            if key not in theirs:
                continue
            check["values_compared"] += 1
            if mine.get(key) == theirs[key]:
                continue
            relative = _relative(mine.get(key), theirs[key])
            worst = max(worst, abs(relative) if relative is not None else float("inf"))
            if len(check["differences"]) < 20:
                check["differences"].append({"scope": scope, "figure": key, "ours": mine.get(key), "hawthorn": theirs[key]})

    for window, mine, theirs in zip(measured_windows, recomputed, their_zones):
        compare("zone %s" % window["zone"], mine, theirs)
    if recomputed and len(recomputed) == len(their_zones):
        compare("run", stats.pooled_figures(recomputed), own.get("summary"))
        if "fps_mean_of_zones" in own:
            check["values_compared"] += 1
            mean = stats.mean_of_zones(recomputed)
            if mean != own["fps_mean_of_zones"]:
                relative = _relative(mean, own["fps_mean_of_zones"])
                worst = max(worst, abs(relative) if relative is not None else float("inf"))
                check["differences"].append({"scope": "run", "figure": "fps_mean_of_zones", "ours": mean,
                                             "hawthorn": own["fps_mean_of_zones"]})
    check["exact"] = check["values_compared"] > 0 and not check["differences"]
    check["largest_relative_error"] = worst if worst != float("inf") else None
    if worst == float("inf"):
        check["note"] = "a figure of the launcher runner's results could not be recomputed at all"
    return check


def _match_presents(ours, theirs, hz):
    """Pair two ascending stamp lists one to one in time order, after removing their median offset."""
    if not ours or not theirs:
        return {"offset_ticks": None, "pairs": [], "only_ours": len(ours), "only_theirs": len(theirs)}
    nearest = []
    for stamp in ours:
        position = bisect.bisect_left(theirs, stamp)
        candidates = [theirs[k] for k in (position - 1, position) if 0 <= k < len(theirs)]
        nearest.append(stamp - min(candidates, key=lambda value: abs(value - stamp)))
    nearest.sort()
    offset = nearest[len(nearest) // 2]
    intervals = sorted(b - a for a, b in zip(theirs, theirs[1:]))
    tolerance = CROSS_MATCH_TOLERANCE_MS * hz / 1000.0
    if intervals:
        tolerance = min(tolerance, 0.4 * intervals[len(intervals) // 2])
    pairs = []
    only_ours = only_theirs = 0
    i = j = 0
    while i < len(ours) and j < len(theirs):
        distance = ours[i] - offset - theirs[j]
        if abs(distance) <= tolerance:
            pairs.append((i, j))
            i += 1
            j += 1
        elif distance < 0:
            only_ours += 1
            i += 1
        else:
            only_theirs += 1
            j += 1
    only_ours += len(ours) - i
    only_theirs += len(theirs) - j
    return {"offset_ticks": offset, "pairs": pairs, "only_ours": only_ours, "only_theirs": only_theirs}


def _cross_check(measured_windows, capture, engine_presents, engine_info):
    """PresentMon's presents against the engine's own frame file, inside each measured window."""
    block = {
        "source": "hawthorn/presents.csv",
        "swap_chain": engine_info["swap_chain"],
        "criteria": ("agree when in every window the two present counts differ by at most %d and the mean frame "
                     "rates by at most %.1f %%" % (CROSS_MAX_COUNT_DIFFERENCE, 100.0 * CROSS_MAX_FPS_RELATIVE_DIFFERENCE)),
        "zones": [],
        "generated_presents": 0,
        "agree": None,
        "notes": [],
    }
    if engine_info["swap_chains"] > 1:
        block["notes"].append("the engine's frame file names %d swap chains; the one with the most rows was taken"
                              % engine_info["swap_chains"])
    if not capture["health"]["usable"] or not capture["qpc"]:
        block["notes"].append("no usable PresentMon capture to compare with")
        return block
    ours_all = capture["qpc"]
    their_stamps = [stamp for stamp, _ in engine_presents]
    their_generated = [generated for _, generated in engine_presents]
    agree = bool(measured_windows)
    for window in measured_windows:
        hz = window["qpc_hz"]
        lo, hi = stats.window_bounds(ours_all, window["start_qpc"], window["end_qpc"])
        tlo, thi = stats.window_bounds(their_stamps, window["start_qpc"], window["end_qpc"])
        ours = ours_all[lo:hi]
        theirs = their_stamps[tlo:thi]
        generated = sum(their_generated[tlo:thi])
        block["generated_presents"] += generated
        match = _match_presents(ours, theirs, hz)
        offsets = sorted((ours[i] - theirs[j]) * 1000.0 / hz for i, j in match["pairs"])
        differences = []
        for (i0, j0), (i1, j1) in zip(match["pairs"], match["pairs"][1:]):
            if i1 == i0 + 1 and j1 == j0 + 1:
                differences.append(abs(((ours[i1] - ours[i0]) - (theirs[j1] - theirs[j0])) * 1000.0 / hz))
        differences.sort()
        ours_figures = stats.zone_figures(ours_all, window["start_qpc"], window["end_qpc"], hz)
        their_figures = stats.zone_figures(their_stamps, window["start_qpc"], window["end_qpc"], hz)
        fps_difference = _relative(ours_figures["fps_mean"], their_figures["fps_mean"])
        item = {
            "pass": window["pass"], "zone": window["zone"], "name": window["name"],
            "presentmon_presents": len(ours), "hawthorn_presents": len(theirs),
            "matched": len(match["pairs"]), "only_presentmon": match["only_ours"], "only_hawthorn": match["only_theirs"],
            "stamp_offset_ms": ({"median": offsets[len(offsets) // 2], "min": offsets[0], "max": offsets[-1]}
                                if offsets else None),
            "frametime_difference_ms": ({"median_abs": stats.nearest_rank(differences, 0.5),
                                         "p99_abs": stats.nearest_rank(differences, 0.99),
                                         "max_abs": differences[-1]} if differences else None),
            "fps_mean": {"presentmon": ours_figures["fps_mean"], "hawthorn_presents": their_figures["fps_mean"],
                         "relative_difference": fps_difference},
        }
        item["agree"] = (abs(len(ours) - len(theirs)) <= CROSS_MAX_COUNT_DIFFERENCE
                         and fps_difference is not None
                         and abs(fps_difference) <= CROSS_MAX_FPS_RELATIVE_DIFFERENCE)
        agree = agree and item["agree"]
        block["zones"].append(item)
    if block["generated_presents"]:
        block["notes"].append("%d presents of the engine's file are generated frames: PresentMon counts them as "
                              "frames, the launcher runner's own frame times leave them out" % block["generated_presents"])
    block["agree"] = agree
    return block


# ---- the run

def _analyse(run_dir):
    problems = []
    run, problem = _load_json(os.path.join(run_dir, "run.json"))
    if problem:
        problems.append(problem)
    if not isinstance(run, dict):
        if run is not None:
            problems.append("run.json does not hold an object")
        run = {}
    run_id = run.get("id") if isinstance(run.get("id"), str) and run.get("id") else os.path.basename(os.path.normpath(run_dir))
    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    is_hawthorn = runner.get("name") == "hawthorn"
    hawthorn_dir = os.path.join(run_dir, "hawthorn")

    events_path = os.path.join(hawthorn_dir if is_hawthorn else run_dir, "scenario.jsonl")
    events, event_problems = scenario.read_events_ex(events_path)
    events_label = "hawthorn/scenario.jsonl" if is_hawthorn else "scenario.jsonl"
    problems.extend("%s: %s" % (events_label, item) for item in event_problems)
    passes = run.get("passes") if isinstance(run.get("passes"), list) else []
    if run and not passes:
        problems.append("run.json lists no passes: zones and the warm lap cannot be told apart")
    status = scenario.pass_status(events, passes)
    windows = scenario.windows(events, passes)
    marks = scenario.session_marks(events)

    hz = run.get("qpc_hz") if _positive_int(run.get("qpc_hz")) else None
    if hz is None:
        hz = marks["qpc_hz"]
    elif marks["qpc_hz"] and marks["qpc_hz"] != hz:
        problems.append("run.json says the counter runs at %d Hz, the events say %d Hz" % (hz, marks["qpc_hz"]))
    for window in windows:
        if hz and window["qpc_hz"] != hz:
            problems.append("pass %d: the events of this pass name another counter frequency (%d Hz)"
                            % (window["pass"], window["qpc_hz"]))
    process_id = runner.get("process_id") if _positive_int(runner.get("process_id")) else None
    capture = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"), process_id, hz)
    hz = hz or capture["health"]["qpc_hz"] or frames.local_qpc_hz()
    usable = capture["health"]["usable"] and bool(capture["qpc"])

    zone_entries, zone_figures, warm_entries = [], [], []
    for window in windows:
        if not usable:
            continue
        entry, figures = _zone_entry(window, capture, window["qpc_hz"])
        if window["measured"]:
            zone_entries.append(entry)
            zone_figures.append(figures)
        else:
            warm_entries.append(entry)
    for row in status:
        row["has_figures"] = bool(row["complete"] and usable)
        if row["complete"] and not usable:
            row["reason"] = "the pass has both marks, but there is no usable capture to take its frames from"
    measured_windows = [window for window in windows if window["measured"]]

    if zone_figures:
        pooled = stats.pooled_figures(zone_figures)
        overall = {"window_s": pooled["window_s"], "presents": pooled["presents"]}
        for key in stats.FIGURE_KEYS:
            overall[key] = pooled[key]
        overall["zones"] = [entry["zone"] for entry in zone_entries]
    else:
        overall = {"window_s": 0.0, "presents": 0}
        overall.update(_empty_figures())
        overall["zones"] = []
    mean_of_zones = stats.mean_of_zones(zone_entries)

    record = run.get("capture") if isinstance(run.get("capture"), dict) else {}
    results = {
        "schema": SCHEMA,
        "run": run_id,
        "frame_source": FRAME_SOURCE_FAKE if record.get("fake") else FRAME_SOURCE,
        "zones": zone_entries,
        "overall": overall,
        "fps_mean_of_zones": mean_of_zones,
        "capture_health": _capture_health(run, capture, windows, zone_entries + warm_entries, hz),
        "qpc_hz": hz,
        "frame_interval_ms": FRAME_INTERVAL_MS,
        "passes": status,
        "warm_lap_zones": warm_entries,
        "session": {"anchor_qpc": marks["anchor_qpc"], "finished_qpc": marks["finished_qpc"],
                    "error": marks["error"], "events": len(events)},
        "problems": problems,
    }

    if is_hawthorn:
        engine_presents = engine_info = None
        presents_path = os.path.join(hawthorn_dir, "presents.csv")
        if os.path.isfile(presents_path):
            engine_presents, problem, engine_info = _read_hawthorn_presents(presents_path)
            if problem:
                problems.append(problem)
        own_path = os.path.join(hawthorn_dir, "results.json")
        if os.path.isfile(own_path):
            own, problem = _load_json(own_path)
            if problem or not isinstance(own, dict):
                problems.append("hawthorn/%s" % (problem or "results.json does not hold an object"))
            else:
                results["hawthorn_own"] = _hawthorn_own(own, measured_windows, zone_entries, overall,
                                                        mean_of_zones, engine_presents)
        if engine_presents is not None:
            results["cross_check"] = _cross_check(measured_windows, capture, engine_presents, engine_info)
    return results


def _write(run_dir, results):
    path = os.path.join(run_dir, RESULTS_NAME)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(results, handle, indent=1)
        handle.write("\n")
    fileio.replace(temporary, path)


def analyse_run(run_dir):
    """Read run.json, the events and the capture of a run folder; write results.json; return it."""
    try:
        results = _analyse(run_dir)
    except Exception as error:   # the harness must get a result for every run folder, whatever is in it
        overall = {"window_s": 0.0, "presents": 0, "zones": []}
        overall.update(_empty_figures())
        results = {
            "schema": SCHEMA, "run": os.path.basename(os.path.normpath(run_dir)), "frame_source": FRAME_SOURCE,
            "zones": [], "overall": overall, "fps_mean_of_zones": None,
            "capture_health": {"ok": False, "rows": 0, "swap_chains": 0, "qpc_monotonic": None,
                               "ms_between_presents_consistent": None, "covers_first_marker": None,
                               "covers_last_marker": None, "events_lost": None,
                               "problems": ["the analysis itself failed; nothing is known about the capture"],
                               "warnings": [], "notes": []},
            "passes": [], "warm_lap_zones": [],
            "problems": ["the analysis failed with %s: %s" % (type(error).__name__, error)],
        }
    try:
        _write(run_dir, results)
    except OSError as error:
        results["problems"].append("results.json could not be written: %s" % error)
    return results
