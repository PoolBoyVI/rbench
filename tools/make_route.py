# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Write routes/virage-reference.route.json from VIrage's own track files (design 3.11, 7.3.13).

    python -I tools/make_route.py --source <VIrage clone> [--commit 67c564ae...]
    python -I tools/make_route.py --source <folder with tracks\...> --commit <sha> --plugin-lines <json>

Everything the flight plugin receives (the zone settings and the way-point text) comes from VIrage's track:
`tracks/virage-reference.toml` and the zone tracks it includes, read with tomllib and turned into the plugin's
settings exactly as VIrage's own runner does (`track_config.read_track` and `record.pass_environment` at the
commit named in the file). The camera model `rbench.camcheck` needs is derived from the source of VIrage's flight
plugin at commit 53730c2 (`plugins/benchmark_flyover.cpp`); the source lines it rests on are checked, so a
regeneration against another plugin revision fails instead of writing a wrong model. A straight zone gets two
start points: one for a flight from a save and one for a flight that VIrage's flight file starts as a new game,
where the game puts the character at another height.

--source        a git clone of VIrage (the files are read at --commit with `git show`), or a plain folder that
                holds the track files under tracks\ (as tests/fixtures/virage does)
--commit        the VIrage commit the track files are taken from (default: the one rbench's route uses)
--plugin-commit the plugin commit whose source lines are checked (git clone only; default 53730c2...)
--plugin-lines  for a plain folder: a JSON file with the plugin's source lines (tests/fixtures/virage/
                camera-53730c2.json, written by --write-plugin-lines from a clone)
--out           where the route goes (default routes/virage-reference.route.json beside this tool)
--generated-utc the time stamp to write (default: now)
--allow-changes write even when the flight inputs differ from the file at --out (they decide which runs can
                be compared; change them deliberately)
--print         write the route to standard output instead of --out

Standard library only; runs on Python 3.12 and later. Nothing in the written file comes from a measurement
of this PC: the two measured constants, START_READBACK_DZ_M and START_READBACK_DZ_NEW_GAME_M, come from rbench's
own flights and from the trial flights of a new game.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import posixpath
import re
import subprocess
import sys
import tomllib

ROUTE_NAME = "virage-reference"
TRACK_FILE = "tracks/virage-reference.toml"
VIRAGE_REPOSITORY = "https://github.com/VIrage-bench/VIrage"
VIRAGE_COMMIT = "67c564ae59797324b91905f79396ffd505b72144"
VIRAGE_LICENSE = "MIT"
VIRAGE_COPYRIGHT = "Copyright (c) 2026 The VIrage Team"
PLUGIN_COMMIT = "53730c25f7a895fe4cdf76bc2b76a7814ff3f3a5"
NOTICE_FILE = "routes/LICENSE-VIrage.txt"

# rbench's short zone names (the run records and the reports use them), by VIrage zone track.
ZONE_NAMES = {
    "abismo-key-road": "island-road",
    "vice-city-downtown-1": "downtown",
    "atlantic-coast": "coast",
    "port-gellhorn-road": "port-road",
    "jason-house": "house",
    "fast-drive": "fast-drive",
}

# The camera's eye above a route point when the plugin flies a straight route (benchmark_flyover.cpp:591).
EYE_DZ_M = 0.6
# The player's read-back z minus FLIGHT_START z: the plugin replaces the first route point by the player's
# read-back position after the warm-up (benchmark_flyover.cpp:537). The title places the character this much
# above the teleport target. Measured with rbench's own flights (zone 1 camera files of three runners:
# first row z - 0.6 - FLIGHT_START z); live step 9 of the design measures it again under the hook pack.
START_READBACK_DZ_M = 1.027
START_READBACK_PROVENANCE = ("measured with rbench's own flights: the camera files of zone 1 flown by alder, birch and "
                             "spruce fit FLIGHT_START + (0, 0, %.3f + %.1f) within 0.0001 m; re-measured in the "
                             "design's live step 9 (first camera row z - %.1f - FLIGHT_START z) and updated when it "
                             "differs by more than 0.01 m" % (START_READBACK_DZ_M, EYE_DZ_M, EYE_DZ_M))
