# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""firstrun.py: the setup wizard's steps in fake mode: the data folder (step 1), the game file (2), Play once for the
profile (6) and the save (7) with the no-slot path, the flight check, and Done. Every folder is a temporary one;
LOCALAPPDATA and APPDATA point into it, so no scan sees this PC's real data folders."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import functools
import io
import json
import shutil
import struct
import subprocess
import threading
import unittest
from unittest import mock

import core_support
from rbench import (api, config, events, fetch, firstrun, hostbridge, jobs, library, lock, paths, playthrough, runners,
                    runone, save, tasks)

FIXTURE_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "save", "data")
MANUAL_SLOT = "SARC0001~2222222222222222"


def game_pe(stamp=firstrun.GAME_TIME_DATE_STAMP, size=firstrun.GAME_SIZE_OF_IMAGE, machine=0x8664, dll=False,
            magic=b"MZ"):
    """The headers of a constructed program (nothing else of it exists): MZ, PE, COFF and the optional header."""
    head = bytearray(1024)
    head[0:2] = magic
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", head, 0x84, machine, 1, stamp, 0, 0, 240, 0x22 | (0x2000 if dll else 0))
    struct.pack_into("<H", head, 0x98, 0x20B)
    struct.pack_into("<I", head, 0x98 + 56, size)
    return bytes(head)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        self.work = os.path.join(self.root, "data")
        os.makedirs(self.work)
        profile = {"LOCALAPPDATA": os.path.join(self.root, "profile", "Local"),
                   "APPDATA": os.path.join(self.root, "profile", "Roaming"),
                   "RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": "", "RBENCH_FAKE_DISPLAY": "",
                   "RBENCH_FAKE_TASK_S": "30"}
        for folder in profile.values():
            if os.path.isabs(folder):
                os.makedirs(folder, exist_ok=True)
        patcher = mock.patch.dict(os.environ, profile)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cfg = core_support.fake_config(self.work)
        self.emitter = events.Emitter()
        self.registry = tasks.Registry(self.emitter)
        self.addCleanup(self.registry.cancel_all, 30)
        firstrun.reset_session()

    def act(self, step, payload=None):
        return firstrun.act(self.cfg, step, payload or {}, self.emitter, registry=self.registry)

    def refused(self, code, step, payload=None):
        with self.assertRaises(firstrun.SetupError) as caught:
            self.act(step, payload)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return caught.exception

    def states(self):
        return {item["id"]: item["state"] for item in firstrun.steps(self.cfg)}

    def copy_fixture_data(self, name="runner-data"):
        target = os.path.join(self.root, name)
        shutil.copytree(FIXTURE_DATA, target)
        return target


class Steps(Base):
    def test_the_nine_steps_of_the_design(self):
        self.assertEqual(firstrun.STEPS, ("welcome", "game", "runtimes", "capture", "runner", "profile", "save",
                                          "flight_check", "done"))
        found = firstrun.steps(self.cfg)
        self.assertEqual([item["id"] for item in found], list(firstrun.STEPS))
        for item in found:
            self.assertEqual(set(item), {"id", "title", "state", "detail", "required", "skip"})
            self.assertIn(item["state"], ("done", "todo", "optional", "blocked"))
            self.assertIsInstance(item["detail"], str)

    def test_a_fresh_fake_setup(self):
        states = self.states()
        self.assertEqual(states["welcome"], "done")
        self.assertEqual((states["game"], states["runtimes"]), ("optional", "optional"))
        self.assertEqual(states["capture"], "done")
        self.assertEqual(states["runner"], "done", "fake mode has its stand-in runners")
        # The fake runner needs no title profile and no save: optional, as Home's readiness says (one verdict).
        self.assertEqual((states["profile"], states["save"]), ("optional", "optional"))
        self.assertEqual(states["flight_check"], "optional")
        self.assertEqual(states["done"], "todo")
        self.assertEqual(firstrun.missing_steps(self.cfg), [])
        found = {item["id"]: item for item in firstrun.steps(self.cfg)}
        self.assertIn(firstrun.FAKE_NOT_NEEDED, found["profile"]["detail"])
        self.assertFalse(found["save"]["required"])

    def test_unknown_steps_and_actions(self):
        self.refused("not_found", "launch")
        self.refused("invalid", "welcome", {"action": "format_disk"})
        self.refused("invalid", "save", {"action": 3})


class DataFolder(Base):
    """Step 1: a data folder that breaks the path rules is refused with the rule named."""

    def test_the_default_folder_passes(self):
        result = self.act("welcome")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["source"], "default")
        self.assertEqual(result["proposal"], paths.propose_data_dir())

    def test_a_folder_with_a_space_is_refused_with_the_rule(self):
        error = self.refused("invalid", "welcome", {"action": "choose_data_dir",
                                                    "path": os.path.join(self.root, "my data")})
        self.assertEqual(str(error), "%s. Choose another folder, such as %s" % (
            paths.rule_sentence(os.path.join(self.root, "my data")), paths.propose_data_dir()))
        self.assertTrue(error.extra["problems"])
        self.assertEqual(error.extra["proposal"], paths.propose_data_dir())
        self.assertFalse(os.path.exists(os.path.join(self.root, "my data")))
        self.assertIsNone(self.cfg.get("runs_dir"))

    def test_other_rules(self):
        for path, words in ((os.path.join(self.root, "däta"), "has a special letter (such as ö) in it. Choose another "
                             "folder, such as "), ("relative\\folder", "full path"),
                            ("", "no folder"), (os.path.join(self.root, "x" * 200), "is too long for the files")):
            with self.subTest(path=path[-30:]):
                error = self.refused("invalid", "welcome", {"action": "choose_data_dir", "path": path})
                self.assertIn(words, str(error))

    def test_a_good_folder_is_made_and_used(self):
        chosen = os.path.join(self.root, "rbench-data")
        result = self.act("welcome", {"action": "choose_data_dir", "path": chosen})
        self.assertEqual(result["chosen"], chosen)
        self.assertTrue(result["made"])
        self.assertTrue(os.path.isdir(chosen))
        self.assertEqual(self.cfg["runs_dir"], os.path.join(chosen, "runs"))
        self.assertEqual(self.cfg["library_dir"], os.path.join(chosen, "library"))
        self.assertFalse(result["saved"], "a configuration made by hand changes in memory only")
        folders = {item["folder"]: item["problems"] for item in result["folders"]}
        self.assertEqual((folders["runs"], folders["library"]), ([], []))

    def test_the_choice_is_saved_in_settings_json(self):
        environ = dict(os.environ, RBENCH_DATA_ROOT=self.work)
        environ.pop("RBENCH_CONFIG", None)
        cfg = config.load_config(environ=environ)
        cfg["fake"] = True
        chosen = os.path.join(self.root, "rbench-data")
        result = firstrun.act(cfg, "welcome", {"action": "choose_data_dir", "path": chosen}, self.emitter,
                              registry=self.registry)
        self.assertTrue(result["saved"])
        with open(os.path.join(self.work, "settings.json"), encoding="utf-8") as handle:
            written = json.load(handle)
        self.assertEqual(written["runs_dir"], os.path.join(chosen, "runs"))
        self.assertEqual(written["library_dir"], os.path.join(chosen, "library"))
        self.assertEqual(written["snapshots_dir"], os.path.join(chosen, "snapshots"))
        self.assertEqual(written["play_dir"], os.path.join(chosen, "play"))

    def test_a_folder_that_holds_other_files_or_current_runs_is_refused(self):
        full = os.path.join(self.root, "full")
        os.makedirs(full)
        with open(os.path.join(full, "notes.txt"), "w") as handle:
            handle.write("x")
        self.assertIn("not empty", str(self.refused("refused", "welcome", {"action": "choose_data_dir",
                                                                            "path": full})))
        os.makedirs(os.path.join(paths.runs_dir(self.cfg), "20261102T090000Z-alder-a"))
        with open(os.path.join(paths.runs_dir(self.cfg), "20261102T090000Z-alder-a", "run.json"), "w") as handle:
            handle.write("{}")
        error = self.refused("refused", "welcome", {"action": "choose_data_dir",
                                                    "path": os.path.join(self.root, "fresh")})
        self.assertIn("\"Move\" in Settings, Folders", str(error))

    def test_a_data_root_with_a_space_is_reported(self):
        cfg = core_support.fake_config(os.path.join(self.root, "with space"))
        result = firstrun.check_paths(cfg)
        self.assertFalse(result["ok"])
        self.assertTrue(result["problem"])
        state = {item["id"]: item for item in firstrun.steps(cfg)}["welcome"]
        self.assertEqual(state["state"], "todo")

    def test_changing_the_folder_waits_for_a_play(self):
        self.registry.start_task("play", tasks.simulated(seconds=30))
        error = self.refused("busy", "welcome", {"action": "choose_data_dir",
                                                 "path": os.path.join(self.root, "rbench-data")})
        self.assertIn("not possible now: a game that Play started is running", str(error))

    def test_changing_the_folder_waits_for_a_launcher(self):
        """It writes into its folder below the main saves, which is copied; one that the user chose does not."""
        from rbench import launchers
        choose = ("busy", "welcome", {"action": "choose_data_dir", "path": os.path.join(self.root, "rbench-data")})
        task = self.registry.start_task("launcher", tasks.simulated(seconds=30))
        no = "Changing the data folder is not possible now: "
        self.assertEqual(str(self.refused(*choose)), no + "a launcher is being made ready. Try again when that is done")
        self.registry.cancel_task(task)
        self.registry.wait(task, 30)
        copy = os.path.join(paths.play_dir(self.cfg), "rowan", "launcher", "1")
        os.makedirs(copy)
        self.cfg["fake"] = False
        with mock.patch.object(launchers, "_processes", lambda: [(4711, os.path.join(copy, "bin", "rowan.exe"))]):
            self.assertEqual(str(self.refused(*choose)), no + "the launcher of rowan, or a game from its folder, is "
                                                              "open. Close it first")
        with mock.patch.object(launchers, "running", return_value=[]) as asked:
            self.act(*choose[1:])
        self.assertEqual(asked.call_args.kwargs, {"chosen": False})

    def test_the_private_folder(self):
        folder = os.path.join(self.root, "private", "rbench-data")
        self.assertTrue(firstrun.make_private_folder(folder))
        self.assertTrue(os.path.isdir(folder))
        self.assertFalse(firstrun.make_private_folder(folder), "a folder that exists is left as it is")
        with open(os.path.join(folder, "probe.txt"), "w") as handle:
            handle.write("this user can write here")
        if sys.platform == "win32":
            for made in (folder, os.path.dirname(folder)):           # the missing parent is made private too
                self.assertEqual(paths.access_check(made)["problems"], [], made)

    def test_sizes_and_open_folder(self):
        runs = paths.runs_dir(self.cfg)
        os.makedirs(os.path.join(runs, "r1"))
        with open(os.path.join(runs, "r1", "frames.csv"), "wb") as handle:
            handle.write(b"x" * 1000)
        result = self.act("welcome", {"action": "check_paths", "sizes": True})
        self.assertEqual(result["sizes"]["runs"], 1000)
        self.assertGreaterEqual(result["sizes"]["data"], 1000)
        self.assertEqual(result["sizes"]["library"], 0)
        self.assertNotIn("sizes", self.act("welcome"))
        bridge = hostbridge.NullBridge()
        opened = firstrun.act(self.cfg, "welcome", {"action": "open_folder", "folder": "runs"}, self.emitter,
                              bridge=bridge, registry=self.registry)
        self.assertEqual((opened["opened"], bridge.calls), ("runs", [("open_path", runs)]))
        self.assertEqual(firstrun.act(self.cfg, "welcome", {"action": "open_folder", "folder": "data"}, self.emitter,
                                      bridge=bridge, registry=self.registry)["path"], self.work)
        for folder, code in (("windows", "invalid"), ("library", "not_found")):
            with self.assertRaises(firstrun.SetupError) as caught:
                firstrun.act(self.cfg, "welcome", {"action": "open_folder", "folder": folder}, self.emitter,
                             bridge=bridge, registry=self.registry)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(len(bridge.calls), 2)
        self.refused("refused", "welcome", {"action": "open_folder", "folder": "runs"})     # no window

    def test_make_private_needs_a_chosen_folder(self):
        self.assertIn("default", str(self.refused("refused", "welcome", {"action": "make_private", "folder": "runs"})))
        self.assertIn("default", str(self.refused("refused", "welcome", {"action": "make_private",
                                                                          "folder": "snapshots"})))
        self.refused("invalid", "welcome", {"action": "make_private", "folder": "jobs"})
        self.cfg["runs_dir"] = os.path.join(self.root, "gone", "runs")
        self.refused("not_found", "welcome", {"action": "make_private", "folder": "runs"})


