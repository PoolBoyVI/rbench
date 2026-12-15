import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import hashlib
import shutil
import tempfile
import time
import unittest

from rbench import etw, frames, presentmon

NO_SUCH_PROCESS = "rbench-no-such-process.exe"
RECORD_KEYS = {"tool", "exe", "sha256", "session", "csv", "capture_exit", "stop_exit", "events_lost", "buffers_lost",
               "realtime_buffers_lost", "stderr", "csv_exists"}


def configured_presentmon():
    """(exe, sha256) from the tool's configuration, or None when it cannot be told or is not there."""
    try:
        from rbench import config
        settings = config.load_config()
        exe, digest = settings["presentmon_exe"], settings["presentmon_sha256"]
    except Exception:
        return None
    if not exe or not os.path.isfile(exe):
        return None
    return exe, digest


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
        for name in ("", None, "vodka.exe --process_id 1", "a b.exe", "..\\vodka.exe", "C:\\x\\vodka.exe"):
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
            self.skipTest("PresentMon is not configured or not on this PC")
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
        capture.start()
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
        self.assertEqual(record["session"], "bench_pm_frames")
        self.assertEqual(record["csv"], "presentmon-frames.csv")
        self.assertEqual((record["capture_exit"], record["stop_exit"]), (0, 0))
        self.assertEqual((record["events_lost"], record["buffers_lost"], record["realtime_buffers_lost"]), (0, 0, 0))
        self.assertEqual(record["stderr"], "")
        self.assertEqual(record["stdout"], "Started recording.")
        self.assertEqual(record["runner_process_id"], 1234)
        self.assertFalse(record["killed"] or record["aborted"] or record["fake"])
        self.assertGreater(record["qpc_stop_requested"], record["qpc_started"])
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


class Fake(TempDir):
    def test_file_is_in_presentmons_format_and_covers_start_to_stop(self):
        capture = presentmon.FakeCapture("unused.exe", "unused", os.path.join(self.dir, "run"), "vodka.exe")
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
        self.assertEqual(health["applications"], ["vodka.exe"])
        self.assertEqual(health["rows"], record["rows"])
        elapsed = (record["qpc_stop_requested"] - record["qpc_started"]) / presentmon.qpc_hz()
        self.assertGreater(health["rows"], 0.6 * 30 * elapsed)
        self.assertLess(health["rows"], 1.4 * 30 * elapsed + 2)
        self.assertGreater(data["qpc"][0], record["qpc_started"])
        self.assertLessEqual(data["qpc"][-1], record["qpc_stop_requested"])
        self.assertEqual(capture.stop(), record)

    def test_about_thirty_presents_a_second_with_a_few_long_frames(self):
        capture = presentmon.FakeCapture("", "", self.dir, "vodka.exe")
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
        capture = presentmon.FakeCapture("", "", self.dir, "vodka.exe")
        capture.abort()                                  # before a start: nothing happens
        self.assertFalse(os.path.exists(capture.csv_path))
        capture.start()
        time.sleep(0.2)
        capture.abort()
        self.assertTrue(os.path.isfile(capture.csv_path))
        self.assertTrue(capture.stop()["aborted"])

    def test_misuse(self):
        capture = presentmon.FakeCapture("", "", self.dir, "vodka.exe")
        with self.assertRaises(presentmon.CaptureError):
            capture.stop()
        capture.start()
        with self.assertRaises(presentmon.CaptureError):
            capture.start()
        capture.stop()
        again = presentmon.FakeCapture("", "", self.dir, "vodka.exe")
        with self.assertRaisesRegex(presentmon.CaptureError, "already exists"):
            again.start()


if __name__ == "__main__":
    unittest.main()
