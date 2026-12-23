# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""inspect_exe: the static runner detection of design 4.2 on synthetic PE images built in the test (pe_builder);
nothing is ever started. The one profile for every prefix, the refusals, the build-id and prefix rules, damaged files
and the D3D12Core.dll version reader."""
import os
import shutil
import sys
import tempfile
import unittest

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
        good = os.path.join(folder, "tequila.exe")
        with open(good, "wb") as handle:
            handle.write(pe_builder.runner_pe("TEQUILA", None))
        out = io.StringIO()
        self.assertEqual(cli.cmd_inspect(good, out), 0)
        text = out.getvalue()
        self.assertIn("rbench can fly this runner (profile larp-generic)", text)
        self.assertEqual(json.loads(text[:text.rindex("}") + 1])["prefix"], "TEQUILA")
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
        found = inspect(pe_builder.runner_pe("TEQUILA", None), "tequila.exe")
        self.assertTrue(found["ok"], found["reason"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["prefix"], "TEQUILA")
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
        found = inspect(pe_builder.runner_pe("TEQUILA", b"SOMETHINGELSE-BUILD-ID:7;"), "tequila.exe")
        self.assertEqual(found["build_id"], "TEQUILA:7")
        self.assertEqual(inspect_exe.build_ids(b"SOMETHINGELSE-BUILD-ID:7;", "x", None), ["?:7"])

    def test_build_id_by_program_name(self):
        found = inspect(pe_builder.runner_pe("TEQUILA", b"LIMITTEQUILA-BUILD-ID:1.2.3;"), "tequila.exe")
        self.assertEqual(found["build_id"], "TEQUILA:1.2.3")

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

    def test_one_table_for_detection_and_runs(self):
        """The profile the detection names is the one a run uses: runners.profile_for of the same detection, and of
        the exe block a build record keeps (what runners.resolve reads)."""
        from rbench import runners
        rows = [(pe_builder.runner_pe("LARP", ALDER_ID), "my-runner.exe", "larp-generic"),
                (pe_builder.runner_pe("LARP", None), "alder.exe", "larp-generic"),
                (pe_builder.runner_pe("BIRCH", BIRCH_ID), "fork-of-it.exe", "larp-generic"),
                (pe_builder.runner_pe("SPRUCE", None), "spruce.exe", "larp-generic"),
                (pe_builder.runner_pe("TEQUILA", None), "tequila.exe", "larp-generic"),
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
