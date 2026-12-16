# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The named pipe between rbench (unelevated, the server) and its elevated capture broker (the client).

One UTF-8 JSON object per line. The rules (design 2.4 and 7.3.7):
- the app creates \\\\.\\pipe\\rbench-capture-<32 random hex digits> BEFORE it starts the broker, with
  FILE_FLAG_FIRST_PIPE_INSTANCE (a name somebody else holds is never joined), one instance,
  PIPE_REJECT_REMOTE_CLIENTS and an explicit DACL: SYSTEM, Administrators and the user's own SID (so a broker
  that runs under another administrator account can still connect);
- both ends check the process at the other end: the server compares GetNamedPipeClientProcessId with the
  broker it started, the broker compares GetNamedPipeServerProcessId with its --parent (broker.py);
- the elevated client opens the pipe with SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, so the unelevated
  server can learn who connected but can never impersonate the administrator's token;
- every read and write has a time limit (overlapped I/O) and can watch other handles (for example the other
  process), so neither side can hang the other.
"""
import ctypes
import ctypes.wintypes as wt
import json
import re
import secrets
import threading
import time

PREFIX = "\\\\.\\pipe\\rbench-capture-"
NAME_RX = re.compile(r"\\\\\.\\pipe\\rbench-capture-[0-9a-f]{32}")
MAX_LINE = 4 << 20
BUFFER = 65536

_PIPE_ACCESS_DUPLEX = 0x00000003
_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_FILE_FLAG_OVERLAPPED = 0x40000000
_PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_OPEN_EXISTING = 3
_SECURITY_SQOS_PRESENT = 0x00100000
_SECURITY_IDENTIFICATION = 0x00010000
_ERROR_FILE_NOT_FOUND = 2
_ERROR_ACCESS_DENIED = 5
_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_BUSY = 231
_ERROR_NO_DATA = 232
_ERROR_PIPE_NOT_CONNECTED = 233
_ERROR_PIPE_CONNECTED = 535
_ERROR_OPERATION_ABORTED = 995
_ERROR_IO_PENDING = 997
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_WAIT_FAILED = 0xFFFFFFFF
_INFINITE = 0xFFFFFFFF
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_EOF_ERRORS = (_ERROR_BROKEN_PIPE, _ERROR_PIPE_NOT_CONNECTED, _ERROR_NO_DATA)

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t), ("Offset", wt.DWORD),
                ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]


_kernel32.CreateNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
                                       ctypes.POINTER(_SECURITY_ATTRIBUTES)]
_kernel32.CreateNamedPipeW.restype = wt.HANDLE
_kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
_kernel32.CreateFileW.restype = wt.HANDLE
_kernel32.ConnectNamedPipe.argtypes = [wt.HANDLE, ctypes.POINTER(_OVERLAPPED)]
_kernel32.DisconnectNamedPipe.argtypes = [wt.HANDLE]
_kernel32.WaitNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD]
_kernel32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                               ctypes.POINTER(_OVERLAPPED)]
_kernel32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                ctypes.POINTER(_OVERLAPPED)]
_kernel32.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.POINTER(_OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
_kernel32.CancelIoEx.argtypes = [wt.HANDLE, ctypes.POINTER(_OVERLAPPED)]
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
_kernel32.CreateEventW.restype = wt.HANDLE
_kernel32.ResetEvent.argtypes = [wt.HANDLE]
_kernel32.WaitForMultipleObjects.argtypes = [wt.DWORD, ctypes.POINTER(wt.HANDLE), wt.BOOL, wt.DWORD]
_kernel32.WaitForMultipleObjects.restype = wt.DWORD
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.GetNamedPipeClientProcessId.argtypes = [wt.HANDLE, ctypes.POINTER(wt.ULONG)]
_kernel32.GetNamedPipeServerProcessId.argtypes = [wt.HANDLE, ctypes.POINTER(wt.ULONG)]
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p
_kernel32.GetCurrentProcess.restype = wt.HANDLE
_advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.ULONG)]
_advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
_advapi32.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                          ctypes.POINTER(wt.DWORD)]
_advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]


class PipeError(OSError):
    """The pipe failed: it could not be made, joined, read or written."""


class PipeTimeout(PipeError):
    """Nothing came (or could be sent) within the time limit."""


class PeerRefused(PipeError):
    """The process at the other end is not the one expected."""


class Interrupted(PipeError):
    """A watched handle was signalled while waiting; .index is its position in `watch`."""

    def __init__(self, index, message="a watched handle was signalled"):
        super().__init__(message)
        self.index = index


class BadMessage(ValueError):
    """A line that is not one JSON object (the broker answers it with a refusal)."""


def new_name():
    return PREFIX + secrets.token_hex(16)


def valid_name(name):
    return isinstance(name, str) and bool(NAME_RX.fullmatch(name))


def user_sid():
    """The string SID of the user this process runs as."""
    token = wt.HANDLE()
    if not _advapi32.OpenProcessToken(_kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise PipeError(ctypes.get_last_error(), "OpenProcessToken failed")
    try:
        size = wt.DWORD()
        _advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))       # TokenUser
        buffer = ctypes.create_string_buffer(size.value)
        if not _advapi32.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
            raise PipeError(ctypes.get_last_error(), "GetTokenInformation(TokenUser) failed")
        sid = ctypes.c_void_p.from_buffer(buffer).value
        text = wt.LPWSTR()
        if not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise PipeError(ctypes.get_last_error(), "ConvertSidToStringSidW failed")
        try:
            return text.value
        finally:
            _kernel32.LocalFree(text)
    finally:
        _kernel32.CloseHandle(token)


def pipe_sddl(sid=None):
    """Protected DACL: full access for SYSTEM, Administrators and the user (nobody else, no inheritance)."""
    return "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;%s)" % (sid or user_sid())


def _event():
    handle = _kernel32.CreateEventW(None, True, False, None)
    if not handle:
        raise PipeError(ctypes.get_last_error(), "CreateEventW failed")
    return handle


def _wait(event, timeout_s, watch):
    """Wait for event or one of the watched handles. Returns None (event), "timeout" or the watch index."""
    handles = (wt.HANDLE * (1 + len(watch)))(event, *[wt.HANDLE(int(h)) for h in watch])
    milliseconds = _INFINITE if timeout_s is None else int(max(0.0, timeout_s) * 1000)
    code = _kernel32.WaitForMultipleObjects(len(handles), handles, False, milliseconds)
    if code == _WAIT_OBJECT_0:
        return None
    if code == _WAIT_TIMEOUT:
        return "timeout"
    if _WAIT_OBJECT_0 < code < _WAIT_OBJECT_0 + len(handles):
        return code - _WAIT_OBJECT_0 - 1
    raise PipeError(ctypes.get_last_error(), "WaitForMultipleObjects failed")


class Channel:
    """One connected end of the pipe. Reads and writes are each serialised; a read and a write may overlap."""

    def __init__(self, handle, role):
        self.handle = handle
        self.role = role                     # "server" (the app) or "client" (the broker)
        self._buffer = b""
        self._read_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._read_event = _event()
        self._write_event = _event()
        self.closed = False

    # ---- peer

    def client_pid(self):
        value = wt.ULONG()
        if not _kernel32.GetNamedPipeClientProcessId(self.handle, ctypes.byref(value)):
            raise PipeError(ctypes.get_last_error(), "GetNamedPipeClientProcessId failed")
        return value.value

    def server_pid(self):
        value = wt.ULONG()
        if not _kernel32.GetNamedPipeServerProcessId(self.handle, ctypes.byref(value)):
            raise PipeError(ctypes.get_last_error(), "GetNamedPipeServerProcessId failed")
        return value.value

    # ---- raw I/O

    def _io(self, function, buffer, size, event, timeout_s, watch, what):
        """One overlapped ReadFile/WriteFile. Returns the byte count; 0 with EOF for a read on a closed pipe."""
        overlapped = _OVERLAPPED()
        overlapped.hEvent = event
        _kernel32.ResetEvent(event)
        done = wt.DWORD()
        if not function(self.handle, buffer, size, None, ctypes.byref(overlapped)):
            error = ctypes.get_last_error()
            if error in _EOF_ERRORS:
                return None
            if error != _ERROR_IO_PENDING:
                raise PipeError(error, "%s failed" % what)
            outcome = _wait(event, timeout_s, watch)
            if outcome is not None:
                _kernel32.CancelIoEx(self.handle, ctypes.byref(overlapped))
                if _kernel32.GetOverlappedResult(self.handle, ctypes.byref(overlapped), ctypes.byref(done), True):
                    if done.value:
                        return done.value        # it completed in the same moment: keep what came
                if outcome == "timeout":
                    raise PipeTimeout("%s: nothing within %.1f s" % (what, timeout_s))
                raise Interrupted(outcome)
        if not _kernel32.GetOverlappedResult(self.handle, ctypes.byref(overlapped), ctypes.byref(done), True):
            error = ctypes.get_last_error()
            if error in _EOF_ERRORS:
                return None
            raise PipeError(error, "%s failed" % what)
        return done.value

    def send_bytes(self, data, timeout_s=10.0, watch=()):
        with self._write_lock:
            if self.closed:
                raise PipeError("the pipe is closed")
            view = memoryview(data)
            while view:
                chunk = ctypes.create_string_buffer(bytes(view[:BUFFER]), min(len(view), BUFFER))
                count = self._io(_kernel32.WriteFile, chunk, len(chunk), self._write_event, timeout_s, watch,
                                 "WriteFile")
                if count is None:
                    raise PipeError(_ERROR_BROKEN_PIPE, "the other end closed the pipe")
                view = view[count:]

    def recv_line(self, timeout_s=None, watch=()):
        """The next line (bytes, without its newline), or None at the end of the pipe."""
        with self._read_lock:
            deadline = None if timeout_s is None else time.monotonic() + timeout_s
            while b"\n" not in self._buffer:
                if len(self._buffer) > MAX_LINE:
                    raise PipeError("a line longer than %d bytes" % MAX_LINE)
                if self.closed:
                    return None
                left = None if deadline is None else max(0.0, deadline - time.monotonic())
                chunk = ctypes.create_string_buffer(BUFFER)
                count = self._io(_kernel32.ReadFile, chunk, BUFFER, self._read_event, left, watch, "ReadFile")
                if count is None:
                    return None
                self._buffer += chunk.raw[:count]
            line, _, self._buffer = self._buffer.partition(b"\n")
            return line.rstrip(b"\r")

    # ---- messages

    def send(self, message, timeout_s=10.0, watch=()):
        data = json.dumps(message, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"
        self.send_bytes(data, timeout_s, watch)

    def recv(self, timeout_s=None, watch=()):
        """The next message (a dict), or None at the end of the pipe. Raises BadMessage for a line that is not
        one JSON object, PipeTimeout, Interrupted."""
        line = self.recv_line(timeout_s, watch)
        if line is None:
            return None
        try:
            message = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise BadMessage("not JSON: %r" % line[:200])
        if not isinstance(message, dict):
            raise BadMessage("not a JSON object: %r" % line[:200])
        return message

    def close(self):
        if self.closed:
            return
        self.closed = True
        for handle in (self.handle, self._read_event, self._write_event):
            if handle:
                _kernel32.CloseHandle(handle)


class Server:
    """The app's end: makes the pipe (first instance, one instance, local clients only, explicit DACL)."""

    def __init__(self, name=None, sddl=None):
        self.name = name or new_name()
        if not valid_name(self.name):
            raise ValueError("pipe name %r is not \\\\.\\pipe\\rbench-capture-<32 hex digits>" % self.name)
        descriptor = ctypes.c_void_p()
        if not _advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl or pipe_sddl(), 1,
                                                                               ctypes.byref(descriptor), None):
            raise PipeError(ctypes.get_last_error(), "the pipe's security descriptor could not be made")
        try:
            attributes = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), descriptor, False)
            handle = _kernel32.CreateNamedPipeW(
                self.name, _PIPE_ACCESS_DUPLEX | _FILE_FLAG_FIRST_PIPE_INSTANCE | _FILE_FLAG_OVERLAPPED,
                _PIPE_REJECT_REMOTE_CLIENTS, 1, BUFFER, BUFFER, 0, ctypes.byref(attributes))
        finally:
            _kernel32.LocalFree(descriptor)
        if not handle or handle == _INVALID_HANDLE_VALUE:
            raise PipeError(ctypes.get_last_error(), "the pipe %s could not be made" % self.name)
        self._channel = Channel(handle, "server")
        self.refused = []

    def accept(self, timeout_s, expected_pid=None, watch=()):
        """Wait for the client. A client whose process id is not expected_pid is disconnected and recorded in
        .refused, and the wait goes on; at the time limit PeerRefused (someone else came) or PipeTimeout.
        Returns the Channel."""
        deadline = time.monotonic() + timeout_s
        channel = self._channel
        while True:
            overlapped = _OVERLAPPED()
            overlapped.hEvent = channel._read_event
            _kernel32.ResetEvent(channel._read_event)
            connected = bool(_kernel32.ConnectNamedPipe(channel.handle, ctypes.byref(overlapped)))
            if not connected:
                error = ctypes.get_last_error()
                if error == _ERROR_PIPE_CONNECTED:
                    connected = True
                elif error != _ERROR_IO_PENDING:
                    raise PipeError(error, "ConnectNamedPipe failed")
            if not connected:
                outcome = _wait(channel._read_event, max(0.0, deadline - time.monotonic()), watch)
                if outcome is not None:
                    _kernel32.CancelIoEx(channel.handle, ctypes.byref(overlapped))
                    done = wt.DWORD()
                    if not _kernel32.GetOverlappedResult(channel.handle, ctypes.byref(overlapped),
                                                         ctypes.byref(done), True):
                        if outcome == "timeout":
                            if self.refused:
                                raise PeerRefused("only refused clients connected (process ids %s)"
                                                  % ", ".join(str(pid) for pid in self.refused))
                            raise PipeTimeout("no client within %.1f s" % timeout_s)
                        raise Interrupted(outcome)
            pid = channel.client_pid()
            if expected_pid is None or pid == int(expected_pid):
                return channel
            self.refused.append(pid)
            _kernel32.DisconnectNamedPipe(channel.handle)
            if time.monotonic() >= deadline:
                raise PeerRefused("the client is process %d, not the expected %d" % (pid, int(expected_pid)))

    @property
    def channel(self):
        return self._channel

    def close(self):
        self._channel.close()


def connect(name, timeout_s=30.0):
    """The broker's end: join the app's pipe as an identification-only client. Returns the Channel."""
    if not valid_name(name):
        raise ValueError("pipe name %r is not \\\\.\\pipe\\rbench-capture-<32 hex digits>" % name)
    deadline = time.monotonic() + timeout_s
    while True:
        handle = _kernel32.CreateFileW(name, _GENERIC_READ | _GENERIC_WRITE, 0, None, _OPEN_EXISTING,
                                       _FILE_FLAG_OVERLAPPED | _SECURITY_SQOS_PRESENT | _SECURITY_IDENTIFICATION,
                                       None)
        if handle and handle != _INVALID_HANDLE_VALUE:
            return Channel(handle, "client")
        error = ctypes.get_last_error()
        left = deadline - time.monotonic()
        if left <= 0:
            raise PipeTimeout("the pipe %s could not be joined (error %d)" % (name, error))
        if error == _ERROR_PIPE_BUSY:
            _kernel32.WaitNamedPipeW(name, int(min(left, 1.0) * 1000))
        elif error in (_ERROR_FILE_NOT_FOUND,):
            time.sleep(0.05)
        else:
            raise PipeError(error, "the pipe %s could not be joined" % name)
