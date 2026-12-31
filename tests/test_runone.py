# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pe"))

import hashlib
import io
import json
import shutil
import time
import types
import unittest
from unittest import mock

import checks_support as cs
import core_support
import pe_builder
from rbench import (checks_api, display, firstrun, hosts, lock, paths, providers, report, route, runners, runone, save,
                    virage, winutil)
from test_firstrun import game_pe

SAVE_FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "save", "data")
# The three save slots of the fixture's data folder; its player record and its settings profile are no slots.
FIXTURE_SLOTS = ["SARC0000~1111111111111111", "SARC0001~2222222222222222", "SARC0015~ffffffffffffffff"]
# A made-up flight file: its bytes, and what virage.pin() would answer for it (only what a run's record reads).
FLIGHT_BYTES = b"MZ constructed flight file for a run's record " * 8
FLIGHT_SHA256 = hashlib.sha256(FLIGHT_BYTES).hexdigest()
FLIGHT_PIN = {"version": "9.9.9", "commit": "c0ffee0",
              "files": {virage.FLIGHT_FILE: {"sha256": FLIGHT_SHA256, "bytes": len(FLIGHT_BYTES)}}}
NOT_STARTED = "The game was not started."
NO_SAVE = {"kind": "none", "start": "new_game", "sha256": None, "snapshot": None}


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


