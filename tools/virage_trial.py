# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""A trial, not a part of rbench's runs: can VIrage's released virage.dll fly the route when rbench's own
controller proxy loads it, with no save, no script hook and no frame capture inside the game?

Four commands (and `rights`, which fly.cmd asks). Only `close` touches a running program, and only the trial's
own game.

    python -I tools/virage_trial.py check <folder>
        rbench's own camera check and event reader over a folder that holds scenario.jsonl and the
        p<n>-flight-camera.csv files of a flight of all six zones (a run folder of VIrage's own program, or
        the run\ folder of a trial). Also lists what the game wrote into the data folder beside them.
        Exit code 0 when every pass passes, 1 when one does not, 2 for a wrong command line.

    python -I tools/virage_trial.py prepare --run <rbench run folder> --program <copied runner program>
            --dll <virage.dll> --out <new folder> [--cache <folder>]
        Writes <out>\fly.cmd, which starts the copied program as rbench starts a runner, with the runner's
        settings of that rbench run, the route's settings for zones 1 to 6 (rbench.route.plugin_env), the
        proxy told to load the copy of virage.dll in <out>\run, and a data folder of its own that holds the
        settings file and the profile settings of that run and no save. Nothing of rbench is changed.
        fly.cmd starts the game only with normal rights, by rbench's own rule (exit code 98 otherwise).

    python -I tools/virage_trial.py status <out>
        Where a started trial stands, in one word on the last line: NOT_STARTED, WAITING, FLYING, FINISHED,
        ERROR, WRONG_DATA_FOLDER or ENDED.

    python -I tools/virage_trial.py close <out>
        Closes the trial's game as rbench closes a runner after a flight: the close message to its window,
        and an end by force only when it has not gone after 90 seconds. It acts on one process only: the one
        whose program file is the --program that prepare was given.

What the trial leaves out on purpose: no PresentMon, so no frame rates; no accept presses and no camera nudge
(virage.dll needs none); BENCHMARK_FRAME_FILE and BENCHMARK_METRICS_DIR are never set (rbench measures from
outside).

