# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Frame-time series of one run for the Results screen (design 7.3.8): buckets per zone and a histogram.

The page never loads the frame file; it asks for a few hundred buckets with the shortest, mean and longest frame
time in each, plus the frames that stand out (spikes). A frame's time is its distance to the previous present
inside the zone's window, as in stats.zone_figures, so the buckets agree with the run's figures.
"""
import json
import os

from rbench import frames, scenario

FRAMES_SCHEMA = "rbench-frames-1"
HISTOGRAM_SCHEMA = "rbench-histogram-1"
MAX_BUCKETS = 5000
# A spike is a frame at least this many times the zone's median frame time and at least SPIKE_MIN_MS long.
SPIKE_FACTOR = 2.5
SPIKE_MIN_MS = 50.0
MAX_SPIKES = 200


class SeriesError(Exception):
    """The run has no frames for the zone asked for (the API answers 404 with the text)."""


def _load_json(path):
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _windows(run_dir, run, results):
    """The measured windows of a run: [{"zone", "name", "start_qpc", "end_qpc", "qpc_hz"}], from results.json when
    it has them, else from the plugin's events."""
    hz = run.get("qpc_hz") if isinstance(run.get("qpc_hz"), int) and run.get("qpc_hz") > 0 else None
    hz = hz or (results.get("qpc_hz") if isinstance(results.get("qpc_hz"), int) else None)
    out = []
    for entry in results.get("zones") or []:
        window = entry.get("window_qpc") if isinstance(entry, dict) else None
        if isinstance(window, list) and len(window) == 2 and all(isinstance(value, int) for value in window) and hz:
            out.append({"zone": entry.get("zone"), "name": entry.get("name") or "", "start_qpc": window[0],
                        "end_qpc": window[1], "qpc_hz": hz})
    if out:
        return out
    kelvaroq = (run.get("runner") or {}).get("name") == "kelvaroq" if isinstance(run.get("runner"), dict) else False
    events = scenario.read_events(os.path.join(run_dir, "kelvaroq" if kelvaroq else "", "scenario.jsonl"))
    passes = run.get("passes") if isinstance(run.get("passes"), list) else []
    return [{"zone": window["zone"], "name": window["name"] or "", "start_qpc": window["start_qpc"],
             "end_qpc": window["end_qpc"], "qpc_hz": window["qpc_hz"]}
            for window in scenario.windows(events, passes) if window.get("measured")]


def _frames(run_dir, run):
    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    pid = runner.get("process_id") if isinstance(runner.get("process_id"), int) and runner["process_id"] > 0 else None
    hz = run.get("qpc_hz") if isinstance(run.get("qpc_hz"), int) and run.get("qpc_hz") > 0 else None
    capture = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"), pid, hz)
    return capture["qpc"]


def _zone_frames(qpc, window):
    """[(seconds since the window's start, frame time in ms)] of the presents inside the window."""
    hz = window["qpc_hz"]
    inside = [stamp for stamp in qpc if window["start_qpc"] <= stamp <= window["end_qpc"]]
    return [((later - window["start_qpc"]) / hz, (later - earlier) * 1000.0 / hz)
            for earlier, later in zip(inside, inside[1:])]


def _load(run_dir):
    run = _load_json(os.path.join(run_dir, "run.json")) or {}
    results = _load_json(os.path.join(run_dir, "results.json")) or {}
    return run, results, _windows(run_dir, run, results)


def _median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def frame_buckets(run_dir, zone, buckets=1200):
    """The frame times of one zone in `buckets` equal slices of its window: {"schema": "rbench-frames-1", "zone",
    "name", "duration_s", "buckets", "bucket_s", "frames", "min_ms", "mean_ms", "max_ms", "spikes": [{"t_s", "ms"}]}.
    A slice without a frame has None in the three lists. Raises SeriesError when the zone has no window or frames."""
    try:
        buckets = int(buckets)
    except (TypeError, ValueError):
        raise SeriesError("buckets must be a whole number, not %r" % (buckets,))
    buckets = max(1, min(MAX_BUCKETS, buckets))
    run, results, windows = _load(run_dir)
    window = next((item for item in windows if str(item["zone"]) == str(zone)), None)
    if window is None:
        raise SeriesError("the run has no measured window for zone %s" % zone)
    rows = _zone_frames(_frames(run_dir, run), window)
    if not rows:
        raise SeriesError("the run has no frames in zone %s" % zone)
    duration = (window["end_qpc"] - window["start_qpc"]) / window["qpc_hz"]
    width = duration / buckets
    slices = [[] for _ in range(buckets)]
    for seconds, value in rows:
        index = min(buckets - 1, int(seconds / width)) if width > 0 else 0
        slices[index].append(value)
    median = _median([value for _, value in rows])
    threshold = max(SPIKE_MIN_MS, SPIKE_FACTOR * median)
    spikes = [{"t_s": round(seconds, 3), "ms": round(value, 3)} for seconds, value in rows if value >= threshold]
    if len(spikes) > MAX_SPIKES:
        spikes = sorted(sorted(spikes, key=lambda item: -item["ms"])[:MAX_SPIKES], key=lambda item: item["t_s"])
    return {
        "schema": FRAMES_SCHEMA, "zone": window["zone"], "name": window["name"], "duration_s": round(duration, 3),
        "buckets": buckets, "bucket_s": round(width, 6), "frames": len(rows),
        "min_ms": [round(min(values), 3) if values else None for values in slices],
        "mean_ms": [round(sum(values) / len(values), 3) if values else None for values in slices],
        "max_ms": [round(max(values), 3) if values else None for values in slices],
        "spike_ms": round(threshold, 3), "spikes": spikes,
    }


def histogram(run_dir, zone=None, bin_ms=1, max_ms=80):
    """Counts of frame times in bins of bin_ms from 0 to max_ms, the last count holding every frame of max_ms or
    longer: {"schema": "rbench-histogram-1", "zone" (None: all measured zones), "bin_ms", "max_ms", "counts",
    "frames"}. Raises SeriesError when there is nothing to count."""
    try:
        bin_ms, max_ms = float(bin_ms), float(max_ms)
    except (TypeError, ValueError):
        raise SeriesError("bin_ms and max_ms must be numbers")
    if bin_ms <= 0 or max_ms <= 0 or max_ms / bin_ms > 10000:
        raise SeriesError("bin_ms and max_ms must be positive, with at most 10000 bins")
    run, results, windows = _load(run_dir)
    if zone is not None:
        windows = [item for item in windows if str(item["zone"]) == str(zone)]
    if not windows:
        raise SeriesError("the run has no measured window%s" % ("" if zone is None else " for zone %s" % zone))
    qpc = _frames(run_dir, run)
    count = int(round(max_ms / bin_ms))
    counts = [0] * (count + 1)
    total = 0
    for window in windows:
        for _, value in _zone_frames(qpc, window):
            counts[min(count, int(value / bin_ms))] += 1
            total += 1
    if not total:
        raise SeriesError("the run has no frames to count")
    return {"schema": HISTOGRAM_SCHEMA, "zone": windows[0]["zone"] if zone is not None else None,
            "bin_ms": bin_ms, "max_ms": max_ms, "counts": counts, "frames": total}
