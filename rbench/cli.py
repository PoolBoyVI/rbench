"""The command line: bench.py <command> ...

  doctor                     state of everything a run needs; changes nothing
  setup [--force]            vendor files, proxy build, hosts
  run <runner> [...]         one benchmark run
  summarize <run folder>     analyse, check and report again
  compare [<run folder> ...] side-by-side report of several runs
  list                       the runs, newest first
  stop                       emergency: end our runner and capture, clean up

Output is plain text, one line per stage, so that a person or a script can
follow it.
"""
import argparse
import json
import os
import subprocess
import sys
import time

from . import __version__, config, hosts, lock, providers, runners, runone, winutil

STOP_GRACE_S = 120.0
STOP_GRACE_FAKE_S = 20.0
# Kelvaroq's adapter ends its benchmark in steps (its stop command, Escape, close, the engine ended by force):
# up to about 140 s.
STOP_GRACE_KELVAROQ_S = 200.0
KELVAROQ_STOP_WAIT_S = 30.0
KELVAROQ_STOP_WAIT_FAKE_S = 10.0
RUNNER_ORDER = {name: index for index, name in enumerate(runners.ALL_RUNNERS)}


def build_parser():
    parser = argparse.ArgumentParser(
        prog="bench.py", description="rbench %s: which runner of the game runs best on this PC" % __version__)
    parser.add_argument("--config", metavar="FILE", help="configuration file (default: config.local.json "
                        "beside bench.py, or the file named by the environment variable RBENCH_CONFIG)")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    commands.required = True
    commands.add_parser("doctor", help="state of everything a run needs; changes nothing")
    setup = commands.add_parser("setup", help="vendor files, proxy build, hosts")
    setup.add_argument("--force", action="store_true", help="copy and build again even when present")
    run = commands.add_parser("run", help="one benchmark run")
    run.add_argument("runner", choices=runners.ALL_RUNNERS)
    run.add_argument("--preset", default="a", help="preset name (default: a)")
    run.add_argument("--zones", default="all", help="zones to fly: 1,2 or all (default: all)")
    run.add_argument("--warm", action="store_true", help="fly the zones twice, measure the second lap")
    run.add_argument("--provider", choices=runners.PROVIDERS, help="hook provider (default: shvi)")
    run.add_argument("--input", choices=runners.INPUT_METHODS, dest="input_method",
                     help="how buttons are pressed (default: keys for shvi, script for vise)")
    run.add_argument("--label", default="", help="free text stored with the run")
    run.add_argument("--settings-xml", metavar="FILE", dest="settings_xml",
                     help="an experiment: put this file into the run's data folder as the game's own "
                          "settings.xml before the start (source runners only; see docs\\first-runs.md)")
    run.add_argument("--dry-run", action="store_true",
                     help="prepare the run folder, print command and environment, start nothing")
    summarize = commands.add_parser("summarize", help="analyse, check and report a run folder again")
    summarize.add_argument("run_folder", help="a run folder, or a run id inside the work folder's runs")
    compare = commands.add_parser("compare", help="side-by-side report of several runs")
    compare.add_argument("run_folders", nargs="*", metavar="run_folder")
    compare.add_argument("--latest", action="store_true",
                         help="take the newest complete run of each runner for the preset")
    compare.add_argument("--preset", default="a", help="preset for --latest (default: a)")
    compare.add_argument("--out", metavar="FILE", help="write the comparison to this file instead of printing it")
    commands.add_parser("list", help="the runs, newest first")
    commands.add_parser("stop", help="emergency: end our runner and capture, clean up, remove the lock")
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
    """The newest complete run of each runner for a preset, in runner order."""
    chosen = {}
    for folder, record in find_runs(cfg):
        if not record or record.get("status") != "complete":
            continue
        if (record.get("preset") or {}).get("name") != preset or "dry_run" in (record.get("flags") or []):
            continue
        name = (record.get("runner") or {}).get("name")
        if name and name not in chosen:
            chosen[name] = folder
    return [chosen[name] for name in sorted(chosen, key=lambda name: RUNNER_ORDER.get(name, 99))]


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- commands

def cmd_doctor(cfg, out):
    _say(out, "rbench %s doctor" % __version__)
    _say(out, "configuration: %s" % (cfg.get("_path") or "built-in defaults (no config.local.json)"))
    if cfg.get("_unknown_keys"):
        _say(out, "[WARN] config: unknown keys are ignored: %s" % ", ".join(cfg["_unknown_keys"]))
    if cfg.get("fake"):
        _say(out, "[WARN] config: \"fake\": true: runs use the fake runner and a synthetic capture")
    checks = runone.preflight(cfg, None, None, purpose="doctor")
    for check in checks:
        _say(out, runone.format_check(check))
    if not cfg.get("fake"):
        vise = providers.vendor_paths(cfg)["vise_dir"]
        present = all(os.path.isfile(os.path.join(vise, name)) for name in providers.VISE_ROOT_FILES)
        _say(out, "[%s] vise: the fallback provider's runtime is %s in %s" % (
            "ok  " if present else "WARN", "present" if present else "not present", vise))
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
        manifest = runone.module("vendor").setup_vendor(cfg, force=force)
        count = len(manifest.get("files", [])) if isinstance(manifest, dict) else 0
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
            str((record.get("preset") or {}).get("name")), zones + (" warm" if route_block.get("warm_lap") else ""),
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


