# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import math
import re
import types
import unittest
from unittest import mock

import checks_support as cs
import core_support
import fake_runner
# The practice runner's own module: tests/fake_runner.py holds copies of its names, and a copy cannot be patched.
import rbench.fake_runner as stand_in
from rbench import camcheck, checks_api, inputs, providers, route, runners, supervise, virage


class KeysInputTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.run_dir)

    def read(self):
        with open(os.path.join(self.run_dir, "keys.txt"), "rb") as handle:
            return handle.read()

    def test_prepare_names_an_empty_key_file(self):
        device = inputs.KeysInput(self.run_dir)
        env = {}
        device.prepare(env)
        self.assertEqual(env, {"RBENCH_KEYS_FILE": os.path.join(self.run_dir, "keys.txt")})
        self.assertEqual(self.read(), b"")

    def test_exact_lines_in_the_key_line_format(self):
        device = inputs.KeysInput(self.run_dir)
        device.prepare({})
        device.accept()
        device.nudge()
        device.accept()
        self.assertEqual(self.read(), b"Enter 0.200 0.000\nJ 0.150 0.000\nL 0.150 0.150\nEnter 0.200 0.000\n")
        self.assertEqual((device.accepts, device.nudges), (2, 1))
        for line in self.read().decode("ascii").splitlines():
            self.assertTrue(fake_runner.key_line_ok(line), line)


class ScriptInputTest(unittest.TestCase):
    def setUp(self):
        self.run_dir = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.run_dir)

    def test_script_text(self):
        text = inputs.pad_script(30, 60)
        self.assertEqual(text.splitlines()[2:], [
            "15s press A 200",
            "20s press A 200",
            "25s press A 200",
            "27.5s stick r -1 0",
            "27.65s stick r 1 0",
            "27.8s stick r 0 0",
            "30s press A 200",
            "52.5s stick r -1 0",
            "52.65s stick r 1 0",
            "52.8s stick r 0 0",
        ])
        self.assertTrue(all(line.startswith("#") for line in text.splitlines()[:2]))
        self.assertTrue(text.endswith("\n"))

    def test_each_runner_gets_accepts_to_its_own_limit(self):
        for name, definition in runners.SOURCE_RUNNERS.items():
            device = inputs.ScriptInput(self.run_dir, definition, 2000)
            env = {}
            device.prepare(env)
            path = os.path.join(self.run_dir, "input-script.txt")
            self.assertEqual(env, {definition.prefix + "_INPUT_SCRIPT": path})
            with open(path, "r", encoding="ascii") as handle:
                text = handle.read()
            # The runners' own grammar accepts it (a bad line refuses the whole script).
            accepts = fake_runner.parse_pad_script(text)
            self.assertEqual(accepts, [float(t) for t in range(15, definition.accept_until_s + 1, 5)], name)
            nudges = [line for line in text.splitlines() if line.endswith("stick r -1 0")]
            self.assertEqual(len(nudges), len(range(25, 2000 - 2, 25)), name)

    def test_accept_and_nudge_do_nothing_after_the_start(self):
        device = inputs.ScriptInput(self.run_dir, runners.get("alder"), 100)
        device.prepare({})
        before = os.path.getmtime(os.path.join(self.run_dir, "input-script.txt"))
        device.accept()
        device.nudge()
        self.assertEqual(os.path.getmtime(os.path.join(self.run_dir, "input-script.txt")), before)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "keys.txt")))

    def test_make_input(self):
        definition = runners.get("birch")
        self.assertIsInstance(inputs.make_input("keys", self.run_dir, definition, 100), inputs.KeysInput)
        self.assertIsInstance(inputs.make_input("script", self.run_dir, definition, 100), inputs.ScriptInput)
        self.assertIsInstance(inputs.make_input("none", self.run_dir, definition, 100), inputs.NoInput)
        self.assertEqual([inputs.make_input(method, self.run_dir, definition, 100).name
                          for method in ("keys", "script", "none")], ["keys", "script", "none"])
        for unknown in ("mouse", "", None, "None", "NONE"):
            with self.assertRaises(ValueError):
                inputs.make_input(unknown, self.run_dir, definition, 100)


