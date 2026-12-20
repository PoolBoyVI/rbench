# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import copy
import hashlib
import shutil
import tempfile
import unittest
from unittest import mock

from rbench import presets, runners, settings_ini

ALDER, BIRCH, SPRUCE = (runners.get(name) for name in runners.PRACTICE_RUNNERS)
TEQUILA = runners.RunnerDef("tequila", "Tequila", runners.GENERIC, "TEQUILA", "tequila.exe", 1200, 600,
                            "rel-v1.0.0-01234567")
BLOCK = "larp-generic"


class LoadPresets(unittest.TestCase):

    def test_the_presets_load_with_their_hash(self):
        self.assertEqual(presets.list_presets(), ["a", "a-taa1", "b"])
        for name in ("a", "a-taa1", "b"):
            preset = presets.load_preset(name)
            with open(os.path.join(presets.presets_dir(), name + ".json"), "rb") as handle:
                self.assertEqual(preset["sha256"], hashlib.sha256(handle.read()).hexdigest())
            self.assertEqual(preset["name"], name)
            self.assertTrue(preset["notes"])

    def test_the_content_hash_leaves_out_the_wording(self):
        # Review contracts-2: two runs are on the same conditions when their presets set the same things; a note
        # or the title worded anew must not change the comparability key, a value must.
        preset = presets.load_preset("a")
        self.assertEqual(preset["content_sha256"], presets.content_sha256(preset))
        reworded = copy.deepcopy(preset)
        reworded["title"] = "Another title"
        reworded["notes"] = ["Another note."]
        reworded["sha256"] = "00" * 32
        self.assertEqual(presets.content_sha256(reworded), preset["content_sha256"])
        block = copy.deepcopy(preset)
        block["runners"] = {BLOCK: {"env": {"LOG": "1"}}}
        noted = copy.deepcopy(block)
        noted["runners"][BLOCK]["notes"] = ["A note in a block."]
        self.assertEqual(presets.content_sha256(noted), presets.content_sha256(block))
        self.assertNotEqual(presets.content_sha256(block), preset["content_sha256"])
        changed = copy.deepcopy(preset)
        changed["settings"]["frame_rate"] = 30
        self.assertNotEqual(presets.content_sha256(changed), preset["content_sha256"])
        renamed = copy.deepcopy(preset)
        renamed["console"] = "series-s"
        self.assertNotEqual(presets.content_sha256(renamed), preset["content_sha256"])

    def test_a_run_made_with_an_earlier_form_of_a_preset_ranks_with_todays(self):
        for earlier, today in presets.EARLIER_CONTENT.items():
            self.assertEqual(presets.recorded_content({"name": "a", "content_sha256": earlier}), today)
        self.assertEqual({presets.load_preset(name)["content_sha256"] for name in ("a", "b", "a-taa1")},
                         set(presets.EARLIER_CONTENT.values()))
        # The hashes the presets had while they held blocks for single runners.
        for name, earlier in (("a", "4aa59d4d997d833871977ea6a1effe5660a97cb1b57c68781fde5084cd748e50"),
                              ("b", "f5422972fc6040d7a684c74b21d45838fa4f0c26effbdd25c9f841a0b75598ae"),
                              ("a-taa1", "152b5b2ed8f363f90838bba5b4ea1894183c91bd7021b7ddab6237d66a8c4036")):
            self.assertEqual(presets.EARLIER_CONTENT[earlier], presets.load_preset(name)["content_sha256"])
        self.assertFalse(set(presets.EARLIER_CONTENT) & set(presets.EARLIER_CONTENT.values()))

    def test_the_files_of_earlier_releases_map_to_todays_presets(self):
        # The preset files of rbench 0.1.0 (main) set for the runners what today's files set: a run that recorded
        # one of their file hashes ran with what today's file sets.
        main = {"a": "6fafc9e66dc2", "b": "14d72390549f", "a-taa1": "12dcfb03657e"}
        for prefix in main.values():
            self.assertEqual(len([digest for digest in presets.PREVIOUS_FILES if digest.startswith(prefix)]), 1)
        for digest, (name, content) in presets.PREVIOUS_FILES.items():
            current = presets.load_preset(name)
            self.assertEqual(content, current["content_sha256"], name)
            self.assertEqual(presets.recorded_content({"name": name, "sha256": digest}), content)
            self.assertEqual(presets.recorded_content({"name": name, "content_sha256": content}), content)
            self.assertIsNone(presets.recorded_content({"name": "zz-other", "sha256": digest}),
                              "a file hash places a run only under the preset name it belongs to")
        current = presets.load_preset("b")
        self.assertEqual(presets.recorded_content({"name": "b", "sha256": current["sha256"]}, current),
                         current["content_sha256"])
        self.assertEqual(presets.recorded_content({"name": "b", "sha256": "cd" * 32, "content_sha256": "EF" * 32}),
                         "ef" * 32)
        self.assertIsNone(presets.recorded_content({"name": "b", "sha256": "cd" * 32}, current))
        self.assertIsNone(presets.recorded_content(None))

    def test_preset_a_states_the_conditions_of_the_specification(self):
        expect = presets.load_preset("a")["expect"]
        self.assertEqual((expect["output"], expect["render"], expect["upscaler"], expect["upscaler_mode"],
                          expect["dlss_preset"], expect["frame_generation"], expect["frame_rate"], expect["console"],
                          expect["reflex"], expect["ray_tracing"]),
                         ("3840x2160", "2560x1440", "dlss", "quality", "K", "off", 60, "series-x", "off", "on"))

    def test_preset_a_taa1_is_preset_a_with_the_temporal_aa_field_at_1(self):
        a, taa1 = presets.load_preset("a"), presets.load_preset("a-taa1")
        self.assertEqual(taa1["settings"], dict(a["settings"], taa="1"))
        self.assertEqual(taa1["env"], a["env"])
        self.assertNotIn("runners", a)
        self.assertNotIn("runners", taa1)
        self.assertEqual(taa1["expect"], dict(a["expect"], title_settings=dict(a["expect"]["title_settings"], taa="1")))
        for runner in (ALDER, BIRCH, SPRUCE, TEQUILA):
            self.assertEqual(presets.runner_expect(taa1, runner)["title_settings"]["taa"], "1")

    def test_the_presets_name_no_private_notes(self):
        # Design 9.4: the settings probe (an experiment) is gone, and no preset points to notes that are not part
        # of the repository.
        self.assertFalse(os.path.exists(os.path.join(presets.presets_dir(), "settings-probe.json")))
        for name in presets.list_presets():
            text = " ".join(presets.load_preset(name)["notes"])
            self.assertNotIn("notes\\", text)
            self.assertNotIn("first-runs.md", text)

    def test_default_preset_by_graphics_vendor(self):
        self.assertEqual(presets.default_preset_name("nvidia"), "a")
        for vendor in ("amd", "intel", "other", None):
            self.assertEqual(presets.default_preset_name(vendor), "b")

    def test_preset_b_has_no_render_size(self):
        expect = presets.load_preset("b")["expect"]
        self.assertIsNone(expect["render"])
        self.assertEqual(expect["upscaler"], "off")

    def test_bad_names(self):
        for name in ("A", "../a", "", None, "c"):
            with self.assertRaises(presets.PresetError):
                presets.load_preset(name)


