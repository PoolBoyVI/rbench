# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import ctypes
import hashlib
import unittest.mock
import shutil
import subprocess
import tempfile
import time
import unittest

from rbench import etw, frames, presentmon
import fake_presentmon

NO_SUCH_PROCESS = "rbench-no-such-process.exe"
RECORD_KEYS = {"tool", "exe", "sha256", "session", "csv", "capture_exit", "stop_exit", "events_lost", "buffers_lost",
               "realtime_buffers_lost", "stderr", "csv_exists"}


PRESENTMON_ENV = "RBENCH_TEST_PRESENTMON"


def configured_presentmon():
    """(exe, pinned sha256) of the real PresentMon named by RBENCH_TEST_PRESENTMON (opt-in: these tests start
    it), or None. A clean-machine run removes the variable, so they skip there."""
    exe = os.environ.get(PRESENTMON_ENV)
    if not exe or not os.path.isfile(exe):
        return None
    return exe, presentmon.PINNED_SHA256


class TempDir(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rbench-pm-")
        self.addCleanup(shutil.rmtree, self.dir, True)


class Helpers(TempDir):
    def test_decode_console(self):
        self.assertEqual(presentmon.decode_console(b"\xff\xfe" + "Started recording.\r\n".encode("utf-16-le")),
                         "Started recording.\r\n")
        self.assertEqual(presentmon.decode_console(b"\xff\xfe"), "")
        self.assertEqual(presentmon.decode_console(b"\xef\xbb\xbfabc"), "abc")
        self.assertEqual(presentmon.decode_console(b"plain"), "plain")
        self.assertEqual(presentmon.decode_console(b""), "")

    def test_file_sha256(self):
        path = os.path.join(self.dir, "abc.bin")
        with open(path, "wb") as handle:
            handle.write(b"abc")
        self.assertEqual(presentmon.file_sha256(path),
                         "BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD")

    def test_counter(self):
        first = presentmon.qpc()
        time.sleep(0.01)
        self.assertGreater(presentmon.qpc() - first, 0)
        self.assertGreater(presentmon.qpc_hz(), 1000)
        self.assertEqual(presentmon.qpc_hz(), frames.local_qpc_hz())

    def test_processes_with_image(self):
        self.assertIn(os.getpid(), presentmon.processes_with_image(sys.executable))
        self.assertEqual(presentmon.processes_with_image(os.path.join(self.dir, "python.exe")), [])
        self.assertEqual(presentmon.processes_with_image(os.path.join(self.dir, "no-such-program.exe")), [])

    def test_header_is_the_one_the_reader_requires(self):
        self.assertEqual(presentmon.CSV_HEADER.split(","), frames.V1_HEADER)

    def test_unsigned_file_has_no_valid_signature(self):
        path = os.path.join(self.dir, "plain.exe")
        with open(path, "wb") as handle:
            handle.write(b"MZ this is not a signed program")
        self.assertNotEqual(presentmon.authenticode_status(path), 0)


class Refusals(TempDir):
    """start() must refuse before anything is started."""

    def test_process_name_must_be_a_plain_file_name(self):
        for name in ("", None, "alder.exe --process_id 1", "a b.exe", "..\\alder.exe", "C:\\x\\alder.exe"):
            capture = presentmon.Capture(os.path.join(self.dir, "pm.exe"), "00", self.dir, name)
            with self.assertRaises(presentmon.CaptureError):
                capture.start()

    def test_stop_and_abort_without_start(self):
        capture = presentmon.Capture(os.path.join(self.dir, "pm.exe"), "00", self.dir, NO_SUCH_PROCESS)
        with self.assertRaises(presentmon.CaptureError):
            capture.stop()
        capture.abort()     # never raises, also with no PresentMon at that path

    def test_wrong_file_is_refused_by_hash_then_by_signature(self):
        if not presentmon.is_elevated():
            self.skipTest("not elevated")
        fake_exe = os.path.join(self.dir, "pm.exe")
        with open(fake_exe, "wb") as handle:
            handle.write(b"MZ not PresentMon")
        missing = presentmon.Capture(os.path.join(self.dir, "absent.exe"), "00", self.dir, NO_SUCH_PROCESS)
        with self.assertRaisesRegex(presentmon.CaptureError, "is not at"):
            missing.start()
        wrong_hash = presentmon.Capture(fake_exe, "00" * 32, self.dir, NO_SUCH_PROCESS)
        with self.assertRaisesRegex(presentmon.CaptureError, "SHA-256"):
            wrong_hash.start()
        unsigned = presentmon.Capture(fake_exe, hashlib.sha256(b"MZ not PresentMon").hexdigest(), self.dir, NO_SUCH_PROCESS)
        with self.assertRaisesRegex(presentmon.CaptureError, "Authenticode"):
            unsigned.start()
        self.assertEqual(os.listdir(self.dir), ["pm.exe"])


class RealCapture(TempDir):
    """PresentMon itself, for a process name that does not exist: no game, no window, a few seconds of a trace session."""

    def setUp(self):
        super().setUp()
        found = configured_presentmon()
        if found is None:
            self.skipTest("set %s to PresentMon %s to run these tests (they start it)"
                          % (PRESENTMON_ENV, presentmon.VERSION))
        if not presentmon.is_elevated():
            self.skipTest("PresentMon needs an elevated shell")
        if " " in self.dir or not self.dir.isascii():
            self.skipTest("the temporary folder has a space or a non-ASCII character in its path")
        self.exe, self.sha256 = found
        state = presentmon.leftovers(self.exe)
        if state["session"] or state["process_ids"]:
            self.skipTest("a capture of this tool seems to be live (%r); not touching it" % (state,))

    def capture(self, name):
        made = presentmon.Capture(self.exe, self.sha256, os.path.join(self.dir, name), NO_SUCH_PROCESS)
        self.addCleanup(made.abort)
        return made

    def assert_nothing_left(self):
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline and presentmon.processes_with_image(self.exe):
            time.sleep(0.05)
        self.assertEqual(presentmon.leftovers(self.exe), {"session": False, "process_ids": []})

    def test_start_and_stop(self):
        capture = self.capture("run")
        capture.set_process_id(1234)
        before = presentmon.qpc()
        self.assertIsNone(capture.bytes_so_far())
        capture.start()
        self.assertEqual(capture.bytes_so_far(), 0)         # nothing presents, so there is no file yet
        state = presentmon.leftovers(self.exe)
        self.assertTrue(state["session"])
        self.assertEqual(len(state["process_ids"]), 1)
        self.assertTrue(etw.query_session(presentmon.SESSION_NAME)["exists"])
        self.assertGreaterEqual(capture.qpc_started, before)
        time.sleep(1.0)
        record = capture.stop()
        self.assert_nothing_left()
        self.assertTrue(RECORD_KEYS <= set(record))
        self.assertEqual(record["tool"], "PresentMon 2.6.1")
        self.assertEqual(os.path.normcase(record["exe"]), os.path.normcase(os.path.abspath(self.exe)))
        self.assertEqual(record["sha256"], self.sha256.upper())
        self.assertEqual(record["session"], presentmon.SESSION_NAME)
        self.assertEqual(record["backend"], "direct")
        self.assertEqual(record["csv"], "presentmon-frames.csv")
        self.assertEqual((record["capture_exit"], record["stop_exit"]), (0, 0))
        self.assertEqual((record["events_lost"], record["buffers_lost"], record["realtime_buffers_lost"]), (0, 0, 0))
        self.assertEqual(record["stderr"], "")
        self.assertEqual(record["stdout"], "Started recording.")
        self.assertEqual(record["runner_process_id"], 1234)
        self.assertFalse(record["killed"] or record["aborted"] or record["fake"])
        self.assertGreater(record["qpc_stop_requested"], record["qpc_started"])
        # Live flight: the capture lost nearly every event. It now runs above normal priority, and the record
        # says how much processor time it got, so a starved capture can be told from a flooded one.
        self.assertEqual(record["capture_priority"], "high")
        self.assertIsInstance(record["capture_cpu_s"], float)
        self.assertIn("runner_priority", record)
        self.assertIn(record["capture_full_speed"], (True, False))
        # Nothing named like that presents, so there is no file, and the record says so instead of passing as good.
        self.assertFalse(record["csv_exists"])
        self.assertFalse(os.path.exists(capture.csv_path))
        self.assertFalse(record["ok"])
        self.assertEqual(len(record["problems"]), 1)
        self.assertIn("no capture file", record["problems"][0])
        self.assertEqual(sorted(os.listdir(capture.run_dir)), ["presentmon-frames.stderr.txt", "presentmon-frames.stdout.txt"])
        self.assertEqual(capture.stop(), record)
        self.assertEqual(capture.record, record)
        with self.assertRaises(presentmon.CaptureError):
            capture.start()
        sys.stderr.write("[real capture: %r] " % ({key: record[key] for key in sorted(RECORD_KEYS)},))

    def test_abort_after_start(self):
        capture = self.capture("run")
        self.assertIsNone(capture.record)
        capture.start()
        self.assertIsNone(capture.record)
        self.assertTrue(etw.session_exists(presentmon.SESSION_NAME))
        capture.abort()
        self.assert_nothing_left()
        capture.abort()
        record = capture.stop()
        self.assertEqual(capture.record, record)
        self.assertTrue(record["aborted"])
        self.assertEqual((record["capture_exit"], record["stop_exit"]), (0, 0))

    def test_start_over_an_orphaned_session(self):
        # A killed PresentMon leaves its trace session running; the next start must clear it.
        first = self.capture("first")
        first.start()
        first._process.kill()
        first._process.wait(10)
        self.assertEqual(presentmon.processes_with_image(self.exe), [])
        self.assertTrue(etw.session_exists(presentmon.SESSION_NAME), "the orphaned session is the premise of this test")
        second = self.capture("second")
        second.start()
        self.assertEqual(len(presentmon.processes_with_image(self.exe)), 1)
        record = second.stop()
        self.assertEqual((record["capture_exit"], record["stop_exit"], record["stderr"]), (0, 0, ""))
        self.assert_nothing_left()
        leftover = first.stop()
        self.assertFalse(leftover["ok"])

    def test_start_while_an_earlier_presentmon_still_runs(self):
        # A harness that died leaves PresentMon and its session alive; the next start stops both, in the safe order.
        first = self.capture("first")
        first.start()
        first_pid = first._process.pid
        second = self.capture("second")
        second.start()
        self.assertEqual(first._process.poll(), 0, "the earlier instance must have ended by itself, cleanly")
        pids = presentmon.processes_with_image(self.exe)
        self.assertEqual(len(pids), 1)
        self.assertNotIn(first_pid, pids)
        record = second.stop()
        self.assertEqual((record["capture_exit"], record["stop_exit"], record["stderr"]), (0, 0, ""))
        self.assert_nothing_left()
        # The first capture lost its session without knowing: its record must show that, not zeros.
        lost = first.stop()
        self.assertEqual(lost["stop_exit"], 7)
        self.assertIsNone(lost["events_lost"])
        self.assertIsNone(lost["buffers_lost"])
        self.assertFalse(lost["ok"])

    def test_existing_capture_file_is_never_written_over(self):
        capture = self.capture("run")
        os.makedirs(capture.run_dir)
        with open(capture.csv_path, "wb") as handle:
            handle.write(b"earlier capture")
        with self.assertRaisesRegex(presentmon.CaptureError, "already exists"):
            capture.start()
        self.assert_nothing_left()
        with open(capture.csv_path, "rb") as handle:
            self.assertEqual(handle.read(), b"earlier capture")

    def test_folder_with_a_space_is_refused(self):
        capture = presentmon.Capture(self.exe, self.sha256, os.path.join(self.dir, "run 1"), NO_SUCH_PROCESS)
        with self.assertRaisesRegex(presentmon.CaptureError, "spaces"):
            capture.start()
        self.assert_nothing_left()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "run 1")))

    def test_abort_without_a_start_removes_a_stray_session(self):
        # What `bench.py stop` relies on after a crash: a fresh object can clear the session by name.
        first = self.capture("first")
        first.start()
        first._process.kill()
        first._process.wait(10)
        self.assertTrue(etw.session_exists(presentmon.SESSION_NAME))
        presentmon.Capture(self.exe, self.sha256, os.path.join(self.dir, "other"), NO_SUCH_PROCESS).abort()
        self.assert_nothing_left()

    def test_real_executable_is_signed(self):
        self.assertEqual(presentmon.authenticode_status(self.exe), 0)
        self.assertEqual(presentmon.file_sha256(self.exe), self.sha256.upper())