def files_of(folder):
    """{path below folder: bytes} of every file in it."""
    found = {}
    for base, _dirs, names in os.walk(folder):
        for name in names:
            with open(os.path.join(base, name), "rb") as handle:
                found[os.path.relpath(os.path.join(base, name), folder)] = handle.read()
    return found


def write_file(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
    return path


class RuleBreakingUserFolder(Base):
    """A user folder with a space and an umlaut: step 1 offers a folder with one press, and everything a runner is
    given lies there from then on. The settings are a real settings.json, read again as at the next start."""

    def setUp(self):
        super().setUp()
        self.work = os.path.join(self.root, "J\u00f6rg M\u00fcller", "rbench")
        os.makedirs(self.work)
        self.environ = dict(os.environ, RBENCH_DATA_ROOT=self.work)
        self.environ.pop("RBENCH_CONFIG", None)
        self.cfg = self.load()
        # Made one private level deep, so the folder above is known (see DataFolderAccess).
        firstrun.make_private_folder(os.path.join(self.root, "p"))
        self.chosen = os.path.join(self.root, "p", "data")
        never = mock.Mock(side_effect=AssertionError("step 1 deletes nothing"))
        for target, name, value in ((paths, "propose_data_dir", lambda environ=None: self.chosen),
                                    (library, "trash", never)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def load(self):
        cfg = config.load_config(environ=self.environ)
        cfg["fake"] = True
        return cfg

    def press(self, path=None):
        """The one press of step 1 ("Use <folder>"), and the end of its task when it has one."""
        answer = self.act("welcome", {"action": "choose_data_dir",
                                      "path": path or self.act("welcome")["proposal"]})
        if answer.get("task"):
            done = self.registry.wait(answer["task"], 60)
            self.assertEqual(done["status"], "ok", done)
            return dict(done["result"], task=answer["task"])
        return answer

    def fill(self, library_too=False):
        """What such a user can have already: a save and a profile in use, a Play once folder, a main save with a
        backup, and a save with a backup that alder has for itself; library_too: also a run and a runner in the default
        folders."""
        data = self.copy_fixture_data()
        self.act("save", {"action": "use", "folder": data, "container": MANUAL_SLOT})
        self.act("profile", {"action": "use", "path": data})
        shutil.copytree(data, os.path.join(self.work, "snapshots", "play", "20261201T100000Z-alder", "data"))
        playthrough.begin(self.cfg, "alder", {"folder": data})
        self.assertTrue(playthrough.backup(self.cfg, "alder"))
        playthrough.begin(self.cfg, playthrough.MAIN, {"folder": data})
        self.assertTrue(playthrough.backup(self.cfg, playthrough.MAIN))
        os.makedirs(os.path.join(self.work, "play", "alder", "data", "storage"))
        if library_too:
            write_file(os.path.join(self.work, "library", "library.json"), b"{}")
            write_file(os.path.join(self.work, "runs", "20261201T100000Z-alder-a", "run.json"), b"{}")

    def fails(self, status="failed"):
        """The one press of step 1, with a copy that ends so: its message."""
        answer = self.act("welcome", {"action": "choose_data_dir", "path": self.chosen})
        done = self.registry.wait(answer["task"], 60)
        self.assertEqual(done["status"], status, done)
        return done["message"]

    def stuck(self):
        """The settings as an rbench before this one left them: runs and library chosen, a runner in the library."""
        write_file(os.path.join(self.chosen, "library", "runners", "my-alder", "runner.json"), b"{}")
        os.makedirs(os.path.join(self.chosen, "runs"))
        write_file(os.path.join(self.work, "settings.json"), json.dumps({
            "schema": "rbench-settings-1", "runs_dir": os.path.join(self.chosen, "runs"),
            "library_dir": os.path.join(self.chosen, "library")}).encode())
        self.cfg = self.load()

    def assert_all_there(self):
        """Step 1 is good, also after the next start, and the save, the profile and the main save are where they
        were."""
        for cfg in (self.cfg, self.load()):
            checked = firstrun.check_paths(cfg)
            self.assertTrue(checked["ok"], checked)
            for name in paths.FOLDER_WORDS:
                self.assertEqual(paths.folder_dir(cfg, name), os.path.join(self.chosen, name))
            for what, record in save.active(cfg).items():
                self.assertEqual(save.verify_snapshot(record), [], what)
            found = playthrough.status(cfg, "alder")
            for which in ("main", "own"):
                self.assertTrue(found[which]["newest"], which)
                self.assertEqual(len(found[which]["backups"]), 1, which)
            self.assertTrue(os.path.isdir(os.path.join(playthrough.data_dir(cfg, "alder"), "storage")),
                            "an empty folder is taken along too")
            self.assertEqual(firstrun._latest_play_folder(cfg, "alder"), os.path.join(
                self.chosen, "snapshots", "play", "20261201T100000Z-alder", "data"))
        self.assertEqual(self.states()["welcome"], "done")
        self.assertFalse(os.path.exists(os.path.join(self.chosen, firstrun.MOVING)))
        self.assertFalse(core_support.lock_exists(self.work))

    def test_a_new_user_gets_from_step_1_to_a_finished_flight(self):
        first = next(item for item in firstrun.steps(self.cfg) if item["required"] and item["state"] != "done")
        self.assertEqual(first["id"], "welcome")
        checked = self.act("welcome")
        self.assertEqual((checked["ok"], checked["breaks_rule"], checked["proposal"]), (False, True, self.chosen))
        self.assertIn("%s has a space and a special letter" % self.work, checked["problem"])
        self.assertEqual(checked["problem"].count(". "), 0, "one sentence")
        self.assertIn("Welcome", str(self.refused("refused", "done")))
        with self.assertRaises(runone.PlayRefused) as caught:
            runone.play_once(self.cfg, "alder", out=io.StringIO())
        self.assertIn("Step 1 of the setup", str(caught.exception))

        pressed = self.press()
        self.assertEqual((pressed["ok"], pressed["made"], pressed["chosen"]), (True, True, self.chosen))
        self.assertNotIn("task", pressed, "there is nothing to copy")
        data = self.copy_fixture_data()
        self.act("save", {"action": "use", "folder": data, "container": MANUAL_SLOT})
        self.act("profile", {"action": "use", "path": data})
        states = self.states()
        self.assertEqual((states["welcome"], states["profile"], states["save"]), ("done", "done", "done"))
        self.assertTrue(self.act("done")["setup_done"])
        self.cfg = self.load()
        self.assertTrue(self.cfg["setup_done"])

        real_start = jobs.start
        with core_support.stub_modules(), mock.patch.object(jobs, "start", lambda cfg, request, emitter, **more:
                                                            real_start(cfg, request, emitter, out=io.StringIO())):
            self.act("flight_check", {"action": "run", "runner": "alder"})
            self.assertTrue(jobs.wait(240))
        flown = os.listdir(os.path.join(self.chosen, "runs"))
        self.assertEqual(len(flown), 1)
        with open(os.path.join(self.chosen, "runs", flown[0], "run.json"), encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(record["status"], "complete", record.get("errors"))
        self.assertEqual([name for name in paths.FOLDER_WORDS if os.path.exists(os.path.join(self.work, name))], [],
                         "nothing that a runner is given was made in the user's folder")

    def test_every_folder_a_runner_is_given_lies_in_the_chosen_folder(self):
        self.fill()
        self.press()
        given = []

        def spy(cfg, command, env, *_more):
            given.append({name: env[name] for name in ("LARP_DATA_DIR", "LARP_CACHE_DIR")})
            raise OSError("the runner is not started in this test")

        with mock.patch.object(runone, "spawn_process", spy):
            main = functools.partial(firstrun.start_main_play, self.cfg, "alder", None, self.emitter, self.registry)
            for start in (lambda: self.act("save", {"action": "play", "runner": "alder"}),
                          lambda: firstrun.start_play(self.cfg, "alder", None, "profile", self.emitter, self.registry),
                          main, lambda: main("own")):
                self.registry.wait(start()["task"], 60)
        self.assertEqual(len(given), 4, "each of the four plays came to the start of the runner")
        for folder in [folder for item in given for folder in item.values()]:
            self.assertEqual(paths.check_path(folder), [])
            self.assertTrue(folder.startswith(self.chosen + os.sep), folder)

    def test_a_user_who_is_stuck_today_presses_again(self):
        self.stuck()
        self.fill()
        old = os.path.join(self.work, "snapshots"), os.path.join(self.work, "play")
        before = [files_of(folder) for folder in old]
        active = self.cfg["save"]["active"], self.cfg["profile"]["active"]
        checked = self.act("welcome")
        self.assertEqual((checked["ok"], checked["breaks_rule"], checked["proposal"]), (False, True, self.chosen))
        with mock.patch.object(paths, "propose_data_dir", return_value=os.path.join(self.root, "p", "other")):
            self.assertEqual(self.act("welcome")["proposal"], self.chosen, "the folder that was chosen before")
        pressed = self.press()
        self.assertEqual(pressed["message"], "%s now holds what was in the old folders snapshots and play in %s. The "
                         "old folders were left as they were: you can delete them once you see that everything is "
                         "there." % (self.chosen, self.work))
        self.assert_all_there()
        self.assertEqual([files_of(os.path.join(self.chosen, name)) for name in ("snapshots", "play")], before)
        self.assertEqual([files_of(folder) for folder in old], before, "nothing of the old data is deleted")
        self.assertEqual((self.cfg["save"]["active"], self.cfg["profile"]["active"]), active)
        self.assertTrue(os.path.isfile(os.path.join(self.chosen, "library", "runners", "my-alder", "runner.json")))
        # The same folder once more: it is full now, and nothing is to do.
        self.assertTrue(self.press(self.chosen)["ok"])
        self.assert_all_there()

    def test_a_chosen_folder_with_the_users_own_files_can_be_chosen_again(self):
        self.stuck()
        self.fill()
        write_file(os.path.join(self.chosen, "notes.txt"))
        with mock.patch.object(paths, "access_problems", side_effect=lambda path, user_sid=None: (
                ["others may change it"] if path == self.chosen else [])):
            # Making it private would take the notes from the others: not offered, and not asked.
            self.assertEqual(self.act("welcome")["proposal"], self.chosen + "-2")
            self.assertIn("is not empty", str(self.refused("refused", "welcome", {
                "action": "choose_data_dir", "path": self.chosen})))
        self.press()
        self.assert_all_there()

    def test_a_whole_drive_is_never_the_data_folder(self):
        # "Move" in Settings takes the runs and the library to folders directly on a drive.
        drive = os.path.abspath(os.sep)
        self.cfg.update(runs_dir=os.path.join(drive, "runs"), library_dir=os.path.join(drive, "library"))
        self.assertEqual(self.act("welcome")["proposal"], self.chosen)
        self.assertIn("is not empty", str(self.refused("refused", "welcome", {"action": "choose_data_dir",
                                                                              "path": drive})))
        with mock.patch.object(firstrun, "_other_files", return_value=[]):
            self.assertEqual(self.act("welcome")["proposal"], self.chosen, "also when nothing else lies on it")

    def test_a_folder_of_the_user_is_never_taken_for_a_copy(self):
        for stuck in (False, True):
            with self.subTest(stuck=stuck):
                if stuck:
                    self.stuck()
                theirs = write_file(os.path.join(self.chosen, firstrun.MOVING, "photos", "house.jpg"))
                self.assertEqual(self.act("welcome")["proposal"], self.chosen + "-2")
                self.assertIn("is not empty", str(self.refused("refused", "welcome", {
                    "action": "choose_data_dir", "path": self.chosen})))
                self.assertTrue(os.path.isfile(theirs))
                shutil.rmtree(self.chosen)

    def test_a_user_who_went_on_past_step_1_takes_everything_along(self):
        self.fill(library_too=True)
        self.press()
        self.assert_all_there()
        self.assertTrue(os.path.isfile(os.path.join(self.chosen, "library", "library.json")))
        self.assertEqual(os.listdir(paths.runs_dir(self.cfg)), ["20261201T100000Z-alder-a"])

    def test_folders_that_can_be_used_stay_where_they_are(self):
        # Runs and library lie in two other good folders and hold files: only the rest goes to the new folder.
        for name in ("runs", "library"):
            firstrun.make_private_folder(os.path.join(self.root, "good-" + name))
            write_file(os.path.join(self.root, "good-" + name, "x", "run.json"))
            self.cfg[name + "_dir"] = os.path.join(self.root, "good-" + name)
        self.fill()
        self.press()
        self.assertEqual((paths.runs_dir(self.cfg), paths.library_dir(self.cfg)),
                         (os.path.join(self.root, "good-runs"), os.path.join(self.root, "good-library")))
        self.assertEqual((paths.snapshots_dir(self.cfg), paths.play_dir(self.cfg)),
                         (os.path.join(self.chosen, "snapshots"), os.path.join(self.chosen, "play")))
        self.assertEqual(self.states()["save"], "done")

    def test_what_is_not_taken_along(self):
        # Files that others may have changed, and data whose folders only a configuration file of the old form names.
        loose = os.path.join(self.root, "my data", "library")
        write_file(os.path.join(loose, "library.json"))
        self.cfg["library_dir"] = loose
        with mock.patch.object(paths, "access_problems",
                               side_effect=lambda path, user_sid=None: ["others may"] if path == loose else []):
            self.assertIn("already holds files", str(self.refused("refused", "welcome", {
                "action": "choose_data_dir", "path": self.chosen})))
        self.cfg = self.load()
        self.fill()
        self.cfg["_settings_path"] = None
        self.assertIn("never writes this configuration file", str(self.refused("refused", "welcome", {
            "action": "choose_data_dir", "path": self.chosen})))
        self.assertFalse(os.path.exists(self.chosen))

    def assert_nothing_changed(self, before):
        self.assertEqual(files_of(self.work), before)
        self.assertEqual(files_of(self.chosen), {})
        for cfg in (self.cfg, self.load()):
            self.assertEqual([cfg[key] for key in config.FOLDER_KEYS], [None] * 4)

    def test_a_copy_that_ends_early_changes_nothing_and_can_be_tried_again(self):
        self.fill(library_too=True)
        before = files_of(self.work)
        real_hash, real_save, hashed = fetch.sha256_file, config.save_cfg_settings, []

        def broken(path):
            hashed.append(path)
            return "0" * 64 if len(hashed) == 5 else real_hash(path)

        def full_disk(cfg, partial=None):
            if partial and "play_dir" in partial:
                raise OSError("no space")
            return real_save(cfg, partial)

        def cancelled(pairs, progress=None, cancel=None):
            cancel.set()
            return real_copy(pairs, progress, cancel)

        real_copy = library.copy_folders
        for target, name, value, status in ((fetch, "sha256_file", broken, "failed"),
                                            (config, "save_cfg_settings", full_disk, "failed"),
                                            (library, "copy_folders", cancelled, "cancelled")):
            with self.subTest(name=name):
                with mock.patch.object(target, name, value):
                    self.fails(status)
                self.assert_nothing_changed(before)
                self.assertFalse(core_support.lock_exists(self.work))
        write_file(os.path.join(self.chosen, firstrun.MOVING, "play", "alder", "half"))     # rbench was ended
        self.press()
        self.assert_all_there()
        self.assertFalse(os.path.exists(os.path.join(self.chosen, "play", "alder", "half")))

    def test_what_the_chosen_folder_holds_already_is_kept(self):
        # rbench was installed anew, or an older one was used in between: the chosen folder has data of its own.
        self.fill()
        theirs = write_file(os.path.join(self.chosen, "play", "alder", "data", "7952987A", "saves", "x"), b"kept")
        write_file(os.path.join(self.chosen, "play", "birch", "data", "7952987A", "saves", "y"))
        shared = os.path.join(self.chosen, "play", playthrough.MAIN)
        write_file(os.path.join(shared, "20260101T000000Z", "data", "7952987A", "saves", "z"))
        write_file(os.path.join(shared, "main.json"), b'{"save": "20260101T000000Z"}')
        old_save = write_file(os.path.join(self.chosen, "snapshots", "saves", "own-0123456789ab", "record"))
        pressed = self.press()
        self.assertEqual(pressed["message"], "%s already held a main save and the save or settings of alder, and "
                         "rbench uses what was there. Keep the old data (snapshots and play in %s): what was not taken "
                         "along is only there." % (self.chosen, self.work))
        self.assertEqual(playthrough.main_id(self.load()), "20260101T000000Z")
        self.assertTrue(playthrough.exists(self.load(), "birch"))
        with open(theirs, "rb") as handle:
            self.assertEqual(handle.read(), b"kept")
        self.assertTrue(os.path.isfile(old_save))
        self.assertEqual(self.states()["save"], "done")
        self.assertTrue(os.path.isdir(os.path.join(self.work, "play", "alder", "data")), "the other one is not lost")

    def test_settings_that_a_cut_play_left_beside_the_main_save_go_with_their_runner(self):
        # The chosen folder has a main save already, so the old one stays behind with all that lies beside it.
        self.fill()
        settings = os.path.join("7952987A", "settings.ini")
        write_file(os.path.join(playthrough.data_dir(self.cfg, "alder"), settings), b"alder's")
        playthrough.before_session(self.cfg, playthrough.MAIN, "alder", lambda text: None)
        shared = os.path.join(self.chosen, "play", playthrough.MAIN)
        write_file(os.path.join(shared, "20260101T000000Z", "data", "7952987A", "saves", "z"))
        write_file(os.path.join(shared, "main.json"), b'{"save": "20260101T000000Z"}')
        self.press()
        with open(os.path.join(playthrough.data_dir(self.load(), "alder"), settings), "rb") as handle:
            self.assertEqual(handle.read(), b"alder's")

    def test_what_cannot_be_read_stops_the_copy_and_is_named(self):
        self.fill(library_too=True)
        runners = os.path.join(self.work, "library", "runners")
        write_file(os.path.join(runners, "my-alder", "runner.json"))
        before = files_of(self.work)
        run = os.path.join(self.work, "runs", "20261201T100000Z-alder-a", "run.json")

        def denied(real, wanted):
            def function(path=".", *args, **kwargs):
                if os.path.normcase(str(path)) == os.path.normcase(wanted):
                    raise PermissionError(13, "Access is denied", str(path))
                return real(path, *args, **kwargs)
            return function

        for target, name, real, path in ((os, "scandir", os.scandir, runners), (library, "open", open, run)):
            with self.subTest(path=path), mock.patch.object(target, name, denied(real, path), create=True):
                self.assertEqual(self.fails(), "%s cannot be read (Access is denied). Nothing was changed: rbench "
                                 "still uses the old folder" % path)
            self.assert_nothing_changed(before)
        # Nobody knows whether a folder that cannot be read at all is empty.
        play = os.path.join(self.work, "play")
        with mock.patch.object(os, "scandir", denied(os.scandir, play)):
            self.assertIn("%s cannot be read" % play, str(self.refused("refused", "welcome", {
                "action": "choose_data_dir", "path": self.chosen})))
        self.assert_nothing_changed(before)

    def link(self, target, path):
        try:
            os.symlink(target, path, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("this account may not make links")

    def test_a_link_in_the_old_data_is_not_left_out_without_a_word(self):
        elsewhere = os.path.join(self.root, "elsewhere")
        link = os.path.join(self.work, "runs", "20261202T100000Z-alder-a")
        write_file(os.path.join(elsewhere, "run.json"))
        os.makedirs(os.path.dirname(link))
        self.link(elsewhere, link)
        self.assertIn("%s is a link to another folder" % link, self.fails())      # also when it is all there is
        self.assertIsNone(self.cfg["runs_dir"])
        os.unlink(link)
        self.assertTrue(self.press()["ok"], "the way out that the sentence names")

    def test_a_runner_library_in_the_chosen_folder_is_not_mixed_with_the_one_taken_along(self):
        # "Move" in Settings was ended while it copied, or another rbench used the folder.
        self.fill(library_too=True)
        before = files_of(self.work)
        half = write_file(os.path.join(self.chosen, "library", "runners", "my-alder", "runner.json"), b"half")
        self.assertEqual(self.act("welcome")["proposal"], self.chosen + "-2")
        error = str(self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen}))
        self.assertIn("%s holds a runner library already" % self.chosen, error)
        self.assertIn("such as %s-2" % self.chosen, error)
        spaced = {"action": "choose_data_dir", "path": os.path.join(self.root, "my data")}
        self.assertIn("such as %s-2" % self.chosen, str(self.refused("invalid", "welcome", spaced)))
        self.assertEqual(files_of(self.work), before)
        self.press()
        self.assertEqual(files_of(paths.library_dir(self.cfg)), files_of(os.path.join(self.work, "library")))
        self.assertTrue(os.path.isfile(half))

    def test_the_same_folder_by_another_spelling_is_not_another_one(self):
        self.fill(library_too=True)
        before = files_of(self.work)
        self.link(self.work, self.chosen)
        with mock.patch.object(firstrun, "_other_files", return_value=[]), \
                mock.patch.object(paths, "access_problems", return_value=[]):
            pressed = self.press(self.chosen)
            self.assertNotIn("task", pressed, "there is nothing to copy")
            self.assert_all_there()
        after = files_of(self.work)
        self.assertNotEqual(after.pop("settings.json"), before.pop("settings.json"))
        self.assertEqual(after, before)

    def test_a_chosen_folder_in_an_old_one_or_around_it_is_refused(self):
        self.fill(library_too=True)
        inner, around = os.path.join(self.work, "play", "new"), os.path.join(self.root, "p", "around")
        os.makedirs(inner)
        self.cfg["runs_dir"] = os.path.join(around, "my runs")
        write_file(os.path.join(around, "my runs", "20261201T100000Z-alder-a", "run.json"))
        self.link(inner, self.chosen)
        before = files_of(self.root)
        with mock.patch.object(firstrun, "_other_files", return_value=[]):
            for path, old in ((self.chosen, os.path.join(self.work, "play")), (around, self.cfg["runs_dir"])):
                error = str(self.refused("refused", "welcome", {"action": "choose_data_dir", "path": path}))
                self.assertIn("%s and the old folder %s lie one inside the other" % (path, old), error)
            self.assertEqual(self.act("welcome")["proposal"], self.chosen + "-2")
        self.assertEqual(files_of(self.root), before)

    def test_a_folder_on_a_drive_that_is_not_connected_makes_way_for_the_chosen_one(self):
        self.assertFalse(firstrun._away(self.root))
        free = [letter + ":\\" for letter in "ZYXWVUTSRQPON" if not os.path.exists(letter + ":\\")]
        if sys.platform == "win32" and free:
            self.assertTrue(firstrun._away(free[0] + "bench\\runs"))
        self.fill()
        gone = os.path.join(self.root, "drive")
        self.cfg.update({name + "_dir": os.path.join(gone, name) for name in ("runs", "library")})
        walked = library.walk_data

        def unreadable(folder):                     # as Windows answers for a network drive that is gone
            if folder.startswith(gone):
                raise library.LibraryError("%s cannot be read" % folder)
            return walked(folder)

        with mock.patch.object(firstrun, "_away", side_effect=lambda path: path.startswith(gone)), \
                mock.patch.object(library, "walk_data", unreadable):
            self.assertEqual(self.act("welcome")["proposal"], self.chosen, "not the folder that is gone")
            self.press()
        self.assert_all_there()

    def test_nothing_uses_the_saves_while_they_are_copied(self):
        self.fill()
        data = os.path.join(self.root, "runner-data")
        copying, go_on = threading.Event(), threading.Event()
        self.addCleanup(go_on.set)
        real_copy = library.copy_folders

        def slow(*args):
            copying.set()
            go_on.wait(60)
            return real_copy(*args)

        with mock.patch.object(library, "copy_folders", slow):
            answer = self.act("welcome", {"action": "choose_data_dir", "path": self.chosen})
            self.assertTrue(copying.wait(30))
            self.assertEqual(lock.lock_state(lock.lock_path(self.work))[0], "live", "a run in a console waits too")
            for step, payload in (("save", {"action": "use", "folder": data, "container": MANUAL_SLOT}),
                                  ("profile", {"action": "use", "path": data}),
                                  ("save", {"action": "play", "runner": "alder"}),
                                  ("welcome", {"action": "choose_data_dir", "path": self.chosen}),
                                  ("flight_check", {"action": "run", "runner": "alder"})):
                with self.subTest(step=step, action=payload["action"]):
                    self.assertIn("a data folder is being moved", str(self.refused("busy", step, payload)))
            with self.assertRaises(firstrun.SetupError):
                firstrun.start_main_play(self.cfg, "alder", None, self.emitter, self.registry)
            with self.assertRaises(playthrough.PlaythroughError):
                playthrough.restore(self.cfg, "alder", playthrough.backups(self.cfg, "alder")[0]["id"])
            go_on.set()
            self.assertEqual(self.registry.wait(answer["task"], 60)["status"], "ok")
        self.assert_all_there()

    def test_the_data_folder_waits_for_what_writes_into_the_library(self):
        for kind, words in (("runtimes", "a download is running"), ("updates", "rbench is looking for updates")):
            task = self.registry.start_task(kind, tasks.simulated(seconds=30))
            self.assertEqual(str(self.refused("busy", "welcome", {"action": "choose_data_dir", "path": self.chosen})),
                             "Changing the data folder is not possible now: %s. Try again when that is done" % words)
            self.registry.cancel_task(task)
            self.registry.wait(task, 30)

    def test_the_offer_is_a_folder_that_can_be_used(self):
        # The first folder is another user's (Windows does not list it), the second holds files of the user's own.
        write_file(os.path.join(self.chosen + "-2", "notes.txt"))
        os.makedirs(self.chosen)
        real = os.listdir

        def listdir(path="."):
            if os.path.normcase(str(path)) == os.path.normcase(self.chosen):
                raise PermissionError(13, "Access is denied", self.chosen)
            return real(path)

        with mock.patch.object(firstrun.os, "listdir", listdir):
            self.assertEqual(self.act("welcome")["proposal"], self.chosen + "-3")
            error = self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen})
        self.assertIn("another user of this PC", str(error))
        self.assertIn(self.chosen + "-3", str(error))


