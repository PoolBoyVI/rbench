# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""runners.py: profiles, profile_for, resolve (library, old configuration, fake), profile_of_run, build labels."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import copy
import unittest
from unittest import mock

import core_support
from rbench import runners


class Profiles(unittest.TestCase):

    def test_the_four_profiles(self):
        self.assertEqual(sorted(runners.PROFILES), ["kovak", "larp-generic", "vodka", "yotikz"])
        self.assertEqual([(p.prefix, p.startup_timeout_s, p.accept_until_s) for p in
                          (runners.PROFILES[name] for name in ("vodka", "kovak", "yotikz", "larp-generic"))],
                         [("LARP", 600, 150), ("KOVAK", 600, 300), ("YOTIKZ", 1200, 600), (None, 1200, 600)])
        generic = runners.PROFILES["larp-generic"]
        self.assertTrue(generic.generic)
        self.assertEqual(generic.settings_table, "vodka")
        union = set()
        for name in ("vodka", "kovak", "yotikz"):
            union |= set(runners.PROFILES[name].forbidden_suffixes)
        self.assertEqual(set(generic.forbidden_suffixes), union)

    def test_profile_for_the_detection(self):
        cases = [({"prefix": "LARP", "exe_name": "vodka.exe"}, "vodka"),
                 ({"prefix": "LARP", "build_id": "VODKA-BUILD-ID:dev", "exe_name": "renamed.exe"}, "vodka"),
                 ({"prefix": "KOVAK", "exe_name": "kovak.exe"}, "kovak"),
                 ({"prefix": "YOTIKZ", "exe_name": "anything.exe"}, "yotikz"),
                 ({"prefix": "TEQUILA", "exe_name": "tequila.exe"}, "larp-generic"),
                 ({"prefix": "LARP", "exe_name": "larp.exe"}, "larp-generic")]
        for detected, profile in cases:
            with self.subTest(detected=detected):
                self.assertEqual(runners.profile_for(detected).name, profile)
        for detected in ({}, {"prefix": ""}, {"ok": False, "reason": "not a PE file", "prefix": "LARP"}):
            with self.assertRaises(ValueError):
                runners.profile_for(detected)

    def test_profile_of_run(self):
        self.assertEqual(runners.profile_of_run({"schema": "rbench-run-2", "runner": {
            "name": "tequila", "profile": "larp-generic", "prefix": "TEQUILA"}}), ("larp-generic", "TEQUILA"))
        self.assertEqual(runners.profile_of_run({"schema": "rbench-run-2", "runner": {
            "name": "my-vodka", "profile": "vodka"}}), ("vodka", "LARP"))
        for name, expected in (("vodka", ("vodka", "LARP")), ("kovak", ("kovak", "KOVAK")),
                               ("yotikz", ("yotikz", "YOTIKZ")), ("kelvaroq", ("kelvaroq", None)),
                               ("other", (None, None))):
            self.assertEqual(runners.profile_of_run({"schema": "rbench-run-1", "runner": {"name": name}}), expected)
        self.assertEqual(runners.profile_of_run({}), (None, None))
        self.assertEqual(runners.profile_of_run(None), (None, None))

    def test_strip_prefixes_include_a_generic_runners_own(self):
        tequila = runners.RunnerDef("tequila", "Tequila", runners.PROFILES["larp-generic"], "TEQUILA",
                                    "tequila.exe", 1200, 600, "rel-v1.0.0-01234567")
        self.assertEqual(runners.strip_prefixes(), tuple(runners.ENV_STRIP_PREFIXES))
        self.assertEqual(runners.strip_prefixes(tequila)[-1], "TEQUILA_")
        self.assertEqual(runners.strip_prefixes(runners.get("vodka")), tuple(runners.ENV_STRIP_PREFIXES))
        self.assertEqual(tequila.var("DATA_DIR"), "TEQUILA_DATA_DIR")


