# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ctypes
import ctypes.wintypes as wt
import datetime
import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from unittest import mock

import core_support
from rbench import winutil

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sleeper(seconds=30):
    return subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(%d)" % seconds],
                            stdin=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)


@unittest.skipUnless(os.name == "nt", "real windows")
class WindowPlaceTest(unittest.TestCase):
    """What rbench says about a window whose frames do not reach the screen, and the two ways it puts one right."""

    def window(self, left, top, width, height, extra=0, kind="STATIC"):
        user32 = winutil.user32
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32] + \
            [ctypes.c_int] * 4 + [ctypes.c_void_p] * 4
        user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        hwnd = user32.CreateWindowExW(extra, kind, "private words", 0x90000000 | 0x20000, left, top, width, height,
                                      None, None, None, None)      # popup, visible, with a minimise box
        self.assertTrue(hwnd)
        self.addCleanup(user32.DestroyWindow, hwnd)
        return hwnd

    def test_a_larger_helper_window_is_not_taken_for_the_games(self):
        """A runner whose picture has another shape than the screen puts a black window behind it. rbench once took that
        one, being the largest, brought it to the front and flew the route behind it."""
        behind = self.window(20, 20, 500, 400, extra=0x80 | 0x08000000)
        self.assertEqual(winutil.find_main_window(os.getpid()), behind, "better than none")
        game = self.window(50, 50, 400, 200)
        small = self.window(60, 60, 100, 100)
        self.assertEqual([hwnd for hwnd, _area in winutil.windows_of(os.getpid())], [game, small, behind])
        self.assertEqual(winutil.find_main_window(os.getpid()), game)

    def test_a_box_of_a_program_is_told_from_its_other_windows(self):
        self.window(50, 50, 400, 200)
        self.assertIsNone(winutil.open_box(os.getpid()))
        self.window(60, 60, 200, 100, kind="#32770")                # the class of every message box
        self.assertEqual(winutil.open_box(os.getpid()), "private words")
        self.assertIsNone(winutil.open_box(os.getppid()), "another program's")

    def over(self, game, look_inside=True):
        """What covering() says about the game's window when every other window is another program's."""
        with mock.patch.object(winutil, "_window_pid", side_effect=lambda hwnd: 1 if hwnd == game else os.getpid()):
            return winutil.covering(game, look_inside)

    def test_a_window_of_another_program_over_the_game(self):
        game = self.window(50, 50, 400, 200)
        winutil.raise_window(game)
        self.assertEqual(self.over(game), [])
        beside = self.window(440, 60, 200, 100)             # 10 px of it reach over, like a large window's border
        winutil.raise_window(beside)
        self.assertEqual(self.over(game), [])
        cover, second = self.window(60, 60, 100, 100), self.window(80, 80, 100, 100)
        for hwnd in (cover, second):
            winutil.raise_window(hwnd)
        for look_inside in (True, False):
            self.assertEqual([name.lower() for name in self.over(game, look_inside)], ["python.exe"], "named once")
        self.assertEqual(winutil.covering(game), [], "the game's own windows do not count")
        winutil.user32.ShowWindow(cover, 0)
        winutil.user32.ShowWindow(second, 0)
        self.assertEqual(self.over(game), [])

    def test_a_see_through_window_counts_when_something_is_on_it(self):
        """An overlay that is not open lies over every game and shows nothing; one with a picture hides the game."""
        user32 = winutil.user32
        user32.SetLayeredWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_ubyte, ctypes.c_uint32]
        game = self.window(50, 50, 400, 200)
        winutil.raise_window(game)                          # above whatever else is on the desktop
        overlay = self.window(50, 50, 400, 200, extra=0x80000 | 0x20)
        user32.SetLayeredWindowAttributes(overlay, 0, 255, 2)
        winutil.raise_window(overlay)
        user32.UpdateWindow.argtypes = [ctypes.c_void_p]
        for hwnd in (game, overlay):
            # Painted, as programs with a message loop are. The game's comes first: until the window below is painted,
            # Windows paints nothing on one that clicks go through, and then there is indeed nothing on it.
            user32.UpdateWindow(hwnd)
        time.sleep(0.5)
        self.assertTrue(self.is_above(overlay, game))
        self.assertIn("see-through, clicks go through) over 100 %", winutil.window_state(game))
        self.assertEqual(self.over(game, look_inside=False), [], "not known without a look inside")
        self.assertEqual([name.lower() for name in self.over(game)], ["python.exe"], "black when drawn alone (2, 0): the "
                         "overlay %s, the ordinary window %s; the screen there: %s" % (
                             [winutil._black_when_drawn(overlay, way) for way in (2, 0)],
                             [winutil._black_when_drawn(game, way) for way in (2, 0)], self.on_screen(overlay)))
        with mock.patch.object(winutil, "_black_when_drawn", side_effect=lambda hwnd, way: way == 2):
            self.assertEqual(len(self.over(game)), 1, "one black look is not enough")
        with mock.patch.object(user32, "PrintWindow", return_value=0):
            self.assertEqual(len(self.over(game)), 1, "it cannot be told, so it counts")
        with mock.patch.object(user32, "PrintWindow", return_value=1):
            self.assertEqual(self.over(game), [], "black all over: nothing is on it")
        user32.SetLayeredWindowAttributes(overlay, 0, 0, 2)
        self.assertEqual(self.over(game), [], "Windows shows nothing of it")

    def on_screen(self, hwnd):
        """The colours the screen shows at a few points inside a window."""
        user32, gdi32, rect = winutil.user32, ctypes.WinDLL("gdi32"), wt.RECT()
        user32.GetDC.restype, user32.GetDC.argtypes = wt.HDC, [wt.HWND]
        user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        gdi32.GetPixel.restype, gdi32.GetPixel.argtypes = wt.DWORD, [wt.HDC, ctypes.c_int, ctypes.c_int]
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        screen = user32.GetDC(None)
        try:
            return ["%06x" % gdi32.GetPixel(screen, rect.left + x, rect.top + 100) for x in (20, 200, 380)]
        finally:
            user32.ReleaseDC(None, screen)

    def is_above(self, upper, lower):
        other = winutil.user32.GetWindow(lower, 3)
        while other and other != upper:
            other = winutil.user32.GetWindow(other, 3)
        return other == upper

    def test_a_window_on_top_is_named_and_the_window_is_put_above_it(self):
        game, cover = self.window(50, 50, 400, 200), self.window(50, 50, 200, 200)
        winutil.raise_window(cover)
        self.assertTrue(self.is_above(cover, game))
        state = winutil.window_state(game)
        self.assertIn("400 x 200 at 50, 50", state)
        self.assertRegex(state, r"(?i)python[^;]* \(Static\) over 50 %")
        self.assertNotIn("private words", state)
        words, _program = winutil.who_is_in_front(0)
        self.assertTrue(words)
        self.assertNotIn("private words", words)
        winutil.raise_window(game)
        self.assertTrue(self.is_above(game, cover))
        self.assertNotRegex(winutil.window_state(game), r"\(Static\)")
        self.assertFalse(winutil.user32.GetWindowLongW(game, -20) & 0x8, "an ordinary window again")

    def asked_from_outside(self, what, game, *arguments):
        """As with a game: the window's own thread reads its messages while rbench asks from another one. Whether it
        was minimised, again and again until rbench is through."""
        message, states = wt.MSG(), []
        asking = threading.Thread(target=what, args=(game,) + arguments)
        asking.start()
        while asking.is_alive():
            while winutil.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                winutil.user32.DispatchMessageW(ctypes.byref(message))
            states.append(bool(winutil.user32.IsIconic(game)))
            time.sleep(0.01)
        asking.join()
        return states

    def test_minimised_and_shown_again(self):
        game = self.window(50, 50, 400, 200)
        states = self.asked_from_outside(winutil.show_window_again, game, 0.5)
        self.assertIn(True, states)
        self.assertFalse(states[-1])
        self.assertNotIn("minimised", winutil.window_state(game))
        self.assertIn("400 x 200 at 50, 50", winutil.window_state(game))

    def test_a_window_is_brought_back_without_being_minimised_for_it(self):
        game = self.window(50, 50, 400, 200)
        self.assertNotIn(True, self.asked_from_outside(winutil.bring_back, game))
        winutil.user32.ShowWindow(game, 6)
        self.assertTrue(winutil.user32.IsIconic(game))
        self.assertFalse(self.asked_from_outside(winutil.bring_back, game)[-1])

    def test_a_window_that_is_gone(self):
        self.assertEqual(winutil.window_state(0), "the window is gone")


