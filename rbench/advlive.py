# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What is known while a run flies: the feed of the Advanced tab's live view (GET /api/advanced/live).

This file is the feed's place, with its final names, and a feed that does nothing: the live view is not built yet
(STUB below says so). A run already opens its feed and hands it what its own threads have in hand:

    line(text)            every line of the runner's log as the supervisor reads it (supervise.Supervisor on_line)
    event(type, data)     the run's typed events
    flight(entry, ticks)  a flight's own start mark (the supervisor's on_flight)
    memory(look)          one memory look of the measured lap (memory.Watch on_look)
    end()                 the flights are over; the capture is stopped after this

and asks it for account(), which becomes the block "live" of run.json. Nothing here may raise into a run, write a
file or start a thread: the feed is an extra beside a flight. Standard library only.
"""

# The live view is not built: open() gives a feed that does nothing and answer() always says "idle". The package
# that builds the feed takes this line out.
STUB = True

SCHEMA = "rbench-advanced-live-1"
STATES = ("idle", "starting", "between", "flying", "ended")
# The state of measured frames in an answer. "absent": this build has no reader of the growing frame file.
FRAME_STATES = ("absent", "off", "waiting", "on", "helper", "practice", "locked", "unreadable", "slow", "ended")
# The value keys of a point of kind "stretch", for both sources; a key a source cannot fill is None.
STRETCH_KEYS = ("n", "fps", "mean_ms", "min_ms", "p25_ms", "p50_ms", "p75_ms", "p95_ms", "p99_ms", "max_ms",
                "never_shown", "stutters", "stutter_lost_ms", "draws", "being_made", "draws_dropped")
# run.json "live" of a run whose feed did nothing: nobody asked, no line was read.
EMPTY_ACCOUNT = {"asked": 0, "lines": 0, "read": 0, "points": 0, "parse_ms": 0.0, "lag_ms": None, "frames": None}


class Feed:
    """The feed of one run. Every method may be called from any thread; none raises."""

    def line(self, text):
        pass

    def event(self, type, data):
        pass

    def flight(self, entry, ticks):
        pass

    def memory(self, look):
        pass

    def end(self):
        pass

    def answer(self, after=0, measured=False):
        return answer(after, measured)

    def account(self):
        return dict(EMPTY_ACCOUNT)


def open(run_id, job_id=None, record=None, speed=1.0, practice=False, capture=None, pid=None, now=None):
    """The feed for the run that starts to fly. Never raises."""
    return Feed()


def current():
    """The feed of the run that flies in this process, or of the one that flew last; None without one."""
    return None


def answer(after=0, measured=False, estimate_left_s=None):
    """The answer of GET /api/advanced/live. Without a feed: state "idle" and no point. estimate_left_s: about how
    long the job still takes, handed through as it is."""
    return {"schema": SCHEMA, "state": "idle", "job": None, "run": None, "practice": None, "speed": None,
            "capture": None, "estimate_left_s": estimate_left_s, "run_s": None, "pass": None, "passes": [],
            "game": {"lines": 0, "lag_ms": None}, "memory": {"card_mb": None},
            "frames": {"state": "absent", "note": None},
            "first": None, "last": None, "dropped": 0, "more": False, "points": [], "next_s": None, "cost": None}


def words(account):
    """One line for harness.log about what the live view cost a run. Never raises."""
    return "the page asked 0 time(s)"


def forget():
    """Drop the kept feed (tests)."""
