# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import ctypes
import ctypes.wintypes as wt
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import core_support
from rbench import elevate, winutil

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The child reports its own token and environment as JSON on stdout.
REPORT = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
from rbench import elevate, winutil
print(json.dumps({"elevated": winutil.is_elevated(), "token": elevate.token_summary(os.getpid()),
                  "env": os.environ.get("RBENCH_TEST_VALUE"), "cwd": os.getcwd()}))
sys.stderr.write("to stderr\n")
"""


def in_job(pid):
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
    handle = kernel32.OpenProcess(0x1000, False, pid)
    result = wt.BOOL()
    try:
        kernel32.IsProcessInJob(handle, None, ctypes.byref(result))
    finally:
        kernel32.CloseHandle(handle)
    return bool(result.value)


class RunElevated(unittest.TestCase):
    def call(self, outcome, owner=None):
        seen = {}

        def shell_execute(info):
            seen.update(verb=info.lpVerb, file=info.lpFile, parameters=info.lpParameters, show=info.nShow,
                        mask=info.fMask, hwnd=info.hwnd, directory=info.lpDirectory)
            if outcome[0]:
                info.hProcess = outcome[2] if len(outcome) > 2 else None
            return outcome[:2]
        with mock.patch.object(elevate, "_shell_execute", side_effect=shell_execute):
            return elevate.run_elevated(os.path.join(tempfile.gettempdir(), "rbench-capture.exe"),
                                        ["--pipe", "a b", "--parent", 12], owner), seen

    def test_declined_prompt_is_elevation_declined(self):
        with self.assertRaises(elevate.ElevationDeclined):
            self.call((False, 1223))
        self.assertTrue(issubclass(elevate.ElevationDeclined, Exception))
        self.assertFalse(issubclass(elevate.ElevationDeclined, OSError), "a No is not a failure of the system")

    def test_other_errors_are_os_errors(self):
        for code in (2, 5, 1155):
            with self.assertRaises(OSError) as raised:
                self.call((False, code))
            self.assertNotIsInstance(raised.exception, elevate.ElevationDeclined)
            self.assertEqual(raised.exception.errno, code)

    def test_the_request_is_hidden_runas_with_the_owner_window(self):
        handle, seen = self.call((True, 0, 1234), owner=0x5678)
        self.assertEqual(handle, 1234)
        self.assertEqual(seen["verb"], "runas")
        self.assertEqual(seen["show"], 0)                       # SW_HIDE
        self.assertTrue(seen["mask"] & 0x40 and seen["mask"] & 0x100)   # NOCLOSEPROCESS, NOASYNC
        self.assertEqual(seen["hwnd"], 0x5678)
        self.assertEqual(seen["parameters"], '--pipe "a b" --parent 12')
        self.assertEqual(os.path.basename(seen["file"]), "rbench-capture.exe")
        self.assertEqual(seen["directory"], os.path.dirname(seen["file"]))
        with self.assertRaises(OSError):
            self.call((True, 0, None))                          # started, but no process handle came back

    def test_a_real_elevated_start_when_already_elevated(self):
        if not winutil.is_elevated():
            self.skipTest("not elevated: a real start would show the administrator prompt")
        interpreter = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.isfile(interpreter):
            self.skipTest("pythonw.exe is missing")
        folder = tempfile.mkdtemp(prefix="rbench-test-elevate-")
        self.addCleanup(shutil.rmtree, folder, True)
        output = os.path.join(folder, "out.json")
        code = ("import json,os,sys; sys.path.insert(0, sys.argv[1]); from rbench import winutil; "
                "json.dump({'elevated': winutil.is_elevated()}, open(sys.argv[2], 'w'))")
        handle = elevate.run_elevated(interpreter, ["-I", "-c", code, REPO, output])
        try:
            self.assertGreater(elevate.process_id(handle), 0)
            self.assertEqual(elevate.wait_handle(handle, 30), 0)
        finally:
            winutil.close_handle(handle)
        with open(output, encoding="utf-8") as stream:
            self.assertEqual(json.load(stream), {"elevated": True})


class OpenProgram(unittest.TestCase):
    """A launcher is started as a double-click does it."""

    EXE = os.path.join(tempfile.gettempdir(), "my alder", "l\u00e4uncher \u00e9.exe")

    def call(self, ok=True, error=0, elevated=False, how="default", owner=None):
        """What ShellExecuteEx or spawn was asked for, one of the two."""
        seen = {}

        def shell_execute(info):
            seen.update(verb=info.lpVerb, file=info.lpFile, parameters=info.lpParameters, show=info.nShow,
                        mask=info.fMask, hwnd=info.hwnd, directory=info.lpDirectory)
            return ok, error

        def spawn(cmd, env, cwd, **options):
            seen.update(cmd=cmd, env=env, cwd=cwd, options=options)
            return mock.Mock()
        with mock.patch.object(elevate, "_shell_execute", shell_execute), mock.patch.object(elevate, "spawn", spawn), \
                mock.patch.object(winutil, "is_elevated", lambda: elevated), \
                mock.patch.object(winutil, "elevation_type", lambda: how), \
                mock.patch.dict(os.environ, {"RBENCH_LAUNCHER": "constructed", "RBENCH_TEST_X": "1", "ALDER_X": "2"}):
            self.assertIsNone(elevate.open_program(self.EXE, owner))
        return seen

    def test_the_request_is_that_of_a_double_click(self):
        self.assertEqual(self.call(owner=0x5678), {
            "verb": None, "file": self.EXE, "parameters": None, "show": 1, "hwnd": 0x5678,
            "directory": os.path.dirname(self.EXE), "mask": 0x100}, "NOASYNC; no process handle, Windows may ask")

    def test_a_no_and_other_errors(self):
        with self.assertRaises(elevate.ElevationDeclined):
            self.call(False, 1223)
        for number in (2, 5, 225):
            with self.assertRaises(OSError) as raised:
                self.call(False, number)
            self.assertEqual(raised.exception.errno, number)

    def test_rbench_as_administrator_does_not_pass_its_rights_on(self):
        seen = self.call(elevated=True, how="full")
        self.assertEqual((seen["cmd"], seen["cwd"]), ([self.EXE], os.path.dirname(self.EXE)))
        self.assertEqual(seen["env"]["ALDER_X"], "2")
        self.assertEqual([name for name in seen["env"] if name.upper().startswith("RBENCH_")], [])
        self.assertEqual(set(seen["options"]), {"stdin", "stdout", "stderr"}, "no job, and the rights of a normal user")
        self.assertEqual(self.call(elevated=True, how="default")["file"], self.EXE, "account control is off")


class Integrity(unittest.TestCase):
    def test_own_process(self):
        level = elevate.integrity_level(os.getpid())
        self.assertIn(level, ("medium", "high", "system"))
        self.assertEqual(level in ("high", "system"), winutil.is_elevated() or level == "system")
        summary = elevate.token_summary(os.getpid())
        self.assertEqual(summary["integrity"], level)
        self.assertIn(summary["administrators"], ("enabled", "deny_only", "disabled", "absent"))

    def test_a_process_that_is_gone(self):
        child = subprocess.Popen([sys.executable, "-I", "-c", "pass"], creationflags=winutil.CREATE_NO_WINDOW)
        child.wait(10)
        pid = child.pid
        del child
        self.assertEqual(elevate.token_summary(4294967292)["integrity"], "unknown")
        self.assertIn(elevate.integrity_level(pid), ("unknown", "medium", "high"))   # the id may be reused


class Spawn(unittest.TestCase):
    def setUp(self):
        # The children's working folder; a child with standard rights may write in it whoever owns it.
        self.folder = core_support.temp_dir_for_this_user("rbench-test-spawn-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.job = winutil.kill_on_close_job()
        self.addCleanup(winutil.close_handle, self.job)

    def run_report(self, rights):
        out_path = os.path.join(self.folder, "%s.out" % rights)
        env = dict(os.environ, RBENCH_TEST_VALUE="value-%s" % rights)
        with open(out_path, "wb") as out:
            process = elevate.spawn([sys.executable, "-I", "-c", REPORT, REPO], env, self.folder, rights=rights,
                                    job=self.job, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                    creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(process.close)
        self.assertTrue(process.in_job)
        self.assertEqual(process.wait(30), 0)
        with open(out_path, encoding="utf-8") as stream:
            lines = stream.read().splitlines()
        self.assertIn("to stderr", lines)
        return json.loads(next(line for line in lines if line.startswith("{"))), process

    def test_standard_rights_from_an_elevated_process(self):
        if not winutil.is_elevated():
            self.skipTest("not elevated: every child already gets standard rights")
        report, process = self.run_report("standard")
        self.assertEqual(report["token"]["integrity"], "medium")
        self.assertEqual(report["token"]["administrators"], "deny_only")
        self.assertIs(report["elevated"], False)
        self.assertEqual(report["env"], "value-standard")
        self.assertEqual(os.path.normcase(report["cwd"]), os.path.normcase(self.folder))

    def test_standard_rights_while_running(self):
        if not winutil.is_elevated():
            self.skipTest("not elevated")
        process = elevate.spawn([sys.executable, "-I", "-c", "import time; time.sleep(30)"], None, self.folder,
                                rights="standard", job=self.job, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(process.close)
        try:
            self.assertEqual(elevate.integrity_level(process.pid), "medium")
            self.assertEqual(elevate.token_summary(process.pid)["administrators"], "deny_only")
            self.assertEqual(process.token_integrity, "medium")
            self.assertTrue(in_job(process.pid))
        finally:
            process.kill()
        self.assertIsNotNone(process.wait(10))

    def test_inherited_rights(self):
        report, _ = self.run_report("inherit")
        self.assertEqual(report["elevated"], winutil.is_elevated())
        self.assertEqual(report["token"]["integrity"], elevate.integrity_level(os.getpid()))
        self.assertEqual(report["env"], "value-inherit")

    def test_popen_like_behaviour(self):
        process = elevate.spawn([sys.executable, "-I", "-c", "import time; time.sleep(30)"], None, self.folder,
                                job=self.job, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(process.close)
        self.assertIsNone(process.poll())
        self.assertIsNone(process.returncode)
        self.assertTrue(winutil.pid_alive(process.pid))
        with self.assertRaises(subprocess.TimeoutExpired):
            process.wait(0.2)
        self.assertTrue(process._handle)
        process.terminate()
        self.assertEqual(process.wait(10), 1)
        self.assertEqual(process.poll(), 1)
        process.kill()                                         # a second end does nothing
        quick = elevate.spawn(subprocess.list2cmdline([sys.executable, "-I", "-c", "raise SystemExit(7)"]), None,
                              None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=winutil.CREATE_NO_WINDOW)
        with quick:
            self.assertEqual(quick.wait(30), 7)
            self.assertFalse(quick.in_job)

    def test_closing_the_job_ends_the_child(self):
        job = winutil.kill_on_close_job()
        process = elevate.spawn([sys.executable, "-I", "-c", "import time; time.sleep(30)"], None, self.folder,
                                job=job, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(process.close)
        self.assertTrue(process.in_job)
        winutil.close_handle(job)
        self.assertIsNotNone(process.wait(10))

    def test_a_standard_rights_child_writes_in_its_folder_whoever_owns_it(self):
        # Where what an administrator makes belongs to the Administrators group (Windows Server's default owner, the
        # CI runner), the child (Administrators deny-only) is let into self.folder only by its entry for this user's
        # SID. Without it, test_a_child_that_cannot_join_the_job_never_runs could not see a child that ran. (Here the
        # owner is changed after the folder is made, which also turns its OWNER RIGHTS entry off; the child is let in
        # only by the same entry.)
        if not winutil.is_elevated():
            self.skipTest("not elevated: the owner cannot be set to Administrators")
        core_support.icacls(self.folder, "/setowner", "*" + winutil.ADMINISTRATORS_SID, "/Q")
        self.assertEqual(winutil.folder_owner(self.folder), winutil.ADMINISTRATORS_SID)
        marker = os.path.join(self.folder, "ran.txt")
        errors = os.path.join(self.folder, "child.err")
        with open(errors, "wb") as error_file:
            process = elevate.spawn([sys.executable, "-I", "-c", "open(%r, 'w').write('ran')" % marker], None,
                                    self.folder, rights="standard", job=self.job, stdin=subprocess.DEVNULL,
                                    stdout=error_file, stderr=subprocess.STDOUT,
                                    creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(process.close)
        code = process.wait(30)
        with open(errors, encoding="utf-8", errors="replace") as handle:
            self.assertEqual(code, 0, handle.read())
        with open(marker, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "ran")

    def test_a_child_that_cannot_join_the_job_never_runs(self):
        marker = os.path.join(self.folder, "ran.txt")
        code = "open(%r, 'w').write('ran')" % marker
        with self.assertRaises(OSError):
            elevate.spawn([sys.executable, "-I", "-c", code], None, self.folder, job=0xBAD0, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        time.sleep(0.5)
        self.assertFalse(os.path.exists(marker))

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            elevate.spawn([sys.executable, "-c", "pass"], None, None, rights="admin")
        with self.assertRaises(ValueError):
            elevate.spawn([sys.executable, "-c", "pass"], None, None, stdout=subprocess.PIPE)
        with self.assertRaises(OSError):
            elevate.spawn([os.path.join(self.folder, "missing.exe")], None, None, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
