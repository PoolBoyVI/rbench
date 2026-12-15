"""One benchmark run, from preflight to clean-up.

The run of a source runner: preflight, lock, prepare the run folder and the
environment, start the frame capture, start the runner, supervise the flight,
close the runner, stop the capture, analyse, clean up. Kelvaroq gets the same
frame around a different middle (its own adapter flies the route).

Whatever happens after the lock was taken, clean-up runs: the runner we
started is gone, the capture is stopped, what the provider put beside the
host exe is removed, the lock is removed, and run.json says what happened.

The other owners' modules (presets, settings_ini, presentmon, analyse,
checks_api, report, vendor, kelvaroq) are imported late and by name, so that
this module loads without them and a missing one is reported in words.
"""
import importlib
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

from . import (__version__, config, datadir, display, fileio, hosts, inputs, lock, providers, route, runners,
               supervise, winutil)

RUN_SCHEMA = "rbench-run-1"
EXIT_CODES = {"complete": 0, "failed": 1, "incomplete": 3, "aborted": 5}
EXIT_USAGE = 2
EXIT_REFUSED = 4
FINAL_STATES = ("complete", "incomplete", "failed", "aborted")
TIMELINE_KEYS = ("capture_started", "runner_started", "hook_ready", "first_event", "finished", "runner_exited")
OTHER_MODULES = {
    "presets": "checks", "settings_ini": "checks", "checks_api": "checks",
    "presentmon": "measure", "analyse": "measure", "report": "measure",
    "vendor": "kelvaroq", "kelvaroq": "kelvaroq",
}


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


# ---------------------------------------------------------------- progress output

class Progress:
    """One plain line per stage: "[  95.2] text", seconds since the start of the
    command. Once a run folder exists the lines also go to its harness.log."""

    def __init__(self, stream=None):
        self.stream = stream if stream is not None else sys.stdout
        self.started = time.perf_counter()
        self.file = None

    def attach(self, path):
        self.file = open(path, "a", encoding="utf-8", newline="\n")

    def detach(self):
        if self.file is not None:
            self.file.close()
            self.file = None

    def __call__(self, text):
        line = "[%7.1f] %s" % (time.perf_counter() - self.started, text)
        try:
            self.stream.write(line + "\n")
            self.stream.flush()
        except (OSError, ValueError):
            pass
        if self.file is not None:
            try:
                self.file.write(line + "\n")
                self.file.flush()
            except (OSError, ValueError):
                pass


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

def build_env(base_env, runner, run_dir, cache_dir, host_dir, preset_env, plugin_env, provider_env,
              extra_env=None):
    """The environment of the runner process (specification 5.1).

    Returns (full environment, the variables the harness set). Inherited
    variables of any runner, of Kelvaroq, of the plugin, of VISE and of this
    tool are removed first: nothing may leak into a runner's cache identity."""
    full = {name: value for name, value in base_env.items()
            if not name.upper().startswith(runners.ENV_STRIP_PREFIXES)}
    own = {
        runner.var("DATA_DIR"): os.path.join(run_dir, "data"),
        runner.var("CACHE_DIR"): cache_dir,
        runner.var("SHADER_REPLACE"): os.path.join(host_dir, hosts.SHADER_REPLACE),
        runner.var("DLSS_PATH"): os.path.join(host_dir, "dlss"),
        runner.var("STREAMLINE_DIR"): os.path.join(host_dir, "streamline"),
    }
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


def removed_variables(base_env):
    return sorted(name for name in base_env if name.upper().startswith(runners.ENV_STRIP_PREFIXES))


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
    """Process names that must not run beside a benchmark. With "fake": true
    the real names are left alone: the user may be playing while tests run."""
    if cfg.get("fake"):
        return (runners.FAKE_FOREIGN_PROCESS,), (runners.FAKE_FOREIGN_PROCESS,), ()
    return runners.BLOCKING_PROCESSES, runners.FOREIGN_PROCESSES, runners.BUILD_PROCESSES