class Resolve(unittest.TestCase):

    def test_library_runners_by_profile_and_prefix(self):
        with core_support.stub_library():
            mine = runners.resolve({}, "my-vodka")
            tequila = runners.resolve({}, "tequila")
            self.assertEqual((mine.name, mine.display_name, mine.profile.name, mine.prefix, mine.exe_name,
                              mine.build_key, mine.kind),
                             ("my-vodka", "vodka (my fork)", "vodka", "LARP", "vodka.exe", "exe-0123456789ab",
                              "library"))
            self.assertEqual((tequila.profile.name, tequila.prefix, tequila.exe_name, tequila.startup_timeout_s),
                             ("larp-generic", "TEQUILA", "tequila.exe", 1200))
            self.assertEqual(runners.build_label(mine), "vodka.exe (picked, exe 01234567)")
            self.assertEqual(runners.build_label(tequila), "v1.0.0 (release, exe 01234567)")
            self.assertEqual(runners.build_record(tequila)["kind"], "release")
            self.assertEqual(runners.build_record(tequila)["repo"], "example/tequila")
            self.assertEqual(runners.resolve({}, "tequila", "rel-v1.0.0-01234567").build_key, "rel-v1.0.0-01234567")
            with self.assertRaises(KeyError) as caught:
                runners.resolve({}, "tequila", "rel-v9.9.9-01234567")
            self.assertIn("has no build rel-v9.9.9-01234567", str(caught.exception))
            self.assertEqual(runners.runner_ids({}), ["my-vodka", "tequila", "kelvaroq"])

    def test_a_runner_record_without_a_profile_takes_the_detections(self):
        records = core_support.library_records()
        del records["tequila"]["runner"]["profile"]
        with core_support.stub_library(records):
            tequila = runners.resolve({}, "tequila")
        self.assertEqual((tequila.profile.name, tequila.prefix), ("larp-generic", "TEQUILA"))

    def test_a_runner_without_builds_or_prefix(self):
        records = core_support.library_records()
        records["tequila"]["runner"]["default_build"] = None
        records["my-vodka"]["builds"]["exe-0123456789ab"]["exe"].pop("prefix")
        records["my-vodka"]["runner"]["detected"].pop("prefix")
        records["my-vodka"]["runner"]["profile"] = "larp-generic"
        with core_support.stub_library(records):
            with self.assertRaises(KeyError) as caught:
                runners.resolve({}, "tequila")
            self.assertIn("has no build yet", str(caught.exception))
            with self.assertRaises(KeyError) as caught:
                runners.resolve({}, "my-vodka")
            self.assertIn("prefix is not recorded", str(caught.exception))

    def test_old_configuration_fake_and_kelvaroq(self):
        cfg = {"runners": {"kovak": {"exe": "D:\\build\\kovak\\kovak.exe", "cache_dir": "D:\\cache\\kovak"}}}
        kovak = runners.resolve(cfg, "kovak")
        self.assertEqual((kovak.kind, kovak.profile.name, kovak.prefix, kovak.build_key), ("configured", "kovak",
                                                                                          "KOVAK", None))
        self.assertEqual(runners.build_label(kovak), "configured exe")
        with self.assertRaises(KeyError):
            runners.resolve(cfg, "kovak", "rel-v1.0.0-01234567")
        with self.assertRaises(KeyError) as caught:
            runners.resolve(cfg, "vodka")
        self.assertIn("known: kovak, kelvaroq", str(caught.exception))
        fake = runners.resolve({"fake": True}, "vodka")
        self.assertEqual((fake.kind, fake.build_key, runners.build_label(fake)), ("fake", "fake", "fake build"))
        self.assertEqual(runners.runner_ids({"fake": True}), ["vodka", "kovak", "yotikz", "kelvaroq"])
        kelvaroq = runners.resolve({}, "kelvaroq")
        self.assertTrue(runners.is_kelvaroq(kelvaroq))
        self.assertTrue(runners.is_kelvaroq("kelvaroq"))
        self.assertFalse(runners.is_kelvaroq(fake))
        self.assertIsNone(kelvaroq.build_key)
        self.assertIs(runners.resolve({}, fake), fake)
        for bad in ("", None, 3):
            with self.assertRaises(KeyError):
                runners.resolve({}, bad)

    def test_the_library_comes_first_and_a_broken_one_does_not_crash(self):
        records = core_support.library_records()
        records["vodka"] = copy.deepcopy(records["my-vodka"])
        records["vodka"]["runner"]["id"] = "vodka"
        with core_support.stub_library(records):
            self.assertEqual(runners.resolve({"fake": True}, "vodka").kind, "library")
        library = core_support.stub_library_module()
        library.list_runners = mock.Mock(side_effect=RuntimeError("broken"))
        with mock.patch.dict(sys.modules, {"rbench.library": library}):
            self.assertEqual(runners.runner_ids({"fake": True}), ["vodka", "kovak", "yotikz", "kelvaroq"])


if __name__ == "__main__":
    unittest.main()
