# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Providers: the three ways the flight gets into a runner's process.

shvi    ScriptHook VI's core (shvi_core.dll) from rbench's hook pack, started by
        rbench's proxy xinput1_4.dll beside the host exe. The hook folder
        <run>\\shvi is private to the run: the core, its native table and the
        flight plugin, copied from the verified hook pack, plus overlay.off and
        crash_report.off (no drawing, no crash helper).
vise    VISE's proxy and core beside the host exe (installed on demand,
        vendor.install_vise); its bridge loads the same plugin. Its files are
        removed from the host again after the run.
virage  VIrage's flight file (rbench.virage: downloaded on request, kept verified),
        copied into <run>\\virage and loaded by rbench's proxy, which calls
        nothing in it (RBENCH_HOOK_ENTRY=-): the file starts by itself. It starts
        a new game, so no save is used and nothing is pressed. It flies from the
        host folder of shvi and leaves nothing beside the host exe but the proxy.

What each one is like stands in one table, runners.PROVIDER_TRAITS, and the rest of
the harness asks that table instead of testing a provider's name. What each one does
to put its files in place, and to take them out again, is in this module. The rest of
the harness only knows the event file of the flight.
"""
import collections
import json
import os
import re
import shutil

from . import config, hosts, paths, runners, vendor, virage

PLUGIN_NAME = "benchmark_flyover.asi"
PROXY_NAME = "xinput1_4.dll"
PROXY_LOG = runners.PROXY_LOG
STAGED_RECORD = ".rbench-staged.json"
VISE_LOG = "vise.log"
VISE_ROOT_FILES = ("xinput1_4.dll", "vise_core.dll", "vise.ini")
VISE_DEFAULT_STAGED = VISE_ROOT_FILES + ("profiles/1.0.2.1.json", "profiles/natives.1.0.2.1.json",
                                         "plugins/" + PLUGIN_NAME)

_SHVI_READY = re.compile(r"ready: (\d+) plugin")
_SHVI_INERT = ("staying inert", "preflight refused:")
_VISE_READY = ("script-thread inline hook installed at", "loaded plugin '%s'" % PLUGIN_NAME)
# Lines of VISE's log that mean the hook will not fly the plugin,
# or that VISE does something a benchmark run must not have.
_VISE_INERT = (
    "vise.ini not found; using defaults", "problem in 'vise.ini'", "script-thread inline hook skipped",
    "plugins directory unavailable", "no native map entries loaded", "no valid profiles loaded",
    "failed to load profile", "[ERROR]", "DX12 ImGui overlay installed", "save blob installed",
    "attached ViceHook compatibility bridge", "plugin tick faulted", "plugin script fiber faulted",
    "script-context check faulted",
)


class ProviderError(Exception):
    pass


def proxy_build_path():
    """The proxy DLL a run puts beside the host: <install>\\proxy\\xinput1_4.dll in an installed rbench (design 2.5,
    where the image puts it), else <app root>\\proxy\\build\\xinput1_4.dll of a checkout (proxy\\build.cmd)."""
    install = paths.install_root()
    if install is not None:
        return os.path.join(install, "proxy", PROXY_NAME)
    return os.path.join(config.repo_dir(), "proxy", "build", PROXY_NAME)


SHVI_FOLDER = "shvi"
# Marker files the hook reads from its own folder: no overlay (no drawing, no DXGI hooks) and no crash helper.
SHVI_MARKERS = ("overlay.off", "crash_report.off")


def vendor_paths(cfg):
    """Where a run's files come from: the hook pack's three files and VISE's folder."""
    files = vendor.hook_pack_files(cfg)
    return {
        "hook_pack_dir": vendor.hook_pack_dir(cfg),
        "hook_dir": vendor.hook_pack_dir(cfg),
        "hook": files["hook"],
        "natives": files["natives"],
        "plugin": files["plugin"],
        "vise_dir": vendor.vise_dir(cfg),
    }


# Why an input method goes only with the providers whose row lists it (runners.PROVIDER_TRAITS).
_INPUT_NEEDS = {
    "keys": "only our proxy has the virtual controller",
    "none": "a flight from the benchmark save needs the accept presses",
}


