# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Tests of rbench.kelvaroq with the stand-in rbench\\fake_kelvaroq_cli.py (started through the shim
tests\\fake_kelvaroq_cli.py); nothing of Kelvaroq is needed.

Opt-in tests with Kelvaroq's own files (skipped otherwise):
  RBENCH_REAL_DATA=<folder>[;<folder>...]  folders searched for Kelvaroq run folders (found by their files), read only
  RBENCH_REAL_KELVAROQ=1                   runs the installed kelvaroq-cli's dry runs (`bench ... --dry-run`, which
                                           plays nothing); only when the player has said yes
The stop tests that open the stand-in engine's window (off screen, never activated) skip while a runner or the
game runs, so that a player is never disturbed.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ast
import hashlib
import json
import shutil
import subprocess
import tempfile
import time
import unittest
import uuid
from unittest import mock

from rbench import checks_api, kelvaroq

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
FAKE_CLI = os.path.join(TESTS, "fake_kelvaroq_cli.py")
REAL_INSTALL = kelvaroq.install_folder({}) or ""
REAL_DATA = kelvaroq.data_folder({}) or ""
REAL_CLI = os.path.join(REAL_INSTALL, "kelvaroq-cli.exe")
REAL_DATA_FOLDERS = [folder for folder in os.environ.get("RBENCH_REAL_DATA", "").split(os.pathsep) if folder.strip()]
REAL_KELVAROQ = os.environ.get("RBENCH_REAL_KELVAROQ", "").strip() == "1"
SPEED = "400"
# What a player may be running; while one of them runs, no test opens a window.
PLAYER_PROCESSES = ("vodka.exe", "kovak.exe", "yotikz.exe", "game_scarlett_master.exe", "kelvaroq-engine.exe",
                    "kelvaroq.exe")
STAND_IN_ENGINE = "rbench-fake-engine.exe"

# The kelvaroq blocks of presets a and b as the preset files had them when these tests were written.
SET_A = {"resolution": "3840x2160", "frame_rate": "60", "frame_rate_cap": "60", "upscaler": "dlss",
         "upscaler_mode": "quality", "upscaler_sharpening": "off", "frame_generation": "off", "reflex": "off",
         "texture_detail": "full", "draw_distance": "100%", "crowd_density": "100%", "traffic_density": "100%",
         "scaling_mode": "1/1"}
SET_B = {"resolution": "3840x2160", "frame_rate": "unlocked", "frame_rate_cap": "unlocked", "upscaler": "off",
         "frame_generation": "off", "reflex": "off", "texture_detail": "full", "draw_distance": "100%",
         "crowd_density": "100%", "traffic_density": "100%", "scaling_mode": "1/1"}
TEMPLATE_A = {"format": "kelvaroq-preset", "version": 1, "name": "rbench-a", "graphics_version": 1,
              "settings": {"title_settings": {"resolution": "3840x2160", "frame_rate": "60", "scaling_mode": "1/1"},
                           "frame_rate_cap": 60, "upscaler": "dlss", "dlss_mode": "quality", "sharpen": 0,
                           "frame_generation": "off", "frame_generator": "dlss", "reflex": "off",
                           "texture_detail": 0, "draw_distance": 100, "crowd_density": 100, "traffic_density": 100}}
# The --set part of a preset-a command: frame_rate_cap is another name of frame_rate for kelvaroq-cli.
SETS_A = ["--set", "resolution=3840x2160", "--set", "frame_rate=60", "--set", "upscaler=dlss",
          "--set", "upscaler_mode=quality", "--set", "upscaler_sharpening=off", "--set", "frame_generation=off",
          "--set", "reflex=off", "--set", "texture_detail=full", "--set", "draw_distance=100%",
          "--set", "crowd_density=100%", "--set", "traffic_density=100%", "--set", "scaling_mode=1/1"]
SHOTS_OFF = ["--shots", "off"]
PLAIN = {"name": "x", "kelvaroq": {"console": "series-x", "profile": None, "set": {}}}


def preset(name="a", profile=None, settings=None, template=True):
    block = {"console": "series-x", "profile": profile,
             "set": dict(SET_A if settings is None else settings)}
    if template:
        block["profile_template"] = json.loads(json.dumps(TEMPLATE_A))
    return {"name": name, "console": "series-x", "kelvaroq": block}


def load_preset_file(name):
    with open(os.path.join(REPO, "presets", name + ".json"), "r", encoding="utf-8") as handle:
        return json.load(handle)


class StubCapture:
    def __init__(self, fail_start=False):
        self.calls = []
        self.pids = []
        self.fail_start = fail_start

    def start(self):
        self.calls.append("start")
        if self.fail_start:
            raise RuntimeError("no trace session")

    def stop(self):
        self.calls.append("stop")
        return {"tool": "stub", "capture_exit": 0, "stop_exit": 0}

    def abort(self):
        self.calls.append("abort")

    def set_process_id(self, pid):
        self.pids.append(pid)


def fake_cfg(temp, mode="complete", profiles=None, status=None, timeout_s=None, cli=None, speed=SPEED, engine=None,
             engine_close=None):
    """A configuration whose kelvaroq-cli is the stand-in tests\\fake_kelvaroq_cli.py. engine: the stand-in
    engine's executable (make_engine_exe); the run then watches that process name."""
    data = os.path.join(temp, "kelvaroq-data")
    if cli is None:
        cli = [sys.executable, "-I", "-B", FAKE_CLI, "--fake-data", data, "--fake-speed", speed, "--fake-mode", mode]
        if profiles is not None:
            cli += ["--fake-profiles", json.dumps(profiles)]
        if status:
            cli += ["--fake-status", json.dumps(status)]
        if engine:
            cli += ["--fake-engine", engine, "--fake-engine-life", "90"]
            if engine_close:
                cli += ["--fake-engine-close", engine_close]
    cfg = {"work_dir": os.path.join(temp, "work"), "fake": False,
           "kelvaroq": {"install_dir": os.path.join(temp, "Programs", "Kelvaroq"), "data_dir": data, "game": "1",
                        "cli": cli}}
    if timeout_s:
        cfg["kelvaroq"]["timeout_s"] = timeout_s
    if engine:
        cfg["kelvaroq"]["engine_exe"] = os.path.basename(engine)
    return cfg


def documented_forms():
    """The two `bench` lines of docs\\cli.md's command table: {"plain": line, "matrix": line}, or None."""
    path = os.path.join(REAL_INSTALL, "docs", "cli.md")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    forms = {}
    for line in lines:
        if line.startswith("| `kelvaroq-cli bench <game> [--zones"):
            forms["plain"] = line
        elif line.startswith("| `kelvaroq-cli bench <game> [--set"):
            forms["matrix"] = line
    # The options of the matrix form, as the "Matrix" section lists them.
    options = [line for line in lines if line.startswith("- `--")]
    forms["matrix_options"] = "\n".join(options)
    return forms if len(forms) == 3 else None


# ---------------------------------------------------------------- command lines

