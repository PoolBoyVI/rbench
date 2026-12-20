# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.series: the frame-time buckets and the histogram of the Results screen (WP-R acceptance 5).

The fixture tests/fixtures/series/20261107T090000Z-alder-a is written by make_fixture.py beside it: zone 1 is 6 s
with a present every 25 ms and one frame of 120 ms, zone 2 is 3 s with one every 40 ms and one frame of 150 ms.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import json
import shutil
import tempfile
import unittest

from rbench import analyse, series  # noqa: E402

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "series", "20261107T090000Z-alder-a")


class Buckets(unittest.TestCase):

    def test_zone_one_in_48_buckets(self):
        data = series.frame_buckets(FIXTURE, 1, 48)
        self.assertEqual(data["schema"], "rbench-frames-1")
        self.assertEqual((data["zone"], data["name"], data["buckets"]), (1, "island-road", 48))
        self.assertAlmostEqual(data["duration_s"], 6.04, places=2)
        self.assertAlmostEqual(data["bucket_s"] * 48, data["duration_s"], places=3)
        for key in ("min_ms", "mean_ms", "max_ms"):
            self.assertEqual(len(data[key]), 48, key)
        for low, mean, high in zip(data["min_ms"], data["mean_ms"], data["max_ms"]):
            self.assertIsNotNone(mean)
            self.assertLessEqual(low, mean)
            self.assertLessEqual(mean, high)
        self.assertEqual(data["frames"], 237)
        # Every frame is 25 ms but the one of 120 ms (and the short one after it, which keeps the clock).
        self.assertEqual(max(data["max_ms"]), 120.0)
        self.assertEqual(sorted(set(data["max_ms"]))[-2], 25.0)
        self.assertEqual(data["spikes"], [{"t_s": 1.095, "ms": 120.0}])
        self.assertEqual(data["spike_ms"], 62.5)
        spike_bucket = int(1.095 / data["bucket_s"])
        self.assertEqual(data["max_ms"][spike_bucket], 120.0)

    def test_zone_two_and_its_spike(self):
        data = series.frame_buckets(FIXTURE, "2", 12)
        self.assertEqual((data["zone"], data["name"]), (2, "downtown"))
        self.assertEqual(len(data["spikes"]), 1)
        self.assertEqual(data["spikes"][0]["ms"], 150.0)
        self.assertEqual(data["spike_ms"], 100.0)     # 2.5 x the zone's median of 40 ms
        self.assertEqual(sum(1 for value in data["max_ms"] if value == 150.0), 1)

    def test_more_buckets_than_frames_leave_empty_slices(self):
        data = series.frame_buckets(FIXTURE, 2, 1000)
        self.assertEqual(len(data["mean_ms"]), 1000)
        empty = [index for index, value in enumerate(data["mean_ms"]) if value is None]
        self.assertTrue(empty)
        for index in empty:
            self.assertIsNone(data["min_ms"][index])
            self.assertIsNone(data["max_ms"][index])
        self.assertEqual(sum(1 for value in data["mean_ms"] if value is not None), data["frames"])

    def test_the_bucket_count_is_bounded(self):
        self.assertEqual(series.frame_buckets(FIXTURE, 1, 0)["buckets"], 1)
        self.assertEqual(series.frame_buckets(FIXTURE, 1, 10 ** 9)["buckets"], series.MAX_BUCKETS)
        one = series.frame_buckets(FIXTURE, 1, 1)
        self.assertEqual(one["max_ms"], [120.0])
        with self.assertRaises(series.SeriesError):
            series.frame_buckets(FIXTURE, 1, "many")

    def test_the_figures_agree_with_the_analysis(self):
        # With results.json (written by analyse) the windows come from its window_qpc; the buckets stay the same.
        root = tempfile.mkdtemp(prefix="rbench-series-")
        self.addCleanup(shutil.rmtree, root, True)
        copy = os.path.join(root, os.path.basename(FIXTURE))
        shutil.copytree(FIXTURE, copy)
        before = series.frame_buckets(copy, 1, 48)
        results = analyse.analyse_run(copy)
        with open(os.path.join(copy, "results.json"), "w", encoding="utf-8") as handle:
            json.dump(results, handle)
        after = series.frame_buckets(copy, 1, 48)
        self.assertEqual(after, before)
        zone = next(item for item in results["zones"] if item["zone"] == 1)
        self.assertEqual(after["frames"], zone["samples"])
        self.assertEqual(max(after["max_ms"]), zone["worst_frame_ms"])
        # The buckets' frame times add up to the time the zone's frames cover, which gives its mean frame rate.
        counts = series.histogram(copy, zone=1, bin_ms=0.5, max_ms=200)["counts"]
        self.assertEqual(sum(counts), zone["samples"])
        covered_ms = 25.0 * (zone["samples"] - 2) + 120.0 + after["min_ms"][int(1.095 / after["bucket_s"])]
        self.assertAlmostEqual(zone["fps_mean"], 1000.0 * zone["samples"] / covered_ms, places=6)

    def test_missing_zone_or_frames(self):
        with self.assertRaises(series.SeriesError):
            series.frame_buckets(FIXTURE, 3)
        root = tempfile.mkdtemp(prefix="rbench-series-")
        self.addCleanup(shutil.rmtree, root, True)
        with self.assertRaises(series.SeriesError):
            series.frame_buckets(root, 1)
        copy = os.path.join(root, "no-capture")
        shutil.copytree(FIXTURE, copy)
        os.remove(os.path.join(copy, "presentmon-frames.csv"))
        with self.assertRaises(series.SeriesError):
            series.frame_buckets(copy, 1)


