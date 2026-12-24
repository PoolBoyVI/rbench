# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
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

Capture reaches PresentMon through a Tool: the exe (checked against the pinned SHA-256 and its Authenticode
signature, and held open without write or delete sharing from the check until PresentMon has started), ETW
and the process list. Tests give it tests/fake_presentmon.py instead, so the same capture code runs without a
game, without PresentMon and without administrator rights. The capture backends (direct, broker, fake) are in
capture.py; the elevated broker (broker.py) runs this module's Capture with the bundled PresentMon.
"""
import ctypes
import hashlib
import msvcrt
import os
import random
import re
import subprocess
import threading
import time
from ctypes import wintypes

from rbench import etw

VERSION = "2.6.1"
TOOL = "PresentMon %s" % VERSION
EXE_NAME = "PresentMon-%s-x64.exe" % VERSION
# The public release file of PresentMon 2.6.1 (GameTechDev/PresentMon, GitHub's asset digest). The pin is a
# constant of the program, never a value of the user's settings: the elevated broker must not run another file.
PINNED_SHA256 = "809C339627136CB618B1C702A330045614D90BED42A9A4C74F0D817D8142845A"
PINNED_SIGNER = "Intel Corporation"
# One capture at a time on a PC; a fixed public name, so a session left by a crash is found and removed.
SESSION_NAME = "rbench_pm_frames"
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
# The capture must read Windows' trace events as fast as they come: what it cannot take in time is lost, and with
# it the frames. A game that keeps every core busy can starve a reader of normal priority, so it runs above it.
_HIGH_PRIORITY_CLASS = 0x00000080


class CaptureError(Exception):
    pass


def _full_speed(process):
    """Switch Windows' power-saving slowdown off for the started capture. True, False or None (not tried)."""
    try:
        from rbench import winutil
        return winutil.run_at_full_speed(process._handle)
    except Exception:
        return None


def _processor_share(capture_pid, runner_pid):
    """How the capture stood against the game for processor time: {"capture_cpu_s", "capture_priority",
    "runner_priority"}, each None when it cannot be read. A capture that lost events with next to no processor
    time was starved; one that used a lot was flooded."""
    found = {"capture_cpu_s": None, "capture_priority": None, "runner_priority": None}
    try:
        from rbench import winutil
        found["capture_cpu_s"] = winutil.process_cpu_seconds(capture_pid)
        found["capture_priority"] = winutil.process_priority(capture_pid)
        if runner_pid:
            found["runner_priority"] = winutil.process_priority(runner_pid)
    except Exception:
        pass
    return found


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
    """Administrators enabled in this process's token and a high integrity level (winutil.is_elevated)."""
    try:
        from rbench import winutil
        return winutil.is_elevated()
    except (ImportError, AttributeError, OSError):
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


def authenticode_status(path, handle=None):
    """WinVerifyTrust on a file (through handle when given, so the bytes checked are the ones held open):
    0 means a valid Authenticode signature. No window, no network."""
    wintrust = ctypes.WinDLL("wintrust")
    wintrust.WinVerifyTrust.argtypes = [wintypes.HWND, ctypes.POINTER(_Guid), ctypes.POINTER(_WintrustData)]
    wintrust.WinVerifyTrust.restype = ctypes.c_long
    # WINTRUST_ACTION_GENERIC_VERIFY_V2
    action = _Guid(0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))
    info = _WintrustFileInfo(ctypes.sizeof(_WintrustFileInfo), path, handle, None)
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


_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x00000001
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_NORMAL = 0x80


