# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import filecmp
import json
import shutil
import struct
import tempfile
import unittest
from unittest import mock

import core_support
from rbench import config, datadir, hosts, save

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE = os.path.join(HERE, "fixtures", "save")
DATA = os.path.join(FIXTURE, "data")
sys.path.insert(0, FIXTURE)
import build_save  # noqa: E402  (tests/fixtures/save/build_save.py)

USER = ("0009000000000001", "00000000-0000-0000-0000-00007952987a")
SLOT = "SARC0001~2222222222222222"
PLAYER = "Player~0123456789abcdef"
PROFILE = "SettingsProfileSettings~abcdefabcdef0123"
# The first 16 hex digits of the constructed snapshots' hashes: they stay the same wherever the data lies.
SLOT_SNAPSHOT_SHA256_PREFIX = "91fa0503d5e907ca"
PROFILE_SHA256_PREFIX = "6efd30668804ac98"


def files_of(folder):
    return sorted(os.path.relpath(os.path.join(base, name), folder).replace("\\", "/")
                  for base, _, names in os.walk(folder) for name in names)


def container_path(data, name):
    return os.path.join(data, "7952987A", "saves", *USER, name)


class Case(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.data = os.path.join(self.work, "user-data")
        shutil.copytree(DATA, self.data)

    def blob(self, name, version, blob="0"):
        return os.path.join(container_path(self.data, name), version, blob)


class FixtureTest(unittest.TestCase):
    def test_committed_folder_is_what_the_builder_writes(self):
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        build_save.build(work)
        self.assertEqual(files_of(work), files_of(DATA))
        for name in files_of(DATA):
            self.assertTrue(filecmp.cmp(os.path.join(work, name), os.path.join(DATA, name), shallow=False), name)

    def test_the_package_writer_writes_the_fixture_layout(self):
        # save.write_container (used by fake mode's stand-ins) writes byte for byte what the fixture builder does.
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        folder = os.path.join(work, "7952987A", *save.CONSTRUCTED_USER)
        for container, version, title, seconds, payload in build_save.CONTAINERS:
            save.write_container(os.path.join(folder, container), version, title, seconds, payload)
        self.assertEqual(files_of(work), files_of(DATA))
        for name in files_of(DATA):
            self.assertTrue(filecmp.cmp(os.path.join(work, name), os.path.join(DATA, name), shallow=False), name)
        self.assertEqual(save.profile_payload(0, 1.0), build_save.profile_payload(0, 1.0))
        self.assertEqual(save.CONSTRUCTED_USER, ("saves",) + USER)
        with self.assertRaises(save.SaveError):
            save.write_container(os.path.join(work, "not-a-container"), "v1", "x", 1793000000, b"")

    def test_payload_keys_are_jenkins_hashes_of_the_names(self):
        expected = {"camera": "$0x25584db6", "accessibility": "$0xcb20b040", "motionBlurStrength": "$0xcb0db478",
                    "display": "$0x17d82a47", "sharpenIntensity": "$0xbfa89537", "versionMajor": "$0x1141d443",
                    "versionMinor": "$0x112b5803"}
        for name, key in expected.items():
            self.assertEqual(save.key_of(name), key, name)
            self.assertEqual(build_save.key(name), key, name)


class SlotTest(Case):
    def test_slots_newest_first_with_the_autosave_marked(self):
        slots = save.list_slots(self.data)
        self.assertEqual([slot["container"] for slot in slots],
                         ["SARC0015~ffffffffffffffff", SLOT, "SARC0000~1111111111111111"])
        self.assertEqual([slot["autosave"] for slot in slots], [True, False, False])
        self.assertEqual(slots[1]["title"], "Downtown - Day 5")
        self.assertEqual(slots[1]["version"], "v10")             # v10 is newer than v2
        self.assertEqual(slots[1]["utc"], "2026-10-27T11:20:00Z")
        self.assertEqual(slots[1]["problems"], [])
        # The 7952987A folder itself may be given too.
        self.assertEqual(len(save.list_slots(os.path.join(self.data, "7952987A"))), 3)

    def test_autosave_by_slot_or_by_title(self):
        self.assertTrue(save.is_autosave("SARC0015", "Coast"))
        self.assertTrue(save.is_autosave("SARC0003", "(Autosave) Coast"))
        self.assertTrue(save.is_autosave("SARC0003", "( Autom. Speichern) Coast"))
        self.assertFalse(save.is_autosave("SARC0003", "Coast (autosave)"))

    def test_a_brand_new_save_gets_a_warning(self):
        # Asked for after the live flights: a save still in the prologue is a poor benchmark start.
        self.assertIsNone(save.new_save_warning("SARC0003", "Gone Fishing"))
        for name, title in (("SARC0015", "Coast"), ("SARC0003", "(Autosave) Prologue"), ("SARC0003", "prologue")):
            warning = save.new_save_warning(name, title)
            self.assertTrue(warning.startswith("Do not use this save"), warning)
            self.assertIn("ready-made save", warning)

    def test_header_title_and_time(self):
        with open(self.blob(SLOT, "v10", "1"), "rb") as handle:
            header = save.read_header(handle.read())
        self.assertEqual(header, {"title": "Downtown - Day 5", "utc": "2026-10-27T11:20:00Z"})
        self.assertEqual(save.read_header(b"\0" * 296), {"title": None, "utc": None})

    def test_a_container_that_is_no_save_is_named(self):
        checks = []
        with open(self.blob(SLOT, "v10"), "r+b") as handle:
            handle.write(b"ZZZZ")
        checks.append(("does not start with ASAV", save.check_container(container_path(self.data, SLOT))))
        with open(self.blob(SLOT, "v10"), "r+b") as handle:
            handle.write(b"ASAV" + struct.pack("<I", 3))
        checks.append(("format version 2", save.check_container(container_path(self.data, SLOT))))
        with open(self.blob(PLAYER, "v7", "manifest"), "wb") as handle:
            handle.write(build_save.manifest_blob("SARC0009"))
        checks.append(("manifest does not name", save.check_container(container_path(self.data, PLAYER))))
        os.remove(self.blob("SARC0000~1111111111111111", "v2", "1"))
        checks.append(("lacks 1", save.check_container(container_path(self.data, "SARC0000~1111111111111111"))))
        os.makedirs(os.path.join(self.work, "SARC0004~4444444444444444"))
        checks.append(("no version folder", save.check_container(os.path.join(self.work,
                                                                              "SARC0004~4444444444444444"))))
        checks.append(("not a container folder", save.check_container(os.path.join(self.work, "SARC0004"))))
        for text, info in checks:
            self.assertTrue(any(text in problem for problem in info["problems"]), (text, info["problems"]))


class SaveSnapshotTest(Case):
    def test_snapshot_keeps_the_slot_and_the_player_newest_versions(self):
        before = hosts.tree_sha256(self.data)
        record = save.snapshot_save(self.cfg, self.data, SLOT)
        self.assertEqual(hosts.tree_sha256(self.data), before)           # the source is only read
        self.assertEqual(record["kind"], "own")
        self.assertEqual(record["title"], "Downtown - Day 5")
        self.assertFalse(record["autosave"])
        self.assertEqual(record["slot"], {"container": SLOT, "version": "v10"})
        self.assertEqual(record["player"], {"container": PLAYER, "version": "v7"})
        self.assertEqual(record["id"], "own-" + record["sha256"][:12])
        folder = os.path.join(self.work, "snapshots", "saves", record["id"])
        self.assertEqual(record["dir"], folder)
        below = "7952987A/saves/%s/%s/" % USER
        self.assertEqual(files_of(folder), sorted(
            [below + SLOT + "/v10/" + name for name in ("0", "1", "manifest")]
            + [below + PLAYER + "/v7/" + name for name in ("0", "1", "manifest")] + ["snapshot.json"]))
        self.assertEqual(save.load_snapshot(self.cfg, "save", record["id"])["sha256"], record["sha256"])
        self.assertEqual(save.verify_snapshot(record), [])

    def test_the_tree_hash_is_stable(self):
        first = save.snapshot_save(self.cfg, self.data, SLOT)
        self.assertEqual(first["sha256"][:16], SLOT_SNAPSHOT_SHA256_PREFIX)
        self.assertEqual(first["sha256"], save.tree_sha256(first["dir"]))
        # The same slot from another folder, into another data root: the same hash and id.
        other_work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, other_work)
        other_data = os.path.join(other_work, "elsewhere", "data")
        shutil.copytree(DATA, other_data)
        second = save.snapshot_save(core_support.fake_config(other_work), other_data, SLOT.upper())
        self.assertEqual((second["id"], second["sha256"]), (first["id"], first["sha256"]))
        # Taking it again keeps the one snapshot.
        again = save.snapshot_save(self.cfg, self.data, SLOT)
        self.assertEqual(again["id"], first["id"])
        self.assertEqual(os.listdir(os.path.join(self.work, "snapshots", "saves")), [first["id"]])

    def test_a_tree_without_asav_is_refused(self):
        with open(self.blob(SLOT, "v10"), "r+b") as handle:
            handle.write(b"JUNK")
        with self.assertRaises(save.SaveError) as caught:
            save.snapshot_save(self.cfg, self.data, SLOT)
        self.assertIn("ASAV", str(caught.exception))
        saves = os.path.join(self.work, "snapshots", "saves")
        self.assertFalse(os.path.isdir(saves) and os.listdir(saves))
        self.assertTrue(any("ASAV" in text for text in save.check_save_tree(self.data, "hawthorn-bundled")))

    def test_other_refusals(self):
        with self.assertRaises(save.SaveError):
            save.snapshot_save(self.cfg, self.data, "SARC0007~7777777777777777")     # no such slot
        with self.assertRaises(save.SaveError):
            save.snapshot_save(self.cfg, self.data, PROFILE)                          # not a slot
        shutil.rmtree(container_path(self.data, PLAYER))
        with self.assertRaises(save.SaveError) as caught:
            save.snapshot_save(self.cfg, self.data, SLOT)
        self.assertIn("Player~", str(caught.exception))

    def test_a_changed_snapshot_is_found(self):
        record = save.snapshot_save(self.cfg, self.data, SLOT)
        with open(os.path.join(record["dir"], "7952987A", "saves", *USER, SLOT, "v10", "0"), "ab") as handle:
            handle.write(b"!")
        self.assertTrue(save.verify_snapshot(record))

    def test_hawthorn_bundled_save_keeps_every_container_and_hashes_like_hawthorn(self):
        bundled = os.path.join(self.work, "hawthorn", "native", "benchmark", "virage", "save")
        shutil.copytree(os.path.join(DATA, "7952987A"), os.path.join(bundled, "7952987A"))
        shutil.rmtree(os.path.join(bundled, "7952987A", "saves", *USER, PROFILE))
        before = hosts.tree_sha256(bundled)
        record = save.import_hawthorn_save(self.cfg, {"bundled_save": bundled, "version": "9.9.9"})
        self.assertEqual(record["kind"], "hawthorn-bundled")
        self.assertEqual(record["sha256"], before)                   # SAVE_HASH_METHOD over the bundled folder
        try:
            from rbench import hawthorn
        except ImportError:
            hawthorn = None
        if hawthorn is not None and hasattr(hawthorn, "_tree_sha256"):
            self.assertEqual(record["sha256"], hawthorn._tree_sha256(bundled))
        self.assertTrue(record["id"].startswith("hawthorn-"))
        self.assertEqual(record["title"], "Downtown - Day 5")        # the newest manual slot names it
        self.assertEqual(len(record["slots"]), 3)
        self.assertEqual(hosts.tree_sha256(bundled), before)
        self.assertEqual(save.verify_snapshot(save.load_snapshot(self.cfg, "save", record["id"])), [])

    def test_hawthorn_import_refusals(self):
        with self.assertRaises(save.SaveError):
            save.import_hawthorn_save(self.cfg, {"bundled_save": None})
        with self.assertRaises(save.SaveError):
            save.import_hawthorn_save(self.cfg, {"bundled_save": os.path.join(self.work, "nothing")})
        with open(os.path.join(self.data, "settings.ini"), "w", encoding="utf-8") as handle:
            handle.write("[x]\n")
        with self.assertRaises(save.SaveError) as caught:
            save.import_hawthorn_save(self.cfg, {"bundled_save": self.data})
        self.assertIn("settings.ini", str(caught.exception))


