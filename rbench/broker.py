# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The capture broker: the one part of rbench that runs elevated (rbench-capture.exe, design 2.4 and 7.3.7).

PresentMon needs administrator rights for its trace session; nothing else in rbench does. The app (unelevated)
makes a named pipe, starts this program with one UAC prompt per app session

    rbench-capture.exe --pipe \\\\.\\pipe\\rbench-capture-<32 hex> --parent <pid> --parent-created <filetime>

and asks it for captures. What the broker trusts and what it does not:
- it runs only as rbench-capture.exe; its PresentMon is <its own folder>\\tools\\PresentMon-2.6.1-x64.exe, checked
  against the pinned SHA-256 and Intel's Authenticode signature (held open while it starts): it never takes a
  path, an exe, a hash, a session name or a PresentMon switch from the app;
- the pipe's server must be the process named by --parent, with that creation time, and its image must be
  rbench.exe or rbench-cli.exe in the broker's own (administrator-owned) folder; anything else is refused
  (a source checkout's python then uses the "direct" backend from an elevated console);
- fixed commands only, every argument checked (capture_id [A-Za-z0-9-]{1,64}, process_name
  [A-Za-z0-9._-]{1,64}.exe); anything else is answered {"ok": false, "error": "refused"};
- PresentMon writes into %ProgramData%\\rbench\\capture\\<capture_id>\\ (administrators own it; no reparse point
  on the way); the app copies the files from there and then sends "release". Nobody but SYSTEM and Administrators
  may change these folders: each capture folder is made with its own protected access list (not inherited),
  a staging root that lets others write gets the protected list (an installer that only adds permissions
  leaves ProgramData's "Users may add files"), a parent that lets others delete or re-permission the root is
  refused, and a folder someone else owns is never emptied by the broker;
- it ends an active capture the orderly way (PresentMon's own stop, so the CSV is whole) when the app's process
  ends, when the pipe breaks, on "bye", and at the end of the Windows session (a hidden top-level window answers
  WM_QUERYENDSESSION and, on WM_ENDSESSION, stops the capture, tells the app {"event": "ended_by_session"}
  and exits); it exits by itself after 30 minutes without a capture.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid

import rbench
from rbench import pipe, presentmon, winutil

VERSION = rbench.__version__
OWN_IMAGE = "rbench-capture.exe"
ALLOWED_PARENTS = ("rbench.exe", "rbench-cli.exe")
PRESENTMON_RELATIVE = os.path.join("tools", presentmon.EXE_NAME)
IDLE_EXIT_S = 30 * 60
CONNECT_TIMEOUT_S = 30.0
POLL_S = 0.5
CAPTURE_ID_RX = re.compile(r"[A-Za-z0-9-]{1,64}")
PROCESS_NAME_RX = re.compile(r"[A-Za-z0-9._-]{1,64}\.exe", re.IGNORECASE)
COMMANDS = {"hello": (), "cleanup": (), "start": ("capture_id", "process_name"), "stop": ("capture_id",),
            "abort": ("capture_id",), "release": ("capture_id",), "bye": ()}
WINDOW_CLASS = "rbench-capture-session"
# Owner Administrators (an elevated token may name it; else an administrator's own account would own the folder
# and its unelevated processes could change its ACL); SYSTEM and Administrators full, Users read and execute.
STAGING_SDDL = "O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)"
LOG_MAX_BYTES = 1 << 20

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3
EXIT_PIPE = 4
EXIT_PARENT_GONE = 5
EXIT_INTERNAL = 6

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_OWNER_SECURITY_INFORMATION = 0x1
_DACL_SECURITY_INFORMATION = 0x4
_INHERIT_ONLY_ACE = 0x08
_ALLOWED_ACE_TYPES = (0x0, 0x9)            # ACCESS_ALLOWED_ACE, ACCESS_ALLOWED_CALLBACK_ACE: mask, then the SID
_DENIED_ACE_TYPES = (0x1, 0x6, 0xA, 0xC)
# Rights by which someone could change what an elevated process writes into a folder: add files or folders,
# write data, extended attributes or attributes (a reparse point), delete it or its children, change its
# permissions or owner, and the generic rights that include them.
_WRITE_RIGHTS = 0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000
# Rights on the parent by which someone could put another folder in the root's place.
_REPLACE_RIGHTS = 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000
_SE_FILE_OBJECT = 1
_FOLDERID_PROGRAM_DATA = "62AB5D82-FDC1-4DC3-A9DD-070D1D495D97"

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_ole32 = ctypes.WinDLL("ole32", use_last_error=True)

_kernel32.GetModuleFileNameW.argtypes = [wt.HMODULE, wt.LPWSTR, wt.DWORD]
_kernel32.GetModuleFileNameW.restype = wt.DWORD
_kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
_kernel32.GetModuleHandleW.restype = wt.HMODULE
_kernel32.GetLongPathNameW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD]
_kernel32.GetLongPathNameW.restype = wt.DWORD
_kernel32.GetFileAttributesW.argtypes = [wt.LPCWSTR]
_kernel32.GetFileAttributesW.restype = wt.DWORD
_kernel32.CreateDirectoryW.argtypes = [wt.LPCWSTR, ctypes.c_void_p]
_kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_advapi32.GetNamedSecurityInfoW.argtypes = [wt.LPCWSTR, ctypes.c_int, wt.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                            ctypes.POINTER(ctypes.c_void_p)]
_advapi32.GetNamedSecurityInfoW.restype = wt.DWORD
_advapi32.GetAce.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
_advapi32.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.BOOL),
                                                ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.BOOL)]
