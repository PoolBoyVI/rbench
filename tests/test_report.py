# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import difflib
import hashlib
import itertools
import json
import random
import re
import shutil
import tempfile
import unittest
from unittest import mock

import checks_support as cs
from rbench import analyse, display, export, report
from test_analyse import DEFAULT_ZONES, GOOD_RECORD, build_run, display_sample, window_of

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PASSING = {"id": "conditions.output_size", "scope": "run", "status": "pass", "expected": "3840x2160",
           "observed": "3840x2160", "evidence": "swap chain 3840x2160"}


def write_checks(run_dir, items=(PASSING,), verdict="valid"):
    with open(os.path.join(run_dir, "checks.json"), "w", encoding="utf-8") as handle:
        json.dump({"schema": "rbench-checks-1", "run": os.path.basename(run_dir), "checks": list(items),
                   "verdict": verdict}, handle)


class Folders(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-report-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def edit_run(self, run_dir, change):
        path = os.path.join(run_dir, "run.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        change(data)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def run_folder(self, checks="valid", analysed=True, **options):
        """A run folder built, analysed and checked; checks is a verdict, a list of check entries, or None."""
        run_dir, info = build_run(self.root, **options)
        if analysed:
            analyse.analyse_run(run_dir)
        if isinstance(checks, str):
            write_checks(run_dir, verdict=checks)
        elif checks is not None:
            failed = any(item["status"] == "fail" for item in checks)
            warned = any(item["status"] == "warn" for item in checks)
            write_checks(run_dir, checks, "invalid" if failed else ("valid_with_warnings" if warned else "valid"))
        return run_dir


class Report(Folders):
    def test_screenshots_and_why_some_are_missing(self):
        run_dir = self.run_folder()
        self.assertNotIn("| Screenshots |", report.write_report(run_dir))
        self.edit_run(run_dir, lambda run: run.update(screenshots={"taken": [], "missed": [
            {"zone": 1, "at": at, "reason": reason} for at, reason in (
                (25, "a window of another program lay over the game (private-notes.exe)"),
                (45, "a window of another program lay over the game (other.exe)"), (75, "the game was not in front"))]}))
        text = report.write_report(run_dir)
        self.assertIn("| Screenshots | 0 taken, 3 missed: a window of another program lay over the game (harness.log "
                      "names the program); the game was not in front |", text)
        self.assertNotIn("private-notes", text, "a report is passed on")

    def test_valid_run_read_cold(self):
        run_dir = self.run_folder()
        text = report.write_report(run_dir)
        with open(os.path.join(run_dir, "report.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), text)
        self.assertTrue(text.isascii())
        self.assertTrue(text.startswith("# Benchmark run 20261215T061500Z-alder-a\n\nVerdict: **VALID**\n"))
        self.assertIn("Every check passed and the frame capture is healthy.", text)
        # What was run: runner and version, preset, route and zones, date.
        self.assertIn("| Runner | alder v0.7.4 (source commit 18b1fcf) |", text)
        self.assertIn("| Preset | zz-test (its description could not be read from the presets folder) |", text)
        self.assertIn("| Route | virage-reference, zones 1, 2; warm lap before the measured lap: no |", text)
        self.assertIn("| Date | 2026-12-15 06:15:00 UTC |", text)
        self.assertIn("| Outcome | complete: 2 of 2 measured passes have figures |", text)
        self.assertIn("| Graphics card | Example GPU, driver 30.0.10.0001 |", text)
        # One table of the zones with the main figures, and the overall line.
        self.assertIn("| Zone | Seconds | Frames | FPS | 1% low | 0.1% low | p50 ms | p95 ms | p99 ms | p99.9 ms | Over 100 ms | Worst ms |", text)
        self.assertIn("| 1 island-road | 3.04 | 121 | 40.00 | 40.00 | 40.00 | 25.00 | 25.00 | 25.00 | 25.00 | 0 | 25.00 |", text)
        self.assertIn("| 2 downtown | 3.04 | 60 | 20.00 | 20.00 | 20.00 | 50.00 | 50.00 | 50.00 | 50.00 | 0 | 50.00 |", text)
        self.assertIn("| **All zones (pooled)** | 6.08 | 181 | 30.04 | 20.00 | 20.00 | 25.00 | 50.00 | 50.00 | 50.00 | 0 | 50.00 |", text)
        self.assertIn("Mean of the zones' FPS (each zone the same weight): 30.00.", text)
        # The capture's health and the checks.
        self.assertIn("Health: **good**.", text)
        self.assertIn("Lost by the trace session: 0 events, 0 buffers, 0 real-time buffers", text)
        self.assertIn("from process 4242 (alder.exe), on 1 swap chain(s)", text)
        self.assertIn("1 check(s): 1 passed, 0 warning(s), 0 failed, 0 could not be decided.", text)
        self.assertNotIn("Passes without figures", text)

    def test_without_checks_the_run_is_not_called_valid(self):
        text = report.write_report(self.run_folder(checks=None))
        self.assertIn("Verdict: **NOT CHECKED**", text)
        self.assertIn("checks.json is absent", text)
        self.assertIn("There is no checks.json in the run folder, so this section is left out", text)
        self.assertNotIn("check(s):", text)

    def test_warning_and_undecided_checks_in_plain_words(self):
        checks = [PASSING,
                  {"id": "cap.share", "scope": "pass:2", "status": "warn", "expected": "at most 5 %", "observed": "7.5 %", "evidence": ""},
                  {"id": "conditions.dlss_model", "scope": "run", "status": "unknown", "expected": "K", "observed": "", "evidence": ""}]
        text = report.write_report(self.run_folder(checks=checks))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: 1 check(s) gave a warning: ", text)
        # What went wrong and what to do first; the proof on a line of its own.
        self.assertIn("- **Share differs from what other runs have (the frame-rate limit).** (zone 2 downtown) The "
                      "result stands, but compare it only with runs made the same way.\n"
                      "  - Details: expected at most 5 %; found 7.5 % [cap.share]", text)
        self.assertIn("Could not be decided (the log has no line that could tell):", text)
        self.assertIn("- **rbench could not tell from the runner's log whether dlss model was as the preset asks.** "
                      "Nothing to do: the runner's log does not say it, so the result stands with this left open.\n"
                      "  - Details: expected K [conditions.dlss_model]", text)

    def test_failed_checks_make_the_run_invalid(self):
        checks = [PASSING,
                  {"id": "conditions.render_size", "scope": "run", "status": "fail", "expected": "2560x1440",
                   "observed": "1920x1080", "evidence": "DLSS: feature made render=1920x1080 output=3840x2160"},
                  {"id": "clean.hitch", "scope": "pass:1", "status": "fail", "expected": "no hitch line", "observed": "2 lines",
                   "evidence": "hitch: 412 ms | second line"}]
        text = report.write_report(self.run_folder(checks=checks))
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("- 2 check(s) failed: The game rendered at another size than the preset asks for. The measured lap "
                      "was not clean (hitch).\n", text)
        self.assertIn("- **The game rendered at another size than the preset asks for.** Run again.\n"
                      "  - Details: expected 2560x1440; found 1920x1080; evidence `DLSS: feature made "
                      "render=1920x1080 output=3840x2160` [conditions.render_size]", text)
        self.assertIn("- **The measured lap was not clean (hitch).** (zone 1 island-road) Run again.\n"
                      "  - Details: expected no hitch line; found 2 lines; evidence `hitch: 412 ms | second line` "
                      "[clean.hitch]", text)
        self.assertIn("3 check(s): 1 passed, 0 warning(s), 2 failed, 0 could not be decided.", text)

    def test_the_top_names_each_reason_once_and_not_too_many(self):
        failed = [dict(PASSING, id="clean.%s" % name, status="fail") for name in ("one", "two", "two", "three", "four", "five")]
        verdict = report.validity({"status": "complete"}, None, {"checks": failed})
        self.assertIn("6 check(s) failed: The measured lap was not clean (one). The measured lap was not clean (two). "
                      "The measured lap was not clean (three). And 2 more, under Checks.", verdict["reasons"])

    def test_a_run_behind_another_window_says_so_at_the_top(self):
        text = report.write_report(self.run_folder(flags=("not_foreground", "window_over_game")))
        top = text.split("## What was run")[0]
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", top)
        self.assertIn("- Warning: the runner's window could not be brought to the front (flag not_foreground)", top)
        self.assertIn("- Warning: a window of another program lay over the game during a flight; harness.log names it",
                      top)
        self.assertEqual(text.count("(flag window_over_game)"), 1)

    def test_verdict_of_checks_json_is_not_needed(self):
        run_dir = self.run_folder(checks=None)
        with open(os.path.join(run_dir, "checks.json"), "w", encoding="utf-8") as handle:
            json.dump({"checks": [dict(PASSING, status="fail")]}, handle)
        self.assertIn("Verdict: **INVALID**", report.write_report(run_dir))

    def test_bad_capture_makes_the_run_invalid_whatever_the_checks_say(self):
        run_dir = self.run_folder(capture_record=dict(GOOD_RECORD, events_lost=12))
        text = report.write_report(run_dir)
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("- the frame capture is not healthy: 12 trace events were lost: presents may be missing", text)
        self.assertIn("Health: **NOT GOOD**.", text)
        self.assertIn("Lost by the trace session: 12 events", text)
        self.assertIn("| 1 island-road | 3.04 | 121 | 40.00 |", text)     # the figures are shown, under that verdict

    def test_run_that_failed_before_the_flight(self):
        run_dir = self.run_folder(checks=None, events=False, capture=False, status="failed",
                                  failure={"code": "startup_timeout", "detail": "no event after 300 s"},
                                  capture_record=dict(GOOD_RECORD, csv_exists=False))
        text = report.write_report(run_dir)
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("- **The run failed: the game did not reach the open world in time.** Run again and look at the "
                      "game's window: it shows where the start stops.\n  - Details: no event after 300 s "
                      "[startup_timeout]\n", text)
        self.assertIn("| Outcome | failed: 0 of 2 measured passes have figures; the game did not reach the open world "
                      "in time |", text)
        self.assertIn("- no measured pass has figures", text)
        self.assertIn("No measured pass has figures. The reasons are listed below.", text)
        self.assertIn("- Pass 1 (zone 1 island-road, measured): the pass never started: the event file has no event of it.", text)
        self.assertIn("## Problems with the run's files", text)

    def test_incomplete_run_names_the_missing_pass(self):
        run_dir = self.run_folder(zones=DEFAULT_ZONES + ((3, "coast", 3.0),), unfinished_pass=3, status="incomplete",
                                  failure={"code": "runner_exited", "detail": "exit code 3"})
        text = report.write_report(run_dir)
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: the run is not complete: 2 of 3 measured passes have figures", text)
        self.assertIn("| Outcome | incomplete: 2 of 3 measured passes have figures; the runner ended before the flight was over (exit code 3) |", text)
        self.assertIn("## Passes without figures", text)
        self.assertIn("- Pass 3 (zone 3 coast, measured): the flight of this pass started but did not finish", text)

    def test_warm_lap_is_shown_apart(self):
        run_dir = self.run_folder(warm=True, step_ticks=(1_000_000, 1_000_000, 250_000, 500_000))
        text = report.write_report(run_dir)
        figures, warm = text.split("## Warm lap (flown first, not measured)")
        self.assertIn("| 1 island-road | 3.04 | 121 | 40.00 |", figures)
        self.assertIn("| 1 island-road | 3.04 | 30 | 10.00 |", warm)
        self.assertIn("warm lap before the measured lap: yes", text)

    def test_flags(self):
        text = report.write_report(self.run_folder(flags=("not_quiet", "runner_killed", "something_new")))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: the PC was busy when the run began (flag not_quiet)", text)
        self.assertIn("Note: the runner did not close by itself after the flight and was ended (flag runner_killed).", text)
        self.assertIn("Note: flag something_new.", text)
        only_killed = report.write_report(self.run_folder(run_id="second", flags=("runner_killed",)))
        self.assertIn("Verdict: **VALID**", only_killed)

    def test_a_session_that_ended_is_said_in_words(self):
        # capture.py records session_ended in the capture block and a capture problem (design 7.3.4); the run flag
        # may be missing, and the note is written once either way.
        record = dict(GOOD_RECORD, session_ended=True, ok=False,
                      problems=["the Windows session ended during the capture: the broker stopped it"])
        note = ("Note: the Windows session ended during the capture (sign-out or shutdown); the run was stopped early "
                "and the capture broker stopped PresentMon in order (flag session_ended).")
        text = report.write_report(self.run_folder(capture_record=record))
        self.assertIn(note, text)
        self.assertIn("Verdict: **INVALID**", text)
        both = report.write_report(self.run_folder(run_id="second", flags=("session_ended",), capture_record=record))
        self.assertEqual(both.count("(flag session_ended)"), 1)
        self.assertEqual(report.run_flags({"flags": ["fake"], "capture": {"session_ended": True}}),
                         ["fake", "session_ended"])
        self.assertEqual(report.run_flags({"flags": "odd", "capture": None}), [])

    def test_synthetic_frames_are_never_plainly_valid(self):
        text = report.write_report(self.run_folder(capture_record=dict(GOOD_RECORD, fake=True)))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("the frames are synthetic (FakeCapture)", text)
        self.assertIn("not a measurement", text)

    def test_capture_warnings_reach_the_verdict(self):
        start, end = window_of(1, 3.0)
        self.enterContext(mock.patch.object(analyse, "SHOWN_FPS_MIN", 15.0))     # a game faster than its screen
        count = iter(range(10 ** 6))
        text = report.write_report(self.run_folder(capture_options={
            "dropped": lambda stamp: start <= stamp <= end and next(count) % 40 < 21}))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertRegex(text, "5[123] % of the presents were flagged as not displayed")

    def test_a_flight_behind_another_window_makes_the_run_invalid(self):
        start, end = window_of(1, 3.0)
        text = report.write_report(self.run_folder(capture_options={"dropped": lambda stamp: start <= stamp <= end}))
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("100 % of the frames never reached the screen", text)
        self.assertIn("| 1 island-road | 100.0 % | Hardware: Independent Flip | yes |", text)

    def test_a_screen_nobody_saw(self):
        # The lid closed with no other screen: the checks may say valid, the report still says INVALID and why.
        run_dir = self.run_folder(lid="closed", flags=("display_not_shown",))
        text = report.write_report(run_dir)
        self.assertTrue(text.isascii())
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("- the game's frames could not be seen on any screen: the lid was closed and no other screen was "
                      "active, so no frame was shown; PresentMon records nothing then, and a closed laptop cools "
                      "differently from an open one\n", text)
        self.assertIn("| Lid and screen | at the start and at the end: lid closed, display on, internal panel "
                      "1920x1080@60 Hz; frames CANNOT be seen |", text)
        self.assertIn("Note: the game's frames could not be seen on any screen at the start or at the end of the run "
                      "(the lid closed with no other screen, or the display off): PresentMon records nothing then, and "
                      "a closed laptop cools differently; not a run to compare (flag display_not_shown).", text)

    def test_a_lid_opened_or_closed_during_the_run(self):
        run_dir = self.run_folder(flags=("lid_changed",))
        self.edit_run(run_dir, lambda run: run["display_state"].update(end=display_sample("closed_external")))
        text = report.write_report(run_dir)
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: the laptop's lid was opened or closed during the run: the cooling changed during the "
                      "measurement\n", text)
        self.assertIn("| Lid and screen | at the start: lid open, display on, internal panel 1920x1080@60 Hz; frames "
                      "can be seen; at the end: lid closed, display on, hdmi display 3840x2160@60 Hz; frames can be "
                      "seen |", text)
        self.assertIn("(flag lid_changed).", text)
        old = self.run_folder(run_id="20261215T070000Z-alder-a", lid=None)
        self.assertIn("| Lid and screen | lid and screen not recorded |", report.write_report(old))

    def test_a_closed_lid_whose_screens_were_not_read(self):
        # Only a display that was recorded is named: no external display was seen here.
        run_dir = self.run_folder(checks="valid_with_warnings")
        unread = display.make_state(0, 1, 1, None, {"monitors": "QueryDisplayConfig returned error 5"},
                                    utc="2026-12-15T06:15:00Z")
        self.edit_run(run_dir, lambda run: run.update(display_state={"start": unread, "end": unread}))
        text = report.write_report(run_dir)
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: the lid was closed (whether another screen was active could not be read); a closed "
                      "laptop cools differently from an open one\n", text)
        self.assertNotIn("external display", text)

    def test_missing_files_never_raise(self):
        only_run = self.run_folder(checks=None, analysed=False)
        text = report.write_report(only_run)
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("results.json is missing or unreadable: the run has not been analysed", text)
        self.assertIn("There is no results.json in the run folder", text)
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        text = report.write_report(empty)
        self.assertIn("# Benchmark run empty", text)
        self.assertIn("run.json is missing or unreadable", text)
        self.assertTrue(os.path.isfile(os.path.join(empty, "report.md")))
        missing = os.path.join(self.root, "no-such-run")
        self.assertIn("Verdict: **INVALID**", report.write_report(missing))
        self.assertFalse(os.path.exists(missing))
        for name in ("run.json", "results.json", "checks.json"):
            with open(os.path.join(empty, name), "wb") as handle:
                handle.write(b"[1, 2")
        self.assertIn("Verdict: **INVALID**", report.write_report(empty))

    def test_odd_values_in_the_files_never_raise(self):
        run_dir = self.run_folder()
        for name, content in (("run.json", {"runner": "alder", "passes": 5, "route": [], "flags": "x", "machine": 3,
                                            "preset": {"name": "..\\..\\secret"}, "failure": "boom", "status": 7}),
                              ("results.json", {"zones": [{"zone": 1}, "x", {"diagnostics": 4}], "overall": [], "passes": [3],
                                                "capture_health": {"ok": True, "problems": "x"}}),
                              ("checks.json", {"checks": [1, {"id": 5, "status": None, "scope": 3}, {"status": "fail"}]})):
            with open(os.path.join(run_dir, name), "w", encoding="utf-8") as handle:
                json.dump(content, handle)
        text = report.write_report(run_dir)
        self.assertNotIn("could not be written", text)
        self.assertIn("# Benchmark run", text)
        self.assertNotIn("could not be made", report.compare([run_dir, run_dir]))

    def test_preset_in_words_from_the_presets_folder(self):
        path = os.path.join(REPO, "presets", "a.json")
        if not os.path.isfile(path):
            self.skipTest("presets\\a.json is not in the repository yet")
        with open(path, "rb") as handle:
            raw = handle.read()
        title = json.loads(raw.decode("utf-8-sig")).get("title")
        text = report.write_report(self.run_folder(preset="a", preset_sha=hashlib.sha256(raw).hexdigest()))
        self.assertIn("| Preset | a: %s" % title, text)
        self.assertNotIn("has changed since this run", text)
        changed = report.write_report(self.run_folder(run_id="second", preset="a", preset_sha="00" * 32))
        self.assertIn("Note: the preset file has changed since this run", changed)


class Lead(unittest.TestCase):
    def test_lead_needs_more_than_the_noise(self):
        self.assertEqual(report.NOISE_FPS_PERCENT, 3.0)
        winner, text = report.lead({"a": 30.0, "b": 30.89}, {"a": 33.0, "b": 32.0})      # +2.97 %
        self.assertIsNone(winner)
        self.assertEqual(text, "no lead: b and a are 3.0 % apart, within the noise")
        winner, text = report.lead({"a": 30.0, "b": 30.95}, {"a": 33.0, "b": 32.0})      # +3.17 %
        self.assertEqual((winner, text), ("b", "b, +3.2 % over a"))

    def test_lead_is_measured_against_the_runner_up(self):
        winner, text = report.lead({"a": 30.0, "b": 40.0, "c": 39.5}, {"a": 33.0, "b": 25.0, "c": 25.2})
        self.assertIsNone(winner)
        self.assertIn("b and c are 1.3 % apart", text)
        winner, text = report.lead({"a": 30.0, "b": 40.0, "c": 35.0}, {"a": 33.0, "b": 25.0, "c": 28.0})
        self.assertEqual((winner, text), ("b", "b, +14.3 % over c"))

    def test_mean_against_median_is_not_a_lead(self):
        # b has the higher mean but the longer median frame time: a few long frames of a decide the mean.
        winner, text = report.lead({"a": 40.0, "b": 44.0}, {"a": 25.0, "b": 26.0})
        self.assertIsNone(winner)
        self.assertIn("no clear lead: b has the higher mean (+10.0 % over a) but not the shorter median", text)

    def test_a_single_freeze_cannot_make_a_lead(self):
        # Review finding F1 (constructed figures): one long freeze in a zone of one of two identical runs moved the
        # mean by 9 % and the median by 0.2 %.
        winner, text = report.lead({"runA": 30.30, "runB": 27.80}, {"runA": 32.70, "runB": 32.77})
        self.assertIsNone(winner)
        self.assertIn("its median frame time is only 0.2 % shorter, within the noise", text)
        self.assertEqual(report.NOISE_MEDIAN_PERCENT, 3.0)
        # A real lead moves the median as much as the mean.
        self.assertEqual(report.lead({"a": 30.0, "b": 31.5}, {"a": 33.3, "b": 31.7})[0], "b")

    def test_missing_values(self):
        self.assertEqual(report.lead({"a": 40.0}, {}), (None, "-"))
        self.assertEqual(report.lead({"a": 40.0, "b": None, "c": "x", "d": 0}, {}), (None, "-"))
        self.assertEqual(report.lead({"a": 40.0, "b": 50.0}, {})[0], "b")


class Compare(Folders):
    """compare(): the Markdown rendering of compare_data on analysed run folders (rewritten for design 7.3.8: the
    unit is the runner build, the metric the mean of zones, and the key fields have classes)."""

    def pair(self, **second_options):
        first = self.run_folder(run_id="20261215T061500Z-alder-a", runner="alder", step_ticks=(250_000, 500_000))
        options = {"run_id": "20261215T063000Z-birch-a", "runner": "birch", "step_ticks": (225_000, 495_000)}
        options.update(second_options)
        return first, self.run_folder(**options)

    def test_two_valid_runs_under_the_same_conditions(self):
        text = report.compare(self.pair())
        self.assertTrue(text.startswith("# Comparison of 2 runs\n"))
        self.assertTrue(text.isascii())
        # The lead is on the mean of zones (32.32 against 30.00) and needs the median frame time as well.
        self.assertIn("Lead: birch leads alder by 7.7 % in the mean of zones; alder's median frame time is 11.1 % "
                      "longer: beyond the 3 % noise rule.", text)
        self.assertIn("- Warning: one valid run each: the repeat spread is not known.", text)
        # Zone 1: 44.44 against 40.00 is a lead; zone 2: 20.20 against 20.00 is not.
        self.assertIn("- Zone 1 island-road: birch, +11.1 % over alder.", text)
        self.assertIn("- Zone 2 downtown: no lead: birch and alder are 1.0 % apart, within the noise.", text)
        self.assertIn("at least 3 % above the runner-up's", text)
        self.assertIn("| 1 | birch v0.7.4 (exe 11111111) | 32.32 | 1 of 1 | not known (one run) | leader | 22.50 |", text)
        self.assertIn("| 2 | alder v0.7.4 (exe 11111111) | 30.00 | 1 of 1 | not known (one run) | -7.2 % | 25.00 |", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | birch, +11.1 % over alder |", text)
        self.assertIn("- The same in every run (blocking): zones: 1, 2; preset: zz-test", text)
        for heading in ("## Result", "## Ranking", "## Zones", "## Can these builds be compared?", "## Runs",
                        "## Validity of each run"):
            self.assertIn(heading + "\n", text)
        self.assertIn("- **alder** (20261215T061500Z-alder-a): VALID", text)
        self.assertLess(text.index("## Runs"), text.index("## Validity of each run"))

    def test_a_run_of_an_earlier_preset_file_ranks_against_a_new_one(self):
        # Review contracts-2: the key compares what the preset sets. A run of rbench 0.1.0 recorded preset a's file
        # as it was then (only its notes differ from today's); it ranks against a run of today's file.
        from rbench import presets
        current = presets.load_preset("a")
        earlier = next(digest for digest, (name, _content) in presets.PREVIOUS_FILES.items()
                       if name == "a" and digest.startswith("6fafc9e66dc2"))
        first = self.run_folder(run_id="20261215T061500Z-alder-a", runner="alder", step_ticks=(250_000, 500_000),
                                preset="a", preset_sha=earlier)

        def today(run_id, content):
            run_dir = self.run_folder(run_id=run_id, runner="birch", step_ticks=(225_000, 495_000), preset="a",
                                      preset_sha=current["sha256"])
            path = os.path.join(run_dir, "run.json")
            with open(path, "r", encoding="utf-8") as handle:
                record = json.load(handle)
            record["preset"]["content_sha256"] = content
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            return run_dir

        text = report.compare([first, today("20261215T063000Z-birch-a", current["content_sha256"])])
        self.assertIn("Lead: birch leads alder by", text)
        self.assertIn("preset: a (content sha256 %s)" % current["content_sha256"][:12], text)
        self.assertNotIn("differs in preset", text)
        self.assertIn("Note: the preset file's notes or title have changed since this run, not what it sets",
                      report.write_report(first))
        other = report.compare([first, today("20261215T064500Z-birch-a", "ee" * 32)])
        self.assertIn("not ranked: the builds differ in preset", other)

    def test_every_field_of_the_key_is_compared(self):
        blocking = (("preset", {"preset": "yy-other"}), ("preset", {"preset_sha": "cd" * 32}),
                    ("graphics card", {"gpu": "Other GPU"}), ("graphics driver", {"driver": "30.0.10.0009"}),
                    ("save", {"save_sha": "dd" * 32}),
                    ("frame source", {"capture_record": dict(GOOD_RECORD, fake=True)}))
        caveats = (("tool version", {"tool_version": "0.2.0"}),
                   ("warm state", {"warm": True, "step_ticks": (225_000, 495_000, 225_000, 495_000)}))
        for index, (field, options) in enumerate(blocking + caveats):
            root = os.path.join(self.root, "case%d" % index)
            os.makedirs(root)
            self.root, saved = root, self.root
            try:
                text = report.compare(self.pair(**options))
            finally:
                self.root = saved
            if (field, options) in blocking:
                self.assertIn("Lead: no lead: the builds were not made under the same conditions (%s differs)." % field,
                              text, field)
                self.assertIn("not ranked: the builds differ in %s" % field, text, field)
                self.assertIn("- Different (blocking: builds that differ are not ranked together): %s: " % field, text)
            else:
                # A caveat field never stops the ranking: it is named beside the lead.
                self.assertIn("Lead: birch leads alder by", text, field)
                self.assertIn("; caveat: %s differs (" % field, text, field)
                self.assertIn("- Different (caveat: named beside the lead, never a block): %s: " % field, text)
            self.assertIn("| 1 island-road | 40.00 | 44.44 |", text, field)      # the numbers are still shown

    def edit(self, run_dir, name, change):
        path = os.path.join(run_dir, name)
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        change(data)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def test_the_pc_and_the_hook_are_conditions(self):
        # Review findings F3, F5, F6, F9: each blocking field makes the builds unequal, so no lead is named; the
        # fields that design 7.3.8 makes caveats are named beside the lead instead.
        cases = (
            ("power", "run.json", lambda run: run["machine"].update(on_battery=True, power_plan="Balanced")),
            ("power", "run.json", lambda run: run["machine"].update(power_plan="Balanced")),
            ("display", "run.json", lambda run: run["machine"].update(display="1920x1080@60")),
            ("lid", "run.json", lambda run: run.update(display_state={"start": display_sample("closed_external"),
                                                                      "end": display_sample("closed_external")})),
            ("hook", "run.json", lambda run: run.update(provider="vise", input="script")),
            ("title temporal AA", "checks.json",
             lambda checks: checks.update(title_settings={"temporal_aa": {"value": "1"}})),
            ("warm state", "run.json", lambda run: run["route"].update(warm_lap=True)),
            ("game settings in force", "checks.json", lambda checks: checks["checks"].append(
                {"id": "title.settings_file", "scope": "run", "status": "unknown"})),
        )
        for index, (field, name, change) in enumerate(cases):
            root = os.path.join(self.root, "key%d" % index)
            os.makedirs(root)
            self.root, saved = root, self.root
            try:
                first, second = self.pair()
            finally:
                self.root = saved
            if field == "title temporal AA":
                self.edit(first, name, lambda checks: checks.update(title_settings={"temporal_aa": {"value": "2"}}))
            self.edit(second, name, change)
            text = report.compare([first, second])
            if report.FIELD_CLASSES[field] == "blocking" and field != report.SETTINGS_FIELD:
                self.assertIn("no lead: the builds were not made under the same conditions (%s differs)" % field,
                              text, field)
            elif field == report.SETTINGS_FIELD:
                self.assertIn("; caveat: game settings in force not proven in birch", text, field)
            else:
                # each value with the runner that has it
                self.assertIn("; caveat: %s differs (alder: none; birch: warm lap)" % field, text, field)

    def test_runs_with_the_lid_open_and_closed_are_not_equals(self):
        first, second = self.pair()
        closed = {"start": display_sample("closed_external"), "end": display_sample("closed_external")}
        self.edit(second, "run.json", lambda run: run.update(display_state=closed))
        text = report.compare([first, second])
        self.assertIn("lid: open; closed", text)
        self.assertIn("- **birch** (20261215T063000Z-birch-a): VALID, WITH WARNINGS", text)
        self.assertIn("the lid was closed (the picture went to an external display); a closed laptop cools "
                      "differently from an open one", text)
        self.assertEqual(report.comparability_key({"display_state": {"start": display_sample("open"),
                                                                     "end": display_sample("closed")}}, {})["lid"],
                         "open at the start, closed at the end")
        self.assertIsNone(report.comparability_key({}, {})["lid"])

    def test_a_lid_not_read_at_the_end_does_not_split_the_group(self):
        first, second = self.pair()
        unread = display_sample("open")
        unread.update(lid=None, reasons={"lid": "PowerSettingRegisterNotification returned error 5"})
        self.edit(second, "run.json", lambda run: run["display_state"].update(end=unread))
        with open(os.path.join(second, "run.json"), encoding="utf-8") as handle:
            self.assertEqual(report.comparability_key(json.load(handle), {})["lid"], "open")
        text = report.compare([first, second])
        self.assertIn("lid: open; drawn over the picture: nothing", text)
        self.assertIn("Lead: birch leads alder by 7.7 %", text)

    def test_a_damaged_lid_does_not_stop_the_comparison(self):
        first, second = self.pair()
        self.edit(second, "run.json", lambda run: run["display_state"]["start"].update(lid=["closed"]))
        text = report.compare([first, second])
        self.assertTrue(text.startswith("# Comparison of 2 runs\n"), text[:300])
        self.assertNotIn("could not be made", text)
        # The damaged start reads as not recorded; the end still says open, so the builds stay equals.
        self.assertIn("Lead: birch leads alder by 7.7 %", text)

    def test_the_largest_group_of_equal_runs_is_ranked(self):
        first, second = self.pair()
        third = self.run_folder(run_id="20261215T064500Z-spruce-a", runner="spruce", step_ticks=(200_000, 400_000))
        self.edit(third, "run.json", lambda run: run["machine"].update(on_battery=True))
        data = report.compare_data([first, second, third])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["birch", "alder"])
        self.assertEqual(data["not_ranked"], [{"runner": "spruce", "build": "exe-111111111111",
                                               "label": "spruce v0.7.4 (exe 11111111)", "fields": ["power"],
                                               "reason": "not ranked: power differs"}])
        text = report.compare([first, second, third])
        self.assertIn("- spruce v0.7.4 (exe 11111111): not ranked: power differs.", text)
        self.assertIn("- Zone 1 island-road: birch, +11.1 % over alder.", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | 50.00 | birch, +11.1 % over alder |", text)
        self.assertIn("| - | spruce v0.7.4 (exe 11111111) | 37.50 | 1 of 1 | not known (one run) | not ranked |", text)
        # One build against one: no group is the larger, so nobody is ranked.
        text = report.compare([first, third])
        self.assertIn("Lead: no lead: the builds were not made under the same conditions (power differs).", text)

    def test_a_zone_held_by_the_frame_rate_limit_gets_no_lead(self):
        # Review finding F11: where the title's 60 fps limit shaped a pass, its frame rate says little about the runner.
        first, second = self.pair()
        self.edit(first, "checks.json", lambda checks: checks["checks"].append(
            {"id": "cap.frame_interval_share", "scope": "pass:1", "status": "warn"}))
        text = report.compare([first, second])
        self.assertIn("- Zone 1 island-road: no lead: the title's 60 fps limit shaped this zone in alder.", text)
        self.assertIn("Lead: no lead: the title's 60 fps limit shaped part of the flight in alder "
                      "(check cap.frame_interval_share).", text)
        self.assertNotIn("leads", text.split("## Ranking")[0])

    def test_differences_are_stated_with_their_values(self):
        runs = self.pair(driver="30.0.10.0009")
        text = report.compare(runs)
        self.assertIn("graphics driver: 30.0.10.0001; 30.0.10.0009", text)
        data = report.compare_data(runs)
        self.assertIn(["graphics driver", ["30.0.10.0001", "30.0.10.0009"]], data["key"]["blocking"]["different"])

    def test_unchecked_runs_are_not_ranked(self):
        first = self.run_folder(run_id="20261215T061500Z-alder-a", checks=None)
        second = self.run_folder(run_id="20261215T063000Z-birch-a", runner="birch", step_ticks=(225_000, 495_000))
        text = report.compare([first, second])
        self.assertIn("| 20261215T061500Z-alder-a | alder | alder v0.7.4 (exe 11111111) | 1 | NOT CHECKED | no |", text)
        self.assertIn("- Left out, run 20261215T061500Z-alder-a: not checked: checks.json is absent.", text)
        self.assertIn("Lead: no lead: only one build has figures, so there is nothing to rank it against.", text)

    def test_memory_is_shown_and_never_ranks(self):
        first, second = self.pair()
        self.assertNotIn("## Memory", report.compare([first, second]))
        self.edit_run(first, lambda run: run.update(memory={"vram_peak_mb": 6144.0, "working_set_peak_mb": 10240.0}))
        data = report.compare_data([first, second])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["birch", "alder"])
        self.assertEqual({build["runner"]: (build["vram_mb"], build["ram_mb"]) for build in data["builds"]},
                         {"alder": (6144.0, 10240.0), "birch": (None, None)})
        text = report.compare([first, second])
        self.assertRegex(text, r"\| alder[^|]* \| 6\.0 GB \| 10\.0 GB \|")
        self.assertRegex(text, r"\| birch[^|]* \| not measured \| not measured \|")

    def test_a_ranked_run_behind_another_window_is_a_caveat(self):
        first, second = self.pair()
        self.assertNotIn("not in front", report.compare([first, second]))
        self.edit_run(first, lambda run: run.update(flags=["lost_foreground", "window_over_game"]))
        data = report.compare_data([first, second])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["birch", "alder"])
        self.assertIn("in 1 run the game was not in front, or another window lay over it", data["lead"]["caveats"])

    def test_a_setting_that_one_runner_does_not_know_is_named_beside_the_lead(self):
        # Such a run is valid with a warning. The setting can be the upscaler: a frame rate without the preset's one
        # must not lead without a word.
        first, second = self.pair()

        def without(run_dir, *keys, variables=(), definition=None):
            def change(run):
                run.update(flags=["generic_settings_dropped"], settings_generic={
                    "dropped": list(keys), "refused": [], "variables": dict(variables)})
                if definition:
                    run["preset"].update(definition=definition, content_sha256="ab" * 32)
            self.edit_run(run_dir, change)
            return report.compare_data([first, second])

        field = "settings the runner does not know"
        words = "birch flew without the preset's upscaler and upscaler_mode, which it does not know"
        self.assertNotIn(field, json.dumps(report.compare_data([first, second])))
        data = without(second, "upscaler_mode", "upscaler")
        self.assertEqual([item["runner"] for item in data["ranking"]], ["birch", "alder"])
        self.assertIn(words, data["lead"]["caveats"])
        self.assertTrue(data["lead"]["text"].endswith("; caveat: " + words), data["lead"]["text"])
        self.assertIn([field, ["none", "upscaler, upscaler_mode"]], data["key"]["caveat"]["different"])
        self.assertIn("caveat: " + words, report.compare([first, second]))
        # The run itself names them too.
        self.assertIn("so they were not set: upscaler, upscaler_mode (flag generic_settings_dropped).",
                      report.write_report(second))
        # A setting that reached the runner as a variable was set; two runners that lack the same are equals.
        self.assertEqual(without(second, "display_mode", variables={"LARP_DISPLAY_MODE": "borderless"})["lead"]
                         ["caveats"], [])
        without(second, "reflex")
        data = without(first, "reflex")
        self.assertEqual((data["lead"]["caveats"], data["key"]["caveat"]["different"]), ([], []))
        # A preset of the user's own keeps them apart, as before, and says it once.
        own = {"name": "mine", "settings": {"reflex": "off"}}
        without(first, "upscaler", definition=own)
        data = without(second, definition=own)
        self.assertEqual((data["ranking"], [item["fields"] for item in data["not_ranked"]]), ([], [["preset"]] * 2))
        self.assertEqual(data["key"]["caveat"]["different"], [])
        # A damaged record ends in an answer.
        without(first, {"a": 1}, 7, None, "no such setting")

    def test_invalid_run_is_left_out_of_the_ranking_and_named(self):
        first, second = self.pair()
        bad = self.run_folder(run_id="20261215T064500Z-spruce-a", runner="spruce", step_ticks=(200_000, 400_000),
                              checks=[dict(PASSING, status="fail", observed="1920x1080")], driver="another driver")
        data = report.compare_data([first, second, bad])
        self.assertEqual(data["excluded"], [{"run": "20261215T064500Z-spruce-a",
                                             "reason": "invalid: conditions.output_size failed"}])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["birch", "alder"])
        self.assertFalse(data["runs"][2]["used"])
        text = report.compare([first, second, bad])
        self.assertIn("- Left out, run 20261215T064500Z-spruce-a: invalid: conditions.output_size failed.", text)
        self.assertIn("- Zone 1 island-road: birch, +11.1 % over alder.", text)
        # The invalid run's driver is not part of the key of the runs that are used.
        self.assertNotIn("another driver", text.split("## Runs")[0])
        self.assertIn("- **spruce** (20261215T064500Z-spruce-a): INVALID\n  - 1 check(s) failed", text)

    def test_incomplete_run_gets_zone_leads_but_no_overall_lead(self):
        first = self.run_folder(run_id="20261215T061500Z-alder-a", zones=DEFAULT_ZONES + ((3, "coast", 3.0),),
                                step_ticks=(250_000, 500_000, 250_000))
        second = self.run_folder(run_id="20261215T063000Z-birch-a", runner="birch", zones=DEFAULT_ZONES + ((3, "coast", 3.0),),
                                 step_ticks=(225_000, 495_000, 250_000), unfinished_pass=3, status="incomplete",
                                 failure={"code": "runner_exited", "detail": "exit code 3"})
        data = report.compare_data([first, second])
        self.assertEqual([run["verdict"] for run in data["runs"]], ["valid", "valid_with_warnings"])
        # The flown zone set is a blocking field: two of three zones are not the same work as three.
        self.assertEqual(data["ranking"], [])
        self.assertEqual({item["runner"]: item["fields"] for item in data["not_ranked"]},
                         {"alder": ["zones"], "birch": ["zones"]})
        text = report.compare([first, second])
        self.assertIn("| 3 coast | 40.00 | - | - |", text)

    def test_one_run_none_and_missing_folders(self):
        first = self.run_folder()
        text = report.compare([first])
        self.assertIn("# Comparison of 1 run\n", text)
        self.assertIn("Lead: no lead: only one build has figures, so there is nothing to rank it against.", text)
        self.assertIn("| 1 island-road | 40.00 | - |", text)
        self.assertIn("No run folder was given.", report.compare([]))
        text = report.compare([first, os.path.join(self.root, "no-such-run")])
        self.assertIn("| no-such-run | run | unknown build not recorded | 1 | INVALID | no |", text)
        self.assertIn("- Left out, run no-such-run: invalid: run.json is missing or unreadable", text)
        self.assertIn("run.json is missing or unreadable", text)
        self.assertEqual(report.compare_data([os.path.join(self.root, "no-such-run")])["ranking"], [])

    def test_two_runs_of_the_same_runner_get_numbered_columns(self):
        # Two runs of one build are repeats: summed up by their median, never ranked against each other.
        first = self.run_folder(run_id="20261215T061500Z-alder-a")
        second = self.run_folder(run_id="20261215T071500Z-alder-a", step_ticks=(225_000, 495_000))
        data = report.compare_data([first, second])
        self.assertEqual(len(data["ranking"]), 1)
        self.assertEqual(data["builds"][0]["n_used"], 2)
        self.assertEqual([run["repeat"] for run in data["runs"]], [1, 2])
        self.assertAlmostEqual(data["builds"][0]["fps"], (30.0 + 32.32323) / 2, places=3)
        text = report.compare([first, second])
        self.assertIn("|  | alder #1 | alder #2 |", text)
        self.assertIn("| 20261215T071500Z-alder-a | alder #2 | alder v0.7.4 (exe 11111111) | 2 | VALID | yes |", text)
        self.assertIn("- Warning: repeats of alder spread 7.5 %.", text)
        self.assertIn("Lead: no lead: only one build has figures", text)

    def test_present_modes_that_differ_are_pointed_out(self):
        first = self.run_folder(run_id="20261215T061500Z-alder-a")
        second = self.run_folder(run_id="20261215T063000Z-spruce-a", runner="spruce", capture_options={"mode": "Composed: Flip"})
        text = report.compare([first, second])
        self.assertIn("| Present mode | Hardware: Independent Flip | Composed: Flip |", text)
        self.assertIn("The present mode differs between the runs.", text)
        self.assertNotIn("The present mode differs", report.compare([first, first]))

    def test_conditions_nobody_recorded_are_not_claimed_equal(self):
        first, second = self.pair()
        for run_dir in (first, second):
            path = os.path.join(run_dir, "run.json")
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
            record["machine"]["gpu"] = None
            del record["vendor"]
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
        data = report.compare_data([first, second])
        for field in ("save", "profile container", "graphics card", "game settings in force", "title temporal AA",
                      "route", "hook build", "plugin build", "runner rights"):
            self.assertIn(field, data["key"]["unknown"], field)
        text = report.compare([first, second])
        self.assertIn("- Not recorded in any run, so not compared: route, title temporal AA, save, profile container, "
                      "graphics card, weather, game settings in force, frames shown, hook build, plugin build, runner rights",
                      text)

    def test_the_games_own_settings_side_by_side(self):
        first, second = self.pair()
        pins = {"gamma": "15", "grass_lod": "1"}
        entries = {
            first: ({"start": {"values": 8, "off_series_x": {}}, "in_force": pins, "xml_file": None},
                    {"in_place": True, "versions": ["v8"], "sha256": "a" * 64}),
            second: ({"start": {"values": 90, "off_series_x": {}}, "in_force": {"gamma": "15", "grass_lod": None},
                      "xml_file": "data\\7952987A\\storage\\settings\\settings.xml",
                      "file": {"console": "Xbox Series S", "unpinned_off": {}, "unkeyed_off": {"graphics/fsrQuality": "0"},
                               "pinned_off": {"grass_lod": "0.8"}}},
                     {"in_place": True, "versions": ["v8"], "sha256": "b" * 64}),
        }
        for run_dir, (title, container) in entries.items():
            path = os.path.join(run_dir, "checks.json")
            with open(path, encoding="utf-8") as handle:
                checks = json.load(handle)
            checks["title_settings"] = title
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(checks, handle)
            path = os.path.join(run_dir, "run.json")
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
            record["profile_container"] = container
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
        text = report.compare([first, second])
        self.assertIn("## The game's own settings", text)
        self.assertIn("| grass_lod | 1 | unproven |", text)
        self.assertIn("| Title's start values | Series X (8 values shown) | Series X (90 values shown) |", text)
        self.assertIn("settings.xml (Xbox Series S; unpinnable off Series X: graphics/fsrQuality)", text)
        self.assertNotIn("first-runs", text)
        self.assertIn("profile container: v8 (sha256 aaaaaaaaaaaa); v8 (sha256 bbbbbbbbbbbb)", text)


