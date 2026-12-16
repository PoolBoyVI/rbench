# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench/capture.py: the backends behind one interface.

The same contract tests run on presentmon.Capture (with the PresentMon stand-in of tests/fake_presentmon.py),
presentmon.FakeCapture and capture.BrokerCapture (with the broker run unelevated as a stand-in for the
elevated rbench-capture.exe)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import json
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from rbench import capture, elevate, frames, presentmon, winutil
import fake_presentmon

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RECORD_KEYS = {"tool", "backend", "exe", "sha256", "session", "csv", "capture_exit", "stop_exit", "events_lost",
               "buffers_lost", "realtime_buffers_lost", "stderr", "csv_exists", "aborted", "fake", "ok", "problems",
               "runner_process_id", "qpc_started", "qpc_stop_requested"}
DEFAULT = object()
INTERFACE = ("start", "stop", "abort", "set_process_id", "record", "qpc_started", "csv_path")


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rbench-test-capture-")
        self.addCleanup(shutil.rmtree, self.dir, True)


class CaptureContract:
    """What runone relies on, for every backend. make(run_dir, process_name) builds a capture of this process
    (python.exe) or, for the synthetic one, of the id given to set_process_id."""

    backend = None
    process_name = "python.exe"

    def make(self, run_dir, process_name=DEFAULT):
        raise NotImplementedError

    def run_dir(self, name="run"):
        return os.path.join(self.dir, name)

    def test_interface(self):
        made = self.make(self.run_dir())
        for name in INTERFACE:
            self.assertTrue(hasattr(made, name), name)
        self.assertEqual(made.backend, self.backend)
        self.assertEqual(made.csv_path, os.path.join(self.run_dir(), presentmon.CSV_NAME))
        self.assertIsNone(made.record)
        self.assertIsNone(made.qpc_started)

    def test_start_and_stop(self):
        made = self.make(self.run_dir())
        made.set_process_id(os.getpid())
        before = presentmon.qpc()
        made.start()
        self.assertIsNone(made.record)
        self.assertGreaterEqual(made.qpc_started, before)
        time.sleep(0.6)
        record = made.stop()
        self.assertTrue(RECORD_KEYS <= set(record), RECORD_KEYS - set(record))
        self.assertEqual(record["backend"], self.backend)
        self.assertEqual((record["ok"], record["problems"]), (True, []))
        self.assertEqual((record["capture_exit"], record["stop_exit"]), (0, 0))
        self.assertTrue(record["csv_exists"])
        self.assertFalse(record["aborted"])
        self.assertEqual(record["runner_process_id"], os.getpid())
        self.assertEqual(record["csv"], presentmon.CSV_NAME)
        data = frames.read_presentmon_csv(made.csv_path, os.getpid(), presentmon.qpc_hz())
        self.assertTrue(data["health"]["usable"], data["health"])
        self.assertEqual(data["health"]["problems"], [])
        self.assertGreater(len(data["qpc"]), 3)
        # PresentMon's session runs a moment before start() sees it, so frames may come just before qpc_started,
        # never before start() was called
        self.assertGreater(data["qpc"][0], before)
        self.assertEqual(made.stop(), record)
        self.assertEqual(made.record, record)
        with self.assertRaises(presentmon.CaptureError):
            made.start()
        self.assertIn(presentmon.CSV_NAME, os.listdir(self.run_dir()))

    def test_abort_keeps_what_was_captured(self):
        made = self.make(self.run_dir())
        made.set_process_id(os.getpid())
        made.abort()                                         # before a start: nothing happens
        self.assertIsNone(made.record)
        made.start()
        time.sleep(0.4)
        made.abort()
        made.abort()
        record = made.stop()
        self.assertTrue(record["aborted"])
        self.assertEqual(made.record, record)
        self.assertTrue(os.path.isfile(made.csv_path))

    def test_misuse(self):
        made = self.make(self.run_dir())
        with self.assertRaises(presentmon.CaptureError):
            made.stop()
        made.abort()
        for name in ("", None, "runner.exe --output_file x", "a b.exe", "..\\runner.exe", "C:\\work\\runner.exe"):
            with self.assertRaises(presentmon.CaptureError, msg=repr(name)):
                self.make(self.run_dir("bad"), name).start()

    def test_an_earlier_capture_file_is_never_written_over(self):
        made = self.make(self.run_dir())
        os.makedirs(self.run_dir())
        with open(made.csv_path, "wb") as handle:
            handle.write(b"earlier capture")
        with self.assertRaisesRegex(presentmon.CaptureError, "already exists"):
            made.start()
        with open(made.csv_path, "rb") as handle:
            self.assertEqual(handle.read(), b"earlier capture")


