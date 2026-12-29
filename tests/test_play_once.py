# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""runone.play_once in fake mode, and fake mode from an installed layout (no tests\\ folder, Python under the
launcher's runtime\\ folder)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "pe"))

import io
import json
import shutil
import subprocess
import threading
import unittest
from unittest import mock

import core_support
import pe_builder
from rbench import (display, events, fake_runner, firstrun, jobs, library, lock, paths, playthrough, runone, tasks,
                    timed, winutil)


class PlayOnce(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.cfg = core_support.fake_config(self.work)
        self.patch = mock.patch.dict(os.environ, {"RBENCH_FAKE_SPEED": "40", "RBENCH_FAKE_FAIL": ""})
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def assert_clean(self):
        self.assertFalse(core_support.lock_exists(self.work))
        self.assertEqual([p for p in core_support.children_of() if p["name"].lower().startswith("python")], [])

    def test_a_fresh_data_folder_without_hook_plugin_or_capture(self):
        # Acceptance (WP-A): the build starts the normal way in a fresh data folder, which is returned.
        emitter = events.Emitter()
        out = io.StringIO()
        with core_support.stub_modules(capture=True, library=core_support.stub_library_module()) as calls:
            result = runone.play_once(self.cfg, "juniper", purpose="profile", emit=emitter, out=out)
            opened = sys.modules["rbench.capture"].opened
        self.assertEqual(result["exit_code"], 0, out.getvalue())
        self.assertEqual((result["runner"], result["build"], result["purpose"]),
                         ("juniper", "rel-v1.0.0-01234567", "profile"))
        data_dir = result["data_dir"]
        self.assertEqual(os.path.dirname(os.path.dirname(data_dir)), os.path.join(self.work, "snapshots", "play"))
        self.assertEqual(os.path.basename(os.path.dirname(data_dir)), result["play_id"])
        container = os.path.join(data_dir, *fake_runner.PLAY_USER_DIR, fake_runner.PLAY_CONTAINER)
        self.assertTrue(os.path.isfile(os.path.join(container, "v8", "manifest")))
        self.assertFalse(os.path.exists(os.path.join(data_dir, *fake_runner.PLAY_USER_DIR, fake_runner.PLAY_SLOT)))
        # No capture, no analysis, no run folder, no hook or plugin.
        self.assertEqual(opened, [])
        self.assertEqual(calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.work, "runs")))
        with open(os.path.join(os.path.dirname(data_dir), "play.json"), "r", encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(record["schema"], "rbench-play-1")
        self.assertEqual(record["profile"], "larp-generic")
        own = {name for name in record["env"] if not name.startswith("RBENCH_FAKE_")}
        self.assertEqual(own, {"JUNIPER_DATA_DIR", "JUNIPER_CACHE_DIR", "JUNIPER_DLSS_PATH", "JUNIPER_STREAMLINE_DIR"})
        self.assertEqual(record["env"]["JUNIPER_DATA_DIR"], data_dir)
        self.assertEqual(record["env"]["RBENCH_FAKE_PREFIX"], "JUNIPER")
        for name in record["env"]:
            self.assertFalse(name.startswith(("BENCHMARK_", "RBENCH_PROXY", "SHVI", "VISE")), name)
        self.assertNotIn("--input-script", " ".join(record["command"]))
        with open(os.path.join(os.path.dirname(data_dir), "runner.log"), "r", encoding="utf-8",
                  errors="replace") as handle:
            self.assertIn("settings profile", handle.read())
        kinds = [event["type"] for event in emitter.replay(0) if event["type"] != "stage"]
        self.assertEqual(kinds, ["runner_started", "runner_stopped"])
        self.assertEqual(emitter.replay(0)[-1]["data"], {"how": "ended", "exit_code": 0})
        self.assert_clean()

    def test_a_save_and_continuing_in_the_same_folder(self):
        with core_support.stub_modules():
            first = runone.play_once(self.cfg, "alder", purpose="profile", out=io.StringIO())
            second = runone.play_once(self.cfg, "alder", purpose="save", data_dir=first["data_dir"],
                                      out=io.StringIO())
        self.assertEqual(second["data_dir"], first["data_dir"])
        self.assertEqual(second["play_id"], first["play_id"])
        user = os.path.join(first["data_dir"], *fake_runner.PLAY_USER_DIR)
        self.assertTrue(os.path.isdir(os.path.join(user, fake_runner.PLAY_CONTAINER)))
        for container in (fake_runner.PLAY_SLOT, fake_runner.PLAY_PLAYER):
            for blob in ("0", "1", "manifest"):
                self.assertTrue(os.path.isfile(os.path.join(user, container, "v1", blob)), (container, blob))
        self.assert_clean()

    def test_setup_accepts_what_a_fake_play_once_made(self):
        # Review ux-1: the setup wizard's steps 6 and 7 can be done in fake mode: the profile and the save a fake
        # Play once writes are the game's container layout, which rbench's own checks accept.
        from rbench import firstrun, save
        with core_support.stub_modules():
            first = runone.play_once(self.cfg, "alder", purpose="profile", out=io.StringIO())
            data_dir = first["data_dir"]
            self.assertEqual(firstrun.scan_slots(self.cfg, [data_dir])["usable"], False)
            profile = firstrun.act(self.cfg, "profile", {"action": "use", "path": data_dir}, None)["snapshot"]
            self.assertEqual((profile["motion_blur"], profile["sharpen"], profile["version"]), (0, 1.0, "v8"))
            runone.play_once(self.cfg, "alder", purpose="save", data_dir=data_dir, out=io.StringIO())
            found = firstrun.scan_slots(self.cfg, [data_dir])
            self.assertTrue(found["usable"], found)
            self.assertEqual([(slot["container"], slot["title"], slot["autosave"], slot["problems"])
                              for slot in found["slots"]],
                             [(fake_runner.PLAY_SLOT, fake_runner.PLAY_SLOT_TITLE, False, [])])
            chosen = firstrun.act(self.cfg, "save", {"action": "use", "folder": data_dir,
                                                     "container": fake_runner.PLAY_SLOT}, None)["snapshot"]
        self.assertEqual((chosen["kind"], chosen["title"]), ("own", fake_runner.PLAY_SLOT_TITLE))
        active = save.active(self.cfg)
        self.assertEqual((active["save"]["id"], active["profile"]["id"]), (chosen["id"], profile["id"]))
        states = {step["id"]: step["state"] for step in firstrun.steps(self.cfg)}
        self.assertEqual((states["profile"], states["save"]), ("done", "done"), states)
        self.assert_clean()

    def test_a_save_play_without_a_save_leaves_no_slot(self):
        # The wizard's no-slot path stays reachable in fake mode: RBENCH_FAKE_FAIL=no_save, the player quits
        # without saving.
        from rbench import firstrun
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_FAIL": "no_save"}), core_support.stub_modules():
            played = runone.play_once(self.cfg, "alder", purpose="save", out=io.StringIO())
        user = os.path.join(played["data_dir"], *fake_runner.PLAY_USER_DIR)
        self.assertTrue(os.path.isdir(os.path.join(user, fake_runner.PLAY_CONTAINER)))
        self.assertFalse(os.path.exists(os.path.join(user, fake_runner.PLAY_SLOT)))
        self.assertEqual(firstrun.scan_slots(self.cfg, [played["data_dir"]])["slots"], [])
        self.assert_clean()

    def test_cancel_closes_the_runner(self):
        cancel = threading.Event()
        emitter = events.Emitter()
        watcher = emitter.subscribe()

        known = []

        def cancel_when_started():
            while True:
                event = watcher.get(timeout=60)
                if event["type"] == "runner_started":
                    break
            known.append(lock.read_lock(lock.lock_path(self.work)) or {})
            # Once its window is there, so that it is closed the orderly way (before, it would be ended by force).
            core_support.wait_for(lambda: winutil.find_main_window(event["data"]["pid"]), 30)
            cancel.set()

        helper = threading.Thread(target=cancel_when_started, daemon=True)
        helper.start()
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_PLAY_S": "100000"}), core_support.stub_modules():
            result = runone.play_once(self.cfg, "birch", emit=emitter, cancel=cancel, out=io.StringIO())
        helper.join(10)
        self.assertLess(result["seconds"], 60)
        stopped = [event for event in emitter.replay(0) if event["type"] == "runner_stopped"]
        self.assertEqual(stopped[0]["data"]["how"], "closed", stopped)
        self.assertEqual(known[0].get("runner_log_from"), 0, "where a timed run begins to read this session's log")
        self.assertTrue(os.path.isfile(os.path.join(known[0]["play_dir"], "runner.log")))
        self.assertEqual(result["exit_code"], 0)
        self.assert_clean()

    def test_a_data_folder_of_rbench_that_breaks_the_path_rules_is_never_given_to_a_runner(self):
        spaced = os.path.join(self.work, "Ann Lee")
        earlier = os.path.join(spaced, "snapshots", "play", "20261201T100000Z-alder", "data")
        main = os.path.join(spaced, "play", "alder", "data")
        for folder in (earlier, main):
            os.makedirs(folder)
        with mock.patch.object(runone, "spawn_process", side_effect=AssertionError("started")):
            for data_dir in (None, earlier, main):
                with self.assertRaises(runone.PlayRefused) as caught:
                    runone.play_once(core_support.fake_config(spaced), "alder", data_dir=data_dir, out=io.StringIO())
                self.assertIn("has a space in it. Step 1 of the setup offers", str(caught.exception))
            # A folder that the user names (rbench-cli play --data-dir) is the user's choice.
            with self.assertRaisesRegex(AssertionError, "started"):
                runone.play_once(self.cfg, "alder", data_dir=main, out=io.StringIO())
        self.assertEqual(sorted(os.listdir(spaced)), ["play", "snapshots"])

    def test_refusals(self):
        held = lock.RunLock(self.work)
        held.acquire({"runner": "birch"})
        try:
            with self.assertRaises(runone.PlayRefused) as caught:
                runone.play_once(self.cfg, "alder", out=io.StringIO())
            self.assertEqual(str(caught.exception), "a benchmark or a timed run is on")
        finally:
            held.release()
        for arguments, words in ((("no-such",), "unknown runner"),
                                 (("alder", None, "other"), "purpose must be"),
                                 (("alder", None, "save", os.path.join(self.work, "absent")), "does not exist")):
            with self.subTest(arguments=arguments):
                with self.assertRaises(runone.PlayRefused) as caught:
                    runone.play_once(self.cfg, *arguments, out=io.StringIO())
                self.assertIn(words, str(caught.exception))
        real = core_support.fake_config(self.work, fake=False, runners={"alder": {
            "exe": os.path.join(self.work, "build", "alder.exe"), "cache_dir": os.path.join(self.work, "cache")}})
        with self.assertRaises(runone.PlayRefused) as caught:
            runone.play_once(real, "alder", out=io.StringIO())
        self.assertIn("game file", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.work, "snapshots")))
        self.assert_clean()


    def test_what_is_on_is_said_in_plain_words_whoever_is_refused(self):
        here = [lambda: runone.play_once(self.cfg, "alder", out=io.StringIO()),
                lambda: playthrough.begin(self.cfg, "alder", "new"),
                lambda: jobs.start(self.cfg, {"runs": ["alder"]}, None),
                lambda: firstrun._refuse_if_busy(self.cfg, tasks.Registry(), "This")]
        there = here + [lambda: timed._refuse_if_live(self.cfg, {"pid": 1})]    # another rbench program started it
        for more, words in (({"play": "profile"}, "a game that Play started is running"),
                            ({"timed": True}, "a benchmark or a timed run is on")):
            held = lock.RunLock(self.work)
            held.acquire(dict(more, runner="birch"))
            try:
                for pid, refused in ((os.getpid(), here), (os.getpid() + 1, there)):
                    for number, call in enumerate(refused):
                        with self.subTest(words=words, number=number), \
                                mock.patch.object(lock.os, "getpid", return_value=pid), \
                                self.assertRaises(Exception) as caught:
                            call()
                        self.assertIn(words, str(caught.exception))
                        self.assertNotRegex(str(caught.exception), "is live|process")
                with core_support.stub_modules():
                    checks = {check["id"]: check for check in runone.preflight(self.cfg, "alder")}
                self.assertTrue(checks["lock"]["detail"].startswith(words + ": LIVE-RUN.lock"), checks["lock"])
            finally:
                held.release()

    def test_the_lock_of_a_play_and_that_of_a_change_to_a_save_say_which_they_are(self):
        # "Play once" to make a save was called "a save is being put in place" for as long as the game ran.
        said = []

        def held(log=None):
            said.append(lock.words(lock.read_lock(lock.lock_path(self.work))))
            raise OSError("not started")

        for purpose in runone.PLAY_PURPOSES:
            with core_support.stub_modules(), self.assertRaises(runone.PlayRefused):
                runone.play_once(self.cfg, "alder", purpose=purpose, before=held, out=io.StringIO())
        with self.assertRaises(OSError), playthrough._Held(self.cfg, "alder"):
            held()
        self.assertEqual(said, ["a game that Play started is running"] * len(runone.PLAY_PURPOSES)
                         + ["a save is being put in place"])
        self.assert_clean()