class GoodUserFolder(Base):
    """A PC whose folders can be used sees no change."""

    def test_an_old_settings_file_and_moved_runs(self):
        environ = dict(os.environ, RBENCH_DATA_ROOT=self.work)
        environ.pop("RBENCH_CONFIG", None)
        moved = os.path.join(self.root, "moved", "runs")
        firstrun.make_private_folder(moved)
        write_file(os.path.join(self.work, "settings.json"),
                   json.dumps({"schema": "rbench-settings-1", "runs_dir": moved}).encode())
        self.cfg = config.load_config(environ=environ)
        self.cfg["fake"] = True
        self.assertEqual(self.cfg["_unknown_keys"], [])
        self.assertEqual((paths.snapshots_dir(self.cfg), paths.play_dir(self.cfg)),
                         (os.path.join(self.work, "snapshots"), os.path.join(self.work, "play")))
        checked = self.act("welcome")
        self.assertEqual((checked["ok"], checked["breaks_rule"], checked["source"]), (True, False, "chosen"), checked)

    def test_a_chosen_folder_that_others_may_change_is_not_offered_as_the_new_one(self):
        self.cfg.update({name + "_dir": os.path.join(self.root, "d", name) for name in ("runs", "library")})
        with mock.patch.object(paths, "access_problems", return_value=["others may change it"]):
            checked = self.act("welcome")
        self.assertEqual((checked["ok"], checked["breaks_rule"], checked["proposal"]),
                         (False, False, paths.propose_data_dir()))
        self.assertIn("runs folder", checked["problem"])

    def test_snapshots_that_can_be_used_stay_when_a_folder_is_chosen(self):
        data = self.copy_fixture_data()
        self.act("save", {"action": "use", "folder": data, "container": MANUAL_SLOT})
        chosen = os.path.join(self.root, "rbench-data")
        result = self.act("welcome", {"action": "choose_data_dir", "path": chosen})
        self.assertNotIn("task", result)
        self.assertEqual(paths.snapshots_dir(self.cfg), os.path.join(self.work, "snapshots"))
        self.assertEqual(paths.play_dir(self.cfg), os.path.join(chosen, "play"))
        self.assertEqual(self.states()["save"], "done")


