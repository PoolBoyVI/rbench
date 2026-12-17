# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import csv
import json
import random
import re
import shutil
import tempfile
import unittest

from rbench import analyse, frames, scenario, stats

HZ = 10_000_000
GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "golden")
REAL_DATA = "RBENCH_REAL_DATA"


def stamps_from(start, frametimes_ticks):
    out = [start]
    for ticks in frametimes_ticks:
        out.append(out[-1] + ticks)
    return out


class NearestRank(unittest.TestCase):
    def test_ties_and_no_interpolation(self):
        values = [10.0, 10.0, 20.0, 20.0]
        self.assertEqual(stats.nearest_rank(values, 0.25), 10.0)    # ceil(1.0) = 1st
        self.assertEqual(stats.nearest_rank(values, 0.5), 10.0)     # ceil(2.0) = 2nd, not the mean 15
        self.assertEqual(stats.nearest_rank(values, 0.51), 20.0)    # ceil(2.04) = 3rd
        self.assertEqual(stats.nearest_rank(values, 0.75), 20.0)    # ceil(3.0) = 3rd
        self.assertEqual(stats.nearest_rank(values, 0.999), 20.0)   # ceil(3.996) = 4th

    def test_rank_stays_inside_the_list(self):
        self.assertEqual(stats.nearest_rank([1.0, 2.0, 3.0], 0.0), 1.0)
        self.assertEqual(stats.nearest_rank([1.0, 2.0, 3.0], 1.0), 3.0)
        self.assertEqual(stats.nearest_rank([7.5], 0.5), 7.5)
        self.assertEqual(stats.nearest_rank([7.5], 0.999), 7.5)

    def test_empty_list_is_an_error(self):
        with self.assertRaises(ValueError):
            stats.nearest_rank([], 0.5)


