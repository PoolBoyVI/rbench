# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""api.py: the contract of design 7.3.9 (api.ROUTES equals the design's table, and every row answers its documented
shape in fake mode), the error codes, a job against tasks (409), cancelling a fake download, build and data move.
Everything runs in a temporary data root with constructed runs and runners; LOCALAPPDATA and
APPDATA point into it; no window, Explorer or browser opens (the bridge only records)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import http.client
import io
import json
import shutil
import threading
import time
import types
import unittest
import urllib.parse
from unittest import mock

import core_support
from rbench import api, config, events, hostbridge, jobs, paths, server, tasks

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(TESTS, "fixtures", "pe"))
import pe_builder  # noqa: E402

FIXTURE_RUN_SETS = (os.path.join(TESTS, "fixtures", "compare", "repeats"),
                    os.path.join(TESTS, "fixtures", "compare", "single"),
                    os.path.join(TESTS, "fixtures", "series"))
SERIES_RUN = "20261107T090000Z-alder-a"
ALDER_RUN = "20261102T090000Z-alder-a"
BIRCH_RUN = "20261102T093000Z-birch-a"

# Design 7.3.9, row by row (method, path). api.ROUTES must be exactly this table.
DESIGN_TABLE = [
    ("GET", "/api/state"), ("GET", "/api/setup"), ("POST", "/api/setup/<step>"), ("GET", "/api/readiness"),
    ("GET", "/api/runners"), ("GET", "/api/runners/running"), ("POST", "/api/runners/inspect"), ("POST", "/api/runners"),
    ("GET", "/api/github/releases"), ("POST", "/api/github/source-plan"), ("GET", "/api/lab/builds"),
    ("POST", "/api/runners/<id>/update"),
    ("PUT", "/api/runners/<id>"), ("DELETE", "/api/runners/<id>/builds/<key>"), ("DELETE", "/api/runners/<id>"),
    ("POST", "/api/runners/<id>/open-folder"), ("POST", "/api/runners/<id>/clear-cache"),
    ("POST", "/api/runners/<id>/builds/<key>/nvprofile"), ("POST", "/api/runners/<id>/play"),
    ("GET", "/api/runners/<id>/playthrough"), ("POST", "/api/runners/<id>/playthrough"),
    ("GET", "/api/tasks"), ("POST", "/api/tasks/<id>/cancel"),
    ("GET", "/api/own-settings"), ("POST", "/api/jobs/plan"), ("POST", "/api/jobs"), ("GET", "/api/jobs/current"),
    ("POST", "/api/jobs/current/stop"), ("GET", "/api/timed"), ("POST", "/api/timed"), ("GET", "/api/events"), ("GET", "/api/runs"), ("GET", "/api/runs/<id>"),
    ("GET", "/api/runs/<id>/checks"), ("GET", "/api/runs/<id>/frames"), ("GET", "/api/runs/<id>/histogram"),
    ("GET", "/api/runs/<id>/report.md"), ("GET", "/api/runs/<id>/screenshots/<name>"), ("PUT", "/api/runs/<id>"), ("POST", "/api/runs/<id>/open-folder"),
    ("POST", "/api/runs/<id>/export"), ("POST", "/api/compare"), ("POST", "/api/compare/export"),
    ("GET", "/api/settings"), ("PUT", "/api/settings"), ("POST", "/api/data/move"), ("GET", "/api/runtimes"),
    ("POST", "/api/runtimes/install"), ("POST", "/api/runtimes/verify"), ("GET", "/api/hook"),
    ("POST", "/api/hook/verify"), ("GET", "/api/vise"), ("POST", "/api/vise/install"),
    ("GET", "/api/virage"), ("POST", "/api/virage/install"), ("POST", "/api/virage/check"),
    ("POST", "/api/dialog/file"), ("POST", "/api/dialog/folder"), ("GET", "/api/update"),
    ("POST", "/api/update/install"), ("GET", "/api/capture"), ("POST", "/api/capture/test"),
    ("POST", "/api/capture/cleanup"), ("POST", "/api/logs/open"), ("GET", "/api/diagnostics"),
    ("GET", "/api/about"), ("POST", "/api/about/open"),
]


class FakeTrash:
    """Stands in for the Recycle Bin: moves each item into a folder of the test."""

    def __init__(self, folder):
        self.folder = folder
        self.items = []
        os.makedirs(folder, exist_ok=True)

    def __call__(self, path):
        shutil.move(path, os.path.join(self.folder, "%03d-%s" % (len(self.items), os.path.basename(path))))
        self.items.append(path)
        return True


class Env:
    """A fake-mode app session over a temporary data root: settings.json there, constructed runs, two picked
    runners from constructed programs (never started), a recording bridge."""

    def __init__(self, test):
        self.root = core_support.temp_dir()
        test.addCleanup(core_support.remove_dir, self.root)
        self.work = os.path.join(self.root, "data")
        os.makedirs(self.work)
        environ = {"RBENCH_DATA_ROOT": self.work, "LOCALAPPDATA": os.path.join(self.root, "profile", "Local"),
                   "APPDATA": os.path.join(self.root, "profile", "Roaming"), "RBENCH_FAKE_SPEED": "40",
                   "RBENCH_FAKE_FAIL": "", "RBENCH_FAKE_DISPLAY": "", "RBENCH_FAKE_TASK_S": "0.2"}
        for name in ("LOCALAPPDATA", "APPDATA"):
            os.makedirs(environ[name])
        patcher = mock.patch.dict(os.environ, environ)
        patcher.start()
        test.addCleanup(patcher.stop)
        os.environ.pop("RBENCH_CONFIG", None)
        cfg = config.load_config(environ=os.environ)
        cfg["fake"] = True
        self.cfg = cfg
        from rbench import library
        self.library = library
        self.trash = FakeTrash(os.path.join(self.root, "trash"))
        trash = mock.patch.object(library, "trash", self.trash)
        trash.start()
        test.addCleanup(trash.stop)
        self.export_dir = os.path.join(self.root, "exports")
        os.makedirs(self.export_dir)
        self.bridge = hostbridge.ShellBridge(open_things=False)
        self.bridge.answer("folder", self.export_dir)
        self.emitter = events.Emitter()
        self.registry = tasks.Registry(self.emitter)
        self.api = api.Api(cfg, emitter=self.emitter, bridge=self.bridge, registry=self.registry)
        self.api.out = io.StringIO()
        test.addCleanup(self.registry.cancel_all, 30)

    def copy_runs(self):
        runs = paths.runs_dir(self.cfg)
        os.makedirs(runs, exist_ok=True)
        from rbench import report
        for folder in FIXTURE_RUN_SETS:
            for name in sorted(os.listdir(folder)):
                if os.path.isfile(os.path.join(folder, name, "run.json")):
                    shutil.copytree(os.path.join(folder, name), os.path.join(runs, name))
                    report.write_report(os.path.join(runs, name))
        return runs

    def add_runner(self, folder, exe_name="alder.exe", prefix="LARP", **options):
        exe = pe_builder.write_runner_folder(os.path.join(self.root, "src", folder), exe_name=exe_name,
                                             prefix=prefix, **options)
        return self.library.add_picked(self.cfg, exe), exe

    def call(self, method, path, body=None, query=None):
        response = self.api.handle(method, path, query or {}, body)
        return response.status, response.data, response

    def wait_task(self, task_id, timeout_s=120):
        return self.registry.wait(task_id, timeout_s)


def keys(test, value, *names):
    test.assertIsInstance(value, dict, value)
    missing = [name for name in names if name not in value]
    test.assertEqual(missing, [], "missing keys %s in %s" % (missing, sorted(value)))


