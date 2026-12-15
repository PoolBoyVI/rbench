import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import unittest

import core_support
from rbench import datadir, hosts

USER_DIR = "0009000000000001/00000000-0000-0000-0000-00007952987a"


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


class ContainerTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work, fake=False)

    def save(self):
        base = os.path.join(self.work, "vendor", "kelvaroq", "save", "7952987A", "saves")
        write(os.path.join(base, *USER_DIR.split("/"), "Player~333dc56ddffd8ea0", "v44", "0"), b"player")
        write(os.path.join(base, *USER_DIR.split("/"), "Player~333dc56ddffd8ea0", "v44", "manifest"), b"m")

    def test_missing(self):
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "missing")
        self.assertIn("bench.py setup", found["detail"])

    def test_found_in_the_vendor_layout_and_matching_the_manifest(self):
        container, tree = core_support.make_profile_vendor(self.work)
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "ok", found["detail"])
        self.assertEqual(found["dir"], container)
        self.assertEqual(found["name"], "SettingsProfileSettings~0b4e25fca06268d0")
        self.assertEqual(found["container"], "saves/%s/SettingsProfileSettings~0b4e25fca06268d0" % USER_DIR)
        self.assertEqual(found["versions"], ["v8"])
        self.assertEqual(found["files"], 3)
        self.assertEqual(found["sha256"], tree)
        self.assertTrue(found["manifest_match"])

    def test_unlisted_when_no_manifest_names_it(self):
        core_support.make_profile_vendor(self.work, manifest=False, layout="flat")
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "unlisted")
        self.assertIsNone(found["container"])

    def test_bad_when_it_differs_from_the_manifest(self):
        container, _ = core_support.make_profile_vendor(self.work)
        write(os.path.join(container, "v8", "1"), b"changed")
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "bad")
        self.assertIn("v8/1", found["detail"])

    def test_bad_without_a_manifest_file_or_with_two_containers(self):
        container, _ = core_support.make_profile_vendor(self.work, manifest=False)
        os.remove(os.path.join(container, "v8", "manifest"))
        self.assertEqual(datadir.find_container(self.cfg)["state"], "bad")
        write(os.path.join(container, "v8", "manifest"), b"manifest\n")
        write(os.path.join(self.work, "vendor", "profile", "SettingsProfileSettings~other", "v1", "0"), b"x")
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "bad")
        self.assertIn("more than one", found["detail"])

    def test_prepare_copies_save_and_container(self):
        self.save()
        _, tree = core_support.make_profile_vendor(self.work)
        run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(run_dir)
        result = datadir.prepare(self.cfg, run_dir)
        title = os.path.join(run_dir, "data", "7952987A")
        target = os.path.join(title, "saves", *USER_DIR.split("/"), "SettingsProfileSettings~0b4e25fca06268d0")
        self.assertTrue(os.path.isfile(os.path.join(target, "v8", "manifest")))
        self.assertTrue(os.path.isfile(os.path.join(title, "saves", *USER_DIR.split("/"),
                                                    "Player~333dc56ddffd8ea0", "v44", "0")))
        profile = result["profile"]
        self.assertTrue(profile["in_place"])
        self.assertEqual(profile["sha256"], tree)
        self.assertEqual(profile["container"], "saves/%s/SettingsProfileSettings~0b4e25fca06268d0" % USER_DIR)
        self.assertTrue(profile["manifest_match"])
        # The save's hash is taken before the container is added: it equals the vendor copy's.
        self.assertEqual(result["save_sha256"], hosts.tree_sha256(os.path.join(self.work, "vendor", "kelvaroq",
                                                                               "save")))
        json.dumps(result)

    def test_flat_vendor_layout_goes_beside_the_saves_containers(self):
        self.save()
        core_support.make_profile_vendor(self.work, manifest=False, layout="flat")
        run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(run_dir)
        profile = datadir.prepare(self.cfg, run_dir)["profile"]
        self.assertEqual(profile["container"], "saves/%s/SettingsProfileSettings~0b4e25fca06268d0" % USER_DIR)
        self.assertIsNone(profile["manifest_match"])

    def test_without_a_container_a_run_records_it(self):
        self.save()
        run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(run_dir)
        result = datadir.prepare(self.cfg, run_dir)
        self.assertFalse(result["profile"]["in_place"])
        self.assertIn("no SettingsProfileSettings", result["profile"]["reason"])

    def test_missing_save_is_an_error_in_a_real_run_only(self):
        run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(run_dir)
        with self.assertRaises(datadir.DataError):
            datadir.prepare(self.cfg, run_dir)
        result = datadir.prepare(self.cfg, run_dir, fake=True)
        self.assertIsNone(result["save_sha256"])
        self.assertTrue(os.path.isdir(os.path.join(run_dir, "data", "7952987A", "saves")))

    def test_user_dir(self):
        title = os.path.join(self.work, "t")
        self.assertEqual(datadir.user_dir(title), os.path.join(title, "saves", *USER_DIR.split("/")))
        os.makedirs(os.path.join(title, "saves", "1111", "2222"))
        self.assertEqual(datadir.user_dir(title), os.path.join(title, "saves", "1111", "2222"))


if __name__ == "__main__":
    unittest.main()
