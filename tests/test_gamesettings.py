# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks_support as cs  # noqa: E402
from rbench import gamesettings, logcheck  # noqa: E402



def smoke_runs_folder():
    """The live smoke runs under the configured work folder; only with RBENCH_REAL_DATA=1 (opt-in to this PC's
    data), else "" and the test that reads them skips."""
    if os.environ.get("RBENCH_REAL_DATA") != "1":
        return ""
    try:
        from rbench.config import load_config
        return os.path.join(load_config()["work_dir"], "smoke", "runs")
    except Exception:
        return ""


SMOKE_RUNS = smoke_runs_folder()

# CONSTRUCTED in the format of the title's storage\settings\settings.xml (a fresh Series X profile of the
# smoke runs), shortened to the fields the tests need.
XML = """<?xml version="1.0" encoding="UTF-8"?>

<rage__fwSystemSettingsCollection>
  <versionMajor value="6" />
  <versionMinor value="0" />
  <graphics>
    <versionMajor value="6" />
    <gamma value="%(gamma)s" />
    <fsrQuality value="2" />
  </graphics>
  <advancedGraphics>
    <versionMajor value="6" />
    <grassLod value="%(grass)s" />
    <shadowAlphaTintedShadows value="true" />
    <vehicleHDCount value="2" />
    <manualMipBias value="0.000000" />
  </advancedGraphics>
  <video>
    <uiResolution>
      <width value="0" />
      <height value="0" />
    </uiResolution>
    <refreshRate>
      <numerator value="60" />
      <denominator value="1" />
    </refreshRate>
    <resolutionFullscreen>
      <width value="3840" />
      <height value="2160" />
    </resolutionFullscreen>
    <frameRateLimit value="60" />
  </video>
  <videoCardDescription>Xbox Series X</videoCardDescription>
  <ai>
    <versionMajor value="6" />
  </ai>
</rage__fwSystemSettingsCollection>
"""


def xml_text(gamma="23", grass="1.000000"):
    return XML % {"gamma": gamma, "grass": grass}


class SettingsXml(unittest.TestCase):

    def test_fields_by_path(self):
        fields = gamesettings.parse_settings_xml(xml_text().encode("utf-8"))
        self.assertEqual(fields["graphics/gamma"], "23")
        self.assertEqual(fields["advancedGraphics/grassLod"], "1.000000")
        self.assertEqual(fields["video/resolutionFullscreen"], "3840x2160")
        self.assertEqual(fields["video/uiResolution"], "0x0")
        self.assertEqual(fields["video/refreshRate"], "60/1")
        self.assertEqual(fields["videoCardDescription"], "Xbox Series X")
        self.assertFalse([name for name in fields if "version" in name])
        self.assertNotIn("ai", fields)

    def test_damaged_files(self):
        with self.assertRaises(gamesettings.GameSettingsError):
            gamesettings.parse_settings_xml(b"<rage__fwSystemSettingsCollection><graphics>")
        with self.assertRaises(gamesettings.GameSettingsError):
            gamesettings.parse_settings_xml(b"<empty />")

    def test_the_smoke_runs_differ_only_in_gamma(self):
        # Opt-in (RBENCH_REAL_DATA=1): the three smoke runs of this PC's work folder, one per runner, oldest first.
        if not SMOKE_RUNS or not os.path.isdir(SMOKE_RUNS):
            self.skipTest("this PC's smoke runs are read only with RBENCH_REAL_DATA=1")
        names = []
        for runner in ("vodka", "kovak", "yotikz"):
            found = sorted(name for name in os.listdir(SMOKE_RUNS) if name.endswith("-" + runner))
            names.append(found[0] if found else runner)
        paths = [os.path.join(SMOKE_RUNS, name, *gamesettings.XML_PARTS) for name in names]
        if not all(os.path.isfile(path) for path in paths):
            self.skipTest("the smoke runs are not on this PC")
        gammas = [gamesettings.read_settings_xml(path)["graphics/gamma"] for path in paths]
        self.assertEqual(gammas, ["23", "15", "19"])
        records = {name: {"xml": gamesettings.read_settings_xml(path)} for name, path in zip(names, paths)}
        rows = gamesettings.differences(records)
        self.assertEqual([row["field"] for row in rows], ["graphics/gamma"])


