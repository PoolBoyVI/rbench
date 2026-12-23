# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""gamelog.py: what the game's own log says about a timed run's recording (frame generation, the picture's size), and
what the run's checks, its card for the PortWatch Lab and Compare make of it. Constructed logs only."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import unittest
from unittest import mock

import core_support
from rbench import checks_api, gamelog, lab, lock, logcheck, plainwords, report, timed, winutil

T0 = logcheck.parse_utc("2026-01-01T12:00:00Z")         # the recording begins here in these logs
LENGTH = 120
OFF = "dlss           frame generation off at the start; changed in the layer's menu, made at the first present"
TWICE = "dlss           frame generation by DLSS at the start, 1 generated to each frame (2x); changed in the layer's menu"


def at(seconds, text):
    """A timed line of a runner's log, `seconds` after the recording began."""
    return "%s  INFO alder_gpu::layer: %s" % (logcheck.format_utc(T0 + int(seconds * 1000000)), text)


def state(seconds, ratio, asked=2):
    return at(seconds, "fg_state backend=streamline req_mult=%d eff_mult=2 presented_per_real=%.2f status=ok "
                       "vram_est_mib=312 tag_drops=0 watchdog_rearms=0" % (asked, ratio))


def feature(seconds, render, output="3840x2160"):
    return at(seconds, "DLSS: feature made render=%s output=%s perf_quality=1 preset=\"K\" flags=0x4b "
                       "ray_reconstruction=true" % (render, output))


def said(*lines):
    return gamelog.frame_generation(logcheck.parse_log("\n".join(lines)), T0, T0 + LENGTH * 1000000)


