"""ctypes helpers for Windows: clocks, processes, windows, power, machine and display state.

Everything here is read-only towards the system except the functions whose
name says otherwise (post_close, terminate_pid, set_foreground, keep_awake).
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import itertools
import os
import subprocess
import threading
import time
import uuid

from . import display

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

CREATE_NO_WINDOW = 0x08000000
STILL_ACTIVE = 259
WM_SYSCOMMAND = 0x0112
SC_CLOSE = 0xF060

_PROCESS_TERMINATE = 0x0001
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SYNCHRONIZE = 0x00100000
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_FILETIME_UNIX_EPOCH = 116444736000000000

kernel32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_int64)]
kernel32.QueryPerformanceFrequency.argtypes = [ctypes.POINTER(ctypes.c_int64)]
kernel32.GetSystemTimePreciseAsFileTime.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
kernel32.GetSystemTimePreciseAsFileTime.restype = None
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.GetProcessTimes.argtypes = [wt.HANDLE] + [ctypes.POINTER(ctypes.c_uint64)] * 4
kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
kernel32.GetCurrentProcess.restype = wt.HANDLE
kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(ctypes.c_uint64)] * 3
kernel32.SetThreadExecutionState.argtypes = [wt.DWORD]
kernel32.SetThreadExecutionState.restype = wt.DWORD
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
kernel32.CreateJobObjectW.restype = wt.HANDLE
kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
advapi32.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                         ctypes.POINTER(wt.DWORD)]

_WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, wt.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]


# ---------------------------------------------------------------- clocks

def qpc():
    """Raw QueryPerformanceCounter ticks: the clock of the plugin and of PresentMon."""
    value = ctypes.c_int64()
    kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    value = ctypes.c_int64()
    kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def _filetime_now():
    value = ctypes.c_uint64()
    kernel32.GetSystemTimePreciseAsFileTime(ctypes.byref(value))
    return value.value


def filetime_to_datetime(filetime):
    micro = (filetime - _FILETIME_UNIX_EPOCH) // 10
    return datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(microseconds=micro)


def utc_now():
    return filetime_to_datetime(_filetime_now())


def utc_iso(moment=None, micro=False):
    """2026-12-15T06:15:00Z, or with six decimals when micro is true."""
    moment = moment or utc_now()
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ" if micro else "%Y-%m-%dT%H:%M:%SZ")


def utc_stamp(moment=None):
    """20261215T061500Z: the time part of a run id."""
    return (moment or utc_now()).strftime("%Y%m%dT%H%M%SZ")


def clock_pair():
    """One QPC-to-UTC pair. The two clocks are read back to back several times
    and the tightest reading wins, so the pair is good to a few microseconds."""
    best = None
    for _ in range(5):
        before = qpc()
        filetime = _filetime_now()
        after = qpc()
        if best is None or after - before < best[0]:
            best = (after - before, (before + after) // 2, filetime)
    return {"qpc": best[1], "utc": utc_iso(filetime_to_datetime(best[2]), micro=True)}


# ---------------------------------------------------------------- privileges

def is_elevated():
    token = wt.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return False
    try:
        elevated = wt.DWORD()
        size = wt.DWORD()
        ok = advapi32.GetTokenInformation(token, 20, ctypes.byref(elevated), ctypes.sizeof(elevated),
                                          ctypes.byref(size))
        return bool(ok and elevated.value)
    finally:
        kernel32.CloseHandle(token)


# ---------------------------------------------------------------- processes

class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD),
                ("cntThreads", wt.DWORD), ("th32ParentProcessID", wt.DWORD),
                ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD), ("szExeFile", wt.WCHAR * 260)]


kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]


def list_processes():
    """Every process as {"pid", "ppid", "name"}; name is the exe file name."""
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateToolhelp32Snapshot failed")
    found = []
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append({"pid": entry.th32ProcessID, "ppid": entry.th32ParentProcessID,
                          "name": entry.szExeFile})
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def processes_named(names, processes=None):
    """The processes whose exe name is one of names (letter case ignored)."""
    wanted = {name.lower() for name in names}
    return [p for p in (processes if processes is not None else list_processes())
            if p["name"].lower() in wanted]


def _open(pid, access):
    handle = kernel32.OpenProcess(access, False, int(pid))
    return handle or None


def pid_alive(pid):
    if not pid:
        return False
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION | _SYNCHRONIZE)
    if handle is None:
        # Access denied means it exists; anything else means it does not.
        return ctypes.get_last_error() == 5
    try:
        return kernel32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def process_image(pid):
    """Full path of the process's exe, or None when it cannot be read."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        size = wt.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value
        return None
    finally:
        kernel32.CloseHandle(handle)


