# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The command line: rbench-cli <command> ... (bench.py <command> ... in a source checkout)

  doctor                     state of everything a run needs; changes nothing
  setup [--force]            hook pack and runtimes verified, proxy build, hosts of configured runners
  runners                    the runners a run may name, with profile and default build
  run <runner> [...]         one benchmark run (--build <key> for a build other than the default). It starts from
                             the benchmark save; --provider virage starts a new game without a save instead
  job <file> [--plan]        several runs as one job (a rbench-job-1 request); --plan prints the plan only
  play <runner> [...]        start a runner build normally, for a settings profile or a save ("Play once")
  summarize <run folder>     analyse, check and report again
  compare [<run folder> ...] side-by-side report of several runs
  list                       the runs, newest first
  stop                       emergency: end our runner and capture, clean up
  virage <action>            VIrage's flight file, which run --provider virage flies with: status, install
                             (download and check it), check (can Windows load it on this PC; no game is started)

--fake runs everything with the fake runner and a synthetic capture (no game, no runner). --config <file>
names a settings file or a configuration file of the old form (tests, fake mode). Output is plain text, one
line per stage, so that a person or a script can follow it.
"""
import argparse
import json
import os
import subprocess
import sys
import time

from . import __version__, config, events, hosts, jobs, lock, providers, runners, runone, streamline, weather, winutil

STOP_GRACE_S = 120.0
STOP_GRACE_FAKE_S = 20.0
RUNNER_ORDER = {name: index for index, name in enumerate(runners.ALL_RUNNERS)}
STOP_ORIGIN = "rbench-cli stop"          # LIVE-RUN.stop "origin": the stopped run's record says where it was asked
VIRAGE_ACTIONS = ("status", "install", "check")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="rbench-cli", description="rbench %s: which runner of the game runs best on this PC" % __version__)
    parser.add_argument("--config", metavar="FILE", help="settings file (default: settings.json in the data "
                        "folder, or the file named by the environment variable RBENCH_CONFIG)")
    parser.add_argument("--fake", action="store_true", help="the fake runner and a synthetic capture: no game, "
                        "no runner, nothing elevated")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    commands.required = True
    commands.add_parser("doctor", help="state of everything a run needs; changes nothing")
    setup = commands.add_parser("setup", help="hook pack and runtimes verified, proxy build, hosts")
    setup.add_argument("--force", action="store_true", help="copy and build again even when present")
    commands.add_parser("runners", help="the runners a run may name")
    job = commands.add_parser("job", help="several runs as one job, from a rbench-job-1 request file")
    job.add_argument("request_file", metavar="file", help="the job request (JSON)")
    job.add_argument("--plan", action="store_true", help="print the plan and its estimate, start nothing")
    play = commands.add_parser("play", help="start a runner build normally (Play once), for a profile or a save")
    play.add_argument("runner")
    play.add_argument("--build", help="build key (default: the runner's default build)")
    play.add_argument("--purpose", choices=runone.PLAY_PURPOSES, default="profile")
    play.add_argument("--data-dir", dest="data_dir", help="continue in this data folder of an earlier Play once")
    timed = commands.add_parser("timed", help="record a game that is already running, for a fixed time, while "
                                "you play (works with every runner; no hook, no route)")
    timed.add_argument("process", nargs="?", help="the game's program by file name, such as game.exe; without it "
                       "the programs with a window are listed")
    timed.add_argument("--scene", help="what you are going to play, for example \"Driving through the city\": "
                       "timed runs are compared by this name")
    timed.add_argument("--seconds", type=int, default=None, help="how long to record (default 60)")
    timed.add_argument("--countdown", type=int, default=None, help="seconds to go back to the game (default 10)")
    timed.add_argument("--label", default="", help="free text stored with the run")
    timed.add_argument("--lab", metavar="UPSCALER", choices=("dlss", "fsr", "xess", "game"),
                       help="you play to the PortWatch Lab's testing standard, with this upscaler (dlss, fsr, xess "
                       "or game): the run records it and is 120 s long unless --seconds says otherwise")
    look = commands.add_parser("inspect", help="what a runner's program is and whether rbench can fly it "
                               "(read from its bytes; the program is not started)")
    look.add_argument("program", help="the runner's .exe")
    run = commands.add_parser("run", help="one benchmark run")
    run.add_argument("runner", help="runner id (see: runners)")
    run.add_argument("--build", help="build key (default: the runner's default build)")
    run.add_argument("--preset", default="a", help="preset name (default: a)")
    run.add_argument("--zones", default="all", help="zones to fly: 1,2 or all (default: all)")
    run.add_argument("--warm", action="store_true", help="fly the zones twice, measure the second lap")
    # The words name every provider and each one's own input: a test keeps them in step with the providers' table.
    run.add_argument("--provider", choices=runners.PROVIDERS,
                     help="how the flight gets into the game. shvi (the default) and vise fly from the benchmark "
                          "save. virage starts a new game without a save, with VIrage's flight file: download "
                          "that file first (rbench-cli virage install)")
    run.add_argument("--input", choices=runners.INPUT_METHODS, dest="input_method",
                     help="how buttons are pressed (default: keys for shvi, script for vise, none for virage, "
                          "which presses nothing)")
    run.add_argument("--streamline", choices=streamline.CHOICES, default="runner",
                     help="NVIDIA's Streamline layer: as the runner does by itself (default), or at every start in a "
                          "runner that has a switch for it")
    run.add_argument("--weather", choices=weather.CHOICES, default=None,
                     help="fly in this weather (default: the route's own, sunny); such runs are ranked only with runs "
                          "in the same weather")
    run.add_argument("--screenshots", action="store_true",
                     help="take three pictures of every zone in the warm lap (needs --warm)")
    run.add_argument("--label", default="", help="free text stored with the run")
    run.add_argument("--settings-xml", metavar="FILE", dest="settings_xml",
                     help="an experiment: put this file into the run's data folder as the game's own "
                          "settings.xml before the start")
    run.add_argument("--dry-run", action="store_true",
                     help="prepare the run folder, print command and environment, start nothing")
    summarize = commands.add_parser("summarize", help="analyse, check and report a run folder again")
    summarize.add_argument("run_folder", help="a run folder, or a run id inside the work folder's runs")
    compare = commands.add_parser("compare", help="side-by-side report of several runs")
    compare.add_argument("run_folders", nargs="*", metavar="run_folder")
    compare.add_argument("--latest", action="store_true",
                         help="take the newest complete run of each runner for the preset (runs that started a new "
                              "game only when none flew from the save)")
    compare.add_argument("--preset", default="a", help="preset for --latest (default: a)")
    compare.add_argument("--out", metavar="FILE", help="write the comparison to this file instead of printing it")
    commands.add_parser("list", help="the runs, newest first")
    commands.add_parser("stop", help="emergency: end our runner and capture, clean up, remove the lock")
    flight = commands.add_parser("virage", help="VIrage's flight file, downloaded on request: run --provider virage "
                                 "flies with it")
    flight.add_argument("action", choices=VIRAGE_ACTIONS,
                        help="status: is it downloaded and unchanged; install: download it and check it against "
                             "its pin; check: let Windows load it once in a test program (no game is started)")
    return parser


def _say(out, text=""):
    out.write(text + "\n")
    out.flush()


# ---------------------------------------------------------------- runs on disk

def resolve_run_dir(cfg, text):
    """A run folder from a path or from a run id; None when there is none."""
    for candidate in (text, os.path.join(config.runs_dir(cfg), text)):
        if os.path.isfile(os.path.join(candidate, "run.json")):
            return os.path.abspath(candidate)
    return None


def find_runs(cfg):
    """[(run folder, record or None)], newest first."""
    root = config.runs_dir(cfg)
    found = []
    if not os.path.isdir(root):
        return found
    for name in os.listdir(root):
        folder = os.path.join(root, name)
        if not os.path.isdir(folder):
            continue
        try:
            record = runone.read_run(folder)
            if not isinstance(record, dict):
                record = None
        except (OSError, ValueError):
            record = None
        found.append((folder, record))
    found.sort(key=lambda item: ((item[1] or {}).get("created_utc") or "", os.path.basename(item[0])),
               reverse=True)
    return found


def latest_complete(cfg, preset):
    """The newest complete run of each runner for a preset, in runner order. A run that started a new game is never
    ranked with flights from a save, so such runs are taken only when no complete run of the preset flew from a
    save (as report.latest_repeats does for the window)."""
    found = []
    for folder, record in find_runs(cfg):
        if not record or record.get("status") != "complete":
            continue
        if (record.get("preset") or {}).get("name") != preset or "dry_run" in (record.get("flags") or []):
            continue
        name = (record.get("runner") or {}).get("name")
        if name:
            found.append((name, folder, runners.start_of_run(record)))
    from_a_save = [item for item in found if item[2] != runners.START_NEW_GAME]
    chosen = {}
    for name, folder, _start in from_a_save or found:
        chosen.setdefault(name, folder)
    return [chosen[name] for name in sorted(chosen, key=lambda name: (RUNNER_ORDER.get(name, 99), name))]


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- commands

def cmd_doctor(cfg, out):
    _say(out, "rbench %s doctor" % __version__)
    _say(out, "configuration: %s" % (cfg.get("_path") or "built-in defaults (no settings file yet)"))
    _say(out, "data folder: %s" % cfg["work_dir"])
    if cfg.get("_unknown_keys"):
        _say(out, "[WARN] config: unknown keys are ignored: %s" % ", ".join(cfg["_unknown_keys"]))
    if cfg.get("fake"):
        _say(out, "[WARN] config: \"fake\": true: runs use the fake runner and a synthetic capture")
    checks = runone.preflight(cfg, None, None, purpose="doctor")
    for check in checks:
        _say(out, runone.format_check(check))
    if not cfg.get("fake"):
        # VISE is installed only on request (vendor.install_vise, WP-B); its status checks every kept file.
        try:
            vise = runone.module("vendor").vise_status(cfg) or {}
        except Exception as error:                      # another owner's code: report, never crash
            vise = {"verified": False, "dir": providers.vendor_paths(cfg)["vise_dir"],
                    "problems": ["its status cannot be read: %s: %s" % (type(error).__name__, error)]}
        _say(out, "[%s] vise: the fallback provider's runtime %s" % (
            "ok  " if vise.get("verified") else "WARN",
            "is verified in %s" % vise.get("dir") if vise.get("verified")
            else "is not ready: %s" % "; ".join(vise.get("problems") or ["not verified (%s)" % vise.get("dir")])))
        _say(out, _virage_line(cfg))
    machine = winutil.machine_state(2.0)
    _say(out, "machine: %s, driver %s, display %s, %s, power plan %s" % (
        machine["gpu"], machine["driver"], machine["display"],
        "ON BATTERY" if machine["on_battery"] else "on mains", machine["power_plan"]))
    _say(out, "[%s] quiet: CPU load %s %%, graphics card %s %% (quiet means at most %g %% and %g %%)" % (
        "ok  " if machine["quiet"] else "WARN", machine["cpu_load_percent"],
        machine["gpu_utilization_percent"], winutil.QUIET_CPU_PERCENT, winutil.QUIET_GPU_PERCENT))
    failed = runone.refusals(checks)
    _say(out, "result: %s" % ("a run would be refused: %d check(s) failed" % len(failed) if failed
                              else "ready for a run"))
    return runone.EXIT_REFUSED if failed else 0


def _virage_line(cfg):
    """The doctor's line about VIrage's flight file. It is downloaded only on request, and only a run asked for with
    --provider virage flies with it, so a file that was never downloaded is a note; one that is there and no longer
    the pinned file is a warning. Neither changes the doctor's result, which is about a run from the benchmark
    save."""
    try:
        found = runone.module("virage").status(cfg) or {}
    except Exception as error:                          # another owner's code: report, never crash
        found = {"installed": True, "problems": ["its status cannot be read: %s: %s" % (type(error).__name__, error)]}
    problems = "; ".join(found.get("problems") or ["not verified"])
    if found.get("verified"):
        return "[ok  ] virage: VIrage's flight file %s is verified in %s" % (found.get("version"), found.get("dir"))
    if not found.get("installed"):
        return "[note] virage: %s; only a run with --provider virage needs it" % problems
    return "[WARN] virage: VIrage's flight file is not ready: %s" % problems


def cmd_virage(cfg, action, out):
    """VIrage's flight file from the command line: its state, its download, and the load check."""
    from . import virage
    if action == "status":
        found = virage.status(cfg)
        if not found["verified"]:
            _say(out, "; ".join(found["problems"]))
            return 1
        _say(out, "VIrage %s is downloaded and verified: %s" % (found["version"], found["dir"]))
        _say(out, "licence: %s" % found["licence"])
        return 0
    held = lock.busy(cfg["work_dir"])
    if held is not None:
        # A download or a second program beside a measurement would change what is measured. Only a run that is
        # live now is refused: one that starts while the download or the check runs is not held back.
        _say(out, "refused: a %s is live (process %s); do this when it has ended" % (
            held["what"], held["info"].get("pid", "?")))
        return runone.EXIT_REFUSED
    if action == "install":
        if cfg.get("fake"):
            _say(out, "nothing is downloaded with \"fake\": true")
            return 0
        try:
            found = virage.status(cfg)
            if found["verified"]:
                _say(out, "VIrage %s is already downloaded and verified: %s" % (found["version"], found["dir"]))
                return 0
            pinned = virage.pin()
            _say(out, "downloading VIrage %s (%d bytes): %s" % (pinned["version"], pinned["bytes"], pinned["url"]))
            _say(out, "licence: %s" % pinned.get("licence"))
            found = virage.install(cfg)
        except virage.VirageError as error:
            _say(out, "FAILED: %s" % error)
            return 1
        _say(out, "VIrage %s is downloaded and verified: %s" % (found["version"], found["dir"]))
        _say(out, "kept: %s" % ", ".join(sorted(found["files"])))
        return 0
    if not cfg.get("fake"):
        _say(out, "checking VIrage's flight file: this takes about %d seconds" % (virage.CHECK_WAIT_S + 2))
    result = virage.check_loads(cfg)
    if not result.get("simulated"):         # practice mode checked nothing: it gets no line that says what was found
        word = {True: "yes", False: "no"}
        _say(out, "the pinned file: %s; still there after the wait: %s; loaded by Windows in a test program: %s" % (
            word[result["verified"]], word[result["still_there"]], word[result["loaded"]]))
    _say(out, result["text"])
    return 0 if result["ok"] else 1