class InFrontTest(unittest.TestCase):
    """What rbench's log says has the front while the game has not."""

    def words(self, front, kind="Any", owner="Other.exe", game=77):
        """Windows as this test says it is: the window in front, its class, and its program's file."""
        def class_name(_hwnd, buffer, _size):
            buffer.value = kind
            return len(kind)
        windows = mock.Mock(spec=["GetForegroundWindow", "GetClassNameW"], GetClassNameW=class_name,
                            GetForegroundWindow=lambda: front)
        with mock.patch.object(winutil, "user32", windows), \
                mock.patch.object(winutil, "_window_pid", side_effect={77: 7, 78: 7, 99: 9, 55: 0}.get), \
                mock.patch.object(winutil, "process_image", side_effect=lambda pid: owner and "some/folder/" + owner):
            return winutil.who_is_in_front(game)

    def test_a_program_the_desktop_or_no_window(self):
        self.assertEqual(self.words(99), ("Other.exe", True))
        self.assertEqual(self.words(99, owner=None), ("process 9", True))
        for kind in ("Progman", "WorkerW"):
            self.assertEqual(self.words(99, kind, "explorer.exe"), ("the desktop", False))
        self.assertEqual(self.words(99, "Shell_TrayWnd", "explorer.exe"), ("the taskbar", False))
        self.assertEqual(self.words(78), ("another window of the runner itself", False))
        for front in (None, 0, 55):                     # 55: a window that has gone since
            self.assertEqual(self.words(front), ("no window", False))
        self.assertEqual(self.words(77), ("the game again, a moment later", False))