class NoInputTest(unittest.TestCase):
    """The input of a flight that starts a new game by itself: nothing is pressed, written or counted."""

    PASSES = [{"pass": 1, "zone": 4, "name": "constructed zone", "seconds": 60, "measured": True}]

    def setUp(self):
        self.run_dir = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.run_dir)

    def test_it_sets_nothing_writes_nothing_and_presses_nothing(self):
        device = inputs.make_input("none", self.run_dir, runners.get("alder"), 100)
        env = {"KEPT": "as it was"}
        self.assertIsNone(device.prepare(env))
        for _ in range(3):
            self.assertIsNone(device.accept())
            self.assertIsNone(device.nudge())
        # No variable: RBENCH_KEYS_FILE alone would switch the proxy's virtual controller on.
        self.assertEqual(env, {"KEPT": "as it was"})
        self.assertEqual(os.listdir(self.run_dir), [])

    def test_it_has_no_counters(self):
        # run.json input_presses and the events world_reached and loading read getattr(device, "accepts", None).
        # None there says that nothing was to be pressed. A 0 would be shown as a count ("0 accepts sent").
        device = inputs.NoInput()
        device.accept()
        device.nudge()
        for name in ("accepts", "nudges"):
            self.assertFalse(hasattr(device, name), name)
            self.assertIsNone(getattr(device, name, None))
        # The two other devices are as they were: one counts, one does not.
        keys = inputs.KeysInput(self.run_dir)
        self.assertEqual((keys.accepts, keys.nudges), (0, 0))
        script = inputs.ScriptInput(self.run_dir, runners.get("alder"), 100)
        self.assertFalse(hasattr(script, "accepts") or hasattr(script, "nudges"))

    def test_the_supervisor_can_use_it(self):
        # The supervisor writes the accept count as a number when the game reaches the world. A counter that is
        # there but None would end the run with a harness error at that line; a device without one does not.
        events, lines = [], []
        supervisor = supervise.Supervisor(
            types.SimpleNamespace(pid=1, poll=lambda: None), self.run_dir, self.PASSES, "shvi", "", inputs.NoInput(),
            supervise.Timing(), lines.append, bring_to_front=False,
            emit=lambda kind, **data: events.append((kind, data)))
        supervisor.phase = "world"
        now = supervisor.started + supervisor.timing.wait_note_s + 1    # past the first accept and the first note
        self.assertIsNone(supervisor._step_phase(now))
        self.assertIsNone(supervisor._on_event("anchor", "player", 1, now))
        self.assertEqual(supervisor.phase, "passes")
        self.assertEqual([(kind, data["accepts"]) for kind, data in events],
                         [("loading", None), ("world_reached", None)])
        self.assertTrue(any("anchored" in line for line in lines), lines)
        self.assertEqual(os.listdir(self.run_dir), [])

    def test_the_supervisor_of_a_new_game_never_asks_it_and_tells_no_count(self):
        # The pair a run really has: the provider that starts a new game, and this device. The provider's traits
        # say that nothing is pressed, so the notes carry no word about accepts and the events no count.
        events, lines = [], []
        device = inputs.NoInput()
        supervisor = supervise.Supervisor(
            types.SimpleNamespace(pid=1, poll=lambda: None), self.run_dir, self.PASSES, "virage",
            os.path.join(self.run_dir, "proxy.log"), device, supervise.Timing(), lines.append, bring_to_front=False,
            emit=lambda kind, **data: events.append((kind, data)))
        supervisor.phase = "world"
        now = supervisor.started + supervisor.timing.wait_note_s + 1
        with mock.patch.object(device, "accept", side_effect=AssertionError("an accept was asked for")), \
                mock.patch.object(device, "nudge", side_effect=AssertionError("a nudge was asked for")):
            self.assertIsNone(supervisor._step_phase(now))
            # The first event of a flight from a save starts the nudges. Here it starts none.
            with open(os.path.join(self.run_dir, "scenario.jsonl"), "wb") as handle:
                handle.write(b'{"event":"anchor","name":"player","qpc_ticks":1}\n')
            self.assertIsNone(supervisor._follow_events(now))
            self.assertIsNone(supervisor.next_nudge)
            self.assertIsNone(supervisor._step_phase(now + 3 * supervisor.timing.nudge_every_s))
        self.assertEqual(supervisor.phase, "passes")
        self.assertEqual([(kind, data["accepts"]) for kind, data in events],
                         [("loading", None), ("world_reached", None)])
        self.assertEqual(lines, ["waiting for the game to reach the world: 31 s since the start, deadline 300 s",
                                 "plugin anchored: the game is in the world"])
        # The device wrote nothing: the event file is the test's own.
        self.assertEqual(os.listdir(self.run_dir), ["scenario.jsonl"])