_advapi32.SetFileSecurityW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.c_void_p]
_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.ULONG)]
_shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wt.DWORD, wt.HANDLE, ctypes.POINTER(wt.LPWSTR)]
_shell32.SHGetKnownFolderPath.restype = ctypes.c_long
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", _WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


_user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.RegisterClassW.argtypes = [ctypes.POINTER(_WNDCLASSW)]
_user32.RegisterClassW.restype = wt.ATOM
_user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
_user32.CreateWindowExW.restype = wt.HWND
_user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
_user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
_user32.DestroyWindow.argtypes = [wt.HWND]
_user32.PostQuitMessage.argtypes = [ctypes.c_int]
_user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
_user32.FindWindowExW.restype = wt.HWND
_user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]


class Refused(Exception):
    """The broker will not serve this parent or this request."""


# ---------------------------------------------------------------- folders

def own_image():
    buffer = ctypes.create_unicode_buffer(32768)
    size = _kernel32.GetModuleFileNameW(None, buffer, 32768)
    return buffer.value if size else sys.executable


def program_data():
    """%ProgramData% from the Known Folder API (not from the environment)."""
    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(_FOLDERID_PROGRAM_DATA).bytes_le)
    text = wt.LPWSTR()
    code = _shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(text))
    if code != 0:
        raise OSError("SHGetKnownFolderPath(ProgramData) returned 0x%08X" % (code & 0xFFFFFFFF))
    try:
        return text.value
    finally:
        _ole32.CoTaskMemFree(text)


def default_staging_root():
    return os.path.join(program_data(), "rbench", "capture")


def default_log_path():
    return os.path.join(program_data(), "rbench", "logs", "broker.log")


def is_reparse_point(path):
    attributes = _kernel32.GetFileAttributesW(path)
    return attributes != _INVALID_FILE_ATTRIBUTES and bool(attributes & _FILE_ATTRIBUTE_REPARSE_POINT)


def reparse_points_on(path):
    """The components of path (from the drive on) that are junctions or symbolic links."""
    found = []
    path = os.path.abspath(path)
    drive, rest = os.path.splitdrive(path)
    current = drive + "\\"
    for part in [p for p in rest.split("\\") if p]:
        current = os.path.join(current, part)
        if os.path.lexists(current) and is_reparse_point(current):
            found.append(current)
    return found


def owner_sid(path):
    descriptor = ctypes.c_void_p()
    owner = ctypes.c_void_p()
    code = _advapi32.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _OWNER_SECURITY_INFORMATION, ctypes.byref(owner),
                                           None, None, None, ctypes.byref(descriptor))
    if code != 0:
        raise OSError(code, "the owner of %s cannot be read" % path)
    try:
        return winutil.sid_to_string(owner)
    finally:
        _kernel32.LocalFree(descriptor)


