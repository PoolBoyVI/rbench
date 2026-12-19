# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""lab.py: a timed run as a report for the PortWatch Lab (the numbers its form asks for and the frame-time log it
reads), the standard a timed run can be started to, and its checks and export. Fake mode and constructed frames;
nothing is sent anywhere."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import csv
import io
import json
import unittest
from unittest import mock

import core_support
from rbench import checks_api, cli, export, lab, presentmon, report, timed, winutil


class Numbers(unittest.TestCase):
    def test_the_labs_own_summary(self):
        # 300 frames of 20 ms and three of 100 ms: the slowest 1 % are those three.
        times = [20.0] * 300 + [100.0] * 3
        found = lab.frame_stats(times)
        self.assertEqual((found["frames"], found["seconds"], found["avg"], found["low1"]), (303, 6.3, 48.1, 10.0))
        self.assertIsNone(lab.frame_stats([]))
        # Fewer than 100 frames: the slowest one frame.
        self.assertEqual(lab.frame_stats([10.0] * 9 + [50.0])["low1"], 20.0)
        # Halves round up, as the Lab's page rounds.
        self.assertEqual(lab._half_up(0.25, 1), 0.3)
        self.assertEqual(lab._half_up(62.449, 1), 62.4)

    def test_lowest_and_highest_whole_second(self):
        # One second at 50 fps, one at 25 fps, then a part of a second that is not counted.
        times = [20.0] * 50 + [40.0] * 25 + [20.0] * 10
        self.assertEqual(lab.second_rates(times), (25, 50))
        self.assertEqual(lab.second_rates([20.0] * 60), (None, None))

    def test_the_standard_a_tester_can_name(self):
        record = lab.standard_record("dlss")
        self.assertEqual((record["name"], record["upscaler"], record["upscaler_words"]),
                         (lab.NAME, "dlss", "DLSS, on Quality"))
        self.assertIn("3840x2160", record["rule"])
        self.assertIn("No driver upscaling and no frame generation", record["rule"])
        with self.assertRaises(ValueError):
            lab.standard_record("none")
        self.assertEqual(sorted(lab.UPSCALERS), ["dlss", "fsr", "game", "xess"])
        self.assertGreater(lab.MIN_RUN_SECONDS, lab.LOG_RULE["min_seconds"])


def machine(display="3840x2160@60"):
    return {"gpu": "Test adapter", "gpu_vendor": "other", "driver": "1.0", "display": display,
            "on_battery": False, "power_plan": "Balanced", "quiet": True, "cpu_load_percent": 1.0,
            "gpu_utilization_percent": 1.0, "sample_s": 0.0}


