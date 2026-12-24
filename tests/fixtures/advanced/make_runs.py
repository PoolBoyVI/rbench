# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Makes constructed runs for the Advanced tab: what practice runs and the other fixtures cannot show.

Two builds of one runner that differ in speed, frames that never reached the screen, hitches, shaders being built
and a stall on the time line, stutters that are no spikes, a run that Compare would not rank with the others, a
six-zone run with a warm lap. Every value is made up: no figure is from a real PC, the runners are alder, birch and
spruce. Nothing this file makes is committed.

    python -I tests/fixtures/advanced/make_runs.py <folder> [--small]

    write(target, small=False)   the ten runs of RUNS below target (a runs folder); small leaves the six-zone run
                                 out. A run whose folder is there already is left as it is. Returns the ids made.
    write_small(target)          the two runs of SMALL_RUNS: two zones of 6 s each and a warm lap, made the same
                                 way and quick enough for a test's set-up. Returns their ids.
    write_run(target, run_id, build, spec, ...)   one run from a spec of its own (a test that needs another run).
    frames_of(passes, stamps)    an advcache.Frames made in memory, without any file.

A run folder gets run.json (rbench-run-2, with two clock pairs, the start's times, the capture's record, the memory
peaks, the job and the clock changes of the route), scenario.jsonl, presentmon-frames.csv, runner.log (a report of
the game every few seconds; hitch and stall lines stamped from the frames), harness.log, results.json (by
analyse.analyse_run), checks.json (the four checks of a clean flight and the two camera checks of every pass) and,
but for the runs of OLD_RUNS, memory.jsonl. The same seed gives the same files, byte for byte.

