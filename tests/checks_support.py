# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Support for the tests of the checks: the fixtures, a small route, and synthetic run folders.

The constructed runner logs in tests\\fixtures describe one synthetic run: the harness's clock
pair is taken at 06:14:58 UTC, pass 1 flies zone 1 from 06:17:00 for 60 s and pass 2 flies
zone 2 from 06:18:15.2 for 60 s. Everything here is built on that timeline.

The folders the logs name (the work folder, the hosts, the smoke runs' ids) are read from the
fixtures themselves, so the run records here always name the same folders as the logs.
"""
import hashlib
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import camcheck, datadir, display, logcheck, presets, runners, virage  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
QPC_HZ = 10000000
SYNC_UTC = "2026-12-15T06:14:58.000000Z"
SYNC_QPC = 2000000000000
END_UTC = "2026-12-15T06:19:20.000000Z"
FLIGHTS = {1: ("2026-12-15T06:17:00.000000Z", (15.04, 30.09, 45.08, 60.04)),
           2: ("2026-12-15T06:18:15.200000Z", (15.05, 30.11, 45.06, 60.05))}
CAMERA_HEADER = "seconds,x,y,z,route_error_m,route_yaw_deg,camera_yaw,camera_yaw_error"
PROFILE = "larp-generic"
PREFIX = runners.PRACTICE_PREFIXES
DISPLAY = "3840x2160@60"
SESSION = "rbench_pm_frames"
# Library runners (design 7.3.3): (environment prefix, display name).
LIBRARY_RUNNERS = {"my-alder": ("LARP", "alder (my fork)"), "tequila": ("TEQUILA", "tequila")}


def prefix_of(runner):
    """The environment prefix of a runner of these tests: a practice runner's or a library runner's; else None."""
    return LIBRARY_RUNNERS[runner][0] if runner in LIBRARY_RUNNERS else PREFIX.get(runner)


def fixture_bytes(name):
    with open(os.path.join(FIXTURES, name), "rb") as handle:
        return handle.read()


def fixture_text(name):
    return fixture_bytes(name).decode("utf-8")


def _work_root():
    """The work folder the constructed logs name (their hosts and run folders lie below it)."""
    found = re.search(r"folder=(\S+)\\hosts\\alder-shvi\\shader-replace", fixture_text("alder-preset-a.log"))
    return found.group(1)


WORK_ROOT = _work_root()


def qpc_of(utc_text, plus_seconds=0.0):
    """The counter value of a UTC stamp on the synthetic run's clock."""
    micro = logcheck.parse_utc(utc_text) - logcheck.parse_utc(SYNC_UTC)
    return SYNC_QPC + micro * (QPC_HZ // 1000000) + int(round(plus_seconds * QPC_HZ))


def stamp(utc_text, plus_seconds=0.0):
    """A log time stamp `plus_seconds` after a UTC stamp, in the runners' format."""
    micro = logcheck.parse_utc(utc_text) + int(round(plus_seconds * 1e6))
    whole, rest = divmod(micro, 1000000)
    return logcheck.format_utc(whole * 1000000)[:19] + ".%06dZ" % rest


def synthetic_route():
    """Two zones in the route file's own form: a straight one and a way-point one, 60 s each. The straight one has
    both start points of the route file: A after a save, A_new_game (0.085 m lower) after a new game."""
    waypoints = []
    for index in range(121):
        path_s = index * 0.5
        x = 100.0 + 4.0 * path_s
        y = 200.0 + 30.0 * math.sin(path_s / 9.0)
        z = 20.0 + 0.02 * path_s
        yaw = math.degrees(math.atan2(-4.0, 30.0 / 9.0 * math.cos(path_s / 9.0)))
        waypoints.append([path_s, path_s, round(x, 3), round(y, 3), round(z, 3), -6.0, round(yaw, 3)])
    return {
        "route": "synthetic",
        "checker": {"suggested_tolerances": dict(camcheck.DEFAULT_TOLERANCES)},
        "zones": [
            {"index": 1, "name": "island-road", "duration_s": 60,
             "position": {"model": "linear", "T": 60, "A": [-6322.322, -6898.066, 19.047],
                          "B": [-6031.066, -6969.968, 17.61], "A_new_game": [-6322.322, -6898.066, 18.962]},
             "orientation": {"model": "constant", "yaw_deg": -103.867}},
            {"index": 2, "name": "downtown", "duration_s": 60,
             "position": {"model": "catmull_rom_path", "T": 60, "waypoints": waypoints},
             "orientation": {"model": "waypoints"}},
        ],
    }


def camera_rows(zone, lag=0.033, step=1.02, speed=1.0, offset=(0.0, 0.0, 0.0), offset_between=None,
                stall=None, yaw_error=0.0, stop_at=None, start=None):
    """Camera samples as the plugin would log them: (seconds, (x, y, z), yaw).

    speed scales the camera's clock, offset moves samples sideways (inside offset_between
    seconds only, when given), stall = (from, to) freezes the camera for that span.
    start: how the game started, "save" (also None) or "new_game": a straight zone is flown from that start's point.
    """
    track = camcheck.Track(zone, start)
    seconds = track.seconds
    times = []
    t = 1.0
    while t < seconds:
        times.append(t)
        t += step
    times.append(seconds + 0.05)
    rows = []
    for t in times:
        if stop_at is not None and t > stop_at:
            break
        shown = (t - lag) * speed
        if stall and stall[0] <= shown:
            shown = stall[0] if shown < stall[1] else shown
        point = track.position(shown)
        if offset_between is None or offset_between[0] <= t <= offset_between[1]:
            point = tuple(value + shift for value, shift in zip(point, offset))
        rows.append((t, point, math.remainder(track.yaw(shown) + yaw_error, 360.0)))
    return rows


def write_camera_csv(path, rows):
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(CAMERA_HEADER + "\n")
        for seconds, point, yaw in rows:
            handle.write("%.3f,%.4f,%.4f,%.4f,%.2f,%.2f,%.2f,%.2f\n" % (seconds, point[0], point[1], point[2], 0.0, yaw, yaw, 0.0))


def event_lines(passes, drop=()):
    """scenario.jsonl lines for the passes, in the plugin's format. drop: (pass, event name) pairs to leave out."""
    lines = []

    def add(event, name, ticks, **more):
        record = {"event": event, "name": name, "qpc_ticks": ticks, "qpc_hz": QPC_HZ, "position": [0.0, 0.0, 0.0],
                  "yaw_deg": 0.0, "hour": 12}
        record.update(more)
        lines.append(json.dumps(record, separators=(",", ":")))

    first = FLIGHTS[passes[0]["pass"]][0]
    add("anchor", "player", qpc_of(first, -15.2))
    for item in passes:
        number = item["pass"]
        flight, marks = FLIGHTS[number]
        add("pass", str(number), qpc_of(flight, -15.15))
        add("setup", "teleport", qpc_of(flight, -15.15))
        add("phase", "warmup", qpc_of(flight, -14.02))
        add("phase", "flight", qpc_of(flight), weather_hash=1475689573)
        for name, at in zip(("quarter", "half", "three_quarters"), marks):
            if (number, name) not in drop:
                add("checkpoint", name, qpc_of(flight, at))
        if (number, "finish") not in drop:
            add("finish", "flyover", qpc_of(flight, marks[3]))
    last = passes[-1]["pass"]
    if (last, "finish") not in drop:
        add("finish", "session", qpc_of(FLIGHTS[last][0], FLIGHTS[last][1][3] + 0.006))
    return lines


def windows(passes=None):
    """The windows scenario.windows would give for the synthetic passes."""
    out = []
    for item in passes or default_passes():
        flight, marks = FLIGHTS[item["pass"]]
        out.append({"pass": item["pass"], "zone": item["zone"], "name": item["name"], "measured": item["measured"],
                    "start_qpc": qpc_of(flight), "end_qpc": qpc_of(flight, marks[3]), "qpc_hz": QPC_HZ,
                    "checkpoints_qpc": [qpc_of(flight, at) for at in marks[:3]]})
    return out


def default_passes():
    return [{"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": True},
            {"pass": 2, "zone": 2, "name": "downtown", "seconds": 60, "measured": True}]


def display_record(start="open", end=None):
    """run.json display_state: the stand-in states of display.fake_state at the start and the end."""
    return {"start": display.fake_state(start, "start"), "end": display.fake_state(end or start, "end")}


def run_record(runner, preset_name, passes=None, schema="rbench-run-1"):
    """run.json of the synthetic run (specification 7.1). runner: alder, birch, spruce, or a library
    runner of LIBRARY_RUNNERS; schema rbench-run-2 adds the fields design 7.3.3b names (a library runner always
    gets them)."""
    if runner in LIBRARY_RUNNERS:
        schema = "rbench-run-2"
    prefix = prefix_of(runner)
    display_name = LIBRARY_RUNNERS[runner][1] if runner in LIBRARY_RUNNERS else runner
    preset = presets.load_preset(preset_name)
    run_id = "20261215T061500Z-%s-%s" % (runner, preset_name)
    record = {
        "schema": "rbench-run-1", "tool_version": "0.1.0", "id": run_id, "created_utc": "2026-12-15T06:15:00Z", "label": "",
        "runner": {"name": runner, "exe_name": runner + ".exe", "version": "test", "process_id": 4242},
        "preset": {"name": preset_name, "sha256": preset["sha256"]},
        "route": {"name": "synthetic", "sha256": "0" * 64, "zones": [1, 2], "warm_lap": False},
        "provider": "shvi", "input": "keys",
        "passes": passes or default_passes(),
        "qpc_hz": QPC_HZ,
        "clock_sync": [{"qpc": SYNC_QPC, "utc": SYNC_UTC}, {"qpc": qpc_of(END_UTC), "utc": END_UTC}],
        "command": [], "env": {}, "vendor": {},
        "machine": {"gpu": "test", "driver": "0", "display": DISPLAY, "on_battery": False, "power_plan": "x", "quiet": True},
        "display_state": display_record(),
        "timeline_qpc": {}, "status": "complete", "failure": None, "flags": [],
        "capture": {"tool": "PresentMon 2.6.1", "session": SESSION, "csv": "presentmon-frames.csv",
                    "capture_exit": 0, "stop_exit": 0, "events_lost": 0, "buffers_lost": 0, "realtime_buffers_lost": 0,
                    "stderr": "", "csv_exists": True},
    }
    if prefix:
        host = "%s\\hosts\\%s-shvi" % (WORK_ROOT, runner)
        env = dict(presets.runner_env(preset, runner, prefix))
        env.update({
            prefix + "_DATA_DIR": "%s\\runs\\%s\\data" % (WORK_ROOT, run_id),
            prefix + "_CACHE_DIR": "D:\\cache\\%s" % runner,
            prefix + "_SHADER_REPLACE": host + "\\shader-replace",
            prefix + "_DLSS_PATH": host + "\\dlss",
            prefix + "_STREAMLINE_DIR": host + "\\streamline",
            "BENCHMARK_PASS_COUNT": "2", "RBENCH_PROXY": "1",
        })
        record["env"] = env
    if schema == "rbench-run-2":
        record_v2(record, runner, prefix, display_name)
    return record


def record_v2(record, runner, prefix, display_name):
    """The fields rbench-run-2 adds (design 7.3.3b), as the harness writes them for a runner."""
    record["schema"] = "rbench-run-2"
    record["runner"].update({"display_name": display_name, "profile": PROFILE,
                             "prefix": prefix, "generic": True, "integrity": "medium",
                             "rights_setting": "standard", "nvprofile": "set"})
    record["build"] = {"key": "rel-v1.0.0-0a0a0a0a", "kind": "release", "label": "v1.0.0 (release, exe 0a0a0a0a)",
                       "repo": None, "tag": "v1.0.0", "commit": None, "exe_sha256": "0a0a0a0a", "toolchain": None}
    record["hook_pack"] = {"version": 1, "provider": "shvi", "hook_sha256": "d0d0d0d0",
                           "plugin_sha256": "e0e0e0e0", "natives_sha256": None}
    record["save"] = {"kind": "own", "sha256": "5a7e00000001", "snapshot": "S1"}
    record["route"]["fingerprint"] = "a1b2c3d4e5f60718"
    record["machine"]["gpu_vendor"] = "nvidia"
    record["job"] = {"id": "J20261215T061500Z", "index": 1, "of": 1, "repeat": 1}
    record["capture"]["backend"] = "direct"
    record["settings_generic"] = {"checked_against_exe": True, "dropped": []}
    return record


def results_record(run, share=0.01):
    """results.json of the synthetic run (specification 7.2), with the fields the checks read."""
    zones = []
    for item in run["passes"]:
        if not item["measured"]:
            continue
        flight, marks = FLIGHTS[item["pass"]]
        zones.append({"pass": item["pass"], "zone": item["zone"], "name": item["name"],
                      "window_qpc": [qpc_of(flight), qpc_of(flight, marks[3])], "window_s": marks[3], "samples": 1800,
                      "fps_mean": 30.0,
                      "diagnostics": {"dropped_share": 0.0, "present_modes": ["Hardware: Independent Flip"],
                                      "allows_tearing": [1], "frame_interval_share": share}})
    return {"schema": "rbench-results-1", "run": run["id"], "zones": zones, "overall": {}, "fps_mean_of_zones": 30.0,
            "capture_health": {"rows": 9000, "swap_chains": 1, "qpc_monotonic": True, "ms_between_presents_consistent": True,
                               "covers_first_marker": True, "covers_last_marker": True, "events_lost": 0}}


def write_json(path, value):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, indent=1)


# A synthetic settings profile container (not the player's): where a run's data folder keeps it.
CONTAINER = "saves/0009000000000001/00000000-0000-0000-0000-00007952987a/SettingsProfileSettings~0123456789abcdef"


def write_container(title_dir, version="v1"):
    """A synthetic settings profile container below a title folder; returns run.json's profile_container record."""
    folder = os.path.join(title_dir, *CONTAINER.split("/"))
    os.makedirs(os.path.join(folder, version), exist_ok=True)
    for name, data in (("0", b"synthetic payload"), ("1", b"synthetic header"), ("manifest", b"synthetic manifest")):
        with open(os.path.join(folder, version, name), "wb") as handle:
            handle.write(data)
    files = getattr(datadir, "container_files", None) or datadir._container_files
    files = files(folder)
    return {"in_place": True, "container": CONTAINER, "name": os.path.basename(folder), "versions": [version],
            "files": len(files), "sha256": datadir.digest(files), "manifest_match": True, "source": "synthetic"}


def write_settings_ini(folder, runner, preset):
    """The data folder's settings.ini as the harness writes it for every run."""
    from rbench import settings_ini
    title = os.path.join(folder, "data", "7952987A")
    os.makedirs(title, exist_ok=True)
    settings_ini.write_settings(preset, runner, os.path.join(title, "settings.ini"))


def library_log(runner, preset_name):
    """The constructed log of a library runner: alder's, with its own environment prefix and its own host and
    run folders (the run's id carries the runner's id)."""
    prefix = LIBRARY_RUNNERS[runner][0]
    named = "alder"
    text = fixture_text("%s-preset-%s.log" % (named, preset_name)).replace(PREFIX[named] + "_", prefix + "_")
    for folder in ("\\hosts\\%s-shvi\\", "T061500Z-%s-" + preset_name + "\\", "\\cache\\%s\\"):
        text = text.replace(folder % named, folder % runner)
    return text


def make_run(folder, runner="alder", preset_name="a", log=None, passes=None, results=True, cameras=True, route=None,
             schema="rbench-run-1", start=None):
    """Write a complete synthetic run folder of a runner of the family and return its run.json dict.

    start: the camera files are flown from this start's point ("save", also None, or "new_game"). Only the camera
    files follow it: the record written here is a save start's."""
    route = route or synthetic_route()
    run = run_record(runner, preset_name, passes, schema)
    run["profile_container"] = write_container(os.path.join(folder, "data", "7952987A"))
    write_settings_ini(folder, runner, presets.load_preset(preset_name))
    write_json(os.path.join(folder, "run.json"), run)
    if log is None:
        log = library_log(runner, preset_name) if runner in LIBRARY_RUNNERS else \
            fixture_text("%s-preset-%s.log" % (runner, preset_name))
    if log is not False:
        with open(os.path.join(folder, "runner.log"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(log)
    with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(event_lines(run["passes"])) + "\n")
    if cameras:
        for item in run["passes"]:
            write_camera_csv(os.path.join(folder, "p%d-flight-camera.csv" % item["pass"]),
                             camera_rows(camcheck.zone_of(route, item["zone"]), start=start))
    if results:
        write_json(os.path.join(folder, "results.json"), results_record(run))
    return run


# ---- a run that started as a new game, flown by VIrage's flight file (no run of rbench has made one yet: the
# record, the files and the lines below are what the settled design and the trial of 2026-12-23 say they will be)

FLIGHT_FILE_VERSION = "0.7.3"
_RULES = virage.START_RULES[FLIGHT_FILE_VERSION]
_STEPS = dict(_RULES["steps"])
# The lines of a good start in the order every trial flight printed them: the marker, the table's piece and a
# constructed rest (the file's own lines are longer). The first one's rest holds the other start's words, as the
# file's own line does: only virage-loaded.txt may be read for them.
FLIGHT_FILE_LINES = (
    "%s %s (constructed rest: no %s)" % (_RULES["marker"], _STEPS["patching"], _RULES["loaded_other_text"]),
    "%s %s and more, constructed" % (_RULES["marker"], _STEPS["boot"]),
    "%s %s" % (_RULES["marker"], _STEPS["tick"]),
    "%s %s" % (_RULES["marker"], _RULES["prologue"]),
    "%s %s 30 ticks, constructed rest" % (_RULES["marker"], _STEPS["flyover"]),
)
# A made-up file in the place of the flight file: only its hash counts here.
FLIGHT_FILE_BYTES = b"a constructed file in the place of VIrage's flight file\n"
FLIGHT_FILE_SHA256 = hashlib.sha256(FLIGHT_FILE_BYTES).hexdigest()
GAME_EXE = "D:\\Games\\title\\game.exe"


def run_folder_of(run):
    """The folder a synthetic run's record names as its own (its files in a test lie in a temporary folder)."""
    return "%s\\runs\\%s" % (WORK_ROOT, run["id"])


def proxy_lines(path, loaded=True, older=False):
    """The proxy's lines about the file it was told to load (proxy/worker.c), each with the counter value the
    proxy writes in front. older: a proxy from before the load-only mode, which looks for a start function named
    "-", finds none and leaves the file loaded."""
    lines = ["2000000040000 hook: loading %s" % path]
    if not loaded:
        return lines + ["2000000050000 hook: not loaded, LoadLibraryExW error 126"]
    if older:
        return lines + ["2000000050000 hook: loaded at 0x7FFEB1830000",
                        "2000000050100 hook: not started, no export -, GetProcAddress error 127"]
    return lines + ["2000000050000 hook: loaded at 0x7FFEB1830000, no start call asked"]


def with_flight_file_lines(log, lines=FLIGHT_FILE_LINES):
    """A runner's log with the flight file's lines in it: the first after the runner's line that the game's image
    is mapped, each next one a runner line later (the two write to the same output)."""
    out, waiting = [], None
    for text in log.split("\n"):
        out.append(text)
        if waiting is None and runners.MAPPED_MARKER in text:
            waiting = list(lines)
        if waiting:
            out.append(waiting.pop(0))
    # A log that ends early, or has no such line of the runner: the lines not placed yet stand at its end.
    return "\n".join(out + (list(lines) if waiting is None else waiting))


def new_game_record(run, digest=FLIGHT_FILE_SHA256, size=len(FLIGHT_FILE_BYTES), version=FLIGHT_FILE_VERSION,
                    practice=False):
    """Make an rbench-run-2 record the record of a run that started as a new game: no save (and no hash of one),
    flown by the flight file `version` whose copy in the run has the SHA-256 `digest`, which is also the pinned
    one. practice: as practice mode records it (no file, so no hash). Returns the same dict."""
    folder = run_folder_of(run)
    run.update(provider="virage", input="none", input_presses={"accepts": None, "nudges": None})
    run["save"] = {"kind": "none", "start": "new_game", "sha256": None, "snapshot": None, "slots_before": []}
    flight = {"version": version, "sha256": digest, "pinned_sha256": digest, "bytes": size, "commit": "c0ffee0"}
    if practice:
        flight = {"version": version, "sha256": None, "pinned_sha256": None, "bytes": None, "commit": None,
                  "fake": True}
    run["hook_pack"] = {"version": None, "provider": "virage", "hook_sha256": None if practice else digest,
                        "plugin_sha256": None, "flight_file": flight}
    run["route"]["fingerprint"] = "b2c3d4e5f6071829"
    run.setdefault("env", {}).update({
        "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": "%s\\virage\\virage.dll" % folder, "RBENCH_HOOK_ENTRY": "-",
        "RBENCH_PROXY_LOG": "%s\\proxy.log" % folder, "VIRAGE_FLIGHT": "1", "BENCHMARK_BOOT_FALLBACK": "1",
        "BENCHMARK_GAME_EXE": GAME_EXE, "BENCHMARK_RUN_DIR": folder, "BENCHMARK_SCENARIO_STARTUP_TIMEOUT": "1800"})
    return run


def make_new_game_run(folder, runner="alder", preset_name="a", route=None, lines=FLIGHT_FILE_LINES, proxy=None,
                      loaded=None, change=None, cameras="new_game"):
    """A synthetic run folder shaped like the trial's: the record of a new game, the copy of the flight file in
    virage\\, proxy.log, virage-loaded.txt, the flight file's lines in runner.log, a data folder without a save,
    and camera files flown from the new game's start point. Returns its run.json dict.

    lines, proxy (the lines of proxy.log) and loaded (the text of virage-loaded.txt) replace what the trial had;
    False for proxy or loaded leaves that file out. change(run) edits the record before it is written; cameras
    names the start the camera files are flown from."""
    run = make_run(folder, runner, preset_name, route=route, schema="rbench-run-2", start=cameras)
    new_game_record(run)
    staged = run["env"]["RBENCH_HOOK_DLL"]
    if change is not None:
        change(run)
    write_json(os.path.join(folder, "run.json"), run)
    os.makedirs(os.path.join(folder, virage.STAGED_FOLDER))
    with open(os.path.join(folder, virage.STAGED_FOLDER, virage.STAGED_NAME), "wb") as handle:
        handle.write(FLIGHT_FILE_BYTES)
    rules = virage.START_RULES[FLIGHT_FILE_VERSION]
    if proxy is None:
        proxy = proxy_lines(staged)
    if proxy is not False:
        with open(os.path.join(folder, "proxy.log"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write("2000000000000 proxy: constructed first line\n" + "\n".join(proxy) + "\n")
    if loaded is not False:
        with open(os.path.join(folder, rules["loaded_file"]), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(rules["loaded_text"] if loaded is None else loaded)
    path = os.path.join(folder, "runner.log")
    with open(path, "r", encoding="utf-8") as handle:
        log = handle.read()
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(with_flight_file_lines(log, lines))
    return run


def by_id(checks, scope=None):
    """The entries of a checks list as {id: entry}, for one scope when given."""
    return {item["id"]: item for item in checks if scope is None or item["scope"] == scope}


def statuses(checks, scope=None):
    return {item["id"]: item["status"] for item in checks if scope is None or item["scope"] == scope}


# The smoke runs of the three runners (one zone each), as excerpted into the constructed fixtures. Their run id,
# host folder and clock pair are read from the fixtures, so these records name what the logs name: the id and the
# folders from the log's settings and shader-replace lines; the clock from the flight's start, whose counter value
# is in the scenario file and whose UTC time (to the millisecond) is in the log's first line. The pair is moved to
# the log's first timed line, which changes no conversion.
SMOKE_NAMES = {"alder": "alder-0.7.4-smoke", "birch": "birch-1.1.0-smoke", "spruce": "spruce-2.7-smoke"}


def _smoke_record(runner):
    from rbench import scenario
    name = SMOKE_NAMES[runner]
    log = fixture_text(name + ".log")
    run_id = re.search(r"\\runs\\([^\\\s]+)\\data\\7952987A\\settings\.ini", log).group(1)
    host = re.search(r"folder=(\S+)\\shader-replace", log).group(1)
    flight_utc = re.search(r"flight \(UTC on its clock\): (\S+?Z) to ", log).group(1)
    events = scenario.read_events(os.path.join(FIXTURES, name + "-scenario.jsonl"))
    flight = next(item for item in events if item.get("event") == "phase" and item.get("name") == "flight")
    first = re.search(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z) ", log, re.M).group(1)
    first_us = logcheck.parse_utc(first) // 1000 * 1000
    ticks = flight["qpc_ticks"] - (logcheck.parse_utc(flight_utc) - first_us) * (QPC_HZ // 1000000)
    return {"id": run_id, "name": name, "clock": (ticks, logcheck.format_utc(first_us)), "host": host}


SMOKE = {runner: _smoke_record(runner) for runner in SMOKE_NAMES}
SMOKE_PASSES = [{"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}]


SMOKE_UNSET = ("display_mode", "upscaler_sharpening", "texture_detail", "gamma", "decoration_resolution_shift",
               "grass_lod", "shadow_alpha_tinted_shadows", "vehicle_hd_count", "manual_mip_bias")


def smoke_preset():
    """Preset a as the smoke runs had it: no display_mode, upscaler_sharpening or texture_detail key, and
    none of the six title settings the presets pin since (they ran before the research)."""
    preset = presets.load_preset("a")
    preset["settings"] = {key: value for key, value in preset["settings"].items() if key not in SMOKE_UNSET}
    expect = dict(preset["expect"])
    expect.pop("title_settings", None)
    preset["expect"] = expect
    return preset


def smoke_env(runner):
    """The runner variables the smoke script set (its env.json, without the plugin's and the proxy's)."""
    item = SMOKE[runner]
    prefix = PREFIX[runner]
    env = {
        prefix + "_DATA_DIR": "%s\\runs\\%s\\data" % (WORK_ROOT, item["id"]),
        prefix + "_CACHE_DIR": "D:\\cache\\%s" % runner,
        prefix + "_SHADER_REPLACE": item["host"] + "\\shader-replace",
        prefix + "_DLSS_PATH": item["host"] + "\\dlss",
        prefix + "_STREAMLINE_DIR": item["host"] + "\\streamline",
        prefix + "_RESOLUTION": "3840x2160",
        prefix + "_DLSS_PRESET": "K",
        prefix + "_INPUT_SCRIPT": "%s\\runs\\%s\\input-script.txt" % (WORK_ROOT, item["id"]),
        "BENCHMARK_PASS_COUNT": "1", "RBENCH_PROXY": "1",
    }
    return env


def smoke_run_record(runner, preset_name="a"):
    """run.json for a smoke run: the harness did not exist yet, so this is what it would have written."""
    item = SMOKE[runner]
    preset = presets.load_preset(preset_name)
    qpc, utc = item["clock"]
    return {
        "schema": "rbench-run-1", "tool_version": "0.1.0", "id": item["id"], "created_utc": utc[:19] + "Z",
        "label": "smoke", "runner": {"name": runner, "exe_name": runner + ".exe", "version": "smoke", "process_id": 0},
        "preset": {"name": preset_name, "sha256": preset["sha256"]},
        "route": {"name": "virage-reference", "sha256": "", "zones": [1], "warm_lap": False},
        "provider": "shvi", "input": "script", "passes": [dict(item) for item in SMOKE_PASSES],
        "qpc_hz": QPC_HZ, "clock_sync": [{"qpc": qpc, "utc": utc}],
        "command": [], "env": smoke_env(runner), "vendor": {},
        "machine": {"quiet": True, "on_battery": False}, "timeline_qpc": {}, "status": "complete", "failure": None,
        "flags": [], "capture": {},
        # The smoke runs copied no settings profile container.
        "profile_container": {"in_place": False, "reason": "the smoke script copied no settings profile container"},
    }


def smoke_events(runner):
    from rbench import scenario
    return scenario.read_events(os.path.join(FIXTURES, SMOKE[runner]["name"] + "-scenario.jsonl"))


def smoke_windows(runner):
    from rbench import scenario
    return scenario.windows(smoke_events(runner), SMOKE_PASSES)


def make_smoke_run(folder, runner, preset_name="a"):
    """A run folder from the smoke fixtures of one runner; returns its run.json dict."""
    item = SMOKE[runner]
    run = smoke_run_record(runner, preset_name)
    write_json(os.path.join(folder, "run.json"), run)
    # The smoke script wrote settings.ini with the preset-a-like keys of smoke_preset(); none sets taa.
    write_settings_ini(folder, runner, smoke_preset())
    for suffix, target in ((".log", "runner.log"), ("-scenario.jsonl", "scenario.jsonl"),
                           ("-p1-flight-camera.csv", "p1-flight-camera.csv")):
        with open(os.path.join(FIXTURES, item["name"] + suffix), "rb") as source:
            data = source.read()
        with open(os.path.join(folder, target), "wb") as handle:
            handle.write(data)
    return run