def _staging_descriptor():
    descriptor = ctypes.c_void_p()
    if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(STAGING_SDDL, 1, ctypes.byref(descriptor),
                                                                          None):
        raise OSError(ctypes.get_last_error(), "the staging folder's security descriptor could not be made")
    return descriptor


def _make_protected_dir(path, exist_ok=True):
    descriptor = _staging_descriptor()
    try:
        class _SA(ctypes.Structure):
            _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]
        attributes = _SA(ctypes.sizeof(_SA), descriptor, False)
        if not _kernel32.CreateDirectoryW(path, ctypes.byref(attributes)):
            error = ctypes.get_last_error()
            if error != 183 or not exist_ok:     # ERROR_ALREADY_EXISTS
                raise OSError(error, "the folder could not be made", path)
    finally:
        _kernel32.LocalFree(descriptor)


TRUSTED_OWNERS = ("S-1-5-32-544", "S-1-5-18")         # Administrators, SYSTEM


def loose_access(path, rights=_WRITE_RIGHTS):
    """The principals other than SYSTEM and Administrators that hold any of rights on folder path itself (entries
    that only pass to what is made inside are not counted), as SID strings; a folder without an access list (all
    rights for everyone) gives ["everyone"], an allowing entry rbench does not read gives "an entry of type N".
    Raises OSError when the access list cannot be read."""
    descriptor = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    code = _advapi32.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None,
                                           ctypes.byref(dacl), None, ctypes.byref(descriptor))
    if code != 0:
        raise OSError(code, "the permissions of %s cannot be read" % path)
    try:
        if not dacl.value:
            return ["everyone"]
        count = ctypes.cast(dacl.value + 4, ctypes.POINTER(wt.WORD))[0]       # ACL: revision, -, size, count
        found = []
        for index in range(count):
            ace = ctypes.c_void_p()
            if not _advapi32.GetAce(dacl, index, ctypes.byref(ace)):
                raise OSError(ctypes.get_last_error(), "the permissions of %s cannot be read" % path)
            header = ctypes.cast(ace, ctypes.POINTER(ctypes.c_ubyte))
            kind, flags = header[0], header[1]
            if kind in _DENIED_ACE_TYPES or flags & _INHERIT_ONLY_ACE:
                continue
            if kind not in _ALLOWED_ACE_TYPES:
                found.append("an entry of type %d" % kind)
                continue
            mask = ctypes.cast(ace.value + 4, ctypes.POINTER(wt.DWORD))[0]
            sid = winutil.sid_to_string(ctypes.c_void_p(ace.value + 8))
            if mask & rights and sid not in TRUSTED_OWNERS:
                found.append(sid or "an unreadable SID")
        return found
    finally:
        _kernel32.LocalFree(descriptor)


def protect(path):
    """Give folder path the protected access list of STAGING_SDDL (nothing inherited). Only path itself changes:
    what is inside keeps its own list (no walk through the folder, which could meet a link)."""
    descriptor = _staging_descriptor()
    try:
        if not _advapi32.SetFileSecurityW(path, _DACL_SECURITY_INFORMATION, descriptor):
            raise OSError(ctypes.get_last_error(), "the permissions of %s could not be set" % path)
    finally:
        _kernel32.LocalFree(descriptor)


def secure_folder(folder, log=None):
    """Make sure only SYSTEM and Administrators may change folder: no junction or link on its way, it and its parent
    owned by them (untrusted_reason), nobody else may delete or re-permission it through the parent; a folder others
    may write into gets the protected access list (logged). Raises Refused naming the problem, OSError when the
    permissions cannot be read or set."""
    reason = untrusted_reason(folder)
    if reason:
        raise Refused(reason)
    parent = os.path.dirname(folder)
    others = loose_access(parent, _REPLACE_RIGHTS)
    if others:
        raise Refused("%s lets %s delete or change what is in it" % (parent, ", ".join(others)))
    others = loose_access(folder)
    if others:
        protect(folder)
        if log is not None:
            log("%s let %s change it; it now has the protected permissions" % (folder, ", ".join(others)))
        still = loose_access(folder)
        if still:
            raise Refused("%s still lets %s change it" % (folder, ", ".join(still)))
    return folder


