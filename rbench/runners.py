# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Runners: profiles, the runners a run may use, and the log lines the supervisor shows as progress.

A runner in a run is a library entry (an ASCII id and a display name the user chose), one of its builds, and the
profile every runner of the family is flown with (design 4.2, 7.3.3). There is one profile, "larp-generic": the
environment prefix the build's exe itself uses, the variables that must not be set, the start-up deadline, and the
preset's settings checked against the exe's own strings. The checks, settings and expectations follow the build's
environment prefix, never the runner's id, so "juniper" (prefix JUNIPER) gets the full set.

Where a runner comes from (resolve): the runner library (rbench.library, its records app-runner-1 and app-build-1);
a runner of a configuration file in the old form (bench.py --config, runners.alder.exe ...); and, with "fake": true,
the practice runners alder, birch and spruce.

Liveness of a runner is "new bytes in runner.log", never a parsed line: the markers below only feed the progress
output. One of them has a name, MAPPED_MARKER: a deadline may be counted from the moment that line is read, and a
runner that never prints it is not ended for that.

The providers (the ways a flight gets into a runner's process) have one table here, PROVIDER_TRAITS: how a run
starts, what is pressed, which input methods fit, whose host folder is used, what must be verified first, and who
may offer it. The lists the command line, the jobs and the settings accept are derived from it. It lives in this
module because this one imports nothing else of the package, so every reader can import it.
"""
import importlib
import re
from dataclasses import dataclass, field

ROUTE_NAME = "virage-reference"
TITLE_ID = "7952987A"
CONSOLE = "series-x"
RUNNER_ID = re.compile(r"^[a-z0-9-]{1,24}$")

# Variables of the runner family that change what is rendered, how it is presented, or what the game simulates, by
# suffix. Any of them may be set only when the preset itself names it in its `env`.
FORBIDDEN_SUFFIXES = (
    "UPSCALER", "UPSCALER_SCALE", "FRAME_RATE", "FRAME_GENERATION", "FRAME_GENERATOR", "REFLEX",
    "SHARPENING", "TEXTURE_DETAIL", "PERF_OVERLAY", "GAME_DIR",
    "ULTRAWIDE", "MODS_DIR", "NO_MODS", "SHARPENER", "DISPLAY_MODE", "HDR", "RR", "RT", "RT_FAST_TRACE",
    "VSYNC", "NO_TEARING", "MIP_BIAS", "DRAW_SCALE", "CROWD_DENSITY", "TRAFFIC_DENSITY",
    "BORDERLESS_STRETCH", "BORDERLESS_EXACT", "BORDERLESS_COMPOSED", "DEPTH_OF_FIELD", "VIGNETTE",
    "AIM_VIGNETTE", "DARK_EDGES", "HEAT_HAZE", "FIRST_PERSON", "PANEL_SCALE", "WEATHER_FIX",
    "FRAME_WARP_MAX_DEG",
    "RAIN_FIX", "ADAPTIVE_MIP_LIMITS", "AMD_FAST_FP", "REPLAY_UNPACED",
    "PROFILE",
    "FRAME_CAP", "FAST_MATH", "RAY_TRACING", "HOST_MAX_WAVE", "SHADER_WAIT", "D3D12_DRED",
)


@dataclass(frozen=True)
class RunnerProfile:
    name: str                  # "larp-generic"
    startup_timeout_s: int     # process start to the first plugin event, counted again from every sign in the
                               # runner's log that it gets on with its shaders (supervise.Supervisor)
    accept_until_s: int        # last scripted accept (input method "script")
    forbidden_suffixes: tuple
    generic: bool = True       # results are labelled "generic profile"


# rbench knows no runner by name: every runner of the family is flown with "larp-generic".
# Start-up deadline from the live tests: the first start of a host describes its pipelines again while the game waits
# at its loading screen (172 s to 233 s to the anchor with a warm cache; a cold cache can take 17 minutes, and on a
# laptop more than 20).
GENERIC = RunnerProfile("larp-generic", 1200, 600, FORBIDDEN_SUFFIXES)
PROFILES = {"larp-generic": GENERIC}
# The end of a start that still gets on with its shaders: so long after the process start, whatever the log says.
STARTUP_LONGEST_S = 3600

# The fake runners of practice mode ("fake": true) and of the tests, and the environment prefix each one uses.
PRACTICE_RUNNERS = ("alder", "birch", "spruce")
PRACTICE_PREFIXES = {"alder": "LARP", "birch": "BIRCH", "spruce": "SPRUCE"}


@dataclass(frozen=True)
class RunnerDef:
    """What runone, supervise and presets use for one runner build."""
    name: str                  # runner id: ASCII slug [a-z0-9-]{1,24}; run folder names use it
    display_name: str          # the user's name for it (any text, shown only)
    profile: RunnerProfile
    prefix: str                # environment prefix without the underscore ("LARP", "JUNIPER")
    exe_name: str
    startup_timeout_s: int
    accept_until_s: int
    build_key: str = None      # None for a runner of an old configuration file
    kind: str = "library"      # library | configured | fake
    build: dict = field(default=None, compare=False, hash=False, repr=False)      # build.json of the library
    record: dict = field(default=None, compare=False, hash=False, repr=False)     # runner.json of the library

    def var(self, suffix):
        return "%s_%s" % (self.prefix, suffix)


def _builtin(name, kind="configured", build_key=None):
    return RunnerDef(name, name, GENERIC, PRACTICE_PREFIXES[name], "%s.exe" % name, GENERIC.startup_timeout_s,
                     GENERIC.accept_until_s, build_key, kind)


# The three runners of an old configuration file (runners.alder.exe ...) and of fake mode, by their ids.
SOURCE_RUNNERS = {name: _builtin(name) for name in PRACTICE_RUNNERS}
ALL_RUNNERS = PRACTICE_RUNNERS


# ---------------------------------------------------------------- providers: what differs between them

# How a run starts. The one pair of words every module uses for it: here, in the route's table, in the camera
# check, in the data folder's answer and in run.json at save.start (start_of_run).
START_SAVE = "save"                 # the game loads the benchmark save
START_NEW_GAME = "new_game"         # no save is copied; the flight file starts the game anew
STARTS = (START_SAVE, START_NEW_GAME)
# What must be verified before a run can start (preflight) and again when the run is staged.
NEEDS = ("hook_pack", "hook_pack+vise", "flight_file")


@dataclass(frozen=True)
class HookWords:
    """How the supervisor words the first phase of a run, until the flight code is at work in the game."""
    before: str                # where a failure of that phase happened: "before the hook was up"
    ready: str                 # the log line that ends the phase


@dataclass(frozen=True)
class ProviderTraits:
    """One provider: a way the flight gets into a runner's process, and what follows from it. The other modules
    ask these fields instead of testing a provider's name. What a provider does to put its files in place is in
    rbench.providers."""
    name: str
    start: str                 # START_SAVE or START_NEW_GAME
    presses_accept: bool       # accept presses carry the game from its first screen into the loaded save
    nudges_camera: bool        # the camera is nudged now and then, so that the game does not cut to its idle one
    inputs: tuple              # the input methods it goes with; the first is its default
    host: str                  # the provider whose host folder a run uses (its own name: it has one itself)
    proxy: bool                # rbench's own proxy is put beside the program, so it must be built
    needs: str                 # one of NEEDS
    container_required: bool   # a missing settings profile container refuses a live run (else: a warning)
    hook_words: HookWords
    offered_to_jobs: bool      # jobs, the saved defaults and the window may name it (else: `run` alone)


_PROVIDER_ROWS = (
    ProviderTraits("shvi", START_SAVE, True, True, ("keys", "script"), "shvi", True, "hook_pack", True,
                   HookWords("before the hook was up", "hook ready (shvi)"), True),
    # VISE brings a proxy of its own and takes it out again after the run, so it has a host folder of its own.
    ProviderTraits("vise", START_SAVE, True, True, ("script",), "vise", False, "hook_pack+vise", True,
                   HookWords("before the hook was up", "hook ready (vise)"), True),
    # VIrage's flight file starts a new game by itself: nothing is pressed and no camera is nudged. It uses the
    # host folder of "shvi" (the same proxy beside the same program), because a folder of its own would make every
    # build's first flight slow: the folder is part of a runner's warm-cache identity. Nothing clicks through a
    # first-run screen here, so a missing profile container does not refuse the run.
    ProviderTraits("virage", START_NEW_GAME, False, False, ("none",), "shvi", True, "flight_file", False,
                   HookWords("before the flight file had changed the game", "the flight file changed the game"),
                   False),
)
# By name, the default provider first.
PROVIDER_TRAITS = {row.name: row for row in _PROVIDER_ROWS}
PROVIDERS = tuple(PROVIDER_TRAITS)
DEFAULT_PROVIDER = PROVIDERS[0]
INPUT_METHODS = tuple(dict.fromkeys(method for row in _PROVIDER_ROWS for method in row.inputs))
DEFAULT_INPUT = {row.name: row.inputs[0] for row in _PROVIDER_ROWS}
# What a job, the saved defaults and the window may name.
JOB_PROVIDERS = tuple(row.name for row in _PROVIDER_ROWS if row.offered_to_jobs)
JOB_INPUT_METHODS = tuple(dict.fromkeys(method for row in _PROVIDER_ROWS if row.offered_to_jobs
                                        for method in row.inputs))


class UnknownProvider(KeyError):
    """No provider by that name."""

    def __str__(self):
        return str(self.args[0]) if self.args else "unknown provider"


def traits(provider=None):
    """The row of PROVIDER_TRAITS for a provider; the default provider's for None. KeyError (UnknownProvider) for
    any other name."""
    try:
        return PROVIDER_TRAITS[DEFAULT_PROVIDER if provider is None else provider]
    except (KeyError, TypeError):
        raise UnknownProvider("unknown provider %r" % (provider,)) from None


# What the runner copies beside its exe; a host gets the same (hosts.sync_host).
HOST_ITEMS = ("D3D12", "dlss", "streamline", "ultrawide", "pipeline-lists", "bindings.ini")

# A runner or engine of this name that is not ours means the user started a game. The programs of the library come to
# them (runone.blocking_names).
FOREIGN_PROCESSES = ("alder.exe", "birch.exe", "spruce.exe", "larp.exe")
BUILD_PROCESSES = ("cargo.exe", "rustc.exe")
# With "fake": true the real names are not looked at (the user may be playing
# while tests run); this name stands in for "a foreign runner" in the tests.
FAKE_FOREIGN_PROCESS = "rbench-fake-foreign.exe"

# Inherited variables with these prefixes never reach a runner: a runner of
# the family may read LARP_* as its own, and the runners hash unknown PREFIX_*
# variables into a cache identity. A runner's own prefix is stripped as well (strip_prefixes).
# VIRAGE_: VIrage's flight file reads its switches from the game's environment, and an inherited one would make it
# do something else than the flight rbench asked for.
ENV_STRIP_PREFIXES = ("LARP_", "BIRCH_", "SPRUCE_", "VICTORY_", "BENCHMARK_", "VISE_", "VIRAGE_", "VKD3D_",
                      "RBENCH_")
# Variable suffixes the harness must never set for a runner (both change the
# cache identity), and plugin variables it must never set. The last three belong to VIrage's flight file: with
# the first it samples its own counters inside the game once a second, where rbench measures only from outside,
# and with the other two it runs its route scout in place of the flight.
FORBIDDEN_RUNNER_SUFFIXES = ("MODS_DIR", "NO_MODS")
FORBIDDEN_VARIABLES = ("BENCHMARK_FRAME_FILE", "BENCHMARK_POST_PHYSICS_TICK", "BENCHMARK_METRICS_DIR",
                       "VIRAGE_SCOUT", "BENCHMARK_SCOUT_DIR")


class UnknownRunner(KeyError):
    """No runner (or no build of it) by that id."""

    def __str__(self):
        return str(self.args[0]) if self.args else "unknown runner"


_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# The runner's own word that the game's image is in its memory. It has a name so that a deadline can be counted
# from this line without knowing its place among the markers.
MAPPED_MARKER = "mapped at "

# What rbench's own proxy writes into its log about the file it was told to load (proxy/worker.c): the path it
# loads, and that Windows loaded it. They stand here because the watch of a run's start and the practice runner
# need them, and this module imports nothing else of the package: a module that only wants these words must not
# load the checks for them.
PROXY_LOG = "proxy.log"
PROXY_LOADING = "hook: loading "
PROXY_LOADED = "hook: loaded at "

# (text to find in a log line, progress text, repeat). Lines are shown once
# unless repeat is true.
LOG_MARKERS = (
    (MAPPED_MARKER, "title image mapped", False),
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
# Those of them that say that every queued shader is made. Which of the three a runner prints first differs.
SHADERS_MADE = ("startup queue drained", "the title gets its input", "render phases are built")


def strip_ansi(text):
    return _ANSI.sub("", text)


def progress_marker(line):
    """(index, progress text, repeat) of the first marker found in a log line, or None."""
    for index, (needle, text, repeat) in enumerate(LOG_MARKERS):
        if needle in line:
            return index, text, repeat
    return None


def is_source_runner(name):
    """True for the ids of the three practice runners (also the runners of an old configuration file)."""
    return name in SOURCE_RUNNERS


def get(name):
    """The definition of a runner of an old configuration file (alder, birch, spruce); KeyError for anything else."""
    return SOURCE_RUNNERS[name]


def strip_prefixes(runner=None):
    """The prefixes of inherited variables that never reach a runner: the family's, the plugin's, this tool's, and
    the runner's own prefix (a generic runner's JUNIPER_ is no less part of its cache identity)."""
    prefixes = list(ENV_STRIP_PREFIXES)
    prefix = getattr(runner, "prefix", None)
    if prefix and prefix + "_" not in prefixes:
        prefixes.append(prefix + "_")
    return tuple(prefixes)


# ---------------------------------------------------------------- profiles from what an exe says

def profile_for(detected):
    """The profile for an exe from its detection (inspect_exe.inspect() result or build.json `exe`): the one
    profile, for every exe rbench can fly. Raises ValueError for an exe it cannot."""
    detected = detected or {}
    if detected.get("ok") is False:
        raise ValueError("not a runner rbench can fly: %s" % (detected.get("reason") or "refused by the detection"))
    prefix = str(detected.get("prefix") or "").strip().upper()
    if not prefix:
        raise ValueError("not a runner rbench can fly: no environment prefix (<P>_DATA_DIR, <P>_CACHE_DIR, ...)")
    return GENERIC


def profile_of_run(run):
    """(profile name, prefix) of a run from its run.json: rbench-run-2 records the prefix in its runner block; an
    rbench-run-1 run of a practice runner is mapped by its runner's name (alder, birch, spruce: its prefix). The
    profile name is "larp-generic" whatever the run recorded. (None, None) when it cannot be told."""
    block = (run or {}).get("runner") if isinstance(run, dict) else None
    block = block if isinstance(block, dict) else {}
    profile = block.get("profile")
    name = block.get("name")
    prefix = block.get("prefix")
    if isinstance(profile, str) and profile:
        return GENERIC.name, prefix or PRACTICE_PREFIXES.get(profile)
    if isinstance(name, str) and name in PRACTICE_PREFIXES:
        return GENERIC.name, prefix or PRACTICE_PREFIXES[name]
    return None, None


def start_of_run(run):
    """How a run started, from its run.json: "save" (the game loaded a save) or "new_game" (no save was copied and
    the flight file started the game anew). "new_game" only when the record itself says so, in save.start. Every
    other record is "save": a run made before a record could say it started from a save, and a record that is
    damaged or says anything else is never taken for a new game.

    The one place that answers this: what reads a run (its ranking values, its checks, its words) asks here and
    never looks at the provider's name."""
    save = run.get("save") if isinstance(run, dict) else None
    start = save.get("start") if isinstance(save, dict) else None
    return START_NEW_GAME if isinstance(start, str) and start == START_NEW_GAME else START_SAVE


# ---------------------------------------------------------------- which runner a run uses

def _library():
    """The runner library (WP-E2), or None while it is not part of this build."""
    try:
        return importlib.import_module("rbench.library")
    except ImportError:
        return None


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
    profile = GENERIC if build.get("profile") or record.get("profile") else profile_for(detected)
    prefix = str(detected.get("prefix") or "").upper()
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
    """The ids a run may name: the library's runners, the runners of an old configuration file, and the practice
    runners in fake mode."""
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
    for name in PRACTICE_RUNNERS:
        if name not in ids and (name in ((cfg or {}).get("runners") or {}) or (cfg or {}).get("fake")):
            ids.append(name)
    return ids


def build_label(runner):
    """How results name the build: "v0.7.6 (release, exe 7424562e)", "main@0f331e0 (built here)",
    "alder.exe (picked, exe 03501e89)", "configured exe", "fake build"."""
    build = runner.build or {}
    source = build.get("source") or {}
    exe = build.get("exe") or {}
    sha8 = str(exe.get("sha256") or "")[:8]
    kind = source.get("kind")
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
    if runner.kind in ("fake", "configured"):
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
