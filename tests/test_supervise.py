# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import subprocess
import types
import unittest
from unittest import mock

import checks_support as cs
import core_support
from rbench import inputs, lock, providers, report, route, runone, supervise, virage, winutil

NEEDS_WINDOWS = "starts the practice runner, which needs Windows"
# The start-up texts of VIrage's flight file that the constructed lines below are made of.
RULES = virage.START_RULES[cs.FLIGHT_FILE_VERSION]
SHVI_READY = ("title mapped at 00007FFEB1830000 with imports bound, after 412 ms\n"
              "ready: 1 plugin(s); scripts start after 30 offline ticks\n")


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
        # The practice runner says early in its log that its shaders are made: the 20 minutes count from there.
        self.assertRegex(result["record"]["failure"]["detail"], r"^rbench waited 2\d minutes\. Run again and look ")
        self.assertIn("the game is not in the world; the hook's log ends: ", result["output"])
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

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_what_the_runner_starts_itself_does_not_end_the_flight(self):
        # A runner that starts itself again, by a program in between that has ended: nothing but the run's job object
        # says then whose the new one is.
        jobs, started, make_job = [], [], winutil.kill_on_close_job
        starts_another = ("import subprocess, sys; sys.stdin.readline() and print(subprocess.Popen([sys.argv[1], '-n', "
                          "'40', '127.0.0.1'], stdout=subprocess.DEVNULL).pid)")

        def anchored(work):
            run_dir = core_support.latest_run_dir(work)
            return run_dir and core_support.file_contains(os.path.join(run_dir, "harness.log"), "anchored")

        def start_another(work):
            command = [sys.executable, "-I", "-c", starts_another, core_support.foreign_exe(work)]
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  creationflags=winutil.CREATE_NO_WINDOW) as between:
                if core_support.wait_for(lambda: anchored(work), 60) and winutil.assign_to_job(
                        jobs[-1], between._handle):
                    between.stdin.write("now\n")
                    between.stdin.flush()
                    started.append(int(between.stdout.readline()))

        with mock.patch.object(winutil, "kill_on_close_job", side_effect=lambda: jobs.append(make_job()) or jobs[-1]):
            result = self.run_fake(zones="4,5", during=start_another)
        self.assertEqual((len(started), result["record"]["status"], result["code"]), (1, "complete", 0),
                         result["output"])
        self.assertTrue(winutil.wait_pid(started[0], 10), "it ends with the run")

    # ---- a run that VIrage's flight file starts as a new game (provider virage): the practice runner plays the
    # proxy and the file, nothing is pressed, and the first phase ends when the file says the game is changed

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_complete_as_a_new_game(self):
        from rbench import events
        emitter = events.Emitter()
        result = self.run_fake(zones="4,5", provider="virage", emit=emitter)
        record, run_dir, output = result["record"], result["run_dir"], result["output"]
        self.assertEqual(result["code"], 0, output)
        self.assertEqual((record["status"], record["failure"], record["provider"], record["input"]),
                         ("complete", None, "virage", "none"))
        self.assertEqual(record["runner"]["exit_code"], 0)
        timeline = record["timeline_qpc"]
        for key, value in timeline.items():
            self.assertGreater(value, 0, key)
        # hook_ready is the moment the harness read the file's word, which the runner wrote earlier: it has no
        # fixed place among the runner's own stamps.
        self.assertTrue(timeline["capture_started"] <= timeline["runner_started"] <= timeline["first_event"]
                        <= timeline["finished"] <= timeline["runner_exited"], timeline)
        self.assertLessEqual(timeline["runner_started"], timeline["hook_ready"])
        self.assertEqual(record["finished_passes"], [1, 2])
        self.assertEqual(result["calls"], [("analyse", "complete"), ("checks", "complete"), ("report", "complete")])
        # Nothing was pressed and nothing could be: no key file, no input script, no counts.
        self.assertEqual(record["input_presses"], {"accepts": None, "nudges": None})
        for name in ("keys.txt", "input-script.txt", "shvi"):
            self.assertFalse(os.path.exists(os.path.join(run_dir, name)), name)
        for name in ("runner.log", "scenario.jsonl", "proxy.log", RULES["loaded_file"], "p1-flight-camera.csv",
                     "p2-flight-camera.csv", "harness.log"):
            self.assertTrue(os.path.isfile(os.path.join(run_dir, name)), name)
        # What the practice runner wrote in the proxy's and the file's place is what the watch looked for.
        with open(os.path.join(run_dir, "runner.log"), "r", encoding="utf-8", errors="replace") as handle:
            found = virage.classify(handle.read().splitlines(), record["hook_pack"]["flight_file"]["version"])
        self.assertEqual((found["state"], found["missing"], found["in_order"], found["refusal"]),
                         ("changed", [], True, None), found)
        self.assertGreaterEqual(found["waiting"], 1)
        with open(os.path.join(run_dir, "proxy.log"), "r", encoding="utf-8") as handle:
            proxy = handle.read()
        self.assertIn("hook: loading %s\n" % record["env"]["RBENCH_HOOK_DLL"], proxy)
        self.assertIn("hook: loaded at ", proxy)
        with open(os.path.join(run_dir, RULES["loaded_file"]), "r", encoding="utf-8") as handle:
            self.assertEqual(virage.loaded_by(handle.read(), cs.FLIGHT_FILE_VERSION), "thread")
        # The harness log words the start for this provider: no hook, and no word about accepts.
        self.assertIn("the flight file changed the game\n", output)
        self.assertIn("plugin anchored: the game is in the world\n", output)
        self.assertNotIn("hook ready", output)
        self.assertNotIn("accept(s) sent", output)
        self.assertIn("close message posted", output)
        told = emitter.replay(0)
        reached = [event["data"] for event in told if event["type"] == "world_reached"]
        self.assertEqual([item["accepts"] for item in reached], [None])
        self.assertEqual([event["data"]["accepts"] for event in told if event["type"] == "loading"
                          and event["data"]["accepts"] is not None], [])
        self.assertEqual(len([event for event in told if event["type"] == "pass"
                              and event["data"]["phase"] == "finished"]), 2)

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_new_game_the_file_is_never_loaded(self):
        # In this mode hook_timeout means that the runner never loads the proxy: nothing is written at all.
        result = self.run_fake(fail="hook_timeout", speed=60, provider="virage")
        self.assert_failure(result, "failed", "flight_file_not_loaded", 1)
        detail = result["record"]["failure"]["detail"]
        self.assertTrue(detail.startswith("The runner did not load rbench's controller proxy within 180 s of its "
                                          "start, so VIrage's flight file was never loaded."), detail)
        self.assertFalse(os.path.exists(os.path.join(result["run_dir"], "proxy.log")))
        self.assertEqual(result["record"]["timeline_qpc"]["hook_ready"], 0)
        self.assertEqual(result["record"]["runner"]["exit_code"], 0)      # closed by its window

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_new_game_windows_does_not_load_the_file(self):
        # In this mode hook_inert means that the proxy says so in its log: the run ends at once.
        result = self.run_fake(fail="hook_inert", provider="virage")
        self.assert_failure(result, "failed", "flight_file_not_loaded", 1)
        detail = result["record"]["failure"]["detail"]
        self.assertTrue(detail.startswith("rbench's controller proxy could not load VIrage's flight file into the "
                                          "runner (its log says: hook: not loaded, LoadLibraryExW error 126)."), detail)
        self.assertFalse(os.path.exists(os.path.join(result["run_dir"], RULES["loaded_file"])))

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_new_game_startup_timeout(self):
        # The game is changed and never reaches the world.
        result = self.run_fake(fail="startup_timeout", speed=60, provider="virage")
        self.assert_failure(result, "failed", "startup_timeout", 1)
        self.assertRegex(result["record"]["failure"]["detail"], r"^rbench waited 2\d minutes\. Run again and look ")
        self.assertIn("the game is not in the world; the flight file's last lines: %s " % RULES["marker"],
                      result["output"])
        self.assertGreater(result["record"]["timeline_qpc"]["hook_ready"], 0)
        self.assertEqual(result["record"]["timeline_qpc"]["first_event"], 0)
        self.assertIn("waiting for the game to reach the world", result["output"])
        self.assertNotIn("accept(s) sent", result["output"])

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_new_game_scenario_error_after_a_good_pass(self):
        result = self.run_fake(fail="scenario_error", zones="4,5", provider="virage")
        self.assert_failure(result, "incomplete", "scenario_error", 3)
        self.assertEqual(result["record"]["failure"]["detail"],
                         "camera_not_on_route in pass 2 zone 5 house: " + RULES["errors"]["camera_not_on_route"])
        self.assertEqual(result["record"]["finished_passes"], [1])
        self.assertIn("pass 1 zone 4 port-road: flight finished", result["output"])

    # ---- the feed of the Advanced page's live view (advlive.py): a run opens one and hands it what its own
    # threads have in hand anyway; what the feed says of itself becomes run.json "live"

    class Feed:
        """Stands in for advlive.Feed and keeps what it is handed."""

        def __init__(self):
            self.lines, self.events, self.flights, self.looks, self.ended = [], [], [], [], 0

        def line(self, text):
            self.lines.append(text)

        def event(self, type, data):
            self.events.append((type, dict(data)))

        def flight(self, entry, ticks):
            self.flights.append((entry["pass"], ticks))

        def memory(self, look):
            self.looks.append(dict(look))

        def end(self):
            self.ended += 1

        def account(self):
            return {"asked": 3, "lines": len(self.lines), "read": 0, "points": 0, "parse_ms": 0.0, "lag_ms": None,
                    "frames": None}

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_a_run_hands_itself_to_the_live_feed(self):
        from rbench import advlive, memory
        feed, opened = self.Feed(), []

        def open_feed(run_id, job_id=None, record=None, **options):
            opened.append((run_id, job_id, record.get("id"), dict(options)))
            return feed
        with mock.patch.object(advlive, "open", side_effect=open_feed), \
                mock.patch.object(advlive, "words", side_effect=lambda account: "asked %d time(s)" % account["asked"]):
            result = self.run_fake(zones="4", warm=True)
        record = result["record"]
        self.assertEqual((result["code"], record["status"]), (0, "complete"), result["output"])
        self.assertEqual(len(opened), 1)
        run_id, job_id, record_id, options = opened[0]
        self.assertEqual((run_id, job_id, record_id), (record["id"], None, record["id"]))
        self.assertEqual(sorted(options), ["capture", "now", "pid", "practice", "speed"])
        self.assertEqual((options["practice"], options["speed"], options["pid"]),
                         (True, 40.0, record["runner"]["process_id"]))
        self.assertGreater(options["now"](), 0)
        # Every line of the runner's log, as text without colour codes; the practice runner prints its fps lines.
        self.assertTrue([line for line in feed.lines if " fps, " in line and "being made" in line], feed.lines[:5])
        self.assertFalse([line for line in feed.lines if not isinstance(line, str) or "\x1b" in line])
        # The typed events, each pass's phases in their order, and each flight's own start mark.
        phases = {}
        for type, data in feed.events:
            if type == "pass":
                phases.setdefault(data["pass"], []).append(data["phase"])
        self.assertEqual(sorted(phases), [1, 2])
        for number, seen in phases.items():
            self.assertEqual([phase for phase in seen if phase in ("flight", "finished")], ["flight", "finished"],
                             (number, seen))
        self.assertEqual([number for number, _ticks in feed.flights], [1, 2])
        first, second = (ticks for _number, ticks in feed.flights)
        self.assertTrue(0 < first < second, feed.flights)
        # The memory looks of the measured lap: each handed on, and the same looks in the run's file.
        self.assertGreater(len(feed.looks), 0)
        for look in feed.looks:
            self.assertGreater(look["qpc"], second, "a look of the measured flight is taken after its start mark")
            self.assertEqual(look["card_mb"], 12288.0)
        kept = memory.read_looks(result["run_dir"])
        self.assertEqual([row[0] for row in kept["rows"]], [look["qpc"] for look in feed.looks])
        self.assertEqual(len(kept["rows"]), record["memory"]["samples"])
        # The end is told once, and what the feed says of itself is the run's block and one harness line.
        self.assertEqual(feed.ended, 1)
        self.assertEqual(record["live"], feed.account())
        self.assertIn("live view: asked 3 time(s)", result["output"])

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_a_feed_that_cannot_say_what_it_cost_fails_no_run(self):
        from rbench import advlive

        class Silent(self.Feed):
            def account(self):
                raise RuntimeError("no account")
        with mock.patch.object(advlive, "open", side_effect=lambda *args, **options: Silent()):
            result = self.run_fake(zones="4")
        self.assertEqual((result["code"], result["record"]["status"]), (0, "complete"), result["output"])
        self.assertNotIn("live", result["record"])
        self.assertNotIn("live view:", result["output"])
        self.assertIn("flight complete: 1 of 1 passes", result["output"])

    @unittest.skipUnless(os.name == "nt", NEEDS_WINDOWS)
    def test_the_feed_of_this_build_costs_a_run_one_block_and_one_line(self):
        # The feed as it is in this build, whatever it does: the run's record gains the block "live" with the
        # seven keys of an account, harness.log one line, and the run folder the looks of the measured lap.
        from rbench import advlive, memory
        result = self.run_fake(zones="4", warm=True)
        record = result["record"]
        self.assertEqual((result["code"], record["status"]), (0, "complete"), result["output"])
        self.assertEqual(sorted(record["live"]), sorted(advlive.EMPTY_ACCOUNT))
        self.assertEqual(result["output"].count("] live view: "), 1)
        self.assertEqual(len(memory.read_looks(result["run_dir"])["rows"]), record["memory"]["samples"])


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
        # Floors: starting Python and closing a window do not get faster. (The wait for a silent runner has its
        # floor only until the runner's first line: StallTest.)
        faster = supervise.Timing.for_runner(600, speed=100)
        self.assertEqual((faster.close_wait_s, faster.hook_timeout_s, faster.stall_s), (3.0, 3.0, 0.6))
        self.assertEqual(supervise.FIRST_LINE_FLOOR_S, 5.0)
        # From the runner's line that the game is mapped to the flight file's word that it changed the game.
        self.assertEqual((real.changed_timeout_s, fast.changed_timeout_s, faster.changed_timeout_s), (120.0, 6.0, 2.0))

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


