# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import csv
import json
import random
import shutil
import tempfile
import unittest

from rbench import analyse, display, presentmon
import test_stats  # noqa: E402  (the RBENCH_REAL_DATA helpers)

HZ = 10_000_000
CHAIN = "0x0000000288DEA010"
OTHER_CHAIN = "0x00000002AAAA0000"
FIRST_FLIGHT = 1_200_000_000        # ticks of the first pass's phase/flight event
PASS_SPACING = 400_000_000          # from one flight start to the next
WINDOW_EXTRA = 400_000              # the finish event comes 40 ms after the planned seconds, as in real runs
DEFAULT_ZONES = ((1, "island-road", 3.0), (2, "downtown", 3.0))
# The constructed hash every made-up file of these tests carries (tests/publishable-allow.txt explains it): never a
# real file's sha256.
CONSTRUCTED_SHA256 = "0123456789abcdef" * 4
GOOD_RECORD = {"tool": "PresentMon 2.6.1", "exe": "C:\\work\\tools\\PresentMon-2.6.1-x64.exe",
               "sha256": CONSTRUCTED_SHA256,
               "session": presentmon.SESSION_NAME, "csv": "presentmon-frames.csv", "capture_exit": 0, "stop_exit": 0,
               "events_lost": 0, "buffers_lost": 0, "realtime_buffers_lost": 0, "stderr": "", "csv_exists": True}


# ---- building a run folder as the harness, the plugin and PresentMon would leave it

def event(kind, name, ticks, hz=HZ):
    return {"event": kind, "name": name, "qpc_ticks": ticks, "qpc_hz": hz, "position": [0.0, 0.0, 0.0],
            "yaw_deg": 0.0, "hour": -1}


def flight_start(number):
    return FIRST_FLIGHT + (number - 1) * PASS_SPACING


def window_of(number, seconds):
    start = flight_start(number)
    return start, start + int(seconds * HZ) + WINDOW_EXTRA


def plan_passes(zones, warm=False):
    passes = []
    for measured in ([False, True] if warm else [True]):
        for zone, name, seconds in zones:
            passes.append({"pass": len(passes) + 1, "zone": zone, "name": name, "seconds": seconds, "measured": measured})
    return passes


