# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""tools/make_route.py: the committed route is what VIrage's track gives (design 7.3.13)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import copy
import hashlib
import importlib.util
import io
import json
import math
import re
import shutil
import subprocess
import tomllib
import unittest
from unittest import mock

import core_support
from rbench import camcheck, route, runners

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIXTURE = os.path.join(REPO, "tests", "fixtures", "virage")
PLUGIN_LINES = os.path.join(FIXTURE, "camera-53730c2.json")
SMOKE = os.path.join(REPO, "tests", "fixtures")
STAMP = "2026-12-15T00:00:00Z"
COMMIT = "67c564ae59797324b91905f79396ffd505b72144"
# camcheck.check_track on the committed smoke camera files of zone 1 with the route as committed before the
# regeneration (status pass for all three): max_error_m per runner. The regenerated route must give the same
# status and max_error_m within 0.001 m (design 7.2 row B).
BEFORE = {"vodka-0.7.4": 6.707240330668869e-05, "kovak-1.1.0": 7.200290381621189e-05,
          "yotikz-2.7": 7.120437706190993e-05}


def load_tool():
    spec = importlib.util.spec_from_file_location("make_route", os.path.join(REPO, "tools", "make_route.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mr = load_tool()


def plugin_lines():
    with open(PLUGIN_LINES, "r", encoding="utf-8") as handle:
        return json.load(handle)["lines"]


def from_fixture():
    source = mr.Source(FIXTURE, commit=COMMIT, git=False)
    return mr.make_route(source, plugin_lines(), STAMP, commit=COMMIT)


def toml(relative):
    with open(os.path.join(FIXTURE, *relative.split("/")), "rb") as handle:
        return tomllib.loads(handle.read().decode("utf-8"))


class RegenerationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.made = from_fixture()
        cls.committed = route.load_route(runners.ROUTE_NAME)
        with open(cls.committed["file"], "r", encoding="utf-8") as handle:
            cls.committed_text = handle.read()

    def test_the_committed_file_is_the_generated_one(self):
        text = mr.route_text(self.made)
        stamp = json.loads(self.committed_text)["generated_utc"]
        self.assertEqual(text.replace(STAMP, stamp, 1), self.committed_text)

    def test_flight_inputs_are_byte_identical(self):
        self.assertEqual(mr.flight_inputs(self.made), mr.flight_inputs(self.committed))
        work = "C:\\work\\runs\\x"
        for number in range(1, 7):
            with self.subTest(zone=number):
                made = route.plugin_env(self.made, route.plan_passes(self.made, [number], False), work, write=False)
                ours = route.plugin_env(self.committed, route.plan_passes(self.committed, [number], False), work,
                                        write=False)
                self.assertEqual(made, ours)
                self.assertEqual(json.dumps(self.made["zones"][number - 1]["settings"]),
                                 json.dumps(self.committed["zones"][number - 1]["settings"]))
                self.assertEqual(self.made["zones"][number - 1]["path"], self.committed["zones"][number - 1]["path"])
        for zones, warm in ((None, False), (None, True), ([1], False), ([5, 6], True)):
            self.assertEqual(route.fingerprint(self.made, zones, warm), route.fingerprint(self.committed, zones, warm))

    def test_camcheck_on_the_smoke_flights_is_unchanged(self):
        limits = camcheck.tolerances_of(self.made)
        self.assertEqual(limits, camcheck.DEFAULT_TOLERANCES)
        for name, before in BEFORE.items():
            with self.subTest(runner=name):
                rows, problems = camcheck.read_camera_csv(os.path.join(SMOKE, name + "-smoke-p1-flight-camera.csv"))
                self.assertEqual(problems, [])
                result = camcheck.check_track(camcheck.zone_of(self.made, 1), rows, limits)
                self.assertEqual(result["status"], "pass", result["reasons"])
                self.assertLess(abs(result["max_error_m"] - before), 0.001)
                self.assertLess(result["end_error_m"], 0.001)

    def test_camera_model_of_every_zone_flies_its_settings(self):
        for zone in self.made["zones"]:
            track = camcheck.Track(zone)
            start = [float(v) for v in zone["settings"]["FLIGHT_START"].split()]
            end = [float(v) for v in zone["settings"]["FLIGHT_END"].split()]
            with self.subTest(zone=zone["index"]):
                self.assertEqual(track.seconds, float(zone["settings"]["SCENARIO_SECONDS"]))
                if zone["position"]["model"] == "linear":
                    self.assertAlmostEqual(track.position(0)[2], start[2] + mr.START_READBACK_DZ_M + mr.EYE_DZ_M, 6)
                    self.assertAlmostEqual(track.end[2], end[2] + mr.EYE_DZ_M, 6)
                    self.assertEqual(track.position(0)[:2], tuple(start[:2]))
                else:
                    for got, want in zip(track.position(0), start):
                        self.assertAlmostEqual(got, want, 9)
                    for got, want in zip(track.end, end):
                        self.assertAlmostEqual(got, want, 9)
                    self.assertEqual(len(zone["position"]["waypoints"]), zone["path_rows"])
                    self.assertEqual(zone["position"]["waypoints"][-1][0], zone["duration_s"])

    def test_no_kelvaroq_data_or_analysis_in_the_file(self):
        text = mr.route_text(self.made)
        self.assertIsNone(re.search(r"\b0x18[0-9A-Fa-f]{7}\b", text))
        lower = text.lower()
        for word in ("kelvaroq", "dis" + "assembl", "de" + "compil", "tracks.json", "tracks_json", "measured_window",
                     "readback_lag", "\"run1\"", "\"run2\"", "anchor"):
            self.assertNotIn(word, lower)
        sixty_four = set(re.findall(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", lower))
        self.assertEqual(sixty_four, {zone["path_sha256"] for zone in self.made["zones"] if zone["path_sha256"]})
        for key in ("claim_marks", "validation", "open_questions", "fps_definition", "input", "player", "weather"):
            self.assertNotIn(key, self.made)
        self.assertEqual(self.made["checker"]["suggested_tolerances"], camcheck.DEFAULT_TOLERANCES)

    def test_fixture_files_are_virage_blobs(self):
        # The git object ids recorded from the clone match the copies under tests/fixtures/virage.
        recorded = {entry["path"]: entry["git_blob"] for entry in self.committed["sources"]["track"]["files"]}
        made = {entry["path"]: entry["git_blob"] for entry in self.made["sources"]["track"]["files"]}
        self.assertEqual(made, recorded)
        self.assertEqual(len(recorded), 7)
        with open(os.path.join(FIXTURE, "LICENSE"), "r", encoding="utf-8") as handle:
            self.assertIn(mr.VIRAGE_COPYRIGHT, handle.read())


class ZonesFromTomlTest(unittest.TestCase):
    """The zones checked against the TOML files directly, without the generator's code."""

    @classmethod
    def setUpClass(cls):
        cls.route = route.load_route(runners.ROUTE_NAME)
        cls.track = toml("tracks/virage-reference.toml")

    def test_includes_in_order(self):
        names = [entry["track"].split("/")[-1] for entry in self.track["include"]]
        self.assertEqual([zone["source"]["track"] for zone in self.route["zones"]], names)
        self.assertEqual(self.track["override"]["motion"], "camera")
        self.assertEqual(self.route["session"]["camera_nudge_s"], self.track["override"]["camera_nudge_s"])

    def test_each_zone_has_its_toml_values(self):
        weather = {"sunny": 0x614A1F91, "overcast": 0xBB898D2D, "fog": 0xD61BDE01}
        for zone, entry in zip(self.route["zones"], self.track["include"]):
            data = toml("tracks/" + entry["track"] + ".toml")
            settings = zone["settings"]
            (one,) = data["passes"]
            with self.subTest(zone=zone["index"]):
                self.assertEqual(zone["source"]["pass"], one["name"])
                self.assertEqual(settings["FLIGHT_CAMERA"], "1")
                self.assertEqual(settings["FLIGHT_ACTOR"], "0")
                self.assertEqual(settings["FLIGHT_HOUR"], str(one.get("hour", 22)))
                self.assertEqual(settings["FLIGHT_HOUR_AFTER_HALF"], str(one.get("hour_after_half", one.get("hour"))))
                self.assertEqual(settings["FLIGHT_WEATHER"], str(weather[one["weather"]]))
                self.assertEqual(settings["FLIGHT_WEATHER_AFTER_HALF"], "0")
                self.assertEqual(settings["FLIGHT_STEP_MS"], str(data["route"].get("step_ms", 500)))
                if "hour_changes" in one:
                    self.assertEqual(settings["FLIGHT_HOUR_CHANGES"],
                                     ";".join("%d:%d" % (at * 1000, hour) for at, hour in one["hour_changes"]))
                else:
                    self.assertNotIn("FLIGHT_HOUR_CHANGES", settings)
                if "path" in data:
                    rows = data["path"]["samples"]
                    self.assertEqual(zone["duration_s"], round(rows[-1][0] - rows[0][0]))
                    self.assertEqual(settings["FLIGHT_START"], " ".join(str(float(v)) for v in rows[0][1:4]))
                    self.assertEqual(settings["FLIGHT_END"], " ".join(str(float(v)) for v in rows[-1][1:4]))
                    lines = zone["path"].splitlines()
                    self.assertEqual(lines[0], "seconds,x,y,z,pitch_deg,yaw_deg")
                    self.assertEqual([[float(v) for v in line.split(",")] for line in lines[1:]],
                                     [[float(v) for v in row] for row in rows])
                else:
                    start, end = data["route"]["start"], data["route"]["end"]
                    self.assertEqual(settings["FLIGHT_START"], " ".join(str(v) for v in start))
                    self.assertEqual(settings["FLIGHT_END"], " ".join(str(v) for v in end))
                    self.assertEqual(zone["duration_s"], round(math.dist(start, end) / one["speed_mps"]))
                    self.assertIsNone(zone["path"])


class PluginFactsTest(unittest.TestCase):
    def test_fixture_lines_carry_the_model(self):
        lines = plugin_lines()
        self.assertEqual(mr.check_plugin_lines(lines), [])
        flyover = lines["plugins/benchmark_flyover.cpp"]
        self.assertIn("point.z + %.1ff" % mr.EYE_DZ_M, flyover["591"])
        self.assertIn("(elapsed + %.1f)" % mr.HEADING_WINDOW_S, flyover["553"])
        self.assertIn("(elapsed - %.1f)" % mr.HEADING_WINDOW_S, flyover["554"])
        self.assertIn("by_length ? %d :" % mr.WARMUP_S, flyover["513"])
        self.assertIn("points.front() = actual", flyover["537"])
        self.assertIn("pitch = %.2ff" % mr.CAMERA_PITCH_RAD, flyover["61"])
        self.assertIn('"BENCHMARK_STABLE_SECONDS", %d' % mr.STABLE_SECONDS_DEFAULT,
                      lines["plugins/benchmark_scene.hpp"]["187"])
        self.assertIn('"%d"' % route.STABLE_SECONDS_WITH_SAVE, lines["virage/record.py"]["937"])
        self.assertEqual(mr.STABLE_SECONDS_WITH_SAVE, route.STABLE_SECONDS_WITH_SAVE)

    def test_a_changed_line_is_refused(self):
        lines = copy.deepcopy(plugin_lines())
        lines["plugins/benchmark_flyover.cpp"]["591"] = "return point;"
        problems = mr.check_plugin_lines(lines)
        self.assertEqual(len(problems), 1)
        self.assertIn("benchmark_flyover.cpp:591", problems[0])
        del lines["plugins/benchmark_flyover.cpp"]["537"]
        self.assertEqual(len(mr.check_plugin_lines(lines)), 2)
        with self.assertRaises(mr.MakeRouteError):
            mr.make_route(mr.Source(FIXTURE, commit=COMMIT, git=False), lines, STAMP, commit=COMMIT)

    def test_heading_rule(self):
        self.assertAlmostEqual(mr.heading_deg((0, 0), (0, 1)), 0.0)
        self.assertAlmostEqual(mr.heading_deg((0, 0), (-1, 0)), 90.0)
        self.assertAlmostEqual(mr.heading_deg((0, 0), (1, 0)), -90.0)


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        shutil.copytree(os.path.join(FIXTURE, "tracks"), os.path.join(self.folder, "tracks"))

    def edit(self, relative, old, new):
        path = os.path.join(self.folder, *relative.split("/"))
        with open(path, "r", encoding="utf-8", newline="") as handle:
            text = handle.read()
        self.assertIn(old, text)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text.replace(old, new, 1))

    def make(self):
        return mr.make_route(mr.Source(self.folder, commit=COMMIT, git=False), plugin_lines(), STAMP, commit=COMMIT)

    def test_crlf_copies_give_the_same_route(self):
        for name in os.listdir(os.path.join(self.folder, "tracks", "zones")):
            path = os.path.join(self.folder, "tracks", "zones", name)
            with open(path, "rb") as handle:
                data = handle.read()
            with open(path, "wb") as handle:
                handle.write(data.replace(b"\n", b"\r\n"))
        self.assertEqual(mr.route_text(self.make()), mr.route_text(from_fixture()))

    def test_refusals(self):
        cases = [
            ("tracks/zones/abismo-key-road.toml", 'step_ms = 50', 'step_ms = 50\nspeed = 3'),
            ("tracks/zones/abismo-key-road.toml", 'end = [', 'waypoints = [[-6200.0, -6930.0, 17.2]]\nend = ['),
            ("tracks/virage-reference.toml", '\nmotion = "camera"', '\nmotion = "actor"'),
            ("tracks/zones/abismo-key-road.toml", 'weather = "sunny"', 'weather = "rain"'),
            ("tracks/zones/jason-house.toml", 'hour = 12', 'hour = 12\nseconds = 50'),
            ("tracks/zones/fast-drive.toml", '[30, 22], [60, 12]', '[60, 22], [30, 12]'),
            ("tracks/virage-reference.toml", 'track = "zones/fast-drive"', 'track = "zones/no-such-zone"'),
        ]
        for number, (relative, old, new) in enumerate(cases):
            with self.subTest(case=number):
                saved = os.path.join(self.folder, "saved")
                shutil.copytree(os.path.join(self.folder, "tracks"), saved)
                try:
                    self.edit(relative, old, new)
                    with self.assertRaises(mr.MakeRouteError):
                        self.make()
                finally:
                    shutil.rmtree(os.path.join(self.folder, "tracks"))
                    os.rename(saved, os.path.join(self.folder, "tracks"))

    def test_a_changed_zone_changes_the_flight_inputs(self):
        self.edit("tracks/zones/abismo-key-road.toml", "speed_mps = 5.0", "speed_mps = 6.0")
        made = self.make()
        self.assertEqual(made["zones"][0]["duration_s"], 50)
        self.assertNotEqual(mr.flight_inputs(made), mr.flight_inputs(from_fixture()))


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        self.out = os.path.join(self.folder, "virage-reference.route.json")

    def run_tool(self, *extra):
        printed = io.StringIO()
        errors = io.StringIO()
        with mock.patch.object(sys, "stderr", errors):
            code = mr.main(["--source", FIXTURE, "--commit", COMMIT, "--plugin-lines", PLUGIN_LINES,
                            "--generated-utc", STAMP, "--out", self.out] + list(extra), out=printed)
        return code, printed.getvalue(), errors.getvalue()

    def test_writes_and_keeps_the_flight_inputs(self):
        code, printed, _ = self.run_tool()
        self.assertEqual(code, 0)
        self.assertIn("6 zones, 449 s", printed)
        with open(self.out, "r", encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual(text, mr.route_text(from_fixture()))
        self.assertIn("\n     [0.129639, 0.13, -2351.807, -5524.023, 7.664, -3.265, -162.467],\n", text)
        self.assertEqual(self.run_tool()[0], 0)                  # the same inputs again: written

    def test_refuses_to_change_the_flight_inputs_silently(self):
        old = from_fixture()
        old["zones"][0]["settings"]["FLIGHT_STEP_MS"] = "500"
        with open(self.out, "w", encoding="utf-8") as handle:
            handle.write(mr.route_text(old))
        code, _, errors = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("flight inputs differ", errors)
        with open(self.out, "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["zones"][0]["settings"]["FLIGHT_STEP_MS"], "500")
        self.assertEqual(self.run_tool("--allow-changes")[0], 0)
        with open(self.out, "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["zones"][0]["settings"]["FLIGHT_STEP_MS"], "50")

    def test_plain_folder_needs_commit_and_lines(self):
        printed = io.StringIO()
        with mock.patch.object(sys, "stderr", io.StringIO()):
            self.assertEqual(mr.main(["--source", FIXTURE, "--print"], out=printed), 2)
            self.assertEqual(mr.main(["--source", FIXTURE, "--commit", COMMIT, "--print"], out=printed), 2)
            self.assertEqual(mr.main(["--source", FIXTURE, "--commit", COMMIT, "--plugin-lines", PLUGIN_LINES,
                                      "--plugin-commit", "0" * 40, "--print"], out=printed), 2)
        self.assertEqual(printed.getvalue(), "")
        self.assertFalse(os.path.exists(self.out))

    def test_print(self):
        printed = io.StringIO()
        code = mr.main(["--source", FIXTURE, "--commit", COMMIT, "--plugin-lines", PLUGIN_LINES,
                        "--generated-utc", STAMP, "--print"], out=printed)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(printed.getvalue())["generated_utc"], STAMP)
        self.assertEqual(hashlib.sha256(printed.getvalue().encode("utf-8")).hexdigest(),
                         hashlib.sha256(mr.route_text(from_fixture()).encode("utf-8")).hexdigest())

    def test_print_to_a_real_standard_output_keeps_the_line_ends(self):
        # The tool as a user runs it: its standard output bytes are the committed file's (LF, no CR added).
        with open(route.route_path(runners.ROUTE_NAME), "rb") as handle:
            committed = handle.read()
        stamp = json.loads(committed.decode("utf-8"))["generated_utc"]
        done = subprocess.run([sys.executable, "-I", os.path.join(REPO, "tools", "make_route.py"), "--source", FIXTURE,
                               "--commit", COMMIT, "--plugin-lines", PLUGIN_LINES, "--generated-utc", stamp,
                               "--print"], capture_output=True, timeout=120, check=False)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        self.assertNotIn(b"\r", done.stdout)
        self.assertEqual(done.stdout, committed)


if __name__ == "__main__":
    unittest.main()
