# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Rights of the processes rbench starts (design 2.4).

- run_elevated(): start one program elevated with ShellExecuteEx "runas" (the UAC prompt, attached to the app's
  window). The capture broker and the runners' "nvprofile" step use it. A declined prompt (error 1223) raises
  ElevationDeclined, so the caller can say so in plain words.
- open_program(): start a program that is no part of a run (a runner's launcher) as a double-click in Explorer does:
  Windows asks what it asks then, and rbench keeps no hold on it.
- spawn(): start a runner (or a build tool) with "standard" rights even when rbench itself runs elevated (a PC
  with UAC off, or "Run as administrator"): the child gets a SAFER "normal user" copy of the app's token, with
  the Administrators group deny-only and the integrity level lowered to Medium (CreateProcessAsUserW), as a
  runner started by a normal user on a default Windows would have. rights "inherit" gives the child the app's
  own token. Either way the child is created suspended, put into the given job object (kill-on-close) and
  only then resumed, so it never runs outside the job.
- integrity_level() and token_summary(): what a process's token says (for run.json and the tests).
"""
import ctypes
import ctypes.wintypes as wt
import msvcrt
import os
import subprocess

from rbench import winutil

ERROR_CANCELLED = 1223
RIGHTS = ("standard", "inherit")

_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SEE_MASK_NOASYNC = 0x00000100
_SEE_MASK_FLAG_NO_UI = 0x00000400
_SW_HIDE = 0
_SW_SHOWNORMAL = 1
_SAFER_SCOPEID_USER = 2
_SAFER_LEVELID_NORMALUSER = 0x20000
_SAFER_LEVEL_OPEN = 1
_SE_GROUP_INTEGRITY = 0x00000020
_TOKEN_INTEGRITY_LEVEL = 25
_MEDIUM_SID = "S-1-16-8192"
_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_STARTF_USESTDHANDLES = 0x00000100
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_DUPLICATE_SAME_ACCESS = 0x00000002
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_INFINITE = 0xFFFFFFFF
_STD_HANDLES = (-10, -11, -12)          # STD_INPUT_HANDLE, STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)


class ElevationDeclined(Exception):
    """The user answered the administrator prompt with No (ERROR_CANCELLED, 1223)."""


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
                ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
                ("hIconOrMonitor", wt.HANDLE), ("hProcess", wt.HANDLE)]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                ("hStdError", wt.HANDLE)]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD),
                ("dwThreadId", wt.DWORD)]


_shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
_shell32.ShellExecuteExW.restype = wt.BOOL
_ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
_ole32.CoInitializeEx.restype = ctypes.c_long
_kernel32.GetProcessId.argtypes = [wt.HANDLE]
_kernel32.GetProcessId.restype = wt.DWORD
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.GetCurrentProcess.restype = wt.HANDLE
_kernel32.GetStdHandle.argtypes = [wt.DWORD]
_kernel32.GetStdHandle.restype = wt.HANDLE
_kernel32.DuplicateHandle.argtypes = [wt.HANDLE, wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.HANDLE), wt.DWORD,
                                      wt.BOOL, wt.DWORD]
_kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD,
                                                        ctypes.POINTER(ctypes.c_size_t)]
_kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                                ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
_kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
_kernel32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD,
                                     ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p,
                                     ctypes.POINTER(_PROCESS_INFORMATION)]
_kernel32.ResumeThread.argtypes = [wt.HANDLE]
_kernel32.ResumeThread.restype = wt.DWORD
_kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
_kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
_advapi32.SaferCreateLevel.argtypes = [wt.DWORD, wt.DWORD, wt.DWORD, ctypes.POINTER(wt.HANDLE), ctypes.c_void_p]
_advapi32.SaferComputeTokenFromLevel.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.HANDLE), wt.DWORD,
                                                 ctypes.c_void_p]
_advapi32.SaferCloseLevel.argtypes = [wt.HANDLE]
_advapi32.SetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
_advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
_advapi32.CreateProcessAsUserW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                           wt.BOOL, wt.DWORD, ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p,
                                           ctypes.POINTER(_PROCESS_INFORMATION)]


# ---------------------------------------------------------------- elevated start (UAC prompt)

def _shell_execute(info):
    """ShellExecuteExW, separate so tests can stand in for it: returns (ok, last error)."""
    ok = bool(_shell32.ShellExecuteExW(ctypes.byref(info)))
    return ok, (0 if ok else ctypes.get_last_error())


def run_elevated(exe, args, owner_hwnd=None):
    """Start exe elevated ("runas"; one administrator prompt where UAC asks, owned by owner_hwnd), hidden.
    Returns the process handle (an int; close it with winutil.close_handle). Raises ElevationDeclined when the
    user says No, OSError for anything else. The elevated process gets no handles or environment from us
    (Windows builds it fresh), so everything it needs must be in args."""
    exe = os.path.abspath(exe)
    _ole32.CoInitializeEx(None, 0x2 | 0x4)       # COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE; may be set
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = _SEE_MASK_NOCLOSEPROCESS | _SEE_MASK_NOASYNC | _SEE_MASK_FLAG_NO_UI
    info.hwnd = owner_hwnd or None
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = subprocess.list2cmdline([str(arg) for arg in args])
    info.lpDirectory = os.path.dirname(exe)
    info.nShow = _SW_HIDE
    ok, error = _shell_execute(info)
    if not ok:
        if error == ERROR_CANCELLED:
            raise ElevationDeclined("the administrator prompt was declined")
        raise OSError(error, "the elevated start failed: %s" % ctypes.FormatError(error).strip(), exe)
    if not info.hProcess:
        raise OSError(0, "the elevated start returned no process", exe)
    return int(info.hProcess)


def open_program(exe, owner_hwnd=None):
    """Start exe as a double-click in Explorer does, in its own folder. Windows may ask before it (for administrator
    rights that the program demands, or because it was downloaded), in front of owner_hwnd. The program gets this
    process's environment and lives on when rbench ends: it is in no job, and nothing of it is kept here. Raises
    ElevationDeclined when a question was answered with no, OSError with Windows' error number for anything else.

    When rbench itself was started as administrator, the program would get these rights without a question: then it is
    started with the rights of a normal user. Where account control is off, every program has them."""
    folder = os.path.dirname(exe)
    if winutil.is_elevated() and winutil.elevation_type() == "full":
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("RBENCH_")}
        spawn([exe], env, folder, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL).close()
        return
    _ole32.CoInitializeEx(None, 0x2 | 0x4)       # as in run_elevated
    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = _SEE_MASK_NOASYNC
    info.hwnd = owner_hwnd or None
    info.lpFile = exe
    info.lpDirectory = folder
    info.nShow = _SW_SHOWNORMAL
    ok, error = _shell_execute(info)
    if error == ERROR_CANCELLED:
        raise ElevationDeclined("Windows' question was answered with no")
    if not ok:
        raise OSError(error, ctypes.FormatError(error).strip(), exe)


def process_id(handle):
    return _kernel32.GetProcessId(wt.HANDLE(int(handle)))


def wait_handle(handle, timeout_s):
    """The exit code once the process of that handle ends within timeout_s, else None."""
    milliseconds = _INFINITE if timeout_s is None else int(max(0.0, timeout_s) * 1000)
    if _kernel32.WaitForSingleObject(wt.HANDLE(int(handle)), milliseconds) != _WAIT_OBJECT_0:
        return None
    code = wt.DWORD()
    _kernel32.GetExitCodeProcess(wt.HANDLE(int(handle)), ctypes.byref(code))
    return code.value


# ---------------------------------------------------------------- tokens of other processes

def _process_token(pid):
    process = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not process:
        return None
    try:
        token = wt.HANDLE()
        if not _advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        return token
    finally:
        _kernel32.CloseHandle(process)


def integrity_level(pid):
    """"untrusted", "low", "medium", "high" or "system" for the process; "unknown" when its token cannot be
    read (an elevated process seen from an unelevated one, or a process that is gone)."""
    token = _process_token(pid)
    if token is None:
        return "unknown"
    try:
        return winutil.token_integrity(token) or "unknown"
    finally:
        _kernel32.CloseHandle(token)


def token_summary(pid):
    """{"integrity", "administrators": "enabled"|"deny_only"|"disabled"|"absent"|"unknown", "elevation_flag"}
    of a process's token."""
    token = _process_token(pid)
    if token is None:
        return {"integrity": "unknown", "administrators": "unknown", "elevation_flag": None}
    try:
        return {"integrity": winutil.token_integrity(token) or "unknown",
                "administrators": winutil.token_group_state(token) or "unknown",
                "elevation_flag": winutil.token_elevation_flag(token)}
    finally:
        _kernel32.CloseHandle(token)


# ---------------------------------------------------------------- standard-rights start

def standard_token():
    """A SAFER "normal user" copy of this process's token at Medium integrity: Administrators deny-only, the
    administrator privileges removed. The caller closes it."""
    level = wt.HANDLE()
    if not _advapi32.SaferCreateLevel(_SAFER_SCOPEID_USER, _SAFER_LEVELID_NORMALUSER, _SAFER_LEVEL_OPEN,
                                      ctypes.byref(level), None):
        raise OSError(ctypes.get_last_error(), "SaferCreateLevel failed")
    token = wt.HANDLE()
    try:
        if not _advapi32.SaferComputeTokenFromLevel(level, None, ctypes.byref(token), 0, None):
            raise OSError(ctypes.get_last_error(), "SaferComputeTokenFromLevel failed")
    finally:
        _advapi32.SaferCloseLevel(level)
    try:
        sid = winutil.sid_from_string(_MEDIUM_SID)
        label = winutil._SID_AND_ATTRIBUTES(ctypes.addressof(sid), _SE_GROUP_INTEGRITY)
        size = ctypes.sizeof(label) + len(sid)
        if not _advapi32.SetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, ctypes.byref(label), size):
            raise OSError(ctypes.get_last_error(), "the token's integrity level could not be set")
    except BaseException:
        _kernel32.CloseHandle(token)
        raise
    return token