FIXTURES = os.path.join(REPO, "tests", "fixtures", "compare")


def fixture_runs(name):
    folder = os.path.join(FIXTURES, name)
    return [os.path.join(folder, item) for item in sorted(os.listdir(folder))]


class CompareData(unittest.TestCase):
    """compare_data() on the synthetic fixtures of tests/fixtures/compare (design 7.3.8, WP-R acceptance 1, 2, 4)."""

    def test_repeats_are_aggregated_per_build_with_the_median_of_the_valid_ones(self):
        data = report.compare_data(fixture_runs("repeats"))
        self.assertEqual((data["schema"], data["metric"]), ("rbench-compare-1", "fps_mean_of_zones"))
        # Two builds, never two runs of one build: the ranking has one row per build.
        self.assertEqual([(item["rank"], item["runner"], item["build"]) for item in data["ranking"]],
                         [(1, "alder", "rel-v1.0.0-0a0a0a0a"), (2, "birch", "rel-v2.0.0-0b0b0b0b")])
        alder, birch = data["builds"]
        self.assertEqual((alder["n_runs"], alder["n_valid"], alder["n_used"]), (3, 2, 2))
        self.assertAlmostEqual(alder["fps"], 40.3)              # median of 40.0 and 40.6; the invalid 46.0 is out
        self.assertEqual(alder["fps_runs"], [40.0, 40.6])
        self.assertAlmostEqual(alder["p50_ms"], 24.7)
        self.assertAlmostEqual(birch["fps"], 36.2)
        self.assertAlmostEqual(birch["p50_ms"], 27.4)
        self.assertAlmostEqual(alder["spread_pct"], 1.49, places=2)
        self.assertAlmostEqual(birch["spread_pct"], 1.1, places=2)
        self.assertEqual(alder["label"], "alder v1.0.0 (release, exe 0a0a0a0a)")
        self.assertEqual([zone["fps"] for zone in alder["zones"]], [42.3, 38.3])
        self.assertEqual(data["lead"]["text"], "alder leads Birch by 11.3 % in the mean of zones; Birch's median "
                                               "frame time is 10.9 % longer: beyond the 3 % noise rule")
        self.assertEqual((data["lead"]["winner"], data["lead"]["margin_pct"], data["lead"]["p50_longer_pct"],
                          data["lead"]["noise_mean_pct"], data["lead"]["noise_median_pct"]),
                         ("alder", 11.3, 10.9, 3.0, 3.0))
        self.assertEqual(data["lead"]["warnings"], [])
        self.assertEqual([item["text"] for item in data["zone_leads"]],
                         ["alder, +10.7 % over Birch", "alder, +12.0 % over Birch"])
        self.assertEqual(data["ranking"][1]["delta_pct"], -10.2)
        self.assertEqual(data["excluded"], [{"run": "20261102T092000Z-alder-a",
                                             "reason": "invalid: clean.pipelines failed in pass 2"}])
        self.assertEqual([run["repeat"] for run in data["runs"]], [1, 2, 3, 1, 2, 3])
        self.assertEqual([run["used"] for run in data["runs"]], [True, True, False, True, True, True])
        self.assertEqual(data["not_ranked"], [])
        json.dumps(data)                                         # the API sends it as it is

    def test_invalid_runs_count_only_when_asked(self):
        data = report.compare_data(fixture_runs("repeats"), include_invalid=True)
        self.assertEqual(data["excluded"], [])
        self.assertAlmostEqual(data["builds"][0]["fps"], 40.6)  # median of 40.0, 40.6 and 46.0
        self.assertEqual(data["builds"][0]["n_valid"], 2)
        self.assertEqual(data["lead"]["warnings"][0], "invalid runs are included: this is no result")
        self.assertTrue(data["include_invalid"])

    def test_fake_runs_are_named(self):
        root = tempfile.mkdtemp(prefix="rbench-report-")
        self.addCleanup(shutil.rmtree, root, True)
        folders = []
        for source in fixture_runs("repeats"):
            folder = os.path.join(root, os.path.basename(source))
            shutil.copytree(source, folder)
            folders.append(folder)
        self.assertEqual(report.compare_data(folders)["lead"]["warnings"], [])
        path = os.path.join(folders[0], "run.json")
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
        record["flags"] = list(record.get("flags") or []) + ["fake"]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        self.assertEqual(report.compare_data(folders)["lead"]["warnings"],
                         ["fake runs are included: they test the tool and measure nothing"])

    def test_repeats_that_spread_widen_the_noise(self):
        data = report.compare_data(fixture_runs("spread"))
        self.assertAlmostEqual(data["builds"][0]["spread_pct"], 5.0)
        self.assertEqual(data["lead"]["text"], "no lead: repeats of alder spread 5.0 %")
        self.assertIsNone(data["lead"]["winner"])
        self.assertEqual(data["lead"]["noise_mean_pct"], 5.0)
        self.assertEqual(data["lead"]["margin_pct"], 3.9)       # above the 3 % rule, inside the spread
        self.assertEqual(data["lead"]["warnings"], ["repeats of alder spread 5.0 %"])
        self.assertEqual(len(data["ranking"]), 2)                # still ranked by figure, only no lead is called

    def test_one_valid_run_per_build_gives_the_design_example(self):
        data = report.compare_data(fixture_runs("single"))
        lead = data["lead"]
        self.assertEqual(lead["text"], "alder leads Birch by 24.4 % in the mean of zones; Birch's median frame time "
                                       "is 25.3 % longer: beyond the 3 % noise rule")
        self.assertEqual((lead["winner"], lead["margin_pct"], lead["p50_longer_pct"]), ("alder", 24.4, 25.3))
        self.assertEqual(lead["warnings"], ["one valid run each: the repeat spread is not known"])
        self.assertEqual(data["zone_leads"][0], {"zone": 1, "winner": "alder", "text": "alder, +29.0 % over Birch"})
        self.assertEqual([(item["runner"], item["fps"], item["delta_pct"]) for item in data["ranking"]],
                         [("alder", 39.231, 0.0), ("birch", 31.527, -19.6)])
        self.assertEqual([(round(build["fps"], 2), round(build["p50_ms"], 2)) for build in data["builds"][:2]],
                         [(39.23, 25.38), (31.53, 31.79)])       # the figures of the design's example, rounded
        birch = data["builds"][1]
        self.assertEqual((birch["n_valid"], birch["n_runs"], birch["fps_runs"], birch["spread_pct"]),
                         (1, 3, [31.527], None))
        self.assertEqual([item["run"] for item in data["excluded"]],
                         ["20261104T091000Z-birch-a", "20261104T092000Z-birch-a", "20261104T094000Z-spruce-a"])
        self.assertEqual(data["excluded"][2]["reason"], "invalid: clean.pipelines failed in passes 1 and 2")
        self.assertEqual(data["not_ranked"][0]["reason"], "not ranked: none of its runs is usable (see excluded)")
        self.assertIn(["runner build", ["v1.0.0 (release, exe 0a0a0a0a)", "v2.0.0 (release, exe 0b0b0b0b)"]],
                      data["key"]["information"])
        self.assertIn(["route", "virage-reference (fingerprint a1b2c3d4e5f6)"], data["key"]["blocking"]["same"])
        self.assertEqual([item["build"] for item in data["pooled"]], ["rel-v1.0.0-0a0a0a0a", "rel-v2.0.0-0b0b0b0b"])

    def test_markdown_prints_the_same_lead(self):
        for name in ("repeats", "spread", "single"):
            runs = fixture_runs(name)[:3]
            data = report.compare_data(runs)
            text = report.compare(runs)
            self.assertIn("Lead: %s.\n" % data["lead"]["text"], text, name)
            for item in data["zone_leads"]:
                self.assertIn(item["text"], text, name)

    def test_a_repeat_whose_blocking_fields_differ_is_left_out(self):
        root = tempfile.mkdtemp(prefix="rbench-report-")
        self.addCleanup(shutil.rmtree, root, True)
        runs = []
        for source in fixture_runs("repeats"):
            target = os.path.join(root, os.path.basename(source))
            shutil.copytree(source, target)
            runs.append(target)
        path = os.path.join(runs[1], "run.json")
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
        record["machine"]["driver"] = "101.00"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        data = report.compare_data(runs)
        self.assertIn({"run": "20261102T091000Z-alder-a",
                       "reason": "its conditions differ from the other repeats of its build: graphics driver"},
                      data["excluded"])
        self.assertEqual(data["builds"][0]["fps_runs"], [40.0])

    def test_fixtures_are_what_their_generator_writes(self):
        sys.path.insert(0, FIXTURES)
        try:
            import make_fixtures
        finally:
            sys.path.remove(FIXTURES)
        root = tempfile.mkdtemp(prefix="rbench-fixtures-")
        self.addCleanup(shutil.rmtree, root, True)
        written = make_fixtures.write(root)
        for name, folders in written.items():
            self.assertEqual(sorted(os.listdir(os.path.join(FIXTURES, name))),
                             sorted(os.path.basename(folder) for folder in folders), name)
            for folder in folders:
                for file_name in ("run.json", "results.json", "checks.json"):
                    with open(os.path.join(folder, file_name), "rb") as handle:
                        fresh = handle.read()
                    with open(os.path.join(FIXTURES, name, os.path.basename(folder), file_name), "rb") as handle:
                        self.assertEqual(handle.read().replace(b"\r\n", b"\n"), fresh, folder)

    def test_the_library_runs_fly_the_players_own_save(self):
        # Review KF-7: a library run flies the player's own save.
        for name in ("repeats", "spread", "single"):
            kinds = set()
            for folder in fixture_runs(name):
                with open(os.path.join(folder, "run.json"), "r", encoding="utf-8") as handle:
                    kinds.add(json.load(handle)["save"]["kind"])
            self.assertEqual(kinds, {"own"}, name)