def make_capture_folder(path):
    """Make a capture's staging folder with its own protected access list (SYSTEM and Administrators full, Users
    read, nothing inherited from the root); it must not exist yet."""
    _make_protected_dir(path, exist_ok=False)


def untrusted_reason(folder):
    """Why an elevated process must not write into folder (a junction or link on its way, or the folder or its
    parent owned by someone other than Administrators or SYSTEM, who could swap its contents), or None."""
    links = reparse_points_on(folder)
    if links:
        return "%s has a junction or link on its way (%s)" % (folder, ", ".join(links))
    for path in (os.path.dirname(folder), folder):
        try:
            owner = owner_sid(path)
        except OSError as error:
            return str(error)
        if owner not in TRUSTED_OWNERS:
            return "%s is owned by %s, not by Administrators or SYSTEM" % (path, owner)
    return None


def make_folders(folder, protected=True):
    """Make folder and its parent when missing: with the protected ACL (SYSTEM and Administrators full, Users
    read) for the broker, plain (inheriting) for the tests' unelevated stand-in."""
    for path in (os.path.dirname(folder), folder):
        if not os.path.isdir(path):
            if protected:
                _make_protected_dir(path)
            else:
                os.makedirs(path, exist_ok=True)


def prepare_staging_root(root, check_owner=True, log=None):
    """Make sure the staging root exists (made with the protected ACL when missing), has no junction or link on
    its way, it and its parent are owned by Administrators or SYSTEM and only they may change it (secure_folder:
    a root others may write into gets the protected permissions, logged by log). Raises Refused naming the
    problem. check_owner False (tests only): plain folders, only the junction check."""
    root = os.path.abspath(root)
    links = reparse_points_on(root)
    if links:
        raise Refused("the staging folder %s has a junction or link on its way (%s)" % (root, ", ".join(links)))
    make_folders(root, protected=check_owner)
    links = reparse_points_on(root)
    if links:
        raise Refused("the staging folder %s has a junction or link on its way (%s)" % (root, ", ".join(links)))
    if check_owner:
        try:
            secure_folder(root, log)
        except Refused as error:
            raise Refused("the staging folder is not safe: %s" % error)
    return root


# ---------------------------------------------------------------- the parent

def open_parent(pid, created):
    """A SYNCHRONIZE handle to the parent, after checking its creation time; raises Refused."""
    handle = _kernel32.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        raise Refused("the parent process %s cannot be opened (error %d)" % (pid, ctypes.get_last_error()))
    times = [ctypes.c_uint64() for _ in range(4)]
    if not _kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]) or times[0].value != int(created):
        _kernel32.CloseHandle(handle)
        raise Refused("process %s is not the parent that started the broker (creation time differs)" % pid)
    return handle


def long_path(path):
    """path with every 8.3 short name spelled out (as it is when the file exists), else path."""
    buffer = ctypes.create_unicode_buffer(32768)
    size = _kernel32.GetLongPathNameW(path, buffer, 32768)
    return buffer.value if 0 < size < 32768 else path


def check_server(channel, parent_pid, install_dir, parents=ALLOWED_PARENTS):
    """The pipe's server must be the parent, and its image rbench.exe or rbench-cli.exe in install_dir (by full
    path, QueryFullProcessImageNameW)."""
    server = channel.server_pid()
    if server != int(parent_pid):
        raise Refused("the pipe's server is process %d, not the parent %s" % (server, parent_pid))
    image = winutil.process_image(server)
    allowed = [os.path.normcase(long_path(os.path.join(os.path.abspath(install_dir), name))) for name in parents]
    if not image or os.path.normcase(long_path(os.path.abspath(image))) not in allowed:
        raise Refused("the pipe's server runs %s, not %s of %s" % (image, " or ".join(parents), install_dir))
    return image


# ---------------------------------------------------------------- the log