class LoggedValues(unittest.TestCase):

    def test_yotikz_lists_every_option(self):
        logged = gamesettings.logged_values(cs.fixture_bytes("yotikz-2.7-smoke.log"))
        self.assertTrue(logged["own_complete"])
        self.assertEqual(len(logged["own"]), 90)
        self.assertEqual(logged["own"]["grass_lod"], "1")
        self.assertEqual(logged["own"]["vehicle_hd_count"], "2")
        self.assertEqual(logged["own"]["manual_mip_bias"], "0")
        self.assertEqual(logged["own"]["frame_rate"], "30")
        self.assertEqual(logged["put_in"], {"resolution": "3840x2160", "frame_rate": "60"})
        self.assertEqual(gamesettings.effective(logged)["frame_rate"], "60")
        self.assertEqual(len(logged["lines"]), 13)

    def test_vodka_and_kovak_name_only_what_they_put_in(self):
        for name in ("vodka-0.7.4-smoke.log", "kovak-1.1.0-smoke.log"):
            logged = gamesettings.logged_values(cs.fixture_text(name))
            self.assertFalse(logged["own_complete"])
            self.assertEqual(logged["own"], {"resolution": "3840x2160", "frame_rate": "30"})
            self.assertEqual(logged["put_in"], {"resolution": "3840x2160", "frame_rate": "60"})

    def test_other_forms_of_the_lines(self):
        text = "\n".join([
            "frame rate     the title's settings held a cap of 30 frames a second: made 60 (LARP_FRAME_RATE)",
            "settings       the title's first settings apply: ours put in: upscaler_mode ultra performance "
            "(the title's quality), draw_scale 100%",
        ])
        logged = gamesettings.logged_values(text)
        self.assertEqual(logged["own"], {"frame_rate": "30", "upscaler_mode": "quality"})
        self.assertEqual(logged["put_in"], {"frame_rate": "60", "upscaler_mode": "ultra performance",
                                            "draw_scale": "100%"})
        logged = gamesettings.logged_values("settings       the title's first settings apply: nothing of ours in it")
        self.assertEqual((logged["own"], logged["put_in"], len(logged["lines"])), ({}, {}, 1))

    def test_a_log_parsed_once_can_be_given(self):
        log = logcheck.parse_log(cs.fixture_bytes("kovak-1.1.0-smoke.log"))
        self.assertEqual(gamesettings.logged_values(log)["put_in"]["frame_rate"], "60")


class Matching(unittest.TestCase):

    def test_names_and_values(self):
        self.assertEqual(gamesettings.normal_key("advancedGraphics/grassLod"), gamesettings.normal_key("grass_lod"))
        self.assertEqual(gamesettings.normal_key("advancedGraphics/texLodScale_Mat_High"),
                         gamesettings.normal_key("tex_lod_scale_mat_high"))
        self.assertEqual(gamesettings.normal_key("advancedGraphics/vehicleHDCount"),
                         gamesettings.normal_key("vehicle_hd_count"))
        self.assertTrue(gamesettings.same_value("1.000000", "1"))
        self.assertTrue(gamesettings.same_value("true", "on"))
        self.assertTrue(gamesettings.same_value(False, "off"))
        self.assertFalse(gamesettings.same_value("0.800000", "1"))
        self.assertFalse(gamesettings.same_value("high", "medium"))

    def test_find_and_check(self):
        record = {"xml": gamesettings.parse_settings_xml(xml_text(grass="0.800000")), "xml_file": "settings.xml",
                  "logged": gamesettings.logged_values(cs.fixture_bytes("yotikz-2.7-smoke.log"))}
        self.assertEqual(gamesettings.find_value(record, "advancedGraphics/grassLod")[0], "0.800000")
        self.assertEqual(gamesettings.find_value(record, "grass_lod")[0], "1")
        self.assertIsNone(gamesettings.find_value(record, "advancedGraphics/nothing")[0])
        status, _observed, evidence = gamesettings.check_expected(
            record, {"advancedGraphics/vehicleHDCount": 2, "frame_rate": 60})
        self.assertEqual(status, "pass", evidence)
        status, observed, _evidence = gamesettings.check_expected(record, {"advancedGraphics/grassLod": "1.0"})
        self.assertEqual(status, "fail")
        self.assertIn("advancedGraphics/grassLod=0.800000, not 1.0", observed)
        status, _observed, evidence = gamesettings.check_expected(record, {"advancedGraphics/lodScale": "1"})
        self.assertEqual(status, "unknown")
        self.assertIn("has no field", evidence)

    def test_vodka_without_settings_xml_cannot_tell(self):
        record = {"xml": None, "xml_problem": "settings.xml does not exist", "logged":
                  gamesettings.logged_values(cs.fixture_bytes("vodka-0.7.4-smoke.log"))}
        value, why = gamesettings.find_value(record, "grass_lod")
        self.assertIsNone(value)
        self.assertIn("only of the options it puts in", why)
        self.assertIn("does not exist", why)
        self.assertEqual(gamesettings.find_value(record, "frame_rate")[0], "60")
        xml_only = {"xml": gamesettings.parse_settings_xml(xml_text()), "logged": None}
        self.assertEqual(gamesettings.find_value(xml_only, "vehicle_hd_count")[0], "2")


