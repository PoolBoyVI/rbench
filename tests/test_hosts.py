# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""hosts: the stable host folder of a library build per provider (design 4.3) and, for runners of an old
configuration file, the copy of the configured exe's folder. Runners are synthetic PE files or stand-in bytes;
nothing is started."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pe"))

import hashlib
import json
import shutil
import unittest
from unittest import mock

import core_support
import pe_builder
from rbench import config, hosts, library, runners


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def snapshot(folder):
    """{relative path: bytes} of every file under folder."""
    found = {}
    for root, _, names in os.walk(folder):
        for name in names:
            full = os.path.join(root, name)
            with open(full, "rb") as handle:
                found[os.path.relpath(full, folder)] = handle.read()
    return found


class HostProviderTest(unittest.TestCase):
    """Whose host folder a provider's run uses. hosts maps the name itself, in the one place where a folder's name
    is built, so no caller can make or look for a folder under the new provider's own name. Only names and paths
    are compared here; nothing is copied."""

    def setUp(self):
        self.base = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.base)
        self.cfg = core_support.fake_config(self.base)

    def test_the_mapping_is_the_tables(self):
        self.assertEqual({name: hosts.host_provider(name) for name in runners.PROVIDERS},
                         {"shvi": "shvi", "vise": "vise", "virage": "shvi"})
        for name in runners.PROVIDERS:
            self.assertEqual(hosts.host_provider(name), runners.traits(name).host)
            # The answer is a provider that uses its own folder: asking twice changes nothing.
            self.assertEqual(hosts.host_provider(hosts.host_provider(name)), hosts.host_provider(name))
        # A name that is no provider comes back as it is.
        for other in ("play", "luau", "", None, 3):
            self.assertEqual(hosts.host_provider(other), other)

    def test_the_folder_of_an_old_form_runner_is_named_after_the_host_provider(self):
        root = os.path.join(self.base, "hosts")
        self.assertEqual(hosts.host_dir(self.cfg, "alder", "shvi"), os.path.join(root, "alder-shvi"))
        self.assertEqual(hosts.host_dir(self.cfg, "alder", "vise"), os.path.join(root, "alder-vise"))
        self.assertEqual(hosts.host_dir(self.cfg, "alder", "virage"), os.path.join(root, "alder-shvi"))
        # Asking for the state builds the same name and makes nothing.
        status = hosts.host_status(self.cfg, "alder", "virage")
        self.assertEqual((status["host_dir"], status["state"]), (os.path.join(root, "alder-shvi"), "no-source"))
        self.assertEqual(os.listdir(self.base), [])

    def test_the_folder_of_a_library_build_is_named_after_the_host_provider(self):
        root = library.hosts_dir(self.cfg, "my-alder")
        key = "rel-v1.0-0123abcd"
        self.assertEqual(hosts.host_dir(self.cfg, "my-alder", key, "shvi"), os.path.join(root, key + "-shvi"))
        self.assertEqual(hosts.host_dir(self.cfg, "my-alder", key, "vise"), os.path.join(root, key + "-vise"))
        self.assertEqual(hosts.host_dir(self.cfg, "my-alder", key, "virage"), os.path.join(root, key + "-shvi"))
        for provider in runners.PROVIDERS:
            for folder in (hosts.host_dir(self.cfg, "my-alder", key, provider),
                           hosts.host_dir(self.cfg, "alder", provider)):
                self.assertFalse(folder.endswith("-virage"), folder)
                self.assertTrue(folder.endswith("-" + runners.traits(provider).host), folder)