class NewGameStandInTest(unittest.TestCase):
    """The practice runner when VIrage's flight file is in it (VIRAGE_FLIGHT=1): what it flies, prints and writes
    in the file's and the proxy's place must be what the watch and the checks look for in a real run."""

    def setUp(self):
        self.version = providers.practice_start_version()
        self.rules = virage.start_rules(self.version)

    def test_the_two_start_heights_are_the_route_files(self):
        sources = route.load_route(runners.ROUTE_NAME)["sources"]
        self.assertEqual(stand_in.PLAYER_DZ, sources["start_readback_dz_m"]["value"])
        self.assertEqual(stand_in.PLAYER_DZ_NEW_GAME, sources["start_readback_dz_new_game_m"]["value"])
        self.assertEqual(stand_in.START_DZ, stand_in.PLAYER_DZ_NEW_GAME if stand_in.NEW_GAME else stand_in.PLAYER_DZ)
        self.assertLess(stand_in.PLAYER_DZ_NEW_GAME, stand_in.PLAYER_DZ)

    def test_a_straight_zone_is_flown_on_the_line_of_the_runs_start(self):
        flown = route.load_route(runners.ROUTE_NAME)
        limit = camcheck.tolerances_of(flown)["position_m"]
        straight = [zone for zone in flown["zones"] if zone["position"]["model"] == "linear"]
        self.assertEqual([zone["index"] for zone in straight], [1, 2, 3, 4])
        heights = {"save": stand_in.PLAYER_DZ, "new_game": stand_in.PLAYER_DZ_NEW_GAME}
        for zone in straight:
            seconds = zone["duration_s"]
            setting = {"seconds": seconds, "start": tuple(zone["start"]), "end": tuple(zone["end"]), "path": None}
            for start, height in heights.items():
                with self.subTest(zone=zone["index"], start=start), mock.patch.object(stand_in, "START_DZ", height):
                    track = camcheck.Track(zone, start)
                    for moment in (0.0, 1.0, seconds / 2.0, float(seconds)):
                        position, yaw = stand_in.Plugin.camera(setting, moment)
                        self.assertLess(math.dist(position, track.position(moment)), 0.002, moment)
                        self.assertLess(abs(math.remainder(yaw - track.yaw(moment), 360.0)), 0.1, moment)
                    # From the other start's height the first row would lie off this start's line.
                    other = [value for name, value in heights.items() if name != start][0]
                    with mock.patch.object(stand_in, "START_DZ", other):
                        position, _yaw = stand_in.Plugin.camera(setting, 1.0)
                    self.assertGreater(math.dist(position, track.position(1.0)), limit)

    def test_the_lines_it_prints_in_the_flight_files_place(self):
        rules = self.rules
        before, after = stand_in.flight_file_lines()
        found = virage.classify(before + after, self.version)
        self.assertEqual((found["state"], found["missing"], found["in_order"], found["refusal"], found["unwanted"]),
                         ("changed", [], True, None, []))
        self.assertIsNotNone(found["prologue"])
        # The game is changed before it has loaded; the flight's own line comes when it has.
        early = virage.classify(before, self.version)
        self.assertEqual((early["state"], early["missing"], len(after)), ("changed", ["flyover"], 1))
        # Each line: the file's marker, one piece of the table, and a rest made up by the stand-in.
        pieces = [piece for _name, piece in rules["steps"]] + [rules["prologue"]]
        self.assertEqual(len(before + after), len(pieces))
        for line in before + after:
            held = [piece for piece in pieces if piece in line]
            self.assertEqual(len(held), 1, line)
            self.assertTrue(line.startswith("%s %s" % (rules["marker"], held[0])), line)
            self.assertTrue(line.endswith(" (practice)") and len(line) > len(rules["marker"] + held[0]) + 10, line)
        # The failures that are the game's or the flight's own change nothing of the start.
        for fail in ("start_error", "scenario_error", "exit", "stall", "mismatch", "no_session"):
            self.assertEqual(stand_in.flight_file_lines(fail), (before, after), fail)
        self.assertEqual(stand_in.flight_file_lines("startup_timeout"), (before, []))
        for silent in ("not_changed", "hook_timeout", "hook_inert"):
            self.assertEqual(stand_in.flight_file_lines(silent), ([], []), silent)
        refused, nothing = stand_in.flight_file_lines("refused_game")
        self.assertEqual((refused[0], len(refused), nothing), (before[0], 2, []))
        found = virage.classify(refused, self.version)
        self.assertEqual((found["state"], found["refusal"]["piece"], found["refusal"]["index"]),
                         ("refused", rules["refusals"][0][0], 1))
        waiting = stand_in.waiting_line(4)
        found = virage.classify(before + after + [waiting], self.version)
        self.assertEqual((found["state"], found["waiting"], found["last_waiting"]), ("changed", 1, waiting))

    def test_it_plays_the_texts_of_the_version_the_harness_names(self):
        # The practice runner is a child without the launcher's variables, so in an installed rbench it cannot
        # look the pinned version up. The harness names the version its record names, which the watch reads too.
        other = dict(self.rules, marker="constructed:")
        with mock.patch.dict(virage.START_RULES, {"0.0.1-constructed": other}), mock.patch.dict(os.environ):
            os.environ["RBENCH_FAKE_FLIGHT_VERSION"] = "0.0.1-constructed"
            self.assertIs(stand_in.start_texts(), other)
            before, after = stand_in.flight_file_lines()
            for line in before + after + [stand_in.waiting_line(2)]:
                self.assertTrue(line.startswith("constructed: "), line)
            # No name, or one this rbench holds no texts for (a build that pins no release names "practice"):
            # the texts the watch turns to then.
            for named in (None, "", "practice", "0.0.0-nobody-knows"):
                os.environ.pop("RBENCH_FAKE_FLIGHT_VERSION", None)
                if named is not None:
                    os.environ["RBENCH_FAKE_FLIGHT_VERSION"] = named
                self.assertIs(stand_in.start_texts(), virage.start_rules(providers.practice_start_version()), named)

    def test_what_it_writes_in_the_proxys_place_is_read_as_the_proxys_word(self):
        folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, folder)
        before, after = stand_in.flight_file_lines()
        run = cs.make_new_game_run(folder, lines=before + after)
        staged = run["env"]["RBENCH_HOOK_DLL"]
        proxy_log = os.path.join(folder, "proxy.log")

        def proxy(*arguments):
            lines = stand_in.proxy_lines(*arguments)
            with open(proxy_log, "wb") as handle:
                for number, line in enumerate(lines):
                    handle.write(("%d %s\n" % (2000000040000 + number, line)).encode("utf-8"))
            return lines

        def watch():
            return providers.start_watch("virage", folder, proxy_log, run["hook_pack"]["flight_file"])

        lines = proxy(staged)
        # The path as it was given, and an address of the kind the runner's own "mapped at" line shows.
        self.assertEqual(lines[1:], [checks_api.PROXY_LOADING + staged,
                                     checks_api.PROXY_LOADED + stand_in.PROXY_BASE + ", no start call asked"])
        self.assertFalse([line for line in lines if re.search(r"\b0x18[0-9A-Fa-f]{7}\b", line)])
        started = watch()
        self.assertEqual(started.look(), ("loaded", None, ""))
        for line in before:
            started.line(line)
        self.assertEqual(started.look(), ("ready", None, ""))
        # The real checks pass a run folder that holds what the stand-in writes and prints.
        found = cs.by_id(checks_api.run_checks(folder)["checks"])
        self.assertEqual({name: found[name]["status"] for name in ("hook.boot", "hook.no_capture")},
                         {"hook.boot": "pass", "hook.no_capture": "pass"}, found["hook.boot"])
        # A start function asked for by mistake: the proxy finds none in this file and leaves it loaded.
        self.assertEqual(len(proxy(staged, "")), 4)
        self.assertEqual(watch().look(), ("loaded", None, ""))
        # Windows refuses the file, or no file is named: the watch ends the run with the proxy's own words.
        for arguments, said in (((staged, "-", "hook_inert"), "hook: not loaded, LoadLibraryExW error 126"),
                                (("",), "hook: RBENCH_HOOK_DLL is not set, no hook is started")):
            self.assertEqual(proxy(*arguments)[-1], said)
            state, code, detail = watch().look()
            self.assertEqual((state, code), ("failed", "flight_file_not_loaded"))
            self.assertIn("(its log says: %s)" % said, detail)


class RunnerDefinitionTest(unittest.TestCase):
    def test_deadlines_of_the_continuation(self):
        self.assertEqual({name: d.startup_timeout_s for name, d in runners.SOURCE_RUNNERS.items()},
                         {"alder": 1200, "birch": 1200, "spruce": 1200})
        self.assertEqual({name: d.accept_until_s for name, d in runners.SOURCE_RUNNERS.items()},
                         {"alder": 600, "birch": 600, "spruce": 600})
        self.assertEqual([d.prefix for d in runners.SOURCE_RUNNERS.values()], ["LARP", "BIRCH", "SPRUCE"])

    def test_progress_markers(self):
        self.assertEqual(runners.progress_marker("x title: suspending (window closed) routines=2")[1],
                         "runner is closing")
        self.assertIsNone(runners.progress_marker("nothing of interest"))
        self.assertEqual(runners.strip_ansi("\x1b[2mtime\x1b[0m \x1b[32m INFO\x1b[0m"), "time  INFO")


if __name__ == "__main__":
    unittest.main()
