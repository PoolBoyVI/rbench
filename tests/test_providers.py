# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hashlib
import json
import shutil
import subprocess
import unittest
from unittest import mock

import checks_support as cs
import core_support
from rbench import hosts, paths, pins, providers, report, runners, supervise, vendor, virage, winutil
from test_vendor import PACK_FILES, make_hook_pack, no_pins
from test_virage import DLL as FLIGHT_DLL, VERSION as FLIGHT_VERSION, release

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHVI_READY = """[22:22:35.366] ScriptHook VI core, ABI 1.10. Runner C:\\work\\hosts\\alder-shvi\\alder.exe; looking for the title on its command line
[22:22:35.991] ScriptHook VI core, ABI 1.10. Host game_scarlett_master.exe 0.0.0.0 (runner start)
[22:22:35.992] crash reports: not started: CreateProcess failed (2)
[22:22:35.992] overlay: off (shvi\\overlay.off)
[22:22:37.461] title: native table: 79 bound, 2 denied, 0 id mismatches, 0 outside the image
[22:22:37.500] plugin benchmark_flyover.asi: load returned 0
[22:22:37.513] ready: 1 plugin(s); scripts start after 30 offline ticks
[22:23:16.574] game-ready gate open: plugins run
[22:23:18.100] ready-check t=2 faded_in=1 gameplay_cam=0 playing=1 ped=1 pos=1.0,2.0,3.0 best_stable=0.00
"""


def write(path, data=b"x"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))


class ProxyPathTest(unittest.TestCase):
    def test_a_checkout_and_an_installed_rbench(self):
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: ""}):
            self.assertEqual(providers.proxy_build_path(),
                             os.path.join(paths.app_root(), "proxy", "build", providers.PROXY_NAME))
        install = os.path.join("C:\\some folder", "rbench")
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: os.path.join(install, "rbench.exe")}):
            self.assertEqual(providers.proxy_build_path(), os.path.join(install, "proxy", providers.PROXY_NAME))


class HookStateTest(unittest.TestCase):
    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        self.log = os.path.join(self.folder, "shvi.log")

    def state(self, text, provider="shvi"):
        write(self.log, text)
        return providers.hook_state(provider, self.log)

    def test_shvi(self):
        self.assertEqual(providers.hook_state("shvi", self.log), "waiting")
        self.assertEqual(self.state(SHVI_READY.split("[22:22:37.513]")[0]), "waiting")
        self.assertEqual(self.state(SHVI_READY), "ready")
        inert = self.state("title D:\\Games\\g.exe (build 1); waiting for the runner to map it\n"
                           "title not found in memory after 600 s; staying inert\n")
        self.assertTrue(inert.startswith("inert: "), inert)
        self.assertIn("staying inert", inert)
        none = self.state("plugin benchmark_flyover.asi: load failed (126)\nready: 0 plugin(s); nothing to run\n")
        self.assertTrue(none.startswith("inert: the hook loaded no plugin"), none)
        self.assertIn("load failed", none)

    def test_vise(self):
        ready = ("[INFO] script-thread inline hook installed at 0x00007FFEB5612550\n"
                 "[INFO] loaded plugin 'benchmark_flyover.asi'\n")
        self.assertEqual(self.state(ready, "vise"), "ready")
        self.assertEqual(self.state(ready.splitlines()[0] + "\n", "vise"), "waiting")
        inert = self.state("[WARN] script-thread inline hook skipped (prologue mismatch)\n", "vise")
        self.assertTrue(inert.startswith("inert: "))
        self.assertTrue(self.state(ready + "[INFO] DX12 ImGui overlay installed\n", "vise").startswith("inert"))
        self.assertEqual(self.state("plugin directory load complete: loaded=0, failed=1\n", "vise"),
                         "inert: VISE loaded no plugin")

    def test_log_tail(self):
        write(self.log, "one\n\ntwo\nthree\nfour\n")
        self.assertEqual(providers.hook_log_tail(self.log), "two | three | four")
        self.assertEqual(providers.hook_log_tail(os.path.join(self.folder, "none.log")), "")


