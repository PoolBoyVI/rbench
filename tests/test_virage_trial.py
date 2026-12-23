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


def flight(folder, beside=None, finished=True, passes_flown=6):
    """A flight of the route's own model: every zone's camera 30 ms behind its place, with all events.
    beside: a pass whose camera flies one metre beside the route."""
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
                at, x + (1.0 if beside == number else 0.0), y, z, yaw, yaw))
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
        self.game = write(os.path.join(self.work, "the game", "game 100%.exe"), b"constructed game")
        self.dll = write(os.path.join(self.work, "virage", "tools", "virage.dll"), b"constructed flight file")
        self.run = os.path.join(self.work, "runs", "20260101T000000Z-alder-a")
        title = os.path.join(self.run, "data", "7952987A")
        write(os.path.join(title, "settings.ini"), b"[graphics]\n")
        write(os.path.join(title, "saves", "a", "b", "SettingsProfileSettings~1"), b"profile")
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
            "ALDER_DATA_DIR": os.path.join(out, "data"), "ALDER_CACHE_DIR": os.path.join(out, "cache")})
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
                      lines[2])
        self.assertEqual(lines[-4:], [
            'cd /d "%s"' % os.path.dirname(self.program),
            '"%s" run "%s" --execute --console series-x > "%s" 2>&1' % (
                self.program, self.game.replace("%", "%%"), os.path.join(run_out, "runner.log")),
            '> "%s" echo %%ERRORLEVEL%%' % os.path.join(out, "exit.txt"), ""])
        self.assertEqual(sorted(os.listdir(run_out)), ["p5-path.csv", "p6-path.csv", "virage.dll"])
        kept = sorted(os.path.relpath(os.path.join(root, name), os.path.join(out, "data")).replace("\\", "/")
                      for root, _dirs, names in os.walk(os.path.join(out, "data")) for name in names)
        self.assertEqual(kept, ["7952987A/saves/a/b/SettingsProfileSettings~1", "7952987A/settings.ini"],
                         "the settings and the profile settings, never a save")
        self.assertFalse(os.path.isdir(os.path.join(out, "data", "7952987A", "storage")))
        with open(os.path.join(out, "trial.json"), encoding="utf-8") as handle:
            trial = json.load(handle)
        self.assertEqual((trial["schema"], trial["prefix"], len(trial["passes"])), (virage_trial.SCHEMA, "ALDER", 6))
        self.assertEqual(trial["dll_sha256"], hashlib.sha256(b"constructed flight file").hexdigest())
        self.assertIn("proxy beside the program: yes", self.text())

    def test_refusals_change_nothing(self):
        write(os.path.join(self.work, "full", "a.txt"))
        cases = [({"out_dir": os.path.join(self.work, "full")}, "not empty"),
                 ({"out_dir": os.path.join(self.work, "with space")}, "a space"),
                 ({"dll": os.path.join(self.work, "nowhere.dll")}, "--dll is not a file"),
                 ({"program": write(os.path.join(self.work, "ports", "other.exe"), b"another")}, "SHA-256 differs")]
        for changes, wanted in cases:
            with self.assertRaises(virage_trial.TrialError) as caught:
                self.prepare(**changes)
            self.assertIn(wanted, str(caught.exception))
        for changes, wanted in (({"command": ["a.exe", "play", self.game]}, "no runner command"),
                                ({"command": ["a.exe", "run", self.game + "\u00e9", "--execute"]}, "not plain ASCII"),
                                ({"command": ["a.exe", "run", "game.exe", "--execute"]}, "no usable path"),
                                ({"runner": {"prefix": None}}, "no runner prefix"),
                                ({"env": {"BIRCH_RESOLUTION": "1"}}, "no variable that starts with ALDER_")):
            self.record(changes)
            with self.assertRaises(virage_trial.TrialError) as caught:
                self.prepare()
            self.assertIn(wanted, str(caught.exception))
        self.record({})
        os.remove(os.path.join(self.run, "data", "7952987A", "settings.ini"))
        with self.assertRaises(virage_trial.TrialError) as caught:
            self.prepare()
        self.assertIn("no settings file", str(caught.exception))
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
                                     os.path.join(self.work, "runner.log"), os.path.join(self.work, "exit.txt"))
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


class Status(Base):
    def state(self):
        self.said = []
        return virage_trial.status(self.work, self.say)

    def test_the_words(self):
        run_out = os.path.join(self.work, "run")
        os.makedirs(run_out)
        self.assertEqual(self.state(), "WAITING")
        self.assertIn("proxy.log: not there", self.text())
        write(os.path.join(run_out, "proxy.log"), "0.1 hook: loaded at 0x7ff\n0.2 hook: not started, no export x\n")
        write(os.path.join(run_out, "virage-loaded.txt"), "load-time thread\n")
        write(os.path.join(run_out, "runner.log"), "title 7952987A\nvirage: patching\n" + "virage: ready-check 1\n" * 3)
        self.assertEqual(self.state(), "WAITING")
        self.assertIn("virage-loaded.txt: load-time thread", self.text())
        self.assertIn("3 ready-check lines", self.text())
        self.assertIn("hook: not started, no export", self.text())
        flight(run_out, finished=False, passes_flown=2)
        self.assertEqual(self.state(), "FLYING")
        self.assertIn("passes finished: 1, 2", self.text())
        flight(run_out)
        self.assertEqual(self.state(), "FINISHED")
        with open(os.path.join(run_out, "scenario.jsonl"), "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event": "error", "name": "camera_not_on_route", "qpc_ticks": 9,
                                     "qpc_hz": HZ}) + "\n")
        self.assertEqual(self.state(), "ERROR")
        self.assertIn("camera_not_on_route", self.text())

    def test_a_refusal_and_a_program_that_ended(self):
        run_out = os.path.join(self.work, "run")
        write(os.path.join(run_out, "runner.log"), "virage: file helper: unexpected code, nothing patched\n")
        self.assertEqual(self.state(), "ERROR")
        self.assertIn("refused", self.text())
        write(os.path.join(self.work, "exit.txt"), "3\r\n")
        self.assertEqual(self.state(), "ENDED")
        self.assertIn("ended with code 3", self.text())


if __name__ == "__main__":
    unittest.main()
