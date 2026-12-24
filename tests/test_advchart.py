# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advchart: what the Advanced tab draws of a run's frames.

So far: the stretches of a window and their joining rule, the step that is picked, one stretch's figures, and the
parts of a pass, a lap and a whole flight. Frames are made in memory by the maker's frames_of
(tests/fixtures/advanced/make_runs.py): no test here needs a file.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import unittest

from rbench import advcache, advchart

TESTS = os.path.dirname(os.path.abspath(__file__))
HZ = 10_000_000


def load_maker():
    """tests/fixtures/advanced/make_runs.py as a module (the maker of the constructed runs)."""
    if "rbench_advanced_runs" in sys.modules:
        return sys.modules["rbench_advanced_runs"]
    spec = importlib.util.spec_from_file_location(
        "rbench_advanced_runs", os.path.join(TESTS, "fixtures", "advanced", "make_runs.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["rbench_advanced_runs"] = module
    spec.loader.exec_module(module)
    return module


def ticks(seconds):
    return int(round(seconds * HZ))


class Stretches(unittest.TestCase):
    def test_the_stretches_of_a_window(self):
        # (the window's seconds, the step's seconds, how many stretches, how long the last one is)
        table = [(60.04, 1.0, 60, 1.04), (60.04, 0.5, 120, 0.54), (60.49, 1.0, 60, 1.49), (60.5, 1.0, 61, 0.5),
                 (172.001, 5.0, 34, 7.001), (3.04, 0.05, 61, 0.04), (0.3, 1.0, 1, 0.3)]
        for length_s, step_s, count, last_s in table:
            with self.subTest(length_s=length_s, step_s=step_s):
                length, step = ticks(length_s), advchart.step_ticks_of(step_s, HZ)
                self.assertEqual(step, ticks(step_s))
                self.assertEqual(advchart.stretch_count(length, step), count)
                self.assertEqual(length - (count - 1) * step, ticks(last_s), "what the last stretch covers")
        self.assertEqual(advchart.stretch_count(0, ticks(1.0)), 0)
        self.assertEqual(advchart.stretch_count(-5, ticks(1.0)), 0)
        # Just under and just over half a step left over: joined, and a stretch of its own.
        self.assertEqual(advchart.stretch_count(ticks(10.0) + ticks(0.5) - 1, ticks(1.0)), 10)
        self.assertEqual(advchart.stretch_count(ticks(10.0) + ticks(0.5) + 1, ticks(1.0)), 11)
        self.assertEqual(advchart.step_ticks_of(0.05, 3), 1, "a step is at least one tick")
        self.assertEqual(advchart.step_ticks_of(0.25, 2_435_892), 608_973)

    def test_pick_step_takes_the_shortest_step_that_fits(self):
        for length_s, want, step_s in ((60.04, 240, 0.5), (60.0, 240, 0.25), (6.04, 240, 0.05), (172.0, 240, 1.0),
                                       (1145.0, 240, 5.0), (1145.0, 2000, 1.0), (0.3, 240, 0.05), (60.04, 1, 60.0),
                                       (100000.0, 240, 60.0)):
            with self.subTest(length_s=length_s, want=want):
                self.assertEqual(advchart.pick_step(length_s, want), step_s)
                self.assertIn(step_s, advchart.LADDER_S)
        self.assertEqual(advchart.pick_step(10.0, 0), advchart.pick_step(10.0, 1), "at least one stretch is wanted")

    def test_candle_of_on_the_worked_list(self):
        # 96 frames of 10 ms, two of 20, one of 40, one of 120: the median is 10 ms, so 40 and 120 are stutters
        # (20 is not more than twice 10) and they took 30 + 110 ms beyond the median.
        values = [10.0] * 48 + [20.0, 40.0] + [10.0] * 48 + [120.0, 20.0]
        found = advchart.candle_of(values, never_shown=3, median_ms=10.0)
        self.assertEqual(found, {"n": 100, "min_ms": 10.0, "p25_ms": 10.0, "p50_ms": 10.0, "p75_ms": 10.0,
                                 "max_ms": 120.0, "mean_ms": 11.6, "never_shown": 3, "stutters": 2,
                                 "stutter_lost_ms": 140.0})
        # Between flights there is no zone: no median, so nobody can say what a stutter is.
        outside = advchart.candle_of(values)
        self.assertEqual((outside["stutters"], outside["stutter_lost_ms"], outside["never_shown"]), (None, None, 0))
        self.assertEqual(outside["max_ms"], 120.0)
        # The median is the zone's, not the stretch's own: against 16 ms a frame of 40 ms is one, of 30 ms is none.
        self.assertEqual(advchart.candle_of([30.0, 40.0], median_ms=16.0)["stutters"], 1)
        self.assertEqual(advchart.candle_of([30.0, 40.0], median_ms=16.0)["stutter_lost_ms"], 24.0)
        self.assertEqual(advchart.candle_of([15.6194, 150.0], median_ms=15.6194)["stutter_lost_ms"], 134.381)
        # A stretch in which no frame ended.
        self.assertEqual(advchart.candle_of([], 0, 10.0), {
            "n": 0, "min_ms": None, "p25_ms": None, "p50_ms": None, "p75_ms": None, "max_ms": None, "mean_ms": None,
            "never_shown": 0, "stutters": 0, "stutter_lost_ms": 0.0})
        self.assertEqual(advchart.candle_of([])["stutters"], None)
        # Nearest ranks inside the stretch, three decimals.
        four = advchart.candle_of([18.0004, 16.0, 17.0, 19.123456], median_ms=17.0)
        self.assertEqual((four["min_ms"], four["p25_ms"], four["p50_ms"], four["p75_ms"], four["max_ms"],
                          four["mean_ms"]), (16.0, 16.0, 17.0, 18.0, 19.123, 17.531))


class Spans(unittest.TestCase):
    """A capture of 20 s with a present every 20 ms: a warm pass from 2 to 5 s, measured ones from 8 to 11 s and
    from 13 to 16 s."""

    @classmethod
    def setUpClass(cls):
        cls.maker = load_maker()

    def frames(self, passes=None):
        stamps = [1_000_000_000 + index * 200_000 for index in range(1001)]
        if passes is None:
            passes = [{"pass": number, "zone": zone, "name": name, "measured": measured, "seconds": 3,
                       "start_qpc": 1_000_000_000 + ticks(start), "end_qpc": 1_000_000_000 + ticks(start + 3.0)}
                      for number, zone, name, measured, start in ((1, 1, "island-road", False, 2.0),
                                                                  (2, 1, "island-road", True, 8.0),
                                                                  (3, 2, "downtown", True, 13.0))]
        return self.maker.frames_of(passes, stamps, HZ)

    def test_a_span_and_its_parts(self):
        found = self.frames()
        one = advchart.span_of(found, ("pass", 2))
        self.assertEqual((one["scope"], one["origin"], one["origin_qpc"]), ("pass", "pass_start", 1_080_000_000))
        self.assertEqual([part["kind"] for part in one["parts"]], ["pass"])
        part = one["parts"][0]
        entry = found.pass_entry(2)
        self.assertEqual((part["pass"], part["zone"], part["name"], part["measured"]), (2, 1, "island-road", True))
        self.assertEqual((part["first"], part["end"]), (entry["lo"] + 1, entry["hi"]))
        self.assertEqual(part["end"] - part["first"], entry["frames"], "a pass holds the frames its figures count")
        lap = advchart.span_of(found, ("lap", "measured"))
        self.assertEqual((lap["scope"], lap["origin"], lap["origin_qpc"], lap["end_qpc"]),
                         ("lap", "lap_start", 1_080_000_000, 1_160_000_000))
        self.assertEqual([part["kind"] for part in lap["parts"]], ["pass", "between", "pass"])
        self.assertEqual([part["kind"] for part in advchart.span_of(found, ("lap", "warm"))["parts"]], ["pass"])
        whole = advchart.span_of(found, ("run",))
        self.assertEqual([part["kind"] for part in whole["parts"]],
                         ["before", "pass", "between", "pass", "between", "pass", "after"])
        self.assertEqual((whole["scope"], whole["origin"], whole["origin_qpc"]), ("run", "first_frame", found.qpc[0]))
        # Every frame of the capture is in exactly one part; frame i ended at present i, so there is no frame 0.
        covered = [index for part in whole["parts"] for index in range(part["first"], part["end"])]
        self.assertEqual(covered, list(range(1, len(found.qpc))))
        # The frame during which a flight began is counted with the time before it.
        self.assertEqual(whole["parts"][0]["end"], found.pass_entry(1)["lo"] + 1)

    def test_where_the_whole_flight_counts_from(self):
        found = self.frames()
        first = found.qpc[0]
        for given, origin, origin_qpc in ((first - 20_000, "capture_start", first - 20_000),
                                          (first, "capture_start", first), (0, "first_frame", first),
                                          (None, "first_frame", first), (first + 5, "first_frame", first),
                                          (True, "first_frame", first), ("soon", "first_frame", first)):
            with self.subTest(given=given):
                span = advchart.span_of(found, ("run",), given)
                self.assertEqual((span["origin"], span["origin_qpc"]), (origin, origin_qpc))
                self.assertEqual(span["start_qpc"], min(first, origin_qpc))

    def test_what_a_run_does_not_have(self):
        found = self.frames()
        for scope, sentence in ((("pass", 9), "This run has no pass 9."),):
            with self.assertRaises(advchart.NotFound) as raised:
                advchart.span_of(found, scope)
            self.assertEqual(str(raised.exception), sentence)
        only_measured = self.frames([(1_080_000_000, 1_110_000_000)])
        with self.assertRaises(advchart.NotFound) as raised:
            advchart.span_of(only_measured, ("lap", "warm"))
        self.assertEqual(str(raised.exception), "This run has no warm lap.")
        no_pass = self.frames([])
        self.assertEqual([part["kind"] for part in advchart.span_of(no_pass, ("run",))["parts"]], ["all"])
        with self.assertRaises(advchart.NotFound) as raised:
            advchart.span_of(no_pass, ("lap", "measured"))
        self.assertEqual(str(raised.exception), "This run has no measured lap.")
        # A frame file that cannot be used: the reader's own sentence, whatever is asked for.
        header = dict(found.header, usable=False, problems=["the stamps of 2 row(s) do not increase"])
        broken = advcache.Frames(header, found.qpc, found.never)
        for scope in (("pass", 2), ("lap", "measured"), ("run",)):
            with self.assertRaises(advchart.NotFound) as raised:
                advchart.span_of(broken, scope)
            self.assertEqual(str(raised.exception),
                             "The frame file of this run cannot be used: the stamps of 2 row(s) do not increase")

    def test_the_errors_are_named_as_the_api_knows_them(self):
        self.assertEqual((advchart.UsageError.__name__, advchart.NotFound.__name__), ("UsageError", "NotFound"))
        self.assertTrue(issubclass(advchart.UsageError, ValueError))
        self.assertEqual((advcache.Busy.__name__, advcache.NotFound.__name__), ("Busy", "NotFound"))


if __name__ == "__main__":
    unittest.main()
