# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import threading
import unittest
from unittest import mock

import core_support
from rbench import config, elevate, fileio, paths

ENV = {"LOCALAPPDATA": "C:\\Users\\someone\\AppData\\Local", "APPDATA": "C:\\Users\\someone\\AppData\\Roaming",
       "DATAROOT": "D:\\data"}


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.tmp)
        self.env = dict(ENV, RBENCH_DATA_ROOT=os.path.join(self.tmp, "root"))

    def write(self, data, name="config.json"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return path

    def test_defaults_alone(self):
        with mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": self.env["RBENCH_DATA_ROOT"]}):
            cfg = config.validate(config._expand(config.defaults(), "config", ENV))
        self.assertEqual(cfg["work_dir"], self.env["RBENCH_DATA_ROOT"])
        self.assertFalse(cfg["fake"])
        self.assertFalse(cfg["setup_done"])
        self.assertEqual(cfg["presentmon_sha256"], config.PRESENTMON_SHA256)
        self.assertEqual(cfg["presentmon_exe"],
                         os.path.join(cfg["work_dir"], "tools", "presentmon", config.PRESENTMON_NAME))
        self.assertEqual(cfg["runners"], {})
        self.assertEqual(cfg["defaults"]["repeats"], 3)
        self.assertIsNone(cfg["defaults"]["preset"])
        self.assertEqual(cfg["advanced"]["runner_rights"], "standard")
        self.assertIsNone(cfg["library_dir"])

    def test_no_file_means_the_data_root_and_the_defaults(self):
        cfg = config.load_config(environ=self.env)
        self.assertEqual(cfg["work_dir"], self.env["RBENCH_DATA_ROOT"])
        self.assertIsNone(cfg["_path"])
        self.assertEqual(cfg["_settings_path"], os.path.join(self.env["RBENCH_DATA_ROOT"], "settings.json"))

    def test_file_of_the_old_form_overrides_defaults_and_expands(self):
        path = self.write({
            "work_dir": "%DATAROOT%", "game_exe": "%DATAROOT%\\game\\game.exe", "fake": True,
            "runners": {"alder": {"exe": "%DATAROOT%\\v\\alder.exe", "cache_dir": "%DATAROOT%\\vc"}}})
        cfg = config.load_config(path, environ=self.env)
        self.assertEqual(cfg["work_dir"], "D:\\data")
        self.assertEqual(cfg["game_exe"], "D:\\data\\game\\game.exe")
        self.assertTrue(cfg["fake"])
        self.assertEqual(cfg["runners"]["alder"], {"exe": "D:\\data\\v\\alder.exe", "cache_dir": "D:\\data\\vc"})
        self.assertEqual(cfg["presentmon_exe"], "D:\\data\\tools\\presentmon\\" + config.PRESENTMON_NAME)
        self.assertEqual(cfg["_path"], path)
        self.assertEqual(cfg["_unknown_keys"], [])
        self.assertIsNone(cfg["_settings_path"], "a file of the old form is never written")

    def test_unknown_environment_reference_is_an_error(self):
        path = self.write({"work_dir": "%NO_SUCH_VARIABLE_HERE%\\x"})
        with self.assertRaises(config.ConfigError) as caught:
            config.load_config(path, environ=self.env)
        self.assertIn("NO_SUCH_VARIABLE_HERE", str(caught.exception))

    def test_validation(self):
        bad = [
            ({"work_dir": "relative\\path"}, "absolute"),
            ({"fake": "yes"}, "fake"),
            ({"presentmon_sha256": "abc"}, "presentmon_sha256"),
            ({"runners": {"larp": {"exe": "C:\\x\\larp.exe", "cache_dir": "C:\\c"}}}, "unknown runner"),
            ({"runners": {"alder": {"exe": "C:\\x\\alder.exe"}}}, "cache_dir"),
            ({"runners": {"alder": {"exe": "C:\\x\\alder", "cache_dir": "C:\\c"}}}, ".exe"),
            ({"runners": {"alder": {"exe": "C:\\x\\alder.exe", "cache_dir": "C:\\c", "mods": "C:\\m"}}}, "unknown key"),
            ({"runners": []}, "runners"),
            ({"defaults": {"repeats": 0}}, "defaults.repeats"),
            ({"defaults": {"order": "random"}}, "defaults.order"),
            ({"defaults": {"zones": "1,x"}}, "defaults.zones"),
            ({"defaults": {"provider": "virage"}}, "defaults.provider"),
            ({"defaults": {"input": "none"}}, "defaults.input"),
            ({"capture": {"backend": "magic"}}, "capture.backend"),
            ({"advanced": {"runner_rights": "admin"}}, "advanced.runner_rights"),
            ({"library_dir": "relative"}, "library_dir"),
        ]
        for data, word in bad:
            with self.subTest(data=data):
                with self.assertRaises(config.ConfigError) as caught:
                    config.load_config(self.write(data), environ=self.env)
                self.assertIn(word, str(caught.exception))

    def test_the_saved_defaults_cannot_hold_what_only_the_command_line_offers(self):
        # The saved defaults feed every job, the Run form and Setup's flight check. The provider that starts a
        # new game and the input that presses nothing are offered by `rbench-cli run` alone, so no settings
        # file may name them: not one that is loaded, not one that is saved.
        self.assertEqual(config.PROVIDERS, ("shvi", "vise"))
        self.assertEqual(config.INPUTS, ("keys", "script"))
        self.assertEqual(config.settings_problems({"defaults": {"provider": "virage"}}),
                         ["defaults.provider must be one of shvi, vise, not 'virage'"])
        self.assertEqual(config.settings_problems({"defaults": {"input": "none"}}),
                         ["defaults.input must be one of keys, script, not 'none'"])
        both = config.settings_problems({"defaults": {"provider": "virage", "input": "none"}})
        self.assertEqual(len(both), 2, both)
        for provider in config.PROVIDERS:
            for method in config.INPUTS:
                self.assertEqual(config.settings_problems({"defaults": {"provider": provider, "input": method}}), [])
        for data in ({"defaults": {"provider": "virage"}}, {"defaults": {"input": "none"}},
                     {"fake": True, "defaults": {"provider": "virage", "input": "none"}}):
            with self.subTest(data=data):
                with self.assertRaises(config.ConfigError) as caught:
                    config.load_config(self.write(data), environ=self.env)
                self.assertIn("defaults.", str(caught.exception))
        settings = config.default_settings()
        self.assertEqual((settings["defaults"]["provider"], settings["defaults"]["input"]), ("shvi", "keys"))
        settings["defaults"]["provider"] = "virage"
        with self.assertRaises(config.ConfigError):
            config.validate_settings(settings)

    def test_missing_and_broken_files(self):
        with self.assertRaises(config.ConfigError):
            config.load_config(os.path.join(self.tmp, "absent.json"), environ=self.env)
        path = os.path.join(self.tmp, "broken.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(config.ConfigError):
            config.load_config(path, environ=self.env)
        with self.assertRaises(config.ConfigError):
            config.load_config(self.write([1, 2]), environ=self.env)

    def test_environment_variable_names_the_file(self):
        path = self.write({"work_dir": "E:\\elsewhere", "fake": True})
        environ = dict(self.env, RBENCH_CONFIG=path)
        self.assertEqual(config.load_config(environ=environ)["work_dir"], "E:\\elsewhere")

    def test_unknown_top_level_keys_are_kept_and_named(self):
        cfg = config.load_config(self.write({"colour": "blue"}), environ=self.env)
        self.assertEqual(cfg["_unknown_keys"], ["colour"])

    def test_byte_order_mark_is_accepted(self):
        path = os.path.join(self.tmp, "bom.json")
        with open(path, "w", encoding="utf-8-sig") as handle:
            json.dump({"fake": True}, handle)
        self.assertTrue(config.load_config(path, environ=self.env)["fake"])

    def test_helpers(self):
        cfg = config.load_config(self.write({"work_dir": "D:\\data"}), environ=self.env)
        self.assertEqual(config.runs_dir(cfg), "D:\\data\\runs")
        self.assertEqual(config.hosts_dir(cfg), "D:\\data\\hosts")
        self.assertEqual(config.vendor_dir(cfg), "D:\\data\\vendor")
        with self.assertRaises(config.ConfigError):
            config.runner_config(cfg, "alder")
        moved = config.load_config(self.write({"work_dir": "D:\\data", "runs_dir": "E:\\elsewhere\\runs"}),
                                   environ=self.env)
        self.assertEqual(config.runs_dir(moved), "E:\\elsewhere\\runs")

    def test_the_folders_of_the_data(self):
        self.assertEqual(sorted(config.FOLDER_KEYS), ["library_dir", "play_dir", "runs_dir", "snapshots_dir"])
        # A settings file of an rbench that did not know all of them: the others are in the data folder.
        folder = os.path.abspath(os.path.join(os.sep, "elsewhere", "runs"))
        old = config.load_config(self.write({"schema": config.SETTINGS_SCHEMA, "runs_dir": folder}), environ=self.env)
        self.assertEqual([old[key] for key in config.FOLDER_KEYS], [folder, None, None, None])
        self.assertEqual(old["_unknown_keys"], [])
        for key in config.FOLDER_KEYS:
            self.assertEqual(len(config.settings_problems({key: "relative"})), 1, key)

    def test_example_file_is_a_valid_settings_file_without_this_pc(self):
        path = os.path.join(config.repo_dir(), "settings.example.json")
        with open(path, "r", encoding="utf-8") as handle:
            example = json.load(handle)
        self.assertEqual(sorted(example), sorted(config.SETTINGS_KEYS))
        self.assertEqual(example["schema"], config.SETTINGS_SCHEMA)
        for block in ("defaults", "updates"):
            self.assertEqual(sorted(example[block]), sorted(config.default_settings()[block]))
        self.assertEqual(config.settings_problems(example), [])
        cfg = config.load_config(path, environ=self.env)
        self.assertEqual(cfg["_unknown_keys"], [])
        self.assertEqual(cfg["_settings_path"], path)
        self.assertFalse(os.path.exists(os.path.join(config.repo_dir(), "config.example.json")))
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for word in ("Users", "rbench\\\\"):
            self.assertNotIn(word, text, "settings.example.json must not describe one PC")


class SettingsFileTest(unittest.TestCase):
    """settings.json (rbench-settings-1, design 7.3.2): defaults, round trip, partial updates, refusals."""

    def setUp(self):
        self.tmp = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.tmp)
        self.root = os.path.join(self.tmp, "root")
        self.env = dict(ENV, RBENCH_DATA_ROOT=self.root)
        self.patch = mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": self.root})
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_defaults_without_a_file(self):
        settings = config.load_settings()
        self.assertEqual(settings, config.default_settings())
        self.assertEqual(settings["schema"], "rbench-settings-1")
        self.assertEqual(sorted(settings), sorted(config.SETTINGS_KEYS))

    def test_round_trip(self):
        settings = config.default_settings()
        settings.update({"setup_done": True, "game_exe": "D:\\Games\\Title\\game_scarlett_master.exe",
                         "runs_dir": "E:\\elsewhere\\runs"})
        settings["defaults"].update({"preset": "b", "repeats": 5, "order": "grouped", "warm": False})
        settings["capture"]["backend"] = "broker"
        settings["updates"]["last_check_utc"] = "2026-12-16T00:00:00Z"
        saved = config.save_settings(settings)
        self.assertEqual(saved, settings)
        self.assertTrue(os.path.isfile(paths.settings_path()))
        self.assertEqual(config.load_settings(), settings)
        cfg = config.load_config(environ=self.env)
        self.assertEqual(cfg["defaults"]["repeats"], 5)
        self.assertEqual(cfg["runs_dir"], "E:\\elsewhere\\runs")
        self.assertEqual(config.runs_dir(cfg), "E:\\elsewhere\\runs")
        self.assertEqual(config.settings_of(cfg), settings)

    def test_partial_update_and_refusals(self):
        config.update_settings({"defaults": {"repeats": 2}})
        config.update_settings({"setup_done": True})
        settings = config.load_settings()
        self.assertEqual(settings["defaults"]["repeats"], 2)
        self.assertEqual(settings["defaults"]["order"], "interleaved")
        self.assertTrue(settings["setup_done"])
        for change, word in (({"colour": "blue"}, "unknown key"), ({"defaults": {"repeats": 99}}, "repeats"),
                             ({"game_exe": "relative.exe"}, "game_exe"),
                             ({"defaults": {"provider": "virage"}}, "defaults.provider"),
                             ({"defaults": {"input": "none"}}, "defaults.input"),
                             ({"defaults": {"provider": "virage", "input": "none"}}, "defaults.provider")):
            with self.subTest(change=change):
                with self.assertRaises(config.ConfigError) as caught:
                    config.update_settings(change)
                self.assertIn(word, str(caught.exception))
        self.assertEqual(config.load_settings()["defaults"]["repeats"], 2, "a refused change writes nothing")
        self.assertEqual((config.load_settings()["defaults"]["provider"], config.load_settings()["defaults"]["input"]),
                         ("shvi", "keys"))

    def test_each_of_the_runner_rights_is_saved_and_read_again(self):
        # The values the Settings page sends (tests/test_web_static.py holds its select to this list) are the ones a
        # runner can be started with.
        self.assertEqual(config.RUNNER_RIGHTS, elevate.RIGHTS)
        cfg = config.load_config(environ=self.env)
        for rights in reversed(config.RUNNER_RIGHTS):
            with self.subTest(rights=rights):
                saved = config.save_cfg_settings(cfg, {"advanced": {"runner_rights": rights}})
                self.assertEqual(saved["advanced"]["runner_rights"], rights)
                self.assertEqual(config.load_settings()["advanced"]["runner_rights"], rights)
                again = config.load_config(environ=self.env)
                self.assertEqual(config.settings_of(again)["advanced"]["runner_rights"], rights)
        with self.assertRaises(config.ConfigError) as caught:
            config.save_cfg_settings(cfg, {"advanced": {"runner_rights": "app"}})    # what the page once sent
        self.assertIn("advanced.runner_rights", str(caught.exception))
        self.assertEqual(config.load_settings()["advanced"]["runner_rights"], config.RUNNER_RIGHTS[0])

    def test_save_through_a_configuration(self):
        cfg = config.load_config(environ=self.env)
        config.save_cfg_settings(cfg, {"profile": {"active": "P1"}})
        self.assertEqual(cfg["profile"]["active"], "P1")
        self.assertEqual(config.load_settings()["profile"]["active"], "P1")
        path = os.path.join(self.tmp, "old.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"work_dir": "D:\\data", "fake": True}, handle)
        old = config.load_config(path, environ=self.env)
        with self.assertRaises(config.ConfigError):
            config.save_cfg_settings(old, {"setup_done": True})

    def test_the_kept_new_version_never_keeps_the_file_from_opening(self):
        # What an update check found (updates.found_version and found_url) is a notice: rbench shows it or not
        # (updates.kept_answer), and a value put there by hand must not cost the user the other settings.
        os.makedirs(self.root, exist_ok=True)
        for found in ("0.6.0", "", "soon", 7, True, ["0.6.0"], {"version": "0.6.0"}, "%NO_SUCH_VARIABLE_HERE%"):
            with self.subTest(found=found):
                with open(paths.settings_path(), "w", encoding="utf-8") as handle:
                    json.dump({"schema": config.SETTINGS_SCHEMA, "defaults": {"repeats": 5},
                               "updates": {"check": False, "found_version": found, "found_url": found}}, handle)
                self.assertEqual(config.load_settings()["defaults"]["repeats"], 5)
                cfg = config.load_config(environ=self.env)
                self.assertEqual(cfg["updates"], {"check": False, "last_check_utc": None, "found_version": found,
                                                  "found_url": found}, "as it is written, never as %NAME%")

    def test_a_settings_file_of_0_4_0_opens_unchanged(self):
        # The block "updates" as 0.4.0 writes it, and one with a key that this rbench does not know: both open, and
        # the unknown key is kept. 0.4.0 treats the two keys it does not know in the same way.
        os.makedirs(self.root, exist_ok=True)
        for more in ({}, {"of_a_later_rbench": "kept"}):
            with self.subTest(more=more):
                block = dict({"check": True, "last_check_utc": "2026-12-23T08:00:00.000Z"}, **more)
                with open(paths.settings_path(), "w", encoding="utf-8") as handle:
                    json.dump({"schema": config.SETTINGS_SCHEMA, "setup_done": True, "updates": block}, handle)
                cfg = config.load_config(environ=self.env)
                self.assertEqual(cfg["_unknown_keys"], [])
                self.assertEqual(cfg["updates"], dict(block, found_version=None, found_url=None))
                config.save_cfg_settings(cfg, {"defaults": {"repeats": 2}})
                self.assertEqual(config.load_settings()["updates"], dict(block, found_version=None, found_url=None))

    def test_two_changes_at_once_are_both_kept(self):
        # A copy of the data ends (its thread switches the folders) while the window changes another setting.
        cfg = config.load_config(environ=self.env)
        folder = os.path.abspath(os.path.join(os.sep, "elsewhere", "runs"))
        other = threading.Thread(target=config.save_cfg_settings, args=(cfg, {"runs_dir": folder}))
        real = fileio.replace

        def replace(temporary, path):
            if not other.ident:                     # the first change is written, but not in its place yet
                other.start()
                other.join(0.5)
            real(temporary, path)

        with mock.patch.object(fileio, "replace", replace):
            config.save_cfg_settings(cfg, {"defaults": {"repeats": 7}})
            other.join(30)
        for found in (cfg, config.load_settings()):
            self.assertEqual((found["runs_dir"], found["defaults"]["repeats"]), (folder, 7))

    def test_two_writers_do_not_share_a_temporary_file(self):
        # Two programs of rbench have no lock in common: the settings are then those of one of them, never half a file.
        real, written = fileio.replace, []

        def replace(temporary, path):
            written.append(temporary)
            if len(written) == 1:
                config.save_settings({"defaults": {"repeats": 2}})
            real(temporary, path)

        with mock.patch.object(fileio, "replace", replace):
            config.save_settings({"defaults": {"repeats": 1}})
        self.assertEqual(config.load_settings()["defaults"]["repeats"], 1)
        with mock.patch.object(fileio, "replace", side_effect=PermissionError("in use")):
            self.assertRaises(PermissionError, config.save_settings, {})
        self.assertEqual(os.listdir(self.root), ["settings.json"], "no temporary file is left")

    def test_unreadable_settings_file_is_named(self):
        os.makedirs(self.root, exist_ok=True)
        with open(paths.settings_path(), "w", encoding="utf-8") as handle:
            handle.write("{broken")
        with self.assertRaises(config.ConfigError) as caught:
            config.load_settings()
        self.assertIn("settings.json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
