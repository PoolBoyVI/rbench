import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import shutil
import subprocess
import tempfile
import time
import unittest

from rbench import kelvaroq

TESTS = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(TESTS)
FAKE_CLI = os.path.join(TESTS, "fake_kelvaroq_cli.py")
REAL_INSTALL = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Kelvaroq")
REAL_DATA = os.path.join(os.environ.get("APPDATA", ""), "Kelvaroq")
REAL_CLI = os.path.join(REAL_INSTALL, "kelvaroq-cli.exe")
SPEED = "400"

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


def fake_cfg(temp, mode="complete", profiles=None, status=None, timeout_s=None, cli=None):
    """A configuration whose kelvaroq-cli is the stand-in tests\\fake_kelvaroq_cli.py."""
    data = os.path.join(temp, "kelvaroq-data")
    if cli is None:
        cli = [sys.executable, "-I", "-B", FAKE_CLI, "--fake-data", data, "--fake-speed", SPEED, "--fake-mode", mode]
        if profiles is not None:
            cli += ["--fake-profiles", json.dumps(profiles)]
        if status:
            cli += ["--fake-status", json.dumps(status)]
    cfg = {"work_dir": os.path.join(temp, "work"), "fake": False,
           "kelvaroq": {"install_dir": os.path.join(temp, "Programs", "Kelvaroq"), "data_dir": data, "game": "1",
                        "cli": cli}}
    if timeout_s:
        cfg["kelvaroq"]["timeout_s"] = timeout_s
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
        self.run_dir = os.path.join(self.temp, "runs", "20261215T120000Z-kelvaroq-a")
        self.lines = []

    def tearDown(self):
        shutil.rmtree(self.temp, ignore_errors=True)

    def run_adapter(self, chosen, zones=(1,), warm=False, capture=None, **options):
        cfg = fake_cfg(self.temp, **options)
        self.capture = capture or StubCapture()
        started = time.monotonic()
        result = kelvaroq.run_kelvaroq(cfg, chosen, list(zones), warm, self.run_dir, self.capture, self.lines.append)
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
        self.assertIsNone(container["same_as_vendor"])      # the stand-in's work folder has no vendor copy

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
            return ("stop_requested", "bench.py stop was called") if time.monotonic() >= asked["at"] else None

        result = kelvaroq.run_kelvaroq(cfg, preset(), [1, 2], False, self.run_dir, StubCapture(), self.lines.append,
                                       should_abort=should_abort, on_started=started.append)
        self.assertEqual(result["status"], "aborted")
        self.assertEqual(result["failure"]["code"], "stop_requested")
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
        self.assertIn("close Kelvaroq first", result["failure"]["detail"])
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


# ---------------------------------------------------------------- real Kelvaroq files, read only

def real_run_folders():
    folder = os.path.join(REAL_DATA, "benchmarks")
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    return [os.path.join(folder, name) for name in names
            if os.path.isfile(os.path.join(folder, name, "bench-plan.json"))
            and os.path.isfile(os.path.join(folder, name, "scenario.jsonl"))]


def listing(folder):
    state = {}
    for base, _dirs, names in os.walk(folder):
        for name in names:
            info = os.stat(os.path.join(base, name))
            state[os.path.join(base, name)] = (info.st_size, info.st_mtime_ns)
    return state


@unittest.skipUnless(real_run_folders(), "no Kelvaroq run folder on this PC")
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
        found = kelvaroq.find_engine_log(REAL_DATA, source, 0)
        if found is None:
            self.skipTest("the engine log of %s has rotated away" % os.path.basename(source))
        with open(found, "rb") as handle:
            self.assertIn(os.path.basename(source).encode("ascii"), handle.read())


@unittest.skipUnless(os.path.isfile(REAL_CLI), "Kelvaroq is not installed on this PC")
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