class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-")
        self.cfg = fake_cfg(self.temp)
        self.cli = self.cfg["kelvaroq"]["cli"]

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def command(self, chosen, zones, warm=False, route=None):
        return kelvaroq.build_command(self.cfg, chosen, zones, warm, route)[len(self.cli):]

    def test_preset_a_without_profile_is_a_matrix_with_one_set_a_key(self):
        # --shots off (review finding F8): Kelvaroq's captures are read back from the card inside the measured
        # windows; the source runners take none.
        self.assertEqual(self.command(preset(), [1, 2]),
                         ["bench", "1", "--zones", "1,2", "--console", "series-x"] + SETS_A + SHOTS_OFF + ["--json"])
        self.assertEqual(self.command(preset(), [6, 1, 2, 3, 4, 5, 2]),
                         ["bench", "1", "--zones", "1,2,3,4,5,6", "--console", "series-x"] + SETS_A + SHOTS_OFF
                         + ["--json"])

    def test_a_matrix_never_gets_warm_which_kelvaroq_refuses(self):
        self.assertNotIn("--warm", self.command(preset(), [1], warm=True))
        passes = kelvaroq.plan_passes(self.cfg, preset(), [1], True)
        self.assertEqual([entry["measured"] for entry in passes], [True])

    def test_a_named_profile_is_preferred_and_avoids_the_matrix(self):
        chosen = preset(profile="rbench-a")
        self.assertEqual(self.command(chosen, [1, 2]),
                         ["bench", "1", "--zones", "1,2", "--profile", "rbench-a", "--console", "series-x", "--json"])
        self.assertEqual(self.command(chosen, [3], warm=True),
                         ["bench", "1", "--zones", "3", "--warm", "--profile", "rbench-a", "--console", "series-x",
                          "--json"])
        passes = kelvaroq.plan_passes(self.cfg, chosen, [3], True)
        self.assertEqual([(entry["pass"], entry["zone"], entry["measured"]) for entry in passes],
                         [(1, 3, False), (2, 3, True)])
        self.assertEqual(self.command(chosen, [1, 2], route="matrix"),
                         ["bench", "1", "--zones", "1,2", "--console", "series-x"] + SETS_A + SHOTS_OFF + ["--json"])

    def test_neither_profile_nor_set_is_the_plain_benchmark(self):
        chosen = {"name": "x", "kelvaroq": {"console": "series-s", "profile": None, "set": {}}}
        self.assertEqual(self.command(chosen, [1]), ["bench", "1", "--zones", "1", "--console", "series-s", "--json"])
        with self.assertRaises(kelvaroq.KelvaroqError):
            self.command(chosen, [1], route="matrix")
        with self.assertRaises(kelvaroq.KelvaroqError):
            self.command(chosen, [1], route="profile")

    def test_preset_b_folds_the_cap_into_frame_rate(self):
        command = self.command(preset("b", settings=SET_B), [1, 2])
        sets = [command[i + 1] for i, part in enumerate(command) if part == "--set"]
        self.assertIn("frame_rate=unlocked", sets)
        self.assertFalse(any(item.startswith("frame_rate_cap=") for item in sets))
        self.assertNotIn("upscaler_sharpening=off", sets, "Kelvaroq refuses sharpening with the upscaler off")

    def test_blocks_kelvaroq_would_refuse(self):
        for bad in ({"console": "xbox"}, {"set": {"ray tracing": "on"}}, {"set": {"reflex": True}},
                    {"set": {"frame_rate": "60", "frame_rate_cap": "30"}}, {"profile": "  "}):
            block = {"console": "series-x", "profile": None, "set": {}}
            block.update(bad)
            with self.assertRaises(kelvaroq.KelvaroqError, msg=bad):
                kelvaroq.kelvaroq_block({"kelvaroq": block})
        with self.assertRaises(kelvaroq.KelvaroqError):
            self.command(preset(), [0])

    def test_known_keys_of_the_block_are_not_reported_as_ignored(self):
        for name in ("a", "b"):
            self.assertEqual(kelvaroq.kelvaroq_block(load_preset_file(name))["ignored"], [], name)

    def test_commands_follow_the_documented_forms(self):
        forms = documented_forms()
        if forms is None:
            self.skipTest("docs\\cli.md of Kelvaroq is not on this PC")
        cli_length = len(self.cli)
        for chosen, route in ((preset(profile="rbench-a"), "profile"), (preset(), "matrix"),
                              ({"kelvaroq": {"console": "series-x"}}, "plain")):
            for warm in (False, True):
                command = kelvaroq.build_command(self.cfg, chosen, [1, 2], warm, route)
                self.assertEqual(command[cli_length:cli_length + 2], ["bench", "1"])
                self.assertEqual(command[-1], "--json")
                form = forms["matrix" if route == "matrix" else "plain"]
                for option in {part for part in command[cli_length:] if part.startswith("--")}:
                    if route == "matrix" and option in ("--zones", "--console"):
                        # "[options]" of the matrix form: the dry runs on this PC took both
                        continue
                    if route == "matrix" and option == "--shots":
                        # one of the matrix's options in the "Matrix" section of docs\cli.md
                        self.assertIn("`--shots default|all|off`", forms["matrix_options"])
                        continue
                    self.assertIn(option, form, "%s %s" % (route, option))

    def test_the_real_presets_build_documented_commands(self):
        for name in ("a", "b"):
            chosen = load_preset_file(name)
            block = kelvaroq.kelvaroq_block(chosen)
            for zones in ([1, 2], [1, 2, 3, 4, 5, 6]):
                command = kelvaroq.build_command(self.cfg, chosen, zones, False)[len(self.cli):]
                self.assertEqual(command[:4], ["bench", "1", "--zones", ",".join(map(str, zones))])
                self.assertEqual(command[command.index("--console") + 1], block["console"])
                self.assertEqual(command[-1], "--json")
                if block["profile"]:
                    self.assertEqual(command[command.index("--profile") + 1], block["profile"])
                    self.assertNotIn("--set", command)
                else:
                    sets = [command[i + 1] for i, part in enumerate(command) if part == "--set"]
                    self.assertEqual(sets, ["%s=%s" % item for item in block["set"].items()])
                    self.assertEqual(len({item.partition("=")[0] for item in sets}), len(sets))

    def test_estimates_count_the_games_and_the_laps(self):
        matrix = kelvaroq.estimate_seconds(self.cfg, preset(), [1, 2, 3, 4, 5, 6], False)
        profile = kelvaroq.estimate_seconds(self.cfg, preset(profile="rbench-a"), [1, 2, 3, 4, 5, 6], False)
        self.assertEqual((matrix["games"], profile["games"]), (2, 1))
        self.assertAlmostEqual(profile["expected_s"], 66 + 6 * 15.2 + 449 + 17, delta=1)
        self.assertAlmostEqual(matrix["expected_s"], 2 * profile["expected_s"], delta=1)
        warm = kelvaroq.estimate_seconds(self.cfg, preset(profile="rbench-a"), [1], True)
        self.assertAlmostEqual(warm["expected_s"], 66 + 2 * (15.2 + 60) + 17, delta=1)
        with_throwaway = kelvaroq.estimate_seconds(self.cfg, preset(), [1], False, games=3, route="matrix")
        self.assertEqual(with_throwaway["games"], 3)
        self.assertGreater(with_throwaway["timeout_s"], 3 * 900)

    def test_profile_document_and_its_save_command(self):
        document = kelvaroq.profile_document(preset(profile="rbench-a"))
        self.assertEqual(document["name"], "rbench-a")
        self.assertEqual(document["settings"], TEMPLATE_A["settings"])
        self.assertEqual(kelvaroq.profile_document(preset(profile="my-own"))["name"], "my-own")
        self.assertEqual(kelvaroq.profile_document(preset())["name"], "rbench-a", "the template's own name")
        path = kelvaroq.write_profile_document(self.cfg, preset(profile="rbench-a"))
        self.assertEqual(path, os.path.join(self.cfg["work_dir"], "kelvaroq-profiles", "rbench-a.json"))
        with open(path, "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), document)
        line = kelvaroq.profile_save_command(self.cfg, "rbench-a", path)
        self.assertTrue(line.startswith('"%s" profile save "rbench-a" --from - < "' % os.path.join(
            self.cfg["kelvaroq"]["install_dir"], "kelvaroq-cli.exe")))
        self.assertIsNone(kelvaroq.profile_document({"kelvaroq": {"set": {}}}))

    def test_clean_environment(self):
        source = {"PATH": "x", "KELVAROQ_RESOLUTION": "1", "benchmark_run_dir": "y", "LARP_DATA_DIR": "z",
                  "RBENCH_PROXY": "1", "__COMPAT_LAYER": "RunAsInvoker", "DOTNET_gcServer": "1", "TEMP": "t"}
        env, removed = kelvaroq.clean_environment(source)
        self.assertEqual(env, {"PATH": "x", "TEMP": "t"})
        self.assertEqual(len(removed), 6)


# ---------------------------------------------------------------- the step of a matrix job

def make_step(job, number, status="complete", settings=None, throwaway=None, first_after_prep=None):
    folder = os.path.join(job, "step-%d" % number)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "results.json"), "w", encoding="utf-8") as handle:
        json.dump({"status": status, "origin": {"kind": "cli", "throwaway": throwaway,
                                                "first_after_prep": first_after_prep}}, handle)
    applied = {"console": "series-x", "resolution": "3840x2160", "upscaler": "dlss", "upscaler_mode": "quality",
               "frame_generation": "off", "reflex": "off", "frame_rate_cap": 60, "pure": False}
    applied.update(settings or {})
    with open(os.path.join(folder, "bench-settings.json"), "w", encoding="utf-8") as handle:
        json.dump(applied, handle)
    with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8") as handle:
        handle.write('{"event":"anchor"}\n')
    return folder


class SelectStepTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-steps-")
        self.job = os.path.join(self.temp, "20261215-120000-sweep")
        self.block = kelvaroq.kelvaroq_block(preset())

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def games(self, *roles):
        return [{"index": index, "role": role} for index, role in enumerate(roles, 1)]

    def test_the_first_reference_holds_the_asked_values_and_is_taken(self):
        make_step(self.job, 1)
        make_step(self.job, 2)
        number, path, info = kelvaroq.select_step(self.job, self.games("reference", "reference"), False, self.block)
        self.assertEqual(number, 1)
        self.assertTrue(path.endswith("step-1"))
        self.assertTrue(info["settings_match"])
        self.assertIn("first complete reference", info["reason"])
        self.assertIn("every --set applied", info["reason"])

    def test_a_throwaway_is_never_taken(self):
        for number in (1, 2, 3):
            make_step(self.job, number)
        number, _path, info = kelvaroq.select_step(
            self.job, self.games("throwaway", "reference", "reference"), False, self.block)
        self.assertEqual(number, 2)
        self.assertIn("throwaway", info["reason"])
        make_step(self.job, 1, throwaway=True)
        self.assertEqual(kelvaroq.select_step(self.job, None, False, self.block)[0], 2,
                         "the step's own results.json marks the throwaway")

    def test_a_reference_with_other_settings_is_passed_over(self):
        make_step(self.job, 1, settings={"resolution": "2560x1440"})
        make_step(self.job, 2)
        number, _path, info = kelvaroq.select_step(self.job, self.games("reference", "reference"), False, self.block)
        self.assertEqual(number, 2)
        self.assertEqual(info["steps"][0]["settings_differ"], ["resolution"])
        self.assertTrue(info["settings_match"])

    def test_first_after_prep_and_warm(self):
        make_step(self.job, 1, first_after_prep=True)
        make_step(self.job, 2)
        make_step(self.job, 3)
        games = self.games("reference", "reference", "reference")
        number, _path, info = kelvaroq.select_step(self.job, games, False, self.block)
        self.assertEqual(number, 2)
        self.assertIn("first_after_prep", info["reason"])
        number, _path, info = kelvaroq.select_step(self.job, games, True, self.block)
        self.assertEqual(number, 3)
        self.assertEqual(info["games_before"], 2)

    def test_value_games_are_not_references_and_an_incomplete_job_gives_what_flew(self):
        make_step(self.job, 1, status="incomplete")
        make_step(self.job, 2, settings={"upscaler_mode": "performance"})
        number, _path, info = kelvaroq.select_step(self.job, self.games("reference", "value", "reference"), False,
                                                   self.block)
        self.assertEqual(number, 1)
        self.assertIn("no reference is complete", info["reason"])
        self.assertIsNone(kelvaroq.select_step(os.path.join(self.temp, "none"), None, False, self.block))


# ---------------------------------------------------------------- whole runs against the stand-in

class AdapterRunTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-run-")
        self.run_dir = os.path.join(self.temp, "runs", "20260101T090000Z-kelvaroq-a")
        self.lines = []

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def run_adapter(self, chosen, zones=(1,), warm=False, capture=None, events=None, **options):
        cfg = fake_cfg(self.temp, **options)
        self.capture = capture or StubCapture()
        started = time.monotonic()
        extra = {} if events is None else {"on_event": lambda type, **data: events.append((type, data))}
        result = kelvaroq.run_kelvaroq(cfg, chosen, list(zones), warm, self.run_dir, self.capture, self.lines.append,
                                       **extra)
        self.elapsed = time.monotonic() - started
        self.info = result["runner"]["kelvaroq"]
        json.dumps(result)
        for key in ("runner", "provider", "input", "passes", "command", "env", "timeline_qpc", "status", "failure",
                    "flags", "capture"):
            self.assertIn(key, result)
        self.assertEqual((result["provider"], result["input"]), ("kelvaroq", "kelvaroq"))
        self.assertEqual((result["runner"]["name"], result["runner"]["exe_name"]), ("kelvaroq", "kelvaroq-engine.exe"))
        return result

    def imported(self, relative):
        return os.path.join(self.run_dir, "kelvaroq", relative.replace("/", os.sep))

    def test_complete_matrix_run_imports_the_first_reference(self):
        result = self.run_adapter(preset(), zones=(1, 2))
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertIsNone(result["failure"])
        self.assertIn("kelvaroq_matrix_job", result["flags"])
        self.assertIn("kelvaroq_panel_shown", result["flags"])
        self.assertEqual(self.capture.calls, ["start", "stop"])
        self.assertEqual(result["capture"]["capture_exit"], 0)
        self.assertEqual([(p["pass"], p["zone"], p["name"], p["measured"]) for p in result["passes"]],
                         [(1, 1, "island-road", True), (2, 2, "downtown", True)])
        self.assertEqual(self.info["mode"], "matrix")
        self.assertEqual(self.info["route"]["route"], "matrix")
        self.assertEqual(self.info["step"], 1)
        self.assertEqual(self.info["step_choice"]["role"], "reference")
        self.assertTrue(self.info["step_choice"]["settings_match"])
        self.assertEqual([entry["role"] for entry in self.info["plan"]["games"]], ["reference", "reference"])
        applied = result["runner"]["applied"]
        with open(self.imported("bench-settings.json"), "r", encoding="utf-8") as handle:
            self.assertEqual(applied, json.load(handle))
        self.assertEqual((applied["resolution"], applied["upscaler"], applied["upscaler_mode"],
                          applied["frame_rate_cap"]), ("3840x2160", "dlss", "quality", 60))
        self.assertEqual(self.info["applied_file"], "kelvaroq/bench-settings.json")
        self.assertTrue(all(row["match"] is not False for row in self.info["applied_vs_asked"]))
        self.assertFalse(self.info["pure"])
        for name in kelvaroq.IMPORT_REQUIRED + ("p1-flight-camera.csv", "p2-flight-camera.csv", "matrix.json",
                                                "steps/step-2/bench-settings.json", "engine.log", "launcher.log"):
            self.assertTrue(os.path.isfile(self.imported(name)), name)
        xml = self.info["title_settings_xml"]
        self.assertEqual(xml["file"], "kelvaroq/data/7952987A/storage/settings/settings.xml")
        self.assertTrue(os.path.isfile(os.path.join(self.run_dir, xml["file"].replace("/", os.sep))))
        self.assertTrue(os.path.isfile(self.imported("steps/step-2/" + kelvaroq.TITLE_SETTINGS_XML)))
        summary = kelvaroq.scenario_summary(self.imported("scenario.jsonl"))
        self.assertEqual(summary["passes_finished"], [1, 2])
        self.assertIsNotNone(result["runner"]["process_id"])
        timeline = result["timeline_qpc"]
        self.assertLess(timeline["runner_started"], timeline["first_event"])
        self.assertLessEqual(timeline["first_event"], timeline["finished"])
        self.assertLessEqual(timeline["finished"], timeline["runner_exited"])
        self.assertIsNotNone(timeline["hook_ready"])
        with open(os.path.join(self.run_dir, "kelvaroq-cli.jsonl"), "r", encoding="utf-8") as handle:
            events = [json.loads(line)["event"] for line in handle if line.strip()]
        self.assertEqual((events[0], events[-1]), ("plan", "result"))
        self.assertTrue(any("imported game: step-1" in line for line in self.lines))

    def test_the_session_logs_and_the_profile_container_are_recorded(self):
        result = self.run_adapter(preset(), zones=(1,))
        self.assertEqual(result["status"], "complete", result["failure"])
        # A matrix of two games: the second start renamed the first game's session.log.
        for name in kelvaroq.SESSION_LOGS:
            self.assertIn(name, self.info["imported"])
            self.assertTrue(os.path.isfile(self.imported(name)), name)
        with open(self.imported("session.log"), "r", encoding="utf-8") as handle:
            self.assertIn("the title's first settings apply: ours put in: ", handle.read())
        container = result["profile_container"]
        self.assertTrue(container["in_place"])
        self.assertEqual(container["versions"], ["v1"])
        self.assertEqual(container["files"], 3)
        self.assertEqual(len(container["sha256"]), 64)
        self.assertIsNone(container["same_as_vendor"])      # no profile of rbench's own in the stand-in's work folder

    def test_a_session_log_older_than_the_run_is_not_imported(self):
        source = os.path.join(self.temp, "kelvaroq-run")
        data = os.path.join(self.temp, "kelvaroq-data")
        os.makedirs(source)
        os.makedirs(data)
        for name in kelvaroq.SESSION_LOGS:
            with open(os.path.join(data, name), "w", encoding="utf-8") as handle:
                handle.write("settings       the title's first settings apply: nothing of ours in it\n")
        old = time.time() - 3600
        os.utime(os.path.join(data, "session-previous.log"), (old, old))
        imported = kelvaroq.import_run(source, self.run_dir, data, time.time() - 60)
        self.assertIn("session.log", imported["files"])
        self.assertNotIn("session-previous.log", imported["files"])
        self.assertEqual(kelvaroq.profile_container_record(source, {})["in_place"], False)

    def test_the_profile_container_is_compared_with_the_one_rbenchs_runs_use(self):
        below = ("7952987A", "saves", "0009000000000001", "00000000-0000-0000-0000-00007952987a",
                 "SettingsProfileSettings~00000000000000aa", "v1")
        files = (("0", b"constructed payload"), ("1", b"constructed header"), ("manifest", b"constructed manifest"))
        source = os.path.join(self.temp, "kelvaroq-run")
        for name, data in files:
            write_file(os.path.join(source, "data", *below, name), data)
        record = kelvaroq.profile_container_record(source, {})
        self.assertTrue(record["in_place"], record)
        self.assertEqual((record["versions"], record["files"]), (["v1"], 3))
        self.assertEqual((record["vendor_sha256"], record["same_as_vendor"]), (None, None), "no work folder")
        # An older setup's copy in the work folder's vendor\profile (datadir.find_container, read only).
        work = os.path.join(self.temp, "work")
        for name, data in files:
            write_file(os.path.join(work, "vendor", "profile", *below, name), data)
        record = kelvaroq.profile_container_record(source, {"work_dir": work})
        self.assertEqual(record["vendor_sha256"], record["sha256"])
        self.assertIs(record["same_as_vendor"], True)
        cfg = {"work_dir": work}
        for found, expected in (({"state": "ok", "sha256": record["sha256"]}, True),
                                ({"state": "ok", "sha256": "0" * 64}, False),
                                ({"state": "bad", "sha256": record["sha256"]}, None),
                                ({"state": "missing", "sha256": None}, None)):
            with self.subTest(found=found["state"]), \
                    mock.patch.object(kelvaroq.datadir, "find_container", return_value=found):
                self.assertIs(kelvaroq.profile_container_record(source, cfg)["same_as_vendor"], expected)
        with mock.patch.object(kelvaroq.datadir, "find_container", side_effect=OSError("unreadable")):
            self.assertIsNone(kelvaroq.profile_container_record(source, cfg)["same_as_vendor"])

    def test_a_throwaway_game_is_not_imported(self):
        result = self.run_adapter(preset(), mode="throwaway")
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertEqual(self.info["step"], 2)
        self.assertEqual(self.info["steps"][0]["role"], "throwaway")
        self.assertIn("throwaway", self.info["step_choice"]["reason"])
        self.assertTrue(any("throwaway game" in line for line in self.lines))

    def test_a_game_kelvaroq_failed_itself_is_not_complete(self):
        # Review finding F4: the job says done and every flight finished, but Kelvaroq failed the game itself.
        result = self.run_adapter(preset(), zones=(1, 2), mode="own-failed")
        self.assertEqual(result["status"], "incomplete", result["failure"])
        self.assertEqual(result["failure"]["code"], "kelvaroq_game_not_complete")
        self.assertIn("freeze", result["failure"]["detail"])
        self.assertIn("kelvaroq_game_not_complete", result["flags"])
        self.assertEqual(self.info["own"]["status"], "failed")

    def test_a_game_after_an_earlier_one_is_flagged(self):
        # Review finding F9: the imported game followed an earlier game of the job (here step-1, which Kelvaroq
        # failed itself), so it was not flown cold as the source runners' are.
        result = self.run_adapter(preset(), zones=(1,), mode="step1-own-failed")
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertEqual(self.info["step"], 2)
        self.assertEqual(self.info["step_choice"]["games_before"], 1)
        self.assertIn("kelvaroq_after_earlier_game", result["flags"])
        self.assertNotIn("kelvaroq_game_not_complete", result["flags"])

    def test_the_harness_can_stop_the_benchmark(self):
        # Review findings S1 and S2: bench.py stop's marker and a closing console reach the adapter, which ends
        # Kelvaroq's job itself; kelvaroq-cli's process id is handed out for the lock.
        cfg = fake_cfg(self.temp, mode="hang")
        started = []
        asked = {"at": time.monotonic() + 2.0}

        def should_abort():
            return ("stop_requested", "a stop was requested by the user") if time.monotonic() >= asked["at"] else None

        result = kelvaroq.run_kelvaroq(cfg, preset(), [1, 2], False, self.run_dir, StubCapture(), self.lines.append,
                                       should_abort=should_abort, on_started=started.append)
        self.assertEqual(result["status"], "aborted")
        self.assertEqual(result["failure"]["code"], "stop_requested")
        # The app's Stop and rbench-cli stop write the same marker; the old command name is not said (contracts-4).
        self.assertTrue(result["failure"]["detail"].startswith(kelvaroq.STOP_REQUESTED_WORDS + "; "),
                        result["failure"]["detail"])
        self.assertNotIn("bench.py", result["failure"]["detail"])
        self.assertIn("kelvaroq_stop_requested", result["flags"])
        self.assertEqual(len(started), 1)
        self.assertEqual(result["runner"]["kelvaroq"]["cli_process_id"], started[0])

    def test_a_closing_console_stops_at_once(self):
        cfg = fake_cfg(self.temp, mode="hang-hard")
        asked = {"at": time.monotonic() + 2.0}

        def should_abort():
            return ("console_closed", "the console window was closed") if time.monotonic() >= asked["at"] else None

        began = time.monotonic()
        started = []
        result = kelvaroq.run_kelvaroq(cfg, preset(), [1, 2], False, self.run_dir, StubCapture(), self.lines.append,
                                       should_abort=should_abort, hurry=lambda: time.monotonic() >= asked["at"],
                                       on_started=started.append)
        # In a hurry the adapter leaves kelvaroq-cli to Kelvaroq's own stop; this stand-in ignores it.
        self.addCleanup(subprocess.run, ["taskkill", "/F", "/T", "/PID", str(started[0])],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertLess(time.monotonic() - began, 6.0, "Windows gives a closing console about 5 s")
        self.assertEqual((result["status"], result["failure"]["code"]), ("aborted", "console_closed"))
        self.assertIn("capture_aborted", result["flags"])

    def test_the_reference_with_the_asked_values_is_imported(self):
        result = self.run_adapter(preset(), mode="step1-differs")
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertEqual(self.info["step"], 2)
        self.assertEqual(result["runner"]["applied"]["resolution"], "3840x2160")
        self.assertEqual(self.info["steps"][0]["settings_differ"], ["resolution"])
        self.assertNotIn("kelvaroq_settings_differ", result["flags"])

    def test_profile_route_is_one_plain_game(self):
        result = self.run_adapter(preset(profile="rbench-a"), zones=(1,), warm=True)
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertEqual(self.info["route"]["route"], "profile")
        self.assertEqual(self.info["route"]["probe"]["state"], "matches")
        self.assertEqual(self.info["mode"], "run")
        self.assertNotIn("kelvaroq_matrix_job", result["flags"])
        command = result["command"]
        self.assertIn("--profile", command)
        self.assertIn("--warm", command)
        self.assertNotIn("--set", command)
        self.assertEqual([(p["pass"], p["zone"], p["measured"]) for p in result["passes"]],
                         [(1, 1, False), (2, 1, True)])
        self.assertIsNone(self.info["job_folder"])
        self.assertFalse(self.info["run_folder"].endswith("-sweep"))
        self.assertEqual(result["runner"]["applied"]["upscaler_mode"], "quality")

    def test_the_run_screen_gets_the_typed_events_of_a_kelvaroq_run(self):
        # Review contracts-3: the stage timeline (design 6, 7.3.4) is built from capture_ready, runner_started,
        # loading, world_reached, pass (started, finished) and runner_stopped; Kelvaroq's progress lines give them.
        events = []
        result = self.run_adapter(preset(profile="rbench-a"), zones=(1, 4), warm=True, events=events)
        self.assertEqual(result["status"], "complete", result["failure"])
        kinds = [kind for kind, _data in events]
        collapsed = [kind for number, kind in enumerate(kinds) if not number or kinds[number - 1] != kind]
        self.assertEqual(collapsed, ["capture_ready", "runner_started", "loading", "world_reached", "pass",
                                     "runner_stopped"], kinds)
        passes = [(data["pass"], data["zone"], data["name"], data["phase"], data["measured"])
                  for kind, data in events if kind == "pass"]
        expected = []
        for number, zone, name, measured in ((1, 1, "island-road", False), (2, 4, "port-road", False),
                                             (3, 1, "island-road", True), (4, 4, "port-road", True)):
            expected += [(number, zone, name, "started", measured), (number, zone, name, "finished", measured)]
        self.assertEqual(passes, expected)
        planned = {data["pass"]: data["planned_s"] for kind, data in events if kind == "pass"}
        self.assertEqual(planned, {entry["pass"]: entry["seconds"] for entry in result["passes"]})
        started = next(data for kind, data in events if kind == "runner_started")
        self.assertEqual(sorted(started), ["deadline_s", "first_start", "pid"])
        self.assertEqual(started["pid"], self.info["cli_process_id"], "a stand-in without an engine: its own pid")
        self.assertEqual(events[-1], ("runner_stopped", {"how": "ended", "exit_code": 0}))
        self.assertEqual(sorted(next(data for kind, data in events if kind == "loading")),
                         ["accepts", "deadline_s", "pipelines", "seconds"])

    def test_a_stopped_run_ends_its_pass_as_failed(self):
        events = []
        cfg = fake_cfg(self.temp, mode="hang")
        asked = {}

        def should_abort():
            if any(kind == "pass" for kind, _data in events):
                asked.setdefault("at", time.monotonic())
            return ("stop_requested", "a stop was requested by the user") if asked else None

        result = kelvaroq.run_kelvaroq(cfg, preset(profile="rbench-a"), [1, 2], False, self.run_dir, StubCapture(),
                                       self.lines.append, should_abort=should_abort,
                                       on_event=lambda type, **data: events.append((type, data)))
        self.assertEqual(result["status"], "aborted", result["failure"])
        phases = [(data["pass"], data["phase"]) for kind, data in events if kind == "pass"]
        self.assertEqual(phases[-1][1], "failed", phases)
        self.assertEqual(events[-1][0], "runner_stopped")

    def test_a_missing_profile_falls_back_to_the_matrix_and_says_how_to_save_it(self):
        result = self.run_adapter(preset(profile="rbench-a"), mode="no-profile")
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertEqual(self.info["route"]["route"], "matrix")
        self.assertEqual(self.info["route"]["probe"]["state"], "absent")
        self.assertIn("kelvaroq_profile_absent", result["flags"])
        self.assertIn("kelvaroq_matrix_job", result["flags"])
        self.assertNotIn("--profile", result["command"])
        document = os.path.join(self.temp, "work", "kelvaroq-profiles", "rbench-a.json")
        self.assertTrue(os.path.isfile(document))
        self.assertTrue(any("profile save" in line and document in line for line in self.lines))

    def test_a_profile_without_the_asked_values_falls_back_to_the_matrix(self):
        other = dict(SET_A, resolution="2560x1440")
        other.pop("frame_rate_cap")
        result = self.run_adapter(preset(profile="rbench-a"), profiles={"rbench-a": other})
        self.assertEqual(self.info["route"]["route"], "matrix")
        self.assertEqual(self.info["route"]["probe"]["state"], "differs")
        self.assertEqual(self.info["route"]["probe"]["differences"],
                         [{"key": "resolution", "asked": "3840x2160", "profile": "2560x1440"}])
        self.assertIn("kelvaroq_profile_differs", result["flags"])
        self.assertEqual(result["status"], "complete", result["failure"])

    def test_a_missing_profile_without_set_fails_with_the_instruction(self):
        result = self.run_adapter(preset(profile="rbench-a", settings={}), mode="no-profile")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_profile_missing")
        self.assertIn("profile save", result["failure"]["detail"])
        self.assertIn("[not_found]", result["failure"]["detail"])
        self.assertEqual(self.capture.calls, ["start", "stop"])

    def test_an_error_line_with_a_reason(self):
        result = self.run_adapter(PLAIN, mode="error:pc_busy")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_busy")
        self.assertIn("[pc_busy]", result["failure"]["detail"])
        self.assertIn("exit code 4", result["failure"]["detail"])
        self.assertEqual(self.info["error"]["reason_id"], "pc_busy")
        self.assertEqual(self.capture.calls, ["start", "stop"])
        self.assertEqual(self.info["imported"], [])

    def test_a_non_zero_exit_without_a_result(self):
        result = self.run_adapter(preset(profile="rbench-a"), mode="exit:1", profiles={"rbench-a": SET_A})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_failed")
        self.assertIn("exit code 1", result["failure"]["detail"])
        self.assertIsNone(self.info["result"])
        with open(os.path.join(self.run_dir, "kelvaroq-cli.stderr.txt"), "r", encoding="utf-8") as handle:
            self.assertIn("did not start", handle.read())

    def test_a_time_out_stops_the_benchmark_in_the_documented_way(self):
        result = self.run_adapter(preset(profile="rbench-a"), zones=(1, 2), mode="hang", timeout_s=4)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["failure"]["code"], "kelvaroq_timeout")
        self.assertIn("kelvaroq_stop_requested", result["flags"])
        self.assertNotIn("kelvaroq_cli_killed", result["flags"])
        self.assertEqual(self.info["exit_code"], 5)
        self.assertEqual(self.info["stop_exit_code"], 0)
        self.assertEqual(self.info["stop_answer"], "requested")
        self.assertLess(self.elapsed, 60)
        self.assertEqual(kelvaroq.scenario_summary(self.imported("scenario.jsonl"))["passes_finished"], [1])

    def test_a_time_out_in_a_matrix_imports_what_its_first_game_flew(self):
        result = self.run_adapter(preset(), zones=(1, 2), mode="hang", timeout_s=4)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["failure"]["code"], "kelvaroq_timeout")
        self.assertEqual(self.info["step"], 1)
        self.assertIn("no reference is complete", self.info["step_choice"]["reason"])
        self.assertEqual(kelvaroq.scenario_summary(self.imported("scenario.jsonl"))["passes_finished"], [1])

    def test_a_result_whose_folder_is_missing(self):
        result = self.run_adapter(PLAIN, mode="no-folder")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_folder_missing")
        self.assertIsNone(self.info["run_folder"])

    def test_a_result_without_folder_is_found_as_the_newest_new_folder(self):
        result = self.run_adapter(PLAIN, mode="hidden-folder")
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertIn("kelvaroq_folder_guessed", result["flags"])
        self.assertEqual(result["runner"]["applied"]["standard"], "gpu")

    def test_not_ready_refuses_before_the_capture(self):
        result = self.run_adapter(preset(), status={"window": "open", "window_state": "library"})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_not_ready")
        self.assertIn("close the launcher runner first", result["failure"]["detail"])
        self.assertEqual(self.capture.calls, [])

    def test_a_capture_that_cannot_start(self):
        result = self.run_adapter(preset(), capture=StubCapture(fail_start=True))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "capture_failed")
        self.assertEqual(self.capture.calls, ["start", "abort"])

    def test_a_missing_command_line(self):
        result = self.run_adapter(preset(), cli=[os.path.join(self.temp, "nowhere", "kelvaroq-cli.exe")])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_not_installed")

    def test_an_unsupported_version_fails_before_anything_starts(self):
        install, data = fake_installation(self.temp, notes_version="0.4.0")
        cfg = {"work_dir": os.path.join(self.temp, "work"), "fake": False,
               "kelvaroq": {"install_dir": install, "data_dir": data}}
        capture = StubCapture()
        with NothingStarted(self):
            result = kelvaroq.run_kelvaroq(cfg, preset(), [1], False, self.run_dir, capture, self.lines.append)
        self.assertEqual((result["status"], result["failure"]["code"]), ("failed", "kelvaroq_unsupported_version"))
        self.assertIn("unsupported version", result["failure"]["detail"])
        self.assertEqual(capture.calls, [])

    def test_a_bad_preset(self):
        result = self.run_adapter({"kelvaroq": {"console": "ps5"}})
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["failure"]["code"], "kelvaroq_preset")


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-probe-")

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_probe_command_is_the_documented_matrix_dry_run(self):
        cfg = fake_cfg(self.temp)
        command = kelvaroq.probe_command(cfg, preset(profile="rbench-a"), [1, 2])
        self.assertEqual(command[len(cfg["kelvaroq"]["cli"]):],
                         ["bench", "1", "--zones", "1,2", "--profile", "rbench-a", "--console", "series-x",
                          "--matrix", "texture_detail=full,1 level down", "--dry-run", "--json"])

    def test_states(self):
        self.assertEqual(kelvaroq.probe_profile(fake_cfg(self.temp), preset(), [1])["state"], "not_checked")
        self.assertEqual(kelvaroq.probe_profile(fake_cfg(self.temp), preset(profile="p", settings={}), [1])["state"],
                         "not_checked")
        self.assertEqual(kelvaroq.probe_profile(fake_cfg(self.temp), preset(profile="p"), [1])["state"], "matches")
        absent = kelvaroq.probe_profile(fake_cfg(self.temp, mode="no-profile"), preset(profile="p"), [1])
        self.assertEqual((absent["state"], absent["exit_code"]), ("absent", 2))
        missing = fake_cfg(self.temp, cli=[os.path.join(self.temp, "kelvaroq-cli.exe")])
        self.assertEqual(kelvaroq.probe_profile(missing, preset(profile="p"), [1])["state"], "unknown")
        partial = dict(SET_A)
        del partial["scaling_mode"]
        partial.pop("frame_rate_cap")
        differs = kelvaroq.probe_profile(fake_cfg(self.temp, profiles={"p": partial}), preset(profile="p"), [1])
        self.assertEqual(differs["state"], "differs")
        self.assertEqual(differs["differences"][0]["key"], "scaling_mode")
        self.assertIsNone(differs["differences"][0]["profile"])


