# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""One benchmark run, from preflight to clean-up; and "Play once".

The run of a runner of the family (a library runner, a runner of an old configuration file, or a fake one): preflight,
lock, prepare the run folder and the environment, start the frame capture, start the runner, supervise the flight,
close the runner, stop the capture, analyse, clean up.

Whatever happens after the lock was taken, clean-up runs: the runner we
started is gone, the capture is stopped, what the provider put beside the
host exe is removed, the lock is removed, and run.json says what happened.

How a run starts is a trait of its provider (runners.PROVIDER_TRAITS): from a copy of the benchmark save, or as a
new game that VIrage's flight file starts by itself. A new game copies no save, presses nothing and needs the
flight file where the others need the hook pack; preflight, the data folder, the record and the route fingerprint
follow the provider's row, never its name. run.json says which start it was at save.start ("save" or "new_game");
a record made before that word existed is a flight from a save (runners.start_of_run).

run.json is rbench-run-2 (design 7.3.3b): the runner block names the runner id, its display name, its profile and
prefix; the build block says which build of it ran. Every progress line is also a `stage` event, and the run sends
the typed events of design 7.3.4 (run_created, preflight, elevation, capture_ready, runner_started, runner_log,
loading, world_reached, pass, stop_requested, runner_stopped, analysis, run_finished) through `emit`.

A run that flies opens the feed of the Advanced page's live view (advlive.py) and hands it what its own threads have
in hand: the runner's lines, the typed events, each flight's start mark, the memory looks. What the feed says of
itself becomes run.json "live"; the looks of the measured lap are kept as memory.jsonl (memory.py); and when the
analysis is over the run's frames are kept in the form the Advanced page reads (advcache.py). None of the three
can fail a run.

play_once starts a runner build the normal way (no proxy, hook, plugin, capture or settings.ini pins) with a fresh
data folder, so that the player can make a settings profile or a free-roam save there.

The other owners' modules (presets, settings_ini, presentmon, capture, elevate, analyse, checks_api, report,
vendor, save, library, advcache) are imported late and by name, so that this module loads without them and a
missing one is reported in words.
"""
import importlib
import inspect
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback

from . import (__version__, advlive, config, datadir, display, events, fileio, hosts, inputs, inspect_exe, lock, memory,
               paths, providers, route, runners, shots, streamline, supervise, virage, weather, winutil)
from .events import Progress  # noqa: F401  (runone.Progress stays importable)

RUN_SCHEMA = "rbench-run-2"
# The capture's losses are looked at this often while a run flies, and this many dropped trace events end the run:
# a healthy flight drops none, a PC in the lost state drops several thousand a second.
CAPTURE_LOSS_LOOK_S = 2.0
CAPTURE_LOSS_STOP = 20000
# A runner that was just closed (by the run before this one in a job, or by the user) can be in Windows' list for some
# seconds more. A run looks again for so long before it is refused, because a refused run ends its job.
CLOSING_WAIT_S = 10.0

EXIT_CODES = {"complete": 0, "failed": 1, "incomplete": 3, "aborted": 5}
EXIT_USAGE = 2
EXIT_REFUSED = 4
FINAL_STATES = ("complete", "incomplete", "failed", "aborted")
TIMELINE_KEYS = ("capture_started", "runner_started", "hook_ready", "first_event", "finished", "runner_exited")
OTHER_MODULES = {
    "presets": "checks", "settings_ini": "checks", "checks_api": "checks",
    "presentmon": "measure", "analyse": "measure", "report": "measure",
    "vendor": "B",
    "capture": "D", "elevate": "D", "save": "B", "library": "E2",
    "advcache": "advanced",
}
PRESENTMON_VERSION = "2.6.1"
PLAY_PURPOSES = ("profile", "save")
# Two of runners.NEEDS, what a provider's row says must be verified before a run: the hook pack with VISE's own
# files beside it, and VIrage's flight file in place of the hook pack.
NEEDS_VISE = "hook_pack+vise"
NEEDS_FLIGHT_FILE = "flight_file"
# hook_pack.flight_file.version of a practice run in a build that pins no VIrage release: there is no file and no
# version to name.
PRACTICE_FLIGHT_FILE_VERSION = "practice"
SNAPSHOT_WITH_A_NEW_GAME = "provider %s starts a new game and uses no save: leave the save snapshot out"
_GAME_NOT_STARTED = "The game was not started."


class MissingModule(Exception):
    def __init__(self, name, error):
        Exception.__init__(self, "module rbench.%s (owner: %s) cannot be imported: %s" % (
            name, OTHER_MODULES.get(name, "?"), error))
        self.name = name


class UsageError(Exception):
    pass


class EnvError(Exception):
    pass


class _Abort(Exception):
    def __init__(self, code, detail):
        Exception.__init__(self, detail)
        self.code = code
        self.detail = detail


class _Failure(Exception):
    """A step of the run failed in a known way; code goes to run.json's failure."""

    def __init__(self, code, detail):
        Exception.__init__(self, detail)
        self.code = code
        self.detail = detail


def module(name):
    """Another owner's module, imported when it is first needed."""
    try:
        return importlib.import_module("rbench." + name)
    except ImportError as error:
        raise MissingModule(name, error)


def optional_module(name):
    """Another owner's module that this build may not have yet (capture, elevate, save, library): None then."""
    try:
        return importlib.import_module("rbench." + name)
    except ImportError:
        return None


def _accepts(function, name):
    try:
        return name in inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------- run.json

def run_json_path(run_dir):
    return os.path.join(run_dir, "run.json")


def read_run(run_dir):
    with open(run_json_path(run_dir), "r", encoding="utf-8") as handle:
        return json.load(handle)


def mark_abandoned(run_dir, code, detail, flag):
    """Finish the run.json of a run whose harness is gone (it still says prepared or running): status
    aborted, the failure and the flag given. A dry run and a run with a final status are left alone.
    Returns True when run.json was changed."""
    if not isinstance(run_dir, str) or not os.path.isfile(run_json_path(run_dir)):
        return False
    record = read_run(run_dir)
    if not isinstance(record, dict) or record.get("status") in FINAL_STATES \
            or "dry_run" in (record.get("flags") or []):
        return False
    record["status"] = "aborted"
    record["failure"] = {"code": code, "detail": detail}
    record["flags"] = _unique(list(record.get("flags") or []) + [flag])
    write_run(run_dir, record)
    return True


def write_run(run_dir, record):
    """Write run.json in one step, so that a reader never sees half a file."""
    temporary = run_json_path(run_dir) + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=1)
        handle.write("\n")
    fileio.replace(temporary, run_json_path(run_dir))


def final_status(planned, finished, aborted):
    """complete: every planned pass finished; incomplete: at least one;
    failed: none; aborted: stopped by the user or by a foreign process."""
    if aborted:
        return "aborted"
    if planned > 0 and finished >= planned:
        return "complete"
    return "incomplete" if finished > 0 else "failed"


def _unique(items):
    return list(dict.fromkeys(items))


# ---------------------------------------------------------------- the environment

def runtime_folders(host_dir, runtime_dirs=None):
    """(DLSS folder, Streamline folder) of a run: the shared runtime folders of the host record (dlss_dir and
    streamline_dir of hosts.sync_host for a library build, design 4.3) when it names them, else the folders beside
    the host's exe (a runner of an old configuration file copies them there)."""
    runtime_dirs = runtime_dirs or {}
    return (runtime_dirs.get("dlss_dir") or os.path.join(host_dir, "dlss"),
            runtime_dirs.get("streamline_dir") or os.path.join(host_dir, "streamline"))


def build_env(base_env, runner, run_dir, cache_dir, host_dir, preset_env, plugin_env, provider_env,
              extra_env=None, runtime_dirs=None):
    """The environment of the runner process (specification 5.1).

    Returns (full environment, the variables the harness set). Inherited
    variables of any runner (the runner's own prefix included), of the
    plugin, of VISE and of this tool are removed first: nothing may leak
    into a runner's cache identity. runtime_dirs: the host record (its
    dlss_dir and streamline_dir, see runtime_folders; with a
    shader_replace_dir of None the build has no such folder, and a runner
    that is given one that does not exist would stop at its start)."""
    strip = runners.strip_prefixes(runner)
    full = {name: value for name, value in base_env.items() if not name.upper().startswith(strip)}
    dlss_dir, streamline_dir = runtime_folders(host_dir, runtime_dirs)
    own = {
        runner.var("DATA_DIR"): os.path.join(run_dir, "data"),
        runner.var("CACHE_DIR"): cache_dir,
        runner.var("SHADER_REPLACE"): os.path.join(host_dir, hosts.SHADER_REPLACE),
        runner.var("DLSS_PATH"): dlss_dir,
        runner.var("STREAMLINE_DIR"): streamline_dir,
    }
    if (runtime_dirs or {}).get("shader_replace_dir", "") is None:
        del own[runner.var("SHADER_REPLACE")]
    for name, value in preset_env.items():
        if name in own:
            raise EnvError("the preset sets %s, which the harness sets itself" % name)
    own.update(preset_env)
    own.update(plugin_env)
    own.update(provider_env)
    own.update(extra_env or {})
    forbidden = [runner.var(suffix) for suffix in runners.FORBIDDEN_RUNNER_SUFFIXES]
    forbidden += list(runners.FORBIDDEN_VARIABLES)
    for name in own:
        if name.upper() in forbidden:
            raise EnvError("%s must never be set for a benchmark run" % name)
        if not isinstance(own[name], str):
            raise EnvError("%s is not a string: %r" % (name, own[name]))
    full.update(own)
    return full, own


def removed_variables(base_env, runner=None):
    strip = runners.strip_prefixes(runner)
    return sorted(name for name in base_env if name.upper().startswith(strip))


# ---------------------------------------------------------------- preflight and doctor

def _check(checks, identifier, state, detail):
    checks.append({"id": identifier, "state": state, "detail": detail})


def fake_speed():
    try:
        return max(1.0, float(os.environ.get("RBENCH_FAKE_SPEED") or 20))
    except ValueError:
        return 20.0


def display_state_now(cfg, moment="start", wait_s=winutil.DISPLAY_WAIT_S):
    """The display state (display.py) for a run or the doctor. With "fake": true it is a stand-in chosen by
    RBENCH_FAKE_DISPLAY (display.FAKE_VARIANTS), so that a fake run never depends on this PC's lid; moment (start
    or end) matters only to the stand-in that closes the lid during the run."""
    if cfg.get("fake"):
        state = display.fake_state(os.environ.get("RBENCH_FAKE_DISPLAY") or "", moment)
        state["utc"] = winutil.utc_iso()
        return state
    return winutil.display_state(wait_s)


def _display_check(checks, cfg, live):
    """The check "display": a real run is refused when the game's frames cannot be seen on any screen (the lid
    closed with no other screen, or the display off). A dry run or a fake run only reports it."""
    fake = bool(cfg.get("fake"))
    state = display_state_now(cfg, "start")
    level, detail = display.preflight_level(state)
    if level == "fail" and (fake or not live):
        level, detail = "warn", detail + " (%s goes on)" % ("a fake run" if fake else "a dry run")
    if fake:
        detail = "stand-in (\"fake\": true, RBENCH_FAKE_DISPLAY=%s): %s" % (
            os.environ.get("RBENCH_FAKE_DISPLAY") or "open", detail)
    _check(checks, "display", level, detail)
    checks[-1]["display_state"] = state


def blocking_names(cfg):
    """Process names that must not run beside a benchmark: (runners and engines, builds). With "fake": true
    the real names are left alone: the user may be playing while tests run."""
    if cfg.get("fake"):
        return (runners.FAKE_FOREIGN_PROCESS,), ()
    return tuple(module("library").program_names(cfg).union(runners.FOREIGN_PROCESSES)), runners.BUILD_PROCESSES


def is_foreign(cfg, pid, job=None):
    """Whether a process with a runner's name (blocking_names) is another runner. Not one of the run's own: the runner
    and all it starts are in its job object. Nor another program that only has the name, such as a launcher.exe or
    game.exe: its file says so. With "fake": true only a stand-in started from the work folder counts (another fake
    run's stand-in, for instance of a test suite beside this one, is not this run's business)."""
    if winutil.in_job(job, pid):
        return False
    image = winutil.process_image(pid)
    if cfg.get("fake"):
        return winutil.path_is_under(image, cfg["work_dir"])
    return bool(image) and inspect_exe.has_runner_mark(image)


def _blocking_running(cfg, wait_s=0.0, stopped=None):
    """The processes that must not run beside a benchmark. wait_s: while there is one, look again for so long, or until
    stopped() says that nobody waits any more."""
    foreign, builds = blocking_names(cfg)
    end = time.perf_counter() + wait_s
    while True:
        running = [p for p in winutil.processes_named(foreign + builds)
                   if p["name"].lower() in builds or is_foreign(cfg, p["pid"])]
        if not running or time.perf_counter() >= end or stopped is not None and stopped():
            return running
        time.sleep(0.1)


def resolve_runner(cfg, runner, build=None):
    """The RunnerDef of a runner id (or the RunnerDef itself); KeyError (runners.UnknownRunner) when unknown."""
    if isinstance(runner, runners.RunnerDef):
        return runner
    return runners.resolve(cfg, runner, build)


def library_runner_dir(cfg, runner_id):
    """<library>\\runners\\<id>: the library's own answer when it has one."""
    library = optional_module("library")
    if library is not None and hasattr(library, "runner_dir"):
        try:
            return library.runner_dir(cfg, runner_id)
        except Exception:                               # another owner's code: fall back to the layout
            pass
    return os.path.join(paths.library_dir(cfg), "runners", runner_id)


def cache_dir_of(cfg, definition, run_dir=None):
    """The runner's shader cache folder: configured (old configuration file), the library runner's cache\\, or, for
    a fake runner, the run folder's cache\\."""
    if definition.kind == "configured":
        return (cfg.get("runners", {}).get(definition.name) or {}).get("cache_dir") or ""
    if definition.kind == "fake" or cfg.get("fake"):
        return os.path.join(run_dir, "cache") if run_dir else ""
    return os.path.join(library_runner_dir(cfg, definition.name), "cache")


def _host_status(cfg, runner, provider):
    """hosts.host_status for a runner of an old configuration file (cfg, name, provider) or a library build
    (cfg, runner id, build key, provider: WP-E2's signature)."""
    if isinstance(runner, runners.RunnerDef) and runner.kind == "library":
        if _accepts(hosts.host_status, "build_key"):
            return hosts.host_status(cfg, runner.name, runner.build_key, provider)
        return {"state": "error", "host_dir": None, "starts": 0,
                "detail": "this build of rbench cannot host library runners yet: hosts.host_status(cfg, runner_id, "
                          "build_key, provider) is missing (WP-E2)"}
    return hosts.host_status(cfg, getattr(runner, "name", runner), provider)


