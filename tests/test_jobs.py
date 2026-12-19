# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""jobs.py: requests, the plan and its estimate, and fake-mode jobs run to the end, stopped and refused."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import threading
import unittest
from unittest import mock

import core_support
from rbench import events, jobs, lock, runone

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
        wanted = jobs.normalize(cfg, {"runs": ["vodka", {"runner": "kovak", "build": None}]})
        self.assertEqual(wanted, {"schema": "rbench-job-1", "runs": [{"runner": "vodka", "build": None},
                                                                     {"runner": "kovak", "build": None}],
                                  "preset": None, "zones": "1,2", "repeats": 2, "warm": False, "order": "grouped",
                                  "provider": "shvi", "input": "keys", "label": "", "kelvaroq_parity": False})
        self.assertEqual(jobs.normalize(self.cfg, {"runs": ["vodka"], "zones": [1, 3]})["zones"], "1,3")
        self.assertEqual(jobs.normalize(self.cfg, {"runs": ["vodka"]})["repeats"], 3)

    def test_the_default_preset_follows_the_settings_then_the_graphics_vendor(self):
        self.assertEqual(jobs.default_preset(dict(self.cfg, defaults={"preset": "b"})), "b")
        with mock.patch.object(jobs.winutil, "gpu_info", create=True, return_value={"vendor": "nvidia"}):
            self.assertEqual(jobs.default_preset(self.cfg), "a")
        with mock.patch.object(jobs.winutil, "gpu_info", create=True, return_value={"vendor": "amd"}):
            self.assertEqual(jobs.default_preset(self.cfg), "b")

    def test_wrong_requests(self):
        cases = [([], "a JSON object"), ({"runs": []}, "at least one runner"), ({"runs": ["vodka"], "colour": 1},
                                                                                  "unknown key"),
                 ({"runs": ["vodka"], "schema": "rbench-job-0"}, "schema"),
                 ({"runs": ["vodka", "vodka"]}, "named twice"), ({"runs": ["vodka"], "repeats": 0}, "repeats"),
                 ({"runs": ["vodka"], "repeats": 21}, "repeats"), ({"runs": ["vodka"], "repeats": True}, "repeats"),
                 ({"runs": ["vodka"], "zones": "1;2"}, "zones"), ({"runs": ["vodka"], "order": "random"}, "order"),
                 ({"runs": ["vodka"], "kelvaroq_parity": True}, "only to a job that contains the launcher runner"),
                 ({"runs": [{"runner": "vodka", "colour": 1}]}, "unknown key"),
                 ({"runs": ["vodka"], "preset": "../a"}, "preset"), ({"runs": ["vodka"] * 13}, "at most 12")]
        for request, words in cases:
            with self.subTest(request=request):
                with self.assertRaises(jobs.UsageError) as caught:
                    jobs.normalize(self.cfg, request)
                self.assertIn(words, str(caught.exception))
        with core_support.stub_modules():
            for request, words in (({"runs": ["no-such-runner"], "preset": "a"}, "unknown runner"),
                                   ({"runs": ["vodka"], "preset": "a", "zones": "9"}, "zone"),
                                   ({"runs": [{"runner": "vodka", "build": "rel-x"}], "preset": "a"}, "no build")):
                with self.subTest(request=request):
                    with self.assertRaises(jobs.UsageError) as caught:
                        jobs.plan(self.cfg, request)
                    self.assertIn(words, str(caught.exception))