BASE_ENV = {
    "PATH": "C:\\Windows", "SystemRoot": "C:\\Windows",
    "LARP_DATA_DIR": "C:\\elsewhere", "larp_cache_dir": "lower case is the same name on Windows",
    "BIRCH_NO_MODS": "1", "SPRUCE_FULLSCREEN": "1", "VICTORY_LOAD_DLLS": "x",
    "BENCHMARK_FLIGHT_START": "1 2 3", "VISE_ROOT": "x", "VIRAGE_SCOUT": "1", "VKD3D_DEBUG": "x", "RBENCH_PROXY": "1",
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
        # A build without shader-replace: a runner that is given a folder that does not exist stops at its start.
        _full, bare = runone.build_env(BASE_ENV, definition, "D:\\data\\runs\\r", "D:\\cache\\alder", host["host_dir"],
                                       {}, {}, {}, runtime_dirs=dict(host, shader_replace_dir=None))
        self.assertEqual(sorted(set(own) - set(bare)), ["LARP_SHADER_REPLACE"])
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

    def test_the_block_of_a_new_game_and_what_staging_adds_set_nothing_forbidden(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        data = route.load_route(runners.ROUTE_NAME)
        passes = route.plan_passes(data, None, True)
        from_save = route.plugin_env(data, passes, folder, write=False)
        plugin = route.plugin_env(data, passes, folder, start="new_game")
        # What providers.stage answers for the provider that starts a new game (tests/test_providers.py pins it).
        staged = {"RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(folder, "virage", "virage.dll"),
                  "RBENCH_HOOK_ENTRY": "-", "RBENCH_PROXY_LOG": os.path.join(folder, "proxy.log"),
                  "VIRAGE_FLIGHT": "1", "BENCHMARK_BOOT_FALLBACK": "1", "BENCHMARK_GAME_EXE": "D:\\Games\\game.exe"}
        full, own = self.build(plugin=plugin, provider_env=staged)
        # The flight code waits longer for a new game than rbench waits for any runner, and for no save to settle.
        self.assertEqual(own["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"], "1800")
        self.assertGreater(1800, runners.GENERIC.startup_timeout_s)
        self.assertNotIn("BENCHMARK_STABLE_SECONDS", own)
        # The block is the one of a flight from a save in everything but that wait: the same route is flown.
        self.assertEqual({name: value for name, value in plugin.items() if value != from_save.get(name)},
                         {"BENCHMARK_SCENARIO_STARTUP_TIMEOUT": "1800"})
        self.assertEqual(sorted(plugin), sorted(from_save))
        for name in runners.FORBIDDEN_VARIABLES:
            self.assertNotIn(name, full)
        for name, value in staged.items():
            self.assertEqual(full[name], value)
        # An inherited switch of the flight file never reaches the game; the one staging sets does.
        self.assertEqual(sorted(name for name in full if name.upper().startswith("VIRAGE_")), ["VIRAGE_FLIGHT"])
        self.assertNotIn("RBENCH_KEYS_FILE", full)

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


class KeepingFramesTest(unittest.TestCase):
    """A run keeps its frames for the Advanced page as the last thing it does (runone._keep_frames_at_the_end, called
    behind the clean-up; tests/test_timed.py and tests/test_advtail.py hold where it stands in a run)."""

    def run_state(self, **more):
        return types.SimpleNamespace(cfg={"work_dir": "unused"}, run_dir="the run's folder", abort=None, hurry=False,
                                     **more)

    def test_not_after_a_stop_an_abort_or_a_hurry(self):
        log = mock.Mock()
        with mock.patch.object(runone, "_keep_frames") as keep:
            for status in ("complete", "incomplete", "failed"):     # a failed run's frames are looked at too
                run = self.run_state()
                runone._keep_frames_at_the_end(run, status, log)
                keep.assert_called_once_with(run.cfg, run.run_dir, log)
                keep.reset_mock()
            stopped = self.run_state()
            stopped.abort = ("stop_requested", "a stop was requested by the user")
            hurried = self.run_state()
            hurried.hurry = True
            for run, status in ((self.run_state(), "aborted"), (stopped, "complete"), (stopped, "aborted"),
                                (hurried, "complete"), (hurried, "failed")):
                runone._keep_frames_at_the_end(run, status, log)
            self.assertEqual(keep.call_count, 0, "somebody wants the PC back: the page reads the frames itself")
        self.assertEqual(log.call_count, 0)

    def test_an_error_in_it_is_one_line_of_the_log(self):
        advcache = runone.module("advcache")        # the module a run asks, also after a test with stand-in modules
        run = self.run_state()
        for error, said in ((RuntimeError("boom"), "RuntimeError: boom"), (ValueError("an odd file"),
                                                                           "ValueError: an odd file"),
                            (KeyboardInterrupt(), "interrupted")):
            lines = []
            with mock.patch.object(advcache, "keep", side_effect=error):
                try:
                    self.assertIsNone(runone._keep_frames_at_the_end(run, "complete", lines.append))
                except KeyboardInterrupt:           # (caught here: it would end the whole test run)
                    self.fail("a Ctrl+C in the run's last second went through the run")
            self.assertEqual(lines, ["the frames were not kept for the Advanced page (%s); the page reads them when "
                                     "it is opened" % said])
        lines = []
        with mock.patch.object(advcache, "keep", return_value=None):       # a run without frames says nothing
            runone._keep_frames_at_the_end(run, "complete", lines.append)
        with mock.patch.object(advcache, "keep", return_value=1425):
            runone._keep_frames_at_the_end(run, "complete", lines.append)
        self.assertEqual(lines, ["frames kept for the Advanced page (1425 frames)"])

    def test_it_stands_behind_the_clean_up_in_both_kinds_of_run(self):
        """In the source, as a net under the flown tests: the call follows the clean-up, and nothing between the
        analysis and the clean-up keeps frames any more."""
        import inspect
        from rbench import timed
        for module, clean_up in ((runone, "_cleanup(state, restore)"), (timed, "_cleanup(state)")):
            text = inspect.getsource(module._run)
            self.assertEqual(text.count("_keep_frames"), 1, module.__name__)
            self.assertLess(text.index(clean_up), text.index("_keep_frames_at_the_end(state, status, log)"),
                            module.__name__)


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
        """On a clock of the test's own: nothing here hangs on how long a write of the stop file takes. (On Windows
        a scanner can hold the file for a moment, and a practice run's second look is due a twentieth of a second
        after its first.)"""
        at = [5000.0]
        clock = mock.Mock(wraps=time)
        clock.perf_counter = lambda: at[0]
        reads = []
        real = lock.read_stop

        def ask():
            for _ in range(20):
                self.run.hurried()
                self.run.should_abort()
        with mock.patch.object(runone, "time", clock), \
                mock.patch.object(lock, "read_stop", side_effect=lambda work: reads.append(work) or real(work)):
            lock.write_stop(self.work, by="user", force=False)
            self.run.should_abort()
            self.assertEqual(len(reads), 1, "the first look finds the stop")
            first = self.run.stop_look_s        # a practice run looks again sooner than a real one, the first time
            ask()
            at[0] = 5000.0 + 0.8 * first
            ask()
            self.assertEqual(len(reads), 1, "not read again before the next look is due")
            at[0] = 5000.0 + 1.2 * first
            ask()
            self.assertEqual((len(reads), self.run.hurry), (2, False), "read once when the look is due")
            # From here on once a second: a forced stop written now is seen by the look after that second.
            lock.write_stop(self.work, by="user", force=True)
            at[0] += 0.9
            ask()
            self.assertEqual((len(reads), self.run.hurry), (2, False), "read within the second after a look")
            at[0] += 0.2
            ask()
            self.assertEqual((len(reads), self.run.hurry), (3, True))
            at[0] += 5.0
            ask()
            self.assertEqual(len(reads), 3, "nothing is looked for once the stop is a forced one")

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
        return runners.RunnerDef("my-alder", "alder (my fork)", runners.GENERIC, "LARP", "alder.exe", 1200,
                                 600, "exe-0123456789ab", "library", build or {}, record)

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

    def test_a_runner_that_can_tell_is_asked_about_its_profile_just_before_a_real_start(self):
        asked, said, host = [], [], {"exe": "alder.exe"}
        answers = {"found": {"state": "set", "by": "runner"}}

        def look(cfg, runner, key, exe):
            asked.append((runner, key, exe))
            if isinstance(answers["found"], Exception):
                raise answers["found"]
            return answers["found"]

        library = mock.Mock(look_nvprofile=look)
        with mock.patch.dict(sys.modules, {"rbench.library": library}), \
                mock.patch.object(runone, "gpu_vendor", return_value="nvidia"):
            definition = self.definition({})
            self.assertFalse(runone.look_at_nvprofile({}, definition, host, said.append, "nvidia"))
            self.assertEqual(asked, [("my-alder", "exe-0123456789ab", "alder.exe")])
            self.assertEqual(runone.runner_block({}, definition, None, "nvidia")["nvprofile"], "set",
                             "the run's record says what the runner said")
            self.assertEqual(said, [])
            answers["found"] = {"state": "nothing_to_do", "by": "runner"}
            self.assertFalse(runone.look_at_nvprofile({}, definition, host, said.append, "nvidia"))
            self.assertEqual(runone.nvprofile_state(definition, "nvidia"), "unknown",
                             "it finds no NVIDIA driver settings: that is not \"set\"")
            answers["found"] = {"state": "unset", "by": "runner"}
            definition.record["nvprofile"] = "damaged"
            self.assertTrue(runone.look_at_nvprofile({}, definition, host, said.append))
            self.assertEqual(runone.nvprofile_state(definition, "nvidia"), "unset")
            self.assertIn("Apply NVIDIA profile", said.pop())
            for nothing in (None, OSError("the disk is full")):      # the start goes on, and what was known stays
                answers["found"] = nothing
                runone.look_at_nvprofile({}, definition, host, said.append, "nvidia")
                self.assertEqual(runone.nvprofile_state(definition, "nvidia"), "unset")
            self.assertEqual(len(said), 1)
            asked.clear()
            runone.look_at_nvprofile({}, definition, host, said.append, "amd")
            runone.look_at_nvprofile({}, runners.get("alder"), host, said.append, "nvidia")
        self.assertEqual(asked, [], "only an NVIDIA card has a profile, and only the library knows a program's text")

    def test_a_run_asks_it_with_the_runs_own_host_and_a_dry_run_starts_nothing(self):
        class Enough(Exception):
            pass

        for dry, expected in ((False, ["the host's program"]), (True, [])):
            asked = []
            run = mock.Mock(cfg={}, fake=False, dry_run=dry)
            with mock.patch.object(runone, "sync_host", return_value={"exe": "the host's program", "host_dir": "h"}), \
                    mock.patch.object(runone, "look_at_nvprofile",
                                      lambda cfg, definition, host, log, vendor=None: asked.append(host["exe"])), \
                    mock.patch.object(runone, "_new_run_dir", side_effect=Enough):
                with self.assertRaises(Enough):
                    runone._prepare_source(run, self.definition({}), {"name": "a"}, {}, [1], False, "shvi", "keys", [],
                                           "", {"gpu_vendor": "nvidia"})
            self.assertEqual(asked, expected, "dry" if dry else "a real run")

    def test_the_preflight_offers_the_profile_on_an_nvidia_card_and_refuses_nothing(self):
        library = mock.Mock(nvprofile_hint=lambda cfg, runner, key: hints[runner])
        hints = {"my-alder": "what to say"}
        with mock.patch.dict(sys.modules, {"rbench.library": library}):
            for vendor, hint, expected in (("nvidia", "what to say", 1), ("amd", "what to say", 0),
                                           ("nvidia", None, 0)):
                hints["my-alder"], checks = hint, []
                with mock.patch.object(runone, "gpu_vendor", return_value=vendor):
                    runone._nvprofile_check(checks, {}, self.definition({}))
                self.assertEqual(len(checks), expected, (vendor, hint))
                self.assertEqual(runone.refusals(checks), [])
                if checks:
                    self.assertEqual(checks, [{"id": "nvprofile-my-alder", "state": "note", "detail": "what to say",
                                               "build": "exe-0123456789ab"}])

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

    # ---- a run flown by VIrage's flight file: it starts a new game and copies no save

    def flight_run(self, fake=False):
        """(what the block builders read of a run, its run folder, its host, the lines it logged). The run folder
        has a data folder with the title's folder in it and nothing else."""
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        run_dir = os.path.join(work, "run")
        os.makedirs(os.path.join(run_dir, "data", runners.TITLE_ID))
        lines = []
        run = types.SimpleNamespace(cfg={"work_dir": work}, fake=fake, log=lines.append)
        return run, run_dir, {"host_dir": os.path.join(work, "host")}, lines

    def key_of(self, vendor_block, hook_pack, save_block):
        """The ranking values a reader makes of the three blocks."""
        return report.comparability_key({"schema": "rbench-run-2", "provider": hook_pack["provider"],
                                         "vendor": vendor_block, "hook_pack": hook_pack, "save": save_block}, {})

    def same_shape_as_the_readers_tests(self, hook_pack, save_block, practice):
        """The record the readers' tests are built on (checks_support.new_game_record) has the blocks runone
        writes: the same keys in the same order, so those tests judge what a run really records."""
        constructed = cs.new_game_record(cs.run_record("alder", "a", schema="rbench-run-2"), practice=practice)
        self.assertEqual(list(constructed["save"]), list(save_block))
        self.assertEqual(list(constructed["hook_pack"]), list(hook_pack))
        self.assertEqual(list(constructed["hook_pack"]["flight_file"]), list(hook_pack["flight_file"]))
        self.assertEqual((constructed["provider"], constructed["save"]["start"], constructed["save"]["kind"]),
                         (hook_pack["provider"], save_block["start"], save_block["kind"]))
        for name in ("sha256", "pinned_sha256", "bytes"):
            self.assertEqual(constructed["hook_pack"]["flight_file"][name] is None,
                             hook_pack["flight_file"][name] is None, name)

    def test_the_needs_runone_asks_for_are_those_of_the_table(self):
        self.assertIn(runone.NEEDS_FLIGHT_FILE, runners.NEEDS)
        self.assertIn(runone.NEEDS_VISE, runners.NEEDS)
        self.assertEqual({row.needs for row in runners.PROVIDER_TRAITS.values()}, set(runners.NEEDS))

    def test_a_run_flown_by_the_flight_file_records_that_file_and_no_save(self):
        run, run_dir, host, lines = self.flight_run()
        staged = os.path.join(run_dir, "virage", "virage.dll")
        write(staged, FLIGHT_BYTES)
        self.assertEqual(providers.staged_files("virage", host, run_dir)["hook"], staged)
        # The hook pack's record and the active save are no part of such a run: asking for either fails the test.
        vendor = mock.Mock(spec=["run_record"], run_record=mock.Mock(side_effect=AssertionError("hook pack asked")))
        data = {"save_sha256": None, "save": None, "start": "new_game", "profile": {"in_place": False}}
        with mock.patch.dict(sys.modules, {"rbench.vendor": vendor}), \
                mock.patch.object(save, "active", side_effect=AssertionError("the active save was asked")), \
                mock.patch.object(virage, "pin", return_value=FLIGHT_PIN):
            flight = runone._flight_file_record(run, "virage", host, run_dir)
            vendor_block, hook_pack, save_block = runone._hook_pack_block(run, "virage", host, run_dir, data, flight)
        vendor.run_record.assert_not_called()
        # The hash and the size are the copy's own, read from the run folder; the rest is the pin's.
        self.assertEqual(flight, {"version": "9.9.9", "sha256": FLIGHT_SHA256, "pinned_sha256": FLIGHT_SHA256,
                                  "bytes": len(FLIGHT_BYTES), "commit": "c0ffee0"})
        self.assertEqual(hook_pack, {"version": None, "provider": "virage", "hook_sha256": FLIGHT_SHA256,
                                     "plugin_sha256": None, "flight_file": flight})
        self.assertEqual(list(hook_pack), ["version", "provider", "hook_sha256", "plugin_sha256", "flight_file"])
        # No hash of a save anywhere: a reader would take one for the save the run flew from.
        self.assertEqual(vendor_block, {"hook_sha256": FLIGHT_SHA256, "plugin_sha256": None})
        self.assertEqual(save_block, dict(NO_SAVE, slots_before=[]))
        self.assertEqual(list(save_block), ["kind", "start", "sha256", "snapshot", "slots_before"])
        self.assertEqual(lines, [])
        # What the readers make of it.
        key = self.key_of(vendor_block, hook_pack, save_block)
        self.assertEqual((key["save"], key["hook"], key["save kind"]),
                         ("none (new game)", "virage 9.9.9 (sha256 %s)" % FLIGHT_SHA256[:12], "none"))
        self.assertEqual((key["hook build"], key["plugin build"]),
                         ("VIrage 9.9.9 (sha256 %s)" % FLIGHT_SHA256[:12], report.FLIGHT_FILE_PLUGIN))
        self.assertEqual(runners.start_of_run({"save": save_block}), "new_game")
        self.same_shape_as_the_readers_tests(hook_pack, save_block, practice=False)

    def test_a_practice_run_of_the_flight_file_records_that_there_was_no_file(self):
        run, run_dir, host, lines = self.flight_run(fake=True)
        # The version is the pinned one, so that the checks know which start-up texts to look for; a build that
        # pins no release has no version to name.
        for pinned, version in ((mock.Mock(return_value=FLIGHT_PIN), "9.9.9"),
                                (mock.Mock(side_effect=virage.VirageError("this build names no release")),
                                 runone.PRACTICE_FLIGHT_FILE_VERSION)):
            with self.subTest(version=version), mock.patch.object(virage, "pin", pinned):
                flight = runone._flight_file_record(run, "virage", host, run_dir)
                vendor_block, hook_pack, save_block = runone._hook_pack_block(
                    run, "virage", host, run_dir, {"save_sha256": None, "save": None, "start": "new_game"}, flight)
                self.assertEqual(flight, {"version": version, "sha256": None, "pinned_sha256": None, "bytes": None,
                                          "commit": None, "fake": True})
                self.assertIs(flight["fake"], True)
                self.assertEqual(hook_pack, {"version": None, "provider": "virage", "hook_sha256": None,
                                             "plugin_sha256": None, "flight_file": flight})
                self.assertEqual(vendor_block, {})
                self.assertEqual(save_block, dict(NO_SAVE, slots_before=[]))
                key = self.key_of(vendor_block, hook_pack, save_block)
                self.assertEqual((key["save"], key["hook"], key["hook build"], key["plugin build"]),
                                 ("none (new game)", "virage %s (practice)" % version, "fake", "fake"))
                self.same_shape_as_the_readers_tests(hook_pack, save_block, practice=True)
        self.assertEqual(runone.PRACTICE_FLIGHT_FILE_VERSION, "practice")
        self.assertEqual(lines, [])

    def test_a_copy_of_the_flight_file_that_is_gone_or_changed_ends_the_preparation(self):
        run, run_dir, host, _lines = self.flight_run()
        staged = os.path.join(run_dir, "virage", "virage.dll")

        def refused(pinned=None):
            with mock.patch.object(virage, "pin", pinned or mock.Mock(return_value=FLIGHT_PIN)):
                with self.assertRaises(runone._Failure) as caught:
                    runone._flight_file_record(run, "virage", host, run_dir)
            self.assertEqual(caught.exception.code, "prepare_failed")
            detail = caught.exception.detail
            self.assertTrue(detail.endswith(NOT_STARTED), detail)
            for word in ("Traceback", "Error:", "\n"):
                self.assertNotIn(word, detail)
            return detail

        gone = refused()
        self.assertIn("can no longer be read", gone)
        self.assertIn(staged, gone)
        write(staged, FLIGHT_BYTES + b"one byte more")
        changed = refused()
        self.assertIn("is no longer the file rbench checked", changed)
        self.assertIn(staged, changed)
        for detail in (gone, changed):
            # What happened, the likely cause, what to do; never the advice to turn a protection off.
            self.assertIn("for example an antivirus program. Run again, or leave --provider out to fly from the "
                          "benchmark save. " + NOT_STARTED, detail)
            self.assertNotIn("switch", detail.lower())
        write(staged, FLIGHT_BYTES)
        no_pin = refused(mock.Mock(side_effect=virage.VirageError("this build of rbench names no VIrage release")))
        self.assertIn("this build of rbench names no VIrage release", no_pin)
        with mock.patch.object(virage, "pin", return_value=FLIGHT_PIN):
            self.assertEqual(runone._flight_file_record(run, "virage", host, run_dir)["sha256"], FLIGHT_SHA256)

    def test_the_copy_is_read_once_more_just_before_the_runner_starts(self):
        # The capture is started between the preparation and the runner's start, and that can wait for a rights
        # prompt for any length of time. A copy that is another file or gone by then is not loaded: the runner
        # is not started, and the words are those of the preparation.
        run, run_dir, host, _lines = self.flight_run()
        run.run_dir, run.host, run.provider = run_dir, host, "virage"
        run.record = {"save": dict(NO_SAVE)}
        staged = os.path.join(run_dir, "virage", "virage.dll")
        write(staged, FLIGHT_BYTES)
        started = mock.Mock(side_effect=AssertionError("the runner was started"))
        with mock.patch.object(virage, "pin", return_value=FLIGHT_PIN), \
                mock.patch.object(runone, "spawn_process", started):
            prepared = {"flight_file": runone._flight_file_record(run, "virage", host, run_dir)}
            self.assertIsNone(runone._read_the_flight_file_again(run, prepared))
            for change, words in ((lambda: write(staged, FLIGHT_BYTES + b"one byte more"),
                                   "is no longer the file rbench checked"),
                                  (lambda: os.remove(staged), "can no longer be read")):
                change()
                with self.subTest(words=words):
                    with self.assertRaises(runone._Failure) as caught:
                        runone._start_runner(run, prepared)
                    self.assertEqual(caught.exception.code, "prepare_failed")
                    self.assertIn(words, caught.exception.detail)
                    self.assertIn(staged, caught.exception.detail)
                    self.assertTrue(caught.exception.detail.endswith(NOT_STARTED), caught.exception.detail)
        started.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(run_dir, "runner.log")))
        # The look for saves came first and stands in the record of the run that was not started.
        self.assertEqual(run.record["save"], dict(NO_SAVE, slots_before=[]))
        # A practice run has no file, and a flight from a save has no flight file: nothing is read for them.
        with mock.patch.object(runone, "_flight_file_record", side_effect=AssertionError("a file was read")):
            run.fake = True
            self.assertIsNone(runone._read_the_flight_file_again(run, {"flight_file": {"version": "9.9.9",
                                                                                       "fake": True}}))
            run.fake = False
            for from_a_save in ({"flight_file": None}, {}):
                self.assertIsNone(runone._read_the_flight_file_again(run, from_a_save))

    def test_the_saves_found_before_a_new_game_are_recorded_by_name(self):
        run, run_dir, host, lines = self.flight_run()
        data = {"save_sha256": None, "save": None, "start": "new_game"}
        flight = {"version": "9.9.9", "sha256": None, "pinned_sha256": None, "bytes": None, "commit": None,
                  "fake": True}
        title = os.path.join(run_dir, "data", runners.TITLE_ID)
        self.assertEqual(runone._save_slots(run, run_dir), [])
        # A settings profile container and a player record are no saves: the game loads neither as one.
        user = os.path.join(title, "saves", "0009000000000001", "00000000-0000-0000-0000-00007952987a")
        for name in ("SettingsProfileSettings~fedcba9876543210", "Player~0123456789abcdef"):
            os.makedirs(os.path.join(user, name, "v1"))
        self.assertEqual(runone._save_slots(run, run_dir), [])
        self.assertEqual(runone._hook_pack_block(run, "virage", host, run_dir, data, flight)[2],
                         dict(NO_SAVE, slots_before=[]))
        shutil.rmtree(os.path.join(run_dir, "data"))
        self.assertEqual(runone._save_slots(run, run_dir), [], "no data folder: nothing the game could load")
        shutil.copytree(SAVE_FIXTURE, os.path.join(run_dir, "data"))
        self.assertEqual(runone._save_slots(run, run_dir), FIXTURE_SLOTS)
        self.assertEqual(runone._hook_pack_block(run, "virage", host, run_dir, data, flight)[2],
                         dict(NO_SAVE, slots_before=FIXTURE_SLOTS))
        self.assertEqual(lines, [])
        # Nobody could look: no list is recorded, and the check that reads it answers that it does not know.
        with mock.patch.dict(sys.modules, {"rbench.save": None}):
            self.assertEqual(runone._hook_pack_block(run, "virage", host, run_dir, data, flight)[2], NO_SAVE)
        self.assertEqual(len(lines), 1)
        self.assertIn("could not be searched for saves", lines[0])

    def test_the_look_for_saves_just_before_the_start(self):
        run, run_dir, _host, lines = self.flight_run()
        run.run_dir = run_dir
        # A flight from a save: its record is left as it is.
        from_save = {"kind": "own", "start": "save", "sha256": "5a7e00000001", "snapshot": "S1"}
        for block in (dict(from_save), {"kind": "own", "sha256": None, "snapshot": None}, {}):
            run.record = {"save": dict(block)}
            runone._look_for_saves(run)
            self.assertEqual(run.record["save"], block)
        # A new game: the list is taken again at that moment, whatever was found while the run was prepared.
        run.record = {"save": dict(NO_SAVE, slots_before=["SARC0009~0123456789abcdef"])}
        runone._look_for_saves(run)
        self.assertEqual(run.record["save"], dict(NO_SAVE, slots_before=[]))
        self.assertEqual(lines, [])
        shutil.rmtree(os.path.join(run_dir, "data"))
        shutil.copytree(SAVE_FIXTURE, os.path.join(run_dir, "data"))
        # A save that is there at that moment: the list is recorded, and the run ends before the runner starts.
        run.record = {"save": dict(NO_SAVE)}
        with self.assertRaises(runone._Failure) as caught:
            runone._look_for_saves(run)
        self.assertEqual(run.record["save"], dict(NO_SAVE, slots_before=FIXTURE_SLOTS))
        self.assertEqual(lines, [])
        self.assertEqual(caught.exception.code, "prepare_failed")
        said = caught.exception.detail
        self.assertTrue(said.startswith("A save is in the run's data folder before the start ("), said)
        self.assertTrue(said.endswith("so this would not be a new game. Run again. The game was not started."), said)
        for name in FIXTURE_SLOTS:
            self.assertIn(name, said)
        # Through the start itself: the look comes first, so the runner is not started and has no log.
        started = mock.Mock(side_effect=AssertionError("the runner was started"))
        run.record = {"save": dict(NO_SAVE)}
        with mock.patch.object(runone, "spawn_process", started):
            with self.assertRaises(runone._Failure) as caught:
                runone._start_runner(run, {"flight_file": None})
        self.assertEqual((caught.exception.code, caught.exception.detail), ("prepare_failed", said))
        started.assert_not_called()
        self.assertFalse(os.path.exists(os.path.join(run_dir, "runner.log")))

    def test_the_fingerprint_of_a_new_game_names_the_file_that_flew(self):
        data = route.load_route(runners.ROUTE_NAME)
        from_save = route.fingerprint(data, [1, 2], False)
        real = runone._late_fingerprint(data, [1, 2], False, "new_game", {"sha256": FLIGHT_SHA256})
        practice = runone._late_fingerprint(data, [1, 2], False, "new_game", {"sha256": None, "fake": True})
        self.assertEqual(real, route.fingerprint(data, [1, 2], False, start="new_game", flight_file=FLIGHT_SHA256))
        self.assertEqual(practice, route.fingerprint(data, [1, 2], False, start="new_game",
                                                     flight_file=route.PRACTICE_FLIGHT_FILE))
        self.assertEqual(len({from_save, real, practice}), 3)
        # Where the report works a fingerprint out again, it gets the same one from what the run records.
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        env = route.plugin_env(data, route.plan_passes(data, [1, 2], False), folder, start="new_game")
        for flight, expected in (({"sha256": FLIGHT_SHA256}, real), ({"sha256": None, "fake": True}, practice)):
            again = report.route_fingerprint({"save": dict(NO_SAVE), "hook_pack": {"flight_file": flight},
                                              "env": env, "route": {"fingerprint": None}}, folder)
            self.assertEqual(again, expected)
        # Without the file's hash there is no fingerprint, and the run does not go on with none or with the one of
        # a flight from a save. Only practice mode ("fake": true, exactly) names no file.
        for flight in (None, {}, {"sha256": None}, {"sha256": "not a hash"}, {"sha256": FLIGHT_SHA256.upper()},
                       {"sha256": None, "fake": "yes"}):
            with self.subTest(flight=flight):
                with self.assertRaises(runone._Failure) as caught:
                    runone._late_fingerprint(data, [1, 2], False, "new_game", flight)
                self.assertEqual(caught.exception.code, "prepare_failed")
                self.assertTrue(caught.exception.detail.endswith(NOT_STARTED), caught.exception.detail)
                self.assertNotIn("RouteError", caught.exception.detail)

    def base_record(self, **more):
        data = route.load_route(runners.ROUTE_NAME)
        return runone._base_record("20261224T000000Z-alder-a", "", {"name": "alder"}, {"name": "a"}, data, [1], False,
                                   "virage", "none", route.plan_passes(data, [1], False), {"gpu": "Test GPU"},
                                   **more)

    def test_the_record_of_a_new_game_never_begins_as_a_flight_from_a_save(self):
        data = route.load_route(runners.ROUTE_NAME)
        from_save = self.base_record()
        self.assertEqual(from_save["route"]["fingerprint"], route.fingerprint(data, [1], False))
        self.assertEqual(from_save["save"], {})
        self.assertEqual(self.base_record(start="save"), dict(from_save, created_utc=mock.ANY, clock_sync=mock.ANY))
        # Before the run is staged nobody knows the file that will fly: no fingerprint yet, and the save block
        # says at once that there is no save. A run that fails while it is prepared stays so.
        new_game = self.base_record(start="new_game")
        self.assertIsNone(new_game["route"]["fingerprint"])
        self.assertEqual(new_game["save"], NO_SAVE)
        self.assertEqual(list(new_game), list(from_save))
        self.assertEqual((runners.start_of_run(from_save), runners.start_of_run(new_game)), ("save", "new_game"))
        self.assertIsNone(report.route_fingerprint(new_game))
        key = report.comparability_key(new_game, {})
        self.assertEqual((key["route"], key["save"]), (None, "none (new game)"))

    def test_a_run_from_a_save_says_so_and_no_reader_changes_its_answer(self):
        # What runone writes for a flight from a save from now on: the word "save" at save.start.
        lines = []
        run = types.SimpleNamespace(cfg={"work_dir": "D:\\data"}, fake=True, log=lines.append)
        with mock.patch.dict(sys.modules, {"rbench.save": None}):
            for data in ({"save_sha256": None}, {"save_sha256": None, "save": None, "start": "save"}):
                vendor_block, hook_pack, save_block = runone._hook_pack_block(run, "shvi", {}, "D:\\data\\r", data)
                self.assertEqual(save_block, {"kind": "own", "start": "save", "sha256": None, "snapshot": None})
                self.assertEqual((vendor_block, hook_pack), ({}, {"version": None, "provider": "shvi", "fake": True}))
            copied = {"save_sha256": "5a7e00000001", "start": "save",
                      "save": {"snapshot": "own-0123456789ab", "kind": "bundled", "title": "Downtown"}}
            save_block = runone._hook_pack_block(run, "shvi", {}, "D:\\data\\r", copied)[2]
        self.assertEqual(save_block, {"kind": "bundled", "start": "save", "sha256": "5a7e00000001",
                                      "snapshot": "own-0123456789ab", "title": "Downtown"})
        self.assertEqual(list(save_block), ["kind", "start", "sha256", "snapshot", "title"])
        self.assertEqual(lines, [])
        # A record with the word and the same record without it (every run made before) are read alike: the same
        # start, the same checks word for word, the same verdict, the same ranking values.
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        record = cs.make_run(folder, "alder", "a", schema="rbench-run-2")
        self.assertNotIn("start", record["save"])

        def read():
            checks = checks_api.run_checks(folder)
            loaded = report.load_run(folder)
            key = report.comparability_key(loaded["run"], loaded["results"], loaded["checks"], folder)
            return runners.start_of_run(loaded["run"]), checks["checks"], checks["verdict"], checks["counts"], key

        before = read()
        record["save"] = {"kind": record["save"]["kind"], "start": "save", "sha256": record["save"]["sha256"],
                          "snapshot": record["save"]["snapshot"]}
        cs.write_json(os.path.join(folder, "run.json"), record)
        after = read()
        self.assertEqual(before[0], "save")
        self.assertEqual(after, before)

    def test_a_practice_host_is_named_after_the_provider_whose_folder_the_run_uses(self):
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg = core_support.fake_config(work)
        for provider, owner in (("shvi", "shvi"), ("vise", "vise"), ("virage", "shvi"), ("play", "play")):
            with self.subTest(provider=provider):
                host = runone._fake_host(cfg, "alder", provider)
                self.assertEqual(host["host_dir"], os.path.join(work, "hosts", "fake-alder-%s" % owner))
                self.assertEqual(hosts.read_record(host["host_dir"])["provider"], owner)
        # The new start flies from the folder a practice flight from a save uses: no folder of its own.
        self.assertEqual(sorted(os.listdir(os.path.join(work, "hosts"))),
                         ["fake-alder-play", "fake-alder-shvi", "fake-alder-vise"])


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
                                  ("alder", {"preset_name": "../a"})):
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
        self.assertRegex(result["output"], r"a timed run is on: .*, since \d{4}-\d\d-\d\d \d\d:\d\d UTC\)")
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

    def test_what_the_preflight_says_of_the_folders(self):
        spaced = core_support.fake_config(os.path.join(self.work, "Ann Lee"))
        os.makedirs(spaced["work_dir"])
        chosen = dict(core_support.fake_config(self.work), runs_dir=os.path.join(self.work, "runs"))
        found = {}
        with core_support.stub_modules(), mock.patch.object(paths, "access_problems", return_value=[]):
            for name, cfg in (("default", core_support.fake_config(self.work)), ("spaced", spaced),
                              ("chosen", chosen)):
                found[name] = next(check["detail"] for check in runone.preflight(cfg, "alder", "shvi")
                                   if check["id"] == "work-folder")
        self.assertEqual(found["default"], self.work)
        self.assertEqual(found["spaced"], "%s. Step 1 of the setup offers a folder that works"
                         % paths.rule_sentence(spaced["work_dir"]), "one sentence, however many folders lie in it")
        for words, path in (("runs folder", chosen["runs_dir"]), ("main saves folder", paths.play_dir(chosen))):
            self.assertIn("%s %s" % (words, path), found["chosen"])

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

    def test_an_open_launcher_is_a_warning_and_stops_nothing(self):
        one = {"pid": 1, "name": "alder-launcher.exe", "runner": "alder"}
        for running, words in (
                ([], None), ([one, dict(one, pid=2)], "alder-launcher.exe is open. Close it: it could update itself or "
                                                      "start a game during the run"),
                ([one, dict(one, name="a.exe")], "a.exe and alder-launcher.exe are open. Close them: they could update "
                                                 "themselves or start a game during the run")):
            with core_support.stub_modules():
                launchers = runone.optional_module("launchers")         # as the preflight gets it
                with mock.patch.object(launchers, "running", return_value=running):
                    checks = runone.preflight(self.real_config(), "alder", "shvi")
            self.assertEqual([(check["state"], check["detail"]) for check in checks if check["id"] == "launcher"],
                             [("warn", words)] if words else [])
            order = [check["id"] for check in checks]
            if words:
                self.assertEqual(order[order.index("processes") + 1], "launcher")

    def test_a_game_from_a_launchers_folder_is_a_runner_whatever_its_name(self):
        self.running(("rowan-1.3.exe", pe_builder.runner_pe("ROWAN")), ("rowan-launcher.exe", pe_builder.launcher_pe()))
        opened = [{"pid": 4711, "name": "rowan-1.3.exe", "runner": "rowan"},
                  {"pid": 4712, "name": "rowan-launcher.exe", "runner": "rowan"}]
        with core_support.stub_modules():
            launchers = runone.optional_module("launchers")
            with mock.patch.object(launchers, "running", return_value=opened):
                checks = {check["id"]: check for check in runone.preflight(self.real_config(), "alder", "shvi")}
        self.assertEqual((checks["processes"]["state"], checks["processes"]["detail"]), (
            "fail", "running now: rowan-1.3.exe (process 4711). Quit the game or close that program, then start again"))
        self.assertTrue(checks["launcher"]["detail"].startswith("rowan-launcher.exe is open. "), checks["launcher"])

    def test_a_stop_that_came_before_a_run_of_a_job_had_the_lock_is_meant_for_it(self):
        # The run waits then for the runner of the one before it. The job cleared old requests when it started.
        for job, status in ((None, "complete"), ({"id": "J1", "index": 2, "of": 3, "repeat": 2}, "aborted")):
            lock.write_stop(self.work)
            run = core_support.run_fake(self.work, job=job)
            self.assertEqual(run["record"]["status"], status, run["output"][-3000:])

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

    def running(self, *programs):
        """Patches Windows' list of programs: each a file name and the bytes of its file; process ids from 4711 on."""
        images = {}
        for pid, (name, data) in enumerate(programs, 4711):
            images[pid] = os.path.join(self.work, "running", str(pid), name)
            write(images[pid], data)
        listed = [{"pid": pid, "ppid": 1, "name": os.path.basename(path)} for pid, path in images.items()]
        for name, stand_in in (("list_processes", lambda: list(listed)), ("process_image", images.get)):
            patch = mock.patch.object(winutil, name, side_effect=stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        return listed

    def test_a_runner_of_the_library_refuses_a_benchmark_beside_it(self):
        cfg = core_support.fake_config(self.work, fake=False)
        core_support.library_build(cfg, "rowan", "rowan.exe")
        core_support.library_build(cfg, "rowan", "launcher.exe", "exe-ba9876543210")
        with open(core_support.library_build(cfg, "juniper", "juniper.exe"), "w", encoding="utf-8") as handle:
            handle.write("{")                           # a damaged record stops no run
        runner, other = pe_builder.runner_pe("ROWAN"), pe_builder.build_pe(imports=["user32.dll"], subsystem=2)
        listed = self.running(("Rowan.exe", runner), ("launcher.exe", other), ("spruce-two.exe", runner))
        found = self.real_checks("shvi")["processes"]
        self.assertEqual((found["state"], found["detail"]), (
            "fail", "running now: Rowan.exe (process 4711). Quit the game or close that program, then start again"))
        self.assertEqual(self.real_checks("shvi", purpose="dry")["processes"]["state"], "warn")
        # A benchmark that another rbench flies: its game must not be closed, and "lock" says what is on.
        held = lock.RunLock(self.work)
        held.acquire({"runner": "rowan"})
        checks = self.real_checks("shvi")
        held.release()
        self.assertEqual((checks["lock"]["state"], checks["processes"]["detail"]),
                         ("fail", "running now: Rowan.exe (process 4711)"))
        del listed[0]
        self.assertEqual(self.real_checks("shvi")["processes"]["state"], "ok",
                         "a program that only has a runner's name, and a runner that is not in the library")
        listed.append({"pid": 4, "ppid": 1, "name": "cargo.exe"})
        self.assertIn("running now: cargo.exe (process 4)", self.real_checks("shvi")["processes"]["detail"])

    def test_a_run_waits_for_a_runner_that_is_still_closing(self):
        # The run before this one in a job has just closed it, and a run that is refused ends the job.
        looks = []

        def listed():
            looks.append(1)
            return [{"pid": 4711, "ppid": 1, "name": runners.FAKE_FOREIGN_PROCESS}] if len(looks) < 4 else []

        held = lock.RunLock(self.work)                  # so that the run is refused in any case
        held.acquire({"runner": "birch"})
        self.addCleanup(held.release)
        lock.write_stop(self.work)                      # of an earlier run: this one is by itself, in no job
        with mock.patch.object(winutil, "list_processes", side_effect=listed), \
                mock.patch.object(winutil, "process_image", return_value=os.path.join(self.work, "x.exe")):
            dry = core_support.run_fake(self.work, dry_run=True)["output"]
            looks.clear()
            real = core_support.run_fake(self.work)["output"]
        self.assertIn("preflight [WARN] processes: running now: ", dry, "which starts nothing, so it does not wait")
        self.assertIn("preflight [FAIL] lock: ", real)
        self.assertNotIn("processes", real)

    def test_what_is_another_runner(self):
        cfg = core_support.fake_config(self.work, fake=False)
        self.running(("rowan.exe", pe_builder.runner_pe("ROWAN")))
        with mock.patch.object(winutil, "in_job", side_effect=lambda job, pid: (job, pid) == (77, 4711)):
            self.assertTrue(runone.is_foreign(cfg, 4711))
            self.assertFalse(runone.is_foreign(cfg, 4711, 77), "the run's own runner started it")
            self.assertFalse(runone.is_foreign(dict(cfg, fake=True), 4711, 77))
            self.assertTrue(runone.is_foreign(dict(cfg, fake=True), 4711))
        self.assertFalse(runone.is_foreign(cfg, 4712), "Windows does not say what it is")

    def real_config(self):
        """A real (not fake) configuration of the old form naming the runner alder; nothing of it exists."""
        return core_support.fake_config(self.work, fake=False, runners={"alder": {
            "exe": os.path.join(self.work, "build", "alder.exe"), "cache_dir": os.path.join(self.work, "cache")}})

    # ---- preflight of a run that starts a new game (provider virage), in a real configuration

    def game_file(self, name=firstrun.GAME_EXE_NAME, data=None):
        """A constructed program with the headers of the game build rbench supports (data: other bytes)."""
        path = os.path.join(self.work, "game", name)
        write(path, game_pe() if data is None else data)
        return path

    def real_checks(self, provider, purpose="run", flight_file=None, hook_pack=(), **cfg):
        """{id: check} of a preflight in a real configuration with the runner alder. flight_file: what the helper
        of providers answers (None: the helper itself is asked); hook_pack: the problems the hook pack reports."""
        cfg = dict({"game_exe": self.game_file()} if "game_exe" not in cfg else {}, **cfg)
        cfg = core_support.fake_config(self.work, fake=False, runners={"alder": {
            "exe": os.path.join(self.work, "build", "alder.exe"), "cache_dir": os.path.join(self.work, "cache")}},
            **cfg)
        helper = mock.patch.object(providers, "flight_file_preflight", return_value=flight_file) \
            if flight_file is not None else mock.patch.object(virage, "pin", return_value=FLIGHT_PIN)
        # The screen of the PC that runs the test is not this test's business (and asking Windows takes a second).
        screen = mock.patch.object(runone.winutil, "display_state", return_value=display.fake_state("open"))
        with core_support.stub_modules(), screen, helper as asked:
            sys.modules["rbench.vendor"].verify_vendor = lambda cfg: list(hook_pack)
            checks = runone.preflight(cfg, "alder", provider, purpose=purpose)
        self.assertEqual(len({check["id"] for check in checks}), len(checks), "every check has an id of its own")
        self.asked = asked
        return {check["id"]: check for check in checks}

    def test_real_preflight_of_a_new_game_asks_for_the_flight_file_and_not_for_the_hook_pack(self):
        broken = ["the hook pack's core is missing (constructed)"]
        missing = {"problems": [providers.FLIGHT_FILE_MISSING], "ok": ""}
        for purpose in ("run", "dry"):
            # A dry run stages the file like a live one, so it is refused as well.
            with self.subTest(purpose=purpose):
                checks = self.real_checks("virage", purpose, flight_file=missing, hook_pack=broken)
                self.assertEqual(self.asked.call_count, 1)
                # The helper's sentence as it is: it says what to do itself, and nothing about a setup is added.
                self.assertEqual(checks["flight-file"],
                                 {"id": "flight-file", "state": "fail", "detail": providers.FLIGHT_FILE_MISSING})
                self.assertEqual(runone.format_check(checks["flight-file"]),
                                 "[FAIL] flight-file: VIrage's flight file is not downloaded yet. Download it first "
                                 "(run: rbench-cli virage install), or leave --provider out to fly from the "
                                 "benchmark save.")
                self.assertIn(checks["flight-file"], runone.refusals(checks.values()))
                # The hook pack is no part of such a run: its state is neither asked for nor told.
                self.assertNotIn("vendor", checks)
                self.assertFalse([check for check in checks.values() if "hook pack" in check["detail"]])
        two = self.real_checks("virage", flight_file={"problems": ["One thing is wrong.", "Another too."], "ok": ""})
        self.assertEqual(two["flight-file"]["detail"], "One thing is wrong. Another too.")
        ready = providers.FLIGHT_FILE_OK % ("9.9.9", os.path.join(self.work, "vendor", "virage", "9.9.9", "virage.dll"))
        checks = self.real_checks("virage", flight_file={"problems": [], "ok": ready}, hook_pack=broken)
        self.assertEqual((checks["flight-file"]["state"], checks["flight-file"]["detail"]), ("ok", ready))
        self.assertNotIn("vendor", checks)
        # The helper itself, with a pinned release that was never downloaded: the same sentence.
        checks = self.real_checks("virage", hook_pack=broken)
        self.assertEqual((checks["flight-file"]["state"], checks["flight-file"]["detail"]),
                         ("fail", providers.FLIGHT_FILE_MISSING))
        # A flight from a save is judged as before: by the hook pack, with the advice to run the setup.
        for provider in ("shvi", "vise", None):
            with self.subTest(provider=provider):
                checks = self.real_checks(provider, flight_file=missing, hook_pack=broken)
                self.asked.assert_not_called()
                self.assertNotIn("flight-file", checks)
                self.assertEqual(checks["vendor"]["state"], "fail")
                self.assertTrue(checks["vendor"]["detail"].startswith(broken[0]), checks["vendor"])
                self.assertTrue(checks["vendor"]["detail"].endswith(" (run: bench.py setup)"), checks["vendor"])
        checks = self.real_checks("shvi", flight_file=missing)
        self.assertEqual((checks["vendor"]["state"], checks["vendor"]["detail"]), ("ok", "hook pack verified"))

    def test_real_preflight_of_a_new_game_judges_the_game_file_as_the_setup_does(self):
        ready = {"problems": [], "ok": "ready (constructed)"}
        good = self.game_file()
        checks = self.real_checks("virage", flight_file=ready, game_exe=good)
        self.assertEqual(checks["game"], {"id": "game", "state": "ok", "detail": good})
        self.assertNotIn("game-name", checks)
        # The right program under another name: a note, never a refusal.
        renamed = self.game_file("game.exe")
        checks = self.real_checks("virage", flight_file=ready, game_exe=renamed)
        self.assertEqual((checks["game"]["state"], checks["game-name"]["state"]), ("ok", "note"))
        self.assertIn(firstrun.GAME_EXE_NAME, checks["game-name"]["detail"])
        self.assertIn("game.exe", checks["game-name"]["detail"])
        self.assertNotIn(checks["game-name"], runone.refusals(checks.values()))
        # Another build of the game, a file that is no program, a file that is not there, no file at all: the
        # flight file would give up without a word, so each refuses the run, a dry run too. A flight from a save
        # asks only for a file, as before.
        other_build = self.game_file("other-build.exe", game_pe(stamp=firstrun.GAME_TIME_DATE_STAMP + 1))
        no_program = self.game_file("no-program.exe", b"not a program at all")
        gone = os.path.join(self.work, "game", "gone.exe")
        for path, words, from_save in ((other_build, "the program's build stamp is", "ok"),
                                       (no_program, "this is not a Windows program", "ok"),
                                       (gone, "the file does not exist", "fail")):
            for purpose in ("run", "dry"):
                with self.subTest(path=os.path.basename(path), purpose=purpose):
                    found = self.real_checks("virage", purpose, flight_file=ready, game_exe=path)["game"]
                    self.assertEqual(found["state"], "fail")
                    self.assertTrue(found["detail"].startswith("the game file cannot be used (%s): " % path), found)
                    self.assertIn(words, found["detail"])
                    self.assertTrue(found["detail"].endswith(" Pick the game's program again in rbench's Setup."))
            self.assertEqual(self.real_checks("shvi", flight_file=ready, game_exe=path)["game"]["state"], from_save)
        found = self.real_checks("virage", flight_file=ready, game_exe="")["game"]
        self.assertEqual((found["state"], found["detail"]),
                         ("fail", "no game file is chosen. Pick the game's program in rbench's Setup."))
        self.assertEqual(self.real_checks("shvi", flight_file=ready, game_exe="")["game"]["detail"],
                         "game_exe is not a file: ''")

    def test_real_preflight_of_a_new_game_goes_on_without_the_profile_container(self):
        ready = {"problems": [], "ok": "ready (constructed)"}
        # None chosen: a warning. Nothing is pressed in such a run, so nothing can click through a first-run
        # setup. A flight from a save is refused, as before.
        checks = self.real_checks("virage", flight_file=ready)
        self.assertEqual(checks["profile"]["state"], "warn")
        self.assertNotIn(checks["profile"], runone.refusals(checks.values()))
        self.assertIn("no settings profile is chosen", checks["profile"]["detail"])
        self.assertTrue(checks["profile"]["detail"].endswith(
            ". The run goes on without it, and is then ranked only with runs that had none either"))
        self.assertNotIn("accept", checks["profile"]["detail"])
        self.assertEqual(self.real_checks("virage", "dry", flight_file=ready)["profile"]["state"], "warn")
        for provider in ("shvi", None):
            from_save = self.real_checks(provider, flight_file=ready)
            self.assertEqual(from_save["profile"]["state"], "fail")
            self.assertNotIn("goes on without it", from_save["profile"]["detail"])
            self.assertEqual(self.real_checks(provider, "dry", flight_file=ready)["profile"]["state"], "warn")
        # One that is in place and good.
        core_support.make_profile_vendor(self.work)
        for provider in ("virage", "shvi"):
            self.assertEqual(self.real_checks(provider, flight_file=ready)["profile"]["state"], "ok", provider)
        # A save setting that names a snapshot which is gone costs a flight from a save its container. A new game
        # reads no save, and keeps it.
        broken_save = {"active": "own-000000000000"}
        self.assertEqual(self.real_checks("shvi", flight_file=ready, save=broken_save)["profile"]["state"], "fail")
        self.assertEqual(self.real_checks("virage", flight_file=ready, save=broken_save)["profile"]["state"], "ok")
        # One that is there and cannot be used (here: two of them) still refuses every run.
        core_support.make_profile_vendor(self.work, name="SettingsProfileSettings~0123456789abcdef")
        for provider in ("virage", "shvi"):
            bad = self.real_checks(provider, flight_file=ready)
            self.assertEqual(bad["profile"]["state"], "fail", provider)
            self.assertIn("more than one profile container", bad["profile"]["detail"])
            self.assertIn(bad["profile"], runone.refusals(bad.values()))
            self.assertEqual(self.real_checks(provider, "dry", flight_file=ready)["profile"]["state"], "warn")

    def test_real_preflight_reads_the_proxy_and_the_host_from_the_providers_traits(self):
        ready = {"problems": [], "ok": "ready (constructed)"}
        built = os.path.join(self.work, "proxy", "build", providers.PROXY_NAME)
        host = {"state": "current", "host_dir": os.path.join(self.work, "hosts", "alder-shvi"),
                "detail": "as installed (constructed)", "starts": 3}
        with mock.patch.object(providers, "proxy_build_path", return_value=built), \
                mock.patch.object(runone, "_host_status", return_value=host) as hosted:
            # rbench's own proxy loads the flight file, so it must be built for the new start as for shvi; VISE
            # brings its own.
            for provider, wanted in (("virage", True), ("shvi", True), (None, True), ("vise", False)):
                with self.subTest(provider=provider):
                    checks = self.real_checks(provider, flight_file=ready)
                    self.assertEqual("proxy" in checks, wanted)
                    if wanted:
                        self.assertEqual(checks["proxy"]["state"], "fail")
                        self.assertIn(built, checks["proxy"]["detail"])
                    # The host is asked for with the provider's own name: hosts knows whose folder its runs use.
                    self.assertEqual(hosted.call_args[0][2], provider or "shvi")
                    self.assertEqual(checks["host-alder"]["state"], "ok")
            write(built, b"MZ constructed proxy")
            for provider in ("virage", "shvi"):
                found = self.real_checks(provider, flight_file=ready)["proxy"]
                self.assertEqual((found["state"], found["detail"]), ("ok", built))
            # A name that is no provider: said as a failed check, and the rest is judged as the default start.
            checks = self.real_checks("luau", flight_file=ready)
            self.assertEqual(checks["provider"],
                             {"id": "provider", "state": "fail", "detail": "unknown provider 'luau'"})
            self.assertEqual((checks["vendor"]["state"], hosted.call_args[0][2]), ("ok", "shvi"))
            self.assertNotIn("provider", self.real_checks("virage", flight_file=ready))
        self.assertEqual(hosts.host_provider("virage"), "shvi")

    def test_preflight_of_a_new_game_in_a_fake_configuration(self):
        cfg = core_support.fake_config(self.work)
        with core_support.stub_modules():
            checks = {check["id"]: check for check in runone.preflight(cfg, "alder", "virage")}
            default = {check["id"]: check for check in runone.preflight(cfg, "alder", "shvi")}
        self.assertEqual(checks["flight-file"]["state"], "skip")
        self.assertNotIn("vendor", checks)
        self.assertEqual(sorted(set(default) - set(checks)), ["vendor"])
        self.assertEqual(sorted(set(checks) - set(default)), ["flight-file"])
        self.assertEqual(runone.refusals(checks.values()), [])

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

    def test_streamline_at_every_start_sets_the_runners_switch_and_is_recorded(self):
        variables = {"LARP_STREAMLINE_LAZY": "0"}
        with mock.patch.object(runone.streamline, "always_variables", return_value=variables):
            result = core_support.run_fake(self.work, dry_run=True, streamline="always")
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual(result["record"]["streamline"], {"asked": "always", "variables": variables})
        self.assertEqual(result["record"]["env"]["LARP_STREAMLINE_LAZY"], "0")
        plain = core_support.run_fake(self.work, dry_run=True)
        self.assertNotIn("streamline", plain["record"])
        self.assertNotIn("LARP_STREAMLINE_LAZY", plain["record"]["env"])
        self.assertEqual(core_support.run_fake(self.work, dry_run=True, streamline="off")["code"], runone.EXIT_USAGE)

    def test_the_runners_own_weather_changes_are_switched_off_for_a_route_with_a_weather(self):
        with mock.patch.object(runone.weather.settings_ini, "strings_in_exe", side_effect=lambda exe, names: set(names)):
            result = core_support.run_fake(self.work, dry_run=True)
            self.assertEqual(result["code"], 0, result["output"])
            self.assertEqual(result["record"]["weather"], {"variables": {"LARP_WEATHER_FIX": "0"}})
            self.assertEqual(result["record"]["env"]["LARP_WEATHER_FIX"], "0")
            with mock.patch.object(runone.weather, "set_by_route", return_value=False):
                free = core_support.run_fake(self.work, dry_run=True)
        self.assertNotIn("weather", free["record"])
        self.assertNotIn("LARP_WEATHER_FIX", free["record"]["env"])
        # A runner without the switch (here Python, the fake runner's program) starts as it always did.
        plain = core_support.run_fake(self.work, dry_run=True)
        self.assertEqual(plain["record"]["weather"], {"variables": {}})
        self.assertNotIn("LARP_WEATHER_FIX", plain["record"]["env"])

    def test_a_flight_in_another_weather(self):
        with mock.patch.object(runone.weather.settings_ini, "strings_in_exe", side_effect=lambda exe, names: set(names)):
            wet = core_support.run_fake(self.work, dry_run=True, flight_weather="rain")
        self.assertEqual(wet["code"], 0, wet["output"])
        self.assertIn(", weather rain", wet["output"])
        self.assertEqual(wet["record"]["route"]["weather"], "rain")
        self.assertEqual(wet["record"]["weather"], {"variables": {"LARP_WEATHER_FIX": "0", "LARP_RAIN_FIX": "1"}})
        self.assertEqual(wet["record"]["env"]["LARP_RAIN_FIX"], "1")
        self.assertEqual(wet["record"]["env"]["BENCHMARK_P1_FLIGHT_WEATHER"], str(0x54A69840))
        own = core_support.run_fake(self.work, dry_run=True, flight_weather="sunny")
        self.assertNotIn("weather", own["record"]["route"])
        self.assertNotEqual(own["record"]["route"]["fingerprint"], wet["record"]["route"]["fingerprint"])
        self.assertEqual(own["record"]["route"]["fingerprint"],
                         core_support.run_fake(self.work, dry_run=True)["record"]["route"]["fingerprint"])
        self.assertEqual(core_support.run_fake(self.work, dry_run=True, flight_weather="snow")["code"],
                         runone.EXIT_USAGE)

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

    # ---- a run that starts a new game (provider virage), in practice mode

    def test_a_save_snapshot_does_not_go_with_a_new_game(self):
        cfg = core_support.fake_config(self.work)
        out = io.StringIO()
        with core_support.stub_modules():
            code = runone.run(cfg, "alder", zones="1", provider="virage", save_snapshot="own-0123456789ab", out=out,
                              quiet_sample_s=0)
        self.assertEqual(code, runone.EXIT_USAGE)
        self.assertIn("wrong arguments: provider virage starts a new game and uses no save: leave the save snapshot "
                      "out\n", out.getvalue())
        # The pairs of provider and input that do not go together are refused in the same way.
        for provider, method in (("virage", "keys"), ("virage", "script"), ("shvi", "none"), ("vise", "none")):
            out = io.StringIO()
            with core_support.stub_modules():
                self.assertEqual(runone.run(cfg, "alder", zones="1", provider=provider, input_method=method, out=out),
                                 runone.EXIT_USAGE, (provider, method))
            self.assertIn("wrong arguments: ", out.getvalue())
        # Refused before anything is made.
        for name in ("runs", "hosts"):
            self.assertFalse(os.path.exists(os.path.join(self.work, name)), name)
        self.assert_clean()

    def test_a_dry_run_of_a_new_game(self):
        # A PC with everything a flight from a save uses: an active save snapshot and a settings profile. The new
        # game takes the profile and leaves the save alone.
        cfg = core_support.fake_config(self.work)
        data = os.path.join(self.work, "user-data")
        shutil.copytree(SAVE_FIXTURE, data)
        snapshot = save.snapshot_save(cfg, data, "SARC0001~2222222222222222")
        save.set_active(cfg, "save", snapshot["id"], persist=False)
        _, tree = core_support.make_profile_vendor(self.work)
        with mock.patch.object(virage, "pin", return_value=FLIGHT_PIN):
            result = core_support.run_fake(self.work, dry_run=True, zones="1", cfg=cfg, provider="virage")
        self.assertEqual(result["code"], 0, result["output"])
        record, run_dir, output = result["record"], result["run_dir"], result["output"]
        self.assertIn(", provider virage, input none", output)
        self.assertEqual((record["provider"], record["input"], record["status"]), ("virage", "none", "prepared"))
        # No save: none copied, none named, and the active one neither read into the record nor changed.
        self.assertEqual(record["save"], dict(NO_SAVE, slots_before=[]))
        self.assertEqual(record["vendor"], {"profile_sha256": tree})
        self.assertEqual(cfg["save"]["active"], snapshot["id"])
        title = os.path.join(run_dir, "data", "7952987A")
        self.assertEqual([os.path.basename(path) for path in save.containers_in(title)],
                         [core_support.PROFILE_CONTAINER])
        self.assertTrue(record["profile_container"]["in_place"])
        self.assertNotIn("no_profile_container", record["flags"])
        self.assertTrue(os.path.isfile(os.path.join(title, "settings.ini")))
        said = [line for line in output.splitlines() if "data folder:" in line]
        self.assertEqual(len(said), 1, output)
        self.assertTrue(said[0].endswith("data folder: no save (a new game); settings profile container %s (v8) in "
                                         "place" % core_support.PROFILE_CONTAINER), said[0])
        # The flight file's place in the record. Practice mode stages no file, and says so.
        flight = {"version": "9.9.9", "sha256": None, "pinned_sha256": None, "bytes": None, "commit": None,
                  "fake": True}
        self.assertEqual(record["hook_pack"], {"version": None, "provider": "virage", "hook_sha256": None,
                                               "plugin_sha256": None, "flight_file": flight})
        # What staging sets, and the flight code's longer wait for a new game. Nothing is pressed: no key file
        # and no input script, as a variable or as a file. Nothing is recorded inside the game.
        env = record["env"]
        self.assertEqual({name: env.get(name) for name in (
            "RBENCH_PROXY", "RBENCH_HOOK_DLL", "RBENCH_HOOK_ENTRY", "RBENCH_PROXY_LOG", "VIRAGE_FLIGHT",
            "BENCHMARK_BOOT_FALLBACK", "BENCHMARK_GAME_EXE", "BENCHMARK_SCENARIO_STARTUP_TIMEOUT")}, {
            "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(run_dir, "virage", "virage.dll"),
            "RBENCH_HOOK_ENTRY": "-", "RBENCH_PROXY_LOG": os.path.join(run_dir, "proxy.log"), "VIRAGE_FLIGHT": "1",
            "BENCHMARK_BOOT_FALLBACK": "1", "BENCHMARK_GAME_EXE": firstrun.GAME_EXE_NAME,
            "BENCHMARK_SCENARIO_STARTUP_TIMEOUT": "1800"})
        self.assertEqual([name for name in env if name in ("BENCHMARK_STABLE_SECONDS", "RBENCH_KEYS_FILE")
                          or name.endswith("_INPUT_SCRIPT") or name in runners.FORBIDDEN_VARIABLES], [])
        self.assertEqual(sorted(name for name in env if name.startswith("VIRAGE_")), ["VIRAGE_FLIGHT"])
        self.assertEqual(env["RBENCH_FAKE_HOOK_LOG"], os.path.join(run_dir, "proxy.log"))
        # The practice runner is told which version's start-up texts to play: the one the record names.
        self.assertEqual(env["RBENCH_FAKE_FLIGHT_VERSION"], record["hook_pack"]["flight_file"]["version"])
        for name in ("keys.txt", "input-script.txt", "shvi", "runner.log"):
            self.assertFalse(os.path.exists(os.path.join(run_dir, name)), name)
        self.assertTrue(os.path.isdir(os.path.join(run_dir, "virage")))
        # It flies from the host folder of the default provider: no folder of its own.
        self.assertEqual(record["runner"]["host_dir"], os.path.join(self.work, "hosts", "fake-alder-shvi"))
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["fake-alder-shvi"])
        self.assertEqual(hosts.read_record(record["runner"]["host_dir"])["provider"], "shvi")
        # The fingerprint is the one of a new game flown by "no file", worked out after staging.
        flown = route.load_route(runners.ROUTE_NAME)
        self.assertEqual(record["route"]["fingerprint"],
                         route.fingerprint(flown, [1], False, start="new_game", flight_file=route.PRACTICE_FLIGHT_FILE))
        self.assertEqual(report.route_fingerprint(record, run_dir), record["route"]["fingerprint"])
        key = report.comparability_key(record, {}, None, run_dir)
        self.assertEqual((key["save"], key["hook"]), ("none (new game)", "virage 9.9.9 (practice)"))
        self.assert_clean()

        # The same PC, the same zone, from the save: everything as it was, and the two are never ranked together.
        with mock.patch.object(virage, "pin", side_effect=AssertionError("a flight from a save asked for the pin")):
            old = core_support.run_fake(self.work, dry_run=True, zones="1", cfg=cfg)
        self.assertEqual(old["code"], 0, old["output"])
        from_save = old["record"]
        self.assertEqual((from_save["provider"], from_save["input"]), ("shvi", "keys"))
        self.assertEqual(from_save["save"], {"kind": "own", "start": "save", "sha256": snapshot["sha256"],
                                             "snapshot": snapshot["id"], "title": snapshot["title"]})
        self.assertEqual(from_save["hook_pack"], {"version": None, "provider": "shvi", "fake": True})
        self.assertEqual(from_save["route"]["fingerprint"], route.fingerprint(flown, [1], False))
        self.assertEqual((from_save["env"]["BENCHMARK_SCENARIO_STARTUP_TIMEOUT"],
                          from_save["env"]["BENCHMARK_STABLE_SECONDS"]), ("300", "12"))
        self.assertEqual(from_save["env"]["RBENCH_KEYS_FILE"], os.path.join(old["run_dir"], "keys.txt"))
        self.assertEqual([name for name in from_save["env"] if name.startswith(("VIRAGE_", "BENCHMARK_BOOT",
                                                                               "BENCHMARK_GAME"))], [])
        self.assertNotIn("RBENCH_HOOK_ENTRY", from_save["env"])
        self.assertNotIn("RBENCH_FAKE_FLIGHT_VERSION", from_save["env"])
        self.assertEqual(from_save["runner"]["host_dir"], record["runner"]["host_dir"])
        self.assertIn("data folder: benchmark save and settings profile container", old["output"])
        self.assertEqual(list(from_save), list(record))
        old_key = report.comparability_key(from_save, {}, None, old["run_dir"])
        differing = sorted(field for field in report.BLOCKING_FIELDS
                           if key[field] is not None and old_key[field] is not None and key[field] != old_key[field])
        self.assertEqual(differing, ["hook", "route", "save"])

    def test_a_new_game_without_a_pinned_release_or_a_profile_and_with_the_other_run_options(self):
        # A build that pins no release still flies a practice run; there is no version to name then.
        with mock.patch.object(virage, "pin", side_effect=virage.VirageError("this build names no VIrage release")):
            result = core_support.run_fake(self.work, dry_run=True, zones="1", provider="virage", input_method="none")
        self.assertEqual(result["code"], 0, result["output"])
        record = result["record"]
        self.assertEqual(record["hook_pack"]["flight_file"]["version"], runone.PRACTICE_FLIGHT_FILE_VERSION)
        self.assertIs(record["hook_pack"]["flight_file"]["fake"], True)
        # No settings profile: the run goes on, says so without a word about presses, and carries the flag.
        self.assertEqual(record["save"], dict(NO_SAVE, slots_before=[]))
        self.assertEqual(record["vendor"], {})
        self.assertFalse(record["profile_container"]["in_place"])
        self.assertIn("no_profile_container", record["flags"])
        said = [line for line in result["output"].splitlines() if "data folder:" in line]
        self.assertEqual(len(said), 1, result["output"])
        self.assertIn("WARNING data folder: no save (a new game) and no settings profile container (", said[0])
        self.assertTrue(said[0].endswith("so this run is ranked only with runs that had none either"), said[0])
        self.assertNotIn("accept", said[0])
        # Without a container the data folder holds the title's folder with settings.ini and nothing else.
        title = os.path.join(result["run_dir"], "data", "7952987A")
        self.assertEqual(os.listdir(title), ["settings.ini"])
        # Another weather, a warm lap with screenshots, Streamline at every start and a label go with it.
        with mock.patch.object(runone.streamline, "always_variables", return_value={"LARP_STREAMLINE_LAZY": "0"}):
            more = core_support.run_fake(self.work, dry_run=True, zones="1,2", provider="virage", warm=True,
                                         screenshots=True, flight_weather="rain", streamline="always", label="wet")
        self.assertEqual(more["code"], 0, more["output"])
        route_block = more["record"]["route"]
        self.assertEqual((route_block["weather"], route_block["warm_lap"], route_block["zones"]),
                         ("rain", True, [1, 2]))
        self.assertEqual((more["record"]["label"], len(more["record"]["passes"])), ("wet", 4))
        self.assertEqual(more["record"]["env"]["LARP_STREAMLINE_LAZY"], "0")
        wet = runone.weather.applied(route.load_route(runners.ROUTE_NAME), "rain")
        self.assertEqual(route_block["fingerprint"], route.fingerprint(wet, [1, 2], True, start="new_game",
                                                                       flight_file=route.PRACTICE_FLIGHT_FILE))
        self.assertNotEqual(route_block["fingerprint"], record["route"]["fingerprint"])

    def test_a_staging_that_fails_is_told_in_the_providers_own_words(self):
        words = "VIrage's flight file is gone or was changed (constructed). Download it again. " + NOT_STARTED
        records = {}
        for provider in ("virage", "shvi"):
            with self.subTest(provider=provider):
                with mock.patch.object(providers, "stage", side_effect=providers.ProviderError(words)):
                    result = core_support.run_fake(self.work, zones="1", provider=provider)
                record = records[provider] = result["record"]
                self.assertEqual(result["code"], 1, result["output"])
                # One plain sentence: no class name before it and no traceback after it.
                self.assertEqual((record["status"], record["failure"]),
                                 ("failed", {"code": "prepare_failed", "detail": words}))
                self.assertIn("FAILED: prepare_failed: %s\n" % words, result["output"])
                self.assertIn("(prepare_failed: %s)" % words, result["output"])
                for word in ("ProviderError", "Traceback", "  File "):
                    self.assertNotIn(word, result["output"])
                self.assertIsNone(record["runner"]["process_id"])
                self.assertFalse(os.path.exists(os.path.join(result["run_dir"], "runner.log")))
                self.assertEqual(result["calls"], [("analyse", "failed"), ("checks", "failed"), ("report", "failed")])
                self.assert_clean()
        # The run that was to start a new game never reads as a flight from a save, although it ended before
        # anybody knew the file that would have flown: no fingerprint, and a save block that says "no save".
        new_game = records["virage"]
        self.assertEqual((new_game["provider"], new_game["save"], new_game["route"]["fingerprint"]),
                         ("virage", NO_SAVE, None))
        self.assertEqual(runners.start_of_run(new_game), "new_game")
        self.assertIsNone(report.route_fingerprint(new_game))
        # A flight from a save that ends there keeps the record it always had at that point.
        from_save = records["shvi"]
        self.assertEqual((from_save["provider"], from_save["save"]), ("shvi", {}))
        self.assertEqual(from_save["route"]["fingerprint"],
                         route.fingerprint(route.load_route(runners.ROUTE_NAME), [1], False))

    def test_a_new_game_never_goes_on_without_its_fingerprint(self):
        def no_fingerprint(*arguments, **more):
            raise route.RouteError("no fingerprint (constructed)")

        with mock.patch.object(route, "fingerprint", no_fingerprint):
            result = core_support.run_fake(self.work, zones="1", provider="virage")
            # A flight from a save goes on without one, as it always did.
            old = core_support.run_fake(self.work, dry_run=True, zones="1")
        record = result["record"]
        self.assertEqual(result["code"], 1, result["output"])
        self.assertEqual((record["status"], record["failure"]["code"]), ("failed", "prepare_failed"))
        self.assertEqual(record["failure"]["detail"],
                         "rbench could not work out which flight this run flies (no fingerprint (constructed)), so "
                         "the run could not be kept apart from other flights. " + NOT_STARTED)
        for word in ("RouteError", "Traceback"):
            self.assertNotIn(word, result["output"])
        self.assertIsNone(record["runner"]["process_id"])
        self.assertFalse(os.path.exists(os.path.join(result["run_dir"], "runner.log")))
        self.assertIsNone(record["route"]["fingerprint"])
        self.assertEqual(runners.start_of_run(record), "new_game")
        self.assertIsNone(report.route_fingerprint(record, result["run_dir"]))
        self.assertEqual((old["code"], old["record"]["route"]["fingerprint"]), (0, None))
        self.assert_clean()

    @unittest.skipUnless(os.name == "nt", "starts the practice runner, which needs Windows")
    def test_what_runone_does_around_the_start_of_a_new_game(self):
        # How such a start is watched is the supervisor's subject. Here a stand-in supervisor ends at once, so
        # that runone's own part is seen with a runner that was really started: the look for saves just before
        # the start, what the supervisor is handed, and the record of a run that got that far.
        handed = []

        class EndsAtOnce(runone.supervise.Supervisor):
            def __init__(self, *arguments, flight_file=None, **more):
                handed.append({"provider": arguments[3], "hook_log": arguments[4], "flight_file": flight_file,
                               "longest_s": round(arguments[6].startup_longest_s * arguments[6].speed)})
                super().__init__(*arguments, **more)

            def run(self):
                self.outcome.code, self.outcome.detail = "ended_by_the_test", "the stand-in supervisor ended at once"
                self.outcome.in_front_instead = ["the desktop"] if len(handed) == 1 else []
                return self.outcome

        def flown(**more):
            with mock.patch.object(runone.supervise, "Supervisor", EndsAtOnce), \
                    mock.patch.object(virage, "pin", return_value=FLIGHT_PIN):
                result = core_support.run_fake(self.work, zones="1", **more)
            record = result["record"]
            self.assertEqual((result["code"], record["status"]), (1, "failed"), result["output"])
            self.assertEqual(record["failure"], {"code": "ended_by_the_test",
                                                 "detail": "the stand-in supervisor ended at once"})
            self.assertIsInstance(record["runner"]["process_id"], int)
            self.assertTrue(os.path.isfile(os.path.join(result["run_dir"], "runner.log")))
            self.assert_clean()
            return result, record

        result, record = flown(provider="virage")
        flight = {"version": "9.9.9", "sha256": None, "pinned_sha256": None, "bytes": None, "commit": None,
                  "fake": True}
        # The supervisor gets the run's provider, the proxy's log as the log to watch, and the record's block of
        # the file that flies (its version says which start-up texts to look for). A new game may take 30 minutes to
        # reach the world, a flight from a save an hour.
        self.assertEqual(handed, [{"provider": "virage", "hook_log": os.path.join(result["run_dir"], "proxy.log"),
                                   "flight_file": flight, "longest_s": 1800}])
        self.assertEqual(record["hook_pack"]["flight_file"], flight)
        self.assertEqual(record["in_front_instead"], ["the desktop"], "what the supervisor saw in the game's place")
        # Looked at just before the start: no save was in the data folder.
        self.assertEqual(record["save"], dict(NO_SAVE, slots_before=[]))
        self.assertNotIn("save_sha256", record["vendor"])
        # Nothing was pressed and nothing could be: no counts, not the number 0.
        self.assertEqual(record["input_presses"], {"accepts": None, "nudges": None})
        self.assertEqual(record["route"]["fingerprint"],
                         route.fingerprint(route.load_route(runners.ROUTE_NAME), [1], False, start="new_game",
                                           flight_file=route.PRACTICE_FLIGHT_FILE))
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["fake-alder-shvi"])
        self.assertEqual(hosts.read_record(record["runner"]["host_dir"])["starts"], 1)

        # A flight from a save around the same stand-in: nothing of the above is its business.
        result, record = flown()
        self.assertNotIn("in_front_instead", record)
        self.assertEqual(handed[1], {"provider": "shvi", "flight_file": None, "longest_s": 3600,
                                     "hook_log": os.path.join(result["run_dir"], "shvi", "shvi.log")})
        self.assertEqual(record["save"], {"kind": "own", "start": "save", "sha256": None, "snapshot": None})
        self.assertEqual(record["input_presses"], {"accepts": 0, "nudges": 0})
        self.assertEqual(hosts.read_record(record["runner"]["host_dir"])["starts"], 2)

    @unittest.skipUnless(os.name == "nt", "starts the practice runner, which needs Windows")
    def test_a_practice_run_of_a_new_game_is_recorded_as_its_readers_expect(self):
        # The recorder and the readers of one run, with nothing stood in for the analysis, the checks or the
        # report: the practice runner plays the proxy and the flight file, the supervisor watches the start, and
        # what the run leaves must be a new game to everything that reads it.
        result = core_support.run_fake(self.work, zones="1,5", provider="virage", stubs=False)
        record, run_dir, output = result["record"], result["run_dir"], result["output"]
        self.assertEqual((result["code"], record["status"], record["failure"]), (0, "complete", None), output)
        self.assertEqual((record["provider"], record["input"], record["finished_passes"]), ("virage", "none", [1, 2]))
        self.assertIn("the flight file changed the game\n", output)
        # No save: none copied, none found in the data folder just before the start, no hash of one anywhere.
        self.assertEqual(record["save"], dict(NO_SAVE, slots_before=[]))
        self.assertIsNone(record["save"]["sha256"])
        self.assertNotIn("save_sha256", record["vendor"])
        self.assertEqual(runners.start_of_run(record), "new_game")
        # The file that flew. Practice mode has none and says so; the version is the pinned one, so that the
        # watch and the checks know which start-up texts to look for.
        version = virage.pin()["version"]
        flight = record["hook_pack"]["flight_file"]
        self.assertEqual(record["hook_pack"], {
            "version": None, "provider": "virage", "hook_sha256": None, "plugin_sha256": None,
            "flight_file": {"version": version, "sha256": None, "pinned_sha256": None, "bytes": None,
                            "commit": None, "fake": True}})
        self.assertIs(flight["fake"], True)
        # Nothing was pressed and nothing could be: no counts (not the number 0), no key file, no input script.
        self.assertEqual(record["input_presses"], {"accepts": None, "nudges": None})
        for name in ("keys.txt", "input-script.txt", "shvi"):
            self.assertFalse(os.path.exists(os.path.join(run_dir, name)), name)
        # The fingerprint of a new game flown by "no file": never the one of a flight from a save.
        flown = route.load_route(runners.ROUTE_NAME)
        fingerprint = route.fingerprint(flown, [1, 5], False, start="new_game",
                                        flight_file=route.PRACTICE_FLIGHT_FILE)
        self.assertEqual(record["route"]["fingerprint"], fingerprint)
        self.assertNotEqual(fingerprint, route.fingerprint(flown, [1, 5], False))
        self.assertEqual(report.route_fingerprint(record, run_dir), fingerprint)
        # Its ranking values, from the folder as Compare reads it.
        loaded = report.load_run(run_dir)
        key = report.comparability_key(loaded["run"], loaded["results"], loaded["checks"], run_dir)
        self.assertEqual((key["save"], key["hook"]), ("none (new game)", "virage %s (practice)" % version))
        # Its checks: nothing failed, and no group of checks broke. A failure prints those checks whole (expected,
        # observed, evidence): the id alone of a check that fails once in many flights does not say why.
        checks = loaded["checks"]["checks"]
        failed = [item for item in checks if item["status"] == "fail" or item["id"].endswith(".error")]
        self.assertEqual([item["id"] for item in failed], [], "%s\n%s" % (failed, output))
        self.assertIn(loaded["checks"]["verdict"], ("valid", "valid_with_warnings"))
        found = cs.statuses(checks, "run")
        # hook.boot passes: the practice runner wrote into proxy.log what the proxy says about the file named in
        # RBENCH_HOOK_DLL, left the file's mark, and printed the pieces of the pinned version's table in order.
        # hook.no_capture passes: no forbidden variable in the environment, no such line, no such file.
        # save.none passes: no save slot before the start (slots_before) and none in the data folder after.
        # save.kind passes with "no save"; hook.pack warns, as for every practice run: no file was staged.
        self.assertEqual({name: found.get(name) for name in ("hook.boot", "hook.no_capture", "save.none",
                                                              "save.kind", "hook.pack")},
                         {"hook.boot": "pass", "hook.no_capture": "pass", "save.none": "pass", "save.kind": "pass",
                          "hook.pack": "warn"}, cs.by_id(checks, "run").get("hook.boot"))
        # camera.track passes in both zones. Zone 1 is a straight zone: the practice runner flew it from the height
        # a new game gives the character, and the check judged it against that start's line (flown from the
        # save's height it would lie 0.08 m off, beyond the 0.05 m limit). Zone 5 follows way-points, which no
        # start changes.
        for scope in ("pass:1", "pass:2"):
            track = cs.by_id(checks, scope)["camera.track"]
            self.assertEqual(track["status"], "pass", track)
        track = cs.by_id(checks, "pass:1")["camera.track"]
        self.assertIn("new game", track["expected"], track)
        self.assert_clean()

        # A practice run from a save of the same zones, on the same PC: the two are never ranked together.
        old = core_support.run_fake(self.work, zones="1,5", stubs=False)
        self.assertEqual((old["code"], old["record"]["status"]), (0, "complete"), old["output"])
        self.assertEqual((old["record"]["provider"], old["record"]["input"]), ("shvi", "keys"))
        before = report.load_run(old["run_dir"])
        old_key = report.comparability_key(before["run"], before["results"], before["checks"], old["run_dir"])
        self.assertEqual(sorted(report._blocking_differences(old_key, key)), ["hook", "route", "save"])
        self.assertEqual(sorted(report._blocking_differences(key, old_key)), ["hook", "route", "save"])
        self.assertEqual(old["record"]["route"]["fingerprint"], route.fingerprint(flown, [1, 5], False))
        # The flight from a save pressed its buttons and got none of the new game's checks.
        self.assertGreaterEqual(old["record"]["input_presses"]["accepts"], 1)
        self.assertEqual([name for name in cs.statuses(before["checks"]["checks"], "run")
                          if name in ("hook.boot", "hook.no_capture", "save.none")], [])
        # Zone 1 again, now from the save's height against the save's line. The whole check is printed with a
        # failure: on the CI machine this line once said 'fail' != 'pass' and nothing else, in one flight of many.
        track = cs.by_id(before["checks"]["checks"], "pass:1")["camera.track"]
        self.assertEqual(track["status"], "pass", track)
        # Both flew from the one host folder of the default provider.
        self.assertEqual(old["record"]["runner"]["host_dir"], record["runner"]["host_dir"])
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["fake-alder-shvi"])
        self.assertEqual(hosts.read_record(record["runner"]["host_dir"])["starts"], 2)
        self.assert_clean()

    @unittest.skipUnless(os.name == "nt", "starts the practice runner, which needs Windows")
    def test_the_run_that_learns_what_a_runner_ignores_counts_like_the_next_one(self):
        # A first real use: a new runner said "unknown key `display_mode`, ignored". Its first run was invalid for
        # that and the second, whose settings.ini left the key out, was not. Both flew under the same settings.
        runs = [core_support.run_fake(self.work, zones="1", fail="unknown_key", stubs=False) for _ in range(2)]
        asked, warned = [], []
        for result in runs:
            self.assertEqual((result["code"], result["record"]["status"]), (0, "complete"), result["output"])
            with open(os.path.join(result["run_dir"], "data", runners.TITLE_ID, "settings.ini"),
                      encoding="utf-8") as handle:
                asked.append("display_mode" in handle.read())
            with open(os.path.join(result["run_dir"], "runner.log"), encoding="utf-8") as handle:
                warned.append("unknown key `display_mode`, ignored" in handle.read())
        self.assertEqual((asked, warned), ([True, False], [True, False]))
        first, second = [report.load_run(result["run_dir"]) for result in runs]
        for loaded in (first, second):
            block = loaded["run"]["settings_generic"]
            self.assertEqual((block["dropped"], block["refused"], block["variables"]),
                             (["display_mode"], ["display_mode"], {}))
            self.assertIn("generic_settings_dropped", loaded["run"]["flags"])
            checks = loaded["checks"]["checks"]
            self.assertEqual([item for item in checks if item["status"] == "fail"], [])
            self.assertIn(loaded["checks"]["verdict"], ("valid", "valid_with_warnings"))
        self.assertEqual(cs.statuses(first["checks"]["checks"], "run"), cs.statuses(second["checks"]["checks"], "run"))
        # The first run's proof keeps the runner's own line.
        found = cs.by_id(first["checks"]["checks"], "run")["conditions.no_refused_setting"]
        self.assertEqual(found["observed"], "it only ignored what it does not know: display_mode")
        self.assertIn("unknown key `display_mode`, ignored", found["evidence"])
        keys = [report.comparability_key(loaded["run"], loaded["results"], loaded["checks"], result["run_dir"])
                for loaded, result in zip((first, second), runs)]
        self.assertEqual(keys[0], keys[1])
        both = report.compare_data([result["run_dir"] for result in runs])
        self.assertEqual(([build["n_valid"] for build in both["builds"]], both["excluded"]), ([2], []))
        self.assertIn("does not know 1 preset key(s) and ignored them: display_mode.", runs[0]["output"])
        self.assert_clean()

    def failed_new_game(self, fail, speed, code, detail):
        """A practice run of a new game whose start fails in the way `fail` names: it must end failed with that
        code, say why in one plain text in the record, and say the same in the report it writes (without the name
        an error has in the flight's events)."""
        result = core_support.run_fake(self.work, zones="1", provider="virage", fail=fail, speed=speed, stubs=False)
        record, output = result["record"], result["output"]
        self.assertEqual((result["code"], record["status"]), (1, "failed"), output)
        self.assertEqual(record["failure"], {"code": code, "detail": detail}, output)
        for word in ("Traceback", "Error:", "  File ", "hook_"):
            self.assertNotIn(word, detail)
        self.assertIn("FAILED: %s: %s\n" % (code, detail), output)
        with open(os.path.join(result["run_dir"], "report.md"), "r", encoding="utf-8") as handle:
            self.assertIn("- **The run failed: %s.** %s\n" % (
                report.FAILURE_WORDS[code], detail.partition(": ")[2] if code == "scenario_error" else detail),
                handle.read())
        self.assertEqual((record["provider"], record["finished_passes"]), ("virage", []))
        self.assertEqual(record["input_presses"], {"accepts": None, "nudges": None})
        # The runner was started, and closed by its window when the run was given up.
        self.assertIsInstance(record["runner"]["process_id"], int)
        self.assertEqual(record["runner"]["exit_code"], 0)
        self.assertEqual(record["save"], dict(NO_SAVE, slots_before=[]))
        self.assert_clean()
        return result

    @unittest.skipUnless(os.name == "nt", "starts the practice runner, which needs Windows")
    def test_a_new_game_whose_flight_file_refuses_the_game_fails_with_the_files_reason(self):
        rules = virage.start_rules(virage.pin()["version"])
        piece, code, sentence = rules["refusals"][0]
        result = self.failed_new_game("refused_game", 40, "flight_file_refused", sentence)
        self.assertEqual(code, "flight_file_refused")
        # The file's own line is in the harness log; the record holds the sentence for it.
        self.assertIn("flight file: %s %s" % (rules["marker"], piece), result["output"])
        self.assertEqual(result["record"]["timeline_qpc"]["hook_ready"], 0)
        # The check of the start says the same, from the run's own files.
        with open(os.path.join(result["run_dir"], "checks.json"), "r", encoding="utf-8") as handle:
            boot = cs.by_id(json.load(handle)["checks"], "run")["hook.boot"]
        self.assertEqual((boot["status"], boot["observed"]), ("fail", sentence))

    @unittest.skipUnless(os.name == "nt", "starts the practice runner, which needs Windows")
    def test_a_new_game_whose_flight_file_is_loaded_and_says_nothing_fails_after_two_minutes(self):
        result = self.failed_new_game(
            "not_changed", 60, "game_not_changed",
            "The flight file was loaded and the runner had the game in memory, but 120 s later the file had not "
            "reported that the game was changed. Likely causes: this runner loads its controller library too late "
            "for the file, or the game is another version than the file knows. Leave --provider out to fly this "
            "runner from the benchmark save.")
        self.assertIn("VIrage's flight file is in the runner and has started by itself", result["output"])
        self.assertEqual(result["record"]["timeline_qpc"]["hook_ready"], 0)
        self.assertNotIn("the flight file changed the game", result["output"])

    @unittest.skipUnless(os.name == "nt", "starts the practice runner, which needs Windows")
    def test_a_new_game_that_never_reaches_the_world_fails_with_the_flight_files_error(self):
        rules = virage.start_rules(virage.pin()["version"])
        result = self.failed_new_game(
            "start_error", 40, "scenario_error",
            "player_or_scene_unavailable before the game reached the world: "
            + rules["errors"]["player_or_scene_unavailable"])
        self.assertIn("the flight file changed the game\n", result["output"])
        self.assertGreater(result["record"]["timeline_qpc"]["hook_ready"], 0)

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
                # A fake run looks for a stop many times a second: the stand-in must be up first (its first lines
                # written, its window made), so that it is closed in order (exit code 0) and not ended while it
                # starts. Waited for, not slept for: how long a new process takes for that is the PC's business.
                def up():
                    pid = (lock.read_lock(lock.lock_path(work)) or {}).get("runner_pid")
                    log = os.path.join(core_support.latest_run_dir(work) or work, "runner.log")
                    return (bool(pid) and os.path.isfile(log) and os.path.getsize(log) > 0
                            and bool(runone.winutil.find_main_window(pid)))
                core_support.wait_for(up, 30)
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

    def test_library_runners_use_the_one_profile_and_their_prefix(self):
        # Acceptance (WP-A): "my-alder" (prefix LARP) and "juniper" (prefix JUNIPER from the build's detection)
        # run with the profile larp-generic and their own prefix and write rbench-run-2 with the 7.3.3b blocks.
        library = core_support.stub_library_module()
        for runner, profile, prefix, build in (("my-alder", "larp-generic", "LARP", "exe-0123456789ab"),
                                               ("juniper", "larp-generic", "JUNIPER", "rel-v1.0.0-01234567")):
            with self.subTest(runner=runner):
                result = core_support.run_fake(self.work, runner=runner, zones="1", library=library, capture=True,
                                               job={"id": "J20261216T000000Z", "index": 1, "of": 1, "repeat": 1})
                self.assertEqual(result["code"], 0, result["output"][-3000:])
                record = result["record"]
                self.assertEqual(record["schema"], "rbench-run-2")
                self.assertIn("-%s-a" % runner, os.path.basename(result["run_dir"]))
                block = record["runner"]
                self.assertEqual((block["name"], block["profile"], block["prefix"], block["generic"]),
                                 (runner, profile, prefix, True))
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
                self.assertNotIn("generic_profile", record["flags"])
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


