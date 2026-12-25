# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advcache: the frames of a run in a compact file, for the Advanced tab.

The file's form (a written file reads back; a file that is not whole is as good as none), what a cache is made
from, the reading of a run's own files into Frames with the figures of every pass, and the cache folder: one first
reading of a frame file and no second one, by counting the readers' calls; when a cache is stale; when nothing may
be read; the folder's size. The runs are the two small ones of tests/fixtures/advanced/make_runs.py, made once into
a temporary folder, and run folders of tests/test_analyse.py's build_run where a test changes a run.

Nothing here is timed and no test waits for time to pass: a file's time is set, never slept for.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import builtins
import importlib.util
import json
import shutil
import struct
import threading
import unittest
import zlib
from unittest import mock

import core_support
import test_analyse
from rbench import advcache, advchart, analyse, frames, paths, report, stats

TESTS = os.path.dirname(os.path.abspath(__file__))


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


def load_json(path):
    with open(path, "rb") as handle:
        return json.loads(handle.read().decode("utf-8-sig"))


class SmallRuns(unittest.TestCase):
    """The two small runs, made once for the class."""

    @classmethod
    def setUpClass(cls):
        cls.maker = load_maker()
        cls.root = core_support.temp_dir()
        cls.addClassCleanup(core_support.remove_dir, cls.root)
        cls.runs = os.path.join(cls.root, "runs")
        cls.old, cls.new = cls.maker.write_small(cls.runs)

    def run_dir(self, run_id):
        return os.path.join(self.runs, run_id)


class TheMaker(SmallRuns):
    """tests/fixtures/advanced/make_runs.py itself: every other test of the Advanced tab stands on its runs."""

    def test_two_makings_are_equal_byte_for_byte(self):
        again = os.path.join(self.root, "again")
        self.assertEqual(self.maker.write_small(again), [self.old, self.new])
        for run_id in (self.old, self.new):
            names = sorted(os.listdir(self.run_dir(run_id)))
            self.assertEqual(sorted(os.listdir(os.path.join(again, run_id))), names)
            self.assertEqual("memory.jsonl" in names, run_id == self.new, "the older run kept no memory readings")
            for name in names:
                with open(os.path.join(self.run_dir(run_id), name), "rb") as first, \
                        open(os.path.join(again, run_id, name), "rb") as second:
                    self.assertEqual(first.read(), second.read(), "%s of %s" % (name, run_id))
        # A run that is there is left as it is.
        self.assertEqual(self.maker.write_small(again), [])

    def test_the_tables_name_what_is_made(self):
        for table, specs in ((self.maker.RUNS, self.maker.specs()), (self.maker.SMALL_RUNS, self.maker.small_specs())):
            self.assertEqual([(run_id, build) for run_id, build, _what in table],
                             [(run_id, build) for run_id, build, _spec, _options in specs])
            for _run_id, build, what in table:
                self.assertIn(build, self.maker.BUILDS)
                self.assertTrue(what)
        self.assertEqual((len(self.maker.RUNS), len(self.maker.SMALL_RUNS)), (10, 2))
        self.assertEqual([options.get("zones") for *_rest, options in self.maker.specs()].count((1, 2, 3, 4, 5, 6)), 1)

    def test_a_small_run_is_a_run_rbench_reads(self):
        from rbench import memory, report
        rows = {run_id: report.run_summary(self.run_dir(run_id)) for run_id in (self.old, self.new)}
        self.assertEqual({run_id: (row["runner"], row["status"]) for run_id, row in rows.items()},
                         {self.old: ("alder", "complete"), self.new: ("alder", "complete")})
        self.assertEqual(rows[self.new]["verdict"], "invalid", "shaders were built in its measured lap")
        self.assertNotEqual(rows[self.old]["verdict"], "invalid")
        self.assertGreater(rows[self.new]["fps_mean_of_zones"], rows[self.old]["fps_mean_of_zones"])
        self.assertNotEqual(rows[self.old]["build_label"], rows[self.new]["build_label"])
        looks = memory.read_looks(self.run_dir(self.new))
        run = load_json(os.path.join(self.run_dir(self.new), "run.json"))
        self.assertEqual(len(looks["rows"]), run["memory"]["samples"])
        self.assertIsNone(memory.read_looks(self.run_dir(self.old)))
        self.assertEqual(run["env"]["BENCHMARK_P4_FLIGHT_HOUR_AFTER_HALF"], "22")
        checks = load_json(os.path.join(self.run_dir(self.new), "checks.json"))["checks"]
        self.assertEqual(sorted(check["scope"] for check in checks if check["id"] == "camera.track"),
                         ["pass:1", "pass:2", "pass:3", "pass:4"])


class TheFile(SmallRuns):
    def frames(self):
        hz = self.maker.HZ
        stamps = [1_000_000 + index * 250_000 for index in range(200)]
        stamps[120:] = [stamp + 950_000 for stamp in stamps[120:]]          # one frame of 120 ms
        return self.maker.frames_of([{"pass": 1, "zone": 2, "name": "downtown", "seconds": 3,
                                      "start_qpc": 2_000_000, "end_qpc": 32_400_000}], stamps, hz,
                                    never=stamps[40:43])

    def test_a_written_file_reads_back(self):
        made = self.frames()
        path = advcache.path_of(os.path.join(self.root, "cache one"), "20261203T101000Z-alder-a")
        self.assertEqual(os.path.basename(path), "20261203T101000Z-alder-a.rbfc")
        self.assertEqual(os.path.basename(os.path.dirname(path)), "frames")
        self.assertIsNone(advcache.read_file(path), "no file yet")
        self.assertIsNone(advcache.read_header(path))
        advcache.write_file(path, made.header, made.qpc, made.never)
        self.assertEqual(os.listdir(os.path.dirname(path)), [os.path.basename(path)], "no .tmp file is left")
        found = advcache.read_file(path)
        self.assertEqual(found.header, made.header)
        self.assertEqual(list(found.qpc), list(made.qpc))
        self.assertEqual(bytes(found.never), bytes(made.never))
        self.assertEqual((found.hz, found.usable, len(found.passes)), (self.maker.HZ, True, 1))
        self.assertEqual(found.pass_entry(1)["zone"], 2)
        self.assertIsNone(found.pass_entry(9))
        self.assertEqual(advcache.read_header(path), made.header)
        self.assertEqual(os.path.getsize(path), 8 + 4 + len(json.dumps(
            made.header, separators=(",", ":")).encode("ascii")) + 9 * len(made.qpc) + 4)
        # Written a second time over itself: the same file.
        with open(path, "rb") as handle:
            first = handle.read()
        advcache.write_file(path, made.header, made.qpc, made.never)
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), first)

    def test_a_file_that_is_not_whole_is_as_good_as_none(self):
        made = self.frames()
        folder = os.path.join(self.root, "cache two")
        path = advcache.path_of(folder, "x")
        advcache.write_file(path, made.header, made.qpc, made.never)
        with open(path, "rb") as handle:
            good = handle.read()
        stamps_at = 12 + len(json.dumps(made.header, separators=(",", ":")))
        damaged = {"cut short": good[:-7], "empty": b"", "another start": b"RBFRAME2" + good[8:],
                   "one byte changed": good[:stamps_at + 5] + bytes([good[stamps_at + 5] ^ 1]) + good[stamps_at + 6:]}
        for what, data in damaged.items():
            with self.subTest(what=what):
                with open(path, "wb") as handle:
                    handle.write(data)
                self.assertIsNone(advcache.read_file(path))
        for what, change in (("other figures", {"figures": advcache.FIGURES + 1}),
                             ("another schema", {"schema": "rbench-frame-cache-0"})):
            with self.subTest(what=what):
                advcache.write_file(path, dict(made.header, **change), made.qpc, made.never)
                self.assertIsNone(advcache.read_file(path))
                self.assertIsNone(advcache.read_header(path))
        with open(path, "wb") as handle:
            handle.write(b"RBFRAME2" + good[8:])
        self.assertIsNone(advcache.read_header(path))