def process_start_time(pid):
    """Creation time of the process as a FILETIME number, or None. With the
    process id it names one process for good: ids are reused, this pair is not."""
    handle = _open(pid, _PROCESS_QUERY_LIMITED_INFORMATION)
    if handle is None:
        return None
    try:
        times = [ctypes.c_uint64() for _ in range(4)]
        if kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
            return times[0].value
        return None
    finally:
        kernel32.CloseHandle(handle)


def wait_pid(pid, timeout_s):
    """True when the process has ended within the time (or was already gone)."""
    handle = _open(pid, _SYNCHRONIZE)
    if handle is None:
        return ctypes.get_last_error() != 5
    try:
        return kernel32.WaitForSingleObject(handle, int(max(0.0, timeout_s) * 1000)) == _WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def terminate_pid(pid, exit_code=1):
    """TerminateProcess. True when the call was accepted."""
    handle = _open(pid, _PROCESS_TERMINATE)
    if handle is None:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, exit_code))
    finally:
        kernel32.CloseHandle(handle)


def path_is_under(path, folder):
    """True when path lies inside folder (both made absolute, letter case ignored)."""
    if not path or not folder:
        return False
    path = os.path.normcase(os.path.abspath(path))
    folder = os.path.normcase(os.path.abspath(folder)).rstrip("\\") + "\\"
    return path.startswith(folder)


# ---------------------------------------------------------------- job object

class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


def kill_on_close_job():
    """A job object whose processes Windows ends when the last handle to it
    closes, which happens when this process dies in any way. Returns the handle
    or None. The handle is not inherited, so only this process holds it."""
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        kernel32.CloseHandle(job)
        return None
    return job


def assign_to_job(job, process_handle):
    return bool(job and kernel32.AssignProcessToJobObject(job, wt.HANDLE(int(process_handle))))


def close_handle(handle):
    if handle:
        kernel32.CloseHandle(handle)


# ---------------------------------------------------------------- windows

def windows_of(pid):
    """Visible top-level windows without an owner that belong to the process,
    largest first, as (hwnd, area)."""
    found = []

    def visit(hwnd, _):
        owner_pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
        if owner_pid.value == pid and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            found.append((hwnd, max(0, rect.right - rect.left) * max(0, rect.bottom - rect.top)))
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    found.sort(key=lambda item: -item[1])
    return found


def find_main_window(pid):
    """The process's main window, found by process id (the caption of a runner's
    window changes every few seconds, so it cannot be found by its text)."""
    windows = windows_of(pid)
    return windows[0][0] if windows else None


def is_window(hwnd):
    return bool(hwnd) and bool(user32.IsWindow(hwnd))


def window_text(hwnd):
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buffer, 256)
    return buffer.value


def post_close(hwnd):
    """Post WM_SYSCOMMAND / SC_CLOSE: the one close message all three source
    runners treat as "the window was closed"."""
    return bool(user32.PostMessageW(hwnd, WM_SYSCOMMAND, SC_CLOSE, 0))


def set_foreground(hwnd):
    """Ask Windows to bring the window to the front. Returns (call accepted,
    window is the foreground window afterwards)."""
    accepted = bool(user32.SetForegroundWindow(hwnd))
    time.sleep(0.05)
    return accepted, user32.GetForegroundWindow() == hwnd


def is_foreground(hwnd):
    return user32.GetForegroundWindow() == hwnd


# ---------------------------------------------------------------- console control

_CTRL_HANDLER = ctypes.WINFUNCTYPE(wt.BOOL, wt.DWORD)
kernel32.SetConsoleCtrlHandler.argtypes = [_CTRL_HANDLER, wt.BOOL]
_ctrl_handlers = []


def add_console_close_handler(callback):
    """Call callback(event) when the console window is closed or the user logs
    off or shuts down (events 2, 5, 6). Windows ends the process a few seconds
    after the callback returns. Returns a token for remove_console_close_handler."""
    def handler(event):
        if event in (2, 5, 6):
            try:
                callback(event)
            except Exception:
                pass
            return True
        return False

    wrapped = _CTRL_HANDLER(handler)
    if not kernel32.SetConsoleCtrlHandler(wrapped, True):
        return None
    _ctrl_handlers.append(wrapped)
    return wrapped