def _open_share_read(path):
    """A read handle to path that lets others read but neither write, rename nor delete it while it is open."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    handle = kernel32.CreateFileW(path, _GENERIC_READ, _FILE_SHARE_READ, None, _OPEN_EXISTING,
                                  _FILE_ATTRIBUTE_NORMAL, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "the file cannot be opened for the check", path)
    return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)


class Tool:
    """The real PresentMon: its exe, the ETW trace session and the process list. Capture uses nothing else,
    so a stand-in with the same methods (tests/fake_presentmon.py) runs the same capture code."""

    requires_elevation = True
    version = VERSION

    def __init__(self, exe, expected_sha256=PINNED_SHA256):
        self.exe = os.path.abspath(exe)
        self.expected_sha256 = (expected_sha256 or "").strip().upper()
        self._held = None

    def command(self, arguments):
        return [self.exe] + list(arguments)

    def verify(self):
        """Check the exe and keep it open (share read only) until release(): {"sha256", "signature"}.
        Raises CaptureError naming what is wrong."""
        self.release()
        if not os.path.isfile(self.exe):
            raise CaptureError("PresentMon is not at %s" % self.exe)
        try:
            fd = _open_share_read(self.exe)
        except OSError as error:
            raise CaptureError("PresentMon at %s cannot be opened for its check: %s" % (self.exe, error))
        try:
            digest = hashlib.sha256()
            os.lseek(fd, 0, os.SEEK_SET)
            for block in iter(lambda: os.read(fd, 1 << 20), b""):
                digest.update(block)
            sha256 = digest.hexdigest().upper()
            if sha256 != self.expected_sha256:
                raise CaptureError("%s has SHA-256 %s, expected %s: not the pinned PresentMon %s"
                                   % (self.exe, sha256, self.expected_sha256 or "(none configured)", VERSION))
            os.lseek(fd, 0, os.SEEK_SET)
            status = authenticode_status(self.exe, msvcrt.get_osfhandle(fd))
            if status != 0:
                raise CaptureError("%s has no valid Authenticode signature (WinVerifyTrust 0x%08X)"
                                   % (self.exe, status))
        except BaseException:
            os.close(fd)
            raise
        self._held = fd
        return {"sha256": sha256, "signature": "valid"}

    def release(self):
        if self._held is not None:
            try:
                os.close(self._held)
            except OSError:
                pass
            self._held = None

    def describe(self):
        """{"version", "sha256_ok", "signature": "valid" | "invalid" | "missing" | "not checked", "detail"}: the
        check of verify() as a report, never raising (for the broker's hello and capture.status)."""
        if not os.path.isfile(self.exe):
            return {"version": VERSION, "sha256_ok": False, "signature": "missing",
                    "detail": "PresentMon is not at %s" % self.exe}
        try:
            sha256 = file_sha256(self.exe)
        except OSError as error:
            return {"version": VERSION, "sha256_ok": False, "signature": "not checked", "detail": str(error)}
        if sha256 != self.expected_sha256:
            return {"version": VERSION, "sha256_ok": False, "signature": "not checked",
                    "detail": "SHA-256 %s is not the pinned %s" % (sha256, self.expected_sha256)}
        status = authenticode_status(self.exe)
        return {"version": VERSION, "sha256_ok": True, "signature": "valid" if status == 0 else "invalid",
                "detail": "" if status == 0 else "WinVerifyTrust 0x%08X" % status}

    def query_session(self, name):
        return etw.query_session(name)

    def session_exists(self, name):
        return self.query_session(name)["exists"]

    def stop_session(self, name):
        return etw.stop_session(name)

    def running(self):
        """Ids of the PresentMon processes started from this exe (by any process)."""
        return processes_with_image(self.exe)


def run_stop_command(tool, session=SESSION_NAME, timeout_s=None):
    """PresentMon's own stop of the named session, once. Returns (exit code or None, its message text)."""
    timeout_s = STOP_COMMAND_TIMEOUT_S if timeout_s is None else timeout_s
    command = tool.command(["--session_name", session, "--terminate_existing_session"])
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=_CREATE_NO_WINDOW, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return None, "the stop command did not return within %.0f s" % timeout_s
    except OSError as error:
        return None, "the stop command could not be started: %s" % error
    return done.returncode, decode_console(done.stderr).replace("\r\n", "\n").strip()


def remove_leftovers(tool, session=SESSION_NAME, wait_s=None):
    """End what a crashed capture left, in the safe order: PresentMon's stop command for our session, wait until
    no PresentMon of this exe runs (never killed: it is not ours to end), and only then stop a session that
    survived directly. Returns {"processes": n, "session": bool, "stop_exit": code} as found before; raises
    CaptureError when something stays."""
    wait_s = LEFTOVER_WAIT_S if wait_s is None else wait_s
    found = {"processes": len(tool.running()), "session": bool(tool.session_exists(session))}
    code, message = run_stop_command(tool, session)
    found["stop_exit"] = code
    if code not in (STOP_EXIT_STOPPED, STOP_EXIT_NO_SESSION):
        raise CaptureError("clearing a leftover trace session failed (exit code %s): %s" % (code, message))
    deadline = time.monotonic() + wait_s
    while True:
        pids = tool.running()
        if not pids:
            break
        if time.monotonic() > deadline:
            raise CaptureError("an earlier PresentMon started from %s is still running (process id %s); "
                               "it is not ours to end" % (tool.exe, ", ".join(str(pid) for pid in pids)))
        time.sleep(0.1)
    if tool.session_exists(session):
        tool.stop_session(session)
        if tool.session_exists(session):
            raise CaptureError("a trace session named %s exists and cannot be stopped" % session)
    return found


def _read_console_file(path):
    try:
        with open(path, "rb") as handle:
            return decode_console(handle.read()).replace("\r\n", "\n").strip()
    except OSError:
        return ""


class Capture:
    """One PresentMon capture of all processes with one exe name, into <run_dir>\\presentmon-frames.csv.

    tool: how PresentMon is reached (default: Tool(presentmon_exe, expected_sha256), the real one)."""

    backend = "direct"

    def __init__(self, presentmon_exe, expected_sha256, run_dir, process_name, tool=None, session=SESSION_NAME):
        self._tool = tool if tool is not None else Tool(presentmon_exe, expected_sha256)
        self.exe = self._tool.exe
        self.expected_sha256 = getattr(self._tool, "expected_sha256", "")
        self.run_dir = os.path.abspath(run_dir)
        self.process_name = process_name
        self.session = session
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

    def lost_so_far(self):
        """Trace events Windows has dropped for this capture so far, or None when that cannot be read now (no
        capture running, or the session cannot be asked). Reads only."""
        if self._process is None or self._record is not None:
            return None
        try:
            counters = self._tool.query_session(self.session)
        except Exception:
            return None
        lost = counters.get("events_lost") if counters.get("exists") else None
        return lost if isinstance(lost, int) and not isinstance(lost, bool) else None

    def bytes_so_far(self):
        """The size of the frame file now (0 before its first row: PresentMon makes the file with it), or None while
        nothing is recorded. PresentMon may hold the file for itself; its size can be asked for all the same."""
        if self._process is None or self._record is not None:
            return None
        try:
            return os.stat(self.csv_path).st_size
        except FileNotFoundError:
            return 0
        except OSError:
            return None

    # ---- start (wrapper specification 13.2)

    def start(self):
        if self._process is not None or self._record is not None:
            raise CaptureError("this capture was already started")
        if not re.fullmatch(r"[A-Za-z0-9._-]+", self.process_name or ""):
            raise CaptureError("process name %r is not a plain exe file name" % (self.process_name,))
        if getattr(self._tool, "requires_elevation", True) and not is_elevated():
            raise CaptureError("PresentMon needs an elevated (administrator) process")
        self._check_executable()
        try:
            self._check_output_path()
            self._remove_leftovers()
            os.makedirs(self.run_dir, exist_ok=True)
            if os.path.exists(self.csv_path):
                raise CaptureError("%s already exists; a capture is never written over an earlier one"
                                   % self.csv_path)
            command = self._tool.command(["--process_name", self.process_name, "--output_file", self.csv_path,
                                          "--v1_metrics", "--qpc_time", "--no_console_stats",
                                          "--session_name", self.session])
            with open(self.stdout_path, "wb") as out, open(self.stderr_path, "wb") as err:
                try:
                    self._process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                                     cwd=self.run_dir,
                                                     creationflags=_CREATE_NO_WINDOW | _HIGH_PRIORITY_CLASS)
                except OSError as error:
                    raise CaptureError("PresentMon could not be started: %s" % error)
                self._full_speed = _full_speed(self._process)
        finally:
            self._tool.release()        # held from the check until PresentMon runs (or the start failed)
        deadline = time.monotonic() + SESSION_WAIT_S
        while not self._tool.session_exists(self.session):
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
        checked = self._tool.verify()
        self._sha256 = checked["sha256"]
        self._signature = checked.get("signature", "valid")

    def _check_output_path(self):
        # PresentMon gives no error when it cannot open its CSV; paths with spaces or beyond MAX_PATH are untested with it.
        path = self.csv_path
        if len(path) > _MAX_PATH or " " in path or not path.isascii():
            raise CaptureError("the capture path %r must be ASCII, without spaces and at most %d characters"
                               % (path, _MAX_PATH))

    def _run_stop_command(self):
        """Run the stop command once. Returns (exit code or None, its message text)."""
        return run_stop_command(self._tool, self.session)

    def _remove_leftovers(self):
        return remove_leftovers(self._tool, self.session)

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
        counters = self._tool.query_session(self.session)   # before the stop: afterwards there is nothing to query
        qpc_stop = qpc()
        share = _processor_share(process.pid, self._runner_pid)   # before the stop: afterwards it is gone
        share["capture_full_speed"] = getattr(self, "_full_speed", None)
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
        if self._tool.session_exists(self.session):
            self._tool.stop_session(self.session)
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
            "tool": TOOL, "backend": self.backend, "exe": self.exe, "sha256": self._sha256,
            "signature": getattr(self, "_signature", "valid"),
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
        record.update(share)
        return record

    def _stop_stray_session(self):
        """Without a capture of this object: remove a session of our name that an earlier process left."""
        if not self._tool.session_exists(self.session):
            return
        if os.path.isfile(self.exe):
            self._run_stop_command()
        if self._tool.session_exists(self.session):
            self._tool.stop_session(self.session)
        deadline = time.monotonic() + 3.0
        while self._tool.running() and time.monotonic() < deadline:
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
            if self._tool.session_exists(self.session):
                self._tool.stop_session(self.session)
        except Exception:
            pass


