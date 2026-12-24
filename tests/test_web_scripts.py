# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The page's own scripts, run: tests/web/*.test.js with Node's built-in test runner (node --test).

The page (rbench/web) has no build step and no library, and neither have its tests: each .test.js loads the page's
scripts as they are (tests/web/load.js) and checks their pure functions. Node is not part of rbench and is never
needed to run it. Where it is not installed these tests are skipped and say so; Windows CI has it and runs them.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import re
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_TESTS = os.path.join(HERE, "web")
NODE = shutil.which("node")
OLDEST = 18                             # node --test and node:test came with Node 18
TIMEOUT_S = 120


def node_version():
    """The major version of the installed Node, or None."""
    if not NODE:
        return None
    try:
        done = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.match(r"v(\d+)\.", done.stdout.strip())
    return int(found.group(1)) if found else None


VERSION = node_version()
NOT_RUN = "the page's own script tests were not run"
WHY_NOT = ("Node.js is not installed: " + NOT_RUN if VERSION is None else
           "Node.js %d is too old (%d or newer is needed): %s" % (VERSION, OLDEST, NOT_RUN))


def test_files():
    return sorted(name for name in os.listdir(WEB_TESTS) if name.endswith(".test.js"))


class PageScripts(unittest.TestCase):
    def test_there_are_script_tests(self):
        names = test_files()
        self.assertIn("page.test.js", names)
        for name in names + ["load.js"]:
            with open(os.path.join(WEB_TESTS, name), encoding="utf-8") as handle:
                self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", handle.read(400), name)

    @unittest.skipUnless(VERSION is not None and VERSION >= OLDEST, WHY_NOT)
    def test_the_page_scripts(self):
        for name in test_files():
            with self.subTest(file=name):
                done = subprocess.run([NODE, "--test", os.path.join(WEB_TESTS, name)], capture_output=True, text=True,
                                      timeout=TIMEOUT_S, cwd=os.path.dirname(HERE), encoding="utf-8", errors="replace")
                self.assertEqual(done.returncode, 0, "\n" + (done.stdout + done.stderr)[-4000:])
                # Node's summary line: "# tests 9" (TAP, when its output is not a console) or with its info sign.
                ran = re.search(r"^(?:#|\u2139) tests (\d+)$", done.stdout, re.M)
                self.assertTrue(ran and int(ran.group(1)) > 0, "%s ran no test:\n%s" % (name, done.stdout[-2000:]))


if __name__ == "__main__":
    unittest.main()
