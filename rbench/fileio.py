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
