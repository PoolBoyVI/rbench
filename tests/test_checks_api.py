# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import shutil
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks_support as cs  # noqa: E402
from rbench import checks_api, display, gamesettings, plainwords, presets, runners, virage  # noqa: E402


# What every run shows that is not a pass: nothing. A check that no runner's log could answer is not made, and a
# clean run has no warning that is not about the run.
UNDECIDED = {}
GENERIC_ODD = {}


class RunFolder(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-checks-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.route = cs.synthetic_route()
        patcher = mock.patch.object(checks_api, "_load_route", return_value=(self.route, None))
        self.load_route = patcher.start()
        self.addCleanup(patcher.stop)

    def folder(self, name="run"):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        return path

    def odd(self, result):
        return {(item["id"], item["scope"]): item["status"] for item in result["checks"] if item["status"] != "pass"}


class SourceRuns(RunFolder):

    def test_a_clean_run(self):
        for runner in ("alder", "birch", "spruce"):
            with self.subTest(runner=runner):
                folder = self.folder(runner)
                cs.make_run(folder, runner, "a")
                result = checks_api.run_checks(folder)
                self.assertEqual(self.odd(result), GENERIC_ODD)
                self.assertEqual(result["verdict"], "valid")
                self.assertNotIn("evidence.unknown", cs.by_id(result["checks"]))
                self.assertEqual(result["schema"], "rbench-checks-1")
                self.assertEqual(result["counts"]["fail"], 0)
                groups = set(item["id"].split(".")[0] for item in result["checks"])
                self.assertEqual(groups, {"run", "conditions", "title", "clean", "camera", "capture", "cap"})
                title = cs.statuses(result["checks"])
                self.assertEqual({key: title[key] for key in title if key.startswith("title.")},
                                 {"title.settings": "pass", "title.console_preset": "pass",
                                  "title.settings_file": "pass", "title.profile_container": "pass",
                                  "title.temporal_aa": "pass"})
                self.assertEqual(result["title_settings"]["temporal_aa"]["value"], "2")
                with open(os.path.join(folder, "checks.json"), "r", encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle), result)
                self.assertIn("title_settings", result)
                self.assertEqual(result["title_settings"]["in_force"], presets.load_preset("a")["expect"]["title_settings"])

    def test_preset_b_leaves_the_render_size_unknown(self):
        folder = self.folder()
        cs.make_run(folder, "birch", "b")
        result = checks_api.run_checks(folder)
        self.assertEqual(self.odd(result), {("conditions.render_size", "run"): "unknown",
                                            ("evidence.unknown", "run"): "warn"})
        self.assertEqual(result["verdict"], "valid_with_warnings")

    def test_one_fail(self):
        folder = self.folder()
        log = cs.fixture_text("alder-preset-a.log").replace("render=2560x1440 output=3840x2160",
                                                             "render=1920x1080 output=3840x2160")
        cs.make_run(folder, "alder", "a", log=log)
        result = checks_api.run_checks(folder)
        self.assertEqual(self.odd(result), {**GENERIC_ODD, ("conditions.render_size", "run"): "fail"})
        self.assertEqual(result["verdict"], "invalid")

    def test_missing_evidence_is_unknown(self):
        folder = self.folder()
        cs.make_run(folder, "spruce", "a", log=False, results=False, cameras=False)
        result = checks_api.run_checks(folder)
        statuses = set(status for (check_id, _scope), status in self.odd(result).items() if check_id != "evidence.unknown")
        self.assertEqual(statuses, {"unknown"})
        found = cs.by_id(result["checks"])
        self.assertIn("runner.log cannot be read", found["conditions.console"]["evidence"])
        self.assertIn("p1-flight-camera.csv does not exist", cs.by_id(result["checks"], "pass:1")["camera.track"]["evidence"])
        self.assertEqual(found["capture.frames"]["status"], "unknown")
        self.assertEqual(found["evidence.unknown"]["status"], "warn")
        self.assertEqual(result["verdict"], "valid_with_warnings")
        self.assertEqual(found["run.passes"]["status"], "pass")

    def test_damaged_inputs_do_not_stop_the_checks(self):
        folder = self.folder()
        cs.make_run(folder, "alder", "a")
        with open(os.path.join(folder, "results.json"), "w", encoding="utf-8") as handle:
            handle.write("{\"zones\": [")
        with open(os.path.join(folder, "p2-flight-camera.csv"), "w", encoding="utf-8") as handle:
            handle.write("nothing,here\n1,2\n")
        result = checks_api.run_checks(folder)
        found = cs.by_id(result["checks"])
        self.assertIn("not valid JSON", found["capture.frames"]["evidence"])
        self.assertEqual(cs.by_id(result["checks"], "pass:2")["camera.track"]["status"], "unknown")

    def test_no_run_record(self):
        folder = self.folder()
        result = checks_api.run_checks(folder)
        self.assertEqual(result["verdict"], "invalid")
        self.assertEqual(result["checks"][0]["id"], "run.record")

    def test_cap_capture_and_flags(self):
        folder = self.folder()
        run = cs.make_run(folder, "alder", "a")
        results = cs.results_record(run, share=0.2)
        results["capture_health"]["swap_chains"] = 2
        cs.write_json(os.path.join(folder, "results.json"), results)
        run["capture"]["events_lost"] = 12
        run["flags"] = ["not_quiet"]
        cs.write_json(os.path.join(folder, "run.json"), run)
        result = checks_api.run_checks(folder)
        self.assertEqual(self.odd(result), {
            **GENERIC_ODD,
            ("run.flags", "run"): "warn",
            ("capture.lost_events", "run"): "fail",
            ("capture.frames", "run"): "warn",
            ("cap.frame_interval_share", "pass:1"): "warn",
            ("cap.frame_interval_share", "pass:2"): "warn",
        })

    def test_an_unhealthy_capture_fails(self):
        # Review finding F2: analyse.py found another swap chain inside a window and set ok false; the report
        # said INVALID while checks.json, the console and `bench.py list` said valid_with_warnings.
        folder = self.folder()
        run = cs.make_run(folder, "alder", "a")
        results = cs.results_record(run)
        problem = ("zone 2 (pass 2): 300 presents of another swap chain of the runner lie inside the window; "
                   "the frame times of this zone may be from the wrong picture")
        results["capture_health"].update({"ok": False, "swap_chains": 2, "problems": [problem]})
        cs.write_json(os.path.join(folder, "results.json"), results)
        result = checks_api.run_checks(folder)
        frames = cs.by_id(result["checks"])["capture.frames"]
        self.assertEqual(frames["status"], "fail")
        self.assertIn("another swap chain", frames["observed"])
        self.assertEqual(result["verdict"], "invalid")
        results["capture_health"].update({"ok": True, "problems": []})
        cs.write_json(os.path.join(folder, "results.json"), results)
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["capture.frames"]["status"], "warn")

    def test_a_run_on_battery_fails(self):
        # Review finding F3: on battery the clocks are lower; it used to be a warning only.
        folder = self.folder()
        run = cs.make_run(folder, "alder", "a")
        run["machine"] = {"quiet": True, "on_battery": True, "power_plan": "Balanced"}
        cs.write_json(os.path.join(folder, "run.json"), run)
        result = checks_api.run_checks(folder)
        power = cs.by_id(result["checks"])["run.power"]
        self.assertEqual((power["status"], power["observed"]), ("fail", "on battery, power plan Balanced"))
        self.assertEqual(result["verdict"], "invalid")
        run["machine"] = {"quiet": True}
        cs.write_json(os.path.join(folder, "run.json"), run)
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["run.power"]["status"], "unknown")

    def test_the_display_state(self):
        # 2026-12-15: lid closed, no other screen; the flight went well, PresentMon recorded nothing.
        folder = self.folder()
        run = cs.make_run(folder, "alder", "a")
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["run.display"]["status"], "pass")
        cases = (("open", "lid_closed", ["display_not_shown", "lid_changed"], "fail", "invalid"),
                 ("lid_closed", "lid_closed", ["display_not_shown"], "fail", "invalid"),
                 ("off", "open", ["display_not_shown"], "fail", "invalid"),
                 ("open", "lid_closed_external", ["lid_changed"], "warn", "valid_with_warnings"),
                 ("lid_closed_external", "lid_closed_external", [], "warn", "valid_with_warnings"),
                 ("open", "unknown", [], "unknown", "valid_with_warnings"))
        for start, end, flags, status, verdict in cases:
            with self.subTest(start=start, end=end):
                run["display_state"] = cs.display_record(start, end)
                run["flags"] = list(flags)
                cs.write_json(os.path.join(folder, "run.json"), run)
                result = checks_api.run_checks(folder)
                found = cs.by_id(result["checks"])
                self.assertEqual(found["run.display"]["status"], status)
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(found["run.flags"]["status"], "warn" if flags else "pass")
                if "display_not_shown" in flags:
                    self.assertIn("so no frame was shown. PresentMon then records nothing",
                                  found["run.display"]["evidence"])
                    self.assertIn("could not be seen on any screen", found["run.flags"]["observed"])
                for flag in flags:
                    self.assertIn(flag, found["run.flags"]["evidence"])
                if flags == ["lid_changed"]:
                    self.assertIn("lid was opened or closed during the run", found["run.flags"]["observed"])
        # The lid closed and the displays unreadable: a warning that names no external display; the lid read at
        # the start only: unknown, since Windows reports the display on even with the lid closed.
        unread = display.make_state(0, 1, 1, None, {"monitors": "QueryDisplayConfig returned error 5"})
        no_lid = display.fake_state("open", "end")
        no_lid.update(lid=None, reasons={"lid": "PowerSettingRegisterNotification returned error 5"})
        for start, end, status, words in ((unread, unread, "warn", "whether another screen was active could not be "
                                                                   "read"),
                                          (display.fake_state("open"), no_lid, "unknown", "was not read at the end")):
            with self.subTest(status=status):
                run["display_state"] = {"start": start, "end": end}
                run["flags"] = []
                cs.write_json(os.path.join(folder, "run.json"), run)
                result = checks_api.run_checks(folder)
                found = cs.by_id(result["checks"])
                self.assertEqual(found["run.display"]["status"], status)
                self.assertIn(words, found["run.display"]["evidence"])
                self.assertNotIn("external", found["run.display"]["evidence"])
                self.assertEqual(result["verdict"], "valid_with_warnings")
        del run["display_state"]
        run["flags"] = []
        cs.write_json(os.path.join(folder, "run.json"), run)
        result = checks_api.run_checks(folder)
        found = cs.by_id(result["checks"])
        self.assertEqual(found["run.display"]["status"], "unknown")
        self.assertIn("run.display", found["evidence.unknown"]["evidence"])
        self.assertEqual(result["verdict"], "valid_with_warnings")

    def test_temporal_aa_set_in_settings_ini(self):
        folder = self.folder()
        cs.make_run(folder, "birch", "a")
        with open(os.path.join(folder, "data", "7952987A", "settings.ini"), "a", encoding="utf-8") as handle:
            handle.write("taa = 1\n")
        result = checks_api.run_checks(folder)
        taa = cs.by_id(result["checks"])["title.temporal_aa"]
        self.assertEqual((taa["status"], taa["observed"]), ("warn", "1"))
        preset = presets.load_preset("a")
        preset["expect"]["title_settings"]["taa"] = "1"
        with mock.patch.object(presets, "load_preset", return_value=preset):
            result = checks_api.run_checks(folder)
        self.assertEqual(cs.by_id(result["checks"])["title.temporal_aa"]["status"], "pass")

    def test_a_missing_pass_and_a_changed_preset(self):
        folder = self.folder()
        run = cs.make_run(folder, "alder", "a")
        with open(os.path.join(folder, "scenario.jsonl"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(cs.event_lines(run["passes"], drop=((2, "finish"),))) + "\n")
        run["preset"]["sha256"] = "0" * 64
        run["failure"] = {"code": "runner_exited", "detail": "exit code 3"}
        cs.write_json(os.path.join(folder, "run.json"), run)
        result = checks_api.run_checks(folder)
        found = cs.by_id(result["checks"])
        self.assertEqual(found["run.passes"]["status"], "warn")
        self.assertIn("runner_exited", found["run.passes"]["evidence"])
        self.assertEqual(found["conditions.preset"]["status"], "warn")

    def test_an_earlier_wording_of_the_preset_is_not_a_changed_preset(self):
        # Review contracts-2: conditions.preset compares what the preset sets, not the bytes of its file.
        earlier = next(digest for digest, (name, _content) in presets.PREVIOUS_FILES.items() if name == "a")
        current = presets.load_preset("a")
        cases = (({"sha256": earlier}, None),
                 ({"sha256": "cd" * 32, "content_sha256": current["content_sha256"]}, None),
                 ({"sha256": "cd" * 32, "content_sha256": "ee" * 32}, "what the preset sets has changed since"),
                 ({"sha256": "cd" * 32}, "whether what it sets changed is not known"))
        for index, (recorded, found) in enumerate(cases):
            folder = self.folder("run%d" % index)
            run = cs.make_run(folder, "alder", "a")
            run["preset"] = dict({"name": "a"}, **recorded)
            cs.write_json(os.path.join(folder, "run.json"), run)
            entries = cs.by_id(checks_api.run_checks(folder)["checks"])
            if found is None:
                self.assertNotIn("conditions.preset", entries, recorded)
            else:
                self.assertEqual(entries["conditions.preset"]["status"], "warn")
                self.assertIn(found, entries["conditions.preset"]["observed"])

    def test_a_warm_lap_camera_failure_only_warns(self):
        folder = self.folder()
        passes = cs.default_passes()
        passes[0]["measured"] = False
        cs.make_run(folder, "alder", "a", passes=passes)
        zone = self.route["zones"][0]
        cs.write_camera_csv(os.path.join(folder, "p1-flight-camera.csv"),
                            cs.camera_rows(zone, offset=(0.0, 0.0, 3.0), offset_between=(10.0, 20.0)))
        result = checks_api.run_checks(folder)
        track = cs.by_id(result["checks"], "pass:1")["camera.track"]
        self.assertEqual(track["status"], "warn")
        self.assertIn("warm lap", track["evidence"])
        self.assertNotIn("clean.pipelines", cs.statuses(result["checks"], "pass:1"))


class RunnersByPrefix(RunFolder):
    """Design 7.3.3: the checks read a run with its environment prefix, whatever the runner's name."""

    def ids(self, result):
        return sorted(set((item["id"], item["scope"]) for item in result["checks"]))

    def run_of(self, runner, preset_name="a", schema="rbench-run-2"):
        folder = self.folder("%s-%s-%s" % (runner, preset_name, schema))
        cs.make_run(folder, runner, preset_name, schema=schema)
        return checks_api.run_checks(folder)

    def test_a_library_runner_with_the_same_prefix_gets_the_same_checks(self):
        for preset_name in ("a", "b"):
            with self.subTest(preset=preset_name):
                alder = self.run_of("alder", preset_name)
                mine = self.run_of("my-alder", preset_name)
                self.assertEqual(self.ids(mine), self.ids(alder))
                self.assertEqual(self.odd(mine), self.odd(alder))
                self.assertEqual(mine["runner"], "my-alder")
                self.assertNotIn("conditions.runner", cs.by_id(mine["checks"]))

    def test_a_runner_with_its_own_prefix(self):
        alder = self.run_of("alder")
        juniper = self.run_of("juniper")
        self.assertNotIn("conditions.runner", cs.by_id(juniper["checks"]))
        self.assertEqual(self.ids(juniper), self.ids(alder))
        self.assertEqual(self.odd(juniper), self.odd(alder))
        found = cs.by_id(juniper["checks"])
        for check_id in ("conditions.no_ultrawide", "conditions.display_mode"):
            self.assertNotIn(check_id, found)
        # The checks that read the shared lines with the runner's own prefix pass.
        for check_id in ("conditions.output_size", "conditions.data_dir", "conditions.cache_dir",
                         "conditions.settings", "conditions.environment", "conditions.dlss_model"):
            self.assertEqual(found[check_id]["status"], "pass", check_id)
        self.assertIn("JUNIPER", json.dumps(found["conditions.data_dir"]) + json.dumps(found.get("conditions.environment")))
        self.assertEqual(juniper["verdict"], "valid")
        self.assertEqual(found["run.flags"]["status"], "pass")

    def test_another_prefix_in_a_runners_log_is_not_its_own(self):
        folder = self.folder()
        log = cs.library_log("juniper", "a").replace("JUNIPER_", "LARP_")
        cs.make_run(folder, "juniper", "a", log=log)
        result = checks_api.run_checks(folder)
        self.assertEqual(result["verdict"], "invalid")

    def test_an_old_run_is_read_with_the_prefix_of_its_runners_name(self):
        old = self.run_of("alder", schema="rbench-run-1")
        new = self.run_of("alder", schema="rbench-run-2")
        self.assertEqual(self.odd(old), GENERIC_ODD)
        self.assertEqual(old["verdict"], "valid")
        added = set(self.ids(new)) - set(self.ids(old))
        self.assertEqual(added, {("capture.backend", "run"), ("runner.integrity", "run"), ("runner.nvprofile", "run"),
                                 ("save.kind", "run"), ("hook.pack", "run")})
        self.assertEqual(set(self.ids(old)) - set(self.ids(new)), set())
        # An rbench-run-1 run of a name rbench does not know records no prefix, and none is guessed.
        folder = self.folder("unknown-old")
        cs.make_run(folder, "alder", "a")
        with open(os.path.join(folder, "run.json"), "r", encoding="utf-8") as handle:
            run = json.load(handle)
        run["runner"]["name"] = "my-alder"
        cs.write_json(os.path.join(folder, "run.json"), run)
        result = checks_api.run_checks(folder)
        self.assertEqual(cs.by_id(result["checks"])["conditions.runner"]["status"], "unknown")
        self.assertFalse([item for item in result["checks"] if item["id"].startswith(("clean.", "title."))])


class RecordedFields(RunFolder):
    """The checks of the fields rbench-run-2 records (design 7.3.3b)."""

    def checked_all(self, change, runner="alder", preset_name="a", log=None):
        """The checks of a synthetic rbench-run-2 run whose run.json `change` edited, every scope."""
        self.count = getattr(self, "count", 0) + 1
        folder = self.folder("run%d" % self.count)
        cs.make_run(folder, runner, preset_name, log=log, schema="rbench-run-2")
        path = os.path.join(folder, "run.json")
        with open(path, "r", encoding="utf-8") as handle:
            run = json.load(handle)
        change(run)
        cs.write_json(path, run)
        return checks_api.run_checks(folder)["checks"]

    def checked(self, change, runner="alder", preset_name="a", log=None):
        """The checks of such a run by id (for an id checked per pass: its last pass)."""
        return cs.by_id(self.checked_all(change, runner, preset_name, log))

    def test_all_pass(self):
        found = self.checked(lambda run: None)
        for check_id in ("capture.backend", "runner.integrity", "runner.nvprofile", "save.kind", "hook.pack"):
            self.assertEqual(found[check_id]["status"], "pass", check_id)
        self.assertEqual(found["capture.backend"]["observed"], "direct")
        self.assertIn("shvi", found["hook.pack"]["observed"])
        self.assertIn("shader heap", found["runner.nvprofile"]["evidence"])

    def test_capture_backend(self):
        def broker(run):
            run["capture"].update({"backend": "broker", "broker_version": "1.0.0"})
        self.assertEqual(self.checked(broker)["capture.backend"]["observed"], "broker 1.0.0")
        self.assertEqual(self.checked(lambda run: run["capture"].update({"backend": "fake"}))["capture.backend"]["status"],
                         "warn")
        self.assertEqual(self.checked(lambda run: run["capture"].pop("backend"))["capture.backend"]["status"], "unknown")

    def test_runner_rights(self):
        found = self.checked(lambda run: run["runner"].update({"integrity": "high"}))
        self.assertEqual(found["runner.integrity"]["status"], "warn")
        found = self.checked(lambda run: run["runner"].update({"integrity": "high", "rights_setting": "inherit"}))
        self.assertEqual(found["runner.integrity"]["status"], "pass")
        self.assertEqual(found["runner.integrity"]["observed"], "high integrity")
        found = self.checked(lambda run: run["runner"].update({"integrity": None}))
        self.assertEqual(found["runner.integrity"]["status"], "unknown")

    def test_nvidia_profile(self):
        # The log's own line decides; without it, run.json's record; without both, an AMD or Intel card needs none.
        with_line = cs.fixture_text("alder-preset-a.log")
        line = next(item for item in with_line.splitlines() if "NVIDIA driver profile" in item)
        without = with_line.replace(line + "\n", "")
        not_set = with_line.replace("the shader heap setting is set", "the shader heap setting is not set")
        found = self.checked(lambda run: None, log=not_set)
        self.assertEqual(found["runner.nvprofile"]["status"], "warn")
        self.assertIn("not set", found["runner.nvprofile"]["observed"])
        found = self.checked(lambda run: run["runner"].update({"nvprofile": "unset"}), log=without)
        self.assertEqual(found["runner.nvprofile"]["status"], "warn")
        found = self.checked(lambda run: run["runner"].update({"nvprofile": "set"}), log=without)
        self.assertEqual(found["runner.nvprofile"]["status"], "pass")
        found = self.checked(lambda run: (run["runner"].pop("nvprofile"), run["machine"].update({"gpu_vendor": "amd"})),
                             log=without)
        self.assertEqual(found["runner.nvprofile"]["status"], "pass")
        found = self.checked(lambda run: run["runner"].pop("nvprofile"), log=without)
        self.assertEqual(found["runner.nvprofile"]["status"], "unknown")

    def test_the_older_nvidia_line_says_set_in_more_than_one_way(self):
        # Live: "the shader heap and DXCache settings are set" was told as "not set", with those words beside it.
        with_line = cs.fixture_text("alder-preset-a.log")

        def said(words, recorded=None, newer=""):
            log = with_line.replace("the shader heap setting is set", words)
            line = next(item for item in log.splitlines() if "NVIDIA driver profile" in item)
            if newer:
                log = log.replace(line, line + "\n" + line.partition("NVIDIA driver profile")[0] + self.HEAP + newer)
            return self.nvidia(log, lambda run: run["runner"].update({"nvprofile": recorded}))
        for words in ("the shader heap setting is %s", "the shader heap and DXCache settings are %s"):
            with self.subTest(words=words):
                found = said(words % "set", "unset")
                self.assertEqual((found["status"], found["observed"]), ("pass", "set"))
                self.assertIn(words % "set", found["evidence"])
                self.assertNotIn("headline", found)
                found = said(words % "not set", "set")
                self.assertEqual(found["status"], "warn")
                self.assertIn(words % "not set", found["observed"])
                self.assertEqual(found["headline"],
                                 "The runner's NVIDIA driver profile is not set, which can cost speed.")
        # Words rbench does not know are neither: a newer line, then run.json's record decides, else it is left open.
        for words in ("the settings could not be read", "set to another value than this program wants",
                      "the shader heap setting and one more are set"):
            with self.subTest(words=words):
                found = said(words)
                self.assertEqual((found["status"], found["observed"]), ("unknown", ""))
                self.assertIn("could not tell whether", found["headline"])
                self.assertEqual(said(words, "set")["status"], "pass")
                self.assertEqual((said(words, "unset")["status"], said(words, "unset")["observed"]),
                                 ("warn", "not set"))
                self.assertEqual(said(words, "unset", "2048 MiB")["status"], "pass")

    # The line newer builds print at their start, up to the program's name. What follows is the finding.
    HEAP = "NVIDIA shader heap (DRS 0x001ABC0F) for alder.exe: "
    # What a build may add behind the finding, in words of this test's own: a hint that names another program and
    # a size that is not this program's, and a remark on another matter.
    HINT = "; birch.exe is set to 2048 MiB, which does not count here"
    REMARK = "; a file is missing beside alder.exe: it is not used"

    def heap_log(self, rest, level="INFO", older=None, first=False):
        """The fixture log with the newer line in place of the older one. older: the older line's finding to keep
        as well ("set" or "not set"), after the newer line or, with first, before it."""
        text = cs.fixture_text("alder-preset-a.log")
        line = next(item for item in text.splitlines() if "NVIDIA driver profile" in item)
        newer = line.partition("NVIDIA driver profile")[0].replace(" INFO ", " %s " % level) + self.HEAP + rest
        if older is None:
            return text.replace(line, newer)
        kept = line.replace("setting is set", "setting is %s" % older)
        return text.replace(line, "\n".join((kept, newer) if first else (newer, kept)))

    def nvidia(self, log, change=lambda run: None):
        return self.checked(change, log=log)["runner.nvprofile"]

    def test_nvidia_profile_as_newer_builds_say_it(self):
        # The line decides, whatever run.json recorded: the record says "set" for the findings that warn and
        # "unset" for those that pass.
        small = "set to 1024 MiB, under the 2048 MiB the runner wants"
        cases = (("2048 MiB", "unset", "pass", "set"),
                 ("1024 MiB", "unset", "pass", "set"),          # no size limit of rbench's own
                 ("1024 MiB, under 2048 MiB", "set", "warn", small),
                 ("not set, the driver default 512 MiB", "set", "warn", "not set"),
                 ("no NVIDIA profile store", "set", "unknown", "no NVIDIA driver settings, says the runner"))
        for rest, recorded, status, observed in cases:
            for added, level in (("", "INFO"), (self.HINT, "WARN"), (self.HINT + self.REMARK, "WARN")):
                with self.subTest(rest=rest, added=added):
                    found = self.nvidia(self.heap_log(rest + added, level),
                                        lambda run: run["runner"].update({"nvprofile": recorded}))
                    self.assertEqual((found["status"], found["observed"]), (status, observed))
                    # The evidence is the log's line, cut behind the finding: no other program is named again.
                    self.assertIn(" %s " % level, found["evidence"])
                    self.assertTrue(found["evidence"].endswith(self.HEAP + rest), found["evidence"])
                    self.assertNotIn("birch", json.dumps(found))
                    self.assertNotIn("missing beside", json.dumps(found))
        # The level in front of the line is not read: a remark on another matter makes the runner warn too.
        self.assertEqual(self.nvidia(self.heap_log("2048 MiB", "WARN"))["status"], "pass")
        self.assertEqual(self.nvidia(self.heap_log("not set, the driver default 512 MiB", "INFO"))["status"], "warn")
        # The setting's number reads the same in small letters.
        log = self.heap_log("2048 MiB").replace("0x001ABC0F", "0x001abc0f")
        found = self.nvidia(log, lambda run: run["runner"].update({"nvprofile": "unset"}))
        self.assertEqual((found["status"], found["observed"]), ("pass", "set"))
        self.assertIn("0x001abc0f", found["evidence"])
        # A log with colour codes reads the same.
        log = self.heap_log("1024 MiB, under 2048 MiB" + self.HINT, "WARN")
        found = self.nvidia(log.replace(" WARN ", " \x1b[33mWARN\x1b[0m "))
        self.assertEqual((found["status"], found["observed"]), ("warn", small))
        self.assertTrue(found["evidence"].endswith(self.HEAP + "1024 MiB, under 2048 MiB"), found["evidence"])

    def test_nvidia_profile_words_of_a_newer_build(self):
        found = self.nvidia(self.heap_log("1024 MiB, under 2048 MiB" + self.HINT, "WARN"))
        self.assertEqual(found["headline"], "The runner's NVIDIA driver profile is set to 1024 MiB, under the 2048 MiB "
                                            "the runner wants, which can cost speed.")
        not_set = self.nvidia(self.heap_log("not set, the driver default 512 MiB" + self.HINT, "WARN"))
        self.assertEqual(not_set["headline"], "The runner's NVIDIA driver profile is not set, which can cost speed.")
        self.assertEqual(found["advice"], not_set["advice"])
        self.assertIn("Apply NVIDIA profile", found["advice"])

    def test_no_nvidia_driver_settings_on_a_card_of_another_maker(self):
        # "No NVIDIA driver settings" is right on an AMD or Intel card, and leaves the question open on any other.
        log = self.heap_log("no NVIDIA profile store" + self.REMARK, "WARN")
        for vendor in ("amd", "intel"):
            found = self.nvidia(log, lambda run: run["machine"].update({"gpu_vendor": vendor}))
            self.assertEqual((found["status"], found["expected"], found["observed"], found["evidence"]),
                             ("pass", "no NVIDIA driver profile on this card", vendor, "run.json machine.gpu_vendor"))
        for vendor in ("nvidia", "other", None):
            found = self.nvidia(log, lambda run: run["machine"].update({"gpu_vendor": vendor}))
            self.assertEqual(found["status"], "unknown", vendor)
            self.assertTrue(found["evidence"].endswith(self.HEAP + "no NVIDIA profile store"), found["evidence"])
            # The log has the runner's line, so the words must not say that the log is silent.
            self.assertEqual((found["headline"], found["advice"]),
                             ("rbench could not tell whether the runner's NVIDIA driver profile is set.",
                              plainwords.LEFT_OPEN))

    def test_the_older_nvidia_line_decides_when_a_log_has_both(self):
        for first in (False, True):
            found = self.nvidia(self.heap_log("not set, the driver default 512 MiB", "WARN", older="set", first=first))
            self.assertEqual((found["status"], found["observed"]), ("pass", "set"))
            self.assertIn("NVIDIA driver profile: the shader heap setting is set", found["evidence"])
            found = self.nvidia(self.heap_log("2048 MiB", older="not set", first=first))
            self.assertEqual(found["status"], "warn")
            self.assertIn("the shader heap setting is not set", found["observed"])
            self.assertNotIn("MiB", found["evidence"])

    def test_the_last_newer_nvidia_line_counts(self):
        # A build that sets the profile at its start begins anew and says it again: the second start flew.
        text = self.heap_log("not set, the driver default 512 MiB" + self.HINT, "WARN")
        first = next(item for item in text.splitlines() if self.HEAP in item)
        again = first.partition(self.HEAP)[0].replace(" WARN ", " INFO ") + self.HEAP + "2048 MiB"
        found = self.nvidia(text.replace(first, first + "\n" + again),
                            lambda run: run["runner"].update({"nvprofile": "unset"}))
        self.assertEqual((found["status"], found["observed"]), ("pass", "set"))
        self.assertTrue(found["evidence"].endswith(self.HEAP + "2048 MiB"), found["evidence"])
        self.assertIn(" INFO ", found["evidence"])
        found = self.nvidia(text.replace(first, again + "\n" + first))
        self.assertEqual((found["status"], found["observed"]), ("warn", "not set"))
        self.assertIn(" WARN ", found["evidence"])
        self.assertNotIn("birch", json.dumps(found))
        # A last line in words rbench does not know is no finding, and the line before it does not stand in.
        again = first.partition(self.HEAP)[0] + self.HEAP + "2048 MiB (of 4096 MiB)"
        found = self.nvidia(text.replace(first, first + "\n" + again))
        self.assertEqual((found["status"], found["evidence"]), ("pass", "run.json runner.nvprofile"))

    def test_what_stands_behind_a_newer_nvidia_finding_is_never_a_finding(self):
        # Even where it reads like one: behind a finding, and behind words rbench does not know.
        other = "; " + self.HEAP.replace("alder", "birch") + "2048 MiB"
        found = self.nvidia(self.heap_log("not set, the driver default 512 MiB" + other, "WARN"))
        self.assertEqual((found["status"], found["observed"]), ("warn", "not set"))
        self.assertTrue(found["evidence"].endswith(self.HEAP + "not set, the driver default 512 MiB"),
                        found["evidence"])
        self.assertNotIn("birch", json.dumps(found))
        found = self.nvidia(self.heap_log("about 512 MiB" + other, "WARN"),
                            lambda run: run["runner"].update({"nvprofile": "unset"}))
        self.assertEqual((found["status"], found["evidence"]), ("warn", "run.json runner.nvprofile"))
        self.assertNotIn("birch", json.dumps(found))

    def test_a_newer_nvidia_line_with_a_very_long_program_name(self):
        # A file name has at most 255 characters, and the pattern reads no name much longer than that. Without the
        # limit, a search for it takes minutes on a made-up line that repeats the line's first words.
        log = self.heap_log("not set, the driver default 512 MiB", "WARN")
        found = self.nvidia(log.replace("for alder.exe: ", "for %s.exe: " % ("a" * 251)))
        self.assertEqual((found["status"], found["observed"]), ("warn", "not set"))
        found = self.nvidia(log.replace("for alder.exe: ", "for %s.exe: " % ("a" * 300)))
        self.assertEqual((found["status"], found["evidence"]), ("pass", "run.json runner.nvprofile"))

    def test_a_newer_nvidia_line_in_other_words_is_not_judged(self):
        # A finding rbench does not know is no finding: run.json's record decides, then the card, as without a line.
        for rest in ("2048 MiB (of 4096 MiB)", "about 2048 MiB", "1024 MiB, under 2048 MiB, raised at the next start",
                     "1024 MiB, too small", "not settled", "set", "", "no NVIDIA profile store found",
                     "no NVIDIA driver", "20480000000 MiB"):
            with self.subTest(rest=rest):
                found = self.nvidia(self.heap_log(rest + self.HINT, "WARN"))
                self.assertEqual((found["status"], found["evidence"]), ("pass", "run.json runner.nvprofile"))
        log = self.heap_log("not set at all" + self.HINT, "WARN")
        found = self.nvidia(log, lambda run: run["runner"].update({"nvprofile": "unset"}))
        self.assertEqual((found["status"], found["evidence"]), ("warn", "run.json runner.nvprofile"))
        found = self.nvidia(log, lambda run: (run["runner"].pop("nvprofile"),
                                              run["machine"].update({"gpu_vendor": "amd"})))
        self.assertEqual((found["status"], found["evidence"]), ("pass", "run.json machine.gpu_vendor"))
        found = self.nvidia(log, lambda run: run["runner"].pop("nvprofile"))
        self.assertEqual((found["status"], found["evidence"]),
                         ("unknown", "neither the log nor run.json says whether it is set"))
        self.assertNotIn("birch", json.dumps(found))

    def test_save_kind(self):
        self.assertEqual(self.checked(lambda run: None)["save.kind"]["status"], "pass")
        self.assertEqual(self.checked(lambda run: run["save"].update({"sha256": None}))["save.kind"]["status"], "warn")
        self.assertEqual(self.checked(lambda run: run.pop("save"))["save.kind"]["status"], "unknown")

    def test_hook_pack(self):
        found = self.checked(lambda run: run["hook_pack"].update({"hook_sha256": None}))
        self.assertEqual(found["hook.pack"]["status"], "unknown")
        found = self.checked(lambda run: run.update({"hook_pack": {"fake": True}}))
        self.assertEqual(found["hook.pack"]["status"], "warn")
        # A fake run as the harness records it: no hashes, the flag `fake` and the fake capture backend.
        found = self.checked(lambda run: (run.update({"hook_pack": {"version": None, "provider": "shvi"}}),
                                          run["flags"].append("fake"), run["capture"].update({"backend": "fake"})))
        self.assertEqual((found["hook.pack"]["status"], found["hook.pack"]["observed"]), ("warn", "none (fake run)"))
        self.assertEqual(found["capture.backend"]["status"], "warn")

    def test_flags_have_words(self):
        for flag in ("session_ended", "nvprofile_unset", "generic_profile", "generic_settings_dropped",
                     "runner_elevated"):
            self.assertIn(flag, checks_api.FLAG_TEXT)
        found = self.checked(lambda run: run["flags"].append("nvprofile_unset"))
        self.assertIn("driver profile was not set", found["run.flags"]["observed"])

    def test_what_was_in_front_in_the_games_place_is_told(self):
        told = lambda **more: self.checked(lambda run: run.update(more))["run.flags"]              # noqa: E731
        found = told(flags=["lost_foreground"], in_front_instead=["the desktop", "no window"])
        self.assertEqual(found["evidence"], "run.json flags: lost_foreground; in front instead: the desktop, no window")
        self.assertEqual(found["observed"], "the game was not the window in front during a flight")
        # An older run recorded none, and without the flag there is nothing to tell.
        self.assertEqual(told(flags=["lost_foreground"])["evidence"], "run.json flags: lost_foreground")
        self.assertEqual(told(flags=["runner_killed"], in_front_instead=["the desktop"])["evidence"],
                         "run.json flags: runner_killed")

    def test_a_session_that_ended_is_named_from_the_capture_record(self):
        # capture.py records session_ended in the capture block; the run flag may be missing (design 7.3.4).
        found = self.checked(lambda run: run["capture"].update({"session_ended": True}))
        self.assertEqual(found["run.flags"]["status"], "warn")
        self.assertIn("Windows session ended", found["run.flags"]["observed"])
        self.assertIn("stopped PresentMon in order", found["run.flags"]["observed"])
        self.assertIn("capture.session_ended is true", found["run.flags"]["evidence"])
        found = self.checked(lambda run: (run["flags"].append("session_ended"),
                                          run["capture"].update({"session_ended": True})))
        self.assertEqual(found["run.flags"]["observed"].count("Windows session ended"), 1)
        self.assertNotIn("capture.session_ended", found["run.flags"]["evidence"])
        found = self.checked(lambda run: run["capture"].update({"session_ended": False}))
        self.assertNotIn("Windows session ended", found["run.flags"]["observed"])
        self.assertEqual(found["run.flags"]["status"], "pass")

    def test_a_fake_run_is_timed_at_its_own_speed(self):
        # The fake runner flies RBENCH_FAKE_SPEED times faster than the route (run.json env records it): its quarters
        # are that much shorter, and judging them against the real seconds would fail every fake run.
        def fake(speed):
            def change(run):
                run["flags"].append("fake")
                run["capture"].update({"backend": "fake"})
                run.setdefault("env", {})["RBENCH_FAKE_SPEED"] = speed
            return change
        found = cs.by_id(self.checked_all(fake("20")), "pass:1")["camera.timing"]
        self.assertEqual(found["status"], "fail")          # the synthetic events keep the route's real time
        self.assertTrue(found["expected"].startswith("each quarter 0.75 s"), found["expected"])
        self.assertIn("fake run at 20 times the route's speed", found["evidence"])
        found = cs.by_id(self.checked_all(fake("1")), "pass:1")["camera.timing"]
        self.assertEqual(found["status"], "pass")
        self.assertTrue(found["expected"].startswith("each quarter 15.00 s"), found["expected"])
        self.assertNotIn("fake run", found["evidence"])
        # Only a fake run is scaled: the variable in a real run's environment changes nothing.
        found = cs.by_id(self.checked_all(lambda run: run.setdefault("env", {}).update({"RBENCH_FAKE_SPEED": "20"})),
                         "pass:1")["camera.timing"]
        self.assertEqual(found["status"], "pass")
        self.assertEqual(checks_api.fake_speed({"flags": ["fake"], "env": {"RBENCH_FAKE_SPEED": "x"}}), 1.0)
        self.assertEqual(checks_api.fake_speed({"capture": {"backend": "fake"}, "env": {"RBENCH_FAKE_SPEED": 8}}), 8.0)
        self.assertEqual(checks_api.fake_speed({"flags": ["fake"], "env": {"RBENCH_FAKE_SPEED": "0.5"}}), 1.0)

    def test_a_hole_in_a_fake_runs_camera_file_is_time_of_this_pc(self):
        # The fake runner's camera file counts route seconds, RBENCH_FAKE_SPEED of them in one second of this PC.
        # Kept waiting by the PC for a quarter of a second at speed 40, it leaves 9 s without a sample. The limit of
        # five seconds is the PC's time (a flight script that stopped), so that hole fails a flight of the game only.
        def track_of(change):
            self.count = getattr(self, "count", 0) + 1
            folder = self.folder("hole%d" % self.count)
            run = cs.make_run(folder, "alder", "a", schema="rbench-run-2")
            change(run)
            cs.write_json(os.path.join(folder, "run.json"), run)
            cs.write_camera_csv(os.path.join(folder, "p1-flight-camera.csv"),
                                [row for row in cs.camera_rows(self.route["zones"][0]) if not 20.0 < row[0] < 28.0])
            return cs.by_id(checks_api.run_checks(folder)["checks"], "pass:1")["camera.track"]

        def fake(speed):
            def change(run):
                run["flags"].append("fake")
                run["capture"].update({"backend": "fake"})
                run.setdefault("env", {})["RBENCH_FAKE_SPEED"] = speed
            return change
        hole = "no camera sample for 9.2 s (limit 5.0 s): the flight script was not running"
        found = track_of(lambda run: None)
        self.assertEqual((found["status"], found["evidence"]), ("fail", hole))
        found = track_of(fake("40"))
        self.assertEqual((found["status"], found["evidence"]), ("pass", "p1-flight-camera.csv"))
        # A fake run at the route's own speed is held to the route's seconds, and so is a real run whose
        # environment names a speed: only a fake run is scaled.
        self.assertEqual(track_of(fake("1"))["evidence"], hole)
        found = track_of(lambda run: run.setdefault("env", {}).update({"RBENCH_FAKE_SPEED": "40"}))
        self.assertEqual(found["evidence"], hole)

    def test_a_fake_runs_rights_are_explained(self):
        found = self.checked(lambda run: (run["flags"].append("fake"), run["runner"].update({"integrity": "high"})))
        self.assertEqual(found["runner.integrity"]["status"], "warn")
        self.assertIn("fake run starts its stand-in runner", found["runner.integrity"]["evidence"])
        found = self.checked(lambda run: run["runner"].update({"integrity": "high"}))
        self.assertNotIn("fake run", found["runner.integrity"]["evidence"])


class NewGameRuns(RunFolder):
    """A run that started as a new game: no save, flown by VIrage's flight file (run.json save.start). No run of
    rbench has made one yet; the folders are built as the trial's files and the settled record say."""

    RULES = virage.START_RULES[cs.FLIGHT_FILE_VERSION]
    NEW = {("hook.boot", "run"), ("hook.no_capture", "run"), ("save.none", "run")}

    def made(self, **options):
        """(folder, run.json dict) of a new-game run folder; options as cs.make_new_game_run takes them."""
        self.count = getattr(self, "count", 0) + 1
        folder = self.folder("new-game-%d" % self.count)
        return folder, cs.make_new_game_run(folder, **options)

    def checked(self, **options):
        """The checks of such a run by id (for an id checked per pass: its last pass)."""
        folder, _run = self.made(**options)
        return cs.by_id(checks_api.run_checks(folder)["checks"])

    def lines(self, swap=None, without=None, extra=None, at=None):
        """The trial's lines: without one of them, or with one replaced (swap = (index, text)), or with more lines
        put in front of line `at` (at the end when None)."""
        lines = list(cs.FLIGHT_FILE_LINES)
        if swap is not None:
            lines[swap[0]] = swap[1]
        if without is not None:
            del lines[without]
        if extra:
            at = len(lines) if at is None else at
            lines[at:at] = list(extra)
        return lines

    def test_a_folder_shaped_like_the_trials_is_valid(self):
        for runner in ("alder", "birch", "spruce"):
            with self.subTest(runner=runner):
                folder = self.folder(runner)
                cs.make_new_game_run(folder, runner)
                result = checks_api.run_checks(folder)
                self.assertEqual(self.odd(result), {})
                self.assertEqual(result["verdict"], "valid")
                found = cs.by_id(result["checks"])
                self.assertEqual({key: found[key] for key in ("save.kind", "save.none")}, {
                    "save.kind": {"id": "save.kind", "scope": "run", "status": "pass",
                                  "expected": "no save: the flight file starts a new game",
                                  "observed": "no save: a new game", "evidence": "run.json save"},
                    "save.none": {"id": "save.none", "scope": "run", "status": "pass",
                                  "expected": "no save in the game's data folder, before the start and after the run",
                                  "observed": "none", "evidence": "run.json save.slots_before is empty, and the "
                                                                  "data folder holds no save slot now"}})
                pack = found["hook.pack"]
                self.assertEqual((pack["status"], pack["expected"], pack["observed"]),
                                 ("pass", plainwords.FLIGHT_FILE_WANT,
                                  "VIrage 0.7.3, file %s" % cs.FLIGHT_FILE_SHA256[:12]))
                self.assertIn("the copy in the run folder has the same hash", pack["evidence"])
                boot = found["hook.boot"]
                self.assertEqual((boot["status"], boot["observed"]),
                                 ("pass", "loaded, started by itself, the game changed in 4 steps"))
                # The proof names what was read: the proxy's line, the file's own mark, its lines in the log.
                self.assertEqual(boot["evidence"], "proxy.log: hook: loaded at 0x7FFEB1830000, no start call asked; "
                                                   "virage-loaded.txt: load-time thread; runner.log: the flight "
                                                   "file's lines in order")
                capture = found["hook.no_capture"]
                self.assertEqual((capture["status"], capture["observed"]), ("pass", "none"))
                for name in runners.FORBIDDEN_VARIABLES:
                    self.assertIn(name, capture["evidence"])

    def test_only_a_run_that_started_as_a_new_game_gets_the_new_checks(self):
        ids = lambda result: set((item["id"], item["scope"]) for item in result["checks"])     # noqa: E731
        save_start = self.folder("from-a-save")
        cs.make_run(save_start, "alder", "a", schema="rbench-run-2")
        old = checks_api.run_checks(save_start)
        folder, _run = self.made()
        new = checks_api.run_checks(folder)
        self.assertEqual(ids(new) - ids(old), self.NEW)
        self.assertEqual(ids(old) - ids(new), set())
        # A run from a save keeps the two entries it always had, word for word, and gets none of the new ones:
        # checking an old run again must not add an entry that could answer unknown.
        found = cs.by_id(old["checks"])
        self.assertEqual(found["save.kind"], {"id": "save.kind", "scope": "run", "status": "pass",
                                              "expected": "a recorded save",
                                              "observed": "own save, sha256 5a7e00000001", "evidence": "run.json save"})
        self.assertEqual(found["hook.pack"], {"id": "hook.pack", "scope": "run", "status": "pass",
                                              "expected": "the verified hook pack hosted the flight",
                                              "observed": "hook pack 1 (shvi), hook d0d0d0d0, plugin e0e0e0e0",
                                              "evidence": "run.json hook_pack"})
        for start in ("save", "new game", "NEW_GAME", None, True, ["new_game"]):
            # Only the word of the record's own save block makes a new game; neither does the provider's name.
            with self.subTest(start=start):
                other = self.folder("start-%s" % len(os.listdir(self.root)))
                run = cs.make_run(other, "alder", "a", schema="rbench-run-2")
                run["save"]["start"] = start
                run.update(provider="virage", start="new_game")
                cs.write_json(os.path.join(other, "run.json"), run)
                result = checks_api.run_checks(other)
                self.assertEqual(ids(result), ids(old))
                self.assertEqual(cs.by_id(result["checks"])["save.kind"]["expected"], "a recorded save")
        # A record without the fields of the second format gets the three checks all the same when it says so.
        older = self.folder("older")
        run = cs.make_run(older, "alder", "a")
        run["save"] = {"start": "new_game"}
        cs.write_json(os.path.join(older, "run.json"), run)
        found = cs.by_id(checks_api.run_checks(older)["checks"])
        self.assertEqual([found[check_id]["status"] for check_id, _scope in sorted(self.NEW)],
                         ["unknown", "unknown", "unknown"])
        self.assertIn(virage.UNKNOWN_VERSION, found["hook.boot"]["evidence"])

    def test_the_camera_is_judged_against_the_new_games_start_point(self):
        save_words = "within 0.05 m of the route, read-back delay up to 0.5 s"
        new_words = "within 0.05 m of the route from a new game's start point, read-back delay up to 0.5 s"
        folder, _run = self.made()
        result = checks_api.run_checks(folder)
        straight, waypoints = (cs.by_id(result["checks"], "pass:%d" % number)["camera.track"] for number in (1, 2))
        self.assertEqual((straight["status"], straight["expected"]), ("pass", new_words))
        # A zone flown along way-points has one line, whatever the start: its words stay as they are.
        self.assertEqual((waypoints["status"], waypoints["expected"]), ("pass", save_words))
        # The same record with the camera of a flight from a save, 0.085 m higher at the start: off the route.
        folder, _run = self.made(cameras="save")
        result = checks_api.run_checks(folder)
        straight, waypoints = (cs.by_id(result["checks"], "pass:%d" % number)["camera.track"] for number in (1, 2))
        self.assertEqual((straight["status"], straight["expected"]), ("fail", new_words))
        self.assertIn("largest distance from the route 0.08", straight["observed"])
        self.assertIn("(tolerance 0.05 m)", straight["evidence"])
        self.assertEqual(waypoints["status"], "pass")
        self.assertEqual(result["verdict"], "invalid")
        # And the other way round: a flight from a save is still judged against the save's line, in today's words.
        from_save = self.folder("from-a-save")
        cs.make_run(from_save, "alder", "a", schema="rbench-run-2", start="new_game")
        straight = cs.by_id(checks_api.run_checks(from_save)["checks"], "pass:1")["camera.track"]
        self.assertEqual((straight["status"], straight["expected"]), ("fail", save_words))
        cs.make_run(self.folder("from-a-save-2"), "alder", "a", schema="rbench-run-2")
        straight = cs.by_id(checks_api.run_checks(os.path.join(self.root, "from-a-save-2"))["checks"],
                            "pass:1")["camera.track"]
        self.assertEqual((straight["status"], straight["expected"]), ("pass", save_words))
        # A route file from before the second start point: never judged by the other start's line.
        del self.route["zones"][0]["position"]["A_new_game"]
        folder, _run = self.made(cameras="save")
        result = checks_api.run_checks(folder)
        straight = cs.by_id(result["checks"], "pass:1")["camera.track"]
        self.assertEqual(straight["status"], "unknown")
        self.assertIn("zone 1 has no start point for a flight that starts as a new game", straight["evidence"])
        self.assertEqual(cs.by_id(result["checks"], "pass:2")["camera.track"]["status"], "pass")

    def test_the_game_was_changed_in_the_usual_order(self):
        steps = [piece for _name, piece in self.RULES["steps"]]
        prologue = cs.FLIGHT_FILE_LINES[3]
        self.assertIn(self.RULES["prologue"], prologue)
        # A step's line that is not there leaves the check open and never fails it: a line can get lost.
        for index, piece in zip((0, 1, 2, 4), steps):
            with self.subTest(missing=piece):
                self.assertIn(piece, cs.FLIGHT_FILE_LINES[index])
                folder, _run = self.made(lines=self.lines(without=index))
                result = checks_api.run_checks(folder)
                boot = cs.by_id(result["checks"])["hook.boot"]
                self.assertEqual((boot["status"], boot["observed"]), ("unknown", ""))
                self.assertIn("runner.log holds no line of the flight file with '%s'" % piece, boot["evidence"])
                self.assertEqual(result["verdict"], "valid_with_warnings")
                self.assertIn("hook.boot", cs.by_id(result["checks"])["evidence.unknown"]["evidence"])
                self.assertEqual(boot["headline"], "rbench could not see in the run's files that the game was "
                                                   "changed in the usual order before the flight.")
        # The line about the game's opening is printed by a thread of its own: anywhere after the first step.
        for at in (1, 2, 3, 4):
            with self.subTest(prologue_at=at):
                found = self.checked(lines=self.lines(without=3, extra=[prologue], at=at))
                self.assertEqual(found["hook.boot"]["status"], "pass")
        for name, lines in (("missing", self.lines(without=3)),
                            ("before the first step", self.lines(without=3, extra=[prologue], at=0))):
            with self.subTest(prologue=name):
                boot = self.checked(lines=lines)["hook.boot"]
                self.assertEqual(boot["status"], "unknown")
                self.assertIn("with '%s' after its first step" % self.RULES["prologue"], boot["evidence"])
        swapped = self.lines(swap=(1, cs.FLIGHT_FILE_LINES[2]))
        swapped[2] = cs.FLIGHT_FILE_LINES[1]
        boot = self.checked(lines=swapped)["hook.boot"]
        self.assertEqual(boot["status"], "unknown")
        self.assertIn("not in the usual order (patching, boot, tick, flyover)", boot["evidence"])
        # While it waits for the player the file repeats one line: more lines of it change nothing.
        waiting = ["%s %s constructed=%d" % (self.RULES["marker"], self.RULES["waiting"], count) for count in range(3)]
        self.assertEqual(self.checked(lines=self.lines(extra=waiting, at=4))["hook.boot"]["status"], "pass")
        # Pieces count only on the file's own lines: a runner's line with the same words is not the file's.
        runner_lines = ["constructed runner line: %s" % piece for piece in steps]
        boot = self.checked(lines=self.lines(without=2, extra=runner_lines))["hook.boot"]
        self.assertEqual(boot["status"], "unknown")
        boot = self.checked(lines=[])["hook.boot"]
        self.assertEqual((boot["status"], boot["evidence"]), ("unknown", "runner.log holds no line of the flight file"))

    def test_a_refusal_of_the_flight_file_fails(self):
        self.assertEqual([piece for piece, _code, _sentence in self.RULES["refusals"]],
                         ["unexpected code", "never appeared in memory", "nothing patched", "no tick",
                          "prologue not refused", "cannot open scenario.jsonl"])
        for piece, _code, sentence in self.RULES["refusals"]:
            with self.subTest(refusal=piece):
                said = "%s constructed site: %s (constructed rest)" % (self.RULES["marker"], piece)
                folder, _run = self.made(lines=self.lines(extra=[said], at=1)[:2])
                result = checks_api.run_checks(folder)
                found = cs.by_id(result["checks"])
                boot = found["hook.boot"]
                self.assertEqual((boot["status"], boot["observed"], boot["evidence"]),
                                 ("fail", sentence, "runner.log: " + said))
                self.assertEqual(result["verdict"], "invalid")
                # The sentence rbench keeps for that refusal is told whole: what happened, then what to do.
                first, _, rest = sentence.partition(". ")
                self.assertEqual((boot["headline"], boot["advice"]), (first + ".", rest))
                self.assertTrue(boot["headline"].startswith("VIrage's flight file "), boot["headline"])
                # The log ends before the file would say that it records: that question stays open.
                self.assertEqual(found["hook.no_capture"]["status"], "unknown")
        # A refusal after a good start still fails, and the first piece of a line with two decides.
        late = "%s constructed: %s, %s" % (self.RULES["marker"], "unexpected code", "no tick")
        boot = self.checked(lines=self.lines(extra=[late]))["hook.boot"]
        self.assertEqual((boot["status"], boot["observed"]), ("fail", self.RULES["refusals"][0][2]))
        # The same words on a line of the runner are no refusal.
        boot = self.checked(lines=self.lines(extra=["constructed runner line: unexpected code, nothing patched"]))
        self.assertEqual(boot["hook.boot"]["status"], "pass")

    def test_how_the_flight_file_was_loaded(self):
        folder, run = self.made()
        staged = run["env"]["RBENCH_HOOK_DLL"]
        self.assertTrue(staged.endswith("\\virage\\virage.dll"), staged)
        # The run's files lie in another folder than the record names (a run folder that was moved or copied):
        # the proxy's line is compared with the path the run recorded, never with the folder being checked.
        self.assertNotIn(os.path.basename(self.root), staged)
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["hook.boot"]["status"], "pass")
        other, wanted = self.RULES["loaded_other_text"], self.RULES["loaded_text"]
        self.assertEqual((other, wanted), ("mapped-title call", "load-time thread"))
        cases = (
            # The runner called into the file: rbench asks for the other start and cannot judge this one.
            ({"loaded": other}, "unknown", "virage-loaded.txt says the runner called into the flight file "
                                           "(mapped-title call)"),
            ({"loaded": wanted + "\n" + other + "\n"}, "unknown", "the runner called into the flight file"),
            ({"loaded": "something else"}, "unknown", "virage-loaded.txt does not say how the flight file was started"),
            ({"loaded": False}, "unknown", "virage-loaded.txt cannot be read"),
            ({"loaded": wanted + "\r\n"}, "pass", "virage-loaded.txt: load-time thread"),
            ({"proxy": False}, "unknown", "proxy.log cannot be read"),
            ({"proxy": ["2000000040000 proxy: constructed line"]}, "unknown",
             "proxy.log does not say that the proxy loaded a file"),
            ({"proxy": cs.proxy_lines(staged, loaded=False)}, "unknown",
             "proxy.log does not say that Windows loaded the flight file"),
            ({"proxy": cs.proxy_lines("C:\\elsewhere\\virage.dll")}, "unknown",
             "proxy.log names another file than the run recorded"),
            # A file loaded first by another path does not count for the run's own, loaded later.
            ({"proxy": cs.proxy_lines("C:\\elsewhere\\virage.dll") + cs.proxy_lines(staged)}, "pass",
             "hook: loaded at"),
            ({"proxy": cs.proxy_lines(staged) + cs.proxy_lines("C:\\elsewhere\\virage.dll", loaded=False)}, "pass",
             "hook: loaded at"),
            # Windows may hand a path back in another spelling.
            ({"proxy": cs.proxy_lines(staged.upper().replace("\\", "/"))}, "pass", "hook: loaded at"),
            # A proxy from before the load-only mode finds no start function and leaves the file loaded.
            ({"proxy": cs.proxy_lines(staged, older=True)}, "pass", "proxy.log: hook: loaded at 0x7FFEB1830000;"),
            ({"change": lambda run: run["env"].pop("RBENCH_HOOK_DLL")}, "unknown",
             "run.json env does not name the file the proxy was to load"),
            ({"change": lambda run: run.pop("env")}, "unknown", "run.json env does not name the file"),
        )
        for options, status, words in cases:
            with self.subTest(options=sorted(options), words=words):
                boot = self.checked(**options)["hook.boot"]
                self.assertEqual(boot["status"], status)
                self.assertIn(words, boot["evidence"])
        # The proxy's log under the name the run gave it.
        folder, run = self.made(change=lambda run: run["env"].update(
            RBENCH_PROXY_LOG=cs.run_folder_of(run) + "\\proxy-2.log"))
        os.replace(os.path.join(folder, "proxy.log"), os.path.join(folder, "proxy-2.log"))
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["hook.boot"]["status"], "pass")
        # No log of the runner at all.
        folder, run = self.made()
        os.remove(os.path.join(folder, "runner.log"))
        found = cs.by_id(checks_api.run_checks(folder)["checks"])
        self.assertEqual((found["hook.boot"]["status"], found["hook.no_capture"]["status"]), ("unknown", "unknown"))
        self.assertIn("runner.log cannot be read", found["hook.boot"]["evidence"])
        self.assertIn("runner.log cannot be read", found["hook.no_capture"]["evidence"])

    def test_a_flight_file_version_this_rbench_has_no_table_for(self):
        for version in ("9.9.9", "practice", "", None, 7):
            with self.subTest(version=version):
                found = self.checked(change=lambda run: run["hook_pack"]["flight_file"].update(version=version))
                for check_id in ("hook.boot", "hook.no_capture"):
                    self.assertEqual((found[check_id]["status"], found[check_id]["observed"]), ("unknown", ""))
                    self.assertTrue(found[check_id]["evidence"].startswith(
                        "this rbench does not know that flight file version ("), found[check_id]["evidence"])
                self.assertIn("(%s)" % (version if isinstance(version, str) and version else "the run records none"),
                              found["hook.boot"]["evidence"])
                # What needs no table is still answered.
                self.assertEqual((found["save.none"]["status"], found["save.kind"]["status"]), ("pass", "pass"))
                self.assertEqual(found["hook.pack"]["status"], "pass")
        # A table that is there is used by its version, whatever this build pins.
        self.assertEqual(sorted(virage.START_RULES), [cs.FLIGHT_FILE_VERSION])
        # Without the block the record names no version either; a forbidden variable is seen all the same.
        found = self.checked(change=lambda run: (run["hook_pack"].pop("flight_file"),
                                                 run["env"].update(VIRAGE_SCOUT="1")))
        self.assertEqual((found["hook.boot"]["status"], found["hook.no_capture"]["status"]), ("unknown", "fail"))

    def test_nothing_recorded_inside_the_game(self):
        known = virage.unwanted(cs.FLIGHT_FILE_VERSION)
        self.assertEqual(known, {"pieces": ("frame capture on", "cannot create the frame file", "cannot open metrics",
                                            "scout:"), "files": ("presents.csv", "metrics")})
        for name in runners.FORBIDDEN_VARIABLES:
            with self.subTest(variable=name):
                folder, _run = self.made(change=lambda run: run["env"].update({name: "1"}))
                result = checks_api.run_checks(folder)
                capture = cs.by_id(result["checks"])["hook.no_capture"]
                self.assertEqual((capture["status"], capture["observed"]),
                                 ("fail", "set in the run's environment: %s" % name))
                self.assertEqual(result["verdict"], "invalid")
                # The words for a person name no variable.
                self.assertNotIn(name, capture["headline"] + capture["advice"])
                self.assertTrue(capture["headline"].startswith("Something recorded or counted inside the game"))
        for piece in known["pieces"]:
            with self.subTest(piece=piece):
                said = "%s constructed %s (constructed rest)" % (self.RULES["marker"], piece)
                capture = self.checked(lines=self.lines(extra=[said]))["hook.no_capture"]
                self.assertEqual((capture["status"], capture["observed"]), ("fail", "the flight file said: " + said))
                # The same words on a line of the runner are not the file's.
                capture = self.checked(lines=self.lines(extra=["constructed runner line: " + piece]))
                self.assertEqual(capture["hook.no_capture"]["status"], "pass")
        for name in known["files"]:
            for as_folder in (False, True):
                with self.subTest(file=name, folder=as_folder):
                    folder, _run = self.made()
                    path = os.path.join(folder, name)
                    if as_folder:
                        os.makedirs(path)
                    else:
                        with open(path, "w", encoding="ascii") as handle:
                            handle.write("constructed\n")
                    capture = cs.by_id(checks_api.run_checks(folder)["checks"])["hook.no_capture"]
                    self.assertEqual((capture["status"], capture["observed"]), ("fail", "in the run folder: " + name))
        # rbench's own frame file from PresentMon is none of them.
        folder, run = self.made()
        with open(os.path.join(folder, run["capture"]["csv"]), "w", encoding="ascii") as handle:
            handle.write("Application,ProcessID\n")
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["hook.no_capture"]["status"], "pass")
        # All three kinds of evidence at once are told together.
        folder, _run = self.made(change=lambda run: run["env"].update(BENCHMARK_FRAME_FILE="x"),
                                 lines=self.lines(extra=["%s %s" % (self.RULES["marker"], known["pieces"][0])]))
        os.makedirs(os.path.join(folder, "metrics"))
        capture = cs.by_id(checks_api.run_checks(folder)["checks"])["hook.no_capture"]
        self.assertEqual(capture["observed"], "set in the run's environment: BENCHMARK_FRAME_FILE; the flight file "
                                              "said: virage: frame capture on; in the run folder: metrics")
        # No pass without evidence: no environment recorded, or a log that ends before the game was changed.
        for name, options, words in (
                ("no env", {"change": lambda run: run.update(env={})}, "run.json records no environment"),
                ("an early end", {"lines": self.lines()[:2]}, "runner.log does not reach the point where the flight "
                                                              "file would say that it records")):
            with self.subTest(case=name):
                capture = self.checked(**options)["hook.no_capture"]
                self.assertEqual((capture["status"], capture["evidence"]), ("unknown", words))
                self.assertEqual(capture["headline"], "rbench could not tell from the run's files whether something "
                                                      "recorded inside the game.")

    def slot(self, folder, name):
        """A container folder in the run's data folder, beside the settings profile container."""
        path = os.path.join(folder, "data", "7952987A", *cs.CONTAINER.split("/")[:-1], name, "v1")
        os.makedirs(path)
        with open(os.path.join(path, "0"), "wb") as handle:
            handle.write(b"constructed")

    def test_no_save_before_the_start_and_none_after_the_run(self):
        # A save found before the start: the game could load it, so this cannot be a new game.
        folder, _run = self.made(change=lambda run: run["save"].update(slots_before=["SARC0000~0123456789abcdef"]))
        result = checks_api.run_checks(folder)
        none = cs.by_id(result["checks"])["save.none"]
        self.assertEqual((none["status"], none["observed"], none["evidence"]),
                         ("fail", "before the start: SARC0000~0123456789abcdef", "run.json save.slots_before"))
        self.assertEqual(result["verdict"], "invalid")
        self.assertEqual((none["headline"], none["advice"]),
                         ("A save was in the game's data folder before the start, so this run could not start as a "
                          "new game.", "Run again."))
        # A save slot that is there after the run: the game wrote it. The flight was over, so it only warns.
        folder, _run = self.made()
        self.slot(folder, "SARC0003~0123456789abcdef")
        result = checks_api.run_checks(folder)
        none = cs.by_id(result["checks"])["save.none"]
        self.assertEqual((none["status"], none["observed"]), ("warn", "after the run: SARC0003~0123456789abcdef"))
        self.assertEqual(self.odd(result), {("save.none", "run"): "warn"})
        self.assertEqual(result["verdict"], "valid_with_warnings")
        self.assertIn("The result stands.", none["advice"])
        # Only save slots count: the player's record and the settings profile container are no save.
        folder, _run = self.made()
        self.slot(folder, "Player~0123456789abcdef")
        self.slot(folder, "SARC00~0123456789abcdef")
        self.assertTrue(os.path.isdir(os.path.join(folder, "data", "7952987A", *cs.CONTAINER.split("/"))))
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["save.none"]["status"], "pass")
        # Before decides: a record that lists a save fails even when the folder is clean now, or gone.
        folder, _run = self.made(change=lambda run: run["save"].update(slots_before=["SARC0000~0123456789abcdef"]))
        shutil.rmtree(os.path.join(folder, "data"))
        self.assertEqual(cs.by_id(checks_api.run_checks(folder)["checks"])["save.none"]["status"], "fail")
        for name, change, gone, words in (
                ("no list", lambda run: run["save"].pop("slots_before"), False,
                 "run.json does not record which saves the data folder held before the start"),
                ("not a list", lambda run: run["save"].update(slots_before=None), False,
                 "run.json does not record which saves"),
                ("no data folder", None, True, "the run's data folder is no longer there")):
            with self.subTest(case=name):
                folder, _run = self.made(change=change)
                if gone:
                    shutil.rmtree(os.path.join(folder, "data"))
                none = cs.by_id(checks_api.run_checks(folder)["checks"])["save.none"]
                self.assertEqual((none["status"], none["observed"]), ("unknown", ""))
                self.assertIn(words, none["evidence"])
                self.assertEqual(none["headline"], "rbench could not check that the game's data folder held no save.")

    def test_the_save_and_the_flight_file_of_the_record(self):
        digest = cs.FLIGHT_FILE_SHA256
        other = digest[::-1]
        self.assertNotEqual(other, digest)
        # A new-game record that holds a save's hash all the same contradicts itself: left open, never passed.
        for change in (lambda run: run["save"].update(sha256="5a7e00000001"),
                       lambda run: run["vendor"].update(save_sha256="5a7e00000001")):
            kind = self.checked(change=change)["save.kind"]
            self.assertEqual((kind["status"], kind["expected"], kind["evidence"]),
                             ("unknown", "no save: the flight file starts a new game",
                              "run.json says the run started a new game and records the hash of a save"))
            self.assertEqual(kind["headline"], "This run says it started a new game, but it also records a save.")

        def flight(**values):
            return lambda run: run["hook_pack"]["flight_file"].update(values)

        # The run's copy against the pin the run itself recorded, whatever this rbench pins today.
        pack = self.checked(change=flight(pinned_sha256=other))["hook.pack"]
        self.assertEqual((pack["status"], pack["observed"]),
                         ("fail", "VIrage 0.7.3, file %s, pinned %s" % (digest[:12], other[:12])))
        self.assertEqual((pack["headline"], pack["advice"]),
                         ("The flight file in this run was not the VIrage file rbench pins.",
                          "Download VIrage's flight file again (run: rbench-cli virage install), then run again."))
        self.assertEqual(self.checked(change=flight(pinned_sha256=digest.upper()))["hook.pack"]["status"], "pass")
        for values, words in (({"sha256": None}, "the run's copy of the flight file"),
                              ({"pinned_sha256": None}, "the pinned flight file"),
                              ({"sha256": None, "pinned_sha256": None}, "the run's copy of the flight file")):
            pack = self.checked(change=flight(**values))["hook.pack"]
            self.assertEqual((pack["status"], pack["evidence"]), ("unknown", "run.json records no hash of " + words))
            self.assertEqual(pack["headline"], "This run does not record which flight file it used.")
        # The copy stays in the run folder: when it is there it must still be the file the run hashed.
        folder, _run = self.made()
        staged = os.path.join(folder, virage.STAGED_FOLDER, virage.STAGED_NAME)
        with open(staged, "ab") as handle:
            handle.write(b"changed")
        pack = cs.by_id(checks_api.run_checks(folder)["checks"])["hook.pack"]
        self.assertEqual(pack["status"], "fail")
        self.assertIn("the copy in the run folder is now ", pack["observed"])
        self.assertEqual(pack["evidence"], "virage\\virage.dll has another hash than run.json records")
        os.remove(staged)
        pack = cs.by_id(checks_api.run_checks(folder)["checks"])["hook.pack"]
        self.assertEqual((pack["status"], pack["evidence"]), ("pass", "run.json hook_pack.flight_file"))
        # A practice run stages no file: said in its own words, with or without the other marks of a fake run.
        for more in (lambda run: None, lambda run: (run["flags"].append("fake"),
                                                    run["capture"].update(backend="fake"))):
            folder, _run = self.made(change=lambda run: (cs.new_game_record(run, practice=True), more(run)))
            pack = cs.by_id(checks_api.run_checks(folder)["checks"])["hook.pack"]
            self.assertEqual((pack["status"], pack["expected"], pack["observed"], pack["evidence"]),
                             ("warn", plainwords.FLIGHT_FILE_WANT, "none (fake run)",
                              "a fake run stages no flight file"))
            self.assertEqual((pack["headline"], pack["advice"]),
                             ("This practice run staged no flight file. Nothing was measured.", ""))

    def test_a_missing_profile_container_is_told_without_a_setup_screen(self):
        missing = {"in_place": False, "reason": "no settings profile container is active"}
        found = self.checked(change=lambda run: run.update(profile_container=dict(missing)))
        container = found["title.profile_container"]
        self.assertEqual(container["status"], "warn")
        self.assertEqual(container["evidence"], "no settings profile container is active: without it the title's "
                                                "profile options (camera, controls, display) are a fresh profile's, "
                                                "not the ones the other runs have")


