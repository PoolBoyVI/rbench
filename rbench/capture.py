# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Frame capture backends (design 2.4, 7.3.5, 7.3.7).

    open(cfg, run_dir, process_name, backend=None)  a capture object with presentmon.Capture's interface:
                                                    start(), stop() -> record, abort(), set_process_id(pid),
                                                    the record property, qpc_started, csv_path
    status(cfg)                                     {backend, ready, detail, presentmon, leftover_session, ...}
    ensure_broker(owner_hwnd=None, timeout_s=120)   the app session's broker (one prompt), its hello answer
    cleanup_leftovers(cfg)                          end a trace session or PresentMon a crash left behind
    check_now(cfg, owner_hwnd=None, timeout_s=120)  "Test now" (wizard step 4, POST /api/capture/test): hello by
                                                    the chosen backend, then the clean-up
    shutdown()                                      say bye to the broker when the app exits

Backends:
- "direct": PresentMon started by this process (presentmon.Capture): an elevated console or an app started
  "as administrator" (a PC with UAC off runs everything elevated);
- "broker": the elevated rbench-capture.exe of the installed app runs PresentMon (broker.py) and this process
  talks to it over the pipe (pipe.py); PresentMon writes into the broker's staging folder and BrokerCapture
  copies the files into the run folder, so the run folder looks exactly as with "direct";
- "fake": synthetic frames (presentmon.FakeCapture), for fake mode and tests; with RBENCH_FAKE_GROW=1 in the
  environment presentmon.GrowingFakeCapture, whose file grows while the capture runs as PresentMon's does;
