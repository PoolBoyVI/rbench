# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What is known while a run flies: the feed of the Advanced tab's live view (GET /api/advanced/live).

A Feed belongs to one run. It is handed what the run's own threads already have in hand, and reads nothing itself:

    line(text)            every line of the runner's log as the supervisor reads it (supervise.Supervisor on_line)
    event(type, data)     the run's typed events (world_reached, pass)
    flight(entry, ticks)  a flight's own start mark (the supervisor's on_flight)
    memory(look)          one memory look of the measured lap (memory.Watch on_look)
    end()                 the flights are over; the capture is stopped after this

It keeps points in memory, at most MAX_POINTS of them, and answers them to the page when the page asks: answer().
Nothing is written to disk, no thread and no timer belong to it, and no event is sent while a run flies. When
nobody asks, the cost is four text searches for each line of the runner's log and one or two expressions for the
few lines that say something about frames. Nothing here raises into a run: open() and every method a run calls
take whatever they are handed.

A point has one shape for every source. `seq` counts the points of this process; `s` is where the point begins, in
seconds since its pass began (None outside a flight), `run_s` the same since the feed was opened, `len_s` how long
it covers.

    kind "stretch"   the frame times of a stretch of the flight, in the keys of a candle (STRETCH_KEYS). source
                     "game": the runner's own two periodic lines, about every 5 s. source "measured": one second
                     of the frame file (advtail.py).
    kind "hitch"     one long frame the runner reported; kind "stall": a draw that waited for a shader.
    kind "memory"    one look at the game's memory, read from Windows' counters (source "counters"; measured lap
                     only).

The game's figures are the game's own account from inside, not what rbench measures; the page says so.