class Runs(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "",
                                             "RBENCH_FAKE_DISPLAY": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def fly(self, display="3840x2160@60", **options):
        options.setdefault("process", timed.FAKE_EXE)
        options.setdefault("scene", "Beach")
        with mock.patch.object(winutil, "machine_state", side_effect=lambda sample_s=2.0: machine(display)):
            return timed.run(self.cfg, out=io.StringIO(), quiet_sample_s=0.0, **options)

    def loaded(self, result):
        with open(os.path.join(result["run_dir"], "run.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def test_a_run_to_the_standard_records_what_the_tester_said(self):
        result = self.fly(standard=lab.NAME, upscaler="fsr")
        self.assertEqual(result["status"], "complete")
        run = self.loaded(result)
        self.assertEqual(run["timed"]["seconds"], lab.DEFAULT_RUN_SECONDS)
        self.assertEqual((run["timed"]["standard"]["name"], run["timed"]["standard"]["upscaler"]), (lab.NAME, "fsr"))
        self.assertTrue(lab.is_standard_run(run))
        # Another test than the same scene without the standard: they are not ranked together.
        self.assertEqual(run["route"]["fingerprint"], timed.fingerprint("Beach", lab.DEFAULT_RUN_SECONDS, lab.NAME))
        self.assertNotEqual(run["route"]["fingerprint"], timed.fingerprint("Beach", lab.DEFAULT_RUN_SECONDS))
        with open(os.path.join(result["run_dir"], "checks.json"), encoding="utf-8") as handle:
            status = {item["id"]: item["status"] for item in json.load(handle)["checks"]}
        self.assertEqual((status["lab.output"], status["lab.log"]), ("pass", "pass"))
        with open(os.path.join(result["run_dir"], "report.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("The player says they played to the PortWatch Lab standard, with FSR, on Quality (said, not "
                      "checked) |", text)
        self.assertIn("Note: the PortWatch Lab standard reads: Ray tracing on;", text)
        self.assertEqual(report.run_summary(result["run_dir"])["standard"], lab.NAME)

    def test_a_desktop_that_is_not_4k_warns(self):
        result = self.fly(display="2560x1440@144", standard=lab.NAME, upscaler="dlss")
        with open(os.path.join(result["run_dir"], "checks.json"), encoding="utf-8") as handle:
            checks = {item["id"]: item for item in json.load(handle)["checks"]}
        self.assertEqual(checks["lab.output"]["status"], "warn")
        self.assertIn("2560x1440", checks["lab.output"]["observed"])
        detail = report.run_detail(result["run_dir"])
        self.assertTrue(any("2560x1440" in note for note in detail["lab"]["notes"]))
        self.assertIn("smaller than the standard's output", checks["lab.output"]["observed"])
        # Live re-test: a 16:10 panel (3840x2400) is larger than the standard's output, which the rule did not say.
        advice = lab.output_advice("3840x2400@120")
        self.assertIn("a borderless game draws at the desktop's size, so its output was most likely 3840x2400",
                      advice)
        self.assertIn("Set Windows' display resolution to 3840x2160 for the test", advice)
        self.assertIn("rbench reads only the desktop and still says this", advice)
        self.assertLessEqual(len("3840x2400@120: " + advice), 300, "it stands whole in a check's found text")
        self.assertIn("set the desktop to 3840x2160", lab.output_advice("unreadable"))

    def test_what_is_refused(self):
        for wrong in ({"standard": lab.NAME}, {"standard": lab.NAME, "upscaler": "none"},
                      {"standard": "other", "upscaler": "dlss"}, {"upscaler": "dlss"},
                      {"standard": lab.NAME, "upscaler": "dlss", "seconds": 60}):
            with self.assertRaises(timed.TimedRefused) as caught:
                self.fly(**wrong)
            self.assertEqual(caught.exception.code, "invalid", wrong)
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))
        self.assertEqual(self.fly(standard=lab.NAME, upscaler="dlss", seconds=lab.MIN_RUN_SECONDS)["status"],
                         "complete")

    def test_a_run_without_the_standard_has_no_lab_checks_but_a_lab_card(self):
        result = self.fly()
        with open(os.path.join(result["run_dir"], "checks.json"), encoding="utf-8") as handle:
            ids = [item["id"] for item in json.load(handle)["checks"]]
        self.assertEqual([name for name in ids if name.startswith("lab.")], [])
        card = report.run_detail(result["run_dir"])["lab"]
        self.assertEqual((card["title"], card["standard"], card["usable"]), (lab.TITLE, None, False))
        self.assertTrue(any("fake run" in problem for problem in card["problems"]))
        self.assertTrue(any("not started to the Lab's standard" in note for note in card["notes"]))

    def test_the_command_line_flag(self):
        arguments = cli.build_parser().parse_args(["timed", "game.exe", "--scene", "Beach", "--lab", "xess"])
        self.assertEqual(arguments.lab, "xess")
        out = io.StringIO()
        with mock.patch.object(winutil, "machine_state", side_effect=lambda sample_s=2.0: machine()):
            self.assertEqual(cli.cmd_timed(self.cfg, timed.FAKE_EXE, "Beach", None, 3, "", out, "xess"), 0,
                             out.getvalue())
        self.assertIn("to the PortWatch Lab standard, as the player says: XeSS, on Ultra Quality", out.getvalue())


def constructed_run(folder, seconds, flags=(), display="3840x2160@60", standard=True):
    """A timed run's folder without the wait: the marks of a recording `seconds` long and the synthetic capture's
    frames around them (FakeCapture's own writer), then analysed and checked as a run is."""
    from rbench import analyse
    hz = 10000000
    start = 5000 * hz
    marks = [("anchor", "timed", -3.0), ("pass", "1", -3.0), ("setup", "spawn", -3.0), ("phase", "warmup", -3.0),
             ("phase", "flight", 0.0), ("checkpoint", "quarter", seconds / 4.0), ("checkpoint", "half", seconds / 2.0),
             ("checkpoint", "three_quarters", seconds * 0.75), ("finish", "flyover", float(seconds)),
             ("finish", "session", float(seconds))]
    with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
        for event, name, at in marks:
            handle.write(json.dumps({"event": event, "name": name, "qpc_ticks": start + int(at * hz),
                                     "qpc_hz": hz}) + "\n")
    capture = presentmon.FakeCapture("", "", folder, "game.exe")
    capture.set_process_id(777)
    rows = capture._write(start - 4 * hz, start + int((seconds + 1) * hz), hz)
    run = {"schema": "rbench-run-2", "id": os.path.basename(folder), "mode": "timed", "status": "complete",
           "failure": None, "flags": list(flags), "qpc_hz": hz, "created_utc": "2026-01-01T00:00:00Z",
           "runner": {"name": "game", "display_name": "game", "exe_name": "game.exe", "process_id": 777},
           "preset": {"name": "as-played"}, "machine": machine(display),
           "route": {"name": "timed", "fingerprint": timed.fingerprint("Beach", seconds, lab.NAME if standard else None),
                     "zones": [1], "warm_lap": False},
           "passes": [{"pass": 1, "zone": 1, "name": "Beach", "seconds": seconds, "measured": True}],
           "timed": {"scene": "Beach", "seconds": seconds, "target_alive_at_end": True,
                     "foreground": {"polls": 100, "hits": 100},
                     "memory": {"working_set_peak_mb": 8192.0, "private_peak_mb": 9216.0, "samples": 60},
                     "standard": lab.standard_record("dlss") if standard else None},
           "capture": {"backend": "direct", "tool": "constructed", "session": "test", "capture_exit": 0,
                       "stop_exit": 0, "csv_exists": True, "events_lost": 0, "buffers_lost": 0,
                       "realtime_buffers_lost": 0, "stderr": "", "rows": rows, "problems": []},
           "display_state": {"start": None, "end": None}}
    with open(os.path.join(folder, "run.json"), "w", encoding="utf-8") as handle:
        json.dump(run, handle)
    analyse.analyse_run(folder)
    return run, checks_api.run_checks(folder)


class Recording(unittest.TestCase):
    """Constructed run folders with the synthetic capture's frames: long enough for the Lab's log, or not."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.folder = os.path.join(self.work, "20260101T000000Z-game-timed")
        os.makedirs(self.folder)

    def test_the_numbers_the_log_and_the_export(self):
        run, checks = constructed_run(self.folder, lab.MIN_RUN_SECONDS)
        status = {item["id"]: item["status"] for item in checks["checks"]}
        self.assertEqual((status["lab.output"], status["lab.log"], status["timed.window"], status["capture.frames"]),
                         ("pass", "pass", "pass", "pass"), checks)
        card = report.run_detail(self.folder)["lab"]
        numbers = card["numbers"]
        self.assertEqual((card["usable"], card["problems"]), (True, []))
        self.assertGreaterEqual(numbers["seconds"], lab.LOG_RULE["min_seconds"])
        self.assertGreaterEqual(numbers["frames"], lab.LOG_RULE["min_frames"])
        self.assertAlmostEqual(numbers["avg_fps"], presentmon.FakeCapture.fps, delta=1.5)
        self.assertLessEqual(numbers["lowest_fps"], numbers["avg_fps"])
        self.assertGreaterEqual(numbers["highest_fps"], numbers["avg_fps"] - 1)
        self.assertLess(numbers["low_1pct_fps"], numbers["avg_fps"])
        self.assertEqual((numbers["ram_gb"], numbers["vram_gb"]), (8.0, None))
        self.assertEqual(card["standard"]["upscaler"], "dlss")
        self.assertEqual(card["log_name"], run["id"] + lab.LOG_SUFFIX)

        # The log: PresentMon's column names, the measured frames only, and nothing of the PC but the program.
        out = os.path.join(self.work, "out")
        os.makedirs(out)
        path = export.export_lab_log(self.folder, out)
        self.assertEqual(path, os.path.join(out, run["id"] + lab.LOG_SUFFIX))
        with open(path, encoding="utf-8", newline="") as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(tuple(rows[0]), lab.LOG_HEADER)
        self.assertEqual(len(rows) - 1, numbers["frames"])
        self.assertEqual({(row[0], row[1]) for row in rows[1:]}, {("game.exe", "777")})
        times = [float(row[3]) for row in rows[1:]]
        again = lab.frame_stats(times)
        self.assertEqual((again["frames"], again["avg"], again["low1"]),
                         (numbers["frames"], numbers["avg_fps"], numbers["low_1pct_fps"]))
        self.assertLess(max(times), lab.LOG_RULE["max_frame_ms"])
        self.assertNotIn(self.work, "".join(",".join(row) for row in rows))
        named = os.path.join(out, "mine.csv")
        self.assertEqual(export.export_lab_log(self.folder, named), named)
        with self.assertRaises(ValueError):
            export.export_lab_log(self.folder, os.path.join(out, "missing", "x.csv"))

    def test_a_recording_under_a_minute_is_not_a_log(self):
        _run, checks = constructed_run(self.folder, 59, standard=True)
        log = {item["id"]: item for item in checks["checks"]}["lab.log"]
        self.assertEqual(log["status"], "warn", log)
        card = report.run_detail(self.folder)["lab"]
        self.assertFalse(card["usable"])
        self.assertTrue(any("the Lab asks for 60 s or more" in problem for problem in card["problems"]),
                        card["problems"])

    def test_a_short_one_a_small_desktop_and_no_standard(self):
        _run, checks = constructed_run(self.folder, 8, display="1920x1080@60", standard=False)
        self.assertEqual([item["id"] for item in checks["checks"] if item["id"].startswith("lab.")], [])
        card = report.run_detail(self.folder)["lab"]
        self.assertFalse(card["usable"])
        self.assertTrue(any("frames; the Lab reads a log from 300" in problem for problem in card["problems"]))
        self.assertTrue(any("1920x1080" in note for note in card["notes"]))
        self.assertTrue(any("not started to the Lab's standard" in note for note in card["notes"]))


class Memory(unittest.TestCase):
    """A real-speed recording of a stand-in program: the program's memory is sampled while it is recorded."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = dict(core_support.fake_config(self.work), fake=False)
        image = os.path.join(self.work, "game.exe")
        with open(image, "wb") as handle:
            handle.write(b"MZ constructed, never started")
        self.memory = [{"working_set": 6 * 1024 ** 3, "private": 7 * 1024 ** 3},
                       {"working_set": 8 * 1024 ** 3, "private": 9 * 1024 ** 3}, None]
        for patch in (
                mock.patch.dict(os.environ, {"RBENCH_FAKE_DISPLAY": ""}),
                mock.patch.object(winutil, "list_processes", return_value=[{"pid": 777, "ppid": 1, "name": "game.exe"}]),
                mock.patch.object(winutil, "window_processes", return_value={777: 100}),
                mock.patch.object(winutil, "foreground_pid", return_value=777),
                mock.patch.object(winutil, "pid_alive", return_value=True),
                mock.patch.object(winutil, "process_image", return_value=image),
                mock.patch.object(winutil, "process_memory",
                                  side_effect=lambda pid: self.memory.pop(0) if self.memory else None),
                mock.patch.object(winutil, "GpuMemorySampler", lambda: self.video),
                mock.patch.object(winutil, "machine_state", side_effect=lambda sample_s=2.0: machine()),
                mock.patch.object(timed, "_tone", lambda fake, frequency: "wave")):
            patch.start()
            self.addCleanup(patch.stop)

    class Video:
        """Stands in for winutil.GpuMemorySampler: the program's video memory, sample by sample."""

        def __init__(self):
            self.values = [5 * 1024 ** 3, 11 * 1024 ** 3, None, 7 * 1024 ** 3]
            self.asked, self.closed = [], False

        def begin(self):
            return self

        def read(self, pid):
            self.asked.append(pid)
            return self.values.pop(0) if self.values else None

        def close(self):
            self.closed = True

    def test_the_peak_of_the_programs_memory(self):
        self.video = self.Video()
        result = timed.run(self.cfg, process="game.exe", scene="Beach", seconds=10, countdown=3,
                           out=io.StringIO(), quiet_sample_s=0.0,
                           capture_factory=lambda cfg, run_dir, name: presentmon.FakeCapture("", "", run_dir, name))
        self.assertEqual(result["status"], "complete", result)
        with open(os.path.join(result["run_dir"], "run.json"), encoding="utf-8") as handle:
            run = json.load(handle)
        self.assertEqual(run["timed"]["memory"], {"working_set_peak_mb": 8192.0, "private_peak_mb": 9216.0,
                                                  "vram_peak_mb": 11264.0, "samples": 2})
        self.assertEqual(set(self.video.asked), {777})
        self.assertTrue(self.video.closed, "the counter query is closed with the recording")
        detail = report.run_detail(result["run_dir"])
        self.assertEqual((detail["lab"]["numbers"]["ram_gb"], detail["lab"]["numbers"]["vram_gb"]), (8.0, 11.0))
        self.assertEqual(detail["timed"]["memory"]["vram_peak_mb"], 11264.0)
        self.assertFalse(any("video memory" in note for note in detail["lab"]["notes"]))


class Smoothness(unittest.TestCase):
    def test_counts_and_the_share_beyond_the_budget(self):
        # 96 frames of 10 ms, two of 20 ms, one of 40 ms and one of 120 ms.
        times = [10.0] * 96 + [20.0, 20.0, 40.0, 120.0]
        found = timed.smoothness(times)
        self.assertEqual((found["frames"], found["median_ms"], found["longest_ms"]), (100, 10.0, 120.0))
        self.assertEqual((found["over_16_67ms"], found["over_33_3ms"], found["over_50ms"], found["over_100ms"]),
                         (4, 2, 1, 1))
        # Twice the median is 20 ms: the frames of 20 ms are not beyond it, those of 40 and 120 ms are.
        self.assertEqual(found["stutters"], 2)
        beyond = (20 - 1000 / 60.0) * 2 + (40 - 1000 / 60.0) + (120 - 1000 / 60.0)
        self.assertAlmostEqual(found["over_60fps_budget_pct"], 100.0 * beyond / sum(times), places=2)
        self.assertIsNone(timed.smoothness([]))

    def test_a_fast_games_small_wobble_is_no_stutter(self):
        # 2 ms frames with one of 5 ms: more than twice the median, but only 3 ms longer.
        self.assertEqual(timed.smoothness([2.0] * 50 + [5.0])["stutters"], 0)
        self.assertEqual(timed.smoothness([2.0] * 50 + [7.0])["stutters"], 1)

    def test_the_video_memory_of_one_process(self):
        samples = [("pid_777_luid_0x00000000_0x0000AAAA_phys_0", 3.0 * 1024 ** 3),
                   ("pid_777_luid_0x00000000_0x0000BBBB_phys_0", 1024.0 ** 3),
                   ("pid_7770_luid_0x00000000_0x0000AAAA_phys_0", 9.0 * 1024 ** 3),
                   ("pid_12_luid_0x00000000_0x0000AAAA_phys_0", 5.0)]
        self.assertEqual(winutil.process_gpu_memory(samples, 777), 4 * 1024 ** 3)
        self.assertIsNone(winutil.process_gpu_memory(samples, 5))
        self.assertIsNone(winutil.process_gpu_memory([], 777))
        # Without a query (the counter is not there) a read answers None and never raises.
        sampler = winutil.GpuMemorySampler()
        self.assertIsNone(sampler.read(777))
        sampler.close()

    def test_the_run_page_of_a_recording(self):
        folder = os.path.join(core_support.temp_dir(), "20260101T000000Z-game-timed")
        self.addCleanup(core_support.remove_dir, os.path.dirname(folder))
        os.makedirs(folder)
        constructed_run(folder, 20, standard=False)
        extras = report.run_detail(folder)["timed"]
        self.assertGreater(extras["smoothness"]["frames"], 300)
        self.assertGreater(extras["smoothness"]["stutters"], 0, "the synthetic capture has a hitch every 97th frame")
        self.assertEqual(extras["smoothness"]["over_100ms"], 0)
        self.assertEqual(extras["memory"]["working_set_peak_mb"], 8192.0)
        self.assertIn("a stutter is a frame more than 2 times", extras["stutter_rule"])
        self.assertIsNone(report.run_detail(folder).get("problem"))


class Folders(unittest.TestCase):
    def test_a_folder_without_a_recording(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        rows, problem = lab.measured_frames(folder, {"passes": []})
        self.assertEqual(rows, [])
        self.assertIn("no finished recording", problem)
        card = lab.lab_report(folder, {"mode": "timed"})
        self.assertFalse(card["usable"])
        with self.assertRaises(ValueError):
            lab.lab_log_text(folder, {})
        self.assertFalse(checks_api.is_timed({}))


if __name__ == "__main__":
    unittest.main()
