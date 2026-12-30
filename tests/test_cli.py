# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import contextlib
import io
import json
import re
import subprocess
import unittest
import unittest.mock

import core_support
from rbench import cli, display, lock, runners, runone, winutil

BENCH = os.path.join(core_support.REPO, "bench.py")


class CommandLineTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg_path = os.path.join(self.work, "config.json")
        with open(self.cfg_path, "w", encoding="utf-8") as handle:
            json.dump({"work_dir": self.work, "fake": True, "game_exe": "", "runners": {}}, handle)
        self.cfg = core_support.fake_config(self.work)

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_parser(self):
        arguments = cli.build_parser().parse_args(["run", "birch", "--zones", "1,2", "--warm", "--input", "script",
                                                   "--label", "x", "--dry-run"])
        self.assertEqual((arguments.runner, arguments.zones, arguments.warm, arguments.input_method,
                          arguments.provider, arguments.preset, arguments.dry_run),
                         ("birch", "1,2", True, "script", None, "a", True))

    def test_run_takes_every_provider_and_input_of_the_table(self):
        parser = cli.build_parser()
        # Nothing named stays nothing: the run itself takes the default provider and that provider's input.
        arguments = parser.parse_args(["run", "birch"])
        self.assertEqual((arguments.provider, arguments.input_method), (None, None))
        # The start that only this command offers: its provider, alone or with the input that presses nothing.
        arguments = parser.parse_args(["run", "birch", "--provider", "virage"])
        self.assertEqual((arguments.provider, arguments.input_method), ("virage", None))
        arguments = parser.parse_args(["run", "birch", "--provider", "virage", "--input", "none", "--zones", "1"])
        self.assertEqual((arguments.provider, arguments.input_method, arguments.zones), ("virage", "none", "1"))
        for provider in runners.PROVIDERS:
            for method in runners.INPUT_METHODS:
                # The parser takes every name; whether the two go together is the run's own question.
                arguments = parser.parse_args(["run", "birch", "--provider", provider, "--input", method])
                self.assertEqual((arguments.provider, arguments.input_method), (provider, method))
        self.assertEqual((runners.PROVIDERS, runners.INPUT_METHODS),
                         (("shvi", "vise", "virage"), ("keys", "script", "none")))
        for wrong in (["--provider", "luau"], ["--input", "mouse"], ["--provider", "none"], ["--input", "virage"]):
            with self.subTest(wrong=wrong):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                    parser.parse_args(["run", "birch"] + wrong)
                self.assertEqual(caught.exception.code, runone.EXIT_USAGE)

    def test_a_provider_and_an_input_that_do_not_go_together_are_wrong_arguments(self):
        # Said before anything is made: no run folder, no host folder, no lock.
        for provider, method, words in (
                ("virage", "keys", "provider virage starts a new game and presses no button"),
                ("virage", "script", "provider virage starts a new game and presses no button"),
                ("shvi", "none", "input method none needs provider virage"),
                ("vise", "none", "input method none needs provider virage"),
                ("vise", "keys", "input method keys needs provider shvi")):
            with self.subTest(provider=provider, input=method):
                code, text = self.main("--config", self.cfg_path, "run", "alder", "--zones", "1",
                                       "--provider", provider, "--input", method)
                self.assertEqual(code, runone.EXIT_USAGE, text)
                self.assertIn("wrong arguments: " + words, text)
                self.assertNotIn("Traceback", text)
        for name in ("runs", "hosts"):
            self.assertFalse(os.path.exists(os.path.join(self.work, name)), name)
        self.assertFalse(core_support.lock_exists(self.work))

    def test_the_help_of_run_explains_every_provider_and_says_what_to_download_first(self):
        from rbench import providers, virage

        def squeezed(words):
            # The help's line breaks are argparse's own and follow the console's width: compare without them.
            return "".join(re.sub(r"\x1b\[[0-9;]*m", "", words).split())

        with unittest.mock.patch.dict(os.environ, {"COLUMNS": "200", "NO_COLOR": "1"}):
            code, text = self.main("run", "--help")
            top_code, top = self.main("--help")
        self.assertEqual((code, top_code), (0, 0), text + top)
        said = squeezed(text)
        # Every provider is named with the input it takes when none is given: the help follows the table.
        for name, row in runners.PROVIDER_TRAITS.items():
            self.assertIn(squeezed("%s for %s" % (row.inputs[0], name)), said, name)
        self.assertIn(squeezed("%s (the default)" % runners.DEFAULT_PROVIDER), said)
        self.assertIn(squeezed("benchmark save"), said)
        # The start without a save: what it is, and the command that fetches its file. It is the command the
        # refusal of a run names when the file was never downloaded.
        fetch = "rbench-cli virage install"
        self.assertIn(squeezed("virage starts a new game without a save"), said)
        self.assertIn(squeezed(fetch), said)
        self.assertIn(fetch, providers.FLIGHT_FILE_MISSING)
        # The file has a use now, and every place that said otherwise says which.
        for words in (text, top, cli.__doc__, virage.__doc__):
            self.assertNotIn(squeezed("uses it yet"), squeezed(words))
        for words in (top, cli.__doc__, virage.__doc__):
            self.assertIn(squeezed("--provider virage"), squeezed(words))

    def test_run_with_the_provider_that_starts_a_new_game_presses_nothing_unless_told_otherwise(self):
        def dry_run(*more):
            # The run folder this call made, found by what is new: two dry runs with different presets can fall
            # into one second, and then the newest folder by name is not the newest run.
            runs = os.path.join(self.work, "runs")
            before = set(os.listdir(runs)) if os.path.isdir(runs) else set()
            with core_support.stub_modules():
                code, text = self.main("--config", self.cfg_path, "run", "alder", "--zones", "1", "--dry-run", *more)
            self.assertEqual(code, 0, text)
            (made,) = set(os.listdir(runs)) - before
            return text, runone.read_run(os.path.join(runs, made))

        # --provider virage alone: the run takes the input that presses nothing. A practice dry run prints what
        # the game would be given: no key file and no input script.
        for more in (("--provider", "virage"), ("--provider", "virage", "--input", "none")):
            with self.subTest(more=more):
                text, record = dry_run(*more)
                self.assertIn(", provider virage, input none", text)
                self.assertEqual((record["provider"], record["input"]), ("virage", "none"))
                self.assertEqual((record["save"]["start"], record["save"]["kind"]), ("new_game", "none"))
                for line in ("  RBENCH_HOOK_ENTRY=-", "  VIRAGE_FLIGHT=1", "  BENCHMARK_BOOT_FALLBACK=1",
                             "  BENCHMARK_SCENARIO_STARTUP_TIMEOUT=1800"):
                    self.assertIn(line + "\n", text)
                self.assertEqual([name for name in record["env"]
                                  if name == "RBENCH_KEYS_FILE" or name.endswith("_INPUT_SCRIPT")], [])
        # The other options of `run` go with it.
        text, record = dry_run("--provider", "virage", "--warm", "--screenshots", "--weather", "rain",
                               "--streamline", "always", "--label", "wet", "--preset", "b")
        self.assertIn(", weather rain, warm lap with screenshots, provider virage, input none", text)
        self.assertEqual((record["label"], record["preset"]["name"], record["route"]["weather"],
                          record["route"]["warm_lap"]), ("wet", "b", "rain", True))
        # Without --provider the run is the one it always was: from the save, with the key presses.
        text, record = dry_run()
        self.assertIn(", provider shvi, input keys", text)
        self.assertEqual((record["provider"], record["input"], record["save"]["start"]), ("shvi", "keys", "save"))
        self.assertIn("  BENCHMARK_SCENARIO_STARTUP_TIMEOUT=300\n", text)
        self.assertIn("RBENCH_KEYS_FILE", record["env"])
        self.assertEqual([name for name in record["env"] if name.startswith("VIRAGE_")], [])
        # Both starts fly from the same host folder.
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["fake-alder-shvi"])
        self.assertFalse(core_support.lock_exists(self.work))

    def test_wrong_arguments_and_configuration(self):
        self.assertEqual(self.main("--config", self.cfg_path, "run", "larp")[0], runone.EXIT_USAGE)
        self.assertEqual(self.main("--config", self.cfg_path)[0], runone.EXIT_USAGE)
        code, text = self.main("--config", os.path.join(self.work, "missing.json"), "list")
        self.assertEqual(code, runone.EXIT_USAGE)
        self.assertIn("configuration error", text)

    def test_a_letter_that_the_output_cannot_hold_ends_no_command(self):
        # Written to a file or a pipe, the output has Windows' own code page, and a user's folder any letter.
        work = os.path.join(self.work, "\u0141ukasz")
        out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with unittest.mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": work, "RBENCH_CONFIG": ""}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["list"]), 0)
        out.flush()
        self.assertIn("no runs in", out.buffer.getvalue().decode("cp1252"))

    def test_doctor_changes_nothing(self):
        before = sorted(os.listdir(self.work))
        code, text = self.main("--config", self.cfg_path, "doctor")
        self.assertEqual(code, 0, text)
        self.assertIn("result: ready for a run", text)
        self.assertIn("[skip] profile:", text)
        self.assertEqual(sorted(os.listdir(self.work)), before)

    def test_doctor_names_the_display(self):
        # "fake": true: a stand-in, never this PC's lid; a fake configuration only reports a dark screen.
        code, text = self.main("--config", self.cfg_path, "doctor")
        self.assertIn("[ok  ] display: stand-in (\"fake\": true, RBENCH_FAKE_DISPLAY=open): lid open, display on: "
                      "internal panel 1920x1080@60 Hz", text)
        with unittest.mock.patch.dict(os.environ, {"RBENCH_FAKE_DISPLAY": "lid_closed"}):
            code, text = self.main("--config", self.cfg_path, "doctor")
        self.assertEqual(code, 0, text)
        self.assertIn("[WARN] display: stand-in", text)
        self.assertIn("(a fake run goes on)", text)
        with unittest.mock.patch.dict(os.environ, {"RBENCH_FAKE_DISPLAY": "lid_closed_external"}):
            self.assertIn("[WARN] display: stand-in", self.main("--config", self.cfg_path, "doctor")[1])
        with unittest.mock.patch.dict(os.environ, {"RBENCH_FAKE_DISPLAY": "unknown"}):
            self.assertIn("[note] display: stand-in", self.main("--config", self.cfg_path, "doctor")[1])
        # A real configuration: the doctor fails on a closed lid and says what to do.
        cfg = dict(self.cfg, fake=False)
        out = io.StringIO()
        with core_support.stub_modules(), unittest.mock.patch.object(
                winutil, "display_state", return_value=display.fake_state("lid_closed")):
            self.assertEqual(cli.cmd_doctor(cfg, out), runone.EXIT_REFUSED)
        self.assertIn("[FAIL] display: the lid is closed and no other screen is active", out.getvalue())
        self.assertIn("open the lid (or connect a screen)", out.getvalue())
        self.assertIn("result: a run would be refused", out.getvalue())

    def test_doctor_asks_vendor_whether_vise_is_verified(self):
        # VISE is installed only on request (WP-B); the doctor reports vendor.vise_status, which checks every file.
        from rbench import vendor
        cfg = dict(self.cfg, fake=False)
        machine = {"gpu": "constructed card", "driver": "1.0", "display": "1920x1080@60", "on_battery": False,
                   "power_plan": "Balanced", "quiet": True, "cpu_load_percent": 0, "gpu_utilization_percent": 0}
        folder = os.path.join(self.work, "vendor", "vise", "0.6.2")
        cases = (({"verified": False, "dir": folder, "problems": ["VISE 0.6.2 is not installed (%s)" % folder]},
                  "[WARN] vise: the fallback provider's runtime is not ready: VISE 0.6.2 is not installed (%s)"
                  % folder),
                 ({"verified": True, "dir": folder, "problems": []},
                  "[ok  ] vise: the fallback provider's runtime is verified in %s" % folder),
                 (RuntimeError("broken"),
                  "[WARN] vise: the fallback provider's runtime is not ready: its status cannot be read: "
                  "RuntimeError: broken"))
        for status, line in cases:
            out = io.StringIO()
            with unittest.mock.patch.object(runone, "preflight", return_value=[]), \
                    unittest.mock.patch.object(winutil, "machine_state", return_value=machine), \
                    unittest.mock.patch.object(vendor, "vise_status", side_effect=[status]):
                self.assertEqual(cli.cmd_doctor(cfg, out), 0)
            self.assertIn(line, out.getvalue())

    def test_doctor_tells_the_state_of_virages_flight_file_and_never_fails_on_it(self):
        # The file is downloaded only on request and only a run with --provider virage flies with it: missing is a
        # note that says so, changed is a warning. The doctor's result is about a run from the benchmark save.
        from rbench import vendor, virage
        cfg = dict(self.cfg, fake=False)
        machine = {"gpu": "constructed card", "driver": "1.0", "display": "1920x1080@60", "on_battery": False,
                   "power_plan": "Balanced", "quiet": True, "cpu_load_percent": 0, "gpu_utilization_percent": 0}
        folder = os.path.join(self.work, "vendor", "virage", "9.9.9")
        missing = "VIrage 9.9.9 is not downloaded (%s)" % folder
        changed = "VIrage's tools/virage.dll was changed: it is not the file this rbench pins"
        only_then = "; only a run with --provider virage needs it"
        cases = (({"installed": False, "verified": False, "version": "9.9.9", "dir": folder, "problems": [missing]},
                  "[note] virage: %s%s" % (missing, only_then)),
                 ({"installed": False, "verified": False, "version": None, "dir": None,
                   "problems": ["this build of rbench names no VIrage release"]},
                  "[note] virage: this build of rbench names no VIrage release" + only_then),
                 ({"installed": True, "verified": True, "version": "9.9.9", "dir": folder, "problems": []},
                  "[ok  ] virage: VIrage's flight file 9.9.9 is verified in %s" % folder),
                 ({"installed": True, "verified": False, "version": "9.9.9", "dir": folder, "problems": [changed]},
                  "[WARN] virage: VIrage's flight file is not ready: %s" % changed),
                 (RuntimeError("broken"),
                  "[WARN] virage: VIrage's flight file is not ready: its status cannot be read: RuntimeError: broken"))
        for status, line in cases:
            out = io.StringIO()
            with unittest.mock.patch.object(runone, "preflight", return_value=[]), \
                    unittest.mock.patch.object(winutil, "machine_state", return_value=machine), \
                    unittest.mock.patch.object(vendor, "vise_status", return_value={"verified": True, "dir": "x"}), \
                    unittest.mock.patch.object(virage, "status", side_effect=[status]):
                self.assertEqual(cli.cmd_doctor(cfg, out), 0)
            self.assertIn(line + "\n", out.getvalue())
            self.assertIn("result: ready for a run", out.getvalue())
        # The real status only reads: the doctor still changes nothing.
        out = io.StringIO()
        with unittest.mock.patch.object(runone, "preflight", return_value=[]), \
                unittest.mock.patch.object(winutil, "machine_state", return_value=machine):
            self.assertEqual(cli.cmd_doctor(cfg, out), 0)
        self.assertIn("] virage: ", out.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.work, "vendor")))

    def test_virage_status_install_and_check(self):
        from rbench import virage
        cfg = dict(self.cfg, fake=False)
        folder = os.path.join(self.work, "vendor", "virage", "9.9.9")
        pinned = {"version": "9.9.9", "bytes": 1234, "url": "https://github.com/example/VIrage/v.zip",
                  "licence": "constructed licence words"}
        ready = {"installed": True, "verified": True, "version": "9.9.9", "dir": folder, "problems": [],
                 "licence": "constructed licence words", "files": {"tools/virage.dll": {}, "README.txt": {}}}
        absent = {"installed": False, "verified": False, "version": "9.9.9", "dir": folder, "licence": "x",
                  "problems": ["VIrage 9.9.9 is not downloaded (%s)" % folder], "files": {}}

        def run(action, cfg=cfg):
            out = io.StringIO()
            return cli.cmd_virage(cfg, action, out), out.getvalue()

        with unittest.mock.patch.object(virage, "status", side_effect=[absent, ready]):
            self.assertEqual(run("status"), (1, "VIrage 9.9.9 is not downloaded (%s)\n" % folder))
            self.assertEqual(run("status"), (0, "VIrage 9.9.9 is downloaded and verified: %s\n"
                                                "licence: constructed licence words\n" % folder))
        # The licence is named before the download starts.
        with unittest.mock.patch.object(virage, "pin", return_value=pinned), \
                unittest.mock.patch.object(virage, "status", return_value=absent), \
                unittest.mock.patch.object(virage, "install", return_value=ready) as install:
            code, text = run("install")
        self.assertEqual(code, 0, text)
        self.assertEqual(text.splitlines(), [
            "downloading VIrage 9.9.9 (1234 bytes): https://github.com/example/VIrage/v.zip",
            "licence: constructed licence words",
            "VIrage 9.9.9 is downloaded and verified: %s" % folder,
            "kept: README.txt, tools/virage.dll"])
        self.assertEqual(install.call_args.args, (cfg,))
        with unittest.mock.patch.object(virage, "pin", return_value=pinned), \
                unittest.mock.patch.object(virage, "status", return_value=absent), unittest.mock.patch.object(
                virage, "install", side_effect=virage.VirageError("constructed: nothing was kept")):
            code, text = run("install")
        self.assertEqual((code, text.splitlines()[-1]), (1, "FAILED: constructed: nothing was kept"))
        with unittest.mock.patch.object(virage, "pin", side_effect=virage.VirageError("constructed: no release")), \
                unittest.mock.patch.object(virage, "install", side_effect=AssertionError("downloaded")):
            self.assertEqual(run("install"), (1, "FAILED: constructed: no release\n"))
        # What is there and verified is not downloaded again.
        with unittest.mock.patch.object(virage, "status", return_value=ready), \
                unittest.mock.patch.object(virage, "install", side_effect=AssertionError("downloaded")):
            self.assertEqual(run("install"), (0, "VIrage 9.9.9 is already downloaded and verified: %s\n" % folder))
        # The check: what was found, then the sentence, and the exit code says whether the file loads.
        good = {"ok": True, "verified": True, "still_there": True, "loaded": True, "simulated": False,
                "windows_error": None, "text": "constructed good sentence"}
        bad = dict(good, ok=False, loaded=False, windows_error=225, text="constructed bad sentence")
        with unittest.mock.patch.object(virage, "check_loads", side_effect=[good, bad]) as asked:
            code, text = run("check")
            self.assertEqual(code, 0, text)
            self.assertEqual(text.splitlines()[1:], [
                "the pinned file: yes; still there after the wait: yes; loaded by Windows in a test program: yes",
                "constructed good sentence"])
            self.assertIn("this takes about", text.splitlines()[0])
            code, text = run("check")
            self.assertEqual(code, 1, text)
            self.assertEqual(text.splitlines()[1:], [
                "the pinned file: yes; still there after the wait: yes; loaded by Windows in a test program: no",
                "constructed bad sentence"])
        self.assertEqual(asked.call_args.args, (cfg,))
        # Never beside a measurement: a live run refuses the download and the check, not the reading.
        held = {"what": "run", "info": {"pid": 4242}}
        with unittest.mock.patch.object(lock, "busy", return_value=held), \
                unittest.mock.patch.object(virage, "install", side_effect=AssertionError("downloaded")), \
                unittest.mock.patch.object(virage, "check_loads", side_effect=AssertionError("checked")), \
                unittest.mock.patch.object(virage, "status", return_value=ready):
            for action in ("install", "check"):
                code, text = run(action)
                self.assertEqual(code, runone.EXIT_REFUSED, text)
                self.assertEqual(text, "refused: a run is live (process 4242); do this when it has ended\n")
            self.assertEqual(run("status")[0], 0)

    def test_virage_in_a_fake_configuration_downloads_and_loads_nothing(self):
        from rbench import virage
        self.assertEqual(cli.build_parser().parse_args(["virage", "check"]).action, "check")
        self.assertEqual(self.main("--config", self.cfg_path, "virage")[0], runone.EXIT_USAGE)
        self.assertEqual(self.main("--config", self.cfg_path, "virage", "remove")[0], runone.EXIT_USAGE)
        with unittest.mock.patch.object(virage, "install", side_effect=AssertionError("downloaded")), \
                unittest.mock.patch.object(virage, "_load_in_child", side_effect=AssertionError("loaded")):
            code, text = self.main("--config", self.cfg_path, "virage", "install")
            self.assertEqual((code, text), (0, "nothing is downloaded with \"fake\": true\n"))
            code, text = self.main("--config", self.cfg_path, "virage", "check")
            self.assertEqual(code, 0, text)
            # Nothing was checked, so no line says what was found.
            self.assertEqual(text.splitlines(), ["Practice mode: nothing was checked and nothing was loaded."])
            code, text = self.main("--config", self.cfg_path, "virage", "status")
        self.assertEqual(code, 1, text)
        self.assertIn("is not downloaded", text)
        self.assertFalse(os.path.exists(os.path.join(self.work, "vendor")))

    def test_setup_does_nothing_in_a_fake_configuration(self):
        code, text = self.main("--config", self.cfg_path, "setup")
        self.assertEqual(code, 0)
        self.assertIn("nothing to set up", text)

    @unittest.skipUnless(os.path.isfile(os.path.join(core_support.REPO, "proxy", "build", "xinput1_4.dll")),
                         "the proxy DLL is not built")
    def test_setup_says_what_became_of_the_profile_container(self):
        cfg = core_support.fake_config(self.work, fake=False)       # no runner configured: no host is copied
        answers = ({"files": {}, "profile": None, "profile_action": "absent",
                    "profile_problem": "no container found (test)"},
                   {"files": {"a": {}}, "profile_action": "created", "profile_problem": None,
                    "profile": {"container": "7952987A/saves/u/i/SettingsProfileSettings~x", "source": "D:\\d"}})
        texts = []
        for answer in answers:
            with core_support.stub_modules():
                sys.modules["rbench.vendor"].setup_vendor = lambda cfg, force=False, answer=answer: dict(answer)
                out = io.StringIO()
                texts.append((cli.cmd_setup(cfg, False, out), out.getvalue()))
        self.assertEqual(texts[0][0], 1)
        self.assertIn("FAILED settings profile container: no container found (test)", texts[0][1])
        self.assertEqual(texts[1][0], 0, texts[1][1])
        self.assertIn("settings profile container created: 7952987A/saves/u/i/SettingsProfileSettings~x", texts[1][1])
        self.assertIn("runtimes verified: d3d12", texts[1][1])
        self.assertFalse(os.path.exists(os.path.join(self.work, "hosts")))

    @unittest.skipUnless(os.path.isfile(os.path.join(core_support.REPO, "proxy", "build", "xinput1_4.dll")),
                         "the proxy DLL is not built")
    def test_setup_fails_on_a_needed_runtime_that_is_not_verified(self):
        # WP-E1's runtimes: a runtime this PC's graphics vendor needs and that is missing fails setup; one it does
        # not need is not asked for.
        cfg = core_support.fake_config(self.work, fake=False)
        with core_support.stub_modules():
            sys.modules["rbench.runtimes"].answer = {
                "d3d12": {"installed": True, "verified": True, "problems": [], "version": "1.0.0", "needed": True},
                "dlss": {"installed": False, "verified": False, "problems": ["not installed"], "version": "2.0.0",
                         "needed": True},
                "streamline": {"installed": False, "verified": False, "problems": ["not installed"],
                               "version": "3.0.0", "needed": False}}
            out = io.StringIO()
            code = cli.cmd_setup(cfg, False, out)
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("FAILED runtimes not installed or not verified: dlss (the app downloads them on a yes)",
                      out.getvalue())
        self.assertIn("setup FAILED in part", out.getvalue())

    def test_list_summarize_compare(self):
        out = io.StringIO()
        self.assertEqual(cli.cmd_list(self.cfg, out), 0)
        self.assertIn("no runs", out.getvalue())
        result = core_support.run_fake(self.work, dry_run=True, label="first")
        out = io.StringIO()
        cli.cmd_list(self.cfg, out)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("run "))
        self.assertIn(os.path.basename(result["run_dir"]), lines[1])
        self.assertIn("dry_run", lines[1])
        self.assertIn("first", lines[1])
        self.assertEqual(cli.resolve_run_dir(self.cfg, os.path.basename(result["run_dir"])), result["run_dir"])
        self.assertIsNone(cli.resolve_run_dir(self.cfg, "nothing-here"))
        self.assertEqual(cli.cmd_summarize(self.cfg, "nothing-here", io.StringIO()), runone.EXIT_USAGE)
        with core_support.stub_modules() as calls:
            self.assertEqual(cli.cmd_summarize(self.cfg, result["run_dir"], io.StringIO()), 0)
            self.assertEqual([step for step, _ in calls], ["analyse", "checks", "report"])
            out = io.StringIO()
            self.assertEqual(cli.cmd_compare(self.cfg, [result["run_dir"]], False, "a", None, out), 0)
            self.assertIn("stub comparison of 1 run", out.getvalue())
            # A dry run is never "the latest complete run".
            self.assertEqual(cli.cmd_compare(self.cfg, [], True, "a", None, io.StringIO()), 1)

    def test_the_latest_runs_are_flights_from_a_save_as_long_as_there_is_one(self):
        # A run that started a new game is never ranked with flights from a save: one such run must not take its
        # runner's flight from the save out of `compare --latest`.
        def made(day, runner, start=None):
            run_dir = os.path.join(self.work, "runs", "202612%sT061500Z-%s-a" % (day, runner))
            os.makedirs(run_dir)
            record = {"id": os.path.basename(run_dir), "status": "complete", "flags": [], "runner": {"name": runner},
                      "preset": {"name": "a"}, "created_utc": "2026-12-%sT06:15:00Z" % day}
            if start:
                record["save"] = {"kind": "none", "start": start, "sha256": None, "snapshot": None}
            runone.write_run(run_dir, record)
            return run_dir

        alder, birch = made("15", "alder"), made("16", "birch", "save")
        new_game = made("17", "alder", "new_game")
        self.assertEqual(cli.latest_complete(self.cfg, "a"), [alder, birch])
        # Without a flight from a save the runs that started a new game are what there is to compare.
        for folder in (alder, birch):
            core_support.remove_dir(folder)
        self.assertEqual(cli.latest_complete(self.cfg, "a"), [new_game])

    def test_stop_without_a_run(self):
        out = io.StringIO()
        self.assertEqual(cli.cmd_stop(self.cfg, out), 0)
        self.assertIn("nothing of ours is left", out.getvalue())

    def test_stop_after_a_crashed_harness(self):
        run_dir = os.path.join(self.work, "runs", "20261215T061500Z-alder-a")
        os.makedirs(run_dir)
        runone.write_run(run_dir, {"id": os.path.basename(run_dir), "status": "running", "flags": [],
                                   "runner": {"name": "alder"}})
        child = subprocess.Popen([sys.executable, "-I", "-c", "pass"], creationflags=winutil.CREATE_NO_WINDOW)
        child.wait()
        with open(lock.lock_path(self.work), "w", encoding="utf-8") as handle:
            json.dump({"pid": child.pid, "runner": "alder", "run_dir": run_dir}, handle)
        out = io.StringIO()
        self.assertEqual(cli.cmd_stop(self.cfg, out), 0, out.getvalue())
        self.assertFalse(os.path.exists(lock.lock_path(self.work)))
        record = runone.read_run(run_dir)
        self.assertEqual(record["status"], "aborted")
        self.assertEqual(record["failure"]["code"], "stopped")
        self.assertIn("stopped_by_command", record["flags"])

    def test_list_and_the_last_line_give_the_report_verdict(self):
        # Review finding F2: checks.json said valid, results.json says the capture is not healthy; the report says
        # INVALID, and so must the console's last line and bench.py list.
        run_dir = os.path.join(self.work, "runs", "20261215T061500Z-alder-a")
        os.makedirs(run_dir)
        runone.write_run(run_dir, {"id": os.path.basename(run_dir), "status": "complete", "flags": [],
                                   "runner": {"name": "alder"}, "passes": [{"pass": 1, "zone": 1, "measured": True}]})
        for name, value in (("results.json", {"zones": [{"pass": 1, "zone": 1, "fps_mean": 30.0}],
                                              "fps_mean_of_zones": 30.0,
                                              "capture_health": {"ok": False, "problems": ["another swap chain"]}}),
                            ("checks.json", {"verdict": "valid", "checks": []})):
            with open(os.path.join(run_dir, name), "w", encoding="utf-8") as handle:
                json.dump(value, handle)
        self.assertIn("verdict invalid", runone.result_line(run_dir))
        out = io.StringIO()
        cli.cmd_list(self.cfg, out)
        self.assertIn(" invalid ", out.getvalue().splitlines()[1] + " ")

    def test_stop_in_a_console_that_is_not_elevated(self):
        # Review finding S5: without elevation the capture's trace session can be neither seen nor stopped.
        cfg = dict(self.cfg, fake=False)
        out = io.StringIO()
        with unittest.mock.patch.object(winutil, "is_elevated", return_value=False):
            self.assertEqual(cli.cmd_stop(cfg, out), 1)
        self.assertIn("this console is not elevated", out.getvalue())
        self.assertIn("NOT everything could be cleaned up", out.getvalue())

    def test_setup_waits_for_a_build(self):
        # Review finding S12: hashing or copying a runner's exe while cargo links it can make the build fail.
        cfg = dict(self.cfg, fake=False)
        out = io.StringIO()
        with unittest.mock.patch.object(winutil, "processes_named",
                                        return_value=[{"name": "cargo.exe", "pid": 77}]):
            self.assertEqual(cli.cmd_setup(cfg, False, out), runone.EXIT_REFUSED)
        self.assertIn("refused: a build is running (cargo.exe process 77)", out.getvalue())

    def test_stop_from_a_second_console_during_a_run(self):
        answers = []

        def second_console(work):
            if core_support.wait_for(lambda: (lock.read_lock(lock.lock_path(work)) or {}).get("runner_pid"), 60):
                out = io.StringIO()
                answers.append((cli.cmd_stop(self.cfg, out), out.getvalue()))

        result = core_support.run_fake(self.work, zones="6", speed=20, during=second_console)
        self.assertEqual(len(answers), 1, result["output"])
        code, text = answers[0]
        self.assertEqual(code, 0, text)
        self.assertIn("the harness stopped the run and cleaned up", text)
        record = result["record"]
        self.assertEqual(record["status"], "aborted")
        self.assertEqual(record["failure"]["code"], "stop_requested")
        # The record says where the stop came from, never the old command name (review contracts-4).
        self.assertEqual(record["failure"]["detail"], "a stop was requested by the user (rbench-cli stop)")
        self.assertEqual(result["code"], 5)
        self.assertFalse(core_support.lock_exists(self.work))
        self.assertEqual(core_support.fake_runner_processes(result["run_dir"]), [])


