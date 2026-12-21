# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""A benchmark with the graphics settings of a runner's main save."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import unittest
from unittest import mock

import core_support
from rbench import jobs, mysettings, playthrough, presets, report, settings_ini


class Build(unittest.TestCase):
    def test_every_upscaler_and_mode_gives_a_valid_preset(self):
        table = settings_ini.options()
        for upscaler in (None,) + table["upscaler"].values:
            for mode in (None,) + table["upscaler_mode"].values:
                own = {key: value for key, value in (("upscaler", upscaler), ("upscaler_mode", mode), ("taa", "2"))
                       if value}
                for fallback in ("a", "b"):
                    preset, _kept = mysettings.build(own, fallback)
                    preset.update(title="t", notes=[])
                    presets.validate(preset, preset["name"])
                    self.assertEqual("DLSS_PRESET" in preset["env"], preset["settings"]["upscaler"] == "dlss")
                    self.assertEqual(preset["expect"]["title_settings"]["taa"], "2")
                    self.assertLessEqual(len(preset["name"]), 12)       # paths.SAMPLE_RUN_NAME's preset part

    def test_what_a_benchmark_needs_is_kept_and_said(self):
        preset, kept = mysettings.build({"frame_generation": "2x", "frame_rate": "30", "hdr": "on", "first_person": "off",
                                         "lod_scale": "2"}, "a")
        self.assertEqual(kept, {"frame_generation": "off", "frame_rate": "60", "hdr": "default"})
        self.assertEqual((preset["settings"]["frame_generation"], preset["settings"]["lod_scale"]), ("off", "2"))
        self.assertNotIn("hdr", preset["settings"])


class FromAMainSave(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        playthrough.begin(self.cfg, "alder", "new")

    def settings(self, text):
        path = mysettings.settings_file(self.cfg, "alder")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)

    def test_reading_the_runners_file(self):
        self.settings("; x\n[picture]\nupscaler = dlss ; note\nupscaler_mode = Balanced\ntaa = default\nlod_scale = 77\n"
                      "nobody_knows = 1\nresolution = 1280x720\n")
        self.assertEqual(mysettings.read(mysettings.settings_file(self.cfg, "alder")),
                         {"upscaler": "dlss", "upscaler_mode": "balanced"})

    def test_same_settings_same_name_and_later_changes_make_another(self):
        self.settings("lod_scale = 2\n")
        first = mysettings.make(self.cfg, "alder", "a")
        self.assertEqual(mysettings.make(self.cfg, "alder", "a")["name"], first["name"])
        self.settings("lod_scale = 4\n")
        second = mysettings.make(self.cfg, "alder", "a")
        self.assertNotEqual(second["name"], first["name"])
        self.assertEqual(presets.load_own(self.cfg, first["name"])["settings"]["lod_scale"], "2")
        self.assertEqual(mysettings.available(self.cfg), [{"runner": "alder", "count": 1}])

    def test_nothing_set_says_what_to_do(self):
        for text in (None, "taa = default\n", "frame_rate = 30\n"):
            if text:
                self.settings(text)
            with self.assertRaisesRegex(mysettings.NoSettings, "press Play"):
                mysettings.make(self.cfg, "alder", "a")

    def test_a_plan_uses_them_for_every_runner_and_names_what_one_does_not_take(self):
        self.settings("lod_scale = 2\n")
        request = {"runs": ["alder", "birch"], "zones": "1", "repeats": 1, "settings_from": "alder"}
        with mock.patch.object(mysettings, "_known_keys", side_effect=lambda cfg, d: None if d.name == "alder" else
                               set(settings_ini.options()) - {"lod_scale"}):
            plan = jobs.plan(self.cfg, request, preflight=False)
        self.assertEqual({run["preset"] for run in plan["runs"]}, {plan["preset"]})
        self.assertEqual(plan["own_settings"]["own"], {"lod_scale": "2"})
        self.assertEqual([(item["runner"], item["settings"]) for item in plan["differences"]],
                         [("birch", ["lod_scale"])])
        with self.assertRaises(jobs.UsageError):
            jobs.plan(self.cfg, dict(request, preset="a"), preflight=False)

    def test_a_run_keeps_the_whole_preset_and_what_was_left_out_separates_it(self):
        self.settings("lod_scale = 2\n")
        preset = presets.load_own(self.cfg, mysettings.make(self.cfg, "alder", "a")["name"])
        whole = {key: value for key, value in preset.items() if key not in presets.RECORD_KEYS}
        record = json.loads(json.dumps({"name": preset["name"], "sha256": preset["sha256"],
                                        "content_sha256": preset["content_sha256"], "definition": whole}))
        self.assertEqual(presets.of_run(record)["settings"]["lod_scale"], "2")
        record["definition"]["settings"]["lod_scale"] = "4"
        with self.assertRaises(presets.PresetError):
            presets.of_run(record)
        record["definition"]["settings"]["lod_scale"] = "2"
        full = report.comparability_key({"preset": record}, {})
        less = report.comparability_key({"preset": record, "settings_generic": {"dropped": ["lod_scale"]}}, {})
        given = report.comparability_key({"preset": record, "settings_generic": {
            "dropped": ["display_mode"], "variables": {"LARP_DISPLAY_MODE": "borderless"}}}, {})
        self.assertIn("preset", report._blocking_differences(full, less))
        self.assertEqual(full["preset"], given["preset"])
        self.assertIn("your settings from", report._preset_words({"preset": record})[0])


if __name__ == "__main__":
    unittest.main()