class ZoneFigures(unittest.TestCase):
    def test_hand_computed_window_with_both_ends_included(self):
        # One present before the window, one exactly on each mark, one after it.
        presents = [900_000, 1_000_000, 1_100_000, 1_300_000, 1_600_000, 2_000_000, 2_050_000]
        f = stats.zone_figures(presents, 1_000_000, 2_000_000, HZ)
        self.assertEqual(f["presents"], 5)
        self.assertEqual(f["frametimes_ms"], [10.0, 20.0, 30.0, 40.0])   # the first present of the window has none
        self.assertEqual(f["samples"], 4)
        self.assertEqual(f["fps_mean"], 40.0)             # 1000 * 4 / (10 + 20 + 30 + 40)
        self.assertEqual(f["low_1pct_fps"], 25.0)         # k = ceil(0.04) = 1: 1000 / 40
        self.assertEqual(f["low_0_1pct_fps"], 25.0)
        self.assertEqual(f["frametime_p50_ms"], 20.0)     # ceil(2.0) = 2nd of 4
        self.assertEqual(f["frametime_p95_ms"], 40.0)     # ceil(3.8) = 4th
        self.assertEqual(f["frametime_p99_ms"], 40.0)
        self.assertEqual(f["frametime_p99_9_ms"], 40.0)
        self.assertEqual(f["frames_over_100ms"], 0)
        self.assertEqual(f["worst_frame_ms"], 40.0)
        self.assertEqual(f["window_s"], 0.1)
        self.assertEqual(f["displayed_fps"], 5 / (1_000_000 / HZ))   # all 5 presents over the window, not 4
        self.assertAlmostEqual(f["displayed_fps"], 50.0, places=9)
        self.assertEqual((f["first_index"], f["end_index"]), (1, 6))

    def test_presents_one_tick_outside_are_left_out(self):
        presents = [999_999, 1_500_000, 2_000_001]
        f = stats.zone_figures(presents, 1_000_000, 2_000_000, HZ)
        self.assertEqual(f["presents"], 1)
        self.assertEqual(f["samples"], 0)

    def test_one_frame_in_the_window(self):
        f = stats.zone_figures([500_000, 1_500_000, 2_500_000], 1_000_000, 2_000_000, HZ)
        self.assertEqual(f["presents"], 1)
        self.assertEqual(f["samples"], 0)
        for key in ("fps_mean", "low_1pct_fps", "low_0_1pct_fps", "frametime_p50_ms", "frametime_p95_ms",
                    "frametime_p99_ms", "frametime_p99_9_ms", "worst_frame_ms"):
            self.assertIsNone(f[key], key)
        self.assertEqual(f["frames_over_100ms"], 0)
        self.assertEqual(f["displayed_fps"], 1 / 0.1)

    def test_window_without_frames(self):
        f = stats.zone_figures([500_000, 2_500_000], 1_000_000, 2_000_000, HZ)
        self.assertEqual(f["presents"], 0)
        self.assertEqual(f["samples"], 0)
        self.assertIsNone(f["fps_mean"])
        self.assertEqual(f["displayed_fps"], 0.0)
        self.assertEqual(f["frametimes_ms"], [])
        f = stats.zone_figures([], 1_000_000, 2_000_000, HZ)
        self.assertEqual((f["presents"], f["samples"], f["displayed_fps"]), (0, 0, 0.0))

    def test_two_presents_give_one_sample(self):
        f = stats.zone_figures([1_200_000, 1_450_000], 1_000_000, 2_000_000, HZ)
        self.assertEqual(f["samples"], 1)
        self.assertEqual(f["frametimes_ms"], [25.0])
        self.assertEqual(f["fps_mean"], 40.0)
        self.assertEqual(f["low_1pct_fps"], 40.0)
        self.assertEqual(f["low_0_1pct_fps"], 40.0)
        for key in ("frametime_p50_ms", "frametime_p95_ms", "frametime_p99_ms", "frametime_p99_9_ms", "worst_frame_ms"):
            self.assertEqual(f[key], 25.0, key)

    def test_150_samples_lows_take_ceil_of_the_share(self):
        # Frame times 0.5, 1.0, ... 75.0 ms in a shuffled order: the order in time must not matter.
        ticks = [5_000 * i for i in range(1, 151)]
        random.Random(7).shuffle(ticks)
        presents = stamps_from(1_000_000, ticks)
        f = stats.zone_figures(presents, presents[0], presents[-1], HZ)
        self.assertEqual(f["samples"], 150)
        self.assertEqual(f["fps_mean"], 1000.0 * 150 / 5662.5)      # sum = 0.5 * 150 * 151 / 2
        self.assertEqual(f["low_1pct_fps"], 1000.0 * 2 / 149.5)     # k = ceil(1.5) = 2: 75.0 + 74.5
        self.assertEqual(f["low_0_1pct_fps"], 1000.0 / 75.0)        # k = ceil(0.15) = 1
        self.assertEqual(f["frametime_p50_ms"], 37.5)               # 75th
        self.assertEqual(f["frametime_p95_ms"], 71.5)               # ceil(142.5) = 143rd
        self.assertEqual(f["frametime_p99_ms"], 74.5)               # ceil(148.5) = 149th
        self.assertEqual(f["frametime_p99_9_ms"], 75.0)             # ceil(149.85) = 150th
        self.assertEqual(f["worst_frame_ms"], 75.0)
        self.assertEqual(f["frames_over_100ms"], 0)

    def test_1001_samples(self):
        # 990 frames of 10 ms and 11 slow ones of 20, 30, ... 120 ms.
        ticks = [100_000] * 990 + [100_000 * k for k in range(2, 13)]
        random.Random(3).shuffle(ticks)
        presents = stamps_from(5_000_000, ticks)
        f = stats.zone_figures(presents, presents[0], presents[-1], HZ)
        self.assertEqual(f["samples"], 1001)
        self.assertEqual(f["fps_mean"], 1000.0 * 1001 / 10670.0)    # 9900 + 770 ms
        self.assertEqual(f["low_1pct_fps"], 1000.0 * 11 / 770.0)    # k = ceil(10.01) = 11: all slow frames
        self.assertEqual(f["low_0_1pct_fps"], 1000.0 * 2 / 230.0)   # k = ceil(1.001) = 2: 120 + 110
        self.assertEqual(f["frametime_p50_ms"], 10.0)
        self.assertEqual(f["frametime_p95_ms"], 10.0)               # ceil(950.95) = 951st, still a 10 ms frame
        self.assertEqual(f["frametime_p99_ms"], 20.0)               # ceil(990.99) = 991st, the first slow one
        self.assertEqual(f["frametime_p99_9_ms"], 110.0)            # ceil(999.999) = 1000th
        self.assertEqual(f["frames_over_100ms"], 2)                 # 110 and 120; 100 itself is not over 100
        self.assertEqual(f["worst_frame_ms"], 120.0)

    def test_low_share_at_the_round_counts(self):
        def slowest_count(n, fraction):
            # With the frame times 1..n the k largest sum to k*n - k*(k-1)/2, so the result tells k.
            values = [float(i) for i in range(1, n + 1)]
            result = stats.low_fps(values, fraction)
            return [k for k in range(1, 6) if result == 1000.0 * k / (k * n - k * (k - 1) / 2)]
        self.assertEqual(slowest_count(99, 0.01), [1])
        self.assertEqual(slowest_count(100, 0.01), [1])     # exactly 1 %
        self.assertEqual(slowest_count(101, 0.01), [2])
        self.assertEqual(slowest_count(250, 0.01), [3])     # ceil(2.5)
        self.assertEqual(slowest_count(999, 0.001), [1])
        self.assertEqual(slowest_count(1000, 0.001), [1])   # exactly 0.1 %
        self.assertEqual(slowest_count(1001, 0.001), [2])

    def test_over_100_ms_is_strictly_over(self):
        presents = stamps_from(0, [1_000_000, 1_000_001, 999_999])
        f = stats.zone_figures(presents, 0, presents[-1], HZ)
        self.assertEqual(f["frametimes_ms"], [100.0, 100.0001, 99.9999])
        self.assertEqual(f["frames_over_100ms"], 1)

    def test_1pct_low_divides_by_the_mean_first(self):
        values = sorted([10.0] * 297 + [21.0, 95.375, 120.5])    # k = ceil(3.0) = 3; the three sum to 236.875 exactly
        self.assertEqual(stats.low_1pct_fps(values), 1000.0 / (236.875 / 3))
        self.assertNotEqual(stats.low_1pct_fps(values), 1000.0 * 3 / 236.875)    # the other order: one bit off
        self.assertEqual(stats.frame_figures(values)["low_1pct_fps"], stats.low_1pct_fps(values))

    def test_other_counter_frequency(self):
        hz = 3_579_545
        presents = [0, 35_795, 71_591, 143_182]
        f = stats.zone_figures(presents, 0, 143_182, hz)
        self.assertEqual(f["frametimes_ms"], [35_795 * 1000.0 / hz, 35_796 * 1000.0 / hz, 71_591 * 1000.0 / hz])
        # The window's seconds are whole nanoseconds between the marks: 40_000_055.87 ns counts as 40_000_055.
        self.assertEqual(stats.qpc_to_ns(143_182, hz), 40_000_055)
        self.assertEqual(f["window_ns"], 40_000_055)
        self.assertEqual(f["displayed_fps"], 4 / (40_000_055 / 1e9))
        self.assertNotEqual(f["displayed_fps"], 4 / (143_182 / hz))

    def test_bad_window_is_an_error(self):
        with self.assertRaises(ValueError):
            stats.zone_figures([1, 2, 3], 10, 10, HZ)
        with self.assertRaises(ValueError):
            stats.zone_figures([1, 2, 3], 1, 3, 0)