def preflight(cfg, runner=None, provider=None, purpose="run"):
    """The checks a run needs, as a list of {"id", "state", "detail"} with
    state ok, warn, fail or skip. Nothing is changed. bench.py doctor prints
    the same list; a run is refused when any check fails.

    purpose "dry" (a dry run starts nothing) turns the checks that only
    matter for a live run into warnings."""
    checks = []
    fake = bool(cfg.get("fake"))
    live = purpose != "dry"
    source = runner in runners.SOURCE_RUNNERS
    hard = "fail" if live else "warn"

    needed = ["presets", "presentmon"]
    if source or runner is None:
        needed.append("settings_ini")
    if runner in (None, runners.KELVAROQ):
        needed.append("kelvaroq")
    if not fake and (source or runner is None):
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
    elif winutil.is_elevated():
        _check(checks, "elevated", "ok", "this process is elevated")
    else:
        _check(checks, "elevated", hard, "this process is not elevated; PresentMon needs an elevated start")

    state, info = lock.lock_state(lock.lock_path(cfg["work_dir"]))
    if state == "live":
        _check(checks, "lock", "fail", "a run is live: %s held by process %s (runner %s, since %s)" % (
            lock.LOCK_NAME, info.get("pid", "?"), info.get("runner", "?"), info.get("utc", "?")))
    elif state == "stale":
        _check(checks, "lock", "warn", "a stale %s of process %s exists (its run %s ended without clean-up): the "
               "next run removes it, but its frame capture may still be running; bench.py stop, from an elevated "
               "console, ends what is left and marks that run aborted" % (
                   lock.LOCK_NAME, (info or {}).get("pid", "unknown"), (info or {}).get("run_id", "?")))
    else:
        _check(checks, "lock", "ok", "no %s" % lock.LOCK_NAME)
    if not fake:
        _capture_leftover_check(checks, cfg)

    blocking, _, _ = blocking_names(cfg)
    try:
        running = winutil.processes_named(blocking)
    except OSError as error:
        running = []
        _check(checks, "processes", "fail", "the process list cannot be read: %s" % error)
    else:
        if running:
            _check(checks, "processes", hard, "running now: " + ", ".join(
                "%s (process %d)" % (p["name"], p["pid"]) for p in running))
        else:
            _check(checks, "processes", "ok", "no runner, engine or build is running")

    sample = os.path.join(config.runs_dir(cfg), "20261215T061500Z-kelvaroq-" + "x" * 12)
    problems = route.check_run_dir(sample)
    if not os.path.isdir(cfg["work_dir"]):
        problems.append("the work folder does not exist: %s" % cfg["work_dir"])
    _check(checks, "work-folder", "fail" if problems else "ok",
           "; ".join(problems) if problems else cfg["work_dir"])
    _display_check(checks, cfg, live)

    if fake:
        for identifier in ("game", "presentmon", "vendor", "host"):
            _check(checks, identifier, "skip", "not checked with \"fake\": true")
        if source or runner is None:
            found = datadir.find_container(cfg)
            if found["state"] in ("ok", "unlisted"):
                _check(checks, "profile", "ok", found["detail"])
            else:
                _check(checks, "profile", "skip", "not required with \"fake\": true; a fake run records that "
                       "no settings profile container was in place")
        return checks

    if runner is None or source:
        game = cfg.get("game_exe") or ""
        if game and os.path.isfile(game):
            _check(checks, "game", "ok", game)
        else:
            _check(checks, "game", "fail", "game_exe is not a file: %r" % game)

    exe = cfg["presentmon_exe"]
    if not os.path.isfile(exe):
        _check(checks, "presentmon", "fail", "PresentMon is missing: %s" % exe)
    elif hosts.sha256_file(exe).upper() != cfg["presentmon_sha256"]:
        _check(checks, "presentmon", "fail", "PresentMon's SHA-256 is not the pinned one: %s" % exe)
    else:
        _check(checks, "presentmon", "ok", "%s, hash as pinned" % exe)

    if runner is None or source:
        try:
            vendor_problems = list(module("vendor").verify_vendor(cfg))
        except MissingModule as error:
            vendor_problems = [str(error)]
        except Exception as error:                      # another owner's code: report, never crash
            vendor_problems = ["verify_vendor failed: %s: %s" % (type(error).__name__, error)]
        # The profile container has a check of its own below; it is not said twice.
        vendor_problems = [text for text in vendor_problems if "profile container" not in text]
        if provider == "vise":
            vise = providers.vendor_paths(cfg)["vise_dir"]
            vendor_problems += ["VISE's %s is missing in %s" % (name, vise)
                                for name in providers.VISE_ROOT_FILES
                                if not os.path.isfile(os.path.join(vise, name))]
        _check(checks, "vendor", "fail" if vendor_problems else "ok",
               "; ".join(vendor_problems) + " (run: bench.py setup)" if vendor_problems
               else "vendor files verified")
        found = datadir.find_container(cfg)
        if found["state"] == "ok":
            _check(checks, "profile", "ok", "settings profile container: " + found["detail"])
        elif found["state"] == "unlisted":
            _check(checks, "profile", "warn", "settings profile container: %s; its hashes are recorded from the "
                   "copy" % found["detail"])
        else:
            # Without it the game shows its first-run setup, and the accept presses would click through it.
            _check(checks, "profile", hard, "settings profile container: " + found["detail"])
        if provider in (None, "shvi"):
            proxy = providers.proxy_build_path()
            _check(checks, "proxy", "ok" if os.path.isfile(proxy) else "fail",
                   proxy if os.path.isfile(proxy) else "the proxy DLL is not built: %s (run: bench.py setup)" % proxy)

    try:
        building = winutil.processes_named(runners.BUILD_PROCESSES)
    except OSError:
        building = []
    for name in (runners.SOURCE_RUNNERS if runner is None else [runner] if source else []):
        if building:
            # Hashing the installed exe holds it open: a build that finishes then cannot replace it.
            _check(checks, "host-" + name, "warn", "not checked while a build runs (%s): reading the runner's exe "
                   "could make the build fail" % ", ".join(sorted({p["name"] for p in building})))
            continue
        status = hosts.host_status(cfg, name, provider or "shvi")
        identifier = "host-" + name
        if status["state"] == "current":
            _check(checks, identifier, "ok", "%s, %s, started %d time(s)" % (
                status["host_dir"], status["detail"], status["starts"]))
        elif status["state"] == "stale":
            _check(checks, identifier, "warn", "%s; the host is copied again when the run starts" % status["detail"])
        elif status["state"] == "missing":
            _check(checks, identifier, hard, status["detail"] + ("" if live else "; a dry run copies it"))
        else:
            _check(checks, identifier, "fail", status["detail"])
        if status["state"] != "no-source" and (status["state"] == "stale" or not status["starts"]):
            _check(checks, "first-start-" + name, "note", "%s has not been started from this host yet; %s" % (
                name, first_start_text(name)))
        entry = cfg.get("runners", {}).get(name) or {}
        cache = entry.get("cache_dir") or ""
        if cache and os.path.isdir(cache):
            _check(checks, "cache-" + name, "ok", cache)
        elif entry:
            _check(checks, "cache-" + name, "fail", "the shader cache folder is missing: %r (a cold cache "
                   "takes many minutes to fill and falsifies a run)" % cache)
        if name == "yotikz" and cache and os.path.isfile(os.path.join(cache, "pipelines", "crashed.txt")):
            _check(checks, "yotikz-crashed-list", "warn", "%s exists: yotikz never makes the pipelines "
                   "listed there again, so not everything is drawn" % os.path.join(cache, "pipelines", "crashed.txt"))

    if runner in (None, runners.KELVAROQ):
        cli = os.path.join(cfg["kelvaroq"]["install_dir"], runners.KELVAROQ_CLI_EXE)
        state = "ok" if os.path.isfile(cli) else ("fail" if runner else "warn")
        _check(checks, "kelvaroq", state, cli if os.path.isfile(cli) else "Kelvaroq's command line is missing: %s" % cli)
    return checks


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
    """What a person should know before the first start of a host."""
    return ("the first start of a host is slow: the runner describes its pipelines again while the game waits "
            "at its loading screen (live tests: about 3 to 4 minutes to the world; a cold cache much longer); "
            "the start-up deadline is %d s" % runners.get(runner).startup_timeout_s)