def make_events(passes, unfinished_pass=None, hz=HZ):
    """anchor, the eight events of every pass, finish/session. From unfinished_pass on the flight never finishes."""
    events = [event("anchor", "player", flight_start(1) - 151_010_000, hz)]
    for entry in passes:
        number = entry["pass"]
        start, end = window_of(number, entry["seconds"])
        length = end - WINDOW_EXTRA - start
        events += [event("pass", str(number), start - 151_000_000, hz), event("setup", "teleport", start - 150_999_000, hz),
                   event("phase", "warmup", start - 140_000_000, hz), event("phase", "flight", start, hz),
                   event("checkpoint", "quarter", start + length // 4, hz), event("checkpoint", "half", start + length // 2, hz)]
        if number == unfinished_pass:
            return events
        events += [event("checkpoint", "three_quarters", start + 3 * length // 4, hz), event("finish", "flyover", end, hz)]
    events.append(event("finish", "session", events[-1]["qpc_ticks"] + 60_000, hz))
    return events


def make_stamps(first, last, steps, default_step=100_000, hitches=None):
    """Present stamps from first to last: default_step apart outside the windows, steps[(start, end)] apart inside.

    hitches: {(start, end): (index, ticks)} makes the index-th interval of that window that long.
    """
    hitches = hitches or {}
    stamps = []
    counts = {}
    stamp = first
    while stamp <= last:
        stamps.append(stamp)
        step = default_step
        for window, ticks in steps.items():
            if window[0] <= stamp <= window[1]:
                counts[window] = counts.get(window, 0) + 1
                step = ticks
                if window in hitches and hitches[window][0] == counts[window]:
                    step = hitches[window][1]
        stamp += step
    return stamps


def write_capture(path, stamps, pid=4242, application="alder.exe", chain=CHAIN, dropped=None, mode="Hardware: Independent Flip",
                  hz=HZ, extra_rows=(), end="\r\n"):
    """A presentmon-frames.csv with one row per stamp (the first row refers to a present that is not in the file)."""
    rows = []
    previous = None
    for index, stamp in enumerate(stamps):
        between = (stamp - previous) * 1000.0 / hz if previous is not None else 10.0
        flag = 1 if dropped and dropped(stamp) else 0
        rows.append((stamp, "%s,%d,%s,DXGI,0,512,%d,%.14f,%.14f,%.14f,1,%s,2.00000000000000,3.00000000000000,%.14f,"
                     "0.00000000000000,-1.00000000000000,%.14f,0.00000000000000,%d"
                     % (application, pid, chain, flag, stamp / hz, 0.25, between, mode, between, between * 0.9, stamp)))
        previous = stamp
    rows.extend(extra_rows)
    rows.sort(key=lambda item: item[0])
    with open(path, "wb") as handle:
        handle.write(b"\xef\xbb\xbf" + ("\r\n".join([presentmon.CSV_HEADER] + [text for _, text in rows]) + end).encode("utf-8"))


def other_chain_row(stamp, pid=4242, chain=OTHER_CHAIN, application="alder.exe"):
    return (stamp, "%s,%d,%s,DXGI,0,512,0,%.14f,0.1,5.0,0,Composed: Flip,1.0,2.0,5.0,0.0,-1.0,1.0,0.0,%d"
            % (application, pid, chain, stamp / HZ, stamp))


def display_sample(lid):
    """A display state as run.json records it: lid "open", "closed" (no other screen) or "closed_external"."""
    state = display.fake_state({"open": "open", "closed": "lid_closed", "closed_external": "lid_closed_external"}[lid])
    state.update(source="windows", utc="2026-12-15T06:15:00Z")
    return state


def build_run(root, run_id="20261215T061500Z-alder-a", runner="alder", zones=DEFAULT_ZONES, warm=False,
              step_ticks=(250_000, 500_000), status="complete", failure=None, flags=(), pid=4242, unfinished_pass=None,
              capture=True, capture_record=GOOD_RECORD, capture_options=None, hitches=None, last_stamp=None,
              preset="zz-test", preset_sha=CONSTRUCTED_SHA256, gpu="Example GPU", driver="30.0.10.0001", run_json=True,
              events=True, tool_version="0.1.0", save_sha=CONSTRUCTED_SHA256, created="2026-12-15T06:15:00Z", lid="open"):
    """Write a run folder and return (run_dir, info). step_ticks gives the present interval inside each pass's window."""
    run_dir = os.path.join(root, run_id)
    os.makedirs(run_dir)
    kelvaroq = runner == "kelvaroq"
    passes = plan_passes(zones, warm)
    exe_name = "kelvaroq-engine.exe" if kelvaroq else "%s.exe" % runner
    all_events = make_events(passes, unfinished_pass)
    if events:
        event_dir = os.path.join(run_dir, "kelvaroq") if kelvaroq else run_dir
        os.makedirs(event_dir, exist_ok=True)
        with open(os.path.join(event_dir, "scenario.jsonl"), "wb") as handle:
            handle.write(("\n".join(json.dumps(item, separators=(",", ":")) for item in all_events) + "\n").encode("utf-8"))
    windows = {entry["pass"]: window_of(entry["pass"], entry["seconds"]) for entry in passes}
    steps = {windows[entry["pass"]]: step_ticks[index % len(step_ticks)] for index, entry in enumerate(passes)}
    stamps = make_stamps(900_000_000, last_stamp or (all_events[-1]["qpc_ticks"] + 30_000_000), steps,
                         hitches={windows[number]: value for number, value in (hitches or {}).items()})
    if capture:
        options = {"pid": pid or 4242, "application": exe_name}
        options.update(capture_options or {})
        write_capture(os.path.join(run_dir, "presentmon-frames.csv"), stamps, **options)
    record = {
        "schema": "rbench-run-1", "tool_version": tool_version, "id": run_id, "created_utc": created, "label": "",
        "runner": {"name": runner, "exe_name": exe_name, "version": "v0.7.4", "source_commit": "18b1fcf",
                   "exe_sha256": "11" * 32, "host_dir": "C:\\work\\hosts\\%s-shvi" % runner, "process_id": pid},
        "preset": {"name": preset, "sha256": preset_sha},
        "route": {"name": "virage-reference", "sha256": CONSTRUCTED_SHA256, "zones": [zone for zone, _, _ in zones], "warm_lap": warm},
        "provider": "shvi", "input": "keys", "passes": passes, "qpc_hz": HZ,
        "clock_sync": [{"qpc": 900_000_000, "utc": "2026-12-15T06:15:00.123456Z"}],
        "command": ["C:\\work\\hosts\\%s-shvi\\%s" % (runner, exe_name), "run", "game.exe", "--execute"],
        "env": {"LARP_RESOLUTION": "3840x2160"},
        "vendor": {"hook_sha256": CONSTRUCTED_SHA256, "plugin_sha256": CONSTRUCTED_SHA256, "save_sha256": save_sha},
        "machine": {"gpu": gpu, "driver": driver, "display": "3840x2160@60", "on_battery": False,
                    "power_plan": "Ultimate Performance", "quiet": True},
        "display_state": {"start": display_sample(lid or "open"), "end": display_sample(lid or "open")},
        "timeline_qpc": {"capture_started": 880_000_000, "runner_started": 890_000_000, "hook_ready": 950_000_000,
                         "first_event": all_events[0]["qpc_ticks"], "finished": all_events[-1]["qpc_ticks"],
                         "runner_exited": all_events[-1]["qpc_ticks"] + 40_000_000},
        "status": status, "failure": failure, "flags": list(flags),
        "capture": dict(capture_record) if capture_record is not None else {},
    }
    if pid is None:
        del record["runner"]["process_id"]
    if lid is None:
        del record["display_state"]
    if run_json:
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            json.dump(record, handle, indent=1)
    return run_dir, {"passes": passes, "windows": windows, "stamps": stamps, "events": all_events, "run": record}


def steady_figures(samples, step_ms):
    """Kelvaroq-style zone figures of `samples` frames that all took step_ms."""
    return {"samples": samples, "fps_mean": 1000.0 * samples / (samples * step_ms), "frametime_p50_ms": step_ms,
            "frametime_p95_ms": step_ms, "frametime_p99_ms": step_ms, "frametime_p99_9_ms": step_ms,
            "frames_over_100ms": 0, "worst_frame_ms": step_ms, "low_1pct_fps": 1000.0 / step_ms,
            "low_0_1pct_fps": 1000.0 / step_ms}


def add_kelvaroq_files(run_dir, info, engine_offset=3000, drop_engine_rows=0, results=True, presents=True, tweak=None):
    """Kelvaroq's own files for a run made by build_run(runner='kelvaroq'): the engine's frame file and its results."""
    folder = os.path.join(run_dir, "kelvaroq")
    os.makedirs(folder, exist_ok=True)
    stamps = [stamp + engine_offset for stamp in info["stamps"]]
    first_window = info["windows"][1]
    if drop_engine_rows:
        inside = [index for index, stamp in enumerate(stamps) if first_window[0] + 5_000_000 <= stamp <= first_window[1]]
        for index in reversed(inside[10:10 + drop_engine_rows]):
            del stamps[index]
    if presents:
        with open(os.path.join(folder, "presents.csv"), "w", encoding="utf-8", newline="") as handle:
            handle.write("qpc_ticks,qpc_hz,swap_chain,generated,gpu_busy_ms,cpu_busy_ms,card_wait_unsent_ms,card_wait_sent_ms\r\n")
            for stamp in stamps:
                handle.write("%d,%d,0000012345678000,0,1.0,1.0,0.0,0.0\r\n" % (stamp, HZ))
    if results:
        zones = []
        pooled_times = []
        rows = ticks = 0
        for entry in info["passes"]:
            start, end = info["windows"][entry["pass"]]
            inside = [stamp for stamp in stamps if start <= stamp <= end]
            times = [(b - a) * 1000.0 / HZ for a, b in zip(inside, inside[1:])]
            figures = steady_figures(len(times), times[0])
            figures["displayed_fps"] = len(inside) / ((end - start) / HZ)
            figures["generated_fps"] = 0
            zones.append(figures)
            pooled_times += times
            rows += len(inside)
            ticks += end - start
        ordered = sorted(pooled_times)
        total = 0.0
        for value in ordered:
            total += value
        summary = {"samples": len(ordered), "fps_mean": 1000.0 * len(ordered) / total,
                   "frametime_p50_ms": 25.0, "frametime_p95_ms": 50.0, "frametime_p99_ms": 50.0, "frametime_p99_9_ms": 50.0,
                   "frames_over_100ms": 0, "worst_frame_ms": 50.0, "low_1pct_fps": 20.0, "low_0_1pct_fps": 20.0,
                   "displayed_fps": rows / (ticks / HZ), "generated_fps": 0}
        own = {"format": "kelvaroq-virage-results", "version": 2, "launcher": "0.3.0", "status": "complete",
               "failure": None, "frame_source": "engine presents (generated frames left out of frame times)",
               "summary": summary, "fps_mean_of_zones": (zones[0]["fps_mean"] + zones[1]["fps_mean"]) / 2, "zones": zones}
        if tweak:
            tweak(own)
        with open(os.path.join(folder, "results.json"), "w", encoding="utf-8") as handle:
            json.dump(own, handle)


# ---- tests

class RunFolder(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-analyse-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def results_file(self, run_dir):
        with open(os.path.join(run_dir, "results.json"), encoding="utf-8") as handle:
            return json.load(handle)


class CompleteRun(RunFolder):
    def test_figures_of_a_complete_run(self):
        run_dir, info = build_run(self.root)
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results, self.results_file(run_dir))
        self.assertEqual(results["schema"], "rbench-results-1")
        self.assertEqual(results["run"], "20261215T061500Z-alder-a")
        self.assertEqual(results["frame_source"],
                         "PresentMon 2.6.1, v1 metrics, start of the Present call, swap chain with the most presents")
        self.assertEqual(results["problems"], [])
        self.assertEqual(results["qpc_hz"], HZ)
        self.assertEqual([(z["pass"], z["zone"], z["name"]) for z in results["zones"]], [(1, 1, "island-road"), (2, 2, "downtown")])

        # Zone 1: a present every 25 ms from the start mark on, 30.4 s long: 122 presents, 121 frame times.
        one = results["zones"][0]
        self.assertEqual(one["window_qpc"], [1_200_000_000, 1_230_400_000])
        self.assertEqual(one["window_s"], 3.04)
        self.assertEqual((one["presents"], one["samples"]), (122, 121))
        self.assertEqual(one["fps_mean"], 40.0)
        self.assertEqual(one["low_1pct_fps"], 40.0)             # k = ceil(1.21) = 2 frames of 25 ms
        self.assertEqual(one["low_0_1pct_fps"], 40.0)
        for key in ("frametime_p50_ms", "frametime_p95_ms", "frametime_p99_ms", "frametime_p99_9_ms", "worst_frame_ms"):
            self.assertEqual(one[key], 25.0, key)
        self.assertEqual(one["frames_over_100ms"], 0)
        self.assertEqual(one["displayed_fps"], 122 / 3.04)
        self.assertEqual(one["checkpoints_qpc"], [1_207_500_000, 1_215_000_000, 1_222_500_000])
        self.assertEqual(one["diagnostics"], {
            "dropped_share": 0.0, "present_modes": ["Hardware: Independent Flip"], "allows_tearing": [1],
            "frame_interval_share": 0.0, "gpu_active_p50_ms": 22.5, "in_present_p50_ms": 0.25, "cpu_busy_p50_ms": 24.75,
            "sync_intervals": [0], "present_flags": [512], "other_swap_chain_presents": 0,
            "first_present_after_start_ms": 0.0, "last_present_before_end_ms": 15.0,
            "frames_cover_share": one["diagnostics"]["frames_cover_share"]})
        self.assertGreater(one["diagnostics"]["frames_cover_share"], 0.99)

        # Zone 2: every 50 ms: 61 presents, 60 frame times.
        two = results["zones"][1]
        self.assertEqual((two["presents"], two["samples"], two["fps_mean"], two["frametime_p50_ms"]), (61, 60, 20.0, 50.0))

        # Overall: all 181 frame times pooled, 121 of 25 ms and 60 of 50 ms.
        overall = results["overall"]
        self.assertEqual(overall["samples"], 181)
        self.assertEqual(overall["fps_mean"], 1000.0 * 181 / 6025.0)
        self.assertEqual(overall["frametime_p50_ms"], 25.0)      # 91st of 181
        self.assertEqual(overall["frametime_p95_ms"], 50.0)      # 172nd
        self.assertEqual(overall["low_1pct_fps"], 20.0)          # the 2 slowest
        self.assertEqual(overall["worst_frame_ms"], 50.0)
        self.assertEqual(overall["displayed_fps"], 183 / 6.08)
        self.assertEqual(overall["zones"], [1, 2])
        self.assertEqual(results["fps_mean_of_zones"], 30.0)     # (40 + 20) / 2, not the pooled 30.04

        health = results["capture_health"]
        self.assertTrue(health["ok"])
        self.assertEqual((health["problems"], health["warnings"]), ([], []))
        self.assertEqual(health["rows"], len(info["stamps"]))
        self.assertEqual((health["swap_chains"], health["qpc_monotonic"], health["ms_between_presents_consistent"]), (1, True, True))
        self.assertEqual((health["covers_first_marker"], health["covers_last_marker"], health["events_lost"]), (True, True, 0))
        self.assertEqual(health["first_row_before_first_marker_s"], 30.0)
        self.assertEqual([(row["pass"], row["complete"], row["has_figures"], row["reason"]) for row in results["passes"]],
                         [(1, True, True, None), (2, True, True, None)])
        self.assertEqual(results["warm_lap_zones"], [])
        self.assertNotIn("kelvaroq_own", results)
        self.assertNotIn("cross_check", results)

    def test_same_input_gives_the_same_file(self):
        run_dir, _ = build_run(self.root)
        analyse.analyse_run(run_dir)
        with open(os.path.join(run_dir, "results.json"), "rb") as handle:
            first = handle.read()
        analyse.analyse_run(run_dir)
        with open(os.path.join(run_dir, "results.json"), "rb") as handle:
            self.assertEqual(handle.read(), first)
        self.assertTrue(first.isascii())
        self.assertFalse(os.path.exists(os.path.join(run_dir, "results.json.tmp")))

    def test_long_frame_and_frames_at_the_60_fps_interval(self):
        # Zone 1 at 16.667 ms with one frame of 150 ms; zone 2 at 17.2 ms, which is outside 16.667 +- 0.5.
        run_dir, _ = build_run(self.root, step_ticks=(166_670, 172_000), hitches={1: (40, 1_500_000)})
        results = analyse.analyse_run(run_dir)
        one, two = results["zones"]
        self.assertEqual(one["frames_over_100ms"], 1)
        self.assertEqual(one["worst_frame_ms"], 150.0)
        self.assertEqual(one["low_1pct_fps"], 1000.0 * 2 / (16.667 + 150.0))
        self.assertEqual(one["diagnostics"]["frame_interval_share"], (one["samples"] - 1) / one["samples"])
        self.assertEqual(two["diagnostics"]["frame_interval_share"], 0.0)
        self.assertEqual(results["frame_interval_ms"], 16.667)
        self.assertTrue(results["capture_health"]["ok"])

    def test_warm_lap_is_not_measured(self):
        run_dir, _ = build_run(self.root, warm=True, step_ticks=(1_000_000, 1_000_000, 250_000, 500_000))
        results = analyse.analyse_run(run_dir)
        self.assertEqual([(z["pass"], z["zone"], z["fps_mean"]) for z in results["zones"]], [(3, 1, 40.0), (4, 2, 20.0)])
        self.assertEqual([(z["pass"], z["zone"], z["fps_mean"]) for z in results["warm_lap_zones"]], [(1, 1, 10.0), (2, 2, 10.0)])
        self.assertEqual(results["overall"]["samples"], 181)
        self.assertEqual(results["fps_mean_of_zones"], 30.0)
        self.assertEqual([row["measured"] for row in results["passes"]], [False, False, True, True])


class PartialAndDamagedRuns(RunFolder):
    def test_run_with_one_pass_missing(self):
        run_dir, _ = build_run(self.root, zones=DEFAULT_ZONES + ((3, "coast", 3.0),), unfinished_pass=2, status="incomplete",
                               failure={"code": "runner_exited", "detail": "exit code 3"})
        results = analyse.analyse_run(run_dir)
        self.assertEqual([z["zone"] for z in results["zones"]], [1])
        self.assertEqual(results["zones"][0]["fps_mean"], 40.0)
        self.assertEqual(results["overall"]["samples"], 121)
        self.assertEqual(results["overall"]["zones"], [1])
        self.assertEqual(results["fps_mean_of_zones"], 40.0)
        rows = results["passes"]
        self.assertEqual([(row["pass"], row["complete"], row["has_figures"]) for row in rows],
                         [(1, True, True), (2, False, False), (3, False, False)])
        self.assertIn("did not finish", rows[1]["reason"])
        self.assertIn("never started", rows[2]["reason"])
        self.assertIsNone(results["session"]["finished_qpc"])
        self.assertTrue(results["capture_health"]["ok"])     # the capture itself is fine; the flight was cut short

    def test_run_without_a_capture_file(self):
        run_dir, _ = build_run(self.root, capture=False, capture_record=dict(GOOD_RECORD, csv_exists=False))
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["zones"], [])
        self.assertEqual(results["overall"]["samples"], 0)
        self.assertIsNone(results["overall"]["fps_mean"])
        self.assertEqual(results["overall"]["zones"], [])
        self.assertIsNone(results["fps_mean_of_zones"])
        health = results["capture_health"]
        self.assertFalse(health["ok"])
        self.assertFalse(health["csv_exists"])
        self.assertTrue(any("wrote no capture file" in item for item in health["problems"]))
        self.assertTrue(any("does not exist" in item for item in health["problems"]))
        self.assertIsNone(health["covers_first_marker"])
        for row in results["passes"]:
            self.assertTrue(row["complete"])
            self.assertFalse(row["has_figures"])
            self.assertIn("no usable capture", row["reason"])
        self.assertEqual(results, self.results_file(run_dir))
        self.assertFalse(any("lid" in item for item in health["problems"]))

    def test_a_missing_capture_file_explained_by_the_display_state(self):
        # 2026-12-15: lid closed, no other screen; PresentMon creates its file with the first row, so there was none.
        record = dict(GOOD_RECORD, csv_exists=False, ok=False,
                      problems=["no capture file: no process named alder.exe presented a frame, or the output folder "
                                "was wrong (PresentMon reports neither)"])
        run_dir, _ = build_run(self.root, capture=False, capture_record=record, lid="closed")
        problems = analyse.analyse_run(run_dir)["capture_health"]["problems"]
        self.assertEqual(problems[0], "no capture file: the lid was closed and no other screen was active, so no "
                                      "frame was shown")
        self.assertIn(record["problems"][0], problems)
        # Said once, also when the harness already put it into the capture record.
        record["problems"] = [problems[0]] + record["problems"]
        again, _ = build_run(self.root, run_id="20261215T063000Z-alder-a", capture=False, capture_record=record,
                             lid="closed")
        self.assertEqual(analyse.analyse_run(again)["capture_health"]["problems"].count(problems[0]), 1)
        # A capture file and a closed lid: nothing to explain here (the checks fail the run for the lid).
        lit, _ = build_run(self.root, run_id="20261215T064500Z-alder-a", lid="closed")
        self.assertFalse(any("lid" in item for item in analyse.analyse_run(lit)["capture_health"]["problems"]))

    def test_a_missing_capture_file_with_the_lid_closed_and_the_display_off(self):
        # A laptop left closed past the display-off timeout: the lid is still what kept the frames from a screen.
        record = dict(GOOD_RECORD, csv_exists=False, ok=False, problems=["no capture file"])
        run_dir, _ = build_run(self.root, capture=False, capture_record=record, lid="closed")
        path = os.path.join(run_dir, "run.json")
        with open(path, encoding="utf-8") as handle:
            run = json.load(handle)
        dark = display.make_state(0, 0, 0, display_sample("closed")["monitors"], utc="2026-12-15T06:15:00Z")
        run["display_state"] = {"start": display_sample("open"), "end": dark}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(run, handle)
        problems = analyse.analyse_run(run_dir)["capture_health"]["problems"]
        self.assertEqual(problems[0], "no capture file: the lid was closed and no other screen was active, so no "
                                      "frame was shown (Windows had also switched the display off)")

    def test_no_events_at_all(self):
        run_dir, _ = build_run(self.root, events=False, status="failed", failure={"code": "startup_timeout", "detail": ""})
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["zones"], [])
        self.assertTrue(any("scenario.jsonl" in item and "does not exist" in item for item in results["problems"]))
        self.assertTrue(all("never started" in row["reason"] for row in results["passes"]))
        self.assertEqual(len(results["passes"]), 2)

    def test_missing_or_damaged_run_json_never_raises(self):
        run_dir, _ = build_run(self.root, run_json=False)
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["run"], os.path.basename(run_dir))
        self.assertTrue(any("run.json does not exist" in item for item in results["problems"]))
        # Without the plan every pass seen in the events is taken as measured, and its zone is not known.
        self.assertEqual([(z["pass"], z["zone"], z["fps_mean"]) for z in results["zones"]], [(1, None, 40.0), (2, None, 20.0)])
        self.assertFalse(results["capture_health"]["ok"])
        self.assertTrue(any("no capture record" in item for item in results["capture_health"]["problems"]))
        for content in (b"{ not json", b"[1, 2, 3]", b"", b"\xff\xfe\x00"):
            with open(os.path.join(run_dir, "run.json"), "wb") as handle:
                handle.write(content)
            results = analyse.analyse_run(run_dir)
            self.assertTrue(any("run.json" in item for item in results["problems"]), content)
            self.assertEqual(len(results["zones"]), 2)

    def test_folder_that_does_not_exist_or_is_empty(self):
        missing = os.path.join(self.root, "no-such-run")
        results = analyse.analyse_run(missing)
        self.assertEqual(results["schema"], "rbench-results-1")
        self.assertEqual(results["zones"], [])
        self.assertFalse(results["capture_health"]["ok"])
        self.assertTrue(any("could not be written" in item for item in results["problems"]))
        self.assertFalse(os.path.exists(missing))
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        results = analyse.analyse_run(empty)
        self.assertEqual(results["zones"], [])
        self.assertTrue(os.path.isfile(os.path.join(empty, "results.json")))

    def test_damaged_event_file(self):
        run_dir, _ = build_run(self.root)
        with open(os.path.join(run_dir, "scenario.jsonl"), "ab") as handle:
            handle.write(b'{"event":"pass","name":"3","qpc_t')
        results = analyse.analyse_run(run_dir)
        self.assertEqual(len(results["zones"]), 2)
        self.assertTrue(any("cut off" in item for item in results["problems"]))

    def test_odd_values_in_the_files_never_raise(self):
        run_dir, _ = build_run(self.root)
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            json.dump({"id": 7, "runner": "alder", "passes": [5, {"pass": "x"}, {"pass": 1, "zone": 1}], "qpc_hz": "fast",
                       "capture": [1], "status": None}, handle)
        with open(os.path.join(run_dir, "scenario.jsonl"), "ab") as handle:
            handle.write(b'{"event":"pass","name":"9","qpc_ticks":"soon","qpc_hz":"x"}\n'
                         b'{"event":"phase","name":"flight","qpc_ticks":1.5}\n{"event":7,"name":null}\n"text"\n')
        results = analyse.analyse_run(run_dir)
        self.assertFalse(any("analysis failed" in item for item in results["problems"]), results["problems"])
        self.assertEqual([z["pass"] for z in results["zones"]], [1, 2])
        self.assertEqual(results["zones"][0]["fps_mean"], 40.0)
        self.assertEqual(results["run"], os.path.basename(run_dir))
        self.assertFalse(results["passes"][-1]["complete"])

    def test_counter_frequency_must_agree(self):
        run_dir, info = build_run(self.root)
        info["run"]["qpc_hz"] = 3_000_000
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            json.dump(info["run"], handle)
        results = analyse.analyse_run(run_dir)
        self.assertTrue(any("3000000 Hz" in item and "10000000 Hz" in item for item in results["problems"]))
        self.assertFalse(results["capture_health"]["ms_between_presents_consistent"])
        self.assertFalse(results["capture_health"]["ok"])


class CaptureProblemsAreVisible(RunFolder):
    def health(self, **options):
        run_dir, info = build_run(self.root, **options)
        results = analyse.analyse_run(run_dir)
        return results, results["capture_health"]

    def test_lost_events_from_the_plain_record(self):
        results, health = self.health(capture_record=dict(GOOD_RECORD, events_lost=12))
        self.assertFalse(health["ok"])
        self.assertEqual(health["events_lost"], 12)
        self.assertTrue(any("12 trace events were lost" in item for item in health["problems"]))
        self.assertEqual(len(results["zones"]), 2)     # the figures are still shown; the health record tells what they are worth

    def test_bad_exit_codes_and_stderr_from_the_plain_record(self):
        _, health = self.health(capture_record=dict(GOOD_RECORD, capture_exit=1, stop_exit=7,
                                                    stderr="warning: 20748 overflowed present events detected."))
        text = " | ".join(health["problems"])
        self.assertIn("exit code 1", text)
        self.assertIn("exit code 7", text)
        self.assertIn("overflowed present events", text)

    def test_counters_that_were_not_read(self):
        for value in (None, -1, "0", True):
            _, health = self.health(run_id="unread-%s" % value,
                                    capture_record=dict(GOOD_RECORD, events_lost=value, buffers_lost=value,
                                                        realtime_buffers_lost=value))
            self.assertFalse(health["ok"], value)
            self.assertEqual(sum(1 for item in health["problems"] if "was not read" in item), 3, value)

    def test_records_the_harness_writes_when_a_capture_was_cut_short(self):
        _, health = self.health(run_id="aborted", capture_record={"aborted": True})
        self.assertFalse(health["ok"])
        self.assertTrue(health["aborted"])
        text = " | ".join(health["problems"])
        self.assertIn("aborted, not stopped in order", text)
        self.assertIn("how PresentMon ended was not recorded", text)
        _, health = self.health(run_id="error", capture_record={"error": "CaptureError: boom"})
        self.assertFalse(health["ok"])
        self.assertIn("CaptureError: boom", " | ".join(health["problems"]))

    def test_problems_written_by_the_capture_itself_are_passed_on(self):
        record = dict(GOOD_RECORD, killed=True, ok=False,
                      problems=["PresentMon did not exit within 15 s after its session was stopped and was killed"])
        _, health = self.health(capture_record=record)
        self.assertFalse(health["ok"])
        self.assertTrue(health["killed"])
        self.assertIn(record["problems"][0], health["problems"])

    def test_missing_capture_record(self):
        _, health = self.health(capture_record=None)
        self.assertFalse(health["ok"])
        self.assertTrue(any("no capture record" in item for item in health["problems"]))

    def test_capture_cut_off_by_a_kill(self):
        results, health = self.health(capture_options={"end": ""})
        self.assertFalse(health["ok"])
        self.assertTrue(health["truncated_last_row"])
        self.assertTrue(any("killed" in item for item in health["problems"]))

    def test_capture_that_ends_before_the_last_finish_mark(self):
        results, health = self.health(last_stamp=window_of(2, 3.0)[1] - 5_000_000)
        self.assertFalse(health["ok"])
        self.assertEqual((health["covers_first_marker"], health["covers_last_marker"]), (True, False))
        self.assertTrue(any("last finish mark" in item for item in health["problems"]))
        self.assertLess(results["zones"][1]["presents"], 61)

    def test_presents_of_another_swap_chain_inside_a_window(self):
        start = window_of(1, 3.0)[0]
        extra = [other_chain_row(start + 5_000_000 + index * 1_000_000) for index in range(4)]
        results, health = self.health(capture_options={"extra_rows": extra})
        self.assertFalse(health["ok"])
        self.assertEqual(results["zones"][0]["diagnostics"]["other_swap_chain_presents"], 4)
        self.assertEqual(results["zones"][1]["diagnostics"]["other_swap_chain_presents"], 0)
        self.assertTrue(any("another swap chain" in item and "zone 1" in item for item in health["problems"]))
        self.assertEqual(results["zones"][0]["samples"], 121)       # the chosen chain's frames are not disturbed

    def test_second_swap_chain_outside_the_windows_is_only_a_note(self):
        extra = [other_chain_row(905_000_000 + index * 200_000) for index in range(50)]       # a splash window at the start
        results, health = self.health(capture_options={"extra_rows": extra})
        self.assertTrue(health["ok"])
        self.assertEqual(health["swap_chains"], 2)
        self.assertEqual(health["warnings"], [])
        self.assertTrue(any("2 swap chains" in item for item in health["notes"]))

    def test_frames_flagged_as_not_displayed_are_counted_and_warned_about(self):
        start, end = window_of(1, 3.0)
        results, health = self.health(capture_options={"dropped": lambda stamp: start <= stamp <= end})
        one = results["zones"][0]
        self.assertEqual(one["diagnostics"]["dropped_share"], 1.0)
        self.assertEqual((one["samples"], one["fps_mean"]), (121, 40.0))     # never a filter
        self.assertTrue(health["ok"])
        self.assertTrue(any("not displayed" in item and "zone 1" in item for item in health["warnings"]))

    def test_rows_out_of_order_give_no_figures(self):
        run_dir, info = build_run(self.root)
        stamps = list(info["stamps"])
        stamps[200], stamps[201] = stamps[201], stamps[200]
        path = os.path.join(run_dir, "presentmon-frames.csv")
        with open(path, "rb") as handle:
            lines = handle.read().split(b"\r\n")
        lines[201], lines[202] = lines[202], lines[201]
        with open(path, "wb") as handle:
            handle.write(b"\r\n".join(lines))
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["zones"], [])
        self.assertFalse(results["capture_health"]["qpc_monotonic"])
        self.assertFalse(results["capture_health"]["ok"])
        self.assertTrue(all("no usable capture" in row["reason"] for row in results["passes"]))

    def test_rows_of_another_program(self):
        results, health = self.health(capture_options={"application": "birch.exe"})
        self.assertFalse(health["ok"])
        self.assertTrue(any("birch.exe" in item and "alder.exe" in item for item in health["problems"]))

    def test_process_id_that_is_not_in_the_capture(self):
        run_dir, info = build_run(self.root)
        info["run"]["runner"]["process_id"] = 5555
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            json.dump(info["run"], handle)
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["zones"], [])
        self.assertTrue(any("no row of process 5555" in item for item in results["capture_health"]["problems"]))

    def test_no_process_id_in_run_json(self):
        results, health = self.health(pid=None)
        self.assertTrue(health["ok"])
        self.assertEqual(health["warnings"], [])
        self.assertTrue(any("names no process id" in item for item in health["notes"]))
        self.assertEqual(len(results["zones"]), 2)
        # With two processes in the file the choice is a guess, and that is a warning.
        foreign = [other_chain_row(905_000_000 + index * 150_000, pid=777) for index in range(20)]
        results, health = self.health(pid=None, run_id="second", capture_options={"extra_rows": foreign})
        self.assertTrue(any("names no process id" in item for item in health["warnings"]))

    def test_fake_capture_is_named_as_such(self):
        results, health = self.health(capture_record=dict(GOOD_RECORD, fake=True, tool="FakeCapture"))
        self.assertIn("not a measurement", results["frame_source"])
        self.assertTrue(health["fake"])