# The same height when the game was started as a new game (VIrage's flight file, no save): the character then stands
# lower. A constant of its own and not the save value less a difference, so that measuring the save value again
# cannot move it. The provenance keeps the figures it was computed from, and says how good they are.
NEW_GAME_MEASURED_WITH = "0.7.3"         # the version of VIrage's flight file that flew the measured flights
START_READBACK_DZ_NEW_GAME_M = 0.942
START_READBACK_NEW_GAME_PROVENANCE = (
    "measured on 2026-12-23 with seven flights of two runners that the flight file of VIrage %s started as a new "
    "game: against the save-start line (start height 1.027 m) the first camera row, at 1.0 s, lay 0.0836 m too low "
    "in the 60-second zones and 0.0833 m in the 51-second zone, and the gap shrank to 0.000 m at the end. rbench's "
    "camera check reports these figures for rows flown from a start 0.085 m lower and read back one frame (0.033 s) "
    "late, so the start height is 1.027 - 0.085 = %.3f m. Precision: the figures are rounded to 0.0001 m and do not "
    "hold the read-back delay of the first row; for a delay from 0 to 0.26 s (the largest the way-point zones of "
    "those flights showed) the two figures together allow a drop from 0.0846 to 0.0851 m, so the value is good to "
    "about 0.0005 m, a hundredth of the 0.05 m limit. The flight file takes the first route point from the player's "
    "read-back after the warm-up and puts the eye %.1f m above it, as the plugin does (VIrage %s, "
    "crates/virage/src/flight.rs:577, 587 and 634). To be measured again on the first new-game flights rbench "
    "itself records, and for every later version of the flight file: the z of a straight zone's phase flight event "
    "less FLIGHT_START z (the event holds that read-back, flight.rs:658-665); updated when it differs by more than "
    "0.01 m"
    % (NEW_GAME_MEASURED_WITH, START_READBACK_DZ_NEW_GAME_M, EYE_DZ_M, NEW_GAME_MEASURED_WITH))
HEADING_WINDOW_S = 0.6           # benchmark_flyover.cpp:553-554
CAMERA_PITCH_RAD = -0.12         # benchmark_flyover.cpp:61
CAMERA_FOV_DEG = 50.0            # benchmark_flyover.cpp:62
WARMUP_S = 14.0                  # benchmark_flyover.cpp:513, by_length is true in camera mode (412)
STABLE_SECONDS_DEFAULT = 3       # benchmark_scene.hpp:187
STABLE_SECONDS_WITH_SAVE = 12    # virage/record.py:937 at the plugin commit

# camcheck.DEFAULT_TOLERANCES, written into the file as the route's suggestion (rbench defaults).
TOLERANCES = {"position_m": 0.05, "lag_max_s": 0.5, "yaw_deg_linear_zones": 0.1, "yaw_deg_path_zones": 1.0,
              "end_position_m": 0.01}

# The plugin source lines the camera model rests on, exactly as they read at PLUGIN_COMMIT (stripped).
PLUGIN_FACTS = (
    ("plugins/benchmark_flyover.cpp", 61,
     "static constexpr float pitch = -0.12f;  // radians, slightly down, like the game's camera",
     "the camera's pitch on a straight route: -0.12 rad"),
    ("plugins/benchmark_flyover.cpp", 62,
     "static constexpr float field_of_view = 50.0f;",
     "the camera's field of view: 50 degrees"),
    ("plugins/benchmark_flyover.cpp", 380,
     "const double path_scale = recorded ? path.duration() / seconds : 1.0;",
     "a recorded path is stretched so that its last row is reached at SCENARIO_SECONDS"),
    ("plugins/benchmark_flyover.cpp", 412,
     "const bool by_length = actor || camera_motion;",
     "camera mode flies by length"),
    ("plugins/benchmark_flyover.cpp", 513,
     "while (events.since(warmup) < (by_length ? 14 : 8)) next_tick();",
     "the warm-up lasts 14 s when flying by length"),
    ("plugins/benchmark_flyover.cpp", 537,
     "if (from_spawn || by_length) points.front() = actual;",
     "the first route point is replaced by the player's read-back position after the warm-up"),
    ("plugins/benchmark_flyover.cpp", 553,
     "const auto ahead = flight_position(std::min(1.0, (elapsed + 0.6) / seconds));",
     "the heading looks 0.6 s ahead"),
    ("plugins/benchmark_flyover.cpp", 554,
     "const auto behind = flight_position(std::max(0.0, (elapsed - 0.6) / seconds));",
     "and 0.6 s behind"),
    ("plugins/benchmark_flyover.cpp", 555,
     "return std::atan2(behind.x - ahead.x, ahead.y - behind.y);",
     "heading of the direction (dx, dy) = atan2(-dx, dy)"),
    ("plugins/benchmark_flyover.cpp", 591,
     "return recorded ? point : N::Vec3{point.x, point.y, point.z + 0.6f, 0};",
     "the eye is 0.6 m above a straight route's point; a recorded path is flown as recorded"),
    ("plugins/benchmark_scene.hpp", 187,
     'const auto stable_seconds = scenario_setting("BENCHMARK_STABLE_SECONDS", 3);',
     "the character must stand still 3 s before the first pass unless the runner says otherwise"),
    ("virage/record.py", 937,
     'environment["BENCHMARK_STABLE_SECONDS"] = "12"',
     "VIrage's runner waits 12 s with a save"),
)

