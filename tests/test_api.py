# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""api.py: the contract of design 7.3.9 (api.ROUTES equals the design's table, and every row answers its documented
shape in fake mode), the error codes, a job against tasks (409), cancelling a fake download, build and data move.
Everything runs in a temporary data root with constructed runs and runners; LOCALAPPDATA and
APPDATA point into it; no window, Explorer or browser opens (the bridge only records)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contextlib
import http.client
import importlib.util
import inspect
import io
import json
import re
import shutil
import threading
import time
import types
import unittest
import urllib.parse
from unittest import mock

import core_support
from rbench import api, config, events, hostbridge, jobs, lock, paths, save, savefinder, server, tasks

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
    ("GET", "/api/runners"), ("GET", "/api/runners/running"), ("GET", "/api/runners/leftovers"),
    ("GET", "/api/runners/caches"),
    ("POST", "/api/runners/inspect"), ("POST", "/api/runners"), ("POST", "/api/runners/check-updates"),
    ("GET", "/api/github/releases"), ("GET", "/api/github/file-hosts"), ("GET", "/api/github/projects"),
    ("POST", "/api/github/source-plan"), ("GET", "/api/lab/builds"),
    ("POST", "/api/runners/<id>/update"),
    ("PUT", "/api/runners/<id>"), ("DELETE", "/api/runners/<id>/builds/<key>"),
    ("DELETE", "/api/runners/<id>/leftover"), ("DELETE", "/api/runners/<id>"),
    ("POST", "/api/runners/<id>/open-folder"), ("POST", "/api/runners/<id>/clear-cache"),
    ("POST", "/api/runners/<id>/builds/<key>/nvprofile"), ("POST", "/api/runners/<id>/play"),
    ("GET", "/api/runners/<id>/playthrough"), ("POST", "/api/runners/<id>/playthrough"),
    ("POST", "/api/runners/<id>/launcher"),
    ("GET", "/api/tasks"), ("POST", "/api/tasks/<id>/cancel"),
    ("GET", "/api/own-settings"), ("POST", "/api/jobs/plan"), ("POST", "/api/jobs"), ("GET", "/api/jobs/current"),
    ("POST", "/api/jobs/current/stop"), ("GET", "/api/timed"), ("POST", "/api/timed"), ("GET", "/api/events"), ("GET", "/api/runs"), ("GET", "/api/runs/<id>"),
    ("GET", "/api/runs/<id>/checks"), ("GET", "/api/runs/<id>/frames"), ("GET", "/api/runs/<id>/histogram"),
    ("GET", "/api/runs/<id>/report.md"), ("GET", "/api/runs/<id>/screenshots/<name>"), ("PUT", "/api/runs/<id>"), ("POST", "/api/runs/<id>/open-folder"),
    ("POST", "/api/runs/<id>/export"), ("POST", "/api/compare"), ("POST", "/api/compare/export"),
    ("GET", "/api/advanced/columns"), ("POST", "/api/advanced/table"), ("POST", "/api/advanced/read"),
    ("GET", "/api/advanced/runs/<id>"), ("GET", "/api/advanced/runs/<id>/candles"),
    ("GET", "/api/advanced/runs/<id>/frames"), ("GET", "/api/advanced/runs/<id>/marks"),
    ("POST", "/api/advanced/overlay"), ("GET", "/api/advanced/page"), ("PUT", "/api/advanced/page"),
    ("GET", "/api/advanced/live"),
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