# ---------------------------------------------------------------- detection (files only)

def write_file(path, data=b""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def fake_installation(root, notes_version="0.3.9-test.1", engine=True, save=True):
    """A constructed Kelvaroq installation and data folder: placeholder files, no Kelvaroq bytes."""
    install = os.path.join(root, "local", "Programs", "Kelvaroq")
    write_file(os.path.join(install, "kelvaroq-cli.exe"), b"MZ constructed starter")
    if notes_version:
        write_file(os.path.join(install, "RELEASE_NOTES.md"), "# Kelvaroq %s\n\nConstructed notes.\n" % notes_version)
    if engine:
        write_file(os.path.join(install, "native", "kelvaroq-engine.exe"), b"MZ constructed engine")
    if save:
        write_file(os.path.join(install, "native", "benchmark", "virage", "save", "slot", "data.bin"), b"constructed save")
    data = os.path.join(root, "roaming", "Kelvaroq")
    os.makedirs(os.path.join(data, "benchmarks"), exist_ok=True)
    return install, data


class NothingStarted:
    """Fails the test when anything tries to start a process through the adapter's subprocess module."""

    def __init__(self, case):
        self.case = case
        self.patches = [mock.patch.object(kelvaroq.subprocess, "Popen", side_effect=self.refuse),
                        mock.patch.object(kelvaroq.subprocess, "run", side_effect=self.refuse)]

    def refuse(self, *args, **_kwargs):
        self.case.fail("a process was started: %r" % (args[:1],))

    def __enter__(self):
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *_exc):
        for patch in self.patches:
            patch.stop()
        return False


class DetectTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-detect-")
        self.environ = {"LOCALAPPDATA": os.path.join(self.temp, "local"),
                        "APPDATA": os.path.join(self.temp, "roaming")}

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_a_fake_installation_gives_version_and_paths_and_starts_nothing(self):
        install, data = fake_installation(self.temp)
        cfg = {"kelvaroq": {"mode": "auto", "install_dir": install, "data_dir": data}}
        with NothingStarted(self):
            info = kelvaroq.detect(cfg, environ={})
        self.assertTrue(info["installed"], info)
        self.assertIsNone(info["reason"])
        self.assertFalse(info["stand_in"])
        self.assertEqual((info["version"], info["version_source"]), ("0.3.9-test.1", "RELEASE_NOTES.md heading"))
        self.assertEqual(info["install_dir"], install)
        self.assertEqual(info["cli"], os.path.join(install, "kelvaroq-cli.exe"))
        self.assertEqual(info["engine_exe"], os.path.join(install, "native", "kelvaroq-engine.exe"))
        self.assertEqual(info["data_dir"], data)
        self.assertEqual(info["bundled_save"], os.path.join(install, "native", "benchmark", "virage", "save"))
        self.assertIs(info["supported"], True)
        self.assertIn("supported version", info["support"])
        self.assertEqual(info["problems"], [])
        json.dumps(info)

    def test_versions_of_another_series_are_unsupported(self):
        table = [("0.3.9-test.1", True), ("0.3.0", True), ("v0.3.12", True), ("0.3", True), ("0.4.0", False),
                 ("0.30.1", False), ("1.0.0", False), ("0.2.9-test.3", False), ("stand-in", True),
                 (None, None), ("", None), ("nightly", None)]
        for version, expected in table:
            with self.subTest(version=version):
                supported, words = kelvaroq.version_support(version)
                self.assertIs(supported, expected)
                self.assertTrue(words)
                if expected is False:
                    self.assertIn("unsupported version", words)
                    self.assertIn("0.3.x", words)

    def test_an_unsupported_installation_is_detected_and_refused_before_anything_starts(self):
        install, data = fake_installation(self.temp, notes_version="0.4.0-test.2")
        cfg = {"work_dir": os.path.join(self.temp, "work"), "kelvaroq": {"install_dir": install, "data_dir": data}}
        with NothingStarted(self):
            info = kelvaroq.detect(cfg, environ={})
            problems = kelvaroq.preflight(cfg, preset(), [1], False)
        self.assertTrue(info["installed"], info)
        self.assertIs(info["supported"], False)
        self.assertEqual(info["problems"], [info["support"]])
        self.assertEqual(problems, [info["support"]])
        self.assertIn("unsupported version", problems[0])
        json.dumps(info)

    def test_a_supported_or_unknown_version_is_not_refused_for_its_version(self):
        for notes in ("0.3.9-test.1", None):
            install, data = fake_installation(os.path.join(self.temp, str(notes)), notes_version=notes)
            cfg = {"work_dir": os.path.join(self.temp, "work"), "kelvaroq": {"install_dir": install, "data_dir": data}}
            with self.subTest(version=notes), \
                    mock.patch.object(kelvaroq, "read_status", side_effect=kelvaroq.KelvaroqError("status read")):
                self.assertIsNone(kelvaroq._Context(cfg).version_problem())
                self.assertEqual(kelvaroq.preflight(cfg, preset(), [1], False), ["status read"])

    def test_the_default_folders_follow_localappdata_and_appdata(self):
        install, data = fake_installation(self.temp)
        for cfg in ({}, {"kelvaroq": {"mode": "auto", "install_dir": None, "data_dir": None}},
                    {"kelvaroq": {"install_dir": "%LOCALAPPDATA%\\Programs\\Kelvaroq",
                                  "data_dir": "%APPDATA%\\Kelvaroq"}}):
            with self.subTest(cfg=cfg), NothingStarted(self):
                info = kelvaroq.detect(cfg, environ=self.environ)
                self.assertTrue(info["installed"], info)
                self.assertEqual((info["install_dir"], info["data_dir"]), (install, data))

    def test_none_installed_says_so_and_starts_nothing(self):
        for environ, install in ((self.environ, os.path.join(self.temp, "local", "Programs", "Kelvaroq")),
                                 ({}, None)):
            with self.subTest(install=install), NothingStarted(self):
                info = kelvaroq.detect({"kelvaroq": {"mode": "auto", "install_dir": None, "data_dir": None}},
                                       environ=environ)
                self.assertFalse(info["installed"])
                self.assertEqual(info["reason"], "launcher runner not found (optional)")
                self.assertEqual(info["install_dir"], install)
                for key in ("version", "cli", "engine_exe", "data_dir", "bundled_save"):
                    self.assertIsNone(info[key], key)

    def test_an_installation_without_engine_save_or_data_folder_names_what_is_missing(self):
        install, _data = fake_installation(self.temp, notes_version=None, engine=False, save=False)
        info = kelvaroq.detect({"kelvaroq": {"install_dir": install,
                                             "data_dir": os.path.join(self.temp, "no-data")}}, environ={})
        self.assertTrue(info["installed"])
        self.assertIsNone(info["version"])
        self.assertIn("not found", info["version_source"])
        self.assertIsNone(info["engine_exe"])
        self.assertIsNone(info["data_dir"])
        self.assertIsNone(info["bundled_save"])
        self.assertEqual(len(info["problems"]), 2, info["problems"])

    def test_the_version_resource_of_kelvaroq_exe_comes_first(self):
        python = os.path.join(sys.base_prefix, "python.exe")
        if os.name != "nt" or not os.path.isfile(python):
            self.skipTest("needs Windows and the interpreter's python.exe (an executable with a version resource)")
        install, _data = fake_installation(self.temp)
        shutil.copyfile(python, os.path.join(install, "the launcher runner.exe"))
        with NothingStarted(self):
            info = kelvaroq.detect({"kelvaroq": {"install_dir": install}}, environ={})
        self.assertEqual(info["version_source"], "Kelvaroq.exe product version")
        self.assertTrue(info["version"].startswith("%d.%d" % sys.version_info[:2]), info["version"])

    def test_switched_off_reads_nothing(self):
        install, data = fake_installation(self.temp)
        cfg = {"kelvaroq": {"mode": "off", "install_dir": install, "data_dir": data}}
        with NothingStarted(self), mock.patch.object(kelvaroq.os.path, "isfile", side_effect=AssertionError):
            info = kelvaroq.detect(cfg, environ={})
        self.assertFalse(info["installed"])
        self.assertEqual(info["mode"], "off")
        self.assertIn("switched off", info["reason"])
        self.assertIn("switched off", kelvaroq._Context(cfg).cli_problem())

    def test_the_stand_in_is_detected_as_such(self):
        info = kelvaroq.detect(fake_cfg(self.temp))
        self.assertTrue(info["installed"] and info["stand_in"], info)
        self.assertIs(info["supported"], True)
        info = kelvaroq.detect(fake_cfg(self.temp, cli=[os.path.join(self.temp, "nowhere.exe")]))
        self.assertFalse(info["installed"])
        self.assertIsNone(info["supported"])
        self.assertIn("stand-in", info["reason"])
        info = kelvaroq.detect({"work_dir": self.temp, "fake": True})
        self.assertTrue(info["installed"] and info["stand_in"], info)
        # The stand-in lives in the package (an installed app has no tests folder): review packaging-5.
        self.assertEqual(info["cli"], os.path.join(os.path.dirname(os.path.abspath(kelvaroq.__file__)),
                                                   "fake_kelvaroq_cli.py"))
        self.assertTrue(os.path.isfile(info["cli"]))

    def test_the_stand_in_offers_a_constructed_bundled_save(self):
        # Review contracts-1: in fake mode a Kelvaroq parity job needs the stand-in's bundled save; it is made of
        # constructed containers, the same bytes in every data root, and imports as Kelvaroq's own would.
        from rbench import save
        found = []
        for name in ("one", "two"):
            cfg = {"work_dir": os.path.join(self.temp, name), "fake": True}
            info = kelvaroq.detect(cfg)
            folder = info["bundled_save"]
            self.assertEqual(folder, os.path.join(cfg["work_dir"], "fake", "kelvaroq-save"))
            self.assertEqual(os.listdir(folder), ["7952987A"])
            self.assertEqual(save.check_save_tree(folder, "kelvaroq-bundled"), [])
            record = save.import_kelvaroq_save(cfg, info)
            self.assertEqual(record["kind"], "kelvaroq-bundled")
            self.assertEqual(record["sha256"], kelvaroq._tree_sha256(folder))
            found.append(record["sha256"])
            self.assertEqual(kelvaroq.detect(cfg)["bundled_save"], folder, "written once, then found")
        self.assertEqual(found[0], found[1])
        self.assertIsNone(kelvaroq.detect(fake_cfg(self.temp))["bundled_save"], "an explicit stand-in has none")

    def test_a_fake_mode_run_records_the_stand_ins_bundled_save(self):
        cfg = {"work_dir": os.path.join(self.temp, "work"), "fake": True}
        run_dir = os.path.join(self.temp, "runs", "20260101T090000Z-kelvaroq-a-taa1")
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": SPEED}):
            folder = kelvaroq.detect(cfg)["bundled_save"]
            result = kelvaroq.run_kelvaroq(cfg, preset(profile="rbench-a"), [1], False, run_dir, StubCapture(),
                                           [].append)
        self.assertEqual(result["status"], "complete", result["failure"])
        self.assertEqual((result["save"]["kind"], result["save"]["sha256"]),
                         ("kelvaroq-bundled", kelvaroq._tree_sha256(folder)))
        self.assertTrue(result["hook_pack"]["kelvaroq_own"])
        # The record says how fast the stand-in flew, as a fake runner's does: the checks judge the quarters by it.
        self.assertEqual(result["env"], {"RBENCH_FAKE_SPEED": "%g" % float(SPEED)})
        self.assertEqual(result["fake"]["speed"], float(SPEED))
        self.assertIn("fake", result["flags"])
        self.assertEqual(checks_api.fake_speed(result), float(SPEED))

    def test_an_explicit_stand_in_records_no_fake_speed(self):
        run_dir = os.path.join(self.temp, "runs", "20260101T090000Z-kelvaroq-a-taa2")
        result = kelvaroq.run_kelvaroq(fake_cfg(self.temp), preset(profile="rbench-a"), [1], False, run_dir,
                                       StubCapture(), [].append)
        self.assertEqual(result["env"], {})
        self.assertNotIn("fake", result)
        self.assertNotIn("fake", result["flags"])

    def test_the_stand_in_runs_from_an_installed_layout(self):
        # Review packaging-5: an installed app has no tests folder and its sys.executable is the launcher; fake
        # mode starts the packaged stand-in with paths.python_exe() (<install>\runtime\python.exe).
        install = os.path.join(self.temp, "inst")
        app = os.path.join(install, "app")
        shutil.copytree(os.path.join(REPO, "rbench"), os.path.join(app, "rbench"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.assertFalse(os.path.exists(os.path.join(app, "tests")))
        runtime = os.path.join(install, "runtime")
        os.makedirs(runtime)
        redirector = os.path.join(sys.base_prefix, "Lib", "venv", "scripts", "nt", "python.exe")
        if not os.path.isfile(redirector):
            self.skipTest("this Python has no venv redirector to stand in for runtime\\python.exe")
        shutil.copy2(redirector, os.path.join(runtime, "python.exe"))
        with open(os.path.join(runtime, "pyvenv.cfg"), "w", encoding="utf-8") as handle:
            handle.write("home = %s\ninclude-system-site-packages = false\nversion = %d.%d.%d\n" % (
                sys.base_prefix, *sys.version_info[:3]))
        code = ("import json, subprocess, sys; sys.path.insert(0, sys.argv[1]); from rbench import kelvaroq; "
                "cfg = {'work_dir': sys.argv[2], 'fake': True}; context = kelvaroq._Context(cfg); "
                "info = kelvaroq.detect(cfg); "
                "done = subprocess.run(context.cli + ['status', '--json'], capture_output=True, timeout=120); "
                "print(json.dumps({'cli': context.cli, 'installed': info['installed'], 'reason': info['reason'], "
                "'exit': done.returncode, 'out': done.stdout.decode('utf-8', 'replace')}))")
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("RBENCH_")}
        env["RBENCH_LAUNCHER"] = os.path.join(install, "rbench-cli.exe")
        done = subprocess.run([os.path.join(runtime, "python.exe"), "-I", "-c", code, app,
                               os.path.join(self.temp, "data")], capture_output=True, timeout=300, env=env,
                              stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        output = (done.stdout + done.stderr).decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, output)
        answer = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
        self.assertTrue(answer["installed"], answer)
        self.assertEqual(answer["cli"][0], os.path.join(runtime, "python.exe"))
        self.assertEqual(answer["cli"][3], os.path.join(app, "rbench", "fake_kelvaroq_cli.py"))
        self.assertEqual(answer["exit"], 0, answer)
        self.assertIn('"command":"status"', answer["out"])

    def test_a_stand_in_watches_a_process_name_no_kelvaroq_process_has(self):
        self.assertEqual(kelvaroq.watched_exe(fake_cfg(self.temp)), STAND_IN_ENGINE)
        self.assertEqual(kelvaroq.watched_exe({"work_dir": self.temp, "fake": True}), STAND_IN_ENGINE)
        self.assertEqual(kelvaroq.watched_exe({"kelvaroq": {"install_dir": self.temp}}), "kelvaroq-engine.exe")

    def test_install_record_hashes_the_installation_read_only(self):
        install, _data = fake_installation(self.temp)
        virage = os.path.join(install, "native", "benchmark", "virage")
        write_file(os.path.join(virage, "shvi", "shvi_core.dll"), b"constructed hook")
        before = sorted(os.walk(install))
        record = kelvaroq.install_record({"kelvaroq": {"install_dir": install}})
        self.assertEqual(sorted(os.walk(install)), before)
        self.assertEqual(record["hook_sha256"], hashlib.sha256(b"constructed hook").hexdigest())
        self.assertIsNone(record["plugin_sha256"])
        line = "slot/data.bin\t%d\t%s\n" % (len(b"constructed save"), hashlib.sha256(b"constructed save").hexdigest())
        self.assertEqual(record["save_sha256"], hashlib.sha256(line.encode("utf-8")).hexdigest())
        parts = kelvaroq.record_parts(record, {"save": "bundled", "save_sha256": "f" * 8})
        self.assertEqual(parts["save"]["kind"], "kelvaroq-bundled")
        self.assertEqual(parts["save"]["sha256"], record["save_sha256"])
        self.assertEqual(parts["save"]["kelvaroq_sha256"], "f" * 8)
        self.assertTrue(parts["hook_pack"]["kelvaroq_own"])
        self.assertEqual(parts["hook_pack"]["hook_sha256"], record["hook_sha256"])
        self.assertEqual(kelvaroq.record_parts(record, {"save": "player"})["save"],
                         {"kind": "kelvaroq-player", "sha256": None, "kelvaroq_sha256": None, "snapshot": None})


class VendorFreeTests(unittest.TestCase):
    def test_the_adapter_imports_nothing_from_vendor(self):
        with open(kelvaroq.__file__, "r", encoding="utf-8") as handle:
            source = handle.read()
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
        self.assertEqual({name for name in imported if name.split(".")[-1] == "vendor"}, set(), imported)
        names = {node.value.id for node in ast.walk(ast.parse(source))
                 if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)}
        self.assertNotIn("vendor", names)

    def test_the_adapter_works_where_vendor_cannot_be_imported(self):
        script = ("import sys\n"
                  "class Block:\n"
                  "    def find_spec(self, name, path=None, target=None):\n"
                  "        if name == 'rbench.vendor':\n"
                  "            raise ImportError('vendor is blocked')\n"
                  "sys.meta_path.insert(0, Block())\n"
                  "sys.path.insert(0, sys.argv[1])\n"
                  "from rbench import kelvaroq\n"
                  "info = kelvaroq.detect({'kelvaroq': {'install_dir': sys.argv[2]}}, environ={})\n"
                  "assert info['installed'] is False, info\n"
                  "print('rbench.vendor' in sys.modules)\n")
        done = subprocess.run([sys.executable, "-I", "-c", script, REPO, os.path.join(REPO, "no-such-folder")],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "False")