class FrameFileSize(TempDir):
    @unittest.skipUnless(os.name == "nt", "Windows' file sharing")
    def test_the_size_of_a_file_its_writer_keeps_for_itself(self):
        """The look at the frame file while it is written: also when the writer shares it with nobody."""
        capture = presentmon.Capture.__new__(presentmon.Capture)
        capture._process, capture._record = object(), None
        capture.csv_path = os.path.join(self.dir, "frames.csv")
        self.assertEqual(capture.bytes_so_far(), 0)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel32.CreateFileW(capture.csv_path, 0x40000000, 0, None, 2, 0x80, None))
        self.assertNotEqual(handle.value, ctypes.c_void_p(-1).value)
        try:
            with self.assertRaises(OSError):
                open(capture.csv_path, "rb").close()
            for total in (4096, 8192, 12288):
                done = ctypes.c_uint32()
                self.assertTrue(kernel32.WriteFile(handle, b"x" * 4096, 4096, ctypes.byref(done), None))
                self.assertEqual(capture.bytes_so_far(), total)
        finally:
            kernel32.CloseHandle(handle)
        capture._record = {}
        self.assertIsNone(capture.bytes_so_far())


class Pins(unittest.TestCase):
    def test_the_pinned_tool(self):
        self.assertEqual(presentmon.VERSION, "2.6.1")
        self.assertEqual(presentmon.TOOL, "PresentMon 2.6.1")
        self.assertEqual(presentmon.EXE_NAME, "PresentMon-2.6.1-x64.exe")
        self.assertRegex(presentmon.PINNED_SHA256, r"^[0-9A-F]{64}$")
        self.assertEqual(presentmon.PINNED_SIGNER, "Intel Corporation")
        # the public name: not the session of earlier private builds, so the two never stop each other
        self.assertEqual(presentmon.SESSION_NAME, "rbench_pm_frames")

    def test_the_real_tool_is_the_pinned_one(self):
        found = configured_presentmon()
        if found is None:
            self.skipTest("set %s to PresentMon %s to check it" % (PRESENTMON_ENV, presentmon.VERSION))
        described = presentmon.Tool(found[0]).describe()          # hash and signature only, nothing is started
        self.assertEqual(described, {"version": "2.6.1", "sha256_ok": True, "signature": "valid", "detail": ""})