class Rank(unittest.TestCase):
    """rank() on per-build aggregates as other callers give them."""

    def build(self, runner, fps, p50, spread=None, p50_spread=None, used=2, key=None):
        return {"runner": runner, "build": key or runner + "-1", "fps": fps, "p50_ms": p50, "spread_pct": spread,
                "p50_spread_pct": p50_spread, "n_used": used, "zones": []}

    def test_the_rule_with_and_without_spread(self):
        result = report.rank([self.build("birch", 36.0, 27.5), self.build("alder", 40.0, 25.0)])
        self.assertEqual([item["runner"] for item in result["ranking"]], ["alder", "birch"])
        self.assertEqual(result["lead"]["winner"], "alder")
        result = report.rank([self.build("birch", 36.0, 27.5, 0.5), self.build("alder", 40.0, 25.0, 12.0)])
        self.assertEqual(result["lead"]["text"], "no lead: repeats of alder spread 12.0 %")
        result = report.rank([self.build("birch", 36.0, 27.5, None, 15.0), self.build("alder", 40.0, 25.0)])
        self.assertEqual(result["lead"]["text"], "no lead: repeats of birch spread 15.0 % in the median frame time")
        result = report.rank([self.build("birch", 39.0, 27.5), self.build("alder", 40.0, 25.0)])
        self.assertEqual(result["lead"]["text"], "no lead: alder and birch are 2.6 % apart in the mean of zones, "
                                                 "within the noise")
        result = report.rank([self.build("birch", 36.0, 25.2), self.build("alder", 40.0, 25.0)])
        self.assertIn("but birch's median frame time is only 0.8 % longer, within the noise", result["lead"]["text"])
        result = report.rank([self.build("birch", 36.0, 27.5, 4.0, 4.0), self.build("alder", 40.0, 25.0, 1.0, 1.0)])
        self.assertTrue(result["lead"]["text"].endswith("beyond the noise of the repeats (4.0 % in the mean, 4.0 % "
                                                        "in the median)"), result["lead"]["text"])
        self.assertEqual(result["lead"]["warnings"], ["repeats of birch spread 4.0 %"])

    def test_two_builds_of_one_runner_are_named_by_build(self):
        result = report.rank([self.build("alder", 36.0, 27.5, key="rel-a"), self.build("alder", 40.0, 25.0, key="rel-b")])
        self.assertEqual(result["lead"]["text"].split(" leads ")[0], "alder rel-b")
        self.assertEqual(result["lead"]["winner_build"], "rel-b")

    def test_one_or_no_build(self):
        self.assertEqual(report.rank([self.build("alder", 40.0, 25.0)])["lead"]["text"],
                         "no lead: only one build has figures, so there is nothing to rank it against")
        self.assertEqual(report.rank([])["lead"]["text"], "no lead: no build has figures")
        self.assertEqual(report.rank([self.build("alder", None, 25.0)])["ranking"], [])

    def test_the_kind_of_an_answer_stays_inside(self):
        """_lead_between says which of its answers it gave; no answer of a comparison gains a key by it."""
        def between(fps, p50, spread=None, p50_spread=None):
            first = {"fps": fps, "p50_ms": p50, "spread_pct": spread, "p50_spread_pct": p50_spread}
            second = {"fps": 36.0, "p50_ms": 27.5, "spread_pct": None, "p50_spread_pct": None}
            return report._lead_between(first, second, "alder", "birch")
        for found, kind, start in ((between(36.5, 27.0), "noise", "no lead: "),
                                   (between(40.0, None), "unclear", "no clear lead: "),
                                   (between(40.0, 27.5), "unclear", "no clear lead: "),
                                   (between(40.0, 27.0), "unclear", "no clear lead: "),
                                   (between(40.0, 25.0, 12.0), "noise", "no lead: repeats of alder spread"),
                                   (between(40.0, 25.0, None, 15.0), "noise", "no lead: repeats of alder spread"),
                                   (between(40.0, 25.0), "lead", "alder leads birch by ")):
            self.assertEqual(found["kind"], kind, found["text"])
            self.assertTrue(found["text"].startswith(start), found["text"])
            self.assertEqual(found["winner"] is not None, kind == "lead")
        zone = {"zone": 1, "spread_pct": None, "p50_spread_pct": None}
        result = report.rank([dict(self.build("birch", 36.0, 27.5), zones=[dict(zone, fps=36.0, p50_ms=27.5)]),
                              dict(self.build("alder", 40.0, 25.0), zones=[dict(zone, fps=40.0, p50_ms=25.0)])])
        self.assertEqual(sorted(result["lead"]), ["caveats", "margin_pct", "noise_mean_pct", "noise_median_pct",
                                                  "p50_longer_pct", "text", "warnings", "winner", "winner_build"])
        self.assertEqual([sorted(item) for item in result["zone_leads"]], [["text", "winner", "zone"]])


class Pairs(Folders):
    """What the Advanced tab takes from the rule of a comparison, so that the rule stays in one place: whether two
    runs would be ranked together, and the word for a change against a base."""

    def key(self, **fields):
        key = dict.fromkeys(report.KEY_FIELDS)
        key.update({"route": "virage-reference (fingerprint a1b2c3d4e5f6)", "zones": "1, 2", "preset": "a (sha256 pra)",
                    "save": "5a7e00000001", "graphics card": "Example GPU", "tool version": "0.1.0",
                    "runner build": "v1.0.0"})
        key.update({name.replace("_", " "): value for name, value in fields.items()})
        return key

    def test_pair_words_names_the_blocking_fields(self):
        base = self.key()
        self.assertEqual(report.pair_words(base, self.key()), {"together": True, "fields": [], "text": ""})
        for other, fields, text in (
                (self.key(preset="b (sha256 prb)"), ["preset"],
                 "Compare would not rank these two together. They differ in: preset."),
                (self.key(preset="b (sha256 prb)", zones="1, 2, 3"), ["zones", "preset"],
                 "Compare would not rank these two together. They differ in: zones and preset."),
                (self.key(preset="b (sha256 prb)", zones="1", route="other", graphics_card="Other GPU"),
                 ["route", "zones", "preset", "graphics card"],
                 "Compare would not rank these two together. They differ in: route, zones, preset and graphics card.")):
            found = report.pair_words(base, other)
            self.assertEqual(found, {"together": False, "fields": fields, "text": text})
            self.assertEqual(report.pair_words(other, base), found, "in either direction")
            self.assertEqual(found["fields"], report._blocking_differences(base, other))
        # What changes nothing that is drawn or measured does not block, and neither does a field one of the two
        # did not record.
        for other in (self.key(tool_version="0.2.0"), self.key(runner_build="v1.1.0"), self.key(graphics_card=None),
                      self.key(preset=None, zones=None), dict.fromkeys(report.KEY_FIELDS),
                      self.key(**{"game settings in force": report.NOT_PROVEN + ": no log"})):
            self.assertEqual(report.pair_words(base, other), {"together": True, "fields": [], "text": ""})
        # A new game is never ranked with a flight from a save, also when nobody recorded that save.
        new_game = self.key(save=report.NO_SAVE_NEW_GAME)
        for other in (base, self.key(save=None)):
            self.assertEqual(report.pair_words(other, new_game)["fields"], ["save"])
        self.assertTrue(report.pair_words(new_game, self.key(save=report.NO_SAVE_NEW_GAME))["together"])

    def test_pair_words_on_two_runs(self):
        first = self.run_folder()
        second = self.run_folder(run_id="20261215T063000Z-birch-a", runner="birch", preset="zz-other")
        keys = [report.comparability_key(item["run"], item["results"], item["checks"], item["dir"])
                for item in map(report.load_run, (first, second))]
        self.assertEqual(report.pair_words(*keys)["text"],
                         "Compare would not rank these two together. They differ in: preset.")
        self.assertTrue(report.pair_words(keys[0], keys[0])["together"])

    def word_by_the_rule(self, base, other, spread, p50_spread):
        """The word by _lead_between itself: the faster of the two is asked against the slower."""
        ahead = other["fps"] >= base["fps"]
        there = dict(base, spread_pct=spread, p50_spread_pct=p50_spread)
        here = dict(other, spread_pct=None, p50_spread_pct=None)
        found = report._lead_between(here if ahead else there, there if ahead else here, "a", "b", zone=True)
        if found["winner"] is not None:
            return "faster" if ahead else "slower"
        return "within the noise" if found["text"].startswith("no lead") else "no clear change"

    def test_pair_reading_follows_the_lead_rule(self):
        base = {"fps": 100.0, "p50_ms": 10.0}
        seen = set()
        for fps in (80.0, 90.0, 96.0, 97.0, 97.05, 97.1, 99.0, 100.0, 101.0, 102.9, 103.0, 104.0, 110.0, 125.0):
            for p50 in (8.0, 9.0, 9.7, 9.72, 9.8, 10.0, 10.2, 10.31, 10.5, 12.5, None):
                for spread, p50_spread in ((None, None), (5.0, None), (None, 5.0), (12.0, 12.0)):
                    other = {"fps": fps, "p50_ms": p50}
                    found = report.pair_reading(base, other, spread, p50_spread)
                    self.assertEqual(sorted(found), ["fps_pct", "p50_pct", "word"])
                    self.assertEqual(found["word"], self.word_by_the_rule(base, other, spread, p50_spread),
                                     (other, spread, p50_spread))
                    self.assertEqual(found["fps_pct"], 100.0 * (fps - 100.0) / 100.0)
                    self.assertEqual(found["p50_pct"], 100.0 * (p50 - 10.0) / 10.0 if p50 else None)
                    seen.add(found["word"])
        self.assertEqual(seen, {"faster", "slower", "within the noise", "no clear change"})
        for other, spreads, word in (
                ({"fps": 110.0, "p50_ms": 9.0}, (), "faster"), ({"fps": 90.0, "p50_ms": 11.2}, (), "slower"),
                ({"fps": 102.0, "p50_ms": 9.0}, (), "within the noise"),
                ({"fps": 98.0, "p50_ms": 12.0}, (), "within the noise"),
                # The mean moved and the median did not move with it, or is not known: a few long frames decide.
                ({"fps": 110.0, "p50_ms": 9.9}, (), "no clear change"),
                ({"fps": 110.0, "p50_ms": 10.4}, (), "no clear change"),
                ({"fps": 110.0, "p50_ms": None}, (), "no clear change"),
                # Inside the spread of the base's own repeats nothing is called.
                ({"fps": 110.0, "p50_ms": 9.0}, (12.0, None), "within the noise"),
                ({"fps": 110.0, "p50_ms": 9.0}, (None, 12.5), "within the noise"),
                ({"fps": 110.0, "p50_ms": 9.0}, (2.0, 2.0), "faster")):
            self.assertEqual(report.pair_reading(base, other, *spreads)["word"], word, (other, spreads))

    def test_the_word_is_counted_on_the_slower_and_the_figure_on_the_base(self):
        """At the 3 % limit the two can differ by a tenth of a per cent: a row that shows -2.95 % is slower by the
        rule, which measures the faster of the two against the slower."""
        base = {"fps": 100.0, "p50_ms": 10.0}
        found = report.pair_reading(base, {"fps": 97.05, "p50_ms": 10.31})
        self.assertEqual((round(found["fps_pct"], 2), round(found["p50_pct"], 2), found["word"]),
                         (-2.95, 3.1, "slower"))
        found = report.pair_reading(base, {"fps": 103.0, "p50_ms": 9.72})
        self.assertEqual((round(found["fps_pct"], 2), round(found["p50_pct"], 2), found["word"]),
                         (3.0, -2.8, "no clear change"))
        self.assertEqual(report.pair_reading(base, {"fps": 97.1, "p50_ms": 10.31})["word"], "within the noise")

    def test_a_missing_figure_has_no_percentage_and_no_frame_rate_no_word(self):
        base = {"fps": 100.0, "p50_ms": 10.0}
        nothing = {"fps_pct": None, "p50_pct": None, "word": None}
        for other in ({"fps": None, "p50_ms": None}, {"fps": 0, "p50_ms": 0.0}, {"fps": -5.0, "p50_ms": -1.0},
                      {"fps": "fast", "p50_ms": True}, {}, None):
            self.assertEqual(report.pair_reading(base, other), nothing, other)
            self.assertEqual(report.pair_reading(other, base), nothing, other)
        self.assertEqual(report.pair_reading(base, {"fps": None, "p50_ms": 9.0}),
                         {"fps_pct": None, "p50_pct": -10.0, "word": None})
        self.assertEqual(report.pair_reading(base, {"fps": 110.0, "p50_ms": 0}),
                         {"fps_pct": 10.0, "p50_pct": None, "word": "no clear change"})
        self.assertEqual(report.pair_reading({"fps": 100.0, "p50_ms": None}, {"fps": 101.0, "p50_ms": 9.0}),
                         {"fps_pct": 1.0, "p50_pct": None, "word": "within the noise"})

    def test_summary_of_equals_run_summary(self):
        run_dir = self.run_folder(checks=[PASSING, dict(PASSING, id="clean.hitches", status="warn")])
        item = report.load_run(run_dir)
        row, verdict = report.summary_of(item)
        self.assertEqual(row, report.run_summary(run_dir))
        self.assertEqual(verdict, report.validity(item["run"], item["results"], item["checks"]))
        self.assertEqual((row["verdict"], verdict["verdict"]), ("valid_with_warnings", "valid_with_warnings"))
        # A folder that holds nothing: summary_of answers for what was loaded, run_summary stays the one that
        # never raises.
        empty = report.load_run(os.path.join(self.root, "no-such-run"))
        self.assertEqual(report.summary_of(empty)[0], report.run_summary(os.path.join(self.root, "no-such-run")))
        with mock.patch.object(report, "summary_of", side_effect=ValueError("odd")):
            self.assertEqual(report.run_summary(run_dir), {"id": os.path.basename(run_dir), "verdict": "invalid",
                                                           "fps_mean_of_zones": None, "problem": "ValueError: odd"})

    def test_capped_zones_are_those_a_comparison_names_no_lead_in(self):
        run_dir = self.run_folder(checks=[PASSING,
                                          {"id": "cap.frame_interval_share", "scope": "pass:2", "status": "warn"},
                                          {"id": "cap.frame_interval_share", "scope": "pass:1", "status": "pass"}])
        item = report.load_run(run_dir)
        self.assertEqual(report.capped_zones(item), {2})
        self.assertEqual(report.capped_zones(item), report._capped_zones([item])[0])
        self.assertEqual(report.capped_zones(report.load_run(self.run_folder(run_id="20261215T063000Z-alder-a"))),
                         set())
        self.assertEqual(report.capped_zones(report.load_run(os.path.join(self.root, "no-such-run"))), set())