PATH_COLUMNS = "seconds,x,y,z,pitch_deg,yaw_deg"
FLIGHT_WEATHER = {"sunny": 0x614A1F91, "overcast": 0xBB898D2D, "fog": 0xD61BDE01}   # VIrage record.py
WEATHER = tuple(FLIGHT_WEATHER)
PASS_KEYS = set(("name seconds speed_mps hour hour_after_half weather weather_after_half hour_changes "
                 "pedestrian_density vehicle_density trace camera_nudge_s").split())
OVERRIDE_KEYS = set("camera_nudge_s pedestrian_density vehicle_density trace motion".split())
STEP_DEFAULTS = {"actor": 500, "camera": 500, "position": 400, "smooth": 250}
WAYPOINT_COLUMNS = ["flight_s", "path_s", "x", "y", "z", "pitch_deg", "yaw_deg"]


class MakeRouteError(Exception):
    pass


# ---------------------------------------------------------------- reading the source

def git_blob_id(data):
    """Git's object id of a file with these bytes (line ends as LF, as VIrage stores them)."""
    data = data.replace(b"\r\n", b"\n")
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class Source:
    """VIrage's files, from a git clone at a commit or from a plain folder."""

    def __init__(self, root, commit=None, git=None):
        self.root = root
        self.commit = commit
        self.git = git if git is not None else os.path.isdir(os.path.join(root, ".git"))
        self.read_files = {}

    def read(self, path, commit=None):
        if self.git:
            revision = commit or self.commit
            if not revision:
                raise MakeRouteError("a git clone needs --commit")
            try:
                done = subprocess.run(["git", "-C", self.root, "show", "%s:%s" % (revision, path)],
                                      capture_output=True, timeout=60, check=False)
            except (OSError, subprocess.SubprocessError) as error:
                raise MakeRouteError("git show %s:%s failed: %s" % (revision, path, error))
            if done.returncode != 0:
                raise MakeRouteError("git show %s:%s failed: %s" % (
                    revision, path, done.stderr.decode("utf-8", "replace").strip()))
            data = done.stdout
        else:
            if commit is not None:
                raise MakeRouteError("a plain folder holds one revision only")
            try:
                with open(os.path.join(self.root, *path.split("/")), "rb") as handle:
                    data = handle.read()
            except OSError as error:
                raise MakeRouteError("cannot read %s: %s" % (path, error))
        data = data.replace(b"\r\n", b"\n")
        if commit is None:
            self.read_files[path] = data
        return data


def _table(value, keys, label):
    if not isinstance(value, dict):
        raise MakeRouteError("%s must be a table" % label)
    extra = set(value) - set(keys)
    if extra:
        raise MakeRouteError("unknown %s setting: %s" % (label, ", ".join(sorted(extra))))
    return value


def _number(value, lower, upper, label, integer=False):
    types = (int,) if integer else (int, float)
    if type(value) not in types or not lower <= value <= upper:
        raise MakeRouteError("%s must be in [%s, %s]" % (label, lower, upper))
    return value


def _point(value, label):
    if (not isinstance(value, list) or len(value) != 3 or not any(value)
            or not all(type(v) in (int, float) and math.isfinite(v) for v in value)):
        raise MakeRouteError("%s must contain three finite world coordinates" % label)
    return value


def _samples(rows, label):
    samples = []
    for number, row in enumerate(rows if isinstance(rows, list) else [], 1):
        sample = tuple(row) if isinstance(row, (list, tuple)) else ()
        if (len(sample) != 6 or not all(type(v) in (int, float) and math.isfinite(v) for v in sample)
                or (samples and sample[0] <= samples[-1][0])):
            raise MakeRouteError("%s: sample %d is not a later sample of six numbers" % (label, number))
        samples.append(tuple(float(v) for v in sample))
    if not 2 <= len(samples) <= 36000:
        raise MakeRouteError("%s: a path needs 2 to 36000 samples" % label)
    return samples