class FromARun(SmallRuns):
    def test_frames_from_reads_every_frame_and_the_passes(self):
        for run_id in (self.old, self.new):
            with self.subTest(run=run_id):
                run_dir = self.run_dir(run_id)
                run = load_json(os.path.join(run_dir, "run.json"))
                results = load_json(os.path.join(run_dir, "results.json"))
                found = advcache.frames_from(run_dir)
                header = found.header
                full = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"),
                                                  run["runner"]["process_id"], run["qpc_hz"])
                self.assertTrue(full["health"]["usable"])
                self.assertEqual(header["frames"], len(full["qpc"]), "every row of the chosen swap chain is kept")
                self.assertEqual(header["frames"], results["capture_health"]["rows"])
                self.assertEqual(list(found.qpc), full["qpc"])
                self.assertEqual(list(found.never), [1 if value else 0 for value in full["dropped"]])
                self.assertLess(found.qpc[0], min(entry["start_qpc"] for entry in found.passes),
                                "the frames before the first flight are kept too")
                self.assertEqual((header["schema"], header["run"], header["figures"], header["usable"],
                                  header["problems"], header["qpc_hz"]),
                                 (advcache.SCHEMA, run_id, advcache.FIGURES, True, [], run["qpc_hz"]))
                self.assertEqual(header["reader"], "lean", "a healthy capture is read by the lean reader")
                self.assertEqual((header["first_qpc"], header["last_qpc"]), (full["qpc"][0], full["qpc"][-1]))
                self.assertEqual(header["made_from"], advcache.made_from(run_dir, run))
                self.assertEqual([[entry["pass"], entry["zone"], entry["name"], entry["seconds"], entry["measured"]]
                                  for entry in found.passes], advcache.plan_of(run)["passes"],
                                 "every pass with both marks, the warm lap included")
                zones = {zone["pass"]: zone for zone in results["zones"]}
                self.assertEqual(sorted(zones), [entry["pass"] for entry in found.passes if entry["measured"]])
                for entry in found.passes:
                    self.assertEqual(entry["presents"], entry["hi"] - entry["lo"])
                    self.assertEqual(entry["frames"], entry["presents"] - 1)
                    self.assertEqual(len(entry["spark_ms"]), advcache.SPARK_POINTS)
                    self.assertEqual(len(entry["worst"]), advcache.WORST_KEPT)
                    self.assertEqual(len(entry["checkpoints_qpc"]), 3)
                    zone = zones.get(entry["pass"])
                    if zone is None:
                        continue
                    self.assertEqual((entry["frames"], entry["presents"]), (zone["samples"], zone["presents"]))
                    self.assertEqual(entry["p50_ms"], zone["frametime_p50_ms"])
                    self.assertEqual(entry["never_shown"] / entry["presents"], zone["diagnostics"]["dropped_share"])
                    self.assertEqual(entry["worst"][0][1], round(zone["worst_frame_ms"], 3))
        shown = {entry["pass"]: entry for entry in advcache.frames_from(self.run_dir(self.new)).passes}
        self.assertGreater(shown[3]["never_shown"], 0, "the constructed run has frames that were never shown")
        # Zone 2 of its measured lap: two hitches of 150 and 175 ms, and the long frame of the route's clock change.
        self.assertEqual((shown[4]["stutters"], shown[4]["stutter_longest_ms"]), (3, 175.0))
        self.assertEqual([frame[1] for frame in shown[4]["worst"][:3]], [175.0, 150.0, 88.0])

    def test_the_figures_of_a_pass_a_second_way(self):
        """The head's figures against a plain second working out (the maker's frames_of)."""
        for run_id in (self.old, self.new):
            found = advcache.frames_from(self.run_dir(run_id))
            never = [stamp for stamp, flag in zip(found.qpc, found.never) if flag]
            again = self.maker.frames_of(found.passes, list(found.qpc), found.hz, never=never)
            self.assertEqual(again.passes, found.passes, run_id)
            self.assertEqual(bytes(again.never), bytes(found.never))
        entry = found.pass_entry(4)
        times = [(found.qpc[index] - found.qpc[index - 1]) * 1000.0 / found.hz
                 for index in range(entry["lo"] + 1, entry["hi"])]
        self.assertEqual(entry["median_ms"], stats.median(sorted(times)))
        self.assertEqual(entry["stutter_over_ms"], stats.stutter_over_ms(entry["median_ms"]))
        self.assertEqual(entry["stutter_lost_ms"], stats.stutter_figures(times)["stutter_lost_ms"])

    def test_what_a_cache_is_made_from(self):
        run_dir = self.run_dir(self.new)
        run = load_json(os.path.join(run_dir, "run.json"))
        key = advcache.made_from(run_dir, run)
        for name, file_name in (("frames", "presentmon-frames.csv"), ("events", "scenario.jsonl")):
            found = os.stat(os.path.join(run_dir, file_name))
            self.assertEqual(key[name], [found.st_size, found.st_mtime_ns])
        self.assertEqual(key["plan"], {"process_id": 4242, "qpc_hz": self.maker.HZ, "passes": [
            [1, 1, "island-road", 6, False], [2, 2, "downtown", 6, False], [3, 1, "island-road", 6, True],
            [4, 2, "downtown", 6, True]]})
        # A new label changes run.json and nothing a cache is made from.
        self.assertEqual(advcache.plan_of(dict(run, label="another label")), key["plan"])
        self.assertNotEqual(advcache.plan_of(dict(run, runner=dict(run["runner"], process_id=4243))), key["plan"])
        self.assertEqual(advcache.plan_of({}), {"process_id": None, "qpc_hz": None, "passes": []})
        self.assertEqual(advcache.made_from(os.path.join(self.root, "nothing here"), {})["frames"], None)

    def test_a_run_without_a_frame_file_or_without_a_clock(self):
        bare = os.path.join(self.root, "bare", self.new)
        os.makedirs(bare)
        for name in ("run.json", "scenario.jsonl"):
            shutil.copyfile(os.path.join(self.run_dir(self.new), name), os.path.join(bare, name))
        with self.assertRaises(advcache.NotFound) as raised:
            advcache.frames_from(bare)
        self.assertEqual(str(raised.exception), "This run has no frame file, so there are no frames to show.")
        shutil.copyfile(os.path.join(self.run_dir(self.new), "presentmon-frames.csv"),
                        os.path.join(bare, "presentmon-frames.csv"))
        run = load_json(os.path.join(bare, "run.json"))
        del run["qpc_hz"]
        os.remove(os.path.join(bare, "scenario.jsonl"))
        with mock.patch.object(frames, "local_qpc_hz", side_effect=AssertionError("this PC's counter is not asked")):
            with self.assertRaises(advcache.NotFound) as raised:
                advcache.frames_from(bare, run)
            self.assertIn("do not say how fast its clock ran", str(raised.exception))
            # The events say the frequency when run.json does not.
            shutil.copyfile(os.path.join(self.run_dir(self.new), "scenario.jsonl"),
                            os.path.join(bare, "scenario.jsonl"))
            self.assertEqual(advcache.frames_from(bare, run).hz, self.maker.HZ)

    def test_a_frame_file_that_cannot_be_used_keeps_its_stamps_and_no_figures(self):
        broken = os.path.join(self.root, "broken", self.old)
        shutil.copytree(self.run_dir(self.old), broken)
        path = os.path.join(broken, "presentmon-frames.csv")
        with open(path, "rb") as handle:
            lines = handle.read().split(b"\r\n")
        good = advcache.frames_from(self.run_dir(self.old))
        place = good.pass_entry(3)["lo"] + 20                     # two rows inside a flight change places
        lines[place + 1], lines[place + 2] = lines[place + 2], lines[place + 1]
        with open(path, "wb") as handle:
            handle.write(b"\r\n".join(lines))
        found = advcache.frames_from(broken)
        self.assertEqual((found.usable, found.header["reader"]), (False, "full"))
        self.assertTrue(found.header["problems"])
        self.assertEqual(found.header["frames"], good.header["frames"])
        for entry in found.passes:
            self.assertEqual(sorted(entry), ["checkpoints_qpc", "end_qpc", "measured", "name", "pass", "seconds",
                                             "start_qpc", "zone"])