The helpers of tests/test_analyse.py and tests/fixtures/compare/make_fixtures.py are used as they are.
"""
import array
import datetime
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(os.path.dirname(HERE))
for _folder in (os.path.dirname(TESTS), TESTS, os.path.join(TESTS, "fixtures", "compare")):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)
sys.dont_write_bytecode = True

import make_fixtures  # noqa: E402
import test_analyse  # noqa: E402
from rbench import advcache, analyse, logcheck, scenario, stats  # noqa: E402

HZ = test_analyse.HZ
# zone: (name, planned seconds). The big set has the route's own lengths.
ZONES = {1: ("island-road", 60), 2: ("downtown", 60), 3: ("coast", 60), 4: ("port-road", 51), 5: ("house", 46),
         6: ("fast-drive", 172)}
SMALL_ZONES = {1: ("island-road", 6), 2: ("downtown", 6)}
# How long the parts of a run take (seconds), how often the game reports and how often the memory is read.
TIMES = {"load_s": 40.0, "teleport_s": 1.0, "warmup_s": 14.0, "tail_s": 3.0, "report_s": 5.0, "look_s": 2.0}
SMALL_TIMES = {"load_s": 4.0, "teleport_s": 0.2, "warmup_s": 1.4, "tail_s": 0.5, "report_s": 1.0, "look_s": 1.0}
CAPTURE_START = 500_000_000_000    # counter ticks at which every capture of this file starts
PROCESS_ID = 4242
# The second build of alder: run_record makes the first, then its build and the runner's version are replaced.
NEW_BUILD = {"version": "v1.1.0", "key": "rel-v1.1.0-1a1a1a1a", "label": "v1.1.0 (release, exe 1a1a1a1a)",
             "exe": "1a1a1a1a1a1a"}
BUILDS = {"alder": ("alder", None), "alder-new": ("alder", NEW_BUILD), "birch": ("birch", None),
          "spruce": ("spruce", None)}
MEMORY = {
    "alder": {"working_set_peak_mb": 9420.0, "private_peak_mb": 12310.0, "vram_peak_mb": 7350.0, "card_mb": 12288.0,
              "card_used_peak_mb": 8420.0},
    "alder-new": {"working_set_peak_mb": 9610.0, "private_peak_mb": 12480.0, "vram_peak_mb": 7810.0,
                  "card_mb": 12288.0, "card_used_peak_mb": 8870.0},
    "birch": {"working_set_peak_mb": 10240.0, "private_peak_mb": 13100.0, "vram_peak_mb": 8120.0, "card_mb": 12288.0,
              "card_used_peak_mb": 9050.0},
    "spruce": {"working_set_peak_mb": 11020.0, "private_peak_mb": 14200.0, "vram_peak_mb": 10950.0,
               "card_mb": 12288.0, "card_used_peak_mb": 11890.0}}
MEMORY_COLUMNS = ["qpc", "vram_mb", "card_used_mb", "ram_mb", "private_mb", "took_ms"]
# The run ids, the build each flew and what each shows.
RUNS = (
    ("20261201T100000Z-alder-a", "alder", "alder v1.0.0, repeat 1: about 58 fps, steady; frames of 38 to 45 ms that "
     "are stutters and no spikes; made before the memory readings were kept"),
    ("20261201T101000Z-alder-a", "alder", "alder v1.0.0, repeat 2: the same; no memory readings either"),
    ("20261201T102000Z-alder-a", "alder-new", "alder v1.1.0, repeat 1: 12 % faster; shaders are built in zone 2 of "
     "the measured lap (three hitches that waited for them, a stall, reports with shaders being built): invalid"),
    ("20261201T103000Z-alder-a", "alder-new", "alder v1.1.0, repeat 2: clean"),
    ("20261201T104000Z-birch-a", "birch", "birch, repeat 1: about 46 fps; from 40 to 46 s of zone 1 more than half "
     "of the frames never reached the screen, and rbench warned of a window over the game"),
    ("20261201T105000Z-birch-a", "birch", "birch, repeat 2: clean"),
    ("20261201T110000Z-spruce-a", "spruce", "spruce, repeat 1: about 39 fps, uneven, a frame of about 56 ms every "
     "7 s: stutters, no spikes; its camera checks could not be decided"),
    ("20261201T111000Z-spruce-a", "spruce", "spruce, repeat 2: the same, camera checks passed"),
    ("20261202T093000Z-alder-b", "alder-new", "alder v1.1.0 with another preset: Compare would not rank it with "
     "the runs above"),
    ("20261202T100000Z-alder-a", "alder-new", "alder v1.1.0, all six zones with the route's own lengths and a warm "
     "lap; shaders are built in the warm lap, not in the measured one"),
)
SMALL_RUNS = (
    ("20261203T100000Z-alder-a", "alder", "alder v1.0.0, two zones of 6 s and a warm lap: steady; a frame of 41 ms "
     "in zone 1 that is a stutter and no spike; no memory readings"),
    ("20261203T101000Z-alder-a", "alder-new", "alder v1.1.0, the same flight: faster; shaders are built in zone 2 "
     "of the measured lap (two hitches that waited for them, a stall, two reports with shaders being built): "
     "invalid; frames never shown from 4 to 5 s of zone 1"),
)
OLD_RUNS = ("20261201T100000Z-alder-a", "20261201T101000Z-alder-a", "20261203T100000Z-alder-a")
CAMERA_UNKNOWN = ("20261201T110000Z-spruce-a",)
WINDOW_WARNING = {"20261201T104000Z-birch-a": (3, 40.2, "a window of another program lies over the game: Notepad")}


def utc_of(created, seconds):
    base = datetime.datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ")
    return (base + datetime.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def plan(zones, warm, table=ZONES):
    """run.json's passes: the warm lap first when there is one, then the measured lap."""
    passes = []
    for measured in ([False, True] if warm else [True]):
        for zone in zones:
            passes.append({"pass": len(passes) + 1, "zone": zone, "name": table[zone][0], "seconds": table[zone][1],
                           "measured": measured})
    return passes


