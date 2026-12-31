# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The table of all runs and zones of the Advanced tab: one entry per run with everything the table shows, kept in
<data root>\cache\advanced\index.jsonl, the table's query, and the change against a base.

An entry is made from files that are small: run.json, results.json, checks.json, the game's log (runner.log),
scenario.jsonl, memory.jsonl, and the head of the run's frame cache when that is there. No frame file is read here.

    index.jsonl
        {"schema":"rbench-advanced-index-1","entry":1}       the head
        {"id":"<run id>","from":{...},"run":{...},...}       one entry; a later line for the same id replaces it
        {"id":"<run id>","gone":true}                        the run folder is no longer there

A changed run appends one line; the file is written anew when it holds more than two lines for each run. It is safe
to delete: it is made again from the runs, and the figures that need every frame come back from the heads of the
frame cache's files.

What keeps the index cheap beside a benchmark: the runs folder is looked at every CHECK_EVERY_S at most, an entry is
made only by refresh(make=True) and only for as long as its budget lasts, a large log of the game is left for a
quiet moment (read_logs=False), and peek() answers for one run without waiting for the rest.

What one odd folder must never do is take the table down for every run: a record of a shape nobody expected is a
row with a "problem" (told without any folder of the user), a condition that is no text and a figure that is no
number are made harmless where the entry is made, a folder whose name is no run's is not listed, and a runs
folder that cannot be listed for a moment changes nothing. A run whose record still says that it is being flown
while no live run of the data folder names it has the status DID_NOT_END: its rbench was ended hard.

