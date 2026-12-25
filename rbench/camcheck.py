# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Did the camera fly the route? Each pass's camera samples against the route's own model.

The model is the route file's: for zones 1 to 4 a straight line at constant speed,
cam(t) = A + (B - A) * clamp(t / T, 0, 1); for zones 5 and 6 a uniform Catmull-Rom curve
through timed way-points, stretched so that the last way-point is reached at t = T. The
camera's place depends on the time since the flight started, not on the frame count.

A straight zone starts where the game put the character, and that height depends on how the
game was started: lower after a new game than after a save. The route file holds a start
point for each (A and A_new_game, both measured; its sources say how), and the caller names
the start of the run (START_POINTS). Way-point zones are flown as recorded: no start changes
them.

A row of p<n>-flight-camera.csv is the camera of the last rendered frame, read back when
the row is written, so it trails the row's own time by one frame, sometimes by a few. A
sample is therefore compared with the model at t - lag for the lag that fits best:

- "on time": within `position_m` of the model for a lag between 0 and `lag_max_s`;
- "late" or "early": on the curve, but only for a lag outside that window;
- "off the route": farther than `position_m` from the curve for every lag within SEARCH_S.

Tolerances come from the route file's `checker.suggested_tolerances` (0.05 m, 0.5 s, yaw
0.1 degrees on straight zones and 1.0 on way-point zones, 0.01 m for the last sample); the
two reference runs the route was taken from stay within 0.0005 m.

What fails a pass, and why:

- any sample off the route: the camera did not fly this route;
- two late or early samples in a row, or more than LATE_SHARE of all samples: the camera
  was behind or ahead of the route's time for a second or longer (a stall, or a wrong
  speed). One late sample alone is what a single long frame leaves behind (one of the
  reference runs has a 3.35 s frame and one sample 3.2 s late); the frame-time figures show
  that frame, so it does not fail the camera check;