def check_combination(provider, input_method):
    """A sentence when provider and input method do not go together, else None. A provider goes with the input
    methods of its row in runners.PROVIDER_TRAITS and with no other."""
    row = runners.PROVIDER_TRAITS.get(provider) if isinstance(provider, str) else None
    if row is None:
        return "unknown provider %r" % (provider,)
    if input_method not in runners.INPUT_METHODS:
        return "unknown input method %r" % (input_method,)
    if input_method in row.inputs:
        return None
    if not row.presses_accept:
        return "provider %s %spresses no button: leave --input out (or use --input %s)" % (
            provider, "starts a new game and " if row.start == runners.START_NEW_GAME else "", row.inputs[0])
    owners = [name for name in runners.PROVIDERS if input_method in runners.PROVIDER_TRAITS[name].inputs]
    return "input method %s needs provider %s: %s; use --input %s with provider %s" % (
        input_method, " or ".join(owners), _INPUT_NEEDS.get(input_method, "no other provider can use it"),
        row.inputs[0], provider)


def hook_log_path(provider, host, run_dir):
    """Where the log lies that says whether the provider's flight code was loaded (stage's "hook_log")."""
    if provider == "shvi":
        return os.path.join(run_dir, SHVI_FOLDER, "shvi.log")
    if provider == "vise":
        return os.path.join(host["host_dir"], VISE_LOG)
    if provider == "virage":
        return os.path.join(run_dir, PROXY_LOG)
    raise ProviderError("unknown provider %r" % (provider,))


def _require(path, what, advice="run: bench.py setup"):
    if not os.path.exists(path):
        raise ProviderError("%s is missing: %s (%s)" % (what, path, advice))


def _verified_pack(cfg):
    """verify_hook_pack's result, or ProviderError naming what is wrong with the pack."""
    checked = vendor.verify_hook_pack(cfg)
    if not checked["ok"]:
        raise ProviderError("the hook pack does not verify: %s" % "; ".join(checked["problems"]))
    return checked


def _copy_checked(source, target, sha256):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(source, target)
    if hosts.sha256_file(target) != sha256:
        raise ProviderError("the copy of %s differs from the hook pack's file" % source)


def _copy_if_different(source, target):
    if os.path.isfile(target) and hosts.sha256_file(source) == hosts.sha256_file(target):
        return False
    shutil.copy2(source, target)
    return True


def _stage_shvi(cfg, host, run_dir, input_method):
    root = os.path.join(run_dir, SHVI_FOLDER)
    if os.path.exists(root):
        raise ProviderError("the run already has a hook folder: %s" % root)
    if cfg.get("fake"):
        os.makedirs(os.path.join(root, "plugins"))
    else:
        checked = _verified_pack(cfg)
        _require(proxy_build_path(), "the proxy DLL")
        folder = checked["folder"]
        # Only the three files the hook needs: the core, its native table and the flight plugin (the hook loads
        # every .asi in plugins\, so that folder holds ours alone). Each copy is checked against the pack.
        os.makedirs(root)
        for name in (vendor.HOOK_FILE, vendor.NATIVES_FILE, vendor.PLUGIN_FILE):
            _copy_checked(os.path.join(folder, *name.split("/")), os.path.join(root, *name.split("/")),
                          checked["files"][name]["sha256"])
        _copy_if_different(proxy_build_path(), os.path.join(host["host_dir"], PROXY_NAME))
    for marker in SHVI_MARKERS:
        with open(os.path.join(root, marker), "wb"):
            pass
    env = {
        "RBENCH_PROXY": "1",
        "RBENCH_HOOK_DLL": os.path.join(root, "shvi_core.dll"),
        "RBENCH_PROXY_LOG": os.path.join(run_dir, PROXY_LOG),
    }
    if input_method == "keys":
        env["RBENCH_KEYS_FILE"] = os.path.join(run_dir, "keys.txt")
    return {"env": env, "hook_log": os.path.join(root, "shvi.log")}


# ---------------------------------------------------------------- virage: VIrage's flight file

_FROM_A_SAVE = "leave --provider out to fly from the benchmark save"
_INSTALL = "rbench-cli virage install"
# Said by preflight before anything is made, and again by staging should the file go missing in between.
FLIGHT_FILE_MISSING = ("VIrage's flight file is not downloaded yet. Download it first (run: %s), or %s."
                       % (_INSTALL, _FROM_A_SAVE))
FLIGHT_FILE_OK = "VIrage's flight file %s is verified: %s"
FLIGHT_FILE_PRACTICE = "VIrage's flight file is not needed with \"fake\": true"
_NOT_STARTED = "The game was not started."


def _sentence(error):
    """An error's words as a sentence: a capital first, a full stop last."""
    text = str(error).strip()
    text = text[:1].upper() + text[1:]
    return text if text.endswith((".", ")")) else text + "."


