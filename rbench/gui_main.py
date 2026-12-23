# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""rbench.exe: the desktop app (design 2.1, 2.3). The launcher runs main() of this module in its own Python.

    rbench.exe [--browser] [--fake] [--devtools] [--web <folder>]
    rbench.exe --selftest <out.json> [--web <folder>] [--simulate-no-webview2]
    rbench.exe --info <out.json>

What it does:
  * sys.stdout and sys.stderr (None in a windowed program) go to logs\app.log of the data root (rotated, 5 x 2 MB);
    a crash of native code writes the Python stacks to logs\crash.log;
  * one app per data root: a second start brings the first window to the front and ends (a named mutex
    Local\rbench-<hash of the data root>; the window is found by its class and a window property);
  * the engine's API listens on 127.0.0.1 (server.open_app); the window opens its one-time start address, and the
    page holds an HttpOnly cookie from then on;
  * the window is WebView2 (webview2.py). Without the WebView2 Runtime a message names Microsoft's download page and
    offers --browser: the same one-time address in the default browser (the same secret and cookie rules), with a
    small window that keeps rbench running ("Open in browser again", "Quit");
  * closing the window while this app runs a benchmark, a download, a build or a data move asks first
    (api.close_question): a run is then stopped the way Stop does it and the window closes once the engine has
    cleaned up (a forced stop after 60 s); tasks are cancelled;
  * the end of the Windows session (logoff, shutdown, an installer closing the app) during a run: WM_QUERYENDSESSION
    sets ShutdownBlockReasonCreate("Stopping a benchmark run") and asks for a forced stop by "shutdown" (the run sets
    abort and hurry); WM_ENDSESSION waits for the engine's clean-up for at most 4.5 s, then cancels the tasks, says
    bye to the capture broker and ends the server;
  * the page stays on its own origin; a https://github.com/ link is opened in the default browser after a question.

--selftest runs the window in fake mode over a fresh data root beside <out.json> (<out>.data), checks that it opens,
loads the page, that the page receives the event stream, that navigations away from the origin and new windows are
kept out, that the size follows the display's DPI and that the API reaches the host bridge; it saves a picture
<out>.png and writes everything to <out.json>. Exit code 0 when every check passes, 1 when one fails, 3 when the
WebView2 Runtime is missing (no message is shown in a self-test).
--info writes where this Python runs from (launcher, install folder, the Python for child processes, the log
files) to <out.json> and exits without a window.
--simulate-no-webview2 answers the runtime check as on a PC without it (the message and --browser path).
"""
import faulthandler
import hashlib
import io
import json
import logging
import logging.handlers
import os
import secrets
import shutil
import sys
import threading
import time
import traceback

from . import __version__, config, events, fileio, host_dialogs, hostbridge, jobs, paths, server, updates, webview2

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_NO_WEBVIEW2 = 0, 1, 2, 3
APP_LOG = "app.log"
CRASH_LOG = "crash.log"
LOG_BYTES = 2 * 1024 * 1024
LOG_BACKUPS = 5
END_SESSION_WAIT_S = 4.5                # today's console budget (winutil.add_console_close_handler)
FINISH_SHARE_S = 0.8                    # of it, kept for cancelling tasks and ending the server
BLOCK_REASON = "Stopping a benchmark run"
CLOSE_TIMER_ID = 0x5242
CLOSE_POLL_MS = 500
FORCE_AFTER_S = 60.0                    # "Force stop" appears 60 s after Stop (design 2.3)
GIVE_UP_AFTER_S = 120.0
ACTIVATE_WAIT_S = 10.0
SELFTEST_SCHEMA = "rbench-selftest-1"
SELFTEST_TIMEOUT_S = 150.0
SELFTEST_MARKER = "rbench-selftest.txt"
PANEL_OPEN, PANEL_QUIT, PANEL_TEXT_ID = 101, 102, 100
BN_CLICKED = 0
USAGE = ("rbench.exe [--browser] [--fake] [--devtools] [--web <folder>]\n"
         "rbench.exe --selftest <out.json> [--web <folder>] [--simulate-no-webview2]\n"
         "rbench.exe --info <out.json>")
FLAGS = ("--browser", "--fake", "--devtools", "--simulate-no-webview2", "--help")
VALUES = ("--selftest", "--info", "--web")
MISSING_TEXT = (
    "rbench shows its window with the Microsoft Edge WebView2 Runtime, which this PC does not have ({detail}).\n\n"
    "Yes: open Microsoft's WebView2 page to install it ({page}); its Evergreen Standalone Installer also works "
    "offline. Start rbench again afterwards.\n"
    "No: use rbench in your web browser now (the same as starting rbench.exe --browser).\n"
    "Cancel: close rbench.")
BROKEN_TEXT = (
    "rbench's window could not show its page: {detail}.\n\n"
    "Yes: open Microsoft's WebView2 page to repair or install the runtime ({page}).\n"
    "No: use rbench in your web browser now (the same as starting rbench.exe --browser).\n"
    "Cancel: close rbench.")
PANEL_TEXT = ("rbench is open in your web browser.\n\nKeep this window open while you use rbench: closing it stops "
              "rbench. If you closed the browser tab, open it again here.")


class UsageError(ValueError):
    pass


def parse_args(argv):
    """{browser, fake, devtools, simulate_no_webview2, help, selftest, info, web} from the command line."""
    options = {name[2:].replace("-", "_"): False for name in FLAGS}
    options.update({name[2:]: None for name in VALUES})
    index = 0
    while index < len(argv):
        item = argv[index]
        name, has_value, value = item.partition("=")
        if name in FLAGS and not has_value:
            options[name[2:].replace("-", "_")] = True
        elif name in VALUES:
            if not has_value:
                index += 1
                if index >= len(argv) or not argv[index]:
                    raise UsageError("%s needs a value" % name)
                value = argv[index]
            options[name[2:]] = value
        else:
            raise UsageError("unknown argument %r" % item)
        index += 1
    if options["selftest"] and options["info"]:
        raise UsageError("--selftest and --info do not go together")
    if options["selftest"] and options["browser"]:
        raise UsageError("--selftest checks the window: it does not go with --browser")
    return options


# ---------------------------------------------------------------- logs

class _QuietRotatingHandler(logging.handlers.RotatingFileHandler):
    failed = None                           # the first write error, as text (AppLog then moves to another file)

    def handleError(self, record):          # never write to sys.stderr: that is this log again
        if self.failed is None:
            error = sys.exc_info()[1]
            self.failed = "%s: %s" % (type(error).__name__, error) if error is not None else "unknown error"


class AppLog:
    """logs\\app.log (rotated, 5 x 2 MB): the app's own lines and whatever reaches sys.stdout / sys.stderr."""

    def __init__(self, folder):
        self.folder = folder
        # The file is opened once here, to learn now whether it can be written: one that cannot gets a file of
        # this process beside it, and the reason is the log's first line (self.problem).
        self.path, self.problem = fileio.log_path(folder, APP_LOG)
        self.logger = logging.getLogger("rbench.app.%d" % id(self))
        self.logger.propagate = False
        self.logger.setLevel(logging.INFO)
        try:
            if self.path is None:
                raise OSError(self.problem)
            self.handler = _QuietRotatingHandler(self.path, maxBytes=LOG_BYTES, backupCount=LOG_BACKUPS,
                                                 encoding="utf-8", delay=True)
        except OSError:
            self.handler = logging.NullHandler()
        self.handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(self.handler)
        if self.problem:
            self("LOG: %s; writing here instead" % self.problem)

    def __call__(self, text):
        self.logger.info("%s %s", events.utc_now(), text)
        failed = getattr(self.handler, "failed", None)
        if failed and not self.problem:
            # A write failed after the file had opened (the handler never raises): from now on a file of this
            # process, so that the rest of the session is not lost.
            self.problem = "%s could not be written (%s)" % (self.path, failed)
            spare = os.path.join(self.folder, "%s.%d.log" % (os.path.splitext(APP_LOG)[0], os.getpid()))
            try:
                handler = _QuietRotatingHandler(spare, maxBytes=LOG_BYTES, backupCount=1, encoding="utf-8", delay=True)
                handler.setFormatter(logging.Formatter("%(message)s"))
                self.logger.removeHandler(self.handler)
                self.logger.addHandler(handler)
                self.handler, self.path = handler, spare
                self.logger.info("%s LOG: %s; writing here instead", events.utc_now(), self.problem)
                self.logger.info("%s %s", events.utc_now(), text)
            except OSError:
                pass

    def close(self):
        self.logger.removeHandler(self.handler)
        self.handler.close()


