# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""paths.py: the data root and its override, the install layout under the launcher, the path rules, and who may
change a chosen data folder (access_findings on constructed entries, access_check on temporary folders)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shutil
import subprocess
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
        for name in paths.KNOWN_FOLDERS:
            found = paths.known_folder(name)
            self.assertTrue(found and os.path.isabs(found), (name, found))
        self.assertEqual(paths.known_folder("LocalAppData"), paths._known_folder_local_appdata())
        self.assertNotEqual(paths.known_folder("LocalAppData"), paths.known_folder("Documents"))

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
        self.assertEqual(paths.snapshots_dir(moved), "D:\\data\\rbench\\snapshots", "never worked out from the runs")
        self.assertEqual(paths.play_dir(moved), "D:\\data\\rbench\\play")
        placed = dict(cfg, snapshots_dir="E:\\elsewhere\\snapshots", play_dir="E:\\elsewhere\\play")
        self.assertEqual(paths.snapshots_dir(placed), "E:\\elsewhere\\snapshots")
        self.assertEqual(paths.play_dir(placed), "E:\\elsewhere\\play")
        self.assertEqual(paths.runs_dir(placed), "D:\\data\\rbench\\runs")
        with mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": "D:\\data\\root"}):
            self.assertEqual(paths.runs_dir(None), "D:\\data\\root\\runs")
            self.assertEqual(paths.settings_path(), "D:\\data\\root\\settings.json")

    def test_the_advanced_paths(self):
        work = os.path.join("D:\\data", "rbench")
        cfg = {"work_dir": work}
        self.assertEqual(paths.cache_dir(cfg), os.path.join(work, "cache"))
        self.assertEqual(paths.advanced_cache_dir(cfg), os.path.join(work, "cache", "advanced"))
        self.assertEqual(paths.advanced_page_path(cfg), os.path.join(work, "advanced-page.json"))
        self.assertEqual(os.path.dirname(paths.advanced_page_path(cfg)), os.path.dirname(paths.settings_path(cfg)))
        # They stay in the data folder when the runs and the library were moved: nothing of them is a run's.
        moved = dict(cfg, runs_dir=os.path.join("E:\\elsewhere", "runs"),
                     library_dir=os.path.join("E:\\elsewhere", "library"))
        self.assertEqual(paths.advanced_cache_dir(moved), os.path.join(work, "cache", "advanced"))
        self.assertEqual(paths.advanced_page_path(moved), os.path.join(work, "advanced-page.json"))
        with mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": os.path.join("D:\\data", "root")}):
            root = paths.data_root()
            self.assertEqual(paths.cache_dir(), os.path.join(root, "cache"))
            self.assertEqual(paths.advanced_cache_dir(None), os.path.join(root, "cache", "advanced"))
            self.assertEqual(paths.advanced_page_path(), os.path.join(root, "advanced-page.json"))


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
                self.assertEqual(sorted(found), ["library", "play", "runs", "snapshots"])
                for item in found.values():
                    self.assertTrue(item["problems"], item)
                    self.assertIn(words, item["problems"][0])
                self.assertIn("a sample of the longest name", found["runs"]["problems"][0])
                self.assertEqual(found["runs"]["words"], "runs folder")

    def test_a_long_root_breaks_the_length_rules(self):
        cfg = {"work_dir": "D:\\data\\" + "d" * 75}
        found = {item["folder"]: item["problems"] for item in paths.check_data_paths(cfg)}
        self.assertIn("at most 120 characters", found["runs"][0])
        self.assertIn("at most 150 characters", found["library"][0])
        self.assertEqual((found["snapshots"], found["play"]), ([], []))

    def test_the_folders_that_can_be_used(self):
        # The snapshots and the main saves are given to a runner as well: each folder is judged where it lies.
        self.assertEqual([item["problems"] for item in paths.check_data_paths({"work_dir": "D:\\data\\rbench"})],
                         [[], [], [], []])
        with mock.patch.object(paths, "access_problems", return_value=[]) as access:
            moved = {"work_dir": "C:\\some folder\\rbench", "runs_dir": "D:\\r\\runs", "library_dir": "D:\\r\\library"}
            self.assertEqual([item["folder"] for item in paths.check_data_paths(moved) if item["problems"]],
                             ["snapshots", "play"])
            moved.update(snapshots_dir="D:\\r\\snapshots", play_dir="D:\\r\\play")
            self.assertEqual([item["folder"] for item in paths.check_data_paths(moved) if item["problems"]], [])
        self.assertEqual([call.args[0] for call in access.call_args_list[-4:]],
                         ["D:\\r\\runs", "D:\\r\\library", "D:\\r\\snapshots", "D:\\r\\play"])

    def test_the_rule_in_one_plain_sentence(self):
        for path, words in (("D:\\data\\Ann Lee\\rbench", "has a space in it"),
                            ("D:\\data\\J\u00f6rg\\rbench", "has a special letter (such as \u00f6) in it"),
                            ("D:\\data\\J\u00f6rg M\u00fcller\\rbench", "has a space and a special letter"),
                            ("D:\\" + "d" * 130, "is too long")):
            sentence = paths.rule_sentence(path)
            self.assertIn(words, sentence)
            self.assertIn(path, sentence)
            self.assertNotIn("ASCII", sentence)

    def test_one_sentence_for_each_place_that_breaks_the_rules(self):
        with mock.patch.object(paths, "access_problems", return_value=["others may change it"]):
            folders = paths.check_data_paths({"work_dir": "D:\\data\\Ann Lee\\rbench", "runs_dir": "D:\\data\\runs",
                                              "library_dir": "D:\\data\\my\u00fc"})
        self.assertEqual([item["folder"] for item in folders if paths.breaks_rule(item)],
                         ["library", "snapshots", "play"], "not the runs folder, which others may change")
        self.assertEqual(paths.rule_sentences(folders), [paths.rule_sentence("D:\\data\\my\u00fc"),
                                                         paths.rule_sentence("D:\\data\\Ann Lee\\rbench")])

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
        self.assertTrue(os.path.samefile(os.path.dirname(found), spaced), "the short form names the same folder")
        # A folder already in its short form has no other one. (The temp folder itself may have one: on a volume
        # that makes 8.3 names, its long "rb-..." part gets a short name too; this test only runs on such a volume.)
        self.assertIsNone(paths.short_form(os.path.dirname(found)), "a folder in its short form has no other form")

    def test_the_proposed_folder(self):
        other = paths.propose_data_dir({"SystemDrive": "E:"})
        self.assertEqual((other[:2], other[2:]), ("E:", "\\rbench-data"))
        self.assertEqual(paths.propose_data_dir({}), "C:\\rbench-data")