def _no_start_rules(version):
    """A pinned flight file whose start-up texts this rbench does not hold could only be watched blind."""
    return ("This rbench does not know what VIrage's flight file %s says while it starts, so it cannot watch such "
            "a flight. Update rbench, or %s." % (version, _FROM_A_SAVE))


def _flight_file_state(cfg):
    """(problem, version, path) of VIrage's kept flight file. problem is None when the file is downloaded, every
    kept file is still the pinned one and this rbench holds the start-up texts of that version; else it is the
    finished words that say what is wrong and what to do. Reads only."""
    found = virage.status(cfg)
    version = found["version"]
    if not found["available"]:
        # This build pins no release, or its pin cannot be read: no download would help.
        return ("This rbench cannot fly without a save: %s. To fly from the benchmark save, leave --provider out."
                % "; ".join(found["problems"]).rstrip(".")), None, None
    if not found["installed"]:
        return FLIGHT_FILE_MISSING, version, None
    path = found["flight_file"]
    if not found["verified"]:
        try:
            path = virage.flight_file(cfg)          # virage's own words for files that are gone or changed
        except virage.VirageError as error:
            # virage says "Download it again." itself: here it is said once, with the command, at the end.
            said = _sentence(error).replace(" Download it again.", "", 1)
            return "%s Download it again (run: %s), or %s." % (said, _INSTALL, _FROM_A_SAVE), version, None
    if virage.start_rules(version) is None:
        return _no_start_rules(version), version, None
    return None, version, path


def flight_file_preflight(cfg):
    """What preflight says about VIrage's flight file, for a provider whose row in runners.PROVIDER_TRAITS needs
    "flight_file": {"problems": [finished sentences, each says what is wrong and what to do; no advice is to be
    added], "ok": the words for a file that is ready}. A problem refuses the run. Reads only: every kept file is
    hashed again, nothing is made or changed. Practice mode needs no file and has no problem."""
    if cfg.get("fake"):
        return {"problems": [], "ok": FLIGHT_FILE_PRACTICE}
    problem, version, path = _flight_file_state(cfg)
    if problem:
        return {"problems": [problem], "ok": ""}
    return {"problems": [], "ok": FLIGHT_FILE_OK % (version, path)}


def _stage_virage(cfg, host, run_dir, input_method):
    """VIrage's flight file for one run: a verified copy in <run>\\virage, rbench's proxy beside the host exe, and
    the variables that make the proxy load the copy and the copy start a new game and fly. Every refusal is a
    ProviderError whose text is finished words for the user.

    No key file is named: its variable alone would switch the proxy's virtual controller on. Nothing is written
    into the host folder but the proxy, and no staging record: the folder is shvi's, and a record there would make
    the emergency clean-up take VISE's files, the proxy among them, out of it. Practice mode makes the folder
    <run>\\virage and nothing else: no file is verified or copied."""
    root = os.path.join(run_dir, virage.STAGED_FOLDER)
    staged = os.path.join(root, virage.STAGED_NAME)
    game = cfg.get("game_exe") or ""
    if cfg.get("fake"):
        if os.path.lexists(root):
            raise ProviderError("The run already has a VIrage folder: %s. %s" % (root, _NOT_STARTED))
        os.makedirs(root)
        if not game:
            # A practice run names this program on its command line when no game file is set.
            from . import firstrun
            game = firstrun.GAME_EXE_NAME
    else:
        # The flight file reads the game's program from this path and gives up without a word when it cannot.
        if not game:
            raise ProviderError("No game file is chosen. Pick it in rbench's Setup. %s" % _NOT_STARTED)
        if not os.path.isfile(game):
            raise ProviderError("The game file is missing: %s. Pick it again in rbench's Setup. %s"
                                % (game, _NOT_STARTED))
        problem, _version, _path = _flight_file_state(cfg)
        if problem:
            raise ProviderError("%s %s" % (problem, _NOT_STARTED))
        proxy = proxy_build_path()
        if not os.path.isfile(proxy):
            raise ProviderError("rbench's controller proxy is missing: %s. Install rbench again (from a source "
                                "checkout, run: bench.py setup). %s" % (proxy, _NOT_STARTED))
        try:
            staged = virage.stage(cfg, run_dir)
        except virage.VirageError as error:
            raise ProviderError("%s %s" % (_sentence(error), _NOT_STARTED)) from None
        try:
            _copy_if_different(proxy, os.path.join(host["host_dir"], PROXY_NAME))
        except OSError as error:
            raise ProviderError("rbench's controller proxy could not be put beside the runner's program in %s: "
                                "%s. %s" % (host["host_dir"], error.strerror or error, _NOT_STARTED)) from None
    env = {
        "RBENCH_PROXY": "1",
        "RBENCH_HOOK_DLL": staged,
        # Load only: the proxy calls nothing in the file, which starts its own thread when it is loaded.
        "RBENCH_HOOK_ENTRY": "-",
        "RBENCH_PROXY_LOG": os.path.join(run_dir, PROXY_LOG),
        "VIRAGE_FLIGHT": "1",
        "BENCHMARK_BOOT_FALLBACK": "1",
        "BENCHMARK_GAME_EXE": game,
    }
    return {"env": env, "hook_log": os.path.join(run_dir, PROXY_LOG)}


