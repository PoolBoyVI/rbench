# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import unittest
from unittest import mock

import core_support
from rbench import config, paths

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
        self.assertEqual(cfg["kelvaroq"]["install_dir"], "C:\\Users\\someone\\AppData\\Local\\Programs\\Kelvaroq")
        self.assertEqual(cfg["kelvaroq"]["data_dir"], "C:\\Users\\someone\\AppData\\Roaming\\Kelvaroq")
        self.assertEqual(cfg["kelvaroq"]["game"], "1")
        self.assertEqual(cfg["kelvaroq"]["mode"], "auto")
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
            "kelvaroq": {"game": "2"},
            "runners": {"alder": {"exe": "%DATAROOT%\\v\\alder.exe", "cache_dir": "%DATAROOT%\\vc"}}})
        cfg = config.load_config(path, environ=self.env)
        self.assertEqual(cfg["work_dir"], "D:\\data")
        self.assertEqual(cfg["game_exe"], "D:\\data\\game\\game.exe")
        self.assertTrue(cfg["fake"])
        self.assertEqual(cfg["kelvaroq"]["game"], "2")
        self.assertEqual(cfg["kelvaroq"]["install_dir"], "C:\\Users\\someone\\AppData\\Local\\Programs\\Kelvaroq")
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
            ({"kelvaroq": {"game": ""}}, "kelvaroq.game"),
            ({"runners": []}, "runners"),
            ({"defaults": {"repeats": 0}}, "defaults.repeats"),
            ({"defaults": {"order": "random"}}, "defaults.order"),
            ({"defaults": {"zones": "1,x"}}, "defaults.zones"),
            ({"capture": {"backend": "magic"}}, "capture.backend"),
            ({"advanced": {"runner_rights": "admin"}}, "advanced.runner_rights"),
            ({"kelvaroq": {"mode": "always"}}, "kelvaroq.mode"),
            ({"library_dir": "relative"}, "library_dir"),
        ]
        for data, word in bad:
            with self.subTest(data=data):
                with self.assertRaises(config.ConfigError) as caught:
                    config.load_config(self.write(data), environ=self.env)
                self.assertIn(word, str(caught.exception))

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

    def test_example_file_is_a_valid_settings_file_without_this_pc(self):
        path = os.path.join(config.repo_dir(), "settings.example.json")
        with open(path, "r", encoding="utf-8") as handle:
            example = json.load(handle)
        self.assertEqual(sorted(example), sorted(config.SETTINGS_KEYS))
        self.assertEqual(example["schema"], config.SETTINGS_SCHEMA)
        self.assertEqual(sorted(example["defaults"]), sorted(config.default_settings()["defaults"]))
        self.assertEqual(config.settings_problems(example), [])
        cfg = config.load_config(path, environ=self.env)
        self.assertEqual(cfg["_unknown_keys"], [])
        self.assertEqual(cfg["_settings_path"], path)
        self.assertFalse(os.path.exists(os.path.join(config.repo_dir(), "config.example.json")))
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for word in ("Users", "Programs\\\\Kelvaroq", "rbench\\\\"):
            self.assertNotIn(word, text, "settings.example.json must not describe one PC")

    def test_kelvaroq_keys_are_checked(self):
        # Review finding S10: kelvaroq.cli replaced the program a Kelvaroq run starts and nothing checked it.
        for extra, words in (({"cli": "C:\\elsewhere\\program.exe"}, "kelvaroq.cli is not a configuration key"),
                             ({"engine_exe": "x.exe"}, "kelvaroq.engine_exe is not a configuration key"),
                             ({"colour": "red"}, "kelvaroq.colour: unknown key"),
                             ({"timeout_s": -5}, "kelvaroq.timeout_s must be a number")):
            path = self.write({"kelvaroq": dict({"game": "1"}, **extra)})
            with self.assertRaises(config.ConfigError) as caught:
                config.load_config(path, environ=self.env)
            self.assertIn(words, str(caught.exception))
        cfg = config.load_config(self.write({"kelvaroq": {"timeout_s": 3600}}), environ=self.env)
        self.assertEqual(cfg["kelvaroq"]["timeout_s"], 3600)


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
        settings["kelvaroq"]["mode"] = "off"
        settings["updates"]["last_check_utc"] = "2026-12-16T00:00:00Z"
        saved = config.save_settings(settings)
        self.assertEqual(saved, settings)
        self.assertTrue(os.path.isfile(paths.settings_path()))
        self.assertEqual(config.load_settings(), settings)
        cfg = config.load_config(environ=self.env)
        self.assertEqual(cfg["defaults"]["repeats"], 5)
        self.assertEqual(cfg["runs_dir"], "E:\\elsewhere\\runs")
        self.assertEqual(config.runs_dir(cfg), "E:\\elsewhere\\runs")
        self.assertEqual(cfg["kelvaroq"]["mode"], "off")
        # Kelvaroq's default folders stay null in the settings, though cfg holds the expanded paths.
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": ENV["LOCALAPPDATA"], "APPDATA": ENV["APPDATA"]}):
            self.assertIsNone(config.settings_of(cfg)["kelvaroq"]["install_dir"])
            self.assertEqual(config.settings_of(cfg), settings)

    def test_partial_update_and_refusals(self):
        config.update_settings({"defaults": {"repeats": 2}})
        config.update_settings({"setup_done": True})
        settings = config.load_settings()
        self.assertEqual(settings["defaults"]["repeats"], 2)
        self.assertEqual(settings["defaults"]["order"], "interleaved")
        self.assertTrue(settings["setup_done"])
        for change, word in (({"colour": "blue"}, "unknown key"), ({"defaults": {"repeats": 99}}, "repeats"),
                             ({"game_exe": "relative.exe"}, "game_exe")):
            with self.subTest(change=change):
                with self.assertRaises(config.ConfigError) as caught:
                    config.update_settings(change)
                self.assertIn(word, str(caught.exception))
        self.assertEqual(config.load_settings()["defaults"]["repeats"], 2, "a refused change writes nothing")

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

    def test_unreadable_settings_file_is_named(self):
        os.makedirs(self.root, exist_ok=True)
        with open(paths.settings_path(), "w", encoding="utf-8") as handle:
            handle.write("{broken")
        with self.assertRaises(config.ConfigError) as caught:
            config.load_settings()
        self.assertIn("settings.json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
