# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What the Advanced tab draws of a run's frames: candles at any stretch length, single frames, the parts of a whole
flight, and runs laid over each other with their difference.

The input is an advcache.Frames; nothing here opens a file. Frame i is the interval that ended at present i.

    scope   ("pass", n) | ("lap", "warm" | "measured") | ("run",)
    step    one of LADDER_S, counted in whole counter ticks, so that the same stretches come out on every PC and
            two runs lie on one grid

    candles      one candle per stretch: the shortest and the longest frame, the middle half, the median, how
                 many frames never reached the screen, how many are stutters and what those took
    frame_line   every frame of a small window
    overlay      up to four runs on one zone's seconds, each one's difference to a base run, and the seconds in
                 which that difference stands out from the usual one

Every part of a span is cut into stretches from its own start, so a candle never mixes a flight with the wait
before it. A stretch left over at a part's end is joined to the one before it when it is shorter than half a
stretch. Every figure is worked out here and tested here; the page only draws. Standard library only.
"""
import bisect

from . import stats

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
ONLY_ONE_KEPT = 16              # stretches in which only one of two runs stuttered: so many are listed at most
LABELS = "ABCD"                 # the runs of an overlay, in the order asked
WARM_NOTE = "warm lap: not measured"
SECONDS_MAX = 366 * 86400.0     # the seconds of a window that is asked for are held inside this
PLACE_KNOWN = "The same second is about the same place on the route in every run: to within half a second."
PLACE_NOT_PROVEN = ("The camera checks of this flight did not pass or could not be decided, so it is not proven that "
                    "the same second is the same place.")
# What the chart says when no run on it has a proven place: the sentence above would be true of nothing there.
PLACE_NONE_PROVEN = ("It is not proven that the same second is the same place in these runs: their camera checks did "
                     "not pass or could not be decided.")
# A timed run records a game somebody played by hand: it has no route and no camera checks.
PLACE_TIMED = "A timed run is played by hand, so the same second is not the same place as in another run."
PLACE_ALL_TIMED = "These are timed runs, played by hand: the same second is not the same place in them."
# The figures candle_of gives for a stretch, and the lists a candles answer holds side by side.
CANDLE_FIGURES = ("n", "min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms", "never_shown", "stutters",
                  "stutter_lost_ms")
CANDLE_LISTS = ("part", "s", "len_s") + CANDLE_FIGURES + ("fps",)
USUAL_RANKS = (("p01_ms", 0.01), ("p05_ms", 0.05), ("p25_ms", 0.25), ("p50_ms", 0.5), ("p75_ms", 0.75),
               ("p95_ms", 0.95), ("p99_ms", 0.99))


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


# ---------------------------------------------------------------- candles

def _window(span, hz, from_s, to_s):
    """(from, to) in counter ticks of the seconds asked for on the span's axis; the span's own end where one is
    not given."""
    ends = []
    for name, seconds, whole in (("from_s", from_s, span["start_qpc"]), ("to_s", to_s, span["end_qpc"])):
        if seconds is None:
            ends.append(whole)
            continue
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds != seconds:
            raise UsageError("%s must be a number of seconds" % name)
        # No flight is a year long: a number beyond that is held there, where it cannot overflow.
        ends.append(span["origin_qpc"] + int(round(max(-SECONDS_MAX, min(SECONDS_MAX, seconds)) * hz)))
    if ends[1] <= ends[0] and not (from_s is None and to_s is None):
        raise UsageError("to_s must be later than from_s")
    return ends[0], ends[1]


def _step(step_s):
    """A step that was asked for, as a number of the ladder."""
    if isinstance(step_s, bool) or not isinstance(step_s, (int, float)) or step_s not in LADDER_S:
        raise UsageError("step_s must be one of %s" % ", ".join("%g" % value for value in LADDER_S))
    return float(step_s)


def _seconds(span, hz, ticks):
    """A counter stamp as seconds on the span's axis, held inside the span."""
    return round((max(span["start_qpc"], min(span["end_qpc"], ticks)) - span["origin_qpc"]) / hz, 3)


