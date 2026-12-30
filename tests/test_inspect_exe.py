# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""inspect_exe: the static runner detection of design 4.2 on synthetic PE images built in the test (pe_builder);
nothing is ever started. The one profile for every prefix, the refusals, the build-id and prefix rules, damaged files
and the D3D12Core.dll version reader."""
import os
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "pe"))

from rbench import inspect_exe  # noqa: E402
import pe_builder  # noqa: E402

ALDER_ID = b"LIMITALDER-BUILD-ID:dev;"
BIRCH_ID = b"BIRCH-BUILD-ID:0f331e0aa1b2-20261201120000;"


def inspect(data, name="runner.exe"):
    return inspect_exe.inspect_bytes(data, name)


class ProfileTable(unittest.TestCase):
    """One profile, whatever the prefix, the build id and the name."""

    def test_larp_with_a_known_build_id(self):
        found = inspect(pe_builder.runner_pe("LARP", ALDER_ID), "my-runner.exe")
        self.assertTrue(found["ok"], found["reason"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["prefix"], "LARP")
        self.assertEqual(found["build_id"], "ALDER:dev")
        self.assertEqual(found["family"], "larp")

    def test_larp_without_build_id(self):
        found = inspect(pe_builder.runner_pe("LARP", None), "alder.exe")
        self.assertTrue(found["ok"], found["reason"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertIn("no build id", " ".join(found["warnings"]))
        # A release's tag or a git commit names the build: nobody is told to type a version then.
        self.assertNotIn("no build id", " ".join(inspect_exe.named_warnings(found)))
        self.assertEqual(inspect_exe.named_warnings(found, False), found["warnings"])

    def test_a_prefix_with_its_own_build_id(self):
        found = inspect(pe_builder.runner_pe("BIRCH", BIRCH_ID), "birch.exe")
        self.assertTrue(found["ok"], found["reason"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["prefix"], "BIRCH")
        self.assertEqual(found["build_id"], "BIRCH:0f331e0aa1b2-20261201120000")

    def test_a_program_with_pipeline_lists(self):
        older = inspect(pe_builder.runner_pe("SPRUCE", None, extra=[pe_builder.NEEDS_SHADERS]), "spruce.exe")
        self.assertTrue(older["features"]["needs_shader_replace"])
        found = inspect(pe_builder.runner_pe("SPRUCE", None, extra=[b"pipeline-lists"]), "spruce.exe")
        self.assertFalse(found["features"]["needs_shader_replace"])
        self.assertTrue(found["ok"], found["reason"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["prefix"], "SPRUCE")
        self.assertTrue(found["features"]["pipeline_lists"])

    def test_the_command_line_says_whether_a_runner_can_be_flown(self):
        # Live test: a tester had to call the module by hand to learn whether rbench can fly a runner.
        import io
        import json
        try:
            from rbench import cli
        except (ImportError, AttributeError, OSError) as error:
            self.skipTest("the command line needs Windows: %s" % error)
        folder = tempfile.mkdtemp(prefix="rbench-inspect-cli-")
        self.addCleanup(shutil.rmtree, folder, True)
        good = os.path.join(folder, "juniper.exe")
        with open(good, "wb") as handle:
            handle.write(pe_builder.runner_pe("JUNIPER", None))
        out = io.StringIO()
        self.assertEqual(cli.cmd_inspect(good, out), 0)
        text = out.getvalue()
        self.assertIn("rbench can fly this runner (profile larp-generic)", text)
        self.assertEqual(json.loads(text[:text.rindex("}") + 1])["prefix"], "JUNIPER")
        other = os.path.join(folder, "notes.exe")
        with open(other, "wb") as handle:
            handle.write(b"not a program")
        out = io.StringIO()
        self.assertEqual(cli.cmd_inspect(other, out), 1)
        self.assertIn("rbench can", out.getvalue())
        out = io.StringIO()
        self.assertEqual(cli.cmd_inspect(os.path.join(folder, "missing.exe"), out), 2)
        self.assertEqual(cli.build_parser().parse_args(["inspect", good]).program, good)

    def test_other_prefix_is_generic(self):
        found = inspect(pe_builder.runner_pe("JUNIPER", None), "juniper.exe")
        self.assertTrue(found["ok"], found["reason"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["prefix"], "JUNIPER")
        self.assertNotIn("generic profile", " ".join(found["warnings"]))     # every runner has it: no warning

    def test_larp_with_another_build_id_and_name_is_generic(self):
        found = inspect(pe_builder.runner_pe("LARP", b"LIMITMEZCAL-BUILD-ID:1.0;"), "mezcal.exe")
        self.assertEqual(found["profile"], "larp-generic")

    def test_larp_with_the_build_id_of_another_prefix_is_generic(self):
        found = inspect(pe_builder.runner_pe("LARP", BIRCH_ID), "runner.exe")
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["prefix"], "LARP")

    def test_profile_name_is_always_the_one_profile(self):
        self.assertEqual(inspect_exe.profile_name("LARP", "ALDER:dev", "x.exe"), "larp-generic")
        self.assertEqual(inspect_exe.profile_name("larp", None, "ALDER.EXE"), "larp-generic")
        self.assertEqual(inspect_exe.profile_name("BIRCH", None, "x.exe"), "larp-generic")
        self.assertEqual(inspect_exe.profile_name("SPRUCE", None, "x.exe"), "larp-generic")
        self.assertEqual(inspect_exe.profile_name("LARP", "?:1", "x.exe"), "larp-generic")
        self.assertIsNone(inspect_exe.profile_name(None, "ALDER:dev", "alder.exe"))


class Refusals(unittest.TestCase):
    """Programs rbench cannot fly are refused with a plain reason."""

    def assert_refused(self, data, words, name="runner.exe"):
        found = inspect(data, name)
        self.assertFalse(found["ok"])
        self.assertIsNone(found["profile"])
        self.assertTrue(found["reason"].startswith("not a runner rbench can fly: "), found["reason"])
        self.assertIn(words, found["reason"])
        return found

    def test_no_d3d12_export(self):
        self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, sdk_version=None), "no D3D12SDKVersion export")

    def test_no_static_xinput(self):
        found = self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, xinput=False), "xinput1_4.dll is not a "
                                    "static import")
        self.assertNotIn("delay", found["reason"])

    def test_delay_loaded_xinput_only(self):
        found = self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True),
                                    "only delay-loaded")
        self.assertTrue(found["xinput_delay_loaded"])

    def test_delay_loaded_xinput_that_the_program_loads_itself_is_accepted(self):
        # Live: a runner delay-loads xinput1_4.dll on purpose and loads the copy beside it by its own code before
        # the game starts; rbench refused it. The message it logs when that load fails is the evidence.
        data = pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True,
                                    extra=[b"XInput proxy failed to load"])
        found = inspect(data, "alder.exe")
        self.assertTrue(found["ok"], found["reason"])
        self.assertFalse(found["imports_xinput"])
        self.assertTrue(found["features"]["xinput_self_load"])
        self.assertTrue(any("by its own code" in text for text in found["warnings"]), found["warnings"])
        # The message alone, without any import of the library, is not enough.
        alone = pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, extra=[b"XInput proxy failed to load"])
        self.assert_refused(alone, "not a static import")
        # A static import needs no such evidence and gets no such warning.
        plain = inspect(pe_builder.runner_pe("LARP", ALDER_ID), "alder.exe")
        self.assertFalse(any("by its own code" in text for text in plain["warnings"]))

    def test_no_prefix(self):
        self.assert_refused(pe_builder.runner_pe(None, ALDER_ID), "no environment prefix")

    def test_too_few_prefixed_variables(self):
        data = pe_builder.runner_pe("LARP", None, suffixes=("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE"))
        self.assert_refused(data, "no environment prefix")

    def test_four_of_six_variables_are_enough(self):
        data = pe_builder.runner_pe("LARP", ALDER_ID, suffixes=("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE",
                                                                  "INPUT_SCRIPT"))
        self.assertTrue(inspect(data)["ok"])

    def test_x86_program(self):
        self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, machine=0x14C, pe32_plus=False),
                            "not a 64-bit x64 program (machine x86)")

    def test_arm64_program(self):
        self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, machine=0xAA64), "machine arm64")

    def test_pe32_header_on_x64_machine(self):
        self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, pe32_plus=False), "not a 64-bit x64 program")

    def test_dll(self):
        self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID, dll=True), "a DLL, not a program")

    def test_launcher_without_anything(self):
        data = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], strings=[b"Launcher for something"],
                                   subsystem=2)
        found = self.assert_refused(data, "no D3D12SDKVersion export", "launcher.exe")
        self.assertIn("xinput1_4.dll", found["reason"])
        self.assertIn("no environment prefix", found["reason"])

    def test_not_mz(self):
        self.assert_refused(b"#!/bin/sh\necho hello\n", "no MZ header", "script.exe")

    def test_empty_file(self):
        self.assert_refused(b"", "not a Windows program")

    def test_truncated_headers(self):
        self.assert_refused(pe_builder.runner_pe("LARP", ALDER_ID)[:300], "damaged")

    def test_truncated_sections_never_raise(self):
        data = pe_builder.runner_pe("LARP", ALDER_ID)
        for cut in range(0x80, len(data), 97):
            found = inspect(data[:cut])
            self.assertIn("ok", found)
            if not found["ok"]:
                self.assertTrue(found["reason"].startswith("not a runner rbench can fly"))

    def test_bad_pe_signature(self):
        data = bytearray(pe_builder.runner_pe("LARP", ALDER_ID))
        data[0x80:0x84] = b"NE\0\0"
        self.assert_refused(bytes(data), "not a runner rbench can fly")

    def test_lfanew_out_of_range(self):
        data = bytearray(pe_builder.runner_pe("LARP", ALDER_ID))
        data[0x3C:0x40] = (0x7FFFFFF0).to_bytes(4, "little")
        self.assert_refused(bytes(data), "not a runner rbench can fly")

    def test_directory_pointing_outside_the_file(self):
        data = bytearray(pe_builder.runner_pe("LARP", ALDER_ID))
        # The export directory entry of the PE32+ optional header: offset 0x80 + 4 + 20 + 112.
        at = 0x80 + 4 + 20 + 112
        data[at:at + 4] = (0x7FFF0000).to_bytes(4, "little")
        found = inspect(bytes(data))
        self.assertFalse(found["ok"])
        self.assertIn("D3D12SDKVersion", found["reason"])


LATE_WORDS = ("This runner loads its controller file too late for rbench's flight, so rbench cannot fly it on the "
              "camera route.")
TIMED_WORDS = ('You can still measure it: start the game yourself and record a timed run on the Run tab, under "Timed '
               'run: any runner, played by hand".')
SETTINGS_WORDS = ("This program does not read the settings rbench gives a runner, so rbench cannot fly it on the "
                  "camera route.")
OWN_PROGRAM_WORDS = ("Pick the runner's own program in the folder where it is installed (Pick program), or add the "
                     "release's main Windows zip (Download release).")
OTHER_ZIP_WORDS = ("Add another Windows zip of the release if it has one (Download release), or pick the runner's own "
                   "program in the folder where it is installed (Pick program).")
LAUNCHER_WORDS = ("Start the launcher yourself: it may set the runner up on this PC. Then add the runner's own program "
                  "with Pick program. An older release may still hold that program.")
ZIP_LAUNCHER_WORDS = ("Add another Windows zip of the release if it has one (Download release). If not, start the "
                      "launcher yourself: it may set the runner up on this PC. Then add the runner's own program with "
                      "Pick program. An older release may still hold that program.")


def page(*parts):
    """A file of the repository with every run of white space as one blank (a sentence may be broken anywhere)."""
    with open(os.path.join(os.path.dirname(HERE), *parts), encoding="utf-8") as handle:
        return " ".join(handle.read().split())


class PlainWords(unittest.TestCase):
    """What a user reads first when rbench can fly none of the programs: one sentence chosen from what the programs
    are, then what to do. A picked program, a release's zip and a program built from source get the same words."""

    def setUp(self):
        other = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2)
        self.late = inspect(pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True), "alder.exe")
        self.never = inspect(pe_builder.runner_pe("LARP", ALDER_ID, xinput=False), "alder-v2.exe")
        self.no_settings = inspect(pe_builder.runner_pe(None, ALDER_ID), "birch.exe")
        self.launcher = inspect(other, "launcher.exe")
        self.installer = inspect(other, "alder-setup.exe")
        self.updater = inspect(other, "Alder-Updater.exe")
        self.uninstaller = inspect(other, "unins000.exe")
        self.tool = inspect(other, "spruce.exe")
        self.narrow = inspect(pe_builder.runner_pe("LARP", ALDER_ID, machine=0x14C, pe32_plus=False), "alder32.exe")
        self.arm = inspect(pe_builder.runner_pe("LARP", ALDER_ID, machine=0xAA64), "alder-arm.exe")
        self.damaged = inspect(b"not a program", "alder.exe")
        self.runner = inspect(pe_builder.runner_pe("LARP", ALDER_ID), "alder.exe")

    def words(self, *detections, one=False):
        return inspect_exe.refusal_words(list(detections), one)

    def test_a_runner_that_loads_its_controller_file_too_late(self):
        # Live: a release's main zip held the runner, a second build of it, a launcher and an installer. The runner
        # takes its controllers another way, so the refusal was right, but nobody could read why.
        wanted = {"cause": "late", "headline": LATE_WORDS, "advice": TIMED_WORDS}
        self.assertEqual(self.late["problems"], [self.late["reason"][len("not a runner rbench can fly: "):]])
        self.assertIn("only delay-loaded", self.late["reason"])
        self.assertEqual(self.words(self.late, one=True), wanted)                # picked, or built from source
        self.assertEqual(self.words(self.late, self.never, self.launcher, self.installer), wanted)    # a release
        self.assertEqual(self.words(self.never, one=True), wanted)

    def test_a_file_without_any_runner_says_what_it_holds(self):
        def headline(*detections):
            found = self.words(*detections)
            self.assertEqual((found["cause"], found["advice"]),
                             ("none", ZIP_LAUNCHER_WORDS if self.launcher in detections else OTHER_ZIP_WORDS))
            return found["headline"]

        # Live: a release's update zip, which holds an updater and nothing else.
        self.assertEqual(headline(self.updater), "This file holds no runner program, only an updater.")
        self.assertEqual(headline(self.launcher, self.installer),
                         "This file holds no runner program, only a launcher and an installer.")
        self.assertEqual(headline(self.launcher, self.installer, self.launcher, self.narrow, self.uninstaller),
                         "This file holds no runner program, only launchers, an installer, a 32-bit program and an "
                         "uninstaller.")
        self.assertEqual(headline(self.arm, self.arm), "This file holds no runner program, only programs for another "
                                                       "kind of processor.")
        # A program whose name and processor tell nothing is not guessed at. rbench knows no runner by name, so the
        # words are the window's own: of a kind rbench can fly.
        for unknown in (self.tool, self.damaged):
            self.assertEqual(headline(self.installer, unknown),
                             "This file holds no runner program of a kind rbench can fly.")
            # Live: a release's main zip that holds a launcher and tools. The launcher makes the runner on the user's
            # PC, but he was told to pick the main zip.
            self.assertEqual(headline(unknown, self.launcher, unknown),
                             "This file holds a launcher, but no runner program of a kind rbench can fly.")
            self.assertEqual(headline(self.launcher, unknown, self.launcher),
                             "This file holds launchers, but no runner program of a kind rbench can fly.")
        self.assertEqual(headline(), "This file holds no program at all.")

    def test_one_program_that_is_no_runner(self):
        def headline(detection):
            found = self.words(detection, one=True)
            self.assertEqual((found["cause"], found["advice"]),
                             ("none", LAUNCHER_WORDS if detection is self.launcher else OWN_PROGRAM_WORDS))
            return found["headline"]

        self.assertEqual(headline(self.launcher), "This program is a launcher, not a runner.")
        self.assertEqual(headline(self.installer), "This program is an installer, not a runner.")
        # The processor tells as much of one program as it does of a zip's. Such a program may be a build of a
        # runner, so it is not called none.
        self.assertEqual(headline(self.narrow), "This is a 32-bit program, so rbench cannot fly it.")
        self.assertEqual(headline(self.arm), "This is a program for another kind of processor, so rbench cannot fly "
                                             "it.")
        self.assertEqual(headline(inspect(pe_builder.build_pe(imports=["kernel32.dll"], machine=0x14C,
                                                              pe32_plus=False), "alder-setup.exe")),
                         "This program is an installer, not a runner.")          # the name tells more
        # A program that nothing is known of may be a runner of a kind rbench has never seen.
        self.assertEqual(headline(self.tool), "This program is not a runner of a kind rbench can fly.")
        self.assertEqual(headline(self.damaged), "This file is not a program rbench can read.")
        self.assertEqual(headline(inspect_exe.inspect(os.path.join(HERE, "no-such-folder", "alder.exe"))),
                         "This file is not a program rbench can read.")

    def test_only_a_launcher_that_starts_here_is_one_to_start(self):
        made = {"arm": pe_builder.build_pe(imports=["kernel32.dll"], machine=0xAA64), "damaged": b"not a program",
                "narrow": pe_builder.build_pe(imports=["kernel32.dll"], machine=0x14C, pe32_plus=False)}
        for name, data in made.items():
            with self.subTest(name):
                found, starts = inspect(data, "alder-launcher.exe"), name == "narrow"
                self.assertEqual(self.words(found, one=True)["advice"], LAUNCHER_WORDS if starts else OWN_PROGRAM_WORDS)
                self.assertEqual(self.words(found, self.arm)["advice"],
                                 ZIP_LAUNCHER_WORDS if starts else OTHER_ZIP_WORDS)

    def test_a_program_without_a_runners_settings(self):
        wanted = {"cause": "settings", "headline": SETTINGS_WORDS, "advice": TIMED_WORDS}
        self.assertEqual(self.words(self.no_settings, one=True), wanted)
        neither = inspect(pe_builder.runner_pe(None, ALDER_ID, xinput=False), "birch.exe")
        self.assertEqual(len(neither["problems"]), 2)
        self.assertEqual(self.words(neither, self.launcher), wanted)
        # A launcher that draws with Direct3D 12 has the export too: its name says what it is.
        drawing = inspect(pe_builder.runner_pe(None, ALDER_ID), "birch-launcher.exe")
        self.assertEqual(drawing["problems"], self.no_settings["problems"])
        self.assertEqual(self.words(drawing)["headline"], "This file holds no runner program, only a launcher.")
        self.assertEqual(self.words(drawing, one=True)["headline"], "This program is a launcher, not a runner.")
        # A runner in every respect but the controller file is one whatever its name.
        named = inspect(pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True), "alder-launcher.exe")
        self.assertEqual(self.words(named, one=True)["cause"], "late")

    def test_the_order_when_several_causes_meet(self):
        # The program nearest to a runner is what the file is about, wherever it stands in the list.
        for programs in ((self.late, self.launcher), (self.launcher, self.late),
                         (self.updater, self.no_settings, self.late, self.narrow)):
            self.assertEqual(self.words(*programs)["cause"], "late")
            self.assertEqual(self.words(*programs)["headline"], LATE_WORDS)
        for programs in ((self.no_settings, self.launcher), (self.installer, self.damaged, self.no_settings)):
            self.assertEqual(self.words(*programs)["cause"], "settings")
        # A program rbench can fly is no part of a refusal.
        self.assertEqual(self.words(self.runner, self.launcher)["headline"],
                         "This file holds no runner program, only a launcher.")

    def test_the_technical_reasons_follow_as_details(self):
        reason = self.late["reason"]
        self.assertTrue(reason.startswith("not a runner rbench can fly: xinput1_4.dll is not a static import"), reason)
        self.assertEqual(inspect_exe.refusal_text([self.late], reason, one=True),
                         "%s %s Details: %s" % (LATE_WORDS, TIMED_WORDS, reason))
        listed = "launcher.exe: %s; alder.exe: %s" % (self.launcher["reason"], self.late["reason"])
        self.assertEqual(inspect_exe.refusal_text([self.launcher, self.late], listed),
                         "%s %s Details: %s" % (LATE_WORDS, TIMED_WORDS, listed))
        self.assertEqual(inspect_exe.with_details("Plain words.", ""), "Plain words.")
        self.assertEqual(inspect_exe.with_details("Plain words.", "the reason"), "Plain words. Details: the reason")

    def test_the_words_are_plain_and_name_no_program(self):
        cases = [self.words(self.late), self.words(self.no_settings), self.words(), self.words(self.tool),
                 self.words(self.launcher, self.updater, self.narrow, self.arm, self.uninstaller, self.installer)]
        cases += [self.words(found, one=True) for found in (self.late, self.launcher, self.tool, self.damaged,
                                                            self.narrow, self.arm)]
        for found in cases:
            with self.subTest(headline=found["headline"]):
                text = "%s %s" % (found["headline"], found["advice"])
                self.assertTrue(found["headline"].startswith("This "), found["headline"])
                self.assertTrue(found["headline"].endswith(".") and found["advice"].endswith("."), text)
                self.assertNotRegex(text, r"(?i)xinput|\.dll|\.exe|d3d12|export|import|prefix|[A-Z]{3,}_[A-Z_]{3,}")
                for name in ("alder", "birch", "spruce"):
                    self.assertNotIn(name, text.lower())
                self.assertNotIn("Details", text)

    def test_the_words_name_the_places_of_the_window_as_it_does(self):
        # The advice sends the user to a card of the Run tab and to two tabs of the Add runner dialog, by the words
        # shown there.
        self.assertEqual(inspect_exe.TIMED_CARD, "Timed run: any runner, played by hand")
        self.assertIn('"%s"' % inspect_exe.TIMED_CARD, page("rbench", "web", "views", "run.js"))
        self.assertIn('["run", "Run"]', page("rbench", "web", "app.js"))
        dialog = page("rbench", "web", "views", "runners.js")
        self.assertIn('["pick", "Pick program"], ["release", "Download release"]', dialog)
        # The view cuts a refusal at the same mark, to show the details in a line of their own.
        self.assertEqual(inspect_exe.DETAILS, " Details: ")
        self.assertIn('text.indexOf("%s")' % inspect_exe.DETAILS, dialog)
        # No heading runs into the reason: the plain sentence is a sentence of its own.
        self.assertIn('RB.statusLine("crit", "This program cannot be added", refusalLines(found.reason', dialog)
        self.assertNotIn("cannot be added: ${", dialog)

    def test_the_user_guide_names_the_case_and_the_timed_run(self):
        said = inspect_exe.LATE[:inspect_exe.LATE.index(", so rbench")]
        self.assertEqual(said, "This runner loads its controller file too late for rbench's flight")
        with open(os.path.join(os.path.dirname(HERE), "docs", "user-guide.md"), encoding="utf-8") as handle:
            parts = [" ".join(part.split()) for part in handle.read().split("\n\n")]
        self.assertIn("### %s" % inspect_exe.TIMED_CARD, parts)
        entries = [part for part in parts if part.startswith('**"%s' % said)]
        self.assertEqual(len(entries), 1, "one entry of Troubleshooting quotes the message")
        self.assertIn("(#timed-run-any-runner-played-by-hand)", entries[0])
        self.assertIn("Details", entries[0])


