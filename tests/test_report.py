# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hashlib
import json
import shutil
import tempfile
import unittest

from rbench import analyse, display, report
from test_analyse import DEFAULT_ZONES, GOOD_RECORD, add_kelvaroq_files, build_run, display_sample, window_of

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
    def test_valid_run_read_cold(self):
        run_dir = self.run_folder()
        text = report.write_report(run_dir)
        with open(os.path.join(run_dir, "report.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), text)
        self.assertTrue(text.isascii())
        self.assertTrue(text.startswith("# Benchmark run 20261215T061500Z-vodka-a\n\nVerdict: **VALID**\n"))
        self.assertIn("Every check passed and the frame capture is healthy.", text)
        # What was run: runner and version, preset, route and zones, date.
        self.assertIn("| Runner | vodka v0.7.4 (source commit 18b1fcf) |", text)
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
        self.assertIn("from process 4242 (vodka.exe), on 1 swap chain(s)", text)
        self.assertIn("1 check(s): 1 passed, 0 warning(s), 0 failed, 0 could not be decided.", text)
        self.assertNotIn("Passes without figures", text)
        self.assertNotIn("Kelvaroq", text.split("## Frame capture")[1])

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
        self.assertIn("- 2 check(s) failed", text)
        self.assertIn("- **The game rendered at another size than the preset asks for.** Run again.\n"
                      "  - Details: expected 2560x1440; found 1920x1080; evidence `DLSS: feature made "
                      "render=1920x1080 output=3840x2160` [conditions.render_size]", text)
        self.assertIn("- **The measured lap was not clean (hitch).** (zone 1 island-road) Run again.\n"
                      "  - Details: expected no hitch line; found 2 lines; evidence `hitch: 412 ms | second line` "
                      "[clean.hitch]", text)
        self.assertIn("3 check(s): 1 passed, 0 warning(s), 2 failed, 0 could not be decided.", text)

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
        self.assertIn("- the run failed: the game did not reach the open world in time (no event after 300 s)", text)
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
        text = report.write_report(self.run_folder(capture_options={"dropped": lambda stamp: start <= stamp <= end}))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("100 % of the presents were flagged as not displayed", text)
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
        old = self.run_folder(run_id="20261215T070000Z-vodka-a", lid=None)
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

    def edit_run(self, run_dir, change):
        path = os.path.join(run_dir, "run.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        change(data)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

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
        for name, content in (("run.json", {"runner": "vodka", "passes": 5, "route": [], "flags": "x", "machine": 3,
                                            "preset": {"name": "..\\..\\secret"}, "failure": "boom", "status": 7}),
                              ("results.json", {"zones": [{"zone": 1}, "x", {"diagnostics": 4}], "overall": [], "passes": [3],
                                                "capture_health": {"ok": True, "problems": "x"}, "kelvaroq_own": {"zones": [1]},
                                                "cross_check": {"zones": [{}]}}),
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


class KelvaroqReport(Folders):
    def kelvaroq_run(self, **options):
        run_dir, info = build_run(self.root, run_id="20261215T070000Z-kelvaroq-a", runner="kelvaroq", pid=None)
        add_kelvaroq_files(run_dir, info, **options)
        analyse.analyse_run(run_dir)
        write_checks(run_dir)
        return run_dir

    def test_our_figures_beside_kelvaroqs_own(self):
        text = report.write_report(self.kelvaroq_run())
        self.assertIn("Verdict: **VALID**", text)
        section = text.split("## Our figures beside the launcher runner's own")[1]
        self.assertIn("(the launcher runner 0.3.0, its result status: complete)", section)
        self.assertIn("| 1 island-road | 40.00 | 40.00 | 0.00 % | 25.00 | 25.00 | 0.00 % | 40.00 | 40.00 | 0.00 % | 121 | 121 |", section)
        self.assertIn("| All zones (pooled) | 30.04 | 30.04 | 0.00 % |", section)
        self.assertIn("Mean of the zones' FPS: ours 30.00, the launcher runner's 30.00 (0.00 %).", section)
        self.assertIn("give the launcher runner's own figures exactly (34 values compared, largest deviation 0)", section)
        self.assertIn("| 1 island-road | 122 | 122 | 122 | 0 / 0 | -0.300 | 0.000 / 0.000 | 0.000 % | yes |", section)
        self.assertIn("The outside capture and the engine's own count agree", section)

    def test_disagreement_is_said_loudly(self):
        text = report.write_report(self.kelvaroq_run(drop_engine_rows=5, results=False))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: the outside capture and the launcher runner's own frame count do not agree", text)
        self.assertIn("| 1 island-road | 122 | 117 | 117 | 5 / 0 |", text)
        self.assertIn("**The outside capture and the engine's own count do NOT agree**", text)

    def test_different_arithmetic_is_said_loudly(self):
        def tweak(own):
            own["zones"][1]["low_1pct_fps"] = 19.5
        text = report.write_report(self.kelvaroq_run(tweak=tweak))
        self.assertIn("- Warning: our statistics do not reproduce the launcher runner's own figures from its own frame file", text)
        self.assertIn("**Our statistics applied to the launcher runner's own frame file do NOT give the launcher runner's figures**", text)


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
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", runner="vodka", step_ticks=(250_000, 500_000))
        options = {"run_id": "20261215T063000Z-kovak-a", "runner": "kovak", "step_ticks": (225_000, 495_000)}
        options.update(second_options)
        return first, self.run_folder(**options)

    def test_two_valid_runs_under_the_same_conditions(self):
        text = report.compare(self.pair())
        self.assertTrue(text.startswith("# Comparison of 2 runs\n"))
        self.assertTrue(text.isascii())
        # The lead is on the mean of zones (32.32 against 30.00) and needs the median frame time as well.
        self.assertIn("Lead: Kovak leads vodka by 7.7 % in the mean of zones; vodka's median frame time is 11.1 % "
                      "longer: beyond the 3 % noise rule.", text)
        self.assertIn("- Warning: one valid run each: the repeat spread is not known.", text)
        # Zone 1: 44.44 against 40.00 is a lead; zone 2: 20.20 against 20.00 is not.
        self.assertIn("- Zone 1 island-road: Kovak, +11.1 % over vodka.", text)
        self.assertIn("- Zone 2 downtown: no lead: Kovak and vodka are 1.0 % apart, within the noise.", text)
        self.assertIn("at least 3 % above the runner-up's", text)
        self.assertIn("| 1 | Kovak v0.7.4 (exe 11111111) | 32.32 | 1 of 1 | not known (one run) | leader | 22.50 |", text)
        self.assertIn("| 2 | vodka v0.7.4 (exe 11111111) | 30.00 | 1 of 1 | not known (one run) | -7.2 % | 25.00 |", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | Kovak, +11.1 % over vodka |", text)
        self.assertIn("- The same in every run (blocking): zones: 1, 2; preset: zz-test", text)
        for heading in ("## Result", "## Ranking", "## Zones", "## Can these builds be compared?", "## Runs",
                        "## Validity of each run"):
            self.assertIn(heading + "\n", text)
        self.assertIn("- **vodka** (20261215T061500Z-vodka-a): VALID", text)
        self.assertLess(text.index("## Runs"), text.index("## Validity of each run"))

    def test_a_run_of_an_earlier_preset_file_ranks_against_a_new_one(self):
        # Review contracts-2: the key compares what the preset sets. A run of rbench 0.1.0 recorded preset a's file
        # as it was then (only its notes differ from today's); it ranks against a run of today's file.
        from rbench import presets
        current = presets.load_preset("a")
        earlier = next(digest for digest, (name, _content) in presets.PREVIOUS_FILES.items()
                       if name == "a" and digest.startswith("6fafc9e66dc2"))
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", runner="vodka", step_ticks=(250_000, 500_000),
                                preset="a", preset_sha=earlier)

        def today(run_id, content):
            run_dir = self.run_folder(run_id=run_id, runner="kovak", step_ticks=(225_000, 495_000), preset="a",
                                      preset_sha=current["sha256"])
            path = os.path.join(run_dir, "run.json")
            with open(path, "r", encoding="utf-8") as handle:
                record = json.load(handle)
            record["preset"]["content_sha256"] = content
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
            return run_dir

        text = report.compare([first, today("20261215T063000Z-kovak-a", current["content_sha256"])])
        self.assertIn("Lead: Kovak leads vodka by", text)
        self.assertIn("preset: a (content sha256 %s)" % current["content_sha256"][:12], text)
        self.assertNotIn("differs in preset", text)
        self.assertIn("Note: the preset file's notes or title have changed since this run, not what it sets",
                      report.write_report(first))
        other = report.compare([first, today("20261215T064500Z-kovak-a", "ee" * 32)])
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
                self.assertIn("Lead: Kovak leads vodka by", text, field)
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

    def test_the_pc_the_hook_and_kelvaroq_extras_are_conditions(self):
        # Review findings F3, F5, F6, F9: each blocking field makes the builds unequal, so no lead is named; the
        # Kelvaroq extras that design 7.3.8 makes caveats are named beside the lead instead.
        cases = (
            ("power", "run.json", lambda run: run["machine"].update(on_battery=True, power_plan="Balanced")),
            ("power", "run.json", lambda run: run["machine"].update(power_plan="Balanced")),
            ("display", "run.json", lambda run: run["machine"].update(display="1920x1080@60")),
            ("lid", "run.json", lambda run: run.update(display_state={"start": display_sample("closed_external"),
                                                                      "end": display_sample("closed_external")})),
            ("hook", "run.json", lambda run: run.update(provider="vise", input="script")),
            ("drawn over the picture", "run.json", lambda run: run["flags"].append("kelvaroq_panel_shown")),
            ("title temporal AA", "checks.json",
             lambda checks: checks.update(title_settings={"temporal_aa": {"value": "1"}})),
            ("warm state", "run.json", lambda run: run["flags"].append("kelvaroq_after_earlier_game")),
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
                self.assertIn("; caveat: game settings in force not proven in Kovak", text, field)
            else:
                self.assertIn("; caveat: %s differs (none; one or more earlier game(s) of the launcher runner's job)" % field,
                              text, field)

    def test_runs_with_the_lid_open_and_closed_are_not_equals(self):
        first, second = self.pair()
        closed = {"start": display_sample("closed_external"), "end": display_sample("closed_external")}
        self.edit(second, "run.json", lambda run: run.update(display_state=closed))
        text = report.compare([first, second])
        self.assertIn("lid: open; closed", text)
        self.assertIn("- **kovak** (20261215T063000Z-kovak-a): VALID, WITH WARNINGS", text)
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
        self.assertIn("Lead: Kovak leads vodka by 7.7 %", text)

    def test_a_damaged_lid_does_not_stop_the_comparison(self):
        first, second = self.pair()
        self.edit(second, "run.json", lambda run: run["display_state"]["start"].update(lid=["closed"]))
        text = report.compare([first, second])
        self.assertTrue(text.startswith("# Comparison of 2 runs\n"), text[:300])
        self.assertNotIn("could not be made", text)
        # The damaged start reads as not recorded; the end still says open, so the builds stay equals.
        self.assertIn("Lead: Kovak leads vodka by 7.7 %", text)

    def test_the_largest_group_of_equal_runs_is_ranked(self):
        first, second = self.pair()
        third = self.run_folder(run_id="20261215T064500Z-yotikz-a", runner="yotikz", step_ticks=(200_000, 400_000))
        self.edit(third, "run.json", lambda run: run["machine"].update(on_battery=True))
        data = report.compare_data([first, second, third])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["kovak", "vodka"])
        self.assertEqual(data["not_ranked"], [{"runner": "yotikz", "build": "exe-111111111111",
                                               "label": "yotikz v0.7.4 (exe 11111111)", "fields": ["power"],
                                               "reason": "not ranked: power differs"}])
        text = report.compare([first, second, third])
        self.assertIn("- yotikz v0.7.4 (exe 11111111): not ranked: power differs.", text)
        self.assertIn("- Zone 1 island-road: Kovak, +11.1 % over vodka.", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | 50.00 | Kovak, +11.1 % over vodka |", text)
        self.assertIn("| - | yotikz v0.7.4 (exe 11111111) | 37.50 | 1 of 1 | not known (one run) | not ranked |", text)
        # One build against one: no group is the larger, so nobody is ranked.
        text = report.compare([first, third])
        self.assertIn("Lead: no lead: the builds were not made under the same conditions (power differs).", text)

    def test_a_zone_held_by_the_frame_rate_limit_gets_no_lead(self):
        # Review finding F11: where the title's 60 fps limit shaped a pass, its frame rate says little about the runner.
        first, second = self.pair()
        self.edit(first, "checks.json", lambda checks: checks["checks"].append(
            {"id": "cap.frame_interval_share", "scope": "pass:1", "status": "warn"}))
        text = report.compare([first, second])
        self.assertIn("- Zone 1 island-road: no lead: the title's 60 fps limit shaped this zone in vodka.", text)
        self.assertIn("Lead: no lead: the title's 60 fps limit shaped part of the flight in vodka "
                      "(check cap.frame_interval_share).", text)
        self.assertNotIn("leads", text.split("## Ranking")[0])

    def test_a_game_kelvaroq_failed_itself_is_invalid(self):
        # Review finding F4.
        verdict = report.validity({"status": "incomplete", "passes": [{"pass": 1, "measured": True}]},
                                  {"zones": [{"pass": 1}], "capture_health": {"ok": True},
                                   "kelvaroq_own": {"status": "failed", "failure": {"kind": "freeze"}}},
                                  {"verdict": "valid", "checks": []})
        self.assertEqual(verdict["verdict"], "invalid")
        self.assertIn("the launcher runner itself did not accept the game it played (its status failed", verdict["reasons"][0])

    def test_differences_are_stated_with_their_values(self):
        runs = self.pair(driver="30.0.10.0009")
        text = report.compare(runs)
        self.assertIn("graphics driver: 30.0.10.0001; 30.0.10.0009", text)
        data = report.compare_data(runs)
        self.assertIn(["graphics driver", ["30.0.10.0001", "30.0.10.0009"]], data["key"]["blocking"]["different"])

    def test_unchecked_runs_are_not_ranked(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", checks=None)
        second = self.run_folder(run_id="20261215T063000Z-kovak-a", runner="kovak", step_ticks=(225_000, 495_000))
        text = report.compare([first, second])
        self.assertIn("| 20261215T061500Z-vodka-a | vodka | vodka v0.7.4 (exe 11111111) | 1 | NOT CHECKED | no |", text)
        self.assertIn("- Left out, run 20261215T061500Z-vodka-a: not checked: checks.json is absent.", text)
        self.assertIn("Lead: no lead: only one build has figures, so there is nothing to rank it against.", text)

    def test_invalid_run_is_left_out_of_the_ranking_and_named(self):
        first, second = self.pair()
        bad = self.run_folder(run_id="20261215T064500Z-yotikz-a", runner="yotikz", step_ticks=(200_000, 400_000),
                              checks=[dict(PASSING, status="fail", observed="1920x1080")], driver="another driver")
        data = report.compare_data([first, second, bad])
        self.assertEqual(data["excluded"], [{"run": "20261215T064500Z-yotikz-a",
                                             "reason": "invalid: conditions.output_size failed"}])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["kovak", "vodka"])
        self.assertFalse(data["runs"][2]["used"])
        text = report.compare([first, second, bad])
        self.assertIn("- Left out, run 20261215T064500Z-yotikz-a: invalid: conditions.output_size failed.", text)
        self.assertIn("- Zone 1 island-road: Kovak, +11.1 % over vodka.", text)
        # The invalid run's driver is not part of the key of the runs that are used.
        self.assertNotIn("another driver", text.split("## Runs")[0])
        self.assertIn("- **yotikz** (20261215T064500Z-yotikz-a): INVALID\n  - 1 check(s) failed", text)

    def test_incomplete_run_gets_zone_leads_but_no_overall_lead(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", zones=DEFAULT_ZONES + ((3, "coast", 3.0),),
                                step_ticks=(250_000, 500_000, 250_000))
        second = self.run_folder(run_id="20261215T063000Z-kovak-a", runner="kovak", zones=DEFAULT_ZONES + ((3, "coast", 3.0),),
                                 step_ticks=(225_000, 495_000, 250_000), unfinished_pass=3, status="incomplete",
                                 failure={"code": "runner_exited", "detail": "exit code 3"})
        data = report.compare_data([first, second])
        self.assertEqual([run["verdict"] for run in data["runs"]], ["valid", "valid_with_warnings"])
        # The flown zone set is a blocking field: two of three zones are not the same work as three.
        self.assertEqual(data["ranking"], [])
        self.assertEqual({item["runner"]: item["fields"] for item in data["not_ranked"]},
                         {"vodka": ["zones"], "kovak": ["zones"]})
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
        first = self.run_folder(run_id="20261215T061500Z-vodka-a")
        second = self.run_folder(run_id="20261215T071500Z-vodka-a", step_ticks=(225_000, 495_000))
        data = report.compare_data([first, second])
        self.assertEqual(len(data["ranking"]), 1)
        self.assertEqual(data["builds"][0]["n_used"], 2)
        self.assertEqual([run["repeat"] for run in data["runs"]], [1, 2])
        self.assertAlmostEqual(data["builds"][0]["fps"], (30.0 + 32.32323) / 2, places=3)
        text = report.compare([first, second])
        self.assertIn("|  | vodka #1 | vodka #2 |", text)
        self.assertIn("| 20261215T071500Z-vodka-a | vodka #2 | vodka v0.7.4 (exe 11111111) | 2 | VALID | yes |", text)
        self.assertIn("- Warning: repeats of vodka spread 7.5 %.", text)
        self.assertIn("Lead: no lead: only one build has figures", text)

    def test_present_modes_that_differ_are_pointed_out(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a")
        second = self.run_folder(run_id="20261215T063000Z-yotikz-a", runner="yotikz", capture_options={"mode": "Composed: Flip"})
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
                      "graphics card, game settings in force, hook build, plugin build, runner rights", text)

    def test_the_games_own_settings_side_by_side(self):
        first, second = self.pair()
        pins = {"gamma": "15", "grass_lod": "1"}
        entries = {
            first: ({"start": {"values": 8, "off_series_x": {}}, "in_force": pins, "xml_file": None},
                    {"in_place": True, "versions": ["v8"], "sha256": "a" * 64}, "pass"),
            second: ({"start": {"values": 90, "off_series_x": {}}, "in_force": {"gamma": "15", "grass_lod": None},
                      "xml_file": "kelvaroq\\data\\settings.xml",
                      "file": {"console": "Xbox Series S", "unpinned_off": {}, "unkeyed_off": {"graphics/fsrQuality": "0"},
                               "pinned_off": {"grass_lod": "0.8"}}},
                     {"in_place": True, "versions": ["v8"], "sha256": "b" * 64}, "unknown"),
        }
        for run_dir, (title, container, applied) in entries.items():
            path = os.path.join(run_dir, "checks.json")
            with open(path, encoding="utf-8") as handle:
                checks = json.load(handle)
            checks["title_settings"] = title
            checks["checks"].append({"id": "title.file_applied", "scope": "run", "status": applied, "expected": "",
                                     "observed": "", "evidence": ""})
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
        self.assertIn("kelvaroq\\data\\settings.xml (Xbox Series S; unpinnable off Series X: graphics/fsrQuality)", text)
        self.assertIn("| Applied by the title? | - | unknown |", text)
        self.assertIn("Such a run is ranked with the caveat 'game settings in force not proven'.", text)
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
                         [(1, "vodka", "rel-v1.0.0-0a0a0a0a"), (2, "kovak", "rel-v2.0.0-0b0b0b0b")])
        vodka, kovak = data["builds"]
        self.assertEqual((vodka["n_runs"], vodka["n_valid"], vodka["n_used"]), (3, 2, 2))
        self.assertAlmostEqual(vodka["fps"], 40.3)              # median of 40.0 and 40.6; the invalid 46.0 is out
        self.assertEqual(vodka["fps_runs"], [40.0, 40.6])
        self.assertAlmostEqual(vodka["p50_ms"], 24.7)
        self.assertAlmostEqual(kovak["fps"], 36.2)
        self.assertAlmostEqual(kovak["p50_ms"], 27.4)
        self.assertAlmostEqual(vodka["spread_pct"], 1.49, places=2)
        self.assertAlmostEqual(kovak["spread_pct"], 1.1, places=2)
        self.assertEqual(vodka["label"], "vodka v1.0.0 (release, exe 0a0a0a0a)")
        self.assertEqual([zone["fps"] for zone in vodka["zones"]], [42.3, 38.3])
        self.assertEqual(data["lead"]["text"], "vodka leads Kovak by 11.3 % in the mean of zones; Kovak's median "
                                               "frame time is 10.9 % longer: beyond the 3 % noise rule")
        self.assertEqual((data["lead"]["winner"], data["lead"]["margin_pct"], data["lead"]["p50_longer_pct"],
                          data["lead"]["noise_mean_pct"], data["lead"]["noise_median_pct"]),
                         ("vodka", 11.3, 10.9, 3.0, 3.0))
        self.assertEqual(data["lead"]["warnings"], [])
        self.assertEqual([item["text"] for item in data["zone_leads"]],
                         ["vodka, +10.7 % over Kovak", "vodka, +12.0 % over Kovak"])
        self.assertEqual(data["ranking"][1]["delta_pct"], -10.2)
        self.assertEqual(data["excluded"], [{"run": "20261102T092000Z-vodka-a",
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
        self.assertEqual(data["lead"]["text"], "no lead: repeats of vodka spread 5.0 %")
        self.assertIsNone(data["lead"]["winner"])
        self.assertEqual(data["lead"]["noise_mean_pct"], 5.0)
        self.assertEqual(data["lead"]["margin_pct"], 3.9)       # above the 3 % rule, inside the spread
        self.assertEqual(data["lead"]["warnings"], ["repeats of vodka spread 5.0 %"])
        self.assertEqual(len(data["ranking"]), 2)                # still ranked by figure, only no lead is called

    def test_one_valid_run_per_build_gives_the_design_example(self):
        data = report.compare_data(fixture_runs("single"))
        lead = data["lead"]
        self.assertEqual(lead["text"], "vodka leads Kovak by 24.4 % in the mean of zones; Kovak's median frame time "
                                       "is 25.3 % longer: beyond the 3 % noise rule")
        self.assertEqual((lead["winner"], lead["margin_pct"], lead["p50_longer_pct"]), ("vodka", 24.4, 25.3))
        self.assertEqual(lead["warnings"], ["one valid run each: the repeat spread is not known"])
        self.assertEqual(data["zone_leads"][0], {"zone": 1, "winner": "vodka", "text": "vodka, +29.0 % over Kovak"})
        self.assertEqual([(item["runner"], item["fps"], item["delta_pct"]) for item in data["ranking"]],
                         [("vodka", 39.231, 0.0), ("kovak", 31.527, -19.6)])
        self.assertEqual([(round(build["fps"], 2), round(build["p50_ms"], 2)) for build in data["builds"][:2]],
                         [(39.23, 25.38), (31.53, 31.79)])       # the figures of the design's example, rounded
        kovak = data["builds"][1]
        self.assertEqual((kovak["n_valid"], kovak["n_runs"], kovak["fps_runs"], kovak["spread_pct"]),
                         (1, 3, [31.527], None))
        self.assertEqual([item["run"] for item in data["excluded"]],
                         ["20261104T091000Z-kovak-a", "20261104T092000Z-kovak-a", "20261104T094000Z-yotikz-a"])
        self.assertEqual(data["excluded"][2]["reason"], "invalid: clean.pipelines failed in passes 1 and 2")
        self.assertEqual(data["not_ranked"][0]["reason"], "not ranked: none of its runs is usable (see excluded)")
        self.assertIn(["runner build", ["v1.0.0 (release, exe 0a0a0a0a)", "v2.0.0 (release, exe 0b0b0b0b)"]],
                      data["key"]["information"])
        self.assertIn(["route", "virage-reference (fingerprint a1b2c3d4e5f6)"], data["key"]["blocking"]["same"])
        self.assertEqual([item["build"] for item in data["pooled"]], ["rel-v1.0.0-0a0a0a0a", "rel-v2.0.0-0b0b0b0b"])

    def test_markdown_prints_the_same_lead(self):
        for name in ("repeats", "spread", "single", "kelvaroq"):
            runs = fixture_runs(name)[:3]
            data = report.compare_data(runs)
            text = report.compare(runs)
            self.assertIn("Lead: %s.\n" % data["lead"]["text"], text, name)
            for item in data["zone_leads"]:
                self.assertIn(item["text"], text, name)

    def test_kelvaroq_on_equal_terms_is_ranked_with_its_caveat(self):
        data = report.compare_data(fixture_runs("kelvaroq")[:3])
        self.assertEqual([item["runner"] for item in data["ranking"]], ["vodka", "kovak", "kelvaroq"])
        self.assertEqual(data["not_ranked"], [])
        self.assertIn("the launcher runner uses its own hook, plugin and warm-up", data["lead"]["caveats"])
        self.assertIn("own hook, plugin and warm-up", data["lead"]["text"])
        self.assertIn("game settings in force not proven in Kelvaroq", data["lead"]["caveats"])
        different = dict(data["key"]["caveat"]["different"])
        self.assertEqual(different["hook build"], ["hook pack 1", "kelvaroq 0.3.9"])
        self.assertEqual(different["warm state"], ["warm lap", "an earlier game of the launcher runner's job"])
        self.assertEqual(data["key"]["blocking"]["different"], [])
        self.assertEqual(data["builds"][2]["label"], "Kelvaroq 0.3.9")

    def test_kelvaroq_with_its_own_save_or_preset_a_is_not_ranked(self):
        runs = fixture_runs("kelvaroq")
        for other, field in ((runs[3], "save"), (runs[4], "preset")):
            data = report.compare_data(runs[:2] + [other])
            self.assertEqual([item["runner"] for item in data["ranking"]], ["vodka", "kovak"], field)
            self.assertEqual(data["not_ranked"], [{
                "runner": "kelvaroq", "build": "kelvaroq-0.3.9", "label": "Kelvaroq 0.3.9",
                "fields": [field], "reason": "not ranked: %s differs; use the parity job with the launcher runner" % field}])
            self.assertNotIn("Kelvaroq", data["lead"]["text"], field)
            self.assertEqual([item[0] for item in data["key"]["blocking"]["different"]], [field])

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
        self.assertIn({"run": "20261102T091000Z-vodka-a",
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

    def test_only_the_kelvaroq_parity_set_flies_kelvaroqs_bundled_save(self):
        # Review KF-7: a library run flies the player's own save; only the runs of a Kelvaroq parity job (the set
        # compare/kelvaroq) fly the snapshot of Kelvaroq's bundled save.
        for name in ("repeats", "spread", "single", "kelvaroq"):
            kinds = set()
            for folder in fixture_runs(name):
                with open(os.path.join(folder, "run.json"), "r", encoding="utf-8") as handle:
                    record = json.load(handle)
                if record["runner"]["name"] != "kelvaroq":
                    kinds.add(record["save"]["kind"])
            self.assertEqual(kinds, {"kelvaroq-bundled"} if name == "kelvaroq" else {"own"}, name)


class Rank(unittest.TestCase):
    """rank() on per-build aggregates as other callers give them."""

    def build(self, runner, fps, p50, spread=None, p50_spread=None, used=2, key=None):
        return {"runner": runner, "build": key or runner + "-1", "fps": fps, "p50_ms": p50, "spread_pct": spread,
                "p50_spread_pct": p50_spread, "n_used": used, "zones": []}

    def test_the_rule_with_and_without_spread(self):
        result = report.rank([self.build("kovak", 36.0, 27.5), self.build("vodka", 40.0, 25.0)])
        self.assertEqual([item["runner"] for item in result["ranking"]], ["vodka", "kovak"])
        self.assertEqual(result["lead"]["winner"], "vodka")
        result = report.rank([self.build("kovak", 36.0, 27.5, 0.5), self.build("vodka", 40.0, 25.0, 12.0)])
        self.assertEqual(result["lead"]["text"], "no lead: repeats of vodka spread 12.0 %")
        result = report.rank([self.build("kovak", 36.0, 27.5, None, 15.0), self.build("vodka", 40.0, 25.0)])
        self.assertEqual(result["lead"]["text"], "no lead: repeats of Kovak spread 15.0 % in the median frame time")
        result = report.rank([self.build("kovak", 39.0, 27.5), self.build("vodka", 40.0, 25.0)])
        self.assertEqual(result["lead"]["text"], "no lead: vodka and Kovak are 2.6 % apart in the mean of zones, "
                                                 "within the noise")
        result = report.rank([self.build("kovak", 36.0, 25.2), self.build("vodka", 40.0, 25.0)])
        self.assertIn("but Kovak's median frame time is only 0.8 % longer, within the noise", result["lead"]["text"])
        result = report.rank([self.build("kovak", 36.0, 27.5, 4.0, 4.0), self.build("vodka", 40.0, 25.0, 1.0, 1.0)])
        self.assertTrue(result["lead"]["text"].endswith("beyond the noise of the repeats (4.0 % in the mean, 4.0 % "
                                                        "in the median)"), result["lead"]["text"])
        self.assertEqual(result["lead"]["warnings"], ["repeats of Kovak spread 4.0 %"])

    def test_two_builds_of_one_runner_are_named_by_build(self):
        result = report.rank([self.build("vodka", 36.0, 27.5, key="rel-a"), self.build("vodka", 40.0, 25.0, key="rel-b")])
        self.assertEqual(result["lead"]["text"].split(" leads ")[0], "vodka rel-b")
        self.assertEqual(result["lead"]["winner_build"], "rel-b")

    def test_one_or_no_build(self):
        self.assertEqual(report.rank([self.build("vodka", 40.0, 25.0)])["lead"]["text"],
                         "no lead: only one build has figures, so there is nothing to rank it against")
        self.assertEqual(report.rank([])["lead"]["text"], "no lead: no build has figures")
        self.assertEqual(report.rank([self.build("vodka", None, 25.0)])["ranking"], [])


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
        first, record, data = self.old_run("20261215T061500Z-vodka-a", (1, 5))
        other_root = os.path.join(self.root, "elsewhere")
        os.makedirs(other_root)
        second, _, _ = self.old_run("20261215T071500Z-vodka-a", (1, 5), other_root)
        third, _, _ = self.old_run("20261215T081500Z-vodka-a", (1, 2))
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
        run_dir, record, data = self.old_run("20261215T061500Z-vodka-a", (1, 5))
        self.assertEqual(report.route_fingerprint(record, run_dir), route.fingerprint(data, [1, 5], False))

    def test_a_warm_lap_is_part_of_the_route_key(self):
        from rbench import route
        cold, cold_record, data = self.old_run("20261215T061500Z-vodka-a", (1, 5))
        warm, warm_record, _ = self.old_run("20261215T071500Z-vodka-a", (1, 5), warm=True)
        key = report.route_fingerprint(warm_record, warm)
        self.assertEqual(key, route.fingerprint(data, [1, 5], True))
        self.assertNotEqual(key, report.route_fingerprint(cold_record, cold))

    def test_old_runs_load_with_the_new_fields_not_recorded(self):
        first, _, _ = self.old_run("20261215T061500Z-vodka-a", (1, 2))
        analyse.analyse_run(first)
        write_checks(first)
        second = os.path.join(REPO, "tests", "fixtures", "runs", "rbench-run-1-kovak")
        data = report.compare_data([first, second])
        self.assertEqual([run["verdict"] for run in data["runs"]], ["valid", "valid"])
        self.assertIn("route", [field for field, _ in data["key"]["blocking"]["same"]])
        for field in ("runner rights", "save kind", "graphics vendor verified"):
            self.assertIn(field, data["key"]["unknown"], field)
        summary = report.run_summary(second)
        self.assertEqual((summary["schema"], summary["runner"], summary["build"], summary["verdict"]),
                         ("rbench-run-1", "kovak", "exe-0b0b0b0b0b0b", "valid"))


class RunSummary(Folders):
    def test_one_history_row(self):
        run_dir = self.run_folder(checks=[PASSING, dict(PASSING, id="clean.hitches", status="warn")])
        row = report.run_summary(run_dir)
        self.assertEqual(row["id"], "20261215T061500Z-vodka-a")
        self.assertEqual((row["date"], row["runner"], row["runner_name"], row["preset"], row["zones"]),
                         ("2026-12-15", "vodka", "vodka", "zz-test", [1, 2]))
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
        plain = self.run_folder(run_id="20261215T063000Z-vodka-a")
        self.assertNotIn("Capture backend", report._report_text(report.load_run(plain)))

    def test_damaged_folders_give_a_row(self):
        row = report.run_summary(os.path.join(self.root, "no-such-run"))
        self.assertEqual((row["id"], row["verdict"], row["fps_mean_of_zones"]), ("no-such-run", "invalid", None))
        run_dir = self.run_folder(checks=[dict(PASSING, status="fail")])
        with open(os.path.join(run_dir, "run.json"), "w", encoding="utf-8") as handle:
            handle.write("[1, 2")
        row = report.run_summary(run_dir)
        self.assertEqual((row["verdict"], row["fails"]), ("invalid", ["conditions.output_size"]))


class RunHistory(Folders):
    """list_runs, find_run, run_detail and set_label: the run history and the run page (design 7.3.9)."""

    def three_runs(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", created="2026-12-15T06:15:00Z")
        second = self.run_folder(run_id="20261215T071500Z-kovak-a", runner="kovak", created="2026-12-15T07:15:00Z",
                                 checks=[dict(PASSING, status="fail")])
        third = self.run_folder(run_id="20261216T061500Z-vodka-b", preset="zz-other", created="2026-12-16T06:15:00Z")
        os.makedirs(os.path.join(self.root, "not-a-run"))
        return first, second, third

    def test_the_history_newest_first_and_filtered(self):
        first, second, third = self.three_runs()
        ids = lambda rows: [row["id"] for row in rows]
        self.assertEqual(ids(report.list_runs(self.root)), [os.path.basename(third), os.path.basename(second),
                                                            os.path.basename(first)])
        self.assertEqual(ids(report.list_runs(self.root, runner="kovak")), [os.path.basename(second)])
        self.assertEqual(ids(report.list_runs(self.root, verdict="invalid")), [os.path.basename(second)])
        self.assertEqual(ids(report.list_runs(self.root, preset="zz-other")), [os.path.basename(third)])
        self.assertEqual(ids(report.list_runs(self.root, limit=1)), [os.path.basename(third)])
        report.set_label(first, "Before the driver update")
        self.assertEqual(ids(report.list_runs(self.root, q="DRIVER")), [os.path.basename(first)])
        self.assertEqual(ids(report.list_runs(self.root, q="kovak-a")), [os.path.basename(second)])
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


if __name__ == "__main__":
    unittest.main()
