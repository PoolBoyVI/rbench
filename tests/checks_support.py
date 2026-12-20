# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Support for the tests of the checks: the fixtures, a small route, and synthetic run folders.

The constructed runner logs in tests\\fixtures describe one synthetic run: the harness's clock
pair is taken at 06:14:58 UTC, pass 1 flies zone 1 from 06:17:00 for 60 s and pass 2 flies
zone 2 from 06:18:15.2 for 60 s. Everything here is built on that timeline.

The folders the logs name (the work folder, the hosts, the smoke runs' ids) are read from the
fixtures themselves, so the run records here always name the same folders as the logs.
"""
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import camcheck, datadir, display, gamesettings, logcheck, presets  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")
QPC_HZ = 10000000
SYNC_UTC = "2026-12-15T06:14:58.000000Z"
SYNC_QPC = 2000000000000
END_UTC = "2026-12-15T06:19:20.000000Z"
FLIGHTS = {1: ("2026-12-15T06:17:00.000000Z", (15.04, 30.09, 45.08, 60.04)),
           2: ("2026-12-15T06:18:15.200000Z", (15.05, 30.11, 45.06, 60.05))}
CAMERA_HEADER = "seconds,x,y,z,route_error_m,route_yaw_deg,camera_yaw,camera_yaw_error"
PREFIX = presets.PREFIXES
DISPLAY = "3840x2160@60"
SESSION = "rbench_pm_frames"
ENGINE_ID = "0a1b2c3d4e5f"
# Library runners for the profile-dispatch tests (design 7.3.3): (profile, prefix, display name).
LIBRARY_RUNNERS = {"my-alder": ("alder", "LARP", "alder (my fork)"), "tequila": ("larp-generic", "TEQUILA", "tequila")}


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
    """Two zones in the route file's own form: a straight one and a way-point one, 60 s each."""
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
             "position": {"model": "linear", "T": 60, "A": [-6322.322, -6898.066, 19.047], "B": [-6031.066, -6969.968, 17.61]},
             "orientation": {"model": "constant", "yaw_deg": -103.867}},
            {"index": 2, "name": "downtown", "duration_s": 60,
             "position": {"model": "catmull_rom_path", "T": 60, "waypoints": waypoints},
             "orientation": {"model": "waypoints"}},
        ],
    }


def camera_rows(zone, lag=0.033, step=1.02, speed=1.0, offset=(0.0, 0.0, 0.0), offset_between=None,
                stall=None, yaw_error=0.0, stop_at=None):
    """Camera samples as the plugin would log them: (seconds, (x, y, z), yaw).

    speed scales the camera's clock, offset moves samples sideways (inside offset_between
    seconds only, when given), stall = (from, to) freezes the camera for that span.
    """
    track = camcheck.Track(zone)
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
    """run.json of the synthetic run (specification 7.1). runner: alder, birch, spruce, hawthorn, or a library
    runner of LIBRARY_RUNNERS; schema rbench-run-2 adds the fields design 7.3.3b names (a library runner always
    gets them)."""
    if runner in LIBRARY_RUNNERS:
        schema = "rbench-run-2"
    profile, prefix, display_name = LIBRARY_RUNNERS.get(runner, (runner, PREFIX.get(runner), runner))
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
        env = dict(presets.runner_env(preset, profile, prefix))
        env.update({
            prefix + "_DATA_DIR": "%s\\runs\\%s\\data" % (WORK_ROOT, run_id),
            prefix + "_CACHE_DIR": "D:\\cache\\%s" % runner,
            prefix + "_SHADER_REPLACE": host + "\\shader-replace",
            prefix + "_DLSS_PATH": host + "\\dlss",
            prefix + "_STREAMLINE_DIR": host + "\\streamline",
            "BENCHMARK_PASS_COUNT": "2", "RBENCH_PROXY": "1",
        })
        record["env"] = env
    else:
        record["provider"] = record["input"] = "hawthorn"
    if schema == "rbench-run-2":
        record_v2(record, runner, profile, prefix, display_name)
    return record


