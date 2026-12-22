# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Screenshots of the warm lap (rbench/shots.py): when they are taken, what happens when one cannot be, the files
Windows writes, and the way from a job's choice to the page."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import collections
import ctypes
import struct
import time
import unittest
from unittest import mock

import core_support
from rbench import api, analyse, jobs, report, route, runners, runone, shots, winutil

WARM = {"pass": 1, "zone": 2, "name": "downtown", "seconds": 1, "measured": False}


def jpeg_size(path):
    """(width, height) of a JPEG file, from its frame header."""
    with open(path, "rb") as handle:
        data = handle.read()
    if data[:2] != b"\xff\xd8":
        raise AssertionError("no JPEG file")
    at = 2
    while data[at + 1] not in (0xC0, 0xC1, 0xC2):
        at += 2 + struct.unpack(">H", data[at + 2:at + 4])[0]
    height, width = struct.unpack(">HH", data[at + 5:at + 9])
    return width, height


class StandIn:
    """A camera that notes when it was used, and does what the test asks."""
    made, closed, fail = [], 0, None

    def take(self, hwnd, path, small_path):
        type(self).made.append((time.perf_counter(), hwnd, os.path.basename(path)))
        if self.fail is not None:
            raise self.fail
        for name in (path, small_path):
            with open(name, "wb") as handle:
                handle.write(b"x")
        return 3840, 2160, [0, 0, 0, 0]

    def close(self):
        type(self).closed += 1