class Pooled(unittest.TestCase):
    def test_pooled_and_mean_of_zones(self):
        a = stats.zone_figures([1_000_000, 1_100_000, 1_300_000, 1_600_000, 2_000_000], 1_000_000, 2_000_000, HZ)
        b = stats.zone_figures([5_000_000, 5_500_000, 6_500_000], 4_900_000, 6_900_000, HZ)
        self.assertEqual(b["frametimes_ms"], [50.0, 100.0])
        pooled = stats.pooled_figures([a, b])
        self.assertEqual(pooled["samples"], 6)
        self.assertEqual(pooled["fps_mean"], 1000.0 * 6 / 250.0)           # 10+20+30+40+50+100
        self.assertEqual(pooled["frametime_p50_ms"], 30.0)                 # 3rd of 10,20,30,40,50,100
        self.assertEqual(pooled["frametime_p95_ms"], 100.0)
        self.assertEqual(pooled["low_1pct_fps"], 10.0)
        self.assertEqual(pooled["worst_frame_ms"], 100.0)
        self.assertEqual(pooled["frames_over_100ms"], 0)
        self.assertEqual(pooled["presents"], 8)
        # All presents over the windows' seconds summed in zone order: 0.1 + 0.2 is not 0.3 in doubles.
        self.assertEqual(pooled["displayed_fps"], 8 / (0.1 + 0.2))
        self.assertNotEqual(pooled["displayed_fps"], 8 / (3_000_000 / HZ))
        self.assertEqual(stats.mean_of_zones([a, b]), (40.0 + 1000.0 * 2 / 150.0) / 2)
        # The pooled mean weights by time, the mean of zones does not.
        self.assertNotEqual(pooled["fps_mean"], stats.mean_of_zones([a, b]))

    def test_nothing_to_pool(self):
        pooled = stats.pooled_figures([])
        self.assertEqual(pooled["samples"], 0)
        self.assertIsNone(pooled["fps_mean"])
        self.assertIsNone(pooled["displayed_fps"])
        self.assertIsNone(stats.mean_of_zones([]))
        empty = stats.zone_figures([], 0, 10, HZ)
        self.assertIsNone(stats.mean_of_zones([empty]))


