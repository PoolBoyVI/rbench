# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import re
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks_support as cs  # noqa: E402
from rbench import logcheck, presets, virage  # noqa: E402

SOURCE = ("alder", "birch", "spruce")
# No condition is undecided by design: a check that no runner's log could answer is not made at all.
UNDECIDED = {}


def conditions(runner, log_text, preset_name="a", preset=None, env=True):
    preset = preset or presets.load_preset(preset_name)
    run = cs.run_record(runner, preset_name)
    if not env:
        run["env"] = {}
    return logcheck.source_conditions(logcheck.parse_log(log_text), cs.PROFILE, preset, run, cs.prefix_of(runner))


def fps_line(utc, plus=0.0, dropped=0, making=0, indirect=0, module="larp_gpu::host"):
    return ("%s  INFO %s: 43.7 fps, 22.9 ms/frame (7.0 ms preparing: copies 0.1 ms 0.6 MB; 5.4 ms on the GPU; "
            "0.0 ms copying back 0.0 MB), 2544 draws/frame; dropped per frame: %d without a host pipeline "
            "(%d being made), %d indirect executions" % (cs.stamp(utc, plus), module, dropped, making, indirect))


def hitch_line(utc, plus, dt_ms, pso_wait_ms=0.0, making=0):
    return ("%s  WARN larp_gpu::host: hitch: frame interval exceeded threshold dt_ms=%.1f present_ms=0.4 dlssfg_ms=0.0 "
            "prep_ms=57.5 pre_prep_ms=4.5 gpu_wait_ms=0.0 thin_wait_ms=12.3 reflex_ms=0.0 frame_wait_ms=0.0 "
            "heapfeed_ms=0.0 pso_wait_ms=%.1f copies_ms=0.1 copies_mb=0.10 copyback_ms=0.0 copyback_mb=0.00 draws=3500 "
            "making=%d" % (cs.stamp(utc, plus), dt_ms, pso_wait_ms, making))


START = cs.FLIGHTS[1][0]


def clean_lines():
    """fps lines every 5 s from 30 s before pass 1 to the end of pass 2, all clean."""
    return [fps_line(START, plus) for plus in range(-30, 150, 5)]


def with_lines(extra):
    """The clean lines with `extra` (a list of (seconds after pass 1's start, text or None for an fps line)) merged in time order."""
    lines = [(plus, fps_line(START, plus)) for plus in range(-30, 150, 5)]
    lines += extra
    lines.sort(key=lambda item: item[0])
    return "\n".join(text for _plus, text in lines) + "\n"


class ConstructedPresetLogs(unittest.TestCase):
    """CONSTRUCTED fixtures: each runner's line formats with the values a run of the preset gives."""

    def test_preset_a_every_condition_passes(self):
        for runner in SOURCE:
            with self.subTest(runner=runner):
                out = conditions(runner, cs.fixture_text("%s-preset-a.log" % runner))
                self.assertEqual({item["id"]: item["status"] for item in out if item["status"] != "pass"}, UNDECIDED)
                ids = cs.statuses(out)
                for check_id in ("conditions.render_size", "conditions.dlss_model", "conditions.upscaler_mode",
                                 "conditions.frame_generation", "conditions.frame_rate", "conditions.console",
                                 "conditions.ray_tracing", "conditions.settings", "conditions.output_size"):
                    self.assertIn(check_id, ids)

    def test_preset_b_render_size_stays_unknown(self):
        for runner in SOURCE:
            with self.subTest(runner=runner):
                out = conditions(runner, cs.fixture_text("%s-preset-b.log" % runner), "b")
                odd = {item["id"]: item["status"] for item in out if item["status"] != "pass"}
                self.assertEqual(odd, {**UNDECIDED, "conditions.render_size": "unknown"})

    def test_no_check_is_made_that_no_runner_could_answer(self):
        # Every flight used to list the ultrawide module and the window mode as undecided, for every runner.
        for runner in SOURCE:
            found = cs.by_id(conditions(runner, cs.fixture_text("%s-preset-a.log" % runner)))
            self.assertNotIn("conditions.no_ultrawide", found)
            self.assertNotIn("conditions.display_mode", found)


def everything_the_flight_file_says():
    """Lines with everything the flight file of the trial's version may say, as its table has it: the lines of a
    good start, the line it repeats while it waits, and a line for each refusal and each unwanted piece."""
    rules = virage.START_RULES[cs.FLIGHT_FILE_VERSION]
    pieces = [piece for piece, _code, _sentence in rules["refusals"]] + list(rules["unwanted"])
    return list(cs.FLIGHT_FILE_LINES) + ["%s %s constructed=1" % (rules["marker"], rules["waiting"])] + [
        "%s constructed: %s" % (rules["marker"], piece) for piece in pieces]


class LinesOfTheFlightFile(unittest.TestCase):
    """VIrage's flight file writes its own lines into the runner's output (a run that starts as a new game). No
    check of the runner's log reads them, and none is thrown off by them."""

    EVERYTHING = everything_the_flight_file_says()

    def between_all(self, text, lines, every=3):
        """The log with the file's lines put between its lines, one after every third line, over and over."""
        out, count = [], 0
        for index, line in enumerate(text.split("\n")):
            out.append(line)
            if index % every == every - 1:
                out.append(lines[count % len(lines)])
                count += 1
        self.assertGreater(count, len(lines))           # every line of the file is there at least once
        return "\n".join(out)

    def test_the_conditions_of_the_preset_logs_stay_as_they_are(self):
        for runner in SOURCE:
            for preset_name in ("a", "b"):
                with self.subTest(runner=runner, preset=preset_name):
                    text = cs.fixture_text("%s-preset-%s.log" % (runner, preset_name))
                    plain = conditions(runner, text, preset_name)
                    self.assertEqual(conditions(runner, cs.with_flight_file_lines(text), preset_name), plain)
                    mixed = conditions(runner, self.between_all(text, self.EVERYTHING), preset_name)
                    self.assertEqual([(item["id"], item["status"], item["expected"], item["observed"])
                                      for item in mixed],
                                     [(item["id"], item["status"], item["expected"], item["observed"])
                                      for item in plain])

    def test_a_clean_flight_stays_clean(self):
        run = cs.run_record("alder", "a")
        plain = logcheck.cleanliness(logcheck.parse_log(with_lines([])), "alder", cs.windows(), logcheck.Clock(run))
        text = self.between_all(with_lines([]), self.EVERYTHING, every=1)
        mixed = logcheck.cleanliness(logcheck.parse_log(text), "alder", cs.windows(), logcheck.Clock(run))
        self.assertEqual(mixed, plain)
        self.assertEqual(set(item["status"] for item in mixed), {"pass"})
        for runner in SOURCE:
            with self.subTest(runner=runner):
                smoke = cs.fixture_text(cs.SMOKE[runner]["name"] + ".log")
                clock = logcheck.Clock(cs.smoke_run_record(runner))
                found = [logcheck.cleanliness(logcheck.parse_log(log), runner, cs.smoke_windows(runner), clock)
                         for log in (smoke, self.between_all(smoke, self.EVERYTHING))]
                self.assertEqual([(item["id"], item["scope"], item["status"], item["observed"]) for item in found[1]],
                                 [(item["id"], item["scope"], item["status"], item["observed"]) for item in found[0]])


