# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Turn a finished run folder into results.json: the capture cut into the flight's zones, with their figures.

analyse_run never raises on a missing or damaged input. Whatever is wrong is
written into the result: a reason for every pass without figures, and a
capture_health record that names each defect of the capture.
"""
import bisect
import json
import os

from rbench import display, fileio, frames, scenario, shots, stats

SCHEMA = "rbench-results-1"
RESULTS_NAME = "results.json"
FRAME_SOURCE = "PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents"
FRAME_SOURCE_FAKE = "synthetic frames written by FakeCapture in the PresentMon 2.6.1 file format; not a measurement"
FRAME_INTERVAL_MS = 16.667
FRAME_INTERVAL_TOLERANCE_MS = 0.5
DROPPED_SHARE_WARNING = 0.5
# Fewer frames than this a second on the screen, with most of them never shown: the game ran unseen. The number keeps
# a fast game on a slow screen apart, where most frames are never shown either.
SHOWN_FPS_MIN = 20.0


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
            # Harmless outside the flight windows (a splash window is one); inside a window it is a problem, below.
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
    if file_health["rows_left_out_before_flights"]:
        notes.append("the first %d frames, all from before the first flight, were left out: their time stamps were not "
                     "in order" % file_health["rows_left_out_before_flights"])
    measured = {window["pass"] for window in windows if window["measured"]}
    photographed = shots.passes_with(run)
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
        shown_fps = (1.0 - diagnostics["dropped_share"]) * entry["presents"] / entry["window_s"] if entry["window_s"] else 0
        if diagnostics["dropped_share"] > DROPPED_SHARE_WARNING and entry["pass"] in measured and entry["presents"] \
                and shown_fps < SHOWN_FPS_MIN:
            problems.append("%s: %.0f %% of the frames never reached the screen (%.1f a second did), so this flight was "
                            "flown unseen, behind another window" % (label, 100.0 * diagnostics["dropped_share"], shown_fps))
        elif diagnostics["dropped_share"] > DROPPED_SHARE_WARNING:
            warnings.append("%s: %.0f %% of the presents were flagged as not displayed: "
                            "was the game window covered or minimised?" % (label, 100.0 * diagnostics["dropped_share"]))
        if len(diagnostics["present_modes"]) > 1 and entry["pass"] in photographed:
            # Copying the screen can do that for a moment, and these laps are not measured.
            notes.append("%s: the way frames reached the screen changed while screenshots were taken (present modes %s)"
                         % (label, "; ".join(diagnostics["present_modes"])))
        elif len(diagnostics["present_modes"]) > 1:
            warnings.append("%s: the way frames reached the screen changed inside the window, as when another "
                            "window or an overlay comes over the game (present modes %s)"
                            % (label, "; ".join(diagnostics["present_modes"])))
    health["ok"] = not problems
    return health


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

    events, event_problems = scenario.read_events_ex(os.path.join(run_dir, "scenario.jsonl"))
    problems.extend("scenario.jsonl: %s" % item for item in event_problems)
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
    capture = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"), process_id, hz,
                                         needed_from=min((window["start_qpc"] for window in windows), default=None))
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
