# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""LIVE-RUN.lock: the file that exists while a benchmark run is live; LIVE-JOB.lock while a job is.

Other tools on this PC look for the file before they start or rebuild a
runner, so it is created before anything is started and removed on every
exit path. A lock whose process is gone is stale and may be removed. Both
files live in the data root (paths.data_root(), cfg["work_dir"]).

LIVE-JOB.lock is held by the process that runs a job (jobs.py) from its
first run to its last, so that no other run, job or "Play once" starts in
the gaps between the job's runs. LIVE-RUN.stop asks the live run (and job)
to stop: write_stop() writes it as JSON {"by", "force", "utc", "origin"}
(origin, when known, says where the stop was asked: "rbench-cli stop", the
app); a file of any other content (an older `bench.py stop`) counts as a
plain stop.
"""
import json
import os
import time

from . import events, winutil

LOCK_NAME = "LIVE-RUN.lock"
JOB_LOCK_NAME = "LIVE-JOB.lock"
STOP_NAME = "LIVE-RUN.stop"
_UNREADABLE_GRACE_S = 10.0
_BUSY_RETRY_S = 3.0


class LockError(Exception):
    pass


def _retry_busy(action, limit_s=_BUSY_RETRY_S):
    """Run action(); on Windows a file that another process (a second console's
    `bench.py stop` reading the lock, a virus scanner, the indexer) has open
    cannot be replaced or removed for a moment: PermissionError. Retry until
    limit_s has passed, then raise."""
    end = time.monotonic() + limit_s
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.05)


class LockHeld(LockError):
    """Another live process holds the lock."""

    def __init__(self, path, info):
        self.path = path
        self.info = info or {}
        LockError.__init__(self, "%s is held by process %s (runner %s, since %s)" % (
            path, self.info.get("pid", "?"), self.info.get("runner", "?"), events.utc_words(self.info.get("utc", "?"))))


def lock_path(work_dir):
    return os.path.join(work_dir, LOCK_NAME)


def stop_path(work_dir):
    return os.path.join(work_dir, STOP_NAME)


def job_lock_path(work_dir):
    return os.path.join(work_dir, JOB_LOCK_NAME)


def write_stop(work_dir, by="user", force=False, origin=None):
    """Ask the live run (and job) to stop: write LIVE-RUN.stop. origin: where the stop was asked, in words
    ("rbench-cli stop"), for the run's record; None when not said. Returns what was written."""
    record = {"by": by, "force": bool(force), "utc": winutil.utc_iso(), "pid": os.getpid()}
    if origin:
        record["origin"] = str(origin)
    os.makedirs(work_dir, exist_ok=True)
    temporary = stop_path(work_dir) + ".tmp-%d" % os.getpid()
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(record, handle)
    _retry_busy(lambda: os.replace(temporary, stop_path(work_dir)))
    return record


def read_stop(work_dir):
    """The stop request: None when there is none, else {"by", "force", ...} with "utc", "pid" and "origin" when
    written (an unreadable or old-style file is {"by": "user", "force": False})."""
    path = stop_path(work_dir)
    if not os.path.exists(path):
        return None
    found = read_lock(path)
    if found is None:
        return None
    request = {"by": "user", "force": False}
    request.update({key: value for key, value in (found or {}).items()
                    if key in ("by", "force", "utc", "pid", "origin")})
    request["force"] = bool(request.get("force"))
    return request


def clear_stop(work_dir):
    try:
        _retry_busy(lambda: os.remove(stop_path(work_dir)))
    except FileNotFoundError:
        pass
    except OSError:
        pass


def busy(work_dir):
    """What holds the data root now: {"what": "run" | "job", "info"} for a live LIVE-RUN.lock or LIVE-JOB.lock of
    another process, else None (a stale lock does not count)."""
    for what, path in (("job", job_lock_path(work_dir)), ("run", lock_path(work_dir))):
        state, info = lock_state(path)
        if state == "live" and (info or {}).get("pid") != os.getpid():
            return {"what": what, "info": info or {}}
    return None


GAME_RUNS = "a game that Play started is running"
RUN_IS_ON = "a benchmark or a timed run is on"
# What a live LIVE-RUN.lock with "play" stands for besides a game (playthrough._Held, firstrun._bring). A game's word
# is its purpose (runone.PLAY_PURPOSES), of which one is "save".
_NO_GAME = {"put": "a save is being put in place", "move": "a data folder is being moved"}