class OldRuns(Folders):
    """Runs written before rbench-run-2 load, with the new fields "not recorded" (WP-R acceptance 4)."""

    def old_run(self, run_id, zones, root=None, warm=False):
        from rbench import route
        root = root or self.root
        run_dir, info = build_run(root, run_id=run_id, warm=warm,
                                  zones=tuple((zone, "z%d" % zone, 3.0) for zone in zones))
        data = route.load_route("virage-reference")
        passes = route.plan_passes(data, list(zones), True) if warm else \
            [{"pass": index + 1, "zone": zone} for index, zone in enumerate(zones)]
        env = route.plugin_env(data, passes, run_dir)
        path = os.path.join(run_dir, "run.json")
        with open(path, encoding="utf-8") as handle:
            record = json.load(handle)
        record["env"].update(env)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        return run_dir, record, data

    def test_the_route_key_of_an_old_run_comes_from_its_env_and_path_files(self):
        first, record, data = self.old_run("20261215T061500Z-alder-a", (1, 5))
        other_root = os.path.join(self.root, "elsewhere")
        os.makedirs(other_root)
        second, _, _ = self.old_run("20261215T071500Z-alder-a", (1, 5), other_root)
        third, _, _ = self.old_run("20261215T081500Z-alder-a", (1, 2))
        one = report.route_fingerprint(record, first)
        self.assertRegex(one, "^[0-9a-f]{64}$")
        with open(os.path.join(second, "run.json"), encoding="utf-8") as handle:
            self.assertEqual(report.route_fingerprint(json.load(handle), second), one)     # the folder does not count
        with open(os.path.join(third, "run.json"), encoding="utf-8") as handle:
            self.assertNotEqual(report.route_fingerprint(json.load(handle), third), one)
        with open(os.path.join(first, "p2-path.csv"), "ab") as handle:
            handle.write(b"0")
        self.assertNotEqual(report.route_fingerprint(record, first), one)                 # the path bytes count
        os.remove(os.path.join(first, "p2-path.csv"))
        self.assertIsNone(report.route_fingerprint(record, first))
        self.assertIsNone(report.route_fingerprint({"env": {}}, first))
        self.assertEqual(report.route_fingerprint({"route": {"fingerprint": "f" * 64}}), "f" * 64)

    def test_the_same_key_as_route_fingerprint_where_that_exists(self):
        from rbench import route
        if not hasattr(route, "fingerprint"):
            self.skipTest("route.fingerprint (WP-B) is not in this tree yet")
        run_dir, record, data = self.old_run("20261215T061500Z-alder-a", (1, 5))
        self.assertEqual(report.route_fingerprint(record, run_dir), route.fingerprint(data, [1, 5], False))

    def test_a_warm_lap_is_part_of_the_route_key(self):
        from rbench import route
        cold, cold_record, data = self.old_run("20261215T061500Z-alder-a", (1, 5))
        warm, warm_record, _ = self.old_run("20261215T071500Z-alder-a", (1, 5), warm=True)
        key = report.route_fingerprint(warm_record, warm)
        self.assertEqual(key, route.fingerprint(data, [1, 5], True))
        self.assertNotEqual(key, report.route_fingerprint(cold_record, cold))

    def test_old_runs_load_with_the_new_fields_not_recorded(self):
        first, _, _ = self.old_run("20261215T061500Z-alder-a", (1, 2))
        analyse.analyse_run(first)
        write_checks(first)
        second = os.path.join(REPO, "tests", "fixtures", "runs", "rbench-run-1-birch")
        data = report.compare_data([first, second])
        self.assertEqual([run["verdict"] for run in data["runs"]], ["valid", "valid"])
        self.assertIn("route", [field for field, _ in data["key"]["blocking"]["same"]])
        for field in ("runner rights", "save kind", "graphics vendor verified"):
            self.assertIn(field, data["key"]["unknown"], field)
        summary = report.run_summary(second)
        self.assertEqual((summary["schema"], summary["runner"], summary["build"], summary["verdict"]),
                         ("rbench-run-1", "birch", "exe-0b0b0b0b0b0b", "valid"))


class RunSummary(Folders):
    def test_one_history_row(self):
        run_dir = self.run_folder(checks=[PASSING, dict(PASSING, id="clean.hitches", status="warn")])
        row = report.run_summary(run_dir)
        self.assertEqual(row["id"], "20261215T061500Z-alder-a")
        self.assertEqual((row["date"], row["runner"], row["runner_name"], row["preset"], row["zones"]),
                         ("2026-12-15", "alder", "alder", "zz-test", [1, 2]))
        self.assertEqual((row["build"], row["build_label"]), ("exe-111111111111", "v0.7.4 (exe 11111111)"))
        self.assertEqual(row["verdict"], "valid_with_warnings")
        self.assertAlmostEqual(row["fps_mean_of_zones"], 30.0)
        self.assertEqual(row["counts"], {"pass": 1, "warn": 1, "fail": 0, "unknown": 0})
        self.assertEqual(row["fails"], [])
        json.dumps(row)

    def test_the_capture_backend_is_shown(self):
        run_dir = self.run_folder(capture_record=dict(GOOD_RECORD, backend="broker", broker_version="1.0.0"))
        text = report._report_text(report.load_run(run_dir))
        self.assertIn("- Capture backend: PresentMon through the capture broker 1.0.0.", text)
        plain = self.run_folder(run_id="20261215T063000Z-alder-a")
        self.assertNotIn("Capture backend", report._report_text(report.load_run(plain)))

    def test_damaged_folders_give_a_row(self):
        row = report.run_summary(os.path.join(self.root, "no-such-run"))
        self.assertEqual((row["id"], row["verdict"], row["fps_mean_of_zones"]), ("no-such-run", "invalid", None))
        run_dir = self.run_folder(checks=[dict(PASSING, status="fail")])
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            handle.write("[1, 2")
        row = report.run_summary(run_dir)
        self.assertEqual((row["verdict"], row["fails"]), ("invalid", ["conditions.output_size"]))


class LatestRepeatsTest(unittest.TestCase):
    """latest_repeats: what Home and the Compare page compare when nothing is chosen."""

    @staticmethod
    def row(run_id, runner, job=None, verdict="valid", mode="route", status="complete"):
        return {"id": run_id, "runner": runner, "job": job, "verdict": verdict, "mode": mode, "status": status}

    def test_every_repeat_of_each_runners_last_job(self):
        rows = [self.row("8", "birch", "J2", status="running", verdict="invalid"), self.row("7", "birch", "J2"),
                self.row("6", "alder", "J2", verdict="invalid"), self.row("5", "birch", "J2"),
                self.row("4", "alder", "J2"), self.row("3", "alder", "J1"), self.row("2", "spruce", "J1"),
                self.row("1", "spruce", "J1", verdict="valid_with_warnings")]
        self.assertEqual(report.latest_repeats(rows), ["7", "6", "5", "4", "2", "1"])

    def test_a_job_without_a_valid_run_of_a_runner_does_not_hide_its_last_result(self):
        # The run that failed beside birch's comes along, so that the comparison names it.
        rows = [self.row("4", "alder", "J2", verdict="invalid", status="failed"), self.row("3", "birch", "J2"),
                self.row("2", "alder", "J1"), self.row("1", "alder", "J1")]
        self.assertEqual(report.latest_repeats(rows), ["4", "3", "2", "1"])
        # Also of a runner that never had a valid run ...
        self.assertEqual(report.latest_repeats(rows[:2]), ["4", "3"])
        # ... but not once the runner has flown a valid one since, nor from a job that is not compared.
        again = self.row("5", "alder", "J3")
        self.assertEqual(report.latest_repeats([again] + rows), ["5", "3"])
        alone = self.row("5", "alder", "J3", verdict="invalid", status="failed")
        self.assertEqual(report.latest_repeats([alone] + rows), ["4", "3", "2", "1"])

    def test_single_runs_have_no_repeats(self):
        rows = [self.row("3", "alder"), self.row("2", "alder"), self.row("1", "birch")]
        self.assertEqual(report.latest_repeats(rows), ["3", "1"])

    def test_timed_runs_only_without_a_flight(self):
        rows = [self.row("2", "alder", mode="timed"), self.row("1", "alder", "J1")]
        self.assertEqual(report.latest_repeats(rows), ["1"])
        self.assertEqual(report.latest_repeats(rows[:1]), ["2"])
        self.assertEqual(report.latest_repeats([{"id": "0", "verdict": "invalid", "problem": "damaged"}]), [])

    def test_a_new_game_only_without_a_flight_from_a_save(self):
        rows = [dict(self.row("3", "alder"), start="new_game"), self.row("2", "alder", "J1"),
                dict(self.row("1", "birch", "J1"), start="save")]
        self.assertEqual(report.latest_repeats(rows), ["2", "1"])
        self.assertEqual(report.latest_repeats(rows[:1]), ["3"])
        # A runner that has only flown a new game is not compared while another has flown from a save.
        self.assertEqual(report.latest_repeats([rows[0], rows[2]]), ["1"])


class RunsWithoutAResult(Folders):
    """A run of a compared job that failed, was stopped or was never flown is named with its reason, and counts
    among its build's repeats."""

    JOB = "J20261110T090000Z"
    RAW = "no anchor event 1200 s after the start; the hook's log ends: waiting for the runner | ready: 1 plugin(s)"

    def setUp(self):
        super().setUp()
        self.made = _fixture_helpers()
        self.runs = os.path.join(self.root, "runs")
        # The data folder is another one than the runs' own parent, and holds no job unless a test puts one there.
        self.data = os.path.join(self.root, "data")
        patch = mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": self.data})
        patch.start()
        self.addCleanup(patch.stop)

    def add(self, minute, build, repeat=1, code=None, detail="", status="failed", failed=("run.passes",), job=JOB,
            **options):
        """A run of the job: complete with figures, or ended by code before it had any."""
        run_id = "20261110T09%02d00Z-%s-a" % (minute, build)
        folder = os.path.join(self.runs, run_id)
        os.makedirs(folder)
        record = self.made.run_record(run_id, build, repeat=repeat, **options)
        record["job"]["id"] = job
        zones, medians = self.made.plain(40.0 if build == "alder" else 36.0, 25.0 if build == "alder" else 27.5)
        results = self.made.results_record(run_id, zones, medians)
        if code:
            record.update(status=status, failure={"code": code, "detail": detail})
            results.update(zones=[], overall={}, fps_mean_of_zones=None)
        for name, value in (("run.json", record), ("results.json", results), ("checks.json", self.made.checks_record(
                run_id, [(name, "run") for name in failed] if code else ()))):
            self.made.write_json(os.path.join(folder, name), value)
        return folder

    def write_job(self, *runs, status="stopped", where=None):
        """job.json as jobs.py writes it; runs: (build, repeat, status, folder or None)."""
        folder = os.path.join(where or self.root, "jobs", self.JOB)
        os.makedirs(folder)
        self.made.write_json(os.path.join(folder, "job.json"), {
            "schema": "rbench-jobrecord-1", "id": self.JOB, "status": status, "started_utc": "2026-11-10T09:00:00Z",
            "runs": [{"index": index, "runner": build, "build": self.made.BUILDS[build]["key"], "repeat": repeat,
                      "display_name": self.made.BUILDS[build]["display_name"], "status": word,
                      "build_label": self.made.BUILDS[build]["label"],
                      "run_id": os.path.basename(run) if run else None}
                     for index, (build, repeat, word, run) in enumerate(runs, 1)]})

    def counts(self, data):
        return {build["runner"]: (build["n_valid"], build["n_runs"]) for build in data["builds"]}

    def test_a_run_that_failed_is_named_in_plain_words(self):
        folders = [self.add(0, "alder"), self.add(1, "birch", code="startup_timeout", detail=self.RAW),
                   self.add(2, "alder", 2), self.add(3, "birch", 2)]
        data = report.compare_data(folders)
        self.assertEqual(data["excluded"], [{"run": "20261110T090100Z-birch-a", "reason":
                                             "the run failed: the game did not reach the open world in time"}])
        self.assertEqual(self.counts(data), {"alder": (2, 2), "birch": (1, 2)})
        self.assertEqual([item["runner"] for item in data["ranking"]], ["alder", "birch"])
        text = report.compare(folders)
        self.assertIn("- Left out, run 20261110T090100Z-birch-a: the run failed: the game did not reach the open "
                      "world in time.\n", text)
        self.assertRegex(text, r"\| 2 \| Birch [^|]* \| 36\.00 \| 1 of 2 \|")
        # Alone with a build that has no other run, it stays in sight too: a row without figures and the reason.
        data = report.compare_data(folders[:2])
        self.assertEqual((self.counts(data), len(data["excluded"])), ({"alder": (1, 1), "birch": (0, 1)}, 1))
        for name in export.FORMATS:
            self.assertIn("20261110T090100Z-birch-a", export.compare_export_text(folders[:2], name))

    def test_the_page_gets_what_the_export_does_not(self):
        # Live: the chip of a run that failed said "invalid", the list of the runs left out "the run failed"; and the
        # save that the setup calls ready-made was "bundled" here.
        folders = [self.add(0, "alder"), self.add(1, "birch", code="startup_timeout", detail=self.RAW),
                   self.add(2, "birch", 2, code="stop_requested", status="aborted")]
        for folder in folders:
            _edit_json(os.path.join(folder, "run.json"), lambda record: record["save"].update(kind="bundled"))
        page, data = report.compare_page(folders), report.compare_data(folders)
        self.assertEqual([(run["verdict"], run["status"]) for run in page["runs"]],
                         [("valid", "complete"), ("invalid", "failed"), ("invalid", "aborted")])
        self.assertIn(["save kind", ["ready-made"]], page["key"]["information"])
        self.assertIn(["save kind", ["bundled"]], data["key"]["information"], "the key keeps the record's word")
        for run in page["runs"]:
            del run["status"]
        page["key"]["information"] = data["key"]["information"]
        self.assertEqual(page, data, "and nothing else is another")
        # What is read says it in words, the files for other programs keep the record's word.
        self.assertIn("; save kind: ready-made; ", report.compare(folders))
        self.assertIn("; save kind: ready-made; ", export.compare_export_text(folders, "md"))
        self.assertNotIn("ready-made", export.compare_export_text(folders, "json"))
        shown = {item["field"]: item["value"] for item in report.run_detail(folders[0])["conditions"]}
        self.assertEqual((shown["save kind"], shown["preset"]), ("ready-made", _key_of(folders[0])["preset"]))
        self.assertEqual(report.compare_page([])["runs"], [])

    def test_what_ended_a_run(self):
        for number, (status, code, detail, words) in enumerate((
                ("aborted", "stop_requested", "a stop was requested by the user", "the run was stopped before its end"),
                ("aborted", "console_closed", "the console window was closed", "the run was stopped before its end"),
                ("aborted", "harness_gone", "the harness ended without its clean-up",
                 "rbench ended before the run was over"),
                ("aborted", "foreign_process", "other.exe (process 7) appeared",
                 "the run was stopped: another runner or engine was started on the PC during the run"),
                ("aborted", "capture_not_receiving", "Restart the PC and run again.",
                 "the run was stopped: Restart the PC and run again"),
                ("failed", "runner_exited", "exit code 3",
                 "the run failed: the runner ended before the flight was over"),
                ("failed", "prepare_failed", "The save is gone.", "the run failed: The save is gone"),
                ("failed", "nothing_recorded", "", "the run failed: nothing_recorded"))):
            with self.subTest(code=code):
                data = report.compare_data([self.add(number, "alder", code=code, detail=detail, status=status)])
                self.assertEqual([item["reason"] for item in data["excluded"]], [words])
        # Stopped before anything was checked: the same words.
        data = report.compare_data([self.add(20, "birch", code="user_abort", status="aborted", failed=())])
        self.assertEqual(data["excluded"][0]["reason"], "the run was stopped before its end")

    def test_the_runs_a_stopped_job_never_came_to(self):
        first, second = self.add(0, "alder"), self.add(1, "birch")
        third = self.add(2, "alder", 2, code="stop_requested", status="aborted")
        self.write_job(("alder", 1, "complete", first), ("birch", 1, "complete", second),
                       ("alder", 2, "aborted", third), ("birch", 2, "skipped", None), ("spruce", 1, "skipped", None))
        birch, spruce = self.made.BUILDS["birch"], self.made.BUILDS["spruce"]
        reason = "not flown: the job was stopped before it"
        never = [{"run": None, "runner": item["runner"], "build": item["key"], "repeat": repeat, "reason": reason,
                  "label": "%s %s" % (item["display_name"], item["label"])}
                 for item, repeat in ((birch, 2), (spruce, 1))]
        folders = [first, second, third]
        data = report.compare_data(folders)
        self.assertEqual(data["excluded"], [{"run": os.path.basename(third),
                                             "reason": "the run was stopped before its end"}] + never)
        self.assertEqual(self.counts(data), {"alder": (1, 2), "birch": (1, 2)})
        text = report.compare(folders)
        self.assertIn("- Left out, Birch v2.0.0 (release, exe 0b0b0b0b), repeat 2: %s.\n" % reason, text)
        json.dumps(data)
        # Without birch's own run nothing is said of birch: its runs were taken out by hand. Nor of spruce, which
        # nobody chose: these are not the job's runs any more.
        data = report.compare_data([first, third])
        self.assertEqual([item["run"] for item in data["excluded"]], [os.path.basename(third)])
        self.assertEqual(self.counts(data), {"alder": (1, 2)})
        self.assertEqual(report.compare_data([first])["excluded"], [])
        # A build that was flown since is not told of as missing.
        later = self.add(30, "spruce", job="J20261110T093000Z")
        self.assertEqual([item.get("runner") for item in report.compare_data(folders + [later])["excluded"]],
                         [None, "birch"])

    def test_where_the_job_is_looked_for_and_what_it_may_hold(self):
        def told(status, word="skipped", where=None):
            self.write_job(("alder", 1, "complete", first), ("alder", 2, word, None), status=status, where=where)
            data = report.compare_data([first])
            shutil.rmtree(os.path.join(where or self.root, "jobs"))
            return [item["reason"] for item in data["excluded"]], self.counts(data)["alder"]

        first = self.add(0, "alder")
        self.assertEqual(report.compare_data([first])["excluded"], [])
        self.assertEqual(told("stopped", where=self.data), (["not flown: the job was stopped before it"], (1, 2)),
                         "the runs lie elsewhere than the data folder")
        self.assertEqual(told("failed"), (["not flown: the job ended before it"], (1, 2)))
        self.assertEqual(told("failed", "refused"), (["not flown: rbench did not start it"], (1, 2)))
        # A run that is still to come is not left out.
        self.assertEqual(told("running", "planned"), ([], (1, 1)))
        # A damaged job.json, or a job id that is no plain name, says nothing and stops nothing.
        os.makedirs(os.path.join(self.root, "jobs", self.JOB))
        for content in ("[1", "{}", '{"runs": 7}',
                        '{"runs": [7, {"runner": ["x"], "build": null, "status": "skipped"}]}'):
            with open(os.path.join(self.root, "jobs", self.JOB, "job.json"), "w", encoding="utf-8") as handle:
                handle.write(content)
            self.assertEqual(report.compare_data([first])["excluded"], [], content)
        for name in ("..", "a/../b", 7, None):
            self.edit_run(first, lambda run, name=name: run["job"].update(id=name))
            self.assertEqual(report.compare_data([first])["excluded"], [], name)


