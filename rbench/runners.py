# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Runners: profiles, the runners a run may use, and the log lines the supervisor shows as progress.

A runner in a run is a library entry (an ASCII id and a display name the user chose), one of its builds, and the
profile the build's exe asked for (design 4.2, 7.3.3). The profile carries what differs between runners of the family:
the settings table, the variables that must not be set, the start-up deadline. The checks, settings tables and
expectations follow the profile and the build's environment prefix, never the runner's id, so "my-alder" (profile
alder) or "tequila" (profile larp-generic, prefix TEQUILA) get the full set.

    alder         prefix LARP and build id ALDER or exe alder.exe   option table of 117 keys, start-up 600 s
    birch         prefix BIRCH                                      113 keys, BIRCH_PROFILE forbidden, 600 s
    spruce        prefix SPRUCE                                     97 keys, settings without a BOM, 1200 s
    larp-generic  any other prefix, or LARP with another exe       the detected prefix, the union of the forbidden
                                                                   suffixes, alder's table checked against the
                                                                   exe's own strings, 1200 s

Where a runner comes from (resolve): the runner library (rbench.library, its records app-runner-1 and app-build-1);
Kelvaroq (an optional runner with an adapter of its own); a runner of a configuration file in the old form (bench.py
--config, runners.alder.exe ...); and, with "fake": true, the stand-ins alder, birch and spruce.