class LogStream(io.TextIOBase):
    """A text stream whose lines go to an AppLog (sys.stdout / sys.stderr of the windowed app)."""

    def __init__(self, log, name):
        io.TextIOBase.__init__(self)
        self._log, self._name = log, name
        self._buffer = ""
        self._lock = threading.Lock()
        self._local = threading.local()

    @property
    def encoding(self):
        return "utf-8"

    @property
    def errors(self):
        return "replace"

    def writable(self):
        return True

    def isatty(self):
        return False

    def write(self, text):
        if not isinstance(text, str):
            raise TypeError("write() argument must be str, not %s" % type(text).__name__)
        if getattr(self._local, "busy", False):
            return len(text)
        self._local.busy = True
        try:
            with self._lock:
                self._buffer += text
                lines = self._buffer.split("\n")
                self._buffer = lines.pop()
            for line in lines:
                self._log("%s: %s" % (self._name, line.rstrip("\r")))
        finally:
            self._local.busy = False
        return len(text)

    def flush(self):
        with self._lock:
            rest, self._buffer = self._buffer, ""
        if rest:
            self._log("%s: %s" % (self._name, rest))


def redirect_streams(log):
    """sys.stdout and sys.stderr into the log; returns (restore function, whether they were None)."""
    before = (sys.stdout, sys.stderr)
    sys.stdout = LogStream(log, "stdout")
    sys.stderr = LogStream(log, "stderr")

    def restore():
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass
        sys.stdout, sys.stderr = before

    return restore, before[0] is None and before[1] is None


def enable_crash_log(folder):
    """faulthandler into logs\\crash.log (stacks of every thread when native code crashes); the open file or None
    (also when faulthandler is on already: python -X faulthandler keeps its own)."""
    if faulthandler.is_enabled():
        return None
    try:
        handle = open(os.path.join(folder, CRASH_LOG), "a", encoding="utf-8")
        faulthandler.enable(handle, all_threads=True)
        return handle
    except (OSError, ValueError, RuntimeError):
        return None


