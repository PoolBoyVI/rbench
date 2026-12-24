# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""runners.py: profiles, profile_for, resolve (library, old configuration, fake), profile_of_run, build labels,
and the table of the providers' traits with the lists derived from it."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import copy
import re
import unittest
from unittest import mock

import core_support
from rbench import runners


class Profiles(unittest.TestCase):

    def test_the_one_profile(self):
        self.assertEqual(list(runners.PROFILES), ["larp-generic"])
        generic = runners.PROFILES["larp-generic"]
        self.assertIs(generic, runners.GENERIC)
        self.assertEqual((generic.name, generic.startup_timeout_s, generic.accept_until_s), ("larp-generic", 1200, 600))
        self.assertTrue(generic.generic)
        self.assertFalse(hasattr(generic, "prefix"))
        self.assertFalse(hasattr(generic, "settings_table"))
        self.assertIs(generic.forbidden_suffixes, runners.FORBIDDEN_SUFFIXES)
        self.assertIsInstance(runners.FORBIDDEN_SUFFIXES, tuple)
        self.assertEqual(len(set(runners.FORBIDDEN_SUFFIXES)), len(runners.FORBIDDEN_SUFFIXES))
        self.assertEqual(len(runners.FORBIDDEN_SUFFIXES), 48)
        for suffix in ("UPSCALER", "GAME_DIR", "ULTRAWIDE", "FRAME_WARP_MAX_DEG", "REPLAY_UNPACED", "PROFILE",
                       "FRAME_CAP", "D3D12_DRED"):
            self.assertIn(suffix, runners.FORBIDDEN_SUFFIXES)

    def test_the_practice_runners(self):
        self.assertEqual(runners.PRACTICE_RUNNERS, ("alder", "birch", "spruce"))
        self.assertEqual(runners.ALL_RUNNERS, runners.PRACTICE_RUNNERS)
        self.assertEqual(runners.PRACTICE_PREFIXES, {"alder": "LARP", "birch": "BIRCH", "spruce": "SPRUCE"})
        self.assertEqual(list(runners.SOURCE_RUNNERS), ["alder", "birch", "spruce"])
        for name, definition in runners.SOURCE_RUNNERS.items():
            self.assertEqual((definition.name, definition.profile, definition.prefix, definition.exe_name,
                              definition.startup_timeout_s, definition.accept_until_s, definition.kind),
                             (name, runners.GENERIC, runners.PRACTICE_PREFIXES[name], name + ".exe", 1200, 600,
                              "configured"))
        for name in ("alder.exe", "birch.exe", "spruce.exe", "larp.exe"):
            self.assertIn(name, runners.FOREIGN_PROCESSES)

    def test_profile_for_the_detection(self):
        cases = [{"prefix": "LARP", "exe_name": "alder.exe"},
                 {"prefix": "LARP", "build_id": "ALDER-BUILD-ID:dev", "exe_name": "renamed.exe"},
                 {"prefix": "BIRCH", "exe_name": "birch.exe"},
                 {"prefix": "SPRUCE", "exe_name": "anything.exe"},
                 {"prefix": "TEQUILA", "exe_name": "tequila.exe"},
                 {"prefix": "LARP", "exe_name": "larp.exe"}]
        for detected in cases:
            with self.subTest(detected=detected):
                self.assertIs(runners.profile_for(detected), runners.GENERIC)
        for detected in ({}, {"prefix": ""}, {"ok": False, "reason": "not a PE file", "prefix": "LARP"}):
            with self.assertRaises(ValueError):
                runners.profile_for(detected)

    def test_profile_of_run(self):
        self.assertEqual(runners.profile_of_run({"schema": "rbench-run-2", "runner": {
            "name": "tequila", "profile": "larp-generic", "prefix": "TEQUILA"}}), ("larp-generic", "TEQUILA"))
        self.assertEqual(runners.profile_of_run({"schema": "rbench-run-2", "runner": {
            "name": "my-alder", "profile": "alder"}}), ("larp-generic", "LARP"))
        self.assertEqual(runners.profile_of_run({"schema": "rbench-run-2", "runner": {
            "name": "my-alder", "profile": "alder", "prefix": "MINE"}}), ("larp-generic", "MINE"))
        self.assertEqual(runners.profile_of_run({"schema": "rbench-run-2", "runner": {
            "name": "tequila", "profile": "larp-generic"}}), ("larp-generic", None))
        for name, expected in (("alder", ("larp-generic", "LARP")), ("birch", ("larp-generic", "BIRCH")),
                               ("spruce", ("larp-generic", "SPRUCE")), ("other", (None, None))):
            self.assertEqual(runners.profile_of_run({"schema": "rbench-run-1", "runner": {"name": name}}), expected)
        self.assertEqual(runners.profile_of_run({}), (None, None))
        self.assertEqual(runners.profile_of_run(None), (None, None))

    def test_how_a_run_started(self):
        # A new game only when the record's own save block says so, in the one word every module uses.
        self.assertEqual(runners.start_of_run({"save": {"start": "new_game"}}), "new_game")
        self.assertEqual(runners.start_of_run({"schema": "rbench-run-2", "provider": "shvi", "save": {
            "kind": "none", "start": "new_game", "sha256": None, "snapshot": None, "slots_before": []}}), "new_game")
        # Every record made before a record could say it started from a save, and so does every record that says
        # anything else, is damaged, or only looks like a new game (its provider's name, a save kind, no hash).
        for record in ({}, None, [], "new_game", 7,
                       {"schema": "rbench-run-1", "vendor": {"save_sha256": "5a7e00000001"}},
                       {"save": None}, {"save": {}}, {"save": "new_game"}, {"save": ["new_game"]},
                       {"save": {"kind": "own", "sha256": "5a7e00000001", "snapshot": "S1"}},
                       {"save": {"kind": "bundled", "sha256": None}},
                       {"save": {"kind": "none", "sha256": None}},
                       {"save": {"start": "save"}}, {"save": {"start": "new game"}}, {"save": {"start": "NEW_GAME"}},
                       {"save": {"start": " new_game"}}, {"save": {"start": None}}, {"save": {"start": True}},
                       {"save": {"start": 1}}, {"save": {"start": ["new_game"]}}, {"save": {"start": {"new_game": 1}}},
                       {"provider": "virage"}, {"provider": "virage", "input": "none"},
                       {"start": "new_game"},
                       {"hook_pack": {"provider": "virage", "flight_file": {"version": "0.7.3"}}},
                       {"mode": "timed", "save": {}}):
            with self.subTest(record=record):
                self.assertEqual(runners.start_of_run(record), "save")
        # The run records the repository holds all started from a save.
        import json
        fixtures = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
        seen = 0
        for folder, _dirs, files in os.walk(fixtures):
            if "run.json" in files:
                with open(os.path.join(folder, "run.json"), encoding="utf-8-sig") as handle:
                    self.assertEqual(runners.start_of_run(json.load(handle)), "save", folder)
                seen += 1
        self.assertGreater(seen, 15)

    def test_strip_prefixes_include_a_generic_runners_own(self):
        tequila = runners.RunnerDef("tequila", "Tequila", runners.PROFILES["larp-generic"], "TEQUILA",
                                    "tequila.exe", 1200, 600, "rel-v1.0.0-01234567")
        self.assertEqual(runners.strip_prefixes(), tuple(runners.ENV_STRIP_PREFIXES))
        self.assertEqual(runners.strip_prefixes(tequila)[-1], "TEQUILA_")
        self.assertEqual(runners.strip_prefixes(runners.get("alder")), tuple(runners.ENV_STRIP_PREFIXES))
        self.assertEqual(runners.ENV_STRIP_PREFIXES, ("LARP_", "BIRCH_", "SPRUCE_", "VICTORY_", "BENCHMARK_", "VISE_",
                                                      "VIRAGE_", "VKD3D_", "RBENCH_"))
        self.assertEqual(tequila.var("DATA_DIR"), "TEQUILA_DATA_DIR")

    def test_inherited_variables_of_the_flight_file_never_reach_a_runner(self):
        # VIrage's flight file reads its switches from the game's environment: one left over in the user's
        # session would make it scout a route, or count inside the game, instead of flying.
        for runner in (None, runners.get("birch")):
            strip = runners.strip_prefixes(runner)
            for name in ("VIRAGE_SCOUT", "VIRAGE_FLIGHT", "virage_scout", "BENCHMARK_METRICS_DIR"):
                self.assertTrue(name.upper().startswith(strip), name)
            self.assertFalse("VIRAGEX_OTHER".startswith(strip))

    def test_variables_the_harness_never_sets(self):
        self.assertEqual(runners.FORBIDDEN_RUNNER_SUFFIXES, ("MODS_DIR", "NO_MODS"))
        self.assertEqual(runners.FORBIDDEN_VARIABLES, (
            "BENCHMARK_FRAME_FILE", "BENCHMARK_POST_PHYSICS_TICK", "BENCHMARK_METRICS_DIR", "VIRAGE_SCOUT",
            "BENCHMARK_SCOUT_DIR"))
        # What a flight with VIrage's flight file needs is not among them.
        for name in ("RBENCH_PROXY", "RBENCH_HOOK_DLL", "RBENCH_HOOK_ENTRY", "RBENCH_PROXY_LOG", "VIRAGE_FLIGHT",
                     "BENCHMARK_BOOT_FALLBACK", "BENCHMARK_GAME_EXE", "BENCHMARK_RUN_DIR", "BENCHMARK_PASS_COUNT"):
            self.assertNotIn(name, runners.FORBIDDEN_VARIABLES)

    def test_the_mapped_line_has_a_name_and_stays_the_first_progress_marker(self):
        self.assertEqual(runners.MAPPED_MARKER, "mapped at ")
        self.assertEqual(runners.LOG_MARKERS[0], ("mapped at ", "title image mapped", False))
        self.assertEqual(runners.progress_marker("mapped at      0x7ffeb1830000 (preferred 0x140000000)"),
                         (0, "title image mapped", False))
        # The name is the same text the progress output looks for, not a second copy of it.
        self.assertIs(runners.LOG_MARKERS[0][0], runners.MAPPED_MARKER)


