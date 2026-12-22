# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The weather of a flight: the one a job asks for, and the runners' own switches rbench sets for it (rbench/weather.py)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import re
import unittest

import checks_support as cs
import core_support
from rbench import checks_api, jobs, logcheck, paths, presets, report, route, runners, weather

SWITCH = {"LARP_WEATHER_FIX": "0"}
RAIN = {"LARP_WEATHER_FIX": "0", "LARP_RAIN_FIX": "1"}
AM_SUNNY = 1475689573               # what the game showed for "sunny" in a real flight


class Switch(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.exe = os.path.join(self.work, "x.exe")

    def test_only_the_runners_own_switch_is_set(self):
        with open(self.exe, "wb") as handle:
            handle.write(b"..LARP_WEATHER_FIX..")
        self.assertEqual(weather.switches(self.exe, "LARP"), SWITCH)
        self.assertEqual(weather.switches(self.exe, "BIRCH"), {})
        self.assertEqual(weather.switches(os.path.join(self.work, "none.exe"), "LARP"), {})
        self.assertEqual(weather.switches(None, "LARP"), {})

    def test_the_rain_switch_is_set_for_a_rainy_flight_only(self):
        with open(self.exe, "wb") as handle:
            handle.write(b"..LARP_WEATHER_FIX..LARP_RAIN_FIX..")
        self.assertEqual(weather.switches(self.exe, "LARP", "rain"), RAIN)
        for choice in (None, "sunny", "overcast", "fog"):
            self.assertEqual(weather.switches(self.exe, "LARP", choice), SWITCH)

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


class Choice(unittest.TestCase):
    def setUp(self):
        self.route = route.load_route(runners.ROUTE_NAME)

    def test_the_hashes_are_the_games(self):
        self.assertEqual([weather.name_hash(name) for name in ("sunny", "overcast", "fog", "rain")],
                         [0x614A1F91, 0xBB898D2D, 0xD61BDE01, 0x54A69840])
        self.assertEqual(weather.name_hash("AM_Sunny"), AM_SUNNY)
        self.assertEqual(weather.name_of(AM_SUNNY), "am_sunny (1475689573)")
        self.assertEqual(weather.name_of(5), "5")
        self.assertEqual([weather.shows("sunny", AM_SUNNY), weather.shows("rain", AM_SUNNY), weather.shows("rain", 5)],
                         [True, False, None])
        for choice in weather.CHOICES:
            self.assertTrue(weather.shows(choice, weather.name_hash(choice)), choice)

    def test_another_weather_is_another_flight_and_nothing_else_changes(self):
        prints = {route.fingerprint(self.route, None, True)}
        for choice in weather.CHOICES[1:]:
            changed = weather.applied(self.route, choice)
            prints.add(route.fingerprint(changed, None, True))
            for old, new in zip(self.route["zones"], changed["zones"]):
                self.assertEqual(new["settings"]["FLIGHT_WEATHER"], str(weather.name_hash(choice)))
                keep = lambda zone: {key: value for key, value in zone["settings"].items() if "WEATHER" not in key}
                self.assertEqual(keep(old), keep(new))
                self.assertEqual((old["duration_s"], old.get("path")), (new["duration_s"], new.get("path")))
        self.assertEqual(len(prints), len(weather.CHOICES))
        self.assertEqual({zone["settings"]["FLIGHT_WEATHER"] for zone in self.route["zones"]}, {str(0x614A1F91)})

    def test_the_routes_own_weather_is_no_choice(self):
        self.assertIs(weather.applied(self.route, None), self.route)
        self.assertIs(weather.applied(self.route, "sunny"), self.route)
        with self.assertRaises(ValueError):
            weather.applied(self.route, "snow")

    def test_the_page_offers_the_same_weathers(self):
        with open(os.path.join(paths.app_root(), "rbench", "web", "app.js"), encoding="utf-8") as handle:
            line = re.search(r"RB\.WEATHERS = (\[.*\]);", handle.read()).group(1)
        self.assertEqual(tuple(name for name, _title in json.loads(line)), weather.CHOICES)
        self.assertEqual(weather.CHOICES[0], weather.own_of(self.route))


class Job(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)

    def test_the_choice_travels_only_when_made(self):
        self.assertNotIn("weather", jobs.normalize(self.cfg, {"runs": ["alder"]}))
        self.assertNotIn("weather", jobs.normalize(self.cfg, {"runs": ["alder"], "weather": None}))
        self.assertEqual(jobs.normalize(self.cfg, {"runs": ["alder"], "weather": "fog"})["weather"], "fog")
        for wrong in ("snow", "", 3, ["rain"]):
            with self.assertRaises(jobs.UsageError):
                jobs.normalize(self.cfg, {"runs": ["alder"], "weather": wrong})

    def test_the_plan_names_it_and_takes_as_long(self):
        ask = {"runs": ["alder"], "zones": "1", "preset": "a", "repeats": 1}
        plain = jobs.plan(self.cfg, ask, preflight=False)
        rain = jobs.plan(self.cfg, dict(ask, weather="rain"), preflight=False)
        self.assertEqual([plain["runs"][0]["weather"], rain["runs"][0]["weather"]], [None, "rain"])
        self.assertEqual(plain["estimate_s"], rain["estimate_s"])
        self.assertIsNone(jobs.plan(self.cfg, dict(ask, weather="sunny"), preflight=False)["runs"][0]["weather"])


class Results(unittest.TestCase):
    def folder(self, *hashes):
        root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, root)
        names = [("phase", "flight"), ("checkpoint", "quarter"), ("finish", "flyover")]
        with open(os.path.join(root, "scenario.jsonl"), "w", encoding="utf-8") as handle:
            for (event, name), value in zip(names, hashes):
                handle.write(json.dumps({"event": event, "name": name, "weather_hash": value}) + "\n")
        return root

    def run_in(self, choice, variables):
        return {"route": {"name": "r", "fingerprint": choice * 12, "weather": choice}, "weather": {"variables": variables}}

    def test_only_the_same_weather_is_ranked_together(self):
        rain = weather.name_hash("am_rain")
        flown = self.folder(rain, rain, rain)
        wet = report.comparability_key(self.run_in("rain", RAIN), {}, None, flown)
        self.assertTrue(wet["route"].startswith("r, rain (fingerprint "), wet["route"])
        self.assertEqual(wet["weather"], "rain for the whole flight, falling rain switched on")
        # The same flight in a runner that cannot be told to draw the drops is another scene.
        dry = report.comparability_key(self.run_in("rain", SWITCH), {}, None, flown)
        self.assertEqual(report._blocking_differences(wet, dry), ["weather"])
        fog = report.comparability_key(self.run_in("fog", SWITCH), {}, None, flown)
        self.assertEqual(report._blocking_differences(wet, fog), ["route", "weather"])
        # The route's own weather reads as in every earlier run.
        own = {"route": {"name": "r", "fingerprint": "f"}, "weather": {"variables": SWITCH}}
        self.assertEqual(report.comparability_key(own, {}, None, flown)["weather"], "as the route sets it")

    def test_the_checks_say_what_the_game_showed(self):
        def found(run, *hashes, log=None):
            return {item["id"]: item["status"] for item in checks_api._weather_entries(self.folder(*hashes), run, log)}

        rain, line = weather.name_hash("am_heavyrain_su"), "... INFO x::rain: " + weather.RAIN_FALLS + " prev=8"
        run = self.run_in("rain", RAIN)
        self.assertEqual(found(run, rain, rain, rain, log="a\n" + line),
                         {"run.weather": "pass", "run.weather_asked": "pass", "run.rain": "pass"})
        self.assertEqual(found(run, AM_SUNNY, AM_SUNNY, AM_SUNNY),
                         {"run.weather": "pass", "run.weather_asked": "warn", "run.rain": "unknown"})
        self.assertEqual(found(run, 5, 5, 6), {"run.weather": "warn", "run.weather_asked": "unknown", "run.rain": "unknown"})
        self.assertEqual(found(self.run_in("fog", {}), 0xD61BDE01, 0xD61BDE01, 0xD61BDE01),
                         {"run.weather": "pass", "run.weather_asked": "pass"})
        self.assertEqual(found({"weather": {"variables": SWITCH}}, AM_SUNNY, AM_SUNNY, AM_SUNNY), {"run.weather": "pass"})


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

    def test_the_rain_switch_is_allowed_only_where_rbench_set_it(self):
        preset = presets.load_preset("a")
        env = dict(presets.runner_env(preset, "alder", "LARP"), **RAIN)
        self.assertEqual(presets.environment_findings(preset, "alder", env, "LARP", RAIN), [])
        self.assertEqual([level for level, _text in presets.environment_findings(preset, "alder", env, "LARP", SWITCH)],
                         ["fail"])


if __name__ == "__main__":
    unittest.main()
