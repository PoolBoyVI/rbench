# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advchart: what the Advanced tab draws of a run's frames.

The stretches of a window and their joining rule, the step that is picked, one stretch's figures, the parts of a
pass, a lap and a whole flight, the candles and single frames of each, and runs laid over each other with the
seconds that stand out. Frames are made in memory by the maker's frames_of (tests/fixtures/advanced/make_runs.py),
most of them with expectations worked out by hand; two tests read a run's files (the fixture of the Results chart,
and the maker's run with shaders being built, whose figures the design names).

Nothing here is timed: the cost test counts how often a stamp is looked at.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import json
import math
import random
import unittest

import core_support
import test_analyse
from rbench import advcache, advchart, series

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
        self.assertEqual(tuple(found), advchart.CANDLE_FIGURES, "the ten figures a candles answer lists")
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


class Made(unittest.TestCase):
    """Frames made in memory. flown() is a flight as tests/test_analyse.py's build_run writes it: a present every
    10 ms outside the passes, one exactly on each pass's start mark, and inside a pass one every 25 ms (zone 1) or
    50 ms (zone 2); a pass's window is its seconds and 40 ms. paced() is one pass with a frame time per stretch of
    seconds."""

    @classmethod
    def setUpClass(cls):
        cls.maker = load_maker()

    def flown(self, steps=(250_000, 500_000), zones=test_analyse.DEFAULT_ZONES, warm=False, hitches=None, never=()):
        passes = test_analyse.plan_passes(zones, warm)
        windows = {entry["pass"]: test_analyse.window_of(entry["pass"], entry["seconds"]) for entry in passes}
        table = {windows[entry["pass"]]: steps[index % len(steps)] for index, entry in enumerate(passes)}
        last = max(end for _start, end in windows.values()) + 30_000_000
        stamps = test_analyse.make_stamps(900_000_000, last, table, hitches={
            windows[number]: value for number, value in (hitches or {}).items()})
        given = [dict(entry, start_qpc=windows[entry["pass"]][0], end_qpc=windows[entry["pass"]][1])
                 for entry in passes]
        chosen = [stamp for stamp in stamps if stamp in never] if not callable(never) else list(filter(never, stamps))
        return self.maker.frames_of(given, stamps, HZ, never=chosen)

    def paced(self, blocks, zone=1, name="island-road", measured=True, start=2_000_000_000):
        """One pass: blocks is [(frame time in ms, for how many seconds)], each a whole number of frames. A present
        lies on the start mark and on every block's end; the window is the blocks' seconds and 40 ms."""
        stamps = [start - 5_000_000 + index * 250_000 for index in range(20)]
        at = start
        for frame_ms, seconds in blocks:
            step = int(round(frame_ms * HZ / 1000.0))
            count, rest = divmod(ticks(seconds), step)
            self.assertEqual(rest, 0, "a block is a whole number of frames")
            for _ in range(count):
                stamps.append(at)
                at += step
        end = at + 400_000
        while at <= end + 5_000_000:
            stamps.append(at)
            at += 250_000
        return self.maker.frames_of([{"pass": 1, "zone": zone, "name": name, "measured": measured,
                                      "seconds": (end - 400_000 - start) / HZ, "start_qpc": start, "end_qpc": end}],
                                    stamps, HZ)

    def long_pass(self, seconds=60.0, step=160_000):
        """One pass of `seconds` and 40 ms with a present every `step` ticks, the first on the start mark."""
        start = 1_000_000_000
        end = start + ticks(seconds) + 400_000
        stamps = list(range(start - 50 * step, end + 50 * step, step))
        return self.maker.frames_of([{"pass": 1, "zone": 1, "name": "island-road", "start_qpc": start,
                                      "end_qpc": end}], stamps, HZ)