class DirectContract(CaptureContract, Temp):
    backend = "direct"

    def setUp(self):
        super().setUp()
        self.tool = fake_presentmon.FakeTool(os.path.join(self.dir, "state"), target_pid=os.getpid())

    def make(self, run_dir, process_name=DEFAULT):
        made = capture.DirectCapture(None, None, run_dir, self.process_name if process_name is DEFAULT else process_name,
                                     tool=self.tool)
        self.addCleanup(made.abort)
        return made

    def test_nothing_is_left(self):
        made = self.make(self.run_dir())
        made.start()
        self.assertTrue(capture.capturing())
        made.stop()
        self.assertFalse(capture.capturing())
        self.assertEqual(self.tool.running(), [])
        self.assertFalse(self.tool.session_exists(presentmon.SESSION_NAME))


class FakeContract(CaptureContract, Temp):
    backend = "fake"
    process_name = "runner.exe"

    def make(self, run_dir, process_name=DEFAULT):
        return capture.open({"fake": True}, run_dir, self.process_name if process_name is DEFAULT else process_name)


class BrokerContract(CaptureContract, Temp):
    backend = "broker"

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="rbench-test-capture-broker-")
        cls.state = os.path.join(cls.root, "state")
        os.makedirs(cls.state)
        cls.launch = fake_presentmon.broker_launcher(cls.state, os.path.join(cls.root, "staging"),
                                                     log=os.path.join(cls.root, "broker.log"),
                                                     target_pid=os.getpid())
        cls.session = capture.BrokerSession("rbench-capture.exe", launch=cls.launch)
        cls.session.open(timeout_s=30)

    @classmethod
    def tearDownClass(cls):
        cls.session.close()
        for process in cls.launch.processes:
            if process.poll() is None:
                process.kill()
            process.wait(10)
        shutil.rmtree(cls.root, True)

    def make(self, run_dir, process_name=DEFAULT):
        made = capture.BrokerCapture(run_dir, self.process_name if process_name is DEFAULT else process_name,
                                     session=self.session)
        self.addCleanup(made.abort)
        return made

    def test_the_record_names_the_broker_and_the_staging_folder_is_released(self):
        made = self.make(self.run_dir())
        made.start()
        staging = made._staging
        self.assertTrue(os.path.isdir(staging))
        time.sleep(0.3)
        record = made.stop()
        self.assertEqual(record["broker_version"], self.session.hello["broker"])
        self.assertEqual(sorted(os.listdir(self.run_dir())),
                         sorted([presentmon.CSV_NAME, presentmon.STDOUT_NAME, presentmon.STDERR_NAME]))
        self.assertFalse(os.path.exists(staging), "released after the copy")
        self.assertFalse(made.ended_by_session)
        self.assertNotIn("session_ended", record)


class BrokerTrouble(Temp):
    def start_session(self):
        state = os.path.join(self.dir, "state")
        os.makedirs(state)
        launch = fake_presentmon.broker_launcher(state, os.path.join(self.dir, "staging"), target_pid=os.getpid())
        session = capture.BrokerSession("rbench-capture.exe", launch=launch)
        session.open(timeout_s=30)
        tool = fake_presentmon.FakeTool(state)

        def tidy():
            session.close(1.0)
            for process in launch.processes:
                if process.poll() is None:
                    process.kill()
                process.wait(10)
            tool.stop_session(presentmon.SESSION_NAME)            # an orphaned stand-in ends by itself then
            deadline = time.monotonic() + 10
            while tool.running() and time.monotonic() < deadline:
                time.sleep(0.05)
        self.addCleanup(tidy)
        return session, launch, tool

    def test_a_broker_that_dies_during_the_capture(self):
        session, launch, _ = self.start_session()
        made = capture.BrokerCapture(os.path.join(self.dir, "run"), "python.exe", session=session)
        made.set_process_id(os.getpid())
        made.start()
        launch.processes[0].kill()                       # this test started the stand-in broker
        launch.processes[0].wait(10)
        record = made.stop()                             # never raises
        self.assertFalse(record["ok"])
        self.assertTrue(record["capture_failed"])
        self.assertEqual(record["backend"], "broker")
        self.assertIn("the capture broker ended during the capture", record["problems"][0])
        self.assertEqual(made.stop(), record)
        self.assertFalse(session.alive())
        self.assertFalse(capture.capturing())

    def test_unexpected_file_names_from_the_broker_are_not_copied(self):
        class Session:
            hello = {"broker": "9.9.9"}

            def __init__(self, staging):
                self.staging = staging
                self.requests = []

            def request(self, command, timeout_s=None, **arguments):
                self.requests.append(command)
                if command == "start":
                    return {"ok": True, "qpc_started": 1, "staging": self.staging}
                if command == "stop":
                    return {"ok": True, "staging": self.staging,
                            "files": [presentmon.CSV_NAME, "..\\elsewhere.txt", "other.csv"],
                            "record": {"ok": True, "problems": [], "capture_exit": 0}}
                return {"ok": True}
        staging = os.path.join(self.dir, "staging")
        os.makedirs(staging)
        with open(os.path.join(staging, presentmon.CSV_NAME), "w") as handle:
            handle.write("x")
        session = Session(staging)
        made = capture.BrokerCapture(os.path.join(self.dir, "run"), "python.exe", session=session)
        made.start()
        record = made.stop()
        self.assertFalse(record["ok"])
        self.assertEqual(len(record["problems"]), 2)
        self.assertEqual(os.listdir(made.run_dir), [presentmon.CSV_NAME])
        self.assertEqual(record["broker_version"], "9.9.9")
        self.assertEqual(session.requests, ["start", "stop", "release"])

    def test_a_refused_start_is_a_capture_error(self):
        class Session:
            hello = {}

            def request(self, command, **arguments):
                return {"ok": False, "error": "failed", "message": "PresentMon exit code 6"}
        made = capture.BrokerCapture(os.path.join(self.dir, "run"), "python.exe", session=Session())
        with self.assertRaisesRegex(presentmon.CaptureError, "exit code 6"):
            made.start()
        self.assertFalse(capture.capturing())


