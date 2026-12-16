# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""paths.py: the data root and its override, the install layout under the launcher, and the path rules."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest
from unittest import mock

import core_support
from rbench import config, paths, route


class Roots(unittest.TestCase):

    def test_the_data_root_and_its_override(self):
        self.assertEqual(paths.data_root({"RBENCH_DATA_ROOT": "D:\\data\\rbench"}), "D:\\data\\rbench")
        self.assertEqual(paths.data_root({"RBENCH_DATA_ROOT": "  D:\\data\\x\\..\\rbench  "}), "D:\\data\\rbench")
        with mock.patch.object(paths, "_known_folder_local_appdata", return_value=None):
            self.assertEqual(paths.data_root({"LOCALAPPDATA": "C:\\Users\\someone\\AppData\\Local"}),
                             "C:\\Users\\someone\\AppData\\Local\\rbench")
        with mock.patch.object(paths, "_known_folder_local_appdata", return_value="E:\\elsewhere\\Local"):
            self.assertEqual(paths.data_root({"LOCALAPPDATA": "C:\\Users\\someone\\AppData\\Local"}),
                             "E:\\elsewhere\\Local\\rbench", "the Known Folder comes before the variable")

    def test_the_known_folder_is_found_on_windows(self):
        if sys.platform != "win32":
            self.skipTest("Windows only")
        found = paths._known_folder_local_appdata()
        self.assertTrue(found and os.path.isabs(found), found)

    def test_app_root_holds_the_package_presets_and_routes(self):
        root = paths.app_root()
        self.assertTrue(os.path.isfile(os.path.join(root, "rbench", "paths.py")))
        self.assertTrue(os.path.isdir(paths.presets_dir()))
        self.assertTrue(os.path.isdir(paths.routes_dir()))
        self.assertEqual(config.repo_dir(), root)

    def test_python_under_the_launcher(self):
        launcher = "D:\\Games\\rbench\\rbench-cli.exe"
        self.assertEqual(paths.install_root({"RBENCH_LAUNCHER": launcher}), "D:\\Games\\rbench")
        self.assertEqual(paths.python_exe({"RBENCH_LAUNCHER": launcher}), "D:\\Games\\rbench\\runtime\\python.exe")
        self.assertIsNone(paths.install_root({}))
        self.assertEqual(paths.python_exe({}), sys.executable)
        # Any other value: the installed layout <install>\app\rbench.
        self.assertEqual(paths.install_root({"RBENCH_LAUNCHER": "1"}), os.path.dirname(paths.app_root()))
        with mock.patch.dict(os.environ, {"RBENCH_LAUNCHER": launcher}):
            self.assertEqual(paths.python_exe(), "D:\\Games\\rbench\\runtime\\python.exe")

    def test_folders_of_a_configuration(self):
        cfg = {"work_dir": "D:\\data\\rbench"}
        self.assertEqual(paths.runs_dir(cfg), "D:\\data\\rbench\\runs")
        self.assertEqual(paths.library_dir(cfg), "D:\\data\\rbench\\library")
        self.assertEqual(paths.jobs_dir(cfg), "D:\\data\\rbench\\jobs")
        self.assertEqual(paths.snapshots_dir(cfg), "D:\\data\\rbench\\snapshots")
        self.assertEqual(paths.logs_dir(cfg), "D:\\data\\rbench\\logs")
        self.assertEqual(paths.settings_path(cfg), "D:\\data\\rbench\\settings.json")
        moved = dict(cfg, runs_dir="E:\\elsewhere\\runs", library_dir="E:\\elsewhere\\library")
        self.assertEqual(paths.runs_dir(moved), "E:\\elsewhere\\runs")
        self.assertEqual(paths.library_dir(moved), "E:\\elsewhere\\library")
        self.assertEqual(paths.jobs_dir(moved), "D:\\data\\rbench\\jobs")
        with mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": "D:\\data\\root"}):
            self.assertEqual(paths.runs_dir(None), "D:\\data\\root\\runs")
            self.assertEqual(paths.settings_path(), "D:\\data\\root\\settings.json")


