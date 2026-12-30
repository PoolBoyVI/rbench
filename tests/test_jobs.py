# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""jobs.py: requests, the plan and its estimate, and fake-mode jobs run to the end, stopped and refused."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import threading
import time
import unittest
from unittest import mock

import core_support
from rbench import events, hosts, jobs, lock, runners, runone, winutil

# The order of a run's typed events (design 7.3.4); stage and runner_log come at any time.
RUN_ORDER = ("run_created", "preflight", "elevation", "capture_ready", "runner_started", "loading", "world_reached",
             "pass", "stop_requested", "runner_stopped", "analysis", "run_finished")
ROUTE_SIX_ZONES_WARM_S = 1145.0          # design 7.3.5: one run of six zones with the warm lap


def typed(found):
    return [event for event in found if event["type"] not in ("stage", "runner_log")]


def collapse(types):
    out = []
    for name in types:
        if not out or out[-1] != name:
            out.append(name)
    return out


class Requests(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)

    def test_defaults_come_from_the_settings(self):
        cfg = dict(self.cfg, defaults={"preset": None, "zones": "1,2", "repeats": 2, "warm": False,
                                       "order": "grouped", "provider": "shvi", "input": "keys"})
        wanted = jobs.normalize(cfg, {"runs": ["alder", {"runner": "birch", "build": None}]})
        self.assertEqual(wanted, {"schema": "rbench-job-1", "runs": [{"runner": "alder", "build": None},
                                                                     {"runner": "birch", "build": None}],
                                  "preset": None, "zones": "1,2", "repeats": 2, "warm": False, "order": "grouped",
                                  "provider": "shvi", "input": "keys", "label": ""})
        self.assertEqual(jobs.normalize(self.cfg, {"runs": ["alder"], "zones": [1, 3]})["zones"], "1,3")
        self.assertEqual(jobs.normalize(self.cfg, {"runs": ["alder"]})["repeats"], 3)

    def test_the_default_preset_follows_the_settings_then_the_graphics_vendor(self):
        self.assertEqual(jobs.default_preset(dict(self.cfg, defaults={"preset": "b"})), "b")
        with mock.patch.object(jobs.winutil, "gpu_info", create=True, return_value={"vendor": "nvidia"}):
            self.assertEqual(jobs.default_preset(self.cfg), "a")
        with mock.patch.object(jobs.winutil, "gpu_info", create=True, return_value={"vendor": "amd"}):
            self.assertEqual(jobs.default_preset(self.cfg), "b")

    def test_wrong_requests(self):
        cases = [([], "a JSON object"), ({"runs": []}, "at least one runner"), ({"runs": ["alder"], "colour": 1},
                                                                                  "unknown key"),
                 ({"runs": ["alder"], "schema": "rbench-job-0"}, "schema"),
                 ({"runs": ["alder", "alder"]}, "named twice"), ({"runs": ["alder"], "repeats": 0}, "repeats"),
                 ({"runs": ["alder"], "repeats": 21}, "repeats"), ({"runs": ["alder"], "repeats": True}, "repeats"),
                 ({"runs": ["alder"], "zones": "1;2"}, "zones"), ({"runs": ["alder"], "order": "random"}, "order"),
                 ({"runs": [{"runner": "alder", "colour": 1}]}, "unknown key"),
                 ({"runs": ["alder"], "preset": "../a"}, "preset"), ({"runs": ["alder"] * 13}, "at most 12")]
        for request, words in cases:
            with self.subTest(request=request):
                with self.assertRaises(jobs.UsageError) as caught:
                    jobs.normalize(self.cfg, request)
                self.assertIn(words, str(caught.exception))
        with core_support.stub_modules():
            for request, words in (({"runs": ["no-such-runner"], "preset": "a"}, "unknown runner"),
                                   ({"runs": ["alder"], "preset": "a", "zones": "9"}, "zone"),
                                   ({"runs": [{"runner": "alder", "build": "rel-x"}], "preset": "a"}, "no build")):
                with self.subTest(request=request):
                    with self.assertRaises(jobs.UsageError) as caught:
                        jobs.plan(self.cfg, request)
                    self.assertIn(words, str(caught.exception))

    def test_a_job_does_not_take_the_start_that_only_the_command_line_offers(self):
        # The window's job, Setup's flight check and a job file all come through normalize. The provider that
        # starts a new game and the input that presses nothing are refused there, in one plain sentence each.
        provider_words = ("provider virage cannot be used in a job yet. Fly one run with it from the command line: "
                          "rbench-cli run <runner> --provider virage")
        input_words = ("input none cannot be used in a job yet. It goes with provider virage, which flies one run "
                       "from the command line: rbench-cli run <runner> --provider virage")
        for request, words in (({"provider": "virage"}, provider_words), ({"input": "none"}, input_words),
                               ({"provider": "virage", "input": "none"}, provider_words),
                               ({"provider": "shvi", "input": "none"}, input_words),
                               ({"provider": "virage", "input": "keys"}, provider_words)):
            with self.subTest(request=request):
                with self.assertRaises(jobs.UsageError) as caught:
                    jobs.normalize(self.cfg, dict(request, runs=["alder"]))
                self.assertEqual(str(caught.exception), words)
        # A hand-made configuration whose defaults name them gets the same answer (Settings cannot save them).
        for defaults, words in (({"provider": "virage"}, provider_words), ({"input": "none"}, input_words)):
            with self.subTest(defaults=defaults):
                cfg = dict(self.cfg, defaults=dict(self.cfg["defaults"], **defaults))
                with self.assertRaises(jobs.UsageError) as caught:
                    jobs.normalize(cfg, {"runs": ["alder"]})
                self.assertEqual(str(caught.exception), words)
                # A request that names its own provider and input is not held back by such a default.
                wanted = jobs.normalize(cfg, {"runs": ["alder"], "provider": "shvi", "input": "keys"})
                self.assertEqual((wanted["provider"], wanted["input"]), ("shvi", "keys"))
        # The plan refuses before it looks at a runner, a preset or a host.
        with core_support.stub_modules():
            with self.assertRaises(jobs.UsageError) as caught:
                jobs.plan(self.cfg, {"runs": ["no-such-runner"], "preset": "a", "provider": "virage"})
        self.assertEqual(str(caught.exception), provider_words)
        # What a job takes is what it took before, and a name that never was gets the words it got before.
        for provider in ("shvi", "vise"):
            for method in ("keys", "script"):
                wanted = jobs.normalize(self.cfg, {"runs": ["alder"], "provider": provider, "input": method})
                self.assertEqual((wanted["provider"], wanted["input"]), (provider, method))
        for request, words in (({"provider": "luau"}, "provider must be one of shvi, vise, not 'luau'"),
                               ({"input": "mouse"}, "input must be one of keys, script, not 'mouse'"),
                               ({"provider": ["virage"]}, "provider must be one of shvi, vise, not ['virage']")):
            with self.assertRaises(jobs.UsageError) as caught:
                jobs.normalize(self.cfg, dict(request, runs=["alder"]))
            self.assertEqual(str(caught.exception), words)
        self.assertEqual((jobs.normalize(self.cfg, {"runs": ["alder"]})["provider"],
                          jobs.normalize(self.cfg, {"runs": ["alder"]})["input"]), ("shvi", "keys"))

    def test_a_first_start_is_judged_by_the_host_folder_the_run_uses(self):
        definition = runners.resolve(self.cfg, "alder")
        for provider in ("shvi", "vise", "virage"):
            self.assertTrue(jobs.never_started(self.cfg, definition, provider), provider)
        folder = os.path.join(self.work, "hosts", "fake-alder-shvi")
        os.makedirs(folder)
        hosts._write_record(folder, {"schema": hosts.RECORD_SCHEMA, "runner": "alder", "provider": "shvi",
                                     "host_dir": folder, "fake": True, "starts": 1})
        # The provider that shares this folder has been started from it too; the other one has its own.
        self.assertFalse(jobs.never_started(self.cfg, definition, "shvi"))
        self.assertFalse(jobs.never_started(self.cfg, definition, "virage"))
        self.assertTrue(jobs.never_started(self.cfg, definition, "vise"))
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["fake-alder-shvi"])