def forget_advanced(test):
    """What the Advanced tab's engine keeps for as long as the app runs (the list of runs, the files of the runs
    read last, the live feed) is dropped now and when the test ends: it must not outlive a test's data folder."""
    for name in ("advindex", "advmarks", "advlive"):
        module = api._module(name)
        module.forget()
        test.addCleanup(module.forget)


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

    def test_no_route_hides_another(self):
        """Every row's own path, with x for each of its parameters, reaches that row's handler: no pattern that
        stands earlier in the table takes it."""
        for method, pattern, name in api.ROUTES:
            with self.subTest(route="%s %s" % (method, pattern)):
                found, params, matched = api.match(method, re.sub(r"<[a-z]+>", "x", pattern))
                self.assertEqual((found, matched), (name, pattern))
                self.assertEqual(sorted(params), sorted(re.findall(r"<([a-z]+)>", pattern)))
                self.assertEqual(set(params.values()) - {"x"}, set())

    def test_every_route_answers_its_documented_shape(self):
        env = Env(self)
        forget_advanced(self)
        env.copy_runs()
        added, exe = env.add_runner("my-alder")
        self.runner, self.build = added["runner"], added["build"]
        spare, _ = env.add_runner("juniper", exe_name="juniper.exe", prefix="JUNIPER",
                                  build_id=b"JUNIPER-BUILD-ID:dev;")
        self.spare, self.spare_build = spare["runner"], spare["build"]
        # The spare runner's record says it came from a release (constructed), so that its update is a download.
        record_path = os.path.join(env.library.runner_dir(env.cfg, self.spare), "runner.json")
        with open(record_path, encoding="utf-8") as handle:
            record = json.load(handle)
        record["source"] = {"kind": "release", "repo": "example/juniper"}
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
                 "update", "nvprofile")
            if item["kind"] == "library":
                self.assertIsNone(item["launcher"])
            for build in item["builds"]:
                keys(self, build, "key", "label", "exe_sha256", "added_utc")
        keys(self, by_id[self.runner]["builds"][0], "nvprofile_hint")
        self.assertEqual(by_id[self.runner]["kind"], "library")
        self.assertEqual(by_id[self.runner]["builds"][0]["key"], self.build)
        self.assertEqual(by_id["alder"]["kind"], "fake")

    def case_runners_running(self):
        data = self.ok("GET", "/api/runners/running")
        keys(self, data, "programs", "fake")
        self.assertTrue(data["programs"])
        keys(self, data["programs"][0], "pid", "exe", "front", "path", "runner")

    def case_runners_leftovers(self):
        self.assertEqual(self.ok("GET", "/api/runners/leftovers"), {"leftovers": []})
        folder = self.env.library.runner_dir(self.env.cfg, "spruce")
        pe_builder.write_file(os.path.join(folder, "source", "main.rs"), b"fn main() {}")
        self.env.library.write_json(os.path.join(folder, "pending.json"), {"repo": "example/Spruce"})
        found = self.ok("GET", "/api/runners/leftovers")["leftovers"]
        self.assertGreater(found[0].pop("bytes"), 12)
        self.assertEqual(found, [{"id": "spruce", "repo": "example/Spruce", "name": "Spruce", "in_library": False}])

    def case_runners_caches(self):
        self.assertEqual(set(self.ok("GET", "/api/runners/caches")["caches"]),
                         set(self.env.library.runner_ids(self.env.cfg)))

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

    def case_runners_check_updates(self):
        before = self.ok("GET", "/api/runners")
        with mock.patch("rbench.fetch.request", side_effect=AssertionError("fake mode asks nobody")):
            snapshot = self.task_ends(self.ok("POST", "/api/runners/check-updates"))
        self.assertEqual((snapshot["kind"], snapshot["message"]), ("updates", api.FAKE_UPDATES))
        self.assertEqual(self.ok("GET", "/api/runners"), before, "nothing is known, so no badge changes")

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
        there = self.ok("GET", "/api/github/releases", query={"repo": ["https://forge.example.org/example/runner"]})
        self.assertEqual((there["repo"], there["repo_info"]["name"], there["releases"][0]["html_url"]),
                         ("forge.example.org/example/runner", "runner",
                          "https://forge.example.org/example/runner/releases/tag/v1.2.0"))

    def case_github_file_hosts(self):
        asked = {"repo": ["forge.example.org/example/runner"], "tag": ["v1.2.0"], "asset": ["runner.zip"]}
        self.assertEqual(self.ok("GET", "/api/github/file-hosts", query=asked)["hosts"][0], "forge.example.org")
        self.assertEqual(self.env.call("GET", "/api/github/file-hosts", query=dict(asked, asset=[""]))[0], 400)

    def case_github_projects(self):
        def ask(expected=200, **query):
            code, data, _ = self.env.call("GET", "/api/github/projects",
                                          query={key: [value] for key, value in query.items()})
            self.assertEqual(code, expected, data)
            return data
        data = ask(site="https://forge.example.org/explore/repos")
        keys(self, data, "site", "word", "projects", "read", "total", "more")
        self.assertEqual((data["site"], data["read"], data["total"], data["more"]),
                         ("forge.example.org", 50, 130, True))
        for project in data["projects"]:
            keys(self, project, "repo", "address", "name", "about", "stars", "updated_utc", "releases", "fork", "copy",
                 "archived")
        self.assertTrue(any(not project["releases"] for project in data["projects"]))
        last = ask(site="forge.example.org", page="3")
        self.assertEqual((last["read"], last["more"]), (30, False))
        for sort, key in (("updated", "updated_utc"), ("stars", "stars"), ("name", "name")):
            listed = [project[key] for project in ask(site="forge.example.org", sort=sort)["projects"]]
            self.assertEqual(listed, sorted(listed, reverse=sort != "name"))
        self.assertEqual(ask(site="forge.example.org", words="Alder")["total"], 26)
        for query in ({}, {"site": "github.com"}, {"site": "nas.local"}, {"site": "forge.example.org", "sort": "size"},
                      {"site": "forge.example.org", "page": "0"}, {"site": "forge.example.org", "page": "2x"}):
            error_code(self, ask(400, **query), "invalid")
        # Outside the fake mode the site is asked, and what is in the way reaches the page with its way out.
        from rbench import forge, github
        with mock.patch.dict(self.env.cfg, {"fake": False}), \
                mock.patch.object(github, "projects", return_value={"projects": []}) as projects:
            self.assertEqual(ask(site="forge.example.org", words="alder birch", sort="stars", page="2", word="alder"),
                             {"projects": []})
            projects.assert_called_once_with("forge.example.org", "alder birch", "stars", 2, "alder")
            projects.side_effect = forge.NotForge("another kind of site")
            error = ask(403, site="forge.example.org")["error"]
            self.assertEqual((error["message"], error["way"]), ("another kind of site", "pick"))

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
        there = self.ok("POST", "/api/github/source-plan", {"repo": "https://forge.example.org/example/runner"})
        self.assertIn("https://forge.example.org/example/runner.git", there["commands"][0]["argv"])
        self.assertIn("git downloads from forge.example.org", there["notice"])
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

    def case_runner_remove_leftover(self):
        self.assertEqual(self.ok("DELETE", "/api/runners/spruce/leftover"), {})
        self.assertEqual(self.ok("GET", "/api/runners/leftovers"), {"leftovers": []})
        self.assertFalse(os.path.exists(self.env.library.runner_dir(self.env.cfg, "spruce")))
        self.assertEqual(self.env.call("DELETE", "/api/runners/spruce/leftover")[0], 404)
        self.assertEqual(self.env.call("DELETE", "/api/runners/%s/leftover" % self.runner)[0], 404)

    def case_runner_remove(self):
        self.assertEqual(self.ok("DELETE", "/api/runners/%s" % self.spare), {"launcher": None})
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
        keys(self, data, "main", "own", "choice", "sources")
        keys(self, data["sources"], "runners", "earlier", "found", "looking")
        # Only the menu asks for the saves on this PC: to look for them can take a moment.
        folder = os.path.join(os.environ["LOCALAPPDATA"], "Juniper Launcher", "data")
        self.addCleanup(shutil.rmtree, folder)
        save.write_container(os.path.join(folder, "7952987A", *save.CONSTRUCTED_USER, "SARC0001~00000000000000a1"),
                             "v1", "The Bridge", 1798000000, b"x")
        self.assertEqual(data["sources"]["found"], [])
        with mock.patch.object(savefinder, "WAIT_S", 60), mock.patch.object(savefinder, "AGAIN_S", 60):
            [found] = self.ok("GET", "/api/runners/alder/playthrough", query={"look": ["1"]})["sources"]["found"]
        self.assertEqual(found, {"path": folder, "where": "Juniper Launcher", "runner": None, "copy": False,
                                 "newest": {"title": "The Bridge", "utc": "2026-12-23T04:26:40Z"}})
        self.assertEqual(self.env.call("GET", "/api/runners/none/playthrough")[0], 404)

    def case_runner_playthrough_act(self):
        path = "/api/runners/alder/playthrough"
        for bad in ({}, {"action": "erase", "save": "main"}, {"action": "play"}, {"action": "play", "save": "alder"},
                    {"action": "play", "save": "main", "start": {"folder": "relative"}},
                    {"action": "play", "save": "main", "start": {"runner": "alder", "earlier": "x"}},
                    {"action": "restore", "save": "own", "backup": "..\\x"}):
            self.assertEqual(self.env.call("POST", path, bad)[0], 400, bad)
        for which in ("main", "own"):
            for action in ("play", "open"):                                                 # nothing chosen yet
                self.assertEqual(self.env.call("POST", path, {"action": action, "save": which})[0], 404, which)
            self.task_ends(self.ok("POST", path, {"action": "play", "save": which, "start": "new"}))
            self.assertTrue(self.ok("GET", path)[which])
            done = self.task_ends(self.ok("POST", path, {"action": "play", "save": which}))
            self.assertEqual((done["status"], done["result"]["save"]), ("ok", which))
            self.ok("POST", path, {"action": "open", "save": which})
            found = self.ok("GET", path)
            self.assertEqual(self.env.bridge.calls[-1], ("open_path", found[which]["folder"]))
            back = found[which]["backups"][0]["id"]             # of the practice player's title profile
            found = self.ok("POST", path, {"action": "restore", "save": which, "backup": back})
            self.assertEqual(found["choice"], which)
            seen = found["main"]["id"]                          # with the main save that the page showed, and another
            self.task_ends(self.ok("POST", path, {"action": "play", "save": which, "main": seen}))
            for other in (None, "20260101T000000Z"):
                for body in ({"action": "play"}, {"action": "restore", "backup": back}):
                    self.assertEqual(self.env.call("POST", path, dict(body, save=which, main=other))[0], 403)
        self.assertEqual(self.env.call("POST", path, {"action": "play", "save": "own", "start": "new"})[0], 403,
                         "a runner's own save is never replaced")

    def case_runner_launcher(self):
        path = "/api/runners/%s/launcher" % self.runner
        for action in ("open", "look"):
            data = self.ok("POST", path, {"action": action})
            self.assertEqual(data, {"opened": None, "ask": {
                "offer": None, "why": "unknown", "detail": None, "tag": None, "gone": None, "renamed": False,
                "copy": False, "older": False}})
        self.assertEqual(self.ok("POST", path, {"action": "choose"}), {"opened": None}, "the dialog was cancelled")
        for action in ("info", "folder"):
            self.assertEqual(self.env.call("POST", path, {"action": action})[0], 404)
        self.assertEqual(self.ok("POST", path, {"action": "remove"}), {"left": "gone"})
        for body in (None, {}, {"action": "start"}, {"action": "take"}, {"action": "take", "program": "a.exe"},
                     {"action": "take", "program": "a.exe", "tag": "v1", "build": "rel-1"},
                     {"action": "take", "program": 7, "tag": "v1"}, {"action": "take", "program": "a.exe", "tag": 1},
                     {"action": "take", "program": "a.exe", "tag": "v1", "hosts": ["127.0.0.1"]}):
            with self.subTest(body=body):
                error_code(self, self.ok("POST", path, body, status=400), "invalid")
        self.assertEqual(self.env.call("POST", "/api/runners/alder/launcher", {"action": "open"})[0], 404,
                         "one of the practice runners, which is not in the library")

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
        self.assertEqual([run.get("status") for run in data["runs"]], ["complete", "complete"])  # for the page's chips
        latest = self.ok("POST", "/api/compare", {})
        self.assertTrue(latest["picked"])

    def case_compare_export(self):
        data = self.ok("POST", "/api/compare/export", {"runs": [ALDER_RUN, BIRCH_RUN], "include_invalid": False,
                                                       "fmt": "md"})
        self.assertTrue(os.path.isfile(data["path"]))

    # The Advanced tab's routes. Each case is written for the finished route: a case fails by name until the
    # package that builds its route is in.

    def advanced_table(self, body):
        """The table's answer once the list of runs is whole: asked again while it is still being made."""
        data = self.ok("POST", "/api/advanced/table", dict(body, fresh=True))
        for _ in range(50):
            if not data["index"]["building"]:
                break
            data = self.ok("POST", "/api/advanced/table", body)
        self.assertFalse(data["index"]["building"], "the list of runs is whole after 50 requests")
        return data

    def case_advanced_columns(self):
        data = self.ok("GET", "/api/advanced/columns")
        keys(self, data, "schema", "columns", "groups", "ops", "defaults", "limits", "explain", "frames_states")
        self.assertEqual(data["schema"], "rbench-advanced-columns-1")
        for column in data["columns"]:
            keys(self, column, "id", "title", "unit", "type", "level", "group", "better")
            self.assertIn(column["type"], data["ops"])
            self.assertIn(column["group"], [group for group, _title in data["groups"]])
        ids = [column["id"] for column in data["columns"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 100)
        for name in ("fps", "stutters", "stutter_lost_ms", "unevenness_pct", "live_frames_read"):
            self.assertIn(name, ids)
        self.assertEqual([len(data["defaults"][rows]) for rows in ("runs", "zones")], [18, 18])
        for rows in ("runs", "zones"):
            self.assertEqual([name for name in data["defaults"][rows] if name not in ids], [], rows)
        keys(self, data["limits"], "rows", "default_rows", "filters", "sort", "candles", "frames", "overlay", "steps_s")
        self.assertEqual(len(data["limits"]["steps_s"]), 10)
        self.assertEqual([name for name in data["explain"] if name not in ids], [])
        self.assertIn("more than 2 times", data["explain"]["stutters"])
        self.assertEqual(sorted(data["frames_states"]), ["live", "none", "not_read", "ready"])

    def case_advanced_table(self):
        data = self.advanced_table({"rows": "runs"})
        keys(self, data, "schema", "rows", "total", "matched", "offset", "limit", "columns", "data", "base", "index",
             "notes")
        self.assertEqual((data["schema"], data["rows"], data["base"]), ("rbench-advanced-table-1", "runs", None))
        keys(self, data["index"], "runs", "read", "building", "frames_read", "frames_to_read", "problem")
        self.assertEqual([column["id"] for column in data["columns"]],
                         self.ok("GET", "/api/advanced/columns")["defaults"]["runs"])
        self.assertIn(ALDER_RUN, [row["run"] for row in data["data"]])
        for row in data["data"]:
            keys(self, row, "key", "run", "zone", "pass", "runner", "verdict", "status", "frames_state", "problem",
                 "cells")
            self.assertEqual(len(row["cells"]), len(data["columns"]))
            self.assertNotIn("change", row)
        zones = self.advanced_table({"rows": "zones", "runs": [ALDER_RUN]})
        self.assertEqual([(row["run"], row["zone"]) for row in zones["data"]], [(ALDER_RUN, 1), (ALDER_RUN, 2)])
        against = self.advanced_table({"rows": "runs", "base": {"kind": "run", "id": ALDER_RUN}})
        self.assertEqual((against["base"]["kind"], against["base"]["id"]), ("run", ALDER_RUN))
        for row in against["data"]:
            keys(self, row["change"], "fps_pct", "p50_pct", "low_pct", "word", "marked", "why", "against")
        own = [row["change"] for row in against["data"] if row["run"] == ALDER_RUN]
        self.assertEqual([(change["fps_pct"], change["word"]) for change in own], [(0.0, "the base")])
        code, wrong, _ = self.env.call("POST", "/api/advanced/table", {"columns": ["price"]})
        self.assertEqual(code, 400)
        error_code(self, wrong, "invalid")
        self.assertEqual(self.env.call("POST", "/api/advanced/table", ["not", "an", "object"])[0], 400)
        self.assertEqual(self.env.call("POST", "/api/advanced/table",
                                       {"base": {"kind": "run", "id": "20991231T000000Z-none-a"}})[0], 404)

    def case_advanced_read(self):
        # A run without a frame file has nothing to read: no task is started.
        self.assertEqual(self.ok("POST", "/api/advanced/read", {"runs": [ALDER_RUN]}),
                         {"task": None, "runs": 0, "bytes": 0})
        code, wrong, _ = self.env.call("POST", "/api/advanced/read", {"runs": "x"})
        self.assertEqual(code, 400)
        error_code(self, wrong, "invalid")

    def case_advanced_run(self):
        data = self.ok("GET", "/api/advanced/runs/%s" % SERIES_RUN)
        keys(self, data, "schema", "run", "status", "verdict", "runner", "runner_name", "build_label", "label",
             "created_utc", "frames_state", "frames_problem", "practice_speed", "passes", "start", "memory")
        self.assertEqual((data["schema"], data["run"]), ("rbench-advanced-run-1", SERIES_RUN))
        self.assertIn(data["frames_state"], ("not_read", "ready"))
        self.assertEqual([(entry["pass"], entry["zone"], entry["measured"]) for entry in data["passes"]],
                         [(1, 1, True), (2, 2, True)])
        for entry in data["passes"]:
            keys(self, entry, "pass", "zone", "name", "measured", "planned_s", "duration_s", "complete", "reason",
                 "since_start_s", "fps", "frames", "median_ms", "stutters", "stutter_over_ms", "worst")
        self.assertTrue(data["start"])
        for step in data["start"]:
            keys(self, step, "step", "text", "at_s", "took_s")
        keys(self, data["memory"], "looks", "peaks")
        for wrong in ("20991231T000000Z-none-a", ".."):
            self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s" % wrong)[0], 404, wrong)

    def case_advanced_candles(self):
        path = "/api/advanced/runs/%s/candles" % SERIES_RUN
        data = self.ok("GET", path, query={"pass": ["1"], "step": ["1"]})
        keys(self, data, "schema", "run", "scope", "origin", "from_s", "to_s", "span_s", "step_s", "steps_s",
             "frames", "usual", "parts", "notes", "part", "s", "len_s", "n", "min_ms", "p25_ms", "p50_ms", "p75_ms",
             "max_ms", "mean_ms", "never_shown", "stutters", "stutter_lost_ms", "fps")
        self.assertEqual((data["schema"], data["scope"], data["origin"], data["frames"], data["step_s"]),
                         ("rbench-advanced-candles-1", "pass", "pass_start", 237, 1.0))
        # Six stretches of a second; the last takes what is left over. The frame of 120 ms is a stutter.
        self.assertEqual((data["s"], data["n"]), ([0.0, 1.0, 2.0, 3.0, 4.0, 5.0], [39, 37, 40, 40, 40, 41]))
        self.assertEqual((data["max_ms"][1], data["stutters"], data["stutter_lost_ms"][1], data["fps"][0]),
                         (120.0, [0, 1, 0, 0, 0, 0], 95.0, 39.0))
        whole = self.ok("GET", path, query={"whole": ["1"]})
        self.assertEqual([part["kind"] for part in whole["parts"]], ["before", "pass", "between", "pass", "after"])
        for query, status in (({}, 400), ({"pass": ["one"]}, 400), ({"pass": ["1"], "lap": ["measured"]}, 400),
                              ({"pass": ["1"], "step": ["3"]}, 400), ({"pass": ["1"], "from": ["soon"]}, 400),
                              ({"pass": ["9"]}, 404), ({"lap": ["warm"]}, 404)):
            with self.subTest(query=query):
                code, wrong, _ = self.env.call("GET", path, query=query)
                self.assertEqual(code, status, wrong)
                error_code(self, wrong, "invalid" if status == 400 else "not_found")
        code, none, _ = self.env.call("GET", "/api/advanced/runs/%s/candles" % ALDER_RUN, query={"pass": ["1"]})
        self.assertEqual(code, 404)
        self.assertEqual(none["error"]["message"], "This run has no frame file, so there are no frames to show.")

    def case_advanced_frames(self):
        path = "/api/advanced/runs/%s/frames" % SERIES_RUN
        data = self.ok("GET", path, query={"pass": ["1"], "from": ["1"], "to": ["1.2"]})
        keys(self, data, "schema", "run", "scope", "origin", "from_s", "to_s", "frames", "parts", "t_s", "ms", "part",
             "never_shown", "stutters", "notes")
        self.assertEqual((data["schema"], data["frames"]), ("rbench-advanced-frames-1", 5))
        self.assertEqual((data["ms"], data["stutters"], data["never_shown"]),
                         ([120.0, 25.0, 25.0, 25.0, 25.0], [0], []))
        code, wrong, _ = self.env.call("GET", path, query={"pass": ["1"], "to": ["1.2"]})
        self.assertEqual(code, 400)
        error_code(self, wrong, "invalid")

    def case_advanced_marks(self):
        path = "/api/advanced/runs/%s/marks" % SERIES_RUN
        data = self.ok("GET", path, query={"pass": ["1"]})
        keys(self, data, "schema", "run", "scope", "origin", "from_s", "to_s", "left_out", "marks", "sources", "series")
        self.assertEqual((data["schema"], data["run"], data["scope"]), ("rbench-advanced-marks-1", SERIES_RUN, "pass"))
        for mark in data["marks"]:
            keys(self, mark, "kind", "source", "at_s", "within_s", "about", "text")
        self.assertEqual([mark["text"] for mark in data["marks"] if mark["kind"] == "checkpoint"],
                         ["a quarter of the flight", "half of the flight", "three quarters of the flight"])
        keys(self, data["sources"], "route", "game", "rbench")
        keys(self, data["series"], "game", "memory")
        # This run has the route's events and nothing else: each thing it lacks is said in a sentence.
        self.assertTrue(data["sources"]["route"]["known"])
        for name in ("game", "rbench"):
            self.assertFalse(data["sources"][name]["known"], name)
            self.assertTrue(data["sources"][name]["text"], name)
        self.assertFalse(data["series"]["game"]["known"])
        memory = data["series"]["memory"]
        self.assertEqual((memory["known"], memory["peaks"], memory["text"]),
                         (False, None, "This run has no memory figures."))
        self.assertEqual(self.env.call("GET", path)[0], 400)

    def case_advanced_overlay(self):
        data = self.ok("POST", "/api/advanced/overlay", {"runs": [SERIES_RUN], "zone": 2})
        keys(self, data, "schema", "zone", "name", "lap", "step_s", "steps_s", "difference_step_s", "base", "runs",
             "differences", "only_one_stuttered", "place", "notes")
        self.assertNotIn("biggest", data)
        self.assertEqual((data["schema"], data["zone"], data["lap"], data["base"], data["differences"]),
                         ("rbench-advanced-overlay-1", 2, "measured", "A", []))
        self.assertEqual([(run["label"], run["id"], run["base"]) for run in data["runs"]], [("A", SERIES_RUN, True)])
        keys(self, data["runs"][0], "label", "id", "base", "pass", "duration_s", "left_out", "place", "candles",
             "verdict", "status", "against_base")
        self.assertEqual(data["runs"][0]["against_base"], {"marked": False, "why": []})
        keys(self, data["runs"][0]["candles"], "s", "len_s", "n", "p50_ms", "stutters", "stutter_lost_ms", "fps")
        five = ["2026110%dT090000Z-alder-a" % number for number in range(1, 6)]
        for body in ({"runs": five, "zone": 2}, {"runs": [SERIES_RUN], "zone": "two"}, {"runs": SERIES_RUN, "zone": 2},
                     {"runs": [SERIES_RUN], "zone": 2, "base": ALDER_RUN},
                     {"runs": [SERIES_RUN], "zone": 2, "lap": "cold"}, ["not", "an", "object"]):
            with self.subTest(body=body):
                code, wrong, _ = self.env.call("POST", "/api/advanced/overlay", body)
                self.assertEqual(code, 400, wrong)
                error_code(self, wrong, "invalid")
        self.assertEqual(self.env.call("POST", "/api/advanced/overlay", {"runs": [SERIES_RUN], "zone": 9})[0], 404)

    ADVANCED_PAGE = {
        "schema": "rbench-advanced-page-1",
        "table": {"rows": "zones", "columns": ["runner", "build_label", "zone", "fps", "stutters"],
                  "sort": [{"key": "stutters", "dir": "desc"}],
                  "filters": [{"key": "stutters", "op": "ge", "value": 3}], "q": ""},
        "screens": [{"name": "Zones that stutter", "rows": "zones",
                     "columns": ["runner", "build_label", "zone", "fps", "stutters"],
                     "sort": [{"key": "stutters", "dir": "desc"}],
                     "filters": [{"key": "stutters", "op": "ge", "value": 3}], "q": ""}],
        "chart": {"type": "line", "scale": "all", "scope": "flight", "step_s": None,
                  "panes": ["stutters", "memory"], "marks": ["checkpoint"]},
        "watch": [ALDER_RUN], "base": {"kind": "run", "id": ALDER_RUN},
        "layout": {"panes": [{"id": "chart", "size": None, "open": True},
                             {"id": "table", "size": None, "open": False}]},
        "colours": {"change": "none"}, "live": {"open_on_start": True, "measured": False}}

    def case_advanced_page_get(self):
        data = self.ok("GET", "/api/advanced/page")
        self.assertEqual(sorted(data), ["problem", "saved", "settings"])
        self.assertEqual((data["problem"], data["saved"]), (None, False))
        self.assertEqual(sorted(data["settings"]), ["base", "chart", "colours", "layout", "live", "schema", "screens",
                                                    "table", "watch"])
        self.assertEqual(data["settings"]["live"], {"open_on_start": False, "measured": False})
        self.assertFalse(os.path.exists(paths.advanced_page_path(self.env.cfg)), "a look writes no file")

    def case_advanced_page_put(self):
        document = json.loads(json.dumps(self.ADVANCED_PAGE))
        saved = self.ok("PUT", "/api/advanced/page", document)
        self.assertEqual(saved, {"settings": self.ADVANCED_PAGE, "problem": None, "saved": True})
        path = paths.advanced_page_path(self.env.cfg)
        self.assertEqual(os.path.normcase(os.path.dirname(path)), os.path.normcase(self.env.work))
        with open(path, encoding="utf-8-sig") as handle:
            self.assertEqual(json.load(handle), self.ADVANCED_PAGE)
        self.assertEqual(self.ok("GET", "/api/advanced/page"),
                         {"settings": self.ADVANCED_PAGE, "problem": None, "saved": True})
        for wrong in ({"zoom": 1}, {"live": {"measured": "yes"}}, ["not", "an", "object"]):
            with self.subTest(document=wrong):
                code, answer, _ = self.env.call("PUT", "/api/advanced/page", wrong)
                self.assertEqual(code, 400, answer)
                error_code(self, answer, "invalid")
        self.assertEqual(self.ok("GET", "/api/advanced/page")["settings"], self.ADVANCED_PAGE,
                         "a document that was refused changes nothing")

    def case_advanced_live(self):
        data = self.ok("GET", "/api/advanced/live")
        keys(self, data, "schema", "state", "job", "run", "practice", "speed", "capture", "estimate_left_s", "run_s",
             "pass", "passes", "game", "memory", "frames", "first", "last", "dropped", "more", "points", "next_s",
             "cost")
        self.assertEqual(len(data), 21)
        self.assertEqual(data["schema"], "rbench-advanced-live-1")
        self.assertIn(data["state"], ("idle", "ended"), "no job flies when this case runs")
        self.assertIsNone(data["next_s"])
        self.assertIsNone(data["estimate_left_s"])
        keys(self, data["frames"], "state", "note")
        self.assertEqual(self.ok("GET", "/api/advanced/live", query={"after": [str(10 ** 9)], "measured": ["1"]})[
            "points"], [])
        code, wrong, _ = self.env.call("GET", "/api/advanced/live", query={"after": ["soon"]})
        self.assertEqual(code, 400)
        error_code(self, wrong, "invalid")

    def case_settings_get(self):
        data = self.ok("GET", "/api/settings")
        keys(self, data, "schema", "setup_done", "defaults", "updates", "capture")

    def case_settings_put(self):
        data = self.ok("PUT", "/api/settings", {"updates": {"check": False}})
        self.assertFalse(data["updates"]["check"])
        with open(os.path.join(self.env.work, "settings.json"), encoding="utf-8") as handle:
            self.assertFalse(json.load(handle)["updates"]["check"])
        for key in ("runs_dir", "library_dir", "snapshots_dir", "play_dir"):
            code, refused, _ = self.env.call("PUT", "/api/settings", {key: self.env.root})
            self.assertEqual(code, 403, key)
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

    def test_a_site_that_rbench_cannot_ask_tells_the_page_the_way_out(self):
        from rbench import forge, github
        self.assertEqual(api.translate(forge.NotForge("x")).body()["error"], {"code": "refused", "message": "x",
                                                                              "way": "pick"})
        self.assertEqual(api.translate(github.ApiError("x")).body()["error"], {"code": "refused", "message": "x"})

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


class NvidiaProfileOffer(unittest.TestCase):
    def test_the_list_offers_the_profile_only_on_an_nvidia_card(self):
        env = Env(self)
        added, _exe = env.add_runner("alder", extra=[b"nvprofile"])
        for vendor, offered in (("nvidia", True), ("amd", False), ("unknown", False)):
            with mock.patch.object(api.Api, "gpu", return_value={"vendor": vendor}):
                _code, listed, _ = env.call("GET", "/api/runners")
            [build] = next(item for item in listed if item["id"] == added["runner"])["builds"]
            self.assertEqual(bool(build["nvprofile_hint"]), offered, vendor)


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

    def test_no_list_of_a_site_is_asked_for_while_something_is_measured(self):
        from rbench import github, lablist
        with mock.patch.object(self.env.api, "cfg", dict(self.env.cfg, fake=False)), \
                mock.patch.object(github, "projects", return_value={}) as searched, \
                mock.patch.object(lablist, "builds", return_value={}) as asked:
            for busy, running, ask in ((None, [], True), ({"what": "play"}, [], True), ({"what": "run"}, [], False),
                                       ({"what": "move"}, [], True),
                                       ({"job": "J1"}, [], False), ({"what": "play"}, [{"id": "T1"}], False)):
                with mock.patch.object(self.env.api, "busy", return_value=busy), \
                        mock.patch.object(self.env.registry, "running", return_value=running):
                    code, data, _ = self.env.call("GET", "/api/lab/builds", query={"refresh": ["1"]})
                    self.assertEqual(code, 200, data)
                    self.assertEqual(asked.call_args.kwargs, {"refresh": True, "ask": ask}, (busy, running))
                    searched.reset_mock()
                    code, data, _ = self.env.call("GET", "/api/github/projects", query={"site": ["forge.example.org"]})
                    self.assertEqual((code, searched.called), (200 if ask else 409, ask), (busy, running))
                    if not ask:
                        error_code(self, data, "busy")
                        self.assertEqual(data["error"]["message"], "rbench does not search a site while a benchmark "
                                         "or a timed run is on. Try again when it has ended.")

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

    def test_what_is_said_while_a_game_that_play_started_runs(self):
        added, _exe = self.env.add_runner("alder")
        runner = "/api/runners/%s" % added["runner"]
        held = lock.RunLock(self.env.work)
        held.acquire({"runner": added["runner"], "play": "profile"})
        self.addCleanup(held.release)
        here = os.getpid()
        for pid in (here, here + 1):                    # and one that another rbench program started
            with mock.patch.object(lock.os, "getpid", return_value=pid):
                busy = self.env.api.busy()
                self.assertEqual((busy["what"], busy["play"]), ("play", added["runner"]))
                for method, path, body, what in (
                        ("POST", "/api/runners", {"kind": "release", "repo": "example/r"}, "Adding a runner"),
                        ("POST", runner + "/update", {}, "Updating a runner"),
                        ("POST", runner + "/clear-cache", None, "Clearing a cache"),
                        ("DELETE", runner, None, "Removing a runner"),
                        ("POST", runner + "/playthrough", {"action": "restore", "save": "main", "backup": "x"},
                         "Restoring a save"),
                        ("POST", "/api/runners/alder/play", {"purpose": "save"}, "Play once"),
                        ("POST", "/api/jobs", {"runs": ["alder"], "preset": "a", "zones": "1"}, "")):
                    with self.subTest(what=what, pid=pid - here):
                        code, data, _ = self.env.call(method, path, body)
                        self.assertEqual(code, 409, data)
                        error_code(self, data, "busy")
                        self.assertTrue(data["error"]["message"].startswith(what), data)
                        self.assertIn("a game that Play started is running", data["error"]["message"])
                        self.assertNotIn("benchmark", data["error"]["message"])
        held.release()
        play = self.env.registry.start_task("play", tasks.simulated(seconds=60))    # its lock is not there yet
        code, data, _ = self.env.call("POST", "/api/jobs", {"runs": ["alder"], "preset": "a", "zones": "1"})
        self.assertEqual((code, data["error"]["message"]), (
            409, "A benchmark is not possible while a game that Play started is running"))
        self.env.registry.cancel_task(play)

    def test_what_is_said_while_a_timed_run_is_on(self):
        added, _exe = self.env.add_runner("alder")
        runner = "/api/runners/%s" % added["runner"]
        held = lock.RunLock(self.env.work)
        held.acquire({"runner": added["runner"], "timed": True})
        self.addCleanup(held.release)
        for method, path, body, what in (
                ("POST", "/api/runners", {"kind": "release", "repo": "example/r"}, "Adding a runner"),
                ("POST", runner + "/update", {}, "Updating a runner"),
                ("DELETE", runner, None, "Removing a runner")):
            with self.subTest(what=what):
                code, data, _ = self.env.call(method, path, body)
                self.assertEqual(code, 409, data)
                self.assertEqual(data["error"]["message"].split(";")[0],
                                 "%s is not possible while a benchmark or a timed run is on" % what)
        # Every other refusal says the same, also when another process of rbench holds the lock (rbench-cli).
        here = os.getpid()
        for method, path, body in (
                ("POST", "/api/jobs", {"runs": ["alder"], "preset": "a", "zones": "1"}),
                ("POST", "/api/setup/flight_check", {"action": "run"}),
                ("POST", "/api/setup/capture", {"action": "test"}),
                ("POST", runner + "/play", {"purpose": "save"}),
                ("POST", runner + "/playthrough", {"action": "play", "save": "main", "start": "new", "main": None}),
                ("POST", "/api/timed", {"pid": 1, "scene": "a scene"})):
            for pid in (here, here + 1):
                with self.subTest(path=path, pid=pid - here), \
                        mock.patch.object(lock.os, "getpid", return_value=pid):
                    code, data, _ = self.env.call(method, path, body)
                    self.assertEqual(code, 409, data)
                    self.assertIn("a benchmark or a timed run is on", data["error"]["message"])
                    self.assertNotRegex(data["error"]["message"], "live|process|LIVE")
        # One that this window has started is known to be a timed run, also in the moment before it has the lock.
        held.release()
        task = self.env.registry.start_task("timed", tasks.simulated(seconds=60))
        self.addCleanup(self.env.registry.cancel_task, task)
        for path, body, what in (
                ("/api/jobs", {"runs": ["alder"], "preset": "a", "zones": "1"}, "A benchmark"),
                ("/api/data/move", {"what": "runs"}, "Moving a data folder")):
            with self.subTest(path=path, task=True):
                code, data, _ = self.env.call("POST", path, body)
                self.assertEqual((code, data["error"]["message"]), (
                    409, "%s is not possible while a timed run is on" % what))

    def test_the_list_of_runners_does_not_wait_until_the_caches_are_counted(self):
        # Live: 213,000 files, counted twice for each answer: half a second, on each page that asks for the runners.
        added, _exe = self.env.add_runner("alder")
        runner, library = added["runner"], self.env.library
        pe_builder.write_file(os.path.join(library.cache_dir(self.env.cfg, runner), "pipelines.bin"), b"c" * 1000)
        with mock.patch.object(library, "_folder_bytes", side_effect=AssertionError("counted")):
            for method, path, body in (("GET", "/api/runners", None), ("GET", "/api/setup", None),
                                       ("PUT", "/api/runners/%s" % runner, {"display_name": "My Alder"})):
                self.assertEqual(self.env.call(method, path, body)[0], 200, path)
        caches = lambda: self.env.call("GET", "/api/runners/caches")[1]["caches"]             # noqa: E731
        self.assertEqual(caches(), {runner: 1000})
        # A benchmark does not share the drive with the count; afterwards what the game wrote is counted too.
        held = lock.RunLock(self.env.cfg["work_dir"])
        held.acquire({"runner": runner})
        self.addCleanup(held.release)
        with mock.patch.object(lock, "owner_alive", return_value=True), \
                mock.patch.object(library, "_folder_bytes", side_effect=AssertionError("counted")):
            self.assertIsNone(caches())
        pe_builder.write_file(os.path.join(library.cache_dir(self.env.cfg, runner), "more.bin"), b"c" * 500)
        held.release()
        self.assertEqual(caches(), {runner: 1500})
        # One that this window has started counts from its first moment, before it has the lock.
        task = self.env.registry.start_task("play", tasks.simulated(seconds=60))
        self.addCleanup(self.env.registry.cancel_task, task)
        self.assertIsNone(caches())

    def test_every_window_hears_that_a_runner_was_changed_or_removed(self):
        # The end of a task tells of what it added; a name, a default build and a removal came with no word.
        added, _exe = self.env.add_runner("alder")
        runner = "/api/runners/%s" % added["runner"]
        build = "%s/builds/%s" % (runner, added["build"])
        for method, path, body, code in (("PUT", runner, {"display_name": "My Alder"}, 200),
                                         ("PUT", runner, {"default_build": added["build"]}, 200),
                                         ("PUT", runner, {"default_build": "no-such"}, 404),
                                         ("POST", runner + "/clear-cache", None, 200),
                                         ("POST", build + "/nvprofile", None, 200),
                                         ("DELETE", build, None, 200), ("DELETE", build, None, 404),
                                         ("DELETE", runner, None, 200), ("DELETE", runner, None, 404)):
            with self.subTest(method=method, path=path, body=body), \
                    mock.patch.dict(self.env.cfg, fake=not path.endswith("nvprofile")), \
                    mock.patch.object(self.env.library, "apply_nvprofile", return_value={"state": "set"}):
                before = self.env.emitter.seq
                self.assertEqual(self.env.call(method, path, body)[0], code)
                self.assertEqual([(event["type"], event["data"]) for event in self.env.emitter.replay(before)],
                                 [("runners_changed", {"runner": added["runner"]})] if code == 200 else [])

    def test_every_window_hears_how_the_removal_of_what_a_build_left_ended(self):
        # A page that was opened during a removal does not list the folder; when that fails, it has to ask again.
        library, folder = self.env.library, self.env.library.runner_dir(self.env.cfg, "maple")
        pe_builder.write_file(os.path.join(folder, "source", "main.rs"), b"fn main() {}")
        library.write_json(os.path.join(folder, "pending.json"), {"repo": "example/maple"})
        for trash, code in ((mock.Mock(side_effect=library.LibraryError("in use")), 400), (library.trash, 200)):
            with self.subTest(code=code), mock.patch.object(library, "trash", trash):
                before = self.env.emitter.seq
                answer = self.env.call("DELETE", "/api/runners/maple/leftover")
                self.assertEqual(answer[0], code, answer)
                self.assertEqual([(event["type"], event["data"]) for event in self.env.emitter.replay(before)],
                                 [("runners_changed", {"runner": "maple"})])

    def test_the_saves_of_a_removed_runner_are_still_there_under_its_name(self):
        from rbench import playthrough
        added, _exe = self.env.add_runner("rowan")                  # not one of the practice runners, which stay
        runner, path = added["runner"], "/api/runners/%s/playthrough" % added["runner"]
        self.env.call("PUT", "/api/runners/%s" % runner, {"display_name": "My Rowan"})
        self.assertEqual(self.env.call("GET", "/api/state")[1]["removed"], {})
        saved = os.path.join(playthrough.begin(self.env.cfg, runner, "new"), "7952987A", "saves", "one")
        for text in ("before", "after"):
            os.makedirs(os.path.dirname(saved), exist_ok=True)
            with open(saved, "w", encoding="utf-8") as handle:
                handle.write(text)
            if text == "before":
                backup = playthrough.backup(self.env.cfg, runner)
        self.assertEqual(self.env.call("DELETE", "/api/runners/%s" % runner)[0], 200)
        self.assertEqual(self.env.call("GET", "/api/state")[1]["removed"], {runner: "My Rowan"})
        self.assertEqual(self.env.call("GET", path)[1]["own"]["backups"][0]["id"], backup)
        code, data, _ = self.env.call("POST", path, {"action": "restore", "save": "own", "backup": backup})
        self.assertEqual(code, 200, data)
        with open(saved, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "before")
        for start in (None, "new"):
            self.assertEqual(self.env.call("POST", path, {"action": "play", "save": "own", "start": start})[0], 404)

    def test_what_is_said_while_step_1_copies_the_data(self):
        # The copy holds the run lock (firstrun._bring): it is no benchmark and no play.
        held = lock.RunLock(self.env.work)
        held.acquire({"runner": None, "play": "move"})
        self.addCleanup(held.release)
        self.env.registry.start_task("move", tasks.simulated(seconds=60))
        self.assertEqual(self.env.api.busy()["what"], "move")
        code, data, _ = self.env.call("POST", "/api/data/move", {"what": "runs", "dest": os.path.join(
            self.env.root, "x")})
        self.assertEqual(code, 409)
        error_code(self, data, "busy")
        self.assertEqual(data["error"]["message"], "Moving a data folder is not possible while your data is copied to "
                         "another folder. Try again when that is done.")
        self.assertEqual(self.env.api.close_question()["text"], "Cancel the copy of your data and close?")
        self.assertEqual(self.env.api.shutdown(10), [])

    def test_what_is_changed_while_the_data_is_copied_is_refused(self):
        # The copy does not see it, and the copy is what rbench uses afterwards.
        self.env.copy_runs()
        exe = pe_builder.write_runner_folder(os.path.join(self.env.root, "src", "alder"))
        added = self.env.library.add_picked(self.env.cfg, exe)
        runner = "/api/runners/%s" % added["runner"]
        task = self.env.registry.start_task("move", tasks.simulated(seconds=60))
        for method, path, body, what in (
                ("PUT", "/api/runs/%s" % ALDER_RUN, {"label": "new"}, "Labelling a run"),
                ("PUT", runner, {"display_name": "New"}, "Changing a runner"),
                ("DELETE", "%s/builds/%s" % (runner, added["build"]), None, "Removing a build"),
                ("DELETE", runner, None, "Removing a runner"),
                ("DELETE", "/api/runners/maple/leftover", None, "Removing what a source build left")):
            with self.subTest(what=what):
                code, data, _ = self.env.call(method, path, body)
                self.assertEqual(code, 409)
                self.assertEqual(data["error"]["message"], "%s is not possible while your data is copied to another "
                                 "folder. Try again when that is done." % what)
        self.env.registry.cancel_task(task)
        self.env.registry.wait(task, 30)
        self.assertEqual(self.env.call("PUT", runner, {"display_name": "New"})[1]["display_name"], "New")

    def test_home_says_where_a_folder_that_works_is_offered(self):
        from rbench import firstrun
        for breaks, detail in ((True, "why. Step 1 of the setup offers a folder that works"), (False, "why")):
            with mock.patch.object(firstrun, "check_paths", return_value={"ok": False, "breaks_rule": breaks,
                                                                          "problem": "why"}):
                items = self.env.call("GET", "/api/readiness")[1]["items"]
            self.assertEqual((items[0]["id"], items[0]["detail"]), ("data_folder", detail))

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


class Advanced(unittest.TestCase):
    """The Advanced tab's routes beside a benchmark: nothing heavy is read then, and only the table makes the list
    of runs."""

    JOB = {"job": "J20261203T100000Z", "run": None, "index": 1, "of": 1}
    HELD_BACK = ("rbench has not read this run's frames yet, and it does not read them while a benchmark or a "
                 "game runs. They can be shown when it has ended.")

    def setUp(self):
        self.env = Env(self)
        forget_advanced(self)

    def beside_a_job(self):
        return mock.patch.object(self.env.api, "busy", return_value=dict(self.JOB))

    def maker(self):
        spec = importlib.util.spec_from_file_location(
            "rbench_advanced_runs", os.path.join(TESTS, "fixtures", "advanced", "make_runs.py"))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def table(self, body):
        """The table's answer once the list of runs is whole."""
        code, data, _ = self.env.call("POST", "/api/advanced/table", dict(body, fresh=True))
        for _ in range(50):
            self.assertEqual(code, 200, data)
            if not data["index"]["building"]:
                break
            code, data, _ = self.env.call("POST", "/api/advanced/table", body)
        return data

    def test_a_first_reading_is_held_back_beside_a_job(self):
        self.env.copy_runs()
        path = "/api/advanced/runs/%s/candles" % SERIES_RUN
        cache = os.path.join(paths.advanced_cache_dir(self.env.cfg), "frames")
        with self.beside_a_job():
            for route in ("candles", "marks"):
                code, data, _ = self.env.call("GET", "/api/advanced/runs/%s/%s" % (SERIES_RUN, route),
                                              query={"pass": ["1"]})
                self.assertEqual(code, 409, data)
                error_code(self, data, "busy")
                self.assertEqual(data["error"]["message"], self.HELD_BACK)
            self.assertFalse(os.path.isdir(cache) and os.listdir(cache), "no frame file was read")
            # The table and the run still answer: they need no frame file.
            self.assertEqual(self.env.call("POST", "/api/advanced/table", {"rows": "runs"})[0], 200)
            code, run, _ = self.env.call("GET", "/api/advanced/runs/%s" % SERIES_RUN)
            self.assertEqual((code, run["frames_state"]), (200, "not_read"))
        code, first, _ = self.env.call("GET", path, query={"pass": ["1"]})
        self.assertEqual(code, 200, first)
        self.assertEqual(os.listdir(cache), [SERIES_RUN + ".rbfc"])
        with self.beside_a_job():
            code, again, _ = self.env.call("GET", path, query={"pass": ["1"]})
            self.assertEqual(code, 200, again)
            self.assertEqual(again, first, "a run whose frames were read is shown from the cache beside a job too")
            self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s" % SERIES_RUN)[1]["frames_state"], "ready")
            self.assertEqual(self.env.call("POST", "/api/advanced/table", {"rows": "zones"})[0], 200)

    def test_reading_frames_is_refused_beside_a_job(self):
        with self.beside_a_job():
            code, data, _ = self.env.call("POST", "/api/advanced/read", {})
        self.assertEqual(code, 409, data)
        error_code(self, data, "busy")
        self.assertEqual(data["error"]["message"],
                         "Reading frames is not possible while a benchmark runs (job %s)" % self.JOB["job"])
        self.assertEqual(self.env.registry.running(), [])

    def test_the_frames_task_reads_and_ends(self):
        ids = self.maker().write_small(paths.runs_dir(self.env.cfg))
        before = self.table({"rows": "runs"})
        self.assertEqual((before["index"]["runs"], before["index"]["frames_to_read"]), (2, 2))
        self.assertEqual({row["frames_state"] for row in before["data"]}, {"not_read"})
        code, started, _ = self.env.call("POST", "/api/advanced/read", {})
        self.assertEqual(code, 200, started)
        self.assertEqual(sorted(started), ["bytes", "runs", "task"])
        self.assertEqual(started["runs"], 2)
        self.assertEqual(started["bytes"], sum(os.path.getsize(os.path.join(
            paths.runs_dir(self.env.cfg), run_id, "presentmon-frames.csv")) for run_id in ids))
        snapshot = self.env.wait_task(started["task"])
        self.assertEqual((snapshot["kind"], snapshot["status"]), ("frames", "ok"), snapshot)
        self.assertEqual(snapshot["result"], {"read": 2, "of": 2})
        lines = [event["data"].get("line") for event in self.env.emitter.replay(0)
                 if event["type"] == "task_progress" and event["data"]["task"] == started["task"]]
        self.assertEqual(lines, ["1 of 2 runs read", "2 of 2 runs read"])
        for run_id in ids:
            self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s" % run_id)[1]["frames_state"], "ready")
        after = self.table({"rows": "runs", "columns": ["stutters"]})
        self.assertEqual((after["index"]["frames_read"], after["index"]["frames_to_read"]), (2, 0))
        self.assertEqual(sorted(row["cells"][0] for row in after["data"]), [3, 4],
                         "the figures that need every frame are in the table once the frames were read")
        self.assertEqual(self.env.call("POST", "/api/advanced/read", {})[1], {"task": None, "runs": 0, "bytes": 0})

    def test_only_a_table_request_makes_the_index(self):
        """Counted, never timed: beside a job the run's own route makes one entry for itself and stores none, a
        table of some runs makes none, and only a table of all runs works the list off."""
        from rbench import advindex
        runs = paths.runs_dir(self.env.cfg)
        source = os.path.join(FIXTURE_RUN_SETS[1], "20261104T090000Z-alder-a")
        ids = ["202611%02dT090000Z-alder-a" % day for day in range(1, 26)] + [
            "202611%02dT100000Z-alder-a" % day for day in range(1, 26)]
        for run_id in ids:
            shutil.copytree(source, os.path.join(runs, run_id))
        index = self.env.api._advanced_index()
        index.refresh(force=True, make=False)
        self.assertEqual((len(index.pending), len(index.entries)), (50, 0))
        made = mock.Mock(side_effect=advindex.entry_of)
        with self.beside_a_job(), mock.patch.object(advindex, "entry_of", made):
            code, run, _ = self.env.call("GET", "/api/advanced/runs/%s" % ids[7])
            self.assertEqual((code, run.get("run")), (200, ids[7]), run)
            self.assertEqual((len(index.pending), made.call_count), (50, 1))
            code, some, _ = self.env.call("POST", "/api/advanced/table", {"rows": "runs", "runs": ids[:3]})
            self.assertEqual(code, 200, some)
            self.assertEqual((len(index.pending), made.call_count), (50, 1))
            code, every, _ = self.env.call("POST", "/api/advanced/table", {})
            self.assertEqual(code, 200, every)
            self.assertLess(len(index.pending), 50)
            self.assertEqual(made.call_count, 1 + 50 - len(index.pending))
            self.assertEqual(every["index"]["building"], bool(index.pending))

    def test_what_is_refused_before_anything_is_read(self):
        """A question that is put wrongly gets its sentence at once, whatever run it names: nothing is looked up
        and no file is read for it."""
        run = "/api/advanced/runs/20991231T000000Z-none-a"
        scope = "one of pass, lap or whole is required (?pass=3, ?lap=measured or ?whole=1)"
        over = {"runs": [SERIES_RUN], "zone": 2}
        five = ["2026110%dT090000Z-alder-a" % number for number in range(1, 6)]
        table = [
            ("GET", run + "/candles", {}, None, scope),
            ("GET", run + "/candles", {"pass": ["1"], "whole": ["1"]}, None, scope),
            ("GET", run + "/candles", {"pass": ["1.5"]}, None, "pass must be a whole number"),
            ("GET", run + "/candles", {"lap": ["second"]}, None, "lap must be warm or measured"),
            ("GET", run + "/candles", {"pass": ["1"], "step": ["fine"]}, None, "step must be a number"),
            ("GET", run + "/candles", {"pass": ["1"], "want": ["many"]}, None, "want must be a number"),
            ("GET", run + "/candles", {"whole": ["1"], "to": ["nan"]}, None, "to must be a number"),
            ("GET", run + "/frames", {"pass": ["1"]}, None, "from is required"),
            ("GET", run + "/frames", {"pass": ["1"], "from": ["1"]}, None, "to is required"),
            ("GET", run + "/frames", {"pass": ["1"], "from": ["inf"], "to": ["2"]}, None, "from must be a number"),
            ("GET", run + "/marks", {}, None, scope),
            ("GET", run + "/marks", {"lap": ["measured"], "from": ["soon"]}, None, "from must be a number"),
            ("POST", "/api/advanced/overlay", {}, ["a", "list"], "an overlay request must be a JSON object"),
            ("POST", "/api/advanced/overlay", {}, {"zone": 2}, "runs must be a list of run ids"),
            ("POST", "/api/advanced/overlay", {}, {"runs": [], "zone": 2}, "runs must be a list of run ids"),
            ("POST", "/api/advanced/overlay", {}, {"runs": [1, 2], "zone": 2}, "runs must be a list of run ids"),
            ("POST", "/api/advanced/overlay", {}, {"runs": five, "zone": 2},
             "At most 4 runs can be laid over each other, not 5."),
            ("POST", "/api/advanced/overlay", {}, dict(over, base=ALDER_RUN), "base must be one of the runs"),
            ("POST", "/api/advanced/overlay", {}, dict(over, lap="cold"), "lap must be warm or measured"),
            ("POST", "/api/advanced/overlay", {}, dict(over, zone="2"), "zone must be a zone's number"),
            ("POST", "/api/advanced/overlay", {}, dict(over, zone=True), "zone must be a zone's number"),
            ("POST", "/api/advanced/overlay", {}, dict(over, step="1"), "step must be a number"),
            ("POST", "/api/advanced/overlay", {}, dict(over, to=False), "to must be a number"),
            # The JSON reader lets NaN and the infinities through, and whole numbers no float can hold.
            ("POST", "/api/advanced/overlay", {}, dict(over, step=float("nan")), "step must be a number"),
            ("POST", "/api/advanced/overlay", {}, dict(over, to=float("inf")), "to must be a number"),
            ("POST", "/api/advanced/overlay", {}, dict(over, **{"from": float("-inf")}), "from must be a number"),
            ("POST", "/api/advanced/overlay", {}, dict(over, step=10 ** 400), "step must be a number"),
            ("PUT", "/api/advanced/page", {}, {"chart": {"step_s": float("inf")}},
             "the page's settings: chart: step_s must be a number of seconds above 0 and up to 600, or null"),
            ("POST", "/api/advanced/table", {}, ["a", "list"], "a table query must be a JSON object"),
            ("POST", "/api/advanced/read", {}, {"runs": "x"}, "runs must be a list of run ids"),
            ("POST", "/api/advanced/read", {}, {"runs": [1]}, "runs must be a list of run ids"),
            ("PUT", "/api/advanced/page", {}, ["a", "list"], "the page's settings must be a JSON object"),
            ("GET", "/api/advanced/live", {"after": ["soon"]}, None, "after must be a whole number"),
            ("GET", "/api/advanced/live", {"after": ["1.5"]}, None, "after must be a whole number"),
        ]
        with mock.patch.object(self.env.api, "_run_dir", side_effect=AssertionError("no run is looked up")):
            for method, path, query, body, sentence in table:
                with self.subTest(path=path, query=query, body=body):
                    code, data, _ = self.env.call(method, path, body, query)
                    self.assertEqual((code, data["error"]["message"]), (400, sentence))
                    error_code(self, data, "invalid")
        # The table's own numbers: none that is not finite, or too large for a float, becomes a 500.
        for body, sentence in (
                ({"filters": [{"key": "fps", "op": "ge", "value": float("nan")}]}, "fps ge needs a number, not nan"),
                ({"filters": [{"key": "fps", "op": "between", "value": [1, 10 ** 400]}]},
                 "fps between needs a number, not 1" + "0" * 36 + "..."),
                ({"limit": float("inf")}, "limit must be a whole number of 0 or more"),
                ({"offset": float("nan")}, "offset must be a whole number of 0 or more"),
                ({"base": {"kind": "build", "runner": ["alder"], "build": "rel-v1.0.0-0a0a0a0a"}},
                 "base: runner and build must be a runner id and a build key")):
            with self.subTest(body=body):
                code, data, _ = self.env.call("POST", "/api/advanced/table", body)
                self.assertEqual((code, data["error"]["message"]), (400, sentence))
        # A number below 0 is as good as 0 for the live view, and what is not "1" does not ask for measured frames.
        self.assertEqual(self.env.call("GET", "/api/advanced/live", query={"after": ["-3"], "measured": ["0"]})[0], 200)
        # A run that is not there is said after the question itself was understood.
        for path, query in ((run, {}), (run + "/candles", {"pass": ["1"]}), (run + "/marks", {"whole": ["1"]}),
                            (run + "/frames", {"pass": ["1"], "from": ["1"], "to": ["2"]})):
            code, data, _ = self.env.call("GET", path, query=query)
            self.assertEqual((code, data["error"]["message"]), (404, "no run '20991231T000000Z-none-a'"), path)
        code, data, _ = self.env.call("POST", "/api/advanced/overlay", {"runs": ["20991231T000000Z-none-a"], "zone": 1})
        self.assertEqual((code, data["error"]["code"]), (404, "not_found"))

    def test_a_run_whose_own_files_hold_a_thing_of_the_wrong_kind(self):
        """Run folders can come from other people. A run.json with a pass number that is a list or an object, a
        clock_sync that is a number, a counter frequency or a clock pair's counter of 400 digits, or a flight hour
        that is an infinity crashed the routes of that one run (500, the error's own text on the page). Each route
        now answers such a run with one plain sentence where it cannot do its work, and as ever where the odd
        value is none of its business; the error itself goes to the log. A fault of rbench's own code is still
        answered as one."""
        runs = paths.runs_dir(self.env.cfg)
        good = self.maker().write_small(runs)
        frames = "A file of this run holds something rbench cannot use, so its frames cannot be shown " \
                 "(logs\\api.log says what)."
        marks = "A file of this run holds something rbench cannot use, so the marks of its chart cannot be shown " \
                "(logs\\api.log says what)."
        laid = "A file of the run %s holds something rbench cannot use, so it cannot be put on a chart with other " \
               "runs (logs\\api.log says what)."
        # (what is odd, the change of run.json, whether the frames can still be read, the kind of error it raises)
        cases = (("a pass number that is a list", lambda run: run["passes"][0].update({"pass": ["a", "list"]}),
                  False, "TypeError"),
                 ("a pass number that is an object", lambda run: run["passes"][0].update({"pass": {"an": "object"}}),
                  False, "TypeError"),
                 ("clock_sync that is a number", lambda run: run.update(clock_sync=7), True, "TypeError"),
                 ("a counter frequency of 400 digits", lambda run: run.update(qpc_hz=10 ** 400), False,
                  "OverflowError"),
                 ("a clock pair's counter of 400 digits", lambda run: run["clock_sync"][0].update(qpc=10 ** 400), True,
                  "OverflowError"),
                 ("a flight hour that is an infinity",
                  lambda run: run["env"].update(BENCHMARK_P1_FLIGHT_HOUR=float("inf")), True, "OverflowError"))
        logged = []
        self.env.api.on_internal = lambda method, path, error: logged.append(type(error).__name__)
        for number, (what, change, readable, kind) in enumerate(cases):
            odd = "20261203T12%d000Z-alder-a" % number
            shutil.copytree(os.path.join(runs, good[1]), os.path.join(runs, odd))
            path = os.path.join(runs, odd, "run.json")
            with open(path, encoding="utf-8-sig") as handle:
                run = json.load(handle)
            run["id"] = odd
            change(run)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(run, handle)
            of_run = "/api/advanced/runs/%s" % odd
            for name, method, route, body, query, sentence in (
                    ("run", "GET", of_run, None, None, None),
                    ("candles", "GET", of_run + "/candles", None, {"pass": ["3"]}, None if readable else frames),
                    ("candles", "GET", of_run + "/candles", None, {"whole": ["1"]}, None if readable else frames),
                    ("frames", "GET", of_run + "/frames", None, {"pass": ["3"], "from": ["0"], "to": ["1"]},
                     None if readable else frames),
                    ("marks", "GET", of_run + "/marks", None, {"whole": ["1"]}, marks),
                    ("marks", "GET", of_run + "/marks", None, {"pass": ["1"]}, marks),
                    ("overlay", "POST", "/api/advanced/overlay", {"runs": [good[0], odd], "zone": 1}, None,
                     None if readable else laid % odd),
                    ("overlay", "POST", "/api/advanced/overlay", {"runs": [odd, good[0]], "zone": 1}, None,
                     None if readable else laid % odd)):
                with self.subTest(odd=what, route=name, query=query, body=body):
                    del logged[:]
                    code, data, response = self.env.call(method, route, body, query)
                    self.strict(response)
                    if sentence is None:
                        self.assertEqual((code, logged), (200, []), data)
                        continue
                    self.assertEqual(code, 404, data)
                    self.assertEqual(data, {"error": {"code": "not_found", "message": sentence, "unusable": True}})
                    self.assertEqual(logged, [kind], "the error's own text is for the log")
        # The run is a row of the table like the others, and the good runs answer as they did.
        table = self.table({"rows": "runs"})
        self.assertEqual(len(table["data"]), 2 + len(cases))
        self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s/marks" % good[1], query={"whole": ["1"]})[0], 200)
        # Only the kinds of error that odd data raises are answered so. A fault of rbench's own code is a crash
        # that says so (and is logged as one); what the request did wrong is still the request's fault.
        advcache, advchart, advmarks = (api._module(name) for name in ("advcache", "advchart", "advmarks"))
        candles = "/api/advanced/runs/%s/candles" % good[1]
        for target, name, route, query in ((advchart, "candles", candles, {"pass": ["3"]}),
                                           (advcache, "load", "/api/advanced/runs/%s" % good[1], None),
                                           (advmarks, "marks", "/api/advanced/runs/%s/marks" % good[1],
                                            {"pass": ["3"]})):
            for fault in (AttributeError("a fault of the code"), ZeroDivisionError("a fault of the code"),
                          NameError("a fault of the code")):
                with self.subTest(fault=type(fault).__name__, where=name):
                    del logged[:]
                    with mock.patch.object(target, name, side_effect=fault):
                        code, data, _ = self.env.call("GET", route, query=query)
                    self.assertEqual(code, 500, data)
                    error_code(self, data, "internal")
                    self.assertEqual(logged, [type(fault).__name__])
        del logged[:]
        code, data, _ = self.env.call("GET", candles, query={"pass": ["3"], "step": ["7"]})
        self.assertEqual((code, data["error"]["code"], logged), (400, "invalid", []), data)
        self.assertIn("step_s must be one of", data["error"]["message"])

    def strict(self, response):
        """An answer's bytes read the way a browser reads them: NaN and the infinities are no JSON."""
        def refused(name):
            raise AssertionError("the answer holds %s: no browser can read it" % name)
        return json.loads(response.payload().decode("utf-8"), parse_constant=refused)

    def test_one_odd_run_folder_leaves_every_answer_readable(self):
        """A run folder from elsewhere, or a damaged file: a list or an object where rbench writes a text, and
        numbers that are none (Python's reader takes Infinity, NaN and 1e999). The folder is one row among the
        others, and no answer of any route holds a number a browser cannot read: the page would wait for ever."""
        runs = paths.runs_dir(self.env.cfg)
        good = self.maker().write_small(runs)
        odd = "20261203T120000Z-alder-a"
        shutil.copytree(os.path.join(runs, good[0]), os.path.join(runs, odd))

        def edit(name, change):
            path = os.path.join(runs, odd, name)
            with open(path, encoding="utf-8-sig") as handle:
                data = json.load(handle)
            change(data)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
        edit("run.json", lambda run: (run.update(id=odd, tool_version=["2"], label=float("nan")),
                                      run["machine"].update(display=["3840x2160@60"], driver={"version": 1}),
                                      run["memory"].update(vram_peak_mb=float("inf"), card_mb=float("inf"))))
        edit("results.json", lambda results: results.update(fps_mean_of_zones=float("inf"),
                                                            frame_source={"name": "PresentMon"}))
        with open(os.path.join(runs, odd, "run.json"), encoding="utf-8") as handle:
            self.assertIn("Infinity", handle.read(), "the file really holds what no browser reads")
        table = self.table({"rows": "runs", "columns": ["fps", "vram_mb", "card_share_pct", "cond_display"],
                            "base": {"kind": "build_before"}})
        self.assertEqual(sorted(row["run"] for row in table["data"]), sorted(good + [odd]))
        row = next(row for row in table["data"] if row["run"] == odd)
        self.assertEqual(row["cells"], [None, None, None, '["3840x2160@60"]'])
        asked = [("POST", "/api/advanced/table", {"rows": "runs"}, None),
                 ("POST", "/api/advanced/table", {"rows": "zones", "runs": good, "base": {"kind": "run", "id": odd}},
                  None),
                 ("GET", "/api/advanced/runs/%s" % odd, None, None),
                 ("GET", "/api/advanced/runs/%s" % good[1], None, None),
                 ("GET", "/api/advanced/runs/%s/candles" % odd, None, {"pass": ["3"]}),
                 ("GET", "/api/advanced/runs/%s/marks" % odd, None, {"whole": ["1"]}),
                 ("POST", "/api/advanced/overlay", {"runs": [good[1], odd], "zone": 1}, None),
                 ("POST", "/api/advanced/read", {}, None),
                 ("GET", "/api/runs", None, None), ("GET", "/api/runs/%s" % odd, None, None),
                 ("POST", "/api/compare", {"runs": good + [odd]}, None)]
        for method, path, body, query in asked:
            with self.subTest(route="%s %s" % (method, path), body=body):
                code, _data, response = self.env.call(method, path, body, query)
                self.assertEqual(code, 200, response.data)
                self.strict(response)
        self.env.registry.cancel_all(30)
        # The writer itself, on what a handler may hand it: null where a number is none, everything else as it was.
        answer = api.Response({"a": [1.5, float("nan"), {"b": float("-inf"), "c": "Infinity", "d": (2, float("inf"))}],
                               "e": None, "f": True})
        self.assertEqual(self.strict(answer), {"a": [1.5, None, {"b": None, "c": "Infinity", "d": [2, None]}],
                                               "e": None, "f": True})

    def test_a_run_that_did_not_end_can_be_shown(self):
        """rbench was ended hard while a run flew: its record says "running" for ever, and nothing flies. The page
        shows what was recorded, where a run that really flies is refused with its sentence."""
        from rbench import advcache
        runs = paths.runs_dir(self.env.cfg)
        ended, flying = self.maker().write_small(runs)
        for run_id in (ended, flying):
            path = os.path.join(runs, run_id, "run.json")
            with open(path, encoding="utf-8-sig") as handle:
                record = json.load(handle)
            record["status"] = "running"
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
        lock_path = advcache.lock_of(paths.advanced_cache_dir(self.env.cfg))
        self.assertEqual(lock_path, os.path.join(self.env.work, "LIVE-RUN.lock"))
        with open(lock_path, "w", encoding="utf-8") as handle:        # the live run of this data folder
            json.dump({"pid": os.getpid(), "run_id": flying}, handle)
        table = self.table({"rows": "runs"})
        self.assertEqual({row["run"]: (row["status"], row["frames_state"]) for row in table["data"]},
                         {ended: ("did_not_end", "not_read"), flying: ("running", "live")})
        self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s" % ended)[1]["status"], "did_not_end")
        code, answer, _ = self.env.call("GET", "/api/advanced/runs/%s/candles" % flying, query={"pass": ["3"]})
        self.assertEqual((code, answer["error"]["message"]),
                         (409, "This run is still being flown. Its frames can be shown when it has ended."))
        # While the other run flies, no frame file is read for the first time: the page says that, and not that
        # the run that ended is being flown.
        code, answer, _ = self.env.call("GET", "/api/advanced/runs/%s/candles" % ended, query={"pass": ["3"]})
        self.assertEqual((code, answer["error"]["message"]), (409, self.HELD_BACK))
        os.remove(lock_path)
        # Nothing flies any more: neither run ended as it should, and both can be read.
        code, answer, _ = self.env.call("GET", "/api/advanced/runs/%s/candles" % ended, query={"pass": ["3"]})
        self.assertEqual((code, answer.get("run")), (200, ended), answer)
        table = self.table({"rows": "runs"})
        self.assertEqual({row["run"]: (row["status"], row["frames_state"]) for row in table["data"]},
                         {ended: ("did_not_end", "ready"), flying: ("did_not_end", "not_read")})
        code, started, _ = self.env.call("POST", "/api/advanced/read", {})
        self.assertEqual((code, started.get("runs")), (200, 1), started)
        self.assertEqual(self.env.wait_task(started["task"])["result"], {"read": 1, "of": 1})

    def test_the_frames_task_stops_when_a_benchmark_starts(self):
        """A job may start beside the task (it is no heavy task): the task then reads no further frame file. The
        job starts when the first run has been read: counted, never timed."""
        from rbench import advcache
        ids = self.maker().write_small(paths.runs_dir(self.env.cfg))
        self.table({"rows": "runs"})
        busy = mock.Mock(return_value=None)
        real = advcache.get

        def read_and_start_a_job(*args, **more):
            found = real(*args, **more)
            busy.return_value = dict(self.JOB)
            return found
        with mock.patch.object(self.env.api, "busy", busy), \
                mock.patch.object(advcache, "get", side_effect=read_and_start_a_job) as get:
            code, started, _ = self.env.call("POST", "/api/advanced/read", {})
            self.assertEqual((code, started.get("runs")), (200, 2), started)
            snapshot = self.env.wait_task(started["task"])
        self.assertEqual((snapshot["status"], get.call_count), ("ok", 1), snapshot)
        self.assertEqual(snapshot["result"], {"read": 1, "of": 2,
                                              "message": "Stopped: a benchmark or a game started. 1 of 2 runs "
                                                         "were read."})
        cache = os.path.join(paths.advanced_cache_dir(self.env.cfg), "frames")
        self.assertEqual(len(os.listdir(cache)), 1)
        self.assertEqual(len(ids), 2)

    def test_a_run_the_frames_task_cannot_read_is_named_without_its_folder(self):
        """The task's lines are shown on the page. A system error names the frame file with its whole path, and so
        with the user's folders: the line keeps the run and the system's reason."""
        from rbench import advcache
        runs = paths.runs_dir(self.env.cfg)
        ids = self.maker().write_small(runs)
        self.table({"rows": "runs"})

        def denied(_cache, folder, **_more):
            raise PermissionError(13, "Permission denied", os.path.join(folder, "presentmon-frames.csv"))
        with mock.patch.object(advcache, "get", side_effect=denied):
            started = self.env.call("POST", "/api/advanced/read", {})[1]
            snapshot = self.env.wait_task(started["task"])
        self.assertEqual((snapshot["status"], snapshot["result"]), ("ok", {"read": 0, "of": 2, "message":
                         "0 of 2 runs were read. 2 could not be read: select one of them in the table to see why."}),
                         snapshot)
        lines = [event["data"].get("line") for event in self.env.emitter.replay(0)
                 if event["type"] == "task_progress" and event["data"]["task"] == started["task"]]
        self.assertEqual(sorted(lines), sorted(["%s: Permission denied" % run_id for run_id in ids]
                                               + ["0 of 2 runs read"] * 2))
        for line in lines:
            self.assertNotIn(os.path.basename(self.env.root), line)
            self.assertNotIn("presentmon-frames.csv", line)

    def test_the_frames_task_says_a_plain_sentence_for_a_run_with_a_thing_of_the_wrong_kind(self):
        """The task's lines are shown on the page. A run whose run.json holds a pass number that is a list gave the
        line the error's own text ("unhashable type: 'list'") and the log nothing. The line now says what the five
        routes of one run say, the error goes to the log with the run's name, and the other runs are still read. A
        run whose frame file is gone keeps the sentence it always had, and nothing of it goes to the log."""
        from rbench import advcache
        runs = paths.runs_dir(self.env.cfg)
        good = self.maker().write_small(runs)
        odd, bare = "20261203T120000Z-alder-a", "20261203T130000Z-alder-a"
        for run_id in (odd, bare):
            shutil.copytree(os.path.join(runs, good[1]), os.path.join(runs, run_id))
            path = os.path.join(runs, run_id, "run.json")
            with open(path, encoding="utf-8-sig") as handle:
                run = json.load(handle)
            run["id"] = run_id
            if run_id == odd:
                run["passes"][0]["pass"] = ["a", "list"]
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(run, handle)
        self.assertEqual(self.table({"rows": "runs"})["index"]["frames_to_read"], 4)
        logged = []
        self.env.api.on_internal = lambda method, path, error: logged.append((method, path, type(error).__name__))
        real = advcache.get

        def get(cache, folder, **more):         # the reader's own answer for a frame file that is gone by now
            if os.path.basename(folder) == bare:
                raise advcache.NotFound(advcache.NO_FRAME_FILE)
            return real(cache, folder, **more)
        with mock.patch.object(advcache, "get", side_effect=get):
            started = self.env.call("POST", "/api/advanced/read", {})[1]
            self.assertEqual(started.get("runs"), 4, started)
            snapshot = self.env.wait_task(started["task"])
        # The page's box keeps only the last lines of a task, so the end says that runs were left, and how to see why.
        self.assertEqual((snapshot["status"], snapshot["result"]), ("ok", {"read": 2, "of": 4, "message":
                         "2 of 4 runs were read. 2 could not be read: select one of them in the table to see why."}),
                         snapshot)
        lines = [event["data"].get("line") for event in self.env.emitter.replay(0)
                 if event["type"] == "task_progress" and event["data"]["task"] == started["task"]]
        named = [line for line in lines if not line.endswith("of 4 runs read")]
        self.assertEqual(sorted(named), [
            "%s: A file of this run holds something rbench cannot use, so its frames cannot be read "
            "(logs\\api.log says what)." % odd,
            "%s: %s" % (bare, advcache.NO_FRAME_FILE)])
        self.assertEqual(logged, [("POST", "/api/advanced/read (run %s)" % odd, "TypeError")],
                         "the error's own text is for the log, and only for a file of the wrong kind")
        self.assertEqual(lines[-1], "2 of 4 runs read")
        for run_id in good:
            self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s" % run_id)[1]["frames_state"], "ready")

    def test_beside_a_job_the_list_gets_a_tenth_of_its_time_and_no_large_log(self):
        """What the table's handler hands the list of runs: half a second for making entries and leave to read
        every log while nothing is measured; beside a job a twentieth of a second, no large log, and entries only
        for a request for all runs."""
        self.maker().write_small(paths.runs_dir(self.env.cfg))
        index = self.env.api._advanced_index()
        some = {"rows": "runs", "runs": ["20991231T000000Z-none-a"]}
        timed = [{"id": "T1", "kind": "timed", "status": "running"}]
        with mock.patch.object(index, "refresh", wraps=index.refresh) as refresh:
            self.assertEqual(self.env.call("POST", "/api/advanced/table", {"rows": "runs", "fresh": True})[0], 200)
            self.assertEqual(self.env.call("POST", "/api/advanced/table", some)[0], 200)
            with self.beside_a_job():
                self.assertEqual(self.env.call("POST", "/api/advanced/table", {"rows": "runs"})[0], 200)
                self.assertEqual(self.env.call("POST", "/api/advanced/table", some)[0], 200)
            # A timed run or Play once measures too, though no job runs and no lock of another program is held.
            with mock.patch.object(self.env.registry, "running",
                                   side_effect=lambda kinds=None, runner=None: timed if kinds else []):
                self.assertEqual(self.env.call("POST", "/api/advanced/table", some)[0], 200)
        self.assertEqual([call.kwargs for call in refresh.call_args_list], [
            {"force": True, "budget_s": 0.5, "make": True, "read_logs": True},
            {"force": False, "budget_s": 0.5, "make": True, "read_logs": True},
            {"force": False, "budget_s": 0.05, "make": True, "read_logs": False},
            {"force": False, "budget_s": 0.05, "make": False, "read_logs": False},
            {"force": False, "budget_s": 0.05, "make": False, "read_logs": False}])

    def test_a_large_log_of_the_game_is_not_read_beside_a_job(self):
        """The run's own route, the marks and the table each read the game's log; a large one costs a tenth of a
        second and more. Beside a benchmark none of the three reads it, and each does once nothing is measured.
        Counted on the reader's calls, with every log made "large"."""
        from rbench import logcheck
        waits = "rbench reads the game's log of this run when no benchmark or game runs any more."
        runs = paths.runs_dir(self.env.cfg)
        ids = self.maker().write_small(runs)
        run = "/api/advanced/runs/%s" % ids[1]
        with mock.patch.object(logcheck, "QUIET_LOG_BYTES", 10), \
                mock.patch.object(logcheck, "read_log", wraps=logcheck.read_log) as read_log:
            self.assertEqual(self.env.call("GET", run + "/candles", query={"pass": ["3"]})[0], 200)
            self.assertEqual(read_log.call_count, 0, "the frames are kept: the marks need no first reading from here")
            with self.beside_a_job():
                self.assertEqual(self.env.call("GET", run)[0], 200)
                code, marks, _ = self.env.call("GET", run + "/marks", query={"pass": ["3"]})
                self.assertEqual((code, marks["sources"]["game"], marks["series"]["game"]),
                                 (200, {"known": False, "text": waits}, {"known": False, "text": waits}))
                code, table, _ = self.env.call("POST", "/api/advanced/table", {
                    "rows": "runs", "columns": ["shader_reports"], "fresh": True})
                self.assertEqual((code, table["index"]["read"], [row["cells"] for row in table["data"]]),
                                 (200, 2, [[None], [None]]))
                self.assertEqual(table["notes"], ["rbench reads the game's log of some of these runs when no benchmark "
                                                  "or game runs any more."])
                self.assertEqual(read_log.call_count, 0, "beside a benchmark no large log was read")
            # Nothing is measured any more: the marks read it once and keep it, the table reads each run's once.
            code, marks, _ = self.env.call("GET", run + "/marks", query={"pass": ["3"]})
            self.assertEqual((code, marks["sources"]["game"]["known"], read_log.call_count), (200, True, 1))
            self.assertEqual(self.env.call("GET", run + "/marks", query={"whole": ["1"]})[0], 200)
            self.assertEqual(read_log.call_count, 1)
            table = self.table({"rows": "runs", "columns": ["shader_reports"]})
            self.assertEqual((read_log.call_count, table["notes"]), (3, []))
            self.assertNotIn(None, [row["cells"][0] for row in table["data"]])
            # The run's own route makes an entry for itself when the list has none of the run: with the log now.
            api._module("advindex").forget()
            os.remove(os.path.join(paths.advanced_cache_dir(self.env.cfg), "index.jsonl"))
            self.assertEqual(self.env.call("GET", run)[0], 200)
            self.assertEqual(read_log.call_count, 4)
            with self.beside_a_job():
                self.assertEqual(self.env.call("GET", run)[0], 200)
            self.assertEqual(read_log.call_count, 4)

    def test_a_timed_run_and_play_once_count_as_measuring(self):
        """No job runs and no other program holds the data folder, yet a timed run or Play once is on: a first
        reading of a frame file is held back, and the Live view, which follows a job's flights only, answers that
        nothing of it flies instead of showing the run that flew last."""
        from rbench import advlive
        self.env.copy_runs()
        feed = advlive.open("20261224T080000Z-alder-a", "J20261224T075900Z", {"id": "20261224T080000Z-alder-a",
                                                                              "qpc_hz": 10_000_000})
        feed.end()
        self.assertEqual(self.env.call("GET", "/api/advanced/live")[1]["state"], "ended")
        for kind in ("timed", "play"):
            tasks_ = [{"id": "T1", "kind": kind, "status": "running"}]
            with self.subTest(kind=kind), mock.patch.object(
                    self.env.registry, "running",
                    side_effect=lambda kinds=None, runner=None: tasks_ if kinds and kind in kinds else []):
                self.assertIsNone(self.env.api.busy())
                code, data, _ = self.env.call("GET", "/api/advanced/runs/%s/candles" % SERIES_RUN,
                                              query={"pass": ["1"]})
                self.assertEqual((code, data["error"]["message"]), (409, self.HELD_BACK))
                code, live, _ = self.env.call("GET", "/api/advanced/live", query={"measured": ["1"]})
                self.assertEqual((code, live["state"], live["run"], live["points"], len(live)),
                                 (200, "idle", None, [], 21))
        self.assertEqual(self.env.call("GET", "/api/advanced/live")[1]["state"], "ended")
        self.assertEqual(self.env.call("GET", "/api/advanced/runs/%s/candles" % SERIES_RUN, query={"pass": ["1"]})[0],
                         200)

    def test_measured_frames_are_asked_for_only_when_the_page_says_so(self):
        """The frame file of a flying run may be opened only for a request that says measured=1 (the page says it
        only while the user's switch is on). What the route hands the feed: counted on the feed's own answer."""
        from rbench import advlive
        asked = []

        def answer(after=0, measured=False, estimate_left_s=None, practice=False):
            asked.append((after, measured))
            return advlive.idle(estimate_left_s, practice)
        with mock.patch.object(advlive, "answer", side_effect=answer):
            for value in (None, "", "0", "false", "no", "off", "2", "measured", " 0 "):
                query = {"after": ["7"]} if value is None else {"after": ["7"], "measured": [value]}
                self.assertEqual(self.env.call("GET", "/api/advanced/live", query=query)[0], 200, value)
            self.assertEqual(asked, [(7, False)] * 9, "nothing but a yes opens the frame file")
            del asked[:]
            for value in ("1", "true", "yes", "on", "TRUE"):
                self.assertEqual(self.env.call("GET", "/api/advanced/live", query={"measured": [value]})[0], 200)
            self.assertEqual(asked, [(0, True)] * 5)
            del asked[:]
            self.env.call("GET", "/api/advanced/live", query={"after": ["-3"], "measured": ["1"]})
            self.assertEqual(asked, [(0, True)], "a number below 0 is as good as 0")

    def test_the_table_counts_the_frames_still_to_read_after_a_chart_read_a_run(self):
        """The button "Read the frames of N runs" takes N from the table's index.frames_to_read. A chart route that
        reads a run's frames for the first time must be counted there at once: the task would read one run less."""
        runs = self.maker().write_small(paths.runs_dir(self.env.cfg))
        self.assertEqual(len(runs), 2)
        body = {"rows": "runs", "columns": ["stutters"]}
        first = self.table(body)
        self.assertEqual((first["index"]["frames_read"], first["index"]["frames_to_read"]), (0, 2), first["index"])
        self.assertEqual(sorted(row["frames_state"] for row in first["data"]), ["not_read", "not_read"],
                         first["data"])
        newest = sorted(runs)[-1]
        code, candles, _ = self.env.call("GET", "/api/advanced/runs/%s/candles" % newest, query={"pass": ["2"]})
        self.assertEqual(code, 200, candles)
        # No "fresh", no wait: the very next table answer, as the page asks it after the chart's answer.
        code, after, _ = self.env.call("POST", "/api/advanced/table", body)
        self.assertEqual((code, after["index"]["frames_read"], after["index"]["frames_to_read"]), (200, 1, 1),
                         after["index"])
        self.assertEqual({row["run"]: row["frames_state"] for row in after["data"]}[newest], "ready", after["data"])
        # The task then reads the one that is left, and says so.
        code, task, _ = self.env.call("POST", "/api/advanced/read", {})
        self.assertEqual(code, 200, task)
        record = self.env.wait_task(task["task"])
        self.assertEqual((record["status"], record["result"]["read"], record["result"]["of"]), ("ok", 1, 1), record)
        self.assertEqual(self.env.call("POST", "/api/advanced/table", body)[1]["index"]["frames_to_read"], 0)

    def test_measured_frames_are_offered_in_fake_mode_with_a_growing_frame_file_only(self):
        """What the dialog "Page settings" goes by when it offers "Measured frames while a run flies": the state
        of measured frames in the live answer while nothing flies. Only "off" has a switch. A real rbench is told
        "locked" whatever the environment says: its recorder keeps the frame file for itself."""
        seen = []                       # every answer whole: a state that is not the expected one is told with it

        def state(grow, fake=True):
            environ = {key: value for key, value in os.environ.items() if key != "RBENCH_FAKE_GROW"}
            if grow is not None:
                environ["RBENCH_FAKE_GROW"] = grow
            with mock.patch.dict(os.environ, environ, clear=True), mock.patch.dict(self.env.cfg, {"fake": fake}):
                code, data, _ = self.env.call("GET", "/api/advanced/live",
                                              query={"after": ["2147483647"], "measured": ["0"]})
            self.assertEqual((code, data["state"], data["frames"]["note"]), (200, "idle", None), data)
            seen.append({"RBENCH_FAKE_GROW": grow, "fake": fake, "answer": data})
            return data["frames"]["state"]
        self.assertEqual((state(None), state("0"), state("1")), ("practice", "practice", "off"), seen)
        self.assertEqual((state(None, fake=False), state("1", fake=False)), ("locked", "locked"), seen)
        # While a timed run or Play once holds the PC the answer is the idle one, and says the same.
        with mock.patch.object(self.env.registry, "running", side_effect=lambda kinds=None, runner=None: [
                {"id": "T1", "kind": "timed", "status": "running"}] if kinds and "timed" in kinds else []):
            self.assertEqual((state("1"), state(None), state("1", fake=False)), ("off", "practice", "locked"), seen)

    def test_settings_that_cannot_be_written_are_told_in_a_sentence(self):
        """No rights, a full disk: the page's save is answered with a plain sentence that names the file without
        its folder, never with a 500, and no half of a file is left."""
        from rbench import advpage
        path = paths.advanced_page_path(self.env.cfg)
        denied = PermissionError(13, "Permission denied", path)
        with mock.patch.object(advpage.fileio, "replace", side_effect=denied):
            code, data, _ = self.env.call("PUT", "/api/advanced/page", {"watch": []})
        self.assertEqual(code, 403, data)
        error_code(self, data, "refused")
        self.assertEqual(data["error"]["message"],
                         "the file advanced-page.json in rbench's data folder could not be written (Permission denied)")
        folder = os.path.dirname(path)
        self.assertEqual([name for name in os.listdir(folder) if name.startswith("advanced-page")], [])
        self.assertEqual(self.env.call("GET", "/api/advanced/page")[1]["saved"], False)
        code, data, _ = self.env.call("PUT", "/api/advanced/page", {"watch": []})
        self.assertEqual((code, data.get("saved")), (200, True), data)

    def test_the_new_errors_carry_the_names_the_api_knows(self):
        """api.translate goes by the name of an error's class: a class of another name would come out as 500."""
        from rbench import advcache, advchart, advindex, advpage
        for error, status, code in ((advcache.Busy("x"), 409, "busy"), (advcache.NotFound("x"), 404, "not_found"),
                                    (advchart.UsageError("x"), 400, "invalid"),
                                    (advchart.NotFound("x"), 404, "not_found"),
                                    (advindex.UsageError("x"), 400, "invalid"),
                                    (advindex.NotFound("x"), 404, "not_found"),
                                    (advpage.ConfigError("x"), 400, "invalid")):
            with self.subTest(error=type(error).__module__ + "." + type(error).__name__):
                found = api.translate(error)
                self.assertEqual((found.status, found.code, found.message), (status, code, "x"))

    def test_no_handler_refreshes_without_a_budget(self):
        """Read as text: every refresh of the list of runs in api.py is told how long it may take, or that it may
        make no entry. A handler that refreshed without either would make every entry in one go, beside a job too."""
        with open(api.__file__, encoding="utf-8") as handle:
            text = handle.read()
        calls = []
        for found in re.finditer(r"\.refresh\(", text):
            depth, end = 1, found.end()
            while depth:
                depth += {"(": 1, ")": -1}.get(text[end], 0)
                end += 1
            calls.append(text[found.end():end - 1])
        self.assertGreaterEqual(len(calls), 4, "the table, the reading of frames, a run and several runs")
        for arguments in calls:
            self.assertTrue("budget_s=" in arguments or "make=False" in arguments, arguments)
        self.assertNotIn(".refresh(", inspect.getsource(api.Api._advanced_frames))
        self.assertIn("budget_s=self._advanced_budget()", inspect.getsource(api.Api.advanced_table))


class AgreedHosts(unittest.TestCase):
    """The hosts of a download from another site than GitHub: what the page sends is what the library gets, and a
    question of the library reaches the page with the task's record."""

    def setUp(self):
        self.env = Env(self)
        self.env.cfg["fake"] = False
        added, _exe = self.env.add_runner("alder")
        self.runner = added["runner"]
        record = self.env.library.get_runner(self.env.cfg, self.runner)
        record["source"] = {"kind": "github-release", "repo": "forge.example.org/example/alder"}
        self.env.library._save_runner(self.env.cfg, record)
        self.given = []

        def add_release(cfg, repo, progress=None, cancel=None, **options):
            self.given.append((repo, options.get("tag"), options.get("hosts"), options.get("named_by")))
            raise forge.HostsNeeded("forge.example.org", {"tag": "v1.2.0"}, {"name": "a.zip"}, ["forge.example.org"])
        from rbench import forge
        patcher = mock.patch.object(self.env.library, "add_release", add_release)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_hosts_go_to_the_library_and_its_question_to_the_page(self):
        hosts = ["forge.example.org", "files.example.com"]
        for path, body, by in (
                ("/api/runners", {"kind": "release", "repo": "https://forge.example.org/example/alder",
                                  "named_by": "https://github.com/example/alder"}, "example/alder"),
                ("/api/runners/%s/update" % self.runner, {"kind": "release"}, None)):
            for sent in (hosts, None):
                asked = dict(body, tag="v1.2.0", **({"hosts": sent} if sent else {}))
                code, data, _ = self.env.call("POST", path, asked)
                self.assertEqual(code, 200, data)
                ended = self.env.wait_task(data["task"])
                self.assertEqual(self.given.pop(), ("forge.example.org/example/alder", "v1.2.0", sent, by))
                self.assertEqual((ended["status"], ended["result"]), ("failed", {
                    "hosts": ["forge.example.org"], "tag": "v1.2.0", "asset": "a.zip", "site": "forge.example.org"}))

    def test_only_names_of_public_hosts_are_taken(self):
        for hosts in ("forge.example.org", [1], ["localhost"], ["192.0.2.7"], ["files.example.com:8443"],
                      ["https://files.example.com"], {"a": 1}):
            for path in ("/api/runners", "/api/runners/%s/update" % self.runner):
                code, data, _ = self.env.call("POST", path, {
                    "kind": "release", "repo": "forge.example.org/example/alder", "hosts": hosts})
                self.assertEqual(code, 400, hosts)
                error_code(self, data, "invalid")
        self.assertEqual(self.given, [])


class AgreedRuntime(unittest.TestCase):
    """The further Direct3D 12 runtime that a runner may need: only the page's word that the user has read of it reaches
    the library as his yes, on every way that adds a build, and the library's question reaches the page."""

    def test_the_yes_goes_to_the_library_and_its_question_to_the_page(self):
        env = Env(self)
        env.cfg["fake"] = False
        added, exe = env.add_runner("alder")
        record = env.library.get_runner(env.cfg, added["runner"])
        record["source"] = dict(record["source"], repo="example/alder")
        env.library._save_runner(env.cfg, record)
        given = []

        def asks(name):
            def add(*_args, **options):
                given.append((name, options["runtime"]))
                raise env.library.RuntimeNeeded("Words.", {"kind": name})
            return add

        for name in ("add_picked", "add_release", "add_source"):
            patcher = mock.patch.object(env.library, name, asks(name))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(env.library, "plan_source", lambda *_args: {})
        patcher.start()
        self.addCleanup(patcher.stop)
        update = "/api/runners/%s/update" % added["runner"]
        for path, body, name in (
                ("/api/runners", {"kind": "picked", "path": exe}, "add_picked"),
                ("/api/runners", {"kind": "release", "repo": "example/alder"}, "add_release"),
                ("/api/runners", {"kind": "source", "plan": {"repo": "example/alder"}}, "add_source"),
                (update, {"kind": "picked"}, "add_picked"), (update, {"kind": "release"}, "add_release"),
                (update, {"kind": "rebuild", "ref": "main"}, "add_source")):
            for sent, taken in ((None, False), (True, True), ("yes", False)):
                with self.subTest(path=path, kind=body["kind"], sent=sent):
                    code, data, _ = env.call("POST", path, dict(body, **({"runtime": sent} if sent else {})))
                    self.assertEqual(code, 200, data)
                    ended = env.wait_task(data["task"])
                    self.assertEqual(given.pop(), (name, taken))
                    self.assertEqual((ended["status"], ended["result"]),
                                     ("failed", {"runtime": "Words.", "again": {"kind": name}}))


class Launcher(unittest.TestCase):
    """"Open launcher" from the press to the start. In these tests only the start is made up: elevate.open_program."""

    def setUp(self):
        from rbench import elevate, launchers
        self.env, self.launchers = Env(self), launchers
        self.started, self.open = [], []
        for target, name, value in ((elevate, "open_program", lambda exe, owner=None: self.started.append(exe)),
                                    (launchers, "_processes", lambda: list(self.open)),
                                    (savefinder, "ANSWER_S", 60.0)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.runner = self.env.add_runner("rowan")[0]["runner"]
        self.env.cfg["fake"] = False
        self.path = "/api/runners/%s/launcher" % self.runner
        self.mine = pe_builder.write_file(os.path.join(self.env.root, "src", "my launcher.exe"),
                                          pe_builder.launcher_pe("Rowan launcher"))

    def post(self, action, code=200, **body):
        status, data, response = self.env.call("POST", self.path, dict(body, action=action))
        self.assertEqual(status, code, data)
        self.assertNotIn(os.path.basename(self.env.root), response.payload().decode("utf-8"), "a path for the page")
        return data

    def release(self):
        """The runner's build is of a release whose zip, with a launcher in it, is in the library's downloads."""
        import hashlib
        import zipfile
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("rowan/rowan-launcher.exe", pe_builder.launcher_pe("Rowan launcher"))
            archive.writestr("rowan/rowan.exe", pe_builder.runner_pe("LARP"))
        library, sha256 = self.env.library, hashlib.sha256(packed.getvalue()).hexdigest()
        pe_builder.write_file(os.path.join(library.downloads_dir(self.env.cfg), sha256 + ".zip"), packed.getvalue())
        key = library.default_build(self.env.cfg, self.runner)
        record = os.path.join(library.build_dir(self.env.cfg, self.runner, key), "build.json")
        library.write_json(record, dict(library.read_json(record), source={
            "kind": "release", "tag": "v1.2.0", "asset": "rowan-win64.zip", "asset_sha256": sha256}))

    def take(self, **more):
        ask = self.post("look")["ask"]
        offer = ask["offer"]
        return self.post("take", **dict({"program": offer["programs"][0]["program"], "copy": ask["copy"],
                                         "older": ask["older"]}, **dict(offer["take"], **more)))["task"]

    def test_the_first_press_asks_and_the_next_ones_start_it(self):
        self.release()
        ask = self.post("open")["ask"]
        self.assertEqual((ask["why"], ask["offer"]["programs"][0]["name"], self.started),
                         ("found", "rowan-launcher.exe", []))
        before = self.env.emitter.seq
        task = self.env.wait_task(self.take())
        self.assertEqual((task["kind"], task["runner"], task["status"]), ("launcher", self.runner, "ok"))
        self.assertEqual(task["result"], {"opened": "rowan-launcher.exe", "message": "Started rowan-launcher.exe."})
        self.assertIn("runners_changed", [event["type"] for event in self.env.emitter.replay(before)])
        copy = os.path.join(paths.play_dir(self.env.cfg), self.runner, "launcher", "1", "rowan")
        self.assertEqual(self.started, [os.path.join(copy, "rowan-launcher.exe")])
        self.assertEqual(self.post("open"), {"opened": "rowan-launcher.exe", "again": False})
        [entry] = [item for item in self.env.call("GET", "/api/runners")[1] if item["id"] == self.runner]
        self.assertEqual(entry["launcher"], {"name": "rowan-launcher.exe", "tag": "v1.2.0", "copy": True})
        self.assertEqual({key: value for key, value in self.post("info").items() if key != "bytes"},
                         {"name": "rowan-launcher.exe", "tag": "v1.2.0", "copy": True, "holds": None, "older": False})
        self.assertEqual(self.post("folder"), {})
        self.assertEqual(self.env.bridge.calls[-1], ("open_path", copy), "never the program: that would start it")
        self.assertIn("has changed since you were asked", self.post("remove", 403)["error"]["message"])
        self.assertEqual(self.env.trash.items, [], "the page did not say that it goes")
        self.assertEqual(self.post("remove", copy=True), {"left": "gone"})
        self.assertEqual(self.env.trash.items, [os.path.dirname(copy)])

    def test_practice_mode_unpacks_and_starts_nothing(self):
        self.release()
        self.env.cfg["fake"] = True
        task = self.env.wait_task(self.take())
        self.assertEqual((task["status"], task["result"]), ("ok", {"opened": "rowan-launcher.exe", "message":
                         "Fake mode: rowan-launcher.exe would start now. Nothing was started."}))
        self.assertEqual(self.post("open"), {"opened": "rowan-launcher.exe", "simulated": True})
        self.assertEqual(self.started, [])

    def test_the_users_own_is_chosen_in_windows_dialog_and_started(self):
        opened_in = []
        pick = self.env.bridge.pick_file
        self.env.bridge.pick_file = lambda title, filters, folder=None: opened_in.append(folder) or pick(title, filters)
        self.env.bridge.answer("file", self.mine)
        self.assertEqual(self.post("choose"), {"opened": "my launcher.exe", "again": False})
        self.assertEqual((self.started, self.env.bridge.calls[-1]), ([self.mine], ("pick_file",
                                                                                   "Choose the runner's launcher")))
        self.assertEqual(opened_in, [os.path.join(self.env.root, "src", "rowan")], "where the runner was picked")
        self.env.bridge.answer("file", os.path.join(self.env.work, "library", "library.json"))
        self.assertIn("one of rbench's own files", self.post("choose", 403)["error"]["message"])
        self.assertEqual(self.post("open")["opened"], "my launcher.exe", "a refusal changes nothing")

    def test_one_that_was_chosen_stays_the_runners_when_windows_does_not_start_it(self):
        from rbench import elevate
        self.env.bridge.answer("file", self.mine)
        with mock.patch.object(elevate, "open_program", side_effect=elevate.ElevationDeclined("constructed")):
            self.assertEqual(self.post("choose", 403)["error"], {
                "code": "elevation_declined", "chosen": True, "message": "Windows did not start my launcher.exe, "
                "because its question was answered with no. Press Open launcher to try again."})
        self.assertEqual(self.post("open")["opened"], "my launcher.exe")
        self.env.bridge.answer("file", self.mine)
        with mock.patch.object(elevate, "open_program", side_effect=OSError(2, "constructed: not found")):
            self.assertEqual(self.post("choose", 403)["error"], {
                "code": "refused", "chosen": True, "message": "my launcher.exe was gone as soon as it was chosen. A "
                "virus scanner may have removed it; what it found stands in its own window."})
        self.env.bridge.answer("file", pe_builder.write_file(os.path.join(self.env.root, "src", "setup.exe"), b"x"))
        self.assertNotIn("chosen", self.post("choose", 403)["error"], "this one was not taken")

    def test_a_copy_goes_to_the_bin_only_when_the_page_said_so(self):
        self.release()
        self.env.wait_task(self.take())
        words = "This runner has got a launcher since you were asked. Press Open launcher to start it."
        self.assertEqual(self.env.wait_task(self.take(copy=False))["message"], words)
        self.env.bridge.answer("file", self.mine)
        self.assertEqual(self.post("choose", 403)["error"]["message"], words)
        self.assertEqual(self.env.trash.items, [])
        self.assertEqual(self.post("choose", copy=True)["opened"], "my launcher.exe")
        self.assertEqual(len(self.env.trash.items), 1)

    def test_it_is_refused_while_something_is_measured_or_played(self):
        def refused(words, actions=("open", "look", "take", "choose")):
            for action in actions:
                with self.subTest(words, action=action):
                    answer = self.post(action, 409, **({"program": "a.exe", "tag": "v1"} if action == "take" else {}))
                    self.assertEqual(answer["error"]["message"], words)
        self.env.bridge.answer("file", self.mine)
        for held, words in (({"play": "profile", "runner": "rowan"}, "a game that Play started is running"),
                            ({"runner": "rowan", "run_id": "x"}, "a benchmark or a timed run is on")):
            lock_ = lock.RunLock(self.env.work)
            lock_.acquire(held)
            refused("Opening a launcher is not possible while " + words)
            lock_.release()
        for kind, words in (("play", "a game that Play started is running"), ("timed", "a timed run is on"),
                            ("move", "your data is copied to another folder. Try again when that is done.")):
            task = self.env.registry.start_task(kind, tasks.simulated(seconds=60))
            refused("Opening a launcher is not possible while " + words)
            self.env.registry.cancel_task(task)
            self.env.registry.wait(task, 30)
        self.assertEqual((self.started, self.env.bridge.calls), ([], []))
        for kind in ("download", "build"):                  # of another runner
            self.env.registry.start_task(kind, tasks.simulated(seconds=60))
        self.assertEqual(self.post("choose")["opened"], "my launcher.exe")

    def test_while_one_is_made_ready_no_other_is_and_no_benchmark_starts(self):
        self.env.bridge.answer("file", self.mine)
        self.post("choose")
        task = self.env.registry.start_task("launcher", tasks.simulated(seconds=60))
        for body in ({"action": "choose"}, {"action": "take", "program": "a.exe", "tag": "v1"}):
            self.assertEqual(self.post(code=409, **body)["error"]["message"],
                             "rbench is making a launcher ready already.")
        self.assertEqual(self.post("open")["opened"], "my launcher.exe")
        code, data, _ = self.env.call("POST", "/api/jobs", {"runs": ["alder"], "preset": "a", "zones": "1"})
        self.assertEqual((code, data["error"]["message"]), (
            409, "A benchmark waits until the launcher task %s has finished or is cancelled" % task))

    def test_what_the_user_agreed_to_goes_along(self):
        asked = []
        with mock.patch.object(self.launchers, "take", lambda *args: asked.append(args[2:6]) or "x.exe"):
            for body in ({"tag": "v1", "hosts": ["forge.example.org"]}, {"build": "rel-1", "copy": True},
                         {"build": "rel-1", "copy": False, "older": True}):
                self.env.wait_task(self.post("take", program="x.exe", **body)["task"])
        self.assertEqual(asked, [("x.exe", {"tag": "v1"}, ["forge.example.org"], []),
                                 ("x.exe", {"build": "rel-1"}, None, ["copy"]),
                                 ("x.exe", {"build": "rel-1"}, None, ["older"])])

    def test_every_window_hears_of_a_change(self):
        self.env.bridge.answer("file", self.mine)
        for action in ("choose", "remove"):
            before = self.env.emitter.seq
            self.post(action)
            self.assertEqual([(event["type"], event["data"]) for event in self.env.emitter.replay(before)],
                             [("runners_changed", {"runner": self.runner})])

    def test_nothing_starts_when_a_benchmark_began_while_the_dialog_was_open(self):
        lock_ = lock.RunLock(self.env.work)
        self.addCleanup(lock_.release)
        self.env.bridge.pick_file = lambda *_args: lock_.acquire({"runner": "rowan", "run_id": "x"}) and self.mine
        self.post("choose", 409)
        self.assertIsNone(self.launchers.known(self.env.cfg, self.runner))
        self.assertEqual(self.started, [])

    def test_nothing_starts_when_a_benchmark_began_while_it_was_made_ready(self):
        self.release()
        lock_, take = lock.RunLock(self.env.work), self.launchers.take
        self.addCleanup(lock_.release)

        def then_a_run_begins(*args):
            name = take(*args)
            lock_.acquire({"runner": "rowan", "run_id": "x"})
            return name
        with mock.patch.object(self.launchers, "take", then_a_run_begins):
            task = self.env.wait_task(self.take())
        self.assertEqual((task["status"], task["result"]), ("ok", {"opened": None, "message":
                         "The launcher is ready, but it was not started: a benchmark or a timed run is on. Press Open "
                         "launcher later."}))
        self.assertEqual(self.started, [])
        lock_.release()
        self.assertEqual(self.post("open")["opened"], "rowan-launcher.exe")

    def test_a_cancel_in_the_last_moment_still_starts_nothing(self):
        self.release()
        take = self.launchers.take

        def cancelled(*args):
            name = take(*args)
            args[-1].set()
            return name
        with mock.patch.object(self.launchers, "take", cancelled):
            self.assertEqual(self.env.wait_task(self.take())["status"], "cancelled")
        self.assertEqual(self.started, [])
        self.assertTrue(self.launchers.known(self.env.cfg, self.runner)["there"])

    def test_two_presses_at_the_same_moment_make_one_ready(self):
        self.release()
        together, answers, ready = threading.Barrier(2), [], threading.Event()
        self.addCleanup(ready.set)
        real = self.env.registry.start_task

        def press():
            together.wait(30)
            answers.append(self.env.call("POST", self.path, {"action": "take", "program": "rowan/rowan-launcher.exe",
                                                             "build": self.env.library.default_build(
                                                                 self.env.cfg, self.runner)})[0])

        def slowly(*args, **more):                          # the first is not in the list yet when the second looks
            time.sleep(0.2)
            return real(*args, **more)
        with mock.patch.object(self.env.registry, "start_task", slowly), \
                mock.patch.object(self.launchers, "take", lambda *args: ready.wait(60) and "x.exe"):
            threads = [threading.Thread(target=press) for _each in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(30)
        self.assertEqual(sorted(answers), [200, 409])

    def test_it_is_not_removed_while_it_is_open_or_something_is_measured(self):
        self.release()
        self.env.wait_task(self.take())
        self.env.call("PUT", "/api/runners/%s" % self.runner, {"display_name": "My Rowan"})
        self.open = [(4711, self.started[0])]
        for method, path, body in (("POST", self.path, {"action": "remove"}),
                                   ("DELETE", "/api/runners/%s" % self.runner, None)):
            code, data, _ = self.env.call(method, path, body)
            self.assertEqual((code, data["error"]["message"]), (
                409, "The launcher of My Rowan, or a game from its folder, is still open. Close it first."))
        self.open = []
        with mock.patch.object(self.env.library, "run_live", return_value=True):
            self.assertIn("Removing a launcher is not possible while", self.post("remove", 409)["error"]["message"])
        self.assertEqual(self.env.trash.items, [])
        self.assertEqual(self.env.call("DELETE", "/api/runners/%s" % self.runner)[1], {"launcher": "gone"})

    def test_a_file_that_windows_does_not_give_out_is_a_sentence_without_its_path(self):
        self.env.bridge.answer("file", self.mine)
        denied = PermissionError(13, "Access is denied", self.mine)
        with mock.patch.object(self.launchers, "open", side_effect=denied, create=True):
            self.assertEqual(self.post("choose", 403)["error"]["message"],
                             "Windows did not let rbench use the launcher's files: Access is denied")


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

    PAGE = "https://github.com/example/rbench/releases/tag/v0.6.0"
    NEWER = {"available": True, "version": "0.6.0", "notes_url": PAGE, "installer": {"name": "x"}, "in_app": True}
    NOTHING_NEWER = {"available": False, "version": "0.5.0", "notes_url": None, "installer": None, "in_app": False}
    FAILED = {"available": False, "version": None, "notes_url": None, "installer": None, "in_app": False,
              "detail": "the update check could not reach the release page"}
    KEPT_LINE = {"available": True, "version": "0.6.0", "in_app": False, "notes_url": PAGE}

    @contextlib.contextmanager
    def releases(self, answer, running="0.5.0"):
        """rbench `running` whose update checks give this answer (counted), in a project of the test's own."""
        from rbench import updates
        asked = []
        project = {"source": {"url": "https://github.com/example/rbench"}}
        with mock.patch.object(updates, "check", lambda version, force=False: asked.append(force) or dict(answer)), \
                mock.patch.object(updates.pins, "load", return_value=project), \
                mock.patch.object(api, "__version__", running), \
                mock.patch.object(self.env.library, "check_updates", return_value=None):
            yield asked

    def start_again(self, hours_later=0):
        """rbench closed and opened again: another Api over the settings file as it is. Then the line at the top of
        the page (state's update)."""
        import datetime
        self.env.cfg = config.load_config(environ=os.environ)
        stamp = self.env.cfg["updates"]["last_check_utc"]
        if hours_later and stamp:
            when = datetime.datetime.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S") - datetime.timedelta(hours=hours_later)
            self.env.cfg["updates"]["last_check_utc"] = when.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        self.env.api = api.Api(self.env.cfg, emitter=self.env.emitter, bridge=self.env.bridge,
                               registry=self.env.registry)
        self.env.api.startup(background=False, cleanup=False)
        return self.line()

    def line(self):
        code, state, _ = self.env.call("GET", "/api/state")
        self.assertEqual(code, 200, state)
        return state["update"] if (state["update"] or {}).get("available") else None

    def test_a_new_version_is_named_at_every_start_until_it_is_installed(self):
        with self.releases(self.NEWER) as asked:
            self.assertEqual(self.start_again(), dict(self.KEPT_LINE, in_app=True), "a fresh answer")
            self.assertEqual(asked, [False])
            for _start in range(2):
                self.assertEqual(self.start_again(), self.KEPT_LINE, "nothing is asked: the version found before")
            self.assertEqual(asked, [False])
        for running, wanted in (("0.5.1", self.KEPT_LINE), ("0.6.0", None), ("0.7.0", None)):
            with self.releases(self.NEWER, running) as asked:
                self.assertEqual(self.start_again(), wanted, running)
                self.assertEqual(asked, [])

    def test_only_an_answer_that_names_nothing_newer_ends_the_line(self):
        with self.releases(self.NEWER):
            self.start_again()
        with self.releases(self.FAILED) as asked:
            self.assertEqual(self.start_again(hours_later=25), self.KEPT_LINE, "asked, and not answered")
            self.assertEqual(asked, [False])
            self.assertFalse(self.env.call("GET", "/api/update", query={"force": ["1"]})[1]["available"])
            self.assertEqual(self.line(), self.KEPT_LINE)
            self.assertEqual(self.start_again(), self.KEPT_LINE)
            self.assertEqual(asked, [False, True], "a check that failed counts as one, as before")
        with self.releases(self.NOTHING_NEWER):
            self.env.call("GET", "/api/update", query={"force": ["1"]})
            self.assertIsNone(self.line())
            self.assertIsNone(self.start_again())
        kept = config.load_settings()["updates"]
        self.assertEqual((kept["found_version"], kept["found_url"]), (None, None))

    def test_a_check_and_the_settings_screen_save_one_after_the_other(self):
        # Both read the settings, change their part and write the whole file: at once, one would undo the other.
        free = []

        def taken(lock):
            free.append(lock.acquire(timeout=0.05))
            if free[-1]:
                lock.release()

        def save(cfg, partial=None):
            other = threading.Thread(target=taken, args=(self.env.api.lock,))
            other.start()
            other.join()
        with self.releases(self.NEWER), mock.patch.object(config, "save_cfg_settings", save):
            self.env.call("GET", "/api/update", query={"force": ["1"]})
            self.env.call("PUT", "/api/settings", {"updates": {"check": True}})
        self.assertEqual(free, [False, False])

    def test_a_kept_version_is_never_a_check_and_never_an_installer(self):
        with self.releases(self.NEWER):
            self.start_again()
        with self.releases(self.NEWER) as asked:
            self.start_again()
            code, data, _ = self.env.call("GET", "/api/update")
            self.assertEqual((code, data["in_app"], asked), (200, True, [False]), "the route asks: nothing is known")
            self.start_again()
            self.assertEqual(self.env.call("GET", "/api/update", query={"force": ["1"]})[1]["in_app"], True)
            self.assertEqual(asked, [False, True], "Check now asks")
        with self.releases(self.FAILED) as asked:
            self.start_again()
            code, data, _ = self.env.call("POST", "/api/update/install")
            self.assertEqual((code, asked), (409, [False]), "installing asks first, and needs an answer")

    def test_with_the_check_switched_off_a_start_names_no_version(self):
        with self.releases(self.NEWER) as asked:
            self.start_again()
            self.env.call("PUT", "/api/settings", {"updates": {"check": False}})
            self.assertIsNone(self.start_again())
            self.assertEqual(asked, [False])
            self.assertTrue(self.env.call("GET", "/api/update", query={"force": ["1"]})[1]["available"])
            self.assertIsNotNone(self.line(), "Check now was pressed")
            self.assertIsNone(self.start_again())

    def test_fake_mode_neither_reads_nor_writes_the_kept_version(self):
        with self.releases(self.NEWER) as asked:
            self.start_again()
            kept = config.load_settings()["updates"]
            asked.clear()
            self.env.cfg["fake"] = True
            self.env.api = api.Api(self.env.cfg, emitter=self.env.emitter, bridge=self.env.bridge,
                                   registry=self.env.registry)
            self.env.api.startup(background=False, cleanup=False)
            self.assertIsNone(self.line())
            self.env.call("GET", "/api/update", query={"force": ["1"]})
            self.assertIsNone(self.line())
            self.assertEqual((asked, config.load_settings()["updates"]), ([], kept))

    def test_a_settings_file_changed_by_hand_shows_no_line(self):
        with self.releases(self.NEWER):
            self.start_again()
            good = config.load_settings()
            for found in ({"found_version": "soon"}, {"found_version": 7}, {"found_version": ["0.6.0"]},
                          {"found_url": None}, {"found_url": "https://evil.example.net/v0.6.0"},
                          {"found_url": "javascript:alert(1)"}, {"found_url": {"a": 1}}, {"found_url": "%NOT_SET%"}):
                with self.subTest(found=found):
                    config.save_settings(dict(good, updates=dict(good["updates"], **found)))
                    self.assertIsNone(self.start_again())

    def test_the_button_check_for_updates_asks_for_every_runner_now(self):
        for name in ("alder", "birch"):
            runner = self.env.add_runner(name, exe_name=name + ".exe")[0]["runner"]
            record = self.env.library.get_runner(self.env.cfg, runner)
            self.env.library._save_runner(self.env.cfg, dict(record, source={
                "kind": "github-release", "repo": "example/" + name}))
        asked = []
        with mock.patch.object(self.env.library.github, "latest_tag", lambda repo: asked.append(repo) or "v2.0.0"):
            self.env.library.check_updates(self.env.cfg)
            asked.clear()
            code, data, _ = self.env.call("POST", "/api/runners/check-updates")
            self.assertEqual(code, 200, data)
            done = self.env.wait_task(data["task"])
        self.assertEqual(asked, ["example/alder", "example/birch"], "although both were asked a moment ago")
        self.assertEqual((done["kind"], done["status"]), ("updates", "ok"), done)
        self.assertEqual(done["message"], "2 updates found: alder (v2.0.0), birch (v2.0.0).")
        self.assertEqual({runner["id"]: runner["update"]["available"] for runner in
                          self.env.call("GET", "/api/runners")[1] if runner["kind"] == "library"},
                         {"alder": "v2.0.0", "birch": "v2.0.0"})

    def test_rebuild_builds_what_the_badge_offers(self):
        runner = self.env.add_runner("alder", exe_name="alder.exe")[0]["runner"]
        record = self.env.library.get_runner(self.env.cfg, runner)
        asked = []
        for ref, offered, wanted in (("v1.0.0", None, "v1.0.0"), ("v1.0.0", "v2.0.0", "v2.0.0"),
                                     ("main", "main@0123abc", "main"), (None, "HEAD@0123abc", "HEAD"),
                                     # The newest build is of another branch than the one that has moved.
                                     ("dev", "main@0123abc", "main"), ("dev", "HEAD@0123abc", "HEAD"),
                                     ("alder@1.2.0", "alder@1.2.0@0123abc", "alder@1.2.0"),
                                     ("alder@1.2.0", "alder@1.3.0", "alder@1.3.0")):
            with self.subTest(ref=ref, offered=offered):
                self.env.library._save_runner(self.env.cfg, dict(
                    record, source={"kind": "github-source", "repo": "example/alder"},
                    update={"available": offered, "kind": "rebuild" if offered else None, "results": []}))
                with mock.patch.object(self.env.library, "list_builds",
                                       return_value=[{"source": {"kind": "source", "ref": ref}}]), \
                        mock.patch.object(self.env.library, "plan_source",
                                          side_effect=lambda cfg, repo, ref: asked.append((repo, ref)) or {}), \
                        mock.patch.object(self.env.library, "add_source", return_value={"runner": runner}):
                    code, data, _ = self.env.call("POST", "/api/runners/%s/update" % runner, {"kind": "rebuild"})
                    self.assertEqual(code, 200, data)
                    self.assertEqual(self.env.wait_task(data["task"])["status"], "ok")
                self.assertEqual(asked.pop(), ("example/alder", wanted))

    def test_a_badge_that_no_longer_holds_ends_with_the_press(self):
        # A branch that moved on after the look, and a newest tag that ends like the commit in "main@0123abc".
        from rbench import source_build
        library, runner = self.env.library, self.env.add_runner("alder", exe_name="alder.exe")[0]["runner"]
        library._save_runner(self.env.cfg, dict(library.get_runner(self.env.cfg, runner), source={
            "kind": "github-source", "repo": "example/alder"}))
        for kind, ref, newest, offered in (("branch", "main", "main", "main@ddddddd"),
                                           ("tag", "alder@1234566", "alder@1234567", "alder@1234567")):
            commits = {ref: "c" * 40}
            refs = {"tags": commits, "branches": {}} if kind == "tag" else {"tags": {}, "branches": commits}
            builds = []

            def add(cfg, plan, progress=None, cancel=None, runtime=False):
                name = plan["ref"]
                builds.insert(0, {"source": {"kind": "source", "ref": name, "ref_kind": kind, "commit": commits[name]}})
                return {"runner": runner}

            def badge():
                return library.get_runner(self.env.cfg, runner)["update"]["available"]
            add(None, {"ref": ref})
            with self.subTest(ref=ref), mock.patch.object(library.github, "ls_remote", return_value=refs), \
                    mock.patch.object(library.github, "latest_tag", return_value=newest), \
                    mock.patch.object(library, "list_builds", return_value=builds), \
                    mock.patch.object(library, "plan_source", side_effect=lambda cfg, repo, name: {"ref": name}), \
                    mock.patch.object(source_build, "build", side_effect=add):
                commits[newest] = "d" * 40
                library.check_updates(self.env.cfg, runner)
                self.assertEqual(badge(), offered)
                commits[newest] = "f" * 40
                code, data, _ = self.env.call("POST", "/api/runners/%s/update" % runner, {"kind": "rebuild"})
                self.assertEqual(self.env.wait_task(data["task"])["status"], "ok")
                self.assertEqual((builds[0]["source"]["ref"], badge()), (newest, None))

    def test_whatever_brings_a_build_in_ends_with_it(self):
        # With the build in the library GitHub is not asked for the runner's badge: it could be silent, or a look fail.
        library = self.env.library
        added, exe = self.env.add_runner("alder", exe_name="alder.exe")
        runner, looked = added["runner"], []
        record = library.get_runner(self.env.cfg, runner)
        record["source"]["repo"] = "example/alder"
        update, found = "/api/runners/%s/update" % runner, {"return_value": {"runner": runner}}

        def look(cfg, name):
            looked.append(name)
            raise ValueError("odd")
        self.env.cfg["fake"] = False
        for path, body in ((update, {"kind": "release"}), (update, {"kind": "rebuild"}), (update, {"kind": "picked"}),
                           ("/api/runners", {"kind": "release", "repo": "example/alder"}),
                           ("/api/runners", {"kind": "source", "plan": {"repo": "example/alder"}}),
                           ("/api/runners", {"kind": "picked", "path": exe})):
            library._save_runner(self.env.cfg, dict(record, update={"available": "v2.0.0", "kind": "release"}))
            with self.subTest(path=path, kind=body["kind"]), \
                    mock.patch.multiple(library, add_release=mock.Mock(**found), add_source=mock.Mock(**found),
                                        add_picked=mock.Mock(**found), plan_source=mock.Mock(), check_updates=look):
                code, data, _ = self.env.call("POST", path, body)
                self.assertEqual(code, 200, data)
                self.assertEqual((self.env.wait_task(data["task"])["status"], looked), ("ok", []))

    def test_the_button_does_not_look_beside_a_run_or_a_move(self):
        def refused(words):
            with mock.patch.object(self.env.library, "look_for_updates", side_effect=AssertionError("it looked")):
                code, data, _ = self.env.call("POST", "/api/runners/check-updates")
            self.assertEqual((code, data["error"]["code"]), (409, "busy"), data)
            self.assertIn(words, data["error"]["message"])
        run = ("rbench does not look for updates while a benchmark, a timed run or Play runs. Try again when it has "
               "ended.")
        with mock.patch.object(api.Api, "busy", return_value={"job": "j1"}):
            refused(run)
        for kind, words in (("timed", run), ("play", run), ("move", "while it moves a data folder"),
                            ("updates", "rbench is already looking for updates.")):
            with self.subTest(kind=kind):
                task = self.env.registry.start_task(kind, lambda progress=None, cancel=None: cancel.wait(30))
                refused(words)
                self.env.registry.cancel_task(task)
                self.env.wait_task(task, 10)

    def test_two_presses_at_the_same_moment_start_one_look(self):
        end, together, codes = threading.Event(), threading.Barrier(2), []
        self.addCleanup(end.set)
        running = self.env.registry.running

        def slowly(kinds=None, runner=None):
            found = running(kinds, runner)
            time.sleep(0.1)                     # the other press comes between this answer and the start
            return found

        def press():
            together.wait(10)
            codes.append(self.env.call("POST", "/api/runners/check-updates")[0])
        with mock.patch.object(self.env.library, "look_for_updates", lambda cfg, **more: end.wait(30)), \
                mock.patch.object(self.env.registry, "running", slowly):
            presses = [threading.Thread(target=press) for _ in range(2)]
            for thread in presses:
                thread.start()
            for thread in presses:
                thread.join(10)
        self.assertEqual(sorted(codes), [200, 409])

    def test_no_benchmark_starts_while_rbench_looks_for_updates(self):
        going, end = threading.Event(), threading.Event()
        self.addCleanup(end.set)

        def slow(cfg, progress=None, cancel=None):
            going.set()
            end.wait(30)
            return {"message": "No updates found."}
        with mock.patch.object(self.env.library, "look_for_updates", slow):
            task = self.env.call("POST", "/api/runners/check-updates")[1]["task"]
            self.assertTrue(going.wait(10))
            for path, body in (("/api/jobs", {}), ("/api/timed", {}),
                               ("/api/data/move", {"what": "library", "dest": self.env.root})):
                code, data, _ = self.env.call("POST", path, body)
                self.assertEqual((code, data["error"]["code"]), (409, "busy"), path)
                self.assertIn("waits until the updates task", data["error"]["message"])
            end.set()
            self.assertEqual(self.env.wait_task(task, 10)["message"], "No updates found.")

    def test_startup_removes_what_a_download_left_when_the_app_was_closed(self):
        # Closed while a download waited for a network that was gone: 400 MB lay there for good.
        from rbench import library, updates
        folders = [library.downloads_dir(self.env.cfg), updates.updates_dir()]
        now = time.time()
        for folder in folders:
            os.makedirs(folder, exist_ok=True)
            # The last one is of a download that began after the start.
            for name, written in (("0123456789abcdef.part", now - 60), ("kept.zip", now - 60),
                                  ("fedcba9876543210.part", now + 60)):
                with open(os.path.join(folder, name), "wb") as handle:
                    handle.write(b"x")
                os.utime(handle.name, (written, written))
        self.env.api.startup(background=False, check_updates=False)
        self.assertEqual([sorted(os.listdir(folder)) for folder in folders],
                         [["fedcba9876543210.part", "kept.zip"]] * 2)

    def test_the_window_does_not_wait_for_a_slow_folder_of_downloads(self):
        from rbench import fetch
        go_on = threading.Event()
        self.addCleanup(go_on.set)
        with mock.patch.object(fetch, "remove_leftovers", side_effect=lambda folder, before=None: go_on.wait(30)):
            thread = self.env.api.startup(check_updates=False)
            self.assertTrue(thread.is_alive(), "startup has answered, and the folder has not")
            go_on.set()
            thread.join(30)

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