def record_v2(record, runner, profile, prefix, display_name):
    """The fields rbench-run-2 adds (design 7.3.3b), as the harness writes them for a library runner."""
    record["schema"] = "rbench-run-2"
    hawthorn = runner == "hawthorn"
    record["runner"].update({"display_name": display_name, "profile": None if hawthorn else profile,
                             "prefix": prefix, "generic": profile == "larp-generic", "integrity": "medium",
                             "rights_setting": "standard", "nvprofile": "set"})
    record["build"] = ({"key": None, "kind": "hawthorn", "label": "Hawthorn"} if hawthorn else
                       {"key": "rel-v1.0.0-0a0a0a0a", "kind": "release", "label": "v1.0.0 (release, exe 0a0a0a0a)",
                        "repo": None, "tag": "v1.0.0", "commit": None, "exe_sha256": "0a0a0a0a", "toolchain": None})
    record["hook_pack"] = ({"hawthorn_own": True} if hawthorn else
                           {"version": 1, "provider": "shvi", "hawthorn_own": False, "hook_sha256": "d0d0d0d0",
                            "plugin_sha256": "e0e0e0e0", "natives_sha256": None})
    record["save"] = {"kind": "hawthorn-bundled" if hawthorn else "own", "sha256": "5a7e00000001", "snapshot": "S1"}
    record["route"]["fingerprint"] = "a1b2c3d4e5f60718"
    record["machine"]["gpu_vendor"] = "nvidia"
    record["job"] = {"id": "J20261215T061500Z", "index": 1, "of": 1, "repeat": 1, "parity": None}
    record["capture"]["backend"] = "direct"
    if profile == "larp-generic":
        record["flags"].append("generic_profile")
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


def session_log(preset):
    """Hawthorn's session.log of a run of the preset: the engine's settings lines (format of its real ones)."""
    block = presets.hawthorn_plan(preset)["set"]
    block.pop("frame_rate_cap", None)
    own = gamesettings.SERIES_X
    put = ["%s %s (the title's %s)" % (key, value, own[key]) for key, value in block.items() if key in own]
    return ("console        Xbox Series X\n"
            "settings       C:\\work\\hawthorn\\run\\data\\7952987A\\settings.ini: %d of 101 options set: %s\n"
            "settings       the title's first settings apply: ours put in: %s\n"
            "2026-12-15T06:15:31.044243Z  INFO hawthorn_hle::settings: settings: title temporal AA requested=2.0 "
            "effective=1.0\n"
            % (len(block), ", ".join("%s=%s" % item for item in block.items()), ", ".join(put)))


def write_settings_ini(folder, runner, preset):
    """The data folder's settings.ini as the harness writes it for every run of a source runner."""
    from rbench import settings_ini
    title = os.path.join(folder, "data", "7952987A")
    os.makedirs(title, exist_ok=True)
    settings_ini.write_settings(preset, runner, os.path.join(title, "settings.ini"))


def library_log(runner, preset_name):
    """The constructed log of a library runner: its profile's runner's log, with its own environment prefix and
    its own host and run folders (the run's id carries the runner's id)."""
    profile, prefix, _name = LIBRARY_RUNNERS[runner]
    named = "alder" if profile == "larp-generic" else profile
    text = fixture_text("%s-preset-%s.log" % (named, preset_name)).replace(PREFIX[named] + "_", prefix + "_")
    for folder in ("\\hosts\\%s-shvi\\", "T061500Z-%s-" + preset_name + "\\", "\\cache\\%s\\"):
        text = text.replace(folder % named, folder % runner)
    return text