class Plans(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)

    def test_three_runners_three_repeats_six_zones_warm(self):
        # Acceptance (WP-A): within 5 % of 9 x 1,145 s plus the first start of each build that never ran.
        request = {"runs": ["alder", "birch", "spruce"], "preset": "a", "zones": "all", "repeats": 3, "warm": True}
        with core_support.stub_modules():
            checked = jobs.plan(self.cfg, request)
        expected = 9 * ROUTE_SIX_ZONES_WARM_S + 3 * jobs.FIRST_START_DEFAULT_S
        self.assertLess(abs(checked["estimate_s"] - expected) / expected, 0.05, (checked["estimate_s"], expected))
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual(len(checked["runs"]), 9)
        self.assertEqual([item["runner"] for item in checked["runs"]], ["alder", "birch", "spruce"] * 3)
        self.assertEqual([item["repeat"] for item in checked["runs"]], [1, 1, 1, 2, 2, 2, 3, 3, 3])
        self.assertEqual([item["first_start"] for item in checked["runs"]], [True] * 3 + [False] * 6)
        self.assertEqual([item["index"] for item in checked["runs"]], list(range(1, 10)))
        self.assertEqual(checked["runs"][0]["zones"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(sum(item["estimate_s"] for item in checked["runs"]), checked["estimate_s"])
        self.assertEqual(checked["schema"], "rbench-plan-1")
        self.assertEqual([entry["runner"] for entry in checked["preflight"]], ["alder", "birch", "spruce"])
        one = checked["runs"][3]["estimate_s"]
        self.assertLess(abs(one - ROUTE_SIX_ZONES_WARM_S) / ROUTE_SIX_ZONES_WARM_S, 0.05, one)

    def test_grouped_order_and_a_build_that_ran_before(self):
        request = {"runs": ["alder", "birch"], "preset": "a", "zones": "1", "repeats": 2, "warm": False,
                   "order": "grouped"}
        with core_support.stub_modules(), mock.patch.object(
                jobs, "never_started", side_effect=lambda cfg, definition, provider: definition.name == "birch"):
            checked = jobs.plan(self.cfg, request, preflight=False)
        self.assertEqual([(item["runner"], item["repeat"], item["first_start"]) for item in checked["runs"]],
                         [("alder", 1, False), ("alder", 2, False), ("birch", 1, True), ("birch", 2, False)])
        self.assertEqual(checked["preflight"], [])
        lap = jobs.pass_seconds({"zones": [{"duration_s": 60}]}, [1])
        self.assertEqual(lap, 60 + jobs.WARMUP_S + jobs.TELEPORT_S)
        self.assertEqual(checked["runs"][0]["estimate_s"], round(jobs.STARTUP_DEFAULT_S + lap + jobs.ANALYSIS_S))
        self.assertEqual(checked["runs"][2]["estimate_s"] - checked["runs"][3]["estimate_s"],
                         jobs.FIRST_START_DEFAULT_S)

    def test_measured_start_up_times_are_used(self):
        hz = 10000000
        # The two newest runs started a new game. A job flies from a save, so their start-up times are not read:
        # not the normal start's and not the first start's of the host folder they share.
        from_a_save = {"kind": "own", "start": "save", "sha256": None, "snapshot": None}
        new_game = {"kind": "none", "start": "new_game", "sha256": None, "snapshot": None, "slots_before": []}
        for name, first, seconds, save in (("20261216T000001Z-alder-a", True, 200.0, from_a_save),
                                           ("20261216T000002Z-alder-a", False, 45.0, {}),
                                           ("20261216T000003Z-alder-a", True, 20.0, new_game),
                                           ("20261216T000004Z-alder-a", False, 9.0, new_game)):
            folder = os.path.join(self.work, "runs", name)
            os.makedirs(folder)
            timeline = {"runner_started": 1000, "first_event": 1000 + int(seconds * hz)}
            runone.write_run(folder, {"id": name, "runner": {"name": "alder", "host_first_start": first},
                                      "build": {"key": "fake"}, "flags": [], "qpc_hz": hz, "save": save,
                                      "timeline_qpc": timeline})
        self.assertEqual(jobs.measured_startup(self.cfg, "alder", "fake"), (45.0, 155.0))
        self.assertEqual(jobs.measured_startup(self.cfg, "birch", "fake"), (None, None))
        with core_support.stub_modules():
            checked = jobs.plan(self.cfg, {"runs": ["alder"], "preset": "a", "zones": "1", "repeats": 2,
                                           "warm": False}, preflight=False)
        lap = checked["runs"][1]["estimate_s"] - 45 - jobs.ANALYSIS_S
        self.assertEqual(checked["runs"][0]["estimate_s"] - checked["runs"][1]["estimate_s"], 155)
        self.assertEqual(round(lap), round(60 + jobs.WARMUP_S + jobs.TELEPORT_S))

    def test_a_failed_preflight_check_makes_the_plan_not_ok(self):
        failing = [{"id": "game", "state": "fail", "detail": "game_exe is not a file"}]
        with core_support.stub_modules(), mock.patch.object(runone, "preflight", return_value=failing):
            checked = jobs.plan(self.cfg, {"runs": ["alder"], "preset": "a", "zones": "1", "repeats": 1})
            self.assertFalse(checked["ok"])
            self.assertEqual(checked["problems"], ["alder: game: game_exe is not a file"])
            emitter = events.Emitter()
            self.assertEqual(jobs.run_job_blocking(self.cfg, {"runs": ["alder"], "preset": "a", "zones": "1",
                                                              "repeats": 1}, emitter, out=io.StringIO()),
                             jobs.EXIT_REFUSED)
        self.assertEqual([(event["type"], event["data"]["code"]) for event in emitter.replay(0)],
                         [("error", "refused")])
        self.assertFalse(os.path.isdir(os.path.join(self.work, "jobs")))


class FakeJobs(unittest.TestCase):
    """Whole jobs with the fake runner (stand-ins for the presets, capture and analysis modules)."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "",
                                                  "RBENCH_FAKE_DISPLAY": ""})
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def assert_clean(self):
        self.assertFalse(core_support.lock_exists(self.work))
        self.assertFalse(os.path.exists(lock.job_lock_path(self.work)))
        self.assertIsNone(lock.read_stop(self.work))
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [])

    def job_events(self, job_id):
        return events.read_events(os.path.join(self.work, "jobs", job_id, "events.jsonl"))

    def run_story(self, run_id, kinds):
        """What a failed assertion about a run says: how the run ended and the end of its own log."""
        ended = [event["data"] for event in kinds if event["run"] == run_id and event["type"] == "run_finished"]
        text = "%s: run_finished %r" % (run_id, ended)
        for name in ("harness.log", "runner.log"):
            try:
                with open(os.path.join(self.work, "runs", run_id, name), "r", encoding="utf-8",
                          errors="replace") as handle:
                    text += "\n--- %s\n%s" % (name, handle.read()[-3000:])
            except OSError as error:
                text += "\n--- %s: %s" % (name, error)
        return text

    def test_two_runners_two_repeats_interleaved(self):
        # Acceptance (WP-A): the job completes and events.jsonl holds the 7.3.4 sequence in order.
        emitter = events.Emitter()
        out = io.StringIO()
        request = {"runs": [{"runner": "my-alder"}, {"runner": "juniper"}], "preset": "a", "zones": "1",
                   "repeats": 2, "warm": False, "order": "interleaved", "label": "two by two"}
        with core_support.stub_modules(capture=True, library=core_support.stub_library_module()):
            code = jobs.run_job_blocking(self.cfg, request, emitter, out=out)
        self.assertEqual(code, jobs.EXIT_COMPLETE, out.getvalue()[-4000:])
        job_id = os.listdir(os.path.join(self.work, "jobs"))[0]
        found = self.job_events(job_id)
        self.assertEqual([event["seq"] for event in found], list(range(found[0]["seq"], found[0]["seq"] + len(found))))
        self.assertEqual({event["job"] for event in found}, {job_id})
        kinds = typed(found)
        self.assertEqual(kinds[0]["type"], "job_started")
        self.assertEqual(kinds[-1]["type"], "job_finished")
        self.assertEqual(kinds[-1]["data"]["status"], "complete")
        self.assertEqual([item["runner"] for item in kinds[0]["data"]["runs"]],
                         ["my-alder", "juniper", "my-alder", "juniper"])
        runs = [event["run"] for event in kinds if event["type"] == "run_created"]
        self.assertEqual(len(runs), 4)
        self.assertEqual(kinds[-1]["data"]["runs"], runs)
        for number, run_id in enumerate(runs, 1):
            own = [event["type"] for event in kinds if event["run"] == run_id]
            sequence = collapse(own)
            self.assertEqual([name for name in sequence if name in RUN_ORDER], sequence, sequence)
            self.assertEqual(sorted(sequence, key=RUN_ORDER.index), sequence, "out of order: %s" % sequence)
            for required in ("run_created", "preflight", "runner_started", "world_reached", "pass",
                             "runner_stopped", "analysis", "run_finished"):
                self.assertIn(required, sequence, self.run_story(run_id, kinds))
            created = next(event for event in kinds if event["run"] == run_id and event["type"] == "run_created")
            self.assertEqual((created["data"]["index"], created["data"]["of"]), (number, 4))
            for key in ("runner", "build", "build_label", "preset", "zones", "warm"):
                self.assertIn(key, created["data"])
            checked = next(event for event in kinds if event["run"] == run_id and event["type"] == "preflight")
            for check in checked["data"]["checks"]:
                self.assertIn(check["status"], ("pass", "warn", "fail"))
                self.assertTrue(check["id"] and "text" in check)
            ready = next(event for event in kinds if event["run"] == run_id and event["type"] == "capture_ready")
            self.assertEqual(ready["data"], {"backend": "fake", "presentmon": "2.6.1"})
            started = next(event for event in kinds if event["run"] == run_id and event["type"] == "runner_started")
            self.assertEqual(sorted(started["data"]), ["deadline_s", "first_start", "pid"])
            steps = [event["data"] for event in kinds if event["run"] == run_id and event["type"] == "analysis"]
            self.assertEqual({step["step"] for step in steps}, {"frames", "checks", "report"})
            finished = next(event for event in kinds if event["run"] == run_id and event["type"] == "run_finished")
            self.assertEqual(sorted(finished["data"]), ["counts", "exit_code", "fps_mean_of_zones", "status",
                                                        "verdict"])
            self.assertEqual(sorted(finished["data"]["counts"]), ["fail", "pass", "unknown", "warn"])
            self.assertEqual(finished["data"]["status"], "complete")
            with open(os.path.join(self.work, "runs", run_id, "run.json"), "r", encoding="utf-8") as handle:
                record = json.load(handle)
            self.assertEqual(record["schema"], "rbench-run-2")
            self.assertEqual(record["job"], {"id": job_id, "index": number, "of": 4, "repeat": (number + 1) // 2})
            self.assertEqual(record["capture"]["backend"], "fake")
        record = jobs.read_record(self.cfg, job_id)
        self.assertEqual(record["status"], "complete")
        self.assertEqual([item["status"] for item in record["runs"]], ["complete"] * 4)
        self.assertEqual([item["run_id"] for item in record["runs"]], runs)
        self.assertEqual(record["request"]["label"], "two by two")
        self.assert_clean()

    def test_a_stop_marker_mid_run_aborts_it_and_skips_the_rest(self):
        # Acceptance (WP-A): run aborted, remaining runs skipped, job_finished{status: "stopped"}.
        emitter = events.Emitter()
        watcher = emitter.subscribe()

        def stop_when_flying():
            while True:
                event = watcher.get(timeout=120)
                if event["type"] == "world_reached":
                    lock.write_stop(self.work, by="shutdown")
                    return

        helper = threading.Thread(target=stop_when_flying, daemon=True)
        helper.start()
        request = {"runs": ["alder", "birch"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
        out = io.StringIO()
        with core_support.stub_modules(capture=True):
            code = jobs.run_job_blocking(self.cfg, request, emitter, out=out)
        helper.join(10)
        self.assertEqual(code, jobs.EXIT_STOPPED, out.getvalue()[-4000:])
        job_id = os.listdir(os.path.join(self.work, "jobs"))[0]
        kinds = typed(self.job_events(job_id))
        self.assertEqual(kinds[-1]["type"], "job_finished")
        self.assertEqual(kinds[-1]["data"]["status"], "stopped")
        self.assertEqual(kinds[-1]["data"]["skipped"], 3)
        self.assertEqual(len([event for event in kinds if event["type"] == "run_created"]), 1)
        stopped = [event for event in kinds if event["type"] == "stop_requested"]
        self.assertEqual(len(stopped), 1)
        self.assertEqual(stopped[0]["data"], {"by": "shutdown", "force": False})
        finished = next(event for event in kinds if event["type"] == "run_finished")
        self.assertEqual(finished["data"]["status"], "aborted")
        record = jobs.read_record(self.cfg, job_id)
        self.assertEqual(record["status"], "stopped")
        self.assertEqual([item["status"] for item in record["runs"]], ["aborted", "skipped", "skipped", "skipped"])
        run = runone.read_run(os.path.join(self.work, "runs", record["runs"][0]["run_id"]))
        self.assertEqual(run["status"], "aborted")
        self.assertEqual(run["failure"]["code"], "stop_requested")
        self.assert_clean()

    def test_a_job_that_another_program_starts_at_the_same_moment_is_said_in_plain_words(self):
        # It took the lock after this one had looked.
        held = lock.LockHeld(lock.job_lock_path(self.work), {"job": "J1", "pid": 22913})
        with core_support.stub_modules(capture=True), self.assertRaises(jobs.Busy) as refused, \
                mock.patch.object(lock.JobLock, "acquire", side_effect=held):
            jobs.start(self.cfg, {"runs": ["spruce"], "preset": "a", "zones": "6", "repeats": 1}, events.Emitter())
        self.assertEqual(str(refused.exception), "a benchmark or a timed run is on")

    def test_start_on_a_thread_current_and_request_stop(self):
        emitter = events.Emitter()
        watcher = emitter.subscribe()
        request = {"runs": ["spruce"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
        with core_support.stub_modules(capture=True):
            job_id = jobs.start(self.cfg, request, emitter, owner_hwnd=1234, out=io.StringIO())
            with self.assertRaises(jobs.Busy):
                jobs.start(self.cfg, request, emitter)
            self.assertEqual(jobs.run_job_blocking(self.cfg, request, None), jobs.EXIT_REFUSED)
            while True:
                event = watcher.get(timeout=120)
                if event["type"] == "runner_started":
                    break
            now = jobs.current()
            self.assertEqual((now["job"], now["status"], now["index"], now["of"]), (job_id, "running", 1, 2))
            self.assertGreater(now["estimate_left_s"], 0)
            answer = jobs.request_stop(self.cfg, force=True, by="user")
            self.assertEqual(answer, {"stopping": True, "job": job_id, "force": True})
            self.assertTrue(jobs.wait(120))
        now = jobs.current()
        self.assertEqual(now["status"], "stopped")
        self.assertEqual(now["estimate_left_s"], 0)
        stopped = [event for event in emitter.replay(0) if event["type"] == "stop_requested"]
        self.assertTrue(stopped and stopped[0]["data"]["force"])
        record = jobs.read_record(self.cfg, job_id)
        self.assertEqual(record["stop"]["force"], True)
        self.assertEqual([item["status"] for item in record["runs"]], ["aborted", "skipped"])
        run = runone.read_run(os.path.join(self.work, "runs", record["runs"][0]["run_id"]))
        # The app's Stop (by "user", no origin): the record does not name the old command (review contracts-4).
        self.assertEqual(run["failure"]["detail"],
                         "a stop was requested by the user (Stop in the app, or rbench-cli stop)")
        self.assertNotIn("bench.py", run["failure"]["detail"])
        self.assert_clean()

    def test_a_job_is_refused_while_a_run_holds_the_lock(self):
        held = lock.RunLock(self.work)
        held.acquire({"runner": "birch"})
        self.addCleanup(held.release)
        emitter = events.Emitter()
        with core_support.stub_modules():
            code = jobs.run_job_blocking(self.cfg, {"runs": ["alder"], "preset": "a", "zones": "1"}, emitter)
        self.assertEqual(code, jobs.EXIT_REFUSED)
        self.assertEqual(emitter.replay(0)[0]["data"]["code"], "busy")
        self.assertFalse(os.path.isdir(os.path.join(self.work, "jobs")))

    def test_a_job_of_a_script_waits_once_for_a_runner_that_is_still_closing(self):
        # Two lines "rbench-cli job": the runner of the first needs a moment to be gone when the second starts.
        waited, request = [], {"runs": ["alder", "birch"], "preset": "a", "zones": "1"}

        def preflight(cfg, runner, provider, closing_s=0.0):
            waited.append(closing_s)
            return [{"id": "processes", "state": "fail", "detail": "running now: x.exe (process 4711)"}]
        with core_support.stub_modules(), mock.patch.object(runone, "preflight", preflight):
            self.assertEqual(jobs.run_job_blocking(self.cfg, request), jobs.EXIT_REFUSED)
            self.assertEqual(waited, [runone.CLOSING_WAIT_S, 0.0])
            with self.assertRaises(jobs.Refused):
                jobs.start(self.cfg, request, events.Emitter())
        self.assertEqual(waited[2:], [0.0, 0.0], "the window has \"Check again\"")

    def test_stop_ends_the_wait_for_a_runner_that_does_not_close(self):
        def listed():
            if (jobs.current() or {}).get("status") != "running":
                return []                                   # the plan finds nothing in the way
            jobs.request_stop(self.cfg)                     # the user presses Stop while the run waits
            return [{"pid": 4711, "ppid": 1, "name": runners.FAKE_FOREIGN_PROCESS}]
        emitter, begun = events.Emitter(), time.monotonic()
        with core_support.stub_modules(), mock.patch.object(runone, "CLOSING_WAIT_S", 60.0), \
                mock.patch.object(winutil, "list_processes", side_effect=listed), \
                mock.patch.object(winutil, "process_image", return_value=os.path.join(self.work, "x.exe")):
            code = jobs.run_job_blocking(self.cfg, {"runs": ["alder"], "preset": "a", "zones": "1"}, emitter)
        self.assertLess(time.monotonic() - begun, 45)
        self.assertEqual((code, jobs.current()["status"]), (jobs.EXIT_STOPPED, "stopped"))
        self.assertNotIn("error", [event["type"] for event in emitter.replay(0)], "a stop is no failure")
        self.assert_clean()


class RealLibrary(unittest.TestCase):
    """A fake job over runners of the real runner library (WP-E2), added from constructed programs that are never
    started (tests/fixtures/pe), instead of the stand-in library of FakeJobs."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "",
                                                  "RBENCH_FAKE_DISPLAY": ""})
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def add(self, library, pe_builder, folder, exe_name, prefix, **options):
        exe = pe_builder.write_runner_folder(os.path.join(self.work, "src", folder), exe_name=exe_name,
                                             prefix=prefix, **options)
        return library.add_picked(self.cfg, exe)

    def test_what_is_in_the_way_names_the_runner_as_its_card_does(self):
        # Two runners of one project are "alder" and "alder-2" inside, and told apart by their names on the page.
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pe"))
        import pe_builder
        from rbench import library
        added = self.add(library, pe_builder, "alder", "alder.exe", "LARP")
        library.rename_runner(self.cfg, added["runner"], display_name="alder (forge.example.org)")
        failing = [{"id": "lock", "state": "fail", "detail": "a run is live"}]
        with core_support.stub_modules(), mock.patch.object(runone, "preflight", return_value=failing):
            checked = jobs.plan(self.cfg, {"runs": [added["runner"]], "preset": "a", "zones": "1", "repeats": 1})
        self.assertEqual(checked["problems"], ["alder (forge.example.org): lock: a run is live"])

    def test_my_alder_and_juniper_from_the_library(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pe"))
        import pe_builder
        from rbench import elevate, library, runners, winutil
        pe_builder.install_d3d12_runtime(library.library_dir(self.cfg))
        alder = self.add(library, pe_builder, "my-alder", "alder.exe", "LARP", extra=[b"nvprofile"])
        juniper = self.add(library, pe_builder, "juniper", "juniper.exe", "JUNIPER",
                           build_id=b"JUNIPER-BUILD-ID:dev;")
        # "Apply NVIDIA profile" of the alder build, with stand-ins for WP-D's elevation: nothing is started. The
        # library calls elevate and winutil through their modules, so the stand-ins replace those functions there.
        started, closed = [], []
        with mock.patch.object(elevate, "run_elevated", lambda exe, args, owner_hwnd=None: started.append(
                    (os.path.basename(exe), list(args))) or 7), \
                mock.patch.object(elevate, "wait_handle", lambda handle, timeout_s: 0), \
                mock.patch.object(winutil, "close_handle", closed.append):
            self.assertEqual(library.apply_nvprofile(self.cfg, alder["runner"], alder["build"])["state"], "set")
        self.assertEqual(started, [("alder.exe", ["nvprofile"])])
        self.assertEqual(closed, [7])

        emitter = events.Emitter()
        out = io.StringIO()
        request = {"runs": [alder["runner"], juniper["runner"]], "preset": "a", "zones": "1", "repeats": 1,
                   "warm": False}
        with core_support.stub_modules(capture=True):
            code = jobs.run_job_blocking(self.cfg, request, emitter, out=out)
        self.assertEqual(code, jobs.EXIT_COMPLETE, out.getvalue()[-4000:])
        job_id = os.listdir(os.path.join(self.work, "jobs"))[0]
        record = jobs.read_record(self.cfg, job_id)
        self.assertEqual([item["status"] for item in record["runs"]], ["complete", "complete"])
        expected = ((alder, "larp-generic", "LARP", "set"), (juniper, "larp-generic", "JUNIPER", "unknown"))
        for item, (added, profile, prefix, nvprofile) in zip(record["runs"], expected):
            with self.subTest(runner=added["runner"]):
                run = runone.read_run(os.path.join(self.work, "runs", item["run_id"]))
                build = library.get_build(self.cfg, added["runner"], added["build"])
                owner = library.get_runner(self.cfg, added["runner"])
                self.assertEqual(run["schema"], "rbench-run-2")
                self.assertEqual((run["runner"]["name"], run["runner"]["display_name"], run["runner"]["profile"],
                                  run["runner"]["prefix"], run["runner"]["nvprofile"]),
                                 (added["runner"], owner["display_name"], profile, prefix, nvprofile))
                self.assertEqual((run["build"]["key"], run["build"]["kind"], run["build"]["exe_sha256"],
                                  run["build"]["label"]),
                                 (added["build"], "picked", build["exe"]["sha256"], build["label"]))
                self.assertEqual(runners.profile_of_run(run), (profile, prefix))
                self.assertEqual(sorted(name for name in run["env"] if name.endswith("_DATA_DIR")),
                                 ["%s_DATA_DIR" % prefix])
                self.assertNotIn("generic_profile", run["flags"])
        self.assertFalse(core_support.lock_exists(self.work))
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [])


