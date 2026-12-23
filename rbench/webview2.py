# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The app's window: a Win32 top-level window hosting Microsoft Edge WebView2, through ctypes and COM (design 2.1,
2.3). Standard library only.

The WebView2 environment comes from the first of:
  1. Microsoft's redistributable WebView2Loader.dll in one of the folders given (the installer puts it into the
     install folder): the documented CreateCoreWebView2EnvironmentWithOptions, and
     GetAvailableCoreWebView2BrowserVersionString to know whether the runtime is installed;
  2. the installed Evergreen runtime's own client DLL (EBWebView\x64\EmbeddedBrowserWebView.dll, export
     CreateWebViewEnvironmentWithOptionsInternal), found through the runtime's registry key: undocumented, what
     the loader itself calls.
Everything after the environment is documented COM (ICoreWebView2*). A COM interface never changes once shipped
(new methods go into new interfaces), so the method numbers below stay valid.

The page stays on its own origin (http://127.0.0.1:<port>): a navigation of the page or of a frame to any other
address is cancelled and a new window is never opened; the window reports each such address to on_blocked (the app
offers to open https://github.com/ addresses in the default browser). DevTools are off unless asked for; requests
for permissions (camera, microphone, location, notifications, ...) are denied; host objects and web messages are
off.

HostWindow is the plain window (also the small window of --browser mode); WebViewWindow adds the WebView2. A window
belongs to the thread that made it (its UI thread): other threads use call(), which runs a function there.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import struct
import sys
import threading
import time
import urllib.parse
import uuid
import zlib

try:
    import winreg
except ImportError:                         # pragma: no cover - rbench runs on Windows
    winreg = None

LOADER_NAME = "WebView2Loader.dll"
CLIENT_ID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"    # the Evergreen WebView2 runtime's EdgeUpdate client id
DOWNLOAD_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/"
CLASS_NAME = "rbench-window"
INSTANCE_PROP = "rbench.instance"
ACTIVATE_MESSAGE_NAME = "rbench.activate"
DEFAULT_SIZE_DIP = (1280, 800)
MIN_SIZE_DIP = (900, 600)
FILL_WORK_AREA = 0.92                       # the largest share of the work area a new window takes
DARK_BACKGROUND = (0x16, 0x18, 0x1D)        # behind the page until it paints (the UI is dark)

HRESULT = ctypes.c_long
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

WM_CREATE, WM_DESTROY, WM_MOVE, WM_SIZE, WM_ACTIVATE, WM_SETFOCUS = 0x0001, 0x0002, 0x0003, 0x0005, 0x0006, 0x0007
WM_CLOSE, WM_QUERYENDSESSION, WM_ERASEBKGND, WM_ENDSESSION = 0x0010, 0x0011, 0x0014, 0x0016
WM_GETMINMAXINFO, WM_SETFONT, WM_SETICON, WM_NCDESTROY = 0x0024, 0x0030, 0x0080, 0x0082
WM_COMMAND, WM_TIMER, WM_MOVING, WM_DPICHANGED = 0x0111, 0x0113, 0x0216, 0x02E0
WM_APP = 0x8000
WM_APP_CALL = WM_APP + 1
ENDSESSION_CLOSEAPP, ENDSESSION_CRITICAL, ENDSESSION_LOGOFF = 0x00000001, 0x40000000, 0x80000000
CS_HREDRAW, CS_VREDRAW = 0x0002, 0x0001
WS_OVERLAPPED, WS_CAPTION, WS_SYSMENU, WS_THICKFRAME = 0x00000000, 0x00C00000, 0x00080000, 0x00040000
WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_CHILD, WS_VISIBLE, WS_TABSTOP = 0x00020000, 0x00010000, 0x40000000, 0x10000000, \
    0x00010000
WS_OVERLAPPEDWINDOW = 0x00CF0000
WS_EX_APPWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x00040000, 0x08000000, 0x00000008
CW_USEDEFAULT = -0x80000000
SW_HIDE, SW_SHOWNORMAL, SW_SHOWNOACTIVATE, SW_RESTORE = 0, 1, 4, 9
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0004, 0x0010
HWND_TOPMOST = -1
SIZE_MINIMIZED = 1
WA_INACTIVE = 0
MONITOR_DEFAULTTONEAREST = 2
PW_RENDERFULLCONTENT = 2
IMAGE_ICON, LR_DEFAULTCOLOR, ICON_SMALL, ICON_BIG = 1, 0, 0, 1
SM_CXICON, SM_CXSMICON = 11, 49
SPI_GETNONCLIENTMETRICS = 0x0029
COLOR_BTNFACE = 15
IDC_ARROW = 32512
IDI_APPLICATION = 32512
COINIT_APARTMENTTHREADED = 0x2
RPC_E_CHANGED_MODE = -2147417850
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
E_NOINTERFACE = -2147467262
S_OK = 0
MB_OK, MB_OKCANCEL, MB_YESNOCANCEL, MB_YESNO = 0x0, 0x1, 0x3, 0x4
MB_ICONERROR, MB_ICONQUESTION, MB_ICONWARNING, MB_ICONINFORMATION = 0x10, 0x20, 0x30, 0x40
MB_DEFBUTTON2, MB_SETFOREGROUND, MB_TOPMOST = 0x100, 0x10000, 0x40000
IDOK, IDCANCEL, IDYES, IDNO = 1, 2, 6, 7

# Interfaces the handlers below must not claim: they have methods of their own that COM would call.
_REFUSED_IIDS = {uuid.UUID(text) for text in (
    "00000003-0000-0000-C000-000000000046",         # IMarshal
    "00020400-0000-0000-C000-000000000046",         # IDispatch
    "AF86E2E0-B12D-4C6A-9C5A-D7AA65101E90",         # IInspectable
    "00000019-0000-0000-C000-000000000046",         # IExternalConnection
    "00000018-0000-0000-C000-000000000046",         # IStdMarshalInfo
    "0000013D-0000-0000-C000-000000000046",         # IClientSecurity
    "B196B283-BAB4-101A-B69C-00AA00341D07",         # IProvideClassInfo
)}
_IUNKNOWN = uuid.UUID("00000000-0000-0000-C000-000000000046")


class WebView2Error(Exception):
    """The WebView2 runtime is missing, or creating or driving it failed."""


class WindowGone(Exception):
    """The window was destroyed (or never made): call() cannot run anything on its thread any more."""


# ---------------------------------------------------------------- Win32 functions (own library objects, so other
# modules' argtypes never clash with these)

class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
                ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
                ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


class MINMAXINFO(ctypes.Structure):
    _fields_ = [("ptReserved", wt.POINT), ("ptMaxSize", wt.POINT), ("ptMaxPosition", wt.POINT),
                ("ptMinTrackSize", wt.POINT), ("ptMaxTrackSize", wt.POINT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class LOGFONTW(ctypes.Structure):
    _fields_ = [("lfHeight", wt.LONG), ("lfWidth", wt.LONG), ("lfEscapement", wt.LONG), ("lfOrientation", wt.LONG),
                ("lfWeight", wt.LONG), ("lfItalic", wt.BYTE), ("lfUnderline", wt.BYTE), ("lfStrikeOut", wt.BYTE),
                ("lfCharSet", wt.BYTE), ("lfOutPrecision", wt.BYTE), ("lfClipPrecision", wt.BYTE),
                ("lfQuality", wt.BYTE), ("lfPitchAndFamily", wt.BYTE), ("lfFaceName", wt.WCHAR * 32)]


class NONCLIENTMETRICSW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("iBorderWidth", ctypes.c_int), ("iScrollWidth", ctypes.c_int),
                ("iScrollHeight", ctypes.c_int), ("iCaptionWidth", ctypes.c_int), ("iCaptionHeight", ctypes.c_int),
                ("lfCaptionFont", LOGFONTW), ("iSmCaptionWidth", ctypes.c_int), ("iSmCaptionHeight", ctypes.c_int),
                ("lfSmCaptionFont", LOGFONTW), ("iMenuWidth", ctypes.c_int), ("iMenuHeight", ctypes.c_int),
                ("lfMenuFont", LOGFONTW), ("lfStatusFont", LOGFONTW), ("lfMessageFont", LOGFONTW),
                ("iPaddedBorderWidth", ctypes.c_int)]


class GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text):
        return cls((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))

    def as_uuid(self):
        return uuid.UUID(bytes_le=bytes(self.data))


class _Api:
    """The Win32 functions this module uses, loaded on first use."""

    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self.ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        u, k, g, o = self.user32, self.kernel32, self.gdi32, self.ole32
        p = self._proto
        self.RegisterClassExW = p(u, "RegisterClassExW", wt.ATOM, ctypes.POINTER(WNDCLASSEXW))
        self.CreateWindowExW = p(u, "CreateWindowExW", wt.HWND, wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU,
                                 wt.HINSTANCE, wt.LPVOID)
        self.DefWindowProcW = p(u, "DefWindowProcW", LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self.GetMessageW = p(u, "GetMessageW", wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
        self.PeekMessageW = p(u, "PeekMessageW", wt.BOOL, ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT,
                              wt.UINT)
        self.TranslateMessage = p(u, "TranslateMessage", wt.BOOL, ctypes.POINTER(wt.MSG))
        self.DispatchMessageW = p(u, "DispatchMessageW", LRESULT, ctypes.POINTER(wt.MSG))
        self.IsDialogMessageW = p(u, "IsDialogMessageW", wt.BOOL, wt.HWND, ctypes.POINTER(wt.MSG))
        self.PostQuitMessage = p(u, "PostQuitMessage", None, ctypes.c_int)
        self.PostMessageW = p(u, "PostMessageW", wt.BOOL, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self.SendMessageW = p(u, "SendMessageW", LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
        self.ShowWindow = p(u, "ShowWindow", wt.BOOL, wt.HWND, ctypes.c_int)
        self.IsWindow = p(u, "IsWindow", wt.BOOL, wt.HWND)
        self.IsWindowVisible = p(u, "IsWindowVisible", wt.BOOL, wt.HWND)
        self.IsIconic = p(u, "IsIconic", wt.BOOL, wt.HWND)
        self.DestroyWindow = p(u, "DestroyWindow", wt.BOOL, wt.HWND)
        self.GetClientRect = p(u, "GetClientRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        self.GetWindowRect = p(u, "GetWindowRect", wt.BOOL, wt.HWND, ctypes.POINTER(wt.RECT))
        self.SetWindowPos = p(u, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, wt.UINT)
        self.SetWindowTextW = p(u, "SetWindowTextW", wt.BOOL, wt.HWND, wt.LPCWSTR)
        self.GetWindowTextW = p(u, "GetWindowTextW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
        self.LoadCursorW = p(u, "LoadCursorW", wt.HANDLE, wt.HINSTANCE, wt.LPVOID)
        self.LoadIconW = p(u, "LoadIconW", wt.HICON, wt.HINSTANCE, wt.LPVOID)
        self.LoadImageW = p(u, "LoadImageW", wt.HANDLE, wt.HINSTANCE, wt.LPVOID, wt.UINT, ctypes.c_int,
                            ctypes.c_int, wt.UINT)
        self.SetPropW = p(u, "SetPropW", wt.BOOL, wt.HWND, wt.LPCWSTR, wt.HANDLE)
        self.GetPropW = p(u, "GetPropW", wt.HANDLE, wt.HWND, wt.LPCWSTR)
        self.RemovePropW = p(u, "RemovePropW", wt.HANDLE, wt.HWND, wt.LPCWSTR)
        self.EnumWindows = p(u, "EnumWindows", wt.BOOL, WNDENUMPROC, wt.LPARAM)
        self.GetClassNameW = p(u, "GetClassNameW", ctypes.c_int, wt.HWND, wt.LPWSTR, ctypes.c_int)
        self.GetWindowThreadProcessId = p(u, "GetWindowThreadProcessId", wt.DWORD, wt.HWND,
                                          ctypes.POINTER(wt.DWORD))
        self.SetForegroundWindow = p(u, "SetForegroundWindow", wt.BOOL, wt.HWND)
        self.AllowSetForegroundWindow = p(u, "AllowSetForegroundWindow", wt.BOOL, wt.DWORD)
        self.MonitorFromWindow = p(u, "MonitorFromWindow", wt.HMONITOR, wt.HWND, wt.DWORD)
        self.GetMonitorInfoW = p(u, "GetMonitorInfoW", wt.BOOL, wt.HMONITOR, ctypes.POINTER(MONITORINFO))
        self.SetTimer = p(u, "SetTimer", ctypes.c_size_t, wt.HWND, ctypes.c_size_t, wt.UINT, wt.LPVOID)
        self.KillTimer = p(u, "KillTimer", wt.BOOL, wt.HWND, ctypes.c_size_t)
        self.MessageBoxW = p(u, "MessageBoxW", ctypes.c_int, wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT)
        self.RegisterWindowMessageW = p(u, "RegisterWindowMessageW", wt.UINT, wt.LPCWSTR)
        self.ShutdownBlockReasonCreate = p(u, "ShutdownBlockReasonCreate", wt.BOOL, wt.HWND, wt.LPCWSTR)
        self.ShutdownBlockReasonDestroy = p(u, "ShutdownBlockReasonDestroy", wt.BOOL, wt.HWND)
        self.ShutdownBlockReasonQuery = p(u, "ShutdownBlockReasonQuery", wt.BOOL, wt.HWND, wt.LPWSTR,
                                          ctypes.POINTER(wt.DWORD))
        self.PrintWindow = p(u, "PrintWindow", wt.BOOL, wt.HWND, wt.HDC, wt.UINT)
        self.GetDC = p(u, "GetDC", wt.HDC, wt.HWND)
        self.ReleaseDC = p(u, "ReleaseDC", ctypes.c_int, wt.HWND, wt.HDC)
        self.FillRect = p(u, "FillRect", ctypes.c_int, wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH)
        self.EnableWindow = p(u, "EnableWindow", wt.BOOL, wt.HWND, wt.BOOL)
        self.SetFocus = p(u, "SetFocus", wt.HWND, wt.HWND)
        self.GetDlgItem = p(u, "GetDlgItem", wt.HWND, wt.HWND, ctypes.c_int)
        self.GetDpiForWindow = self._optional(u, "GetDpiForWindow", wt.UINT, wt.HWND)
        self.GetDpiForSystem = self._optional(u, "GetDpiForSystem", wt.UINT)
        self.AdjustWindowRectExForDpi = self._optional(u, "AdjustWindowRectExForDpi", wt.BOOL,
                                                       ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD, wt.UINT)
        self.AdjustWindowRectEx = p(u, "AdjustWindowRectEx", wt.BOOL, ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL,
                                    wt.DWORD)
        self.GetSystemMetricsForDpi = self._optional(u, "GetSystemMetricsForDpi", ctypes.c_int, ctypes.c_int,
                                                     wt.UINT)
        self.SystemParametersInfoForDpi = self._optional(u, "SystemParametersInfoForDpi", wt.BOOL, wt.UINT,
                                                         wt.UINT, wt.LPVOID, wt.UINT, wt.UINT)
        self.SetProcessDpiAwarenessContext = self._optional(u, "SetProcessDpiAwarenessContext", wt.BOOL, wt.HANDLE)
        self.SetThreadDpiAwarenessContext = self._optional(u, "SetThreadDpiAwarenessContext", wt.HANDLE,
                                                           wt.HANDLE)
        self.GetModuleHandleW = p(k, "GetModuleHandleW", wt.HMODULE, wt.LPCWSTR)
        self.GetCurrentThreadId = p(k, "GetCurrentThreadId", wt.DWORD)
        self.CreateSolidBrush = p(g, "CreateSolidBrush", wt.HBRUSH, wt.COLORREF)
        self.CreateFontIndirectW = p(g, "CreateFontIndirectW", wt.HFONT, ctypes.POINTER(LOGFONTW))
        self.DeleteObject = p(g, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
        self.CreateCompatibleDC = p(g, "CreateCompatibleDC", wt.HDC, wt.HDC)
        self.CreateCompatibleBitmap = p(g, "CreateCompatibleBitmap", wt.HBITMAP, wt.HDC, ctypes.c_int, ctypes.c_int)
        self.SelectObject = p(g, "SelectObject", wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
        self.GetDIBits = p(g, "GetDIBits", ctypes.c_int, wt.HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p,
                           ctypes.c_void_p, wt.UINT)
        self.DeleteDC = p(g, "DeleteDC", wt.BOOL, wt.HDC)
        self.CoInitializeEx = p(o, "CoInitializeEx", HRESULT, wt.LPVOID, wt.DWORD)
        self.CoUninitialize = p(o, "CoUninitialize", None)
        self.CoTaskMemFree = p(o, "CoTaskMemFree", None, wt.LPVOID)
        self.CoCreateInstance = p(o, "CoCreateInstance", HRESULT, ctypes.POINTER(GUID), ctypes.c_void_p, wt.DWORD,
                                  ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
        try:
            dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
            self.DwmSetWindowAttribute = p(dwm, "DwmSetWindowAttribute", HRESULT, wt.HWND, wt.DWORD, wt.LPVOID,
                                           wt.DWORD)
        except (OSError, AttributeError):
            self.DwmSetWindowAttribute = None

    @staticmethod
    def _proto(lib, name, restype, *argtypes):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = restype, list(argtypes)
        return fn

    @classmethod
    def _optional(cls, lib, name, restype, *argtypes):
        try:
            return cls._proto(lib, name, restype, *argtypes)
        except AttributeError:              # an older Windows
            return None


_api = None
_api_lock = threading.Lock()


def api():
    global _api
    with _api_lock:
        if _api is None:
            _api = _Api()
        return _api


def last_error():
    return ctypes.get_last_error()


# ---------------------------------------------------------------- COM helpers

def com_method(ptr, index, restype, *argtypes):
    """Method number `index` of the COM object at address `ptr`, as a callable taking the arguments after `this`."""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return lambda *args: fn(ptr, *args)


def com_call(ptr, index, argtypes, *args):
    """Call method `index` (HRESULT); raise WebView2Error when it fails. Returns the HRESULT."""
    hr = com_method(ptr, index, HRESULT, *argtypes)(*args)
    if hr < 0:
        raise WebView2Error("COM method %d failed: 0x%08X" % (index, hr & 0xFFFFFFFF))
    return hr


def com_addref(ptr):
    return com_method(ptr, 1, ctypes.c_ulong)()


def com_release(ptr):
    return com_method(ptr, 2, ctypes.c_ulong)()


def com_get_string(ptr, index):
    """A getter returning LPWSTR that the caller frees with CoTaskMemFree."""
    out = ctypes.c_void_p()
    com_call(ptr, index, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(out))
    try:
        return ctypes.wstring_at(out.value) if out.value else ""
    finally:
        if out.value:
            api().CoTaskMemFree(out)


def com_get_bool(ptr, index):
    out = wt.BOOL()
    com_call(ptr, index, [ctypes.POINTER(wt.BOOL)], ctypes.byref(out))
    return bool(out.value)


def com_get_int(ptr, index, kind=ctypes.c_int):
    out = kind()
    com_call(ptr, index, [ctypes.POINTER(kind)], ctypes.byref(out))
    return out.value


def com_get_ptr(ptr, index):
    out = ctypes.c_void_p()
    com_call(ptr, index, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(out))
    return out.value


QI_T = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
REF_T = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
# Invoke(HRESULT errorCode, <pointer> result): the "completed" handlers (environment, controller, script).
INVOKE_RESULT_T = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, HRESULT, ctypes.c_void_p)
# Invoke(ICoreWebView2* sender, <event args>* args): the event handlers.
INVOKE_EVENT_T = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_VTBL_TYPES = {}


def _vtbl_type(invoke_type):
    if invoke_type not in _VTBL_TYPES:
        class Vtbl(ctypes.Structure):
            _fields_ = [("QueryInterface", QI_T), ("AddRef", REF_T), ("Release", REF_T), ("Invoke", invoke_type)]
        _VTBL_TYPES[invoke_type] = Vtbl
    return _VTBL_TYPES[invoke_type]


class Handler:
    """A COM object with one Invoke method (a WebView2 handler). It lives as long as this Python object, so its
    owner keeps it; AddRef and Release do not count. Exceptions never cross the COM boundary: they are logged."""

    def __init__(self, callback, log, invoke_type=INVOKE_RESULT_T, seen_iids=None):
        self.callback, self.log, self.seen_iids = callback, log, seen_iids
        self.calls = 0
        vtbl_type = _vtbl_type(invoke_type)
        self._fns = (QI_T(self._qi), REF_T(lambda this: 1), REF_T(lambda this: 1), invoke_type(self._invoke))
        self._vtbl = vtbl_type(*self._fns)
        self._obj = ctypes.c_void_p(ctypes.addressof(self._vtbl))

    @property
    def ptr(self):
        return ctypes.addressof(self._obj)

    def _qi(self, this, riid, ppv):
        try:
            iid = GUID.from_address(riid).as_uuid() if riid else None
        except (ValueError, OSError):
            iid = None
        if self.seen_iids is not None and iid is not None and len(self.seen_iids) < 64:
            self.seen_iids.add(str(iid))
        if iid in _REFUSED_IIDS:
            ppv[0] = None
            return E_NOINTERFACE
        ppv[0] = this                       # IUnknown, IAgileObject or the handler's own interface
        return S_OK

    def _invoke(self, this, a, b):
        self.calls += 1
        try:
            self.callback(a, b)
        except Exception as error:          # noqa: never let an exception cross the COM boundary
            try:
                self.log("WebView2 handler error: %s: %s" % (type(error).__name__, error))
            except Exception:
                pass
        return S_OK


# ---------------------------------------------------------------- the runtime

def registry_runtime(environ=None):
    """{version, client_dll, scope} of the installed Evergreen runtime from its EdgeUpdate key, or None."""
    if winreg is None:
        return None
    environ = os.environ if environ is None else environ
    keys = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients" + "\\" + CLIENT_ID,
             "machine"),
            (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients" + "\\" + CLIENT_ID, "user"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients" + "\\" + CLIENT_ID, "machine")]
    for root, path, scope in keys:
        try:
            with winreg.OpenKey(root, path) as key:
                version = winreg.QueryValueEx(key, "pv")[0]
                try:
                    location = winreg.QueryValueEx(key, "location")[0]
                except OSError:
                    location = None
        except OSError:
            continue
        if not version or version == "0.0.0.0":
            continue
        if not location:
            base = environ.get("ProgramFiles(x86)") if scope == "machine" else environ.get("LOCALAPPDATA")
            location = os.path.join(base or "", "Microsoft", "EdgeWebView", "Application")
        dll = os.path.join(location, version, "EBWebView", "x64", "EmbeddedBrowserWebView.dll")
        if os.path.isfile(dll):
            return {"version": version, "client_dll": dll, "scope": scope}
    return None


def find_loader(folders):
    """The first WebView2Loader.dll in folders, or None."""
    for folder in folders or ():
        if folder:
            path = os.path.join(folder, LOADER_NAME)
            if os.path.isfile(path):
                return os.path.abspath(path)
    return None


def loader_version(loader):
    """(version or None, HRESULT) from the loader's GetAvailableCoreWebView2BrowserVersionString."""
    lib = ctypes.WinDLL(loader)
    fn = lib.GetAvailableCoreWebView2BrowserVersionString
    fn.restype = HRESULT
    fn.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    out = ctypes.c_void_p()
    hr = fn(None, ctypes.byref(out))
    version = None
    if out.value:
        version = ctypes.wstring_at(out.value)
        api().CoTaskMemFree(out)
    return version, hr


def runtime_status(loader_folders=(), simulate_missing=False, environ=None):
    """Whether this PC can show the window: {installed, version, via ("loader" | "registry" | None), loader,
    client_dll, detail}. simulate_missing: answer as when GetAvailableCoreWebView2BrowserVersionString fails (the
    path a PC without the runtime takes; for tests and --simulate-no-webview2)."""
    loader = find_loader(loader_folders)
    status = {"installed": False, "version": None, "via": None, "loader": loader, "client_dll": None, "detail": ""}
    if simulate_missing:
        status["detail"] = ("GetAvailableCoreWebView2BrowserVersionString failed (simulated): the WebView2 Runtime "
                            "is not installed")
        return status
    if loader:
        try:
            version, hr = loader_version(loader)
        except (OSError, AttributeError) as error:
            version, hr = None, None
            status["detail"] = "%s could not be used: %s" % (LOADER_NAME, error)
        if version and hr is not None and hr >= 0:
            status.update(installed=True, version=version, via="loader",
                          detail="WebView2 Runtime %s (through %s)" % (version, LOADER_NAME))
            return status
        if hr is not None:
            status["detail"] = ("GetAvailableCoreWebView2BrowserVersionString failed (0x%08X): the WebView2 Runtime "
                                "is not installed" % (hr & 0xFFFFFFFF))
            return status
    found = registry_runtime(environ)
    if found:
        status.update(installed=True, version=found["version"], via="registry", client_dll=found["client_dll"],
                      detail="WebView2 Runtime %s (installed for the %s)" % (
                          found["version"], "whole PC" if found["scope"] == "machine" else "user"))
        return status
    status["detail"] = status["detail"] or "the WebView2 Runtime is not installed"
    return status


# ---------------------------------------------------------------- DPI and placement

def set_dpi_awareness():
    """Per-monitor v2 for this process (the launcher's manifest says so already; python.exe's does not). Returns
    "process", "thread" or None."""
    a = api()
    if a.SetProcessDpiAwarenessContext and a.SetProcessDpiAwarenessContext(
            wt.HANDLE(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
        return "process"
    if a.SetThreadDpiAwarenessContext and a.SetThreadDpiAwarenessContext(
            wt.HANDLE(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
        return "thread"
    return None


def scale(value, dpi):
    return int(round(value * dpi / 96.0))


def placement(client_dip, dpi, work, frame, fill=FILL_WORK_AREA):
    """Where a new window goes: its client area is client_dip device-independent pixels at dpi, unless that does not
    fit into `fill` of the work area (then it shrinks); centred in the work area.

    work = (left, top, right, bottom) of the monitor's work area; frame = (left, top, right, bottom) widths of the
    window's border and caption at that dpi. Returns {x, y, width, height, client: [w, h], clamped, scale}."""
    client_w, client_h = scale(client_dip[0], dpi), scale(client_dip[1], dpi)
    outer_w = client_w + frame[0] + frame[2]
    outer_h = client_h + frame[1] + frame[3]
    work_w, work_h = work[2] - work[0], work[3] - work[1]
    max_w, max_h = int(work_w * fill), int(work_h * fill)
    clamped = outer_w > max_w or outer_h > max_h
    outer_w, outer_h = min(outer_w, max_w), min(outer_h, max_h)
    return {"x": work[0] + (work_w - outer_w) // 2, "y": work[1] + (work_h - outer_h) // 2,
            "width": outer_w, "height": outer_h,
            "client": [outer_w - frame[0] - frame[2], outer_h - frame[1] - frame[3]],
            "clamped": clamped, "scale": dpi / 96.0}


def message_font(dpi):
    """An HFONT of the system's message font at dpi (the caller deletes it), or None."""
    a = api()
    metrics = NONCLIENTMETRICSW()
    metrics.cbSize = ctypes.sizeof(NONCLIENTMETRICSW)
    if a.SystemParametersInfoForDpi:
        ok = a.SystemParametersInfoForDpi(SPI_GETNONCLIENTMETRICS, metrics.cbSize, ctypes.byref(metrics), 0, dpi)
    else:
        ok = False
    if not ok:
        return None
    return a.CreateFontIndirectW(ctypes.byref(metrics.lfMessageFont))


def message_box(hwnd, text, title="rbench", flags=MB_OK | MB_ICONINFORMATION):
    """MessageBoxW; returns the button (IDOK, IDYES, ...)."""
    return api().MessageBoxW(hwnd or None, text, title, flags)


# ---------------------------------------------------------------- the PNG of a window

def png_bytes(width, height, bgra):
    """An RGB PNG from top-down 32-bit BGRA rows (stdlib zlib only)."""
    if len(bgra) < width * height * 4:
        raise ValueError("%d bytes do not hold %d x %d BGRA pixels" % (len(bgra), width, height))
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        raw.append(0)
        raw += rgb

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)) +
            chunk(b"IDAT", zlib.compress(bytes(raw), 9)) + chunk(b"IEND", b""))


def snapshot_png(hwnd, path):
    """PrintWindow(PW_RENDERFULLCONTENT) of a window into a PNG file: {printed, width, height, colours}."""
    a = api()
    rect = wt.RECT()
    a.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise WebView2Error("the window has no size")
    screen = a.GetDC(None)
    memory = a.CreateCompatibleDC(screen)
    bitmap = a.CreateCompatibleBitmap(screen, width, height)
    old = a.SelectObject(memory, bitmap)
    try:
        printed = a.PrintWindow(hwnd, memory, PW_RENDERFULLCONTENT)
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        info = ctypes.create_string_buffer(header + b"\0" * 16)
        pixels = ctypes.create_string_buffer(width * height * 4)
        a.GetDIBits(memory, bitmap, 0, height, pixels, info, 0)
    finally:
        a.SelectObject(memory, old)
        a.DeleteObject(bitmap)
        a.DeleteDC(memory)
        a.ReleaseDC(None, screen)
    data = pixels.raw
    colours = {data[i:i + 3] for i in range(0, len(data), 4 * 97)}
    with open(path, "wb") as handle:
        handle.write(png_bytes(width, height, data))
    return {"printed": bool(printed), "width": width, "height": height, "colours_sampled": len(colours)}


# ---------------------------------------------------------------- origins

def origin_of(url):
    parts = urllib.parse.urlsplit(url)
    port = parts.port or {"http": 80, "https": 443}.get(parts.scheme)
    return "%s://%s:%s" % (parts.scheme, (parts.hostname or "").lower(), port)


def same_origin(url, origin, frame=False):
    """True when url belongs to origin (a blob: of that origin too); frames may also show about:blank/srcdoc."""
    if not isinstance(url, str):
        return False
    if frame and url in ("about:blank", "about:srcdoc"):
        return True
    if url.startswith("blob:"):
        url = url[5:]
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.username or parts.password:
            return False
        return origin_of(url) == origin_of(origin)
    except ValueError:
        return False


def without_query(url):
    """The address without its query and fragment (what may go into a log: the start secret is a query)."""
    try:
        parts = urllib.parse.urlsplit(url)
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except ValueError:
        return "?"


# ---------------------------------------------------------------- the plain window

_windows = {}                       # hwnd -> HostWindow
_windows_lock = threading.Lock()
_creating = threading.local()
_class_lock = threading.Lock()
_class_registered = False
_proc_ref = None
_activate_message = None


def activate_message():
    """The registered message a second start posts to the first one's window."""
    global _activate_message
    if _activate_message is None:
        _activate_message = api().RegisterWindowMessageW(ACTIVATE_MESSAGE_NAME)
    return _activate_message


def _window_proc(hwnd, msg, wparam, lparam):
    with _windows_lock:
        window = _windows.get(hwnd)
        if window is None:
            window = getattr(_creating, "window", None)
            if window is not None:
                window.hwnd = hwnd
                _windows[hwnd] = window
    if window is not None:
        try:
            result = window.handle_message(msg, wparam, lparam)
        except Exception as error:          # noqa: a window procedure must not raise
            result = None
            try:
                window.log("window message 0x%04X failed: %s: %s" % (msg, type(error).__name__, error))
            except Exception:
                pass
        if msg == WM_NCDESTROY:
            with _windows_lock:
                _windows.pop(hwnd, None)
        if result is not None:
            return result
    return api().DefWindowProcW(hwnd, msg, wparam, lparam)


def _register_class():
    global _class_registered, _proc_ref
    with _class_lock:
        if _class_registered:
            return
        a = api()
        instance = a.GetModuleHandleW(None)
        _proc_ref = WNDPROC(_window_proc)
        icon = a.LoadIconW(instance, ctypes.c_void_p(1)) or a.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
        small = a.LoadImageW(instance, ctypes.c_void_p(1), IMAGE_ICON, 16, 16, LR_DEFAULTCOLOR) or icon
        cls = WNDCLASSEXW(ctypes.sizeof(WNDCLASSEXW), CS_HREDRAW | CS_VREDRAW, _proc_ref, 0, 0, instance, icon,
                          a.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)), wt.HBRUSH(COLOR_BTNFACE + 1), None,
                          CLASS_NAME, small)
        if not a.RegisterClassExW(ctypes.byref(cls)) and last_error() != 1410:      # 1410: already registered
            raise WebView2Error("RegisterClassExW failed: %d" % last_error())
        _class_registered = True


def com_initialize():
    """CoInitializeEx(apartment threaded) on this thread; True when this call must be paired with CoUninitialize."""
    hr = api().CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    if hr == RPC_E_CHANGED_MODE:
        raise WebView2Error("this thread is already a multi-threaded COM apartment: a window needs its own thread")
    if hr < 0:
        raise WebView2Error("CoInitializeEx failed: 0x%08X" % (hr & 0xFFFFFFFF))
    return True


class HostWindow:
    """A top-level window of class rbench-window, sized for its monitor's DPI. Hooks (set them before run()):

        on_close(window) -> bool            WM_CLOSE: True destroys the window (default)
        on_query_end_session(window, lparam) -> bool     WM_QUERYENDSESSION (default True)
        on_end_session(window, ending, lparam)           WM_ENDSESSION
        on_activate_request(window)         a second start of the app asks this one to come to the front
        on_timer(window, timer_id), on_command(window, control_id, code), on_destroy(window)
        on_dpi_changed(window, dpi)
    """

    style = WS_OVERLAPPEDWINDOW
    ex_style = WS_EX_APPWINDOW

    def __init__(self, title="rbench", size_dip=DEFAULT_SIZE_DIP, min_dip=MIN_SIZE_DIP, log=None, visible=True,
                 activate=True, topmost=False, background=None, dialog_keys=False):
        self.title = title
        self.size_dip = tuple(size_dip)
        self.min_dip = tuple(min_dip) if min_dip else None
        self.log = log if log is not None else (lambda text: None)
        self.visible = visible
        self.activate = activate
        self.topmost = topmost
        self.background = background
        self.dialog_keys = dialog_keys
        self.quit_on_destroy = True
        self.hwnd = None
        self.thread_id = None
        self.destroyed = threading.Event()
        self.created = threading.Event()
        self.placed = None
        self.props = {}
        self._brush = None
        self._calls = []
        self._calls_lock = threading.Lock()
        self.on_close = None
        self.on_query_end_session = None
        self.on_end_session = None
        self.on_activate_request = None
        self.on_timer = None
        self.on_command = None
        self.on_destroy = None
        self.on_dpi_changed = None

    # ------------------------------------------------------------ life

    @property
    def alive(self):
        return self.hwnd is not None and not self.destroyed.is_set()

    def create(self):
        """Make the (hidden) window on this thread and place it; returns the HWND."""
        a = api()
        _register_class()
        self.thread_id = threading.get_ident()
        if self.background is not None:
            r, g, b = self.background
            self._brush = a.CreateSolidBrush(r | (g << 8) | (b << 16))
        ex_style = self.ex_style | (WS_EX_TOPMOST if self.topmost else 0)
        _creating.window = self
        try:
            hwnd = a.CreateWindowExW(ex_style, CLASS_NAME, self.title, self.style, CW_USEDEFAULT, CW_USEDEFAULT,
                                     CW_USEDEFAULT, CW_USEDEFAULT, None, None, a.GetModuleHandleW(None), None)
        finally:
            _creating.window = None
        if not hwnd:
            raise WebView2Error("CreateWindowExW failed: %d" % last_error())
        self.hwnd = hwnd
        with _windows_lock:
            _windows[hwnd] = self
        for name, value in self.props.items():
            a.SetPropW(hwnd, name, wt.HANDLE(value))
        self.place()
        self._set_icons()
        self.created.set()
        return hwnd

    def set_prop(self, name, value):
        """A window property (an integer), set at create() or at once when the window exists."""
        self.props[name] = int(value)
        if self.alive:
            api().SetPropW(self.hwnd, name, wt.HANDLE(int(value)))

    def dpi(self):
        a = api()
        if self.hwnd and a.GetDpiForWindow:
            value = a.GetDpiForWindow(self.hwnd)
            if value:
                return value
        if a.GetDpiForSystem:
            return a.GetDpiForSystem() or 96
        return 96

    def frame(self, dpi):
        """(left, top, right, bottom) widths of the border and caption around the client area at dpi."""
        a = api()
        rect = wt.RECT(0, 0, 100, 100)
        if a.AdjustWindowRectExForDpi:
            a.AdjustWindowRectExForDpi(ctypes.byref(rect), self.style, False, self.ex_style, dpi)
        else:
            a.AdjustWindowRectEx(ctypes.byref(rect), self.style, False, self.ex_style)
        return (-rect.left, -rect.top, rect.right - 100, rect.bottom - 100)

    def work_area(self):
        a = api()
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        monitor = a.MonitorFromWindow(self.hwnd, MONITOR_DEFAULTTONEAREST)
        if monitor and a.GetMonitorInfoW(monitor, ctypes.byref(info)):
            work = info.rcWork
            return (work.left, work.top, work.right, work.bottom)
        return (0, 0, 1280, 800)

    def place(self):
        dpi = self.dpi()
        self.placed = placement(self.size_dip, dpi, self.work_area(), self.frame(dpi))
        self.placed["dpi"] = dpi
        api().SetWindowPos(self.hwnd, None, self.placed["x"], self.placed["y"], self.placed["width"],
                           self.placed["height"], SWP_NOZORDER | SWP_NOACTIVATE)
        return self.placed

    def _set_icons(self):
        a = api()
        instance = a.GetModuleHandleW(None)
        dpi = self.dpi()
        for which, metric in ((ICON_BIG, SM_CXICON), (ICON_SMALL, SM_CXSMICON)):
            size = a.GetSystemMetricsForDpi(metric, dpi) if a.GetSystemMetricsForDpi else (32 if which else 16)
            icon = a.LoadImageW(instance, ctypes.c_void_p(1), IMAGE_ICON, size, size, LR_DEFAULTCOLOR)
            if icon:
                a.SendMessageW(self.hwnd, WM_SETICON, which, icon)

    def dark_title_bar(self):
        a = api()
        if a.DwmSetWindowAttribute and self.hwnd:
            value = wt.BOOL(1)
            a.DwmSetWindowAttribute(self.hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(value),
                                    ctypes.sizeof(value))

    def show(self):
        a = api()
        if not self.visible:
            return
        if self.topmost:
            a.SetWindowPos(self.hwnd, wt.HWND(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        a.ShowWindow(self.hwnd, SW_SHOWNORMAL if self.activate else SW_SHOWNOACTIVATE)
        if self.activate:
            a.SetForegroundWindow(self.hwnd)

    def after_create(self):
        """What a subclass starts once the window exists and shows (WebViewWindow: the WebView2)."""

    def run(self):
        """Make, show and serve the window on this thread until it is destroyed (COM initialised here)."""
        com_initialize()
        try:
            self.create()
            self.show()
            self.after_create()
            return self.run_loop()
        finally:
            api().CoUninitialize()

    def run_loop(self):
        a = api()
        msg = wt.MSG()
        while True:
            got = a.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if got == 0:
                return int(msg.wParam)
            if got < 0:
                raise WebView2Error("GetMessageW failed: %d" % last_error())
            if self.dialog_keys and self.alive and a.IsDialogMessageW(self.hwnd, ctypes.byref(msg)):
                continue
            a.TranslateMessage(ctypes.byref(msg))
            a.DispatchMessageW(ctypes.byref(msg))

    def pump(self, seconds=0.0):
        """Dispatch the waiting messages of this thread (tests, and the waits of the UI thread)."""
        a = api()
        msg = wt.MSG()
        end = time.monotonic() + seconds
        while True:
            while a.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):        # PM_REMOVE
                a.TranslateMessage(ctypes.byref(msg))
                a.DispatchMessageW(ctypes.byref(msg))
            if time.monotonic() >= end:
                return
            time.sleep(0.01)

    def close(self):
        """Ask the window to close (any thread): WM_CLOSE, which on_close may refuse."""
        if self.alive:
            api().PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def destroy(self):
        """Destroy the window (its own thread only; other threads: call(window.destroy))."""
        if self.alive:
            api().DestroyWindow(self.hwnd)

    def set_title(self, text):
        self.title = text
        if self.alive:
            api().SetWindowTextW(self.hwnd, text)

    def client_size(self):
        rect = wt.RECT()
        api().GetClientRect(self.hwnd, ctypes.byref(rect))
        return [rect.right - rect.left, rect.bottom - rect.top]

    def window_rect(self):
        rect = wt.RECT()
        api().GetWindowRect(self.hwnd, ctypes.byref(rect))
        return [rect.left, rect.top, rect.right, rect.bottom]

    def bring_to_front(self):
        a = api()
        if not self.alive:
            return
        if a.IsIconic(self.hwnd) or not a.IsWindowVisible(self.hwnd):
            a.ShowWindow(self.hwnd, SW_RESTORE)
        a.SetForegroundWindow(self.hwnd)

    # ------------------------------------------------------------ calls from other threads

    def call(self, fn, *args, wait=True, timeout=None):
        """Run fn(*args) on the window's thread and return its result (raise its exception). On that thread it runs
        at once. Raises WindowGone when the window does not exist (any more) and TimeoutError after timeout."""
        if threading.get_ident() == self.thread_id:
            return fn(*args)
        if not self.alive:
            raise WindowGone("the window is gone")
        item = {"fn": fn, "args": args, "done": threading.Event(), "result": None, "error": None}
        with self._calls_lock:
            self._calls.append(item)
        if not api().PostMessageW(self.hwnd, WM_APP_CALL, 0, 0):
            with self._calls_lock:
                if item in self._calls:
                    self._calls.remove(item)
            raise WindowGone("the window does not take messages any more")
        if not wait:
            return None
        if not item["done"].wait(timeout):
            raise TimeoutError("the window's thread did not answer within %s s" % timeout)
        if item["error"] is not None:
            raise item["error"]
        return item["result"]

    def post(self, fn, *args):
        """Queue fn(*args) to run on the window's thread after the current message (also from that thread: a COM
        event handler must not open a dialog inside the event). False when the window is gone."""
        if not self.alive:
            return False
        item = {"fn": fn, "args": args, "done": threading.Event(), "result": None, "error": None}
        with self._calls_lock:
            self._calls.append(item)
        if api().PostMessageW(self.hwnd, WM_APP_CALL, 0, 0):
            return True
        with self._calls_lock:
            if item in self._calls:
                self._calls.remove(item)
        return False

    def _run_calls(self):
        while True:
            with self._calls_lock:
                if not self._calls:
                    return
                item = self._calls.pop(0)
            try:
                item["result"] = item["fn"](*item["args"])
            except BaseException as error:  # noqa: handed to the caller
                item["error"] = error
            item["done"].set()

    def _fail_calls(self):
        with self._calls_lock:
            pending, self._calls = self._calls, []
        for item in pending:
            item["error"] = WindowGone("the window was destroyed")
            item["done"].set()

    # ------------------------------------------------------------ messages

    def handle_message(self, msg, wparam, lparam):
        """The window procedure of this window: a result, or None for DefWindowProcW."""
        a = api()
        if msg == WM_APP_CALL:
            self._run_calls()
            return 0
        if msg == activate_message() and msg:
            if self.on_activate_request is not None:
                self.on_activate_request(self)
            else:
                self.bring_to_front()
            return 0
        if msg == WM_GETMINMAXINFO and self.min_dip and self.hwnd:
            info = MINMAXINFO.from_address(lparam)
            dpi = self.dpi()
            frame = self.frame(dpi)
            info.ptMinTrackSize.x = scale(self.min_dip[0], dpi) + frame[0] + frame[2]
            info.ptMinTrackSize.y = scale(self.min_dip[1], dpi) + frame[1] + frame[3]
            return 0
        if msg == WM_DPICHANGED:
            rect = wt.RECT.from_address(lparam)
            a.SetWindowPos(self.hwnd, None, rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top,
                           SWP_NOZORDER | SWP_NOACTIVATE)
            if self.on_dpi_changed is not None:
                self.on_dpi_changed(self, wparam & 0xFFFF)
            return 0
        if msg == WM_ERASEBKGND and self._brush:
            rect = wt.RECT()
            a.GetClientRect(self.hwnd, ctypes.byref(rect))
            a.FillRect(wt.HDC(wparam), ctypes.byref(rect), self._brush)
            return 1
        if msg == WM_CLOSE:
            if self.on_close is None or self.on_close(self):
                a.DestroyWindow(self.hwnd)
            return 0
        if msg == WM_QUERYENDSESSION:
            if self.on_query_end_session is None:
                return 1
            return 1 if self.on_query_end_session(self, lparam & 0xFFFFFFFF) else 0
        if msg == WM_ENDSESSION:
            if self.on_end_session is not None:
                self.on_end_session(self, bool(wparam), lparam & 0xFFFFFFFF)
            return 0
        if msg == WM_TIMER and self.on_timer is not None:
            self.on_timer(self, wparam)
            return 0
        if msg == WM_COMMAND and self.on_command is not None and lparam:
            self.on_command(self, wparam & 0xFFFF, (wparam >> 16) & 0xFFFF)
            return 0
        if msg == WM_DESTROY:
            try:
                if self.on_destroy is not None:
                    self.on_destroy(self)
            finally:
                self.destroyed.set()
                self._fail_calls()
                if self._brush:
                    a.DeleteObject(self._brush)
                    self._brush = None
                if self.quit_on_destroy:
                    a.PostQuitMessage(0)
            return 0
        return None

    # ------------------------------------------------------------ child controls (the --browser window)

    def add_control(self, kind, text, x, y, width, height, control_id, style=0, font=None):
        """A child control (STATIC, BUTTON, ...) at device-independent pixel coordinates."""
        a = api()
        dpi = self.dpi()
        hwnd = a.CreateWindowExW(0, kind, text, WS_CHILD | WS_VISIBLE | style, scale(x, dpi), scale(y, dpi),
                                 scale(width, dpi), scale(height, dpi), self.hwnd, wt.HMENU(control_id),
                                 a.GetModuleHandleW(None), None)
        if hwnd and font:
            a.SendMessageW(hwnd, WM_SETFONT, font, 1)
        return hwnd


# ---------------------------------------------------------------- the WebView2 window

class WebViewWindow(HostWindow):
    """A HostWindow with the WebView2 control filling it, showing `url` (its origin is the only one allowed).

    Hooks besides HostWindow's: on_ready(window) once the page started loading; on_navigation(window, info) after
    each completed navigation ({ok, status, uri}); on_blocked(window, how, uri) for each address kept out ("navigation",
    "frame", "new_window"); on_failed(window, text) when the WebView2 cannot be made or its browser process ends."""

    # ICoreWebView2Environment
    ENV_CREATE_CONTROLLER, ENV_BROWSER_VERSION = 3, 5
    # ICoreWebView2Controller
    CTL_GET_IS_VISIBLE, CTL_PUT_IS_VISIBLE, CTL_GET_BOUNDS, CTL_PUT_BOUNDS, CTL_GET_ZOOM = 3, 4, 5, 6, 7
    CTL_MOVE_FOCUS, CTL_GET_PARENT, CTL_NOTIFY_MOVED, CTL_CLOSE, CTL_GET_WEBVIEW = 12, 21, 23, 24, 25
    # ICoreWebView2
    WV_GET_SETTINGS, WV_GET_SOURCE, WV_NAVIGATE = 3, 4, 5
    WV_ADD_NAVIGATION_STARTING, WV_ADD_NAVIGATION_COMPLETED, WV_ADD_FRAME_NAVIGATION_STARTING = 7, 15, 17
    WV_ADD_PERMISSION_REQUESTED, WV_ADD_PROCESS_FAILED, WV_EXECUTE_SCRIPT, WV_RELOAD = 23, 25, 29, 31
    WV_GET_BROWSER_PID, WV_ADD_NEW_WINDOW_REQUESTED, WV_GET_DOCUMENT_TITLE = 37, 44, 48
    # ICoreWebView2Settings
    SET_PUT_WEB_MESSAGE, SET_PUT_STATUS_BAR, SET_PUT_DEVTOOLS, SET_PUT_HOST_OBJECTS = 6, 10, 12, 16
    SET_GETTERS = (3, 5, 7, 9, 11, 13, 15, 17, 19)
    # event arguments
    NAV_GET_URI, NAV_PUT_CANCEL = 3, 8                          # ICoreWebView2NavigationStartingEventArgs
    DONE_GET_IS_SUCCESS, DONE_GET_ERROR_STATUS = 3, 4           # ICoreWebView2NavigationCompletedEventArgs
    NEW_GET_URI, NEW_PUT_HANDLED = 3, 6                         # ICoreWebView2NewWindowRequestedEventArgs
    PERM_GET_URI, PERM_GET_KIND, PERM_PUT_STATE = 3, 4, 7       # ICoreWebView2PermissionRequestedEventArgs
    FAIL_GET_KIND = 3                                           # ICoreWebView2ProcessFailedEventArgs
    PERMISSION_DENY = 2
    WEB_ERROR_CANCELLED = 14                                    # COREWEBVIEW2_WEB_ERROR_STATUS_OPERATION_CANCELED
    PROCESS_BROWSER_EXITED, PROCESS_RENDER_EXITED, PROCESS_RENDER_UNRESPONSIVE = 0, 1, 2

    def __init__(self, url, user_data_dir, runtime, title="rbench", origin=None, devtools=False, log=None,
                 **window_options):
        window_options.setdefault("background", DARK_BACKGROUND)
        HostWindow.__init__(self, title=title, log=log, **window_options)
        self.url = url
        self.origin = origin or origin_of(url)
        self.user_data_dir = user_data_dir
        self.runtime = runtime or {}
        self.devtools = devtools
        self.env = self.controller = self.webview = None
        self.facts = {"qi_iids": set()}
        self.ready = threading.Event()
        self.failed = None
        self.blocked = []
        self.navigations = []
        self.denied_permissions = []
        self._handlers = []
        self.on_ready = None
        self.on_navigation = None
        self.on_blocked = None
        self.on_failed = None

    def _handler(self, callback, invoke_type=INVOKE_RESULT_T):
        handler = Handler(callback, self.log, invoke_type, self.facts["qi_iids"])
        self._handlers.append(handler)
        return handler

    # ------------------------------------------------------------ making the WebView2

    def after_create(self):
        self.dark_title_bar()
        try:
            self._create_environment()
        except (WebView2Error, OSError, AttributeError) as error:
            self._fail("the WebView2 could not be started: %s" % error)

    def _create_environment(self):
        os.makedirs(self.user_data_dir, exist_ok=True)
        handler = self._handler(self._on_environment)
        loader = self.runtime.get("loader")
        if loader and self.runtime.get("via") == "loader":
            self.facts["environment_via"] = LOADER_NAME
            create = ctypes.WinDLL(loader).CreateCoreWebView2EnvironmentWithOptions
            create.restype = HRESULT
            create.argtypes = [wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
            hr = create(None, self.user_data_dir, None, handler.ptr)
        else:
            dll = self.runtime.get("client_dll") or (registry_runtime() or {}).get("client_dll")
            if not dll:
                raise WebView2Error("the WebView2 Runtime is not installed")
            self.facts["environment_via"] = "EmbeddedBrowserWebView.dll of the installed runtime"
            create = ctypes.WinDLL(dll).CreateWebViewEnvironmentWithOptionsInternal
            create.restype = HRESULT
            create.argtypes = [ctypes.c_bool, ctypes.c_int, wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
            hr = create(True, 0, self.user_data_dir, None, handler.ptr)
        if hr < 0:
            raise WebView2Error("creating the WebView2 environment failed: 0x%08X" % (hr & 0xFFFFFFFF))

    def _fail(self, text):
        self.failed = text
        self.log(text)
        if self.on_failed is not None and not self.post(self.on_failed, self, text):
            self.on_failed(self, text)

    def _on_environment(self, hr, env):
        if hr < 0 or not env:
            self._fail("the WebView2 environment failed: 0x%08X" % (hr & 0xFFFFFFFF))
            return
        com_addref(env)
        self.env = env
        self.facts["browser_version"] = com_get_string(env, self.ENV_BROWSER_VERSION)
        handler = self._handler(self._on_controller)
        com_call(env, self.ENV_CREATE_CONTROLLER, [wt.HWND, ctypes.c_void_p], self.hwnd, handler.ptr)

    def _on_controller(self, hr, controller):
        if hr < 0 or not controller:
            self._fail("the WebView2 controller failed: 0x%08X" % (hr & 0xFFFFFFFF))
            return
        if not self.alive:
            return
        com_addref(controller)
        self.controller = controller
        self.webview = com_get_ptr(controller, self.CTL_GET_WEBVIEW)
        self._configure()
        self._register_events()
        self.resize()
        self.facts.update(self.self_check())
        com_call(self.webview, self.WV_NAVIGATE, [wt.LPCWSTR], self.url)
        self.ready.set()
        if self.on_ready is not None:
            self.on_ready(self)

    def _configure(self):
        settings = com_get_ptr(self.webview, self.WV_GET_SETTINGS)
        try:
            com_call(settings, self.SET_PUT_DEVTOOLS, [wt.BOOL], 1 if self.devtools else 0)
            com_call(settings, self.SET_PUT_STATUS_BAR, [wt.BOOL], 0)
            com_call(settings, self.SET_PUT_HOST_OBJECTS, [wt.BOOL], 0)
            com_call(settings, self.SET_PUT_WEB_MESSAGE, [wt.BOOL], 0)
            self.facts["settings"] = [com_get_bool(settings, index) for index in self.SET_GETTERS]
        finally:
            com_release(settings)

    def _add_event(self, index, callback):
        handler = self._handler(callback, INVOKE_EVENT_T)
        token = ctypes.c_int64()
        com_call(self.webview, index, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int64)], handler.ptr,
                 ctypes.byref(token))
        return token.value

    def _register_events(self):
        self._add_event(self.WV_ADD_NAVIGATION_STARTING, lambda sender, args: self._on_navigation_starting(args))
        self._add_event(self.WV_ADD_FRAME_NAVIGATION_STARTING,
                        lambda sender, args: self._on_navigation_starting(args, frame=True))
        self._add_event(self.WV_ADD_NAVIGATION_COMPLETED, lambda sender, args: self._on_navigation_completed(args))
        self._add_event(self.WV_ADD_NEW_WINDOW_REQUESTED, lambda sender, args: self._on_new_window(args))
        self._add_event(self.WV_ADD_PERMISSION_REQUESTED, lambda sender, args: self._on_permission(args))
        self._add_event(self.WV_ADD_PROCESS_FAILED, lambda sender, args: self._on_process_failed(args))

    def self_check(self):
        """What the WebView2 says about itself (read back through its getters: the method numbers are right when
        these agree with what was set)."""
        facts = {}
        parent = wt.HWND()
        com_call(self.controller, self.CTL_GET_PARENT, [ctypes.POINTER(wt.HWND)], ctypes.byref(parent))
        facts["parent_is_our_window"] = parent.value == self.hwnd
        bounds = wt.RECT()
        com_call(self.controller, self.CTL_GET_BOUNDS, [ctypes.POINTER(wt.RECT)], ctypes.byref(bounds))
        facts["bounds"] = [bounds.left, bounds.top, bounds.right, bounds.bottom]
        facts["client"] = self.client_size()
        facts["is_visible"] = com_get_bool(self.controller, self.CTL_GET_IS_VISIBLE)
        facts["zoom_factor"] = com_get_int(self.controller, self.CTL_GET_ZOOM, ctypes.c_double)
        facts["browser_pid"] = com_get_int(self.webview, self.WV_GET_BROWSER_PID, ctypes.c_uint32)
        return facts

    # ------------------------------------------------------------ events

    def _blocked(self, how, uri):
        self.blocked.append((how, uri))
        self.log("WebView2: %s to %s not followed in rbench's window" % (how, without_query(uri)))
        if self.on_blocked is not None:
            self.post(self.on_blocked, self, how, uri)

    def _on_navigation_starting(self, args, frame=False):
        uri = com_get_string(args, self.NAV_GET_URI)
        if same_origin(uri, self.origin, frame=frame):
            return
        com_call(args, self.NAV_PUT_CANCEL, [wt.BOOL], 1)
        self._blocked("frame" if frame else "navigation", uri)

    def _on_navigation_completed(self, args):
        info = {"ok": com_get_bool(args, self.DONE_GET_IS_SUCCESS),
                "status": com_get_int(args, self.DONE_GET_ERROR_STATUS),
                "uri": without_query(self.source())}
        self.navigations.append(info)
        if not info["ok"] and info["status"] != self.WEB_ERROR_CANCELLED:     # a cancelled one is logged already
            self.log("WebView2: loading %s failed (web error status %d)" % (info["uri"], info["status"]))
        if self.on_navigation is not None:
            self.on_navigation(self, info)

    def _on_new_window(self, args):
        uri = com_get_string(args, self.NEW_GET_URI)
        com_call(args, self.NEW_PUT_HANDLED, [wt.BOOL], 1)          # no window is ever opened
        self._blocked("new_window", uri)

    def _on_permission(self, args):
        kind = com_get_int(args, self.PERM_GET_KIND)
        com_call(args, self.PERM_PUT_STATE, [ctypes.c_int], self.PERMISSION_DENY)
        self.denied_permissions.append(kind)
        self.log("WebView2: permission request (kind %d) denied" % kind)

    def _on_process_failed(self, args):
        kind = com_get_int(args, self.FAIL_GET_KIND)
        self.log("WebView2: a browser process failed (kind %d)" % kind)
        if kind in (self.PROCESS_RENDER_EXITED, self.PROCESS_RENDER_UNRESPONSIVE):
            try:
                com_call(self.webview, self.WV_RELOAD, [])
            except WebView2Error as error:
                self.log(str(error))
        elif kind == self.PROCESS_BROWSER_EXITED:
            self._fail("the WebView2 browser process ended")

    # ------------------------------------------------------------ use (on the window's thread)

    def source(self):
        return com_get_string(self.webview, self.WV_GET_SOURCE) if self.webview else ""

    def document_title(self):
        return com_get_string(self.webview, self.WV_GET_DOCUMENT_TITLE) if self.webview else ""

    def navigate(self, url):
        com_call(self.webview, self.WV_NAVIGATE, [wt.LPCWSTR], url)

    def execute_script(self, script, callback):
        """Run JavaScript in the page; callback(hresult, result_json_text or None) on this thread."""
        if not self.webview:
            raise WebView2Error("the WebView2 is not ready")

        def done(hr, result):
            text = ctypes.wstring_at(result) if result else None
            callback(hr, text)

        handler = self._handler(done)
        com_call(self.webview, self.WV_EXECUTE_SCRIPT, [wt.LPCWSTR, ctypes.c_void_p], script, handler.ptr)

    def evaluate(self, script, timeout=30.0):
        """From another thread: run script in the page and return its result (JSON-decoded)."""
        done = threading.Event()
        box = {}

        def callback(hr, text):
            box["hr"], box["text"] = hr, text
            done.set()

        self.call(self.execute_script, script, callback, timeout=timeout)
        if not done.wait(timeout):
            raise TimeoutError("the page did not answer the script within %s s" % timeout)
        if box["hr"] < 0:
            raise WebView2Error("ExecuteScript failed: 0x%08X" % (box["hr"] & 0xFFFFFFFF))
        return json.loads(box["text"]) if box["text"] else None

    def resize(self):
        if self.controller and self.alive:
            rect = wt.RECT()
            api().GetClientRect(self.hwnd, ctypes.byref(rect))
            com_call(self.controller, self.CTL_PUT_BOUNDS, [wt.RECT], rect)

    def focus_page(self):
        if self.controller:
            try:
                com_call(self.controller, self.CTL_MOVE_FOCUS, [ctypes.c_int], 0)       # programmatic
            except WebView2Error:
                pass

    def handle_message(self, msg, wparam, lparam):
        if msg == WM_SIZE:
            if self.controller:
                try:
                    if wparam == SIZE_MINIMIZED:
                        com_call(self.controller, self.CTL_PUT_IS_VISIBLE, [wt.BOOL], 0)
                    else:
                        com_call(self.controller, self.CTL_PUT_IS_VISIBLE, [wt.BOOL], 1)
                        self.resize()
                except WebView2Error as error:
                    self.log(str(error))
            return 0
        if msg in (WM_MOVE, WM_MOVING) and self.controller:
            try:
                com_call(self.controller, self.CTL_NOTIFY_MOVED, [])
            except WebView2Error:
                pass
            return None
        if msg == WM_ACTIVATE and (wparam & 0xFFFF) != WA_INACTIVE:
            self.focus_page()
            return None
        if msg == WM_SETFOCUS:
            self.focus_page()
            return 0
        if msg == WM_DESTROY:
            self._release()
        return HostWindow.handle_message(self, msg, wparam, lparam)

    def _release(self):
        if self.controller:
            try:
                com_call(self.controller, self.CTL_CLOSE, [])
            except WebView2Error:
                pass
        for name in ("webview", "controller", "env"):
            ptr = getattr(self, name)
            if ptr:
                try:
                    com_release(ptr)
                except OSError:
                    pass
            setattr(self, name, None)


# ---------------------------------------------------------------- windows of other processes

def find_windows(prop_value, class_name=CLASS_NAME):
    """The top-level windows of class_name whose INSTANCE_PROP equals prop_value (any process)."""
    a = api()
    found = []
    buffer = ctypes.create_unicode_buffer(64)

    def visit(hwnd, lparam):
        if a.GetClassNameW(hwnd, buffer, 64) and buffer.value == class_name:
            value = a.GetPropW(hwnd, INSTANCE_PROP)
            if value and int(value) == int(prop_value):
                found.append(hwnd)
        return True

    a.EnumWindows(WNDENUMPROC(visit), 0)
    return found


def window_process_id(hwnd):
    pid = wt.DWORD()
    api().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def is_windows():
    return sys.platform == "win32"