def icacls(*args):
    """Run Windows' icacls on a test folder; False when it refused (no right to set an owner, ...)."""
    try:
        return subprocess.run(["icacls"] + list(args), capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


AUTHENTICATED_USERS, LOCAL_SERVICE = "S-1-5-11", "S-1-5-19"


class DataFolderAccess(Base):
    """Step 1 on Windows: a folder that exists is used only when nobody but the user, SYSTEM and Administrators
    may change it, or after the user said yes to new, private permissions (SEC-3). The folders are made two
    private levels deep, so the folder above is known; icacls loosens them as Explorer's "New folder" on a drive
    would."""

    def setUp(self):
        if sys.platform != "win32":
            self.skipTest("Windows access lists")
        if not shutil.which("icacls"):
            self.skipTest("icacls is not on this PC")
        super().setUp()
        above = os.path.join(self.root, "a", "b")
        firstrun.make_private_folder(above)
        self.above = above
        self.chosen = os.path.join(above, "data")

    def loosen(self, folder):
        self.assertTrue(icacls(folder, "/grant", "*%s:(OI)(CI)M" % AUTHENTICATED_USERS, "/Q"))

    def choose(self, path, make_private=False):
        return self.act("welcome", {"action": "choose_data_dir", "path": path, "make_private": make_private})

    def test_a_folder_others_may_change_is_refused_then_made_private(self):
        os.makedirs(os.path.join(self.chosen, "runs", "old-run"))
        self.loosen(self.chosen)
        error = self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen})
        self.assertTrue(error.extra["can_make_private"])
        self.assertTrue(any("add, change or delete" in text for text in error.extra["access"]), error.extra)
        self.assertIn("other users of this PC", str(error))
        self.assertIsNone(self.cfg.get("runs_dir"), "nothing is used before the yes")
        self.assertEqual(paths.access_check(self.chosen)["writers"], [AUTHENTICATED_USERS], "nor changed")
        result = self.choose(self.chosen, make_private=True)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["made_private"])
        self.assertFalse(result["made"])
        self.assertEqual(self.cfg["runs_dir"], os.path.join(self.chosen, "runs"))
        for folder in (self.chosen, os.path.join(self.chosen, "runs"), os.path.join(self.chosen, "runs", "old-run")):
            found = paths.access_findings(paths.read_access(folder), None, paths.current_user_sid())
            self.assertEqual((found["owner"], found["writers"]), (None, []), folder)

    def test_a_new_folder_is_private_and_needs_no_question(self):
        result = self.choose(self.chosen)
        self.assertTrue((result["ok"], result["made"]) == (True, True), result)
        self.assertFalse(result["made_private"])
        self.assertEqual(paths.access_check(self.chosen)["problems"], [])

    def test_a_new_folder_where_others_may_replace_it_is_refused(self):
        self.loosen(self.above)                 # Modify on the folder itself: they may rename or delete it
        error = self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen,
                                                    "make_private": True})
        self.assertFalse(error.extra["can_make_private"])
        self.assertIn("others could replace it", str(error))
        self.assertFalse(os.path.exists(self.chosen))

    def test_a_folder_above_that_others_may_change_cannot_be_made_private(self):
        os.makedirs(self.chosen)
        self.loosen(self.above)
        error = self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen,
                                                    "make_private": True})
        self.assertIn("folder above", str(error))
        self.assertIsNone(self.cfg.get("runs_dir"))

    def test_files_of_another_owner_are_not_taken_over(self):
        library = os.path.join(self.chosen, "library")
        os.makedirs(library)
        planted = os.path.join(library, "planted.dll")
        with open(planted, "wb") as handle:
            handle.write(b"MZ")
        if not icacls(planted, "/setowner", "*%s" % LOCAL_SERVICE, "/Q"):
            self.skipTest("this account may not give a file another owner")
        self.addCleanup(icacls, planted, "/setowner", "*%s" % paths.SID_ADMINISTRATORS, "/Q")
        self.loosen(self.chosen)
        error = self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen,
                                                    "make_private": True})
        self.assertIn("someone else put it there", str(error))
        self.assertEqual(paths.access_check(self.chosen)["writers"], [AUTHENTICATED_USERS], "nothing was changed")
        self.assertIsNone(self.cfg.get("library_dir"))

    def test_an_empty_folder_of_another_owner_is_taken_over(self):
        os.makedirs(self.chosen)
        if not icacls(self.chosen, "/setowner", "*%s" % LOCAL_SERVICE, "/Q"):
            self.skipTest("this account may not give a folder another owner")
        self.addCleanup(icacls, self.chosen, "/setowner", "*%s" % paths.SID_ADMINISTRATORS, "/Q")
        error = self.refused("refused", "welcome", {"action": "choose_data_dir", "path": self.chosen})
        self.assertTrue(any("is owned by" in text for text in error.extra["access"]), error.extra)
        result = self.choose(self.chosen, make_private=True)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(paths.access_check(self.chosen)["owner"])

    def test_a_chosen_folder_is_checked_and_offered_the_fix(self):
        runs = os.path.join(self.chosen, "runs")
        os.makedirs(runs)
        self.cfg.update(runs_dir=runs, library_dir=os.path.join(self.chosen, "library"))
        self.assertTrue(self.act("welcome")["ok"])
        self.loosen(runs)
        result = self.act("welcome")
        self.assertFalse(result["ok"])
        self.assertIn("runs folder", result["problem"])
        self.assertEqual(result["private_offer"], [{"folder": "runs", "path": runs}])
        self.assertEqual(self.states()["welcome"], "todo")
        fixed = self.act("welcome", {"action": "make_private", "folder": "runs"})
        self.assertTrue(fixed["ok"], fixed)
        self.assertEqual((fixed["made_private"], fixed["private_offer"]), ("runs", []))
        self.assertEqual(self.states()["welcome"], "done")

    def test_the_snapshots_and_the_main_saves_are_checked_as_well(self):
        self.choose(self.chosen)
        for name in ("snapshots", "play"):
            folder = os.path.join(self.chosen, name)
            os.makedirs(folder)
            self.loosen(folder)
            result = self.act("welcome")
            self.assertEqual((result["ok"], result["breaks_rule"]), (False, False), result)
            self.assertEqual(result["private_offer"], [{"folder": name, "path": folder}])
            with self.assertRaises(firstrun.SetupError) as caught:
                self.choose(self.chosen)
            self.assertTrue(caught.exception.extra["can_make_private"])
            self.assertTrue(self.act("welcome", {"action": "make_private", "folder": name})["ok"])

    def test_the_offer_leaves_out_a_folder_of_another_owner(self):
        os.makedirs(self.chosen)
        if not icacls(self.chosen, "/setowner", "*%s" % LOCAL_SERVICE, "/Q"):
            self.skipTest("this account may not give a folder another owner")
        self.addCleanup(icacls, self.chosen, "/setowner", "*%s" % paths.SID_ADMINISTRATORS, "/Q")
        with mock.patch.object(paths, "propose_data_dir", return_value=self.chosen):
            self.assertEqual(firstrun._proposal({"work_dir": os.path.join(self.root, "my data")}), self.chosen + "-2")

    def test_what_is_taken_along_becomes_private(self):
        self.cfg = core_support.fake_config(os.path.join(self.root, "my data"))
        moved = write_file(os.path.join(self.cfg["work_dir"], "library", "runners", "alder", "alder.exe"), b"MZ")
        self.loosen(os.path.dirname(moved))
        with mock.patch.object(library, "trash", return_value=True):
            answer = self.choose(self.chosen)
            self.assertEqual(self.registry.wait(answer["task"], 60)["status"], "ok")
        self.assertTrue(self.act("welcome")["ok"])
        for folder in ("library", os.path.join("library", "runners", "alder"),
                       os.path.join("library", "runners", "alder", "alder.exe")):
            found = paths.access_findings(paths.read_access(os.path.join(self.chosen, folder)), None,
                                          paths.current_user_sid())
            self.assertEqual((found["owner"], found["writers"]), (None, []), folder)