def refusals(checks):
    return [check for check in checks if check["state"] == "fail"]


def format_check(check):
    mark = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL", "skip": "skip", "note": "note"}.get(
        check["state"], check["state"])
    return "[%s] %s: %s" % (mark, check["id"], check["detail"])


# ---------------------------------------------------------------- analysis

def summarize(run_dir, log):
    """Analyse, check and report a run folder. Each step runs even when the one
    before it failed. Returns the flags of the steps that failed."""
    flags = []
    steps = (("analyse", "analyse_run", "analysis_failed", "analysis"),
             ("checks_api", "run_checks", "checks_failed", "checks"),
             ("report", "write_report", "report_failed", "report"))
    for name, function, flag, word in steps:
        try:
            getattr(module(name), function)(run_dir)
            log("%s written" % {"analysis": "results.json", "checks": "checks.json", "report": "report.md"}[word])
        except MissingModule as error:
            flags.append(flag)
            log("WARNING no %s: %s" % (word, error))
        except Exception as error:                      # another owner's code must not end the clean-up
            flags.append(flag)
            log("WARNING the %s failed: %s: %s" % (word, type(error).__name__, error))
            for line in traceback.format_exc().rstrip().splitlines()[-6:]:
                log("    " + line)
    return flags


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

class _Run:
    """Everything one run holds, so that clean-up can undo it from any point."""

    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        self.fake = bool(cfg.get("fake"))
        self.lock = lock.RunLock(cfg["work_dir"])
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
        self.capture_by_adapter = False
        self.timing = supervise.Timing()
        self.flags = []
        self.abort = None           # (code, detail) once someone asked to stop
        self.hurry = False          # the console is closing: no long waits
        self.cleanup_done = threading.Event()
        self.next_stop_look = 0.0
        self.supervisor = None
        self.dry_run = False
        self.lock_taken = 0.0
        self.display_start = None
        self.display_end = None

    def should_abort(self):
        if self.abort is None:
            now = time.perf_counter()
            if now >= self.next_stop_look:
                self.next_stop_look = now + 1.0
                if os.path.exists(lock.stop_path(self.cfg["work_dir"])):
                    self.abort = ("stop_requested", "bench.py stop was called")
        return self.abort

    def check(self):
        reason = self.should_abort()
        if reason:
            raise _Abort(*reason)

    def save(self):
        if self.record is not None and self.run_dir and os.path.isdir(self.run_dir):
            self.record["flags"] = _unique(self.record.get("flags", []) + self.flags)
            write_run(self.run_dir, self.record)


def _install_handlers(run, flag_signals):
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
        if flag_signals:
            for name in ("SIGINT", "SIGBREAK"):
                number = getattr(signal, name, None)
                if number is not None:
                    previous[number] = signal.signal(number, on_signal)
        else:
            # Kelvaroq's adapter stops its benchmark on KeyboardInterrupt. Ctrl+C raises it already; Ctrl+Break
            # would end the process at once (Python's default), leaving Kelvaroq's job and the lock behind.
            number = getattr(signal, "SIGBREAK", None)
            if number is not None:
                previous[number] = signal.signal(number, signal.default_int_handler)
    token = winutil.add_console_close_handler(on_close)

    def restore():
        for number, handler in previous.items():
            signal.signal(number, handler)
        winutil.remove_console_close_handler(token)

    return restore


