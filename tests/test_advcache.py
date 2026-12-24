# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advcache: the frames of a run in a compact file, for the Advanced tab.

So far: the file's form (a written file reads back; a file that is not whole is as good as none), what a cache is
made from, and the reading of a run's own files into Frames with the figures of every pass. The runs are the two
small ones of tests/fixtures/advanced/make_runs.py, made once into a temporary folder.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import json
import shutil
import unittest
from unittest import mock

import core_support
from rbench import advcache, frames, stats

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
                self.assertIn(header["reader"], ("lean", "full"))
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


if __name__ == "__main__":
    unittest.main()