class SmokeLogs(unittest.TestCase):
    """The constructed smoke logs (line formats of the runners' smoke runs with the hook and the plugin, zone 1)."""

    def smoke(self, runner, preset=None, no_folder_line=False, without=()):
        """no_folder_line: the log without its line about shader-replace; without: variables the run did not set."""
        raw = cs.fixture_bytes(cs.SMOKE[runner]["name"] + ".log")
        if no_folder_line:
            raw = b"\n".join(line for line in raw.split(b"\n") if b"shader replacements: folder read" not in line)
        run = cs.smoke_run_record(runner)
        for suffix in without:
            del run["env"][cs.prefix_of(runner) + suffix]
        return logcheck.source_conditions(logcheck.parse_log(raw), cs.PROFILE, preset or presets.load_preset("a"),
                                          run, cs.prefix_of(runner))

    def test_with_the_smoke_runs_own_settings_every_condition_passes(self):
        for runner in SOURCE:
            with self.subTest(runner=runner):
                out = self.smoke(runner, cs.smoke_preset())
                self.assertEqual({item["id"]: item["status"] for item in out if item["status"] != "pass"}, UNDECIDED)
                found = cs.by_id(out)
                self.assertEqual(found["conditions.render_size"]["observed"][:22], "2560x1440 -> 3840x2160")
                self.assertIn("preset K", found["conditions.dlss_model"]["observed"])
                self.assertEqual(found["conditions.frame_interval"]["status"], "pass")

    def test_against_preset_a_only_the_settings_file_differs(self):
        missing = "display_mode not set; upscaler_sharpening not set; texture_detail not set"
        for runner in SOURCE:
            with self.subTest(runner=runner):
                out = self.smoke(runner)
                odd = {item["id"]: item for item in out if item["status"] != "pass" and item["id"] not in UNDECIDED}
                self.assertEqual(list(odd), ["conditions.settings"])
                self.assertEqual(odd["conditions.settings"]["status"], "fail")
                self.assertTrue(odd["conditions.settings"]["observed"].startswith(missing))

    def test_the_smoke_logs_name_their_folders(self):
        out = cs.by_id(self.smoke("birch"))
        self.assertEqual(out["conditions.data_dir"]["status"], "pass")
        self.assertEqual(out["conditions.cache_dir"]["observed"], "D:\\cache\\birch\\dstorage")
        self.assertEqual(out["conditions.shader_replace"]["status"], "pass")

    def test_a_build_without_a_shader_folder(self):
        def found(**options):
            return cs.by_id(self.smoke("birch", **options))["conditions.shader_replace"]

        # A run whose build has the folder, and a log without the line: not known, as before.
        self.assertEqual(found(no_folder_line=True)["status"], "unknown")
        # The build has none, so the run named none, and the runner read none.
        none = found(no_folder_line=True, without=("_SHADER_REPLACE",))
        self.assertEqual((none["status"], none["observed"]), ("pass", "none"))
        # The log names a folder that this run did not give: nobody can say which it was.
        self.assertEqual(found(without=("_SHADER_REPLACE",))["status"], "unknown")


class PlayLogs(unittest.TestCase):
    """The constructed play-session logs (line formats of a play session: 2560x1440, frame generation 2x,
    Reflex on)."""

    def test_each_wrong_condition_is_named(self):
        for runner, name in (("alder", "alder-0.7.4-play.log"), ("birch", "birch-1.1.0-play.log"),
                             ("spruce", "spruce-2.7-play.log")):
            with self.subTest(runner=runner):
                out = cs.statuses(conditions(runner, cs.fixture_text(name), env=False))
                for check_id in ("conditions.settings", "conditions.output_size", "conditions.render_size",
                                 "conditions.frame_generation", "conditions.reflex"):
                    self.assertEqual(out[check_id], "fail", check_id)
                self.assertEqual(out["conditions.data_dir"], "unknown")
                self.assertEqual(out["conditions.console"], "pass")
                self.assertEqual(out["conditions.ray_tracing"], "pass")

    def test_spruce_default_model_is_m(self):
        out = cs.by_id(conditions("spruce", cs.fixture_text("spruce-2.7-play.log"), env=False))
        self.assertEqual(out["conditions.dlss_model"]["status"], "fail")
        self.assertIn("the runner's model is M", out["conditions.dlss_model"]["observed"])

    def test_a_menu_change_and_ray_reconstruction_are_seen(self):
        out = cs.by_id(conditions("birch", cs.fixture_text("birch-1.1.0-play.log"), env=False))
        self.assertEqual(out["conditions.no_menu_change"]["status"], "fail")
        self.assertIn("ray reconstruction is on", out["conditions.dlss_model"]["observed"])

    def test_a_log_that_ends_before_the_world_leaves_the_upscaler_unknown(self):
        out = cs.statuses(conditions("alder", cs.fixture_text("alder-0.7.3-upscaler-off.log"), env=False))
        for check_id in ("conditions.upscaler", "conditions.upscaler_mode", "conditions.render_size"):
            self.assertEqual(out[check_id], "unknown")
        self.assertEqual(out["conditions.mods"], "warn")