def path_csv(samples):
    """The way-point text as the plugin reads it (VIrage track_config.camera_path_csv)."""
    rows = [PATH_COLUMNS] + [",".join(repr(value) for value in sample) for sample in samples]
    return "\n".join(rows) + "\n"


def _hour_changes(value, seconds, name):
    label = "%s.hour_changes" % name
    if not isinstance(value, list) or len(value) > 8:
        raise MakeRouteError("%s must list up to 8 [seconds, hour] pairs" % label)
    changes = []
    for change in value:
        if not isinstance(change, list) or len(change) != 2:
            raise MakeRouteError("%s must list [seconds, hour] pairs" % label)
        at = _number(change[0], 1, seconds - 1, "%s time" % label)
        hour = _number(change[1], 0, 23, "%s hour" % label, integer=True)
        if changes and at <= changes[-1][0]:
            raise MakeRouteError("%s times must increase" % label)
        changes.append((at, hour))
    return changes


def read_zone_track(source, path, override):
    """The passes of one zone track, as VIrage's read_track makes them (the subset rbench flies: a straight
    route or a recorded camera path, no start_state, no port environment)."""
    data = source.read(path)
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise MakeRouteError("%s: %s" % (path, error))
    if "include" in document:
        raise MakeRouteError("%s: rbench flies one level of included tracks" % path)
    document = _table(document, ("route", "passes", "path"), "track %s" % path)
    route = _table(document.get("route"), ("motion", "start", "waypoints", "end", "step_ms"), "route")
    override = dict(override)
    motion = override.pop("motion", route.get("motion", "actor"))
    if motion not in STEP_DEFAULTS:
        raise MakeRouteError("%s: route.motion must be actor, camera, position or smooth" % path)
    if motion != "camera":
        raise MakeRouteError("%s: rbench's camera model covers motion = camera only, not %r" % (path, motion))
    samples = None
    if "path" in document:
        if {"start", "waypoints", "end"} & set(route):
            raise MakeRouteError("%s: [path] needs no start, waypoints or end" % path)
        rows = _table(document["path"], ("samples",), "path").get("samples", [])
        samples = _samples(rows, "%s [path]" % path)
        start, end, vias = list(samples[0][1:4]), list(samples[-1][1:4]), []
        span = samples[-1][0] - samples[0][0]
    else:
        start = _point(route.get("start"), "route.start")
        end = _point(route.get("end"), "route.end")
        vias = route.get("waypoints", [])
        if vias:
            raise MakeRouteError("%s: the linear camera model has no way-points between start and end" % path)
        length = math.dist(start, end)
        if not 2 < length < math.inf:
            raise MakeRouteError("%s: start and end must be more than 2 m apart" % path)
    step = route.get("step_ms", STEP_DEFAULTS[motion])
    _number(step, 50, 1000, "route.step_ms", integer=True)
    passes = document.get("passes")
    if not isinstance(passes, list) or not passes:
        raise MakeRouteError("%s: a track must contain at least one [[passes]] entry" % path)
    found = []
    names = set()
    for entry in passes:
        entry = dict(_table(entry, PASS_KEYS, "pass"))
        entry.update(override)
        name = entry.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or name in names:
            raise MakeRouteError("%s: pass names must be distinct lowercase identifiers" % path)
        names.add(name)
        for key in ("hour", "hour_after_half"):
            if key in entry:
                _number(entry[key], 0, 23, key, integer=True)
        for key in ("weather", "weather_after_half"):
            if key in entry and entry[key] not in WEATHER:
                raise MakeRouteError("%s must be one of %s" % (key, ", ".join(WEATHER)))
        speed = None
        if samples is not None:
            if "seconds" in entry or "speed_mps" in entry:
                raise MakeRouteError("%s: a recorded path sets its own duration" % name)
            seconds = _number(round(span), 8, 3600, "[path] duration")
        elif "speed_mps" in entry:
            if "seconds" in entry:
                raise MakeRouteError("%s: choose either seconds or speed_mps" % name)
            speed = _number(entry["speed_mps"], length / 3600, length / 8, "%s.speed_mps" % name)
            seconds = round(length / speed)
        else:
            seconds = _number(entry.get("seconds", 300), 8, 3600, "seconds", integer=True)
        changes = _hour_changes(entry.get("hour_changes", []), seconds, name)
        if changes and "hour_after_half" in entry:
            raise MakeRouteError("%s: choose either hour_after_half or hour_changes" % name)
        trace = entry.get("trace", False)
        if type(trace) is not bool:
            raise MakeRouteError("trace must be a boolean")
        densities = {key: _number(entry[key], 0, 1, key) for key in ("pedestrian_density", "vehicle_density")
                     if key in entry}
        found.append({"track": posixpath.splitext(posixpath.basename(path))[0], "file": path, "pass": name,
                      "motion": motion, "seconds": seconds, "speed_mps": speed, "start": start, "end": end,
                      "vias": vias, "samples": samples, "step_ms": step, "hour": entry.get("hour", 22),
                      "hour_after_half": entry.get("hour_after_half"), "weather": entry.get("weather"),
                      "weather_after_half": entry.get("weather_after_half"), "hour_changes": changes,
                      "densities": densities, "trace": trace, "camera_nudge_s": entry.get("camera_nudge_s")})
    return found