class Rules(unittest.TestCase):

    def test_check_path(self):
        self.assertEqual(paths.check_path("D:\\data\\runs\\x", "run"), [])
        spaced = paths.check_path("C:\\some folder\\runs", "folder")
        self.assertEqual(len(spaced), 1)
        self.assertIn("must not contain a space", spaced[0])
        accented = paths.check_path("D:\\data\\caf\u00e9\\runs", "folder")
        self.assertEqual(len(accented), 1)
        self.assertIn("plain ASCII", accented[0])
        self.assertIn("ANSI", accented[0])
        long_run = "D:\\data\\" + "x" * 130
        self.assertIn("at most 120 characters", paths.check_path(long_run, "run")[0])
        self.assertEqual(paths.check_path(long_run, "host"), [])
        self.assertIn("at most 150 characters", paths.check_path("D:\\data\\" + "x" * 160, "host")[0])
        with self.assertRaises(ValueError):
            paths.check_path("D:\\x", "other")

    def test_the_run_folder_rule_is_routes_rule(self):
        # The plugin's rule (route.check_run_dir) and the data folder rule must not drift apart.
        for path in ("D:\\data\\runs\\x", "C:\\some folder\\x", "D:\\data\\caf\u00e9\\x", "D:\\data\\" + "x" * 130):
            self.assertEqual(bool(paths.check_path(path, "run")), bool(route.check_run_dir(path)), path)

    def test_check_data_paths_names_the_folder_and_the_rule(self):
        # Acceptance (WP-A): RBENCH_DATA_ROOT with a space and with an accented letter is refused, naming the rule.
        for root, words in (("C:\\some folder\\rbench", "must not contain a space"),
                            ("D:\\data\\caf\u00e9\\rbench", "plain ASCII")):
            with self.subTest(root=root), mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": root}):
                cfg = {"work_dir": paths.data_root()}
                found = {item["folder"]: item for item in paths.check_data_paths(cfg)}
                self.assertEqual(sorted(found), ["library", "runs", "snapshots"])
                for item in found.values():
                    self.assertTrue(item["problems"], item)
                    self.assertIn(words, item["problems"][0])
                self.assertIn("a sample of the longest name", found["runs"]["problems"][0])
                with mock.patch.object(paths, "short_form", return_value=None):
                    with self.assertRaises(paths.PathError) as caught:
                        paths.usable_data_paths(cfg)
                self.assertEqual(caught.exception.folder, "runs")
                self.assertIn("runs folder", str(caught.exception))
                self.assertIn(words, str(caught.exception))
                self.assertIn("rbench-data", str(caught.exception))

    def test_a_long_root_breaks_the_length_rules(self):
        cfg = {"work_dir": "D:\\data\\" + "d" * 75}
        found = {item["folder"]: item["problems"] for item in paths.check_data_paths(cfg)}
        self.assertIn("at most 120 characters", found["runs"][0])
        self.assertIn("at most 150 characters", found["library"][0])
        self.assertEqual(found["snapshots"], [])

    def test_usable_data_paths(self):
        cfg = {"work_dir": "D:\\data\\rbench"}
        self.assertEqual(paths.usable_data_paths(cfg), {
            "runs_dir": "D:\\data\\rbench\\runs", "library_dir": "D:\\data\\rbench\\library",
            "snapshots_dir": "D:\\data\\rbench\\snapshots", "source": "default"})
        spaced = {"work_dir": "C:\\some folder\\rbench"}
        with mock.patch.object(paths, "short_form", return_value="C:\\s\\rbench"):
            self.assertEqual(paths.usable_data_paths(spaced)["runs_dir"], "C:\\s\\rbench\\runs")
            self.assertEqual(paths.usable_data_paths(spaced)["source"], "short")
        chosen = dict(spaced, runs_dir="C:\\some folder\\runs")
        with mock.patch.object(paths, "short_form", return_value="C:\\s\\rbench"):
            with self.assertRaises(paths.PathError):
                paths.usable_data_paths(chosen)           # a chosen folder is used as it is or refused

    def test_short_form_of_a_real_folder(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        spaced = os.path.join(folder, "with space")
        os.makedirs(spaced)
        found = paths.short_form(os.path.join(spaced, "rbench"))
        if found is None:
            self.skipTest("8.3 names are switched off on this volume")
        self.assertNotIn(" ", found)
        self.assertTrue(found.endswith("\\rbench"))
        self.assertTrue(os.path.isdir(os.path.dirname(found)))
        self.assertIsNone(paths.short_form(folder), "a path that already passes has no other form")

    def test_the_proposed_folder(self):
        other = paths.propose_data_dir({"SystemDrive": "E:"})
        self.assertEqual((other[:2], other[2:]), ("E:", "\\rbench-data"))
        self.assertEqual(paths.propose_data_dir({}), "C:\\rbench-data")


if __name__ == "__main__":
    unittest.main()