# ---------------------------------------------------------------- one app per data root

def instance_key(data_root):
    return hashlib.sha256(os.path.normcase(os.path.abspath(data_root)).encode("utf-8")).hexdigest()[:16]


def instance_value(key):
    """The window property value that marks the window of this data root (48 bits of the key)."""
    return int(key[:12], 16)


class SingleInstance:
    """A named mutex Local\\rbench-<key>: acquire() is False when another rbench of this data root runs."""

    ERROR_ALREADY_EXISTS = 183

    def __init__(self, key):
        import ctypes
        import ctypes.wintypes as wt
        self.name = "Local\\rbench-" + key
        self.handle = None
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._create = self._kernel32.CreateMutexW
        self._create.restype = wt.HANDLE
        self._create.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
        self._close = self._kernel32.CloseHandle
        self._close.argtypes = [wt.HANDLE]
        self._ctypes = ctypes

    def acquire(self):
        handle = self._create(None, False, self.name)
        error = self._ctypes.get_last_error()
        if not handle:
            raise OSError(error, "CreateMutexW(%s) failed" % self.name)
        if error == self.ERROR_ALREADY_EXISTS:
            self._close(handle)
            return False
        self.handle = handle
        return True

    def release(self):
        if self.handle:
            self._close(self.handle)
            self.handle = None


def activate_running(key, wait_s=ACTIVATE_WAIT_S, sleep=time.sleep):
    """Bring the window of the rbench that holds this data root to the front: it may come to the foreground
    (AllowSetForegroundWindow) and gets the activate message. Returns its HWND, or None when none appeared."""
    deadline = time.monotonic() + wait_s
    a = webview2.api()
    while True:
        found = webview2.find_windows(instance_value(key))
        if found:
            hwnd = found[0]
            a.AllowSetForegroundWindow(webview2.window_process_id(hwnd))
            a.PostMessageW(hwnd, webview2.activate_message(), 0, 0)
            return hwnd
        if time.monotonic() >= deadline:
            return None
        sleep(0.2)


# ---------------------------------------------------------------- the end of the Windows session

class EndSession:
    """WM_QUERYENDSESSION / WM_ENDSESSION while this app may run a job (design 2.1).

    query(): during a job, ShutdownBlockReasonCreate(BLOCK_REASON) and a forced stop by "shutdown" (the stop marker
    with force: the run sets abort and hurry at its next look, within a second). Always lets the session end.
    end(): when the session ends, waits for the job (the engine's clean-up) and then finish(timeout) (cancel tasks,
    bye to the broker, end the server), all within wait_s; then the block reason goes. When the end was called off,
    only the block reason goes (the stopped run stays stopped)."""

    def __init__(self, cfg, finish, log=None, jobs_module=None, wait_s=END_SESSION_WAIT_S, clock=time.monotonic):
        self.cfg = cfg
        self.finish = finish
        self.log = log if log is not None else (lambda text: None)
        self.jobs = jobs_module or jobs
        self.wait_s = wait_s
        self.clock = clock
        self.reason_set = False
        self.stopping = False
        self.report = None

    def job_running(self):
        current = self.jobs.current()
        return current is not None and current.get("status") == "running"

    def query(self, window, lparam=0):
        if self.job_running():
            self.reason_set = bool(webview2.api().ShutdownBlockReasonCreate(window.hwnd, BLOCK_REASON))
            self._stop()
            self.log("the Windows session is ending (0x%08X): the running benchmark is stopped" % lparam)
        return True

    def _stop(self):
        if not self.stopping:
            self.stopping = True
            try:
                self.jobs.request_stop(self.cfg, force=True, by="shutdown")
            except Exception as error:
                self.log("the stop could not be asked for: %s: %s" % (type(error).__name__, error))

    def end(self, window, ending, lparam=0):
        if not ending:
            self._clear(window)
            self.log("the end of the Windows session was called off")
            return None
        started = self.clock()
        job_done = True
        if self.stopping or self.job_running():
            self._stop()
            job_done = bool(self.jobs.wait(max(0.0, self.wait_s - FINISH_SHARE_S)))
        left = max(0.1, self.wait_s - (self.clock() - started))
        try:
            self.finish(left)
        except Exception as error:
            self.log("closing at the end of the session failed: %s: %s" % (type(error).__name__, error))
        self._clear(window)
        self.report = {"ending": True, "job_done": job_done, "seconds": round(self.clock() - started, 3),
                       "lparam": lparam}
        self.log("the Windows session ends: %s after %.1f s" % (
            "the engine cleaned up" if job_done else "the engine was still cleaning up", self.report["seconds"]))
        return self.report

    def _clear(self, window):
        if self.reason_set and window.alive:
            webview2.api().ShutdownBlockReasonDestroy(window.hwnd)
        self.reason_set = False


def block_reason(hwnd):
    """The window's shutdown block reason text, or None."""
    import ctypes
    import ctypes.wintypes as wt
    a = webview2.api()
    size = wt.DWORD(0)
    if not a.ShutdownBlockReasonQuery(hwnd, None, ctypes.byref(size)) or not size.value:
        return None
    buffer = ctypes.create_unicode_buffer(size.value + 1)
    size = wt.DWORD(size.value + 1)
    if not a.ShutdownBlockReasonQuery(hwnd, buffer, ctypes.byref(size)):
        return None
    return buffer.value