- "auto" (the setting's default): direct when this process is elevated, broker when the app is installed,
  otherwise no capture: "the capture needs an elevated console or the installed rbench".
Every record carries "backend"; a broker's also "broker_version".
"""
import ctypes
import os
import re
import shutil
import threading
import uuid

from rbench import elevate, etw, pipe, presentmon, winutil

BACKENDS = ("auto", "direct", "broker", "fake")
BROKER_EXE = "rbench-capture.exe"
HELLO_TIMEOUT_S = 15.0
REQUEST_TIMEOUT_S = 120.0       # a start may clear leftovers (10 s) and wait for the session (10 s); a stop may
                                # wait for PresentMon (15 s) and run its stop command (30 s)
NEEDS = ("the capture needs an elevated console or the installed rbench: start this console as administrator "
         "(capture backend direct), or use the installed rbench, whose capture broker asks for administrator "
         "rights once per session")
_PROCESS_NAME_RX = re.compile(r"[A-Za-z0-9._-]{1,64}\.exe", re.IGNORECASE)

ElevationDeclined = elevate.ElevationDeclined
CaptureError = presentmon.CaptureError


class BrokerError(Exception):
    """The capture broker could not be started, joined or used."""


class BrokerGone(BrokerError):
    """The broker's end of the pipe closed (it exited, crashed, or the session ended)."""


# ---------------------------------------------------------------- where things are

def install_root():
    """The install folder when rbench runs from its launcher (paths.install_root(), design 7.3.1), else None."""
    try:
        from rbench import paths
        return paths.install_root()
    except (ImportError, AttributeError):
        launcher = os.environ.get("RBENCH_LAUNCHER")
        return os.path.dirname(os.path.abspath(launcher)) if launcher else None


def broker_exe():
    """The installed broker, or None (a source checkout has none)."""
    root = install_root()
    if not root:
        return None
    path = os.path.join(root, BROKER_EXE)
    return path if os.path.isfile(path) else None


def presentmon_exe(cfg):
    """The PresentMon this process would run itself (backend direct): the one of the settings when given (a
    developer's checkout), else the installed one. None when neither exists. Its hash is always the pin."""
    configured = (cfg or {}).get("presentmon_exe")
    if configured:
        return os.path.abspath(configured)
    root = install_root()
    if root:
        path = os.path.join(root, "tools", presentmon.EXE_NAME)
        if os.path.isfile(path):
            return path
    return None


def requested_backend(cfg, backend=None):
    if backend is None:
        backend = ((cfg or {}).get("capture") or {}).get("backend") or "auto"
    if backend not in BACKENDS:
        raise ValueError("capture backend must be one of %s, not %r" % (", ".join(BACKENDS), backend))
    return backend


def choose_backend(cfg, backend=None):
    """(backend, why): "direct", "broker", "fake", or "none" when no capture is possible here."""
    wanted = requested_backend(cfg, backend)
    if (cfg or {}).get("fake") or wanted == "fake":
        return "fake", "fake mode: synthetic frames, nothing is measured"
    if wanted == "direct":
        return "direct", "chosen in the settings"
    if wanted == "broker":
        return "broker", "chosen in the settings"
    if winutil.is_elevated():
        return "direct", "this process is elevated"
    if broker_exe():
        return "broker", "the installed capture broker (one administrator prompt per app session)"
    return "none", NEEDS


# ---------------------------------------------------------------- captures

_active = set()
_active_lock = threading.Lock()


def _mark(capture, on):
    with _active_lock:
        (_active.add if on else _active.discard)(capture)


def capturing():
    """True while a capture of this process runs."""
    with _active_lock:
        return bool(_active)


class DirectCapture(presentmon.Capture):
    """presentmon.Capture that this module can see running (status and clean-up must not touch it)."""

    def start(self):
        _mark(self, True)
        try:
            super().start()
        except BaseException:
            _mark(self, False)
            raise

    def stop(self):
        try:
            return super().stop()
        finally:
            _mark(self, False)

    def abort(self):
        try:
            super().abort()
        finally:
            _mark(self, False)


class UnavailableCapture:
    """No backend can capture here: start() says why (runone turns that into a refused run)."""

    backend = "none"

    def __init__(self, run_dir, process_name, reason):
        self.run_dir = os.path.abspath(run_dir)
        self.process_name = process_name
        self.csv_path = os.path.join(self.run_dir, presentmon.CSV_NAME)
        self.qpc_started = None
        self.reason = reason

    def set_process_id(self, pid):
        pass

    @property
    def record(self):
        return None

    def start(self):
        raise CaptureError(self.reason)

    def stop(self):
        raise CaptureError("stop() without a started capture")

    def abort(self):
        pass


def _empty_record(process_name, problem, aborted):
    """A capture record when the broker's own record is lost (it ended during the capture)."""
    return {"tool": presentmon.TOOL, "backend": "broker", "exe": None, "sha256": None, "signature": None,
            "session": presentmon.SESSION_NAME, "process_name": process_name, "csv": presentmon.CSV_NAME,
            "capture_exit": None, "stop_exit": None, "events_lost": None, "buffers_lost": None,
            "realtime_buffers_lost": None, "buffers_written": None, "stderr": "", "stdout": "",
            "csv_exists": False, "killed": False, "aborted": aborted, "fake": False, "capture_process_id": None,
            "runner_process_id": None, "qpc_started": None, "qpc_stop_requested": None, "ok": False,
            "problems": [problem]}


class BrokerCapture:
    """One capture through the elevated broker, with presentmon.Capture's interface. The broker writes into its
    staging folder; stop() and abort() copy the files into run_dir under the same names and release the
    staging folder. When the broker ends during the capture the record says so (ok false, capture_failed);
    when it ended because the Windows session ended, the record has "session_ended": true and the files the
    broker saved are still copied."""

    backend = "broker"

    def __init__(self, run_dir, process_name, session=None):
        self.run_dir = os.path.abspath(run_dir)
        self.process_name = process_name
        self.csv_path = os.path.join(self.run_dir, presentmon.CSV_NAME)
        self.stdout_path = os.path.join(self.run_dir, presentmon.STDOUT_NAME)
        self.stderr_path = os.path.join(self.run_dir, presentmon.STDERR_NAME)
        self.capture_id = uuid.uuid4().hex
        self.qpc_started = None
        self.ended_by_session = False
        self._session = session
        self._started = False
        self._record = None
        self._runner_pid = None
        self._staging = None

    def set_process_id(self, pid):
        self._runner_pid = pid

    @property
    def record(self):
        return dict(self._record) if self._record is not None else None

    def start(self):
        if self._started or self._record is not None:
            raise CaptureError("this capture was already started")
        if not _PROCESS_NAME_RX.fullmatch(self.process_name or ""):
            raise CaptureError("process name %r is not a plain exe file name" % (self.process_name,))
        os.makedirs(self.run_dir, exist_ok=True)
        if os.path.exists(self.csv_path):
            raise CaptureError("%s already exists; a capture is never written over an earlier one" % self.csv_path)
        if self._session is None:
            ensure_broker()
            self._session = _session
        _mark(self, True)
        try:
            reply = self._session.request("start", capture_id=self.capture_id, process_name=self.process_name)
        except BrokerError as error:
            _mark(self, False)
            raise CaptureError("the capture broker failed: %s" % error)
        if not reply.get("ok"):
            _mark(self, False)
            raise CaptureError("the capture broker did not start PresentMon: %s"
                               % (reply.get("message") or reply.get("error")))
        self.qpc_started = reply.get("qpc_started")
        self._staging = reply.get("staging")
        self._started = True

    def stop(self):
        """Stop the capture and return its record; trouble is recorded in it, not raised."""
        if self._record is not None:
            return dict(self._record)
        if not self._started:
            raise CaptureError("stop() without a started capture")
        self._end("stop")
        return dict(self._record)

    def abort(self):
        """Best-effort stop for clean-up paths; never raises; keeps what was captured."""
        try:
            if self._record is None and self._started:
                self._end("abort")
        except Exception as error:
            self._record = _empty_record(self.process_name, "the abort failed: %s" % error, aborted=True)
            _mark(self, False)

    def _end(self, how):
        try:
            try:
                reply = self._session.request(how, capture_id=self.capture_id)
            except BrokerGone as error:
                event = self._session.event_for(self.capture_id)
                if event is not None:
                    self.ended_by_session = True
                    self._collect(event, aborted=True)
                    return
                self._record = _empty_record(
                    self.process_name, "the capture broker ended during the capture (%s): the frames are lost, "
                    "and a PresentMon it left may still run until the next clean-up" % error, aborted=how == "abort")
                self._record["capture_failed"] = True
                self._record["runner_process_id"] = self._runner_pid
                self._record["qpc_started"] = self.qpc_started
                return
            except BrokerError as error:
                self._record = _empty_record(self.process_name, "the capture broker failed: %s" % error,
                                             aborted=how == "abort")
                self._record["capture_failed"] = True
                return
            if not reply.get("ok"):
                self._record = _empty_record(self.process_name, "the capture broker refused to %s: %s" % (
                    how, reply.get("message") or reply.get("error")), aborted=how == "abort")
                return
            self._collect(reply, aborted=how == "abort")
        finally:
            _mark(self, False)

    def _collect(self, reply, aborted):
        record = dict(reply.get("record") or _empty_record(self.process_name, "the broker sent no record", aborted))
        problems = list(record.get("problems") or [])
        staging = reply.get("staging") or self._staging
        for name in reply.get("files") or []:
            if name not in (presentmon.CSV_NAME, presentmon.STDOUT_NAME, presentmon.STDERR_NAME):
                problems.append("the broker named an unexpected file %r; not copied" % name)
                continue
            target = os.path.join(self.run_dir, name)
            if os.path.exists(target):
                problems.append("%s already exists in the run folder; the broker's copy was not written over it"
                                % name)
                continue
            try:
                shutil.copyfile(os.path.join(staging, name), target)
            except OSError as error:
                problems.append("%s could not be copied from the broker's staging folder: %s" % (name, error))
        record["csv_exists"] = os.path.isfile(self.csv_path)
        if record.get("ended_by_session"):
            record["session_ended"] = True
            record.pop("ended_by_session", None)
            problems.append("the Windows session ended during the capture: the broker stopped it")
        if aborted:
            record["aborted"] = True
        record.update(backend=self.backend, broker_version=(self._session.hello or {}).get("broker"),
                      runner_process_id=self._runner_pid, problems=problems, ok=bool(record.get("ok")) and not
                      problems)
        self._record = record
        if not self.ended_by_session:
            try:
                self._session.request("release", capture_id=self.capture_id, timeout_s=30.0)
            except BrokerError:
                pass


def open(cfg, run_dir, process_name, backend=None):
    """A capture object for process_name into run_dir, by the backend of the settings (or the one given)."""
    chosen, why = choose_backend(cfg, backend)
    if chosen == "fake":
        # RBENCH_FAKE_GROW=1: the fake capture's file grows during the flight, so that the Advanced tab's live view
        # has measured frames to read (advtail.py). Fake mode only; without it the capture is the one it always was.
        growing = os.environ.get("RBENCH_FAKE_GROW") == "1"
        return (presentmon.GrowingFakeCapture if growing else presentmon.FakeCapture)("", "", run_dir, process_name)
    if chosen == "direct":
        exe = presentmon_exe(cfg)
        if exe is None:
            return UnavailableCapture(run_dir, process_name, "PresentMon %s is not found: the installed rbench "
                                      "brings it; a source checkout names it as presentmon_exe in its settings"
                                      % presentmon.VERSION)
        return DirectCapture(exe, presentmon.PINNED_SHA256, run_dir, process_name)
    if chosen == "broker":
        if broker_exe() is None and (_session is None or not _session.alive()):
            return UnavailableCapture(run_dir, process_name, NEEDS)
        return BrokerCapture(run_dir, process_name)
    return UnavailableCapture(run_dir, process_name, why)


# ---------------------------------------------------------------- the app session's broker

def launch_broker(exe, args, owner_hwnd=None):
    """Start the broker elevated (the UAC prompt). Returns the process handle; tests replace this function."""
    return elevate.run_elevated(exe, args, owner_hwnd)


class BrokerSession:
    """The pipe to one running broker. Requests are answered in order; unrequested lines ("event") are kept."""

    def __init__(self, exe, launch=None):
        self.exe = exe
        self._launch = launch
        self.server = None
        self.channel = None
        self.handle = None
        self.pid = None
        self.hello = None
        self.events = []
        self._next_id = 1
        self._lock = threading.RLock()

    def open(self, owner_hwnd=None, timeout_s=120.0):
        server = pipe.Server()
        handle = None
        try:
            created = winutil.process_start_time(os.getpid())
            args = ["--pipe", server.name, "--parent", str(os.getpid()), "--parent-created", str(created)]
            handle = (self._launch or launch_broker)(self.exe, args, owner_hwnd)
            pid = elevate.process_id(handle)
            try:
                channel = server.accept(timeout_s, expected_pid=pid, watch=[handle])
            except pipe.Interrupted:
                code = elevate.wait_handle(handle, 0)
                raise BrokerError("the capture broker ended before it joined (exit code %s; its log is "
                                  "%%ProgramData%%\\rbench\\logs\\broker.log)" % code)
            except pipe.PeerRefused as error:
                raise BrokerError("another process joined the capture pipe and was refused (%s)" % error)
            except pipe.PipeTimeout:
                raise BrokerError("the capture broker did not join within %.0f s" % timeout_s)
            self.server, self.channel, self.handle, self.pid = server, channel, handle, pid
            hello = self.request("hello", timeout_s=HELLO_TIMEOUT_S)
            if not hello.get("ok"):
                raise BrokerError("the capture broker refused hello: %s" % hello.get("error"))
            self.hello = hello
            return dict(hello)
        except BaseException:
            self.channel = self.server = None
            server.close()
            if handle is not None:
                winutil.close_handle(handle)
            self.handle = None
            raise

    def alive(self):
        if self.channel is None or self.channel.closed or self.handle is None:
            return False
        return elevate.wait_handle(self.handle, 0) is None

    def request(self, command, timeout_s=REQUEST_TIMEOUT_S, **arguments):
        with self._lock:
            if self.channel is None or self.channel.closed:
                raise BrokerGone("the capture broker is not connected")
            request_id = self._next_id
            self._next_id += 1
            try:
                self.channel.send(dict(arguments, id=request_id, cmd=command), timeout_s=10.0)
                while True:
                    message = self.channel.recv(timeout_s=timeout_s)
                    if message is None:
                        self._drop()
                        raise BrokerGone("the capture broker closed the pipe")
                    if "event" in message:
                        self.events.append(message)
                        continue
                    if message.get("id") == request_id:
                        return message
            except pipe.PipeTimeout:
                raise BrokerError("the capture broker did not answer %s within %.0f s" % (command, timeout_s))
            except pipe.BadMessage as error:
                raise BrokerError("the capture broker sent a bad line: %s" % error)
            except pipe.PipeError as error:
                self._drain()
                raise BrokerGone("the pipe to the capture broker failed: %s" % error)

    def _drain(self):
        """Keep the events the broker wrote before it closed its end (a write to a pipe the broker has left
        fails, but what it sent can still be read), then close ours."""
        try:
            while self.channel is not None and not self.channel.closed:
                message = self.channel.recv(timeout_s=0.5)
                if message is None:
                    break
                if "event" in message:
                    self.events.append(message)
        except (pipe.PipeError, pipe.BadMessage):
            pass
        self._drop()

    def event_for(self, capture_id):
        for event in self.events:
            if event.get("event") == "ended_by_session" and event.get("capture_id") == capture_id:
                return event
        return None

    def _drop(self):
        if self.channel is not None:
            self.channel.close()

    def close(self, wait_s=5.0):
        try:
            if self.alive():
                self.request("bye", timeout_s=wait_s)
        except BrokerError:
            pass
        self._drop()
        if self.server is not None:
            self.server.close()
        if self.handle is not None:
            elevate.wait_handle(self.handle, wait_s)
            winutil.close_handle(self.handle)
            self.handle = None


_session = None
_session_lock = threading.Lock()
_owner_hwnd = None              # the last window a prompt was asked for (kept for a later start of the broker)


def _is_window(hwnd):
    try:
        user32 = ctypes.WinDLL("user32")
        user32.IsWindow.argtypes = [ctypes.c_void_p]
        return bool(hwnd) and bool(user32.IsWindow(ctypes.c_void_p(int(hwnd))))
    except (OSError, ValueError, TypeError):
        return False


def ensure_broker(owner_hwnd=None, timeout_s=120.0):
    """The hello answer of this app session's broker; starts it (one administrator prompt) when none runs.
    owner_hwnd: the app window the prompt belongs to; without one, the last window given here is used while it
    still exists (a broker that left after its idle time is started again by the next capture, which knows no
    window). Raises ElevationDeclined (the prompt was declined), BrokerError (not installed, did not start or
    join)."""
    global _session, _owner_hwnd
    with _session_lock:
        if owner_hwnd:
            _owner_hwnd = owner_hwnd
        elif _is_window(_owner_hwnd):
            owner_hwnd = _owner_hwnd
        if _session is not None and _session.alive():
            return dict(_session.hello)
        if _session is not None:
            _session.close(wait_s=0.5)
            _session = None
        exe = broker_exe()
        if exe is None:
            raise BrokerError(NEEDS)
        session = BrokerSession(exe)
        hello = session.open(owner_hwnd, timeout_s)
        _session = session
        return hello


def broker_running():
    return _session is not None and _session.alive()


def shutdown():
    """Say bye to the broker (it ends any capture the orderly way and exits). For the app's exit."""
    global _session
    with _session_lock:
        if _session is not None:
            _session.close()
            _session = None


# ---------------------------------------------------------------- status and clean-up

def _leftover_session():
    """True when a trace session of our name exists and no capture of this process runs, False when none,
    None when it cannot be told."""
    state = etw.session_state(presentmon.SESSION_NAME)["state"]
    if state == "none":
        return False
    if state in ("running", "running_no_access"):
        return not capturing()
    return None


def status(cfg):
    """{"backend", "ready", "detail", "presentmon": {"version", "sha256_ok", "signature"}, "leftover_session",
    "broker_running"} for the readiness list and Settings. Starts nothing and asks for nothing."""
    backend, why = choose_backend(cfg)
    result = {"backend": backend, "ready": False, "detail": why,
              "presentmon": {"version": presentmon.VERSION, "sha256_ok": None, "signature": "not checked"},
              "leftover_session": _leftover_session(), "broker_running": broker_running()}
    if backend == "fake":
        result.update(ready=True, presentmon={"version": presentmon.VERSION, "sha256_ok": None,
                                              "signature": "not used"})
        return result
    if backend == "none":
        result["detail"] = NEEDS
        return result
    if backend == "direct":
        exe = presentmon_exe(cfg)
        if exe is None:
            result["detail"] = "PresentMon %s is not found" % presentmon.VERSION
            return result
        described = presentmon.Tool(exe).describe()
        result["presentmon"] = {key: described[key] for key in ("version", "sha256_ok", "signature")}
        if not winutil.is_elevated():
            result["detail"] = "backend direct needs an elevated process; " + NEEDS
        elif not described["sha256_ok"] or described["signature"] != "valid":
            result["detail"] = "PresentMon failed its check: %s" % described["detail"]
        else:
            result.update(ready=True, detail="PresentMon runs in this elevated process")
        return result
    exe = broker_exe()
    if exe is None and not broker_running():
        result["detail"] = NEEDS
        return result
    root = install_root()
    described = presentmon.Tool(os.path.join(root, "tools", presentmon.EXE_NAME)).describe() if root else None
    if described is not None:
        result["presentmon"] = {key: described[key] for key in ("version", "sha256_ok", "signature")}
    if broker_running():
        hello = _session.hello or {}
        result["presentmon"] = dict(hello.get("presentmon") or result["presentmon"])
        ok = hello.get("elevated") and result["presentmon"].get("sha256_ok") and \
            result["presentmon"].get("signature") == "valid"
        result.update(ready=bool(ok), detail="the capture broker runs (process %s)" % _session.pid if ok else
                      "the capture broker runs but cannot capture: %s" % hello)
        return result
    if described is not None and (not described["sha256_ok"] or described["signature"] != "valid"):
        result["detail"] = "the installed PresentMon failed its check: %s" % described["detail"]
        return result
    result.update(ready=True, detail="the capture asks for administrator rights at the first measured run of "
                                     "this app session (one prompt)")
    return result


def cleanup_leftovers(cfg):
    """End a trace session or a PresentMon that a crashed capture left: {"backend", "ok", "found": {"processes",
    "session"}, "detail"}. Refused while a capture of this process runs. The broker backend starts the broker
    (an administrator prompt) when none runs."""
    backend, why = choose_backend(cfg)
    result = {"backend": backend, "ok": False, "found": {"processes": None, "session": None}, "detail": why}
    if capturing():
        result["detail"] = "a capture is running; nothing was touched"
        return result
    if backend == "fake":
        result.update(ok=True, found={"processes": 0, "session": False}, detail="fake mode: nothing to clean up")
        return result
    if backend == "none":
        result["detail"] = NEEDS
        return result
    if backend == "direct":
        exe = presentmon_exe(cfg)
        if exe is None or not winutil.is_elevated():
            result["detail"] = NEEDS if exe else "PresentMon %s is not found" % presentmon.VERSION
            return result
        try:
            found = presentmon.remove_leftovers(presentmon.Tool(exe), presentmon.SESSION_NAME)
        except CaptureError as error:
            result["detail"] = str(error)
            return result
        result.update(ok=True, found={"processes": found["processes"], "session": found["session"]},
                      detail="cleaned up" if found["processes"] or found["session"] else "nothing was left")
        return result
    try:
        ensure_broker()
        reply = _session.request("cleanup")
    except (BrokerError, ElevationDeclined) as error:
        result["detail"] = "%s: %s" % (type(error).__name__, error)
        return result
    if not reply.get("ok"):
        result["detail"] = reply.get("message") or reply.get("error")
        return result
    found = reply.get("found") or {}
    result.update(ok=True, found={"processes": found.get("processes"), "session": found.get("session")},
                  detail="cleaned up" if found.get("processes") or found.get("session") else "nothing was left")
    return result


def _hello_shape(broker_version, elevated, described):
    return {"broker": broker_version, "elevated": elevated,
            "presentmon": {key: (described or {}).get(key) for key in ("version", "sha256_ok", "signature")}}


def check_now(cfg, owner_hwnd=None, timeout_s=120.0):
    """What "Test now" of the setup wizard (step 4) and POST /api/capture/test run (design 3.13, 7.3.9): make sure
    frames can be captured now with the chosen backend, then clear what a crashed capture left.
    {"backend", "ok", "hello": {"broker", "elevated", "presentmon": {"version", "sha256_ok", "signature"}} or None,
     "cleanup": cleanup_leftovers' answer or None, "detail"}.
    - broker: starts this app session's broker (its one administrator prompt, owned by owner_hwnd) and gives its
      hello; a declined prompt raises ElevationDeclined (the API answers elevation_declined); a broker that does
      not start or join is ok false with the reason;
    - direct: the same hello from this process (its elevation, the PresentMon file's hash and signature; broker
      None); only the clean-up starts anything (PresentMon's own stop command for our session);
    - fake: ok, nothing is measured; none: ok false, "needs an elevated console or the installed rbench".
    Refused (ok false, nothing touched) while a capture of this process runs."""
    backend, why = choose_backend(cfg)
    result = {"backend": backend, "ok": False, "hello": None, "cleanup": None, "detail": why}
    if capturing():
        result["detail"] = "a capture is running; nothing was touched"
        return result
    if backend == "fake":
        result.update(ok=True, hello=_hello_shape(None, None, {"version": presentmon.VERSION, "sha256_ok": None,
                                                               "signature": "not used"}),
                      cleanup=cleanup_leftovers(cfg), detail="fake mode: synthetic frames, nothing is measured")
        return result
    if backend == "none":
        result["detail"] = NEEDS
        return result
    if backend == "direct":
        exe = presentmon_exe(cfg)
        if exe is None:
            result["detail"] = "PresentMon %s is not found" % presentmon.VERSION
            return result
        described = presentmon.Tool(exe).describe()
        hello = result["hello"] = _hello_shape(None, winutil.is_elevated(), described)
        if not hello["elevated"]:
            result["detail"] = "backend direct needs an elevated process; " + NEEDS
            return result
        if not described["sha256_ok"] or described["signature"] != "valid":
            result["detail"] = "PresentMon failed its check: %s" % described["detail"]
            return result
    else:
        try:
            answer = ensure_broker(owner_hwnd, timeout_s)
        except BrokerError as error:
            result["detail"] = "the capture broker could not be used: %s" % error
            return result
        hello = result["hello"] = _hello_shape(answer.get("broker"), answer.get("elevated"), answer.get("presentmon"))
        described = hello["presentmon"]
        if not hello["elevated"] or not described["sha256_ok"] or described["signature"] != "valid":
            result["detail"] = "the capture broker runs but cannot capture: elevated %s, PresentMon %s" % (
                hello["elevated"], (answer.get("presentmon") or {}).get("detail") or described)
            return result
    cleaned = result["cleanup"] = cleanup_leftovers(cfg)
    result["ok"] = bool(cleaned["ok"])
    result["detail"] = ("PresentMon %s can capture (backend %s, hash and signature ok); clean-up: %s"
                        % (presentmon.VERSION, backend, cleaned["detail"]) if cleaned["ok"]
                        else "PresentMon %s passed its check, but the clean-up failed: %s"
                        % (presentmon.VERSION, cleaned["detail"]))
    return result