def preflight(cfg, runner=None, provider=None, purpose="run", build=None, closing_s=0.0, stopped=None):
    """The checks a run needs, as a list of {"id", "state", "detail"} with
    state ok, warn, fail or skip. Nothing is changed. bench.py doctor prints
    the same list; a run is refused when any check fails.

    runner: a runner id, a RunnerDef, or None for every runner of the configuration.
    provider: the run's provider, or None for the default one (doctor). What it needs is read from its row in
    runners.PROVIDER_TRAITS, never from its name: the hook pack or VIrage's flight file, the proxy, whose host
    folder, and whether a run goes on without the settings profile container.
    purpose "dry" (a dry run starts nothing) turns the checks that only
    matter for a live run into warnings.
    closing_s: how long another runner that is running gets to be gone (CLOSING_WAIT_S). stopped: as in
    _blocking_running."""
    checks = []
    fake = bool(cfg.get("fake"))
    live = purpose != "dry"
    hard = "fail" if live else "warn"
    try:
        row = runners.traits(provider)
    except KeyError as error:
        # The other checks are still made, as for a runner that is not known: by the default provider's row.
        _check(checks, "provider", "fail", str(error))
        row = runners.traits()
    flight_file = row.needs == NEEDS_FLIGHT_FILE
    definition = None
    if runner is not None:
        try:
            definition = resolve_runner(cfg, runner, build)
        except KeyError as error:
            # The checks that do not depend on the runner (game, hook pack, profile) are still made.
            _check(checks, "runner", "fail", str(error).strip('"'))
        else:
            _check(checks, "runner", "ok", "%s (%s), profile %s%s, prefix %s, build %s" % (
                definition.display_name, definition.name, definition.profile.name,
                " (generic profile)" if definition.profile.generic else "", definition.prefix,
                runners.build_label(definition)))

    needed = ["presets", "presentmon", "settings_ini"]
    if not fake:
        needed.append("vendor")
    missing = []
    for name in needed:
        try:
            module(name)
        except MissingModule as error:
            missing.append(str(error))
    _check(checks, "modules", "fail" if missing else "ok",
           "; ".join(missing) if missing else "the modules a run needs are importable")
    late = []
    for name in ("analyse", "checks_api", "report"):
        try:
            module(name)
        except MissingModule as error:
            late.append(str(error))
    if late:
        _check(checks, "analysis-modules", "warn", "a run would be recorded but not analysed: " + "; ".join(late))

    if fake:
        _check(checks, "elevated", "skip", "not needed with \"fake\": true")
    elif optional_module("capture") is not None:
        _check(checks, "elevated", "ok", "the frame capture asks for its rights itself (capture broker)")
    elif winutil.is_elevated():
        _check(checks, "elevated", "ok", "this process is elevated")
    else:
        _check(checks, "elevated", hard, "this process is not elevated; PresentMon needs an elevated start")

    state, info = lock.lock_state(lock.lock_path(cfg["work_dir"]))
    if state == "live":
        _check(checks, "lock", "fail", "%s: %s held by process %s (runner %s, since %s)" % (
            lock.words(info), lock.LOCK_NAME, info.get("pid", "?"), info.get("runner", "?"),
            events.utc_words(info.get("utc", "?"))))
    elif state == "stale":
        _check(checks, "lock", "warn", "a stale %s of process %s exists (its run %s ended without clean-up): the "
               "next run removes it, but its frame capture may still be running; bench.py stop, from an elevated "
               "console, ends what is left and marks that run aborted" % (
                   lock.LOCK_NAME, (info or {}).get("pid", "unknown"), (info or {}).get("run_id", "?")))
    else:
        _check(checks, "lock", "ok", "no %s" % lock.LOCK_NAME)
    held = lock.busy(cfg["work_dir"])
    if held is not None and held["what"] == "job":
        _check(checks, "job", "fail", "a benchmark is on: %s held by process %s (job %s)" % (
            lock.JOB_LOCK_NAME, held["info"].get("pid", "?"), held["info"].get("job", "?")))
    if not fake:
        _capture_leftover_check(checks, cfg)

    launchers, opened = None if fake else optional_module("launchers"), []
    try:
        running = _blocking_running(cfg, closing_s, stopped)
        # Launchers, and what they started: a game in a launcher's folder can have a file name that no build has.
        for program in launchers.running(cfg) if launchers is not None else ():
            if program["pid"] not in [p["pid"] for p in running]:
                (running if is_foreign(cfg, program["pid"]) else opened).append(program)
    except OSError as error:
        _check(checks, "processes", "fail", "the process list cannot be read: %s" % error)
    else:
        if running:
            # Beside a live run it may be that run's own game, which must not be closed: "lock" says what is on.
            _check(checks, "processes", hard, "running now: %s%s" % (
                ", ".join("%s (process %d)" % (p["name"], p["pid"]) for p in running),
                "" if state == "live" else ". Quit the game or close that program, then start again"))
        else:
            _check(checks, "processes", "ok", "no runner, engine or build is running")
    names = sorted({program["name"] for program in opened})
    if names:
        words = ("is", "it", "it", "itself") if len(names) == 1 else ("are", "them", "they", "themselves")
        _check(checks, "launcher", "warn", "%s %s open. Close %s: %s could update %s or start a game during the run"
               % (" and ".join(names), *words))

    folders = paths.check_data_paths(cfg)
    broken = paths.rule_sentences(folders)
    problems = ["%s. Step 1 of the setup offers a folder that works" % "; ".join(broken)] if broken else []
    for folder in folders:
        problems += ["%s: %s" % (folder["words"], text) for text in folder["access"]]
    if not os.path.isdir(cfg["work_dir"]):
        problems.append("the work folder does not exist: %s" % cfg["work_dir"])
    _check(checks, "work-folder", "fail" if problems else "ok", "; ".join(problems) or (", ".join(
        "%s %s" % (folder["words"], folder["path"]) for folder in folders)
        if any(cfg.get(key) for key in config.FOLDER_KEYS) else cfg["work_dir"]))
    _display_check(checks, cfg, live)

    if fake:
        for identifier in ("game", "presentmon", "flight-file" if flight_file else "vendor", "host"):
            _check(checks, identifier, "skip", "not checked with \"fake\": true")
        found = datadir.find_container(cfg, row.start)
        if found["state"] in ("ok", "unlisted"):
            _check(checks, "profile", "ok", found["detail"])
        else:
            _check(checks, "profile", "skip", "not required with \"fake\": true; a fake run records that "
                   "no settings profile container was in place")
        return checks

    game = cfg.get("game_exe") or ""
    if flight_file:
        _flight_file_game_check(checks, game)
    elif game and os.path.isfile(game):
        _check(checks, "game", "ok", game)
    else:
        _check(checks, "game", "fail", "game_exe is not a file: %r" % game)

    capture = optional_module("capture")
    if capture is None:
        exe = cfg["presentmon_exe"]
        if not os.path.isfile(exe):
            _check(checks, "presentmon", "fail", "PresentMon is missing: %s" % exe)
        elif hosts.sha256_file(exe).upper() != cfg["presentmon_sha256"]:
            _check(checks, "presentmon", "fail", "PresentMon's SHA-256 is not the pinned one: %s" % exe)
        else:
            _check(checks, "presentmon", "ok", "%s, hash as pinned" % exe)
    elif hasattr(capture, "status"):
        # capture.status (WP-D) starts nothing and asks for nothing: is a capture possible here, and how.
        try:
            found = capture.status(cfg) or {}
        except Exception as error:                       # another owner's code: named, never a crash
            _check(checks, "presentmon", "warn", "the frame capture cannot be checked: %s: %s" % (
                type(error).__name__, error))
        else:
            detail = "backend %s: %s" % (found.get("backend", "?"), found.get("detail") or "")
            _check(checks, "presentmon", "ok" if found.get("ready") else hard, detail.rstrip(": "))

    if flight_file:
        # Such a run uses nothing of the hook pack, so the pack's state neither refuses nor passes it. The helper's
        # sentences say what to do themselves. A dry run is refused too: it stages the file like a live one.
        found = providers.flight_file_preflight(cfg)
        _check(checks, "flight-file", "fail" if found["problems"] else "ok",
               " ".join(found["problems"]) if found["problems"] else found["ok"])
    else:
        vendor_problems = _vendor_problems(cfg)
        # The profile container has a check of its own below; it is not said twice.
        vendor_problems = [text for text in vendor_problems if "profile container" not in text]
        if row.needs == NEEDS_VISE:
            vise = providers.vendor_paths(cfg)["vise_dir"]
            vendor_problems += ["VISE's %s is missing in %s" % (name, vise)
                                for name in providers.VISE_ROOT_FILES
                                if not os.path.isfile(os.path.join(vise, name))]
        _check(checks, "vendor", "fail" if vendor_problems else "ok",
               "; ".join(vendor_problems) + " (run: bench.py setup)" if vendor_problems
               else "hook pack verified")
    found = datadir.find_container(cfg, row.start)
    if found["state"] == "ok":
        _check(checks, "profile", "ok", "settings profile container: " + found["detail"])
    elif found["state"] == "unlisted":
        _check(checks, "profile", "warn", "settings profile container: %s; its hashes are recorded from the "
               "copy" % found["detail"])
    elif found["state"] == "missing" and not row.container_required:
        # Nothing is pressed in such a run, so nothing can click through the game's first-run setup.
        _check(checks, "profile", "warn", "settings profile container: %s. The run goes on without it, and is then "
               "ranked only with runs that had none either" % found["detail"])
    else:
        # Without it the game shows its first-run setup, and the accept presses would click through it. A
        # container that is there and cannot be used refuses every run: the user's snapshot needs a look.
        _check(checks, "profile", hard, "settings profile container: " + found["detail"])
    if row.proxy:
        proxy = providers.proxy_build_path()
        _check(checks, "proxy", "ok" if os.path.isfile(proxy) else "fail",
               proxy if os.path.isfile(proxy) else "the proxy DLL is not built: %s (run: bench.py setup)" % proxy)

    try:
        building = winutil.processes_named(runners.BUILD_PROCESSES)
    except OSError:
        building = []
    targets = ([definition] if definition is not None else []) if runner is not None else _all_runners(cfg)
    for target in targets:
        name = target.name
        if building:
            # Hashing the installed exe holds it open: a build that finishes then cannot replace it.
            _check(checks, "host-" + name, "warn", "not checked while a build runs (%s): reading the runner's exe "
                   "could make the build fail" % ", ".join(sorted({p["name"] for p in building})))
            continue
        # Asked with the provider's own name: hosts knows whose host folder its runs use.
        status = _host_status(cfg, target, row.name)
        identifier = "host-" + name
        if status["state"] == "current":
            _check(checks, identifier, "ok", "%s, %s, started %d time(s)" % (
                status["host_dir"], status["detail"], status["starts"]))
        elif status["state"] == "stale":
            _check(checks, identifier, "warn", "%s; the host is copied again when the run starts" % status["detail"])
        elif status["state"] == "missing" and target.kind == "library":
            # A library build's host is made by the run itself (sync_host): nothing to refuse, as its text says.
            _check(checks, identifier, "note", status["detail"])
        elif status["state"] == "missing":
            _check(checks, identifier, hard, status["detail"] + ("" if live else "; a dry run copies it"))
        else:
            _check(checks, identifier, "fail", status["detail"])
        if status["state"] not in ("no-source", "error") and (status["state"] == "stale" or not status["starts"]):
            _check(checks, "first-start-" + name, "note", "%s has not been started from this host yet; %s" % (
                name, first_start_text(target)))
        cache = cache_dir_of(cfg, target)
        if cache and os.path.isdir(cache):
            _check(checks, "cache-" + name, "ok", cache)
        elif target.kind == "configured":
            _check(checks, "cache-" + name, "fail", "the shader cache folder is missing: %r (a cold cache "
                   "takes many minutes to fill and falsifies a run)" % cache)
        elif cache:
            _check(checks, "cache-" + name, "note", "the shader cache folder %s does not exist yet: the first run "
                   "of this runner fills it (10 to 15 minutes at the loading screen, on some PCs longer) and is likely "
                   "not to count; fly it once, then again for a result" % cache)
        if target.kind == "library":
            _nvprofile_check(checks, cfg, target)
    return checks


def _nvprofile_check(checks, cfg, target):
    """The note "nvprofile-<runner>" on an NVIDIA card, for a build whose NVIDIA profile was never applied (or whose
    program says that it is not set). Never a reason to refuse the run; the page has the button for it."""
    hint = module("library").nvprofile_hint(cfg, target.name, target.build_key)
    if hint and gpu_vendor({}) == "nvidia":
        _check(checks, "nvprofile-" + target.name, "note", hint)
        checks[-1]["build"] = target.build_key


def _all_runners(cfg):
    """Every runner of the library (its default build) and of an old configuration file, for a preflight
    without a runner (doctor). A runner that does not resolve is left out: its own run names the problem."""
    found = []
    for identifier in runners.runner_ids(cfg):
        try:
            found.append(resolve_runner(cfg, identifier))
        except KeyError:
            continue
    return found


def _flight_file_game_check(checks, game):
    """The check "game" of a run flown by VIrage's flight file. The file finds the game in the runner's memory by
    the header of the program this path names, and gives up without a word when the two differ. So the rule Setup
    applies to a picked file (firstrun.check_game) is applied again: its problems refuse the run, its warnings are
    a note."""
    from . import firstrun                              # late: firstrun starts its own runs through this module
    if not game:
        _check(checks, "game", "fail", "no game file is chosen. Pick the game's program in rbench's Setup.")
        return
    found = firstrun.check_game(game)
    if found["problems"]:
        _check(checks, "game", "fail", "the game file cannot be used (%s): %s. Pick the game's program again in "
               "rbench's Setup." % (game, "; ".join(found["problems"])))
    else:
        _check(checks, "game", "ok", game)
    if found["warnings"]:
        _check(checks, "game-name", "note", "; ".join(found["warnings"]))


def _vendor_problems(cfg):
    """The problems of the hook pack: vendor.verify_hook_pack (WP-B) when it exists, else the older
    vendor.verify_vendor."""
    try:
        vendor = module("vendor")
    except MissingModule as error:
        return [str(error)]
    try:
        if hasattr(vendor, "verify_hook_pack"):
            result = vendor.verify_hook_pack(cfg) or {}
            return [str(text) for text in result.get("problems") or []]
        return [str(text) for text in vendor.verify_vendor(cfg)]
    except Exception as error:                          # another owner's code: report, never crash
        return ["the hook pack check failed: %s: %s" % (type(error).__name__, error)]