# ---------------------------------------------------------------- the browser-mode window

class BrowserPanel(webview2.HostWindow):
    """The small window of --browser mode: rbench keeps running while it is open."""

    style = webview2.WS_OVERLAPPED | webview2.WS_CAPTION | webview2.WS_SYSMENU | webview2.WS_MINIMIZEBOX

    def __init__(self, log=None, **options):
        webview2.HostWindow.__init__(self, title="rbench", size_dip=(500, 196), min_dip=None, log=log,
                                     dialog_keys=True, **options)
        self.font = None

    def after_create(self):
        self.font = webview2.message_font(self.dpi())
        self.add_control("STATIC", PANEL_TEXT, 16, 14, 468, 104, PANEL_TEXT_ID, font=self.font)
        button = self.add_control("BUTTON", "Open in browser again", 16, 136, 220, 34, PANEL_OPEN,
                                  style=webview2.WS_TABSTOP | 0x1, font=self.font)      # BS_DEFPUSHBUTTON
        self.add_control("BUTTON", "Quit", 364, 136, 120, 34, PANEL_QUIT, style=webview2.WS_TABSTOP, font=self.font)
        if button:
            webview2.api().SetFocus(button)

    def handle_message(self, msg, wparam, lparam):
        if msg == webview2.WM_DESTROY and self.font:
            webview2.api().DeleteObject(self.font)
            self.font = None
        return webview2.HostWindow.handle_message(self, msg, wparam, lparam)


def open_in_default_browser(url):
    """ShellExecute "open" of an address: the user's default browser."""
    import ctypes
    import ctypes.wintypes as wt
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.restype = wt.HINSTANCE
    shell32.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
    code = int(shell32.ShellExecuteW(None, "open", url, None, None, 1) or 0)
    if code <= 32:
        raise OSError("the default browser could not be started (ShellExecute %d)" % code)


def loader_folders():
    """Where WebView2Loader.dll may be: the install folder (the launcher's), else none (the installed runtime's
    client DLL is used)."""
    root = paths.install_root()
    return [root] if root else []


# ---------------------------------------------------------------- the app