class RunFolders(unittest.TestCase):

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-gs-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def smoke_folder(self, runner, xml=None):
        folder = os.path.join(self.root, cs.SMOKE[runner]["id"])
        os.makedirs(folder)
        cs.make_smoke_run(folder, runner)
        if xml is not None:
            path = gamesettings.xml_path(folder, runner)
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(xml)
        return folder

    def test_run_record(self):
        folder = self.smoke_folder("yotikz", xml_text(gamma="19"))
        record = gamesettings.run_record(folder)
        self.assertEqual(record["runner"], "yotikz")
        self.assertEqual(record["xml"]["graphics/gamma"], "19")
        self.assertTrue(record["logged"]["own_complete"])
        summary = gamesettings.summary(record)
        self.assertEqual(summary["xml_file"], os.path.join(*gamesettings.XML_PARTS))
        self.assertEqual(len(summary["logged_own"]), 90)

    def test_no_settings_file_and_no_log(self):
        folder = os.path.join(self.root, "empty")
        os.makedirs(folder)
        record = gamesettings.run_record(folder, "vodka")
        self.assertIsNone(record["xml"])
        self.assertIn("does not exist", record["xml_problem"])
        self.assertIn("cannot be read", record["log_problem"])
        kelvaroq = gamesettings.run_record(folder, "kelvaroq")
        self.assertIn(os.path.join("kelvaroq", "data"), kelvaroq["xml_problem"])

    def test_compare_runs(self):
        folders = [self.smoke_folder("vodka", xml_text(gamma="23")), self.smoke_folder("kovak", xml_text(gamma="15")),
                   self.smoke_folder("yotikz", xml_text(gamma="19", grass="0.800000"))]
        result = gamesettings.compare_runs(folders)
        fields = [(row["source"], row["field"]) for row in result["rows"]]
        self.assertEqual(fields, [("settings.xml", "graphics/gamma"), ("settings.xml", "advancedGraphics/grassLod")])
        self.assertEqual(result["nothing_from"], {})
        text = gamesettings.markdown(result)
        self.assertIn("| settings.xml | advancedGraphics/grassLod | 1.000000 | 1.000000 | 0.800000 |", text)

    def test_log_values_are_compared_where_two_runs_show_them(self):
        records = {"vodka": {"logged": {"own": {"frame_rate": "30"}, "put_in": {"frame_rate": "60"}}},
                   "yotikz": {"logged": {"own": {"frame_rate": "30", "grass_lod": "1"}, "put_in": {"frame_rate": "40"}}},
                   "kovak": {"logged_own": {"frame_rate": "30"}, "logged_put_in": {"frame_rate": "60"}}}
        rows = gamesettings.differences(records)
        self.assertEqual(rows, [{"source": "log", "field": "frame_rate",
                                 "values": {"vodka": "60", "yotikz": "40", "kovak": "60"}}])

    def test_a_run_with_nothing(self):
        folder = os.path.join(self.root, "nothing")
        os.makedirs(folder)
        result = gamesettings.compare_runs([folder, self.smoke_folder("vodka", xml_text())])
        self.assertIn("nothing", result["nothing_from"])
        self.assertIn("No difference", gamesettings.markdown(result))


PINS = {"gamma": "15", "decoration_resolution_shift": "0", "grass_lod": "1", "shadow_alpha_tinted_shadows": "on",
        "vehicle_hd_count": "2", "manual_mip_bias": "0"}

