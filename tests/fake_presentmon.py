# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""A stand-in for PresentMon 2.6.1, for capture and broker tests on any PC: no game, no ETW, no administrator.

As a program it takes PresentMon's own switches and behaves like the real one where rbench depends on it:

    python -I fake_presentmon.py --fake-state <folder> [--fake-pid N] [--fake-mode M[,M]] [--fake-fps F]
        --process_name <exe> --output_file <csv> --v1_metrics --qpc_time --no_console_stats --session_name <name>
        [--timed S --terminate_after_timed]
    python -I fake_presentmon.py --fake-state <folder> --session_name <name> --terminate_existing_session

- the "trace session" is the file <state>\\session-<name>.json: it exists while a capture runs and stays behind
  when the capturing process is killed, as a real ETW session does;
- a second instance with --terminate_existing_session ends the session (exit 0) or finds none (exit 7); the
  capturing instance then closes its CSV after a whole row and exits 0;
- starting while a session of that name exists ends with exit 6 and an error on stderr;
- console output is UTF-16LE with a byte order mark; "Started recording." on stdout;
- the CSV is written only when there is a process to capture (--fake-pid, else a running process of that exe
  name): rows in the v1 metrics format with real QueryPerformanceCounter stamps, a whole row per write;
- every running instance leaves <state>\\proc-<pid>.json, so "PresentMon processes of this exe" can be listed.

Modes (--fake-mode, comma separated): ignore-stop (keeps capturing after its session ended: a hang the caller
must handle), exit-at-once (exit 6 at the start), lose-events (the session reports lost events and buffers),
stderr (a warning on stderr), slow-start (the session appears after 1 s).

FakeTool gives Capture (rbench.presentmon) the same methods as the real Tool, backed by that state folder.

For the broker tests the same file runs rbench's broker with this stand-in (unelevated, hidden):

    python -I fake_presentmon.py --broker <config.json>

and broker_launcher() gives capture.BrokerSession a launch function that starts it that way instead of the
elevated rbench-capture.exe.
"""
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time

SCRIPT = os.path.abspath(__file__)
REPO = os.path.dirname(os.path.dirname(SCRIPT))
CSV_HEADER = (
    "Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,Dropped,TimeInSeconds,"
    "msInPresentAPI,msBetweenPresents,AllowsTearing,PresentMode,msUntilRenderComplete,msUntilDisplayed,"
    "msBetweenDisplayChange,msFlipDelay,msUntilRenderStart,msGPUActive,msSinceInput,QPCTime"
)
EXIT_SESSION_IN_USE = 6
EXIT_NO_SESSION = 7
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.CloseHandle.argtypes = [wt.HANDLE]


def qpc():
    value = ctypes.c_int64()
    _kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    value = ctypes.c_int64()
    _kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def process_created(pid):
    """Creation time of a live process (FILETIME number), or None when it is gone or cannot be opened."""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE, False, int(pid))
    if not handle:
        return None
    try:
        if _kernel32.WaitForSingleObject(handle, 0) == 0:
            return None
        times = [ctypes.c_uint64() for _ in range(4)]
        if not _kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return None
        return times[0].value
    finally:
        _kernel32.CloseHandle(handle)


def session_file(state, name):
    return os.path.join(state, "session-%s.json" % name)


def proc_file(state, pid):
    return os.path.join(state, "proc-%d.json" % pid)


def write_json(path, value):
    temporary = path + ".tmp-%d" % os.getpid()
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle)
    os.replace(temporary, path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def remove(path):
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def console(path_or_stream, text):
    data = b"\xff\xfe" + text.encode("utf-16-le")
    path_or_stream.buffer.write(data) if hasattr(path_or_stream, "buffer") else path_or_stream.write(data)
    try:
        path_or_stream.flush()
    except (AttributeError, OSError):
        pass


def find_target(process_name):
    """Id of a running process with that exe name, or None (the fake's stand-in for "a process presents")."""
    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                    ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    _kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    _kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    _kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(Entry)]
    _kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(Entry)]
    snapshot = _kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if not snapshot or snapshot == wt.HANDLE(-1).value:
        return None
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = _kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == (process_name or "").lower():
                return entry.th32ProcessID
            more = _kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _kernel32.CloseHandle(snapshot)
    return None