class App:
    """One app session: the server, the bridge and the window (WebView2 or the browser-mode window)."""

    def __init__(self, options, cfg, log, bridge=None, opener=None, ask=None, window_options=None):
        self.options = options
        self.window_options = dict(window_options or {})
        self.cfg = cfg
        self.log = log
        self.bridge = bridge or host_dialogs.DesktopBridge(log=log)
        self.opener = opener or open_in_default_browser
        self.ask = ask or (lambda text, flags: webview2.message_box(None, text, "rbench", flags))
        self.server = None
        self.url = None
        self.window = None
        self.mode = None
        self.instance_value = None
        self.webview_failed = None
        self.closing = None
        self.finished = False
        self.end_session = EndSession(cfg, self.finish, log)
        self._finish_lock = threading.Lock()

    # ------------------------------------------------------------ the server

    def start_server(self, startup=True):
        web = self.options.get("web") or server.WEB_DIR
        self.server, self.url = server.open_app(self.cfg, bridge=self.bridge, web_dir=os.path.abspath(web),
                                                startup=startup)
        self.log("the API listens on %s (pages from %s)" % (self.server.origin, "rbench/web" if web == server.WEB_DIR
                                                             else os.path.abspath(web)))
        return self.server

    def finish(self, timeout_s=5.0):
        """Cancel the tasks, say bye to the broker and end the server (once)."""
        updates.set_exit_hook(None)
        with self._finish_lock:
            if self.finished or self.server is None:
                self.finished = True
                return
            self.finished = True
        started = time.monotonic()
        try:
            self.server.api.shutdown(max(0.1, timeout_s - 0.4))
        finally:
            self.server.stop(max(0.1, min(1.0, timeout_s - (time.monotonic() - started))))
        self.log("the API stopped")

    def api(self):
        return self.server.api

    # ------------------------------------------------------------ windows

    def _hook(self, window):
        window.on_close = self.on_close
        window.on_timer = self.on_timer
        window.on_query_end_session = self.end_session.query
        window.on_end_session = self.on_end_session
        window.on_activate_request = self.on_activate_request
        if self.instance_value is not None:
            window.set_prop(webview2.INSTANCE_PROP, self.instance_value)
        self.bridge.attach(window)
        self.window = window
        updates.set_exit_hook(self.exit_for_update)
        return window

    def make_webview_window(self, runtime, **window_options):
        user_data = os.path.join(paths.data_root(), "WebView2")
        url, self.url = (self.url or self.server.new_secret()), None       # the window uses the start address
        window = webview2.WebViewWindow(url, user_data, runtime, origin=self.server.origin,
                                        devtools=bool(self.options.get("devtools")), log=self.log, **window_options)
        window.on_blocked = self.on_blocked
        window.on_failed = self.on_failed
        self.mode = "window"
        return self._hook(window)

    def make_panel(self, **window_options):
        panel = BrowserPanel(log=self.log, **window_options)
        panel.on_command = self.on_panel_command
        self.mode = "browser"
        self._hook(panel)
        original = panel.after_create

        def after_create():
            original()
            self.open_browser()

        panel.after_create = after_create
        return panel

    def open_browser(self):
        """A one-time start address in the default browser (the server's secret and cookie rules): the first one of
        the server, then a new one each time."""
        url, self.url = (self.url or self.server.new_secret()), None
        try:
            self.opener(url)
            self.log("the start address went to the default browser")
        except Exception as error:
            self.log("the default browser could not be started: %s" % error)

    # ------------------------------------------------------------ hooks

    def job_running(self):
        current = jobs.current()
        return current is not None and current.get("status") == "running"

    def heavy_tasks(self):
        from . import api as api_module
        return self.api().registry.running(kinds=api_module.HEAVY_TASKS)

    def close_question(self):
        """(ask, text): whether closing needs a question, and its words. Only this app's own work counts (a run of
        rbench-cli in a console keeps running when the window closes)."""
        question = self.api().close_question()
        if self.job_running():
            return True, question.get("text") or host_dialogs.CLOSE_TEXT
        live = self.heavy_tasks()
        if live:
            text = question.get("text")
            if not text or not text.startswith("Cancel"):
                text = "Cancel the %s task and close?" % live[0]["kind"]
            return True, text
        return False, None

    def on_close(self, window):
        if self.closing is not None:
            if not self.bridge.confirm_close(True, "The run is still stopping. Close rbench now? The runner is ended "
                                                   "at once."):
                return False
            jobs.request_stop(self.cfg, force=True, by="user")
            jobs.wait(END_SESSION_WAIT_S)
            self._stop_close_timer(window)
            return True
        ask, text = self.close_question()
        if not ask:
            return True
        if not self.bridge.confirm_close(True, text):
            return False
        if self.job_running():
            jobs.request_stop(self.cfg, force=False, by="user")
            self.closing = {"since": time.monotonic(), "forced": False}
            window.set_title("rbench (stopping the run)")
            webview2.api().SetTimer(window.hwnd, CLOSE_TIMER_ID, CLOSE_POLL_MS, None)
            self.log("closing: the run is being stopped first")
            return False
        return True                                     # the tasks are cancelled by finish()

    def _stop_close_timer(self, window):
        if window.alive:
            webview2.api().KillTimer(window.hwnd, CLOSE_TIMER_ID)

    def on_timer(self, window, timer_id):
        if timer_id != CLOSE_TIMER_ID or self.closing is None:
            return
        elapsed = time.monotonic() - self.closing["since"]
        if not self.job_running():
            self._stop_close_timer(window)
            self.log("closing: the run stopped after %.0f s" % elapsed)
            window.destroy()
            return
        if elapsed >= FORCE_AFTER_S and not self.closing["forced"]:
            self.closing["forced"] = True
            jobs.request_stop(self.cfg, force=True, by="user")
            self.log("closing: the run did not stop within %.0f s: forced stop" % FORCE_AFTER_S)
        if elapsed >= GIVE_UP_AFTER_S:
            self._stop_close_timer(window)
            self.log("closing: the run still had not stopped after %.0f s" % elapsed)
            window.destroy()

    def exit_for_update(self):
        """updates.install_update started the verified installer (design 8.5): the window goes and the app ends, so
        the installer finds no rbench to close. Called on the update task's thread."""
        window = self.window
        self.log("the rbench installer started: the app ends")
        if window is not None and window.alive:
            window.post(window.destroy)

    def on_end_session(self, window, ending, lparam):
        self.end_session.end(window, ending, lparam)
        if ending:
            window.post(window.destroy)

    def on_activate_request(self, window):
        window.bring_to_front()
        if self.mode == "browser":
            self.open_browser()

    def on_blocked(self, window, how, uri):
        """The page tried to leave its origin: an address on GitHub or of the PortWatch Lab may open in the default
        browser after a question; anything else stays out."""
        if how in ("navigation", "new_window") and hostbridge.allowed_url(uri):
            if self.bridge.confirm_open_url(uri):
                try:
                    self.bridge.open_url(uri)
                    self.log("opened in the default browser: %s" % webview2.without_query(uri))
                except (OSError, ValueError) as error:
                    self.log("the address could not be opened: %s" % error)

    def on_failed(self, window, text):
        self.webview_failed = text
        window.destroy()

    def on_panel_command(self, window, control_id, code):
        if code != BN_CLICKED:
            return
        if control_id == PANEL_OPEN:
            self.open_browser()
        elif control_id == PANEL_QUIT:
            window.close()

    # ------------------------------------------------------------ run

    def ask_without_webview(self, text, runtime_detail):
        """The question of a PC without a usable WebView2: "page", "browser" or "quit"."""
        answer = self.ask(text.format(detail=runtime_detail, page=webview2.DOWNLOAD_PAGE),
                          webview2.MB_YESNOCANCEL | webview2.MB_ICONWARNING | webview2.MB_SETFOREGROUND)
        if answer == webview2.IDYES:
            try:
                self.opener(webview2.DOWNLOAD_PAGE)
            except Exception as error:
                self.log("Microsoft's WebView2 page could not be opened: %s" % error)
            return "page"
        if answer == webview2.IDNO:
            return "browser"
        return "quit"

    def run(self, mode, runtime):
        """Serve the window (or the browser-mode window) until it closes; returns the exit code."""
        try:
            if mode == "window":
                window = self.make_webview_window(runtime, **self.window_options)
                window.run()
                if self.webview_failed and not self.end_session.report:
                    choice = self.ask_without_webview(BROKEN_TEXT, self.webview_failed)
                    if choice != "browser":
                        return EXIT_OK
                    mode = "browser"
            if mode == "browser":
                panel = self.make_panel(**self.window_options)
                panel.run()
            return EXIT_OK
        finally:
            if self.end_session.report is None and self.job_running():
                # The window went without the close question (its browser process ended, an error): the run is
                # still stopped the orderly way before the process ends.
                self.log("the window is gone while a run goes on: it is stopped first")
                jobs.request_stop(self.cfg, force=True, by="user")
                jobs.wait(60)
            self.finish()


