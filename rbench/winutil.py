"""ctypes helpers for Windows: clocks, processes, windows, power and machine state.

Everything here is read-only towards the system except the functions whose
name says otherwise (post_close, terminate_pid, set_foreground, keep_awake).
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import os
import subprocess
import time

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
