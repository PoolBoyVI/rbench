# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import ctypes
import unittest

from rbench import etw

NO_SUCH_SESSION = "rbench_selftest_no_such_session"


class State(unittest.TestCase):
    def test_states(self):
        from unittest import mock
        self.assertEqual(etw.session_state(NO_SUCH_SESSION), {"state": "none", "status": 4201})
        with mock.patch.object(etw, "query_session", return_value={"status": 4201, "exists": False}):
            self.assertEqual(etw.session_state("x"), {"state": "none", "status": 4201})
        with mock.patch.object(etw, "query_session", return_value={"status": 5, "exists": None}):
            self.assertEqual(etw.session_state("x"), {"state": "running_no_access", "status": 5})
        counters = {"status": 0, "exists": True, "events_lost": 0, "log_buffers_lost": 0}
        with mock.patch.object(etw, "query_session", return_value=counters):
            state = etw.session_state("x")
        self.assertEqual(state, {"state": "running", "status": 0,
                                 "counters": {"events_lost": 0, "log_buffers_lost": 0}})
        with mock.patch.object(etw, "query_session", return_value={"status": 87, "exists": None}):
            self.assertEqual(etw.session_state("x"), {"state": "unknown", "status": 87})


class Layout(unittest.TestCase):
    def test_structure_matches_the_documented_x64_layout(self):
        properties = etw._EventTraceProperties
        self.assertEqual(ctypes.sizeof(properties), 120)
        offsets = {name: getattr(properties, name).offset for name in
                   ("NumberOfBuffers", "FreeBuffers", "EventsLost", "BuffersWritten", "LogBuffersLost",
                    "RealTimeBuffersLost", "LogFileNameOffset", "LoggerNameOffset")}
        self.assertEqual(offsets, {"NumberOfBuffers": 80, "FreeBuffers": 84, "EventsLost": 88, "BuffersWritten": 92,
                                   "LogBuffersLost": 96, "RealTimeBuffersLost": 100, "LogFileNameOffset": 112,
                                   "LoggerNameOffset": 116})


class Query(unittest.TestCase):
    def test_session_that_does_not_exist(self):
        result = etw.query_session(NO_SUCH_SESSION)
        if result["status"] == 5:
            self.skipTest("not elevated: the query is refused")
        self.assertEqual(result, {"status": 4201, "exists": False})
        self.assertFalse(etw.session_exists(NO_SUCH_SESSION))

    def test_a_refused_query_is_not_an_absent_session(self):
        # Review finding S5: in a console that is not elevated the query answers 5 (access denied); it was read
        # as "no session", so bench.py stop said the capture was stopped while it still ran.
        from unittest import mock
        with mock.patch.object(etw, "_control", return_value=(5, None)):
            self.assertEqual(etw.query_session("rbench_pm_frames"), {"status": 5, "exists": None})
            self.assertIsNone(etw.session_exists("rbench_pm_frames"))

    def test_stopping_a_session_that_does_not_exist_changes_nothing(self):
        status = etw.stop_session(NO_SUCH_SESSION)
        if status == 5:
            self.skipTest("not elevated")
        self.assertEqual(status, 4201)

    def test_an_existing_session_gives_counters(self):
        # The kernel logger of Windows itself is always there on a normal desktop; skipped where it is not.
        for name in ("NT Kernel Logger", "EventLog-System", "EventLog-Application", "Eventlog-Security"):
            result = etw.query_session(name)
            if result["exists"]:
                for key in ("events_lost", "log_buffers_lost", "realtime_buffers_lost", "buffers_written",
                            "number_of_buffers", "free_buffers"):
                    self.assertIsInstance(result[key], int)
                    self.assertGreaterEqual(result[key], 0)
                self.assertGreater(result["number_of_buffers"], 0)
                return
        self.skipTest("none of the usual Windows trace sessions can be queried here")


if __name__ == "__main__":
    unittest.main()
