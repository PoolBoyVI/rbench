# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""library: runner ids, the three ways to add a build (picked here, releases against a local GitHub stand-in,
source builds in test_source_build.py), records, colours, removal through the Recycle Bin, moving the data folders
and the NVIDIA profile. Every runner is a synthetic PE built in the test (tests/fixtures/pe); nothing is started
except the test's own Python children, and every folder is a temporary one."""
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "fixtures", "pe"))
sys.path.insert(0, os.path.join(HERE, "fixtures", "github"))
sys.path.insert(0, os.path.join(HERE, "fixtures", "forge"))

import core_support  # noqa: E402
from rbench import elevate, fetch, forge, github, hosts, inspect_exe, library, source_build, winutil  # noqa: E402
import forge_fixtures as ff  # noqa: E402
import github_fixtures as fx  # noqa: E402
import pe_builder  # noqa: E402

ALDER_ID = b"LIMITALDER-BUILD-ID:dev;"
BIRCH_ID = b"BIRCH-BUILD-ID:0f331e0aa1b2-20261201120000;"
REPO = "example-owner/alder"
TAG_COMMIT = hashlib.sha1(b"constructed tag v0.7.6").hexdigest()
MAIN_COMMIT = hashlib.sha1(b"constructed main").hexdigest()
BETA_COMMIT = hashlib.sha1(b"constructed tag v2.0.0-beta").hexdigest()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def tree(folder):
    found = []
    for root, _dirs, names in os.walk(folder):
        for name in names:
            found.append(os.path.relpath(os.path.join(root, name), folder).replace("\\", "/"))
    return sorted(found)


def snapshot(folder):
    """Every file and folder with size, mtime and hash: to show that a folder was only read."""
    found = {}
    for root, dirs, names in os.walk(folder):
        for name in dirs:
            found[os.path.relpath(os.path.join(root, name), folder)] = "folder"
        for name in names:
            path = os.path.join(root, name)
            info = os.stat(path)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, folder)] = (info.st_size, info.st_mtime_ns, sha256(handle.read()))
    return found


class FakeTrash:
    """Stands in for the Recycle Bin: moves each item into a folder of the test and records it."""

    def __init__(self, folder):
        self.folder = folder
        self.items = []
        os.makedirs(folder, exist_ok=True)

    def __call__(self, path):
        target = os.path.join(self.folder, "%03d-%s" % (len(self.items), os.path.basename(path)))
        shutil.move(path, target)
        self.items.append(os.path.abspath(path))
        return True


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rb-lib-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cfg = {"work_dir": os.path.join(self.root, "data")}
        os.makedirs(self.cfg["work_dir"])
        self.trash = FakeTrash(os.path.join(self.root, "trash"))
        patcher = mock.patch.object(library, "trash", self.trash)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.lib = library.library_dir(self.cfg)

    def runner_folder(self, name="alder-0.7.6", **options):
        return pe_builder.write_runner_folder(os.path.join(self.root, "src", name), **options)

    def add(self, name="alder-0.7.6", exe_name="alder.exe", **options):
        exe = self.runner_folder(name, exe_name=exe_name, **options)
        return library.add_picked(self.cfg, exe), exe

    def builds_tree(self, runner_id):
        folder = os.path.join(self.lib, "runners", runner_id, "builds")
        return os.listdir(folder) if os.path.isdir(folder) else []

    def staging_empty(self):
        folder = library.staging_dir(self.cfg)
        return not os.path.isdir(folder) or os.listdir(folder) == []


# ---------------------------------------------------------------- ids, names, colours

