"""Support for the core owner's tests: a fake configuration, stand-ins for the
other owners' modules, and helpers that look for left-over processes.

The stand-ins make the harness tests independent of the real presets,
capture and analysis modules: those have their own tests. They are put into
sys.modules only for the duration of a test.
"""
import contextlib
import json
import os
import shutil
import sys
import tempfile
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import config, lock, runners, winutil  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def temp_dir():
    """A fresh folder with a short ASCII path without spaces. The system temp
    folder is used when its path qualifies, else a folder beside the work
    folder's scratch space."""
    base = tempfile.gettempdir()
    if " " in base or not base.isascii() or len(base) > 60:
        base = os.path.join(os.path.dirname(REPO), "scratch", "build-core", "tmp")
        os.makedirs(base, exist_ok=True)
    return tempfile.mkdtemp(prefix="rb-", dir=base)


def remove_dir(path):
    shutil.rmtree(path, ignore_errors=True)


def fake_config(work_dir, **overrides):
    cfg = config.defaults()
    cfg.update({"work_dir": work_dir, "fake": True, "game_exe": "", "runners": {}})
    cfg["kelvaroq"] = {"install_dir": os.path.join(work_dir, "kelvaroq"),
                       "data_dir": os.path.join(work_dir, "kelvaroq-data"), "game": "1"}
    cfg.update(overrides)
    return config.validate(cfg)


class StubCapture:
    """Stands in for presentmon.Capture and FakeCapture: same constructor and methods."""

    instances = []
    fail_start = False
    fail_stop = False

    def __init__(self, presentmon_exe, expected_sha256, run_dir, process_name):
        self.run_dir = run_dir
        self.process_name = process_name
        self.calls = []
        self.process_id = None
        StubCapture.instances.append(self)

    def set_process_id(self, pid):
        self.process_id = pid

    def start(self):
        self.calls.append("start")
        if StubCapture.fail_start:
            raise RuntimeError("capture start failed (stub)")

    def stop(self):
        self.calls.append("stop")
        if StubCapture.fail_stop:
            raise RuntimeError("capture stop failed (stub)")
        with open(os.path.join(self.run_dir, "presentmon-frames.csv"), "w", encoding="utf-8") as handle:
            handle.write("stub\n")
        return {"tool": "stub", "session": "bench_pm_frames", "csv": "presentmon-frames.csv",
                "capture_exit": 0, "stop_exit": 0, "events_lost": 0, "buffers_lost": 0,
                "realtime_buffers_lost": 0, "stderr": "", "csv_exists": True}

    def abort(self):
        self.calls.append("abort")

    @classmethod
    def reset(cls):
        cls.instances = []
        cls.fail_start = False
        cls.fail_stop = False