def remove_console_close_handler(token):
    if token is not None and token in _ctrl_handlers:
        kernel32.SetConsoleCtrlHandler(token, False)
        _ctrl_handlers.remove(token)


# ---------------------------------------------------------------- power and machine state

def keep_awake(on):
    """Hold (or drop) the request that keeps the system and the display awake.
    yotikz makes no such request itself, and a scripted pad is not user activity."""
    flags = 0x80000000 | (0x00000001 | 0x00000002 if on else 0)
    kernel32.SetThreadExecutionState(flags)


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wt.DWORD), ("BatteryFullLifeTime", wt.DWORD)]


def on_battery():
    """True on battery, False on mains, None when Windows does not know."""
    status = _SYSTEM_POWER_STATUS()
    if not kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return None
    return {0: True, 1: False}.get(status.ACLineStatus)


def power_plan():
    """Name of the active power plan, or None."""
    try:
        powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
        scheme = ctypes.c_void_p()
        powrprof.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(scheme)) != 0:
            return None
        try:
            size = wt.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(512)
            powrprof.PowerReadFriendlyName.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                                       ctypes.c_void_p, ctypes.c_void_p,
                                                       ctypes.POINTER(wt.DWORD)]
            if powrprof.PowerReadFriendlyName(None, scheme, None, None, buffer, ctypes.byref(size)) != 0:
                return None
            return buffer.value or None
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree(scheme)
    except (OSError, AttributeError):
        return None


class _DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wt.WCHAR * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                ("dmUnion", ctypes.c_byte * 16), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short), ("dmFormName", wt.WCHAR * 32), ("dmLogPixels", wt.WORD),
                ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD), ("dmPelsHeight", wt.DWORD),
                ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD), ("dmICMMethod", wt.DWORD),
                ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD), ("dmDitherType", wt.DWORD),
                ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD), ("dmPanningWidth", wt.DWORD),
                ("dmPanningHeight", wt.DWORD)]


def display_mode():
    """Mode of the primary display as "2560x1600@165", or None."""
    mode = _DEVMODEW()
    mode.dmSize = ctypes.sizeof(mode)
    user32.EnumDisplaySettingsW.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(_DEVMODEW)]
    if not user32.EnumDisplaySettingsW(None, 0xFFFFFFFF, ctypes.byref(mode)):
        return None
    return "%dx%d@%d" % (mode.dmPelsWidth, mode.dmPelsHeight, mode.dmDisplayFrequency)


def _cpu_times():
    idle, kernel, user = ctypes.c_uint64(), ctypes.c_uint64(), ctypes.c_uint64()
    kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return idle.value, kernel.value + user.value


def gpu_query():
    """Graphics card, driver and utilisation from nvidia-smi:
    {"gpu", "driver", "utilization"}, or None when the tool is absent or fails."""
    try:
        done = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=10, creationflags=CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    line = done.stdout.decode("utf-8", "replace").strip().splitlines()
    if not line:
        return None
    parts = [part.strip() for part in line[0].split(",")]
    if len(parts) < 3:
        return None
    try:
        utilization = float(parts[2])
    except ValueError:
        utilization = None
    return {"gpu": parts[0], "driver": parts[1], "utilization": utilization}


QUIET_CPU_PERCENT = 15.0
QUIET_GPU_PERCENT = 20.0


def machine_state(sample_s=2.0):
    """What the PC looks like right before a run: graphics card and driver,
    display mode, power, and whether it is quiet. Load is sampled over sample_s
    seconds: total CPU load over all cores, and the higher of two readings of
    the graphics card's utilisation."""
    first = gpu_query()
    idle_0, total_0 = _cpu_times()
    time.sleep(max(0.0, sample_s))
    idle_1, total_1 = _cpu_times()
    second = gpu_query() if first else None
    cpu = None
    if total_1 > total_0:
        cpu = round(100.0 * (1.0 - (idle_1 - idle_0) / (total_1 - total_0)), 1)
    gpu_values = [g["utilization"] for g in (first, second) if g and g["utilization"] is not None]
    gpu = max(gpu_values) if gpu_values else None
    quiet = None
    if cpu is not None:
        quiet = cpu <= QUIET_CPU_PERCENT and (gpu is None or gpu <= QUIET_GPU_PERCENT)
    return {
        "gpu": first["gpu"] if first else None,
        "driver": first["driver"] if first else None,
        "display": display_mode(),
        "on_battery": on_battery(),
        "power_plan": power_plan(),
        "quiet": quiet,
        "cpu_load_percent": cpu,
        "gpu_utilization_percent": gpu,
        "sample_s": sample_s,
    }


