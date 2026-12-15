"""Start and stop PresentMon 2.6.1 around one run, by the wrapper specification of the PresentMon notes.

The traps of version 2.6.1 that shape this module:
- it is stopped with a second instance (--terminate_existing_session), never killed:
  a kill cuts the CSV inside a row and leaves the trace session running;
- it does not report lost events when stopped from outside, so the session's
  counters are read just before the stop;
- a wrong output folder, or a target that never presents, gives no CSV and no message;
- its console output is UTF-16LE with a byte order mark.

Only the trace session named SESSION_NAME and PresentMon processes started here are
ever stopped. Other PresentMon copies and services on the PC are not touched.
"""
import ctypes
import hashlib
import os
import random
import re
import subprocess
import time
from ctypes import wintypes

from rbench import etw

TOOL = "PresentMon 2.6.1"
SESSION_NAME = "bench_pm_frames"
CSV_NAME = "presentmon-frames.csv"
STDOUT_NAME = "presentmon-frames.stdout.txt"
STDERR_NAME = "presentmon-frames.stderr.txt"
CSV_HEADER = (
    "Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,Dropped,TimeInSeconds,"
    "msInPresentAPI,msBetweenPresents,AllowsTearing,PresentMode,msUntilRenderComplete,msUntilDisplayed,"
    "msBetweenDisplayChange,msFlipDelay,msUntilRenderStart,msGPUActive,msSinceInput,QPCTime"
)
STOP_EXIT_STOPPED = 0
STOP_EXIT_NO_SESSION = 7
COUNTER_NOT_READ = None     # in the record: the session was gone before its loss counters could be read

SESSION_WAIT_S = 10.0
LEFTOVER_WAIT_S = 10.0
EXIT_WAIT_S = 15.0
ABORT_EXIT_WAIT_S = 5.0
STOP_COMMAND_TIMEOUT_S = 30.0
POLL_S = 0.05
_MAX_PATH = 259
_CREATE_NO_WINDOW = 0x08000000


class CaptureError(Exception):
    pass


def qpc():
    value = ctypes.c_longlong(0)
    ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    value = ctypes.c_longlong(0)
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest().upper()


def is_elevated():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def decode_console(data):
    """PresentMon's redirected console output: UTF-16LE with a byte order mark."""
    if data[:2] == b"\xff\xfe":
        return data[2:].decode("utf-16-le", errors="replace")
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", errors="replace")
    return data.decode("utf-8", errors="replace")


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _WintrustFileInfo(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD), ("pcwszFilePath", wintypes.LPCWSTR), ("hFile", wintypes.HANDLE),
                ("pgKnownSubject", ctypes.c_void_p)]


class _WintrustData(ctypes.Structure):
    _fields_ = [("cbStruct", wintypes.DWORD), ("pPolicyCallbackData", ctypes.c_void_p),
                ("pSIPClientData", ctypes.c_void_p), ("dwUIChoice", wintypes.DWORD),
                ("fdwRevocationChecks", wintypes.DWORD), ("dwUnionChoice", wintypes.DWORD),
                ("pFile", ctypes.POINTER(_WintrustFileInfo)), ("dwStateAction", wintypes.DWORD),
                ("hWVTStateData", wintypes.HANDLE), ("pwszURLReference", wintypes.LPCWSTR),
                ("dwProvFlags", wintypes.DWORD), ("dwUIContext", wintypes.DWORD),
                ("pSignatureSettings", ctypes.c_void_p)]