class JobsAndRunnersTest(unittest.TestCase):
    """rbench-cli runners, job (--plan) and play, in a fake configuration with stand-ins for the other owners'
    modules and the runner library."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg_path = os.path.join(self.work, "config.json")
        with open(self.cfg_path, "w", encoding="utf-8") as handle:
            json.dump({"work_dir": self.work, "fake": True, "game_exe": "", "runners": {}}, handle)
        patch = unittest.mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def request(self, **request):
        path = os.path.join(self.work, "job-request.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(request, handle)
        return path

    def test_runners_lists_ids_profiles_and_builds(self):
        with core_support.stub_library():
            code, text = self.main("--config", self.cfg_path, "runners")
        self.assertEqual(code, 0, text)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("runner"))
        juniper = next(line for line in lines if line.startswith("juniper"))
        for word in ("larp-generic (generic)", "JUNIPER", "v1.0.0 (release, exe 01234567)", "library"):
            self.assertIn(word, juniper)
        self.assertTrue(any(line.startswith("alder ") and "fake build" in line for line in lines), text)

    def test_job_two_runners_two_repeats_interleaved(self):
        # Acceptance (WP-A): the job completes from rbench-cli job.
        path = self.request(runs=[{"runner": "my-alder"}, {"runner": "juniper"}], preset="a", zones="1", repeats=2,
                            warm=False, order="interleaved")
        with core_support.stub_modules(capture=True, library=core_support.stub_library_module()):
            code, text = self.main("--config", self.cfg_path, "job", path)
        self.assertEqual(code, 0, text[-5000:])
        self.assertIn("plan: preset a, zones 1, 4 run(s), order interleaved", text)
        self.assertRegex(text, r"\n   1\. my-alder \(alder\.exe \(picked, exe 01234567\)\), repeat 1")
        self.assertRegex(text, r"\n   4\. juniper \(v1\.0\.0 \(release, exe 01234567\)\), repeat 2")
        self.assertRegex(text, r"job J\d{8}T\d{6}Z: 4 run\(s\), estimate")
        self.assertRegex(text, r"job J\d{8}T\d{6}Z: complete; runs: ")
        job_id = os.listdir(os.path.join(self.work, "jobs"))[0]
        with open(os.path.join(self.work, "jobs", job_id, "job.json"), "r", encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual([(item["runner"], item["repeat"], item["status"]) for item in record["runs"]],
                         [("my-alder", 1, "complete"), ("juniper", 1, "complete"), ("my-alder", 2, "complete"),
                          ("juniper", 2, "complete")])
        self.assertFalse(core_support.lock_exists(self.work))

    def test_job_plan_only_and_wrong_requests(self):
        path = self.request(runs=["alder", "birch", "spruce"], preset="a", zones="all", repeats=3, warm=True)
        with core_support.stub_modules():
            code, text = self.main("--config", self.cfg_path, "job", path, "--plan")
        self.assertEqual(code, 0, text)
        self.assertIn("9 run(s)", text)
        self.assertIn("first start of this build", text)
        self.assertFalse(os.path.exists(os.path.join(self.work, "jobs")))
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))
        with core_support.stub_modules():
            code, text = self.main("--config", self.cfg_path, "job", self.request(runs=["nobody"], preset="a"))
        self.assertEqual(code, runone.EXIT_USAGE)
        self.assertIn("wrong arguments: unknown runner 'nobody'", text)
        code, text = self.main("--config", self.cfg_path, "job", os.path.join(self.work, "absent.json"))
        self.assertEqual(code, runone.EXIT_USAGE)
        self.assertIn("cannot be read", text)

    def test_job_waits_for_a_runner_that_is_still_closing_and_a_plan_does_not(self):
        """Two lines "rbench-cli job" in a script: what is planned here must not refuse what the job would wait for."""
        waited, path = [], self.request(runs=["alder"], preset="a", zones="1")

        def preflight(cfg, runner, provider, closing_s=0.0):
            waited.append(closing_s)
            return [{"id": "processes", "state": "fail", "detail": "running now: x.exe (process 4711)"}]
        flown = {"what": "job", "info": {"pid": 4711}}
        for more, busy, seconds in (((), None, runone.CLOSING_WAIT_S), (("--plan",), None, 0.0), ((), flown, 0.0)):
            with self.subTest(more=more, busy=busy), core_support.stub_modules(), \
                    unittest.mock.patch.object(runone, "preflight", preflight), \
                    unittest.mock.patch.object(lock, "busy", return_value=busy):
                code, text = self.main("--config", self.cfg_path, "job", path, *more)
                self.assertEqual((code, waited), (runone.EXIT_REFUSED, [seconds]), text)
                waited.clear()

    def test_job_refuses_the_start_that_only_run_offers(self):
        # `run` takes --provider virage; a job file that names it, or the input that presses nothing, is refused
        # with wrong arguments, with and without --plan, and nothing is started or made.
        for request, words in (({"provider": "virage"}, "provider virage cannot be used in a job yet."),
                               ({"input": "none"}, "input none cannot be used in a job yet."),
                               ({"provider": "virage", "input": "none"},
                                "provider virage cannot be used in a job yet.")):
            path = self.request(runs=["alder"], preset="a", zones="1", repeats=1, warm=False, **request)
            for more in ((), ("--plan",)):
                with self.subTest(request=request, more=more):
                    with core_support.stub_modules():
                        code, text = self.main("--config", self.cfg_path, "job", path, *more)
                    self.assertEqual(code, runone.EXIT_USAGE, text)
                    self.assertIn("wrong arguments: " + words, text)
                    self.assertIn("rbench-cli run <runner> --provider virage", text)
                    self.assertNotIn("plan:", text)
        for name in ("jobs", "runs", "hosts"):
            self.assertFalse(os.path.exists(os.path.join(self.work, name)), name)
        self.assertFalse(core_support.lock_exists(self.work))

    def test_play_once(self):
        with core_support.stub_modules():
            code, text = self.main("--config", self.cfg_path, "play", "alder")
        self.assertEqual(code, 0, text)
        self.assertIn("play once ended after", text)
        self.assertIn(os.path.join(self.work, "snapshots", "play"), text)
        code, text = self.main("--config", self.cfg_path, "play", "no-such-runner")
        self.assertEqual(code, runone.EXIT_REFUSED)
        self.assertIn("refused: unknown runner", text)

    def test_fake_switch_and_the_default_data_root(self):
        root = os.path.join(self.work, "fresh-root")
        environ = {"RBENCH_DATA_ROOT": root, "RBENCH_CONFIG": ""}
        with unittest.mock.patch.dict(os.environ, environ):
            code, text = self.main("doctor")
            self.assertFalse(os.path.exists(root), "doctor changes nothing, not even the data root")
            with core_support.stub_modules():
                code, text = self.main("--fake", "run", "birch", "--zones", "1")
        self.assertEqual(code, 0, text[-4000:])
        self.assertEqual(len(os.listdir(os.path.join(root, "runs"))), 1)


class DocumentsTest(unittest.TestCase):
    """The pages a user reads name the commands, the files and the figures of a flight without a save as the code
    has them. Only what the code can say is compared: names, numbers and the code's own sentences, never the pages'
    wording."""

    @staticmethod
    def page(*parts):
        # A sentence may be broken over two lines anywhere: every run of white space counts as one blank.
        with open(os.path.join(core_support.REPO, *parts), encoding="utf-8") as handle:
            return " ".join(handle.read().split())

    def test_the_pages_name_the_commands_and_the_files_of_a_flight_without_a_save(self):
        from rbench import providers, report, virage
        guide, readme = self.page("docs", "user-guide.md"), self.page("README.md")
        method, security = self.page("docs", "method.md"), self.page("SECURITY.md")
        fetch, fly = "rbench-cli virage install", "rbench-cli run <runner> --provider virage"
        self.assertIn(fetch, providers.FLIGHT_FILE_MISSING)         # the command a refused run names
        for name, text in (("user guide", guide), ("README", readme), ("method", method)):
            self.assertIn(fetch, text, name)
            self.assertIn(fly, text, name)
        self.assertIn(fetch, security)
        # The options of `run`: every provider with the input it takes when none is given.
        for name, row in runners.PROVIDER_TRAITS.items():
            self.assertIn("`%s` for `%s`" % (row.inputs[0], name), guide, name)
        # Where the downloaded file is kept, and what a run folder then holds.
        pinned = virage.pin()
        rules = virage.start_rules(pinned["version"])
        self.assertIn("vendor\\%s\\" % virage.FOLDER, guide)
        staged = "`%s\\%s`" % (virage.STAGED_FOLDER, virage.STAGED_NAME)
        for name, text in (("user guide", guide), ("SECURITY", security)):
            for wanted in (staged, "`%s`" % providers.PROXY_LOG, "`%s`" % rules["loaded_file"],
                           "`%s`" % rules["marker"]):
                self.assertIn(wanted, text, "%s: %s" % (name, wanted))
        for wanted in ("`%s`" % providers.PROXY_LOG, "`%s`" % rules["loaded_file"], "`%s`" % rules["marker"]):
            self.assertIn(wanted, method, wanted)
        # The release the pages name is the pinned one (NOTICE.md has a test of its own).
        for name, text in (("user guide", guide), ("method", method)):
            self.assertIn("VIrage's release %s" % pinned["version"], text, name)
        # What a user is told is quoted as the code says it.
        for code in ("flight_file_not_loaded", "flight_file_refused", "game_not_changed", "prepare_failed"):
            self.assertIn('"%s"' % report.FAILURE_WORDS[code], guide, code)
        self.assertIn('"%s"' % report.NO_SAVE_NEW_GAME, guide)
        self.assertIn('"%s"' % report.NO_SAVE_NEW_GAME, method)
        said = providers.check_combination("virage", "keys")
        self.assertIn('"%s"' % said.split(":")[0], guide)
        self.assertIn('"%s"' % providers.FLIGHT_FILE_MISSING.split(".")[0], guide)

    def test_the_method_page_gives_the_figures_of_both_starts_as_the_route_has_them(self):
        from rbench import camcheck, route
        method = self.page("docs", "method.md")
        part = method.split("### Two ways to start", 1)[1].split("### What makes the flight", 1)[0]
        sources = route.load_route(runners.ROUTE_NAME)["sources"]
        save, new_game = route.STARTS["save"], route.STARTS["new_game"]
        figures = ("%.3f m" % sources["start_readback_dz_m"]["value"],
                   "%.3f m" % sources["start_readback_dz_new_game_m"]["value"],
                   "%g m" % camcheck.DEFAULT_TOLERANCES["position_m"],
                   "%d seconds" % save.startup_timeout_s, "%d seconds" % new_game.startup_timeout_s,
                   "%d seconds" % runners.GENERIC.startup_timeout_s)
        self.assertEqual(len(set(figures)), len(figures), figures)
        for figure in figures:
            # As a number of its own, not as the end of a longer one.
            self.assertRegex(part, r"(?<![\d.])%s" % re.escape(figure))
        # The first line a fingerprint hashes, for each start, and the line only a new game adds.
        self.assertNotEqual(save.schema, new_game.schema)
        for row in (save, new_game):
            self.assertIn("`%s`" % row.schema, part)
        self.assertIn("`flight_file=`", part)
        self.assertTrue(new_game.names_flight_file and not save.names_flight_file)
        # rbench's own deadline must come first, as the page says.
        self.assertGreater(new_game.startup_timeout_s, runners.GENERIC.startup_timeout_s)


class EndToEndTest(unittest.TestCase):
    """bench.py run alder --zones 1,2 with "fake": true, through every owner's
    real module: the fake runner, FakeCapture, the analysis, the checks and the
    report."""

    def test_fake_run_through_bench_py(self):
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg_path = os.path.join(work, "config.json")
        with open(cfg_path, "w", encoding="utf-8") as handle:
            json.dump({"work_dir": work, "fake": True, "game_exe": "", "runners": {}}, handle)
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("RBENCH_")}
        done = subprocess.run([sys.executable, "-I", BENCH, "--config", cfg_path, "run", "alder", "--zones", "1,2"],
                              capture_output=True, timeout=300, env=env, stdin=subprocess.DEVNULL,
                              creationflags=winutil.CREATE_NO_WINDOW)
        output = (done.stdout + done.stderr).decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, output)
        run_dir = core_support.only_run_dir(work)
        record = runone.read_run(run_dir)
        self.assertEqual(record["status"], "complete", output)
        self.assertEqual([p["zone"] for p in record["passes"]], [1, 2])
        self.assertEqual(record["capture"].get("csv"), "presentmon-frames.csv")
        for name in ("results.json", "checks.json", "report.md", "presentmon-frames.csv", "scenario.jsonl"):
            self.assertTrue(os.path.isfile(os.path.join(run_dir, name)), name)
        with open(os.path.join(run_dir, "results.json"), "r", encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertEqual([zone["zone"] for zone in results["zones"]], [1, 2])
        self.assertIn("results.json written", output)
        self.assertIn("checks.json written", output)
        self.assertIn("report.md written", output)
        self.assertFalse(core_support.lock_exists(work))


if __name__ == "__main__":
    unittest.main()