class RouteInWords(Folders):
    """The route's fingerprint covers the zones and the warm lap. Where only those differ, they are named."""

    def folder(self, minute, build, fingerprint, zones=(1, 2), warm=True):
        made = _fixture_helpers()
        run_id = "20261111T09%02d00Z-%s-a" % (minute, build)
        folder = os.path.join(self.root, run_id)
        os.makedirs(folder)
        record = made.run_record(run_id, build, warm=warm)
        record["route"].update(fingerprint=fingerprint * 16, zones=list(zones))
        results = made.results_record(run_id, *made.plain(40.0, 25.0))
        results["zones"] = [zone for zone in results["zones"] if zone["zone"] in zones]
        for name, value in (("run.json", record), ("results.json", results),
                            ("checks.json", made.checks_record(run_id))):
            made.write_json(os.path.join(folder, name), value)
        return folder

    def test_the_hint_for_two_runs(self):
        with_lap = self.folder(0, "alder", "a")
        no_rank = "Compare would not rank these two together. "
        lap = "One was flown with the warm lap, the other without it."
        for minute, (options, fields, text) in enumerate((
                (("b", (1, 2), False), ["route"], no_rank + lap),
                (("c", (1,), True), ["route", "zones"], no_rank + "They differ in: zones."),
                (("d", (1,), False), ["route", "zones"], no_rank + lap + " They also differ in: zones."),
                # The same zones and laps on another fingerprint: that is another route.
                (("e", (1, 2), True), ["route"], no_rank + "They differ in: route.")), 1):
            found = report.pair_words(_key_of(with_lap), _key_of(self.folder(minute, "birch", *options)))
            self.assertEqual(found, {"together": False, "fields": fields, "text": text})
        # Another weather stands in the route's own name: it is told as before.
        key = _key_of(with_lap)
        other = dict(key, route="virage-reference, rain (fingerprint 0)", **{"warm state": "none"})
        self.assertEqual(report.pair_words(key, other)["text"], no_rank + "They differ in: route.")

    def test_a_comparison(self):
        alder, birch = self.folder(0, "alder", "a"), self.folder(1, "birch", "b", warm=False)
        spruce, short = self.folder(2, "spruce", "a"), self.folder(3, "birch", "c", (1,))
        data = report.compare_data([alder, birch])
        self.assertEqual(data["lead"]["text"],
                         "no lead: the builds were not made under the same conditions (the warm lap differs)")
        self.assertEqual({item["reason"] for item in data["not_ranked"]},
                         {"not ranked: the builds differ in the warm lap, and no group of builds with equal conditions "
                          "is the largest"})
        self.assertEqual([item["fields"] for item in data["not_ranked"]], [["route"], ["route"]], "the rule stays")
        # The banner's lists: the lap stands where the route stood, once.
        self.assertEqual(data["key"]["blocking"]["different"], [["warm lap", ["yes", "no"]]])
        self.assertEqual(data["key"]["caveat"]["different"], [])
        data = report.compare_data([alder, birch, spruce])
        self.assertEqual([item["reason"] for item in data["not_ranked"]], ["not ranked: the warm lap differs"])
        data = report.compare_data([alder, short, spruce])
        self.assertEqual([item["reason"] for item in data["not_ranked"]], ["not ranked: zones differ"])
        self.assertEqual(data["key"]["blocking"]["different"], [["zones", ["1, 2", "1"]]])
        # Repeats of one build.
        data = report.compare_data([birch, short])
        self.assertEqual([item["reason"] for item in data["excluded"]],
                         ["its conditions differ from the other repeats of its build: the warm lap, zones"])
        # One pair that differs in the route alone is enough to name the route.
        other = self.folder(4, "spruce", "d")
        data = report.compare_data([alder, birch, other])
        self.assertIn("the builds differ in route,", data["not_ranked"][0]["reason"])
        self.assertEqual([item[0] for item in data["key"]["blocking"]["different"]], ["route"])


class RunHistory(Folders):
    """list_runs, find_run, run_detail and set_label: the run history and the run page (design 7.3.9)."""

    def three_runs(self):
        first = self.run_folder(run_id="20261215T061500Z-alder-a", created="2026-12-15T06:15:00Z")
        second = self.run_folder(run_id="20261215T071500Z-birch-a", runner="birch", created="2026-12-15T07:15:00Z",
                                 checks=[dict(PASSING, status="fail")])
        third = self.run_folder(run_id="20261216T061500Z-alder-b", preset="zz-other", created="2026-12-16T06:15:00Z")
        os.makedirs(os.path.join(self.root, "not-a-run"))
        return first, second, third

    def test_the_history_newest_first_and_filtered(self):
        first, second, third = self.three_runs()
        ids = lambda rows: [row["id"] for row in rows]
        self.assertEqual(ids(report.list_runs(self.root)), [os.path.basename(third), os.path.basename(second),
                                                            os.path.basename(first)])
        self.assertEqual(ids(report.list_runs(self.root, runner="birch")), [os.path.basename(second)])
        self.assertEqual(ids(report.list_runs(self.root, verdict="invalid")), [os.path.basename(second)])
        self.assertEqual(ids(report.list_runs(self.root, preset="zz-other")), [os.path.basename(third)])
        self.assertEqual(ids(report.list_runs(self.root, limit=1)), [os.path.basename(third)])
        report.set_label(first, "Before the driver update")
        self.assertEqual(ids(report.list_runs(self.root, q="DRIVER")), [os.path.basename(first)])
        self.assertEqual(ids(report.list_runs(self.root, q="birch-a")), [os.path.basename(second)])
        self.assertEqual(report.list_runs(os.path.join(self.root, "missing")), [])
        json.dumps(report.list_runs(self.root))

    def test_a_run_is_found_by_its_id_only(self):
        first, _, _ = self.three_runs()
        self.assertEqual(report.find_run(self.root, os.path.basename(first)), first)
        for odd in ("..", "../" + os.path.basename(first), os.path.basename(first) + "\\..", "", "not-a-run",
                    "missing", None, 7, "a" * 200, "C:x", "/abs"):
            self.assertIsNone(report.find_run(self.root, odd), odd)

    def test_the_run_page(self):
        run_dir = self.run_folder(checks=[PASSING, dict(PASSING, id="clean.hitches", status="warn", observed="2 hitches")],
                                  flags=("runner_killed",))
        detail = report.run_detail(run_dir)
        self.assertEqual(detail["schema"], "rbench-run-detail-1")
        self.assertEqual(detail["summary"], report.run_summary(run_dir))
        self.assertEqual(detail["verdict"]["verdict"], "valid_with_warnings")
        self.assertEqual([(zone["zone"], zone["name"]) for zone in detail["zones"]], [(1, "island-road"), (2, "downtown")])
        self.assertAlmostEqual(detail["zones"][0]["fps"], 40.0)
        self.assertAlmostEqual(detail["fps_mean_of_zones"], 30.0)
        self.assertEqual(detail["overall"]["name"], "all zones (pooled)")
        self.assertEqual(set(detail["zones"][0]), {"zone", "pass", "name", "seconds", "frames", "fps", "low_1pct_fps",
                                                   "low_0_1pct_fps", "p50_ms", "p95_ms", "p99_ms", "p99_9_ms",
                                                   "frames_over_100ms", "worst_ms"})
        self.assertEqual(detail["checks"]["counts"], {"pass": 1, "warn": 1, "fail": 0, "unknown": 0})
        self.assertEqual([(issue["id"], issue["status"]) for issue in detail["checks"]["issues"]],
                         [("clean.hitches", "warn")])
        self.assertTrue(detail["checks"]["issues"][0]["text"])
        self.assertEqual(detail["flags"], [{"flag": "runner_killed", "text": report.FLAG_WORDS["runner_killed"]}])
        fields = {item["field"]: item for item in detail["conditions"]}
        self.assertEqual(set(fields), set(report.KEY_FIELDS))
        self.assertEqual(fields["preset"]["class"], "blocking")
        self.assertIsNone(fields["save kind"]["value"])          # an rbench-run-1 record: not recorded
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            timeline = json.load(handle)["timeline_qpc"]
        self.assertEqual(detail["timing"], {   # seconds from the runner's start, as the run page says them
            "world_reached_s": round((timeline["first_event"] - timeline["runner_started"]) / 1e7, 1),
            "run_s": round((timeline["runner_exited"] - timeline["runner_started"]) / 1e7, 1)})
        self.assertIn({"name": "run.json", "bytes": os.path.getsize(os.path.join(run_dir, "run.json"))},
                      detail["files"])
        json.dumps(detail)

    # What the hook's log said at the end of a run of an older rbench, in one line with rbench's own words.
    RAW = ("no anchor event 1200 s after the start; the hook's log ends: [12:00:01.120] ready: 1 plugin(s); waiting | "
           "[12:00:02.000] scripts: 0")

    def test_why_a_run_failed_is_told_apart_from_what_it_recorded(self):
        # Live: the page's sentence ran into raw lines of the hook's log.
        run_dir = self.run_folder(analysed=False, checks=[dict(PASSING, id="run.passes", status="fail")],
                                  status="failed", failure={"code": "startup_timeout", "detail": self.RAW})
        detail = report.run_detail(run_dir)
        self.assertEqual(detail["failure"], {
            "reason": "the run failed: the game did not reach the open world in time (%s)" % self.RAW,
            "headline": "The run failed: the game did not reach the open world in time.",
            "advice": "Run again and look at the game's window: it shows where the start stops.",
            "details": self.RAW + " [startup_timeout]"})
        self.assertEqual(detail["verdict"]["reasons"].count(detail["failure"]["reason"]), 1, "the page finds its line")
        text = report.write_report(run_dir)
        self.assertEqual(text.count("log ends"), 1, text)
        self.assertIn("\n  - Details: %s [startup_timeout]\n" % self.RAW, text)
        json.dumps(detail)
        # A run that came to its end, or that lacks a pass, has nothing of the kind.
        for status in ("complete", "incomplete", "running", None):
            self.assertIsNone(report.failure_words({"status": status, "failure": {"code": "x", "detail": "y"}}))

    def test_the_plain_words_of_every_failure(self):
        def told(code, detail="", status="failed", **more):
            words = report.failure_words(dict({"status": status, "failure": {"code": code, "detail": detail}}, **more))
            self.assertRegex(words["headline"], r"^(?:[A-Z]|rbench ).*[^.]\.$")
            self.assertNotRegex(words["headline"] + words["advice"],
                                r"[a-z]_[a-z]|log ends|its log: |its log says|Error:|Errno")
            return words["headline"], words["advice"], words["details"]
        in_time = "The run failed: the game did not reach the open world in time."
        waited = "rbench waited 5 minutes. Run again and look at the game's window: it shows where the start stops"
        self.assertEqual(told("startup_timeout", waited),
                         (in_time, "rbench waited 5 minutes. Run again and look at the game's window: it shows where "
                                   "the start stops.", ""))
        # What stands in a log or comes from the system is never in the sentences, and always under Details.
        for code, detail in (("hook_inert", "[1.2] preflight refused: no pattern; staying inert"),
                             ("hook_timeout", "the hook was not ready 180 s after the start; its log: a | b"),
                             ("startup_timeout", self.RAW), ("runner_exited", "ended by itself with exit code 3"),
                             ("scenario_error", "player_unavailable in pass 1 zone 1 island-road"),
                             ("scenario_mismatch", "expected phase/flight, got finish/flyover"),
                             ("scenario_timeout", "pass 1: no phase/flight within 90 s of the anchor"),
                             ("capture_failed", "the capture did not start: OSError: [Errno 5] no"),
                             ("runner_start_failed", "the runner could not be started: [WinError 5] no"),
                             ("harness_error", "KeyError: 'x'"), ("nothing_recorded", "pass 1: not one frame"),
                             ("runner_stalled", "no new line in runner.log for 60 s")):
            with self.subTest(code=code):
                headline, advice, details = told(code, detail)
                self.assertTrue(headline.startswith("The run failed: "))
                self.assertTrue(advice.endswith("."), advice)
                self.assertEqual(details, "%s [%s]" % (detail, code))
        # A detail that is written for the user stays in sight, without the log it quotes.
        self.assertEqual(told("runner_stalled", "no new line in runner.log for 60 s, and the runner has a box of its "
                                                "own open (its title is in the run's log). On its card, look")[1],
                         "The runner has a box of its own open (its title is in the run's log). On its card, look.")
        self.assertEqual(told("runner_stalled", "no new line in runner.log for 60 s. At a start look")[1],
                         "At a start look.")
        self.assertEqual(told("scenario_error", "player_unavailable in pass 1 zone 1 a: No player. Run again.")[1],
                         "No player. Run again.")
        self.assertEqual(told("prepare_failed", "The save is gone. Take it again"),
                         ("The run failed: rbench could not prepare the run.", "The save is gone. Take it again.", ""))
        for quoted, sentence in (
                ("rbench's proxy could not load it (its log says: hook: not loaded (5). x). Something on this PC may",
                 "rbench's proxy could not load it. Something on this PC may."),
                ("It was not loaded within 90 s. The proxy's log ends: a. b | c. Run again, or leave it.",
                 "It was not loaded within 90 s. Run again, or leave it.")):
            self.assertEqual(told("flight_file_not_loaded", quoted)[1:],
                             (sentence, quoted + " [flight_file_not_loaded]"))
        # A run that was stopped, and one that ended with a code nobody gave words to.
        self.assertEqual(told("stop_requested", "a stop was requested by the user (x)", "aborted"),
                         ("The run was stopped before its end.", "",
                          "a stop was requested by the user (x) [stop_requested]"))
        self.assertEqual(told("harness_gone", "", "aborted"),
                         ("rbench ended before the run was over.", "Run again.", ""))
        self.assertEqual(told("foreign_process", "other.exe (process 7) appeared", "aborted")[0],
                         "The run was stopped: another runner or engine was started on the PC during the run.")
        self.assertEqual(told("a_new_code", "words"), ("The run failed: a new code.", "", "words [a_new_code]"))
        for code in (None, 7, ""):
            self.assertEqual(told(code)[0], "The run failed: no reason recorded.")
        self.assertEqual(told("runner_exited", "alder.exe ended", mode="timed")[:2],
                         ("The run failed: the game ended before the recording was over.",
                          "Start the game again and record once more."))
        # Every way in which the supervision or a step of a run ends it has words of its own.
        raised, folder = set(), os.path.dirname(report.__file__)
        for name in ("supervise.py", "runone.py", "providers.py"):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                raised.update(re.findall(r'(?:_end\(|_Failure\(|return "failed", |return )"([a-z]+_[a-z_]+)"',
                                         handle.read()))
        self.assertLessEqual({"startup_timeout", "capture_failed", "hook_inert", "hook_timeout"}, raised)
        for code in raised:
            self.assertTrue(code in report.FAILURE_ADVICE or code in report.TOLD_BY_DETAIL, code)

    def test_a_profile_check_of_an_older_rbench_reads_right(self):
        old = {"id": "runner.nvprofile", "scope": "run", "status": "warn", "expected": "set",
               "observed": "the shader heap and DXCache settings are set", "evidence": "the line",
               "headline": "The runner's NVIDIA driver profile is not set, which can cost speed.",
               "advice": "Apply it."}
        run_dir = self.run_folder(checks=[PASSING, old])
        self.assertEqual(report.run_summary(run_dir)["verdict"], "valid")
        detail = report.run_detail(run_dir)
        self.assertEqual((detail["verdict"]["verdict"], detail["checks"]["issues"]), ("valid", []))
        self.assertEqual(detail["checks"]["counts"], {"pass": 2, "warn": 0, "fail": 0, "unknown": 0})
        self.assertNotIn("not set", report.write_report(run_dir))

    def test_the_run_page_of_damaged_folders(self):
        detail = report.run_detail(os.path.join(self.root, "no-such-run"))
        self.assertEqual((detail["verdict"]["verdict"], detail["zones"], detail["files"], detail["overall"]),
                         ("invalid", [], [], None))
        self.assertEqual(detail["timing"], {"world_reached_s": None, "run_s": None})
        run_dir = self.run_folder(analysed=False, checks=None)
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            handle.write('{"timeline_qpc": {"runner_started": "x"}, "qpc_hz": 0, "flags": [3]}')
        detail = report.run_detail(run_dir)
        self.assertEqual((detail["timing"]["run_s"], detail["checks"]["present"], detail["flags"]), (None, False, []))
        json.dumps(detail)

    def test_a_label_is_set_in_run_json_and_the_report(self):
        run_dir = self.run_folder()
        report.write_report(run_dir)
        row = report.set_label(run_dir, "  Before the driver update  ")
        self.assertEqual(row["label"], "Before the driver update")
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(record["label"], "Before the driver update")
        self.assertEqual(record["status"], "complete")            # the rest of the record is kept
        with open(os.path.join(run_dir, report.REPORT_NAME), encoding="utf-8") as handle:
            self.assertIn("Before the driver update", handle.read())
        self.assertFalse([name for name in os.listdir(run_dir) if name.endswith(".tmp")])
        self.assertEqual(report.set_label(run_dir, "")["label"], "")

    def test_a_label_that_cannot_be_set(self):
        run_dir = self.run_folder()
        for label, words in ((None, "text"), ("x" * 201, "longer"), ("two\nlines", "control"), ("bell\x07", "control")):
            with self.assertRaises(report.LabelError) as caught:
                report.set_label(run_dir, label)
            self.assertIn(words, str(caught.exception))
        for status in ("preparing", "prepared", "running"):
            live = self.run_folder(run_id="live-%s" % status, status=status)
            with self.assertRaises(report.LabelError) as caught:
                report.set_label(live, "x")
            self.assertIn("still being written", str(caught.exception))
        with self.assertRaises(OSError):
            report.set_label(os.path.join(self.root, "no-such-run"), "x")
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["label"], "")

class StreamlineInAComparison(unittest.TestCase):
    def test_a_comparison_knows_how_each_runs_frames_reached_the_screen(self):
        # Live: a runner that showed its frames without Streamline was compared with one that used it; each run's
        # own check advised comparing only like with like, and the comparison said nothing.
        from rbench import report
        checks = lambda status: {"checks": [{"id": "conditions.streamline", "status": status}]}
        self.assertEqual(report._streamline_words(checks("pass")), "through Streamline")
        self.assertEqual(report._streamline_words(checks("warn")), "without Streamline")
        self.assertIsNone(report._streamline_words(checks("unknown")))
        self.assertIsNone(report._streamline_words(None))
        self.assertIn("frames shown", report.CAVEAT_FIELDS)
        self.assertEqual(report.FIELD_CLASSES["frames shown"], "caveat")


class OneFrameIsNoFigure(unittest.TestCase):
    def test_a_pass_with_almost_no_frames_shows_no_mean(self):
        # Live flight: the capture lost its frames, one frame was left in the measured lap, and the lists showed
        # "31.75" as if it were a result.
        from rbench import report
        whole = {"fps_mean_of_zones": 31.75, "zones": [{"diagnostics": {"frames_cover_share": 1.0}}]}
        thin = {"fps_mean_of_zones": 31.75, "zones": [{"diagnostics": {"frames_cover_share": 0.0005}}]}
        old = {"fps_mean_of_zones": 31.75, "zones": [{"diagnostics": {}}]}
        self.assertEqual(report.shown_mean(whole), 31.75)
        self.assertIsNone(report.shown_mean(thin))
        self.assertEqual(report.shown_mean(old), 31.75)
        # A run analysed before the share was recorded is judged by what it holds: 1 frame at 31.75 fps is 0.03 s
        # of a 60 s window; 1,700 frames at 28.3 fps fill it.
        early = {"fps_mean_of_zones": 31.75, "zones": [{"samples": 1, "fps_mean": 31.75, "window_s": 60.0}]}
        full = {"fps_mean_of_zones": 28.3, "zones": [{"samples": 1700, "fps_mean": 28.3, "window_s": 60.0}]}
        self.assertIsNone(report.shown_mean(early))
        self.assertEqual(report.shown_mean(full), 28.3)


class WeatherInAComparison(unittest.TestCase):
    def folder(self, hashes):
        import json, shutil, tempfile
        root = tempfile.mkdtemp(prefix="rbench-test-weather-")
        self.addCleanup(shutil.rmtree, root, True)
        names = [("phase", "flight"), ("checkpoint", "quarter"), ("checkpoint", "half"), ("finish", "flyover")]
        with open(os.path.join(root, "scenario.jsonl"), "w", encoding="utf-8") as handle:
            for (event, name), value in zip(names, hashes):
                handle.write(json.dumps({"event": event, "name": name, "weather_hash": value}) + "\n")
        return root

    def test_changed_weather_is_another_condition(self):
        # Live: one runner let the game change the weather in every pass, the others kept the route's.
        kept = report._weather_words(self.folder([7, 7, 7, 7]))
        changed = report._weather_words(self.folder([7, 8, 9, 9]))
        self.assertEqual(kept, "as the route sets it")
        self.assertEqual(changed, "changed during the flight (7, 8, 9)")
        self.assertIn("weather", report._blocking_differences({"weather": kept}, {"weather": changed}))
        self.assertEqual(changed, report._weather_words(self.folder([7, 8, 9, 9])))     # repeats still agree
        self.assertIsNone(report._weather_words(self.folder([0, 0, 0, 0])))             # not told: never blocks