class OneConditionBroken(unittest.TestCase):
    """The constructed preset-a log of alder with one line changed each time: that check, and only it, fails."""

    CASES = [
        ("conditions.render_size", "render=2560x1440 output=3840x2160 perf_quality=2", "render=2240x1260 output=3840x2160 perf_quality=2"),
        ("conditions.upscaler_mode", "perf_quality=2 preset=\"K\"", "perf_quality=1 preset=\"K\""),
        ("conditions.console", "console        Xbox Series X", "console        Xbox Series S"),
        ("conditions.frame_generation", "frame generation off at the start; changed in the layer's menu",
         "frame generation by DLSS at the start, 1 generated to each frame (2x); changed in the layer's menu"),
        ("conditions.reflex", "as it says mode=Off", "as it says mode=On"),
        ("conditions.frame_rate", "frame_rate 60 (the title's 30)", "frame_rate 30 (the title's 30)"),
        ("conditions.no_refused_setting", None,
         "2026-12-15T06:15:00.700000Z  WARN larp_hle::settings: settings: C:\\x\\settings.ini line 9: unknown key `frame_cap`, ignored"),
        ("conditions.no_menu_change", None,
         "settings       menu: upscaler dlss -> Game Default (TAAU), at the title's frame reset; saved"),
        ("conditions.mods", None,
         "2026-12-15T06:15:00.700000Z  INFO alder::mods: mod loaded mod_name=reshade path=C:\\x\\mods\\reshade.dll"),
        ("conditions.ray_tracing", None,
         "2026-12-15T06:15:01.700000Z  INFO larp_gpu::rt: host ray tracing: LARP_RT=off, rays trace against an empty TLAS"),
    ]

    def test_each_case(self):
        base = cs.fixture_text("alder-preset-a.log")
        for check_id, old, new in self.CASES:
            with self.subTest(check=check_id):
                if old is None:
                    text = base.rstrip("\n") + "\n" + new + "\n"
                else:
                    self.assertIn(old, base)
                    text = base.replace(old, new)
                out = cs.statuses(conditions("alder", text))
                broken = {key: value for key, value in out.items() if value != "pass" and key not in UNDECIDED}
                expected = "warn" if check_id == "conditions.mods" else "fail"
                self.assertEqual(broken, {check_id: expected})

    def test_a_settings_value_and_an_environment_variable(self):
        base = cs.fixture_text("birch-preset-a.log")
        out = cs.by_id(conditions("birch", base.replace("reflex=off", "reflex=boost", 1)))
        self.assertEqual(out["conditions.settings"]["status"], "fail")
        self.assertIn("reflex=boost, not off", out["conditions.settings"]["observed"])
        run = cs.run_record("birch", "a")
        run["env"]["BIRCH_FRAME_RATE"] = "30"
        run["env"]["LARP_UPSCALER"] = "off"
        out = cs.by_id(logcheck.source_conditions(logcheck.parse_log(base), cs.PROFILE, presets.load_preset("a"), run,
                                                  "BIRCH"))
        self.assertEqual(out["conditions.environment"]["status"], "fail")
        self.assertIn("BIRCH_FRAME_RATE", out["conditions.environment"]["observed"])
        self.assertIn("LARP_UPSCALER is set (off): it belongs to another runner",
                      out["conditions.environment"]["observed"])

    def test_wrong_folders(self):
        run = cs.run_record("alder", "a")
        run["env"]["LARP_CACHE_DIR"] = "D:\\elsewhere"
        run["env"]["LARP_DATA_DIR"] = "D:\\data"
        out = cs.statuses(logcheck.source_conditions(logcheck.parse_log(cs.fixture_text("alder-preset-a.log")),
                                                     cs.PROFILE, presets.load_preset("a"), run, "LARP"))
        self.assertEqual(out["conditions.cache_dir"], "fail")
        self.assertEqual(out["conditions.data_dir"], "fail")

    def test_a_missing_settings_file_was_written_with_defaults(self):
        base = cs.fixture_text("alder-preset-a.log")
        lines = [line for line in base.splitlines() if not logcheck.RX_SETTINGS.match(line)]
        lines.insert(3, "settings       C:\\work\\runs\\x\\data\\7952987A\\settings.ini written with its defaults")
        out = cs.statuses(conditions("alder", "\n".join(lines)))
        self.assertEqual(out["conditions.settings"], "fail")
        self.assertEqual(out["conditions.environment_overrides"], "unknown")

    def test_a_stale_option_table_warns(self):
        base = cs.fixture_text("alder-preset-a.log")
        self.assertIn(" of 116 options set", base)
        out = cs.by_id(conditions("alder", base.replace(" of 116 options set", " of 118 options set")))
        self.assertEqual(out["conditions.settings"]["status"], "warn")
        self.assertIn("rbench's table of them 116", out["conditions.settings"]["evidence"])


