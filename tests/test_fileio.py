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


class LogPath(unittest.TestCase):
    """Live: the app's log files stopped being written after its first start, and nothing said so."""

    def setUp(self):
        import tempfile, shutil
        self.root = tempfile.mkdtemp(prefix="rbench-test-logpath-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_the_folders_own_file_when_it_can_be_written(self):
        from rbench import fileio
        folder = os.path.join(self.root, "logs")
        path, problem = fileio.log_path(folder, "app.log")
        self.assertEqual((path, problem), (os.path.join(folder, "app.log"), None))
        self.assertTrue(os.path.isfile(path))

    def test_a_file_of_this_process_when_it_cannot(self):
        from rbench import fileio
        folder = os.path.join(self.root, "logs")
        os.makedirs(os.path.join(folder, "app.log"))            # a folder in the file's place: it cannot be opened
        path, problem = fileio.log_path(folder, "app.log")
        self.assertEqual(path, os.path.join(folder, "app.%d.log" % os.getpid()))
        self.assertIn("cannot be written", problem)

    def test_nothing_when_the_folder_cannot_be_made(self):
        from rbench import fileio
        blocker = os.path.join(self.root, "blocker")
        open(blocker, "w").close()
        path, problem = fileio.log_path(os.path.join(blocker, "logs"), "app.log")
        self.assertIsNone(path)
        self.assertIn("cannot be written", problem)


if __name__ == "__main__":
    unittest.main()