# ---------------------------------------------------------------- display state

_PBT_POWERSETTINGCHANGE = 0x8013
_DEVICE_NOTIFY_CALLBACK = 2
# Power settings whose current value Windows sends right after a registration; their meanings are in display.py.
POWER_SETTINGS = (("console_display", "6fe69556-704a-47a0-8f24-c28d936fda47"),    # GUID_CONSOLE_DISPLAY_STATE
                  ("lid", "ba3e0f4d-b817-4094-a2d1-d56379e6a0f3"),                # GUID_LIDSWITCH_STATE_CHANGE
                  ("monitor_power", "02731015-4510-4526-99e6-e5a17ebd1aea"))      # GUID_MONITOR_POWER_ON
DISPLAY_WAIT_S = 1.0


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    value = _GUID()
    ctypes.memmove(ctypes.byref(value), uuid.UUID(text).bytes_le, 16)
    return value


class _POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", _GUID), ("DataLength", wt.DWORD), ("Data", ctypes.c_ubyte * 1)]


_DEVICE_NOTIFY_CALLBACK_ROUTINE = ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p, wt.ULONG, ctypes.c_void_p)


class _DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(ctypes.Structure):
    _fields_ = [("Callback", _DEVICE_NOTIFY_CALLBACK_ROUTINE), ("Context", ctypes.c_void_p)]


class _PowerRead:
    """The values of one display_state() call, filled in by the callback on Windows' own thread."""

    def __init__(self):
        self.condition = threading.Condition()
        self.values = {}
        self.expected = set()

    def put(self, name, value):
        with self.condition:
            self.values[name] = value
            self.condition.notify_all()

    def expect(self, name):
        with self.condition:
            self.expected.add(name)

    def wait(self, timeout_s):
        with self.condition:
            self.condition.wait_for(lambda: self.expected <= set(self.values), max(0.0, timeout_s))
            return dict(self.values)


_power_lock = threading.Lock()
_power_listeners = {}               # context number -> (_PowerRead, setting name, GUID bytes)
_power_contexts = itertools.count(1)


def _on_power_setting(context, kind, setting):
    """DEVICE_NOTIFY_CALLBACK_ROUTINE. Windows calls it on a thread of its own: it must never raise."""
    try:
        if kind != _PBT_POWERSETTINGCHANGE or not setting or not context:
            return 0
        with _power_lock:
            listener = _power_listeners.get(context)
        if listener is None:
            return 0
        reader, name, guid = listener
        head = _POWERBROADCAST_SETTING.from_address(setting)
        if bytes(head.PowerSetting) != guid or not 1 <= head.DataLength <= 64:
            return 0
        data = ctypes.string_at(setting + _POWERBROADCAST_SETTING.Data.offset, head.DataLength)
        reader.put(name, int.from_bytes(data[:4], "little"))
    except Exception:
        pass
    return 0


# One callback for the life of the process: Windows may still be inside it when an unregistration returns, so
# it is never freed.
_power_callback = _DEVICE_NOTIFY_CALLBACK_ROUTINE(_on_power_setting)


def _powrprof():
    api = ctypes.WinDLL("powrprof", use_last_error=True)
    api.PowerSettingRegisterNotification.argtypes = [ctypes.POINTER(_GUID), wt.DWORD,
                                                     ctypes.POINTER(_DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS),
                                                     ctypes.POINTER(ctypes.c_void_p)]
    api.PowerSettingRegisterNotification.restype = wt.DWORD
    api.PowerSettingUnregisterNotification.argtypes = [ctypes.c_void_p]
    api.PowerSettingUnregisterNotification.restype = wt.DWORD
    return api