def _vise_sources(cfg):
    """[(source file, path inside the host with forward slashes)] for a VISE staging:
    VISE's proxy, core, rbench's vise.ini and the two profiles (no Luau plugin, no
    scripts), plus the flight plugin from the hook pack."""
    status = vendor.vise_status(cfg)
    if not status["verified"]:
        raise ProviderError("VISE is not ready: %s (install it from rbench's settings, or use provider shvi)"
                            % "; ".join(status["problems"]))
    root = status["dir"]
    items = [(os.path.join(root, name), name) for name in VISE_ROOT_FILES]
    items += [(os.path.join(root, "profiles", name), "profiles/" + name)
              for name in ("1.0.2.1.json", "natives.1.0.2.1.json")]
    for source, relative in items:
        _require(source, "VISE's " + relative)
    checked = _verified_pack(cfg)
    items.append((os.path.join(checked["folder"], *vendor.PLUGIN_FILE.split("/")), "plugins/" + PLUGIN_NAME))
    return items


def _stage_vise(cfg, host, run_dir, input_method=None):
    folder = host["host_dir"]
    if not os.path.isdir(folder):
        raise ProviderError("the host folder is missing: %s" % folder)
    _unstage_vise(folder, None)
    if not cfg.get("fake"):
        items = _vise_sources(cfg)
        # The record is written first, so that a staging cut short can still be undone.
        _write_staged(folder, [relative for _, relative in items], run_dir)
        for source, relative in items:
            target = os.path.join(folder, relative.replace("/", os.sep))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(source, target)
    else:
        _write_staged(folder, [], run_dir)
    return {"env": {}, "hook_log": os.path.join(folder, VISE_LOG)}


def _write_staged(folder, files, run_dir):
    with open(os.path.join(folder, STAGED_RECORD), "w", encoding="utf-8") as handle:
        json.dump({"provider": "vise", "files": files, "run_dir": run_dir}, handle, indent=1)


def _unstage_vise(folder, run_dir):
    """Take VISE's files out of a host again. With a run folder, vise.log is
    first copied there as hook.log. Raises ProviderError naming what could not
    be removed (the files are locked while the runner still runs)."""
    if not os.path.isdir(folder):
        return
    record_path = os.path.join(folder, STAGED_RECORD)
    files = list(VISE_DEFAULT_STAGED)
    try:
        with open(record_path, "r", encoding="utf-8") as handle:
            files += [name for name in json.load(handle).get("files", []) if isinstance(name, str)]
    except (OSError, ValueError, AttributeError):
        pass
    log = os.path.join(folder, VISE_LOG)
    if run_dir and os.path.isfile(log) and os.path.isdir(run_dir):
        shutil.copyfile(log, os.path.join(run_dir, "hook.log"))
    failed = []
    for relative in dict.fromkeys(files + [VISE_LOG]):
        if ".." in relative.replace("\\", "/").split("/") or os.path.isabs(relative):
            continue
        target = os.path.join(folder, relative.replace("/", os.sep))
        try:
            os.remove(target)
        except FileNotFoundError:
            pass
        except OSError as error:
            failed.append("%s (%s)" % (target, error.strerror or error))
    for name in ("profiles", "plugins"):
        try:
            os.rmdir(os.path.join(folder, name))
        except OSError:
            pass
    if failed:
        raise ProviderError("could not remove VISE's files from the host: " + "; ".join(failed))
    try:
        os.remove(record_path)
    except FileNotFoundError:
        pass


# Each provider's own way to put its files in place: (cfg, host, run_dir, input_method) -> stage's answer.
_STAGES = {"shvi": _stage_shvi, "vise": _stage_vise, "virage": _stage_virage}