class StartWatchTest(unittest.TestCase):
    """The watch of a run's first phase (providers.start_watch). The two old providers are judged by their hook's
    log, in the words the supervisor always used for them. A start that VIrage's flight file makes by itself is
    judged by the proxy's log, the file's mark in the run folder and the file's lines on the runner's output."""

    VERSION = cs.FLIGHT_FILE_VERSION
    RULES = virage.START_RULES[VERSION]
    STEPS = dict(RULES["steps"])
    STAGED = "D:\\data\\runs\\r1\\virage\\virage.dll"
    USE_THE_SAVE = "Leave --provider out to fly this runner from the benchmark save."
    AGAIN = "Run again, or leave --provider out to fly from the benchmark save."

    def setUp(self):
        self.run_dir = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.run_dir)
        self.proxy_log = os.path.join(self.run_dir, providers.PROXY_LOG)
        self.timing = supervise.Timing.for_runner(1200)

    def watch(self, flight_file=None):
        block = {"version": self.VERSION} if flight_file is None else flight_file
        return providers.start_watch("virage", self.run_dir, self.proxy_log, block)

    def proxy(self, *lines, **how):
        """Write the proxy's log: the given lines, or what the proxy says about the run's file (cs.proxy_lines)."""
        lines = list(lines) or cs.proxy_lines(self.STAGED, **how)
        write(self.proxy_log, "2000000000000 proxy active: constructed first line\n" + "\n".join(lines) + "\n")

    def mark(self, text=None):
        write(os.path.join(self.run_dir, self.RULES["loaded_file"]),
              self.RULES["loaded_text"] if text is None else text)

    def said(self, piece, before="", after=" (constructed rest)"):
        """A line of the runner's log with a piece of the flight file's words behind the file's marker."""
        return "%s%s %s%s" % (before, self.RULES["marker"], piece, after)

    # ---- the two old providers

    def test_the_factory_gives_each_provider_its_watch(self):
        log = os.path.join(self.run_dir, "shvi.log")
        self.assertEqual(providers._NEEDS_FLIGHT_FILE, "flight_file")
        self.assertIn(providers._NEEDS_FLIGHT_FILE, runners.NEEDS)
        for provider in runners.PROVIDERS:
            watch = providers.start_watch(provider, self.run_dir, log)
            wanted = providers.FlightFileWatch if runners.traits(provider).needs == "flight_file" \
                else providers.HookLogWatch
            self.assertIs(type(watch), wanted, provider)
        self.assertEqual([name for name in runners.PROVIDERS
                          if type(providers.start_watch(name, self.run_dir, log)) is providers.FlightFileWatch],
                         ["virage"])
        with self.assertRaises(KeyError):
            providers.start_watch("luau", self.run_dir, log)
        # Every failure code a watch can end a run with has its words in the report.
        for code in ("hook_inert", "hook_timeout", providers.FLIGHT_FILE_NOT_LOADED, providers.GAME_NOT_CHANGED,
                     virage.FLIGHT_FILE_REFUSED):
            self.assertIn(code, report.FAILURE_WORDS)
        self.assertEqual((providers.FLIGHT_FILE_NOT_LOADED, providers.GAME_NOT_CHANGED, virage.FLIGHT_FILE_REFUSED),
                         ("flight_file_not_loaded", "game_not_changed", "flight_file_refused"))

    def test_the_old_providers_are_judged_by_their_hooks_log_in_the_old_words(self):
        log = os.path.join(self.run_dir, "hook.log")
        vise_ready = ("[INFO] script-thread inline hook installed at 0x00007FFEB5612550\n"
                      "[INFO] loaded plugin 'benchmark_flyover.asi'\n")
        cases = (("shvi", SHVI_READY.split("[22:22:37.513]")[0], SHVI_READY,
                  "title not found in memory after 600 s; staying inert\n",
                  "title not found in memory after 600 s; staying inert"),
                 ("vise", vise_ready.splitlines()[0] + "\n", vise_ready,
                  "plugin directory load complete: loaded=0, failed=1\n", "VISE loaded no plugin"))
        for provider, waiting, ready, inert, reason in cases:
            with self.subTest(provider=provider):
                if os.path.exists(log):
                    os.remove(log)
                watch = providers.start_watch(provider, self.run_dir, log)
                self.assertEqual(watch.look(), ("waiting", None, ""))
                self.assertIsNone(watch.overdue(180.0, None, self.timing))
                self.assertEqual(watch.overdue(180.01, 5.0, self.timing), (
                    "hook_timeout", "the hook was not ready 180 s after the start; its log: empty or missing"))
                self.assertEqual(watch.startup_detail(1200.0),
                                 "no anchor event 1200 s after the start; the hook's log ends: nothing")
                write(log, waiting)
                self.assertEqual(watch.look(), ("waiting", None, ""))
                write(log, ready)
                self.assertEqual(watch.look(), ("ready", None, ""))
                # The hook's own log decides, whatever the runner prints: a line of the flight file means nothing.
                self.assertIs(watch.line(self.said(self.RULES["refusals"][0][0])), False)
                self.assertEqual(watch.look(), ("ready", None, ""))
                write(log, ready + inert)
                # The reason is the hook's line: what stands behind hook_state's "inert:".
                state = providers.hook_state(provider, log)
                self.assertEqual(watch.look(), ("failed", "hook_inert", state.partition(":")[2].strip()))
                self.assertEqual(watch.look()[2], reason)
                self.assertEqual((watch.notes(), watch.error_sentence("camera_not_on_route")), ((), None))
        write(log, "one\n\ntwo\nthree\nfour\n")
        watch = providers.start_watch("shvi", self.run_dir, log)
        self.assertEqual(watch.tail(), "two | three | four")
        # A practice run's waits are shorter; the seconds told stay the route's.
        fast = supervise.Timing.for_runner(1200, 40)
        self.assertIsNone(watch.overdue(4.5, None, fast))
        self.assertEqual(watch.overdue(4.51, None, fast), (
            "hook_timeout", "the hook was not ready 180 s after the start; its log: two | three | four"))
        self.assertEqual(watch.startup_detail(1200.0),
                         "no anchor event 1200 s after the start; the hook's log ends: two | three | four")

    # ---- VIrage's flight file

    def test_loaded_needs_the_proxys_word_and_the_files_own_mark(self):
        watch = self.watch()
        self.assertEqual(watch.look(), ("waiting", None, ""))
        self.proxy()
        self.assertEqual(watch.look(), ("waiting", None, ""))
        os.remove(self.proxy_log)
        self.mark()
        self.assertEqual(watch.look(), ("waiting", None, ""))
        self.assertEqual(watch.notes(), [])
        self.proxy()
        self.assertEqual(watch.look(), ("loaded", None, ""))
        self.assertEqual(watch.notes(), [
            "VIrage's flight file is in the runner and has started by itself (proxy.log: hook: loaded at "
            "0x7FFEB1830000, no start call asked; virage-loaded.txt: load-time thread)"])
        # Said once, and the two files are not read again.
        with mock.patch.object(providers, "_read_log", side_effect=AssertionError("read again")):
            self.assertEqual(watch.look(), ("loaded", None, ""))
        self.assertEqual(watch.notes(), [])

    def test_an_older_proxy_and_a_mark_of_the_other_start(self):
        # A proxy from before the load-only mode looks for a start function, finds none and leaves the file loaded.
        self.proxy(older=True)
        self.mark()
        self.assertEqual(self.watch().look(), ("loaded", None, ""))
        # The file appends to its mark. One that names the other start is not the start rbench asks for.
        both = self.RULES["loaded_text"] + "\n" + self.RULES["loaded_other_text"]
        for text in (self.RULES["loaded_other_text"], both, "something else", ""):
            self.mark(text)
            self.assertEqual(self.watch().look(), ("waiting", None, ""), text)

    def test_the_line_that_says_the_game_is_changed_ends_the_phase(self):
        for piece in (self.STEPS["tick"], self.STEPS["flyover"], self.RULES["waiting"]):
            with self.subTest(piece=piece):
                # Also without the proxy's log and the mark: a later sign proves the earlier ones.
                watch = self.watch()
                watch.line(self.said(self.STEPS["patching"]))
                watch.line(self.said(self.STEPS["boot"]))
                self.assertEqual(watch.look(), ("waiting", None, ""))
                # The runner and the file write to one output: the file's words may stand behind the runner's.
                watch.line(self.said(piece, before="2026-12-23T10:00:00.000000Z  INFO alder: constructed "))
                self.assertEqual(watch.look(), ("ready", None, ""))
                self.assertIsNone(watch.overdue(5000.0, 5000.0, self.timing))
        # The same words on a line without the file's marker are not the file's.
        watch = self.watch()
        self.proxy()
        self.mark()
        for piece in (self.STEPS["tick"], self.RULES["refusals"][0][0], self.RULES["waiting"]):
            watch.line("constructed runner line: %s" % piece)
        self.assertEqual(watch.look(), ("loaded", None, ""))
        self.assertEqual(watch.tail(), "")

    def test_every_refusal_ends_the_run_with_the_sentence_of_the_table(self):
        self.proxy()
        self.mark()
        for piece, code, sentence in self.RULES["refusals"]:
            with self.subTest(piece=piece):
                watch = self.watch()
                watch.line(self.said(self.STEPS["patching"]))
                watch.line(self.said(piece, before="constructed site "))
                self.assertEqual(watch.look(), ("failed", code, sentence))
                self.assertEqual(code, "flight_file_refused")
                self.assertTrue(sentence.endswith("."), sentence)
                self.assertNotIn(self.RULES["marker"], sentence)
                # The file's own line goes to the harness log, not into the sentence.
                self.assertEqual(watch.notes()[-1], "flight file: %s" % self.said(piece))
                self.assertIsNone(watch.overdue(5000.0, 5000.0, self.timing))
        # A line with two of the pieces is judged by the one the table tries first.
        first, later = self.RULES["refusals"][0], self.RULES["refusals"][3]
        watch = self.watch()
        watch.line(self.said("%s, %s" % (first[0], later[0])))
        self.assertEqual(watch.look()[2], first[2])
        # A refusal that comes after the game was changed ends the run all the same.
        watch = self.watch()
        watch.line(self.said(self.STEPS["tick"]))
        self.assertEqual(watch.look(), ("ready", None, ""))
        late = self.RULES["refusals"][-1]
        watch.line(self.said(late[0]))
        self.assertEqual(watch.look(), ("failed", late[1], late[2]))

    def test_a_line_says_whether_a_look_is_due_at_once(self):
        # True for the first line that says the game is changed and for the first refusal: the supervisor then
        # looks in the same round, before it reads the flight's events. Every other line can wait for the next look.
        watch = self.watch()
        told = [watch.line(line) for line in (
            "a line of the runner", self.said(self.STEPS["patching"]), self.said(self.STEPS["boot"]),
            self.said(self.STEPS["tick"]), self.said(self.RULES["prologue"]), self.said(self.STEPS["flyover"]),
            self.said(self.RULES["waiting"]), self.said(self.RULES["refusals"][-1][0]),
            self.said(self.RULES["refusals"][0][0]))]
        self.assertEqual(told, [False, False, False, True, False, False, False, True, False])
        # Without the line of the step itself, the first later sign is the news.
        watch = self.watch()
        self.assertEqual([watch.line(self.said(self.RULES["waiting"])) for _ in range(3)], [True, False, False])

    def test_a_proxy_that_could_not_load_the_file_ends_the_run_at_once(self):
        for line in ("2000000050000 hook: not loaded, LoadLibraryExW error 225",
                     "2000000050000 hook: no such file, error 2: %s" % self.STAGED,
                     "2000000050000 hook: RBENCH_HOOK_DLL is not set, no hook is started"):
            with self.subTest(line=line):
                self.proxy("2000000040000 hook: loading %s" % self.STAGED, line)
                state, code, detail = self.watch().look()
                self.assertEqual((state, code), ("failed", "flight_file_not_loaded"))
                self.assertEqual(detail, "rbench's controller proxy could not load VIrage's flight file into the "
                                         "runner (its log says: %s). Something on this PC may have changed or removed "
                                         "the run's copy of the file, for example an antivirus program. %s"
                                 % (line.partition(" ")[2], self.AGAIN))

    def test_a_file_that_is_not_loaded_in_time(self):
        watch = self.watch()
        # Before its deadline nothing ends the wait, however long ago the runner mapped the game.
        self.assertIsNone(watch.overdue(180.0, 179.0, self.timing))
        self.assertEqual(watch.overdue(180.01, None, self.timing), (
            "flight_file_not_loaded",
            "The runner did not load rbench's controller proxy within 180 s of its start, so VIrage's flight file "
            "was never loaded. This runner may load its controller library late, or in a way of its own. "
            + self.USE_THE_SAVE))
        self.proxy("2000000040000 hook: loading %s" % self.STAGED)
        self.assertEqual(watch.overdue(180.01, None, self.timing), (
            "flight_file_not_loaded",
            "rbench's controller proxy did not load VIrage's flight file within 180 s of the runner's start. The "
            "proxy's log ends: proxy active: constructed first line | hook: loading %s. %s"
            % (self.STAGED, self.AGAIN)))
        self.proxy()
        self.assertEqual(watch.overdue(180.01, None, self.timing), (
            "flight_file_not_loaded",
            "Windows loaded VIrage's flight file into the runner, but the file did not start by itself within 180 s "
            "of the runner's start. " + self.AGAIN))
        self.mark(self.RULES["loaded_other_text"])
        self.assertEqual(watch.overdue(180.01, None, self.timing)[1], (
            "Windows loaded VIrage's flight file into the runner, but the file did not start by itself within 180 s "
            "of the runner's start. Its mark in the run folder says the runner started it, which rbench does not "
            "ask for. " + self.AGAIN))
        # The last look may be a moment old: a file that came just before the deadline is seen.
        self.mark()
        self.assertIsNone(watch.overdue(180.01, None, self.timing))
        self.assertEqual(watch.look(), ("loaded", None, ""))
        # A practice run's wait is shorter; the seconds told stay the route's.
        fast = supervise.Timing.for_runner(1200, 40)
        late = self.watch()
        os.remove(self.proxy_log)
        self.assertIsNone(late.overdue(4.5, None, fast))
        self.assertIn("within 180 s of its start", late.overdue(4.51, None, fast)[1])

    def test_a_file_that_was_heard_is_never_told_as_not_loaded(self):
        # The file's own lines stand on the runner's output, and neither the proxy's log nor the file's mark can
        # be read. The file is in the runner all the same. The run is not ended with the words that it was never
        # loaded: the wait for the game's change counts, and its words are true.
        watch = self.watch()
        watch.line(self.said(self.STEPS["patching"]))
        watch.line(self.said(self.STEPS["boot"]))
        self.assertEqual(watch.look(), ("waiting", None, ""))
        # The supervisor asks in every round: the file is first known in the runner one second after the start.
        self.assertIsNone(watch.overdue(1.0, None, self.timing))
        self.assertIsNone(watch.overdue(180.01, 120.0, self.timing))
        self.assertIsNone(watch.overdue(1200.0, None, self.timing))
        short = "The flight file was loaded and the runner had the game in memory, but 120 s later the file had not "
        for elapsed, mapped, said in ((180.01, 120.01, short),
                                      (150.0, 120.01, short),
                                      (1200.01, None, "The flight file was loaded, but 1200 s after the runner's "
                                                      "start it had not ")):
            code, detail = watch.overdue(elapsed, mapped, self.timing)
            self.assertEqual(code, "game_not_changed")
            self.assertTrue(detail.startswith(said + "reported that the game was changed. "), detail)
        # Without a line of the file the old answer stands, whatever the runner said about the game.
        silent = self.watch()
        silent.line("2026-12-23T10:00:00.000000Z  INFO alder: constructed line without the file's marker")
        self.assertEqual(silent.overdue(180.01, 179.0, self.timing)[0], "flight_file_not_loaded")
        # The line that says the game is changed still ends the phase for a file that was only heard.
        watch.line(self.said(self.STEPS["tick"]))
        self.assertEqual(watch.look(), ("ready", None, ""))
        self.assertIsNone(watch.overdue(5000.0, 5000.0, self.timing))

    def test_what_the_first_phase_waits_for_is_said_for_a_new_game_only(self):
        # A new game can stay in its first phase for minutes, so its watch has a progress line. The watch of a
        # hook's log has none: the first phase of a flight from a save is told as it always was.
        for provider in ("shvi", "vise"):
            old = providers.start_watch(provider, self.run_dir, os.path.join(self.run_dir, "hook.log"))
            self.assertIsNone(old.wait_note(), provider)
        watch = self.watch()
        self.assertEqual(watch.wait_note(), "waiting for the runner to load VIrage's flight file")
        self.proxy()
        self.mark()
        self.assertEqual(watch.look(), ("loaded", None, ""))
        self.assertEqual(watch.wait_note(), "waiting for VIrage's flight file to change the game")
        heard = self.watch()
        os.remove(self.proxy_log)
        heard.line(self.said(self.STEPS["patching"]))
        self.assertEqual((heard.look(), heard.wait_note()),
                         (("waiting", None, ""), "waiting for VIrage's flight file to change the game"))

    def test_a_loaded_file_that_does_not_change_the_game_in_time(self):
        causes = ("Likely causes: this runner loads its controller library too late for the file, or the game is "
                  "another version than the file knows. " + self.USE_THE_SAVE)
        self.proxy()
        self.mark()
        watch = self.watch()
        watch.line(self.said(self.STEPS["patching"]))
        self.assertEqual(watch.look(), ("loaded", None, ""))
        # The file is first known in the runner 2 s after the start. Counted from the moment the runner's line
        # that the game is mapped was read, which here comes later.
        self.assertIsNone(watch.overdue(2.0, None, self.timing))
        self.assertIsNone(watch.overdue(500.0, 120.0, self.timing))
        self.assertEqual(watch.overdue(500.0, 120.01, self.timing), (
            "game_not_changed", "The flight file was loaded and the runner had the game in memory, but 120 s later "
                                "the file had not reported that the game was changed. " + causes))
        # A runner that prints no such line gets the whole start-up time.
        self.assertIsNone(watch.overdue(1200.0, None, self.timing))
        self.assertEqual(watch.overdue(1200.01, None, self.timing), (
            "game_not_changed", "The flight file was loaded, but 1200 s after the runner's start it had not reported "
                                "that the game was changed. " + causes))
        fast = supervise.Timing.for_runner(1200, 40)
        self.assertEqual(fast.changed_timeout_s, 3.0)
        self.assertIsNone(watch.overdue(6.0, 3.0, fast))
        self.assertIn("the runner had the game in memory, but 120 s later", watch.overdue(6.0, 3.01, fast)[1])
        self.assertIn("1200 s after the runner's start", watch.overdue(30.01, None, fast)[1])
        # Once the game is changed no deadline of this phase counts any more.
        watch.line(self.said(self.STEPS["tick"]))
        self.assertIsNone(watch.overdue(5000.0, 5000.0, self.timing))

    def test_a_file_that_is_loaded_late_has_its_own_time_to_change_the_game(self):
        # Windows may load the file up to 180 s after the runner's start. The 120 s then count from the moment the
        # file is known in the runner, not from the runner's line long before.
        watch = self.watch()
        self.assertEqual(watch.look(), ("waiting", None, ""))
        self.assertIsNone(watch.overdue(130.0, 125.0, self.timing))
        self.proxy()
        self.mark()
        self.assertEqual(watch.look(), ("loaded", None, ""))
        self.assertIsNone(watch.overdue(130.1, 125.1, self.timing))
        self.assertIsNone(watch.overdue(250.0, 245.0, self.timing))
        code, text = watch.overdue(251.0, 246.0, self.timing)
        self.assertEqual(code, "game_not_changed")
        # The sentence names both moments, so it reads the same whichever came last.
        self.assertTrue(text.startswith("The flight file was loaded and the runner had the game in memory, but 120 s "
                                        "later the file had not reported that the game was changed. "), text)

    def test_the_files_lines_are_told_and_never_kept_without_bound(self):
        watch = self.watch()
        lines = [self.said(piece) for piece in (self.STEPS["patching"], self.STEPS["boot"], self.STEPS["tick"],
                                                self.RULES["prologue"])]
        for line in lines:
            watch.line("  " + line + "  ")
        self.assertEqual(watch.notes(), ["flight file: %s" % line for line in lines])
        self.assertEqual(watch.notes(), [])
        # While it waits for the game the file repeats one line every two seconds, for up to half an hour.
        for second in range(2, 4000, 2):
            watch.line(self.said(self.RULES["waiting"], after=" t=%d constructed" % second))
        self.assertEqual(watch.notes(), [])
        self.assertEqual(watch.tail(), " | ".join(self.said(self.RULES["waiting"], after=" t=%d constructed" % second)
                                                  for second in (3994, 3996, 3998)))
        self.assertEqual(watch.startup_detail(1200.0),
                         "The flight file did not report the player in the open world within 1200 s of the runner's "
                         "start. Its last lines: " + watch.tail())
        self.assertEqual(self.watch().startup_detail(1200.0),
                         "The flight file did not report the player in the open world within 1200 s of the runner's "
                         "start. Its last lines: none")
        # Other lines are told up to a limit, a refusal always, and a long line is cut.
        for number in range(50):
            watch.line(self.said("constructed line %d" % number))
        self.assertEqual(len(watch.notes()), watch.ECHOED - len(lines))
        watch.line(self.said(self.RULES["refusals"][2][0], after=" " + "x" * 500))
        told = watch.notes()
        self.assertEqual(len(told), 1)
        self.assertEqual(len(told[0]), len("flight file: ") + watch.LINE_CHARS)
        self.assertEqual(watch.look()[:2], ("failed", "flight_file_refused"))
        kept = [value for value in vars(watch).values() if isinstance(value, (list, tuple, dict, set)) or
                type(value).__name__ == "deque"]
        self.assertLessEqual(max(len(value) for value in kept if value is not watch.rules
                                 and value is not watch.refusal), watch.TAIL)

    def test_the_watch_reads_two_small_files_and_never_the_runners_log(self):
        runner_log = os.path.join(self.run_dir, "runner.log")
        write(runner_log, "\n".join(cs.FLIGHT_FILE_LINES) + "\n")
        read, real = [], providers._read_log

        def recorded(path):
            read.append(path)
            return real(path)

        with mock.patch.object(providers, "_read_log", recorded):
            watch = self.watch()
            self.assertEqual(watch.look(), ("waiting", None, ""))
            self.assertEqual(read, [self.proxy_log, os.path.join(self.run_dir, self.RULES["loaded_file"])])
            del read[:]
            for line in cs.FLIGHT_FILE_LINES:
                watch.line(line)
            self.assertEqual(watch.look(), ("ready", None, ""))
            self.assertEqual(read, [])

    def test_an_error_event_gets_the_sentence_of_the_table(self):
        watch = self.watch()
        for name in list(self.RULES["errors"]) + ["a_name_nobody_knows"]:
            self.assertEqual(watch.error_sentence(name), virage.error_sentence(name, self.VERSION))
        self.assertEqual(watch.error_sentence("camera_not_on_route"),
                         "The camera did not stay on the route during the flight. Run again.")
        self.assertIn("a_name_nobody_knows", watch.error_sentence("a_name_nobody_knows"))

    def test_the_version_whose_texts_the_watch_looks_for(self):
        newest = list(virage.START_RULES)[-1]
        # The checkout pins a version this rbench holds texts for: a practice run plays and is watched by them.
        self.assertEqual(providers.practice_start_version(), virage.pin()["version"])
        self.assertEqual(self.watch().version, self.VERSION)
        self.assertIs(self.watch().rules, virage.START_RULES[self.VERSION])
        # A record that names no version, or one without texts here, comes from a practice run (staging refuses
        # such a real run): it is watched by the texts the practice runner plays.
        no_table = {"version": "9.9.9", "files": {}}
        for pin in (mock.patch.object(virage, "pin", return_value=no_table),
                    mock.patch.object(virage, "pin", side_effect=virage.VirageError("no release named (constructed)"))):
            with pin:
                self.assertEqual(providers.practice_start_version(), newest)
                for block in ({}, {"version": "9.9.9"}, {"version": None}, {"version": "practice", "fake": True}):
                    self.assertEqual(self.watch(block).version, newest, block)
                self.assertEqual(providers.start_watch("virage", self.run_dir, self.proxy_log).version, newest)
                self.assertEqual(self.watch({"version": self.VERSION}).version, self.VERSION)


