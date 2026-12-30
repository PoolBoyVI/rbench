# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""timed.py: the timed run (a game that is already running, recorded for a fixed time while it is played), in fake
mode and with a stand-in program; its checks (checks_api timed.*), its words in the report and its place in a
comparison. No game, no runner and no elevated process is started."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import threading
import unittest
from unittest import mock

import core_support
from rbench import checks_api, cli, events, lock, presentmon, report, runone, scenario, timed, winutil

SCENE = "Driving through the city"


def read_json(folder, name):
    with open(os.path.join(folder, name), "r", encoding="utf-8") as handle:
        return json.load(handle)


class Base(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "",
                                             "RBENCH_FAKE_DISPLAY": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def fly(self, **options):
        options.setdefault("process", timed.FAKE_EXE)
        options.setdefault("scene", SCENE)
        options.setdefault("quiet_sample_s", 0.0)
        out = io.StringIO()
        result = timed.run(self.cfg, out=out, **options)
        return result, out.getvalue()


class Arguments(unittest.TestCase):
    def test_the_scene_is_one_clean_line(self):
        self.assertEqual(timed.clean_scene("  Driving   through\tthe city "), SCENE)
        for bad in ("", "   ", None, 7, "x" * (timed.SCENE_MAX_CHARS + 1), "a\x00b"):
            with self.assertRaises(timed.TimedRefused) as caught:
                timed.clean_scene(bad)
            self.assertEqual(caught.exception.code, "invalid")

    def test_the_fingerprint_is_the_scene_and_the_seconds(self):
        self.assertEqual(timed.fingerprint("Beach", 60), timed.fingerprint("BEACH", 60))
        self.assertNotEqual(timed.fingerprint("Beach", 60), timed.fingerprint("Beach", 120))
        self.assertNotEqual(timed.fingerprint("Beach", 60), timed.fingerprint("Indoors", 60))
        self.assertRegex(timed.fingerprint("Beach", 60), r"^[0-9a-f]{64}$")

    def test_a_runner_name_from_a_program(self):
        self.assertEqual(timed.runner_name("My-Runner.exe"), "my-runner")
        self.assertEqual(timed.runner_name("Some Game (x64).exe"), "some-game-x64")
        self.assertEqual(timed.runner_name("!!!.exe"), "program")
        self.assertLessEqual(len(timed.runner_name("a" * 80 + ".exe")), 32)

    def test_programs_with_a_window_largest_first_without_the_shells_and_ours(self):
        processes = [{"pid": 10, "ppid": 1, "name": "explorer.exe"}, {"pid": 11, "ppid": 1, "name": "game.exe"},
                     {"pid": 12, "ppid": 1, "name": "launcher.exe"}, {"pid": 13, "ppid": 1, "name": "no-window.exe"},
                     {"pid": os.getpid(), "ppid": 1, "name": "python.exe"},
                     {"pid": 14, "ppid": os.getpid(), "name": "child.exe"},
                     {"pid": 15, "ppid": 1, "name": "msedgewebview2.exe"}, {"pid": 16, "ppid": 1, "name": "a b.exe"},
                     {"pid": 17, "ppid": 1, "name": "game.exe"}]
        areas = {10: 9000, 11: 500, 12: 800, os.getpid(): 700, 14: 700, 15: 700, 16: 700, 17: 100}
        cfg = {"work_dir": "unused", "fake": False}
        with mock.patch.object(winutil, "list_processes", return_value=processes), \
                mock.patch.object(winutil, "window_processes", return_value=areas), \
                mock.patch.object(winutil, "foreground_pid", return_value=11):
            found = timed.targets(cfg)
            self.assertEqual(found, [
                {"pid": 12, "exe": "launcher.exe", "front": False, "everyday": False, "known": False},
                {"pid": 11, "exe": "game.exe", "front": True, "everyday": False, "known": False},
                {"pid": 17, "exe": "game.exe", "front": False, "everyday": False, "known": False}])
            self.assertEqual(timed.resolve_target(cfg, process="GAME.exe"), {"pid": 11, "exe": "game.exe"})
            self.assertEqual(timed.resolve_target(cfg, pid=17), {"pid": 17, "exe": "game.exe"})
            self.assertEqual(timed.resolve_target(cfg, process="game.exe", pid=17), {"pid": 17, "exe": "game.exe"})
            for wrong, code in (({"process": "no-window.exe"}, "not_found"), ({"pid": 12, "process": "game.exe"},
                                                                              "not_found"),
                                ({}, "invalid"), ({"process": "a b.exe"}, "invalid"), ({"pid": True}, "invalid"),
                                ({"process": "game"}, "invalid")):
                with self.assertRaises(timed.TimedRefused) as caught:
                    timed.resolve_target(cfg, **wrong)
                self.assertEqual(caught.exception.code, code, wrong)


    def test_the_game_of_our_own_play_is_a_game(self):
        # rbench's Play starts the game as its own child: it is listed first and may be recorded under the play's
        # lock; another program waits until that game is closed, and rbench's other children stay out.
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg = {"work_dir": work, "fake": False}
        processes = [{"pid": 14, "ppid": os.getpid(), "name": "game.exe"},
                     {"pid": 15, "ppid": os.getpid(), "name": "helper.exe"}, {"pid": 16, "ppid": 1, "name": "other.exe"}]
        held = lock.RunLock(work)
        with mock.patch.object(winutil, "list_processes", return_value=processes), \
                mock.patch.object(winutil, "window_processes", return_value={14: 100, 15: 900, 16: 800}), \
                mock.patch.object(winutil, "foreground_pid", return_value=14), \
                mock.patch.object(timed.runone, "is_foreign", return_value=True):
            self.assertEqual([item["exe"] for item in timed.targets(cfg)], ["other.exe"])
            held.acquire({"runner": "alder", "play": "profile"})
            self.addCleanup(held.release)
            self.assertEqual([item["exe"] for item in timed.targets(cfg)], ["other.exe"], "its game has not started yet")
            held.update(runner_pid=14)
            self.assertEqual([(item["exe"], item["known"]) for item in timed.targets(cfg)],
                             [("game.exe", True), ("other.exe", False)])
            self.assertEqual(timed.prepare(cfg, pid=14, scene="Beach")["target"], {"pid": 14, "exe": "game.exe"})
            with self.assertRaises(timed.TimedRefused) as caught:
                timed.prepare(cfg, pid=16, scene="Beach")
            self.assertEqual(caught.exception.code, "busy")
            self.assertIn("pick the game it started", str(caught.exception))
            held.update(play=None)              # a run of ours, not a play: nothing of it is offered
            self.assertEqual([item["exe"] for item in timed.targets(cfg)], ["other.exe"])
            # A launcher that rbench opened can be the game itself: with a runner's name it is offered. The runner that
            # a benchmark flies is not.
            for name in ("game.exe", "helper.exe"):
                core_support.library_build(cfg, "rowan", name, "exe-" + name)
            self.assertEqual([(item["exe"], item["known"]) for item in timed.targets(cfg)],
                             [("helper.exe", True), ("other.exe", False)])


class Tones(unittest.TestCase):
    def test_the_tone_is_a_wave_file(self):
        import io
        import wave
        data = timed.tone_wave(880)
        with wave.open(io.BytesIO(data), "rb") as handle:
            self.assertEqual((handle.getnchannels(), handle.getsampwidth(), handle.getframerate()), (1, 2, 22050))
            frames = handle.readframes(handle.getnframes())
            self.assertEqual(handle.getnframes(), int(22050 * timed.TONE_MS / 1000.0))
        self.assertEqual(frames[:2], b"\x00\x00", "it starts from silence")
        self.assertGreater(max(frames), 0)

    def test_the_next_way_is_tried_when_one_fails(self):
        # Live re-test: winsound.Beep raised "Failed to beep" on a PC and nobody was told.
        def sound(broken):
            played = []

            def way(name):
                def play(*arguments):
                    if name in broken:
                        raise RuntimeError("Failed to %s" % name)
                    played.append(name)
                return play

            module = mock.Mock(SND_MEMORY=4, MB_OK=0, PlaySound=way("wave"), Beep=way("beep"),
                               MessageBeep=way("system"))
            with mock.patch.dict(sys.modules, {"winsound": module}):
                return timed._tone(False, 880), played

        self.assertEqual(sound(()), ("wave", ["wave"]))
        self.assertEqual(sound(("wave",)), ("beep", ["beep"]))
        self.assertEqual(sound(("wave", "beep")), ("system", ["system"]))
        self.assertEqual(sound(("wave", "beep", "system")), ("none", []))
        self.assertIsNone(timed._tone(True, 880), "a fake run plays nothing")


class FakeRun(Base):
    def test_a_timed_run_is_an_ordinary_run_folder(self):
        emitter = events.Emitter()
        result, text = self.fly(scene="  Driving   through the city ", label="first", emit=emitter)
        self.assertEqual((result["status"], result["exit_code"], result["failure"]), ("complete", 0, None), text)
        run_dir = result["run_dir"]
        self.assertEqual(os.path.dirname(run_dir), os.path.join(self.work, "runs"))
        self.assertTrue(result["run"].endswith("-rbench-fake-game-timed"), result["run"])
        for name in ("run.json", "scenario.jsonl", "presentmon-frames.csv", "results.json", "checks.json",
                     "report.md", "harness.log"):
            self.assertTrue(os.path.isfile(os.path.join(run_dir, name)), name)
        run = read_json(run_dir, "run.json")
        self.assertEqual((run["schema"], run["mode"], run["status"], run["label"]),
                         (runone.RUN_SCHEMA, "timed", "complete", "first"))
        self.assertEqual(run["passes"], [{"pass": 1, "zone": 1, "name": SCENE, "seconds": 60, "measured": True}])
        # Its frames are kept for the Advanced page when its analysis ends, like a flight's.
        from rbench import advcache, paths
        self.assertIn("frames kept for the Advanced page (", text)
        self.assertEqual(advcache.state(paths.advanced_cache_dir(self.cfg), run_dir), "ready")
        self.assertEqual((run["route"]["name"], run["route"]["fingerprint"]),
                         ("timed", timed.fingerprint(SCENE, 60)))
        self.assertEqual(run["runner"]["exe_name"], timed.FAKE_EXE)
        self.assertEqual(run["runner"]["process_id"], os.getpid())
        self.assertEqual((run["provider"], run["input"], run["hook_pack"], run["save"]), (None, None, {}, {}))
        self.assertIn("fake", run["flags"])
        self.assertEqual(run["capture"]["backend"], "fake")
        self.assertEqual(len(run["clock_sync"]), 2)
        # The game is already running, so the PC's load at the start is the game's: kept, not judged.
        self.assertIsNone(run["machine"]["quiet"])
        self.assertIn("not judged", run["machine"]["quiet_note"])
        with open(os.path.join(run_dir, "report.md"), encoding="utf-8") as handle:
            report_text = handle.read()
        self.assertIn("PC quiet at the start: not judged: the game was already running", report_text)
        self.assertIn("- Covers the recording: first row", report_text)
        self.assertNotIn("flight mark", report_text)
        self.assertFalse(core_support.lock_exists(self.work))

        # The marks are the flight plugin's own events, so the analysis cuts the capture as it cuts a flight.
        marks = scenario.read_events(os.path.join(run_dir, "scenario.jsonl"))
        self.assertEqual([(item["event"], item["name"]) for item in marks], [
            ("anchor", "timed"), ("pass", "1"), ("setup", "spawn"), ("phase", "warmup"), ("phase", "flight"),
            ("checkpoint", "quarter"), ("checkpoint", "half"), ("checkpoint", "three_quarters"),
            ("finish", "flyover"), ("finish", "session")])
        windows = scenario.windows(marks, run["passes"])
        self.assertEqual(len(windows), 1)
        results = read_json(run_dir, "results.json")
        self.assertEqual(len(results["zones"]), 1)
        zone = results["zones"][0]
        self.assertEqual((zone["zone"], zone["name"]), (1, SCENE))
        self.assertAlmostEqual(zone["window_s"], 60 / 40.0, delta=0.4)
        self.assertGreater(zone["samples"], 10)
        self.assertTrue(results["capture_health"]["ok"], results["capture_health"]["problems"])
        self.assertAlmostEqual(results["fps_mean_of_zones"], presentmon.FakeCapture.fps, delta=3.0)
        self.assertEqual(result["fps"], results["fps_mean_of_zones"])

        checks = read_json(run_dir, "checks.json")
        status = {item["id"]: item["status"] for item in checks["checks"]}
        self.assertEqual(status, {
            "run.passes": "pass", "run.flags": "warn", "run.power": status["run.power"], "run.display": "pass",
            "timed.window": "pass", "timed.program": "pass", "timed.foreground": "pass", "timed.stall": "pass",
            "timed.tones": "pass", "capture.session": "pass", "capture.lost_events": "pass",
            "capture.frames": "pass", "capture.presentation": "pass", "cap.frame_interval_share": "pass"})
        # No group of a flight: there is no preset, route, hook or settings file to check.
        self.assertEqual([name for name in status if name.split(".")[0] in ("conditions", "clean", "camera", "title",
                                                                           "hook", "save", "runner")], [])

        types = [item["type"] for item in emitter.replay(0)]
        self.assertEqual(types[0], "run_created")
        self.assertEqual(types[-1], "run_finished")
        phases = [item["data"]["phase"] for item in emitter.replay(0) if item["type"] == "pass"]
        self.assertEqual(phases, ["started", "warm-up", "flight", "quarter", "half", "three_quarters", "finished"])
        self.assertIn("capture_ready", types)
        created = emitter.replay(0)[0]["data"]
        self.assertEqual((created["mode"], created["scene"], created["seconds"]), ("timed", SCENE, 60))
        self.assertIn("recording starts in 1 s", text)

    def test_the_report_and_the_comparison_know_a_timed_run(self):
        first, _ = self.fly(scene="Beach")
        second, _ = self.fly(scene="beach")
        other, _ = self.fly(scene="Indoors")
        with open(os.path.join(first["run_dir"], "report.md"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("this is a timed run", text)
        self.assertIn("no route: the scene 'Beach', played by hand for 60 s", text)
        self.assertIn("a timed run sets and checks none of them", text)
        self.assertIn("rbench recorded a game that was already running", text)
        summary = report.run_summary(first["run_dir"])
        self.assertEqual((summary["mode"], summary["scene"], summary["verdict"]),
                         ("timed", "Beach", "valid_with_warnings"))

        def key(result):
            loaded = report.load_run(result["run_dir"])
            return report.comparability_key(loaded["run"], loaded["results"], loaded["checks"], result["run_dir"])

        one, two, three = key(first), key(second), key(other)
        self.assertEqual(report._blocking_differences(one, two), [], "the same scene and length rank together")
        self.assertEqual(report._blocking_differences(one, three), ["route"], "another scene is another test")
        self.assertTrue(one[report.SETTINGS_FIELD].startswith(report.NOT_PROVEN))
        self.assertEqual(one["hook"], "none (timed run)")
        # Against a flight: the route key differs, so they are never ranked together.
        flight = dict(one, route="virage-reference (fingerprint 0123456789ab)", hook="shvi")
        self.assertIn("route", report._blocking_differences(one, flight))

    def test_a_stop_ends_it_as_aborted_and_leaves_nothing_behind(self):
        # Stop once the recording itself has begun (its "flight" event), whatever the PC's speed.
        cancel = threading.Event()

        def emit(type, run=None, **data):
            if type == "pass" and data.get("phase") == "flight":
                cancel.set()

        advcache = runone.module("advcache")        # the module a run asks
        with mock.patch.object(advcache, "keep", wraps=advcache.keep) as keep:
            result, text = self.fly(cancel=cancel, emit=emit)
        self.assertEqual((result["status"], result["failure"]["code"], result["exit_code"]),
                         ("aborted", "user_abort", runone.EXIT_CODES["aborted"]), text)
        self.assertEqual(result["verdict"], "invalid")
        run = read_json(result["run_dir"], "run.json")
        self.assertEqual(run["status"], "aborted")
        self.assertTrue(run["capture"], "the capture was stopped and its record kept")
        self.assertFalse(core_support.lock_exists(self.work))
        # Somebody wants the PC back: the frames are not read a second time for the Advanced page.
        self.assertEqual(keep.call_count, 0)
        self.assertNotIn("the Advanced page", text)

    def test_the_frames_are_kept_when_the_run_is_over(self):
        """The second reading of the frame file, for the Advanced page, is the last thing a run does: behind the
        last save of its record and its clean-up, so that nothing of the run waits for it. The lock is free and
        the PC is no longer kept awake by then, and the run is as it stays."""
        advcache = runone.module("advcache")        # the module a run asks
        seen, awake, keep = {}, [], advcache.keep

        def looking(cfg, run_dir):
            with open(os.path.join(run_dir, "run.json"), "rb") as handle:
                seen.update(lock=core_support.lock_exists(self.work), record=handle.read(), awake=list(awake))
            return keep(cfg, run_dir)

        with mock.patch.object(advcache, "keep", looking), mock.patch.object(winutil, "keep_awake", awake.append):
            result, text = self.fly()
        self.assertEqual((result["status"], result["exit_code"]), ("complete", 0), text)
        self.assertEqual(seen["lock"], False, "the lock was free")
        self.assertEqual((seen["awake"][:1], seen["awake"][-1:]), ([True], [False]), "no longer kept awake")
        with open(os.path.join(result["run_dir"], "run.json"), "rb") as handle:
            self.assertEqual(handle.read(), seen["record"], "the record had been saved for the last time")
        self.assertEqual(json.loads(seen["record"].decode("utf-8"))["status"], "complete")
        # Its line is in harness.log all the same, before the run's own last two lines.
        with open(os.path.join(result["run_dir"], "harness.log"), encoding="utf-8") as handle:
            lines = [line.split("] ", 1)[1] for line in handle.read().splitlines() if "] " in line]
        self.assertTrue(lines[-3].startswith("frames kept for the Advanced page ("), lines[-3:])
        self.assertTrue(lines[-2].startswith("timed run %s: complete" % result["run"]), lines[-3:])
        self.assertEqual(lines[-1], "folder: %s" % result["run_dir"])

    def test_keeping_the_frames_cannot_fail_mark_or_change_a_run(self):
        advcache = runone.module("advcache")        # the module a run asks
        usual, _text = self.fly()
        flags = read_json(usual["run_dir"], "run.json")["flags"]
        for error, said in ((RuntimeError("boom"), "RuntimeError: boom"), (KeyboardInterrupt(), "interrupted")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(advcache, "keep", side_effect=error):
                    try:
                        result, text = self.fly()
                    except KeyboardInterrupt:       # (caught here: it would end the whole test run)
                        self.fail("a Ctrl+C in the run's last second went through the run")
                self.assertEqual((result["status"], result["exit_code"], result["failure"], result["verdict"]),
                                 (usual["status"], 0, None, usual["verdict"]), text)
                self.assertEqual(read_json(result["run_dir"], "run.json")["flags"], flags)
                self.assertEqual([line.split("] ", 1)[1] for line in text.splitlines() if "Advanced page" in line],
                                 ["the frames were not kept for the Advanced page (%s); the page reads them when it "
                                  "is opened" % said])
                self.assertIn("timed run %s: complete" % result["run"], text, "the run's own last lines follow")
                self.assertFalse(core_support.lock_exists(self.work))

    def test_a_recording_during_our_own_play_leaves_the_plays_lock(self):
        os.makedirs(self.work, exist_ok=True)
        held = lock.RunLock(self.work)
        held.acquire({"runner": "alder", "play": "profile"})
        self.addCleanup(held.release)
        before = lock.read_lock(lock.lock_path(self.work))
        result, text = self.fly(seconds=20)
        self.assertEqual(result["status"], "complete", text)
        self.assertEqual(lock.read_lock(lock.lock_path(self.work)), before)
        self.assertIn("rbench's Play started", read_json(result["run_dir"], "run.json")["timed"]["started_by"])

    def test_refused_with_nothing_started(self):
        for wrong, code in (({"process": "nope.exe"}, "not_found"), ({"scene": ""}, "invalid"),
                            ({"seconds": 5}, "invalid"), ({"seconds": 60.5}, "invalid"),
                            ({"countdown": 1}, "invalid"), ({"label": "x" * 201}, "invalid")):
            with self.assertRaises(timed.TimedRefused) as caught:
                self.fly(**wrong)
            self.assertEqual(caught.exception.code, code, wrong)
        held = lock.RunLock(self.work)
        os.makedirs(self.work, exist_ok=True)
        held.acquire({"runner": "other"})
        try:
            with self.assertRaises(timed.TimedRefused) as caught:
                self.fly()
            self.assertEqual(caught.exception.code, "busy")
        finally:
            held.release()
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))

    def test_the_command_line(self):
        out = io.StringIO()
        self.assertEqual(cli.cmd_timed(self.cfg, None, None, None, None, "", out), 0)
        self.assertIn(timed.FAKE_EXE, out.getvalue())
        out = io.StringIO()
        self.assertEqual(cli.cmd_timed(self.cfg, timed.FAKE_EXE, "", None, None, "", out), runone.EXIT_USAGE)
        self.assertIn("refused: name the scene", out.getvalue())
        out = io.StringIO()
        with mock.patch.object(winutil, "machine_state", wraps=lambda sample_s=2.0: _machine()):
            self.assertEqual(cli.cmd_timed(self.cfg, timed.FAKE_EXE, "Beach", 20, 3, "cli", out), 0, out.getvalue())
        self.assertIn("timed run", out.getvalue())
        arguments = cli.build_parser().parse_args(["timed", "game.exe", "--scene", "Beach", "--seconds", "30"])
        self.assertEqual((arguments.process, arguments.scene, arguments.seconds, arguments.countdown),
                         ("game.exe", "Beach", 30, None))


def _machine():
    return {"gpu": "Test adapter", "gpu_vendor": "other", "driver": "1.0", "display": "1920x1080@60",
            "on_battery": False, "power_plan": "Balanced", "quiet": True, "cpu_load_percent": 1.0,
            "gpu_utilization_percent": 1.0, "sample_s": 0.0}


class RealProgram(Base):
    """Not fake mode: a stand-in program (constructed process list), the synthetic capture given as a factory."""

    def setUp(self):
        Base.setUp(self)
        self.cfg = dict(self.cfg, fake=False)
        self.image = os.path.join(self.work, "game.exe")
        os.makedirs(self.work, exist_ok=True)
        with open(self.image, "wb") as handle:
            handle.write(b"MZ constructed, never started")
        self.alive = True
        self.front = [777]
        patches = [
            mock.patch.object(winutil, "list_processes", return_value=[{"pid": 777, "ppid": 1, "name": "game.exe"}]),
            mock.patch.object(winutil, "window_processes", return_value={777: 100}),
            mock.patch.object(winutil, "foreground_pid", side_effect=lambda: self.front[0]),
            mock.patch.object(winutil, "pid_alive", side_effect=lambda pid: self.alive),
            mock.patch.object(winutil, "process_image", return_value=self.image),
            mock.patch.object(winutil, "machine_state", side_effect=lambda sample_s=2.0: _machine()),
            mock.patch.object(timed, "_tone", lambda fake, frequency: "wave"),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def factory(self, cfg, run_dir, process_name):
        return presentmon.FakeCapture("", "", run_dir, process_name)

    def test_the_program_is_recorded_by_name_and_process(self):
        # The game is behind another window for a part of the recording.
        timer = threading.Timer(7.0, lambda: self.front.__setitem__(0, 1))
        timer.start()
        self.addCleanup(timer.cancel)
        result, text = self.fly(process="game.exe", seconds=10, countdown=3, capture_factory=self.factory)
        self.assertEqual(result["status"], "complete", text)
        run = read_json(result["run_dir"], "run.json")
        self.assertEqual((run["runner"]["name"], run["runner"]["exe_name"], run["runner"]["process_id"]),
                         ("game", "game.exe", 777))
        self.assertRegex(run["runner"]["exe_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(run["build"]["key"], "exe-" + run["runner"]["exe_sha256"][:12])
        self.assertNotIn("fake", run["flags"])
        front = run["timed"]["foreground"]
        self.assertGreater(front["polls"], 20)
        self.assertLess(front["hits"], front["polls"])
        # The first seconds are not looked at (the player is clicking back in); the looks that missed are kept.
        self.assertEqual(front["grace_s"], timed.FRONT_GRACE_S)
        self.assertLess(front["polls"], 10 * 4 - 8)
        self.assertEqual(len(front["misses_at_s"]), front["polls"] - front["hits"])
        self.assertGreaterEqual(min(front["misses_at_s"]), timed.FRONT_GRACE_S)
        self.assertEqual(run["timed"]["tones"], {"start": "wave", "end": "wave"})
        results = read_json(result["run_dir"], "results.json")
        self.assertAlmostEqual(results["zones"][0]["window_s"], 10.0, delta=0.5)
        self.assertEqual(results["capture_health"]["process_id"], 777)
        status = {item["id"]: item["status"] for item in read_json(result["run_dir"], "checks.json")["checks"]}
        self.assertEqual((status["timed.window"], status["timed.program"], status["timed.foreground"],
                          status["timed.stall"]), ("pass", "pass", "warn", "pass"))
        self.assertFalse(core_support.lock_exists(self.work))

    def test_a_program_that_ends_fails_the_run(self):
        timer = threading.Timer(1.0, lambda: setattr(self, "alive", False))
        timer.start()
        self.addCleanup(timer.cancel)
        result, text = self.fly(process="game.exe", seconds=10, countdown=3, capture_factory=self.factory)
        self.assertEqual((result["status"], result["failure"]["code"]), ("failed", "runner_exited"), text)
        self.assertIn("ended before the recording was over", result["failure"]["detail"])
        self.assertEqual(result["verdict"], "invalid")
        self.assertFalse(core_support.lock_exists(self.work))


class Checks(unittest.TestCase):
    def entries(self, timed_block=None, zone=None, flags=(), capture=None):
        run = {"mode": "timed", "flags": list(flags), "capture": capture or {"backend": "direct"},
               "timed": dict({"seconds": 60, "target_alive_at_end": True, "foreground": {"polls": 240, "hits": 240}},
                             **(timed_block or {}))}
        results = {"zones": [dict({"window_s": 60.0, "worst_frame_ms": 40.0}, **(zone or {}))]}
        return {item["id"]: item for item in checks_api._timed_entries(run, results)}

    def test_a_clean_recording_passes(self):
        self.assertEqual({key: item["status"] for key, item in self.entries().items()},
                         {"timed.window": "pass", "timed.program": "pass", "timed.foreground": "pass",
                          "timed.stall": "pass"})

    def test_what_fails_and_what_warns(self):
        self.assertEqual(self.entries(zone={"window_s": 58.9})["timed.window"]["status"], "fail")
        self.assertEqual(self.entries(zone={"window_s": 60.4})["timed.window"]["status"], "pass")
        self.assertEqual(self.entries({"target_alive_at_end": False})["timed.program"]["status"], "fail")
        self.assertEqual(self.entries({"target_alive_at_end": None})["timed.program"]["status"], "unknown")
        self.assertEqual(self.entries({"foreground": {"polls": 240, "hits": 200}})["timed.foreground"]["status"],
                         "warn")
        self.assertEqual(self.entries({"foreground": {"polls": 240, "hits": 229}})["timed.foreground"]["status"],
                         "pass")
        self.assertEqual(self.entries({"foreground": None})["timed.foreground"]["status"], "unknown")
        self.assertEqual(self.entries(zone={"worst_frame_ms": 1500.0})["timed.stall"]["status"], "warn")
        stalled = self.entries(zone={"worst_frame_ms": 9000.0})["timed.stall"]
        self.assertEqual(stalled["status"], "fail")
        self.assertIn("9.0 s", stalled["observed"])
        self.assertEqual(self.entries(zone={"worst_frame_ms": None})["timed.stall"]["status"], "unknown")

    def test_what_the_capture_warned_about_is_a_check(self):
        # Live re-test: after a switch to another window the report said "with warnings" and the checks "valid".
        text = "zone 1 (pass 1): the present mode changed inside the window (Composed: Flip; Hardware: Independent Flip)"
        warned = checks_api._timed_capture_warnings({"capture_health": {"warnings": [text]}})[0]
        self.assertEqual((warned["id"], warned["status"]), ("capture.presentation", "warn"))
        self.assertIn(text, warned["observed"])
        self.assertIn("switching to another window", warned["observed"])
        # The analysis's own words name the cause since the second live flight: it is then not said twice.
        own = ("zone 1 (pass 1): the way frames reached the screen changed inside the window, as when another window "
               "or an overlay comes over the game (present modes Composed: Flip; Hardware: Independent Flip)")
        self.assertEqual(checks_api._timed_capture_warnings({"capture_health": {"warnings": [own]}})[0]["observed"],
                         own[:297] + "..." if len(own) > 300 else own)
        self.assertEqual(checks_api._timed_capture_warnings({"capture_health": {"warnings": []}})[0]["status"], "pass")
        self.assertEqual(checks_api._timed_capture_warnings({}), [])

    def test_a_recording_without_a_tone_says_so(self):
        def tones(block, flags=()):
            return checks_api._timed_tone_entry({"mode": "timed", "flags": list(flags), "timed": block})

        self.assertEqual(tones({"tones": {"start": "wave", "end": "beep"}})[0]["status"], "pass")
        silent = tones({"tones": {"start": "none", "end": "none"}})[0]
        self.assertEqual(silent["status"], "warn")
        self.assertIn("could not hear the start and the end of the recording", silent["evidence"])
        self.assertEqual(tones({"tones": {"start": "wave", "end": None}})[0]["status"], "warn")
        self.assertEqual(tones({}), [], "a run made before tones were recorded")
        self.assertEqual(tones({"tones": None}, flags=["fake"])[0]["status"], "pass")

    def test_the_times_the_game_was_not_in_front_are_named(self):
        found = self.entries({"foreground": {"polls": 100, "hits": 85, "misses_at_s": [12.5, 12.8, 13.0]}})
        self.assertEqual(found["timed.foreground"]["status"], "warn")
        self.assertIn("not in front from 12.5 to 13.0 s (about 0.5 s) of the recording",
                      found["timed.foreground"]["observed"])
        # Second live re-test: an alt-tab of 8.5 s was a list of twelve moments "and later", one of them twice.
        away = [round(29.3 + 0.25 * step, 1) for step in range(35)] + [30.0, 51.0]
        self.assertEqual(checks_api._away_spans(away), ["from 29.3 to 37.8 s (about 8.5 s)", "at 51.0 s"])
        self.assertEqual(checks_api._away_spans(None), [])
        self.assertEqual(checks_api._away_spans([float(n * 5) for n in range(8)])[-1], "and 2 more time(s)")

    def test_the_captures_warning_is_told_once_and_the_advice_is_whole(self):
        # Second live re-test: the present-mode change stood in the report three times, and the long advice of
        # lab.output was cut off in the middle of a word.
        from rbench import lab, report
        text = "zone 1 (pass 1): the present mode changed inside the window (Composed: Flip; Hardware: Independent Flip)"
        run = {"mode": "timed", "status": "complete", "flags": [], "timed": {"scene": "Beach", "seconds": 60},
               "passes": [{"pass": 1, "zone": 1, "name": "Beach", "seconds": 60, "measured": True}]}
        results = {"zones": [{"pass": 1}], "capture_health": {"ok": True, "warnings": [text]}}
        check = checks_api._timed_capture_warnings(results)[0]
        advice = checks_api.entry("lab.output", "warn", "the desktop at 3840x2160",
                                  "3840x2400@120: " + lab.output_advice("3840x2400@120"), "run.json machine.display")
        checks = {"verdict": "valid_with_warnings", "checks": [check, advice]}
        verdict = report.validity(run, results, checks)
        self.assertEqual(verdict["warnings"], ["2 check(s) gave a warning: capture.presentation, lab.output"])
        sentence = report._check_sentence(advice, run["passes"])
        self.assertIn("still says this)", sentence)
        self.assertNotIn("...", advice["observed"])
        self.assertTrue(sentence.endswith("[lab.output]"))
        # Without that check (a flight, or an older timed run) the capture's warning is told as before.
        self.assertIn(text, report.validity(run, results, {"verdict": "valid", "checks": []})["warnings"])
        section = "\n".join(report._presentation_section({"zones": [{"pass": 1, "zone": 1, "name": "Beach",
                                                                     "diagnostics": {}}]}))
        self.assertIn("'Tearing allowed' list every value seen", section)
        self.assertEqual(self.entries({"foreground": {"polls": 100, "hits": 90}})["timed.foreground"]["status"], "pass")

    def test_a_busy_pc_is_no_warning_of_a_timed_run(self):
        # First live run: the game's own load made "the PC was busy" a warning, with the evidence "flags: none".
        run = {"mode": "timed", "flags": [], "machine": {"quiet": None, "on_battery": False}, "passes": []}
        found = {item["id"]: item for item in checks_api._run_entries(run, [], None)}
        self.assertEqual((found["run.flags"]["status"], found["run.flags"]["observed"]), ("pass", "none"))

    def test_frames_at_the_60_fps_limit(self):
        def cap(share):
            results = {"zones": [{"diagnostics": {"frame_interval_share": share}}]}
            return checks_api._timed_cap_entries(results, None)[0]

        # First live run: 8.4 % of the frames at the limit with an average of 41 fps is a played scene, no warning.
        self.assertEqual((cap(0.084)["status"], cap(0.084)["observed"]), ("pass", "8.4 % of frames at 16.667 ms"))
        self.assertEqual(cap(0.49)["status"], "pass")
        self.assertEqual(cap(0.5)["status"], "warn")
        self.assertEqual(cap(None)["status"], "unknown")
        self.assertEqual(checks_api._timed_cap_entries({}, "no results")[0]["evidence"], "no results")

    def test_a_fake_run_is_judged_by_its_speed(self):
        fake = {"flags": ["fake"], "capture": {"backend": "fake"}}
        run = {"mode": "timed", "flags": ["fake"], "capture": {"backend": "fake"}, "env": {"RBENCH_FAKE_SPEED": "40"},
               "timed": {"seconds": 60, "target_alive_at_end": True, "foreground": None}}
        self.assertEqual(checks_api.fake_speed(run), 40.0)
        found = {item["id"]: item["status"] for item in checks_api._timed_entries(
            run, {"zones": [{"window_s": 1.5, "worst_frame_ms": 40.0}]})}
        self.assertEqual(found["timed.window"], "pass")
        self.assertEqual(found["timed.foreground"], "pass")
        self.assertTrue(checks_api.is_timed(run))
        self.assertFalse(checks_api.is_timed(fake))


class TheGameComesFirst(unittest.TestCase):
    def test_everyday_programs_are_listed_after_the_game(self):
        # Live: "Program to record" defaulted to a chat app, because its window was the largest.
        from unittest import mock
        from rbench import timed
        processes = [{"pid": 11, "name": "claude.exe", "ppid": 1}, {"pid": 12, "name": "game.exe", "ppid": 1},
                     {"pid": 13, "name": "chrome.exe", "ppid": 1}]
        with mock.patch.object(timed.winutil, "window_processes", return_value={11: 900, 12: 100, 13: 500}), \
                mock.patch.object(timed.winutil, "foreground_pid", return_value=11), \
                mock.patch.object(timed.winutil, "list_processes", return_value=processes):
            found = timed.targets({})
        self.assertEqual([item["exe"] for item in found], ["game.exe", "claude.exe", "chrome.exe"])
        self.assertEqual([item["everyday"] for item in found], [False, True, True])

    def test_only_a_runner_is_known(self):
        # Live: a tool of the PC's maker was picked as the program to record, because it was no everyday program.
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg = {"work_dir": work}
        core_support.library_build(cfg, "rowan", "myrunner.exe")
        core_support.library_build(cfg, "rowan", "other.exe", "exe-ba9876543210")      # the default build
        processes = [{"pid": 11, "name": "MakersTool.exe", "ppid": 1}, {"pid": 12, "name": "MyRunner.exe", "ppid": 1},
                     {"pid": 13, "name": "chrome.exe", "ppid": 1}, {"pid": 14, "name": "Birch.exe", "ppid": 1},
                     {"pid": 15, "name": "Other.exe", "ppid": 1}]       # something else with the name of a build
        windows = {11: 900, 12: 100, 13: 990, 14: 50, 15: 980}
        with mock.patch.object(winutil, "window_processes", return_value=windows), \
                mock.patch.object(winutil, "foreground_pid", return_value=11), \
                mock.patch.object(winutil, "list_processes", return_value=processes), \
                mock.patch.object(timed.runone, "is_foreign", side_effect=lambda cfg, pid: pid != 15):
            self.assertEqual([(item["exe"], item["known"]) for item in timed.targets(cfg)],
                             [("MyRunner.exe", True), ("Birch.exe", True), ("Other.exe", False),
                              ("MakersTool.exe", False), ("chrome.exe", False)])


if __name__ == "__main__":
    unittest.main()