class Process:
    """A started child, with the part of subprocess.Popen that rbench uses: pid, args, returncode, poll(),
    wait(timeout), kill(), terminate(), _handle (for winutil.assign_to_job), plus rights, token_integrity
    and in_job."""

    def __init__(self, args, pid, handle, rights, in_job):
        self.args = args
        self.pid = pid
        self._handle = handle
        self.rights = rights
        self.in_job = in_job
        self.returncode = None

    def poll(self):
        if self.returncode is None and self._handle:
            if _kernel32.WaitForSingleObject(wt.HANDLE(self._handle), 0) == _WAIT_OBJECT_0:
                code = wt.DWORD()
                _kernel32.GetExitCodeProcess(wt.HANDLE(self._handle), ctypes.byref(code))
                self.returncode = code.value
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is not None:
            return self.returncode
        milliseconds = _INFINITE if timeout is None else int(max(0.0, timeout) * 1000)
        if _kernel32.WaitForSingleObject(wt.HANDLE(self._handle), milliseconds) == _WAIT_TIMEOUT:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.poll()

    def terminate(self):
        if self.poll() is None:
            _kernel32.TerminateProcess(wt.HANDLE(self._handle), 1)

    kill = terminate

    def close(self):
        if self._handle:
            self.poll()
            _kernel32.CloseHandle(wt.HANDLE(self._handle))
            self._handle = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    @property
    def token_integrity(self):
        return integrity_level(self.pid)


