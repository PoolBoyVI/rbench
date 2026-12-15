import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hashlib
import json
import unittest

import core_support
from rbench import config, hosts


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


class HostSyncTest(unittest.TestCase):
    def setUp(self):
        self.base = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.base)
        self.install = os.path.join(self.base, "installed", "release")
        self.exe = os.path.join(self.install, "vodka.exe")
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
        self.cfg = core_support.fake_config(self.work, runners={"vodka": {
            "exe": self.exe, "cache_dir": os.path.join(self.base, "cache"), "shader_replace": self.replace}})
        self.installed_before = snapshot(os.path.join(self.base, "installed")) | snapshot(
            os.path.join(self.base, "src"))

    def tearDown(self):
        # The installed runner is never written.
        after = snapshot(os.path.join(self.base, "installed")) | snapshot(os.path.join(self.base, "src"))
        self.assertEqual(after, self.installed_before if not getattr(self, "changed_install", False) else after)

    def test_first_sync_copies_the_runner_and_records_it(self):
        record = hosts.sync_host(self.cfg, "vodka", "shvi")
        folder = os.path.join(self.work, "hosts", "vodka-shvi")
        self.assertEqual(record["host_dir"], folder)
        self.assertTrue(record["copied_now"])
        self.assertEqual(sorted(snapshot(folder)), sorted([
            hosts.RECORD_NAME, "vodka.exe", os.path.join("D3D12", "D3D12Core.dll"),
            os.path.join("dlss", "nvngx_dlss.dll"), os.path.join("streamline", "sl.interposer.dll"), "bindings.ini",
            os.path.join("shader-replace", "a.hlsl")]))
        self.assertEqual(record["exe_sha256"], hashlib.sha256(b"MZ fake runner one").hexdigest())
        self.assertEqual(record["exe_name"], "vodka.exe")
        self.assertEqual(record["sources"]["shader-replace"], self.replace)
        self.assertEqual(record["sources"]["vodka.exe"], self.exe)
        self.assertEqual(record["starts"], 0)
        self.assertIsNone(record["version"])          # no source folder configured
        with open(os.path.join(folder, hosts.RECORD_NAME), "r", encoding="utf-8") as handle:
            on_disk = json.load(handle)
        self.assertEqual(on_disk["exe_sha256"], record["exe_sha256"])
        self.assertRegex(on_disk["copied_utc"], r"Z$")
        # Nothing was written outside the hosts folder.
        self.assertEqual(sorted(os.listdir(self.work)), ["hosts"])

    def test_copies_again_only_when_the_installed_exe_changed(self):
        hosts.sync_host(self.cfg, "vodka", "shvi")
        folder = os.path.join(self.work, "hosts", "vodka-shvi")
        write(os.path.join(folder, "xinput1_4.dll"), b"our proxy")
        again = hosts.sync_host(self.cfg, "vodka", "shvi")
        self.assertFalse(again["copied_now"])
        self.assertTrue(os.path.isfile(os.path.join(folder, "xinput1_4.dll")))
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["state"], "current")

        self.changed_install = True
        write(self.exe, b"MZ fake runner two")
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["state"], "stale")
        third = hosts.sync_host(self.cfg, "vodka", "shvi")
        self.assertTrue(third["copied_now"])
        self.assertEqual(third["exe_sha256"], hashlib.sha256(b"MZ fake runner two").hexdigest())
        self.assertFalse(os.path.exists(os.path.join(folder, "xinput1_4.dll")))   # an exact copy again
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["state"], "current")

    def test_a_changed_host_exe_is_copied_again(self):
        hosts.sync_host(self.cfg, "vodka", "shvi")
        write(os.path.join(self.work, "hosts", "vodka-shvi", "vodka.exe"), b"tampered")
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["state"], "stale")
        self.assertTrue(hosts.sync_host(self.cfg, "vodka", "shvi")["copied_now"])

    def test_force_copies_again(self):
        hosts.sync_host(self.cfg, "vodka", "shvi")
        self.assertTrue(hosts.sync_host(self.cfg, "vodka", "shvi", force=True)["copied_now"])

    def test_status_of_missing_and_unconfigured_hosts(self):
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["state"], "missing")
        self.assertEqual(hosts.host_status(self.cfg, "kovak", "shvi")["state"], "no-source")
        os.remove(self.exe)
        self.changed_install = True
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["state"], "no-source")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "vodka", "shvi")

    def test_refusals(self):
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "kelvaroq", "shvi")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "vodka", "luau")
        with self.assertRaises(config.ConfigError):
            hosts.sync_host(self.cfg, "kovak", "shvi")
        with self.assertRaises(hosts.HostError):
            hosts._remove_tree(self.install, config.hosts_dir(self.cfg))
        self.assertTrue(os.path.isfile(self.exe))

    def test_missing_shader_replace_folder_is_an_error(self):
        self.cfg["runners"]["vodka"]["shader_replace"] = os.path.join(self.base, "nowhere")
        with self.assertRaises(hosts.HostError):
            hosts.sync_host(self.cfg, "vodka", "shvi")

    def test_start_count(self):
        record = hosts.sync_host(self.cfg, "vodka", "shvi")
        folder = record["host_dir"]
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["starts"], 0)
        self.assertEqual(hosts.note_start(folder, "run-1"), 0)
        self.assertEqual(hosts.note_start(folder, "run-2"), 1)
        status = hosts.host_status(self.cfg, "vodka", "shvi")
        self.assertEqual(status["starts"], 2)
        self.assertEqual(status["record"]["last_run"], "run-2")
        self.assertFalse(hosts.sync_host(self.cfg, "vodka", "shvi")["copied_now"])
        self.assertEqual(hosts.host_status(self.cfg, "vodka", "shvi")["starts"], 2)
        # A new copy is a new host: its first start is slow again.
        self.assertEqual(hosts.sync_host(self.cfg, "vodka", "shvi", force=True)["starts"], 0)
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


if __name__ == "__main__":
    unittest.main()