class Validation(unittest.TestCase):

    def setUp(self):
        self.preset = presets.load_preset("a")
        del self.preset["sha256"]

    def problems(self, change):
        preset = copy.deepcopy(self.preset)
        change(preset)
        with self.assertRaises(presets.PresetError) as caught:
            presets.validate(preset, "a")
        return str(caught.exception)

    def test_the_files_are_valid(self):
        presets.validate(self.preset, "a")

    def test_each_problem_is_named(self):
        self.assertIn("`name`", self.problems(lambda p: p.update(name="x")))
        self.assertIn("`console`", self.problems(lambda p: p.update(console="xbox")))
        self.assertIn("`notes`", self.problems(lambda p: p.update(notes="text")))
        self.assertIn("unknown keys: colour", self.problems(lambda p: p.update(runners={BLOCK: {"colour": 1}})))
        self.assertIn("the only block here is `runners.larp-generic`",
                      self.problems(lambda p: p.update(runners={"other": {}})))
        self.assertIn("the only block here is `runners.larp-generic`",
                      self.problems(lambda p: p.update(runners={"spruce": {}})))
        self.assertIn("without the runner's prefix", self.problems(lambda p: p["env"].update(LARP_RESOLUTION="1")))
        self.assertIn("belongs to the harness", self.problems(lambda p: p["env"].update(DATA_DIR="C:\\x")))
        self.assertIn("larp-generic option", self.problems(
            lambda p: p.update(runners={BLOCK: {"settings": {"upscaler": "magic"}}})))
        self.assertIn("in capitals", self.problems(lambda p: p["env"].update(resolution="1")))
        self.assertIn("has no option", self.problems(lambda p: p["settings"].update(frame_cap="60")))
        self.assertIn("`expect.frame_rate`", self.problems(lambda p: p["expect"].update(frame_rate="60")))
        self.assertIn("`expect.output`", self.problems(lambda p: p["expect"].update(output="4k")))
        self.assertIn("differ", self.problems(lambda p: p["expect"].update(console="series-s")))
        self.assertIn("title_settings", self.problems(lambda p: p["expect"].update(title_settings=["grass_lod"])))
        self.assertIn("title_settings", self.problems(
            lambda p: p.update(runners={BLOCK: {"expect": {"title_settings": {"grass_lod": None}}}})))

    def test_title_settings_may_be_named(self):
        preset = copy.deepcopy(self.preset)
        preset["expect"]["title_settings"] = {"advancedGraphics/grassLod": "1.0", "vehicle_hd_count": 2}
        preset["runners"] = {BLOCK: {"expect": {"title_settings": {"grass_lod": "1"}}}}
        presets.validate(preset, "a")


