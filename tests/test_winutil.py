import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import datetime
import re
import subprocess
import time
import unittest

from rbench import winutil


def sleeper(seconds=30):
    return subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(%d)" % seconds],
                            stdin=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)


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

    def test_path_is_under(self):
        self.assertTrue(winutil.path_is_under(r"C:\bench\hosts\vodka-shvi\vodka.exe", r"C:\Bench\Hosts"))
        self.assertTrue(winutil.path_is_under(r"C:\bench\hosts\a", "C:\\bench\\hosts\\"))
        self.assertFalse(winutil.path_is_under(r"C:\bench\hosts-old\vodka.exe", r"C:\bench\hosts"))
        self.assertFalse(winutil.path_is_under(r"C:\bench\hosts", r"C:\bench\hosts"))
        self.assertFalse(winutil.path_is_under(None, r"C:\bench"))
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


if __name__ == "__main__":
    unittest.main()