VISE_FILES = {
    "xinput1_4.dll": b"MZ constructed proxy",
    "vise_core.dll": b"MZ constructed vise core",
    "profiles/1.0.2.1.json": b"{}",
    "profiles/natives.1.0.2.1.json": b"{}",
    "licenses/VISE.txt": b"constructed",
    "licenses/vicehook.txt": b"constructed",
    "licenses/Luau.txt": b"constructed",
}


class StageTest(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(self.run_dir)
        self.host = {"host_dir": os.path.join(self.work, "hosts", "alder-shvi")}
        write(os.path.join(self.host["host_dir"], "alder.exe"), b"MZ")
        self.pack = os.path.join(self.work, "hookpack")
        self.proxy = os.path.join(self.work, "proxy", "build", providers.PROXY_NAME)
        write(self.proxy, b"MZ constructed rbench proxy")
        for patcher in (no_pins(), mock.patch.object(providers, "proxy_build_path", return_value=self.proxy)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def cfg(self, fake=False):
        cfg = core_support.fake_config(self.work, fake=fake)
        cfg["hook_pack_dir"] = self.pack
        return cfg

    def vendor(self):
        """The hook pack and an installed VISE, both constructed."""
        make_hook_pack(self.pack)
        vise = vendor.vise_dir(self.cfg(), vendor.VISE_VERSION)
        for name, data in VISE_FILES.items():
            write(os.path.join(vise, *name.split("/")), data)
        write(os.path.join(vise, "SHA256SUMS.txt"), "".join(
            "%s  %s\n" % (hashlib.sha256(data).hexdigest(), name) for name, data in VISE_FILES.items()))
        write(os.path.join(vise, "vise.ini"), vendor.VISE_INI)
        write(os.path.join(vise, "rbench-vise.json"), "{}")
        write(os.path.join(vise, "plugins", "vise-luau.asi"), b"luau")

    def test_combinations(self):
        self.assertIsNone(providers.check_combination("shvi", "keys"))
        self.assertIsNone(providers.check_combination("shvi", "script"))
        self.assertIsNone(providers.check_combination("vise", "script"))
        self.assertIn("needs provider shvi", providers.check_combination("vise", "keys"))
        self.assertIn("unknown provider", providers.check_combination("luau", "keys"))
        self.assertIn("unknown input", providers.check_combination("shvi", "mouse"))
        with self.assertRaises(providers.ProviderError):
            providers.stage("vise", self.cfg(fake=True), self.host, self.run_dir, "keys")

    def test_every_pair_of_provider_and_input(self):
        # The pairs that went together before the new provider still do, the one that did not still does not and
        # says the same words, and the new provider goes with the input that presses nothing and with no other.
        accepted = {("shvi", "keys"), ("shvi", "script"), ("vise", "script"), ("virage", "none")}
        self.assertEqual(runners.PROVIDERS, ("shvi", "vise", "virage"))
        self.assertEqual(runners.INPUT_METHODS, ("keys", "script", "none"))
        for provider in runners.PROVIDERS:
            for method in runners.INPUT_METHODS:
                with self.subTest(provider=provider, input=method):
                    problem = providers.check_combination(provider, method)
                    if (provider, method) in accepted:
                        self.assertIsNone(problem)
                    else:
                        self.assertIsInstance(problem, str)
                        self.assertNotIn("\n", problem)
        self.assertEqual(providers.check_combination("vise", "keys"),
                         "input method keys needs provider shvi: only our proxy has the virtual controller; "
                         "use --input script with provider vise")
        for method in ("keys", "script"):
            self.assertEqual(providers.check_combination("virage", method),
                             "provider virage starts a new game and presses no button: leave --input out (or use "
                             "--input none)")
        self.assertEqual(providers.check_combination("shvi", "none"),
                         "input method none needs provider virage: a flight from the benchmark save needs the "
                         "accept presses; use --input keys with provider shvi")
        self.assertEqual(providers.check_combination("vise", "none"),
                         "input method none needs provider virage: a flight from the benchmark save needs the "
                         "accept presses; use --input script with provider vise")
        # Names that are none, of either kind and of any type, are said to be unknown.
        for provider in ("luau", "", None, 3, ["shvi"], ("shvi", "vise"), "SHVI"):
            self.assertEqual(providers.check_combination(provider, "keys"), "unknown provider %r" % (provider,))
        for method in ("mouse", "", None, 3, ["keys"], ("keys", "script"), "KEYS"):
            for provider in runners.PROVIDERS:
                self.assertEqual(providers.check_combination(provider, method),
                                 "unknown input method %r" % (method,))
        # stage refuses a pair before it touches anything, for every provider.
        before = sorted(os.listdir(self.host["host_dir"]))
        for provider, method in (("vise", "keys"), ("virage", "keys"), ("virage", "script"), ("shvi", "none"),
                                 ("vise", "none"), ("luau", "keys"), ("shvi", "mouse")):
            for fake in (True, False):
                with self.assertRaises(providers.ProviderError) as caught:
                    providers.stage(provider, self.cfg(fake=fake), self.host, self.run_dir, method)
                self.assertEqual(str(caught.exception), providers.check_combination(provider, method))
        self.assertEqual(os.listdir(self.run_dir), [])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), before)

    def test_every_provider_has_its_staging_and_its_log(self):
        self.assertEqual(sorted(providers._STAGES), sorted(runners.PROVIDERS))
        self.assertEqual(providers.hook_log_path("shvi", self.host, self.run_dir),
                         os.path.join(self.run_dir, "shvi", "shvi.log"))
        self.assertEqual(providers.hook_log_path("vise", self.host, self.run_dir),
                         os.path.join(self.host["host_dir"], providers.VISE_LOG))
        self.assertEqual(providers.hook_log_path("virage", self.host, self.run_dir),
                         os.path.join(self.run_dir, "proxy.log"))
        with self.assertRaises(providers.ProviderError):
            providers.hook_log_path("luau", self.host, self.run_dir)
        # In practice mode each staging names the log that hook_log_path names.
        for number, (provider, method) in enumerate((("shvi", "keys"), ("vise", "script"), ("virage", "none"))):
            run_dir = os.path.join(self.work, "runs", "log-%d" % number)
            os.makedirs(run_dir)
            staged = providers.stage(provider, self.cfg(fake=True), self.host, run_dir, method)
            self.assertEqual(sorted(staged), ["env", "hook_log"], provider)
            self.assertEqual(staged["hook_log"], providers.hook_log_path(provider, self.host, run_dir))
            providers.unstage(provider, self.cfg(fake=True), self.host, run_dir)
        # The proxy's own texts stand in runners, where the watch of a start and the practice runner read them
        # without loading the checks. The checks have the same three names: the same words, one meaning.
        from rbench import checks_api
        for name in ("PROXY_LOG", "PROXY_LOADING", "PROXY_LOADED"):
            self.assertEqual(getattr(runners, name), getattr(checks_api, name), name)
        self.assertEqual(providers.PROXY_LOG, runners.PROXY_LOG)

    @unittest.skipUnless(os.name == "nt", "the modules of a run import only on Windows")
    def test_a_run_loads_without_the_checks(self):
        # runone imports the checks late and by name, so that a build whose checks cannot be imported still
        # starts and says so in words. Staging, the watch of a start and the supervisor must not load them first.
        code = ("import sys; sys.path.insert(0, sys.argv[1]); sys.modules['rbench.checks_api'] = None; "
                "import rbench.providers, rbench.supervise, rbench.runone; print('loaded')")
        done = subprocess.run([sys.executable, "-I", "-c", code, REPO], capture_output=True, timeout=120,
                              stdin=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        self.assertEqual((done.returncode, done.stdout.decode("utf-8", "replace").strip()), (0, "loaded"),
                         done.stderr.decode("utf-8", "replace"))

    def test_the_files_a_run_record_hashes_lie_where_staging_puts_them(self):
        self.vendor()
        cfg = self.cfg()
        root = os.path.join(self.run_dir, "shvi")
        self.assertEqual(providers.staged_files("shvi", self.host, self.run_dir), {
            "hook": os.path.join(root, "shvi_core.dll"),
            "plugin": os.path.join(root, "plugins", providers.PLUGIN_NAME)})
        staged = providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        found = providers.staged_files("shvi", self.host, self.run_dir)
        self.assertEqual(found["hook"], staged["env"]["RBENCH_HOOK_DLL"])
        self.assertEqual(hosts.sha256_file(found["hook"]), hashlib.sha256(PACK_FILES["shvi_core.dll"]).hexdigest())
        self.assertEqual(hosts.sha256_file(found["plugin"]),
                         hashlib.sha256(PACK_FILES["plugins/benchmark_flyover.asi"]).hexdigest())
        # VISE's files lie beside the program while the run lasts.
        second = os.path.join(self.work, "runs", "r2")
        os.makedirs(second)
        providers.stage("vise", cfg, self.host, second, "script")
        found = providers.staged_files("vise", self.host, second)
        folder = self.host["host_dir"]
        self.assertEqual(found, {"hook": os.path.join(folder, "vise_core.dll"),
                                 "plugin": os.path.join(folder, "plugins", providers.PLUGIN_NAME)})
        self.assertEqual(hosts.sha256_file(found["hook"]), hashlib.sha256(VISE_FILES["vise_core.dll"]).hexdigest())
        self.assertTrue(os.path.isfile(found["plugin"]))
        providers.unstage("vise", cfg, self.host, second)
        # The new provider has one file, in the run folder, and no plugin.
        self.assertEqual(providers.staged_files("virage", self.host, self.run_dir), {
            "hook": os.path.join(self.run_dir, "virage", "virage.dll"), "plugin": None})
        with self.assertRaises(providers.ProviderError):
            providers.staged_files("luau", self.host, self.run_dir)

    def test_shvi_environment(self):
        cfg = self.cfg(fake=True)
        staged = providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        root = os.path.join(self.run_dir, "shvi")
        self.assertEqual(staged["env"], {
            "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(root, "shvi_core.dll"),
            "RBENCH_PROXY_LOG": os.path.join(self.run_dir, "proxy.log"),
            "RBENCH_KEYS_FILE": os.path.join(self.run_dir, "keys.txt")})
        self.assertNotIn("BENCHMARK_SHVI_ROOT", staged["env"])
        self.assertEqual(staged["hook_log"], os.path.join(root, "shvi.log"))
        self.assertTrue(os.path.isfile(os.path.join(root, "overlay.off")))
        self.assertTrue(os.path.isfile(os.path.join(root, "crash_report.off")))
        script = providers.stage("shvi", cfg, self.host, os.path.join(self.work, "runs", "r2"), "script")
        self.assertNotIn("RBENCH_KEYS_FILE", script["env"])

    def test_shvi_staging_copies_the_three_hook_files_and_the_proxy(self):
        self.vendor()
        cfg = self.cfg()
        # Other files of the pack, and a stray plugin or an old log beside it, never reach the run.
        write(os.path.join(self.pack, "plugins", "hello.asi"), b"stray")
        write(os.path.join(self.pack, "shvi.log"), b"old log")
        staged = providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertNotIn("BENCHMARK_SHVI_ROOT", staged["env"])
        root = os.path.join(self.run_dir, "shvi")
        found = sorted(os.path.relpath(os.path.join(base, name), root).replace("\\", "/")
                       for base, _, names in os.walk(root) for name in names)
        self.assertEqual(found, ["crash_report.off", "natives/1794606036.json", "overlay.off",
                                 "plugins/benchmark_flyover.asi", "shvi_core.dll"])
        for name in ("shvi_core.dll", "natives/1794606036.json", "plugins/benchmark_flyover.asi"):
            with open(os.path.join(root, *name.split("/")), "rb") as handle:
                self.assertEqual(handle.read(), PACK_FILES[name], name)
        proxy = os.path.join(self.host["host_dir"], providers.PROXY_NAME)
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(self.proxy))
        providers.unstage("shvi", cfg, self.host, self.run_dir)      # nothing to undo
        self.assertTrue(os.path.isfile(proxy))
        with self.assertRaises(providers.ProviderError):          # one hook folder per run
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")

    @unittest.skipUnless(os.path.isfile(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                     "proxy", "build", providers.PROXY_NAME)),
                         "the proxy DLL is not built")
    def test_the_built_proxy_is_put_beside_the_host(self):
        self.vendor()
        built = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "proxy", "build",
                             providers.PROXY_NAME)
        with mock.patch.object(providers, "proxy_build_path", return_value=built):
            providers.stage("shvi", self.cfg(), self.host, self.run_dir, "script")
        proxy = os.path.join(self.host["host_dir"], providers.PROXY_NAME)
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(built))

    def test_shvi_staging_needs_a_verified_hook_pack(self):
        cfg = self.cfg()
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertIn("the hook pack is missing", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "shvi")))
        self.vendor()
        with open(os.path.join(self.pack, "plugins", "benchmark_flyover.asi"), "r+b") as handle:
            handle.write(b"X")
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("shvi", cfg, self.host, self.run_dir, "keys")
        self.assertIn("plugins/benchmark_flyover.asi", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "shvi")))

    def test_vendor_paths(self):
        paths = providers.vendor_paths(self.cfg())
        self.assertEqual(paths["hook_pack_dir"], self.pack)
        self.assertEqual(paths["hook"], os.path.join(self.pack, "shvi_core.dll"))
        self.assertEqual(paths["natives"], os.path.join(self.pack, "natives", "1794606036.json"))
        self.assertEqual(paths["plugin"], os.path.join(self.pack, "plugins", providers.PLUGIN_NAME))
        self.assertEqual(paths["vise_dir"], os.path.join(self.work, "vendor", "vise", vendor.VISE_VERSION))
        self.assertNotIn("save_dir", paths)

    def test_vise_stage_and_unstage(self):
        self.vendor()
        cfg = self.cfg()
        folder = self.host["host_dir"]
        staged = providers.stage("vise", cfg, self.host, self.run_dir, "script")
        self.assertEqual(staged, {"env": {}, "hook_log": os.path.join(folder, providers.VISE_LOG)})
        for name in providers.VISE_ROOT_FILES + ("profiles/1.0.2.1.json", "plugins/" + providers.PLUGIN_NAME):
            self.assertTrue(os.path.isfile(os.path.join(folder, name.replace("/", os.sep))), name)
        with open(os.path.join(folder, "vise.ini"), "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), vendor.VISE_INI)
        with open(os.path.join(folder, "plugins", providers.PLUGIN_NAME), "rb") as handle:
            self.assertEqual(handle.read(), PACK_FILES["plugins/benchmark_flyover.asi"])
        self.assertFalse(os.path.exists(os.path.join(folder, "plugins", "vise-luau.asi")))
        with open(os.path.join(folder, providers.STAGED_RECORD), "r", encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["run_dir"], self.run_dir)
        write(os.path.join(folder, providers.VISE_LOG), "[INFO] vise log\n")
        providers.unstage("vise", cfg, self.host, self.run_dir)
        self.assertEqual(sorted(os.listdir(folder)), ["alder.exe"])
        with open(os.path.join(self.run_dir, "hook.log"), "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "[INFO] vise log\n")
        providers.unstage("vise", cfg, self.host, self.run_dir)      # twice is harmless

    def test_vise_needs_its_install(self):
        make_hook_pack(self.pack)
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("vise", self.cfg(), self.host, self.run_dir, "script")
        self.assertIn("VISE is not ready", str(caught.exception))
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["alder.exe"])

    def test_leftovers_of_a_crashed_vise_run_are_removed(self):
        self.vendor()
        cfg = self.cfg()
        providers.stage("vise", cfg, self.host, self.run_dir, "script")
        self.assertEqual(providers.unstage_leftovers(cfg), [])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["alder.exe"])

    def library_host(self):
        """A library build's host (<library>\\runners\\<id>\\hosts\\<key>-vise) with a runner exe in it."""
        runner = os.path.join(self.work, "library", "runners", "my-alder")
        write(os.path.join(runner, "runner.json"), "{}")
        host = {"host_dir": os.path.join(runner, "hosts", "rel-v1.0-0123abcd-vise")}
        write(os.path.join(host["host_dir"], "alder.exe"), b"MZ")
        return host

    def stage_both(self, cfg):
        """VISE staged into the old-form host and into a library host, each for a run of its own, with a log."""
        library_host = self.library_host()
        library_run = os.path.join(self.work, "runs", "r2")
        os.makedirs(library_run)
        for host, run_dir in ((self.host, self.run_dir), (library_host, library_run)):
            providers.stage("vise", cfg, host, run_dir, "script")
            write(os.path.join(host["host_dir"], providers.VISE_LOG), "[INFO] log of %s\n" % os.path.basename(run_dir))
        return library_host, library_run

    def test_leftovers_in_library_hosts_are_removed_too(self):
        self.vendor()
        cfg = self.cfg()
        library_host, library_run = self.stage_both(cfg)
        self.assertTrue(os.path.isfile(os.path.join(library_host["host_dir"], providers.STAGED_RECORD)))
        # Without WP-E2's hosts.host_dirs the same rule is applied here.
        with mock.patch.object(hosts, "host_dirs", None, create=True):
            self.assertEqual(providers.unstage_leftovers(cfg), [])
        for host, run_dir in ((self.host, self.run_dir), (library_host, library_run)):
            self.assertEqual(sorted(os.listdir(host["host_dir"])), ["alder.exe"])
            with open(os.path.join(run_dir, "hook.log"), "r", encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "[INFO] log of %s\n" % os.path.basename(run_dir))

    def test_leftovers_use_the_host_list_of_the_hosts_module(self):
        self.vendor()
        cfg = self.cfg()
        library_host, _ = self.stage_both(cfg)
        listed = []

        def host_dirs(given):
            listed.append(given)
            return [library_host["host_dir"]]

        with mock.patch.object(hosts, "host_dirs", host_dirs, create=True):
            self.assertEqual(providers.unstage_leftovers(cfg), [])
        self.assertEqual(listed, [cfg])
        self.assertEqual(sorted(os.listdir(library_host["host_dir"])), ["alder.exe"])
        self.assertIn(providers.STAGED_RECORD, os.listdir(self.host["host_dir"]))     # not listed, not touched

        def broken(given):
            raise OSError("constructed failure")

        with mock.patch.object(hosts, "host_dirs", broken, create=True):
            problems = providers.unstage_leftovers(cfg)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("could not be listed", problems[0])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["alder.exe"])  # cleaned by the own rule

    def test_an_unreadable_library_does_not_stop_the_clean_up(self):
        self.vendor()
        cfg = self.cfg()
        self.stage_both(cfg)
        from rbench import library
        with mock.patch.object(hosts, "host_dirs", None, create=True), \
                mock.patch.object(library, "runner_ids", side_effect=OSError("constructed failure")):
            problems = providers.unstage_leftovers(cfg)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("the runner library could not be read", problems[0])
        self.assertEqual(sorted(os.listdir(self.host["host_dir"])), ["alder.exe"])


