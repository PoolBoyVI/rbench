# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""tasks.py: the task registry (start, progress, cancel, failure, the task_* events) and the fake-mode stand-ins."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import threading
import time
import unittest
from unittest import mock

from rbench import events, fetch, tasks


def finished(emitter, task_id):
    return [event for event in emitter.replay(0) if event["type"] == "task_finished"
            and event["data"]["task"] == task_id]


class Registry(unittest.TestCase):
    def setUp(self):
        self.emitter = events.Emitter()
        self.registry = tasks.Registry(self.emitter)
        self.addCleanup(self.registry.cancel_all, 10)

    def test_a_task_runs_on_its_thread_and_reports(self):
        seen = {}

        def work(a, b, progress=None, cancel=None, extra=None):
            seen["thread"] = threading.current_thread().name
            seen["cancel"] = cancel
            progress(line="starting")
            progress({"bytes": 10, "total": 20})
            progress(bytes=20, total=20, compiled=None)
            return {"build": "exe-0123456789ab", "sum": a + b, "extra": extra, "kept": {1, 2}}

        task_id = self.registry.start_task("unpack", work, 1, 2, runner="my-alder", extra="x")
        self.assertRegex(task_id, r"^T\d{6}[0-9a-f]{6}$")
        snapshot = self.registry.wait(task_id, 10)
        self.assertEqual(snapshot["status"], "ok")
        self.assertEqual(snapshot["result"], {"build": "exe-0123456789ab", "sum": 3, "extra": "x", "kept": [1, 2]})
        self.assertEqual((snapshot["kind"], snapshot["runner"], snapshot["task"]), ("unpack", "my-alder", task_id))
        self.assertTrue(seen["thread"].startswith("rbench-task-"))
        self.assertIsInstance(seen["cancel"], threading.Event)
        self.assertEqual(snapshot["progress"]["line"], "starting")
        self.assertEqual(snapshot["progress"]["bytes"], 20)
        kinds = [event["type"] for event in self.emitter.replay(0)]
        self.assertEqual(kinds[0], "task_started")
        self.assertEqual(kinds[-1], "task_finished")
        self.assertIn("task_progress", kinds)
        started = self.emitter.replay(0)[0]["data"]
        self.assertEqual(started, {"task": task_id, "kind": "unpack", "runner": "my-alder"})
        end = finished(self.emitter, task_id)[0]["data"]
        self.assertEqual(end, {"task": task_id, "status": "ok", "build": "exe-0123456789ab", "message": None})
        self.assertNotIn("compiled", self.emitter.replay(0)[-2]["data"])

    def test_failure_is_the_tasks_status_with_the_errors_sentence(self):
        class Refused(Exception):
            code = "refused"

        def work(progress=None, cancel=None):
            raise Refused("this release offers only an installer")

        task_id = self.registry.start_task("download", work)
        snapshot = self.registry.wait(task_id, 10)
        self.assertEqual((snapshot["status"], snapshot["code"]), ("failed", "refused"))
        self.assertEqual(snapshot["message"], "this release offers only an installer")
        self.assertEqual(finished(self.emitter, task_id)[0]["data"]["status"], "failed")

    def test_a_failure_is_one_line_in_the_apps_log(self):
        # Live: a download ended by itself, and no log said why. The windowed app keeps what is printed in app.log.
        home = "C:\\Users\\someone\\AppData\\Local\\rbench\\x.part"

        def work(sentence, progress=None, cancel=None):
            if sentence is None:
                cancel.wait(10)
            raise OSError(sentence)

        for sentence, line in (("the connection broke off:\ntimed out",
                                "task download failed: the connection broke off: timed out\n"),
                               ("no room for %s" % home,
                                "task download failed: no room for %LOCALAPPDATA%\\rbench\\x.part\n"),
                               (None, "")):                             # a cancelled task has not failed
            with self.subTest(sentence=sentence), mock.patch.object(sys, "stdout", io.StringIO()) as log:
                task_id = self.registry.start_task("download", work, sentence)
                if sentence is None:
                    self.registry.cancel_task(task_id)
                self.registry.wait(task_id, 10)
                self.assertEqual(log.getvalue(), line)
        with mock.patch.object(sys, "stdout", None):                    # a program without a log
            task_id = self.registry.start_task("download", work, "refused")
            self.assertEqual(self.registry.wait(task_id, 10)["message"], "refused")

    def test_a_task_that_needs_a_choice_says_between_what(self):
        # Live: a release with two runner programs ended "failed: choose one", and nothing showed the two.
        class Ambiguous(Exception):
            choices = ["bin/one.exe", "bin/two.exe"]

        def work(progress=None, cancel=None):
            raise Ambiguous("this release holds several runner programs: choose one")

        snapshot = self.registry.wait(self.registry.start_task("download", work), 10)
        self.assertEqual(snapshot["status"], "failed")
        self.assertEqual(snapshot["result"], {"choices": ["bin/one.exe", "bin/two.exe"]})

    def test_the_last_count_always_reaches_the_window(self):
        # Live: "304.0 MB of 401.7 MB" stayed on a bar whose work was done, because counts come at most every 0.25 s.
        def work(progress=None, cancel=None):
            for done in range(0, 101, 10):
                progress(bytes=done, total=100)

        task_id = self.registry.start_task("download", work)
        self.registry.wait(task_id, 10)
        sent = [event["data"]["bytes"] for event in self.emitter.replay(0) if event["type"] == "task_progress"]
        self.assertEqual(sent[-1], 100)
        self.assertLess(len(sent), 11)

    def test_cancel_ends_a_task_cancelled(self):
        def work(progress=None, cancel=None):
            for _ in range(200):
                fetch.check_cancel(cancel)
                time.sleep(0.05)
            return {}

        task_id = self.registry.start_task("download", work)
        self.assertEqual(len(self.registry.running()), 1)
        self.assertTrue(self.registry.cancel_task(task_id))
        snapshot = self.registry.wait(task_id, 10)
        self.assertEqual(snapshot["status"], "cancelled")
        self.assertTrue(snapshot["cancel_requested"])
        self.assertEqual(finished(self.emitter, task_id)[0]["data"]["status"], "cancelled")
        self.assertFalse(self.registry.cancel_task(task_id), "a finished task cannot be cancelled")
        self.assertFalse(self.registry.cancel_task("T000000000000"))
        self.assertEqual(self.registry.running(), [])

    def test_an_error_after_cancel_and_a_cancelled_result_count_as_cancelled(self):
        def raises(progress=None, cancel=None):
            cancel.wait(10)
            raise OSError("the pipe was closed")

        def answers(progress=None, cancel=None):
            cancel.wait(10)
            return {"cancelled": True, "message": "cancelled: the runner was closed"}

        for work in (raises, answers):
            with self.subTest(work=work.__name__):
                task_id = self.registry.start_task("play", work)
                self.registry.cancel_task(task_id)
                snapshot = self.registry.wait(task_id, 10)
                self.assertEqual(snapshot["status"], "cancelled")

    def test_unknown_kinds_and_functions_are_refused(self):
        with self.assertRaises(tasks.TaskError):
            self.registry.start_task("upload", lambda progress=None, cancel=None: None)
        with self.assertRaises(tasks.TaskError):
            self.registry.start_task("download", "not a function")

    def test_byte_progress_is_throttled_but_lines_are_not(self):
        def work(progress=None, cancel=None):
            for number in range(200):
                progress(bytes=number, total=200)
            for number in range(5):
                progress(line="line %d" % number)
            return None

        task_id = self.registry.start_task("download", work)
        self.registry.wait(task_id, 10)
        found = [event["data"] for event in self.emitter.replay(0) if event["type"] == "task_progress"]
        self.assertLess(len([item for item in found if "bytes" in item]), 20)
        self.assertEqual([item["line"] for item in found if "line" in item], ["line %d" % n for n in range(5)])

    def test_list_keeps_the_newest_first_and_prunes_old_finished_tasks(self):
        with mock.patch.object(tasks, "KEEP_FINISHED", 3):
            ids = []
            for _ in range(6):
                ids.append(self.registry.start_task("cleanup", lambda progress=None, cancel=None: {"ok": True}))
                self.registry.wait(ids[-1], 10)
            ids.append(self.registry.start_task("cleanup", lambda progress=None, cancel=None: None))
            self.registry.wait(ids[-1], 10)
        listed = [item["id"] for item in self.registry.list_tasks()]
        self.assertEqual(listed[0], ids[-1])
        self.assertLessEqual(len(listed), 4)
        self.assertNotIn(ids[0], listed)

    def test_a_listener_that_fails_does_not_fail_the_task(self):
        calls = []

        def emit(type, **data):
            calls.append(type)
            raise RuntimeError("listener broke")

        registry = tasks.Registry(emit)
        task_id = registry.start_task("snapshot", lambda progress=None, cancel=None: {"message": "kept"})
        snapshot = registry.wait(task_id, 10)
        self.assertEqual((snapshot["status"], snapshot["message"]), ("ok", "kept"))
        self.assertEqual(calls, ["task_started", "task_finished"])

    def test_cancel_all_waits_for_the_tasks(self):
        ids = [self.registry.start_task("download", tasks.simulated(seconds=30)) for _ in range(3)]
        self.assertEqual(self.registry.cancel_all(10), [])
        self.assertEqual([self.registry.get(task_id)["status"] for task_id in ids], ["cancelled"] * 3)

    def test_the_process_registry(self):
        emitter = events.Emitter()
        old = tasks.registry().emitter
        tasks.configure(emitter)
        self.addCleanup(tasks.configure, old)
        task_id = tasks.start_task("cleanup", lambda progress=None, cancel=None: None)
        self.assertEqual(tasks.wait(task_id, 10)["status"], "ok")
        self.assertIn(task_id, [item["id"] for item in tasks.list_tasks()])
        self.assertEqual(tasks.get(task_id)["kind"], "cleanup")
        self.assertFalse(tasks.cancel_task(task_id))
        self.assertEqual(tasks.running(kinds=("cleanup",)), [])
        self.assertEqual([event["type"] for event in emitter.replay(0)], ["task_started", "task_finished"])