def _new_run_dir(cfg, runner, preset_name):
    """Create runs/<UTC stamp>-<runner>-<preset>. Two runs cannot share a
    second: wait for the next one when the name is taken."""
    root = config.runs_dir(cfg)
    os.makedirs(root, exist_ok=True)
    for _ in range(5):
        run_id = "%s-%s-%s" % (winutil.utc_stamp(), runner, preset_name)
        run_dir = os.path.join(root, run_id)
        try:
            os.mkdir(run_dir)
            return run_id, run_dir
        except FileExistsError:
            time.sleep(1.05)
    raise OSError("cannot create a new run folder in %s" % root)


def _fake_host(cfg, runner, provider):
    """With "fake": true there is no installed runner: an empty folder stands
    in for the host and Python runs tests/fake_runner.py. It gets a host record
    of its own, so that its first start is told as for a real host."""
    folder = os.path.join(config.hosts_dir(cfg), "fake-%s-%s" % (runner, provider))
    os.makedirs(folder, exist_ok=True)
    if hosts.read_record(folder) is None:
        hosts._write_record(folder, {"schema": hosts.RECORD_SCHEMA, "runner": runner, "provider": provider,
                                     "host_dir": folder, "fake": True, "copied_utc": winutil.utc_iso(),
                                     "starts": 0})
    return {"host_dir": folder, "exe": sys.executable, "exe_name": runners.get(runner).exe_name,
            "exe_sha256": None, "version": "fake", "source_commit": None}


def fake_runner_path():
    return os.path.join(config.repo_dir(), "tests", "fake_runner.py")