class Profiles(unittest.TestCase):
    """Design 7.3.3: the conditions follow the run's environment prefix, not the runner's name."""

    def test_the_prefix_of_a_run(self):
        self.assertEqual(logcheck.profile_prefix("larp-generic"), "LARP")
        self.assertEqual(logcheck.profile_prefix("larp-generic", "JUNIPER"), "JUNIPER")
        self.assertEqual(logcheck.profile_prefix("larp-generic", cs.prefix_of("birch")), "BIRCH")

    def test_a_library_runner_with_the_same_prefix(self):
        alder = conditions("alder", cs.fixture_text("alder-preset-a.log"))
        mine = conditions("my-alder", cs.library_log("my-alder", "a"))
        self.assertEqual([(item["id"], item["status"]) for item in mine], [(item["id"], item["status"]) for item in alder])

    def test_a_runner_with_its_own_prefix(self):
        alder = conditions("alder", cs.fixture_text("alder-preset-a.log"))
        generic = conditions("juniper", cs.library_log("juniper", "a"))
        self.assertEqual([item["id"] for item in generic], [item["id"] for item in alder])
        self.assertEqual([item["id"] for item in generic if item["status"] != "pass"], [])
        found = cs.by_id(generic)
        self.assertIn("JUNIPER_RESOLUTION", found["conditions.output_size"]["expected"])

    def test_only_the_settings_written_are_compared(self):
        run = cs.run_record("juniper", "a")
        run["settings_generic"]["dropped"] = ["manual_mip_bias"]
        log = cs.library_log("juniper", "a").replace(", manual_mip_bias=0;", ";")
        out = cs.by_id(logcheck.source_conditions(logcheck.parse_log(log), "larp-generic", presets.load_preset("a"), run,
                                                  "JUNIPER"))
        self.assertEqual(out["conditions.settings"]["status"], "pass")
        out = cs.by_id(conditions("alder", log.replace("JUNIPER_", "LARP_")))
        self.assertEqual(out["conditions.settings"]["status"], "fail")

    def test_a_key_the_runner_does_not_know_is_no_refusal_and_a_refused_value_is(self):
        # The run in which rbench learns that a runner does not know a key: the file still had it, the runner said so
        # and ignored it, and the record counts it as left out (runone._note_ignored_settings). It is judged like the
        # next run, whose file does not have the key and whose log has no such line.
        base = cs.library_log("juniper", "a")
        self.assertIn(", manual_mip_bias=0;", base)
        ignored = ("2026-12-15T06:15:00.700000Z  WARN larp_hle::settings: settings: C:\\x\\settings.ini line 9: "
                   "unknown key `manual_mip_bias`, ignored\n")
        value = ("2026-12-15T06:15:00.700000Z  WARN larp_hle::settings: settings: C:\\x\\settings.ini line 5: "
                 "`reflex` does not take `off`, ignored\n")
        after = base.replace(", manual_mip_bias=0;", ";").rstrip("\n") + "\n"

        def judged(log, dropped):
            run = cs.run_record("juniper", "a")
            run["settings_generic"]["dropped"] = dropped
            return cs.by_id(logcheck.source_conditions(logcheck.parse_log(log), "larp-generic",
                                                       presets.load_preset("a"), run, "JUNIPER"))
        first, following = judged(after + ignored, ["manual_mip_bias"]), judged(after, ["manual_mip_bias"])
        self.assertEqual({name: item["status"] for name, item in first.items()},
                         {name: item["status"] for name, item in following.items()})
        found = first["conditions.no_refused_setting"]
        self.assertEqual((found["status"], found["observed"], found["evidence"]), (
            "pass", "it only ignored what it does not know: manual_mip_bias", " ".join(ignored.split())))
        self.assertEqual(first["conditions.settings"]["status"], "pass")
        # A value it does not take stays a failure, also beside such a key, and the proof is its line.
        for log in (after + value, after + ignored + value):
            found = judged(log, ["manual_mip_bias"])["conditions.no_refused_setting"]
            self.assertEqual((found["status"], found["evidence"]), ("fail", " ".join(value.split())))
        # So does a key that the record does not count as left out.
        found = judged(after + ignored, [])
        self.assertEqual((found["conditions.no_refused_setting"]["status"], found["conditions.settings"]["status"]),
                         ("fail", "fail"))
        self.assertEqual(judged("", [])["conditions.no_refused_setting"]["status"], "unknown")

    def test_a_variable_this_run_set_is_no_override_even_when_the_table_lacks_it(self):
        # First live flight of a generic runner: its settings line named dlss_preset as fixed by <P>_DLSS_PRESET,
        # which the harness itself had set, and the check failed because rbench's table has no such option.
        log = cs.library_log("juniper", "a")
        self.assertIn("(JUNIPER_RESOLUTION)", log)
        named = log.replace("(JUNIPER_RESOLUTION)", "(JUNIPER_RESOLUTION), dlss_preset=K (JUNIPER_DLSS_PRESET)", 1)
        out = cs.by_id(conditions("juniper", named))
        self.assertEqual(out["conditions.environment_overrides"]["status"], "pass",
                         out["conditions.environment_overrides"])
        # A variable this run did not set is still an override, and the finding names it alone.
        foreign = log.replace("(JUNIPER_RESOLUTION)", "(JUNIPER_RESOLUTION), gamma=22 (JUNIPER_GAMMA)", 1)
        found = cs.by_id(conditions("juniper", foreign))["conditions.environment_overrides"]
        self.assertEqual(found["status"], "fail")
        self.assertEqual(found["observed"], "gamma=22 comes from JUNIPER_GAMMA, which this run did not set")
        # Another value than the preset's, and a preset variable the runner does not name, fail as before.
        other = cs.by_id(conditions("juniper", log.replace("resolution=3840x2160 (JUNIPER_RESOLUTION)",
                                                           "resolution=1920x1080 (JUNIPER_RESOLUTION)", 1)))
        self.assertEqual(other["conditions.environment_overrides"]["status"], "fail")
        self.assertIn("resolution=1920x1080, not 3840x2160", other["conditions.environment_overrides"]["observed"])


class NoEvidence(unittest.TestCase):

    def test_an_empty_log_answers_unknown_everywhere(self):
        out = conditions("alder", "")
        self.assertTrue(out)
        statuses = set(item["status"] for item in out if item["id"] != "conditions.environment")
        self.assertEqual(statuses, {"unknown"})

    def test_a_missing_file(self):
        log = logcheck.read_log(os.path.join(cs.HERE, "no-such.log"))
        self.assertIn("cannot be read", log.problem)
        out = logcheck.source_conditions(log, cs.PROFILE, presets.load_preset("a"), cs.run_record("spruce", "a"),
                                         "SPRUCE")
        self.assertIn("cannot be read", cs.by_id(out)["conditions.console"]["evidence"])