class Case(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        StandIn.made, StandIn.closed, StandIn.fail = [], 0, None


class Moments(Case):
    def shooter(self, **options):
        self.lines = []
        return shots.Shooter(self.work, self.lines.append, camera=StandIn, **options)

    def wait(self, shooter, count):
        self.assertTrue(core_support.wait_for(lambda: len(shooter.taken) + len(shooter.missed) >= count, 10))

    def test_three_pictures_counted_from_the_start_mark(self):
        shooter = self.shooter()
        began = time.perf_counter()
        shooter.flight(WARM, winutil.qpc(), 77)
        self.wait(shooter, 3)
        block = shooter.close()
        self.assertEqual([item["file"] for item in block["taken"]], ["z2-25.jpg", "z2-45.jpg", "z2-75.jpg"])
        self.assertEqual(block["missed"], [])
        for (moment, hwnd, _name), due in zip(StandIn.made, (0.25, 0.45, 0.75)):
            self.assertEqual(hwnd, 77)
            self.assertGreaterEqual(moment - began, due - 0.02)
            self.assertLess(moment - began, due + 0.2)
        first = block["taken"][0]
        self.assertEqual((first["pass"], first["zone"], first["at"], first["at_s"], first["width"], first["height"]),
                         (1, 2, 25, 0.25, 3840, 2160))
        self.assertEqual(StandIn.closed, 1)
        self.assertEqual(self.lines, ["screenshots: 3 taken"])
        self.assertEqual(shots.of_run({"screenshots": block}, self.work),
                         {"taken": [dict(item, picture=[0, 0, 3840, 2160]) for item in block["taken"]], "missed": []})
        self.assertEqual(shots.passes_with({"screenshots": block}), {1})

    def test_a_measured_flight_is_left_alone(self):
        shooter = self.shooter()
        shooter.flight(dict(WARM, measured=True), winutil.qpc(), 77)
        self.assertIsNone(shooter.thread)
        self.assertEqual(shooter.close(), {"taken": [], "missed": []})
        self.assertFalse(os.path.exists(os.path.join(self.work, shots.FOLDER)))

    def test_a_moment_that_has_passed_gives_no_picture_of_another_place(self):
        shooter = self.shooter()
        shooter.flight(WARM, winutil.qpc() - 2 * winutil.qpc_hz(), 77)
        self.wait(shooter, 3)
        block = shooter.close()
        self.assertEqual({item["reason"] for item in block["missed"]}, {shots.LATE})
        self.assertEqual((block["taken"], StandIn.made), ([], []))

    def test_what_goes_wrong_is_noted_and_goes_no_further(self):
        for error, reason in ((shots.Missed(shots.NOT_IN_FRONT), shots.NOT_IN_FRONT), (OSError("full"), "OSError: full")):
            StandIn.fail = error
            shooter = self.shooter(speed=10)
            shooter.flight(WARM, winutil.qpc(), 77)
            self.wait(shooter, 3)
            self.assertEqual({item["reason"] for item in shooter.close()["missed"]}, {reason})
            self.assertIn("3 missed (%s)" % reason, self.lines[-1])

    def test_no_camera_no_picture_and_no_failure(self):
        def broken():
            raise OSError("no gdiplus")
        shooter = shots.Shooter(self.work, lambda line: None, camera=broken)
        shooter.flight(WARM, winutil.qpc(), 77)
        self.wait(shooter, 3)
        self.assertEqual({item["reason"] for item in shooter.close()["missed"]}, {"OSError: no gdiplus"})

    def test_a_run_that_ends_early_does_not_wait_for_the_rest(self):
        shooter = self.shooter()
        shooter.flight(dict(WARM, seconds=600), winutil.qpc(), 77)
        began = time.perf_counter()
        block = shooter.close()
        self.assertLess(time.perf_counter() - began, 2)
        self.assertEqual({item["reason"] for item in block["missed"]}, {shots.ENDED})


class Clock(unittest.TestCase):
    """The route changes the game's clock during a flight: no picture may lie where it could be either."""

    def setUp(self):
        self.route = route.load_route(runners.ROUTE_NAME)

    def test_no_picture_is_near_a_change_of_the_clock(self):
        for zone in self.route["zones"]:
            for percent in shots.POINTS:
                at_s = zone["duration_s"] * percent / 100.0
                for moment, _hour in shots.clock_changes(zone)[1:]:
                    self.assertTrue(at_s < moment - 2 or at_s > moment + 10, (zone["name"], percent, moment))

    def test_the_hour_of_every_picture(self):
        hours = shots.hours_of(self.route)
        self.assertEqual([hours[1, percent] for percent in shots.POINTS], [12, 12, 22])
        self.assertEqual([hours[6, percent] for percent in shots.POINTS], [22, 12, 22])
        self.assertEqual(len(hours), 18)


class Files(Case):
    def test_only_the_modules_own_names_are_served(self):
        folder = os.path.join(self.work, shots.FOLDER)
        os.makedirs(folder)
        for name in ("z1-25.jpg", "z1-25.small.jpg", "other.jpg"):
            with open(os.path.join(folder, name), "wb") as handle:
                handle.write(b"x")
        self.assertEqual(shots.path_of(self.work, "z1-25.jpg"), os.path.join(folder, "z1-25.jpg"))
        self.assertIsNotNone(shots.path_of(self.work, "z1-25.small.jpg"))
        for name in ("other.jpg", "z1-45.jpg", "z1-50.jpg", "../run.json", "..\\run.json", "z1-25.jpg\n", "z0-25.jpg", "", None, 3):
            self.assertIsNone(shots.path_of(self.work, name), name)

    def test_a_picture_that_was_deleted_is_not_offered(self):
        item = {"file": "z1-25.jpg", "small": "z1-25.small.jpg", "pass": 1, "zone": 1, "at": 25}
        self.assertEqual(shots.of_run({"screenshots": {"taken": [item], "missed": []}}, self.work),
                         {"taken": [], "missed": []})
        for run in ({}, None, {"screenshots": None}):
            self.assertIsNone(shots.of_run(run, self.work))

    def test_one_colour(self):
        for pixels, empty in ((b"\0\0\0\0" * 64 * 64, True), (b"\0\0\0\0" * 64 * 32 + b"\5\0\0\0" * 64 * 32, False)):
            held = ctypes.create_string_buffer(pixels, len(pixels))
            self.assertEqual(shots.one_colour(ctypes.addressof(held), 64, 64), empty)

    def test_black_bars(self):
        """A picture of 90 x 40 in a file of 100 x 60, and what a dark picture or a counter on a bar does to it."""
        def bars(rows):
            pixels = b"".join(rows)
            held = ctypes.create_string_buffer(pixels, len(pixels))
            return shots.black_bars(ctypes.addressof(held), len(rows[0]) // 4, len(rows))
        black, grey = b"\0\0\0\xff", b"\0\x05\0\xff"        # the fourth byte is no colour
        inside = black * 4 + grey * 90 + black * 6
        rows = [black * 100] * 8 + [inside] * 40 + [black * 100] * 12
        self.assertEqual(bars(rows), [4, 8, 6, 12])
        self.assertEqual(bars([inside] * 60), [4, 0, 6, 0])
        self.assertEqual(bars([black * 100] * 60), [33, 20, 33, 20])
        self.assertEqual(bars([black * 50 + grey + black * 49] + rows[1:]), [4, 0, 6, 12])

    def test_the_bars_of_a_run(self):
        """The narrowest of the run at each side, the same at opposite sides, and none where none were measured."""
        def taken(bars, height=2400):
            return {"width": 3840, "height": height, "bars": bars}
        dark, counter, day = taken([0, 700, 0, 800]), taken([0, 20, 0, 120]), taken([0, 120, 0, 120])
        self.assertEqual([item["picture"] for item in shots.with_picture([dark, counter, day, taken([0] * 4, 2160)])],
                         [[0, 120, 3840, 2160]] * 3 + [[0, 0, 3840, 2160]])
        old = {"width": 3840, "height": 2400}
        self.assertEqual(shots.with_picture([old]), [old])

    def test_practice_pictures_differ_by_place_and_moment(self):
        seen = {shots.practice_picture(zone, percent, 96, 54) for zone in range(1, 7) for percent in shots.POINTS}
        self.assertEqual(len(seen), 18)
        self.assertEqual({len(picture) for picture in seen}, {96 * 54 * 4})


@unittest.skipUnless(os.name == "nt", "Windows' own drawing")
class OnWindows(Case):
    def camera(self, kind):
        made = kind()
        self.addCleanup(made.close)
        return made

    def test_the_two_files(self):
        path, small = (os.path.join(self.work, name) for name in ("z3-45.jpg", "z3-45.small.jpg"))
        self.assertEqual(self.camera(shots.PracticeCamera).take(None, path, small), (960, 540, [0, 0, 0, 0]))
        self.assertEqual((jpeg_size(path), jpeg_size(small)), ((960, 540), (480, 270)))

    def test_a_folder_that_is_not_there(self):
        gone = os.path.join(self.work, "gone", "z3-45.jpg")
        with self.assertRaises(OSError):
            self.camera(shots.PracticeCamera).take(None, gone, gone)

    def test_the_inside_of_a_window_as_the_screen_shows_it(self):
        """A window that is white on its left and dark on its right half, at a known place."""
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.CreateWindowExW.restype = ctypes.c_void_p
        user32.CreateWindowExW.argtypes = [ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32] + \
            [ctypes.c_int] * 4 + [ctypes.c_void_p] * 4
        user32.UpdateWindow.argtypes = user32.DestroyWindow.argtypes = [ctypes.c_void_p]
        camera, kept = self.camera(shots.Camera), {}
        popup, visible, child, white, black, topmost = 0x80000000, 0x10000000, 0x40000000, 0x6, 0x4, 0x8
        window = user32.CreateWindowExW(topmost, "STATIC", "", popup | visible | white, 40, 40, 400, 200, None, None,
                                        None, None)
        self.assertTrue(window)
        self.addCleanup(user32.DestroyWindow, window)
        inner = user32.CreateWindowExW(0, "STATIC", "", child | visible | black, 200, 0, 200, 200, window, None, None,
                                       None)
        for one in (window, inner):
            user32.UpdateWindow(one)
        time.sleep(0.5)

        def save(bits, width, height, path, small_path):
            kept.update(size=(width, height), row=ctypes.string_at(bits.value + 100 * width * 4, width * 4))
        with mock.patch.object(camera, "save", side_effect=save), \
                mock.patch.object(winutil, "is_foreground", return_value=False):
            with self.assertRaisesRegex(shots.Missed, shots.NOT_IN_FRONT):
                camera.take(window, "a", "b")
        for looks in ([["other.exe"]], [[], ["other.exe", "third.exe"]]):   # before the copy, and after it
            with mock.patch.object(camera, "save", side_effect=save), \
                    mock.patch.object(winutil, "is_foreground", return_value=True), \
                    mock.patch.object(winutil, "covering", side_effect=looks):
                with self.assertRaises(shots.Missed) as missed:
                    camera.take(window, "a", "b")
                self.assertEqual(str(missed.exception), shots.COVERED % ", ".join(looks[-1]))
        self.assertEqual(kept, {}, "nothing of the other program was saved")
        with mock.patch.object(camera, "save", side_effect=save), \
                mock.patch.object(winutil, "is_foreground", return_value=True):
            try:
                camera.take(window, "a", "b")
            except (shots.Missed, OSError) as error:
                self.skipTest("this session has no screen to copy: %s" % error)
        self.assertEqual(kept["size"], (400, 200))
        # Windows' "black" control is a dark grey one on some versions.
        self.assertEqual(kept["row"][100 * 4:100 * 4 + 3], b"\xff\xff\xff")
        self.assertLess(max(kept["row"][300 * 4:300 * 4 + 3]), 0x80)

    def test_a_window_that_is_gone_or_minimised(self):
        camera = self.camera(shots.Camera)
        with self.assertRaisesRegex(shots.Missed, shots.NO_WINDOW):
            camera.take(None, "a", "b")
        with self.assertRaisesRegex(shots.Missed, shots.NO_WINDOW):
            camera.take(0x7FFFFFF0, "a", "b")


class Way(Case):
    """From the job's choice to the run's record and the page."""

    def test_the_choice_travels_only_when_made_and_needs_the_warm_lap(self):
        cfg = core_support.fake_config(self.work)
        self.assertNotIn("screenshots", jobs.normalize(cfg, {"runs": ["alder"], "warm": True}))
        self.assertNotIn("screenshots", jobs.normalize(cfg, {"runs": ["alder"], "warm": True, "screenshots": False}))
        self.assertIs(jobs.normalize(cfg, {"runs": ["alder"], "warm": True, "screenshots": True})["screenshots"], True)
        for wrong in ({"warm": False, "screenshots": True}, {"warm": True, "screenshots": "yes"}):
            with self.assertRaises(jobs.UsageError):
                jobs.normalize(cfg, dict({"runs": ["alder"]}, **wrong))
        self.assertEqual(core_support.run_fake(self.work, screenshots=True, warm=False)["code"], runone.EXIT_USAGE)

    def test_a_practice_run_with_screenshots(self):
        result = core_support.run_fake(self.work, zones="4", warm=True, screenshots=True)
        self.assertEqual(result["code"], 0, result["output"])
        block = result["record"]["screenshots"]
        self.assertEqual([(item["file"], item["pass"]) for item in block["taken"]],
                         [("z4-25.jpg", 1), ("z4-45.jpg", 1), ("z4-75.jpg", 1)], result["output"])
        self.assertEqual([item["hour"] for item in block["taken"]], [12, 12, 22])
        shown = [dict(item, picture=[0, 0, 960, 540]) for item in block["taken"]]
        detail = report.run_detail(result["run_dir"])
        self.assertEqual(detail["screenshots"], {"taken": shown, "missed": []})
        self.assertEqual([item["name"] for item in detail["files"] if shots.FOLDER in item["name"]],
                         ["screenshots (6 files)"])
        self.assertEqual(report.compare_data([result["run_dir"]], include_invalid=True)["runs"][0]["screenshots"],
                         shown)
        served = api.Api(core_support.fake_config(self.work)).handle(
            "GET", "/api/runs/%s/screenshots/z4-25.jpg" % result["record"]["id"])
        self.assertEqual((served.status, served.content_type, served.payload()[:2]), (200, "image/jpeg", b"\xff\xd8"))

    def test_a_run_without_them_says_nothing(self):
        result = core_support.run_fake(self.work, zones="4", warm=True)
        self.assertNotIn("screenshots", result["record"])
        self.assertIsNone(report.run_detail(result["run_dir"])["screenshots"])
        self.assertFalse(os.path.exists(os.path.join(result["run_dir"], shots.FOLDER)))

    def test_taking_them_does_not_make_the_run_look_faulty(self):
        """Copying the screen can change the present mode for a moment: a remark for a lap with screenshots, still a
        warning for every other."""
        def health(run):
            diagnostics = {"other_swap_chain_presents": 0, "dropped_share": 0.0, "frames_cover_share": 1.0,
                           "present_modes": ["Composed: Flip", "Hardware: Independent Flip"]}
            entries = [{"zone": 1, "pass": number, "samples": 9, "presents": 10, "window_s": 0.3,
                        "diagnostics": diagnostics} for number in (1, 2)]
            capture = collections.defaultdict(lambda: None, health=collections.defaultdict(
                lambda: None, problems=[], file_exists=True, rows=0, applications=[], swap_chains=1))
            return analyse._capture_health(run, capture, [], entries, 10000000)
        plain = health({})
        self.assertEqual(len(plain["warnings"]), 2)
        shot = health({"screenshots": {"taken": [{"pass": 1}], "missed": []}})
        self.assertEqual([text[:15] for text in shot["warnings"]], ["zone 1 (pass 2)"])
        self.assertTrue([text for text in shot["notes"] if "while screenshots were taken" in text], shot)


if __name__ == "__main__":
    unittest.main()