def _base_record(run_id, label, runner_block, preset, route_data, zones, warm, provider, input_method,
                 passes, machine, display_start=None):
    return {
        "schema": RUN_SCHEMA,
        "tool_version": __version__,
        "id": run_id,
        "created_utc": winutil.utc_iso(),
        "label": label or "",
        "runner": runner_block,
        "preset": {"name": preset.get("name"), "sha256": preset.get("sha256")},
        "route": {"name": route_data["name"], "sha256": route_data["sha256"], "zones": list(zones),
                  "warm_lap": bool(warm)},
        "provider": provider,
        "input": input_method,
        "passes": passes,
        "qpc_hz": winutil.qpc_hz(),
        "clock_sync": [winutil.clock_pair()],
        "command": [],
        "env": {},
        "vendor": {},
        "machine": machine,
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


def _prepare_source(run, runner, preset, route_data, zones, warm, provider, input_method, passes, label,
                    machine):
    cfg, log = run.cfg, run.log
    definition = runners.get(runner)
    if run.fake:
        host = _fake_host(cfg, runner, provider)
    else:
        host = hosts.sync_host(cfg, runner, provider)
        log("host %s: %s (%s, exe sha256 %s...)" % (
            "copied" if host.get("copied_now") else "current", host["host_dir"],
            host.get("version") or "version unknown", host["exe_sha256"][:12]))
    run.host, run.provider = host, provider
    run_id, run_dir = _new_run_dir(cfg, runner, preset["name"])
    run.run_dir = run_dir
    log.attach(os.path.join(run_dir, "harness.log"))
    log("run folder %s" % run_dir)
    run.lock.update(run_id=run_id, run_dir=run_dir, provider=provider, host_dir=host["host_dir"])
    # The record exists from here on, so that a failure while preparing is recorded too.
    runner_block = {"name": runner, "exe_name": definition.exe_name, "version": host.get("version"),
                    "source_commit": host.get("source_commit"), "exe_sha256": host.get("exe_sha256"),
                    "host_dir": host["host_dir"], "process_id": None}
    run.record = _base_record(run_id, label, runner_block, preset, route_data, zones, warm, provider,
                              input_method, passes, machine, run.display_start)
    if run.fake:
        run.record["fake"] = {"speed": fake_speed(), "fail": os.environ.get("RBENCH_FAKE_FAIL") or ""}
        run.flags.append("fake")
    run.save()
    run.check()

    # A fresh copy of the benchmark save and the settings profile container:
    # every run starts from the same point, and no first-run setup appears.
    data = datadir.prepare(cfg, run_dir, fake=run.fake)
    profile = data["profile"]
    run.record["profile_container"] = profile
    if profile["in_place"]:
        log("data folder: benchmark save and settings profile container %s (%s) in place" % (
            profile["name"], "/".join(profile["versions"])))
    else:
        log("WARNING data folder: no settings profile container (%s); the game may show its first-run "
            "setup, and the accept presses would click through it" % profile["reason"])
        run.flags.append("no_profile_container")
    module("settings_ini").write_settings(preset, runner, os.path.join(run_dir, "data", runners.TITLE_ID,
                                                                         "settings.ini"))
    if getattr(run, "settings_xml", None):
        # An experiment (docs\first-runs.md): the game's own settings file put in before the start, to see
        # whether the game applies such a file. A normal run has none: the game then has nothing to load.
        target = os.path.join(run_dir, "data", runners.TITLE_ID, "storage", "settings", "settings.xml")
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(run.settings_xml, target)
        run.record["settings_xml"] = {"source": run.settings_xml, "sha256": hosts.sha256_file(target),
                                      "bytes": os.path.getsize(target)}
        run.flags.append("settings_xml_given")
        log("WARNING an experiment: %s put into the data folder as storage\\settings\\settings.xml"
            % run.settings_xml)
    plugin_env = route.plugin_env(route_data, passes, run_dir)

    run.staged = True                   # set first: clean-up undoes a staging that was cut short
    staged = providers.stage(provider, cfg, host, run_dir, input_method)
    startup = definition.startup_timeout_s
    longest = startup + sum(90 + entry["seconds"] + 15 for entry in passes) + 60
    device = inputs.make_input(input_method, run_dir, definition, longest)
    extra = {}
    device.prepare(extra)
    if run.fake:
        extra["RBENCH_FAKE_SPEED"] = "%g" % fake_speed()
        extra["RBENCH_FAKE_HOOK_LOG"] = staged["hook_log"]
        if os.environ.get("RBENCH_FAKE_FAIL"):
            extra["RBENCH_FAKE_FAIL"] = os.environ["RBENCH_FAKE_FAIL"]
    cache_dir = (cfg.get("runners", {}).get(runner) or {}).get("cache_dir") or os.path.join(run_dir, "cache")
    preset_env = dict(module("presets").runner_env(preset, runner))
    full_env, own_env = build_env(os.environ, definition, run_dir, cache_dir, host["host_dir"], preset_env,
                                  plugin_env, staged["env"], extra)
    findings = getattr(module("presets"), "environment_findings", None)
    if findings is not None:
        # The presets module knows which variables change the conditions; the
        # checks judge the same list after the run. Said here, before minutes are spent.
        for level, text in findings(preset, runner, own_env):
            log("WARNING environment (%s): %s" % (level, text))
    console = preset.get("console") or runners.CONSOLE
    game = cfg.get("game_exe") or "game_scarlett_master.exe"
    if run.fake:
        command = [sys.executable, "-I", fake_runner_path(), "run", game, "--execute", "--console", console]
    else:
        command = [host["exe"], "run", game, "--execute", "--console", console]

    vendor = {}
    if not run.fake:
        hook = (os.path.join(run_dir, "shvi", "shvi_core.dll") if provider == "shvi"
                else os.path.join(host["host_dir"], "vise_core.dll"))
        plugin = (os.path.join(run_dir, "shvi", "plugins", providers.PLUGIN_NAME) if provider == "shvi"
                  else os.path.join(host["host_dir"], "plugins", providers.PLUGIN_NAME))
        vendor = {"hook_sha256": hosts.sha256_file(hook), "plugin_sha256": hosts.sha256_file(plugin),
                  "save_sha256": data["save_sha256"]}
    if profile["in_place"]:
        vendor["profile_sha256"] = profile["sha256"]
    run.record["command"] = command
    run.record["env"] = own_env
    run.record["vendor"] = vendor
    run.record["status"] = "prepared"
    run.save()
    return {"command": command, "env": full_env, "own_env": own_env, "device": device,
            "hook_log": staged["hook_log"], "definition": definition}


def _start_runner(run, prepared):
    """Start the runner in its host folder, without a console window, with its
    output appended to runner.log."""
    run.runner_log = open(os.path.join(run.run_dir, "runner.log"), "ab")
    run.job = winutil.kill_on_close_job()
    try:
        run.proc = subprocess.Popen(
            prepared["command"], cwd=run.host["host_dir"], env=prepared["env"], stdin=subprocess.DEVNULL,
            stdout=run.runner_log, stderr=subprocess.STDOUT, creationflags=winutil.CREATE_NO_WINDOW)
    except OSError as error:
        raise _Failure("runner_start_failed", "the runner could not be started: %s" % error)
    started = winutil.qpc()
    if not winutil.assign_to_job(run.job, run.proc._handle):
        run.log("note: the runner could not be tied to this process's life (job object refused)")
    run.record["timeline_qpc"]["runner_started"] = started
    run.record["runner"]["process_id"] = run.proc.pid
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
    if earlier == 0:
        run.log("this is the first start of the host %s; %s" % (
            run.host["host_dir"], first_start_text(prepared["definition"].name)))


def _stop_capture(run):
    """Stop PresentMon by its specification and keep its record. A capture
    that the Kelvaroq adapter drives, or one caught by a closing console, is
    only aborted: abort never raises and leaves nothing of ours behind."""
    if run.capture is None or not run.capture_started or run.capture_stopped:
        return
    if run.hurry or run.capture_by_adapter:
        run.capture.abort()
        run.capture_stopped = True
        if not run.record.get("capture"):
            run.record["capture"] = {"aborted": True}
        run.flags.append("capture_aborted")
        return
    try:
        record = run.capture.stop()
        run.capture_stopped = True
        run.record["capture"] = record if isinstance(record, dict) else {"record": record}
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
        run.capture.abort()
        run.capture_stopped = True


def _close_runner(run, settle):
    """Make sure the runner we started is gone; note how it went."""
    if run.proc is None:
        return
    if run.proc.poll() is None:
        result = supervise.stop_runner(run.proc, run.hwnd, run.timing, run.log, settle=settle,
                                       hurry=lambda: run.hurry)
        if result["how"] == "killed":
            run.flags.append("runner_killed")
    if run.record is not None:
        if not run.record["timeline_qpc"].get("runner_exited"):
            run.record["timeline_qpc"]["runner_exited"] = winutil.qpc()
        run.record["runner"]["exit_code"] = run.proc.poll()
    if run.runner_log is not None:
        run.runner_log.close()
        run.runner_log = None


def _fly_source(run, prepared, passes):
    """Capture, start, supervise, stop. Returns the supervisor's outcome."""
    cfg, log = run.cfg, run.log
    definition = prepared["definition"]
    presentmon = module("presentmon")
    capture_class = presentmon.FakeCapture if run.fake else presentmon.Capture
    run.capture = capture_class(cfg["presentmon_exe"], cfg["presentmon_sha256"], run.run_dir,
                                definition.exe_name)
    run.check()
    try:
        run.capture.start()
    except Exception as error:
        run.capture.abort()             # a start cut short must not leave a session behind
        raise _Failure("capture_failed", "the capture did not start: %s: %s" % (type(error).__name__, error))
    except BaseException:
        run.capture.abort()
        raise
    run.capture_started = True          # from here on clean-up must stop or abort it
    run.record["timeline_qpc"]["capture_started"] = winutil.qpc()
    log("capture started for %s" % definition.exe_name)
    run.check()

    run.timing = supervise.Timing.for_runner(definition.startup_timeout_s, fake_speed() if run.fake else 1.0)
    _, foreign, builds = blocking_names(cfg)
    winutil.keep_awake(True)
    _start_runner(run, prepared)
    run.supervisor = supervise.Supervisor(
        run.proc, run.run_dir, passes, run.provider, prepared["hook_log"], prepared["device"], run.timing,
        log, foreign_names=foreign, build_names=builds, should_abort=run.should_abort,
        bring_to_front=not run.fake)
    outcome = run.supervisor.run()
    run.hwnd = outcome.hwnd
    run.flags += outcome.flags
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


def _merge_kelvaroq(record, result):
    """Put the fields the Kelvaroq adapter returns into the run's record."""
    for key, value in (result or {}).items():
        if key in ("runner", "timeline_qpc") and isinstance(value, dict):
            record[key].update(value)
        elif key == "flags":
            record["flags"] = _unique(record.get("flags", []) + list(value or []))
        else:
            record[key] = value


def _fly_kelvaroq(run, preset, zones, warm):
    cfg, log = run.cfg, run.log
    presentmon = module("presentmon")
    adapter = module("kelvaroq")
    capture_class = presentmon.FakeCapture if run.fake else presentmon.Capture
    run.capture = capture_class(cfg["presentmon_exe"], cfg["presentmon_sha256"], run.run_dir,
                                runners.KELVAROQ_ENGINE_EXE)
    # The adapter starts and stops the capture; clean-up aborts what is left of it.
    run.capture_started = run.capture_by_adapter = True
    winutil.keep_awake(True)

    def started(pid):
        # bench.py stop reads it: kelvaroq-cli is not in our job object (Kelvaroq's launcher has to put the
        # player's files back), so a stop must be able to tell whether it still runs.
        run.lock.update(kelvaroq_cli_pid=pid, kelvaroq_cli_started=winutil.process_start_time(pid))

    result = adapter.run_kelvaroq(cfg, preset, list(zones), bool(warm), run.run_dir, run.capture, log,
                                  should_abort=run.should_abort, hurry=lambda: run.hurry, on_started=started)
    _merge_kelvaroq(run.record, result)
    capture = run.record.get("capture")
    if isinstance(capture, dict) and capture.get("capture_exit") == 0 and capture.get("stop_exit") == 0:
        run.capture_stopped = True
    return result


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
            if run.record is not None and not run.record.get("capture"):
                run.record["capture"] = {"aborted": True}

    def unstage():
        if run.staged and run.host is not None:
            providers.unstage(run.provider, run.cfg, run.host, run.run_dir)
            run.staged = False

    def stop_marker():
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
        dry_run=False, out=None, install_handlers=False, quiet_sample_s=2.0, settings_xml=None):
    """bench.py run: one benchmark run. Returns the command's exit code:
    0 complete, 1 failed, 2 wrong arguments, 3 incomplete, 4 refused at
    preflight, 5 aborted.

    install_handlers makes Ctrl+C, Ctrl+Break and a closing console window
    ask for a controlled stop; the command line sets it, tests do not."""
    log = Progress(out)
    try:
        return _run(log, cfg, runner, preset_name, zones, warm, provider, input_method, label, dry_run,
                    install_handlers, quiet_sample_s, settings_xml)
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