def stage(provider, cfg, host, run_dir, input_method):
    """Put the provider's files in place for one run.
    Returns {"env": variables for the runner process, "hook_log": path of the log that says whether the flight
    code was loaded}. ProviderError when provider and input method do not go together, or when a file the
    provider needs is not there or not the verified one."""
    problem = check_combination(provider, input_method)
    if problem:
        raise ProviderError(problem)
    return _STAGES[provider](cfg, host, run_dir, input_method)


def staged_files(provider, host, run_dir):
    """Where stage puts the files a run's record names by their hashes: {"hook": the file that holds the flight
    code's loader or the flight code itself, "plugin": the flight plugin, or None for a provider that has
    none}. Paths only: in practice mode no file lies there."""
    if provider == "shvi":
        root = os.path.join(run_dir, SHVI_FOLDER)
        return {"hook": os.path.join(root, "shvi_core.dll"), "plugin": os.path.join(root, "plugins", PLUGIN_NAME)}
    if provider == "vise":
        folder = host["host_dir"]
        return {"hook": os.path.join(folder, "vise_core.dll"), "plugin": os.path.join(folder, "plugins", PLUGIN_NAME)}
    if provider == "virage":
        return {"hook": os.path.join(run_dir, virage.STAGED_FOLDER, virage.STAGED_NAME), "plugin": None}
    raise ProviderError("unknown provider %r" % (provider,))


def unstage(provider, cfg, host, run_dir):
    """Undo what stage put beside the host exe. Safe to call more than once.
    Only vise has something to undo. shvi and virage leave rbench's proxy there, which does nothing without
    RBENCH_PROXY=1, and their other files lie in the run folder, where they stay as part of the run."""
    if provider == "vise":
        _unstage_vise(host["host_dir"], run_dir)


def _host_folders(cfg, problems):
    """Every host folder there is: hosts.host_dirs (WP-E2) when the module has it, else the same rule here: the
    hosts of an old configuration file (<work_dir>\\hosts\\<name>-<provider>) and the library builds' hosts
    (<library>\\runners\\<id>\\hosts\\<key>-<provider>). A library that cannot be read is added to problems."""
    lister = getattr(hosts, "host_dirs", None)
    if lister is not None:
        try:
            return list(lister(cfg))
        except Exception as error:       # another owner's module: report it, clean what can be reached
            problems.append("the host folders could not be listed: %s" % error)
    roots = [config.hosts_dir(cfg)] if (cfg or {}).get("work_dir") else []
    try:
        from . import library
        roots += [library.hosts_dir(cfg, runner_id) for runner_id in library.runner_ids(cfg)]
    except Exception as error:           # an unreadable library must not stop the clean-up of the other hosts
        problems.append("the runner library could not be read: %s" % error)
    found = []
    for root in dict.fromkeys(roots):
        if not os.path.isdir(root):
            continue
        for name in sorted(os.listdir(root)):
            folder = os.path.join(root, name)
            if os.path.isdir(folder) and not os.path.islink(folder):
                found.append(folder)
    return found


def unstage_leftovers(cfg):
    """Emergency clean-up without a run: take VISE's files out of every host folder (library builds' hosts and
    those of an old configuration file) that still has a staging record. Returns the problems as sentences."""
    problems = []
    for folder in _host_folders(cfg, problems):
        record_path = os.path.join(folder, STAGED_RECORD)
        if not os.path.isfile(record_path):
            continue
        run_dir = None
        try:
            with open(record_path, "r", encoding="utf-8") as handle:
                run_dir = json.load(handle).get("run_dir")
        except (OSError, ValueError, AttributeError):
            pass
        try:
            _unstage_vise(folder, run_dir if isinstance(run_dir, str) else None)
        except (ProviderError, OSError) as error:
            problems.append(str(error))
    return problems


def _read_log(path):
    try:
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def hook_log_tail(hook_log, lines=3):
    """The last lines of the hook's log, for failure messages."""
    text = [line.strip() for line in _read_log(hook_log).splitlines() if line.strip()]
    return " | ".join(text[-lines:])


