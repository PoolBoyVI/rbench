# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The saves of the Play button: the main save all runners share, with each runner's own settings beside it for as long
as it plays, and a runner's own save. Made from a copy, backed up before each session, restored, never lost."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import errno
import json
import shutil
import unittest
from unittest import mock

import core_support
from rbench import lock, mysettings, playthrough, save

MAIN = playthrough.MAIN
SLOT = os.path.join("7952987A", "saves", "u", "p", "SARC0001~0123456789abcdef", "v1", "manifest")
SETTINGS = os.path.join("7952987A", "settings.ini")
STORAGE = os.path.join("7952987A", "storage", "settings", "settings.xml")


def setUpModule():
    """No test here looks for saves in this PC's own folders (test_savefinder.py has folders of its own for that)."""
    patcher = mock.patch.dict(os.environ, {"LOCALAPPDATA": "", "APPDATA": ""})
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def write(folder, name, text):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def read(folder, name):
    with open(os.path.join(folder, name), "r", encoding="utf-8") as handle:
        return handle.read()


class OwnSave(unittest.TestCase):
    """A runner's own save, as every runner had one before there was a main save for all."""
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
        with self.assertRaises(playthrough.PlaythroughError):
            playthrough.begin(self.cfg, "alder", "new")
        self.assertEqual(read(data, SLOT), "day 2")

    def test_a_save_comes_with_the_games_other_files_and_without_a_runners_settings(self):
        write(self.own, STORAGE, "the game's")
        write(self.own, os.path.join("7952987A", "temp", "x"), "scratch")
        write(playthrough.data_dir(self.cfg, "birch"), SETTINGS, "birch's")
        write(self.begin(), SETTINGS, "alder's")
        data = playthrough.begin(self.cfg, "birch", {"runner": "alder"})
        self.assertEqual((read(data, SLOT), read(data, STORAGE), read(data, SETTINGS)),
                         ("day 1", "the game's", "birch's"))
        self.assertEqual(os.listdir(os.path.join(playthrough.folder_of(self.cfg, "alder"), "data", "7952987A")).count(
            "temp"), 0)

    def test_settings_alone_are_no_save(self):
        write(playthrough.data_dir(self.cfg, "alder"), SETTINGS, "gamma=1")
        self.assertFalse(playthrough.exists(self.cfg, "alder"))
        playthrough.begin(self.cfg, "alder", "new")                  # nothing is saved in it yet, and it is there
        self.assertTrue(playthrough.exists(self.cfg, "alder"))
        self.assertEqual(read(playthrough.data_dir(self.cfg, "alder"), SETTINGS), "gamma=1")

    def test_a_save_whose_files_were_lost_is_still_there_with_its_backups(self):
        # Of an older rbench, which left no session.json and could lose the files in a session.
        data = self.begin()
        first = playthrough.backup(self.cfg, "alder")
        os.remove(os.path.join(playthrough.folder_of(self.cfg, "alder"), "session.json"))
        shutil.rmtree(os.path.join(data, "7952987A", "saves"))
        for name in ("no folder", "an empty folder"):
            with self.subTest(name=name):
                found = playthrough.status(self.cfg, "alder")
                self.assertEqual((found["choice"], found["own"]["newest"]), ("own", None))
                self.assertEqual([item["id"] for item in found["own"]["backups"]], [first])
            os.makedirs(os.path.join(data, "7952987A", "saves"), exist_ok=True)
        with self.assertRaises(playthrough.PlaythroughError):        # a new save would push the good copies out
            playthrough.begin(self.cfg, "alder", "new")
        playthrough.restore(self.cfg, "alder", first)
        self.assertEqual(read(data, SLOT), "day 1")

    def test_a_save_that_could_not_be_made_whole_is_none_and_the_next_try_makes_it(self):
        write(self.own, STORAGE, "the game's")
        data = playthrough.data_dir(self.cfg, "alder")
        for fails in (1, 2):
            real, left = os.rename, [fails]

            def rename(source, target):
                left[0] -= 1
                if left[0] == 0:
                    raise PermissionError(errno.EACCES, "in use", source)
                real(source, target)

            with self.subTest(fails=fails), mock.patch("os.rename", rename):
                with self.assertRaises(playthrough.PlaythroughError):
                    self.begin()
                self.assertFalse(playthrough.exists(self.cfg, "alder"))
        self.begin()
        self.assertEqual((read(data, SLOT), read(data, STORAGE)), ("day 1", "the game's"))

    def test_a_save_does_not_get_the_files_of_a_game_that_was_never_saved(self):
        for start in ("new", {"folder": self.own}):
            with self.subTest(start=start):
                data = playthrough.data_dir(self.cfg, "alder")
                core_support.remove_dir(playthrough.folder_of(self.cfg, "alder"))
                write(data, STORAGE, "of the game before")
                write(data, SETTINGS, "gamma=3")
                playthrough.begin(self.cfg, "alder", start)
                self.assertFalse(os.path.exists(os.path.join(data, STORAGE)))
                self.assertEqual(read(data, SETTINGS), "gamma=3")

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
        write(data, SETTINGS, "gamma=1")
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
        kept = os.path.join(playthrough.folder_of(self.cfg, "alder"), "backups", newest["id"])
        self.assertEqual((read(kept, SLOT), read(kept, SETTINGS)), ("broken", "gamma=9"))
        self.assertEqual(sorted(os.listdir(os.path.join(data, "7952987A"))), ["saves", "settings.ini"])

    def test_a_restore_cut_short_is_put_right(self):
        data = self.begin()
        title = os.path.join(data, "7952987A")
        os.rename(os.path.join(title, "saves"), os.path.join(title, "saves.old"))
        self.assertIsNotNone(playthrough.backup(self.cfg, "alder"))
        self.assertEqual(read(data, SLOT), "day 1")

    def test_a_live_run_refuses_a_change(self):
        with mock.patch.object(lock.RunLock, "acquire", side_effect=lock.LockHeld("x", None)):
            with self.assertRaises(playthrough.PlaythroughError):
                self.begin()
        self.assertFalse(playthrough.exists(self.cfg, "alder"))