# ---------------------------------------------------------------- stopping: the policy, on a table of processes

class ProcessTable:
    """A constructed table of processes and windows standing in for Windows, for run_engines and stop_engines."""

    def __init__(self, entries, windows):
        self.entries = {pid: dict(entry, pid=pid) for pid, entry in entries.items()}  # pid -> {name, started, alive}
        self.windows = windows                                                  # pid -> [hwnd] or a function
        self.posted = []
        self.terminated = []
        self.close_ends = set()                                                 # pids a close ends

    def processes(self):
        return [(pid, 0, entry["name"]) for pid, entry in self.entries.items() if entry["alive"]]

    def start_time(self, pid):
        entry = self.entries.get(pid)
        return entry["started"] if entry and entry["alive"] else None

    def alive(self, pid):
        entry = self.entries.get(pid)
        return bool(entry and entry["alive"])

    def windows_of(self, pid):
        found = self.windows.get(pid, [])
        return list(found() if callable(found) else found)

    def post_close(self, hwnd):
        self.posted.append(hwnd)
        for pid in list(self.close_ends):
            if hwnd in self.windows_of(pid):
                self.entries[pid]["alive"] = False
        return True

    def terminate(self, pid):
        self.terminated.append(pid)
        self.entries[pid]["alive"] = False
        return True

    def patches(self):
        return [mock.patch.object(kelvaroq, "list_processes", self.processes),
                mock.patch.object(kelvaroq, "_start_time", self.start_time),
                mock.patch.object(kelvaroq, "_pid_alive", self.alive),
                mock.patch.object(kelvaroq, "_windows_of", self.windows_of),
                mock.patch.object(kelvaroq.winutil, "post_close", self.post_close),
                mock.patch.object(kelvaroq, "_terminate", self.terminate),
                mock.patch.dict(kelvaroq.TIMING, {"poll_s": 0.01, "close_rescan_s": 0.03, "kill_wait_s": 0.3})]


class StopPolicyTests(unittest.TestCase):
    """Who gets a close and who may be ended: only the engines the run saw start; never the launcher."""

    CLI, LAUNCHER, ENGINE, OLD_ENGINE, STARTER, WATCH = 100, 200, 300, 400, 500, 600

    def setUp(self):
        self.table = ProcessTable(
            {self.CLI: {"name": "kelvaroq-cli.exe", "started": 1000, "alive": True},
             self.LAUNCHER: {"name": "kelvaroq-desktop.exe", "started": 1001, "alive": True},
             self.ENGINE: {"name": "kelvaroq-engine.exe", "started": 1002, "alive": True},
             self.OLD_ENGINE: {"name": "kelvaroq-engine.exe", "started": 900, "alive": True},
             self.STARTER: {"name": "the launcher runner.exe", "started": 950, "alive": True},
             self.WATCH: {"name": "kelvaroq-watch.exe", "started": 1003, "alive": True}},
            {self.CLI: [0x1001], self.LAUNCHER: [0x2001, 0x2002], self.ENGINE: [0x3001, 0x3002],
             self.OLD_ENGINE: [0x4001], self.STARTER: [0x5001], self.WATCH: [0x6001]})
        self.lines = []
        for patch in self.table.patches():
            patch.start()
            self.addCleanup(patch.stop)

    def listed(self, **more):
        return dict({"kelvaroq_engines": [{"pid": self.ENGINE, "started": 1002}]}, **more)

    def assert_others_untouched(self):
        for pid in (self.CLI, self.LAUNCHER, self.OLD_ENGINE, self.STARTER, self.WATCH):
            self.assertTrue(self.table.alive(pid), pid)
            for hwnd in self.table.windows_of(pid):
                self.assertNotIn(hwnd, self.table.posted)

    def test_a_close_that_ends_the_engine_touches_nothing_else(self):
        self.table.close_ends.add(self.ENGINE)
        report = {}
        left = kelvaroq.stop_engines(self.listed(), self.lines.append, wait_s=2, report=report)
        self.assertEqual(left, [])
        self.assertEqual(self.table.posted, [0x3001, 0x3002])
        self.assertEqual(self.table.terminated, [])
        self.assertTrue(report["window_closed"])
        self.assertEqual((report["engines"], report["ended"], report["killed"], report["windows"]),
                         ([self.ENGINE], [self.ENGINE], [], 2))
        self.assertLess(report["seconds"], 1.5)
        self.assert_others_untouched()

    def test_an_engine_that_ignores_the_close_is_ended_and_nothing_else(self):
        report = {}
        left = kelvaroq.stop_engines(self.listed(), self.lines.append, wait_s=0.3, report=report)
        self.assertEqual(left, [])
        self.assertEqual(self.table.terminated, [self.ENGINE])
        self.assertEqual(sorted(self.table.posted), [0x3001, 0x3002], "each window gets one close")
        self.assertEqual(report["killed"], [self.ENGINE])
        self.assertFalse(report["hurried"])
        self.assertTrue(any("of the close: ended by force" in line for line in self.lines), self.lines)
        self.assert_others_untouched()

    def test_a_hurry_during_the_wait_ends_the_engine_at_once_and_nothing_else(self):
        calls = {"n": 0}

        def hurry():
            calls["n"] += 1
            return calls["n"] >= 3

        report = {}
        left = kelvaroq.stop_engines(self.listed(), self.lines.append, wait_s=30, report=report, hurry=hurry)
        self.assertEqual(left, [])
        self.assertTrue(report["hurried"])
        self.assertEqual(sorted(self.table.posted), [0x3001, 0x3002], "the close comes first")
        self.assertEqual((self.table.terminated, report["killed"]), ([self.ENGINE], [self.ENGINE]))
        self.assertLess(report["seconds"], 5)
        self.assertTrue(any("cannot wait any longer" in line for line in self.lines), self.lines)
        self.assert_others_untouched()

    def test_an_engine_started_after_the_runs_cli_counts_while_that_cli_runs(self):
        info = {"kelvaroq_cli_pid": self.CLI, "kelvaroq_cli_started": 1000}
        self.assertEqual([entry["pid"] for entry in kelvaroq.run_engines(info)], [self.ENGINE])
        self.table.entries[self.CLI]["started"] = 999
        self.assertEqual(kelvaroq.run_engines(info), [], "another process now has that id")
        self.table.entries[self.CLI].update(started=1000, alive=False)
        self.assertEqual(kelvaroq.run_engines(info), [], "the run's kelvaroq-cli has ended: nothing is the run's")

    def test_nothing_is_touched_without_the_runs_engines(self):
        for info in ({},
                     {"kelvaroq_cli_pid": 12345, "kelvaroq_cli_started": 1000},
                     {"kelvaroq_engines": [{"pid": self.ENGINE, "started": 777}]},
                     self.listed(kelvaroq_engine_exe="kelvaroq-desktop.exe"),
                     {"kelvaroq_engines": [{"pid": self.LAUNCHER, "started": 1001}],
                      "kelvaroq_engine_exe": "Kelvaroq-Desktop.exe"},
                     {"kelvaroq_engines": [{"pid": self.STARTER, "started": 950}], "kelvaroq_engine_exe": "the launcher runner.exe"}):
            with self.subTest(info=info):
                self.assertEqual(kelvaroq.stop_engines(info, self.lines.append, wait_s=0.2), [])
        self.assertEqual((self.table.posted, self.table.terminated), ([], []))

    def test_a_window_made_after_the_first_look_gets_its_close(self):
        looks = {"n": 0}

        def late():
            looks["n"] += 1
            return [0x3001] if looks["n"] >= 3 else []

        self.table.windows[self.ENGINE] = late
        self.table.close_ends.add(self.ENGINE)
        report = {}
        kelvaroq.stop_engines(self.listed(), self.lines.append, wait_s=3, report=report)
        self.assertEqual(self.table.posted, [0x3001])
        self.assertEqual(self.table.terminated, [])
        self.assertTrue(report["window_closed"])
        self.assertTrue(any("no visible window yet" in line for line in self.lines), self.lines)

    def test_a_stop_waits_for_done_even_before_an_engine_exists(self):
        calls = {"n": 0}

        def done():
            calls["n"] += 1
            return calls["n"] >= 5

        report = {}
        kelvaroq.stop_engines({"kelvaroq_cli_pid": 12345, "kelvaroq_cli_started": 1}, self.lines.append,
                              wait_s=3, done=done, report=report)
        self.assertGreaterEqual(calls["n"], 5)
        self.assertLess(report["seconds"], 2.5)
        self.assertEqual((report["engines"], self.table.posted, self.table.terminated), ([], [], []))

    def test_escape_is_never_sent(self):
        with open(kelvaroq.__file__, "r", encoding="utf-8") as handle:
            source = handle.read()
        self.assertFalse(hasattr(kelvaroq, "_post_escape"))
        for text in ("0x0100", "0x0101", "0x1B", "keybd_event", "SendInput", "VK_ESCAPE"):
            self.assertNotIn(text, source)