class Histogram(unittest.TestCase):

    def test_all_zones(self):
        data = series.histogram(FIXTURE)
        self.assertEqual(data["schema"], "rbench-histogram-1")
        self.assertIsNone(data["zone"])
        self.assertEqual(len(data["counts"]), 81)
        self.assertEqual(sum(data["counts"]), data["frames"])
        self.assertEqual(data["frames"], series.frame_buckets(FIXTURE, 1)["frames"]
                         + series.frame_buckets(FIXTURE, 2)["frames"])
        self.assertEqual(data["counts"][-1], 2)          # the frames of 120 and 150 ms are beyond 80 ms
        self.assertGreater(data["counts"][25], 200)
        self.assertGreater(data["counts"][40], 60)

    def test_one_zone_and_other_bins(self):
        data = series.histogram(FIXTURE, zone=2, bin_ms=10, max_ms=200)
        self.assertEqual(data["zone"], 2)
        self.assertEqual(len(data["counts"]), 21)
        self.assertEqual(data["counts"][15], 1)
        self.assertEqual(data["counts"][-1], 0)
        self.assertEqual(data["frames"], series.frame_buckets(FIXTURE, 2)["frames"])

    def test_bad_arguments(self):
        for options in ({"bin_ms": 0}, {"max_ms": -1}, {"bin_ms": "x"}, {"bin_ms": 0.001, "max_ms": 100}):
            with self.assertRaises(series.SeriesError, msg=str(options)):
                series.histogram(FIXTURE, **options)
        with self.assertRaises(series.SeriesError):
            series.histogram(FIXTURE, zone=7)


class Fixture(unittest.TestCase):

    def test_the_fixture_is_what_its_generator_writes(self):
        spec = importlib.util.spec_from_file_location(
            "rbench_series_fixture", os.path.join(os.path.dirname(FIXTURE), "make_fixture.py"))
        make_fixture = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(make_fixture)
        root = tempfile.mkdtemp(prefix="rbench-series-")
        self.addCleanup(shutil.rmtree, root, True)
        written = make_fixture.write(root)
        for name in sorted(os.listdir(FIXTURE)):
            with open(os.path.join(FIXTURE, name), "rb") as one, open(os.path.join(written, name), "rb") as two:
                self.assertEqual(one.read(), two.read(), name)


if __name__ == "__main__":
    unittest.main()