class OtherRunnersTest(unittest.TestCase):
    def test_a_runner_that_appears_ends_the_flight_and_the_runs_own_do_not(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        listed, asked = [], []

        def scan(*running, own=()):
            """The end of a supervision whose looks find these, all named rowan.exe; own: what is_foreign denies."""
            listed[:] = [{"pid": pid, "ppid": 1, "name": "Rowan.exe"} for pid in running]
            made = supervise.Supervisor(
                types.SimpleNamespace(pid=7, poll=lambda: None), folder, FrontTest.PASSES, "shvi", "", None,
                supervise.Timing(), lambda text: None, foreign_names=("rowan.exe",),
                is_foreign=None if own is None else lambda pid: asked.append(pid) or pid not in own)
            return [made._scan_processes(made.started + seconds) for seconds in (1.1, 1.2, 2.3)][-1]

        with mock.patch.object(winutil, "list_processes", side_effect=lambda: list(listed)):
            self.assertIsNone(scan(7, 8, own=(8,)))
            self.assertEqual(asked, [8, 8], "once in each look, and never about the runner itself")
            ended = scan(7, 8, 9, own=(8,))
            self.assertEqual((ended.code, ended.aborted, ended.detail),
                             ("foreign_process", True, "Rowan.exe (process 9) appeared: someone started a game"))
            self.assertIsNone(scan(7, own=None))
            self.assertEqual(scan(7, 8, own=None).code, "foreign_process")


class FrontTest(unittest.TestCase):
    """The runner's window must be in front for the flights: it is asked again while the game loads, and only a
    window that is still not there when the first flight starts is recorded."""

    PASSES = [{"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": False},
              {"pass": 2, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}]

    def setUp(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        self.front, self.asked, self.lines, self.size, self.over = False, [], [], [0], []
        self.instead = ("Other.exe", True)
        for name, stand_in in (("find_main_window", lambda pid: 77), ("is_foreground", lambda hwnd: self.front),
                               ("who_is_in_front", lambda hwnd: self.instead),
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

    def test_a_window_that_lost_the_front_again_is_asked_for_before_the_first_flight(self):
        # Live: the game came to the front, lost it while it loaded, and was not asked for again. Both laps were
        # flown without the front, and nothing said what had it.
        self.front = True
        self.look(1)
        self.front = False
        self.look(100)
        self.assertEqual(len(self.asked), 1, "not while the game loads: the user may be at work elsewhere")
        self.enter_the_world()
        self.look(0)
        self.look(1)
        self.assertEqual(len(self.asked), 3)
        self.front = True
        self.look(1)
        self.look(1)
        self.assertEqual(len(self.asked), 3)
        self.fly()
        self.assertEqual((self.supervisor.outcome.flags, self.supervisor.outcome.in_front_instead), ([], []))
        self.assertIn("lost the front since it came there: asking again until the first flight starts; in front: "
                      "Other.exe", "\n".join(self.lines))
        self.front = False                  # in the flights it is left alone, as before
        self.fly()
        self.look(30)
        self.assertEqual((len(self.asked), self.supervisor.outcome.flags), (3, ["lost_foreground"]))

    def test_what_is_in_front_instead_is_named_in_the_log_alone(self):
        self.front = True
        self.look(1)
        self.enter_the_world()
        self.front = False
        self.fly()
        self.instead = ("no window", False)
        self.fly_again()
        self.fly_again()
        self.assertEqual(self.supervisor.outcome.in_front_instead,
                         ["another program (harness.log names it)", "no window"])
        warned = [line for line in self.lines if "is not the foreground window; in front: " in line]
        self.assertEqual([line.rpartition("; in front: ")[2] for line in warned],
                         ["Other.exe"] * 2 + ["no window"] * 4)
        self.assertTrue([line for line in self.lines if line.startswith("the runner's window: ")
                         and line.endswith("; in front: Other.exe")], self.lines)
        # A look that fails is no reason to end the flight.
        with mock.patch.object(winutil, "who_is_in_front", side_effect=OSError("gone")):
            self.fly_again()
        self.assertTrue(self.lines[-1].endswith("; in front: not known (OSError)"), self.lines[-1])

    def fly_again(self):
        """The last pass once more."""
        self.supervisor.phase, self.supervisor.pass_index = "passes", len(self.PASSES) - 1
        self.fly()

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


class LinesTest(unittest.TestCase):
    """Every line of the runner's log is handed to on_line as the supervisor reads it: once, whole and without
    colour codes. The Advanced page's live view listens there, and it must never be able to end a flight."""

    FPS = ("%s  INFO alder_gpu::host: 30.0 fps, 33.3 ms/frame (13.3 ms preparing: copies 0.1 ms 0.9 MB; 0.1 ms on "
           "the GPU; 0.1 ms copying back 0.0 MB), 3600 draws/frame; dropped per frame: 0 without a host pipeline "
           "(%d being made), 0 indirect executions")

    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        self.said = []

    def supervisor(self, on_line):
        made = supervise.Supervisor(types.SimpleNamespace(pid=1, poll=lambda: None), self.folder, FrontTest.PASSES,
                                    "shvi", "", None, supervise.Timing(), self.said.append, on_line=on_line)
        self.now = made.started
        return made

    def fps(self, plus, being_made):
        return self.FPS % (cs.stamp(cs.FLIGHTS[1][0], plus), being_made)

    def write(self, text):
        with open(os.path.join(self.folder, "runner.log"), "ab") as handle:
            handle.write(text.encode("utf-8"))

    def follow(self, supervisor):
        self.now += 0.05
        return supervisor._follow_runner_log(self.now)

    def test_every_line_once_and_whole(self):
        heard = []
        supervisor = self.supervisor(heard.append)
        self.assertIsNone(self.follow(supervisor), "no log yet")
        first, second = self.fps(5, 14), "console        Xbox Series X"
        self.write(first + "\r\n" + second + "\n")
        self.assertIsNone(self.follow(supervisor))
        self.assertEqual(heard, [first, second])
        self.assertIsNone(self.follow(supervisor))
        self.assertEqual(heard, [first, second], "nothing new: nothing is handed on twice")
        # A line that arrives in two pieces waits for its end.
        third = self.fps(10, 9)
        self.write(third[:40])
        self.follow(supervisor)
        self.assertEqual(len(heard), 2)
        self.write(third[40:] + "\n")
        self.follow(supervisor)
        self.assertEqual(heard[2:], [third])
        self.assertEqual(supervisor.being_made, 9)
        # Colour codes are taken out before a line is handed on; three lines in one read come in their order.
        fourth, fifth = self.fps(15, 4), self.fps(20, 0)
        self.write("\x1b[2m" + fourth[:27] + "\x1b[0m" + fourth[27:] + "\n\n" + "\x1b[32m" + fifth + "\x1b[0m\n")
        self.follow(supervisor)
        self.assertEqual(heard[3:], [fourth, "", fifth])
        self.assertEqual(supervisor.being_made, 0)

    def test_a_listener_that_raises_is_dropped(self):
        calls = []

        def broken(line):
            calls.append(line)
            raise RuntimeError("the live view is gone")
        supervisor = self.supervisor(broken)
        self.write(self.fps(5, 14) + "\n" + self.fps(10, 9) + "\n")
        self.assertIsNone(self.follow(supervisor))
        self.assertEqual(calls, [self.fps(5, 14)], "it is not asked again")
        self.assertIsNone(supervisor.on_line)
        self.assertEqual(supervisor.being_made, 9, "the supervisor read on in the same round")
        self.write("%s  INFO alder_gpu::host: swap chain: presenting to a window width=3840 height=2160\n"
                   % cs.stamp(cs.FLIGHTS[1][0], 11))
        self.assertIsNone(self.follow(supervisor))
        self.assertEqual(len(calls), 1)
        self.assertIn("runner: swap chain up", self.said)
        self.assertEqual(self.supervisor(None).on_line, None, "without a listener nothing is called")


class StallTest(unittest.TestCase):
    """How long a runner may write nothing. A practice runner's waits are divided by its speed, but its first line
    is the start of a process, which no practice speed makes faster: until then the wait has a floor. On a clock
    the test sets, to just before and just after each limit."""

    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)

    def silent_for(self, timing, seconds, spoke_at=None):
        """The outcome of the stall check `seconds` after a supervisor began (None: the run goes on). spoke_at:
        the runner wrote its first line so long after the start."""
        folder = os.path.join(self.folder, "run-%d" % len(os.listdir(self.folder)))
        os.makedirs(folder)
        made = supervise.Supervisor(types.SimpleNamespace(pid=1, poll=lambda: None), folder, FrontTest.PASSES,
                                    "shvi", "", None, timing, lambda _text: None)
        if spoke_at is not None:
            with open(os.path.join(folder, "runner.log"), "ab") as handle:
                handle.write(b"the runner's first line\n")
            made._follow_runner_log(made.started + spoke_at)
        found = made._check_stall(made.started + seconds)
        return None if found is None else (found.code, found.detail.partition(". ")[0])

    def stalls(self, phase, title=None):
        """(the failure's detail, the log's lines) of a runner that falls silent. title: of a box it has open, or an
        error of the look for one."""
        said = []
        made = supervise.Supervisor(types.SimpleNamespace(pid=7, poll=lambda: None), self.folder, FrontTest.PASSES,
                                    "shvi", "", None, supervise.Timing.for_runner(600), said.append)
        made.phase = phase
        with mock.patch.object(winutil, "open_box", side_effect=[title]) as look:
            detail = made._check_stall(made.started + 60.1).detail
        look.assert_called_once_with(7)
        return detail, said

    def test_a_silent_start_names_the_box_that_may_wait_for_an_answer_and_the_way_to_answer_it(self):
        silent, way = "no new line in runner.log for 60 s", (
            ". On the Runners tab, open More on this runner's card, press \"Play once\", answer the box there and quit "
            "the game. Then fly again")
        maybe = ". At a runner's first start this is most often a box of its own that waits for an answer"
        seen = ", and the runner has a box of its own open (its title is in the run's log)"
        for phase in ("hook", "world"):
            for title in (None, OSError("no look")):
                self.assertEqual(self.stalls(phase, title), (silent + maybe + way, []))
            self.assertEqual(self.stalls(phase, "Shader heap"), (
                silent + seen + way, ["the runner has a box of its own open: \"Shader heap\""]))
        # In a flight the runner had no such question left: only a box that is seen is named.
        self.assertEqual(self.stalls("passes"), (silent, []))
        self.assertEqual(self.stalls("passes", ""), (silent + seen, ["the runner has a box of its own open: \"\""]))

    def test_a_practice_runner_has_five_seconds_for_its_first_line(self):
        stalled = ("runner_stalled", "no new line in runner.log for 5 s")
        for speed, scaled in ((20, 3.0), (40, 1.5), (60, 1.0), (100, 0.6)):
            with self.subTest(speed=speed):
                timing = supervise.Timing.for_runner(600, speed=speed)
                self.assertEqual(timing.stall_s, scaled)
                self.assertIsNone(self.silent_for(timing, scaled + 0.1), "the scaled wait alone would end it here")
                self.assertIsNone(self.silent_for(timing, 4.9))
                self.assertEqual(self.silent_for(timing, 5.1), stalled)

    def test_after_its_first_line_the_scaled_wait_stands(self):
        timing = supervise.Timing.for_runner(600, speed=40)
        self.assertIsNone(self.silent_for(timing, 2.0 + 1.4, spoke_at=2.0))
        self.assertEqual(self.silent_for(timing, 2.0 + 1.6, spoke_at=2.0),
                         ("runner_stalled", "no new line in runner.log for 60 s"))

    def test_a_real_run_and_a_slow_practice_run_are_not_touched(self):
        minute = ("runner_stalled", "no new line in runner.log for 60 s")
        real = supervise.Timing.for_runner(600)
        self.assertEqual((real.stall_s, real.speed), (60.0, 1.0))
        self.assertIsNone(self.silent_for(real, 59.9))
        self.assertEqual(self.silent_for(real, 60.1), minute)
        self.assertEqual(self.silent_for(real, 30.0 + 60.1, spoke_at=30.0), minute)
        # A practice run slow enough that its scaled wait is above the floor keeps that wait from the start.
        slow = supervise.Timing.for_runner(600, speed=4)
        self.assertIsNone(self.silent_for(slow, 14.9))
        self.assertEqual(self.silent_for(slow, 15.1), minute)
        # An unscaled Timing with a short wait of its own (a test's) is a real run's: no floor.
        short = supervise.Timing(stall_s=2.0)
        self.assertEqual(self.silent_for(short, 2.1), ("runner_stalled", "no new line in runner.log for 2 s"))


class Counting:
    """An input device that notes what it is asked to press, and counts as the key file's device does."""

    def __init__(self, pressed):
        self.pressed, self.accepts, self.nudges = pressed, 0, 0

    def accept(self):
        self.pressed.append("accept")
        self.accepts += 1

    def nudge(self):
        self.pressed.append("nudge")
        self.nudges += 1


class StartTest(unittest.TestCase):
    """The first phase of a run, walked through with a made-up clock: a stand-in process, constructed files in the
    run folder, and the steps of the supervisor's loop called in the loop's own order. A run that VIrage's flight
    file starts as a new game is watched by other signs and in other words than a flight from a save, whose
    words and presses stay what they were."""

    PASSES = [{"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}]
    STEPS = dict(RULES["steps"])
    MAPPED = "mapped at      0x7ffeb1830000 (preferred 0x140000000)"
    CHANGED = "the flight file changed the game"
    CAUSES = (" Likely causes: this runner loads its controller library too late for the file, or the game is "
              "another version than the file knows. Leave --provider out to fly this runner from the benchmark save.")
    NOT_CHANGED = ("The flight file was loaded and the runner had the game in memory, but 120 s later the file had "
                   "not reported that the game was changed." + CAUSES)
    WAITED = ("rbench waited %d minutes. Run again and look at the game's window: it shows where the start stops")
    NOT_CHANGED_AT_ALL = ("The flight file was loaded, but 1200 s after the runner's start it had not reported that "
                          "the game was changed." + CAUSES)

    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        self.lines, self.events, self.pressed, self.exit_code = [], [], [], None

    def supervisor(self, provider="virage", speed=1.0):
        hook_log = os.path.join(self.folder, "proxy.log" if provider == "virage" else "hook.log")
        flight_file = {"version": cs.FLIGHT_FILE_VERSION} if provider == "virage" else None
        return supervise.Supervisor(
            types.SimpleNamespace(pid=1, poll=lambda: self.exit_code), self.folder, self.PASSES, provider, hook_log,
            Counting(self.pressed), supervise.Timing.for_runner(1200, speed), self.lines.append, bring_to_front=False,
            emit=lambda kind, **data: self.events.append((kind, data)), flight_file=flight_file)

    def at(self, supervisor, seconds):
        """One round of the supervisor's loop, `seconds` after the start: the runner's log, the events, the phase."""
        now = supervisor.started + seconds
        return (supervisor._follow_runner_log(now) or supervisor._follow_events(now)
                or supervisor._step_phase(now))

    def append(self, name, data):
        with open(os.path.join(self.folder, name), "ab") as handle:
            handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))

    def runner_says(self, *lines):
        self.append("runner.log", "".join(line + "\n" for line in lines))

    def file_says(self, *pieces):
        self.runner_says(*["%s %s (constructed rest)" % (RULES["marker"], piece) for piece in pieces])

    def event(self, kind, name):
        self.append("scenario.jsonl", json.dumps({"event": kind, "name": name, "qpc_ticks": 1000 + len(self.events)})
                    + "\n")

    def forget(self, *names):
        """Take files of an earlier walk out of the run folder."""
        for name in names:
            if os.path.exists(os.path.join(self.folder, name)):
                os.remove(os.path.join(self.folder, name))

    def loaded(self):
        """The proxy's word that Windows loaded the flight file, and the file's own mark."""
        self.append("proxy.log", "\n".join(cs.proxy_lines("D:\\data\\runs\\r1\\virage\\virage.dll")) + "\n")
        self.append(RULES["loaded_file"], RULES["loaded_text"])

    def fly(self, supervisor, start):
        """The events of the one pass and the end of the session; returns the outcome."""
        for step, (kind, names) in enumerate(supervise.PASS_EVENTS):
            self.event(kind, names[0] if names else "1")
            self.assertIsNone(self.at(supervisor, start + step), kind)
        self.event("finish", "session")
        return self.at(supervisor, start + 10)

    def test_a_new_game_is_watched_by_the_files_own_signs_and_nothing_is_pressed(self):
        supervisor = self.supervisor()
        self.assertIsNone(self.at(supervisor, 0.5))
        self.assertEqual((supervisor.phase, self.lines), ("hook", []))
        self.loaded()
        self.runner_says(self.MAPPED)
        self.file_says(self.STEPS["patching"], self.STEPS["boot"])
        self.assertIsNone(self.at(supervisor, 1.0))
        self.assertEqual(supervisor.phase, "hook")
        self.assertEqual(self.lines, [
            "runner: title image mapped",
            "flight file: %s %s (constructed rest)" % (RULES["marker"], self.STEPS["patching"]),
            "flight file: %s %s (constructed rest)" % (RULES["marker"], self.STEPS["boot"]),
            "VIrage's flight file is in the runner and has started by itself (proxy.log: hook: loaded at "
            "0x7FFEB1830000, no start call asked; %s: %s)" % (RULES["loaded_file"], RULES["loaded_text"])])
        self.assertEqual(supervisor.outcome.timeline["hook_ready"], 0)
        # The line that says the game is changed ends the phase, in this provider's words.
        self.file_says(self.STEPS["tick"])
        self.assertIsNone(self.at(supervisor, 2.0))
        self.assertEqual((supervisor.phase, self.lines[-1]), ("world", self.CHANGED))
        self.assertGreater(supervisor.outcome.timeline["hook_ready"], 0)
        # Past the first accept of a flight from a save, and past the first note: nothing is pressed or counted.
        for seconds in (15.5, 21.0, 31.0):
            self.assertIsNone(self.at(supervisor, seconds))
        self.assertEqual(self.lines[-1], "waiting for the game to reach the world: 31 s since the start, deadline "
                                         "1200 s")
        self.assertEqual(self.events[-1], ("loading", {"seconds": 31.0, "deadline_s": 1200, "accepts": None,
                                                       "pipelines": None}))
        self.event("anchor", "player")
        self.assertIsNone(self.at(supervisor, 50.0))
        self.assertEqual((supervisor.phase, self.lines[-1]), ("passes", "plugin anchored: the game is in the world"))
        self.assertEqual(self.events[-1], ("world_reached", {"seconds": 50.0, "accepts": None}))
        # Past the nudges of a flight from a save.
        for seconds in (76.0, 101.0, 130.0):
            self.assertIsNone(self.at(supervisor, seconds))
        self.assertIsNone(supervisor.next_nudge)
        outcome = self.fly(supervisor, 131.0)
        self.assertEqual((outcome.code, outcome.finished_passes), (None, [1]))
        self.assertEqual(self.pressed, [])
        self.assertEqual([line for line in self.lines if "accept" in line or "hook" in line.replace("hook:", "")], [])

    def test_a_flight_from_a_save_is_watched_pressed_and_worded_as_before(self):
        supervisor = self.supervisor("shvi")
        self.runner_says(self.MAPPED)
        # A line of the flight file means nothing to this watch.
        self.file_says(self.STEPS["tick"], RULES["refusals"][0][0])
        self.assertIsNone(self.at(supervisor, 1.0))
        self.assertEqual((supervisor.phase, self.lines), ("hook", ["runner: title image mapped"]))
        self.append("hook.log", SHVI_READY)
        self.assertIsNone(self.at(supervisor, 2.0))
        self.assertEqual((supervisor.phase, self.lines[-1]), ("world", "hook ready (shvi)"))
        for seconds in (15.5, 21.0, 31.0):
            self.assertIsNone(self.at(supervisor, seconds))
        self.assertEqual(self.pressed, ["accept", "accept", "accept"])
        self.assertEqual(self.lines[-1], "waiting for the game to reach the world: 31 s since the start, deadline "
                                         "1200 s, 3 accept(s) sent")
        self.assertEqual(self.events[-1], ("loading", {"seconds": 31.0, "deadline_s": 1200, "accepts": 3,
                                                       "pipelines": None}))
        self.event("anchor", "player")
        self.assertIsNone(self.at(supervisor, 50.0))
        self.assertEqual(self.lines[-1], "plugin anchored: the game is in the world (3 accept(s) sent)")
        self.assertEqual(self.events[-1], ("world_reached", {"seconds": 50.0, "accepts": 3}))
        for seconds in (76.0, 101.0, 130.0):
            self.assertIsNone(self.at(supervisor, seconds))
        self.assertEqual(self.pressed, ["accept"] * 3 + ["nudge"] * 3)
        outcome = self.fly(supervisor, 131.0)
        self.assertEqual((outcome.code, outcome.finished_passes), (None, [1]))

    def test_the_old_endings_of_the_first_phase_keep_their_codes_and_words(self):
        late = self.supervisor("shvi")
        self.assertIsNone(self.at(late, 179.9))
        outcome = self.at(late, 180.1)
        self.assertEqual((outcome.code, outcome.detail), (
            "hook_timeout", "the hook was not ready 180 s after the start; its log: empty or missing"))
        self.append("hook.log", "title D:\\Games\\g.exe (build 1); waiting for the runner to map it\n"
                                "title not found in memory after 600 s; staying inert\n")
        outcome = self.at(self.supervisor("shvi"), 1.0)
        self.assertEqual((outcome.code, outcome.detail), (
            "hook_inert", "title not found in memory after 600 s; staying inert"))
        self.forget("hook.log")
        self.append("hook.log", SHVI_READY)
        stuck = self.supervisor("shvi")
        self.assertIsNone(self.at(stuck, 1.0))
        self.assertIsNone(self.at(stuck, 1199.9))
        outcome = self.at(stuck, 1200.1)
        self.assertEqual((outcome.code, outcome.detail), ("startup_timeout", self.WAITED % 20))
        self.assertEqual(self.lines[-1], "the game is not in the world; the hook's log ends: "
                                         + " | ".join(SHVI_READY.splitlines()))
        # An error event and a runner that ends are told with the phase in the old words, and no sentence is added.
        self.event("error", "camera_not_on_route")
        outcome = self.at(self.supervisor("vise"), 1.0)
        self.assertEqual((outcome.code, outcome.detail),
                         ("scenario_error", "camera_not_on_route before the hook was up"))
        self.forget("scenario.jsonl")
        gone = self.supervisor("vise")
        self.exit_code = 3
        self.assertEqual(gone._check_process().detail, "the runner ended by itself with exit code 3 before the hook "
                                                       "was up")

    # What a first start on a laptop reported (seconds since the start, shaders still to be made).
    FIRST_START = ((180, 83244), (360, 82903), (541, 80297), (721, 20806), (901, 17172), (1081, 15020))

    def shaders(self, left):
        """The runner's report of its frame rate, with so many shaders still to be made."""
        self.runner_says(LinesTest.FPS % ("2026-12-15T06:15:00.000000Z", left))

    def making(self, reports, **how):
        """A flight from a save whose runner reported `reports` (FIRST_START's form) and is not in the world yet."""
        self.forget("hook.log", "runner.log")
        self.append("hook.log", SHVI_READY)
        supervisor = self.supervisor("shvi", **how)
        self.assertIsNone(self.at(supervisor, 1.0))
        for seconds, left in reports:
            self.shaders(left)
            self.assertIsNone(self.at(supervisor, seconds), (seconds, left))
        return supervisor

    def test_a_runner_that_gets_on_with_its_shaders_is_not_ended_at_the_start_limit(self):
        # Live: the run was ended at 1200 s with 15020 shaders left, and the next one flew.
        supervisor = self.making(self.FIRST_START)
        for seconds, left in ((1201, 9000), (1500, 4000)):
            self.shaders(left)
            self.assertIsNone(self.at(supervisor, seconds))
        # The Run tab and the harness log say what the start waits for, and the limit that holds now.
        self.assertEqual(self.events[-1], ("loading", {"seconds": 1500.0, "deadline_s": 2700, "accepts": 8,
                                                       "pipelines": 4000}))
        self.assertEqual(self.lines[-1], "waiting for the game to reach the world: 1500 s since the start, deadline "
                                         "2700 s, 8 accept(s) sent; the runner is still making its shaders, 4,000 left")
        # All made: the game itself still has to load, so its time counts from here.
        self.runner_says("2026-12-15T06:15:00.000000Z  INFO larp_gpu::pipeline::make: pipelines: every queued one is "
                         "made, the title gets its input made=102212 still_queued=0")
        self.assertIsNone(self.at(supervisor, 1600.0))
        self.assertEqual(self.events[-1][1]["pipelines"], 0)
        self.assertTrue(self.lines[-1].endswith(" accept(s) sent"), self.lines[-1])
        self.assertIsNone(self.at(supervisor, 2799.9))
        self.event("anchor", "player")
        self.assertIsNone(self.at(supervisor, 2799.95))
        self.assertEqual(supervisor.phase, "passes")

    def test_a_start_that_gets_no_further_ends_after_the_limit_and_says_so(self):
        # The last sign of progress is the report at 1081 s; the same number again is none, nor is a higher one.
        supervisor = self.making(self.FIRST_START + ((1500, 15020), (1900, 15021)))
        self.assertIsNone(self.at(supervisor, 2280.9))
        outcome = self.at(supervisor, 2281.1)
        self.assertEqual((outcome.code, outcome.detail), (
            "startup_timeout", "the runner was making its shaders and got no further for 20 minutes, with 15,021 left. "
                               "Run again. If it stops there again, try another version of this runner"))
        self.assertEqual(self.lines[-1], "the game is not in the world; the hook's log ends: "
                                         + " | ".join(SHVI_READY.splitlines()))
        # No raw line of a log in the sentence.
        for words in (outcome.detail, self.WAITED):
            self.assertNotRegex(words, r"hook|log|anchor|\|")

    def test_a_game_that_waits_at_a_screen_is_ended_as_before(self):
        # It makes a shader now and then: a few going up and down are no first start that gets on.
        few = tuple((60 * minute, minute % 3) for minute in range(1, 20))
        for reports in ((), few, ((30, 0),)):
            with self.subTest(reports=reports[:3]):
                supervisor = self.making(reports)
                self.assertIsNone(self.at(supervisor, 1199.9))
                outcome = self.at(supervisor, 1200.1)
                self.assertEqual((outcome.code, outcome.detail), ("startup_timeout", self.WAITED % 20))

    def test_a_number_that_only_goes_up_and_down_is_no_progress(self):
        # A game that hangs while it makes shaders for its waiting screen, over and over.
        def every_minute(count):
            return tuple((60 * minute, count(minute)) for minute in range(1, 20))
        for what, reports, words in (
                ("two numbers in turn", every_minute(lambda minute: 100 + minute % 2), "with 101 left"),
                ("up and down", every_minute(lambda minute: 150 + 37 * minute % 150), "with 253 left"),
                ("a few now and then", every_minute(lambda minute: 0 if minute % 5 else 120), "rbench waited")):
            with self.subTest(what):
                supervisor = self.making(reports)
                self.assertIsNone(self.at(supervisor, 1199.9))
                self.assertIn(words, self.at(supervisor, 1200.1).detail)
        # Fewer than ever before, or a new wave of many: that is progress.
        supervisor = self.making(((600, 40000), (900, 39990), (1000, 40100), (1300, 39995)))
        self.assertEqual(round(supervisor._start_limit_s()), 2100, "39995 came after 39990")
        self.runner_says("2026-12-15T06:15:00.000000Z  INFO larp_gpu::pipeline::make: pipelines: startup queue "
                         "drained, switching to steady")
        self.assertIsNone(self.at(supervisor, 1400))
        for seconds, left, limit in ((1500, 30000, 2600), (1600, 29000, 2800), (1700, 0, 2900), (1800, 900, 2900),
                                     (1900, 100, 2900), (2000, 5000, 2900), (2100, 4900, 3300)):
            self.shaders(left)
            self.assertIsNone(self.at(supervisor, seconds))
            self.assertEqual(round(supervisor._start_limit_s()), limit, (seconds, left))

    def test_a_game_that_still_loads_after_the_longest_start_is_not_told_as_one_that_hangs(self):
        supervisor = self.making(tuple((60 * minute, 1500 * (58 - minute)) for minute in range(1, 59)))
        self.assertIsNone(self.at(supervisor, 3599.9))
        outcome = self.at(supervisor, 3600.1)
        self.assertEqual((outcome.code, outcome.detail), (
            "startup_timeout", "the runner has made its shaders, but the game was not in the world after 60 minutes. "
                               "It keeps them, so run again: the next start is quicker. If it stops there again, the "
                               "game's window shows where"))

    def test_the_few_shaders_of_a_waiting_screen_are_not_told_as_work(self):
        supervisor = self.making(((31, 99),))
        self.assertTrue(self.lines[-1].endswith(" accept(s) sent"), self.lines[-1])
        self.shaders(100)
        self.assertIsNone(self.at(supervisor, 62))
        self.assertTrue(self.lines[-1].endswith("; the runner is still making its shaders, 100 left"), self.lines[-1])

    def test_the_longest_start_ends_also_a_runner_that_gets_on(self):
        crawling = tuple((60 * minute, 90000 - minute) for minute in range(1, 60))
        supervisor = self.making(crawling)
        self.assertIsNone(self.at(supervisor, 3599.9))
        outcome = self.at(supervisor, 3600.1)
        self.assertEqual((outcome.code, outcome.detail), (
            "startup_timeout", "after 60 minutes the runner was still making its shaders, with 89,941 left. It keeps "
                               "those it has made, so run again: the next start has fewer to make"))
        # A new game: the flight file gives up by itself after 1800 s, so rbench's own end comes before.
        self.assertEqual((runone.longest_start_s("save"), runone.longest_start_s("new_game")), (3600, 1800))
        self.assertLessEqual(runone.longest_start_s("new_game"), route.STARTS["new_game"].startup_timeout_s)

    def test_a_practice_run_counts_the_same_limits_in_its_own_seconds(self):
        fast = supervise.Timing.for_runner(1200, 20, longest_s=1800)
        self.assertEqual((fast.startup_timeout_s, fast.startup_longest_s), (60.0, 90.0))
        supervisor = self.making(((30, 50000), (55, 40000)), speed=20)
        self.assertIsNone(self.at(supervisor, 114.9))
        self.assertIn("no further for 20 minutes, with 40,000 left", self.at(supervisor, 115.1).detail)

    def test_a_flight_file_that_is_never_loaded_ends_the_run_after_the_hooks_time(self):
        supervisor = self.supervisor()
        self.runner_says(self.MAPPED)
        # Not loaded: the time since the runner mapped the game does not count yet.
        self.assertIsNone(self.at(supervisor, 1.0))
        self.assertIsNone(self.at(supervisor, 179.9))
        outcome = self.at(supervisor, 180.1)
        self.assertEqual((outcome.code, supervisor.phase), ("flight_file_not_loaded", "hook"))
        self.assertEqual(outcome.detail,
                         "The runner did not load rbench's controller proxy within 180 s of its start, so VIrage's "
                         "flight file was never loaded. This runner may load its controller library late, or in a way "
                         "of its own. Leave --provider out to fly this runner from the benchmark save.")
        self.assertEqual(self.pressed, [])

    def test_a_loaded_file_that_says_nothing_ends_the_run_two_minutes_after_the_mapped_line(self):
        supervisor = self.supervisor()
        self.loaded()
        self.assertIsNone(self.at(supervisor, 1.0))
        self.runner_says(self.MAPPED)
        self.file_says(self.STEPS["patching"])
        self.assertIsNone(self.at(supervisor, 10.0))        # the mapped line is read 10 s after the start
        self.assertIsNone(self.at(supervisor, 129.9))
        outcome = self.at(supervisor, 130.1)
        self.assertEqual((outcome.code, outcome.detail), (
            "game_not_changed", self.NOT_CHANGED))
        # A runner that prints no such line is not ended for that: the start-up time counts instead.
        self.forget("runner.log")
        quiet = self.supervisor()
        self.assertIsNone(self.at(quiet, 1.0))
        for seconds in (130.1, 181.0, 1199.9):
            self.assertIsNone(self.at(quiet, seconds))
        outcome = self.at(quiet, 1200.1)
        self.assertEqual((outcome.code, outcome.detail), (
            "game_not_changed", self.NOT_CHANGED_AT_ALL))
        # A practice run counts its own, shorter seconds and tells the route's.
        self.runner_says(self.MAPPED)
        fast = self.supervisor(speed=40)
        self.assertIsNone(self.at(fast, 0.1))
        self.assertIsNone(self.at(fast, 3.0))
        self.assertEqual(self.at(fast, 3.2).detail, self.NOT_CHANGED)

    def test_a_new_game_says_what_its_first_phase_waits_for_and_a_flight_from_a_save_does_not(self):
        supervisor = self.supervisor()
        self.assertIsNone(self.at(supervisor, 1.0))
        self.assertEqual(self.lines, [])
        self.assertIsNone(self.at(supervisor, 31.0))
        self.assertEqual(self.lines, ["waiting for the runner to load VIrage's flight file: 31 s since the start"])
        self.loaded()
        self.assertIsNone(self.at(supervisor, 45.0))
        self.assertEqual(len(self.lines), 2, self.lines)        # the file is in the runner: said once, no new note
        self.assertIsNone(self.at(supervisor, 62.0))
        self.assertEqual(self.lines[-1], "waiting for VIrage's flight file to change the game: 62 s since the start")
        # A line of the harness log only: the events of this phase are as they were.
        self.assertEqual(self.events, [])
        # The next phase's own line follows at the same pace, in its own words.
        self.file_says(self.STEPS["tick"])
        self.assertIsNone(self.at(supervisor, 63.0))
        self.assertEqual((supervisor.phase, self.lines[-1]), ("world", self.CHANGED))
        self.assertIsNone(self.at(supervisor, 93.0))
        self.assertEqual(self.lines[-1], "waiting for the game to reach the world: 93 s since the start, deadline "
                                         "1200 s")
        # A flight from a save: its first phase writes no such line, as before.
        self.forget("runner.log", "proxy.log", RULES["loaded_file"])
        del self.lines[:]
        old = self.supervisor("shvi")
        for seconds in (1.0, 31.0, 62.0, 179.9):
            self.assertIsNone(self.at(old, seconds))
        self.assertEqual((old.phase, self.lines), ("hook", []))

    def test_every_refusal_of_the_file_ends_the_run_at_once(self):
        self.loaded()
        for piece, code, sentence in RULES["refusals"]:
            with self.subTest(piece=piece):
                self.forget("runner.log")
                supervisor = self.supervisor()
                self.assertIsNone(self.at(supervisor, 0.5))
                # Behind a line of the runner, as two writers to one output can leave it.
                self.runner_says("2026-12-23T10:00:00.000000Z  INFO alder: constructed %s constructed site: %s"
                                 % (RULES["marker"], piece))
                outcome = self.at(supervisor, 1.0)
                self.assertEqual((outcome.code, outcome.detail), (code, sentence))
                self.assertEqual(code, "flight_file_refused")
        # A refusal after the game was changed ends the run as well, at once and not at the next look.
        self.forget("runner.log")
        supervisor = self.supervisor()
        self.file_says(self.STEPS["tick"])
        self.assertIsNone(self.at(supervisor, 1.0))
        self.assertEqual(supervisor.phase, "world")
        late = RULES["refusals"][-1]
        self.file_says(late[0])
        outcome = self.at(supervisor, 1.1)
        self.assertEqual((outcome.code, outcome.detail), (late[1], late[2]))

    def test_the_runners_log_is_followed_and_a_line_counts_once_when_it_is_complete(self):
        supervisor = self.supervisor()
        self.loaded()
        read, real = [], providers._read_log

        def recorded(path):
            read.append(path)
            return real(path)

        line = "%s %s" % (RULES["marker"], self.STEPS["tick"])
        with mock.patch.object(providers, "_read_log", recorded):
            self.append("runner.log", self.MAPPED + "\n" + line[:-8])
            self.assertIsNone(self.at(supervisor, 1.0))
            self.assertEqual(supervisor.phase, "hook")
            self.append("runner.log", line[-8:] + "\n")
            self.assertIsNone(self.at(supervisor, 1.5))
            self.assertEqual(supervisor.phase, "world")
            self.assertIsNone(self.at(supervisor, 4.0))
        self.assertEqual(self.lines.count("flight file: " + line), 1)
        self.assertEqual(self.lines.count(self.CHANGED), 1)
        # The watch read the proxy's log and the file's mark, never the runner's log, which the supervisor follows.
        runner_log = os.path.join(self.folder, "runner.log")
        self.assertNotIn(runner_log, read)
        self.assertEqual(sorted(set(os.path.basename(path) for path in read)), ["proxy.log", RULES["loaded_file"]])
        self.assertEqual(supervisor.runner_tail.offset, os.path.getsize(runner_log))

    def test_an_error_of_a_new_game_is_told_with_the_sentence_for_its_name(self):
        unknown = "a_name_nobody_knows"
        for name, sentence in (("player_or_scene_unavailable", RULES["errors"]["player_or_scene_unavailable"]),
                               (unknown, virage.error_sentence(unknown, cs.FLIGHT_FILE_VERSION))):
            with self.subTest(name=name):
                # Before the file's word that the game is changed, and after it. The last case: that word and
                # the event are read in the same round of the loop, and the word still counts first.
                for said, between, where in (((), True, "before the flight file had changed the game"),
                                             ((self.STEPS["tick"],), True, "before the game reached the world"),
                                             ((self.STEPS["tick"],), False, "before the game reached the world")):
                    supervisor = self.supervisor()
                    self.file_says(*said)
                    if between:
                        self.assertIsNone(self.at(supervisor, 1.0))
                    self.event("error", name)
                    outcome = self.at(supervisor, 2.0)
                    self.assertEqual((outcome.code, outcome.detail), ("scenario_error", "%s %s: %s" % (
                        name, where, sentence)))
                    self.forget("runner.log", "scenario.jsonl")
        self.assertIn(unknown, virage.error_sentence(unknown, cs.FLIGHT_FILE_VERSION))
        # A runner that ends in the first phase is told in this provider's words too.
        gone = self.supervisor()
        self.exit_code = 3
        self.assertEqual(gone._check_process().detail, "the runner ended by itself with exit code 3 before the flight "
                                                       "file had changed the game")

    def test_the_files_word_and_the_first_event_in_one_round_end_the_phase_in_the_files_words(self):
        supervisor = self.supervisor()
        self.assertIsNone(self.at(supervisor, 0.5))
        self.file_says(self.STEPS["tick"])
        self.event("anchor", "player")
        self.assertIsNone(self.at(supervisor, 30.0))
        self.assertEqual(self.lines, ["flight file: %s %s (constructed rest)" % (RULES["marker"], self.STEPS["tick"]),
                                      self.CHANGED, "plugin anchored: the game is in the world"])
        self.assertEqual(supervisor.phase, "passes")
        self.assertGreater(supervisor.outcome.timeline["hook_ready"], 0)

    def test_the_first_event_proves_the_start_whatever_the_other_signs_say(self):
        # No proxy log, no mark and no line of the file: the flight's own event file says the file is at work.
        supervisor = self.supervisor()
        self.assertIsNone(self.at(supervisor, 1.0))
        self.event("anchor", "player")
        self.assertIsNone(self.at(supervisor, 30.0))
        self.assertEqual(supervisor.phase, "passes")
        self.assertGreater(supervisor.outcome.timeline["hook_ready"], 0)
        self.assertEqual(self.events[-1], ("world_reached", {"seconds": 30.0, "accepts": None}))
        outcome = self.fly(supervisor, 31.0)
        self.assertEqual((outcome.code, self.pressed), (None, []))

    def test_a_new_game_that_never_reaches_the_world(self):
        supervisor = self.supervisor()
        self.file_says(self.STEPS["tick"], self.STEPS["flyover"])
        self.file_says(*["%s t=%d" % (RULES["waiting"], second) for second in (2, 4, 6, 8)])
        self.assertIsNone(self.at(supervisor, 1.0))
        self.assertIsNone(self.at(supervisor, 1199.9))
        outcome = self.at(supervisor, 1200.1)
        self.assertEqual((outcome.code, outcome.detail), ("startup_timeout", self.WAITED % 20))
        self.assertEqual(self.lines[-1], "the game is not in the world; the flight file's last lines: " + " | ".join(
            "%s %s t=%d (constructed rest)" % (RULES["marker"], RULES["waiting"], second) for second in (4, 6, 8)))
        self.assertEqual(self.pressed, [])
        # Every code this start can end with has its words in the report.
        for code in ("flight_file_not_loaded", "flight_file_refused", "game_not_changed", "startup_timeout",
                     "scenario_error"):
            self.assertIn(code, report.FAILURE_WORDS)

    def test_the_real_devices_are_never_asked_by_a_new_game(self):
        # The pair the command line makes: the provider that starts a new game with the input that presses nothing.
        device = inputs.make_input("none", self.folder, None, 100)
        supervisor = supervise.Supervisor(
            types.SimpleNamespace(pid=1, poll=lambda: None), self.folder, self.PASSES, "virage",
            os.path.join(self.folder, "proxy.log"), device, supervise.Timing(), self.lines.append,
            bring_to_front=False, emit=lambda kind, **data: self.events.append((kind, data)))
        self.assertIsNone(supervisor.next_accept)
        with mock.patch.object(device, "accept", side_effect=AssertionError("an accept was pressed"), create=True), \
                mock.patch.object(device, "nudge", side_effect=AssertionError("a nudge was sent"), create=True):
            self.file_says(self.STEPS["tick"])
            self.assertIsNone(self.at(supervisor, 1.0))
            self.event("anchor", "player")
            self.assertIsNone(self.at(supervisor, 40.0))
            for seconds in (70.0, 100.0):
                self.assertIsNone(self.at(supervisor, seconds))
        self.assertEqual(supervisor.phase, "passes")


if __name__ == "__main__":
    unittest.main()
