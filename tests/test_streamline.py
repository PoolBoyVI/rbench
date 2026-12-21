# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The Streamline choice of a job: the runner's own switch, what a run records of it, and what it is ranked with."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import unittest

import core_support
from rbench import jobs, presets, report, streamline


class Switch(unittest.TestCase):
    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.exe = os.path.join(self.work, "x.exe")

    def program(self, data):
        with open(self.exe, "wb") as handle:
            handle.write(data)

    def test_only_the_runners_own_switch_is_set(self):
        self.program(b"..LARP_STREAMLINE_LAZY..")
        self.assertEqual(streamline.always_variables(self.exe, "LARP"), {"LARP_STREAMLINE_LAZY": "0"})
        self.assertEqual(streamline.always_variables(self.exe, "BIRCH"), {})
        self.assertEqual(streamline.always_variables(os.path.join(self.work, "none.exe"), "LARP"), {})
        self.assertEqual(streamline.always_variables(None, "LARP"), {})

    def test_a_replaced_program_is_read_again(self):
        self.program(b"nothing here")
        self.assertEqual(streamline.always_variables(self.exe, "LARP"), {})
        self.program(b"now it has LARP_STREAMLINE_LAZY")
        self.assertEqual(streamline.always_variables(self.exe, "LARP"), {"LARP_STREAMLINE_LAZY": "0"})


class Conditions(unittest.TestCase):
    ASKED = {"streamline": {"asked": "always", "variables": {"LARP_STREAMLINE_LAZY": "0"}}}

    def test_the_switch_rbench_set_is_no_finding(self):
        preset = presets.load_preset("a")
        env = dict(presets.runner_env(preset, "alder", "LARP"), LARP_STREAMLINE_LAZY="0")
        self.assertTrue(presets.environment_findings(preset, "alder", env, "LARP"))
        self.assertEqual(presets.environment_findings(preset, "alder", env, "LARP",
                                                      streamline.variables_of_run(self.ASKED)), [])

    def test_such_runs_rank_only_with_their_like(self):
        record = {"preset": {"name": "a", "content_sha256": presets.load_preset("a")["content_sha256"]}}
        plain = report.comparability_key(record, {})
        asked = report.comparability_key(dict(record, **self.ASKED), {})
        # A runner without the switch in the same job was asked the same.
        other = report.comparability_key(dict(record, streamline={"asked": "always", "variables": {}}), {})
        self.assertIn("preset", report._blocking_differences(plain, asked))
        self.assertEqual(asked["preset"], other["preset"])


class Request(unittest.TestCase):
    def test_the_choice_travels_only_when_made(self):
        work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, work)
        cfg = core_support.fake_config(work)
        self.assertNotIn("streamline", jobs.normalize(cfg, {"runs": ["alder"]}))
        self.assertNotIn("streamline", jobs.normalize(cfg, {"runs": ["alder"], "streamline": "runner"}))
        self.assertEqual(jobs.normalize(cfg, {"runs": ["alder"], "streamline": "always"})["streamline"], "always")
        with self.assertRaises(jobs.UsageError):
            jobs.normalize(cfg, {"runs": ["alder"], "streamline": "off"})


if __name__ == "__main__":
    unittest.main()