class ProfileTest(Case):
    def test_profile_snapshot_records_version_and_the_two_values(self):
        record = save.snapshot_profile(self.cfg, self.data)
        self.assertEqual(record["version"], "v8")
        self.assertEqual(record["format"], "6.0")
        self.assertEqual(record["motion_blur"], 0)
        self.assertEqual(record["sharpen"], 1.0)
        self.assertEqual(record["container"], PROFILE)
        container = save.snapshot_container(record)
        self.assertEqual(record["sha256"], datadir.digest(datadir.container_files(container)))
        self.assertEqual(record["sha256"][:16], PROFILE_SHA256_PREFIX)
        self.assertEqual(record["id"], "profile-" + record["sha256"][:12])
        self.assertEqual(files_of(record["dir"]), sorted(
            ["profile.json"] + [PROFILE + "/v8/" + name for name in ("0", "1", "manifest")]))
        with open(os.path.join(record["dir"], "profile.json"), "r", encoding="utf-8") as handle:
            stored = json.load(handle)
        self.assertEqual((stored["motion_blur"], stored["sharpen"], stored["version"]), (0, 1.0, "v8"))
        # The container's own folder may be named too.
        self.assertEqual(save.snapshot_profile(self.cfg, container_path(self.data, PROFILE))["id"], record["id"])

    def test_other_values_and_the_newest_version(self):
        folder = os.path.join(self.data, "7952987A", "saves", *USER)
        build_save.write_container(folder, PROFILE, "v12", "Settings", 1793300000,
                                   build_save.profile_payload(7, 0.35))
        profile = save.read_profile(container_path(self.data, PROFILE))
        self.assertEqual((profile["version"], profile["motion_blur"], profile["sharpen"]), ("v12", 7, 0.35))
        record = save.snapshot_profile(self.cfg, self.data)
        self.assertEqual(record["version"], "v12")
        self.assertEqual(os.listdir(os.path.join(record["dir"], PROFILE)), ["v12"])

    def test_a_profile_without_the_values_is_refused(self):
        folder = os.path.join(self.data, "7952987A", "saves", *USER)
        payload = json.dumps({build_save.key("root"): {build_save.key("versionMajor"): 6}}).encode("utf-8")
        build_save.write_container(folder, PROFILE, "v9", "Settings", 1793300000, payload)
        problems = save.read_profile(container_path(self.data, PROFILE))["problems"]
        self.assertTrue(any("motionBlurStrength" in text for text in problems), problems)
        with self.assertRaises(save.SaveError):
            save.snapshot_profile(self.cfg, self.data)
        shutil.rmtree(container_path(self.data, PROFILE))
        with self.assertRaises(save.SaveError) as caught:
            save.snapshot_profile(self.cfg, self.data)
        self.assertIn("Play once", str(caught.exception))
        self.assertIn("not a settings profile", " ".join(save.read_profile(container_path(self.data, SLOT))
                                                         ["problems"]))


