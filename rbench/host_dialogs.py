# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The desktop host's bridge (design 2.3, 7.3.10): what the page cannot do itself, done by Windows.

DesktopBridge implements hostbridge.HostBridge:

  pick_file / pick_folder   the Common Item Dialog (IFileOpenDialog), owned by the app's window and run on its UI
                            thread (the API calls the bridge from its request threads: the call waits there); with no
                            window, on a thread of its own. Cancel answers None.
  open_path                 a folder in Explorer; a text file (LICENSE, NOTICE.md, a log) in its program or
                            Notepad; any other file is only selected in Explorer, never started.
  open_url                  the default browser, for GitHub and the PortWatch Lab's pages only (hostbridge.allowed_url).
  window_handle             the app's window: it owns the administrator prompts (broker, NVIDIA profile).
  confirm_close             "Stop the run and close?" while busy; True at once when not busy.

The titles and filters of the pickers come from hostbridge.FILE_PURPOSES / FOLDER_PURPOSES (api.py looks them up).
With dry_run (the self-test), nothing is opened and no question is asked: each call is recorded in `calls`.
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading

from . import hostbridge, webview2

CLSID_FILE_OPEN_DIALOG = "{DC1C5A9C-E88A-4DDE-A5A1-60F82A20AEF7}"
IID_IFILE_OPEN_DIALOG = "{D57C7288-D4AD-4768-BE02-9D969532D960}"
IID_ISHELL_ITEM = "{43826D1E-E718-42EE-BC55-A1E261C37BFE}"
CLSCTX_INPROC_SERVER = 0x1
HRESULT_CANCELLED = -2147023673                 # HRESULT_FROM_WIN32(ERROR_CANCELLED)
# IFileOpenDialog (IModalWindow, then IFileDialog)
SHOW, SET_FILE_TYPES, SET_FILE_TYPE_INDEX, SET_OPTIONS, GET_OPTIONS = 3, 4, 5, 9, 10
SET_DEFAULT_FOLDER, SET_FOLDER, SET_FILE_NAME, SET_TITLE, GET_RESULT = 11, 12, 15, 17, 20
THIS_PC = "::{20D04FE0-3AEA-1069-A2D8-08002B30309D}"        # the shell's name for "This PC", where the drives are
# IShellItem
ITEM_GET_DISPLAY_NAME = 5
SIGDN_FILESYSPATH = -2147123200                 # 0x80058000
FOS_NOCHANGEDIR, FOS_PICKFOLDERS, FOS_FORCEFILESYSTEM = 0x8, 0x20, 0x40
FOS_PATHMUSTEXIST, FOS_FILEMUSTEXIST, FOS_DONTADDTORECENT = 0x800, 0x1000, 0x2000000
SW_SHOWNORMAL = 1
SE_ERR_NOASSOC = 31
TEXT_EXTENSIONS = ("", ".txt", ".md", ".log", ".json", ".csv", ".ini", ".toml")
CLOSE_TEXT = "Stop the run and close?"
DIALOG_TIMEOUT_S = None                         # a dialog stays open as long as the user wants


class COMDLG_FILTERSPEC(ctypes.Structure):
    _fields_ = [("pszName", wt.LPCWSTR), ("pszSpec", wt.LPCWSTR)]


class _Shell:
    def __init__(self):
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self.ShellExecuteW = shell32.ShellExecuteW
        self.ShellExecuteW.restype = wt.HINSTANCE
        self.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
        self.SHCreateItemFromParsingName = shell32.SHCreateItemFromParsingName
        self.SHCreateItemFromParsingName.restype = webview2.HRESULT
        self.SHCreateItemFromParsingName.argtypes = [wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(webview2.GUID),
                                                     ctypes.POINTER(ctypes.c_void_p)]


_shell = None


def shell():
    global _shell
    if _shell is None:
        _shell = _Shell()
    return _shell


def _check(hr, what):
    if hr < 0:
        raise OSError("%s failed: 0x%08X" % (what, hr & 0xFFFFFFFF))
    return hr


def _call(ptr, index, argtypes, *args):
    return webview2.com_method(ptr, index, webview2.HRESULT, *argtypes)(*args)


def _shell_item(path):
    item = ctypes.c_void_p()
    _check(shell().SHCreateItemFromParsingName(path, None, ctypes.byref(webview2.GUID.of(IID_ISHELL_ITEM)),
                                               ctypes.byref(item)), "SHCreateItemFromParsingName")
    return item.value


