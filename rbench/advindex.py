# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The table of all runs and zones of the Advanced tab: one entry per run with everything the table shows, kept in
<data root>\cache\advanced\index.jsonl, the table's query, and the change against a base.

This file is the index's place, with its final names, and an index that knows no run: the table is not built yet
(STUB below says so). What stands here for good: the groups of columns, the filter words of each column type, the
columns shown at first, the sentences for the state of a run's frames, and the query's limits. Standard library only.
"""
import os
import threading
import time

# The index is not built: it holds no run, the table is empty and there is no column. The package that builds it
# takes this line out.
STUB = True

INDEX_SCHEMA = "rbench-advanced-index-1"
INDEX_NAME = "index.jsonl"
ENTRY = 1                           # raised when an entry's content changes: an older file is made again
SOURCES = ("run.json", "results.json", "checks.json", "runner.log", "scenario.jsonl", "memory.jsonl",
           "presentmon-frames.csv")
CHECK_EVERY_S = 3.0                 # the runs folder is looked at this often at most, however many requests come
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
MAX_FILTERS = 30
MAX_SORT = 3

GROUPS = (("run", "The run"), ("speed", "Speed"), ("smoothness", "Smoothness"), ("memory", "Memory"),
          ("shaders", "Shaders"), ("health", "Run health"), ("settings", "Settings"))
# The filter words a column takes, by its type. A series cannot be filtered or sorted by.
OPS = {"number": ("gt", "ge", "lt", "le", "eq", "ne", "between", "known", "unknown"),
       "text": ("is", "is_not", "in", "contains", "known", "unknown"),
       "time": ("ge", "le", "between", "known", "unknown"),
       "list": ("has", "has_not", "known", "unknown"),
       "bool": ("is",),
       "series": ()}
_SHOWN_FIRST = ("created_utc", "runner", "build_label", "preset", "zones", "verdict", "fps", "change_fps_pct",
                "low_1pct_fps", "low_0_1pct_fps", "p50_ms", "worst_ms", "stutters", "stutter_lost_ms",
                "unevenness_pct", "vram_mb", "shader_reports", "never_shown_pct")
# The columns shown until the user chooses others: a zone row shows its zone where a run row lists its zones.
DEFAULT_COLUMNS = {"runs": list(_SHOWN_FIRST),
                   "zones": ["zone" if name == "zones" else name for name in _SHOWN_FIRST]}
FRAMES_STATES = {"ready": "", "not_read": "rbench has not read this run's frames yet.",
                 "none": "This run has no frame file.", "live": "This run is still being flown."}
COLUMNS = ()
EXPLAIN = {}

_lock = threading.Lock()
_indexes = {}


class UsageError(ValueError):
    """A table query that cannot be answered as it was asked (api.translate answers 400 by the class's name)."""


class NotFound(Exception):
    """The base of a query is not there (404 by the class's name)."""


def frames_state(entry):
    """"ready", "not_read", "none" (no frame file) or "live" for an entry."""
    return "none"


class Index:
    """The entries of one runs folder. entries: run id to entry; order: the ids, newest first; pending: the ids
    whose entry is still to be made."""

    def __init__(self, runs_dir, cache_dir, now=time.monotonic):
        self.runs_dir, self.cache_dir, self.now = runs_dir, cache_dir, now
        self.entries = {}
        self.order = []
        self.pending = []

    def refresh(self, force=False, budget_s=None, make=True, read_logs=True):
        """Look at the runs folder when a look is due and make the entries that are stale; the state."""
        return self.state()

    def note_frames(self, run_id, header):
        """A frame cache was made: take its figures into the run's entry."""

    def peek(self, run_id, run_dir, read_log=True):
        """The run's entry without waiting for the index: the stored one, else one made now and not stored."""
        return {}

    def state(self):
        return {"runs": 0, "read": 0, "building": False, "frames_read": 0, "frames_to_read": 0, "problem": None}

    def compact(self):
        """Write the file anew, one line per run."""


def of(runs_dir, cache_dir):
    """The Index of a pair of folders, one for as long as the app runs."""
    key = (os.path.normcase(os.path.abspath(runs_dir)), os.path.normcase(os.path.abspath(cache_dir)))
    with _lock:
        if key not in _indexes:
            _indexes[key] = Index(runs_dir, cache_dir)
        return _indexes[key]


def forget():
    """Drop the kept indexes (tests)."""
    with _lock:
        _indexes.clear()


def against_base(base_entry, entry, zone=None):
    """What must be said when a run is set against a base run: {"marked", "why": [sentences]}."""
    return {"marked": False, "why": []}


def query(index, request):
    """The rows of the table (rbench-advanced-table-1)."""
    return {"schema": "rbench-advanced-table-1", "rows": "runs", "total": 0, "matched": 0, "offset": 0,
            "limit": DEFAULT_LIMIT, "columns": [], "data": [], "base": None, "index": index.state(), "notes": []}


def run_view(index, run_id, run_dir, header, read_log=True):
    """One run for the chart (rbench-advanced-run-1): its passes, the steps of its start, the state of its frames.
    header: the head of the run's fresh frame cache, or None."""
    return {"schema": "rbench-advanced-run-1", "run": run_id, "status": None, "verdict": None, "runner": None,
            "runner_name": None, "build_label": None, "label": None, "created_utc": None, "frames_state": "none",
            "frames_problem": None, "practice_speed": None, "passes": [], "start": [],
            "memory": {"looks": 0, "peaks": None}}
