# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Support for the core owner's tests: a fake configuration, stand-ins for the
other owners' modules, and helpers that look for left-over processes.

The stand-ins make the harness tests independent of the real presets,
capture and analysis modules: those have their own tests. They are put into
sys.modules only for the duration of a test. stub_library() stands in for the
runner library (WP-E2, design 7.3.5) with constructed records: "my-alder" (a
picked alder build, profile alder) and "tequila" (a release of a LARP fork whose
detection found the prefix TEQUILA, profile larp-generic). Every value here is
made up; nothing comes from a real PC, runner or game file.
"""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import config, lock, runners, winutil  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _usable(base):
    return bool(base) and " " not in base and base.isascii() and len(base) <= 60


def temp_dir():
    """A fresh folder with a short ASCII path without spaces: under RBENCH_TEST_SCRATCH when it is set, else in
    the system temp folder (its 8.3 short form when the long one does not qualify)."""
    from rbench import paths
    candidates = [os.environ.get("RBENCH_TEST_SCRATCH"), tempfile.gettempdir()]
    candidates.append(paths.short_form(tempfile.gettempdir()) if os.path.isdir(tempfile.gettempdir()) else None)
    base = next((os.path.abspath(item) for item in candidates if item and _usable(os.path.abspath(item))),
                tempfile.gettempdir())
    os.makedirs(base, exist_ok=True)
    return tempfile.mkdtemp(prefix="rb-", dir=base)


def remove_dir(path):
    shutil.rmtree(path, ignore_errors=True)


def icacls(path, *arguments):
    """Run Windows' icacls on a folder of the test; OSError with its output when it refuses."""
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
    done = subprocess.run([exe, path] + list(arguments), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors="replace", creationflags=winutil.CREATE_NO_WINDOW, timeout=60)
    if done.returncode != 0:
        raise OSError("icacls %s %s failed (exit %d): %s" % (path, " ".join(arguments), done.returncode,
                                                              (done.stdout + done.stderr).strip()))


def temp_dir_for_this_user(prefix="rb-"):
    """A new folder in the system temp folder (tempfile.mkdtemp) that a process of this user with standard rights
    can use as fully as this one: besides SYSTEM, Administrators and OWNER RIGHTS (all that mkdtemp lets in since
    Python 3.12.4), this user's own SID gets full control of it and of what is made inside. Give it, never a plain
    mkdtemp folder, to a child with a filtered token (runas /trustlevel:0x20000, elevate.spawn rights "standard").

    Such a child holds Administrators deny-only, so only OWNER RIGHTS could let it in, and only where it is the
    owner: where what an administrator makes belongs to the administrator's own account (a Windows client's
    default). Where it belongs to the Administrators group (the policy "Default owner for objects created by members
    of the Administrators group" on Windows Server, as on the CI runner), the child could not even read the folder."""
    folder = tempfile.mkdtemp(prefix=prefix)
    try:
        icacls(folder, "/grant", "*%s:(OI)(CI)F" % winutil.current_user_sid(), "/Q")
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def fake_config(work_dir, **overrides):
    cfg = config.defaults()
    cfg.update({"work_dir": work_dir, "fake": True, "game_exe": "", "runners": {}})
    cfg["hawthorn"] = {"install_dir": os.path.join(work_dir, "hawthorn"),
                       "data_dir": os.path.join(work_dir, "hawthorn-data"), "game": "1"}
    cfg.update(overrides)
    return config.validate(cfg)


# The run's lock as the stand-in Hawthorn adapter saw it after its on_started and on_engine calls (one per run).
HAWTHORN_LOCKS = []


class StubCapture:
    """Stands in for presentmon.Capture and FakeCapture, and for what capture.open (WP-D) returns: same
    constructor and methods. backend says "fake", as capture.open's fake backend would."""

    backend = "fake"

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