def read_track(source, path=TRACK_FILE):
    """The passes of the reference track: its includes in order, with its [override] applied."""
    data = source.read(path)
    try:
        document = tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise MakeRouteError("%s: %s" % (path, error))
    document = _table(document, ("include", "override", "environment"), "track %s" % path)
    if document.get("environment"):
        raise MakeRouteError("%s: port environment variables are not part of an rbench route" % path)
    override = dict(_table(document.get("override", {}), OVERRIDE_KEYS, "override"))
    includes = document.get("include")
    if not isinstance(includes, list) or not includes:
        raise MakeRouteError("%s: include must be a list of [[include]] tables" % path)
    passes = []
    for entry in includes:
        entry = _table(entry, ("track", "passes"), "include")
        name = entry.get("track")
        if not isinstance(name, str) or not name or "\\" in name or name.startswith("/"):
            raise MakeRouteError("paths in a track must be relative, with forward slashes")
        child = posixpath.normpath(posixpath.join(posixpath.dirname(path), name)) + ".toml"
        found = read_zone_track(source, child, override)
        wanted = entry.get("passes")
        if wanted is not None:
            found = [item for item in found if item["pass"] in wanted]
        passes.extend(found)
    return passes, override


# ---------------------------------------------------------------- what the plugin receives

def pass_settings(item):
    """The plugin's settings of one pass without the P<n>_ prefix and without FLIGHT_PATH (rbench writes the path
    file into the run folder itself), in VIrage's order (record.pass_environment)."""
    values = [
        ("SCENARIO_SECONDS", item["seconds"]),
        ("FLIGHT_START", " ".join(str(value) for value in item["start"])),
        ("FLIGHT_END", " ".join(str(value) for value in item["end"])),
        ("FLIGHT_TRACE", int(bool(item["trace"]))),
        ("FLIGHT_STATIONARY", 0),
        ("FLIGHT_FROM_SPAWN", 0),
        ("FLIGHT_INPUT", 0),
        ("FLIGHT_INPUT_REPOSITION", 0),
        ("FLIGHT_SMOOTH", int(item["motion"] in {"smooth", "actor", "camera"})),
        ("FLIGHT_ACTOR", int(item["motion"] == "actor")),
        ("FLIGHT_CAMERA", int(item["motion"] == "camera")),
        ("FLIGHT_HOUR", item["hour"]),
        ("FLIGHT_HOUR_AFTER_HALF", item["hour"] if item["hour_after_half"] is None else item["hour_after_half"]),
        ("FLIGHT_WEATHER", FLIGHT_WEATHER.get(item["weather"], 0)),
        ("FLIGHT_WEATHER_AFTER_HALF", FLIGHT_WEATHER.get(item["weather_after_half"], 0)),
        ("FLIGHT_STEP_MS", item["step_ms"]),
    ]
    if item["hour_changes"]:
        values.append(("FLIGHT_HOUR_CHANGES", ";".join("%d:%d" % (round(at * 1000), hour)
                                                       for at, hour in item["hour_changes"])))
    if item["vias"]:
        values.append(("FLIGHT_VIA", ";".join(" ".join(str(v) for v in point) for point in item["vias"])))
    for name in ("pedestrian_density", "vehicle_density"):
        if name in item["densities"]:
            values.append(("FLIGHT_%s" % name.upper(), round(item["densities"][name] * 1000)))
    return {key: str(value) for key, value in values}


# ---------------------------------------------------------------- the camera model

def heading_deg(a, b):
    """The plugin's heading of travel from a to b: atan2(-dx, dy) in degrees (benchmark_flyover.cpp:555)."""
    return math.degrees(math.atan2(-(b[0] - a[0]), b[1] - a[1]))