# ---------------------------------------------------------------- --info

def info(log_path, streams_were_none):
    return {"schema": "rbench-info-1", "version": __version__, "python": sys.version.split()[0],
            "executable": sys.executable, "launcher": os.environ.get(paths.LAUNCHER_ENV) or None,
            "install_root": paths.install_root(), "python_exe": paths.python_exe(), "app_root": paths.app_root(),
            "data_root": paths.data_root(), "log": log_path, "streams_were_none": streams_were_none,
            "stdout": type(sys.stdout).__name__, "argv0": sys.argv[0] if sys.argv else None, "argv": sys.argv[1:],
            "sys_path": list(sys.path), "flags": {"isolated": sys.flags.isolated,
                                                  "dont_write_bytecode": sys.flags.dont_write_bytecode},
            "pid": os.getpid()}


def write_json(path, data):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    temp = path + ".part"
    with open(temp, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1, default=str)
        handle.write("\n")
    os.replace(temp, path)


# ---------------------------------------------------------------- --selftest

class SelfTest:
    """The checks of --selftest, run on a thread of their own while the window runs on the main thread."""

    PROBE = r"""(() => {
  const box = window.__rbenchSelftest = {events: [], open: false, errors: 0};
  const source = new EventSource('/api/events');
  source.onopen = () => { box.open = true; };
  source.onerror = () => { box.errors += 1; };
  source.addEventListener('stage', (event) => {
    try { box.events.push(JSON.parse(event.data).data.text); } catch (error) { box.errors += 1; }
  });
  return true;
})()"""
    FACTS = r"""(() => ({href: location.href, title: document.title, ready: document.readyState,
  dpr: window.devicePixelRatio, inner: [window.innerWidth, window.innerHeight],
  elements: document.getElementsByTagName('*').length, cookie_visible: document.cookie.indexOf('rbench_session') >= 0,
  body_text: (document.body ? document.body.innerText.length : 0)}))()"""

    def __init__(self, app, window, out_path, log):
        self.app = app
        self.window = window
        self.out_path = out_path
        self.png_path = os.path.splitext(out_path)[0] + ".png"
        self.log = log
        self.checks = []
        self.facts = {}
        self.started = time.monotonic()

    def check(self, name, ok, **detail):
        self.checks.append({"id": name, "ok": bool(ok), "detail": detail})
        self.log("self-test %s: %s" % (name, "ok" if ok else "FAILED %s" % json.dumps(detail, default=str)[:400]))
        return ok

    def wait_for(self, predicate, timeout_s, step_s=0.1):
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                value = predicate()
            except (webview2.WebView2Error, TimeoutError, ValueError):
                value = None
            if value:
                return value
            if time.monotonic() >= deadline or self.window.destroyed.is_set():
                return value
            time.sleep(step_s)

    def run(self):
        try:
            self._steps()
        except webview2.WindowGone:
            self.check("window_stayed", False, error="the window was closed during the self-test")
        except Exception as error:      # noqa: every failure is a result
            self.check("no_error", False, error="%s: %s" % (type(error).__name__, error),
                       where=traceback.format_exc()[-1500:])
        finally:
            if self.window.alive:
                self.window.post(self.window.destroy)

    def _steps(self):
        window, server_ = self.window, self.app.server
        origin = server_.origin
        self.check("window", window.created.wait(30) and window.alive, hwnd=window.hwnd)
        ready = window.ready.wait(60)
        self.check("webview2", ready and not window.failed, failed=window.failed,
                   facts={key: (sorted(value) if isinstance(value, set) else value)
                          for key, value in window.facts.items()})
        if not ready:
            return
        loaded = self.wait_for(lambda: [nav for nav in window.navigations
                                        if nav["ok"] and nav["uri"] == origin + "/"], 60)
        self.check("page_loaded", loaded, seconds=round(time.monotonic() - self.started, 3),
                   navigations=window.navigations[:5])
        if not loaded:
            return
        self.wait_for(lambda: window.evaluate("document.readyState") == "complete", 20)
        facts = window.evaluate(self.FACTS)
        self.facts["page"] = facts
        # The UI keeps its screen in the fragment (#/setup, #/home): the address before it is the origin's "/".
        self.check("page_origin", facts["href"].split("#", 1)[0] == origin + "/", href=facts["href"],
                   title=facts["title"])
        self.check("cookie_http_only", not facts["cookie_visible"])
        # The event stream: a probe of its own in the page, then an event from the engine's emitter.
        window.evaluate(self.PROBE)
        opened = self.wait_for(lambda: window.evaluate("window.__rbenchSelftest.open"), 15)
        text = "self-test " + secrets.token_hex(6)
        server_.api.emitter.emit("stage", text=text)
        received = self.wait_for(lambda: text in (window.evaluate("window.__rbenchSelftest.events") or []), 15)
        self.check("events", opened and received, stream_open=bool(opened), received=bool(received),
                   streams=server_.streams, errors=window.evaluate("window.__rbenchSelftest.errors"))
        # Keeping the page on its origin.
        port = server_.port
        away = "http://localhost:%d/away" % port
        window.evaluate("location.href = %s; true" % json.dumps(away))
        blocked = self.wait_for(lambda: ("navigation", away) in window.blocked, 10)
        time.sleep(0.3)
        source = window.call(window.source, timeout=10)
        self.check("navigation_kept_out", blocked and webview2.same_origin(source, origin),
                   tried=away, source_after=webview2.without_query(source))
        popup = "http://localhost:%d/popup" % port
        opened_window = window.evaluate("window.open(%s) !== null" % json.dumps(popup))
        new_blocked = self.wait_for(lambda: ("new_window", popup) in window.blocked, 10)
        self.check("new_window_kept_out", new_blocked and not opened_window, tried=popup)
        link = "https://github.com/"
        window.evaluate("location.href = %s; true" % json.dumps(link))
        asked = self.wait_for(lambda: ("confirm_open_url", link) in self.app.bridge.calls, 10)
        self.check("external_link_asked", asked and ("open_url", link) not in self.app.bridge.calls, link=link,
                   note="the self-test answers no: nothing is opened")
        # DPI: the client area is DEFAULT_SIZE_DIP device-independent pixels (unless the screen is smaller), and
        # the page sees the same CSS pixels.
        dpi = window.call(window.dpi, timeout=10)
        client = window.call(window.client_size, timeout=10)
        facts = window.evaluate(self.FACTS)
        expected_css = [round(client[0] * 96.0 / dpi), round(client[1] * 96.0 / dpi)]
        placed = window.placed or {}
        dpi_ok = abs(facts["dpr"] - dpi / 96.0) < 0.02 and abs(facts["inner"][0] - expected_css[0]) <= 2 and (
            placed.get("clamped") or abs(client[0] - webview2.scale(webview2.DEFAULT_SIZE_DIP[0], dpi)) <= 1)
        self.check("dpi_size", dpi_ok, dpi=dpi, scale=dpi / 96.0, client=client, page_css=facts["inner"],
                   device_pixel_ratio=facts["dpr"], placed=placed)
        # The API reaches this window's host bridge (a dry run: no dialog opens).
        sample = os.path.join(self.app.cfg["work_dir"], "sample.exe")
        self.app.bridge.answers["file"] = sample
        response = server_.api.handle("POST", "/api/dialog/file", {}, {"purpose": "runner_exe"})
        bridge_ok = response.status == 200 and json.loads(response.payload().decode("utf-8")).get("path") == sample
        self.check("host_bridge", bridge_ok and host_dialogs.check_interface(self.app.bridge) == [] and
                   self.app.bridge.window_handle() == window.hwnd, status=response.status)
        # The picture of the window.
        time.sleep(0.8)
        picture = window.call(webview2.snapshot_png, window.hwnd, self.png_path, timeout=30)
        self.check("picture", picture["printed"] and picture["colours_sampled"] > 1, file=os.path.basename(
            self.png_path), **picture)


