import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import copy
import hashlib
import shutil
import tempfile
import unittest
from unittest import mock

from rbench import presets, settings_ini


class LoadPresets(unittest.TestCase):

    def test_the_presets_load_with_their_hash(self):
        self.assertEqual(presets.list_presets(), ["a", "a-taa1", "b", "settings-probe"])
        for name in ("a", "a-taa1", "b", "settings-probe"):
            preset = presets.load_preset(name)
            with open(os.path.join(presets.presets_dir(), name + ".json"), "rb") as handle:
                self.assertEqual(preset["sha256"], hashlib.sha256(handle.read()).hexdigest())
            self.assertEqual(preset["name"], name)
            self.assertTrue(preset["notes"])

    def test_preset_a_states_the_conditions_of_the_specification(self):
        expect = presets.load_preset("a")["expect"]
        self.assertEqual((expect["output"], expect["render"], expect["upscaler"], expect["upscaler_mode"],
                          expect["dlss_preset"], expect["frame_generation"], expect["frame_rate"], expect["console"],
                          expect["reflex"], expect["ray_tracing"]),
                         ("3840x2160", "2560x1440", "dlss", "quality", "K", "off", 60, "series-x", "off", "on"))

    def test_preset_a_taa1_is_preset_a_with_the_temporal_aa_field_at_1(self):
        # Review finding F6: Kelvaroq's engine gives the title's temporal AA field 1, the source runners leave 2.
        a, taa1 = presets.load_preset("a"), presets.load_preset("a-taa1")
        self.assertEqual(taa1["settings"], dict(a["settings"], taa="1"))
        self.assertEqual(taa1["env"], a["env"])
        self.assertEqual(taa1["runners"], a["runners"])
        self.assertEqual(taa1["kelvaroq"]["set"], dict(a["kelvaroq"]["set"], taa="1"))
        self.assertIsNone(taa1["kelvaroq"]["profile"])
        self.assertEqual(taa1["expect"], dict(a["expect"], title_settings=dict(a["expect"]["title_settings"], taa="1")))
        for runner in ("vodka", "kovak", "yotikz"):
            self.assertEqual(presets.runner_expect(taa1, runner)["title_settings"]["taa"], "1")

    def test_the_settings_probe_leaves_the_frame_rate_to_the_launch(self):
        # For the settings-file experiment: nothing of ours may overwrite what the game's settings file holds.
        a, probe = presets.load_preset("a"), presets.load_preset("settings-probe")
        self.assertNotIn("frame_rate", probe["settings"])
        for key in a["expect"]["title_settings"]:
            self.assertNotIn(key, probe["settings"])
        self.assertNotIn("title_settings", probe["expect"])
        self.assertEqual(presets.runner_env(probe, "vodka")["LARP_FRAME_RATE"], "60")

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
        self.assertIn("unknown keys: colour", self.problems(lambda p: p["runners"]["yotikz"].update(colour=1)))
        self.assertIn("only vodka, kovak, yotikz", self.problems(lambda p: p["runners"].update(kelvaroq={})))
        self.assertIn("without the runner's prefix", self.problems(lambda p: p["env"].update(LARP_RESOLUTION="1")))
        self.assertIn("belongs to the harness", self.problems(lambda p: p["env"].update(DATA_DIR="C:\\x")))
        self.assertIn("in capitals", self.problems(lambda p: p["env"].update(resolution="1")))
        self.assertIn("has no option", self.problems(lambda p: p["settings"].update(frame_cap="60")))
        self.assertIn("`expect.frame_rate`", self.problems(lambda p: p["expect"].update(frame_rate="60")))
        self.assertIn("`expect.output`", self.problems(lambda p: p["expect"].update(output="4k")))
        self.assertIn("differ", self.problems(lambda p: p["expect"].update(console="series-s")))
        self.assertIn("title_settings", self.problems(lambda p: p["expect"].update(title_settings=["grass_lod"])))
        self.assertIn("title_settings", self.problems(
            lambda p: p["kelvaroq"]["expect"].update(title_settings={"grass_lod": None})))

    def test_title_settings_may_be_named(self):
        preset = copy.deepcopy(self.preset)
        preset["expect"]["title_settings"] = {"advancedGraphics/grassLod": "1.0", "vehicle_hd_count": 2}
        preset["runners"]["yotikz"]["expect"] = {"title_settings": {"grass_lod": "1"}}
        presets.validate(preset, "a")