class GameFile(Base):
    """Step 2: the picked game file is checked by its headers only."""

    def write(self, data, name=firstrun.GAME_EXE_NAME):
        path = os.path.join(self.root, "game", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        return path

    def test_the_supported_build_passes(self):
        result = firstrun.check_game(self.write(game_pe()))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["time_date_stamp"], "0x%08X" % firstrun.GAME_TIME_DATE_STAMP)
        self.assertEqual(result["size_of_image"], firstrun.GAME_SIZE_OF_IMAGE)
        self.assertEqual(result["warnings"], [])

    def test_each_failure_has_its_sentence(self):
        cases = ((game_pe(stamp=0x12345678), "build stamp"), (game_pe(size=4096), "image size"),
                 (game_pe(machine=0x14C), "64-bit"), (game_pe(dll=True), "DLL"), (game_pe(magic=b"ZM"), "MZ"),
                 (b"MZ" + b"\0" * 10, "MZ"))
        for data, words in cases:
            with self.subTest(words=words):
                result = firstrun.check_game(self.write(data))
                self.assertFalse(result["ok"])
                self.assertTrue(any(words in text for text in result["problems"]), result["problems"])
        missing = firstrun.check_game(os.path.join(self.root, "nothing.exe"))
        self.assertIn("does not exist", missing["problems"][0])
        self.assertIn("no game file", firstrun.check_game("")["problems"][0])

    def test_another_name_is_only_a_warning(self):
        result = firstrun.check_game(self.write(game_pe(), name="renamed.exe"))
        self.assertTrue(result["ok"])
        self.assertIn(firstrun.GAME_EXE_NAME, result["warnings"][0])

    def test_set_keeps_the_path_and_the_step_is_done(self):
        path = self.write(game_pe())
        self.assertTrue(self.act("game", {"action": "set", "path": path})["ok"])
        self.assertEqual(self.cfg["game_exe"], path)
        self.assertEqual(self.states()["game"], "done")
        self.refused("invalid", "game", {"action": "set", "path": self.write(game_pe(stamp=1), name="old.exe")})
        self.assertEqual(self.cfg["game_exe"], path)