def run_selftest(options, log, streams_were_none):
    out = os.path.abspath(options["selftest"])
    from . import elevate, winutil
    result = {"schema": SELFTEST_SCHEMA, "version": __version__, "python": sys.version.split()[0],
              "executable": sys.executable, "launcher": os.environ.get(paths.LAUNCHER_ENV) or None,
              "elevated": winutil.is_elevated(), "token": elevate.token_summary(os.getpid()),
              "streams_were_none": streams_were_none, "data_root": paths.data_root(), "checks": [], "ok": False}
    webview2.set_dpi_awareness()
    runtime = webview2.runtime_status(loader_folders(), simulate_missing=options["simulate_no_webview2"])
    result["webview2"] = runtime
    if not runtime["installed"]:
        result["message"] = MISSING_TEXT.format(detail=runtime["detail"], page=webview2.DOWNLOAD_PAGE)
        result["browser_fallback"] = "--browser"
        write_json(out, result)
        return EXIT_NO_WEBVIEW2
    cfg = config.load_config()
    cfg["fake"] = True
    config.ensure_data_root(cfg)
    app = App(options, cfg, log, bridge=host_dialogs.DesktopBridge(dry_run=True, log=log))
    app.start_server(startup=False)
    started = time.monotonic()
    window = app.make_webview_window(runtime, topmost=True, activate=False)
    test = SelfTest(app, window, out, log)
    worker = threading.Thread(target=test.run, name="rbench-selftest", daemon=True)

    def watchdog():
        if not window.destroyed.wait(SELFTEST_TIMEOUT_S):
            test.check("finished_in_time", False, seconds=SELFTEST_TIMEOUT_S)
            window.post(window.destroy)

    window.on_ready = lambda w: None
    threading.Thread(target=watchdog, name="rbench-selftest-watchdog", daemon=True).start()
    worker.start()
    try:
        window.run()
    finally:
        worker.join(10)
        app.finish()
    result.update(checks=test.checks, facts=test.facts, seconds=round(time.monotonic() - started, 3),
                  window_facts={key: (sorted(value) if isinstance(value, set) else value)
                                for key, value in window.facts.items()},
                  blocked=[[how, webview2.without_query(uri)] for how, uri in window.blocked],
                  denied_permissions=window.denied_permissions)
    result["ok"] = bool(test.checks) and all(item["ok"] for item in test.checks)
    write_json(out, result)
    return EXIT_OK if result["ok"] else EXIT_FAILED