class ColdShaderCache(unittest.TestCase):
    """Live: the first flight of a newly added runner waited 715 s for the world while the plan said about 7 minutes
    for the whole run, and then did not count."""

    def setUp(self):
        import tempfile
        self.root = tempfile.mkdtemp(prefix="rbench-test-cold-")
        self.addCleanup(__import__("shutil").rmtree, self.root, True)

    def cold(self, kind="library", fake=False, make=None):
        from types import SimpleNamespace
        from unittest import mock
        from rbench import jobs
        cache = os.path.join(self.root, "cache")
        if make is not None:
            os.makedirs(cache)
            for name in make:
                open(os.path.join(cache, name), "w").close()
        with mock.patch.object(runone, "cache_dir_of", return_value=cache):
            return jobs.cold_cache({"fake": fake}, SimpleNamespace(kind=kind, name="some"))

    def test_no_cache_folder_or_an_empty_one_is_cold(self):
        self.assertTrue(self.cold())
        self.assertTrue(self.cold(make=[]))

    def test_a_filled_cache_is_not(self):
        self.assertFalse(self.cold(make=["pipelines.bin"]))

    def test_only_library_runners_of_a_real_run_are_judged(self):
        self.assertFalse(self.cold(kind="configured"))
        self.assertFalse(self.cold(fake=True))

    def test_the_estimate_allows_for_it(self):
        from rbench import jobs
        self.assertGreaterEqual(jobs.COLD_CACHE_EXTRA_S, 600)