class NvidiaProfileOfARealStart(unittest.TestCase):
    """A runner of the real library outside fake mode, up to the start of its program, for which Python stands in."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        game = pe_builder.write_file(os.path.join(self.work, "game.exe"), b"MZ constructed game")
        self.cfg = core_support.fake_config(self.work, fake=False, game_exe=game)
        self.added = library.add_picked(self.cfg, pe_builder.write_runner_folder(
            os.path.join(self.work, "src", "alder"), d3d12=620,
            extra=[b"nvprofile", b"3 nothing to do on this PC, 4 (`--check`) not set"]))

    def play(self, *codes, cancelled=False):
        """One play, with the runner's answers in this order: what was started and what is known then. cancelled: rbench
        is closed when the runner has just ended."""
        order, codes, cancel = [], list(codes), threading.Event()

        def look(exe, environ):
            order.append(os.path.basename(exe))
            return codes.pop(0)

        def start(cfg, command, env, cwd, job, stdout=None):
            order.append(command[1])
            return subprocess.Popen([sys.executable, "-I", "-c", "pass"], stdout=stdout), True

        def after(log):
            order.append("saves back")
            if cancelled:
                cancel.set()

        out = io.StringIO()
        with mock.patch.object(library, "_run_look", look), mock.patch.object(runone, "spawn_process", start), \
                mock.patch.object(runone, "gpu_vendor", return_value="nvidia"):
            result = runone.play_once(self.cfg, self.added["runner"], out=out, cancel=cancel, after=after)
        self.assertEqual((result["exit_code"], codes), (0, []), out.getvalue())
        entry = library.get_runner(self.cfg, self.added["runner"])["nvprofile"][self.added["build"]]
        return order, (entry["state"], entry["by"]), "its NVIDIA profile is not set" in out.getvalue()

    def test_play_asks_the_runner_first_and_starts_it_whatever_it_says(self):
        self.assertEqual(self.play(0), (["alder.exe", "run", "saves back"], ("set", "runner"), False))

    def test_a_runner_that_set_it_in_its_own_box_is_asked_again_after_the_play(self):
        # Live: the box came, its "Yes" set the profile, and rbench went on saying that it was not set.
        order = ["alder.exe", "run", "saves back", "alder.exe"]
        self.assertEqual(self.play(4, 0), (order, ("set", "runner"), True))
        self.assertEqual(self.play(4, 4), (order, ("unset", "runner"), True))

    def test_a_play_that_is_cancelled_starts_nothing_after_it(self):
        order, known, _said = self.play(4, cancelled=True)
        self.assertEqual((order, known), (["alder.exe", "run", "saves back"], ("unset", "runner")))

    def test_a_cancel_before_the_start_starts_no_game(self):
        """The runner can take a while to answer, and so can the backup of the save."""
        for when, expected in (("look", ["look", "saves back"]), ("save", ["look", "save", "saves back"])):
            order, cancels = [], []

            def step(name, at=when):
                order.append(name)
                if name == at:
                    cancels[0].set()

            def play(progress=None, cancel=None):
                cancels.append(cancel)
                return runone.play_once(self.cfg, self.added["runner"], out=io.StringIO(), cancel=cancel,
                                        before=lambda log: step("save"), after=lambda log: order.append("saves back"))

            registry = tasks.Registry()
            with self.subTest(when=when), mock.patch.object(runone, "spawn_process") as start, \
                    mock.patch.object(library, "_run_look", lambda exe, environ: step("look")), \
                    mock.patch.object(runone, "gpu_vendor", return_value="nvidia"):
                ended = registry.wait(registry.start_task("play", play), 60)
                self.assertEqual((ended["status"], order), ("cancelled", expected), ended)
                start.assert_not_called()
                self.assertFalse(core_support.lock_exists(self.work))

    def test_the_preflight_offers_it_without_starting_anything(self):
        with core_support.stub_modules(), mock.patch.object(library, "_run_look") as look, \
                mock.patch.object(runone, "gpu_vendor", return_value="nvidia"), \
                mock.patch.object(winutil, "display_state", return_value=display.fake_state("open")):
            checks = runone.preflight(self.cfg, self.added["runner"], "shvi")
        found = [check for check in checks if check["id"].startswith("nvprofile-")]
        self.assertEqual([(check["id"], check["state"], check["build"]) for check in found],
                         [("nvprofile-" + self.added["runner"], "note", self.added["build"])])
        self.assertIn("rbench has not set", found[0]["detail"])
        look.assert_not_called()


class WhereAPlayStarts(unittest.TestCase):
    """Asked for after live use: play from where the flights start, or from a save of one's own, not only a new
    game. The game always gets a copy."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)

    def test_the_three_starts_and_what_is_refused(self):
        self.assertEqual(runone.play_start(None), ("new", None))
        self.assertEqual(runone.play_start("new"), ("new", None))
        self.assertEqual(runone.play_start("benchmark"), ("benchmark", None))
        source = os.path.join(self.work, "mine")
        os.makedirs(os.path.join(source, "7952987A", "saves"))
        self.assertEqual(runone.play_start({"folder": source}), ("folder", os.path.abspath(source)))
        for bad in ("fresh", 3, {"folder": ""}, {"folder": os.path.join(self.work, "nothing-here")}):
            with self.assertRaises(runone.PlayRefused, msg=repr(bad)):
                runone.play_start(bad)

    def test_a_save_from_a_folder_is_copied_and_its_folder_left_alone(self):
        source = os.path.join(self.work, "mine")
        slot = os.path.join(source, "7952987A", "saves", "user", "scid", "SARC0003", "v1")
        os.makedirs(slot)
        with open(os.path.join(slot, "payload"), "wb") as handle:
            handle.write(b"a save")
        data = os.path.join(self.work, "play", "data")
        os.makedirs(data)
        lines = []
        runone.fill_play_folder({}, data, "folder", source, True, lines.append)
        copied = os.path.join(data, "7952987A", "saves", "user", "scid", "SARC0003", "v1", "payload")
        with open(copied, "rb") as handle:
            self.assertEqual(handle.read(), b"a save")
        with open(copied, "wb") as handle:              # the play writes into its copy ...
            handle.write(b"played on")
        with open(os.path.join(slot, "payload"), "rb") as handle:
            self.assertEqual(handle.read(), b"a save")  # ... and the folder it came from keeps what it had
        self.assertIn("copy", lines[0])

    def test_a_copied_save_without_a_title_profile_gets_rbenchs_own(self):
        # Live: a play from a folder's save showed the game's first-start screens and notices again.
        profile = os.path.join(self.work, "own-profile", "SettingsProfileSettings~abcdefabcdef0123")
        os.makedirs(os.path.join(profile, "v1"))
        with open(os.path.join(profile, "v1", "0"), "wb") as handle:
            handle.write(b"answers")
        found = {"state": "ok", "name": os.path.basename(profile), "dir": profile, "container": None}

        def play_from(name, with_profile):
            source = os.path.join(self.work, name)
            user = os.path.join(source, "7952987A", "saves", "user", "scid")
            os.makedirs(os.path.join(user, "SARC0003", "v1"))
            if with_profile:
                os.makedirs(os.path.join(user, "SettingsProfileSettings~1111111111111111", "v1"))
            data = os.path.join(self.work, name + "-play", "data")
            os.makedirs(data)
            lines = []
            with mock.patch.object(runone.datadir, "find_container", return_value=found):
                runone.fill_play_folder({}, data, "folder", source, True, lines.append)
            copied = os.path.join(data, "7952987A", "saves", "user", "scid")
            return sorted(os.listdir(copied)), " ".join(lines), source

        names, said, source = play_from("bare", False)
        self.assertEqual(names, ["SARC0003", "SettingsProfileSettings~abcdefabcdef0123"])
        self.assertIn("rbench's own was added", said)
        self.assertEqual(sorted(os.listdir(os.path.join(source, "7952987A", "saves", "user", "scid"))), ["SARC0003"])
        names, said, _source = play_from("complete", True)             # its own profile stays, none is added
        self.assertEqual(names, ["SARC0003", "SettingsProfileSettings~1111111111111111"])
        self.assertNotIn("was added", said)
        with mock.patch.object(runone.datadir, "find_container", return_value={"state": "missing", "detail": "none"}):
            data = os.path.join(self.work, "none-play", "data")
            os.makedirs(data)
            runone.fill_play_folder({}, data, "folder", source, True, lambda text: None)   # no profile: no error

    def test_a_new_game_gets_an_empty_folder(self):
        data = os.path.join(self.work, "play", "data")
        os.makedirs(data)
        runone.fill_play_folder({}, data, "new", None, True, lambda text: None)
        self.assertEqual(os.listdir(data), [])