class ClockTest(unittest.TestCase):
    def test_qpc(self):
        hz = winutil.qpc_hz()
        self.assertGreater(hz, 0)
        first = winutil.qpc()
        time.sleep(0.02)
        second = winutil.qpc()
        self.assertGreater(second, first)
        self.assertAlmostEqual((second - first) / hz, 0.02, delta=0.015)

    def test_utc_text(self):
        moment = datetime.datetime(2026, 12, 15, 6, 15, 0, 123456, tzinfo=datetime.timezone.utc)
        self.assertEqual(winutil.utc_iso(moment), "2026-12-15T06:15:00Z")
        self.assertEqual(winutil.utc_iso(moment, micro=True), "2026-12-15T06:15:00.123456Z")
        self.assertEqual(winutil.utc_stamp(moment), "20261215T061500Z")
        self.assertLess(abs((winutil.utc_now() - datetime.datetime.now(datetime.timezone.utc)).total_seconds()), 2)

    def test_clock_pair(self):
        before = winutil.qpc()
        pair = winutil.clock_pair()
        after = winutil.qpc()
        self.assertTrue(before <= pair["qpc"] <= after)
        self.assertRegex(pair["utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$")
        second = winutil.clock_pair()
        utc = [datetime.datetime.strptime(p["utc"], "%Y-%m-%dT%H:%M:%S.%fZ") for p in (pair, second)]
        clock_s = (second["qpc"] - pair["qpc"]) / winutil.qpc_hz()
        self.assertAlmostEqual((utc[1] - utc[0]).total_seconds(), clock_s, delta=0.002)


class ProcessTest(unittest.TestCase):
    def test_own_process(self):
        me = [p for p in winutil.list_processes() if p["pid"] == os.getpid()]
        self.assertEqual(len(me), 1)
        self.assertEqual(me[0]["name"].lower(), os.path.basename(sys.executable).lower())
        self.assertIn(os.getpid(), [p["pid"] for p in winutil.processes_named([me[0]["name"].upper()])])
        self.assertTrue(winutil.pid_alive(os.getpid()))
        self.assertEqual(os.path.normcase(winutil.process_image(os.getpid())), os.path.normcase(sys.executable))
        started = winutil.process_start_time(os.getpid())
        self.assertIsInstance(started, int)
        self.assertEqual(winutil.process_start_time(os.getpid()), started)
        self.assertIsInstance(winutil.is_elevated(), bool)

    def test_child_lifecycle(self):
        child = sleeper()
        try:
            self.assertTrue(winutil.pid_alive(child.pid))
            self.assertFalse(winutil.wait_pid(child.pid, 0.05))
            self.assertTrue(winutil.terminate_pid(child.pid))
            self.assertTrue(winutil.wait_pid(child.pid, 5))
            child.wait(5)
            self.assertFalse(winutil.pid_alive(child.pid))
            self.assertTrue(winutil.wait_pid(child.pid, 0))
        finally:
            if child.poll() is None:
                child.kill()
        self.assertFalse(winutil.pid_alive(0))
        self.assertIsNone(winutil.find_main_window(child.pid))

    def test_job_object_ends_its_processes_when_closed(self):
        job = winutil.kill_on_close_job()
        self.assertTrue(job)
        child = sleeper()
        try:
            self.assertTrue(winutil.assign_to_job(job, child._handle))
            winutil.close_handle(job)
            child.wait(5)
            self.assertIsNotNone(child.returncode)
        finally:
            if child.poll() is None:
                child.kill()

    def test_what_a_program_of_a_job_starts_is_in_the_job(self):
        # Also when the program in between has ended: its number can be another program's by then.
        job = winutil.kill_on_close_job()
        self.addCleanup(winutil.close_handle, job)      # ends what is in it
        starts_another = ("import subprocess, sys; sys.stdin.readline(); print(subprocess.Popen([sys.executable, '-I', "
                          "'-c', 'import time; time.sleep(60)']).pid)")
        with subprocess.Popen([sys.executable, "-I", "-c", starts_another], stdin=subprocess.PIPE, text=True,
                              stdout=subprocess.PIPE, creationflags=winutil.CREATE_NO_WINDOW) as between:
            self.assertFalse(winutil.in_job(job, between.pid))
            self.assertTrue(winutil.assign_to_job(job, between._handle))
            self.assertTrue(winutil.in_job(job, between.pid))
            between.stdin.write("now\n")
            between.stdin.flush()
            last = int(between.stdout.readline())
            between.wait(30)
        self.assertTrue(winutil.in_job(job, last))
        self.assertFalse(winutil.in_job(None, last))
        self.assertFalse(winutil.in_job(job, os.getpid()))
        self.assertFalse(winutil.in_job(job, 0))

    def test_path_is_under(self):
        self.assertTrue(winutil.path_is_under(r"C:\work\hosts\runner-a\runner.exe", r"C:\Work\Hosts"))
        self.assertTrue(winutil.path_is_under(r"C:\work\hosts\a", "C:\\work\\hosts\\"))
        self.assertFalse(winutil.path_is_under(r"C:\work\hosts-old\runner.exe", r"C:\work\hosts"))
        self.assertFalse(winutil.path_is_under(r"C:\work\hosts", r"C:\work\hosts"))
        self.assertFalse(winutil.path_is_under(None, r"C:\work"))
        self.assertFalse(winutil.path_is_under(r"C:\x", ""))


class MachineTest(unittest.TestCase):
    def test_machine_state(self):
        state = winutil.machine_state(0.1)
        for key in ("gpu", "driver", "display", "on_battery", "power_plan", "quiet", "cpu_load_percent",
                    "gpu_utilization_percent", "sample_s"):
            self.assertIn(key, state)
        self.assertIn(state["on_battery"], (True, False, None))
        if state["display"] is not None:
            self.assertRegex(state["display"], r"^\d+x\d+@\d+$")
        if state["cpu_load_percent"] is not None:
            self.assertTrue(0 <= state["cpu_load_percent"] <= 100)
            self.assertIsInstance(state["quiet"], bool)

    def test_keep_awake_and_console_handler(self):
        winutil.keep_awake(True)
        winutil.keep_awake(False)
        token = winutil.add_console_close_handler(lambda event: None)
        winutil.remove_console_close_handler(token)
        winutil.remove_console_close_handler(None)

    def test_windows_of_a_process_without_windows(self):
        self.assertEqual(winutil.windows_of(os.getpid()), [])
        self.assertFalse(winutil.is_window(0))
        self.assertFalse(winutil.is_window(None))


def pythonw():
    """pythonw.exe next to this interpreter (no console window), or None."""
    for folder in (os.path.dirname(sys.executable), os.path.dirname(getattr(sys, "_base_executable", "") or "")):
        candidate = os.path.join(folder, "pythonw.exe")
        if folder and os.path.isfile(candidate):
            return candidate
    return None


def run_filtered(test, code, timeout_s=30.0, owner=None):
    """Run code (Python; it gets the repo folder and an output path in sys.argv) with a filtered administrator
    token, as an application started unelevated with UAC on gets it: runas /trustlevel:0x20000. Returns the
    JSON the code wrote to its output path; skips where that is impossible (not elevated, no runas, no
    pythonw.exe for a run without a window). The child works in a folder that names this user's SID
    (core_support.temp_dir_for_this_user), so it is let in whoever owns the folder; owner (a SID) is given the
    folder before the child starts."""
    if not winutil.is_elevated():
        test.skipTest("this process is not elevated: there is no administrator token to filter")
    runas = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "runas.exe")
    interpreter = pythonw()
    if not os.path.isfile(runas) or interpreter is None:
        test.skipTest("runas.exe or pythonw.exe is missing")
    folder = core_support.temp_dir_for_this_user("rbench-test-filtered-")
    test.addCleanup(shutil.rmtree, folder, True)
    if owner is not None:
        core_support.icacls(folder, "/setowner", "*" + owner, "/Q")
        test.assertEqual(winutil.folder_owner(folder), owner)
    script, output = os.path.join(folder, "child.py"), os.path.join(folder, "out.json")
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(code)
    line = subprocess.list2cmdline([interpreter, "-I", script, REPO, output])
    done = subprocess.run([runas, "/trustlevel:0x20000", line], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, creationflags=winutil.CREATE_NO_WINDOW, timeout=30)
    if done.returncode != 0:
        test.skipTest("runas /trustlevel is not possible here (exit %d)" % done.returncode)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if os.path.isfile(output):
            try:
                with open(output, encoding="utf-8") as handle:
                    return json.load(handle)
            except ValueError:
                pass                                   # still being written
        time.sleep(0.1)
    test.fail("the filtered child wrote nothing within %.0f s" % timeout_s)