def run_dialog(owner, title, filters=None, folders=False, folder=None, name=None, on_shown=None):
    """The Common Item Dialog on this thread (an STA with a message loop: the dialog runs its own). Returns the
    chosen file-system path, or None when cancelled. folder/name: where it opens and the name it proposes. Without a
    folder it opens where the user last chose something, as Windows keeps it for each program, and the first time at
    "This PC": Windows would take the folder that rbench runs in.
    on_shown(dialog_pointer) is called just before it shows (tests)."""
    a = webview2.api()
    dialog = ctypes.c_void_p()
    _check(a.CoCreateInstance(ctypes.byref(webview2.GUID.of(CLSID_FILE_OPEN_DIALOG)), None, CLSCTX_INPROC_SERVER,
                              ctypes.byref(webview2.GUID.of(IID_IFILE_OPEN_DIALOG)), ctypes.byref(dialog)),
           "CoCreateInstance(FileOpenDialog)")
    dialog = dialog.value
    try:
        options = wt.DWORD()
        _check(_call(dialog, GET_OPTIONS, [ctypes.POINTER(wt.DWORD)], ctypes.byref(options)), "GetOptions")
        wanted = options.value | FOS_FORCEFILESYSTEM | FOS_PATHMUSTEXIST | FOS_NOCHANGEDIR | FOS_DONTADDTORECENT
        wanted |= FOS_PICKFOLDERS if folders else FOS_FILEMUSTEXIST
        _check(_call(dialog, SET_OPTIONS, [wt.DWORD], wanted), "SetOptions")
        if title:
            _check(_call(dialog, SET_TITLE, [wt.LPCWSTR], title), "SetTitle")
        if filters and not folders:
            specs = (COMDLG_FILTERSPEC * len(filters))(*[COMDLG_FILTERSPEC(label, spec) for label, spec in filters])
            _check(_call(dialog, SET_FILE_TYPES, [wt.UINT, ctypes.c_void_p], len(filters), specs), "SetFileTypes")
            _check(_call(dialog, SET_FILE_TYPE_INDEX, [wt.UINT], 1), "SetFileTypeIndex")
        there = bool(folder and os.path.isdir(folder))
        try:
            item = _shell_item(os.path.abspath(folder) if there else THIS_PC)
        except OSError:
            item = None
        if item:
            try:
                _call(dialog, SET_FOLDER if there else SET_DEFAULT_FOLDER, [ctypes.c_void_p], item)
            finally:
                webview2.com_release(item)
        if name:
            _check(_call(dialog, SET_FILE_NAME, [wt.LPCWSTR], name), "SetFileName")
        if on_shown is not None:
            on_shown(dialog)
        hr = _call(dialog, SHOW, [wt.HWND], owner or None)
        if hr == HRESULT_CANCELLED:
            return None
        _check(hr, "the file dialog")
        item = ctypes.c_void_p()
        _check(_call(dialog, GET_RESULT, [ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(item)), "GetResult")
        try:
            text = ctypes.c_void_p()
            _check(_call(item.value, ITEM_GET_DISPLAY_NAME, [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                         SIGDN_FILESYSPATH, ctypes.byref(text)), "GetDisplayName")
            try:
                return ctypes.wstring_at(text.value)
            finally:
                a.CoTaskMemFree(text)
        finally:
            webview2.com_release(item.value)
    finally:
        webview2.com_release(dialog)


def _on_own_thread(fn, *args, **kwargs):
    """fn on a new STA thread (no window to own the dialog); its result or its exception."""
    box = {}

    def body():
        webview2.com_initialize()
        try:
            box["result"] = fn(*args, **kwargs)
        except BaseException as error:      # noqa: handed to the caller
            box["error"] = error
        finally:
            webview2.api().CoUninitialize()

    thread = threading.Thread(target=body, name="rbench-dialog", daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("result")


class DesktopBridge:
    """hostbridge.HostBridge for the desktop app. attach(window) once the window exists (a webview2.HostWindow);
    before that, and after it is gone, dialogs have no owner and run on their own thread."""

    def __init__(self, window=None, dry_run=False, log=None):
        self.window = window
        self.dry_run = dry_run
        self.log = log if log is not None else (lambda text: None)
        self.calls = []
        self.answers = {}                   # dry run: what pick_file / pick_folder answer ("file", "folder")
        self._lock = threading.Lock()

    def attach(self, window):
        self.window = window

    # ------------------------------------------------------------ the owner window

    def window_handle(self):
        window = self.window
        return int(window.hwnd) if window is not None and window.alive else 0

    def _on_ui_thread(self, fn, *args, **kwargs):
        window = self.window
        if window is not None and window.alive:
            try:
                return window.call(lambda: fn(window.hwnd, *args, **kwargs), timeout=DIALOG_TIMEOUT_S)
            except webview2.WindowGone:
                pass
        return _on_own_thread(fn, None, *args, **kwargs)

    # ------------------------------------------------------------ pickers

    def pick_file(self, title, filters, folder=None, name=None):
        with self._lock:
            self.calls.append(("pick_file", title))
        if self.dry_run:
            return self.answers.get("file")
        return self._on_ui_thread(run_dialog, title, filters=list(filters or ()), folders=False, folder=folder,
                                  name=name)

    def pick_folder(self, title, folder=None):
        with self._lock:
            self.calls.append(("pick_folder", title))
        if self.dry_run:
            return self.answers.get("folder")
        return self._on_ui_thread(run_dialog, title, folders=True, folder=folder)

    # ------------------------------------------------------------ Explorer and the browser

    def _execute(self, verb, target, parameters=None):
        code = shell().ShellExecuteW(self.window_handle() or None, verb, target, parameters, None, SW_SHOWNORMAL)
        return int(code or 0)

    def open_path(self, path):
        """A folder in Explorer; a text file in its program (Notepad when none is set); any other file selected in
        Explorer (never started)."""
        path = os.path.abspath(str(path))
        with self._lock:
            self.calls.append(("open_path", path))
        if not os.path.exists(path):
            raise FileNotFoundError("%s does not exist" % path)
        if self.dry_run:
            return
        if os.path.isdir(path):
            code = self._execute("open", path)
        elif os.path.splitext(path)[1].lower() in TEXT_EXTENSIONS:
            code = self._execute("open", path)
            if code == SE_ERR_NOASSOC:
                code = self._execute("open", "notepad.exe", '"%s"' % path)
        else:
            code = self._execute("open", "explorer.exe", '/select,"%s"' % path)
        if code <= 32:
            raise OSError("Windows could not open %s (ShellExecute %d)" % (path, code))

    def open_url(self, url):
        """The default browser, for hostbridge.allowed_url addresses only."""
        if not hostbridge.allowed_url(url):
            raise ValueError("%s: %r" % (hostbridge.ONLY_THESE, url))
        with self._lock:
            self.calls.append(("open_url", url))
        if self.dry_run:
            return
        code = self._execute("open", url)
        if code <= 32:
            raise OSError("the default browser could not be started (ShellExecute %d)" % code)

    # ------------------------------------------------------------ questions

    def _ask(self, text, flags):
        window = self.window
        owner = self.window_handle()
        if window is not None and window.alive:
            try:
                return window.call(webview2.message_box, owner, text, "rbench", flags)
            except webview2.WindowGone:
                owner = 0
        return webview2.message_box(owner, text, "rbench", flags)

    def confirm_close(self, busy, text=None):
        """True when the window may close: at once when not busy, else the user's answer to `text`."""
        with self._lock:
            self.calls.append(("confirm_close", bool(busy)))
        if not busy:
            return True
        if self.dry_run:
            return True
        answer = self._ask((text or CLOSE_TEXT) + "\n\nThe benchmark run is stopped the way Stop does it; the "
                           "runs still to come are skipped.", webview2.MB_YESNO | webview2.MB_ICONWARNING |
                           webview2.MB_DEFBUTTON2)
        return answer == webview2.IDYES

    def confirm_open_url(self, url):
        """Ask before the page's link opens in the default browser (design 2.3)."""
        with self._lock:
            self.calls.append(("confirm_open_url", url))
        if self.dry_run or not hostbridge.allowed_url(url):
            return False
        answer = self._ask("Open this page in your web browser?\n\n%s" % url,
                           webview2.MB_YESNO | webview2.MB_ICONQUESTION)
        return answer == webview2.IDYES


def check_interface(bridge):
    """The methods of hostbridge.HostBridge that `bridge` lacks (empty: it implements the interface)."""
    return [name for name in ("pick_file", "pick_folder", "open_path", "open_url", "window_handle", "confirm_close")
            if not callable(getattr(bridge, name, None))]