def parse(argv):
    options = {"state": None, "pid": None, "modes": set(), "fps": 60.0, "flags": set(), "values": {}}
    takes_value = {"--process_name", "--output_file", "--session_name", "--timed"}
    index = 0
    while index < len(argv):
        name = argv[index]
        if name == "--fake-state":
            options["state"] = argv[index + 1]
            index += 1
        elif name == "--fake-pid":
            options["pid"] = int(argv[index + 1])
            index += 1
        elif name == "--fake-mode":
            options["modes"] = {mode for mode in argv[index + 1].split(",") if mode}
            index += 1
        elif name == "--fake-fps":
            options["fps"] = float(argv[index + 1])
            index += 1
        elif name in takes_value:
            options["values"][name] = argv[index + 1]
            index += 1
        elif name.startswith("--"):
            options["flags"].add(name)
        else:
            raise SystemExit("fake_presentmon: unexpected argument %r" % name)
        index += 1
    if not options["state"]:
        raise SystemExit("fake_presentmon: --fake-state is required")
    return options


def stop_command(options):
    """--terminate_existing_session: end the session of that name (exit 0) or report none (exit 7)."""
    name = options["values"].get("--session_name", "PresentMon")
    path = session_file(options["state"], name)
    if not os.path.exists(path):
        return EXIT_NO_SESSION
    remove(path)
    return 0


def capture(options):
    state, values, modes = options["state"], options["values"], options["modes"]
    name = values.get("--session_name", "PresentMon")
    pid = os.getpid()
    write_json(proc_file(state, pid), {"pid": pid, "created": process_created(pid)})
    try:
        if "exit-at-once" in modes or os.path.exists(session_file(state, name)):
            console(sys.stderr, "error: failed to start trace session (a session named %s is in use).\r\n" % name)
            return EXIT_SESSION_IN_USE
        if "slow-start" in modes:
            time.sleep(1.0)
        lost = 3 if "lose-events" in modes else 0
        write_json(session_file(state, name), {
            "owner": pid, "events_lost": lost, "log_buffers_lost": lost, "realtime_buffers_lost": 0,
            "buffers_written": 1, "number_of_buffers": 32, "free_buffers": 31})
        console(sys.stdout, "Started recording.\r\n")
        if "stderr" in modes:
            console(sys.stderr, "warning: a stand-in message on stderr.\r\n")
        process_name = values.get("--process_name")
        target = options["pid"] if options["pid"] is not None else find_target(process_name)
        output = values.get("--output_file")
        deadline = None
        if "--timed" in values and "--terminate_after_timed" in options["flags"]:
            deadline = time.monotonic() + float(values["--timed"])
        hz = qpc_hz()
        interval = 1.0 / max(1.0, options["fps"])
        handle = None
        if target is not None and output:
            handle = open(output, "w", encoding="utf-8-sig", newline="")
            handle.write(CSV_HEADER + "\r\n")
            handle.flush()
        first = last = qpc()
        try:
            while True:
                if not os.path.exists(session_file(state, name)) and "ignore-stop" not in modes:
                    break
                if deadline is not None and time.monotonic() >= deadline:
                    remove(session_file(state, name))
                    break
                time.sleep(interval)
                if handle is not None:
                    stamp = qpc()
                    between = (stamp - last) * 1000.0 / hz
                    last = stamp
                    handle.write("%s,%d,0x0000000123456780,DXGI,0,512,0,%.14f,%.14f,%.14f,1,"
                                 "Hardware: Independent Flip,%.14f,%.14f,%.14f,%.14f,%.14f,%.14f,%.14f,%d\r\n" % (
                                     process_name, target, (stamp - first) / hz, 0.25, between, 2.0, 3.0, between,
                                     0.0, -between * 0.9, between * 0.95, 0.0, stamp))
                    handle.flush()
        finally:
            if handle is not None:
                handle.close()
        return 0
    finally:
        remove(proc_file(state, pid))


def broker_child(config_path):
    """Run rbench's broker (broker.run) with FakeTool, as a test's stand-in for rbench-capture.exe. With
    "real_exe" in the config it runs the real PresentMon instead (presentmon.Tool with the pinned hash) and
    checks the staging and log folders as the installed broker does (opt-in tests, elevated only)."""
    with open(config_path, encoding="utf-8") as handle:
        config = json.load(handle)
    if REPO not in sys.path:
        sys.path.insert(0, REPO)
    from rbench import broker, presentmon
    if config.get("real_exe"):
        tool = presentmon.Tool(config["real_exe"], presentmon.PINNED_SHA256)
    else:
        tool = FakeTool(config["state"], config.get("target_pid"), config.get("modes", ""),
                        config.get("fps", 60.0))
    return broker.run(config["argv"], config["install_dir"], tool, config["staging_root"], config.get("log"),
                      idle_s=config.get("idle_s", broker.IDLE_EXIT_S), check_owner=bool(config.get("real_exe")),
                      window=config.get("window", True),
                      parents=tuple(config.get("parents") or broker.ALLOWED_PARENTS))


