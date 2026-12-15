import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import unittest

import core_support
from rbench import config

ENV = {"LOCALAPPDATA": "C:\\Users\\someone\\AppData\\Local", "APPDATA": "C:\\Users\\someone\\AppData\\Roaming",
       "BENCHROOT": "D:\\bench"}


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.tmp)

    def write(self, data, name="config.json"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return path

    def test_defaults_alone(self):
        cfg = config.validate(config._expand(config.defaults(), "config", ENV))
        self.assertEqual(cfg["work_dir"], os.path.dirname(config.repo_dir()))
        self.assertFalse(cfg["fake"])
        self.assertEqual(cfg["presentmon_sha256"], config.PRESENTMON_SHA256)
        self.assertEqual(cfg["presentmon_exe"],
                         os.path.join(cfg["work_dir"], "tools", "presentmon", config.PRESENTMON_NAME))
        self.assertEqual(cfg["kelvaroq"]["install_dir"], "C:\\Users\\someone\\AppData\\Local\\Programs\\Kelvaroq")
        self.assertEqual(cfg["kelvaroq"]["data_dir"], "C:\\Users\\someone\\AppData\\Roaming\\Kelvaroq")
        self.assertEqual(cfg["kelvaroq"]["game"], "1")
        self.assertEqual(cfg["runners"], {})

    def test_file_overrides_defaults_and_expands(self):
        path = self.write({
            "work_dir": "%BENCHROOT%", "game_exe": "%BENCHROOT%\\game\\game.exe", "fake": True,
            "kelvaroq": {"game": "2"},
            "runners": {"vodka": {"exe": "%BENCHROOT%\\v\\vodka.exe", "cache_dir": "%BENCHROOT%\\vc"}}})
        cfg = config.load_config(path, environ=ENV)
        self.assertEqual(cfg["work_dir"], "D:\\bench")
        self.assertEqual(cfg["game_exe"], "D:\\bench\\game\\game.exe")
        self.assertTrue(cfg["fake"])
        self.assertEqual(cfg["kelvaroq"]["game"], "2")
        self.assertEqual(cfg["kelvaroq"]["install_dir"], "C:\\Users\\someone\\AppData\\Local\\Programs\\Kelvaroq")
        self.assertEqual(cfg["runners"]["vodka"], {"exe": "D:\\bench\\v\\vodka.exe", "cache_dir": "D:\\bench\\vc"})
        self.assertEqual(cfg["presentmon_exe"], "D:\\bench\\tools\\presentmon\\" + config.PRESENTMON_NAME)
        self.assertEqual(cfg["_path"], path)
        self.assertEqual(cfg["_unknown_keys"], [])

    def test_unknown_environment_reference_is_an_error(self):
        path = self.write({"work_dir": "%NO_SUCH_VARIABLE_HERE%\\x"})
        with self.assertRaises(config.ConfigError) as caught:
            config.load_config(path, environ=ENV)
        self.assertIn("NO_SUCH_VARIABLE_HERE", str(caught.exception))

    def test_validation(self):
        bad = [
            ({"work_dir": "relative\\path"}, "absolute"),
            ({"fake": "yes"}, "fake"),
            ({"presentmon_sha256": "abc"}, "presentmon_sha256"),
            ({"runners": {"larp": {"exe": "C:\\x\\larp.exe", "cache_dir": "C:\\c"}}}, "unknown runner"),
            ({"runners": {"vodka": {"exe": "C:\\x\\vodka.exe"}}}, "cache_dir"),
            ({"runners": {"vodka": {"exe": "C:\\x\\vodka", "cache_dir": "C:\\c"}}}, ".exe"),
            ({"runners": {"vodka": {"exe": "C:\\x\\vodka.exe", "cache_dir": "C:\\c", "mods": "C:\\m"}}}, "unknown key"),
            ({"kelvaroq": {"game": ""}}, "kelvaroq.game"),
            ({"runners": []}, "runners"),
        ]
        for data, word in bad:
            with self.subTest(data=data):
                with self.assertRaises(config.ConfigError) as caught:
                    config.load_config(self.write(data), environ=ENV)
                self.assertIn(word, str(caught.exception))

    def test_missing_and_broken_files(self):
        with self.assertRaises(config.ConfigError):
            config.load_config(os.path.join(self.tmp, "absent.json"), environ=ENV)
        path = os.path.join(self.tmp, "broken.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(config.ConfigError):
            config.load_config(path, environ=ENV)
        with self.assertRaises(config.ConfigError):
            config.load_config(self.write([1, 2]), environ=ENV)

    def test_environment_variable_names_the_file(self):
        path = self.write({"work_dir": "E:\\elsewhere", "fake": True})
        environ = dict(ENV, RBENCH_CONFIG=path)
        self.assertEqual(config.load_config(environ=environ)["work_dir"], "E:\\elsewhere")

    def test_unknown_top_level_keys_are_kept_and_named(self):
        cfg = config.load_config(self.write({"colour": "blue"}), environ=ENV)
        self.assertEqual(cfg["_unknown_keys"], ["colour"])

    def test_byte_order_mark_is_accepted(self):
        path = os.path.join(self.tmp, "bom.json")
        with open(path, "w", encoding="utf-8-sig") as handle:
            json.dump({"fake": True}, handle)
        self.assertTrue(config.load_config(path, environ=ENV)["fake"])

    def test_helpers(self):
        cfg = config.load_config(self.write({"work_dir": "D:\\bench"}), environ=ENV)
        self.assertEqual(config.runs_dir(cfg), "D:\\bench\\runs")
        self.assertEqual(config.hosts_dir(cfg), "D:\\bench\\hosts")
        self.assertEqual(config.vendor_dir(cfg), "D:\\bench\\vendor")
        with self.assertRaises(config.ConfigError):
            config.runner_config(cfg, "vodka")

    def test_example_file_documents_every_key(self):
        path = os.path.join(config.repo_dir(), "config.example.json")
        with open(path, "r", encoding="utf-8") as handle:
            example = json.load(handle)
        self.assertEqual(sorted(example), sorted(config._TOP_KEYS))
        self.assertEqual(sorted(example["kelvaroq"]), sorted(config._KELVAROQ_KEYS))
        self.assertEqual(sorted(example["runners"]), sorted(config.RUNNER_NAMES))
        for entry in example["runners"].values():
            self.assertEqual(sorted(entry), sorted(config._RUNNER_KEYS))
        cfg = config.load_config(path, environ=ENV)
        self.assertEqual(cfg["_unknown_keys"], [])
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
        for word in ("Users", "Administrator", "glarp", "F:\\\\"):
            self.assertNotIn(word, text, "config.example.json must not describe one PC")

    def test_kelvaroq_keys_are_checked(self):
        # Review finding S10: kelvaroq.cli replaced the program a Kelvaroq run starts and nothing checked it.
        for extra, words in (({"cli": "C:\\other.exe"}, "kelvaroq.cli is not a configuration key"),
                             ({"engine_exe": "x.exe"}, "kelvaroq.engine_exe is not a configuration key"),
                             ({"colour": "red"}, "kelvaroq.colour: unknown key"),
                             ({"timeout_s": -5}, "kelvaroq.timeout_s must be a number")):
            path = self.write({"kelvaroq": dict({"game": "1"}, **extra)})
            with self.assertRaises(config.ConfigError) as caught:
                config.load_config(path, environ=ENV)
            self.assertIn(words, str(caught.exception))
        cfg = config.load_config(self.write({"kelvaroq": {"timeout_s": 3600}}), environ=ENV)
        self.assertEqual(cfg["kelvaroq"]["timeout_s"], 3600)

    def test_local_file_of_this_pc(self):
        path = config.default_config_path()
        if not os.path.isfile(path):
            self.skipTest("no config.local.json")
        cfg = config.load_config(path)
        self.assertEqual(sorted(cfg["runners"]), sorted(config.RUNNER_NAMES))
        self.assertEqual(cfg["_unknown_keys"], [])


if __name__ == "__main__":
    unittest.main()