class Providers(unittest.TestCase):
    """The table of the providers' traits, and the lists that are derived from it."""

    def test_the_lists_are_what_they_were_plus_the_new_provider_at_the_end(self):
        # Before the table these were three literals: ("shvi", "vise"), ("keys", "script") and
        # {"shvi": "keys", "vise": "script"}. With the new provider's row left out the table gives exactly those.
        old = [row for row in runners.PROVIDER_TRAITS.values() if row.name != "virage"]
        self.assertEqual(tuple(row.name for row in old), ("shvi", "vise"))
        self.assertEqual(tuple(dict.fromkeys(method for row in old for method in row.inputs)), ("keys", "script"))
        self.assertEqual({row.name: row.inputs[0] for row in old}, {"shvi": "keys", "vise": "script"})
        # What jobs, the saved defaults and the window take is exactly the old lists.
        self.assertEqual(runners.JOB_PROVIDERS, ("shvi", "vise"))
        self.assertEqual(runners.JOB_INPUT_METHODS, ("keys", "script"))
        # The command line's lists: the old values first and in their old order, the new ones last.
        self.assertEqual(runners.PROVIDERS, ("shvi", "vise", "virage"))
        self.assertEqual(runners.INPUT_METHODS, ("keys", "script", "none"))
        self.assertEqual(runners.DEFAULT_INPUT, {"shvi": "keys", "vise": "script", "virage": "none"})
        self.assertEqual(runners.DEFAULT_PROVIDER, "shvi")
        for derived in (runners.PROVIDERS, runners.INPUT_METHODS, runners.JOB_PROVIDERS, runners.JOB_INPUT_METHODS):
            self.assertIsInstance(derived, tuple)
        self.assertEqual(list(runners.PROVIDER_TRAITS), list(runners.PROVIDERS))

    def test_the_three_rows(self):
        row, words = runners.ProviderTraits, runners.HookWords
        self.assertEqual(runners.traits("shvi"), row(
            name="shvi", start="save", presses_accept=True, nudges_camera=True, inputs=("keys", "script"),
            host="shvi", proxy=True, needs="hook_pack", container_required=True,
            hook_words=words("before the hook was up", "hook ready (shvi)"), offered_to_jobs=True))
        self.assertEqual(runners.traits("vise"), row(
            name="vise", start="save", presses_accept=True, nudges_camera=True, inputs=("script",),
            host="vise", proxy=False, needs="hook_pack+vise", container_required=True,
            hook_words=words("before the hook was up", "hook ready (vise)"), offered_to_jobs=True))
        # The new start: a new game, nothing pressed, the default provider's host folder, the command line only.
        new = runners.traits("virage")
        self.assertEqual((new.start, new.presses_accept, new.nudges_camera, new.inputs, new.host, new.proxy,
                          new.needs, new.container_required, new.offered_to_jobs),
                         ("new_game", False, False, ("none",), "shvi", True, "flight_file", False, False))
        self.assertEqual(new.hook_words, words("before the flight file had changed the game",
                                               "the flight file changed the game"))
        # No provider named means the default one. A name that is none is an error in plain words.
        self.assertIs(runners.traits(), runners.PROVIDER_TRAITS["shvi"])
        self.assertIs(runners.traits(None), runners.traits("shvi"))
        for unknown in ("luau", "", "SHVI", 3, ["shvi"]):
            with self.assertRaises(KeyError) as caught:
                runners.traits(unknown)
            self.assertEqual(str(caught.exception), "unknown provider %r" % (unknown,))

    def test_every_row_fits_the_others(self):
        import dataclasses
        self.assertEqual(runners.STARTS, ("save", "new_game"))
        self.assertEqual((runners.START_SAVE, runners.START_NEW_GAME), runners.STARTS)
        self.assertEqual(runners.NEEDS, ("hook_pack", "hook_pack+vise", "flight_file"))
        for name, row in runners.PROVIDER_TRAITS.items():
            with self.subTest(provider=name):
                self.assertEqual(row.name, name)
                self.assertIn(row.start, runners.STARTS)
                self.assertIn(row.needs, runners.NEEDS)
                self.assertIsInstance(row.inputs, tuple)
                self.assertTrue(row.inputs)
                self.assertEqual(len(set(row.inputs)), len(row.inputs))
                for method in row.inputs:
                    self.assertIn(method, runners.INPUT_METHODS)
                self.assertEqual(runners.DEFAULT_INPUT[name], row.inputs[0])
                # A host folder belongs to a provider that uses its own: there is no chain to follow.
                owner = runners.PROVIDER_TRAITS[row.host]
                self.assertEqual(owner.host, owner.name)
                # Two providers can share a folder only when both keep rbench's own proxy beside the program.
                if owner is not row:
                    self.assertTrue(row.proxy and owner.proxy)
                for words in (row.hook_words.before, row.hook_words.ready):
                    self.assertTrue(isinstance(words, str) and words.strip() == words and words)
                for field in ("presses_accept", "nudges_camera", "proxy", "container_required", "offered_to_jobs"):
                    self.assertIsInstance(getattr(row, field), bool, field)
                with self.assertRaises(dataclasses.FrozenInstanceError):
                    row.start = "save"
        # The settings' default must be something a job can fly, and every input method has a provider.
        self.assertTrue(runners.traits(runners.DEFAULT_PROVIDER).offered_to_jobs)
        self.assertIn(runners.DEFAULT_INPUT[runners.DEFAULT_PROVIDER], runners.JOB_INPUT_METHODS)
        # The input that presses nothing belongs to the provider that starts a new game, and to no other.
        self.assertEqual([name for name, row in runners.PROVIDER_TRAITS.items() if "none" in row.inputs], ["virage"])
        self.assertEqual([name for name, row in runners.PROVIDER_TRAITS.items() if row.start == "new_game"],
                         ["virage"])

    def test_the_words_for_a_start_are_the_routes_and_the_records(self):
        from rbench import route
        self.assertEqual(sorted(route.STARTS), sorted(runners.STARTS))
        self.assertEqual(route.DEFAULT_START, runners.START_SAVE)
        for start in runners.STARTS:
            self.assertEqual(runners.start_of_run({"save": {"start": start}}), start)
        # A record that says nothing started from a save, whatever its provider is called.
        self.assertEqual(runners.start_of_run({"provider": "virage"}), runners.START_SAVE)

    def test_the_saved_defaults_take_what_jobs_take_and_nothing_else(self):
        from rbench import config
        self.assertEqual(config.PROVIDERS, runners.JOB_PROVIDERS)
        self.assertEqual(config.INPUTS, runners.JOB_INPUT_METHODS)
        self.assertNotIn("virage", config.PROVIDERS)
        self.assertNotIn("none", config.INPUTS)
        defaults = config.default_settings()["defaults"]
        self.assertEqual((defaults["provider"], defaults["input"]), ("shvi", "keys"))
        self.assertEqual(defaults["provider"], runners.DEFAULT_PROVIDER)
        self.assertEqual(defaults["input"], runners.DEFAULT_INPUT[runners.DEFAULT_PROVIDER])

    def test_the_window_offers_what_jobs_take_and_nothing_else(self):
        # The Run form and Settings each hold two written-out lists. They are the lists jobs take: the new
        # provider and the input that presses nothing are offered by the command line only.
        views = os.path.join(core_support.REPO, "rbench", "web", "views")
        seen = 0
        for name in ("run.js", "settings.js"):
            with open(os.path.join(views, name), "r", encoding="utf-8") as handle:
                text = handle.read()
            for label, wanted in (("Flight hook", runners.JOB_PROVIDERS), ("Input", runners.JOB_INPUT_METHODS),
                                  ("Input method", runners.JOB_INPUT_METHODS)):
                for found in re.finditer(r'RB\.select\("%s", \[(\[.*?\])\], ' % re.escape(label), text):
                    with self.subTest(file=name, select=label):
                        self.assertEqual(tuple(re.findall(r'\["([^"]*)", "', found.group(1))), wanted)
                    seen += 1
            # What the page falls back to when the settings name nothing.
            for key, wanted in (("provider", runners.DEFAULT_PROVIDER),
                                ("input", runners.DEFAULT_INPUT[runners.DEFAULT_PROVIDER])):
                for found in re.finditer(r'\bd\.%s \|\| "([^"]*)"' % key, text):
                    self.assertEqual(found.group(1), wanted, name)
                    seen += 1
        self.assertEqual(seen, 8, "two selects and two fall-back values in each of the two pages")


