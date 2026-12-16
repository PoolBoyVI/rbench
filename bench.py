# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench's command line in a source checkout. Start it as:  python -I bench.py <command> ...
(the installed app has rbench-cli.exe for the same commands).

With -I Python does not put the script's folder on sys.path, so it is added
here before the package is imported.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rbench.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