Measured frames (source "measured") come from advtail.py when this build has it, only for a request that asks for
them (measured=True), only while a flight is on its way, and never after end(). And only of a capture that says
its file can be read while it is written (`grows`): today that is a fake-mode run whose stand-in frame file grows.
The frame file of a real run is never looked at while it is recorded (at_rest). Standard library only.
"""
import collections
import itertools
import os
import threading
import time

from . import logcheck, stats

SCHEMA = "rbench-advanced-live-1"
MAX_POINTS = 6000               # kept of one run; the oldest go first (six zones with a warm lap make about 1,400)
MAX_MARKS_PER_PASS = 200        # hitch and stall points of one pass; more are only counted (series.MAX_SPIKES)
MAX_ANSWER_POINTS = 2000        # in one answer; `more` says that the page may ask again at once
PAIR_S = 0.25                   # the runner prints its two periodic lines together: the first waits this long
LOOK_EVERY_S = 1.0              # the frame file is looked at once a second at most, however often the page asks
FINISH_S = 3.0                  # after a flight's end a look or two may still close its last seconds
STATES = ("idle", "starting", "between", "flying", "ended")
# When the page should ask again, in seconds (None: not at all).
ASK_FLYING_MEASURED_S = 1.0
ASK_FLYING_S = 2.0
ASK_WAITING_S = 5.0
# The state of measured frames in an answer. "absent": this build has no reader of the growing frame file.
FRAME_STATES = ("absent", "off", "waiting", "on", "practice", "locked", "unreadable", "slow", "ended")
# What the page shows with its chart for a state that needs a sentence, as it comes.
FRAME_NOTES = {
    "practice": "In fake mode the frame file is written when the run ends, so there are no measured frames to show "
                "before that.",
    "locked": "The frame file cannot be read while the recorder writes it. Measured frames come when the run ends.",
    "unreadable": "rbench could not read the frame file during this run. Measured frames come when the run ends.",
    "slow": "Reading the frame file took too long, so rbench stopped reading it for this run. Measured frames come "
            "when the run ends.",
}
# The value keys of a point of kind "stretch", for both sources; a key a source cannot fill is None.
STRETCH_KEYS = ("n", "fps", "mean_ms", "min_ms", "p25_ms", "p50_ms", "p75_ms", "p95_ms", "p99_ms", "max_ms",
                "never_shown", "stutters", "stutter_lost_ms", "draws", "being_made", "draws_dropped")
# run.json "live" of a run whose feed did nothing: nobody asked, no line was read.
EMPTY_ACCOUNT = {"asked": 0, "lines": 0, "read": 0, "points": 0, "parse_ms": 0.0, "lag_ms": None, "frames": None}

_PASS_KEYS = ("pass", "zone", "name", "measured", "planned_s", "window_s", "phase", "flight_s")
_LOOK_KEYS = ("vram_mb", "card_used_mb", "ram_mb", "private_mb")
_DEFAULT_HZ = 10000000.0

_lock = threading.Lock()
_numbers = itertools.count(1)       # one running number for the points of every feed of this process
_current = None


def _frame_reader():
    """advtail.py, or None in a build without it."""
    try:
        from . import advtail
    except ImportError:
        return None
    return advtail


def at_rest(practice, grows):
    """The state of measured frames before anything was looked at. practice: a fake-mode run. grows: its capture
    says that its frame file can be read while it is written."""
    if _frame_reader() is None:
        return "absent"
    if grows:
        return "off"
    # A real run is kept from the reader here. The recorder rbench pins shares its file with nobody while it writes
    # (tried on a real PC with tools/probe_frame_file.py), so its file is not looked at, not even once. advtail.py
    # stays for fake-mode runs whose frame file grows, and for a later recorder that shares its file.
    return "practice" if practice else "locked"


def _positive(value, default):
    """value as a float when it is a number above 0, else the default: a record may hold anything."""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf"):
        return float(value)
    return default


def _whole(value):
    return None if value is None else int(round(value))


class Feed:
    """The live facts of one run. Every method may be called from any thread and none raises."""

    def __init__(self, run_id, job_id=None, clock=None, qpc_hz=None, speed=1.0, practice=False, capture=None,
                 pid=None, now=None):
        self.run, self.job = run_id, job_id
        self.hz = _positive(qpc_hz, _DEFAULT_HZ)
        self.speed = _positive(speed, 1.0)
        self.practice = bool(practice)
        self.pid = pid
        self._now = now                             # the counter's ticks now (winutil.qpc)
        self._clock = clock                         # (ticks, UTC microseconds) read together, or None
        self._lock = threading.Lock()
        self._looking = threading.Lock()
        self.points = collections.deque(maxlen=MAX_POINTS)
        self.dropped = 0
        self.passes = {}
        self.current = None                         # the number of the pass in flight
        self.last = None                            # the number of the pass that flew last
        self.world = False
        self.ended = False
        self.opened = self._ticks()
        self._pending = None                        # a "presents" line that waits for its fps line
        self._pending_since = 0.0
        self.card_mb = None
        self.stats = {"asked": 0, "lines": 0, "read": 0, "points": 0, "marks_dropped": 0, "errors": 0, "parse_ms": 0.0,
                      "lag_ms_max": None, "lag_ms_sum": 0.0, "lag_n": 0}
        self.backend = getattr(capture, "backend", None)
        self._capture = capture
        self._tail = None
        self._tail_pass = None
        self._next_look = 0.0
        self.frames_state = self._frames_at_rest()

    # ------------------------------------------------------------ small helpers

    def _ticks(self):
        try:
            return int(self._now()) if self._now else int(time.perf_counter() * self.hz)
        except Exception:
            return int(time.perf_counter() * self.hz)

    def _ticks_of(self, utc_us):
        """The counter's ticks at a line's own stamp; the ticks of now when the run has no clock pair."""
        if not self._clock or utc_us is None:
            return self._ticks()
        return int(round(self._clock[0] + (utc_us - self._clock[1]) * self.hz / 1e6))

    def _pass_at(self, ticks):
        """The number of the pass whose flight holds this moment, or None."""
        for number, entry in self.passes.items():
            start, end = entry["start_qpc"], entry["end_qpc"]
            if start is not None and ticks >= start and (end is None or ticks <= end):
                return number
        return None

    def _add(self, kind, source, start, len_s, values, pass_at=None):
        """Append one point (under the lock). start: the counter's ticks at its beginning."""
        number = self._pass_at(start if pass_at is None else pass_at)
        entry = self.passes.get(number)
        if kind in ("hitch", "stall") and entry is not None:
            if entry["marks"] >= MAX_MARKS_PER_PASS:
                self.stats["marks_dropped"] += 1
                return None
            entry["marks"] += 1
        point = {"seq": next(_numbers), "kind": kind, "source": source, "pass": number,
                 "s": None if entry is None else round((start - entry["start_qpc"]) / self.hz, 3),
                 "run_s": round((start - self.opened) / self.hz, 3), "len_s": round(len_s, 3)}
        point.update(values)
        if len(self.points) == self.points.maxlen:
            self.dropped += 1
        self.points.append(point)
        self.stats["points"] += 1
        return point

    def _tally(self, end, found):
        """The game's own account of a pass so far, counted as a finished run's columns are (logcheck.pass_figures):
        a report belongs to the pass that holds its stamp, a hitch or a stall line to the pass its long interval
        overlaps. Every line counts, also a mark that is not kept as a point."""
        kind = found["kind"]
        begin = end if kind == "fps" else end - int(found["ms"] / 1000.0 * self.hz)
        for entry in self.passes.values():
            start, stop = entry["start_qpc"], entry["end_qpc"]
            if start is None:
                continue
            if kind == "fps":
                if not (start <= end and (stop is None or end <= stop)):
                    continue
                entry["game_reports"] += 1
                entry["fps_sum"] += found["fps"]
                if found["being_made"] > 0:
                    entry["shader_reports"] += 1
                entry["shader_most"] = max(entry["shader_most"], found["being_made"])
            else:
                if not (end > start and (stop is None or begin < stop)):
                    continue
                if kind == "stall":
                    entry["stall_lines"] += 1
                else:
                    entry["hitch_lines"] += 1
                    if entry["hitch_longest_ms"] is None or found["ms"] > entry["hitch_longest_ms"]:
                        entry["hitch_longest_ms"] = found["ms"]
            return

    # ------------------------------------------------------------ what the run hands in

    def line(self, text):
        """One line of the runner's log, as the supervisor read it. A line without a cue costs four text searches."""
        try:
            self.stats["lines"] += 1
            for cue in logcheck.LINE_CUES:
                if cue in text:
                    break
            else:
                return
        except Exception:
            self.stats["errors"] += 1
            return
        started = time.perf_counter()
        try:
            found = logcheck.read_line(text)
            if found is not None:
                with self._lock:
                    self._take(found)
        except Exception:
            self.stats["errors"] += 1
        self.stats["parse_ms"] += (time.perf_counter() - started) * 1000.0

    def _take(self, found):
        kept = self.stats
        kept["read"] += 1
        lag = (time.time() * 1e6 - found["utc_us"]) / 1000.0
        if 0 <= lag < 600000:                       # a line of another day's clock says nothing
            kept["lag_ms_sum"] += lag
            kept["lag_n"] += 1
            if kept["lag_ms_max"] is None or lag > kept["lag_ms_max"]:
                kept["lag_ms_max"] = lag
        end = self._ticks_of(found["utc_us"])
        kind = found["kind"]
        if kind == "presents":
            self._settle(force=True)
            self._pending, self._pending_since = found, time.perf_counter()
        elif kind == "fps":
            presents = self._pending
            if presents is not None and abs(found["utc_us"] - presents["utc_us"]) > PAIR_S * 1e6:
                self._settle(force=True)
                presents = None
            self._pending = None
            self._tally(end, found)
            self._stretch(end, found, presents)
        else:                                       # a hitch or a stall: the long frame ended at the line's stamp
            self._tally(end, found)
            length = found["ms"] / 1000.0
            self._add(kind, "game", end - int(length * self.hz), length,
                      {"ms": found["ms"], "shaders": True if kind == "stall" else found["shaders"]}, pass_at=end)

    def _settle(self, force=False):
        """A "presents" line whose fps line never came goes out by itself."""
        presents = self._pending
        if presents is None or (not force and time.perf_counter() - self._pending_since < PAIR_S):
            return
        self._pending = None
        self._stretch(self._ticks_of(presents["utc_us"]), None, presents)

    def _stretch(self, end, fps, presents):
        """One stretch as the game reports it, from its fps line, its "presents" line, or both."""
        span_us = (presents or {}).get("span_us") or logcheck.FPS_LINE_PERIOD_S * 1e6
        length = span_us / 1e6 / self.speed         # a practice runner counts route seconds
        start = end - int(length * self.hz)
        values = dict.fromkeys(STRETCH_KEYS)
        if fps is not None:
            values.update(fps=fps["fps"], mean_ms=fps["frame_ms"], draws=fps["draws"], being_made=fps["being_made"],
                          draws_dropped=fps["draws_dropped"])
        if presents is not None:
            values.update(n=presents["frames"], min_ms=presents["min_ms"], p50_ms=presents["p50_ms"],
                          p95_ms=presents["p95_ms"], p99_ms=presents["p99_ms"], max_ms=presents["max_ms"])
            # The game tells only its longest frame: 1 says "at least one". What the stutters cost it does not say.
            values["stutters"] = 1 if stats.is_stutter(presents["max_ms"], presents["p50_ms"]) else 0
        self._add("stretch", "game", start, length, values, pass_at=start + int(length * self.hz / 2))

    def event(self, type, data):
        """The run's typed events, as memory.Watch gets them."""
        try:
            with self._lock:
                if type == "world_reached":
                    self.world = True
                elif type == "pass":
                    self._pass(data)
        except Exception:
            self.stats["errors"] += 1

    def _pass(self, data):
        number = data.get("pass")
        if not isinstance(number, int) or isinstance(number, bool):
            return                                  # no pass of a plan
        entry = self.passes.get(number)
        if entry is None:
            planned = _positive(data.get("planned_s"), None)
            entry = self.passes[number] = {
                "pass": number, "zone": data.get("zone"), "name": data.get("name"),
                "measured": bool(data.get("measured", True)),
                "planned_s": None if planned is None else data.get("planned_s"),
                "window_s": None if planned is None else round(planned / self.speed, 3),
                "phase": None, "flight_s": None, "start_qpc": None, "end_qpc": None, "provisional": False,
                "since": 0, "marks": 0, "game_reports": 0, "fps_sum": 0.0, "shader_reports": 0, "shader_most": 0,
                "hitch_lines": 0, "hitch_longest_ms": None, "stall_lines": 0}
        if data.get("planned"):                     # from the run's plan (open): the pass is still to come
            return
        if entry["window_s"] is None:               # the plan did not say how long the flight is: the event may
            planned = _positive(data.get("planned_s"), None)
            if planned is not None:
                entry["planned_s"], entry["window_s"] = data.get("planned_s"), round(planned / self.speed, 3)
        entry["phase"] = data.get("phase")
        if data.get("phase") == "flight" and entry["start_qpc"] is None:
            # The flight's own mark comes a moment later (flight); until then the moment the supervisor read it.
            entry["start_qpc"], entry["provisional"], entry["since"] = self._ticks(), True, self.stats["points"]
            self.current = self.last = number
            self.world = True
        if data.get("phase") in ("finished", "failed"):
            flight_s = _positive(data.get("flight_s"), None)
            if flight_s is not None:
                entry["flight_s"] = flight_s
            if entry["start_qpc"] is not None and entry["end_qpc"] is None:
                entry["end_qpc"] = (entry["start_qpc"] + int(flight_s * self.hz) if flight_s is not None
                                    else self._ticks())
            if self.current == number:
                self.current = None

    def flight(self, entry, ticks):
        """A flight began at `ticks` (the plugin's own mark)."""
        try:
            ticks = int(ticks)
            with self._lock:
                number = entry["pass"]
                self._pass({"pass": number, "zone": entry.get("zone"), "name": entry.get("name"),
                            "measured": entry.get("measured", True), "planned_s": entry.get("seconds"),
                            "phase": "flight"})
                kept = self.passes[number]
                later = (kept["start_qpc"] - ticks) / self.hz
                # The few points placed by the moment of reading: those made since the pass event came.
                made = self.stats["points"] - kept["since"] if kept["provisional"] else 0
                for point in itertools.islice(reversed(self.points), max(0, made)):
                    if point["pass"] == number and point["s"] is not None:
                        point["s"] = round(point["s"] + later, 3)
                kept["start_qpc"], kept["provisional"] = ticks, False
                self.current = self.last = number
        except Exception:
            self.stats["errors"] += 1

    def memory(self, look):
        """One memory look: {"qpc", "vram_mb", "card_used_mb", "ram_mb", "private_mb", "took_ms", "card_mb"}; a
        value Windows did not give has no key."""
        try:
            with self._lock:
                if look.get("card_mb"):
                    self.card_mb = look["card_mb"]
                self._add("memory", "counters", int(look.get("qpc") or self._ticks()), 0.0,
                          {key: look.get(key) for key in _LOOK_KEYS})
        except Exception:
            self.stats["errors"] += 1

    def end(self):
        """The flights are over: nothing is looked at from here on. Waits for a look that is on its way."""
        try:
            got = self._looking.acquire(timeout=0.5)
            try:
                with self._lock:
                    self.ended = True
                    self.current = None
                    if self.frames_state in ("on", "waiting", "off"):
                        self.frames_state = "ended"
                    self._settle(force=True)
            finally:
                if got:
                    self._looking.release()
        except Exception:
            self.stats["errors"] += 1

    # ------------------------------------------------------------ measured frames (advtail.py)

    def _frames_at_rest(self):
        state = at_rest(self.backend == "fake", getattr(self._capture, "grows", False) is True)
        return "unreadable" if state == "off" and not getattr(self._capture, "csv_path", None) else state

    def _look(self):
        """One look at the frame file, on the thread of the request that asked. At most one a second."""
        if self.frames_state not in ("off", "waiting", "on") or not self._looking.acquire(blocking=False):
            return
        try:
            now = time.perf_counter()
            with self._lock:
                if self.ended:
                    return
                entry, finishing = self.passes.get(self.current), False
                if entry is None and self._tail_pass is not None:
                    # The flight is over: its last seconds are closed by a look or two after its end.
                    entry, finishing = self.passes.get(self._tail_pass), True
                    if entry is None or self._ticks() - (entry["end_qpc"] or 0) > FINISH_S * self.hz:
                        entry, self._tail_pass = None, None
                if entry is None:
                    self.frames_state = "waiting"
                    return
                start = entry["start_qpc"]
                if start is None or entry["provisional"]:
                    return                          # the flight's own start mark has not come yet
                if now < self._next_look:
                    return
                self._next_look = now + LOOK_EVERY_S
            if self._tail is None:
                self._tail = _frame_reader().FrameTail(self._capture.csv_path, self.pid, self.hz)
            if self._tail_pass != entry["pass"]:
                self._tail.begin(start)
                self._tail_pass = entry["pass"]
            candles = self._tail.finish(entry["end_qpc"]) if finishing else self._tail.look()
            if finishing and not self._tail.flying:
                self._tail_pass = None
            with self._lock:
                if self.ended:
                    return
                for candle in candles:
                    values = dict.fromkeys(STRETCH_KEYS)
                    values.update((key, candle[key]) for key in candle if key in values)
                    values["fps"] = round(candle["n"] / candle["len_s"], 1) if candle["len_s"] > 0 else None
                    self._add("stretch", "measured", start + int(candle["s"] * self.hz), candle["len_s"], values,
                              pass_at=start + int((candle["s"] + 0.001) * self.hz))
                state = self._tail.state
                self.frames_state = state if state in FRAME_STATES else "unreadable"
        except Exception:
            self.stats["errors"] += 1
            self.frames_state = "unreadable"
        finally:
            self._looking.release()

    # ------------------------------------------------------------ what the page gets

    def state(self):
        if self.ended:
            return "ended"
        if self.current is not None:
            return "flying"
        return "between" if self.world else "starting"

    def answer(self, after=0, measured=False):
        """The answer of the route for this run: the points whose number is above `after`, the oldest first, at
        most MAX_ANSWER_POINTS of them (`more` then says that the rest waits)."""
        with self._lock:
            self.stats["asked"] += 1
            self._settle()
        if measured:
            self._look()
        with self._lock:
            state = self.state()
            fresh = []
            for point in reversed(self.points):     # the numbers only go up: the new ones stand at the end
                if point["seq"] <= after:
                    break
                fresh.append(point)
            fresh.reverse()
            points = fresh[:MAX_ANSWER_POINTS]
            entry = self.passes.get(self.current if self.current is not None else self.last)
            flight = None
            if entry is not None:
                flight = {key: entry[key] for key in _PASS_KEYS}
                flight["elapsed_s"] = (round((self._ticks() - entry["start_qpc"]) / self.hz, 3)
                                       if entry["start_qpc"] is not None and entry["end_qpc"] is None else None)
            frames_state = self.frames_state
            if frames_state in ("waiting", "on") and not measured:
                frames_state = "off"
            if state == "flying":
                again = ASK_FLYING_MEASURED_S if measured and frames_state in ("waiting", "on") else ASK_FLYING_S
            else:
                again = None if state == "ended" else ASK_WAITING_S
            if len(fresh) > len(points):
                again = 0.0
            return {"schema": SCHEMA, "state": state, "job": self.job, "run": self.run, "practice": self.practice,
                    "speed": self.speed, "capture": self.backend, "estimate_left_s": None,
                    "run_s": round((self._ticks() - self.opened) / self.hz, 3), "pass": flight,
                    "passes": [self._pass_row(item) for item in self.passes.values()],
                    "game": {"lines": self.stats["read"], "lag_ms": _whole(self.stats["lag_ms_max"])},
                    "memory": {"card_mb": self.card_mb},
                    "frames": {"state": frames_state, "note": FRAME_NOTES.get(frames_state)},
                    "first": self.points[0]["seq"] if self.points else None,
                    "last": self.points[-1]["seq"] if self.points else None,
                    "dropped": self.dropped + self.stats["marks_dropped"], "more": len(fresh) > len(points),
                    "points": points, "next_s": again, "cost": self.account()}

    @staticmethod
    def _pass_row(item):
        """One pass of the answer: where it stands, and the game's own account of it so far, under the names a
        finished run's columns have."""
        row = {key: item[key] for key in _PASS_KEYS}
        reports = item["game_reports"]
        row.update({"game_reports": reports,
                    "game_fps": round(item["fps_sum"] / reports, 1) if reports else None,
                    "shader_reports": item["shader_reports"] if reports else None,
                    "shader_most": item["shader_most"] if reports else None,
                    "hitch_lines": item["hitch_lines"], "hitch_longest_ms": item["hitch_longest_ms"],
                    "stall_lines": item["stall_lines"]})
        return row

    def account(self):
        """What the feed cost this run: the block run.json keeps as "live"."""
        found = dict(EMPTY_ACCOUNT)
        try:
            kept = self.stats
            found.update(asked=kept["asked"], lines=kept["lines"], read=kept["read"], points=kept["points"],
                         parse_ms=round(kept["parse_ms"], 3))
            if kept["lag_n"]:
                found["lag_ms"] = {"mean": _whole(kept["lag_ms_sum"] / kept["lag_n"]),
                                   "max": _whole(kept["lag_ms_max"])}
            if self._tail is not None:
                found["frames"] = dict(self._tail.stats, state=self.frames_state)
        except Exception:
            self.stats["errors"] += 1
        return found

    def _plan(self, passes):
        """The run's plan (run.json "passes"): every pass is in the answer, also those to come."""
        for item in passes if isinstance(passes, (list, tuple)) else ():
            if isinstance(item, dict):
                self._pass({"planned": True, "pass": item.get("pass"), "zone": item.get("zone"),
                            "name": item.get("name"), "measured": item.get("measured", True),
                            "planned_s": item.get("seconds")})


