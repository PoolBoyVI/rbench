# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import copy
import dataclasses
import hashlib
import re
import unittest
from unittest import mock

import core_support
from rbench import route, runners

# The first 16 hex digits of the way-point files' SHA-256 (the full values are in the route file).
PATH_SHA256_PREFIX = {5: "f0812d07b1c8c2e5", 6: "9d9be73d01c19b1d"}
# route.fingerprint of the route as committed before tools/make_route.py regenerated it (first 16 hex digits):
# the regenerated file must keep every one of them, so old and new runs stay comparable (design 7.3.13).
FROZEN_FINGERPRINTS = {
    ("all", False): "bbe68de741183390",
    ("all", True): "d2c51143b1247cdb",
    ("1", False): "2eea8c3ec50e7b7a",
    ("5", True): "6e909af233ceb37b",
    ("2,6", False): "425402a98225c088",
}
WORK = "C:\\work\\runs\\20261215T061500Z-alder-a"      # a constructed run folder
# Two constructed values that stand for the SHA-256 of a staged flight file (no real file has them).
FLIGHT_FILE = hashlib.sha256(b"a constructed flight file").hexdigest()
OTHER_FLIGHT_FILE = hashlib.sha256(b"another constructed flight file").hexdigest()
# route.fingerprint of a flight that starts as a new game with FLIGHT_FILE (first 16 hex digits), frozen when the
# new-game word and its start-up wait were set: a change of either would part every new-game run from the earlier ones.
FROZEN_NEW_GAME_FINGERPRINTS = {
    ("all", False): "7a10d318f2dd63a1",
    ("all", True): "0d1c3742903cbb55",
    ("1", False): "b559040cad36005a",
    ("5", True): "06516e304e5195f2",
    ("2,6", False): "7777c22124c5816a",
}


class RouteFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = route.load_route(runners.ROUTE_NAME)

    def test_shape(self):
        data = self.route
        self.assertEqual(data["name"], "virage-reference")
        self.assertEqual(len(data["sha256"]), 64)
        self.assertEqual(data["format"], "rbench-route")
        self.assertEqual([zone["index"] for zone in data["zones"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual([zone["name"] for zone in data["zones"]],
                         ["island-road", "downtown", "coast", "port-road", "house", "fast-drive"])
        self.assertEqual([zone["duration_s"] for zone in data["zones"]], [60, 60, 60, 51, 46, 172])
        self.assertEqual(sum(zone["duration_s"] for zone in data["zones"]), 449)
        self.assertEqual(data["session"]["flight_s"], 449)
        self.assertEqual([zone["warmup_s"] for zone in data["zones"]], [14.0] * 6)
        self.assertIn("checker", data)

    def test_settings_are_strings_and_paths_match_their_hash(self):
        for zone in self.route["zones"]:
            for key, value in zone["settings"].items():
                self.assertIsInstance(value, str, "%s of zone %d" % (key, zone["index"]))
            self.assertEqual(zone["settings"]["FLIGHT_CAMERA"], "1")
            self.assertNotIn("FLIGHT_PATH", zone["settings"])
            if zone["index"] in PATH_SHA256_PREFIX:
                self.assertTrue(zone["path_sha256"].startswith(PATH_SHA256_PREFIX[zone["index"]]))
                self.assertEqual(hashlib.sha256(zone["path"].encode("ascii")).hexdigest(), zone["path_sha256"])
                self.assertTrue(zone["path"].startswith("seconds,x,y,z,pitch_deg,yaw_deg\n"))
                self.assertNotIn("\r", zone["path"])
                self.assertEqual(zone["position"]["model"], "catmull_rom_path")
            else:
                self.assertIsNone(zone["path"])
                self.assertEqual(zone["position"]["model"], "linear")

    def test_attribution(self):
        attribution = self.route["attribution"]
        self.assertEqual(attribution["source"], "https://github.com/VIrage-bench/VIrage")
        self.assertEqual(attribution["license"], "MIT")
        self.assertEqual(attribution["commit"], "67c564ae59797324b91905f79396ffd505b72144")
        self.assertEqual(attribution["notice"], "routes/LICENSE-VIrage.txt")
        notice = os.path.join(os.path.dirname(self.route["file"]), "LICENSE-VIrage.txt")
        with open(notice, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("MIT License", text)
        self.assertIn(attribution["copyright"], text)
        self.assertEqual(self.route["sources"]["track"]["commit"], attribution["commit"])

    def test_file_is_publishable(self):
        with open(self.route["file"], "rb") as handle:
            data = handle.read()
        text = data.decode("ascii")                     # plain ASCII
        self.assertNotIn("notes_file", text)
        for word in (":\\\\", "Admin" + "istrator", "AppData", "Users\\\\", "20261215-0", "Ge" + "Force", '"fps_mean":'):
            self.assertFalse(word in text, "the route file must not describe one PC or its runs: %r" % word)
        for word in ("dis" + "assembl", "de" + "compil", "run1", "run2", "readback_lag", "tracks_json"):
            self.assertNotIn(word, text.lower(), "the route file must hold no foreign data or analysis: %r" % word)
        self.assertIsNone(re.search(r"\b0x18[0-9A-Fa-f]{7}\b", text), "no code address")
        sixty_four = set(re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", text))
        self.assertEqual(sixty_four, {zone["path_sha256"] for zone in self.route["zones"] if zone["path_sha256"]})
        self.assertNotIn("runs", self.route)
        for zone in self.route["zones"]:
            self.assertNotIn("measured", zone)
            self.assertNotIn("validation", zone)

    def test_a_straight_zone_has_a_start_point_for_a_new_game_too(self):
        # The camera check's model (rbench.camcheck): after a new game a straight zone starts 0.085 m lower.
        for zone in self.route["zones"]:
            position = zone["position"]
            with self.subTest(zone=zone["index"]):
                if position["model"] == "linear":
                    self.assertEqual(position["A_new_game"][:2], position["A"][:2])
                    self.assertAlmostEqual(position["A"][2] - position["A_new_game"][2], 0.085, 9)
                else:
                    self.assertNotIn("A_new_game", position)
        sources = self.route["sources"]
        self.assertEqual((sources["start_readback_dz_m"]["value"], sources["start_readback_dz_new_game_m"]["value"]),
                         (1.027, 0.942))

    def test_the_start_points_are_not_needed_to_fly(self):
        # check_route guards what is flown, not the camera model: a route file from before the new-game start loads.
        older = copy.deepcopy(self.route)
        del older["sources"]["start_readback_dz_new_game_m"]
        for zone in older["zones"]:
            zone["position"].pop("A_new_game", None)
            zone["position"].pop("derivation_new_game", None)
        route.check_route(older)
        route.check_route(self.route)
        for start, flight_file in (("save", None), ("new_game", FLIGHT_FILE)):
            self.assertEqual(route.fingerprint(older, None, True, start, flight_file),
                             route.fingerprint(self.route, None, True, start, flight_file))
            passes = route.plan_passes(self.route, None, False)
            self.assertEqual(route._environment(older, passes, "<run>", start),
                             route._environment(self.route, passes, "<run>", start))

    def test_load_errors(self):
        for name in ("no-such-route", "..\\x", "", "a/b"):
            with self.assertRaises(route.RouteError):
                route.load_route(name)

    def test_check_route_refuses_broken_zones(self):
        route.check_route(self.route)
        cases = []
        broken = copy.deepcopy(self.route)
        broken["zones"][1]["index"] = 5
        cases.append(broken)
        broken = copy.deepcopy(self.route)
        broken["zones"][0]["settings"]["FLIGHT_HOUR"] = 12
        cases.append(broken)
        broken = copy.deepcopy(self.route)
        broken["zones"][0]["duration_s"] = 61
        cases.append(broken)
        broken = copy.deepcopy(self.route)
        broken["zones"][4]["path"] = broken["zones"][4]["path"].replace("0.13,", "0.14,", 1)
        cases.append(broken)
        cases.append({"zones": []})
        for number, case in enumerate(cases):
            with self.subTest(case=number):
                with self.assertRaises(route.RouteError):
                    route.check_route(case)


class StartTest(unittest.TestCase):
    def test_the_table_of_starts(self):
        self.assertEqual(sorted(route.STARTS), ["new_game", "save"])
        self.assertEqual(route.DEFAULT_START, "save")
        save, new_game = route.STARTS["save"], route.STARTS["new_game"]
        self.assertEqual(dataclasses.astuple(save), ("rbench-route-fingerprint-1", 300, 12, False))
        self.assertEqual(dataclasses.astuple(new_game), ("rbench-route-fingerprint-new-game-1", 1800, None, True))
        self.assertEqual((route.FINGERPRINT_SCHEMA, route.STARTUP_TIMEOUT_S, route.STABLE_SECONDS_WITH_SAVE),
                         (save.schema, save.startup_timeout_s, save.stable_seconds))
        self.assertIs(route.start_row("new_game"), new_game)
        # The flight file must not give up before rbench's own start-up deadline does (a first start with cold
        # shaders): then the supervisor ends the run with its own words.
        for profile in runners.PROFILES.values():
            self.assertGreater(new_game.startup_timeout_s, profile.startup_timeout_s)

    def test_another_word_is_refused_everywhere(self):
        data = route.load_route(runners.ROUTE_NAME)
        passes = route.plan_passes(data, [1], False)
        for word in ("new game", "New_Game", "SAVE", "virage", "", None, 1, ("save",)):
            with self.subTest(word=word):
                with self.assertRaises(route.RouteError):
                    route.start_row(word)
                with self.assertRaises(route.RouteError) as caught:
                    route.plugin_env(data, passes, WORK, write=False, start=word)
                # The word is refused for itself, before the folder is looked at.
                self.assertIn("a run starts as one of new_game, save", str(caught.exception))
                with self.assertRaises(route.RouteError):
                    route.fingerprint(data, [1], False, word, FLIGHT_FILE)
                with self.assertRaises(route.RouteError):
                    route.fingerprint(data, [1], False, start=word)


class PlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = route.load_route(runners.ROUTE_NAME)

    def test_all_zones(self):
        passes = route.plan_passes(self.route, None, False)
        self.assertEqual([p["pass"] for p in passes], [1, 2, 3, 4, 5, 6])
        self.assertEqual([p["zone"] for p in passes], [1, 2, 3, 4, 5, 6])
        self.assertTrue(all(p["measured"] for p in passes))
        self.assertEqual(passes[0], {"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": True})

    def test_subset_is_flown_in_route_order(self):
        passes = route.plan_passes(self.route, [5, 2], False)
        self.assertEqual([(p["pass"], p["zone"]) for p in passes], [(1, 2), (2, 5)])

    def test_warm_lap(self):
        passes = route.plan_passes(self.route, [1, 2], True)
        self.assertEqual([(p["pass"], p["zone"], p["measured"]) for p in passes],
                         [(1, 1, False), (2, 2, False), (3, 1, True), (4, 2, True)])

    def test_bad_zones(self):
        for zones in ([0], [7], [1, 1], []):
            with self.subTest(zones=zones):
                with self.assertRaises(route.RouteError):
                    route.plan_passes(self.route, zones, False)

    def test_parse_zones(self):
        self.assertEqual(route.parse_zones("all", self.route), [1, 2, 3, 4, 5, 6])
        self.assertEqual(route.parse_zones(None, self.route), [1, 2, 3, 4, 5, 6])
        self.assertEqual(route.parse_zones("3, 1", self.route), [1, 3])
        for text in ("", "1,,2", "1;2", "0", "7", "2,2", "one", "-1"):
            with self.subTest(text=text):
                with self.assertRaises(route.RouteError):
                    route.parse_zones(text, self.route)


class PluginEnvTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = route.load_route(runners.ROUTE_NAME)

    def setUp(self):
        self.tmp = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.tmp)

    def test_full_route_block(self):
        passes = route.plan_passes(self.route, None, False)
        env = route.plugin_env(self.route, passes, self.tmp)
        self.assertEqual(env["BENCHMARK_PASS_COUNT"], "6")
        self.assertEqual(env["BENCHMARK_RUN_DIR"], self.tmp)
        self.assertEqual(env["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"], "300")
        self.assertEqual(env["BENCHMARK_P1_SCENARIO_SECONDS"], "60")
        self.assertEqual(env["BENCHMARK_P1_FLIGHT_START"], "-6322.322 -6898.066 17.42")
        self.assertEqual(env["BENCHMARK_P1_FLIGHT_STEP_MS"], "50")
        self.assertEqual(env["BENCHMARK_P1_FLIGHT_WEATHER"], "1632247697")       # joaat("sunny")
        self.assertEqual(env["BENCHMARK_P6_FLIGHT_HOUR_CHANGES"], "30000:22;60000:12;90000:22")
        self.assertEqual(env["BENCHMARK_P5_FLIGHT_PATH"], os.path.join(self.tmp, "p5-path.csv"))
        self.assertEqual(env["BENCHMARK_P6_FLIGHT_PATH"], os.path.join(self.tmp, "p6-path.csv"))
        self.assertNotIn("BENCHMARK_P1_FLIGHT_PATH", env)
        self.assertNotIn(route.STABLE_SECONDS_NAME, env)
        self.assertEqual(len(env), 102)
        for name, value in env.items():
            self.assertIsInstance(value, str)
            self.assertTrue(name.startswith("BENCHMARK_"))
        # Only the three global names come without a pass prefix.
        bare = [name for name in env if not name.startswith("BENCHMARK_P") or name == "BENCHMARK_PASS_COUNT"]
        self.assertEqual(sorted(bare), ["BENCHMARK_PASS_COUNT", "BENCHMARK_RUN_DIR",
                                        "BENCHMARK_SCENARIO_STARTUP_TIMEOUT"])
        for forbidden in runners.FORBIDDEN_VARIABLES:
            self.assertNotIn(forbidden, env)
        for number, prefix in PATH_SHA256_PREFIX.items():
            with open(os.path.join(self.tmp, "p%d-path.csv" % number), "rb") as handle:
                self.assertTrue(hashlib.sha256(handle.read()).hexdigest().startswith(prefix))

    def test_save_sets_stable_seconds(self):
        passes = route.plan_passes(self.route, [1], False)
        plain = route.plugin_env(self.route, passes, self.tmp, write=False)
        with_save = route.plugin_env(self.route, passes, self.tmp, write=False, save=True)
        self.assertEqual(with_save["BENCHMARK_STABLE_SECONDS"], "12")
        self.assertNotIn("BENCHMARK_STABLE_SECONDS", plain)
        del with_save["BENCHMARK_STABLE_SECONDS"]
        self.assertEqual(with_save, plain)
        self.assertEqual(self.route["session"]["stable_seconds"], {"default": 3, "with_save": 12})

    def test_a_new_game_differs_only_in_the_start_up_wait(self):
        passes = route.plan_passes(self.route, None, False)
        save_start = route.plugin_env(self.route, passes, self.tmp, write=False)
        self.assertEqual(route.plugin_env(self.route, passes, self.tmp, write=False, start="save"), save_start)
        new_game = route.plugin_env(self.route, passes, self.tmp, start="new_game")
        self.assertEqual(new_game["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"], "1800")
        self.assertEqual(dict(new_game, BENCHMARK_SCENARIO_STARTUP_TIMEOUT="300"), save_start)
        self.assertEqual(len(new_game), 102)
        # What staging the flight file sets is not this block's business, and a new game never waits for a save.
        for name in (route.STABLE_SECONDS_NAME, "VIRAGE_FLIGHT", "BENCHMARK_BOOT_FALLBACK", "BENCHMARK_GAME_EXE"):
            self.assertNotIn(name, new_game)
        for forbidden in runners.FORBIDDEN_VARIABLES:
            self.assertNotIn(forbidden, new_game)
        for number, prefix in PATH_SHA256_PREFIX.items():
            with open(os.path.join(self.tmp, "p%d-path.csv" % number), "rb") as handle:
                self.assertTrue(hashlib.sha256(handle.read()).hexdigest().startswith(prefix))

    def test_a_new_game_copies_no_save(self):
        passes = route.plan_passes(self.route, [5], False)
        with self.assertRaises(route.RouteError) as caught:
            route.plugin_env(self.route, passes, self.tmp, save=True, start="new_game")
        self.assertEqual(str(caught.exception), "a flight that starts as a new game copies no save")
        self.assertEqual(os.listdir(self.tmp), [])
        with_save = route.plugin_env(self.route, passes, self.tmp, write=False, save=True, start="save")
        self.assertEqual(with_save["BENCHMARK_STABLE_SECONDS"], "12")

    def test_subset_and_warm_lap_number_by_pass(self):
        passes = route.plan_passes(self.route, [5], True)
        env = route.plugin_env(self.route, passes, self.tmp)
        self.assertEqual(env["BENCHMARK_PASS_COUNT"], "2")
        for number in (1, 2):
            self.assertEqual(env["BENCHMARK_P%d_SCENARIO_SECONDS" % number], "46")
            target = os.path.join(self.tmp, "p%d-path.csv" % number)
            self.assertEqual(env["BENCHMARK_P%d_FLIGHT_PATH" % number], target)
            with open(target, "rb") as handle:
                self.assertTrue(hashlib.sha256(handle.read()).hexdigest().startswith(PATH_SHA256_PREFIX[5]))
        self.assertNotIn("BENCHMARK_P3_SCENARIO_SECONDS", env)

    def test_write_false_writes_nothing(self):
        route.plugin_env(self.route, route.plan_passes(self.route, [6], False), self.tmp, write=False)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_refuses_bad_run_folders(self):
        passes = route.plan_passes(self.route, [1], False)
        with self.assertRaises(route.RouteError):
            route.plugin_env(self.route, passes, "C:\\work\\r\u00fcns\\x", write=False)
        with self.assertRaises(route.RouteError):
            route.plugin_env(self.route, passes, "relative\\folder", write=False)
        self.assertEqual(route.check_run_dir(WORK), [])
        self.assertEqual(len(route.check_run_dir("C:\\some folder\\r\u00fcns\\" + "x" * 130)), 3)


class FingerprintTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = route.load_route(runners.ROUTE_NAME)

    def test_unchanged_by_the_regeneration(self):
        for (zones, warm), prefix in FROZEN_FINGERPRINTS.items():
            with self.subTest(zones=zones, warm=warm):
                value = route.fingerprint(self.route, route.parse_zones(zones, self.route), warm)
                self.assertRegex(value, r"^[0-9a-f]{64}$")
                self.assertTrue(value.startswith(prefix), value)

    def test_zone_forms_agree(self):
        numbers = route.fingerprint(self.route, [1, 2, 3, 4, 5, 6], False)
        self.assertEqual(route.fingerprint(self.route, None, False), numbers)
        self.assertEqual(route.fingerprint(self.route, "all", False), numbers)
        self.assertEqual(route.fingerprint(self.route, "2,6", 0), route.fingerprint(self.route, [6, 2], False))
        self.assertNotEqual(route.fingerprint(self.route, [1], True), route.fingerprint(self.route, [1], False))

    def test_only_flight_inputs_count(self):
        reference = route.fingerprint(self.route, None, False)
        other = copy.deepcopy(self.route)
        other["generated_utc"] = "2030-01-01T00:00:00Z"
        other["attribution"]["note"] = "changed"
        other["zones"][0]["position"]["derivation"] = "changed"
        other["zones"][0]["position"]["A_new_game"] = [0.0, 0.0, 0.0]
        other["zones"][0]["position"]["derivation_new_game"] = "changed"
        other["sources"]["start_readback_dz_new_game_m"] = {"value": 0.0, "provenance": "changed"}
        other["zones"][0]["orientation"]["yaw_deg"] = 0.0
        other["checker"] = {}
        other["sha256"] = "0" * 64
        self.assertEqual(route.fingerprint(other, None, False), reference)
        changed = copy.deepcopy(self.route)
        changed["zones"][0]["settings"]["FLIGHT_STEP_MS"] = "500"
        self.assertNotEqual(route.fingerprint(changed, None, False), reference)
        changed = copy.deepcopy(self.route)
        text = changed["zones"][5]["path"].replace("\n0.1,", "\n0.10001,", 1)
        self.assertNotEqual(text, changed["zones"][5]["path"])
        changed["zones"][5]["path"] = text
        changed["zones"][5]["path_sha256"] = hashlib.sha256(text.encode("ascii")).hexdigest()
        self.assertNotEqual(route.fingerprint(changed, None, False), reference)

    def test_a_new_game_has_fingerprints_of_its_own(self):
        seen = set()
        for (zones, warm), prefix in FROZEN_FINGERPRINTS.items():
            with self.subTest(zones=zones, warm=warm):
                chosen = route.parse_zones(zones, self.route)
                save_start = route.fingerprint(self.route, chosen, warm)
                self.assertEqual(route.fingerprint(self.route, chosen, warm, "save"), save_start)
                self.assertEqual(route.fingerprint(self.route, chosen, warm, start="save", flight_file=None),
                                 save_start)
                new_game = route.fingerprint(self.route, chosen, warm, "new_game", FLIGHT_FILE)
                self.assertRegex(new_game, r"^[0-9a-f]{64}$")
                self.assertTrue(new_game.startswith(FROZEN_NEW_GAME_FINGERPRINTS[(zones, warm)]), new_game)
                self.assertEqual(route.fingerprint(self.route, zones, warm, start="new_game", flight_file=FLIGHT_FILE),
                                 new_game)
                # Another version of the flight file is another file: its runs are a group of their own.
                other = route.fingerprint(self.route, chosen, warm, "new_game", OTHER_FLIGHT_FILE)
                practice = route.fingerprint(self.route, chosen, warm, "new_game", route.PRACTICE_FLIGHT_FILE)
                self.assertEqual(len({save_start, new_game, other, practice}), 4)
                seen.update((save_start, new_game, other, practice))
        self.assertEqual(len(seen), 4 * len(FROZEN_FINGERPRINTS))

    def test_the_new_game_recipe(self):
        # Written out, and with the "<run>" placeholder so that it needs no Windows path: the new-game word, the line
        # that names the flight file, the block of the save start with the new game's start-up wait, each path file.
        passes = route.plan_passes(self.route, [1, 5], False)
        block = route._environment(self.route, passes, "<run>")[0]
        self.assertEqual(block["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"], "300")
        data = self.route["zones"][4]["path"].encode("ascii")
        tail = ("<run>\\p2-path.csv %d\n" % len(data)).encode("ascii") + data

        def lines(env):
            return "".join("%s=%s\n" % (name, env[name]) for name in sorted(env)).encode("utf-8")

        save_start = hashlib.sha256(b"rbench-route-fingerprint-1\n" + lines(block) + tail).hexdigest()
        self.assertEqual(route.fingerprint(self.route, [1, 5], False), save_start)
        block["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"] = "1800"
        for flight_file in (FLIGHT_FILE, "practice"):
            head = ("rbench-route-fingerprint-new-game-1\nflight_file=%s\n" % flight_file).encode("ascii")
            self.assertEqual(route.fingerprint(self.route, [1, 5], False, "new_game", flight_file),
                             hashlib.sha256(head + lines(block) + tail).hexdigest())

    def test_the_word_alone_keeps_the_starts_apart(self):
        # An older rbench reads only the fingerprint: with the same wait and no flight file line, the word still parts
        # a new game from a flight from a save.
        bare = dataclasses.replace(route.STARTS["new_game"], startup_timeout_s=route.STARTUP_TIMEOUT_S,
                                   names_flight_file=False)
        with mock.patch.dict(route.STARTS, {"new_game": bare}):
            passes = route.plan_passes(self.route, [1], False)
            self.assertEqual(route._environment(self.route, passes, "<run>", "new_game"),
                             route._environment(self.route, passes, "<run>", "save"))
            self.assertNotEqual(route.fingerprint(self.route, [1], False, "new_game"),
                                route.fingerprint(self.route, [1], False))
        self.assertTrue(route.STARTS["new_game"].names_flight_file)

    def test_a_new_game_needs_its_flight_file(self):
        # Never a fingerprint that stands for "some flight file": the run must fail to prepare instead.
        bad = (None, "", "practice ", "Practice", FLIGHT_FILE.upper(), FLIGHT_FILE[:63], FLIGHT_FILE + "0",
               FLIGHT_FILE + "\n", "g" * 64, FLIGHT_FILE.encode("ascii"), 5, True)
        for value in bad:
            with self.subTest(value=value):
                with self.assertRaises(route.RouteError):
                    route.fingerprint(self.route, [1], False, "new_game", value)
        with self.assertRaises(route.RouteError):
            route.fingerprint(self.route, [1], False, start="new_game")
        # And a flight from a save names none: a caller that forgot the start must not get a save-start fingerprint.
        for value in (FLIGHT_FILE, route.PRACTICE_FLIGHT_FILE, ""):
            with self.subTest(save_with=value):
                with self.assertRaises(route.RouteError):
                    route.fingerprint(self.route, [1], False, flight_file=value)

    def test_a_new_game_fingerprint_follows_the_flight_inputs_too(self):
        reference = route.fingerprint(self.route, None, True, "new_game", FLIGHT_FILE)
        other = copy.deepcopy(self.route)
        other["generated_utc"] = "2030-01-01T00:00:00Z"
        other["zones"][0]["position"]["derivation"] = "changed"
        other["checker"] = {}
        self.assertEqual(route.fingerprint(other, None, True, "new_game", FLIGHT_FILE), reference)
        changed = copy.deepcopy(self.route)
        for zone in changed["zones"]:
            zone["settings"]["FLIGHT_WEATHER"] = "1"
        self.assertNotEqual(route.fingerprint(changed, None, True, "new_game", FLIGHT_FILE), reference)
        self.assertNotEqual(route.fingerprint(self.route, None, False, "new_game", FLIGHT_FILE), reference)

    def test_matches_the_block_with_the_run_folder_replaced(self):
        # The documented recipe: sorted NAME=value lines with the run folder as <run>, then each path file.
        passes = route.plan_passes(self.route, [1, 5], False)
        env = route.plugin_env(self.route, passes, WORK, write=False)
        digest = hashlib.sha256(b"rbench-route-fingerprint-1\n")
        for name in sorted(env):
            digest.update(("%s=%s\n" % (name, env[name].replace(WORK, "<run>"))).encode("utf-8"))
        data = self.route["zones"][4]["path"].encode("ascii")
        digest.update(("<run>\\p2-path.csv %d\n" % len(data)).encode("ascii") + data)
        self.assertEqual(route.fingerprint(self.route, [1, 5], False), digest.hexdigest())

    def test_save_does_not_change_it(self):
        # STABLE_SECONDS is a property of the start (the record's save key), not of the flight.
        passes = route.plan_passes(self.route, [1], False)
        env = route.plugin_env(self.route, passes, WORK, write=False, save=True)
        self.assertIn(route.STABLE_SECONDS_NAME, env)
        self.assertNotIn(route.STABLE_SECONDS_NAME, route._environment(self.route, passes, route.RUN_PLACEHOLDER)[0])
        self.assertTrue(route.fingerprint(self.route, [1], False).startswith(FROZEN_FINGERPRINTS[("1", False)]))


if __name__ == "__main__":
    unittest.main()