class ToolCheck(TempDir):
    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_verify_refuses_by_presence_hash_and_signature(self):
        with self.assertRaisesRegex(presentmon.CaptureError, "is not at"):
            presentmon.Tool(os.path.join(self.dir, "absent.exe")).verify()
        path = self.write("pm.exe", b"MZ not PresentMon")
        with self.assertRaisesRegex(presentmon.CaptureError, "not the pinned PresentMon"):
            presentmon.Tool(path).verify()
        tool = presentmon.Tool(path, hashlib.sha256(b"MZ not PresentMon").hexdigest())
        with self.assertRaisesRegex(presentmon.CaptureError, "Authenticode"):
            tool.verify()
        self.assertIsNone(tool._held, "nothing stays open after a refusal")

    def test_describe_never_raises(self):
        self.assertEqual(presentmon.Tool(os.path.join(self.dir, "absent.exe")).describe()["signature"], "missing")
        path = self.write("pm.exe", b"MZ not PresentMon")
        described = presentmon.Tool(path).describe()
        self.assertEqual((described["sha256_ok"], described["signature"]), (False, "not checked"))
        described = presentmon.Tool(path, hashlib.sha256(b"MZ not PresentMon").hexdigest()).describe()
        self.assertEqual((described["sha256_ok"], described["signature"]), (True, "invalid"))

    def test_the_checked_file_is_held_until_released(self):
        data = b"MZ held file"
        path = self.write("pm.exe", data)
        tool = presentmon.Tool(path, hashlib.sha256(data).hexdigest())
        with unittest.mock.patch.object(presentmon, "authenticode_status", return_value=0):
            self.assertEqual(tool.verify(), {"sha256": hashlib.sha256(data).hexdigest().upper(), "signature": "valid"})
        try:
            with self.assertRaises(PermissionError):
                open(path, "r+b").close()
            with self.assertRaises(PermissionError):
                os.replace(path, path + ".moved")
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), data)         # reading stays possible (PresentMon starts from it)
        finally:
            tool.release()
        with open(path, "r+b") as handle:
            handle.write(b"MZ")
        tool.release()