def cmd_setup(cfg, force, out):
    log = runone.Progress(out)
    if cfg.get("fake"):
        log("nothing to set up with \"fake\": true")
        return 0
    state, info = lock.lock_state(lock.lock_path(cfg["work_dir"]))
    if state == "live":
        log("refused: a run is live (process %s); setup changes the hosts a run uses" % info.get("pid", "?"))
        return runone.EXIT_REFUSED
    building = winutil.processes_named(runners.BUILD_PROCESSES)
    if building:
        # Hashing or copying a runner's exe holds it open: a build that finishes then cannot replace it.
        log("refused: a build is running (%s); setup reads the runners' exe files, which can make the build "
            "fail. Run setup when the build is done." % ", ".join(
                "%s process %d" % (process["name"], process["pid"]) for process in building))
        return runone.EXIT_REFUSED
    busy = _our_runner_processes(cfg, {})
    if busy:
        log("refused: a runner is running from the hosts folder (process %s)" % ", ".join(
            str(pid) for pid, _ in busy))
        return runone.EXIT_REFUSED
    failed = False

    try:
        vendor = runone.module("vendor")
        if hasattr(vendor, "verify_hook_pack"):
            # The app's way: the hook pack ships with rbench and is only verified here.
            result = vendor.verify_hook_pack(cfg) or {}
            problems = [str(text) for text in result.get("problems") or []]
            if problems:
                failed = True
                log("FAILED hook pack: %s" % "; ".join(problems))
            else:
                log("hook pack %s verified (%d files)" % (result.get("version", "?"), len(result.get("files") or {})))
            manifest = {}
        else:
            manifest = vendor.setup_vendor(cfg, force=force)
        count = len(manifest.get("files", [])) if isinstance(manifest, dict) else 0
        if manifest:
            log("vendor files ready%s" % (" (%d files in the manifest)" % count if count else ""))
        profile = manifest.get("profile") if isinstance(manifest, dict) else None
        if isinstance(manifest, dict) and manifest.get("profile_problem"):
            failed = not profile
            log("%s settings profile container: %s" % ("FAILED" if failed else "WARNING",
                                                       manifest["profile_problem"]))
        elif isinstance(profile, dict):
            log("settings profile container %s: %s (%s)" % (
                manifest.get("profile_action") or "ready", profile.get("container") or "?",
                profile.get("source") or "?"))
    except Exception as error:
        failed = True
        log("FAILED vendor files: %s: %s" % (type(error).__name__, error))

    runtimes = runone.optional_module("runtimes")
    if runtimes is not None and hasattr(runtimes, "verify_runtimes"):
        try:
            verified = runtimes.verify_runtimes(cfg) or {}
            bad = [name for name, item in verified.items()
                   if isinstance(item, dict) and item.get("needed", True) and not item.get("verified")]
            if bad:
                failed = True
                log("FAILED runtimes not installed or not verified: %s (the app downloads them on a yes)"
                    % ", ".join(sorted(bad)))
            else:
                log("runtimes verified: %s" % (", ".join(sorted(verified)) or "none needed"))
        except Exception as error:
            failed = True
            log("FAILED runtimes: %s: %s" % (type(error).__name__, error))

    proxy = providers.proxy_build_path()
    script = os.path.join(config.repo_dir(), "proxy", "build.cmd")
    if os.path.isfile(proxy) and not force:
        log("proxy present: %s" % proxy)
    elif not os.path.isfile(script):
        failed = True
        log("FAILED proxy: %s is missing and there is no %s to build it" % (proxy, script))
    else:
        log("building the proxy: %s" % script)
        try:
            done = subprocess.run(["cmd.exe", "/d", "/c", script], cwd=os.path.dirname(script),
                                  capture_output=True, timeout=900, stdin=subprocess.DEVNULL,
                                  creationflags=winutil.CREATE_NO_WINDOW)
            output = (done.stdout + done.stderr).decode("utf-8", "replace").strip().splitlines()
            if done.returncode != 0 or not os.path.isfile(proxy):
                failed = True
                log("FAILED proxy build (exit code %d)" % done.returncode)
                for line in output[-15:]:
                    log("    " + line)
            else:
                log("proxy built: %s (sha256 %s)" % (proxy, hosts.sha256_file(proxy)))
        except (OSError, subprocess.SubprocessError) as error:
            failed = True
            log("FAILED proxy build: %s: %s" % (type(error).__name__, error))

    for name in runners.SOURCE_RUNNERS:
        if name not in cfg.get("runners", {}):
            log("host %s: skipped, runners.%s is not configured" % (name, name))
            continue
        try:
            record = hosts.sync_host(cfg, name, "shvi", force=force)
            log("host %s: %s, %s, %s, exe sha256 %s" % (
                name, "copied" if record["copied_now"] else "current", record["host_dir"],
                record.get("version") or "version unknown", record["exe_sha256"][:16]))
        except Exception as error:
            failed = True
            log("FAILED host %s: %s: %s" % (name, type(error).__name__, error))
    log("setup %s" % ("FAILED in part: see above" if failed else "done"))
    return 1 if failed else 0