def real_data_files(accept, depth=6):
    """Files under the folders named in RBENCH_REAL_DATA (separated by os.pathsep) that accept(path) takes."""
    found = []
    for root in os.environ.get(REAL_DATA, "").split(os.pathsep):
        if not root or not os.path.isdir(root):
            continue
        top = os.path.abspath(root).rstrip(os.sep).count(os.sep)
        for folder, dirs, files in os.walk(os.path.abspath(root)):
            dirs.sort()
            if folder.count(os.sep) - top >= depth:
                dirs[:] = []
            found += [os.path.join(folder, name) for name in sorted(files) if accept(os.path.join(folder, name))]
    return found


def skip_without_real_data(case, found, what):
    if not os.environ.get(REAL_DATA):
        case.skipTest("set %s=<folder> to check %s of a real PC" % (REAL_DATA, what))
    if not found:
        case.skipTest("no %s under %s" % (what, REAL_DATA))


def is_kelvaroq_results(path):
    """Kelvaroq's results.json, told by its content: zones and summary, beside presents.csv and scenario.jsonl."""
    folder = os.path.dirname(path)
    if os.path.basename(path) != "results.json" or not all(
            os.path.isfile(os.path.join(folder, name)) for name in ("presents.csv", "scenario.jsonl")):
        return False
    try:
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and isinstance(data.get("zones"), list) and isinstance(data.get("summary"), dict)


def kelvaroq_runs():
    """Kelvaroq run folders under RBENCH_REAL_DATA, found by their files and content (no run id is named here)."""
    return [os.path.dirname(path) for path in real_data_files(is_kelvaroq_results)]