class FrameGeneration(unittest.TestCase):
    def test_on_for_the_whole_recording(self):
        found = said(TWICE, at(-90, "DLSS frame generation: on, 1 generated to each frame of the title (2x)"),
                     *[state(second, 2.0 if second % 7 else 1.98) for second in range(-60, 125)])
        self.assertEqual((found["state"], found["factor"]), ("on", 2.0))
        self.assertIn("presented_per_real=2.00", found["line"])
        self.assertNotIn("2026-01-01", found["line"], "the message, without its time")

    def test_a_runner_that_says_it_only_when_it_is_switched(self):
        self.assertEqual(said(OFF, at(-90, "DLSS frame generation: on, 2 generated to each frame of the title (3x)"),
                              at(-80, "something else"))["state"], "on")
        self.assertEqual(said(OFF, at(-90, "DLSS frame generation: on, 2 generated to each frame of the title (3x)"),
                              at(-80, "something else"))["factor"], 3.0)
        switched_off = said(TWICE, at(-90, "DLSS frame generation: on, 1 generated to each frame of the title (2x)"),
                            at(-20, "frame generation: off; the title's frames are presented as they are"))
        self.assertEqual(switched_off["state"], "off")
        self.assertEqual(said(TWICE, at(-9, "DLSS frame generation is off for the rest of the run: no fence"))["state"],
                         "off")

    def test_the_other_ways_a_running_generator_is_told(self):
        each = said(OFF, at(30, "DLSS frame generation: running status=0x0 presented_each=2 most_generated=3"))
        self.assertEqual((each["state"], each["factor"]), ("on", 2.0))
        shown = said(OFF, at(30, "XeSS frame generation: 50.0 presents a second, 149.0 pictures shown; between "
                                 "presents longest 31.0 ms"))
        self.assertEqual((shown["state"], shown["factor"]), ("on", 2.98))
        self.assertEqual(said(OFF, at(30, "XeSS frame generation: 0.0 presents a second, 0.0 pictures shown"))["state"],
                         "off")

    def test_one_look_without_a_generated_picture_is_not_off(self):
        # The sample logs of play sessions with 2x: the line that comes every ten seconds tells of one present only,
        # and often says 1 while the generator runs.
        switched = at(-90, "DLSS frame generation: on, 1 generated to each frame of the title (2x)")
        looks = [at(second, "DLSS frame generation: running status=0x0 presented_each=1 most_generated=1")
                 for second in range(-60, 120, 10)]
        self.assertEqual((said(TWICE, switched, *looks)["state"], said(TWICE, switched, *looks)["factor"]),
                         ("unsure", 2.0))
        self.assertEqual(said(TWICE, switched, *(looks + [at(65, "DLSS frame generation: running status=0x0 "
                                                                 "presented_each=2 most_generated=1")]))["state"], "on")
        for name in ("alder-0.7.4-play.log", "birch-1.1.0-play.log", "spruce-2.7-play.log"):
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", name), "rb") as handle:
                log = logcheck.parse_log(handle.read())
            found = gamelog.frame_generation(log, log.first_us + (log.last_us - log.first_us) // 2, log.last_us)
            self.assertNotEqual(found["state"], "off", name)

    def test_off(self):
        self.assertEqual(said(OFF)["state"], "off")
        self.assertEqual(said(OFF, state(10, 1.0, asked=1), state(11, 1.0, asked=1))["state"], "off")
        # Its line comes every second while it runs: none during the recording means that it was switched off.
        self.assertEqual(said(TWICE, *[state(second, 2.0) for second in range(-60, -10)])["state"], "off")
        # The other line comes every ten seconds, and switching off has a line of its own: that one is missing here.
        self.assertEqual(said(TWICE, at(-90, "DLSS frame generation: on, 1 generated to each frame of the title (2x)"),
                              at(-60, "DLSS frame generation: running status=0x0 presented_each=2"))["state"], "unsure")
        # The line written just after the start tells of the second before it.
        self.assertEqual(said(TWICE, state(-0.5, 2.0), state(0.5, 2.0))["state"], "off")

    def test_on_for_a_part(self):
        self.assertEqual(said(OFF, at(40, "DLSS frame generation: on, 1 generated to each frame of the title (2x)"),
                              state(42, 2.0))["state"], "part")
        self.assertEqual(said(TWICE, state(5, 2.0), state(6, 2.0), state(7, 1.0, asked=1))["state"], "part")
        self.assertEqual(said(TWICE, state(5, 2.0), state(6, 2.0), state(7, 1.0))["state"], "on", "paused in a menu")
        # Switched off on the way, with nothing said before that but that it was on.
        self.assertEqual(said(TWICE, at(-90, "DLSS frame generation: on, 1 generated to each frame of the title (2x)"),
                              at(60, "frame generation: off; the title's frames are presented as they are"))["state"],
                         "part")
        # Switched off on the way after lines that show nothing of what it made: no guess.
        self.assertEqual(said(TWICE, at(-90, "DLSS frame generation: on, 1 generated to each frame of the title (2x)"),
                              at(-20, "DLSS frame generation: running status=0x0 presented_each=1"),
                              at(60, "frame generation: off; the title's frames are presented as they are"))["state"],
                         "unsure")
        # Made anew while it was on already: that is not a part.
        self.assertEqual(said(TWICE, state(-1, 2.0),
                              at(3, "DLSS frame generation: on, 2 generated to each frame of the title (3x)"),
                              state(5, 3.0))["state"], "on")

    def test_not_known_is_not_off(self):
        self.assertEqual((said(TWICE)["state"], said(TWICE)["factor"]), ("unsure", 2.0))
        self.assertIsNone(said("console        Xbox Series X", at(3, "Streamline: on; version 2")))
        self.assertIsNone(said())
        for other in ("frame generation: one more set of pictures for the presents' own queue",
                      "XeSS frame generation: generating failed; paused for this frame",
                      "DLSS frame generation is on but generated nothing for 600 frames: no inputs"):
            self.assertIsNone(said(at(5, other)), other)

    def test_what_is_on_now(self):
        def now(*lines):
            return gamelog.on_now(logcheck.parse_log("\n".join(lines)), T0)

        self.assertEqual(now(TWICE, state(-1, 2.0)), (True, 2.0))
        self.assertEqual(now(TWICE, state(-1, 1.0)), (True, 2.0), "paused in a menu, and still switched on")
        self.assertEqual(now(TWICE, state(-5, 2.0)), (False, None), "its line comes every second: it was switched off")
        self.assertEqual(now(OFF, at(-900, "DLSS frame generation: on, 1 generated to each frame of the title (2x)")),
                         (True, 2.0))
        self.assertEqual(now(TWICE, at(-4, "DLSS frame generation: running status=0x0 presented_each=1")), (True, None))
        self.assertEqual(now(TWICE, at(-4, "frame generation: off; the title's frames are presented as they are")),
                         (False, None))
        self.assertEqual({now(TWICE), now(OFF), now()}, {(False, None)}, "only what is certain")


class Sizes(unittest.TestCase):
    def sizes(self, *lines):
        return gamelog.sizes(logcheck.parse_log("\n".join(lines)), T0, T0 + LENGTH * 1000000)

    def test_the_upscalers_sizes_and_the_output_setting(self):
        setting = "resolution     the title's output size this run: 3840x2160 from settings.ini"
        self.assertEqual(self.sizes(setting), {"output": "3840x2160", "render": None})
        self.assertEqual(self.sizes(setting, feature(-300, "1920x1080", "2560x1440"), feature(-60, "2227x1253")),
                         {"output": "3840x2160", "render": "2227x1253"}, "the one in use when the recording began")
        self.assertEqual(self.sizes(feature(-60, "2227x1253"), feature(50, "2560x1440")),
                         {"output": "3840x2160", "render": None}, "changed on the way")
        self.assertEqual(self.sizes(feature(500, "2560x1440")), {"output": None, "render": None}, "after the recording")
        self.assertEqual(self.sizes("resolution     the title's output size this run: the title's own, its saved setting"),
                         {"output": None, "render": None})


class Play(unittest.TestCase):
    """The log of a play that rbench started, as a recording reads it."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.folder = os.path.join(self.work, "play", "one")
        os.makedirs(self.folder)
        patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "",
                                             "RBENCH_FAKE_DISPLAY": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, *lines):
        with open(os.path.join(self.folder, "runner.log"), "wb") as handle:
            handle.write("\r\n".join(lines).encode("utf-8"))

    def clock(self):
        return logcheck.Clock({"qpc_hz": 10000000, "clock_sync": [{"qpc": 0, "utc": "2026-01-01T12:00:00Z"}]})

    def facts(self, **play):
        return gamelog.read_facts(dict({"play_dir": self.folder}, **play), self.clock(), 0, LENGTH * 10000000)

    def test_only_this_session_of_a_log_is_read(self):
        earlier = "\r\n".join([TWICE, state(-500, 2.0), ""])
        self.write(TWICE, state(-500, 2.0), OFF, feature(-20, "2560x1440"))
        found = self.facts(runner_log_from=len(earlier.encode("utf-8")))
        self.assertEqual((found["frame_generation"]["state"], found["output"], found["render"]),
                         ("off", "3840x2160", "2560x1440"))

    def test_the_end_of_a_very_long_log_is_read(self):
        self.write(TWICE, *(["filler"] * 3000 + [state(second, 2.0) for second in range(0, 120)]))
        with mock.patch.object(gamelog, "HEAD_BYTES", 400):
            log = gamelog.read_session(os.path.join(self.folder, "runner.log"), tail=9000)
        self.assertLess(len(log.lines), 200)
        self.assertEqual(gamelog.frame_generation(log, T0, T0 + LENGTH * 1000000)["state"], "on")

    def test_a_recording_is_never_lost_to_it(self):
        self.assertIsNone(self.facts(), "no log in the folder")
        self.write()
        self.assertIsNone(self.facts())
        self.assertIsNone(gamelog.read_facts({}, self.clock(), 0, 1))
        self.assertIsNone(gamelog.read_facts({"play_dir": self.folder}, logcheck.Clock({}), 0, 1))
        self.assertEqual({gamelog.generating_now({}), gamelog.generating_now(None)}, {(False, None)})

    def hold(self):
        held = lock.RunLock(self.work)
        held.acquire({"runner": "alder", "play": "profile"})
        self.addCleanup(held.release)
        held.update(play_dir=self.folder, runner_log_from=0)

    def fly(self, **options):
        out = io.StringIO()
        result = timed.run(self.cfg, process=timed.FAKE_EXE, scene="Beach", quiet_sample_s=0.0, out=out, **options)
        with open(os.path.join(result["run_dir"], "run.json"), encoding="utf-8") as handle:
            return result, json.load(handle), out.getvalue()

    def test_a_recording_of_our_play_says_what_the_log_says(self):
        self.hold()
        self.write("2020-01-01T00:00:00Z  INFO alder: DLSS frame generation: on, 1 generated to each frame of the title (2x)")
        result, run, text = self.fly(seconds=20)
        self.assertEqual(result["status"], "complete", text)
        self.assertEqual((run["timed"]["game_log"]["frame_generation"]["state"],
                          run["timed"]["game_log"]["frame_generation"]["factor"]), ("on", 2.0))
        self.assertIn("WARNING the game's log: frame generation was on", text)
        checks = {item["id"]: item for item in checks_api.run_checks(result["run_dir"])["checks"]}
        self.assertEqual(checks["timed.frame_generation"]["status"], "warn")
        with open(os.path.join(result["run_dir"], "report.md"), encoding="utf-8") as handle:
            self.assertIn("about 2.00 pictures shown for each one the game drew", handle.read())

    def test_the_standard_is_refused_while_it_is_on(self):
        self.hold()
        self.write("2020-01-01T00:00:00Z  INFO alder: DLSS frame generation: on, 1 generated to each frame of the title (2x)")
        with self.assertRaises(timed.TimedRefused) as caught:
            self.fly(standard=lab.NAME, upscaler="dlss")
        self.assertEqual(caught.exception.code, "invalid")
        self.assertIn("frame generation is on (2x)", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")), "nothing was started")
        self.write(OFF)
        result, run, text = self.fly(standard=lab.NAME, upscaler="dlss")
        self.assertEqual(run["timed"]["game_log"]["frame_generation"]["state"], "off", text)
        card = report.run_detail(result["run_dir"])["lab"]
        self.assertEqual(card["seen"], {"frame_generation": "off", "output": None, "render": None})

    def test_without_a_play_nothing_is_said(self):
        _result, run, _text = self.fly(seconds=20)
        self.assertIsNone(run["timed"]["game_log"])


def run_with(generated=None, output=None, render=None, upscaler="dlss", display="3840x2400@120"):
    block = {"source": "test", "output": output, "render": render, "frame_generation": generated}
    return {"mode": "timed", "flags": [], "machine": {"display": display},
            "timed": {"scene": "Beach", "seconds": 120, "standard": lab.standard_record(upscaler) if upscaler else None,
                      "game_log": block}}


class WhatFollows(unittest.TestCase):
    ON = {"state": "on", "factor": 2.0, "line": "fg_state presented_per_real=2.00"}
    OFF = {"state": "off", "factor": 1.0, "line": "off"}
    STARTED = {"state": "unsure", "factor": 2.0, "line": "at the start"}

    def test_the_check_and_its_words(self):
        def check(generated):
            found = [item for item in checks_api._timed_entries(run_with(generated), {})
                     if item["id"] == "timed.frame_generation"]
            return found[0] if found else None

        self.assertIsNone(check(None), "not known is not said, and not taken for off")
        self.assertEqual(check(self.OFF)["status"], "pass")
        self.assertEqual(check(self.ON)["status"], "warn")
        self.assertEqual(plainwords.plain(check(self.ON))["headline"],
                         "The frame rate of this run is not the game's own: frame generation was on, with about 2.00 "
                         "pictures shown for each one the game drew.")
        self.assertIn("may not be the game's own", plainwords.plain(check(self.STARTED))["headline"])

    def test_the_labs_card(self):
        def problems(*arguments, **options):
            with mock.patch.object(lab, "measured_frames", return_value=([(i * 0.02, 20.0) for i in range(4000)], None)):
                card = lab.lab_report("nowhere", run_with(*arguments, **options))
            self.assertEqual(card["usable"], not card["problems"])
            return " / ".join(card["problems"]), " / ".join(card["notes"]), card["seen"]

        good, notes, seen = problems(self.OFF, "3840x2160", "2560x1440")
        self.assertEqual((good, seen), ("", {"frame_generation": "off", "output": "3840x2160", "render": "2560x1440"}))
        self.assertNotIn("the desktop was", notes, "the game's own size counts, not the desktop's")
        self.assertNotIn("could not see whether frame generation", notes)
        on = problems(self.ON, "3840x2160", "2560x1440")[0]
        self.assertIn("these frame rates count generated pictures (the game itself drew about 25 a second)", on)
        self.assertIn("may count generated pictures", problems(self.STARTED)[0])
        self.assertIn("drawn at 2227x1253 before upscaling", problems(self.OFF, "3840x2160", "2227x1253")[0])
        self.assertEqual(problems(self.OFF, "3840x2160", "2559x1440")[0], "", "rounded by the runner")
        self.assertEqual(problems(self.OFF, "3840x2160", "2227x1253", upscaler="fsr")[0], "", "the size is DLSS's")
        self.assertIn("its picture was 2560x1440", problems(self.OFF, "2560x1440")[0])
        unknown, notes, seen = problems()
        self.assertEqual((unknown, seen["frame_generation"]), ("", None))
        self.assertIn("could not see whether frame generation was off", notes)
        self.assertIn("the desktop was 3840x2400", notes)

    def test_the_labs_checks(self):
        def checks(*arguments, **options):
            return {item["id"]: item for item in checks_api._lab_entries("nowhere", run_with(*arguments, **options))}

        # Live test: a letterboxed 3840x2160 picture on a 3840x2400 desktop was called "most likely 3840x2400".
        good = checks(self.OFF, "3840x2160", "2560x1440")
        self.assertEqual((good["lab.output"]["status"], good["lab.render"]["status"]), ("pass", "pass"))
        other = checks(self.OFF, "2560x1440", "2227x1253")
        self.assertEqual((other["lab.output"]["status"], other["lab.render"]["status"]), ("warn", "warn"))
        self.assertIn("2227x1253, as the game's own log says", plainwords.plain(other["lab.render"])["headline"])
        unseen = checks()
        self.assertEqual(unseen["lab.output"]["status"], "warn")
        self.assertNotIn("lab.render", unseen)
        # And its headline was cut in the middle, with two full stops.
        words = plainwords.plain(unseen["lab.output"])
        self.assertEqual(words["headline"], "The desktop was not at the 3840x2160 output the PortWatch Lab counts, "
                                            "but at 3840x2400.")
        self.assertIn("Set Windows' display resolution to 3840x2160 for the test", words["advice"])
        self.assertTrue(words["advice"].endswith("still says this)."), words["advice"])

    def test_a_finding_cut_short_ends_with_three_dots(self):
        words = plainwords.plain({"id": "timed.foreground", "status": "warn", "observed": "away " * 60})
        self.assertTrue(words["headline"].endswith("away..."), words["headline"])

    def test_generated_pictures_are_not_ranked_with_drawn_ones(self):
        def key(generated):
            return report.comparability_key(run_with(generated), {})

        on, off, unknown = key(self.ON), key(self.OFF), key(None)
        self.assertEqual((on["frame generation"], off["frame generation"], unknown["frame generation"]),
                         ("on (2x)", "off", None))
        self.assertEqual(report._blocking_differences(on, off), ["frame generation"])
        self.assertEqual(report._blocking_differences(on, unknown), [])
        self.assertIsNone(key(self.STARTED)["frame generation"])
        part = key(dict(self.ON, state="part"))
        self.assertIn("frame generation", report._blocking_differences(part, on))

    def test_a_damaged_block_says_nothing(self):
        for block in (None, 3, [], {"frame_generation": 3}, {"frame_generation": {"state": "maybe"}, "output": 4,
                                                             "render": "<b>"}):
            found = gamelog.of_run({"timed": {"game_log": block}})
            self.assertIn(found, (None, {"frame_generation": None, "output": None, "render": None}), block)
        self.assertIsNone(gamelog.of_run({"timed": None}))


if __name__ == "__main__":
    unittest.main()