def _capture_leftover_check(checks, cfg):
    """A PresentMon capture that a dead run left running keeps writing every process of the runner's exe name
    into that run's folder, with no time limit (only bench.py stop or the next run's capture ends it)."""
    try:
        left = module("presentmon").leftovers(cfg["presentmon_exe"])
    except Exception as error:                          # another owner's code: report, never crash
        _check(checks, "capture-leftover", "warn", "cannot be checked: %s: %s" % (type(error).__name__, error))
        return
    if left.get("session") or left.get("process_ids"):
        _check(checks, "capture-leftover", "warn", "a frame capture of an earlier run is still running (trace "
               "session bench_pm_frames %s, PresentMon process(es) %s): bench.py stop, from an elevated console, "
               "ends it; a new run's capture also clears it first" % (
                   "present" if left.get("session") else "not seen",
                   ", ".join(str(pid) for pid in left.get("process_ids") or []) or "none"))
    elif left.get("session") is None:
        _check(checks, "capture-leftover", "note", "whether a frame capture of an earlier run still runs cannot "
               "be seen without elevation")
    else:
        _check(checks, "capture-leftover", "ok", "no frame capture of an earlier run is running")


def _finish_stale_run(found, log):
    """The run named by a stale lock never finished its run.json: say so there (it would stay running)."""
    if mark_abandoned(found.get("run_dir"), "harness_gone", "the harness ended without its clean-up (found by "
                      "the next run, which removed its stale lock)", "harness_gone"):
        log("run.json of %s marked aborted: its harness ended without clean-up" % found.get("run_id", "?"))