class Details(unittest.TestCase):
    def test_header_facts(self):
        found = inspect(pe_builder.runner_pe("LARP", ALDER_ID), "alder.exe")
        self.assertEqual(found["machine"], "x64")
        self.assertEqual(found["subsystem"], "console")
        self.assertFalse(found["is_dll"])
        self.assertEqual(found["d3d12_sdk_version"], 620)
        self.assertEqual(found["d3d12_sdk_path"], ".\\D3D12\\")
        self.assertTrue(found["imports_xinput"])
        self.assertEqual(found["vc_runtime"], ["msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"])
        self.assertIn("D3D12SDKVersion", found["exports"])
        self.assertEqual(found["exe_name"], "alder.exe")
        self.assertEqual(len(found["sha256"]), 64)
        self.assertEqual(found["bytes"], len(pe_builder.runner_pe("LARP", ALDER_ID)))
        self.assertTrue(found["features"]["execute_flag"])
        self.assertEqual(found["warnings"], [])

    def test_other_sdk_version_is_reported(self):
        self.assertEqual(inspect(pe_builder.runner_pe("LARP", ALDER_ID, sdk_version=618))["d3d12_sdk_version"], 618)

    def test_gui_subsystem_warns(self):
        found = inspect(pe_builder.runner_pe("LARP", ALDER_ID, subsystem=2), "alder.exe")
        self.assertTrue(found["ok"])
        self.assertIn("not a console program", " ".join(found["warnings"]))

    def test_missing_execute_flag_warns(self):
        data = pe_builder.build_pe(exports={"D3D12SDKVersion": 620}, imports=["xinput1_4.dll"],
                                   strings=pe_builder.harness_strings("LARP"))
        found = inspect(data, "alder.exe")
        self.assertTrue(found["ok"])
        self.assertIn("--execute", " ".join(found["warnings"]))

    def test_stray_prefix_is_outvoted(self):
        # A runner that mentions another runner's variable once still has its own prefix.
        data = pe_builder.runner_pe("BIRCH", BIRCH_ID, extra=[b"see LARP_DATA_DIR in the old docs"])
        found = inspect(data, "birch.exe")
        self.assertEqual(found["prefix"], "BIRCH")
        self.assertEqual(found["prefix_candidates"][0]["prefix"], "BIRCH")
        self.assertEqual(found["prefix_candidates"][1]["prefix"], "LARP")

    def test_tie_goes_to_the_program_name(self):
        data = pe_builder.runner_pe("LARP", None, extra=pe_builder.harness_strings("BIRCH"))
        self.assertEqual(inspect(data, "birch.exe")["prefix"], "BIRCH")
        self.assertEqual(inspect(data, "larp.exe")["prefix"], "LARP")

    def test_prefix_inside_a_longer_word_does_not_count(self):
        plain = inspect(pe_builder.runner_pe("LARP", ALDER_ID), "alder.exe")["prefix_candidates"][0]
        data = pe_builder.runner_pe("LARP", ALDER_ID, extra=[b"XLARP_DATA_DIR", b"MY_LARP_CACHE_DIR"])
        found = inspect(data, "alder.exe")
        self.assertEqual(found["prefix_candidates"][0], plain)
        self.assertEqual(found["prefix_candidates"][1], {"prefix": "XLARP", "suffixes": ["DATA_DIR"], "count": 1})
        self.assertEqual(len(found["prefix_candidates"]), 2)

    def test_build_id_name_unknown_run_of_capitals(self):
        # Live: a runner changed its prefix and kept writing its build id under the earlier name; the id was
        # recorded as "?:1.2.0+stable". It is named by the program's prefix now.
        found = inspect(pe_builder.runner_pe("JUNIPER", b"SOMETHINGELSE-BUILD-ID:7;"), "juniper.exe")
        self.assertEqual(found["build_id"], "JUNIPER:7")
        self.assertEqual(inspect_exe.build_ids(b"SOMETHINGELSE-BUILD-ID:7;", "x", None), ["?:7"])

    def test_build_id_by_program_name(self):
        found = inspect(pe_builder.runner_pe("JUNIPER", b"LIMITJUNIPER-BUILD-ID:1.2.3;"), "juniper.exe")
        self.assertEqual(found["build_id"], "JUNIPER:1.2.3")

    def test_several_build_ids_put_the_own_name_first(self):
        data = pe_builder.runner_pe("BIRCH", b"ALDER-BUILD-ID:old;", extra=[BIRCH_ID])
        found = inspect(data, "birch.exe")
        self.assertEqual(found["build_id"], "BIRCH:0f331e0aa1b2-20261201120000")
        self.assertEqual(found["build_ids"], ["BIRCH:0f331e0aa1b2-20261201120000", "ALDER:old"])

    def test_features(self):
        data = pe_builder.runner_pe("BIRCH", BIRCH_ID, extra=[b"nvprofile", b"birch.env", b"BIRCH_MODS_DIR",
                                                              b"--frame-capture"])
        features = inspect(data, "birch.exe")["features"]
        self.assertTrue(features["nvprofile"])
        self.assertTrue(features["birch_env_file"])
        self.assertTrue(features["mods_loader"])
        self.assertTrue(features["frame_capture"])

    def test_a_program_says_that_its_nvprofile_command_can_tell_whether_the_profile_is_set(self):
        # The help of the command itself is what counts. Another runner of the family has an option --check too, of
        # another command: its nvprofile command does not know it.
        helped = (b"`nvprofile` alone sets the 2048 MiB the engine needs. Exit code 0 done or set, 1 failed, 2 needs "
                  b"administrator rights, 3 nothing to do on this PC, 4 (`--check`) not set")
        other = b"nvprofile: Returns 0 on success, 1 on failure, 2 if administrator rights are required"
        folder = tempfile.mkdtemp(prefix="rb-says-")
        self.addCleanup(shutil.rmtree, folder, True)
        for texts, tells in (([helped], True), ([other], False), ([other, b"worker requires --check"], False)):
            with self.subTest(texts=texts):
                data = pe_builder.runner_pe("LARP", ALDER_ID, extra=texts)
                features = inspect(data, "alder.exe")["features"]
                self.assertEqual((features["nvprofile"], features["nvprofile_check"]), (True, tells))
                path = pe_builder.write_file(os.path.join(folder, "alder.exe"), data)
                self.assertEqual(inspect_exe.says(path, "nvprofile_check"), tells)
        self.assertIsNone(inspect_exe.says(os.path.join(folder, "gone.exe"), "nvprofile_check"), "not a no")

    def test_the_name_of_a_source_file_or_module_is_no_nvprofile_command(self):
        # A program keeps such names as texts, packed end to end, also when its command is only called nv-profile.
        names = (b"nv-profile", b"apps\\alder\\src\\nvprofile.rs:374alder::nvprofileapps\\alder\\src\\nvprofile.rs",
                 b"apps/alder/src/nvprofile/mod.rs", b"alder::nvprofile::install", b"nvprofile::install")
        for command, known in ((None, False), (b"title_argsnvprofile", True), (b"nvprofileNVIDIA", True),
                               (b"run `alder.exe nvprofile` as administrator", True)):
            with self.subTest(command=command):
                texts = names + ((command,) if command else ())
                data = pe_builder.runner_pe("LARP", ALDER_ID, extra=texts)
                self.assertIs(inspect(data, "alder.exe")["features"]["nvprofile"], known)

    def test_one_table_for_detection_and_runs(self):
        """The profile the detection names is the one a run uses: runners.profile_for of the same detection, and of
        the exe block a build record keeps (what runners.resolve reads)."""
        from rbench import runners
        rows = [(pe_builder.runner_pe("LARP", ALDER_ID), "my-runner.exe", "larp-generic"),
                (pe_builder.runner_pe("LARP", None), "alder.exe", "larp-generic"),
                (pe_builder.runner_pe("BIRCH", BIRCH_ID), "fork-of-it.exe", "larp-generic"),
                (pe_builder.runner_pe("SPRUCE", None), "spruce.exe", "larp-generic"),
                (pe_builder.runner_pe("JUNIPER", None), "juniper.exe", "larp-generic"),
                (pe_builder.runner_pe("LARP", BIRCH_ID), "runner.exe", "larp-generic")]
        for data, name, expected in rows:
            with self.subTest(exe=name):
                found = inspect(data, name)
                self.assertEqual(found["profile"], expected)
                self.assertEqual(runners.profile_for(found).name, expected)
                block = {"name": found["exe_name"], "prefix": found["prefix"], "build_id": found["build_id"]}
                self.assertEqual(runners.profile_for(block).name, expected)
        refused = inspect(pe_builder.build_pe(imports=["kernel32.dll"]), "tool.exe")
        self.assertIsNone(refused["profile"])
        with self.assertRaises(ValueError):
            runners.profile_for(refused)