Standard library only; uses rbench's own modules from this checkout.
"""
import argparse
import glob
import hashlib
import json
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import camcheck, logcheck, route, scenario  # noqa: E402

ROUTE_NAME = "virage-reference"
TITLE_FOLDER = "7952987A"
STARTUP_TIMEOUT_S = 1800                # a first start may still build shaders; rbench's own block says 300
LEFT_OUT = ("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE", "INPUT_SCRIPT")      # paths of the rbench run itself
SHADER_REPLACE = "shader-replace"
FAMILIES = ("LARP_", "VICTORY_", "KELVAROQ_", "VISE_", "VKD3D_", "RBENCH_", "BENCHMARK_", "VIRAGE_")
NEVER_SET = ("BENCHMARK_FRAME_FILE", "BENCHMARK_METRICS_DIR", "VIRAGE_SCOUT", "BENCHMARK_SCOUT_DIR",
             "RBENCH_KEYS_FILE")
# What the flight file says when its start did not work (texts of the pinned release, matched as pieces).
REFUSALS = ("unexpected code", "nothing patched", "no tick", "prologue not refused", "cannot open scenario.jsonl")
PATCHED = "tick after script_call"      # its last line of a start that worked
PROFILE_SETTINGS = os.path.join("saves", "*", "*", "SettingsProfileSettings~*")
TRIAL_FILE = "trial.json"
SCHEMA = "rbench-virage-trial-1"
ELEVATED_EXIT = 98
CLOSE_WAITS_S = (30.0, 60.0)


class TrialError(Exception):
    """A plain sentence for the person at the keyboard."""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def plain_path(path, what):
    """An absolute path the flight file and the runners take: plain ASCII, no space, no quote, no percent."""
    path = os.path.abspath(path)
    try:
        path.encode("ascii")
    except UnicodeEncodeError:
        raise TrialError("%s must be plain ASCII: %r" % (what, path))
    if any(ch in path for ch in ' "%'):
        raise TrialError("%s must not hold a space, a quote or a percent sign: %r" % (what, path))
    return path


# ---------------------------------------------------------------- check

def data_folder_of(folder):
    """The data folder that belongs to a flight's files: data\\ inside the folder (a run of VIrage's own
    program) or beside it (a trial), else None."""
    for candidate in (os.path.join(folder, "data"), os.path.join(os.path.dirname(os.path.abspath(folder)), "data")):
        if os.path.isdir(candidate):
            return candidate
    return None


def written_files(data, limit=80):
    """([(relative path, bytes)] of the first files below a data folder, how many there are): names only."""
    found = []
    for root, dirs, names in os.walk(data):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(root, name)
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            found.append((os.path.relpath(path, data).replace("\\", "/"), size))
    return found[:limit], len(found)


def beside_line(zone, rows):
    """For a straight zone: how far the first and the last sample lie beside the route's line, whatever their time
    along it. The line's start height rests on a constant measured in flights from a save; a flight that starts
    another way may read back another height, which is a matter of the route file and not of the flying."""
    position = zone.get("position") or {}
    if position.get("model") != "linear" or len(rows) < 2:
        return []
    try:
        start, end = [float(v) for v in position["A"][:3]], [float(v) for v in position["B"][:3]]
    except (KeyError, TypeError, ValueError):
        return []
    along = [b - a for a, b in zip(start, end)]
    length = sum(d * d for d in along)
    if length <= 0:
        return []
    texts = []
    for seconds, point, _yaw in (min(rows, key=lambda row: row[0]), max(rows, key=lambda row: row[0])):
        share = sum((p - a) * d for p, a, d in zip(point, start, along)) / length
        off = [p - (a + d * share) for p, a, d in zip(point, start, along)]
        height = off[2] if abs(off[2]) >= 0.0005 else 0.0          # never "-0.000"
        texts.append("%.3f m (%+.3f m in height) at %.1f s" % (sum(v * v for v in off) ** 0.5, height, seconds))
    return ["beside the route's straight line: %s" % ", ".join(texts)]


def check(folder, out=print):
    """The camera check and the event order of every pass; True when all six pass."""
    plan = route.load_route(ROUTE_NAME)
    passes = route.plan_passes(plan, None, False)
    limits = camcheck.tolerances_of(plan)
    events, problems = scenario.read_events_ex(os.path.join(folder, "scenario.jsonl"))
    for text in problems:
        out("events: %s" % text)
    marks = scenario.session_marks(events)
    out("events: %d read; flight finished: %s; error reported: %s" % (
        len(events), "yes" if marks["finished_qpc"] is not None else "NO", marks["error"] or "none"))
    why = []
    if marks["finished_qpc"] is None:
        why.append("the events have no end of the session (finish/session)")
    if marks["error"]:
        why.append("the flight file reported the error '%s'" % marks["error"])
    good = not why
    for row in scenario.pass_status(events, passes):
        number, zone_number = row["pass"], row["zone"]
        head = "pass %s (zone %s %s)" % (number, zone_number, row["name"])
        if not row["complete"]:
            out("%s: EVENTS FAIL: %s" % (head, row["reason"]))
            good = False
        zone = camcheck.zone_of(plan, zone_number) if zone_number else None
        if zone is None:
            out("%s: FAIL: not a pass of the route" % head)
            good = False
            continue
        name = "p%s-flight-camera.csv" % number
        rows, read_problems = camcheck.read_camera_csv(os.path.join(folder, name))
        try:
            track = camcheck.check_track(zone, rows, limits)
        except camcheck.RouteError as error:
            out("%s: FAIL: the route's zone cannot be used: %s" % (head, error))
            good = False
            continue
        seen = "%d samples" % track["rows"]
        if track["max_error_m"] is not None:
            seen = ("largest distance from the route %.4f m at %.1f s (limit %.2f); read-back delay median %.3f s, "
                    "largest %.2f s (limit %.1f); %d late, %d early, %d off the route; %d samples") % (
                track["max_error_m"], track["max_error_at_s"], track["tolerance_m"], track["lag_median_s"] or 0.0,
                abs(track["lag_max_s"] or 0.0), track["lag_limit_s"], track["late_rows"], track["early_rows"],
                track["off_rows"], track["rows"])
            if track["max_yaw_error_deg"] is not None:
                seen += "; heading within %.2f degrees (limit %.1f)" % (
                    track["max_yaw_error_deg"], track["yaw_tolerance_deg"])
            if track["end_error_m"] is not None:
                seen += "; last sample %.3f m from the end" % track["end_error_m"]
        out("%s: camera.track %s: %s" % (head, track["status"].upper(), seen))
        for text in track["reasons"] + read_problems + beside_line(zone, rows):
            out("    %s" % text)
        seconds = (zone.get("position") or {}).get("T", zone.get("duration_s")) or row["seconds"]
        timing = camcheck.check_quarters(row["start_qpc"], row["checkpoints_qpc"], row["end_qpc"], row["qpc_hz"],
                                         seconds)
        out("%s: camera.timing %s: quarters %s s, each %.2f s within %.1f s" % (
            head, timing["status"].upper(),
            ", ".join("?" if value is None else "%.2f" % value for value in timing["quarters_s"]),
            timing["expected_s"], timing["tolerance_s"]))
        for text in timing["reasons"]:
            out("    %s" % text)
        good = good and track["status"] == "pass" and timing["status"] == "pass"
    data = data_folder_of(folder)
    if data is None:
        out("data folder: none found beside these files")
    else:
        files, count = written_files(data)
        out("data folder: %d files (names and sizes only)" % count)
        for relative, size in files:
            out("    %s  %d bytes" % (relative, size))
        if count > len(files):
            out("    ... and %d more, not shown" % (count - len(files)))
    out("RESULT: %s" % ("every pass passes rbench's camera check" if good
                        else "NOT every pass passes" + "".join("; " + text for text in why)))
    return good


# ---------------------------------------------------------------- prepare

def runner_settings(env, prefix):
    """The runner's own settings of an rbench run: its variables with the prefix, without the run's own paths."""
    kept = {}
    for name, value in (env or {}).items():
        if not isinstance(name, str) or not isinstance(value, str) or not name.startswith(prefix + "_"):
            continue
        if name[len(prefix) + 1:] in LEFT_OUT:
            continue
        kept[name] = value
    return kept


def copy_settings(source, target):
    """settings.ini and the profile settings container(s) of an rbench run's title folder, never a save.
    Returns what was copied; a container is a folder and is named with its number of files."""
    names = ["settings.ini"] + sorted(
        os.path.relpath(path, source) for path in glob.glob(os.path.join(glob.escape(source), PROFILE_SETTINGS)))
    copied = []
    for name in names:
        origin, goal = os.path.join(source, name), os.path.join(target, name)
        os.makedirs(os.path.dirname(goal), exist_ok=True)
        if os.path.isdir(origin):
            shutil.copytree(origin, goal)
            count = sum(len(files) for _root, _dirs, files in os.walk(goal))
            copied.append("%s/ (%d files)" % (name.replace("\\", "/"), count))
        else:
            shutil.copyfile(origin, goal)
            copied.append(name.replace("\\", "/"))
    return copied


def cmd_text(environment, prefix, program, arguments, log_path, exit_path, normal_rights=True):
    """fly.cmd: nothing started unless the rights are normal ones, the family's inherited variables removed, ours
    set, the program started in its own folder, its exit code written down."""
    lines = ["@echo off", "setlocal"]
    if normal_rights:
        # rbench starts runners with standard rights; one started as administrator may change driver settings.
        # rbench's own rule (winutil.is_elevated) is asked of this helper, and only its exit code 0 starts the game.
        probe = '"%s" -I "%s" rights' % (sys.executable, os.path.abspath(__file__))
        if not probe.isascii():
            raise TrialError("the path of Python or of this helper is not plain ASCII: %s" % probe)
        lines += [probe.replace("%", "%%"),
                  "if %ERRORLEVEL% EQU 0 goto rights_ok",
                  '> "%s" echo %d' % (exit_path, ELEVATED_EXIT),
                  "echo This start file was started as administrator, or its rights could not be read. "
                  "Nothing was started.",
                  "exit /b %d" % ELEVATED_EXIT,
                  ":rights_ok"]
    lines.append('if exist "{0}" del "{0}"'.format(exit_path))          # what a refused start left there
    lines.append("for %%p in ({0}) do for /f \"delims==\" %%v in ('set %%p 2^>nul') do set \"%%v=\"".format(
        " ".join((prefix + "_",) + FAMILIES)))
    for name in sorted(environment):
        value = environment[name]
        if '"' in value or "\n" in value or "\r" in value or not (name + value).isascii():
            raise TrialError("%s holds a character the start file cannot hold: %r" % (name, value))
        lines.append('set "%s=%s"' % (name, value.replace("%", "%%")))
    lines.append('cd /d "%s"' % os.path.dirname(program))
    lines.append('"%s" %s > "%s" 2>&1' % (program, " ".join(arguments).replace("%", "%%"), log_path))
    lines.append('> "%s" echo %%ERRORLEVEL%%' % exit_path)
    return "\r\n".join(lines) + "\r\n"


def prepare(run_dir, program, dll, out_dir, cache=None, out=print):
    out_dir = plain_path(out_dir, "--out")
    program = plain_path(program, "--program")
    cache = plain_path(cache, "--cache") if cache else os.path.join(out_dir, "cache")
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise TrialError("%s exists and is not empty: name a new folder" % out_dir)
    for path, what in ((program, "--program"), (dll, "--dll")):
        if not os.path.isfile(path):
            raise TrialError("%s is not a file: %s" % (what, path))
    try:
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError) as error:
        raise TrialError("%s has no readable run.json: %s" % (run_dir, error))
    runner = record.get("runner") or {}
    prefix, command, env = runner.get("prefix"), record.get("command") or [], record.get("env") or {}
    if not isinstance(prefix, str) or not prefix.isalnum():
        raise TrialError("run.json names no runner prefix")
    if len(command) < 4 or command[1] != "run" or "--execute" not in command:
        raise TrialError("run.json holds no runner command of the form <program> run <game> --execute")
    if sha256_file(program) != runner.get("exe_sha256"):
        raise TrialError("--program is not the program of that rbench run (its SHA-256 differs)")
    game = command[2]
    try:
        game.encode("ascii")
    except UnicodeEncodeError:
        raise TrialError("the game's path is not plain ASCII, which this trial's start file cannot hold: %r" % game)
    if '"' in game or not os.path.isabs(game):
        raise TrialError("run.json holds no usable path of the game: %r" % game)
    if not os.path.isfile(game):
        raise TrialError("the game file of that run is not there any more: %s" % game)
    settings = runner_settings(env, prefix)
    if not settings:
        raise TrialError("run.json holds no variable that starts with %s_" % prefix)
    title = os.path.join(run_dir, "data", TITLE_FOLDER)
    if not os.path.isfile(os.path.join(title, "settings.ini")):
        raise TrialError("the rbench run has no settings file: %s" % os.path.join(title, "settings.ini"))
    # rbench names the build's replacement shaders to the runner when the build has them; the copy has its own.
    replace = os.path.join(os.path.dirname(program), SHADER_REPLACE)
    wants_replace = (prefix + "_SHADER_REPLACE") in env
    if wants_replace and not os.path.isdir(replace):
        raise TrialError("that rbench run gave the runner its shader-replace folder, and the copied program has "
                         "none beside it: %s" % replace)
    plan = route.load_route(ROUTE_NAME)
    passes = route.plan_passes(plan, None, False)
    run_out = os.path.join(out_dir, "run")
    data = os.path.join(out_dir, "data")
    staged = os.path.join(run_out, "virage.dll")
    environment = dict(settings)
    environment.update(route.plugin_env(plan, passes, run_out, write=False, save=False))
    environment.update({
        "BENCHMARK_SCENARIO_STARTUP_TIMEOUT": str(STARTUP_TIMEOUT_S),
        "BENCHMARK_BOOT_FALLBACK": "1",
        "BENCHMARK_GAME_EXE": game,
        "VIRAGE_FLIGHT": "1",
        "RBENCH_PROXY": "1",
        "RBENCH_HOOK_DLL": staged,
        "RBENCH_PROXY_LOG": os.path.join(run_out, "proxy.log"),
        prefix + "_DATA_DIR": data,
        prefix + "_CACHE_DIR": cache,
    })
    if wants_replace:
        environment[prefix + "_SHADER_REPLACE"] = replace
    for name in NEVER_SET:
        if name in environment:
            raise TrialError("%s must never be set in this trial" % name)
    arguments = ['"%s"' % game if item == command[2] else item for item in command[1:]]
    # Everything that can refuse has refused by now: only from here on are folders made.
    text = cmd_text(environment, prefix, program, arguments, os.path.join(run_out, "runner.log"),
                    os.path.join(out_dir, "exit.txt"))

    try:
        os.makedirs(run_out)
        os.makedirs(cache, exist_ok=True)
        route.plugin_env(plan, passes, run_out, write=True, save=False)
        copied = copy_settings(title, os.path.join(data, TITLE_FOLDER))
        shutil.copyfile(dll, staged)
        with open(os.path.join(out_dir, "fly.cmd"), "w", encoding="ascii", newline="") as handle:
            handle.write(text)
        with open(os.path.join(out_dir, TRIAL_FILE), "w", encoding="utf-8") as handle:
            json.dump({"schema": SCHEMA, "prefix": prefix, "program": program,
                       "program_sha256": runner.get("exe_sha256"), "dll_sha256": sha256_file(staged), "passes": passes,
                       "settings_copied": copied, "variables": sorted(environment),
                       "route_fingerprint": route.fingerprint(plan, None, False)}, handle, indent=1)
    except BaseException:
        # <out> was absent or empty (checked above): all that is in it now was made here.
        shutil.rmtree(out_dir, ignore_errors=True)
        raise
    out("prepared %s" % out_dir)
    out("  proxy beside the program: %s" % ("yes" if os.path.isfile(
        os.path.join(os.path.dirname(program), "xinput1_4.dll")) else "NO (the flight file cannot be loaded)"))
    out("  virage.dll SHA-256: %s" % sha256_file(staged))
    out("  settings copied: %s" % ", ".join(copied))
    out("  profile settings copied: %s" % (
        "yes" if len(copied) > 1 else "NO (the game starts with a profile of its own)"))
    out("  shader-replace folder named to the runner: %s" % ("yes" if wants_replace else "no (that run named none)"))
    out("  variables set: %d (%d of the runner, the rest of the flight)" % (len(environment), len(settings)))
    out("  start it with normal rights: %s" % os.path.join(out_dir, "fly.cmd"))
    return out_dir


# ---------------------------------------------------------------- status

def _lines(path):
    """The lines of a file; None when it is not there. A file that is there and cannot be read is tried again and
    then refused with a sentence: it must never be called "not there"."""
    problem = None
    for _attempt in range(3):
        try:
            with open(path, "rb") as handle:
                return handle.read().decode("utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return None
        except OSError as error:
            problem = error
            time.sleep(0.5)
    raise TrialError("%s is there and cannot be read now (%s): run the command again" % (
        path, problem.strerror or problem))


def _trial(out_dir):
    try:
        with open(os.path.join(out_dir, TRIAL_FILE), encoding="utf-8") as handle:
            trial = json.load(handle)
    except (OSError, ValueError):
        raise TrialError("%s holds no %s: give the folder that prepare got as --out" % (out_dir, TRIAL_FILE))
    return trial if isinstance(trial, dict) else {}


def data_folder_said(log, wanted):
    """What the runner's own start-up lines say about its data folder: "own" (they name the trial's), "other"
    (one names another place) or None (not said yet). wanted: the trial's title folder. The lines are the ones
    rbench's own checks read (logcheck: the settings file, and the title's storage folder)."""
    wanted = os.path.abspath(wanted).replace("/", "\\").lower()
    said = None
    for line in log:
        line = line.strip()
        found = (logcheck.RX_SETTINGS.search(line) or logcheck.RX_SETTINGS_WRITTEN.search(line)
                 or logcheck.RX_TITLE.search(line))
        if found:
            if wanted not in found.group(1).replace("/", "\\").lower():
                return "other"
            said = "own"
    return said


def status(out_dir, out=print):
    """Print where the trial stands; returns the state word."""
    _trial(out_dir)
    run_out = os.path.join(out_dir, "run")
    proxy = _lines(os.path.join(run_out, "proxy.log"))
    if proxy is None:
        out("proxy.log: not there (the program did not load rbench's proxy, or was not started yet)")
    else:
        for line in proxy:
            if "proxy active:" in line:
                out("proxy.log: the game's process id is %s" % (line.partition("pid=")[2].split(" ")[0] or "unknown"))
            if "hook:" in line:
                out("proxy.log: %s" % line.strip()[:200])
    loaded = _lines(os.path.join(run_out, "virage-loaded.txt"))
    out("virage-loaded.txt: %s" % ("not there" if loaded is None else " ".join(loaded).strip() or "empty"))
    log = _lines(os.path.join(run_out, "runner.log"))
    ended = _lines(os.path.join(out_dir, "exit.txt"))
    code = " ".join(ended).strip() if ended is not None else None
    out("runner.log: %s" % ("not there (fly.cmd has not started the program)" if log is None
                            else "%d lines" % len(log)))
    started = log is not None or proxy is not None
    log = log or []
    own = [line.strip() for line in log if "virage:" in line]
    waiting = [line for line in own if "ready-check" in line]
    told = [line for line in own if "ready-check" not in line]
    for line in told[:20]:
        out("runner.log: %s" % line[:220])
    if waiting:
        out("runner.log: %d ready-check lines, the last: %s" % (len(waiting), waiting[-1][:200]))
    out("game changed in memory: %s" % ("yes" if any(PATCHED in line for line in told) else "not yet"))
    place = data_folder_said(log, os.path.join(out_dir, "data", TITLE_FOLDER))
    out("data folder used: %s" % {"own": "the trial's own", "other": "ANOTHER PLACE (see the runner's settings and "
                                  "title lines)", None: "not said yet"}[place])
    refused = [line for line in told if any(text in line for text in REFUSALS)]
    events = scenario.read_events(os.path.join(run_out, "scenario.jsonl"))
    marks = scenario.session_marks(events)
    done = [row["pass"] for row in scenario.pass_status(events, None) if row["complete"]]
    last = events[-1] if events else {}
    out("scenario.jsonl: %d events; passes finished: %s; last event: %s/%s" % (
        len(events), ", ".join(str(number) for number in done) or "none", last.get("event"), last.get("name")))
    if code is not None:
        out("exit.txt: %s" % ("fly.cmd was started as administrator and started nothing" if code == str(ELEVATED_EXIT)
                              else "the program ended with code %s" % code))
    if place == "other":
        state = "WRONG_DATA_FOLDER"
    elif marks["error"]:
        state = "ERROR"
        out("the flight file reported the error '%s'" % marks["error"])
    elif refused:
        state = "ERROR"
        out("the flight file's start did not work: %s" % refused[0][:200])
    elif marks["finished_qpc"] is not None:
        state = "FINISHED"
    elif code is not None:
        state = "ENDED"
    elif not started:
        state = "NOT_STARTED"
    elif events:
        state = "FLYING"
    else:
        state = "WAITING"
    out(state)
    return state


# ---------------------------------------------------------------- close

def close(out_dir, out=print, waits=CLOSE_WAITS_S):
    """Close the trial's game as rbench closes a runner (supervise.stop_runner): the close message to its main
    window, again after the first wait, and an end by force only when it still runs after the second.
    Returns "none", "closed" or "killed"."""
    from rbench import winutil            # Windows only, and only this command needs it

    program = _trial(out_dir).get("program")
    if not isinstance(program, str) or not program:
        raise TrialError("%s does not say which program the trial started" % TRIAL_FILE)
    wanted = os.path.normcase(os.path.abspath(program))

    def program_of(pid):
        image = winutil.process_image(pid)
        return None if image is None else os.path.normcase(os.path.abspath(image))

    named = [entry["pid"] for entry in winutil.list_processes()
             if entry["name"].lower() == os.path.basename(wanted).lower()]
    programs = {pid: program_of(pid) for pid in named}
    found = [pid for pid in named if programs[pid] == wanted]
    if not found:
        hidden = [pid for pid in named if programs[pid] is None and winutil.pid_alive(pid)]
        if hidden:
            raise TrialError("a process named %s runs whose program file this command is not allowed to read (ids "
                             "%s); it may be the trial's game with more rights than this command: nothing was closed"
                             % (os.path.basename(program), ", ".join(str(pid) for pid in hidden)))
        out("no process of the trial's program is running")
        return "none"
    if len(found) > 1:
        raise TrialError("%d processes run the trial's program (ids %s): nothing was closed" % (
            len(found), ", ".join(str(pid) for pid in found)))
    pid, posted = found[0], False
    for wait in waits:
        window = winutil.find_main_window(pid)
        if window is not None and winutil.post_close(window):
            posted = True
            out("close message posted to the window of process %d" % pid)
        elif window is not None:
            out("Windows did not let the close message through to the window of process %d" % pid)
        else:
            out("process %d shows no window to close" % pid)
        if winutil.wait_pid(pid, wait):
            out("closed by the close message" if posted else "the process ended by itself")
            return "closed"
    # The same test again: a process id may be given to another program once its process has ended.
    if program_of(pid) != wanted:
        out("the process ended")
        return "closed"
    accepted = winutil.terminate_pid(pid)
    if not winutil.wait_pid(pid, 10.0):
        raise TrialError("process %d could NOT be ended by force (%s): the game still runs" % (
            pid, "it did not end within 10 seconds" if accepted else "Windows refused"))
    out("stopped by force after %d seconds" % sum(waits))
    return "killed"


# ---------------------------------------------------------------- command line

def main(argv=None):
    parser = argparse.ArgumentParser(description="A trial of VIrage's virage.dll through rbench's proxy.")
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("check", help="rbench's camera check over a flight's files")
    one.add_argument("folder")
    two = commands.add_parser("prepare", help="write fly.cmd and its folders")
    two.add_argument("--run", required=True, help="a valid rbench run of this runner build, preset a")
    two.add_argument("--program", required=True, help="the runner program in a COPY of the build's host folder")
    two.add_argument("--dll", required=True, help="tools\\virage.dll of the VIrage release")
    two.add_argument("--out", required=True, help="a new, empty folder")
    two.add_argument("--cache", help="the runner's shader cache folder for the trial (default <out>\\cache)")
    three = commands.add_parser("status", help="where a started trial stands")
    three.add_argument("out")
    four = commands.add_parser("close", help="close the trial's game as rbench closes a runner")
    four.add_argument("out")
    commands.add_parser("rights", help="used by fly.cmd: exit code 0 with normal rights, 98 as administrator")
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "check":
            if not os.path.isdir(arguments.folder):
                raise TrialError("not a folder: %s" % arguments.folder)
            return 0 if check(arguments.folder) else 1
        if arguments.command == "prepare":
            prepare(arguments.run, arguments.program, arguments.dll, arguments.out, arguments.cache)
            return 0
        if arguments.command == "close":
            close(arguments.out)
            return 0
        if arguments.command == "rights":
            from rbench import winutil
            return ELEVATED_EXIT if winutil.is_elevated() else 0
        status(arguments.out)
        return 0
    except (TrialError, route.RouteError, OSError, UnicodeError) as error:
        print("virage_trial: %s" % error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
