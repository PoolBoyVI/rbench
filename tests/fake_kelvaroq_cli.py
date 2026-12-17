# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The stand-in for kelvaroq-cli moved into the package (rbench/fake_kelvaroq_cli.py), so that fake mode also works
from an installed app, which has no tests folder. This file stays so that tests and anyone who starts
`python -I tests/fake_kelvaroq_cli.py ...` keep working: it re-exports the package module and runs its main (the
stand-in starts its own launcher and engine copies from the package file)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rbench import fake_kelvaroq_cli as _module  # noqa: E402
from rbench.fake_kelvaroq_cli import *  # noqa: E402,F401,F403

main = _module.main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