def hook_state(provider, hook_log):
    """"waiting", "ready" or "inert: <reason>", read from the hook's log.

    shvi is ready at its line "ready: <n> plugin(s); ..." with n of at least 1,
    and inert at any "staying inert" line. vise is ready when its script-thread
    hook is installed and the plugin is loaded, and inert at any of the lines
    _VISE_INERT lists as a failed or unwanted start."""
    text = _read_log(hook_log)
    if not text:
        return "waiting"
    lines = text.splitlines()
    if provider == "shvi":
        for line in lines:
            if any(needle in line for needle in _SHVI_INERT):
                return "inert: " + line.strip()
        match = _SHVI_READY.search(text)
        if match:
            if int(match.group(1)) < 1:
                failed = [line.strip() for line in lines if line.lstrip().startswith("plugin ")
                          or " plugin " in line and ("failed" in line or "skipped" in line
                                                     or "returned" in line)]
                return "inert: the hook loaded no plugin" + (": " + " | ".join(failed[-2:]) if failed else "")
            return "ready"
        return "waiting"
    for line in lines:
        if any(needle in line for needle in _VISE_INERT):
            return "inert: " + line.strip()
    if "plugin directory load complete: loaded=0" in text:
        return "inert: VISE loaded no plugin"
    if all(needle in text for needle in _VISE_READY):
        return "ready"
    return "waiting"


# ---------------------------------------------------------------- watching the start of a flight

# The supervisor follows the first phase of a run, until the flight code is at work in the game, through a watch:
# an object made by start_watch for the run's provider. Both kinds answer the same questions, so the supervisor
# never asks which provider it has.
#
#   line(text)       a complete line of runner.log, handed over as the supervisor reads the log (each line once).
#                    True when the line says something a look would act on at once; the supervisor then looks.
#   look()           (state, failure code, detail). state: "waiting"; "loaded", the flight code is in the runner
#                    and the game is not changed yet; "ready", the phase is over; "failed", the run ends now with
#                    that code and detail. A look after "ready" can still say "failed".
#   overdue(elapsed_s, since_mapped_s, timing)
#                    None, or (failure code, detail) when the phase has lasted too long. elapsed_s counts from the
#                    runner's start, since_mapped_s from the moment the supervisor read the runner's own line that
#                    the game's image is mapped (None: no such line so far). timing is the supervisor's Timing: its
#                    waits are in the supervisor's seconds, and times its speed they are the seconds to tell.
#   wait_note()      what the phase waits for, for a progress line of the harness log; None to write none
#   startup_detail(seconds)   the failure detail when the game is not in the world after so many seconds
#   error_sentence(name)      a sentence for the name of an error event of the flight, or None to add nothing
#   notes()          lines for the harness log that were not handed out yet
#   tail()           its last lines, for failure messages
FLIGHT_FILE_NOT_LOADED = "flight_file_not_loaded"
GAME_NOT_CHANGED = "game_not_changed"
_NEEDS_FLIGHT_FILE = "flight_file"                  # runners.NEEDS
_USE_THE_SAVE = "Leave --provider out to fly this runner from the benchmark save."
# What rbench's proxy says when it cannot load the file it was told to load (proxy/worker.c).
_PROXY_REFUSED = ("hook: not loaded", "hook: no such file", "hook: RBENCH_HOOK_DLL")


class HookLogWatch:
    """shvi and vise: the hook says in its own log whether it is up (hook_state), and the runner's log says
    nothing about it."""

    def __init__(self, provider, hook_log):
        self.provider = provider
        self.hook_log = hook_log

    def line(self, text):
        return False

    def look(self):
        state = hook_state(self.provider, self.hook_log)
        if state.startswith("inert"):
            return "failed", "hook_inert", state.partition(":")[2].strip() or state
        return state, None, ""

    def overdue(self, elapsed_s, since_mapped_s, timing):
        if elapsed_s > timing.hook_timeout_s:
            return "hook_timeout", "the hook was not ready %.0f s after the start; its log: %s" % (
                timing.hook_timeout_s * timing.speed, self.tail() or "empty or missing")
        return None

    def wait_note(self):
        return None                             # this phase never had a progress line, and its lines stay as they are

    def startup_detail(self, seconds):
        return "no anchor event %.0f s after the start; the hook's log ends: %s" % (seconds, self.tail() or "nothing")

    def error_sentence(self, name):
        return None

    def notes(self):
        return ()

    def tail(self):
        return hook_log_tail(self.hook_log)