def _stub_modules(analysis_calls, hawthorn_result=None):
    presets = types.ModuleType("rbench.presets")

    def load_preset(name):
        if name not in ("a", "b"):
            raise FileNotFoundError("no preset %r" % name)
        return {"name": name, "sha256": "0" * 64, "console": "series-x",
                "env": {"RESOLUTION": "3840x2160", "DLSS_PRESET": "K"}}

    def runner_env(preset, runner):
        prefix = runner.prefix if isinstance(runner, runners.RunnerDef) else runners.get(runner).prefix
        return {"%s_%s" % (prefix, key): value for key, value in preset["env"].items()}

    presets.load_preset, presets.runner_env = load_preset, runner_env

    settings_ini = types.ModuleType("rbench.settings_ini")

    def write_settings(preset, runner, path, known_keys=None):
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("; stub settings for %s, preset %s\n" % (getattr(runner, "name", runner), preset["name"]))
        return {"keys": [], "dropped": []}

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

    # WP-E1's runtimes: what this PC needs counts as installed and verified, so that no test depends on this PC's
    # graphics vendor or on runtimes in its data folder. A test may replace runtimes.answer.
    runtimes = types.ModuleType("rbench.runtimes")
    runtimes.answer = {"d3d12": {"installed": True, "verified": True, "problems": [], "version": "1.0.0",
                                 "needed": True}}
    runtimes.verify_runtimes = lambda cfg, pins=None, vendor=None: {
        name: dict(item) for name, item in runtimes.answer.items()}

    hawthorn = types.ModuleType("rbench.hawthorn")

    def run_hawthorn(cfg, preset, zones, warm, run_dir, capture, log, should_abort=None, hurry=None, on_started=None,
                     on_engine=None):
        log("stub adapter: zones %s" % zones)
        if on_started is not None:
            on_started(os.getpid())
        if on_engine is not None:
            # The lock fields WP-F's adapter gives for rbench-cli stop; no engine process, so nothing to close.
            on_engine({"hawthorn_engine_exe": "rbench-fake-engine.exe", "hawthorn_engines": []})
        HAWTHORN_LOCKS.append(lock.read_lock(lock.lock_path(cfg["work_dir"])))
        if isinstance(hawthorn_result, BaseException):
            raise hawthorn_result
        capture.start()
        record = capture.stop()
        result = dict(hawthorn_result or {})
        result.setdefault("capture", record)
        return result

    hawthorn.run_hawthorn = run_hawthorn
    hawthorn.detect = lambda cfg: {"installed": False}
    hawthorn.stop_engines = lambda info, log, wait_s=20: []
    return {"rbench.presets": presets, "rbench.settings_ini": settings_ini, "rbench.presentmon": presentmon,
            "rbench.analyse": analyse, "rbench.checks_api": checks_api, "rbench.report": report,
            "rbench.vendor": vendor, "rbench.runtimes": runtimes, "rbench.hawthorn": hawthorn}


def stub_capture_module():
    """A stand-in for capture.py (WP-D): open() gives a StubCapture."""
    capture = types.ModuleType("rbench.capture")
    capture.opened = []

    def open_capture(cfg, run_dir, process_name, backend=None):
        capture.opened.append((run_dir, process_name, backend))
        return StubCapture(cfg.get("presentmon_exe"), cfg.get("presentmon_sha256"), run_dir, process_name)

    capture.open = open_capture
    capture.status = lambda cfg: {"backend": "fake" if cfg.get("fake") else "direct", "ready": True,
                                  "detail": "stand-in capture", "leftover_session": False, "broker_running": False}
    return capture


@contextlib.contextmanager
def stub_modules(hawthorn_result=None, without=(), capture=True, library=None):
    """Stand-ins for the other owners' modules while the block runs. Yields the
    list of analysis calls, each (step, the run's status at that moment).
    Modules named in without are made unimportable instead. capture: stand in
    for capture.py (capture.open gives a StubCapture; WP-D's real module would
    use the real presentmon, which is stubbed here); False: no capture.py at all,
    as before WP-D. library: a stub library module (stub_library_module)."""
    calls = []
    modules = _stub_modules(calls, hawthorn_result)
    modules["rbench.capture"] = stub_capture_module() if capture else None
    if library is not None:
        modules["rbench.library"] = library
    for name in without:
        modules["rbench." + name] = None        # None in sys.modules makes the import fail
    StubCapture.reset()
    del HAWTHORN_LOCKS[:]
    with mock.patch.dict(sys.modules, modules):
        yield calls


# ---------------------------------------------------------------- a stand-in runner library (WP-E2)

FAKE_EXE_SHA256 = "0123456789abcdef" * 4