- a yaw farther from the model than the tolerance: the camera looked elsewhere;
- a last sample, taken after the zone's seconds, that is neither on the end point nor on the
  last `lag_max_s` of the route before it: the camera stopped short. The read-back trails
  there as in the rest of the flight (one flight's last sample was 0.147 m before the end:
  0.057 s old, that flight's usual delay), and a single late sample, forgiven elsewhere, is
  not forgiven here;
- no sample for more than MAX_GAP_S of this PC's time: the flight script was not running (the
  plugin itself gives up after 5 s without a good read-back). A practice run's camera file
  counts route seconds, RBENCH_FAKE_SPEED of them in each of the PC's, so the hole its file
  may have is that many times longer (check_track's `speed`);
- a quarter of the flight that did not last a quarter of the zone's seconds within
  QUARTER_TOLERANCE_S (check_quarters, from the plugin's checkpoint events).

Too few samples to judge is `unknown`, never `pass`.
"""
import bisect
import csv
import math
import os

DEFAULT_TOLERANCES = {
    "position_m": 0.05,
    "lag_max_s": 0.5,
    "yaw_deg_linear_zones": 0.1,
    "yaw_deg_path_zones": 1.0,
    "end_position_m": 0.01,
}
# The start point of a straight zone's line in the route file, by how the run started (the words of route.STARTS).
START_POINTS = {"save": "A", "new_game": "A_new_game"}
DEFAULT_START = "save"
QUARTER_TOLERANCE_S = 1.0
MAX_GAP_S = 5.0
LATE_SHARE = 0.05
SEARCH_S = 5.0
EARLY_SLACK_S = 0.002
_GRID_S = 0.01
_GOLDEN = 0.6180339887498949


class RouteError(ValueError):
    """The route file's zone cannot be turned into a track."""


def _numbers(values, count):
    if not isinstance(values, (list, tuple)) or len(values) < count:
        raise RouteError("expected %d numbers, got %r" % (count, values))
    return tuple(float(value) for value in values[:count])


def _path_rows(zone):
    """Way-points as (path seconds, x, y, z, yaw degrees) from whichever form the zone carries."""
    position = zone.get("position") or {}
    rows = position.get("waypoints")
    if isinstance(rows, list) and rows and isinstance(rows[0], (list, tuple)) and len(rows[0]) >= 7:
        return [(float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[6])) for row in rows]
    for holder in (zone, position):
        for key in ("path", "path_text", "path_csv", "waypoints_csv"):
            text = holder.get(key)
            if isinstance(text, str) and "," in text:
                out = []
                for row in csv.DictReader(text.strip().splitlines()):
                    out.append((float(row["seconds"]), float(row["x"]), float(row["y"]), float(row["z"]),
                                float(row["yaw_deg"])))
                if len(out) >= 2:
                    return out
    raise RouteError("zone %s has no way-points" % zone.get("index"))


class Track:
    """The camera's place and heading as a function of the seconds since the flight started.

    start: "save" (also None) or "new_game", how the run started. Any other word is a RouteError, and so is a
    straight zone without the start point of a new game: a flight is never judged against the other start's line."""

    def __init__(self, zone, start=None):
        start = DEFAULT_START if start is None else start
        if not isinstance(start, str) or start not in START_POINTS:
            raise RouteError("a flight starts from a save or as a new game, not %r" % (start,))
        self.start = start
        position = zone.get("position") or {}
        model = position.get("model")
        seconds = position.get("T", zone.get("duration_s"))
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
            raise RouteError("zone %s has no duration" % zone.get("index"))
        self.seconds = float(seconds)
        if model == "linear":
            self.kind = "linear"
            point = position.get(START_POINTS[start])
            if point is None and start != DEFAULT_START:
                # A route file from before the new-game start: say so, and never fall back to the save start's line.
                raise RouteError("zone %s has no start point for a flight that starts as a new game"
                                 % zone.get("index"))
            self._a = _numbers(point, 3)
            self._b = _numbers(position.get("B"), 3)
            yaw = (zone.get("orientation") or {}).get("yaw_deg")
            if isinstance(yaw, (int, float)) and not isinstance(yaw, bool):
                self._yaw = float(yaw)
            else:
                self._yaw = math.degrees(math.atan2(-(self._b[0] - self._a[0]), self._b[1] - self._a[1]))
        elif model == "catmull_rom_path":
            self.kind = "path"
            rows = _path_rows(zone)
            self._times = [row[0] for row in rows]
            self._points = [row[1:4] for row in rows]
            yaws = [rows[0][4]]
            for row in rows[1:]:
                yaws.append(yaws[-1] + math.remainder(row[4] - yaws[-1], 360.0))
            self._yaws = yaws
            self._span = self._times[-1] - self._times[0]
            if self._span <= 0:
                raise RouteError("zone %s: the way-points span no time" % zone.get("index"))
        else:
            raise RouteError("zone %s: unknown position model %r" % (zone.get("index"), model))

    def _locate(self, t):
        fraction = min(max(t / self.seconds, 0.0), 1.0)
        tau = self._times[0] + fraction * self._span
        upper = bisect.bisect_right(self._times, tau)
        upper = min(max(upper, 1), len(self._times) - 1)
        lower = upper - 1
        return lower, upper, (tau - self._times[lower]) / (self._times[upper] - self._times[lower])

    def position(self, t):
        if self.kind == "linear":
            fraction = min(max(t / self.seconds, 0.0), 1.0)
            return tuple(a + (b - a) * fraction for a, b in zip(self._a, self._b))
        lower, upper, u = self._locate(t)
        points = self._points
        before = points[lower - 1] if lower > 0 else points[lower]
        after = points[min(upper + 1, len(points) - 1)]
        u2 = u * u
        u3 = u2 * u
        h00 = 2 * u3 - 3 * u2 + 1
        h10 = u3 - 2 * u2 + u
        h01 = 3 * u2 - 2 * u3
        h11 = u3 - u2
        return tuple(h00 * p1 + h10 * 0.5 * (p2 - p0) + h01 * p2 + h11 * 0.5 * (p3 - p1)
                     for p0, p1, p2, p3 in zip(before, points[lower], points[upper], after))

    def yaw(self, t):
        if self.kind == "linear":
            return self._yaw
        lower, upper, u = self._locate(t)
        return math.remainder(self._yaws[lower] + (self._yaws[upper] - self._yaws[lower]) * u, 360.0)

    @property
    def end(self):
        return self.position(self.seconds)


def tolerances_of(route):
    """The tolerances in force: the route file's suggestions over the defaults."""
    merged = dict(DEFAULT_TOLERANCES)
    suggested = ((route or {}).get("checker") or {}).get("suggested_tolerances") or {}
    for key in merged:
        value = suggested.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            merged[key] = float(value)
    return merged


def zone_of(route, index):
    """The zone object with this index in a route dict; None if there is none."""
    for zone in (route or {}).get("zones") or []:
        if isinstance(zone, dict) and zone.get("index") == index:
            return zone
    return None


def read_camera_csv(path):
    """(rows, problems) of a p<n>-flight-camera.csv. A row is (seconds, (x, y, z), camera yaw or None)."""
    rows = []
    problems = []
    try:
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            names = reader.fieldnames or []
            missing = [name for name in ("seconds", "x", "y", "z") if name not in names]
            if missing:
                return [], ["%s lacks the column(s) %s" % (os.path.basename(path), ", ".join(missing))]
            for number, record in enumerate(reader, 2):
                try:
                    seconds = float(record["seconds"])
                    point = (float(record["x"]), float(record["y"]), float(record["z"]))
                except (TypeError, ValueError):
                    problems.append("line %d is not a complete sample and was left out" % number)
                    continue
                if not all(math.isfinite(value) for value in (seconds,) + point):
                    problems.append("line %d holds a value that is not a number and was left out" % number)
                    continue
                try:
                    yaw = float(record.get("camera_yaw"))
                    yaw = yaw if math.isfinite(yaw) else None
                except (TypeError, ValueError):
                    yaw = None
                rows.append((seconds, point, yaw))
    except OSError as error:
        return [], ["%s cannot be read: %s" % (os.path.basename(path), error.strerror or error)]
    return rows, problems


def _distance(a, b):
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _refine(track, t, point, low, high):
    """The smallest distance to the track for a lag between low and high, by golden-section search."""
    inner_low = high - _GOLDEN * (high - low)
    inner_high = low + _GOLDEN * (high - low)
    d_low = _distance(track.position(t - inner_low), point)
    d_high = _distance(track.position(t - inner_high), point)
    for _ in range(36):
        if d_low <= d_high:
            high, inner_high, d_high = inner_high, inner_low, d_low
            inner_low = high - _GOLDEN * (high - low)
            d_low = _distance(track.position(t - inner_low), point)
        else:
            low, inner_low, d_low = inner_low, inner_high, d_high
            inner_high = low + _GOLDEN * (high - low)
            d_high = _distance(track.position(t - inner_high), point)
    lag = (low + high) / 2.0
    return _distance(track.position(t - lag), point), lag


def _fit(track, t, point, low, high, tolerance):
    """(distance, lag, lags within tolerance) for the lag in [low, high] that fits a sample best.

    Where several lags fit equally well (the camera stands still) the one nearest to zero wins.
    """
    steps = max(1, int(math.ceil((high - low) / _GRID_S)))
    lags = [low + (high - low) * index / steps for index in range(steps + 1)]
    distances = [_distance(track.position(t - lag), point) for lag in lags]
    candidates = []
    for index, distance in enumerate(distances):
        left = distances[index - 1] if index > 0 else float("inf")
        right = distances[index + 1] if index < steps else float("inf")
        if distance < left and distance <= right:
            candidates.append(_refine(track, t, point, max(low, lags[index] - _GRID_S), min(high, lags[index] + _GRID_S)))
    if low <= 0.0 <= high:
        candidates.append((_distance(track.position(t), point), 0.0))
    within = [lag for index, lag in enumerate(lags) if distances[index] <= tolerance]
    within += [lag for distance, lag in candidates if distance <= tolerance]
    distance, lag = min(candidates, key=lambda item: (round(item[0], 6), abs(item[1])))
    return distance, lag, within


def _median(values):
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def check_track(zone, rows, tolerances=None, start=None, speed=1.0):
    """Compare a pass's camera samples with the zone's track.

    start: how the run started, "save" (also None) or "new_game": a straight zone is judged against the line
    from that start's point (see Track). The tolerances are the same for both.

    speed: how many of the samples' seconds passed in one second of this PC: 1.0 for a flight of the game, and
    RBENCH_FAKE_SPEED for a practice run, whose camera file counts route seconds (checks_api.fake_speed, never
    below 1.0). Only the longest time without a sample is judged by it: that limit is the PC's time.

    Returns a dict: status (pass, fail, unknown), reasons (plain sentences for a fail or an
    unknown), start (the start whose line judged the samples), and the numbers: rows, max_error_m and
    max_error_at_s (the largest distance of a sample from the route at its best-fitting time), tolerance_m,
    lag_median_s, lag_max_s, lag_limit_s, late_rows, early_rows, off_rows, max_yaw_error_deg, yaw_tolerance_deg,
    end_error_m, max_gap_s.
    """
    limits = dict(DEFAULT_TOLERANCES)
    limits.update(tolerances or {})
    track = Track(zone, start)
    yaw_limit = limits["yaw_deg_linear_zones"] if track.kind == "linear" else limits["yaw_deg_path_zones"]
    result = {
        "status": "unknown", "reasons": [], "start": track.start,
        "rows": len(rows), "max_error_m": None, "max_error_at_s": None,
        "tolerance_m": limits["position_m"], "lag_median_s": None, "lag_max_s": None, "lag_limit_s": limits["lag_max_s"],
        "late_rows": 0, "early_rows": 0, "off_rows": 0, "max_yaw_error_deg": None, "yaw_tolerance_deg": yaw_limit,
        "end_error_m": None, "max_gap_s": None,
    }
    needed = max(4, int(track.seconds / 2))
    if len(rows) < needed:
        result["reasons"].append("%d camera samples are too few to judge a flight of %g s (at least %d are needed)"
                                 % (len(rows), track.seconds, needed))
        return result
    rows = sorted(rows, key=lambda row: row[0])
    worst = (0.0, rows[0][0])
    lags = []
    kinds = []
    yaw_worst = None
    off_worst = None
    timing_worst = None
    for seconds, point, yaw in rows:
        distance, lag, within = _fit(track, seconds, point, -EARLY_SLACK_S, limits["lag_max_s"], limits["position_m"])
        if distance <= limits["position_m"]:
            kind = "on time"
            if yaw is not None:
                error = min(abs(math.remainder(track.yaw(seconds - candidate) - yaw, 360.0)) for candidate in within + [lag])
                if yaw_worst is None or error > yaw_worst[0]:
                    yaw_worst = (error, seconds)
        else:
            distance, lag, _within = _fit(track, seconds, point, -SEARCH_S, SEARCH_S, limits["position_m"])
            if distance > limits["position_m"]:
                kind = "off"
                if off_worst is None or distance > off_worst[0]:
                    off_worst = (distance, seconds)
            else:
                kind = "late" if lag > 0 else "early"
                if timing_worst is None or abs(lag) > abs(timing_worst[0]):
                    timing_worst = (lag, seconds)
        kinds.append(kind)
        if kind != "off":
            lags.append(lag)
        if distance > worst[0]:
            worst = (distance, seconds)
    result["max_error_m"], result["max_error_at_s"] = worst
    result["lag_median_s"] = _median(lags)
    result["lag_max_s"] = max(lags, key=abs) if lags else None
    result["late_rows"] = kinds.count("late")
    result["early_rows"] = kinds.count("early")
    result["off_rows"] = kinds.count("off")
    result["max_yaw_error_deg"] = yaw_worst[0] if yaw_worst else None
    times = [row[0] for row in rows]
    gaps = [times[0]] + [later - earlier for earlier, later in zip(times, times[1:])]
    if times[-1] < track.seconds:
        gaps.append(track.seconds - times[-1])
    result["max_gap_s"] = max(gaps)
    reasons = result["reasons"]
    if off_worst:
        reasons.append("%d of %d camera samples are off the route, the farthest %.2f m from it at %.1f s (tolerance %.2f m)"
                       % (result["off_rows"], len(rows), off_worst[0], off_worst[1], limits["position_m"]))
    bad_timing = [kind in ("late", "early") for kind in kinds]
    in_a_row = any(first and second for first, second in zip(bad_timing, bad_timing[1:]))
    if timing_worst and (in_a_row or sum(bad_timing) > LATE_SHARE * len(rows)):
        reasons.append("the camera was not where the route's clock puts it: %d of %d samples late and %d early, "
                       "the worst by %.2f s at %.1f s (limit %.2f s)"
                       % (result["late_rows"], len(rows), result["early_rows"], abs(timing_worst[0]), timing_worst[1],
                          limits["lag_max_s"]))
    if yaw_worst and yaw_worst[0] > yaw_limit:
        reasons.append("the camera's heading differs from the route's by %.2f degrees at %.1f s (tolerance %.2f)"
                       % (yaw_worst[0], yaw_worst[1], yaw_limit))
    if times[-1] >= track.seconds:
        result["end_error_m"] = _distance(rows[-1][1], track.end)
        # The last sample is a read-back like the others: it may show where the camera was a moment before the end.
        nearest, _lag, _within = _fit(track, times[-1], rows[-1][1], -EARLY_SLACK_S, limits["lag_max_s"],
                                      limits["end_position_m"])
        if result["end_error_m"] > limits["end_position_m"] and nearest > limits["end_position_m"]:
            reasons.append("the last camera sample is %.3f m from the route's end point (tolerance %.3f m, or a place "
                           "the camera passed in the last %.1f s)"
                           % (result["end_error_m"], limits["end_position_m"], limits["lag_max_s"]))
    # MAX_GAP_S is time of this PC. In a practice run's file, one second of the PC is `speed` seconds: without
    # this, 0.13 s in which the PC did not let the practice runner run at speed 40 read as a script that stopped
    # for 5 s, and a practice run on a busy PC was invalid by chance. A flight of the game has speed 1.0.
    gap_limit = MAX_GAP_S * speed
    if result["max_gap_s"] > gap_limit:
        reasons.append("no camera sample for %.1f s (limit %.1f s): the flight script was not running"
                       % (result["max_gap_s"], gap_limit))
    result["status"] = "fail" if reasons else "pass"
    return result


def check_quarters(start_qpc, checkpoints_qpc, end_qpc, qpc_hz, seconds, tolerance_s=QUARTER_TOLERANCE_S):
    """Each quarter of a flight against a quarter of the zone's seconds, and the whole flight against the
    zone's seconds.

    A missing mark fails: the plugin writes all five in every flight it finishes, so a flight without one is
    not the route's flight. Returns {"status", "reasons", "quarters_s": [four durations or None],
    "expected_s", "tolerance_s", "worst_s", "total_s"}.
    """
    expected = float(seconds) / 4.0
    points = list(checkpoints_qpc or [])[:3]
    marks = [start_qpc] + points + [None] * (3 - len(points)) + [end_qpc]
    result = {"status": "unknown", "reasons": [], "quarters_s": [None] * 4, "expected_s": expected,
              "tolerance_s": tolerance_s, "worst_s": None, "total_s": None}
    if not isinstance(qpc_hz, (int, float)) or isinstance(qpc_hz, bool) or qpc_hz <= 0:
        result["reasons"].append("the events carry no counter frequency")
        return result
    names = ("first", "second", "third", "fourth")
    missing = []
    worst = 0.0
    for index in range(4):
        if not isinstance(marks[index], int) or not isinstance(marks[index + 1], int):
            missing.append(names[index])
            continue
        duration = (marks[index + 1] - marks[index]) / float(qpc_hz)
        result["quarters_s"][index] = duration
        if abs(duration - expected) > abs(worst):
            worst = duration - expected
        if abs(duration - expected) > tolerance_s:
            result["reasons"].append("the %s quarter lasted %.2f s, not %.2f s (tolerance %.1f s)"
                                     % (names[index], duration, expected, tolerance_s))
    result["worst_s"] = worst
    if isinstance(start_qpc, int) and isinstance(end_qpc, int):
        total = (end_qpc - start_qpc) / float(qpc_hz)
        result["total_s"] = total
        if abs(total - float(seconds)) > tolerance_s:
            result["reasons"].append("the flight lasted %.2f s, not %.2f s (tolerance %.1f s)"
                                     % (total, float(seconds), tolerance_s))
    if missing:
        result["reasons"].append("the %s quarter cannot be timed: a mark of the flight is missing"
                                 % ", ".join(missing))
    result["status"] = "fail" if result["reasons"] else "pass"
    return result
