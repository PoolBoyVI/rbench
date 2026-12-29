# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""gui_main.py and host_dialogs.py, the desktop app, and the launchers (launcher/): options, the log of the windowed
app, one app per data root, the end of the Windows session during a fake run (window procedure, posted messages),
closing while busy, a PC without the WebView2 Runtime (the message, --browser and its one-time start address), the
host bridge, the manifests and (with the Visual Studio Build Tools and a full Python) the three launchers built and
started from a small install.

Tests that show windows on the screen (the real file dialogs and questions, the app's self-test through rbench.exe)
run only with RBENCH_GUI_TESTS=1 and never while the game or a runner runs."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ctypes
import ctypes.wintypes as wt
import glob
import http.client
import io
import json
import shutil
import struct
import subprocess
import threading
import time
import unittest
import urllib.parse
import xml.etree.ElementTree as ElementTree
import zipfile
from unittest import mock

import core_support
from rbench import gui_main, host_dialogs, hostbridge, jobs, lock, paths, tasks, updates, webview2

WINDOWS = sys.platform == "win32"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(ROOT, "launcher")
GAME_AND_RUNNER_IMAGES = ("alder.exe", "birch.exe", "spruce.exe", "game_scarlett_master.exe")
MANIFEST_NS = {"v1": "urn:schemas-microsoft-com:asm.v1", "v3": "urn:schemas-microsoft-com:asm.v3"}
LEVELS = {"rbench.manifest": "asInvoker", "rbench-cli.manifest": "asInvoker",
          "rbench-capture.manifest": "requireAdministrator"}


def game_or_runner_running():
    from rbench import winutil
    try:
        return bool(winutil.processes_named(GAME_AND_RUNNER_IMAGES))
    except Exception:
        return False


def gui_tests_allowed():
    """(allowed, why not): windows on the screen only when asked for and while nothing of the game runs."""
    if not WINDOWS:
        return False, "Windows only"
    if os.environ.get("RBENCH_GUI_TESTS") != "1":
        return False, "shows windows on the screen: set RBENCH_GUI_TESTS=1 to run it"
    if game_or_runner_running():
        return False, "the game or a runner runs: no windows now"
    return True, ""


class Lines(list):
    """A log function that keeps its lines."""

    def __call__(self, text):
        self.append(text)


class FakeJobs:
    """The parts of jobs.py the app uses, for the close questions: a job that stops when asked (or never)."""

    def __init__(self, running=True, stops_on_request=True, finishes_on_wait=True):
        self.status = "running" if running else "complete"
        self.stops_on_request = stops_on_request
        self.finishes_on_wait = finishes_on_wait
        self.stops = []
        self.waits = []

    def current(self):
        return {"job": "job-1", "status": self.status}

    def request_stop(self, cfg, force=False, by="user"):
        self.stops.append((bool(force), by))
        return {"stopping": True, "job": "job-1", "force": bool(force)}

    def wait(self, timeout_s=None):
        self.waits.append(timeout_s)
        if self.finishes_on_wait:
            self.status = "stopped"
            return True
        time.sleep(timeout_s or 0)
        return False


class RecordingBridge(host_dialogs.DesktopBridge):
    def __init__(self, answers=(True,)):
        host_dialogs.DesktopBridge.__init__(self, dry_run=True)
        self.answers_close = list(answers)
        self.questions = []

    def confirm_close(self, busy, text=None):
        self.questions.append(text)
        return self.answers_close.pop(0) if self.answers_close else True


class DataRoot(unittest.TestCase):
    """A temporary data root (RBENCH_DATA_ROOT) and profile folders for each test."""

    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.data = os.path.join(self.root, "data")
        patch = mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": self.data,
                                             "LOCALAPPDATA": os.path.join(self.root, "Local"),
                                             "APPDATA": os.path.join(self.root, "Roaming")})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop(paths.LAUNCHER_ENV, None)
        os.environ.pop("RBENCH_CONFIG", None)

    def hidden_window(self, cls=webview2.HostWindow, **options):
        """A window of this thread that is never shown; messages reach it through pump()."""
        window = cls(title="rbench test", visible=False, **options)
        window.quit_on_destroy = False
        window.create()
        self.addCleanup(self.destroy, window)
        return window

    @staticmethod
    def destroy(window):
        if window.alive:
            window.destroy()
            window.pump(0)

    def pump_until(self, window, predicate, timeout_s=20.0):
        deadline = time.monotonic() + timeout_s
        while not predicate():
            if time.monotonic() > deadline:
                return False
            window.pump(0.02)
        return True


# ---------------------------------------------------------------- options and logs

class Options(unittest.TestCase):
    def test_flags_and_values(self):
        options = gui_main.parse_args(["--browser", "--fake", "--web", "page", "--devtools"])
        self.assertEqual((options["browser"], options["fake"], options["web"], options["devtools"],
                          options["selftest"], options["simulate_no_webview2"]), (True, True, "page", True, None, False))
        options = gui_main.parse_args(["--selftest=out.json", "--simulate-no-webview2"])
        self.assertEqual((options["selftest"], options["simulate_no_webview2"]), ("out.json", True))
        self.assertEqual(gui_main.parse_args([])["browser"], False)

    def test_wrong_command_lines(self):
        for argv, words in ((["--colour"], "unknown argument"), (["page.html"], "unknown argument"),
                            (["--selftest"], "needs a value"), (["--web", ""], "needs a value"),
                            (["--selftest", "a.json", "--info", "b.json"], "do not go together"),
                            (["--selftest", "a.json", "--browser"], "does not go with --browser"),
                            (["--browser=yes"], "unknown argument")):
            with self.subTest(argv=argv):
                with self.assertRaises(gui_main.UsageError) as caught:
                    gui_main.parse_args(argv)
                self.assertIn(words, str(caught.exception))

    def test_main_says_how_to_use_it(self):
        said = []
        with mock.patch.object(gui_main, "say", lambda text, error=False, console=None: said.append((text, error))):
            self.assertEqual(gui_main.main(["--colour"]), gui_main.EXIT_USAGE)
            self.assertEqual(gui_main.main(["--help"]), gui_main.EXIT_OK)
        self.assertTrue(said[0][1] and "unknown argument" in said[0][0] and "--selftest" in said[0][0])
        self.assertEqual(said[1], (gui_main.USAGE, False))