class Resolve(unittest.TestCase):

    def test_library_runners_by_prefix(self):
        with core_support.stub_library():
            mine = runners.resolve({}, "my-alder")
            tequila = runners.resolve({}, "tequila")
            self.assertEqual((mine.name, mine.display_name, mine.profile.name, mine.prefix, mine.exe_name,
                              mine.build_key, mine.kind),
                             ("my-alder", "alder (my fork)", "larp-generic", "LARP", "alder.exe",
                              "exe-0123456789ab", "library"))
            self.assertEqual((mine.startup_timeout_s, mine.accept_until_s), (1200, 600))
            self.assertEqual((tequila.profile.name, tequila.prefix, tequila.exe_name, tequila.startup_timeout_s),
                             ("larp-generic", "TEQUILA", "tequila.exe", 1200))
            self.assertEqual(runners.build_label(mine), "alder.exe (picked, exe 01234567)")
            self.assertEqual(runners.build_label(tequila), "v1.0.0 (release, exe 01234567)")
            self.assertEqual(runners.build_record(tequila)["kind"], "release")
            self.assertEqual(runners.build_record(tequila)["repo"], "example/tequila")
            self.assertEqual(runners.resolve({}, "tequila", "rel-v1.0.0-01234567").build_key, "rel-v1.0.0-01234567")
            with self.assertRaises(KeyError) as caught:
                runners.resolve({}, "tequila", "rel-v9.9.9-01234567")
            self.assertIn("has no build rel-v9.9.9-01234567", str(caught.exception))
            self.assertEqual(runners.runner_ids({}), ["my-alder", "tequila"])

    def test_a_runner_record_without_a_profile_takes_the_detections(self):
        records = core_support.library_records()
        del records["tequila"]["runner"]["profile"]
        with core_support.stub_library(records):
            tequila = runners.resolve({}, "tequila")
        self.assertEqual((tequila.profile.name, tequila.prefix), ("larp-generic", "TEQUILA"))

    def test_a_runner_without_builds_or_prefix(self):
        records = core_support.library_records()
        records["tequila"]["runner"]["default_build"] = None
        records["my-alder"]["builds"]["exe-0123456789ab"]["exe"].pop("prefix")
        records["my-alder"]["runner"]["detected"].pop("prefix")
        records["my-alder"]["runner"]["profile"] = "larp-generic"
        with core_support.stub_library(records):
            with self.assertRaises(KeyError) as caught:
                runners.resolve({}, "tequila")
            self.assertIn("has no build yet", str(caught.exception))
            with self.assertRaises(KeyError) as caught:
                runners.resolve({}, "my-alder")
            self.assertIn("prefix is not recorded", str(caught.exception))

    def test_old_configuration_and_fake(self):
        cfg = {"runners": {"birch": {"exe": "D:\\build\\birch\\birch.exe", "cache_dir": "D:\\cache\\birch"}}}
        birch = runners.resolve(cfg, "birch")
        self.assertEqual((birch.kind, birch.profile.name, birch.prefix, birch.build_key),
                         ("configured", "larp-generic", "BIRCH", None))
        self.assertEqual(runners.build_label(birch), "configured exe")
        with self.assertRaises(KeyError):
            runners.resolve(cfg, "birch", "rel-v1.0.0-01234567")
        with self.assertRaises(KeyError) as caught:
            runners.resolve(cfg, "alder")
        self.assertIn("known: birch)", str(caught.exception))
        fake = runners.resolve({"fake": True}, "alder")
        self.assertEqual((fake.kind, fake.build_key, runners.build_label(fake)), ("fake", "fake", "fake build"))
        self.assertEqual(runners.runner_ids({"fake": True}), ["alder", "birch", "spruce"])
        self.assertIs(runners.resolve({}, fake), fake)
        for bad in ("", None, 3):
            with self.assertRaises(KeyError):
                runners.resolve({}, bad)

    def test_the_library_comes_first_and_a_broken_one_does_not_crash(self):
        records = core_support.library_records()
        records["alder"] = copy.deepcopy(records["my-alder"])
        records["alder"]["runner"]["id"] = "alder"
        with core_support.stub_library(records):
            self.assertEqual(runners.resolve({"fake": True}, "alder").kind, "library")
        library = core_support.stub_library_module()
        library.list_runners = mock.Mock(side_effect=RuntimeError("broken"))
        with mock.patch.dict(sys.modules, {"rbench.library": library}):
            self.assertEqual(runners.runner_ids({"fake": True}), ["alder", "birch", "spruce"])


if __name__ == "__main__":
    unittest.main()