def practice_start_version():
    """The flight file version whose start-up texts (virage.START_RULES) a practice run plays and is watched by
    when its record names none this rbench holds texts for: the pinned one, or the newest this rbench holds texts
    for when the build pins no release or one without texts. The watch asks here, and so does the practice
    runner. That runner is a child without the launcher's variables and may find no pin where the harness finds
    one, so the harness names it the record's version first (RBENCH_FAKE_FLIGHT_VERSION), and the two never read
    different tables."""
    try:
        version = virage.pin()["version"]
    except virage.VirageError:
        version = None
    if version is not None and virage.start_rules(version) is not None:
        return version
    return list(virage.START_RULES)[-1]


def _watched_version(flight_file):
    """The version whose start-up texts a run is watched by: the one the run's record names for the file that
    flies (hook_pack.flight_file). Staging refuses a real run whose version has no texts here, so only a practice
    run names one without, and it is watched by the texts the practice runner plays."""
    version = flight_file.get("version") if isinstance(flight_file, dict) else None
    if isinstance(version, str) and virage.start_rules(version) is not None:
        return version
    return practice_start_version()


class FlightFileWatch:
    """VIrage's flight file: nobody starts it and it keeps no log of its own. Three things say how far it is.
    rbench's proxy writes into its log that Windows loaded the file. The file leaves a small mark in the run
    folder when the thread it starts by itself runs. And it prints short lines on the runner's output, which the
    supervisor hands over as it reads runner.log: they say that the game was changed in memory, or why not.

    A later sign proves the earlier ones. The line that says the game is changed ends the phase even when the
    proxy's log or the mark could not be read, so that a file nobody could open for a moment never ends a run
    that flies. And any line of the file proves that it is in the runner: a run that heard one is never ended
    with the words that the file was not loaded."""

    ECHOED = 12             # so many of the file's first lines are told in the harness log
    TAIL = 3
    LINE_CHARS = 200

    def __init__(self, run_dir, proxy_log, flight_file=None):
        self.version = _watched_version(flight_file)
        self.rules = virage.start_rules(self.version)
        self.proxy_log = proxy_log
        self.mark = os.path.join(run_dir, self.rules["loaded_file"])
        self.proxy_line = None          # the proxy's words that Windows loaded the file
        self.proxy_refusal = None       # its words that the file could not be loaded
        self.started_by = None          # virage.loaded_by of the mark: "thread" is the start rbench asks for
        self.loaded = False
        self.in_runner_at = None        # seconds since the runner's start at which the file was first known there
        self.changed = False
        self.refusal = None             # virage.classify's refusal: the file's own word that it cannot go on
        self.echoed = 0
        self.last = collections.deque(maxlen=self.TAIL)
        self.pending = []

    def line(self, text):
        at = text.find(self.rules["marker"])
        if at < 0:
            return False
        said = text[at:].strip()[:self.LINE_CHARS]
        # One line at a time: a refusal or the word that the game is changed counts wherever it stands, and no
        # list of the file's lines grows while it waits for the game (it repeats one line every two seconds).
        found = virage.classify([said], self.version)
        self.last.append(said)
        news = False
        if found["refusal"] is not None and self.refusal is None:
            self.refusal = found["refusal"]
            self.pending.append("flight file: %s" % said)
            news = True
        elif not found["waiting"] and self.echoed < self.ECHOED:
            self.echoed += 1
            self.pending.append("flight file: %s" % said)
        if found["state"] == "changed" and not self.changed:
            self.changed = True
            news = True
        return news

    def _read_marks(self):
        """The proxy's log and the file's mark, both a few lines long, read whole until the file is loaded."""
        loaded = refused = None
        for line in _read_log(self.proxy_log).splitlines():
            if runners.PROXY_LOADED in line:
                loaded = line[line.find(runners.PROXY_LOADED):].strip()
            elif refused is None and any(piece in line for piece in _PROXY_REFUSED):
                refused = line[line.find("hook:"):].strip()
        self.proxy_line, self.proxy_refusal = loaded, refused
        self.started_by = virage.loaded_by(_read_log(self.mark), self.version)
        if loaded and self.started_by == "thread" and not self.loaded:
            self.loaded = True
            self.pending.append("VIrage's flight file is in the runner and has started by itself (%s: %s; %s: %s)"
                                % (os.path.basename(self.proxy_log), loaded, self.rules["loaded_file"],
                                   self.rules["loaded_text"]))

    def look(self):
        if self.refusal is not None:
            # The table's sentence for what the file said, also when the game was changed before.
            return "failed", self.refusal["code"], self.refusal["sentence"]
        if self.changed:
            return "ready", None, ""
        if not self.loaded:
            self._read_marks()
            if self.proxy_refusal and not self.proxy_line:
                return "failed", FLIGHT_FILE_NOT_LOADED, (
                    "rbench's controller proxy could not load VIrage's flight file into the runner (its log says: "
                    "%s). Something on this PC may have changed or removed the run's copy of the file, for example "
                    "an antivirus program. Run again, or %s." % (self.proxy_refusal, _FROM_A_SAVE))
        return ("loaded" if self.loaded else "waiting"), None, ""

    def _not_loaded(self, seconds):
        if self.proxy_line:
            text = ("Windows loaded VIrage's flight file into the runner, but the file did not start by itself "
                    "within %.0f s of the runner's start." % seconds)
            if self.started_by == "call":
                text += " Its mark in the run folder says the runner started it, which rbench does not ask for."
            return "%s Run again, or %s." % (text, _FROM_A_SAVE)
        # The proxy's last lines, without the counter value it writes in front of each.
        said = [line.strip() for line in _read_log(self.proxy_log).splitlines() if line.strip()]
        tail = " | ".join(line.partition(" ")[2] if line.partition(" ")[0].isdigit() else line
                          for line in said[-self.TAIL:])
        if tail:
            return ("rbench's controller proxy did not load VIrage's flight file within %.0f s of the runner's "
                    "start. The proxy's log ends: %s. Run again, or %s." % (seconds, tail, _FROM_A_SAVE))
        return ("The runner did not load rbench's controller proxy within %.0f s of its start, so VIrage's flight "
                "file was never loaded. This runner may load its controller library late, or in a way of its own. "
                "%s" % (seconds, _USE_THE_SAVE))

    @staticmethod
    def _not_changed(seconds, whole_start=False):
        # The short wait counts from the later of two moments, so its sentence names both and is the same whichever
        # came last.
        waited = ("The flight file was loaded, but %.0f s after the runner's start it had not reported that the "
                  "game was changed." if whole_start else
                  "The flight file was loaded and the runner had the game in memory, but %.0f s later the file had "
                  "not reported that the game was changed.") % seconds
        return ("%s Likely causes: this runner loads its controller library too late for the file, or the game is "
                "another version than the file knows. %s" % (waited, _USE_THE_SAVE))

    def overdue(self, elapsed_s, since_mapped_s, timing):
        if self.changed or self.refusal is not None:
            return None                         # the next look says so
        if not self.loaded and elapsed_s > timing.hook_timeout_s:
            self._read_marks()                  # the last look may be a moment old
            if not self.loaded and not self.last:
                return FLIGHT_FILE_NOT_LOADED, self._not_loaded(timing.hook_timeout_s * timing.speed)
        if self.loaded or self.last:
            # The file's own lines prove that it is in the runner, also when its two marks could not be read.
            # The file changes the game within seconds of the runner mapping it. A runner that prints no such
            # line is given the whole start-up time. The short wait counts from the later of two moments, the
            # runner's line and the file being in the runner: a file that Windows loads late has its own time.
            if self.in_runner_at is None:
                self.in_runner_at = elapsed_s
            in_runner_s = elapsed_s - self.in_runner_at
            if since_mapped_s is not None and min(since_mapped_s, in_runner_s) > timing.changed_timeout_s:
                return GAME_NOT_CHANGED, self._not_changed(timing.changed_timeout_s * timing.speed)
            if elapsed_s > timing.startup_timeout_s:
                return GAME_NOT_CHANGED, self._not_changed(timing.startup_timeout_s * timing.speed, whole_start=True)
        return None

    def wait_note(self):
        if self.loaded or self.last:
            return "waiting for VIrage's flight file to change the game"
        return "waiting for the runner to load VIrage's flight file"

    def startup_detail(self, seconds):
        return ("The flight file did not report the player in the open world within %.0f s of the runner's start. "
                "Its last lines: %s" % (seconds, self.tail() or "none"))

    def error_sentence(self, name):
        return virage.error_sentence(name, self.version)

    def notes(self):
        out, self.pending = self.pending, []
        return out

    def tail(self):
        return " | ".join(self.last)


def start_watch(provider, run_dir, hook_log, flight_file=None):
    """The watch of a run's first phase, for the run's provider (the questions it answers stand above).
    hook_log: stage's "hook_log". flight_file: the run's hook_pack.flight_file block, which names the version of
    the file that flies; None for a provider that flies with the hook pack."""
    if runners.traits(provider).needs == _NEEDS_FLIGHT_FILE:
        return FlightFileWatch(run_dir, hook_log, flight_file)
    return HookLogWatch(provider, hook_log)