class HostSyncTest(unittest.TestCase):
    def setUp(self):
        self.base = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.base)
        self.install = os.path.join(self.base, "installed", "release")
        self.exe = os.path.join(self.install, "alder.exe")
        write(self.exe, b"MZ fake runner one")
        write(os.path.join(self.install, "D3D12", "D3D12Core.dll"), b"d3d12")
        write(os.path.join(self.install, "dlss", "nvngx_dlss.dll"), b"dlss")
        write(os.path.join(self.install, "streamline", "sl.interposer.dll"), b"sl")
        write(os.path.join(self.install, "bindings.ini"), b"[mnk]\n")
        write(os.path.join(self.install, "unrelated.pdb"), b"not copied")
        self.replace = os.path.join(self.base, "src", "target", "shader-replace")
        write(os.path.join(self.replace, "a.hlsl"), b"shader")
        self.work = os.path.join(self.base, "work")
        os.makedirs(self.work)
        self.cfg = core_support.fake_config(self.work, runners={"alder": {
            "exe": self.exe, "cache_dir": os.path.join(self.base, "cache"), "shader_replace": self.replace}})
        self.installed_before = snapshot(os.path.join(self.base, "installed")) | snapshot(
            os.path.join(self.base, "src"))

    def tearDown(self):
        # The installed runner is never written.
        after = snapshot(os.path.join(self.base, "installed")) | snapshot(os.path.join(self.base, "src"))
        self.assertEqual(after, self.installed_before if not getattr(self, "changed_install", False) else after)

    def test_first_sync_copies_the_runner_and_records_it(self):
        record = hosts.sync_host(self.cfg, "alder", "shvi")
        folder = os.path.join(self.work, "hosts", "alder-shvi")
        self.assertEqual(record["host_dir"], folder)
        self.assertTrue(record["copied_now"])
        self.assertEqual(sorted(snapshot(folder)), sorted([
            hosts.RECORD_NAME, "alder.exe", os.path.join("D3D12", "D3D12Core.dll"),
            os.path.join("dlss", "nvngx_dlss.dll"), os.path.join("streamline", "sl.interposer.dll"), "bindings.ini",
            os.path.join("shader-replace", "a.hlsl")]))
        self.assertEqual(record["exe_sha256"], hashlib.sha256(b"MZ fake runner one").hexdigest())
        self.assertEqual(record["exe_name"], "alder.exe")
        self.assertEqual(record["sources"]["shader-replace"], self.replace)
        self.assertEqual(record["sources"]["alder.exe"], self.exe)
        self.assertEqual(record["starts"], 0)
        self.assertIsNone(record["version"])          # no source folder configured
        with open(os.path.join(folder, hosts.RECORD_NAME), "r", encoding="utf-8") as handle:
            on_disk = json.load(handle)
        self.assertEqual(on_disk["exe_sha256"], record["exe_sha256"])
        self.assertRegex(on_disk["copied_utc"], r"Z$")
        # Nothing was written outside the hosts folder.
        self.assertEqual(sorted(os.listdir(self.work)), ["hosts"])

    def test_copies_again_only_when_the_installed_exe_changed(self):
        hosts.sync_host(self.cfg, "alder", "shvi")
        folder = os.path.join(self.work, "hosts", "alder-shvi")
        write(os.path.join(folder, "xinput1_4.dll"), b"our proxy")
        again = hosts.sync_host(self.cfg, "alder", "shvi")
        self.assertFalse(again["copied_now"])
        self.assertTrue(os.path.isfile(os.path.join(folder, "xinput1_4.dll")))
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["state"], "current")

        self.changed_install = True
        write(self.exe, b"MZ fake runner two")
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["state"], "stale")
        third = hosts.sync_host(self.cfg, "alder", "shvi")
        self.assertTrue(third["copied_now"])
        self.assertEqual(third["exe_sha256"], hashlib.sha256(b"MZ fake runner two").hexdigest())
        self.assertFalse(os.path.exists(os.path.join(folder, "xinput1_4.dll")))   # an exact copy again
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["state"], "current")

    def test_the_state_says_when_the_copy_was_made(self):
        folder = os.path.join(self.work, "hosts", "alder-shvi")
        write(os.path.join(folder, "alder.exe"), b"MZ fake runner one")
        for made_of, state, said in ((b"MZ fake runner one", "current", "copy of 2026-12-29 13:05 UTC"),
                                     (b"MZ fake runner two", "stale", "the installed exe has changed since the copy of "
                                                                      "2026-12-29 13:05 UTC")):
            record = {"copied_utc": "2026-12-29T13:05:12Z", "exe_sha256": hashlib.sha256(made_of).hexdigest()}
            write(os.path.join(folder, hosts.RECORD_NAME), json.dumps(record).encode())
            status = hosts.host_status(self.cfg, "alder", "shvi")
            self.assertEqual((status["state"], status["detail"]), (state, said))

    def test_a_changed_host_exe_is_copied_again(self):
        hosts.sync_host(self.cfg, "alder", "shvi")
        write(os.path.join(self.work, "hosts", "alder-shvi", "alder.exe"), b"tampered")
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["state"], "stale")
        self.assertTrue(hosts.sync_host(self.cfg, "alder", "shvi")["copied_now"])

    def test_force_copies_again(self):
        hosts.sync_host(self.cfg, "alder", "shvi")
        self.assertTrue(hosts.sync_host(self.cfg, "alder", "shvi", force=True)["copied_now"])

    def test_status_of_missing_and_unconfigured_hosts(self):
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["state"], "missing")
        self.assertEqual(hosts.host_status(self.cfg, "birch", "shvi")["state"], "no-source")
        os.remove(self.exe)
        self.changed_install = True
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["state"], "no-source")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "alder", "shvi")

    def test_refusals(self):
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "no-such-runner", "shvi")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "alder", "luau")
        with self.assertRaises(config.ConfigError):
            hosts.sync_host(self.cfg, "birch", "shvi")
        with self.assertRaises(hosts.HostError):
            hosts._remove_tree(self.install, config.hosts_dir(self.cfg))
        self.assertTrue(os.path.isfile(self.exe))

    @unittest.skipUnless(os.name == "nt", "a host is copied by Windows' own path rules")
    def test_the_new_game_provider_uses_the_host_of_the_default_provider(self):
        folder = os.path.join(self.work, "hosts", "alder-shvi")
        # A first sync under the new provider's name makes the default provider's folder, and the record says
        # whose folder it is.
        first = hosts.sync_host(self.cfg, "alder", "virage")
        self.assertEqual((first["host_dir"], first["copied_now"], first["provider"]), (folder, True, "shvi"))
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["alder-shvi"])
        with open(os.path.join(folder, hosts.RECORD_NAME), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["provider"], "shvi")
        # The default provider finds that folder current: nothing is copied again, under either name.
        again = hosts.sync_host(self.cfg, "alder", "shvi")
        self.assertEqual((again["host_dir"], again["copied_now"], again["provider"]), (folder, False, "shvi"))
        self.assertFalse(hosts.sync_host(self.cfg, "alder", "virage")["copied_now"])
        # One count of starts for both: a start under one name is no first start under the other.
        self.assertEqual(hosts.note_start(folder, "run-1"), 0)
        for provider in ("shvi", "virage"):
            status = hosts.host_status(self.cfg, "alder", provider)
            self.assertEqual((status["state"], status["host_dir"], status["starts"]), ("current", folder, 1),
                             provider)
        self.assertEqual(os.listdir(os.path.join(self.work, "hosts")), ["alder-shvi"])
        self.assertEqual(hosts.host_dirs(self.cfg), [folder])
        # The other provider keeps a folder of its own.
        other = hosts.sync_host(self.cfg, "alder", "vise")
        self.assertEqual((other["host_dir"], other["provider"]),
                         (os.path.join(self.work, "hosts", "alder-vise"), "vise"))

    def test_missing_shader_replace_folder_is_an_error(self):
        self.cfg["runners"]["alder"]["shader_replace"] = os.path.join(self.base, "nowhere")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "alder", "shvi")

    def test_start_count(self):
        record = hosts.sync_host(self.cfg, "alder", "shvi")
        folder = record["host_dir"]
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["starts"], 0)
        self.assertEqual(hosts.note_start(folder, "run-1"), 0)
        self.assertEqual(hosts.note_start(folder, "run-2"), 1)
        status = hosts.host_status(self.cfg, "alder", "shvi")
        self.assertEqual(status["starts"], 2)
        self.assertEqual(status["record"]["last_run"], "run-2")
        self.assertFalse(hosts.sync_host(self.cfg, "alder", "shvi")["copied_now"])
        self.assertEqual(hosts.host_status(self.cfg, "alder", "shvi")["starts"], 2)
        # A new copy is a new host: its first start is slow again.
        self.assertEqual(hosts.sync_host(self.cfg, "alder", "shvi", force=True)["starts"], 0)
        self.assertIsNone(hosts.note_start(os.path.join(self.base, "no-host"), "run-3"))