Whether two rows would be ranked together, and the word for a change, come from report.py's own rule
(report.pair_words, report.pair_reading, and report.agreeing for the repeats of a build): this page shows a change
and never ranks. Standard library only.
"""
import json
import math
import os
import threading
import time

from . import advcache, export, fileio, logcheck, memory, presets, report, scenario

INDEX_SCHEMA = "rbench-advanced-index-1"
INDEX_NAME = "index.jsonl"
ENTRY = 2                           # raised when an entry's content changes: an older file is made again
SOURCES = ("run.json", "results.json", "checks.json", "runner.log", "scenario.jsonl", "memory.jsonl",
           "presentmon-frames.csv")
CHECK_EVERY_S = 3.0                 # the runs folder is looked at this often at most, however many requests come
DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
MAX_FILTERS = 30
MAX_SORT = 3
MAX_RUNS_ASKED = 5000               # ids in a query's "runs"
MAX_IN_VALUES = 200                 # values of one "in" filter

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

# ---------------------------------------------------------------- the columns
# (id, title, unit, type, level, which way is better), group by group. level "run": a fact of the run, shown on its
# zones' rows too; "zone": only a zone has it; "both": a run has the figure and each of its zones has it.
_COLUMNS_BY_GROUP = (
    ("run", (
        ("created_utc", "Date", None, "time", "run", None),
        ("runner", "Runner", None, "text", "run", None),
        ("runner_name", "Runner's name", None, "text", "run", None),
        ("build", "Build key", None, "text", "run", None),
        ("build_label", "Build", None, "text", "run", None),
        ("preset", "Preset", None, "text", "run", None),
        ("label", "Label", None, "text", "run", None),
        ("verdict", "Verdict", None, "text", "run", None),
        ("status", "Status", None, "text", "run", None),
        ("mode", "Kind of run", None, "text", "run", None),
        ("start", "Start", None, "text", "run", None),
        ("job", "Job", None, "text", "run", None),
        ("repeat", "Repeat", None, "number", "run", None),
        ("zones", "Zones flown", None, "list", "run", None),
        ("warm_lap", "Warm lap", None, "bool", "run", None),
        ("weather", "Weather asked for", None, "text", "run", None),
        ("practice", "Fake mode run", None, "bool", "run", None),
        ("zone", "Zone", None, "number", "zone", None),
        ("zone_name", "Zone's name", None, "text", "zone", None),
        ("pass", "Pass", None, "number", "zone", None))),
    ("speed", (
        ("fps", "Frame rate", "fps", "number", "both", "higher"),
        ("fps_pooled", "Frame rate, all zones pooled", "fps", "number", "run", "higher"),
        ("p50_ms", "Median frame time", "ms", "number", "both", "lower"),
        ("seconds", "Seconds measured", "s", "number", "both", None),
        ("frames", "Frames", None, "number", "both", None),
        ("change_fps_pct", "Frame rate against the base", "%", "number", "both", "higher"),
        ("change_p50_pct", "Median frame time against the base", "%", "number", "both", "lower"),
        ("change_low_pct", "1 % low against the base", "%", "number", "both", "higher"),
        ("change_word", "Against the base", None, "text", "both", None))),
    ("smoothness", (
        ("low_1pct_fps", "1 % low", "fps", "number", "both", "higher"),
        ("low_0_1pct_fps", "0.1 % low", "fps", "number", "both", "higher"),
        ("p95_ms", "95th percentile", "ms", "number", "both", "lower"),
        ("p99_ms", "99th percentile", "ms", "number", "both", "lower"),
        ("p99_9_ms", "99.9th percentile", "ms", "number", "both", "lower"),
        ("worst_ms", "Worst frame", "ms", "number", "both", "lower"),
        ("frames_over_100ms", "Frames over 100 ms", None, "number", "both", "lower"),
        ("stutters", "Stutters", None, "number", "both", "lower"),
        ("stutter_lost_ms", "Time lost to stutters", "ms", "number", "both", "lower"),
        ("stutter_longest_ms", "Longest stutter", "ms", "number", "both", "lower"),
        ("unevenness_pct", "Unevenness", "%", "number", "both", "lower"),
        ("spark_ms", "Frame time along the flight", "ms", "series", "both", None))),
    ("memory", (
        ("vram_mb", "Video memory (game)", "MB", "number", "both", None),
        ("ram_mb", "RAM (game)", "MB", "number", "both", None),
        ("card_used_mb", "Video memory (all programs)", "MB", "number", "both", None),
        ("card_mb", "Video memory of the card", "MB", "number", "run", None),
        ("card_share_pct", "Card's memory in use", "%", "number", "run", "lower"),
        ("memory_looks", "Memory readings", None, "number", "both", None))),
    ("shaders", (
        ("game_reports", "Reports of the game", None, "number", "both", None),
        ("shader_reports", "Reports with shaders being built", None, "number", "both", "lower"),
        ("shader_most", "Most shaders being built at once", None, "number", "both", "lower"),
        ("hitch_lines", "Hitches the game reported", None, "number", "both", "lower"),
        ("hitch_longest_ms", "Longest hitch the game reported", "ms", "number", "both", "lower"),
        ("stall_lines", "Draws that waited for a shader", None, "number", "both", "lower"))),
    ("health", (
        ("never_shown_pct", "Frames never shown", "%", "number", "both", "lower"),
        ("cap_share_pct", "Frames at the 60 fps limit", "%", "number", "zone", None),
        ("gpu_p50_ms", "Median time on the graphics card", "ms", "number", "zone", None),
        ("present_modes", "How frames reached the screen", None, "list", "zone", None),
        ("camera", "Camera path", None, "text", "both", None),
        ("clean", "Clean flight", None, "text", "both", None),
        ("checks_failed", "Checks failed", None, "number", "run", "lower"),
        ("checks_warned", "Check warnings", None, "number", "run", "lower"),
        ("checks_unknown", "Checks not decided", None, "number", "run", "lower"),
        ("checks_passed", "Checks passed", None, "number", "run", None),
        ("fails", "Failed checks", None, "list", "run", None),
        ("flags", "Unusual things", None, "list", "run", None),
        ("events_lost", "Capture events lost", None, "number", "run", "lower"),
        ("capture_backend", "Capture", None, "text", "run", None),
        ("start_flight_code_s", "Start: flight code ready", "s", "number", "run", None),
        ("start_world_s", "Start: in the world", "s", "number", "run", None),
        ("start_first_flight_s", "Start: first flight", "s", "number", "run", None),
        ("run_s", "Whole run", "s", "number", "run", None),
        ("live_frames_read", "Frame file read during the run", None, "bool", "run", None),
        ("live_asked", "Live view: requests", None, "number", "run", None))),
    ("settings", (
        ("preset_title", "Preset's settings", None, "text", "run", None),)),
)


def _condition_id(field):
    return "cond_" + field.replace(" ", "_").lower()


def _all_columns():
    found = [{"id": ident, "title": title, "unit": unit, "type": kind, "level": level, "group": group,
              "better": better}
             for group, columns in _COLUMNS_BY_GROUP for ident, title, unit, kind, level, better in columns]
    # One column for each condition a comparison looks at, in report.py's own order and words.
    found += [{"id": _condition_id(field), "title": field[:1].upper() + field[1:], "unit": None, "type": "text",
               "level": "run", "group": "settings", "better": None} for field in report.KEY_FIELDS]
    return tuple(found)


COLUMNS = _all_columns()
COLUMN = {column["id"]: column for column in COLUMNS}
_COND_PLACE = {_condition_id(field): place for place, field in enumerate(report.KEY_FIELDS)}
CHANGE_COLUMNS = {"change_fps_pct": "fps_pct", "change_p50_pct": "p50_pct", "change_low_pct": "low_pct",
                  "change_word": "word"}
FRAME_COLUMNS = ("stutters", "stutter_lost_ms", "stutter_longest_ms", "unevenness_pct")
LOG_COLUMNS = ("game_reports", "shader_reports", "shader_most", "hitch_lines", "hitch_longest_ms", "stall_lines")
ZONE_MEMORY_COLUMNS = ("vram_mb", "ram_mb", "card_used_mb", "memory_looks")

# One sentence for a column, where its name does not say enough. The page shows it as it comes.
_FROM_START = "From the start of the game."
_HIGHEST = "The game's highest value in the measured lap."
EXPLAIN = {
    "created_utc": "When the run was started, in this PC's own time.",
    "build_label": "The runner build that was flown.",
    "label": "The label you gave the run.",
    "verdict": "What the checks say: valid, valid with warnings or invalid.",
    "repeat": "Which repeat of its job the run was.",
    "warm_lap": "Whether the route was flown once before measuring.",
    "practice": "A run of fake mode: nothing was measured.",
    "fps": "A run: the mean of its zones. A zone: its own mean.",
    "fps_pooled": "The frame rate of all measured frames together. It never decides.",
    "p50_ms": "Half of the frames were shorter than this.",
    "change_fps_pct": "How much faster or slower the frame rate is than the base's. \"differs\" marks a pair that "
                      "Compare would not rank together; point at it to read why.",
    "low_1pct_fps": "The frame rate of the slowest 1 % of the frames.",
    "low_0_1pct_fps": "The frame rate of the slowest 0.1 % of the frames.",
    "p95_ms": "95 of 100 frames were shorter than this.",
    "p99_ms": "99 of 100 frames were shorter than this.",
    "p99_9_ms": "999 of 1,000 frames were shorter than this.",
    "worst_ms": "The longest frame.",
    "stutters": "A stutter is a frame more than 2 times as long as the zone's median frame and more than 4 ms "
                "longer than it.",
    "stutter_lost_ms": "What the stutters took beyond the median frame time, added up.",
    "unevenness_pct": "How much the usual frame times differ from each other: the width of the middle half of the "
                      "frame times, as a share of the median. 0 % means every frame took the same time. Stutters do "
                      "not move it.",
    "vram_mb": _HIGHEST,
    "ram_mb": _HIGHEST,
    "card_used_mb": "The highest value of all programs together.",
    "game_reports": "The game writes its own figures into its log about every 5 seconds.",
    "shader_reports": "How many of the game's reports in this zone said that shaders were being built.",
    "shader_most": "The largest number being built at once, as the game reported it.",
    "hitch_lines": "Long frames the game itself noticed. rbench's stutters are counted from the frames it measured.",
    "never_shown_pct": "The share of frames that never reached the screen.",
    "events_lost": "What the frame capture itself lost. More than 0 means frames may be missing.",
    "capture_backend": "How the frames were recorded: direct, broker (the capture helper) or fake (fake mode).",
    "start_flight_code_s": _FROM_START,
    "start_world_s": _FROM_START,
    "start_first_flight_s": _FROM_START,
    "run_s": "From the start of the game until it had closed.",
    "live_frames_read": "Whether the Live view read measured frames while this run flew.",
    "live_asked": "How often the Live view asked rbench during this run.",
}

# The sentences of the table's notes, each given only when a row of the answer needs it.
NOTE_FRAMES = ("Stutters, time lost to stutters and unevenness need every frame of a run. rbench has not read the "
               "frames of some of these runs yet.")
NOTE_NO_REPORT = ("The game's log of some of these runs has no report that rbench can read, so their shader figures "
                  "are not known.")
NOTE_LOG_LATER = "rbench reads the game's log of some of these runs when no benchmark or game runs any more."
NOTE_FEW_FRAMES = "Too few frames were recorded in this zone to say anything about it."
NOTE_OLD_MEMORY = ("Runs made before this version of rbench kept the highest memory values of the whole run only, "
                   "not of each zone.")
# The sentences of a change's "why".
NOTHING_TO_SET_AGAINST = "There is nothing to set this row against."
TIMED_ALONE = "A timed run is not set against the run or the build before it: choose a run as the base."
NO_BUILD = "unknown"        # report.build_of's key of a run that recorded no build, no exe and no version
CAPPED = "The game's 60 fps limit shaped part of this flight: Compare would call no lead."
# What the kept list says of itself when it could not be used as it was (Index.state()["problem"]).
DAMAGED_LINE = "1 line of the list of runs kept by rbench was damaged. That run is read again."
DAMAGED_LINES = "%d lines of the list of runs kept by rbench were damaged. Those runs are read again."
DAMAGED_FILE = ("The list of runs kept by rbench was damaged or made by another version. It is made again from the "
                "runs.")
NOT_READABLE = "The list of runs kept by rbench could not be read (%s). It is made again from the runs."
NOT_KEPT = "The list of runs could not be kept on disk (%s). The table still works."
NOT_LISTED = "The runs folder could not be read just now (%s). The runs listed are those rbench knew before."
# A note of the table: folders the page's own routes could not open are not listed at all.
NOTE_ODD_NAMES = ("%s not listed: a run folder's name has only letters, digits, '.', '_' and '-' (a copy made in "
                  "Explorer gets a blank). Rename such a folder to see it here.")
ODD_NAME, ODD_NAMES = "1 folder of the runs folder is", "%d folders of the runs folder are"
# The status of a run whose record still says that it is being flown while nothing flies it: its rbench was ended
# hard. The record is left as it is; the page reads this word like any status of a run that ended badly.
DID_NOT_END = "did_not_end"

VALID = ("valid", "valid_with_warnings")
_STATUS_ORDER = {"pass": 0, "warn": 1, "unknown": 2, "fail": 3}
_CLEAN_CHECKS = ("clean.pipelines", "clean.dropped_draws", "clean.hitches", "clean.exceptions")
# The steps of a run's start, in the order they happen, as run_view tells them.
START_STEPS = (("capture_started", "the frame capture started"), ("runner_started", "the game was started"),
               ("hook_ready", "the flight code was ready"), ("first_event", "the game was in the world"),
               ("first_flight", "the first flight began"), ("finished", "the last flight was over"),
               ("runner_exited", "the game had closed"))
# ... and of a timed run: rbench starts no game there and flies nothing. The capture's start is its zero.
TIMED_STEPS = (("capture_started", "the frame capture started"), ("first_event", "the countdown began"),
               ("first_flight", "the recording began"), ("finished", "the recording ended"))

_lock = threading.Lock()
_indexes = {}
_shared_conditions = {}
_pair_words = {}
_preset_titles = {}


class UsageError(ValueError):
    """A table query that cannot be answered as it was asked (api.translate answers 400 by the class's name)."""


class NotFound(Exception):
    """The base of a query is not there (404 by the class's name)."""


# ---------------------------------------------------------------- one entry

def _number(value):
    """value when it is a number a figure can be worked out with, else None: not true or false, not NaN or an
    infinity, not a whole number too large for a float (a request's body or a run's file can hold any of them)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def _said(value):
    """A value as a refusal names it, cut when it is long: nobody reads four hundred digits."""
    text = repr(value)
    return text if len(text) <= 40 else text[:37] + "..."


def _plain(value):
    """A condition as something that can be kept, compared and shown: None, a text, true or false and a finite number
    stay as they are. Whatever else a run's file holds in such a place (a list, an object, an infinity) becomes its
    text, so that the run stays a row and differs from a run that has the plain value."""
    if value is None or isinstance(value, (str, bool)) or _number(value) is not None:
        return value
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(value)


def _plain_conditions(values):
    """Whether a kept line's conditions are what _plain leaves: one value for each field, none a list or an object."""
    return isinstance(values, list) and len(values) == len(report.KEY_FIELDS) \
        and all(value is None or isinstance(value, (str, bool)) or _number(value) is not None for value in values)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _dicts(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _ticks(value):
    """A counter stamp of a run's record, or None for what is none (also a whole number no counter can reach)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 < value < 2 ** 63 else None


def source_stats(run_dir):
    """{name: [size, st_mtime_ns]} of the files an entry is made from (SOURCES), None for one that is not there, from
    one listing of the folder: on Windows that gives every file's size and time without asking for each. It decides
    whether an entry is stale, and nothing else: the key of the frame cache is read another way (advcache.made_from)."""
    wanted = dict.fromkeys(SOURCES)
    try:
        with os.scandir(run_dir) as found:
            for item in found:
                if item.name in wanted:
                    try:
                        info = item.stat()
                    except OSError:
                        continue
                    wanted[item.name] = [info.st_size, info.st_mtime_ns]
    except OSError:
        pass
    return wanted


def _worst(statuses):
    known = [status for status in statuses if status in _STATUS_ORDER]
    return max(known, key=lambda status: _STATUS_ORDER[status]) if known else None


def _seconds_between(run, first, second=None, ticks=None):
    """Seconds from one stamp of run.json's timeline to another (or to `ticks`), None when either was not reached."""
    timeline, hz = _dict(run.get("timeline_qpc")), _number(run.get("qpc_hz"))
    start, end = _ticks(timeline.get(first)), _ticks(ticks if second is None else timeline.get(second))
    if not (start and end and hz) or hz <= 0 or end < start:
        return None
    return round((end - start) / float(hz), 3)


def _preset_title(run):
    block = _dict(run.get("preset"))
    key = (str(block.get("name")), str(block.get("content_sha256") or block.get("sha256")))
    if key not in _preset_titles:
        if len(_preset_titles) > 1000:
            _preset_titles.clear()
        try:
            title = presets.of_run(block).get("title")
        except Exception:               # a preset that is gone or damaged has no title to show
            title = None
        _preset_titles[key] = title if isinstance(title, str) else None
    return _preset_titles[key]


def _window(zone):
    window = zone.get("window_qpc")
    if isinstance(window, list) and len(window) == 2 and all(_ticks(value) for value in window):
        return window
    return None


def _log_figures(run_dir, run, zones):
    """{pass: the game's own account of a measured pass} from runner.log; {} when there is no log, or none of its
    lines can be placed on the flight's clock."""
    path = os.path.join(run_dir, "runner.log")
    clock = logcheck.Clock(run)
    if not zones or not clock.usable or not os.path.isfile(path):
        return {}
    log = logcheck.read_log(path)
    if log.problem or log.first_us is None:
        return {}
    found = logcheck.reports(log)
    out = {}
    for zone in zones:
        window = _window(zone)
        if window is None:
            continue
        figures = logcheck.pass_figures(found, clock, {"start_qpc": window[0], "end_qpc": window[1]})
        out[zone.get("pass")] = {"game_reports": figures["reports"], "shader_reports": figures["shader_reports"],
                                 "shader_most": figures["shader_most"], "hitch_lines": figures["hitch_lines"],
                                 "hitch_longest_ms": figures["hitch_longest_ms"],
                                 "stall_lines": figures["stall_lines"]}
    return out


def _highest(rows, place):
    return max((row[place] for row in rows if _number(row[place]) is not None), default=None)


def _zone_cells(zone, checks_of_pass, looks, log_figures, capped):
    number = zone.get("pass")
    diagnostics = _dict(zone.get("diagnostics"))
    window = _window(zone)
    inside = [row for row in looks["rows"] if window[0] <= row[0] <= window[1]] if looks and window else []
    never, at_limit = _number(diagnostics.get("dropped_share")), _number(diagnostics.get("frame_interval_share"))
    cover = _number(diagnostics.get("frames_cover_share"))
    modes = diagnostics.get("present_modes")
    cells = {
        "zone": zone.get("zone"), "zone_name": zone.get("name") or "", "pass": number,
        "fps": _number(zone.get("fps_mean")), "p50_ms": _number(zone.get("frametime_p50_ms")),
        "seconds": _number(zone.get("window_s")), "frames": _number(zone.get("samples")),
        "low_1pct_fps": _number(zone.get("low_1pct_fps")), "low_0_1pct_fps": _number(zone.get("low_0_1pct_fps")),
        "p95_ms": _number(zone.get("frametime_p95_ms")), "p99_ms": _number(zone.get("frametime_p99_ms")),
        "p99_9_ms": _number(zone.get("frametime_p99_9_ms")), "worst_ms": _number(zone.get("worst_frame_ms")),
        "frames_over_100ms": _number(zone.get("frames_over_100ms")),
        "stutters": None, "stutter_lost_ms": None, "stutter_longest_ms": None, "unevenness_pct": None,
        "spark_ms": None,
        # The highest reading inside the zone: new runs only, an older run kept the whole run's highest values.
        "vram_mb": _highest(inside, 1), "ram_mb": _highest(inside, 3), "card_used_mb": _highest(inside, 2),
        "memory_looks": len(inside) if looks else None,
        "never_shown_pct": 100.0 * never if never is not None else None,
        "cap_share_pct": 100.0 * at_limit if at_limit is not None else None,
        "gpu_p50_ms": _number(diagnostics.get("gpu_active_p50_ms")),
        "present_modes": [str(mode) for mode in modes] if isinstance(modes, list) else [],
        "camera": _worst([checks_of_pass.get("camera.track"), checks_of_pass.get("camera.timing")]),
        "camera_track": checks_of_pass.get("camera.track"), "camera_timing": checks_of_pass.get("camera.timing"),
        "clean": _worst([checks_of_pass.get(name) for name in _CLEAN_CHECKS]),
        "few_frames": cover is not None and cover < 0.5,
        "capped": (zone.get("zone") if zone.get("zone") is not None else "pass %s" % number) in capped,
    }
    cells.update(log_figures.get(number) or dict.fromkeys(LOG_COLUMNS))
    return cells


def _live_cells(run):
    """(whether the Live view read the frame file while the run flew, how often it asked): None for a run made
    before runs recorded it."""
    live = run.get("live")
    if not isinstance(live, dict):
        return None, None
    return (_number(_dict(live.get("frames")).get("bytes")) or 0) > 0, _number(live.get("asked"))


def _problem(error, run_dir):
    """What went wrong with a run folder, fit for a page people take pictures of (the marks' rule): a system error
    by its own reason, without the file's path; any other text as rbench's exports would write it, with no folder
    and no name of the user or of the PC."""
    name = type(error).__name__
    if isinstance(error, OSError):
        return "%s: %s" % (name, error.strerror or "the folder could not be read")
    try:
        cleaner = export.Sanitizer({"runs_dir": os.path.dirname(os.path.abspath(str(run_dir)))}, run_dirs=[run_dir])
        return "%s: %s" % (name, cleaner.text(error))
    except Exception:                   # the sentence is an extra: the row must still be made
        return name


def entry_of(run_dir, read_log=True, flies=None):
    """The index entry of one run folder, from run.json, results.json, checks.json, the game's log and the memory
    readings: no frame file is read. With read_log False a game's log larger than logcheck.QUIET_LOG_BYTES is not
    read (a benchmark runs): the entry then says "log_read": false and has no figures of the log. flies(run_dir,
    record) says whether a run whose record has a live status is really being flown; one that is not has the status
    DID_NOT_END (None: the record's word stands). Never raises: a folder that cannot be read gives an entry with
    "problem" and the verdict "invalid", as report.run_summary does."""
    name = os.path.basename(os.path.normpath(str(run_dir)))
    made = source_stats(run_dir)
    try:
        item = report.load_run(run_dir)
        run, results, checks = _dict(item["run"]), _dict(item["results"]), item["checks"]
        summary, verdict = report.summary_of(item)
        conditions = report.comparability_key(item["run"], item["results"], checks, run_dir)
        key = advcache.made_from(run_dir, run)
        overall, zones_in = _dict(results.get("overall")), _dicts(results.get("zones"))
        checks_by_scope = {}
        for check in _dicts(_dict(checks).get("checks")):
            checks_by_scope.setdefault(str(check.get("scope") or "run"), {})[str(check.get("id"))] = check.get("status")
        looks = memory.read_looks(run_dir)
        log_read = read_log or (made["runner.log"] or [0])[0] <= logcheck.QUIET_LOG_BYTES
        log_figures = _log_figures(run_dir, run, zones_in) if log_read else {}
        capped = report.capped_zones(item)
        zones = [_zone_cells(zone, checks_by_scope.get("pass:%s" % zone.get("pass"), {}), looks, log_figures, capped)
                 for zone in zones_in]
        capture, job = _dict(run.get("capture")), _dict(run.get("job"))
        found = memory.of_run(run) or {}
        share = memory.card_share(found) if found else None
        presents = sum(_number(zone.get("presents")) or 0 for zone in zones_in)
        unseen = sum((_number(_dict(zone.get("diagnostics")).get("dropped_share")) or 0.0)
                     * (_number(zone.get("presents")) or 0) for zone in zones_in)
        first_flight = min((window[0] for window in map(_window, zones_in + _dicts(results.get("warm_lap_zones")))
                            if window), default=None)
        frames_read, asked = _live_cells(run)
        flags = report.run_flags(run)
        status = summary.get("status")
        if status in report.LIVE_STATUSES and flies is not None and not flies(run_dir, run):
            status = DID_NOT_END
        cells = {
            "created_utc": summary.get("created_utc"), "runner": summary.get("runner"),
            "runner_name": summary.get("runner_name"), "build": summary.get("build"),
            "build_label": summary.get("build_label"), "preset": summary.get("preset"),
            "label": summary.get("label") or "", "verdict": summary.get("verdict"), "status": status,
            "mode": summary.get("mode"), "scene": summary.get("scene"), "start": summary.get("start"),
            "job": summary.get("job"),
            "repeat": job.get("repeat") if _number(job.get("repeat")) is not None else None,
            "zones": summary.get("zones") or [], "warm_lap": summary.get("warm_lap"),
            "weather": summary.get("weather"), "practice": "fake" in flags or isinstance(run.get("fake"), dict),
            "fps": _number(summary.get("fps_mean_of_zones")), "fps_pooled": _number(overall.get("fps_mean")),
            "p50_ms": _number(overall.get("frametime_p50_ms")), "seconds": _number(overall.get("window_s")) or None,
            "frames": _number(overall.get("samples")) or None,
            "low_1pct_fps": _number(overall.get("low_1pct_fps")),
            "low_0_1pct_fps": _number(overall.get("low_0_1pct_fps")),
            "p95_ms": _number(overall.get("frametime_p95_ms")), "p99_ms": _number(overall.get("frametime_p99_ms")),
            "p99_9_ms": _number(overall.get("frametime_p99_9_ms")), "worst_ms": _number(overall.get("worst_frame_ms")),
            "frames_over_100ms": _number(overall.get("frames_over_100ms")) if zones_in else None,
            "stutters": None, "stutter_lost_ms": None, "stutter_longest_ms": None, "unevenness_pct": None,
            "vram_mb": _number(found.get("vram_mb")), "ram_mb": _number(found.get("ram_mb")),
            "card_used_mb": _number(found.get("card_used_mb")), "card_mb": _number(found.get("card_mb")),
            "card_share_pct": round(100.0 * share, 1) if share is not None else None,
            "memory_looks": len(looks["rows"]) if looks else None,
            # Each zone's share counts by its presents, so the run's figure is that of all its presents together.
            "never_shown_pct": 100.0 * unseen / presents if presents else None,
            "camera": _worst([zone["camera"] for zone in zones]), "clean": _worst([zone["clean"] for zone in zones]),
            "checks_failed": summary["counts"]["fail"], "checks_warned": summary["counts"]["warn"],
            "checks_unknown": summary["counts"]["unknown"], "checks_passed": summary["counts"]["pass"],
            "fails": summary.get("fails") or [], "flags": flags,
            "events_lost": _number(capture.get("events_lost")),
            "capture_backend": capture.get("backend") if isinstance(capture.get("backend"), str) else None,
            "start_flight_code_s": _seconds_between(run, "runner_started", "hook_ready"),
            "start_world_s": _seconds_between(run, "runner_started", "first_event"),
            "start_first_flight_s": _seconds_between(run, "runner_started", ticks=first_flight),
            "run_s": _seconds_between(run, "runner_started", "runner_exited"),
            "live_frames_read": frames_read, "live_asked": asked, "preset_title": _preset_title(run),
        }
        for figure, how in (("game_reports", sum), ("shader_reports", sum), ("shader_most", max),
                            ("hitch_lines", sum), ("hitch_longest_ms", max), ("stall_lines", sum)):
            values = [zone[figure] for zone in zones if zone.get(figure) is not None]
            cells[figure] = how(values) if values else None
        return {"id": name, "from": made, "frame_from": {"frames": key["frames"], "events": key["events"]},
                "run": cells, "zones": zones, "cond": [_plain(conditions.get(field)) for field in report.KEY_FIELDS],
                "plan": key["plan"], "frames": None, "has_frames": key["frames"] is not None, "log_read": log_read,
                "reasons": verdict["reasons"][:1], "problem": None}
    except Exception as error:          # one damaged folder must not take the table down
        return {"id": name, "from": made, "frame_from": {"frames": None, "events": None},
                "run": {"verdict": "invalid", "status": None}, "zones": [],
                "cond": [None] * len(report.KEY_FIELDS), "plan": None, "frames": None, "has_frames": False,
                "log_read": True, "reasons": [], "problem": _problem(error, run_dir)}


def frames_part(header):
    """What an entry keeps of a frame cache's head: of each pass the figures that need every frame and its tiny
    line, with what the cache was made from."""
    passes = {}
    for entry in _dicts(header.get("passes")):
        passes[str(entry.get("pass"))] = {
            "stutters": entry.get("stutters"), "stutter_lost_ms": entry.get("stutter_lost_ms"),
            "stutter_longest_ms": entry.get("stutter_longest_ms"), "unevenness_pct": entry.get("unevenness_pct"),
            "spark_ms": entry.get("spark_ms"), "measured": entry.get("measured")}
    return {"made_from": header.get("made_from"), "figures": header.get("figures"), "usable": header.get("usable"),
            "passes": passes}


def lay_frames(entry):
    """Put the frame figures of entry["frames"] into its zones' cells and sum them up for the run: a run's stutters
    and its time lost are the sums over its measured zones, its longest stutter the longest of theirs, its unevenness
    the plain mean of theirs (each zone the same weight). Without the part every such cell is None. The entry."""
    part = _dict(entry.get("frames"))
    zones = entry["zones"]
    for zone in zones:
        found = _dict(_dict(part.get("passes")).get(str(zone.get("pass"))))
        for name in FRAME_COLUMNS + ("spark_ms",):
            zone[name] = found.get(name)
    cells = entry["run"]
    whole = bool(zones) and all(zone["stutters"] is not None and zone["stutter_lost_ms"] is not None
                                for zone in zones)
    cells["stutters"] = sum(zone["stutters"] for zone in zones) if whole else None
    cells["stutter_lost_ms"] = sum(zone["stutter_lost_ms"] for zone in zones) if whole else None
    longest = [zone["stutter_longest_ms"] for zone in zones if zone["stutter_longest_ms"] is not None]
    cells["stutter_longest_ms"] = max(longest) if whole and longest else None
    uneven = [zone["unevenness_pct"] for zone in zones if zone["unevenness_pct"] is not None]
    cells["unevenness_pct"] = sum(uneven) / len(uneven) if whole and len(uneven) == len(zones) else None
    return entry


def frames_state(entry):
    """"ready" (the figures that need every frame are known), "not_read", "none" (no frame file) or "live" (the run
    is still being flown) for an entry."""
    if _dict(entry.get("run")).get("status") in report.LIVE_STATUSES:
        return "live"
    if not entry.get("has_frames"):
        return "none"
    return "ready" if entry.get("frames") else "not_read"


def _frames_fresh(part, entry):
    """Whether a frames part was made from the run's files as the entry found them. Both sides were read the same
    way, by advcache.made_from (os.stat): a folder's listing is not always up to date on Windows."""
    made = _dict(part.get("made_from"))
    key = _dict(entry.get("frame_from"))
    return (part.get("figures") == advcache.FIGURES and made.get("frames") is not None
            and made.get("frames") == key.get("frames") and made.get("events") == key.get("events")
            and made.get("plan") == entry.get("plan"))


def _share_conditions(entry):
    """Runs flown under the same conditions hold one tuple of them between them: 500 runs have a handful."""
    values = tuple(entry.get("cond") or [None] * len(report.KEY_FIELDS))
    if len(_shared_conditions) > 10000:
        _shared_conditions.clear()
    entry["cond"] = _shared_conditions.setdefault(values, values)
    return entry


def _is_live(entry):
    return _dict(entry.get("run")).get("status") in report.LIVE_STATUSES


def _line(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode("ascii") + b"\n"


# ---------------------------------------------------------------- the index

class Index:
    """The entries of one runs folder, in memory and in <cache folder>\\index.jsonl.

    entries: run id to entry. order: the ids, newest first. pending: the ids whose entry is still to be made (a new
    run, a changed one, one that still flies), newest first. Entries are read by many threads and must not be
    changed by a caller."""

    def __init__(self, runs_dir, cache_dir, now=time.monotonic):
        self.runs_dir, self.cache_dir, self.now = str(runs_dir), str(cache_dir), now
        self.path = os.path.join(self.cache_dir, INDEX_NAME)
        self.entries = {}
        self.order = []
        self.pending = []
        self.lock = threading.RLock()       # entries, order, pending and the file: held for moments only
        self._work = threading.Lock()       # one thread looks at the runs folder and makes entries at a time
        self._loaded = False
        self._lines = 0
        self._checked_at = None
        self._frames_read = self._frames_to_read = 0
        self._load_problem = self._write_problem = self._look_problem = None
        self._bad_lines = 0
        self.unlisted = 0                   # folders of the runs folder whose name is no run's (see _look)
        self._log_waits = set()             # the runs whose large log was not read beside a benchmark
        self._cache_seen = {}               # run id to its frame cache file as a look last found it

    # ---- the file: opened for each load, append and rewriting, and closed before the call returns

    def _load(self):
        """(entries, lines, problem) of the file as it is. self._bad_lines: how many of its lines were damaged."""
        self._bad_lines = 0
        try:
            with open(self.path, "rb") as handle:
                rows = handle.read().split(b"\n")
        except (FileNotFoundError, NotADirectoryError):
            return {}, 0, None
        except OSError as error:
            return {}, 0, NOT_READABLE % (error.strerror or type(error).__name__)
        try:
            head = json.loads(rows[0])
        except ValueError:
            head = None
        if not isinstance(head, dict) or head.get("schema") != INDEX_SCHEMA or head.get("entry") != ENTRY:
            self._remove(self.path)
            return {}, 0, DAMAGED_FILE if rows[0].strip() else None
        entries, lines, bad = {}, 0, 0
        for row in rows[1:]:
            if not row.strip():
                continue
            try:
                entry = json.loads(row)
            except ValueError:
                entry = None
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                bad += 1
                continue
            lines += 1
            if entry.get("gone") is True:
                entries.pop(entry["id"], None)
            elif isinstance(entry.get("run"), dict) and isinstance(entry.get("zones"), list) \
                    and all(isinstance(zone, dict) for zone in entry["zones"]) \
                    and isinstance(entry.get("frame_from"), dict) and _plain_conditions(entry.get("cond")):
                entries[entry["id"]] = _share_conditions(entry)
            else:
                bad += 1
        self._bad_lines = bad
        return entries, lines, None if not bad else DAMAGED_LINE if bad == 1 else DAMAGED_LINES % bad

    def _ensure_loaded(self):
        """Read the file once, before the first thing that needs to know what is kept."""
        with self.lock:
            if not self._loaded:
                self.entries, self._lines, self._load_problem = self._load()
                self._log_waits = {name for name, entry in self.entries.items() if not entry.get("log_read", True)}
                self._count()
                self._loaded = True
                if self._bad_lines:
                    # A line that was cut (the app was ended while it wrote) would be counted at every start, and
                    # the next line written would be glued to it: the file is written anew without it, once.
                    self.compact()

    @staticmethod
    def _remove(path):
        try:
            os.remove(path)
        except OSError:
            pass

    def _append(self, rows):
        """Add lines to the file (the head first when the file is new). Under self.lock."""
        if not rows:
            return
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            head = b"" if os.path.isfile(self.path) else _line({"schema": INDEX_SCHEMA, "entry": ENTRY})
            with open(self.path, "ab") as handle:
                handle.write(head + b"".join(_line(row) for row in rows))
        except OSError as error:
            self._write_problem = NOT_KEPT % (error.strerror or type(error).__name__)
            return
        self._lines += len(rows)
        self._write_problem = None

    def compact(self):
        """Write the file anew, one line per run (it only grows otherwise). A run that still flies has no line."""
        with self.lock:
            kept = [self.entries[name] for name in sorted(self.entries) if not _is_live(self.entries[name])]
            temporary = self.path + ".tmp"
            try:
                os.makedirs(self.cache_dir, exist_ok=True)
                with open(temporary, "wb") as handle:
                    handle.write(_line({"schema": INDEX_SCHEMA, "entry": ENTRY}) + b"".join(map(_line, kept)))
                fileio.replace(temporary, self.path)
            except OSError as error:
                self._write_problem = NOT_KEPT % (error.strerror or type(error).__name__)
                self._remove(temporary)
                return
            self._lines = len(kept)
            self._write_problem = None

    # ---- keeping it true to the runs folder

    def refresh(self, force=False, budget_s=None, make=True, read_logs=True):
        """Bring the index in line with the runs folder, and return its state.

        The folder is looked at when a look is due: at the first call, then every CHECK_EVERY_S at most, and at once
        with force. A look finds the runs that are new, changed or still flying, and those whose frames were kept
        since their entry was made (they go to pending), and the runs that are gone (they lose their entry and their
        frame cache). With make, entries of pending are then made one by
        one, the newest run first, until budget_s seconds have passed since this call began its work: at least one
        is made, a budget of 0 makes exactly one, and None makes them all (tests and the task that reads frames).
        With make False no entry is made. read_logs False: a large log of the game is not read (a benchmark runs);
        such entries are made again by the first call that may make entries and read logs.

        One call works at a time. A call that makes entries waits its turn; one that makes none does not wait: the
        call that is at work looks at the folder for it. Nothing else waits either: peek, query, note_frames and
        state hold the index for moments only."""
        if not self._work.acquire(blocking=make):
            return self.state()
        try:
            started = time.perf_counter()
            self._ensure_loaded()
            now = self.now()
            if force or self._checked_at is None or now - self._checked_at >= CHECK_EVERY_S:
                self._look()
                self._checked_at = now
            if make:
                self._make(started, budget_s, read_logs)
        finally:
            self._work.release()
        return self.state()

    def _flies(self, run_dir, run):
        return advcache.flies(self.cache_dir, run_dir, run)

    def _look(self):
        try:
            with os.scandir(self.runs_dir) as found:
                names = sorted((item.name for item in found if item.is_dir()), reverse=True)
        except OSError as error:
            # A folder that cannot be listed now (a drive that is away for a moment, no rights) is no proof that
            # its runs are gone: no entry is dropped and no kept frame file is removed.
            with self.lock:
                self._look_problem = NOT_LISTED % (error.strerror or type(error).__name__) if self.entries else None
            return
        self._look_problem = None
        cached = self._cache_listing()
        stale, present, odd = [], set(), 0
        for name in names:
            made = source_stats(os.path.join(self.runs_dir, name))
            if made["run.json"] is None:
                continue
            if not report.RUN_ID.match(name) or ".." in name:
                # report.find_run's rule for a run's name: no route of the page could open this folder (a copy
                # made in Explorer, "... - Copy"). It is not listed, and the table says so in a sentence.
                odd += 1
                continue
            present.add(name)
            entry = self.entries.get(name)
            if entry is None or entry.get("from") != made or _is_live(entry):
                stale.append(name)
            elif name in cached and cached[name] != self._cache_seen.get(name) and frames_state(entry) == "not_read":
                # Its frames were kept after the entry was made (a run's frames are kept last of all): the entry is
                # made again and takes them. Each state of the cache file is tried once.
                self._cache_seen[name] = cached[name]
                stale.append(name)
        with self.lock:
            gone = [name for name in self.entries if name not in present]
            for name in gone:
                del self.entries[name]
                self._log_waits.discard(name)
                self._cache_seen.pop(name, None)
                # What was worked out from a run goes with the run.
                self._remove(advcache.path_of(self.cache_dir, name))
            self.pending = stale
            self.unlisted = odd
            self._append([{"id": name, "gone": True} for name in gone])
            if gone:
                self._count()

    def _cache_listing(self):
        """{run id: [size, st_mtime_ns]} of the frame cache's files, from one listing of their folder."""
        found = {}
        try:
            with os.scandir(os.path.dirname(advcache.path_of(self.cache_dir, "run"))) as items:
                for item in items:
                    if item.name.endswith(advcache.SUFFIX):
                        try:
                            info = item.stat()
                        except OSError:
                            continue
                        found[item.name[:-len(advcache.SUFFIX)]] = [info.st_size, info.st_mtime_ns]
        except OSError:
            pass
        return found

    def _make(self, started, budget_s, read_logs):
        if read_logs and self._log_waits:
            # A log that was left unread beside a benchmark is read now.
            with self.lock:
                self.pending += sorted(self._log_waits.difference(self.pending), reverse=True)
        made = []
        while True:
            with self.lock:
                if not self.pending:
                    break
                name = self.pending[0]
            # By its global name: a test counts the calls. Outside the lock: nobody waits for a file to be read.
            entry = entry_of(os.path.join(self.runs_dir, name), read_log=read_logs, flies=self._flies)
            with self.lock:
                old = self.entries.get(name)
                if old is not None and old.get("frames") and _frames_fresh(old["frames"], entry):
                    entry["frames"] = old["frames"]       # a new label, new checks: the frames are the same
                else:
                    entry["frames"] = self._frames_of_cache(entry)
                self.entries[name] = _share_conditions(lay_frames(entry))
                self.pending.remove(name)
                if entry["log_read"]:
                    self._log_waits.discard(name)
                else:
                    self._log_waits.add(name)
            made.append(name)
            if budget_s is not None and time.perf_counter() - started >= budget_s:
                break
        if made:
            with self.lock:
                # A run that still flies is read again at every look: its entry is kept in memory only.
                self._append([self.entries[name] for name in made
                              if name in self.entries and not _is_live(self.entries[name])])
                self._count()
                if self._lines > 2 * len(self.entries) + 50:
                    self.compact()

    def _frames_of_cache(self, entry):
        """The frames part from the head of the run's cache file, when the file is there and was made from the
        run's files as they are; else None. Only the head is read."""
        if not entry.get("has_frames"):
            return None
        header = advcache.read_header(advcache.path_of(self.cache_dir, entry["id"]))
        part = frames_part(header) if header is not None else None
        return part if part is not None and _frames_fresh(part, entry) else None

    def note_frames(self, run_id, header):
        """A frame cache was made: take its figures into the run's entry. Nothing happens for a run that has no
        entry yet or whose entry is to be made again: that entry takes them from the cache file's head."""
        with self.lock:
            self._ensure_loaded()
            entry = self.entries.get(run_id)
            if entry is None or run_id in self.pending or not isinstance(header, dict):
                return
            part = frames_part(header)
            if not _frames_fresh(part, entry):
                return
            entry["frames"] = part
            lay_frames(entry)
            if not _is_live(entry):
                self._append([entry])
            self._count()

    def peek(self, run_id, run_dir, read_log=True):
        """The run's entry without waiting for the index: the stored one when it is there and not to be made again,
        else one made now (with the figures of its frame cache's head) and not stored."""
        with self.lock:
            entry = self.entries.get(run_id)
            if entry is not None and run_id not in self.pending:
                return entry
        entry = entry_of(run_dir, read_log=read_log, flies=self._flies)
        entry["frames"] = self._frames_of_cache(entry)
        return _share_conditions(lay_frames(entry))

    def _count(self):
        states = [frames_state(entry) for entry in self.entries.values()]
        self._frames_read, self._frames_to_read = states.count("ready"), states.count("not_read")
        self.order = sorted(self.entries, reverse=True,
                            key=lambda name: (str(self.entries[name]["run"].get("created_utc") or ""), name))

    def state(self):
        """{"runs": the runs of the folder as far as known, "read": those whose entry is made, "building": whether
        entries are still to be made, "frames_read", "frames_to_read": the runs whose frames were read and those
        whose frame file waits for it, "problem": a sentence when the kept list could not be used or kept}."""
        with self.lock:
            runs = len(set(self.entries).union(self.pending))
            return {"runs": runs, "read": runs - len(self.pending), "building": bool(self.pending),
                    "frames_read": self._frames_read, "frames_to_read": self._frames_to_read,
                    "problem": self._write_problem or self._look_problem or self._load_problem}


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


# ---------------------------------------------------------------- the change against a base

def _median(values):
    numbers = sorted(value for value in values if _number(value) is not None)
    if not numbers:
        return None
    middle = len(numbers) // 2
    return numbers[middle] if len(numbers) % 2 else (numbers[middle - 1] + numbers[middle]) / 2.0


def _spread(values):
    """100 x (max - min) / median, None with fewer than two values: how far a build's repeats lie apart."""
    numbers = [value for value in values if _number(value) is not None]
    middle = _median(numbers)
    if len(numbers) < 2 or not middle:
        return None
    return 100.0 * (max(numbers) - min(numbers)) / middle


def _order_key(entry):
    return (str(entry["run"].get("created_utc") or ""), entry["id"])


def _pair(base_conditions, conditions):
    """report.pair_words for two tuples of conditions, remembered: the rows of a table share a handful of them."""
    key = (tuple(base_conditions), tuple(conditions))
    found = _pair_words.get(key)
    if found is None:
        if len(_pair_words) > 10000:
            _pair_words.clear()
        found = _pair_words[key] = report.pair_words(dict(zip(report.KEY_FIELDS, key[0])),
                                                     dict(zip(report.KEY_FIELDS, key[1])))
    return found


def _capped_zones(entry):
    return {zone.get("zone") for zone in entry["zones"] if zone.get("capped")}


def _run_base(entry):
    """An entry as something rows are set against."""
    cells = entry["run"]
    return {"kind": "run", "id": entry["id"], "runner": cells.get("runner"), "build": cells.get("build"),
            "build_label": cells.get("build_label"), "created_utc": cells.get("created_utc"),
            "cond": entry["cond"], "verdict": cells.get("verdict"), "run": cells,
            "zones": {zone.get("zone"): zone for zone in entry["zones"]}, "capped": _capped_zones(entry),
            "spread_fps": None, "spread_p50": None}


def _against(base, spreads=None):
    """What a change was worked out against, for the answer. A build also says how far its flights lie apart, in
    per cent of their median (spread_fps_pct for the frame rate, spread_p50_pct for the median frame time; None
    with one flight): that is the noise a change must clear, where it is more than Compare's 3 %. spreads: the
    figures to take the two from (a zone's, for a zone row); the whole flight's when it is not given."""
    if base["kind"] == "run":
        return {"kind": "run", "id": base["id"], "runner": base["runner"], "build": base["build"],
                "build_label": base["build_label"], "created_utc": base["created_utc"]}
    spreads = base if spreads is None else spreads
    return {"kind": "build", "runner": base["runner"], "build": base["build"], "build_label": base["build_label"],
            "runs": base["runs"], "spread_fps_pct": _rounded(spreads.get("spread_fps"), 1),
            "spread_p50_pct": _rounded(spreads.get("spread_p50"), 1)}


def _compare_row(entry):
    """An entry as a row of report.list_runs, as far as report.latest_repeats reads one."""
    cells = entry["run"]
    status = cells.get("status")
    return {"id": entry["id"], "runner": cells.get("runner"), "verdict": cells.get("verdict"),
            "mode": cells.get("mode"), "start": cells.get("start"), "job": cells.get("job"),
            # A run whose rbench was ended hard still says "running" in its record, which is what Compare reads.
            "status": "running" if status == DID_NOT_END else status}


class Bases:
    """What rows are set against: a run, a build (the medians of the runs Compare takes for it when no run is
    chosen), the run before of the same build, or the build before of the same runner. Made once for a query, from
    the entries."""

    def __init__(self, entries):
        self.entries = entries
        self.by_build, self.place = {}, {}
        for entry in entries.values():
            cells = entry["run"]
            if cells.get("runner") is not None and cells.get("mode") == "route":
                self.by_build.setdefault((cells["runner"], cells.get("build")), []).append(entry)
        for runs in self.by_build.values():
            runs.sort(key=_order_key)
            for place, entry in enumerate(runs):
                self.place[entry["id"]] = place
        self.first_flown = {key: _order_key(runs[0]) for key, runs in self.by_build.items()}
        self._builds = {}

    def run(self, run_id):
        """The run as a base, or None when there is no such run."""
        entry = self.entries.get(run_id) if isinstance(run_id, str) else None
        return _run_base(entry) if entry is not None else None

    def build(self, runner, build):
        """The build as a base: the valid runs, with a frame rate, of the build's last job that has a valid flight;
        None when there is no such run. The runs are chosen by Compare's own function and rule, applied to the
        build's own flights: what report.latest_repeats takes of them when no run is chosen (the newest valid
        flight, one from a save before one that started a new game, and the other finished runs of that flight's
        job), and of those, as report.compare_data does, the valid ones with a frame rate, without a repeat whose
        blocking conditions differ from the others'. Not every flight of the build ever flown: an old job at
        another frame rate would move the median and widen the noise. Each figure is the median of those runs,
        and the spread of their frame rates and median frame times is the noise a change must clear.

        The Compare tab applies the rule to all flights of a runner at once, so with no run ticked it can show
        something else for the same build in two corners (docs/method.md, section 6, tells both): the runner's
        newest job holds only runs of this build that cannot be used, beside good runs of another build (Compare:
        not ranked; here: the build's last job that has a valid flight), or the build started a new game in the
        newest job, beside another build that flew from a save there, after it flew from a save in an older job
        (Compare: its new-game runs; here: its runs from a save)."""
        key = (runner, build)
        if key in self._builds:
            return self._builds[key]
        flights = self.by_build.get(key, [])
        taken = set(report.latest_repeats([_compare_row(entry) for entry in reversed(flights)]))   # newest first
        used = [entry for entry in flights if entry["id"] in taken and entry["run"].get("verdict") in VALID
                and _number(entry["run"].get("fps")) is not None]
        found = None
        if used:
            # Compare's rule for repeats that were not flown alike. What the kept ones record between them stands
            # for the build: a flight that does not record its weather does not hide the weather of the others.
            keys = [dict(zip(report.KEY_FIELDS, entry["cond"])) for entry in used]
            kept = report.agreeing(keys)
            shared = report.shared_key([keys[place] for place in kept])
            used = [used[place] for place in kept]
            by_zone = {}
            for entry in used:
                for zone in entry["zones"]:
                    by_zone.setdefault(zone.get("zone"), []).append(zone)

            def figures(rows):
                return {"fps": _median(row.get("fps") for row in rows),
                        "p50_ms": _median(row.get("p50_ms") for row in rows),
                        "low_1pct_fps": _median(row.get("low_1pct_fps") for row in rows),
                        "spread_fps": _spread([row.get("fps") for row in rows]),
                        "spread_p50": _spread([row.get("p50_ms") for row in rows])}
            whole = figures([entry["run"] for entry in used])
            found = {"kind": "build", "runner": runner, "build": build,
                     "build_label": used[0]["run"].get("build_label"), "runs": len(used),
                     "cond": tuple(shared.get(field) for field in report.KEY_FIELDS),
                     "verdict": "valid", "run": whole, "spread_fps": whole["spread_fps"],
                     "spread_p50": whole["spread_p50"],
                     "zones": {number: figures(rows) for number, rows in by_zone.items()},
                     "capped": set().union(*[_capped_zones(entry) for entry in used])}
        self._builds[key] = found
        return found

    def previous(self, entry):
        """The run before this one of the same runner build, or None."""
        place = self.place.get(entry["id"])
        if not place:
            return None
        return _run_base(self.by_build[(entry["run"].get("runner"), entry["run"].get("build"))][place - 1])

    def build_before(self, entry):
        """The build before: of the builds of the same runner that were first flown before this run's build was
        and have a valid flight to set rows against, the one first flown the latest. Runs without a recorded build
        are no build, and a build without a valid flight gives nothing to stand against: both are passed over, or
        one such run between two builds would leave every row of the newer build without a change. None when no
        earlier build is left."""
        runner, build = entry["run"].get("runner"), entry["run"].get("build")
        mine = self.first_flown.get((runner, build))
        if mine is None:
            return None
        earlier = [(first, key) for key, first in self.first_flown.items()
                   if key[0] == runner and key[1] not in (None, NO_BUILD) and first < mine]
        for _first, key in sorted(earlier, key=lambda item: item[0], reverse=True):
            found = self.build(*key)
            if found is not None:
                return found
        return None


def _verdict_words(cells):
    """What is wrong with a run, in the word of its badge (RB.verdictBadge): it failed, was aborted or did not end;
    else its verdict."""
    ended = {"failed": "failed", "aborted": "was aborted", DID_NOT_END: "did not end"}.get(cells.get("status"))
    return ended or "is " + str(cells.get("verdict") or "invalid").replace("_", " ")


def _why(base, entry, zone):
    """The sentences that must stand beside a change of `entry` against `base` (of one zone, or of the run)."""
    if (base["run"] if zone is None else base["zones"].get(zone)) is None:
        return ["The base did not fly zone %s." % zone]
    why = []
    words = _pair(base["cond"], entry["cond"])
    if not words["together"]:
        why.append(words["text"])
    if entry["run"].get("verdict") not in VALID:
        why.append("This run %s: Compare would leave it out." % _verdict_words(entry["run"]))
    if base["kind"] == "run" and base["verdict"] not in VALID:
        why.append("The base run %s: Compare would leave it out." % _verdict_words(base["run"]))
    capped = _capped_zones(entry) | base["capped"]
    if capped and (zone is None or zone in capped):     # a run row: any of its zones, or of the base's
        why.append(CAPPED)
    return why


def against_base(base_entry, entry, zone=None):
    """What must be said when a run is set against a base run, without any figure: {"marked", "why": [sentences]}.
    The sentences are those a change of the table carries: the two would not be ranked together by Compare, one of
    them is invalid, the game's 60 fps limit shaped the flight, the base did not fly the zone."""
    if not base_entry or not entry or "run" not in base_entry or "run" not in entry \
            or base_entry.get("id") == entry.get("id"):
        return {"marked": False, "why": []}
    why = _why(_run_base(base_entry), entry, zone)
    return {"marked": bool(why), "why": why}


def _percent(value, base):
    value, base = _number(value), _number(base)
    return round(100.0 * (value - base) / base, 2) if value and base and value > 0 and base > 0 else None


def change_of(cells, entry, zone, base):
    """The change of one row against a base: {"fps_pct", "p50_pct", "low_pct", "word", "marked", "why", "against"}.

    cells: the row's own figures (the run's, or one zone's); zone: the row's zone, None for a run row; base: what
    Bases gives, or None when there is nothing to set the row against. The three figures are 100 x (row - base) /
    base with 2 decimals, None where one is missing. The word is report.pair_reading's. marked says that why holds
    a sentence. against is _against's: for a build with the noise of its flights in this row's zone (a zone row) or
    in the whole flight (a run row)."""
    if base is None:
        # A timed run records a scene somebody played: it is in no build's flights and has no run before it.
        why = TIMED_ALONE if entry["run"].get("mode") == "timed" else NOTHING_TO_SET_AGAINST
        return {"fps_pct": None, "p50_pct": None, "low_pct": None, "word": None, "marked": True, "why": [why],
                "against": None}
    figures = base["run"] if zone is None else base["zones"].get(zone)
    against = _against(base, (figures or {}) if base["kind"] == "build" else None)
    if base["kind"] == "run" and base["id"] == entry["id"]:
        return {"fps_pct": 0.0, "p50_pct": 0.0, "low_pct": 0.0, "word": "the base", "marked": False, "why": [],
                "against": against}
    why = _why(base, entry, zone)
    if figures is None:
        return {"fps_pct": None, "p50_pct": None, "low_pct": None, "word": None, "marked": True, "why": why,
                "against": against}
    # The noise of a build's repeats: of the zone for a zone row, of the whole flight for a run row.
    spreads = figures if base["kind"] == "build" else base
    reading = report.pair_reading(figures, cells, spreads.get("spread_fps"), spreads.get("spread_p50"))
    return {"fps_pct": _round(reading["fps_pct"]), "p50_pct": _round(reading["p50_pct"]),
            "low_pct": _percent(cells.get("low_1pct_fps"), figures.get("low_1pct_fps")), "word": reading["word"],
            "marked": bool(why), "why": why, "against": against}


def _round(value):
    return round(value, 2) if _number(value) is not None else None


# ---------------------------------------------------------------- the query

def _cell(entry, zone, ident):
    """The cell of a column in a run row (zone None) or in a zone row."""
    place = _COND_PLACE.get(ident)
    if place is not None:
        return report.shown_condition(report.KEY_FIELDS[place], entry["cond"][place])
    level = COLUMN[ident]["level"]
    if zone is None:
        if level == "zone":
            return None
        if ident == "spark_ms":         # of a run: its zones' tiny lines one after the other
            return [value for item in entry["zones"] for value in (item.get("spark_ms") or [])] or None
        return entry["run"].get(ident)
    return entry["run"].get(ident) if level == "run" else zone.get(ident)


def _unknown(value):
    return value is None or value == "" or value == []


def _checked_filter(item):
    """(column id, word, value) of one filter, or UsageError."""
    if not isinstance(item, dict) or set(item) - {"key", "op", "value"}:
        raise UsageError("a filter needs key (a column), op (a word) and value")
    key, op, value = item.get("key"), item.get("op"), item.get("value")
    if not isinstance(key, str) or key not in COLUMN:
        raise UsageError("there is no column %r" % (key,))
    kind = COLUMN[key]["type"]
    if not isinstance(op, str) or op not in OPS[kind]:
        raise UsageError("%s cannot be filtered with %r (it takes: %s)" % (key, op, ", ".join(OPS[kind]) or "nothing"))
    if op in ("known", "unknown"):
        return key, op, None
    if op == "between":
        if not isinstance(value, list) or len(value) != 2:
            raise UsageError("%s between needs a list of two values" % key)
        values = value
    elif op == "in":
        if not isinstance(value, list) or not 1 <= len(value) <= MAX_IN_VALUES:
            raise UsageError("%s in needs a list of 1 to %d texts" % (key, MAX_IN_VALUES))
        values = value
    else:
        values = [value]
    for single in values:
        if kind == "number" and _number(single) is None:
            raise UsageError("%s %s needs a number, not %s" % (key, op, _said(single)))
        if kind in ("text", "time") and not isinstance(single, str):
            raise UsageError("%s %s needs text, not %s" % (key, op, _said(single)))
        if kind == "bool" and not isinstance(single, bool):
            raise UsageError("%s is needs true or false, not %s" % (key, _said(single)))
        if kind == "list" and (isinstance(single, bool) or not isinstance(single, (str, int))):
            raise UsageError("%s %s needs one value, not %s" % (key, op, _said(single)))
    return key, op, value


def _passes(value, op, wanted, kind):
    """Whether a cell passes a filter. A cell that is unknown (None, "" or an empty list) passes "unknown" and no
    other word, but for a list that holds nothing: it does not hold the value either ("has_not")."""
    if op in ("known", "unknown"):
        return _unknown(value) == (op == "unknown")
    if kind == "list":
        held = [str(item) for item in value] if isinstance(value, list) else []
        return (str(wanted) in held) == (op == "has")
    if _unknown(value):
        return False
    if kind == "bool":
        return bool(value) == wanted
    if kind == "text":
        text = str(value)
        if op == "contains":
            return wanted.lower() in text.lower()
        return {"is": text == wanted, "is_not": text != wanted, "in": text in wanted}[op]
    if kind == "time":
        # Compared as text, each stamp cut to the length of what was asked: "until 2026-12-01" holds that whole day.
        text = str(value)
        low, high = (wanted if op == "between" else (wanted, wanted))
        return (op == "le" or text[:len(low)] >= low) and (op == "ge" or text[:len(high)] <= high)
    if _number(value) is None:
        return False
    if op == "between":
        return wanted[0] <= value <= wanted[1]
    return {"gt": value > wanted, "ge": value >= wanted, "lt": value < wanted, "le": value <= wanted,
            "eq": value == wanted, "ne": value != wanted}[op]


def _sort_value(value, kind):
    """What a cell is sorted by, or None for a cell that is unknown: those come last in both directions."""
    if _unknown(value):
        return None
    if kind == "number":
        return _number(value)
    if kind == "bool":
        return 1 if value else 0
    if kind == "list":
        return ", ".join(str(item) for item in value).lower() if isinstance(value, list) else None
    return str(value).lower()


def _whole_number(request, name, default):
    value = request.get(name)
    value = default if value is None else value
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise UsageError("%s must be a whole number of 0 or more" % name)
    return value


def _checked_query(request):
    """The parts of a table query, each checked: (rows, columns, filters, needle, sort, offset, limit, base, runs)."""
    if not isinstance(request, dict):
        raise UsageError("a table query must be a JSON object")
    unknown = sorted(set(request) - {"rows", "columns", "filters", "q", "sort", "offset", "limit", "base", "runs"})
    if unknown:
        raise UsageError("unknown key(s) in the query: %s" % ", ".join(str(name) for name in unknown))
    rows = request.get("rows") or "runs"
    if rows not in ("runs", "zones"):
        raise UsageError("rows must be runs or zones")
    columns = request.get("columns") or DEFAULT_COLUMNS[rows]
    if not isinstance(columns, list) or len(columns) > len(COLUMNS):
        raise UsageError("columns must be a list of at most %d column ids" % len(COLUMNS))
    for ident in columns:
        if not isinstance(ident, str) or ident not in COLUMN:
            raise UsageError("there is no column %r" % (ident,))
    filters = request.get("filters") or []
    if not isinstance(filters, list) or len(filters) > MAX_FILTERS:
        raise UsageError("filters must be a list of at most %d filters" % MAX_FILTERS)
    filters = [_checked_filter(item) for item in filters]
    needle = request.get("q")
    if needle is not None and not isinstance(needle, str):
        raise UsageError("q must be text")
    sort = request.get("sort") or [{"key": "created_utc", "dir": "desc"}]
    if not isinstance(sort, list) or len(sort) > MAX_SORT:
        raise UsageError("sort must be a list of at most %d entries" % MAX_SORT)
    for item in sort:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or item["key"] not in COLUMN \
                or item.get("dir") not in ("asc", "desc"):
            raise UsageError("a sort entry needs key (a column) and dir (asc or desc)")
        if COLUMN[item["key"]]["type"] == "series":
            raise UsageError("%s cannot be sorted by" % item["key"])
    offset = _whole_number(request, "offset", 0)
    limit = min(_whole_number(request, "limit", DEFAULT_LIMIT), MAX_LIMIT)
    base = request.get("base")
    if base is not None and (not isinstance(base, dict)
                             or base.get("kind") not in ("run", "build", "previous", "build_before")):
        raise UsageError("base must be a run, a build, previous or build_before")
    if base is not None and base["kind"] == "build" and not (
            isinstance(base.get("runner"), str) and isinstance(base.get("build"), str)):
        raise UsageError("base: runner and build must be a runner id and a build key")
    runs = request.get("runs")
    if runs is not None and (not isinstance(runs, list) or len(runs) > MAX_RUNS_ASKED
                             or not all(isinstance(item, str) for item in runs)):
        raise UsageError("runs must be a list of at most %d run ids" % MAX_RUNS_ASKED)
    needs_base = [key for key, _op, _value in filters if key in CHANGE_COLUMNS] + [
        item["key"] for item in sort if item["key"] in CHANGE_COLUMNS]
    if needs_base and base is None:
        raise UsageError("a change against the base can only be filtered or sorted by when a base is chosen")
    return rows, columns, filters, (needle or "").strip().lower(), sort, offset, limit, base, runs


def _scene(entry):
    """The scene a timed run recorded, as the player named it; None for a flight of the route. (An entry kept from
    before this was told has it in the one part a timed run has.)"""
    cells = entry["run"]
    if cells.get("mode") != "timed":
        return None
    return cells.get("scene") or next((zone.get("zone_name") for zone in entry["zones"] if zone.get("zone_name")),
                                      None)


def _notes(columns, shown, unlisted=0):
    """The sentences the rows of an answer need, each once. shown: (entry, zone) of each row. unlisted: how many
    folders of the runs folder have a name that is no run's."""
    asked = set(columns)
    notes = [NOTE_ODD_NAMES % (ODD_NAME if unlisted == 1 else ODD_NAMES % unlisted)] if unlisted else []
    if asked & set(FRAME_COLUMNS + ("spark_ms",)) and any(frames_state(entry) == "not_read" for entry, _ in shown):
        notes.append(NOTE_FRAMES)
    if asked & set(LOG_COLUMNS):
        if any(not entry.get("log_read", True) for entry, _zone in shown):
            notes.append(NOTE_LOG_LATER)
        # A measured row whose log was read and gave no report: nobody knows what was built there.
        figures = [entry["run"] if zone is None else zone for entry, zone in shown if entry.get("log_read", True)]
        if any(cells.get("fps") is not None and cells.get("shader_reports") is None for cells in figures):
            notes.append(NOTE_NO_REPORT)
    if any(zone is not None and zone.get("few_frames") for _entry, zone in shown):
        notes.append(NOTE_FEW_FRAMES)
    if any(zone is not None and any(name in asked and zone.get(name) is None for name in ZONE_MEMORY_COLUMNS)
           for _entry, zone in shown):
        notes.append(NOTE_OLD_MEMORY)
    return notes


def query(index, request):
    """The rows of the table (rbench-advanced-table-1), from the index as it is: nothing is read here.

    request: {"rows": "runs" | "zones", "columns": [ids], "filters": [{"key", "op", "value"}] (all must hold),
    "q": text looked for in label, build, runner and run id, "sort": [{"key", "dir": "asc" | "desc"}], "offset",
    "limit", "base": {"kind": "run", "id"} | {"kind": "build", "runner", "build"} | {"kind": "previous"} |
    {"kind": "build_before"} | None, "runs": [ids] | None (only these runs)}. Every part may be left out.

    A cell that is None, "" or an empty list is unknown: it sorts last in both directions. Rows that are equal in
    what is sorted by stay newest run first, then by pass. Every row says what kind of run it is of ("mode":
    "route" or "timed") and, for a timed run, the scene that was played ("scene"): a timed run has one part, and
    that is no zone of the route. With a base every row carries "change" (change_of), and
    "base" says what the request's base was understood as. UsageError for a query that cannot be answered as asked,
    NotFound for a base that is not there: a run without a folder, or a build without a valid flight once every
    run is read (while runs are still to be read, rows have nothing to be set against yet)."""
    rows_kind, columns, filters, needle, sort, offset, limit, asked, only = _checked_query(request)
    with index.lock:
        entries, order = dict(index.entries), list(index.order)
    state = index.state()
    bases = Bases(entries) if asked is not None else None
    fixed, said = None, {"kind": asked["kind"]} if asked else None
    if asked is not None and asked["kind"] == "run":
        fixed = bases.run(asked.get("id"))
        folder = report.find_run(index.runs_dir, asked.get("id")) if fixed is None else None
        if folder is not None:
            # The run is there and its entry is still to be made: it is made for this answer, without its log.
            fixed = _run_base(index.peek(asked["id"], folder, read_log=False))
        if fixed is None:
            raise NotFound("no run %r" % (asked.get("id"),))
        said = _against(fixed)
    elif asked is not None and asked["kind"] == "build":
        fixed = bases.build(asked.get("runner"), asked.get("build"))
        if fixed is not None:
            said = _against(fixed)
        elif state["building"]:
            # Its flights may be among the runs that are still to be read: nothing is said of it yet.
            said = {"kind": "build", "runner": asked.get("runner"), "build": asked.get("build"), "build_label": None,
                    "runs": 0, "spread_fps_pct": None, "spread_p50_pct": None}
        else:
            raise NotFound("The build %s of %s has no valid flight to set rows against."
                           % (asked.get("build"), asked.get("runner")))

    def change_for(entry, zone):
        if asked["kind"] in ("run", "build"):
            base = fixed
        else:
            base = bases.previous(entry) if asked["kind"] == "previous" else bases.build_before(entry)
        return change_of(entry["run"] if zone is None else zone, entry, None if zone is None else zone.get("zone"),
                         base)

    def cell(row, ident):
        entry, zone, change = row
        if ident in CHANGE_COLUMNS:
            return change[CHANGE_COLUMNS[ident]] if change is not None else None
        return _cell(entry, zone, ident)

    early = asked is not None and any(key in CHANGE_COLUMNS for key in
                                      [key for key, _op, _value in filters] + [item["key"] for item in sort])
    chosen = set(only) if only is not None else None
    total, matched = 0, []
    for name in order:                  # newest first: the order of rows that are equal in what is sorted by
        entry = entries.get(name)
        if entry is None or (chosen is not None and name not in chosen):
            continue
        cells = entry["run"]
        found = not needle or needle in name.lower() or any(
            needle in str(cells.get(key) or "").lower() for key in ("label", "build_label", "runner_name", "runner"))
        for zone in ([None] if rows_kind == "runs" else entry["zones"]):
            total += 1
            if not found:
                continue
            row = (entry, zone, change_for(entry, zone) if early else None)
            if all(_passes(cell(row, key), op, wanted, COLUMN[key]["type"]) for key, op, wanted in filters):
                matched.append(row)
    if sort != [{"key": "created_utc", "dir": "desc"}]:
        for item in reversed(sort):     # the last key first: each sort keeps the order of rows that are equal
            kind = COLUMN[item["key"]]["type"]
            keyed = [(_sort_value(cell(row, item["key"]), kind), row) for row in matched]
            known = [pair for pair in keyed if pair[0] is not None]
            known.sort(key=lambda pair: pair[0], reverse=item["dir"] == "desc")
            matched = [row for _value, row in known] + [row for value, row in keyed if value is None]
    data, shown = [], []
    for entry, zone, change in matched[offset:offset + limit]:
        cells = entry["run"]
        if asked is not None and change is None:
            change = change_for(entry, zone)
        row = (entry, zone, change)
        answer = {"key": entry["id"] if zone is None else "%s#%s" % (entry["id"], zone.get("pass")),
                  "run": entry["id"], "zone": None if zone is None else zone.get("zone"),
                  "pass": None if zone is None else zone.get("pass"), "runner": cells.get("runner"),
                  "verdict": cells.get("verdict"), "status": cells.get("status"),
                  "mode": cells.get("mode"), "scene": _scene(entry),
                  "frames_state": frames_state(entry), "problem": entry.get("problem"),
                  "cells": [cell(row, ident) for ident in columns]}
        if asked is not None:
            answer["change"] = change
        data.append(answer)
        shown.append((entry, zone))
    return {"schema": "rbench-advanced-table-1", "rows": rows_kind, "total": total, "matched": len(matched),
            "offset": offset, "limit": limit, "columns": [dict(COLUMN[ident]) for ident in columns], "data": data,
            "base": said, "index": state, "notes": _notes(columns, shown, getattr(index, "unlisted", 0))}


# ---------------------------------------------------------------- one run for the chart

def _read_json(path):
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _rounded(value, digits=3):
    return round(value, digits) if _number(value) is not None else None


def run_view(index, run_id, run_dir, header, read_log=True):
    """One run for the chart (rbench-advanced-run-1): its passes, the steps of its start, the state of its frames.
    header: the head of the run's fresh frame cache, or None. No frame file is read, and the index is not waited
    for: the run's entry comes through index.peek.

    The passes are every planned pass and every pass seen in the events, so a run without figures is answered too.
    A pass's median_ms, stutters, stutter_over_ms and worst (its longest frames as [second, ms]) come from the
    cache's head and are None without it; frames is the head's count, else the count of the analysis. start: the
    steps of the start with the seconds since the game was started (at_s) and since the step before that was
    reached (took_s), None for a step that was not reached.

    mode says what kind of run it is: "route" (a flight of the route) or "timed" (a recording of a game somebody
    played; scene is the name the player gave it). A timed run has one pass, which is no zone of the route, and
    rbench started no game for it: its start holds the steps a recording has, counted from the capture's start."""
    entry = index.peek(run_id, run_dir, read_log)
    cells = _dict(entry.get("run"))
    run = _read_json(os.path.join(run_dir, "run.json"))
    try:
        rows = scenario.pass_status(scenario.read_events(os.path.join(run_dir, "scenario.jsonl")), run.get("passes"))
    except Exception:                   # a damaged event file: the run is shown without passes
        rows = []
    timeline, hz = _dict(run.get("timeline_qpc")), _number(run.get("qpc_hz"))
    timed = report.is_timed_run(run)
    zero = _ticks(timeline.get("capture_started" if timed else "runner_started"))
    by_pass = {zone.get("pass"): zone for zone in entry.get("zones") or []}
    cached = {one.get("pass"): one for one in _dicts(_dict(header).get("passes"))}
    passes = []
    for row in rows:
        one, zone = cached.get(row["pass"], {}), by_pass.get(row["pass"], {})
        start, rate = _ticks(row["start_qpc"]), _number(row["qpc_hz"]) or hz
        length = (row["end_qpc"] - row["start_qpc"]) / float(rate) if row["complete"] and rate else None
        passes.append({
            "pass": row["pass"], "zone": row["zone"], "name": row["name"], "measured": row["measured"],
            "planned_s": row["seconds"], "duration_s": _rounded(length), "complete": row["complete"],
            "reason": row["reason"],
            "since_start_s": _rounded((start - zero) / float(hz)) if start and zero and hz else None,
            "fps": zone.get("fps"),
            "frames": one.get("frames") if one.get("frames") is not None else zone.get("frames"),
            "median_ms": _rounded(one.get("median_ms")), "stutters": one.get("stutters"),
            "stutter_over_ms": _rounded(one.get("stutter_over_ms")), "worst": one.get("worst")})
    stamps = dict(timeline, first_flight=min((row["start_qpc"] for row in rows if _ticks(row["start_qpc"])),
                                             default=None))
    steps, before = [], None
    for name, text in (TIMED_STEPS if timed else START_STEPS):
        ticks = _ticks(stamps.get(name))
        at_s = _rounded((ticks - zero) / float(hz)) if ticks and zero and hz else None
        steps.append({"step": name, "text": text, "at_s": at_s,
                      "took_s": _rounded(at_s - before) if at_s is not None and before is not None else None})
        before = at_s if at_s is not None else before
    state = frames_state(entry)
    if header is not None and state != "live":
        state = "ready"
    elif state == "ready":
        state = "not_read"              # the figures are known, the frames themselves would have to be read again
    problems = _dict(header).get("problems")
    return {"schema": "rbench-advanced-run-1", "run": run_id, "status": cells.get("status"),
            "mode": "timed" if timed else "route", "scene": _scene(entry) if timed else None,
            "verdict": cells.get("verdict"), "runner": cells.get("runner"), "runner_name": cells.get("runner_name"),
            "build_label": cells.get("build_label"), "label": cells.get("label"),
            "created_utc": cells.get("created_utc"), "frames_state": state,
            "frames_problem": str(problems[0]) if header is not None and not header.get("usable") and problems
            else None,
            "practice_speed": _number(_dict(run.get("fake")).get("speed")), "passes": passes, "start": steps,
            "memory": {"looks": cells.get("memory_looks") or 0, "peaks": memory.of_run(run)}}