class ClockTests(unittest.TestCase):

    def test_two_pairs(self):
        run = cs.run_record("alder", "a")
        clock = logcheck.Clock(run)
        self.assertTrue(clock.usable)
        self.assertEqual(logcheck.format_utc(clock.utc_us(cs.qpc_of(START))), "2026-12-15T06:17:00.000Z")
        self.assertIn("two clock pairs", clock.note)

    def test_one_pair_uses_the_frequency(self):
        run = cs.run_record("alder", "a")
        run["clock_sync"] = run["clock_sync"][:1]
        clock = logcheck.Clock(run)
        self.assertEqual(clock.utc_us(cs.qpc_of(START, 1.5)), logcheck.parse_utc(START) + 1500000)
        self.assertIn("one clock pair", clock.note)

    def test_pairs_that_disagree_with_the_frequency(self):
        run = cs.run_record("alder", "a")
        run["clock_sync"][1]["qpc"] += 10000000
        clock = logcheck.Clock(run)
        self.assertIn("disagree", clock.note)
        self.assertEqual(clock.utc_us(cs.qpc_of(START)), logcheck.parse_utc(START))

    def test_no_pair(self):
        run = cs.run_record("alder", "a")
        run["clock_sync"] = []
        self.assertFalse(logcheck.Clock(run).usable)
        run["clock_sync"] = [{"qpc": 5, "utc": "yesterday"}]
        self.assertFalse(logcheck.Clock(run).usable)

    def test_utc_round_trip(self):
        self.assertEqual(logcheck.format_utc(logcheck.parse_utc("2026-12-15T06:15:00.123456Z")), "2026-12-15T06:15:00.123Z")
        self.assertIsNone(logcheck.parse_utc("2026-12-15 06:15"))

    def test_ticks_is_the_other_direction_of_utc_us(self):
        run = cs.run_record("alder", "a")
        one_pair = dict(run, clock_sync=run["clock_sync"][:1])
        for record, note in ((run, "two clock pairs"), (one_pair, "one clock pair")):
            with self.subTest(note):
                clock = logcheck.Clock(record)
                self.assertIn(note, clock.note)
                for plus in (0.0, 0.000001, 1.5, 60.04, 135.25):
                    ticks = cs.qpc_of(START, plus)                  # on a whole microsecond of the run's clock
                    back = clock.ticks(clock.utc_us(ticks))
                    self.assertIsInstance(back, float)
                    self.assertLess(abs(back - ticks), 1.0, "there and back within one tick")
                    stamp = logcheck.parse_utc(START) + int(round(plus * 1e6))
                    self.assertEqual(clock.utc_us(clock.ticks(stamp)), stamp)
                # A tick between two microseconds comes back to the microsecond utc_us rounded it to.
                ticks = cs.qpc_of(START, 1.5) + 3
                self.assertLess(abs(clock.ticks(clock.utc_us(ticks)) - ticks), cs.QPC_HZ // 1000000)


class Cleanliness(unittest.TestCase):
    """Synthetic logs on the timeline of checks_support: pass 1 from 06:17:00 for 60.04 s, pass 2 from 06:18:15.2."""

    def check(self, text, runner="alder"):
        run = cs.run_record(runner, "a")
        out = logcheck.cleanliness(logcheck.parse_log(text), runner, cs.windows(), logcheck.Clock(run))
        return cs.statuses(out, "pass:1"), cs.statuses(out, "pass:2"), out

    def test_a_clean_log(self):
        first, second, out = self.check(with_lines([]))
        self.assertEqual(set(first.values()) | set(second.values()), {"pass"})
        self.assertEqual(len(out), 8)

    def test_pipelines_being_made(self):
        first, second, _out = self.check(with_lines([(30.5, fps_line(START, 30.5, making=120))]))
        self.assertEqual(first["clean.pipelines"], "fail")
        self.assertEqual(second["clean.pipelines"], "pass")
        first, second, _out = self.check(with_lines([(61.0, fps_line(START, 61.0, making=120))]))
        self.assertEqual(first["clean.pipelines"], "pass")
        self.assertEqual(second["clean.pipelines"], "pass")

    def test_a_draw_waiting_for_its_pipeline(self):
        stall = ("%s  INFO larp_gpu::pipeline::make: pipeline: stall on draw/dispatch ms=102 kind=\"graphics_no_depth\" rts=1"
                 % cs.stamp(START, 20.0))
        first, _second, _out = self.check(with_lines([(20.0, stall)]))
        self.assertEqual(first["clean.pipelines"], "fail")
        early = stall.replace(cs.stamp(START, 20.0), cs.stamp(START, -0.2))
        first, _second, _out = self.check(with_lines([(-0.2, early)]))
        self.assertEqual(first["clean.pipelines"], "pass")

    def test_dropped_draws(self):
        first, _second, _out = self.check(with_lines([(30.5, fps_line(START, 30.5, dropped=12))]))
        self.assertEqual(first["clean.dropped_draws"], "fail")
        # a line 0.8 s after the end counts: its counter covers the last second of the pass
        first, _second, _out = self.check(with_lines([(60.84, fps_line(START, 60.84, dropped=12))]))
        self.assertEqual(first["clean.dropped_draws"], "fail")
        # 1.5 s after the end it describes the time after the pass
        first, second, _out = self.check(with_lines([(61.54, fps_line(START, 61.54, dropped=12))]))
        self.assertEqual(first["clean.dropped_draws"], "pass")
        self.assertEqual(second["clean.dropped_draws"], "pass")

    def test_indirect_executions_warn(self):
        first, _second, _out = self.check(with_lines([(30.5, fps_line(START, 30.5, indirect=3))]))
        self.assertEqual(first["clean.dropped_draws"], "warn")

    def test_hitch_lines(self):
        first, _second, out = self.check(with_lines([(20.0, hitch_line(START, 20.0, 250.0))]))
        self.assertEqual(first["clean.hitches"], "warn")
        self.assertEqual(first["clean.pipelines"], "pass")
        first, _second, _out = self.check(with_lines([(20.0, hitch_line(START, 20.0, 250.0, pso_wait_ms=180.0))]))
        self.assertEqual(first["clean.pipelines"], "fail")
        self.assertEqual(first["clean.hitches"], "warn")
        # a hitch that ended 0.5 s before the start lies outside; one whose interval reaches into the pass counts
        first, _second, _out = self.check(with_lines([(-0.5, hitch_line(START, -0.5, 300.0))]))
        self.assertEqual(first["clean.hitches"], "pass")
        first, _second, _out = self.check(with_lines([(0.2, hitch_line(START, 0.2, 300.0))]))
        self.assertEqual(first["clean.hitches"], "warn")

    def test_the_hitch_format_that_names_the_presents(self):
        line = ("%s  INFO spruce_gpu::pipeline::make: hitch: 478 ms between presents; title threads meanwhile: 461 ms "
                "(summed over threads) on 2 pipelines          not made yet, 2 made by them; host pipelines made "
                "meanwhile: 2 from their blobs, 0 compiled; 0 queued" % cs.stamp(START, 40.0))
        lines = [(plus, fps_line(START, plus, module="spruce_gpu::host")) for plus in range(-30, 150, 5)]
        text = "\n".join(item[1] for item in sorted(lines + [(40.0, line)]))
        first, second, _out = self.check(text, "spruce")
        self.assertEqual(first["clean.pipelines"], "fail")
        self.assertEqual(first["clean.hitches"], "warn")
        self.assertEqual(second["clean.hitches"], "pass")
        quiet = line.replace("461 ms", "0 ms").replace("on 2 pipelines", "on 0 pipelines").replace(
            "2 made by them", "0 made by them").replace("2 from their blobs", "0 from their blobs")
        first, _second, _out = self.check(text.replace(line, quiet), "spruce")
        self.assertEqual(first["clean.pipelines"], "pass")
        self.assertEqual(first["clean.hitches"], "warn")

    def test_exception_reports(self):
        report = "larp: first-chance exception 0xc0000005 at title+0x1d2f30 (read 0x0: unreadable)"
        first, second, out = self.check(with_lines([(27.0, report)]))
        self.assertEqual(first["clean.exceptions"], "fail")
        self.assertEqual(second["clean.exceptions"], "pass")
        first, second, _out = self.check(with_lines([(67.0, report)]))
        self.assertEqual(first["clean.exceptions"], "pass")
        self.assertEqual(second["clean.exceptions"], "pass")
        panic = "birch: panic on thread Some(\"render\"): index out of bounds"
        first, _second, _out = self.check(with_lines([(27.0, panic)]), "birch")
        self.assertEqual(first["clean.exceptions"], "fail")

    def test_a_log_that_stops_inside_a_pass(self):
        text = "\n".join(fps_line(START, plus) for plus in range(-30, 40, 5))
        first, second, _out = self.check(text)
        self.assertEqual(first["clean.hitches"], "unknown")
        self.assertEqual(first["clean.pipelines"], "pass")
        self.assertEqual(set(second.values()), {"unknown"})

    def test_no_clock(self):
        run = cs.run_record("alder", "a")
        run["clock_sync"] = []
        out = logcheck.cleanliness(logcheck.parse_log(with_lines([])), "alder", cs.windows(), logcheck.Clock(run))
        self.assertEqual(set(item["status"] for item in out), {"unknown"})

    def test_warm_lap_passes_are_not_checked(self):
        windows = cs.windows()
        windows[0]["measured"] = False
        run = cs.run_record("alder", "a")
        out = logcheck.cleanliness(logcheck.parse_log(with_lines([])), "alder", windows, logcheck.Clock(run))
        self.assertEqual(set(item["scope"] for item in out), {"pass:2"})

    def test_the_smoke_flights(self):
        for runner in SOURCE:
            with self.subTest(runner=runner):
                log = logcheck.parse_log(cs.fixture_bytes(cs.SMOKE[runner]["name"] + ".log"))
                clock = logcheck.Clock(cs.smoke_run_record(runner))
                out = cs.by_id(logcheck.cleanliness(log, runner, cs.smoke_windows(runner), clock))
                if runner == "spruce":
                    # two hitches in the flight while the title waited on pipelines not made yet (478 and 1132 ms)
                    self.assertEqual(out["clean.pipelines"]["status"], "fail")
                    self.assertIn("2 hitch line(s)", out["clean.pipelines"]["observed"])
                    self.assertEqual(out["clean.hitches"]["status"], "warn")
                    self.assertIn("1132 ms", out["clean.hitches"]["observed"])
                else:
                    self.assertEqual(set(item["status"] for item in out.values()), {"pass"})
                    self.assertIn("12 fps line(s)", out["clean.pipelines"]["observed"])
                self.assertEqual(out["clean.exceptions"]["status"], "pass")
                self.assertEqual(out["clean.dropped_draws"]["status"], "pass")


class Patterns(unittest.TestCase):
    """Formats of the current sources that no fixture shows, written as the sources print them."""

    def test_reflex_through_the_driver(self):
        self.assertEqual(logcheck.RX_REFLEX_DRIVER.search(
            "Reflex: low latency mode on; the update thread sleeps before each game tick for as long as the driver says "
            "boost=true").groups(), ("on", "true"))
        self.assertEqual(logcheck.RX_REFLEX_DRIVER.search("Reflex: low latency mode off").group(1), "off")

    def test_ray_tracing_off_in_each_runner(self):
        for text in ("host ray tracing: LARP_RT=off, rays trace against an empty TLAS",
                     "host ray tracing: BIRCH_RT=off, rays trace against an empty TLAS",
                     "host ray tracing: off (SPRUCE_RAY_TRACING=0)",
                     "host ray tracing: needs tier 1.1 (inline ray queries, the tier-1.1 vertex formats)"):
            self.assertTrue(logcheck.RX_RT_OFF.search("2026-12-15T06:15:01.000000Z  WARN x: " + text), text)

    def test_frame_cap_and_live_rate(self):
        self.assertTrue(logcheck.RX_FRAME_CAP.search(
            "2026-12-15T06:15:01.000000Z  INFO spruce_gpu::frame: frame interval: asked by the title, the clock ticks at "
            "the cap (SPRUCE_FRAME_CAP) asked=16.667ms interval=33.333ms"))
        self.assertEqual(logcheck.RX_LIVE_RATE.search(
            "frame interval: applied live frame_rate setting fps=30 interval=33.333ms").group(1), "30")

    def test_mods(self):
        for text in ("mod loaded mod_name=a path=C:\\m\\a.dll", "mod failed to load mod_name=b path=C:\\m\\b.dll error=126",
                     "mod left to its plugin host mod_name=c path=C:\\m\\c.asi host=C:\\m\\dinput8.dll"):
            self.assertTrue(logcheck.RX_MOD.search(text), text)

    def test_exception_lines_of_each_runner(self):
        for prefix in ("larp", "birch", "spruce"):
            self.assertTrue(logcheck.RX_EXCEPTION.match("%s: first-chance exception 0xc0000005 at title+0x10 (read 0x0: ?)" % prefix))
            self.assertTrue(logcheck.RX_EXCEPTION.match("%s: unhandled exception 0xc0000409 at title+0x10" % prefix))

    def test_colour_codes_are_removed(self):
        log = logcheck.parse_log(cs.fixture_bytes("alder-0.7.4-play.log"))
        self.assertTrue(all("\x1b" not in line.text for line in log.lines))
        self.assertTrue(any(line.utc_us for line in log.lines))


class ReflexSaidAsAState(unittest.TestCase):
    def test_off_through_streamline_is_read(self):
        # Live: "Reflex: off through Streamline; no sleep and no markers limit_us=0" was in the log, and the check
        # answered unknown because it only knew the wording with "mode=".
        line = "2026-01-01T00:00:00.000000Z  INFO larp_gpu::reflex: Reflex: off through Streamline; no sleep and no markers limit_us=0"
        self.assertEqual(logcheck.RX_REFLEX_STATE.search(line).group(1), "off")
        self.assertEqual(logcheck.RX_REFLEX_STATE.search("Reflex: boost through Streamline").group(1), "boost")
        self.assertIsNone(logcheck.RX_REFLEX_STATE.search("Reflex: through Streamline; mode=Off"))
        self.assertEqual(logcheck.REFLEX_MODES["off"], "Off")


class AnotherVersionsWording(unittest.TestCase):
    """Live: a runner that was set up right came out invalid, because its log says the same things in other words."""

    def test_the_resolution_line_proves_the_variable(self):
        text = cs.fixture_text("alder-preset-a.log")
        settings = logcheck.RX_SETTINGS.search(text)
        self.assertIsNotNone(settings.group(6))
        without = text.replace("; fixed by the environment: " + settings.group(6), "")
        self.assertIsNotNone(logcheck.RX_RESOLUTION.search(without))
        found = cs.by_id(conditions("alder", without))["conditions.environment_overrides"]
        self.assertNotIn("resolution is missing", found["observed"])
        silent = logcheck.RX_RESOLUTION.sub("", without)
        found = cs.by_id(conditions("alder", silent))["conditions.environment_overrides"]
        self.assertIn("resolution is missing", found["observed"])

    def test_settings_seeded_by_the_environment_are_read_like_fixed_ones(self):
        text = cs.fixture_text("alder-preset-a.log")
        self.assertIn("; fixed by the environment: ", text)
        seeded = text.replace("; fixed by the environment: ", "; seeded by the environment: ")
        for check in ("conditions.settings", "conditions.environment_overrides"):
            expected, found = (cs.by_id(conditions("alder", log))[check] for log in (text, seeded))
            self.assertEqual((found["status"], found["observed"]), (expected["status"], expected["observed"]))
            self.assertEqual(found["status"], "pass")

    def test_a_swap_chain_line_without_tearing(self):
        line = "swap chain: presenting to a window width=3840 height=2160 format=28 vsync=false"
        self.assertEqual(logcheck.RX_SWAP.search(line).group(1, 2, 3, 4, 5), ("3840", "2160", "28", None, "false"))
        full = "swap chain: presenting to a window width=3840 height=2160 format=28 tearing=true vsync=true"
        self.assertEqual(logcheck.RX_SWAP.search(full).group(4, 5), ("true", "true"))

    def test_streamline_left_out_is_said_with_the_runners_reason(self):
        for line in ("INFO larp: Streamline skipped at startup (FG is off)",
                     "INFO x: Streamline: not loaded, frame generation is off at this start"):
            self.assertIsNotNone(logcheck.RX_STREAMLINE_SKIPPED.search(line), line)
        self.assertIsNone(logcheck.RX_STREAMLINE_SKIPPED.search("INFO x: Streamline: on; proxy"))


def presents_line(utc, plus, longest=46.7, interval=True, module="larp_gpu::host"):
    """The runner's other periodic line; one runner format ends without the time the line covers."""
    return ("%s  INFO %s: times between presents over 150 frames: shortest 30.0 ms, median 33.3, 95th percentile 36.7, "
            "99th 40.0, longest %.1f; change from one to the next: median 0.4 ms, 95th percentile 1.9, largest 4.2%s"
            % (cs.stamp(utc, plus), module, longest, "; total interval 5000000 us" if interval else ""))


def stall_line(utc, plus, ms):
    return ("%s  INFO larp_gpu::pipeline::make: pipeline: stall on draw/dispatch ms=%d kind=\"graphics_no_depth\" rts=1"
            % (cs.stamp(utc, plus), ms))


class TheGamesOwnAccount(unittest.TestCase):
    """read_line, reports and pass_figures: what the game's log says about its frames, read one way for the checks
    of a finished run, for the Advanced page's marks and figures, and for a run as it flies."""

    def us(self, plus):
        return logcheck.parse_utc(START) + int(round(plus * 1e6))

    def test_read_line_agrees_with_the_checks_on_every_constructed_log(self):
        names = sorted(name for name in os.listdir(cs.FIXTURES) if name.endswith(".log"))
        self.assertGreaterEqual(len(names), 14)
        count = {"fps": 0, "presents": 0, "hitch": 0, "stall": 0}
        forms = set()
        for name in names:
            with self.subTest(name):
                raw = cs.fixture_bytes(name).decode("utf-8", "replace")
                log = logcheck.parse_log(raw)
                fps, hitches, stalls, _exceptions = logcheck._events_of(log, None)
                mine = dict((kind, []) for kind in count)
                for text in raw.replace("\r\n", "\n").split("\n"):
                    found = logcheck.read_line(text)
                    if found is not None:
                        mine[found["kind"]].append(found)
                self.assertEqual([(item["utc_us"], item["draws_dropped"], item["being_made"], item["indirect"])
                                  for item in mine["fps"]], [item[:4] for item in fps])
                self.assertEqual([(item["utc_us"], item["ms"], item["shaders"]) for item in mine["hitch"]],
                                 [item[:3] for item in hitches])
                self.assertEqual([(item["utc_us"], item["ms"]) for item in mine["stall"]],
                                 [item[:2] for item in stalls])
                self.assertEqual(len(mine["presents"]), raw.count("times between presents over"))
                forms.update(item["span_us"] is None for item in mine["presents"])
                # reports() is built on read_line: the same entries, without their kind.
                said = logcheck.reports(log)
                for kind, key in (("fps", "reports"), ("hitch", "hitches"), ("stall", "stalls")):
                    self.assertEqual(said[key], [dict((name, value) for name, value in item.items() if name != "kind")
                                                 for item in mine[kind]], key)
                for kind in count:
                    count[kind] += len(mine[kind])
        self.assertTrue(all(count.values()), count)
        self.assertEqual(forms, {True, False}, "the percentile line with and without the time it covers")

    def test_the_percentile_line_in_both_forms(self):
        want = {"kind": "presents", "utc_us": self.us(5.0), "frames": 150, "min_ms": 30.0, "p50_ms": 33.3,
                "p95_ms": 36.7, "p99_ms": 40.0, "max_ms": 46.7, "step_p50_ms": 0.4, "step_p95_ms": 1.9,
                "step_max_ms": 4.2, "span_us": 5000000}
        self.assertEqual(logcheck.read_line(presents_line(START, 5.0)), want)
        self.assertEqual(logcheck.read_line(presents_line(START, 5.0, interval=False)), dict(want, span_us=None))
        self.assertEqual(logcheck.read_line(presents_line(START, 5.0, longest=83.2))["max_ms"], 83.2)
        # Colour codes and the line's end do not matter; a line without a time, or without a cue, says nothing.
        self.assertEqual(logcheck.read_line("\x1b[2m" + presents_line(START, 5.0) + "\x1b[0m\r\n"), want)
        self.assertIsNone(logcheck.read_line(presents_line(START, 5.0).split("  INFO ", 1)[1]))
        self.assertIsNone(logcheck.read_line("%s  INFO larp_gpu::host: swap chain: presenting to a window"
                                             % cs.stamp(START, 5.0)))
        self.assertIsNone(logcheck.read_line("%s  INFO larp: 12 fps, nothing else" % cs.stamp(START, 5.0)))
        self.assertIsNone(logcheck.read_line(""))

    def test_reports_reads_all_six_figures_of_a_report(self):
        report = "larp: first-chance exception 0xc0000005 at title+0x1d2f30 (read 0x0: unreadable)"
        marker = "%s  INFO larp_gpu::host: swap chain: presenting to a window width=3840" % cs.stamp(START, 1.0)
        refused = "%s  WARN larp::input: input script: refused (no pad)" % cs.stamp(START, 2.0)
        other = "%s  WARN larp_gpu::list: indirect execution: dropped (said once)" % cs.stamp(START, 3.0)
        lines = [marker, refused, other,
                 presents_line(START, 30.4999), fps_line(START, 30.5, dropped=12, making=120, indirect=3),
                 hitch_line(START, 31.0, 155.5, pso_wait_ms=20.0), hitch_line(START, 32.0, 83.2),
                 stall_line(START, 33.0, 54), report, fps_line(START, 35.5)]
        said = logcheck.reports(logcheck.parse_log("\n".join(lines) + "\n"))
        self.assertEqual(sorted(said), ["errors", "hitches", "reports", "stalls", "steps", "warnings"])
        self.assertEqual(said["reports"][0], {"utc_us": self.us(30.5), "fps": 43.7, "frame_ms": 22.9, "draws": 2544,
                                              "draws_dropped": 12, "being_made": 120, "indirect": 3})
        self.assertEqual(len(said["reports"]), 2, "the percentile line is no report of its own")
        self.assertEqual(said["hitches"], [{"utc_us": self.us(31.0), "ms": 155.5, "shaders": True},
                                           {"utc_us": self.us(32.0), "ms": 83.2, "shaders": False}])
        self.assertEqual(said["stalls"], [{"utc_us": self.us(33.0), "ms": 54.0}])
        self.assertEqual(said["errors"], [{"before_us": self.us(33.0), "after_us": self.us(35.5), "text": report}])
        self.assertEqual(said["steps"], [{"utc_us": self.us(1.0), "text": "swap chain up", "warning": False},
                                         {"utc_us": self.us(2.0), "text": "WARNING input script refused",
                                          "warning": True}])
        self.assertEqual(said["warnings"], [{"utc_us": self.us(3.0), "text": other.split(" WARN ", 1)[1]}])
        empty = logcheck.reports(logcheck.parse_log(""))
        self.assertEqual(set(len(items) for items in empty.values()), {0})

    def observed(self, out, scope, check_id, pattern):
        """The numbers of one sentence of a clean.* check, or None when the check does not say it."""
        found = re.search(pattern, cs.by_id(out, scope)[check_id]["observed"])
        return tuple(int(value) for value in found.groups()) if found else None

    def test_pass_figures_counts_as_the_checks_do(self):
        being_made = r"(\d+) fps line\(s\) with pipelines being made \(most (\d+)\)"
        clean = r"(\d+) fps line\(s\) in the pass, all with 0 being made"
        waited = r"(\d+) hitch line\(s\) that waited for or made pipelines"
        draws = r"(\d+) draw\(s\) waited for a pipeline \(longest (\d+) ms\)"
        hitches = r"(\d+) hitch line\(s\), longest (\d+) ms"
        clock = logcheck.Clock(cs.run_record("birch", "a"))

        # The constructed log: it begins inside pass 1 (no report of the game there) and covers pass 2.
        log = logcheck.parse_log(cs.fixture_bytes("birch-1.1.0-dropped-draws.log"))
        out = logcheck.cleanliness(log, "birch", cs.windows(), clock)
        first, second = (logcheck.pass_figures(logcheck.reports(log), clock, window) for window in cs.windows())
        self.assertEqual(sorted(first), ["hitch_lines", "hitch_longest_ms", "hitch_shader_lines", "reports",
                                         "shader_most", "shader_reports", "stall_lines", "stall_longest_ms"])
        self.assertEqual(cs.statuses(out, "pass:1")["clean.pipelines"], "unknown")
        self.assertEqual((first["reports"], first["shader_reports"], first["shader_most"]), (0, None, None))
        self.assertEqual((first["hitch_lines"], int(first["hitch_longest_ms"])),
                         self.observed(out, "pass:1", "clean.hitches", hitches))
        self.assertEqual((first["hitch_shader_lines"], first["stall_lines"], first["stall_longest_ms"]),
                         (0, None, None))
        self.assertEqual((second["reports"],), self.observed(out, "pass:2", "clean.pipelines", clean))
        self.assertEqual((second["shader_reports"], second["shader_most"]), (0, 0))
        self.assertEqual(cs.by_id(out, "pass:2")["clean.hitches"]["observed"], "none")
        self.assertEqual((second["hitch_lines"], second["hitch_longest_ms"], second["hitch_shader_lines"]),
                         (0, None, 0))
        self.assertEqual((second["stall_lines"], second["stall_longest_ms"]), (0, None))

        # A log that has every kind of line: in pass 1, around its two ends, and none of them in pass 2.
        text = with_lines([
            (10.5, fps_line(START, 10.5, making=120)), (15.5, fps_line(START, 15.5, making=7)),
            (20.0, hitch_line(START, 20.0, 250.0, pso_wait_ms=180.0)), (25.0, hitch_line(START, 25.0, 90.0)),
            (0.2, hitch_line(START, 0.2, 300.0)),               # began before the pass and ended in it: counts
            (-0.5, hitch_line(START, -0.5, 300.0)),             # ended before the pass
            (40.0, stall_line(START, 40.0, 102)), (41.0, stall_line(START, 41.0, 54)),
            (-0.2, stall_line(START, -0.2, 30)),                # ended before the pass
            (61.0, fps_line(START, 61.0, making=9))])           # after the pass's end
        log = logcheck.parse_log(text)
        out = logcheck.cleanliness(log, "birch", cs.windows(), clock)
        first, second = (logcheck.pass_figures(logcheck.reports(log), clock, window) for window in cs.windows())
        self.assertEqual((first["shader_reports"], first["shader_most"]),
                         self.observed(out, "pass:1", "clean.pipelines", being_made))
        self.assertEqual((first["hitch_shader_lines"],), self.observed(out, "pass:1", "clean.pipelines", waited))
        self.assertEqual((first["stall_lines"], int(first["stall_longest_ms"])),
                         self.observed(out, "pass:1", "clean.pipelines", draws))
        self.assertEqual((first["hitch_lines"], int(first["hitch_longest_ms"])),
                         self.observed(out, "pass:1", "clean.hitches", hitches))
        self.assertEqual((first["reports"], first["shader_reports"], first["shader_most"], first["hitch_lines"],
                          first["hitch_longest_ms"], first["hitch_shader_lines"], first["stall_lines"],
                          first["stall_longest_ms"]), (15, 2, 120, 3, 300.0, 1, 2, 102.0))
        self.assertEqual((second["reports"],), self.observed(out, "pass:2", "clean.pipelines", clean))
        self.assertEqual((second["shader_reports"], second["shader_most"], second["hitch_lines"],
                          second["stall_lines"]), (0, 0, 0, 0))

        # A pass the log does not reach: nobody knows, so nothing is a 0.
        late = dict(cs.windows()[1], start_qpc=cs.qpc_of(START, 600.0), end_qpc=cs.qpc_of(START, 660.0))
        self.assertEqual(logcheck.pass_figures(logcheck.reports(log), clock, late),
                         {"reports": 0, "shader_reports": None, "shader_most": None, "hitch_lines": None,
                          "hitch_longest_ms": None, "hitch_shader_lines": None, "stall_lines": None,
                          "stall_longest_ms": None})

    def test_the_limit_for_a_log_read_beside_a_job(self):
        self.assertEqual(logcheck.QUIET_LOG_BYTES, 1000000)
        self.assertEqual(logcheck.LINE_CUES, (" fps, ", "times between presents", "hitch: ", "stall on draw"))


if __name__ == "__main__":
    unittest.main()
