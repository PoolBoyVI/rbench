# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Tasks: the long actions outside a job, in one registry (design 7.3.5, 7.3.9).

A task is a download, an unpack, a source build, a runtime install, a snapshot, a "Play once", a data-folder move,
an NVIDIA profile, the VISE download, a clean-up, a timed run, the reading of runs' frames for the Advanced page, the
look for the runners' updates or a runner's launcher that is made ready.
Each runs on a thread of its own; the API answers {task} at once and the page follows the task_* events (design
7.3.4):

    task_started   {task, kind, runner}
    task_progress  {task, bytes, total, compiled, line}        (the fields that are known)
    task_finished  {task, status: ok/failed/cancelled, build, message}

    start_task(kind, fn, *args, runner=None, **kwargs) -> task id
        fn(*args, progress=<callable>, cancel=<threading.Event>, **kwargs) runs on a new thread. progress takes
        keywords (bytes, total, compiled, line) or one dict; cancel is set by cancel_task(). fn's return value is
        kept as the task's result (its "build" goes into task_finished).
    cancel_task(task_id) -> bool        True when the task was running and is now asked to stop
    list_tasks() -> list                the running tasks and the last finished ones, newest first

A task ends "cancelled" when fn raises fetch.Cancelled, raises anything after its cancel was set, or returns a dict
with "cancelled": true; "failed" when fn raises (the message is the error's own sentence); "ok" otherwise. A task's
failure never leaves this module: it is the task's status, and one line on sys.stdout, which the app keeps in
logs\\app.log.

The module-level functions use one registry per process (configure(emitter) gives it the app's event stream);
Registry() makes a separate one (tests).
"""
import itertools
import secrets
import sys
import threading
import time

from . import events, plainwords

KINDS = ("download", "unpack", "build", "runtimes", "snapshot", "play", "move", "nvprofile", "vise", "cleanup",
         "timed", "frames", "updates", "launcher")
STATUSES = ("running", "ok", "failed", "cancelled")
PROGRESS_FIELDS = ("bytes", "total", "compiled", "line")
KEEP_FINISHED = 50
LOGGED_CHARS = 600                 # of a failed task's reason in the log
# task_progress events with only byte counts are sent at most this often; a line or a new compile count at once.
PROGRESS_INTERVAL_S = 0.25


class TaskError(Exception):
    """A task that cannot be started (an unknown kind, a function that is not callable)."""


def _is_cancel_error(error):
    """fetch.Cancelled, recognised without making this module depend on the download code."""
    return any(cls.__name__ == "Cancelled" for cls in type(error).__mro__)


def _log_failure(kind, message):
    """One line with the kind and the reason, the user's own folders shortened. Never raises."""
    try:
        if sys.stdout is not None:
            print("task %s failed: %s" % (kind, plainwords.short_evidence(message, LOGGED_CHARS)), file=sys.stdout)
    except Exception:                           # the log's failure is not the task's
        pass


def _plain(value, depth=0):
    """A JSON-able copy of a result (sets become lists, unknown objects their text)."""
    if depth > 12:
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(key): _plain(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(item, depth + 1) for item in value]
    return str(value)


class Task:
    """One task. Its public picture is snapshot()."""

    def __init__(self, task_id, kind, runner):
        self.id = task_id
        self.kind = kind
        self.runner = runner
        self.status = "running"
        self.started_utc = events.utc_now()
        self.finished_utc = None
        self.progress = {}
        self.result = None
        self.message = None
        self.error_code = None
        self.cancel = threading.Event()
        self.done = threading.Event()
        self.thread = None
        self.order = 0
        self._last_progress = 0.0

    def snapshot(self):
        return {"id": self.id, "task": self.id, "kind": self.kind, "runner": self.runner, "status": self.status,
                "started_utc": self.started_utc, "finished_utc": self.finished_utc,
                "progress": dict(self.progress), "result": self.result, "message": self.message,
                "code": self.error_code, "cancel_requested": self.cancel.is_set()}


class Registry:
    """The tasks of one process. Thread-safe."""

    def __init__(self, emitter=None):
        self._lock = threading.Lock()
        self._tasks = {}
        self._counter = itertools.count(1)
        self.emitter = emitter

    def configure(self, emitter):
        """Send this registry's task_* events to emitter (an events.Emitter or a function emit(type, **data))."""
        self.emitter = emitter

    # ------------------------------------------------------------ events

    def _emit(self, type, **data):
        emitter = self.emitter
        if emitter is None:
            return
        try:
            if isinstance(emitter, events.Emitter):
                emitter.emit(type, **data)
            else:
                emitter(type, **data)
        except Exception:                       # a listener's failure is not the task's
            pass

    def _progress_function(self, task):
        def progress(*args, **fields):
            for item in args:
                if isinstance(item, dict):
                    fields = dict(item, **fields)
            known = {key: fields[key] for key in PROGRESS_FIELDS if fields.get(key) is not None}
            if not known:
                return
            if "line" in known:
                known["line"] = str(known["line"])[:2000]
            with self._lock:
                # The last count is never dropped, else the bar stands still at the one before it.
                urgent = "line" in known or ("compiled" in known and known["compiled"] != task.progress.get(
                    "compiled")) or (known.get("total") and known.get("bytes") == known["total"])
                task.progress.update(known)
                now = time.monotonic()
                if not urgent and now - task._last_progress < PROGRESS_INTERVAL_S:
                    return
                task._last_progress = now
            self._emit("task_progress", task=task.id, **known)
        return progress

    # ------------------------------------------------------------ the tasks

    def start_task(self, kind, fn, *args, runner=None, **kwargs):
        """Run fn(*args, progress=..., cancel=..., **kwargs) on a new thread as a task of this kind; returns its
        id at once."""
        if kind not in KINDS:
            raise TaskError("unknown task kind %r (known: %s)" % (kind, ", ".join(KINDS)))
        if not callable(fn):
            raise TaskError("a task needs a function")
        task_id = "T%s%s" % (time.strftime("%H%M%S", time.gmtime()), secrets.token_hex(3))
        task = Task(task_id, kind, runner)
        with self._lock:
            task.order = next(self._counter)
            self._tasks[task_id] = task
            self._prune()
        self._emit("task_started", task=task_id, kind=kind, runner=runner)
        thread = threading.Thread(target=self._run, args=(task, fn, args, kwargs), name="rbench-task-%s" % task_id,
                                  daemon=True)
        task.thread = thread
        thread.start()
        return task_id

    def _run(self, task, fn, args, kwargs):
        status, message, result, code = "ok", None, None, None
        try:
            result = fn(*args, progress=self._progress_function(task), cancel=task.cancel, **kwargs)
            if isinstance(result, dict) and result.get("cancelled"):
                status = "cancelled"
                message = result.get("message") or "cancelled"
        except BaseException as error:              # the task's end, never the process's
            if _is_cancel_error(error) or task.cancel.is_set():
                status, message = "cancelled", "cancelled"
            else:
                status = "failed"
                message = str(error) or type(error).__name__
                # A task that stopped because the user has to choose says between what (a release that holds
                # several runner programs): the window offers the choices and starts the task again with one.
                choices = getattr(error, "choices", None)
                if isinstance(choices, (list, tuple)) and choices:
                    result = {"choices": [str(item) for item in choices]}
                # Or what it has to agree to first: the hosts of a download, or a look at another site.
                question = getattr(error, "question", None)
                if isinstance(question, dict):
                    result = question
                code = getattr(error, "code", None) if isinstance(getattr(error, "code", None), str) else None
            if not isinstance(error, Exception) and not _is_cancel_error(error):
                message = "%s: %s" % (type(error).__name__, message)
        plain = _plain(result)
        build = plain.get("build") if isinstance(plain, dict) and isinstance(plain.get("build"), str) else None
        if message is None and isinstance(plain, dict):
            text = plain.get("message") or plain.get("text") or plain.get("detail")
            message = text if isinstance(text, str) else None
        with self._lock:
            task.status = status
            task.result = plain
            task.message = message
            task.error_code = code
            task.finished_utc = events.utc_now()
        if status == "failed":
            _log_failure(task.kind, message)
        self._emit("task_finished", task=task.id, status=status, build=build, message=message)
        task.done.set()

    def _prune(self):
        finished = sorted((task for task in self._tasks.values() if task.status != "running"),
                          key=lambda task: task.order)
        for task in finished[:max(0, len(finished) - KEEP_FINISHED)]:
            del self._tasks[task.id]

    def cancel_task(self, task_id):
        """Ask a running task to stop (its cancel event is set). False when there is no such running task."""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task.status != "running":
                return False
            task.cancel.set()
            return True

    def get(self, task_id):
        """The snapshot of one task, or None."""
        with self._lock:
            task = self._tasks.get(task_id)
            return task.snapshot() if task is not None else None

    def list_tasks(self):
        """Every task kept (running and the last KEEP_FINISHED finished), newest first."""
        with self._lock:
            return [task.snapshot() for task in sorted(self._tasks.values(), key=lambda task: -task.order)]

    def running(self, kinds=None, runner=None):
        """The running tasks, optionally of some kinds and one runner."""
        with self._lock:
            return [task.snapshot() for task in sorted(self._tasks.values(), key=lambda task: task.order)
                    if task.status == "running" and (kinds is None or task.kind in kinds)
                    and (runner is None or task.runner == runner)]

    def wait(self, task_id, timeout_s=None):
        """Wait until the task has ended; its snapshot, or None when there is no such task. A task still running
        after timeout_s is returned with status running."""
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            return None
        task.done.wait(timeout_s)
        return self.get(task_id)

    def cancel_all(self, timeout_s=5.0):
        """Cancel every running task and wait up to timeout_s in all for them to end (the app's exit)."""
        with self._lock:
            live = [task for task in self._tasks.values() if task.status == "running"]
        for task in live:
            task.cancel.set()
        end = time.monotonic() + max(0.0, timeout_s)
        for task in live:
            task.done.wait(max(0.0, end - time.monotonic()))
        return [task.id for task in live if task.status == "running"]


class LineWriter:
    """A text stream for code that prints its progress (runone's lines): every complete line becomes a
    task_progress {line} of the task (progress is the function the task got)."""

    def __init__(self, progress=None):
        self.progress = progress
        self._buffer = ""

    def write(self, text):
        if self.progress is None or not text:
            return len(text or "")
        self._buffer += str(text)
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self.progress(line=line.rstrip())
        return len(text)

    def flush(self):
        pass


class Cancelled(Exception):
    """A simulated task was cancelled (the same name as fetch.Cancelled, so it ends the task "cancelled")."""


# Fake mode: the seconds a simulated network or build action takes in all (RBENCH_FAKE_TASK_S overrides it).
SIMULATED_TASK_S = 4.0
SIMULATED_STEPS = 8


def simulated(what="a download", steps=SIMULATED_STEPS, total_bytes=8 * 1024 * 1024, seconds=None, result=None,
              compiled=False):
    """A stand-in for a download or a build in fake mode (nothing is fetched or built): reports progress in steps
    over `seconds` (RBENCH_FAKE_TASK_S, default SIMULATED_TASK_S), honours cancel at every step, and returns
    result (with "simulated": true)."""
    import os

    def run(progress=None, cancel=None):
        try:
            total_s = float(seconds if seconds is not None else os.environ.get("RBENCH_FAKE_TASK_S")
                            or SIMULATED_TASK_S)
        except ValueError:
            total_s = SIMULATED_TASK_S
        count = max(1, int(steps))
        pause = max(0.0, total_s) / count
        if progress is not None:
            progress(line="fake mode: %s is simulated, nothing is downloaded or built" % what)
        for number in range(1, count + 1):
            if cancel is not None and cancel.wait(pause):
                raise Cancelled("cancelled")
            if progress is not None:
                fields = {"bytes": total_bytes * number // count, "total": total_bytes}
                if compiled:
                    fields = {"compiled": number, "line": "Compiling step %d of %d (simulated)" % (number, count)}
                progress(**fields)
        answer = dict(result or {})
        answer.setdefault("simulated", True)
        answer.setdefault("message", "fake mode: %s was simulated" % what)
        return answer

    return run


_registry = Registry()


def registry():
    """The registry of this process."""
    return _registry


def configure(emitter):
    """Send the process registry's events to the app's emitter."""
    _registry.configure(emitter)


def start_task(kind, fn, *args, runner=None, **kwargs):
    return _registry.start_task(kind, fn, *args, runner=runner, **kwargs)


def cancel_task(task_id):
    return _registry.cancel_task(task_id)


def list_tasks():
    return _registry.list_tasks()


def get(task_id):
    return _registry.get(task_id)


def running(kinds=None, runner=None):
    return _registry.running(kinds, runner)


def wait(task_id, timeout_s=None):
    return _registry.wait(task_id, timeout_s)