def _grid(part, step, from_qpc, to_qpc):
    """(count, first, last): how many stretches the part has, and which of them overlap the window (last is below
    first when none does). A part without a length has no stretch."""
    start, end = part["start_qpc"], part["end_qpc"]
    count = stretch_count(end - start, step)
    if not count or end <= from_qpc or start >= to_qpc:
        return count, 0, -1
    first = min(count - 1, (from_qpc - start) // step) if from_qpc > start else 0
    last = min(count - 1, (to_qpc - 1 - start) // step) if to_qpc < end else count - 1
    return count, first, last


def _asked(grids):
    return sum(last - first + 1 for _count, first, last in grids)


def _step_for(span, hz, from_qpc, to_qpc, want):
    """The shortest step that gives at most `want` candles for the window. pick_step says it for one length; a
    span of several parts can need a longer one, because every part has stretches of its own."""
    want = max(1, min(MAX_CANDLES, int(want)))
    length = min(to_qpc, span["end_qpc"]) - max(from_qpc, span["start_qpc"])
    chosen = pick_step(max(0, length) / hz, want)
    for step_s in LADDER_S[LADDER_S.index(chosen):]:
        chosen = step_s
        step = step_ticks_of(step_s, hz)
        if _asked([_grid(part, step, from_qpc, to_qpc) for part in span["parts"]]) <= want:
            break
    return chosen


def _part_words(frames, part, span):
    """(what an answer says of a part, the median its stutters are judged by: None outside a pass)."""
    entry = frames.pass_entry(part["pass"]) if part["kind"] == "pass" else None
    middle = entry.get("median_ms") if entry else None
    hz, origin = frames.hz, span["origin_qpc"]
    said = {"kind": part["kind"], "pass": part["pass"], "zone": part["zone"], "name": part["name"],
            "measured": part["measured"], "from_s": round((part["start_qpc"] - origin) / hz, 3),
            "to_s": round((part["end_qpc"] - origin) / hz, 3),
            "stutter_over_ms": round(stats.stutter_over_ms(middle), 3) if middle is not None else None}
    return said, middle


def _notes(parts):
    return [WARM_NOTE] if any(part["kind"] == "pass" and not part["measured"] for part in parts) else []


def candles(frames, scope, step_s=None, from_s=None, to_s=None, want=DEFAULT_CANDLES, capture_started=None):
    """One candle per stretch of a scope (rbench-advanced-candles-1).

    from_s and to_s are seconds on the span's axis: the answer holds every stretch that overlaps them, whole, so
    a window shows the same stretches as the whole span does. step_s is one of LADDER_S; when it is not given,
    the shortest step that gives at most `want` candles is taken.

    The lists stand side by side, one entry per stretch: part (a place in "parts"), s (where the stretch begins),
    len_s, the ten figures of candle_of, and fps (frames that ended in the stretch over its seconds). A stretch
    in which no frame ended is in the lists with n 0, so the lists are a regular grid. A frame belongs to the
    stretch its present fell into. In a pass the stutter rule uses the pass's own median; between flights there
    is no zone, and stutters and stutter_lost_ms are None. never_shown counts the frames of the stretch whose
    present never reached the screen: a pass's stretches can add up to one less than the pass's own count, which
    also holds the first present of its window, and that one ends no frame of the pass.

    "usual" holds percentiles of all frames in the answer, for fitting a scale. "parts" says of every part of
    the span where its stretches stand in the lists (first, count)."""
    span = span_of(frames, scope, capture_started)
    hz, qpc, never, origin = frames.hz, frames.qpc, frames.never, span["origin_qpc"]
    from_qpc, to_qpc = _window(span, hz, from_s, to_s)
    step_s = _step_for(span, hz, from_qpc, to_qpc, want) if step_s is None else _step(step_s)
    step = step_ticks_of(step_s, hz)
    grids = [_grid(part, step, from_qpc, to_qpc) for part in span["parts"]]
    if _asked(grids) > MAX_CANDLES:
        raise UsageError("This asks for %d candles. At most %d are drawn at once: choose a longer step or a shorter "
                         "part of the flight." % (_asked(grids), MAX_CANDLES))
    lists = {name: [] for name in CANDLE_LISTS}
    parts, pooled = [], []
    for number, (part, (count, first, last)) in enumerate(zip(span["parts"], grids)):
        said, middle = _part_words(frames, part, span)
        said.update(first=len(lists["s"]), count=last - first + 1, stutter_over_ms=said.pop("stutter_over_ms"))
        parts.append(said)
        if last < first:
            continue
        start = part["start_qpc"]
        # The frames of these stretches, by the stamp of the present that ended each. The part's first stretch
        # also takes its frames that ended before the part began, the last one those that ended after it: the
        # frame during which a flight began belongs to the part before the flight.
        low = part["first"] if first == 0 else bisect.bisect_left(qpc, start + first * step, part["first"],
                                                                  part["end"])
        high = part["end"] if last == count - 1 else bisect.bisect_left(qpc, start + (last + 1) * step,
                                                                        part["first"], part["end"])
        times = [[] for _ in range(last - first + 1)]
        unseen = [0] * (last - first + 1)
        for index in range(low, high):
            place = min(count - 1, max(0, (qpc[index] - start) // step)) - first
            times[place].append((qpc[index] - qpc[index - 1]) * 1000.0 / hz)
            unseen[place] += never[index]
        for offset, values in enumerate(times):
            begin = start + (first + offset) * step
            end = part["end_qpc"] if first + offset == count - 1 else begin + step
            found = candle_of(values, unseen[offset], middle)
            lists["part"].append(number)
            lists["s"].append(round((begin - origin) / hz, 3))
            lists["len_s"].append(round((end - begin) / hz, 3))
            for name in CANDLE_FIGURES:
                lists[name].append(found[name])
            lists["fps"].append(round(len(values) * hz / (end - begin), 1) if values else None)
            pooled.extend(values)
    pooled.sort()
    usual = None
    if pooled:
        usual = {"min_ms": round(pooled[0], 3), "max_ms": round(pooled[-1], 3)}
        usual.update((name, round(stats.nearest_rank(pooled, share), 3)) for name, share in USUAL_RANKS)
    out = {"schema": "rbench-advanced-candles-1", "run": frames.header["run"], "scope": span["scope"],
           "origin": span["origin"], "from_s": _seconds(span, hz, from_qpc), "to_s": _seconds(span, hz, to_qpc),
           "span_s": [_seconds(span, hz, span["start_qpc"]), _seconds(span, hz, span["end_qpc"])],
           "step_s": step_s, "steps_s": list(LADDER_S), "frames": len(pooled), "usual": usual, "parts": parts,
           "notes": _notes(parts)}
    out.update(lists)
    return out


# ---------------------------------------------------------------- single frames

def frame_line(frames, scope, from_s, to_s, capture_started=None):
    """Every frame of a small window (rbench-advanced-frames-1): the frames whose present fell after from_s and
    not after to_s, seconds on the span's axis.

    t_s is the second a frame's present fell at, ms its frame time, part a place in "parts". never_shown and
    stutters are places in these lists: the frames that never reached the screen, and those that are stutters by
    the rule of their pass. More than MAX_FRAMES frames are refused: the page shows candles then."""
    span = span_of(frames, scope, capture_started)
    hz, qpc, never, origin = frames.hz, frames.qpc, frames.never, span["origin_qpc"]
    from_qpc, to_qpc = _window(span, hz, from_s, to_s)
    ranges = [(bisect.bisect_right(qpc, from_qpc, part["first"], part["end"]),
               bisect.bisect_right(qpc, to_qpc, part["first"], part["end"])) for part in span["parts"]]
    total = sum(max(0, high - low) for low, high in ranges)
    if total > MAX_FRAMES:
        raise UsageError("This window holds %d frames. Single frames are shown for at most %d: choose a shorter "
                         "part of the flight." % (total, MAX_FRAMES))
    t_s, ms, part_of, unseen, stutters, parts = [], [], [], [], [], []
    for number, (part, (low, high)) in enumerate(zip(span["parts"], ranges)):
        said, middle = _part_words(frames, part, span)
        parts.append(said)
        for index in range(low, high):
            value = (qpc[index] - qpc[index - 1]) * 1000.0 / hz
            if never[index]:
                unseen.append(len(t_s))
            if middle is not None and stats.is_stutter(value, middle):
                stutters.append(len(t_s))
            t_s.append(round((qpc[index] - origin) / hz, 4))
            ms.append(round(value, 3))
            part_of.append(number)
    return {"schema": "rbench-advanced-frames-1", "run": frames.header["run"], "scope": span["scope"],
            "origin": span["origin"], "from_s": _seconds(span, hz, from_qpc), "to_s": _seconds(span, hz, to_qpc),
            "frames": len(t_s), "parts": parts, "t_s": t_s, "ms": ms, "part": part_of, "never_shown": unseen,
            "stutters": stutters, "notes": _notes(parts)}


# ---------------------------------------------------------------- runs laid over each other

def pass_of_zone(frames, zone, lap="measured"):
    """The head's entry of the pass that flew a zone in a lap ("warm" or "measured"), or None."""
    measured = lap == "measured"
    for entry in sorted(frames.passes, key=lambda item: item["start_qpc"]):
        if str(entry["zone"]) == str(zone) and bool(entry["measured"]) == measured:
            return entry
    return None


def _lap_words(lap):
    return "measured lap" if lap == "measured" else "warm lap"


def _word(diff_ms):
    return "slower" if diff_ms > 0 else "faster" if diff_ms < 0 else "the same"


def _difference(label, against, step_s, ground, other, base_median_ms):
    """One run against the base run, stretch by stretch on the base's grid, and the seconds that stand out.

    diff_ms is the run's median frame time of a stretch minus the base's (above 0: the run is slower there);
    None where either has no frame. usual_diff_ms is the median of them. A stretch stands out when its diff_ms
    is farther from the usual one than stands_out_over_ms: STANDS_OUT_FACTOR times the usual distance
    (spread_ms), and at least STANDS_OUT_MIN_PCT per cent of the base's median frame time of the zone, the
    noise rule's limit. Neighbours that stand out to the same side and say the same word are one row; its
    figures are those of its stretch that stands out most. At most UNUSUAL rows are given, those that stand out
    most, in time order; unusual_more says how many were left out."""
    there = {s: index for index, s in enumerate(other["s"])}
    theirs, diff_ms, diff_pct = [], [], []
    for index, s in enumerate(ground["s"]):
        mine = ground["p50_ms"][index]
        value = other["p50_ms"][there[s]] if s in there else None
        theirs.append(value)
        known = mine is not None and value is not None
        diff_ms.append(round(value - mine, 3) if known else None)
        diff_pct.append(round(100.0 * (value - mine) / mine, 1) if known and mine > 0 else None)
    out = {"label": label, "against": against, "step_s": step_s, "usual_diff_ms": None, "spread_ms": None,
           "stands_out_over_ms": None, "s": list(ground["s"]), "diff_ms": diff_ms, "diff_pct": diff_pct,
           "unusual": [], "unusual_more": 0}
    known = sorted(value for value in diff_ms if value is not None)
    if not known:
        return out
    usual = round(stats.median(known), 3)
    apart = [None if value is None else round(abs(value - usual), 3) for value in diff_ms]
    spread = round(stats.median(sorted(value for value in apart if value is not None)), 3)
    over = round(max(STANDS_OUT_FACTOR * spread, STANDS_OUT_MIN_PCT / 100.0 * (base_median_ms or 0.0)), 3)
    out.update(usual_diff_ms=usual, spread_ms=spread, stands_out_over_ms=over)
    rows, row = [], None
    for index, (value, far) in enumerate(zip(diff_ms, apart)):
        if far is None or far <= over:
            row = None
            continue
        side, word = value > usual, _word(value)
        if row is not None and (row["side"], row["word"]) == (side, word):
            row["last"] = index
            if far > row["far"]:
                row.update(most=index, far=far)
        else:
            row = {"first": index, "last": index, "most": index, "far": far, "side": side, "word": word}
            rows.append(row)
    chosen = sorted(rows, key=lambda item: (-item["far"], item["first"]))[:UNUSUAL]
    for item in sorted(chosen, key=lambda item: item["first"]):
        most, last = item["most"], item["last"]
        out["unusual"].append({
            "from_s": ground["s"][item["first"]], "to_s": round(ground["s"][last] + ground["len_s"][last], 3),
            "stretches": last - item["first"] + 1, "s": ground["s"][most], "len_s": ground["len_s"][most],
            "base_ms": ground["p50_ms"][most], "ms": theirs[most], "diff_ms": diff_ms[most],
            "diff_pct": diff_pct[most], "word": item["word"], "stands_out_ms": item["far"]})
    out["unusual_more"] = len(rows) - len(chosen)
    return out


def _only_one_stuttered(label, base_label, ground, other):
    """The stretches in which one of the two runs has a stutter and the other none: (s, len_s, who, how many)."""
    there = {s: index for index, s in enumerate(other["s"])}
    found = []
    for index, s in enumerate(ground["s"]):
        if s not in there:
            continue
        mine, theirs = ground["stutters"][index] or 0, other["stutters"][there[s]] or 0
        if bool(mine) != bool(theirs):
            found.append((s, ground["len_s"][index], label if theirs else base_label, theirs or mine))
    return found


def _place_words(runs, records, drawn):
    """The chart's own sentence on "the same second is the same place". While a run on the chart has a proven
    place it is the route's sentence, and a run without one carries its own; when none has, the chart says that."""
    if not drawn or any(records[index]["place"]["known"] for index in drawn):
        return PLACE_KNOWN
    if len(drawn) == 1:                 # one run alone: its own sentence says it
        return records[drawn[0]]["place"]["text"]
    return PLACE_ALL_TIMED if all(runs[index].get("mode") == "timed" for index in drawn) else PLACE_NONE_PROVEN


def overlay(runs, zone, lap="measured", step_s=None, base=0, from_s=None, to_s=None, want=DEFAULT_CANDLES):
    """Up to four runs on one zone's time axis, "seconds since this pass began" (rbench-advanced-overlay-1).

    runs: [{"id", "frames" (an advcache.Frames), "camera" ({"track", "timing"}: the two camera checks of the
    pass, or None), "verdict", "status", "against_base" ({"marked", "why"}: what is said of the run set against
    the base run), "mode" ("timed" for a timed run; may be left out)}]; verdict, status and against_base are
    handed through as they come. base: the place in runs of the run the others are set against. The runs are
    labelled A to D in the order given.

    Every run's candles are those of its own pass of the zone, with one step for all. A run that did not fly
    the zone in that lap, or whose flight was more than LENGTH_TOLERANCE_S longer or shorter than the base
    run's, is left out with a sentence. "place" says whether the same second is the same place: proven only when
    both camera checks of the pass passed, and never for a timed run, which has no route. The answer's own
    place.text is the sentence for the whole chart: that of the route while a run on it has a proven place, else
    one that says that none has. The difference of each run to the base run is never finer than
    OVERLAY_MIN_STEP_S (see _difference)."""
    if not runs:
        raise UsageError("runs must be a list of run ids")
    if len(runs) > MAX_OVERLAY:
        raise UsageError("At most %d runs can be laid over each other, not %d." % (MAX_OVERLAY, len(runs)))
    if isinstance(base, bool) or not isinstance(base, int) or not 0 <= base < len(runs):
        raise UsageError("base must be one of the runs")
    if lap not in ("warm", "measured"):
        raise UsageError("lap must be warm or measured")
    entries = [pass_of_zone(item["frames"], zone, lap) for item in runs]
    ground_entry, ground_frames = entries[base], runs[base]["frames"]
    if ground_entry is None:
        raise NotFound("The base run did not fly zone %s in its %s." % (zone, _lap_words(lap)))
    ground_length = (ground_entry["end_qpc"] - ground_entry["start_qpc"]) / ground_frames.hz
    records, drawn = [], []
    for index, (item, entry) in enumerate(zip(runs, entries)):
        record = {"label": LABELS[index], "id": item["id"], "base": index == base, "pass": None, "duration_s": None,
                  "left_out": None, "verdict": item.get("verdict"), "status": item.get("status"),
                  "against_base": item.get("against_base") or {"marked": False, "why": []}, "place": None,
                  "candles": None, "stutter_over_ms": None, "usual": None}
        records.append(record)
        if entry is None:
            record["left_out"] = "This run did not fly zone %s in its %s." % (zone, _lap_words(lap))
            continue
        length = (entry["end_qpc"] - entry["start_qpc"]) / item["frames"].hz
        record.update({"pass": entry["pass"], "duration_s": round(length, 3)})
        if abs(length - ground_length) > LENGTH_TOLERANCE_S:
            record["left_out"] = ("This run's flight of zone %s lasted %.1f s, the base run's %.1f s: they were not "
                                  "flown at the same speed, so the same second is not the same place."
                                  % (zone, length, ground_length))
            continue
        camera = item.get("camera") or {}
        timed = item.get("mode") == "timed"
        known = not timed and camera.get("track") == "pass" and camera.get("timing") == "pass"
        record["place"] = {"known": known, "track": camera.get("track"), "timing": camera.get("timing"),
                           "text": "" if known else PLACE_TIMED if timed else PLACE_NOT_PROVEN}
        drawn.append(index)
    if step_s is None:
        span = span_of(ground_frames, ("pass", ground_entry["pass"]))
        from_qpc, to_qpc = _window(span, ground_frames.hz, from_s, to_s)
        step_s = _step_for(span, ground_frames.hz, from_qpc, to_qpc, want)
    else:
        step_s = _step(step_s)

    def lists_of(index, step):
        found = candles(runs[index]["frames"], ("pass", entries[index]["pass"]), step, from_s, to_s)
        return found, {name: found[name] for name in CANDLE_LISTS if name != "part"}

    difference_step = max(step_s, OVERLAY_MIN_STEP_S)
    compared = {}
    for index in drawn:
        found, lists = lists_of(index, step_s)
        records[index].update(candles=lists, stutter_over_ms=found["parts"][0]["stutter_over_ms"],
                              usual=found["usual"])
        compared[index] = lists if difference_step == step_s else lists_of(index, difference_step)[1]
    differences, only_one = [], set()
    for index in drawn:
        if index == base:
            continue
        differences.append(_difference(LABELS[index], LABELS[base], difference_step, compared[base],
                                       compared[index], ground_entry.get("median_ms")))
        only_one.update(_only_one_stuttered(LABELS[index], LABELS[base], compared[base], compared[index]))
    return {"schema": "rbench-advanced-overlay-1", "zone": ground_entry["zone"], "name": ground_entry["name"],
            "lap": lap, "step_s": step_s, "steps_s": list(LADDER_S), "difference_step_s": difference_step,
            "base": LABELS[base], "runs": records, "differences": differences,
            "only_one_stuttered": [{"s": s, "len_s": len_s, "label": label, "stutters": count}
                                   for s, len_s, label, count in sorted(only_one)[:ONLY_ONE_KEPT]],
            "place": {"tolerance_s": PLACE_TOLERANCE_S, "text": _place_words(runs, records, drawn)},
            "notes": [WARM_NOTE] if lap != "measured" else []}