class RunStopTests(unittest.TestCase):
    """The adapter's own stop, on the table of processes: the window close comes after kelvaroq-cli stop."""

    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-runstop-")
        self.addCleanup(shutil.rmtree, self.temp, True)

    def test_a_stop_in_a_hurry_closes_the_window_and_sends_no_key(self):
        table = ProcessTable({700: {"name": STAND_IN_ENGINE, "started": 5, "alive": True}}, {700: [0x7001]})
        for patch in table.patches():
            patch.start()
            self.addCleanup(patch.stop)
        run = kelvaroq._Run(fake_cfg(self.temp), preset(), [1], False, os.path.join(self.temp, "run"), None,
                            lambda _line: None, hurry=lambda: True)
        run.engines[700] = {"pid": 700, "first_seen_qpc": 1, "last_seen_qpc": 1, "started": 5}
        with mock.patch.object(kelvaroq.subprocess, "Popen") as popen:
            run.stop("console_closed")
        self.assertEqual(table.posted, [0x7001])
        self.assertIn("kelvaroq_window_closed", run.flags)
        self.assertEqual(popen.call_args[0][0][-2:], ["stop", "--json"])
        self.assertEqual(table.terminated, [])

    def test_a_forced_stop_during_the_close_wait_ends_the_engine_and_our_starter_at_once(self):
        table = ProcessTable({700: {"name": STAND_IN_ENGINE, "started": 5, "alive": True}}, {700: [0x7001]})
        for patch in table.patches():
            patch.start()
            self.addCleanup(patch.stop)
        began = time.monotonic()
        lines = []
        run = kelvaroq._Run(fake_cfg(self.temp), preset(), [1], False, os.path.join(self.temp, "run"), None,
                            lines.append, hurry=lambda: time.monotonic() >= began + 0.6)
        run.engines[700] = {"pid": 700, "first_seen_qpc": 1, "last_seen_qpc": 1, "started": 5}
        run.process = mock.Mock(pid=4242)
        run.process.poll.return_value = None
        answer = (0, [{"event": "result", "schema": 1, "command": "stop", "status": "none", "job_id": None}], [], "")
        with mock.patch.object(kelvaroq, "_run_cli", return_value=answer), \
                mock.patch.dict(kelvaroq.TIMING, {"stop_wait_s": 0.2, "close_wait_s": 30.0, "exit_wait_s": 30.0}):
            run.stop("stop_requested")
        self.assertLess(time.monotonic() - began, 5.0)
        self.assertEqual((table.posted, table.terminated), ([0x7001], [700]))
        self.assertEqual(run.info["stop_answer"], "none")
        self.assertTrue(run.info["stop"]["hurried"])
        for flag in ("kelvaroq_stop_requested", "kelvaroq_window_closed", "runner_killed", "kelvaroq_cli_killed"):
            self.assertIn(flag, run.flags)
        run.process.kill.assert_called_once_with()

    def test_the_answer_of_kelvaroqs_stop_is_read(self):
        none = {"event": "result", "schema": 1, "command": "stop", "status": "none", "job_id": None}
        requested = dict(none, status="requested", job_id="J1")
        self.assertEqual(kelvaroq.stop_answer([{"event": "notice", "message": "x"}, none]), "none")
        self.assertEqual(kelvaroq.stop_answer([requested]), "requested")
        self.assertIsNone(kelvaroq.stop_answer([{"event": "result", "command": "status", "status": "ok"}]))
        self.assertIsNone(kelvaroq.stop_answer([]))

    def test_the_stand_in_stop_answers_as_kelvaroqs_published_source(self):
        # CliInfo.Stop: no agent job under way -> status "none", exit code 0; a job started from the command line
        # is never an agent job (mode ignore-stop), so the answer is the same while it runs.
        data = os.path.join(self.temp, "data")
        for mode in ("complete", "ignore-stop"):
            with self.subTest(mode=mode):
                done = subprocess.run([sys.executable, "-I", "-B", FAKE_CLI, "--fake-data", data, "--fake-mode", mode,
                                       "stop", "--json"], capture_output=True, text=True, timeout=60,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.assertEqual(done.returncode, 0, done.stderr)
                answer = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
                self.assertEqual(answer, [{"event": "result", "schema": 1, "command": "stop", "status": "none",
                                           "job_id": None}])
                self.assertEqual(kelvaroq.stop_answer(answer), "none")


# ---------------------------------------------------------------- stopping: a stand-in engine with a real window

def player_processes():
    """The runners and games now running (lower-case names); nothing when the list cannot be read."""
    try:
        names = {name.lower() for _pid, _parent, name in kelvaroq.list_processes()}
    except OSError:
        return []
    return sorted(names & set(PLAYER_PROCESSES))


def make_engine_exe(folder):
    """The stand-in engine's executable: a copy of this Python interpreter named rbench-fake-engine-<8 hex>.exe,
    with its DLLs and a ._pth file naming the standard library. The name is one no Kelvaroq or runner process has,
    and unique to this test process: a stop of another stand-in run on this PC (a fake-mode run watches
    rbench-fake-engine.exe) never takes this engine for its own, nor this test's stop another's.
    Returns its path, or None when it cannot be made here."""
    base = sys.base_prefix
    python = os.path.join(base, "python.exe")
    if os.name != "nt" or not os.path.isfile(python):
        return None
    os.makedirs(folder, exist_ok=True)
    stem = "%s-%s" % (STAND_IN_ENGINE[:-4], uuid.uuid4().hex[:8])
    target = os.path.join(folder, stem + ".exe")
    shutil.copyfile(python, target)
    for name in os.listdir(base):
        lowered = name.lower()
        if lowered.endswith(".dll") and (lowered.startswith("python") or lowered.startswith("vcruntime")):
            shutil.copyfile(os.path.join(base, name), os.path.join(folder, name))
    with open(os.path.join(folder, stem + "._pth"), "w", encoding="utf-8") as handle:
        handle.write("%s\n%s\n" % (os.path.join(base, "Lib"), os.path.join(base, "DLLs")))
    try:
        done = subprocess.run([target, "-c", "import ctypes, json, subprocess"], capture_output=True, timeout=60,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    return target if done.returncode == 0 else None


def read_lines(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]
    except OSError:
        return []


class EngineWindowTests(unittest.TestCase):
    """The live fault, with stand-ins: kelvaroq-cli stop does not end the job, Escape does nothing, closing the
    engine's game window (WM_SYSCOMMAND/SC_CLOSE) ends it. The window is off screen and never activated."""

    @classmethod
    def setUpClass(cls):
        if os.name != "nt":
            raise unittest.SkipTest("Windows windows and processes")
        busy = player_processes()
        if busy:
            raise unittest.SkipTest("a runner or the game runs (%s): no window is opened while someone may play"
                                    % ", ".join(busy))
        cls.tools = tempfile.mkdtemp(prefix="rbench-kelvaroq-engine-")
        cls.engine = make_engine_exe(cls.tools)
        if cls.engine is None:
            shutil.rmtree(cls.tools, ignore_errors=True)
            raise unittest.SkipTest("the stand-in engine (a renamed copy of python.exe) cannot be made here")
        cls.engine_name = os.path.basename(cls.engine)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tools, ignore_errors=True)

    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-window-")
        self.data = os.path.join(self.temp, "kelvaroq-data")
        self.run_dir = os.path.join(self.temp, "runs", "20260101T120000Z-kelvaroq-a")
        self.lines = []
        self.started = []
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.addCleanup(self.end_leftovers)

    def end_leftovers(self):
        """What of ours still runs after a failed test: the engines get their quit, then end."""
        for data in (self.data, os.path.join(self.temp, "other-data")):
            if os.path.isdir(os.path.join(data, "engine")):
                write_file(os.path.join(data, "engine", "quit.flag"), b"quit\n")
        for process in self.started:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
        pids = []
        for name in (self.engine_file("ready.json"), os.path.join(self.data, "cli", "launcher.json")):
            try:
                with open(name, "r", encoding="utf-8") as handle:
                    pids.append((json.load(handle)["pid"], os.path.getmtime(name)))
            except (OSError, ValueError, KeyError):
                pass
        ours = (self.engine_name.lower(), os.path.basename(sys.executable).lower())
        for pid, written in pids:
            started = kelvaroq._start_time(pid)
            names = [exe.lower() for found, _parent, exe in kelvaroq.list_processes() if found == pid]
            # The same process: its name, and a start before the file it wrote (an id may be used again).
            if names and names[0] in ours and started is not None \
                    and (started - 116444736000000000) / 1e7 <= written + 1:
                end = time.monotonic() + 5
                while kelvaroq._pid_alive(pid) and time.monotonic() < end:
                    time.sleep(0.1)
                if kelvaroq._pid_alive(pid):
                    kelvaroq._terminate(pid)

    def engine_file(self, name):
        return os.path.join(self.data, "engine", name)

    def stop_when_the_engine_runs(self, at):
        def should_abort():
            if not os.path.exists(self.engine_file("ready.json")):
                return None
            at.setdefault("ready", time.monotonic())
            if time.monotonic() - at["ready"] < 0.5:
                return None
            at.setdefault("asked", time.monotonic())
            return ("stop_requested", "rbench-cli stop was called")
        return should_abort

    def run_with_engine(self, engine_close=None, timing=None):
        cfg = fake_cfg(self.temp, mode="ignore-stop", speed="2", engine=self.engine, engine_close=engine_close)
        at = {}
        engines = []
        with mock.patch.dict(kelvaroq.TIMING, dict({"stop_wait_s": 1.0, "process_poll_s": 0.5}, **(timing or {}))):
            result = kelvaroq.run_kelvaroq(cfg, preset(profile="rbench-a"), [1], False, self.run_dir, StubCapture(),
                                           self.lines.append, should_abort=self.stop_when_the_engine_runs(at),
                                           on_engine=engines.append)
        self.assertIn("asked", at, "the stand-in engine never made its window: %s" % self.lines[-5:])
        self.stop_seconds = time.monotonic() - at["asked"]
        self.engines_noted = engines
        return result

    def assert_launcher_ended_by_itself(self):
        with open(os.path.join(self.data, "cli", "launcher-exit.json"), "r", encoding="utf-8") as handle:
            finished = json.load(handle)
        self.assertTrue(finished["by_itself"])
        self.assertEqual(finished["code"], 5)

    def test_a_job_that_ignores_stop_ends_when_its_game_window_is_closed(self):
        result = self.run_with_engine()
        self.assertEqual((result["status"], result["failure"]["code"]), ("aborted", "stop_requested"),
                         result["failure"])
        flags = result["flags"]
        self.assertIn("kelvaroq_stop_requested", flags)
        self.assertIn("kelvaroq_window_closed", flags)
        self.assertNotIn("runner_killed", flags)
        self.assertNotIn("kelvaroq_cli_killed", flags)
        info = result["runner"]["kelvaroq"]
        self.assertEqual(info["exit_code"], 5, "the stand-in's own end after its game was closed")
        self.assertEqual(info["stop_exit_code"], 0, "kelvaroq-cli stop answered, and the job went on")
        self.assertEqual(info["stop_answer"], "none")
        self.assertTrue(any("the launcher runner's stop reached no job" in line for line in self.lines))
        self.assertTrue(info["stop"]["window_closed"])
        self.assertEqual(info["stop"]["killed"], [])
        self.assertEqual(len(info["stop"]["ended"]), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.data, "cli", "stop-calls.txt")))
        messages = read_lines(self.engine_file("messages.jsonl"))
        self.assertIn(0xF060, [m.get("command") for m in messages if m["message"] == "syscommand"])
        self.assertEqual([m for m in messages if m["message"] in ("keydown", "keyup")], [], "no Escape, no key")
        with open(self.engine_file("exit.json"), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["how"], "window closed")
        self.assert_launcher_ended_by_itself()
        self.assertLess(self.stop_seconds, 15.0)
        noted = self.engines_noted[-1]
        self.assertEqual(noted["kelvaroq_engine_exe"], self.engine_name)
        self.assertEqual(len(noted["kelvaroq_engines"]), 1)
        self.assertEqual(result["runner"]["process_id"], noted["kelvaroq_engines"][0]["pid"])

    def test_an_engine_that_ignores_the_close_is_ended_and_the_launcher_is_not(self):
        result = self.run_with_engine(engine_close="ignore", timing={"close_wait_s": 3.0})
        self.assertEqual(result["status"], "aborted", result["failure"])
        self.assertIn("kelvaroq_window_closed", result["flags"])
        self.assertIn("runner_killed", result["flags"])
        self.assertNotIn("kelvaroq_cli_killed", result["flags"])
        self.assertEqual(len(result["runner"]["kelvaroq"]["stop"]["killed"]), 1)
        self.assertFalse(os.path.exists(self.engine_file("exit.json")), "the engine was ended, it did not quit")
        messages = read_lines(self.engine_file("messages.jsonl"))
        self.assertTrue(any(m["message"] == "syscommand" for m in messages))
        self.assertEqual([m for m in messages if m["message"] in ("keydown", "keyup")], [])
        self.assert_launcher_ended_by_itself()

    def start_engine(self, data):
        process = subprocess.Popen([self.engine, FAKE_CLI, "--fake-data", data, "--fake-engine-life", "60", "engine"],
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.started.append(process)
        ready = os.path.join(data, "engine", "ready.json")
        end = time.monotonic() + 30
        while not os.path.exists(ready):
            self.assertIsNone(process.poll(), "the stand-in engine did not start")
            self.assertLess(time.monotonic(), end, "the stand-in engine did not make its window")
            time.sleep(0.05)
        return process

    def test_stop_engines_closes_the_engine_a_lock_names_and_no_other(self):
        ours = self.start_engine(self.data)
        other_data = os.path.join(self.temp, "other-data")
        other = self.start_engine(other_data)
        info = {"kelvaroq_engine_exe": self.engine_name,
                "kelvaroq_engines": [{"pid": ours.pid, "started": kelvaroq._start_time(ours.pid)}]}
        report = {}
        left = kelvaroq.stop_engines(info, self.lines.append, wait_s=15, report=report)
        self.assertEqual(left, [])
        self.assertEqual(ours.wait(timeout=5), 0)
        self.assertEqual((report["engines"], report["killed"]), ([ours.pid], []))
        self.assertTrue(report["window_closed"])
        self.assertIsNone(other.poll(), "an engine the lock does not name is never touched")
        self.assertEqual(read_lines(os.path.join(other_data, "engine", "messages.jsonl")), [])
        with open(self.engine_file("exit.json"), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["how"], "window closed")


# ---------------------------------------------------------------- real Kelvaroq files, read only

def real_run_folders():
    """Kelvaroq run folders below the RBENCH_REAL_DATA folders, found by their files (never by name)."""
    found = []
    for root in REAL_DATA_FOLDERS:
        base_depth = os.path.normpath(root).count(os.sep)
        for folder, dirs, names in os.walk(root):
            if os.path.normpath(folder).count(os.sep) - base_depth >= 4:
                dirs[:] = []
            if {"bench-plan.json", "scenario.jsonl", "results.json"} <= set(names):
                found.append(folder)
                dirs[:] = []
    return sorted(set(found))


def listing(folder):
    state = {}
    for base, _dirs, names in os.walk(folder):
        for name in names:
            info = os.stat(os.path.join(base, name))
            state[os.path.join(base, name)] = (info.st_size, info.st_mtime_ns)
    return state


@unittest.skipUnless(real_run_folders(), "opt-in: set RBENCH_REAL_DATA to folders that hold Kelvaroq run folders")
class RealImportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.mkdtemp(prefix="rbench-kelvaroq-real-")

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def test_import_gives_the_passes_and_zones_of_the_plan(self):
        for source in real_run_folders()[:2]:
            with self.subTest(run=os.path.basename(source)):
                before = listing(source)
                run_dir = os.path.join(self.temp, os.path.basename(source))
                imported = kelvaroq.import_run(source, run_dir)
                self.assertEqual(listing(source), before, "Kelvaroq's folder must only be read")
                self.assertEqual(imported["missing"], [])
                for name in kelvaroq.IMPORT_REQUIRED + (kelvaroq.TITLE_SETTINGS_XML,):
                    self.assertIn(name, imported["files"])
                target = os.path.join(run_dir, "kelvaroq")
                with open(os.path.join(target, "bench-plan.json"), "r", encoding="utf-8-sig") as handle:
                    plan = json.load(handle)
                passes = kelvaroq.passes_from_plan(plan)
                self.assertEqual([entry["zone"] for entry in passes], [int(e["zone"]) for e in plan["passes"]])
                self.assertEqual([entry["measured"] for entry in passes],
                                 [not e.get("warmup") for e in plan["passes"]])
                parts = plan["route"]["parts"]
                self.assertEqual([entry["name"] for entry in passes],
                                 [parts[int(e["zone"]) - 1]["part"] for e in plan["passes"]])
                summary = kelvaroq.scenario_summary(os.path.join(target, "scenario.jsonl"))
                numbers = [entry["pass"] for entry in passes]
                self.assertEqual(summary["passes_started"], numbers)
                self.assertEqual(summary["passes_finished"], numbers)
                self.assertEqual(summary["errors"], [])
                cameras = sorted(name for name in os.listdir(target) if name.endswith("-flight-camera.csv"))
                self.assertEqual(cameras, ["p%d-flight-camera.csv" % n for n in numbers])
                with open(os.path.join(target, kelvaroq.TITLE_SETTINGS_XML.replace("/", os.sep)), "rb") as handle:
                    self.assertIn(b"<", handle.read(200))

    def test_the_engine_log_of_a_run_is_found_by_its_folder_name(self):
        source = real_run_folders()[-1]
        parent = os.path.dirname(source)
        if os.path.basename(parent).lower() != "benchmarks":
            self.skipTest("the run folder is not in a Kelvaroq data folder's benchmarks folder")
        found = kelvaroq.find_engine_log(os.path.dirname(parent), source, 0)
        if found is None:
            self.skipTest("the engine log of %s has rotated away" % os.path.basename(source))
        with open(found, "rb") as handle:
            self.assertIn(os.path.basename(source).encode("ascii"), handle.read())


@unittest.skipUnless(REAL_KELVAROQ and os.path.isfile(REAL_CLI),
                     "opt-in: set RBENCH_REAL_KELVAROQ=1 with Kelvaroq installed (starts its kelvaroq-cli)")
class RealDryRunTests(unittest.TestCase):
    """docs\\cli.md: `--dry-run` "prints the plan ... and plays nothing" (the matrix form). Reads only."""

    def setUp(self):
        self.cfg = {"work_dir": tempfile.mkdtemp(prefix="rbench-kelvaroq-dry-"), "fake": False,
                    "kelvaroq": {"install_dir": REAL_INSTALL, "data_dir": REAL_DATA, "game": "1"}}

    def tearDown(self):
        shutil.rmtree(self.cfg["work_dir"], ignore_errors=True)

    def test_dry_run_of_each_preset_plans_references_with_the_asked_values(self):
        for name in ("a", "b"):
            chosen = load_preset_file(name)
            block = kelvaroq.kelvaroq_block(chosen)
            if not block["set"]:
                continue
            with self.subTest(preset=name):
                answer = kelvaroq.dry_run(self.cfg, chosen, [1, 2])
                if answer["exit_code"] == 4:
                    self.skipTest("Kelvaroq is busy: %s" % answer["error"])
                self.assertIsNone(answer["error"], answer)
                self.assertEqual(answer["exit_code"], 0, answer)
                plan = answer["plan"]
                self.assertEqual(plan["mode"], "matrix")
                self.assertTrue(plan["dry_run"])
                self.assertEqual(plan["console"], block["console"])
                for key, value in block["set"].items():
                    self.assertEqual(plan["base"].get(key), value, key)
                roles = [game["role"] for game in plan["games"]]
                self.assertGreaterEqual(roles.count("reference"), 2)
                self.assertEqual(set(roles) - {"reference", "throwaway"}, set())
                self.assertTrue(all(game["changes"] == {} for game in plan["games"]))
                self.assertTrue(answer["result"]["dry_run"])

    def test_profile_probe_answers(self):
        chosen = load_preset_file("a")
        chosen["kelvaroq"]["profile"] = "rbench-a"
        answer = kelvaroq.probe_profile(self.cfg, chosen, [1])
        if answer["exit_code"] == 4:
            self.skipTest("Kelvaroq is busy")
        self.assertIn(answer["state"], ("absent", "matches", "differs"), answer)


if __name__ == "__main__":
    unittest.main()
