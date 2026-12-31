# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""plainwords.py: a check that did not pass in one plain sentence with what to do, and its evidence cut short.
The fixtures are the three failed checks of the first live flight (2026-12-19), with constructed paths."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import re
import unittest

from rbench import plainwords, report

FPS_LINE = ("2026-01-01T04:37:10.746471Z \x1b[32m INFO\x1b[0m genr_gpu::host: 25.5 fps, 39.3 ms/frame (5.4 ms "
            "preparing: 1.2 ms draws, 0.8 ms state, 3.4 ms other; 2 pipelines being made; heap 4.1 GB of 16.0 GB; "
            + "more detail " * 40 + ")")
OVERRIDES = {"id": "conditions.environment_overrides", "scope": "run", "status": "fail",
             "expected": "resolution=3840x2160 (GENR_RESOLUTION)",
             "observed": "gamma=22 comes from GENR_GAMMA, which this run did not set",
             "evidence": "the runner's settings line names as fixed by the environment: resolution=3840x2160 "
                         "(GENR_RESOLUTION), gamma=22 (GENR_GAMMA)"}
PIPELINES = {"id": "clean.pipelines", "scope": "pass:1", "status": "fail", "expected": "no pipeline being made",
             "observed": "2 fps line(s) with pipelines being made (most 2)", "evidence": FPS_LINE}
CAMERA = {"id": "camera.track", "scope": "pass:1", "status": "fail",
          "expected": "within 0.05 m of the route, read-back delay up to 0.5 s",
          "observed": "largest distance from the route 0.0836 m at 1.0 s; read-back delay median 0.034 s, largest "
                      "0.07 s; 60 samples, 24 off the route; heading within 0.00 degrees (tolerance 0.1)",
          "evidence": "24 of 60 camera samples are off the route, the farthest 0.08 m from it at 1.0 s (tolerance "
                      "0.05 m)"}
