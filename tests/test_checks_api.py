import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import shutil
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks_support as cs  # noqa: E402
from rbench import checks_api, display, gamesettings, presets  # noqa: E402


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

    def test_all_pass(self):
        for runner in ("vodka", "kovak", "yotikz"):
            with self.subTest(runner=runner):
                folder = self.folder(runner)
                cs.make_run(folder, runner, "a")
                result = checks_api.run_checks(folder)
                self.assertEqual(self.odd(result), {})
                self.assertEqual(result["verdict"], "valid")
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
        cs.make_run(folder, "kovak", "b")
        result = checks_api.run_checks(folder)
        self.assertEqual(self.odd(result), {("conditions.render_size", "run"): "unknown",
                                            ("evidence.unknown", "run"): "warn"})
        self.assertEqual(result["verdict"], "valid_with_warnings")

    def test_one_fail(self):
        folder = self.folder()
        log = cs.fixture_text("vodka-preset-a.log").replace("render=2560x1440 output=3840x2160",
                                                             "render=1920x1080 output=3840x2160")
        cs.make_run(folder, "vodka", "a", log=log)
        result = checks_api.run_checks(folder)
        self.assertEqual(self.odd(result), {("conditions.render_size", "run"): "fail"})
        self.assertEqual(result["verdict"], "invalid")

    def test_missing_evidence_is_unknown(self):
        folder = self.folder()
        cs.make_run(folder, "yotikz", "a", log=False, results=False, cameras=False)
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
        cs.make_run(folder, "vodka", "a")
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
        run = cs.make_run(folder, "vodka", "a")
        results = cs.results_record(run, share=0.2)
        results["capture_health"]["swap_chains"] = 2
        cs.write_json(os.path.join(folder, "results.json"), results)
        run["capture"]["events_lost"] = 12
        run["flags"] = ["not_quiet"]
        cs.write_json(os.path.join(folder, "run.json"), run)
        result = checks_api.run_checks(folder)
        self.assertEqual(self.odd(result), {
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
        run = cs.make_run(folder, "vodka", "a")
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
        run = cs.make_run(folder, "vodka", "a")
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
        run = cs.make_run(folder, "vodka", "a")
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
        cs.make_run(folder, "kovak", "a")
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
        run = cs.make_run(folder, "vodka", "a")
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

    def test_a_warm_lap_camera_failure_only_warns(self):
        folder = self.folder()
        passes = cs.default_passes()
        passes[0]["measured"] = False
        cs.make_run(folder, "vodka", "a", passes=passes)
        zone = self.route["zones"][0]
        cs.write_camera_csv(os.path.join(folder, "p1-flight-camera.csv"),
                            cs.camera_rows(zone, offset=(0.0, 0.0, 3.0), offset_between=(10.0, 20.0)))
        result = checks_api.run_checks(folder)
        track = cs.by_id(result["checks"], "pass:1")["camera.track"]
        self.assertEqual(track["status"], "warn")
        self.assertIn("warm lap", track["evidence"])
        self.assertNotIn("clean.pipelines", cs.statuses(result["checks"], "pass:1"))


class KelvaroqRuns(RunFolder):

    def test_standard_run(self):
        folder = self.folder()
        cs.make_kelvaroq_run(folder, "b", engine_log=cs.fixture_text("kelvaroq-0.3.1-standard-engine.log"))
        result = checks_api.run_checks(folder)
        # Kelvaroq's engine makes the title's temporal AA 1 where the title asks 2 (review finding F6).
        self.assertEqual(self.odd(result), {("conditions.render_size", "run"): "unknown",
                                            ("title.temporal_aa", "run"): "warn",
                                            ("evidence.unknown", "run"): "warn"})
        self.assertEqual(result["verdict"], "valid_with_warnings")
        self.assertIn("pass:1", set(item["scope"] for item in result["checks"] if item["id"] == "camera.track"))
        self.assertEqual(cs.by_id(result["checks"])["run.kelvaroq_own_status"]["status"], "pass")
        taa = result["title_settings"]["temporal_aa"]
        self.assertEqual((taa["value"], taa["requested"], taa["source"]), ("1", "2", "kelvaroq\\session.log"))

    def test_a_game_kelvaroq_itself_failed_is_invalid(self):
        # Review finding F4: every flight finished, but Kelvaroq failed the game (a freeze).
        folder = self.folder()
        cs.make_kelvaroq_run(folder, "b")
        cs.write_json(os.path.join(folder, "kelvaroq", "results.json"),
                      {"format": "kelvaroq-virage-results", "version": 2, "status": "failed",
                       "failure": {"kind": "freeze", "detail": "picture frozen 6 s"}, "observed": {}})
        result = checks_api.run_checks(folder)
        own = cs.by_id(result["checks"])["run.kelvaroq_own_status"]
        self.assertEqual(own["status"], "fail")
        self.assertIn("freeze", own["observed"])
        self.assertEqual(result["verdict"], "invalid")

    def test_generated_frames_make_it_invalid(self):
        folder = self.folder()
        cs.make_kelvaroq_run(folder, "b", generated=10)
        result = checks_api.run_checks(folder)
        self.assertEqual(cs.by_id(result["checks"])["conditions.frame_generation"]["status"], "fail")
        self.assertEqual(result["verdict"], "invalid")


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
        for runner in ("vodka", "kovak", "yotikz"):
            with self.subTest(runner=runner):
                result = self.run_smoke(runner)
                # The smoke runs had no settings profile container and none of the six title pins: vodka and
                # Kovak log the title's values only of the options they put in, yotikz all of them. They predate
                # the display state in run.json.
                expected = {("conditions.settings", "run"): "fail", ("title.profile_container", "run"): "warn",
                            ("run.display", "run"): "unknown"}
                if runner == "yotikz":
                    expected.update({("clean.pipelines", "pass:1"): "fail", ("clean.hitches", "pass:1"): "warn"})
                else:
                    expected[("title.settings", "run")] = "unknown"
                self.assertEqual(self.not_passed(result), expected)
                self.assertEqual(result["verdict"], "invalid")
                capture = {item["id"]: item["status"] for item in result["checks"] if item["id"].startswith("cap")}
                self.assertEqual(set(capture.values()), {"unknown"})

    def test_with_the_settings_the_smoke_runs_had(self):
        for runner in ("vodka", "kovak"):
            with self.subTest(runner=runner):
                result = self.run_smoke(runner, cs.smoke_preset())
                self.assertEqual(self.not_passed(result), {("title.profile_container", "run"): "warn",
                                                           ("run.display", "run"): "unknown"})
                self.assertEqual(result["verdict"], "valid_with_warnings")
                camera = cs.by_id(result["checks"], "pass:1")
                self.assertEqual(camera["camera.track"]["status"], "pass")
                self.assertEqual(camera["camera.timing"]["status"], "pass")

    def test_title_settings_named_by_the_preset(self):
        preset = cs.smoke_preset()
        preset["expect"]["title_settings"] = {"grass_lod": "1", "vehicle_hd_count": 2, "manual_mip_bias": "0"}
        result = self.run_smoke("yotikz", preset)
        found = cs.by_id(result["checks"])
        self.assertEqual(found["title.settings"]["status"], "pass", found["title.settings"])
        self.assertTrue(result["title_settings"]["logged_own_complete"])
        preset["expect"]["title_settings"] = {"grass_lod": "0.8"}
        found = cs.by_id(self.run_smoke("kovak", preset)["checks"])
        self.assertEqual(found["title.settings"]["status"], "unknown")
        self.assertIn("only of the options it puts in", found["title.settings"]["evidence"])
        shutil.rmtree(os.path.join(self.root, cs.SMOKE["yotikz"]["id"]))
        found = cs.by_id(self.run_smoke("yotikz", preset)["checks"])
        self.assertEqual(found["title.settings"]["status"], "fail")
        self.assertEqual(found["title.settings"]["observed"][:24], "grass_lod=1, not 0.8 (ru")

    def test_title_settings_from_settings_xml(self):
        preset = cs.smoke_preset()
        preset["expect"]["title_settings"] = {"advancedGraphics/grassLod": "1.0"}
        folder = os.path.join(self.root, cs.SMOKE["vodka"]["id"])
        os.makedirs(os.path.dirname(gamesettings.xml_path(folder)))
        cs.make_smoke_run(folder, "vodka")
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


if __name__ == "__main__":
    unittest.main()