class NewGameRuns(Folders):
    """A run that started as a new game (run.json save.start): no save, flown by VIrage's flight file. Its key
    values keep it apart from every flight from a save, and from a new game flown by another flight file. No run of
    rbench has made such a record yet: the records are built as the settled design writes them
    (checks_support.new_game_record)."""

    FILE = cs.FLIGHT_FILE_SHA256
    OTHER_FILE = hashlib.sha256(b"another constructed file in the place of a flight file\n").hexdigest()

    def setUp(self):
        super().setUp()
        from rbench import route
        self.route = route
        self.data = route.load_route("virage-reference")
        self.made = _fixture_helpers()

    def fingerprint(self, digest=None):
        """The fingerprint route.py gives the fixture runs' flight (zones 1 and 2 after a warm lap)."""
        if digest is None:
            return self.route.fingerprint(self.data, [1, 2], True)
        return self.route.fingerprint(self.data, [1, 2], True, start="new_game", flight_file=digest)

    def record(self, run_id, build, digest=None, version=cs.FLIGHT_FILE_VERSION, practice=False):
        """run.json of a fixture run: from a save, or (with digest or practice) started as a new game."""
        record = self.made.run_record(run_id, build)
        record["route"]["fingerprint"] = self.fingerprint()
        if digest or practice:
            cs.new_game_record(record, digest, version=version, practice=practice)
            record["route"]["fingerprint"] = self.fingerprint(self.route.PRACTICE_FLIGHT_FILE if practice else digest)
        return record

    def add(self, run_id, build, figures, digest=None, change=None, **options):
        """A run folder with that record, valid checks and two zones of figures. change gets the record before it
        is written."""
        folder = os.path.join(self.root, run_id)
        os.makedirs(folder)
        record = self.record(run_id, build, digest, **options)
        if change:
            change(record)
        self.made.write_json(os.path.join(folder, "run.json"), record)
        self.made.write_json(os.path.join(folder, "checks.json"), self.made.checks_record(run_id))
        zones, medians = self.made.plain(*figures)
        self.made.write_json(os.path.join(folder, "results.json"),
                             self.made.results_record(run_id, zones, medians, None, figures[1]))
        return folder

    def key(self, record):
        return report.comparability_key(record, self.made.results_record(record["id"], *self.made.plain(40.0, 24.6)),
                                        self.made.checks_record(record["id"]))

    def test_the_key_values_of_a_new_game_run(self):
        from_save = self.key(self.record("20261106T090000Z-alder-a", "alder"))
        new_game = self.key(self.record("20261106T090000Z-alder-a", "alder", self.FILE))
        changed = {field: new_game[field] for field in report.KEY_FIELDS if new_game[field] != from_save[field]}
        self.assertEqual(changed, {
            "route": "virage-reference (fingerprint %s)" % self.fingerprint(self.FILE)[:12],
            "save": "none (new game)",
            "hook": "virage 0.7.3 (sha256 %s)" % self.FILE[:12],
            "hook build": "VIrage 0.7.3 (sha256 %s)" % self.FILE[:12],
            "plugin build": "part of the flight file",
            "save kind": "none"})
        self.assertEqual((from_save["save"], from_save["hook"], from_save["hook build"], from_save["plugin build"]),
                         ("5a7e00000001", "shvi", "hook pack 1", "hook pack 1"))
        # The three that changed and block are enough to keep the two apart, each one alone.
        self.assertEqual(report._blocking_differences(from_save, new_game), ["route", "save", "hook"])
        for field in ("route", "save", "hook"):
            self.assertIn(field, report.BLOCKING_FIELDS)
            self.assertEqual(report._blocking_differences(from_save, dict(from_save, **{field: new_game[field]})),
                             [field])
        # A practice run stages no file: it says so, and is its own group.
        practice = self.key(self.record("20261106T090000Z-alder-a", "alder", practice=True))
        self.assertEqual((practice["save"], practice["hook"], practice["hook build"], practice["plugin build"]),
                         ("none (new game)", "virage 0.7.3 (practice)", "fake", "fake"))
        self.assertEqual(report._blocking_differences(practice, new_game), ["route", "hook"])

    def test_only_what_the_record_says_makes_these_values(self):
        def key_of(change):
            record = self.record("20261106T090000Z-alder-a", "alder", self.FILE)
            change(record)
            return self.key(record)

        # A hash a new-game record holds all the same is shown: a record that is wrong must not hide a save.
        self.assertEqual(key_of(lambda record: record["save"].update(sha256="5a7e00000002"))["save"], "5a7e00000002")
        self.assertEqual(key_of(lambda record: record["vendor"].update(save_sha256="5a7e00000003"))["save"],
                         "5a7e00000003")
        # Without the start in its save block a record is a flight from a save, whatever its provider is called:
        # no save value is made up for it, and a name rbench does not know stays "not recorded".
        for start in ("save", "new game", None, True):
            key = key_of(lambda record: (record["save"].update(start=start), record["hook_pack"].pop("flight_file")))
            self.assertEqual((key["save"], key["hook"], key["plugin build"]), (None, None, None), start)
        self.assertEqual(report.comparability_key({"provider": "virage"}, {})["hook"], None)
        self.assertEqual(report.comparability_key({"provider": "virage", "save": {"kind": "none"}}, {})["save"], None)
        # The start alone gives the save value, the block alone the hook value.
        key = key_of(lambda record: record["hook_pack"].pop("flight_file"))
        self.assertEqual((key["save"], key["hook"]), ("none (new game)", None))
        self.assertEqual(report.comparability_key({"save": {"start": "new_game"}}, {})["save"], "none (new game)")
        key = key_of(lambda record: record["save"].update(start="save", sha256="5a7e00000001"))
        self.assertEqual((key["save"], key["hook"]), ("5a7e00000001", "virage 0.7.3 (sha256 %s)" % self.FILE[:12]))
        # A block with a gap still gives a value that blocks, never "not recorded".
        for values, hook in (({"version": None}, "virage version not recorded (sha256 %s)" % self.FILE[:12]),
                             ({"sha256": None}, "virage 0.7.3 (sha256 not recorded)"),
                             ({"version": "0.8.0"}, "virage 0.8.0 (sha256 %s)" % self.FILE[:12])):
            key = key_of(lambda record: record["hook_pack"]["flight_file"].update(values))
            self.assertEqual(key["hook"], hook)
        # Only "fake": true makes a practice run of it, for the hook and the two builds as for the fingerprint.
        key = key_of(lambda record: record["hook_pack"]["flight_file"].update(fake="yes"))
        self.assertEqual((key["hook"], key["hook build"], key["plugin build"]),
                         ("virage 0.7.3 (sha256 %s)" % self.FILE[:12], "VIrage 0.7.3 (sha256 %s)" % self.FILE[:12],
                          "part of the flight file"))
        # The fields and their classes are the ones every run has.
        self.assertEqual(sorted(key), sorted(report.KEY_FIELDS))

    def test_a_new_game_and_a_flight_from_a_save_are_never_ranked_together(self):
        # Two builds, the same preset and zones, one flown from a save and one as a new game.
        from_save = self.add("20261106T090000Z-alder-a", "alder", (40.0, 24.6))
        new_game = self.add("20261106T091000Z-birch-a", "birch", (36.0, 27.2), self.FILE)
        data = report.compare_data([from_save, new_game])
        self.assertEqual(data["ranking"], [])
        self.assertEqual(data["lead"]["text"], "no lead: the builds were not made under the same conditions (route, "
                                               "save and hook differ)")
        self.assertIsNone(data["lead"]["winner"])
        self.assertEqual([(item["runner"], item["fields"], item["reason"]) for item in data["not_ranked"]],
                         [(runner, ["route", "save", "hook"],
                           "not ranked: the builds differ in route, save and hook, and no group of builds with equal "
                           "conditions is the largest") for runner in ("alder", "birch")])
        self.assertEqual([field for field, _values in data["key"]["blocking"]["different"]], ["route", "save", "hook"])
        text = report.compare([from_save, new_game])
        self.assertIn("Lead: no lead: the builds were not made under the same conditions (route, save and hook "
                      "differ).\n", text)
        self.assertIn("- Birch v2.0.0 (release, exe 0b0b0b0b): not ranked: the builds differ in route, save and hook, "
                      "and no group of builds with equal conditions is the largest.\n", text)
        self.assertIn("- Different (blocking: builds that differ are not ranked together): route: virage-reference "
                      "(fingerprint %s); virage-reference (fingerprint %s); save: 5a7e00000001; none (new game); "
                      "hook: shvi; virage 0.7.3 (sha256 %s).\n"
                      % (self.fingerprint()[:12], self.fingerprint(self.FILE)[:12], self.FILE[:12]), text)
        # The figures are still shown, only no build is placed.
        self.assertIn("| - | Birch v2.0.0 (release, exe 0b0b0b0b) | 36.00 | 1 of 1 | not known (one run) | not ranked "
                      "|", text)
        # One build flown both ways: its runs are no repeats of each other. The start most of them had stays.
        second = self.add("20261106T092000Z-alder-a", "alder", (40.4, 24.7))
        odd = self.add("20261106T093000Z-alder-a", "alder", (44.0, 22.0), self.FILE)
        data = report.compare_data([from_save, second, odd])
        self.assertEqual(data["excluded"], [{"run": "20261106T093000Z-alder-a",
                                             "reason": "its conditions differ from the other repeats of its build: "
                                                       "route, save, hook"}])
        self.assertEqual(data["builds"][0]["fps_runs"], [40.0, 40.4])
        more = self.add("20261106T094000Z-alder-a", "alder", (44.4, 22.2), self.FILE)
        data = report.compare_data([from_save, odd, more])
        self.assertEqual(data["excluded"], [{"run": "20261106T090000Z-alder-a",
                                             "reason": "its conditions differ from the other repeats of its build: "
                                                       "route, save, hook"}])
        self.assertEqual(data["builds"][0]["fps_runs"], [44.0, 44.4])
        # With a third build from a save the two flights from a save are ranked, and the new game stands apart.
        third = self.add("20261106T095000Z-spruce-a", "spruce", (33.0, 30.0))
        data = report.compare_data([from_save, new_game, third])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["alder", "spruce"])
        self.assertEqual([(item["runner"], item["reason"]) for item in data["not_ranked"]],
                         [("birch", "not ranked: route, save and hook differ")])

    def test_a_run_that_records_nothing_is_no_bridge_between_the_two_starts(self):
        # A record that names no route, no save and no hook (made by hand, or damaged) differs from no run in a
        # field it does not record. It does not say that it started a new game, so it flew from a save
        # (runners.start_of_run): it is ranked with the flights from a save and never with a new game.
        def nothing_recorded(record):
            del record["route"]["fingerprint"]
            record.update(save={}, hook_pack={}, provider=None)

        from_save = self.add("20261106T090000Z-alder-a", "alder", (40.0, 24.6))
        new_game = self.add("20261106T091000Z-birch-a", "birch", (36.0, 27.2), self.FILE)
        bare = self.add("20261106T092000Z-spruce-a", "spruce", (33.0, 30.0), change=nothing_recorded)
        keys = [_key_of(folder) for folder in (from_save, new_game, bare)]
        self.assertEqual([keys[2][field] for field in ("route", "save", "hook")], [None, None, None])
        self.assertEqual(report._blocking_differences(keys[0], keys[2]), [])
        self.assertEqual(report._blocking_differences(keys[1], keys[2]), ["save"])
        self.assertEqual(report._blocking_differences(keys[2], keys[1]), ["save"])
        data = report.compare_data([from_save, new_game, bare])
        self.assertEqual([(item["rank"], item["runner"]) for item in data["ranking"]], [(1, "alder"), (2, "spruce")])
        self.assertEqual([(item["runner"], item["fields"], item["reason"]) for item in data["not_ranked"]],
                         [("birch", ["route", "save", "hook"], "not ranked: route, save and hook differ")])
        self.assertTrue(data["lead"]["text"].startswith("alder leads spruce by 21.2 % in the mean of zones"),
                        data["lead"]["text"])
        self.assertEqual(data["excluded"], [])
        # Alone with the new game it is not ranked with it either, in whatever order the two are given.
        for pair in ((new_game, bare), (bare, new_game)):
            data = report.compare_data(list(pair))
            self.assertEqual(data["ranking"], [])
            self.assertEqual(data["lead"]["text"],
                             "no lead: the builds were not made under the same conditions (save differs)")
            self.assertEqual(sorted((item["runner"], tuple(item["fields"])) for item in data["not_ranked"]),
                             [("birch", ("save",)), ("spruce", ("save",))])
        # Two flights from a save of which one records no save are compared as before: no save value, no block.
        data = report.compare_data([from_save, bare])
        self.assertEqual(([item["runner"] for item in data["ranking"]], data["not_ranked"]), (["alder", "spruce"], []))
        # One build flown both ways with such a record as its third repeat: the record is a repeat of the flight
        # from a save, and the new game is left out with the fields named.
        first = self.add("20261106T100000Z-alder-a", "alder", (40.0, 24.6))
        odd = self.add("20261106T101000Z-alder-a", "alder", (44.0, 22.0), self.FILE)
        third = self.add("20261106T102000Z-alder-a", "alder", (42.0, 23.0), change=nothing_recorded)
        data = report.compare_data([first, odd, third])
        self.assertEqual(data["excluded"], [{"run": "20261106T101000Z-alder-a",
                                             "reason": "its conditions differ from the other repeats of its build: "
                                                       "route, save, hook"}])
        self.assertEqual(data["builds"][0]["fps_runs"], [40.0, 42.0])
        # The new game and the bare record alone are no repeats of each other either.
        data = report.compare_data([odd, third])
        self.assertEqual([item["reason"] for item in data["excluded"]],
                         ["its conditions differ from the other repeats of its build: save"])
        self.assertEqual(len(data["builds"][0]["fps_runs"]), 1)

    def test_two_flights_from_a_save_with_other_fingerprints_are_not_ranked_together(self):
        # The route blocks between two flights from a save as well: the same zones without the warm lap are
        # another flight. (No set of the golden data holds two recorded fingerprints that differ.)
        other = self.route.fingerprint(self.data, [1, 2], False)
        self.assertNotEqual(other, self.fingerprint())
        first = self.add("20261106T090000Z-alder-a", "alder", (40.0, 24.6))
        second = self.add("20261106T091000Z-birch-a", "birch", (36.0, 27.2),
                          change=lambda record: record["route"].update(fingerprint=other))
        self.assertEqual(report._blocking_differences(_key_of(first), _key_of(second)), ["route"])
        data = report.compare_data([first, second])
        self.assertEqual(data["ranking"], [])
        self.assertEqual(data["lead"]["text"],
                         "no lead: the builds were not made under the same conditions (route differs)")
        self.assertEqual([(item["runner"], item["fields"]) for item in data["not_ranked"]],
                         [("alder", ["route"]), ("birch", ["route"])])

    def test_two_new_games_are_ranked_together_only_with_the_same_flight_file(self):
        first = self.add("20261106T090000Z-alder-a", "alder", (40.0, 24.6), self.FILE)
        same = self.add("20261106T091000Z-birch-a", "birch", (36.0, 27.2), self.FILE)
        data = report.compare_data([first, same])
        self.assertEqual([(item["rank"], item["runner"]) for item in data["ranking"]], [(1, "alder"), (2, "birch")])
        self.assertEqual(data["lead"]["text"], "alder leads Birch by 11.1 % in the mean of zones; Birch's median "
                                               "frame time is 10.6 % longer: beyond the 3 % noise rule")
        self.assertEqual((data["not_ranked"], data["excluded"], data["lead"]["caveats"]), ([], [], []))
        same_values = dict(data["key"]["blocking"]["same"])
        self.assertEqual((same_values["save"], same_values["hook"]),
                         ("none (new game)", "virage 0.7.3 (sha256 %s)" % self.FILE[:12]))
        self.assertEqual(data["key"]["blocking"]["different"], [])
        # Another file, under the same version number or another: another group, by the hook and by the route.
        for name, options in (("b", {}), ("c", {"version": "0.8.0"})):
            other = self.add("20261106T09%s000Z-birch-a" % {"b": 2, "c": 3}[name], "birch", (36.0, 27.2),
                             self.OTHER_FILE, **options)
            data = report.compare_data([first, other])
            self.assertEqual(data["ranking"], [], name)
            self.assertEqual(data["lead"]["text"], "no lead: the builds were not made under the same conditions "
                                                   "(route and hook differ)")
            self.assertEqual([item["reason"] for item in data["not_ranked"]],
                             ["not ranked: the builds differ in route and hook, and no group of builds with equal "
                              "conditions is the largest"] * 2)
            self.assertIn(["save", "none (new game)"], data["key"]["blocking"]["same"])
        # The same file under another version number is another group as well: the value is compared whole.
        renamed = self.add("20261106T094000Z-birch-a", "birch", (36.0, 27.2), self.FILE, version="0.8.0")
        self.assertEqual([item["fields"] for item in report.compare_data([first, renamed])["not_ranked"]],
                         [["hook"], ["hook"]])
        # A practice new game is never ranked with a flown one.
        practice = self.add("20261106T095000Z-birch-a", "birch", (36.0, 27.2), practice=True)
        self.assertEqual([item["fields"] for item in report.compare_data([first, practice])["not_ranked"]],
                         [["route", "hook"], ["route", "hook"]])

    def test_an_older_rbench_keeps_them_apart_by_the_route(self):
        # Every released version reads the hook of such a record as "not recorded" (it knows two names) and its
        # save as "not recorded" (no hash), and a value nobody recorded never blocks. The fingerprint is read as
        # recorded by all of them, so the word of its own is what keeps the runs apart there. This proves the case
        # of two runs only: with a third build that records no fingerprint, a released version compares no route
        # at all and ranks the three together (docs/method.md, section 9, says so).
        from_save = self.key(self.record("20261106T090000Z-alder-a", "alder"))
        new_game = dict(self.key(self.record("20261106T090000Z-alder-a", "alder", self.FILE)), hook=None, save=None)
        other_file = dict(self.key(self.record("20261106T090000Z-alder-a", "alder", self.OTHER_FILE)),
                          hook=None, save=None)
        self.assertEqual(report._blocking_differences(from_save, new_game), ["route"])
        self.assertEqual(report._blocking_differences(new_game, other_file), ["route"])
        self.assertEqual(report._blocking_differences(new_game, dict(new_game)), [])

    def flown(self, run_id, zones, warm=False, digest=None, practice=False):
        """(run folder, its record without a recorded fingerprint): what the flight code was given stands in env,
        as route.plugin_env made it, and the way-point files lie in the folder."""
        run_dir, _info = build_run(self.root, run_id=run_id, warm=warm,
                                   zones=tuple((zone, "z%d" % zone, 3.0) for zone in zones))
        passes = self.route.plan_passes(self.data, list(zones), warm)
        new_game = bool(digest or practice)
        env = self.route.plugin_env(self.data, passes, run_dir, start="new_game" if new_game else "save")
        with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as handle:
            record = json.load(handle)
        if new_game:
            cs.new_game_record(record, digest, practice=practice)
            del record["route"]["fingerprint"]
        record["env"].update(env)
        return run_dir, record

    def test_a_fingerprint_computed_here_is_the_one_route_py_gives(self):
        self.assertEqual((report.ROUTE_FINGERPRINT_SCHEMA, report.ROUTE_FINGERPRINT_SCHEMA_NEW_GAME,
                          report.ROUTE_PRACTICE_FLIGHT_FILE, report.ROUTE_PLACEHOLDER),
                         (self.route.STARTS["save"].schema, self.route.STARTS["new_game"].schema,
                          self.route.PRACTICE_FLIGHT_FILE, self.route.RUN_PLACEHOLDER))
        self.assertEqual(report.ROUTE_FINGERPRINT_SCHEMA, "rbench-route-fingerprint-1")
        self.assertEqual(report.ROUTE_FINGERPRINT_SCHEMA_NEW_GAME, "rbench-route-fingerprint-new-game-1")
        for index, (zones, warm) in enumerate((((1, 5), False), ((1, 5), True), ((2,), False), ((5, 6), False))):
            with self.subTest(zones=zones, warm=warm):
                run_dir, record = self.flown("20261106T09%d000Z-alder-a" % index, zones, warm, self.FILE)
                self.assertNotIn("fingerprint", record["route"])
                # What staging adds to the environment is no part of the fingerprint.
                self.assertLessEqual({"BENCHMARK_BOOT_FALLBACK", "BENCHMARK_GAME_EXE", "VIRAGE_FLIGHT"},
                                     set(record["env"]))
                self.assertEqual(record["env"]["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"], "1800")
                found = report.route_fingerprint(record, run_dir)
                self.assertEqual(found, self.route.fingerprint(self.data, list(zones), warm, start="new_game",
                                                               flight_file=self.FILE))
                # Never the fingerprint of the same flight from a save, and another one for another file.
                self.assertNotEqual(found, self.route.fingerprint(self.data, list(zones), warm))
                other = json.loads(json.dumps(record))
                other["hook_pack"]["flight_file"]["sha256"] = self.OTHER_FILE
                self.assertEqual(report.route_fingerprint(other, run_dir),
                                 self.route.fingerprint(self.data, list(zones), warm, start="new_game",
                                                        flight_file=self.OTHER_FILE))
        # A practice run names the practice word where a flown run names its file.
        run_dir, record = self.flown("20261106T100000Z-alder-a", (1, 5), practice=True)
        self.assertEqual(report.route_fingerprint(record, run_dir),
                         self.route.fingerprint(self.data, [1, 5], False, start="new_game",
                                                flight_file=self.route.PRACTICE_FLIGHT_FILE))
        # Without the file's hash there is no fingerprint, and never the one of a flight from a save.
        run_dir, record = self.flown("20261106T101000Z-alder-a", (1, 5), digest=self.FILE)
        for value in (None, "", "practice", self.FILE[:40], self.FILE.upper(), 7):
            record["hook_pack"]["flight_file"]["sha256"] = value
            self.assertIsNone(report.route_fingerprint(record, run_dir), value)
        del record["hook_pack"]["flight_file"]
        self.assertIsNone(report.route_fingerprint(record, run_dir))
        # A recorded fingerprint is read as it is, for a new game as for every run.
        record["route"]["fingerprint"] = "f" * 64
        self.assertEqual(report.route_fingerprint(record, run_dir), "f" * 64)
        # A flight from a save is recomputed as before, also when its record names a flight file by mistake.
        run_dir, record = self.flown("20261106T102000Z-alder-a", (1, 5))
        before = report.route_fingerprint(record, run_dir)
        self.assertEqual(before, self.route.fingerprint(self.data, [1, 5], False))
        record["hook_pack"] = {"flight_file": {"version": "0.7.3", "sha256": self.FILE}}
        record["save"] = {"kind": "none"}
        self.assertEqual(report.route_fingerprint(record, run_dir), before)

    def test_the_failures_of_such_a_start_have_words(self):
        # The sentences that were there stay letter for letter: the reports of runs already made hold them.
        self.assertEqual({code: report.FAILURE_WORDS[code] for code in (
            "hook_inert", "hook_timeout", "startup_timeout", "scenario_error", "runner_exited", "runner_stalled",
            "foreign_process")}, {
            "hook_inert": "the script hook stayed inert in the runner",
            "hook_timeout": "the script hook did not come up in time",
            "startup_timeout": "the game did not reach the open world in time",
            "scenario_error": "the flight plugin reported an error",
            "runner_exited": "the runner ended before the flight was over",
            "runner_stalled": "the runner wrote nothing to its log for a minute",
            "foreign_process": "another runner or engine was started on the PC during the run"})
        new = {"flight_file_not_loaded": "VIrage's flight file was not loaded into the runner, or did not start there",
               "flight_file_refused": "VIrage's flight file stopped before the flight",
               "game_not_changed": "VIrage's flight file was loaded, but it did not change the game in time"}
        self.assertEqual({code: report.FAILURE_WORDS[code] for code in new}, new)
        # Every refusal of the preparation has one code, and with a flight file there are many of them.
        self.assertEqual(report.FAILURE_WORDS["prepare_failed"], "rbench could not prepare the run")
        self.assertEqual(len(report.FAILURE_WORDS), 11)
        from rbench import virage
        self.assertIn(virage.FLIGHT_FILE_REFUSED, new)
        for words in new.values():
            for untrue in ("hook", "plugin", "save", "accept"):
                self.assertNotIn(untrue, words)
        sentence = virage.START_RULES[cs.FLIGHT_FILE_VERSION]["refusals"][0][2]
        for code, words in new.items():
            with self.subTest(code=code):
                run_dir = self.run_folder(run_id="20261106T09%d000Z-alder-a" % len(os.listdir(self.root)),
                                          status="failed", failure={"code": code, "detail": sentence})
                self.edit_run(run_dir, lambda record: cs.new_game_record(record))
                text = report.write_report(run_dir)
                self.assertIn("- **The run failed: %s.** %s\n" % (words, sentence), text)
                self.assertNotIn("Details: " + sentence[:20], text, "it is said once")
                self.assertNotIn(code, text.split("## Checks")[0].replace("flag %s" % code, ""))

    def test_a_missing_profile_container_is_told_without_accept_presses(self):
        today = ("the game's settings profile container was not in the run's data folder, so the game may have shown "
                 "its first-run setup and the accept presses may have clicked through it; its profile options were "
                 "not those of the other runs (flag no_profile_container)")
        new_game = ("the game's settings profile container was not in the run's data folder, so its profile options "
                    "were not those of the other runs (flag no_profile_container)")
        self.assertEqual(report.FLAG_WORDS["no_profile_container"], today)
        self.assertEqual(report.flag_words("no_profile_container"), today)
        self.assertEqual(report.flag_words("no_profile_container", {"save": {"kind": "own"}}), today)
        self.assertEqual(report.flag_words("no_profile_container", {"save": {"start": "new_game"}}), new_game)
        # Every other flag reads the same for both starts, and a flag without words is still named.
        for flag in report.FLAG_WORDS:
            if flag != "no_profile_container":
                self.assertEqual(report.flag_words(flag, {"save": {"start": "new_game"}}), report.FLAG_WORDS[flag])
        self.assertEqual(report.flag_words("constructed_flag", {"save": {"start": "new_game"}}),
                         "flag constructed_flag")
        for start, words in ((None, today), ("new_game", new_game)):
            with self.subTest(start=start):
                run_dir = self.run_folder(run_id="20261106T09%d000Z-alder-a" % len(os.listdir(self.root)),
                                          flags=("no_profile_container",))
                if start:
                    self.edit_run(run_dir, lambda record: cs.new_game_record(record))
                text = report.write_report(run_dir)
                self.assertIn("Note: %s." % words, text)
                self.assertEqual(report.run_detail(run_dir)["flags"],
                                 [{"flag": "no_profile_container", "text": words}])
                # What flew the run: a run from a save reads as it always did.
                self.assertIn("| Hook and input | %s |\n" % (
                    "provider virage (VIrage's flight file 0.7.3), input none" if start
                    else "provider shvi, input keys"), text)