class Launchers(unittest.TestCase):
    """Which program that came with a runner may be the runner's launcher."""

    def test_the_kind_is_told_by_the_first_bytes(self):
        for data, kind in ((pe_builder.launcher_pe(), "gui"), (pe_builder.runner_pe("LARP"), "console"),
                           (pe_builder.launcher_pe(machine=0x14C, pe32_plus=False), "gui"),
                           (pe_builder.launcher_pe(machine=0xAA64), None), (pe_builder.launcher_pe(dll=True), None),
                           (pe_builder.launcher_pe(subsystem=1), None), (b"MZ", None), (b"", None)):
            self.assertEqual(inspect_exe.program_kind(data), kind)
            self.assertEqual(inspect_exe.program_kind(data[:0x400]), kind)

    def test_what_a_program_says_of_itself(self):
        asks = "\\StringFileInfo\\FileDescription\0".encode("utf-16-le") + b"next text"
        for data, says in ((pe_builder.launcher_pe("Alder \u00e9 launcher "), "Alder \u00e9 launcher"),
                           (pe_builder.launcher_pe(), ""), (pe_builder.runner_pe("LARP"), ""), (b"", ""),
                           (asks + pe_builder.version_text("FileDescription", "Alder"), "Alder"), (asks, ""),
                           (pe_builder.version_text("FileDescription", "Alder")[6:], ""),
                           (pe_builder.version_text("FileDescription", "Alder")[:-4], "Alde")):
            self.assertEqual(inspect_exe.description(data), says)

    def test_an_installer_is_told_by_its_name_its_maker_or_what_it_says(self):
        plain, says = pe_builder.launcher_pe("Alder launcher"), pe_builder.launcher_pe("Alder Update Helper")
        for name in ("Alder-Setup.exe", "unins000.exe", "alder_installer.exe", "AlderUpdater.exe", "vc_redist.x64.exe"):
            self.assertTrue(inspect_exe.installer(plain, name), name)
        self.assertFalse(inspect_exe.installer(plain, "alder-launcher.exe"))
        for mark in (b"JR.Inno.Setup", b"Nullsoft.NSIS.exehead", b".wixburn"):
            self.assertTrue(inspect_exe.installer(pe_builder.launcher_pe(extra=[mark]), "alder.exe", described=False))
        self.assertTrue(inspect_exe.installer(says, "alder.exe"))
        self.assertFalse(inspect_exe.installer(says, "alder.exe", described=False), "the user picked it himself")

    def test_a_program_with_a_window_that_is_nothing_else_may_be_one(self):
        launcher = pe_builder.launcher_pe("Alder")
        self.assertTrue(inspect_exe.may_be_launcher(launcher, "alder.exe"))
        self.assertTrue(inspect_exe.may_be_launcher(pe_builder.launcher_pe(machine=0x14C, pe32_plus=False), "a.exe"))
        for name in ("crashpad_handler.exe", "bug-report.exe", "pythonw.exe", "setup.exe"):
            self.assertFalse(inspect_exe.may_be_launcher(launcher, name), name)
        for data in (pe_builder.launcher_pe("Crash Reporter"), pe_builder.runner_pe("LARP", subsystem=2),
                     pe_builder.runner_pe("LARP"), pe_builder.launcher_pe(dll=True), b"MZ no program"):
            self.assertFalse(inspect_exe.may_be_launcher(data, "alder.exe"))
        damaged = pe_builder.build_pe(exports={"Other": 1}, subsystem=2)
        with mock.patch.object(inspect_exe.PEImage, "exports", side_effect=struct.error("constructed")):
            self.assertFalse(inspect_exe.may_be_launcher(damaged, "alder.exe"))

    def test_the_names_that_say_so(self):
        for name, says in (("Alder-Launcher.exe", True), ("launch.exe", True), ("Lanceur-Alder.exe", True),
                           ("alder.exe", False)):
            self.assertEqual(inspect_exe.names_launcher(name), says, name)
        words = inspect_exe.refusal_words([inspect(pe_builder.launcher_pe(), "Lanceur.exe")], one=True)
        self.assertEqual(words["headline"], "This program is a launcher, not a runner.")