def _dry_run_output(state, source, prepared, preset, zone_list, warm):
    log = state.log
    log("dry run: nothing is started")
    if source:
        log("command: %s" % subprocess.list2cmdline(prepared["command"]))
        log("working directory: %s" % state.host["host_dir"])
        log("environment set by the harness (%d variables):" % len(prepared["own_env"]))
        for name in sorted(prepared["own_env"]):
            log("  %s=%s" % (name, prepared["own_env"][name]))
        removed = removed_variables(os.environ)
        log("inherited variables removed: %s" % (", ".join(removed) if removed else "none"))
        return
    adapter = module("kelvaroq")
    build = getattr(adapter, "build_command", None)
    if build is None:
        log("Kelvaroq's command line is built by its adapter")
        return
    try:
        log("command: %s" % subprocess.list2cmdline(build(state.cfg, preset, list(zone_list), bool(warm))))
    except Exception as error:                          # another owner's code: report, never crash
        log("WARNING Kelvaroq's command line cannot be built: %s: %s" % (type(error).__name__, error))
        return
    for text in _kelvaroq_problems(state.cfg, preset, zone_list, warm):
        log("WARNING a live run would be refused now: %s" % text)
    # Kelvaroq's own plan of a --set job: `bench ... --dry-run --json`, which docs\cli.md says plays nothing.
    try:
        block = adapter.kelvaroq_block(preset)
        if block["profile"] or not block["set"]:
            return
        answer = adapter.dry_run(state.cfg, preset, list(zone_list))
    except Exception as error:                          # another owner's code: report, never crash
        log("WARNING Kelvaroq's own dry run failed: %s: %s" % (type(error).__name__, error))
        return
    plan = answer.get("plan") or {}
    if answer.get("exit_code") != 0 or not plan:
        log("WARNING Kelvaroq's own dry run: exit code %s, %s" % (
            answer.get("exit_code"), (answer.get("error") or {}).get("message") or answer.get("stderr") or "no plan"))
        return
    games = [game for game in plan.get("games") or [] if isinstance(game, dict)]
    log("Kelvaroq's plan (its dry run, nothing played): %d game(s): %s; about %s s" % (
        len(games), ", ".join("%s %s" % (game.get("index"), game.get("role")) for game in games),
        plan.get("estimated_s")))
    base = plan.get("base") or {}
    missing = ["%s=%s (plan: %s)" % (key, value, base.get(key)) for key, value in block["set"].items()
               if str(base.get(key)).lower() != str(value).lower()]
    log("Kelvaroq's plan holds every --set value" if not missing else
        "WARNING Kelvaroq's plan does not hold: " + ", ".join(missing))
    if plan.get("skipped"):
        log("WARNING Kelvaroq's plan skips: %s" % plan.get("skipped"))


