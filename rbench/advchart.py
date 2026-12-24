# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What the Advanced tab draws of a run's frames: candles at any stretch length, single frames, the parts of a whole
flight, and runs laid over each other with their difference.

The input is an advcache.Frames; nothing here opens a file. Frame i is the interval that ended at present i.

    scope   ("pass", n) | ("lap", "warm" | "measured") | ("run",)
    step    one of LADDER_S, counted in whole counter ticks, so that the same stretches come out on every PC and
            two runs lie on one grid

Built so far: the scopes with their parts and time axis (span_of), the stretches of a part and their joining
rule (step_ticks_of, stretch_count, pick_step) and one stretch's figures (candle_of). Not built yet (STUB below
says so): candles, frame_line, pass_of_zone and overlay.
Standard library only.
"""
from . import stats

# The charts are not built: candles(), frame_line() and overlay() answer as for a run without a frame file. The
# package that builds them takes this line out.
STUB = True

LADDER_S = (0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
DEFAULT_CANDLES = 240
MAX_CANDLES = 2000
MAX_FRAMES = 6000
MAX_OVERLAY = 4
OVERLAY_MIN_STEP_S = 1.0        # the difference between two runs is never shown finer than this
PLACE_TOLERANCE_S = 0.5         # how far two runs can be apart on the route at the same second
LENGTH_TOLERANCE_S = 1.0        # flights whose lengths differ by more were not flown at the same speed
UNUSUAL = 8                     # rows of "seconds that stand out" for one pair of runs, at most
STANDS_OUT_FACTOR = 5.0         # times the usual distance from the usual difference
STANDS_OUT_MIN_PCT = 3.0        # per cent of the base's median frame time of the zone: the noise rule's 3 %
NO_FRAME_FILE = "This run has no frame file, so there are no frames to show."


class UsageError(ValueError):
    """What was asked for cannot be drawn (api.translate answers 400 by the class's name)."""


class NotFound(Exception):
    """The run has no such pass, lap or frames (404 by the class's name)."""


# ---------------------------------------------------------------- spans: which part of the capture is asked for

def _tail_first(entry):
    """The first frame after a pass: the one that ended at the first present after the pass's window."""
    return max(entry["hi"], entry["lo"] + 1)


def span_of(frames, scope, capture_started=None):
    """{"scope", "origin", "origin_qpc", "start_qpc", "end_qpc", "parts"} for a scope.

    One pass counts its seconds from the pass's own start mark (origin "pass_start"), a lap from its first
    flight's start ("lap_start"), the whole flight from the start of the frame capture when capture_started (a
    counter stamp of run.json) is above 0 and not after the first frame ("capture_start"), else from the first
    frame ("first_frame").

    A part is {"kind": "pass" | "between" | "before" | "after" | "all", "pass", "zone", "name", "measured",
    "start_qpc", "end_qpc", "first", "end"}; first and end are an index range into frames.qpc. Every frame of the
    span is in exactly one part. A pass holds the frames rbench's figures count (both presents inside its
    window); the frame during which a flight began is counted with the time before it."""
    if not frames.usable:
        problems = frames.header.get("problems") or []
        raise NotFound("The frame file of this run cannot be used%s" % (": " + problems[0] if problems else "."))
    qpc = frames.qpc
    count = len(qpc)
    passes = sorted(frames.passes, key=lambda entry: entry["start_qpc"])

    def pass_part(entry):
        first = min(count, entry["lo"] + 1)
        return {"kind": "pass", "pass": entry["pass"], "zone": entry["zone"], "name": entry["name"],
                "measured": entry["measured"], "start_qpc": entry["start_qpc"], "end_qpc": entry["end_qpc"],
                "first": first, "end": max(first, entry["hi"])}

    def gap(kind, start_qpc, end_qpc, first, end):
        first = max(1, min(count, first))
        return {"kind": kind, "pass": None, "zone": None, "name": "", "measured": False, "start_qpc": start_qpc,
                "end_qpc": end_qpc, "first": first, "end": max(first, min(count, end))}

    if scope[0] == "pass":
        entry = frames.pass_entry(scope[1])
        if entry is None:
            raise NotFound("This run has no pass %s." % scope[1])
        return {"scope": "pass", "origin": "pass_start", "origin_qpc": entry["start_qpc"],
                "start_qpc": entry["start_qpc"], "end_qpc": entry["end_qpc"], "parts": [pass_part(entry)]}
    if scope[0] == "lap":
        measured = scope[1] == "measured"
        chosen = [entry for entry in passes if entry["measured"] == measured]
        if not chosen:
            raise NotFound("This run has no %s." % ("measured lap" if measured else "warm lap"))
        parts = []
        for index, entry in enumerate(chosen):
            if index:
                before = chosen[index - 1]
                parts.append(gap("between", before["end_qpc"], entry["start_qpc"], _tail_first(before),
                                 entry["lo"] + 1))
            parts.append(pass_part(entry))
        return {"scope": "lap", "origin": "lap_start", "origin_qpc": chosen[0]["start_qpc"],
                "start_qpc": chosen[0]["start_qpc"], "end_qpc": chosen[-1]["end_qpc"], "parts": parts}
    if not count:
        raise NotFound("This run has no frames.")
    first_qpc, last_qpc = qpc[0], qpc[-1]
    known = isinstance(capture_started, int) and not isinstance(capture_started, bool)
    origin = capture_started if known and 0 < capture_started <= first_qpc else None
    parts = []
    if not passes:
        parts.append(gap("all", first_qpc, last_qpc, 1, count))
    for index, entry in enumerate(passes):
        if index == 0:
            parts.append(gap("before", first_qpc, entry["start_qpc"], 1, entry["lo"] + 1))
        else:
            before = passes[index - 1]
            parts.append(gap("between", before["end_qpc"], entry["start_qpc"], _tail_first(before),
                             entry["lo"] + 1))
        parts.append(pass_part(entry))
    if passes:
        parts.append(gap("after", passes[-1]["end_qpc"], last_qpc, _tail_first(passes[-1]), count))
    return {"scope": "run", "origin": "capture_start" if origin else "first_frame",
            "origin_qpc": origin or first_qpc, "start_qpc": min(first_qpc, origin or first_qpc),
            "end_qpc": last_qpc, "parts": parts}


# ---------------------------------------------------------------- the stretches of a part

def step_ticks_of(step_s, hz):
    """A step in whole counter ticks: at least one."""
    return max(1, int(round(step_s * hz)))


def stretch_count(length_ticks, step_ticks):
    """How many stretches a part of length_ticks has: whole steps, and a last one for what is left over, unless
    that is shorter than half a step: then it is joined to the stretch before it."""
    if length_ticks <= 0:
        return 0
    whole, rest = divmod(length_ticks, step_ticks)
    if whole == 0:
        return 1
    return whole if rest * 2 < step_ticks else whole + 1


def pick_step(length_s, want):
    """The shortest step of the ladder that cuts length_s seconds into at most `want` stretches; the longest
    step when none does."""
    want = max(1, int(want))
    for step_s in LADDER_S:
        if length_s <= step_s * want:
            return step_s
    return LADDER_S[-1]


def candle_of(values_ms, never_shown=0, median_ms=None):
    """The ten figures of one stretch from its frame times (ms, in time order):

    {"n", "min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms", "never_shown", "stutters", "stutter_lost_ms"}

    The percentiles are nearest ranks inside the stretch, the mean is the plain sum over n; every ms figure has 3
    decimals. never_shown is handed through: how many frames of the stretch never reached the screen. median_ms
    is the median the stutter rule uses (in a pass: the pass's own): stutters counts the frames that are stutters
    by stats.is_stutter, stutter_lost_ms adds up what each of them took beyond that median. Both are None when
    median_ms is None (between flights there is no zone). A stretch without a frame has n 0 and None in its six
    frame-time figures. The live view makes its measured candles with this function too."""
    count = len(values_ms)
    out = {"n": count, "min_ms": None, "p25_ms": None, "p50_ms": None, "p75_ms": None, "max_ms": None,
           "mean_ms": None, "never_shown": never_shown, "stutters": None, "stutter_lost_ms": None}
    if median_ms is not None:
        found = [value for value in values_ms if stats.is_stutter(value, median_ms)]
        out["stutters"] = len(found)
        out["stutter_lost_ms"] = round(stats.naive_sum(value - median_ms for value in found), 3)
    if not count:
        return out
    ordered = sorted(values_ms)
    out.update(min_ms=round(ordered[0], 3), p25_ms=round(stats.nearest_rank(ordered, 0.25), 3),
               p50_ms=round(stats.nearest_rank(ordered, 0.5), 3), p75_ms=round(stats.nearest_rank(ordered, 0.75), 3),
               max_ms=round(ordered[-1], 3), mean_ms=round(stats.naive_sum(values_ms) / count, 3))
    return out


# ---------------------------------------------------------------- the charts (not built yet)

def candles(frames, scope, step_s=None, from_s=None, to_s=None, want=DEFAULT_CANDLES, capture_started=None):
    """One candle per stretch of a scope (rbench-advanced-candles-1)."""
    raise NotFound(NO_FRAME_FILE)


def frame_line(frames, scope, from_s, to_s, capture_started=None):
    """Every frame of a small window (rbench-advanced-frames-1)."""
    raise NotFound(NO_FRAME_FILE)


def pass_of_zone(frames, zone, lap="measured"):
    """The head's entry of the pass that flew a zone in a lap, or None."""
    return None


def overlay(runs, zone, lap="measured", step_s=None, base=0, from_s=None, to_s=None, want=DEFAULT_CANDLES):
    """Up to four runs on one zone's time axis (rbench-advanced-overlay-1). runs: [{"id", "frames", "camera",
    "verdict", "status", "against_base"}]; base: the place in runs of the run the others are set against."""
    raise NotFound(NO_FRAME_FILE)
