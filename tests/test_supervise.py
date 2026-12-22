# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import subprocess
import types
import unittest
from unittest import mock

import core_support
from rbench import lock, runone, supervise, winutil


class OutcomeTest(unittest.TestCase):
    """One harness run per outcome, with the fake runner and stand-ins for the
    other owners' modules. Each asserts the final run.json, that no process of
    ours is left and that the lock is gone."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)

    def run_fake(self, **arguments):
        result = core_support.run_fake(self.work, **arguments)
        self.addCleanup(self.kill_leftovers, result)
        record = result["record"]
        self.assertIsNotNone(record, result["output"])
        self.assertFalse(core_support.lock_exists(self.work), "the lock is left")
        self.assertFalse(os.path.exists(lock.stop_path(self.work)))
        self.assertEqual(core_support.fake_runner_processes(result["run_dir"]), [], "the fake runner is left")
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [],
                         "a child process is left")
        self.assertEqual(len(record["clock_sync"]), 2)
        self.assertIn("fake", record["flags"])
        self.assertTrue(record["timeline_qpc"]["runner_exited"])
        return result

    @staticmethod
    def kill_leftovers(result):
        for pid in core_support.fake_runner_processes(result["run_dir"] or ""):
            winutil.terminate_pid(pid)

    def assert_failure(self, result, status, code, exit_code):
        record = result["record"]
        self.assertEqual(record["status"], status, result["output"])
        self.assertEqual((record["failure"] or {}).get("code"), code, result["output"])
        self.assertEqual(result["code"], exit_code)
        # A failed run is analysed too, with its final status already in run.json.
        self.assertEqual(result["calls"], [("analyse", status), ("checks", status), ("report", status)])

    def test_complete(self):
        # Without capture.py (the presentmon path); the other outcomes go through capture.open's stand-in.
        result = self.run_fake(zones="4,5", capture=False)
        record = result["record"]
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual(record["status"], "complete")
        self.assertIsNone(record["failure"])
        self.assertEqual(record["runner"]["exit_code"], 0)
        for key, value in record["timeline_qpc"].items():
            self.assertGreater(value, 0, key)
        timeline = record["timeline_qpc"]
        self.assertTrue(timeline["capture_started"] <= timeline["runner_started"] <= timeline["first_event"]
                        <= timeline["finished"] <= timeline["runner_exited"])
        self.assertEqual([p["zone"] for p in record["passes"]], [4, 5])
        self.assertNotIn("runner_killed", record["flags"])
        self.assertIn("no_profile_container", record["flags"])
        self.assertFalse(record["profile_container"]["in_place"])
        self.assertEqual(result["calls"], [("analyse", "complete"), ("checks", "complete"), ("report", "complete")])
        with open(os.path.join(result["run_dir"], "keys.txt"), "r", encoding="ascii") as handle:
            keys = handle.read().splitlines()
        self.assertIn("Enter 0.200 0.000", keys)
        self.assertGreaterEqual(record["input_presses"]["accepts"], 1)
        self.assertEqual(keys.count("Enter 0.200 0.000"), record["input_presses"]["accepts"])
        self.assertEqual(keys.count("J 0.150 0.000"), record["input_presses"]["nudges"])
        for name in ("runner.log", "scenario.jsonl", "p1-flight-camera.csv", "p2-flight-camera.csv", "p2-path.csv",
                     "harness.log", "presentmon-frames.csv", "results.json", "checks.json", "report.md"):
            self.assertTrue(os.path.isfile(os.path.join(result["run_dir"], name)), name)
        self.assertIn("close message posted", result["output"])
        self.assertIn("this is the first start of the host", result["output"])
        self.assertTrue(record["runner"]["host_first_start"])
        stub = [c for c in core_support.StubCapture.instances if c.run_dir == result["run_dir"]][0]
        self.assertEqual(stub.calls, ["start", "stop"])
        self.assertEqual(stub.process_id, record["runner"]["process_id"])
        self.assertEqual(stub.process_name, "alder.exe")

    def test_typed_events_of_the_supervisor(self):
        # Design 7.3.4: runner_log, loading, world_reached and every pass phase in order, for each pass.
        from rbench import events
        emitter = events.Emitter()
        result = self.run_fake(zones="4,5", emit=emitter)
        self.assertEqual(result["code"], 0, result["output"])
        found = emitter.replay(0)
        reached = [event for event in found if event["type"] == "world_reached"]
        self.assertEqual(len(reached), 1)
        self.assertGreater(reached[0]["data"]["seconds"], 0)
        self.assertGreaterEqual(reached[0]["data"]["accepts"], 1)
        self.assertTrue([event for event in found if event["type"] == "runner_log"])
        passes = [event["data"] for event in found if event["type"] == "pass"]
        numbers = sorted({item["pass"] for item in passes})
        self.assertEqual(len(numbers), 2)
        for number in numbers:
            phases = [item["phase"] for item in passes if item["pass"] == number]
            self.assertEqual(phases, [phase for phase in supervise.PASS_PHASES if phase in phases], phases)
            for phase in ("started", "flight", "finished"):
                self.assertIn(phase, phases)
            finished = [item for item in passes if item["pass"] == number and item["phase"] == "finished"][0]
            self.assertGreater(finished["flight_s"], 0)
            self.assertEqual(finished["zone"], 4 if number == numbers[0] else 5)
            self.assertGreater(finished["planned_s"], 0)
        first_pass = next(index for index, event in enumerate(found) if event["type"] == "pass")
        self.assertLess(found.index(reached[0]), first_pass)

    def test_hook_inert(self):
        result = self.run_fake(fail="hook_inert")
        self.assert_failure(result, "failed", "hook_inert", 1)
        self.assertIn("staying inert", result["record"]["failure"]["detail"])
        self.assertEqual(result["record"]["runner"]["exit_code"], 0)      # closed by its window

    def test_hook_timeout(self):
        result = self.run_fake(fail="hook_timeout", speed=60)
        self.assert_failure(result, "failed", "hook_timeout", 1)
        self.assertIn("180 s", result["record"]["failure"]["detail"])

    def test_startup_timeout(self):
        result = self.run_fake(fail="startup_timeout", speed=60)
        self.assert_failure(result, "failed", "startup_timeout", 1)
        self.assertIn("1200 s", result["record"]["failure"]["detail"])
        self.assertGreater(result["record"]["timeline_qpc"]["hook_ready"], 0)
        self.assertEqual(result["record"]["timeline_qpc"]["first_event"], 0)
        self.assertIn("waiting for the game to reach the world", result["output"])

    def test_scenario_error_after_a_good_pass(self):
        result = self.run_fake(fail="scenario_error", zones="4,5")
        self.assert_failure(result, "incomplete", "scenario_error", 3)
        self.assertIn("camera_not_on_route", result["record"]["failure"]["detail"])
        self.assertIn("pass 2 zone 5", result["record"]["failure"]["detail"])
        self.assertIn("pass 1 zone 4 port-road: flight finished", result["output"])

    def test_runner_exits_early(self):
        result = self.run_fake(fail="exit")
        self.assert_failure(result, "failed", "runner_exited", 1)
        self.assertIn("exit code 3", result["record"]["failure"]["detail"])
        self.assertEqual(result["record"]["runner"]["exit_code"], 3)

    def test_runner_stalls(self):
        result = self.run_fake(fail="stall")
        self.assert_failure(result, "failed", "runner_stalled", 1)
        # A frozen runner takes no close message: it is ended by force.
        self.assertIn("runner_killed", result["record"]["flags"])
        self.assertIn("ended by force", result["output"])

    def test_foreign_runner_appears(self):
        foreign = []

        def start_foreign(work):
            run_dir = None

            def anchored():
                nonlocal run_dir
                run_dir = core_support.latest_run_dir(work)
                return run_dir and core_support.file_contains(os.path.join(run_dir, "harness.log"), "anchored")

            if core_support.wait_for(anchored, 60):
                foreign.append(core_support.start_foreign(work))

        result = self.run_fake(zones="6", during=start_foreign)
        self.assertEqual(len(foreign), 1, result["output"])
        try:
            record = result["record"]
            self.assertEqual(record["status"], "aborted", result["output"])
            self.assertEqual(record["failure"]["code"], "foreign_process")
            self.assertEqual(result["code"], 5)
            # Ours was closed, theirs was not touched.
            self.assertEqual(record["runner"]["exit_code"], 0)
            self.assertIsNone(foreign[0].poll())
        finally:
            foreign[0].kill()
            foreign[0].wait(5)


class PieceTest(unittest.TestCase):
    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)

    def test_tail_gives_complete_lines_only(self):
        path = os.path.join(self.folder, "scenario.jsonl")
        tail = supervise.Tail(path)
        self.assertEqual(tail.lines(), [])
        with open(path, "wb") as handle:
            handle.write(b'{"a":1}\r\n{"b":')
        self.assertEqual(tail.lines(), [b'{"a":1}'])
        with open(path, "ab") as handle:
            handle.write(b'2}\n')
        self.assertEqual(tail.lines(), [b'{"b":2}'])
        with open(path, "wb") as handle:                    # replaced by a shorter file
            handle.write(b"new\n")
        self.assertEqual(tail.lines(), [b"new"])

    def test_timing(self):
        real = supervise.Timing.for_runner(600)
        self.assertEqual((real.startup_timeout_s, real.hook_timeout_s, real.stall_s, real.close_wait_s),
                         (600.0, 180.0, 60.0, 20.0))
        self.assertEqual(real.flight_limit_s(60), 75.0)
        fast = supervise.Timing.for_runner(1200, speed=20)
        self.assertEqual(fast.startup_timeout_s, 60.0)
        self.assertEqual(fast.flight_limit_s(60), 3.75)
        self.assertEqual((fast.close_wait_s, fast.stall_s, fast.hook_timeout_s), (3.0, 3.0, 9.0))
        # Floors: starting Python and closing a window do not get faster.
        faster = supervise.Timing.for_runner(600, speed=100)
        self.assertEqual((faster.close_wait_s, faster.hook_timeout_s, faster.stall_s), (3.0, 3.0, 0.6))

    def start_fake(self, **environ):
        env = dict(os.environ, RBENCH_FAKE_SPEED="20", BENCHMARK_RUN_DIR=self.folder, **environ)
        env.pop("RBENCH_FAKE_FAIL", None)
        log = open(os.path.join(self.folder, "runner.log"), "ab")
        self.addCleanup(log.close)
        proc = subprocess.Popen([sys.executable, "-I", runone.fake_runner_path(), "run", "game.exe", "--execute"],
                                env=env, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.assertTrue(core_support.wait_for(lambda: winutil.find_main_window(proc.pid) is not None, 20))
        return proc

    def test_close_message_ends_the_runner_with_code_0(self):
        proc = self.start_fake()
        lines = []
        # A stale window handle is replaced by the window found again.
        result = supervise.stop_runner(proc, 0x7FFFFFF0, supervise.Timing(settle_s=0.1), lines.append)
        self.assertEqual(result, {"how": "closed", "exit_code": 0})
        self.assertIn("close message posted to the runner's window", lines)

    def test_a_process_without_window_is_ended_by_force(self):
        proc = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"],
                                stdin=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        lines = []
        result = supervise.stop_runner(proc, None, supervise.Timing(), lines.append, settle=False)
        self.assertEqual(result["how"], "killed")
        self.assertIsNotNone(proc.poll())
        self.assertIn("WARNING the runner has no window to close", lines)

    def test_already_ended(self):
        proc = subprocess.Popen([sys.executable, "-I", "-c", "pass"], creationflags=winutil.CREATE_NO_WINDOW)
        proc.wait(10)
        self.assertEqual(supervise.stop_runner(proc, None, supervise.Timing(), print), {"how": "already",
                                                                                     "exit_code": 0})


class FrontTest(unittest.TestCase):
    """The runner's window must be in front for the flights: it is asked again while the game loads, and only a
    window that is still not there when the first flight starts is recorded."""

    PASSES = [{"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": False},
              {"pass": 2, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}]

    def setUp(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        self.front, self.asked, self.lines, self.size, self.over = False, [], [], [0], []
        for name, stand_in in (("find_main_window", lambda pid: 77), ("is_foreground", lambda hwnd: self.front),
                               ("set_foreground", self.ask), ("covering", lambda hwnd, look_inside: self.over)):
            patch = mock.patch.object(winutil, name, side_effect=stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        self.supervisor = supervise.Supervisor(
            types.SimpleNamespace(pid=1, poll=lambda: None), folder, self.PASSES, "shvi", "", None,
            supervise.Timing(), self.lines.append, frame_file_bytes=lambda: self.size[0])
        self.now = self.supervisor.started

    def ask(self, hwnd):
        self.asked.append(hwnd)
        return True, self.front

    def look(self, seconds):
        self.now += seconds
        self.supervisor._look_for_window(self.now)

    def fly(self, grow=0):
        """The events of one pass, from its start to its end."""
        kinds = [(kind, names[0] if names else str(self.supervisor.passes[self.supervisor.pass_index]["pass"]))
                 for kind, names in supervise.PASS_EVENTS]
        for step, (kind, name) in enumerate(kinds):
            if step == len(kinds) - 1:
                self.size[0] += grow
            self.assertIsNone(self.supervisor._on_event(kind, name, winutil.qpc(), self.now))

    def enter_the_world(self):
        self.assertIsNone(self.supervisor._on_event("anchor", "player", winutil.qpc(), self.now))

    def test_a_window_that_comes_later_is_not_recorded(self):
        self.look(1)
        self.look(0.2)                      # not every look asks
        self.assertEqual(self.asked, [77])
        self.look(1)
        self.assertEqual(self.asked, [77, 77])
        self.front = True
        self.look(1)
        self.look(5)
        self.assertEqual(self.asked, [77, 77])
        self.assertTrue([line for line in self.lines if "came to the front" in line], self.lines)
        self.enter_the_world()
        self.fly()
        self.assertEqual(self.supervisor.outcome.flags, [])

    def test_a_window_that_never_comes_is_recorded_once_and_left_alone_in_flight(self):
        self.look(1)
        self.enter_the_world()
        self.fly()
        self.assertEqual(self.supervisor.outcome.flags, ["not_foreground", "lost_foreground"])
        asked = len(self.asked)
        self.look(30)
        self.assertEqual(len(self.asked), asked)

    def test_a_window_over_the_game_is_named_in_the_log_and_flagged_once(self):
        self.front = True
        self.look(1)
        self.enter_the_world()
        self.fly()
        self.assertEqual(self.supervisor.outcome.flags, [])
        self.over = ["other.exe", "third.exe"]
        self.fly()
        self.assertEqual(self.supervisor.outcome.flags, ["window_over_game"])
        self.assertEqual(len([line for line in self.lines if line.endswith("over the game: other.exe, third.exe")]), 2)

    def test_a_look_that_fails_does_not_end_the_flight(self):
        self.front = True
        self.look(1)
        self.enter_the_world()
        with mock.patch.object(winutil, "covering", side_effect=OSError("gone")):
            self.fly()
        self.assertEqual(self.supervisor.outcome.flags, [])
        self.assertEqual(len([line for line in self.lines if "OSError: gone" in line]), 2)

    def test_a_run_that_ends_before_its_first_flight_says_it_too(self):
        self.look(1)
        self.supervisor._end("startup_timeout", "")
        self.supervisor._end("startup_timeout", "")
        self.assertEqual(self.supervisor.outcome.flags, ["not_foreground"])

    def test_the_start_of_every_flight_is_passed_on_and_cannot_end_it(self):
        told = []

        def on_flight(entry, ticks, hwnd):
            told.append((entry["pass"], ticks > 0, hwnd))
            raise OSError("no camera")
        self.front, self.supervisor.on_flight = True, on_flight
        self.look(1)
        self.enter_the_world()
        self.fly()
        self.fly()
        self.assertEqual(told, [(1, True, 77), (2, True, 77)])
        self.assertEqual(len([line for line in self.lines if "OSError: no camera" in line]), 2)

    def record(self, *sizes):
        """The looks before the first flight, with the size of the frame file at each. Returns what was tried."""
        tried = []
        self.supervisor.recording_help = [("put above", lambda hwnd: tried.append("above")),
                                          ("shown again", lambda hwnd: tried.append("again"))]
        patch = mock.patch.object(winutil, "window_state", side_effect=lambda hwnd: "state of %s" % hwnd)
        patch.start()
        self.addCleanup(patch.stop)
        self.front = True
        self.look(1)
        self.enter_the_world()
        for self.size[0] in sizes:
            self.now += 4
            self.assertIsNone(self.supervisor._watch_recording(self.now))
        return tried

    def test_a_recording_that_works_is_left_alone(self):
        self.assertEqual(self.record(500, 900, 1300), [])
        self.fly(grow=5000)
        self.assertEqual(self.supervisor.outcome.flags, [])
        self.assertFalse([line for line in self.lines if "WARNING" in line])
        self.assertEqual(self.lines.count("the runner's window: state of 77"), 1, "said once, at the first flight")

    def test_a_window_whose_frames_do_not_arrive_is_put_right_before_the_first_flight(self):
        self.assertEqual(self.record(0, 700, 900), ["above"])
        self.assertEqual(self.supervisor.outcome.flags, ["window_put_right"])
        self.assertIn("state of 77", "\n".join(self.lines))
        self.assertEqual(self.lines[-1], "frames are recorded since the runner's window was put above")

    def test_every_way_is_tried_once(self):
        self.assertEqual(self.record(0, 0, 0, 0), ["above", "again"])
        self.assertEqual(self.supervisor.outcome.flags, [])

    def begin_flight(self):
        for kind, name in (("pass", "1"), ("setup", "teleport"), ("phase", "warmup"), ("phase", "flight")):
            self.assertIsNone(self.supervisor._on_event(kind, name, winutil.qpc(), self.now))

    def test_a_flight_without_frames_ends_the_run_early(self):
        self.record(0, 0, 0)
        self.begin_flight()
        self.now += 19
        self.assertIsNone(self.supervisor._watch_recording(self.now))
        self.now += 2
        outcome = self.supervisor._watch_recording(self.now)
        self.assertEqual((outcome.code, outcome.aborted), ("nothing_recorded", False))
        self.assertIn("pass 1 zone 1 island-road: not one frame was recorded", outcome.detail)

    def test_a_flight_with_frames_or_an_unreadable_size_goes_on(self):
        self.record(500)
        for size in (900, None):
            self.supervisor.step = 0
            self.begin_flight()
            self.size[0] = size
            self.now += 25
            self.assertIsNone(self.supervisor._watch_recording(self.now))
            self.size[0] = 1000

    def test_the_log_says_how_much_the_frame_file_grew(self):
        self.front = True
        self.look(1)
        self.enter_the_world()
        self.fly()
        self.fly(grow=5000)
        self.assertEqual([line.split(": ")[-1] for line in self.lines if "frame file" in line],
                         ["the frame file grew by 0 bytes", "the frame file grew by 5000 bytes"])


if __name__ == "__main__":
    unittest.main()
