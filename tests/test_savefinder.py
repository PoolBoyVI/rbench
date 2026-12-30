# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The saves on this PC that no runner of rbench made: the bounded search for them, the folders that were once chosen,
and what the Play menu and the setup's save step make of both."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import itertools
import json
import threading
import time
import unittest
from unittest import mock

import core_support
from rbench import advtail, firstrun, library, lock, paths, playthrough, save, savefinder

NIGHT = 1798000000                          # 2026-12-23, the time of a save; the tests add hours to it
HOUR = 3600


class Case(unittest.TestCase):
    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.addCleanup(self.finish)
        self.work = os.path.join(self.root, "data")
        self.home = os.path.join(self.root, "home")
        self.local = os.path.join(self.home, "AppData", "Local")
        self.roaming = os.path.join(self.home, "AppData", "Roaming")
        for folder in (self.work, self.local, self.roaming):
            os.makedirs(folder)
        environ = mock.patch.dict(os.environ, {"LOCALAPPDATA": self.local, "APPDATA": self.roaming,
                                               "USERPROFILE": self.home, "RBENCH_DATA_ROOT": self.work})
        known = mock.patch.object(paths, "known_folder", lambda name: None)     # this PC's own Documents stay out of it
        for patcher in (environ, known):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cfg = core_support.fake_config(self.work, fake=False)
        self.waits(60.0)                    # a test that is about something else never runs out of time
        savefinder._searched.clear()

    def waits(self, seconds):
        for name in ("WAIT_S", "AGAIN_S", "ANSWER_S", "SEARCH_S"):
            patcher = mock.patch.object(savefinder, name, seconds)
            patcher.start()
            self.addCleanup(patcher.stop)

    def finish(self):
        for thread in threading.enumerate():
            if thread.name.startswith("rbench-saves"):
                thread.join(30)

    def make(self, *place, title="Free Roam", hours=0, slot="SARC0001", version="v1", leave_out=()):
        """A data folder with one more save in it. Returns the folder."""
        data = os.path.join(*place)
        for name in (slot, "Player"):
            folder = save.write_container(self.container(data, name), version, title, NIGHT + hours * HOUR, b"x")
            for blob in leave_out if name == slot else ():
                os.remove(os.path.join(folder, blob))
        return data

    def container(self, data, name):
        return os.path.join(data, "7952987A", *save.CONSTRUCTED_USER, "%s~00000000000000a1" % name)

    def found(self, **more):
        """What the list has beside the folders rbench knows, by title."""
        return {entry["slots"][0]["title"]: entry["path"] for entry in savefinder.folders(dict(self.cfg, **more))
                if entry["source"] in ("found", "chosen") and entry["slots"]}

    def menu(self):
        return playthrough.sources(self.cfg, "alder")["found"]

    def link(self, target, link):
        """A junction, as launchers make them; a symbolic link where there are none."""
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(target, link)
            self.addCleanup(lambda: os.path.lexists(link) and os.rmdir(link))
        else:
            os.symlink(target, link)

    def picked(self, program, runner="my-rowan", removed=False):
        """A runner that was made from this program, or was and is removed."""
        library.ensure_library(self.cfg)
        if removed:
            library.write_json(os.path.join(self.work, "library", "library.json"), {
                "removed": {runner: {"name": "Rowan", "path": program}}})
            return
        os.makedirs(library.runner_dir(self.cfg, runner), exist_ok=True)
        library.write_json(os.path.join(library.runner_dir(self.cfg, runner), "runner.json"), {
            "source": {"kind": "picked", "original_path": program}})

    def chosen_launcher(self, program):
        """The launcher of the runner rowan is this program of the user's."""
        library.write_json(os.path.join(self.work, "play", "rowan", "launcher", "launcher.json"), {
            "schema": "rbench-launcher-1", "kind": "chosen", "program": program})

    def off(self, *folders):
        """These folders lie on a network drive that is off: who asks one of them waits until the event that is
        returned is set. The test's own thread stands for the one that answers the window, and may not ask."""
        answers, window = threading.Event(), threading.current_thread()

        def asks(real):
            def ask(path, *rest, **more):
                if any(str(path).startswith(folder) for folder in folders):
                    self.assertIsNot(threading.current_thread(), window, "the window waits for %s" % path)
                    answers.wait(60)
                    return False if real is isdir else real(os.path.join(self.root, "nothing"), *rest, **more)
                return real(path, *rest, **more)
            return ask

        isdir = os.path.isdir
        for module, name in ((os, "scandir"), (os.path, "isdir"), (os.path, "realpath")):
            patcher = mock.patch.object(module, name, asks(getattr(module, name)))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(answers.set)
        return answers

    def off_until_the_search_ends(self, *folders):
        answers = self.off(*folders)
        savefinder._searched.clear()
        threading.Thread(target=lambda: savefinder._searched.wait(60) and answers.set(), daemon=True).start()
        patcher = mock.patch.object(savefinder, "ANSWER_S", 1.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def online_only(self, *listed):
        """Files and folders that OneDrive only shows. The attribute is a real one on Windows."""
        if os.name == "nt":
            import ctypes
            for path in listed:
                self.assertTrue(ctypes.windll.kernel32.SetFileAttributesW(path, 0x1000), path)
            return
        patcher = mock.patch.object(save, "attributes_of", lambda entry: 0x1000 if entry.path in listed else 0)
        patcher.start()
        self.addCleanup(patcher.stop)


class Search(Case):
    def test_a_save_of_another_launcher_is_found_where_programs_keep_what_is_the_users(self):
        places = {"near": (self.local, "Juniper Launcher", "data"), "roaming": (self.roaming, "rowan"),
                  "deep": (self.local, "Juniper Launcher", "runners", "birch", "v1.2", "data"),
                  "program": (self.local, "Programs", "Rowan", "data"),
                  "games": (self.home, "Saved Games", "rowan", "data"), "papers": (self.home, "Documents", "old save")}
        made = {title: self.make(*place, title=title) for title, place in places.items()}
        self.make(self.local, "a", "b", "c", "d", "e", title="too deep")
        self.assertEqual(self.found(), made)
        # On a slow disk the search may not get far: the usual place, "data" in a program's folder, comes early.
        beside = self.make(self.local, "A launcher", "runner")
        order = list(savefinder.search(self.cfg, os.environ))
        self.assertLess(order.index(made["near"]), order.index(beside))

    def test_the_users_folders_are_taken_from_where_windows_has_them(self):
        moved = self.make(self.root, "OneDrive", "Documents", "old save", title="moved")
        known = {"Documents": os.path.dirname(moved), "SavedGames": None}
        with mock.patch.object(paths, "known_folder", known.get):
            self.assertEqual(self.found(fake=True), {}, "practice looks at none of them")
            self.assertEqual(self.found(), {"moved": moved})

    def test_what_holds_no_save_of_the_user_is_not_searched(self):
        for place in (("rbench", "play", "alder", "data"), ("Microsoft", "x", "data"), ("Programs", "Python", "x"),
                      ("Juniper", "ShaderCache", "x"), ("Juniper", "logs"),
                      ("old rbench", "runs", "20261201T100000Z-alder-a", "data")):
            self.make(self.local, *place, title="/".join(place))
        inside = self.make(self.local, "Juniper", "packages", "microsoft", "data", title="the launcher's own")
        looked, real = [], os.scandir

        def scandir(folder):
            looked.append(folder)
            return real(folder)

        with mock.patch.object(paths, "data_root", lambda environ=None: os.path.join(self.local, "rbench")), \
                mock.patch.object(os, "scandir", scandir):
            self.assertEqual(self.found(), {"the launcher's own": inside})
        for name in ("rbench", "Microsoft"):
            self.assertNotIn(os.path.join(self.local, name), looked)

    def test_rbenchs_own_saves_are_not_found_wherever_its_folders_lie(self):
        own = os.path.join(self.local, "elsewhere")
        self.cfg["play_dir"] = os.path.join(own, "play")
        data = self.make(own, "play", "alder", "data")
        os.makedirs(os.path.join(self.local, "juniper"))
        self.link(os.path.join(data, "7952987A"), os.path.join(self.local, "juniper", "7952987A"))
        self.assertEqual(self.found(), {}, "nor by a link that leads there")
        savefinder.remember(self.cfg, os.path.join(own, "play", "alder", "data"))
        self.assertFalse(os.path.exists(os.path.join(self.work, savefinder.RECORD)))

    def test_the_saves_in_rbenchs_copies_of_launchers_are_found_and_named(self):
        play = os.path.join(self.work, "play")
        self.make(play, "rowan", "data", title="Play's own")
        self.make(play, "rowan", "launcher", "new", "data", title="half unpacked")
        self.make(play, "_shared", "launcher", "1", "data", title="no runner")
        ours = {title: self.make(play, *place, title=title, hours=hours) for title, hours, *place in (
            ("deep", 4, "rowan", "launcher", "1", "rowan-win64", "runners", "rowan", "v1.2", "user", "data"),
            ("at the top", 3, "birch", "launcher", "2"), ("one", 2, "juniper", "launcher", "1", "data"),
            ("two", 1, "juniper", "launcher", "2", "data"))}
        for _look in range(2):                  # it is not remembered: the search finds it each time
            self.assertEqual([(item["newest"]["title"], item["runner"], item["where"]) for item in self.menu()], [
                ("deep", "rowan", "its launcher"), ("at the top", "birch", "its launcher"),
                ("one", "juniper", ours["one"]), ("two", "juniper", ours["two"])])
        self.assertFalse(os.path.exists(os.path.join(self.work, savefinder.RECORD)))
        # A launcher that was led to the main save has none of its own.
        main = playthrough.begin(self.cfg, playthrough.MAIN, {"folder": ours["deep"]})
        os.makedirs(os.path.join(play, "spruce", "launcher", "1", "data"))
        self.link(os.path.join(main, "7952987A"), os.path.join(play, "spruce", "launcher", "1", "data", "7952987A"))
        self.assertEqual(len(self.menu()), 4)

    def test_the_folder_of_a_launcher_that_the_user_chose_is_searched_too(self):
        games = os.path.join(self.root, "games", "rowan")
        there = self.make(games, "profiles", "data", title="there")
        self.chosen_launcher(os.path.join(games, "launcher.exe"))
        self.assertEqual([(item["path"], item["runner"]) for item in self.menu()], [(there, None)])

    def test_links_are_not_followed_and_a_shared_save_is_listed_once(self):
        there = self.make(self.local, "juniper", "data", title="there")
        beyond = self.make(self.root, "beyond", "data", title="beyond")
        self.link(self.local, os.path.join(self.local, "juniper", "round"))
        self.link(os.path.dirname(beyond), os.path.join(self.local, "alias"))
        self.assertEqual(self.found(), {"there": there})
        # A launcher that lets its runners share one save: 7952987A or saves leads to it.
        for name, target, link in (("one", "7952987A", "7952987A"), ("two", os.path.join("7952987A", "saves"),
                                                                    os.path.join("7952987A", "saves"))):
            folder = os.path.join(self.roaming, "rowan", name)
            os.makedirs(os.path.dirname(os.path.join(folder, link)))
            self.link(os.path.join(beyond, target), os.path.join(folder, link))
        for _look in range(2):                  # the second one reads what the first one remembered
            self.assertEqual(self.found(), {"there": there, "beyond": os.path.join(self.roaming, "rowan", "one")})

    def test_what_play_would_not_copy_is_not_offered(self):
        far = self.make(self.root, "far", title="far")
        saves = os.path.join(self.local, "juniper", "7952987A", "saves")
        os.makedirs(saves)
        user = save.CONSTRUCTED_USER[1]
        try:
            os.symlink(os.path.join(far, "7952987A", "saves", user), os.path.join(saves, user), True)
        except OSError:
            self.skipTest("this Windows user may make no symbolic links")
        self.assertEqual(self.found(), {})
        with self.assertRaises(playthrough.PlaythroughError):
            playthrough.begin(self.cfg, playthrough.MAIN, {"folder": os.path.join(self.local, "juniper")})

    def test_what_onedrive_would_have_to_download_is_left_alone(self):
        here = self.make(self.local, "juniper", title="here")
        papers = os.path.join(self.home, "Documents")
        cases = [self.make(papers, name, title=name) for name in ("folder", "title", "saves", "version", "blob")]
        online = [cases[0], os.path.join(cases[1], "7952987A"), os.path.join(cases[2], "7952987A", "saves"),
                  os.path.join(self.container(cases[3], "SARC0001"), "v1"),
                  os.path.join(self.container(cases[4], "SARC0001"), "v1", "0")]
        self.online_only(*online)
        looked, real, read, realpath = [], os.scandir, advtail.read_shared, os.path.realpath
        savefinder.remember(self.cfg, cases[2])

        def scandir(folder):
            looked.append(folder)
            return real(folder)

        def read_shared(path, *rest):
            looked.append(path)
            return read(path, *rest)

        def opened(path, **more):                       # realpath opens what it is asked about
            looked.append(path)
            return realpath(path, **more)

        with mock.patch.object(os, "scandir", scandir), mock.patch.object(advtail, "read_shared", read_shared), \
                mock.patch.object(os.path, "realpath", opened):
            self.assertEqual(self.found(), {"here": here})
        self.assertEqual([path for path in looked if any(path.startswith(item) for item in online)], [])
        # Who picks such a folder wants it: then it is read, and Windows downloads it.
        self.assertEqual([slot["title"] for slot in save.list_slots(cases[4])], ["blob"])

    def test_a_folder_that_cannot_be_read_hides_no_other(self):
        self.make(self.local, "closed", title="closed")
        there = self.make(self.local, "juniper", title="there")
        real = os.scandir

        def scandir(folder):
            if folder == os.path.join(self.local, "closed"):
                raise PermissionError(13, "Access is denied", folder)
            return real(folder)

        with mock.patch.object(os, "scandir", scandir):
            self.assertEqual(self.found(), {"there": there})

    def test_the_search_ends_at_its_limits(self):
        for number in range(6):
            self.make(self.local, "folder %d" % number, title=str(number))
        # The folders that count: two of the user's that are there and three of the six; WIDE and SEARCH_S as they say.
        for limit, value, some in (("SEARCH_FOLDERS", 5, 3), ("WIDE", 2, 2), ("SEARCH_S", -1.0, 0)):
            with self.subTest(limit=limit), mock.patch.object(savefinder, limit, value):
                self.assertEqual(sorted(self.found()), [str(number) for number in range(some)])
            if os.path.exists(os.path.join(self.work, savefinder.RECORD)):
                os.remove(os.path.join(self.work, savefinder.RECORD))

    def test_nothing_is_searched_beside_a_run_and_what_is_remembered_is_still_there(self):
        first = self.make(self.local, "juniper", title="first")
        self.assertEqual(self.found(), {"first": first})
        self.make(self.local, "rowan", title="second")
        live = lock.RunLock(self.work)
        live.acquire({"runner": "birch"})
        try:
            self.assertEqual(self.found(), {"first": first})
        finally:
            live.release()
        self.assertEqual(sorted(self.found()), ["first", "second"])

    def test_a_search_ends_when_a_run_starts(self):
        there = self.make(self.local, "juniper", title="there")
        with mock.patch.object(savefinder, "BUSY_S", 0.0), \
                mock.patch.object(savefinder, "_busy", side_effect=itertools.chain([False], itertools.repeat(True))):
            self.assertEqual(self.found(), {})
        self.assertFalse(savefinder._searched.is_set(), "it has not gone to its end")
        self.assertEqual(self.found(), {"there": there})


class Waiting(Case):
    def test_a_picked_program_on_a_drive_that_is_off_holds_nothing_up(self):
        there = self.make(self.local, "juniper", "data", title="there")
        away = os.path.join(self.root, "away")
        for removed in (False, True):
            with self.subTest(removed=removed):
                self.picked(os.path.join(away, "rowan", "rowan.exe"), removed=removed)
                if removed:
                    os.remove(os.path.join(library.runner_dir(self.cfg, "my-rowan"), "runner.json"))
                self.off_until_the_search_ends(away)
                self.assertEqual([item["path"] for item in self.menu()], [there])
                self.off(away)
                self.assertEqual(playthrough.begin(self.cfg, playthrough.MAIN, {"folder": there}),
                                 playthrough.data_dir(self.cfg, playthrough.MAIN))
                with mock.patch.object(savefinder, "ANSWER_S", 0.1):
                    self.assertEqual(firstrun.act(self.cfg, "profile", {"action": "scan"}, None)["containers"], [])

    def test_a_chosen_launcher_on_a_drive_that_is_off_holds_nothing_up(self):
        there = self.make(self.local, "juniper", "data", title="there")
        away = os.path.join(self.root, "away")
        self.chosen_launcher(os.path.join(away, "rowan", "launcher.exe"))
        self.off_until_the_search_ends(away)
        self.assertEqual([item["path"] for item in self.menu()], [there])

    def test_a_place_that_does_not_answer_hides_no_save_of_another(self):
        away = os.path.join(self.root, "a")             # the shortest path: it was asked first
        kept = self.make(self.root, "stick", "kept", title="kept")
        there = self.make(self.local, "juniper", "data", title="there")
        for folder in (away, kept):
            savefinder.remember(self.cfg, folder, savefinder.FOUND)
        for name, known in (("a find", {}), ("Documents", {"Documents": os.path.join(away, "docs")})):
            with self.subTest(name), mock.patch.object(paths, "known_folder", known.get):
                self.off_until_the_search_ends(away)
                self.assertEqual(self.found(), {"kept": kept, "there": there})

    def test_the_window_says_so_while_a_folder_has_not_answered(self):
        away = os.path.join(self.root, "away")
        savefinder.remember(self.cfg, away)
        answers = self.off(away)
        savefinder._searched.set()
        with mock.patch.object(savefinder, "AGAIN_S", 0.1):
            self.assertTrue(playthrough.sources(self.cfg, "alder")["looking"])
            self.assertTrue(firstrun.scan_slots(self.cfg)["looking"])
        answers.set()
        self.finish()
        self.assertFalse(playthrough.sources(self.cfg, "alder")["looking"])

    def test_a_folder_that_does_not_answer_holds_nobody_up(self):
        slow, quick = (self.make(self.root, name, title=name) for name in ("slow", "quick"))
        for folder in (slow, quick):
            savefinder.remember(self.cfg, folder)
        answers, real = threading.Event(), save.list_slots

        def list_slots(folder, here=False):
            if folder == slow:
                answers.wait(60)
            return real(folder, here)

        self.waits(3.0)
        self.addCleanup(answers.set)
        with mock.patch.object(save, "list_slots", list_slots):
            started = time.monotonic()
            self.assertEqual(self.found(), {"quick": quick})
            self.assertLess(time.monotonic() - started, 30)
        answers.set()
        self.assertEqual(sorted(self.found()), ["quick", "slow"])

    def test_what_is_found_too_late_is_there_the_next_time(self):
        late = self.make(self.local, "juniper", title="late")
        goes_on = threading.Event()

        def search(cfg, environ, ended):
            goes_on.wait(60)
            yield late

        self.addCleanup(goes_on.set)
        with mock.patch.object(savefinder, "search", search):
            with mock.patch.object(savefinder, "WAIT_S", 0.1):
                self.assertEqual(self.found(), {})
                self.assertTrue(playthrough.sources(self.cfg, "alder")["looking"])
                self.assertTrue(firstrun.scan_slots(self.cfg)["looking"])
            # A second look does not begin a second search beside the first.
            with mock.patch.object(savefinder, "search", side_effect=AssertionError("two at once")):
                self.assertEqual(self.found(), {})
            goes_on.set()
            self.finish()
        with mock.patch.object(savefinder, "search", return_value=iter(())):
            self.assertEqual(self.found(), {"late": late})
        self.assertFalse(playthrough.sources(self.cfg, "alder")["looking"])

    def test_after_a_whole_search_the_list_waits_shorter(self):
        self.assertLess(savefinder.AGAIN_S, 61)
        goes_on = threading.Event()
        self.addCleanup(goes_on.set)

        def search(cfg, environ, ended):
            goes_on.wait(60)
            return iter(())

        self.assertEqual(self.found(), {})
        with mock.patch.object(savefinder, "search", search), mock.patch.object(savefinder, "AGAIN_S", 0.1):
            started = time.monotonic()
            self.found()
            self.assertLess(time.monotonic() - started, 30)


class Remembered(Case):
    def test_a_folder_chosen_with_browse_is_offered_from_then_on(self):
        chosen = self.make(self.root, "stick", "my save", title="chosen")
        self.assertEqual(self.menu(), [])
        firstrun.act(self.cfg, "save", {"action": "import", "folder": os.path.dirname(chosen)}, None)
        self.assertEqual([(item["path"], item["newest"]["title"]) for item in self.menu()], [(chosen, "chosen")])
        slots = firstrun.scan_slots(self.cfg)["slots"]
        self.assertEqual([(slot["folder"], slot["source"]) for slot in slots], [(chosen, "chosen")])
        # The stick is not in the PC, and then it is again.
        os.rename(chosen, chosen + " away")
        self.assertEqual(self.menu(), [])
        os.rename(chosen + " away", chosen)
        self.assertEqual(len(self.menu()), 1)

    def test_the_last_ones_are_kept_and_each_once(self):
        folders = [self.make(self.root, "stick", str(number), title=str(number)) for number in range(10)]
        for folder in folders + [folders[5]]:
            savefinder.remember(self.cfg, folder)
        with open(os.path.join(self.work, savefinder.RECORD), encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(record["chosen"], [folders[number] for number in (5, 9, 8, 7, 6, 4, 3, 2)])
        self.assertEqual(record["found"], [])

    def test_a_record_that_is_none_is_no_trouble(self):
        there = self.make(self.local, "juniper", title="there")
        for text in ("", "[]", "{\"chosen\": 3, \"found\": [3, \"relative\"]}"):
            with self.subTest(text=text):
                with open(os.path.join(self.work, savefinder.RECORD), "w", encoding="utf-8") as handle:
                    handle.write(text)
                self.assertEqual(self.found(), {"there": there})

    def test_a_record_that_cannot_be_read_now_is_not_taken_for_none(self):
        one, other = (self.make(self.root, "stick", name, title=name) for name in ("one", "other"))
        there = self.make(self.local, "juniper", title="there")
        savefinder.remember(self.cfg, one)
        real, record = open, os.path.join(self.work, savefinder.RECORD)

        def held(path, mode="r", *rest, **more):
            if path == record and mode == "r":
                raise PermissionError(13, "another program is using it", path)
            return real(path, mode, *rest, **more)

        with mock.patch("builtins.open", held):
            savefinder.remember(self.cfg, other)
            self.assertEqual(self.found(), {"there": there})
        self.assertEqual(self.found(), {"one": one, "there": there})


class Lists(Case):
    """What the Play menu and the setup's step for the benchmark save make of it."""

    def play_once(self, title, hours=0, start="new"):
        data = self.make(self.work, "snapshots", "play", "20261201T100000Z-birch", "data", title=title, hours=hours)
        with open(os.path.join(os.path.dirname(data), "play.json"), "w", encoding="utf-8") as handle:
            json.dump({"runner": "birch", "start": start}, handle)
        return data

    def test_the_menu_has_the_newest_first_and_says_in_which_folder_each_lies(self):
        self.play_once("Harbour", 1)
        self.make(self.local, "Juniper Launcher", "data", title="The Bridge", hours=5)
        self.make(self.roaming, "rowan", "profiles", "main", "data", title="Races", hours=3)
        self.make(self.local, "Juniper Launcher", "backups", "1", title="The Bridge", hours=4)
        self.make(self.local, "spruce", "data", title="(Autosave) Prologue", hours=6)
        self.assertEqual([(item["newest"]["title"], item["where"], item["runner"]) for item in self.menu()], [
            ("The Bridge", "Juniper Launcher", None), ("Races", os.path.join("rowan", "profiles", "main"), None),
            ("Harbour", "a Play once folder", "birch"), ("(Autosave) Prologue", "spruce", "spruce"),
            ("The Bridge", os.path.join("Juniper Launcher", "backups", "1"), None)])

    def test_two_folders_never_read_the_same(self):
        one, other = (self.make(top, "Juniper", "data") for top in (self.local, self.roaming))
        self.assertEqual({item["path"]: item["where"] for item in self.menu()}, {one: one, other: other})
        self.make(self.local, "Juniper", "a longer name", "y", "main")
        with mock.patch.object(savefinder, "LONG", 20):
            self.assertIn(os.path.join("Juniper", "\u2026", "y", "main"), [item["where"] for item in self.menu()])

    def test_the_data_beside_a_program_that_was_picked_is_that_runners(self):
        program = os.path.join(self.root, "games", "rowan", "bin", "rowan.exe")
        beside = self.make(os.path.dirname(program), "data", title="beside")
        near = self.make(os.path.dirname(program), "saves", "one", title="near")
        for gone in (False, True):
            with self.subTest(gone=gone):
                self.picked(program, removed=gone)
                if gone:
                    os.remove(os.path.join(library.runner_dir(self.cfg, "my-rowan"), "runner.json"))
                self.assertEqual({item["path"]: item["runner"] for item in self.menu()},
                                 {beside: "my-rowan", near: None})
                self.assertEqual(save._runner_of(self.cfg, beside), ("my-rowan", "beside-exe"))
        # Chosen with Browse too, by its own path and by a shorter one that leads there: it stays that runner's.
        alias = os.path.join(self.root, "z")
        os.makedirs(alias)
        self.link(os.path.join(beside, "7952987A"), os.path.join(alias, "7952987A"))
        for folder in (beside, alias):
            savefinder.remember(self.cfg, folder)
        self.assertEqual({item["path"]: item["runner"] for item in self.menu()}, {beside: "my-rowan", near: None})

    def test_the_data_beside_a_program_in_the_usual_folder_of_a_runner_is_that_programs(self):
        usual = self.make(self.local, "spruce", "data", title="usual")
        self.assertEqual([item["runner"] for item in self.menu()], ["spruce"])
        self.picked(os.path.join(self.local, "spruce", "spruce.exe"))
        self.assertEqual([(item["path"], item["runner"]) for item in self.menu()], [(usual, "my-rowan")])

    def test_the_profile_step_reads_nothing_that_onedrive_has_to_download(self):
        program = os.path.join(self.home, "OneDrive", "Desktop", "rowan", "rowan.exe")
        beside = self.make(os.path.dirname(program), "data")
        self.picked(program)
        profile = self.container(beside, "SettingsProfileSettings")
        save.write_container(profile, "v1", "Profile", NIGHT, b"x")

        def step():
            return [(item["path"], item["runner"], item["problems"]) for item in
                    firstrun.act(self.cfg, "profile", {"action": "scan"}, None)["containers"]]

        self.assertEqual(step(), [(profile, "my-rowan", [])])
        self.online_only(os.path.join(profile, "v1", "0"))
        with mock.patch.object(advtail, "read_shared", side_effect=AssertionError("Windows downloads it")):
            self.assertEqual(step(), [(profile, "my-rowan", [
                "%s is not on this disk: a cloud drive such as OneDrive keeps it" % os.path.basename(profile)])])

    def test_the_setup_lists_a_save_once_and_an_older_state_of_it_as_well(self):
        slots = lambda: [(slot["title"], slot["source"], slot["folder"]) for slot in
                         firstrun.scan_slots(self.cfg)["slots"]]
        played = self.play_once("Harbour", 1)
        live = self.make(self.local, "juniper", "data", title="The Bridge", hours=5)
        self.make(self.local, "juniper", "data", title="Races", hours=2, slot="SARC0002")
        self.make(self.local, "juniper", "backups", "of today", title="The Bridge", hours=5)
        before = self.make(self.local, "juniper", "backups", "of before", title="The Bridge", hours=4)
        self.make(self.roaming, "rowan", title="Harbour", hours=1)
        self.assertEqual(slots(), [("The Bridge", "found", live), ("The Bridge", "found", before),
                                   ("Races", "found", live), ("Harbour", "play", played)])
        self.assertTrue(firstrun.scan_slots(self.cfg)["usable"])

    def test_the_copy_of_a_play_once_does_not_hide_the_save_it_was_made_from(self):
        live = self.make(self.local, "juniper", "data", title="The Bridge", hours=5)
        for start in ("folder", "benchmark"):
            with self.subTest(start=start):
                played = self.play_once("The Bridge", 5, start)
                found = firstrun.scan_slots(self.cfg)
                self.assertEqual([(slot["folder"], slot["poor_choice"]) for slot in found["slots"]],
                                 [(played, True), (live, False)])
                self.assertTrue(found["usable"])

    def test_a_save_that_a_game_is_writing_is_no_choice_yet_and_hides_no_other(self):
        there = self.make(self.local, "juniper", title="Races", hours=1)
        self.make(there, title="The Bridge", hours=5, slot="SARC0002", version="v2", leave_out=("manifest",))
        self.make(self.local, "rowan", title="Half", hours=6, leave_out=("1",))
        self.assertEqual([item["newest"]["title"] for item in self.menu()], ["Races"])
        self.assertEqual([slot["title"] for slot in firstrun.scan_slots(self.cfg)["slots"]], ["Races"])
        self.make(there, title="The Bridge", hours=5, slot="SARC0002", version="v2")
        self.assertEqual([item["newest"]["title"] for item in self.menu()], ["The Bridge"])

    def test_the_first_bytes_are_read_in_nobodys_way(self):
        there = self.make(self.local, "juniper")
        with mock.patch.object(advtail, "read_shared", wraps=advtail.read_shared) as read, \
                mock.patch("builtins.open", side_effect=AssertionError("keeps a game from renaming it")) \
                if os.name == "nt" else mock.patch.object(save, "_read", side_effect=AssertionError):
            self.assertEqual(save.check_container(self.container(there, "SARC0001"))["problems"], [])
        self.assertEqual(read.call_count, 3)

    def test_the_original_is_only_read(self):
        there = self.make(self.local, "juniper", "data", title="The Bridge", hours=5)

        def state():
            return {os.path.join(base, name): os.stat(os.path.join(base, name)).st_mtime_ns
                    for base, dirs, names in os.walk(os.path.dirname(there)) for name in dirs + names}

        before = state()
        [item] = self.menu()
        data = playthrough.begin(self.cfg, playthrough.MAIN, {"folder": item["path"]})
        self.assertEqual(save.list_slots(data)[0]["title"], "The Bridge")
        firstrun.scan_slots(self.cfg)
        self.assertEqual(state(), before)

    def test_a_question_about_other_things_looks_for_nothing(self):
        self.make(self.local, "juniper")
        with mock.patch.object(savefinder, "folders", side_effect=AssertionError("it was not asked for")):
            self.assertEqual(playthrough.status(self.cfg, "alder", look=False)["sources"]["found"], [])


if __name__ == "__main__":
    unittest.main()