class Candles(Made):
    def test_candles_of_a_pass_by_hand(self):
        found = self.flown()
        one = advchart.candles(found, ("pass", 1), 1.0)
        # A frame every 25 ms from the start mark, the window 3.04 s: frames end at 0.025, 0.050, ... 3.025 s. The
        # one that ends at exactly 1.000 s belongs to the second stretch; the 0.04 s left over join the third.
        self.assertEqual((one["s"], one["len_s"], one["n"]), ([0.0, 1.0, 2.0], [1.0, 1.0, 1.04], [39, 40, 42]))
        for name in ("min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms"):
            self.assertEqual(one[name], [25.0, 25.0, 25.0], name)
        self.assertEqual((one["never_shown"], one["stutters"], one["stutter_lost_ms"]),
                         ([0, 0, 0], [0, 0, 0], [0.0, 0.0, 0.0]))
        self.assertEqual(one["fps"], [39.0, 40.0, 40.4], "frames that ended in the stretch over its seconds")
        self.assertEqual((one["schema"], one["run"], one["scope"], one["origin"]),
                         ("rbench-advanced-candles-1", "made-in-memory", "pass", "pass_start"))
        self.assertEqual((one["from_s"], one["to_s"], one["span_s"], one["step_s"], one["frames"]),
                         (0.0, 3.04, [0.0, 3.04], 1.0, 121))
        self.assertEqual(one["steps_s"], list(advchart.LADDER_S))
        self.assertEqual(one["usual"], dict.fromkeys(("min_ms", "max_ms", "p01_ms", "p05_ms", "p25_ms", "p50_ms",
                                                      "p75_ms", "p95_ms", "p99_ms"), 25.0))
        self.assertEqual(one["parts"], [{"kind": "pass", "pass": 1, "zone": 1, "name": "island-road", "measured": True,
                                         "from_s": 0.0, "to_s": 3.04, "first": 0, "count": 3,
                                         "stutter_over_ms": 50.0}])
        self.assertEqual((one["part"], one["notes"]), ([0, 0, 0], []))
        self.assertEqual(sorted(one), sorted(
            ["schema", "run", "scope", "origin", "from_s", "to_s", "span_s", "step_s", "steps_s", "frames", "usual",
             "parts", "notes"] + list(advchart.CANDLE_LISTS)))
        json.dumps(one)
        two = advchart.candles(found, ("pass", 2), 1.0)
        self.assertEqual((two["n"], two["p50_ms"], two["fps"]),
                         ([19, 20, 21], [50.0, 50.0, 50.0], [19.0, 20.0, 20.2]))

    def test_a_long_frame_in_a_pass(self):
        # The 40th present of zone 1 is followed by a frame of 120 ms: it ends at 1.095 s.
        found = self.flown(hitches={1: (40, 1_200_000)})
        one = advchart.candles(found, ("pass", 1), 1.0)
        self.assertEqual((one["n"], one["max_ms"], one["stutters"]), ([39, 37, 41], [25.0, 120.0, 25.0], [0, 1, 0]))
        self.assertEqual(one["stutter_lost_ms"], [0.0, 95.0, 0.0], "120 ms against the pass's median of 25 ms")
        self.assertEqual((one["p50_ms"], one["min_ms"]), ([25.0, 25.0, 25.0], [25.0, 25.0, 25.0]))
        self.assertEqual(one["mean_ms"][1], round((36 * 25.0 + 120.0) / 37, 3))
        entry = found.pass_entry(1)
        self.assertEqual((entry["stutters"], entry["stutter_lost_ms"], entry["unevenness_pct"]), (1, 95.0, 0.0))
        self.assertEqual(one["parts"][0]["stutter_over_ms"], 50.0)
        self.assertEqual((one["usual"]["max_ms"], one["usual"]["p99_ms"], one["frames"]), (120.0, 25.0, 117))

    def test_candles_equal_a_plain_second_way(self):
        """Every stretch against a plain loop over the pass's frames, at four steps, for uneven frame times with
        long frames and frames that were never shown."""
        generator = random.Random(7)
        start, end = 1_000_000_000, 1_000_000_000 + ticks(12.3)
        stamps, at = [], start - 3_000_000
        while at < end + 3_000_000:
            stamps.append(at)
            at += 1_500_000 if generator.random() < 0.01 else generator.randrange(120_000, 260_000)
        never = [stamp for stamp in stamps if generator.random() < 0.05]
        found = self.maker.frames_of([(start, end)], stamps, HZ, never=never)
        entry = found.pass_entry(1)
        frames_of_pass = advcache.pass_times(found, entry)
        self.assertEqual(len(frames_of_pass), entry["frames"])
        ordered = sorted(ms for _second, ms, _never in frames_of_pass)
        half = len(ordered) // 2
        median = ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2.0
        self.assertGreater(entry["stutters"], 3)
        checked = 0
        for step_s in (0.05, 0.25, 1.0, 5.0):
            got = advchart.candles(found, ("pass", 1), step_s)
            step = ticks(step_s)
            whole, rest = divmod(end - start, step)
            count = max(1, whole + (1 if rest * 2 >= step else 0))
            self.assertEqual(len(got["s"]), count)
            stretches = [[] for _ in range(count)]
            for second, ms, unseen in frames_of_pass:
                stretches[min(count - 1, int(round(second * HZ)) // step)].append((ms, unseen))
            for index, inside in enumerate(stretches):
                values = sorted(ms for ms, _unseen in inside)
                total = 0.0
                for ms, _unseen in inside:
                    total += ms
                stutters = [ms for ms, _unseen in inside if ms > 2.0 * median and ms - median > 4.0]
                lost = 0.0
                for ms in stutters:
                    lost += ms - median
                rank = lambda share: round(values[int(math.ceil(share * len(values))) - 1], 3)      # noqa: E731
                length = (end - start - index * step) if index == count - 1 else step
                wanted = {"s": round(index * step / HZ, 3), "len_s": round(length / HZ, 3), "n": len(values),
                          "never_shown": sum(unseen for _ms, unseen in inside), "stutters": len(stutters),
                          "stutter_lost_ms": round(lost, 3), "part": 0,
                          "fps": round(len(values) * HZ / length, 1) if values else None}
                for name, share in (("p25_ms", 0.25), ("p50_ms", 0.5), ("p75_ms", 0.75)):
                    wanted[name] = rank(share) if values else None
                wanted.update(min_ms=round(values[0], 3) if values else None,
                              max_ms=round(values[-1], 3) if values else None,
                              mean_ms=round(total / len(values), 3) if values else None)
                self.assertEqual({name: got[name][index] for name in advchart.CANDLE_LISTS}, wanted, (step_s, index))
                checked += 1
            self.assertEqual((got["frames"], sum(got["n"])), (entry["frames"], entry["frames"]))
            self.assertEqual(sum(got["stutters"]), entry["stutters"])
            self.assertEqual(sum(got["never_shown"]), sum(unseen for _second, _ms, unseen in frames_of_pass))
        self.assertEqual(checked, 246 + 49 + 12 + 2)

    def test_a_window_gives_the_same_stretches_as_the_whole(self):
        found = self.long_pass()
        whole = advchart.candles(found, ("pass", 1), 0.25)
        self.assertEqual((len(whole["s"]), whole["len_s"][-1]), (240, 0.29))
        part = advchart.candles(found, ("pass", 1), 0.25, 40.1, 52.3)
        # Every stretch that overlaps 40.1 to 52.3 s, whole: those that begin at 40.00 to 52.25 s.
        self.assertEqual((part["s"][0], part["s"][-1], len(part["s"])), (40.0, 52.25, 50))
        for name in advchart.CANDLE_LISTS:
            self.assertEqual(part[name], whole[name][160:210], name)
        self.assertEqual((part["from_s"], part["to_s"], part["span_s"]), (40.1, 52.3, [0.0, 60.04]))
        self.assertEqual((part["parts"][0]["first"], part["parts"][0]["count"], part["frames"]),
                         (0, 50, sum(part["n"])))
        self.assertEqual(part["parts"][0]["to_s"], 60.04, "a part says where it lies, whatever the window")
        # A window that ends on a stretch's start does not take that stretch; one that reaches past the end stops
        # there.
        self.assertEqual(advchart.candles(found, ("pass", 1), 0.25, 40.0, 41.0)["s"], [40.0, 40.25, 40.5, 40.75])
        last = advchart.candles(found, ("pass", 1), 0.25, 59.9, 75.0)
        self.assertEqual((last["s"], last["len_s"], last["from_s"], last["to_s"]), ([59.75], [0.29], 59.9, 60.04))
        outside = advchart.candles(found, ("pass", 1), 0.25, 70.0, 80.0)
        self.assertEqual((outside["s"], outside["frames"], outside["usual"], outside["parts"][0]["count"]),
                         ([], 0, None, 0))
        for from_s, to_s in ((5.0, 5.0), (5.0, 4.0)):
            with self.assertRaises(advchart.UsageError) as raised:
                advchart.candles(found, ("pass", 1), 0.25, from_s, to_s)
            self.assertEqual(str(raised.exception), "to_s must be later than from_s")
        # Seconds no flight has are held at the span's ends; what is no number of seconds is refused in words.
        far = advchart.candles(found, ("pass", 1), 30.0, -1e300, 1e300)
        self.assertEqual((far["s"], far["from_s"], far["to_s"]), ([0.0, 30.0], 0.0, 60.04))
        self.assertEqual(advchart.candles(found, ("pass", 1), 30.0, 0, float("inf"))["s"], [0.0, 30.0])
        for from_s, to_s, sentence in ((float("nan"), 1.0, "from_s must be a number of seconds"),
                                       (0.0, "soon", "to_s must be a number of seconds"),
                                       (True, 1.0, "from_s must be a number of seconds")):
            with self.assertRaises(advchart.UsageError) as raised:
                advchart.frame_line(found, ("pass", 1), from_s, to_s)
            self.assertEqual(str(raised.exception), sentence)

    def test_an_empty_stretch_is_in_the_grid(self):
        # One frame of 2.5 s that begins at 0.9 s: nothing ends in the second and in the third second.
        found = self.paced([(25, 0.9), (2500, 2.5), (25, 2.6)])
        got = advchart.candles(found, ("pass", 1), 1.0)
        self.assertEqual((got["s"], got["n"]), ([0.0, 1.0, 2.0, 3.0, 4.0, 5.0], [36, 0, 0, 24, 40, 42]))
        for name in ("min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms", "fps"):
            self.assertEqual(got[name][1:3], [None, None], name)
        # It is a pass with a median, so an empty stretch has no stutter (between flights nobody could say).
        self.assertEqual((got["stutters"], got["stutter_lost_ms"]),
                         ([0, 0, 0, 1, 0, 0], [0.0, 0.0, 0.0, 2475.0, 0.0, 0.0]))
        self.assertEqual((got["max_ms"][3], got["never_shown"], got["frames"]), (2500.0, [0] * 6, 142))

    def test_the_step_is_chosen_for_the_candles_wanted(self):
        # A pass of 60.04 s. pick_step says which step fits the length; the 0.04 s left over join the last stretch.
        found = self.long_pass()
        for want, step_s, count in ((advchart.DEFAULT_CANDLES, 0.5, 120), (121, 0.5, 120), (120, 1.0, 60),
                                    (61, 1.0, 60), (60, 2.0, 30), (7, 10.0, 6), (1, 60.0, 1), (0, 60.0, 1),
                                    (10 ** 9, 0.05, 1201)):
            with self.subTest(want=want):
                got = advchart.candles(found, ("pass", 1), want=want)
                self.assertEqual((got["step_s"], len(got["s"])), (step_s, count))
                self.assertEqual(step_s, advchart.pick_step(60.04, min(advchart.MAX_CANDLES, max(1, want))))
        # For the part asked for, not for the whole pass.
        got = advchart.candles(found, ("pass", 1), None, 10.0, 20.0)
        self.assertEqual((got["step_s"], len(got["s"])), (0.05, 200))
        # A span of several parts: every part has stretches of its own, so the step that would do for one length
        # can give too many, and the next longer one is taken. 20 s in parts of 2, 3, 3, 3, 2, 3 and 4 s.
        several = Spans.frames(self)
        for want, step_s, count in ((20, 1.0, 20), (19, 2.0, 12), (12, 2.0, 12), (11, 5.0, 7), (7, 5.0, 7),
                                    (6, 60.0, 7)):
            with self.subTest(want=want):
                got = advchart.candles(several, ("run",), want=want)
                self.assertEqual((got["step_s"], len(got["s"])), (step_s, count))

    def test_a_step_that_is_not_on_the_ladder(self):
        found = self.flown()
        for step_s in (3.0, 0.3, 0, -1.0, 120.0, float("nan"), "1", True):
            with self.assertRaises(advchart.UsageError) as raised:
                advchart.candles(found, ("pass", 1), step_s)
            self.assertEqual(str(raised.exception),
                             "step_s must be one of 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60")
        got = advchart.candles(found, ("pass", 1), 1)
        self.assertEqual((got["step_s"], type(got["step_s"])), (1.0, float))

    def test_too_many_candles(self):
        found = self.long_pass(172.0)
        with self.assertRaises(advchart.UsageError) as raised:
            advchart.candles(found, ("pass", 1), 0.05)
        self.assertEqual(str(raised.exception), "This asks for 3441 candles. At most 2000 are drawn at once: choose a "
                                                "longer step or a shorter part of the flight.")
        self.assertEqual(len(advchart.candles(found, ("pass", 1), 0.05, 0.0, 100.0)["s"]), advchart.MAX_CANDLES)
        with self.assertRaises(advchart.UsageError):
            advchart.candles(found, ("pass", 1), 0.05, 0.0, 100.06)
        # A step that is chosen never asks for more than can be drawn.
        self.assertEqual(advchart.candles(found, ("pass", 1), want=10 ** 9)["step_s"], 0.1)

    def test_the_whole_flight_holds_every_frame_once(self):
        found = Spans.frames(self)
        whole = advchart.candles(found, ("run",), 1.0)
        self.assertEqual((whole["scope"], whole["origin"], whole["span_s"]), ("run", "first_frame", [0.0, 20.0]))
        self.assertEqual((whole["frames"], sum(whole["n"])), (len(found.qpc) - 1, len(found.qpc) - 1))
        self.assertEqual([part["kind"] for part in whole["parts"]],
                         ["before", "pass", "between", "pass", "between", "pass", "after"])
        self.assertEqual([(part["from_s"], part["to_s"]) for part in whole["parts"]],
                         [(0.0, 2.0), (2.0, 5.0), (5.0, 8.0), (8.0, 11.0), (11.0, 13.0), (13.0, 16.0), (16.0, 20.0)])
        # Every part is cut from its own start; its stretches stand side by side in the lists.
        self.assertEqual([(part["first"], part["count"]) for part in whole["parts"]],
                         [(0, 2), (2, 3), (5, 3), (8, 3), (11, 2), (13, 3), (16, 4)])
        self.assertEqual(whole["part"], [0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 5, 5, 5, 6, 6, 6, 6])
        self.assertEqual(whole["s"], [float(second) for second in range(20)])
        # A frame every 20 ms. The one that ends on a flight's start mark, the frame during which the flight began,
        # is counted with the time before it: 51 frames in the last second before a flight.
        self.assertEqual(whole["n"], [49, 51, 49, 50, 51, 49, 50, 51, 49, 50, 51, 49, 51, 49, 50, 51, 49, 50, 50, 51])
        # Between flights there is no zone and no median: nobody can say what a stutter is.
        outside = [index for index, part in enumerate(whole["part"]) if whole["parts"][part]["kind"] != "pass"]
        self.assertEqual({whole["stutters"][index] for index in outside}, {None})
        self.assertEqual({whole["stutter_lost_ms"][index] for index in outside}, {None})
        self.assertEqual({whole["stutters"][index] for index in range(20) if index not in outside}, {0})
        self.assertEqual([part["stutter_over_ms"] for part in whole["parts"]],
                         [None, 40.0, None, 40.0, None, 40.0, None])
        self.assertEqual(whole["notes"], ["warm lap: not measured"])
        # A window over the whole flight: the stretches of every part it touches.
        cut = advchart.candles(found, ("run",), 1.0, 4.5, 8.5)
        self.assertEqual((cut["s"], cut["part"]), ([4.0, 5.0, 6.0, 7.0, 8.0], [1, 2, 2, 2, 3]))
        self.assertEqual([(part["first"], part["count"]) for part in cut["parts"]],
                         [(0, 0), (0, 1), (1, 3), (4, 1), (5, 0), (5, 0), (5, 0)])
        no_pass = Spans.frames(self, [])
        alone = advchart.candles(no_pass, ("run",), 5.0)
        self.assertEqual(([part["kind"] for part in alone["parts"]], alone["n"], alone["stutters"]),
                         (["all"], [249, 250, 250, 251], [None] * 4))

    def test_a_lap_is_its_passes_and_what_lies_between(self):
        found = Spans.frames(self)
        lap = advchart.candles(found, ("lap", "measured"), 1.0)
        self.assertEqual((lap["scope"], lap["origin"], lap["span_s"]), ("lap", "lap_start", [0.0, 8.0]))
        self.assertEqual([(part["kind"], part["pass"], part["first"], part["count"]) for part in lap["parts"]],
                         [("pass", 2, 0, 3), ("between", None, 3, 2), ("pass", 3, 5, 3)])
        self.assertEqual((lap["s"], lap["n"]),
                         ([0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0], [49, 50, 51, 49, 51, 49, 50, 51]))
        self.assertEqual((lap["stutters"], lap["notes"], lap["frames"]), ([0, 0, 0, None, None, 0, 0, 0], [], 400))
        warm = advchart.candles(found, ("lap", "warm"), 1.0)
        self.assertEqual(([part["kind"] for part in warm["parts"]], warm["span_s"], warm["n"]),
                         (["pass"], [0.0, 3.0], [49, 50, 51]))

    def test_the_origin_of_the_whole_flight(self):
        found = Spans.frames(self)
        first = found.qpc[0]
        # The capture started half a second before the first frame: the seconds count from there.
        early = advchart.candles(found, ("run",), 1.0, capture_started=first - 5_000_000)
        self.assertEqual((early["origin"], early["span_s"], early["s"][0], early["parts"][0]["from_s"]),
                         ("capture_start", [0.0, 20.5], 0.5, 0.5))
        self.assertEqual((early["parts"][1]["from_s"], early["frames"]), (2.5, 1000))
        for given in (0, None, first + 5_000_000):
            with self.subTest(given=given):
                got = advchart.candles(found, ("run",), 1.0, capture_started=given)
                self.assertEqual((got["origin"], got["span_s"], got["s"][0]), ("first_frame", [0.0, 20.0], 0.0))
        single = advchart.frame_line(found, ("run",), 0.5, 0.56, capture_started=first - 5_000_000)
        self.assertEqual((single["origin"], single["t_s"]), ("capture_start", [0.52, 0.54, 0.56]))

    def test_the_warm_lap_is_marked(self):
        found = Spans.frames(self)
        marked = ["warm lap: not measured"]
        for scope, notes in ((("pass", 1), marked), (("pass", 2), []), (("lap", "warm"), marked),
                             (("lap", "measured"), []), (("run",), marked)):
            with self.subTest(scope=scope):
                self.assertEqual(advchart.candles(found, scope, 1.0)["notes"], notes)
                self.assertEqual(advchart.frame_line(found, scope, 0.0, 1.0)["notes"], notes)
        self.assertFalse(advchart.candles(found, ("pass", 1), 1.0)["parts"][0]["measured"])

    def test_the_time_lost_of_a_stretch(self):
        """The design's own zone: the maker's run in which shaders are built in zone 2 of the measured lap. Its
        stretch at second 21 holds the frame of 150 ms."""
        root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, root)
        run_id, build, spec, options = self.maker.specs()[2]
        self.assertEqual(run_id, "20261201T102000Z-alder-a")
        run_dir, _made = self.maker.write_run(root, run_id, build, spec, **options)
        found = advcache.frames_from(run_dir)
        entry = found.pass_entry(4)
        self.assertEqual((entry["zone"], entry["measured"], entry["frames"], entry["stutters"]), (2, True, 3742, 4))
        self.assertEqual(round(entry["median_ms"], 4), 15.6194)
        got = advchart.candles(found, ("pass", 4), 1.0)
        self.assertEqual((got["s"][21], got["n"][21], got["max_ms"][21], got["stutters"][21]), (21.0, 46, 150.0, 1))
        # What the stutter took beyond the pass's median, and the frames that ended in the second over one second.
        self.assertEqual((got["stutter_lost_ms"][21], got["fps"][21]), (134.381, 46.0))
        self.assertEqual(got["stutter_lost_ms"][21], round(150.0 - 15.6194, 3))
        self.assertEqual((got["n"][20:23], got["p50_ms"][20:23], got["mean_ms"][20:23]),
                         ([54, 46, 54], [18.564, 18.667, 18.587], [18.619, 21.529, 18.647]))
        self.assertEqual((got["step_s"], len(got["s"]), got["frames"], got["parts"][0]["stutter_over_ms"]),
                         (1.0, 60, 3742, 31.239))
        self.assertEqual(sum(got["stutters"]), 4)
        self.assertAlmostEqual(sum(got["stutter_lost_ms"]), entry["stutter_lost_ms"], places=2)
        self.assertEqual(sum(1 for value in got["fps"] if value is None), 0)

    def test_agrees_with_the_results_chart(self):
        fixture = os.path.join(TESTS, "fixtures", "series", "20261107T090000Z-alder-a")
        found = advcache.frames_from(fixture)
        for zone, number in ((1, 1), (2, 2)):
            with self.subTest(zone=zone):
                got = advchart.candles(found, ("pass", number), 1.0)
                chart = series.frame_buckets(fixture, zone, 6)
                self.assertEqual(got["frames"], chart["frames"])
                self.assertEqual(max(value for value in got["max_ms"] if value is not None),
                                 max(value for value in chart["max_ms"] if value is not None))
                self.assertEqual(got["usual"]["min_ms"], min(value for value in chart["min_ms"] if value is not None))
        one = advchart.candles(found, ("pass", 1), 1.0)
        self.assertEqual((one["frames"], max(one["max_ms"]), one["n"]), (237, 120.0, [39, 37, 40, 40, 40, 41]))

    def test_candles_of_a_long_zone_are_quick(self):
        """Counted, not timed: every stamp of the part asked for is looked at a few times (three today), whatever
        the step, so the work grows with the frames and not with their square. A clock would say the same on a
        quiet PC only."""

        class Counting:
            def __init__(self, stamps):
                self.stamps, self.looks = stamps, 0

            def __len__(self):
                return len(self.stamps)

            def __getitem__(self, index):
                self.looks += 1
                return self.stamps[index]

        found = self.long_pass(172.0, 83_333)         # 172 s at 120 frames a second
        frames_in_pass = found.pass_entry(1)["frames"]
        self.assertEqual(frames_in_pass, 20644)
        for scope, frames_asked in ((("pass", 1), frames_in_pass), (("run",), len(found.qpc) - 1)):
            for step_s in (1.0, 0.1, 60.0):
                with self.subTest(scope=scope, step_s=step_s):
                    counting = advcache.Frames(found.header, Counting(found.qpc), found.never)
                    got = advchart.candles(counting, scope, step_s)
                    self.assertEqual(got["frames"], frames_asked)
                    self.assertLessEqual(counting.qpc.looks, 5 * frames_asked + 500)
        counting = advcache.Frames(found.header, Counting(found.qpc), found.never)
        got = advchart.candles(counting, ("pass", 1), 0.05, 100.0, 101.0)
        self.assertEqual((len(got["s"]), got["frames"]), (20, 120))
        self.assertLessEqual(counting.qpc.looks, 5 * 120 + 500, "a window costs its own frames, not the pass's")
        counting = advcache.Frames(found.header, Counting(found.qpc), found.never)
        self.assertEqual(advchart.frame_line(counting, ("pass", 1), 100.0, 101.0)["frames"], 120)
        self.assertLessEqual(counting.qpc.looks, 5 * 120 + 500)


class SingleFrames(Made):
    def test_single_frames(self):
        found = self.flown(hitches={1: (40, 1_200_000)})
        got = advchart.frame_line(found, ("pass", 1), 1.0, 1.2)
        self.assertEqual(got, {
            "schema": "rbench-advanced-frames-1", "run": "made-in-memory", "scope": "pass", "origin": "pass_start",
            "from_s": 1.0, "to_s": 1.2, "frames": 5,
            "parts": [{"kind": "pass", "pass": 1, "zone": 1, "name": "island-road", "measured": True, "from_s": 0.0,
                       "to_s": 3.04, "stutter_over_ms": 50.0}],
            "t_s": [1.095, 1.12, 1.145, 1.17, 1.195], "ms": [120.0, 25.0, 25.0, 25.0, 25.0], "part": [0, 0, 0, 0, 0],
            "never_shown": [], "stutters": [0], "notes": []})
        json.dumps(got)
        # The frames whose present fell after from_s and not after to_s.
        self.assertEqual(advchart.frame_line(found, ("pass", 1), 0.5, 0.6)["t_s"], [0.525, 0.55, 0.575, 0.6])
        # Without ends: the whole pass, every frame its figures count.
        whole = advchart.frame_line(found, ("pass", 1), None, None)
        self.assertEqual((whole["frames"], whole["from_s"], whole["to_s"], whole["stutters"]), (117, 0.0, 3.04, [39]))
        self.assertEqual(advchart.frame_line(found, ("pass", 1), 3.03, 9.0)["frames"], 0)
        with self.assertRaises(advchart.UsageError) as raised:
            advchart.frame_line(found, ("pass", 1), 1.2, 1.0)
        self.assertEqual(str(raised.exception), "to_s must be later than from_s")
        with self.assertRaises(advchart.NotFound) as raised:
            advchart.frame_line(found, ("pass", 9), 0.0, 1.0)
        self.assertEqual(str(raised.exception), "This run has no pass 9.")

    def test_single_frames_of_several_parts(self):
        found = Spans.frames(self)
        got = advchart.frame_line(found, ("run",), 1.95, 2.05)
        self.assertEqual((got["t_s"], got["part"], got["ms"]),
                         ([1.96, 1.98, 2.0, 2.02, 2.04], [0, 0, 0, 1, 1], [20.0] * 5))
        self.assertEqual(len(got["parts"]), 7)
        self.assertEqual((got["parts"][0]["stutter_over_ms"], got["parts"][1]["stutter_over_ms"]), (None, 40.0))

    def test_too_many_single_frames(self):
        found = self.long_pass(172.0, 83_333)
        with self.assertRaises(advchart.UsageError) as raised:
            advchart.frame_line(found, ("pass", 1), None, None)
        self.assertEqual(str(raised.exception), "This window holds 20644 frames. Single frames are shown for at most "
                                                "6000: choose a shorter part of the flight.")
        self.assertEqual(advchart.frame_line(found, ("pass", 1), 0.0, 50.0)["frames"], advchart.MAX_FRAMES)
        with self.assertRaises(advchart.UsageError) as raised:
            advchart.frame_line(found, ("pass", 1), 0.0, 50.01)
        self.assertIn("This window holds 6001 frames.", str(raised.exception))

    def test_stutters_and_frames_never_shown_are_pointed_at(self):
        start = test_analyse.window_of(1, 3.0)[0]
        unseen = {start + 500_000, start + 11_950_000, start + 12_200_000}        # presents at 0.05, 1.195 and 1.22 s
        found = self.flown(hitches={1: (40, 1_200_000)}, never=unseen)
        got = advchart.frame_line(found, ("pass", 1), 1.0, 1.25)
        self.assertEqual((got["t_s"], got["ms"]), ([1.095, 1.12, 1.145, 1.17, 1.195, 1.22, 1.245],
                                                    [120.0] + [25.0] * 6))
        self.assertEqual((got["stutters"], got["never_shown"]), ([0], [4, 5]), "places in the lists")
        one = advchart.candles(found, ("pass", 1), 1.0)
        self.assertEqual((one["never_shown"], one["stutters"]), ([1, 2, 0], [0, 1, 0]))
        self.assertEqual(found.pass_entry(1)["never_shown"], 3)
        # The first present of a pass's window belongs to no frame of the pass. A pass counts presents, as
        # results.json does; its stretches count frames. The present on the start mark ended the frame during
        # which the flight began, and that frame is counted with the time before it: pass 1, stretches 0, whole
        # flight 1.
        found = self.flown(never={start})
        self.assertEqual(found.pass_entry(1)["never_shown"], 1)
        self.assertEqual(sum(advchart.candles(found, ("pass", 1), 1.0)["never_shown"]), 0)
        self.assertEqual(advchart.frame_line(found, ("pass", 1), None, None)["never_shown"], [])
        whole = advchart.candles(found, ("run",), 1.0)
        self.assertEqual(sum(whole["never_shown"]), 1)
        before = whole["parts"][0]
        self.assertEqual((before["kind"], whole["never_shown"][before["first"] + before["count"] - 1]), ("before", 1))


class Overlay(Made):
    PASSED = {"track": "pass", "timing": "pass"}

    def of(self, *made, **keywords):
        runs = [{"id": "run-%s" % "abcde"[index], "frames": frames, "camera": self.PASSED}
                for index, frames in enumerate(made)]
        return advchart.overlay(runs, keywords.pop("zone", 1), **keywords)

    def flat(self, seconds=8.0, frame_ms=25):
        return self.paced([(frame_ms, seconds)])

    def test_two_runs_on_one_grid(self):
        got = self.of(self.flown(steps=(250_000, 250_000)), self.flown(steps=(200_000, 200_000)), step_s=1.0)
        self.assertEqual(sorted(got), sorted(
            ["schema", "zone", "name", "lap", "step_s", "steps_s", "difference_step_s", "base", "runs", "differences",
             "only_one_stuttered", "place", "notes"]))
        self.assertEqual((got["schema"], got["zone"], got["name"], got["lap"], got["base"]),
                         ("rbench-advanced-overlay-1", 1, "island-road", "measured", "A"))
        self.assertEqual((got["step_s"], got["difference_step_s"], got["steps_s"]),
                         (1.0, 1.0, list(advchart.LADDER_S)))
        self.assertEqual([(run["label"], run["id"], run["base"], run["pass"], run["duration_s"], run["left_out"])
                          for run in got["runs"]],
                         [("A", "run-a", True, 1, 3.04, None), ("B", "run-b", False, 1, 3.04, None)])
        for run, frame_ms, counts in zip(got["runs"], (25.0, 20.0), ([39, 40, 42], [49, 50, 53])):
            self.assertEqual(sorted(run), sorted(
                ["label", "id", "base", "pass", "duration_s", "left_out", "verdict", "status", "against_base",
                 "place", "candles", "stutter_over_ms", "usual"]))
            self.assertEqual(sorted(run["candles"]), sorted(name for name in advchart.CANDLE_LISTS if name != "part"))
            self.assertEqual((run["candles"]["s"], run["candles"]["n"], run["candles"]["p50_ms"]),
                             ([0.0, 1.0, 2.0], counts, [frame_ms] * 3))
            self.assertEqual((run["stutter_over_ms"], run["usual"]["p50_ms"]), (2 * frame_ms, frame_ms))
            self.assertEqual(run["place"], {"known": True, "track": "pass", "timing": "pass", "text": ""})
        self.assertEqual(got["differences"], [{
            "label": "B", "against": "A", "step_s": 1.0, "usual_diff_ms": -5.0, "spread_ms": 0.0,
            "stands_out_over_ms": 0.75, "s": [0.0, 1.0, 2.0], "diff_ms": [-5.0, -5.0, -5.0],
            "diff_pct": [-20.0, -20.0, -20.0], "unusual": [], "unusual_more": 0}])
        self.assertEqual((got["only_one_stuttered"], got["notes"]), ([], []))
        self.assertEqual(got["place"], {"tolerance_s": 0.5, "text": "The same second is about the same place on the "
                                                                    "route in every run: to within half a second."})
        json.dumps(got)
        # The other way round: the base is the second run asked for.
        turned = self.of(self.flown(steps=(250_000, 250_000)), self.flown(steps=(200_000, 200_000)), step_s=1.0,
                         base=1)
        self.assertEqual((turned["base"], [run["base"] for run in turned["runs"]]), ("B", [False, True]))
        self.assertEqual([(item["label"], item["against"], item["diff_ms"], item["diff_pct"], item["usual_diff_ms"],
                           item["stands_out_over_ms"]) for item in turned["differences"]],
                         [("A", "B", [5.0, 5.0, 5.0], [25.0, 25.0, 25.0], 5.0, 0.6)])
        # One run alone: nothing to set it against.
        alone = self.of(self.flown(), zone=2)
        self.assertEqual((alone["zone"], alone["name"], alone["differences"], len(alone["runs"])),
                         (2, "downtown", [], 1))

    def test_the_stretch_that_stands_out(self):
        # The second run is slower from second 1 to 3 only: frames of 40 ms where the base has 25.
        got = self.of(self.flat(6.0), self.paced([(25, 1.0), (40, 2.0), (25, 3.0)]), step_s=1.0)
        found = got["differences"][0]
        self.assertEqual((found["diff_ms"], found["diff_pct"]), ([0.0, 15.0, 15.0, 0.0, 0.0, 0.0],
                                                                  [0.0, 60.0, 60.0, 0.0, 0.0, 0.0]))
        # The usual difference is 0 and so is the usual distance from it: the limit is 3 % of the base's 25 ms.
        self.assertEqual((found["usual_diff_ms"], found["spread_ms"], found["stands_out_over_ms"]), (0.0, 0.0, 0.75))
        self.assertEqual(found["unusual"], [{
            "from_s": 1.0, "to_s": 3.0, "stretches": 2, "s": 1.0, "len_s": 1.0, "base_ms": 25.0, "ms": 40.0,
            "diff_ms": 15.0, "diff_pct": 60.0, "word": "slower", "stands_out_ms": 15.0}])
        self.assertEqual(found["unusual_more"], 0)
        # A row's figures are those of its stretch that stands out most: here the third second of three.
        got = self.of(self.flat(10.0), self.paced([(25, 1.0), (40, 2.0), (50, 1.0), (25, 6.0)]), step_s=1.0)
        row, = got["differences"][0]["unusual"]
        self.assertEqual((row["from_s"], row["to_s"], row["stretches"], row["s"], row["ms"], row["diff_ms"],
                          row["stands_out_ms"]), (1.0, 4.0, 3, 3.0, 50.0, 25.0, 25.0))
        # A row that reaches the end of the flight ends where the base's last stretch ends.
        got = self.of(self.flat(4.0), self.paced([(25, 3.0), (40, 1.0)]), step_s=1.0)
        row, = got["differences"][0]["unusual"]
        self.assertEqual((row["from_s"], row["to_s"], row["stretches"], row["len_s"]), (3.0, 4.04, 1, 1.04))
        # Differences of -2, -1, 1 and 2 ms: the usual one is 0 (the median of an even count is the mean of the
        # middle two), the usual distance from it 1.5 ms. Five times that is the limit, and nothing stands out.
        got = self.of(self.flat(4.0, 20), self.paced([(18, 0.99), (19, 1.007), (21, 1.008), (22, 0.99)]), step_s=1.0)
        found = got["differences"][0]
        self.assertEqual(found["diff_ms"], [-2.0, -1.0, 1.0, 2.0])
        self.assertEqual((found["usual_diff_ms"], found["spread_ms"], found["stands_out_over_ms"]), (0.0, 1.5, 7.5))
        self.assertEqual((found["unusual"], found["unusual_more"]), ([], 0))

    def test_steady_noise_has_no_row(self):
        # A run that wobbles around the base by a fifth of a millisecond, second by second, and one that is slower
        # by 4 ms everywhere: neither has a second that stands out.
        wobble = self.paced([(25.2, 1.008), (25, 1.0), (24.8, 0.992)] * 4)      # 40 frames each, 12 s together
        steady = self.paced([(29, 12.006)])
        got = self.of(self.flat(12.0), wobble, steady, step_s=1.0)
        first, second = got["differences"]
        self.assertEqual(first["diff_ms"][:4], [0.2, 0.0, -0.2, 0.2])
        self.assertEqual((first["usual_diff_ms"], first["spread_ms"], first["stands_out_over_ms"]), (0.0, 0.2, 1.0))
        self.assertEqual((second["usual_diff_ms"], second["spread_ms"], second["stands_out_over_ms"]),
                         (4.0, 0.0, 0.75))
        self.assertEqual(set(second["diff_ms"]), {4.0})
        for found in (first, second):
            self.assertEqual((found["unusual"], found["unusual_more"]), ([], 0))
        # Where every other second is the same, the limit is 3 % of the base's median frame time (0.75 of 25 ms): one
        # second slower by 0.5 ms does not stand out, one slower by 1 ms does.
        slight = self.of(self.flat(), self.paced([(25, 2.0), (25.5, 1.02), (25, 5.0)]), step_s=1.0)["differences"][0]
        self.assertEqual((slight["diff_ms"][2], slight["stands_out_over_ms"], slight["unusual"]), (0.5, 0.75, []))
        more = self.of(self.flat(), self.paced([(25, 2.0), (26, 1.014), (25, 5.0)]), step_s=1.0)["differences"][0]
        self.assertEqual((more["diff_ms"][2], more["stands_out_over_ms"]), (1.0, 0.75))
        self.assertEqual([(row["from_s"], row["to_s"], row["diff_ms"], row["diff_pct"]) for row in more["unusual"]],
                         [(2.0, 3.0, 1.0, 4.0)])
        # A second that is slower by the limit itself does not stand out: it has to be above it.
        edge = self.of(self.flat(), self.paced([(25, 2.0), (25.75, 1.03), (25, 5.0)]), step_s=1.0)["differences"][0]
        self.assertEqual((edge["diff_ms"][2], edge["stands_out_over_ms"], edge["unusual"]), (0.75, 0.75, []))

    def test_neighbours_that_point_the_other_way_are_two_rows(self):
        # Second 2 is slower by 15 ms, second 3 faster by 12.5 ms: side by side, and two rows.
        got = self.of(self.flat(), self.paced([(25, 2.0), (40, 1.0), (12.5, 1.0), (25, 4.0)]), step_s=1.0)
        rows = got["differences"][0]["unusual"]
        self.assertEqual([(row["from_s"], row["to_s"], row["stretches"], row["word"], row["diff_ms"])
                          for row in rows], [(2.0, 3.0, 1, "slower", 15.0), (3.0, 4.0, 1, "faster", -12.5)])
        # Usually faster by 5 ms; second 2 is slower by 1 ms, second 3 faster by 1 ms. Both lie on the same side of
        # the usual difference, but one row would have to say "slower" and "faster" at once.
        got = self.of(self.flat(), self.paced([(20, 2.0), (26, 1.014), (24, 0.984), (20, 4.0)]), step_s=1.0)
        found = got["differences"][0]
        self.assertEqual((found["usual_diff_ms"], found["diff_ms"][2:4]), (-5.0, [1.0, -1.0]))
        self.assertEqual([(row["from_s"], row["to_s"], row["word"], row["diff_ms"], row["stands_out_ms"])
                          for row in found["unusual"]],
                         [(2.0, 3.0, "slower", 1.0, 6.0), (3.0, 4.0, "faster", -1.0, 4.0)])
        # A second in which one of the two has no frame lies between: nothing joins across it.
        other = self.paced([(25, 2.0), (40, 1.0), (2000, 2.0), (40, 1.0), (25, 2.0)])
        got = self.of(self.flat(), other, step_s=1.0)
        found = got["differences"][0]
        self.assertEqual(found["diff_ms"], [0.0, 0.0, 15.0, 15.0, None, 15.0, 0.0, 0.0])
        self.assertEqual(found["diff_pct"][4], None)
        self.assertEqual([(row["from_s"], row["to_s"], row["stretches"]) for row in found["unusual"]],
                         [(2.0, 4.0, 2), (5.0, 6.0, 1)])

    def test_at_most_eight_rows_and_how_many_more(self):
        # Eleven seconds stand out, each alone. The eight that stand out most are listed, in time order; of those
        # that stand out alike (three by 15 ms, of which two fit) the earlier ones.
        odd = {1: 40, 3: 50, 5: 100, 7: 125, 9: 200, 11: 250, 13: 20, 15: 40, 17: 12.5, 19: 10, 21: 50}
        other = self.paced([(odd.get(second, 25), 1.0) for second in range(24)])
        got = self.of(self.flat(24.0), other, step_s=1.0)
        found = got["differences"][0]
        self.assertEqual((found["usual_diff_ms"], found["spread_ms"], found["stands_out_over_ms"]), (0.0, 0.0, 0.75))
        self.assertEqual([found["diff_ms"][second] for second in sorted(odd)],
                         [15.0, 25.0, 75.0, 100.0, 175.0, 225.0, -5.0, 15.0, -12.5, -15.0, 25.0])
        self.assertEqual(len(found["unusual"]), advchart.UNUSUAL)
        self.assertEqual([(row["from_s"], row["stands_out_ms"], row["word"]) for row in found["unusual"]],
                         [(1.0, 15.0, "slower"), (3.0, 25.0, "slower"), (5.0, 75.0, "slower"), (7.0, 100.0, "slower"),
                          (9.0, 175.0, "slower"), (11.0, 225.0, "slower"), (15.0, 15.0, "slower"),
                          (21.0, 25.0, "slower")])
        self.assertEqual(found["unusual_more"], 3)
        self.assertEqual({row["stretches"] for row in found["unusual"]}, {1})

    def test_a_run_of_another_length_is_left_out(self):
        base, half, near = self.flat(6.0), self.flat(3.0), self.paced([(25, 6.5)])
        got = self.of(base, half, near, step_s=1.0)
        self.assertEqual([run["left_out"] for run in got["runs"]], [
            None, "This run's flight of zone 1 lasted 3.0 s, the base run's 6.0 s: they were not flown at the same "
                  "speed, so the same second is not the same place.", None])
        left = got["runs"][1]
        self.assertEqual((left["pass"], left["duration_s"], left["candles"], left["place"], left["usual"],
                          left["stutter_over_ms"]), (1, 3.04, None, None, None, None))
        self.assertEqual([item["label"] for item in got["differences"]], ["C"], "labels stay with the order asked")
        # Half a second longer is the same flight: its seventh stretch has no partner on the base's grid.
        longer = got["runs"][2]
        self.assertEqual((longer["duration_s"], len(longer["candles"]["s"]), len(got["differences"][0]["s"])),
                         (6.54, 7, 6))
        # A whole second longer is still the same flight (the limit itself is allowed), a little more is not.
        got = self.of(base, self.paced([(25, 7.0)]), self.paced([(25, 7.1)]), step_s=1.0)
        self.assertEqual([(run["duration_s"], run["left_out"] is None) for run in got["runs"]],
                         [(6.04, True), (7.04, True), (7.14, False)])
        self.assertEqual(advchart.LENGTH_TOLERANCE_S, 1.0)

    def test_a_run_that_did_not_fly_the_zone_is_left_out(self):
        both, only_one = self.flown(), self.flown(zones=test_analyse.DEFAULT_ZONES[:1])
        got = self.of(both, only_one, zone=2, step_s=1.0)
        self.assertEqual([run["left_out"] for run in got["runs"]],
                         [None, "This run did not fly zone 2 in its measured lap."])
        self.assertEqual((got["runs"][1]["pass"], got["runs"][1]["duration_s"], got["differences"]), (None, None, []))
        for zone, lap, sentence in ((9, "measured", "The base run did not fly zone 9 in its measured lap."),
                                    (1, "warm", "The base run did not fly zone 1 in its warm lap."),
                                    (2, "measured", "The base run did not fly zone 2 in its measured lap.")):
            with self.assertRaises(advchart.NotFound) as raised:
                self.of(only_one, both, zone=zone, lap=lap)
            self.assertEqual(str(raised.exception), sentence)
        # The warm lap can be laid over too, and is said to be what it is.
        warm = self.of(self.flown(warm=True), self.flown(warm=True, zones=test_analyse.DEFAULT_ZONES[:1]), zone=2,
                       lap="warm", step_s=1.0)
        self.assertEqual((warm["lap"], warm["notes"], warm["runs"][0]["pass"], warm["runs"][1]["left_out"]),
                         ("warm", ["warm lap: not measured"], 2, "This run did not fly zone 2 in its warm lap."))
        self.assertEqual(advchart.pass_of_zone(both, 2)["pass"], 2)
        self.assertEqual(advchart.pass_of_zone(self.flown(warm=True), "1", "warm")["pass"], 1)
        self.assertIsNone(advchart.pass_of_zone(both, 2, "warm"))

    def test_the_difference_is_never_finer_than_a_second(self):
        a, b = self.flat(6.0), self.flat(6.0, 20)
        fine = self.of(a, b, step_s=0.25)
        self.assertEqual((fine["step_s"], fine["difference_step_s"], len(fine["runs"][0]["candles"]["s"])),
                         (0.25, 1.0, 24))
        found = fine["differences"][0]
        self.assertEqual((found["step_s"], found["s"], found["diff_ms"]),
                         (1.0, [0.0, 1.0, 2.0, 3.0, 4.0, 5.0], [-5.0] * 6))
        coarse = self.of(a, b, step_s=5.0)
        self.assertEqual((coarse["step_s"], coarse["difference_step_s"], coarse["differences"][0]["s"]),
                         (5.0, 5.0, [0.0]))
        # No step asked: the shortest that gives at most the candles wanted for the base run's flight.
        chosen = self.of(a, b)
        self.assertEqual((chosen["step_s"], chosen["difference_step_s"], len(chosen["runs"][1]["candles"]["s"])),
                         (0.05, 1.0, 121))
        self.assertEqual(self.of(a, b, want=7)["step_s"], 1.0)
        # A window: the runs' candles and their differences are those of the window.
        cut = self.of(a, b, step_s=1.0, from_s=2.0, to_s=4.0)
        self.assertEqual((cut["runs"][1]["candles"]["s"], cut["differences"][0]["s"]), ([2.0, 3.0], [2.0, 3.0]))
        with self.assertRaises(advchart.UsageError):
            self.of(a, b, step_s=3.0)

    def test_camera_checks_that_did_not_pass_are_said(self):
        sentence = ("The camera checks of this flight did not pass or could not be decided, so it is not proven that "
                    "the same second is the same place.")
        cameras = [self.PASSED, None, {"track": "pass", "timing": "warn"}, {"track": "unknown", "timing": "pass"}]
        runs = [{"id": "run-%d" % index, "frames": self.flat(3.0), "camera": camera}
                for index, camera in enumerate(cameras)]
        got = advchart.overlay(runs, 1, step_s=1.0)
        self.assertEqual([run["place"] for run in got["runs"]], [
            {"known": True, "track": "pass", "timing": "pass", "text": ""},
            {"known": False, "track": None, "timing": None, "text": sentence},
            {"known": False, "track": "pass", "timing": "warn", "text": sentence},
            {"known": False, "track": "unknown", "timing": "pass", "text": sentence}])
        self.assertEqual(len(got["differences"]), 3, "a run whose place is not proven is drawn all the same")
        # While one run on the chart has a proven place the chart's own sentence is the route's, and each of the
        # other runs carries its own. When none has, that sentence would be true of nothing there: the chart says so.
        route = "The same second is about the same place on the route in every run: to within half a second."
        self.assertEqual(got["place"], {"tolerance_s": 0.5, "text": route})
        got = advchart.overlay(runs[1:], 1, step_s=1.0)
        self.assertEqual(got["place"]["text"], "It is not proven that the same second is the same place in these "
                                               "runs: their camera checks did not pass or could not be decided.")
        self.assertEqual({run["place"]["text"] for run in got["runs"]}, {sentence})
        # A timed run is played by hand: it has no route and no camera checks, and says so in its own words.
        played = "A timed run is played by hand, so the same second is not the same place as in another run."
        timed = [{"id": "timed-%d" % index, "frames": self.flat(3.0), "camera": None, "mode": "timed"}
                 for index in range(2)]
        got = advchart.overlay(timed, 1, step_s=1.0)
        self.assertEqual([run["place"] for run in got["runs"]],
                         [{"known": False, "track": None, "timing": None, "text": played}] * 2)
        self.assertEqual(got["place"]["text"], "These are timed runs, played by hand: the same second is not the same "
                                               "place in them.")
        # Even with checks that say "pass" a timed run has no place on a route; beside a flight whose place is
        # proven the route's sentence stands, beside one whose place is not the chart says that none is.
        mixed = advchart.overlay([dict(timed[0], camera=self.PASSED), runs[0]], 1, step_s=1.0)
        self.assertEqual(([run["place"]["text"] for run in mixed["runs"]], mixed["place"]["text"]),
                         ([played, ""], route))
        mixed = advchart.overlay([timed[0], runs[1]], 1, step_s=1.0)
        self.assertTrue(mixed["place"]["text"].startswith("It is not proven that the same second"))
        # One run alone on the chart: its own sentence is the chart's.
        self.assertEqual(advchart.overlay(timed[:1], 1, step_s=1.0)["place"]["text"], played)
        self.assertEqual(advchart.overlay(runs[1:2], 1, step_s=1.0)["place"]["text"], sentence)
        # A run that is left out says nothing of the chart: one flight alone, its place proven.
        alone = advchart.overlay([runs[0], dict(timed[0], frames=self.flat(6.0))], 1, step_s=1.0)
        self.assertEqual((alone["runs"][1]["place"], alone["place"]["text"]), (None, route))

    def test_five_runs_are_refused(self):
        made = self.flat(3.0)
        with self.assertRaises(advchart.UsageError) as raised:
            self.of(made, made, made, made, made)
        self.assertEqual(str(raised.exception), "At most 4 runs can be laid over each other, not 5.")
        self.assertEqual([run["label"] for run in self.of(made, made, made, made, step_s=1.0)["runs"]], list("ABCD"))
        for keywords, sentence in (({"base": 2}, "base must be one of the runs"), ({"base": -1}, "base must be one of "
                                   "the runs"), ({"lap": "cold"}, "lap must be warm or measured")):
            with self.assertRaises(advchart.UsageError) as raised:
                self.of(made, made, **keywords)
            self.assertEqual(str(raised.exception), sentence)
        with self.assertRaises(advchart.UsageError):
            advchart.overlay([], 1)

    def test_what_is_said_of_a_run_is_handed_through(self):
        said = {"marked": True, "why": ["Compare would not rank these two together. They differ in: preset."]}
        runs = [{"id": "base", "frames": self.flat(3.0), "camera": self.PASSED, "verdict": "valid_with_warnings",
                 "status": "complete", "against_base": {"marked": False, "why": []}},
                {"id": "other", "frames": self.flat(3.0, 20), "camera": self.PASSED, "verdict": "invalid",
                 "status": "failed", "against_base": said},
                {"id": "left out", "frames": self.flat(9.0), "camera": None, "verdict": "valid", "status": "complete",
                 "against_base": said},
                {"id": "old caller", "frames": self.flat(3.0), "camera": None}]
        got = advchart.overlay(runs, 1, step_s=1.0)
        self.assertEqual([(run["verdict"], run["status"], run["against_base"]) for run in got["runs"]], [
            ("valid_with_warnings", "complete", {"marked": False, "why": []}), ("invalid", "failed", said),
            ("valid", "complete", said), (None, None, {"marked": False, "why": []})])
        self.assertIsNotNone(got["runs"][2]["left_out"], "a run that is left out keeps what is said of it")
        # What is said changes no figure: the invalid run is drawn and set against the base like any other.
        self.assertEqual(got["differences"][0]["diff_ms"], [-5.0, -5.0, -5.0])

    def test_stutters_only_one_of_them_had(self):
        base = self.paced([(25, 2.0), (25, 0.5), (200, 0.2), (25, 0.3), (25, 2.0), (25, 0.5), (200, 0.2), (25, 2.3)])
        other = self.paced([(25, 4.0), (25, 0.5), (200, 0.4), (25, 0.1), (25, 0.5), (200, 0.2), (25, 2.3)])
        third = self.flat()
        got = self.of(base, other, third, step_s=1.0)
        self.assertEqual([run["candles"]["stutters"] for run in got["runs"]],
                         [[0, 0, 1, 0, 0, 1, 0, 0], [0, 0, 0, 0, 2, 1, 0, 0], [0] * 8])
        # Second 2: only the base. Second 4: only B. Second 5: A and B both, so only against C is it one of two. A
        # stretch of the base run stands once, however many runs it is set against.
        self.assertEqual(got["only_one_stuttered"], [
            {"s": 2.0, "len_s": 1.0, "label": "A", "stutters": 1},
            {"s": 4.0, "len_s": 1.0, "label": "B", "stutters": 2},
            {"s": 5.0, "len_s": 1.0, "label": "A", "stutters": 1}])
        # Never more than ONLY_ONE_KEPT, the earliest.
        many = self.paced([(25, 0.5), (200, 0.2), (25, 0.3)] * 20)
        got = self.of(self.flat(20.0), many, step_s=1.0)
        self.assertEqual([item["s"] for item in got["only_one_stuttered"]],
                         [float(second) for second in range(advchart.ONLY_ONE_KEPT)])
        self.assertEqual({item["label"] for item in got["only_one_stuttered"]}, {"B"})


if __name__ == "__main__":
    unittest.main()
