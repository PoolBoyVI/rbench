import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hashlib
import subprocess
import unittest

import core_support
from rbench import route, runners

MAKE_ENV = r"C:\bench\scratch\flyover\make_env.py"
TRACKS = r"C:\bench\old-drafts\tracks.json"
PATH_SHA256 = {5: "f0812d07b1c8c2e5098877aca73aee67ae378965cf83a5bdfb8d5858ca6a30cd",
               6: "9d9be73d01c19b1d08efd457cd5cc86343762b43ec9752ab596a2fb28965601d"}


class RouteFileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.route = route.load_route(runners.ROUTE_NAME)

    def test_shape(self):
        data = self.route
        self.assertEqual(data["name"], "virage-reference")
        self.assertEqual(len(data["sha256"]), 64)
        self.assertEqual([zone["index"] for zone in data["zones"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual([zone["name"] for zone in data["zones"]],
                         ["island-road", "downtown", "coast", "port-road", "house", "fast-drive"])
        self.assertEqual([zone["duration_s"] for zone in data["zones"]], [60, 60, 60, 51, 46, 172])
        self.assertEqual(sum(zone["duration_s"] for zone in data["zones"]), 449)
        self.assertIn("checker", data)

    def test_settings_are_strings_and_paths_match_their_hash(self):
        for zone in self.route["zones"]:
            for key, value in zone["settings"].items():
                self.assertIsInstance(value, str, "%s of zone %d" % (key, zone["index"]))
            self.assertEqual(zone["settings"]["FLIGHT_CAMERA"], "1")
            if zone["index"] in PATH_SHA256:
                self.assertEqual(zone["path_sha256"], PATH_SHA256[zone["index"]])
                self.assertEqual(hashlib.sha256(zone["path"].encode("ascii")).hexdigest(), zone["path_sha256"])
                self.assertTrue(zone["path"].startswith("seconds,x,y,z,pitch_deg,yaw_deg\n"))
                self.assertNotIn("\r", zone["path"])
            else:
                self.assertIsNone(zone["path"])

    def test_attribution(self):
        attribution = self.route["attribution"]
        self.assertEqual(attribution["source"], "https://github.com/VIrage-bench/VIrage")
        self.assertEqual(attribution["license"], "MIT")
        self.assertEqual(attribution["commit"], "67c564ae59797324b91905f79396ffd505b72144")

    def test_file_is_publishable(self):
        with open(self.route["file"], "rb") as handle:
            data = handle.read()
        text = data.decode("ascii")                     # plain ASCII
        self.assertNotIn("notes_file", text)
        for word in (":\\\\", "Administrator", "AppData", "Users\\\\", "20261215-0", "GeForce", '"fps_mean":'):
            self.assertFalse(word in text, "the route file must not describe one PC or its runs: %r" % word)
        self.assertNotIn("runs", self.route)
        self.assertNotIn("runs", self.route["sources"])
        for entry in self.route["sources"].values():
            self.assertNotIn("path", entry)

    def test_load_errors(self):
        for name in ("no-such-route", "..\\x", "", "a/b"):
            with self.assertRaises(route.RouteError):
                route.load_route(name)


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
        self.assertEqual(env["BENCHMARK_P6_FLIGHT_HOUR_CHANGES"], "30000:22;60000:12;90000:22")
        self.assertEqual(env["BENCHMARK_P5_FLIGHT_PATH"], os.path.join(self.tmp, "p5-path.csv"))
        self.assertEqual(env["BENCHMARK_P6_FLIGHT_PATH"], os.path.join(self.tmp, "p6-path.csv"))
        self.assertNotIn("BENCHMARK_P1_FLIGHT_PATH", env)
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
        for number, digest in PATH_SHA256.items():
            with open(os.path.join(self.tmp, "p%d-path.csv" % number), "rb") as handle:
                self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), digest)

    def test_same_variables_as_the_analysis_helper(self):
        if not (os.path.isfile(MAKE_ENV) and os.path.isfile(TRACKS)):
            self.skipTest("the analysis helper make_env.py or tracks.json is absent")
        done = subprocess.run([sys.executable, "-I", MAKE_ENV, TRACKS, self.tmp, "--no-write"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        reference = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
        ours = route.plugin_env(self.route, route.plan_passes(self.route, None, False), self.tmp)
        self.assertEqual(ours, reference)

    def test_subset_and_warm_lap_number_by_pass(self):
        passes = route.plan_passes(self.route, [5], True)
        env = route.plugin_env(self.route, passes, self.tmp)
        self.assertEqual(env["BENCHMARK_PASS_COUNT"], "2")
        for number in (1, 2):
            self.assertEqual(env["BENCHMARK_P%d_SCENARIO_SECONDS" % number], "46")
            target = os.path.join(self.tmp, "p%d-path.csv" % number)
            self.assertEqual(env["BENCHMARK_P%d_FLIGHT_PATH" % number], target)
            with open(target, "rb") as handle:
                self.assertEqual(hashlib.sha256(handle.read()).hexdigest(), PATH_SHA256[5])
        self.assertNotIn("BENCHMARK_P3_SCENARIO_SECONDS", env)

    def test_write_false_writes_nothing(self):
        route.plugin_env(self.route, route.plan_passes(self.route, [6], False), self.tmp, write=False)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_refuses_bad_run_folders(self):
        passes = route.plan_passes(self.route, [1], False)
        with self.assertRaises(route.RouteError):
            route.plugin_env(self.route, passes, "C:\\bench\\r\u00fcns\\x", write=False)
        with self.assertRaises(route.RouteError):
            route.plugin_env(self.route, passes, "relative\\folder", write=False)
        self.assertEqual(route.check_run_dir("C:\\bench\\runs\\20261215T061500Z-vodka-a"), [])
        self.assertEqual(len(route.check_run_dir("C:\\my bench\\r\u00fcns\\" + "x" * 130)), 3)


if __name__ == "__main__":
    unittest.main()