def _kelvaroq_left(info):
    """[(pid, words)] of Kelvaroq processes that still run: the run's kelvaroq-cli named in the lock (the same
    process: id and start time) and any Kelvaroq engine."""
    left = []
    pid = info.get("kelvaroq_cli_pid")
    if isinstance(pid, int) and winutil.pid_alive(pid):
        started = info.get("kelvaroq_cli_started")
        if started is None or winutil.process_start_time(pid) == started:
            left.append((pid, "kelvaroq-cli of the run"))
    try:
        engines = winutil.processes_named((runners.KELVAROQ_ENGINE_EXE,))
    except OSError:
        engines = []
    left += [(process["pid"], "Kelvaroq's engine (%s)" % process["name"]) for process in engines]
    return left


def _stop_kelvaroq(cfg, info, log, fake):
    """After the harness of a Kelvaroq run is gone (or did not finish): Kelvaroq's own stop command, a short wait,
    and the Kelvaroq processes still running, which are reported and never ended here: Kelvaroq's launcher has
    to put the player's files back when its job ends. Returns True when none is left."""
    if not _kelvaroq_left(info):
        return True
    try:
        runone.module("kelvaroq").emergency_stop(cfg, log)
    except Exception as error:
        log("WARNING Kelvaroq's stop command could not be run: %s: %s" % (type(error).__name__, error))
    end = time.perf_counter() + (KELVAROQ_STOP_WAIT_FAKE_S if fake else KELVAROQ_STOP_WAIT_S)
    while time.perf_counter() < end and _kelvaroq_left(info):
        time.sleep(0.5)
    left = _kelvaroq_left(info)
    for pid, words in left:
        log("WARNING still running: %s, process %d" % (words, pid))
    if left:
        log("WARNING Kelvaroq's benchmark may still be flying. Press Escape in the game's window (Kelvaroq's "
            "documented way to end it) and wait for Kelvaroq to close; rbench does not end Kelvaroq's processes, "
            "because its launcher puts the player's files back when the job ends")
    return not left


def cmd_stop(cfg, out):
    """Emergency stop, from a second console while a run is live or after a
    crash. A live harness is asked to stop and given time to clean up by
    itself; whatever it leaves is then ended here. A runner that was started
    from anywhere but the work folder's hosts is never touched, and neither is
    Kelvaroq: what of it still runs is named."""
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
    kelvaroq_run = info.get("runner") == runners.KELVAROQ
    if state == "live":
        pid = info.get("pid")
        log("a run is live (harness process %s, runner %s, since %s): asking it to stop" % (
            pid, info.get("runner", "?"), info.get("utc", "?")))
        with open(stop_file, "w", encoding="utf-8") as handle:
            handle.write(winutil.utc_iso() + "\n")
        grace = STOP_GRACE_FAKE_S if fake else (STOP_GRACE_KELVAROQ_S if kelvaroq_run else STOP_GRACE_S)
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
    if kelvaroq_run or info.get("kelvaroq_cli_pid"):
        clean = _stop_kelvaroq(cfg, info, log, fake) and clean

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
    try:
        os.remove(stop_file)
    except FileNotFoundError:
        pass
    except OSError:
        clean = False
    log("stop: %s" % ("nothing of ours is left" if clean else "NOT everything could be cleaned up: see above"))
    return 0 if clean else 1


def main(argv):
    """Entry point of bench.py. Returns the process exit code."""
    out = sys.stdout
    try:
        arguments = build_parser().parse_args(argv)
    except SystemExit as stop:
        return stop.code if isinstance(stop.code, int) else runone.EXIT_USAGE
    try:
        cfg = config.load_config(arguments.config)
    except config.ConfigError as error:
        _say(out, "configuration error: %s" % error)
        return runone.EXIT_USAGE
    try:
        if arguments.command == "doctor":
            return cmd_doctor(cfg, out)
        if arguments.command == "setup":
            return cmd_setup(cfg, arguments.force, out)
        if arguments.command == "run":
            return runone.run(cfg, arguments.runner, preset_name=arguments.preset, zones=arguments.zones,
                              warm=arguments.warm, provider=arguments.provider,
                              input_method=arguments.input_method, label=arguments.label,
                              dry_run=arguments.dry_run, out=out, install_handlers=True,
                              settings_xml=arguments.settings_xml)
        if arguments.command == "summarize":
            return cmd_summarize(cfg, arguments.run_folder, out)
        if arguments.command == "compare":
            return cmd_compare(cfg, arguments.run_folders, arguments.latest, arguments.preset,
                               arguments.out, out)
        if arguments.command == "list":
            return cmd_list(cfg, out)
        if arguments.command == "stop":
            return cmd_stop(cfg, out)
    except KeyboardInterrupt:
        _say(out, "interrupted")
        return runone.EXIT_CODES["aborted"]
    except Exception as error:
        # A run cleans up after itself before an exception gets here; this
        # line only replaces the traceback with words.
        _say(out, "error: %s: %s" % (type(error).__name__, error))
        return 1
    return runone.EXIT_USAGE