def words(info):
    """What holds the data root, for a refusal: a game that Play or "Play once" started is no benchmark. info: the live
    lock's content."""
    play = (info or {}).get("play")
    return _NO_GAME.get(play, GAME_RUNS) if play else RUN_IS_ON


def read_lock(path):
    """The lock's content, {} when it cannot be parsed, None when there is no file."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except FileNotFoundError:
        return None
    except OSError:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def owner_alive(info):
    """True when the process that wrote the lock still runs. The recorded
    creation time guards against a reused process id."""
    pid = info.get("pid")
    if not isinstance(pid, int) or not winutil.pid_alive(pid):
        return False
    recorded = info.get("process_started")
    if recorded is None:
        return True
    actual = winutil.process_start_time(pid)
    return actual is None or actual == recorded


def lock_state(path):
    """("none" | "live" | "stale", info). A lock that cannot be read counts as
    live while it is younger than a few seconds (its writer may be between
    creating and filling it) and as stale afterwards."""
    info = read_lock(path)
    if info is None:
        return "none", None
    if not info:
        try:
            age = time.time() - os.path.getmtime(path)
        except OSError:
            return "none", None
        return ("live" if age < _UNREADABLE_GRACE_S else "stale"), {}
    return ("live" if owner_alive(info) else "stale"), info


def remove_stale(path, judged):
    """Remove a lock that was judged stale with the content `judged`, and nothing else.

    Two harnesses that start at the same moment may both judge the same lock stale; with a plain
    remove the later one would delete the earlier one's new lock and both would run. So the lock is
    first moved aside under a name of this process (only one move can succeed), and deleted only when
    what was moved is the lock that was judged; otherwise it is put back. Returns True when this
    call removed the stale lock."""
    aside = "%s.stale-%d-%d" % (path, os.getpid(), time.monotonic_ns())
    try:
        _retry_busy(lambda: os.rename(path, aside))
    except FileNotFoundError:
        return False                    # another process took it away first
    except OSError:
        return False
    moved = read_lock(aside)
    if (moved or {}) == (judged or {}):
        try:
            _retry_busy(lambda: os.remove(aside))
        except OSError:
            pass
        return True
    try:
        os.rename(aside, path)          # another harness's new lock: back where it was
    except OSError:
        pass
    return False


class RunLock:
    def __init__(self, work_dir, path=None):
        self.path = path or lock_path(work_dir)
        self.info = None

    def acquire(self, info, notice=None, on_stale=None):
        """Create the lock exclusively. A stale lock is removed first, with a
        notice, and on_stale(its content) is called (the harness finishes the
        run.json of the run it names). Raises LockHeld when a live process owns it."""
        record = {"pid": os.getpid(), "process_started": winutil.process_start_time(os.getpid()),
                  "utc": winutil.utc_iso()}
        record.update(info)
        for attempt in (1, 2, 3):
            try:
                descriptor = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                state, found = lock_state(self.path)
                if state == "live" or attempt == 3:
                    raise LockHeld(self.path, found)
                if state == "stale" and remove_stale(self.path, found):
                    if notice:
                        notice("removed a stale %s (process %s is gone)" % (
                            LOCK_NAME, (found or {}).get("pid", "unknown")))
                    if on_stale is not None:
                        try:
                            on_stale(found or {})
                        except Exception as error:  # a note about an old run must not stop this one
                            if notice:
                                notice("WARNING the run of the stale lock could not be marked: %s" % error)
                continue
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(record, handle, indent=1)
            self.info = record
            return record
        raise LockHeld(self.path, None)

    def update(self, **fields):
        """Add fields to our lock (for example the runner's process id)."""
        if self.info is None:
            return
        self.info.update(fields)
        temporary = self.path + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(self.info, handle, indent=1)
        _retry_busy(lambda: os.replace(temporary, self.path))

    def release(self):
        """Remove the lock if it is ours. Never raises."""
        if self.info is None:
            return
        try:
            found = read_lock(self.path)
            if found is None or found.get("pid") in (None, os.getpid()):
                try:
                    _retry_busy(lambda: os.remove(self.path))
                except FileNotFoundError:
                    pass
        except OSError:
            pass
        finally:
            self.info = None


class JobLock(RunLock):
    """LIVE-JOB.lock: the same rules as LIVE-RUN.lock."""

    def __init__(self, work_dir):
        RunLock.__init__(self, work_dir, job_lock_path(work_dir))
