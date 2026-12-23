# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""tools/virage_trial.py: the camera check over a flight's files, the start file of a trial and its status words.
Constructed files only; nothing is started except, on Windows, a start file that runs Python instead of a runner."""
import os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import hashlib
import json
import subprocess
import unittest

import core_support
import virage_trial
from rbench import camcheck, route

HZ = 10000000
HEADER = "seconds,x,y,z,route_error_m,route_yaw_deg,camera_yaw,camera_yaw_error\n"


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def flight(folder, beside=None, finished=True, passes_flown=6, lifted=None):
    """A flight of the route's own model: every zone's camera 30 ms behind its place, with all events.
    beside: a pass whose camera flies one metre beside the route. lifted: a pass flown 0.2 m too high."""
    plan = route.load_route(virage_trial.ROUTE_NAME)
    events, now = [{"event": "anchor", "name": "player", "qpc_ticks": 1, "qpc_hz": HZ}], 10 * HZ
    for entry in route.plan_passes(plan, None, False)[:passes_flown]:
        number, zone = entry["pass"], camcheck.zone_of(plan, entry["zone"])
        track = camcheck.Track(zone)
        seconds = track.seconds
        rows = []
        for step in range(1, int(seconds) + 2):
            at = min(float(step), seconds + 0.5)
            x, y, z = track.position(at - 0.03)
            yaw = track.yaw(at - 0.03)
            rows.append("%.3f,%.4f,%.4f,%.4f,0.00,%.2f,%.4f,0.00\n" % (
                at, x + (1.0 if beside == number else 0.0), y, z + (0.2 if lifted == number else 0.0), yaw, yaw))
        write(os.path.join(folder, "p%d-flight-camera.csv" % number), HEADER + "".join(rows))
        marks = [("pass", str(number), now), ("setup", "teleport", now + 1), ("phase", "warmup", now + 2 * HZ),
                 ("phase", "flight", now + 16 * HZ)]
        start = now + 16 * HZ
        marks += [("checkpoint", name, start + int(seconds * HZ * share)) for name, share in (
            ("quarter", 0.25), ("half", 0.5), ("three_quarters", 0.75))]
        marks.append(("finish", "flyover", start + int(seconds * HZ)))
        events += [{"event": kind, "name": name, "qpc_ticks": ticks, "qpc_hz": HZ} for kind, name, ticks in marks]
        now = start + int(seconds * HZ) + 5 * HZ
    if finished:
        events.append({"event": "finish", "name": "session", "qpc_ticks": now, "qpc_hz": HZ})
    write(os.path.join(folder, "scenario.jsonl"), "".join(json.dumps(event) + "\n" for event in events))
    return folder


class Base(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.said = []

    def say(self, text):
        self.said.append(text)

    def text(self):
        return "\n".join(self.said)


class Check(Base):
    def test_a_flight_of_the_routes_own_model_passes(self):
        folder = flight(os.path.join(self.work, "run"))
        write(os.path.join(folder, "data", "7952987A", "settings.ini"), b"[x]\n")
        self.assertTrue(virage_trial.check(folder, self.say), self.text())
        self.assertEqual(self.text().count("camera.track PASS"), 6)
        self.assertEqual(self.text().count("camera.timing PASS"), 6)
        self.assertIn("7952987A/settings.ini  4 bytes", self.text())
        self.assertIn("every pass passes", self.said[-1])
        self.assertEqual(self.text().count("beside the route's straight line: 0.000 m (+0.000 m in height)"), 4,
                         "said for the four straight zones, also when they pass")

    def test_a_flight_at_another_height_is_named_as_such(self):
        # The straight zones' start height is a constant of the route file, measured on flights from a save.
        folder = flight(os.path.join(self.work, "run"), lifted=2)
        self.assertFalse(virage_trial.check(folder, self.say))
        self.assertIn("pass 2 (zone 2 downtown): camera.track FAIL", self.text())
        self.assertIn("beside the route's straight line: 0.200 m (+0.200 m in height) at 1.0 s", self.text())

    def test_a_camera_beside_the_route_fails_and_is_named(self):
        folder = flight(os.path.join(self.work, "run"), beside=5)
        self.assertFalse(virage_trial.check(folder, self.say))
        self.assertEqual(self.text().count("camera.track PASS"), 5)
        self.assertIn("pass 5 (zone 5 house): camera.track FAIL", self.text())
        self.assertIn("off the route", self.text())
        self.assertIn("NOT every pass passes", self.said[-1])

    def test_a_flight_that_did_not_finish_does_not_pass(self):
        folder = flight(os.path.join(self.work, "run"), finished=False, passes_flown=4)
        self.assertFalse(virage_trial.check(folder, self.say))
        self.assertIn("flight finished: NO", self.text())
        self.assertIn("NOT every pass passes; the events have no end of the session", self.said[-1])
        self.assertIn("pass 5 (zone 5 house): EVENTS FAIL: the pass never started", self.text())
        self.assertIn("data folder: none found", self.text())

    def test_the_data_folder_beside_a_trials_run_folder_is_found(self):
        folder = flight(os.path.join(self.work, "trial", "run"))
        write(os.path.join(self.work, "trial", "data", "7952987A", "saves", "a", "b", "c.bin"), b"12345")
        virage_trial.check(folder, self.say)
        self.assertIn("7952987A/saves/a/b/c.bin  5 bytes", self.text())


class Prepare(Base):
    def setUp(self):
        super().setUp()
        self.program = write(os.path.join(self.work, "ports", "alder", "alder.exe"), b"constructed program")
        write(os.path.join(self.work, "ports", "alder", "xinput1_4.dll"), b"constructed proxy")
        write(os.path.join(self.work, "ports", "alder", "shader-replace", "a.bin"), b"constructed shader")
        self.game = write(os.path.join(self.work, "the game", "game 100%.exe"), b"constructed game")
        self.dll = write(os.path.join(self.work, "virage", "tools", "virage.dll"), b"constructed flight file")
        self.run = os.path.join(self.work, "runs", "20260101T000000Z-alder-a")
        title = os.path.join(self.run, "data", "7952987A")
        write(os.path.join(title, "settings.ini"), b"[graphics]\n")
        # The profile settings are a container: a folder with version folders and a manifest in it.
        write(os.path.join(title, "saves", "a", "b", "SettingsProfileSettings~1", "v8", "manifest"), b"profile")
        write(os.path.join(title, "saves", "a", "b", "SARCSAVE"), b"a save")
        os.makedirs(os.path.join(title, "storage", "settings"))
        self.record({})

    def record(self, changes):
        record = {
            "runner": {"prefix": "ALDER", "exe_sha256": hashlib.sha256(b"constructed program").hexdigest()},
            "command": ["D:\\data\\hosts\\alder-shvi\\alder.exe", "run", self.game, "--execute", "--console",
                        "series-x"],
            "env": {"ALDER_DATA_DIR": "D:\\data\\runs\\r\\data", "ALDER_CACHE_DIR": "D:\\cache",
                    "ALDER_RESOLUTION": "3840x2160", "ALDER_DLSS_PRESET": "K",
                    "ALDER_DLSS_PATH": "D:\\data\\library\\runtimes\\dlss",
                    "ALDER_SHADER_REPLACE": "D:\\data\\hosts\\alder-shvi\\s",
                    "ALDER_INPUT_SCRIPT": "D:\\data\\runs\\r\\pad.txt", "BENCHMARK_PASS_COUNT": "12",
                    "RBENCH_PROXY": "1", "RBENCH_KEYS_FILE": "D:\\data\\runs\\r\\keys.txt", "ALDERS_OTHER": "no"}}
        record.update(changes)
        write(os.path.join(self.run, "run.json"), json.dumps(record))

    def prepare(self, **changes):
        options = {"run_dir": self.run, "program": self.program, "dll": self.dll,
                   "out_dir": os.path.join(self.work, "trial"), "out": self.say}
        options.update(changes)
        return virage_trial.prepare(**options)

    def test_the_start_file_and_its_folders(self):
        out = self.prepare()
        with open(os.path.join(out, "fly.cmd"), "rb") as handle:
            raw = handle.read()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "a .cmd file with Windows line ends")
        lines = raw.decode("ascii").split("\r\n")
        values = dict(line[5:-1].replace("%%", "%").split("=", 1) for line in lines if line.startswith('set "'))
        run_out = os.path.join(out, "run")
        self.assertEqual({name: values[name] for name in values if name.startswith("ALDER")}, {
            "ALDER_RESOLUTION": "3840x2160", "ALDER_DLSS_PRESET": "K",
            "ALDER_DLSS_PATH": "D:\\data\\library\\runtimes\\dlss",
            "ALDER_DATA_DIR": os.path.join(out, "data"), "ALDER_CACHE_DIR": os.path.join(out, "cache"),
            "ALDER_SHADER_REPLACE": os.path.join(os.path.dirname(self.program), "shader-replace")})
        self.assertEqual({name: values[name] for name in values if name.startswith(("RBENCH_", "VIRAGE_"))}, {
            "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(run_out, "virage.dll"),
            "RBENCH_PROXY_LOG": os.path.join(run_out, "proxy.log"), "VIRAGE_FLIGHT": "1"})
        self.assertEqual((values["BENCHMARK_PASS_COUNT"], values["BENCHMARK_RUN_DIR"], values["BENCHMARK_GAME_EXE"],
                          values["BENCHMARK_BOOT_FALLBACK"], values["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"]),
                         ("6", run_out, self.game, "1", "1800"))
        self.assertEqual(values["BENCHMARK_P6_FLIGHT_PATH"], os.path.join(run_out, "p6-path.csv"))
        for name in virage_trial.NEVER_SET:
            self.assertNotIn(name, values)
        self.assertIn("for %%p in (ALDER_ LARP_ VICTORY_ KELVAROQ_ VISE_ VKD3D_ RBENCH_ BENCHMARK_ VIRAGE_) do",
                      [line for line in lines if line.startswith("for ")][0])
        # Started as administrator it starts nothing: rbench's own rule is asked before anything else, and what
        # a refused start left behind is removed by the start that follows.
        self.assertTrue(lines[2].endswith('virage_trial.py" rights'), lines[2])
        self.assertEqual(lines[3], "if %ERRORLEVEL% EQU 0 goto rights_ok")
        self.assertEqual(lines[lines.index(":rights_ok") + 1], 'if exist "{0}" del "{0}"'.format(
            os.path.join(out, "exit.txt")))
        self.assertLess(lines.index(":rights_ok"), lines.index('cd /d "%s"' % os.path.dirname(self.program)))
        self.assertEqual(lines[-4:], [
            'cd /d "%s"' % os.path.dirname(self.program),
            '"%s" run "%s" --execute --console series-x > "%s" 2>&1' % (
                self.program, self.game.replace("%", "%%"), os.path.join(run_out, "runner.log")),
            '> "%s" echo %%ERRORLEVEL%%' % os.path.join(out, "exit.txt"), ""])
        self.assertEqual(sorted(os.listdir(run_out)), ["p5-path.csv", "p6-path.csv", "virage.dll"])
        kept = sorted(os.path.relpath(os.path.join(root, name), os.path.join(out, "data")).replace("\\", "/")
                      for root, _dirs, names in os.walk(os.path.join(out, "data")) for name in names)
        self.assertEqual(kept, ["7952987A/saves/a/b/SettingsProfileSettings~1/v8/manifest", "7952987A/settings.ini"],
                         "the settings and the profile settings container, never a save")
        self.assertFalse(os.path.isdir(os.path.join(out, "data", "7952987A", "storage")))
        with open(os.path.join(out, "trial.json"), encoding="utf-8") as handle:
            trial = json.load(handle)
        self.assertEqual((trial["schema"], trial["prefix"], len(trial["passes"]), trial["program"]),
                         (virage_trial.SCHEMA, "ALDER", 6, self.program))
        self.assertEqual(trial["dll_sha256"], hashlib.sha256(b"constructed flight file").hexdigest())
        self.assertIn("proxy beside the program: yes", self.text())
        self.assertIn("settings copied: settings.ini, saves/a/b/SettingsProfileSettings~1/ (1 files)", self.text())
        self.assertIn("profile settings copied: yes", self.text())
        self.assertIn("shader-replace folder named to the runner: yes", self.text())

    def test_a_run_without_profile_settings_or_replacement_shaders_says_so(self):
        import shutil
        shutil.rmtree(os.path.join(self.run, "data", "7952987A", "saves"))
        self.record({"env": {"ALDER_RESOLUTION": "3840x2160"}})
        out = self.prepare()
        self.assertIn("profile settings copied: NO", self.text())
        self.assertIn("shader-replace folder named to the runner: no", self.text())
        with open(os.path.join(out, "fly.cmd"), encoding="ascii") as handle:
            self.assertNotIn("SHADER_REPLACE", handle.read())

    def test_refusals_change_nothing(self):
        trial = os.path.join(self.work, "trial")

        def refused(wanted, **changes):
            with self.assertRaises(virage_trial.TrialError) as caught:
                self.prepare(**changes)
            self.assertIn(wanted, str(caught.exception))
            self.assertFalse(os.path.exists(trial), "a refusal makes no folder: the next try can use the same name")

        write(os.path.join(self.work, "full", "a.txt"))
        refused("not empty", out_dir=os.path.join(self.work, "full"))
        refused("a space", out_dir=os.path.join(self.work, "with space"))
        refused("--dll is not a file", dll=os.path.join(self.work, "nowhere.dll"))
        refused("SHA-256 differs", program=write(os.path.join(self.work, "ports", "other.exe"), b"another"))
        for changes, wanted in (({"command": ["a.exe", "play", self.game]}, "no runner command"),
                                ({"command": ["a.exe", "run", self.game + "\u00e9", "--execute"]}, "not plain ASCII"),
                                ({"command": ["a.exe", "run", "game.exe", "--execute"]}, "no usable path"),
                                ({"runner": {"prefix": None}}, "no runner prefix"),
                                ({"env": {"BIRCH_RESOLUTION": "1"}}, "no variable that starts with ALDER_"),
                                ({"env": {"ALDER_DLSS_PATH": "D:\\data\\caf\u00e9"}}, "cannot hold")):
            self.record(changes)
            refused(wanted)
        self.record({})
        import shutil
        shutil.rmtree(os.path.join(os.path.dirname(self.program), "shader-replace"))
        refused("none beside it")
        write(os.path.join(os.path.dirname(self.program), "shader-replace", "a.bin"))
        os.remove(os.path.join(self.run, "data", "7952987A", "settings.ini"))
        refused("no settings file")
        self.assertEqual(virage_trial.main(["prepare", "--run", self.run, "--program", self.program, "--dll", self.dll,
                                            "--out", os.path.join(self.work, "full")]), 2)

    @unittest.skipUnless(os.name == "nt", "cmd.exe")
    def test_the_start_file_sets_exactly_its_variables_under_cmd(self):
        dump = write(os.path.join(self.work, "dump.py"),
                     "import json, os, sys\njson.dump(dict(os.environ), open(sys.argv[1], 'w'))\nprint('ran')\n")
        seen = os.path.join(self.work, "seen.json")
        wanted = {"ALDER_RESOLUTION": "3840x2160", "ALDER_ODD": "50%, a;b:c & (d) ^e !f", "ALDER_DATA_DIR": self.work,
                  "BENCHMARK_P6_FLIGHT_HOUR_CHANGES": "30000:22;60000:12;90000:22", "VIRAGE_FLIGHT": "1"}
        text = virage_trial.cmd_text(wanted, "ALDER", sys.executable, ['"%s"' % dump, '"%s"' % seen],
                                     os.path.join(self.work, "runner.log"), os.path.join(self.work, "exit.txt"),
                                     normal_rights=False)
        path = write(os.path.join(self.work, "fly.cmd"), text.encode("ascii"))
        inherited = dict(os.environ, ALDER_LEFT="1", LARP_X="1", VIRAGE_SCOUT="1", BENCHMARK_FRAME_FILE="f",
                         RBENCH_KEYS_FILE="k", KEPT_OTHER="yes")
        done = subprocess.run(["cmd.exe", "/c", path], env=inherited, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        with open(seen, encoding="utf-8") as handle:
            environment = {name.upper(): value for name, value in json.load(handle).items()}
        for name, value in wanted.items():
            self.assertEqual(environment.get(name), value, name)
        for name in ("ALDER_LEFT", "LARP_X", "VIRAGE_SCOUT", "BENCHMARK_FRAME_FILE", "RBENCH_KEYS_FILE"):
            self.assertNotIn(name, environment)
        self.assertEqual(environment["KEPT_OTHER"], "yes")
        with open(os.path.join(self.work, "exit.txt"), encoding="ascii") as handle:
            self.assertEqual(handle.read().strip(), "0")
        with open(os.path.join(self.work, "runner.log"), encoding="ascii") as handle:
            self.assertEqual(handle.read().strip(), "ran")


    @unittest.skipUnless(os.name == "nt", "cmd.exe")
    def test_started_as_administrator_the_start_file_starts_nothing(self):
        from rbench import winutil
        dump = write(os.path.join(self.work, "dump.py"), "print('ran')\n")
        text = virage_trial.cmd_text({"ALDER_X": "1"}, "ALDER", sys.executable, ['"%s"' % dump],
                                     os.path.join(self.work, "runner.log"), os.path.join(self.work, "exit.txt"))
        path = write(os.path.join(self.work, "fly.cmd"), text.encode("ascii"))
        done = subprocess.run(["cmd.exe", "/c", path], capture_output=True, timeout=120)
        with open(os.path.join(self.work, "exit.txt"), encoding="ascii") as handle:
            code = handle.read().strip()
        if winutil.is_elevated():
            self.assertEqual((done.returncode, code), (virage_trial.ELEVATED_EXIT, str(virage_trial.ELEVATED_EXIT)))
            self.assertFalse(os.path.exists(os.path.join(self.work, "runner.log")), "the program was not started")
            self.assertIn(b"started as administrator", done.stdout)
        else:
            self.assertEqual((done.returncode, code), (0, "0"))
        self.assertEqual(virage_trial.main(["rights"]), virage_trial.ELEVATED_EXIT if winutil.is_elevated() else 0)

    @unittest.skipUnless(os.name == "nt", "cmd.exe")
    def test_what_a_refused_start_left_is_gone_at_the_next_start(self):
        dump = write(os.path.join(self.work, "dump.py"), "import time\ntime.sleep(3)\n")
        exit_file = write(os.path.join(self.work, "exit.txt"), b"98\r\n")
        text = virage_trial.cmd_text({"ALDER_X": "1"}, "ALDER", sys.executable, ['"%s"' % dump],
                                     os.path.join(self.work, "runner.log"), exit_file, normal_rights=False)
        path = write(os.path.join(self.work, "fly.cmd"), text.encode("ascii"))
        running = subprocess.Popen(["cmd.exe", "/c", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertTrue(core_support.wait_for(lambda: os.path.isfile(os.path.join(self.work, "runner.log")), 30))
        self.assertFalse(os.path.exists(exit_file), "while the program runs there is no exit code of an earlier start")
        self.assertEqual(running.wait(60), 0)
        with open(exit_file, encoding="ascii") as handle:
            self.assertEqual(handle.read().strip(), "0")


class Status(Base):
    def setUp(self):
        super().setUp()
        self.run_out = os.path.join(self.work, "run")
        os.makedirs(self.run_out)
        write(os.path.join(self.work, "trial.json"), json.dumps({"program": os.path.join(self.work, "game.exe")}))

    def state(self):
        self.said = []
        return virage_trial.status(self.work, self.say)

    def log(self, *lines):
        write(os.path.join(self.run_out, "runner.log"), "".join(line + "\n" for line in lines))

    def test_the_words(self):
        self.assertEqual(self.state(), "NOT_STARTED")
        self.assertIn("runner.log: not there (fly.cmd has not started the program)", self.text())
        own = os.path.join(self.work, "data", "7952987A")
        write(os.path.join(self.run_out, "proxy.log"),
              "0.0 proxy active: pid=4242 exe=x\n0.1 hook: loaded at 0x7ff\n0.2 hook: not started, no export x\n")
        write(os.path.join(self.run_out, "virage-loaded.txt"), "load-time thread\n")
        self.log("virage: patching from the load-time thread")
        self.assertEqual(self.state(), "WAITING")
        self.assertIn("the game's process id is 4242", self.text())
        self.assertIn("game changed in memory: not yet", self.text())
        self.assertIn("data folder used: not said yet", self.text())
        self.log("settings       %s\\settings.ini: 3 of 9 options set: a=1" % own.upper(),
                 "settings menu: nothing", "title          7952987A, storage %s\\storage (1 MB)" % own,
                 "title dll x at 0x1", "virage: patching from the load-time thread", "virage: tick after script_call",
                 *["virage: ready-check 1"] * 3)
        self.assertEqual(self.state(), "WAITING")
        self.assertIn("virage-loaded.txt: load-time thread", self.text())
        self.assertIn("3 ready-check lines", self.text())
        self.assertIn("hook: not started, no export", self.text())
        self.assertIn("game changed in memory: yes", self.text())
        self.assertIn("data folder used: the trial's own", self.text())
        flight(self.run_out, finished=False, passes_flown=2)
        self.assertEqual(self.state(), "FLYING")
        self.assertIn("passes finished: 1, 2", self.text())
        flight(self.run_out)
        self.assertEqual(self.state(), "FINISHED")
        with open(os.path.join(self.run_out, "scenario.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "error", "name": "camera_not_on_route", "qpc_ticks": 9,
                                     "qpc_hz": HZ}) + "\n")
        self.assertEqual(self.state(), "ERROR")
        self.assertIn("camera_not_on_route", self.text())

    def test_a_game_that_uses_another_data_folder_is_said_at_once(self):
        self.log("settings       D:\\data\\elsewhere\\7952987A\\settings.ini written with its defaults")
        self.assertEqual(self.state(), "WRONG_DATA_FOLDER")
        self.assertIn("data folder used: ANOTHER PLACE", self.text())
        own = os.path.join(self.work, "data", "7952987A")
        # Lines that only look like the two: a DLL of the game with "storage" in its name, a menu line.
        self.log("title dll      storage_helper.dll at 0x1", "settings menu: settings.ini is not used",
                 "title          7952987A, storage %s\\storage (12 MB)" % own,
                 "settings       %s\\settings.ini: every option at default (the title's own values)" % own)
        self.assertEqual(self.state(), "WAITING")
        self.assertIn("data folder used: the trial's own", self.text())

    def test_a_start_that_did_not_work_and_a_program_that_ended(self):
        for line in ("virage: file helper: unexpected code, nothing patched",
                     "virage: start-script pointer never set; prologue not refused",
                     "virage: cannot open scenario.jsonl"):
            self.log(line)
            self.assertEqual(self.state(), "ERROR", line)
            self.assertIn("did not work", self.text())
        flight(self.run_out)
        self.assertEqual(self.state(), "ERROR", "a flight after a start that did not work is not the trial's flight")
        os.remove(os.path.join(self.run_out, "scenario.jsonl"))
        self.log("virage: prologue scripts refused")
        write(os.path.join(self.work, "exit.txt"), "3\r\n")
        self.assertEqual(self.state(), "ENDED")
        self.assertIn("ended with code 3", self.text())
        write(os.path.join(self.work, "exit.txt"), "98\r\n")
        self.assertEqual(self.state(), "ENDED")
        self.assertIn("started as administrator and started nothing", self.text())

    def test_a_folder_that_is_not_a_trials_is_refused(self):
        with self.assertRaises(virage_trial.TrialError) as caught:
            virage_trial.status(self.run_out, self.say)
        self.assertIn("give the folder that prepare got as --out", str(caught.exception))
        self.assertEqual(virage_trial.main(["status", self.run_out]), 2)


@unittest.skipUnless(os.name == "nt", "Windows processes")
class Close(Base):
    """With a copy of the system's ping as the game: it has no window, so the close message cannot reach it."""

    def setUp(self):
        super().setUp()
        import shutil
        self.program = os.path.join(self.work, "ports", "trial-game.exe")
        os.makedirs(os.path.dirname(self.program))
        shutil.copy2(os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32", "PING.EXE"), self.program)
        write(os.path.join(self.work, "trial.json"), json.dumps({"program": self.program}))
        self.started = []

    def start(self):
        from rbench import winutil
        proc = subprocess.Popen([self.program, "-n", "60", "127.0.0.1"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=winutil.CREATE_NO_WINDOW)
        self.started.append(proc)
        self.addCleanup(lambda: (proc.poll() is None and proc.kill(), proc.wait(10)))
        return proc

    def test_nothing_runs(self):
        self.assertEqual(virage_trial.close(self.work, self.say, waits=(0.2, 0.2)), "none")
        self.assertIn("no process of the trial's program is running", self.text())

    def test_only_the_trials_own_program_is_ended(self):
        proc = self.start()
        self.assertEqual(virage_trial.close(self.work, self.say, waits=(0.5, 0.5)), "killed")
        self.assertIsNotNone(proc.wait(10))
        self.assertIn("shows no window to close", self.text())
        self.assertIn("stopped by force", self.said[-1])

    def test_two_of_them_are_left_alone(self):
        first, second = self.start(), self.start()
        with self.assertRaises(virage_trial.TrialError) as caught:
            virage_trial.close(self.work, self.say, waits=(0.2, 0.2))
        self.assertIn("nothing was closed", str(caught.exception))
        self.assertIsNone(first.poll())
        self.assertIsNone(second.poll())


if __name__ == "__main__":
    unittest.main()