class ProfileAndSave(Base):
    """Steps 6 and 7: the scans, Play once with the fake runner, and the no-slot path."""

    def test_no_profile_and_no_slot_give_the_help(self):
        profile = self.act("profile", {"action": "scan"})
        self.assertEqual(profile["containers"], [])
        self.assertEqual(profile["help"], firstrun.PROFILE_HELP)
        self.assertTrue(profile["runners"])
        found = self.act("save")
        self.assertEqual((found["slots"], found["usable"]), ([], False))
        self.assertIn("manual save made in free roam", found["help"])

    def test_play_once_for_the_profile(self):
        answer = self.act("profile", {"action": "play", "runner": "alder"})
        self.assertEqual((answer["runner"], answer["purpose"]), ("alder", "profile"))
        snapshot = self.registry.wait(answer["task"], 120)
        self.assertEqual(snapshot["status"], "ok", snapshot)
        self.assertEqual(snapshot["kind"], "play")
        played = snapshot["result"]["play"]
        self.assertEqual((played["purpose"], played["exit_code"]), ("profile", 0))
        self.assertTrue(os.path.isdir(played["data_dir"]))
        self.assertTrue(played["data_dir"].startswith(paths.snapshots_dir(self.cfg)))
        # The fake runner's profile container is made up (not a real one), so it cannot become the snapshot; the
        # task says why instead of failing.
        self.assertIn("snapshot", snapshot["result"])
        types = [event["type"] for event in self.emitter.replay(0)]
        self.assertIn("runner_started", types)
        self.assertIn("runner_stopped", types)
        self.assertEqual(types[-1], "task_finished")
        lines = [event["data"].get("line") or "" for event in self.emitter.replay(0)
                 if event["type"] == "task_progress"]
        self.assertTrue(any("play once (profile)" in line for line in lines), lines)

    def test_play_once_for_a_save_ends_on_the_no_slot_path(self):
        # The fake player saves nothing (RBENCH_FAKE_FAIL=no_save): a fake Play once for a save writes a usable
        # slot otherwise (review ux-1, tests/test_play_once.py).
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_FAIL": "no_save"}):
            answer = self.act("save", {"action": "play", "runner": "birch"})
            snapshot = self.registry.wait(answer["task"], 120)
        self.assertEqual(snapshot["status"], "ok", snapshot)
        result = snapshot["result"]
        self.assertEqual(result["play"]["purpose"], "save")
        self.assertEqual((result["slots"], result["usable"]), ([], False))
        self.assertIn("manual save made in free roam", result["help"])
        self.assertIn("no usable save slot", snapshot["message"])

    def test_a_save_play_continues_in_the_last_play_folder(self):
        first = self.registry.wait(self.act("profile", {"action": "play", "runner": "alder"})["task"], 120)
        second = self.registry.wait(self.act("save", {"action": "play", "runner": "alder"})["task"], 120)
        self.assertEqual(first["result"]["play"]["data_dir"], second["result"]["play"]["data_dir"])

    def test_play_once_is_refused_for_unknown_runners_and_while_another_play_runs(self):
        self.refused("not_found", "profile", {"action": "play", "runner": "no-such-runner"})
        self.registry.start_task("play", tasks.simulated(seconds=30))
        self.refused("busy", "profile", {"action": "play", "runner": "alder"})

    def test_cancel_closes_the_play(self):
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_PLAY_S": "600"}):
            answer = self.act("profile", {"action": "play", "runner": "spruce"})
            core_support.wait_for(lambda: any(event["type"] == "runner_started"
                                              for event in self.emitter.replay(0)), 60)
            self.assertTrue(self.registry.cancel_task(answer["task"]))
            snapshot = self.registry.wait(answer["task"], 120)
        self.assertEqual(snapshot["status"], "cancelled", snapshot)
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [])

    def test_a_real_save_folder_is_found_and_used(self):
        data = self.copy_fixture_data()
        self.cfg["profile_container"] = data
        found = self.act("save", {"action": "scan"})
        self.assertTrue(found["usable"])
        self.assertIsNone(found["help"])
        manual = [slot for slot in found["slots"] if not slot["autosave"]]
        self.assertEqual({slot["container"] for slot in manual}, {"SARC0000~1111111111111111", MANUAL_SLOT})
        self.assertTrue([slot for slot in found["slots"] if slot["poor_choice"]])
        used = self.act("save", {"action": "use", "folder": data, "container": MANUAL_SLOT})
        self.assertEqual(used["snapshot"]["title"], "Downtown - Day 5")
        self.assertNotIn("dir", used["snapshot"])
        self.assertEqual(self.states()["save"], "done")
        self.refused("invalid", "save", {"action": "use", "folder": data, "container": "SARC0009~0"})
        profile = self.act("profile", {"action": "use", "path": data})
        self.assertTrue(profile["snapshot"]["id"])
        self.assertEqual(self.states()["profile"], "done")
        self.assertEqual(save.active(self.cfg)["profile"]["id"], profile["snapshot"]["id"])

    def test_a_save_from_somewhere_else_is_imported_from_its_folder(self):
        # The owner's request after the first live flights: a user who has not played far can bring a save.
        data = self.copy_fixture_data()
        outer = os.path.join(self.root, "download", "unpacked")
        os.makedirs(outer)
        moved = os.path.join(outer, "savegame")
        shutil.move(data, moved)
        self.assertEqual(self.act("save", {"action": "scan"})["slots"], [], "rbench knows no folder with a save")
        # The folder picked may be the data folder, its 7952987A, or a folder or two around it.
        for picked in (moved, os.path.join(moved, save.TITLE_ID), outer, os.path.dirname(outer)):
            found = self.act("save", {"action": "import", "folder": picked})
            self.assertEqual(found["folder"], moved, picked)
            self.assertTrue(found["usable"])
            self.assertEqual({slot["source"] for slot in found["slots"]}, {"import"})
            self.assertIn(MANUAL_SLOT, {slot["container"] for slot in found["slots"]})
        used = self.act("save", {"action": "use", "folder": moved, "container": MANUAL_SLOT})
        self.assertEqual(used["snapshot"]["title"], "Downtown - Day 5")
        self.assertEqual(self.states()["save"], "done")
        # rbench keeps its own copy: the folder the save came from may go.
        shutil.rmtree(moved)
        self.assertEqual(save.active(self.cfg)["save"]["id"], used["snapshot"]["id"])
        empty = os.path.join(self.root, "no-save-here")
        os.makedirs(os.path.join(empty, "something"))
        self.refused("not_found", "save", {"action": "import", "folder": empty})
        self.refused("invalid", "save", {"action": "import", "folder": os.path.join(self.root, "missing")})
        self.refused("invalid", "save", {"action": "import"})
        # Two saves side by side: the user has to pick one of them.
        for name in ("a", "b"):
            os.makedirs(os.path.join(empty, name, save.TITLE_ID, "saves"))
        error = self.refused("refused", "save", {"action": "import", "folder": empty})
        self.assertIn("more than one save", str(error))

    def test_the_ready_made_save_is_fetched_as_a_task_and_used(self):
        # The owner's request: a user still in the game's opening can use a ready-made save. Fake mode "downloads"
        # a constructed stand-in through the same code.
        found = self.act("save", {"action": "scan"})
        self.assertTrue(found["ready_made"]["available"])
        self.assertNotEqual(self.states()["save"], "done")
        answer = self.act("save", {"action": "ready_made"})
        snapshot = self.registry.wait(answer["task"], 60)
        self.assertEqual((snapshot["status"], snapshot["kind"]), ("ok", "download"), snapshot)
        self.assertEqual(snapshot["result"]["snapshot"]["kind"], "bundled")
        self.assertNotIn("dir", snapshot["result"]["snapshot"])
        self.assertEqual(self.states()["save"], "done")
        active = save.active(self.cfg)["save"]
        self.assertEqual((active["kind"], active["title"]), ("bundled", "Ready-made - Open World"))
        self.assertEqual(self.act("save", {"action": "scan"})["active"]["kind"], "bundled")
        # The word for it: it was downloaded, so nothing says "bundled".
        self.assertEqual(firstrun._step_snapshot(self.cfg, "save"),
                         ("done", "save \"Ready-made - Open World\" (ready-made)"))
        items = api.Api(self.cfg, registry=self.registry).readiness({}, {}, None)["items"]
        self.assertEqual([item["detail"] for item in items if item["id"] == "save"],
                         ["\"Ready-made - Open World\" (ready-made)"])