PASSES = [{"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}]


class Headlines(unittest.TestCase):
    def test_the_three_failures_of_the_first_live_flight(self):
        words = plainwords.plain(OVERRIDES)
        self.assertEqual(words["headline"], "The runner took a setting from somewhere other than this run's preset: "
                                            "gamma=22 comes from GENR_GAMMA, which this run did not set.")
        self.assertIn("then run again", words["advice"])
        words = plainwords.plain(PIPELINES, warm=False)
        self.assertEqual(words["headline"], "The game was still building shaders during the measured lap, which "
                                            "changes the frame times.")
        self.assertEqual(words["advice"], "Switch on the warm lap, or run again now that the shaders are built.")
        words = plainwords.plain(CAMERA)
        self.assertEqual(words["headline"], "The camera did not stay on the route: 24 of 60 camera samples are off "
                                            "the route, the farthest 0.08 m from it at 1.0 s (tolerance 0.05 m).")
        self.assertIn("Run again.", words["advice"])

    def test_a_run_that_flew_the_warm_lap_is_not_told_to_switch_it_on(self):
        # Live: a run with the warm lap still built shaders in the measured lap, and was told to switch it on.
        for check_id in ("clean.pipelines", "clean.dropped_draws", "clean.hitches"):
            check = {"id": check_id, "status": "fail"}
            for warm, advice in ((True, "Run again now that the shaders are built."),
                                 (None, "Run again now that the shaders are built."),     # true in either case
                                 (False, "Switch on the warm lap, or run again now that the shaders are built.")):
                with self.subTest(check=check_id, warm=warm):
                    self.assertEqual(plainwords.plain(check, warm)["advice"], advice)
        self.assertEqual(plainwords.plain(CAMERA, True), plainwords.plain(CAMERA, False), "about another matter")

    def test_every_known_check_reads_as_a_sentence_and_names_no_check(self):
        for check_id, by_status in plainwords.WORDS.items():
            for status, (headline, advice) in by_status.items():
                with self.subTest(check=check_id, status=status):
                    self.assertIn(status, ("fail", "warn", "unknown"))
                    found = plainwords.plain({"id": check_id, "status": status, "observed": "what was found",
                                              "evidence": "what shows it", "expected": "what was wanted"})
                    text = found["headline"]
                    self.assertTrue(text[:1].isupper() or text.startswith("rbench"), text)
                    self.assertTrue(text.endswith("."), text)
                    self.assertNotIn("{", text)
                    self.assertNotIn(check_id, text)
                    self.assertNotRegex(text + advice, r"[A-Z]{3,}_[A-Z_]{3,}", "no variable names")
                    self.assertLessEqual(len(text), 260, text)
                    for name in ("alder", "birch", "spruce"):
                        self.assertNotIn(name, (text + advice).lower())

    def test_a_check_without_words_of_its_own_still_says_something(self):
        self.assertEqual(plainwords.plain({"id": "conditions.new_thing", "status": "fail"})["headline"],
                         "New thing was not as this run needs it (the game's rendering settings).")
        unknown = plainwords.plain({"id": "conditions.some_option", "status": "unknown"})
        self.assertEqual(unknown["headline"], "rbench could not tell from the runner's log whether some option was "
                                              "as the preset asks.")
        self.assertEqual(unknown["advice"], plainwords.NOTHING_TO_DO)
        # Second live flight: "whether no ultrawide was as the preset asks" read badly.
        self.assertEqual(plainwords.plain({"id": "conditions.no_ultrawide", "status": "unknown"})["headline"],
                         "This runner's log does not say whether an ultrawide picture was in use.")
        self.assertEqual(plainwords.plain({"id": "conditions.display_mode", "status": "unknown"})["advice"],
                         plainwords.NOTHING_TO_DO)

    def test_what_the_second_live_flight_showed(self):
        # A run checked before the fix lists every value fixed by the environment, the run's own included: the
        # words must not tell the user to close launchers for values rbench set itself.
        old = plainwords.plain({"id": "conditions.environment_overrides", "status": "fail",
                                "observed": "resolution=3840x2160 (GENR_RESOLUTION), dlss_preset=K (GENR_DLSS_PRESET)"})
        self.assertTrue(old["headline"].startswith("An older rbench checked this run"), old["headline"])
        self.assertEqual(old["advice"], "Run again: the check now tells this run's own settings from others.")
        # Evidence ends at a word, not in the middle of one.
        cut = plainwords.short_evidence("results.json capture_health: ok=false, rows=1234, swap_chains=1, "
                                        "qpc_monotonic=true, ms_between_presents_consistent=true, "
                                        "covers_first_marker=true, covers_last_marker=false, events_lost=354678")
        self.assertTrue(cut.endswith("..."))
        self.assertRegex(cut, r"(true|false|\d)\.\.\.$")
        # Live flight, hands off: the capture lost data and the advice blamed the person at the PC.
        for check_id in ("capture.frames", "capture.lost_events"):
            self.assertNotIn("leave the PC alone", plainwords.plain({"id": check_id, "status": "fail"})["advice"].lower())
        lost = plainwords.plain({"id": "capture.lost_events", "status": "fail"})["advice"]
        self.assertIn("not caused by you", lost)
        self.assertIn("restart the PC", lost)       # what cleared it on the test PC, after five lost flights
        # Two notes do not fit one line, and a cut headline read "the frame capture..".
        many = plainwords.plain({"id": "run.flags", "status": "warn", "observed": "one thing; another thing"})
        self.assertEqual(many["headline"], "2 unusual things happened during the run. They are listed under Details.")
        self.assertIn("already in the frame times", plainwords.plain({"id": "clean.odd", "status": "warn"})["headline"])
        self.assertEqual(plainwords.plain({"id": "clean.pipelines", "status": "pass"}), {"headline": "", "advice": ""})
        self.assertEqual(plainwords.plain(None), {"headline": "", "advice": ""})
        self.assertEqual(plainwords.plain({"id": "run.flags", "status": "warn", "observed": ""})["headline"],
                         "Something unusual happened during the run.")

    def test_stopping_short_of_the_end_is_not_leaving_the_route(self):
        # Live flight: the warm lap's last camera sample was 0.383 m before the end, the camera never more than
        # half a millimetre off the route, and the headline said "The camera left the route".
        short = {"id": "camera.track", "status": "warn", "evidence": "warm lap, not measured: the last camera "
                 "sample is 0.383 m from the route's end point (tolerance 0.010 m)"}
        words = plainwords.plain(short)
        self.assertIn("short of the route's end", words["headline"])
        self.assertNotIn("left the route", words["headline"])
        self.assertIn("stayed on the route", words["advice"])
        measured = plainwords.plain(dict(short, status="fail", evidence="the last camera sample is 0.383 m from the "
                                         "route's end point (tolerance 0.010 m)"))
        self.assertIn("short of the route's end", measured["headline"])
        self.assertIn("0.383 m", measured["headline"])
        # Off the route as well: that is said, as before.
        both = plainwords.plain(dict(short, evidence="warm lap, not measured: 12 of 60 samples off the route; the "
                                     "last camera sample is 0.383 m from the route's end point (tolerance 0.010 m)"))
        self.assertIn("left the route", both["headline"])
        self.assertIn("left the route", plainwords.plain({"id": "camera.track", "status": "warn"})["headline"])

    def test_a_run_that_started_as_a_new_game_has_its_own_words(self):
        # hook.pack and save.kind mean another thing in a run flown by VIrage's flight file: the words follow what
        # the check itself says it expected, and a run with a hook pack keeps the sentences it had.
        hook_pack = {"fail": ("The flight was not started by rbench's own verified hook pack.",
                              "Check the hook pack (Settings, Hook), then run again."),
                     "warn": ("The flight used another hook than rbench's own.", plainwords.SAME_SETTINGS)}
        self.assertEqual(plainwords.WORDS["hook.pack"], hook_pack)
        self.assertEqual(plainwords.FLIGHT_FILE_WANT, "the flight file rbench pins, copied into the run and checked")
        for status in ("fail", "warn", "unknown"):
            with self.subTest(status=status):
                check = {"id": "hook.pack", "status": status, "expected": "the verified hook pack hosted the flight"}
                old = plainwords.plain(check)
                if status in hook_pack:
                    self.assertEqual((old["headline"], old["advice"]), hook_pack[status])
                else:
                    self.assertEqual(old["headline"], "rbench could not check pack (the flight hook).")
                new = plainwords.plain(dict(check, expected=plainwords.FLIGHT_FILE_WANT))
                headline, advice = plainwords.FLIGHT_FILE_WORDS[status]
                self.assertEqual((new["headline"], new["advice"]), (headline, advice or (
                    plainwords.NOTHING_TO_DO if status == "unknown" else "")))
                for text in (new["headline"], new["advice"]):
                    self.assertNotIn("hook pack", text)
                    self.assertNotIn("Settings, Hook", text)
                self.assertTrue(new["headline"].endswith("."))
                self.assertLessEqual(len(new["headline"]), 260)
        self.assertEqual(plainwords.plain({"id": "hook.pack", "status": "pass",
                                           "expected": plainwords.FLIGHT_FILE_WANT}), {"headline": "", "advice": ""})
        contradiction = plainwords.plain({"id": "save.kind", "status": "unknown",
                                          "expected": "no save: the flight file starts a new game"})
        self.assertEqual(contradiction, {"headline": "This run says it started a new game, but it also records a save.",
                                         "advice": plainwords.LEFT_OPEN})
        # These three answers come from the run's record and its data folder: their advice names no runner's log.
        self.assertEqual(plainwords.LEFT_OPEN, "Nothing to do: the result stands with this left open.")
        self.assertEqual(plainwords.FLIGHT_FILE_WORDS["unknown"][1], plainwords.LEFT_OPEN)
        self.assertEqual(plainwords.plain({"id": "save.none", "status": "unknown"})["advice"], plainwords.LEFT_OPEN)
        # Nothing a user runs can set a variable of the flight: rbench strips them all before the start.
        self.assertEqual(plainwords.WORDS["hook.no_capture"]["fail"][1],
                         "Run again. If it happens again, send the run's folder with a bug report.")
        self.assertEqual(plainwords.plain({"id": "save.kind", "status": "unknown", "expected": "a recorded save"}),
                         {"headline": "rbench could not check kind (the save).", "advice": plainwords.NOTHING_TO_DO})
        self.assertEqual(plainwords.plain({"id": "save.kind", "status": "warn", "expected": "a recorded save"}),
                         {"headline": "Kind differs from what other runs have (the save).",
                          "advice": plainwords.SAME_SETTINGS})

    def test_a_refusal_of_the_flight_file_is_told_in_its_own_sentences(self):
        from rbench import virage
        for version, rules in virage.START_RULES.items():
            for piece, _code, sentence in rules["refusals"]:
                with self.subTest(version=version, piece=piece):
                    words = plainwords.plain({"id": "hook.boot", "status": "fail", "observed": sentence,
                                              "evidence": "runner.log: virage: constructed line"})
                    # Whole sentences, not cut and not doubled: what happened first, what to do after it.
                    self.assertEqual(words["headline"] + " " + words["advice"], sentence)
                    self.assertTrue(words["headline"].endswith("."), words["headline"])
                    self.assertNotIn(". ", words["headline"])
                    self.assertLessEqual(len(words["headline"]), 260)
                    self.assertTrue(words["advice"].endswith("."), words["advice"])
                    self.assertNotRegex(sentence, r"[A-Z]{3,}_[A-Z_]{3,}", "no variable names")
        # A finding that is no sentence of the table gets the check's own words.
        plainly = plainwords.plain({"id": "hook.boot", "status": "fail", "observed": "something else"})
        self.assertEqual((plainly["headline"], plainly["advice"]), plainwords.WORDS["hook.boot"]["fail"])
        self.assertEqual(plainwords.plain({"id": "hook.boot", "status": "fail"})["headline"],
                         "VIrage's flight file could not change the game the way a flight from a new game needs.")
        # The three checks only such a run gets have words for every answer they can give that is no pass.
        self.assertEqual({check_id: sorted(plainwords.WORDS[check_id]) for check_id in
                          ("hook.boot", "hook.no_capture", "save.none")},
                         {"hook.boot": ["fail", "unknown"], "hook.no_capture": ["fail", "unknown"],
                          "save.none": ["fail", "unknown", "warn"]})

    def test_the_settings_warning_says_what_it_is_about(self):
        # Live flight: conditions.settings warned with expected equal to found; the reason hid in the evidence.
        words = plainwords.plain({"id": "conditions.settings", "status": "warn", "expected": "a=1", "observed": "a=1"})
        self.assertIn("longer or shorter than the list rbench was built with", words["headline"])
        self.assertIn("The result stands", words["advice"])

    def test_running_again_is_advised_only_for_a_setting_the_next_run_treats_differently(self):
        def advice(evidence):
            return plainwords.plain({"id": "conditions.no_refused_setting", "status": "fail",
                                     "evidence": evidence})["advice"]
        path = "WARN larp_hle::settings: settings: C:\\x\\settings.ini line 4: "
        self.assertTrue(advice(path + "unknown key `reflex`, ignored").startswith("Run again: rbench now knows "))
        self.assertTrue(advice(path + "`reflex` does not take `off`, ignored").startswith("Running again does not "))

    def test_an_nvidia_profile_that_is_set_too_small_is_not_called_not_set(self):
        check = {"id": "runner.nvprofile", "status": "warn",
                 "expected": "the runner's NVIDIA driver profile set (the shader heap setting)"}
        # Not set, as run.json's record and a newer build say it, and as an older build's log line says it. The
        # last is a made-up line of an older build that only begins like the finding below: its sentence stays.
        for observed in ("not set", "the shader heap setting is not set setting=0x001abc0f value=0x00000000",
                         "set to another value than this program wants"):
            words = plainwords.plain(dict(check, observed=observed))
            self.assertEqual(words["headline"], "The runner's NVIDIA driver profile is not set, which can cost speed.")
        small = plainwords.plain(dict(check, observed=plainwords.PROFILE_SMALL % (1024, 2048)))
        self.assertEqual(small["headline"], "The runner's NVIDIA driver profile is set to 1024 MiB, under the 2048 MiB "
                                            "the runner wants, which can cost speed.")
        # What to do is the same for both.
        self.assertEqual(small["advice"], words["advice"])
        self.assertIn("Apply NVIDIA profile", small["advice"])
        # Left open (no line and no record, or the runner found no NVIDIA driver settings): the sentence shows no
        # check name, and it does not say that the log is silent, because the log may hold the runner's line.
        for observed in ("", "unknown", "no NVIDIA driver settings, says the runner"):
            left = plainwords.plain(dict(check, status="unknown", observed=observed))
            self.assertEqual(left, {"headline": "rbench could not tell whether the runner's NVIDIA driver profile "
                                                "is set.", "advice": plainwords.LEFT_OPEN})

    def test_a_check_of_an_older_rbench_that_called_a_set_profile_not_set(self):
        def kept(observed, *others, verdict="valid_with_warnings", status="warn"):
            wrong = plainwords.WORDS["runner.nvprofile"]["warn"]
            return {"verdict": verdict, "checks": list(others) + [
                {"id": "runner.nvprofile", "status": status, "observed": observed, "evidence": "the runner's line",
                 "headline": wrong[0], "advice": wrong[1]}]}
        said = "the shader heap and DXCache settings are set"
        document = kept(said, {"id": "run.power", "status": "pass"})
        before = json.dumps(document)
        found = plainwords.put_right(document)
        self.assertEqual(json.dumps(document), before, "what was read stays as it is")
        self.assertEqual(found["verdict"], "valid")
        self.assertEqual(found["checks"][1], {"id": "runner.nvprofile", "status": "pass", "observed": "set",
                                              "evidence": "the runner's line", "headline": "", "advice": ""})
        # Another warning, or a failed check, keeps the verdict.
        for status, verdict in (("warn", "valid_with_warnings"), ("fail", "invalid")):
            found = plainwords.put_right(kept(said, {"id": "run.power", "status": status}, verdict=verdict))
            self.assertEqual((found["verdict"], found["checks"][1]["status"]), (verdict, "pass"))
        # Words that say neither: the run keeps its verdict, so it keeps the warning too. Without one the page gave the
        # verdict no reason but the name of a file.
        found = plainwords.put_right(kept("the settings could not be read"))
        self.assertEqual((found["verdict"], found["checks"][0]["status"]), ("valid_with_warnings", "warn"))
        given = report.validity({"status": "complete"}, {}, found)
        self.assertEqual([line for line in given["warnings"] if "check" in line],
                         ["1 check(s) gave a warning: runner.nvprofile"])
        self.assertIn("could not tell whether", found["checks"][0]["headline"])
        self.assertEqual(found["checks"][0]["observed"], "the settings could not be read")
        # What was right stays, and what is no list of checks comes back as it came.
        for right in (kept("not set"), kept(plainwords.PROFILE_SMALL % (1024, 2048)), kept("set", status="pass"),
                      kept("the shader heap setting is not set setting=0x001abc0f value=0x00000000"),
                      kept("the shader heap and DXCache settings are not set"),
                      None, {}, {"checks": 5}, {"checks": [5]}):
            self.assertIs(plainwords.put_right(right), right)


class Evidence(unittest.TestCase):
    def test_a_flight_nobody_could_see(self):
        unseen = "zone 1 (pass 2): 97 % of the frames never reached the screen (1.0 a second did), so this flight was " \
                 "flown unseen, behind another window"
        check = {"id": "capture.frames", "scope": "run", "status": "fail", "observed": unseen}
        self.assertIn("could not be seen on the screen", plainwords.plain(check)["headline"])
        self.assertIn("minimise other windows", plainwords.plain(check)["advice"])
        mixed = dict(check, observed="the time stamps are not in order; " + unseen)
        self.assertIn("incomplete or mixed up", plainwords.plain(mixed)["headline"])

    def test_every_flag_a_run_can_raise_has_words(self):
        from rbench import checks_api
        folder, raised = os.path.dirname(plainwords.__file__), set()
        for name in os.listdir(folder):
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    raised.update(re.findall(r'flags\.append\("([a-z_]+)"\)', handle.read()))
        self.assertGreater(len(raised), 10)
        for flag in sorted(raised - {"dry_run"}):           # a dry run is never checked
            self.assertIn(flag, checks_api.FLAG_TEXT)
            self.assertIn(flag, report.FLAG_WORDS)

    def test_one_flag_is_told_as_one_thing(self):
        from rbench import checks_api

        def check_of(*flags):
            found = checks_api._run_entries({"flags": list(flags), "machine": {"quiet": True}, "passes": []}, [], None)
            return next(item for item in found if item["id"] == "run.flags")
        for flag in checks_api.FLAG_TEXT:
            check = check_of(flag)
            self.assertNotIn("; ", check["observed"], flag)
            if flag != "lost_foreground":
                self.assertTrue(plainwords.plain(check)["headline"].startswith("Something unusual happened"), flag)
        # A game that was not in front, with nothing over it: said as what it is. Two flags can tell of it.
        for flags in (("lost_foreground",), ("not_foreground", "lost_foreground")):
            words = plainwords.plain(check_of(*flags))
            self.assertEqual(words["headline"], "The game was not the window in front during a flight. rbench saw no "
                                                "other window over it.")
            # The likeliest run of this kind failed, because no frame was recorded: nothing says that its result stands.
            self.assertTrue(words["advice"].startswith("A game that is not in front "), words["advice"])
        for flags in (("lost_foreground", "window_over_game"), ("lost_foreground", "runner_killed")):
            self.assertTrue(plainwords.plain(check_of(*flags))["headline"].startswith("2 unusual things"), flags)

    def test_colour_codes_paths_and_length(self):
        short = plainwords.short_evidence(FPS_LINE)
        self.assertLessEqual(len(short), plainwords.EVIDENCE_CHARS)
        self.assertTrue(short.endswith("..."))
        self.assertNotIn("\x1b", short)
        self.assertIn("25.5 fps", short)
        # (The profile folders are put together here: a name with a blank, and the placeholder account.)
        profile = "\\".join(("C:", "Users", "some one"))
        path = "settings %s\\AppData\\Local\\rbench\\runs\\20260101T000000Z-x-a\\data\\7952987A\\settings.ini: 14 of 160" % profile
        self.assertEqual(plainwords.short_evidence(path), "settings <run>\\data\\7952987A\\settings.ini: 14 of 160")
        self.assertEqual(plainwords.short_evidence("C:\\Users\\someone\\AppData\\Roaming\\thing\\a.log"),
                         "%APPDATA%\\thing\\a.log")
        self.assertEqual(plainwords.short_evidence("C:\\Users\\someone\\Documents\\x.txt"),
                         "%USERPROFILE%\\Documents\\x.txt")
        self.assertEqual(plainwords.short_evidence(profile + "\\Documents\\x.txt"), "%USERPROFILE%\\Documents\\x.txt")
        self.assertEqual(plainwords.short_evidence("in C:\\Users\\someone only"), "in %USERPROFILE% only")
        # A name with an apostrophe goes whole; a quotation mark behind a name is none.
        profile = "\\".join(("C:", "Users", "some'one"))
        for path, words in ((profile + "\\x.txt", "%USERPROFILE%\\x.txt"), ("'%s'" % profile, "'%USERPROFILE%'"),
                            (profile + "\\AppData\\Local\\x", "%LOCALAPPDATA%\\x"),
                            (profile + "\\AppData\\Roaming\\x", "%APPDATA%\\x"),
                            ("'C:\\Users\\someone' or \\\\server\\x", "'%USERPROFILE%' or \\\\server\\x")):
            self.assertEqual(plainwords.short_evidence(path), words)
        self.assertEqual(plainwords.short_evidence(None), "")
        self.assertEqual(plainwords.short_evidence("two\n lines"), "two lines")


class InTheReport(unittest.TestCase):
    def test_headline_first_and_the_proof_on_its_own_line(self):
        lines = report._check_lines(PIPELINES, PASSES)
        self.assertEqual(lines[0], "- **The game was still building shaders during the measured lap, which changes "
                                   "the frame times.** (zone 1 island-road) Switch on the warm lap, or run again "
                                   "now that the shaders are built.")
        self.assertTrue(lines[1].startswith("  - Details: expected no pipeline being made; found 2 fps line(s) with "
                                            "pipelines being made (most 2); evidence `"))
        self.assertTrue(lines[1].endswith("[clean.pipelines]"))
        self.assertLess(len(lines[1]), 330, "the raw log line is cut")
        self.assertNotIn("\x1b", lines[1])
        words = report.check_words(CAMERA, PASSES)
        self.assertEqual(words["where"], "zone 1 island-road")
        self.assertEqual(report.check_words(OVERRIDES, PASSES)["where"], "whole run")
        warm = report.check_words(dict(CAMERA, status="warn"), [dict(PASSES[0], measured=False)])
        self.assertEqual(warm["where"], "zone 1 island-road (warm lap)")
        # checks.json's own words win when it holds them (a later rbench may word a check differently).
        kept = report.check_words(dict(PIPELINES, headline="Kept.", advice="As written."), PASSES)
        self.assertEqual((kept["headline"], kept["advice"]), ("Kept.", "As written."))
        # But a run whose passes hold a warm lap is not told to switch it on, whether an older rbench kept that
        # advice in checks.json or none. Without any pass in the record nobody can tell.
        flown = [dict(PASSES[0], measured=False), dict(PASSES[0], **{"pass": 2})]
        old = dict(PIPELINES, scope="pass:2", headline="Shaders.", advice="Switch on the warm lap, or run again now "
                                                                          "that the shaders are built.")
        for passes, advice in ((flown, "Run again now that the shaders are built."), (PASSES, old["advice"]),
                               ([], "Run again now that the shaders are built.")):
            self.assertEqual(report.check_words(old, passes)["advice"], advice)
            self.assertEqual(report.check_words(PIPELINES, passes)["advice"], advice)
        self.assertTrue(report._check_lines(old, flown)[0].endswith(") Run again now that the shaders are built."))
        self.assertIsNone(re.search(r"\[[a-z_.]+\]", lines[0]), "no check id in the headline")


if __name__ == "__main__":
    unittest.main()