class ActiveTest(Case):
    def test_nothing_active(self):
        self.assertEqual(save.active(self.cfg), {"save": None, "profile": None})
        self.assertEqual(save.list_snapshots(self.cfg, "save"), [])

    def test_set_and_read_the_active_snapshots(self):
        slot = save.snapshot_save(self.cfg, self.data, SLOT)
        profile = save.snapshot_profile(self.cfg, self.data)
        self.assertFalse(save.set_active(self.cfg, "save", slot["id"]))          # no settings file behind cfg
        save.set_active(self.cfg, "profile", profile["id"], persist=False)
        current = save.active(self.cfg)
        self.assertEqual(current["save"]["id"], slot["id"])
        self.assertEqual(current["save"]["dir"], slot["dir"])
        self.assertEqual(current["profile"]["motion_blur"], 0)
        self.assertEqual([record["id"] for record in save.list_snapshots(self.cfg, "profile")], [profile["id"]])
        save.set_active(self.cfg, "save", None)
        self.assertIsNone(save.active(self.cfg)["save"])

    def test_persisted_through_the_settings_file_when_cfg_has_one(self):
        slot = save.snapshot_save(self.cfg, self.data, SLOT)
        calls = []
        self.cfg["_settings_path"] = os.path.join(self.work, "settings.json")
        with mock.patch.object(config, "save_cfg_settings", lambda cfg, partial: calls.append(partial),
                               create=True):
            self.assertTrue(save.set_active(self.cfg, "save", slot["id"]))
        self.assertEqual(calls, [{"save": {"active": slot["id"]}}])

    def test_a_missing_active_snapshot_is_an_error(self):
        self.cfg["save"] = {"active": "own-000000000000"}
        with self.assertRaises(save.SaveError):
            save.active(self.cfg)
        with self.assertRaises(save.SaveError):
            save.set_active(self.cfg, "profile", "profile-000000000000")
        with self.assertRaises(save.SaveError):
            save.load_snapshot(self.cfg, "save", "..\\elsewhere")