class MissingValues(Folders):
    """A condition that a run does not record never blocks by itself, and it is no bridge either: runs that record
    different values of a condition are never ranked together, whatever else is in the selection."""

    KEPT, CHANGED = (7, 7, 7), (7, 8, 8)            # the weather's marks of a flight
    TIE = ("not ranked: the builds differ in %s, and no group of builds with equal conditions is the largest; "
           "spruce fits more than one group, because not all of its conditions are known (%s)")

    def setUp(self):
        super().setUp()
        self.made = _fixture_helpers()
        self.flown = 0

    def add(self, build, fps, change=None, weather=KEPT, settings="pass", version=None):
        """A run folder, made after those before it. change edits its record; weather None and settings None: the
        run records nothing about them; version: another build of the same runner."""
        self.flown += 1
        run_id = "20261107T09%02d00Z-%s-a" % (self.flown, build)
        folder = os.path.join(self.root, run_id)
        os.makedirs(folder)
        record = self.made.run_record(run_id, build)
        if version:
            record["build"].update(key="rel-%s" % version, label=version)
        if change:
            change(record)
        checks = self.made.checks_record(run_id)
        for item in list(checks["checks"]):
            if item["id"] == "title.settings_file":
                item["status"] = settings
                if settings is None:
                    checks["checks"].remove(item)
        checks["verdict"] = "invalid" if settings == "fail" else "valid"
        self.made.write_json(os.path.join(folder, "run.json"), record)
        self.made.write_json(os.path.join(folder, "checks.json"), checks)
        zones, medians = self.made.plain(fps, 1000.0 / fps)
        self.made.write_json(os.path.join(folder, "results.json"),
                             self.made.results_record(run_id, zones, medians, None, 1000.0 / fps))
        if weather:
            with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
                for event, mark in zip((("phase", "flight"), ("checkpoint", "half"), ("finish", "flyover")), weather):
                    handle.write(json.dumps({"event": event[0], "name": event[1], "weather_hash": mark}) + "\n")
        return folder

    def placed(self, folders, **options):
        data = report.compare_data(folders, **options)
        return ([item["runner"] for item in data["ranking"]],
                {item["runner"]: (item["fields"], item["reason"]) for item in data["not_ranked"]}, data["lead"])

    def test_a_run_without_weather_does_not_bring_two_weathers_together(self):
        kept = self.add("alder", 40.0)
        changed = self.add("birch", 36.0, weather=self.CHANGED)
        old = self.add("spruce", 33.0, weather=None)
        for folders in itertools.permutations((kept, changed, old)):
            ranked, left, lead = self.placed(folders)
            self.assertEqual(ranked, [])
            self.assertEqual(left, dict.fromkeys(("alder", "birch", "spruce"),
                                                 (["weather"], self.TIE % ("weather", "weather"))))
            self.assertEqual((lead["winner"], lead["text"]),
                             (None, "no lead: the builds were not made under the same conditions (weather differs)"))
        # With one of the two the old run is ranked as ever, and the missing value is told beside the lead.
        for other, first in ((kept, "alder"), (changed, "birch")):
            ranked, left, lead = self.placed([old, other])
            self.assertEqual((ranked, left, lead["caveats"]),
                             ([first, "spruce"], {}, ["weather not recorded in 1 run"]))
            self.assertTrue(lead["text"].endswith("; caveat: weather not recorded in 1 run"), lead["text"])
        # A second build under the first weather makes that group the largest, with the old run in it.
        more = self.add("alder", 38.0, version="v1.1.0")
        for folders in ((kept, changed, old, more), (more, old, changed, kept)):
            ranked, left, lead = self.placed(folders)
            self.assertEqual((ranked, left), (["alder", "alder", "spruce"],
                                              {"birch": (["weather"], "not ranked: weather differs")}))
            self.assertEqual(lead["caveats"], ["weather not recorded in 1 run"])

    def test_the_same_for_the_other_conditions(self):
        def machine(**values):
            return lambda record: record["machine"].update(values)

        def hook(provider):
            return lambda record: record.update(provider=provider, hook_pack={"provider": provider})

        for field, other, missing in (
                ("hook", hook("vise"), hook(None)),
                ("save", lambda record: record["save"].update(sha256="5a7e00000002"),
                 lambda record: record["save"].update(sha256=None)),
                ("route", lambda record: record["route"].update(fingerprint="b1a2c3d4e5f60718"),
                 lambda record: record["route"].pop("fingerprint")),
                ("preset", lambda record: record.update(preset={"name": "b", "sha256": "prb"}),
                 lambda record: record.pop("preset")),
                ("profile container", lambda record: record.update(profile_container={"in_place": False}),
                 lambda record: record.pop("profile_container")),
                ("graphics driver", machine(driver="101.00"), machine(driver=None)),
                ("display", machine(display="1920x1080@60"), machine(display=None)),
                ("power", machine(on_battery=True), machine(on_battery=None, power_plan=None))):
            with self.subTest(field=field):
                plain, second = self.add("alder", 40.0), self.add("birch", 36.0, other)
                old = self.add("spruce", 33.0, missing)
                for folders in ([plain, second, old], [old, second, plain]):
                    ranked, left, _lead = self.placed(folders)
                    self.assertEqual(ranked, [])
                    self.assertEqual(left, dict.fromkeys(("alder", "birch", "spruce"),
                                                         ([field], self.TIE % (field, field))))
                more = self.add("alder", 38.0, other, version="v1.1.0")
                ranked, left, lead = self.placed([plain, second, old, more])
                self.assertEqual((ranked, left), (["alder", "birch", "spruce"],
                                                  {"alder": ([field], "not ranked: %s differs" % field)}))
                self.assertIn("%s not recorded in 1 run" % field, lead["caveats"])

    def test_a_tie_names_only_the_builds_that_fit_more_than_one_group(self):
        def machine(driver, display):
            return lambda record: record["machine"].update(driver=driver, display=display)

        # alder does not tell its driver, but its display keeps it apart from both others: it fits no second group.
        three = [self.add("alder", 40.0, machine(None, "1920x1080@60")),
                 self.add("birch", 36.0, machine("100.00", "3840x2160@60")),
                 self.add("spruce", 33.0, machine("101.00", "3840x2160@60"))]
        ranked, left, _lead = self.placed(three)
        self.assertEqual((ranked, left), ([], dict.fromkeys(("alder", "birch", "spruce"), (
            ["graphics driver", "display"], "not ranked: the builds differ in graphics driver and display, and no "
                                            "group of builds with equal conditions is the largest"))))
        # Of two builds of one runner the sentence says which one it means.
        ranked, left, _lead = self.placed([self.add("alder", 40.0),
                                           self.add("alder", 38.0, weather=None, version="v1.1.0"),
                                           self.add("birch", 36.0, weather=self.CHANGED)])
        self.assertEqual(ranked, [])
        self.assertTrue(left["birch"][1].endswith(
            "is the largest; alder v1.1.0 fits more than one group, because not all of its conditions are known "
            "(weather)"), left["birch"][1])

    def test_a_damaged_value_ends_in_an_answer(self):
        # NaN, which only a damaged file holds, is not equal to itself. A run that is its own rival would keep the
        # search for the largest group going for ever, so that is asked first.
        self.assertEqual(report._rivals([{"graphics driver": float("nan")}]), [0])
        damaged = self.add("alder", 40.0, lambda record: record["machine"].update(driver=float("nan")))
        old = self.add("birch", 36.0, lambda record: record["machine"].update(driver=None))
        plain = self.add("spruce", 33.0)
        self.assertEqual(self.placed([damaged, plain])[:2], ([], dict.fromkeys(("alder", "spruce"), (
            ["graphics driver"], "not ranked: the builds differ in graphics driver, and no group of builds with equal "
                                 "conditions is the largest"))))
        self.assertEqual(self.placed([damaged, old])[:2], (["alder", "birch"], {}))

    def test_settings_that_are_not_proven_do_not_bring_two_settings_together(self):
        # Settings that differ from the pins make a run invalid: they meet only when invalid runs are asked for.
        proven, other = self.add("alder", 40.0), self.add("birch", 36.0, settings="fail")
        for status in ("not_applicable", None):         # "not proven", and a run without that check
            old = self.add("spruce", 33.0, settings=status)
            for folders in itertools.permutations((proven, other, old)):
                ranked, left, _lead = self.placed(folders, include_invalid=True)
                self.assertEqual(ranked, [])
                self.assertEqual(left, dict.fromkeys(("alder", "birch", "spruce"), (
                    ["game settings in force"], self.TIE % ("game settings in force", "game settings in force"))))
                # The page's banner reads this: two proven values that differ do block.
                key = report.compare_data(folders, include_invalid=True)["key"]
                self.assertEqual([field for field, _values in key["blocking"]["different"]],
                                 ["game settings in force"])
                self.assertEqual(key["caveat"]["different"], [])
            ranked, left, _lead = self.placed([proven, old], include_invalid=True)
            self.assertEqual((ranked, left), (["alder", "spruce"], {}))

    def test_repeats_that_differ_are_not_kept_together(self):
        def kept(*folders):
            answers = []
            for order in itertools.permutations(folders):
                data = report.compare_data(order)
                answers.append(([run["id"] for run in sorted(data["runs"], key=lambda run: run["id"]) if run["used"]],
                                sorted((item["run"], item["reason"]) for item in data["excluded"])))
            self.assertTrue(all(answer == answers[0] for answer in answers), answers)
            return answers[0]

        reason = "its conditions differ from the other repeats of its build: weather"
        first, second = self.add("alder", 40.0), self.add("alder", 41.0, weather=self.CHANGED)
        old = self.add("alder", 42.0, weather=None)
        one, two, three = (os.path.basename(folder) for folder in (first, second, old))
        # Two of the three agree either way: the one flown first stays, as with two repeats that differ.
        self.assertEqual(kept(first, second), ([one], [(two, reason)]))
        self.assertEqual(kept(first, second, old), ([one, three], [(two, reason)]))
        third = self.add("alder", 43.0, weather=self.CHANGED)
        self.assertEqual(kept(first, second, old, third),
                         ([two, three, os.path.basename(third)], [(one, reason)]))
        # Of two that were flown in the same second the run id decides.
        same = [self.add("alder", 40.0, lambda record: record.update(created_utc="2026-11-07T10:00:00Z"), weather)
                for weather in (self.KEPT, self.CHANGED)]
        four, five = (os.path.basename(folder) for folder in same)
        self.assertEqual(kept(*same), ([four], [(five, reason)]))
        # What one repeat records stands for the build, also when it was flown after one that records nothing.
        self.assertEqual(kept(old, third), ([three, os.path.basename(third)], []))
        ranked, left, _lead = self.placed([old, third, self.add("birch", 36.0), self.add("spruce", 33.0)])
        self.assertEqual((ranked, left), (["birch", "spruce"],
                                          {"alder": (["weather"], "not ranked: weather differs")}))

    def test_a_new_game_and_a_run_that_records_no_save_are_told_as_different(self):
        # They are not ranked together, so the summary of the conditions must not call the save the same.
        new_game = self.add("alder", 40.0, lambda record: record.update(save={"start": "new_game"}))
        old = self.add("birch", 36.0, lambda record: record.update(save={}))
        data = report.compare_data([new_game, old])
        self.assertEqual(([], ["save"]), (data["ranking"], data["not_ranked"][0]["fields"]))
        self.assertEqual([item for item in data["key"]["blocking"]["different"] if item[0] == "save"],
                         [["save", ["none (new game)", "not recorded"]]])
        self.assertNotIn("save", [field for field, _value in data["key"]["blocking"]["same"]])


# ---- the rule once more, written plainly and slowly, for many made-up selections

RANKED_BY = report.BLOCKING_FIELDS + (report.SETTINGS_FIELD,)
NEW_GAME = "none (new game)"


def made_entry(name, runner, build, fps, created, key):
    """A run as a comparison holds it (report._run_entry), with the given key values and no files."""
    values = dict.fromkeys(report.KEY_FIELDS, "the same")
    values.update(key)
    return {"id": name, "runner": runner, "build": build, "build_label": build, "repeat": None, "verdict": "valid",
            "used": False, "fps_mean_of_zones": fps, "fps_pooled": fps, "frametime_p50_ms": 1000.0 / fps,
            "low_1pct_fps": fps * 0.8, "memory": None, "screenshots": [], "_display": runner, "_created": created,
            "zones": [{"zone": 1, "name": "z", "fps": fps, "p50_ms": 1000.0 / fps, "low_1pct_fps": fps * 0.8}],
            "_verdict": {"verdict": "valid", "reasons": [], "warnings": []}, "_key": values, "_capped": [],
            "_item": {"run": {}, "results": {}, "checks": {}, "dir": name}}


def compare_entries(entries):
    """compare_data of made_entry runs: everything behind the reading of the folders is report's own code."""
    held = {entry["id"]: entry for entry in entries}
    with mock.patch.object(report, "load_run", side_effect=lambda name: {"dir": name}), \
            mock.patch.object(report, "_run_entry", side_effect=lambda item: dict(held[item["dir"]])):
        return report.compare_data([entry["id"] for entry in entries])


def told(field, key):
    value = key[field]
    return None if value is None or field == report.SETTINGS_FIELD and value.startswith("not proven") else value


def unlike(first, second):
    """The fields that keep two runs apart, by the words of docs/method.md, section 9."""
    fields = []
    for field in RANKED_BY:
        one, two = told(field, first), told(field, second)
        if one is not None and two is not None and one != two \
                or field == "save" and (one == NEW_GAME) != (two == NEW_GAME):
            fields.append(field)
    return fields


def largest_sets(keys):
    """Every largest set of places whose keys may all be ranked together; the first has the earliest places."""
    apart = {pair for pair in itertools.combinations(range(len(keys)), 2) if unlike(keys[pair[0]], keys[pair[1]])}
    for size in range(len(keys), 0, -1):
        found = [places for places in itertools.combinations(range(len(keys)), size)
                 if not apart.intersection(itertools.combinations(places, 2))]
        if found:
            return found


def together(keys):
    """What a set of runs records between them."""
    return {field: next((value for value in (told(field, key) for key in keys) if value is not None), None)
            for field in RANKED_BY}


