# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import subprocess
import time
import unittest
import unittest.mock

import core_support
from rbench import lock, winutil


def dead_pid():
    """The id of a process that has ended."""
    child = subprocess.Popen([sys.executable, "-I", "-c", "pass"], creationflags=winutil.CREATE_NO_WINDOW)
    child.wait()
    return child.pid


class LockTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.path = lock.lock_path(self.work)

    def write(self, data):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write(data if isinstance(data, str) else json.dumps(data))

    def test_acquire_writes_pid_runner_and_time_then_release_removes_it(self):
        held = lock.RunLock(self.work)
        record = held.acquire({"runner": "alder"})
        self.assertTrue(os.path.isfile(self.path))
        found = lock.read_lock(self.path)
        self.assertEqual(found["pid"], os.getpid())
        self.assertEqual(found["runner"], "alder")
        self.assertRegex(found["utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(found["process_started"], winutil.process_start_time(os.getpid()))
        self.assertEqual(record, found)
        held.update(runner_pid=1234, run_dir="x")
        self.assertEqual(lock.read_lock(self.path)["runner_pid"], 1234)
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        held.release()
        self.assertFalse(os.path.exists(self.path))
        held.release()                                  # twice is harmless

    def test_a_lock_held_open_for_a_moment_is_still_updated_and_released(self):
        # Windows refuses to replace or remove a file another process has open (a second console's
        # `bench.py stop` reading it, a scanner): PermissionError for a moment, which is waited out.
        held = lock.RunLock(self.work)
        held.acquire({"runner": "alder"})
        real_replace, real_remove = os.replace, os.remove
        busy = {"replace": 2, "remove": 2}

        def flaky(name, real):
            def call(*arguments):
                if busy[name]:
                    busy[name] -= 1
                    raise PermissionError(5, "Access is denied")
                return real(*arguments)
            return call

        with unittest.mock.patch.object(lock.os, "replace", flaky("replace", real_replace)), \
                unittest.mock.patch.object(lock.os, "remove", flaky("remove", real_remove)):
            held.update(runner_pid=4321)
            self.assertEqual(lock.read_lock(self.path)["runner_pid"], 4321)
            held.release()
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(busy, {"replace": 0, "remove": 0})

    def test_live_lock_is_refused(self):
        first = lock.RunLock(self.work)
        first.acquire({"runner": "alder"})
        self.addCleanup(first.release)
        self.assertEqual(lock.lock_state(self.path)[0], "live")
        with self.assertRaises(lock.LockHeld) as caught:
            lock.RunLock(self.work).acquire({"runner": "birch"})
        self.assertEqual(caught.exception.info["runner"], "alder")
        self.assertRegex(str(caught.exception), r"process %d \(runner alder, since \d{4}-\d\d-\d\d \d\d:\d\d UTC\)$"
                         % os.getpid())
        self.assertEqual(lock.read_lock(self.path)["runner"], "alder")

    def test_stale_lock_is_removed_with_a_notice(self):
        pid = dead_pid()
        self.write({"pid": pid, "runner": "spruce", "utc": "2026-12-15T06:00:00Z"})
        self.assertEqual(lock.lock_state(self.path)[0], "stale")
        notices = []
        held = lock.RunLock(self.work)
        held.acquire({"runner": "alder"}, notice=notices.append)
        self.assertEqual(lock.read_lock(self.path)["runner"], "alder")
        self.assertEqual(len(notices), 1)
        self.assertIn(str(pid), notices[0])
        held.release()

    def test_two_harnesses_that_judge_the_same_lock_stale_do_not_both_run(self):
        # Review finding S6: B judged the stale lock at the same moment as A, but removes only after A has put its
        # own lock there. B must leave A's lock alone and then find it live.
        self.write({"pid": dead_pid(), "runner": "spruce", "utc": "2026-12-15T06:00:00Z"})
        state, judged = lock.lock_state(self.path)
        self.assertEqual(state, "stale")
        first = lock.RunLock(self.work)
        first.acquire({"runner": "alder"})
        self.addCleanup(first.release)
        self.assertFalse(lock.remove_stale(self.path, judged))
        self.assertEqual(lock.read_lock(self.path)["runner"], "alder")
        self.assertEqual([name for name in os.listdir(self.work) if ".stale-" in name], [])
        with self.assertRaises(lock.LockHeld):
            lock.RunLock(self.work).acquire({"runner": "birch"})

    def test_the_run_of_a_stale_lock_is_handed_to_on_stale(self):
        # Review finding S7: the harness finishes the run.json the stale lock names (it would say running for good).
        self.write({"pid": dead_pid(), "runner": "spruce", "run_dir": "C:\\somewhere"})
        seen = []
        held = lock.RunLock(self.work)
        held.acquire({"runner": "alder"}, on_stale=seen.append)
        self.addCleanup(held.release)
        self.assertEqual([item.get("run_dir") for item in seen], ["C:\\somewhere"])

    def test_reused_process_id_counts_as_stale(self):
        # Our own id with another creation time: the process that wrote it is gone.
        self.write({"pid": os.getpid(), "process_started": 1, "runner": "alder"})
        self.assertEqual(lock.lock_state(self.path)[0], "stale")

    def test_unreadable_lock_is_live_while_young_and_stale_when_old(self):
        self.write("{ half a lock")
        self.assertEqual(lock.lock_state(self.path), ("live", {}))
        old = time.time() - 60
        os.utime(self.path, (old, old))
        self.assertEqual(lock.lock_state(self.path), ("stale", {}))

    def test_stop_requests(self):
        self.assertIsNone(lock.read_stop(self.work))
        lock.write_stop(self.work, by="shutdown", force=True)
        request = lock.read_stop(self.work)
        self.assertEqual((request["by"], request["force"], request["pid"]), ("shutdown", True, os.getpid()))
        self.assertTrue(request["utc"].endswith("Z"))
        lock.clear_stop(self.work)
        self.assertIsNone(lock.read_stop(self.work))
        lock.clear_stop(self.work)                          # nothing to clear: no error
        with open(lock.stop_path(self.work), "w", encoding="utf-8") as handle:
            handle.write("now\n")                           # the form of older versions
        self.assertEqual(lock.read_stop(self.work), {"by": "user", "force": False})

    def test_busy_names_the_job_or_run_of_another_process(self):
        self.assertIsNone(lock.busy(self.work))
        job = lock.JobLock(self.work)
        job.acquire({"job": "J20261216T000000Z"})
        self.addCleanup(job.release)
        self.assertEqual(lock.job_lock_path(self.work), os.path.join(self.work, "LIVE-JOB.lock"))
        self.assertTrue(os.path.isfile(lock.job_lock_path(self.work)))
        self.assertIsNone(lock.busy(self.work), "this process's own locks do not make it busy")
        with unittest.mock.patch.object(lock.os, "getpid", return_value=os.getpid() + 1):
            found = lock.busy(self.work)
        self.assertEqual(found["what"], "job")
        self.assertEqual(found["info"]["job"], "J20261216T000000Z")
        with self.assertRaises(lock.LockHeld):
            lock.JobLock(self.work).acquire({"job": "J2"})
        job.release()
        self.assertFalse(os.path.exists(lock.job_lock_path(self.work)))

    def test_a_game_that_play_started_is_not_called_a_benchmark(self):
        said = [lock.words(info) for info in (
            None, {}, {"pid": 1, "runner": "alder"}, {"play": "profile"}, {"play": "save"}, {"play": "put"},
            {"play": "move"})]
        game = "a game that Play started is running"
        self.assertEqual(said, ["a benchmark or a timed run is on"] * 3 + [
            game, game, "a save is being put in place", "a data folder is being moved"])

    def test_no_lock(self):
        self.assertEqual(lock.lock_state(self.path), ("none", None))
        self.assertIsNone(lock.read_lock(self.path))

    def test_release_leaves_a_lock_that_is_not_ours(self):
        held = lock.RunLock(self.work)
        held.acquire({"runner": "alder"})
        self.write({"pid": dead_pid(), "runner": "other"})
        held.release()
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(lock.read_lock(self.path)["runner"], "other")


if __name__ == "__main__":
    unittest.main()