def _power_settings(wait_s=DISPLAY_WAIT_S):
    """({name: value} of the POWER_SETTINGS Windows reported within wait_s, {name: why not} for the others).
    Every registration made here is undone before it returns."""
    names = [name for name, _ in POWER_SETTINGS]
    try:
        api = _powrprof()
    except (OSError, AttributeError) as error:
        return {}, dict.fromkeys(names, "the power notifications are not available: %s" % error)
    reader = _PowerRead()
    reasons = {}
    registered = []
    try:
        for name, text in POWER_SETTINGS:
            context = next(_power_contexts)
            guid = _guid(text)
            params = _DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS(_power_callback, ctypes.c_void_p(context))
            handle = ctypes.c_void_p()
            with _power_lock:
                _power_listeners[context] = (reader, name, bytes(guid))
            try:
                code = api.PowerSettingRegisterNotification(ctypes.byref(guid), _DEVICE_NOTIFY_CALLBACK,
                                                            ctypes.byref(params), ctypes.byref(handle))
            except Exception as error:
                code = None
                reasons[name] = "PowerSettingRegisterNotification failed: %s: %s" % (type(error).__name__, error)
            if code == 0 and handle.value:
                registered.append((context, handle, guid, params))
                reader.expect(name)
                continue
            with _power_lock:
                _power_listeners.pop(context, None)
            reasons.setdefault(name, "PowerSettingRegisterNotification returned %s" % (
                "error %d" % code if code else "no handle"))
        if registered:
            reader.wait(wait_s)
    finally:
        for context, handle, _, _ in registered:
            try:
                api.PowerSettingUnregisterNotification(handle)
            except Exception:
                pass
            with _power_lock:
                _power_listeners.pop(context, None)
    values = reader.wait(0.0)
    for name in names:
        if name not in values and name not in reasons:
            reasons[name] = "Windows sent no value within %.1f s" % wait_s
            if name == "lid":
                reasons[name] += " (a desktop has no lid switch and sends none)"
    return values, reasons


_QDC_ONLY_ACTIVE_PATHS = 0x00000002
_ERROR_INSUFFICIENT_BUFFER = 122
_DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE = 1
_DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2
_OUTPUT_TECHNOLOGIES = {
    0xFFFFFFFF: "other", 0: "hd15", 1: "svideo", 2: "composite_video", 3: "component_video", 4: "dvi", 5: "hdmi",
    6: "lvds", 8: "d_jpn", 9: "sdi", 10: "displayport_external", 11: "displayport_embedded", 12: "udi_external",
    13: "udi_embedded", 14: "sdtv_dongle", 15: "miracast", 16: "indirect_wired", 17: "indirect_virtual",
    18: "displayport_usb_tunnel", 0x80000000: "internal",
}


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wt.DWORD), ("HighPart", wt.LONG)]


class _RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]


class _PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("statusFlags", ctypes.c_uint32)]


class _PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", _LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32), ("scaling", ctypes.c_uint32),
                ("refreshRate", _RATIONAL), ("scanLineOrdering", ctypes.c_uint32), ("targetAvailable", wt.BOOL),
                ("statusFlags", ctypes.c_uint32)]


class _PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", _PATH_SOURCE_INFO), ("targetInfo", _PATH_TARGET_INFO), ("flags", ctypes.c_uint32)]


class _REGION(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_uint32), ("cy", ctypes.c_uint32)]


class _VIDEO_SIGNAL_INFO(ctypes.Structure):
    _fields_ = [("pixelRate", ctypes.c_uint64), ("hSyncFreq", _RATIONAL), ("vSyncFreq", _RATIONAL),
                ("activeSize", _REGION), ("totalSize", _REGION), ("videoStandard", ctypes.c_uint32),
                ("scanLineOrdering", ctypes.c_uint32)]


class _SOURCE_MODE(ctypes.Structure):
    _fields_ = [("width", ctypes.c_uint32), ("height", ctypes.c_uint32), ("pixelFormat", ctypes.c_uint32),
                ("position", wt.POINT)]


class _MODE_UNION(ctypes.Union):
    _fields_ = [("targetMode", _VIDEO_SIGNAL_INFO), ("sourceMode", _SOURCE_MODE),
                ("desktopImageInfo", ctypes.c_byte * 40)]


class _MODE_INFO(ctypes.Structure):
    _fields_ = [("infoType", ctypes.c_uint32), ("id", ctypes.c_uint32), ("adapterId", _LUID), ("mode", _MODE_UNION)]


class _DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", _LUID), ("id", ctypes.c_uint32)]


class _TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", _DEVICE_INFO_HEADER), ("flags", ctypes.c_uint32), ("outputTechnology", ctypes.c_uint32),
                ("edidManufactureId", ctypes.c_uint16), ("edidProductCodeId", ctypes.c_uint16),
                ("connectorInstance", ctypes.c_uint32), ("monitorFriendlyDeviceName", wt.WCHAR * 64),
                ("monitorDevicePath", wt.WCHAR * 128)]


