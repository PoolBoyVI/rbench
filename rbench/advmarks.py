# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The marks on a chart's time axis of the Advanced tab, from every source (the route's own events, the game's log,
rbench's log, the screenshots), and the series of the lower charts (the game's reports, the memory readings).

This file is the marks' place, with its final names, and an answer that holds no mark: the marks are not built yet
(STUB below says so). Standard library only.
"""
import os

# The marks are not built: marks() knows no source and gives no mark. The package that builds them takes this
# line out.
STUB = True

MAX_MARKS = 400                 # marks of one answer at most; left_out says how many more there were
ABOUT_FROM_S = 0.05             # a mark whose place is known less well than this is drawn as "about here"
JOIN_S = 7.5                    # reports of the game that follow each other this closely are one stretch
KEPT_RUNS = 4                   # runs whose files, once read, are kept in memory


def marks(run_dir, run, frames, scope, from_s=None, to_s=None, jobs_dir=None, may_read=True):
    """The marks and the lower charts' series of a scope of one run (rbench-advanced-marks-1). frames: the run's
    advcache.Frames; may_read: whether a large log of the game may be read now."""
    return {"schema": "rbench-advanced-marks-1", "run": os.path.basename(os.path.normpath(run_dir)),
            "scope": "pass", "origin": "pass_start", "from_s": 0.0, "to_s": 0.0, "left_out": 0, "marks": [],
            "sources": {"route": {"known": False, "text": ""}, "game": {"known": False, "text": ""},
                        "rbench": {"known": False, "text": ""}},
            "series": {"game": {"known": False, "text": ""},
                       "memory": {"known": False, "peaks": None, "text": "This run has no memory figures."}}}


def clock_changes(run, pass_number, planned_s, speed):
    """Where the route changes the game's clock inside a pass."""
    return []


def forget():
    """Drop what was kept of the runs read last (tests)."""