class DataFolderTest(Case):
    def test_folders_from_the_configuration_beside_the_exe_play_and_defaults(self):
        def data_folder(*parts):
            folder = os.path.join(self.work, *parts)
            shutil.copytree(DATA, folder)
            return folder

        configured = data_folder("birch-data")
        beside = data_folder("build", "alder", "data")
        play = data_folder("snapshots", "play", "p1", "data")
        with open(os.path.join(self.work, "snapshots", "play", "p1", "play.json"), "w", encoding="utf-8") as handle:
            json.dump({"runner": "spruce"}, handle)
        default = data_folder("local", "spruce", "data")
        os.makedirs(os.path.join(self.work, "local", "birch", "data"))              # no 7952987A: not listed
        self.cfg["runners"] = {"birch": {"exe": os.path.join(self.work, "k", "birch.exe"), "data_dir": configured},
                               "alder": {"exe": os.path.join(self.work, "build", "alder", "alder.exe")}}
        found = save.find_data_folders(self.cfg, environ={"LOCALAPPDATA": os.path.join(self.work, "local")})
        self.assertEqual([(entry["path"], entry["runner"], entry["source"]) for entry in found], [
            (configured, "birch", "configured"), (play, "spruce", "play"), (beside, "alder", "beside-exe"),
            (default, "spruce", "default")])
        # The same folder named twice is listed once.
        self.cfg["profile_container"] = container_path(configured, PROFILE)
        self.assertEqual(len(save.find_data_folders(self.cfg, environ={})), 3)
        profiles = save.find_profile_containers(self.cfg, environ={})
        self.assertEqual([item["data_folder"] for item in profiles][:1], [configured])
        self.assertEqual({item["version"] for item in profiles}, {"v8"})