class Environment(unittest.TestCase):

    def test_runner_variables(self):
        a = presets.load_preset("a")
        self.assertEqual(presets.runner_env(a, ALDER), {"LARP_RESOLUTION": "3840x2160", "LARP_DLSS_PRESET": "K"})
        self.assertEqual(presets.runner_env(a, BIRCH), {"BIRCH_RESOLUTION": "3840x2160", "BIRCH_DLSS_PRESET": "K"})
        self.assertEqual(presets.runner_env(a, SPRUCE), {"SPRUCE_RESOLUTION": "3840x2160", "SPRUCE_DLSS_PRESET": "K"})
        b = presets.load_preset("b")
        self.assertEqual(presets.runner_env(b, ALDER), {"LARP_RESOLUTION": "3840x2160"})

    def test_the_block_of_a_preset(self):
        a = presets.load_preset("a")
        a["runners"] = {BLOCK: {"env_remove": ["DLSS_PRESET"], "env": {"FULLSCREEN": "1"}}}
        self.assertEqual(presets.runner_env(a, BIRCH), {"BIRCH_RESOLUTION": "3840x2160", "BIRCH_FULLSCREEN": "1"})
        self.assertEqual(presets.runner_env(a, TEQUILA), {"TEQUILA_RESOLUTION": "3840x2160",
                                                          "TEQUILA_FULLSCREEN": "1"})

    def test_harness_and_forbidden_variables(self):
        self.assertIn("LARP_DATA_DIR", presets.harness_variables(ALDER))
        self.assertIn("SPRUCE_INPUT_SCRIPT", presets.harness_variables(SPRUCE))
        self.assertIn("BIRCH_FRAME_RATE", presets.forbidden_variables(BIRCH))
        self.assertIn("SPRUCE_FRAME_CAP", presets.forbidden_variables(SPRUCE))
        self.assertEqual([name[len("SPRUCE_"):] for name in presets.forbidden_variables(SPRUCE)],
                         [name[len("LARP_"):] for name in presets.forbidden_variables(ALDER)])
        self.assertEqual(presets.forbidden_prefixes()[:3], ("LARP_", "BIRCH_", "SPRUCE_"))
        with self.assertRaises(presets.PresetError):
            presets.harness_variables("other")
        self.assertIn("OTHER_DATA_DIR", presets.harness_variables("other", "OTHER"))

    def test_environment_findings(self):
        a = presets.load_preset("a")
        good = dict(presets.runner_env(a, BIRCH))
        good.update({"BIRCH_DATA_DIR": "C:\\r\\data", "BIRCH_CACHE_DIR": "D:\\cache\\birch", "BENCHMARK_PASS_COUNT": "6",
                     "RBENCH_PROXY": "1", "PATH": "C:\\Windows"})
        self.assertEqual(presets.check_environment(a, BIRCH, good), [])
        cases = [
            ({"BIRCH_DLSS_PRESET": None}, "fail", "BIRCH_DLSS_PRESET is not set"),
            ({"BIRCH_RESOLUTION": "2560x1440"}, "fail", "BIRCH_RESOLUTION is 2560x1440"),
            ({"BIRCH_REFLEX": "on"}, "fail", "changes the conditions"),
            ({"BIRCH_LOG": "debug"}, "warn", "the preset does not name it"),
            ({"LARP_UPSCALER": "off"}, "warn", "belongs to another runner"),
            ({"SPRUCE_FULLSCREEN": "1"}, "warn", "belongs to another runner"),
        ]
        for change, level, text in cases:
            with self.subTest(change=change):
                env = dict(good)
                for name, value in change.items():
                    if value is None:
                        env.pop(name)
                    else:
                        env[name] = value
                findings = presets.environment_findings(a, BIRCH, env)
                self.assertEqual(len(findings), 1, findings)
                self.assertEqual(findings[0][0], level)
                self.assertIn(text, findings[0][1])

    def test_a_runner_gets_the_presets_variables_with_its_own_prefix(self):
        # Design 7.3.3: "tequila" (prefix TEQUILA) gets the preset's variables with its own prefix and every
        # forbidden suffix.
        a = presets.load_preset("a")
        mine = runners.RunnerDef("my-alder", "alder (my fork)", runners.GENERIC, "LARP", "alder.exe",
                                 1200, 600, "exe-0123456789ab")
        self.assertEqual(presets.runner_env(a, mine), presets.runner_env(a, ALDER))
        self.assertEqual(presets.runner_env(a, TEQUILA), {"TEQUILA_RESOLUTION": "3840x2160",
                                                          "TEQUILA_DLSS_PRESET": "K"})
        self.assertEqual(presets.runner_env(a, "larp-generic", "TEQUILA"), presets.runner_env(a, TEQUILA))
        self.assertIn("TEQUILA_DATA_DIR", presets.harness_variables(TEQUILA))
        forbidden = presets.forbidden_variables(TEQUILA)
        for suffix in ("FRAME_RATE", "PROFILE", "FRAME_CAP", "RAIN_FIX"):
            self.assertIn("TEQUILA_" + suffix, forbidden)
        self.assertEqual(len(forbidden), len(runners.FORBIDDEN_SUFFIXES))
        env = dict(presets.runner_env(a, TEQUILA), TEQUILA_DATA_DIR="C:\\r\\data")
        self.assertEqual(presets.check_environment(a, TEQUILA, env), [])
        findings = presets.environment_findings(a, TEQUILA, dict(env, TEQUILA_REFLEX="on", TEQUILA_LOG="debug"))
        self.assertEqual(sorted(level for level, _ in findings), ["fail", "warn"])
        self.assertEqual(presets.runner_expect(a, TEQUILA), presets.runner_expect(a, ALDER))
        self.assertEqual(presets.forbidden_prefixes(TEQUILA)[-1], "TEQUILA_")
        with self.assertRaises(presets.PresetError):
            presets.runner_env(a, "larp-generic")

    def test_a_forbidden_variable_of_the_runners_own_prefix_fails(self):
        a = presets.load_preset("a")
        env = dict(presets.runner_env(a, ALDER), LARP_UPSCALER="off")
        self.assertEqual(presets.environment_findings(a, ALDER, env)[0][0], "fail")