class PlayOnASave(Base):
    """The Play button, with the practice runner as the game."""

    def setUp(self):
        Base.setUp(self)
        self.data = self.copy_fixture_data()
        for runner in ("alder", "birch"):
            write_file(self.settings(runner), ("; of %s\nlod_scale = 2\n" % runner).encode())

    def settings(self, runner):
        return os.path.join(playthrough.data_dir(self.cfg, runner), save.TITLE_ID, "settings.ini")

    def play(self, runner, which="main", start=None, status="ok"):
        answer = firstrun.start_main_play(self.cfg, runner, None, self.emitter, self.registry, which, start)
        done = self.registry.wait(answer["task"], 120)
        self.assertEqual(done["status"], status, done)
        return done

    def refuses(self, code, *arguments):
        with self.assertRaises(firstrun.SetupError) as caught:
            firstrun.start_main_play(self.cfg, "alder", None, self.emitter, self.registry, *arguments)
        self.assertEqual(caught.exception.code, code)

    def test_two_runners_take_turns_on_one_save(self):
        for which in ("main", "own"):
            self.refuses("not_found", which, None)
            self.refuses("not_found", which, {"backup": "20260101T000000Z"})
        self.refuses("invalid", "main", {"folder": self.work})
        seen, real = [], runone.spawn_process
        names = [runners.resolve(self.cfg, runner).var("DATA_DIR") for runner in ("alder", "birch")]

        def spy(cfg, command, env, *more):
            data = next(env[name] for name in names if name in env)
            with open(os.path.join(data, save.TITLE_ID, "settings.ini"), "r", encoding="utf-8") as handle:
                seen.append((data, handle.readline().strip()))
            return real(cfg, command, env, *more)

        with mock.patch.object(runone, "spawn_process", spy):
            first = self.play("alder", start={"folder": os.path.dirname(self.data)})     # a folder around the save's
            self.play("birch")
        main = playthrough.data_dir(self.cfg, playthrough.MAIN)
        self.assertEqual(seen, [(main, "; of alder"), (main, "; of birch")])
        self.assertEqual((first["result"]["save"], first["result"]["trouble"]), ("main", None))
        self.assertTrue(os.path.isfile(self.settings("alder")) and os.path.isfile(self.settings("birch")))
        found = playthrough.status(self.cfg, "alder")["main"]
        self.assertEqual((found["runner"], [item["runner"] for item in found["backups"]]), ("birch", ["alder", None]))
        self.play("alder", "own", "new")
        self.refuses("refused", "own", "new")
        self.play("alder", "own")
        self.assertEqual(playthrough.status(self.cfg, "alder")["choice"], "own")

    def test_a_play_that_cannot_start_takes_no_main_saves_place(self):
        self.play("alder", start={"folder": self.data})
        before = playthrough.main_id(self.cfg)
        backup = playthrough.backups(self.cfg, playthrough.MAIN)[0]["id"]
        definition = runners.resolve(self.cfg, "alder")
        with mock.patch.dict(self.cfg, {"fake": False, "game_exe": os.path.join(self.work, "none")}), \
                mock.patch.object(runone, "resolve_runner", return_value=definition):
            for which, start in (("main", "new"), ("main", {"folder": self.data}), ("own", "new"),
                                 ("main", {"backup": backup})):
                done = self.play("alder", which, start, status="failed")
                self.assertIn("the game file is not set or missing", done["message"])
        self.assertEqual(playthrough.main_id(self.cfg), before)
        found = playthrough.status(self.cfg, "alder")
        self.assertEqual((found["sources"]["earlier"], found["own"]), ([], None))
        self.assertEqual([item["why"] for item in found["main"]["backups"]], ["play"])

    def test_a_play_does_not_run_on_a_save_that_lost_its_place(self):
        # Another rbench window makes another save the main save just before this play holds the lock.
        self.play("alder", start={"folder": self.data})
        real = runone.play_once

        def late(cfg, *arguments, **words):
            playthrough.begin(cfg, playthrough.MAIN, "new")
            return real(cfg, *arguments, **words)

        with mock.patch.object(runone, "play_once", late):
            done = self.play("alder", status="failed")
        self.assertIn("your main save is another one by now", done["message"])
        self.assertTrue(os.path.isfile(self.settings("alder")))

    def test_a_session_that_damages_the_save_is_said_and_a_backup_is_played_with_one_press(self):
        real = runone.spawn_process

        def spoiled(cfg, command, env, *more):
            shutil.rmtree(os.path.join(env["LARP_DATA_DIR"], save.TITLE_ID, "saves"))
            return real(cfg, command, env, *more)

        self.play("birch", start={"folder": self.data})
        with mock.patch.object(runone, "spawn_process", spoiled):
            trouble = self.play("alder")["result"]["trouble"]
        self.assertEqual(trouble["runner"], "alder")
        self.assertIn("Downtown - Day 5", [item["title"] for item in trouble["lost"]])
        self.assertIsNone(self.play("alder", start={"backup": trouble["backup"]})["result"]["trouble"])
        slots = save.list_slots(playthrough.data_dir(self.cfg, playthrough.MAIN))
        self.assertIn("Downtown - Day 5", [slot["title"] for slot in slots])

    def test_the_settings_go_back_while_nothing_else_can_start(self):
        # Also when the runner does not start, and when the play is cancelled.
        locked, real = [], playthrough.after_session

        def after(cfg, log):
            locked.append(lock.lock_state(lock.lock_path(self.work))[0])
            real(cfg, log)

        with mock.patch.object(playthrough, "after_session", after):
            with mock.patch.object(runone, "spawn_process", side_effect=OSError("blocked")):
                self.play("alder", start="new", status="failed")
            self.assertTrue(os.path.isfile(self.settings("alder")))
            with mock.patch.dict(os.environ, {"RBENCH_FAKE_PLAY_S": "600"}):
                task = firstrun.start_main_play(self.cfg, "alder", None, self.emitter, self.registry)["task"]
                core_support.wait_for(lambda: any(event["type"] == "runner_started"
                                                  for event in self.emitter.replay(0)), 60)
                self.assertFalse(os.path.isfile(self.settings("alder")))
                self.registry.cancel_task(task)
                self.assertEqual(self.registry.wait(task, 120)["status"], "cancelled")
        self.assertTrue(os.path.isfile(self.settings("alder")))
        self.assertEqual(locked, ["live", "live"])
        self.assertFalse(core_support.lock_exists(self.work))


