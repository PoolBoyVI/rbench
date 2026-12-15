"""The flight: the route file, the plan of passes, and the plugin's environment.

A route file lives in routes/<name>.route.json. Each zone carries the plugin's
settings as strings; zones flown along way-points also carry the way-point
text exactly as the plugin reads it from its path file, with its SHA-256.
"""
import hashlib
import json
import os

from . import config

STARTUP_TIMEOUT_S = 300          # BENCHMARK_SCENARIO_STARTUP_TIMEOUT
MAX_PASSES = 64                  # the plugin accepts 1..64
MAX_VALUE_CHARS = 4095           # the plugin reads values into a 4096-byte buffer
MAX_RUN_DIR_CHARS = 120


class RouteError(Exception):
    pass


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
    zones = route.get("zones")
    if not isinstance(zones, list) or not zones:
        raise RouteError("route %r has no zones" % name)
    for position, zone in enumerate(zones, 1):
        if zone.get("index") != position:
            raise RouteError("route %r: zone %d has index %r" % (name, position, zone.get("index")))
        settings = zone.get("settings")
        if not isinstance(settings, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in settings.items()):
            raise RouteError("route %r: zone %d: settings must map names to strings" % (name, position))
        if settings.get("SCENARIO_SECONDS") != str(zone.get("duration_s")):
            raise RouteError("route %r: zone %d: duration_s and SCENARIO_SECONDS differ" % (name, position))
        if zone.get("path") is not None:
            digest = hashlib.sha256(zone["path"].encode("utf-8")).hexdigest()
            if digest != zone.get("path_sha256"):
                raise RouteError("route %r: zone %d: way-point text does not match path_sha256"
                                 % (name, position))
    route["name"] = route.get("route", name)
    route["file"] = path
    route["sha256"] = hashlib.sha256(data).hexdigest()
    return route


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


def plugin_env(route, passes, run_dir, write=True):
    """The plugin's environment block for these passes (flyover-plugin notes,
    sections 4 and 11), as a dict of strings. Also writes the way-point files
    p<n>-path.csv into run_dir, byte for byte the route's text (write=False
    only computes the block).

    Every per-pass value carries the P<n>_ prefix: the plugin deletes the bare
    names itself at the start of each pass."""
    try:
        run_dir.encode("ascii")
    except UnicodeEncodeError:
        raise RouteError("the run folder must be plain ASCII (the plugin converts the way-point "
                         "path with the ANSI code page): %r" % run_dir)
    if not os.path.isabs(run_dir):
        raise RouteError("the run folder must be an absolute path: %r" % run_dir)
    if not 1 <= len(passes) <= MAX_PASSES:
        raise RouteError("the plugin accepts 1 to %d passes, not %d" % (MAX_PASSES, len(passes)))
    env = {
        "BENCHMARK_PASS_COUNT": str(len(passes)),
        "BENCHMARK_RUN_DIR": run_dir,
        "BENCHMARK_SCENARIO_STARTUP_TIMEOUT": str(STARTUP_TIMEOUT_S),
    }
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
            target = os.path.join(run_dir, path_file_name(number))
            if write:
                with open(target, "wb") as handle:
                    handle.write(data)
            env[prefix + "FLIGHT_PATH"] = target
    for name, value in env.items():
        if len(value) > MAX_VALUE_CHARS:
            raise RouteError("%s is longer than %d characters" % (name, MAX_VALUE_CHARS))
    return env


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