TOKEN_CHILD = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from rbench import elevate, winutil
summary = elevate.token_summary(os.getpid())
with open(sys.argv[2] + ".tmp", "w", encoding="utf-8") as handle:
    json.dump({"is_elevated": winutil.is_elevated(), "summary": summary}, handle)
os.replace(sys.argv[2] + ".tmp", sys.argv[2])
"""


class TokenTest(unittest.TestCase):
    def test_sid_round_trip(self):
        for text in ("S-1-5-32-544", "S-1-16-8192", "S-1-5-18"):
            sid = winutil.sid_from_string(text)
            self.assertEqual(winutil.sid_to_string(sid), text)
        with self.assertRaises(OSError):
            winutil.sid_from_string("not a sid")

    def test_own_token(self):
        token = wt.HANDLE()
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wt.HANDLE
        self.assertTrue(advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)))
        self.addCleanup(winutil.close_handle, token.value)
        integrity = winutil.token_integrity(token)
        self.assertIn(integrity, ("low", "medium", "high", "system"))
        group = winutil.token_group_state(token)
        self.assertIn(group, ("enabled", "deny_only", "disabled", "absent"))
        self.assertEqual(winutil.token_group_state(token, "S-1-5-32-546") in ("enabled", "absent", "deny_only",
                                                                               "disabled"), True)
        self.assertEqual(winutil.is_elevated(), group == "enabled" and integrity in ("high", "system"))
        how = winutil.elevation_type()
        self.assertIn(how, ("default", "full", "limited"))
        self.assertFalse(how == "limited" and winutil.is_elevated())

    def test_integrity_levels_by_rid(self):
        self.assertEqual(dict((name, rid) for rid, name in winutil.INTEGRITY_LEVELS),
                         {"system": 0x4000, "high": 0x3000, "medium": 0x2000, "low": 0x1000, "untrusted": 0})

    def test_a_filtered_administrator_token_is_not_elevated(self):
        result = run_filtered(self, TOKEN_CHILD)
        self.assertIs(result["is_elevated"], False)
        self.assertEqual(result["summary"]["administrators"], "deny_only")
        # runas /trustlevel filters the groups but leaves the integrity level where it was when UAC is off
        self.assertIn(result["summary"]["integrity"], ("medium", "high"))

    def test_a_filtered_child_whose_folder_belongs_to_administrators(self):
        # Where what an administrator makes belongs to the Administrators group (Windows Server's default owner, the
        # CI runner), OWNER RIGHTS names Administrators and does not let the filtered child (Administrators deny-only)
        # in: only the folder's entry for this user's SID does. Here the folder is given to Administrators after it is
        # made, which also turns its OWNER RIGHTS entry off (inherit-only); either way only that entry lets it in.
        result = run_filtered(self, TOKEN_CHILD, owner=winutil.ADMINISTRATORS_SID)
        self.assertIs(result["is_elevated"], False)
        self.assertEqual(result["summary"]["administrators"], "deny_only")


PRIVATE_CHILD = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from rbench import winutil
made = os.path.join(os.path.dirname(sys.argv[2]), "made-unelevated")
result = {"made": winutil.make_private_folder(made), "user": winutil.current_user_sid(),
          "owner": winutil.folder_owner(made), "dacl": winutil.folder_dacl(made),
          "problems": winutil.private_path_problems(made), "elevated": winutil.is_elevated()}
with open(sys.argv[2] + ".tmp", "w", encoding="utf-8") as handle:
    json.dump(result, handle)
os.replace(sys.argv[2] + ".tmp", sys.argv[2])
"""


