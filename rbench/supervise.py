# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Supervision of one runner through its flight.

The supervisor follows three files as they grow: the runner's log (liveness
and progress), the hook's log (is the hook up) and the plugin's event file
scenario.jsonl (the flight itself). It presses the buttons nobody is there to
press, enforces a deadline for every step, and returns an Outcome. It starts
and ends nothing itself except through stop_runner, which closes the runner
the polite way and ends it by force only when that fails.

A scenario that waits writes nothing, so every step has its own timeout. The one before the world counts again
from every sign in the runner's log that it gets on with its shaders: a first start makes tens of thousands of them,
and one that does so is not ended before Timing.startup_longest_s.
Passes that wrote finish/flyover before a failure stay valid.

What differs between the providers is asked, never tested by name. The provider's row in runners.PROVIDER_TRAITS
says whether accepts are pressed and the camera is nudged, and how the first phase is worded. The watch that
providers.start_watch makes for the provider says when that phase is over, when it has lasted too long, and in
which words it failed. For a flight that VIrage's flight file starts as a new game there is no hook's log: the
watch reads the proxy's log and the file's mark in the run folder, and it is handed every line of the runner's
log as the supervisor reads it, because the file prints there what it does to the game.

Besides its lines, the supervisor sends typed events (events.py, design 7.3.4) through `emit` (by default the
event() of the Progress it logs to): runner_log for the runner's marker lines, loading while the game is not in
the world yet, world_reached at the anchor, and pass for every phase of every pass (started, teleport, warm-up,
flight, quarter, half, three_quarters, finished, and failed when the run ends inside a pass).
"""
import json
import os
import re
import time
from dataclasses import dataclass, field, replace

from . import providers, runners, winutil

# The events of one pass, in order. The setup event is "teleport", or "spawn"
# when the player already stands at the zone's start (a zone flown twice in a row).
PASS_EVENTS = (
    ("pass", None),
    ("setup", ("teleport", "spawn")),
    ("phase", ("warmup",)),
    ("phase", ("flight",)),
    ("checkpoint", ("quarter",)),
    ("checkpoint", ("half",)),
    ("checkpoint", ("three_quarters",)),
    ("finish", ("flyover",)),
)
_FLIGHT_STEP = 3
_FINISH_STEP = 7
_BEING_MADE = re.compile(r"\((\d+) being made\)")
# A practice runner's first line: a new Python process needs this long on a busy PC, whatever the practice speed.
# A real run's wait is not touched (its minute is far above it).
FIRST_LINE_FLOOR_S = 5.0
# With this many shaders or more still to be made, a report of fewer than ever before is a runner that gets on. A game
# that only waits at a screen makes some now and then, and a number that goes up and down must not keep it waiting.
SHADERS_AT_WORK = 100
SHADERS_NEW_WAVE = 1000             # so many more than the fewest: the runner has found more to make, counted anew
# The pass event phase of each step of PASS_EVENTS (design 7.3.4).
PASS_PHASES = ("started", "teleport", "warm-up", "flight", "quarter", "half", "three_quarters", "finished")


@dataclass(frozen=True)
class Timing:
    """Every wait of the supervisor, in seconds."""
    poll_s: float = 0.05
    hook_timeout_s: float = 180.0
    changed_timeout_s: float = 120.0      # a start as a new game: from the runner's line that the game is mapped, or
                                          # from the flight file being in the runner when that is later, to the
                                          # file's word that it changed the game
    hook_poll_s: float = 0.25
    startup_timeout_s: float = 300.0      # process start, or the shaders' last progress, to the anchor event; per
                                          # runner
    startup_longest_s: float = float(runners.STARTUP_LONGEST_S)     # process start to the anchor event in any case
    accept_first_s: float = 15.0
    accept_every_s: float = 5.0
    nudge_every_s: float = 25.0
    pass_transition_s: float = 90.0       # end of one flight (or the anchor) to the next phase/flight
    flight_margin_s: float = 15.0         # a flight may last its seconds plus this
    session_finish_s: float = 30.0        # last finish/flyover to finish/session
    wait_note_s: float = 30.0             # a progress line while the game is not in the world yet
    stall_s: float = 60.0                 # no new bytes in runner.log
    process_scan_s: float = 1.0
    window_scan_s: float = 0.5
    front_retry_s: float = 1.0            # asking for the front again while the window is not there
    recording_look_s: float = 4.0         # from the world (or the last attempt) to a look whether frames arrive
    recording_still_s: float = 20.0       # a flight without one recorded frame for so long is lost
    settle_s: float = 2.0                 # after the last event, before the close
    close_wait_s: float = 20.0
    kill_wait_s: float = 5.0
    speed: float = 1.0                    # the fake runner's speed factor; 1 for a real run

    @classmethod
    def for_runner(cls, startup_timeout_s, speed=1.0, longest_s=runners.STARTUP_LONGEST_S):
        timing = cls(startup_timeout_s=float(startup_timeout_s), startup_longest_s=float(longest_s))
        return timing.scaled(speed) if speed and speed != 1.0 else timing

    def scaled(self, speed):
        """The same waits for a fake runner that divides every duration by speed.
        Waits that depend on this PC and not on the flight keep a floor."""
        s = float(speed)
        return replace(
            self, speed=s,
            hook_timeout_s=max(3.0, self.hook_timeout_s / s), hook_poll_s=min(self.hook_poll_s, 0.05),
            changed_timeout_s=max(2.0, self.changed_timeout_s / s),
            startup_timeout_s=self.startup_timeout_s / s, startup_longest_s=self.startup_longest_s / s,
            accept_first_s=self.accept_first_s / s, accept_every_s=self.accept_every_s / s,
            nudge_every_s=self.nudge_every_s / s, pass_transition_s=self.pass_transition_s / s,
            flight_margin_s=self.flight_margin_s / s, session_finish_s=self.session_finish_s / s,
            stall_s=self.stall_s / s, process_scan_s=max(0.1, self.process_scan_s / s),
            window_scan_s=max(0.05, self.window_scan_s / s), settle_s=self.settle_s / s,
            close_wait_s=max(3.0, self.close_wait_s / s), poll_s=min(self.poll_s, 0.02),
            wait_note_s=self.wait_note_s / s)

    def flight_limit_s(self, seconds):
        return seconds / self.speed + self.flight_margin_s


@dataclass
class Outcome:
    """How the supervision ended. code None means finish/session was seen (or
    every pass finished and only the session's last line is missing)."""
    code: str = None
    detail: str = ""
    aborted: bool = False
    finished_passes: list = field(default_factory=list)
    events: int = 0
    flags: list = field(default_factory=list)
    in_front_instead: list = field(default_factory=list)    # what had the front in the game's place, each once
    timeline: dict = field(default_factory=dict)
    exit_code: int = None
    hwnd: int = None


class Tail:
    """Reads what was appended to a file since the last call."""

    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.partial = b""

    def read_new(self):
        try:
            with open(self.path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                if size < self.offset:          # truncated or replaced: start again
                    self.offset = 0
                    self.partial = b""
                if size == self.offset:
                    return b""
                handle.seek(self.offset)
                data = handle.read(size - self.offset)
        except OSError:
            return b""
        self.offset += len(data)
        return data

    def lines(self):
        """Complete new lines as bytes; a line still being written waits for its end."""
        data = self.partial + self.read_new()
        if not data:
            return []
        parts = data.split(b"\n")
        self.partial = parts.pop()
        return [part.rstrip(b"\r") for part in parts]


def pass_label(entry):
    return "pass %d zone %d %s" % (entry["pass"], entry["zone"], entry["name"])


class Supervisor:
    """One supervision. Create it right after the runner was started, then call run()."""

    def __init__(self, proc, run_dir, passes, provider, hook_log, input_device, timing, log,
                 foreign_names=(), build_names=(), should_abort=None, bring_to_front=True, emit=None,
                 foreign_folder=None, frame_file_bytes=None, on_flight=None, flight_file=None, on_line=None):
        self.proc = proc
        self.on_flight = on_flight                      # on_flight(pass entry, start ticks, window), or None
        self.on_line = on_line                          # on_line(text): every line of the runner's log, or None
        self.frame_file_bytes = frame_file_bytes        # the capture's look at its file's size, or None
        self.flight_started_bytes = None
        self.next_recording_look = None     # before the first flight: do frames arrive at all?
        self.recording_help = [("put above the other windows", winutil.raise_window),
                               ("minimised and shown again", winutil.show_window_again)]
        self.recording_helped = None        # the last of them that was tried
        self.flight_look = None             # in a flight: the moment by which its first frames must be in the file
        self.asking_since = None            # when the window was first asked to the front, while it is not there
        self.next_ask = 0.0
        # Only a foreign process whose exe lies in this folder counts (fake mode: the work folder, so that the
        # stand-in of one test run never ends the run of another beside it).
        self.foreign_folder = foreign_folder
        self.emit_to = emit if emit is not None else getattr(log, "event", None)
        self.passes = list(passes)
        self.provider = provider
        self.traits = runners.traits(provider)
        self.hook_log = hook_log
        # flight_file: run.json hook_pack.flight_file of a run flown by VIrage's flight file (it names the version
        # whose start-up texts the watch looks for), else None.
        self.watch = providers.start_watch(provider, run_dir, hook_log, flight_file)
        self.mapped_at = None               # when the runner's line that the game's image is mapped was read
        self.input = input_device
        self.timing = timing
        self.log = log
        self.foreign_names = tuple(name.lower() for name in foreign_names)
        self.build_names = tuple(name.lower() for name in build_names)
        self.should_abort = should_abort
        self.bring_to_front = bring_to_front
        self.runner_tail = Tail(os.path.join(run_dir, "runner.log"))
        self.event_tail = Tail(os.path.join(run_dir, "scenario.jsonl"))
        self.outcome = Outcome(timeline={"hook_ready": 0, "first_event": 0, "finished": 0})
        self.started = time.perf_counter()
        self.last_log_bytes = self.started
        self.runner_spoke = False           # whether runner.log has got its first bytes
        self.phase = "hook"                 # hook -> world -> passes -> session -> done
        self.pass_index = 0
        self.step = 0
        self.flight_started_qpc = 0
        self.deadline = None                # (moment, failure text)
        # None: this provider's start has no screen to accept.
        self.next_accept = self.started + timing.accept_first_s if self.traits.presses_accept else None
        self.next_nudge = None
        self.next_hook_poll = self.started
        self.next_scan = self.started + timing.process_scan_s
        self.next_window_scan = self.started
        self.hwnd = None
        self.shown_markers = set()
        self.known_builds = set()
        self.log_partial = b""
        self.being_made = None              # the runner's latest "(N being made)": shaders it still has to make
        self.fewest_left = 0                # the fewest it reported, since it last found many more
        self.progress_at = self.started     # when its log last showed that it got on with them
        self.next_wait_note = self.started + timing.wait_note_s

    # ------------------------------------------------------------ the loop

    def run(self):
        timing = self.timing
        while True:
            now = time.perf_counter()
            result = (self._check_abort() or self._follow_runner_log(now) or self._follow_events(now)
                      or self._check_process() or self._check_stall(now) or self._scan_processes(now)
                      or self._step_phase(now))
            if result:
                result.hwnd = self.hwnd
                if result.code is not None and self.phase == "passes" and self.pass_index < len(self.passes):
                    self._pass_event(self.passes[self.pass_index], "failed")
                return result
            self._look_for_window(now)
            time.sleep(timing.poll_s)

    def _emit(self, type, **data):
        if self.emit_to is None:
            return
        try:
            self.emit_to(type, **data)
        except Exception:                               # a listener's failure is not the run's
            pass

    def _pass_event(self, entry, phase, flight_s=None):
        self._emit("pass", **{"pass": entry["pass"], "zone": entry["zone"], "name": entry["name"], "phase": phase,
                              "planned_s": entry["seconds"], "flight_s": flight_s,
                              "measured": bool(entry.get("measured", True))})

    def _end(self, code, detail, aborted=False):
        self._stop_asking("the end of the run")
        self.outcome.code = code
        self.outcome.detail = detail
        self.outcome.aborted = aborted
        return self.outcome

    def _check_abort(self):
        reason = self.should_abort() if self.should_abort else None
        if reason:
            return self._end(reason[0], reason[1], aborted=True)
        return None

    # ------------------------------------------------------------ runner.log

    def _follow_runner_log(self, now):
        data = self.runner_tail.read_new()
        if not data:
            return None
        self.last_log_bytes = now
        self.runner_spoke = True
        parts = (self.log_partial + data).split(b"\n")
        self.log_partial = parts.pop()
        heard = False
        for raw in parts:
            line = runners.strip_ansi(raw.decode("utf-8", "replace")).strip()
            if self.mapped_at is None and runners.MAPPED_MARKER in line:
                self.mapped_at = now
            # Every line passes here once, so the watch never reads the log a second time.
            heard = bool(self.watch.line(line)) or heard
            made = _BEING_MADE.search(line)
            if made:
                left = self.being_made = int(made.group(1))
                if left >= self.fewest_left + SHADERS_NEW_WAVE:
                    self.fewest_left = left
                elif left < self.fewest_left:
                    if self.fewest_left >= SHADERS_AT_WORK:
                        self.progress_at = now
                    self.fewest_left = left
            if self.on_line is not None:
                try:
                    self.on_line(line)
                except Exception:                       # an extra must not end a flight, and is not asked again
                    self.on_line = None
            found = runners.progress_marker(line)
            if found is None:
                continue
            index, text, repeat = found
            if runners.LOG_MARKERS[index][0] in runners.SHADERS_MADE and index not in self.shown_markers:
                self.being_made, self.fewest_left, self.progress_at = 0, 0, now
            if repeat or index not in self.shown_markers:
                self.shown_markers.add(index)
                self.log("runner: %s%s" % (text, (" | " + line[:160]) if text.startswith("WARNING") else ""))
                self._emit("runner_log", text=text, level="warning" if text.startswith("WARNING") else "info",
                           line=line[:160])
        self._tell_notes()
        # The watch heard in these lines that its phase is over, or that the run is: it is asked now and not at
        # the next look, so that the events of this round never meet a phase the log has already ended.
        return self._look_at_the_start() if heard else None

    def _tell_notes(self):
        for text in self.watch.notes():
            self.log(text)

    def _check_stall(self, now):
        limit, said = self.timing.stall_s, self.timing.stall_s * self.timing.speed
        if not self.runner_spoke and self.timing.speed != 1.0 and limit < FIRST_LINE_FLOOR_S:
            # A practice runner's waits are divided by its speed, but until its first line it is a process that
            # starts, and how long that takes is this PC's affair and not the flight's (Timing.scaled).
            limit = said = FIRST_LINE_FLOOR_S
        if now - self.last_log_bytes > limit:
            return self._stalled(said)
        return None

    def _stalled(self, seconds):
        """The end of a run whose runner says nothing any more. At its first start that is most often a box of its own
        that waits for an answer: a flight gives none, and rbench presses nothing in it."""
        text, starting = "no new line in runner.log for %.0f s" % seconds, self.phase in ("hook", "world")
        try:
            title = winutil.open_box(self.proc.pid)
        except Exception:                               # a look that fails must not take the reason's place
            title = None
        if title is not None:
            self.log("the runner has a box of its own open: \"%s\"" % title)
            text += ", and the runner has a box of its own open (its title is in the run's log)"
        elif starting:
            text += ". At a runner's first start this is most often a box of its own that waits for an answer"
        if starting:
            text += (". On the Runners tab, open More on this runner's card, press \"Play once\", answer the box there "
                     "and quit the game. Then fly again")
        return self._end("runner_stalled", text)

    # ------------------------------------------------------------ processes

    def _check_process(self):
        code = self.proc.poll()
        if code is None:
            return None
        # Lines the plugin wrote just before the end still count.
        result = self._follow_events(time.perf_counter())
        if result:
            return result
        self.outcome.exit_code = code
        where = self._where()
        return self._end("runner_exited", "the runner ended by itself with exit code %d%s" % (
            code, (" " + where) if where else ""))

    def _scan_processes(self, now):
        if now < self.next_scan or not (self.foreign_names or self.build_names):
            return None
        self.next_scan = now + self.timing.process_scan_s
        try:
            processes = winutil.list_processes()
        except OSError:
            return None
        ours = {self.proc.pid}
        for process in processes:
            name = process["name"].lower()
            if process["pid"] in ours or process["ppid"] in ours:
                continue
            if name in self.foreign_names and (self.foreign_folder is None or winutil.path_is_under(
                    winutil.process_image(process["pid"]), self.foreign_folder)):
                return self._end("foreign_process", "%s (process %d) appeared: someone started a game" % (
                    process["name"], process["pid"]), aborted=True)
            if name in self.build_names and process["pid"] not in self.known_builds:
                if not self.known_builds:
                    self.log("WARNING a build is running beside the benchmark: %s (process %d)" % (
                        process["name"], process["pid"]))
                    self.outcome.flags.append("build_during_run")
                self.known_builds.add(process["pid"])
        return None

    def _look_for_window(self, now):
        if self.hwnd is not None:
            if self.asking_since is not None and now >= self.next_ask:
                self.next_ask = now + self.timing.front_retry_s
                if winutil.is_foreground(self.hwnd) or winutil.set_foreground(self.hwnd)[1]:
                    self.log("the runner's window came to the front %.1f s after it was first asked"
                             % (now - self.asking_since))
                    self.asking_since = None
            return
        if now < self.next_window_scan:
            return
        self.next_window_scan = now + self.timing.window_scan_s
        hwnd = winutil.find_main_window(self.proc.pid)
        if hwnd is None:
            return
        self.hwnd = hwnd
        if not self.bring_to_front:
            self.log("runner window found (not brought to the front in a fake run)")
            return
        accepted, front = winutil.set_foreground(hwnd)
        if front:
            self.log("runner window found and brought to the front")
        else:
            # Windows often needs longer than one look, above all while the game still loads.
            self.log("runner window found, not in front yet (call %s): asking again until the first flight starts"
                     % ("accepted" if accepted else "refused"))
            self.asking_since = now
            self.next_ask = now + self.timing.front_retry_s

    def _ask_again(self, now):
        """The game is in the world, and its first flight begins in some seconds. A window that had come to the front
        and has lost it since is asked for once more until then, because rbench stopped looking when it came. Not
        earlier: a start can take many minutes, in which the user may be at work in another program."""
        if not self.bring_to_front or self.hwnd is None or self.asking_since is not None \
                or winutil.is_foreground(self.hwnd):
            return
        self.log("the runner's window has lost the front since it came there: asking again until the first flight "
                 "starts; in front: %s" % self._in_front()[0])
        self.asking_since = self.next_ask = now

    def _in_front(self):
        """What has the front in the game's place (winutil.who_is_in_front). The log names a program; run.json, which
        the checks read, only says that it was one: a run's checks may be passed on."""
        try:
            return winutil.who_is_in_front(self.hwnd)
        except Exception as error:              # a look at other programs' windows must not end a flight
            return "not known (%s)" % type(error).__name__, False

    def _not_in_front(self, text):
        """The warning that the game is not in front, with what is."""
        words, program = self._in_front()
        self.log("WARNING %s; in front: %s" % (text, words))
        words = "another program (harness.log names it)" if program else words
        if words not in self.outcome.in_front_instead:
            self.outcome.in_front_instead.append(words)

    def _window_state(self):
        state = winutil.window_state(self.hwnd)
        return state if winutil.is_foreground(self.hwnd) else "%s; in front: %s" % (state, self._in_front()[0])

    def _stop_asking(self, when):
        """The first flight starts (or the run ends): a window that is still not in front is recorded, and from here
        on the flight's own looks (_check_foreground) say how it is."""
        if self.asking_since is None:
            return
        self.asking_since = None
        if not winutil.is_foreground(self.hwnd):
            self._not_in_front("Windows did not bring the runner's window to the front before %s; a game that is not "
                               "in front presents differently" % when)
            self.outcome.flags.append("not_foreground")

    def _check_foreground(self, label, look_inside=False):
        """Whether the game is in front and nothing lies over it. look_inside: also at see-through windows, which takes
        a moment and is for the end of a flight only."""
        if not self.bring_to_front or self.hwnd is None:
            return
        if not winutil.is_foreground(self.hwnd):
            self._not_in_front("%s: the runner's window is not the foreground window" % label)
            if "lost_foreground" not in self.outcome.flags:
                self.outcome.flags.append("lost_foreground")
        try:
            over = winutil.covering(self.hwnd, look_inside)
        except Exception as error:              # a look at other programs' windows must not end a flight
            self.log("WARNING %s: %s: %s" % (label, type(error).__name__, error))
            return
        if over:
            self.log("WARNING %s: a window of another program lies over the game: %s" % (label, ", ".join(over)))
            if "window_over_game" not in self.outcome.flags:
                self.outcome.flags.append("window_over_game")

    def _frame_file_size(self):
        try:
            return self.frame_file_bytes() if self.frame_file_bytes else None
        except Exception:
            return None

    def _watch_recording(self, now):
        """In the world the game shows frames all the time. When none has reached the recorder by then, Windows is not
        putting the window's picture on the screen: the run would be lost, so its window is put right, one way after
        the other, before the first flight. A flight whose first seconds bring nothing ends the run: the rest of the
        route would be flown for nothing."""
        if self.next_recording_look is not None and now >= self.next_recording_look:
            self.next_recording_look = None
            size = self._frame_file_size()
            if size:
                if self.recording_helped:
                    self.log("frames are recorded since the runner's window was %s" % self.recording_helped)
                    self.outcome.flags.append("window_put_right")
            elif size == 0:
                self.log("WARNING no frame has been recorded yet; the runner's window: %s" % self._window_state())
                if self.recording_help and self.flight_look is None and self.hwnd is not None:
                    self.recording_helped, action = self.recording_help.pop(0)
                    self.log("the runner's window is %s" % self.recording_helped)
                    try:
                        action(self.hwnd)
                    except Exception as error:
                        self.log("WARNING that failed: %s: %s" % (type(error).__name__, error))
                    self.next_recording_look = now + self.timing.recording_look_s
        if self.flight_look is not None and now >= self.flight_look:
            self.flight_look = None
            size = self._frame_file_size()
            if size is not None and size == self.flight_started_bytes:
                self.log("the runner's window: %s" % self._window_state())
                return self._end("nothing_recorded", "%s: not one frame was recorded in the first %.0f s of the "
                                 "flight, so the run was stopped early. Windows did not put the game's picture on the "
                                 "screen; run again, and leave the game alone while it starts" % (
                                     pass_label(self.passes[self.pass_index]), self.timing.recording_still_s))
        return None

    # ------------------------------------------------------------ events

    def _where(self):
        if self.phase == "hook":
            return self.traits.hook_words.before
        if self.phase == "world":
            return "before the game reached the world"
        if self.phase == "passes" and self.pass_index < len(self.passes):
            return "in %s" % pass_label(self.passes[self.pass_index])
        return ""

    def _follow_events(self, now):
        for raw in self.event_tail.lines():
            if not raw.strip():
                continue
            try:
                event = json.loads(raw.decode("utf-8", "replace"))
                kind, name = str(event["event"]), str(event["name"])
            except (ValueError, KeyError, TypeError):
                self.log("WARNING unreadable line in scenario.jsonl: %r" % raw[:80])
                continue
            self.outcome.events += 1
            ticks = event.get("qpc_ticks") if isinstance(event.get("qpc_ticks"), int) else winutil.qpc()
            if self.outcome.events == 1:
                self.outcome.timeline["first_event"] = ticks
                if self.traits.nudges_camera:
                    self.next_nudge = now + self.timing.nudge_every_s
            result = self._on_event(kind, name, ticks, now)
            if result:
                return result
        return None

    def _mismatch(self, kind, name, expected):
        return self._end("scenario_mismatch", "expected %s, got %s/%s" % (expected, kind, name))

    def _on_event(self, kind, name, ticks, now):
        timing = self.timing
        if kind == "error":
            where = self._where()
            sentence = self.watch.error_sentence(name)
            return self._end("scenario_error", "%s%s%s" % (name, (" " + where) if where else "",
                                                           (": " + sentence) if sentence else ""))
        if kind == "wait":
            self.log("plugin waits: %s" % name)
            return None
        if self.phase in ("hook", "world"):
            if (kind, name) != ("anchor", "player"):
                return self._mismatch(kind, name, "anchor/player")
            if self.phase == "hook":
                # The plugin runs, so the hook is up, whatever its log says.
                self.outcome.timeline["hook_ready"] = winutil.qpc()
            self.phase = "passes"
            if self.bring_to_front and self.frame_file_bytes:
                self.next_recording_look = now + self.timing.recording_look_s
            self.deadline = (now + timing.pass_transition_s,
                             "%s: no phase/flight within %.0f s of the anchor" % (
                                 pass_label(self.passes[0]), timing.pass_transition_s * timing.speed))
            self.log("plugin anchored: the game is in the world%s" % (
                " (%d accept(s) sent)" % getattr(self.input, "accepts", 0) if self.traits.presses_accept else ""))
            self._emit("world_reached", seconds=round((now - self.started) * timing.speed, 1), accepts=self._accepts())
            self._ask_again(now)
            return None
        if self.phase == "session":
            if (kind, name) != ("finish", "session"):
                return self._mismatch(kind, name, "finish/session")
            self.outcome.timeline["finished"] = ticks
            self.phase = "done"
            self.log("session finished")
            return self._end(None, "")
        if self.phase != "passes":
            return self._mismatch(kind, name, "nothing more")
        entry = self.passes[self.pass_index]
        label = pass_label(entry)
        want_kind, want_names = PASS_EVENTS[self.step]
        if want_names is None:
            want_names = (str(entry["pass"]),)
        if kind != want_kind or name not in want_names:
            return self._mismatch(kind, name, "%s/%s for %s" % (want_kind, "|".join(want_names), label))
        if self.step != _FINISH_STEP:
            # The setup step is "teleport" whether the player was moved or already stood there ("spawn").
            self._pass_event(entry, PASS_PHASES[self.step])
        if self.step == 0:
            self.log("%s: started%s" % (label, "" if entry["measured"] else " (warm lap, not measured)"))
        elif self.step == 1:
            self.log("%s: %s" % (label, "teleport" if name == "teleport" else "already at the start"))
        elif self.step == 2:
            self.log("%s: warm-up" % label)
        elif self.step == _FLIGHT_STEP:
            self.flight_started_qpc = ticks
            self.deadline = (now + timing.flight_limit_s(entry["seconds"]),
                             "%s: the flight did not finish within %d s" % (
                                 label, entry["seconds"] + round(timing.flight_margin_s * timing.speed)))
            self.log("%s: flight started" % label)
            self.flight_started_bytes = self._frame_file_size()
            if self.bring_to_front and self.flight_started_bytes is not None:
                self.flight_look = now + timing.recording_still_s
            self._stop_asking("the first flight")
            if self.pass_index == 0 and self.bring_to_front and self.hwnd is not None:
                self.log("the runner's window: %s" % self._window_state())
            self._check_foreground(label + " flight start")
            if self.on_flight is not None:
                try:
                    self.on_flight(entry, ticks, self.hwnd)
                except Exception as error:              # an extra must not end a flight
                    self.log("WARNING %s: %s: %s" % (label, type(error).__name__, error))
        elif self.step == _FINISH_STEP:
            seconds = (ticks - self.flight_started_qpc) / float(winutil.qpc_hz()) if self.flight_started_qpc else 0
            self.log("%s: flight finished (%.2f s)" % (label, seconds))
            self.flight_look = None
            size = self._frame_file_size()
            if size is not None and self.flight_started_bytes is not None:
                self.log("%s: the frame file grew by %d bytes" % (label, size - self.flight_started_bytes))
            self._pass_event(entry, "finished", round(seconds, 3))
            self._check_foreground(label + " flight end", look_inside=True)
            self.outcome.finished_passes.append(entry["pass"])
            self.pass_index += 1
            self.step = 0
            if self.pass_index >= len(self.passes):
                self.phase = "session"
                self.deadline = (now + timing.session_finish_s, None)
            else:
                self.deadline = (now + timing.pass_transition_s,
                                 "%s: no phase/flight within %.0f s of the previous flight's end" % (
                                     pass_label(self.passes[self.pass_index]),
                                     timing.pass_transition_s * timing.speed))
            return None
        else:
            self.log("%s: %s" % (label, name.replace("_", " ")))
        self.step += 1
        return None

    # ------------------------------------------------------------ phases

    def _accepts(self):
        """The accept presses so far for the events: None when the device does not count them, and for a provider
        whose start has nothing to accept (a 0 there would be shown as a count)."""
        return getattr(self.input, "accepts", None) if self.traits.presses_accept else None

    def _start_limit_s(self):
        """When a game that is not in the world is given up, in seconds since the start."""
        return min(self.progress_at - self.started + self.timing.startup_timeout_s, self.timing.startup_longest_s)

    def _late_start(self, limit):
        """The end of a run whose game did not reach the world within `limit`, in words for the person who started it.
        They stand behind "the game did not reach the open world in time" (report.FAILURE_WORDS). The last lines of
        the log that says how far the flight code is go into the run's own log."""
        self.log(self.watch.start_log())
        timing = self.timing

        def minutes(seconds):
            return "%d minutes" % round(seconds * timing.speed / 60.0)
        left = "{:,}".format(self.being_made or 0)
        at_work, longest = (self.being_made or 0) >= SHADERS_AT_WORK, limit >= timing.startup_longest_s
        if not at_work and longest:         # it made shaders until less than startup_timeout_s ago
            text = ("the runner has made its shaders, but the game was not in the world after %s. It keeps them, so "
                    "run again: the next start is quicker. If it stops there again, the game's window shows where"
                    % minutes(limit))
        elif not at_work:
            text = ("rbench waited %s. Run again and look at the game's window: it shows where the start stops"
                    % minutes(limit))
        elif not longest:
            text = ("the runner was making its shaders and got no further for %s, with %s left. Run again. If it "
                    "stops there again, try another version of this runner" % (minutes(timing.startup_timeout_s), left))
        else:
            text = ("after %s the runner was still making its shaders, with %s left. It keeps those it has made, so "
                    "run again: the next start has fewer to make" % (minutes(limit), left))
        return self._end("startup_timeout", text)

    def _look_at_the_start(self):
        """Ask the watch how far the flight code is. Returns the run's end when the watch says it failed."""
        state, code, detail = self.watch.look()
        self._tell_notes()
        if state == "failed":
            return self._end(code, detail)
        if state == "ready" and self.phase == "hook":
            self.outcome.timeline["hook_ready"] = winutil.qpc()
            self.phase = "world"
            self.log(self.traits.hook_words.ready)
        return None

    def _step_phase(self, now):
        timing = self.timing
        elapsed = now - self.started
        if self.phase == "passes":
            lost = self._watch_recording(now)
            if lost:
                return lost
        if self.phase == "hook":
            if now >= self.next_hook_poll:
                self.next_hook_poll = now + timing.hook_poll_s
                failed = self._look_at_the_start()
                if failed:
                    return failed
            if self.phase == "hook":
                late = self.watch.overdue(elapsed, None if self.mapped_at is None else now - self.mapped_at, timing)
                if late:
                    self._tell_notes()
                    return self._end(*late)
                # A start that can stay in this phase for minutes says now and then what it waits for. The watch
                # of a hook's log has no such line, so that phase is told as it always was.
                note = self.watch.wait_note()
                if note and now >= self.next_wait_note:
                    self.next_wait_note = now + timing.wait_note_s
                    self.log("%s: %.0f s since the start" % (note, elapsed * timing.speed))
        elif now >= self.next_hook_poll and self.phase != "done":
            # A hook that gives up later (a faulted plugin under VISE, for example)
            # says so in its log; the event file would only stop growing.
            self.next_hook_poll = now + 8 * timing.hook_poll_s
            failed = self._look_at_the_start()
            if failed:
                return failed
        if self.phase == "world":
            limit = self._start_limit_s()
            if self.next_accept is not None and now >= self.next_accept:
                self.input.accept()
                self.next_accept = max(self.next_accept + timing.accept_every_s, now)
            if now >= self.next_wait_note:
                self.next_wait_note = now + timing.wait_note_s
                self._emit("loading", seconds=round(elapsed * timing.speed, 1),
                           deadline_s=round(limit * timing.speed),
                           accepts=self._accepts(), pipelines=self.being_made)
                # A start that presses nothing has no count to tell: not "0", and not "scripted".
                pressed = ", %s accept(s) sent" % getattr(self.input, "accepts", "scripted") \
                    if self.traits.presses_accept else ""
                self.log("waiting for the game to reach the world: %.0f s since the start, deadline %.0f s%s%s" % (
                    elapsed * timing.speed, limit * timing.speed, pressed,
                    "; the runner is still making its shaders, {:,} left".format(self.being_made)
                    if (self.being_made or 0) >= SHADERS_AT_WORK else ""))
            if elapsed > limit:
                return self._late_start(limit)
        if self.next_nudge is not None and now >= self.next_nudge and self.phase in ("world", "passes", "session"):
            self.input.nudge()
            self.next_nudge = max(self.next_nudge + timing.nudge_every_s, now)
        if self.deadline is not None and now > self.deadline[0] and self.phase in ("passes", "session"):
            if self.phase == "session":
                # Every pass finished; only the session's last line never came.
                self.log("WARNING no finish/session event after the last flight")
                self.outcome.flags.append("session_finish_missing")
                return self._end(None, "")
            return self._end("scenario_timeout", self.deadline[1])
        return None


def _close_target(proc, hwnd):
    """The window to send the close to: the one found during the run when it
    still exists, else the process's main window found again."""
    if hwnd is not None and winutil.is_window(hwnd):
        return hwnd
    return winutil.find_main_window(proc.pid)


def stop_runner(proc, hwnd, timing, log, settle=True, hurry=None):
    """End the runner: wait a moment after the last event, post the one close
    message all three runners take (WM_SYSCOMMAND / SC_CLOSE, to the main
    window found by process id), wait for the process to end, and end it by
    force only if it does not. hurry() true cuts the waits short.

    Returns {"how": "already" | "closed" | "killed", "exit_code": code or None}."""
    hurry = hurry or (lambda: False)
    if proc.poll() is not None:
        return {"how": "already", "exit_code": proc.poll()}
    if settle:
        end = time.perf_counter() + timing.settle_s
        while time.perf_counter() < end and proc.poll() is None and not hurry():
            time.sleep(0.02)
    if proc.poll() is not None:
        return {"how": "already", "exit_code": proc.poll()}
    target = _close_target(proc, hwnd)
    posted = target is not None and winutil.post_close(target)
    if not posted and target is not None:
        # The window may have been replaced since it was found (a mode switch).
        target = winutil.find_main_window(proc.pid)
        posted = target is not None and winutil.post_close(target)
    if posted:
        log("close message posted to the runner's window")
        end = time.perf_counter() + (min(timing.close_wait_s, 1.5) if hurry() else timing.close_wait_s)
        while time.perf_counter() < end and proc.poll() is None:
            if hurry() and end - time.perf_counter() > 1.5:
                end = time.perf_counter() + 1.5
            time.sleep(0.02)
        if proc.poll() is not None:
            log("runner ended with exit code %d" % proc.poll())
            return {"how": "closed", "exit_code": proc.poll()}
        log("WARNING the runner did not end within %.0f s of the close message" % timing.close_wait_s)
    else:
        log("WARNING the runner has no window to close")
    try:
        proc.kill()
    except OSError:
        pass
    end = time.perf_counter() + timing.kill_wait_s
    while time.perf_counter() < end and proc.poll() is None:
        time.sleep(0.02)
    if proc.poll() is None:
        log("WARNING the runner could NOT be ended (process %d)" % proc.pid)
    else:
        log("runner ended by force")
    return {"how": "killed", "exit_code": proc.poll()}
