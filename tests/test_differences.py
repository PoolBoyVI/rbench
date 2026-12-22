# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""What a job's runners will not have in common, said before the start (rbench/differences.py)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import unittest
from unittest import mock

import core_support
from rbench import differences, jobs, mysettings, paths, presets, runners, settings_ini


class Differences(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.programs = {}
        patch = mock.patch.object(differences, "_program", side_effect=lambda cfg, item: self.programs.get(item.name))
        patch.start()
        self.addCleanup(patch.stop)

    def program(self, name, data):
        self.programs[name] = os.path.join(self.work, name + ".exe")
        with open(self.programs[name], "wb") as handle:
            handle.write(data)

    def flown(self, name, number, asked=None, held=None, **status):
        definition = runners.resolve(self.cfg, name, None)
        folder = os.path.join(paths.runs_dir(self.cfg), "2026010%dT000000Z-%s-a" % (number, name))
        os.makedirs(folder)
        run = {"runner": {"name": name}, "build": {"key": definition.build_key}}
        if asked is not None:
            run["streamline"] = {"asked": "always", "variables": asked}
        if held is not None:
            run["weather"] = {"variables": held}
        checks = [{"id": key.replace("_", "."), "status": value} for key, value in status.items()]
        for file, data in (("run.json", run), ("checks.json", {"checks": checks})):
            with open(os.path.join(folder, file), "w", encoding="utf-8") as handle:
                json.dump(data, handle)

    def of(self, *names, **more):
        definitions = [runners.resolve(self.cfg, name, None) for name in names]
        return differences.of_job(self.cfg, definitions, presets.load_preset("a"), **dict({"nvidia": True}, **more))

    def test_nothing_known_says_nothing(self):
        self.assertEqual(self.of("alder", "birch"), [])

    def test_a_missing_setting_is_said_for_every_preset(self):
        known = set(settings_ini.options()) - {"grass_lod"}
        with mock.patch.object(mysettings, "_known_keys", side_effect=lambda cfg, d: known if d.name == "birch"
                               else None):
            plan = jobs.plan(self.cfg, {"runs": ["alder", "birch"], "zones": "1", "preset": "a"}, preflight=False)
        self.assertIsNone(plan["own_settings"])
        self.assertEqual([(item["runner"], item["settings"]) for item in plan["differences"]],
                         [("birch", ["grass_lod"])])
        self.assertIn("keeps its own value", plan["differences"][0]["detail"])

    def test_the_last_flights_decide_about_streamline(self):
        self.flown("alder", 1, conditions_streamline="warn")
        self.flown("alder", 2, conditions_streamline="pass")
        self.flown("birch", 1, conditions_streamline="warn")
        self.flown("birch", 2, conditions_streamline="unknown")
        found = self.of("alder", "birch")
        self.assertEqual([item["id"] for item in found], ["streamline"])
        self.assertEqual((found[0]["with"], found[0]["without"]), (["alder"], ["birch"]))
        self.assertEqual(self.of("alder"), [])

    def test_a_runner_never_flown_is_judged_by_its_program(self):
        self.program("alder", b"..Streamline: on; frames go through it..")
        self.program("birch", b"..Streamline: on;..Streamline: not loaded, frame generation is off at this start..")
        found = self.of("alder", "birch")
        self.assertEqual((found[0]["with"], found[0]["without"]), (["alder"], ["birch"]))
        self.assertNotIn("Advanced", found[0]["detail"])
        self.assertEqual(self.of("alder", "birch", nvidia=False), [])

    def test_the_switch_is_offered_and_settles_it(self):
        prefix = runners.resolve(self.cfg, "birch", None).prefix.encode("ascii")
        self.program("alder", b"..Streamline: on; frames go through it..")
        self.program("birch", b"Streamline: not loaded, frame generation is off (" + prefix + b"_STREAMLINE_LAZY)")
        self.assertIn("birch can load it too: Advanced, Streamline.", self.of("alder", "birch")[0]["detail"])
        self.assertEqual(self.of("alder", "birch", always=True), [])
        # It was asked for and did not come: the run knows better than the program's texts.
        self.flown("birch", 3, asked={"X": "0"}, conditions_streamline="warn")
        self.assertEqual(self.of("alder", "birch", always=True)[0]["without"], ["birch"])

    def test_weather_of_the_last_flight(self):
        self.flown("alder", 1, run_weather="pass")
        self.flown("birch", 1, run_weather="warn")
        found = self.of("alder", "birch")
        self.assertEqual([(item["id"], item["runners"]) for item in found], [("weather", ["birch"])])
        self.assertIn("birch let the weather change in its last flight", found[0]["text"])
        self.flown("birch", 2, run_weather="pass")
        self.assertEqual(self.of("alder", "birch"), [])

    def test_a_flight_before_the_weather_was_held_says_nothing_about_the_next(self):
        name = runners.resolve(self.cfg, "birch", None).prefix + "_WEATHER_FIX"
        self.program("birch", b".." + name.encode("ascii") + b"..")
        self.flown("alder", 1, run_weather="pass")
        self.flown("birch", 1, run_weather="warn")
        self.assertEqual(self.of("alder", "birch"), [])
        # Held, and it changed all the same: that will happen again.
        self.flown("birch", 2, held={name: "0"}, run_weather="warn")
        self.assertEqual([item["id"] for item in self.of("alder", "birch")], ["weather"])

    def test_a_rainy_flight_names_the_runners_without_a_rain_switch(self):
        name = runners.resolve(self.cfg, "alder", None).prefix + "_RAIN_FIX"
        self.program("alder", name.encode("ascii"))
        self.program("birch", b"nothing about rain")
        found = self.of("alder", "birch", flight_weather="rain")
        self.assertEqual([(item["id"], item["runners"]) for item in found], [("rain", ["birch"])])
        self.assertEqual([item["id"] for item in self.of("birch", flight_weather="rain")], ["rain"])
        self.assertEqual(self.of("alder", flight_weather="rain"), [])
        for other in (None, "fog", "overcast"):
            self.assertEqual(self.of("alder", "birch", flight_weather=other), [])

    def test_settings_that_switch_the_rain_off(self):
        preset = presets.load_preset("a")
        preset = dict(preset, settings=dict(preset.get("settings") or {}, rain_fix="off"))
        definitions = [runners.resolve(self.cfg, "alder", None)]
        found = differences.of_job(self.cfg, definitions, preset, own_preset=True, flight_weather="rain")
        self.assertIn("switch falling rain off", found[-1]["text"])
        self.assertFalse([item for item in differences.of_job(self.cfg, definitions, preset, own_preset=True)
                          if item["id"] == "rain"])


if __name__ == "__main__":
    unittest.main()