def recompute_kelvaroq_run(folder):
    """(pairs, note): every figure of Kelvaroq's results.json beside ours, from its presents.csv and scenario.jsonl."""
    with open(os.path.join(folder, "results.json"), encoding="utf-8-sig") as handle:
        reference = json.load(handle)
    if reference.get("status") != "complete" or not reference.get("zones"):
        return None, "not a complete run"
    with open(os.path.join(folder, "presents.csv"), encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if any(row["generated"] not in ("0", "") for row in rows):
        return None, "frame generation was on; its handling was never observed"
    presents = [int(row["qpc_ticks"]) for row in rows]
    hz = int(rows[0]["qpc_hz"])
    warm = set()
    plan_path = os.path.join(folder, "bench-plan.json")
    if os.path.isfile(plan_path):
        with open(plan_path, encoding="utf-8-sig") as handle:
            for index, entry in enumerate(json.load(handle).get("passes", [])):
                if entry.get("warmup"):
                    warm.add(index + 1)
    marks, current = {}, None
    with open(os.path.join(folder, "scenario.jsonl"), encoding="utf-8") as handle:
        for line in handle:
            event = json.loads(line)
            if event["event"] == "pass":
                current = int(event["name"])
                marks[current] = [None, None]
            elif event["event"] == "phase" and event["name"] == "flight":
                marks[current][0] = event["qpc_ticks"]
            elif event["event"] == "finish" and event["name"] == "flyover":
                marks[current][1] = event["qpc_ticks"]
    zones = [stats.zone_figures(presents, marks[number][0], marks[number][1], hz)
             for number in sorted(marks) if number not in warm]
    pairs = []
    for index, (mine, theirs) in enumerate(zip(zones, reference["zones"])):
        for key in stats.FIGURE_KEYS:
            pairs.append(("zone %d %s" % (index + 1, key), mine[key], theirs[key]))
    pooled = stats.pooled_figures(zones)
    for key in stats.FIGURE_KEYS:
        pairs.append(("run %s" % key, pooled[key], reference["summary"][key]))
    pairs.append(("run fps_mean_of_zones", stats.mean_of_zones(zones), reference["fps_mean_of_zones"]))
    if len(zones) != len(reference["zones"]):
        pairs.append(("zone count", len(zones), len(reference["zones"])))
    return pairs, None


class KelvaroqRuns(unittest.TestCase):
    """Opt-in: RBENCH_REAL_DATA=<folder> with Kelvaroq run folders (results.json, presents.csv, scenario.jsonl)."""

    def test_every_figure_of_kelvaroqs_own_results_is_reproduced_exactly(self):
        runs = kelvaroq_runs()
        skip_without_real_data(self, runs, "Kelvaroq run folders")
        compared = 0
        worst = 0.0
        used = 0
        for folder in runs:
            pairs, note = recompute_kelvaroq_run(folder)
            if pairs is None:
                continue
            used += 1
            for label, mine, theirs in pairs:
                compared += 1
                if mine != theirs:
                    worst = max(worst, abs(mine - theirs) / abs(theirs) if theirs else float("inf"))
                self.assertEqual(mine, theirs, "run %d: %s" % (used, label))
        if not used:
            self.skipTest("no complete Kelvaroq run without frame generation under %s" % REAL_DATA)
        sys.stderr.write("[%d Kelvaroq run(s), %d values compared, largest relative deviation %r] "
                         % (used, compared, worst))
        self.assertEqual(worst, 0.0)


def golden_expected():
    with open(os.path.join(GOLDEN, "expected.json"), encoding="utf-8") as handle:
        return json.load(handle)


def exact(value):
    """A figure of expected.json: a number, or "a/b" for the double nearest to the quotient."""
    if isinstance(value, str) and re.fullmatch(r"\d+/\d+", value):
        numerator, denominator = value.split("/")
        return int(numerator) / int(denominator)
    return value


class Golden(unittest.TestCase):
    """The constructed run of tests/fixtures/golden: figures worked out by hand (expected.json) before any code ran.

    Every comparison is exact: the data makes each figure exact in binary or one correctly rounded division."""

    @classmethod
    def setUpClass(cls):
        cls.expected = golden_expected()
        run_dir = os.path.join(GOLDEN, "run")
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            cls.record = json.load(handle)
        cls.capture = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"),
                                                 cls.record["runner"]["process_id"], cls.record["qpc_hz"])
        cls.windows = scenario.windows(scenario.read_events(os.path.join(run_dir, "scenario.jsonl")), cls.record["passes"])

    def assert_figures(self, expected, actual, label):
        for key, value in expected.items():
            if key in ("pass", "zone", "name", "zones") and key not in actual:
                continue
            self.assertEqual(actual[key], exact(value), "%s: %s" % (label, key))

    def zone(self, number):
        window = next(item for item in self.windows if item["pass"] == number)
        return stats.zone_figures(self.capture["qpc"], window["start_qpc"], window["end_qpc"], window["qpc_hz"])

    def test_the_capture_reads_clean(self):
        health = self.capture["health"]
        self.assertTrue(health["usable"])
        self.assertEqual(health["problems"], [])
        self.assertTrue(health["ms_between_presents_consistent"])
        self.assertEqual([(w["pass"], w["measured"]) for w in self.windows], [(1, False), (2, True), (3, True)])

    def test_zone_figures(self):
        for expected in self.expected["zones"] + self.expected["warm_lap_zones"]:
            self.assert_figures(expected, self.zone(expected["pass"]), "pass %d" % expected["pass"])

    def test_pooled_figures_and_mean_of_zones(self):
        zones = [self.zone(item["pass"]) for item in self.expected["zones"]]
        self.assert_figures(self.expected["overall"], stats.pooled_figures(zones), "overall")
        self.assertEqual(stats.mean_of_zones(zones), self.expected["fps_mean_of_zones"])
        # the warm lap counts in neither
        with_warm = zones + [self.zone(self.expected["warm_lap_zones"][0]["pass"])]
        self.assertNotEqual(stats.pooled_figures(with_warm)["worst_frame_ms"], self.expected["overall"]["worst_frame_ms"])

    def test_analyse_run(self):
        folder = tempfile.mkdtemp(prefix="rbench-golden-")
        self.addCleanup(shutil.rmtree, folder, True)
        run_dir = os.path.join(folder, "run")
        shutil.copytree(os.path.join(GOLDEN, "run"), run_dir)
        results = analyse.analyse_run(run_dir)
        self.assertEqual(results["problems"], [])
        self.assertTrue(results["capture_health"]["ok"], results["capture_health"]["problems"])
        self.assertEqual(results["qpc_hz"], self.expected["qpc_hz"])
        for key in ("zones", "warm_lap_zones"):
            self.assertEqual(len(results[key]), len(self.expected[key]), key)
            for expected, actual in zip(self.expected[key], results[key]):
                self.assert_figures(expected, actual, "%s pass %d" % (key, expected["pass"]))
        self.assert_figures(self.expected["overall"], results["overall"], "overall")
        self.assertEqual(results["fps_mean_of_zones"], self.expected["fps_mean_of_zones"])
        with open(os.path.join(run_dir, "results.json"), encoding="utf-8") as handle:
            written = json.load(handle)
        self.assertEqual(written["overall"]["fps_mean"], exact(self.expected["overall"]["fps_mean"]))

    def test_the_files_are_what_the_generator_writes(self):
        folder = tempfile.mkdtemp(prefix="rbench-golden-")
        self.addCleanup(shutil.rmtree, folder, True)
        sys.path.insert(0, GOLDEN)
        try:
            import make_golden
        finally:
            sys.path.remove(GOLDEN)
        make_golden.write(folder)
        for name in ("run.json", "scenario.jsonl", "presentmon-frames.csv"):
            with open(os.path.join(folder, name), "rb") as made, open(os.path.join(GOLDEN, "run", name), "rb") as kept:
                # a checkout may change the line ends (core.autocrlf); the content must be the same
                self.assertEqual(made.read().replace(b"\r\n", b"\n"), kept.read().replace(b"\r\n", b"\n"), name)


if __name__ == "__main__":
    unittest.main()