class SmokeRuns(unittest.TestCase):
    """The live smoke runs of 2026-12-14, rebuilt from their fixtures, with the real route."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-smoke-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def run_smoke(self, runner, preset=None):
        folder = os.path.join(self.root, cs.SMOKE[runner]["id"])
        os.makedirs(folder)
        cs.make_smoke_run(folder, runner)
        if preset is None:
            return checks_api.run_checks(folder)
        with mock.patch.object(presets, "load_preset", return_value=preset):
            return checks_api.run_checks(folder)

    @staticmethod
    def not_passed(result):
        return {(item["id"], item["scope"]): item["status"] for item in result["checks"]
                if item["status"] != "pass" and not item["id"].startswith(("capture.", "cap.", "evidence."))}

    def test_against_preset_a(self):
        for runner in ("alder", "birch", "spruce"):
            with self.subTest(runner=runner):
                result = self.run_smoke(runner)
                # The smoke runs had no settings profile container and none of the six title pins: two of the
                # logs name the title's values only of the options the runner put in, spruce's all of them. They
                # predate the display state in run.json.
                expected = {("conditions.settings", "run"): "fail", ("title.profile_container", "run"): "warn",
                            ("run.display", "run"): "unknown", **UNDECIDED}
                if runner == "spruce":
                    expected.update({("clean.pipelines", "pass:1"): "fail", ("clean.hitches", "pass:1"): "warn"})
                else:
                    expected[("title.settings", "run")] = "unknown"
                self.assertEqual(self.not_passed(result), expected)
                self.assertEqual(result["verdict"], "invalid")
                capture = {item["id"]: item["status"] for item in result["checks"] if item["id"].startswith("cap")}
                self.assertEqual(set(capture.values()), {"unknown"})

    def test_the_advice_kept_with_a_run_fits_its_warm_lap(self):
        # This run built shaders in its measured lap. checks.json keeps the advice, and the report takes it from there.
        folder = os.path.join(self.root, "warm")
        os.makedirs(folder)
        run = cs.make_smoke_run(folder, "spruce")
        both = "Switch on the warm lap, or run again now that the shaders are built."
        for route, advice in (({"warm_lap": False}, both), ({"warm_lap": True}, plainwords.WARM_LAP_WAS_ON),
                              ({}, plainwords.WARM_LAP_WAS_ON), (None, plainwords.WARM_LAP_WAS_ON)):
            with self.subTest(route=route):
                cs.write_json(os.path.join(folder, "run.json"), dict(run, route=route))
                checks_api.run_checks(folder)
                with open(os.path.join(folder, "checks.json"), encoding="utf-8") as handle:
                    kept = cs.by_id(json.load(handle)["checks"], "pass:1")["clean.pipelines"]
                self.assertEqual((kept["status"], kept["advice"]), ("fail", advice))

    def test_with_the_settings_the_smoke_runs_had(self):
        for runner in ("alder", "birch"):
            with self.subTest(runner=runner):
                result = self.run_smoke(runner, cs.smoke_preset())
                self.assertEqual(self.not_passed(result), {("title.profile_container", "run"): "warn",
                                                           ("run.display", "run"): "unknown", **UNDECIDED})
                self.assertEqual(result["verdict"], "valid_with_warnings")
                camera = cs.by_id(result["checks"], "pass:1")
                self.assertEqual(camera["camera.track"]["status"], "pass")
                self.assertEqual(camera["camera.timing"]["status"], "pass")

    def test_title_settings_named_by_the_preset(self):
        preset = cs.smoke_preset()
        preset["expect"]["title_settings"] = {"grass_lod": "1", "vehicle_hd_count": 2, "manual_mip_bias": "0"}
        result = self.run_smoke("spruce", preset)
        found = cs.by_id(result["checks"])
        self.assertEqual(found["title.settings"]["status"], "pass", found["title.settings"])
        self.assertTrue(result["title_settings"]["logged_own_complete"])
        preset["expect"]["title_settings"] = {"grass_lod": "0.8"}
        found = cs.by_id(self.run_smoke("birch", preset)["checks"])
        self.assertEqual(found["title.settings"]["status"], "unknown")
        self.assertIn("only of the options it puts in", found["title.settings"]["evidence"])
        shutil.rmtree(os.path.join(self.root, cs.SMOKE["spruce"]["id"]))
        found = cs.by_id(self.run_smoke("spruce", preset)["checks"])
        self.assertEqual(found["title.settings"]["status"], "fail")
        self.assertEqual(found["title.settings"]["observed"][:24], "grass_lod=1, not 0.8 (ru")

    def test_title_settings_from_settings_xml(self):
        preset = cs.smoke_preset()
        preset["expect"]["title_settings"] = {"advancedGraphics/grassLod": "1.0"}
        folder = os.path.join(self.root, cs.SMOKE["alder"]["id"])
        os.makedirs(os.path.dirname(gamesettings.xml_path(folder)))
        cs.make_smoke_run(folder, "alder")
        with open(gamesettings.xml_path(folder), "w", encoding="utf-8") as handle:
            handle.write("<c><advancedGraphics><grassLod value=\"0.800000\" /></advancedGraphics></c>")
        with mock.patch.object(presets, "load_preset", return_value=preset):
            result = checks_api.run_checks(folder)
        found = cs.by_id(result["checks"])
        self.assertEqual(found["title.settings"]["status"], "fail")
        self.assertEqual(result["title_settings"]["xml"], {"advancedGraphics/grassLod": "0.800000"})


class Verdict(unittest.TestCase):

    def test_classes(self):
        self.assertEqual(checks_api.verdict_of([{"status": "pass"}]), "valid")
        self.assertEqual(checks_api.verdict_of([{"status": "pass"}, {"status": "warn"}]), "valid_with_warnings")
        self.assertEqual(checks_api.verdict_of([{"status": "warn"}, {"status": "fail"}]), "invalid")
        self.assertEqual(checks_api.verdict_of([{"status": "unknown"}]), "valid")


class Weather(unittest.TestCase):
    def test_weather_that_changes_is_a_warning_and_silence_is_no_check(self):
        import tempfile
        names = [("phase", "flight"), ("checkpoint", "quarter"), ("finish", "flyover")]
        for hashes, wanted in (((5, 5, 5), "pass"), ((5, 5, 6), "warn"), ((5, 0, 0), None), ((0, 0, 0), None)):
            with self.subTest(hashes=hashes), tempfile.TemporaryDirectory() as root:
                with open(os.path.join(root, "scenario.jsonl"), "w", encoding="utf-8") as handle:
                    for (event, name), value in zip(names, hashes):
                        handle.write(json.dumps({"event": event, "name": name, "weather_hash": value}) + "\n")
                found = checks_api._weather_entries(root)
                self.assertEqual([item["status"] for item in found], [wanted] if wanted else [])
                run = {"weather": {"variables": {"LARP_WEATHER_FIX": "0"}}}
                for item in checks_api._weather_entries(root, run):
                    self.assertIn("set by rbench: LARP_WEATHER_FIX=0", item["evidence"])


if __name__ == "__main__":
    unittest.main()