class LargestGroup(unittest.TestCase):
    def selection(self, rng, missing):
        """Made-up runs of a few builds that differ in a few fields; missing: how often a field is not recorded."""
        varied = rng.sample([field for field in RANKED_BY if field != "save"], 3) + rng.choice(([], ["save"]))
        entries = []
        minutes = rng.sample(range(10, 60), 28)
        for number in range(rng.randint(1, 7)):
            for _repeat in range(rng.choice((1, 1, 2, 4))):
                key = {field: None if rng.random() < missing else rng.choice(
                    ("x", "x", "y", "z") if field != "save" else ("x", "y", NEW_GAME)) for field in varied}
                if key.get(report.SETTINGS_FIELD, "") is None and rng.random() < 0.5:
                    key[report.SETTINGS_FIELD] = "not proven: for some reason"
                count = len(entries)
                entries.append(made_entry("run-%02d" % count, "runner%d" % (number // 2), "b%d" % number,
                                          rng.randrange(3000, 6000) / 100.0 + count / 1000.0,
                                          "2026-11-07T09:%d:00Z" % minutes[count], key))
        rng.shuffle(entries)
        return entries

    def expected(self, entries):
        """(ranked builds, {build: fields it is left out for}, {run: fields it is left out for}, kept runs)."""
        builds, left_runs, kept = {}, {}, []
        for entry in sorted(entries, key=lambda entry: entry["_created"]):
            builds.setdefault(entry["build"], []).append(entry)
        for name, repeats in builds.items():
            stay = [repeats[place] for place in largest_sets([entry["_key"] for entry in repeats])[0]]
            builds[name] = together([entry["_key"] for entry in stay])
            kept += stay
            left_runs.update({entry["id"]: unlike(builds[name], entry["_key"])
                              for entry in repeats if entry not in stay})
        names = list(builds)
        sets = largest_sets([builds[name] for name in names])
        if len(sets) > 1:
            fields = {field for one in names for two in names for field in unlike(builds[one], builds[two])}
            return [], dict.fromkeys(names, [field for field in RANKED_BY if field in fields]), left_runs, kept
        ranked = [names[place] for place in sets[0]]
        group = together([builds[name] for name in ranked])
        return ranked, {name: unlike(group, builds[name]) for name in names if name not in ranked}, left_runs, kept

    def test_made_up_selections_are_ranked_by_the_rule(self):
        rng = random.Random(20261228)
        seen = {"ranked": 0, "tie": 0, "left out": 0, "repeat left out": 0}
        for number in range(600):
            entries = self.selection(rng, rng.choice((0.0, 0.1, 0.3, 0.6, 0.85)))
            ranked, left, left_runs, kept = self.expected(entries)
            answers = []
            for _order in range(3):
                data = compare_entries(entries)
                note = "selection %d: %s" % (number, [(entry["id"], entry["build"], {
                    field: value for field, value in entry["_key"].items() if value != "the same"})
                    for entry in entries])
                group = {item["build"] for item in data["ranking"]}
                self.assertEqual(sorted(group), sorted(ranked), note)
                self.assertEqual({item["build"]: item["fields"] for item in data["not_ranked"]}, left, note)
                self.assertEqual({item["run"]: item["reason"] for item in data["excluded"]},
                                 {run: "its conditions differ from the other repeats of its build: %s"
                                       % ", ".join(fields) for run, fields in left_runs.items()}, note)
                # The point of it all: no two recorded values of any condition among the runs that are ranked.
                members = [entry["_key"] for entry in kept if entry["build"] in group]
                for field in RANKED_BY:
                    self.assertLessEqual(len({told(field, key) for key in members} - {None}), 1, note)
                answers.append((data["ranking"], data["lead"], data["zone_leads"],
                                sorted(data["not_ranked"], key=lambda item: item["build"]),
                                sorted(data["excluded"], key=lambda item: item["run"])))
                rng.shuffle(entries)
            self.assertEqual(answers[1:], answers[:-1], note)
            seen["ranked"] += len(ranked) > 1
            seen["tie"] += not ranked
            seen["left out"] += bool(ranked and left)
            seen["repeat left out"] += bool(left_runs)
        self.assertGreater(min(seen.values()), 60, seen)

    def test_with_every_condition_recorded_the_answer_is_the_one_of_before(self):
        """The rule as it is without missing values: builds with the same values are a group, and the largest is
        ranked when it is the only largest one. Its order and its words stay."""
        rng = random.Random(20261229)
        ties = 0
        for number in range(300):
            entries = self.selection(rng, 0.0)
            data = compare_entries(entries)
            repeats, builds = {}, {}
            for entry in sorted(entries, key=lambda entry: entry["_created"]):
                same = repeats.setdefault(entry["build"], {})
                same.setdefault(tuple(entry["_key"][field] for field in RANKED_BY), []).append(entry["id"])
            for entry in entries:                       # in the order of the selection
                builds[entry["build"]] = max(repeats[entry["build"]], key=lambda values: len(
                    repeats[entry["build"]][values]))
            groups = {}
            for build, values in builds.items():
                groups.setdefault(values, []).append(build)
            by_size = sorted(groups.items(), key=lambda item: -len(item[1]))
            wanted = []
            if len(by_size) > 1 and len(by_size[0][1]) == len(by_size[1][1]):
                ties += 1
                fields = [field for place, field in enumerate(RANKED_BY) if len({key[place] for key in groups}) > 1]
                wanted = [(build, fields, "not ranked: the builds differ in %s, and no group of builds with equal "
                                          "conditions is the largest" % report._and(fields)) for build in builds]
                self.assertEqual(data["ranking"], [])
            else:
                self.assertEqual(sorted(item["build"] for item in data["ranking"]), sorted(by_size[0][1]), number)
                for values, members in by_size[1:]:
                    fields = [field for field, one, two in zip(RANKED_BY, values, by_size[0][0]) if one != two]
                    wanted += [(build, fields, "not ranked: %s differ%s" % (
                        report._and(fields), "s" if len(fields) == 1 and fields != ["zones"] else ""))
                               for build in members]
            self.assertEqual([(item["build"], item["fields"], item["reason"]) for item in data["not_ranked"]], wanted,
                             number)
            self.assertEqual({run["id"] for run in data["runs"] if run["used"]},
                             {run for build, values in builds.items() for run in repeats[build][values]}, number)
        self.assertGreater(ties, 40)

    def test_many_builds(self):
        # 200 builds with 40 different sets of conditions, and a selection in which each run records one condition
        # only: 3 ^ 17 groups are equally large there, so an answer that tried them all would never come.
        rng = random.Random(4)
        for missing in (0.2, 0.7, 0.9):
            kinds = [{field: None if rng.random() < missing else rng.choice("xyz") for field in RANKED_BY}
                     for _kind in range(40)]
            entries = [made_entry("run-%03d" % number, "runner%d" % number, "b", 40.0 + number / 100.0,
                                  "2026-11-07T09:00:%03dZ" % number, rng.choice(kinds)) for number in range(200)]
            data = compare_entries(entries)
            self.assertEqual(len(data["ranking"]) + len(data["not_ranked"]), 200)
            group = {item["runner"] for item in data["ranking"]}
            members = [entry["_key"] for entry in entries if entry["runner"] in group]
            for first, second in itertools.combinations(members, 2):
                self.assertEqual(unlike(first, second), [])
        nothing = dict.fromkeys(RANKED_BY)
        entries = [made_entry("run-%s-%s" % (place, value), "runner-%s-%s" % (place, value), "b", 40.0 + place, "",
                              dict(nothing, **{field: value}))
                   for place, field in enumerate(RANKED_BY) for value in "xyz"]
        data = compare_entries(entries)
        self.assertEqual((data["ranking"], len(data["not_ranked"])), ([], 51))
        self.assertTrue(data["not_ranked"][0]["reason"].endswith(
            "; 51 builds fit more than one group, because not all of their conditions are known (%s)"
            % report._and(RANKED_BY)), data["not_ranked"][0]["reason"])


# ---- golden data: what this code makes of the runs that exist (tests/fixtures/compare/golden)
#
# A run that was made keeps its place: its key values decide which runs it is ranked with, so a change to rbench
# must give every existing record the values it gets today. The golden files hold them. keys.json has each key
# field with its value for every run of the fixture sets and for the record shapes built below; for each set of
# runs there is the Compare page's data (compare_data) and the command line's text (compare), without and with
# the invalid runs.
#
# WRITING THE FILES AGAIN IS ONLY RIGHT WHEN A CHANGE OF EXISTING RANKINGS IS WANTED AND APPROVED. A golden test
# that fails says that runs people already have would be ranked or worded differently. Report that; do not write
# the files again to make the test pass. After the approval,
#
#     python -I tests/test_report.py --write-compare-golden
#
# writes them again and runs no test. The commit then shows, line by line, what changed for existing runs.

GOLDEN = os.path.join(FIXTURES, "golden")
GOLDEN_FLAG = "--write-compare-golden"
GOLDEN_NOTE = "README.txt"                  # says what the folder holds; written by hand, never by the flag
COMMITTED_SETS = ("repeats", "spread", "single")
OLD_RUN = os.path.join(REPO, "tests", "fixtures", "runs", "rbench-run-1-birch")


def _fixture_helpers():
    """make_fixtures.py of the committed sets: the records built here are made with its helpers."""
    sys.path.insert(0, FIXTURES)
    try:
        import make_fixtures
    finally:
        sys.path.remove(FIXTURES)
    return make_fixtures


def _key_of(folder):
    """A run folder's key, asked for as the comparison and the run page ask for it."""
    item = report.load_run(folder)
    return report.comparability_key(item["run"], item["results"], item["checks"], item["dir"])


def _json_text(value):
    return json.dumps(value, indent=1, sort_keys=True) + "\n"


def _edit_json(path, change):
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    change(data)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
        handle.write("\n")


def write_mixed_set(root):
    """Writes the set "mixed" below root and returns its run folders in order. The committed sets hold one shape of
    record (provider shvi, a save hash, a recorded fingerprint, a hook pack with a version, every run complete).
    This set has the shapes they lack:

      alder 1   as the committed sets; its frames went through Streamline and the weather held
      alder 2   a repeat that flew another save: left out of its build
      birch 1   every caveat field differs from alder's: no warm lap, no Streamline, hook and plugin known by their
                hashes only, the runner's rights inherited, a later rbench; the weather held
      birch 2   a repeat without a save hash and without a route fingerprint: a value nobody recorded never blocks
      birch 3   a repeat that failed (the hook did not come up in time), flown without the profile container
      spruce 1  provider vise: not ranked with the two shvi builds
      spruce 2  a repeat that failed (the hook stayed inert)
    """
    made = _fixture_helpers()
    folders = []

    def add(run_id, build, figures, *changes, streamline=None, weather=False):
        folder = os.path.join(root, "mixed", run_id)
        os.makedirs(folder)
        record = made.run_record(run_id, build)
        for change in changes:
            change(record)
        made.write_json(os.path.join(folder, "run.json"), record)
        checks = made.checks_record(run_id)
        if streamline:
            checks["checks"].append({"id": "conditions.streamline", "scope": "run", "status": streamline,
                                     "expected": "", "observed": "", "evidence": "synthetic"})
            if streamline == "warn":
                checks["verdict"] = "valid_with_warnings"
        made.write_json(os.path.join(folder, "checks.json"), checks)
        if figures:
            zones, medians = made.plain(*figures)
            results = made.results_record(run_id, zones, medians, None, figures[1])
        else:
            # A run that ended before its first flight, as the analysis leaves it (cut to what report reads).
            results = {"schema": "rbench-results-1", "run": run_id, "frame_source": made.FRAME_SOURCE, "zones": [],
                       "overall": {"fps_mean": None, "frametime_p50_ms": None, "low_1pct_fps": None, "zones": []},
                       "fps_mean_of_zones": None,
                       "capture_health": {"ok": False, "problems": ["PresentMon wrote no capture file"],
                                          "warnings": []}}
        made.write_json(os.path.join(folder, "results.json"), results)
        if weather:
            with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
                for event, name in (("phase", "flight"), ("checkpoint", "half"), ("finish", "flyover")):
                    handle.write(json.dumps({"event": event, "name": name, "weather_hash": 7}) + "\n")
        folders.append(folder)

    def other_save(record):
        record["save"]["sha256"] = "5a7e00000002"

    def caveats(record):
        # version None: the hook pack's own record could not be read, so only the two files' hashes are known.
        record["hook_pack"].update(version=None, hook_sha256="d1d1d1d1", plugin_sha256="e1e1e1e1")
        record["route"]["warm_lap"] = False
        record["runner"].update(rights_setting="inherit", integrity="high")
        record["tool_version"] = "0.4.0"

    def unrecorded(record):
        record["save"].update(sha256=None, snapshot=None)
        del record["route"]["fingerprint"]

    def no_container(record):
        record["profile_container"] = {"in_place": False}
        record["flags"].append("no_profile_container")

    def vise(record):
        record.update(provider="vise", input="script")
        record["hook_pack"].update(provider="vise", hook_sha256="d2d2d2d2")
        record["machine"]["gpu_vendor_verified"] = True

    def failed(code, detail):
        return lambda record: record.update(status="failed", failure={"code": code, "detail": detail})

    add("20261105T090000Z-alder-a", "alder", (40.0, 24.6), streamline="pass", weather=True)
    add("20261105T091000Z-alder-a", "alder", (40.4, 24.7), other_save, streamline="pass")
    add("20261105T092000Z-birch-a", "birch", (36.0, 27.2), caveats, streamline="warn", weather=True)
    add("20261105T093000Z-birch-a", "birch", (36.4, 27.6), caveats, unrecorded, streamline="warn")
    add("20261105T094000Z-birch-a", "birch", None, caveats, no_container,
        failed("hook_timeout", "the hook was not ready 120 s after the start; its log: empty or missing"))
    add("20261105T095000Z-spruce-a", "spruce", (33.0, 30.0), vise, streamline="pass")
    add("20261105T100000Z-spruce-a", "spruce", None, vise, failed("hook_inert", "VISE loaded no plugin"))
    return folders


def shape_keys(scratch):
    """{name: key} of the record shapes that stand in no set. The folders some of them need are made below scratch."""
    made = _fixture_helpers()
    keys = {"tests/fixtures/runs/rbench-run-1-birch": _key_of(OLD_RUN)}

    # A run of the first record format has no recorded fingerprint: its route key is computed from its env and, when
    # a pass flew way-points, from the bytes of that file. The committed old run flies straight lines only.
    for name, with_file in (("with a way-point file", True), ("whose way-point file is gone", False)):
        folder = os.path.join(scratch, "old-run-%s" % ("with" if with_file else "without"))
        shutil.copytree(OLD_RUN, folder)
        _edit_json(os.path.join(folder, "run.json"), lambda record: record["env"].update(
            BENCHMARK_P2_FLIGHT_PATH=record["env"]["BENCHMARK_RUN_DIR"] + "\\p2-path.csv"))
        if with_file:
            with open(os.path.join(folder, "p2-path.csv"), "wb") as handle:
                handle.write(b"t,x,y,z\r\n0.0,-765.245,-810.482,15.82\r\n60.0,-710.06,-515.601,15.82\r\n")
        keys["shape: an old run %s" % name] = _key_of(folder)

    # The record most tests of this file use (rbench-run-1, hook, plugin and save only in the vendor block).
    run_dir, _info = build_run(scratch)
    analyse.analyse_run(run_dir)
    write_checks(run_dir)
    keys["shape: a run as the tests of this file build it"] = _key_of(run_dir)

    fake = made.run_record("20261105T110000Z-alder-a", "alder")
    fake.update(flags=["fake"], hook_pack={"version": None, "provider": "shvi", "fake": True})
    fake["save"].update(sha256=None, snapshot=None)
    keys["shape: a fake run"] = report.comparability_key(
        fake, made.results_record(fake["id"], *made.plain(40.0, 24.6)), made.checks_record(fake["id"]))

    timed = made.run_record("20261105T120000Z-alder-timed", "alder")
    del timed["profile_container"]              # a timed run prepares no data folder
    timed.update(mode="timed", provider=None, input=None, hook_pack={}, save={}, job=None,
                 preset={"name": "as-played", "sha256": None, "content_sha256": None},
                 route={"name": "timed", "sha256": None, "fingerprint": "7a7a7a7a7a7a7a7a", "zones": [1],
                        "warm_lap": False, "scene": "Beach", "seconds": 60},
                 timed={"scene": "Beach", "seconds": 60,
                        "game_log": {"frame_generation": {"state": "on", "factor": 2, "line": "synthetic"}}})
    timed["runner"].update(rights_setting=None, integrity=None)
    keys["shape: a timed run"] = report.comparability_key(timed, {"frame_source": made.FRAME_SOURCE}, None)

    keys["shape: a record that only names a provider rbench does not know"] = report.comparability_key(
        {"provider": "other"}, {})
    keys["shape: an empty record"] = report.comparability_key({}, {})
    return keys


def golden_now(scratch, fixtures=FIXTURES):
    """{file name: text}: the golden files as this code makes them now. The committed sets are read from fixtures;
    the folders built here are made below scratch (an empty folder), and nothing is written anywhere else."""
    os.makedirs(scratch, exist_ok=True)
    sets = {}
    for name in COMMITTED_SETS:
        folder = os.path.join(fixtures, name)
        sets[name] = [os.path.join(folder, item) for item in sorted(os.listdir(folder))]
    sets["mixed"] = write_mixed_set(scratch)
    keys = {"%s/%s" % (name, os.path.basename(folder)): _key_of(folder)
            for name, folders in sets.items() for folder in folders}
    keys.update(shape_keys(scratch))
    files = {"keys.json": _json_text(keys)}
    for name, folders in sets.items():
        for mark, invalid in (("", False), (".include-invalid", True)):
            files["%s%s.json" % (name, mark)] = _json_text(report.compare_data(folders, include_invalid=invalid))
            files["%s%s.md" % (name, mark)] = report.compare(folders, include_invalid=invalid)
    return files


def stored_golden(name, folder=GOLDEN):
    with open(os.path.join(folder, name), "rb") as handle:
        return handle.read().replace(b"\r\n", b"\n").decode("utf-8")


def golden_difference(name, stored, now, most=80):
    """What differs between a golden file and what this code makes, as lines for the failure text. keys.json names
    the run and the field, because a line diff of it does not say whose value moved; the others are line diffs."""
    lines = []
    if name == "keys.json":
        old, new = json.loads(stored), json.loads(now)
        for run in sorted(set(old) | set(new)):
            if run not in old or run not in new:
                lines.append("%s: only in %s" % (run, "the golden file" if run in old else "what this code makes"))
                continue
            lines += ["%s: %s: %r became %r" % (run, field, old[run].get(field), new[run].get(field))
                      for field in sorted(set(old[run]) | set(new[run])) if old[run].get(field) != new[run].get(field)]
    if not lines:
        lines = list(difflib.unified_diff(stored.splitlines(), now.splitlines(), "golden/%s" % name,
                                          "what this code makes", n=2, lineterm=""))
    return "\n".join(lines[:most]) + ("\n... and %d more lines" % (len(lines) - most) if len(lines) > most else "")


def write_golden(target=GOLDEN):
    """The flag --write-compare-golden: writes the golden files again and prints what it did. No test calls it.
    Only right when a change of existing rankings is wanted and approved (see the comment above GOLDEN)."""
    scratch = tempfile.mkdtemp(prefix="rbench-golden-")
    try:
        files = golden_now(scratch)
    finally:
        shutil.rmtree(scratch, True)
    os.makedirs(target, exist_ok=True)
    for name, text in sorted(files.items()):
        path = os.path.join(target, name)
        same = os.path.isfile(path) and stored_golden(name, target) == text
        if not same:
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        print("%-34s %s" % (name, "as it was" if same else "WRITTEN"))
    for name in sorted(set(os.listdir(target)) - set(files) - {GOLDEN_NOTE}):
        print("%-34s no longer made: remove it" % name)
    return 0


class GoldenComparisons(unittest.TestCase):
    """Existing runs keep their key values, their place in a comparison and its words: the files of
    tests/fixtures/compare/golden. The comment above GOLDEN says when they may be written again."""

    @classmethod
    def setUpClass(cls):
        scratch = tempfile.mkdtemp(prefix="rbench-golden-")
        cls.addClassCleanup(shutil.rmtree, scratch, True)
        cls.now = golden_now(scratch)

    def test_existing_runs_keep_their_keys_and_their_comparisons(self):
        self.assertEqual(sorted(name for name in os.listdir(GOLDEN) if name != GOLDEN_NOTE), sorted(self.now))
        for name, text in sorted(self.now.items()):
            with self.subTest(file=name):
                stored = stored_golden(name)
                if stored != text:
                    self.fail("%s: existing runs would not be ranked or worded as they are today. Write the golden "
                              "files again only when that change is wanted and approved (the comment above GOLDEN)."
                              "\n%s" % (name, golden_difference(name, stored, text)))

    def test_the_golden_runs_cover_the_shapes_of_record_that_exist(self):
        keys = json.loads(stored_golden("keys.json"))
        for name, key in keys.items():
            self.assertEqual(sorted(key), sorted(report.KEY_FIELDS), name)       # every field, null when not recorded

        def values(field):
            return {key[field] for key in keys.values()}

        self.assertLessEqual({"shvi", "vise", "none (timed run)", None}, values("hook"))
        for field in ("save", "route"):                             # with and without a hash, a fingerprint
            self.assertIn(None, values(field), field)
            self.assertGreater(len(values(field) - {None}), 1, field)
        for field in report.CAVEAT_FIELDS:
            self.assertGreater(len(values(field) - {None}), 1, field)
        self.assertLessEqual({"hook pack 1", "hook d1d1d1d1", "hook 0123456789ab", "fake"}, values("hook build"))
        mixed = json.loads(stored_golden("mixed.json"))
        self.assertEqual([item["runner"] for item in mixed["ranking"]], ["alder", "birch"])
        self.assertEqual([item["reason"] for item in mixed["not_ranked"]], ["not ranked: hook differs"])
        for field in report.CAVEAT_FIELDS:                          # each one named beside the lead
            self.assertTrue([text for text in mixed["lead"]["caveats"] if text.startswith(field + " differs (")],
                            field)
        for field in ("save", "route"):                             # a value nobody recorded never blocks
            self.assertIn("%s not recorded in 1 run" % field, mixed["lead"]["caveats"])
        reasons = {item["run"]: item["reason"] for item in mixed["excluded"]}
        self.assertEqual(reasons["20261105T091000Z-alder-a"],
                         "its conditions differ from the other repeats of its build: save")
        self.assertEqual([run for run, reason in sorted(reasons.items()) if "the run failed: " in reason],
                         ["20261105T094000Z-birch-a", "20261105T100000Z-spruce-a"])

    def test_one_changed_value_in_one_run_is_noticed(self):
        # The proof that the golden test can fail: the same runs in another folder give the same files, and one
        # other save hash in one run changes that run's key and its set's comparison, and nothing else.
        scratch = tempfile.mkdtemp(prefix="rbench-golden-")
        self.addCleanup(shutil.rmtree, scratch, True)
        copies = os.path.join(scratch, "the same runs")
        for name in COMMITTED_SETS:
            shutil.copytree(os.path.join(FIXTURES, name), os.path.join(copies, name))
        self.assertEqual(golden_now(os.path.join(scratch, "first"), copies), self.now)
        _edit_json(os.path.join(copies, "spread", "20261103T094000Z-birch-a", "run.json"),
                   lambda record: record["save"].update(sha256="5a7e00000002"))
        changed = golden_now(os.path.join(scratch, "second"), copies)
        self.assertEqual(sorted(name for name in changed if changed[name] != self.now[name]),
                         ["keys.json", "spread.include-invalid.json", "spread.include-invalid.md", "spread.json",
                          "spread.md"])
        self.assertIn("its conditions differ from the other repeats of its build: save", changed["spread.md"])


if __name__ == "__main__":
    if GOLDEN_FLAG in sys.argv[1:]:
        sys.exit(write_golden())
    unittest.main()
