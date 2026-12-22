# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The route's weather: a runner's own weather changes are switched off, by the runner's own switch (rbench/weather.py)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest

import checks_support as cs
import core_support
from rbench import logcheck, presets, route, runners, weather

SWITCH = {"LARP_WEATHER_FIX": "0"}


class Switch(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.exe = os.path.join(self.work, "x.exe")

    def test_only_the_runners_own_switch_is_set(self):
        with open(self.exe, "wb") as handle:
            handle.write(b"..LARP_WEATHER_FIX..")
        self.assertEqual(weather.hold_variables(self.exe, "LARP"), SWITCH)
        self.assertEqual(weather.hold_variables(self.exe, "BIRCH"), {})
        self.assertEqual(weather.hold_variables(os.path.join(self.work, "none.exe"), "LARP"), {})
        self.assertEqual(weather.hold_variables(None, "LARP"), {})

    def test_the_route_sets_a_weather_in_every_pass(self):
        data = route.load_route(runners.ROUTE_NAME)
        block = route.plugin_env(data, route.plan_passes(data, None, False), self.work, save=False)
        self.assertTrue(weather.set_by_route(block))
        without = {name: "0" if name.endswith("_FLIGHT_WEATHER") else value for name, value in block.items()}
        self.assertFalse(weather.set_by_route(without))
        self.assertFalse(weather.set_by_route({"BENCHMARK_P1_FLIGHT_WEATHER_AFTER_HALF": "5"}))

    def test_a_run_without_the_block_says_nothing(self):
        for run in (None, {}, {"weather": None}, {"weather": {"variables": None}}):
            self.assertEqual(weather.variables_of_run(run), {})


class Conditions(unittest.TestCase):
    def test_the_switch_rbench_set_is_no_finding(self):
        preset = presets.load_preset("a")
        env = dict(presets.runner_env(preset, "alder", "LARP"), **SWITCH)
        self.assertTrue(presets.environment_findings(preset, "alder", env, "LARP"))
        run = {"weather": {"variables": SWITCH}}
        self.assertEqual(presets.environment_findings(preset, "alder", env, "LARP", weather.variables_of_run(run)), [])

    def test_a_runner_that_names_it_in_its_settings_line_passes(self):
        text = cs.fixture_text("alder-preset-a.log")
        line = next(line for line in text.splitlines() if "by the environment: " in line)
        log = logcheck.parse_log(text.replace(line, line + ", weather_fix=off (LARP_WEATHER_FIX)"))
        preset = presets.load_preset("a")
        env = dict(presets.runner_env(preset, "alder", "LARP"), **SWITCH)

        def status(run):
            return cs.statuses(logcheck.source_conditions(log, "alder", preset, dict(run, env=env), "LARP"))

        self.assertEqual(status({"weather": {"variables": SWITCH}})["conditions.environment_overrides"], "pass")
        self.assertEqual(status({"weather": {"variables": SWITCH}})["conditions.environment"], "pass")
        self.assertEqual(status({})["conditions.environment_overrides"], "fail")


if __name__ == "__main__":
    unittest.main()