# CONSTRUCTED in the format of the title's settings.xml: a file written on Series S with made-up values in the fields
# that change the work, the rest as a Series X file has them.
SERIES_S_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rage__fwSystemSettingsCollection>
  <graphics><gamma value="22" /><fsrQuality value="0" /></graphics>
  <advancedGraphics>
    <decorationResolutionShift value="1" /><grassLod value="0.800000" /><motionBlur value="true" />
    <shadowAlphaTintedShadows value="false" /><vehicleHDCount value="0" /><manualMipBias value="-1.500000" />
    <lodScale value="%(lod)s" />
  </advancedGraphics>
  <video>
    <uiOverlay value="true" />
    <uiResolution><width value="3840" /><height value="2160" /></uiResolution>
    <resolutionFullscreen><width value="2560" /><height value="1440" /></resolutionFullscreen>
    <frameRateLimit value="1000" />
  </video>
  <videoCardDescription>Xbox Series S</videoCardDescription>
</rage__fwSystemSettingsCollection>
"""


class TitleChecks(unittest.TestCase):
    """The checks of a run's title settings (title.*), on constructed records and folders."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-title-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_the_reference_tables(self):
        self.assertEqual(len(gamesettings.SERIES_X), 90)
        self.assertEqual(set(gamesettings.XML_KEYS.values()) - set(gamesettings.SERIES_X), set())
        self.assertEqual(len(gamesettings.XML_KEYS), 50)
        for key, value in PINS.items():
            self.assertEqual(gamesettings.SERIES_X[key], value)
        # Design 9.4: the table of Series S start values (taken from a private notes file) is gone.
        self.assertFalse(hasattr(gamesettings, "SERIES_S_DIFFERENT"))

    def test_start_values_against_series_x(self):
        record = {"logged": {"own": dict(gamesettings.SERIES_X), "own_complete": True}, "log_file": "runner.log"}
        status, observed, _evidence = gamesettings.check_console_preset(record, "series-x")
        self.assertEqual((status, observed[:44]), ("pass", "90 of 90 start values shown, each the Series"))
        values = dict(gamesettings.SERIES_X, grass_lod="0.8", vehicle_hd_count="0")
        record = {"logged": {"own": values, "own_complete": True}, "log_file": "runner.log"}
        status, observed, _evidence = gamesettings.check_console_preset(record, "series-x")
        self.assertEqual(status, "fail")
        self.assertIn("grass_lod=0.8 (Series X: 1)", observed)
        self.assertIn("2 start values differ from Series X", observed)
        self.assertEqual(gamesettings.check_console_preset({}, "series-x")[0], "unknown")
        self.assertEqual(gamesettings.check_console_preset(record, "series-s")[0], "unknown")

    def test_vodka_shows_the_start_values_of_what_it_puts_in(self):
        log = ("settings       the title's first settings apply: ours put in: resolution 3840x2160 (the title's "
               "3840x2160), frame_rate 60 (the title's 30), grass_lod 1 (the title's 0.8)\n")
        record = {"logged": gamesettings.logged_values(log), "log_file": "runner.log"}
        status, observed, _evidence = gamesettings.check_console_preset(record, "series-x")
        self.assertEqual(status, "fail")
        self.assertIn("grass_lod=0.8 (Series X: 1)", observed)
        self.assertEqual(gamesettings.check_expected(record, {"grass_lod": "1"})[0], "pass")

    def kelvaroq_record(self, lod="1.000000", session=True):
        folder = os.path.join(self.root, "k-%s-%s" % (lod, session))
        xml = gamesettings.xml_path(folder, "kelvaroq")
        os.makedirs(os.path.dirname(xml))
        with open(xml, "w", encoding="utf-8") as handle:
            handle.write(SERIES_S_XML % {"lod": lod})
        if session:
            with open(os.path.join(folder, "kelvaroq", "session.log"), "w", encoding="utf-8") as handle:
                handle.write("settings       the title's first settings apply: ours put in: " + ", ".join(
                    "%s %s (the title's %s)" % (key, value, gamesettings.SERIES_X[key]) for key, value in PINS.items())
                    + "\n")
        return gamesettings.run_record(folder, "kelvaroq")

    def test_kelvaroq_file_of_series_s_with_the_pins(self):
        record = self.kelvaroq_record()
        self.assertFalse(record["xml_is_dump"])
        self.assertEqual(gamesettings.check_expected(record, PINS)[0], "pass")
        value, where = gamesettings.find_value(record, "advancedGraphics/grassLod")
        self.assertIsNone(value)
        self.assertIn("before the start", where)
        status, observed, _evidence = gamesettings.check_settings_file(record, PINS)
        self.assertEqual(status, "pass")
        self.assertIn("grass_lod=0.800000 (pin 1)", observed)
        status, observed, evidence = gamesettings.check_file_applied(record, PINS)
        self.assertEqual(status, "unknown")
        self.assertIn("graphics/fsrQuality=0 (Series X 2)", observed)
        self.assertIn("written on Xbox Series S", observed)
        self.assertIn("settings-file experiment", evidence)

    def test_the_answers_of_the_settings_file_experiment(self):
        record = self.kelvaroq_record()
        saved = (gamesettings.TITLE_APPLIES_SETTINGS_XML, gamesettings.TITLE_TAKES_OTHER_CONSOLE_XML)
        self.addCleanup(setattr, gamesettings, "TITLE_APPLIES_SETTINGS_XML", saved[0])
        self.addCleanup(setattr, gamesettings, "TITLE_TAKES_OTHER_CONSOLE_XML", saved[1])
        self.assertEqual(saved, (None, None), "not known until the experiment has run")
        gamesettings.TITLE_APPLIES_SETTINGS_XML = False
        self.assertEqual(gamesettings.check_file_applied(record, PINS)[0], "pass")
        gamesettings.TITLE_APPLIES_SETTINGS_XML = True
        gamesettings.TITLE_TAKES_OTHER_CONSOLE_XML = False
        status, observed, _evidence = gamesettings.check_file_applied(record, PINS)
        self.assertEqual((status, observed), ("pass", "the title does not take a settings.xml written on Xbox Series S"))
        gamesettings.TITLE_TAKES_OTHER_CONSOLE_XML = True
        status, _observed, evidence = gamesettings.check_file_applied(record, PINS)
        self.assertEqual(status, "unknown")
        self.assertIn("the title applies", evidence)

    def test_kelvaroq_file_with_an_unpinned_field_off_fails(self):
        record = self.kelvaroq_record(lod="0.750000")
        status, observed, evidence = gamesettings.check_settings_file(record, PINS)
        self.assertEqual(status, "fail")
        self.assertEqual(observed, "lod_scale=0.750000 (Series X 1)")
        self.assertIn("pin them", evidence)

    def test_kelvaroq_without_its_session_log_cannot_prove_the_pins(self):
        record = self.kelvaroq_record(session=False)
        status, _observed, evidence = gamesettings.check_expected(record, PINS)
        self.assertEqual(status, "unknown")
        self.assertIn("session.log", evidence)

    def test_the_session_log_of_the_imported_game_is_read(self):
        # Review finding F10: in a job of several games the newest session.log is the last game's, while the
        # frames come from the imported one (step-1, whose log became session-previous.log).
        folder = os.path.join(self.root, "matrix")
        os.makedirs(os.path.join(folder, "kelvaroq"))
        with open(os.path.join(folder, "run.json"), "w", encoding="utf-8") as handle:
            json.dump({"runner": {"name": "kelvaroq", "kelvaroq": {"run_folder": "step-1",
                                                                   "job_folder": "sweep-20261215-1"}}}, handle)

        def write(name, step, lod):
            with open(os.path.join(folder, "kelvaroq", name), "w", encoding="utf-8") as handle:
                handle.write("settings       C:\\K\\benchmarks\\sweep-20261215-1\\%s\\data\\7952987A\\settings.ini: 1 of "
                             "101 options set: grass_lod=%s\n" % (step, lod))
                handle.write("settings       the title's first settings apply: ours put in: grass_lod %s (the "
                             "title's 1)\n" % lod)
                handle.write("x INFO settings: title temporal AA requested=2.0 effective=1.0\n")

        write("session.log", "step-2", "0.8")
        write("session-previous.log", "step-1", "1")
        record = gamesettings.run_record(folder, "kelvaroq")
        self.assertEqual(record["log_file"], "kelvaroq\\session-previous.log")
        self.assertEqual(gamesettings.check_expected(record, {"grass_lod": "1"})[0], "pass")
        self.assertEqual(gamesettings.temporal_aa(folder, record)["value"], "1")
        os.remove(os.path.join(folder, "kelvaroq", "session-previous.log"))
        record = gamesettings.run_record(folder, "kelvaroq")
        self.assertIsNone(record["log_file"])
        self.assertIn("names the folder of the imported game", record["log_problem"])
        self.assertEqual(gamesettings.check_expected(record, {"grass_lod": "1"})[0], "unknown")

    def test_temporal_aa_of_a_source_runner(self):
        folder = os.path.join(self.root, "taa")
        os.makedirs(os.path.join(folder, "data", "7952987A"))
        ini = os.path.join(folder, "data", "7952987A", "settings.ini")
        record = {"runner": "vodka", "logged": None}
        self.assertIsNone(gamesettings.temporal_aa(folder, record)["value"])
        with open(ini, "w", encoding="utf-8") as handle:
            handle.write("[picture]\nframe_rate = 60\n")
        found = gamesettings.temporal_aa(folder, record)
        self.assertEqual(found["value"], "2")
        self.assertEqual(gamesettings.check_temporal_aa(found, {})[0], "pass")
        with open(ini, "a", encoding="utf-8") as handle:
            handle.write("[title]\ntaa = 1\n")
        found = gamesettings.temporal_aa(folder, record)
        self.assertEqual(found["value"], "1")
        self.assertEqual(gamesettings.check_temporal_aa(found, {})[0], "warn")
        self.assertEqual(gamesettings.check_temporal_aa(found, {"taa": "1"})[0], "pass")

    def test_source_runner_settings_file(self):
        folder = os.path.join(self.root, "vodka")
        os.makedirs(folder)
        record = gamesettings.run_record(folder, "vodka", logcheck.parse_log(b""))
        self.assertEqual(gamesettings.check_settings_file(record, PINS)[0], "pass")
        self.assertIsNone(gamesettings.check_file_applied(record, PINS))
        xml = gamesettings.xml_path(folder)
        os.makedirs(os.path.dirname(xml))
        with open(xml, "w", encoding="utf-8") as handle:
            handle.write(xml_text(gamma="15"))
        record = gamesettings.run_record(folder, "vodka", logcheck.parse_log(b""))
        self.assertEqual(gamesettings.check_settings_file(record, PINS)[0], "warn")
        with open(xml, "w", encoding="utf-8") as handle:
            handle.write(xml_text(gamma="23"))
        record = gamesettings.run_record(folder, "vodka", logcheck.parse_log(b""))
        status, observed, _evidence = gamesettings.check_settings_file(record, PINS)
        self.assertEqual((status, observed), ("fail", "gamma=23 (pin 15)"))

    def test_profile_container(self):
        folder = os.path.join(self.root, "run")
        record = cs.write_container(os.path.join(folder, "data", "7952987A"))
        run = {"runner": {"name": "vodka"}, "profile_container": record}
        self.assertEqual(gamesettings.check_profile_container(folder, run)[0], "pass")
        cs.write_container(os.path.join(folder, "data", "7952987A"), "v2")
        status, observed, _evidence = gamesettings.check_profile_container(folder, run)
        self.assertEqual(status, "warn")
        self.assertIn("now v1/v2", observed)
        run = {"runner": {"name": "vodka"}, "profile_container": {"in_place": False, "reason": "none in vendor"}}
        self.assertEqual(gamesettings.check_profile_container(folder, run)[0], "warn")
        self.assertEqual(gamesettings.check_profile_container(folder, {"runner": {"name": "vodka"}})[0], "unknown")
        run = {"runner": {"name": "kelvaroq"}, "profile_container": dict(record, manifest_match=None,
                                                                           same_as_vendor=False, vendor_sha256="b" * 64)}
        status, _observed, evidence = gamesettings.check_profile_container(folder, run)
        self.assertEqual(status, "warn")
        self.assertIn("not rbench's vendor copy", evidence)

    def test_summary_for_the_comparison(self):
        record = self.kelvaroq_record()
        summary = gamesettings.summary(record, PINS)
        self.assertEqual(summary["in_force"], PINS)
        self.assertEqual(summary["file"]["console"], "Xbox Series S")
        self.assertEqual(summary["file"]["pinned_off"]["grass_lod"], "0.800000")
        self.assertEqual(summary["file"]["unkeyed_off"]["graphics/fsrQuality"], "0")
        self.assertTrue(summary["xml_sha256"])


if __name__ == "__main__":
    unittest.main()