NOT_STARTED = " The game was not started."
# The sentence for a flight file that was never downloaded, word for word (preflight and staging both say it).
MISSING = ("VIrage's flight file is not downloaded yet. Download it first (run: rbench-cli virage install), or "
           "leave --provider out to fly from the benchmark save.")
SEVEN = ("RBENCH_PROXY", "RBENCH_HOOK_DLL", "RBENCH_HOOK_ENTRY", "RBENCH_PROXY_LOG", "VIRAGE_FLIGHT",
         "BENCHMARK_BOOT_FALLBACK", "BENCHMARK_GAME_EXE")


def listing(folder):
    """Every file and folder below folder, as relative paths with forward slashes, sorted."""
    found = []
    for base, folders, names in os.walk(folder):
        found += [os.path.relpath(os.path.join(base, name), folder).replace(os.sep, "/") for name in folders + names]
    return sorted(found)


class VirageStageTest(unittest.TestCase):
    """Provider virage: VIrage's flight file is staged from a constructed release (test_virage.release) that was
    installed through virage.install with a copy of the zip as its download. The host folder is the one of
    provider shvi, with a constructed program in it."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.run_dir = os.path.join(self.work, "runs", "r1")
        os.makedirs(self.run_dir)
        self.host = {"host_dir": os.path.join(self.work, "hosts", "alder-shvi")}
        write(os.path.join(self.host["host_dir"], "alder.exe"), b"MZ")
        self.pack = os.path.join(self.work, "hookpack")
        self.proxy = os.path.join(self.work, "proxy", "build", providers.PROXY_NAME)
        write(self.proxy, b"MZ constructed rbench proxy")
        self.game = os.path.join(self.work, "game", "game.exe")
        write(self.game, b"MZ constructed game program")
        self.zip = os.path.join(self.work, "source", "release.zip")
        self.pin = release(self.zip)
        self.kept = os.path.join(self.work, "vendor", "virage", FLIGHT_VERSION)
        self.staged = os.path.join(self.run_dir, "virage", "virage.dll")
        # The constructed release has a version of its own: it reads as a version whose start-up texts are known.
        rules = mock.patch.dict(virage.START_RULES, {FLIGHT_VERSION: next(iter(virage.START_RULES.values()))})
        for patcher in (no_pins(), mock.patch.object(providers, "proxy_build_path", return_value=self.proxy),
                        mock.patch.object(pins, "load", return_value={"virage": self.pin}), rules):
            patcher.start()
            self.addCleanup(patcher.stop)

    def cfg(self, fake=False, game=None):
        cfg = core_support.fake_config(self.work, fake=fake)
        cfg["hook_pack_dir"] = self.pack
        cfg["game_exe"] = self.game if game is None and not fake else game or ""
        return cfg

    def download(self, url, dest_dir, **options):
        target = os.path.join(dest_dir, "release.zip")
        shutil.copyfile(self.zip, target)
        return {"path": target, "sha256": options.get("expected_sha256"), "bytes": os.path.getsize(target)}

    def install(self):
        self.assertTrue(virage.install(self.cfg(), download=self.download)["verified"])

    def refused(self, cfg=None, run_dir=None):
        """stage raises a ProviderError (exactly that class: runone maps errors by their class) whose words end
        with what did not happen; returns the words before that."""
        with self.assertRaises(providers.ProviderError) as caught:
            providers.stage("virage", cfg or self.cfg(), self.host, run_dir or self.run_dir, "none")
        self.assertIs(type(caught.exception), providers.ProviderError)
        words = str(caught.exception)
        self.assertTrue(words.endswith(NOT_STARTED), words)
        self.assertNotIn("\n", words)
        self.assertNotIn("Traceback", words)
        self.assertNotIn("Error:", words)
        return words[:-len(NOT_STARTED)]

    def untouched(self):
        """Nothing was put into the run folder or beside the program."""
        self.assertEqual(listing(self.run_dir), [])
        self.assertEqual(listing(self.host["host_dir"]), ["alder.exe"])

    def test_a_real_run_gets_a_verified_copy_the_proxy_and_seven_variables(self):
        self.install()
        cfg = self.cfg()
        with mock.patch.object(virage, "stage", wraps=virage.stage) as copy:
            staged = providers.stage("virage", cfg, self.host, self.run_dir, "none")
        # The copy is made and checked by virage.stage, once, for this run folder.
        copy.assert_called_once_with(cfg, self.run_dir)
        self.assertEqual(staged, {
            "env": {"RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": self.staged, "RBENCH_HOOK_ENTRY": "-",
                    "RBENCH_PROXY_LOG": os.path.join(self.run_dir, "proxy.log"), "VIRAGE_FLIGHT": "1",
                    "BENCHMARK_BOOT_FALLBACK": "1", "BENCHMARK_GAME_EXE": self.game},
            "hook_log": os.path.join(self.run_dir, "proxy.log")})
        self.assertEqual(sorted(staged["env"]), sorted(SEVEN))
        self.assertEqual(providers.staged_files("virage", self.host, self.run_dir),
                         {"hook": self.staged, "plugin": None})
        # No key file: its variable alone would switch the proxy's virtual controller on. No input script, and
        # nothing the harness must never set.
        self.assertNotIn("RBENCH_KEYS_FILE", staged["env"])
        for name in staged["env"]:
            self.assertNotIn(name, runners.FORBIDDEN_VARIABLES)
            self.assertFalse(name.endswith(runners.FORBIDDEN_RUNNER_SUFFIXES), name)
            self.assertIsInstance(staged["env"][name], str)
        with open(self.staged, "rb") as handle:
            self.assertEqual(handle.read(), FLIGHT_DLL)
        self.assertEqual(hosts.sha256_file(self.staged), self.pin["files"]["tools/virage.dll"]["sha256"])
        # The run folder holds the copy and nothing else of a provider: no hook folder, no key file.
        self.assertEqual(listing(self.run_dir), ["virage", "virage/virage.dll"])
        # Beside the program lies rbench's proxy and nothing else: no record that marks the folder as staged.
        folder = self.host["host_dir"]
        self.assertEqual(listing(folder), ["alder.exe", providers.PROXY_NAME])
        self.assertEqual(hosts.sha256_file(os.path.join(folder, providers.PROXY_NAME)), hosts.sha256_file(self.proxy))
        self.assertFalse(os.path.exists(os.path.join(folder, providers.STAGED_RECORD)))
        # The kept files are as they were.
        self.assertTrue(virage.status(cfg)["verified"])

    def test_unstage_undoes_nothing_and_the_clean_up_leaves_the_shared_host_alone(self):
        self.install()
        cfg = self.cfg()
        providers.stage("virage", cfg, self.host, self.run_dir, "none")
        before = listing(self.host["host_dir"]), listing(self.run_dir)
        providers.unstage("virage", cfg, self.host, self.run_dir)
        providers.unstage("virage", cfg, self.host, self.run_dir)       # twice is harmless
        self.assertEqual((listing(self.host["host_dir"]), listing(self.run_dir)), before)
        # The emergency clean-up takes VISE's files out of every host that has a staging record. This one has
        # none, so the proxy that provider shvi flies with stays.
        self.assertEqual(providers.unstage_leftovers(cfg), [])
        self.assertEqual((listing(self.host["host_dir"]), listing(self.run_dir)), before)
        self.assertTrue(os.path.isfile(os.path.join(self.host["host_dir"], providers.PROXY_NAME)))
        self.assertTrue(os.path.isfile(self.staged))                   # the copy stays with the run

    def test_the_host_is_shared_with_provider_shvi_without_harm(self):
        self.install()
        make_hook_pack(self.pack)
        cfg = self.cfg()
        proxy = os.path.join(self.host["host_dir"], providers.PROXY_NAME)
        # A proxy of an older rbench in the host is replaced by this build's.
        write(proxy, b"MZ proxy of an older rbench")
        providers.stage("virage", cfg, self.host, self.run_dir, "none")
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(self.proxy))
        # A flight from the save on the same host afterwards gets what it gets today, and no start-call switch.
        second = os.path.join(self.work, "runs", "r2")
        os.makedirs(second)
        staged = providers.stage("shvi", cfg, self.host, second, "keys")
        self.assertEqual(staged["env"], {
            "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": os.path.join(second, "shvi", "shvi_core.dll"),
            "RBENCH_PROXY_LOG": os.path.join(second, "proxy.log"),
            "RBENCH_KEYS_FILE": os.path.join(second, "keys.txt")})
        self.assertEqual(listing(self.host["host_dir"]), ["alder.exe", providers.PROXY_NAME])
        self.assertEqual(hosts.sha256_file(proxy), hosts.sha256_file(self.proxy))
        # And a new-game flight after that one finds the proxy in place and copies nothing.
        third = os.path.join(self.work, "runs", "r3")
        os.makedirs(third)
        with mock.patch.object(providers.shutil, "copy2", side_effect=AssertionError("the proxy was copied again")):
            providers.stage("virage", cfg, self.host, third, "none")
        self.assertEqual(listing(self.host["host_dir"]), ["alder.exe", providers.PROXY_NAME])

    def test_a_flight_file_that_was_never_downloaded_is_said_in_one_plain_sentence(self):
        cfg = self.cfg()
        self.assertEqual(providers.FLIGHT_FILE_MISSING, MISSING)
        self.assertEqual(providers.flight_file_preflight(cfg), {"problems": [MISSING], "ok": ""})
        self.assertEqual(self.refused(cfg), MISSING)
        self.untouched()
        self.assertFalse(os.path.exists(os.path.join(self.work, "vendor")), "asking makes no vendor folder")

    def test_a_flight_file_that_is_gone_or_changed_is_said_with_what_to_do(self):
        self.install()
        cfg = self.cfg()
        flight = os.path.join(self.kept, "tools", "virage.dll")
        with open(flight, "r+b") as handle:
            handle.write(b"X")
        for step in ("changed", "gone"):
            with self.subTest(step=step):
                found = providers.flight_file_preflight(cfg)
                self.assertEqual((len(found["problems"]), found["ok"]), (1, ""))
                words = found["problems"][0]
                for piece in ("VIrage's flight file is gone or was changed", "Download it again",
                              "run: rbench-cli virage install", "leave --provider out to fly from the benchmark save",
                              "tools/virage.dll"):
                    self.assertIn(piece, words)
                # What to do is said once, at the end, with the command.
                self.assertEqual(words.count("ownload it again"), 1, words)
                self.assertTrue(words.endswith(") Download it again (run: rbench-cli virage install), or leave "
                                               "--provider out to fly from the benchmark save."), words)
                self.assertNotIn("\n", words)
                self.assertEqual(self.refused(cfg), words)
                self.untouched()
            if step == "changed":
                os.remove(flight)
        # Another kept file changed (a licence text): the run is refused all the same, and the file is named.
        self.install()
        with open(os.path.join(self.kept, "licenses", "VIrage.txt"), "ab") as handle:
            handle.write(b"changed")
        words = self.refused(cfg)
        self.assertIn("licenses/VIrage.txt", words)
        self.assertIn("run: rbench-cli virage install", words)
        self.untouched()
        # A new download repairs it.
        self.install()
        self.assertEqual(providers.flight_file_preflight(cfg), {
            "problems": [], "ok": "VIrage's flight file %s is verified: %s" % (
                FLIGHT_VERSION, os.path.join(self.kept, "tools", "virage.dll"))})

    def test_a_build_without_a_pin_says_that_no_download_helps(self):
        self.install()
        with mock.patch.object(pins, "load", return_value={}):
            found = providers.flight_file_preflight(self.cfg())
            words = self.refused()
        self.assertEqual(found, {"problems": [words], "ok": ""})
        self.assertEqual(words, "This rbench cannot fly without a save: this build of rbench names no VIrage "
                                "release. To fly from the benchmark save, leave --provider out.")
        self.untouched()

    def test_a_pinned_version_without_start_up_texts_is_refused(self):
        # Such a flight could only be watched blind: rbench would not know what the file says while it starts.
        self.install()
        cfg = self.cfg()
        with mock.patch.dict(virage.START_RULES, clear=True):
            self.assertIsNone(virage.start_rules(FLIGHT_VERSION))
            found = providers.flight_file_preflight(cfg)
            words = self.refused(cfg)
        self.assertEqual(found, {"problems": [words], "ok": ""})
        self.assertEqual(words, "This rbench does not know what VIrage's flight file %s says while it starts, so "
                                "it cannot watch such a flight. Update rbench, or leave --provider out to fly "
                                "from the benchmark save." % FLIGHT_VERSION)
        self.untouched()
        self.assertTrue(virage.status(cfg)["verified"])                # the kept file itself is fine
        providers.stage("virage", cfg, self.host, self.run_dir, "none")    # with the texts it is staged

    def test_a_missing_proxy_build_is_said_before_anything_is_copied(self):
        self.install()
        os.remove(self.proxy)
        words = self.refused()
        self.assertEqual(words, "rbench's controller proxy is missing: %s. Install rbench again (from a source "
                                "checkout, run: bench.py setup)." % self.proxy)
        self.untouched()

    def test_a_game_file_that_is_not_there_is_said_before_anything_is_copied(self):
        # The flight file reads the game's program from the path it is given and gives up without a word.
        self.install()
        gone = os.path.join(self.work, "game", "moved.exe")
        self.assertEqual(self.refused(self.cfg(game=gone)),
                         "The game file is missing: %s. Pick it again in rbench's Setup." % gone)
        cfg = self.cfg()
        cfg["game_exe"] = ""
        self.assertEqual(self.refused(cfg), "No game file is chosen. Pick it in rbench's Setup.")
        self.untouched()

    def test_every_failure_of_the_copy_is_a_plain_provider_error(self):
        self.install()
        cfg = self.cfg()
        # One VIrage folder per run: a second staging into the same run folder is refused.
        providers.stage("virage", cfg, self.host, self.run_dir, "none")
        self.assertEqual(self.refused(cfg), "The run already has a VIrage folder: %s."
                         % os.path.join(self.run_dir, "virage"))
        self.assertTrue(os.path.isfile(self.staged))
        # Whatever virage.stage refuses reaches the caller as words, never as another class of error.
        for said, wanted in (("the run's copy of VIrage's flight file is not the pinned file: something changed it "
                              "while it was copied (D:\\data\\runs\\r9\\virage\\virage.dll)",
                              "The run's copy of VIrage's flight file is not the pinned file: something changed it "
                              "while it was copied (D:\\data\\runs\\r9\\virage\\virage.dll)"),
                             ("VIrage's flight file could not be copied into the run folder: constructed failure",
                              "VIrage's flight file could not be copied into the run folder: constructed failure."),
                             ("VIrage's flight file is not downloaded yet. Download it first.",
                              "VIrage's flight file is not downloaded yet. Download it first.")):
            run_dir = os.path.join(self.work, "runs", "r%d" % (len(os.listdir(os.path.join(self.work, "runs"))) + 1))
            os.makedirs(run_dir)
            with mock.patch.object(virage, "stage", side_effect=virage.VirageError(said)):
                self.assertEqual(self.refused(cfg, run_dir), wanted)
            self.assertEqual(listing(run_dir), [])
        # A copy that really differs: virage.stage takes its folder away again, and the words say what happened.
        run_dir = os.path.join(self.work, "runs", "spoiled")
        os.makedirs(run_dir)

        def spoiled(source, target):
            with open(target, "wb") as handle:
                handle.write(b"MZ not the pinned file")

        with mock.patch.object(virage.shutil, "copyfile", spoiled):
            words = self.refused(cfg, run_dir)
        self.assertIn("is not the pinned file", words)
        self.assertEqual(listing(run_dir), [])
        # A proxy that cannot be put beside the program (the folder is gone, or a running program holds the file).
        run_dir = os.path.join(self.work, "runs", "locked")
        os.makedirs(run_dir)
        with mock.patch.object(providers, "_copy_if_different", side_effect=PermissionError(13, "Permission denied")):
            words = self.refused(cfg, run_dir)
        self.assertEqual(words, "rbench's controller proxy could not be put beside the runner's program in %s: "
                                "Permission denied." % self.host["host_dir"])

    def test_practice_mode_verifies_and_copies_nothing(self):
        # No release is pinned, nothing is downloaded, no proxy is built: practice mode needs none of it.
        os.remove(self.proxy)
        never = AssertionError("practice mode looked at the flight file")
        with mock.patch.object(pins, "load", return_value={}), \
                mock.patch.object(virage, "stage", side_effect=never), \
                mock.patch.object(virage, "status", side_effect=never), \
                mock.patch.object(virage, "flight_file", side_effect=never), \
                mock.patch.object(virage, "pin", side_effect=never), \
                mock.patch.object(providers.shutil, "copy2", side_effect=never), \
                mock.patch.object(providers.shutil, "copyfile", side_effect=never):
            cfg = self.cfg(fake=True)
            self.assertEqual(providers.flight_file_preflight(cfg),
                             {"problems": [], "ok": "VIrage's flight file is not needed with \"fake\": true"})
            staged = providers.stage("virage", cfg, self.host, self.run_dir, "none")
            named = providers.stage("virage", self.cfg(fake=True, game=self.game), self.host,
                                    os.path.join(self.work, "runs", "r2"), "none")
        from rbench import firstrun
        self.assertEqual(staged, {
            "env": {"RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": self.staged, "RBENCH_HOOK_ENTRY": "-",
                    "RBENCH_PROXY_LOG": os.path.join(self.run_dir, "proxy.log"), "VIRAGE_FLIGHT": "1",
                    "BENCHMARK_BOOT_FALLBACK": "1", "BENCHMARK_GAME_EXE": firstrun.GAME_EXE_NAME},
            "hook_log": os.path.join(self.run_dir, "proxy.log")})
        self.assertEqual(sorted(staged["env"]), sorted(SEVEN))
        self.assertEqual(named["env"]["BENCHMARK_GAME_EXE"], self.game)
        self.assertEqual(sorted(named["env"]), sorted(SEVEN))
        # The folder is made, empty; the host is as it was; nothing was downloaded or kept.
        self.assertEqual(listing(self.run_dir), ["virage"])
        self.assertEqual(listing(self.host["host_dir"]), ["alder.exe"])
        self.assertFalse(os.path.exists(os.path.join(self.work, "vendor")))
        # One VIrage folder per run, in practice mode too.
        self.assertEqual(self.refused(self.cfg(fake=True)), "The run already has a VIrage folder: %s."
                         % os.path.join(self.run_dir, "virage"))
        providers.unstage("virage", self.cfg(fake=True), self.host, self.run_dir)
        self.assertEqual(listing(self.run_dir), ["virage"])


if __name__ == "__main__":
    unittest.main()
