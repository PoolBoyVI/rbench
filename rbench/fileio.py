# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Writing a file in one step on Windows."""
import os
import time

BUSY_RETRY_S = 3.0


def replace(temporary, path, limit_s=BUSY_RETRY_S):
    """os.replace(temporary, path), retried for a moment on PermissionError.

    On Windows a file that another process has open without delete sharing (a second console's
    `bench.py list` reading run.json, a virus scanner, the search indexer) cannot be replaced for that
    moment. A run must not fail for it.
    """
    end = time.monotonic() + limit_s
    while True:
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.05)


def log_path(folder, name):
    """Where a log file can really be written: (path, problem). The folder's own file when it can be opened for
    appending; else a file of this process beside it ("<name>.<process id>.log"), with the reason in problem; else
    (None, problem). A log that cannot be opened must not stay silent: an app whose logs stopped is blind exactly
    when something went wrong."""
    wanted = os.path.join(folder, name)
    problem = None
    for path in (wanted, os.path.join(folder, "%s.%d.log" % (os.path.splitext(name)[0], os.getpid()))):
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "a", encoding="utf-8"):
                pass
            return path, problem
        except OSError as error:
            problem = problem or "%s cannot be written (%s: %s)" % (wanted, type(error).__name__, error)
    return None, problem