class Simulated(unittest.TestCase):
    def setUp(self):
        self.emitter = events.Emitter()
        self.registry = tasks.Registry(self.emitter)
        self.addCleanup(self.registry.cancel_all, 10)

    def test_a_simulated_download_reports_bytes_and_ends_ok(self):
        task_id = self.registry.start_task("download", tasks.simulated("a release", steps=4, total_bytes=400,
                                                                       seconds=0.2, result={"build": "rel-x"}))
        snapshot = self.registry.wait(task_id, 10)
        self.assertEqual(snapshot["status"], "ok")
        self.assertEqual(snapshot["result"]["build"], "rel-x")
        self.assertTrue(snapshot["result"]["simulated"])
        self.assertEqual(snapshot["progress"]["bytes"], 400)
        self.assertIn("simulated", snapshot["progress"]["line"])
        self.assertEqual(finished(self.emitter, task_id)[0]["data"]["build"], "rel-x")

    def test_a_simulated_build_reports_compile_lines(self):
        task_id = self.registry.start_task("build", tasks.simulated("a build", steps=3, seconds=0.1, compiled=True))
        self.assertEqual(self.registry.wait(task_id, 10)["progress"]["compiled"], 3)
        lines = [event["data"].get("line") for event in self.emitter.replay(0) if event["type"] == "task_progress"]
        self.assertIn("Compiling step 3 of 3 (simulated)", lines)

    def test_a_simulated_task_is_cancelled_at_once(self):
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_TASK_S": "60"}):
            task_id = self.registry.start_task("vise", tasks.simulated())
            time.sleep(0.05)
            began = time.monotonic()
            self.assertTrue(self.registry.cancel_task(task_id))
            snapshot = self.registry.wait(task_id, 10)
        self.assertEqual(snapshot["status"], "cancelled")
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(finished(self.emitter, task_id)[0]["data"]["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