class StandIn(TempDir):
    """presentmon.Capture with the PresentMon stand-in (tests/fake_presentmon.py): the start, stop and clean-up
    order of the real one, without elevation."""

    def setUp(self):
        super().setUp()
        self.tool = fake_presentmon.FakeTool(os.path.join(self.dir, "state"), target_pid=os.getpid())

    def capture(self, name, tool=None):
        made = presentmon.Capture(None, None, os.path.join(self.dir, name), "python.exe", tool=tool or self.tool)
        self.addCleanup(made.abort)
        return made

    def test_start_and_stop(self):
        made = self.capture("run")
        made.set_process_id(os.getpid())
        made.start()
        self.assertTrue(self.tool.session_exists(presentmon.SESSION_NAME))
        self.assertEqual(len(self.tool.running()), 1)
        self.assertEqual(self.tool.verified, 1)
        time.sleep(0.5)
        record = made.stop()
        self.assertTrue(RECORD_KEYS <= set(record))
        self.assertEqual((record["backend"], record["session"], record["signature"]),
                         ("direct", presentmon.SESSION_NAME, "valid"))
        self.assertEqual((record["capture_exit"], record["stop_exit"], record["ok"]), (0, 0, True))
        self.assertEqual(record["stdout"], "Started recording.")
        self.assertEqual((self.tool.running(), self.tool.session_exists(presentmon.SESSION_NAME)), ([], False))
        data = frames.read_presentmon_csv(made.csv_path, os.getpid(), presentmon.qpc_hz())
        self.assertEqual(data["health"]["problems"], [])

    def test_lost_events_and_messages_are_recorded(self):
        made = self.capture("run", fake_presentmon.FakeTool(os.path.join(self.dir, "state2"), os.getpid(),
                                                            modes="lose-events,stderr"))
        made.start()
        time.sleep(0.3)
        record = made.stop()
        self.assertFalse(record["ok"])
        self.assertEqual(record["events_lost"], 3)
        self.assertIn("a stand-in message on stderr", record["stderr"])

    def test_start_over_an_orphaned_session(self):
        first = self.capture("first")
        first.start()
        first._process.kill()
        first._process.wait(10)
        self.assertTrue(self.tool.session_exists(presentmon.SESSION_NAME))
        second = self.capture("second")
        second.start()
        record = second.stop()
        self.assertEqual((record["capture_exit"], record["stop_exit"], record["stderr"]), (0, 0, ""))
        self.assertEqual(self.tool.running(), [])
        self.assertFalse(first.stop()["ok"])

    def test_start_while_an_earlier_instance_still_runs(self):
        first = self.capture("first")
        first.start()
        second = self.capture("second")
        second.start()
        self.assertEqual(first._process.poll(), 0, "the earlier instance ended by its own stop, not killed")
        self.assertEqual(len(self.tool.running()), 1)
        second.stop()
        lost = first.stop()
        self.assertEqual(lost["stop_exit"], 7)
        self.assertFalse(lost["ok"])

    def test_an_instance_that_ignores_its_stop_is_not_ours_to_end(self):
        stubborn = fake_presentmon.FakeTool(self.tool.state_dir, os.getpid(), modes="ignore-stop")
        first = self.capture("first", stubborn)
        first.start()
        self.addCleanup(lambda: first._process and first._process.poll() is None and first._process.kill())
        second = self.capture("second")
        old = presentmon.LEFTOVER_WAIT_S
        presentmon.LEFTOVER_WAIT_S = 0.5
        try:
            with self.assertRaisesRegex(presentmon.CaptureError, "not ours to end"):
                second.start()
        finally:
            presentmon.LEFTOVER_WAIT_S = old
        self.assertIsNone(first._process.poll(), "never killed by the second capture")

    def test_a_presentmon_that_exits_at_once(self):
        made = self.capture("run", fake_presentmon.FakeTool(os.path.join(self.dir, "state3"), os.getpid(),
                                                            modes="exit-at-once"))
        with self.assertRaisesRegex(presentmon.CaptureError, "exit code 6"):
            made.start()

    def test_leftovers_are_removed_in_order(self):
        fake_presentmon.write_json(fake_presentmon.session_file(self.tool.state_dir, presentmon.SESSION_NAME),
                                   {"owner": 1})
        found = presentmon.remove_leftovers(self.tool, presentmon.SESSION_NAME)
        self.assertEqual(found, {"processes": 0, "session": True, "stop_exit": 0})
        self.assertEqual(presentmon.remove_leftovers(self.tool, presentmon.SESSION_NAME),
                         {"processes": 0, "session": False, "stop_exit": 7})