class Folder(unittest.TestCase):
    """A cache folder and a runs folder of its own for every test, and both readers of frame files counted."""

    HELD_BACK = ("rbench has not read this run's frames yet, and it does not read them while a benchmark runs. They "
                 "can be shown when the benchmark has finished.")
    STILL_FLOWN = "This run is still being flown. Its frames can be shown when it has ended."
    NO_FRAME_FILE = "This run has no frame file, so there are no frames to show."

    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.cache = os.path.join(self.root, "cache", "advanced")
        self.files = os.path.join(self.cache, "frames")
        self.runs = os.path.join(self.root, "runs")
        os.makedirs(self.runs)
        # What the module keeps of a reading whose file could not be written belongs to one test only.
        self.addCleanup(setattr, advcache, "_unwritten", None)
        self.lean = self.counted("read_stamps")
        self.full = self.counted("read_presentmon_csv")

    def counted(self, name):
        """A reader of rbench.frames wrapped for the test: it reads as ever, and its calls are counted."""
        patch = mock.patch.object(frames, name, wraps=getattr(frames, name))
        self.addCleanup(patch.stop)
        return patch.start()

    def readings(self):
        """(calls of the lean reader, calls of the full reader) so far."""
        return self.lean.call_count, self.full.call_count

    def run_folder(self, **options):
        return test_analyse.build_run(self.runs, **options)

    def cached(self):
        return sorted(os.listdir(self.files)) if os.path.isdir(self.files) else []

    def live_lock(self, **info):
        """LIVE-RUN.lock of this test's data folder, held by this process: the run it names is being flown."""
        with open(advcache.lock_of(self.cache), "w", encoding="utf-8") as handle:
            json.dump(dict({"pid": os.getpid()}, **info), handle)

    def change_run(self, run_dir, change):
        """Rewrite run.json with a change; returns the bytes it had."""
        path = os.path.join(run_dir, "run.json")
        with open(path, "rb") as handle:
            before = handle.read()
        record = json.loads(before.decode("utf-8-sig"))
        change(record)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(record, handle, indent=1)
        return before

    def same(self, found, first):
        self.assertEqual(found.header, first.header)
        self.assertEqual(list(found.qpc), list(first.qpc))
        self.assertEqual(bytes(found.never), bytes(first.never))