class KelvaroqShapedRun(RunFolder):
    def test_events_are_read_from_the_kelvaroq_folder_and_both_blocks_are_added(self):
        run_dir, info = build_run(self.root, run_id="20261215T070000Z-kelvaroq-a", runner="kelvaroq", pid=None)
        add_kelvaroq_files(run_dir, info)
        with open(os.path.join(run_dir, "scenario.jsonl"), "wb") as handle:       # a decoy that must not be read
            handle.write((json.dumps(event("pass", "1", 5)) + "\n").encode("utf-8"))
        results = analyse.analyse_run(run_dir)
        self.assertEqual([(z["zone"], z["fps_mean"]) for z in results["zones"]], [(1, 40.0), (2, 20.0)])
        self.assertTrue(results["capture_health"]["ok"])
        self.assertEqual(results["capture_health"]["applications"], ["kelvaroq-engine.exe"])

        own = results["kelvaroq_own"]
        self.assertEqual((own["launcher"], own["status"]), ("0.3.0", "complete"))
        self.assertEqual(len(own["zones"]), 2)
        first = own["zones"][0]
        self.assertEqual((first["pass"], first["zone"], first["name"]), (1, 1, "island-road"))
        self.assertEqual(first["kelvaroq"]["fps_mean"], 40.0)
        self.assertEqual(first["ours"]["fps_mean"], 40.0)
        self.assertEqual(first["relative_difference"]["fps_mean"], 0.0)
        self.assertEqual(first["relative_difference"]["frames_over_100ms"], 0.0)
        self.assertEqual(own["overall"]["relative_difference"]["samples"], 0.0)
        self.assertEqual(own["fps_mean_of_zones"], {"kelvaroq": 30.0, "ours": 30.0, "relative_difference": 0.0})
        self.assertEqual(own["stats_check"]["exact"], True)
        self.assertEqual(own["stats_check"]["values_compared"], 2 * 11 + 11 + 1)
        self.assertEqual(own["stats_check"]["largest_relative_error"], 0.0)

        cross = results["cross_check"]
        self.assertTrue(cross["agree"])
        self.assertEqual(cross["swap_chain"], "0000012345678000")
        one = cross["zones"][0]
        # The engine stamps 0.3 ms after PresentMon; the present on the start mark therefore falls out of neither window.
        self.assertEqual((one["presentmon_presents"], one["kelvaroq_presents"], one["matched"]), (122, 122, 122))
        self.assertEqual((one["only_presentmon"], one["only_kelvaroq"]), (0, 0))
        self.assertEqual(one["stamp_offset_ms"], {"median": -0.3, "min": -0.3, "max": -0.3})
        self.assertEqual(one["frametime_difference_ms"], {"median_abs": 0.0, "p99_abs": 0.0, "max_abs": 0.0})
        self.assertEqual(one["fps_mean"]["relative_difference"], 0.0)
        self.assertEqual(results, self.results_file(run_dir))

    def test_presents_the_engine_did_not_count_are_noticed(self):
        run_dir, info = build_run(self.root, run_id="20261215T070000Z-kelvaroq-a", runner="kelvaroq", pid=None)
        add_kelvaroq_files(run_dir, info, drop_engine_rows=5, results=False)
        results = analyse.analyse_run(run_dir)
        self.assertNotIn("kelvaroq_own", results)
        cross = results["cross_check"]
        self.assertFalse(cross["agree"])
        one, two = cross["zones"]
        self.assertEqual((one["presentmon_presents"], one["kelvaroq_presents"]), (122, 117))
        self.assertEqual((one["matched"], one["only_presentmon"], one["only_kelvaroq"]), (117, 5, 0))
        self.assertFalse(one["agree"])
        self.assertTrue(two["agree"])

    def test_different_arithmetic_would_be_noticed(self):
        def tweak(own):
            own["zones"][1]["low_1pct_fps"] = 19.5
        run_dir, info = build_run(self.root, run_id="20261215T070000Z-kelvaroq-a", runner="kelvaroq", pid=None)
        add_kelvaroq_files(run_dir, info, tweak=tweak)
        check = analyse.analyse_run(run_dir)["kelvaroq_own"]["stats_check"]
        self.assertEqual(check["exact"], False)
        self.assertEqual(check["differences"], [{"scope": "zone 2", "figure": "low_1pct_fps", "ours": 20.0, "kelvaroq": 19.5}])
        self.assertAlmostEqual(check["largest_relative_error"], 0.5 / 19.5)

    def test_only_one_of_kelvaroqs_files(self):
        run_dir, info = build_run(self.root, run_id="20261215T070000Z-kelvaroq-a", runner="kelvaroq", pid=None)
        add_kelvaroq_files(run_dir, info, presents=False)
        results = analyse.analyse_run(run_dir)
        self.assertIn("kelvaroq_own", results)
        self.assertNotIn("stats_check", results["kelvaroq_own"])
        self.assertNotIn("cross_check", results)

    def test_kelvaroq_run_without_a_presentmon_capture(self):
        run_dir, info = build_run(self.root, run_id="20261215T070000Z-kelvaroq-a", runner="kelvaroq", pid=None,
                                  capture=False, capture_record=dict(GOOD_RECORD, csv_exists=False))
        add_kelvaroq_files(run_dir, info)
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["zones"], [])
        self.assertEqual(results["kelvaroq_own"]["zones"][0]["kelvaroq"]["fps_mean"], 40.0)
        self.assertIsNone(results["kelvaroq_own"]["zones"][0]["ours"]["fps_mean"])
        self.assertIsNone(results["kelvaroq_own"]["zones"][0]["relative_difference"]["fps_mean"])
        self.assertTrue(results["kelvaroq_own"]["stats_check"]["exact"])
        self.assertIsNone(results["cross_check"]["agree"])
        self.assertTrue(results["cross_check"]["notes"])

    def test_real_kelvaroq_runs_with_a_capture_made_from_their_own_frame_files(self):
        """Opt-in (RBENCH_REAL_DATA=<folder>): every complete Kelvaroq run folder found there by its content, given
        the PresentMon capture its own presents would have made, is analysed with Kelvaroq's own figures."""
        runs = [folder for folder in test_stats.kelvaroq_runs()
                if os.path.isfile(os.path.join(folder, "bench-plan.json"))]
        test_stats.skip_without_real_data(self, runs, "Kelvaroq run folders with a bench-plan.json")
        needed = ("scenario.jsonl", "results.json", "presents.csv", "bench-plan.json")
        used = 0
        for index, source in enumerate(runs):
            with open(os.path.join(source, "results.json"), encoding="utf-8-sig") as handle:
                if json.load(handle).get("status") != "complete":
                    continue
            with self.subTest(run=index):
                run_id = "20261101T%06dZ-kelvaroq-b" % index
                run_dir = os.path.join(self.root, run_id)
                os.makedirs(os.path.join(run_dir, "kelvaroq"))
                for name in needed:
                    shutil.copy(os.path.join(source, name), os.path.join(run_dir, "kelvaroq", name))
                with open(os.path.join(source, "bench-plan.json"), encoding="utf-8-sig") as handle:
                    plan = json.load(handle)
                parts = plan["route"]["parts"]
                passes = [{"pass": number + 1, "zone": item["zone"], "name": parts[item["zone"] - 1]["part"],
                           "seconds": parts[item["zone"] - 1]["seconds"], "measured": not item["warmup"]}
                          for number, item in enumerate(plan["passes"])]
                with open(os.path.join(source, "presents.csv"), encoding="utf-8-sig", newline="") as handle:
                    engine = [int(row["qpc_ticks"]) for row in csv.DictReader(handle)]
                # What PresentMon would have seen: the same presents, stamped 0.3 ms earlier, each within +-0.02 ms.
                generator = random.Random(1)
                write_capture(os.path.join(run_dir, "presentmon-frames.csv"),
                              [stamp - 3000 + generator.randint(-200, 200) for stamp in engine], pid=2900,
                              application="kelvaroq-engine.exe")
                with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
                    json.dump({"schema": "rbench-run-1", "id": run_id, "qpc_hz": HZ, "status": "complete",
                               "runner": {"name": "kelvaroq", "exe_name": "kelvaroq-engine.exe"}, "passes": passes,
                               "capture": GOOD_RECORD}, handle)
                results = analyse.analyse_run(run_dir)
                self.assertEqual(results["problems"], [])
                self.assertTrue(results["capture_health"]["ok"])
                measured = sorted(set(item["zone"] for item in passes if item["measured"]))
                self.assertEqual([z["zone"] for z in results["zones"]], measured)
                own = results["kelvaroq_own"]
                self.assertTrue(own["stats_check"]["exact"])
                self.assertEqual(own["stats_check"]["differences"], [])
                for item in own["zones"] + [own["overall"]]:
                    self.assertEqual(item["relative_difference"]["samples"], 0.0)
                    self.assertLess(abs(item["relative_difference"]["fps_mean"]), 1e-5)
                    self.assertLess(abs(item["relative_difference"]["frametime_p50_ms"]), 2e-3)
                cross = results["cross_check"]
                self.assertTrue(cross["agree"])
                for zone in cross["zones"]:
                    self.assertEqual(zone["presentmon_presents"], zone["kelvaroq_presents"])
                    self.assertEqual((zone["only_presentmon"], zone["only_kelvaroq"]), (0, 0))
                    self.assertAlmostEqual(zone["stamp_offset_ms"]["median"], -0.3, places=2)
                    self.assertLessEqual(zone["frametime_difference_ms"]["max_abs"], 0.0401)
                used += 1
        if not used:
            self.skipTest("no complete Kelvaroq run under %s" % test_stats.REAL_DATA)

if __name__ == "__main__":
    unittest.main()
