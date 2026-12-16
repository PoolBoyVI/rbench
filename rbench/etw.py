# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Query (and, as a last resort, stop) an ETW trace session by name with ControlTraceW.

PresentMon does not report lost events when it is stopped from outside, so the
counters are read from the session itself just before the stop.

An unelevated process can still tell an absent session (status 4201) from one that exists but may not be
read (status 5, access denied): session_state() names both, so the app can offer a clean-up without asking
for administrator rights first.
"""
import ctypes

ERROR_SUCCESS = 0
ERROR_ACCESS_DENIED = 5
ERROR_WMI_INSTANCE_NOT_FOUND = 4201
EVENT_TRACE_CONTROL_QUERY = 0
EVENT_TRACE_CONTROL_STOP = 1
_NAME_CHARS = 1024


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


class _WnodeHeader(ctypes.Structure):
    _fields_ = [("BufferSize", ctypes.c_ulong), ("ProviderId", ctypes.c_ulong),
                ("HistoricalContext", ctypes.c_uint64), ("TimeStamp", ctypes.c_int64), ("Guid", _Guid),
                ("ClientContext", ctypes.c_ulong), ("Flags", ctypes.c_ulong)]


class _EventTraceProperties(ctypes.Structure):
    _fields_ = [("Wnode", _WnodeHeader), ("BufferSize", ctypes.c_ulong), ("MinimumBuffers", ctypes.c_ulong),
                ("MaximumBuffers", ctypes.c_ulong), ("MaximumFileSize", ctypes.c_ulong),
                ("LogFileMode", ctypes.c_ulong), ("FlushTimer", ctypes.c_ulong), ("EnableFlags", ctypes.c_ulong),
                ("AgeLimit", ctypes.c_long), ("NumberOfBuffers", ctypes.c_ulong), ("FreeBuffers", ctypes.c_ulong),
                ("EventsLost", ctypes.c_ulong), ("BuffersWritten", ctypes.c_ulong),
                ("LogBuffersLost", ctypes.c_ulong), ("RealTimeBuffersLost", ctypes.c_ulong),
                ("LoggerThreadId", ctypes.c_void_p), ("LogFileNameOffset", ctypes.c_ulong),
                ("LoggerNameOffset", ctypes.c_ulong)]


class _Properties(ctypes.Structure):
    _fields_ = [("p", _EventTraceProperties), ("LoggerName", ctypes.c_wchar * _NAME_CHARS),
                ("LogFileName", ctypes.c_wchar * _NAME_CHARS)]


_control_trace = None


def _control(name, code):
    global _control_trace
    if _control_trace is None:
        function = ctypes.WinDLL("advapi32", use_last_error=True).ControlTraceW
        function.argtypes = [ctypes.c_uint64, ctypes.c_wchar_p, ctypes.POINTER(_Properties), ctypes.c_ulong]
        function.restype = ctypes.c_ulong
        _control_trace = function
    properties = _Properties()
    properties.p.Wnode.BufferSize = ctypes.sizeof(_Properties)
    properties.p.LoggerNameOffset = ctypes.sizeof(_EventTraceProperties)
    properties.p.LogFileNameOffset = ctypes.sizeof(_EventTraceProperties) + ctypes.sizeof(ctypes.c_wchar) * _NAME_CHARS
    status = _control_trace(0, name, ctypes.byref(properties), code)
    return status, properties.p


def query_session(name):
    """Counters of the trace session of that name; changes nothing.

    {"status": 0, "exists": True, "events_lost", "log_buffers_lost", "realtime_buffers_lost",
     "buffers_written", "number_of_buffers", "free_buffers"}; without the session
    {"status": 4201, "exists": False}. Any other status is a failed query
    (for example 5, access denied, in a process that is not elevated): "exists" is
    None then, because the query cannot tell.
    """
    status, p = _control(name, EVENT_TRACE_CONTROL_QUERY)
    if status == ERROR_WMI_INSTANCE_NOT_FOUND:
        return {"status": status, "exists": False}
    if status != ERROR_SUCCESS:
        return {"status": status, "exists": None}
    return {
        "status": 0, "exists": True,
        "events_lost": p.EventsLost, "log_buffers_lost": p.LogBuffersLost,
        "realtime_buffers_lost": p.RealTimeBuffersLost, "buffers_written": p.BuffersWritten,
        "number_of_buffers": p.NumberOfBuffers, "free_buffers": p.FreeBuffers,
    }


def session_exists(name):
    """True, False, or None when the query failed (not elevated): None is falsy, so a caller that only acts
    on a session it saw is safe; a caller that reports must say "not known"."""
    return query_session(name)["exists"]


def session_state(name):
    """What can be said about the trace session of that name without changing anything:
    {"state": "running" | "running_no_access" | "none" | "unknown", "status": <ControlTrace status>,
     "counters": {...} (only when "running")}.
    "running_no_access" is status 5: the session exists, but this process is not elevated and may neither read
    nor stop it. "unknown" is any other failure."""
    result = query_session(name)
    status = result["status"]
    if result["exists"]:
        counters = {key: value for key, value in result.items() if key not in ("status", "exists")}
        return {"state": "running", "status": status, "counters": counters}
    if status == ERROR_WMI_INSTANCE_NOT_FOUND:
        return {"state": "none", "status": status}
    if status == ERROR_ACCESS_DENIED:
        return {"state": "running_no_access", "status": status}
    return {"state": "unknown", "status": status}


def stop_session(name):
    """Stop the trace session of that name. Returns the status: 0 stopped, 4201 there was none.

    Only for a session of our own that PresentMon's own stop command could not remove.
    """
    return _control(name, EVENT_TRACE_CONTROL_STOP)[0]