def prepare_selftest_root(out):
    """A fresh data root <out>.data beside the self-test's output (set as RBENCH_DATA_ROOT for this process). The
    folder of an earlier self-test (it holds SELFTEST_MARKER) is replaced; any other folder of that name is left
    alone and a new name is taken."""
    base = os.path.splitext(os.path.abspath(out))[0] + ".data"
    root = base
    if os.path.isdir(root):
        if os.path.isfile(os.path.join(root, SELFTEST_MARKER)):
            shutil.rmtree(root, ignore_errors=True)
        elif os.listdir(root):
            root = "%s-%s" % (base, time.strftime("%Y%m%dT%H%M%S"))
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, SELFTEST_MARKER), "w", encoding="utf-8") as handle:
        handle.write("The data root of an rbench self-test (rbench.exe --selftest); it may be deleted.\n")
    os.environ[paths.DATA_ROOT_ENV] = root
    os.environ.pop(config.CONFIG_ENV, None)
    return root


# ---------------------------------------------------------------- main

def say(text, error=False, console=None):
    """Words for the user: the console when there is one, else a message box."""
    stream = console if console is not None else (sys.__stderr__ if error else sys.__stdout__)
    if stream is not None:
        try:
            stream.write(text + "\n")
            stream.flush()
            return
        except (OSError, ValueError, AttributeError):
            pass
    try:
        webview2.message_box(None, text, "rbench", webview2.MB_OK | (webview2.MB_ICONERROR if error else
                                                                     webview2.MB_ICONINFORMATION))
    except Exception:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        options = parse_args(argv)
    except UsageError as error:
        say("rbench: %s\n\n%s" % (error, USAGE), error=True)
        return EXIT_USAGE
    if options["help"]:
        say(USAGE)
        return EXIT_OK
    if options["selftest"]:
        prepare_selftest_root(options["selftest"])
    data_root = paths.data_root()
    log = AppLog(os.path.join(data_root, "logs"))
    restore, streams_were_none = redirect_streams(log)
    crash = enable_crash_log(log.folder)
    try:
        log("rbench %s starting (Python %s, %s)" % (__version__, sys.version.split()[0],
                                                   "launcher" if os.environ.get(paths.LAUNCHER_ENV) else "python"))
        if options["info"]:
            write_json(options["info"], info(log.path, streams_were_none))
            return EXIT_OK
        if options["selftest"]:
            return run_selftest(options, log, streams_were_none)
        return run_app(options, log)
    except BaseException as error:          # noqa: the last word of a windowed program
        log("rbench stopped: %s" % "".join(traceback.format_exception(type(error), error,
                                                                     error.__traceback__)).rstrip())
        if isinstance(error, KeyboardInterrupt):
            return EXIT_FAILED
        if not options["selftest"]:
            say("rbench stopped because of an error:\n\n%s: %s\n\nThe details are in %s." % (
                type(error).__name__, error, log.path), error=True)
        return EXIT_FAILED
    finally:
        if crash is not None:
            try:
                faulthandler.disable()
                crash.close()
            except (OSError, ValueError):
                pass
        log("rbench ends")
        restore()
        log.close()


def run_app(options, log, ask=None, opener=None, bridge=None, instance=None, window_options=None):
    """The app: one per data root; the window, or the browser. The keywords are for tests: the question of a PC
    without WebView2, the default browser, the bridge, the single-instance lock, options of the windows."""
    try:
        cfg = config.load_config()
    except config.ConfigError as error:
        say("rbench cannot read its settings:\n\n%s" % error, error=True)
        return EXIT_USAGE
    if options["fake"]:
        cfg["fake"] = True
    config.ensure_data_root(cfg)
    webview2.set_dpi_awareness()
    key = instance_key(paths.data_root())
    instance = instance or SingleInstance(key)
    if not instance.acquire():
        hwnd = activate_running(key)
        log("another rbench of this data root runs: %s" % ("brought to the front" if hwnd else "its window was not "
                                                                                              "found"))
        return EXIT_OK
    try:
        app = App(options, cfg, log, bridge=bridge, opener=opener, ask=ask, window_options=window_options)
        app.instance_value = instance_value(key)
        runtime = webview2.runtime_status(loader_folders(), simulate_missing=options["simulate_no_webview2"])
        log("WebView2: %s" % runtime["detail"])
        mode = "browser" if options["browser"] else "window"
        if mode == "window" and not runtime["installed"]:
            choice = app.ask_without_webview(MISSING_TEXT, runtime["detail"])
            log("without WebView2 the user chose: %s" % choice)
            if choice != "browser":
                return EXIT_OK
            mode = "browser"
        app.start_server()
        return app.run(mode, runtime)
    finally:
        instance.release()


if __name__ == "__main__":
    sys.exit(main())