def make_run(folder, runner="alder", preset_name="a", log=None, passes=None, results=True, cameras=True, route=None,
             schema="rbench-run-1"):
    """Write a complete synthetic run folder of a runner of the family and return its run.json dict."""
    route = route or synthetic_route()
    run = run_record(runner, preset_name, passes, schema)
    run["profile_container"] = write_container(os.path.join(folder, "data", "7952987A"))
    profile = LIBRARY_RUNNERS.get(runner, (runner,))[0]
    write_settings_ini(folder, profile, presets.load_preset(preset_name))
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
                             camera_rows(camcheck.zone_of(route, item["zone"])))
    if results:
        write_json(os.path.join(folder, "results.json"), results_record(run))
    return run


def make_hawthorn_run(folder, preset_name="b", engine_log=None, bench=None, generated=0, compiled=0, route=None,
                      session=True, schema="rbench-run-1"):
    """Write a synthetic run folder shaped as the Hawthorn adapter leaves it and return its run.json dict."""
    route = route or synthetic_route()
    run = run_record("hawthorn", preset_name, schema=schema)
    run["profile_container"] = {"in_place": True, "source": "the launcher runner's run folder", "name": "SettingsProfileSettings~x",
                                "container": CONTAINER, "versions": ["v8"], "files": 3, "sha256": "a" * 64,
                                "vendor_sha256": "a" * 64, "same_as_vendor": True}
    write_json(os.path.join(folder, "run.json"), run)
    inner = os.path.join(folder, "hawthorn")
    os.makedirs(inner, exist_ok=True)
    write_json(os.path.join(inner, "capabilities.json"),
               {"format": "hawthorn-capabilities", "title_own": {"console": "series-x", "values": gamesettings.SERIES_X}})
    if session:
        with open(os.path.join(inner, "session.log"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(session_log(presets.load_preset(preset_name)))
    settings = {"started_utc": "2026-12-15T06:15:00.0000000Z", "launcher": "0.3.0", "engine": ENGINE_ID,
                "console": "series-x", "resolution": "3840x2160", "upscaler": "off", "upscaler_mode": None,
                "frame_generation": "off", "frame_multiplier": None, "ray_tracing": "dxr", "reflex": "off",
                "frame_rate_cap": 0, "pure": True, "save": "bundled", "route": "virage-reference", "standard": None}
    if preset_name == "a":
        settings.update({"upscaler": "dlss", "upscaler_mode": "quality", "frame_rate_cap": 60})
    settings.update(bench or {})
    write_json(os.path.join(inner, "bench-settings.json"), settings)
    write_json(os.path.join(inner, "results.json"),
               {"format": "hawthorn-virage-results", "version": 2, "status": "complete", "failure": None,
                "settings": settings, "observed": {"compiled_pipelines": compiled}})
    with open(os.path.join(inner, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(event_lines(run["passes"])) + "\n")
    with open(os.path.join(inner, "presents.csv"), "w", encoding="ascii", newline="\n") as handle:
        handle.write("qpc_ticks,qpc_hz,swap_chain,generated,gpu_busy_ms,cpu_busy_ms,card_wait_unsent_ms,card_wait_sent_ms\n")
        for index in range(400):
            handle.write("%d,%d,0000012345678000,%d,,,,\n" % (SYNC_QPC + index * 333333, QPC_HZ, 1 if index < generated else 0))
    with open(os.path.join(inner, "frames.csv"), "w", encoding="ascii", newline="\n") as handle:
        handle.write("elapsed_seconds,qpc_ticks,qpc_hz,swap_chain,frametime_ms,pass,phase,generated\n")
        for index in range(200):
            handle.write("%.6f,%d,%d,0000012345678000,33.3,1,flight_1,0\n" % (index / 30.0, SYNC_QPC + index * 333333, QPC_HZ))
    for item in run["passes"]:
        write_camera_csv(os.path.join(inner, "p%d-flight-camera.csv" % item["pass"]),
                         camera_rows(camcheck.zone_of(route, item["zone"])))
    if engine_log is not None:
        with open(os.path.join(inner, "engine.log"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(engine_log)
    write_json(os.path.join(folder, "results.json"), results_record(run))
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
    if runner == "spruce":
        env["SPRUCE_FULLSCREEN"] = "1"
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