def authenticode_status(path):
    """WinVerifyTrust on a file: 0 means a valid Authenticode signature. No window, no network."""
    wintrust = ctypes.WinDLL("wintrust")
    wintrust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.POINTER(_Guid), ctypes.POINTER(_WintrustData)]
    wintrust.WinVerifyTrust.restype = ctypes.c_long
    # WINTRUST_ACTION_GENERIC_VERIFY_V2
    action = _Guid(0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))
    info = _WintrustFileInfo(ctypes.sizeof(_WintrustFileInfo), path, None, None)
    data = _WintrustData()
    data.cbStruct = ctypes.sizeof(_WintrustData)
    data.dwUIChoice = 2            # WTD_UI_NONE
    data.fdwRevocationChecks = 0   # WTD_REVOKE_NONE
    data.dwUnionChoice = 1         # WTD_CHOICE_FILE
    data.pFile = ctypes.pointer(info)
    data.dwStateAction = 1         # WTD_STATEACTION_VERIFY
    data.dwProvFlags = 0x1000 | 0x10   # WTD_CACHE_ONLY_URL_RETRIEVAL | WTD_REVOCATION_CHECK_NONE
    status = wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data))
    data.dwStateAction = 2         # WTD_STATEACTION_CLOSE
    wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data))
    return status & 0xFFFFFFFF


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def processes_with_image(image_path):
    """Ids of the running processes whose image path is exactly image_path."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    wanted = os.path.basename(image_path).lower()
    found = []
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)   # TH32CS_SNAPPROCESS
    if snapshot is None or snapshot == wintypes.HANDLE(-1).value:
        return found
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.szExeFile.lower() == wanted:
                handle = kernel32.OpenProcess(0x1000, False, entry.th32ProcessID)   # PROCESS_QUERY_LIMITED_INFORMATION
                if handle:
                    try:
                        size = wintypes.DWORD(32768)
                        buffer = ctypes.create_unicode_buffer(size.value)
                        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                            if _same_path(buffer.value, image_path):
                                found.append(entry.th32ProcessID)
                    finally:
                        kernel32.CloseHandle(handle)
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def leftovers(presentmon_exe, session=SESSION_NAME):
    """What a crashed run may have left: {"session": bool, "process_ids": [...]}. Changes nothing."""
    return {"session": etw.session_exists(session), "process_ids": processes_with_image(presentmon_exe)}


def _read_console_file(path):
    try:
        with open(path, "rb") as handle:
            return decode_console(handle.read()).replace("\r\n", "\n").strip()
    except OSError:
        return ""


class Capture:
    """One PresentMon capture of all processes with one exe name, into <run_dir>\\presentmon-frames.csv."""

    def __init__(self, presentmon_exe, expected_sha256, run_dir, process_name):
        self.exe = os.path.abspath(presentmon_exe)
        self.expected_sha256 = (expected_sha256 or "").strip().upper()
        self.run_dir = os.path.abspath(run_dir)
        self.process_name = process_name
        self.session = SESSION_NAME
        self.csv_path = os.path.join(self.run_dir, CSV_NAME)
        self.stdout_path = os.path.join(self.run_dir, STDOUT_NAME)
        self.stderr_path = os.path.join(self.run_dir, STDERR_NAME)
        self.qpc_started = None
        self._sha256 = None
        self._process = None
        self._record = None
        self._runner_pid = None

    def set_process_id(self, pid):
        """Note the runner's own process id; it goes into the session record for the reader."""
        self._runner_pid = pid

    @property
    def record(self):
        """The session record once stop() or abort() has ended the capture, else None."""
        return dict(self._record) if self._record is not None else None

    # ---- start (wrapper specification 13.2)

    def start(self):
        if self._process is not None or self._record is not None:
            raise CaptureError("this capture was already started")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", self.process_name or ""):
            raise CaptureError("process name %r is not a plain exe file name" % (self.process_name,))
        if not is_elevated():
            raise CaptureError("PresentMon needs an elevated (administrator) process")
        self._check_executable()
        self._check_output_path()
        self._remove_leftovers()
        os.makedirs(self.run_dir, exist_ok=True)
        if os.path.exists(self.csv_path):
            raise CaptureError("%s already exists; a capture is never written over an earlier one" % self.csv_path)
        command = [self.exe, "--process_name", self.process_name, "--output_file", self.csv_path,
                   "--v1_metrics", "--qpc_time", "--no_console_stats", "--session_name", self.session]
        with open(self.stdout_path, "wb") as out, open(self.stderr_path, "wb") as err:
            try:
                self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                                 cwd=self.run_dir, creationflags=_CREATE_NO_WINDOW)
            except OSError as error:
                raise CaptureError("PresentMon could not be started: %s" % error)
        deadline = time.monotonic() + SESSION_WAIT_S
        while not etw.session_exists(self.session):
            code = self._process.poll()
            if code is not None:
                self._process = None
                reason = {6: "the trace session could not be started (the session name is in use)",
                          1: "bad command line"}.get(code, "it ended at once")
                raise CaptureError("PresentMon exit code %d: %s. Its message: %s"
                                   % (code, reason, _read_console_file(self.stderr_path) or "(none)"))
            if time.monotonic() > deadline:
                self._force_down()
                self._process = None
                raise CaptureError("the trace session %s did not appear within %.0f s" % (self.session, SESSION_WAIT_S))
            time.sleep(POLL_S)
        self.qpc_started = qpc()

    def _check_executable(self):
        if not os.path.isfile(self.exe):
            raise CaptureError("PresentMon is not at %s" % self.exe)
        self._sha256 = file_sha256(self.exe)
        if self._sha256 != self.expected_sha256:
            raise CaptureError("%s has SHA-256 %s, expected %s: not the pinned PresentMon 2.6.1"
                               % (self.exe, self._sha256, self.expected_sha256 or "(none configured)"))
        status = authenticode_status(self.exe)
        if status != 0:
            raise CaptureError("%s has no valid Authenticode signature (WinVerifyTrust 0x%08X)" % (self.exe, status))

    def _check_output_path(self):
        # PresentMon gives no error when it cannot open its CSV; paths with spaces or beyond MAX_PATH are untested with it.
        path = self.csv_path
        if len(path) > _MAX_PATH or " " in path or not path.isascii():
            raise CaptureError("the capture path %r must be ASCII, without spaces and at most %d characters"
                               % (path, _MAX_PATH))

    def _run_stop_command(self):
        """Run the stop command once. Returns (exit code or None, its message text)."""
        command = [self.exe, "--session_name", self.session, "--terminate_existing_session"]
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  creationflags=_CREATE_NO_WINDOW, timeout=STOP_COMMAND_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return None, "the stop command did not return within %.0f s" % STOP_COMMAND_TIMEOUT_S
        except OSError as error:
            return None, "the stop command could not be started: %s" % error
        return done.returncode, decode_console(done.stderr).replace("\r\n", "\n").strip()

    def _remove_leftovers(self):
        code, message = self._run_stop_command()
        if code not in (STOP_EXIT_STOPPED, STOP_EXIT_NO_SESSION):
            raise CaptureError("clearing a leftover trace session failed (exit code %s): %s" % (code, message))
        deadline = time.monotonic() + LEFTOVER_WAIT_S
        while True:
            pids = processes_with_image(self.exe)
            if not pids:
                break
            if time.monotonic() > deadline:
                raise CaptureError("an earlier PresentMon started from %s is still running (process id %s); "
                                   "it is not ours to end" % (self.exe, ", ".join(str(pid) for pid in pids)))
            time.sleep(0.1)
        if etw.session_exists(self.session):
            etw.stop_session(self.session)
            if etw.session_exists(self.session):
                raise CaptureError("a trace session named %s exists and cannot be stopped" % self.session)

    # ---- stop (wrapper specification 13.3)

    def stop(self):
        """Stop the capture and return the session record. Trouble is recorded in it, not raised."""
        if self._record is not None:
            return dict(self._record)
        if self._process is None:
            raise CaptureError("stop() without a started capture")
        self._record = self._finish(EXIT_WAIT_S, aborted=False)
        return dict(self._record)

    def abort(self):
        """Best-effort stop for clean-up paths. Leaves no PresentMon and no session of ours behind; never raises."""
        try:
            if self._record is not None:
                return
            if self._process is None:
                self._stop_stray_session()
                return
            self._record = self._finish(ABORT_EXIT_WAIT_S, aborted=True)
        except Exception:
            self._force_down()

    def _finish(self, exit_wait_s, aborted):
        problems = []
        process = self._process
        counters = etw.query_session(self.session)   # must come before the stop: afterwards there is nothing to query
        qpc_stop = qpc()
        if not counters["exists"]:
            problems.append("the trace session was gone before the stop (status %d): the capture had ended by itself "
                            "and its loss counters could not be read" % counters["status"])
        stop_exit, stop_message = self._run_stop_command()
        if stop_exit == STOP_EXIT_NO_SESSION:
            problems.append("the stop command found no session (exit code 7): the capture had already ended by itself")
        elif stop_exit != STOP_EXIT_STOPPED:
            problems.append("the stop command failed (exit code %s): %s" % (stop_exit, stop_message))
        killed = False
        try:
            capture_exit = process.wait(timeout=exit_wait_s)
        except subprocess.TimeoutExpired:
            killed = True
            process.kill()
            try:
                capture_exit = process.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                capture_exit = None
            self._run_stop_command()
            problems.append("PresentMon did not exit within %.0f s after its session was stopped and was killed: "
                            "the CSV ends inside a row and the capture is invalid" % exit_wait_s)
        if not killed and capture_exit != 0:
            problems.append("PresentMon ended with exit code %s instead of 0" % capture_exit)
        if etw.session_exists(self.session):
            etw.stop_session(self.session)
            problems.append("the trace session was still there after the stop and was stopped directly")
        self._process = None
        stderr = _read_console_file(self.stderr_path)
        stdout = _read_console_file(self.stdout_path)
        if stderr:
            if "overflowed present events" in stderr:
                problems.append("PresentMon reports overflowed present events: frames were merged, the figures are wrong")
            elif "were lost" in stderr:
                problems.append("PresentMon reports lost trace events or buffers")
            else:
                problems.append("PresentMon wrote messages to stderr")
        if "Started recording." not in stdout:
            problems.append("PresentMon never said 'Started recording.'")
        lost = {"events_lost": COUNTER_NOT_READ, "buffers_lost": COUNTER_NOT_READ,
                "realtime_buffers_lost": COUNTER_NOT_READ, "buffers_written": COUNTER_NOT_READ}
        if counters["exists"]:
            lost = {"events_lost": counters["events_lost"], "buffers_lost": counters["log_buffers_lost"],
                    "realtime_buffers_lost": counters["realtime_buffers_lost"],
                    "buffers_written": counters["buffers_written"]}
            if lost["events_lost"] or lost["buffers_lost"] or lost["realtime_buffers_lost"]:
                problems.append("the trace session lost %d event(s), %d buffer(s) and %d real-time buffer(s): "
                                "presents may be missing from the capture"
                                % (lost["events_lost"], lost["buffers_lost"], lost["realtime_buffers_lost"]))
        csv_exists = os.path.isfile(self.csv_path)
        if not csv_exists:
            problems.append("no capture file: no process named %s presented a frame, or the output folder was wrong "
                            "(PresentMon reports neither)" % self.process_name)
        record = {
            "tool": TOOL, "exe": self.exe, "sha256": self._sha256, "signature": "valid",
            "session": self.session, "process_name": self.process_name, "csv": CSV_NAME,
            "capture_exit": capture_exit, "stop_exit": stop_exit,
        }
        record.update(lost)
        record.update({
            "stderr": stderr, "stdout": stdout, "csv_exists": csv_exists,
            "killed": killed, "aborted": aborted, "fake": False,
            "capture_process_id": process.pid, "runner_process_id": self._runner_pid,
            "qpc_started": self.qpc_started, "qpc_stop_requested": qpc_stop,
            "ok": not problems, "problems": problems,
        })
        return record

    def _stop_stray_session(self):
        """Without a capture of this object: remove a session of our name that an earlier process left."""
        if not etw.session_exists(self.session):
            return
        if os.path.isfile(self.exe):
            self._run_stop_command()
        if etw.session_exists(self.session):
            etw.stop_session(self.session)
        deadline = time.monotonic() + 3.0
        while processes_with_image(self.exe) and time.monotonic() < deadline:
            time.sleep(0.1)

    def _force_down(self):
        """Last resort when the orderly stop itself failed: end our own child and our own session."""
        try:
            if self._process is not None and self._process.poll() is None:
                self._run_stop_command()
                try:
                    self._process.wait(timeout=ABORT_EXIT_WAIT_S)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=10.0)
        except Exception:
            pass
        try:
            if etw.session_exists(self.session):
                etw.stop_session(self.session)
        except Exception:
            pass