def cmd_summarize(cfg, text, out):
    log = runone.Progress(out)
    run_dir = resolve_run_dir(cfg, text)
    if run_dir is None:
        log("wrong arguments: %r is not a run folder (no run.json)" % text)
        return runone.EXIT_USAGE
    flags = runone.summarize(run_dir, log)
    figures = runone.result_line(run_dir)
    if figures:
        log(figures)
    log("folder: %s" % run_dir)
    return 1 if flags else 0


def cmd_compare(cfg, folders, latest, preset, target, out):
    log = runone.Progress(out)
    run_dirs = []
    for text in folders:
        run_dir = resolve_run_dir(cfg, text)
        if run_dir is None:
            log("wrong arguments: %r is not a run folder (no run.json)" % text)
            return runone.EXIT_USAGE
        run_dirs.append(run_dir)
    if latest:
        newest = [folder for folder in latest_complete(cfg, preset) if folder not in run_dirs]
        if not newest and not run_dirs:
            log("no complete run for preset %s in %s" % (preset, config.runs_dir(cfg)))
            return 1
        run_dirs += newest
    if not run_dirs:
        log("wrong arguments: name run folders or use --latest")
        return runone.EXIT_USAGE
    try:
        text = runone.module("report").compare(run_dirs)
    except runone.MissingModule as error:
        log("no comparison: %s" % error)
        return 1
    if target:
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text if text.endswith("\n") else text + "\n")
        log("comparison of %d run(s) written to %s" % (len(run_dirs), target))
    else:
        _say(out, text.rstrip("\n"))
    return 0