def installed(folder, broker=True, presentmon_file=False):
    """A constructed install folder (only the files capture.py looks for)."""
    os.makedirs(os.path.join(folder, "tools"), exist_ok=True)
    if broker:
        with open(os.path.join(folder, capture.BROKER_EXE), "wb") as handle:
            handle.write(b"MZ stand-in")
    if presentmon_file:
        with open(os.path.join(folder, "tools", presentmon.EXE_NAME), "wb") as handle:
            handle.write(b"MZ stand-in")
    return folder


class Backends(Temp):
    def test_choice(self):
        with mock.patch.object(winutil, "is_elevated", return_value=True), \
                mock.patch.object(capture, "install_root", return_value=None):
            self.assertEqual(capture.choose_backend({})[0], "direct")
            self.assertEqual(capture.choose_backend({"fake": True})[0], "fake")
            self.assertEqual(capture.choose_backend({"capture": {"backend": "broker"}})[0], "broker")
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=installed(self.dir)):
            self.assertEqual(capture.choose_backend({})[0], "broker")
            self.assertEqual(capture.choose_backend({}, "direct")[0], "direct")
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=None):
            backend, why = capture.choose_backend({"capture": {"backend": "auto"}})
            self.assertEqual(backend, "none")
            self.assertIn("needs an elevated console or the installed rbench", why)
        with self.assertRaises(ValueError):
            capture.choose_backend({"capture": {"backend": "remote"}})

    def test_open(self):
        run_dir = os.path.join(self.dir, "run")
        with mock.patch.object(winutil, "is_elevated", return_value=True), \
                mock.patch.object(capture, "install_root", return_value=installed(self.dir, presentmon_file=True)):
            made = capture.open({}, run_dir, "runner.exe")
            self.assertIsInstance(made, capture.DirectCapture)
            self.assertEqual(made.exe, os.path.join(self.dir, "tools", presentmon.EXE_NAME))
            self.assertEqual(made.expected_sha256, presentmon.PINNED_SHA256)
            made = capture.open({"presentmon_exe": os.path.join(self.dir, "pm.exe")}, run_dir, "runner.exe")
            self.assertEqual(made.exe, os.path.join(self.dir, "pm.exe"))
            self.assertEqual(made.expected_sha256, presentmon.PINNED_SHA256, "the hash is always the pin")
            self.assertIsInstance(capture.open({"fake": True}, run_dir, "runner.exe"), presentmon.FakeCapture)
            self.assertIsInstance(capture.open({}, run_dir, "runner.exe", backend="broker"), capture.BrokerCapture)
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=None):
            made = capture.open({}, run_dir, "runner.exe")
            self.assertEqual(made.backend, "none")
            with self.assertRaisesRegex(presentmon.CaptureError, "needs an elevated console or the installed rbench"):
                made.start()
            made.abort()
            self.assertIsNone(made.record)
            self.assertFalse(os.path.exists(run_dir))
        with mock.patch.object(winutil, "is_elevated", return_value=True), \
                mock.patch.object(capture, "install_root", return_value=None):
            made = capture.open({}, run_dir, "runner.exe")
            with self.assertRaisesRegex(presentmon.CaptureError, "is not found"):
                made.start()

    def test_install_root_from_the_launcher(self):
        launcher = os.path.join(self.dir, "rbench.exe")
        with mock.patch.dict(os.environ, {"RBENCH_LAUNCHER": launcher}), \
                mock.patch.dict(sys.modules, {"rbench.paths": None}):
            self.assertEqual(capture.install_root(), self.dir)
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.dict(sys.modules, {"rbench.paths": None}):
            os.environ.pop("RBENCH_LAUNCHER", None)
            self.assertIsNone(capture.install_root())
            self.assertIsNone(capture.broker_exe())