def first_start_text(runner):
    """What a person should know before the first start of a host (runner: a RunnerDef or a profile name)."""
    if not isinstance(runner, runners.RunnerDef):
        runner = runners.PROFILES.get(runner) or runners.get(runner)
    return ("the first start of a host is slow: the runner describes its pipelines again while the game waits "
            "at its loading screen (live tests: about 3 to 4 minutes to the world; with an empty shader cache 12 "
            "minutes and more); rbench waits %d minutes for the world, and up to %d while the runner's log shows that "
            "it gets on with its shaders" % (runner.startup_timeout_s // 60, runners.STARTUP_LONGEST_S // 60))


def longest_start_s(start):
    """How long a run may wait for the world, however well its runner gets on with the shaders. The flight file that
    starts a new game gives up by itself after the wait the route gives it (route.STARTS; part of the fingerprint):
    there rbench's own end comes first, with its own words."""
    if start == runners.START_SAVE:
        return runners.STARTUP_LONGEST_S
    return min(runners.STARTUP_LONGEST_S, route.start_row(start).startup_timeout_s)


def refusals(checks):
    return [check for check in checks if check["state"] == "fail"]


def format_check(check):
    mark = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL", "skip": "skip", "note": "note"}.get(
        check["state"], check["state"])
    return "[%s] %s: %s" % (mark, check["id"], check["detail"])


# ---------------------------------------------------------------- analysis

def summarize(run_dir, log):
    """Analyse, check and report a run folder. Each step runs even when the one
    before it failed. Returns the flags of the steps that failed. Sends an
    `analysis` event per step when log is a Progress."""
    flags = []
    event = getattr(log, "event", None) or (lambda *args, **kwargs: None)
    steps = (("analyse", "analyse_run", "analysis_failed", "analysis", "frames"),
             ("checks_api", "run_checks", "checks_failed", "checks", "checks"),
             ("report", "write_report", "report_failed", "report", "report"))
    for name, function, flag, word, step in steps:
        event("analysis", step=step, done=False)
        try:
            getattr(module(name), function)(run_dir)
            log("%s written" % {"analysis": "results.json", "checks": "checks.json", "report": "report.md"}[word])
            event("analysis", step=step, done=True)
        except MissingModule as error:
            flags.append(flag)
            log("WARNING no %s: %s" % (word, error))
            event("analysis", step=step, done=True, failed=str(error))
        except Exception as error:                      # another owner's code must not end the clean-up
            flags.append(flag)
            log("WARNING the %s failed: %s: %s" % (word, type(error).__name__, error))
            for line in traceback.format_exc().rstrip().splitlines()[-6:]:
                log("    " + line)
            event("analysis", step=step, done=True, failed="%s: %s" % (type(error).__name__, error))
    return flags


def _keep_frames(cfg, run_dir, log):
    """Keep the run's frames in the form the Advanced page reads, now that nothing is measured: the page can then
    show this run while the job's next run flies, when it may not read a frame file. Raises no flag and never
    raises: the page reads the frames itself when this did not work. It never waits either: when the page is
    reading another run's frames at this moment, this run's are left for the page."""
    try:
        count = module("advcache").keep(cfg, run_dir)
        if count is not None:
            log("frames kept for the Advanced page (%d frames)" % count)
    except Exception as error:
        log("the frames were not kept for the Advanced page (%s: %s); the page reads them when it is opened"
            % (type(error).__name__, error))
    except KeyboardInterrupt:           # Ctrl+C in the run's last second: the run is over and stays as it is
        log("the frames were not kept for the Advanced page (interrupted); the page reads them when it is opened")


def _keep_frames_at_the_end(run, status, log):
    """The last thing a run does, AFTER its clean-up: its record is saved for the last time, its lock is free and
    the PC is no longer kept awake, so that nothing of the run waits for the second reading of its frame file.
    Not after a stop, an abort or a hurry: somebody wants the PC back, and the page reads the frames itself when
    it is opened. It gets no record and raises nothing: it cannot fail, mark or change the run."""
    if status == "aborted" or run.abort is not None or run.hurry:
        return
    _keep_frames(run.cfg, run.run_dir, log)


def check_counts(run_dir):
    """{pass, warn, fail, unknown}: how many checks of checks.json ended so (zeros when there is none)."""
    counts = {"pass": 0, "warn": 0, "fail": 0, "unknown": 0}
    try:
        with open(os.path.join(run_dir, "checks.json"), "r", encoding="utf-8") as handle:
            checks = json.load(handle).get("checks") or []
    except (OSError, ValueError, AttributeError, TypeError):
        return counts
    items = checks.values() if isinstance(checks, dict) else checks
    for item in items:
        if isinstance(item, dict):
            status = str(item.get("status") or item.get("state") or "unknown")
            counts[status if status in counts else "unknown"] += 1
    return counts


def fps_mean(run_dir):
    try:
        with open(os.path.join(run_dir, "results.json"), "r", encoding="utf-8") as handle:
            value = json.load(handle).get("fps_mean_of_zones")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def run_verdict(run_dir):
    """The verdict of a run as its report.md gives it (report.validity over run.json, results.json and
    checks.json), so that the console, `bench.py list` and the report never disagree. None when it cannot be
    worked out."""
    try:
        report = module("report")
        loaded = report.load_run(run_dir)
        return report.validity(loaded["run"], loaded["results"], loaded["checks"])["verdict"]
    except Exception:                                   # another owner's code: a missing verdict, never a crash
        return None


def result_line(run_dir):
    """One line of figures for the end of a run, or "" when there are none."""
    parts = []
    try:
        with open(os.path.join(run_dir, "results.json"), "r", encoding="utf-8") as handle:
            results = json.load(handle)
        if isinstance(results.get("fps_mean_of_zones"), (int, float)):
            parts.append("mean of the zones' fps %.2f over %d zone(s)" % (
                results["fps_mean_of_zones"], len(results.get("zones") or [])))
    except (OSError, ValueError, AttributeError):
        pass
    verdict = run_verdict(run_dir)
    if verdict:
        parts.append("verdict %s (report.md says why)" % verdict)
    return "; ".join(parts)


# ---------------------------------------------------------------- one run

USER_STOP_ORIGINS = "Stop in the app, or rbench-cli stop"


def stop_request_words(request):
    """The failure detail of a run stopped by a stop request (LIVE-RUN.stop): who asked, and from where when the
    marker says so (its "origin", e.g. "rbench-cli stop"); the app's Stop and rbench-cli stop both ask as "user"."""
    request = request or {}
    by = request.get("by") or "user"
    if by == "user":
        origin = request.get("origin")
        return "a stop was requested by the user (%s)" % (origin if isinstance(origin, str) and origin
                                                          else USER_STOP_ORIGINS)
    return "a stop was requested (by %s)" % by


class _Run:
    """Everything one run holds, so that clean-up can undo it from any point."""

    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        self.event = getattr(log, "event", None) or (lambda *args, **kwargs: None)
        self.fake = bool(cfg.get("fake"))
        self.lock = lock.RunLock(cfg["work_dir"])
        self.definition = None
        self.capture_factory = None
        self.stop_said = False
        self.record = None
        self.run_dir = None
        self.host = None
        self.provider = None
        self.staged = False
        self.proc = None
        self.runner_log = None
        self.job = None
        self.hwnd = None
        self.capture = None
        self.capture_started = False
        self.capture_stopped = False
        self.timing = supervise.Timing()
        self.flags = []
        self.abort = None           # (code, detail) once someone asked to stop
        self.hurry = False          # the console is closing: no long waits
        self.cleanup_done = threading.Event()
        self.next_stop_look = 0.0
        # How often LIVE-RUN.stop is looked for. A fake run is fake_speed() times shorter, so it looks that much
        # more often: a stop asked for during its flight is seen before the flight is over.
        self.stop_look_s = max(0.05, 1.0 / fake_speed()) if self.fake else 1.0
        self.supervisor = None
        self.dry_run = False
        self.lock_taken = 0.0
        self.display_start = None
        self.display_end = None
        self.screenshots = None     # shots.hours_of the route when pictures of the warm lap are wanted (shots.py)
        self.save_snapshot = None   # a save snapshot id that replaces the active one for this run
        self.next_loss_look = 0.0

    def capture_gone_deaf(self, now):
        """A stop reason once Windows has dropped so many trace events that the capture is lost (a state a PC can
        be in for hours, cured by a restart): better said in the first seconds than after the whole flight. None
        while all is well, and for a capture whose losses cannot be read while it runs."""
        if now < self.next_loss_look or self.capture is None:
            return None
        self.next_loss_look = now + CAPTURE_LOSS_LOOK_S
        look = getattr(self.capture, "lost_so_far", None)
        try:
            lost = look() if look else None
        except Exception:
            lost = None
        if lost is None or lost < CAPTURE_LOSS_STOP:
            return None
        return ("capture_not_receiving",
                "Windows is not handing the frame data to the recorder (%d trace events dropped so far), so this "
                "flight could not be measured and was stopped early. This is a state of the PC, not of the runner: "
                "restart the PC and run again" % lost)

    def should_abort(self):
        if self.abort is None:
            now = time.perf_counter()
            deaf = self.capture_gone_deaf(now)
            if deaf is not None:
                self.abort = deaf
                self.stop_said = True           # nobody asked for this stop: the reason is the run's failure text
                self.flags.append("capture_not_receiving")
                self.log("STOPPING: %s" % deaf[1])
                return self.abort
            if now >= self.next_stop_look:
                self.next_stop_look = now + self.stop_look_s
                request = lock.read_stop(self.cfg["work_dir"])
                if request is not None:
                    by = request.get("by") or "user"
                    self.abort = ("stop_requested", stop_request_words(request))
                    if request.get("force"):
                        self.hurry = True
                    self.say_stop(by, bool(request.get("force")))
        else:
            self.look_for_force()
            if not self.stop_said:
                self.say_stop({"user_abort": "console", "console_closed": "console"}.get(self.abort[0], "user"),
                              self.hurry)
        return self.abort

    def look_for_force(self):
        """A Force stop that follows a normal Stop (design 2.3): while a stop is under way, LIVE-RUN.stop is read
        again at most once a second, and a request with force: true sets hurry (the runner is ended at once)."""
        if self.hurry or self.abort is None:
            return
        now = time.perf_counter()
        if now < self.next_stop_look:
            return
        self.next_stop_look = now + 1.0
        request = lock.read_stop(self.cfg["work_dir"])
        if request is not None and request.get("force"):
            self.hurry = True
            self.log("a forced stop was requested: no more waiting")

    def hurried(self):
        """The hurry callable for the waits of a stop (supervise.stop_runner): true once the
        console closes, a second Ctrl+C comes or a forced stop is requested, also after a normal Stop."""
        self.look_for_force()
        return self.hurry

    def say_stop(self, by, force):
        if not self.stop_said:
            self.stop_said = True
            self.event("stop_requested", by=by if by in ("user", "console", "shutdown", "deadline") else "user",
                       force=bool(force))

    def check(self):
        reason = self.should_abort()
        if reason:
            raise _Abort(*reason)

    def save(self):
        if self.record is not None and self.run_dir and os.path.isdir(self.run_dir):
            self.record["flags"] = _unique(self.record.get("flags", []) + self.flags)
            write_run(self.run_dir, self.record)


def _install_handlers(run):
    """Ctrl+C and Ctrl+Break ask for a controlled stop instead of raising
    somewhere in the middle; a second one cuts the waits short. Closing the
    console window does both at once and holds Windows off until clean-up is
    done. Returns a function that puts the old handlers back."""
    previous = {}

    def on_signal(signum, frame):
        if run.abort is None:
            run.abort = ("user_abort", "stopped by the user (Ctrl+C)")
        else:
            run.hurry = True

    def on_close(event):
        run.abort = run.abort or ("console_closed", "the console window was closed")
        run.hurry = True
        run.cleanup_done.wait(4.5)

    if threading.current_thread() is threading.main_thread():
        for name in ("SIGINT", "SIGBREAK"):
            number = getattr(signal, name, None)
            if number is not None:
                previous[number] = signal.signal(number, on_signal)
    token = winutil.add_console_close_handler(on_close)

    def restore():
        for number, handler in previous.items():
            signal.signal(number, handler)
        winutil.remove_console_close_handler(token)

    return restore


def planned_run_id(runner_id, preset_name):
    return "%s-%s-%s" % (winutil.utc_stamp(), runner_id, preset_name)


def _new_run_dir(cfg, runner, preset_name, run_id=None):
    """Create runs/<UTC stamp>-<runner id>-<preset> (run_id first, when given). Two runs cannot share a
    second: wait for the next one when the name is taken."""
    root = config.runs_dir(cfg)
    os.makedirs(root, exist_ok=True)
    for _ in range(5):
        run_id = run_id or "%s-%s-%s" % (winutil.utc_stamp(), runner, preset_name)
        run_dir = os.path.join(root, run_id)
        try:
            os.mkdir(run_dir)
            return run_id, run_dir
        except FileExistsError:
            run_id = None
            time.sleep(1.05)
    raise OSError("cannot create a new run folder in %s" % root)


def _fake_host(cfg, runner, provider):
    """With "fake": true there is no installed runner: an empty folder stands
    in for the host and Python runs rbench/fake_runner.py. It gets a host record
    of its own, so that its first start is told as for a real host.

    The folder is named as a real host is: after the provider whose host folder the run uses (hosts.host_provider),
    which the record names too. A name that is no provider ("play") stays as it is."""
    definition = runner if isinstance(runner, runners.RunnerDef) else runners.get(runner)
    owner = hosts.host_provider(provider)
    folder = os.path.join(config.hosts_dir(cfg), "fake-%s-%s" % (definition.name, owner))
    os.makedirs(folder, exist_ok=True)
    if hosts.read_record(folder) is None:
        hosts._write_record(folder, {"schema": hosts.RECORD_SCHEMA, "runner": definition.name, "provider": owner,
                                     "host_dir": folder, "fake": True, "copied_utc": winutil.utc_iso(),
                                     "starts": 0})
    return {"host_dir": folder, "exe": paths.python_exe(), "exe_name": definition.exe_name,
            "exe_sha256": None, "version": "fake", "source_commit": None}


def fake_runner_path():
    """The fake runner of fake mode and the tests: part of the package, so an installed app has it too."""
    return os.path.join(paths.app_root(), "rbench", "fake_runner.py")


def fake_command(cfg, definition, console, extra_args=("--execute",)):
    game = cfg.get("game_exe") or "game_scarlett_master.exe"
    # -B: an installed app's folder holds only the image's files (no __pycache__ next to the package).
    return [paths.python_exe(), "-I", "-B", fake_runner_path(), "run", game] + list(extra_args) + ["--console", console]


def sync_host(cfg, definition, provider):
    """The host folder of a runner build: hosts.sync_host(cfg, runner id, build key, provider) for a library
    build (WP-E2's signature), hosts.sync_host(cfg, name, provider) for a runner of an old configuration file."""
    if definition.kind == "library":
        if not _accepts(hosts.sync_host, "build_key"):
            raise _Failure("host_failed", "this build of rbench cannot host library runners yet: "
                           "hosts.sync_host(cfg, runner_id, build_key, provider) is missing (WP-E2)")
        return hosts.sync_host(cfg, definition.name, definition.build_key, provider)
    return hosts.sync_host(cfg, definition.name, provider)


def gpu_vendor(machine):
    """nvidia, amd, intel or other: winutil.gpu_info() (WP-D) when this build has it, else the adapter's name."""
    info = getattr(winutil, "gpu_info", None)
    if info is not None:
        try:
            vendor = (info() or {}).get("vendor")
            if vendor:
                return vendor
        except Exception:                               # another owner's code: fall back to the name
            pass
    name = str((machine or {}).get("gpu") or "").lower()
    for vendor, words in (("nvidia", ("nvidia", "geforce", "rtx", "quadro")), ("amd", ("amd", "radeon")),
                          ("intel", ("intel", "arc "))):
        if any(word in name for word in words):
            return vendor
    return "other"


# What "Apply NVIDIA profile" (library.apply_nvprofile, WP-E2) last recorded for a build, in runner.json
# nvprofile[<build key>].state, as run.json runner.nvprofile says it (design 7.3.3b: set, unset or unknown).
# "nothing_to_do" is the runner's answer when the profile is already set or there is no NVIDIA driver: set on an
# NVIDIA card, not known on another. A declined prompt, a time-out or no elevation module changed nothing that is
# known. Without a record the runner's own log line decides (WP-R's check reads it first). What the runner's program
# said itself (look_at_nvprofile, below) is recorded there too ("by": "runner"), as set, unset or nothing_to_do: the
# last then only means that it finds no NVIDIA driver settings, which leaves the question open.
NVPROFILE_STATES = {"set": "set", "failed": "unset", "needs_admin": "unset", "unset": "unset"}


def nvprofile_state(definition, vendor=None):
    """set, unset or unknown: the runner build's NVIDIA profile as the library recorded it."""
    recorded = (definition.record or {}).get("nvprofile")
    entry = recorded.get(definition.build_key) if isinstance(recorded, dict) and definition.build_key else None
    state = entry.get("state") if isinstance(entry, dict) else entry
    if state is None:
        state = (definition.build or {}).get("nvprofile")
    if state == "nothing_to_do":
        asked = isinstance(entry, dict) and entry.get("by") == "runner"
        return "set" if vendor == "nvidia" and not asked else "unknown"
    return NVPROFILE_STATES.get(state, "unknown") if isinstance(state, str) else "unknown"


def look_at_nvprofile(cfg, definition, host, log, vendor=None):
    """Just before a real start of a library build on an NVIDIA card: a program that can tell whether its NVIDIA
    profile is set is asked (library.look_nvprofile), so that rbench knows it also when the runner or the user set
    it. The start goes on whatever comes of it. True when the program says that it is not set: after a play it is
    asked once more then."""
    if definition.kind != "library" or (vendor or gpu_vendor({})) != "nvidia":
        return False
    try:
        found = module("library").look_nvprofile(cfg, definition.name, definition.build_key, host["exe"])
    except Exception as error:                          # another owner's code: named, never a reason not to start
        log("the runner could not be asked about its NVIDIA profile: %s" % error)
        return False
    if found is None:
        return False
    if definition.record is not None:
        definition.record["nvprofile"] = {definition.build_key: found}      # what nvprofile_state reads for this run
    if found["state"] != "unset":
        return False
    log("the runner says that its NVIDIA profile is not set: it may open a box about it. \"Apply NVIDIA profile\" "
        "(Runners, Builds) sets it")
    return True


def runner_block(cfg, definition, host, vendor=None):
    """The run.json runner block (rbench-run-2); vendor: the graphics vendor (machine.gpu_vendor)."""
    return {"name": definition.name, "display_name": definition.display_name,
            "profile": definition.profile.name, "prefix": definition.prefix, "generic": definition.profile.generic,
            "exe_name": definition.exe_name, "integrity": None,
            "rights_setting": (cfg.get("advanced") or {}).get("runner_rights", "standard"),
            "nvprofile": nvprofile_state(definition, vendor),
            "version": (host or {}).get("version"), "source_commit": (host or {}).get("source_commit"),
            "exe_sha256": (host or {}).get("exe_sha256"), "host_dir": (host or {}).get("host_dir"),
            "process_id": None}


def _base_record(run_id, label, runner_block, preset, route_data, zones, warm, provider, input_method,
                 passes, machine, display_start=None, build_block=None, job=None, start=runners.START_SAVE):
    """The record of a run as it stands before anything is prepared. start: how the run starts (the provider's
    trait). A flight from a save gets its route fingerprint here. A new game's fingerprint names the file that
    flew, which is only known once the run is staged: it stays open here (_late_fingerprint fills it in), and the
    save block says at once that no save is used, so that a run which fails while it is prepared is never read as
    a flight from a save."""
    machine = dict(machine or {})
    machine.setdefault("gpu_vendor", gpu_vendor(machine))
    fingerprint = None
    if start == runners.START_SAVE and hasattr(route, "fingerprint"):
        try:
            fingerprint = route.fingerprint(route_data, list(zones), bool(warm))
        except Exception:                               # another owner's code: a missing field, never a crash
            fingerprint = None
    return {
        "schema": RUN_SCHEMA,
        "tool_version": __version__,
        "id": run_id,
        "created_utc": winutil.utc_iso(),
        "label": label or "",
        "runner": runner_block,
        "build": build_block or {"key": None, "kind": None, "label": None},
        "preset": dict({"name": preset.get("name"), "sha256": preset.get("sha256"),
                        "content_sha256": preset.get("content_sha256")},
                       # A preset of the user's own is on this PC only: the run keeps the whole of it.
                       **({"definition": {key: value for key, value in preset.items()
                                          if key not in ("sha256", "content_sha256")}}
                          if str(preset.get("name")).startswith("mine-") else {})),
        "route": {"name": route_data["name"], "sha256": route_data["sha256"], "fingerprint": fingerprint,
                  "zones": list(zones), "warm_lap": bool(warm),
                  # Only when the job asked for another weather than the route's own (weather.py).
                  **({"weather": route_data["chosen_weather"]} if route_data.get("chosen_weather") else {})},
        "provider": provider,
        "input": input_method,
        "passes": passes,
        "qpc_hz": winutil.qpc_hz(),
        "clock_sync": [winutil.clock_pair()],
        "command": [],
        "env": {},
        "vendor": {},
        "hook_pack": {},
        "save": {} if start == runners.START_SAVE else _no_save_block(start),
        "machine": machine,
        "job": dict(job) if job else None,
        # Whether the game's frames could be seen on a screen, at the start and at the end (display.py).
        "display_state": {"start": display_start, "end": None},
        "timeline_qpc": dict.fromkeys(TIMELINE_KEYS, 0),
        # "preparing" until the run folder is complete; a harness that dies
        # during the preparation leaves this value, and bench.py stop ends it.
        "status": "preparing",
        "failure": None,
        "flags": [],
        "capture": {},
    }


def _no_save_block(start, slots_before=None):
    """run.json save of a run that copies no save: the game starts anew. slots_before: the save slots found in the
    run's data folder before the start ([] when right); left out while nobody has looked. Never a hash and never a
    snapshot: the active save is not this run's, and a hash here would be read as the save the run flew from."""
    block = {"kind": "none", "start": start, "sha256": None, "snapshot": None}
    if slots_before is not None:
        block["slots_before"] = slots_before
    return block


def _save_slots(run, run_dir):
    """The save slots in a run's data folder, by their folders' names: what the game could load. [] when there is
    none, as it must be before a new game starts. Only slots count, never the settings profile container or the
    player's record. None when nobody could look (a build without the save module)."""
    saves = optional_module("save")
    if saves is None:
        run.log("WARNING the run's data folder could not be searched for saves: rbench's save module is missing")
        return None
    title = os.path.join(run_dir, "data", runners.TITLE_ID)
    return [os.path.basename(path) for path in saves.containers_in(title)
            if saves.SLOT.match(saves.container_name(path)[0])]


def _flight_file_record(run, provider, host, run_dir):
    """run.json hook_pack.flight_file of a run flown by VIrage's flight file: the pinned version, commit and
    SHA-256, and the SHA-256 and size of the run's own copy as read here, after staging and before the game
    starts. The route fingerprint and the hook value of the ranking are made from this hash, so it is the copy's
    own, never the pin's repeated.

    Practice mode stages no file: the block says so ("fake": true) and holds no hash; its version is the pinned
    one, so that the checks know which start-up texts to look for.

    The copy was checked against the pin when it was made (virage.stage). When it is gone or another file now,
    the game must not start: _Failure("prepare_failed") with words for the user."""
    try:
        pinned = virage.pin()
    except virage.VirageError as error:
        if not run.fake:
            raise _Failure("prepare_failed", "This rbench names no VIrage release to check the flight file "
                           "against (%s). %s" % (error, _GAME_NOT_STARTED))
        pinned = None
    if run.fake:
        return {"version": pinned["version"] if pinned else PRACTICE_FLIGHT_FILE_VERSION, "sha256": None,
                "pinned_sha256": None, "bytes": None, "commit": None, "fake": True}
    staged = providers.staged_files(provider, host, run_dir)["hook"]
    want = pinned["files"][virage.FLIGHT_FILE]["sha256"]
    changed = ("Something on this PC changed or removed it, for example an antivirus program. Run again, or leave "
               "--provider out to fly from the benchmark save.")
    try:
        size = os.path.getsize(staged)
        digest = hosts.sha256_file(staged)
    except OSError as error:
        raise _Failure("prepare_failed", "The run's copy of VIrage's flight file can no longer be read (%s: %s). "
                       "%s %s" % (staged, error.strerror or error, changed, _GAME_NOT_STARTED))
    if digest != want:
        raise _Failure("prepare_failed", "The run's copy of VIrage's flight file is no longer the file rbench "
                       "checked (%s). %s %s" % (staged, changed, _GAME_NOT_STARTED))
    return {"version": pinned["version"], "sha256": digest, "pinned_sha256": want, "bytes": size,
            "commit": pinned.get("commit")}


def _late_fingerprint(route_data, zones, warm, start, flight_file):
    """route.fingerprint of a run that does not start from a save, worked out after staging: a new game's
    fingerprint names the file that flew (flight_file: the run's hook_pack.flight_file block, or None for a run
    without one). Such a run never goes on without a fingerprint and never gets the one of a flight from a save:
    a RouteError ends the preparation with words for the user."""
    named = None
    if flight_file is not None:
        named = route.PRACTICE_FLIGHT_FILE if flight_file.get("fake") is True else flight_file.get("sha256")
    try:
        return route.fingerprint(route_data, list(zones), bool(warm), start=start, flight_file=named)
    except route.RouteError as error:
        raise _Failure("prepare_failed", "rbench could not work out which flight this run flies (%s), so the run "
                       "could not be kept apart from other flights. %s" % (error, _GAME_NOT_STARTED))


def _hook_pack_block(run, provider, host, run_dir, data, flight_file=None):
    """run.json hook_pack and save (rbench-run-2), and the older vendor block, which R still reads.

    flight_file: the block of _flight_file_record for a run flown by VIrage's flight file. Such a run uses
    nothing of the hook pack: its record names the flight file alone, hook_pack.version stays empty (every reader
    prints a value there as the hook pack's number), and vendor.run_record is not asked.

    data: datadir.prepare's answer. Its "start" decides the save block: a run that copied no save records none,
    whatever save is active."""
    cfg = run.cfg
    vendor = {}
    hook_pack = {"version": None, "provider": provider}
    if flight_file is not None:
        digest = flight_file.get("sha256")
        hook_pack.update({"hook_sha256": digest, "plugin_sha256": None, "flight_file": flight_file})
        if digest:
            vendor = {"hook_sha256": digest, "plugin_sha256": None}
    elif not run.fake:
        files = providers.staged_files(provider, host, run_dir)
        vendor = {"hook_sha256": hosts.sha256_file(files["hook"]), "plugin_sha256": hosts.sha256_file(files["plugin"]),
                  "save_sha256": data.get("save_sha256")}
        hook_pack.update({"hook_sha256": vendor["hook_sha256"], "plugin_sha256": vendor["plugin_sha256"],
                          "natives_sha256": None})
        try:
            record = getattr(module("vendor"), "run_record", None)
            if record is not None:
                # The provider's own files: VISE's core and natives are not the hook pack's (WP-B).
                given = (record(cfg, provider=provider) if _accepts(record, "provider") else record(cfg)) or {}
                hook_pack.update({key: value for key, value in given.items() if key != "hook_pack"})
                if "hook_pack" in given:
                    hook_pack["version"] = given["hook_pack"]
        except Exception as error:                      # another owner's code: record what is known
            run.log("WARNING the hook pack record cannot be read: %s: %s" % (type(error).__name__, error))
    else:
        hook_pack["fake"] = True
    start = data.get("start") or runners.START_SAVE
    if start != runners.START_SAVE:
        # No save was copied, so none is named: not the active one either, which the run never touched.
        return vendor, hook_pack, _no_save_block(start, _save_slots(run, run_dir))
    save = {"kind": "own", "start": start, "sha256": data.get("save_sha256"), "snapshot": None}
    save_module = optional_module("save")
    if save_module is not None and hasattr(save_module, "active"):
        try:
            active = (save_module.active(cfg) or {}).get("save")
            if isinstance(active, dict):
                save.update({"kind": active.get("kind", "own"), "snapshot": active.get("id"),
                             "sha256": active.get("sha256") or save["sha256"]})
        except Exception as error:                      # another owner's code: record what is known
            run.log("WARNING the active save cannot be read: %s: %s" % (type(error).__name__, error))
    used = data.get("save")
    if isinstance(used, dict):
        # What datadir.prepare actually copied into the run has the last word: the snapshot, and the hash of the
        # copy (a run that was given a snapshot copies that one, not the active one).
        save.update({key: used[key] for key in ("snapshot", "kind", "title") if used.get(key) is not None})
        if data.get("save_sha256"):
            save["sha256"] = data["save_sha256"]
    return vendor, hook_pack, save


REFUSED_LOOKBACK = 200                  # run folders looked at for what a runner refused before
REFUSED_LOG_CHARS = 4 * 1024 * 1024     # the settings lines stand at the start of runner.log


def _known_keys(definition, host):
    """For a generic runner: the settings keys its exe knows (build.json exe.settings_keys, else the exe's
    strings). None: not known (every key of the preset is written)."""
    if not definition.profile.generic:
        return None
    exe = (definition.build or {}).get("exe") or {}
    if isinstance(exe.get("settings_keys"), list):
        return set(exe["settings_keys"])
    path = (host or {}).get("exe")
    if not path or not os.path.isfile(path) or os.path.normcase(path) == os.path.normcase(paths.python_exe()):
        return None
    settings_ini = module("settings_ini")
    table = getattr(settings_ini, "options", None)
    finder = getattr(settings_ini, "known_keys_of_exe", None)
    if table is None or finder is None:
        return None
    return finder(path, list(table(definition)))


def _refused_settings(cfg, definition):
    """The settings keys this runner build refused in its newest run that got as far as its settings line (its log
    names them), with those rbench had left out of that run for the same reason. Empty for a build never flown."""
    root = paths.runs_dir(cfg)
    try:
        names = sorted(os.listdir(root), reverse=True)[:REFUSED_LOOKBACK]
    except OSError:
        return set()
    settings_ini = module("settings_ini")
    for name in names:
        try:
            with open(run_json_path(os.path.join(root, name)), "r", encoding="utf-8") as handle:
                record = json.load(handle)
            if record["runner"]["name"] != definition.name or record["build"]["key"] != definition.build_key:
                continue
            with open(os.path.join(root, name, "runner.log"), "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(REFUSED_LOG_CHARS)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if "settings.ini" not in text:
            continue
        before = (record.get("settings_generic") or {}).get("refused")
        return settings_ini.refused_keys(text) | set(before if isinstance(before, list) else [])
    return set()


def _note_ignored_settings(run, definition, preset):
    """After a flight: a settings key that the runner does not know was ignored by it, and is left out of its next
    run's settings.ini (_refused_settings). Both fly under the same settings, so the run in which rbench learns it is
    recorded as the next one will be: the key counts as left out (settings_generic) and the run gets the same flag.
    Not so a key whose setting the runner takes as a variable: the next run has that setting and this one had not."""
    block = run.record.get("settings_generic")
    try:
        with open(os.path.join(run.run_dir, "runner.log"), "r", encoding="utf-8", errors="replace") as handle:
            text = handle.read(REFUSED_LOG_CHARS)
    except OSError:
        return
    settings_ini = module("settings_ini")
    named = settings_ini.refused_keys(text)
    if not named or not isinstance(block, dict):
        return
    ignored = named & set(settings_ini.runner_settings(preset, definition)) - set(block["dropped"])
    host = run.host or {}
    instead = settings_ini.variables_instead(preset, definition, definition.prefix, ignored, host.get("exe"))
    table = settings_ini.options(definition)
    ignored = sorted(key for key in ignored if "%s_%s" % (definition.prefix, table[key].env) not in instead)
    if not ignored:
        return
    block["dropped"] = sorted(block["dropped"] + ignored)
    block["refused"] = sorted(set(block["refused"]) | set(ignored))
    if "generic_settings_dropped" not in run.flags:
        run.flags.append("generic_settings_dropped")
    run.log("WARNING %s does not know %d preset key(s) and ignored them: %s. Its next runs leave them out of "
            "settings.ini, and this run counts like those" % (
                definition.display_name, len(ignored), ", ".join(ignored)))


def _prepare_source(run, definition, preset, route_data, zones, warm, provider, input_method, passes, label,
                    machine, job=None, run_id=None):
    cfg, log = run.cfg, run.log
    row = runners.traits(provider)
    start = row.start
    # The host is asked for with the run's own provider: hosts (and _fake_host) know whose folder its runs use.
    if run.fake:
        host = _fake_host(cfg, definition, provider)
    else:
        host = sync_host(cfg, definition, provider)
        log("host %s: %s (%s, exe sha256 %s...)" % (
            "copied" if host.get("copied_now") else "current", host["host_dir"],
            host.get("version") or "version unknown", str(host.get("exe_sha256") or "")[:12]))
        if not run.dry_run:
            look_at_nvprofile(cfg, definition, host, log, (machine or {}).get("gpu_vendor"))
    run.host, run.provider = host, provider
    run_id, run_dir = _new_run_dir(cfg, definition.name, preset["name"], run_id)
    run.run_dir = run_dir
    log.run = run_id
    log.attach(os.path.join(run_dir, "harness.log"))
    log("run folder %s" % run_dir)
    run.lock.update(run_id=run_id, run_dir=run_dir, provider=provider, host_dir=host["host_dir"])
    # The record exists from here on, so that a failure while preparing is recorded too.
    block = runner_block(cfg, definition, host, (machine or {}).get("gpu_vendor") or gpu_vendor(machine))
    run.record = _base_record(run_id, label, block, preset, route_data, zones, warm,
                              provider, input_method, passes, machine, run.display_start,
                              runners.build_record(definition, host.get("exe_sha256")), job, start)
    if run.fake:
        run.record["fake"] = {"speed": fake_speed(), "fail": os.environ.get("RBENCH_FAKE_FAIL") or ""}
        run.flags.append("fake")
    run.save()
    run.check()

    # A fresh copy of the benchmark save and the settings profile container:
    # every run starts from the same point, and no first-run setup appears.
    # A run that starts a new game gets the container alone: no save is read, copied or needed.
    chosen = getattr(run, "save_snapshot", None)
    if start != runners.START_SAVE:
        # A snapshot named all the same is refused by datadir, never dropped without a word.
        data = datadir.prepare(cfg, run_dir, fake=run.fake, save_snapshot=chosen or None, start=start)
    elif chosen:
        log("benchmark save: the snapshot %s for this run (the job's choice; the active save is not changed)"
            % chosen)
        data = datadir.prepare(cfg, run_dir, fake=run.fake, save_snapshot=chosen)
    else:
        data = datadir.prepare(cfg, run_dir, fake=run.fake)
    profile = data["profile"]
    run.record["profile_container"] = profile
    if start != runners.START_SAVE:
        if profile["in_place"]:
            log("data folder: no save (a new game); settings profile container %s (%s) in place" % (
                profile["name"], "/".join(profile["versions"])))
        else:
            log("WARNING data folder: no save (a new game) and no settings profile container (%s); the game "
                "uses its own profile options, so this run is ranked only with runs that had none either"
                % profile["reason"])
            run.flags.append("no_profile_container")
    elif profile["in_place"]:
        log("data folder: benchmark save and settings profile container %s (%s) in place" % (
            profile["name"], "/".join(profile["versions"])))
    else:
        log("WARNING data folder: no settings profile container (%s); the game may show its first-run "
            "setup, and the accept presses would click through it" % profile["reason"])
        run.flags.append("no_profile_container")
    settings_path = os.path.join(run_dir, "data", runners.TITLE_ID, "settings.ini")
    known = _known_keys(definition, host)
    refused = _refused_settings(cfg, definition)
    instead = {}                        # refused settings that reach the runner as variables: {name: value}
    if refused:
        table = module("settings_ini")
        known = (set(table.options(definition)) if known is None else set(known)) - refused
        instead = table.variables_instead(preset, definition, definition.prefix, refused, host.get("exe"))
        log("settings this runner refused in an earlier run, left out of settings.ini: %s%s" % (
            ", ".join(sorted(refused)), "; given as a variable instead: %s" % ", ".join(
                "%s=%s" % item for item in sorted(instead.items())) if instead else ""))
    if known is None:
        written = module("settings_ini").write_settings(preset, definition, settings_path)
    else:
        written = module("settings_ini").write_settings(preset, definition, settings_path, known_keys=known)
    dropped = list((written or {}).get("dropped") or []) if isinstance(written, dict) else []
    if definition.profile.generic:
        run.record["settings_generic"] = {"checked_against_exe": known is not None, "dropped": dropped,
                                          "refused": sorted(refused), "variables": instead}
        if len(dropped) > len(instead):         # a setting that reaches the runner as a variable is not left out
            run.flags.append("generic_settings_dropped")
            log("WARNING generic profile: %s's exe does not know %d preset key(s), left out of settings.ini: %s"
                % (definition.display_name, len(dropped), ", ".join(dropped)))
        elif known is None:
            log("generic profile: the preset's keys could not be checked against the exe's strings")
    always = {}
    if getattr(run, "streamline", "runner") == "always":
        always = streamline.always_variables(host.get("exe"), definition.prefix)
        run.record["streamline"] = {"asked": "always", "variables": always}
        log("Streamline at every start: %s" % (
            ", ".join("%s=%s" % item for item in always.items()) if always
            else "this runner has no switch for it, so it starts as it does by itself"))
    if getattr(run, "settings_xml", None):
        # An experiment: the game's own settings file put in before the start, to see whether the game applies
        # such a file. A normal run has none: the game then has nothing to load.
        target = os.path.join(run_dir, "data", runners.TITLE_ID, "storage", "settings", "settings.xml")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(run.settings_xml, target)
        run.record["settings_xml"] = {"source": run.settings_xml, "sha256": hosts.sha256_file(target),
                                      "bytes": os.path.getsize(target)}
        run.flags.append("settings_xml_given")
        log("WARNING an experiment: %s put into the data folder as storage\\settings\\settings.xml"
            % run.settings_xml)
    # With a save the plugin waits BENCHMARK_STABLE_SECONDS for the character to settle (design 7.4, WP-B).
    # The start decides how long the flight code waits for the game (route.STARTS).
    plugin_env = route.plugin_env(route_data, passes, run_dir, save=bool(data.get("save_sha256")), start=start)
    held = {}
    if weather.set_by_route(plugin_env):
        held = weather.switches(host.get("exe"), definition.prefix, route_data.get("chosen_weather"))
        run.record["weather"] = {"variables": held}
        if held:
            log("the runner's own weather switches set, so that the flight's weather stays as it is: %s"
                % ", ".join("%s=%s" % item for item in held.items()))

    run.staged = True                   # set first: clean-up undoes a staging that was cut short
    try:
        staged = providers.stage(provider, cfg, host, run_dir, input_method)
    except providers.ProviderError as error:
        # The provider's own words for what is missing or changed, without a class name or a traceback.
        raise _Failure("prepare_failed", str(error))
    # What only exists once the run is staged: the hash of the file that flies a new game, and with it the
    # fingerprint of such a flight.
    flight_file = _flight_file_record(run, provider, host, run_dir) if row.needs == NEEDS_FLIGHT_FILE else None
    if start != runners.START_SAVE:
        run.record["route"]["fingerprint"] = _late_fingerprint(route_data, zones, warm, start, flight_file)
    longest = longest_start_s(start) + sum(90 + entry["seconds"] + 15 for entry in passes) + 60
    device = inputs.make_input(input_method, run_dir, definition, longest)
    extra = {}
    device.prepare(extra)
    if run.fake:
        extra["RBENCH_FAKE_SPEED"] = "%g" % fake_speed()
        extra["RBENCH_FAKE_HOOK_LOG"] = staged["hook_log"]
        extra["RBENCH_FAKE_PREFIX"] = definition.prefix
        if os.environ.get("RBENCH_FAKE_FAIL"):
            extra["RBENCH_FAKE_FAIL"] = os.environ["RBENCH_FAKE_FAIL"]
        if os.environ.get("RBENCH_FAKE_LIVELY") == "1":
            extra["RBENCH_FAKE_LIVELY"] = "1"       # the practice runner's periodic lines move (fake_runner.py)
        if flight_file is not None:
            # The practice runner is a child without the launcher's variables: it cannot look the pin up itself.
            # It is told which version's start-up texts to play: the one the record names and the watch reads.
            extra["RBENCH_FAKE_FLIGHT_VERSION"] = flight_file["version"]
    cache_dir = cache_dir_of(cfg, definition, run_dir)
    presets = module("presets")
    instead = dict(instead, **dict(always, **held))
    preset_env = dict(presets.runner_env(preset, definition), **instead)
    full_env, own_env = build_env(os.environ, definition, run_dir, cache_dir, host["host_dir"], preset_env,
                                  plugin_env, staged["env"], extra, runtime_dirs=host)
    findings = getattr(presets, "environment_findings", None)
    if findings is not None:
        # The presets module knows which variables change the conditions; the
        # checks judge the same list after the run. Said here, before minutes are spent.
        for level, text in findings(preset, definition, own_env, instead=instead):
            log("WARNING environment (%s): %s" % (level, text))
    console = preset.get("console") or runners.CONSOLE
    if run.fake:
        command = fake_command(cfg, definition, console)
    else:
        game = cfg.get("game_exe") or "game_scarlett_master.exe"
        command = [host["exe"], "run", game, "--execute", "--console", console]

    vendor, hook_pack, save = _hook_pack_block(run, provider, host, run_dir, data, flight_file)
    if profile["in_place"]:
        vendor["profile_sha256"] = profile["sha256"]
    run.record["command"] = command
    run.record["env"] = own_env
    run.record["vendor"] = vendor
    run.record["hook_pack"] = hook_pack
    run.record["save"] = save
    run.record["status"] = "prepared"
    run.save()
    # flight_file: the record's hook_pack.flight_file block (None for a run flown by the hook pack). The watch of
    # such a flight reads the version from it, to know which start-up texts to look for.
    return {"command": command, "env": full_env, "own_env": own_env, "device": device,
            "hook_log": staged["hook_log"], "definition": definition, "flight_file": flight_file}


def spawn_process(cfg, command, env, cwd, job, stdout=None):
    """Start a runner process without a console window. A real runner starts through elevate.spawn (WP-D) with
    the rights of advanced.runner_rights when this build has it; otherwise, and in fake mode, through Popen (the
    child then has this process's rights). Returns (process, already tied to the job)."""
    popen = {"stdin": subprocess.DEVNULL, "stdout": stdout if stdout is not None else subprocess.DEVNULL,
             "stderr": subprocess.STDOUT if stdout is not None else subprocess.DEVNULL,
             "creationflags": winutil.CREATE_NO_WINDOW}
    elevate = None if cfg.get("fake") else optional_module("elevate")
    if elevate is not None and hasattr(elevate, "spawn"):
        rights = (cfg.get("advanced") or {}).get("runner_rights", "standard")
        return elevate.spawn(command, env, cwd, rights=rights, job=job, **popen), True
    return subprocess.Popen(command, cwd=cwd, env=env, **popen), False


def integrity_of(pid):
    """low, medium, high or system: elevate.integrity_level (WP-D) when this build has it; else this process's own
    (a child started by Popen has its parent's token)."""
    elevate = optional_module("elevate")
    if elevate is not None and hasattr(elevate, "integrity_level"):
        try:
            return elevate.integrity_level(pid)
        except Exception:                               # another owner's code: fall back
            pass
    try:
        return "high" if winutil.is_elevated() else "medium"
    except Exception:
        return None


def _look_for_saves(run):
    """Just before the game starts as a new game: look once more for save slots in the run's data folder and
    record what is there (run.json save.slots_before). The folder was made without a save; the check save.none
    reads this list. One slot in it means the game may load a save after all, so the run could not count: it
    ends here, _Failure("prepare_failed"), and the runner is not started."""
    if runners.start_of_run(run.record) != runners.START_NEW_GAME:
        return
    found = _save_slots(run, run.run_dir)
    run.record["save"] = _no_save_block(runners.START_NEW_GAME, found)
    if found:
        raise _Failure("prepare_failed", "A save is in the run's data folder before the start (%s), so this would "
                       "not be a new game. Run again. %s" % (", ".join(found), _GAME_NOT_STARTED))


def _read_the_flight_file_again(run, prepared):
    """Just before the game starts with VIrage's flight file: read the run's copy once more. The capture's start
    lies between the preparation and this moment, and it can wait for a rights prompt for any length of time. A
    copy that is gone or another file by now must not be loaded: _Failure("prepare_failed") with words for the
    user, and the runner is not started. The proxy loads the copy some seconds after this look; nothing here can
    close that last gap, and the check hook.pack hashes the copy again after the run. A practice run has no file."""
    if prepared.get("flight_file") is None or run.fake:
        return
    _flight_file_record(run, run.provider, run.host, run.run_dir)


def _start_runner(run, prepared):
    """Start the runner in its host folder, without a console window, with its
    output appended to runner.log."""
    _look_for_saves(run)
    _read_the_flight_file_again(run, prepared)
    run.runner_log = open(os.path.join(run.run_dir, "runner.log"), "ab")
    run.job = winutil.kill_on_close_job()
    try:
        run.proc, tied = spawn_process(run.cfg, prepared["command"], prepared["env"], run.host["host_dir"], run.job,
                                       run.runner_log)
    except OSError as error:
        raise _Failure("runner_start_failed", "the runner could not be started: %s" % error)
    started = winutil.qpc()
    if not tied and not winutil.assign_to_job(run.job, run.proc._handle):
        run.log("note: the runner could not be tied to this process's life (job object refused)")
    run.record["timeline_qpc"]["runner_started"] = started
    run.record["runner"]["process_id"] = run.proc.pid
    run.record["runner"]["integrity"] = integrity_of(run.proc.pid)
    run.record["status"] = "running"
    run.lock.update(runner_pid=run.proc.pid, runner_started=winutil.process_start_time(run.proc.pid))
    if hasattr(run.capture, "set_process_id"):
        run.capture.set_process_id(run.proc.pid)
    try:
        earlier = hosts.note_start(run.host["host_dir"], run.record["id"])
    except (OSError, ValueError):
        earlier = None
    run.record["runner"]["host_first_start"] = earlier == 0
    run.save()
    run.log("runner started: process %d, %s" % (run.proc.pid, subprocess.list2cmdline(prepared["command"])))
    definition = prepared["definition"]
    run.event("runner_started", pid=run.proc.pid, first_start=earlier == 0,
              deadline_s=definition.startup_timeout_s)
    if earlier == 0:
        run.log("this is the first start of the host %s; %s" % (run.host["host_dir"], first_start_text(definition)))


def _stop_capture(run):
    """Stop PresentMon by its specification and keep its record. A capture
    caught by a closing console is only aborted: abort never raises and
    leaves nothing of ours behind."""
    if run.capture is None or not run.capture_started or run.capture_stopped:
        return
    if run.hurry:
        run.capture.abort()
        run.capture_stopped = True
        if not run.record.get("capture") or list(run.record["capture"]) == ["backend"]:
            run.record["capture"] = dict(run.record.get("capture") or {}, aborted=True)
        run.flags.append("capture_aborted")
        return
    backend = (run.record.get("capture") or {}).get("backend")
    try:
        record = run.capture.stop()
        run.capture_stopped = True
        run.record["capture"] = dict(record) if isinstance(record, dict) else {"record": record}
        if backend:
            run.record["capture"].setdefault("backend", backend)
        problems = record.get("problems") if isinstance(record, dict) else None
        if isinstance(record, dict) and record.get("csv_exists") is False:
            # A capture without a file: the display state at the end may say why.
            _display_end(run)
            reason = display.not_shown_explanation(run.record)
            if reason and isinstance(problems, list):
                problems.insert(0, "no capture file: %s" % reason)
        if problems:
            run.flags.append("capture_problems")
            run.log("WARNING capture stopped with problems: %s" % "; ".join(str(item) for item in problems))
        else:
            run.log("capture stopped")
    except Exception as error:
        run.log("WARNING the capture did not stop cleanly: %s: %s" % (type(error).__name__, error))
        run.flags.append("capture_failed")
        run.record["capture"] = {"error": "%s: %s" % (type(error).__name__, error)}
        if backend:
            run.record["capture"]["backend"] = backend
        run.capture.abort()
        run.capture_stopped = True


def _close_runner(run, settle):
    """Make sure the runner we started is gone; note how it went."""
    if run.proc is None:
        return
    if run.proc.poll() is None:
        result = supervise.stop_runner(run.proc, run.hwnd, run.timing, run.log, settle=settle,
                                       hurry=run.hurried)
        if result["how"] == "killed":
            run.flags.append("runner_killed")
        how = {"already": "ended"}.get(result["how"], result["how"])
    else:
        how = "ended"
    if not getattr(run, "stopped_said", False):
        run.stopped_said = True
        run.event("runner_stopped", how=how, exit_code=run.proc.poll())
    if run.record is not None:
        if not run.record["timeline_qpc"].get("runner_exited"):
            run.record["timeline_qpc"]["runner_exited"] = winutil.qpc()
        run.record["runner"]["exit_code"] = run.proc.poll()
    if run.runner_log is not None:
        run.runner_log.close()
        run.runner_log = None


def open_capture(run, process_name):
    """The frame capture of a run: capture_factory(cfg, run_dir, process_name) when the caller gave one,
    capture.open (WP-D) when this build has it, else presentmon.Capture (FakeCapture with "fake": true)."""
    cfg = run.cfg
    if run.capture_factory is not None:
        return run.capture_factory(cfg, run.run_dir, process_name)
    capture = optional_module("capture")
    if capture is not None and hasattr(capture, "open"):
        return capture.open(cfg, run.run_dir, process_name)
    presentmon = module("presentmon")
    capture_class = presentmon.FakeCapture if run.fake else presentmon.Capture
    return capture_class(cfg["presentmon_exe"], cfg["presentmon_sha256"], run.run_dir, process_name)


def capture_backend(run, capture):
    backend = getattr(capture, "backend", None)
    if backend in ("direct", "broker", "fake"):
        return backend
    if run.fake or type(capture).__name__.lower().startswith(("fake", "stub")):
        return "fake"
    return "direct"


def _start_capture(run, process_name):
    """Open and start the capture; the elevation and capture_ready events around it."""
    needs_rights = not run.fake and optional_module("capture") is not None and not winutil.is_elevated()
    run.event("elevation", state="asking" if needs_rights else "not_needed")
    try:
        run.capture = open_capture(run, process_name)
    except Exception as error:
        if type(error).__name__ == "ElevationDeclined":
            run.event("elevation", state="declined")
            raise _Failure("elevation_declined", "the frame capture needs administrator rights, and the request "
                           "was declined: %s" % error)
        raise _Failure("capture_failed", "the capture could not be opened: %s: %s" % (type(error).__name__, error))
    run.check()
    try:
        run.capture.start()
    except Exception as error:
        run.capture.abort()             # a start cut short must not leave a session behind
        if type(error).__name__ == "ElevationDeclined":
            run.event("elevation", state="declined")
            raise _Failure("elevation_declined", "the frame capture needs administrator rights, and the request "
                           "was declined: %s" % error)
        raise _Failure("capture_failed", "the capture did not start: %s: %s" % (type(error).__name__, error))
    except BaseException:
        run.capture.abort()
        raise
    if needs_rights:
        run.event("elevation", state="granted")
    run.capture_started = True          # from here on clean-up must stop or abort it
    run.record["timeline_qpc"]["capture_started"] = winutil.qpc()
    backend = capture_backend(run, run.capture)
    run.record["capture"] = {"backend": backend}
    run.event("capture_ready", backend=backend, presentmon=PRESENTMON_VERSION)


def _fly_source(run, prepared, passes):
    """Capture, start, supervise, stop. Returns the supervisor's outcome."""
    cfg, log = run.cfg, run.log
    definition = prepared["definition"]
    _start_capture(run, definition.exe_name)
    log("capture started for %s" % definition.exe_name)
    run.check()

    run.timing = supervise.Timing.for_runner(definition.startup_timeout_s, fake_speed() if run.fake else 1.0,
                                             longest_start_s(runners.traits(run.provider).start))
    foreign, builds = blocking_names(cfg)
    winutil.keep_awake(True)
    _start_runner(run, prepared)
    # The Advanced page's live view: a feed that is handed what this run's threads have in hand anyway (the
    # runner's lines, the typed events, the flights' start marks, the memory looks). It reads and writes nothing.
    feed = advlive.open(run.record.get("id"), (run.record.get("job") or {}).get("id"), run.record,
                        speed=run.timing.speed, practice=run.fake, capture=run.capture, pid=run.proc.pid,
                        now=winutil.qpc)
    watch = memory.Watch(run.proc.pid, practice=run.fake, looks_path=os.path.join(run.run_dir, memory.LOOKS_NAME),
                         on_look=feed.memory)

    def emit(type, **data):
        feed.event(type, data)          # before the memory watch: its first look of a flight must find the flight
        watch.event(type, data)
        run.event(type, **data)

    def on_flight(entry, ticks, hwnd):
        feed.flight(entry, ticks)
        if shooter is not None:
            shooter.flight(entry, ticks, hwnd)
    # The supervisor gets the run's provider: it asks runners.traits(provider) what is pressed and how the first
    # phase is worded, and providers.start_watch for the watch of that phase. The watch reads the log that says
    # whether the flight code was loaded (for VIrage's flight file the proxy's own log, <run>\proxy.log) and, for
    # a start that the flight file makes by itself, needs the version of the file that flies: it stands in the
    # record's hook_pack.flight_file block, which is None for a run flown by the hook pack.
    run.supervisor = supervise.Supervisor(
        run.proc, run.run_dir, passes, run.provider, prepared["hook_log"], prepared["device"], run.timing,
        log, foreign_names=foreign, build_names=builds, should_abort=run.should_abort,
        bring_to_front=not run.fake, emit=emit, is_foreign=lambda pid: is_foreign(cfg, pid, run.job),
        frame_file_bytes=getattr(run.capture, "bytes_so_far", None), flight_file=prepared.get("flight_file"),
        on_line=feed.line)
    shooter = shots.Shooter(run.run_dir, log, speed=run.timing.speed, fake=run.fake,
                            hours=run.screenshots) if run.screenshots else None
    run.supervisor.on_flight = on_flight
    try:
        outcome = run.supervisor.run()
    finally:
        feed.end()                      # first: no look at the frame file from here on, the capture is stopped below
        used = watch.close()
        if used is not None:
            run.record["memory"] = used
        if shooter is not None:
            run.record["screenshots"] = shooter.close()
    if used is not None:
        log("memory in the measured lap: %s" % memory.words(memory.of_run(run.record)))
    try:
        run.record["live"] = feed.account()
        log("live view: %s" % advlive.words(run.record["live"]))
    except Exception:
        pass                            # an extra must not fail a run that flew
    run.hwnd = outcome.hwnd
    run.flags += outcome.flags
    if outcome.in_front_instead:
        run.record["in_front_instead"] = outcome.in_front_instead
    for key in ("hook_ready", "first_event", "finished"):
        run.record["timeline_qpc"][key] = outcome.timeline.get(key, 0)
    run.record["input_presses"] = {"accepts": getattr(prepared["device"], "accepts", None),
                                   "nudges": getattr(prepared["device"], "nudges", None)}
    # The passes whose events the supervisor saw complete and in order; the analysis applies the same rule.
    run.record["finished_passes"] = list(outcome.finished_passes)
    if outcome.code is None:
        log("flight complete: %d of %d passes" % (len(outcome.finished_passes), len(passes)))
    else:
        log("%s: %s: %s" % ("ABORTED" if outcome.aborted else "FAILED", outcome.code, outcome.detail))
    _close_runner(run, settle=outcome.code is None)
    _stop_capture(run)
    return outcome


def _cleanup(run, restore_handlers):
    """Step 9: always. Each part runs even when the one before it failed."""
    log = run.log

    def attempt(what, action):
        try:
            action()
        except BaseException as error:              # clean-up goes on whatever happens
            log("WARNING clean-up: %s failed: %s: %s" % (what, type(error).__name__, error))
            run.flags.append("cleanup_error")

    def runner_gone():
        _close_runner(run, settle=False)

    def capture_gone():
        if run.capture is not None and run.capture_started and not run.capture_stopped:
            run.capture.abort()
            run.capture_stopped = True
            if run.record is not None and (not run.record.get("capture")
                                           or list(run.record["capture"]) == ["backend"]):
                run.record["capture"] = dict(run.record.get("capture") or {}, aborted=True)

    def unstage():
        if run.staged and run.host is not None:
            providers.unstage(run.provider, run.cfg, run.host, run.run_dir)
            run.staged = False

    def stop_marker():
        # A run of a job leaves the request to its job, which reads it after every run and removes it when it
        # stops (jobs._execute): a stop asked for in the last moment of a run, too late for the run to act on,
        # must still end the job instead of being removed unseen.
        if run.record is not None and run.record.get("job"):
            return
        try:
            os.remove(lock.stop_path(run.cfg["work_dir"]))
        except FileNotFoundError:
            pass

    def unfinished():
        # The harness got here without a final status (an exception in the
        # clean-up of the run itself): say so instead of leaving "running".
        record = run.record
        if record is None or run.dry_run or record.get("status") in FINAL_STATES:
            return
        record["status"] = "aborted" if run.abort else "failed"
        record["failure"] = record.get("failure") or {
            "code": "harness_interrupted", "detail": "the harness ended before the run was finished"}
        if len(record.get("clock_sync") or []) < 2:
            record["clock_sync"] = (record.get("clock_sync") or [])[:1] + [winutil.clock_pair()]
        _display_end(run)

    attempt("closing the runner", runner_gone)
    attempt("stopping the capture", capture_gone)
    attempt("unstaging the provider", unstage)
    attempt("dropping the keep-awake request", lambda: winutil.keep_awake(False))
    attempt("removing the stop request", stop_marker)
    attempt("finishing run.json", unfinished)
    attempt("writing run.json", run.save)
    attempt("removing the lock", run.lock.release)
    attempt("closing the job object", lambda: winutil.close_handle(run.job))
    run.job = None
    run.cleanup_done.set()
    attempt("restoring the signal handlers", restore_handlers)


def _display_end(run):
    """Record the display state at the end of the run once, and raise the flags it calls for."""
    if run.record is None or run.dry_run or run.display_end is not None:
        return
    # A closing console leaves a few seconds: a desktop, which sends no lid value, is not waited for then.
    run.display_end = display_state_now(run.cfg, "end", 0.2 if run.hurry else winutil.DISPLAY_WAIT_S)
    block = run.record.setdefault("display_state", {"start": run.display_start, "end": None})
    block["end"] = run.display_end
    run.log("display at the end: %s" % display.describe(run.display_end))
    for flag in display.run_flags(block.get("start"), run.display_end):
        if flag not in run.flags:
            run.flags.append(flag)
            run.log("WARNING %s (flag %s)" % (display.FLAG_WORDS[flag], flag))


def _finish_record(run, status, failure):
    record = run.record
    record["status"] = status
    record["failure"] = failure
    record["clock_sync"] = record["clock_sync"][:1] + [winutil.clock_pair()]
    _display_end(run)
    run.save()


def run(cfg, runner, preset_name="a", zones="all", warm=False, provider=None, input_method=None, label="",
        dry_run=False, out=None, install_handlers=False, quiet_sample_s=2.0, settings_xml=None,
        build=None, emit=None, capture_factory=None, job=None, save_snapshot=None, streamline="runner",
        flight_weather=None, screenshots=False):
    """bench.py run: one benchmark run. Returns the command's exit code:
    0 complete, 1 failed, 2 wrong arguments, 3 incomplete, 4 refused at
    preflight, 5 aborted.

    runner: a runner id (library, old configuration file, or fake); build: one of its build keys (None:
    its default build). emit: an events.Emitter or a function(type, run=None, **data) that receives the typed
    events of the run. capture_factory(cfg, run_dir, process_name): the frame capture to use instead of the
    configured one. job: {id, index, of, repeat} when the run is part of a job (run.json job block).
    save_snapshot: the id of the save snapshot a library run copies instead of the active one (the
    settings' save.active is not changed); wrong arguments with a provider that starts a new game, which uses no
    save. provider and input_method: None is the default provider, and the provider's own input.
    streamline: "runner" (as the runner does by itself) or "always"
    (streamline.py: its switch is set, when it has one). flight_weather: one of weather.CHOICES, or None for the
    route's own. screenshots: pictures of every zone in the warm lap (shots.py); needs warm.
    install_handlers makes Ctrl+C, Ctrl+Break and a closing console window
    ask for a controlled stop; the command line sets it, tests do not."""
    log = Progress(out, emit)
    try:
        return _run(log, cfg, runner, preset_name, zones, warm, provider, input_method, label, dry_run,
                    install_handlers, quiet_sample_s, settings_xml, build, capture_factory, job, save_snapshot,
                    streamline, flight_weather, screenshots)
    finally:
        log.detach()


def _clear_stop_request(state):
    """A stop request older than this run's lock is not meant for this run."""
    path = lock.stop_path(state.cfg["work_dir"])
    try:
        if os.path.getmtime(path) <= state.lock_taken:
            os.remove(path)
            state.log("removed an old %s left by an earlier bench.py stop" % lock.STOP_NAME)
    except OSError:
        pass


def _status_after_error(state, passes, aborted):
    """The status of a run that ended in an exception: passes that finished
    before it stay valid, but such a run is never complete."""
    if aborted:
        return "aborted"
    finished = len(state.supervisor.outcome.finished_passes) if state.supervisor is not None else 0
    return "incomplete" if finished > 0 else "failed"


def _dry_run_output(state, prepared):
    log = state.log
    log("dry run: nothing is started")
    log("command: %s" % subprocess.list2cmdline(prepared["command"]))
    log("working directory: %s" % state.host["host_dir"])
    log("environment set by the harness (%d variables):" % len(prepared["own_env"]))
    for name in sorted(prepared["own_env"]):
        log("  %s=%s" % (name, prepared["own_env"][name]))
    removed = removed_variables(os.environ, prepared["definition"])
    log("inherited variables removed: %s" % (", ".join(removed) if removed else "none"))


def _preflight_event(log, checks):
    log.event("preflight", checks=[{"id": check["id"], "status": {"ok": "pass", "skip": "pass", "note": "pass"}.get(
        check["state"], check["state"]), "state": check["state"], "text": check["detail"]} for check in checks])


def _finished_event(log, status, code, run_dir=None):
    verdict = run_verdict(run_dir) if run_dir else None
    log.event("run_finished", status=status, exit_code=code, verdict=verdict,
              counts=check_counts(run_dir) if run_dir else {"pass": 0, "warn": 0, "fail": 0, "unknown": 0},
              fps_mean_of_zones=fps_mean(run_dir) if run_dir else None)
    return code


def _run(log, cfg, runner, preset_name, zones, warm, provider, input_method, label, dry_run,
         install_handlers, quiet_sample_s, settings_xml=None, build=None, capture_factory=None, job=None,
         save_snapshot=None, streamline="runner", flight_weather=None,
         screenshots=False):
    definition = None
    try:
        if streamline not in ("runner", "always"):
            raise UsageError("streamline must be runner or always, not %r" % (streamline,))
        if screenshots and not warm:
            raise UsageError(shots.NEEDS_WARM)
        if not isinstance(runner, (str, runners.RunnerDef)) or not runner:
            raise UsageError("no runner named")
        try:
            definition = resolve_runner(cfg, runner, build)
        except KeyError as error:
            raise UsageError(str(error))
        provider = provider or runners.DEFAULT_PROVIDER
        input_method = input_method or runners.DEFAULT_INPUT.get(provider, "keys")
        problem = providers.check_combination(provider, input_method)
        if problem:
            raise UsageError(problem)
        if save_snapshot and runners.traits(provider).start != runners.START_SAVE:
            raise UsageError(SNAPSHOT_WITH_A_NEW_GAME % provider)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", preset_name or ""):
            raise UsageError("bad preset name %r" % preset_name)
        if settings_xml and not os.path.isfile(settings_xml):
            raise UsageError("--settings-xml: no such file: %s" % settings_xml)
        try:
            route_data = weather.applied(route.load_route(runners.ROUTE_NAME), flight_weather)
            zone_list = route.parse_zones(zones, route_data)
            passes = route.plan_passes(route_data, zone_list, warm)
        except (route.RouteError, ValueError) as error:
            raise UsageError(str(error))
    except UsageError as error:
        log("wrong arguments: %s" % error)
        log.event("error", code="usage", message=str(error))
        return _finished_event(log, "refused", EXIT_USAGE)

    runner_id = definition.name
    run_id = planned_run_id(runner_id, preset_name)
    log.run = run_id
    job = dict(job) if job else None
    log.event("run_created", index=(job or {}).get("index", 1), of=(job or {}).get("of", 1), runner=runner_id,
              display_name=definition.display_name, profile=definition.profile.name, build=definition.build_key,
              build_label=runners.build_label(definition), preset=preset_name, zones=list(zone_list),
              weather=route_data.get("chosen_weather"), warm=bool(warm), dry_run=bool(dry_run))
    log("rbench %s: run %s%s, preset %s, zones %s%s%s%s%s" % (
        __version__, runner_id, " (%s, profile %s, build %s)" % (
            definition.display_name, definition.profile.name, runners.build_label(definition)),
        preset_name, ",".join(str(z) for z in zone_list),
        ", weather %s" % route_data["chosen_weather"] if route_data.get("chosen_weather") else "",
        ", warm lap%s" % (" with screenshots" if screenshots else "") if warm else "",
        ", provider %s, input %s" % (provider, input_method),
        ", FAKE runner at speed %g" % fake_speed() if cfg.get("fake") else ""))

    # ---- 1. preflight: refuse with nothing changed
    # A stop request is for a run of a job from the start of the job, and for a run by itself only from its lock on.
    checks = preflight(cfg, definition, provider, purpose="dry" if dry_run else "run",
                       closing_s=0.0 if dry_run else CLOSING_WAIT_S,
                       stopped=(lambda: lock.read_stop(cfg["work_dir"]) is not None) if job else None)
    for check in checks:
        if check["state"] in ("fail", "warn", "note"):
            log("preflight " + format_check(check))
    _preflight_event(log, checks)
    if refusals(checks):
        log("refused at preflight: nothing was started or changed")
        return _finished_event(log, "refused", EXIT_REFUSED)
    try:
        preset = (module("presets").load_own(cfg, preset_name) if str(preset_name).startswith("mine-")
                  else module("presets").load_preset(preset_name))
    except MissingModule as error:
        log("refused at preflight: %s" % error)
        return _finished_event(log, "refused", EXIT_REFUSED)
    except Exception as error:
        log("wrong arguments: preset %r cannot be loaded: %s: %s" % (preset_name, type(error).__name__, error))
        log.event("error", code="usage", message="preset %r cannot be loaded: %s" % (preset_name, error))
        return _finished_event(log, "refused", EXIT_USAGE)
    preset.setdefault("name", preset_name)
    machine = winutil.machine_state(quiet_sample_s)
    log("machine: %s, driver %s, display %s, %s, power plan %s, CPU load %s %%, GPU %s %%" % (
        machine["gpu"], machine["driver"], machine["display"],
        "on battery" if machine["on_battery"] else "on mains", machine["power_plan"],
        machine["cpu_load_percent"], machine["gpu_utilization_percent"]))
    state = _Run(cfg, log)
    state.definition = definition
    state.capture_factory = capture_factory
    state.save_snapshot = save_snapshot
    state.screenshots = shots.hours_of(route_data) if screenshots else None
    state.streamline = streamline
    state.dry_run = bool(dry_run)
    state.settings_xml = os.path.abspath(settings_xml) if settings_xml else None
    state.display_start = next((check.get("display_state") for check in checks if check["id"] == "display"), None)
    log("display: %s" % display.describe(state.display_start))
    if display.FLAG_NOT_SHOWN in display.run_flags(state.display_start, None):
        log("WARNING %s (flag %s)" % (display.FLAG_WORDS[display.FLAG_NOT_SHOWN], display.FLAG_NOT_SHOWN))
        state.flags.append(display.FLAG_NOT_SHOWN)
    if machine["quiet"] is False:
        log("WARNING the PC is not quiet; the run goes on with the flag not_quiet")
        state.flags.append("not_quiet")
    if machine["on_battery"]:
        log("WARNING the PC runs on battery")
    if dry_run:
        state.flags.append("dry_run")

    # ---- 2. lock: from here on every exit path runs the clean-up
    try:
        state.lock.acquire({"runner": runner_id, "build": definition.build_key, "fake": state.fake,
                            "dry_run": bool(dry_run), "job": (job or {}).get("id")}, notice=log,
                           on_stale=lambda found: _finish_stale_run(found, log))
    except lock.LockHeld as error:
        log("refused at preflight: %s" % error)
        return _finished_event(log, "refused", EXIT_REFUSED)
    except OSError as error:
        log("refused at preflight: %s cannot be created: %s" % (lock.LOCK_NAME, error))
        return _finished_event(log, "refused", EXIT_REFUSED)
    state.lock_taken = time.time()
    restore = lambda: None              # noqa: E731
    status, failure = "failed", None
    analysed = False
    try:
        if install_handlers:
            restore = _install_handlers(state)
        if job is None:                 # a job clears old ones when it starts: from then on they are meant for it
            _clear_stop_request(state)
        try:
            # ---- 3. prepare
            prepared = _prepare_source(state, definition, preset, route_data, zone_list, warm, provider,
                                       input_method, passes, label, machine, job, run_id)
            log("prepared")
            if dry_run:
                _dry_run_output(state, prepared)
                _finished_event(log, "complete", 0)
                return 0

            # ---- 4 to 7. capture, start, supervise, stop
            outcome = _fly_source(state, prepared, passes)
            finished = len(outcome.finished_passes)
            status = final_status(len(passes), finished, outcome.aborted)
            failure = None if outcome.code is None else {"code": outcome.code, "detail": outcome.detail}
        except _Abort as stop:
            status, failure = "aborted", {"code": stop.code, "detail": stop.detail}
            log("ABORTED: %s: %s" % (stop.code, stop.detail))
        except KeyboardInterrupt:
            status, failure = "aborted", {"code": "user_abort", "detail": "stopped by the user (Ctrl+C)"}
            state.say_stop("console", False)
            log("ABORTED: stopped by the user")
        except _Failure as error:
            status = _status_after_error(state, passes, False)
            failure = {"code": error.code, "detail": error.detail}
            log("FAILED: %s: %s" % (error.code, error.detail))
            log.event("error", code=error.code, message=error.detail)
        except Exception as error:
            code = {MissingModule: "missing_module", datadir.DataError: "prepare_failed",
                    providers.ProviderError: "prepare_failed", hosts.HostError: "prepare_failed",
                    route.RouteError: "prepare_failed", EnvError: "prepare_failed"}.get(type(error), "harness_error")
            status = _status_after_error(state, passes, False)
            # A refusal of the preparation is a sentence for the user, told like a _Failure. Only an error nobody
            # expected names its class.
            said = str(error) if code == "prepare_failed" else "%s: %s" % (type(error).__name__, error)
            failure = {"code": code, "detail": said}
            log("FAILED: %s" % (("%s: %s" % (code, said)) if code == "prepare_failed" else said))
            log.event("error", code=code, message=said)
            for line in traceback.format_exc().rstrip().splitlines()[-8:]:
                log("    " + line)
        if state.record is None:
            return _finished_event(log, status, EXIT_CODES[status])
        # Whatever happened: the runner goes before anything is analysed.
        _close_runner(state, settle=False)
        _stop_capture(state)
        if state.staged and state.host is not None:
            try:
                providers.unstage(state.provider, cfg, state.host, state.run_dir)
                state.staged = False
            except Exception as error:
                log("WARNING the provider's files could not be removed yet: %s" % error)
        try:
            _note_ignored_settings(state, definition, preset)
        except Exception as error:              # a note about the settings must not lose a run that flew
            log("WARNING the settings the runner ignored could not be noted: %s: %s" % (type(error).__name__, error))
        _finish_record(state, status, failure)

        # ---- 8. analyse, also a failed run, for the passes that finished
        if not state.hurry:
            state.flags += summarize(state.run_dir, log)
            analysed = True
    except KeyboardInterrupt:
        log("interrupted during the analysis")
        state.flags.append("analysis_interrupted")
    finally:
        # ---- 9. clean up, always
        _cleanup(state, restore)
    if state.record is None:
        return _finished_event(log, status, EXIT_CODES.get(status, 1))
    status = state.record.get("status", status)
    failure = state.record.get("failure", failure)
    if analysed:                        # ---- 10. for the Advanced page, when the run itself is over
        _keep_frames_at_the_end(state, status, log)
    figures = result_line(state.run_dir)
    log("run %s: %s%s%s" % (state.record["id"], status,
                           (" (%s: %s)" % (failure["code"], failure["detail"])) if failure else "",
                           ("; " + figures) if figures else ""))
    log("folder: %s" % state.run_dir)
    return _finished_event(log, status, EXIT_CODES.get(status, 1), state.run_dir)


# ---------------------------------------------------------------- play once

class PlayRefused(Exception):
    """play_once cannot start now (a run, a job or another play holds the data root, or the arguments are wrong)."""


def _job_in_this_process():
    """The job of this process while it runs (jobs.current() also answers with the last finished one), or None."""
    jobs = sys.modules.get("rbench.jobs")
    try:
        found = jobs.current() if jobs is not None else None
    except Exception:
        return None
    return found if found is not None and found.get("status") == "running" else None


def play_folder(cfg, runner_id):
    """A fresh snapshots\\play\\<id> folder (id: UTC stamp and runner id) with an empty data\\ in it."""
    root = os.path.join(paths.snapshots_dir(cfg), "play")
    os.makedirs(root, exist_ok=True)
    for _ in range(5):
        play_id = "%s-%s" % (winutil.utc_stamp(), runner_id)
        folder = os.path.join(root, play_id)
        try:
            os.mkdir(folder)
            os.mkdir(os.path.join(folder, "data"))
            return play_id, os.path.join(folder, "data")
        except FileExistsError:
            time.sleep(1.05)
    raise OSError("cannot create a new play folder in %s" % root)


def play_env(base_env, definition, data_dir, cache_dir, host_dir, extra=None, runtime_dirs=None):
    """The environment of a normal start: the family's variables stripped as for a run, then only the runner's
    folders (data, cache, DLSS and Streamline as for a run, see runtime_folders); no preset, plugin or provider
    variable."""
    strip = runners.strip_prefixes(definition)
    full = {name: value for name, value in base_env.items() if not name.upper().startswith(strip)}
    dlss_dir, streamline_dir = runtime_folders(host_dir, runtime_dirs)
    own = {definition.var("DATA_DIR"): data_dir, definition.var("CACHE_DIR"): cache_dir,
           definition.var("DLSS_PATH"): dlss_dir,
           definition.var("STREAMLINE_DIR"): streamline_dir}
    own.update(extra or {})
    full.update(own)
    return full, own


def play_once(cfg, runner_id, build_key=None, purpose="profile", data_dir=None, emit=None, cancel=None, out=None,
              start=None, before=None, after=None):
    """Start a runner build the normal way, not as a benchmark: no proxy, hook, plugin, capture or settings.ini
    pins, with a fresh data folder snapshots\\play\\<id>\\data (data_dir: continue in that folder). The player
    accepts the terms and sets the brightness (purpose "profile") or plays to free roam and saves (purpose "save")
    and quits; this waits until the runner ends or cancel (a threading.Event) is set, then closes it.

    start: what the fresh data folder holds before the game starts. None (or "new"): nothing, a new game.
    "benchmark": a copy of the benchmark save and the profile container, as a run gets them (datadir.prepare), so
    the player stands where the flights start. {"folder": path}: a copy of the game data in that data folder (the
    folder that holds 7952987A). The game always plays on a copy: neither the benchmark save's snapshot nor the
    folder named is written to. Not with data_dir (a play that continues keeps what it has).

    before, after: called with the log function while this play holds the run lock: before the game starts (the backup
    of the save, playthrough.before_session; an OSError from it refuses the play), and when it has ended or did not
    start (playthrough.after_session, which never raises).

    Returns {"data_dir", "exit_code", "seconds", "play_id", "purpose", "runner", "build"}. Raises PlayRefused while
    a run, a job or another play holds the data root (LIVE-RUN.lock, LIVE-JOB.lock), and for wrong arguments."""
    log = Progress(out, emit)
    try:
        return _play_once(log, cfg, runner_id, build_key, purpose, data_dir, cancel, start, before, after)
    finally:
        log.detach()


def play_start(start):
    """(kind, folder) of a play's start: ("new", None), ("benchmark", None) or ("folder", <data folder>). Raises
    PlayRefused for anything else, and for a folder that holds no game data."""
    if start in (None, "new"):
        return "new", None
    if start == "benchmark":
        return "benchmark", None
    if isinstance(start, dict) and isinstance(start.get("folder"), str) and start["folder"]:
        folder = os.path.abspath(start["folder"])
        if not os.path.isdir(os.path.join(folder, runners.TITLE_ID, "saves")):
            raise PlayRefused("no game save is in %s (it has no %s\\saves folder)" % (folder, runners.TITLE_ID))
        return "folder", folder
    raise PlayRefused("start must be \"new\", \"benchmark\" or {\"folder\": a data folder}, not %r" % (start,))


def fill_play_folder(cfg, data_dir, kind, source, fake, log):
    """Put the start of a play into its fresh, empty data folder: the benchmark save with the profile container
    (kind "benchmark"), or a copy of another data folder's game data (kind "folder"). Only copies are made."""
    if kind == "benchmark":
        os.rmdir(data_dir)                      # datadir.prepare makes it, as for a run
        try:
            placed = datadir.prepare(cfg, os.path.dirname(data_dir), fake=fake)
        except datadir.DataError as error:
            os.makedirs(data_dir, exist_ok=True)
            raise PlayRefused("the benchmark save cannot be used for this play: %s" % error)
        os.makedirs(data_dir, exist_ok=True)
        used = placed.get("save") or {}
        log("the play starts from a copy of the benchmark save%s" % (
            " \"%s\"" % used["title"] if used.get("title") else ""))
    elif kind == "folder":
        try:
            shutil.copytree(os.path.join(source, runners.TITLE_ID), os.path.join(data_dir, runners.TITLE_ID))
        except OSError as error:
            raise PlayRefused("the save in %s could not be copied: %s" % (source, error))
        log("the play starts from a copy of the game data in %s" % source)
        _add_title_profile(cfg, os.path.join(data_dir, runners.TITLE_ID), log)


def _add_title_profile(cfg, title, log):
    """Give a copied save rbench's own title profile when the copy brought none, so that the game does not ask for
    its first-start answers (text size, brightness, the notices) again. A profile the copy brought stays as it is.
    Best effort: without one the game simply asks."""
    try:
        found = datadir.find_container(cfg)
        if found.get("state") not in ("ok", "unlisted") or not found.get("name") or not found.get("dir"):
            return
        kind = str(found["name"]).split("~", 1)[0]
        saves = os.path.join(title, "saves")
        for base, folders, _files in os.walk(saves):
            if any(name.split("~", 1)[0] == kind for name in folders):
                return                          # the copy has a profile of its own
            if base.count(os.sep) - saves.count(os.sep) >= 2:
                del folders[:]                  # containers lie two levels below saves\: no need to go deeper
        target = os.path.join(datadir.user_dir(title), found["name"])
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copytree(found["dir"], target)
        log("the copy had no title profile: rbench's own was added, so the game does not ask for its first-start "
            "answers again")
    except (OSError, KeyError, ValueError) as error:
        log("the title profile could not be added to the copy (%s): the game may ask for its first-start answers"
            % error)


def refuse_play(cfg, runner_id, build_key, data_dir=None):
    """The definition of the runner to play with. PlayRefused for all that stands in the way before anything is made:
    an unknown build, a data folder that breaks the path rules, a live run or job, no game file."""
    try:
        definition = resolve_runner(cfg, runner_id, build_key)
    except KeyError as error:
        raise PlayRefused(str(error))
    # rbench's own folders; one that the user names (rbench-cli play --data-dir) is the user's choice.
    handed = os.path.abspath(data_dir or paths.snapshots_dir(cfg))
    if paths.check_path(handed) and (data_dir is None or any(
            winutil.path_is_under(handed, folder) for folder in (paths.snapshots_dir(cfg), paths.play_dir(cfg)))):
        raise PlayRefused("%s. Step 1 of the setup offers a folder that works" % paths.rule_sentence(handed))
    if _job_in_this_process() is not None:
        raise PlayRefused("a job is running: Play waits until it has finished")
    held = lock.busy(cfg["work_dir"])
    if held is not None:
        raise PlayRefused(lock.words(held["info"]) + ": Play waits until it has finished")
    if not cfg.get("fake"):
        game = cfg.get("game_exe") or ""
        if not game or not os.path.isfile(game):
            raise PlayRefused("the game file is not set or missing: %r" % game)
    return definition


def _refuse_cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise PlayRefused("cancelled before the game was started")


def _play_once(log, cfg, runner_id, build_key, purpose, data_dir, cancel, start=None, before=None, after=None):
    if purpose not in PLAY_PURPOSES:
        raise PlayRefused("purpose must be %s, not %r" % (" or ".join(PLAY_PURPOSES), purpose))
    start_kind, start_folder = play_start(start)
    if data_dir is not None and start_kind != "new":
        raise PlayRefused("a play that continues in its data folder keeps what it has: start does not go with "
                          "data_dir")
    if data_dir is not None and not os.path.isdir(data_dir):
        raise PlayRefused("the data folder to continue in does not exist: %s" % data_dir)
    definition = refuse_play(cfg, runner_id, build_key, data_dir)
    fake = bool(cfg.get("fake"))
    try:
        config.ensure_data_root(cfg)
    except OSError as error:
        raise PlayRefused("the data folder cannot be made: %s" % error)
    run_lock = lock.RunLock(cfg["work_dir"])
    try:
        run_lock.acquire({"runner": definition.name, "build": definition.build_key, "play": purpose,
                          "fake": fake}, notice=log)
    except lock.LockHeld as error:
        raise PlayRefused(lock.words(error.info))
    proc = job = runner_log = None
    started = time.perf_counter()
    exit_code = None
    ask_again = False
    try:
        if fake:
            host = _fake_host(cfg, definition, "play")
        else:
            try:
                host = sync_host(cfg, definition, "shvi")
            except _Failure as error:
                raise PlayRefused(error.detail)
            ask_again = look_at_nvprofile(cfg, definition, host, log)
        _refuse_cancelled(cancel)               # the copy of the runner and its answer can take a while
        if data_dir is None:
            play_id, data_dir = play_folder(cfg, definition.name)
            fill_play_folder(cfg, data_dir, start_kind, start_folder, fake, log)
        else:
            play_id = os.path.basename(os.path.dirname(os.path.abspath(data_dir)))
        folder = os.path.dirname(os.path.abspath(data_dir))
        run_lock.update(play_dir=folder, host_dir=host["host_dir"])
        if before is not None:
            try:
                before(log)
            except OSError as error:
                raise PlayRefused("the save could not be backed up and made ready, so the game was not started: %s"
                                  % error)
        cache_dir = cache_dir_of(cfg, definition, folder)
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
        extra = {}
        if fake:
            extra = {"RBENCH_FAKE_PLAY": "1", "RBENCH_FAKE_SPEED": "%g" % fake_speed(),
                     "RBENCH_FAKE_PREFIX": definition.prefix,
                     "RBENCH_FAKE_PLAY_SAVE": "1" if purpose == "save" else "0"}
            for name in ("RBENCH_FAKE_PLAY_S", "RBENCH_FAKE_FAIL"):     # FAIL no_save: the player saves nothing
                if os.environ.get(name):
                    extra[name] = os.environ[name]
        full_env, own_env = play_env(os.environ, definition, data_dir, cache_dir, host["host_dir"], extra,
                                     runtime_dirs=host)
        if fake:
            command = fake_command(cfg, definition, runners.CONSOLE)
        else:
            command = [host["exe"], "run", cfg["game_exe"], "--execute", "--console", runners.CONSOLE]
        with open(os.path.join(folder, "play.json"), "w", encoding="utf-8", newline="\n") as handle:
            json.dump({"schema": "rbench-play-1", "id": play_id, "purpose": purpose, "runner": definition.name,
                       "build": definition.build_key, "profile": definition.profile.name, "start": start_kind,
                       "created_utc": winutil.utc_iso(), "command": command, "env": own_env}, handle, indent=1)
        log("play once (%s): %s, build %s, data folder %s" % (purpose, definition.display_name,
                                                              runners.build_label(definition), data_dir))
        runner_log = open(os.path.join(folder, "runner.log"), "ab")
        log_from = runner_log.tell()            # where this session's lines begin (a timed run reads them, gamelog.py)
        _refuse_cancelled(cancel)               # and so can the backup of the save
        job = winutil.kill_on_close_job()
        proc, tied = spawn_process(cfg, command, full_env, host["host_dir"], job, runner_log)
        if not tied:
            winutil.assign_to_job(job, proc._handle)
        run_lock.update(runner_pid=proc.pid, runner_started=winutil.process_start_time(proc.pid),
                        runner_log_from=log_from)
        log("runner started: process %d (not a benchmark: no hook, plugin or capture)" % proc.pid)
        log.event("runner_started", pid=proc.pid, first_start=None, deadline_s=None)
        how = "ended"
        while proc.poll() is None:
            if cancel is not None and cancel.is_set():
                log("cancelled: the runner is closed")
                timing = supervise.Timing.for_runner(definition.startup_timeout_s,
                                                     fake_speed() if fake else 1.0)
                result = supervise.stop_runner(proc, winutil.find_main_window(proc.pid), timing, log, settle=False)
                how = {"already": "ended"}.get(result["how"], result["how"])
                break
            time.sleep(0.2)
        exit_code = proc.poll()
        log("runner ended with exit code %s" % exit_code)
        log.event("runner_stopped", how=how, exit_code=exit_code)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        if runner_log is not None:
            runner_log.close()
        winutil.close_handle(job)
        try:
            if after is not None:
                after(log)
            # The runner may have set the profile itself in this play, or the user in the runner's own box.
            if ask_again and exit_code is not None and not (cancel is not None and cancel.is_set()):
                look_at_nvprofile(cfg, definition, host, log)
        finally:
            run_lock.release()
    return {"data_dir": data_dir, "exit_code": exit_code, "seconds": round(time.perf_counter() - started, 1),
            "play_id": play_id, "purpose": purpose, "runner": definition.name, "build": definition.build_key}
