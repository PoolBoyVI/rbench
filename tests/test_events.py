# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""events.py: the envelope, the job's events.jsonl, subscribers and replay, and the line printer of a run."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import re
import threading
import unittest
from unittest import mock

import core_support
from rbench import events


class Times(unittest.TestCase):
    def test_a_time_of_any_zone_is_kept_in_utc(self):
        for text, kept in (("2026-01-31T12:00:00Z", "2026-01-31T12:00:00Z"),
                           ("2026-01-31T00:30:00.250+01:00", "2026-01-30T23:30:00Z"),
                           ("2026-10-25T02:10:00-05:30", "2026-10-25T07:40:00Z")):
            self.assertEqual(events.as_utc(text), kept)
        for nothing in (None, 5, "", "soon", "2026-01-31", "2026-01-31T12:00:00", "2026-02-30T12:00:00Z",
                        "0001-01-01T00:00:00+01:00"):
            self.assertIsNone(events.as_utc(nothing), nothing)

    def test_a_sentence_says_a_time_in_the_one_form_that_the_window_knows(self):
        self.assertEqual(events.utc_words("2026-01-31T12:00:59Z"), "2026-01-31 12:00 UTC")
        self.assertEqual(events.utc_words("2026-01-31T00:30:00+01:00"), "2026-01-30 23:30 UTC")
        for other in ("?", "", "soon"):
            self.assertEqual(events.utc_words(other), other)


class EmitterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.tmp)

    def test_the_envelope(self):
        emitter = events.Emitter(job="J20260101T000000Z")
        event = emitter.emit("world_reached", run="20260101T000000Z-alder-a", seconds=58.8, accepts=10)
        self.assertEqual(sorted(event), ["data", "job", "run", "seq", "t", "type", "utc", "v"])
        self.assertEqual((event["v"], event["seq"], event["job"], event["run"], event["type"]),
                         (1, 1, "J20260101T000000Z", "20260101T000000Z-alder-a", "world_reached"))
        self.assertEqual(event["data"], {"seconds": 58.8, "accepts": 10})
        self.assertRegex(event["utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertGreaterEqual(event["t"], 0)
        self.assertEqual(emitter("stage", text="x")["seq"], 2)
        self.assertEqual(emitter.seq, 2)

    def test_unknown_types_are_refused(self):
        emitter = events.Emitter()
        with self.assertRaises(ValueError):
            emitter.emit("passs", pass_=1)
        self.assertEqual(emitter.seq, 0)
        self.assertEqual(len(events.EVENT_TYPES), 21)
        for name in ("job_started", "run_created", "preflight", "elevation", "capture_ready", "runner_started",
                     "runner_log", "loading", "world_reached", "pass", "stop_requested", "runner_stopped",
                     "analysis", "run_finished", "job_finished", "stage", "error", "task_started", "task_progress",
                     "task_finished", "runners_changed"):
            self.assertIn(name, events.EVENT_TYPES)

    def test_the_file_of_a_job_and_attach_detach(self):
        path = os.path.join(self.tmp, "jobs", "J1", "events.jsonl")
        emitter = events.Emitter()
        emitter.emit("stage", text="before any job")
        emitter.attach(path, "J1")
        emitter.emit("job_started", runs=[], estimate_s=0)
        emitter.emit("stage", text="caf\u00e9 \u2013 unicode is kept")
        emitter.detach()
        emitter.emit("stage", text="after the job")
        written = events.read_events(path)
        self.assertEqual([event["seq"] for event in written], [2, 3])
        self.assertEqual({event["job"] for event in written}, {"J1"})
        self.assertEqual(written[1]["data"]["text"], "caf\u00e9 \u2013 unicode is kept")
        self.assertIsNone(emitter.job)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("{broken\n")
        self.assertEqual(len(events.read_events(path)), 2, "a broken line is left out")
        self.assertEqual(events.read_events(os.path.join(self.tmp, "absent.jsonl")), [])
        emitter.close()

    def test_subscribers_and_replay(self):
        emitter = events.Emitter()
        first = emitter.emit("stage", text="one")
        queue = emitter.subscribe()
        emitter.emit("stage", text="two")
        emitter.emit("stage", text="three")
        self.assertEqual([queue.get_nowait()["data"]["text"] for _ in range(2)], ["two", "three"])
        emitter.unsubscribe(queue)
        emitter.emit("stage", text="four")
        self.assertTrue(queue.empty())
        self.assertEqual([event["data"]["text"] for event in emitter.replay(first["seq"])], ["two", "three", "four"])
        self.assertEqual(len(emitter.replay(None)), 4)
        self.assertEqual(emitter.replay("3")[0]["seq"], 4)

    def test_threads_get_unique_increasing_numbers(self):
        path = os.path.join(self.tmp, "events.jsonl")
        emitter = events.Emitter(path, "J2")
        threads = [threading.Thread(target=lambda: [emitter.emit("stage", text="x") for _ in range(200)])
                   for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        emitter.close()
        numbers = [event["seq"] for event in events.read_events(path)]
        self.assertEqual(numbers, list(range(1, 801)), "the file holds every event in seq order")


class ProgressTest(unittest.TestCase):
    def setUp(self):
        self.tmp = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.tmp)

    def test_lines_go_to_the_stream_the_log_and_the_events(self):
        stream = io.StringIO()
        emitter = events.Emitter()
        log = events.Progress(stream, emitter)
        log.run = "R1"
        path = os.path.join(self.tmp, "harness.log")
        log.attach(path)
        log("preflight ok")
        log.event("pass", **{"pass": 1, "zone": 1, "name": "z", "phase": "teleport", "planned_s": 60, "flight_s": None})
        log.detach()
        log("after detach")
        self.assertRegex(stream.getvalue().splitlines()[0], r"^\[\s*\d+\.\d\] preflight ok$")
        with open(path, "r", encoding="utf-8") as handle:
            self.assertEqual(len(handle.read().splitlines()), 1)
        kinds = [(event["type"], event["run"]) for event in emitter.replay(0)]
        self.assertEqual(kinds, [("stage", "R1"), ("pass", "R1"), ("stage", "R1")])
        self.assertEqual(emitter.replay(0)[0]["data"], {"text": "preflight ok"})

    def test_no_stdout_does_not_raise(self):
        # Acceptance (WP-A): a GUI process has sys.stdout None; the line printer must neither raise nor lose events.
        emitter = events.Emitter()
        with mock.patch.object(sys, "stdout", None):
            log = events.Progress(None, emitter)
            log("a line without a console")
            log.event("stage", text="typed")
        self.assertEqual([event["data"]["text"] for event in emitter.replay(0)], ["a line without a console", "typed"])

    def test_a_closed_or_broken_stream_and_listener_do_not_end_a_run(self):
        stream = io.StringIO()
        stream.close()

        def broken(type, run=None, **data):
            raise RuntimeError("listener failed")

        log = events.Progress(stream, broken)
        log("still fine")
        self.assertIsNone(log.event("stage", text="x"))
        with self.assertRaises(ValueError):
            log.event("no_such_type")
        with self.assertRaises(TypeError):
            events.Progress(None, "not callable")

    def test_the_stream_is_looked_up_at_each_line(self):
        log = events.Progress()
        first, second = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", first):
            log("one")
        with mock.patch.object(sys, "stdout", second):
            log("two")
        self.assertIn("one", first.getvalue())
        self.assertIn("two", second.getvalue())
        self.assertNotIn("two", first.getvalue())


if __name__ == "__main__":
    unittest.main()