class Reading(Folder):
    def test_the_cache_agrees_with_the_analysis(self):
        run_dir, info = self.run_folder(warm=True, capture_options={"dropped": lambda stamp: stamp % 700_000 == 0})
        results = analyse.analyse_run(run_dir)
        found = advcache.get(self.cache, run_dir)
        self.assertEqual(found.header["reader"], "lean")
        zones = {zone["pass"]: zone for zone in results["zones"] + results["warm_lap_zones"]}
        self.assertEqual([entry["pass"] for entry in found.passes], [1, 2, 3, 4])
        self.assertEqual([entry["measured"] for entry in found.passes], [False, False, True, True])
        for entry in found.passes:
            with self.subTest(entry=entry["pass"]):
                zone = zones[entry["pass"]]
                self.assertEqual((entry["frames"], entry["presents"], entry["p50_ms"]),
                                 (zone["samples"], zone["presents"], zone["frametime_p50_ms"]))
                self.assertGreater(entry["never_shown"], 0)
                self.assertEqual(entry["never_shown"] / entry["presents"], zone["diagnostics"]["dropped_share"])
                self.assertEqual((entry["start_qpc"], entry["end_qpc"]), info["windows"][entry["pass"]])

    def test_every_frame_of_the_capture_is_kept(self):
        # Rows of a second swap chain and of another process lie between the runner's: none of them is a frame.
        extra = [test_analyse.other_chain_row(900_050_000 + index * 30_000_000) for index in range(40)]
        extra += [test_analyse.other_chain_row(900_070_000 + index * 9_000_000, pid=999, chain=test_analyse.CHAIN,
                                               application="other.exe") for index in range(150)]
        run_dir, info = self.run_folder(capture_options={"extra_rows": extra})
        found = advcache.get(self.cache, run_dir)
        self.assertEqual(found.header["frames"], len(info["stamps"]))
        self.assertEqual(list(found.qpc), info["stamps"])
        self.assertEqual((found.header["first_qpc"], found.header["last_qpc"]), (info["stamps"][0], info["stamps"][-1]))
        first_flight = min(start for start, _end in info["windows"].values())
        self.assertGreater(sum(1 for stamp in found.qpc if stamp < first_flight), 1000,
                           "the frames before the first flight are kept too")
        self.assertEqual((found.header["reader"], found.header["usable"], found.header["problems"]), ("lean", True, []))
        self.assertEqual(self.cached(), [info["run"]["id"] + ".rbfc"])

    def test_the_figures_of_a_pass(self):
        # 96 frames of 10 ms, two of 20, one of 40, one of 120 in one window of 1.24 s: the median is 10 ms, so the
        # frames of 40 and 120 ms are stutters (20 is not more than twice 10) and took 30 + 110 ms beyond it.
        run_dir, info = self.run_folder(zones=((1, "island-road", 1.2),))
        start, end = info["windows"][1]
        steps = [100_000] * 48 + [200_000, 400_000] + [100_000] * 48 + [1_200_000, 200_000]
        inside = [start + 50_000]
        for step in steps:
            inside.append(inside[-1] + step)
        self.assertLess(inside[-1], end)
        after = list(range(end + 100_000, end + 20_000_000, 100_000))
        stamps = list(range(900_000_000, start, 100_000)) + inside + after
        test_analyse.write_capture(os.path.join(run_dir, "presentmon-frames.csv"), stamps)
        entry = advcache.get(self.cache, run_dir).pass_entry(1)
        self.assertEqual((entry["frames"], entry["presents"], entry["never_shown"]), (100, 101, 0))
        self.assertEqual((entry["median_ms"], entry["stutters"], entry["stutter_lost_ms"], entry["stutter_longest_ms"],
                          entry["stutter_over_ms"], entry["unevenness_pct"]), (10.0, 2, 140.0, 120.0, 20.0, 0.0))
        self.assertEqual((entry["p25_ms"], entry["p50_ms"], entry["p75_ms"]), (10.0, 10.0, 10.0))
        # The longest frames with the second their present fell at, longest first; equal ones in time order.
        self.assertEqual(entry["worst"][:4], [[1.145, 120.0], [0.545, 40.0], [0.505, 20.0], [1.165, 20.0]])
        self.assertEqual(len(entry["worst"]), advcache.WORST_KEPT)
        # The median of each twelfth of the window. No frame ended in the eleventh (the frame of 120 ms spans it);
        # the twelfth holds the frames of 120 and 20 ms, whose nearest-rank median is 20.
        self.assertEqual(entry["spark_ms"], [10.0] * 10 + [None, 20.0])
        self.assertEqual(len(entry["spark_ms"]), advcache.SPARK_POINTS)

    def test_a_pass_counts_the_presents_that_never_reached_the_screen(self):
        """never_shown counts presents, as results.json does: also the first present inside a pass's window, which
        ends no frame of the pass. never_shown / presents is the analysis's own share of the zone."""
        run_dir, info = self.run_folder(zones=((1, "island-road", 1.2),))
        start, end = info["windows"][1]
        inside = [start + 50_000 + 100_000 * index for index in range(100)]
        self.assertLess(inside[-1], end)
        stamps = (list(range(900_000_000, start, 100_000)) + inside
                  + list(range(end + 100_000, end + 20_000_000, 100_000)))
        unseen = {stamps[5], inside[0], inside[40]}             # one before the flight, the window's first, one more
        test_analyse.write_capture(os.path.join(run_dir, "presentmon-frames.csv"), stamps,
                                   dropped=lambda stamp: stamp in unseen)
        found = advcache.get(self.cache, run_dir)
        entry = found.pass_entry(1)
        self.assertEqual((entry["frames"], entry["presents"], entry["never_shown"]), (99, 100, 2))
        self.assertEqual(sum(found.never), 3)
        zone = analyse.analyse_run(run_dir)["zones"][0]
        self.assertEqual((zone["presents"], round(zone["diagnostics"]["dropped_share"] * zone["presents"], 6)),
                         (entry["presents"], float(entry["never_shown"])))

    def test_pass_times(self):
        run_dir, _info = self.run_folder(hitches={1: (40, 1_200_000)})
        found = advcache.get(self.cache, run_dir)
        times = advcache.pass_times(found, found.pass_entry(1))
        self.assertEqual(len(times), found.pass_entry(1)["frames"])
        self.assertEqual(times[0], (0.025, 25.0, 0))
        self.assertEqual(sorted({ms for _second, ms, _never in times}), [25.0, 120.0])
        self.assertEqual([round(second, 3) for second, ms, _never in times if ms == 120.0], [1.095])
        self.assertEqual(advcache.pass_times(found, {"pass": 1, "start_qpc": 0, "end_qpc": 1}), [],
                         "a pass without a place in the frames has none")

    def test_the_lean_reader_agrees_on_constructed_runs(self):
        """What the cache reads with the lean reader is what the full reader gives for the same run, whatever the
        capture holds; and a healthy capture is read lean."""
        extra = [test_analyse.other_chain_row(900_050_000 + index * 30_000_000) for index in range(40)]
        extra += [test_analyse.other_chain_row(900_070_000 + index * 9_000_000, pid=999, chain=test_analyse.CHAIN,
                                               application="other.exe") for index in range(150)]
        folders = [self.run_folder(run_id="20261215T06%02d00Z-alder-a" % number, **options)[0]
                   for number, options in enumerate((
                       {"warm": True}, {"hitches": {1: (40, 1_200_000)}}, {"capture_options": {"extra_rows": extra}},
                       {"unfinished_pass": 2}, {"last_stamp": 1_215_000_000},
                       {"capture_options": {"dropped": lambda stamp: stamp % 300_000 == 0}}))]
        maker = load_maker()
        small = os.path.join(self.root, "small")
        folders += [os.path.join(small, run_id) for run_id in maker.write_small(small)]
        self.assertEqual(len(folders), 8)
        for run_dir in folders:
            with self.subTest(run=os.path.basename(run_dir)):
                before = self.lean.call_count
                found = advcache.frames_from(run_dir)
                self.assertEqual(self.lean.call_count, before + 1)
                path, process_id, needed_from = self.lean.call_args[0]
                full = frames.read_presentmon_csv(path, process_id, found.hz, needed_from=needed_from)
                self.assertTrue(full["health"]["usable"])
                self.assertEqual(found.header["reader"], "lean")
                self.assertEqual(list(found.qpc), full["qpc"])
                self.assertEqual(list(found.never), [1 if value else 0 for value in full["dropped"]])

    def test_a_second_get_reads_no_frame_file(self):
        run_dir, _info = self.run_folder()
        first = advcache.get(self.cache, run_dir)
        self.assertEqual(self.readings(), (1, 0), "one reading, by the lean reader")
        opened = []
        real_open = builtins.open

        def spy(file, *arguments, **keywords):
            opened.append(str(file))
            return real_open(file, *arguments, **keywords)

        with mock.patch.object(builtins, "open", spy):
            for _ in range(20):
                again = advcache.get(self.cache, run_dir)
                advchart.candles(again, ("pass", 1), 1.0)
                self.assertEqual(advcache.state(self.cache, run_dir), "ready")
        self.assertEqual(self.readings(), (1, 0), "no frame file was read a second time")
        self.assertEqual([name for name in opened if name.endswith("presentmon-frames.csv")], [])
        self.assertTrue(any(name.endswith(advcache.SUFFIX) for name in opened), "the cache file is what was read")
        self.same(again, first)

    def test_a_new_label_leaves_the_cache_fresh(self):
        run_dir, _info = self.run_folder()
        first = advcache.get(self.cache, run_dir)
        report.set_label(run_dir, "a new label")
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8-sig") as handle:
            self.assertEqual(json.load(handle)["label"], "a new label")
        self.same(advcache.load(self.cache, run_dir), first)
        self.same(advcache.get(self.cache, run_dir), first)
        self.assertEqual(self.readings(), (1, 0))

    def test_a_changed_frame_file_or_plan_makes_it_stale(self):
        run_dir, info = self.run_folder()
        first = advcache.get(self.cache, run_dir)
        self.assertIsNotNone(advcache.load(self.cache, run_dir))

        def other_process(record):
            record["runner"]["process_id"] = 4243

        def other_seconds(record):
            record["passes"][1]["seconds"] = 4.0

        def no_passes(record):
            record["passes"] = []

        for what, change in (("another process id", other_process), ("another length of a pass", other_seconds),
                             ("no passes", no_passes)):
            with self.subTest(what=what):
                before = self.change_run(run_dir, change)
                self.assertIsNone(advcache.load(self.cache, run_dir))
                self.assertEqual(advcache.state(self.cache, run_dir), "not_read")
                with open(os.path.join(run_dir, "run.json"), "wb") as handle:
                    handle.write(before)
                self.same(advcache.load(self.cache, run_dir), first)
        # The events are part of what a cache is made from, and so is the frame file: one more row, another size.
        with open(os.path.join(run_dir, "scenario.jsonl"), "ab") as handle:
            handle.write(b"\n")
        self.assertIsNone(advcache.load(self.cache, run_dir))
        second = advcache.get(self.cache, run_dir)
        self.assertEqual(second.header["frames"], first.header["frames"])
        last = info["stamps"][-1] + 100_000
        with open(os.path.join(run_dir, "presentmon-frames.csv"), "ab") as handle:
            handle.write((test_analyse.other_chain_row(last, chain=test_analyse.CHAIN)[1] + "\r\n").encode("ascii"))
        self.assertIsNone(advcache.load(self.cache, run_dir))
        third = advcache.get(self.cache, run_dir)
        self.assertEqual((third.header["frames"], third.qpc[-1]), (first.header["frames"] + 1, last))
        self.assertEqual(self.lean.call_count, 3, "a stale cache costs one reading, and no more")
        self.same(advcache.load(self.cache, run_dir), third)

    def test_a_damaged_file_is_read_again(self):
        run_dir, info = self.run_folder()
        first = advcache.get(self.cache, run_dir)
        path = advcache.path_of(self.cache, info["run"]["id"])
        with open(path, "rb") as handle:
            good = handle.read()
        damaged = {"cut short": good[:-9], "one byte changed": good[:-40] + bytes([good[-40] ^ 1]) + good[-39:],
                   "empty": b"", "another start": b"RBFRAME9" + good[8:]}
        readings = 1
        for what in list(damaged) + ["other figures"]:
            with self.subTest(what=what):
                if what in damaged:
                    with open(path, "wb") as handle:
                        handle.write(damaged[what])
                else:
                    advcache.write_file(path, dict(first.header, figures=advcache.FIGURES + 1), first.qpc, first.never)
                self.assertIsNone(advcache.load(self.cache, run_dir))
                self.assertEqual(advcache.state(self.cache, run_dir), "not_read")
                self.same(advcache.get(self.cache, run_dir), first)
                readings += 1
                self.assertEqual(self.lean.call_count, readings)
                with open(path, "rb") as handle:
                    self.assertEqual(handle.read(), good, "a good file was written over the damaged one")

    def test_the_full_reader_takes_over(self):
        short = (950_000_050, "alder.exe,4242,%s" % test_analyse.CHAIN)
        run_dir, info = self.run_folder(capture_options={"extra_rows": [short]})
        found = advcache.get(self.cache, run_dir)
        self.assertEqual(self.readings(), (1, 1), "the lean reader gave up and the full reader read the file")
        self.assertEqual((found.header["reader"], found.usable), ("full", True))
        self.assertTrue(any("20 fields" in sentence for sentence in found.header["problems"]), found.header["problems"])
        full = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"), 4242, test_analyse.HZ)
        self.assertEqual(list(found.qpc), full["qpc"])
        self.assertEqual(list(found.qpc), info["stamps"])
        self.assertEqual(found.pass_entry(1)["frames"], analyse.analyse_run(run_dir)["zones"][0]["samples"])
        # The cache holds it like any other: no further reading.
        self.same(advcache.get(self.cache, run_dir), found)
        self.assertEqual(self.lean.call_count, 1)

    def test_a_frame_file_that_cannot_be_used(self):
        run_dir, info = self.run_folder()
        start, _end = info["windows"][1]
        stamps = list(info["stamps"])
        place = next(index for index, stamp in enumerate(stamps) if stamp > start) + 20
        stamps[place], stamps[place + 1] = stamps[place + 1], stamps[place]         # out of order inside a flight
        rows = [(index, test_analyse.other_chain_row(stamp, chain=test_analyse.CHAIN)[1])
                for index, stamp in enumerate(stamps)]
        test_analyse.write_capture(os.path.join(run_dir, "presentmon-frames.csv"), [], extra_rows=rows)
        found = advcache.get(self.cache, run_dir)
        self.assertEqual((found.usable, found.header["reader"], found.header["frames"]), (False, "full", len(stamps)))
        self.assertIn("QPCTime is not strictly increasing", found.header["problems"][0])
        for entry in found.passes:
            self.assertNotIn("lo", entry)
            self.assertNotIn("stutters", entry)
        for call in (lambda: advchart.candles(found, ("pass", 1)), lambda: advchart.candles(found, ("run",)),
                     lambda: advchart.frame_line(found, ("pass", 1), 0.0, 1.0)):
            with self.assertRaises(advchart.NotFound) as raised:
                call()
            self.assertEqual(str(raised.exception),
                             "The frame file of this run cannot be used: " + found.header["problems"][0])
        # It is not read again at every request: the cache says what is wrong with it.
        self.assertFalse(advcache.get(self.cache, run_dir).usable)
        self.assertEqual(self.lean.call_count, 1)

    def test_a_stamp_no_64_bits_hold_is_a_file_that_cannot_be_used(self):
        """A damaged last row with a time stamp of 21 digits: the full reader takes the row, the cache cannot hold
        its stamp. The file is one that cannot be used, said in a sentence and kept as that: it is not read again,
        and no request ends as an error of rbench."""
        huge = test_analyse.other_chain_row(10 ** 20, chain=test_analyse.CHAIN)
        run_dir, _info = self.run_folder(capture_options={"extra_rows": [huge]})
        found = advcache.get(self.cache, run_dir)
        self.assertEqual(self.readings(), (1, 1), "the lean reader gave up and the full reader read the file")
        self.assertEqual((found.usable, found.header["reader"], found.header["frames"]), (False, "full", 0))
        self.assertEqual(found.header["problems"][0], "a time stamp of the capture file is too large")
        for call in (lambda: advchart.candles(found, ("pass", 1)), lambda: advchart.candles(found, ("run",)),
                     lambda: advchart.frame_line(found, ("pass", 1), 0.0, 1.0)):
            with self.assertRaises(advchart.NotFound) as raised:
                call()
            self.assertEqual(str(raised.exception), "The frame file of this run cannot be used: a time stamp of the "
                                                    "capture file is too large")
        self.assertFalse(advcache.get(self.cache, run_dir).usable)
        self.assertEqual((self.readings(), advcache.state(self.cache, run_dir)), ((1, 1), "ready"))
        # A run's end keeps it the same way, and says nothing went wrong with the run.
        self.assertEqual(advcache.keep({"work_dir": self.root}, run_dir), 0)

    def test_a_problem_names_the_file_without_its_folder(self):
        """A frame file that cannot be opened: the system's error names it with its whole path, and so with the
        user's folders. The sentence the page shows keeps the file's name alone."""
        run_dir, _info = self.run_folder()
        path = os.path.join(run_dir, "presentmon-frames.csv")
        denied = "the capture file cannot be read: %s" % PermissionError(13, "Permission denied", path)
        self.assertIn(os.path.basename(run_dir), denied)
        self.lean.side_effect = lambda *_args, **_more: None
        self.full.side_effect = lambda *_args, **_more: {"qpc": [], "dropped": [], "health": {
            "file_exists": True, "usable": False, "problems": [denied]}}
        found = advcache.get(self.cache, run_dir)
        self.assertEqual((found.usable, found.header["reader"]), (False, "full"))
        self.assertEqual(found.header["problems"], [
            "the capture file cannot be read: [Errno 13] Permission denied: 'presentmon-frames.csv'"])
        with self.assertRaises(advchart.NotFound) as raised:
            advchart.candles(found, ("pass", 1))
        self.assertEqual(str(raised.exception), "The frame file of this run cannot be used: the capture file cannot "
                                                "be read: [Errno 13] Permission denied: 'presentmon-frames.csv'")

    def test_no_first_reading_when_it_may_not_be(self):
        run_dir, _info = self.run_folder()
        with self.assertRaises(advcache.Busy) as raised:
            advcache.get(self.cache, run_dir, may_read=False)
        self.assertEqual(str(raised.exception), self.HELD_BACK)
        self.assertEqual((self.readings(), self.cached()), ((0, 0), []))
        self.assertEqual(advcache.state(self.cache, run_dir), "not_read")
        self.assertIsNone(advcache.load(self.cache, run_dir))
        first = advcache.get(self.cache, run_dir)
        self.same(advcache.get(self.cache, run_dir, may_read=False), first)
        self.assertEqual(advcache.state(self.cache, run_dir), "ready")
        self.assertEqual(self.readings(), (1, 0))

    def test_a_flying_run_is_never_read(self):
        for number, status in enumerate(report.LIVE_STATUSES):
            with self.subTest(status=status):
                run_dir, _info = self.run_folder(run_id="20261215T06%02d00Z-alder-a" % number, status=status)
                self.live_lock(run_id=os.path.basename(run_dir))
                for call in (lambda: advcache.get(self.cache, run_dir), lambda: advcache.build(self.cache, run_dir),
                             lambda: advcache.get(self.cache, run_dir, may_read=False),
                             lambda: advcache.keep({"work_dir": self.root}, run_dir)):
                    with self.assertRaises(advcache.Busy) as raised:
                        call()
                    self.assertEqual(str(raised.exception), self.STILL_FLOWN)
                self.assertEqual(advcache.state(self.cache, run_dir), "live")
        self.assertEqual((self.readings(), self.cached()), ((0, 0), []))
        self.assertEqual(report.LIVE_STATUSES, ("preparing", "prepared", "running"))

    def test_a_run_whose_rbench_was_ended_hard_is_read(self):
        """A record that says "running" with no live run behind it: rbench was killed, or the PC went down. That
        run has ended, and what it recorded is read like any run's."""
        run_dir, info = self.run_folder(status="running")
        name = os.path.basename(run_dir)
        self.assertEqual(advcache.lock_of(self.cache), os.path.join(self.root, "LIVE-RUN.lock"))
        # No lock at all; a lock whose process is gone; a live lock that names another run.
        self.assertEqual(advcache.state(self.cache, run_dir), "not_read")
        self.live_lock(run_id=name)
        with mock.patch.object(advcache.lock, "owner_alive", return_value=False):
            self.assertEqual(advcache.state(self.cache, run_dir), "not_read")
        self.live_lock(run_id="20261215T070000Z-alder-a")
        self.assertEqual(advcache.state(self.cache, run_dir), "not_read")
        with self.assertRaises(advcache.Busy):
            advcache.get(self.cache, run_dir, may_read=False)       # held back beside a benchmark, like any run
        found = advcache.get(self.cache, run_dir)
        self.assertEqual((found.header["frames"], self.readings()), (len(info["stamps"]), (1, 0)))
        self.assertEqual(advcache.state(self.cache, run_dir), "ready")
        # A live lock that names no run yet (it is written before the run has its name) hides nothing: the
        # record's word stands. And the lock of this very run: it flies.
        for lock_names in ({}, {"run_id": name}):
            self.live_lock(**lock_names)
            self.assertEqual(advcache.state(self.cache, run_dir), "live")

    def test_no_frame_file(self):
        run_dir, _info = self.run_folder(capture=False)
        for call in (lambda: advcache.get(self.cache, run_dir), lambda: advcache.build(self.cache, run_dir),
                     lambda: advcache.get(self.cache, run_dir, may_read=False)):
            with self.assertRaises(advcache.NotFound) as raised:
                call()
            self.assertEqual(str(raised.exception), self.NO_FRAME_FILE)
        self.assertEqual(advcache.state(self.cache, run_dir), "none")
        self.assertIsNone(advcache.load(self.cache, run_dir))
        self.assertEqual((self.readings(), self.cached()), ((0, 0), []))

    def test_no_counter_frequency_anywhere(self):
        run_dir, _info = self.run_folder(events=False)
        self.change_run(run_dir, lambda record: record.pop("qpc_hz"))
        with mock.patch.object(frames, "local_qpc_hz", side_effect=AssertionError("this PC's counter is not asked")):
            with self.assertRaises(advcache.NotFound) as raised:
                advcache.get(self.cache, run_dir)
        self.assertEqual(str(raised.exception),
                         "This run's files do not say how fast its clock ran, so its frames cannot be placed in time.")
        self.assertEqual((self.readings(), self.cached()), ((0, 0), []))

    def test_one_first_reading_at_a_time(self):
        """Three requests at once for a run that was never read: the frame file is read once and all three get the
        same frames. Which of them read it is nobody's business."""
        run_dir, _info = self.run_folder()
        asking = [threading.Event() for _ in range(2)]

        def wait_for_the_others(path, process_id, needed_from=None):
            # The reading does not begin before the two others have asked too (or five seconds have passed: the
            # test holds then as well, the others take the file from the cache). DEFAULT: then read as ever.
            for event in asking:
                event.wait(5)
            return mock.DEFAULT

        self.lean.side_effect = wait_for_the_others
        found, errors = {}, []

        def ask(number):
            try:
                if number:
                    asking[number - 1].set()
                found[number] = advcache.get(self.cache, run_dir)
            except Exception as error:      # shown by the assertion below
                errors.append(error)

        threads = [threading.Thread(target=ask, args=(number,)) for number in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        self.assertEqual((errors, sorted(found)), ([], [0, 1, 2]))
        self.assertEqual(self.readings(), (1, 0), "one reading for three requests")
        self.same(found[1], found[0])
        self.same(found[2], found[0])
        self.assertEqual(self.cached(), [os.path.basename(run_dir) + ".rbfc"])

    def test_a_request_that_waited_takes_what_the_other_wrote(self):
        # What a request does that found no cache and then waited for another one's reading: build() looks at the
        # cache once more before it reads.
        run_dir, _info = self.run_folder()
        first = advcache.build(self.cache, run_dir)
        self.same(advcache.build(self.cache, run_dir), first)
        self.assertEqual(self.readings(), (1, 0))

    def test_a_cache_that_cannot_be_written_still_answers(self):
        run_dir, info = self.run_folder()
        other, _info = self.run_folder(run_id="20261215T070000Z-alder-a")
        with mock.patch.object(advcache, "write_file", side_effect=OSError("the disk is full")) as write:
            first = advcache.get(self.cache, run_dir)
            self.assertEqual(first.header["frames"], len(info["stamps"]))
            self.same(advcache.get(self.cache, run_dir), first)
            self.same(advcache.get(self.cache, run_dir, may_read=False), first)
            self.assertEqual(advcache.state(self.cache, run_dir), "ready")
            self.assertEqual((self.lean.call_count, write.call_count), (1, 1), "two requests, one reading")
            self.assertEqual(self.cached(), [])
            # Kept while the run's files are what they were read from.
            with open(os.path.join(run_dir, "scenario.jsonl"), "ab") as handle:
                handle.write(b"\n")
            self.assertIsNone(advcache.load(self.cache, run_dir))
            second = advcache.get(self.cache, run_dir)
            self.assertEqual(self.lean.call_count, 2)
            self.same(advcache.load(self.cache, run_dir), second)
            # One run is kept, the last: a reading of another run takes its place.
            advcache.get(self.cache, other)
            self.assertIsNone(advcache.load(self.cache, run_dir))
            self.assertIsNotNone(advcache.load(self.cache, other))
        # The file can be written again: the next reading writes it, and nothing is kept in memory.
        third = advcache.get(self.cache, run_dir)
        self.assertEqual(self.lean.call_count, 4)
        self.assertEqual(self.cached(), [os.path.basename(run_dir) + ".rbfc"])
        self.assertIsNone(advcache.load(self.cache, other))
        self.same(advcache.get(self.cache, run_dir), third)
        self.assertEqual(self.lean.call_count, 4)

    def test_a_file_that_cannot_be_put_in_place_leaves_nothing_behind(self):
        run_dir, _info = self.run_folder()
        with mock.patch.object(advcache.fileio, "replace", side_effect=PermissionError("held open elsewhere")):
            first = advcache.get(self.cache, run_dir)
            self.same(advcache.get(self.cache, run_dir), first)
        self.assertEqual((self.lean.call_count, self.cached()), (1, []), "no .tmp file stays in the folder")

    def test_keep_after_a_run(self):
        cfg = {"work_dir": os.path.join(self.root, "data")}
        run_dir, info = self.run_folder()
        self.assertEqual(advcache.keep(cfg, run_dir), len(info["stamps"]))
        path = advcache.path_of(paths.advanced_cache_dir(cfg), info["run"]["id"])
        self.assertTrue(path.startswith(os.path.join(self.root, "data", "cache", "advanced", "frames") + os.sep))
        self.assertEqual(advcache.read_header(path)["frames"], len(info["stamps"]))
        self.assertEqual(advcache.state(paths.advanced_cache_dir(cfg), run_dir), "ready")
        # Kept once: a second call reads nothing and says the same.
        self.assertEqual(advcache.keep(cfg, run_dir), len(info["stamps"]))
        self.assertEqual(self.readings(), (1, 0))
        # A run without a frame file has nothing to keep; a folder without run.json is no error either.
        bare, _info = self.run_folder(run_id="20261215T070000Z-alder-a", capture=False)
        self.assertIsNone(advcache.keep(cfg, bare))
        empty = os.path.join(self.runs, "20261215T080000Z-alder-a")
        os.makedirs(empty)
        self.assertIsNone(advcache.keep(cfg, empty))
        only_frames, _info = self.run_folder(run_id="20261215T090000Z-alder-a", run_json=False, events=False)
        self.assertIsNone(advcache.keep(cfg, only_frames), "no clock to place the frames with")
        no_record, info = self.run_folder(run_id="20261215T100000Z-alder-a", run_json=False)
        self.assertEqual(advcache.keep(cfg, no_record), len(info["stamps"]), "the events say how fast the clock ran")
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))),
                         ["20261215T061500Z-alder-a.rbfc", "20261215T100000Z-alder-a.rbfc"])

    def test_keep_gives_way_to_a_reading_that_is_on(self):
        """A run's end never waits behind a first reading the page began (an hour's flight takes seconds): keep
        says Busy at once, the run goes on to its clean-up, and the page reads the run when it is opened."""
        cfg = {"work_dir": self.root}
        run_dir, info = self.run_folder()
        said = []

        def keep():
            try:
                said.append(advcache.keep(cfg, run_dir))
            except Exception as error:      # shown by the assertion below
                said.append(error)

        with advcache._reading:             # a reading of another run is on
            thread = threading.Thread(target=keep, daemon=True)
            thread.start()
            thread.join(30)
            self.assertFalse(thread.is_alive(), "keep waited for the reading that is on")
        self.assertEqual([(type(item), str(item)) for item in said],
                         [(advcache.Busy, "rbench is reading the frames of another run")])
        self.assertEqual((self.readings(), self.cached()), ((0, 0), []))
        self.assertEqual(advcache.keep(cfg, run_dir), len(info["stamps"]))
        self.assertEqual(self.readings(), (1, 0))

    def test_little_endian_on_disk(self):
        run_dir, info = self.run_folder(capture_options={"dropped": lambda stamp: stamp % 700_000 == 0})
        found = advcache.get(self.cache, run_dir)
        with open(advcache.path_of(self.cache, info["run"]["id"]), "rb") as handle:
            data = handle.read()
        self.assertEqual(data[:8], b"RBFRAME1")
        (length,) = struct.unpack("<I", data[8:12])
        self.assertEqual(json.loads(data[12:12 + length].decode("ascii")), found.header)
        stamps = 12 + length
        count = len(found.qpc)
        self.assertEqual(data[stamps:stamps + 8], struct.pack("<q", found.qpc[0]))
        self.assertEqual(data[stamps + 8 * (count - 1):stamps + 8 * count], struct.pack("<q", found.qpc[-1]))
        self.assertEqual(data[stamps + 8 * count:-4], bytes(found.never))
        self.assertEqual(sum(data[stamps + 8 * count:-4]), sum(1 for stamp in info["stamps"] if stamp % 700_000 == 0))
        self.assertEqual(data[-4:], struct.pack("<I", zlib.crc32(data[:-4])))
        self.assertEqual(len(data), stamps + 9 * count + 4)