class Ids(Base):
    def test_slug(self):
        self.assertEqual(library.slug("Alder RDNA!"), "alder-rdna")
        self.assertEqual(library.slug("  --Birch__Fork--  "), "birch-fork")
        self.assertEqual(library.slug("ÆØÅ"), "")
        self.assertEqual(len(library.slug("a" * 60)), 24)
        self.assertEqual(library.slug("abcdefghijklmnopqrstuvw-xyz"), "abcdefghijklmnopqrstuvw")

    def test_new_ids_are_unique_slugs(self):
        self.assertEqual(library.new_runner_id(self.cfg, "!!!"), "runner")
        os.makedirs(os.path.join(self.lib, "runners", "alder"))
        self.assertEqual(library.new_runner_id(self.cfg, "alder"), "alder-2")
        os.makedirs(os.path.join(self.lib, "runners", "alder-2"))
        self.assertEqual(library.new_runner_id(self.cfg, "alder"), "alder-3")
        long_id = library.new_runner_id(self.cfg, "x" * 40)
        os.makedirs(os.path.join(self.lib, "runners", long_id))
        second = library.new_runner_id(self.cfg, "x" * 40)
        self.assertEqual(second, "x" * 22 + "-2")
        for value in (long_id, second):
            self.assertRegex(value, r"^[a-z0-9-]{1,24}$")

    def test_the_id_of_a_removed_runner_stays_its_own(self):
        """Its runs, saves and settings are still there under that id."""
        def runner(repo, name="alder"):
            runner_id = library.new_runner_id(self.cfg, "alder", repo)
            library._save_runner(self.cfg, {"id": runner_id, "display_name": name, "source": {"repo": repo}})
            return runner_id

        runner("one.example.org/a/alder")
        self.assertEqual(library.removed_runners(self.cfg), {})
        library.rename_runner(self.cfg, "alder", display_name="My Alder")
        library.remove_runner(self.cfg, "alder")
        self.assertEqual(library.removed_runners(self.cfg), {
            "alder": {"name": "My Alder", "repo": "one.example.org/a/alder", "path": None, "programs": [],
                      "nvprofile": None}})
        with open(os.path.join(self.lib, "library.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["schema"], library.LIBRARY_SCHEMA, "the rest of the record stays")
        self.assertEqual(runner("two.example.org/a/alder"), "alder-2")
        library.remove_runner(self.cfg, "alder-2")
        self.assertEqual(runner("three/alder"), "alder-3", "one of GitHub too")
        # Each project gets its own back, whatever case its address has, and in whichever order.
        self.assertEqual([runner("Two.example.org/A/alder"), runner("one.example.org/a/alder")], ["alder-2", "alder"])
        self.assertEqual(library.new_runner_id(self.cfg, "alder", "four/alder"), "alder-4")
        self.assertEqual(source_build.runner_for_repo(self.cfg, "three/alder"), "alder-3")
        library.remove_runner(self.cfg, "alder-3")
        self.assertEqual(source_build.runner_for_repo(self.cfg, "three/alder"), "alder-3", "also a build from source")

    def test_a_removed_program_that_is_picked_again_has_its_id_back(self):
        first, exe = self.add("alder")
        library.remove_runner(self.cfg, first["runner"])
        other = pe_builder.write_runner_folder(os.path.join(self.root, "other", "alder"), exe_name="alder.exe",
                                               build_id=b"LIMITALDER-BUILD-ID:other;")
        self.assertEqual(library.add_picked(self.cfg, other)["runner"], "alder-2", "another program of that name")
        self.assertEqual(library.add_picked(self.cfg, exe)["runner"], "alder")

    def test_the_same_program_picked_from_another_place_has_its_id_back(self):
        first, exe = self.add("alder")
        copies = [os.path.join(self.root, name, "alder") for name in ("one", "two")]
        for folder in copies:
            shutil.copytree(os.path.dirname(exe), folder)
        one, two = (os.path.join(folder, "alder.exe") for folder in copies)
        self.runner_folder("alder", build_id=b"LIMITALDER-BUILD-ID:later;")
        self.assertEqual(library.add_picked(self.cfg, exe)["runner"], "alder", "the program changed: a second build")
        library.remove_runner(self.cfg, first["runner"])
        self.assertEqual(library.add_picked(self.cfg, one)["runner"], "alder", "its first build, from another folder")
        self.assertEqual(library.add_picked(self.cfg, two)["runner"], "alder-2", "a second runner made from it")
        for runner_id in ("alder", "alder-2"):
            library.remove_runner(self.cfg, runner_id)
        self.assertEqual([library.add_picked(self.cfg, path)["runner"] for path in (two, one)], ["alder-2", "alder"],
                         "of two that had this program, the one that was picked there")

    def test_a_new_runner_is_told_apart_from_a_removed_one_by_its_name(self):
        library._save_runner(self.cfg, {"id": "alder", "display_name": "alder",
                                        "source": {"repo": "one.example.org/a/alder"}})
        library.remove_runner(self.cfg, "alder")
        self.assertEqual([library.name_for(self.cfg, repo) for repo in ("a/alder", "one.example.org/a/alder")],
                         ["alder (GitHub)", "alder"], "the same project keeps its name")

    def test_a_library_record_that_cannot_be_read_knows_no_removed_runner(self):
        os.makedirs(self.lib)
        for text in ("{", "[]", '{"removed": 1}', '{"removed": {"alder": 1}}'):
            with open(os.path.join(self.lib, "library.json"), "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertEqual(library.removed_runners(self.cfg), {}, text)
        self.add("alder")
        library.remove_runner(self.cfg, "alder")
        self.assertEqual(list(library.removed_runners(self.cfg)), ["alder"])

    def test_two_runners_shipping_the_same_exe_name_get_two_ids(self):
        first, _ = self.add("alder-0.7.6")
        second, _ = self.add("alder-rdna", build_id=b"LIMITALDER-BUILD-ID:rdna;")
        self.assertEqual(first["runner"], "alder-0-7-6")
        self.assertEqual(second["runner"], "alder-rdna")
        self.assertEqual(sorted(entry["id"] for entry in library.list_runners(self.cfg)),
                         ["alder-0-7-6", "alder-rdna"])

    def test_id_from_the_folder_above_cargo_output(self):
        folder = os.path.join(self.root, "src", "My Alder", "target", "x86_64-pc-windows-msvc", "release")
        exe = pe_builder.write_runner_folder(folder, shader="up")
        added = library.add_picked(self.cfg, exe)
        # release -> x86_64-pc-windows-msvc -> target are generic; "My Alder" names it.
        self.assertEqual(added["runner"], "my-alder")

    def test_id_is_independent_of_the_display_name(self):
        added, _ = self.add("alder-0.7.6")
        record = library.rename_runner(self.cfg, added["runner"], "Ünïcode name with spaces \x07 and more")
        self.assertEqual(record["id"], "alder-0-7-6")
        self.assertEqual(record["display_name"], "Ünïcode name with spaces   and more")
        self.assertTrue(os.path.isdir(library.runner_dir(self.cfg, "alder-0-7-6")))
        self.assertEqual(library.get_runner(self.cfg, "alder-0-7-6")["display_name"], record["display_name"])
        with self.assertRaises(library.LibraryError):
            library.rename_runner(self.cfg, "alder-0-7-6", "  \t ")

    def test_bad_ids_and_keys_are_unknown(self):
        for bad in ("../x", "Alder", "", "a" * 25, None, "a\\b"):
            with self.assertRaises(KeyError):
                library.get_runner(self.cfg, bad)
        with self.assertRaises(library.UnknownRunner):
            library.get_runner(self.cfg, "nothing-here")
        added, _ = self.add()
        for bad in ("..", "../builds", "x/y", "", "-x"):
            with self.assertRaises(KeyError):
                library.get_build(self.cfg, added["runner"], bad)
        with self.assertRaises(library.UnknownBuild) as caught:
            library.get_build(self.cfg, added["runner"], "exe-000000000000")
        self.assertEqual(caught.exception.code, "not_found")

    def test_colours_follow_the_order(self):
        colours = []
        for index, (prefix, build_id, name) in enumerate([("BIRCH", BIRCH_ID, "birch.exe"), ("LARP", ALDER_ID, "alder.exe"),
                                                          ("LARP", ALDER_ID, "alder.exe"), ("JUNIPER", None, "t.exe"),
                                                          ("SPRUCE", None, "spruce.exe")]):
            exe = self.runner_folder("runner-%d" % index, exe_name=name, prefix=prefix, build_id=build_id)
            added = library.add_picked(self.cfg, exe)
            colours.append(library.get_runner(self.cfg, added["runner"])["color"])
        self.assertEqual(colours[:3], list(library.PALETTE))
        self.assertEqual(colours[:3], ["#338ced", "#e76624", "#00a888"])
        self.assertEqual(colours[3:], list(library.EXTRA_COLORS[:2]))
        self.assertEqual(len(set(colours)), 5)


# ---------------------------------------------------------------- way 1: pick the program

class Picked(Base):
    def test_add_copies_the_payload_and_never_writes_the_source(self):
        exe = self.runner_folder(d3d12=620, stray=True, extra=[b"nvprofile"])
        before = snapshot(os.path.dirname(exe))
        added = library.add_picked(self.cfg, exe, name="My alder")
        self.assertEqual(snapshot(os.path.dirname(exe)), before)
        with open(exe, "rb") as handle:
            exe_sha = sha256(handle.read())
        self.assertEqual(added["build"], "exe-" + exe_sha[:12])
        self.assertTrue(added["added"])
        payload = library.payload_dir(self.cfg, added["runner"], added["build"])
        self.assertEqual(tree(payload), sorted(["D3D12/D3D12Core.dll", "LICENSE", "SDL3.dll", "alder.exe",
                                                "shader-replace/constructed-a.bin",
                                                "shader-replace/nvidia-od/constructed-b.bin", "vcruntime140.dll"]))
        build = library.get_build(self.cfg, added["runner"], added["build"])
        self.assertEqual(build["schema"], "app-build-1")
        self.assertEqual(build["runner"], added["runner"])
        self.assertEqual(build["profile"], "larp-generic")
        self.assertEqual(build["source"]["kind"], "picked")
        self.assertEqual(build["exe"]["sha256"], exe_sha)
        self.assertEqual(build["exe"]["build_id"], "ALDER:dev")
        self.assertEqual(build["exe"]["d3d12_sdk_version"], 620)
        self.assertTrue(build["exe"]["features"]["nvprofile"])
        self.assertEqual(build["runtimes"], {"d3d12": "payload"})
        self.assertEqual(build["payload"]["files"], 7)
        self.assertEqual(len(build["payload_tree_sha256"]), 64)
        self.assertEqual(build["shader_replace"]["files"], 2)
        self.assertEqual(build["label"], "alder.exe (picked, exe %s)" % exe_sha[:8])
        self.assertIn("not copied from beside the program", " ".join(added["warnings"]))
        runner = library.get_runner(self.cfg, added["runner"])
        self.assertEqual(runner["schema"], "app-runner-1")
        self.assertEqual(runner["display_name"], "My alder")
        self.assertEqual(runner["default_build"], added["build"])
        self.assertEqual(runner["detected"], {"prefix": "LARP", "exe_name": "alder.exe", "family": "larp",
                                              "build_id": "ALDER:dev"})
        self.assertEqual(runner["source"]["original_path"], exe)
        self.assertTrue(self.staging_empty())
        listed = library.list_runners(self.cfg)
        self.assertNotIn("original_path", listed[0]["source"])
        with open(os.path.join(self.lib, "library.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["schema"], "app-library-1")

    def test_a_build_held_for_a_moment_still_enters_the_library(self):
        # A virus scanner or the search indexer can hold a freshly unpacked folder for a moment: the two renames
        # of commit_build (payload into staging, staging into builds) retry instead of failing the add.
        real = os.replace
        held = []

        def busy_once(source, target):
            if os.path.isdir(source) and target not in held:
                held.append(target)
                raise PermissionError(13, "constructed: held by another process", source, 5)
            return real(source, target)

        with mock.patch.object(library.fileio.os, "replace", side_effect=busy_once):
            added, _ = self.add()
        self.assertTrue(added["added"])
        self.assertEqual([os.path.basename(target) for target in held], ["payload", added["build"]])
        self.assertIn("alder.exe", tree(library.payload_dir(self.cfg, added["runner"], added["build"])))
        self.assertTrue(self.staging_empty())

    def test_shader_folder_two_levels_up(self):
        folder = os.path.join(self.root, "src", "alder", "target", "release")
        exe = pe_builder.write_runner_folder(folder, shader="up")
        added = library.add_picked(self.cfg, exe)
        self.assertIn("shader-replace/constructed-a.bin", tree(library.payload_dir(self.cfg, added["runner"],
                                                                                   added["build"])))

    def test_without_a_shader_folder_it_is_refused_until_one_is_named(self):
        exe = self.runner_folder(shader=None)
        with self.assertRaises(library.Refused) as caught:
            library.add_picked(self.cfg, exe)
        self.assertIn("no shader-replace folder", str(caught.exception))
        self.assertEqual(caught.exception.code, "refused")
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")) and os.listdir(
            os.path.join(self.lib, "runners")))
        shaders = os.path.join(self.root, "shaders")
        pe_builder.write_file(os.path.join(shaders, "x.bin"), b"constructed")
        added = library.add_picked(self.cfg, exe, shader_dir=shaders)
        self.assertIn("shader-replace/x.bin", tree(library.payload_dir(self.cfg, added["runner"], added["build"])))
        with self.assertRaises(library.Refused):
            library.add_picked(self.cfg, exe, shader_dir=os.path.join(self.root, "no-such-folder"))

    def test_a_program_that_starts_without_a_shader_folder_is_added_without(self):
        # Live: a new version of a runner makes every shader itself, ships no such folder, and its update was refused.
        exe = self.runner_folder(shader=None, needs_shaders=False)
        found = library.inspect_program(self.cfg, exe)
        self.assertTrue(found["ok"], found.get("reason"))
        self.assertEqual((found["shader_dir"], found["problems"]), (None, []))
        added = library.add_picked(self.cfg, exe)
        build = library.get_build(self.cfg, added["runner"], added["build"])
        self.assertEqual(build["shader_replace"]["files"], 0)
        self.assertFalse(any(name.startswith("shader-replace") for name in tree(
            library.payload_dir(self.cfg, added["runner"], added["build"]))))
        self.assertIsNone(hosts.payload_problem(self.cfg, added["runner"], added["build"]))
        # An empty folder beside it is as good as none; one that was named, and is empty, is still a mistake.
        empty = os.path.join(os.path.dirname(exe), "shader-replace")
        os.makedirs(empty)
        self.assertTrue(library.inspect_program(self.cfg, exe)["ok"])
        self.assertIn("is empty", library.inspect_program(self.cfg, exe, shader_dir=empty)["reason"])
        older = self.runner_folder("older", shader=None)
        os.makedirs(os.path.join(os.path.dirname(older), "shader-replace"))
        self.assertIn("is empty", library.inspect_program(self.cfg, older)["reason"])

    def test_refusals_of_the_detection(self):
        exe = self.runner_folder(prefix=None)
        with self.assertRaises(library.Refused) as caught:
            library.add_picked(self.cfg, exe)
        # What is the case and what to do come first; the detection's reason follows as it always was.
        self.assertTrue(str(caught.exception).startswith("This program does not read the settings rbench gives a "
                                                         "runner, so rbench cannot fly it on the camera route. "))
        self.assertTrue(str(caught.exception).endswith(" Details: not a runner rbench can fly: no environment prefix "
                                                       "(<P>_DATA_DIR, <P>_CACHE_DIR, <P>_SHADER_REPLACE, ...)"))
        with self.assertRaises(library.Refused):
            library.add_picked(self.cfg, os.path.join(self.root, "missing.exe"))
        text = pe_builder.write_file(os.path.join(self.root, "notes.txt"), b"constructed")
        with self.assertRaises(library.Refused):
            library.add_picked(self.cfg, text)

    def test_a_runner_that_loads_its_controller_file_too_late_is_refused_in_plain_words(self):
        # Live: the refusal was right, but it began with the name of a DLL and nobody could tell what to do.
        exe = self.runner_folder("late", xinput=False, delay_xinput=True)
        found = library.inspect_program(self.cfg, exe)
        self.assertEqual((found["ok"], found["payload"], found["profile"]), (False, None, None))
        self.assertEqual(len(found["problems"]), 1)
        self.assertIn("only delay-loaded", found["problems"][0])
        self.assertEqual(found["reason"], "This runner loads its controller file too late for rbench's flight, so "
                         "rbench cannot fly it on the camera route. You can still measure it: start the game "
                         "yourself and record a timed run on the Run tab, under \"Timed run: any runner, played by "
                         "hand\". Details: not a runner rbench can fly: %s" % found["problems"][0])
        with self.assertRaises(library.Refused) as caught:
            library.add_picked(self.cfg, exe)
        self.assertEqual(str(caught.exception), found["reason"])          # the check and the add say the same
        self.assertEqual(caught.exception.code, "refused")
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))

    def test_a_program_that_is_no_runner_is_refused_in_plain_words(self):
        launcher = pe_builder.write_file(os.path.join(self.root, "src", "alder", "Launcher.exe"),
                                         pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2))
        found = library.inspect_program(self.cfg, launcher)
        self.assertTrue(found["reason"].startswith(
            "This program is a launcher, not a runner. Start the launcher yourself: it may set the runner up on this "
            "PC. Then add the runner's own program with Pick program. An older release may still hold that program. "
            "Details: not a runner rbench can fly: no D3D12SDKVersion export"), found["reason"])
        self.assertEqual(found["reason"].split(" Details: ")[1], inspect_exe.inspect(launcher)["reason"])
        with self.assertRaises(library.Refused) as caught:
            library.add_picked(self.cfg, launcher)
        self.assertEqual(str(caught.exception), found["reason"])
        notes = pe_builder.write_file(os.path.join(self.root, "src", "alder", "notes.exe"), b"constructed notes")
        self.assertTrue(library.inspect_program(self.cfg, notes)["reason"].startswith(
            "This file is not a program rbench can read. Pick the runner's own program"))

    def test_d3d12_runtime_for_the_sdk_version(self):
        exe = self.runner_folder("old", sdk_version=618)
        with self.assertRaises(library.Refused) as caught:
            library.add_picked(self.cfg, exe)
        self.assertEqual(str(caught.exception), (
            "this program cannot be added: the program asks for version 618 of the Direct3D 12 runtime, and rbench "
            "has only 620 and 621. If a release holds the program with its D3D12 folder, add that (Download release). "
            "If not, set the runner up with its own launcher or installer, then add the program from that folder with "
            "Pick program: rbench uses the D3D12 folder that lies beside it there"))
        self.assertIsNone(library.inspect_program(self.cfg, exe)["runtime"], "rbench cannot download it")
        other = self.runner_folder("other", sdk_version=618, d3d12=619)
        self.assertEqual(library.inspect_program(self.cfg, other)["warnings"], [
            "the D3D12 folder beside the program holds runtime 619, but the program asks for 618"])
        exe = self.runner_folder("shipped", sdk_version=618, d3d12=618)
        added = library.add_picked(self.cfg, exe)
        self.assertEqual(library.get_build(self.cfg, added["runner"], added["build"])["runtimes"]["d3d12"], "payload")
        exe = self.runner_folder("mismatch", d3d12=618)
        added = library.add_picked(self.cfg, exe)
        build = library.get_build(self.cfg, added["runner"], added["build"])
        self.assertEqual(build["runtimes"]["d3d12"], "runtime")
        self.assertNotIn("D3D12/D3D12Core.dll", tree(library.payload_dir(self.cfg, added["runner"], added["build"])))
        self.assertIn("rbench uses its own runtime", " ".join(added["warnings"]))

    def test_missing_vc_runtime_is_refused_with_the_redistributable(self):
        exe = self.runner_folder(dlls=False)
        with mock.patch.object(library, "_system_dll", return_value=False):
            with self.assertRaises(library.Refused) as caught:
                library.add_picked(self.cfg, exe)
        self.assertIn("Visual C++ runtime is missing", str(caught.exception))
        self.assertIn(library.VC_REDIST_URL, str(caught.exception))

    def test_same_program_twice_and_a_changed_program(self):
        added, exe = self.add()
        again = library.add_picked(self.cfg, exe)
        self.assertEqual((again["runner"], again["build"], again["added"]), (added["runner"], added["build"], False))
        self.assertEqual(library.check_updates(self.cfg, added["runner"])[0]["available"], None)
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:next;"))
        # The rewrite keeps the size and can land in the same mtime tick; move the mtime on so that check_updates'
        # size and mtime check sees the change on every run.
        st = os.stat(exe)
        os.utime(exe, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        found = library.check_updates(self.cfg, added["runner"])
        self.assertEqual(found[0]["kind"], "picked-changed")
        self.assertIn("alder.exe changed since it was added", found[0]["text"])
        changed = library.add_picked(self.cfg, exe)
        self.assertEqual(changed["runner"], added["runner"])
        self.assertNotEqual(changed["build"], added["build"])
        self.assertEqual(library.default_build(self.cfg, added["runner"]), changed["build"])
        self.assertEqual(len(library.list_builds(self.cfg, added["runner"])), 2)
        self.assertEqual(library.check_updates(self.cfg, added["runner"])[0]["available"], None)

    def test_a_program_that_is_again_what_it_was_ends_the_offer(self):
        added, exe = self.add()
        first = pe_builder.runner_pe("LARP", ALDER_ID)
        pe_builder.write_file(exe, first)
        runner = library.add_picked(self.cfg, exe)["runner"]
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:a later one;"))
        st = os.stat(exe)                               # a rewrite can land in the same mtime tick
        os.utime(exe, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        self.assertTrue(library.check_updates(self.cfg, runner)[0]["available"])
        pe_builder.write_file(exe, first)
        self.assertFalse(library.add_picked(self.cfg, exe)["added"])
        self.assertIsNone(library.get_runner(self.cfg, runner)["update"]["available"], "every press would add nothing")

    def test_trouble_with_the_record_once_the_build_is_there_does_not_fail_it(self):
        added, exe = self.add()
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:a later one;"))
        commit = library.commit_build

        def last(*args, **more):
            result = commit(*args, **more)
            patcher = mock.patch.object(library, "_save_runner", side_effect=PermissionError(13, "Access is denied"))
            patcher.start()
            self.addCleanup(patcher.stop)
            return result
        with mock.patch.object(library, "commit_build", last):
            self.assertTrue(library.add_picked(self.cfg, exe)["added"])
        source = library.get_runner(self.cfg, added["runner"])["source"]
        self.assertEqual(source["original_sha256"], fetch.sha256_file(exe), "it follows the program as it is now")

    def test_cancel_during_the_copy_leaves_nothing(self):
        exe = self.runner_folder()
        cancel = threading.Event()

        def progress(**fields):
            if fields.get("bytes"):
                cancel.set()

        with self.assertRaises(fetch.Cancelled):
            library.add_picked(self.cfg, exe, progress=progress, cancel=cancel)
        self.assertEqual(library.list_runners(self.cfg), [])
        runners_root = os.path.join(self.lib, "runners")
        self.assertFalse(os.path.isdir(runners_root) and os.listdir(runners_root))
        self.assertTrue(self.staging_empty())

    def test_refused_while_a_run_is_live(self):
        exe = self.runner_folder()
        with mock.patch.object(library, "run_live", return_value=True):
            with self.assertRaises(library.Busy) as caught:
                library.add_picked(self.cfg, exe)
        self.assertEqual(caught.exception.code, "busy")

    def test_inspect_program_preview(self):
        exe = self.runner_folder(stray=True)
        found = library.inspect_program(self.cfg, exe)
        self.assertTrue(found["ok"])
        self.assertEqual(found["profile"], "larp-generic")
        self.assertEqual(found["suggested_name"], "alder")
        self.assertTrue(found["shader_dir"].endswith("shader-replace"))
        self.assertEqual(found["d3d12"], "runtime")
        self.assertFalse(os.path.isdir(self.lib))
        found = library.inspect_program(self.cfg, self.runner_folder("bad", shader=None))
        self.assertFalse(found["ok"])
        self.assertIn("shader-replace", found["reason"])

    def test_the_check_says_when_the_program_is_already_in_the_library(self):
        # Live: a running game was added a second time under another name, and nothing said it was the same program.
        exe = self.runner_folder()
        self.assertEqual(library.inspect_program(self.cfg, exe)["in_library"], [])
        added = library.add_picked(self.cfg, exe)
        found = library.inspect_program(self.cfg, exe)
        self.assertEqual(len(found["in_library"]), 1)
        self.assertTrue(any("already in your library" in text for text in found["warnings"]), found["warnings"])
        self.assertEqual(library.runners_with_program(self.cfg, "0" * 64), [])
        self.assertTrue(added["runner"])

    def test_git_commit_of_a_checkout_is_read_without_git(self):
        checkout = os.path.join(self.root, "src", "checkout")
        pe_builder.write_file(os.path.join(checkout, ".git", "HEAD"), b"ref: refs/heads/main\n")
        pe_builder.write_file(os.path.join(checkout, ".git", "refs", "heads", "main"), (MAIN_COMMIT + "\n").encode())
        exe = pe_builder.write_runner_folder(os.path.join(checkout, "target", "release"), shader="up")
        added = library.add_picked(self.cfg, exe)
        self.assertEqual(library.get_build(self.cfg, added["runner"], added["build"])["source"]["git_commit"],
                         MAIN_COMMIT)


# ---------------------------------------------------------------- records and lists

class Records(Base):
    def test_list_default_and_set_default(self):
        first, exe = self.add()
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:two;"))
        second = library.add_picked(self.cfg, exe)
        listed = library.list_runners(self.cfg)
        self.assertEqual(len(listed), 1)
        entry = listed[0]
        self.assertEqual(entry["kind"], "library")
        self.assertEqual(entry["default_build"], second["build"])
        self.assertEqual({build["key"] for build in entry["builds"]}, {first["build"], second["build"]})
        self.assertEqual(entry["profile"], "larp-generic")
        library.set_default_build(self.cfg, first["runner"], first["build"])
        self.assertEqual(library.default_build(self.cfg, first["runner"]), first["build"])
        with self.assertRaises(library.UnknownBuild):
            library.set_default_build(self.cfg, first["runner"], "exe-ffffffffffff")

    def test_builds_never_change(self):
        added, exe = self.add()
        path = os.path.join(library.build_dir(self.cfg, added["runner"], added["build"]), "build.json")
        with open(path, "rb") as handle:
            before = handle.read()
        library.add_picked(self.cfg, exe)
        library.rename_runner(self.cfg, added["runner"], "other name")
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), before)

    def test_runner_dir_and_folders(self):
        added, _ = self.add()
        folder = library.runner_dir(self.cfg, added["runner"])
        self.assertEqual(folder, os.path.join(self.lib, "runners", added["runner"]))
        self.assertEqual(library.cache_dir(self.cfg, added["runner"]), os.path.join(folder, "cache"))
        self.assertEqual(library.hosts_dir(self.cfg, added["runner"]), os.path.join(folder, "hosts"))

    def test_the_names_of_all_programs_whatever_is_damaged(self):
        self.assertEqual(library.program_names(self.cfg), set(), "no library yet")
        added, exe = self.add()
        newer = os.path.join(os.path.dirname(exe), "Alder-Two.exe")
        pe_builder.write_file(newer, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:two;"))
        library.add_picked(self.cfg, newer, runner_id=added["runner"])
        both = {os.path.basename(exe).lower(), "alder-two.exe"}
        self.assertEqual(library.program_names(self.cfg), both, "the default build and the one before it")
        core_support.library_build(self.cfg, "rowan", "rowan.exe")
        damaged = core_support.library_build(self.cfg, "rowan", "rowan.exe", "exe-ba9876543210")
        for text in ("{", "[]", "", "\0\0"):
            with open(damaged, "w", encoding="utf-8") as handle:
                handle.write(text)
            self.assertEqual(library.program_names(self.cfg), both | {"rowan.exe"}, text)
        for number, exe in enumerate((None, [], "rowan.exe", {}, {"name": None}, {"name": 5})):
            library.write_json(core_support.library_build(self.cfg, "birch", "", "exe-%d" % number), {"exe": exe})
        self.assertEqual(library.program_names(self.cfg), both | {"rowan.exe"})
        with mock.patch.object(library.os, "listdir", side_effect=PermissionError("no")):
            self.assertEqual(library.program_names(self.cfg), set())


# ---------------------------------------------------------------- removal

class Removal(Base):
    def test_remove_build_recycles_the_build_and_its_hosts(self):
        first, exe = self.add()
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:two;"))
        second = library.add_picked(self.cfg, exe)
        hosts_root = library.hosts_dir(self.cfg, first["runner"])
        for name in ("%s-shvi" % second["build"], "%s-vise" % second["build"], "%s-shvi" % first["build"]):
            pe_builder.write_file(os.path.join(hosts_root, name, "x.bin"), b"constructed")
        library.remove_build(self.cfg, first["runner"], second["build"])
        folder = library.runner_dir(self.cfg, first["runner"])
        self.assertEqual(sorted(self.trash.items), sorted([
            os.path.join(folder, "builds", second["build"]), os.path.join(hosts_root, "%s-shvi" % second["build"]),
            os.path.join(hosts_root, "%s-vise" % second["build"])]))
        self.assertEqual(self.builds_tree(first["runner"]), [first["build"]])
        self.assertEqual(os.listdir(hosts_root), ["%s-shvi" % first["build"]])
        self.assertEqual(library.get_runner(self.cfg, first["runner"])["default_build"], first["build"])
        with self.assertRaises(library.UnknownBuild):
            library.remove_build(self.cfg, first["runner"], second["build"])

    def test_remove_runner_recycles_its_folder(self):
        added, exe = self.add()
        library.remove_runner(self.cfg, added["runner"])
        self.assertEqual(self.trash.items, [os.path.join(self.lib, "runners", added["runner"])])
        self.assertEqual(library.list_runners(self.cfg), [])
        self.assertTrue(os.path.isfile(exe))
        with self.assertRaises(library.UnknownRunner):
            library.remove_runner(self.cfg, added["runner"])

    def test_clear_cache_recycles_the_cache(self):
        added, _ = self.add()
        cache = library.cache_dir(self.cfg, added["runner"])
        pe_builder.write_file(os.path.join(cache, "pipelines.bin"), b"c" * 1000)
        self.assertEqual(library.cache_sizes(self.cfg), {added["runner"]: 1000})
        self.assertEqual(library.clear_cache(self.cfg, added["runner"]), {"bytes_freed": 1000})
        self.assertEqual(self.trash.items, [cache])
        self.assertEqual(library.cache_sizes(self.cfg), {added["runner"]: 0})
        self.assertEqual(library.clear_cache(self.cfg, added["runner"]), {"bytes_freed": 0})

    def test_a_live_run_is_found_at_the_data_root_when_the_library_moved(self):
        from rbench import lock
        self.cfg["library_dir"] = os.path.join(self.root, "elsewhere", "library")
        self.assertEqual(library.data_root(self.cfg), self.cfg["work_dir"])
        self.assertFalse(library.run_live(self.cfg))
        with mock.patch.object(lock, "lock_state", side_effect=lambda path: (
                "live" if path == lock.lock_path(self.cfg["work_dir"]) else "none", None)):
            self.assertTrue(library.run_live(self.cfg))
        with mock.patch.object(lock, "lock_state", side_effect=lambda path: (
                "live" if path == lock.job_lock_path(self.cfg["work_dir"]) else "none", None)):
            self.assertTrue(library.run_live(self.cfg))

    def test_removal_refused_during_a_run(self):
        added, _ = self.add()
        with mock.patch.object(library, "run_live", return_value=True):
            for action in (lambda: library.remove_build(self.cfg, added["runner"], added["build"]),
                           lambda: library.remove_runner(self.cfg, added["runner"]),
                           lambda: library.clear_cache(self.cfg, added["runner"])):
                with self.assertRaises(library.Busy) as caught:
                    action()
                self.assertIn("is not possible while a benchmark or a timed run is on", str(caught.exception))
        self.assertEqual(self.trash.items, [])

    def test_a_refusal_during_a_play_speaks_of_the_game(self):
        from rbench import lock
        added, _ = self.add()
        held = lock.RunLock(self.cfg["work_dir"])
        held.acquire({"runner": added["runner"], "play": "profile"})
        self.addCleanup(held.release)
        with mock.patch.object(lock, "owner_alive", return_value=True), self.assertRaises(library.Busy) as caught:
            library.remove_runner(self.cfg, added["runner"])
        self.assertEqual(str(caught.exception), "Removing a runner is not possible while a game that Play started is "
                                                "running; try again when it has ended")
        self.assertEqual((self.trash.items, library.removed_runners(self.cfg)), ([], {}))

    def test_nothing_outside_the_library_is_ever_recycled(self):
        outside = os.path.join(self.root, "outside")
        os.makedirs(outside)
        with self.assertRaises(library.LibraryError):
            library._trash_inside(outside, self.lib)
        self.assertTrue(os.path.isdir(outside))

    def test_recycle_uses_the_shell_with_undo(self):
        calls = []

        class Shell:
            @staticmethod
            def SHFileOperationW(pointer):
                operation = pointer._obj
                calls.append((operation.wFunc, operation.fFlags, operation.pFrom))
                shutil.rmtree(operation.pFrom.rstrip("\0"))
                return 0

        target = os.path.join(self.root, "to-recycle")
        os.makedirs(target)
        with mock.patch.object(library.ctypes, "WinDLL", return_value=Shell()):
            self.assertTrue(library.recycle(target))
        self.assertEqual(calls[0][0], 3)
        self.assertTrue(calls[0][1] & 0x40, "FOF_ALLOWUNDO")
        self.assertTrue(calls[0][1] & 0x4000, "FOF_WANTNUKEWARNING")
        self.assertEqual(calls[0][2], os.path.abspath(target))
        self.assertFalse(library.recycle(os.path.join(self.root, "gone")))

    def test_recycle_reports_an_aborted_operation(self):
        class Shell:
            @staticmethod
            def SHFileOperationW(pointer):
                pointer._obj.fAnyOperationsAborted = 1
                return 0

        target = os.path.join(self.root, "kept")
        os.makedirs(target)
        with mock.patch.object(library.ctypes, "WinDLL", return_value=Shell()):
            with self.assertRaises(library.LibraryError):
                library.recycle(target)
        self.assertTrue(os.path.isdir(target))

    @unittest.skipUnless(os.environ.get("RBENCH_TEST_RECYCLE") == "1",
                         "the real Recycle Bin is used only with RBENCH_TEST_RECYCLE=1 (the test removes its entry)")
    def test_real_recycle_bin(self):
        target = os.path.join(self.root, "real-recycle-%s" % os.getpid())
        pe_builder.write_file(os.path.join(target, "constructed.txt"), b"constructed")
        full = long_path(target)
        self.assertTrue(library.recycle(target))
        self.assertFalse(os.path.exists(target))
        self.assertTrue(remove_recycled_entry(full), "the recycled folder was not found in the Recycle Bin")


def long_path(path):
    """The long form of a path (the Recycle Bin records it, not 8.3 short names such as a temp folder's)."""
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetLongPathNameW(path, buffer, len(buffer))
    return buffer.value if 0 < length < len(buffer) else path


def remove_recycled_entry(original):
    """Find the $I/$R pair of a recycled item by its original path (the $I file names it) and delete both."""
    drive = os.path.splitdrive(os.path.abspath(original))[0] + "\\"
    bin_root = os.path.join(drive, "$Recycle.Bin")
    wanted = os.path.normcase(os.path.abspath(original))
    for sid in os.listdir(bin_root):
        folder = os.path.join(bin_root, sid)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if not name.startswith("$I"):
                continue
            try:
                with open(os.path.join(folder, name), "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
            text = data[28:].decode("utf-16-le", "replace").split("\0", 1)[0] if data[:8] == b"\x02" + b"\0" * 7 \
                else data[24:].decode("utf-16-le", "replace").split("\0", 1)[0]
            if os.path.normcase(text) == wanted:
                recycled = os.path.join(folder, "$R" + name[2:])
                shutil.rmtree(recycled, ignore_errors=True) if os.path.isdir(recycled) else os.remove(recycled)
                os.remove(os.path.join(folder, name))
                return True
    return False


# ---------------------------------------------------------------- way 2: a release on GitHub (local stand-in)

def pkt(line):
    data = line.encode("utf-8")
    return b"%04x" % (len(data) + 4) + data


def refs_body(tags, branches, head_branch="main"):
    lines = [pkt("# service=git-upload-pack\n"), b"0000"]
    first = True
    for name, sha in sorted(branches.items()):
        if first and name == head_branch:
            lines.append(pkt("%s HEAD\0symref=HEAD:refs/heads/%s agent=git/constructed\n" % (sha, head_branch)))
            first = False
        lines.append(pkt("%s refs/heads/%s\n" % (sha, name)))
    for name, sha in sorted(tags.items()):
        lines.append(pkt("%s refs/tags/%s\n" % (sha, name)))
    lines.append(b"0000")
    return b"".join(lines)


def release_answer(tag, names, prerelease=False, published="2026-03-01T10:00:00Z", number=300001, repo=REPO):
    base = "https://github.com/%s/releases/download/%s/" % (repo, tag)
    return {
        "url": "https://api.github.com/repos/%s/releases/%d" % (repo, number), "id": number, "tag_name": tag,
        "target_commitish": "main", "name": "alder %s" % tag, "draft": False, "immutable": False,
        "prerelease": prerelease, "created_at": published, "published_at": published,
        "html_url": "https://github.com/%s/releases/tag/%s" % (repo, tag), "body": "Constructed release notes.",
        "assets": [{"url": "https://api.github.com/repos/%s/releases/assets/%d" % (repo, number + index + 1),
                    "id": number + index + 1, "name": name, "label": "", "content_type": "application/zip",
                    "state": "uploaded", "size": 0, "digest": None, "download_count": 0, "created_at": published,
                    "updated_at": published, "browser_download_url": base + name}
                   for index, name in enumerate(names)]}


def later():
    """The time, once it has moved on from what it is now (the clock of a PC stands still for up to 16 ms)."""
    now = time.time()
    while time.time() <= now:
        time.sleep(0.001)
    return time.time()


def zip_bytes(entries):
    """The same bytes for the same entries at any time: a zip holds the time of its files, which writestr takes from
    the clock when it gets only a name, and some tests compare the SHA-256 of a file that they made twice."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        for name, data in entries:
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 2, 3, 4, 6)), data)
    return buffer.getvalue()


def release_zip(extra=(), runner=True, big=0, top="alder-win64"):
    entries = []
    if runner:
        entries.append((top + "/alder.exe", pe_builder.runner_pe("LARP", ALDER_ID, extra=[b"nvprofile"])))
    entries += [(top + "/shader-replace/a.bin", b"constructed shader" * 50),
                (top + "/shader-replace/nvidia-od/b.bin", b"constructed shader b"),
                (top + "/D3D12/D3D12Core.dll", pe_builder.d3d12_core_pe(620)),
                (top + "/SDL3.dll", b"MZ constructed SDL3 stand-in"),
                (top + "/LICENSE", b"constructed licence"),
                (top + "/launcher.exe", pe_builder.build_pe(imports=["kernel32.dll"], subsystem=2)),
                (top + "/scripts/get-runtimes.ps1", b"# constructed script")]
    if big:
        entries.append((top + "/shader-replace/big.bin", os.urandom(big)))
    return zip_bytes(entries + list(extra))


class ServerBase(Base):
    def setUp(self):
        super().setUp()
        self.server = fx.FixtureServer().start()
        self.addCleanup(self.server.stop)
        previous = github.configure(self.server.client(cache_dir=os.path.join(self.root, "gh-cache")))
        self.addCleanup(github.configure, previous)
        self.server.add("/%s.git/info/refs?service=git-upload-pack" % REPO, 200,
                        {"Content-Type": "application/x-git-upload-pack-advertisement"},
                        refs_body({"v0.7.6": TAG_COMMIT, "v0.7.7": MAIN_COMMIT}, {"main": MAIN_COMMIT}))
        self.server.add("/api/repos/%s" % REPO, 200, {}, {"full_name": REPO, "name": "alder",
                                                          "owner": {"login": "example-owner"},
                                                          "default_branch": "main",
                                                          "license": {"spdx_id": "GPL-3.0-only", "name": "GPL"}})

    def publish(self, releases, files):
        return fx.serve_releases(self.server, REPO, releases, files)

    def asset_requests(self, name):
        return [path for method, path, _headers in self.server.requests if method == "GET" and path.endswith(name)]


class Releases(ServerBase):
    def test_add_release_gives_rel_key_and_a_complete_record(self):
        data = release_zip()
        sums = ("%s  alder-win64.zip\n" % sha256(data)).encode()
        self.publish([release_answer("v0.7.6", ["alder-win64.zip", "SHA256SUMS.txt"])],
                     {"alder-win64.zip": data, "SHA256SUMS.txt": sums})
        lines = []
        added = library.add_release(self.cfg, "https://github.com/%s" % REPO,
                                    progress=lambda **fields: lines.append(fields))
        self.assertEqual(added["runner"], "alder")
        self.assertEqual(added["build"], "rel-v0.7.6-%s" % sha256(data)[:8])
        payload = library.payload_dir(self.cfg, "alder", added["build"])
        self.assertEqual(tree(payload), sorted(["D3D12/D3D12Core.dll", "LICENSE", "SDL3.dll", "alder.exe",
                                                "shader-replace/a.bin", "shader-replace/nvidia-od/b.bin"]))
        build = library.get_build(self.cfg, "alder", added["build"])
        for field in ("schema", "runner", "key", "label", "profile", "source", "exe", "payload",
                      "payload_tree_sha256", "shader_replace", "runtimes", "warnings", "added_utc"):
            self.assertIn(field, build)
        source = build["source"]
        self.assertEqual(source["kind"], "release")
        self.assertEqual(source["repo"], REPO)
        self.assertEqual(source["tag"], "v0.7.6")
        self.assertEqual(source["commit"], TAG_COMMIT)
        self.assertEqual(source["asset"], "alder-win64.zip")
        self.assertEqual(source["asset_sha256"], sha256(data))
        self.assertEqual(source["asset_bytes"], len(data))
        self.assertEqual(source["checked_by"], ["github-digest", "SHA256SUMS.txt"])
        self.assertFalse(source["prerelease"])
        self.assertEqual(build["profile"], "larp-generic")
        self.assertEqual(build["exe"]["name"], "alder.exe")
        self.assertEqual(build["label"], "v0.7.6 (release, exe %s)" % build["exe"]["sha256"][:8])
        runner = library.get_runner(self.cfg, "alder")
        self.assertEqual(runner["source"]["kind"], "github-release")
        self.assertEqual(runner["source"]["repo"], REPO)
        self.assertTrue(runner["source"]["asset_pattern"])
        self.assertTrue(os.path.isfile(os.path.join(library.downloads_dir(self.cfg), "%s.zip" % sha256(data))))
        self.assertTrue(self.staging_empty())
        self.assertTrue(any(fields.get("line", "").startswith("downloading") for fields in lines))
        # The same release again: nothing is downloaded and nothing changes.
        before = len(self.asset_requests("/1?sig=constructed&se=2026"))
        again = library.add_release(self.cfg, REPO)
        self.assertEqual((again["build"], again["added"]), (added["build"], False))
        self.assertEqual(len(self.asset_requests("/1?sig=constructed&se=2026")), before)

    def test_newest_stable_by_default_and_a_tag_on_request(self):
        old, new, pre = release_zip(), release_zip(extra=[("alder-win64/NOTES", b"v0.7.7")]), release_zip(
            extra=[("alder-win64/NOTES", b"pre")])
        self.publish([release_answer("v0.8.0-pre", ["alder-pre-win64.zip"], prerelease=True, number=300100),
                      release_answer("v0.7.7", ["alder-win64.zip"], number=300050,
                                     published="2026-04-01T10:00:00Z"),
                      release_answer("v0.7.6", ["alder-old-win64.zip"], number=300001)],
                     {"alder-win64.zip": new, "alder-old-win64.zip": old, "alder-pre-win64.zip": pre})
        self.assertEqual(library.add_release(self.cfg, REPO)["build"], "rel-v0.7.7-%s" % sha256(new)[:8])
        added = library.add_release(self.cfg, REPO, tag="v0.8.0-pre")
        self.assertEqual(added["build"], "rel-v0.8.0-pre-%s" % sha256(pre)[:8])
        self.assertTrue(library.get_build(self.cfg, "alder", added["build"])["source"]["prerelease"])
        self.assertEqual(len(library.list_builds(self.cfg, "alder")), 2)
        with self.assertRaises(library.Refused):
            library.add_release(self.cfg, REPO, tag="v9.9.9")

    def test_an_update_takes_no_release_that_is_older_than_the_pre_release_there(self):
        self.publish([release_answer("v0.8.0-pre", ["alder-pre-win64.zip"], prerelease=True, number=300100),
                      release_answer("v0.7.6", ["alder-win64.zip"], number=300001)],
                     {"alder-pre-win64.zip": release_zip(extra=[("alder-win64/NOTES", b"pre")]),
                      "alder-win64.zip": release_zip()})
        pre = library.add_release(self.cfg, REPO, tag="v0.8.0-pre")
        offer = {"runner": "alder", "kind": "release", "current": None, "available": "v0.7.6"}
        library._save_runner(self.cfg, dict(library.get_runner(self.cfg, "alder"),
                                            update=dict(offer, checked_epoch=1.0, results=[offer])))
        update = library.add_release(self.cfg, REPO, runner_id="alder")
        self.assertEqual((update["build"], update["added"]), (pre["build"], False))
        self.assertIn("nothing newer. The newest release is v0.7.6,", update["message"])
        self.assertIsNone(library.get_runner(self.cfg, "alder")["update"]["available"], "a look before said otherwise")
        self.assertEqual(len(library.list_builds(self.cfg, "alder")), 1)
        self.assertTrue(library.add_release(self.cfg, REPO, tag="v0.7.6", runner_id="alder")["added"], "asked for")

    def test_only_prereleases_needs_a_choice(self):
        self.publish([release_answer("v1.0-pre", ["alder-win64.zip"], prerelease=True)],
                     {"alder-win64.zip": release_zip()})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO)
        self.assertIn("only pre-releases of this runner. To add one, use Add runner, Download release, and switch on "
                      "Include pre-releases.", str(caught.exception))
        self.publish([], {})
        shutil.rmtree(os.path.join(self.root, "gh-cache"))
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO)
        self.assertEqual(str(caught.exception), "This repository has no release. To build it yourself, use Add runner, "
                                                "Build from source.")

    def test_update_takes_the_release_that_the_badge_names(self):
        # The one GitHub calls the latest: its author published a fix of an older version after it, or so many
        # pre-releases that it is not among the newest releases.
        def one(tag, number, day, **more):
            return release_answer(tag, ["alder-%d-win64.zip" % number], number=300000 + 10 * number,
                                  published="2026-03-%02dT10:00:00Z" % day, **more)
        files = {"alder-%d-win64.zip" % n: release_zip(extra=[("alder-win64/NOTES", b"%d" % n)]) for n in range(5)}
        [third] = fx.serve_releases(self.server, REPO, [one("v3.0.0", 3, 4)], files, redirect=False)
        self.server.add("/api/repos/%s/releases/tags/v3.0.0" % REPO, 200, {}, third)
        self.publish([one("v1.0.0", 0, 1)], files)
        library.add_release(self.cfg, REPO)
        fixed = [one("v1.0.1", 1, 3), one("v2.0.0", 2, 2)]
        latest_at, third_at = "/%s/releases/latest" % REPO, "/api/repos/%s/releases/tags/v3.0.0" % REPO
        for latest, there, taken in (
                ("v2.0.0", fixed, "v2.0.0"), ("v3.0.0", [one("v4.0.0-beta", 4, 5, prerelease=True)], "v3.0.0")):
            shutil.rmtree(os.path.join(self.root, "gh-cache"))
            self.publish(there, files)
            self.server.add(latest_at, 302, {"Location": "%s/%s/releases/tag/%s" % (self.server.base, REPO, latest)})
            with self.subTest(latest=latest):
                self.assertEqual(library.check_updates(self.cfg, "alder")[0]["available"], latest)
                result = library.add_release(self.cfg, REPO, runner_id="alder")
                self.assertEqual((library.get_build(self.cfg, "alder", result["build"])["source"]["tag"],
                                  result["added"]), (taken, True))
                self.assertIsNone(library.get_runner(self.cfg, "alder")["update"]["available"])
        # GitHub does not say which one it is, or does not give it: nothing is taken in its place, and the offer stays.
        library.remove_build(self.cfg, "alder", result["build"])
        offer = {"runner": "alder", "kind": "release", "current": None, "available": "v3.0.0"}
        library._save_runner(self.cfg, dict(library.get_runner(self.cfg, "alder"),
                                            update=dict(offer, checked_epoch=1.0, results=[offer])))
        self.publish([one("v1.0.2", 4, 6)], files)
        there = library.list_builds(self.cfg, "alder")
        for path, status, words in ((third_at, 404, "GitHub names v3.0.0 as the newest release and does not find it"),
                                    (third_at, 500, "GitHub answered 500"), (latest_at, 500, "GitHub answered 500")):
            shutil.rmtree(os.path.join(self.root, "gh-cache"))
            self.server.add(path, status, {}, b"")
            with self.subTest(path=path, status=status):
                with self.assertRaises((library.Refused, github.GitHubError)) as caught:
                    library.add_release(self.cfg, REPO, runner_id="alder")
                self.assertIn(words, str(caught.exception))
                record = library.get_runner(self.cfg, "alder")
                self.assertEqual((record["update"]["available"], record["unavailable_since"]), ("v3.0.0", None))
                self.assertEqual(library.list_builds(self.cfg, "alder"), there)
        library.add_release(self.cfg, REPO, tag="v1.0.2")
        self.assertEqual(library.get_runner(self.cfg, "alder")["update"]["available"], "v3.0.0", "one added by hand")

    def test_a_release_asked_for_by_its_tag_costs_one_api_request(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        self.server.add("/%s/releases/latest" % REPO, 302, {     # not among the newest releases
            "Location": "%s/%s/releases/tag/v0.7.0" % (self.server.base, REPO)})
        library.add_release(self.cfg, REPO, tag="v0.7.6")
        self.assertEqual([path for _method, path, _headers in self.server.requests if path.startswith("/api/")],
                         ["/api/repos/%s/releases?per_page=30" % REPO])

    def test_tasks_at_the_same_time_make_one_runner_of_a_new_repository(self):
        files = {"alder-%d-win64.zip" % n: release_zip(extra=[("alder-win64/NOTES", b"%d" % n)]) for n in (6, 7)}
        self.publish([release_answer("v0.7.%d" % n, ["alder-%d-win64.zip" % n], number=300000 + 10 * n)
                      for n in (7, 6)], files)
        copy, others = library.copy_payload, ["v0.7.7"]

        def meanwhile(*args):
            if others:
                library.add_release(self.cfg, REPO, tag=others.pop())
            return copy(*args)
        with mock.patch.object(library, "copy_payload", meanwhile):
            library.add_release(self.cfg, REPO, tag="v0.7.6")
        self.assertEqual(library.runner_ids(self.cfg), ["alder"])
        self.assertEqual(len(library.list_builds(self.cfg, "alder")), 2)
        # A source build that still runs keeps a folder for the runner it will make.
        library.remove_runner(self.cfg, "alder")
        library.write_json(os.path.join(library.runner_dir(self.cfg, "alder"), "pending.json"), {"repo": REPO})
        library.add_release(self.cfg, REPO, tag="v0.7.6")
        self.assertEqual(library.runner_ids(self.cfg), ["alder"])

    def test_a_release_that_came_in_answers_what_the_look_could_not(self):
        self.publish([release_answer("v0.7.%d" % n, ["alder-%d-win64.zip" % n], number=300000 + 10 * n)
                      for n in (7, 6)], {"alder-%d-win64.zip" % n: release_zip(extra=[
                          ("alder-win64/NOTES", b"%d" % n)]) for n in (6, 7)})
        self.server.add("/%s/releases/latest" % REPO, 302, {
            "Location": "%s/%s/releases/tag/v0.7.7" % (self.server.base, REPO)})
        library.add_release(self.cfg, REPO, tag="v0.7.6")
        for tag, built_here, left in (("v0.7.6", False, ("v0.7.7", None)), (None, False, (None, None)),
                                      (None, True, (None, "no answer"))):       # and of that build nothing is known
            if built_here:
                library.write_json(os.path.join(library.build_dir(self.cfg, "alder", "src-1"), "build.json"), {
                    "key": "src-1", "source": {"kind": "source", "ref": "main", "commit": TAG_COMMIT}})
            library._save_runner(self.cfg, dict(
                library.get_runner(self.cfg, "alder"), unavailable_since="2026-01-01T00:00:00Z", update={
                    "checked_epoch": 1.0, "available": None, "kind": None, "results": [
                        {"runner": "alder", "kind": "release", "available": None, "error": "no answer"}]}))
            library.add_release(self.cfg, REPO, tag=tag, runner_id="alder")
            record = library.get_runner(self.cfg, "alder")
            with self.subTest(tag=tag, built_here=built_here):
                self.assertEqual((record["update"]["available"], record["update"]["results"][0]["error"]), left)
                self.assertIsNone(record["unavailable_since"])

    def test_installers_only_are_refused(self):
        self.publish([release_answer("v1.0.0", ["Alder-Setup.exe"])], {"Alder-Setup.exe": b"MZ constructed"})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO)
        self.assertIn("installer", str(caught.exception).lower())
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))

    def test_checksum_conflict_refuses_the_file(self):
        data = release_zip()
        self.publish([release_answer("v0.7.6", ["alder-win64.zip", "SHA256SUMS.txt"])],
                     {"alder-win64.zip": data, "SHA256SUMS.txt": ("%s  alder-win64.zip\n" % ("0" * 64)).encode()})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO)
        self.assertIn("checksums disagree", str(caught.exception))
        self.assertEqual(self.asset_requests("alder-win64.zip"), [])
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))

    def test_two_runner_programs_need_a_choice(self):
        data = release_zip(extra=[("alder-win64/bin/alder-rdna.exe", pe_builder.runner_pe("LARP", ALDER_ID)),
                                  ("alder-win64/bin/shader-replace/rdna.bin", b"constructed rdna shader")])
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": data})
        with self.assertRaises(library.Ambiguous) as caught:
            library.add_release(self.cfg, REPO)
        self.assertEqual(caught.exception.choices, ["alder-win64/alder.exe", "alder-win64/bin/alder-rdna.exe"])
        self.assertTrue(self.staging_empty())
        added = library.add_release(self.cfg, REPO, exe="alder-win64/bin/alder-rdna.exe")
        self.assertEqual(tree(library.payload_dir(self.cfg, added["runner"], added["build"])),
                         ["alder-rdna.exe", "shader-replace/rdna.bin"])

    def test_the_second_program_of_a_zip_is_a_build_of_its_own(self):
        # Both builds had the key of the release's zip, so adding the second program gave back the first.
        data = release_zip(extra=[("alder-win64/bin/alder-rdna.exe", pe_builder.runner_pe("LARP", ALDER_ID, extra=[b"rdna"])),
                                  ("alder-win64/bin/shader-replace/rdna.bin", b"constructed rdna shader")])
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": data})
        first = library.add_release(self.cfg, REPO, exe="alder-win64/alder.exe")
        second = library.add_release(self.cfg, REPO, exe="alder-win64/bin/alder-rdna.exe")
        self.assertEqual(first["runner"], second["runner"])
        self.assertNotEqual(first["build"], second["build"])
        self.assertTrue(second["added"])
        self.assertEqual(library.get_build(self.cfg, second["runner"], second["build"])["exe"]["name"], "alder-rdna.exe")
        again = library.add_release(self.cfg, REPO, exe="alder-win64/bin/alder-rdna.exe")
        self.assertEqual((again["build"], again["added"]), (second["build"], False))
        # Adding asks again; an update takes the program the runner uses now.
        with self.assertRaises(library.Ambiguous):
            library.add_release(self.cfg, REPO)
        update = library.add_release(self.cfg, REPO, runner_id=second["runner"])
        self.assertEqual(update["build"], second["build"])

    def test_a_zip_without_a_runner_is_refused(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip(runner=False)})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO)
        self.assertTrue(str(caught.exception).startswith(
            "This file holds no runner program, only a launcher. %s Details: alder-win64/launcher.exe: not a runner "
            "rbench can fly: no D3D12SDKVersion export" % inspect_exe.ZIP_LAUNCHER), caught.exception)
        self.assertTrue(self.staging_empty())

    def refused_release(self, entries, **options):
        """The refusal of a release whose zip holds these entries: (its text, its error code)."""
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": zip_bytes(entries)})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO, **options)
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))
        return str(caught.exception), caught.exception.code

    def test_a_zip_whose_runner_loads_its_controller_file_too_late(self):
        # Live: a release's main zip with the runner, a second build of it for older processors, a launcher and an
        # installer. The refusal named the programs and a DLL; what it meant for the user was said nowhere.
        other = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2)
        late = pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True)
        older = pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True, extra=[b"older processors"])
        text, code = self.refused_release([("alder/alder.exe", late), ("alder/alder-v2.exe", older),
                                           ("alder/launcher.exe", other), ("alder/alder-setup.exe", other),
                                           ("alder/shader-replace/a.bin", b"constructed shader")])
        plain, details = text.split(" Details: ")
        self.assertEqual(plain, "%s %s" % (inspect_exe.LATE, inspect_exe.TIMED_RUN))
        self.assertTrue(plain.startswith("This runner loads its controller file too late for rbench's flight, so "
                                         "rbench cannot fly it on the camera route. You can still measure it: "))
        reason = inspect_exe.inspect_bytes(late, "alder.exe")["reason"]
        self.assertIn("only delay-loaded", reason)
        # Every program with its reason, as before.
        self.assertEqual(details.split("; ")[0], "alder/alder-setup.exe: not a runner rbench can fly: no "
                                                 "D3D12SDKVersion export (a launcher or an installer, or not a "
                                                 "runner of this family)")
        for name in ("alder/alder-v2.exe", "alder/alder.exe"):
            self.assertIn("%s: %s" % (name, reason), details)
        self.assertIn("alder/launcher.exe: not a runner rbench can fly: no D3D12SDKVersion export", details)
        self.assertEqual(code, "refused")

    def test_a_release_whose_main_zip_holds_a_launcher_and_tools(self):
        # Live: since its last versions such a release's launcher makes the runner from the game's files on the PC.
        # The zip was the main one, and the refusal told the user to pick the main one.
        other = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2)
        text, code = self.refused_release([("alder/AlderLauncher.exe", other), ("alder/tools/pack.exe", other),
                                           ("alder/tools/spruce.exe", other)])
        plain, details = text.split(" Details: ")
        self.assertEqual(plain, "This file holds a launcher, but no runner program of a kind rbench can fly. "
                         + inspect_exe.ZIP_LAUNCHER)
        self.assertEqual((details.count("no D3D12SDKVersion export"), code), (3, "refused"))

    def test_a_zip_with_an_updater_only(self):
        # Live: a release's update zip. It holds an updater and nothing else.
        other = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2)
        text, code = self.refused_release([("update/alder-updater.exe", other), ("update/notes.txt", b"constructed")])
        self.assertTrue(text.startswith(
            "This file holds no runner program, only an updater. Add another Windows zip of the release if it has one "
            "(Download release), or pick the runner's own program in the folder where it is installed (Pick program). "
            "Details: update/alder-updater.exe: not a runner rbench can fly: no D3D12SDKVersion export"), text)
        self.assertEqual(code, "refused")

    def test_a_zip_without_any_program(self):
        text, code = self.refused_release([("update/notes.txt", b"constructed")])
        self.assertEqual(text, "This file holds no program at all. %s Details: it holds no .exe"
                         % inspect_exe.OTHER_ZIP)
        self.assertEqual(code, "refused")

    def test_the_details_name_the_program_the_first_sentence_is_about(self):
        # The reasons of the first six programs are listed. The sentence about a runner that loads its controller
        # file late is chosen from all of them, so that runner's reason follows the six: a report needs it.
        other = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2)
        late = pe_builder.runner_pe("LARP", ALDER_ID, xinput=False, delay_xinput=True)
        tools = [("alder/tool-%d.exe" % number, other) for number in range(1, 8)]
        text, _code = self.refused_release(tools + [("alder/bin/alder.exe", late), ("alder/bin/alder-v2.exe", late)])
        plain, details = text.split(" Details: ")
        self.assertEqual(plain, "%s %s" % (inspect_exe.LATE, inspect_exe.TIMED_RUN))
        no_runner = inspect_exe.inspect_bytes(other, "tool-1.exe")["reason"]
        self.assertEqual(details, "; ".join(
            ["alder/tool-%d.exe: %s" % (number, no_runner) for number in range(1, 7)]
            + ["alder/bin/alder-v2.exe: %s" % inspect_exe.inspect_bytes(late, "alder-v2.exe")["reason"]]))

    def test_the_details_of_a_zip_with_many_programs_that_are_no_runners(self):
        other = pe_builder.build_pe(imports=["kernel32.dll", "user32.dll"], subsystem=2)
        text, _code = self.refused_release([("alder/launcher-%d.exe" % number, other) for number in range(1, 9)])
        plain, details = text.split(" Details: ")
        self.assertTrue(plain.startswith("This file holds no runner program, only launchers. "), plain)
        no_runner = inspect_exe.inspect_bytes(other, "launcher-1.exe")["reason"]
        self.assertEqual(details, "; ".join("alder/launcher-%d.exe: %s" % (number, no_runner)
                                            for number in range(1, 7)))          # the first six, as ever

    def test_a_program_named_that_the_zip_does_not_hold(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO, exe="alder-win64/birch.exe")
        self.assertEqual(str(caught.exception), "This release holds no runner program named alder-win64/birch.exe. "
                         "Add the release again and pick one of its runner programs: alder-win64/alder.exe.")

    def test_unsafe_zip_is_refused(self):
        data = zip_bytes([("../evil.exe", b"MZ")])
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": data})
        with self.assertRaises(library.Refused) as caught:
            library.add_release(self.cfg, REPO)
        self.assertIn("zip was refused", str(caught.exception))
        self.assertTrue(self.staging_empty())

    def test_a_picked_build_added_to_a_release_runner_keeps_its_kind(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        library.add_release(self.cfg, REPO)
        exe = self.runner_folder("local", build_id=b"LIMITALDER-BUILD-ID:local;")
        added = library.add_picked(self.cfg, exe, runner_id="alder")
        self.assertEqual(added["runner"], "alder")
        source = library.get_runner(self.cfg, "alder")["source"]
        self.assertEqual((source["kind"], source["repo"], source["original_path"]), ("github-release", REPO, exe))
        self.assertEqual(len(library.list_builds(self.cfg, "alder")), 2)

    def test_cancel_during_download_leaves_nothing(self):
        data = release_zip(big=3 << 20)
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": data})
        cancel = threading.Event()
        phase = {"line": ""}

        def progress(**fields):
            phase["line"] = fields.get("line", phase["line"])
            if phase["line"].startswith("downloading") and fields.get("bytes"):
                cancel.set()

        with self.assertRaises(fetch.Cancelled):
            library.add_release(self.cfg, REPO, progress=progress, cancel=cancel)
        self.assertEqual(os.listdir(library.downloads_dir(self.cfg)), [])
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))
        self.assertTrue(self.staging_empty())

    def test_cancel_during_unpack_leaves_nothing_in_builds(self):
        data = release_zip(big=3 << 20)
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": data})
        cancel = threading.Event()
        phase = {"line": ""}

        def progress(**fields):
            phase["line"] = fields.get("line", phase["line"])
            if phase["line"].startswith("unpacking") and fields.get("bytes"):
                cancel.set()

        with self.assertRaises(fetch.Cancelled):
            library.add_release(self.cfg, REPO, progress=progress, cancel=cancel)
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))
        self.assertTrue(self.staging_empty())
        # The verified download is kept for the next try.
        self.assertEqual(os.listdir(library.downloads_dir(self.cfg)), ["%s.zip" % sha256(data)])

    def test_list_releases(self):
        data = release_zip()
        self.publish([release_answer("v0.7.6", ["alder-win64.zip", "SHA256SUMS.txt"]),
                      release_answer("v0.7.5", ["Alder-Setup.exe"], number=200001)],
                     {"alder-win64.zip": data, "SHA256SUMS.txt": ("%s  alder-win64.zip\n" % sha256(data)).encode(),
                      "Alder-Setup.exe": b"MZ"})
        listed = library.list_releases(self.cfg, REPO)
        self.assertEqual(listed["repo"], REPO)
        self.assertIsNone(listed["runner"])
        first, second = listed["releases"]
        self.assertEqual(first["asset"]["name"], "alder-win64.zip")
        self.assertEqual(first["in_library"], [])
        self.assertIsNone(second["asset"])
        self.assertTrue(second["reason"])
        added = library.add_release(self.cfg, REPO)
        listed = library.list_releases(self.cfg, REPO)
        self.assertEqual(listed["runner"], "alder")
        self.assertEqual(listed["releases"][0]["in_library"], [added["build"]])

    def test_check_updates_of_a_release_runner(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        library.add_release(self.cfg, REPO)
        self.server.add("/%s/releases/latest" % REPO, 302,
                        {"Location": self.server.base + "/%s/releases/tag/v0.7.7" % REPO})
        found = library.check_updates(self.cfg)
        self.assertEqual(found, [{"runner": "alder", "kind": "release", "current": "v0.7.6", "available": "v0.7.7"}])
        record = library.get_runner(self.cfg, "alder")
        self.assertEqual(record["update"]["available"], "v0.7.7")
        self.assertEqual(library.list_runners(self.cfg)[0]["update"]["available"], "v0.7.7")
        # Within max_age the last answer is given without asking GitHub again.
        count = len(self.server.requests)
        self.assertEqual(library.check_updates(self.cfg, max_age_s=3600), found)
        self.assertEqual(len(self.server.requests), count)

    def test_no_update_check_during_a_run(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        library.add_release(self.cfg, REPO)
        self.server.add("/%s/releases/latest" % REPO, 302,
                        {"Location": self.server.base + "/%s/releases/tag/v0.7.7" % REPO})
        count = len(self.server.requests)
        with mock.patch.object(library, "run_live", return_value=True):
            self.assertEqual(library.check_updates(self.cfg), [], "never checked: nothing to answer yet")
        self.assertEqual(len(self.server.requests), count, "no request while a run is live")
        self.assertIsNone(library.get_runner(self.cfg, "alder")["update"])
        found = library.check_updates(self.cfg)
        self.assertEqual(found[0]["available"], "v0.7.7")
        count = len(self.server.requests)
        with mock.patch.object(library, "run_live", return_value=True):
            self.assertEqual(library.check_updates(self.cfg, "alder"), found, "the last answer, not a new one")
        self.assertEqual(len(self.server.requests), count)

    def test_an_update_ends_with_its_build_and_leaves_what_else_is_open(self):
        def notes(number):
            return release_zip(extra=[("alder-win64/NOTES", b"v0.7.%d" % number)])
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        library.add_release(self.cfg, REPO)
        library.write_json(os.path.join(library.build_dir(self.cfg, "alder", "src-1"), "build.json"), {
            "key": "src-1", "source": {"kind": "source", "ref": "main", "ref_kind": "branch", "commit": TAG_COMMIT}})
        self.publish([release_answer("v0.7.%d" % n, ["alder-%d-win64.zip" % n], number=300000 + 10 * n,
                                     published="2026-0%d-01T10:00:00Z" % (n - 3)) for n in (8, 7, 5)],
                     {"alder-%d-win64.zip" % n: notes(n) for n in (8, 7, 5)})
        self.server.add("/%s/releases/latest" % REPO, 302, {
            "Location": "%s/%s/releases/tag/v0.7.8" % (self.server.base, REPO)})
        shutil.rmtree(os.path.join(self.root, "gh-cache"))
        release = {"runner": "alder", "kind": "release", "current": "v0.7.6", "available": "v0.7.7"}
        moved = dict(release, kind="rebuild", available="main@0123abc", ref="main")
        tagged = dict(release, kind="rebuild", ref="v0.7.7", commit=MAIN_COMMIT)
        still_moved, none = ("main@0123abc", "rebuild"), (None, None)
        commit, asked = library.commit_build, []

        def last(*args, **more):
            result = commit(*args, **more)
            if looked == "meanwhile":
                record = library.get_runner(self.cfg, "alder")
                library._save_runner(self.cfg, dict(record, update=dict(record["update"], checked_epoch=later())))
            asked.append(len(self.server.requests))
            return result
        # The look found v0.7.7; v0.7.8 came after it.
        for name, tag, looked, results, left in (
                ("an older one is added by hand", "v0.7.5", 0, [release], ("v0.7.8", "release")),
                ("the same, offered to Rebuild", "v0.7.5", 0, [tagged], ("v0.7.8", "rebuild")),
                ("the update takes the newest", None, 0, [release, moved], still_moved),
                ("one release offered in two kinds", None, 0, [release, tagged], none),
                ("which is there already", None, 0, [release, moved], still_moved),
                ("a release that Rebuild offers", None, 0, [tagged], none),
                ("a look made meanwhile knows better", None, "meanwhile", [release], ("v0.7.7", "release")),
                ("what it offers is added by hand", "v0.7.7", "meanwhile", [release, moved], still_moved)):
            with self.subTest(name), mock.patch.object(library, "commit_build", last):
                library._save_runner(self.cfg, dict(library.get_runner(self.cfg, "alder"), update={
                    "checked_utc": "x", "checked_epoch": 0, "available": results[0]["available"],
                    "kind": results[0]["kind"], "results": results}))
                library.add_release(self.cfg, REPO, tag=tag, runner_id="alder")
                update = library.get_runner(self.cfg, "alder")["update"]
                self.assertEqual((update["available"], update["kind"]), left)
                if left == ("v0.7.8", "rebuild"):
                    self.assertEqual(library.offered_ref(update["results"][0]), "v0.7.8", "what Rebuild asks for")
                self.assertEqual(len(self.server.requests), asked[-1], "GitHub is not asked once the build is there")

    def test_a_replaced_release_is_a_new_build(self):
        first = release_zip()
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": first})
        old = library.add_release(self.cfg, REPO)
        listed = library.list_releases(self.cfg, REPO)["releases"][0]
        self.assertEqual((listed["in_library"], listed["replaced"], listed["note"]), ([old["build"]], False, None))
        # The publisher uploads another file under the same tag (gh release upload --clobber).
        second = release_zip(extra=[("alder-win64/NOTES", b"rebuilt and uploaded again")])
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": second})
        # Later, when the cached answer of the release list is no longer fresh (github.FRESH_S).
        shutil.rmtree(os.path.join(self.root, "gh-cache"))
        listed = library.list_releases(self.cfg, REPO)["releases"][0]
        self.assertTrue(listed["replaced"])
        self.assertIn("the publisher replaced release v0.7.6", listed["note"])
        self.assertIn(old["build"], listed["note"])
        new = library.add_release(self.cfg, REPO)
        self.assertTrue(new["added"])
        self.assertEqual(new["build"], "rel-v0.7.6-%s" % sha256(second)[:8])
        self.assertNotEqual(new["build"], old["build"])
        self.assertTrue(any("the publisher replaced release v0.7.6" in text for text in new["warnings"]))
        record = library.get_build(self.cfg, "alder", new["build"])
        self.assertIn("the publisher replaced", " ".join(record["warnings"]))
        both = {old["build"], new["build"]}
        self.assertEqual({build["key"] for build in library.list_builds(self.cfg, "alder")}, both)
        listed = library.list_releases(self.cfg, REPO)["releases"][0]
        self.assertEqual((set(listed["in_library"]), listed["replaced"]), (both, False))

    def newest(self, tag, *releases):
        """GitHub publishes these releases, (tag, {file name: its bytes}) with the newest first, and names this one as
        the latest. What it answered before is not remembered."""
        shutil.rmtree(os.path.join(self.root, "gh-cache"), ignore_errors=True)
        published = []
        for number, (name, files) in enumerate(releases):
            answer = release_answer(name, list(files), number=300000 + 10 * number,
                                    published="2026-03-%02dT10:00:00Z" % (20 - number))
            published += fx.serve_releases(self.server, REPO, [answer], files, redirect=False)
            self.server.add(self.at(name), 200, {}, published[-1])
        self.server.add("/api/repos/%s/releases?per_page=30" % REPO, 200, {}, published)
        self.server.add("/%s/releases/latest" % REPO, 302, {
            "Location": "%s/%s/releases/tag/%s" % (self.server.base, REPO, tag)})

    @staticmethod
    def at(tag):
        return "/api/repos/%s/releases/tags/%s" % (REPO, tag)

    def looked(self):
        """What a look now finds for the card, (the offer, why there is none), and the API requests that it cost."""
        before = len(self.server.requests)
        [found] = library.check_updates(self.cfg, "alder")
        self.assertEqual(library.get_runner(self.cfg, "alder")["update"]["available"], found["available"], "the badge")
        self.assertIsNone(library.get_runner(self.cfg, "alder")["unavailable_since"])
        return found["available"], found.get("text"), [
            path for _method, path, _headers in self.server.requests[before:] if path.startswith("/api/")]

    def tags(self):
        """{the release a build is from: the build's key}"""
        return {build["source"]["tag"]: build["key"] for build in library.list_builds(self.cfg, "alder")}

    SAME = "v3.2.0 has the same file as v3.1.0"

    def test_a_release_with_the_file_of_a_build_is_no_update(self):
        # Live: three releases with the very same zip became three builds, and a comparison of two of them is noise.
        zipped, other = {"alder-win64.zip": release_zip()}, release_zip(extra=[("alder-win64/NOTES", b"new")])
        self.newest("v3.1.0", ("v3.1.0", zipped))
        library.add_release(self.cfg, REPO)
        self.newest("v3.2.0", ("v3.2.0", zipped), ("v3.1.0", zipped))
        self.assertEqual(self.looked(), (None, self.SAME, [self.at("v3.2.0")]))
        self.assertEqual(library.look_for_updates(self.cfg)["message"], "No updates found.")
        listed = library.list_releases(self.cfg, REPO)["releases"]
        self.assertEqual([(one["in_library"], one["replaced"], one["note"]) for one in listed],
                         [([], False, self.SAME + ", which is in your library"), ([self.tags()["v3.1.0"]], False, None)])
        # GitHub gives no answer: what is known stays.
        shutil.rmtree(os.path.join(self.root, "gh-cache"))
        self.server.add(self.at("v3.2.0"), 500, {}, b"")
        self.assertEqual(self.looked()[:2], (None, self.SAME))
        # The publisher had uploaded the old file by mistake, and puts the right one in its place.
        self.newest("v3.2.0", ("v3.2.0", {"alder-win64.zip": other}), ("v3.1.0", zipped))
        self.assertEqual(self.looked(), ("v3.2.0", None, [self.at("v3.2.0")]))
        shutil.rmtree(os.path.join(self.root, "gh-cache"))
        self.assertEqual(self.looked(), ("v3.2.0", None, []), "what is known to be an update is not asked for again")
        self.assertTrue(library.add_release(self.cfg, REPO, runner_id="alder")["added"])
        self.assertEqual((sorted(self.tags()), self.looked()), (["v3.1.0", "v3.2.0"], (None, None, [])))

    def test_a_release_that_no_longer_has_the_known_file_is_an_update_again(self):
        old, new, other = (release_zip(extra=[("alder-win64/NOTES", text)]) for text in (b"1", b"2", b"3"))
        self.newest("v3.1.0", ("v3.1.0", {"alder-v3.1.0-win64.zip": old}))
        library.add_release(self.cfg, REPO)
        there, beside = {"alder-v3.2.0-win64.zip": old}, {"alder-v3.2.0-other-win64.zip": new}
        for name, first, then, offered in (
                ("two others", there, {"alder-a-win64.zip": new, "alder-b-win64.zip": other}, "v3.2.0"),
                ("two others, one with the usual name", there, dict(beside, **{"alder-v3.2.0-win64.zip": other}),
                 "v3.2.0"),
                ("an installer", there, {"alder-setup.exe": b"MZ"}, "v3.2.0"), ("nothing yet", there, {}, "v3.2.0"),
                ("one of two, and which is not known", {"alder-a-win64.zip": old},
                 {"alder-a-win64.zip": old, "alder-b-win64.zip": new}, "v3.2.0"),
                ("the old one still has the usual name", there, dict(there, **beside), None)):
            with self.subTest(name):
                self.newest("v3.2.0", ("v3.2.0", first))
                self.assertEqual(self.looked()[:2], (None, self.SAME))
                self.newest("v3.2.0", ("v3.2.0", then))
                for _look in range(2):
                    self.assertEqual(self.looked()[:2], (offered, None if offered else self.SAME))
        # The user picks one himself, and it is the file that is there: that is the answer, also for the next look.
        for picked, files in (("alder-a-win64.zip", {"alder-a-win64.zip": old, "alder-b-win64.zip": new}),
                              ("alder-v3.2.0-win64.zip", dict(there, **beside))):
            with self.subTest(picked=picked):
                record = library.get_runner(self.cfg, "alder")
                library._save_runner(self.cfg, dict(record, release_files={}))
                self.newest("v3.2.0", ("v3.2.0", files))
                self.assertEqual(self.looked()[0], "v3.2.0")
                self.assertFalse(library.add_release(self.cfg, REPO, tag="v3.2.0", asset=picked)["added"])
                self.assertEqual(self.looked()[:2], (None, self.SAME))

    def test_a_release_that_is_there_as_another_one_counts_as_long_as_that_build_is_there(self):
        zipped = {"alder-win64.zip": release_zip()}
        self.newest("v3.1.0", ("v3.1.0", zipped),
                    ("v3.0.0", {"alder-old-win64.zip": release_zip(extra=[("alder-win64/NOTES", b"old")])}))
        for tag in ("v3.0.0", "v3.1.0"):
            library.add_release(self.cfg, REPO, tag=tag)
        self.newest("v3.2.0", ("v3.2.0", zipped))
        self.assertEqual(self.looked()[:2], (None, self.SAME))
        library.remove_build(self.cfg, "alder", self.tags()["v3.1.0"])
        self.assertEqual(library.get_runner(self.cfg, "alder")["update"]["available"], "v3.2.0", "at once")
        self.assertEqual(self.looked(), ("v3.2.0", None, []))
        self.assertTrue(library.add_release(self.cfg, REPO, runner_id="alder")["added"])

    def test_a_release_that_is_there_by_its_file_is_no_offer_to_rebuild_either(self):
        # A tag that is in the library in one form is no update in any (_is_new). When the publisher had uploaded the
        # old file by mistake and replaces it, both offers come back.
        old, new = release_zip(), release_zip(extra=[("alder-win64/NOTES", b"new")])
        self.newest("v3.1.0", ("v3.1.0", {"alder-win64.zip": old}))
        library.add_release(self.cfg, REPO)
        library.write_json(os.path.join(library.build_dir(self.cfg, "alder", "src-1"), "build.json"), {
            "key": "src-1", "source": {"kind": "source", "ref": "v3.1.0", "ref_kind": "tag", "commit": TAG_COMMIT}})
        moved = hashlib.sha1(b"constructed v3.1.0 moved").hexdigest()
        for zipped, commit, offered in ((old, TAG_COMMIT, [None, None]), (new, TAG_COMMIT, ["v3.2.0", "v3.2.0"]),
                                        (old, moved, [None, "v3.1.0@%s" % moved[:7]])):
            self.newest("v3.2.0", ("v3.2.0", {"alder-win64.zip": zipped}))
            self.server.add("/%s.git/info/refs?service=git-upload-pack" % REPO, 200,
                            {"Content-Type": "application/x-git-upload-pack-advertisement"},
                            refs_body({"v3.1.0": commit, "v3.2.0": MAIN_COMMIT}, {"main": MAIN_COMMIT}))
            library._save_runner(self.cfg, dict(library.get_runner(self.cfg, "alder"), release_files={}))
            with self.subTest(offered=offered):
                self.assertEqual([one["available"] for one in library.check_updates(self.cfg, "alder")], offered)

    def test_an_update_to_a_release_with_the_file_of_a_build_adds_nothing(self):
        zipped = {"alder-win64.zip": release_zip()}
        self.newest("v3.1.0", ("v3.1.0", zipped))
        there = library.add_release(self.cfg, REPO)
        self.newest("v3.2.0", ("v3.2.0", zipped), ("v3.1.1", zipped), ("v3.1.0", zipped))
        # Without an answer about its file the newer release is offered, and Update says what it is.
        for status, headers in ((500, {}), (404, {}), (403, {"X-RateLimit-Remaining": "0"})):
            self.server.add(self.at("v3.2.0"), status, headers, b"")
            self.assertEqual(self.looked()[:2], ("v3.2.0", None), status)
        update = library.add_release(self.cfg, REPO, runner_id="alder")
        self.assertEqual((update["build"], update["added"], update["warnings"]), (there["build"], False, []))
        self.assertEqual(update["message"], self.SAME + ", which is in your library: nothing was added.")
        self.assertEqual(list(self.tags()), ["v3.1.0"])
        self.assertIsNone(library.get_runner(self.cfg, "alder")["update"]["available"], "the offer has ended")
        self.assertEqual(self.looked()[:2], (None, self.SAME), "also of the next look, which gets no answer either")
        # The same from the Add runner dialog; and of what is there under its own name nothing else is said.
        self.assertEqual(library.add_release(self.cfg, REPO, tag="v3.1.1")["same"],
                         "v3.1.1 has the same file as v3.1.0, which is in your library: nothing was added.")
        self.assertNotIn("same", library.add_release(self.cfg, REPO, tag="v3.1.0"))
        self.assertEqual(list(self.tags()), ["v3.1.0"])

    def test_another_program_of_the_same_file_is_a_build_of_its_own_under_another_release_too(self):
        zipped = {"alder-win64.zip": release_zip(extra=[
            ("alder-win64/alder-compat.exe", pe_builder.runner_pe("LARP", ALDER_ID, extra=[b"compat"]))])}
        self.newest("v3.2.0", ("v3.2.0", zipped), ("v3.1.0", zipped))
        for tag, program, added in (("v3.1.0", "alder.exe", True), ("v3.2.0", "alder.exe", False),
                                    ("v3.2.0", "alder-compat.exe", True), ("v3.1.0", "alder-compat.exe", False)):
            with self.subTest(tag=tag, program=program):
                result = library.add_release(self.cfg, REPO, tag=tag, exe=program)
                self.assertEqual((result["added"], "same" in result), (added, not added))
        self.assertEqual({(build["source"]["tag"], build["exe"]["name"])
                          for build in library.list_builds(self.cfg, "alder")},
                         {("v3.1.0", "alder.exe"), ("v3.2.0", "alder-compat.exe")})

    def test_of_several_files_the_one_an_update_takes_counts(self):
        old, new = release_zip(), release_zip(extra=[("alder-win64/NOTES", b"new")])
        self.newest("v3.1.0", ("v3.1.0", {"alder-v3.1.0-win64.zip": old}))
        library.add_release(self.cfg, REPO)
        for name, files, offered in (
                ("a part has changed", {"alder-v3.2.0-win64.zip": old, "alder-v3.2.0-shaders-win64.zip": new}, None),
                ("a part is the old file", {"alder-v3.2.0-win64.zip": new, "alder-v3.2.0-shaders-win64.zip": old},
                 "v3.2.0"),
                ("the user has to pick one", {"alder-a-win64.zip": old, "alder-b-win64.zip": new}, "v3.2.0"),
                ("there is none yet", {}, "v3.2.0")):
            with self.subTest(name):
                record = library.get_runner(self.cfg, "alder")
                library._save_runner(self.cfg, dict(record, release_files={}))
                self.newest("v3.2.0", ("v3.2.0", files))
                self.assertEqual(self.looked()[0], offered)

    def test_a_release_that_was_replaced_by_the_file_of_another_one_says_both(self):
        old, new = release_zip(), release_zip(extra=[("alder-win64/NOTES", b"new")])
        self.newest("v3.2.0", ("v3.2.0", {"alder-2-win64.zip": new}), ("v3.1.0", {"alder-1-win64.zip": old}))
        for tag in ("v3.1.0", "v3.2.0"):
            library.add_release(self.cfg, REPO, tag=tag)
        self.newest("v3.2.0", ("v3.2.0", {"alder-2-win64.zip": old}), ("v3.1.0", {"alder-1-win64.zip": old}))
        listed = library.list_releases(self.cfg, REPO)["releases"][0]
        self.assertTrue(listed["replaced"])
        self.assertIn("the publisher replaced release v3.2.0", listed["note"])
        self.assertIn("adding it gives no new build, because %s, and build rel-v3.2.0-" % self.SAME, listed["note"])
        self.assertFalse(library.add_release(self.cfg, REPO, runner_id="alder")["added"])
        self.assertEqual(sorted(self.tags()), ["v3.1.0", "v3.2.0"])

    def test_a_vanished_repository_keeps_its_builds(self):
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        added = library.add_release(self.cfg, REPO)
        self.server.add("/%s/releases/latest" % REPO, 404, {}, b"")
        self.server.add("/%s.git/info/refs?service=git-upload-pack" % REPO, 404, {}, b"")
        found = library.check_updates(self.cfg, "alder")
        self.assertTrue(found[0].get("error"))
        record = library.get_runner(self.cfg, "alder")
        self.assertTrue(record["unavailable_since"])
        self.assertEqual(library.get_build(self.cfg, "alder", added["build"])["key"], added["build"])

    def test_an_update_from_a_blocked_repository_is_no_longer_offered(self):
        # Live: the project was blocked after the last check, and its card went on offering the new version.
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": release_zip()})
        library.add_release(self.cfg, REPO)
        record = library.get_runner(self.cfg, "alder")
        record["update"] = {"checked_utc": "2026-01-01T00:00:00Z", "checked_epoch": 1.0, "available": "v0.9.0",
                            "kind": "release", "results": []}
        library._save_runner(self.cfg, record)
        for blocked in (library.github.Blocked(REPO, "dmca", None, None), library.github.NotFound("gone", 404)):
            with mock.patch.object(library.github, "releases", side_effect=blocked):
                with self.assertRaises(type(blocked)):
                    library.add_release(self.cfg, REPO, runner_id="alder")
            record = library.get_runner(self.cfg, "alder")
            self.assertIsNone(record["update"]["available"])
            self.assertTrue(record["unavailable_since"])
            self.assertRegex(record["update"]["results"][0]["error"], r"; its builds stay usable \(unavailable since "
                             r"\d{4}-\d\d-\d\d \d\d:\d\d UTC\)$")


class FurtherRuntime(ServerBase):
    """A program that asks for another version of the Direct3D 12 runtime than the setup's and brings none: rbench
    downloads the version it has pins for, when the user has read of that, and puts it into the build."""

    SAYS = "The program needs version 621 of Microsoft's Direct3D 12 runtime and does not bring it. rbench downloads "
    PLACES = {"D3D12/" + name: name for name in ("D3D12Core.dll", "LICENSE.txt", "LICENSE-CODE.txt")}

    def setUp(self):
        super().setUp()
        self.nuget, self.files = fx.serve_runtime(self, self.root, pe_builder.d3d12_core_pe(621))
        self.exe = self.runner_folder("alder", sdk_version=621)

    def asks(self, call, *args, **options):
        with self.assertRaises(library.RuntimeNeeded) as caught:
            call(self.cfg, *args, **options)
        question = caught.exception.question
        self.assertTrue(question["runtime"].startswith(self.SAYS + "it too: version 1.621.0 ("), question["runtime"])
        self.assertEqual(str(caught.exception), question["runtime"] + " You have not agreed to that yet, so nothing "
                         "was added. Start it again and rbench asks you")
        self.assertEqual((self.nuget.asked, self.staging_empty()), ([], True))
        return question["again"]

    def assert_brought(self, added):
        payload = library.payload_dir(self.cfg, added["runner"], added["build"])
        for place, name in self.PLACES.items():
            with open(os.path.join(payload, *place.split("/")), "rb") as handle:
                self.assertEqual(handle.read(), self.files[name])
        self.assertEqual(sorted(os.listdir(os.path.join(payload, "D3D12"))), sorted(self.files))
        self.assertEqual(library.get_build(self.cfg, added["runner"], added["build"])["runtimes"],
                         {"d3d12": "payload", "d3d12_version": "1.621.0"})
        self.assertIsNone(hosts.payload_problem(self.cfg, added["runner"], added["build"]))

    def release(self, tag, data=None):
        """A release whose program asks for 621; the D3D12 folder in it is of no use to that. Returns its zip (data)."""
        data = data or release_zip(runner=False, extra=[("alder-win64/alder.exe", pe_builder.runner_pe(
            "LARP", ALDER_ID + tag.encode(), sdk_version=621))])
        shutil.rmtree(os.path.join(self.root, "gh-cache"), True)
        self.publish([release_answer(tag, ["alder-win64.zip"])], {"alder-win64.zip": data})
        return data

    def test_a_picked_program_says_so_first_and_comes_with_the_runtime(self):
        found = library.inspect_program(self.cfg, self.exe)
        self.assertTrue(found["ok"])
        self.assertTrue(found["runtime"].startswith(self.SAYS), found["runtime"])
        self.assertEqual(self.asks(library.add_picked, self.exe, version="2"), {"kind": "picked", "version": "2"})
        self.assertEqual(library.runner_ids(self.cfg), [])
        lines = []
        added = library.add_picked(self.cfg, self.exe, runtime=True,
                                   progress=lambda **fields: lines.append(fields.get("line") or ""))
        self.assert_brought(added)
        self.assertTrue(any("downloading https://api.nuget.org/" in line for line in lines), lines)
        # The next one that asks for it needs no download and no word about one, and has the same files.
        birch = self.runner_folder("birch", sdk_version=621, build_id=BIRCH_ID, d3d12=619)
        found = library.inspect_program(self.cfg, birch)
        self.assertEqual((found["runtime"], found["warnings"][0]), (None, (
            "the D3D12 folder beside the program holds runtime 619, but the program asks for 621: rbench uses its own "
            "runtime instead")))
        self.assert_brought(library.add_picked(self.cfg, birch))
        self.assertEqual(len(self.nuget.asked), 1)
        # When Windows does not confirm its signature any more, a download is needed again: that is asked first.
        self.nuget.asked.clear()
        spruce = self.runner_folder("spruce", sdk_version=621, build_id=BIRCH_ID.replace(b"BIRCH", b"SPRUCE"))
        with mock.patch.object(library.runtimes, "_check_folder", return_value=["it has no valid signature"]):
            self.asks(library.add_picked, spruce)
        self.assertTrue(library.inspect_program(self.cfg, spruce)["runtime"].startswith(self.SAYS))

    def test_a_program_that_brings_the_runtime_keeps_its_own(self):
        exe = self.runner_folder("spruce", sdk_version=621, d3d12=621)
        self.assertIsNone(library.inspect_program(self.cfg, exe)["runtime"])
        added = library.add_picked(self.cfg, exe)
        self.assertEqual(library.get_build(self.cfg, added["runner"], added["build"])["runtimes"], {"d3d12": "payload"})
        self.assertEqual(self.nuget.asked, [])

    def test_a_flight_uses_it_without_the_runtime_of_the_setup(self):
        added = library.add_picked(self.cfg, self.exe, runtime=True)
        record = hosts.sync_host(self.cfg, added["runner"], added["build"], "shvi")
        self.assertEqual(record["d3d12"]["source"], "payload")
        with open(os.path.join(record["host_dir"], "D3D12", "D3D12Core.dll"), "rb") as handle:
            self.assertEqual(handle.read(), self.files["D3D12Core.dll"])

    def test_no_network_or_another_file_than_the_pinned_one_adds_nothing(self):
        url = next(iter(self.nuget.routes))
        good = self.nuget.routes[url]
        for answer, why in (((503, {}, b""), "503"), ((200, {}, b"x" * len(good[2])), "SHA-256")):
            self.nuget.add(url, *answer)
            with self.subTest(why=why), self.assertRaises(library.Refused) as caught:
                library.add_picked(self.cfg, self.exe, runtime=True)
            plain, details = str(caught.exception).split(" Details: ")
            self.assertEqual(plain, "Nothing was added: the program needs version 621 of Microsoft's Direct3D 12 "
                                    "runtime, and rbench could not download it. Try again later.")
            self.assertIn(why, details)
            self.assertEqual((library.runner_ids(self.cfg), self.staging_empty()), ([], True))
        self.nuget.add(url, *good)
        cancel = threading.Event()
        with self.assertRaises(fetch.Cancelled):
            library.add_picked(self.cfg, self.exe, runtime=True, cancel=cancel, progress=lambda **_fields: cancel.set())
        self.assertEqual((library.runner_ids(self.cfg), self.staging_empty()), ([], True))
        self.assert_brought(library.add_picked(self.cfg, self.exe, runtime=True))

    def test_a_release_says_beforehand_what_it_may_need(self):
        self.release("v0.7.6")
        self.assertTrue(library.list_releases(self.cfg, REPO)["runtime"].startswith(
            "If the program needs another version of Microsoft's Direct3D 12 runtime than the setup's and does not "
            "bring it, rbench downloads it too: version 1.621.0 ("))
        self.assertEqual(self.asks(library.add_release, REPO), {"kind": "release", "tag": "v0.7.6"})
        added = library.add_release(self.cfg, REPO, runtime=True)
        self.assert_brought(added)
        self.assertIsNone(library.list_releases(self.cfg, REPO)["runtime"], "nothing is left to download")
        self.assertEqual(len(self.nuget.asked), 1)

    def test_an_update_asks_with_what_starts_it_again(self):
        data = release_zip()
        self.publish([release_answer("v0.7.6", ["alder-win64.zip"])], {"alder-win64.zip": data})
        runner = library.add_release(self.cfg, REPO)["runner"]
        self.release("v0.7.7")
        again = self.asks(library.add_release, REPO, runner_id=runner)
        self.assertEqual(again, {"kind": "release", "tag": "v0.7.7"})
        self.assertEqual(len(library.list_builds(self.cfg, runner)), 1)
        self.assert_brought(library.add_release(self.cfg, REPO, runner_id=runner, tag=again["tag"], runtime=True))

    def test_a_release_with_the_file_of_a_build_asks_for_no_runtime(self):
        data = self.release("v0.7.6")
        there = library.add_release(self.cfg, REPO, runtime=True)
        shutil.rmtree(os.path.join(self.lib, "runtimes", "d3d12-621"))      # only the build has it still
        self.nuget.asked.clear()
        for tag, same in (("v0.7.6", False), ("v0.7.7", True)):
            self.release(tag, data)
            for options in ({"runner_id": "alder"}, {"runtime": True}):
                with self.subTest(tag=tag, options=options):
                    result = library.add_release(self.cfg, REPO, **options)
                    self.assertEqual((result["build"], result["added"], "same" in result),
                                     (there["build"], False, same))
        self.assertEqual(self.nuget.asked, [])
        self.assert_brought(there)
        # Never a build without the runtime: not even when the other one is removed while this one is made.
        copy = library.copy_payload

        def removing(*args):
            library.remove_build(self.cfg, "alder", there["build"])
            return copy(*args)

        with mock.patch.object(library, "copy_payload", removing), self.assertRaises(library.Refused):
            library.add_release(self.cfg, REPO, runner_id="alder")
        self.assertEqual((library.list_builds(self.cfg, "alder"), self.staging_empty()), ([], True))


# ---------------------------------------------------------------- way 2: a release on another site

class OtherSites(Base):
    """The same way from a site that runs Forgejo or Gitea: which hosts are used, and who agreed to them."""

    THERE = "%s/%s" % (ff.SITE, REPO)
    HUB = "%s/%s" % (ff.HUB, REPO)

    def setUp(self):
        super().setUp()
        self.sites = ff.Sites().use(self)
        self.files = {}

    def one(self, tag, checked=True, **more):
        data = self.files[tag] = release_zip(extra=[("alder-win64/NOTES", tag.encode())])
        files = {"alder-win64.zip": data}
        if checked:
            files["SHA256SUMS.txt"] = ("%s  alder-win64.zip\n" % sha256(data)).encode()
        return ff.release(tag, files, **more)

    def publish(self, *releases, host=ff.SITE, store=ff.STORE, **more):
        self.sites.publish(host, REPO, releases, store=store, **more)
        self.sites.refs(host, REPO, refs_body({item["tag"]: hashlib.sha1(item["tag"].encode()).hexdigest()
                                               for item in releases}, {"main": MAIN_COMMIT}))
        self.sites.asked.clear()

    def asked_for(self, call, *args, **options):
        """What a refusal asks the user, as the task's record hands it to the page."""
        with self.assertRaises(Exception) as caught:
            call(self.cfg, *args, **options)
        return dict(caught.exception.question, said=str(caught.exception))

    def add(self, *args, **options):
        return library.add_release(self.cfg, *args, hosts=[ff.SITE, ff.STORE], **options)

    def test_nothing_is_downloaded_before_the_user_has_agreed_to_the_hosts(self):
        self.publish(self.one("v1.0.0"))
        asked = self.asked_for(library.add_release, "https://" + self.THERE, tag="v1.0.0", asset="alder-win64.zip")
        self.assertEqual((asked["hosts"], asked["tag"], asked["asset"]),
                         ([ff.SITE, ff.STORE], "v1.0.0", "alder-win64.zip"))
        self.assertEqual(library.file_hosts(self.cfg, self.THERE, "v1.0.0", "alder-win64.zip"),
                         {"hosts": [ff.SITE, ff.STORE]})
        self.assertEqual(set(self.sites.hosts()), {ff.SITE})
        self.assertFalse(os.path.isdir(os.path.join(self.lib, "runners")))
        self.assertFalse(os.path.isdir(library.downloads_dir(self.cfg)))
        added = self.add("https://" + self.THERE, tag="v1.0.0", asset="alder-win64.zip")
        self.assertEqual(set(self.sites.hosts()), {ff.SITE, ff.STORE})
        self.assertEqual((added["runner"], added["build"], added["added"], added["warnings"]),
                         ("alder", "rel-v1.0.0-%s" % sha256(self.files["v1.0.0"])[:8], True, []))
        self.assertNotIn("unchecked", added)
        source = library.get_build(self.cfg, "alder", added["build"])["source"]
        self.assertEqual((source["kind"], source["repo"], source["tag"], source["commit"], source["checked_by"]),
                         ("release", self.THERE, "v1.0.0", hashlib.sha1(b"v1.0.0").hexdigest(), ["SHA256SUMS.txt"]))
        [runner] = library.list_runners(self.cfg)
        self.assertEqual((runner["display_name"], runner["source"]["repo"], runner["source"]["address"],
                          runner["source"]["hosts"]),
                         ("alder", self.THERE, "https://" + self.THERE, [ff.SITE, ff.STORE]))
        self.assertTrue(self.staging_empty())

    def test_a_file_without_a_checksum_is_added_and_said_to_be_unchecked(self):
        said = "the release on forge.example.org gives no SHA-256 for alder-win64.zip: rbench can check only its size"
        self.publish(self.one("v1.0.0", checked=False))
        added = self.add(self.THERE)
        self.assertEqual(added["unchecked"], "T" + said[1:])
        self.assertIn(said, library.get_build(self.cfg, "alder", added["build"])["warnings"])

    def test_an_update_says_too_that_a_file_is_unchecked(self):
        self.publish(self.one("v1.0.0"))
        self.assertNotIn("message", self.add(self.THERE))
        self.publish(self.one("v1.1.0", checked=False), self.one("v1.0.0"))
        lines = []
        update = library.add_release(self.cfg, self.THERE, runner_id="alder",
                                     progress=lambda **fields: lines.append(fields.get("line")))
        said = "he release on forge.example.org gives no SHA-256 for alder-win64.zip: rbench can check only its size"
        self.assertEqual(update["message"], "T" + said, "which ends the task's box and stands in its message")
        self.assertLess(lines.index("t" + said), lines.index("downloading alder-win64.zip"))

    def test_two_hosts_with_the_same_owner_and_name_are_two_sources(self):
        self.publish(self.one("v1.0.0"))
        self.publish(self.one("v1.1.0"), host=ff.HUB, store=None)
        self.add(self.THERE)
        added = library.add_release(self.cfg, self.HUB, hosts=[ff.HUB])
        self.assertEqual((added["runner"], library.runner_ids(self.cfg)), ("alder-2", ["alder", "alder-2"]))
        self.assertEqual([runner["display_name"] for runner in library.list_runners(self.cfg)],
                         ["alder", "alder (hub.example.net)"], "results are told apart by the name")
        library.add_release(self.cfg, self.HUB, hosts=[ff.HUB])
        self.assertEqual(library.get_runner(self.cfg, "alder-2")["display_name"], "alder (hub.example.net)")
        self.assertEqual([library.find_runner_by_repo(self.cfg, repo) for repo in (self.THERE.upper(), self.HUB, REPO)],
                         ["alder", "alder-2", None])
        self.assertEqual(library.name_for(self.cfg, REPO), "alder (GitHub)", "also when GitHub's is the later one")
        library.rename_runner(self.cfg, "alder", display_name="mine")
        self.assertEqual(library.name_for(self.cfg, REPO), "alder")

    def test_runners_from_github_alone_are_named_as_ever(self):
        record = {"id": "alder", "display_name": "alder", "source": {"kind": "github-release", "repo": "another/alder"}}
        with mock.patch.object(library, "runner_ids", return_value=["alder"]), \
                mock.patch.object(library, "get_runner", return_value=record):
            self.assertEqual((library.name_for(self.cfg, REPO), library.name_for(self.cfg, self.THERE)),
                             ("alder", "alder (forge.example.org)"))

    def test_a_list_without_stable_releases_names_the_way_to_the_others(self):
        self.publish(ff.release("v0.8.0-rc1", prerelease=True))
        listed = library.list_releases(self.cfg, self.THERE)
        self.assertEqual((listed["releases"], listed["note"]),
                         ([], "this repository has no stable releases: switch on \"Include pre-releases\" to see "
                              "whether it has others, or build it from source"))
        listed = library.list_releases(self.cfg, self.THERE, include_pre=True)
        self.assertEqual((len(listed["releases"]), listed["note"]), (1, None))
        self.publish()
        listed = library.list_releases(self.cfg, self.THERE, include_pre=True)
        self.assertEqual(listed["note"], "this repository has no releases; build it from source instead")

    def test_the_list_says_where_the_files_of_a_release_without_files_are(self):
        link = "Get it [here](https://%s/releases/download/v1.2.0/alder-win64.zip)." % self.HUB
        self.publish(ff.release("v1.2.0", body=link), ff.release("v1.1.0", body="Soon."), self.one("v1.0.0"))
        listed = library.list_releases(self.cfg, self.THERE)
        there = {"host": ff.HUB, "repo": self.HUB, "address": "https://" + self.HUB}
        self.assertEqual([(one["tag"], one["elsewhere"], one["asset"] and one["asset"]["checks"])
                          for one in listed["releases"]],
                         [("v1.2.0", there, None), ("v1.1.0", None, None), ("v1.0.0", None, ["SHA256SUMS.txt"])])
        self.assertEqual(listed["releases"][0]["reason"], "release v1.2.0 has no files on forge.example.org: its text "
                                                          "says that they are on hub.example.net")
        self.assertIn("this release has no files to download", listed["releases"][1]["reason"])
        self.assertEqual((listed["repo"], listed["runner"]), (self.THERE, None))
        # The newest release is what an update would take: it asks, and looks there only when it is told to.
        self.add(self.THERE, tag="v1.0.0")
        asked = self.asked_for(library.add_release, self.THERE, runner_id="alder")
        self.assertEqual((asked["elsewhere"], asked["said"]), (
            there, listed["releases"][0]["reason"] + ". To look there, use Add runner, Download release, with the "
            "address https://%s" % self.HUB))
        self.assertNotIn(ff.HUB, self.sites.hosts())
        # What comes from there is another runner, which remembers what led to it.
        self.publish(self.one("v1.2.0"), host=ff.HUB, store=None)
        added = library.add_release(self.cfg, self.HUB, hosts=[ff.HUB], named_by=self.THERE)
        self.assertEqual([(one["id"], one["source"].get("named_by")) for one in library.list_runners(self.cfg)],
                         [("alder", None), (added["runner"], self.THERE)])

    def test_a_removed_runner_has_its_id_back_by_the_address_or_by_the_program(self):
        self.publish(self.one("v1.0.0"))
        added = self.add(self.THERE)
        by_hand = os.path.join(self.root, "by-hand", "alder")
        shutil.copytree(library.payload_dir(self.cfg, "alder", added["build"]), by_hand)
        library.remove_runner(self.cfg, "alder")
        os.remove(os.path.join(self.lib, "library.json"))               # as if it had never been there
        pick = lambda: library.add_picked(self.cfg, os.path.join(by_hand, "alder.exe"))["runner"]
        self.assertEqual(pick(), "alder")
        library.remove_runner(self.cfg, "alder")
        self.assertEqual(self.add(self.THERE)["runner"], "alder", "the program that was picked, now from its address")
        self.assertEqual(library.get_runner(self.cfg, "alder")["display_name"], "alder")
        library.remove_runner(self.cfg, "alder")
        self.assertEqual(library.removed_runners(self.cfg)["alder"]["path"], os.path.join(by_hand, "alder.exe"))
        self.assertEqual(pick(), "alder", "and the release's program, picked by hand")
        library.remove_runner(self.cfg, "alder")
        self.assertEqual(library.new_runner_id(self.cfg, "alder", self.THERE), "alder", "its address is still known")

    def test_what_was_added_from_the_site_a_release_led_to_is_no_update_any_more(self):
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        self.publish(ff.release("v1.2.0"), self.one("v1.0.0"))
        self.assertEqual(library.check_updates(self.cfg)[0]["available"], "v1.2.0")
        self.publish(self.one("v1.3.0"), self.one("v1.2.0"), host=ff.HUB, store=None)
        library.add_release(self.cfg, self.HUB, tag="v1.2.0", hosts=[ff.HUB])
        offered = lambda: library.get_runner(self.cfg, "alder")["update"]["available"]
        self.assertEqual(offered(), "v1.2.0", "nothing says that the two are one project")
        library.add_release(self.cfg, self.HUB, tag="v1.2.0", hosts=[ff.HUB], named_by=self.THERE)
        self.assertIsNone(offered(), "the card shows it at once")
        self.assertIsNone(library.check_updates(self.cfg, "alder")[0]["available"], "and so does the next look")
        # What is not there yet is offered, until the other runner is updated to it.
        self.publish(ff.release("v1.3.0"), ff.release("v1.2.0"), self.one("v1.0.0"))
        self.assertEqual(library.check_updates(self.cfg, "alder")[0]["available"], "v1.3.0")
        library.add_release(self.cfg, self.HUB, runner_id="alder-2")
        self.assertIsNone(offered())
        # Also when the one that is there has the same file, so that nothing is added.
        self.publish(ff.release("v1.4.0"), ff.release("v1.3.0"), self.one("v1.0.0"))
        self.assertEqual(library.check_updates(self.cfg, "alder")[0]["available"], "v1.4.0")
        self.publish(ff.release("v1.4.0", {"alder-win64.zip": self.files["v1.3.0"]}), host=ff.HUB, store=None)
        self.assertFalse(library.add_release(self.cfg, self.HUB, runner_id="alder-2")["added"])
        self.assertIsNone(offered())

    def test_a_site_of_another_kind_is_refused_before_it_is_asked_for_releases(self):
        self.sites.add("https://%s/api/v1/version" % ff.SITE, 404, {}, b"<html>")
        with self.assertRaises(forge.NotForge):
            library.list_releases(self.cfg, self.THERE)
        self.assertEqual(len(self.sites.asked), 1)

    def test_an_update_from_the_same_hosts_asks_nothing(self):
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        self.publish(self.one("v1.1.0"), self.one("v1.0.0"))
        self.assertEqual(library.check_updates(self.cfg),
                         [{"runner": "alder", "kind": "release", "current": "v1.0.0", "available": "v1.1.0"}])
        self.assertEqual(self.sites.paths(), ["%s/api/v1/repos/%s/releases/latest" % (ff.SITE, REPO)], "one request")
        update = library.add_release(self.cfg, self.THERE, runner_id="alder")
        self.assertEqual((update["build"], update["added"]), ("rel-v1.1.0-%s" % sha256(self.files["v1.1.0"])[:8], True))
        self.assertIsNone(library.get_runner(self.cfg, "alder")["update"]["available"])

    def test_an_update_from_another_host_asks_and_remembers(self):
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        self.publish(self.one("v1.1.0"), self.one("v1.0.0"), store="new.example.com")
        asked = self.asked_for(library.add_release, self.THERE, runner_id="alder")
        self.assertEqual((asked["hosts"], asked["tag"]), ([ff.SITE, "new.example.com"], "v1.1.0"))
        self.assertNotIn("new.example.com", self.sites.hosts())
        self.assertEqual(len(library.list_builds(self.cfg, "alder")), 1)
        library.add_release(self.cfg, self.THERE, runner_id="alder", tag=asked["tag"], hosts=asked["hosts"])
        self.assertEqual(library.get_runner(self.cfg, "alder")["source"]["hosts"], [ff.SITE, "new.example.com"])
        # What was agreed to for an update is no agreement for what is added by hand.
        self.assertEqual(self.asked_for(library.add_release, self.THERE, tag="v1.0.0")["hosts"],
                         [ff.SITE, "new.example.com"])

    def test_an_update_that_needs_a_further_runtime_asks_with_the_hosts_agreed_to(self):
        fx.serve_runtime(self, self.root, pe_builder.d3d12_core_pe(621))
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        data = release_zip(runner=False, extra=[("alder-win64/alder.exe", pe_builder.runner_pe(
            "LARP", ALDER_ID, sdk_version=621))])
        self.publish(ff.release("v1.1.0", {"alder-win64.zip": data}), self.one("v1.0.0"))
        asked = self.asked_for(library.add_release, self.THERE, runner_id="alder")
        self.assertEqual(asked["again"], {"kind": "release", "tag": "v1.1.0", "hosts": [ff.SITE, ff.STORE]})

    def test_a_release_with_the_file_of_a_build_is_known_once_the_update_has_read_it(self):
        # Such a site gives no SHA-256 in its answers: a look cannot know. With a checksum file nothing is downloaded.
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        for tag, checked in (("v1.1.0", True), ("v1.2.0", False)):
            with self.subTest(checked=checked):
                files = {"alder-win64.zip": self.files["v1.0.0"]}
                if checked:
                    files["SHA256SUMS.txt"] = ("%s  alder-win64.zip\n" % sha256(files["alder-win64.zip"])).encode()
                self.publish(ff.release(tag, files), self.one("v1.0.0"))
                self.assertEqual(library.check_updates(self.cfg)[0]["available"], tag)
                self.assertEqual(self.sites.paths(), ["%s/api/v1/repos/%s/releases/latest" % (ff.SITE, REPO)])
                self.sites.asked.clear()
                update = library.add_release(self.cfg, self.THERE, runner_id="alder")
                said = "%s has the same file as v1.0.0" % tag
                self.assertEqual((update["added"], update["message"]),
                                 (False, said + ", which is in your library: nothing was added."))
                self.assertNotIn("unchecked", update)
                self.assertEqual(any("releases/download/%s/alder-win64.zip" % tag in path
                                     for path in self.sites.paths()), not checked)
                self.assertEqual([(item["available"], item["text"]) for item in library.check_updates(self.cfg)],
                                 [(None, said)])
        self.assertEqual(len(library.list_builds(self.cfg, "alder")), 1)

    def test_a_look_names_the_site(self):
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        at = "https://%s/api/v1/repos/%s" % (ff.SITE, REPO)
        self.sites.add(at + "/releases/latest", 404, ff.JSON, ff.MISSING)
        self.assertIn("alder could not be checked: forge.example.org names no newest release,",
                      library.look_for_updates(self.cfg)["message"])
        self.sites.add(at, 404, ff.JSON, ff.MISSING)
        with self.assertRaises(library.LibraryError) as caught:
            library.look_for_updates(self.cfg)
        self.assertIn("was not found on forge.example.org, or it is private", str(caught.exception))
        self.assertTrue(library.get_runner(self.cfg, "alder")["unavailable_since"])

    def test_a_file_that_is_gone_does_not_say_that_the_repository_is(self):
        self.publish(self.one("v1.0.0"))
        self.add(self.THERE)
        self.publish(self.one("v1.1.0"), self.one("v1.0.0"))
        self.sites.add("https://%s/releases/download/v1.1.0/alder-win64.zip" % self.THERE, 404, {}, b"")
        with self.assertRaises(github.ApiError):
            library.add_release(self.cfg, self.THERE, runner_id="alder")
        self.assertIsNone(library.get_runner(self.cfg, "alder")["unavailable_since"])


# ---------------------------------------------------------------- "Check for updates" on the Runners tab

class LookForUpdates(Base):
    """Every runner is asked now, one line says what was found, and of a runner that could not be asked nothing says
    that it has no update."""

    NO_NETWORK = github.Unreachable("GitHub cannot be reached: could not reach github.com: timed out")

    def setUp(self):
        super().setUp()
        self.asked = []
        self.latest = {}                # what GitHub answers for example/<runner>: a tag, None or an error
        patcher = mock.patch.object(library.github, "latest_tag", self.latest_tag)
        patcher.start()
        self.addCleanup(patcher.stop)

    def latest_tag(self, repo):
        name = repo.split("/")[1]
        self.asked.append(name)
        answer = self.latest[name]() if callable(self.latest.get(name)) else self.latest.get(name)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def runners(self, **latest):
        """A runner from a repository of its own for each name, and GitHub's answer for it."""
        self.latest.update(latest)
        for name in latest:
            added, _exe = self.add(name, exe_name=name + ".exe",
                                   build_id=("%s-BUILD-ID:one;" % name.upper()).encode())
            self.assertEqual(added["runner"], name)
            self.change(name, source={"kind": "github-release", "repo": "example/" + name})

    def change(self, name, **fields):
        library._save_runner(self.cfg, dict(library.get_runner(self.cfg, name), **fields))

    def build(self, name, key, **source):
        """One more build of the runner, as far as a look for updates reads it."""
        library.write_json(os.path.join(library.build_dir(self.cfg, name, key), "build.json"), {
            "key": key, "source": source})

    def look(self, **options):
        return library.look_for_updates(self.cfg, **options)

    def said(self):
        """The line of a look made now, with "failed: " before it when the look learned nothing."""
        try:
            return self.look()["message"]
        except library.LibraryError as error:
            return "failed: " + str(error)

    def known(self, name):
        """What the runner's record says for its card: (the update, the reason why it is not known)."""
        update = library.get_runner(self.cfg, name)["update"]
        return update["available"], next((item["error"] for item in update["results"] if item.get("error")), None)

    def test_every_runner_is_asked_whenever_the_last_look_was(self):
        self.runners(alder="v2.0.0", birch=None, spruce="v3.1.0")
        self.look()
        self.asked.clear()
        self.assertEqual(library.check_updates(self.cfg, max_age_s=3600)[0]["available"], "v2.0.0")
        self.assertEqual(self.asked, [], "what rbench does when it starts")
        lines = []
        found = self.look(progress=lambda **fields: lines.append(fields["line"]))
        self.assertEqual(self.asked, ["alder", "birch", "spruce"])
        self.assertEqual(lines, ["looking for updates of %s (%d of 3)" % (name, number)
                                 for number, name in enumerate(self.asked, 1)])
        self.assertEqual(found, {"asked": 3, "of": 3, "updates": 2,
                                 "message": "2 updates found: alder (v2.0.0), spruce (v3.1.0)."})
        self.assertEqual({entry["id"]: entry["update"]["available"] for entry in library.list_runners(self.cfg)},
                         {"alder": "v2.0.0", "birch": None, "spruce": "v3.1.0"}, "the badges of the cards")

    def test_the_line_never_says_no_update_of_a_runner_that_could_not_be_asked(self):
        self.runners(alder=None, birch=None, spruce=None)
        why = "GitHub cannot be reached: could not reach github.com: timed out."
        for latest, message in (
                ({}, "No updates found."),
                ({"alder": "v2.0.0"}, "1 update found: alder (v2.0.0)."),
                ({"alder": "v2.0.0", "spruce": self.NO_NETWORK},
                 "1 update found: alder (v2.0.0). spruce could not be checked: " + why),
                ({"spruce": self.NO_NETWORK}, "No updates found for alder, birch. spruce could not be checked: " + why),
                ({"alder": self.NO_NETWORK, "birch": self.NO_NETWORK, "spruce": self.NO_NETWORK},
                 "failed: alder, birch, spruce could not be checked: " + why)):
            with self.subTest(message=message):
                self.latest.update(dict({"alder": None, "birch": None, "spruce": None}, **latest))
                self.assertEqual(self.said(), message)
        self.latest.update(alder=library.github.NotFound("example/alder was not found on GitHub, or it is private"),
                           birch=ValueError("an answer nobody expected."), spruce=None)
        message = self.said()
        self.assertTrue(message.startswith("No updates found for spruce. alder could not be checked: example/alder was "
                                           "not found on GitHub, or it is private; its builds stay usable"), message)
        self.assertTrue(message.endswith(". birch could not be checked: an answer nobody expected."), message)

    def test_a_picked_program_that_changed_or_is_gone(self):
        self.assertEqual(self.said(), "There is no runner in your library yet.")
        added, exe = self.add("alder")
        self.assertEqual(self.said(), "No updates found.")
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:a later one;"))
        self.assertEqual(self.said(), "1 update found: alder (its program has changed).")
        with mock.patch.object(library.fetch, "sha256_file", side_effect=PermissionError(13, "Permission denied")):
            self.assertEqual(self.said(), "failed: alder could not be checked: its program cannot be read "
                                          "(Permission denied).")
        os.remove(exe)
        gone = "the program it was picked from is no longer there"
        self.assertEqual(self.said(), "failed: alder could not be checked: %s." % gone)
        self.assertEqual(library.get_runner(self.cfg, "alder")["update"]["results"][0]["error"], gone)
        # A runner from GitHub that also has a picked build was asked for where it comes from.
        source = library.get_runner(self.cfg, "alder")["source"]
        self.change("alder", source=dict(source, kind="github-release", repo="example/alder"))
        self.assertEqual(self.said(), "No updates found.")
        library.remove_build(self.cfg, "alder", added["build"])
        self.change("alder", source={"kind": "github-source", "repo": "example/alder"})
        self.assertEqual(self.said(), "failed: alder could not be checked: rbench has no build of it to compare with.")

    def test_a_source_build_whose_newest_release_could_not_be_asked_for(self):
        self.runners(alder=self.NO_NETWORK)
        build = {"key": "src-1", "source": {"kind": "source", "ref": "v1.0.0", "commit": TAG_COMMIT}}
        refs = {"tags": {"v1.0.0": TAG_COMMIT}, "branches": {}, "head": MAIN_COMMIT}
        self.change("alder", source={"kind": "github-source", "repo": "example/alder"})
        with mock.patch.object(library, "list_builds", return_value=[build]), \
                mock.patch.object(library.github, "ls_remote", return_value=refs):
            self.assertIn("failed: alder could not be checked: GitHub cannot be reached", self.said())
            self.latest["alder"] = library.github.NotFound("no release page", 404)      # tags, and no release
            self.assertEqual(self.said(), "No updates found.")
            self.latest["alder"] = "v2.0.0"
            self.assertEqual(self.said(), "1 update found: alder (v2.0.0).")

    def test_a_source_build_whose_branch_or_tag_is_gone(self):
        # Live: rbench had nothing to compare the build with, and said "No updates found".
        self.runners(alder=None)
        self.change("alder", source={"kind": "github-source", "repo": "example/alder"})
        refs = {"tags": {"v2.0.0": MAIN_COMMIT}, "branches": {"trunk": MAIN_COMMIT}, "head": MAIN_COMMIT}
        gone = "failed: alder could not be checked: its %s is no longer on GitHub."
        no_page = library.github.NotFound("no release page", 404)
        for kind, ref, latest, message in (
                ("branch", "main", "v2.0.0", gone % "branch main"),
                ("tag", "v1.0.0", "v2.0.0", "1 update found: alder (v2.0.0)."),
                ("tag", "v1.0.0", None, gone % "tag v1.0.0"),
                ("tag", "v1.0.0", no_page, gone % "tag v1.0.0"),
                ("tag", "v1.0.0", self.NO_NETWORK, "failed: alder could not be checked: %s." % self.NO_NETWORK),
                ("commit", TAG_COMMIT, "v2.0.0", "No updates found."),          # a commit does not change
                ("branch", "HEAD", None, "1 update found: alder (HEAD@%s)." % MAIN_COMMIT[:7]),
                ("branch", "trunk", None, "1 update found: alder (trunk@%s)." % MAIN_COMMIT[:7])):
            with self.subTest(kind=kind, ref=ref, latest=latest):
                self.latest["alder"] = latest
                build = {"key": "src-1", "source": {"kind": "source", "ref": ref, "ref_kind": kind,
                                                    "commit": TAG_COMMIT}}
                with mock.patch.object(library, "list_builds", return_value=[build]), \
                        mock.patch.object(library.github, "ls_remote", return_value=refs):
                    self.assertEqual(self.said(), message)
                self.assertEqual("could not be checked" in message, self.known("alder")[1] is not None, "the badge")

    def test_nothing_is_offered_that_is_there_or_older(self):
        self.runners(alder=None)
        self.change("alder", source={"kind": "github-source", "repo": "example/alder"})
        refs = {"tags": {"v1.0.0": TAG_COMMIT, "v1.1.0": MAIN_COMMIT, "v2.0.0-beta": BETA_COMMIT},
                "branches": {"main": MAIN_COMMIT}, "head": MAIN_COMMIT}

        def built(ref, commit, kind="tag"):
            return {"key": "src-" + ref, "source": {"kind": "source", "ref": ref, "ref_kind": kind, "commit": commit}}

        def released(tag, commit=None, prerelease=False):
            return {"key": "rel-" + tag, "source": {"kind": "release", "tag": tag, "commit": commit,
                                                    "prerelease": prerelease}}

        def early(tag):
            return released(tag, prerelease=True)
        old, new, beta = built("v1.0.0", TAG_COMMIT), built("v1.1.0", MAIN_COMMIT), built("v2.0.0-beta", BETA_COMMIT)
        for name, latest, builds, offered in (             # builds: the one that was added last stands first
                ("an older tag, built for a comparison", "v1.1.0", [old, new], None),
                ("the same, and a newer release", "v1.2.0", [old, new], "v1.2.0"),
                ("the newest tag is there as a release", "v1.1.0", [old, released("v1.1.0")], None),
                ("only the old tag", "v1.1.0", [old], "v1.1.0"),
                ("a pre-release, and an older newest release", "v1.0.0", [beta], None),
                ("a pre-release, and its release", "v2.0.0", [beta], "v2.0.0"),
                ("a pre-release from a release page", "v1.0.0", [early("v2.0.0-beta")], None),
                ("one that only GitHub calls a pre-release", "v1.9.0", [early("v1.10.0")], None),
                ("and one that is older", "v1.10.0", [early("v1.9.0")], "v1.10.0"),
                ("one version, written in two ways", "v2.0", [beta], "v2.0"),
                ("a pre-release without a version number", "v1.0.0", [early("nightly-20261201")], "v1.0.0"),
                ("a pre-release beside an older release", "v1.1.0", [early("v2.0.0-beta"), released("v1.0.0")],
                 "v1.1.0"),
                ("the same, built here", "v1.1.0", [beta, old], "v1.1.0"),
                ("other version numbers than before", "v1.0.0", [released("2026.11.30")], "v1.0.0"),
                ("the newest tag names a commit that was built under another name", "v1.1.0", [
                    old, built("main", MAIN_COMMIT, "branch")], None),
                ("the newest release was built here from its tag", "v1.1.0", [new, released("v1.0.0")], None),
                ("a tag that ends like a commit", "alder@1234567", [built("alder@1234566", TAG_COMMIT)],
                 "alder@1234567"),
                ("a tag without a version number", "nightly", [old], "nightly"),
                ("a branch that moved", None, [built("main", TAG_COMMIT, "branch")], "main@" + MAIN_COMMIT[:7]),
                ("a branch whose head was built", None, [built("main", TAG_COMMIT, "branch"),
                                                         built("main", MAIN_COMMIT, "branch")], None),
                ("its head is there as a release only", "v1.1.0", [
                    built("main", TAG_COMMIT, "branch"), released("v1.1.0", MAIN_COMMIT)], "main@" + MAIN_COMMIT[:7])):
            with self.subTest(name):
                self.latest["alder"] = latest
                with mock.patch.object(library, "list_builds", return_value=builds), \
                        mock.patch.object(library.github, "ls_remote", return_value=refs):
                    self.said()
                self.assertEqual(self.known("alder"), (offered, None))
                for item in library.get_runner(self.cfg, "alder")["update"]["results"]:
                    if item["kind"] == "rebuild":           # what Rebuild asks for
                        self.assertEqual(item.get("ref"), "main" if "main@" in (offered or "") else offered)
                        self.assertEqual(item.get("commit"), refs["tags"].get(offered))

    def test_a_runner_whose_author_publishes_only_pre_releases_is_not_up_to_date(self):
        # GitHub sends such a repository's releases/latest to its list: whether there is a newer one is not known.
        self.runners(alder=None)
        why = ("GitHub names no newest release, which happens when an author publishes only pre-releases. To see "
               "those, use Add runner, Download release, and switch on Include pre-releases")
        self.build("alder", "rel-a", kind="release", tag="v0.1.0-beta", prerelease=True)
        self.assertEqual(self.said(), "alder could not be checked: %s." % why, "GitHub answered: nothing failed")
        self.runners(birch="v2.0.0")
        self.build("birch", "rel-b", kind="release", tag="v2.0.0", prerelease=False)
        self.assertEqual(self.said(), "No updates found for birch. alder could not be checked: %s." % why)
        self.assertEqual(self.known("alder"), (None, why))
        self.latest["alder"] = "v0.1.0"
        self.assertEqual(self.said(), "1 update found: alder (v0.1.0).")

    def test_a_build_that_came_in_while_github_was_asked_is_not_offered(self):
        self.runners(alder="v2.0.0", birch="v2.0.0")

        def added():
            self.build("alder", "rel-v2.0.0", kind="release", tag="v2.0.0")
            return "v2.0.0"
        self.latest["alder"] = added
        self.assertEqual(self.said(), "1 update found: birch (v2.0.0).")
        self.assertEqual(self.known("alder"), (None, None))
        self.runners(spruce=None)
        self.change("spruce", source={"kind": "github-source", "repo": "example/spruce"})
        self.build("spruce", "src-1", kind="source", ref="main", ref_kind="branch", commit=TAG_COMMIT)

        def rebuilt(repo):
            self.build("spruce", "src-2", kind="source", ref="main", ref_kind="branch", commit=MAIN_COMMIT)
            return {"tags": {}, "branches": {"main": MAIN_COMMIT}, "head": MAIN_COMMIT}
        with mock.patch.object(library.github, "ls_remote", rebuilt):
            library.check_updates(self.cfg, "spruce")
        self.assertEqual(self.known("spruce"), (None, None))

    def test_a_rebuild_ends_the_offer_of_its_ref(self):
        self.runners(alder=None)
        self.change("alder", source={"kind": "github-source", "repo": "example/alder"})
        self.build("alder", "src-1", kind="source", ref="main", ref_kind="branch", commit=TAG_COMMIT)
        branch = {"kind": "rebuild", "available": "main@0123abc", "ref": "main"}
        tag = {"kind": "rebuild", "available": "v2.0.0", "ref": "v2.0.0", "commit": TAG_COMMIT}
        old = {"kind": "rebuild", "available": "main@0123abc"}                      # a look of 0.5.0 kept no ref
        head = {"kind": "rebuild", "available": "HEAD@0123abc", "ref": "HEAD"}
        bare = {"kind": "rebuild", "available": "v2.0.0"}
        release = {"kind": "release", "available": "v2.0.0"}
        now = time.time()

        def built(*_args, **_more):
            if looked == "meanwhile":
                self.change("alder", update=dict(library.get_runner(self.cfg, "alder")["update"],
                                                 checked_epoch=later()))
            return {"runner": "alder", "added": True}
        for name, plan, looked, results, left in (
                ("the branch moved on after the look", {"ref": "main"}, 0, [branch], None),
                ("the same, of an older look", {"ref": "main"}, 0, [old], None),
                ("the default branch goes by its name then", {"ref": "main"}, 0, [head], None),
                ("another branch", {"ref": "dev"}, 0, [branch], "main@0123abc"),
                ("a look made during the build found more", {"ref": "main"}, "meanwhile", [branch], "main@0123abc"),
                ("a look made while the PC's clock was ahead", {"ref": "main"}, now + 7200, [branch], None),
                ("a look found more after the plan was made", {"ref": "main", "made_epoch": now - 60}, now - 30,
                 [branch], "main@0123abc"),
                ("a tag on a commit that was built here", {"ref": "dev"}, 0, [tag], None),
                ("a tag whose commit an older look did not keep", {"ref": "v2.0.0"}, 0, [bare], None),
                ("which Update offers too", {"ref": "v2.0.0"}, 0, [release], "v2.0.0"),
                ("a release that is offered too", {"ref": "main"}, 0, [branch, release], "v2.0.0")):
            with self.subTest(name), \
                    mock.patch.object(source_build, "build", built):
                self.change("alder", unavailable_since="x", update={
                    "checked_epoch": 0 if looked == "meanwhile" else looked, "available": results[0]["available"],
                    "kind": results[0]["kind"], "results": results})
                self.assertTrue(library.add_source(self.cfg, plan)["added"])
                self.assertEqual(self.known("alder")[0], left)
        self.assertIsNone(library.get_runner(self.cfg, "alder")["unavailable_since"], "it was built from there")
        # A record that an earlier 0.5.0 wrote says "up to date" beside an offer that is still open.
        self.change("alder", update={"checked_epoch": 0, "available": None, "kind": "release", "results": [branch]})
        self.build("alder", "rel-1", kind="release", tag="v1.0.0")
        library.remove_build(self.cfg, "alder", "rel-1")
        self.assertEqual(self.known("alder")[0], "main@0123abc")

    def test_a_build_that_is_removed_can_end_an_offer_too(self):
        # The pre-release is left alone, and Update would add nothing under the badge.
        self.runners(alder="v1.1.0")
        for tag, early in (("v1.0.0", False), ("v2.0.0-beta", True)):
            self.build("alder", "rel-" + tag, kind="release", tag=tag, prerelease=early)
        self.look()
        self.assertEqual(self.known("alder"), ("v1.1.0", None))
        library.remove_build(self.cfg, "alder", "rel-v1.0.0")
        self.assertEqual(self.known("alder"), (None, None))
        # Nor is there anything to rebuild once the last build of the branch is gone, or, for a tag, the last build made
        # here.
        for offered, ref, keys in (("main@0123abc", "main", ("src-1", "src-2")),
                                   ("v3.0.0", "v3.0.0", ("src-1", "src-2", "src-3"))):
            for key, name, commit in (("src-1", "main", TAG_COMMIT), ("src-2", "main", MAIN_COMMIT),
                                      ("src-3", "v1.0.0", BETA_COMMIT)):
                self.build("alder", key, kind="source", ref=name, commit=commit)
            self.change("alder", update={"checked_epoch": 0, "available": offered, "kind": "rebuild", "results": [
                {"kind": "rebuild", "available": offered, "ref": ref}]})
            for key in keys:
                self.assertEqual(self.known("alder"), (offered, None))
                library.remove_build(self.cfg, "alder", key)
            self.assertEqual(self.known("alder"), (None, None), offered)

    def test_trouble_with_the_badge_does_not_fail_what_was_added(self):
        added, exe = self.add("alder")
        self.change("alder", update={"checked_epoch": 0, "available": "exe 01234567", "kind": "picked-changed",
                                     "results": [{"kind": "picked-changed", "available": "exe 01234567"}]})
        pe_builder.write_file(exe, pe_builder.runner_pe("LARP", b"LIMITALDER-BUILD-ID:a later one;"))
        with mock.patch.object(library, "_still_open", side_effect=ValueError("odd")):
            self.assertTrue(library.add_picked(self.cfg, exe)["added"])

    def test_a_runner_with_trouble_of_its_own_neither_says_up_to_date_nor_ends_the_look(self):
        # Live: the connection broke off in the middle of an answer. The card kept what the look before had found, and
        # rbench's own look when it starts ended there: the runners after it were not asked.
        self.runners(alder="v2.0.0", birch="v2.0.0", spruce="v2.0.0")
        self.look()
        self.latest["birch"] = fetch.NetworkError("the connection broke off")
        self.assertEqual(self.said(), "2 updates found: alder (v2.0.0), spruce (v2.0.0). birch could not be checked: "
                                      "the connection broke off.")
        self.assertEqual(self.known("birch"), (None, "the connection broke off"))
        self.asked.clear()
        found = library.check_updates(self.cfg)
        self.assertEqual(self.asked, ["alder", "birch", "spruce"])
        self.assertEqual([item["available"] for item in found], ["v2.0.0", None, "v2.0.0"])
        # A record that cannot be written is the trouble of its runner too.
        self.latest["birch"] = "v2.0.0"
        save = library._save_runner

        def saving(cfg, record):
            if record["id"] == "birch":
                raise PermissionError(13, "Permission denied")
            return save(cfg, record)
        with mock.patch.object(library, "_save_runner", saving):
            self.assertEqual(self.said(), "2 updates found: alder (v2.0.0), spruce (v2.0.0). birch could not be "
                                          "checked: [Errno 13] Permission denied.")

    def test_it_ends_when_a_benchmark_starts_and_when_it_is_cancelled(self):
        self.runners(alder="v2.0.0", birch="v2.0.0", spruce="v2.0.0")
        live = mock.patch.object(library, "run_live", side_effect=lambda cfg: bool(self.asked))
        with live:
            found = self.look()
        self.assertEqual((self.asked, found["asked"], found["of"]), (["alder"], 1, 3))
        self.assertEqual(found["message"], "Stopped, because a benchmark or Play started: 1 of 3 runners were checked. "
                                           "1 update found: alder (v2.0.0).")
        self.assertIsNone(library.get_runner(self.cfg, "birch")["update"])
        with mock.patch.object(library, "run_live", return_value=True):
            self.assertEqual(self.said(), "failed: Stopped, because a benchmark or Play started: 0 of 3 runners were "
                                          "checked.")
        self.asked.clear()
        cancel = threading.Event()
        self.latest["alder"] = lambda: cancel.set() or "v2.0.0"
        with self.assertRaises(fetch.Cancelled):
            self.look(cancel=cancel)
        self.assertEqual(self.asked, ["alder"])

    def test_what_changed_while_github_was_asked_stays(self):
        self.runners(alder=None, birch=None)

        def renamed():
            library.rename_runner(self.cfg, "alder", display_name="My alder")
            return "v2.0.0"

        def removed():
            library.remove_runner(self.cfg, "birch")
            return "v2.0.0"
        self.latest.update(alder=renamed, birch=removed)
        found = self.look()
        self.assertEqual(library.get_runner(self.cfg, "alder")["display_name"], "My alder")
        self.assertEqual(library.get_runner(self.cfg, "alder")["update"]["available"], "v2.0.0")
        self.assertEqual(library.runner_ids(self.cfg), ["alder"], "a runner that was removed does not come back")
        self.assertEqual(found["message"], "1 update found: alder (v2.0.0).")
        self.latest.update(alder=lambda: library.remove_runner(self.cfg, "alder") or "v2.0.0")
        self.assertEqual(library.check_updates(self.cfg), [], "rbench's own look when it starts")

    def test_a_change_made_while_the_answer_is_written_waits_for_it(self):
        self.runners(alder="v2.0.0")
        save, renaming = library._save_runner, []

        def saving(cfg, record):
            if not renaming:                # the answer is about to be written, and another thread renames the runner
                renaming.append(threading.Thread(target=library.rename_runner, args=(self.cfg, "alder", "My alder")))
                renaming[0].start()
                renaming[0].join(0.5)
            return save(cfg, record)
        with mock.patch.object(library, "_save_runner", saving):
            self.look()
            renaming[0].join(10)
        self.assertEqual(library.get_runner(self.cfg, "alder")["display_name"], "My alder")
        self.assertEqual(self.known("alder"), ("v2.0.0", None))


# ---------------------------------------------------------------- moving the data folders

class MoveData(Base):
    def setUp(self):
        super().setUp()
        self.added, _ = self.add()
        runs = os.path.join(self.cfg["work_dir"], "runs")
        pe_builder.write_file(os.path.join(runs, "20260301T100000Z-a", "run.json"), b"{}")
        self.cfg["runs_dir"] = runs

    def settings(self):
        path = os.path.join(self.cfg["work_dir"], "settings.json")
        if not os.path.isfile(path):
            return {}
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def test_move_library_copies_verifies_then_switches(self):
        old = self.lib
        files = tree(old)
        dest = os.path.join(self.root, "newlib")
        result = library.move_data(self.cfg, "library", dest)
        self.assertEqual(result["files"], len(files))
        self.assertTrue(result["recycled"])
        self.assertEqual(tree(dest), files)
        self.assertEqual(self.settings()["library_dir"], dest)
        self.assertEqual(self.cfg["library_dir"], dest)
        self.assertEqual(self.trash.items, [old])
        self.assertEqual(library.library_dir(self.cfg), dest)
        self.assertEqual(library.get_runner(self.cfg, self.added["runner"])["id"], self.added["runner"])

    def test_copied_folders_keep_their_empty_folders(self):
        source, dest = os.path.join(self.root, "from"), os.path.join(self.root, "to")
        pe_builder.write_file(os.path.join(source, "a", "file"), b"12345")
        os.makedirs(os.path.join(source, "b", "empty"))
        seen = []
        copied = library.copy_folders([(source, dest)], progress=lambda **fields: seen.append(fields))
        self.assertEqual(copied, (1, 5))
        self.assertEqual(tree(dest), tree(source))
        self.assertTrue(os.path.isdir(os.path.join(dest, "b", "empty")))
        self.assertEqual(seen[-1], {"bytes": 5, "total": 5})
        self.assertEqual(library.copy_folders([(os.path.join(self.root, "none"), dest + "2")]), (0, 0))

    def test_a_copy_leaves_nothing_out_without_a_word(self):
        source, dest = os.path.join(self.root, "from"), os.path.join(self.root, "to")
        inner = os.path.dirname(pe_builder.write_file(os.path.join(source, "a", "file"), b"12345"))
        for target, name, real, path in ((os, "scandir", os.scandir, inner), (os, "scandir", os.scandir, source),
                                         (library, "open", open, os.path.join(inner, "file")),
                                         (os.path, "getsize", os.path.getsize, os.path.join(inner, "file"))):
            def denied(asked=".", *args, real=real, path=path):
                if asked == path:
                    raise PermissionError(13, "Access is denied", asked)
                return real(asked, *args)

            with self.subTest(name=name, path=path), mock.patch.object(target, name, denied, create=True):
                with self.assertRaises(library.LibraryError) as caught:
                    library.copy_folders([(source, dest)])
                self.assertEqual(str(caught.exception), "%s cannot be read (Access is denied). Nothing was changed: "
                                 "rbench still uses the old folder" % path)
        link = os.path.join(source, "b")
        try:
            os.symlink(self.root, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this account may not make links")
        with self.assertRaises(library.LibraryError) as caught:
            library.copy_folders([(source, dest)])
        self.assertIn("%s is a link to another folder" % link, str(caught.exception))

    @unittest.skipUnless(os.name == "nt", "a junction is Windows'")
    def test_a_junction_is_a_link_and_is_not_copied(self):
        """A launcher makes one to a folder of the game: a copy of what it leads to would be the whole game."""
        import _winapi
        source, dest = os.path.join(self.root, "from"), os.path.join(self.root, "to")
        pe_builder.write_file(os.path.join(self.root, "game", "file"), b"12345")
        os.makedirs(os.path.join(source, "a"))
        link = os.path.join(source, "a", "game")
        _winapi.CreateJunction(os.path.join(self.root, "game"), link)
        self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        with self.assertRaises(library.LibraryError) as caught:
            library.copy_folders([(source, dest)])
        self.assertIn("%s is a link to another folder" % link, str(caught.exception))
        self.assertEqual(tree(dest), [])

    def test_move_runs(self):
        dest = os.path.join(self.root, "newruns")
        library.move_data(self.cfg, "runs", dest)
        self.assertEqual(tree(dest), ["20260301T100000Z-a/run.json"])
        self.assertEqual(self.settings()["runs_dir"], dest)

    def test_a_failed_copy_changes_nothing(self):
        dest = os.path.join(self.root, "newlib")
        real = fetch.sha256_file
        calls = {"count": 0}

        def broken(path):
            calls["count"] += 1
            return "0" * 64 if calls["count"] == 3 else real(path)

        with mock.patch.object(fetch, "sha256_file", broken):
            with self.assertRaises(library.LibraryError):
                library.move_data(self.cfg, "library", dest)
        self.assertFalse(os.path.exists(dest))
        self.assertEqual(self.settings(), {})
        self.assertNotIn("library_dir", self.cfg)
        self.assertEqual(self.trash.items, [])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "library.json")))

    def test_a_move_that_cannot_read_everything_changes_nothing(self):
        dest, run = os.path.join(self.root, "newruns"), os.path.join(self.cfg["runs_dir"], "20260301T100000Z-a")
        real = os.scandir

        def denied(path="."):
            if path == run:
                raise PermissionError(13, "Access is denied", path)
            return real(path)

        with mock.patch.object(os, "scandir", denied):
            with self.assertRaises(library.LibraryError) as caught:
                library.move_data(self.cfg, "runs", dest)
        self.assertIn("%s cannot be read" % run, str(caught.exception))
        self.assertFalse(os.path.exists(dest))
        self.assertEqual(self.settings(), {})
        self.assertEqual(self.trash.items, [])

    def test_a_move_that_fails_leaves_no_read_only_file_behind(self):
        # git makes its files read-only, and Windows does not delete such a file as it is.
        kept = pe_builder.write_file(os.path.join(self.lib, "runners", "alder", "source", ".git", "objects", "1"), b"x")
        os.chmod(kept, stat.S_IREAD)
        self.addCleanup(os.chmod, kept, stat.S_IWRITE)
        picked, new = os.path.join(self.root, "picked"), os.path.join(self.root, "newlib")
        os.makedirs(picked)
        for dest in (picked, new):
            with mock.patch.object(library, "_save_setting", side_effect=OSError("no space")):
                with self.assertRaisesRegex(OSError, "no space"):
                    library.move_data(self.cfg, "library", dest)
        self.assertEqual(os.listdir(picked), [])
        self.assertFalse(os.path.exists(new))

    def test_a_cancelled_move_changes_nothing(self):
        dest = os.path.join(self.root, "empty-dest")
        os.makedirs(dest)
        cancel = threading.Event()

        def progress(**fields):
            cancel.set()

        with self.assertRaises(fetch.Cancelled):
            library.move_data(self.cfg, "library", dest, progress=progress, cancel=cancel)
        self.assertEqual(os.listdir(dest), [])
        self.assertEqual(self.settings(), {})
        self.assertEqual(self.trash.items, [])

    def test_refusals(self):
        full = os.path.join(self.root, "full")
        pe_builder.write_file(os.path.join(full, "x"), b"x")
        cases = [(full, "not empty"), (os.path.join(self.lib, "inner"), "inside"),
                 (os.path.join(self.root, "with space"), "space"), (self.lib, "already")]
        for dest, words in cases:
            with self.assertRaises(library.Refused) as caught:
                library.move_data(self.cfg, "library", dest)
            self.assertIn(words, str(caught.exception))
        with self.assertRaises(library.LibraryError):
            library.move_data(self.cfg, "everything", os.path.join(self.root, "x"))
        with mock.patch.object(library, "run_live", return_value=True):
            with self.assertRaises(library.Busy):
                library.move_data(self.cfg, "library", os.path.join(self.root, "newlib"))
        with library.activity("downloading example-owner/alder"):
            with self.assertRaises(library.Busy):
                library.move_data(self.cfg, "library", os.path.join(self.root, "newlib"))
        self.assertEqual(self.settings(), {})

    def test_too_long_for_host_paths_is_refused(self):
        dest = os.path.join(self.root, "d" * 100)
        with self.assertRaises(library.Refused) as caught:
            library.move_data(self.cfg, "library", dest)
        self.assertIn("characters", str(caught.exception))

    def environ(self):
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("RBENCH_")}
        env["RBENCH_DATA_ROOT"] = self.cfg["work_dir"]
        return env

    def test_a_configuration_from_settings_is_saved_through_config(self):
        from rbench import config
        env = self.environ()
        cfg = config.load_config(environ=env)
        self.assertEqual(cfg["_settings_path"], os.path.join(self.cfg["work_dir"], "settings.json"))
        self.assertEqual(library.library_dir(cfg), self.lib)
        dest = os.path.join(self.root, "newlib")
        with mock.patch.object(config, "save_cfg_settings", wraps=config.save_cfg_settings) as save:
            library.move_data(cfg, "library", dest)
        save.assert_called_once_with(cfg, {"library_dir": dest})
        self.assertEqual(self.settings()["schema"], config.SETTINGS_SCHEMA)
        self.assertEqual(self.settings()["library_dir"], dest)
        self.assertEqual(cfg["library_dir"], dest)
        self.assertEqual(config.load_config(environ=env)["library_dir"], dest)
        self.assertEqual(library.get_runner(cfg, self.added["runner"])["id"], self.added["runner"])

    # ---- the new folder is private (the library holds programs and DLLs the user's runners load)

    def loose_parent(self, name="d", self_too=False):
        """A folder that, like a drive root, lets Authenticated Users modify what is made inside (an inherit-only
        entry); with self_too it lets them modify (delete, rename) the folder itself as well."""
        folder = os.path.join(self.root, name)
        os.makedirs(folder)
        sid = winutil.current_user_sid()
        winutil.set_folder_dacl(folder, "D:(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;%s)(A;OICI%s;0x1301bf;;;AU)"
                                % (sid, "" if self_too else "IO"))
        return folder

    def assert_private(self, path):
        self.assertEqual(winutil.folder_access(path, winutil.FOLDER_WRITE_RIGHTS), [], path)
        self.assertNotIn(";AU)", winutil.folder_dacl(path), path)

    def test_the_new_folder_and_every_folder_made_on_the_way_are_private(self):
        parent = self.loose_parent()
        plain = os.path.join(parent, "plain")
        os.makedirs(plain)
        self.assertIn("S-1-5-11", winutil.folder_access(plain, winutil.FOLDER_WRITE_RIGHTS),
                      "a folder made as usual inherits the parent's Modify for Authenticated Users")
        dest = os.path.join(parent, "g", "r", "lib")
        library.move_data(self.cfg, "library", dest)
        for folder in (os.path.join(parent, "g"), os.path.join(parent, "g", "r"), dest):
            self.assert_private(folder)
            self.assertTrue(winutil.folder_dacl(folder).startswith("D:P"), folder)
        made = os.path.join(self.root, "made-here")
        winutil.make_private_folder(made)
        self.assertEqual(winutil.folder_dacl(dest), winutil.folder_dacl(made))
        for name in tree(dest):
            self.assert_private(os.path.join(dest, *name.split("/")))
        runner = os.path.join(dest, "runners", self.added["runner"])
        self.assert_private(runner)
        self.assertEqual(winutil.private_path_problems(dest), [])

    def test_an_empty_folder_others_may_write_into_is_made_private(self):
        dest = os.path.join(self.loose_parent(), "p")
        os.makedirs(dest)
        self.assertTrue(winutil.folder_access(dest, winutil.FOLDER_WRITE_RIGHTS))
        library.move_data(self.cfg, "runs", dest)
        self.assert_private(dest)
        self.assert_private(os.path.join(dest, "20260301T100000Z-a", "run.json"))
        self.assertEqual(self.settings()["runs_dir"], dest)

    def test_a_failed_move_gives_an_empty_folder_its_permissions_back_and_removes_what_it_made(self):
        parent = self.loose_parent()
        picked = os.path.join(parent, "p")
        os.makedirs(picked)
        before = winutil.folder_dacl(picked)
        nested = os.path.join(parent, "n", "lib")
        real = fetch.sha256_file
        for dest in (picked, nested):
            calls = {"count": 0}

            def broken(path):
                calls["count"] += 1
                return "0" * 64 if calls["count"] == 2 else real(path)

            with self.subTest(dest=dest), mock.patch.object(fetch, "sha256_file", broken):
                with self.assertRaises(library.LibraryError):
                    library.move_data(self.cfg, "library", dest)
        self.assertEqual(os.listdir(picked), [])
        self.assertEqual(winutil.folder_dacl(picked), before)
        self.assertFalse(os.path.exists(os.path.join(parent, "n")))
        self.assertEqual(self.settings(), {})
        self.assertEqual(self.trash.items, [])

    def test_a_parent_others_may_rename_is_refused_before_anything_is_made(self):
        parent = self.loose_parent("s", self_too=True)
        dest = os.path.join(parent, "r", "lib")
        with self.assertRaises(library.Refused) as caught:
            library.move_data(self.cfg, "library", dest)
        text = str(caught.exception)
        self.assertIn("cannot hold the library safely", text)
        self.assertIn("%s lets " % parent, text)
        self.assertIn("rename", text)
        self.assertFalse(os.path.exists(os.path.join(parent, "r")))
        self.assertEqual(self.settings(), {})
        self.assertEqual(self.trash.items, [])

    def test_an_empty_folder_of_another_account_is_refused(self):
        dest = os.path.join(self.root, "theirs")
        os.makedirs(dest)
        before = winutil.folder_dacl(dest)
        real = winutil.folder_owner

        def owner(path):
            return "S-1-5-19" if os.path.normcase(path) == os.path.normcase(dest) else real(path)

        with mock.patch.object(winutil, "folder_owner", owner):
            with self.assertRaises(library.Refused) as caught:
                library.move_data(self.cfg, "library", dest)
        self.assertIn("%s belongs to " % dest, str(caught.exception))
        self.assertEqual(os.listdir(dest), [])
        self.assertEqual(winutil.folder_dacl(dest), before)
        self.assertEqual(self.settings(), {})

    def test_a_folder_that_appears_meanwhile_is_checked_again_and_left_alone(self):
        parent = self.loose_parent()
        dest = os.path.join(parent, "raced")
        real_make, real_owner = winutil.make_private_folder, winutil.folder_owner

        def someone_else_first(path, user_sid=None):
            if os.path.normcase(path) == os.path.normcase(dest):
                os.mkdir(path)                    # as another account would: the parent's permissions inherited
                return False
            return real_make(path, user_sid)

        def owner(path):
            if os.path.normcase(path) == os.path.normcase(dest) and os.path.isdir(dest):
                return "S-1-5-19"
            return real_owner(path)

        with mock.patch.object(winutil, "make_private_folder", someone_else_first), \
                mock.patch.object(winutil, "folder_owner", owner):
            with self.assertRaises(library.Refused) as caught:
                library.move_data(self.cfg, "library", dest)
        self.assertIn("belongs to", str(caught.exception))
        self.assertTrue(os.path.isdir(dest), "a folder rbench did not make is never removed")
        self.assertIn("S-1-5-11", winutil.folder_access(dest, winutil.FOLDER_WRITE_RIGHTS))
        self.assertEqual(self.settings(), {})

    def test_junctions_on_the_way_are_refused(self):
        import _winapi
        target = os.path.join(self.root, "real-target")
        os.makedirs(target)
        junction = os.path.join(self.root, "junction")
        _winapi.CreateJunction(target, junction)
        self.addCleanup(lambda: os.path.lexists(junction) and os.rmdir(junction))
        for dest in (junction, os.path.join(junction, "library")):
            with self.subTest(dest=dest):
                with self.assertRaises(library.Refused) as caught:
                    library.move_data(self.cfg, "library", dest)
                self.assertIn("junction or a link", str(caught.exception))
        self.assertEqual(os.listdir(target), [])
        self.assertEqual(self.settings(), {})

    def test_a_configuration_file_of_the_old_form_is_refused_before_any_copy(self):
        from rbench import config
        path = os.path.join(self.root, "old-form.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"work_dir": self.cfg["work_dir"]}, handle)
        cfg = config.load_config(path, environ=self.environ())
        self.assertIsNone(cfg["_settings_path"])
        dest = os.path.join(self.root, "newlib")
        with self.assertRaises(library.Refused) as caught:
            library.move_data(cfg, "library", dest)
        self.assertIn("old form", str(caught.exception))
        self.assertFalse(os.path.exists(dest))
        self.assertEqual(self.settings(), {})
        self.assertEqual(self.trash.items, [])
        self.assertTrue(os.path.isfile(os.path.join(self.lib, "library.json")))


# ---------------------------------------------------------------- NVIDIA profile

def open_process(pid):
    """A handle of our own to a process (SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION), as elevate.run_elevated
    returns one: the caller closes it with winutil.close_handle."""
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), "OpenProcess failed")
    return int(handle)