USER = "S-1-5-21-1000000001-1000000002-1000000003-1001"         # a constructed user
OTHER = "S-1-5-21-1000000001-1000000002-1000000003-1002"
AUTHENTICATED_USERS, USERS, LOCAL_SERVICE = "S-1-5-11", "S-1-5-32-545", "S-1-5-19"
FULL, MODIFY, READ = 0x1F01FF, 0x1301BF, 0x1200A9
OI_CI, INHERITED, INHERIT_ONLY = 0x3, 0x10, 0x8


def private(owner=USER):
    return {"owner": owner, "entries": [(0, OI_CI, FULL, paths.SID_SYSTEM), (0, OI_CI, FULL, paths.SID_ADMINISTRATORS),
                                        (0, OI_CI, FULL, USER)]}


def icacls(*args):
    """Run Windows' icacls on a test folder; False when it refused (no right to set an owner, ...)."""
    try:
        return subprocess.run(["icacls"] + list(args), capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class AccessFindings(unittest.TestCase):
    """Who besides the user, SYSTEM and Administrators may change a folder, from constructed access lists."""

    def findings(self, info, parent=None, **flags):
        return paths.access_findings(info, parent, USER, **flags)

    def test_a_private_folder(self):
        self.assertEqual(self.findings(private(), private()), {"owner": None, "writers": [], "movers": [],
                                                                "replacers": []})
        for owner in (paths.SID_SYSTEM, paths.SID_ADMINISTRATORS, paths.SID_TRUSTED_INSTALLER):
            self.assertIsNone(self.findings(private(owner))["owner"])

    def test_a_folder_made_with_the_drive_permissions(self):
        loose = private(paths.SID_ADMINISTRATORS)
        loose["entries"].append((0, OI_CI | INHERITED, MODIFY, AUTHENTICATED_USERS))
        loose["entries"].append((0, OI_CI | INHERITED, READ, USERS))              # reading changes nothing
        found = self.findings(loose, private())
        self.assertEqual(found["writers"], [AUTHENTICATED_USERS])
        self.assertEqual(found["movers"], [AUTHENTICATED_USERS], "modify holds the right to delete the folder")

    def test_entries_for_what_is_made_inside(self):
        info = private()
        info["entries"].append((0, OI_CI | INHERIT_ONLY, MODIFY, AUTHENTICATED_USERS))
        info["entries"].append((0, INHERIT_ONLY, FULL, OTHER))                 # passes to nothing
        found = self.findings(info)
        self.assertEqual(found["writers"], [AUTHENTICATED_USERS], "a file made inside carries the entry")
        self.assertEqual(found["movers"], [], "it does not reach the folder itself")

    def test_entries_that_are_not_counted(self):
        info = private()
        info["entries"] += [(1, OI_CI, FULL, "S-1-1-0"),                      # a denying entry
                            (0, OI_CI, FULL, paths.SID_CREATOR_OWNER), (0, 0, FULL, paths.SID_OWNER_RIGHTS),
                            (0, OI_CI, FULL, "S-1-15-3-1024-1"), (0, OI_CI, FULL, "S-1-15-2-1")]
        self.assertEqual(self.findings(info)["writers"], [])

    def test_unknown_entries_owners_and_missing_lists(self):
        info = private()
        info["entries"].append((5, OI_CI, FULL, None))                         # an object entry: not read
        self.assertEqual(self.findings(info)["writers"], ["an entry of type 5"])
        self.assertEqual(self.findings({"owner": USER, "entries": None})["writers"], ["everyone"])
        self.assertEqual(self.findings(private(LOCAL_SERVICE))["owner"], LOCAL_SERVICE)
        self.assertEqual(self.findings(private(OTHER))["owner"], OTHER)
        self.assertEqual(self.findings(private(None))["owner"], "an unknown owner")

    def test_the_folder_above(self):
        above = private()
        above["entries"].append((0, 0, 0x40, OTHER))                           # delete what is inside
        self.assertEqual(self.findings(private(), above)["replacers"], [OTHER])
        above = private()
        above["entries"].append((0, 0, 0x10000, OTHER))                        # delete (rename) the folder above
        self.assertEqual(self.findings(private(), above)["replacers"], [OTHER])
        self.assertEqual(self.findings(private(), above, parent_root=True)["replacers"], [],
                         "a drive's root folder cannot be deleted or renamed")
        above = private()
        above["entries"].append((0, OI_CI | INHERIT_ONLY, FULL, OTHER))
        self.assertEqual(self.findings(private(), above)["replacers"], [], "inherit-only: not on the folder above")
        root = private()
        root["entries"].append((0, 0, 0x10000 | 0x4, AUTHENTICATED_USERS))     # delete itself, add folders
        self.assertEqual(self.findings(root, root=True)["movers"], [])
        self.assertEqual(self.findings(root)["movers"], [AUTHENTICATED_USERS])


class AccessOfFolders(unittest.TestCase):
    """access_check and check_data_paths on temporary folders (Windows; icacls loosens them)."""

    def setUp(self):
        if sys.platform != "win32":
            self.skipTest("Windows access lists")
        if not shutil.which("icacls"):
            self.skipTest("icacls is not on this PC")
        self.base = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.base)
        # Two private levels (mode 0o700: this user, SYSTEM and Administrators), so the folder above is known.
        self.above = os.path.join(self.base, "a")
        os.mkdir(self.above, 0o700)
        self.folder = os.path.join(self.above, "b")
        os.mkdir(self.folder, 0o700)
        if paths.access_check(self.above)["writers"] or paths.access_check(self.folder)["problems"]:
            self.skipTest("this Python makes no private folders (mode 0o700 needs 3.12.4 or later)")

    def loosen(self, folder):
        self.assertTrue(icacls(folder, "/grant", "*%s:(OI)(CI)M" % AUTHENTICATED_USERS, "/Q"))

    def test_a_private_folder_passes(self):
        checked = paths.access_check(self.folder)
        self.assertEqual((checked["problems"], checked["target"], checked["exists"]), ([], self.folder, True))
        self.assertEqual(paths.access_problems(os.path.join(self.folder, "runs")), [])

    def test_a_folder_others_may_change(self):
        self.loosen(self.folder)
        checked = paths.access_check(self.folder)
        self.assertEqual(checked["writers"], [AUTHENTICATED_USERS])
        self.assertTrue(checked["fixable"], "the folder above is private: new permissions end it")
        self.assertIn("add, change or delete", checked["problems"][0])
        missing = paths.access_check(os.path.join(self.folder, "runs", "deeper"))
        self.assertEqual((missing["target"], missing["exists"]), (self.folder, False))
        self.assertIn("does not exist yet", missing["problems"][0])
        # The folder above lets others in: what is below may be replaced, new permissions do not help.
        self.loosen(self.above)
        below = paths.access_check(self.folder)
        self.assertEqual(below["replacers"], [AUTHENTICATED_USERS])
        self.assertFalse(below["fixable"])

    def test_a_folder_of_another_owner(self):
        if not icacls(self.folder, "/setowner", "*%s" % LOCAL_SERVICE, "/Q"):
            self.skipTest("this account may not give a folder another owner")
        self.addCleanup(icacls, self.folder, "/setowner", "*%s" % paths.SID_ADMINISTRATORS, "/Q")
        checked = paths.access_check(self.folder)
        self.assertEqual(checked["owner"], LOCAL_SERVICE)
        self.assertIn("is owned by", checked["problems"][0])

    def test_check_data_paths_checks_only_chosen_folders(self):
        self.loosen(self.folder)
        cfg = {"work_dir": self.folder}
        self.assertEqual([item["access"] for item in paths.check_data_paths(cfg)], [[], [], [], []],
                         "rbench's own folders are not checked here")
        chosen = dict(cfg, runs_dir=os.path.join(self.folder, "runs"), library_dir=os.path.join(self.above, "lib"))
        found = {item["folder"]: item for item in paths.check_data_paths(chosen)}
        self.assertTrue(found["runs"]["access"])
        self.assertEqual(found["runs"]["access"], found["runs"]["problems"])
        self.assertEqual(found["library"]["access"], [])
        self.assertEqual(found["snapshots"]["access"], [])

    def test_off_windows_nothing_is_read(self):
        with mock.patch.object(paths.sys, "platform", "linux"):
            checked = paths.access_check(self.folder)
        self.assertEqual((checked["problems"], checked["fixable"]), ([], True))


if __name__ == "__main__":
    unittest.main()