def events_of(passes, times=TIMES):
    """(the flight code's events in test_analyse's shape, {pass: (start, end)}): one pass after the other, each
    with the camera put at the zone's start, the wait before the flight and the flight."""
    clock = CAPTURE_START + int(times["load_s"] * HZ)
    events = [test_analyse.event("anchor", "player", clock)]
    windows = {}
    for entry in passes:
        events += [test_analyse.event("pass", str(entry["pass"]), clock),
                   test_analyse.event("setup", "teleport", clock + 1000)]
        clock += int(times["teleport_s"] * HZ)
        events.append(test_analyse.event("phase", "warmup", clock))
        clock += int(times["warmup_s"] * HZ)
        start, length = clock, int(entry["seconds"] * HZ)
        events += [test_analyse.event("phase", "flight", start),
                   test_analyse.event("checkpoint", "quarter", start + length // 4),
                   test_analyse.event("checkpoint", "half", start + length // 2),
                   test_analyse.event("checkpoint", "three_quarters", start + 3 * length // 4)]
        clock = start + length + test_analyse.WINDOW_EXTRA
        events.append(test_analyse.event("finish", "flyover", clock))
        windows[entry["pass"]] = (start, clock)
        clock += 10_000
    events.append(test_analyse.event("finish", "session", clock + 60_000))
    return events, windows


def stamps_of(passes, windows, end, spec, generator):
    """(the present stamps of the whole capture, the stamps never shown, the long frames made). Inside a pass:
    base_ms with jitter and a slow swell, and what spec["marks"][(zone, measured)] asks for: "long" (one long
    frame that begins at a second), "slow" (a stretch that is slower as a whole), "never_shown" (a stretch in
    which a share of the frames never reached the screen)."""
    stamps, never, long_frames = [], [], []
    stamp = CAPTURE_START + 200_000
    order = sorted((windows[entry["pass"]], entry["pass"], entry) for entry in passes)
    index = 0
    while stamp <= end:
        while index < len(order) and stamp > order[index][0][1]:
            index += 1
        inside = index < len(order) and order[index][0][0] <= stamp <= order[index][0][1]
        if not inside:
            # Loading, the camera's move and the wait before a flight: about 33 frames a second.
            step_ms = 30.0 * (1 + generator.uniform(-0.2, 0.2))
            stamp += int(step_ms * HZ / 1000)
            stamps.append(stamp)
            continue
        (start, _finish), _number, entry = order[index]
        marks = spec["marks"].get((entry["zone"], entry["measured"]), {})
        seconds = (stamp - start) / HZ
        swell = 1 + spec.get("swell", 0.03) * math.sin(seconds / 9.0 + entry["zone"])
        step_ms = spec["base_ms"] * swell * (1 + generator.uniform(-spec["jitter"], spec["jitter"]))
        for at, value in marks.get("long", ()):
            if seconds <= at < seconds + step_ms / 1000.0:
                step_ms = value
                long_frames.append((entry["pass"], entry["zone"], entry["measured"], at, value))
        for first, last, factor in marks.get("slow", ()):
            if first <= seconds < last:
                step_ms *= factor
        stamp += int(step_ms * HZ / 1000)
        stamps.append(stamp)
        for first, last, share in marks.get("never_shown", ()):
            if first <= (stamp - start) / HZ < last and generator.random() < share:
                never.append(stamp)
    return stamps, set(never), long_frames


def log_text(record, created, stamps, windows, passes, long_frames, spec, prefix, times=TIMES):
    """runner.log in the line forms logcheck reads, each line on the run's own clock: a report of the game every
    times["report_s"] seconds, a hitch line for every constructed long frame of 50 ms or more (stamped when the
    long interval ended), and the stall lines of spec["stalls"]."""
    origin = record["clock_sync"][0]

    def stamp_of(ticks):
        return utc_of(created, (ticks - origin["qpc"]) / HZ)
    lines = []
    by_pass = {entry["pass"]: entry for entry in passes}
    being_built = spec.get("builds", {})          # {(zone, measured): [(from s, to s, how many)]}
    every = int(times["report_s"] * HZ)
    position = 0
    tick = stamps[0] + every
    while tick <= stamps[-1]:
        count = 0
        while position < len(stamps) and stamps[position] <= tick:
            position += 1
            count += 1
        fps = count / times["report_s"]
        being_made = 0
        for number, (start, finish) in windows.items():
            entry = by_pass[number]
            if start <= tick <= finish:
                for begin, until, made in being_built.get((entry["zone"], entry["measured"]), ()):
                    if begin <= (tick - start) / HZ <= until:
                        being_made = made
        lines.append((tick, "%s  INFO %s_gpu::host: %.1f fps, %.1f ms/frame (6.7 ms preparing: copies 0.0 ms 0.0 MB; "
                      "0.0 ms on the GPU; 0.0 ms copying back 0.0 MB), 11 draws/frame; dropped per frame: 0 without "
                      "a host pipeline (%d being made), 0 indirect executions"
                      % (stamp_of(tick), prefix, fps, 1000.0 / fps if fps else 0.0, being_made)))
        tick += every
    for number, zone, measured, at, value in long_frames:
        if value < 50.0:
            continue
        start = windows[number][0]
        ended = next(stamp for stamp in stamps if stamp > start + int(at * HZ))     # the present that ended it
        waited = spec.get("hitch_wait", {}).get((zone, measured, at), 0.0)
        lines.append((ended, "%s  WARN %s_gpu::host: hitch: frame interval exceeded threshold dt_ms=%.1f "
                      "present_ms=0.4 dlssfg_ms=0.0 prep_ms=%.1f pre_prep_ms=0.3 gpu_wait_ms=0.0 thin_wait_ms=0.0 "
                      "reflex_ms=0.0 frame_wait_ms=0.0 heapfeed_ms=0.4 pso_wait_ms=%.1f copies_ms=0.0 copies_mb=0.00 "
                      "copyback_ms=0.0 copyback_mb=0.00 draws=16 making=%d"
                      % (stamp_of(ended), prefix, value, value * 0.9, waited, 1 if waited else 0)))
    for (zone, measured), items in spec.get("stalls", {}).items():
        for number, entry in by_pass.items():
            if entry["zone"] == zone and entry["measured"] == measured:
                for at, ms in items:
                    ticks = windows[number][0] + int(at * HZ)
                    lines.append((ticks, "%s  INFO %s_gpu::pipeline::make: pipeline: stall on draw/dispatch ms=%d "
                                  "kind=\"graphics_no_depth\" rts=1 made_here=true frame=13665 being_made=3 "
                                  "shaders=[]" % (stamp_of(ticks), prefix, ms)))
    lines.sort()
    return "\n".join(text for _, text in lines) + "\n"


def memory_text(peaks, passes, windows, times=TIMES):
    """(memory.jsonl whole, how many readings): the head, then one reading every times["look_s"] seconds of every
    measured flight. The values climb towards the run's peaks and never pass them."""
    every = times["look_s"]
    head = {"schema": "rbench-memory-1", "qpc_hz": HZ, "every_s": every, "card_mb": peaks["card_mb"],
            "columns": MEMORY_COLUMNS}
    measured = [entry for entry in passes if entry["measured"]]
    total = sum(int(entry["seconds"] // every) + 1 for entry in measured)
    lines, index = [json.dumps(head, separators=(",", ":"))], 0
    for entry in measured:
        start, end = windows[entry["pass"]]
        tick = start + 50_000                           # the first reading comes 5 ms after the flight's start mark
        while tick < end:
            share = (index + 1) / total
            video = peaks["vram_peak_mb"] - 380.0 * (1 - share) + 24.0 * math.sin(index / 3.0) - 24.0
            card = video + (peaks["card_used_peak_mb"] - peaks["vram_peak_mb"])
            ram = peaks["working_set_peak_mb"] - 260.0 * (1 - share) ** 2
            private = peaks["private_peak_mb"] - 300.0 * (1 - share) ** 2
            if index == total - 1:
                video, card, ram, private = (peaks["vram_peak_mb"], peaks["card_used_peak_mb"],
                                             peaks["working_set_peak_mb"], peaks["private_peak_mb"])
            lines.append(json.dumps([tick, round(min(video, peaks["vram_peak_mb"]), 1),
                                     round(min(card, peaks["card_used_peak_mb"]), 1), round(ram, 1),
                                     round(private, 1), round(2.1 + (index % 5) * 0.2, 1)], separators=(",", ":")))
            tick += int(every * HZ) + 21_000 + (index % 5) * 2_000        # the pause, and the reading's own time
            index += 1
    return "\n".join(lines) + "\n", index


def harness_text(record, passes, windows, warning=None):
    """harness.log: "[seconds] text" with one decimal, counted from just before the capture's start. Its lines can
    be placed in time. warning: (pass, second into the flight, text) for one WARNING line."""
    timeline = record["timeline_qpc"]
    zero = timeline["capture_started"] - 1_000_000
    runner = record["runner"]
    rows = [(timeline["capture_started"], "capture started for %s" % runner["exe_name"]),
            (timeline["runner_started"], "runner started: process %d, C:\\work\\hosts\\%s-shvi\\%s run game.exe "
             "--execute" % (runner["process_id"], runner["name"], runner["exe_name"])),
            (timeline["hook_ready"], "hook ready (shvi)"),
            (timeline["first_event"], "plugin anchored: the game is in the world (6 accept(s) sent)")]
    for entry in passes:
        start, end = windows[entry["pass"]]
        label = "pass %d zone %d %s" % (entry["pass"], entry["zone"], entry["name"])
        length = end - start
        rows += [(start, "%s: flight started" % label), (start + length // 4, "%s: quarter" % label),
                 (start + length // 2, "%s: half" % label), (start + 3 * length // 4, "%s: three quarters" % label),
                 (end, "%s: flight finished (%.2f s)" % (label, length / HZ))]
        if warning and warning[0] == entry["pass"]:
            rows.append((start + int(warning[1] * HZ), "WARNING %s: %s" % (label, warning[2])))
    rows.append((timeline["finished"], "session finished"))
    rows.sort()
    # 30 ms: how late the harness notices a thing.
    return "".join("[%7.1f] %s\n" % ((ticks - zero + 300_000) / HZ, text) for ticks, text in rows)


def clock_env(passes):
    """run.json's env keys for the route's clock changes: half way through zones 1 to 5, and at 30, 60 and 90 s
    of zone 6, as the reference route has them."""
    env = {}
    for entry in passes:
        prefix = "BENCHMARK_P%d_" % entry["pass"]
        env[prefix + "FLIGHT_HOUR"] = "12"
        env[prefix + "FLIGHT_HOUR_AFTER_HALF"] = "12" if entry["zone"] == 6 else "22"
        if entry["zone"] == 6:
            env[prefix + "FLIGHT_HOUR_CHANGES"] = "30000:22;60000:12;90000:22"
    return env


def camera_checks(passes, status="pass"):
    """The two camera checks of every pass, as checks.json holds them."""
    words = {"pass": "the camera was on the route", "unknown": "the camera's path was not recorded"}[status]
    out = []
    for entry in passes:
        for name, expected in (("camera.track", "on the route's path"),
                               ("camera.timing", "each quarter a quarter of the zone's seconds")):
            out.append({"id": name, "scope": "pass:%d" % entry["pass"], "status": status, "expected": expected,
                        "observed": "" if status == "unknown" else expected, "evidence": "constructed: " + words})
    return out


def write_run(target, run_id, build, spec, zones=(1, 2), warm=True, preset="a", repeat=None,
              job="J20261201T100000Z", seed=1, table=ZONES, times=TIMES):
    """Write one run folder below target; returns (the folder, what was made: rows, never_shown, long_frames, fps,
    verdict, bytes of the frame file, readings). spec: base_ms, jitter, swell, marks, builds, stalls, hitch_wait,
    memory (the peaks)."""
    generator = random.Random(seed)
    created = "%s-%s-%sT%s:%s:%sZ" % (run_id[:4], run_id[4:6], run_id[6:8], run_id[9:11], run_id[11:13],
                                      run_id[13:15])
    run_dir = os.path.join(target, run_id)
    os.makedirs(run_dir)
    passes = plan(zones, warm, table)
    events, windows = events_of(passes, times)
    end = events[-1]["qpc_ticks"] + int(times["tail_s"] * HZ)
    stamps, never, long_frames = stamps_of(passes, windows, end, spec, generator)
    wanted = sum(len(spec["marks"].get((entry["zone"], entry["measured"]), {}).get("long", ())) for entry in passes)
    if len(long_frames) != wanted:
        # A frame inside a slow stretch can end after the second a long frame was to begin at.
        raise ValueError("%s: %d of %d long frames were made: move one, or take another seed"
                         % (run_id, len(long_frames), wanted))
    with open(os.path.join(run_dir, "scenario.jsonl"), "wb") as handle:
        handle.write(("\n".join(json.dumps(item, separators=(",", ":")) for item in events) + "\n").encode("utf-8"))
    runner_name, new_build = BUILDS[build]
    test_analyse.write_capture(os.path.join(run_dir, "presentmon-frames.csv"), stamps, pid=PROCESS_ID,
                               application=runner_name + ".exe",
                               dropped=(lambda stamp: stamp in never) if never else None)
    record = make_fixtures.run_record(run_id, runner_name, preset=preset, repeat=repeat, created=created, warm=warm)
    if new_build:
        record["build"] = {"key": new_build["key"], "kind": "release", "label": new_build["label"],
                           "exe_sha256": new_build["exe"]}
        record["runner"].update(version=new_build["version"], exe_sha256=new_build["exe"])
    record["route"]["zones"] = list(zones)
    record["passes"] = passes
    record["env"] = clock_env(passes)
    record["qpc_hz"] = HZ
    record["runner"]["process_id"] = PROCESS_ID
    record["job"] = {"id": job, "index": 1, "of": 1, "repeat": repeat}
    record["clock_sync"] = [{"qpc": CAPTURE_START - HZ, "utc": utc_of(created, 0.0)},
                            {"qpc": end + HZ, "utc": utc_of(created, (end + HZ - (CAPTURE_START - HZ)) / HZ)}]
    record["timeline_qpc"] = {"capture_started": CAPTURE_START, "runner_started": CAPTURE_START + 20_000,
                              "hook_ready": CAPTURE_START + int(min(3.0, times["load_s"] / 2) * HZ),
                              "first_event": events[0]["qpc_ticks"], "finished": events[-1]["qpc_ticks"],
                              "runner_exited": events[-1]["qpc_ticks"] + int(min(2.0, times["tail_s"]) * HZ)}
    record["capture"] = dict(test_analyse.GOOD_RECORD, backend="direct")
    looks_text, looks = memory_text(spec["memory"], passes, windows, times)
    record["memory"] = dict(spec["memory"], samples=looks)
    record["label"] = "constructed"
    make_fixtures.write_json(os.path.join(run_dir, "run.json"), record)
    with open(os.path.join(run_dir, "runner.log"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(log_text(record, created, stamps, windows, passes, long_frames, spec,
                              record["runner"]["name"], times))
    with open(os.path.join(run_dir, "harness.log"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(harness_text(record, passes, windows, WINDOW_WARNING.get(run_id)))
    if run_id not in OLD_RUNS:
        with open(os.path.join(run_dir, "memory.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(looks_text)
    results = analyse.analyse_run(run_dir)
    checks = make_fixtures.checks_record(run_id)
    log = logcheck.read_log(os.path.join(run_dir, "runner.log"))
    checks["checks"].extend(logcheck.cleanliness(log, record["runner"], scenario.windows(events, passes),
                                                 logcheck.Clock(record)))
    checks["checks"].extend(camera_checks(passes, "unknown" if run_id in CAMERA_UNKNOWN else "pass"))
    statuses = [check["status"] for check in checks["checks"]]
    checks["verdict"] = "invalid" if "fail" in statuses else ("valid_with_warnings" if "warn" in statuses else "valid")
    make_fixtures.write_json(os.path.join(run_dir, "checks.json"), checks)
    return run_dir, {"rows": len(stamps), "never_shown": len(never), "long_frames": long_frames,
                     "fps": results["fps_mean_of_zones"], "verdict": checks["verdict"], "readings": looks,
                     "bytes": os.path.getsize(os.path.join(run_dir, "presentmon-frames.csv"))}


# ---------------------------------------------------------------- the two sets

def clock_frames(zones, measured, value, table=ZONES):
    """The marks of the long frames the route's clock changes cost: one half way through zones 1 to 5, three in
    zone 6."""
    marks = {}
    for zone in zones:
        times = [30.0, 60.0, 90.0] if zone == 6 else [table[zone][1] / 2.0]
        marks[(zone, measured)] = {"long": [(at, value) for at in times]}
    return marks


def specs():
    """(run id, build, spec, options of write_run) of every run of RUNS, in that order."""
    out = []
    # alder v1.0.0, two repeats: frames of 38 to 45 ms are stutters by the rule and no spikes.
    for repeat, run_id, base in ((1, RUNS[0][0], 17.2), (2, RUNS[1][0], 17.3)):
        marks = clock_frames((1, 2), True, 92.0)
        marks[(1, True)]["long"] += [(12.4, 41.0), (47.9, 38.5)]
        marks[(2, True)]["long"] += [(8.2, 44.0)]
        out.append((run_id, "alder", {"base_ms": base, "jitter": 0.06, "marks": marks, "memory": MEMORY["alder"]},
                    {"repeat": repeat, "seed": 10 + repeat}))
    # alder v1.1.0: repeat 1 builds shaders in zone 2 of the measured lap, so its check of a clean flight fails.
    marks = clock_frames((1, 2), True, 88.0)
    marks[(2, True)]["long"] += [(21.3, 120.0), (24.8, 85.0), (27.1, 140.0)]
    marks[(2, True)]["slow"] = [(20.0, 30.0, 1.25)]
    out.append((RUNS[2][0], "alder-new",
                {"base_ms": 15.35, "jitter": 0.06, "marks": marks, "memory": MEMORY["alder-new"],
                 "builds": {(2, True): [(19.0, 31.0, 14)]}, "stalls": {(2, True): [(25.6, 54)]},
                 "hitch_wait": {(2, True, 21.3): 96.0, (2, True, 24.8): 60.5, (2, True, 27.1): 118.0}},
                {"repeat": 1, "seed": 21}))
    out.append((RUNS[3][0], "alder-new",
                {"base_ms": 15.3, "jitter": 0.06, "marks": clock_frames((1, 2), True, 86.0),
                 "memory": MEMORY["alder-new"]}, {"repeat": 2, "seed": 22}))
    # birch: in repeat 1 more than half of the frames of 40 to 46 s of zone 1 never reached the screen.
    marks = clock_frames((1, 2), True, 95.0)
    marks[(1, True)]["never_shown"] = [(40.0, 46.0, 0.55)]
    out.append((RUNS[4][0], "birch", {"base_ms": 21.7, "jitter": 0.05, "marks": marks, "memory": MEMORY["birch"]},
                {"repeat": 1, "seed": 31}))
    out.append((RUNS[5][0], "birch",
                {"base_ms": 21.6, "jitter": 0.05, "marks": clock_frames((1, 2), True, 97.0),
                 "memory": MEMORY["birch"]}, {"repeat": 2, "seed": 32}))
    # spruce: uneven (jitter 14 %), and a frame of about 56 ms every 7 s: a stutter each, none a spike.
    for repeat, run_id in ((1, RUNS[6][0]), (2, RUNS[7][0])):
        marks = clock_frames((1, 2), True, 110.0)
        for zone in (1, 2):
            marks[(zone, True)]["long"] += [(float(at), 56.0) for at in range(4, 60, 7)]
        out.append((run_id, "spruce", {"base_ms": 25.6, "jitter": 0.14, "swell": 0.08, "marks": marks,
                                       "memory": MEMORY["spruce"]}, {"repeat": repeat, "seed": 40 + repeat}))
    # Another preset: a field that blocks a ranking differs.
    out.append((RUNS[8][0], "alder-new",
                {"base_ms": 11.9, "jitter": 0.06, "marks": clock_frames((1, 2), True, 70.0),
                 "memory": MEMORY["alder-new"]},
                {"repeat": 1, "seed": 51, "preset": "b", "job": "J20261202T093000Z"}))
    # All six zones and a warm lap; shaders are built in the warm lap only.
    six = (1, 2, 3, 4, 5, 6)
    marks = clock_frames(six, True, 84.0)
    marks.update(clock_frames(six, False, 150.0))
    marks[(6, False)]["long"] += [(5.5, 210.0), (9.0, 180.0), (41.0, 95.0)]
    out.append((RUNS[9][0], "alder-new",
                {"base_ms": 15.3, "jitter": 0.06, "marks": marks, "memory": MEMORY["alder-new"],
                 "builds": {(zone, False): [(0.0, 20.0, 40 - 5 * zone)] for zone in six},
                 "hitch_wait": {(6, False, 5.5): 190.0, (6, False, 9.0): 150.0}},
                {"repeat": 1, "seed": 61, "zones": six, "job": "J20261202T100000Z"}))
    return out


def small_specs():
    """(run id, build, spec, options) of the two runs of SMALL_RUNS: the things of the big set on zones of 6 s."""
    options = {"table": SMALL_ZONES, "times": SMALL_TIMES, "job": "J20261203T100000Z"}
    marks = clock_frames((1, 2), True, 92.0, SMALL_ZONES)
    marks[(1, True)]["long"] += [(1.4, 41.0)]
    old = (SMALL_RUNS[0][0], "alder", {"base_ms": 17.2, "jitter": 0.06, "marks": marks, "memory": MEMORY["alder"]},
           dict(options, repeat=1, seed=71))
    marks = clock_frames((1, 2), True, 88.0, SMALL_ZONES)
    marks[(2, True)]["long"] += [(1.3, 120.0), (2.2, 140.0)]
    marks[(2, True)]["slow"] = [(1.0, 2.8, 1.25)]
    marks[(1, True)]["never_shown"] = [(4.0, 5.0, 0.55)]
    new = (SMALL_RUNS[1][0], "alder-new",
           {"base_ms": 15.35, "jitter": 0.06, "marks": marks, "memory": MEMORY["alder-new"],
            "builds": {(2, True): [(0.8, 2.9, 14)]}, "stalls": {(2, True): [(1.8, 54)]},
            "hitch_wait": {(2, True, 1.3): 96.0, (2, True, 2.2): 118.0}}, dict(options, repeat=1, seed=72))
    return [old, new]


def _write(target, found):
    os.makedirs(target, exist_ok=True)
    made = []
    for run_id, build, spec, options in found:
        if os.path.exists(os.path.join(target, run_id)):
            continue
        write_run(target, run_id, build, spec, **options)
        made.append(run_id)
    return made


def write(target, small=False):
    """Write the runs of RUNS below target (a runs folder); small leaves the six-zone run out. A run whose folder
    is there already is left as it is. Returns the ids of the runs made."""
    return _write(target, [item for item in specs() if not (small and item[3].get("zones"))])


def write_small(target):
    """Write the two runs of SMALL_RUNS below target; returns their ids."""
    return _write(target, small_specs())


# ---------------------------------------------------------------- frames in memory

def frames_of(passes, stamps, hz=HZ, never=()):
    """An advcache.Frames made in memory, as advcache.frames_from makes it from a run's files.

    passes: one per pass, a dict with "start_qpc" and "end_qpc" and, when they matter, "pass" (else 1, 2, ...),
    "zone" (else the pass's number), "name", "measured" (else True), "seconds", "checkpoints_qpc"; or a pair
    (start_qpc, end_qpc). stamps: the presents' stamps, ascending. never: the stamps whose present was never shown.

    The figures of each pass are worked out here a second, plain way, not by advcache's own code: a test
    (tests/test_advcache.py) holds the two together, so a change of a figure shows in both or fails."""
    qpc = array.array("q", stamps)
    unseen = set(never)
    flags = bytes(bytearray(1 if stamp in unseen else 0 for stamp in qpc))
    entries = []
    for number, given in enumerate(passes, 1):
        if not isinstance(given, dict):
            given = {"start_qpc": given[0], "end_qpc": given[1]}
        start, end = given["start_qpc"], given["end_qpc"]
        lo, hi = stats.window_bounds(qpc, start, end)
        times = [(qpc[index] - qpc[index - 1]) * 1000.0 / hz for index in range(lo + 1, hi)]
        entry = {"pass": given.get("pass", number), "zone": given.get("zone", given.get("pass", number)),
                 "name": given.get("name") or "", "measured": bool(given.get("measured", True)),
                 "seconds": given.get("seconds"), "start_qpc": start, "end_qpc": end,
                 "checkpoints_qpc": list(given.get("checkpoints_qpc") or []), "lo": lo, "hi": hi,
                 "frames": len(times), "presents": hi - lo, "never_shown": sum(flags[lo:hi]), "median_ms": None,
                 "p25_ms": None, "p50_ms": None, "p75_ms": None, "unevenness_pct": None, "stutters": None,
                 "stutter_lost_ms": None, "stutter_longest_ms": None, "stutter_over_ms": None,
                 "spark_ms": [None] * advcache.SPARK_POINTS, "worst": []}
        if times:
            ordered = sorted(times)
            middle = stats.median(ordered)
            stutters = [value for value in times if stats.is_stutter(value, middle)]
            twelfths = [[] for _ in range(advcache.SPARK_POINTS)]
            for index, value in zip(range(lo + 1, hi), times):
                place = (qpc[index] - start) * advcache.SPARK_POINTS // max(1, end - start)
                twelfths[min(advcache.SPARK_POINTS - 1, place)].append(value)
            longest = sorted(range(len(times)), key=lambda place: (-times[place], place))[:advcache.WORST_KEPT]
            entry.update(
                median_ms=middle, p25_ms=stats.nearest_rank(ordered, 0.25), p50_ms=stats.nearest_rank(ordered, 0.5),
                p75_ms=stats.nearest_rank(ordered, 0.75), unevenness_pct=stats.unevenness_pct(ordered),
                stutters=len(stutters), stutter_lost_ms=stats.naive_sum(value - middle for value in stutters),
                stutter_longest_ms=max(stutters) if stutters else None,
                stutter_over_ms=stats.stutter_over_ms(middle),
                spark_ms=[round(stats.nearest_rank(sorted(values), 0.5), 2) if values else None
                          for values in twelfths],
                worst=[[round((qpc[lo + 1 + place] - start) / hz, 3), round(times[place], 3)] for place in longest])
        entries.append(entry)
    plan_passes = [[entry["pass"], entry["zone"], entry["name"], entry["seconds"], entry["measured"]]
                   for entry in entries]
    header = {"schema": advcache.SCHEMA, "run": "made-in-memory", "made_by": "tests", "made_from": {
                  "frames": None, "events": None,
                  "plan": {"process_id": PROCESS_ID, "qpc_hz": hz, "passes": plan_passes}},
              "figures": advcache.FIGURES, "reader": "memory", "usable": True, "problems": [], "qpc_hz": hz,
              "frames": len(qpc), "first_qpc": qpc[0] if len(qpc) else None,
              "last_qpc": qpc[-1] if len(qpc) else None, "passes": entries}
    return advcache.Frames(header, qpc, flags)


def main(argv):
    import time
    names = [item for item in argv if not item.startswith("--")]
    if len(names) != 1:
        print("usage: python -I tests/fixtures/advanced/make_runs.py <folder> [--small]", file=sys.stderr)
        return 2
    started = time.perf_counter()
    made = write(names[0], "--small" in argv)
    size = sum(os.path.getsize(os.path.join(root, name)) for root, _dirs, files in os.walk(names[0])
               for name in files)
    print("%d runs made, the folder holds %.1f MB, %.1f s" % (len(made), size / 1e6, time.perf_counter() - started))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