def _stub_modules(analysis_calls, kelvaroq_result=None):
    presets = types.ModuleType("rbench.presets")

    def load_preset(name):
        if name not in ("a", "b"):
            raise FileNotFoundError("no preset %r" % name)
        return {"name": name, "sha256": "0" * 64, "console": "series-x",
                "env": {"RESOLUTION": "3840x2160", "DLSS_PRESET": "K"}}

    def runner_env(preset, runner):
        prefix = runners.get(runner).prefix
        return {"%s_%s" % (prefix, key): value for key, value in preset["env"].items()}

    presets.load_preset, presets.runner_env = load_preset, runner_env

    settings_ini = types.ModuleType("rbench.settings_ini")

    def write_settings(preset, runner, path):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("; stub settings for %s, preset %s\n" % (runner, preset["name"]))

    settings_ini.write_settings = write_settings

    presentmon = types.ModuleType("rbench.presentmon")
    presentmon.Capture = presentmon.FakeCapture = StubCapture

    def step(name, file_name, content):
        def call(run_dir):
            with open(os.path.join(run_dir, "run.json"), "r", encoding="utf-8") as handle:
                analysis_calls.append((name, json.load(handle)["status"]))
            with open(os.path.join(run_dir, file_name), "w", encoding="utf-8") as handle:
                handle.write(content)
            return content
        return call

    analyse = types.ModuleType("rbench.analyse")
    analyse.analyse_run = step("analyse", "results.json", '{"schema": "rbench-results-1", "zones": []}')
    checks_api = types.ModuleType("rbench.checks_api")
    checks_api.run_checks = step("checks", "checks.json", '{"schema": "rbench-checks-1", "verdict": "valid"}')
    report = types.ModuleType("rbench.report")
    report.write_report = step("report", "report.md", "# stub report\n")
    report.compare = lambda run_dirs: "# stub comparison of %d run(s)\n" % len(run_dirs)

    vendor = types.ModuleType("rbench.vendor")
    vendor.verify_vendor = lambda cfg: []
    vendor.setup_vendor = lambda cfg, force=False: {"files": []}

    def load_manifest(cfg):
        try:
            with open(os.path.join(cfg["work_dir"], "vendor", "kelvaroq", "manifest.json"), "r",
                      encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return None

    vendor.load_manifest = load_manifest

    kelvaroq = types.ModuleType("rbench.kelvaroq")

    def run_kelvaroq(cfg, preset, zones, warm, run_dir, capture, log, should_abort=None, hurry=None, on_started=None):
        log("stub adapter: zones %s" % zones)
        if on_started is not None:
            on_started(os.getpid())
        if isinstance(kelvaroq_result, BaseException):
            raise kelvaroq_result
        capture.start()
        record = capture.stop()
        result = dict(kelvaroq_result or {})
        result.setdefault("capture", record)
        return result

    kelvaroq.run_kelvaroq = run_kelvaroq
    return {"rbench.presets": presets, "rbench.settings_ini": settings_ini, "rbench.presentmon": presentmon,
            "rbench.analyse": analyse, "rbench.checks_api": checks_api, "rbench.report": report,
            "rbench.vendor": vendor, "rbench.kelvaroq": kelvaroq}


@contextlib.contextmanager
def stub_modules(kelvaroq_result=None, without=()):
    """Stand-ins for the other owners' modules while the block runs. Yields the
    list of analysis calls, each (step, the run's status at that moment).
    Modules named in without are made unimportable instead."""
    calls = []
    modules = _stub_modules(calls, kelvaroq_result)
    for name in without:
        modules["rbench." + name] = None        # None in sys.modules makes the import fail
    StubCapture.reset()
    with mock.patch.dict(sys.modules, modules):
        yield calls


def children_of(pid=None):
    """Processes whose parent is this process (or pid), still running."""
    pid = pid or os.getpid()
    return [p for p in winutil.list_processes() if p["ppid"] == pid and winutil.pid_alive(p["pid"])]


def fake_runner_processes(run_dir):
    """Live processes of the fake runner that belong to the run in run_dir: the
    process recorded in run.json, when it is still alive."""
    try:
        with open(os.path.join(run_dir, "run.json"), "r", encoding="utf-8") as handle:
            pid = json.load(handle)["runner"].get("process_id")
    except (OSError, ValueError, KeyError):
        return []
    return [pid] if pid and winutil.pid_alive(pid) else []


def lock_exists(work_dir):
    return os.path.exists(lock.lock_path(work_dir))


def only_run_dir(work_dir):
    runs = os.path.join(work_dir, "runs")
    names = sorted(os.listdir(runs)) if os.path.isdir(runs) else []
    if len(names) != 1:
        raise AssertionError("expected one run folder, found %s" % names)
    return os.path.join(runs, names[0])


def run_fake(work_dir, runner="vodka", zones="4", fail="", speed=40, stubs=True, kelvaroq_result=None,
             without=(), during=None, display="", **arguments):
    """One harness run with the fake runner in work_dir. Returns a dict with
    "code", "run_dir" (None when no folder was made), "record", "output" and
    "calls" (the analysis steps the stand-ins saw). during(work_dir), when
    given, runs on a thread beside the harness. display names the stand-in
    display state (RBENCH_FAKE_DISPLAY, rbench.display.FAKE_VARIANTS)."""
    import io
    import threading
    from rbench import runone

    cfg = arguments.pop("cfg", None) or fake_config(work_dir)
    environ = {"RBENCH_FAKE_SPEED": str(speed), "RBENCH_FAKE_FAIL": fail, "RBENCH_FAKE_DISPLAY": display}
    out = io.StringIO()
    helper = None
    with mock.patch.dict(os.environ, environ):
        context = stub_modules(kelvaroq_result=kelvaroq_result, without=without) if stubs \
            else contextlib.nullcontext([])
        with context as calls:
            if during is not None:
                helper = threading.Thread(target=during, args=(work_dir,), daemon=True)
                helper.start()
            arguments.setdefault("quiet_sample_s", 0.05)
            code = runone.run(cfg, runner, zones=zones, out=out, **arguments)
    if helper is not None:
        helper.join(30)
    runs = os.path.join(work_dir, "runs")
    names = sorted(os.listdir(runs)) if os.path.isdir(runs) else []
    run_dir = os.path.join(runs, names[-1]) if names else None
    record = None
    if run_dir and os.path.isfile(os.path.join(run_dir, "run.json")):
        with open(os.path.join(run_dir, "run.json"), "r", encoding="utf-8") as handle:
            record = json.load(handle)
    return {"code": code, "run_dir": run_dir, "record": record, "output": out.getvalue(), "calls": list(calls)}


def wait_for(predicate, timeout_s=30.0, step_s=0.05):
    """True as soon as predicate() is true; False after timeout_s."""
    import time
    end = time.perf_counter() + timeout_s
    while time.perf_counter() < end:
        if predicate():
            return True
        time.sleep(step_s)
    return bool(predicate())


def latest_run_dir(work_dir):
    runs = os.path.join(work_dir, "runs")
    names = sorted(os.listdir(runs)) if os.path.isdir(runs) else []
    return os.path.join(runs, names[-1]) if names else None


def file_contains(path, text):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return text in handle.read()
    except OSError:
        return False


def make_profile_vendor(work_dir, manifest=True, layout="vendor"):
    """A settings profile container in work_dir\\vendor\\profile, as setup leaves
    it: the vendor layout (7952987A\\saves\\<user>\\<save>\\<container>) and,
    with manifest, the vendor manifest's "profile" section. Returns
    (container folder, the container's hash)."""
    import hashlib
    name = "SettingsProfileSettings~0b4e25fca06268d0"
    root = os.path.join(work_dir, "vendor", "profile")
    if layout == "vendor":
        relative = "7952987A/saves/0009000000000001/00000000-0000-0000-0000-00007952987a/" + name
    else:
        relative = name
    container = os.path.join(root, relative.replace("/", os.sep))
    contents = {"v8/0": b"profile blob zero\n" * 40, "v8/1": b"profile blob one\n", "v8/manifest": b"manifest\n"}
    files = {}
    entries = []
    for rel, data in contents.items():
        path = os.path.join(container, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        digest = hashlib.sha256(data).hexdigest()
        files[relative + "/" + rel] = {"size": len(data), "sha256": digest}
        entries.append("%s\t%d\t%s\n" % (rel, len(data), digest))
    tree = hashlib.sha256("".join(sorted(entries)).encode("utf-8")).hexdigest()
    if manifest:
        folder = os.path.join(work_dir, "vendor", "kelvaroq")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as handle:
            json.dump({"schema": "rbench-vendor-1", "files": {}, "profile": {
                "container": relative, "sha256": tree, "files": files}}, handle, indent=1)
    return container, tree


def start_foreign(folder):
    """A process named like a foreign runner (runners.FAKE_FOREIGN_PROCESS): a
    copy of the system's ping, which waits about half a minute and ends."""
    import shutil
    import subprocess
    exe = os.path.join(folder, runners.FAKE_FOREIGN_PROCESS)
    if not os.path.isfile(exe):
        shutil.copy2(os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "PING.EXE"), exe)
    return subprocess.Popen([exe, "-n", "40", "127.0.0.1"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