STATUS_CHILD = r"""
import json, os, sys
for name in [n for n in os.environ if n.upper().startswith("RBENCH_")]:
    del os.environ[name]
sys.path.insert(0, sys.argv[1])
from rbench import capture, winutil
result = {"is_elevated": winutil.is_elevated(), "status": capture.status({})}
with open(sys.argv[2] + ".tmp", "w", encoding="utf-8") as handle:
    json.dump(result, handle)
os.replace(sys.argv[2] + ".tmp", sys.argv[2])
"""


class Status(Temp):
    def test_fake(self):
        result = capture.status({"fake": True})
        self.assertEqual((result["backend"], result["ready"]), ("fake", True))
        self.assertEqual(result["presentmon"]["version"], "2.6.1")

    def test_not_installed_and_not_elevated(self):
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=None):
            result = capture.status({})
        self.assertEqual((result["backend"], result["ready"]), ("none", False))
        self.assertIn("needs an elevated console or the installed rbench", result["detail"])
        self.assertIn(result["leftover_session"], (True, False, None))
        self.assertEqual(set(result["presentmon"]), {"version", "sha256_ok", "signature"})

    def test_from_a_real_unelevated_process(self):
        # The same answer from a process with a filtered token (runas /trustlevel:0x20000), not a mock.
        import test_winutil
        result = test_winutil.run_filtered(self, STATUS_CHILD)
        self.assertIs(result["is_elevated"], False)
        status = result["status"]
        self.assertEqual((status["backend"], status["ready"]), ("none", False))
        self.assertIn("needs an elevated console or the installed rbench", status["detail"])

    def test_direct(self):
        described = {"version": "2.6.1", "sha256_ok": True, "signature": "valid", "detail": ""}
        cfg = {"presentmon_exe": os.path.join(self.dir, "pm.exe")}
        with mock.patch.object(winutil, "is_elevated", return_value=True), \
                mock.patch.object(presentmon.Tool, "describe", return_value=described):
            result = capture.status(cfg)
        self.assertEqual((result["backend"], result["ready"]), ("direct", True))
        self.assertEqual(result["presentmon"], {"version": "2.6.1", "sha256_ok": True, "signature": "valid"})
        with mock.patch.object(winutil, "is_elevated", return_value=True):
            result = capture.status(cfg)                        # the file is not there
        self.assertFalse(result["ready"])
        self.assertEqual(result["presentmon"]["signature"], "missing")

    def test_installed_broker_not_yet_started(self):
        folder = installed(self.dir, presentmon_file=True)
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=folder), \
                mock.patch.object(presentmon.Tool, "describe", return_value={
                    "version": "2.6.1", "sha256_ok": True, "signature": "valid", "detail": ""}):
            result = capture.status({})
        self.assertEqual((result["backend"], result["ready"], result["broker_running"]), ("broker", True, False))
        self.assertIn("one prompt", result["detail"])
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=folder):
            result = capture.status({})                         # the constructed file is not the pinned one
        self.assertFalse(result["ready"])
        self.assertFalse(result["presentmon"]["sha256_ok"])