def _displayconfig():
    user32.GetDisplayConfigBufferSizes.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                                   ctypes.POINTER(ctypes.c_uint32)]
    user32.GetDisplayConfigBufferSizes.restype = wt.LONG
    user32.QueryDisplayConfig.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_PATH_INFO),
                                          ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_MODE_INFO), ctypes.c_void_p]
    user32.QueryDisplayConfig.restype = wt.LONG
    user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.POINTER(_DEVICE_INFO_HEADER)]
    user32.DisplayConfigGetDeviceInfo.restype = wt.LONG
    return user32


def _active_displays():
    """(the active display paths as display.py describes them, or None; why None)."""
    api = _displayconfig()
    for _ in range(3):
        path_count, mode_count = ctypes.c_uint32(), ctypes.c_uint32()
        code = api.GetDisplayConfigBufferSizes(_QDC_ONLY_ACTIVE_PATHS, ctypes.byref(path_count),
                                               ctypes.byref(mode_count))
        if code != 0:
            return None, "GetDisplayConfigBufferSizes returned error %d" % code
        paths = (_PATH_INFO * max(1, path_count.value))()
        modes = (_MODE_INFO * max(1, mode_count.value))()
        code = api.QueryDisplayConfig(_QDC_ONLY_ACTIVE_PATHS, ctypes.byref(path_count), paths,
                                      ctypes.byref(mode_count), modes, None)
        if code != _ERROR_INSUFFICIENT_BUFFER:
            break
    if code != 0:
        return None, "QueryDisplayConfig returned error %d" % code
    found = []
    for path in paths[:path_count.value]:
        target = path.targetInfo
        technology, name = target.outputTechnology, None
        info = _TARGET_DEVICE_NAME()
        info.header.type = _DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME
        info.header.size = ctypes.sizeof(info)
        info.header.adapterId = target.adapterId
        info.header.id = target.id
        if api.DisplayConfigGetDeviceInfo(ctypes.byref(info.header)) == 0:
            technology, name = info.outputTechnology, info.monitorFriendlyDeviceName or None
        technology = _OUTPUT_TECHNOLOGIES.get(technology, "unknown_%d" % technology)
        monitor = {"technology": technology, "internal": display.is_internal(technology), "name": name,
                   "width": None, "height": None, "refresh_hz": None}
        index = path.sourceInfo.modeInfoIdx
        if index < mode_count.value and modes[index].infoType == _DISPLAYCONFIG_MODE_INFO_TYPE_SOURCE:
            monitor["width"] = modes[index].mode.sourceMode.width
            monitor["height"] = modes[index].mode.sourceMode.height
        if target.refreshRate.Denominator:
            monitor["refresh_hz"] = round(target.refreshRate.Numerator / target.refreshRate.Denominator, 2)
        found.append(monitor)
    return found, None


def display_state(wait_s=DISPLAY_WAIT_S):
    """Whether the game's frames can be seen on a screen right now: the lid, the console display, the active
    display paths, and the judgement of display.judge() (shape in display.py). Read-only; waits at most about
    wait_s for Windows' answers; never raises: what cannot be read is None, with the reason in "reasons"."""
    reasons = {}
    try:
        values, power_reasons = _power_settings(wait_s)
    except Exception as error:
        values = {}
        power_reasons = dict.fromkeys((name for name, _ in POWER_SETTINGS),
                                      "the power notifications failed: %s: %s" % (type(error).__name__, error))
    reasons.update(power_reasons)
    try:
        monitors, problem = _active_displays()
    except Exception as error:
        monitors, problem = None, "the display configuration cannot be read: %s: %s" % (type(error).__name__, error)
    if problem:
        reasons["monitors"] = problem
    try:
        moment = utc_iso()
    except Exception:
        moment = None
    try:
        return display.make_state(values.get("lid"), values.get("console_display"), values.get("monitor_power"),
                                  monitors, reasons, source="windows", utc=moment)
    except Exception as error:
        return {"lid": None, "console_display": None, "monitor_power": None, "monitors": None, "shown": None,
                "shown_reason": "the display state could not be judged: %s: %s" % (type(error).__name__, error),
                "reasons": reasons, "source": "windows", "utc": moment}