class Plans(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)

    def test_three_runners_three_repeats_six_zones_warm(self):
        # Acceptance (WP-A): within 5 % of 9 x 1,145 s plus the first start of each build that never ran.
        request = {"runs": ["vodka", "kovak", "yotikz"], "preset": "a", "zones": "all", "repeats": 3, "warm": True}
        with core_support.stub_modules():
            checked = jobs.plan(self.cfg, request)
        expected = 9 * ROUTE_SIX_ZONES_WARM_S + 3 * jobs.FIRST_START_DEFAULT_S
        self.assertLess(abs(checked["estimate_s"] - expected) / expected, 0.05, (checked["estimate_s"], expected))
        self.assertTrue(checked["ok"], checked["problems"])
        self.assertEqual(len(checked["runs"]), 9)
        self.assertEqual([item["runner"] for item in checked["runs"]], ["vodka", "kovak", "yotikz"] * 3)
        self.assertEqual([item["repeat"] for item in checked["runs"]], [1, 1, 1, 2, 2, 2, 3, 3, 3])
        self.assertEqual([item["first_start"] for item in checked["runs"]], [True] * 3 + [False] * 6)
        self.assertEqual([item["index"] for item in checked["runs"]], list(range(1, 10)))
        self.assertEqual(checked["runs"][0]["zones"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(sum(item["estimate_s"] for item in checked["runs"]), checked["estimate_s"])
        self.assertEqual(checked["schema"], "rbench-plan-1")
        self.assertEqual([entry["runner"] for entry in checked["preflight"]], ["vodka", "kovak", "yotikz"])
        one = checked["runs"][3]["estimate_s"]
        self.assertLess(abs(one - ROUTE_SIX_ZONES_WARM_S) / ROUTE_SIX_ZONES_WARM_S, 0.05, one)

    def test_grouped_order_and_a_build_that_ran_before(self):
        request = {"runs": ["vodka", "kovak"], "preset": "a", "zones": "1", "repeats": 2, "warm": False,
                   "order": "grouped"}
        with core_support.stub_modules(), mock.patch.object(
                jobs, "never_started", side_effect=lambda cfg, definition, provider: definition.name == "kovak"):
            checked = jobs.plan(self.cfg, request, preflight=False)
        self.assertEqual([(item["runner"], item["repeat"], item["first_start"]) for item in checked["runs"]],
                         [("vodka", 1, False), ("vodka", 2, False), ("kovak", 1, True), ("kovak", 2, False)])
        self.assertEqual(checked["preflight"], [])
        lap = jobs.pass_seconds({"zones": [{"duration_s": 60}]}, [1])
        self.assertEqual(lap, 60 + jobs.WARMUP_S + jobs.TELEPORT_S)
        self.assertEqual(checked["runs"][0]["estimate_s"], round(jobs.STARTUP_DEFAULT_S + lap + jobs.ANALYSIS_S))
        self.assertEqual(checked["runs"][2]["estimate_s"] - checked["runs"][3]["estimate_s"],
                         jobs.FIRST_START_DEFAULT_S)

    def test_measured_start_up_times_are_used(self):
        hz = 10000000
        for name, first, seconds in (("20261216T000001Z-vodka-a", True, 200.0), ("20261216T000002Z-vodka-a", False,
                                                                                 45.0)):
            folder = os.path.join(self.work, "runs", name)
            os.makedirs(folder)
            runone.write_run(folder, {"id": name, "runner": {"name": "vodka", "host_first_start": first},
                                      "build": {"key": "fake"}, "flags": [], "qpc_hz": hz,
                                      "timeline_qpc": {"runner_started": 1000, "first_event": 1000 + int(seconds * hz)}})
        self.assertEqual(jobs.measured_startup(self.cfg, "vodka", "fake"), (45.0, 155.0))
        self.assertEqual(jobs.measured_startup(self.cfg, "kovak", "fake"), (None, None))
        with core_support.stub_modules():
            checked = jobs.plan(self.cfg, {"runs": ["vodka"], "preset": "a", "zones": "1", "repeats": 2,
                                           "warm": False}, preflight=False)
        lap = checked["runs"][1]["estimate_s"] - 45 - jobs.ANALYSIS_S
        self.assertEqual(checked["runs"][0]["estimate_s"] - checked["runs"][1]["estimate_s"], 155)
        self.assertEqual(round(lap), round(60 + jobs.WARMUP_S + jobs.TELEPORT_S))

    def test_a_failed_preflight_check_makes_the_plan_not_ok(self):
        failing = [{"id": "game", "state": "fail", "detail": "game_exe is not a file"}]
        with core_support.stub_modules(), mock.patch.object(runone, "preflight", return_value=failing):
            checked = jobs.plan(self.cfg, {"runs": ["vodka"], "preset": "a", "zones": "1", "repeats": 1})
            self.assertFalse(checked["ok"])
            self.assertEqual(checked["problems"], ["vodka: game: game_exe is not a file"])
            emitter = events.Emitter()
            self.assertEqual(jobs.run_job_blocking(self.cfg, {"runs": ["vodka"], "preset": "a", "zones": "1",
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
        request = {"runs": [{"runner": "my-vodka"}, {"runner": "tequila"}], "preset": "a", "zones": "1",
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
        self.assertEqual(kinds[0]["data"]["parity"], None)
        self.assertEqual([item["runner"] for item in kinds[0]["data"]["runs"]],
                         ["my-vodka", "tequila", "my-vodka", "tequila"])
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
            self.assertEqual(record["job"], {"id": job_id, "index": number, "of": 4, "repeat": (number + 1) // 2,
                                             "parity": None})
            self.assertEqual(record["capture"]["backend"], "fake")
        record = jobs.read_record(self.cfg, job_id)
        self.assertEqual(record["status"], "complete")
        self.assertEqual([item["status"] for item in record["runs"]], ["complete"] * 4)
        self.assertEqual([item["run_id"] for item in record["runs"]], runs)
        self.assertEqual(record["request"]["label"], "two by two")
        self.assert_clean()

    def bundled_save(self):
        """A constructed folder in the shape of Kelvaroq's bundled save (only 7952987A: a slot and Player~)."""
        from rbench import save
        folder = os.path.join(self.work, "kelvaroq-install", "save")
        user = os.path.join(folder, "7952987A", *save.CONSTRUCTED_USER)
        save.write_container(os.path.join(user, "SARC0000~0000000000000c01"), "v2", "Bundled - Day 1", 1792000000,
                             b"constructed bundled slot\n" * 10)
        save.write_container(os.path.join(user, "Player~0000000000000c02"), "v4", "Player", 1792000000,
                             b"constructed bundled player\n" * 10)
        return folder

    @staticmethod
    def parity_stubs(detected):
        """Inside stub_modules: the stand-in presets know a-taa1, and the stand-in kelvaroq detects `detected`."""
        presets, kelvaroq = sys.modules["rbench.presets"], sys.modules["rbench.kelvaroq"]
        plain = presets.load_preset
        presets.load_preset = lambda name: dict(plain("a"), name=name) if name == jobs.PARITY_PRESET else plain(name)
        kelvaroq.detect = lambda cfg: dict(detected)

    def test_a_kelvaroq_parity_job_flies_the_bundled_save_in_every_library_run(self):
        # Review contracts-1: the library runs of a parity job copy the snapshot of Kelvaroq's bundled save and
        # record it (save.kind kelvaroq-bundled with its sha256); the settings' save.active stays unchanged.
        from rbench import save
        folder = self.bundled_save()
        request = {"runs": ["kelvaroq", "vodka"], "zones": "6", "repeats": 1, "warm": False,
                   "kelvaroq_parity": True}
        self.assertIsNone(save.active(self.cfg)["save"])
        out = io.StringIO()
        with core_support.stub_modules(capture=True):
            self.parity_stubs({"installed": True, "bundled_save": folder})
            checked = jobs.plan(self.cfg, request)
            self.assertTrue(checked["ok"], checked["problems"])
            parity = checked["parity"]
            self.assertEqual((parity["preset"], parity["save"]), ("a-taa1", "kelvaroq-bundled"))
            self.assertTrue(parity["snapshot"].startswith("kelvaroq-"), parity)
            self.assertEqual(parity["sha256"], save.kelvaroq_snapshot(self.cfg, {"bundled_save": folder})["sha256"])
            self.assertEqual(len(save.list_snapshots(self.cfg, "save")), 1, "imported once, then found again")
            code = jobs.run_job_blocking(self.cfg, request, events.Emitter(), out=out)
        self.assertEqual(code, jobs.EXIT_COMPLETE, out.getvalue()[-4000:])
        self.assertEqual(len(save.list_snapshots(self.cfg, "save")), 1)
        job_id = os.listdir(os.path.join(self.work, "jobs"))[0]
        record = jobs.read_record(self.cfg, job_id)
        vodka = runone.read_run(os.path.join(self.work, "runs", record["runs"][1]["run_id"]))
        self.assertEqual(vodka["runner"]["name"], "vodka")
        self.assertEqual(vodka["job"]["parity"], "kelvaroq")
        self.assertEqual(vodka["preset"]["name"], "a-taa1")
        self.assertEqual((vodka["save"]["kind"], vodka["save"]["snapshot"], vodka["save"]["sha256"]),
                         ("kelvaroq-bundled", parity["snapshot"], parity["sha256"]))
        copied = os.path.join(self.work, "runs", vodka["id"], "data", "7952987A", *save.CONSTRUCTED_USER)
        self.assertEqual(sorted(os.listdir(copied)), ["Player~0000000000000c02", "SARC0000~0000000000000c01"])
        self.assertIsNone(save.active(self.cfg)["save"], "the parity job does not change the active save")
        self.assert_clean()

    def test_a_parity_job_without_kelvaroqs_bundled_save_is_refused(self):
        request = {"runs": ["kelvaroq", "vodka"], "zones": "6", "repeats": 1, "warm": False,
                   "kelvaroq_parity": True}
        for detected, words in (({"installed": True, "bundled_save": None}, "bundled save was not found"),
                                ({"installed": False, "reason": "launcher runner not found (optional)"},
                                 "launcher runner not found (optional)")):
            with self.subTest(detected=detected), core_support.stub_modules(capture=True):
                self.parity_stubs(detected)
                checked = jobs.plan(self.cfg, request)
                self.assertFalse(checked["ok"])
                self.assertIsNone(checked["parity"]["snapshot"])
                self.assertTrue(any(problem.startswith("kelvaroq: parity save: ") and words in problem
                                    for problem in checked["problems"]), checked["problems"])
                emitter = events.Emitter()
                self.assertEqual(jobs.run_job_blocking(self.cfg, request, emitter, out=io.StringIO()),
                                 jobs.EXIT_REFUSED)
        self.assertFalse(os.path.isdir(os.path.join(self.work, "runs")))
        self.assertFalse(os.path.isdir(os.path.join(self.work, "jobs")))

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
        request = {"runs": ["vodka", "kovak"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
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

    def test_start_on_a_thread_current_and_request_stop(self):
        emitter = events.Emitter()
        watcher = emitter.subscribe()
        request = {"runs": ["yotikz"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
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
        held.acquire({"runner": "kovak"})
        self.addCleanup(held.release)
        emitter = events.Emitter()
        with core_support.stub_modules():
            code = jobs.run_job_blocking(self.cfg, {"runs": ["vodka"], "preset": "a", "zones": "1"}, emitter)
        self.assertEqual(code, jobs.EXIT_REFUSED)
        self.assertEqual(emitter.replay(0)[0]["data"]["code"], "busy")
        self.assertFalse(os.path.isdir(os.path.join(self.work, "jobs")))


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

    def test_my_vodka_and_tequila_from_the_library(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pe"))
        import pe_builder
        from rbench import elevate, library, runners, winutil
        pe_builder.install_d3d12_runtime(library.library_dir(self.cfg))
        vodka = self.add(library, pe_builder, "my-vodka", "vodka.exe", "LARP", extra=[b"nvprofile"])
        tequila = self.add(library, pe_builder, "tequila", "tequila.exe", "TEQUILA",
                           build_id=b"TEQUILA-BUILD-ID:dev;")
        # "Apply NVIDIA profile" of the vodka build, with stand-ins for WP-D's elevation: nothing is started. The
        # library calls elevate and winutil through their modules, so the stand-ins replace those functions there.
        started, closed = [], []
        with mock.patch.object(elevate, "run_elevated", lambda exe, args, owner_hwnd=None: started.append(
                    (os.path.basename(exe), list(args))) or 7), \
                mock.patch.object(elevate, "wait_handle", lambda handle, timeout_s: 0), \
                mock.patch.object(winutil, "close_handle", closed.append):
            self.assertEqual(library.apply_nvprofile(self.cfg, vodka["runner"], vodka["build"])["state"], "set")
        self.assertEqual(started, [("vodka.exe", ["nvprofile"])])
        self.assertEqual(closed, [7])

        emitter = events.Emitter()
        out = io.StringIO()
        request = {"runs": [vodka["runner"], tequila["runner"]], "preset": "a", "zones": "1", "repeats": 1,
                   "warm": False}
        with core_support.stub_modules(capture=True):
            code = jobs.run_job_blocking(self.cfg, request, emitter, out=out)
        self.assertEqual(code, jobs.EXIT_COMPLETE, out.getvalue()[-4000:])
        job_id = os.listdir(os.path.join(self.work, "jobs"))[0]
        record = jobs.read_record(self.cfg, job_id)
        self.assertEqual([item["status"] for item in record["runs"]], ["complete", "complete"])
        expected = ((vodka, "vodka", "LARP", "set"), (tequila, "larp-generic", "TEQUILA", "unknown"))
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
                self.assertEqual("generic_profile" in run["flags"], profile == "larp-generic")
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


if __name__ == "__main__":
    unittest.main()
