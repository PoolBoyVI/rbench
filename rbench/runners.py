"""The three source runners: names, environment prefixes, timeouts, and the
log lines the supervisor shows as progress.

The runners share one loader design and one log style; what differs is held
here. Liveness of a runner is "new bytes in runner.log", never a parsed line:
the markers below only feed the progress output.
"""
import re
from dataclasses import dataclass

ROUTE_NAME = "virage-reference"
TITLE_ID = "7952987A"
CONSOLE = "series-x"


@dataclass(frozen=True)
class RunnerDef:
    name: str
    prefix: str               # environment prefix without the underscore
    exe_name: str
    startup_timeout_s: int    # process start to the first plugin event
    accept_until_s: int       # last scripted accept (input method "script")

    def var(self, suffix):
        return "%s_%s" % (self.prefix, suffix)


# Start-up deadlines from the live tests (continuation notes, section 3): the
# first start of a host describes its pipelines again while the game waits at
# its loading screen (vodka 172 s, Kovak 190 s, yotikz 233 s to the anchor with
# a warm cache; a cold yotikz cache can take 17 minutes).
SOURCE_RUNNERS = {
    "vodka": RunnerDef("vodka", "LARP", "vodka.exe", 600, 150),
    "kovak": RunnerDef("kovak", "KOVAK", "kovak.exe", 600, 300),
    "yotikz": RunnerDef("yotikz", "YOTIKZ", "yotikz.exe", 1200, 600),
}
KELVAROQ = "kelvaroq"
KELVAROQ_ENGINE_EXE = "kelvaroq-engine.exe"
KELVAROQ_CLI_EXE = "kelvaroq-cli.exe"
ALL_RUNNERS = ("vodka", "kovak", "yotikz", KELVAROQ)

PROVIDERS = ("shvi", "vise")
INPUT_METHODS = ("keys", "script")
DEFAULT_INPUT = {"shvi": "keys", "vise": "script"}

# What the runner copies beside its exe; a host gets the same (hosts.sync_host).
HOST_ITEMS = ("D3D12", "dlss", "streamline", "ultrawide", "pipeline-lists", "bindings.ini")

# A runner or engine of this name that is not ours means the user started a game.
FOREIGN_PROCESSES = ("vodka.exe", "kovak.exe", "yotikz.exe", "larp.exe", KELVAROQ_ENGINE_EXE)
BUILD_PROCESSES = ("cargo.exe", "rustc.exe")
BLOCKING_PROCESSES = FOREIGN_PROCESSES + BUILD_PROCESSES
# With "fake": true the real names are not looked at (the user may be playing
# while tests run); this name stands in for "a foreign runner" in the tests.
FAKE_FOREIGN_PROCESS = "rbench-fake-foreign.exe"

# Inherited variables with these prefixes never reach a runner: Kovak v1.1.0
# reads LARP_* as its own, and the runners hash unknown PREFIX_* variables
# into a cache identity.
ENV_STRIP_PREFIXES = ("LARP_", "KOVAK_", "YOTIKZ_", "KELVAROQ_", "VICTORY_", "BENCHMARK_", "VISE_",
                      "VKD3D_", "RBENCH_")
# Variable suffixes the harness must never set for a runner (both change the
# cache identity), and plugin or engine variables that belong to Kelvaroq.
FORBIDDEN_RUNNER_SUFFIXES = ("MODS_DIR", "NO_MODS")
FORBIDDEN_VARIABLES = ("BENCHMARK_FRAME_FILE", "BENCHMARK_POST_PHYSICS_TICK", "KELVAROQ_KEYS_FILE")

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
    return name in SOURCE_RUNNERS


def get(name):
    """The definition of a source runner; KeyError for anything else."""
    return SOURCE_RUNNERS[name]