class PrivateFolderTest(unittest.TestCase):
    """The private data folders of design 2.5 (SEC-2): made with a protected access list, checked on the way from
    the drive down. Only temporary folders of the test are made or changed."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rb-acl-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.user = winutil.current_user_sid()

    def folder(self, name, sddl=None):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        if sddl:
            winutil.set_folder_dacl(path, sddl % {"user": self.user})
        return path

    def test_the_user_and_the_trusted(self):
        from rbench import pipe
        self.assertEqual(self.user, pipe.user_sid())
        self.assertRegex(self.user, r"^S-1-5-")
        trusted = winutil.trusted_sids()
        for sid in (self.user, "S-1-5-18", "S-1-5-32-544", winutil.TRUSTED_INSTALLER_SID):
            self.assertIn(sid, trusted)
        self.assertNotIn("S-1-5-11", trusted)
        self.assertIn("SYSTEM", winutil.account_name("S-1-5-18"))
        self.assertEqual(winutil.account_name("not a sid"), "not a sid")

    def test_a_private_folder_and_what_is_made_inside(self):
        path = os.path.join(self.root, "parent", "private")
        self.assertTrue(winutil.make_private_folder(path))
        self.assertFalse(winutil.make_private_folder(path))
        self.assertTrue(os.path.isdir(os.path.join(self.root, "parent")))
        self.assertTrue(winutil.folder_dacl(path).startswith("D:P"))
        self.assertEqual(winutil.folder_access(path, winutil.FOLDER_WRITE_RIGHTS), [])
        self.assertIn(winutil.folder_owner(path), winutil.trusted_sids())
        inner = os.path.join(path, "a", "b.dll")
        os.makedirs(os.path.dirname(inner))
        with open(inner, "wb") as handle:
            handle.write(b"MZ")
        for item in (os.path.dirname(inner), inner):
            self.assertEqual(winutil.folder_access(item, winutil.FOLDER_WRITE_RIGHTS), [], item)
        self.assertEqual(winutil.private_path_problems(path), [])
        with self.assertRaises(OSError):
            winutil.make_private_folder(os.path.join(inner, "not-a-folder"))

    def test_who_may_write(self):
        loose = self.folder("loose", "D:(A;OICI;FA;;;SY)(A;OICI;FA;;;%(user)s)(A;OICI;0x1301bf;;;AU)")
        self.assertEqual(winutil.folder_access(loose, winutil.FOLDER_WRITE_RIGHTS), ["S-1-5-11"])
        self.assertEqual(winutil.folder_access(loose, winutil.FOLDER_REPLACE_RIGHTS), ["S-1-5-11"])
        read_only = self.folder("read-only", "D:(A;OICI;FA;;;%(user)s)(A;OICI;0x1200a9;;;BU)(A;;0x4;;;AU)")
        self.assertEqual(winutil.folder_access(read_only, winutil.FOLDER_REPLACE_RIGHTS), [])
        self.assertEqual(winutil.folder_access(read_only, winutil.FOLDER_WRITE_RIGHTS), ["S-1-5-11"])
        inherit_only = self.folder("inherit-only", "D:(A;OICI;FA;;;%(user)s)(A;OICIIO;FA;;;AU)")
        self.assertEqual(winutil.folder_access(inherit_only, winutil.FOLDER_WRITE_RIGHTS), [])
        narrowing = self.folder("narrowing", "D:(A;OICI;FA;;;%(user)s)(A;OICI;FA;;;AC)(A;OICI;FA;;;RC)"
                                             "(A;OICI;FA;;;S-1-15-3-1024-1065365936-1281604716-3511738428-1654721687-"
                                             "432734479-3232135806-4053264122-3456934681)")
        self.assertEqual(winutil.folder_access(narrowing, winutil.FOLDER_WRITE_RIGHTS), [])
        self.assertEqual(winutil.folder_access(loose, winutil.FOLDER_WRITE_RIGHTS,
                                               trusted=winutil.trusted_sids() | {"S-1-5-11"}), [])
        with self.assertRaises(OSError):
            winutil.folder_access(os.path.join(self.root, "missing"), winutil.FOLDER_WRITE_RIGHTS)

    def test_permissions_given_back(self):
        loose = self.folder("loose", "D:(A;OICI;FA;;;SY)(A;OICI;FA;;;%(user)s)(A;OICI;0x1301bf;;;AU)")
        before = winutil.folder_dacl(loose)
        winutil.protect_private_folder(loose)
        self.assertEqual(winutil.folder_access(loose, winutil.FOLDER_WRITE_RIGHTS), [])
        self.assertTrue(winutil.folder_dacl(loose).startswith("D:P"))
        winutil.set_folder_dacl(loose, before)
        self.assertEqual(winutil.folder_dacl(loose), before)
        with self.assertRaises(OSError):
            winutil.set_folder_dacl(loose, "not an access list")

    def test_problems_on_the_way(self):
        shared = self.folder("shared", "D:(A;OICI;FA;;;SY)(A;OICI;FA;;;%(user)s)(A;OICI;0x1301bf;;;AU)")
        below = os.path.join(shared, "x", "library")
        problems = winutil.private_path_problems(below)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("%s lets " % shared, problems[0])
        self.assertIn("delete, rename or change the permissions", problems[0])
        self.assertIn("change what is in it", winutil.private_path_problems(shared)[0])
        self.assertEqual(winutil.private_path_problems(shared, leaf_rights=0), [])
        drive_like = self.folder("drive-like", "D:(A;OICI;FA;;;SY)(A;OICI;FA;;;%(user)s)(A;;0x4;;;AU)"
                                               "(A;OICIIO;0x1301bf;;;AU)")
        self.assertEqual(winutil.private_path_problems(os.path.join(drive_like, "new", "library")), [])

    def test_a_drive_root_cannot_be_renamed_so_its_delete_right_does_not_count(self):
        asked = {}

        def access(path, rights, trusted=None):
            asked[path] = rights
            return ["S-1-5-11"] if rights & 0x10000 else []

        target = os.path.join(self.root, "library")
        with mock.patch.object(winutil, "folder_access", access):
            problems = winutil.private_path_problems(target)
        drive = os.path.splitdrive(target)[0] + "\\"
        self.assertEqual(asked[drive], winutil.FOLDER_REPLACE_RIGHTS & ~0x10000)
        self.assertEqual(asked[self.root], winutil.FOLDER_REPLACE_RIGHTS)
        self.assertFalse(any(problem.startswith(drive + " ") for problem in problems), problems)
        self.assertTrue(any(problem.startswith(self.root + " lets ") for problem in problems))

    def test_owners_links_and_unreadable_folders(self):
        theirs = self.folder("theirs")
        real = winutil.folder_owner
        with mock.patch.object(winutil, "folder_owner",
                               lambda path: "S-1-5-19" if path == theirs else real(path)):
            problems = winutil.private_path_problems(os.path.join(theirs, "library"))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("%s belongs to " % theirs, problems[0])
        with mock.patch.object(winutil, "folder_owner", lambda path: None if path == theirs else real(path)):
            self.assertIn("no owner", winutil.private_path_problems(theirs)[0])

        def unreadable(path):
            if path == theirs:
                raise OSError(5, "Access is denied")
            return real(path)

        with mock.patch.object(winutil, "folder_owner", unreadable):
            self.assertIn("cannot be read", winutil.private_path_problems(theirs)[0])
        import _winapi
        junction = os.path.join(self.root, "junction")
        _winapi.CreateJunction(theirs, junction)
        self.addCleanup(lambda: os.path.lexists(junction) and os.rmdir(junction))
        self.assertTrue(winutil.is_reparse_point(junction))
        self.assertFalse(winutil.is_reparse_point(theirs))
        for path in (junction, os.path.join(junction, "library")):
            self.assertIn("junction or a link", winutil.private_path_problems(path)[0])

    def test_made_by_an_unelevated_process(self):
        result = run_filtered(self, PRIVATE_CHILD)
        self.assertIs(result["elevated"], False)
        self.assertTrue(result["made"])
        self.assertEqual(result["owner"], result["user"])
        self.assertTrue(result["dacl"].startswith("D:P"))
        self.assertEqual(result["problems"], [])


def adapter(vendor, name, luid, software=False, vendor_id=None):
    ids = {"nvidia": "0x10DE", "amd": "0x1002", "intel": "0x8086", "other": "0x1414"}
    return {"vendor": vendor, "vendor_id": vendor_id or ids[vendor], "device_id": "0x0001", "name": name,
            "driver_raw": "31.0.15.1234", "driver": winutil.vendor_driver_version(vendor, "31.0.15.1234"),
            "luid": luid, "software": software, "dedicated_memory_mb": 0 if software else 4096}


class GpuTest(unittest.TestCase):
    def test_driver_versions(self):
        self.assertEqual(winutil.format_driver_version((31 << 48) | (0 << 32) | (15 << 16) | 1234), "31.0.15.1234")
        cases = [("nvidia", "31.0.15.1234", "512.34"), ("nvidia", "30.0.14.9876", "498.76"),
                 ("nvidia", "32.0.16.2007", "620.07"), ("intel", "31.0.101.1234", "101.1234"),
                 ("amd", "31.0.21001.1234", "31.0.21001.1234"), ("other", "10.0.1.2", "10.0.1.2"),
                 ("nvidia", "not.a.version", "not.a.version"), ("nvidia", "1.2.3", "1.2.3")]
        for vendor, raw, expected in cases:
            self.assertEqual(winutil.vendor_driver_version(vendor, raw), expected, (vendor, raw))

    def test_the_card_games_render_on_is_chosen(self):
        integrated = adapter("intel", "Integrated Graphics", "0x00000000_0x0000A001")
        discrete = adapter("nvidia", "Discrete Graphics", "0x00000000_0x0000A002")
        basic = adapter("other", "Basic Render Driver", "0x00000000_0x0000A003", software=True)
        hybrid = [(integrated, True), (discrete, False), (basic, False)]
        self.assertEqual(winutil.choose_gpu(hybrid, discrete["luid"]), (discrete, "high_performance"))
        self.assertEqual(winutil.choose_gpu(hybrid, None), (integrated, "primary_output"))
        self.assertEqual(winutil.choose_gpu(hybrid, basic["luid"]), (integrated, "primary_output"),
                         "a software adapter is never chosen")
        self.assertEqual(winutil.choose_gpu([(basic, False), (discrete, False)], None), (discrete, "first_hardware"))
        self.assertEqual(winutil.choose_gpu([(basic, True)], basic["luid"]), (None, "none"))
        self.assertEqual(winutil.choose_gpu([], None), (None, "none"))

    def test_gpu_info_from_constructed_adapters(self):
        integrated = adapter("intel", "Integrated Graphics", "0x00000000_0x0000A001")
        discrete = adapter("nvidia", "Discrete Graphics", "0x00000000_0x0000A002")
        with mock.patch.object(winutil, "_dxgi_adapters", return_value=([(integrated, True), (discrete, False)],
                                                                        discrete["luid"])):
            info = winutil.gpu_info()
        self.assertEqual({key: info[key] for key in ("vendor", "vendor_id", "name", "driver", "driver_raw", "luid",
                                                      "chosen_by", "display_adapter")},
                         {"vendor": "nvidia", "vendor_id": "0x10DE", "name": "Discrete Graphics", "driver": "512.34",
                          "driver_raw": "31.0.15.1234", "luid": "0x00000000_0x0000A002",
                          "chosen_by": "high_performance", "display_adapter": "Integrated Graphics"})
        self.assertEqual([a["name"] for a in info["adapters"]], ["Integrated Graphics", "Discrete Graphics"])
        with mock.patch.object(winutil, "_dxgi_adapters", side_effect=OSError("no DXGI")):
            info = winutil.gpu_info()
        self.assertEqual((info["vendor"], info["name"], info["driver"]), ("other", None, None))
        self.assertIn("no DXGI", info["error"])
        missing = dict(discrete, driver_raw=None, driver=None)
        with mock.patch.object(winutil, "_dxgi_adapters", return_value=([(missing, True)], None)), \
                mock.patch.object(winutil, "_registry_driver_version", return_value="30.0.14.9876"):
            info = winutil.gpu_info()
        self.assertEqual((info["driver_raw"], info["driver"]), ("30.0.14.9876", "498.76"))

    def test_this_pcs_card_from_dxgi_without_a_vendor_tool(self):
        def refuse(*args, **kwargs):
            raise AssertionError("gpu_info started a program: %r" % (args[:1],))
        with mock.patch.object(subprocess, "Popen", side_effect=refuse), \
                mock.patch.object(subprocess, "run", side_effect=refuse):
            info = winutil.gpu_info()
        if info.get("error"):
            self.skipTest("DXGI lists no hardware adapter here: %s" % info["error"])
        self.assertIn(info["vendor"], ("nvidia", "amd", "intel", "other"))
        self.assertRegex(info["vendor_id"], r"^0x[0-9A-F]{4}$")
        self.assertTrue(info["name"])
        self.assertRegex(info["driver_raw"] or "", r"^\d+\.\d+\.\d+\.\d+$")
        if info["vendor"] == "nvidia":
            self.assertRegex(info["driver"], r"^\d{3}\.\d{2}$")
        self.assertRegex(info["luid"], r"^0x[0-9A-F]{8}_0x[0-9A-F]{8}$")
        self.assertIn(info["chosen_by"], ("high_performance", "primary_output", "first_hardware"))
        self.assertIn(info["luid"], [a["luid"] for a in info["adapters"]])

    def test_engine_utilization(self):
        luid_a, luid_b = "0x00000000_0x0000A001", "0x00000000_0x0000A002"

        def name(pid, luid, engine, kind):
            return "pid_%d_luid_%s_phys_0_eng_%d_engtype_%s" % (pid, luid, engine, kind)
        samples = [(name(10, luid_a, 0, "3D"), 30.0), (name(11, luid_a, 0, "3D"), 25.5),
                   (name(10, luid_a, 1, "Copy"), 70.0), (name(12, luid_b, 0, "3D"), 90.0),
                   (name(12, luid_b, 3, "Video Decode"), 5.0), ("_Total", 12.0), ("garbage", 50.0)]
        self.assertEqual(winutil.engine_utilization(samples, luid_a), 70.0)
        self.assertEqual(winutil.engine_utilization(samples, luid_a.lower()), 70.0)
        self.assertEqual(winutil.engine_utilization(samples, luid_b), 90.0)
        self.assertEqual(winutil.engine_utilization(samples), 90.0)
        self.assertEqual(winutil.engine_utilization([(name(1, luid_a, 0, "3D"), 80.0),
                                                     (name(2, luid_a, 0, "3D"), 45.0)]), 100.0)
        self.assertIsNone(winutil.engine_utilization(samples, "0x00000000_0x0000FFFF"))
        self.assertIsNone(winutil.engine_utilization([]))

    def test_utilization_from_pdh(self):
        load = winutil.gpu_utilization(0.3)
        if load is None:
            self.skipTest("PDH has no GPU Engine counters here")
        self.assertTrue(0.0 <= load <= 100.0)
        sampler = winutil.GpuSampler("0x00000000_0x0000FFFF").begin()
        self.assertIsNone(sampler.end(), "no instance of an adapter that does not exist")
        with mock.patch.object(winutil, "_pdh", side_effect=OSError("pdh.dll is missing")):
            sampler = winutil.GpuSampler().begin()
            self.assertIsNone(sampler.end())
            self.assertIn("pdh.dll is missing", sampler.error)

    def test_machine_state_names_the_vendor(self):
        integrated = adapter("intel", "Integrated Graphics", "0x00000000_0x0000A001")
        with mock.patch.object(winutil, "_dxgi_adapters", return_value=([(integrated, True)], None)):
            state = winutil.machine_state(0.05)
        self.assertEqual((state["gpu"], state["gpu_vendor"], state["gpu_vendor_id"], state["driver"],
                          state["gpu_source"]), ("Integrated Graphics", "intel", "0x8086", "15.1234", "dxgi"))


GUIDS = dict(winutil.POWER_SETTINGS)


def setting_buffer(guid_text, value, length=4, kind_guid=None):
    """A POWERBROADCAST_SETTING as Windows passes it to the callback."""
    raw = uuid.UUID(kind_guid or guid_text).bytes_le + length.to_bytes(4, "little") + value.to_bytes(4, "little")
    return ctypes.create_string_buffer(raw, len(raw))


class StandInPowrprof:
    """Stands in for powrprof.dll: delivers the given values through the registered callback, on the calling
    thread or on a thread of its own after a delay, as Windows does."""

    def __init__(self, values=None, code=0, raises=None, delay_s=None, garbage=False):
        self.values = values or {}
        self.code, self.raises, self.delay_s, self.garbage = code, raises, delay_s, garbage
        self.registered, self.unregistered, self.keep, self.threads = [], [], [], []

    def PowerSettingRegisterNotification(self, guid_ref, flags, params_ref, handle_ref):
        if self.raises is not None:
            raise self.raises
        if self.code:
            return self.code
        assert flags == 2
        text = str(uuid.UUID(bytes_le=bytes(guid_ref._obj)))
        params = params_ref._obj
        handle_ref._obj.value = 1000 + len(self.registered)
        self.registered.append(handle_ref._obj.value)
        if text in self.values:
            buffers = [(0x8013, setting_buffer(text, self.values[text]))]
            if self.garbage:
                # After the real value: were any of these taken, the value would change.
                buffers += [(0x8013, setting_buffer(text, 5, length=0)),                       # no data
                            (0x8013, setting_buffer(text, 6, kind_guid=str(uuid.uuid4()))),  # another setting
                            (0x8012, setting_buffer(text, 7))]                               # another message
            self.keep += [buffer for _, buffer in buffers]

            def deliver():
                if self.delay_s:
                    time.sleep(self.delay_s)
                params.Callback(params.Context, 0x8013, None)
                for kind, buffer in buffers:
                    params.Callback(params.Context, kind, ctypes.addressof(buffer))

            if self.delay_s:
                thread = threading.Thread(target=deliver)
                thread.start()
                self.threads.append(thread)
            else:
                deliver()
        return 0

    def PowerSettingUnregisterNotification(self, handle):
        self.unregistered.append(handle.value)
        return 0


class StandInDisplayConfig:
    """Stands in for user32's display configuration functions. Each display is (technology of the path,
    technology of the target name or None when that call fails, width, height, refresh numerator, denominator,
    friendly name)."""

    def __init__(self, displays, sizes_code=0, query_codes=(0,), query_raises=None):
        self.displays, self.sizes_code, self.query_codes = displays, sizes_code, list(query_codes)
        self.query_raises = query_raises

    def GetDisplayConfigBufferSizes(self, flags, path_count, mode_count):
        assert flags == 2
        if self.sizes_code:
            return self.sizes_code
        path_count._obj.value = mode_count._obj.value = len(self.displays)
        return 0

    def QueryDisplayConfig(self, flags, path_count, paths, mode_count, modes, topology):
        if self.query_raises is not None:
            raise self.query_raises
        code = self.query_codes.pop(0) if len(self.query_codes) > 1 else self.query_codes[0]
        if code:
            return code
        for index, (path_tech, _, width, height, numerator, denominator, _) in enumerate(self.displays):
            paths[index].sourceInfo.modeInfoIdx = index
            paths[index].targetInfo.id = index
            paths[index].targetInfo.outputTechnology = path_tech
            paths[index].targetInfo.refreshRate.Numerator = numerator
            paths[index].targetInfo.refreshRate.Denominator = denominator
            modes[index].infoType = 1
            modes[index].mode.sourceMode.width = width
            modes[index].mode.sourceMode.height = height
        return 0

    def DisplayConfigGetDeviceInfo(self, header_ref):
        header = header_ref._obj
        assert header.type == 2 and header.size == ctypes.sizeof(winutil._TARGET_DEVICE_NAME)
        _, name_tech, _, _, _, _, name = self.displays[header.id]
        if name_tech is None:
            return 31
        target = winutil._TARGET_DEVICE_NAME.from_address(ctypes.addressof(header))
        target.outputTechnology = name_tech
        target.monitorFriendlyDeviceName = name
        return 0


class DisplayStateTest(unittest.TestCase):
    def test_structure_sizes_match_the_windows_headers(self):
        self.assertEqual(ctypes.sizeof(winutil._PATH_INFO), 72)
        self.assertEqual(ctypes.sizeof(winutil._MODE_INFO), 64)
        self.assertEqual(ctypes.sizeof(winutil._DEVICE_INFO_HEADER), 20)
        self.assertEqual(ctypes.sizeof(winutil._TARGET_DEVICE_NAME), 420)
        self.assertEqual(winutil._POWERBROADCAST_SETTING.Data.offset, 20)

    def test_the_real_display_state_has_its_shape(self):
        # This PC's real state, whatever the lid is: only the shape is checked.
        started = time.perf_counter()
        state = winutil.display_state()
        self.assertLess(time.perf_counter() - started, 3.0)
        self.assertEqual(set(state), {"lid", "console_display", "monitor_power", "monitors", "shown", "shown_reason",
                                      "reasons", "source", "utc"})
        self.assertIn(state["lid"], ("open", "closed", None))
        self.assertIn(state["console_display"], ("on", "off", "dimmed", None))
        self.assertIn(state["monitor_power"], ("on", "off", None))
        self.assertIn(state["shown"], (True, False, None))
        self.assertIsInstance(state["shown_reason"], str)
        self.assertEqual(state["source"], "windows")
        for field in ("lid", "console_display", "monitor_power", "monitors"):
            if state[field] is None:
                self.assertIn(field, state["reasons"])
        for monitor in state["monitors"] or []:
            self.assertEqual(set(monitor), {"technology", "internal", "name", "width", "height", "refresh_hz"})
            self.assertIsInstance(monitor["internal"], bool)
        self.assertEqual(winutil._power_listeners, {})

    def test_values_through_the_callback_and_every_handle_unregistered(self):
        values = {GUIDS["lid"]: 0, GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1}
        for options in ({}, {"delay_s": 0.05}, {"garbage": True}):
            api = StandInPowrprof(values, **options)
            displays = StandInDisplayConfig([(0x80000000, 0x80000000, 1920, 1200, 120000, 1000, "")])
            with mock.patch.object(winutil, "_powrprof", return_value=api), \
                    mock.patch.object(winutil, "_displayconfig", return_value=displays):
                started = time.perf_counter()
                state = winutil.display_state(wait_s=2.0)
                took = time.perf_counter() - started
            for thread in api.threads:
                thread.join(5)
            self.assertEqual((state["lid"], state["console_display"], state["monitor_power"]), ("closed", "on", "on"),
                             options)
            self.assertLess(took, 1.0, "it stops waiting once every value is in")
            self.assertIs(state["shown"], False)
            self.assertEqual(state["monitors"], [{"technology": "internal", "internal": True, "name": None,
                                                  "width": 1920, "height": 1200, "refresh_hz": 120.0}])
            self.assertEqual(state["reasons"], {})
            self.assertEqual(sorted(api.unregistered), sorted(api.registered))
            self.assertEqual(len(api.registered), 3)
            self.assertEqual(winutil._power_listeners, {})

    def test_a_desktop_sends_no_lid_value(self):
        api = StandInPowrprof({GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1})
        displays = StandInDisplayConfig([(5, 5, 3840, 2160, 60000, 1001, "Screen")])
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil, "_displayconfig", return_value=displays):
            started = time.perf_counter()
            state = winutil.display_state(wait_s=0.2)
        self.assertLess(time.perf_counter() - started, 1.0)
        self.assertIsNone(state["lid"])
        self.assertIn("a desktop has no lid switch", state["reasons"]["lid"])
        self.assertIs(state["shown"], True)
        self.assertEqual(state["monitors"][0], {"technology": "hdmi", "internal": False, "name": "Screen",
                                                "width": 3840, "height": 2160, "refresh_hz": 59.94})
        self.assertEqual(sorted(api.unregistered), sorted(api.registered))

    def test_failing_power_notifications_never_raise(self):
        displays = StandInDisplayConfig([(0x80000000, 0x80000000, 1920, 1200, 120, 1, "")])
        cases = ((mock.patch.object(winutil, "_powrprof", side_effect=OSError("powrprof.dll is missing")),
                  "not available"),
                 (mock.patch.object(winutil, "_powrprof", return_value=StandInPowrprof(code=87)), "error 87"),
                 (mock.patch.object(winutil, "_powrprof", return_value=StandInPowrprof(
                     raises=ctypes.ArgumentError("bad argument"))), "ArgumentError"),
                 (mock.patch.object(winutil, "_power_settings", side_effect=RuntimeError("broken")),
                  "the power notifications failed: RuntimeError: broken"))
        for patch, words in cases:
            with patch, mock.patch.object(winutil, "_displayconfig", return_value=displays):
                state = winutil.display_state(wait_s=0.2)
            for field in ("lid", "console_display", "monitor_power"):
                self.assertIsNone(state[field], words)
                self.assertIn(words, state["reasons"][field])
            self.assertIsNone(state["shown"], words)
            self.assertEqual(len(state["monitors"]), 1)
            self.assertEqual(winutil._power_listeners, {})

    def test_failing_display_queries_never_raise(self):
        api = StandInPowrprof({GUIDS["lid"]: 0, GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1})
        cases = ((StandInDisplayConfig([], sizes_code=5), "GetDisplayConfigBufferSizes returned error 5"),
                 (StandInDisplayConfig([(5, 5, 1, 1, 60, 1, "")], query_codes=(87,)),
                  "QueryDisplayConfig returned error 87"),
                 (StandInDisplayConfig([(5, 5, 1, 1, 60, 1, "")], query_raises=OSError("gone")), "OSError: gone"))
        for displays, words in cases:
            with mock.patch.object(winutil, "_powrprof", return_value=api), \
                    mock.patch.object(winutil, "_displayconfig", return_value=displays):
                state = winutil.display_state(wait_s=0.2)
            self.assertIsNone(state["monitors"], words)
            self.assertIn(words, state["reasons"]["monitors"])
            self.assertIsNone(state["shown"], "a closed lid with unreadable displays cannot be told")
            self.assertEqual(state["lid"], "closed")
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil, "_displayconfig", side_effect=OSError("user32 broken")):
            self.assertIn("user32 broken", winutil.display_state(wait_s=0.2)["reasons"]["monitors"])
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil.display, "make_state", side_effect=ValueError("bad rules")):
            state = winutil.display_state(wait_s=0.2)
        self.assertIsNone(state["shown"])
        self.assertIn("could not be judged: ValueError: bad rules", state["shown_reason"])

    def test_target_names_and_a_changing_configuration(self):
        api = StandInPowrprof({GUIDS["lid"]: 0, GUIDS["console_display"]: 1, GUIDS["monitor_power"]: 1})
        # The target name call fails for the first display: its technology comes from the path. The first
        # query finds the buffers too small (the configuration changed in between) and is asked again.
        displays = StandInDisplayConfig([(11, None, 1920, 1200, 120, 1, ""), (10, 10, 3840, 2160, 120, 1, "Desk")],
                                        query_codes=(122, 0))
        with mock.patch.object(winutil, "_powrprof", return_value=api), \
                mock.patch.object(winutil, "_displayconfig", return_value=displays):
            state = winutil.display_state(wait_s=0.2)
        self.assertEqual([(m["technology"], m["internal"], m["name"]) for m in state["monitors"]],
                         [("displayport_embedded", True, None), ("displayport_external", False, "Desk")])
        self.assertIs(state["shown"], True)
        self.assertIn("the picture goes to the external display", state["shown_reason"])


if __name__ == "__main__":
    unittest.main()
