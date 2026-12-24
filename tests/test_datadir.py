# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import shutil
import unittest

import core_support
from rbench import datadir, hosts, save

USER_DIR = "0009000000000001/00000000-0000-0000-0000-00007952987a"
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "save", "data")
SLOT = "SARC0001~2222222222222222"
PLAYER = "Player~0123456789abcdef"
PROFILE = "SettingsProfileSettings~abcdefabcdef0123"


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def below(folder):
    """(every folder, every file) below folder, as relative paths with forward slashes, sorted."""
    folders, files = [], []
    for base, dirs, names in os.walk(folder):
        folders += [os.path.relpath(os.path.join(base, name), folder).replace(os.sep, "/") for name in dirs]
        files += [os.path.relpath(os.path.join(base, name), folder).replace(os.sep, "/") for name in names]
    return sorted(folders), sorted(files)


class ContainerTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work, fake=False)
        self.data = os.path.join(self.work, "user-data")
        shutil.copytree(DATA, self.data)

    def run_dir(self):
        folder = os.path.join(self.work, "runs", "r1")
        os.makedirs(folder)
        return folder

    def save(self):
        """The constructed slot as the active save snapshot."""
        record = save.snapshot_save(self.cfg, self.data, SLOT)
        save.set_active(self.cfg, "save", record["id"], persist=False)
        return record

    def legacy(self, manifest=True, layout="vendor"):
        """An older setup's container in vendor\\profile, with its manifest there."""
        container, tree = core_support.make_profile_vendor(self.work, manifest=False, layout=layout)
        if manifest:
            files = {name: {"size": size, "sha256": sha}
                     for name, (size, sha) in datadir.container_files(container).items()}
            with open(os.path.join(self.work, "vendor", "profile", "manifest.json"), "w", encoding="utf-8") as handle:
                json.dump({"profile": {"files": files}}, handle)
        return container, tree

    def profile(self):
        record = save.snapshot_profile(self.cfg, self.data)
        save.set_active(self.cfg, "profile", record["id"], persist=False)
        return record

    # ------------------------------------------------------------ the container

    def test_missing(self):
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "missing")
        self.assertIn("snapshot of the profile", found["detail"])

    def test_the_active_profile_snapshot(self):
        record = self.profile()
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "ok", found["detail"])
        self.assertEqual(found["snapshot"], record["id"])
        self.assertEqual(found["dir"], os.path.join(record["dir"], PROFILE))
        self.assertEqual((found["name"], found["versions"], found["files"]), (PROFILE, ["v8"], 3))
        self.assertEqual(found["sha256"], record["sha256"])
        self.assertTrue(found["manifest_match"])
        self.assertIsNone(found["container"])

    def test_the_active_profile_snapshot_wins_over_an_older_vendor_copy(self):
        self.legacy()
        record = self.profile()
        self.assertEqual(datadir.find_container(self.cfg)["snapshot"], record["id"])

    def test_a_changed_or_missing_profile_snapshot_is_bad(self):
        record = self.profile()
        write(os.path.join(record["dir"], PROFILE, "v8", "1"), b"changed")
        found = datadir.find_container(self.cfg)
        self.assertEqual((found["state"], found["manifest_match"]), ("bad", False))
        self.assertIn("changed after it was taken", found["detail"])
        self.cfg["profile"] = {"active": "profile-000000000000"}
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "bad")
        self.assertIn("profile-000000000000", found["detail"])

    def test_found_in_the_vendor_layout_and_matching_the_manifest(self):
        container, tree = self.legacy()
        name = os.path.basename(container)
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "ok", found["detail"])
        self.assertEqual(found["dir"], container)
        self.assertEqual(found["name"], name)
        self.assertEqual(found["container"], "saves/%s/%s" % (USER_DIR, name))
        self.assertEqual(found["versions"], ["v8"])
        self.assertEqual(found["files"], 3)
        self.assertEqual(found["sha256"], tree)
        self.assertTrue(found["manifest_match"])
        self.assertIsNone(found["snapshot"])

    def test_unlisted_when_no_manifest_names_it(self):
        self.legacy(manifest=False, layout="flat")
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "unlisted")
        self.assertIsNone(found["container"])

    def test_bad_when_it_differs_from_the_manifest(self):
        container, _ = self.legacy()
        write(os.path.join(container, "v8", "1"), b"changed")
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "bad")
        self.assertIn("v8/1", found["detail"])

    def test_bad_without_a_manifest_file_or_with_two_containers(self):
        container, _ = self.legacy(manifest=False)
        os.remove(os.path.join(container, "v8", "manifest"))
        self.assertEqual(datadir.find_container(self.cfg)["state"], "bad")
        write(os.path.join(container, "v8", "manifest"), b"manifest\n")
        write(os.path.join(self.work, "vendor", "profile", "SettingsProfileSettings~other", "v1", "0"), b"x")
        found = datadir.find_container(self.cfg)
        self.assertEqual(found["state"], "bad")
        self.assertIn("more than one", found["detail"])

    def test_the_public_names_and_their_older_aliases(self):
        self.assertIs(datadir._find_containers, datadir.find_containers)
        self.assertIs(datadir._container_files, datadir.container_files)
        container = os.path.join(self.data, "7952987A", "saves", *USER_DIR.split("/"), PROFILE)
        self.assertEqual(datadir.find_containers(self.data), [container])
        files = datadir.container_files(container)
        self.assertEqual(sorted(files), [PROFILE + "/v8/" + name for name in ("0", "1", "manifest")])
        size, sha = files[PROFILE + "/v8/0"]
        self.assertEqual((size, sha), (os.path.getsize(os.path.join(container, "v8", "0")),
                                       hosts.sha256_file(os.path.join(container, "v8", "0"))))
        # digest() hashes the paths below the container: the same value wherever it lies.
        self.assertEqual(datadir.digest(files), hosts.tree_sha256(container))

    # ------------------------------------------------------------ prepare

    def test_prepare_uses_the_active_snapshots(self):
        slot = self.save()
        profile = self.profile()
        run_dir = self.run_dir()
        result = datadir.prepare(self.cfg, run_dir)
        title = os.path.join(run_dir, "data", "7952987A")
        below = os.path.join(title, "saves", *USER_DIR.split("/"))
        self.assertTrue(os.path.isfile(os.path.join(below, SLOT, "v10", "0")))
        self.assertTrue(os.path.isfile(os.path.join(below, PLAYER, "v7", "manifest")))
        self.assertTrue(os.path.isfile(os.path.join(below, PROFILE, "v8", "manifest")))
        self.assertFalse(os.path.exists(os.path.join(below, "SARC0000~1111111111111111")))
        # The save's hash is taken before the container is added: it equals the snapshot's.
        self.assertEqual(result["save_sha256"], slot["sha256"])
        self.assertEqual(result["save"], {"snapshot": slot["id"], "kind": "own", "title": "Downtown - Day 5"})
        record = result["profile"]
        self.assertTrue(record["in_place"])
        self.assertEqual(record["sha256"], profile["sha256"])
        self.assertEqual(record["container"], "saves/%s/%s" % (USER_DIR, PROFILE))
        self.assertTrue(record["manifest_match"])
        self.assertEqual(record["snapshot"], profile["id"])
        self.assertEqual(list(result), ["save_sha256", "save", "profile", "start"])
        self.assertEqual(result["start"], "save")
        json.dumps(result)

    def test_the_default_start_is_the_save_start(self):
        # No caller names a start yet: a run prepared without one gets what it got before, to the byte.
        slot = self.save()
        self.profile()
        default = os.path.join(self.work, "runs", "default")
        named = os.path.join(self.work, "runs", "named")
        os.makedirs(default)
        os.makedirs(named)
        first = datadir.prepare(self.cfg, default)
        second = datadir.prepare(self.cfg, named, start="save")
        self.assertEqual(first, second)
        self.assertEqual(below(default), below(named))
        self.assertEqual(hosts.tree_sha256(default), hosts.tree_sha256(named))
        self.assertEqual((first["start"], first["save_sha256"]), ("save", slot["sha256"]))
        self.assertEqual(datadir.STARTS, ("save", "new_game"))
        self.assertEqual(datadir.find_container(self.cfg), datadir.find_container(self.cfg, "save"))

    def test_prepare_copies_a_named_save_snapshot_and_leaves_the_active_one(self):
        # A run may name the save snapshot it copies; save.active stays the user's own.
        own = self.save()
        self.profile()
        pin, download = save.constructed_pack(os.path.join(self.work, "pack"))
        imported = save.install_bundled_save(self.cfg, download=download, pin=pin)
        run_dir = self.run_dir()
        result = datadir.prepare(self.cfg, run_dir, save_snapshot=imported["id"])
        self.assertEqual(result["save"]["kind"], "bundled")
        self.assertEqual(result["save"]["snapshot"], imported["id"])
        self.assertEqual(result["save_sha256"], imported["sha256"])
        self.assertNotEqual(result["save_sha256"], own["sha256"])
        self.assertTrue(result["profile"]["in_place"])
        self.assertEqual(self.cfg["save"]["active"], own["id"])
        # An unknown or broken id is refused, never replaced by the active save.
        for wrong in ("bundled-000000000000", "not an id"):
            with self.subTest(wrong=wrong), self.assertRaises(datadir.DataError):
                datadir.prepare(self.cfg, os.path.join(self.work, "runs", "r-" + wrong[:3]), fake=True,
                                save_snapshot=wrong)

    def test_flat_vendor_layout_goes_beside_the_saves_containers(self):
        self.save()
        container, _ = self.legacy(manifest=False, layout="flat")
        profile = datadir.prepare(self.cfg, self.run_dir())["profile"]
        self.assertEqual(profile["container"], "saves/%s/%s" % (USER_DIR, os.path.basename(container)))
        self.assertIsNone(profile["manifest_match"])

    def test_without_a_container_a_run_records_it(self):
        self.save()
        result = datadir.prepare(self.cfg, self.run_dir())
        self.assertFalse(result["profile"]["in_place"])
        self.assertIn("no settings profile is chosen", result["profile"]["reason"])

    def test_missing_save_is_an_error_in_a_real_run_only(self):
        run_dir = self.run_dir()
        with self.assertRaises(datadir.DataError) as caught:
            datadir.prepare(self.cfg, run_dir)
        self.assertIn("no benchmark save is chosen", str(caught.exception))
        result = datadir.prepare(self.cfg, run_dir, fake=True)
        self.assertIsNone(result["save_sha256"])
        self.assertIsNone(result["save"])
        self.assertTrue(os.path.isdir(os.path.join(run_dir, "data", "7952987A", "saves")))
        self.assertEqual(os.listdir(os.path.join(run_dir, "data", "7952987A", "saves")), [])

    def test_a_changed_or_missing_save_snapshot_is_refused(self):
        slot = self.save()
        write(os.path.join(slot["dir"], "7952987A", "saves", *USER_DIR.split("/"), SLOT, "v10", "1"), b"changed")
        with self.assertRaises(datadir.DataError) as caught:
            datadir.prepare(self.cfg, self.run_dir())
        self.assertIn("differs from its record", str(caught.exception))
        self.cfg["save"] = {"active": "own-000000000000"}
        with self.assertRaises(datadir.DataError):
            datadir.prepare(self.cfg, os.path.join(self.work, "runs", "r2"), fake=True)

    # ------------------------------------------------------------ prepare, for a flight that starts a new game

    def test_a_new_game_copies_no_save_though_one_is_active(self):
        slot = self.save()
        profile = self.profile()
        run_dir = self.run_dir()
        result = datadir.prepare(self.cfg, run_dir, start="new_game")
        self.assertEqual((result["start"], result["save"], result["save_sha256"]), ("new_game", None, None))
        self.assertEqual(list(result), ["save_sha256", "save", "profile", "start"])
        # The data folder holds the profile container, at the place it has beside a save, and nothing else:
        # no save slot, no player container, no file of the save snapshot.
        inside = "7952987A/saves/%s/%s" % (USER_DIR, PROFILE)
        folders, files = below(os.path.join(run_dir, "data"))
        self.assertEqual(files, [inside + "/v8/" + name for name in ("0", "1", "manifest")])
        self.assertEqual([name for name in folders if "SARC" in name or "Player" in name], [])
        record = result["profile"]
        self.assertTrue(record["in_place"])
        self.assertEqual(record["container"], "saves/%s/%s" % (USER_DIR, PROFILE))
        self.assertEqual((record["sha256"], record["snapshot"], record["manifest_match"]),
                         (profile["sha256"], profile["id"], True))
        self.assertEqual(datadir.digest(datadir.container_files(os.path.join(run_dir, "data", *inside.split("/")))),
                         profile["sha256"])
        # The user's choice of save is not touched, and the snapshot is as it was.
        self.assertEqual(self.cfg["save"]["active"], slot["id"])
        self.assertEqual(save.tree_sha256(slot["dir"]), slot["sha256"])
        json.dumps(result)

    def test_a_new_game_needs_no_save_in_a_real_run_or_a_fake_one(self):
        for name, fake in (("real", False), ("fake", True)):
            with self.subTest(fake=fake):
                run_dir = os.path.join(self.work, "runs", name)
                os.makedirs(run_dir)
                result = datadir.prepare(self.cfg, run_dir, fake=fake, start="new_game")
                self.assertEqual((result["start"], result["save"], result["save_sha256"]), ("new_game", None, None))
                # No container either: the run records that, and the folder is the bare title folder (the
                # caller writes settings.ini into it). No empty saves folder says "a save was looked for".
                self.assertFalse(result["profile"]["in_place"])
                self.assertIn("no settings profile is chosen", result["profile"]["reason"])
                self.assertEqual(below(os.path.join(run_dir, "data")), (["7952987A"], []))
        # With a container and no save, a real run gets the container at the same place.
        profile = self.profile()
        result = datadir.prepare(self.cfg, self.run_dir(), start="new_game")
        self.assertEqual(result["profile"]["container"], "saves/%s/%s" % (USER_DIR, PROFILE))
        self.assertEqual(result["profile"]["sha256"], profile["sha256"])

    def test_a_new_game_takes_an_older_setups_container_too(self):
        for layout in ("vendor", "flat"):
            with self.subTest(layout=layout):
                shutil.rmtree(os.path.join(self.work, "vendor", "profile"), ignore_errors=True)
                container, tree = self.legacy(manifest=layout == "vendor", layout=layout)
                run_dir = os.path.join(self.work, "runs", layout)
                os.makedirs(run_dir)
                record = datadir.prepare(self.cfg, run_dir, start="new_game")["profile"]
                self.assertEqual(record["container"], "saves/%s/%s" % (USER_DIR, os.path.basename(container)))
                self.assertEqual(record["sha256"], tree)

    def test_a_save_snapshot_cannot_be_named_for_a_new_game(self):
        slot = self.save()
        run_dir = self.run_dir()
        for fake in (False, True):
            with self.assertRaises(datadir.DataError) as caught:
                datadir.prepare(self.cfg, run_dir, fake=fake, save_snapshot=slot["id"], start="new_game")
            self.assertIn("uses no save", str(caught.exception))
            self.assertIn(slot["id"], str(caught.exception))
        with self.assertRaises(ValueError):
            datadir.prepare(self.cfg, run_dir, start="new game")
        with self.assertRaises(ValueError):
            datadir.prepare(self.cfg, run_dir, start=None)
        self.assertEqual(os.listdir(run_dir), [])               # a refusal makes nothing

    def test_a_save_setting_that_cannot_be_read_does_not_cost_a_new_game_its_container(self):
        profile = self.profile()
        self.cfg["save"] = {"active": "own-000000000000"}
        # For a save start the whole answer is bad, and the run is refused.
        self.assertEqual(datadir.find_container(self.cfg)["state"], "bad")
        with self.assertRaises(datadir.DataError):
            datadir.prepare(self.cfg, os.path.join(self.work, "runs", "r-save"), fake=True)
        # A new game does not read the save setting.
        found = datadir.find_container(self.cfg, "new_game")
        self.assertEqual((found["state"], found["snapshot"]), ("ok", profile["id"]))
        result = datadir.prepare(self.cfg, self.run_dir(), start="new_game")
        self.assertTrue(result["profile"]["in_place"])
        # A profile that cannot be read is bad for both starts.
        self.cfg["profile"] = {"active": "profile-000000000000"}
        self.assertEqual(datadir.find_container(self.cfg, "save")["state"], "bad")
        found = datadir.find_container(self.cfg, "new_game")
        self.assertEqual(found["state"], "bad")
        self.assertIn("profile-000000000000", found["detail"])
        self.assertNotIn("own-000000000000", found["detail"])
        result = datadir.prepare(self.cfg, os.path.join(self.work, "runs", "r-bad"), start="new_game")
        self.assertFalse(result["profile"]["in_place"])
        self.assertIn("profile-000000000000", result["profile"]["reason"])

    def test_user_dir(self):
        title = os.path.join(self.work, "t")
        self.assertEqual(datadir.user_dir(title), os.path.join(title, "saves", *USER_DIR.split("/")))
        os.makedirs(os.path.join(title, "saves", "1111", "2222"))
        self.assertEqual(datadir.user_dir(title), os.path.join(title, "saves", "1111", "2222"))


if __name__ == "__main__":
    unittest.main()