class WhatARunnerRefusedBefore(unittest.TestCase):
    """Live: a runner refused a settings key in every run, and rbench wrote it again each time."""

    def setUp(self):
        from types import SimpleNamespace
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.definition = SimpleNamespace(name="some", build_key="rel-1")

    def add_run(self, name, log, build="rel-1", refused=None):
        folder = os.path.join(paths.runs_dir(self.cfg), name)
        os.makedirs(folder)
        record = {"runner": {"name": "some"}, "build": {"key": build}, "settings_generic": {"refused": refused or []}}
        with open(os.path.join(folder, "run.json"), "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        if log is not None:
            with open(os.path.join(folder, "runner.log"), "w", encoding="utf-8") as handle:
                handle.write(log)

    def test_the_newest_run_of_the_build_that_got_that_far_tells(self):
        refusal = "WARN larp: settings: settings.ini line 4: unknown key `display_mode`, ignored\n"
        self.assertEqual(runone._refused_settings(self.cfg, self.definition), set())
        self.add_run("20260101T000000Z-some-a", refusal)
        self.assertEqual(runone._refused_settings(self.cfg, self.definition), {"display_mode"})
        self.add_run("20260102T000000Z-some-a", "it ended before it read settings\n")
        self.add_run("20260103T000000Z-some-a", None)
        self.add_run("20260104T000000Z-some-a", "settings  D:\\x\\settings.ini: every option\n", build="rel-2")
        self.assertEqual(runone._refused_settings(self.cfg, self.definition), {"display_mode"})
        # A run without the key has nothing to refuse: what was left out of it stays left out.
        self.add_run("20260105T000000Z-some-a", "settings  D:\\x\\settings.ini: every option\n",
                     refused=["display_mode"])
        self.assertEqual(runone._refused_settings(self.cfg, self.definition), {"display_mode"})

    def flown(self, log, dropped=(), exe=b"", preset="a"):
        """_note_ignored_settings after a flight that left this log: (the run's settings_generic, its flags, the
        lines said). exe: the bytes of the runner's program."""
        from types import SimpleNamespace
        from rbench import presets
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        program = os.path.join(folder, "some.exe")
        with open(program, "wb") as handle:
            handle.write(exe)
        if log is not None:
            with open(os.path.join(folder, "runner.log"), "w", encoding="utf-8") as handle:
                handle.write(log)
        said = []
        block = {"checked_against_exe": True, "dropped": list(dropped), "refused": [], "variables": {}}
        run = SimpleNamespace(record={"settings_generic": block}, run_dir=folder, host={"exe": program}, flags=[],
                              log=said.append)
        definition = SimpleNamespace(name="some", display_name="Some", prefix="LARP")
        runone._note_ignored_settings(run, definition, presets.load_preset(preset))
        return block, run.flags, said

    def test_a_flight_whose_runner_ignored_a_key_is_recorded_like_the_next_one(self):
        line = "WARN larp: settings: C:\\x\\settings.ini line 4: unknown key `%s`, ignored\n"
        block, flags, said = self.flown(line % "display_mode" + line % "reflex", dropped=["upscaler_sharpening"])
        self.assertEqual((block["dropped"], block["refused"], block["variables"], flags),
                         (["display_mode", "reflex", "upscaler_sharpening"], ["display_mode", "reflex"], {},
                          ["generic_settings_dropped"]))
        self.assertEqual(len(said), 1)
        self.assertIn("ignored them: display_mode, reflex.", said[0])
        # A setting that the runner takes as a variable: the next run gives it one, this run went without.
        block, flags, said = self.flown(line % "display_mode" + line % "reflex", exe=b"..LARP_REFLEX..")
        self.assertEqual((block["dropped"], block["refused"], flags),
                         (["display_mode"], ["display_mode"], ["generic_settings_dropped"]))
        for log in (line % "reflex", line % "frame_cap", "WARN larp: settings: C:\\x\\settings.ini line 4: "
                    "`reflex` does not take `off`, ignored\n", "", None):
            with self.subTest(log=log):
                block, flags, said = self.flown(log, exe=b"..LARP_REFLEX..")
                self.assertEqual((block["dropped"], block["refused"], flags, said), ([], [], [], []))


if __name__ == "__main__":
    unittest.main()