class Environment(unittest.TestCase):

    def test_runner_variables(self):
        a = presets.load_preset("a")
        self.assertEqual(presets.runner_env(a, "vodka"), {"LARP_RESOLUTION": "3840x2160", "LARP_DLSS_PRESET": "K"})
        self.assertEqual(presets.runner_env(a, "kovak"), {"KOVAK_RESOLUTION": "3840x2160", "KOVAK_DLSS_PRESET": "K"})
        self.assertEqual(presets.runner_env(a, "yotikz"), {"YOTIKZ_RESOLUTION": "3840x2160", "YOTIKZ_DLSS_PRESET": "K",
                                                           "YOTIKZ_FULLSCREEN": "1"})
        self.assertEqual(presets.runner_env(a, "kelvaroq"), {})
        b = presets.load_preset("b")
        self.assertEqual(presets.runner_env(b, "vodka"), {"LARP_RESOLUTION": "3840x2160"})

    def test_env_remove(self):
        a = presets.load_preset("a")
        a["runners"]["kovak"] = {"env_remove": ["DLSS_PRESET"]}
        self.assertEqual(presets.runner_env(a, "kovak"), {"KOVAK_RESOLUTION": "3840x2160"})

    def test_harness_and_forbidden_variables(self):
        self.assertIn("LARP_DATA_DIR", presets.harness_variables("vodka"))
        self.assertIn("YOTIKZ_INPUT_SCRIPT", presets.harness_variables("yotikz"))
        self.assertIn("KOVAK_FRAME_RATE", presets.forbidden_variables("kovak"))
        self.assertIn("YOTIKZ_FRAME_CAP", presets.forbidden_variables("yotikz"))
        self.assertNotIn("YOTIKZ_ULTRAWIDE", presets.forbidden_variables("yotikz"))
        self.assertEqual(presets.forbidden_prefixes()[:3], ("LARP_", "KOVAK_", "YOTIKZ_"))
        with self.assertRaises(presets.PresetError):
            presets.harness_variables("kelvaroq")

    def test_environment_findings(self):
        a = presets.load_preset("a")
        good = dict(presets.runner_env(a, "kovak"))
        good.update({"KOVAK_DATA_DIR": "C:\\r\\data", "KOVAK_CACHE_DIR": "D:\\cache\\kovak", "BENCHMARK_PASS_COUNT": "6",
                     "RBENCH_PROXY": "1", "PATH": "C:\\Windows"})
        self.assertEqual(presets.check_environment(a, "kovak", good), [])
        cases = [
            ({"KOVAK_DLSS_PRESET": None}, "fail", "KOVAK_DLSS_PRESET is not set"),
            ({"KOVAK_RESOLUTION": "2560x1440"}, "fail", "KOVAK_RESOLUTION is 2560x1440"),
            ({"KOVAK_REFLEX": "on"}, "fail", "changes the conditions"),
            ({"KOVAK_LOG": "debug"}, "warn", "the preset does not name it"),
            ({"LARP_UPSCALER": "off"}, "fail", "Kovak reads LARP_ names"),
            ({"YOTIKZ_FULLSCREEN": "1"}, "warn", "belongs to another runner"),
        ]
        for change, level, text in cases:
            with self.subTest(change=change):
                env = dict(good)
                for name, value in change.items():
                    if value is None:
                        env.pop(name)
                    else:
                        env[name] = value
                findings = presets.environment_findings(a, "kovak", env)
                self.assertEqual(len(findings), 1, findings)
                self.assertEqual(findings[0][0], level)
                self.assertIn(text, findings[0][1])

    def test_larp_names_in_vodka_are_its_own(self):
        a = presets.load_preset("a")
        env = dict(presets.runner_env(a, "vodka"), LARP_UPSCALER="off")
        self.assertEqual(presets.environment_findings(a, "vodka", env)[0][0], "fail")


class ExpectAndPlan(unittest.TestCase):

    def test_runner_expect_overrides(self):
        a = presets.load_preset("a")
        self.assertEqual(presets.runner_expect(a, "kelvaroq")["frame_rate_cap"], 60)
        self.assertNotIn("frame_rate_cap", presets.runner_expect(a, "vodka"))
        a["runners"]["yotikz"]["expect"] = {"dlss_preset": "M"}
        self.assertEqual(presets.runner_expect(a, "yotikz")["dlss_preset"], "M")
        self.assertEqual(presets.runner_expect(a, "vodka")["dlss_preset"], "K")

    def test_kelvaroq_plan(self):
        plan = presets.kelvaroq_plan(presets.load_preset("a"))
        self.assertEqual(plan["console"], "series-x")
        self.assertIsNone(plan["profile"])
        self.assertEqual(plan["set"]["upscaler_mode"], "quality")
        self.assertEqual(plan["set"]["frame_rate_cap"], "60")
        self.assertEqual(presets.kelvaroq_plan(presets.load_preset("b"))["set"]["frame_rate_cap"], "unlocked")

    def test_settings_of_each_runner(self):
        a = presets.load_preset("a")
        self.assertIn("display_mode", settings_ini.runner_settings(a, "vodka"))
        self.assertNotIn("display_mode", settings_ini.runner_settings(a, "yotikz"))
        self.assertEqual(settings_ini.runner_settings(a, "kovak")["upscaler_mode"], "quality")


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