class TheFoldersSize(Folder):
    def filler(self, number, size=1000):
        """A file of the folder with a time of its own: the higher the number, the later it was used."""
        os.makedirs(self.files, exist_ok=True)
        path = os.path.join(self.files, "filler-%02d.rbfc" % number)
        with open(path, "wb") as handle:
            handle.write(b"x" * size)
        used = (1_000_000_000 + number * 86_400) * 1_000_000_000         # days apart, long ago
        os.utime(path, ns=(used, used))
        return path

    def test_the_folder_is_kept_under_its_limit(self):
        # Made in another order than they were used: the time of use decides, not the name or the making.
        made = {number: self.filler(number) for number in (4, 9, 0, 7, 2, 5, 1, 8, 3, 6)}
        names = [os.path.basename(made[number]) for number in range(10)]
        self.assertEqual(advcache.trim(self.files, limit=10_000), [], "at its limit, not over it")
        self.assertEqual(advcache.trim(self.files, limit=50_000), [])
        # 10,000 bytes against a limit of 5,000: the files used longest ago go until 4,500 or less are left.
        self.assertEqual(advcache.trim(self.files, limit=5000), names[:6])
        self.assertEqual(self.cached(), names[6:])
        # A file in `keep` stays, however long ago it was used.
        self.assertEqual(advcache.trim(self.files, limit=3000, keep=(made[6],)), names[7:9])
        self.assertEqual(self.cached(), [names[6], names[9]])
        self.assertEqual(advcache.trim(os.path.join(self.root, "no such folder")), [])

    def test_a_file_that_is_used_is_the_last_to_go(self):
        run_dir, info = self.run_folder()
        advcache.get(self.cache, run_dir)
        path = advcache.path_of(self.cache, info["run"]["id"])
        size = os.path.getsize(path)
        fillers = [os.path.basename(self.filler(number, size)) for number in range(1, 10)]
        long_ago = 1_000_000_000 * 1_000_000_000
        os.utime(path, ns=(long_ago, long_ago))                     # of all ten files the one used longest ago
        self.assertIsNotNone(advcache.load(self.cache, run_dir))    # ... and now the one used last
        # Ten files of one size against a limit of five: six go, and the run's file is not among them.
        self.assertEqual(advcache.trim(self.files, limit=5 * size), fillers[:6])
        self.assertEqual(self.cached(), sorted(fillers[6:] + [os.path.basename(path)]))
        self.assertEqual(self.readings(), (1, 0))
        # Not used again and the oldest by its time: now it is the first to go.
        os.utime(path, ns=(long_ago, long_ago))
        self.assertEqual(advcache.trim(self.files, limit=3 * size), [os.path.basename(path), fillers[6]])

    def test_a_first_reading_trims_the_folder(self):
        run_dir, info = self.run_folder()
        for number in range(5):
            self.filler(number)
        with mock.patch.object(advcache, "MAX_BYTES", 3000):
            advcache.get(self.cache, run_dir)
        # The fillers went, oldest first, and the file just written stays although it alone is over the limit.
        self.assertEqual(self.cached(), [info["run"]["id"] + ".rbfc"])


if __name__ == "__main__":
    unittest.main()