class Log:
    """broker.log, one line per event. An elevated process writes it only into a folder that is safe for that
    (secure_folder); otherwise the broker runs without a log (self.disabled says why)."""

    def __init__(self, path, check_owner=True):
        self.path = path
        self.lock = threading.Lock()
        self.disabled = None
        if path:
            folder = os.path.dirname(os.path.abspath(path))
            notes = []
            try:
                make_folders(folder, protected=check_owner)
                if check_owner:
                    secure_folder(folder, notes.append)
            except (OSError, Refused) as error:
                self.disabled = str(error)
            if self.disabled:
                self.path = None
            for note in notes:
                self(note)

    def __call__(self, text):
        if not self.path:
            return
        line = "%s %d %s\n" % (winutil.utc_iso(micro=True), os.getpid(), text)
        with self.lock:
            try:
                if os.path.isfile(self.path) and os.path.getsize(self.path) > LOG_MAX_BYTES:
                    os.replace(self.path, self.path + ".1")
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                pass


# ---------------------------------------------------------------- requests

def check_request(message):
    """(command, arguments) of a valid request; raises Refused for anything else."""
    command = message.get("cmd")
    if not isinstance(command, str) or command not in COMMANDS:
        raise Refused("unknown command")
    allowed = {"id", "cmd"} | set(COMMANDS[command])
    if set(message) - allowed:
        raise Refused("unexpected fields")
    if "id" in message and (type(message["id"]) is not int or not 0 <= message["id"] < 2 ** 53):
        raise Refused("bad id")
    arguments = {}
    for name in COMMANDS[command]:
        value = message.get(name)
        rule = CAPTURE_ID_RX if name == "capture_id" else PROCESS_NAME_RX
        if not isinstance(value, str) or not rule.fullmatch(value):
            raise Refused("bad %s" % name)
        arguments[name] = value
    return command, arguments


