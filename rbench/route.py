# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The flight: the route file, the plan of passes, and the plugin's environment.

A route file lives in routes/<name>.route.json; tools/make_route.py writes it from VIrage's track (design 7.3.13).
Each zone carries the plugin's settings as strings; zones flown along way-points also carry the way-point text
exactly as the plugin reads it from its path file, with its SHA-256.

fingerprint() names what the plugin receives for a choice of zones (the run record's route key): two runs with the
same fingerprint flew the same flight, whatever else in the route file changed.

A run starts from a save or as a new game (STARTS). The start decides how long the flight code waits for the game and
which word a fingerprint begins with, so a flight from a save and a flight of a new game never share a fingerprint.
"""
import hashlib
import json
import os
import re
from dataclasses import dataclass

from . import config

STARTUP_TIMEOUT_S = 300          # BENCHMARK_SCENARIO_STARTUP_TIMEOUT of a flight from a save
MAX_PASSES = 64                  # the plugin accepts 1..64
MAX_VALUE_CHARS = 4095           # the plugin reads values into a 4096-byte buffer
MAX_RUN_DIR_CHARS = 120
# With a save the game hands over while the save still loads and may move the character a few seconds later:
# the plugin waits until it has stood still this long before the first pass (VIrage's runner sets 12 with a save;
# the plugin's own default is 3 s).
STABLE_SECONDS_WITH_SAVE = 12
STABLE_SECONDS_NAME = "BENCHMARK_STABLE_SECONDS"
RUN_PLACEHOLDER = "<run>"        # the run folder in a fingerprint
FINGERPRINT_SCHEMA = "rbench-route-fingerprint-1"
# A practice run of a new game has no flight file to hash: it names this word where a real run names the SHA-256.
PRACTICE_FLIGHT_FILE = "practice"
_SHA256 = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Start:
    schema: str                # the first line a fingerprint hashes
    startup_timeout_s: int     # BENCHMARK_SCENARIO_STARTUP_TIMEOUT
    stable_seconds: object     # BENCHMARK_STABLE_SECONDS when a save was copied; None: no save, never set
    names_flight_file: bool    # the fingerprint also names the file that flew


# One row per way a run can start. The block and the fingerprint read the same row, so the seconds a flight was given
# and the seconds its fingerprint stands for cannot drift apart.
# A new game is started by VIrage's flight file, which is another file in every version: its SHA-256 is hashed too,
# and the word differs, so that an older rbench, which knows neither, still keeps such runs apart from flights from a
# save.
# Its wait is the 1800 s the trial of 2026-12-23 flew with. A first start with cold shaders is ended by rbench's own
# deadline before that (runone.longest_start_s) and never by the flight file giving up first.
# The 300 s from a save do not end a runner that still makes its shaders: in first starts of 715 s and of more than
# 1200 s the flight code did not give up. Both values are hashed: with another one, no new run could be compared with
# an old one.
DEFAULT_START = "save"
STARTS = {
    "save": Start(FINGERPRINT_SCHEMA, STARTUP_TIMEOUT_S, STABLE_SECONDS_WITH_SAVE, False),
    "new_game": Start("rbench-route-fingerprint-new-game-1", 1800, None, True),
}


class RouteError(Exception):
    pass


def start_row(start):
    """The row of STARTS for "save" or "new_game". RouteError on any other word."""
    row = STARTS.get(start) if isinstance(start, str) else None
    if row is None:
        raise RouteError("a run starts as one of %s, not %r" % (", ".join(sorted(STARTS)), start))
    return row


def route_path(name):
    return os.path.join(config.repo_dir(), "routes", name + ".route.json")


def load_route(name):
    """The route as a dict, with "name", "file" and the file's "sha256" added."""
    if not name or any(ch in name for ch in "\\/:") or name.startswith("."):
        raise RouteError("bad route name %r" % name)
    path = route_path(name)
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as error:
        raise RouteError("route %r: %s" % (name, error))
    try:
        route = json.loads(data.decode("utf-8"))
    except ValueError as error:
        raise RouteError("route %r: not JSON: %s" % (name, error))
    check_route(route, name)
    route["name"] = route.get("route", name)
    route["file"] = path
    route["sha256"] = hashlib.sha256(data).hexdigest()
    return route


def check_route(route, name="route"):
    """RouteError when a route dict cannot be flown: zones numbered from 1, settings as strings, SCENARIO_SECONDS
    equal to duration_s, way-point text matching its SHA-256."""
    zones = route.get("zones") if isinstance(route, dict) else None
    if not isinstance(zones, list) or not zones:
        raise RouteError("route %r has no zones" % name)
    for position, zone in enumerate(zones, 1):
        if not isinstance(zone, dict) or zone.get("index") != position:
            raise RouteError("route %r: zone %d has index %r" % (
                name, position, zone.get("index") if isinstance(zone, dict) else None))
        settings = zone.get("settings")
        if not isinstance(settings, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in settings.items()):
            raise RouteError("route %r: zone %d: settings must map names to strings" % (name, position))
        if settings.get("SCENARIO_SECONDS") != str(zone.get("duration_s")):
            raise RouteError("route %r: zone %d: duration_s and SCENARIO_SECONDS differ" % (name, position))
        if zone.get("path") is not None:
            if not isinstance(zone["path"], str):
                raise RouteError("route %r: zone %d: the way-point text must be a string" % (name, position))
            digest = hashlib.sha256(zone["path"].encode("utf-8")).hexdigest()
            if digest != zone.get("path_sha256"):
                raise RouteError("route %r: zone %d: way-point text does not match path_sha256"
                                 % (name, position))


def parse_zones(text, route):
    """"all" or "1,2" to a list of zone numbers in route order. RouteError on anything else."""
    count = len(route["zones"])
    if text is None or str(text).strip().lower() == "all":
        return list(range(1, count + 1))
    chosen = []
    for part in str(text).split(","):
        part = part.strip()
        if not part.isdigit():
            raise RouteError("zones must be \"all\" or numbers separated by commas, not %r" % text)
        number = int(part)
        if not 1 <= number <= count:
            raise RouteError("zone %d does not exist (the route has zones 1 to %d)" % (number, count))
        if number in chosen:
            raise RouteError("zone %d is named twice" % number)
        chosen.append(number)
    return sorted(chosen)


def plan_passes(route, zones, warm):
    """The passes of one game session.

    zones: zone numbers, or None for all; they are flown in route order.
    Without warm, pass n is the n-th chosen zone and is measured. With warm the
    chosen zones are flown twice: passes 1..k are the warm lap (not measured),
    passes k+1..2k are measured."""
    count = len(route["zones"])
    if zones is None:
        chosen = list(range(1, count + 1))
    else:
        chosen = sorted(int(zone) for zone in zones)
        if not chosen:
            raise RouteError("no zone chosen")
        if len(set(chosen)) != len(chosen):
            raise RouteError("a zone is named twice: %s" % chosen)
        for number in chosen:
            if not 1 <= number <= count:
                raise RouteError("zone %d does not exist (the route has zones 1 to %d)" % (number, count))
    laps = [False, True] if warm else [True]
    if len(chosen) * len(laps) > MAX_PASSES:
        raise RouteError("too many passes: the plugin accepts at most %d" % MAX_PASSES)
    passes = []
    for measured in laps:
        for number in chosen:
            zone = route["zones"][number - 1]
            passes.append({"pass": len(passes) + 1, "zone": number, "name": zone["name"],
                           "seconds": int(zone["duration_s"]), "measured": measured})
    return passes


def path_file_name(pass_number):
    return "p%d-path.csv" % pass_number


def _environment(route, passes, run_dir, start=DEFAULT_START):
    """The plugin's block and the way-point files [(path, bytes)] for these passes, without checking run_dir."""
    row = start_row(start)
    if not 1 <= len(passes) <= MAX_PASSES:
        raise RouteError("the plugin accepts 1 to %d passes, not %d" % (MAX_PASSES, len(passes)))
    env = {
        "BENCHMARK_PASS_COUNT": str(len(passes)),
        "BENCHMARK_RUN_DIR": run_dir,
        "BENCHMARK_SCENARIO_STARTUP_TIMEOUT": str(row.startup_timeout_s),
    }
    files = []
    for expected, entry in enumerate(passes, 1):
        number = entry["pass"]
        if number != expected:
            raise RouteError("passes must be numbered from 1 without gaps")
        zone = route["zones"][entry["zone"] - 1]
        prefix = "BENCHMARK_P%d_" % number
        for key, value in zone["settings"].items():
            env[prefix + key] = value
        if zone.get("path") is not None:
            data = zone["path"].encode("ascii")
            if hashlib.sha256(data).hexdigest() != zone.get("path_sha256"):
                raise RouteError("zone %d: way-point text does not match path_sha256" % entry["zone"])
            target = run_dir + "\\" + path_file_name(number) if run_dir == RUN_PLACEHOLDER \
                else os.path.join(run_dir, path_file_name(number))
            files.append((target, data))
            env[prefix + "FLIGHT_PATH"] = target
    for name, value in env.items():
        if len(value) > MAX_VALUE_CHARS:
            raise RouteError("%s is longer than %d characters" % (name, MAX_VALUE_CHARS))
    return env, files


def plugin_env(route, passes, run_dir, write=True, save=False, start=DEFAULT_START):
    """The plugin's environment block for these passes (the settings VIrage's
    runner gives its flight plugin), as a dict of strings. Also writes the way-point files
    p<n>-path.csv into run_dir, byte for byte the route's text (write=False
    only computes the block).

    Every per-pass value carries the P<n>_ prefix: the plugin deletes the bare
    names itself at the start of each pass. With save (the run starts from a
    save snapshot) the plugin waits BENCHMARK_STABLE_SECONDS=12 for the
    character to settle before the first pass, as VIrage's runner does.

    start: "save" (the default) or "new_game". A new game gets its own start-up wait (STARTS) and never
    BENCHMARK_STABLE_SECONDS: it copies no save, so save together with it is a RouteError. What only the staging of
    VIrage's flight file sets (VIRAGE_FLIGHT and the like) is not part of this block."""
    row = start_row(start)
    if save and row.stable_seconds is None:
        raise RouteError("a flight that starts as a new game copies no save")
    try:
        run_dir.encode("ascii")
    except UnicodeEncodeError:
        raise RouteError("the run folder must be plain ASCII (the plugin converts the way-point "
                         "path with the ANSI code page): %r" % run_dir)
    if not os.path.isabs(run_dir):
        raise RouteError("the run folder must be an absolute path: %r" % run_dir)
    env, files = _environment(route, passes, run_dir, start)
    if save:
        env[STABLE_SECONDS_NAME] = str(row.stable_seconds)
    if write:
        for target, data in files:
            with open(target, "wb") as handle:
                handle.write(data)
    return env


def fingerprint(route, zones, warm, start=DEFAULT_START, flight_file=None):
    """The flight-input fingerprint of a run (design 7.3.13): sha256 over the plugin's block for the chosen passes
    (names sorted, the run folder replaced by "<run>") and the bytes of each way-point file, in pass order.
    BENCHMARK_STABLE_SECONDS is left out: whether a run started from a save is the record's save key.

    zones: zone numbers, None or "all" for every zone, or text such as "1,3".

    start "new_game": the first line is the new-game word of STARTS, the second line is "flight_file=" and the
    SHA-256 of the flight file the run staged (64 lower-case hex digits; PRACTICE_FLIGHT_FILE for a practice run,
    which stages none), then the block with the new game's start-up wait and the way-point files as before. So two
    versions of the flight file never share a fingerprint. Without the value there is no fingerprint: RouteError.
    start "save" hashes what it always hashed, and takes no flight file."""
    row = start_row(start)
    if not row.names_flight_file:
        if flight_file is not None:
            # A caller that names a flight file and forgot the start would file a new game among the save flights.
            raise RouteError("only a flight that starts as a new game names a flight file")
    elif flight_file != PRACTICE_FLIGHT_FILE and not (isinstance(flight_file, str) and _SHA256.fullmatch(flight_file)):
        raise RouteError("the fingerprint of a flight that starts as a new game needs the SHA-256 of the flight "
                         "file, not %r" % (flight_file,))
    if zones is None or isinstance(zones, str):
        zones = parse_zones(zones, route)
    passes = plan_passes(route, list(zones), bool(warm))
    env, files = _environment(route, passes, RUN_PLACEHOLDER, start)
    digest = hashlib.sha256()
    digest.update(("%s\n" % row.schema).encode("ascii"))
    if row.names_flight_file:
        digest.update(("flight_file=%s\n" % flight_file).encode("ascii"))
    for name in sorted(env):
        digest.update(("%s=%s\n" % (name, env[name])).encode("utf-8"))
    for target, data in files:
        digest.update(("%s %d\n" % (target, len(data))).encode("ascii"))
        digest.update(data)
    return digest.hexdigest()


def check_run_dir(run_dir):
    """Problems with a run folder path, as a list of sentences (empty when fine).
    The plugin needs plain ASCII; PresentMon and the runners are only known to
    work with short paths without spaces."""
    problems = []
    try:
        run_dir.encode("ascii")
    except UnicodeEncodeError:
        problems.append("the path is not plain ASCII: %r" % run_dir)
    if " " in run_dir:
        problems.append("the path contains a space: %r" % run_dir)
    if len(run_dir) > MAX_RUN_DIR_CHARS:
        problems.append("the path is longer than %d characters: %r" % (MAX_RUN_DIR_CHARS, run_dir))
    return problems
