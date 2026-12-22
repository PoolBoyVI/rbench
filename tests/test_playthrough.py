# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""A runner's main save: made from a copy, backed up before each session, restored, never replaced."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest
from unittest import mock

import core_support
from rbench import playthrough

SLOT = os.path.join("7952987A", "saves", "u", "p", "SARC0001~0123456789abcdef", "v1", "manifest")
SETTINGS = os.path.join("7952987A", "settings.ini")


def write(folder, name, text):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read(folder, name):
    with open(os.path.join(folder, name), "r", encoding="utf-8") as handle:
        return handle.read()


class MainSave(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.own = os.path.join(self.work, "mine")
        write(self.own, SLOT, "day 1")
        write(self.own, SETTINGS, "gamma=1")

    def begin(self, runner="alder"):
        return playthrough.begin(self.cfg, runner, {"folder": self.own})

    def test_it_is_a_copy_and_is_never_replaced(self):
        data = self.begin()
        write(data, SLOT, "day 2")
        self.assertEqual(read(self.own, SLOT), "day 1")
        self.assertEqual(read(data, SETTINGS), "gamma=1")
        with self.assertRaises(playthrough.PlaythroughError):
            playthrough.begin(self.cfg, "alder", "new")
        self.assertEqual(read(data, SLOT), "day 2")

    def test_another_runners_save_comes_without_its_settings(self):
        self.begin()
        data = playthrough.begin(self.cfg, "birch", {"runner": "alder"})
        self.assertEqual(read(data, SLOT), "day 1")
        self.assertFalse(os.path.exists(os.path.join(data, SETTINGS)))

    def test_a_source_without_a_save_makes_nothing(self):
        for start in ({"folder": self.work}, {"runner": "birch"}, {"runner": "..\\x"}, "benchmark", None):
            with self.assertRaises(playthrough.PlaythroughError):
                playthrough.begin(self.cfg, "alder", start)
        self.assertFalse(playthrough.exists(self.cfg, "alder"))

    def test_backups_keep_the_last_five_and_skip_what_did_not_change(self):
        data = self.begin()
        self.assertIsNotNone(playthrough.backup(self.cfg, "alder"))
        self.assertIsNone(playthrough.backup(self.cfg, "alder"))
        for day in range(2, 9):
            write(data, SLOT, "day %d" % day)
            self.assertIsNotNone(playthrough.backup(self.cfg, "alder"))
        kept = playthrough.backups(self.cfg, "alder")
        self.assertEqual(len(kept), playthrough.KEEP)
        folder = os.path.join(playthrough.folder_of(self.cfg, "alder"), "backups")
        self.assertEqual(sorted(read(os.path.join(folder, item["id"]), SLOT) for item in kept),
                         ["day %d" % day for day in range(4, 9)])

    def test_a_state_never_takes_two_places(self):
        data = self.begin()
        first = playthrough.backup(self.cfg, "alder")
        write(data, SLOT, "day 2")
        playthrough.restore(self.cfg, "alder", first)       # keeps day 2 and puts day 1 back
        again = playthrough.backup(self.cfg, "alder")       # Play right after the restore
        folder = os.path.join(playthrough.folder_of(self.cfg, "alder"), "backups")
        kept = playthrough.backups(self.cfg, "alder")
        self.assertEqual([read(os.path.join(folder, item["id"]), SLOT) for item in kept], ["day 1", "day 2"])
        self.assertEqual(kept[0]["id"], again)
        # Restoring the state that is there already loses nothing.
        write(data, SLOT, "day 2")
        playthrough.restore(self.cfg, "alder", kept[1]["id"])
        self.assertEqual(read(data, SLOT), "day 2")
        self.assertEqual(sorted(read(os.path.join(folder, item["id"]), SLOT)
                                for item in playthrough.backups(self.cfg, "alder")), ["day 1", "day 2"])

    def test_a_lost_save_does_not_push_the_good_backups_out(self):
        data = self.begin()
        playthrough.backup(self.cfg, "alder")
        os.remove(os.path.join(data, SLOT))
        self.assertIsNone(playthrough.backup(self.cfg, "alder"))
        self.assertEqual(len(playthrough.backups(self.cfg, "alder")), 1)

    def test_restore_brings_save_and_settings_back_and_keeps_what_was_there(self):
        data = self.begin()
        first = playthrough.backup(self.cfg, "alder")
        for day in range(2, 6):                     # the restored one is the oldest of five: the next one drops it
            write(data, SLOT, "day %d" % day)
            playthrough.backup(self.cfg, "alder")
        write(data, SLOT, "broken")
        write(data, SETTINGS, "gamma=9")
        playthrough.restore(self.cfg, "alder", first)
        self.assertEqual((read(data, SLOT), read(data, SETTINGS)), ("day 1", "gamma=1"))
        newest = playthrough.backups(self.cfg, "alder")[0]
        self.assertEqual(newest["why"], "restore")
        self.assertEqual(read(os.path.join(playthrough.folder_of(self.cfg, "alder"), "backups", newest["id"]), SLOT),
                         "broken")
        self.assertEqual(sorted(os.listdir(os.path.join(data, "7952987A"))), ["saves", "settings.ini"])

    def test_a_restore_cut_short_is_put_right(self):
        data = self.begin()
        title = os.path.join(data, "7952987A")
        os.rename(os.path.join(title, "saves"), os.path.join(title, "saves.old"))
        self.assertIsNotNone(playthrough.backup(self.cfg, "alder"))
        self.assertEqual(read(data, SLOT), "day 1")

    def test_a_live_run_refuses_a_change(self):
        from rbench import lock
        with mock.patch.object(lock.RunLock, "acquire", side_effect=lock.LockHeld("x", None)):
            with self.assertRaises(playthrough.PlaythroughError):
                self.begin()
        self.assertFalse(playthrough.exists(self.cfg, "alder"))


class Session(unittest.TestCase):
    def test_no_backup_no_start(self):
        from rbench import runone
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg = core_support.fake_config(work)
        data = playthrough.begin(cfg, "tequila", "new")

        def full(_log):
            raise OSError("disk full")
        with core_support.stub_modules(capture=True, library=core_support.stub_library_module()), \
                mock.patch.object(runone, "spawn_process") as spawn:
            with self.assertRaises(runone.PlayRefused):
                runone.play_once(cfg, "tequila", data_dir=data, before=full)
        spawn.assert_not_called()
        self.assertFalse(core_support.lock_exists(work))


if __name__ == "__main__":
    unittest.main()