class Fake(TempDir):
    def test_file_is_in_presentmons_format_and_covers_start_to_stop(self):
        capture = presentmon.FakeCapture("unused.exe", "unused", os.path.join(self.dir, "run"), "alder.exe")
        capture.set_process_id(4321)
        capture.start()
        time.sleep(0.5)
        record = capture.stop()
        self.assertTrue(RECORD_KEYS <= set(record))
        self.assertTrue(record["fake"] and record["ok"] and record["csv_exists"])
        self.assertEqual((record["capture_exit"], record["stop_exit"], record["events_lost"], record["stderr"]), (0, 0, 0, ""))
        self.assertEqual(record["csv"], "presentmon-frames.csv")
        self.assertIn("not a measurement", record["tool"])
        with open(capture.csv_path, "rb") as handle:
            raw = handle.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf" + presentmon.CSV_HEADER.encode("ascii") + b"\r\n"))
        self.assertTrue(raw.endswith(b"\r\n"))
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        data = frames.read_presentmon_csv(capture.csv_path, 4321, presentmon.qpc_hz())
        health = data["health"]
        self.assertEqual(health["problems"], [])
        self.assertTrue(health["usable"] and health["ms_between_presents_consistent"] and health["qpc_monotonic"])
        self.assertEqual(health["applications"], ["alder.exe"])
        self.assertEqual(health["rows"], record["rows"])
        elapsed = (record["qpc_stop_requested"] - record["qpc_started"]) / presentmon.qpc_hz()
        self.assertGreater(health["rows"], 0.6 * 30 * elapsed)
        self.assertLess(health["rows"], 1.4 * 30 * elapsed + 2)
        self.assertGreater(data["qpc"][0], record["qpc_started"])
        self.assertLessEqual(data["qpc"][-1], record["qpc_stop_requested"])
        self.assertEqual(capture.stop(), record)

    def test_about_thirty_presents_a_second_with_a_few_long_frames(self):
        capture = presentmon.FakeCapture("", "", self.dir, "alder.exe")
        capture.set_process_id(7)
        hz = 10_000_000
        rows = capture._write(1_000_000_000, 1_000_000_000 + 60 * hz, hz)
        data = frames.read_presentmon_csv(capture.csv_path, 7, hz)
        self.assertEqual(len(data["qpc"]), rows)
        self.assertGreater(rows, 60 * 27)
        self.assertLess(rows, 60 * 31)
        times = [(b - a) * 1000.0 / hz for a, b in zip(data["qpc"], data["qpc"][1:])]
        self.assertGreater(min(times), 30.0)
        self.assertEqual(sum(1 for value in times if value > 60.0), (rows - 1) // 97)
        with open(capture.csv_path, "rb") as handle:
            first = handle.read()
        capture._write(1_000_000_000, 1_000_000_000 + 60 * hz, hz)
        with open(capture.csv_path, "rb") as handle:
            self.assertEqual(handle.read(), first)      # the same stamps give the same file

    def test_abort_keeps_what_was_captured(self):
        capture = presentmon.FakeCapture("", "", self.dir, "alder.exe")
        capture.abort()                                  # before a start: nothing happens
        self.assertFalse(os.path.exists(capture.csv_path))
        capture.start()
        time.sleep(0.2)
        capture.abort()
        self.assertTrue(os.path.isfile(capture.csv_path))
        self.assertTrue(capture.stop()["aborted"])

    def test_misuse(self):
        capture = presentmon.FakeCapture("", "", self.dir, "alder.exe")
        with self.assertRaises(presentmon.CaptureError):
            capture.stop()
        capture.start()
        with self.assertRaises(presentmon.CaptureError):
            capture.start()
        capture.stop()
        again = presentmon.FakeCapture("", "", self.dir, "alder.exe")
        with self.assertRaisesRegex(presentmon.CaptureError, "already exists"):
            again.start()


class Growing(TempDir):
    """presentmon.GrowingFakeCapture: the fake capture whose file grows as the capture runs (RBENCH_FAKE_GROW)."""

    def plain(self, record, process_id):
        """The file FakeCapture writes for the marks of a record."""
        capture = presentmon.FakeCapture("", "", os.path.join(self.dir, "plain"), "alder.exe")
        os.makedirs(capture.run_dir)
        capture.set_process_id(process_id)
        rows = capture._write(record["qpc_started"], record["qpc_stop_requested"], presentmon.qpc_hz())
        with open(capture.csv_path, "rb") as handle:
            return rows, handle.read()

    def test_the_same_marks_give_the_plain_captures_file(self):
        """Counted, not timed: the counter is the test's own and the test writes the blocks itself."""
        hz, first = 10_000_000, 1_000_000_000
        now = [first]

        class Quiet(presentmon.GrowingFakeCapture):
            def _work(self):
                pass

        with unittest.mock.patch.object(presentmon, "qpc", lambda: now[0]), \
                unittest.mock.patch.object(presentmon, "qpc_hz", lambda: hz):
            capture = Quiet("", "", os.path.join(self.dir, "run"), "alder.exe")
            self.assertIsNone(capture.bytes_so_far(), "nothing is recorded yet")
            capture.start()
            now[0] = first + 2 * hz
            capture._tick()
            self.assertEqual((capture.bytes_so_far(), os.path.exists(capture.csv_path)), (0, False),
                             "no row before the runner is known, and no file before the first row")
            capture.set_process_id(4321)
            sizes = []
            for tenth in range(21, 600):
                now[0] = first + tenth * hz // 10
                capture._tick()
                sizes.append(capture.bytes_so_far())
            with open(capture.csv_path, "rb") as handle:
                so_far = handle.read()
            now[0] = first + 60 * hz
            record = capture.stop()
            self.assertIsNone(capture.bytes_so_far())
            rows, wanted = self.plain(record, 4321)
        with open(capture.csv_path, "rb") as handle:
            written = handle.read()
        self.assertEqual((record["qpc_started"], record["qpc_stop_requested"]), (first, first + 60 * hz))
        self.assertEqual((written == wanted, record["rows"]), (True, rows), "byte for byte the plain capture's file")
        self.assertGreater(rows, 60 * 27)
        self.assertEqual(sizes, sorted(sizes), "the file only grows")
        self.assertEqual({size % Quiet.BLOCK_BYTES for size in sizes}, {0}, "in whole blocks, as a C stream writes")
        self.assertGreater(len(set(sizes)), 50)
        self.assertEqual((len(so_far), written.startswith(so_far)), (sizes[-1], True))
        self.assertFalse(so_far.endswith(b"\n"), "the file's end stands inside a row")
        self.assertTrue(record["fake"] and record["ok"] and RECORD_KEYS <= set(record))

    def test_the_file_grows_while_the_capture_runs(self):
        capture = presentmon.GrowingFakeCapture("", "", os.path.join(self.dir, "run"), "alder.exe")
        self.addCleanup(capture.abort)
        capture.set_process_id(4321)
        capture.start()
        deadline = time.monotonic() + 60.0
        while (capture.bytes_so_far() or 0) < 2 * capture.BLOCK_BYTES and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertGreaterEqual(capture.bytes_so_far(), 2 * capture.BLOCK_BYTES, "the file grew while it was recorded")
        with open(capture.csv_path, "rb") as handle:        # another reader is let in while it is written
            self.assertTrue(handle.read(400).startswith(b"\xef\xbb\xbf" + presentmon.CSV_HEADER.encode("ascii")))
        record = capture.stop()
        self.assertEqual(capture.stop(), record)
        self.assertIsNone(capture.bytes_so_far())
        rows, wanted = self.plain(record, 4321)
        with open(capture.csv_path, "rb") as handle:
            self.assertEqual((handle.read() == wanted, record["rows"]), (True, rows))
        data = frames.read_presentmon_csv(capture.csv_path, 4321, presentmon.qpc_hz())
        self.assertEqual((data["health"]["problems"], data["health"]["rows"]), ([], rows))
        self.assertLessEqual(data["qpc"][-1], record["qpc_stop_requested"])

    def test_abort_and_misuse(self):
        capture = presentmon.GrowingFakeCapture("", "", self.dir, "alder.exe")
        capture.abort()                                  # before a start: nothing happens
        with self.assertRaises(presentmon.CaptureError):
            capture.stop()
        self.assertFalse(os.path.exists(capture.csv_path))
        capture.start()
        with self.assertRaises(presentmon.CaptureError):
            capture.start()
        capture.abort()
        capture.abort()
        self.assertTrue(capture.stop()["aborted"])
        with open(capture.csv_path, "rb") as handle:
            self.assertTrue(handle.read().startswith(b"\xef\xbb\xbf" + presentmon.CSV_HEADER.encode("ascii") + b"\r\n"))
        again = presentmon.GrowingFakeCapture("", "", self.dir, "alder.exe")
        with self.assertRaisesRegex(presentmon.CaptureError, "already exists"):
            again.start()
        self.assertIsNone(again.bytes_so_far())
        self.assertEqual((presentmon.GrowingFakeCapture.backend, presentmon.GrowingFakeCapture.grows,
                          hasattr(presentmon.FakeCapture, "grows"), hasattr(presentmon.FakeCapture, "bytes_so_far")),
                         ("fake", True, False, False), "the plain fake capture is what it was")


if __name__ == "__main__":
    unittest.main()