class Files(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-inspect-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, name, data):
        path = os.path.join(self.root, name)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_inspect_file(self):
        path = self.write("alder.exe", pe_builder.runner_pe("LARP", ALDER_ID))
        found = inspect_exe.inspect(path)
        self.assertTrue(found["ok"])
        self.assertEqual(found["exe_name"], "alder.exe")
        self.assertEqual(found["profile"], "larp-generic")

    def test_missing_file(self):
        found = inspect_exe.inspect(os.path.join(self.root, "gone.exe"))
        self.assertFalse(found["ok"])
        self.assertIn("cannot be read", found["reason"])

    def test_too_large_file_is_not_read(self):
        path = self.write("big.exe", b"MZ")
        original = inspect_exe.MAX_BYTES
        inspect_exe.MAX_BYTES = 1
        try:
            found = inspect_exe.inspect(path)
        finally:
            inspect_exe.MAX_BYTES = original
        self.assertFalse(found["ok"])
        self.assertIn("far smaller", found["reason"])

    def test_a_program_that_runs_is_told_by_its_file(self):
        # Asked of a program with a runner's name: a launcher.exe or game.exe of something else is no runner.
        runner = pe_builder.runner_pe("ROWAN", None)
        for name, data, answer in (("rowan", runner, True),
                                   ("no-mark", pe_builder.runner_pe("ROWAN", None, sdk_version=None), False),
                                   ("window", pe_builder.build_pe(imports=["kernel32.dll"], subsystem=2), False),
                                   ("empty", b"", False), ("text", b"MZ, but no program", False)):
            self.assertIs(inspect_exe.has_runner_mark(self.write(name + ".exe", data)), answer, name)
        for length in range(0, len(runner), 37):        # a damaged file raises nothing
            self.assertIn(inspect_exe.has_runner_mark(self.write("cut-%d.exe" % length, runner[:length])),
                          (True, False))
        self.assertFalse(inspect_exe.has_runner_mark(self.root))
        self.assertFalse(inspect_exe.has_runner_mark(os.path.join(self.root, "gone.exe")))

    def test_runtime_version(self):
        path = self.write("D3D12Core.dll", pe_builder.d3d12_core_pe(618))
        self.assertEqual(inspect_exe.sdk_version_of_runtime(path), 618)
        self.assertIsNone(inspect_exe.sdk_version_of_runtime(self.write("junk.dll", b"MZjunk")))
        self.assertIsNone(inspect_exe.sdk_version_of_runtime(os.path.join(self.root, "gone.dll")))

    def test_find_strings(self):
        path = self.write("alder.exe", pe_builder.runner_pe("LARP", ALDER_ID, extra=[b"upscaler.mode"]))
        self.assertEqual(inspect_exe.find_strings(path, ["upscaler.mode", "no.such.key"]),
                         {"upscaler.mode": True, "no.such.key": False})

    def test_the_file_is_never_changed(self):
        data = pe_builder.runner_pe("LARP", ALDER_ID)
        path = self.write("alder.exe", data)
        before = os.stat(path).st_mtime_ns
        inspect_exe.inspect(path)
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), data)
        self.assertEqual(os.stat(path).st_mtime_ns, before)


if __name__ == "__main__":
    unittest.main()
