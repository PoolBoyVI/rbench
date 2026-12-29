# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Typed progress events of jobs, runs and library tasks, and the line printer of a run.

Envelope (one JSON object per line in jobs\<job>\events.jsonl, and the `data:` of an SSE message whose `event:` is
`type` and whose `id:` is `seq`):

    {"v": 1, "seq": 57, "utc": "2026-01-01T00:00:58.800Z", "t": 58.8, "job": "J20260101T000000Z",
     "run": "20260101T000000Z-alder-a", "type": "world_reached", "data": {"seconds": 58.8, "accepts": 10}}

`seq` counts up by one per event of an Emitter, so a reloaded page resumes with Last-Event-ID (replay); `t` is
seconds since the Emitter was made. The types and their data are those of design 7.3.4 (EVENT_TYPES).

Progress is the line printer of a run ("[  95.2] text"): every line goes to its stream (None: no stream, as in a
GUI process whose sys.stdout is None) and to the run's harness.log, and is also sent as a `stage` event, so that
nothing a console shows is missing from the GUI.
"""
import collections
import datetime
import json
import os
import queue
import sys
import threading
import time

ENVELOPE_VERSION = 1
EVENT_TYPES = (
    "job_started", "run_created", "preflight", "elevation", "capture_ready", "runner_started", "runner_log",
    "loading", "world_reached", "pass", "stop_requested", "runner_stopped", "analysis", "run_finished",
    "job_finished", "stage", "error", "task_started", "task_progress", "task_finished",
    "runners_changed",
)
# Events kept in memory for replay; the job's events.jsonl keeps all of them.
REPLAY_LIMIT = 50000


def utc_now():
    """The time as the envelope gives it: 2026-01-01T00:00:58.800Z."""
    now = datetime.datetime.now(datetime.timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000)


def as_utc(text):
    """A time that names its zone (2026-01-31T13:00:00+01:00) as rbench keeps times: 2026-01-31T12:00:00Z. None for
    anything else."""
    try:
        found = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
        return found.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if found.tzinfo else None
    except (AttributeError, ValueError, OverflowError):
        return None


def utc_words(text):
    """A kept time as rbench's sentences say it: 2026-01-31 12:00 UTC. The window shows a time of this form as the
    PC's own (RB.said in web/app.js), so every sentence that can come to the window has it so."""
    kept = as_utc(text)
    return kept[:16].replace("T", " ") + " UTC" if kept else str(text)


class Emitter:
    """One stream of events. Thread-safe: the job thread, task threads and the API thread may all use it.

    path: append every event to this file (a job's events.jsonl). attach() and detach() change the file and the
    job id while the emitter lives, so one emitter can serve an app session and each job writes its own file."""

    def __init__(self, path=None, job=None):
        self._lock = threading.Lock()
        self._seq = 0
        self._started = time.perf_counter()
        self._history = collections.deque(maxlen=REPLAY_LIMIT)
        self._subscribers = []
        self._file = None
        self.path = None
        self.job = job
        if path:
            self.attach(path, job)

    # ------------------------------------------------------------ the file of a job

    def attach(self, path, job=None):
        """Append events to path from now on (its folder is made), with job as the envelope's job id."""
        with self._lock:
            self._close_file()
            folder = os.path.dirname(os.path.abspath(path))
            os.makedirs(folder, exist_ok=True)
            self._file = open(path, "a", encoding="utf-8", newline="\n")
            self.path = path
            self.job = job if job is not None else self.job

    def detach(self):
        """Stop writing the file; the job id is cleared."""
        with self._lock:
            self._close_file()
            self.path = None
            self.job = None

    def _close_file(self):
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None

    # ------------------------------------------------------------ events

    @property
    def seq(self):
        return self._seq

    def emit(self, type, run=None, **data):
        """Send one event; returns its envelope. Unknown types are refused (ValueError): a typo must not reach the UI."""
        if type not in EVENT_TYPES:
            raise ValueError("unknown event type %r" % (type,))
        with self._lock:
            self._seq += 1
            event = {"v": ENVELOPE_VERSION, "seq": self._seq, "utc": utc_now(),
                     "t": round(time.perf_counter() - self._started, 3), "job": self.job, "run": run,
                     "type": type, "data": data}
            if self._file is not None:
                try:
                    self._file.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
                    self._file.flush()
                except (OSError, ValueError):
                    pass
            self._history.append(event)
            for subscriber in list(self._subscribers):
                subscriber.put(event)
        return event

    def __call__(self, type, run=None, **data):
        return self.emit(type, run, **data)

    def subscribe(self):
        """A queue that receives every event emitted from now on."""
        subscriber = queue.Queue()
        with self._lock:
            self._subscribers.append(subscriber)
        return subscriber

    def unsubscribe(self, subscriber):
        with self._lock:
            if subscriber in self._subscribers:
                self._subscribers.remove(subscriber)

    def replay(self, after_seq):
        """The events kept in memory whose seq is above after_seq, in order."""
        try:
            after = int(after_seq)
        except (TypeError, ValueError):
            after = 0
        with self._lock:
            return [event for event in self._history if event["seq"] > after]

    def close(self):
        with self._lock:
            self._close_file()


def read_events(path):
    """The events of an events.jsonl file (lines that cannot be read are left out)."""
    found = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    found.append(event)
    except OSError:
        pass
    return found


def _emit_function(emit):
    """A callable emit(type, run=None, **data) from an Emitter, a callable, or None."""
    if emit is None:
        return None
    if isinstance(emit, Emitter):
        return emit.emit
    if callable(emit):
        return emit
    raise TypeError("emit must be an Emitter, a function or None")


class Progress:
    """One plain line per stage: "[  95.2] text", seconds since the start of the command. Once a run folder exists
    the lines also go to its harness.log. Every line is also a `stage` event, and event() sends typed events with
    the current run id (attribute run)."""

    def __init__(self, stream=None, emit=None):
        self._stream = stream
        self.emitter = _emit_function(emit)
        self.started = time.perf_counter()
        self.file = None
        self.run = None

    @property
    def stream(self):
        # Looked up at each line: in a GUI process sys.stdout is None, and a test may replace it.
        return self._stream if self._stream is not None else sys.stdout

    def attach(self, path):
        self.file = open(path, "a", encoding="utf-8", newline="\n")

    def detach(self):
        if self.file is not None:
            try:
                self.file.close()
            except OSError:
                pass
            self.file = None

    def __call__(self, text):
        line = "[%7.1f] %s" % (time.perf_counter() - self.started, text)
        stream = self.stream
        if stream is not None:
            try:
                stream.write(line + "\n")
                stream.flush()
            except (OSError, ValueError, AttributeError):
                pass
        if self.file is not None:
            try:
                self.file.write(line + "\n")
                self.file.flush()
            except (OSError, ValueError):
                pass
        self.event("stage", text=str(text))

    def event(self, type, **data):
        """Send a typed event for the current run; never raises (a broken listener must not end a run)."""
        if type not in EVENT_TYPES:
            raise ValueError("unknown event type %r" % (type,))
        if self.emitter is None:
            return None
        try:
            return self.emitter(type, run=self.run, **data)
        except Exception:                                   # a listener's failure is not the run's
            return None
