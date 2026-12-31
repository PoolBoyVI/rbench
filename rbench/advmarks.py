# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The marks on a chart's time axis of the Advanced tab, from every source (the route's own events, the game's log,
rbench's log, the screenshots), and the series of the lower charts (the game's reports, the memory readings).

    marks(run_dir, run, frames, scope, ...)   one answer (rbench-advanced-marks-1) for a pass, a lap or the whole
                                              flight, or for a window of it

Every moment is first brought to the run's own counter ticks; "seconds on the axis" are (ticks - the span's origin)
/ the counter's frequency. How each source gets there, and how well its moments are known (within_s):

    scenario.jsonl, the flight code's events    counter ticks as they are                             0.0
    run.json timeline_qpc                       counter ticks; hook_ready is read up to 0.25 s late   0.0, 0.25
    runner.log, a line with a time              logcheck.Clock(run).ticks of its UTC stamp            0.001, 0.02
                                                (two clock pairs; one pair and the counter's frequency)
    runner.log, an error report (no time)       between its two neighbours that have one              their distance
    the job's events.jsonl, stage lines         Clock.ticks of the envelope's UTC, sent a look late   0.05
    harness.log (a run without those)           seconds since the run began, one decimal, placed by   0.1
                                                the lines whose moment is known
    a moment of the route's plan                the flight's start mark + the plan's seconds          0.1
    a screenshot, in its own pass               the flight's start mark + its second + how late       0.0
    the same picture on the measured pass       the same second of that flight                        0.5

A mark known to ABOUT_FROM_S or worse says "about": the page draws it as "about here".

What the files of a run say is read once and kept in memory, on counter ticks and before any window is cut, for
the KEPT_RUNS runs used last: the page asks for the marks of every time frame, and the game's log can be large.
The key is the size and the change time of run.json and of the five files read. A large log of the game is never
read for the first time beside a benchmark (may_read): the answer then says so in a sentence.

People share pictures of the page, so no line of a log reaches a mark as it was written: the names of the user and
of the PC and their folders are replaced as rbench's exports replace them, and the line of a runner's start loses
its command line (_shown).
Standard library only.
"""
import collections
import json
import os
import re
import threading

from . import advchart, export, logcheck, memory, report, scenario, shots

SCHEMA = "rbench-advanced-marks-1"
MAX_MARKS = 400                 # marks of one answer at most; left_out says how many more there were
ABOUT_FROM_S = 0.05             # a mark whose place is known less well than this is drawn as "about here"
JOIN_S = 7.5                    # reports of the game that follow each other this closely are one stretch
KEPT_RUNS = 4                   # runs whose files, once read, are kept in memory
WITHIN_LOG_S = 0.001            # a line of runner.log through two clock pairs
WITHIN_LOG_ONE_PAIR_S = 0.02    # ... through one pair and the counter's frequency
WITHIN_EVENTS_S = 0.05          # a job event: UTC to the millisecond, sent up to one look of the supervisor late
WITHIN_HARNESS_S = 0.1          # a line of harness.log: one decimal, placed by the lines whose moment is known
WITHIN_PLAN_S = 0.1             # a moment of the route's plan that no stamp records
WITHIN_HOOK_S = 0.25            # the supervisor reads "the flight code is ready" up to this late
TEXT_CHARS = 200                # of a line of rbench's own log in a mark

NO_ROUTE = "This run has no events of the route."
NO_LOG = "This run has no log of the game that could be placed in time."
NO_CLOCK = "The game's log cannot be placed on the flight's clock: %s."
LOG_WAITS = "rbench reads the game's log of this run when no benchmark or game runs any more."
NO_HARNESS = "This run has no harness.log."
HARNESS_UNPLACED = "The lines of harness.log cannot be placed in time: none of them has a known moment."
GAME_SERIES = "as the game reports it, about every 5 seconds"
MEMORY_NONE = "This run has no memory figures."
MEMORY_PEAKS = ("This run kept only the highest values of its memory. Runs made with this version of rbench keep a "
                "reading every %g seconds of the measured lap." % memory.EVERY_S)
MEMORY_TIMED = "A timed run keeps only the highest values of its memory."
MEMORY_NOT_HERE = "Memory is read in the measured lap only: there is no reading in this part."
# A timed run records a game somebody started and played: it keeps no log of the game, and no line of rbench's own
# log has a moment that is known. Said in its own words, so that nobody looks for what is missing.
TIMED_NO_LOG = "A timed run keeps no log of the game: the game's own reports and hitches are not marked."
TIMED_NO_NOTES = "rbench's own notes of a timed run cannot be placed in time: they are not marked."

CHECKPOINT_WORDS = {"quarter": "a quarter of the flight", "half": "half of the flight",
                    "three_quarters": "three quarters of the flight"}
# ... of a timed run, which has no flight: the recording's own marks.
TIMED_CHECKPOINT_WORDS = {"quarter": "a quarter of the recording", "half": "half of the recording",
                          "three_quarters": "three quarters of the recording"}
# run.json timeline_qpc: (key, the mark's kind, how well it is known, its words). first_event is the route's own
# "the game is in the world" and gets no second mark.
TIMELINE = (("capture_started", "start_step", 0.0, "the frame capture started"),
            ("runner_started", "start_step", 0.0, "the game was started"),
            ("hook_ready", "start_step", WITHIN_HOOK_S, "the flight code was ready"),
            ("finished", "end_step", 0.0, "the last flight was over"),
            ("runner_exited", "end_step", 0.0, "the game had closed"))
# The steps the game's log marks (runners.LOG_MARKERS) that belong to its end; every other one is of its start.
END_STEPS = ("runner is closing", "runner ended its title", "title exited")
# rbench's own lines that only repeat an event of the route: the route's marks say it already, and exactly.
PASS_LINE = re.compile(r"^pass \d+ zone [^:]*: (?:started.*|teleport|already at the start|warm-up|flight started|"
                       r"quarter|half|three quarters|flight finished \(.*\))$")
# ... and those of them whose moment is an event's own ticks: harness.log is placed in time by them.
PASS_ANCHOR = re.compile(r"^pass (\d+) zone [^:]*: (flight started|quarter|half|three quarters|flight finished)\b")
ANCHOR_EVENTS = {"flight started": ("phase", "flight"), "quarter": ("checkpoint", "quarter"),
                 "half": ("checkpoint", "half"), "three quarters": ("checkpoint", "three_quarters"),
                 "flight finished": ("finish", "flyover")}
HARNESS_LINE = re.compile(r"^\[\s*(\d+(?:\.\d+)?)\] (.*)$")
# rbench's own line of a runner's start goes on with the whole command line: the user's own folders, word by word.
RUNNER_STARTED = re.compile(r"^(runner started: process \d+)\b")
# rbench's own warning of a window over the game goes on with the other program's name. Results and Compare keep
# that name out of what people pass on and say where it stands (report.FLAG_WORDS): a mark does the same.
WINDOW_OVER_GAME = re.compile(r"^(.*\ba window of another program lies over the game): .+$")
WINDOW_NAMED_IN = "; harness.log names it"
# The same for what was in front in the game's place, which these lines of rbench say at their end.
WINDOW_IN_FRONT = re.compile(r"^(.*\bthe runner's window\b.*?); in front: .+$")
FRONT_NAMED_IN = "; harness.log says what was in front"
MEMORY_LISTS = ("vram_mb", "card_used_mb", "ram_mb", "private_mb")      # memory.LOOKS_COLUMNS 1 to 4

_LOCK = threading.Lock()
_KEPT = collections.OrderedDict()       # run folder -> (key, what its files say); the run used last stands last


def _dict(value):
    return value if isinstance(value, dict) else {}


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _speed(run):
    """How many times faster than planned a practice run flew; 1 for every real run."""
    speed = _dict(run.get("fake")).get("speed")
    if isinstance(speed, (int, float)) and not isinstance(speed, bool) and speed > 0:
        return float(speed)
    return 1.0


# ---------------------------------------------------------------- what the files say, on counter ticks

def _stat(path):
    if path is None:
        return None
    try:
        found = os.stat(path)
    except OSError:
        return None
    return (found.st_size, found.st_mtime_ns)


def _paths(run_dir, run, jobs_dir):
    """The six files the marks of a run are made from. "job" is None for a run without a job's events."""
    paths = {name: os.path.join(run_dir, file_name) for name, file_name in (
        ("run", "run.json"), ("log", "runner.log"), ("harness", "harness.log"), ("events", "scenario.jsonl"),
        ("memory", memory.LOOKS_NAME))}
    job = _dict(run.get("job")).get("id")
    plain = isinstance(job, str) and report.RUN_ID.match(job) and ".." not in job       # a folder's name, no path
    paths["job"] = os.path.join(jobs_dir, job, "events.jsonl") if jobs_dir and plain else None
    return paths


def _shown(run_dir, jobs_dir):
    """The function that makes a line of a log fit for a page people take pictures of: what names the user or the
    PC is replaced by the rule of rbench's exports (export.Sanitizer: "<data>" for the data folder, "<home>", a
    foreign path cut to its file's name), which is told the folders this run lies in; the line of a runner's start
    keeps its process and loses its command line; the warnings of a window of another program over the game, or in
    front in its place, lose that program's name."""
    cfg = {"runs_dir": os.path.dirname(os.path.abspath(run_dir))}
    if jobs_dir:
        cfg["work_dir"] = os.path.dirname(os.path.abspath(jobs_dir))        # the data folder the jobs lie in
    cleaner = export.Sanitizer(cfg, run_dirs=[run_dir])
    if jobs_dir:
        cleaner.roots.append((os.path.normpath(cfg["work_dir"]).rstrip("\\/"), "<data>"))
        cleaner.roots.sort(key=lambda pair: -len(pair[0]))
    names = [name.lower() for name in cleaner.names]

    def shown(words):
        words = str(words)
        found = RUNNER_STARTED.match(words)
        if found:
            return found.group(1)
        found = WINDOW_OVER_GAME.match(words)
        if found:
            return found.group(1) + WINDOW_NAMED_IN
        found = WINDOW_IN_FRONT.match(words)
        if found:
            return found.group(1) + FRONT_NAMED_IN
        lower = words.lower()
        # Most lines hold no path, no name and no id of a settings folder: they are shown as they are.
        if not any(sign in words for sign in "\\/~") and not any(name in lower for name in names):
            return words
        return cleaner.text(words)
    return shown


def _game(path, clock, speed):
    """What the game's log says, each moment on counter ticks; or why it cannot be placed in time."""
    log = logcheck.read_log(path)
    if log.first_us is None:            # no file, an empty one, or no line with a time
        return {"known": False, "text": NO_LOG}
    if not clock.usable:
        return {"known": False, "text": NO_CLOCK % clock.problem}
    found = logcheck.reports(log)
    ticks = clock.ticks
    reports, before = [], None
    for item in found["reports"]:
        # How long a report covers: back to the report before it, but no longer than a report or two.
        gap_s = (item["utc_us"] - before) / 1e6 if before is not None else None
        len_s = logcheck.FPS_LINE_PERIOD_S / speed if gap_s is None else max(0.0, min(JOIN_S, gap_s))
        before = item["utc_us"]
        reports.append({"at": ticks(item["utc_us"]), "begin": ticks(item["utc_us"] - len_s * 1e6), "gap_s": gap_s,
                        "len_s": round(len_s, 3), "fps": item["fps"], "frame_ms": item["frame_ms"],
                        "being_made": item["being_made"], "draws_dropped": item["draws_dropped"]})
    long_ones = {}
    for name in ("hitches", "stalls"):  # the long interval ended at the line's stamp and began `ms` before it
        long_ones[name] = [{"at": ticks(item["utc_us"]), "begin": ticks(item["utc_us"] - item["ms"] * 1000.0),
                            "ms": item["ms"], "shaders": bool(item.get("shaders"))} for item in found[name]]
    errors = []
    for item in found["errors"]:
        ends = [value for value in (item["before_us"], item["after_us"]) if value is not None]
        if ends:                        # a report at the log's very end has one neighbour: it stands there
            errors.append({"at": ticks(ends[-1]), "begin": ticks(ends[0]),
                           "within": max(ABOUT_FROM_S, round((ends[-1] - ends[0]) / 1e6, 3))})
    return {"known": True, "text": "", "clock": clock.note, "lines": len(log.lines),
            "within": WITHIN_LOG_S if clock.note.startswith("two clock pairs") else WITHIN_LOG_ONE_PAIR_S,
            "reports": reports, "hitches": long_ones["hitches"], "stalls": long_ones["stalls"], "errors": errors,
            "steps": [{"at": ticks(item["utc_us"]), "text": item["text"], "warning": item["warning"]}
                      for item in found["steps"]],
            "warnings": [{"at": ticks(item["utc_us"]), "text": item["text"]} for item in found["warnings"]]}


def _job_lines(path, run, clock):
    """[(ticks, text)] of the stage lines of this run in its job's events.jsonl; None when there are none."""
    if path is None or not clock.usable:
        return None
    try:
        with open(path, "rb") as handle:
            raw = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None
    rows = []
    for line in raw.split("\n"):
        if '"stage"' not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") != "stage" or event.get("run") != run.get("id"):
            continue
        utc_us = logcheck.parse_utc(event.get("utc"))
        words = _dict(event.get("data")).get("text")
        if utc_us is not None and isinstance(words, str):
            rows.append((clock.ticks(utc_us), words))
    return rows or None


def _harness_lines(path, run, events, hz):
    """([(ticks, text)], where they come from) of harness.log, or (None, why not). Its lines carry seconds since
    the run began; they are placed by the lines whose moment is known: the runner's and the capture's start
    (run.json) and the marks of each flight (the event's own ticks). The middle one of their offsets is used."""
    try:
        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return None, NO_HARNESS
    lines = [(float(found.group(1)), found.group(2)) for found in map(HARNESS_LINE.match, text.splitlines()) if found]
    timeline = _dict(run.get("timeline_qpc"))
    moments, number = {}, None
    for event in events:
        if event.get("event") == "pass":
            try:
                number = int(event.get("name"))
            except (TypeError, ValueError):
                number = None
        elif number is not None and _whole(event.get("qpc_ticks")):
            moments[(number, event.get("event"), event.get("name"))] = event["qpc_ticks"]
    offsets = []
    for seconds, words in lines:
        ticks = None
        if words.startswith("runner started: process "):
            ticks = timeline.get("runner_started")
        elif words.startswith("capture started for "):
            ticks = timeline.get("capture_started")
        else:
            found = PASS_ANCHOR.match(words)
            if found:
                ticks = moments.get((int(found.group(1)),) + ANCHOR_EVENTS[found.group(2)])
        if _whole(ticks) and ticks > 0:
            offsets.append(ticks - seconds * hz)
    if not offsets:
        return None, HARNESS_UNPLACED
    offsets.sort()
    half = len(offsets) // 2
    middle = offsets[half] if len(offsets) % 2 else (offsets[half - 1] + offsets[half]) / 2.0
    return ([(middle + seconds * hz, words) for seconds, words in lines],
            "harness.log, placed by %d of its lines" % len(offsets))


def _rbench(paths, run, events, hz, clock):
    """rbench's own lines of this run: from the job's events when the run has them (UTC to the millisecond), else
    from harness.log."""
    rows = _job_lines(paths["job"], run, clock)
    if rows is not None:
        return {"known": True, "text": "", "from": "the job's events", "within": WITHIN_EVENTS_S, "lines": rows}
    rows, note = _harness_lines(paths["harness"], run, events, hz)
    if rows is None:
        return {"known": False, "text": note}
    return {"known": True, "text": "", "from": note, "within": WITHIN_HARNESS_S, "lines": rows}


def _read(run_dir, run, hz, jobs_dir, may_read):
    """What the files of a run say, from memory when none of them changed since they were read."""
    folder = os.path.normcase(os.path.abspath(run_dir))
    paths = _paths(run_dir, run, jobs_dir)
    stats = {name: _stat(path) for name, path in paths.items()}
    # The moments also hang on what run.json says about the clock, the job and the practice speed: a caller
    # that hands in another record for the same files gets another reading.
    record = json.dumps([run.get(name) for name in ("id", "qpc_hz", "clock_sync", "timeline_qpc", "job", "fake")],
                        sort_keys=True, default=str)
    key = (tuple(sorted(stats.items())), paths["job"], hz, record)
    with _LOCK:                         # one reading at a time: a second request for the same run waits for it
        kept = _KEPT.get(folder)
        if kept is not None and kept[0] == key:
            _KEPT.move_to_end(folder)
            return kept[1]
        _KEPT.pop(folder, None)
        large = stats["log"] is not None and stats["log"][0] > logcheck.QUIET_LOG_BYTES
        clock = logcheck.Clock(run)
        events = scenario.read_events(paths["events"])
        shown = _shown(run_dir, jobs_dir)
        own = _rbench(paths, run, events, hz, clock)
        if own["known"]:
            own["lines"] = [(ticks, shown(words)) for ticks, words in own["lines"]]
        found = {"events": events, "rbench": own, "looks": memory.read_looks(run_dir), "shown": shown}
        if large and not may_read:      # a benchmark runs: the log waits, and so nothing of this run is kept
            found["game"] = {"known": False, "text": LOG_WAITS}
            return found
        game = found["game"] = _game(paths["log"], clock, _speed(run))
        for item in (game.get("steps") or []) + (game.get("warnings") or []):
            item["text"] = shown(item["text"])
        _KEPT[folder] = (key, found)
        while len(_KEPT) > KEPT_RUNS:
            _KEPT.popitem(last=False)
        return found


def forget():
    """Drop what was kept of the runs read last (tests)."""
    with _LOCK:
        _KEPT.clear()


# ---------------------------------------------------------------- the route's plan

def clock_changes(run, pass_number, planned_s, speed):
    """[(second into the flight, hour, at_half)] at which the route sets the game's clock inside a pass, from the
    run's own start settings (run.json env, BENCHMARK_P<n>_FLIGHT_HOUR and its two companions) by the rule the
    screenshots use (shots.clock_changes). An entry that sets the hour it already is, is no change and is left
    out. at_half: it is the change half way, whose moment the flight's own half mark records. A practice run
    flies `speed` times faster: its seconds are divided by it. [] when the settings do not say."""
    env = _dict(_dict(run).get("env"))
    prefix = "BENCHMARK_P%s_FLIGHT_" % pass_number
    start = env.get(prefix + "HOUR")
    settings = {"FLIGHT_HOUR": start, "FLIGHT_HOUR_AFTER_HALF": env.get(prefix + "HOUR_AFTER_HALF", start),
                "FLIGHT_HOUR_CHANGES": env.get(prefix + "HOUR_CHANGES")}
    try:
        planned = shots.clock_changes({"settings": settings, "duration_s": planned_s})
        hour = int(start)
        half = (int(planned_s) / 2.0, int(settings["FLIGHT_HOUR_AFTER_HALF"]))
    except (AttributeError, KeyError, TypeError, ValueError):
        return []
    if not isinstance(speed, (int, float)) or isinstance(speed, bool) or speed <= 0:
        speed = 1.0
    planned.remove((0.0, hour))         # the hour the flight starts with is no change
    out = []
    for seconds, to in planned:
        at_half = (seconds, to) == half
        if at_half:
            half = None                 # a second entry at the same moment is the plan's own
        if to != hour:
            out.append((seconds / speed, to, at_half))
        hour = to
    return out


# ---------------------------------------------------------------- the answer

def _memory_series(looks, run, origin, first, last, hz):
    if looks is None:
        peaks = memory.of_run(run)
        text = MEMORY_NONE if not peaks else MEMORY_TIMED if report.is_timed_run(run) else MEMORY_PEAKS
        return {"known": False, "peaks": peaks or None, "text": text}
    rows = [row for row in looks["rows"] if first <= row[0] <= last]
    out = {"known": True, "card_mb": looks["card_mb"], "every_s": looks["every_s"], "looks": len(rows),
           "t_s": [round((row[0] - origin) / hz, 3) for row in rows], "text": "" if rows else MEMORY_NOT_HERE}
    for place, name in enumerate(MEMORY_LISTS, 1):
        out[name] = [row[place] for row in rows]
    return out


def marks(run_dir, run, frames, scope, from_s=None, to_s=None, jobs_dir=None, may_read=True):
    """The marks and the lower charts' series of a scope of one run, or of a window of it (seconds on the scope's
    axis): rbench-advanced-marks-1.

    frames: the run's advcache.Frames. scope: ("pass", n), ("lap", "warm" | "measured") or ("run",). jobs_dir: the
    folder of the jobs, for rbench's own lines of a run that a job flew. may_read: whether a large log of the
    game may be read for the first time now (not beside a benchmark).

    Every mark has kind, source ("route", "game" or "rbench"), at_s, within_s (how well its moment is known),
    about (within_s is ABOUT_FROM_S or more) and text; some have from_s (where the stretch it tells of began), ms,
    count, most, hour, shaders, draws_dropped, file, pass. A mark lies in the window with its moment; one that
    tells of a long frame (a hitch, a draw that waited, an error report) with any part of its stretch, as the
    checks count them. Reports of the game that follow each other and all say that shaders are being built are
    one mark. At most MAX_MARKS marks are given, the earliest; left_out says how many more there were.

    sources says for each source whether it was there, with a sentence when it was not. series holds the game's
    own reports and the memory readings inside the window, as lists side by side."""
    run = _dict(run)
    timeline = _dict(run.get("timeline_qpc"))
    span = advchart.span_of(frames, scope, timeline.get("capture_started"))
    if from_s is not None and to_s is not None and to_s <= from_s:
        raise advchart.UsageError("to_s must be later than from_s")
    hz, origin = frames.hz, span["origin_qpc"]

    def ticks_of(asked_s):
        # No flight is a year long: a number beyond that is held there, where it cannot overflow.
        return origin + int(round(max(-advchart.SECONDS_MAX, min(advchart.SECONDS_MAX, asked_s)) * hz))
    first = span["start_qpc"] if from_s is None else max(span["start_qpc"], ticks_of(from_s))
    last = span["end_qpc"] if to_s is None else min(span["end_qpc"], ticks_of(to_s))
    last = max(first, last)
    timed = report.is_timed_run(run)    # a recording of a game somebody played: no route, no flight, no zone
    kept = _read(run_dir, run, hz, jobs_dir, may_read)
    speed = _speed(run)
    wide = span["scope"] != "pass"      # the things between flights are shown in a lap and in the whole flight
    found = []

    def seconds(ticks):
        return round((ticks - origin) / hz, 3)

    def at_once(ticks):
        return first <= ticks <= last

    def overlaps(item):
        return item["at"] > first and item["begin"] < last

    def add(kind, source, ticks, within, text, **more):
        mark = {"kind": kind, "source": source, "at_s": seconds(ticks), "within_s": within,
                "about": within >= ABOUT_FROM_S, "text": text}
        mark.update(more)
        found.append((ticks, kind, mark))

    # 1. The route's own events: counter ticks taken inside the game.
    events = kept["events"]
    sources = {"route": {"known": bool(events), "text": "" if events else NO_ROUTE}}
    flown = {part["pass"]: part for part in span["parts"] if part["kind"] == "pass"}
    number, weather = None, None
    for event in events:
        ticks, kind, name = event.get("qpc_ticks"), event.get("event"), event.get("name")
        if not _whole(ticks):
            continue
        if kind == "pass":
            try:
                number = int(name)
            except (TypeError, ValueError):
                number = None
            continue
        value = event.get("weather_hash")
        if kind == "phase" and name == "flight":
            weather = value if _whole(value) and value else None        # the weather this flight began with
        if not at_once(ticks):
            continue
        if kind in ("checkpoint", "finish") and weather is not None and _whole(value) and value and value != weather:
            add("weather", "route", ticks, 0.0, "the weather is not the one the flight began with",
                **{"pass": number})
        if kind == "checkpoint" and name in CHECKPOINT_WORDS and number in flown:
            add("checkpoint", "route", ticks, 0.0, (TIMED_CHECKPOINT_WORDS if timed else CHECKPOINT_WORDS)[name],
                **{"pass": number})
        elif kind == "error":
            add("route_error", "route", ticks, 0.0, "the flight code reported an error: %s" % kept["shown"](name))
        elif kind == "wait":
            add("route_wait", "route", ticks, 0.0, "the flight code waits: %s" % kept["shown"](name))
        elif not wide:
            continue
        elif timed:
            # Its events are those of a recording: rbench put no camera anywhere and nothing was flown.
            if kind == "anchor":
                add("start_step", "route", ticks, 0.0, "the countdown began")
            elif kind == "finish" and name == "session":
                add("end_step", "route", ticks, 0.0, "the recording ended")
        elif kind == "anchor":
            add("in_world", "route", ticks, 0.0, "the game is in the world")
        elif kind == "setup":
            add("teleport", "route", ticks, 0.0, "pass %s: the camera %s the zone's start" % (
                number, "already stands at" if name == "spawn" else "is put at"), **{"pass": number})
        elif kind == "phase" and name == "warmup":
            add("warmup", "route", ticks, 0.0, "pass %s: the wait before the flight begins" % number,
                **{"pass": number})
        elif kind == "finish" and name == "session":
            add("session_end", "route", ticks, 0.0, "the last flight is over")

    # 2. The route's plan: where it sets the game's clock (one long frame is expected there).
    for part in flown.values():
        entry = frames.pass_entry(part["pass"])
        marked = entry.get("checkpoints_qpc") or []
        for into_s, hour, at_half in clock_changes(run, part["pass"], entry.get("seconds"), speed):
            exact = at_half and len(marked) > 1 and _whole(marked[1])       # the flight's own half mark
            ticks = marked[1] if exact else entry["start_qpc"] + int(round(into_s * hz))
            if at_once(ticks) and ticks <= entry["end_qpc"]:
                add("clock_change", "route", ticks, 0.0 if exact else WITHIN_PLAN_S,
                    "the route sets the game's clock to %d:00 here: one long frame is expected" % hour, hour=hour,
                    **{"pass": part["pass"]})

    # 3. The game's own log, through the run's clock pairs.
    game = kept["game"]
    no_log = TIMED_NO_LOG if timed and game["text"] == NO_LOG else game["text"]
    series = {"known": False, "text": no_log}
    sources["game"] = {"known": False, "text": no_log}
    if game["known"]:
        within = game["within"]
        sources["game"] = {"known": True, "text": "", "clock": game["clock"], "lines": game["lines"],
                           "reports": len(game["reports"])}
        inside = [item for item in game["reports"] if at_once(item["at"])]
        series = {"known": True, "text": GAME_SERIES, "t_s": [seconds(item["at"]) for item in inside]}
        for name in ("len_s", "fps", "frame_ms", "being_made", "draws_dropped"):
            series[name] = [item[name] for item in inside]
        rows, before = [], None         # reports in a row that all say shaders are being built: one mark
        for item in inside:
            if item["being_made"] > 0:
                if before is not None and before["being_made"] > 0 and item["gap_s"] is not None \
                        and item["gap_s"] <= JOIN_S:
                    rows[-1].append(item)
                else:
                    rows.append([item])
            before = item
        for row in rows:
            most = max(item["being_made"] for item in row)
            found.append((row[-1]["at"], "shaders", {
                "kind": "shaders", "source": "game", "from_s": seconds(row[0]["begin"]),
                "at_s": seconds(row[-1]["at"]), "within_s": within, "about": within >= ABOUT_FROM_S,
                "count": len(row), "most": most,
                "text": "the game reported %d shaders being built" % most if len(row) == 1 else
                        "the game reported shaders being built in %d reports in a row, up to %d at once"
                        % (len(row), most)}))
        for item in inside:
            if item["draws_dropped"] > 0:
                add("left_out", "game", item["at"], within, "the game reported that it left parts of the picture out",
                    draws_dropped=item["draws_dropped"])
        for item in filter(overlaps, game["hitches"]):
            add("hitch", "game", item["at"], within, "the game reported a hitch of %.0f ms%s" % (
                item["ms"], "; it waited for shaders" if item["shaders"] else ""), ms=item["ms"],
                shaders=item["shaders"], from_s=seconds(item["begin"]))
        for item in filter(overlaps, game["stalls"]):
            add("stall", "game", item["at"], within, "a draw waited %.0f ms for a shader" % item["ms"],
                ms=item["ms"], from_s=seconds(item["begin"]))
        for item in game["errors"]:
            if item["at"] >= first and item["begin"] <= last:
                add("error", "game", item["at"], item["within"], "the game's log holds an error report",
                    from_s=seconds(item["begin"]))
        for item in game["steps"]:
            if not at_once(item["at"]):
                continue
            if item["warning"]:
                add("warning", "game", item["at"], within, "a warning of the game: %s" % (
                    item["text"][8:] if item["text"].startswith("WARNING ") else item["text"]))
            elif wide:
                add("end_step" if item["text"] in END_STEPS else "start_step", "game", item["at"], within,
                    item["text"])
        for item in game["warnings"]:
            if at_once(item["at"]):
                add("warning", "game", item["at"], within, "a warning of the game: %s" % item["text"])

    # 4. rbench's own lines: warnings everywhere, the other lines where the time between flights is shown.
    own = kept["rbench"]
    sources["rbench"] = {"known": False,
                         "text": TIMED_NO_NOTES if timed and own["text"] == HARNESS_UNPLACED else own["text"]}
    if own["known"]:
        sources["rbench"] = {"known": True, "text": "", "from": own["from"]}
        for ticks, words in own["lines"]:
            warning = words.startswith("WARNING")
            if at_once(ticks) and (warning or wide) and not PASS_LINE.match(words):
                add("warning" if warning else "note", "rbench", ticks, own["within"], words[:TEXT_CHARS])

    # 5. The run's own record: the steps of its start and end (whole flight only), the screenshots.
    if span["scope"] == "run":
        for name, kind, known_to, words in TIMELINE:
            if timed and name != "capture_started":
                continue                # rbench started no game; the recording's own events say when it ended
            ticks = timeline.get(name)
            if _whole(ticks) and ticks > 0 and at_once(ticks):
                add(kind, "rbench", ticks, known_to, words)
    for item in _dict(run.get("screenshots")).get("taken") or []:
        into_s = item.get("at_s") if isinstance(item, dict) else None
        if not isinstance(into_s, (int, float)) or isinstance(into_s, bool):
            continue
        late_ms = item.get("late_ms") if isinstance(item.get("late_ms"), (int, float)) else 0.0
        for part in flown.values():
            own_pass = part["pass"] == item.get("pass")
            if part["zone"] != item.get("zone") or not (own_pass or part["measured"]):
                continue
            # The camera's place hangs on the time since the flight began: the measured flight of the same zone
            # shows the same place at the same second, to about half a second.
            ticks = part["start_qpc"] + int(round((into_s / speed + (late_ms / 1000.0 if own_pass else 0.0)) * hz))
            if at_once(ticks):
                add("screenshot", "rbench", ticks, 0.0 if own_pass else advchart.PLACE_TOLERANCE_S,
                    "a screenshot was taken here" if own_pass else "a screenshot of the warm lap shows this place",
                    file=item.get("file"), **{"pass": part["pass"]})

    found.sort(key=lambda item: item[:2])
    return {"schema": SCHEMA, "run": os.path.basename(os.path.normpath(run_dir)), "scope": span["scope"],
            "origin": span["origin"], "from_s": seconds(first), "to_s": seconds(last),
            "left_out": max(0, len(found) - MAX_MARKS), "marks": [item[2] for item in found[:MAX_MARKS]],
            "sources": sources,
            "series": {"game": series, "memory": _memory_series(kept["looks"], run, origin, first, last, hz)}}