class ReadyMadeSave(unittest.TestCase):
    """The ready-made save: a pinned download, checked and kept as a snapshot of kind "bundled". The pack here is
    constructed (save.constructed_pack); nothing is fetched."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-ready-save-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cfg = {"work_dir": os.path.join(self.root, "data"), "fake": False}
        os.makedirs(self.cfg["work_dir"])
        self.pin, self.download = save.constructed_pack(os.path.join(self.root, "pack"))

    def test_downloaded_checked_and_kept(self):
        seen = []
        record = save.install_bundled_save(self.cfg, progress=lambda **fields: seen.append(fields),
                                           download=self.download, pin=self.pin)
        self.assertEqual((record["kind"], record["title"], record["autosave"]),
                         ("bundled", "Ready-made - Open World", False))
        self.assertEqual(record["sha256"], self.pin["tree_sha256"])
        self.assertEqual(record["id"], "bundled-" + self.pin["tree_sha256"][:12])
        self.assertEqual(record["source"], {"kind": "bundled", "version": 0, "url": self.pin["url"]})
        self.assertEqual(save.verify_snapshot(save.load_snapshot(self.cfg, "save", record["id"])), [])
        self.assertEqual(save.check_save_tree(record["dir"], "own"), [])
        self.assertTrue(seen, "the download reports its progress")
        # Nothing of the download stays behind, and a second request keeps the same snapshot.
        saves = os.path.join(save.snapshots_dir(self.cfg), "saves")
        self.assertEqual(os.listdir(saves), [record["id"]])
        again = save.install_bundled_save(self.cfg, download=self.download, pin=self.pin)
        self.assertEqual(again["id"], record["id"])
        status = save.bundled_status(self.cfg, {"benchmark_save": self.pin})
        self.assertEqual((status["available"], status["installed"], status["title"]),
                         (True, record["id"], "Ready-made - Open World"))

    def test_a_pack_that_is_not_the_pinned_one_is_refused(self):
        saves = os.path.join(save.snapshots_dir(self.cfg), "saves")
        with self.assertRaises(save.SaveError) as caught:
            save.install_bundled_save(self.cfg, download=self.download, pin=dict(self.pin, tree_sha256="0" * 64))
        self.assertIn("not the one this rbench pins", str(caught.exception))
        with self.assertRaises(save.SaveError) as caught:
            save.install_bundled_save(self.cfg, download=self.download, pin=dict(self.pin, sha256="1" * 64))
        self.assertIn("does not match its pin", str(caught.exception))

        def failing(*arguments, **options):
            raise OSError("no network")

        with self.assertRaises(save.SaveError) as caught:
            save.install_bundled_save(self.cfg, download=failing, pin=self.pin)
        self.assertIn("could not be downloaded", str(caught.exception))
        self.assertEqual(os.listdir(saves), [], "nothing is kept of a refused pack")

    def test_only_the_files_of_a_save_are_unpacked(self):
        import zipfile
        for name in ("../outside.txt", "7952987A/saves/u/s/SARC0000~0c0c0c0c0c0c0c0c/v1/extra.exe",
                     "7952987A/storage/settings/settings.xml", "notes.txt"):
            with self.subTest(member=name):
                bad = os.path.join(self.root, "bad.zip")
                with zipfile.ZipFile(bad, "w") as archive:
                    archive.writestr(name, b"x")
                target = os.path.join(self.root, "target-%d" % len(os.listdir(self.root)))
                with self.assertRaises(save.SaveError) as caught:
                    save.unpack_bundled_save(bad, target, "0" * 64)
                self.assertIn("no file of a save", str(caught.exception))
                self.assertFalse(os.path.exists(os.path.join(self.root, "outside.txt")))
        empty = os.path.join(self.root, "empty.zip")
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr(save.BUNDLED_MANIFEST, b"{}")
        with self.assertRaises(save.SaveError):
            save.unpack_bundled_save(empty, os.path.join(self.root, "target-empty"), "0" * 64)
        with self.assertRaises(save.SaveError):
            save.unpack_bundled_save(os.path.join(self.root, "missing.zip"), os.path.join(self.root, "t"), "0" * 64)

    def test_the_pin_of_this_build(self):
        # packaging/pins.json names the save by an address at one commit, with the zip's and the tree's hash.
        pin = save.bundled_pin()
        self.assertIsNotNone(pin, "this build offers a ready-made save")
        self.assertRegex(pin["url"], r"^https://github\.com/[\w.-]+/[\w.-]+/raw/[0-9a-f]{40}/benchmark-save-\d+\.zip$")
        for key in ("sha256", "tree_sha256"):
            self.assertRegex(pin[key], r"^[0-9a-f]{64}$")
        self.assertIsInstance(pin["bytes"], int)
        self.assertIsNone(save.bundled_pin({"benchmark_save": {"url": "https://github.com/o/r/raw/0/x.zip"}}))
        self.assertIsNone(save.bundled_pin({"benchmark_save": dict(pin, url="http://elsewhere.example/x.zip")}))
        self.assertIsNone(save.bundled_pin({}))
        self.assertFalse(save.bundled_status(self.cfg, {})["available"])
        self.assertIn("bundled", save.KINDS)


if __name__ == "__main__":
    unittest.main()