class TheWindowsRoutes(unittest.TestCase):
    """The window's own requests for a job and for the saved defaults, sent through the routes of the local server
    (api.Api.handle) over a settings file in a temporary data folder. Only the command line offers the start as a
    new game, so these routes must refuse its provider and its input before anything is made. The routes' other
    tests are in test_api.py; this one stands here with the rule it proves (Requests above)."""

    def setUp(self):
        from rbench import api, config, hostbridge, tasks
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        environ = {"RBENCH_DATA_ROOT": os.path.join(self.root, "data"),
                   "LOCALAPPDATA": os.path.join(self.root, "profile", "Local"),
                   "APPDATA": os.path.join(self.root, "profile", "Roaming"),
                   "RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "", "RBENCH_FAKE_DISPLAY": ""}
        for name in ("RBENCH_DATA_ROOT", "LOCALAPPDATA", "APPDATA"):
            os.makedirs(environ[name])
        patcher = mock.patch.dict(os.environ, environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("RBENCH_CONFIG", None)
        self.cfg = config.load_config(environ=os.environ)
        self.cfg["fake"] = True
        emitter = events.Emitter()
        registry = tasks.Registry(emitter)
        self.addCleanup(registry.cancel_all, 30)
        self.window = api.Api(self.cfg, emitter=emitter, bridge=hostbridge.ShellBridge(open_things=False),
                              registry=registry)
        self.window.out = io.StringIO()

    def call(self, method, path, body=None):
        response = self.window.handle(method, path, {}, body)
        return response.status, response.data

    def test_only_the_command_line_offers_the_start_as_a_new_game(self):
        from rbench import paths
        job_before = self.call("GET", "/api/jobs/current")
        self.assertEqual(job_before[0], 200)
        for method, path, body in (("POST", "/api/jobs/plan", {"runs": ["alder"], "provider": "virage"}),
                                   ("POST", "/api/jobs/plan", {"runs": ["alder"], "input": "none"}),
                                   ("POST", "/api/jobs", {"runs": ["alder"], "provider": "virage", "input": "none"}),
                                   ("POST", "/api/jobs", {"runs": ["alder"], "input": "none"}),
                                   ("PUT", "/api/settings", {"defaults": {"provider": "virage"}}),
                                   ("PUT", "/api/settings", {"defaults": {"input": "none"}})):
            with self.subTest(path=path, body=body):
                code, data = self.call(method, path, body)
                self.assertEqual(code, 400, data)
                self.assertEqual(set(data), {"error"})
                self.assertEqual(data["error"]["code"], "invalid", data)
                self.assertIsInstance(data["error"]["message"], str)
        # No job was started, no default was saved and no run folder was made.
        self.assertEqual(self.call("GET", "/api/jobs/current"), job_before)
        code, settings = self.call("GET", "/api/settings")
        self.assertEqual((code, settings["defaults"]["provider"], settings["defaults"]["input"]),
                         (200, "shvi", "keys"))
        runs = paths.runs_dir(self.cfg)
        self.assertEqual(os.listdir(runs) if os.path.isdir(runs) else [], [])
        # The same routes take what they always took.
        code, settings = self.call("PUT", "/api/settings", {"defaults": {"provider": "vise", "input": "script"}})
        self.assertEqual((code, settings["defaults"]["provider"], settings["defaults"]["input"]),
                         (200, "vise", "script"))


if __name__ == "__main__":
    unittest.main()