class FakeCapture:
    """Stand-in for Capture when no game runs: writes synthetic frames in PresentMon's exact file format.

    The file covers the time between start() and stop() at about 30 presents a
    second, with stamps of the real performance counter and the process id
    given with set_process_id().
    """

    backend = "fake"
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
        if not re.fullmatch(r"[A-Za-z0-9._-]+", self.process_name or ""):
            raise CaptureError("process name %r is not a plain exe file name" % (self.process_name,))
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
            "backend": self.backend,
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


class GrowingFakeCapture(FakeCapture):
    """FakeCapture whose file grows while the capture runs, as PresentMon's does, so that the live view's reader
    (advtail.py) can be seen and tested without a game. A thread writes the rows whose moment has come, a few
    times a second, in whole blocks of BLOCK_BYTES as a C stream hands them over (so the file's end usually stands
    inside a row); the stop writes the rest. The file is made with its first rows, as PresentMon makes its file,
    and no row is written before set_process_id has told the runner's process id, which stands in every row. For
    the same start and stop marks the finished file is byte for byte the file FakeCapture writes. capture.open
    gives it in fake mode when RBENCH_FAKE_GROW is 1; FakeCapture itself stays as it is."""

    grows = True                # advlive.py: this practice capture's file can be read while it is written
    step_s = 0.1
    BLOCK_BYTES = 4096

    def __init__(self, presentmon_exe, expected_sha256, run_dir, process_name):
        FakeCapture.__init__(self, presentmon_exe, expected_sha256, run_dir, process_name)
        self._thread = None
        self._handle = None

    def start(self):
        FakeCapture.start(self)
        self._hz = qpc_hz()
        self._rows = 0
        # What a C stream would hold: the header first, then the rows; whole blocks go to the file.
        self._pending = bytearray(b"\xef\xbb\xbf" + CSV_HEADER.encode("ascii") + b"\r\n")
        self._generator = random.Random(self.seed)
        self._interval = int(self._hz / self.fps)
        self._stamp = self.qpc_started + self._interval
        self._ending = threading.Event()
        self._thread = threading.Thread(target=self._work, name="rbench-fake-capture", daemon=True)
        self._thread.start()

    def bytes_so_far(self):
        """The size of the frame file now (0 before its first rows), or None while nothing is recorded: what
        Capture.bytes_so_far gives, so that the supervisor's looks at the file work in fake mode too."""
        if self.qpc_started is None or self._record is not None:
            return None
        try:
            return os.stat(self.csv_path).st_size
        except FileNotFoundError:
            return 0
        except OSError:
            return None

    def _work(self):
        while not self._ending.wait(self.step_s):
            try:
                self._tick()
            except OSError:
                return                      # the stop writes the rest, or says why it cannot

    def _tick(self):
        """The rows whose moment has come; none before the runner is known: its process id stands in every row."""
        if self._process_id:
            self._write_until(qpc(), whole_blocks=True)

    def _write_until(self, last_qpc, whole_blocks):
        """The rows up to last_qpc, by FakeCapture._write's own arithmetic. whole_blocks: only whole blocks reach
        the file now, the rest waits."""
        hz, mean_ticks = self._hz, self._hz / self.fps
        prefix = "%s,%d,0x0000000123456780,DXGI,0,512,0," % (self.process_name or "fake.exe", self._process_id)
        while self._stamp <= last_qpc:
            between_ms = self._interval * 1000.0 / hz
            in_present_ms = 0.2 + 0.2 * self._generator.random()
            gpu_ms = between_ms * 0.95
            self._pending += (
                "%s%.14f,%.14f,%.14f,1,Hardware: Independent Flip,%.14f,%.14f,%.14f,%.14f,%.14f,%.14f,%.14f,%d\r\n" % (
                    prefix, (self._stamp - self.qpc_started) / hz, in_present_ms, between_ms,
                    2.0, 3.0, between_ms, 0.0, -between_ms * 0.9, gpu_ms, 0.0, self._stamp)).encode("ascii")
            self._rows += 1
            factor = 1.0 + self.jitter * (2.0 * self._generator.random() - 1.0)
            if self._rows % self.hitch_every == 0:
                factor *= self.hitch_factor
            self._interval = max(1, int(round(mean_ticks * factor)))
            self._stamp += self._interval
        count = len(self._pending)
        if whole_blocks:
            count -= count % self.BLOCK_BYTES
            if not count or not self._rows:
                return
        if self._handle is None:
            self._handle = open(self.csv_path, "wb", buffering=0)
        while count > 0:
            done = self._handle.write(self._pending[:count])    # a raw write may take less than it is given
            del self._pending[:done]
            count -= done

    def _finish(self, aborted):
        self._ending.set()                  # before the stop mark is read: no row may be later than it
        self._thread.join(5.0)
        return FakeCapture._finish(self, aborted)

    def _write(self, first_qpc, last_qpc, hz):
        self._write_until(last_qpc, whole_blocks=False)
        self._handle.close()
        return self._rows