class Expect(unittest.TestCase):

    def test_runner_expect_overrides(self):
        a = presets.load_preset("a")
        self.assertNotIn("frame_rate_cap", presets.runner_expect(a, ALDER))
        self.assertEqual(presets.runner_expect(a, ALDER)["dlss_preset"], "K")
        a["runners"] = {BLOCK: {"expect": {"dlss_preset": "M"}}}
        self.assertEqual(presets.runner_expect(a, SPRUCE)["dlss_preset"], "M")
        self.assertEqual(presets.runner_expect(a, "larp-generic", "TEQUILA")["dlss_preset"], "M")

    def test_settings_of_each_runner(self):
        a = presets.load_preset("a")
        for runner in (ALDER, BIRCH, SPRUCE, TEQUILA):
            self.assertEqual(settings_ini.runner_settings(a, runner)["display_mode"], "borderless")
            self.assertEqual(settings_ini.runner_settings(a, runner)["upscaler_mode"], "quality")


class PresetFolder(unittest.TestCase):

    def test_a_broken_file_is_named(self):
        folder = tempfile.mkdtemp(prefix="rbench-presets-")
        self.addCleanup(shutil.rmtree, folder, True)
        with open(os.path.join(folder, "x.json"), "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with mock.patch.object(presets, "presets_dir", return_value=folder):
            self.assertEqual(presets.list_presets(), ["x"])
            with self.assertRaises(presets.PresetError) as caught:
                presets.load_preset("x")
            self.assertIn("not valid JSON", str(caught.exception))
            with self.assertRaises(presets.PresetError) as caught:
                presets.load_preset("y")
            self.assertIn("presets here: x", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
