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
        self.assertIn("| Graphics card | Test GPU 4090, driver 32.0.16.2147 |", text)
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
        self.assertIn("- Warning: 1 check(s) gave a warning", text)
        self.assertIn("- Frame-rate cap: share, pass 2 (zone 2 downtown): expected at most 5 %, found 7.5 % [cap.share]", text)
        self.assertIn("Could not be decided (the log has no line that could tell):", text)
        self.assertIn("- Rendering conditions: dlss model, whole run: expected K, found (nothing) [conditions.dlss_model]", text)

    def test_failed_checks_make_the_run_invalid(self):
        checks = [PASSING,
                  {"id": "conditions.render_size", "scope": "run", "status": "fail", "expected": "2560x1440",
                   "observed": "1920x1080", "evidence": "DLSS: feature made render=1920x1080 output=3840x2160"},
                  {"id": "clean.hitch", "scope": "pass:1", "status": "fail", "expected": "no hitch line", "observed": "2 lines",
                   "evidence": "hitch: 412 ms | second line"}]
        text = report.write_report(self.run_folder(checks=checks))
        self.assertIn("Verdict: **INVALID**", text)
        self.assertIn("- 2 check(s) failed", text)
        self.assertIn("- Rendering conditions: render size, whole run: expected 2560x1440, found 1920x1080. "
                      "Evidence: `DLSS: feature made render=1920x1080 output=3840x2160` [conditions.render_size]", text)
        self.assertIn("- Clean flight: hitch, pass 1 (zone 1 island-road): expected no hitch line, found 2 lines.", text)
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
        section = text.split("## Our figures beside Kelvaroq's own")[1]
        self.assertIn("(Kelvaroq 0.3.1-test.42, its result status: complete)", section)
        self.assertIn("| 1 island-road | 40.00 | 40.00 | 0.00 % | 25.00 | 25.00 | 0.00 % | 40.00 | 40.00 | 0.00 % | 121 | 121 |", section)
        self.assertIn("| All zones (pooled) | 30.04 | 30.04 | 0.00 % |", section)
        self.assertIn("Mean of the zones' FPS: ours 30.00, Kelvaroq's 30.00 (0.00 %).", section)
        self.assertIn("give Kelvaroq's own figures exactly (34 values compared, largest deviation 0)", section)
        self.assertIn("| 1 island-road | 122 | 122 | 122 | 0 / 0 | -0.300 | 0.000 / 0.000 | 0.000 % | yes |", section)
        self.assertIn("The outside capture and the engine's own count agree", section)

    def test_disagreement_is_said_loudly(self):
        text = report.write_report(self.kelvaroq_run(drop_engine_rows=5, results=False))
        self.assertIn("Verdict: **VALID, WITH WARNINGS**", text)
        self.assertIn("- Warning: the outside capture and Kelvaroq's own frame count do not agree", text)
        self.assertIn("| 1 island-road | 122 | 117 | 117 | 5 / 0 |", text)
        self.assertIn("**The outside capture and the engine's own count do NOT agree**", text)

    def test_different_arithmetic_is_said_loudly(self):
        def tweak(own):
            own["zones"][1]["low_1pct_fps"] = 19.5
        text = report.write_report(self.kelvaroq_run(tweak=tweak))
        self.assertIn("- Warning: our statistics do not reproduce Kelvaroq's own figures from its own frame file", text)
        self.assertIn("**Our statistics applied to Kelvaroq's own frame file do NOT give Kelvaroq's figures**", text)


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
        # Review finding F1: zone 5 of the two identical cold Kelvaroq runs on this PC (results.json of both),
        # with the medians the other way round. One 3.35 s freeze moved the mean by 9 %, the median by 0.2 %.
        winner, text = report.lead({"runA": 30.320, "runB": 27.823}, {"runA": 32.7160, "runB": 32.7751})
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
    def pair(self, **second_options):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", runner="vodka", step_ticks=(250_000, 500_000))
        options = {"run_id": "20261215T063000Z-kovak-a", "runner": "kovak", "step_ticks": (225_000, 495_000)}
        options.update(second_options)
        return first, self.run_folder(**options)

    def test_two_valid_runs_under_the_same_conditions(self):
        text = report.compare(self.pair())
        self.assertTrue(text.startswith("# Comparison of 2 runs\n"))
        self.assertTrue(text.isascii())
        self.assertIn("| Verdict | VALID | VALID |", text)
        # Zone 1: 44.44 against 40.00 is a lead; zone 2: 20.20 against 20.00 is not.
        self.assertIn("- Zone 1 island-road: fastest is kovak, +11.1 % over vodka.", text)
        self.assertIn("- Zone 2 downtown: no lead: kovak and vodka are 1.0 % apart, within the noise.", text)
        self.assertIn("- All zones (pooled): fastest is kovak, +7.7 % over vodka.", text)
        self.assertIn("a lead of less than 3 % is therefore not called", text)
        self.assertIn("Yes: route, zones, preset, save, hook, graphics card, graphics driver, display, power, lid, "
                      "drawn over the picture, tool version, frame source are the same in all runs.", text)
        # One table per figure group, zones as rows and runners as columns, then the overall line.
        for heading in ("## Frame rate", "## Lows", "## Frame-time percentiles", "## Stutter", "## Validity of each run"):
            self.assertIn(heading + "\n", text)
        self.assertIn("| Zone | vodka | kovak | Lead |", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | kovak, +11.1 % over vodka |", text)
        self.assertIn("| **All zones (pooled)** | 30.04 | 32.36 | kovak, +7.7 % over vodka |", text)
        self.assertIn("| **Mean of the zones** | 30.00 | 32.32 | - |", text)
        self.assertIn("| 1 island-road | 40.00 / 40.00 | 44.44 / 44.44 |", text)
        self.assertIn("| 2 downtown | 50.00 / 50.00 / 50.00 / 50.00 | 49.50 / 49.50 / 49.50 / 49.50 |", text)
        self.assertIn("| **All zones (pooled)** | 0 / 50.0 | 0 / 49.5 |", text)
        self.assertIn("- **vodka** (20261215T061500Z-vodka-a): VALID", text)
        self.assertLess(text.index("## Stutter"), text.index("## Validity of each run"))

    def test_every_field_of_the_key_is_compared(self):
        cases = (("preset", {"preset": "yy-other"}), ("preset", {"preset_sha": "cd" * 32}),
                 ("graphics card", {"gpu": "Other GPU"}), ("graphics driver", {"driver": "32.0.16.9999"}),
                 ("tool version", {"tool_version": "0.2.0"}), ("save", {"save_sha": "dd" * 32}),
                 ("zones", {"warm": True, "step_ticks": (225_000, 495_000, 225_000, 495_000)}),
                 ("frame source", {"capture_record": dict(GOOD_RECORD, fake=True)}))
        for index, (field, options) in enumerate(cases):
            root = os.path.join(self.root, "case%d" % index)
            os.makedirs(root)
            self.root, saved = root, self.root
            try:
                text = report.compare(self.pair(**options))
            finally:
                self.root = saved
            self.assertIn("**Not as equals.** These conditions differ between the runs:", text, field)
            self.assertIn("\n- %s: vodka: " % field, text, field)
            self.assertIn("No runner is named fastest, because the valid runs were not made under the same conditions "
                          "(%s differ)" % field, text, field)
            self.assertNotIn("fastest is", text, field)
            self.assertIn("| 1 island-road | 40.00 | 44.44 | - |", text, field)      # the numbers are still shown

    def edit(self, run_dir, name, change):
        path = os.path.join(run_dir, name)
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        change(data)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def test_the_pc_the_hook_and_kelvaroq_extras_are_conditions(self):
        # Review findings F3, F5, F6, F9: each of these makes the runs unequal, so no lead is named.
        cases = (
            ("power", "run.json", lambda run: run["machine"].update(on_battery=True, power_plan="Balanced")),
            ("power", "run.json", lambda run: run["machine"].update(power_plan="Balanced")),
            ("display", "run.json", lambda run: run["machine"].update(display="3840x2160@60")),
            ("lid", "run.json", lambda run: run.update(display_state={"start": display_sample("closed_external"),
                                                                      "end": display_sample("closed_external")})),
            ("hook", "run.json", lambda run: run.update(provider="vise", input="script")),
            ("drawn over the picture", "run.json", lambda run: run["flags"].append("kelvaroq_panel_shown")),
            ("zones", "run.json", lambda run: run["flags"].append("kelvaroq_after_earlier_game")),
            ("title temporal AA", "checks.json",
             lambda checks: checks.update(title_settings={"temporal_aa": {"value": "1"}})),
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
            self.edit(second, name, change)
            text = report.compare([first, second])
            self.assertIn("No runner is named fastest, because the valid runs were not made under the same conditions "
                          "(%s differ)" % field, text, field)
            self.assertIn("\n- %s: vodka: " % field, text, field)

    def test_runs_with_the_lid_open_and_closed_are_not_equals(self):
        first, second = self.pair()
        closed = {"start": display_sample("closed_external"), "end": display_sample("closed_external")}
        self.edit(second, "run.json", lambda run: run.update(display_state=closed))
        text = report.compare([first, second])
        self.assertIn("- lid: vodka: open; kovak: closed\n", text)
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
        self.assertIn("Yes: route, zones, preset, save, hook, graphics card, graphics driver, display, power, lid, "
                      "drawn over the picture, tool version, frame source are the same in all runs.", text)
        self.assertNotIn("- lid:", text)

    def test_a_damaged_lid_does_not_stop_the_comparison(self):
        first, second = self.pair()
        self.edit(second, "run.json", lambda run: run["display_state"]["start"].update(lid=["closed"]))
        text = report.compare([first, second])
        self.assertTrue(text.startswith("# Comparison of 2 runs\n"), text[:300])
        self.assertNotIn("could not be made", text)
        # The damaged start reads as not recorded; the end still says open, so the runs stay equals.
        self.assertNotIn("- lid:", text)

    def test_the_largest_group_of_equal_runs_is_ranked(self):
        first, second = self.pair()
        third = self.run_folder(run_id="20261215T064500Z-yotikz-a", runner="yotikz", step_ticks=(200_000, 400_000))
        self.edit(third, "run.json", lambda run: run["machine"].update(on_battery=True))
        text = report.compare([first, second, third])
        self.assertIn("Not ranked, because it was not made under the same conditions as vodka, kovak: yotikz (power "
                      "differ).", text)
        self.assertIn("- Zone 1 island-road: fastest is kovak, +11.1 % over vodka.", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | 50.00 | kovak, +11.1 % over vodka (not ranked: yotikz) |", text)
        # Two against two: no group is the larger, so nobody is ranked.
        fourth = self.run_folder(run_id="20261215T070000Z-kovak-a", runner="kovak", step_ticks=(225_000, 495_000))
        self.edit(fourth, "run.json", lambda run: run["machine"].update(on_battery=True))
        text = report.compare([first, second, third, fourth])
        self.assertIn("No runner is named fastest, because the valid runs were not made under the same conditions "
                      "(power differ)", text)

    def test_a_zone_held_by_the_frame_rate_limit_gets_no_lead(self):
        # Review finding F11: where the title's 60 fps limit shaped a pass, its frame rate says little about the runner.
        first, second = self.pair()
        self.edit(first, "checks.json", lambda checks: checks["checks"].append(
            {"id": "cap.frame_interval_share", "scope": "pass:1", "status": "warn"}))
        text = report.compare([first, second])
        self.assertIn("- Zone 1 island-road: no lead is named, because the title's 60 fps limit shaped this zone in "
                      "vodka", text)
        self.assertIn("- All zones: no overall lead is named, because the title's 60 fps limit shaped part of the "
                      "flight in vodka (zone 1).", text)
        self.assertNotIn("fastest is", text)

    def test_a_game_kelvaroq_failed_itself_is_invalid(self):
        # Review finding F4.
        verdict = report.validity({"status": "incomplete", "passes": [{"pass": 1, "measured": True}]},
                                  {"zones": [{"pass": 1}], "capture_health": {"ok": True},
                                   "kelvaroq_own": {"status": "failed", "failure": {"kind": "freeze"}}},
                                  {"verdict": "valid", "checks": []})
        self.assertEqual(verdict["verdict"], "invalid")
        self.assertIn("Kelvaroq itself did not accept the game it played (its status failed", verdict["reasons"][0])

    def test_differences_are_stated_with_their_values(self):
        text = report.compare(self.pair(driver="32.0.16.9999"))
        self.assertIn("- graphics driver: vodka: 32.0.16.2147; kovak: 32.0.16.9999", text)

    def test_unchecked_runs_are_not_ranked(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", checks=None)
        second = self.run_folder(run_id="20261215T063000Z-kovak-a", runner="kovak", step_ticks=(225_000, 495_000))
        text = report.compare([first, second])
        self.assertIn("| Verdict | NOT CHECKED | VALID |", text)
        self.assertIn("No runner is named fastest, because fewer than two of the runs are valid.", text)
        self.assertNotIn("fastest is", text)

    def test_invalid_run_is_left_out_of_the_ranking_and_named(self):
        first, second = self.pair()
        bad = self.run_folder(run_id="20261215T064500Z-yotikz-a", runner="yotikz", step_ticks=(200_000, 400_000),
                              checks=[dict(PASSING, status="fail", observed="1920x1080")], driver="another driver")
        text = report.compare([first, second, bad])
        self.assertIn("| Verdict | VALID | VALID | INVALID |", text)
        self.assertIn("Not ranked, because the run is not valid: yotikz.", text)
        self.assertIn("- Zone 1 island-road: fastest is kovak, +11.1 % over vodka.", text)
        self.assertIn("| 1 island-road | 40.00 | 44.44 | 50.00 | kovak, +11.1 % over vodka (not ranked: yotikz) |", text)
        self.assertIn("- graphics driver: vodka: 32.0.16.2147; kovak: 32.0.16.2147; yotikz: another driver", text)
        self.assertIn("The runs that are ranked (vodka, kovak) do not differ in any of these.", text)
        self.assertIn("- **yotikz** (20261215T064500Z-yotikz-a): INVALID\n  - 1 check(s) failed", text)

    def test_incomplete_run_gets_zone_leads_but_no_overall_lead(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a", zones=DEFAULT_ZONES + ((3, "coast", 3.0),),
                                step_ticks=(250_000, 500_000, 250_000))
        second = self.run_folder(run_id="20261215T063000Z-kovak-a", runner="kovak", zones=DEFAULT_ZONES + ((3, "coast", 3.0),),
                                 step_ticks=(225_000, 495_000, 250_000), unfinished_pass=3, status="incomplete",
                                 failure={"code": "runner_exited", "detail": "exit code 3"})
        text = report.compare([first, second])
        self.assertIn("| Verdict | VALID | VALID, WITH WARNINGS |", text)
        self.assertIn("- Zone 1 island-road: fastest is kovak, +11.1 % over vodka.", text)
        self.assertIn("- Zone 3 coast: not flown in every valid run, so no lead is named.", text)
        self.assertIn("- All zones: no overall lead is named, because not every valid run is complete", text)
        self.assertIn("| 3 coast | 40.00 | - | - |", text)
        self.assertIn("| **All zones (pooled)** | 33.37 | 32.36 | - |", text)

    def test_one_run_none_and_missing_folders(self):
        first = self.run_folder()
        text = report.compare([first])
        self.assertIn("# Comparison of 1 run\n", text)
        self.assertIn("No runner is named fastest, because there is only one run.", text)
        self.assertIn("Only one run was given.", text)
        self.assertIn("| 1 island-road | 40.00 | - |", text)
        self.assertIn("No run folder was given.", report.compare([]))
        text = report.compare([first, os.path.join(self.root, "no-such-run")])
        self.assertIn("| Run | 20261215T061500Z-vodka-a | no-such-run |", text)
        self.assertIn("| Verdict | VALID | INVALID |", text)
        self.assertIn("fewer than two of the runs are valid", text)
        self.assertIn("| 1 island-road | 40.00 | - | - |", text)
        self.assertIn("run.json is missing or unreadable", text)

    def test_two_runs_of_the_same_runner_get_numbered_columns(self):
        first = self.run_folder(run_id="20261215T061500Z-vodka-a")
        second = self.run_folder(run_id="20261215T071500Z-vodka-a", step_ticks=(225_000, 495_000))
        text = report.compare([first, second])
        self.assertIn("| Zone | vodka #1 | vodka #2 | Lead |", text)
        self.assertIn("- Zone 1 island-road: fastest is vodka #2, +11.1 % over vodka #1.", text)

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
        text = report.compare([first, second])
        self.assertIn("Yes: route, zones, preset, hook, graphics driver, display, power, lid, drawn over the picture, "
                      "tool version, frame source are the same in all runs.", text)
        self.assertIn("Not recorded in any of the runs, so not compared: save, profile container, graphics card, game "
                      "settings in force, title temporal AA.", text)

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
        self.assertIn("docs\\first-runs.md says how to find out", text)
        self.assertIn("- profile container: vodka: v8 (sha256 aaaaaaaaaaaa); kovak: v8 (sha256 bbbbbbbbbbbb)", text)


if __name__ == "__main__":
    unittest.main()
