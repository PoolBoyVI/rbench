# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import types
import unittest

import core_support
import fake_runner
from rbench import inputs, runners, supervise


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