class Broker:
    """The command loop. tool: how PresentMon is reached (presentmon.Tool of the install, or a stand-in in
    tests); staging_root: an administrator-owned folder (prepare_staging_root). protected: capture folders get
    their own protected access list, the root is checked again before each capture, and a folder in the root
    someone else owns is never emptied (False only for the tests' unelevated stand-in)."""

    def __init__(self, channel, tool, staging_root, log=None, parent_handle=None, idle_s=IDLE_EXIT_S,
                 session=presentmon.SESSION_NAME, protected=True):
        self.channel = channel
        self.protected = protected   # False only for the tests' unelevated stand-in: plain folders
        self.tool = tool
        self.staging_root = staging_root
        self.log = log or (lambda text: None)
        self.parent_handle = parent_handle
        self.idle_s = idle_s
        self.session = session
        self.lock = threading.RLock()
        self.capture = None          # the active presentmon.Capture
        self.capture_id = None
        self.finished = {}           # capture_id -> staging folder of a stopped capture not yet released
        self.last_activity = time.monotonic()
        self.exit_code = None
        self.window = None

    # ---- the loop

    def serve(self):
        """Answer requests until bye, the end of the pipe, the parent's end or the idle time. Returns the exit
        code."""
        watch = [self.parent_handle] if self.parent_handle else []
        while self.exit_code is None:
            try:
                message = self.channel.recv(timeout_s=POLL_S, watch=watch)
            except pipe.Interrupted:
                self.log("the app's process has ended")
                self._end_capture("the app's process ended")
                return EXIT_PARENT_GONE
            except pipe.PipeTimeout:
                with self.lock:
                    idle = self.capture is None and time.monotonic() - self.last_activity > self.idle_s
                if idle:
                    self.log("no capture for %.0f s: exiting" % self.idle_s)
                    return EXIT_OK
                continue
            except pipe.BadMessage as error:
                self.log("refused a line that is not a JSON object: %s" % error)
                self._reply(None, {"ok": False, "error": "refused"})
                continue
            except pipe.PipeError as error:
                self.log("the pipe failed: %s" % error)
                self._end_capture("the pipe failed")
                return EXIT_PIPE
            if message is None:
                if self._parent_ended(2.0):              # the pipe closes as the app's process is torn down
                    self.log("the app's process has ended")
                    self._end_capture("the app's process ended")
                    return EXIT_PARENT_GONE
                self.log("the app closed the pipe")
                self._end_capture("the app closed the pipe")
                return EXIT_OK
            reply = self.handle(message)
            self._reply(message.get("id") if type(message.get("id")) is int else None, reply)
            if message.get("cmd") == "bye" and reply.get("ok"):
                return EXIT_OK
        return self.exit_code

    def _parent_ended(self, wait_s):
        if not self.parent_handle:
            return False
        return _kernel32.WaitForSingleObject(self.parent_handle, int(wait_s * 1000)) == 0

    def _reply(self, request_id, reply):
        if request_id is not None:
            reply = dict(reply, id=request_id)
        try:
            self.channel.send(reply, timeout_s=10.0)
        except pipe.PipeError as error:
            self.log("a reply could not be sent: %s" % error)

    def handle(self, message):
        try:
            command, arguments = check_request(message)
        except Refused as error:
            self.log("refused a request: %s" % error)
            return {"ok": False, "error": "refused"}
        with self.lock:
            try:
                return getattr(self, "_cmd_" + command)(**arguments)
            except Refused as error:
                self.log("refused %s: %s" % (command, error))
                return {"ok": False, "error": "refused", "message": str(error)}
            except presentmon.CaptureError as error:
                self.log("%s failed: %s" % (command, error))
                return {"ok": False, "error": "failed", "message": str(error)}
            except Exception as error:
                self.log("%s failed unexpectedly: %s: %s" % (command, type(error).__name__, error))
                return {"ok": False, "error": "internal", "message": "%s: %s" % (type(error).__name__, error)}

    # ---- commands

    def _cmd_hello(self):
        return {"ok": True, "broker": VERSION, "pid": os.getpid(), "elevated": winutil.is_elevated(),
                "presentmon": self.tool.describe()}

    def _cmd_cleanup(self):
        if self.capture is not None:
            raise Refused("a capture is active")
        found = presentmon.remove_leftovers(self.tool, self.session)
        removed = self._remove_stale_staging()
        self.log("cleanup: %s, %d old staging folder(s) removed" % (found, removed))
        return {"ok": True, "found": {"processes": found["processes"], "session": found["session"]},
                "staging_removed": removed}

    def _cmd_start(self, capture_id, process_name):
        if self.capture is not None:
            raise Refused("a capture is active")
        for old in list(self.finished):
            self._release(old)
        staging = os.path.join(self.staging_root, capture_id)
        if reparse_points_on(staging):
            raise Refused("the staging folder has a junction or link on its way")
        if self.protected:
            try:
                secure_folder(self.staging_root, self.log)
            except OSError as error:
                raise Refused("the staging folder is not safe: %s" % error)
        if os.path.lexists(staging):
            reason = untrusted_reason(staging) if self.protected else None
            if reason:
                raise Refused("an old staging folder is left alone: %s" % reason)
            shutil.rmtree(staging)
        if self.protected:
            make_capture_folder(staging)
        else:
            os.makedirs(staging)
        capture = presentmon.Capture(None, None, staging, process_name, tool=self.tool, session=self.session)
        try:
            capture.start()
        except BaseException:
            capture.abort()
            shutil.rmtree(staging, ignore_errors=True)
            raise
        self.capture, self.capture_id = capture, capture_id
        self.last_activity = time.monotonic()
        self.log("capture %s of %s started (PresentMon process %s)" % (
            capture_id, process_name, capture._process.pid if capture._process else "?"))
        return {"ok": True, "qpc_started": capture.qpc_started, "staging": staging}

    def _active(self, capture_id):
        if self.capture is None or capture_id != self.capture_id:
            raise Refused("no active capture with that id")
        return self.capture

    def _files(self, staging):
        names = (presentmon.CSV_NAME, presentmon.STDOUT_NAME, presentmon.STDERR_NAME)
        return [name for name in names if os.path.isfile(os.path.join(staging, name))]

    def _finish(self, capture_id, how):
        capture = self._active(capture_id)
        record = capture.stop() if how == "stop" else (capture.abort() or capture.record)
        staging = capture.run_dir
        self.finished[capture_id] = staging
        self.capture = self.capture_id = None
        self.last_activity = time.monotonic()
        self.log("capture %s ended by %s: ok %s, problems %s" % (
            capture_id, how, record.get("ok") if record else None, (record or {}).get("problems")))
        return {"ok": True, "record": record, "files": self._files(staging), "staging": staging}

    def _cmd_stop(self, capture_id):
        return self._finish(capture_id, "stop")

    def _cmd_abort(self, capture_id):
        return self._finish(capture_id, "abort")

    def _release(self, capture_id):
        staging = self.finished.pop(capture_id)
        if not reparse_points_on(staging):
            shutil.rmtree(staging, ignore_errors=True)

    def _cmd_release(self, capture_id):
        if capture_id not in self.finished:
            raise Refused("no finished capture with that id")
        self._release(capture_id)
        return {"ok": True}

    def _cmd_bye(self):
        self.log("bye")
        self._end_capture("bye")
        return {"ok": True}

    def _remove_stale_staging(self):
        removed = 0
        try:
            names = os.listdir(self.staging_root)
        except OSError:
            return 0
        for name in names:
            path = os.path.join(self.staging_root, name)
            if name in self.finished or not CAPTURE_ID_RX.fullmatch(name) or not os.path.isdir(path):
                continue
            if is_reparse_point(path):
                continue
            reason = untrusted_reason(path) if self.protected else None
            if reason:
                self.log("cleanup: left %s alone: %s" % (name, reason))
                continue
            shutil.rmtree(path, ignore_errors=True)
            removed += 1
        return removed

    # ---- endings

    def _end_capture(self, why):
        """Abort an active capture the orderly way (never raises)."""
        with self.lock:
            if self.capture is None:
                return None
            capture, capture_id = self.capture, self.capture_id
            try:
                capture.abort()
            except Exception as error:
                self.log("abort of %s failed: %s" % (capture_id, error))
            self.finished[capture_id] = capture.run_dir
            self.capture = self.capture_id = None
            self.log("capture %s aborted: %s" % (capture_id, why))
            return capture.record

    def end_session(self):
        """WM_ENDSESSION: stop an active capture the orderly way (the CSV stays whole), tell the app, exit."""
        with self.lock:
            self.log("the Windows session is ending")
            if self.capture is not None:
                capture, capture_id = self.capture, self.capture_id
                try:
                    record = capture.stop()
                except Exception as error:
                    record = {"ok": False, "problems": ["the stop at the end of the session failed: %s" % error]}
                    capture.abort()
                record = dict(record, ended_by_session=True)
                self.finished[capture_id] = capture.run_dir
                self.capture = self.capture_id = None
                self.log("capture %s stopped at the end of the session" % capture_id)
                try:
                    self.channel.send({"event": "ended_by_session", "capture_id": capture_id, "record": record,
                                       "files": self._files(self.finished[capture_id]),
                                       "staging": self.finished[capture_id]}, timeout_s=1.0)
                except pipe.PipeError:
                    pass
            self.log("exit at the end of the session")
        os._exit(EXIT_OK)

    # ---- the hidden window

    def start_window(self):
        """A hidden top-level window (never shown) on a thread of its own: Windows sends the end-of-session
        messages only to top-level windows. Returns its handle."""
        ready = threading.Event()

        def procedure(hwnd, message, wparam, lparam):
            if message == WM_QUERYENDSESSION:
                return 1
            if message == WM_ENDSESSION:
                if wparam:
                    self.end_session()
                return 0
            if message == WM_DESTROY:
                _user32.PostQuitMessage(0)
                return 0
            return _user32.DefWindowProcW(hwnd, message, wparam, lparam)

        self._procedure = _WNDPROC(procedure)

        def loop():
            instance = _kernel32.GetModuleHandleW(None)
            cls = _WNDCLASSW()
            cls.lpfnWndProc = self._procedure
            cls.hInstance = instance
            cls.lpszClassName = WINDOW_CLASS
            _user32.RegisterClassW(ctypes.byref(cls))
            self.window = _user32.CreateWindowExW(0, WINDOW_CLASS, "rbench capture broker", 0, 0, 0, 0, 0, None,
                                                  None, instance, None)
            ready.set()
            message = wt.MSG()
            while _user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                _user32.TranslateMessage(ctypes.byref(message))
                _user32.DispatchMessageW(ctypes.byref(message))

        thread = threading.Thread(target=loop, name="broker-session-window", daemon=True)
        thread.start()
        ready.wait(5.0)
        return self.window