def _std_handle(value, which, devnull, stdout_handle=None):
    """The OS handle for one of stdin/stdout/stderr given the way Popen takes it, or None."""
    if value is None:
        handle = _kernel32.GetStdHandle(_STD_HANDLES[which])
        return handle if handle and handle != _INVALID_HANDLE_VALUE else None
    if value == subprocess.DEVNULL:
        return devnull()
    if value == subprocess.STDOUT and which == 2:
        return stdout_handle
    if value == subprocess.PIPE:
        raise ValueError("spawn() writes the child's output to files, not to pipes")
    if isinstance(value, int):
        return msvcrt.get_osfhandle(value)
    if hasattr(value, "fileno"):
        return msvcrt.get_osfhandle(value.fileno())
    raise ValueError("unsupported stdin/stdout/stderr value %r" % (value,))


def _environment_block(env):
    if env is None:
        return None
    entries = sorted(("%s=%s" % (key, value) for key, value in env.items()), key=lambda text: text.upper())
    block = "\0".join(entries) + "\0\0"
    return ctypes.create_unicode_buffer(block, len(block))


def spawn(cmd, env, cwd, rights="standard", job=None, stdin=None, stdout=None, stderr=None, creationflags=0):
    """Start cmd (a list, or a command line) with env (dict, None = ours) in cwd, suspended; put it into job
    (when given; when that fails it is ended before it ran and OSError is raised) and resume it. rights "standard": when this process is elevated, the child gets a SAFER
    normal-user token at Medium integrity (CreateProcessAsUserW), else a plain CreateProcess (it already
    gets standard rights); "inherit": this process's own token. stdin/stdout/stderr as for subprocess.Popen
    (None, DEVNULL, a file object or descriptor; stderr may be STDOUT); only those handles are inherited.
    Returns a Process."""
    if rights not in RIGHTS:
        raise ValueError("rights must be one of %s, not %r" % (", ".join(RIGHTS), rights))
    line = cmd if isinstance(cmd, str) else subprocess.list2cmdline([str(part) for part in cmd])
    token = standard_token() if rights == "standard" and winutil.is_elevated() else None
    current = _kernel32.GetCurrentProcess()
    opened, duplicated = [], []
    devnull_box = []

    def devnull():
        if not devnull_box:
            fd = os.open(os.devnull, os.O_RDWR | os.O_BINARY)
            opened.append(fd)
            devnull_box.append(msvcrt.get_osfhandle(fd))
        return devnull_box[0]

    attributes = None
    try:
        raw = [_std_handle(stdin, 0, devnull)]
        raw.append(_std_handle(stdout, 1, devnull))
        raw.append(_std_handle(stderr, 2, devnull, stdout_handle=raw[1]))
        inheritable = {}
        for handle in raw:
            if handle and handle not in inheritable:
                copy = wt.HANDLE()
                if not _kernel32.DuplicateHandle(current, wt.HANDLE(handle), current, ctypes.byref(copy), 0, True,
                                                 _DUPLICATE_SAME_ACCESS):
                    raise OSError(ctypes.get_last_error(), "a standard handle could not be passed on")
                inheritable[handle] = copy.value
                duplicated.append(copy.value)
        info = _STARTUPINFOEXW()
        info.StartupInfo.cb = ctypes.sizeof(info)
        flags = int(creationflags) | _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT
        inherit = bool(duplicated)
        if duplicated:
            info.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            info.StartupInfo.hStdInput = inheritable.get(raw[0]) if raw[0] else None
            info.StartupInfo.hStdOutput = inheritable.get(raw[1]) if raw[1] else None
            info.StartupInfo.hStdError = inheritable.get(raw[2]) if raw[2] else None
            size = ctypes.c_size_t()
            _kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            if not _kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
                raise OSError(ctypes.get_last_error(), "InitializeProcThreadAttributeList failed")
            handle_list = (wt.HANDLE * len(duplicated))(*duplicated)
            if not _kernel32.UpdateProcThreadAttribute(attributes, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                       handle_list, ctypes.sizeof(handle_list), None, None):
                raise OSError(ctypes.get_last_error(), "UpdateProcThreadAttribute failed")
            info.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
            flags |= _EXTENDED_STARTUPINFO_PRESENT
        environment = _environment_block(env)
        command = ctypes.create_unicode_buffer(line)
        result = _PROCESS_INFORMATION()
        if token is not None:
            ok = _advapi32.CreateProcessAsUserW(token, None, command, None, None, inherit, flags, environment,
                                                cwd, ctypes.byref(info), ctypes.byref(result))
        else:
            ok = _kernel32.CreateProcessW(None, command, None, None, inherit, flags, environment, cwd,
                                          ctypes.byref(info), ctypes.byref(result))
        if not ok:
            error = ctypes.get_last_error()
            raise OSError(error, "the program could not be started: %s" % ctypes.FormatError(error).strip(), line)
        in_job = False
        if job:
            in_job = bool(_kernel32.AssignProcessToJobObject(wt.HANDLE(int(job)), result.hProcess))
            if not in_job:
                error = ctypes.get_last_error()
                _kernel32.TerminateProcess(result.hProcess, 1)
                _kernel32.CloseHandle(result.hThread)
                _kernel32.CloseHandle(result.hProcess)
                raise OSError(error, "the program could not be put into the job; it was not let run", line)
        _kernel32.ResumeThread(result.hThread)
        _kernel32.CloseHandle(result.hThread)
        return Process(cmd, result.dwProcessId, result.hProcess, rights, in_job)
    finally:
        if attributes is not None:
            _kernel32.DeleteProcThreadAttributeList(attributes)
        for handle in duplicated:
            _kernel32.CloseHandle(wt.HANDLE(handle))
        for fd in opened:
            os.close(fd)
        if token is not None:
            _kernel32.CloseHandle(token)