def linear_model(item):
    start, end = item["start"], item["end"]
    a = [start[0], start[1], round(start[2] + START_READBACK_DZ_M + EYE_DZ_M, 6)]
    b = [end[0], end[1], round(end[2] + EYE_DZ_M, 6)]
    position = {
        "model": "linear",
        "formula": "cam(t) = A + (B - A) * clamp(t / T, 0, 1); t = seconds since the flight start",
        "T": item["seconds"],
        "A": a,
        "B": b,
        "derivation": ("A = FLIGHT_START + (0, 0, START_READBACK_DZ_M + %.1f): the plugin replaces the first route "
                       "point by the player's read-back position after the warm-up (benchmark_flyover.cpp:537) and "
                       "puts the eye %.1f m above a straight route's point (591); START_READBACK_DZ_M = %.3f "
                       "(sources.start_readback_dz_m). B = FLIGHT_END + (0, 0, %.1f)."
                       % (EYE_DZ_M, EYE_DZ_M, START_READBACK_DZ_M, EYE_DZ_M)),
        # The save start above keeps its bytes; a new game only gets a start point of its own beside it.
        "A_new_game": [start[0], start[1], round(start[2] + START_READBACK_DZ_NEW_GAME_M + EYE_DZ_M, 6)],
        "derivation_new_game": ("a flight that starts as a new game flies from A_new_game in place of A: "
                                "A_new_game = FLIGHT_START + (0, 0, START_READBACK_DZ_NEW_GAME_M + %.1f), "
                                "START_READBACK_DZ_NEW_GAME_M = %.3f (sources.start_readback_dz_new_game_m). T, B "
                                "and the heading are the same for both starts."
                                % (EYE_DZ_M, START_READBACK_DZ_NEW_GAME_M)),
    }
    orientation = {
        "model": "constant",
        "yaw_deg": round(heading_deg(a, b), 3),
        "pitch_deg": round(math.degrees(CAMERA_PITCH_RAD), 4),
        "roll_deg": 0.0,
        "rule": ("heading of travel atan2(-dx, dy) between the points %.1f s ahead and behind "
                 "(benchmark_flyover.cpp:553-555); constant on a straight route" % HEADING_WINDOW_S),
    }
    return position, orientation


def path_model(item):
    samples = item["samples"]
    first, last = samples[0][0], samples[-1][0]
    span = last - first
    seconds = item["seconds"]
    rows = [[round((sample[0] - first) * seconds / span, 6)] + list(sample) for sample in samples]
    position = {
        "model": "catmull_rom_path",
        "formula": ("tau = path_s[0] + clamp(t / T, 0, 1) * (path_s[last] - path_s[0]); rows i, j = i + 1 with "
                    "path_s[i] <= tau < path_s[j]; u = (tau - path_s[i]) / (path_s[j] - path_s[i]); Catmull-Rom "
                    "through rows i - 1, i, j, j + 1 (ends repeated)"),
        "T": seconds,
        "path_duration_s": round(span, 6),
        "derivation": ("the recorded path is flown without an eye offset (benchmark_flyover.cpp:591) and stretched so "
                       "that its last row is reached at T (380); flight_s = (path_s - path_s[0]) * T / "
                       "path_duration_s"),
        "waypoint_columns": list(WAYPOINT_COLUMNS),
        "waypoints": rows,
    }
    orientation = {
        "model": "waypoints",
        "rule": ("pitch and yaw interpolated linearly in u between rows i and j; yaw unwrapped against the "
                 "previous row (shortest arc) and wrapped to (-180, 180] afterwards; roll 0"),
    }
    return position, orientation


# ---------------------------------------------------------------- the route

def check_plugin_lines(lines):
    """Problems of the plugin source lines {file: {line number (str or int): text}} against PLUGIN_FACTS."""
    problems = []
    for path, number, text, _meaning in PLUGIN_FACTS:
        found = (lines.get(path) or {}).get(str(number), (lines.get(path) or {}).get(number))
        if found is None:
            problems.append("%s:%d is missing" % (path, number))
        elif found.strip() != text:
            problems.append("%s:%d reads %r, the camera model expects %r" % (path, number, found.strip(), text))
    return problems


def plugin_lines_from_git(source, commit=PLUGIN_COMMIT):
    lines = {}
    for path in sorted({fact[0] for fact in PLUGIN_FACTS}):
        text = source.read(path, commit=commit).decode("utf-8").split("\n")
        lines[path] = {str(number): text[number - 1].strip() for fact_path, number, _t, _m in PLUGIN_FACTS
                       if fact_path == path and number <= len(text)}
    return lines


