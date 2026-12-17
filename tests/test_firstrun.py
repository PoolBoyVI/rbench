# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""firstrun.py: the setup wizard's steps in fake mode: the data folder (step 1), the game file (2), Play once for the
profile (6) and the save (7) with the no-slot path, the flight check, and Done. Every folder is a temporary one;
LOCALAPPDATA and APPDATA point into it, so no scan sees this PC's real data folders."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import io
import json
import shutil
import struct
import unittest
from unittest import mock

import core_support
from rbench import config, events, firstrun, jobs, paths, save, tasks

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
        self.assertEqual((states["profile"], states["save"]), ("todo", "todo"))
        self.assertEqual(states["flight_check"], "optional")
        self.assertEqual(states["done"], "blocked")
        self.assertEqual(firstrun.missing_steps(self.cfg), ["profile", "save"])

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
        self.assertIn("space", str(error))
        self.assertTrue(error.extra["problems"])
        self.assertEqual(error.extra["proposal"], paths.propose_data_dir())
        self.assertFalse(os.path.exists(os.path.join(self.root, "my data")))
        self.assertIsNone(self.cfg.get("runs_dir"))

    def test_other_rules(self):
        for path, words in ((os.path.join(self.root, "däta"), "ASCII"), ("relative\\folder", "full path"),
                            ("", "no folder"), (os.path.join(self.root, "x" * 200), "")):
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

    def test_a_folder_that_holds_other_files_or_current_runs_is_refused(self):
        full = os.path.join(self.root, "full")
        os.makedirs(full)
        with open(os.path.join(full, "notes.txt"), "w") as handle:
            handle.write("x")
        self.assertIn("not empty", str(self.refused("refused", "welcome", {"action": "choose_data_dir",
                                                                            "path": full})))
        os.makedirs(os.path.join(paths.runs_dir(self.cfg), "20261102T090000Z-vodka-a"))
        with open(os.path.join(paths.runs_dir(self.cfg), "20261102T090000Z-vodka-a", "run.json"), "w") as handle:
            handle.write("{}")
        error = self.refused("refused", "welcome", {"action": "choose_data_dir",
                                                    "path": os.path.join(self.root, "fresh")})
        self.assertIn("Change folder", str(error))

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
        self.assertIn("Play once", str(error))

    def test_the_private_folder(self):
        folder = os.path.join(self.root, "private", "rbench-data")
        self.assertTrue(firstrun.make_private_folder(folder))
        self.assertTrue(os.path.isdir(folder))
        self.assertFalse(firstrun.make_private_folder(folder), "a folder that exists is left as it is")
        with open(os.path.join(folder, "probe.txt"), "w") as handle:
            handle.write("this user can write here")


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
        answer = self.act("profile", {"action": "play", "runner": "vodka"})
        self.assertEqual((answer["runner"], answer["purpose"]), ("vodka", "profile"))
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
            answer = self.act("save", {"action": "play", "runner": "kovak"})
            snapshot = self.registry.wait(answer["task"], 120)
        self.assertEqual(snapshot["status"], "ok", snapshot)
        result = snapshot["result"]
        self.assertEqual(result["play"]["purpose"], "save")
        self.assertEqual((result["slots"], result["usable"]), ([], False))
        self.assertIn("manual save made in free roam", result["help"])
        self.assertIn("no usable save slot", snapshot["message"])

    def test_a_save_play_continues_in_the_last_play_folder(self):
        first = self.registry.wait(self.act("profile", {"action": "play", "runner": "vodka"})["task"], 120)
        second = self.registry.wait(self.act("save", {"action": "play", "runner": "vodka"})["task"], 120)
        self.assertEqual(first["result"]["play"]["data_dir"], second["result"]["play"]["data_dir"])

    def test_play_once_is_refused_for_kelvaroq_unknown_runners_and_while_another_play_runs(self):
        self.refused("refused", "save", {"action": "play", "runner": "kelvaroq"})
        self.refused("not_found", "profile", {"action": "play", "runner": "no-such-runner"})
        self.registry.start_task("play", tasks.simulated(seconds=30))
        self.refused("busy", "profile", {"action": "play", "runner": "vodka"})

    def test_cancel_closes_the_play(self):
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_PLAY_S": "600"}):
            answer = self.act("profile", {"action": "play", "runner": "yotikz"})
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

    def test_the_kelvaroq_save_needs_kelvaroq(self):
        with mock.patch("rbench.kelvaroq.detect", return_value={"installed": False, "reason": "not installed"}):
            self.refused("not_found", "save", {"action": "kelvaroq"})


class FlightAndDone(Base):
    def test_finish_waits_for_the_required_steps(self):
        error = self.refused("refused", "done")
        self.assertEqual(error.extra["missing"], ["profile", "save"])
        self.assertFalse(self.cfg.get("setup_done"))
        data = self.copy_fixture_data()
        self.act("save", {"action": "use", "folder": data, "container": MANUAL_SLOT})
        self.act("profile", {"action": "use", "path": data})
        self.assertEqual(self.states()["done"], "todo")
        self.assertEqual(self.act("done", {"action": "finish"})["setup_done"], True)
        self.assertTrue(self.cfg["setup_done"])
        self.assertEqual(self.states()["done"], "done")
        self.assertFalse(self.act("done", {"action": "reset"})["setup_done"])

    def test_the_flight_check_may_be_skipped(self):
        self.assertEqual(self.act("flight_check", {"action": "skip"})["state"], "optional")
        self.assertEqual(self.act("flight_check")["runs"], [])

    def test_the_flight_check_is_a_zone_one_job_labelled_setup_check(self):
        started = []
        real_start = jobs.start

        def start(cfg, request, emitter, owner_hwnd=None, out=None):
            started.append(request)
            return real_start(cfg, request, emitter, owner_hwnd=owner_hwnd, out=io.StringIO())

        with core_support.stub_modules(capture=True), mock.patch.object(jobs, "start", start):
            answer = self.act("flight_check", {"action": "run", "runner": "vodka"})
            try:
                self.assertTrue(answer["job"])
                self.assertEqual(started[0]["zones"], "1")
                self.assertEqual(started[0]["label"], firstrun.FLIGHT_LABEL)
                self.assertEqual(started[0]["runs"], [{"runner": "vodka", "build": None}])
                self.assertEqual((started[0]["repeats"], started[0]["warm"]), (1, False))
                self.refused("busy", "flight_check", {"action": "run", "runner": "vodka"})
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