def error_code(test, data, code):
    test.assertIsInstance(data, dict)
    test.assertEqual(set(data), {"error"})
    test.assertEqual(data["error"]["code"], code, data)
    test.assertIsInstance(data["error"]["message"], str)


def http_session(url):
    """(connection factory, cookie) after the one-time start address."""
    parts = urllib.parse.urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=30)
    connection.request("GET", "/?" + parts.query)
    response = connection.getresponse()
    response.read()
    cookie = response.getheader("Set-Cookie").split(";")[0]
    connection.close()
    return (lambda: http.client.HTTPConnection(parts.hostname, parts.port, timeout=30)), cookie, parts


class Contract(unittest.TestCase):
    """Every row of 7.3.9, generated from api.ROUTES: no route without a case, no case without a route."""

    def test_routes_equal_the_design_table(self):
        self.assertEqual(api.route_table(), DESIGN_TABLE)
        self.assertEqual(len(set(api.route_table())), len(DESIGN_TABLE))
        for method, pattern, name in api.ROUTES:
            self.assertTrue(callable(getattr(api.Api, name)), name)

    def test_every_route_answers_its_documented_shape(self):
        env = Env(self)
        env.copy_runs()
        added, exe = env.add_runner("my-alder")
        self.runner, self.build = added["runner"], added["build"]
        spare, _ = env.add_runner("tequila", exe_name="tequila.exe", prefix="TEQUILA",
                                  build_id=b"TEQUILA-BUILD-ID:dev;")
        self.spare, self.spare_build = spare["runner"], spare["build"]
        # The spare runner's record says it came from a release (constructed), so that its update is a download.
        record_path = os.path.join(env.library.runner_dir(env.cfg, self.spare), "runner.json")
        with open(record_path, encoding="utf-8") as handle:
            record = json.load(handle)
        record["source"] = {"kind": "release", "repo": "example/tequila"}
        with open(record_path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        self.env, self.exe = env, exe
        done = set()
        for method, pattern, name in api.ROUTES:
            case = getattr(self, "case_" + name, None)
            with self.subTest(route="%s %s" % (method, pattern)):
                self.assertIsNotNone(case, "no contract case for %s %s" % (method, pattern))
                case()
                done.add(name)
        self.assertEqual(done, {name for _method, _pattern, name in api.ROUTES})
        self.assertEqual(env.registry.running(), [], "every task of the contract has ended")

    # ------------------------------------------------------------ the cases, one per route (ROUTES order)

    def ok(self, method, path, body=None, query=None, status=200):
        code, data, response = self.env.call(method, path, body, query)
        self.assertEqual(code, status, data)
        return data

    def task_ends(self, data, status="ok"):
        keys(self, data, "task")
        snapshot = self.env.wait_task(data["task"])
        self.assertEqual(snapshot["status"], status, snapshot)
        return snapshot

    def case_state(self):
        data = self.ok("GET", "/api/state")
        keys(self, data, "version", "setup_done", "busy", "update", "capture", "gpu", "paths")
        keys(self, data["capture"], "backend", "ready")
        keys(self, data["gpu"], "vendor", "name", "verified")
        keys(self, data["paths"], "ok", "problems")
        self.assertIsNone(data["busy"])
        self.assertEqual(data["capture"]["backend"], "fake")

    def case_setup_steps(self):
        data = self.ok("GET", "/api/setup")
        keys(self, data, "steps")
        self.assertEqual([step["id"] for step in data["steps"]], ["welcome", "game", "runtimes", "capture",
                                                                   "runner", "profile", "save", "flight_check",
                                                                   "done"])
        for step in data["steps"]:
            keys(self, step, "id", "title", "state", "detail")

    def case_setup_act(self):
        data = self.ok("POST", "/api/setup/welcome", {"action": "check_paths"})
        keys(self, data, "ok", "folders", "proposal")
        code, data, _ = self.env.call("POST", "/api/setup/welcome", {"action": "choose_data_dir",
                                                                     "path": "C:\\some folder\\rbench"})
        self.assertEqual(code, 400)
        error_code(self, data, "invalid")
        self.assertEqual(self.env.call("POST", "/api/setup/nothing", {})[0], 404)

    def case_readiness(self):
        data = self.ok("GET", "/api/readiness")
        keys(self, data, "items")
        self.assertEqual([item["id"] for item in data["items"]], ["data_folder", "game", "gpu", "runtimes", "hook",
                                                                   "capture", "profile", "save"])
        for item in data["items"]:
            keys(self, item, "id", "title", "state", "detail")
        # Home and Setup agree: what Home calls not needed in fake mode is optional in the setup, not to do.
        items = {item["id"]: item for item in data["items"]}
        steps = {step["id"]: step for step in self.ok("GET", "/api/setup")["steps"]}
        for what in ("profile", "save"):
            self.assertEqual((items[what]["state"], steps[what]["state"]), ("info", "optional"), what)
            self.assertFalse(steps[what]["required"])

    def case_runners_list(self):
        data = self.ok("GET", "/api/runners")
        self.assertIsInstance(data, list)
        by_id = {item["id"]: item for item in data}
        for item in data:
            keys(self, item, "id", "display_name", "kind", "profile", "color", "source", "builds", "default_build",
                 "update", "cache_bytes", "nvprofile")
            for build in item["builds"]:
                keys(self, build, "key", "label", "exe_sha256", "added_utc")
        self.assertEqual(by_id[self.runner]["kind"], "library")
        self.assertEqual(by_id[self.runner]["builds"][0]["key"], self.build)
        self.assertEqual(by_id["alder"]["kind"], "fake")

    def case_runners_running(self):
        data = self.ok("GET", "/api/runners/running")
        keys(self, data, "programs", "fake")
        self.assertTrue(data["programs"])
        keys(self, data["programs"][0], "pid", "exe", "front", "path", "runner")

    def case_runners_inspect(self):
        data = self.ok("POST", "/api/runners/inspect", {"path": self.exe})
        keys(self, data, "ok")
        self.assertTrue(data["ok"])
        self.assertEqual(self.env.call("POST", "/api/runners/inspect", {"path": "relative.exe"})[0], 400)

    def case_runners_add(self):
        again = pe_builder.write_runner_folder(os.path.join(self.env.root, "src", "birch-fork"),
                                               exe_name="birch.exe", prefix="LARP")
        snapshot = self.task_ends(self.ok("POST", "/api/runners", {"kind": "picked", "path": again,
                                                                    "display_name": "birch fork"}))
        self.assertEqual(snapshot["kind"], "unpack")
        self.assertTrue(snapshot["result"]["runner"])
        release = self.task_ends(self.ok("POST", "/api/runners", {"kind": "release", "repo": "example/runner",
                                                                   "tag": "v1.2.0"}))
        self.assertTrue(release["result"]["simulated"])
        plan = self.ok("POST", "/api/github/source-plan", {"repo": "example/runner"})
        built = self.task_ends(self.ok("POST", "/api/runners", {"kind": "source", "plan": plan}))
        self.assertEqual(built["kind"], "build")
        self.assertEqual(self.env.call("POST", "/api/runners", {"kind": "copied"})[0], 400)

    def case_github_releases(self):
        data = self.ok("GET", "/api/github/releases", query={"repo": ["example/runner"], "pre": ["0"]})
        keys(self, data, "repo_info", "releases")
        self.assertTrue(data["releases"])
        for release in data["releases"]:
            keys(self, release, "tag", "date", "prerelease", "asset")
            keys(self, release["asset"], "name", "size", "checks")
            self.assertFalse(release["prerelease"])
        with_pre = self.ok("GET", "/api/github/releases", query={"repo": ["example/runner"], "pre": ["1"]})
        self.assertTrue(any(release["prerelease"] for release in with_pre["releases"]))
        # Fake mode shows the page's other cases too: builds to pick from, and a release with a reason.
        choices = [release for release in with_pre["releases"] if release["choices"]]
        self.assertTrue(choices and choices[0]["asset"] is None)
        for choice in choices[0]["choices"]:
            keys(self, choice, "name", "size", "checks")
        self.assertTrue(any(release["reason"] and release["asset"] is None for release in with_pre["releases"]))
        self.assertEqual(self.env.call("GET", "/api/github/releases", query={"repo": ["not a repo"]})[0], 400)

    def case_lab_builds(self):
        data = self.ok("GET", "/api/lab/builds")
        keys(self, data, "site", "source", "title", "fetched_utc", "updated_utc", "builds", "problem", "kept_s", "fake")
        self.assertTrue(data["fake"])
        for build in data["builds"]:
            keys(self, build, "id", "name", "repo", "address", "page", "score", "reached", "playable", "fps",
                 "testers", "reports", "wanted", "crashes_per_hour", "under_review", "windows_reports", "yours")

    def case_github_source_plan(self):
        data = self.ok("POST", "/api/github/source-plan", {"repo": "example/runner", "ref": "v1.2.0"})
        keys(self, data, "repo", "ref", "commit", "key", "commands", "ready", "notice", "env")
        self.assertEqual(data["ref"], "v1.2.0")
        # The shape of source_build.plan: commands as {step, argv, cwd, network, text}.
        for command in data["commands"]:
            keys(self, command, "step", "argv", "cwd", "network", "text")
            self.assertEqual(command["text"], " ".join(command["argv"]))
        self.assertIn("crates.io", data["notice"])
        self.assertEqual(data["env"]["RUSTUP_AUTO_INSTALL"], "0")

    def case_runner_update(self):
        snapshot = self.task_ends(self.ok("POST", "/api/runners/%s/update" % self.spare, {"kind": "release"}))
        self.assertEqual((snapshot["kind"], snapshot["runner"]), ("download", self.spare))
        code, data, _ = self.env.call("POST", "/api/runners/%s/update" % self.runner, {"kind": "release"})
        self.assertEqual(code, 403, data)
        error_code(self, data, "refused")
        self.assertEqual(self.env.call("POST", "/api/runners/no-such/update", {"kind": "release"})[0], 404)

    def case_runner_put(self):
        data = self.ok("PUT", "/api/runners/%s" % self.runner, {"display_name": "Alder (mine)"})
        keys(self, data, "id", "display_name", "builds", "default_build")
        self.assertEqual(data["display_name"], "Alder (mine)")
        self.assertEqual(self.env.call("PUT", "/api/runners/%s" % self.runner, {"display_name": 3})[0], 400)

    def case_runner_remove_build(self):
        self.assertEqual(self.ok("DELETE", "/api/runners/%s/builds/%s" % (self.spare, self.spare_build)), {})
        self.assertEqual(self.env.call("DELETE", "/api/runners/%s/builds/%s" % (self.spare, self.spare_build))[0],
                         404)

    def case_runner_remove(self):
        self.assertEqual(self.ok("DELETE", "/api/runners/%s" % self.spare), {})
        self.assertNotIn(self.spare, [item["id"] for item in self.ok("GET", "/api/runners")])
        self.assertEqual(self.env.call("DELETE", "/api/runners/%s" % self.spare)[0], 404)

    def case_runner_open_folder(self):
        self.assertEqual(self.ok("POST", "/api/runners/%s/open-folder" % self.runner), {})
        self.assertEqual(self.env.bridge.calls[-1], ("open_path", self.env.library.runner_dir(self.env.cfg,
                                                                                               self.runner)))

    def case_runner_clear_cache(self):
        data = self.ok("POST", "/api/runners/%s/clear-cache" % self.runner)
        self.assertEqual(set(data), {"bytes_freed"})

    def case_runner_nvprofile(self):
        data = self.ok("POST", "/api/runners/%s/builds/%s/nvprofile" % (self.runner, self.build))
        keys(self, data, "code", "text")
        self.assertEqual(self.env.call("POST", "/api/runners/%s/builds/none/nvprofile" % self.runner)[0], 404)

    def case_runner_play(self):
        data = self.ok("POST", "/api/runners/alder/play", {"build": None, "purpose": "profile", "data_dir": None})
        snapshot = self.task_ends(data)
        self.assertEqual(snapshot["kind"], "play")
        self.assertEqual(snapshot["result"]["play"]["purpose"], "profile")
        self.assertEqual(self.env.call("POST", "/api/runners/alder/play", {"purpose": "race"})[0], 400)
        # Where the play starts: a new game, the benchmark save, or a save from a folder (a full path).
        for bad in ("somewhere", {"folder": "relative"}, 7):
            self.assertEqual(self.env.call("POST", "/api/runners/alder/play", {"start": bad})[0], 400, bad)
        self.assertEqual(self.env.call("POST", "/api/runners/alder/play",
                                       {"start": "benchmark", "data_dir": self.env.root})[0], 400)

    def case_runner_playthrough(self):
        data = self.ok("GET", "/api/runners/alder/playthrough")
        keys(self, data, "exists", "folder", "newest", "backups", "sources")
        self.assertEqual(self.env.call("GET", "/api/runners/none/playthrough")[0], 404)

    def case_runner_playthrough_act(self):
        path = "/api/runners/alder/playthrough"
        for bad in ({}, {"action": "erase"}, {"action": "play", "start": {"folder": "relative"}},
                    {"action": "restore", "backup": "..\\x"}):
            self.assertEqual(self.env.call("POST", path, bad)[0], 400, bad)
        first = self.env.call("GET", path)[1]
        if not (first.get("data") or first).get("exists"):
            self.assertEqual(self.env.call("POST", path, {"action": "play"})[0], 404)      # nothing chosen yet
            self.task_ends(self.ok("POST", path, {"action": "play", "start": "new"}))
        self.assertTrue(self.ok("GET", path)["exists"])
        self.assertNotEqual(self.env.call("POST", path, {"action": "play", "start": "new"})[0], 200)   # never replaced
        self.assertEqual(self.task_ends(self.ok("POST", path, {"action": "play"}))["status"], "ok")

    def case_tasks_list(self):
        data = self.ok("GET", "/api/tasks")
        self.assertIsInstance(data, list)
        self.assertTrue(data)
        for item in data:
            keys(self, item, "id", "kind", "runner", "status", "progress")

    def case_task_cancel(self):
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_TASK_S": "60"}):
            started = self.ok("POST", "/api/vise/install")
        data = self.ok("POST", "/api/tasks/%s/cancel" % started["task"])
        keys(self, data, "cancelled")
        self.assertTrue(data["cancelled"])
        self.assertEqual(self.env.wait_task(started["task"])["status"], "cancelled")
        self.assertFalse(self.ok("POST", "/api/tasks/%s/cancel" % started["task"])["cancelled"])
        self.assertEqual(self.env.call("POST", "/api/tasks/T000000000000/cancel")[0], 404)

    def case_timed_targets(self):
        data = self.ok("GET", "/api/timed")
        keys(self, data, "targets", "scenes", "seconds", "countdown", "scene_max_chars", "fake")
        self.assertTrue(data["targets"])
        for item in data["targets"]:
            keys(self, item, "pid", "exe", "front", "everyday")
        keys(self, data["seconds"], "default", "min", "max")
        standard = data["standards"][0]
        keys(self, standard, "name", "title", "rule", "upscalers", "min_seconds", "default_seconds")
        self.assertEqual(standard["name"], "portwatch-lab")
        self.assertEqual((data["seconds"]["default"], data["countdown"]["default"]), (60, 10))

    def case_timed_start(self):
        target = self.ok("GET", "/api/timed")["targets"][0]
        data = self.ok("POST", "/api/timed", {"pid": target["pid"], "process": target["exe"], "scene": " Beach ",
                                              "seconds": 20, "countdown": 3, "label": "contract"})
        keys(self, data, "task", "runner", "process", "scene", "seconds", "countdown")
        self.assertEqual((data["scene"], data["seconds"], data["countdown"]), ("Beach", 20, 3))
        # One at a time: a second timed run, and a job, wait for it.
        self.assertEqual(self.env.call("POST", "/api/timed", {"process": target["exe"], "scene": "Beach"})[0], 409)
        snapshot = self.task_ends(data)
        self.assertEqual(snapshot["kind"], "timed")
        result = snapshot["result"]
        keys(self, result, "run", "status", "verdict", "fps")
        self.assertEqual(result["status"], "complete")
        detail = self.ok("GET", "/api/runs/%s" % result["run"])
        self.assertEqual((detail["summary"]["mode"], detail["summary"]["scene"]), ("timed", "Beach"))
        listed = [row for row in self.ok("GET", "/api/runs") if row["id"] == result["run"]]
        self.assertEqual(len(listed), 1)
        keys(self, detail["timed"], "smoothness", "memory", "stutter_rule", "problem")
        keys(self, detail["lab"], "title", "standard", "rule", "numbers", "usable", "problems", "notes", "log_name", "seen")
        # The frame-time log for the Lab's form, and a run to its standard.
        saved = self.ok("POST", "/api/runs/%s/export" % result["run"], {"fmt": "lab"})
        self.assertTrue(saved["path"].endswith("-lab-frames.csv"), saved)
        self.assertTrue(os.path.isfile(saved["path"]))
        self.assertEqual(self.env.call("POST", "/api/runs/%s/export" % ALDER_RUN, {"fmt": "xlsx"})[0], 400)
        again = self.ok("POST", "/api/timed", {"process": target["exe"], "scene": "Beach", "countdown": 3,
                                               "standard": "portwatch-lab", "upscaler": "dlss"})
        self.assertEqual((again["standard"], again["seconds"]), ("portwatch-lab", 120))
        second = self.task_ends(again)["result"]
        self.assertEqual(self.ok("GET", "/api/runs/%s" % second["run"])["summary"]["standard"], "portwatch-lab")
        self.assertEqual(self.env.call("POST", "/api/timed", {"process": target["exe"], "scene": "Beach",
                                                              "standard": "portwatch-lab"})[0], 400)
        for body, status in (({"process": target["exe"], "scene": ""}, 400),
                             ({"process": "not-running.exe", "scene": "Beach"}, 404),
                             ({"process": target["exe"], "scene": "Beach", "seconds": 5}, 400),
                             ({"scene": "Beach"}, 400)):
            code, answer, _ = self.env.call("POST", "/api/timed", body)
            self.assertEqual(code, status, answer)

    def case_own_settings(self):
        self.assertIsInstance(self.ok("GET", "/api/own-settings")["runners"], list)
        self.assertEqual(self.env.call("POST", "/api/jobs/plan", {"runs": ["alder"], "settings_from": "birch"})[0], 400)

    def case_jobs_plan(self):
        data = self.ok("POST", "/api/jobs/plan", {"runs": ["alder"], "preset": "a", "zones": "1"})
        keys(self, data, "schema", "request", "runs")
        self.assertEqual(data["schema"], "rbench-plan-1")
        code, data, _ = self.env.call("POST", "/api/jobs/plan", {"runs": []})
        self.assertEqual(code, 400)
        error_code(self, data, "invalid")

    def case_jobs_start(self):
        watcher = self.env.emitter.subscribe()
        self.addCleanup(self.env.emitter.unsubscribe, watcher)
        request = {"runs": ["birch"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
        with core_support.stub_modules(capture=True):
            data = self.ok("POST", "/api/jobs", request)
            self.assertEqual(set(data), {"job"})
            try:
                while watcher.get(timeout=120)["type"] != "runner_started":
                    pass
                code, busy, _ = self.env.call("POST", "/api/jobs", request)
                self.assertEqual(code, 409)
                error_code(self, busy, "busy")
                current = self.ok("GET", "/api/jobs/current")
                keys(self, current, "job", "status", "plan", "index", "of", "run", "estimate_left_s")
                self.assertEqual((current["job"], current["status"]), (data["job"], "running"))
                self.assertEqual(self.ok("GET", "/api/state")["busy"]["job"], data["job"])
                stopped = self.ok("POST", "/api/jobs/current/stop", {"force": True})
                self.assertEqual(stopped, {"stopping": True, "job": data["job"], "force": True})
            finally:
                jobs.request_stop(self.env.cfg, force=True)
                self.assertTrue(jobs.wait(120))
        self.job = data["job"]

    def case_jobs_current(self):
        data = self.ok("GET", "/api/jobs/current")
        self.assertEqual((data["job"], data["status"]), (self.job, "stopped"))

    def case_jobs_stop(self):
        pass                                        # answered during the job (case_jobs_start)

    def case_events(self):
        httpd = server.AppServer(self.env.api, web_dir=None, log_dir=os.path.join(self.env.root, "logs"),
                                 heartbeat_s=0.5, poll_s=0.1)
        url = httpd.start()
        self.addCleanup(httpd.stop)
        connect, cookie, _parts = http_session(url)
        last = self.env.emitter.seq
        self.env.emitter.emit("stage", text="after the last event the page saw")
        connection = connect()
        connection.request("GET", "/api/events", headers={"Cookie": cookie, "Last-Event-ID": str(last)})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertTrue(response.getheader("Content-Type").startswith("text/event-stream"))
        lines = []
        while "" not in lines[1:] or not any(line.startswith("data:") for line in lines):
            lines.append(response.fp.readline().decode("utf-8").rstrip("\n"))
        connection.close()
        record = {line.split(":", 1)[0]: line.split(":", 1)[1].strip() for line in lines if ":" in line
                  and not line.startswith(":")}
        self.assertEqual(record["id"], str(last + 1))
        self.assertEqual(record["event"], "stage")
        envelope = json.loads(record["data"])
        keys(self, envelope, "v", "seq", "utc", "t", "job", "run", "type", "data")
        httpd.stop()

    def case_runs_list(self):
        data = self.ok("GET", "/api/runs")
        self.assertIsInstance(data, list)
        self.assertIn(ALDER_RUN, [row["id"] for row in data])
        for row in data:
            keys(self, row, "id", "runner", "verdict", "label", "created_utc")
        only = self.ok("GET", "/api/runs", query={"runner": ["birch"], "limit": ["2"]})
        self.assertEqual(len(only), 2)
        self.assertEqual({row["runner"] for row in only}, {"birch"})
        self.assertEqual(self.env.call("GET", "/api/runs", query={"limit": ["many"]})[0], 400)

    def case_run_detail(self):
        data = self.ok("GET", "/api/runs/%s" % ALDER_RUN)
        keys(self, data, "schema", "summary")
        self.assertEqual(data["summary"]["id"], ALDER_RUN)
        for wrong in ("20991231T000000Z-none-a", "..", "a%5C..%5Cb"):
            self.assertEqual(self.env.call("GET", "/api/runs/%s" % wrong)[0], 404, wrong)

    def case_run_checks(self):
        data = self.ok("GET", "/api/runs/%s/checks" % ALDER_RUN)
        keys(self, data, "verdict")

    def case_run_frames(self):
        data = self.ok("GET", "/api/runs/%s/frames" % SERIES_RUN, query={"zone": ["1"], "buckets": ["100"]})
        keys(self, data, "schema", "zone", "buckets", "frames")
        self.assertEqual(data["schema"], "rbench-frames-1")
        self.assertEqual(self.env.call("GET", "/api/runs/%s/frames" % SERIES_RUN)[0], 400)

    def case_run_histogram(self):
        data = self.ok("GET", "/api/runs/%s/histogram" % SERIES_RUN, query={"bin_ms": ["2"]})
        keys(self, data, "schema", "bin_ms", "counts")
        self.assertEqual(data["schema"], "rbench-histogram-1")

    def case_run_report(self):
        code, text, response = self.env.call("GET", "/api/runs/%s/report.md" % ALDER_RUN)
        self.assertEqual(code, 200)
        self.assertTrue(response.content_type.startswith("text/markdown"))
        self.assertIn(ALDER_RUN, text)

    def case_run_screenshot(self):
        path = "/api/runs/%s/screenshots/" % ALDER_RUN
        self.assertEqual(self.env.call("GET", path + "z1-25.jpg")[0], 404)
        folder = os.path.join(paths.runs_dir(self.env.cfg), ALDER_RUN, "screenshots")
        os.makedirs(folder)
        with open(os.path.join(folder, "z1-25.jpg"), "wb") as handle:
            handle.write(b"\xff\xd8picture")
        served = self.env.api.handle("GET", path + "z1-25.jpg")
        self.assertEqual((served.status, served.content_type, served.payload()), (200, "image/jpeg", b"\xff\xd8picture"))
        for other in ("run.json", "..%2Frun.json", "z1-50.jpg"):
            self.assertEqual(self.env.call("GET", path + other)[0], 404, other)

    def case_run_label(self):
        data = self.ok("PUT", "/api/runs/%s" % ALDER_RUN, {"label": "before the driver update"})
        self.assertIn("before the driver update", json.dumps(data))
        self.assertEqual(self.env.call("PUT", "/api/runs/%s" % ALDER_RUN, {})[0], 400)

    def case_run_open_folder(self):
        self.assertEqual(self.ok("POST", "/api/runs/%s/open-folder" % ALDER_RUN), {})
        self.assertEqual(self.env.bridge.calls[-1][0], "open_path")

    def case_run_export(self):
        data = self.ok("POST", "/api/runs/%s/export" % ALDER_RUN, {"fmt": "csv"})
        self.assertEqual(set(data), {"path"})
        self.assertTrue(os.path.isfile(data["path"]))
        self.assertTrue(data["path"].startswith(self.env.export_dir))
        self.env.bridge.answer("folder", None)
        try:
            self.assertEqual(self.ok("POST", "/api/runs/%s/export" % ALDER_RUN, {"fmt": "md"}), {"path": None})
        finally:
            self.env.bridge.answer("folder", self.env.export_dir)
        self.assertEqual(self.env.call("POST", "/api/runs/%s/export" % ALDER_RUN, {"fmt": "pdf"})[0], 400)

    def case_compare(self):
        data = self.ok("POST", "/api/compare", {"runs": [ALDER_RUN, BIRCH_RUN], "include_invalid": False})
        keys(self, data, "schema", "runs")
        self.assertEqual(data["schema"], "rbench-compare-1")
        latest = self.ok("POST", "/api/compare", {})
        self.assertTrue(latest["picked"])

    def case_compare_export(self):
        data = self.ok("POST", "/api/compare/export", {"runs": [ALDER_RUN, BIRCH_RUN], "include_invalid": False,
                                                       "fmt": "md"})
        self.assertTrue(os.path.isfile(data["path"]))

    def case_settings_get(self):
        data = self.ok("GET", "/api/settings")
        keys(self, data, "schema", "setup_done", "defaults", "updates", "capture")

    def case_settings_put(self):
        data = self.ok("PUT", "/api/settings", {"updates": {"check": False}})
        self.assertFalse(data["updates"]["check"])
        with open(os.path.join(self.env.work, "settings.json"), encoding="utf-8") as handle:
            self.assertFalse(json.load(handle)["updates"]["check"])
        code, refused, _ = self.env.call("PUT", "/api/settings", {"runs_dir": self.env.root})
        self.assertEqual(code, 403)
        error_code(self, refused, "refused")
        self.assertEqual(self.env.call("PUT", "/api/settings", {"colour": "red"})[0], 400)

    def case_data_move(self):
        dest = os.path.join(self.env.root, "moved-runs")
        snapshot = self.task_ends(self.ok("POST", "/api/data/move", {"what": "runs", "dest": dest}))
        self.assertEqual(snapshot["kind"], "move")
        self.assertEqual(os.path.normcase(paths.runs_dir(self.env.cfg)), os.path.normcase(dest))
        self.assertIn(ALDER_RUN, [row["id"] for row in self.ok("GET", "/api/runs")])
        self.assertEqual(self.env.call("POST", "/api/data/move", {"what": "everything"})[0], 400)

    def case_runtimes_status(self):
        data = self.ok("GET", "/api/runtimes")
        self.assertIn("d3d12", data)
        keys(self, data["d3d12"], "needed", "installed", "verified", "version")

    def case_runtimes_install(self):
        snapshot = self.task_ends(self.ok("POST", "/api/runtimes/install", {"names": ["d3d12"]}))
        self.assertEqual(snapshot["kind"], "runtimes")

    def case_runtimes_verify(self):
        self.assertIsInstance(self.ok("POST", "/api/runtimes/verify"), dict)

    def case_hook(self):
        keys(self, self.ok("GET", "/api/hook"), "ok", "problems")

    def case_hook_verify(self):
        keys(self, self.ok("POST", "/api/hook/verify"), "ok", "problems")

    def case_vise(self):
        keys(self, self.ok("GET", "/api/vise"), "installed", "verified", "version")

    def case_vise_install(self):
        self.assertEqual(self.task_ends(self.ok("POST", "/api/vise/install"))["kind"], "vise")

    def case_virage(self):
        data = self.ok("GET", "/api/virage")
        keys(self, data, "available", "installed", "verified", "version", "dir", "files", "problems", "licence")
        self.assertFalse(data["installed"])

    def case_virage_install(self):
        self.assertEqual(self.task_ends(self.ok("POST", "/api/virage/install"))["kind"], "download")
        self.assertFalse(self.ok("GET", "/api/virage")["installed"])        # fake mode downloads nothing

    def case_virage_check(self):
        data = self.ok("POST", "/api/virage/check")
        keys(self, data, "ok", "verified", "still_there", "loaded", "simulated", "text")
        self.assertTrue(data["simulated"])

    def case_dialog_file(self):
        self.assertEqual(self.ok("POST", "/api/dialog/file", {"purpose": "runner_exe"})["path"], None)
        self.env.bridge.answer("file", self.exe)
        self.assertEqual(self.ok("POST", "/api/dialog/file", {"purpose": "game_exe"})["path"], self.exe)
        self.assertEqual(self.env.call("POST", "/api/dialog/file", {"purpose": "anything"})[0], 400)

    def case_dialog_folder(self):
        self.assertEqual(self.ok("POST", "/api/dialog/folder", {"purpose": "data_dir"})["path"],
                         self.env.export_dir)

    def case_update(self):
        keys(self, self.ok("GET", "/api/update"), "available", "version", "notes_url", "installer", "in_app")

    def case_update_install(self):
        code, data, _ = self.env.call("POST", "/api/update/install")
        self.assertEqual(code, 409)
        error_code(self, data, "refused")

    def case_capture_status(self):
        keys(self, self.ok("GET", "/api/capture"), "backend", "ready", "detail", "leftover_session")

    def case_capture_test(self):
        data = self.ok("POST", "/api/capture/test")
        keys(self, data, "backend", "ok", "hello", "cleanup", "detail")
        self.assertTrue(data["ok"])

    def case_capture_cleanup(self):
        keys(self, self.ok("POST", "/api/capture/cleanup"), "backend", "ok", "found", "detail")

    def case_logs_open(self):
        self.assertEqual(self.ok("POST", "/api/logs/open"), {})
        self.assertEqual(self.env.bridge.calls[-1], ("open_path", paths.logs_dir(self.env.cfg)))

    def case_diagnostics(self):
        data = self.ok("GET", "/api/diagnostics")
        self.assertEqual(set(data), {"text"})
        self.assertIn("rbench", data["text"])

    def case_about(self):
        data = self.ok("GET", "/api/about")
        keys(self, data, "version", "components", "licence", "build")
        keys(self, data["build"], "commit", "release")          # tells two builds of one version apart
        self.assertEqual(data["licence"], "GPL-3.0-or-later")
        for item in data["components"]:
            keys(self, item, "component", "version", "licence")

    def case_about_open(self):
        self.assertEqual(self.ok("POST", "/api/about/open", {"doc": "licence"}), {})
        self.assertEqual(self.env.bridge.calls[-1], ("open_path", os.path.join(paths.app_root(), "LICENSE")))
        self.assertEqual(self.env.call("POST", "/api/about/open", {"doc": "eula"})[0], 400)


class Errors(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)

    def test_unknown_routes_and_methods(self):
        code, data, _ = self.env.call("GET", "/api/nothing")
        self.assertEqual(code, 404)
        error_code(self, data, "not_found")
        code, data, response = self.env.call("DELETE", "/api/state")
        self.assertEqual(code, 405)
        self.assertEqual(response.headers["Allow"], "GET")
        code, data, _ = self.env.call("POST", "/api/jobs/plan", ["not", "an", "object"])
        self.assertEqual(code, 400)

    def test_the_engine_errors_map_to_the_codes_of_the_table(self):
        from rbench import capture, github, library, report, series
        cases = [(library.LibraryError("x"), 400, "invalid"), (library.Refused("x"), 403, "refused"),
                 (library.Busy("x"), 409, "busy"), (library.UnknownRunner("no runner"), 404, "not_found"),
                 (jobs.UsageError("x"), 400, "invalid"), (jobs.Busy("x"), 409, "busy"),
                 (capture.ElevationDeclined("x"), 403, "elevation_declined"),
                 (config.ConfigError("x"), 400, "invalid"), (report.LabelError("x"), 400, "invalid"),
                 (series.SeriesError("x"), 404, "not_found"), (github.BadRepo("x"), 400, "invalid"),
                 (KeyError("no build"), 404, "not_found"), (ZeroDivisionError("x"), 500, "internal")]
        for error, status, code in cases:
            with self.subTest(error=type(error).__name__):
                found = api.translate(error)
                self.assertEqual((found.status, found.code), (status, code))
        refused = api.translate(jobs.Refused("preflight failed", {"ok": False}))
        self.assertEqual((refused.status, refused.body()["error"]["plan"]), (403, {"ok": False}))
        ambiguous = api.translate(library.Ambiguous("which one", ["a.exe", "b.exe"]))
        self.assertEqual(ambiguous.body()["error"]["choices"], ["a.exe", "b.exe"])

    def test_an_internal_error_is_an_answer_and_is_logged(self):
        logged = []
        self.env.api.on_internal = lambda method, path, error: logged.append((method, path, type(error).__name__))
        with mock.patch.object(api.Api, "tasks_list", side_effect=ZeroDivisionError("boom")):
            code, data, _ = self.env.call("GET", "/api/tasks")
        self.assertEqual(code, 500)
        error_code(self, data, "internal")
        self.assertEqual(logged, [("GET", "/api/tasks", "ZeroDivisionError")])

    def test_old_form_configuration_settings_are_refused(self):
        self.env.cfg["_settings_path"] = None
        code, data, _ = self.env.call("PUT", "/api/settings", {"updates": {"check": False}})
        self.assertEqual(code, 403)
        error_code(self, data, "refused")


class Virage(unittest.TestCase):
    """VIrage's flight file through the API: its status, its download as a task, the load check. Nothing is
    downloaded and no program is started: the module's functions are replaced where they would."""

    def setUp(self):
        self.env = Env(self)

    def real(self):
        """The session outside fake mode, where the routes call the module itself."""
        return mock.patch.object(self.env.api, "cfg", dict(self.env.cfg, fake=False))

    def test_status_reads_only_and_names_the_pinned_release(self):
        from rbench import pins, virage
        code, data, _ = self.env.call("GET", "/api/virage")
        self.assertEqual(code, 200, data)
        pinned = pins.read(os.path.join(paths.app_root(), "packaging", "pins.json"))["virage"]
        self.assertEqual((data["available"], data["installed"], data["verified"], data["version"]),
                         (True, False, False, pinned["version"]))
        self.assertEqual(data["dir"], os.path.join(paths.vendor_dir(self.env.cfg), "virage", pinned["version"]))
        self.assertEqual(data["licence"], pinned["licence"])
        self.assertFalse(os.path.exists(os.path.join(paths.vendor_dir(self.env.cfg), "virage")))
        with mock.patch.object(virage, "pin", side_effect=virage.VirageError("constructed: no release")):
            code, data, _ = self.env.call("GET", "/api/virage")
        self.assertEqual((code, data["available"], data["problems"]), (200, False, ["constructed: no release"]))

    def test_fake_mode_downloads_and_loads_nothing(self):
        from rbench import virage
        with mock.patch.object(virage, "install", side_effect=AssertionError("downloaded")), \
                mock.patch.object(virage, "_load_in_child", side_effect=AssertionError("loaded")):
            code, started, _ = self.env.call("POST", "/api/virage/install")
            self.assertEqual(code, 200, started)
            snapshot = self.env.wait_task(started["task"])
            self.assertEqual((snapshot["kind"], snapshot["status"]), ("download", "ok"))
            code, data, _ = self.env.call("POST", "/api/virage/check")
        self.assertEqual((code, data["ok"], data["simulated"]), (200, True, True))
        self.assertIn("Practice mode", data["text"])

    def test_the_download_is_a_task_and_its_failure_is_the_tasks_sentence(self):
        from rbench import virage
        seen = []

        def install(cfg, progress=None, cancel=None):
            seen.append((cfg.get("fake"), callable(progress), cancel is not None))
            if len(seen) > 1:
                raise virage.VirageError("constructed: the download is not the pinned release")
            return {"installed": True, "verified": True}

        with self.real(), mock.patch.object(virage, "install", side_effect=install):
            code, started, _ = self.env.call("POST", "/api/virage/install")
            self.assertEqual(code, 200, started)
            snapshot = self.env.wait_task(started["task"])
            self.assertEqual((snapshot["kind"], snapshot["status"]), ("download", "ok"))
            self.assertEqual(snapshot["result"], {"installed": True, "verified": True})
            snapshot = self.env.wait_task(self.env.call("POST", "/api/virage/install")[1]["task"])
            self.assertEqual((snapshot["status"], snapshot["message"]),
                             ("failed", "constructed: the download is not the pinned release"))
        self.assertEqual(seen, [(False, True, True), (False, True, True)])

    def test_the_load_check_answers_what_the_module_found(self):
        from rbench import virage
        answer = {"ok": False, "verified": True, "still_there": False, "loaded": False, "simulated": False,
                  "windows_error": None, "text": "constructed sentence"}
        with self.real(), mock.patch.object(virage, "check_loads", return_value=answer) as asked:
            code, data, _ = self.env.call("POST", "/api/virage/check")
            self.assertEqual((code, data), (200, answer))
            self.assertIs(asked.call_args.args[0], self.env.api.cfg)
        with self.real(), mock.patch.object(virage, "check_loads",
                                            side_effect=virage.VirageError("constructed refusal")):
            code, data, _ = self.env.call("POST", "/api/virage/check")
        self.assertEqual(code, 403)
        error_code(self, data, "refused")
        self.assertEqual(data["error"]["message"], "constructed refusal")
        found = api.translate(virage.VirageError("x"))
        self.assertEqual((found.status, found.code), (403, "refused"))

    def test_neither_runs_beside_a_measurement(self):
        from rbench import virage
        with self.real(), mock.patch.object(virage, "install", side_effect=AssertionError("downloaded")), \
                mock.patch.object(virage, "check_loads", side_effect=AssertionError("checked")), \
                mock.patch.object(self.env.api, "busy", return_value={"job": None, "run": "a-run", "what": "run"}):
            for path in ("/api/virage/install", "/api/virage/check"):
                code, data, _ = self.env.call("POST", path)
                self.assertEqual(code, 409, path)
                error_code(self, data, "busy")
            self.assertEqual(self.env.call("GET", "/api/virage")[0], 200)       # reading is always allowed
        self.assertEqual(self.env.registry.running(), [])

    def test_about_lists_it_like_the_other_part_that_is_downloaded_on_request(self):
        from rbench import pins
        listed = [key for key, _name, _licence in api.ABOUT_COMPONENTS]
        self.assertEqual(listed[-2:], ["vise", "virage"])
        for key in listed:
            self.assertIn(key, pins.ENTRIES)
        pinned = pins.read(os.path.join(paths.app_root(), "packaging", "pins.json"))["virage"]
        code, data, _ = self.env.call("GET", "/api/about")
        self.assertEqual(code, 200, data)
        row = [item for item in data["components"] if item["id"] == "virage"][0]
        self.assertEqual((row["version"], row["source"]), (pinned["version"], pinned["source"]))
        self.assertIn("downloaded on request", row["component"])
        self.assertIn("GPL-3.0-or-later", row["licence"])


class PickedVersion(unittest.TestCase):
    """POST /api/runners {kind:"picked"} takes an optional version label for the build (WP-H request)."""

    def setUp(self):
        self.env = Env(self)

    def add(self, folder, **extra):
        exe = pe_builder.write_runner_folder(os.path.join(self.env.root, "src", folder), exe_name="birch.exe",
                                             prefix="LARP", build_id=("LARP-BUILD-ID:%s;" % folder).encode())
        code, data, _ = self.env.call("POST", "/api/runners", dict({"kind": "picked", "path": exe}, **extra))
        self.assertEqual(code, 200, data)
        snapshot = self.env.wait_task(data["task"])
        self.assertEqual(snapshot["status"], "ok", snapshot)
        return snapshot["result"]

    def test_a_version_given_is_in_the_build_label(self):
        result = self.add("with-version", version="  v1.2.3 ")
        self.assertTrue(result["added"])
        self.assertRegex(result["label"], r"^birch\.exe v1\.2\.3 \(picked, exe [0-9a-f]{8}\)$")
        build = self.env.library.get_build(self.env.cfg, result["runner"], result["build"])
        self.assertEqual(build["source"]["version"], "v1.2.3")

    def test_no_empty_or_non_text_version_gives_the_plain_label(self):
        for folder, extra in (("no-version", {}), ("empty-version", {"version": "  "}),
                              ("number-version", {"version": 7})):
            with self.subTest(folder=folder):
                result = self.add(folder, **extra)
                self.assertRegex(result["label"], r"^birch\.exe \(picked, exe [0-9a-f]{8}\)$")


class JobsAndTasks(unittest.TestCase):
    """One job at a time, and no download, build or move beside it (design 2.1)."""

    def setUp(self):
        self.env = Env(self)

    def test_a_job_refuses_a_second_job_and_heavy_tasks(self):
        watcher = self.env.emitter.subscribe()
        self.addCleanup(self.env.emitter.unsubscribe, watcher)
        request = {"runs": ["spruce"], "preset": "a", "zones": "6", "repeats": 2, "warm": False}
        with core_support.stub_modules(capture=True):
            code, data, _ = self.env.call("POST", "/api/jobs", request)
            self.assertEqual(code, 200, data)
            try:
                while watcher.get(timeout=120)["type"] != "runner_started":
                    pass
                for method, path, body in (("POST", "/api/jobs", request),
                                           ("POST", "/api/runtimes/install", {"names": ["d3d12"]}),
                                           ("POST", "/api/vise/install", None),
                                           ("POST", "/api/virage/install", None),
                                           ("POST", "/api/virage/check", None),
                                           ("POST", "/api/data/move", {"what": "runs",
                                                                       "dest": os.path.join(self.env.root, "x")}),
                                           ("POST", "/api/runners/alder/play", {"purpose": "save"}),
                                           ("POST", "/api/runners", {"kind": "release", "repo": "example/r"})):
                    with self.subTest(path=path):
                        code, answer, _ = self.env.call(method, path, body)
                        self.assertEqual(code, 409, answer)
                        error_code(self, answer, "busy")
                closing = self.env.api.close_question()
                self.assertEqual(closing, {"busy": True, "text": "Stop the run and close?"})
            finally:
                jobs.request_stop(self.env.cfg, force=True)
                self.assertTrue(jobs.wait(120))
        self.assertEqual(self.env.api.close_question()["busy"], False)
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [])

    def test_the_labs_list_is_not_asked_for_while_something_is_measured(self):
        from rbench import lablist
        with mock.patch.object(self.env.api, "cfg", dict(self.env.cfg, fake=False)), \
                mock.patch.object(lablist, "builds", return_value={}) as asked:
            for busy, running, ask in ((None, [], True), ({"what": "play"}, [], True), ({"what": "run"}, [], False),
                                       ({"job": "J1"}, [], False), ({"what": "play"}, [{"id": "T1"}], False)):
                with mock.patch.object(self.env.api, "busy", return_value=busy), \
                        mock.patch.object(self.env.registry, "running", return_value=running):
                    code, data, _ = self.env.call("GET", "/api/lab/builds", query={"refresh": ["1"]})
                    self.assertEqual(code, 200, data)
                    self.assertEqual(asked.call_args.kwargs, {"refresh": True, "ask": ask}, (busy, running))

    def test_a_game_that_play_started_can_be_recorded(self):
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_PLAY_S": "4000"}):
            code, play, _ = self.env.call("POST", "/api/runners/alder/play", {"purpose": "profile"})
            self.assertEqual(code, 200, play)
            deadline = time.monotonic() + 60
            while (self.env.api.busy() or {}).get("what") != "play" and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(self.env.api.busy()["what"], "play")
            target = self.env.call("GET", "/api/timed")[1]["targets"][0]
            code, data, _ = self.env.call("POST", "/api/timed", {"pid": target["pid"], "process": target["exe"],
                                                                "scene": "Beach", "seconds": 20, "countdown": 3})
            self.assertEqual(code, 200, data)
            self.assertEqual(self.env.wait_task(data["task"])["result"]["status"], "complete")
            self.assertEqual(self.env.registry.get(play["task"])["status"], "running", "the game goes on")
            self.assertEqual(self.env.api.busy()["what"], "play")
            self.env.call("POST", "/api/tasks/%s/cancel" % play["task"])
            self.env.wait_task(play["task"])
        self.assertIsNone(self.env.api.busy())

    def test_a_job_waits_for_a_download(self):
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_TASK_S": "60"}):
            started = self.env.call("POST", "/api/runtimes/install", {"names": ["d3d12"]})[1]
        code, data, _ = self.env.call("POST", "/api/jobs", {"runs": ["alder"], "preset": "a", "zones": "1"})
        self.assertEqual(code, 409)
        self.assertIn(started["task"], data["error"]["message"])
        self.assertEqual(self.env.api.close_question()["text"], "Cancel the runtimes task and close?")
        self.assertEqual(self.env.api.shutdown(10), [])
        self.assertEqual(self.env.registry.get(started["task"])["status"], "cancelled")


class Cancel(unittest.TestCase):
    """POST /api/tasks/<id>/cancel ends a fake download, a fake build and a data move with
    task_finished {cancelled}."""

    def setUp(self):
        self.env = Env(self)
        self.patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_TASK_S": "60"})
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def cancel(self, task_id):
        code, data, _ = self.env.call("POST", "/api/tasks/%s/cancel" % task_id)
        self.assertEqual((code, data["cancelled"]), (200, True))
        snapshot = self.env.wait_task(task_id, 30)
        self.assertEqual(snapshot["status"], "cancelled")
        finished = [event["data"] for event in self.env.emitter.replay(0) if event["type"] == "task_finished"
                    and event["data"]["task"] == task_id]
        self.assertEqual(len(finished), 1)
        self.assertEqual(finished[0]["status"], "cancelled")
        return snapshot

    def test_a_fake_download(self):
        data = self.env.call("POST", "/api/runners", {"kind": "release", "repo": "example/runner"})[1]
        self.assertEqual(self.cancel(data["task"])["kind"], "download")

    def test_a_fake_build(self):
        plan = self.env.call("POST", "/api/github/source-plan", {"repo": "example/runner"})[1]
        data = self.env.call("POST", "/api/runners", {"kind": "source", "plan": plan})[1]
        self.assertEqual(self.cancel(data["task"])["kind"], "build")

    def test_a_data_move(self):
        runs = self.env.copy_runs()
        dest = os.path.join(self.env.root, "new-runs")
        reached, go = threading.Event(), threading.Event()
        real_report = self.env.library._report

        def gated(progress, **fields):
            real_report(progress, **fields)
            reached.set()
            go.wait(30)

        with mock.patch.object(self.env.library, "_report", gated):
            data = self.env.call("POST", "/api/data/move", {"what": "runs", "dest": dest})[1]
            self.assertTrue(reached.wait(30), "the move copied its first block")
            code, answer, _ = self.env.call("POST", "/api/tasks/%s/cancel" % data["task"])
            self.assertTrue(answer["cancelled"])
            go.set()
            snapshot = self.cancel_finished(data["task"])
        self.assertEqual(snapshot["kind"], "move")
        self.assertFalse(os.path.exists(dest), "a cancelled move removes its copy")
        self.assertEqual(os.path.normcase(paths.runs_dir(self.env.cfg)), os.path.normcase(runs))
        self.assertIn(ALDER_RUN, os.listdir(runs))
        self.assertEqual(self.env.trash.items, [])

    def cancel_finished(self, task_id):
        snapshot = self.env.wait_task(task_id, 30)
        self.assertEqual(snapshot["status"], "cancelled", snapshot)
        finished = [event["data"] for event in self.env.emitter.replay(0) if event["type"] == "task_finished"
                    and event["data"]["task"] == task_id]
        self.assertEqual([item["status"] for item in finished], ["cancelled"])
        return snapshot


class UpdatesAndStartup(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.env.cfg["fake"] = False               # the update check is skipped in fake mode

    def stub_updates(self, answer):
        module = types.ModuleType("rbench.updates")
        module.check = lambda version, force=False: dict(answer)
        module.install_update = lambda found, progress=None, cancel=None: {"message": "installer started"}
        return mock.patch.dict(sys.modules, {"rbench.updates": module})

    def test_an_update_from_the_release_page_is_409_with_its_url(self):
        url = "https://github.com/example/rbench/releases/tag/v0.2.0"
        with self.stub_updates({"available": True, "version": "0.2.0", "notes_url": url, "installer": None,
                                "in_app": False}):
            self.assertTrue(self.env.call("GET", "/api/update")[1]["available"])
            code, data, _ = self.env.call("POST", "/api/update/install")
        self.assertEqual(code, 409)
        self.assertEqual(data["error"]["url"], url)
        self.assertEqual(self.env.call("GET", "/api/state")[1]["update"], {"available": True, "version": "0.2.0",
                                                                            "in_app": False, "notes_url": url})

    def test_an_in_app_update_is_a_task(self):
        with self.stub_updates({"available": True, "version": "0.2.0", "notes_url": None, "installer": {},
                                "in_app": True}):
            code, data, _ = self.env.call("POST", "/api/update/install")
            self.assertEqual(code, 200, data)
            self.assertEqual(self.env.wait_task(data["task"])["status"], "ok")

    def test_without_the_update_module(self):
        with mock.patch.dict(sys.modules, {"rbench.updates": None}):
            data = self.env.call("GET", "/api/update")[1]
        self.assertFalse(data["available"])

    def counting_updates(self, calls):
        module = types.ModuleType("rbench.updates")
        module.check = lambda version, force=False: calls.append(force) or {
            "available": False, "version": None, "notes_url": None, "installer": None, "in_app": False}
        return mock.patch.dict(sys.modules, {"rbench.updates": module})

    def test_startup_asks_github_at_most_once_a_day(self):
        import datetime
        calls = []
        now = datetime.datetime.now(datetime.timezone.utc)
        with self.counting_updates(calls), mock.patch.object(self.env.library, "check_updates", return_value=None):
            for age_h, expected in ((1, []), (23, []), (25, [False]), (None, [False])):
                calls.clear()
                stamp = None if age_h is None else (now - datetime.timedelta(hours=age_h)).strftime(
                    "%Y-%m-%dT%H:%M:%S.000Z")
                self.env.cfg["updates"] = dict(self.env.cfg.get("updates") or {}, last_check_utc=stamp)
                fresh = api.Api(self.env.cfg, emitter=self.env.emitter, bridge=self.env.bridge,
                                registry=self.env.registry)
                fresh.startup(background=False, cleanup=False)
                self.assertEqual(calls, expected, "last check %s hours ago" % age_h)
        self.assertTrue(api.app_update_checked_recently({"updates": {"last_check_utc": events.utc_now()}}))
        for stamp in (None, "", "yesterday", "2999-01-01T00:00:00.000Z"):
            self.assertFalse(api.app_update_checked_recently({"updates": {"last_check_utc": stamp}}), stamp)

    def test_no_update_check_during_a_run_even_when_forced(self):
        calls = []
        with self.counting_updates(calls), mock.patch.object(api.Api, "busy", return_value={"job": "j1"}):
            data = self.env.call("GET", "/api/update", query={"force": ["1"]})[1]
            self.assertEqual(calls, [])
            self.assertFalse(data["available"])
            self.assertIn("not during a run", data["detail"])
        with self.counting_updates(calls):
            self.env.call("GET", "/api/update", query={"force": ["1"]})
            self.assertEqual(calls, [True])
            known = self.env.api._update
            with mock.patch.object(api.Api, "busy", return_value={"job": "j1"}):
                self.assertEqual(self.env.call("GET", "/api/update", query={"force": ["1"]})[1], known,
                                 "the last answer during a run")
            self.assertEqual(calls, [True])

    def test_startup_cleans_up_only_without_a_prompt(self):
        from rbench import capture
        self.env.cfg["fake"] = True
        calls = []
        with mock.patch.object(capture, "cleanup_leftovers", lambda cfg: calls.append(1) or {"ok": True}):
            with mock.patch.object(capture, "choose_backend", return_value=("broker", "test")):
                self.env.api.startup(background=False, check_updates=False)
            self.assertEqual(calls, [], "the broker's clean-up needs the administrator prompt: not at start")
            fresh = api.Api(self.env.cfg, emitter=self.env.emitter, bridge=self.env.bridge,
                            registry=self.env.registry)
            fresh.startup(background=False, check_updates=False)
        self.assertEqual(calls, [1])
        self.assertEqual(fresh.startup_cleanup, {"ok": True})


if __name__ == "__main__":
    unittest.main()