class InstalledLayout(unittest.TestCase):
    """Acceptance (WP-A): fake mode from <install>\\app (rbench\\, presets\\, routes\\, no tests\\), started by the
    Python of <install>\\runtime as the launcher does (RBENCH_LAUNCHER)."""

    def setUp(self):
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)

    def make_install(self):
        install = os.path.join(self.root, "inst")
        app = os.path.join(install, "app")
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for name in ("rbench", "presets", "routes"):
            shutil.copytree(os.path.join(paths.app_root(), name), os.path.join(app, name), ignore=ignore)
        runtime = os.path.join(install, "runtime")
        os.makedirs(runtime)
        # The runtime's python.exe: the standard library's venv redirector, pointed at this Python by pyvenv.cfg
        # (files of this PC; the real installer ships the embeddable Python there).
        redirector = os.path.join(sys.base_prefix, "Lib", "venv", "scripts", "nt", "python.exe")
        if not os.path.isfile(redirector):
            self.skipTest("this Python has no venv redirector to stand in for runtime\\python.exe")
        shutil.copy2(redirector, os.path.join(runtime, "python.exe"))
        with open(os.path.join(runtime, "pyvenv.cfg"), "w", encoding="utf-8") as handle:
            handle.write("home = %s\ninclude-system-site-packages = false\nversion = %d.%d.%d\n" % (
                sys.base_prefix, *sys.version_info[:3]))
        return install, app

    def test_a_fake_run_and_job_from_the_installed_layout(self):
        install, app = self.make_install()
        self.assertFalse(os.path.exists(os.path.join(app, "tests")))
        data = os.path.join(self.root, "data")
        request = os.path.join(self.root, "job.json")
        with open(request, "w", encoding="utf-8") as handle:
            json.dump({"runs": ["alder", "birch"], "preset": "a", "zones": "1", "repeats": 1, "warm": False},
                      handle)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from rbench import cli, paths; "
                "print('python:', paths.python_exe()); print('app:', paths.app_root()); "
                "sys.exit(cli.main(sys.argv[2:]))")
        env = {name: value for name, value in os.environ.items() if not name.upper().startswith("RBENCH_")}
        env.update({"RBENCH_LAUNCHER": os.path.join(install, "rbench-cli.exe"), "RBENCH_DATA_ROOT": data,
                    "RBENCH_FAKE_SPEED": "40"})
        python = os.path.join(install, "runtime", "python.exe")
        done = subprocess.run([python, "-I", "-c", code, app, "--fake", "job", request], cwd=self.root, env=env,
                              capture_output=True, timeout=600, stdin=subprocess.DEVNULL,
                              creationflags=winutil.CREATE_NO_WINDOW)
        output = (done.stdout + done.stderr).decode("utf-8", "replace")
        self.assertEqual(done.returncode, 0, output[-6000:])
        self.assertIn("python: %s" % python, output)
        self.assertIn("app: %s" % app, output)
        runs = sorted(os.listdir(os.path.join(data, "runs")))
        self.assertEqual(len(runs), 2, output[-4000:])
        for name in runs:
            with open(os.path.join(data, "runs", name, "run.json"), "r", encoding="utf-8") as handle:
                record = json.load(handle)
            self.assertEqual(record["status"], "complete", output[-4000:])
            self.assertIn("fake", record["flags"])
        self.assertTrue(os.path.isdir(os.path.join(data, "hosts")))
        self.assertTrue(os.path.isdir(os.path.join(data, "jobs")))
        self.assertFalse(os.path.exists(os.path.join(data, "LIVE-RUN.lock")))
        self.assertFalse(os.path.exists(os.path.join(data, "LIVE-JOB.lock")))


if __name__ == "__main__":
    unittest.main()