def _kelvaroq_problems(cfg, preset, zones, warm):
    """What Kelvaroq's adapter says stands in the way of its run (it asks
    kelvaroq-cli status, which only reads). An adapter without the check, or
    one that fails, is not a reason to refuse: the adapter reports its own
    problems during the run."""
    check = getattr(module("kelvaroq"), "preflight", None)
    if check is None:
        return []
    try:
        return [str(text) for text in check(cfg, preset, list(zones), bool(warm))]
    except Exception:
        return []


def _run(log, cfg, runner, preset_name, zones, warm, provider, input_method, label, dry_run,
         install_handlers, quiet_sample_s, settings_xml=None):
    try:
        if runner not in runners.ALL_RUNNERS:
            raise UsageError("unknown runner %r (known: %s)" % (runner, ", ".join(runners.ALL_RUNNERS)))
        source = runner in runners.SOURCE_RUNNERS
        if source:
            provider = provider or "shvi"
            input_method = input_method or runners.DEFAULT_INPUT.get(provider, "keys")
            problem = providers.check_combination(provider, input_method)
            if problem:
                raise UsageError(problem)
        else:
            if provider or input_method:
                raise UsageError("--provider and --input do not apply to kelvaroq: it flies the route itself")
            provider = input_method = runners.KELVAROQ
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", preset_name or ""):
            raise UsageError("bad preset name %r" % preset_name)
        if settings_xml:
            if not source:
                raise UsageError("--settings-xml applies to the source runners only: Kelvaroq's launcher puts its "
                                 "own settings.xml into its runs")
            if not os.path.isfile(settings_xml):
                raise UsageError("--settings-xml: no such file: %s" % settings_xml)
        try:
            route_data = route.load_route(runners.ROUTE_NAME)
            zone_list = route.parse_zones(zones, route_data)
            passes = route.plan_passes(route_data, zone_list, warm)
        except route.RouteError as error:
            raise UsageError(str(error))
    except UsageError as error:
        log("wrong arguments: %s" % error)
        return EXIT_USAGE

    log("rbench %s: run %s, preset %s, zones %s%s%s%s" % (
        __version__, runner, preset_name, ",".join(str(z) for z in zone_list), ", warm lap" if warm else "",
        ", provider %s, input %s" % (provider, input_method) if source else "",
        ", FAKE runner at speed %g" % fake_speed() if cfg.get("fake") else ""))

    # ---- 1. preflight: refuse with nothing changed
    checks = preflight(cfg, runner, provider if source else None, purpose="dry" if dry_run else "run")
    for check in checks:
        if check["state"] in ("fail", "warn", "note"):
            log("preflight " + format_check(check))
    if refusals(checks):
        log("refused at preflight: nothing was started or changed")
        return EXIT_REFUSED
    try:
        preset = module("presets").load_preset(preset_name)
    except MissingModule as error:
        log("refused at preflight: %s" % error)
        return EXIT_REFUSED
    except Exception as error:
        log("wrong arguments: preset %r cannot be loaded: %s: %s" % (preset_name, type(error).__name__, error))
        return EXIT_USAGE
    preset.setdefault("name", preset_name)
    if not source and not dry_run:
        problems = _kelvaroq_problems(cfg, preset, zone_list, warm)
        for text in problems:
            log("preflight [FAIL] kelvaroq: %s" % text)
        if problems:
            log("refused at preflight: nothing was started or changed")
            return EXIT_REFUSED
    machine = winutil.machine_state(quiet_sample_s)
    log("machine: %s, driver %s, display %s, %s, power plan %s, CPU load %s %%, GPU %s %%" % (
        machine["gpu"], machine["driver"], machine["display"],
        "on battery" if machine["on_battery"] else "on mains", machine["power_plan"],
        machine["cpu_load_percent"], machine["gpu_utilization_percent"]))
    state = _Run(cfg, log)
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
        state.lock.acquire({"runner": runner, "fake": state.fake, "dry_run": bool(dry_run)}, notice=log,
                           on_stale=lambda found: _finish_stale_run(found, log))
    except lock.LockHeld as error:
        log("refused at preflight: %s" % error)
        return EXIT_REFUSED
    except OSError as error:
        log("refused at preflight: %s cannot be created: %s" % (lock.LOCK_NAME, error))
        return EXIT_REFUSED
    state.lock_taken = time.time()
    restore = lambda: None              # noqa: E731
    status, failure = "failed", None
    try:
        if install_handlers:
            restore = _install_handlers(state, flag_signals=source)
        _clear_stop_request(state)
        try:
            # ---- 3. prepare
            if source:
                prepared = _prepare_source(state, runner, preset, route_data, zone_list, warm, provider,
                                           input_method, passes, label, machine)
            else:
                prepared = None
                run_id, state.run_dir = _new_run_dir(cfg, runner, preset["name"])
                log.attach(os.path.join(state.run_dir, "harness.log"))
                log("run folder %s" % state.run_dir)
                state.lock.update(run_id=run_id, run_dir=state.run_dir, provider=provider)
                runner_block = {"name": runner, "exe_name": runners.KELVAROQ_ENGINE_EXE, "version": None,
                                "source_commit": None, "exe_sha256": None, "host_dir": None,
                                "process_id": None}
                state.record = _base_record(run_id, label, runner_block, preset, route_data, zone_list,
                                            warm, provider, input_method, passes, machine, state.display_start)
                state.record["status"] = "prepared"
                if state.fake:
                    state.flags.append("fake")
                state.save()
            log("prepared")
            if dry_run:
                _dry_run_output(state, source, prepared, preset, zone_list, warm)
                return 0

            # ---- 4 to 7. capture, start, supervise, stop
            if source:
                outcome = _fly_source(state, prepared, passes)
                finished = len(outcome.finished_passes)
                status = final_status(len(passes), finished, outcome.aborted)
                failure = None if outcome.code is None else {"code": outcome.code, "detail": outcome.detail}
            else:
                result = _fly_kelvaroq(state, preset, zone_list, warm) or {}
                status = result.get("status") if result.get("status") in FINAL_STATES else "failed"
                failure = result.get("failure")
        except _Abort as stop:
            status, failure = "aborted", {"code": stop.code, "detail": stop.detail}
            log("ABORTED: %s: %s" % (stop.code, stop.detail))
        except KeyboardInterrupt:
            status, failure = "aborted", {"code": "user_abort", "detail": "stopped by the user (Ctrl+C)"}
            log("ABORTED: stopped by the user")
        except _Failure as error:
            status = _status_after_error(state, passes, False)
            failure = {"code": error.code, "detail": error.detail}
            log("FAILED: %s: %s" % (error.code, error.detail))
        except Exception as error:
            code = {MissingModule: "missing_module", datadir.DataError: "prepare_failed",
                    providers.ProviderError: "prepare_failed", hosts.HostError: "prepare_failed",
                    route.RouteError: "prepare_failed", EnvError: "prepare_failed"}.get(type(error), "harness_error")
            status = _status_after_error(state, passes, False)
            failure = {"code": code, "detail": "%s: %s" % (type(error).__name__, error)}
            log("FAILED: %s: %s" % (type(error).__name__, error))
            for line in traceback.format_exc().rstrip().splitlines()[-8:]:
                log("    " + line)
        if state.record is None:
            return EXIT_CODES[status]
        # Whatever happened: the runner goes before anything is analysed.
        _close_runner(state, settle=False)
        _stop_capture(state)
        if state.staged and state.host is not None:
            try:
                providers.unstage(state.provider, cfg, state.host, state.run_dir)
                state.staged = False
            except Exception as error:
                log("WARNING the provider's files could not be removed yet: %s" % error)
        _finish_record(state, status, failure)

        # ---- 8. analyse, also a failed run, for the passes that finished
        if not state.hurry:
            state.flags += summarize(state.run_dir, log)
    except KeyboardInterrupt:
        log("interrupted during the analysis")
        state.flags.append("analysis_interrupted")
    finally:
        # ---- 9. clean up, always
        _cleanup(state, restore)
    status = state.record.get("status", status)
    failure = state.record.get("failure", failure)
    figures = result_line(state.run_dir)
    log("run %s: %s%s%s" % (state.record["id"], status,
                           (" (%s: %s)" % (failure["code"], failure["detail"])) if failure else "",
                           ("; " + figures) if figures else ""))
    log("folder: %s" % state.run_dir)
    return EXIT_CODES.get(status, 1)