def make_route(source, plugin_lines, generated_utc, commit=VIRAGE_COMMIT, plugin_commit=PLUGIN_COMMIT):
    """The route document (a dict) from VIrage's track files and the checked plugin facts."""
    problems = check_plugin_lines(plugin_lines)
    if problems:
        raise MakeRouteError("the plugin source does not say what the camera model rests on: " + "; ".join(problems))
    passes, override = read_track(source)
    zones = []
    for index, item in enumerate(passes, 1):
        if item["track"] not in ZONE_NAMES:
            raise MakeRouteError("zone track %r has no rbench zone name (ZONE_NAMES)" % item["track"])
        settings = pass_settings(item)
        zone = {"index": index, "name": ZONE_NAMES[item["track"]], "pass": item["pass"], "motion": item["motion"],
                "duration_s": item["seconds"], "warmup_s": WARMUP_S, "start": list(item["start"]),
                "end": list(item["end"]), "settings": settings}
        if item["samples"] is not None:
            text = path_csv(item["samples"])
            zone["path"] = text
            zone["path_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
            zone["path_rows"] = len(item["samples"])
            position, orientation = path_model(item)
        else:
            zone["path"] = None
            zone["path_sha256"] = None
            position, orientation = linear_model(item)
        zone["position"] = position
        zone["orientation"] = orientation
        zone["source"] = {"track": item["track"], "file": item["file"], "pass": item["pass"],
                          "speed_mps": item["speed_mps"], "hour": item["hour"],
                          "hour_after_half": item["hour_after_half"],
                          "hour_changes": [[at, hour] for at, hour in item["hour_changes"]],
                          "weather": item["weather"], "weather_after_half": item["weather_after_half"]}
        zones.append(zone)
    files = [{"path": path, "git_blob": git_blob_id(data)} for path, data in source.read_files.items()]
    nudge = override.get("camera_nudge_s")
    return {
        "format": "rbench-route",
        "version": 2,
        "route": ROUTE_NAME,
        "generated_utc": generated_utc,
        "generator": "tools/make_route.py",
        "sources": {
            "track": {"repository": VIRAGE_REPOSITORY, "commit": commit, "file": TRACK_FILE, "files": files,
                      "read_as": "VIrage track_config.read_track and record.pass_environment at this commit"},
            "camera": {"repository": VIRAGE_REPOSITORY, "commit": plugin_commit,
                       "facts": [{"file": path, "line": number, "text": text, "meaning": meaning}
                                 for path, number, text, meaning in PLUGIN_FACTS]},
            "start_readback_dz_m": {"value": START_READBACK_DZ_M, "provenance": START_READBACK_PROVENANCE},
            "start_readback_dz_new_game_m": {"value": START_READBACK_DZ_NEW_GAME_M,
                                             "provenance": START_READBACK_NEW_GAME_PROVENANCE},
        },
        "attribution": {
            "work": "VIrage reference track (zones, settings and way-points)",
            "source": VIRAGE_REPOSITORY,
            "license": VIRAGE_LICENSE,
            "copyright": VIRAGE_COPYRIGHT,
            "commit": commit,
            "notice": NOTICE_FILE,
            "note": ("Zone settings and way-point text are VIrage's track, turned into the flight plugin's settings "
                     "as VIrage's runner does. The camera model is derived from VIrage's flight plugin source at "
                     "the camera commit; the checker tolerances are rbench's defaults."),
        },
        "session": {
            "zone_order": [zone["name"] for zone in zones],
            "flight_s": sum(zone["duration_s"] for zone in zones),
            "warmup_s": WARMUP_S,
            "camera_nudge_s": nudge,
            "camera": {"pitch_rad": CAMERA_PITCH_RAD, "fov_deg": CAMERA_FOV_DEG},
            "stable_seconds": {"default": STABLE_SECONDS_DEFAULT, "with_save": STABLE_SECONDS_WITH_SAVE},
        },
        "zones": zones,
        "checker": {"suggested_tolerances": dict(TOLERANCES),
                    "provenance": "rbench defaults (rbench.camcheck.DEFAULT_TOLERANCES)"},
    }


def flight_inputs(route):
    """What the plugin receives, per zone: the parts that must stay byte-identical across regenerations."""
    return [{key: zone.get(key) for key in ("index", "name", "duration_s", "warmup_s", "settings", "path",
                                            "path_sha256")}
            for zone in route.get("zones") or []]


# ---------------------------------------------------------------- writing

def _scalar_list(value):
    return isinstance(value, list) and all(not isinstance(item, (list, dict)) for item in value)


def dumps(value, indent=0):
    """JSON with one line per list of numbers (a way-point row, a point) and one key per line otherwise."""
    pad = " " * indent
    inner = " " * (indent + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        parts = ["%s%s: %s" % (inner, json.dumps(key, ensure_ascii=False), dumps(item, indent + 1))
                 for key, item in value.items()]
        return "{\n" + ",\n".join(parts) + "\n" + pad + "}"
    if isinstance(value, list):
        if _scalar_list(value):
            return "[" + ", ".join(json.dumps(item, ensure_ascii=False) for item in value) + "]"
        return "[\n" + ",\n".join(inner + dumps(item, indent + 1) for item in value) + "\n" + pad + "]"
    return json.dumps(value, ensure_ascii=False)


def route_text(route):
    return dumps(route) + "\n"


def default_out():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "routes",
                        ROUTE_NAME + ".route.json")


def _write_exact(out, text):
    """Write the route text with its own line ends: a console or a redirected standard output on Windows would turn
    each \\n into \\r\\n, and `--print > file` would then differ from the file --out writes."""
    binary = getattr(out, "buffer", None)
    if binary is None:
        out.write(text)
        return
    out.flush()
    binary.write(text.encode("utf-8"))
    binary.flush()


def main(argv=None, out=None):
    out = out or sys.stdout
    parser = argparse.ArgumentParser(prog="make_route.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--source", required=True)
    parser.add_argument("--commit", default=None)
    parser.add_argument("--plugin-commit", default=PLUGIN_COMMIT)
    parser.add_argument("--plugin-lines", default=None)
    parser.add_argument("--write-plugin-lines", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--generated-utc", default=None)
    parser.add_argument("--allow-changes", action="store_true")
    parser.add_argument("--print", dest="print_only", action="store_true")
    args = parser.parse_args(argv)
    try:
        source = Source(args.source)
        if source.git:
            source.commit = args.commit or VIRAGE_COMMIT
            lines = plugin_lines_from_git(source, args.plugin_commit)
            if args.write_plugin_lines:
                document = {"project": "VIrage", "repository": VIRAGE_REPOSITORY, "commit": args.plugin_commit,
                            "license": "%s, %s (LICENSE beside this file)" % (VIRAGE_LICENSE, VIRAGE_COPYRIGHT),
                            "lines": lines}
                with open(args.write_plugin_lines, "w", encoding="utf-8", newline="\n") as handle:
                    handle.write(json.dumps(document, indent=1, ensure_ascii=False) + "\n")
        else:
            if not args.commit or not re.fullmatch(r"[0-9a-f]{40}", args.commit):
                raise MakeRouteError("a plain folder needs --commit with the full commit id its files come from")
            if not args.plugin_lines:
                raise MakeRouteError("a plain folder needs --plugin-lines")
            source.commit = args.commit
            try:
                with open(args.plugin_lines, "r", encoding="utf-8") as handle:
                    document = json.load(handle)
            except (OSError, ValueError) as error:
                raise MakeRouteError("cannot read %s: %s" % (args.plugin_lines, error))
            if document.get("commit") != args.plugin_commit:
                raise MakeRouteError("%s holds the lines of commit %r, not %r" % (
                    args.plugin_lines, document.get("commit"), args.plugin_commit))
            lines = document.get("lines") or {}
        stamp = args.generated_utc or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        route = make_route(source, lines, stamp, commit=source.commit, plugin_commit=args.plugin_commit)
        text = route_text(route)
        if args.print_only:
            _write_exact(out, text)
            return 0
        target = args.out or default_out()
        if os.path.isfile(target) and not args.allow_changes:
            with open(target, "r", encoding="utf-8") as handle:
                old = json.load(handle)
            if flight_inputs(old) != flight_inputs(route):
                raise MakeRouteError("the flight inputs differ from %s; runs before and after could not be "
                                     "compared. Use --allow-changes to write anyway." % target)
        temporary = target + ".tmp"
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temporary, target)
        out.write("wrote %s: %d zones, %d s of flight\n" % (target, len(route["zones"]),
                                                             route["session"]["flight_s"]))
        return 0
    except MakeRouteError as error:
        sys.stderr.write("make_route: %s\n" % error)
        return 2


if __name__ == "__main__":
    sys.exit(main())
