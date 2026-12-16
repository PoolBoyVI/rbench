# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import shutil
import tempfile
import unittest
from unittest import mock

from rbench import fileio, runone


class Replace(unittest.TestCase):
    """run.json, results.json and checks.json are written to a temporary file and moved into place. On Windows the
    move fails for a moment while another process has the target open (a second console's bench.py list, a virus
    scanner): a live run failed for that once (test_supervise, PermissionError on run.json)."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="rbench-fileio-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_a_target_held_open_for_a_moment_is_waited_for(self):
        real = os.replace
        busy = {"left": 3}

        def flaky(source, target):
            if busy["left"]:
                busy["left"] -= 1
                raise PermissionError(5, "Access is denied")
            return real(source, target)

        with mock.patch.object(fileio.os, "replace", flaky):
            runone.write_run(self.folder, {"status": "running"})
        self.assertEqual(runone.read_run(self.folder), {"status": "running"})
        self.assertEqual(busy["left"], 0)

    def test_a_target_that_stays_busy_raises_after_the_limit(self):
        path = os.path.join(self.folder, "x.json")
        with open(path + ".tmp", "w", encoding="utf-8") as handle:
            handle.write("{}")
        with mock.patch.object(fileio.os, "replace", side_effect=PermissionError(5, "Access is denied")):
            with self.assertRaises(PermissionError):
                fileio.replace(path + ".tmp", path, limit_s=0.2)


if __name__ == "__main__":
    unittest.main()
