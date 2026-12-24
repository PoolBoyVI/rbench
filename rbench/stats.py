# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Frame figures with exact definitions.

The order of the floating-point operations is part of the definition: the
frame times are sorted first and summed left to right, the rank is ceil(p * n)
computed in double arithmetic, the 1 % low divides the sum by k before dividing
1000 by it, and a window's seconds come from whole nanoseconds of its two marks.
"""
import bisect
import math

FIGURE_KEYS = (
    "samples", "fps_mean", "low_1pct_fps", "low_0_1pct_fps",
    "frametime_p50_ms", "frametime_p95_ms", "frametime_p99_ms", "frametime_p99_9_ms",
    "frames_over_100ms", "worst_frame_ms", "displayed_fps",
)


def naive_sum(values):
    # The plain left-to-right sum is the definition: math.fsum and sum() in file order differ in the last bits.
    total = 0.0
    for value in values:
        total += value
    return total


def nearest_rank(sorted_values, p):
    """The ceil(p * n)-th smallest value (1-based) of an ascending list; no interpolation."""
    n = len(sorted_values)
    if n == 0:
        raise ValueError("nearest_rank of an empty list")
    index = int(math.ceil(p * n)) - 1
    return sorted_values[max(0, min(n - 1, index))]


def median(sorted_values):
    """The middle value of an ascending list; for an even count the mean of the middle two. ValueError when empty.

    This is the median of the stutter rule (and of series.py's spike rule). The figures' p50 is the nearest rank.
    """
    count = len(sorted_values)
    if count == 0:
        raise ValueError("median of an empty list")
    middle = count // 2
    return sorted_values[middle] if count % 2 else (sorted_values[middle - 1] + sorted_values[middle]) / 2.0


def low_fps(sorted_values, fraction):
    """Frame rate over the slowest ceil(n * fraction) frame times of an ascending list, as 1000 * k / sum.

    This is the 0.1 % low. The 1 % low takes the mean first: see low_1pct_fps.
    """
    n = len(sorted_values)
    if n == 0:
        raise ValueError("low_fps of an empty list")
    k = max(1, int(math.ceil(n * fraction)))
    return 1000.0 * k / naive_sum(sorted_values[n - k:])


def low_1pct_fps(sorted_values):
    """1 % low: 1000 / (sum / k) over the slowest k = ceil(n * 0.01) frame times of an ascending list.

    The division is by the mean of the slowest frames, which can differ from 1000 * k / sum in the last bit.
    """
    n = len(sorted_values)
    if n == 0:
        raise ValueError("low_1pct_fps of an empty list")
    k = max(1, int(math.ceil(n * 0.01)))
    return 1000.0 / (naive_sum(sorted_values[n - k:]) / k)


def qpc_to_ns(ticks, qpc_hz):
    """Whole nanoseconds of a QPC stamp, rounded toward zero (stamps are not negative)."""
    return ticks * 1000000000 // qpc_hz


def frame_figures(frametimes_ms):
    """The figures that depend on the frame times only. With no frame time every figure but samples is None."""
    ordered = sorted(frametimes_ms)
    n = len(ordered)
    if n == 0:
        return {
            "samples": 0, "fps_mean": None, "low_1pct_fps": None, "low_0_1pct_fps": None,
            "frametime_p50_ms": None, "frametime_p95_ms": None, "frametime_p99_ms": None,
            "frametime_p99_9_ms": None, "frames_over_100ms": 0, "worst_frame_ms": None,
        }
    return {
        "samples": n,
        "fps_mean": 1000.0 * n / naive_sum(ordered),
        "low_1pct_fps": low_1pct_fps(ordered),
        "low_0_1pct_fps": low_fps(ordered, 0.001),
        "frametime_p50_ms": nearest_rank(ordered, 0.5),
        "frametime_p95_ms": nearest_rank(ordered, 0.95),
        "frametime_p99_ms": nearest_rank(ordered, 0.99),
        "frametime_p99_9_ms": nearest_rank(ordered, 0.999),
        "frames_over_100ms": sum(1 for value in ordered if value > 100.0),
        "worst_frame_ms": ordered[-1],
    }


def window_bounds(present_qpc, start_qpc, end_qpc):
    """Index range [lo, hi) of the presents with start_qpc <= qpc <= end_qpc in an ascending list."""
    lo = bisect.bisect_left(present_qpc, start_qpc)
    hi = bisect.bisect_right(present_qpc, end_qpc)
    return lo, max(lo, hi)


def zone_figures(present_qpc, start_qpc, end_qpc, qpc_hz):
    """Figures of one measured window.

    present_qpc is the ascending list of present stamps of the whole capture.
    Both window ends are included. The frame time of a present is its distance
    to the previous present inside the window, so the first present of the
    window has none: the interval that straddles the start mark is not counted.

    displayed_fps is the presents over the window's seconds, taken as whole
    nanoseconds between the two marks (window_ns / 1e9).

    Besides the figures the result carries what pooled_figures needs
    (frametimes_ms, presents, window_ticks, window_ns, qpc_hz) and the index
    range of the window in present_qpc (first_index, end_index).
    """
    if qpc_hz <= 0:
        raise ValueError("qpc_hz must be positive")
    window_ticks = end_qpc - start_qpc
    if window_ticks <= 0:
        raise ValueError("the window ends before it starts")
    lo, hi = window_bounds(present_qpc, start_qpc, end_qpc)
    frametimes = [(present_qpc[i] - present_qpc[i - 1]) * 1000.0 / qpc_hz for i in range(lo + 1, hi)]
    presents = hi - lo
    window_ns = qpc_to_ns(end_qpc, qpc_hz) - qpc_to_ns(start_qpc, qpc_hz)
    figures = frame_figures(frametimes)
    figures["displayed_fps"] = presents / (window_ns / 1e9) if window_ns > 0 else None
    figures.update({
        "presents": presents,
        "window_ticks": window_ticks,
        "window_ns": window_ns,
        "window_s": window_ticks / qpc_hz,
        "qpc_hz": qpc_hz,
        "first_index": lo,
        "end_index": hi,
        "frametimes_ms": frametimes,
    })
    return figures


def pooled_figures(zones):
    """Run figures: the same formulas on the frame times of all given zones pooled into one list.

    zones are results of zone_figures. displayed_fps is all presents over the
    windows' seconds, each window's window_ns / 1e9 summed in zone order.
    """
    pooled = []
    presents = 0
    window_ticks = 0
    seconds = 0.0
    qpc_hz = None
    for zone in zones:
        pooled.extend(zone["frametimes_ms"])
        presents += zone["presents"]
        window_ticks += zone["window_ticks"]
        seconds += zone["window_ns"] / 1e9
        if qpc_hz is None:
            qpc_hz = zone["qpc_hz"]
        elif qpc_hz != zone["qpc_hz"]:
            raise ValueError("zones with different qpc_hz cannot be pooled")
    figures = frame_figures(pooled)
    if zones and window_ticks > 0 and seconds > 0:
        figures["displayed_fps"] = presents / seconds
        figures["window_s"] = window_ticks / qpc_hz
    else:
        figures["displayed_fps"] = None
        figures["window_s"] = 0.0
    figures["presents"] = presents
    return figures


def mean_of_zones(zones):
    """Arithmetic mean of the zones' fps_mean, each zone the same weight; None without a zone that has one."""
    values = [zone["fps_mean"] for zone in zones if zone.get("fps_mean") is not None]
    if not values:
        return None
    return naive_sum(values) / len(values)


# ---------------------------------------------------------------- stutters and unevenness

# A stutter: a frame more than STUTTER_FACTOR times as long as the median frame of its zone (of a timed run: of the
# recording), and longer than it by more than STUTTER_MIN_MS (so that a fast game's small wobble is none).
STUTTER_FACTOR = 2.0
STUTTER_MIN_MS = 4.0


def is_stutter(value_ms, median_ms):
    """The rule itself: "more than" on both sides."""
    return value_ms > STUTTER_FACTOR * median_ms and value_ms - median_ms > STUTTER_MIN_MS


def stutter_over_ms(median_ms):
    """For showing only: frames longer than this are stutters. is_stutter is the rule."""
    return max(STUTTER_FACTOR * median_ms, median_ms + STUTTER_MIN_MS)


def stutter_figures(frametimes_ms):
    """{"median_ms", "stutters", "stutter_lost_ms", "stutter_longest_ms"} of frame times in time order; None for an
    empty list.

    stutters is how many frames are stutters by is_stutter with the list's median. stutter_lost_ms is what they
    took beyond the median, (frame time - median_ms) summed left to right in time order. stutter_longest_ms is the
    longest of them, None when there is none.
    """
    if not frametimes_ms:
        return None
    middle = median(sorted(frametimes_ms))
    found = [value for value in frametimes_ms if is_stutter(value, middle)]
    return {"median_ms": middle, "stutters": len(found),
            "stutter_lost_ms": naive_sum(value - middle for value in found),
            "stutter_longest_ms": max(found) if found else None}


def unevenness_pct(sorted_values):
    """100 x (p75 - p25) / p50 of an ascending list, the three by nearest_rank: the width of the middle half of the
    frame times as a share of the middle one. None when the list is empty or its p50 is not above 0."""
    if not sorted_values:
        return None
    p50 = nearest_rank(sorted_values, 0.5)
    if p50 <= 0:
        return None
    return 100.0 * (nearest_rank(sorted_values, 0.75) - nearest_rank(sorted_values, 0.25)) / p50
