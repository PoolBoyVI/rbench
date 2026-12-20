# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import shutil
import time
import unittest
from unittest import mock

import core_support
from rbench import display, events, hosts, lock, route, runners, runone, winutil

SAVE_FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "save", "data")
BASE_ENV = {
    "PATH": "C:\\Windows", "SystemRoot": "C:\\Windows",
    "LARP_DATA_DIR": "C:\\elsewhere", "larp_cache_dir": "lower case is the same name on Windows",
    "BIRCH_NO_MODS": "1", "SPRUCE_FULLSCREEN": "1", "HAWTHORN_KEYS_FILE": "x", "VICTORY_LOAD_DLLS": "x",
    "BENCHMARK_FLIGHT_START": "1 2 3", "VISE_ROOT": "x", "VKD3D_DEBUG": "x", "RBENCH_PROXY": "1",
    "LARPX_OTHER": "kept: not a listed prefix",
}


class EnvironmentTest(unittest.TestCase):
    def build(self, runner="alder", preset_env=None, provider_env=None, plugin=None):
        definition = runners.get(runner)
        preset_env = {definition.var("RESOLUTION"): "3840x2160", definition.var("DLSS_PRESET"): "K"} \
            if preset_env is None else preset_env
        plugin = {"BENCHMARK_PASS_COUNT": "1", "BENCHMARK_RUN_DIR": "D:\\data\\runs\\r"} if plugin is None else plugin
        return runone.build_env(BASE_ENV, definition, "D:\\data\\runs\\r", "D:\\cache\\alder",
                                "D:\\data\\hosts\\alder-shvi", preset_env, plugin,
                                provider_env if provider_env is not None else {"RBENCH_PROXY": "1"})

    def test_nothing_leaks_in(self):
        full, own = self.build()
        leaked = sorted(name for name in full if name.upper().startswith(runners.ENV_STRIP_PREFIXES)
                        and name not in own)
        self.assertEqual(leaked, [])
        self.assertEqual(full["PATH"], "C:\\Windows")
        self.assertEqual(full["LARPX_OTHER"], BASE_ENV["LARPX_OTHER"])
        self.assertNotIn("larp_cache_dir", full)

    def test_the_runner_variables(self):
        full, own = self.build()
        self.assertEqual(own, {
            "LARP_DATA_DIR": "D:\\data\\runs\\r\\data", "LARP_CACHE_DIR": "D:\\cache\\alder",
            "LARP_SHADER_REPLACE": "D:\\data\\hosts\\alder-shvi\\shader-replace",
            "LARP_DLSS_PATH": "D:\\data\\hosts\\alder-shvi\\dlss",
            "LARP_STREAMLINE_DIR": "D:\\data\\hosts\\alder-shvi\\streamline",
            "LARP_RESOLUTION": "3840x2160", "LARP_DLSS_PRESET": "K",
            "BENCHMARK_PASS_COUNT": "1", "BENCHMARK_RUN_DIR": "D:\\data\\runs\\r", "RBENCH_PROXY": "1"})
        for name, value in own.items():
            self.assertEqual(full[name], value)

    def test_birch_does_not_get_larp_variables(self):
        full, own = self.build("birch", preset_env={"BIRCH_RESOLUTION": "3840x2160"})
        self.assertFalse([name for name in full if name.upper().startswith("LARP_")])
        self.assertEqual(own["BIRCH_DATA_DIR"], "D:\\data\\runs\\r\\data")

    def test_dlss_and_streamline_come_from_the_shared_runtime_folders_of_a_library_host(self):
        definition = runners.get("alder")
        host = {"host_dir": "D:\\data\\library\\runners\\alder\\hosts\\exe-0123456789ab-shvi",
                "dlss_dir": "D:\\data\\library\\runtimes\\dlss\\310.1.0",
                "streamline_dir": "D:\\data\\library\\runtimes\\streamline\\2.7.2"}
        full, own = runone.build_env(BASE_ENV, definition, "D:\\data\\runs\\r", "D:\\cache\\alder", host["host_dir"],
                                     {}, {}, {}, runtime_dirs=host)
        self.assertEqual(own["LARP_DLSS_PATH"], host["dlss_dir"])
        self.assertEqual(own["LARP_STREAMLINE_DIR"], host["streamline_dir"])
        self.assertEqual(own["LARP_SHADER_REPLACE"], host["host_dir"] + "\\shader-replace")
        _full, played = runone.play_env(BASE_ENV, definition, "D:\\data\\play\\data", "D:\\cache\\alder",
                                        host["host_dir"], runtime_dirs=host)
        self.assertEqual(played["LARP_DLSS_PATH"], host["dlss_dir"])
        self.assertEqual(played["LARP_STREAMLINE_DIR"], host["streamline_dir"])
        # Not needed or not installed (None), or a host record without them: the folders beside the host's exe.
        for record in ({"dlss_dir": None, "streamline_dir": None}, {}, None):
            _full, own = runone.build_env(BASE_ENV, definition, "D:\\data\\runs\\r", "D:\\cache\\alder",
                                          host["host_dir"], {}, {}, {}, runtime_dirs=record)
            self.assertEqual(own["LARP_DLSS_PATH"], host["host_dir"] + "\\dlss")
            self.assertEqual(own["LARP_STREAMLINE_DIR"], host["host_dir"] + "\\streamline")

    def test_forbidden_variables_are_refused(self):
        for preset_env in ({"LARP_MODS_DIR": "x"}, {"LARP_NO_MODS": "1"}):
            with self.assertRaises(runone.EnvError):
                self.build(preset_env=preset_env)
        for name in runners.FORBIDDEN_VARIABLES:
            with self.assertRaises(runone.EnvError):
                self.build(provider_env={name: "x"})
        with self.assertRaises(runone.EnvError):                 # the harness sets the data folder itself
            self.build(preset_env={"LARP_DATA_DIR": "x"})
        with self.assertRaises(runone.EnvError):
            self.build(provider_env={"RBENCH_PROXY": 1})

    def test_the_plugin_block_of_the_whole_route_sets_nothing_forbidden(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        data = route.load_route(runners.ROUTE_NAME)
        # A run from a save snapshot: runone passes save=True, which adds BENCHMARK_STABLE_SECONDS (WP-B).
        plugin = route.plugin_env(data, route.plan_passes(data, None, True), folder, save=True)
        full, own = self.build(plugin=plugin)
        self.assertEqual(own["BENCHMARK_PASS_COUNT"], "12")
        self.assertEqual(own["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"], "300")
        self.assertEqual(own["BENCHMARK_STABLE_SECONDS"], "12")
        for name in runners.FORBIDDEN_VARIABLES:
            self.assertNotIn(name, full)
        self.assertFalse([name for name in own if name.startswith("BENCHMARK_") and not name.startswith(
            ("BENCHMARK_P", "BENCHMARK_RUN_DIR", "BENCHMARK_SCENARIO_STARTUP_TIMEOUT", "BENCHMARK_PASS_COUNT",
             "BENCHMARK_STABLE_SECONDS"))])

    def test_removed_variables(self):
        self.assertIn("LARP_DATA_DIR", runone.removed_variables(BASE_ENV))
        self.assertNotIn("PATH", runone.removed_variables(BASE_ENV))


class StatusTest(unittest.TestCase):
    def test_final_status(self):
        self.assertEqual(runone.final_status(2, 2, False), "complete")
        self.assertEqual(runone.final_status(2, 1, False), "incomplete")
        self.assertEqual(runone.final_status(2, 0, False), "failed")
        self.assertEqual(runone.final_status(2, 2, True), "aborted")
        self.assertEqual(runone.EXIT_CODES, {"complete": 0, "failed": 1, "incomplete": 3, "aborted": 5})


class ForceAfterStopTest(unittest.TestCase):
    """A Force stop that follows a normal Stop reaches the run (design 2.3: Force stop ends the runner at once):
    while a stop is under way the stop file is read again, at most once a second, and force: true sets hurry."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.lines = []
        self.run = runone._Run({"work_dir": self.work, "fake": True}, self.lines.append)

    def look_now(self):
        self.run.next_stop_look = 0.0

    def test_a_normal_stop_then_a_forced_one(self):
        lock.write_stop(self.work, by="user", force=False)
        self.assertEqual(self.run.should_abort()[0], "stop_requested")
        self.assertFalse(self.run.hurried(), "a normal stop does not hurry")
        lock.write_stop(self.work, by="user", force=True)
        self.look_now()
        self.assertTrue(self.run.hurried())
        self.assertTrue(self.run.hurry)
        self.assertIn("a forced stop was requested: no more waiting", self.lines)
        self.assertEqual(self.run.should_abort()[0], "stop_requested", "the first reason is kept")

    def test_the_stop_detail_names_who_asked_and_from_where(self):
        cases = ((dict(by="user"), "a stop was requested by the user (Stop in the app, or rbench-cli stop)"),
                 (dict(by="user", origin="rbench-cli stop"), "a stop was requested by the user (rbench-cli stop)"),
                 (dict(by="shutdown", force=True), "a stop was requested (by shutdown)"))
        for given, expected in cases:
            with self.subTest(given=given):
                run = runone._Run({"work_dir": self.work, "fake": True}, self.lines.append)
                lock.write_stop(self.work, **given)
                self.assertEqual(run.should_abort(), ("stop_requested", expected))
                lock.clear_stop(self.work)
        self.assertEqual(lock.read_stop(self.work), None)
        lock.write_stop(self.work, by="user", origin="rbench-cli stop")
        self.assertEqual(lock.read_stop(self.work)["origin"], "rbench-cli stop")

    def test_should_abort_also_sees_the_forced_stop(self):
        lock.write_stop(self.work, by="user", force=False)
        self.run.should_abort()
        lock.write_stop(self.work, by="user", force=True)
        self.look_now()
        self.run.should_abort()
        self.assertTrue(self.run.hurry)

    def test_the_file_is_read_at_most_once_a_second(self):
        lock.write_stop(self.work, by="user", force=False)
        self.run.should_abort()
        lock.write_stop(self.work, by="user", force=True)
        reads = []
        real = lock.read_stop
        with mock.patch.object(lock, "read_stop", side_effect=lambda work: reads.append(work) or real(work)):
            for _ in range(20):
                self.run.hurried()
                self.run.should_abort()
        self.assertEqual(reads, [], "read within the second after the first look")
        self.assertFalse(self.run.hurry)

    def test_no_stop_requested_no_file_read_by_hurried(self):
        with mock.patch.object(lock, "read_stop", side_effect=AssertionError("no stop under way")):
            self.assertFalse(self.run.hurried())
        self.assertIsNone(self.run.abort)

    def test_ctrl_c_then_a_forced_stop_from_another_console(self):
        self.run.abort = ("user_abort", "stopped by the user (Ctrl+C)")
        self.assertFalse(self.run.hurried(), "no stop file: no hurry")
        lock.write_stop(self.work, by="user", force=True)
        self.look_now()
        self.assertTrue(self.run.hurried())


class RecordBlocksTest(unittest.TestCase):
    """Fields of rbench-run-2 that come from another owner's record (design 7.3.3b)."""

    def definition(self, nvprofile=None, build=None):
        record = {"id": "my-alder", "nvprofile": nvprofile} if nvprofile is not None else {"id": "my-alder"}
        return runners.RunnerDef("my-alder", "alder (my fork)", runners.PROFILES["alder"], "LARP", "alder.exe", 600,
                                 150, "exe-0123456789ab", "library", build or {}, record)

    def test_nvprofile_is_what_the_library_recorded_for_the_build(self):
        # library.apply_nvprofile (WP-E2) keeps runner.json nvprofile[<build key>] = {state, code, utc}.
        for state, vendor, expected in (("set", "nvidia", "set"), ("set", "amd", "set"),
                                        ("nothing_to_do", "nvidia", "set"), ("nothing_to_do", "amd", "unknown"),
                                        ("nothing_to_do", None, "unknown"), ("failed", "nvidia", "unset"),
                                        ("needs_admin", "nvidia", "unset"), ("declined", "nvidia", "unknown"),
                                        ("timeout", "nvidia", "unknown"), ("unavailable", "nvidia", "unknown"),
                                        ("something new", "nvidia", "unknown")):
            with self.subTest(state=state, vendor=vendor):
                entry = {"exe-0123456789ab": {"state": state, "code": 0, "utc": "2026-12-16T00:00:00Z"}}
                self.assertEqual(runone.nvprofile_state(self.definition(entry), vendor), expected)
        other_build = {"exe-ba9876543210": {"state": "set", "code": 0, "utc": "2026-12-16T00:00:00Z"}}
        self.assertEqual(runone.nvprofile_state(self.definition(other_build), "nvidia"), "unknown")
        self.assertEqual(runone.nvprofile_state(self.definition(), "nvidia"), "unknown")
        self.assertEqual(runone.nvprofile_state(self.definition(build={"nvprofile": "unset"}), "nvidia"), "unset")
        self.assertEqual(runone.nvprofile_state(runners.get("alder"), "nvidia"), "unknown")
        block = runone.runner_block({"advanced": {"runner_rights": "inherit"}},
                                    self.definition({"exe-0123456789ab": {"state": "set"}}), None, "nvidia")
        self.assertEqual((block["nvprofile"], block["rights_setting"], block["display_name"]),
                         ("set", "inherit", "alder (my fork)"))

    def test_the_hook_pack_record_is_the_one_of_the_runs_provider(self):
        # vendor.run_record(cfg, provider) (WP-B) records VISE's own core and natives for a VISE run.
        asked = []

        def run_record(cfg, provider="shvi"):
            asked.append(provider)
            return {"hook_pack": 1, "hook_sha256": "%s-core" % provider, "plugin_sha256": "plugin",
                    "natives_sha256": "%s-natives" % provider, "provider": provider}

        vendor = mock.Mock(spec=["run_record"], run_record=run_record)
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        run_dir, host_dir = os.path.join(work, "run"), os.path.join(work, "host")
        for path in (os.path.join(run_dir, "shvi", "shvi_core.dll"),
                     os.path.join(run_dir, "shvi", "plugins", runone.providers.PLUGIN_NAME),
                     os.path.join(host_dir, "vise_core.dll"),
                     os.path.join(host_dir, "plugins", runone.providers.PLUGIN_NAME)):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as handle:
                handle.write(b"constructed")
        lines = []
        run = mock.Mock(cfg={"work_dir": work}, fake=False, log=lines.append)
        with mock.patch.dict(sys.modules, {"rbench.vendor": vendor, "rbench.save": None}):
            for provider in ("shvi", "vise"):
                _vendor, hook_pack, save = runone._hook_pack_block(run, provider, {"host_dir": host_dir}, run_dir,
                                                                   {"save_sha256": None})
                self.assertEqual((hook_pack["provider"], hook_pack["hook_sha256"], hook_pack["natives_sha256"],
                                  hook_pack["version"]),
                                 (provider, "%s-core" % provider, "%s-natives" % provider, 1))
                self.assertEqual(save["kind"], "own")
        self.assertEqual(asked, ["shvi", "vise"])
        self.assertEqual(lines, [])


class HarnessTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)

    def assert_clean(self):
        self.assertFalse(core_support.lock_exists(self.work))
        self.assertFalse(os.path.exists(lock.stop_path(self.work)))
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [])

    def test_wrong_arguments(self):
        cfg = core_support.fake_config(self.work)
        for runner, arguments in (("larp", {}), ("alder", {"zones": "7"}), ("alder", {"zones": "1,1"}),
                                  ("alder", {"provider": "vise", "input_method": "keys"}),
                                  ("hawthorn", {"provider": "shvi"}), ("alder", {"preset_name": "../a"})):
            out = io.StringIO()
            with core_support.stub_modules():
                self.assertEqual(runone.run(cfg, runner, out=out, **arguments), runone.EXIT_USAGE, arguments)
            self.assertIn("wrong arguments", out.getvalue())
        with core_support.stub_modules():
            self.assertEqual(runone.run(cfg, "alder", preset_name="zz", out=io.StringIO(), quiet_sample_s=0),
                             runone.EXIT_USAGE)
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))
        self.assert_clean()

    def test_refused_while_another_run_holds_the_lock(self):
        held = lock.RunLock(self.work)
        held.acquire({"runner": "birch"})
        self.addCleanup(held.release)
        result = core_support.run_fake(self.work)
        self.assertEqual(result["code"], runone.EXIT_REFUSED)
        self.assertIn("a run is live", result["output"])
        self.assertIsNone(result["run_dir"])
        self.assertEqual(lock.read_lock(lock.lock_path(self.work))["runner"], "birch")

    def test_refused_without_the_other_modules(self):
        result = core_support.run_fake(self.work, without=("presets",))
        self.assertEqual(result["code"], runone.EXIT_REFUSED)
        self.assertIn("rbench.presets", result["output"])
        self.assertIsNone(result["run_dir"])
        self.assert_clean()

    def test_preflight_in_a_fake_configuration(self):
        cfg = core_support.fake_config(self.work)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["elevated"]["state"], "skip")
        self.assertEqual(checks["lock"]["state"], "ok")
        self.assertEqual(checks["processes"]["state"], "ok")
        self.assertEqual(checks["profile"]["state"], "skip")
        self.assertEqual(runone.refusals(checks.values()), [])
        stale = lock.lock_path(self.work)
        with open(stale, "w", encoding="utf-8") as handle:
            json.dump({"pid": 4, "process_started": 1}, handle)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["lock"]["state"], "warn")
        self.assertIn("[WARN] lock:", runone.format_check(checks["lock"]))

    def test_the_fake_runner_writes_no_bytecode_into_the_app(self):
        command = runone.fake_command(core_support.fake_config(self.work), runners.get("alder"), "console.log")
        self.assertEqual(command[1:4], ["-I", "-B", runone.fake_runner_path()])

    def test_a_fake_foreign_process_counts_only_from_the_work_folder(self):
        # Another fake run's stand-in (a test suite beside this one) must not refuse or end this run.
        cfg = core_support.fake_config(self.work)
        elsewhere = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, elsewhere)
        theirs = core_support.start_foreign(elsewhere)
        self.addCleanup(theirs.wait, 60)
        self.addCleanup(theirs.kill)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["processes"]["state"], "ok", checks["processes"])
        ours = core_support.start_foreign(self.work)
        self.addCleanup(ours.wait, 60)
        self.addCleanup(ours.kill)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["processes"]["state"], "fail")
        self.assertIn("(process %d)" % ours.pid, checks["processes"]["detail"])
        self.assertNotIn("(process %d)" % theirs.pid, checks["processes"]["detail"])

    def test_real_preflight_asks_the_capture_module_when_there_is_one(self):
        cfg = self.real_config()
        with core_support.stub_modules(capture=True):
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
            self.assertEqual(checks["presentmon"]["state"], "ok")
            self.assertEqual(checks["presentmon"]["detail"], "backend direct: stand-in capture")
            self.assertEqual(checks["elevated"]["state"], "ok")
            sys.modules["rbench.capture"].status = lambda cfg: {"backend": "none", "ready": False,
                                                                "detail": "the capture broker is not installed"}
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
            self.assertEqual(checks["presentmon"]["state"], "fail")
            self.assertIn(checks["presentmon"], runone.refusals(checks.values()))
            self.assertIn("not installed", checks["presentmon"]["detail"])
            dry = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi", purpose="dry")}
            self.assertEqual(dry["presentmon"]["state"], "warn")

            def broken(cfg):
                raise RuntimeError("no ETW")

            sys.modules["rbench.capture"].status = broken
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
            self.assertEqual(checks["presentmon"]["state"], "warn")
            self.assertIn("RuntimeError: no ETW", checks["presentmon"]["detail"])

    def test_real_preflight_needs_the_profile_container(self):
        cfg = core_support.fake_config(self.work, fake=False)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["profile"]["state"], "fail")
        self.assertIn(checks["profile"], runone.refusals(checks.values()))
        core_support.make_profile_vendor(self.work)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["profile"]["state"], "ok", checks["profile"])

    def real_config(self):
        """A real (not fake) configuration of the old form naming the runner alder; nothing of it exists."""
        return core_support.fake_config(self.work, fake=False, runners={"alder": {
            "exe": os.path.join(self.work, "build", "alder.exe"), "cache_dir": os.path.join(self.work, "cache")}})

    def test_real_preflight_reports_a_capture_left_running_and_a_build(self):
        # Review findings S4 and S12.
        cfg = self.real_config()
        core_support.make_profile_vendor(self.work)
        with core_support.stub_modules():
            sys.modules["rbench.presentmon"].leftovers = lambda exe: {"session": True, "process_ids": [12020]}
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["capture-leftover"]["state"], "warn")
        self.assertIn("bench.py stop", checks["capture-leftover"]["detail"])
        self.assertIn("12020", checks["capture-leftover"]["detail"])
        with core_support.stub_modules():
            sys.modules["rbench.presentmon"].leftovers = lambda exe: {"session": None, "process_ids": []}
            checks = {check["id"]: check for check in runone.preflight(cfg, None, None, purpose="doctor")}
        self.assertEqual(checks["capture-leftover"]["state"], "note")
        building = [{"name": "cargo.exe", "pid": 77}]
        with core_support.stub_modules(), mock.patch.object(
                runone.winutil, "processes_named",
                side_effect=lambda names: building if "cargo.exe" in names else []):
            sys.modules["rbench.presentmon"].leftovers = lambda exe: {"session": False, "process_ids": []}
            checks = {check["id"]: check for check in runone.preflight(cfg, None, None, purpose="doctor")}
        self.assertIn("not checked while a build runs (cargo.exe)", checks["host-alder"]["detail"])
        self.assertEqual(checks["capture-leftover"]["state"], "ok")

    def test_a_run_finishes_the_record_of_a_run_whose_harness_died(self):
        # Review finding S7: the old run said "running" for good once the next run had removed its stale lock.
        old = os.path.join(self.work, "runs", "20261215T050000Z-alder-a")
        os.makedirs(old)
        runone.write_run(old, {"id": os.path.basename(old), "status": "running", "flags": [],
                               "runner": {"name": "alder"}})
        with open(lock.lock_path(self.work), "w", encoding="utf-8") as handle:
            json.dump({"pid": 4, "process_started": 1, "run_id": os.path.basename(old), "run_dir": old}, handle)
        result = core_support.run_fake(self.work, dry_run=True)
        self.assertEqual(result["code"], 0, result["output"])
        record = runone.read_run(old)
        self.assertEqual((record["status"], record["failure"]["code"]), ("aborted", "harness_gone"))
        self.assertIn("harness_gone", record["flags"])
        self.assertIn("marked aborted", result["output"])

    def test_a_settings_file_for_the_experiment(self):
        # bench.py run --settings-xml: the file goes into the data folder before the start, recorded and flagged.
        xml = os.path.join(self.work, "probe-settings.xml")
        with open(xml, "w", encoding="utf-8") as handle:
            handle.write("<rage__fwSystemSettingsCollection><video><frameRateLimit value=\"40\" /></video>"
                         "</rage__fwSystemSettingsCollection>\n")
        result = core_support.run_fake(self.work, dry_run=True, settings_xml=xml)
        self.assertEqual(result["code"], 0, result["output"])
        copied = os.path.join(result["run_dir"], "data", "7952987A", "storage", "settings", "settings.xml")
        with open(copied, "rb") as one, open(xml, "rb") as two:
            self.assertEqual(one.read(), two.read())
        self.assertEqual(result["record"]["settings_xml"]["source"], xml)
        self.assertIn("settings_xml_given", result["record"]["flags"])
        self.assertEqual(core_support.run_fake(self.work, runner="hawthorn", dry_run=True,
                                               settings_xml=xml)["code"], runone.EXIT_USAGE)
        self.assertEqual(core_support.run_fake(self.work, dry_run=True, settings_xml=xml + ".none")["code"],
                         runone.EXIT_USAGE)

    def test_a_run_from_a_save_snapshot(self):
        # WP-B: with an active save the plugin waits BENCHMARK_STABLE_SECONDS=12, and run.json's save block names
        # the snapshot datadir.prepare copied; without one neither appears.
        from rbench import save
        cfg = core_support.fake_config(self.work)
        data = os.path.join(self.work, "user-data")
        shutil.copytree(SAVE_FIXTURE, data)
        snapshot = save.snapshot_save(cfg, data, "SARC0001~2222222222222222")
        save.set_active(cfg, "save", snapshot["id"], persist=False)
        result = core_support.run_fake(self.work, dry_run=True, cfg=cfg)
        self.assertEqual(result["code"], 0, result["output"])
        record = result["record"]
        self.assertEqual(record["env"].get("BENCHMARK_STABLE_SECONDS"), "12")
        self.assertEqual((record["save"]["snapshot"], record["save"]["kind"], record["save"]["sha256"]),
                         (snapshot["id"], "own", snapshot["sha256"]))
        self.assertEqual(record["save"]["title"], snapshot["title"])
        plain = core_support.run_fake(self.work, dry_run=True)
        self.assertEqual(plain["code"], 0, plain["output"])
        self.assertNotIn("BENCHMARK_STABLE_SECONDS", plain["record"]["env"])
        self.assertIsNone(plain["record"]["save"]["snapshot"])

    def test_dry_run_starts_nothing(self):
        result = core_support.run_fake(self.work, dry_run=True)
        self.assertEqual(result["code"], 0, result["output"])
        record = result["record"]
        self.assertEqual(record["status"], "prepared")
        self.assertIn("dry_run", record["flags"])
        self.assertIsNone(record["runner"]["process_id"])
        self.assertFalse(os.path.exists(os.path.join(result["run_dir"], "runner.log")))
        self.assertEqual(result["calls"], [])
        self.assertIn("command: ", result["output"])
        self.assertIn("  LARP_DATA_DIR=%s" % os.path.join(result["run_dir"], "data"), result["output"])
        self.assertIn("  BENCHMARK_P1_SCENARIO_SECONDS=51", result["output"])
        self.assertEqual(record["env"]["RBENCH_KEYS_FILE"], os.path.join(result["run_dir"], "keys.txt"))
        # Only what specification 5.1 lists (and the fake runner's own switches).
        self.assertEqual([name for name in record["env"] if not name.startswith(("LARP_", "BENCHMARK_", "RBENCH_"))],
                         [])
        self.assertEqual(sorted(name for name in record["env"] if name.startswith("LARP_")), [
            "LARP_CACHE_DIR", "LARP_DATA_DIR", "LARP_DLSS_PATH", "LARP_DLSS_PRESET", "LARP_RESOLUTION",
            "LARP_SHADER_REPLACE", "LARP_STREAMLINE_DIR"])
        self.assertTrue(os.path.isfile(os.path.join(result["run_dir"], "data", "7952987A", "settings.ini")))
        self.assert_clean()

    def test_a_capture_that_does_not_start(self):
        core_support.StubCapture.reset()
        with mock.patch.object(core_support.StubCapture, "fail_start", True):
            with mock.patch.object(core_support.StubCapture, "reset", classmethod(lambda cls: None)):
                result = core_support.run_fake(self.work)
        record = result["record"]
        self.assertEqual(result["code"], 1, result["output"])
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["failure"]["code"], "capture_failed")
        self.assertIsNone(record["runner"]["process_id"])
        self.assertIs(record["display_state"]["end"]["shown"], True)       # recorded whatever ended the run
        self.assertEqual(core_support.StubCapture.instances[-1].calls, ["start", "abort"])
        self.assert_clean()

    def test_a_capture_that_does_not_stop_keeps_its_backend(self):
        # run.json capture.backend is what WP-R's capture.backend check reads, failed stop or not.
        core_support.StubCapture.reset()
        with mock.patch.object(core_support.StubCapture, "fail_stop", True):
            with mock.patch.object(core_support.StubCapture, "reset", classmethod(lambda cls: None)):
                result = core_support.run_fake(self.work, zones="1")
        record = result["record"]
        self.assertIn("capture_failed", record["flags"])
        self.assertEqual(record["capture"]["backend"], "fake")
        self.assertIn("capture stop failed (stub)", record["capture"]["error"])
        self.assertEqual(core_support.StubCapture.instances[-1].calls[-2:], ["stop", "abort"])
        self.assert_clean()

    def test_a_failure_while_preparing_is_recorded(self):
        def broken(preset, runner, path):
            raise RuntimeError("settings cannot be written (test)")

        with core_support.stub_modules() as calls:
            sys.modules["rbench.settings_ini"].write_settings = broken
            out = io.StringIO()
            code = runone.run(core_support.fake_config(self.work), "alder", zones="4", out=out, quiet_sample_s=0)
        run_dir = core_support.only_run_dir(self.work)
        record = runone.read_run(run_dir)
        self.assertEqual(code, 1)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["failure"]["code"], "harness_error")
        self.assertIn("settings cannot be written", record["failure"]["detail"])
        self.assertEqual(len(record["clock_sync"]), 2)
        self.assertEqual(calls, [("analyse", "failed"), ("checks", "failed"), ("report", "failed")])
        self.assert_clean()

    def test_an_old_stop_request_is_removed_and_a_new_one_stops_the_run(self):
        with open(lock.stop_path(self.work), "w", encoding="utf-8") as handle:
            handle.write("old\n")
        old = time.time() - 30
        os.utime(lock.stop_path(self.work), (old, old))
        result = core_support.run_fake(self.work, speed=40)
        self.assertEqual(result["record"]["status"], "complete", result["output"])
        self.assertIn("removed an old LIVE-RUN.stop", result["output"])

        def stop_soon(work):
            if core_support.wait_for(lambda: core_support.lock_exists(work) and
                                     (lock.read_lock(lock.lock_path(work)) or {}).get("runner_pid"), 60):
                # A fake run looks for a stop many times a second: the stand-in gets the time to open its window
                # first, so that it is closed in order (exit code 0) and not ended while it starts.
                time.sleep(1.0)
                with open(lock.stop_path(work), "w", encoding="utf-8") as handle:
                    handle.write("now\n")

        second = core_support.run_fake(self.work, speed=20, zones="6", during=stop_soon)
        self.assertEqual(second["record"]["status"], "aborted", second["output"])
        self.assertEqual(second["record"]["failure"]["code"], "stop_requested")
        self.assertEqual(second["code"], 5)
        self.assertEqual(second["record"]["runner"]["exit_code"], 0)
        self.assertNotIn("this is the first start", second["output"])
        self.assertFalse(second["record"]["runner"]["host_first_start"])
        record = hosts.read_record(os.path.join(self.work, "hosts", "fake-alder-shvi"))
        self.assertEqual(record["starts"], 2)
        self.assert_clean()

    def test_library_runners_use_their_profile_and_prefix(self):
        # Acceptance (WP-A): "my-alder" (profile alder) and "tequila" (larp-generic, prefix TEQUILA from the build's
        # detection) run with their profile's prefix and write rbench-run-2 with the 7.3.3b blocks.
        library = core_support.stub_library_module()
        for runner, profile, prefix, build in (("my-alder", "alder", "LARP", "exe-0123456789ab"),
                                               ("tequila", "larp-generic", "TEQUILA", "rel-v1.0.0-01234567")):
            with self.subTest(runner=runner):
                result = core_support.run_fake(self.work, runner=runner, zones="1", library=library, capture=True,
                                               job={"id": "J20261216T000000Z", "index": 1, "of": 1, "repeat": 1,
                                                    "parity": None})
                self.assertEqual(result["code"], 0, result["output"][-3000:])
                record = result["record"]
                self.assertEqual(record["schema"], "rbench-run-2")
                self.assertIn("-%s-a" % runner, os.path.basename(result["run_dir"]))
                block = record["runner"]
                self.assertEqual((block["name"], block["profile"], block["prefix"], block["generic"]),
                                 (runner, profile, prefix, profile == "larp-generic"))
                for key in ("display_name", "exe_name", "integrity", "rights_setting", "nvprofile", "exit_code",
                            "host_dir", "process_id"):
                    self.assertIn(key, block)
                self.assertEqual(record["build"]["key"], build)
                self.assertEqual(record["build"]["exe_sha256"], core_support.FAKE_EXE_SHA256)
                self.assertEqual(record["capture"]["backend"], "fake")
                self.assertEqual(record["job"]["id"], "J20261216T000000Z")
                for key in ("hook_pack", "save", "route", "machine"):
                    self.assertIn(key, record)
                self.assertIn(record["machine"]["gpu_vendor"], ("nvidia", "amd", "intel", "other"))
                own = [name for name in record["env"] if name.endswith(("_DATA_DIR", "_CACHE_DIR", "_RESOLUTION"))]
                self.assertTrue(own)
                for name in own:
                    self.assertTrue(name.startswith(prefix + "_"), name)
                self.assertEqual(runners.profile_of_run(record), (profile, prefix))
                self.assertEqual("generic_profile" in record["flags"], profile == "larp-generic")
                with open(os.path.join(result["run_dir"], "runner.log"), "r", encoding="utf-8",
                          errors="replace") as handle:
                    self.assertIn("(%s_RESOLUTION)" % prefix, handle.read())
                self.assert_clean()

    def test_the_profile_container_is_copied_into_the_run(self):
        _, tree = core_support.make_profile_vendor(self.work)
        result = core_support.run_fake(self.work, dry_run=True)
        record = result["record"]
        profile = record["profile_container"]
        self.assertTrue(profile["in_place"], result["output"])
        self.assertEqual(profile["sha256"], tree)
        self.assertTrue(profile["manifest_match"])
        self.assertEqual(record["vendor"]["profile_sha256"], tree)
        self.assertNotIn("no_profile_container", record["flags"])
        target = os.path.join(result["run_dir"], "data", "7952987A", *profile["container"].split("/"))
        self.assertTrue(os.path.isfile(os.path.join(target, "v8", "manifest")))

    def test_a_screen_nobody_sees_refuses_a_real_run_at_preflight(self):
        # 2026-12-15: lid closed, no other screen: the flight went well and PresentMon recorded nothing.
        cfg = self.real_config()
        core_support.make_profile_vendor(self.work)
        dark, lit = display.fake_state("lid_closed"), display.fake_state("open")

        def checks_with(state, **arguments):
            with core_support.stub_modules(), mock.patch.object(runone.winutil, "display_state", return_value=state):
                return {check["id"]: check for check in runone.preflight(cfg, **arguments)}

        live = checks_with(dark, runner="alder", provider="shvi")
        self.assertEqual(live["display"]["state"], "fail")
        self.assertIn("With the lid closed and no other screen the game's frames are never shown, PresentMon records "
                      "nothing, and a closed laptop cools differently: open the lid (or connect a screen)",
                      live["display"]["detail"])
        self.assertIs(live["display"]["display_state"], dark)
        self.assertEqual(checks_with(dark, runner=None, provider=None, purpose="doctor")["display"]["state"], "fail")
        # With the lid open the same preflight refuses for exactly one reason fewer.
        opened = checks_with(lit, runner="alder", provider="shvi")
        self.assertEqual(opened["display"]["state"], "ok")
        self.assertEqual({check["id"] for check in runone.refusals(live.values())}
                         - {check["id"] for check in runone.refusals(opened.values())}, {"display"})
        # A dry run reports it and goes on.
        dry = checks_with(dark, runner="alder", provider="shvi", purpose="dry")
        self.assertEqual(dry["display"]["state"], "warn")
        self.assertIn("(a dry run goes on)", dry["display"]["detail"])
        self.assertNotIn(dry["display"], runone.refusals(dry.values()))
        # The real run: refused with exit code 4 before anything exists, as for every other refusal.
        out = io.StringIO()
        with core_support.stub_modules(), mock.patch.object(runone.winutil, "display_state", return_value=dark):
            code = runone.run(cfg, "alder", zones="1", out=out, quiet_sample_s=0)
        self.assertEqual(code, runone.EXIT_REFUSED)
        self.assertIn("preflight [FAIL] display: the lid is closed and no other screen is active", out.getvalue())
        self.assertIn("refused at preflight: nothing was started or changed", out.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))
        self.assert_clean()

    def test_a_closed_lid_with_unreadable_screens_warns_and_with_the_display_off_refuses(self):
        cfg = core_support.fake_config(self.work, fake=False)
        core_support.make_profile_vendor(self.work)
        panel = display.fake_state("open")["monitors"]

        def display_check(state):
            with core_support.stub_modules(), mock.patch.object(runone.winutil, "display_state", return_value=state):
                checks = {check["id"]: check for check in runone.preflight(cfg, runner="alder", provider="shvi")}
            return checks["display"], runone.refusals(checks.values())

        # The lid closed and the displays unreadable: whether frames are seen cannot be told, the cooling differs.
        found, refused = display_check(display.make_state(0, 1, 1, None,
                                                          {"monitors": "QueryDisplayConfig returned error 5"}))
        self.assertEqual(found["state"], "warn")
        self.assertIn("a closed laptop cools differently from an open one: open the lid (or connect a screen)",
                      found["detail"])
        self.assertNotIn(found, refused)
        # The lid closed and the display switched off as well: refused, and the lid is what to fix.
        found, refused = display_check(display.make_state(0, 0, 0, panel))
        self.assertEqual(found["state"], "fail")
        self.assertIn(found, refused)
        self.assertIn("open the lid (or connect a screen) and keep the display on", found["detail"])
        self.assertNotIn("move the mouse", found["detail"])
        self.assert_clean()

    def test_a_dry_run_and_a_fake_run_report_a_screen_nobody_sees_and_go_on(self):
        result = core_support.run_fake(self.work, dry_run=True, display="lid_closed")
        self.assertEqual(result["code"], 0, result["output"])
        self.assertIn("preflight [WARN] display: stand-in (\"fake\": true, RBENCH_FAKE_DISPLAY=lid_closed): the lid is "
                      "closed", result["output"])
        record = result["record"]
        self.assertIs(record["display_state"]["start"]["shown"], False)
        self.assertIsNone(record["display_state"]["end"])                  # a dry run has no end
        self.assertIn("display_not_shown", record["flags"])
        self.assert_clean()
        flown = core_support.run_fake(self.work, display="off")
        self.assertEqual(flown["code"], 0, flown["output"])
        self.assertEqual(flown["record"]["status"], "complete")
        self.assertIn("display_not_shown", flown["record"]["flags"])
        self.assertNotIn("lid_changed", flown["record"]["flags"])
        self.assert_clean()

    def test_the_display_state_is_recorded_at_the_start_and_the_end(self):
        result = core_support.run_fake(self.work)
        self.assertEqual(result["code"], 0, result["output"])
        block = result["record"]["display_state"]
        for moment in ("start", "end"):
            self.assertIs(block[moment]["shown"], True, moment)
            self.assertEqual(block[moment]["lid"], "open")
            self.assertEqual(block[moment]["source"], "stand-in")
            self.assertTrue(block[moment]["utc"])
        self.assertFalse({"display_not_shown", "lid_changed"} & set(result["record"]["flags"]))
        self.assertIn("display: stand-in: lid open, display on", result["output"])
        self.assertIn("display at the end: stand-in: lid open", result["output"])

    def test_a_lid_closed_during_the_run(self):
        result = core_support.run_fake(self.work, display="lid_closes")
        record = result["record"]
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual(record["status"], "complete")
        self.assertEqual((record["display_state"]["start"]["lid"], record["display_state"]["end"]["lid"]),
                         ("open", "closed"))
        self.assertIn("display_not_shown", record["flags"])
        self.assertIn("lid_changed", record["flags"])
        self.assertIn("WARNING the laptop's lid was opened or closed during the run", result["output"])
        self.assert_clean()

    def test_a_capture_without_a_file_is_explained_by_the_display(self):
        def stop_without_a_file(capture):
            capture.calls.append("stop")
            return {"tool": "stub", "session": "bench_pm_frames", "csv": "presentmon-frames.csv", "capture_exit": 0,
                    "stop_exit": 0, "events_lost": 0, "buffers_lost": 0, "realtime_buffers_lost": 0, "stderr": "",
                    "csv_exists": False, "ok": False,
                    "problems": ["no capture file: no process named alder.exe presented a frame (stub)"]}

        with mock.patch.object(core_support.StubCapture, "stop", stop_without_a_file):
            dark = core_support.run_fake(self.work, display="lid_closes")
            lit = core_support.run_fake(self.work)
        self.assertEqual(dark["record"]["capture"]["problems"],
                         ["no capture file: the lid was closed and no other screen was active, so no frame was shown",
                          "no capture file: no process named alder.exe presented a frame (stub)"])
        self.assertIn("capture stopped with problems: no capture file: the lid was closed", dark["output"])
        self.assertLess(dark["output"].index("display at the end"), dark["output"].index("capture stopped with"))
        self.assertEqual(lit["record"]["capture"]["problems"],
                         ["no capture file: no process named alder.exe presented a frame (stub)"])

    def test_hawthorn_through_its_adapter(self):
        adapter = {"status": "incomplete", "failure": {"code": "hawthorn_stopped", "detail": "x"},
                   "flags": ["hawthorn_flag"], "runner": {"version": "0.3.0", "process_id": 99},
                   "timeline_qpc": {"runner_started": 5}}
        result = core_support.run_fake(self.work, runner="hawthorn", zones="1,2", hawthorn_result=adapter)
        record = result["record"]
        self.assertEqual(result["code"], 3, result["output"])
        self.assertEqual(record["status"], "incomplete")
        self.assertEqual(record["failure"]["code"], "hawthorn_stopped")
        self.assertEqual(record["runner"]["name"], "hawthorn")
        self.assertEqual(record["runner"]["version"], "0.3.0")
        self.assertEqual(record["timeline_qpc"]["runner_started"], 5)
        self.assertEqual(record["provider"], "hawthorn")
        self.assertIn("hawthorn_flag", record["flags"])
        self.assertEqual([record["display_state"][moment]["lid"] for moment in ("start", "end")], ["open", "open"])
        self.assertEqual(record["capture"]["stop_exit"], 0)
        self.assertEqual(core_support.StubCapture.instances[-1].process_name, "hawthorn-engine.exe")
        self.assertEqual(result["calls"], [("analyse", "incomplete"), ("checks", "incomplete"),
                                           ("report", "incomplete")])
        self.assert_clean()

    def test_hawthorn_run_names_its_cli_and_engines_in_the_lock(self):
        # WP-A with WP-F: what the adapter reports through on_started and on_engine goes into the lock, where
        # rbench-cli stop finds it for hawthorn.stop_engines.
        result = core_support.run_fake(self.work, runner="hawthorn", zones="1")
        self.assertEqual(len(core_support.HAWTHORN_LOCKS), 1, result["output"])
        noted = core_support.HAWTHORN_LOCKS[0]
        self.assertEqual(noted["hawthorn_cli_pid"], os.getpid())
        self.assertEqual(noted["hawthorn_cli_started"], winutil.process_start_time(os.getpid()))
        self.assertEqual((noted["hawthorn_engine_exe"], noted["hawthorn_engines"]), ("rbench-fake-engine.exe", []))
        self.assert_clean()

    def test_hawthorn_dry_run_shows_hawthorns_own_plan(self):
        # The real adapter with the stand-in hawthorn-cli: its `bench ... --dry-run` plays nothing.
        result = core_support.run_fake(self.work, runner="hawthorn", zones="1,2", stubs=False, dry_run=True)
        self.assertEqual(result["code"], 0, result["output"])
        output = result["output"]
        self.assertIn("--set grass_lod=1", output)
        self.assertIn("the launcher runner's plan (its dry run, nothing played): 2 game(s): 1 reference, 2 reference", output)
        self.assertIn("the launcher runner's plan holds every --set value", output)
        self.assertIn("dry_run", result["record"]["flags"])
        self.assert_clean()

    def test_a_hawthorn_run_sends_the_run_screens_typed_events(self):
        # Review contracts-3: the real adapter with the stand-in hawthorn-cli; the run's events hold the stage
        # timeline of design 6 in the order of 7.3.4, capture_ready with its backend.
        emitter = events.Emitter()
        result = core_support.run_fake(self.work, runner="hawthorn", zones="1", stubs=False, speed=400,
                                       emit=emitter)
        self.assertEqual(result["code"], 0, result["output"][-3000:])
        typed = [event for event in emitter.replay(0) if event["type"] not in ("stage", "runner_log")]
        kinds = [event["type"] for event in typed]
        collapsed = [kind for number, kind in enumerate(kinds) if not number or kinds[number - 1] != kind]
        self.assertEqual(collapsed, ["run_created", "preflight", "capture_ready", "runner_started", "loading",
                                     "world_reached", "pass", "runner_stopped", "analysis", "run_finished"], kinds)
        ready = next(event["data"] for event in typed if event["type"] == "capture_ready")
        self.assertEqual(ready, {"backend": "fake", "presentmon": runone.PRESENTMON_VERSION})
        phases = [(event["data"]["pass"], event["data"]["phase"]) for event in typed if event["type"] == "pass"]
        # Preset a without a saved Hawthorn profile is a matrix job: each of its games flies pass 1 again.
        self.assertGreaterEqual(len(phases), 2)
        self.assertEqual(phases, [(1, "started"), (1, "finished")] * (len(phases) // 2))
        self.assert_clean()

    def test_hawthorn_refused_by_its_adapters_preflight(self):
        with core_support.stub_modules():
            sys.modules["rbench.hawthorn"].preflight = lambda cfg, preset, zones, warm: ["Hawthorn is busy (test)"]
            out = io.StringIO()
            code = runone.run(core_support.fake_config(self.work), "hawthorn", zones="1", out=out,
                              quiet_sample_s=0)
        self.assertEqual(code, runone.EXIT_REFUSED)
        self.assertIn("Hawthorn is busy (test)", out.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))
        self.assert_clean()

    def test_hawthorn_adapter_that_raises(self):
        result = core_support.run_fake(self.work, runner="hawthorn", zones="1",
                                       hawthorn_result=RuntimeError("adapter broke (test)"))
        record = result["record"]
        self.assertEqual(result["code"], 1)
        self.assertEqual(record["status"], "failed")
        self.assertEqual(record["failure"]["code"], "harness_error")
        self.assertIn("capture_aborted", record["flags"])
        self.assertEqual(core_support.StubCapture.instances[-1].calls, ["abort"])
        self.assert_clean()


class CaptureThatReceivesNothing(unittest.TestCase):
    """Live flights: for hours a PC dropped nearly every trace event, and each flight ran to its end before it was
    called invalid. The run now ends in its first seconds, with what to do."""

    def look(self, lost, raises=False):
        from types import SimpleNamespace
        from rbench import runone

        def lost_so_far():
            if raises:
                raise OSError("no session")
            return lost
        run = SimpleNamespace(next_loss_look=0.0, capture=SimpleNamespace(lost_so_far=lost_so_far))
        return runone._Run.capture_gone_deaf(run, 100.0), run

    def test_a_healthy_capture_flies_on(self):
        for lost in (0, 5, None):
            self.assertIsNone(self.look(lost)[0])
        self.assertIsNone(self.look(0, raises=True)[0])

    def test_a_deaf_capture_stops_the_run_with_advice(self):
        from rbench import runone
        reason, run = self.look(runone.CAPTURE_LOSS_STOP)
        self.assertEqual(reason[0], "capture_not_receiving")
        self.assertIn("restart the PC", reason[1])
        self.assertGreater(run.next_loss_look, 100.0)       # looked at only every few seconds
        self.assertIsNone(runone._Run.capture_gone_deaf(run, 100.5))

    def test_a_capture_without_the_reading_is_left_alone(self):
        from types import SimpleNamespace
        from rbench import runone
        run = SimpleNamespace(next_loss_look=0.0, capture=SimpleNamespace())
        self.assertIsNone(runone._Run.capture_gone_deaf(run, 1.0))


if __name__ == "__main__":
    unittest.main()