class Session(Temp):
    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.dir, "state")
        os.makedirs(self.state)
        self.launch = fake_presentmon.broker_launcher(self.state, os.path.join(self.dir, "staging"),
                                                      target_pid=os.getpid())
        self.calls = []

        def launch(exe, args, owner_hwnd=None):
            self.calls.append((exe, args, owner_hwnd))
            return self.launch(exe, args, owner_hwnd)
        self.patches = [mock.patch.object(capture, "launch_broker", side_effect=launch),
                        mock.patch.object(capture, "install_root", return_value=installed(self.dir)),
                        mock.patch.object(winutil, "is_elevated", return_value=False)]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.reap)

    def reap(self):
        capture.shutdown()
        for process in self.launch.processes:
            if process.poll() is None:
                process.kill()
            process.wait(10)

    def test_one_broker_per_app_session(self):
        hello = capture.ensure_broker(owner_hwnd=0x1234)
        self.assertTrue(hello["ok"])
        self.assertEqual(capture.ensure_broker(), hello)
        self.assertEqual(len(self.calls), 1, "one prompt per app session")
        exe, args, owner = self.calls[0]
        self.assertEqual(exe, os.path.join(self.dir, capture.BROKER_EXE))
        self.assertEqual(owner, 0x1234)
        self.assertEqual(args[0::2], ["--pipe", "--parent", "--parent-created"])
        self.assertEqual(args[3], str(os.getpid()))
        self.assertEqual(args[5], str(winutil.process_start_time(os.getpid())))
        self.assertTrue(capture.broker_running())
        result = capture.status({})
        self.assertTrue(result["broker_running"])
        self.assertEqual(result["presentmon"]["version"], "2.6.1")
        made = capture.open({}, os.path.join(self.dir, "run"), "python.exe")
        self.assertIsInstance(made, capture.BrokerCapture)
        made.start()
        made.stop()
        self.assertEqual(made.record["backend"], "broker")
        cleaned = capture.cleanup_leftovers({})
        self.assertEqual((cleaned["ok"], cleaned["found"]), (True, {"processes": 0, "session": False}))
        capture.shutdown()
        self.assertFalse(capture.broker_running())
        self.assertEqual(self.launch.processes[0].wait(10), 0)

    def test_a_declined_prompt(self):
        with mock.patch.object(capture, "launch_broker", side_effect=elevate.ElevationDeclined("No")):
            with self.assertRaises(capture.ElevationDeclined):
                capture.ensure_broker()
            made = capture.open({}, os.path.join(self.dir, "run"), "python.exe")
            with self.assertRaises(elevate.ElevationDeclined):
                made.start()
            self.assertFalse(capture.capturing())
            result = capture.cleanup_leftovers({})
            self.assertFalse(result["ok"])
            self.assertIn("ElevationDeclined", result["detail"])

    def test_not_installed(self):
        with mock.patch.object(capture, "install_root", return_value=None):
            with self.assertRaisesRegex(capture.BrokerError, "installed rbench"):
                capture.ensure_broker()

    def test_a_broker_that_never_joins(self):
        def launch(exe, args, owner_hwnd=None):
            process = subprocess.Popen([sys.executable, "-I", "-c", "raise SystemExit(3)"],
                                       creationflags=winutil.CREATE_NO_WINDOW)
            self.launch.processes.append(process)
            return winutil._open(process.pid, 0x00100000 | 0x1000)
        with mock.patch.object(capture, "launch_broker", side_effect=launch):
            with self.assertRaisesRegex(capture.BrokerError, "ended before it joined"):
                capture.ensure_broker(timeout_s=20)
        self.assertFalse(capture.broker_running())


class Cleanup(Temp):
    def test_fake_and_unavailable(self):
        self.assertTrue(capture.cleanup_leftovers({"fake": True})["ok"])
        with mock.patch.object(winutil, "is_elevated", return_value=False), \
                mock.patch.object(capture, "install_root", return_value=None):
            result = capture.cleanup_leftovers({})
        self.assertFalse(result["ok"])
        self.assertIn("needs an elevated console or the installed rbench", result["detail"])

    def test_refused_while_a_capture_runs(self):
        tool = fake_presentmon.FakeTool(os.path.join(self.dir, "state"), target_pid=os.getpid())
        made = capture.DirectCapture(None, None, os.path.join(self.dir, "run"), "python.exe", tool=tool)
        self.addCleanup(made.abort)
        made.start()
        result = capture.cleanup_leftovers({"fake": True})
        self.assertFalse(result["ok"])
        self.assertIn("a capture is running", result["detail"])
        made.stop()
        self.assertTrue(capture.cleanup_leftovers({"fake": True})["ok"])

    def test_direct(self):
        with mock.patch.object(winutil, "is_elevated", return_value=True), \
                mock.patch.object(presentmon, "remove_leftovers",
                                  return_value={"processes": 1, "session": True, "stop_exit": 0}) as removed:
            result = capture.cleanup_leftovers({"presentmon_exe": os.path.join(self.dir, "pm.exe")})
        self.assertEqual((result["ok"], result["found"]), (True, {"processes": 1, "session": True}))
        self.assertEqual(removed.call_args[0][1], presentmon.SESSION_NAME)


if __name__ == "__main__":
    unittest.main()