class _NoFeed:
    """What open() gives when it could not make a feed: it takes what a run hands it and keeps nothing."""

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


def words(account):
    """One line for harness.log about what the live view cost a run. It has a sentence for whatever it is handed."""
    parts = []
    try:
        parts.append("the page asked %d time(s); %d of the runner's %d line(s) were read in %.1f ms" % (
            account["asked"], account["read"], account["lines"], account["parse_ms"]))
    except Exception:
        return "what it cost is not known"
    try:
        lag = account.get("lag_ms")
        if lag and lag.get("max") is not None:
            parts.append("a line reached rbench %d ms after its own time at most" % lag["max"])
    except Exception:
        pass
    try:
        frames = account.get("frames")
        if frames:
            parts.append("the frame file was looked at %d time(s) and opened %d time(s): %d bytes read in %.1f ms, "
                         "longest look %.1f ms (%s)" % (frames["looks"], frames["opens"], frames["bytes"],
                                                        frames["wall_ms"], frames["longest_look_ms"], frames["state"]))
    except Exception:
        parts.append("the frame file was looked at")
    return "; ".join(parts)


# ---------------------------------------------------------------- the feed of this process

def _clock_of(record):
    """(ticks, UTC microseconds) of the record's first usable clock pair, or None."""
    try:
        for pair in record.get("clock_sync") or ():
            stamp = logcheck.parse_utc(pair.get("utc")) if isinstance(pair, dict) else None
            if stamp is not None and isinstance(pair.get("qpc"), int) and not isinstance(pair["qpc"], bool):
                return (pair["qpc"], stamp)
    except Exception:
        pass
    return None