class FakeCapture:
    """Stand-in for Capture when no game runs: writes synthetic frames in PresentMon's exact file format.

    The file covers the time between start() and stop() at about 30 presents a
    second, with stamps of the real performance counter and the process id
    given with set_process_id().
    """

    fps = 30.0
    jitter = 0.08          # each interval is drawn within +-8 % of the mean interval
    hitch_every = 97       # every 97th interval is 2.5 times as long
    hitch_factor = 2.5
    seed = 20261215

    def __init__(self, presentmon_exe, expected_sha256, run_dir, process_name):
        self.exe = presentmon_exe
        self.run_dir = os.path.abspath(run_dir)
        self.process_name = process_name
        self.csv_path = os.path.join(self.run_dir, CSV_NAME)
        self.qpc_started = None
        self._process_id = 0
        self._record = None

    def set_process_id(self, pid):
        self._process_id = int(pid)

    @property
    def record(self):
        return dict(self._record) if self._record is not None else None

    def start(self):
        if self.qpc_started is not None:
            raise CaptureError("this capture was already started")
        os.makedirs(self.run_dir, exist_ok=True)
        if os.path.exists(self.csv_path):
            raise CaptureError("%s already exists; a capture is never written over an earlier one" % self.csv_path)
        self.qpc_started = qpc()

    def stop(self):
        if self._record is not None:
            return dict(self._record)
        if self.qpc_started is None:
            raise CaptureError("stop() without a started capture")
        self._record = self._finish(aborted=False)
        return dict(self._record)

    def abort(self):
        try:
            if self._record is None and self.qpc_started is not None:
                self._record = self._finish(aborted=True)
        except Exception:
            pass

    def _finish(self, aborted):
        qpc_stop = qpc()
        rows = self._write(self.qpc_started, qpc_stop, qpc_hz())
        return {
            "tool": "FakeCapture (synthetic frames in the %s file format; not a measurement)" % TOOL,
            "exe": "", "sha256": "", "signature": "", "session": "", "process_name": self.process_name,
            "csv": CSV_NAME, "capture_exit": 0, "stop_exit": 0, "events_lost": 0, "buffers_lost": 0,
            "realtime_buffers_lost": 0, "buffers_written": 0, "stderr": "", "stdout": "Started recording.",
            "csv_exists": True, "killed": False, "aborted": aborted, "fake": True,
            "capture_process_id": None, "runner_process_id": self._process_id,
            "qpc_started": self.qpc_started, "qpc_stop_requested": qpc_stop, "rows": rows,
            "ok": True, "problems": [],
        }

    def _write(self, first_qpc, last_qpc, hz):
        generator = random.Random(self.seed)
        mean_ticks = hz / self.fps
        application = self.process_name or "fake.exe"
        prefix = "%s,%d,0x0000000123456780,DXGI,0,512,0," % (application, self._process_id)
        rows = 0
        stamp = first_qpc + int(mean_ticks)
        interval = int(mean_ticks)
        with open(self.csv_path, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write(CSV_HEADER + "\r\n")
            while stamp <= last_qpc:
                between_ms = interval * 1000.0 / hz
                in_present_ms = 0.2 + 0.2 * generator.random()
                gpu_ms = between_ms * 0.95
                handle.write("%s%.14f,%.14f,%.14f,1,Hardware: Independent Flip,%.14f,%.14f,%.14f,%.14f,%.14f,%.14f,%.14f,%d\r\n" % (
                    prefix, (stamp - first_qpc) / hz, in_present_ms, between_ms,
                    2.0, 3.0, between_ms, 0.0, -between_ms * 0.9, gpu_ms, 0.0, stamp))
                rows += 1
                factor = 1.0 + self.jitter * (2.0 * generator.random() - 1.0)
                if rows % self.hitch_every == 0:
                    factor *= self.hitch_factor
                interval = max(1, int(round(mean_ticks * factor)))
                stamp += interval
        return rows