class Logs(DataRoot):
    def test_print_and_tracebacks_of_a_windowed_program_reach_app_log(self):
        log = gui_main.AppLog(os.path.join(self.data, "logs"))
        self.addCleanup(log.close)
        with mock.patch.object(sys, "stdout", None), mock.patch.object(sys, "stderr", None):
            restore, were_none = gui_main.redirect_streams(log)
            try:
                self.assertTrue(were_none)
                print("constructed line one")
                sys.stdout.write("part ")
                sys.stdout.write("two\nthree")
                try:
                    raise ValueError("constructed error")
                except ValueError:
                    import traceback
                    traceback.print_exc()
                with self.assertRaises(TypeError):
                    sys.stdout.write(b"bytes")
            finally:
                restore()
            self.assertIsNone(sys.stdout)
        with open(log.path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("stdout: constructed line one", text)
        self.assertIn("stdout: part two", text)
        self.assertIn("stdout: three", text)            # flushed at restore
        self.assertIn("stderr: ValueError: constructed error", text)
        self.assertRegex(text.splitlines()[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z ")

    def test_the_log_rotates_five_times_two_megabytes(self):
        log = gui_main.AppLog(os.path.join(self.data, "logs"))
        self.addCleanup(log.close)
        self.assertEqual((log.handler.maxBytes, log.handler.backupCount), (2 * 1024 * 1024, 5))
        log.handler.maxBytes = 300
        for number in range(40):
            log("constructed line %02d %s" % (number, "x" * 40))
        names = sorted(os.listdir(os.path.join(self.data, "logs")))
        self.assertEqual(names, ["app.log", "app.log.1", "app.log.2", "app.log.3", "app.log.4", "app.log.5"])

    def test_a_log_that_cannot_be_written_never_breaks_the_app(self):
        blocker = os.path.join(self.root, "file")
        with open(blocker, "w") as handle:
            handle.write("not a folder")
        log = gui_main.AppLog(os.path.join(blocker, "logs"))
        log("goes nowhere")
        log.close()

    def test_the_crash_log(self):
        folder = os.path.join(self.data, "logs")
        os.makedirs(folder)
        import faulthandler
        if faulthandler.is_enabled():
            self.assertIsNone(gui_main.enable_crash_log(folder))
            return
        handle = gui_main.enable_crash_log(folder)
        try:
            self.assertTrue(faulthandler.is_enabled())
            self.assertTrue(os.path.isfile(os.path.join(folder, gui_main.CRASH_LOG)))
        finally:
            faulthandler.disable()
            handle.close()

    def test_info(self):
        out = os.path.join(self.root, "info.json")
        self.assertEqual(gui_main.main(["--info", out]), 0)
        with open(out, encoding="utf-8") as handle:
            info = json.load(handle)
        self.assertEqual(info["data_root"], os.path.normpath(self.data))
        self.assertIsNone(info["launcher"])
        self.assertIsNone(info["install_root"])
        self.assertEqual(info["python_exe"], sys.executable)
        self.assertEqual(info["argv"], sys.argv[1:])
        with open(os.path.join(self.data, "logs", "app.log"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("starting (Python", text)
        self.assertIn("rbench ends", text)
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: os.path.join(self.root, "rbench.exe")}):
            self.assertEqual(gui_main.main(["--info", out]), 0)
        with open(out, encoding="utf-8") as handle:
            info = json.load(handle)
        self.assertEqual(info["install_root"], self.root)
        self.assertEqual(info["python_exe"], os.path.join(self.root, "runtime", "python.exe"))


# ---------------------------------------------------------------- one app per data root

@unittest.skipUnless(WINDOWS, "Windows only")
class SingleInstance(DataRoot):
    def test_the_mutex_is_per_data_root(self):
        key = gui_main.instance_key(self.data)
        self.assertEqual(key, gui_main.instance_key(self.data.upper() + os.sep))
        self.assertNotEqual(key, gui_main.instance_key(self.root))
        first, second = gui_main.SingleInstance(key), gui_main.SingleInstance(key)
        self.assertTrue(first.acquire())
        self.addCleanup(first.release)
        self.assertFalse(second.acquire())
        self.assertTrue(gui_main.SingleInstance(gui_main.instance_key(self.root)).acquire())
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_a_second_start_brings_the_first_window_to_the_front_and_ends(self):
        key = gui_main.instance_key(self.data)
        holder = gui_main.SingleInstance(key)
        self.assertTrue(holder.acquire())
        self.addCleanup(holder.release)
        activated = []
        window = webview2.HostWindow(title="rbench test", visible=False)
        window.quit_on_destroy = False
        window.set_prop(webview2.INSTANCE_PROP, gui_main.instance_value(key))
        window.on_activate_request = lambda w: activated.append(time.monotonic())
        window.create()
        self.addCleanup(self.destroy, window)
        # The second start: a separate Python with the same data root. Were the lock not seen, it would stop
        # before any window (App.run is replaced) with exit code 9.
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from rbench import gui_main\n"
                "gui_main.App.run = lambda self, mode, runtime: 9\n"
                "gui_main.App.ask_without_webview = lambda self, text, detail: 'quit'\n"
                "sys.exit(gui_main.main(['--fake']))\n")
        child = subprocess.Popen([sys.executable, "-I", "-c", code, ROOT], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        self.assertTrue(self.pump_until(window, lambda: child.poll() is not None and activated, 60),
                        child.stdout.read().decode("utf-8", "replace") if child.poll() is not None else "running")
        child.stdout.close()
        self.assertEqual(child.returncode, 0)
        self.assertEqual(len(activated), 1)
        with open(os.path.join(self.data, "logs", "app.log"), encoding="utf-8") as handle:
            self.assertIn("another rbench of this data root runs: brought to the front", handle.read())

    def test_no_window_to_bring_forward(self):
        self.assertIsNone(gui_main.activate_running("0" * 16, wait_s=0.3, sleep=lambda s: time.sleep(0.05)))


# ---------------------------------------------------------------- the end of the Windows session

@unittest.skipUnless(WINDOWS, "Windows only")
class EndOfSession(DataRoot):
    def make(self, fake_jobs, wait_s=gui_main.END_SESSION_WAIT_S):
        finished = []
        lines = Lines()
        end = gui_main.EndSession({"work_dir": self.data}, lambda timeout: finished.append(timeout), lines,
                                  jobs_module=fake_jobs, wait_s=wait_s)
        window = self.hidden_window()
        window.on_query_end_session = end.query
        window.on_end_session = end.end
        return end, window, finished, lines

    def send(self, window, msg, wparam, lparam):
        return webview2.api().SendMessageW(window.hwnd, msg, wparam, lparam)

    def test_not_busy_the_session_just_ends(self):
        fake = FakeJobs(running=False)
        end, window, finished, lines = self.make(fake)
        self.assertEqual(self.send(window, webview2.WM_QUERYENDSESSION, 0, webview2.ENDSESSION_LOGOFF), 1)
        self.assertIsNone(gui_main.block_reason(window.hwnd))
        self.assertEqual(fake.stops, [])
        self.assertEqual(self.send(window, webview2.WM_ENDSESSION, 1, webview2.ENDSESSION_LOGOFF), 0)
        self.assertEqual(len(finished), 1)
        self.assertEqual(fake.waits, [])
        self.assertTrue(end.report["job_done"])

    def test_a_cancelled_end_only_takes_the_reason_away(self):
        fake = FakeJobs()
        end, window, finished, lines = self.make(fake)
        self.assertEqual(self.send(window, webview2.WM_QUERYENDSESSION, 0, webview2.ENDSESSION_CLOSEAPP), 1)
        self.assertEqual(gui_main.block_reason(window.hwnd), gui_main.BLOCK_REASON)
        self.assertEqual(fake.stops, [(True, "shutdown")])
        self.send(window, webview2.WM_ENDSESSION, 0, webview2.ENDSESSION_CLOSEAPP)
        self.assertIsNone(gui_main.block_reason(window.hwnd))
        self.assertEqual(finished, [])
        self.assertTrue(window.alive)
        self.assertIn("the end of the Windows session was called off", lines)

    def test_end_session_returns_after_four_and_a_half_seconds_when_the_clean_up_takes_longer(self):
        fake = FakeJobs(finishes_on_wait=False)
        end, window, finished, lines = self.make(fake)
        webview2.api().PostMessageW(window.hwnd, webview2.WM_QUERYENDSESSION, 0, webview2.ENDSESSION_LOGOFF)
        window.pump(0)
        self.assertEqual(gui_main.block_reason(window.hwnd), gui_main.BLOCK_REASON)
        started = time.monotonic()
        webview2.api().PostMessageW(window.hwnd, webview2.WM_ENDSESSION, 1, webview2.ENDSESSION_LOGOFF)
        window.pump(0)
        took = time.monotonic() - started
        self.assertIsNotNone(end.report)
        self.assertGreater(took, gui_main.END_SESSION_WAIT_S - gui_main.FINISH_SHARE_S - 0.2)
        self.assertLess(took, gui_main.END_SESSION_WAIT_S + 0.3)
        self.assertFalse(end.report["job_done"])
        self.assertEqual(fake.stops, [(True, "shutdown")])
        self.assertEqual(len(finished), 1)
        self.assertGreater(finished[0], 0.5)
        self.assertIsNone(gui_main.block_reason(window.hwnd))

    def test_query_end_session_during_a_fake_run_stops_it_and_end_session_waits_for_the_clean_up(self):
        # Acceptance (WP-I): WM_QUERYENDSESSION during a fake run sets the block reason and asks for a forced stop
        # by "shutdown" (the run sets abort and hurry: stop_requested {by: shutdown, force: true}); WM_ENDSESSION
        # returns after the engine's clean-up, within 4.5 s. Both reach the window procedure as posted messages.
        cfg = core_support.fake_config(self.data)
        environ = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "",
                                               "RBENCH_FAKE_DISPLAY": ""})
        environ.start()
        self.addCleanup(environ.stop)
        lines = Lines()
        with core_support.stub_modules(capture=True):
            app = gui_main.App(gui_main.parse_args(["--fake"]), cfg, lines, bridge=RecordingBridge())
            app.start_server(startup=False)
            self.addCleanup(app.finish)
            window = self.hidden_window()
            app._hook(window)
            port = app.server.port
            post = webview2.api().PostMessageW
            emitter = app.server.api.emitter
            watcher = emitter.subscribe()
            request = {"runs": ["spruce"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
            job_id = jobs.start(cfg, request, emitter, owner_hwnd=window.hwnd, out=io.StringIO())
            self.addCleanup(jobs.wait, 120)
            while watcher.get(timeout=120)["type"] != "runner_started":
                pass
            self.assertEqual(jobs.current()["status"], "running")
            post(window.hwnd, webview2.WM_QUERYENDSESSION, 0, webview2.ENDSESSION_LOGOFF)
            window.pump(0)
            self.assertEqual(gui_main.block_reason(window.hwnd), gui_main.BLOCK_REASON)
            marker = lock.read_stop(self.data)
            self.assertEqual((marker["by"], marker["force"]), ("shutdown", True))
            stop = None
            while stop is None:
                event = watcher.get(timeout=30)
                if event["type"] == "stop_requested":
                    stop = event
            self.assertEqual(stop["data"], {"by": "shutdown", "force": True})
            started = time.monotonic()
            post(window.hwnd, webview2.WM_ENDSESSION, 1, webview2.ENDSESSION_LOGOFF)
            window.pump(0)
            took = time.monotonic() - started
            self.assertIsNotNone(app.end_session.report, "WM_ENDSESSION was not handled")
            self.assertLessEqual(took, gui_main.END_SESSION_WAIT_S + 0.3)
            self.assertTrue(app.end_session.report["job_done"], app.end_session.report)
            self.assertTrue(self.pump_until(window, lambda: not window.alive, 10))     # destroyed after it
            self.assertTrue(app.finished)
        now = jobs.current()
        self.assertEqual((now["job"], now["status"]), (job_id, "stopped"))
        record = jobs.read_record(cfg, job_id)
        self.assertEqual((record["stop"]["by"], record["stop"]["force"]), ("shutdown", True))
        self.assertEqual([item["status"] for item in record["runs"]], ["aborted", "skipped"])
        self.assertIsNone(lock.read_stop(self.data))
        with self.assertRaises(OSError):                 # the server ended with the session
            http.client.HTTPConnection("127.0.0.1", port, timeout=2).request("GET", "/")


# ---------------------------------------------------------------- closing the window

@unittest.skipUnless(WINDOWS, "Windows only")
class Closing(DataRoot):
    def make(self, fake_jobs, answers=(True,)):
        cfg = core_support.fake_config(self.data)
        patch = mock.patch.object(gui_main, "jobs", fake_jobs)
        patch.start()
        self.addCleanup(patch.stop)
        self.bridge = RecordingBridge(answers)
        app = gui_main.App(gui_main.parse_args(["--fake"]), cfg, Lines(), bridge=self.bridge)
        app.start_server(startup=False)
        self.addCleanup(app.finish)
        window = self.hidden_window()
        app._hook(window)
        return app, window

    def close(self, window):
        webview2.api().PostMessageW(window.hwnd, webview2.WM_CLOSE, 0, 0)
        window.pump(0)

    def test_not_busy_it_closes_without_a_question(self):
        app, window = self.make(FakeJobs(running=False))
        self.close(window)
        self.assertFalse(window.alive)
        self.assertEqual(self.bridge.questions, [])

    def test_busy_the_user_may_keep_it_open(self):
        fake = FakeJobs()
        app, window = self.make(fake, answers=(False,))
        self.close(window)
        self.assertTrue(window.alive)
        self.assertEqual(self.bridge.questions, ["Stop the run and close?"])
        self.assertEqual(fake.stops, [])

    def test_busy_the_run_stops_first_then_the_window_closes(self):
        fake = FakeJobs()
        app, window = self.make(fake)
        self.close(window)
        self.assertTrue(window.alive)
        self.assertEqual(fake.stops, [(False, "user")])
        self.assertEqual(window.title, "rbench (stopping the run)")
        window.pump(0.7)
        self.assertTrue(window.alive)                    # the run still stops
        fake.status = "stopped"
        self.assertTrue(self.pump_until(window, lambda: not window.alive, 5))

    def test_a_run_that_does_not_stop_is_forced_and_then_left(self):
        fake = FakeJobs()
        app, window = self.make(fake)
        self.close(window)
        app.closing["since"] -= gui_main.FORCE_AFTER_S + 1
        app.on_timer(window, gui_main.CLOSE_TIMER_ID)
        self.assertEqual(fake.stops, [(False, "user"), (True, "user")])
        self.assertTrue(window.alive)
        app.closing["since"] -= gui_main.GIVE_UP_AFTER_S
        app.on_timer(window, gui_main.CLOSE_TIMER_ID)
        self.assertFalse(window.alive)

    def test_closing_again_while_the_run_stops_ends_it_at_once(self):
        fake = FakeJobs()
        app, window = self.make(fake, answers=(True, True))
        self.close(window)
        self.close(window)
        self.assertFalse(window.alive)
        self.assertEqual(fake.stops, [(False, "user"), (True, "user")])
        self.assertIn("still stopping", self.bridge.questions[1])
        self.assertEqual(fake.waits, [gui_main.END_SESSION_WAIT_S])

    def test_a_download_task_is_cancelled_on_close(self):
        app, window = self.make(FakeJobs(running=False))
        task_id = app.server.api.registry.start_task("download", tasks.simulated(seconds=30))
        self.close(window)
        self.assertEqual(self.bridge.questions, ["Cancel the download task and close?"])
        self.assertFalse(window.alive)
        app.finish(5)
        self.assertTrue(core_support.wait_for(
            lambda: app.server.api.registry.get(task_id)["status"] in ("cancelled", "failed"), 10))
        self.assertEqual(app.server.api.registry.get(task_id)["status"], "cancelled")

    def test_a_started_update_installer_ends_the_app_without_a_question(self):
        self.addCleanup(updates.set_exit_hook, None)
        app, window = self.make(FakeJobs(running=False))
        self.assertEqual(updates._exit_hook, app.exit_for_update)
        caller = threading.Thread(target=updates._exit_hook)        # install_update calls it on its task's thread
        caller.start()
        caller.join(5)
        self.assertTrue(self.pump_until(window, lambda: not window.alive, 5))
        self.assertEqual(self.bridge.questions, [])
        app.finish()
        self.assertIsNone(updates._exit_hook)


# ---------------------------------------------------------------- a PC without the WebView2 Runtime

class Http:
    """Requests to the app's server as a browser makes them (Host header, cookie)."""

    def __init__(self, url):
        parts = urllib.parse.urlsplit(url)
        self.host, self.port = parts.hostname, parts.port
        self.start = parts.path + "?" + parts.query

    def get(self, path, cookie=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=10)
        try:
            headers = {"Host": "%s:%d" % (self.host, self.port)}
            if cookie:
                headers["Cookie"] = cookie
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()


@unittest.skipUnless(WINDOWS, "Windows only")
class WithoutWebView2(DataRoot):
    def test_the_message_names_microsofts_page_and_the_browser(self):
        asked, opened = [], []
        app = gui_main.App(gui_main.parse_args([]), {"work_dir": self.data}, Lines(),
                           opener=opened.append, ask=lambda text, flags: asked.append((text, flags)) or answer)
        detail = webview2.runtime_status(simulate_missing=True)["detail"]
        for answer, choice in ((webview2.IDYES, "page"), (webview2.IDNO, "browser"), (webview2.IDCANCEL, "quit")):
            with self.subTest(choice=choice):
                self.assertEqual(app.ask_without_webview(gui_main.MISSING_TEXT, detail), choice)
        text, flags = asked[0]
        self.assertIn(webview2.DOWNLOAD_PAGE, text)
        self.assertIn("--browser", text)
        self.assertIn("Evergreen Standalone Installer", text)
        self.assertIn("GetAvailableCoreWebView2BrowserVersionString failed", text)
        self.assertEqual(flags & 0xF, webview2.MB_YESNOCANCEL)
        self.assertEqual(opened, [webview2.DOWNLOAD_PAGE])

    def run_without_webview2(self, answer, argv=("--fake", "--simulate-no-webview2")):
        """run_app as on a PC without the runtime; the browser-mode window stays hidden and closes itself once the
        start address went to the "browser" (which checks the one-time secret and cookie rules)."""
        options = gui_main.parse_args(list(argv))
        key = gui_main.instance_key(self.data)
        asked, seen = [], []

        def opener(url):
            if url == webview2.DOWNLOAD_PAGE:
                seen.append(("page", url))
                return
            client = Http(url)
            first = client.get(client.start)
            again = client.get(client.start)
            cookie = first[1].get("Set-Cookie", "").split(";")[0]
            seen.append(("start", url, first[0], first[1].get("Location"), first[1].get("Set-Cookie"), again[0],
                         client.get("/", cookie)[0], client.get("/")[0]))
            for hwnd in webview2.find_windows(gui_main.instance_value(key)):
                webview2.api().PostMessageW(hwnd, webview2.WM_CLOSE, 0, 0)

        code = gui_main.run_app(options, Lines(), ask=lambda text, flags: asked.append(text) or answer,
                                opener=opener, bridge=RecordingBridge(), window_options={"visible": False})
        return code, asked, seen

    def test_the_browser_choice_opens_the_same_one_time_address_in_the_default_browser(self):
        # Acceptance (WP-I): without the runtime (GetAvailableCoreWebView2BrowserVersionString fails, simulated)
        # the launcher shows the message with Microsoft's page and offers --browser, which opens the UI in the
        # default browser with the same one-time secret and cookie rules.
        code, asked, seen = self.run_without_webview2(webview2.IDNO)
        self.assertEqual(code, 0)
        self.assertEqual(len(asked), 1)
        self.assertIn(webview2.DOWNLOAD_PAGE, asked[0])
        self.assertEqual(len(seen), 1)
        kind, url, status, location, cookie, again, with_cookie, without = seen[0]
        self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/\?k=[\w-]{20,}$")
        self.assertEqual((status, location), (303, "/"))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertEqual(again, 403)                    # the start address works once
        self.assertEqual((with_cookie, without), (200, 403))

    def test_the_buttons_of_the_browser_mode_window(self):
        opened = []
        app = gui_main.App(gui_main.parse_args(["--fake", "--browser"]), core_support.fake_config(self.data), Lines(),
                           bridge=RecordingBridge(), opener=opened.append)
        app.start_server(startup=False)
        self.addCleanup(app.finish)
        panel = app.make_panel(visible=False)
        panel.quit_on_destroy = False
        panel.create()
        self.addCleanup(self.destroy, panel)
        panel.after_create()
        self.assertEqual(len(opened), 1)
        button = webview2.api().GetDlgItem(panel.hwnd, gui_main.PANEL_OPEN)
        self.assertTrue(button)
        send = webview2.api().SendMessageW
        send(panel.hwnd, webview2.WM_COMMAND, (5 << 16) | gui_main.PANEL_OPEN, button)     # BN_DOUBLECLICKED
        self.assertEqual(len(opened), 1)
        send(panel.hwnd, webview2.WM_COMMAND, gui_main.PANEL_OPEN, button)                  # BN_CLICKED
        self.assertEqual(len(opened), 2)
        self.assertNotEqual(opened[0], opened[1])           # a new one-time address each time
        panel.bring_to_front = lambda: None                 # it stays hidden
        app.on_activate_request(panel)                      # a second start of rbench
        self.assertEqual(len(opened), 3)
        quit_button = webview2.api().GetDlgItem(panel.hwnd, gui_main.PANEL_QUIT)
        send(panel.hwnd, webview2.WM_COMMAND, gui_main.PANEL_QUIT, quit_button)
        panel.pump(0)
        self.assertFalse(panel.alive)

    def test_browser_mode_asks_nothing(self):
        code, asked, seen = self.run_without_webview2(None, argv=("--fake", "--browser"))
        self.assertEqual((code, asked, [item[0] for item in seen]), (0, [], ["start"]))

    def test_the_download_choice_opens_microsofts_page_and_ends(self):
        code, asked, seen = self.run_without_webview2(webview2.IDYES)
        self.assertEqual((code, seen), (0, [("page", webview2.DOWNLOAD_PAGE)]))
        code, asked, seen = self.run_without_webview2(webview2.IDCANCEL)
        self.assertEqual((code, seen), (0, []))

    def test_a_runtime_that_fails_to_start_offers_the_same_choices(self):
        options = gui_main.parse_args(["--fake"])
        asked = []
        broken = {"installed": True, "version": "1.0.0.0", "via": "registry",
                  "client_dll": os.path.join(self.root, "missing", "EmbeddedBrowserWebView.dll"), "detail": ""}
        with mock.patch.object(webview2, "runtime_status", return_value=broken):
            code = gui_main.run_app(options, Lines(), ask=lambda text, flags: asked.append(text) or webview2.IDCANCEL,
                                    opener=lambda url: None, bridge=RecordingBridge(),
                                    window_options={"visible": False})
        self.assertEqual(code, 0)
        self.assertEqual(len(asked), 1)
        self.assertIn("could not show its page", asked[0])
        self.assertIn(webview2.DOWNLOAD_PAGE, asked[0])

    def test_the_self_test_data_root_replaces_only_its_own_folder(self):
        out = os.path.join(self.root, "check.json")
        with mock.patch.dict(os.environ):
            first = gui_main.prepare_selftest_root(out)
            self.assertEqual(first, os.path.join(self.root, "check.data"))
            self.assertEqual(os.environ["RBENCH_DATA_ROOT"], first)
            with open(os.path.join(first, "left.txt"), "w") as handle:
                handle.write("from the last self-test")
            self.assertEqual(gui_main.prepare_selftest_root(out), first)
            self.assertFalse(os.path.exists(os.path.join(first, "left.txt")))
            os.remove(os.path.join(first, gui_main.SELFTEST_MARKER))
            with open(os.path.join(first, "mine.txt"), "w") as handle:
                handle.write("a folder of the user's")
            other = gui_main.prepare_selftest_root(out)
            self.assertNotEqual(other, first)
            self.assertTrue(os.path.isfile(os.path.join(first, "mine.txt")))

    def test_the_self_test_reports_the_missing_runtime(self):
        out = os.path.join(self.root, "selftest", "out.json")
        with mock.patch.dict(os.environ):
            self.assertEqual(gui_main.main(["--selftest", out, "--simulate-no-webview2"]), gui_main.EXIT_NO_WEBVIEW2)
        with open(out, encoding="utf-8") as handle:
            result = json.load(handle)
        self.assertFalse(result["ok"])
        self.assertFalse(result["webview2"]["installed"])
        self.assertIn(webview2.DOWNLOAD_PAGE, result["message"])
        self.assertEqual(result["browser_fallback"], "--browser")
        self.assertTrue(os.path.isdir(os.path.join(self.root, "selftest", "out.data", "logs")))


# ---------------------------------------------------------------- the host bridge

class WhereADialogOpens(unittest.TestCase):
    def test_a_picker_never_opens_in_the_folder_rbench_runs_in(self):
        # Live: "Browse" for the game's file opened in rbench's own program folder. Windows does that when a program
        # names no folder and nothing was picked with it before. The dialog's calls are recorded, none is made.
        calls, items = [], []

        def call(_dialog, index, _types, *args):
            calls.append((index, args[-1]))
            return host_dialogs.HRESULT_CANCELLED if index == host_dialogs.SHOW else 0

        def shell_item(path):
            items.append(path)
            return len(items)

        here = os.path.dirname(os.path.abspath(__file__))
        api = mock.Mock(**{"CoCreateInstance.return_value": 0})
        with mock.patch.object(webview2, "api", return_value=api), mock.patch.object(webview2, "com_release"), \
                mock.patch.object(host_dialogs, "_call", call), \
                mock.patch.object(host_dialogs, "_shell_item", shell_item):
            for folder, folders, index, place in (
                    (None, False, host_dialogs.SET_DEFAULT_FOLDER, host_dialogs.THIS_PC),
                    (None, True, host_dialogs.SET_DEFAULT_FOLDER, host_dialogs.THIS_PC),
                    (os.path.join(here, "gone"), False, host_dialogs.SET_DEFAULT_FOLDER, host_dialogs.THIS_PC),
                    (here, False, host_dialogs.SET_FOLDER, here)):
                with self.subTest(folder=folder, folders=folders):
                    del calls[:], items[:]
                    self.assertIsNone(host_dialogs.run_dialog(None, "Pick", [("Programs", "*.exe")], folders=folders,
                                                              folder=folder))
                    self.assertEqual(items, [place])
                    placed = [(number, value) for number, value in calls if number in (
                        host_dialogs.SET_DEFAULT_FOLDER, host_dialogs.SET_FOLDER)]
                    self.assertEqual(placed, [(index, 1)])
                    self.assertLess(calls.index((index, 1)), [number for number, _value in calls].index(
                        host_dialogs.SHOW))


@unittest.skipUnless(WINDOWS, "Windows only")
class Bridge(DataRoot):
    def test_it_implements_the_host_bridge(self):
        bridge = host_dialogs.DesktopBridge()
        self.assertEqual(host_dialogs.check_interface(bridge), [])
        for name in ("pick_file", "pick_folder", "open_path", "open_url", "window_handle", "confirm_close"):
            self.assertTrue(callable(getattr(hostbridge.HostBridge, name)))
        self.assertEqual(bridge.window_handle(), 0)

    def test_the_window_owns_the_prompts(self):
        window = self.hidden_window()
        bridge = host_dialogs.DesktopBridge(window=window)
        self.assertEqual(bridge.window_handle(), window.hwnd)
        window.destroy()
        self.assertEqual(bridge.window_handle(), 0)

    def test_only_github_and_the_labs_pages_open(self):
        bridge = host_dialogs.DesktopBridge(dry_run=True)
        for url in ("http://github.com/x", "https://github.com.example.org/", "https://example.com/",
                    "https://portwatch-vi.xyz/", "https://portwatch-vi.xyz/lab/../x", "http://portwatch-vi.xyz/lab/",
                    "https://portwatch-vi.xyz/lab/%2E%2e/x", "https://portwatch-vi.xyz.example.org/lab/",
                    "https://portwatch-vi.xyz@example.org/lab/", "https://github.com:8443/x",
                    "file:///C:/x/a.exe", "javascript:alert(1)", None):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    bridge.open_url(url)
        bridge.open_url("https://github.com/rbench/rbench/releases")
        self.assertEqual(bridge.calls, [("open_url", "https://github.com/rbench/rbench/releases")])
        bridge.open_url("https://portwatch-vi.xyz/lab/#report/alder")
        self.assertEqual(len(bridge.calls), 2)
        self.assertFalse(bridge.confirm_open_url("https://example.com/"))

    def test_open_path_needs_an_existing_path(self):
        bridge = host_dialogs.DesktopBridge(dry_run=True)
        with self.assertRaises(FileNotFoundError):
            bridge.open_path(os.path.join(self.root, "missing"))
        bridge.open_path(self.root)
        self.assertEqual(bridge.calls[-1], ("open_path", os.path.abspath(self.root)))

    def test_the_close_question(self):
        bridge = host_dialogs.DesktopBridge()
        shown = []
        with mock.patch.object(webview2, "message_box",
                               lambda owner, text, title="rbench", flags=0: shown.append((text, flags)) or answer):
            answer = webview2.IDNO
            self.assertTrue(bridge.confirm_close(False))
            self.assertEqual(shown, [])
            self.assertFalse(bridge.confirm_close(True))
            answer = webview2.IDYES
            self.assertTrue(bridge.confirm_close(True, "Cancel the build task and close?"))
        self.assertTrue(shown[0][0].startswith("Stop the run and close?"))
        self.assertTrue(shown[1][0].startswith("Cancel the build task and close?"))
        self.assertEqual(shown[0][1] & 0xF, webview2.MB_YESNO)

    def test_the_api_reaches_the_bridge_with_the_purposes_titles(self):
        from rbench import server
        cfg = core_support.fake_config(self.data)
        bridge = host_dialogs.DesktopBridge(dry_run=True)
        bridge.answers.update(file=os.path.join(self.root, "a.exe"), folder=self.root)
        httpd, url = server.open_app(cfg, bridge=bridge, registry=tasks.Registry(), startup=False)
        try:
            for purpose, (title, filters) in sorted(hostbridge.FILE_PURPOSES.items()):
                response = httpd.api.handle("POST", "/api/dialog/file", {}, {"purpose": purpose})
                self.assertEqual((response.status, response.data["path"]), (200, bridge.answers["file"]))
                self.assertEqual(bridge.calls[-1], ("pick_file", title))
            for purpose, title in sorted(hostbridge.FOLDER_PURPOSES.items()):
                response = httpd.api.handle("POST", "/api/dialog/folder", {}, {"purpose": purpose})
                self.assertEqual((response.status, response.data["path"]), (200, self.root))
                self.assertEqual(bridge.calls[-1], ("pick_folder", title))
        finally:
            httpd.close(timeout_s=10)

    def test_the_file_dialog_is_set_up_through_com(self):
        # The Common Item Dialog is made and configured (title, filters, options) but never shown.
        seen = {}

        class Stop(Exception):
            pass

        def look(dialog):
            options = wt.DWORD()
            host_dialogs._call(dialog, host_dialogs.GET_OPTIONS, [ctypes.POINTER(wt.DWORD)], ctypes.byref(options))
            seen["options"] = options.value
            # Where a picker opens the first time: Windows knows the place by this name.
            place = host_dialogs._shell_item(host_dialogs.THIS_PC)
            seen["place"] = bool(place)
            webview2.com_release(place)
            raise Stop()

        for folders in (False, True):
            with self.subTest(folders=folders):
                with self.assertRaises(Stop):
                    host_dialogs._on_own_thread(host_dialogs.run_dialog, None, "rbench test", [("Programs", "*.exe")],
                                                folders=folders, folder=self.root, name="a.exe", on_shown=look)
                wanted = host_dialogs.FOS_FORCEFILESYSTEM | host_dialogs.FOS_PATHMUSTEXIST | \
                    host_dialogs.FOS_DONTADDTORECENT | host_dialogs.FOS_NOCHANGEDIR
                wanted |= host_dialogs.FOS_PICKFOLDERS if folders else host_dialogs.FOS_FILEMUSTEXIST
                self.assertEqual(seen["options"] & wanted, wanted)
                self.assertTrue(seen["place"])


def same_path(path):
    """A path in one spelling (long names, one case), for comparing what a dialog answers."""
    return os.path.normcase(os.path.realpath(path)) if path else path


def find_dialog(title, timeout_s=20.0):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.restype = wt.HWND
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        hwnd = user32.FindWindowW("#32770", title)
        if hwnd:
            return hwnd
        time.sleep(0.1)
    return None


def name_box(dialog):
    """The Edit control of the dialog's name box: inside the control with id 1148 (cmb13) of a file dialog, the
    Edit with id 1152 (edt1) of a folder dialog."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetParent.restype = wt.HWND
    user32.GetParent.argtypes = [wt.HWND]
    user32.GetDlgCtrlID.argtypes = [wt.HWND]
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    found = []
    buffer = ctypes.create_unicode_buffer(64)

    def visit(hwnd, lparam):
        if user32.GetClassNameW(hwnd, buffer, 64) and buffer.value == "Edit":
            if user32.GetDlgCtrlID(hwnd) == 1152 and user32.GetParent(hwnd) == dialog:
                found.append(hwnd)
                return False
            parent = hwnd
            for _ in range(3):
                parent = user32.GetParent(parent)
                if not parent or parent == dialog:
                    break
                if user32.GetDlgCtrlID(parent) == 1148:
                    found.append(hwnd)
                    return False
        return True

    user32.EnumChildWindows(dialog, webview2.WNDENUMPROC(visit), 0)
    return found[0] if found else None


def answer_file_dialog(title, path, done, folder=False):
    """Answers the dialog from a thread of its own: types path into its name box and presses OK. A folder dialog
    goes into the folder that way, so its box is then emptied and OK pressed again (the folder shown is chosen).
    A dialog still open 10 s later is cancelled: a test never hangs on it."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPCWSTR]
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.IsWindow.argtypes = [wt.HWND]
    dialog = find_dialog(title)
    if not dialog:
        done.append("no dialog")
        return
    time.sleep(0.5)
    edit = name_box(dialog)
    if not edit:
        done.append("no name box")
        user32.PostMessageW(dialog, 0x0111, webview2.IDCANCEL, 0)
        return
    steps = [path, ""] if folder else [path]
    for text in steps:
        user32.SendMessageW(edit, 0x000C, 0, text)          # WM_SETTEXT
        time.sleep(0.3)
        user32.PostMessageW(dialog, 0x0111, webview2.IDOK, 0)
        time.sleep(1.0)
    deadline = time.monotonic() + 10
    while user32.IsWindow(dialog) and time.monotonic() < deadline:
        time.sleep(0.1)
    if user32.IsWindow(dialog):
        user32.PostMessageW(dialog, 0x0111, webview2.IDCANCEL, 0)
        done.append("still open: cancelled")
        return
    done.append("answered")


class VisibleDialogs(DataRoot):
    """The real dialogs on the screen, answered by a thread of this test (RBENCH_GUI_TESTS=1)."""

    def setUp(self):
        allowed, why = gui_tests_allowed()
        if not allowed:
            self.skipTest(why)
        DataRoot.setUp(self)

    def run_window(self):
        window = webview2.HostWindow(title="rbench test", visible=False)
        thread = threading.Thread(target=window.run, daemon=True)
        thread.start()
        self.assertTrue(window.created.wait(10))
        self.addCleanup(lambda: (window.alive and window.call(window.destroy, timeout=10), thread.join(10)))
        return window

    def test_the_file_picker_returns_a_path_through_the_bridge(self):
        # Acceptance (WP-I): the file picker returns a path through HostBridge.
        target = os.path.join(self.root, "constructed.exe")
        with open(target, "wb") as handle:
            handle.write(b"MZ constructed, never started")
        window = self.run_window()
        bridge = host_dialogs.DesktopBridge(window=window)
        title, filters = hostbridge.FILE_PURPOSES["runner_exe"]
        done = []
        answering = threading.Thread(target=answer_file_dialog, args=(title, target, done), daemon=True)
        answering.start()
        self.assertEqual(same_path(bridge.pick_file(title, filters)), same_path(target))
        answering.join(20)
        self.assertEqual(done, ["answered"])

    def test_the_folder_picker_without_a_window(self):
        folder = os.path.join(self.root, "pick me")
        os.makedirs(folder)
        bridge = host_dialogs.DesktopBridge()
        title = hostbridge.FOLDER_PURPOSES["export"]
        done = []
        answering = threading.Thread(target=answer_file_dialog, args=(title, folder, done, True), daemon=True)
        answering.start()
        self.assertEqual(same_path(bridge.pick_folder(title)), same_path(folder), done)
        answering.join(20)
        self.assertEqual(done, ["answered"])

    def test_cancel_answers_none(self):
        bridge = host_dialogs.DesktopBridge()
        title = "rbench test cancel"

        def cancel():
            dialog = find_dialog(title)
            time.sleep(0.3)
            webview2.api().PostMessageW(dialog, 0x0111, webview2.IDCANCEL, 0)

        threading.Thread(target=cancel, daemon=True).start()
        self.assertIsNone(bridge.pick_file(title, [("Programs", "*.exe")]))

    def test_the_close_question_on_the_screen(self):
        window = self.run_window()
        bridge = host_dialogs.DesktopBridge(window=window)

        def yes():
            dialog = find_dialog("rbench")
            time.sleep(0.3)
            webview2.api().PostMessageW(dialog, 0x0111, webview2.IDYES, 0)

        threading.Thread(target=yes, daemon=True).start()
        self.assertTrue(bridge.confirm_close(True))


# ---------------------------------------------------------------- manifests and launchers

def manifest_level(data):
    tree = ElementTree.fromstring(data)
    found = tree.find(".//v3:requestedExecutionLevel", MANIFEST_NS)
    if found is None:
        found = tree.find(".//v1:trustInfo//v1:requestedExecutionLevel", MANIFEST_NS)
    return found.get("level"), found.get("uiAccess")


class Manifests(unittest.TestCase):
    def test_execution_levels(self):
        # Acceptance (WP-I): rbench-capture.exe has requireAdministrator, the others asInvoker.
        for name, level in LEVELS.items():
            with self.subTest(name=name):
                with open(os.path.join(LAUNCHER, name), "rb") as handle:
                    data = handle.read()
                self.assertEqual(manifest_level(data), (level, "false"))
                tree = ElementTree.fromstring(data)
                self.assertIsNotNone(tree.find(".//{urn:schemas-microsoft-com:compatibility.v1}supportedOS"))
                text = data.decode("utf-8")
                self.assertIn("<longPathAware", text)
                self.assertEqual("PerMonitorV2" in text, name == "rbench.manifest")

    @unittest.skipUnless(WINDOWS, "Windows only")
    def test_windows_reads_each_manifest(self):
        class ACTCTXW(ctypes.Structure):
            _fields_ = [("cbSize", wt.ULONG), ("dwFlags", wt.DWORD), ("lpSource", wt.LPCWSTR),
                        ("wProcessorArchitecture", wt.USHORT), ("wLangId", wt.USHORT),
                        ("lpAssemblyDirectory", wt.LPCWSTR), ("lpResourceName", wt.LPCWSTR),
                        ("lpApplicationName", wt.LPCWSTR), ("hModule", wt.HMODULE)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateActCtxW.restype = wt.HANDLE
        kernel32.CreateActCtxW.argtypes = [ctypes.POINTER(ACTCTXW)]
        kernel32.ReleaseActCtx.argtypes = [wt.HANDLE]
        for name in LEVELS:
            with self.subTest(name=name):
                context = ACTCTXW(ctypes.sizeof(ACTCTXW), 0, os.path.join(LAUNCHER, name))
                handle = kernel32.CreateActCtxW(ctypes.byref(context))
                self.assertNotIn(handle, (None, wt.HANDLE(-1).value), "error %d" % ctypes.get_last_error())
                kernel32.ReleaseActCtx(handle)

    def test_the_icon(self):
        with open(os.path.join(LAUNCHER, "icon.ico"), "rb") as handle:
            data = handle.read()
        reserved, kind, count = struct.unpack("<HHH", data[:6])
        self.assertEqual((reserved, kind), (0, 1))
        sizes = set()
        for index in range(count):
            width, height, colours, _, planes, bits, size, offset = struct.unpack(
                "<BBBBHHII", data[6 + 16 * index:22 + 16 * index])
            sizes.add(width or 256)
            self.assertEqual(bits, 32)
            self.assertEqual(data[offset:offset + 8], b"\x89PNG\r\n\x1a\n")
            self.assertLessEqual(offset + size, len(data))
        self.assertTrue({16, 24, 32, 48, 256} <= sizes, sizes)


def pe_facts(path):
    with open(path, "rb") as handle:
        data = handle.read(4096)
    offset = struct.unpack("<I", data[0x3C:0x40])[0]
    assert data[offset:offset + 4] == b"PE\0\0"
    optional = offset + 24
    magic, = struct.unpack("<H", data[optional:optional + 2])
    subsystem, characteristics = struct.unpack("<HH", data[optional + 68:optional + 72])
    return {"pe32plus": magic == 0x20B, "subsystem": subsystem, "characteristics": characteristics}


def resource(path, name, kind):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LoadLibraryExW.restype = wt.HMODULE
    kernel32.LoadLibraryExW.argtypes = [wt.LPCWSTR, wt.HANDLE, wt.DWORD]
    kernel32.FindResourceW.restype = wt.HANDLE
    kernel32.FindResourceW.argtypes = [wt.HMODULE, ctypes.c_void_p, ctypes.c_void_p]
    kernel32.SizeofResource.restype = wt.DWORD
    kernel32.SizeofResource.argtypes = [wt.HMODULE, wt.HANDLE]
    kernel32.LoadResource.restype = wt.HANDLE
    kernel32.LoadResource.argtypes = [wt.HMODULE, wt.HANDLE]
    kernel32.LockResource.restype = ctypes.c_void_p
    kernel32.LockResource.argtypes = [wt.HANDLE]
    kernel32.FreeLibrary.argtypes = [wt.HMODULE]
    module = kernel32.LoadLibraryExW(path, None, 0x2 | 0x20)       # as a data file and image resource
    if not module:
        raise OSError(ctypes.get_last_error(), "LoadLibraryExW")
    try:
        found = kernel32.FindResourceW(module, ctypes.c_void_p(name), ctypes.c_void_p(kind))
        if not found:
            return None
        size = kernel32.SizeofResource(module, found)
        return ctypes.string_at(kernel32.LockResource(kernel32.LoadResource(module, found)), size)
    finally:
        kernel32.FreeLibrary(module)


def product_version(path):
    version = ctypes.WinDLL("version", use_last_error=True)
    size = version.GetFileVersionInfoSizeW(path, None)
    buffer = ctypes.create_string_buffer(size)
    version.GetFileVersionInfoW(path, 0, size, buffer)
    value, length = ctypes.c_void_p(), wt.UINT()
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wt.UINT)]
    if not version.VerQueryValueW(buffer, "\\StringFileInfo\\040904B0\\ProductVersion", ctypes.byref(value),
                                  ctypes.byref(length)):
        return None
    return ctypes.wstring_at(value.value, length.value).rstrip("\0")


class ErrorMode:
    """No system message box for the children started here (a DLL the loader misses, a crash)."""

    def __enter__(self):
        self.kernel32 = ctypes.WinDLL("kernel32")
        self.before = self.kernel32.SetErrorMode(0x0001 | 0x0002)     # SEM_FAILCRITICALERRORS, NOGPFAULTERRORBOX
        return self

    def __exit__(self, *exc):
        self.kernel32.SetErrorMode(self.before)


def build_tools_reason():
    if not WINDOWS:
        return "Windows only"
    base = sys.base_prefix
    tag = "python%d%d" % sys.version_info[:2]
    if not os.path.isfile(os.path.join(base, "include", "Python.h")) or not os.path.isfile(
            os.path.join(base, "libs", tag + ".lib")):
        return "this Python has no include\\Python.h or libs\\%s.lib to build the launchers against" % tag
    if not os.path.isfile(os.path.join(base, "python.exe")):
        return "this Python has no python.exe at its base"
    program_files = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles") or ""
    if not shutil.which("cl.exe") and not os.path.isfile(
            os.path.join(program_files, "Microsoft Visual Studio", "Installer", "vswhere.exe")):
        return "no Visual Studio Build Tools (vswhere.exe or cl.exe) on this PC"
    return None


@unittest.skipUnless(WINDOWS, "Windows only")
class Launchers(unittest.TestCase):
    """launcher/build.cmd builds the three programs; a small install (this Python's DLLs and a zip of its standard
    library as runtime\\, the worktree's rbench as app\\) runs rbench-cli.exe and rbench.exe --info. The capture
    broker is never started (it would write to the machine's ProgramData)."""

    @classmethod
    def setUpClass(cls):
        reason = build_tools_reason()
        if reason:
            raise unittest.SkipTest(reason)
        cls.root = core_support.temp_dir()
        try:
            cls.exe_dir = os.path.join(cls.root, "build")
            done = subprocess.run(["cmd.exe", "/d", "/c", os.path.join(LAUNCHER, "build.cmd"), sys.base_prefix,
                                   cls.exe_dir], capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
            output = (done.stdout + done.stderr).decode("utf-8", "replace")
            if done.returncode != 0:
                if "no Visual Studio " in output:     # build.cmd found no compiler: skip, not fail
                    raise unittest.SkipTest("no Visual Studio with the C++ x64 compiler")
                raise AssertionError("build.cmd failed:\n" + output[-3000:])
            cls.install = os.path.join(cls.root, "install")
            cls.make_install(cls.install)
        except BaseException:
            core_support.remove_dir(cls.root)
            raise

    @classmethod
    def tearDownClass(cls):
        core_support.remove_dir(cls.root)

    @classmethod
    def make_install(cls, install):
        runtime = os.path.join(install, "runtime")
        os.makedirs(runtime)
        for name in ("rbench.exe", "rbench-cli.exe", "rbench-capture.exe"):
            shutil.copy2(os.path.join(cls.exe_dir, name), install)
        base = sys.base_prefix
        tag = "python%d%d" % sys.version_info[:2]
        for name in (tag + ".dll", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
            if os.path.isfile(os.path.join(base, name)):
                shutil.copy2(os.path.join(base, name), runtime)
        for path in glob.glob(os.path.join(base, "DLLs", "*.pyd")) + glob.glob(os.path.join(base, "DLLs", "*.dll")):
            if not os.path.basename(path).lower().startswith(("_tkinter", "tcl", "tk", "_test")):
                shutil.copy2(path, runtime)
        skip = {"test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages",
                "__pycache__", "venv", "pydoc_data"}
        lib = os.path.join(base, "Lib")
        with zipfile.ZipFile(os.path.join(runtime, tag + ".zip"), "w", zipfile.ZIP_STORED) as archive:
            for folder, dirs, files in os.walk(lib):
                dirs[:] = [d for d in dirs if d not in skip]
                for name in files:
                    if name.endswith(".py"):
                        archive.write(os.path.join(folder, name), os.path.relpath(os.path.join(folder, name), lib))
        shutil.copytree(os.path.join(ROOT, "rbench"), os.path.join(install, "app", "rbench"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for extra in ("routes", "presets"):
            if os.path.isdir(os.path.join(ROOT, extra)):
                shutil.copytree(os.path.join(ROOT, extra), os.path.join(install, "app", extra))

    def environment(self, data):
        environ = dict(os.environ, RBENCH_DATA_ROOT=data, LOCALAPPDATA=os.path.join(self.root, "Local"),
                       APPDATA=os.path.join(self.root, "Roaming"))
        environ.pop(paths.LAUNCHER_ENV, None)
        return environ

    def run_program(self, name, args, data, folder=None, timeout=120):
        with ErrorMode():
            return subprocess.run([os.path.join(folder or self.install, name)] + list(args), capture_output=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL, env=self.environment(data))

    def test_the_programs(self):
        import rbench
        subsystems = {"rbench.exe": 2, "rbench-cli.exe": 3, "rbench-capture.exe": 2}     # 2 windowed, 3 console
        for name, subsystem in subsystems.items():
            with self.subTest(name=name):
                path = os.path.join(self.exe_dir, name)
                facts = pe_facts(path)
                self.assertTrue(facts["pe32plus"])
                self.assertEqual(facts["subsystem"], subsystem)
                for flag in (0x0020, 0x0040, 0x0100, 0x4000):   # high-entropy VA, ASLR, NX, Control Flow Guard
                    self.assertTrue(facts["characteristics"] & flag, hex(flag))
                manifest = resource(path, 1, 24)
                self.assertEqual(manifest_level(manifest)[0], LEVELS[name.replace(".exe", ".manifest")])
                self.assertIsNotNone(resource(path, 1, 14))      # the icon group
                self.assertEqual(product_version(path), rbench.__version__)
                self.assertLess(os.path.getsize(path), 400 * 1024)

    def test_rbench_cli_runs_the_command_line(self):
        data = os.path.join(self.root, "data-cli")
        done = self.run_program("rbench-cli.exe", ["--help"], data)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace")[-2000:])
        self.assertIn(b"usage: rbench-cli", done.stdout)
        done = self.run_program("rbench-cli.exe", ["--no-such-option"], data)
        self.assertNotEqual(done.returncode, 0)

    def test_rbench_exe_runs_the_app_in_its_own_python(self):
        data = os.path.join(self.root, "data-gui")
        out = os.path.join(self.root, "info.json")
        done = self.run_program("rbench.exe", ["--info", out], data)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace")[-2000:])
        with open(out, encoding="utf-8") as handle:
            info = json.load(handle)
        exe = os.path.join(self.install, "rbench.exe")
        self.assertEqual(os.path.normcase(info["executable"]), os.path.normcase(exe))
        self.assertEqual(os.path.normcase(info["launcher"]), os.path.normcase(exe))
        self.assertEqual(os.path.normcase(info["argv0"]), os.path.normcase(exe))
        self.assertEqual(info["argv"], ["--info", out])
        self.assertEqual(os.path.normcase(info["install_root"]), os.path.normcase(self.install))
        self.assertEqual(os.path.normcase(info["python_exe"]),
                         os.path.normcase(os.path.join(self.install, "runtime", "python.exe")))
        self.assertEqual(os.path.normcase(info["app_root"]), os.path.normcase(os.path.join(self.install, "app")))
        tag = "python%d%d" % sys.version_info[:2]
        runtime = os.path.join(self.install, "runtime")
        self.assertEqual([os.path.normcase(item) for item in info["sys_path"]],
                         [os.path.normcase(item) for item in (os.path.join(runtime, tag + ".zip"), runtime,
                                                              os.path.join(self.install, "app"))])
        self.assertEqual(info["flags"], {"isolated": 1, "dont_write_bytecode": 1})
        self.assertFalse(os.path.exists(os.path.join(self.install, "app", "rbench", "__pycache__")))
        self.assertTrue(os.path.isfile(os.path.join(data, "logs", "app.log")))

    def test_a_missing_runtime_is_named(self):
        empty = os.path.join(self.root, "no-runtime")
        os.makedirs(empty, exist_ok=True)
        shutil.copy2(os.path.join(self.exe_dir, "rbench-cli.exe"), empty)
        done = self.run_program("rbench-cli.exe", ["--help"], os.path.join(self.root, "data-x"), folder=empty)
        self.assertEqual(done.returncode, 121)
        self.assertIn(b"runtime is missing", done.stderr)

    def test_the_self_test_through_rbench_exe(self):
        # Acceptance (WP-I), with RBENCH_GUI_TESTS=1: rbench.exe --selftest opens the window, loads the page,
        # receives the event stream, writes a PNG and exits 0.
        allowed, why = gui_tests_allowed()
        if not allowed:
            self.skipTest(why)
        if not webview2.runtime_status()["installed"]:
            self.skipTest("the WebView2 Runtime is not installed on this PC")
        out = os.path.join(self.root, "selftest", "out.json")
        done = self.run_program("rbench.exe", ["--selftest", out], os.path.join(self.root, "data-selftest"),
                                timeout=300)
        with open(out, encoding="utf-8") as handle:
            result = json.load(handle)
        failed = [check for check in result["checks"] if not check["ok"]]
        self.assertEqual(failed, [])
        self.assertEqual(done.returncode, 0)
        self.assertTrue(os.path.getsize(os.path.join(self.root, "selftest", "out.png")) > 1000)


if __name__ == "__main__":
    unittest.main()