Liveness of a runner is "new bytes in runner.log", never a parsed line: the markers below only feed the progress
output.
"""
import importlib
import re
from dataclasses import dataclass, field

ROUTE_NAME = "virage-reference"
TITLE_ID = "7952987A"
CONSOLE = "series-x"
RUNNER_ID = re.compile(r"^[a-z0-9-]{1,24}$")

# Variables of the runner family that change what is rendered, how it is presented, or what the game simulates, by
# suffix (names as in alder v0.7.4, Birch v1.1.0 and spruce v2.7). Any of them may be set only when the preset itself
# names it in its `env`.
_COMMON_FORBIDDEN = (
    "UPSCALER", "UPSCALER_SCALE", "FRAME_RATE", "FRAME_GENERATION", "FRAME_GENERATOR", "REFLEX",
    "SHARPENING", "TEXTURE_DETAIL", "PERF_OVERLAY", "GAME_DIR",
)
_ALDER_BIRCH_FORBIDDEN = (
    "ULTRAWIDE", "MODS_DIR", "NO_MODS", "SHARPENER", "DISPLAY_MODE", "HDR", "RR", "RT", "RT_FAST_TRACE",
    "VSYNC", "NO_TEARING", "MIP_BIAS", "DRAW_SCALE", "CROWD_DENSITY", "TRAFFIC_DENSITY",
    "BORDERLESS_STRETCH", "BORDERLESS_EXACT", "BORDERLESS_COMPOSED", "DEPTH_OF_FIELD", "VIGNETTE",
    "AIM_VIGNETTE", "DARK_EDGES", "HEAT_HAZE", "FIRST_PERSON", "PANEL_SCALE", "WEATHER_FIX",
    "FRAME_WARP_MAX_DEG",
)
FORBIDDEN_SUFFIXES = {
    "alder": _COMMON_FORBIDDEN + _ALDER_BIRCH_FORBIDDEN + ("RAIN_FIX", "ADAPTIVE_MIP_LIMITS", "AMD_FAST_FP",
                                                           "REPLAY_UNPACED"),
    "birch": _COMMON_FORBIDDEN + _ALDER_BIRCH_FORBIDDEN + ("PROFILE",),
    "spruce": _COMMON_FORBIDDEN + ("FRAME_CAP", "FAST_MATH", "RAY_TRACING", "HOST_MAX_WAVE", "SHADER_WAIT",
                                   "D3D12_DRED"),
}
FORBIDDEN_SUFFIXES["larp-generic"] = tuple(dict.fromkeys(
    FORBIDDEN_SUFFIXES["alder"] + FORBIDDEN_SUFFIXES["birch"] + FORBIDDEN_SUFFIXES["spruce"]))


@dataclass(frozen=True)
class RunnerProfile:
    name: str                  # "alder" | "birch" | "spruce" | "larp-generic" (and "kelvaroq" for Kelvaroq)
    prefix: str                # None for larp-generic: taken from the build's detection
    startup_timeout_s: int     # process start to the first plugin event
    accept_until_s: int        # last scripted accept (input method "script")
    settings_table: str        # key of the settings_ini option table
    forbidden_suffixes: tuple
    generic: bool = False      # results are labelled "generic profile"


# rbench knows no real runner by name: every runner of the family is flown with "larp-generic". The three named
# profiles below belong to stand-in runners (alder, birch, spruce) that exist only in practice mode and in the
# tests, where they keep the profile-specific paths exercised; no program in the world matches them.
# Start-up deadlines from the live tests: the first start of a host describes its pipelines again while the game waits
# at its loading screen (alder 172 s, Birch 190 s, spruce 233 s to the anchor with a warm cache; a cold spruce cache
# can take 17 minutes). A generic runner gets the longest.
PROFILES = {
    "alder": RunnerProfile("alder", "LARP", 600, 150, "alder", FORBIDDEN_SUFFIXES["alder"]),
    "birch": RunnerProfile("birch", "BIRCH", 600, 300, "birch", FORBIDDEN_SUFFIXES["birch"]),
    "spruce": RunnerProfile("spruce", "SPRUCE", 1200, 600, "spruce", FORBIDDEN_SUFFIXES["spruce"]),
    "larp-generic": RunnerProfile("larp-generic", None, 1200, 600, "alder", FORBIDDEN_SUFFIXES["larp-generic"],
                                  generic=True),
}
NAMED_PROFILES = ("alder", "birch", "spruce")
KELVAROQ = "kelvaroq"
KELVAROQ_ENGINE_EXE = "kelvaroq-engine.exe"
KELVAROQ_CLI_EXE = "kelvaroq-cli.exe"
KELVAROQ_PROFILE = RunnerProfile(KELVAROQ, None, 0, 0, "", ())


@dataclass(frozen=True)
class RunnerDef:
    """What runone, supervise and presets use for one runner build."""
    name: str                  # runner id: ASCII slug [a-z0-9-]{1,24}; run folder names use it
    display_name: str          # the user's name for it (any text, shown only)
    profile: RunnerProfile
    prefix: str                # environment prefix without the underscore ("LARP", "TEQUILA"); None for Kelvaroq
    exe_name: str
    startup_timeout_s: int
    accept_until_s: int
    build_key: str = None      # None for Kelvaroq and for a runner of an old configuration file
    kind: str = "library"      # library | configured | fake | kelvaroq
    build: dict = field(default=None, compare=False, hash=False, repr=False)      # build.json of the library
    record: dict = field(default=None, compare=False, hash=False, repr=False)     # runner.json of the library

    def var(self, suffix):
        return "%s_%s" % (self.prefix, suffix)


def _builtin(name, kind="configured", build_key=None):
    profile = PROFILES[name]
    return RunnerDef(name, name, profile, profile.prefix, "%s.exe" % name, profile.startup_timeout_s,
                     profile.accept_until_s, build_key, kind)


# The three runners of an old configuration file (runners.alder.exe ...) and of fake mode, by their profile names.
SOURCE_RUNNERS = {name: _builtin(name) for name in NAMED_PROFILES}
ALL_RUNNERS = NAMED_PROFILES + (KELVAROQ,)

PROVIDERS = ("shvi", "vise")
INPUT_METHODS = ("keys", "script")
DEFAULT_INPUT = {"shvi": "keys", "vise": "script"}

# What the runner copies beside its exe; a host gets the same (hosts.sync_host).
HOST_ITEMS = ("D3D12", "dlss", "streamline", "ultrawide", "pipeline-lists", "bindings.ini")

# A runner or engine of this name that is not ours means the user started a game.
FOREIGN_PROCESSES = ("alder.exe", "birch.exe", "spruce.exe", "larp.exe", KELVAROQ_ENGINE_EXE)
BUILD_PROCESSES = ("cargo.exe", "rustc.exe")
BLOCKING_PROCESSES = FOREIGN_PROCESSES + BUILD_PROCESSES
# With "fake": true the real names are not looked at (the user may be playing
# while tests run); this name stands in for "a foreign runner" in the tests.
FAKE_FOREIGN_PROCESS = "rbench-fake-foreign.exe"

# Inherited variables with these prefixes never reach a runner: Birch v1.1.0
# reads LARP_* as its own, and the runners hash unknown PREFIX_* variables
# into a cache identity. A runner's own prefix is stripped as well (strip_prefixes).
ENV_STRIP_PREFIXES = ("LARP_", "BIRCH_", "SPRUCE_", "KELVAROQ_", "VICTORY_", "BENCHMARK_", "VISE_",
                      "VKD3D_", "RBENCH_")
# Variable suffixes the harness must never set for a runner (both change the
# cache identity), and plugin or engine variables that belong to Kelvaroq.
FORBIDDEN_RUNNER_SUFFIXES = ("MODS_DIR", "NO_MODS")
FORBIDDEN_VARIABLES = ("BENCHMARK_FRAME_FILE", "BENCHMARK_POST_PHYSICS_TICK", "KELVAROQ_KEYS_FILE")


class UnknownRunner(KeyError):
    """No runner (or no build of it) by that id."""

    def __str__(self):
        return str(self.args[0]) if self.args else "unknown runner"


_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# (text to find in a log line, progress text, repeat). Lines are shown once
# unless repeat is true.
LOG_MARKERS = (
    ("mapped at ", "title image mapped", False),
    ("swap chain: presenting to a window", "swap chain up", False),
    ("pipelines: those of the title's creations in earlier runs are queued", "pipelines queued", False),
    ("startup queue drained", "start-up pipelines made", False),
    ("the title gets its input", "start-up pipelines made, input released", False),
    ("render phases are built", "render phases built", False),
    ("input script: played on pad slot 0", "input script accepted", False),
    ("input script: refused", "WARNING input script refused", False),
    ("input script: not read", "WARNING input script not read", False),
    ("DLSS: feature made", "DLSS feature made", False),
    ("first-chance exception", "WARNING first-chance exception", True),
    ("unhandled exception", "WARNING unhandled exception", True),
    ("title: aborts", "WARNING title aborts", True),
    ("stall: ", "WARNING stall reported by the runner", True),
    ("pipelines: no progress for", "WARNING pipelines make no progress", True),
    ("title: suspending", "runner is closing", False),
    ("title: ending", "runner ended its title", False),
    ("title exited with", "title exited", False),
)


def strip_ansi(text):
    return _ANSI.sub("", text)


def progress_marker(line):
    """(index, progress text, repeat) of the first marker found in a log line, or None."""
    for index, (needle, text, repeat) in enumerate(LOG_MARKERS):
        if needle in line:
            return index, text, repeat
    return None


def is_source_runner(name):
    """True for the names of the three named profiles (the runners of an old configuration file)."""
    return name in SOURCE_RUNNERS


def get(name):
    """The definition of a runner of an old configuration file (alder, birch, spruce); KeyError for anything else."""
    return SOURCE_RUNNERS[name]


def is_kelvaroq(runner_id):
    return getattr(runner_id, "name", runner_id) == KELVAROQ


def strip_prefixes(runner=None):
    """The prefixes of inherited variables that never reach a runner: the family's, Kelvaroq's, the plugin's, this
    tool's, and the runner's own prefix (a generic runner's TEQUILA_ is no less part of its cache identity)."""
    prefixes = list(ENV_STRIP_PREFIXES)
    prefix = getattr(runner, "prefix", None)
    if prefix and prefix + "_" not in prefixes:
        prefixes.append(prefix + "_")
    return tuple(prefixes)


# ---------------------------------------------------------------- profiles from what an exe says

def profile_for(detected):
    """The profile for an exe from its detection (inspect_exe.inspect() result or build.json `exe`): the 4.2 table.
    Raises ValueError for an exe rbench cannot fly."""
    detected = detected or {}
    if detected.get("ok") is False:
        raise ValueError("not a runner rbench can fly: %s" % (detected.get("reason") or "refused by the detection"))
    prefix = str(detected.get("prefix") or "").strip().upper()
    if not prefix:
        raise ValueError("not a runner rbench can fly: no environment prefix (<P>_DATA_DIR, <P>_CACHE_DIR, ...)")
    build_id = str(detected.get("build_id") or "").strip().upper()
    exe_name = str(detected.get("exe_name") or detected.get("name") or "").strip().lower()
    if prefix == "LARP" and (build_id.startswith("ALDER") or exe_name == "alder.exe"):
        return PROFILES["alder"]
    if prefix == "BIRCH":
        return PROFILES["birch"]
    if prefix == "SPRUCE":
        return PROFILES["spruce"]
    return PROFILES["larp-generic"]


def profile_of_run(run):
    """(profile name, prefix) of a run from its run.json: rbench-run-2 records them in its runner block; an
    rbench-run-1 run is mapped by its runner's name (alder, birch, spruce: itself and its prefix; kelvaroq:
    kelvaroq). (None, None) when it cannot be told."""
    block = (run or {}).get("runner") if isinstance(run, dict) else None
    block = block if isinstance(block, dict) else {}
    profile = block.get("profile")
    if isinstance(profile, str) and profile:
        prefix = block.get("prefix")
        if not prefix and profile in PROFILES:
            prefix = PROFILES[profile].prefix
        return profile, prefix if prefix else None
    name = block.get("name")
    if name in PROFILES and name in NAMED_PROFILES:
        return name, PROFILES[name].prefix
    if name == KELVAROQ:
        return KELVAROQ, None
    return None, None


# ---------------------------------------------------------------- which runner a run uses

def _library():
    """The runner library (WP-E2), or None while it is not part of this build."""
    try:
        return importlib.import_module("rbench.library")
    except ImportError:
        return None


def kelvaroq_def():
    return RunnerDef(KELVAROQ, "Kelvaroq", KELVAROQ_PROFILE, None, KELVAROQ_ENGINE_EXE, 0, 0, None, "kelvaroq")


def _library_record(library, cfg, runner_id):
    try:
        record = library.get_runner(cfg, runner_id)
    except (KeyError, LookupError, FileNotFoundError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _from_library(library, cfg, runner_id, record, build_key):
    key = build_key
    if not key:
        try:
            key = library.default_build(cfg, runner_id)
        except (KeyError, LookupError, FileNotFoundError, ValueError):
            key = None
    if not key:
        raise UnknownRunner("runner %s has no build yet: add one first" % runner_id)
    try:
        build = library.get_build(cfg, runner_id, key)
    except (KeyError, LookupError, FileNotFoundError, ValueError):
        build = None
    if not isinstance(build, dict):
        raise UnknownRunner("runner %s has no build %s" % (runner_id, key))
    detected = dict(record.get("detected") or {})
    detected.update({name: value for name, value in (build.get("exe") or {}).items() if value is not None})
    if "exe_name" not in detected and detected.get("name"):
        detected["exe_name"] = detected["name"]
    named = build.get("profile") or record.get("profile")
    profile = PROFILES[named] if named in PROFILES else profile_for(detected)
    prefix = str(detected.get("prefix") or profile.prefix or "").upper()
    if not prefix:
        raise UnknownRunner("runner %s build %s: its exe's environment prefix is not recorded" % (runner_id, key))
    exe_name = detected.get("exe_name") or "%s.exe" % runner_id
    display = record.get("display_name") or record.get("name") or runner_id
    return RunnerDef(runner_id, str(display), profile, prefix, str(exe_name), profile.startup_timeout_s,
                     profile.accept_until_s, str(key), "library", build, record)


def resolve(cfg, runner_id, build_key=None):
    """The RunnerDef of a runner id and one of its builds (the default build when None). KeyError (UnknownRunner)
    when there is no such runner or build."""
    if isinstance(runner_id, RunnerDef):
        return runner_id
    if not isinstance(runner_id, str) or not runner_id:
        raise UnknownRunner("no runner named")
    if runner_id == KELVAROQ:
        return kelvaroq_def()
    library = _library()
    if library is not None:
        record = _library_record(library, cfg, runner_id)
        if record is not None:
            return _from_library(library, cfg, runner_id, record, build_key)
    configured = (cfg or {}).get("runners") or {}
    fake = bool((cfg or {}).get("fake"))
    if runner_id in SOURCE_RUNNERS and (runner_id in configured or fake):
        kind = "configured" if runner_id in configured else "fake"
        wanted = None if kind == "configured" else "fake"
        if build_key not in (None, wanted):
            raise UnknownRunner("runner %s has no build %s (%s)" % (
                runner_id, build_key, "a runner of the configuration file has one" if kind == "configured"
                else "a fake runner has the build fake"))
        return _builtin(runner_id, kind, wanted)
    known = ", ".join(runner_ids(cfg)) or "none"
    raise UnknownRunner("unknown runner %r (known: %s)" % (runner_id, known))


def runner_ids(cfg):
    """The ids a run may name: the library's runners, the runners of an old configuration file, the fake stand-ins
    in fake mode, and kelvaroq."""
    ids = []
    library = _library()
    if library is not None:
        try:
            for entry in library.list_runners(cfg) or []:
                identifier = entry.get("id") if isinstance(entry, dict) else entry
                if isinstance(identifier, str) and identifier not in ids:
                    ids.append(identifier)
        except Exception:                                   # another owner's code: a list without it, never a crash
            pass
    for name in NAMED_PROFILES:
        if name not in ids and (name in ((cfg or {}).get("runners") or {}) or (cfg or {}).get("fake")):
            ids.append(name)
    ids.append(KELVAROQ)
    return ids


def build_label(runner):
    """How results name the build: "v0.7.6 (release, exe 7424562e)", "main@0f331e0 (built here)",
    "alder.exe (picked, exe 03501e89)", "configured exe", "fake build"."""
    build = runner.build or {}
    source = build.get("source") or {}
    exe = build.get("exe") or {}
    sha8 = str(exe.get("sha256") or "")[:8]
    kind = source.get("kind")
    if runner.kind == "kelvaroq":
        return "Kelvaroq"
    if runner.kind == "fake":
        return "fake build"
    if runner.kind == "configured":
        return "configured exe"
    if kind == "release":
        return "%s (release%s)" % (source.get("tag") or runner.build_key, ", exe %s" % sha8 if sha8 else "")
    if kind == "source":
        commit = str(source.get("commit") or "")[:7]
        ref = source.get("ref") or "source"
        return "%s@%s (built here)" % (ref, commit) if commit else "%s (built here)" % ref
    if kind == "picked":
        return "%s (picked%s)" % (source.get("file_name") or runner.exe_name, ", exe %s" % sha8 if sha8 else "")
    return str(build.get("label") or runner.build_key or "build")


def build_kind(runner):
    if runner.kind in ("kelvaroq", "fake", "configured"):
        return runner.kind
    kind = ((runner.build or {}).get("source") or {}).get("kind")
    return kind if kind in ("release", "source", "picked") else "library"


def build_record(runner, exe_sha256=None):
    """The run.json `build` block (rbench-run-2)."""
    build = runner.build or {}
    source = build.get("source") or {}
    exe = build.get("exe") or {}
    return {"key": runner.build_key, "kind": build_kind(runner), "label": build_label(runner),
            "repo": source.get("repo"), "tag": source.get("tag"), "commit": source.get("commit"),
            "exe_sha256": exe.get("sha256") or exe_sha256, "toolchain": source.get("toolchain")}