def find_session_window(pid):
    """The broker's hidden end-of-session window of process pid, or None."""
    hwnd = None
    while True:
        hwnd = _user32.FindWindowExW(None, hwnd, WINDOW_CLASS, None)
        if not hwnd:
            return None
        owner = wt.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == int(pid):
            return hwnd


# ---------------------------------------------------------------- entry

def parse_args(argv):
    """{"pipe", "parent", "parent_created"} from exactly the three switches; raises Refused."""
    values = {}
    names = {"--pipe": "pipe", "--parent": "parent", "--parent-created": "parent_created"}
    if len(argv) != 6:
        raise Refused("usage: rbench-capture.exe --pipe <name> --parent <pid> --parent-created <filetime>")
    for index in range(0, 6, 2):
        key = names.get(argv[index])
        if key is None or key in values:
            raise Refused("unexpected argument %r" % argv[index])
        values[key] = argv[index + 1]
    if not pipe.valid_name(values["pipe"]):
        raise Refused("bad pipe name")
    for key in ("parent", "parent_created"):
        if not re.fullmatch(r"[0-9]{1,20}", values[key]):
            raise Refused("bad %s" % key)
        values[key] = int(values[key])
    return values


def run(argv, install_dir, tool, staging_root, log_path, idle_s=IDLE_EXIT_S, check_owner=True, window=True,
        parents=ALLOWED_PARENTS):
    """Everything main() does after deciding where it is installed. main() passes the installed PresentMon, the
    ProgramData folders and the fixed parent names; tests pass a stand-in tool, temporary folders and, for
    the tests that are not about the parent check, the test interpreter as the parent."""
    log = Log(log_path, check_owner=check_owner)
    try:
        args = parse_args(argv)
    except Refused as error:
        log("refused to start: %s" % error)
        return EXIT_USAGE
    log("broker %s starting for parent %d" % (VERSION, args["parent"]))
    try:
        parent = open_parent(args["parent"], args["parent_created"])
    except Refused as error:
        log("refused: %s" % error)
        return EXIT_REFUSED
    try:
        try:
            staging_root = prepare_staging_root(staging_root, check_owner=check_owner, log=log)
        except (Refused, OSError) as error:
            log("refused: %s" % error)
            return EXIT_REFUSED
        try:
            channel = pipe.connect(args["pipe"], CONNECT_TIMEOUT_S)
        except (pipe.PipeError, ValueError) as error:
            log("the pipe could not be joined: %s" % error)
            return EXIT_PIPE
        try:
            try:
                image = check_server(channel, args["parent"], install_dir, parents)
            except (Refused, pipe.PipeError) as error:
                log("refused the pipe's server: %s" % error)
                return EXIT_REFUSED
            log("serving %s (process %d)" % (image, args["parent"]))
            broker = Broker(channel, tool, staging_root, log, parent, idle_s, protected=check_owner)
            if window:
                broker.start_window()
            try:
                code = broker.serve()
            except Exception as error:
                log("internal error: %s: %s" % (type(error).__name__, error))
                broker._end_capture("internal error")
                code = EXIT_INTERNAL
            log("exit %d" % code)
            return code
        finally:
            channel.close()
    finally:
        _kernel32.CloseHandle(parent)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    image = own_image()
    if os.path.basename(image).lower() != OWN_IMAGE:
        try:
            sys.stderr.write("the capture broker runs only as the installed %s\n" % OWN_IMAGE)
        except (AttributeError, OSError):
            pass
        return EXIT_REFUSED
    install_dir = os.path.dirname(os.path.abspath(image))
    tool = presentmon.Tool(os.path.join(install_dir, PRESENTMON_RELATIVE), presentmon.PINNED_SHA256)
    return run(argv, install_dir, tool, default_staging_root(), default_log_path())


if __name__ == "__main__":
    sys.exit(main())