def cmd_list(cfg, out):
    runs = find_runs(cfg)
    if not runs:
        _say(out, "no runs in %s" % config.runs_dir(cfg))
        return 0
    rows = [("run", "status", "runner", "preset", "zones", "fps", "verdict", "flags", "label")]
    for folder, record in runs:
        name = os.path.basename(folder)
        if record is None:
            rows.append((name, "(no run.json)", "", "", "", "", "", "", ""))
            continue
        route_block = record.get("route") or {}
        results = _read_json(os.path.join(folder, "results.json")) or {}
        verdict = runone.run_verdict(folder) if os.path.isfile(os.path.join(folder, "results.json")) else None
        fps = results.get("fps_mean_of_zones")
        zones = ",".join(str(zone) for zone in route_block.get("zones") or [])
        rows.append((
            name, str(record.get("status")), str((record.get("runner") or {}).get("name")),
            str((record.get("preset") or {}).get("name")),
            zones + (" %s" % route_block["weather"] if route_block.get("weather") else "")
            + (" warm" if route_block.get("warm_lap") else ""),
            "%.2f" % fps if isinstance(fps, (int, float)) else "-", str(verdict or "-"),
            ",".join(record.get("flags") or []) or "-", str(record.get("label") or "")))
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    for row in rows:
        _say(out, "  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip())
    return 0


def _our_runner_processes(cfg, info):
    """[(pid, reason)] of processes that are ours to end: every process whose
    exe lies under the work folder's hosts, and the runner the lock names when
    it is still the same process (same id and same creation time)."""
    ours = {}
    root = config.hosts_dir(cfg)
    try:
        processes = winutil.list_processes()
    except OSError:
        processes = []
    for process in processes:
        if process["pid"] in (0, 4, os.getpid()):
            continue
        image = winutil.process_image(process["pid"])
        if image and winutil.path_is_under(image, root):
            ours[process["pid"]] = image
    pid = info.get("runner_pid")
    if isinstance(pid, int) and pid not in ours and winutil.pid_alive(pid):
        if info.get("runner_started") is not None and winutil.process_start_time(pid) == info["runner_started"]:
            ours[pid] = "the runner named in the lock"
    return sorted(ours.items())


def _end_process(pid, log, wait_s):
    hwnd = winutil.find_main_window(pid)
    if hwnd is not None and winutil.post_close(hwnd):
        log("close message posted to process %d" % pid)
        if winutil.wait_pid(pid, wait_s):
            log("process %d ended" % pid)
            return True
    winutil.terminate_pid(pid)
    ended = winutil.wait_pid(pid, 5.0)
    log("process %d %s" % (pid, "ended by force" if ended else "could NOT be ended"))
    return ended


def cmd_stop(cfg, out):
    """Emergency stop, from a second console while a run is live or after a
    crash. A live harness is asked to stop and given time to clean up by
    itself; whatever it leaves is then ended here. A runner that was started
    from anywhere but the work folder's hosts is never touched."""
    log = runone.Progress(out)
    work = cfg["work_dir"]
    fake = bool(cfg.get("fake"))
    lock_file, stop_file = lock.lock_path(work), lock.stop_path(work)
    state, info = lock.lock_state(lock_file)
    info = info or {}
    clean = True
    elevated = fake or winutil.is_elevated()
    if not elevated:
        log("WARNING this console is not elevated: the frame capture's trace session can be neither seen nor "
            "stopped from here. Run bench.py stop again from an elevated console.")
    job_state, job_info = lock.lock_state(lock.job_lock_path(work))
    job_info = job_info or {}
    if job_state == "live":
        log("a job is live (process %s, job %s): asking it to stop; the runs it has not started are skipped" % (
            job_info.get("pid", "?"), job_info.get("job", "?")))
        lock.write_stop(work, by="user", origin=STOP_ORIGIN)
    if state == "live":
        pid = info.get("pid")
        log("a run is live (harness process %s, runner %s, since %s): asking it to stop" % (
            pid, info.get("runner", "?"), info.get("utc", "?")))
        lock.write_stop(work, by="user", origin=STOP_ORIGIN)
        grace = STOP_GRACE_FAKE_S if fake else STOP_GRACE_S
        end = time.perf_counter() + grace
        said = time.perf_counter()
        while time.perf_counter() < end and os.path.exists(lock_file) and lock.owner_alive(info):
            if time.perf_counter() - said >= 10:
                said = time.perf_counter()
                log("waiting for the harness to close the runner and clean up")
            time.sleep(0.2)
        if not os.path.exists(lock_file):
            log("the harness stopped the run and cleaned up")
        elif lock.owner_alive(info) and isinstance(pid, int):
            log("the harness did not finish in time: ending process %d" % pid)
            winutil.terminate_pid(pid)
            winutil.wait_pid(pid, 5.0)
    elif state == "stale":
        log("the lock's process %s is gone: cleaning up after it" % info.get("pid", "unknown"))
    else:
        log("no %s: looking for leftovers" % lock.LOCK_NAME)

    # The harness may have written the runner's process id into the lock since it was first read.
    info = (lock.read_lock(lock_file) or info) if os.path.exists(lock_file) else info
    for pid, reason in _our_runner_processes(cfg, info):
        log("ending our runner: process %d (%s)" % (pid, reason))
        clean = _end_process(pid, log, 3.0 if fake else 20.0) and clean

    if not fake and not elevated:
        clean = False
        log("WARNING the capture session was not looked after (this console is not elevated)")
    elif not fake:
        try:
            presentmon = runone.module("presentmon")
            capture = presentmon.Capture(
                cfg["presentmon_exe"], cfg["presentmon_sha256"], info.get("run_dir") or work, "unused.exe")
            capture.abort()
            left = presentmon.leftovers(cfg["presentmon_exe"])
            if left["session"] or left["process_ids"]:
                clean = False
                log("WARNING the capture is still there: session %s, PresentMon process(es) %s" % (
                    {True: "present", None: "not known"}.get(left["session"], "gone"),
                    ", ".join(str(pid) for pid in left["process_ids"]) or "none"))
            else:
                log("capture session stopped, if there was one")
        except Exception as error:
            clean = False
            log("WARNING the capture session could not be looked after: %s: %s" % (type(error).__name__, error))

    for problem in providers.unstage_leftovers(cfg):
        clean = False
        log("WARNING " + problem)

    run_dir = info.get("run_dir")
    if os.path.exists(lock_file) and not lock.owner_alive(info):
        try:
            if runone.mark_abandoned(run_dir, "stopped", "ended by bench.py stop after the harness was gone",
                                     "stopped_by_command"):
                log("run.json of %s marked aborted" % os.path.basename(run_dir))
        except (OSError, ValueError) as error:
            log("WARNING run.json could not be updated: %s" % error)
        try:
            os.remove(lock_file)
            log("lock removed")
        except OSError as error:
            clean = False
            log("WARNING the lock could not be removed: %s" % error)
    elif os.path.exists(lock_file):
        clean = False
        log("WARNING the lock is still held by a live process")
    if job_state == "live":
        # The job reads the stop request between its runs and removes it when it ends.
        end = time.perf_counter() + (STOP_GRACE_FAKE_S if fake else STOP_GRACE_S)
        job_file = lock.job_lock_path(work)
        while time.perf_counter() < end and os.path.exists(job_file) and lock.owner_alive(job_info):
            time.sleep(0.2)
        if os.path.exists(job_file) and lock.owner_alive(job_info):
            clean = False
            log("WARNING the job (process %s) has not ended yet" % job_info.get("pid", "?"))
        else:
            log("the job stopped")
    try:
        os.remove(stop_file)
    except FileNotFoundError:
        pass
    except OSError:
        clean = False
    log("stop: %s" % ("nothing of ours is left" if clean else "NOT everything could be cleaned up: see above"))
    return 0 if clean else 1


def cmd_runners(cfg, out):
    """The runners a run may name: id, display name, profile, prefix and default build."""
    rows = [("runner", "name", "profile", "prefix", "build", "kind")]
    for identifier in runners.runner_ids(cfg):
        try:
            definition = runners.resolve(cfg, identifier)
        except KeyError as error:
            rows.append((identifier, "-", "-", "-", str(error), "-"))
            continue
        rows.append((definition.name, definition.display_name,
                     definition.profile.name + (" (generic)" if definition.profile.generic else ""),
                     definition.prefix or "-", runners.build_label(definition), definition.kind))
    widths = [max(len(str(row[column])) for row in rows) for column in range(len(rows[0]))]
    for row in rows:
        _say(out, "  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip())
    return 0


class _LineEvents:
    """Prints the job's own events (the runs print their lines themselves)."""

    def __init__(self, out):
        self.out = out

    def __call__(self, event):
        kind, data = event["type"], event["data"]
        if kind == "job_started":
            _say(self.out, "job %s: %d run(s), estimate %s" % (event["job"], len(data["runs"]),
                                                               _duration(data["estimate_s"])))
        elif kind == "job_finished":
            _say(self.out, "job %s: %s; runs: %s%s" % (event["job"], data["status"], ", ".join(data["runs"]) or "none",
                                                    "; %d run(s) skipped" % data["skipped"] if data.get("skipped")
                                                    else ""))
        elif kind == "error" and event.get("run") is None:
            _say(self.out, "job: %s: %s" % (data.get("code"), data.get("message")))


def _duration(seconds):
    seconds = int(round(seconds or 0))
    return "%d h %02d min" % (seconds // 3600, seconds % 3600 // 60) if seconds >= 3600 else \
        "%d min %02d s" % (seconds // 60, seconds % 60)


def cmd_job(cfg, request_file, plan_only, out):
    try:
        with open(request_file, "r", encoding="utf-8-sig") as handle:
            request = json.load(handle)
    except (OSError, ValueError) as error:
        _say(out, "wrong arguments: the job request %s cannot be read: %s" % (request_file, error))
        return runone.EXIT_USAGE
    try:
        # As jobs.run_job_blocking, which plans again: the runner of a job that ended just now may still be closing.
        waits = not plan_only and lock.busy(cfg["work_dir"]) is None
        checked = jobs.plan(cfg, request, closing_s=runone.CLOSING_WAIT_S if waits else 0.0)
    except jobs.UsageError as error:
        _say(out, "wrong arguments: %s" % error)
        return runone.EXIT_USAGE
    sky = checked["runs"][0]["weather"]
    _say(out, "plan: preset %s, zones %s%s%s, %d run(s), order %s, estimate %s" % (
        checked["preset"], checked["request"]["zones"], ", weather %s" % sky if sky else "",
        ", warm lap%s" % (" with screenshots" if checked["request"].get("screenshots") else "")
        if checked["request"]["warm"] else "",
        len(checked["runs"]), checked["request"]["order"], _duration(checked["estimate_s"])))
    for item in checked["runs"]:
        _say(out, "  %2d. %s (%s), repeat %d, about %s%s" % (
            item["index"], item["runner"], item["build_label"], item["repeat"], _duration(item["estimate_s"]),
            ", first start of this build" if item["first_start"] else ""))
    for item in checked["differences"]:
        _say(out, "note: %s. %s" % (item["text"], item["detail"]))
    for text in checked["problems"]:
        _say(out, "preflight [FAIL] %s" % text)
    if plan_only:
        return 0 if checked["ok"] else runone.EXIT_REFUSED
    if not checked["ok"]:
        _say(out, "refused at preflight: nothing was started")
        return runone.EXIT_REFUSED
    emitter = events.Emitter()
    queue = emitter.subscribe()
    printer = _LineEvents(out)

    def drain():
        while True:
            event = queue.get()
            if event is None:
                return
            printer(event)

    import threading
    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    try:
        code = jobs.run_job_blocking(cfg, request, emitter, out=out)
    finally:
        queue.put(None)
        thread.join(5)
        emitter.unsubscribe(queue)
    return code


def cmd_play(cfg, runner, build, purpose, data_dir, out):
    try:
        result = runone.play_once(cfg, runner, build, purpose=purpose, data_dir=data_dir, out=out)
    except runone.PlayRefused as error:
        _say(out, "refused: %s" % error)
        return runone.EXIT_REFUSED
    _say(out, "play once ended after %.0f s (exit code %s); data folder: %s" % (
        result["seconds"], result["exit_code"], result["data_dir"]))
    return 0


def cmd_inspect(program, out):
    import json
    from . import inspect_exe
    if not os.path.isfile(program):
        _say(out, "no such file: %s" % program)
        return runone.EXIT_USAGE
    try:
        found = inspect_exe.inspect(program)
    except (OSError, ValueError) as error:
        _say(out, "not a program rbench can read: %s" % error)
        return 1
    _say(out, json.dumps(found, indent=1, sort_keys=True, default=str))
    _say(out, "rbench can fly this runner (profile %s)" % found.get("profile") if found.get("ok")
         else "rbench cannot fly this program: %s (a timed run records any program)" % found.get("reason"))
    return 0 if found.get("ok") else 1


def cmd_timed(cfg, process, scene, seconds, countdown, label, out, lab_upscaler=None):
    from . import timed
    if not process:
        found = timed.targets(cfg)
        if not found:
            _say(out, "no program with a window is running: start the game first")
            return runone.EXIT_REFUSED
        _say(out, "programs with a window (name one after the command: timed <program> --scene \"...\"):")
        for item in found:
            _say(out, "  %-40s process %d%s" % (item["exe"], item["pid"], "  (in front)" if item["front"] else ""))
        return 0
    try:
        from . import lab
        result = timed.run(cfg, process=process, scene=scene, label=label, seconds=seconds, countdown=countdown,
                           out=out, standard=lab.NAME if lab_upscaler else None, upscaler=lab_upscaler)
    except timed.TimedRefused as error:
        _say(out, "refused: %s" % error)
        return runone.EXIT_USAGE if error.code == "invalid" else runone.EXIT_REFUSED
    return result["exit_code"]


def main(argv):
    """Entry point of rbench-cli and bench.py. Returns the process exit code."""
    out = sys.stdout
    if hasattr(out, "reconfigure"):
        out.reconfigure(errors="replace")       # a letter of a path that a file's or a pipe's code page has not
    try:
        arguments = build_parser().parse_args(argv)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else runone.EXIT_USAGE
    try:
        cfg = config.load_config(arguments.config)
    except config.ConfigError as error:
        _say(out, "configuration error: %s" % error)
        return runone.EXIT_USAGE
    if arguments.fake:
        cfg["fake"] = True
    if arguments.command in ("setup", "job", "play", "run", "timed"):
        try:
            config.ensure_data_root(cfg)
        except OSError as error:
            _say(out, "the data folder cannot be made: %s" % error)
            return runone.EXIT_REFUSED
    try:
        if arguments.command == "doctor":
            return cmd_doctor(cfg, out)
        if arguments.command == "setup":
            return cmd_setup(cfg, arguments.force, out)
        if arguments.command == "runners":
            return cmd_runners(cfg, out)
        if arguments.command == "job":
            return cmd_job(cfg, arguments.request_file, arguments.plan, out)
        if arguments.command == "play":
            return cmd_play(cfg, arguments.runner, arguments.build, arguments.purpose, arguments.data_dir, out)
        if arguments.command == "run":
            return runone.run(cfg, arguments.runner, preset_name=arguments.preset, zones=arguments.zones,
                              warm=arguments.warm, provider=arguments.provider,
                              input_method=arguments.input_method, label=arguments.label,
                              dry_run=arguments.dry_run, out=out, install_handlers=True,
                              settings_xml=arguments.settings_xml, build=arguments.build,
                              streamline=arguments.streamline, flight_weather=arguments.weather,
                              screenshots=arguments.screenshots)
        if arguments.command == "inspect":
            return cmd_inspect(arguments.program, out)
        if arguments.command == "timed":
            return cmd_timed(cfg, arguments.process, arguments.scene, arguments.seconds, arguments.countdown,
                             arguments.label, out, arguments.lab)
        if arguments.command == "summarize":
            return cmd_summarize(cfg, arguments.run_folder, out)
        if arguments.command == "compare":
            return cmd_compare(cfg, arguments.run_folders, arguments.latest, arguments.preset,
                               arguments.out, out)
        if arguments.command == "list":
            return cmd_list(cfg, out)
        if arguments.command == "stop":
            return cmd_stop(cfg, out)
        if arguments.command == "virage":
            return cmd_virage(cfg, arguments.action, out)
    except KeyboardInterrupt:
        _say(out, "interrupted")
        return runone.EXIT_CODES["aborted"]
    except Exception as error:
        # A run cleans up after itself before an exception gets here; this
        # line only replaces the traceback with words.
        _say(out, "error: %s: %s" % (type(error).__name__, error))
        return 1
    return runone.EXIT_USAGE