def broker_launcher(state, staging_root, log=None, install_dir=None, parents=None, target_pid=None, modes="",
                    idle_s=None, python=None, window=True, real_exe=None):
    """A launch(exe, args, owner_hwnd) for capture.BrokerSession that starts broker_child() hidden, with this
    process's rights (unelevated in the stand-in tests). Without install_dir the test interpreter itself is the
    accepted parent. real_exe: the real PresentMon instead of the stand-in (opt-in tests; it needs an elevated
    test process). The started processes are in launch.processes; launch.configs holds the config files."""
    if install_dir is None:
        install_dir = os.path.dirname(os.path.abspath(sys.executable))
        parents = parents or [os.path.basename(sys.executable)]
    base = {"state": state, "staging_root": staging_root, "log": log, "install_dir": install_dir,
            "parents": parents, "target_pid": target_pid, "modes": modes, "window": window,
            "real_exe": os.path.abspath(real_exe) if real_exe else None}
    if idle_s is not None:
        base["idle_s"] = idle_s

    def launch(exe, args, owner_hwnd=None):
        handle_fd, path = tempfile.mkstemp(prefix="rbench-broker-", suffix=".json", dir=state)
        with os.fdopen(handle_fd, "w", encoding="utf-8") as handle:
            json.dump(dict(base, argv=list(args)), handle)
        launch.configs.append(path)
        process = subprocess.Popen([python or sys.executable, "-I", SCRIPT, "--broker", path],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=0x08000000)
        launch.processes.append(process)
        handle = _kernel32.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION | 0x0001, False,
                                       process.pid)
        if not handle:
            raise OSError(ctypes.get_last_error(), "the stand-in broker cannot be opened")
        return handle

    launch.processes = []
    launch.configs = []
    return launch


def main(argv):
    if argv[:1] == ["--broker"]:
        return broker_child(argv[1])
    options = parse(argv)
    os.makedirs(options["state"], exist_ok=True)
    if "--terminate_existing_session" in options["flags"]:
        return stop_command(options)
    return capture(options)


class FakeTool:
    """What Capture needs of PresentMon, backed by the stand-in above and its state folder."""

    requires_elevation = False
    version = "2.6.1"

    def __init__(self, state_dir, target_pid=None, modes="", fps=60.0):
        self.state_dir = os.path.abspath(state_dir)
        os.makedirs(self.state_dir, exist_ok=True)
        self.exe = SCRIPT
        self.target_pid = target_pid
        self.modes = modes
        self.fps = fps
        with open(SCRIPT, "rb") as handle:
            self.expected_sha256 = hashlib.sha256(handle.read()).hexdigest().upper()
        self.verified = 0

    def command(self, arguments):
        prefix = [sys.executable, "-I", SCRIPT, "--fake-state", self.state_dir, "--fake-fps", str(self.fps)]
        if self.target_pid is not None:
            prefix += ["--fake-pid", str(self.target_pid)]
        if self.modes:
            prefix += ["--fake-mode", self.modes]
        return prefix + list(arguments)

    def verify(self):
        self.verified += 1
        return {"sha256": self.expected_sha256, "signature": "valid"}

    def release(self):
        pass

    def describe(self):
        return {"version": self.version, "sha256_ok": True, "signature": "valid",
                "detail": "stand-in (tests/fake_presentmon.py)"}

    def query_session(self, name):
        value = read_json(session_file(self.state_dir, name))
        if value is None:
            return {"status": 4201, "exists": False}
        counters = {key: value.get(key, 0) for key in ("events_lost", "log_buffers_lost", "realtime_buffers_lost",
                                                       "buffers_written", "number_of_buffers", "free_buffers")}
        return dict(status=0, exists=True, **counters)

    def session_exists(self, name):
        return self.query_session(name)["exists"]

    def stop_session(self, name):
        return 0 if remove(session_file(self.state_dir, name)) else 4201

    def running(self):
        found = []
        try:
            names = os.listdir(self.state_dir)
        except OSError:
            return found
        for name in names:
            if name.startswith("proc-") and name.endswith(".json"):
                value = read_json(os.path.join(self.state_dir, name))
                if value and value.get("created") and process_created(value["pid"]) == value["created"]:
                    found.append(value["pid"])
        return sorted(found)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