def library_records():
    """Constructed runner.json and build.json records (app-runner-1, app-build-1)."""
    return {
        "my-alder": {
            "runner": {"schema": "app-runner-1", "id": "my-alder", "name": "alder (my fork)", "profile": "alder",
                       "source": {"kind": "picked"},
                       "detected": {"prefix": "LARP", "exe_name": "alder.exe", "family": "larp"},
                       "added_utc": "2026-12-16T00:00:00Z", "default_build": "exe-0123456789ab"},
            "builds": {"exe-0123456789ab": {
                "schema": "app-build-1", "runner": "my-alder", "key": "exe-0123456789ab",
                "source": {"kind": "picked", "file_name": "alder.exe"},
                "exe": {"name": "alder.exe", "sha256": FAKE_EXE_SHA256, "bytes": 1024,
                        "build_id": "ALDER-BUILD-ID:dev", "prefix": "LARP"}}},
        },
        "tequila": {
            "runner": {"schema": "app-runner-1", "id": "tequila", "name": "Tequila (a LARP fork)",
                       "profile": "larp-generic",
                       "source": {"kind": "release", "repo": "example/tequila"},
                       "detected": {"prefix": "TEQUILA", "exe_name": "tequila.exe", "family": "larp"},
                       "added_utc": "2026-12-16T00:00:00Z", "default_build": "rel-v1.0.0-01234567"},
            "builds": {"rel-v1.0.0-01234567": {
                "schema": "app-build-1", "runner": "tequila", "key": "rel-v1.0.0-01234567",
                "source": {"kind": "release", "repo": "example/tequila", "tag": "v1.0.0"},
                "exe": {"name": "tequila.exe", "sha256": FAKE_EXE_SHA256, "bytes": 2048,
                        "build_id": "TEQUILA-BUILD-ID:dev", "prefix": "TEQUILA"}}},
        },
    }


def stub_library_module(records=None):
    """A stand-in for rbench.library with the interface of design 7.3.5 (the parts runners.resolve and runone
    use), over in-memory records."""
    records = records if records is not None else library_records()
    library = types.ModuleType("rbench.library")

    def list_runners(cfg):
        return [dict(entry["runner"]) for entry in records.values()]

    def get_runner(cfg, runner_id):
        if runner_id not in records:
            raise KeyError("no runner %r in the library" % runner_id)
        return dict(records[runner_id]["runner"])

    def get_build(cfg, runner_id, key):
        try:
            return dict(records[runner_id]["builds"][key])
        except KeyError:
            raise KeyError("runner %s has no build %s" % (runner_id, key))

    def default_build(cfg, runner_id):
        return get_runner(cfg, runner_id).get("default_build")

    def runner_dir(cfg, runner_id):
        from rbench import paths
        return os.path.join(paths.library_dir(cfg), "runners", runner_id)

    library.list_runners, library.get_runner, library.get_build = list_runners, get_runner, get_build
    library.default_build, library.runner_dir = default_build, runner_dir
    return library


@contextlib.contextmanager
def stub_library(records=None):
    """rbench.library replaced by stub_library_module while the block runs."""
    library = stub_library_module(records)
    with mock.patch.dict(sys.modules, {"rbench.library": library}):
        yield library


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


def run_fake(work_dir, runner="alder", zones="4", fail="", speed=40, stubs=True, hawthorn_result=None,
             without=(), during=None, display="", library=None, capture=True, **arguments):
    """One harness run with the fake runner in work_dir. Returns a dict with
    "code", "run_dir" (None when no folder was made), "record", "output" and
    "calls" (the analysis steps the stand-ins saw). during(work_dir), when
    given, runs on a thread beside the harness. display names the stand-in
    display state (RBENCH_FAKE_DISPLAY, rbench.display.FAKE_VARIANTS).
    library: a stub library module (stub_library_module()); capture: True
    stands in for capture.py (capture.open), False runs without it (the
    presentmon path of a build before WP-D). Other arguments (build, emit,
    capture_factory, job, ...) go to runone.run."""
    import io
    import threading
    from rbench import runone

    cfg = arguments.pop("cfg", None) or fake_config(work_dir)
    environ = {"RBENCH_FAKE_SPEED": str(speed), "RBENCH_FAKE_FAIL": fail, "RBENCH_FAKE_DISPLAY": display}
    out = io.StringIO()
    helper = None
    with mock.patch.dict(os.environ, environ):
        context = stub_modules(hawthorn_result=hawthorn_result, without=without, capture=capture,
                               library=library) if stubs else contextlib.nullcontext([])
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


# The container name make_profile_vendor uses: an invented id (design 9.3: no real container id in the tree).
PROFILE_CONTAINER = "SettingsProfileSettings~fedcba9876543210"


def make_profile_vendor(work_dir, manifest=True, layout="vendor", name=None):
    """A settings profile container in work_dir\\vendor\\profile, as setup leaves
    it: the vendor layout (7952987A\\saves\\<user>\\<save>\\<container>) and,
    with manifest, a "profile" section in vendor\\profile\\manifest.json (the
    file datadir reads). Returns (container folder, the container's hash)."""
    import hashlib
    name = name or PROFILE_CONTAINER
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
        with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as handle:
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
