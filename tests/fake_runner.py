# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The fake runner moved into the package (rbench/fake_runner.py), so that fake mode also works from an installed
app, which has no tests folder. This file stays so that tests importing `fake_runner` (test_inputs) and anyone who
starts `python -I tests/fake_runner.py run ...` keep working: it re-exports the package module and runs its main."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import fake_runner as _module  # noqa: E402
from rbench.fake_runner import *  # noqa: E402,F401,F403

key_line_ok = _module.key_line_ok
parse_pad_script = _module.parse_pad_script
main = _module.main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