class FlightAndDone(Base):
    def test_finish_waits_for_the_required_steps(self):
        # Fake mode: the data folder is the one step it needs (the others are optional there).
        broken = core_support.fake_config(os.path.join(self.root, "with space"))
        with self.assertRaises(firstrun.SetupError) as caught:
            firstrun.act(broken, "done", {"action": "finish"}, self.emitter, registry=self.registry)
        self.assertEqual((caught.exception.code, caught.exception.extra["missing"]), ("refused", ["welcome"]))
        self.assertFalse(broken.get("setup_done"))
        # A real setup needs every required step, the profile and the save among them.
        states = {step: "done" for step in firstrun.STEPS}
        states.update(profile="todo", save="optional")
        self.assertEqual(firstrun.missing_steps(dict(self.cfg, fake=False), states), ["profile", "save"])
        self.assertEqual(firstrun.missing_steps(dict(self.cfg, fake=True), states), [])

    def test_finish_in_fake_mode(self):
        self.assertEqual(self.states()["done"], "todo")
        self.assertEqual(self.act("done", {"action": "finish"})["setup_done"], True)
        self.assertTrue(self.cfg["setup_done"])
        self.assertEqual(self.states()["done"], "done")
        # The profile and the save can still be taken in fake mode, and then show as done.
        data = self.copy_fixture_data()
        self.act("save", {"action": "use", "folder": data, "container": MANUAL_SLOT})
        self.act("profile", {"action": "use", "path": data})
        self.assertEqual((self.states()["profile"], self.states()["save"]), ("done", "done"))
        self.assertFalse(self.act("done", {"action": "reset"})["setup_done"])

    def test_the_flight_check_may_be_skipped(self):
        self.assertEqual(self.act("flight_check", {"action": "skip"})["state"], "optional")
        self.assertEqual(self.act("flight_check")["runs"], [])

    def test_a_run_that_started_a_new_game_is_not_the_flight_check(self):
        # The step shows that a flight from the save works on this PC. A run from the command line that started a
        # new game does not show that, whatever its label.
        from rbench import report
        rows = [{"id": "3", "label": firstrun.FLIGHT_LABEL, "start": "new_game", "status": "complete"},
                {"id": "2", "label": "another label", "start": "save", "status": "complete"}]
        with mock.patch.object(report, "list_runs", return_value=rows):
            self.assertEqual(firstrun._flight_runs(self.cfg), [])
            self.assertEqual(firstrun._step_flight(self.cfg)[0], "optional")
        rows.append({"id": "1", "label": firstrun.FLIGHT_LABEL, "status": "complete", "verdict": "valid"})
        with mock.patch.object(report, "list_runs", return_value=rows):
            self.assertEqual([row["id"] for row in firstrun._flight_runs(self.cfg)], ["1"])
            self.assertEqual(firstrun._step_flight(self.cfg), ("done", "zone 1 flown (1, verdict valid)"))

    def test_only_a_flight_check_that_counts_is_done(self):
        # Live: the step had its tick after a check whose result was "invalid".
        from rbench import report
        for status, verdict, state, words in (
                ("complete", "valid", "done", "verdict valid"),
                ("complete", "valid_with_warnings", "done", "verdict valid_with_warnings"),
                ("complete", "invalid", "optional", "does not count (invalid): open its run to see why, then run it "
                                                    "again or skip it"),
                ("complete", "not_checked", "optional", "does not count (not_checked)"),
                ("failed", "invalid", "optional", "does not count (failed)")):
            # An earlier check that counted does not stand for the newest one.
            rows = [{"id": "2", "label": firstrun.FLIGHT_LABEL, "status": status, "verdict": verdict},
                    {"id": "1", "label": firstrun.FLIGHT_LABEL, "status": "complete", "verdict": "valid"}]
            with self.subTest(status=status, verdict=verdict), \
                    mock.patch.object(report, "list_runs", return_value=rows):
                self.assertEqual(self.states()["flight_check"], state)
                self.assertIn(words, firstrun._step_flight(self.cfg)[1])
                self.assertEqual(self.act("flight_check")["state"], state)

    def test_the_flight_check_is_a_zone_one_job_labelled_setup_check(self):
        started = []
        real_start = jobs.start

        def start(cfg, request, emitter, owner_hwnd=None, out=None):
            started.append(request)
            return real_start(cfg, request, emitter, owner_hwnd=owner_hwnd, out=io.StringIO())

        with core_support.stub_modules(capture=True), mock.patch.object(jobs, "start", start):
            answer = self.act("flight_check", {"action": "run", "runner": "alder"})
            try:
                self.assertTrue(answer["job"])
                self.assertEqual(started[0]["zones"], "1")
                self.assertEqual(started[0]["label"], firstrun.FLIGHT_LABEL)
                self.assertEqual(started[0]["runs"], [{"runner": "alder", "build": None}])
                self.assertEqual((started[0]["repeats"], started[0]["warm"]), (1, False))
                # No provider and no input are named: the saved defaults decide, and they cannot hold the provider
                # that starts a new game.
                self.assertEqual(sorted(started[0]), ["label", "repeats", "runs", "schema", "warm", "zones"])
                self.refused("busy", "flight_check", {"action": "run", "runner": "alder"})
                self.refused("busy", "welcome", {"action": "choose_data_dir",
                                                 "path": os.path.join(self.root, "rbench-data")})
            finally:
                jobs.request_stop(self.cfg, force=True, by="user")
                self.assertTrue(jobs.wait(120))


class Runtimes(Base):
    def test_fake_mode_simulates_the_download_and_it_can_be_cancelled(self):
        status = self.act("runtimes")
        self.assertTrue(status["fake"])
        self.assertIn(status["preset"], ("a", "b"))
        answer = self.act("runtimes", {"action": "download", "names": ["d3d12"]})
        self.assertTrue(self.act("runtimes", {"action": "cancel", "task": answer["task"]})["cancelled"])
        self.assertEqual(self.registry.wait(answer["task"], 30)["status"], "cancelled")
        self.refused("invalid", "runtimes", {"action": "download", "names": "d3d12"})

    def test_a_runtime_that_could_not_be_installed_fails_the_task(self):
        # The task ended "ok" and the reason was nowhere. What went well stays.
        from rbench import runtimes, winutil
        real = dict(self.cfg, fake=False)
        starts = {"the setup": lambda: firstrun.act(real, "runtimes", {"action": "download"}, self.emitter,
                                                    registry=self.registry),
                  "Settings": lambda: api.Api(real, registry=self.registry).runtimes_install({}, {}, {})}
        for name, start in starts.items():
            for status, ends in (("failed", ("failed", "DLSS: the download broke off")), ("installed", ("ok", None))):
                done = {"d3d12": {"status": "installed", "message": "Direct3D 12 installed and verified"},
                        "dlss": {"status": status, "message": "DLSS: the download broke off"}}
                with self.subTest(name, status=status), \
                        mock.patch.object(runtimes, "install_runtimes", return_value=done), \
                        mock.patch.object(winutil, "gpu_info", return_value={"vendor": "nvidia"}):
                    ended = self.registry.wait(start()["task"], 30)
                    self.assertEqual((ended["status"], ended["message"]), ends)

    def test_the_default_preset_follows_the_vendor(self):
        self.assertEqual(firstrun.preset_for_vendor("nvidia"), "a")
        self.assertEqual(firstrun.preset_for_vendor("amd"), "b")
        cfg = dict(self.cfg, defaults=dict(self.cfg["defaults"], preset=None))
        self.assertEqual(firstrun._write_default_preset(cfg, "amd"), "b")
        self.assertEqual(cfg["defaults"]["preset"], "b")
        self.assertIsNone(firstrun._write_default_preset(cfg, "nvidia"), "a chosen preset is kept")


class Capture(Base):
    def test_fake_capture_test_and_a_declined_prompt(self):
        result = self.act("capture", {"action": "test"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["backend"], "fake")
        from rbench import capture

        def declined(cfg, owner_hwnd=None, timeout_s=120):
            raise capture.ElevationDeclined("declined")

        with mock.patch.object(capture, "check_now", declined):
            error = self.refused("elevation_declined", "capture", {"action": "test"})
        self.assertIn("Yes", str(error))


if __name__ == "__main__":
    unittest.main()