class Cut(BaseException):
    """rbench or the PC ends here."""


class Shared(unittest.TestCase):
    """The main save: one for all runners."""

    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.fresh()

    def fresh(self):
        """alder and birch with settings of their own, and a save in a folder."""
        self.work = os.path.join(self.root, "w%d" % len(os.listdir(self.root)))
        os.makedirs(self.work)
        self.cfg = core_support.fake_config(self.work)
        self.mine = os.path.join(self.work, "mine")
        write(self.mine, SLOT, "day 1")
        write(self.mine, STORAGE, "the game's")
        write(self.mine, SETTINGS, "of a program rbench does not know")
        write(self.mine, os.path.join("7952987A", "temp", "x"), "scratch")
        for runner in ("alder", "birch"):
            write(self.own(runner), SETTINGS, "%s 1" % runner)
            write(self.own(runner), os.path.join("7952987A", "temp", runner), runner)

    def own(self, runner):
        return playthrough.data_dir(self.cfg, runner)

    def main(self):
        return playthrough.data_dir(self.cfg, MAIN)

    def play(self, runner, change=None, who=MAIN):
        """One session; change(data folder) is what happens in the game. Returns what the runner found there."""
        playthrough.before_session(self.cfg, who, runner, lambda text: None)
        data = playthrough.data_dir(self.cfg, who)
        there = {os.path.relpath(os.path.join(base, name), os.path.join(data, "7952987A")).replace(os.sep, "/")
                 for base, _dirs, names in os.walk(data) for name in names if "SARC" not in base}
        settings = read(data, SETTINGS) if "settings.ini" in there else None
        if change:
            change(data)
        playthrough.after_session(self.cfg, lambda text: None)
        return settings, there

    def test_every_runner_goes_on_with_the_save_and_with_its_own_settings(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        self.assertEqual(sorted(os.listdir(os.path.join(self.main(), "7952987A"))), ["saves", "storage"])

        def in_game(data):
            write(data, SLOT, "day 2")
            write(data, SETTINGS, "alder 2")                          # changed in the runner's menu
            write(data, os.path.join("7952987A", "crashes.log"), "alder's")

        found = self.play("alder", in_game)
        self.assertEqual(found, ("alder 1", {"settings.ini", "temp/alder", "storage/settings/settings.xml"}))
        self.assertEqual(sorted(os.listdir(os.path.join(self.main(), "7952987A"))), ["saves", "storage"])
        self.assertEqual(read(self.own("alder"), SETTINGS), "alder 2")
        found = self.play("birch", lambda data: self.assertEqual(read(data, SLOT), "day 2"))
        self.assertEqual(found, ("birch 1", {"settings.ini", "temp/birch", "storage/settings/settings.xml"}))
        self.assertEqual(self.play("spruce", lambda data: write(data, SETTINGS, "spruce 1"))[0], None)
        self.assertEqual([read(self.own(name), SETTINGS) for name in ("alder", "birch", "spruce")],
                         ["alder 2", "birch 1", "spruce 1"])
        self.assertEqual(read(self.mine, SLOT), "day 1")
        self.assertEqual(playthrough.status(self.cfg, "alder")["main"]["runner"], "spruce")

    def test_a_cut_at_any_moment_loses_no_settings_and_mixes_none(self):
        real, left = os.replace, [0]

        def replace(source, target):
            left[0] -= 1
            if left[0] < 0:
                raise Cut()
            real(source, target)

        cuts = 0
        for moment in range(100):
            self.fresh()
            playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
            left[0], cut = moment, False
            with mock.patch("os.replace", replace):
                try:
                    self.play("alder", lambda data: write(data, SETTINGS, "alder 2"))
                except Cut:
                    cut = True
            cuts += cut
            with self.subTest(moment=moment):
                self.assertIn(read(os.path.dirname(os.path.dirname(mysettings.settings_file(self.cfg, "alder"))),
                                   SETTINGS), ("alder 1", "alder 2"), "found also while it lies beside the save")
                found = self.play("birch")
                self.assertEqual(found, ("birch 1", {"settings.ini", "temp/birch", "storage/settings/settings.xml"}))
                self.assertIn(read(self.own("alder"), SETTINGS), ("alder 1", "alder 2") if cut else ("alder 2",))
                self.assertEqual(read(self.own("alder"), os.path.join("7952987A", "temp", "alder")), "alder")
                self.assertEqual(read(self.own("birch"), SETTINGS), "birch 1")
                self.assertEqual(read(self.main(), SLOT), "day 1")
            if not cut:
                break
        self.assertGreater(cuts, 5)

    def test_a_cut_session_is_put_right_by_whatever_touches_a_save_next(self):
        def back():
            playthrough.restore(self.cfg, MAIN, playthrough.backups(self.cfg, MAIN)[0]["id"])

        for name, touch in (("its own save", lambda: self.play("alder", who="alder")), ("a restore", back),
                            ("a new save", lambda: playthrough.begin(self.cfg, MAIN, "new"))):
            with self.subTest(name=name):
                self.fresh()
                playthrough.begin(self.cfg, "alder", "new")
                playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
                with mock.patch.object(playthrough, "after_session", side_effect=Cut()), self.assertRaises(Cut):
                    self.play("alder")
                self.assertFalse(os.path.exists(os.path.join(self.own("alder"), SETTINGS)))
                touch()
                self.assertEqual(read(self.own("alder"), SETTINGS), "alder 1")

    def test_settings_of_nobody_known_reach_no_runner(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        write(self.main(), SETTINGS, "whose?")
        self.assertEqual(self.play("birch")[0], "birch 1")
        apart = os.path.join(playthrough.folder_of(self.cfg, MAIN), "apart")
        self.assertEqual(read(os.path.join(apart, os.listdir(apart)[0]), SETTINGS), "whose?")
        write(self.main(), SETTINGS, "whose?")
        said = []
        playthrough.before_session(self.cfg, MAIN, "birch", said.append)
        self.assertIn(os.path.join(apart, sorted(os.listdir(apart))[1]), said[0], "the user is told where they are")

    def test_a_record_that_windows_does_not_give_out_now_is_not_taken_for_none(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        with mock.patch.object(playthrough, "after_session", side_effect=Cut()), self.assertRaises(Cut):
            self.play("alder")

        def denied(path, *more, **words):
            if path.endswith("session.json"):
                raise PermissionError(13, "in use", path)
            return open(path, *more, **words)

        with mock.patch.object(playthrough, "open", denied, create=True), self.assertRaises(OSError):
            self.play("birch")
        self.assertEqual(self.play("birch")[0], "birch 1")
        self.assertEqual(read(self.own("alder"), SETTINGS), "alder 1")

    def test_what_cannot_be_put_back_after_a_session_costs_nothing_but_a_word(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        said = []
        playthrough.before_session(self.cfg, MAIN, "alder", said.append)
        with mock.patch.object(playthrough, "_move_others", side_effect=OSError("in use")):
            playthrough.after_session(self.cfg, said.append)
            self.assertIn("in use", said[-1])
            with self.assertRaises(OSError):                          # and while they are there nobody else plays
                playthrough.before_session(self.cfg, MAIN, "birch", said.append)
            with self.assertRaises(playthrough.PlaythroughError):
                playthrough.begin(self.cfg, MAIN, "new")
        self.assertFalse(core_support.lock_exists(self.work))
        self.assertEqual(self.play("birch")[0], "birch 1")

    def test_a_play_that_was_to_get_another_save_does_not_start(self):
        # Another rbench window made another save the main save after this one had looked where it lies.
        looked = playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        playthrough.begin(self.cfg, MAIN, "new")
        with self.assertRaises(OSError):
            playthrough.before_session(self.cfg, MAIN, "alder", lambda text: None, looked)
        self.assertEqual(read(self.own("alder"), SETTINGS), "alder 1")
        playthrough.before_session(self.cfg, MAIN, "alder", lambda text: None, self.main())
        self.assertEqual(read(self.main(), SETTINGS), "alder 1")

    def test_a_restore_that_ends_at_any_moment_leaves_the_save_whole(self):
        # What the game keeps is of one state, and settings.ini is never empty.
        old, new = ("day 1", "the game's", "alder 1"), ("day 2", "later", "alder 2")
        now = lambda: tuple(read(self.own("alder"), name) for name in (SLOT, STORAGE, SETTINGS))
        real, seen = {name: getattr(os, name) for name in ("rename", "replace")}, set()
        for error in (Cut(), OSError(errno.EIO, "broken")):
            for moment in range(40):
                self.fresh()
                playthrough.begin(self.cfg, "alder", {"folder": self.mine})
                first = playthrough.backup(self.cfg, "alder")
                for name, text in zip((SLOT, STORAGE, SETTINGS), new):
                    write(self.own("alder"), name, text)
                left = [moment]

                def step(name):
                    def go(source, target):
                        left[0] -= 1
                        if left[0] == -1 or left[0] < 0 and isinstance(error, Cut):
                            raise error
                        real[name](source, target)
                    return go

                with self.subTest(error=type(error).__name__, moment=moment), \
                        mock.patch("os.rename", step("rename")), mock.patch("os.replace", step("replace")):
                    try:
                        playthrough.restore(self.cfg, "alder", first)
                    except (Cut, playthrough.PlaythroughError):
                        pass
                self.play("alder", who="alder")
                found = now()
                self.assertIn(found[:2], (old[:2], new[:2]), moment)
                self.assertIn(found[2], (old[2], new[2]), moment)
                seen.add(found[:2])
                if left[0] >= 0:
                    self.assertEqual(found, old)
                    break
            self.assertGreater(moment, 5)
        self.assertEqual(seen, {old[:2], new[:2]})

    def test_a_copy_that_fails_leaves_nothing_that_fills_the_disk(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        folder = playthrough.folder_of(self.cfg, MAIN)
        self.play("alder", lambda data: write(data, SLOT, "day 2"))
        first = playthrough.backups(self.cfg, MAIN)[0]["id"]
        before = sorted(os.path.join(base, name) for base, _dirs, names in os.walk(self.work) for name in names)
        real, left = shutil.copyfile, []

        def full(source, target):
            if left:                                                  # one file was copied, and there is no more room
                raise OSError(errno.ENOSPC, "no space left", target)
            left.append(target)
            real(source, target)

        def play():
            with self.assertRaises(OSError):
                self.play("alder")
            playthrough.after_session(self.cfg, lambda text: None)
            raise playthrough.PlaythroughError("refused", "it did not start")

        for name, change in (("a new one", lambda: playthrough.begin(self.cfg, MAIN, {"folder": self.mine})),
                             ("a backup", play), ("a restore", lambda: playthrough.restore(self.cfg, MAIN, first))):
            with self.subTest(name=name), mock.patch.object(shutil, "copyfile", full):
                write(self.main(), SLOT, name)
                left.clear()
                with self.assertRaises(playthrough.PlaythroughError):
                    change()
            self.assertEqual(sorted(os.path.join(base, name) for base, _dirs, names in os.walk(self.work)
                                    for name in names), before)
            self.assertEqual([entry for entry in os.listdir(os.path.dirname(folder)) if entry == "new"], [])

    def test_another_save_leaves_the_one_before_whole_and_it_can_come_back(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        first = playthrough.main_id(self.cfg)
        self.play("alder", lambda data: write(data, SLOT, "day 2"))
        self.play("birch", lambda data: write(data, SLOT, "day 3"))
        playthrough.begin(self.cfg, MAIN, "new")
        self.assertNotEqual(playthrough.main_id(self.cfg), first)
        self.assertFalse(os.path.exists(os.path.join(self.main(), SLOT)))
        self.assertEqual(playthrough.backups(self.cfg, MAIN), [])
        found = playthrough.status(self.cfg, "alder")
        self.assertEqual([(item["id"], item["runner"]) for item in found["sources"]["earlier"]], [(first, "birch")])
        playthrough.begin(self.cfg, MAIN, {"earlier": first})
        self.assertEqual((playthrough.main_id(self.cfg), read(self.main(), SLOT)), (first, "day 3"))
        self.assertEqual([item["runner"] for item in playthrough.backups(self.cfg, MAIN)], ["alder", None])
        self.assertEqual(playthrough.status(self.cfg, "alder")["sources"]["earlier"], [], "nothing was in the other")
        # An earlier one whose files are gone still has its backups.
        playthrough.begin(self.cfg, MAIN, "new")
        shutil.rmtree(os.path.join(playthrough.folder_of(self.cfg, MAIN), "..", first, "data"))
        self.assertEqual([(item["id"], item["newest"]) for item in
                          playthrough.status(self.cfg, "alder")["sources"]["earlier"]], [(first, None)])
        playthrough.begin(self.cfg, MAIN, {"earlier": first})
        playthrough.restore(self.cfg, MAIN, playthrough.backups(self.cfg, MAIN)[0]["id"])
        self.assertEqual(read(self.main(), SLOT), "day 2")

    def test_an_unfinished_copy_of_rbench_is_no_source(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        left = os.path.join(os.path.dirname(playthrough.folder_of(self.cfg, MAIN)), "new", "data")
        write(left, SLOT, "half")
        with self.assertRaises(playthrough.PlaythroughError):
            playthrough.begin(self.cfg, MAIN, {"folder": left})
        self.assertEqual(read(self.main(), SLOT), "day 1")

    def test_a_cut_while_another_save_is_made_leaves_a_main_save(self):
        for name in ("os.rename", "os.replace"):
            for moment in range(4):
                self.fresh()
                playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
                write(self.mine, SLOT, "another")
                real, left = eval(name), [moment]

                def step(source, target):
                    left[0] -= 1
                    if left[0] < 0:
                        raise Cut()
                    real(source, target)

                with self.subTest(name=name, moment=moment), mock.patch(name, step):
                    try:
                        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
                        wanted = "another"
                    except Cut:
                        wanted = "day 1"
                    self.assertEqual(read(self.main(), SLOT), wanted)

    def test_a_source_without_a_save_makes_nothing(self):
        for start in ({"folder": self.work}, {"runner": "birch"}, {"main": True}, {"earlier": "20260101T000000Z"},
                      {"earlier": ".."}, {"runner": "..\\x"}, {}, None):
            with self.subTest(start=start), self.assertRaises(playthrough.PlaythroughError):
                playthrough.begin(self.cfg, MAIN, start)
        self.assertFalse(playthrough.exists(self.cfg, MAIN))
        with self.assertRaises(playthrough.PlaythroughError):
            playthrough.folder_of(self.cfg, MAIN)

    def test_a_runners_own_save_becomes_the_main_save_and_stays(self):
        playthrough.begin(self.cfg, "alder", {"folder": self.mine})
        self.assertEqual(playthrough.status(self.cfg, "alder")["choice"], "own")
        self.assertIsNone(playthrough.status(self.cfg, "birch")["choice"])
        self.assertEqual([item["runner"] for item in playthrough.status(self.cfg, "birch")["sources"]["runners"]],
                         ["alder"])
        playthrough.begin(self.cfg, MAIN, {"runner": "alder"})
        self.play("birch", lambda data: write(data, SLOT, "day 2"))
        self.assertEqual((read(self.own("alder"), SLOT), read(self.main(), SLOT)), ("day 1", "day 2"))
        # and the other way: a save of its own from the main save
        playthrough.begin(self.cfg, "birch", {"main": True})
        self.play("birch", lambda data: write(data, SLOT, "birch alone"), who="birch")
        self.assertEqual((read(self.own("birch"), SLOT), read(self.main(), SLOT)), ("birch alone", "day 2"))
        self.assertEqual(read(self.own("birch"), SETTINGS), "birch 1")

    def test_the_menu_goes_on_with_what_the_user_last_chose_for_the_runner(self):
        choice = lambda runner="alder": playthrough.status(self.cfg, runner)["choice"]
        self.assertIsNone(choice())
        write(self.own("alder"), SLOT, "of an older rbench")
        self.play("alder", who="alder")
        self.assertEqual(choice(), "own")
        playthrough.begin(self.cfg, "birch", {"folder": self.mine})
        self.play("birch", who="birch")
        self.assertEqual(choice("birch"), "own")
        playthrough.begin(self.cfg, MAIN, {"runner": "alder"})
        self.assertEqual(choice(), "main", "there was nothing to choose from when it played its own")
        self.assertEqual(choice("birch"), "own", "a separate save was asked for")
        self.play("alder", who="alder")
        self.assertEqual(choice(), "own")
        self.play("spruce")
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        self.assertEqual((choice(), choice("birch")), ("own", "own"), "what another runner does changes nothing here")
        self.play("alder")
        self.assertEqual(choice(), "main")

    def test_backups_fit_runners_that_take_turns_and_a_restore_leaves_settings_alone(self):
        data = playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        for day in range(20):
            self.play(("alder", "birch", "spruce")[day % 3], lambda data: write(data, SLOT, "after %d" % day))
        kept = playthrough.backups(self.cfg, MAIN)
        played = [item["runner"] for item in kept]
        self.assertEqual(played[:3], ["alder", "spruce", "birch"])
        self.assertEqual([played.count(name) for name in ("alder", "birch", "spruce")], [playthrough.KEEP] * 3)
        write(self.own("alder"), SETTINGS, "alder now")
        playthrough.restore(self.cfg, MAIN, kept[2]["id"])
        self.assertEqual((read(data, SLOT), read(self.own("alder"), SETTINGS)), ("after 16", "alder now"))
        found = playthrough.status(self.cfg, "alder")["main"]
        self.assertEqual((found["runner"], found["backups"][0]["why"]), ("birch", "restore"))

    def test_the_backups_of_a_main_save_may_take_as_much_room_for_each_as_those_of_a_runner(self):
        for who, keep in (("alder", playthrough.KEEP), (MAIN, playthrough.KEEP_MAIN)):
            data = playthrough.begin(self.cfg, who, {"folder": self.mine})
            write(data, STORAGE, "x" * 1000)
            with self.subTest(who=who), mock.patch.object(playthrough, "KEEP_BYTES", playthrough.KEEP * 1020):
                for day in range(20):
                    write(data, SLOT, "%04d" % day)
                    playthrough.backup(self.cfg, who)
                self.assertEqual(len(playthrough.backups(self.cfg, who)), keep)
                write(data, SLOT, "y" * 1010)                         # twice the room: one more than its share goes
                playthrough.backup(self.cfg, who)
                self.assertEqual(len(playthrough.backups(self.cfg, who)), keep - 1)

    def test_benchmarks_and_the_setup_do_not_see_these_saves(self):
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})
        playthrough.begin(self.cfg, "alder", {"main": True})
        self.assertEqual(save.find_data_folders(self.cfg, {}), [])


class Trouble(unittest.TestCase):
    """What a session left worse than it found it."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.mine = os.path.join(self.work, "mine")
        for name, title in (("SARC0001", "Free Roam"), ("SARC0002", "The Bridge"), ("Player", "Player")):
            self.container(self.mine, name, title)
        playthrough.begin(self.cfg, MAIN, {"folder": self.mine})

    def folder(self, data, name):
        return os.path.join(data, "7952987A", *save.CONSTRUCTED_USER, "%s~00000000000000a1" % name)

    def container(self, data, name, title, version=1):
        return save.write_container(self.folder(data, name), "v%d" % version, title, 1798000000 + version, b"x")

    def after(self, change):
        playthrough.before_session(self.cfg, MAIN, "birch", lambda text: None)
        change(playthrough.data_dir(self.cfg, MAIN))
        playthrough.after_session(self.cfg, lambda text: None)
        found = playthrough.trouble(self.cfg, MAIN)
        return found and (found["runner"], [item["title"] for item in found["lost"]],
                          [(item["title"], item["slot"]) for item in found["damaged"]])

    def spoil(self, name):
        def change(data):
            with open(os.path.join(self.container(data, name, "broken", 2), "0"), "wb") as handle:
                handle.write(b"no save")
        return change

    def test_a_good_session_says_nothing(self):
        def saved(data):
            self.container(data, "SARC0001", "Later", 2)
            shutil.rmtree(os.path.join(self.folder(data, "SARC0001"), "v1"))
            self.container(data, "SARC0003", "One more")
        self.assertIsNone(self.after(lambda data: None))
        self.assertIsNone(self.after(saved))

    def test_a_missing_or_unreadable_part_is_said_until_the_way_back_was_taken(self):
        for name, change, wanted in (
                ("lost", lambda data: shutil.rmtree(self.folder(data, "SARC0002")), ("birch", ["The Bridge"], [])),
                ("damaged", self.spoil("SARC0002"), ("birch", [], [("The Bridge", True)])),
                ("the player's record", self.spoil("Player"), ("birch", [], [("Player", False)])),
                ("all", lambda data: shutil.rmtree(os.path.join(data, "7952987A", "saves")),
                 ("birch", ["Player", "Free Roam", "The Bridge"], []))):
            with self.subTest(name=name):
                self.assertEqual(self.after(change), wanted)
                found = playthrough.status(self.cfg, "alder")["main"]["trouble"]
                playthrough.restore(self.cfg, MAIN, found["backup"])
                self.assertIsNone(playthrough.trouble(self.cfg, MAIN))
                self.assertEqual(len(save.list_slots(playthrough.data_dir(self.cfg, MAIN))), 2)

    def test_going_back_to_an_older_save_is_no_trouble_and_what_was_accepted_is_not_said_again(self):
        self.after(lambda data: self.container(data, "SARC0003", "One more"))
        self.after(lambda data: None)
        playthrough.restore(self.cfg, MAIN, playthrough.backups(self.cfg, MAIN)[-1]["id"])
        self.assertIsNone(playthrough.trouble(self.cfg, MAIN))
        self.assertTrue(self.after(lambda data: shutil.rmtree(self.folder(data, "SARC0002"))))
        with mock.patch.object(playthrough, "_move_others", side_effect=OSError("in use")), self.assertRaises(OSError):
            self.after(lambda data: None)
        self.assertTrue(playthrough.trouble(self.cfg, MAIN), "nobody has played since")
        self.assertIsNone(self.after(lambda data: None))

    def test_damage_is_said_and_its_last_good_copy_kept_until_it_is_gone(self):
        good = self.after(self.spoil("SARC0002")) and playthrough.trouble(self.cfg, MAIN)["backup"]
        for day in range(playthrough.KEEP_MAIN + 3):
            playthrough.before_session(self.cfg, MAIN, "alder", lambda text: None)
            self.container(playthrough.data_dir(self.cfg, MAIN), "SARC0001", "Free Roam", 10 + day)
            playthrough.after_session(self.cfg, lambda text: None)
        found = playthrough.status(self.cfg, "alder")["main"]
        self.assertEqual((found["trouble"]["runner"], found["trouble"]["backup"]), ("birch", good))
        kept = [(item["id"] == good, item["damaged"]) for item in found["backups"]]
        self.assertEqual(kept, [(False, True)] * (playthrough.KEEP_MAIN - 1) + [(True, False)])
        # Back to a copy of the damaged save: that is no way out. Back to the good one is.
        playthrough.restore(self.cfg, MAIN, found["backups"][3]["id"])
        self.assertEqual(playthrough.trouble(self.cfg, MAIN)["backup"], good)
        playthrough.restore(self.cfg, MAIN, good)
        self.assertIsNone(playthrough.trouble(self.cfg, MAIN))
        # And so is a slot that the game writes anew.
        self.after(self.spoil("SARC0002"))
        self.assertIsNone(self.after(lambda data: self.container(data, "SARC0002", "The Bridge", 3)))

    def test_the_games_other_files_are_kept_and_missed_as_well(self):
        data = playthrough.data_dir(self.cfg, MAIN)
        write(data, STORAGE, "1")
        lost = lambda data: shutil.rmtree(os.path.join(data, "7952987A", "storage"))
        self.assertEqual(self.after(lost), ("birch", [None], []))
        found = playthrough.trouble(self.cfg, MAIN)
        self.assertEqual([item["slot"] for item in found["lost"]], [False])
        playthrough.restore(self.cfg, MAIN, found["backup"])
        self.assertEqual(read(data, STORAGE), "1")
        # They change with every start: that alone makes no new backup, which would push older saves out.
        playthrough.backup(self.cfg, MAIN)
        kept = playthrough.backups(self.cfg, MAIN)
        write(data, STORAGE, "2")
        self.assertIsNone(playthrough.backup(self.cfg, MAIN))
        with mock.patch.object(playthrough, "STORAGE_BYTES", 0):     # too large: the backup is made without them
            self.container(data, "SARC0003", "One more")
            name = playthrough.backup(self.cfg, MAIN)
        self.assertEqual(len(playthrough.backups(self.cfg, MAIN)), len(kept) + 1)
        self.assertIsNone(self.after(lost), "nothing to go back to")
        write(data, STORAGE, "3")
        playthrough.restore(self.cfg, MAIN, name)
        self.assertEqual(read(data, STORAGE), "3")

    def test_nothing_is_said_of_a_save_that_is_being_played(self):
        self.after(self.spoil("SARC0002"))
        said = lambda: bool(playthrough.status(self.cfg, "alder")["main"]["trouble"])
        self.assertTrue(said())
        live = lock.RunLock(self.work)
        live.acquire({"runner": "birch"})
        self.assertFalse(said())
        live.release()
        self.assertTrue(said())

    def test_the_save_to_offer_first_is_the_newest_that_is_a_choice(self):
        def play_once(name, start, title, version):
            folder = os.path.join(self.work, "snapshots", "play", name)
            self.container(os.path.join(folder, "data"), "SARC0001", title, version)
            with open(os.path.join(folder, "play.json"), "w", encoding="utf-8") as handle:
                json.dump({"runner": name.partition("-")[2], "start": start}, handle)
        play_once("20261201T100000Z-alder", "new", "Free Roam", 10)
        play_once("20261202T100000Z-birch", "new", "The Bridge", 20)
        play_once("20261203T100000Z-birch", "benchmark", "Benchmark", 40)
        play_once("20261204T100000Z-birch", "new", "(Autosave) Prologue", 30)
        found = playthrough.status(self.cfg, "alder")["sources"]["found"]
        self.assertEqual([(item["newest"]["title"], item["copy"]) for item in found],
                         [("The Bridge", False), ("Free Roam", False), ("Benchmark", True),
                          ("(Autosave) Prologue", False)])


class Session(unittest.TestCase):
    def test_no_backup_no_start(self):
        from rbench import runone
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg = core_support.fake_config(work)
        data, after = playthrough.begin(cfg, "juniper", "new"), []

        def full(_log):
            raise OSError("disk full")
        with core_support.stub_modules(capture=True, library=core_support.stub_library_module()), \
                mock.patch.object(runone, "spawn_process") as spawn:
            with self.assertRaises(runone.PlayRefused):
                runone.play_once(cfg, "juniper", data_dir=data, before=full, after=after.append)
        spawn.assert_not_called()
        self.assertEqual(len(after), 1, "what was moved before the failure can go back")
        self.assertFalse(core_support.lock_exists(work))


if __name__ == "__main__":
    unittest.main()