class HashTest(unittest.TestCase):
    def test_tree_sha256_is_the_vendor_manifests_method(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        write(os.path.join(folder, "7952987A", "saves", "x", "0"), b"zero")
        write(os.path.join(folder, "7952987A", "a"), b"aa")
        lines = sorted("%s\t%d\t%s\n" % (path, len(data), hashlib.sha256(data).hexdigest())
                       for path, data in (("7952987A/saves/x/0", b"zero"), ("7952987A/a", b"aa")))
        self.assertEqual(hosts.tree_sha256(folder), hashlib.sha256("".join(lines).encode("utf-8")).hexdigest())
        self.assertEqual(hosts.sha256_file(os.path.join(folder, "7952987A", "a")), hashlib.sha256(b"aa").hexdigest())

    def test_source_version_of_a_folder_without_git(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        self.assertEqual(hosts.source_version(folder), (None, None))
        self.assertEqual(hosts.source_version(""), (None, None))



class LibraryHostTest(unittest.TestCase):
    """sync_host(cfg, runner id, build key, provider) for library builds."""

    def setUp(self):
        self.base = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.base)
        self.work = os.path.join(self.base, "work")
        os.makedirs(self.work)
        self.cfg = core_support.fake_config(self.work)
        self.lib = library.library_dir(self.cfg)
        self.runtime = pe_builder.install_d3d12_runtime(self.lib)
        exe = pe_builder.write_runner_folder(os.path.join(self.base, "src", "alder"))
        added = library.add_picked(self.cfg, exe)
        self.runner, self.key = added["runner"], added["build"]
        self.payload_before = snapshot(library.payload_dir(self.cfg, self.runner, self.key))

    def tearDown(self):
        # The library build is never written by a host sync.
        self.assertEqual(snapshot(library.payload_dir(self.cfg, self.runner, self.key)), self.payload_before)

    def test_first_sync_copies_payload_and_runtime(self):
        record = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        folder = os.path.join(self.lib, "runners", self.runner, "hosts", "%s-shvi" % self.key)
        self.assertEqual(record["host_dir"], folder)
        self.assertEqual(hosts.host_dir(self.cfg, self.runner, self.key, "shvi"), folder)
        self.assertTrue(record["copied_now"])
        self.assertEqual(record["exe"], os.path.join(folder, "alder.exe"))
        self.assertEqual(record["schema"], "rbench-host-1")
        self.assertEqual(record["build_key"], self.key)
        self.assertEqual(record["provider"], "shvi")
        build = library.get_build(self.cfg, self.runner, self.key)
        self.assertEqual(record["exe_sha256"], build["exe"]["sha256"])
        self.assertEqual(record["version"], build["label"])
        self.assertEqual(record["d3d12"]["source"], "runtime")
        self.assertEqual(record["d3d12"]["version"], "1.620.2")
        self.assertIn("dlss_dir", record)
        self.assertIn("streamline_dir", record)
        self.assertEqual(record["shader_replace_dir"], os.path.join(record["host_dir"], "shader-replace"))
        self.assertEqual(record["cache_dir"], library.cache_dir(self.cfg, self.runner))
        copied = sorted(snapshot(folder))
        self.assertEqual(copied, sorted([hosts.RECORD_NAME, "alder.exe", "LICENSE", "SDL3.dll", "vcruntime140.dll",
                                         os.path.join("shader-replace", "constructed-a.bin"),
                                         os.path.join("shader-replace", "nvidia-od", "constructed-b.bin"),
                                         os.path.join("D3D12", "D3D12Core.dll"), os.path.join("D3D12", "LICENSE.txt"),
                                         os.path.join("D3D12", "LICENSE-CODE.txt")]))
        status = hosts.host_status(self.cfg, self.runner, self.key, "shvi")
        self.assertEqual(status["state"], "current")
        self.assertRegex(status["detail"], r"^copy of \d{4}-\d\d-\d\d \d\d:\d\d UTC$")

    def test_the_path_is_stable_and_a_current_host_is_not_copied(self):
        first = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        exe_time = os.stat(first["exe"]).st_mtime_ns
        second = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        self.assertFalse(second["copied_now"])
        self.assertEqual(second["host_dir"], first["host_dir"])
        self.assertEqual(second["copied_utc"], first["copied_utc"])
        self.assertEqual(os.stat(second["exe"]).st_mtime_ns, exe_time)
        with mock.patch.object(hosts.shutil, "copytree", side_effect=AssertionError("copied")):
            self.assertFalse(hosts.sync_host(self.cfg, self.runner, self.key, "shvi")["copied_now"])

    def test_a_host_of_a_library_that_was_moved_is_used_where_it_lies_now(self):
        # Its record names the folder it was made in, which is in the Recycle Bin now: rbench started the runner there.
        hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        moved = dict(self.cfg, library_dir=os.path.join(self.base, "moved"))
        shutil.copytree(self.lib, moved["library_dir"])
        record = hosts.sync_host(moved, self.runner, self.key, "shvi")
        folder = hosts.host_dir(moved, self.runner, self.key, "shvi")
        self.assertFalse(record["copied_now"])
        self.assertEqual((record["host_dir"], record["exe"]), (folder, os.path.join(folder, "alder.exe")))
        self.assertEqual(record["shader_replace_dir"], os.path.join(folder, "shader-replace"))

    def test_host_dirs_lists_every_host(self):
        self.assertEqual(hosts.host_dirs(self.cfg), [])
        shvi = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        vise = hosts.sync_host(self.cfg, self.runner, self.key, "vise")
        exe = pe_builder.write_runner_folder(os.path.join(self.base, "src", "birch"), exe_name="birch.exe",
                                             prefix="BIRCH", build_id=b"BIRCH-BUILD-ID:dev;")
        other = library.add_picked(self.cfg, exe)
        third = hosts.sync_host(self.cfg, other["runner"], other["build"], "shvi")
        old_form = os.path.join(config.hosts_dir(self.cfg), "alder-shvi")
        os.makedirs(old_form)
        write(os.path.join(config.hosts_dir(self.cfg), "stray.txt"), b"not a host")
        self.assertEqual(hosts.host_dirs(self.cfg), [old_form] + sorted(
            [shvi["host_dir"], vise["host_dir"], third["host_dir"]]))

    def test_providers_have_their_own_hosts(self):
        shvi = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        vise = hosts.sync_host(self.cfg, self.runner, self.key, "vise")
        self.assertNotEqual(shvi["host_dir"], vise["host_dir"])
        self.assertTrue(vise["host_dir"].endswith("%s-vise" % self.key))

    @unittest.skipUnless(os.name == "nt", "a host is copied by Windows' own path rules")
    def test_the_new_game_provider_shares_the_host_of_the_default_provider(self):
        hosts_root = library.hosts_dir(self.cfg, self.runner)
        folder = os.path.join(hosts_root, "%s-shvi" % self.key)
        shvi = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        self.assertEqual((shvi["host_dir"], shvi["copied_now"]), (folder, True))
        self.assertEqual(hosts.note_start(folder, "run-a"), 0)
        # The same folder, not copied again, with the starts it has; the record still names the folder's owner.
        new = hosts.sync_host(self.cfg, self.runner, self.key, "virage")
        self.assertEqual((new["host_dir"], new["copied_now"], new["provider"], new["starts"]),
                         (folder, False, "shvi", 1))
        self.assertEqual(new["exe"], shvi["exe"])
        self.assertEqual(hosts.host_dir(self.cfg, self.runner, self.key, "virage"), folder)
        with mock.patch.object(hosts.shutil, "copytree", side_effect=AssertionError("copied")):
            self.assertFalse(hosts.sync_host(self.cfg, self.runner, self.key, "virage")["copied_now"])
        for provider in ("shvi", "virage"):
            status = hosts.host_status(self.cfg, self.runner, self.key, provider)
            self.assertEqual((status["state"], status["host_dir"], status["starts"]), ("current", folder, 1),
                             provider)
            self.assertIsNone(hosts.host_problem(self.cfg, self.runner, self.key, provider), provider)
        # No folder under the new provider's own name, and the one there is listed once.
        self.assertEqual(os.listdir(hosts_root), ["%s-shvi" % self.key])
        self.assertEqual(hosts.host_dirs(self.cfg), [folder])
        # A forced copy under the new name is a new copy of that same folder: its starts begin again.
        forced = hosts.sync_host(self.cfg, self.runner, self.key, "virage", force=True)
        self.assertEqual((forced["host_dir"], forced["copied_now"], forced["provider"], forced["starts"]),
                         (folder, True, "shvi", 0))
        self.assertEqual(os.listdir(hosts_root), ["%s-shvi" % self.key])

    @unittest.skipUnless(os.name == "nt", "a host is copied by Windows' own path rules")
    def test_a_first_sync_under_the_new_game_provider_makes_the_default_providers_host(self):
        hosts_root = library.hosts_dir(self.cfg, self.runner)
        folder = os.path.join(hosts_root, "%s-shvi" % self.key)
        self.assertEqual(hosts.host_status(self.cfg, self.runner, self.key, "virage")["state"], "missing")
        record = hosts.sync_host(self.cfg, self.runner, self.key, "virage")
        self.assertEqual((record["host_dir"], record["copied_now"], record["provider"]), (folder, True, "shvi"))
        with open(os.path.join(folder, hosts.RECORD_NAME), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["provider"], "shvi")
        self.assertEqual(os.listdir(hosts_root), ["%s-shvi" % self.key])
        # The default provider finds its host made: no second copy, so no second slow first start.
        self.assertFalse(hosts.sync_host(self.cfg, self.runner, self.key, "shvi")["copied_now"])
        # The other provider keeps a host of its own, as before.
        vise = hosts.sync_host(self.cfg, self.runner, self.key, "vise")
        self.assertEqual((vise["host_dir"], vise["provider"]),
                         (os.path.join(hosts_root, "%s-vise" % self.key), "vise"))
        self.assertEqual(sorted(os.listdir(hosts_root)), ["%s-shvi" % self.key, "%s-vise" % self.key])

    def test_changes_copy_again(self):
        record = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        with open(record["exe"], "ab") as handle:
            handle.write(b"changed")
        self.assertEqual(hosts.host_status(self.cfg, self.runner, self.key, "shvi")["state"], "stale")
        self.assertTrue(hosts.sync_host(self.cfg, self.runner, self.key, "shvi")["copied_now"])
        pe_builder.write_file(os.path.join(self.runtime, "D3D12Core.dll"), pe_builder.d3d12_core_pe(620) + b"x")
        status = hosts.host_status(self.cfg, self.runner, self.key, "shvi")
        self.assertEqual(status["state"], "stale")
        self.assertIn("Direct3D 12", status["detail"])
        self.assertTrue(hosts.sync_host(self.cfg, self.runner, self.key, "shvi")["copied_now"])
        self.assertTrue(hosts.sync_host(self.cfg, self.runner, self.key, "shvi", force=True)["copied_now"])

    def test_starts_are_counted_and_reset_by_a_copy(self):
        record = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        self.assertEqual(hosts.note_start(record["host_dir"], "run-a"), 0)
        self.assertEqual(hosts.note_start(record["host_dir"], "run-b"), 1)
        self.assertEqual(hosts.host_status(self.cfg, self.runner, self.key, "shvi")["starts"], 2)
        self.assertEqual(hosts.sync_host(self.cfg, self.runner, self.key, "shvi")["starts"], 2)
        self.assertEqual(hosts.sync_host(self.cfg, self.runner, self.key, "shvi", force=True)["starts"], 0)

    def test_a_build_that_ships_d3d12_needs_no_runtime(self):
        shutil.rmtree(self.runtime)
        exe = pe_builder.write_runner_folder(os.path.join(self.base, "src", "shipped"), d3d12=620,
                                             build_id=b"LIMITALDER-BUILD-ID:shipped;")
        added = library.add_picked(self.cfg, exe)
        record = hosts.sync_host(self.cfg, added["runner"], added["build"], "shvi")
        self.assertEqual(record["d3d12"], {"source": "payload", "sha256": None})
        self.assertFalse(hosts.sync_host(self.cfg, added["runner"], added["build"], "shvi")["copied_now"])

    def test_refusals(self):
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, self.runner, self.key, "other")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, self.runner, "exe-000000000000", "shvi")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "no-such-runner", self.key, "shvi")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, self.runner, self.key)
        self.assertEqual(hosts.host_status(self.cfg, self.runner, "exe-000000000000", "shvi")["state"], "no-source")
        self.assertEqual(hosts.host_status(self.cfg, self.runner, self.key, "shvi")["state"], "missing")
        shutil.rmtree(self.runtime)
        with self.assertRaises(hosts.HostError) as caught:
            hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        self.assertIn("Runtimes", str(caught.exception))

    def test_path_rules(self):
        long_cfg = dict(self.cfg, library_dir=os.path.join(self.base, "l" * 110))
        exe = pe_builder.write_runner_folder(os.path.join(self.base, "src", "long"))
        pe_builder.install_d3d12_runtime(library.library_dir(long_cfg))
        added = library.add_picked(long_cfg, exe)
        with self.assertRaises(hosts.HostError) as caught:
            hosts.sync_host(long_cfg, added["runner"], added["build"], "shvi")
        self.assertIn("characters", str(caught.exception))
        self.assertFalse(os.path.isdir(library.hosts_dir(long_cfg, added["runner"])))

    def test_the_payload_must_still_match_its_record(self):
        payload_exe = os.path.join(library.payload_dir(self.cfg, self.runner, self.key), "alder.exe")
        original = self.payload_before["alder.exe"]
        try:
            with open(payload_exe, "ab") as handle:
                handle.write(b"tampered")
            with self.assertRaises(hosts.HostError) as caught:
                hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
            self.assertIn("no longer matches", str(caught.exception))
        finally:
            with open(payload_exe, "wb") as handle:
                handle.write(original)

    def test_payload_problem_checks_every_file_by_the_records_tree_hash(self):
        self.assertIsNone(hosts.payload_problem(self.cfg, self.runner, self.key))
        payload = library.payload_dir(self.cfg, self.runner, self.key)
        planted = os.path.join(payload, "xinput1_4.dll")
        shader = os.path.join(payload, "shader-replace", "constructed-a.bin")
        try:
            write(planted, b"MZ planted")
            self.assertIn("changed since it was added", hosts.payload_problem(self.cfg, self.runner, self.key))
            os.remove(planted)
            self.assertIsNone(hosts.payload_problem(self.cfg, self.runner, self.key))
            with open(shader, "ab") as handle:
                handle.write(b"x")
            self.assertIn("changed since it was added", hosts.payload_problem(self.cfg, self.runner, self.key))
        finally:
            if os.path.exists(planted):
                os.remove(planted)
            write(shader, self.payload_before[os.path.join("shader-replace", "constructed-a.bin")])
        self.assertIsNone(hosts.payload_problem(self.cfg, self.runner, self.key))

    def test_host_problem_finds_added_missing_and_changed_files(self):
        self.assertIn("no host", hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        record = hosts.sync_host(self.cfg, self.runner, self.key, "shvi")
        folder = record["host_dir"]
        self.assertIsNone(hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        hosts.note_start(folder, "run-a")             # the record changes with every start: not a difference
        self.assertIsNone(hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        write(os.path.join(folder, "D3D12", "d3d12SDKLayers.dll"), b"MZ planted")
        self.assertIn("not part of build", hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        self.assertIn("D3D12/d3d12SDKLayers.dll", hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        # sync_host alone keeps such a host (it checks the program and the runtime's core only): force copies it.
        self.assertFalse(hosts.sync_host(self.cfg, self.runner, self.key, "shvi")["copied_now"])
        hosts.sync_host(self.cfg, self.runner, self.key, "shvi", force=True)
        self.assertIsNone(hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        os.remove(os.path.join(folder, "SDL3.dll"))
        self.assertIn("lacks files", hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        hosts.sync_host(self.cfg, self.runner, self.key, "shvi", force=True)
        write(os.path.join(folder, "vcruntime140.dll"), b"MZ replaced")
        self.assertIn("vcruntime140.dll", hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))
        hosts.sync_host(self.cfg, self.runner, self.key, "shvi", force=True)
        write(os.path.join(folder, "D3D12", "D3D12Core.dll"), b"MZ replaced core")
        self.assertIn("differ", hosts.host_problem(self.cfg, self.runner, self.key, "shvi"))


if __name__ == "__main__":
    unittest.main()