def open(run_id, job_id=None, record=None, speed=1.0, practice=False, capture=None, pid=None, now=None):
    """A new feed for the run that starts to fly; it takes the place of the last run's. record: run.json so far (its
    first clock pair and the counter's frequency place the runner's lines on the flight's clock, its passes are
    the run's plan). Never raises: whatever goes wrong, the run gets a feed that does nothing."""
    global _current
    feed = None
    try:
        record = record if isinstance(record, dict) else {}
        feed = Feed(run_id, job_id, _clock_of(record), record.get("qpc_hz"), speed, practice, capture, pid, now)
        feed._plan(record.get("passes"))
    except Exception:
        pass
    with _lock:
        _current = feed
    return feed if feed is not None else _NoFeed()


def current():
    """The feed of the run that flies in this process, or of the one that flew last; None without one."""
    with _lock:
        return _current


def forget():
    """Drop the kept feed (tests)."""
    global _current
    with _lock:
        _current = None


def idle(estimate_left_s=None, practice=False):
    """The answer when no run of a job is followed: state "idle" and no point. Also what the route answers while a
    timed run or Play once holds the PC: this view follows a job's flights, and the run that flew last is not what
    happens then. practice: this rbench is in fake mode. The state of measured frames is the one a run started now
    would begin with: the page offers its switch only where that is "off"."""
    # capture.open gives a fake-mode run a frame file that grows when this is set.
    grows = bool(practice) and os.environ.get("RBENCH_FAKE_GROW") == "1"
    return {"schema": SCHEMA, "state": "idle", "job": None, "run": None, "practice": None, "speed": None,
            "capture": None, "estimate_left_s": estimate_left_s, "run_s": None, "pass": None, "passes": [],
            "game": {"lines": 0, "lag_ms": None}, "memory": {"card_mb": None},
            "frames": {"state": at_rest(practice, grows), "note": None},
            "first": None, "last": None, "dropped": 0, "more": False, "points": [], "next_s": None, "cost": None}


def answer(after=0, measured=False, estimate_left_s=None, practice=False):
    """The answer of GET /api/advanced/live: the feed of the run that flies in this process, or of the one that flew
    last, from the point after number `after` on. Without one: state "idle" and no point (practice: this rbench is
    in fake mode, see idle). estimate_left_s: about how long the job still takes (the route asks the job), handed
    through as it is for a real run. A practice job's plan is counted at a real job's speed, which says nothing true
    of a run that flies many times faster: nothing is said of it then."""
    feed = current()
    if feed is None:
        return idle(estimate_left_s, practice)
    found = feed.answer(after, measured)
    found["estimate_left_s"] = None if found.get("practice") else estimate_left_s
    return found