class ChildElevation:
    """Stands in for elevate.run_elevated (WP-D) alone: it starts a Python child that ends with the wanted code and
    returns a handle of its own to it. Everything else is D's real module: elevate.wait_handle reads the child's
    exit code, elevate.ElevationDeclined is the class a declined prompt raises, winutil.close_handle closes the
    handle. No process is ever started with administrator rights here."""

    def __init__(self, code=0, sleep_s=0.0, raises=None):
        self.code = code
        self.sleep_s = sleep_s
        self.raises = raises
        self.calls = []
        self.children = []
        self.handles = []

    def __call__(self, exe, args, owner_hwnd=None):
        self.calls.append((exe, list(args), owner_hwnd))
        if self.raises is not None:
            raise self.raises
        script = "import sys, time; time.sleep(%r); sys.exit(%d)" % (self.sleep_s, self.code)
        child = subprocess.Popen([sys.executable, "-I", "-c", script], creationflags=subprocess.CREATE_NO_WINDOW)
        self.children.append(child)
        self.handles.append(open_process(child.pid))
        return self.handles[-1]

    def end(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait(10)


class NvProfile(Base):
    def setUp(self):
        super().setUp()
        pe_builder.install_d3d12_runtime(self.lib)
        self.added, _ = self.add(extra=[b"nvprofile"])

    def apply(self, fake, **options):
        closed = []
        real_close = winutil.close_handle

        def close(handle):
            closed.append(handle)
            return real_close(handle)

        try:
            with mock.patch.object(elevate, "run_elevated", fake), \
                    mock.patch.object(winutil, "close_handle", close):
                result = library.apply_nvprofile(self.cfg, self.added["runner"], self.added["build"],
                                                 owner_hwnd=1234, **options)
        finally:
            fake.end()
        self.assertEqual(closed, fake.handles, "every handle the start returned is closed once")
        return result

    def test_exit_codes_in_plain_words(self):
        expected = {0: "set", 1: "failed", 2: "needs_admin", 3: "nothing_to_do"}
        for code, state in expected.items():
            with self.subTest(code=code):
                fake = ChildElevation(code)
                result = self.apply(fake)
                self.assertEqual((result["code"], result["state"]), (code, state))
                self.assertEqual(result["text"], library.NVPROFILE_TEXT[code][1])
                exe, args, owner = fake.calls[0]
                self.assertEqual(args, ["nvprofile"])
                self.assertEqual(owner, 1234)
                self.assertEqual(exe, os.path.join(library.hosts_dir(self.cfg, self.added["runner"]),
                                                   "%s-shvi" % self.added["build"], "alder.exe"))
        self.assertIn("administrator", library.NVPROFILE_TEXT[2][1])
        record = library.get_runner(self.cfg, self.added["runner"])["nvprofile"][self.added["build"]]
        self.assertEqual((record["state"], record["code"]), ("nothing_to_do", 3))

    def test_the_program_started_is_the_builds_own(self):
        fake = ChildElevation(0)
        self.apply(fake)
        exe = fake.calls[0][0]
        build = library.get_build(self.cfg, self.added["runner"], self.added["build"])
        self.assertEqual(hosts.sha256_file(exe), build["exe"]["sha256"])

    def test_a_host_with_a_file_added_or_changed_is_copied_again_before_the_start(self):
        self.apply(ChildElevation(0))
        host = os.path.join(library.hosts_dir(self.cfg, self.added["runner"]), "%s-shvi" % self.added["build"])
        planted = os.path.join(host, "xinput1_4.dll")
        pe_builder.write_file(planted, b"MZ planted beside the program")
        pe_builder.write_file(os.path.join(host, "D3D12", "D3D12Core.dll"), b"MZ replaced runtime")
        seen = {}

        class Checking(ChildElevation):
            def __call__(inner, exe, args, owner_hwnd=None):
                seen["planted"] = os.path.exists(planted)
                seen["problem"] = hosts.host_problem(self.cfg, self.added["runner"], self.added["build"], "shvi")
                return super().__call__(exe, args, owner_hwnd)

        result = self.apply(Checking(0))
        self.assertEqual(result["state"], "set")
        self.assertEqual(seen, {"planted": False, "problem": None})

    def test_a_changed_payload_is_never_started_with_administrator_rights(self):
        payload = library.payload_dir(self.cfg, self.added["runner"], self.added["build"])
        pe_builder.write_file(os.path.join(payload, "xinput1_4.dll"), b"MZ planted in the build")
        fake = ChildElevation(0)
        with mock.patch.object(elevate, "run_elevated", fake):
            with self.assertRaises(library.Refused) as caught:
                library.apply_nvprofile(self.cfg, self.added["runner"], self.added["build"])
        self.assertIn("changed since it was added", str(caught.exception))
        self.assertEqual(fake.calls, [])

    def test_after_a_failure_it_does_not_say_that_all_is_well_without_it(self):
        # The offer says that a runner can be slower or crash without it, on the same line of the page.
        self.assertIn("slower or crash", library.NVPROFILE_TEXT[1][1])
        self.assertNotIn("work without it", library.NVPROFILE_TEXT[1][1])

    def test_declined_prompt(self):
        fake = ChildElevation(raises=elevate.ElevationDeclined("the administrator prompt was declined"))
        result = self.apply(fake)
        self.assertEqual((result["code"], result["state"]), (None, "declined"))
        self.assertIn("declined", result["text"])
        self.assertEqual(fake.children, [])
        record = library.get_runner(self.cfg, self.added["runner"])["nvprofile"][self.added["build"]]
        self.assertEqual(record["state"], "declined")

    def test_a_start_that_fails(self):
        fake = ChildElevation(raises=OSError(2, "The system cannot find the file specified"))
        result = self.apply(fake)
        self.assertEqual((result["code"], result["state"]), (None, "failed"))
        self.assertIn("cannot find the file", result["text"])

    def test_unknown_code(self):
        result = self.apply(ChildElevation(7))
        self.assertEqual((result["code"], result["state"]), (7, "unknown"))
        self.assertIn("7", result["text"])

    def test_a_runner_that_does_not_end_in_time(self):
        with mock.patch.object(library, "NVPROFILE_TIMEOUT_S", 0.3):
            result = self.apply(ChildElevation(0, sleep_s=30))
        self.assertEqual((result["code"], result["state"]), (None, "timeout"))
        self.assertIn("not known", result["text"])

    def test_a_build_without_the_command_is_refused(self):
        exe = self.runner_folder("plain")
        added = library.add_picked(self.cfg, exe)
        fake = ChildElevation(0)
        with mock.patch.object(elevate, "run_elevated", fake):
            with self.assertRaises(library.Refused):
                library.apply_nvprofile(self.cfg, added["runner"], added["build"])
        self.assertEqual(fake.calls, [])

    def test_refused_during_a_run(self):
        fake = ChildElevation(0)
        with mock.patch.object(library, "run_live", return_value=True), \
                mock.patch.object(elevate, "run_elevated", fake):
            with self.assertRaises(library.Busy):
                library.apply_nvprofile(self.cfg, self.added["runner"], self.added["build"])
        self.assertEqual(fake.calls, [])

    def test_refused_when_a_run_began_while_it_was_made_ready(self):
        # The copy is made and the program asked first: that takes a while, and Start and Play do not wait for it.
        from rbench import lock
        fake, held, real = ChildElevation(0), lock.RunLock(self.cfg["work_dir"]), hosts.host_problem
        self.addCleanup(held.release)

        def checked(*args):
            if held.info is None:
                held.acquire({"runner": "alder"})
            return real(*args)

        with mock.patch.object(hosts, "host_problem", checked), mock.patch.object(elevate, "run_elevated", fake), \
                mock.patch.object(lock, "owner_alive", return_value=True), self.assertRaises(library.Busy):
            library.apply_nvprofile(self.cfg, self.added["runner"], self.added["build"])
        self.assertEqual(fake.calls, [])


# What a program says that can tell whether its profile is set, and one that has "--check" for something else.
NV_TELLS = (b"nvprofile", b"3 nothing to do on this PC, 4 (`--check`) not set")
NV_OTHER = (b"nvprofile", b"worker requires --check")
# One without the command, whose source file has the command's name.
SOURCE_FILE_ONLY = (b"nv-profile", b"apps\\alder\\src\\nvprofile.rs")


def as_added_before(cfg, added):
    """Make a build's record what it was before rbench looked for the option --check, and took any "nvprofile" in the
    program for the command."""
    path = os.path.join(library.build_dir(cfg, added["runner"], added["build"]), "build.json")
    build = library.read_json(path)
    del build["exe"]["features"]["nvprofile_check"]
    build["exe"]["features"]["nvprofile"] = True
    library.write_json(path, build)


class NvProfileLook(Base):
    """A program that can tell is asked whether its NVIDIA profile is set, without administrator rights."""

    def setUp(self):
        super().setUp()
        self.started = []                  # what was started, in this order: ("look" or "admin", arguments)
        self.looks, self.code = [], 4      # what elevate.spawn got; the exit code of the look
        self.meanwhile = None              # what happens while Windows asks for administrator rights, or the error
        for target, name, value in ((elevate, "spawn", self.spawn), (elevate, "run_elevated", self.elevated),
                                    (elevate, "wait_handle", lambda handle, timeout_s: 0),
                                    (winutil, "kill_on_close_job", lambda: 11),
                                    (winutil, "close_handle", lambda handle: None)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def elevated(self, exe, args, owner_hwnd=None):
        self.started.append(("admin", args))
        if isinstance(self.meanwhile, Exception):
            raise self.meanwhile
        if self.meanwhile:
            self.meanwhile()
        return 7

    def spawn(self, command, env, cwd, **options):
        self.started.append(("look", command[1:]))
        self.looks.append((command[0], env, cwd, options))
        if isinstance(self.code, Exception):
            raise self.code
        return mock.MagicMock(__enter__=lambda process: process, wait=lambda timeout: self.code)

    def have(self, name, extra=NV_TELLS, **options):
        return self.add(name, d3d12=620, extra=list(extra), **options)[0]

    def entry(self, added):
        return (library.get_runner(self.cfg, added["runner"])["nvprofile"].get(added["build"]) or {})

    def apply(self, added):
        self.started.clear()
        return library.apply_nvprofile(self.cfg, added["runner"], added["build"])

    def test_no_administrator_prompt_when_the_runner_says_that_it_is_set(self):
        added = self.have("alder")
        for code, state in ((0, "set"), (3, "nothing_to_do")):
            self.code = code
            result = self.apply(added)
            self.assertEqual((result["code"], result["state"]), (code, state))
            self.assertEqual(self.started, [("look", ["nvprofile", "--check"])])
            entry = self.entry(added)
            self.assertEqual((entry["state"], entry["code"], entry["by"]), (state, code, "runner"))
        self.assertIn("nothing was changed", library.NVPROFILE_LOOK[0][1])

    def test_it_is_applied_when_the_runner_says_that_it_is_not_set_or_gives_no_answer(self):
        added = self.have("alder")
        for code in (4, 1, 2, None, OSError("no start"), subprocess.TimeoutExpired("alder.exe", 15)):
            with self.subTest(code=code):
                self.code = code
                self.assertEqual(self.apply(added)["state"], "set")
                self.assertEqual(self.started, [("look", ["nvprofile", "--check"]), ("admin", ["nvprofile"])])
                self.assertNotIn("by", self.entry(added), "this is what rbench did")

    def test_the_look_gets_standard_rights_and_none_of_the_familys_variables(self):
        added = self.have("alder")
        with mock.patch.dict(os.environ, {"LARP_DATA_DIR": "x", "RBENCH_LEFT": "x", "KEPT_BY_ALL": "x"}):
            self.apply(added)
        exe, env, cwd, options = self.looks[0]
        self.assertEqual(exe, os.path.join(library.hosts_dir(self.cfg, added["runner"]),
                                           "%s-shvi" % added["build"], "alder.exe"))
        self.assertEqual((cwd, options["rights"], options["job"]), (os.path.dirname(exe), "standard", 11))
        self.assertEqual([name for name in ("LARP_DATA_DIR", "KEPT_BY_ALL") if name in env], ["KEPT_BY_ALL"])

    def test_a_program_that_does_not_name_the_option_is_never_started_with_it(self):
        # It could set the profile, or start the game: nobody knows what it does with the option.
        added = self.have("birch", NV_OTHER, exe_name="birch.exe")
        exe = os.path.join(library.payload_dir(self.cfg, added["runner"], added["build"]), "birch.exe")
        self.assertIsNone(library.look_nvprofile(self.cfg, added["runner"], added["build"], exe))
        self.assertEqual(self.started, [])
        self.assertEqual(self.apply(added)["state"], "set")
        self.assertEqual(self.started, [("admin", ["nvprofile"])])

    def test_a_build_added_before_rbench_looked_for_the_option_is_read_again(self):
        for name, extra, asked in (("alder", NV_TELLS, True), ("birch", NV_OTHER, False)):
            added = self.have(name, extra, exe_name=name + ".exe")
            path = os.path.join(library.build_dir(self.cfg, added["runner"], added["build"]), "build.json")
            with open(path, encoding="utf-8") as handle:
                build = json.load(handle)
            del build["exe"]["features"]["nvprofile_check"]
            library.write_json(path, build)
            self.apply(added)
            self.assertEqual(("look", ["nvprofile", "--check"]) in self.started, asked, name)

    def test_such_a_build_is_not_started_when_only_a_source_file_has_the_commands_name(self):
        # Its record says that the program knows the command: rbench then took the file's name for it.
        added = self.have("alder", SOURCE_FILE_ONLY)
        as_added_before(self.cfg, added)
        with self.assertRaisesRegex(library.Refused, "no nvprofile command"):
            self.apply(added)
        self.assertEqual(self.started, [])

    def test_a_program_that_does_not_end_is_waited_for_a_while_and_then_ended(self):
        waited, closed = [], []

        def wait(timeout=None):
            waited.append(timeout)
            raise subprocess.TimeoutExpired("alder.exe", timeout)

        process = mock.MagicMock(wait=wait)
        process.__enter__.return_value = process
        with mock.patch.object(elevate, "spawn", lambda *args, **options: process), \
                mock.patch.object(winutil, "close_handle", closed.append):
            self.assertIsNone(library._run_look("alder.exe", {}))
        self.assertEqual((waited, closed), ([library.NVPROFILE_LOOK_TIMEOUT_S], [11]), "closing the job ends it")
        self.assertLessEqual(library.NVPROFILE_LOOK_TIMEOUT_S, 30)

    def test_what_is_known_stays_when_no_program_was_started(self):
        # A declined prompt, and a start that failed, changed nothing: a profile that was set still is.
        for error, state in ((elevate.ElevationDeclined("no"), "declined"), (OSError(5, "no access"), "failed")):
            with self.subTest(state=state):
                added = self.have(state, NV_OTHER, exe_name=state + ".exe")
                self.meanwhile = error
                self.assertEqual(self.apply(added)["state"], state)
                self.assertEqual(self.entry(added)["state"], state, "nothing else was known")
                self.meanwhile = None
                self.assertEqual(self.apply(added)["state"], "set")
                self.meanwhile = error
                self.assertEqual(self.apply(added)["state"], state)
                self.assertEqual((self.entry(added)["state"], self.entry(added)["code"]), ("set", 0))
                self.assertIsNone(library.nvprofile_hint(self.cfg, added["runner"], added["build"]))

    def test_a_second_press_while_the_first_is_under_way_asks_for_no_second_prompt(self):
        added, said = self.have("alder"), []

        def again():
            with self.assertRaises(library.Refused) as caught:
                library.apply_nvprofile(self.cfg, added["runner"], added["build"])
            said.append(str(caught.exception))

        self.meanwhile = again
        self.assertEqual(self.apply(added)["state"], "set")
        self.assertEqual(self.started, [("look", ["nvprofile", "--check"]), ("admin", ["nvprofile"])])
        self.assertIn("already", said[0])
        self.meanwhile = None
        self.assertEqual(self.apply(added)["state"], "set", "the next press works again")

    def test_without_the_direct3d_runtime_it_is_refused_in_plain_words(self):
        added, _ = self.add("alder", extra=[b"nvprofile"])
        with self.assertRaisesRegex(library.Refused, "^the Direct3D 12 runtime is not installed.*install it in"):
            self.apply(added)
        self.assertEqual(self.started, [])

    def test_what_was_known_stays_when_the_runner_gives_no_answer(self):
        added = self.have("alder")
        self.apply(added)
        before = self.entry(added)
        self.code = 1
        exe = self.looks[0][0]
        self.assertIsNone(library.look_nvprofile(self.cfg, added["runner"], added["build"], exe))
        self.assertEqual(self.entry(added), before)
        self.code = 4
        self.assertEqual(library.look_nvprofile(self.cfg, added["runner"], added["build"], exe)["state"], "unset")
        self.assertEqual(self.entry(added)["state"], "unset", "a driver installed anew has lost it")


@unittest.skipUnless(os.name == "nt", "starts a program with Windows' own calls")
class NvProfileLookOnWindows(unittest.TestCase):
    def test_the_exit_code_of_a_program_that_really_runs(self):
        # Python stands in for the runner: it looks for a script named "nvprofile" and ends with 2.
        self.assertEqual(library._run_look(sys.executable, dict(os.environ)), 2)
        self.assertIsNone(library._run_look(os.path.join(HERE, "no-such-program.exe"), dict(os.environ)))


class NvProfileHint(Base):
    """What rbench says before the first start of a build that can have an NVIDIA profile."""

    def setUp(self):
        super().setUp()
        self.minute = 0
        patcher = mock.patch.object(library, "_now", self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def now(self):
        self.minute += 1                    # every answer is newer than the one before
        return "2026-12-01T10:%02d:00Z" % self.minute

    def known(self, added, **entry):
        library._keep_nvprofile(self.cfg, added["runner"], added["build"], **entry)

    def hint(self, added):
        hint = library.nvprofile_hint(self.cfg, added["runner"], added["build"])
        listed = next(item for item in library.list_runners(self.cfg) if item["id"] == added["runner"])
        self.assertEqual(next(build for build in listed["builds"] if build["key"] == added["build"])["nvprofile_hint"],
                         hint, "the runners' list says the same")
        return hint

    def test_until_it_was_applied_or_the_runner_says_that_it_is_not_set(self):
        plain, _ = self.add("spruce", exe_name="spruce.exe")
        self.assertIsNone(self.hint(plain), "the program has no such command")
        added, _ = self.add("alder", extra=[b"nvprofile"])
        for state, says in ((None, "rbench has not set"), ("declined", "rbench has not set"),
                            ("unset", "When rbench last asked the runner, it said that its NVIDIA profile was not"),
                            ("set", None), ("nothing_to_do", None), ("failed", None),
                            ("needs_admin", None)):
            with self.subTest(state=state):
                if state:
                    self.known(added, state=state, code=None)
                hint = self.hint(added)
                self.assertEqual(hint is None, says is None, hint)
                if says:
                    self.assertTrue(hint.startswith(says), hint)
                    self.assertIn("Windows asks once for administrator rights", hint)

    def test_after_an_update_it_goes_by_the_programs_file_name(self):
        exe = self.runner_folder("alder", extra=[b"nvprofile"])
        first = library.add_picked(self.cfg, exe)
        self.known(first, state="set", code=0)
        for name, holds in (("Alder.exe", True), ("other.exe", False)):
            with self.subTest(name=name):
                newer = self.runner_folder("newer-" + name, exe_name=name, extra=[b"nvprofile", name.encode()])
                added = library.add_picked(self.cfg, newer, runner_id=first["runner"])
                build = library.get_build(self.cfg, first["runner"], first["build"])
                shown = library.list_runners(self.cfg)[0]["nvprofile"][added["build"]]
                self.assertEqual(shown.get("with"), build["label"] if holds else None)
                hint = self.hint(added)
                self.assertEqual("was last set with %s." % build["label"] in hint, holds, hint)
                self.assertEqual("should still hold" in hint, holds)
                self.assertEqual("rbench has not set" in hint, not holds)

    def test_the_newest_answer_for_the_programs_name_counts(self):
        # The driver keeps one profile for the name, so three builds of one name cannot be told three things.
        first = library.add_picked(self.cfg, self.runner_folder("alder", extra=[b"nvprofile"]))
        second, third = [library.add_picked(self.cfg, self.runner_folder(name, extra=[b"nvprofile", name.encode()]),
                                            runner_id=first["runner"]) for name in ("alder-2", "alder-3")]
        label = library.get_build(self.cfg, first["runner"], first["build"])["label"]
        asked, holds = "When rbench last asked the runner", "The runner's NVIDIA profile was last set with %s." % label

        def says(*expected):
            known = library.list_runners(self.cfg)[0]["nvprofile"]
            for added, (state, other, begins) in zip((first, second, third), expected):
                last, hint = known[added["build"]], self.hint(added)
                self.assertEqual((last["state"], last.get("with")), (state, other))
                self.assertTrue(hint is None if begins is None else hint.startswith(begins), hint)

        self.known(first, state="set", code=0)
        self.known(second, state="unset", code=4, by="runner")      # the driver was installed anew
        newer = library.get_build(self.cfg, first["runner"], second["build"])["label"]
        says(("unset", newer, asked), ("unset", None, asked), ("unset", newer, asked))
        self.known(first, state="set", code=0)                      # and then it was applied again
        says(("set", None, None), ("set", label, holds), ("set", label, holds))
        self.known(second, state="failed", code=1)                  # which says nothing of the others
        says(("set", None, None), ("failed", None, None), ("set", label, holds))
        self.known(third, state="declined", code=None)              # nor does a declined prompt of anything
        says(("set", None, None), ("failed", None, None), ("set", label, holds))
        self.known(second, state="set", code=0)
        says(("set", None, None), ("set", None, None), ("set", newer, "The runner's NVIDIA profile was last set"))

    def test_a_build_added_before_is_read_once_for_the_command(self):
        # Its record can count a source file's name: every preflight would offer what every press then refuses.
        cases = [self.add(name, exe_name=name + ".exe", extra=list(extra))[0]
                 for name, extra in (("alder", SOURCE_FILE_ONLY), ("birch", NV_OTHER))]
        for added in cases:
            as_added_before(self.cfg, added)
        with mock.patch.object(inspect_exe, "says", return_value=None):         # another program has the files open
            self.assertEqual([self.hint(added) for added in cases], [None, None])
        with mock.patch.object(inspect_exe, "says", side_effect=inspect_exe.says) as says:
            for _time in range(2):
                self.assertEqual([self.hint(added) is not None for added in cases], [False, True])
        self.assertEqual(says.call_count, 2, "once for each program")

    def test_what_is_known_comes_back_with_the_build_and_the_runner(self):
        # NVIDIA's driver keeps the profile too: rbench does not say that it has not set what it has.
        added, exe = self.add("alder", extra=[b"nvprofile"])
        second = library.add_picked(self.cfg, self.runner_folder("alder-2", extra=[b"nvprofile", b"2"]),
                                    runner_id=added["runner"])
        self.assertEqual(second["runner"], added["runner"])
        self.known(added, state="set", code=0)
        library.remove_build(self.cfg, added["runner"], added["build"])
        self.assertEqual(library.add_picked(self.cfg, exe, runner_id=added["runner"])["build"], added["build"])
        self.assertIsNone(self.hint(added))
        library.remove_runner(self.cfg, added["runner"])
        other, _ = self.add("other/alder", extra=[b"nvprofile", b"other"])
        self.assertTrue(self.hint(other).startswith("rbench has not set"), "another project's runner")
        self.assertEqual(library.add_picked(self.cfg, exe)["runner"], added["runner"])
        self.assertIsNone(self.hint(added))

    def test_what_was_set_with_a_build_that_was_removed_still_counts_for_its_programs_name(self):
        # Removing the build before, after an update, took the word with it that the driver has the profile.
        added, _ = self.add("alder", extra=[b"nvprofile"])
        runner, label = added["runner"], library.get_build(self.cfg, added["runner"], added["build"])["label"]
        other, newer = [library.add_picked(self.cfg, self.runner_folder(folder, exe_name=name, extra=[
            b"nvprofile", folder.encode()]), runner_id=runner) for folder, name in (
                ("other", "other.exe"), ("newer", "Alder.exe"))]
        self.known(added, state="set", code=0)

        def holds(*builds):
            shown = library.list_runners(self.cfg)[0]["nvprofile"]
            for one, name in builds:
                self.assertEqual(shown[one["build"]].get("with"), name)
                self.assertEqual("was last set with %s." % name in self.hint(one), name is not None)

        holds((newer, label), (other, None))
        library.remove_build(self.cfg, runner, added["build"])
        holds((newer, label), (other, None))
        # The runner is removed too, and comes back with the build after it.
        library.remove_runner(self.cfg, runner)
        exe = self.runner_folder("newer", exe_name="Alder.exe", extra=[b"nvprofile", b"after"])
        after = library.add_picked(self.cfg, exe)
        self.assertEqual((after["runner"], after["build"] == newer["build"]), (runner, False))
        holds((after, label))
        # And once more, this time removed with the build in it that was set last.
        self.known(after, state="set", code=0)
        label = library.get_build(self.cfg, runner, after["build"])["label"]
        library.remove_runner(self.cfg, runner)
        exe = self.runner_folder("newer", exe_name="Alder.exe", extra=[b"nvprofile", b"again"])
        holds((library.add_picked(self.cfg, exe), label))

    def test_a_damaged_entry_is_none(self):
        added, _ = self.add("alder", extra=[b"nvprofile"])
        for damaged in ("set", 5, [1], None, {added["build"]: "set"}, {added["build"]: [1]}, {added["build"]: None}):
            with self.subTest(damaged=damaged):
                record = library.get_runner(self.cfg, added["runner"])
                library._save_runner(self.cfg, dict(record, nvprofile=damaged))
                self.assertTrue(self.hint(added).startswith("rbench has not set"))
                self.known(added, state="set", code=0)
                self.assertIsNone(self.hint(added), "a new answer takes its place")


class NvProfileWords(unittest.TestCase):
    def test_exit_code_2_is_said_in_words_true_of_both_its_meanings(self):
        # A build whose command line does not know the command ends with 2, like one that lacks the rights. So the
        # sentence must not say for certain that rights were missing. What the code is recorded as stays.
        state, text = library.nvprofile_text(2)
        self.assertEqual(state, "needs_admin")
        self.assertIn("it says it needs administrator rights, or this build does not know the command", text)
        self.assertIn("nothing was changed", text)
        self.assertNotIn("did not get them", text)
        # The other codes are read as before.
        self.assertEqual([library.nvprofile_text(code)[0] for code in (0, 1, 3, 7)],
                         ["set", "failed", "nothing_to_do", "unknown"])


class NameOfAPickedProgram(unittest.TestCase):
    def test_a_version_folder_names_no_runner(self):
        # Live: a game running from ...\\SomeRunner\\versions\\v1.0.1\\game.exe became the runner "v1-0-1".
        from rbench import library
        path = os.path.join(os.sep, "apps", "SomeRunner", "versions", "v1.0.1", "game.exe")
        self.assertEqual(library._seed_of_program(path), "SomeRunner")
        self.assertEqual(library._seed_of_program(os.path.join(os.sep, "apps", "Other", "game.exe")), "Other")

    def test_the_users_folder_names_no_runner(self):
        from rbench import library
        home = os.path.abspath(os.path.join(os.sep, "Users", "J\u00f6rg M\u00fcller"))
        with mock.patch.dict(os.environ, {"USERPROFILE": home, "HOME": home}):
            for folder in ("Downloads", "Desktop", "."):
                self.assertEqual(library._seed_of_program(os.path.join(home, folder, "alder.exe")), "alder")
            self.assertEqual(library._seed_of_program(os.path.join(home, "Downloads", "Birch", "x.exe")), "Birch")


if __name__ == "__main__":
    unittest.main()
