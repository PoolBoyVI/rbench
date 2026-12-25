# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import re
import shutil
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import checks_support as cs  # noqa: E402
from rbench import camcheck, plainwords, route, runners  # noqa: E402

REAL_DATA = "RBENCH_REAL_DATA"
CAMERA_FILE = re.compile(r"^p(\d+)-flight-camera\.csv$")


def real_route():
    return route.load_route("virage-reference")


def real_data_files(accept, depth=6):
    """Files under the folders named in RBENCH_REAL_DATA (separated by os.pathsep) that accept(path) takes."""
    found = []
    for root in os.environ.get(REAL_DATA, "").split(os.pathsep):
        if not root or not os.path.isdir(root):
            continue
        top = os.path.abspath(root).rstrip(os.sep).count(os.sep)
        for folder, dirs, files in os.walk(os.path.abspath(root)):
            dirs.sort()
            if folder.count(os.sep) - top >= depth:
                dirs[:] = []
            found += [os.path.join(folder, name) for name in sorted(files) if accept(os.path.join(folder, name))]
    return found


def _load(path):
    try:
        with open(path, encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def recorded_track_verdicts(folder):
    """{pass: status} of the camera.track checks rbench recorded in checks.json, or None without one."""
    checks = _load(os.path.join(folder, "checks.json"))
    if checks is None or not isinstance(checks.get("checks"), list):
        return None
    out = {}
    for item in checks["checks"]:
        scope = str(item.get("scope", "")) if isinstance(item, dict) else ""
        if item.get("status") != "pass" and plainwords._only_short_of_the_end(item.get("evidence")):
            continue            # the last sample is judged differently since: an older record says nothing about it
        if item.get("id") == "camera.track" and scope.startswith("pass:") and scope[5:].isdigit():
            out[int(scope[5:])] = item.get("status")
    return out


def flown_lower(zone, drop, delay=0.033):
    """Camera rows of a straight zone flown from a start `drop` metres below the route's A to the route's B, so the
    gap to the route's line shrinks to nothing at the end. One row a second from 1.0 s and a last one after the end,
    as the flight code writes them; each row shows the camera `delay` seconds earlier (one frame)."""
    position = zone["position"]
    lower = (position["A"][0], position["A"][1], position["A"][2] - drop)
    seconds = float(position["T"])
    rows = []
    for t in [*range(1, int(seconds)), seconds + 0.027]:
        share = min(max((t - delay) / seconds, 0.0), 1.0)
        point = tuple(a + (b - a) * share for a, b in zip(lower, position["B"]))
        rows.append((float(t), point, zone["orientation"]["yaw_deg"]))
    return rows


def recorded_flights():
    """[(folder, route name, {pass: zone}, {pass: verdict}, start)] of the run folders under RBENCH_REAL_DATA with
    camera files and a verdict recorded for them, told by content: rbench's run.json beside checks.json (the verdict
    of each pass's camera.track check). start: how the run started, which decides the line a straight zone is
    judged against."""
    folders = sorted({os.path.dirname(path) for path in real_data_files(
        lambda path: CAMERA_FILE.match(os.path.basename(path)) is not None)})
    out = []
    for folder in folders:
        run = _load(os.path.join(folder, "run.json"))
        if run is not None:
            verdicts = recorded_track_verdicts(folder)
            if not verdicts:
                continue
            name = run["route"].get("name") if isinstance(run.get("route"), dict) else run.get("route")
            zones = {entry["pass"]: entry["zone"] for entry in run.get("passes", [])
                     if isinstance(entry, dict) and isinstance(entry.get("pass"), int) and isinstance(entry.get("zone"), int)}
            out.append((folder, name or "virage-reference", zones, verdicts, runners.start_of_run(run)))
    return out


class RealFlights(unittest.TestCase):

    def test_real_flights_get_their_recorded_verdict(self):
        """Opt-in: every camera file under RBENCH_REAL_DATA with a recorded verdict gets that verdict again."""
        if not os.environ.get(REAL_DATA):
            self.skipTest("set %s=<folder> to check the camera files of real runs" % REAL_DATA)
        flights = recorded_flights()
        checked = 0
        routes = {}
        for index, (folder, name, zones, verdicts, start) in enumerate(flights, 1):
            if name not in routes:
                try:
                    routes[name] = route.load_route(name)
                except Exception:        # a route this checkout does not have
                    routes[name] = None
            if routes[name] is None:
                continue
            limits = camcheck.tolerances_of(routes[name])
            for number, verdict in sorted(verdicts.items()):
                path = os.path.join(folder, "p%d-flight-camera.csv" % number)
                if verdict not in ("pass", "fail", "warn") or number not in zones or not os.path.isfile(path):
                    continue
                with self.subTest(run=index, flight=number):
                    rows, problems = camcheck.read_camera_csv(path)
                    result = camcheck.check_track(camcheck.zone_of(routes[name], zones[number]), rows, limits,
                                                  start)
                    self.assertEqual(result["status"], verdict, result["reasons"])
                    if verdict == "pass":
                        self.assertEqual(problems, [])
                    checked += 1
        if not checked:
            self.skipTest("no camera file with a recorded verdict under %s" % REAL_DATA)

    def test_smoke_flights_pass(self):
        the_route = real_route()
        for runner in ("alder", "birch", "spruce"):
            with self.subTest(runner=runner):
                rows, problems = camcheck.read_camera_csv(
                    os.path.join(cs.FIXTURES, cs.SMOKE[runner]["name"] + "-p1-flight-camera.csv"))
                self.assertEqual(problems, [])
                result = camcheck.check_track(camcheck.zone_of(the_route, 1), rows, camcheck.tolerances_of(the_route))
                self.assertEqual(result["status"], "pass", result["reasons"])
                self.assertLess(result["max_error_m"], 0.001)
                self.assertLess(result["end_error_m"], 0.001)
        # spruce's 1132 ms hitch left one sample late, and one alone is no failure
        self.assertEqual(result["late_rows"], 1)
        self.assertGreater(result["lag_max_s"], 1.0)

    def test_smoke_quarters(self):
        for runner in ("alder", "birch", "spruce"):
            window = cs.smoke_windows(runner)[0]
            result = camcheck.check_quarters(window["start_qpc"], window["checkpoints_qpc"], window["end_qpc"],
                                             window["qpc_hz"], 60)
            self.assertEqual(result["status"], "pass", (runner, result))
            self.assertLess(abs(result["worst_s"]), 0.2)


class NewGameStart(unittest.TestCase):
    """The trial of 2026-12-23: VIrage 0.7.3's flight file started the game as a new game, in seven flights of two
    runners. Judged against the line of a flight from a save, every straight zone failed in the same way: the first
    camera row lay 0.0836 m below the line in the 60-second zones (0.0833 m in the 51-second zone), 24 of 60 samples
    were off the route, and the gap was gone at the end. That is a start 0.085 m lower, which the route file now
    holds as the start point of a new game. The limits are the same as before."""

    DROP_M = 0.085
    # zone: (its seconds, the largest distance from the save-start line in the trial, at 1.0 s)
    TRIAL = {1: (60, 0.0836), 2: (60, 0.0836), 3: (60, 0.0836), 4: (51, 0.0833)}

    def setUp(self):
        self.route = real_route()
        self.limits = camcheck.tolerances_of(self.route)

    def test_the_limits_are_todays(self):
        self.assertEqual(self.limits, camcheck.DEFAULT_TOLERANCES)
        self.assertEqual(self.limits["position_m"], 0.05)
        self.assertEqual(camcheck.DEFAULT_TOLERANCES,
                         {"position_m": 0.05, "lag_max_s": 0.5, "yaw_deg_linear_zones": 0.1, "yaw_deg_path_zones": 1.0,
                          "end_position_m": 0.01})

    def test_judged_as_a_flight_from_a_save_it_fails_as_the_trial_did(self):
        for number, (seconds, lowest) in self.TRIAL.items():
            zone = camcheck.zone_of(self.route, number)
            rows = flown_lower(zone, self.DROP_M)
            with self.subTest(zone=number):
                self.assertEqual(zone["duration_s"], seconds)
                result = camcheck.check_track(zone, rows, self.limits)
                self.assertEqual(camcheck.check_track(zone, rows, self.limits, "save"), result)
                self.assertEqual((result["status"], result["start"], result["rows"]), ("fail", "save", seconds))
                self.assertEqual((round(result["max_error_m"], 4), result["max_error_at_s"]), (lowest, 1.0))
                self.assertGreater(result["max_error_m"], self.limits["position_m"])
                # Nothing else is wrong with such a flight: on time, the right heading, and the end is reached.
                self.assertEqual(len(result["reasons"]), 1, result["reasons"])
                self.assertIn("camera samples are off the route", result["reasons"][0])
                self.assertEqual((result["late_rows"], result["early_rows"]), (0, 0))
                self.assertLess(result["max_yaw_error_deg"], 0.001)
                if seconds == 60:
                    # The words of the trial, and of rbench's first live flight (tests/test_plainwords.py CAMERA).
                    self.assertEqual(result["off_rows"], 24)
                    self.assertEqual(result["reasons"], ["24 of 60 camera samples are off the route, the farthest "
                                                         "0.08 m from it at 1.0 s (tolerance 0.05 m)"])

    def test_judged_as_a_new_game_it_passes(self):
        for number in self.TRIAL:
            zone = camcheck.zone_of(self.route, number)
            with self.subTest(zone=number):
                result = camcheck.check_track(zone, flown_lower(zone, self.DROP_M), self.limits, "new_game")
                self.assertEqual((result["status"], result["reasons"], result["start"]), ("pass", [], "new_game"))
                self.assertEqual(result["off_rows"], 0)
                self.assertLess(result["max_error_m"], 0.0001)
                self.assertEqual(result["tolerance_m"], 0.05)
                self.assertAlmostEqual(result["lag_median_s"], 0.033, places=3)

    def figures(self, drop, delay):
        """The trial's two figures for a start `drop` lower: the largest distance in a 60-second zone and in the
        51-second zone, judged from a save and rounded as the trial's were."""
        out = []
        for number in (1, 4):
            zone = camcheck.zone_of(self.route, number)
            out.append(round(camcheck.check_track(zone, flown_lower(zone, drop, delay), self.limits)["max_error_m"], 4))
        return tuple(out)

    def test_the_figures_leave_the_height_open_by_a_hundredth_of_the_limit(self):
        # The figures do not hold the first row's read-back delay. One frame (0.033 s) gives 0.085 m; for a delay
        # from none to 0.26 s the two figures together allow a drop from 0.0846 to 0.0851 m and nothing outside.
        trial = (self.TRIAL[1][1], self.TRIAL[4][1])
        self.assertEqual(self.figures(self.DROP_M, 0.033), trial)
        self.assertEqual(self.figures(0.08505, 0.0), trial)
        self.assertEqual(self.figures(0.08465, 0.26), trial)
        for drop, delay in ((0.0849, 0.0), (0.0852, 0.0), (0.0845, 0.26), (0.0848, 0.26)):
            with self.subTest(drop=drop, delay=delay):
                self.assertNotEqual(self.figures(drop, delay), trial)
        # Whichever it is, the new-game line is at most 0.0005 m off: a hundredth of the limit.
        for drop in (0.0846, 0.0851):
            for number in self.TRIAL:
                zone = camcheck.zone_of(self.route, number)
                with self.subTest(drop=drop, zone=number):
                    result = camcheck.check_track(zone, flown_lower(zone, drop), self.limits, "new_game")
                    self.assertEqual(result["status"], "pass", result["reasons"])
                    self.assertLess(result["max_error_m"], 0.0005)

    def test_a_flight_from_a_save_fails_as_a_new_game(self):
        # The other way round: the smoke flights started from a save, 0.085 m above the new-game line.
        zone = camcheck.zone_of(self.route, 1)
        for runner in ("alder", "birch", "spruce"):
            with self.subTest(runner=runner):
                rows, _problems = camcheck.read_camera_csv(
                    os.path.join(cs.FIXTURES, cs.SMOKE[runner]["name"] + "-p1-flight-camera.csv"))
                self.assertEqual(camcheck.check_track(zone, rows, self.limits)["status"], "pass")
                result = camcheck.check_track(zone, rows, self.limits, "new_game")
                self.assertEqual((result["status"], result["off_rows"]), ("fail", 24))
                self.assertEqual((round(result["max_error_m"], 4), round(result["max_error_at_s"], 1)), (0.0836, 1.0))

    def test_the_route_holds_both_start_points(self):
        self.assertEqual(camcheck.START_POINTS, {"save": "A", "new_game": "A_new_game"})
        self.assertEqual(set(camcheck.START_POINTS), set(route.STARTS))
        self.assertEqual(camcheck.DEFAULT_START, route.DEFAULT_START)
        for zone in self.route["zones"]:
            from_save, new_game = camcheck.Track(zone), camcheck.Track(zone, "new_game")
            with self.subTest(zone=zone["index"]):
                self.assertEqual((from_save.start, new_game.start), ("save", "new_game"))
                self.assertEqual(camcheck.Track(zone, "save").position(0), from_save.position(0))
                self.assertEqual(new_game.end, from_save.end)
                self.assertEqual(new_game.yaw(0), from_save.yaw(0))
                if zone["index"] in self.TRIAL:
                    self.assertEqual(new_game.position(0)[:2], from_save.position(0)[:2])
                    self.assertAlmostEqual(from_save.position(0)[2] - new_game.position(0)[2], self.DROP_M, 9)
                else:
                    # A way-point zone is flown as recorded, whatever the start.
                    self.assertNotIn("A_new_game", zone["position"])
                    for t in (0, 1.0, zone["duration_s"] / 3.0, zone["duration_s"]):
                        self.assertEqual(new_game.position(t), from_save.position(t))
                        self.assertEqual(new_game.yaw(t), from_save.yaw(t))


class SyntheticTracks(unittest.TestCase):

    def setUp(self):
        self.route = cs.synthetic_route()
        self.straight = camcheck.zone_of(self.route, 1)
        self.curve = camcheck.zone_of(self.route, 2)

    def check(self, zone, **kwargs):
        return camcheck.check_track(zone, cs.camera_rows(zone, **kwargs))

    def test_on_the_route(self):
        for zone in (self.straight, self.curve):
            result = self.check(zone)
            self.assertEqual(result["status"], "pass", result["reasons"])
            self.assertAlmostEqual(result["lag_median_s"], 0.033, places=2)
            self.assertLess(result["max_error_m"], 0.01)

    def test_leaving_the_route(self):
        for zone in (self.straight, self.curve):
            result = self.check(zone, offset=(0.0, 0.0, 2.0), offset_between=(20.0, 25.0))
            self.assertEqual(result["status"], "fail")
            self.assertGreaterEqual(result["off_rows"], 4)
            self.assertIn("off the route", result["reasons"][0])

    def test_a_stall(self):
        result = self.check(self.straight, stall=(20.0, 23.0))
        self.assertEqual(result["status"], "fail")
        self.assertGreaterEqual(result["late_rows"], 2)
        self.assertTrue(any("not where the route's clock puts it" in reason for reason in result["reasons"]))

    def test_the_wrong_speed(self):
        for zone in (self.straight, self.curve):
            result = self.check(zone, speed=1.05)
            self.assertEqual(result["status"], "fail", zone["index"])

    def test_looking_elsewhere(self):
        result = self.check(self.straight, yaw_error=2.0)
        self.assertEqual(result["status"], "fail")
        self.assertTrue(any("heading" in reason for reason in result["reasons"]))

    def test_stopping_short(self):
        result = self.check(self.straight, stop_at=40.0)
        self.assertEqual(result["status"], "fail")
        self.assertTrue(any("no camera sample" in reason for reason in result["reasons"]))

    def test_a_hole_is_time_of_the_pc_and_a_practice_runs_file_counts_route_seconds(self):
        # A practice run's camera file counts route seconds, RBENCH_FAKE_SPEED of them in one second of the PC. A
        # practice runner that the PC keeps waiting for a quarter of a second at speed 40 leaves a hole of 9 s in
        # it. No flight script stopped for five seconds there: judged in the file's seconds, a practice run would
        # be invalid whenever the PC was busy for a moment.
        rows = [row for row in cs.camera_rows(self.straight) if not 20.0 < row[0] < 28.0]
        flown = camcheck.check_track(self.straight, rows)
        self.assertEqual((flown["status"], len(flown["reasons"])), ("fail", 1), flown)
        self.assertIn("no camera sample for 9.2 s (limit 5.0 s): the flight script was not running", flown["reasons"])
        for speed in (2.0, 20.0, 40.0):
            practice = camcheck.check_track(self.straight, rows, speed=speed)
            self.assertEqual((practice["status"], practice["reasons"]), ("pass", []), speed)
            # Nothing else is read differently: the same samples, the same numbers.
            self.assertEqual({key: value for key, value in practice.items() if key not in ("status", "reasons")},
                             {key: value for key, value in flown.items() if key not in ("status", "reasons")})
        # More than five of the PC's seconds fail a practice run too; the sentence counts as the file does.
        rows = [row for row in cs.camera_rows(self.straight) if not 20.0 < row[0] < 33.0]
        practice = camcheck.check_track(self.straight, rows, speed=2.0)
        self.assertEqual(practice["status"], "fail", practice)
        self.assertIn("no camera sample for 14.3 s (limit 10.0 s): the flight script was not running",
                      practice["reasons"])
        self.assertEqual(camcheck.check_track(self.straight, rows, speed=40.0)["status"], "pass")
        # A flight of the game is judged as before, whether the speed is named or not.
        self.assertEqual(camcheck.check_track(self.straight, rows, None, None, 1.0),
                         camcheck.check_track(self.straight, rows))

    def test_the_last_sample_may_trail_like_the_others(self):
        # Live: every sample of a flight was 0.057 s old. The last one, read at 60.027 s, showed the camera 0.147 m
        # before the end, and the run did not count although the camera had flown the whole route.
        zone = camcheck.zone_of(real_route(), 1)
        track = camcheck.Track(zone)
        rows = [(t, track.position(t - 0.057), track.yaw(t)) for t in [*range(1, 60), 60.027]]
        result = camcheck.check_track(zone, rows, camcheck.tolerances_of(real_route()))
        self.assertEqual((result["status"], result["reasons"]), ("pass", []))
        self.assertAlmostEqual(result["end_error_m"], 0.147, places=2)

    def test_a_camera_that_stops_before_the_end_fails(self):
        for zone in (self.straight, self.curve):
            track = camcheck.Track(zone)
            for seconds_short, status in ((0.3, "pass"), (0.7, "fail"), (0.95, "fail")):
                rows = cs.camera_rows(zone)
                last = rows[-1][0]
                rows[-1] = (last, track.position(track.seconds - seconds_short), track.yaw(track.seconds))
                result = camcheck.check_track(zone, rows)
                with self.subTest(zone=zone["index"], seconds_short=seconds_short):
                    self.assertEqual(result["status"], status, result["reasons"])
                    if status == "fail":
                        self.assertIn("from the route's end point", result["reasons"][-1])
            # Beside the end point, and not a place the camera passed.
            rows[-1] = (last, tuple(value + 0.03 for value in track.end), rows[-1][2])
            self.assertEqual(camcheck.check_track(zone, rows)["status"], "fail")

    def test_one_late_sample_alone_passes(self):
        rows = cs.camera_rows(self.straight)
        track = camcheck.Track(self.straight)
        seconds, _point, yaw = rows[30]
        rows[30] = (seconds, track.position(seconds - 2.0), yaw)
        result = camcheck.check_track(self.straight, rows)
        self.assertEqual(result["status"], "pass", result["reasons"])
        self.assertEqual(result["late_rows"], 1)

    def test_too_few_samples_is_unknown(self):
        result = camcheck.check_track(self.straight, cs.camera_rows(self.straight)[:5])
        self.assertEqual(result["status"], "unknown")
        self.assertIn("too few", result["reasons"][0])

    def test_tolerances_come_from_the_route(self):
        limits = camcheck.tolerances_of({"checker": {"suggested_tolerances": {"position_m": 0.2, "lag_max_s": "x"}}})
        self.assertEqual(limits["position_m"], 0.2)
        self.assertEqual(limits["lag_max_s"], camcheck.DEFAULT_TOLERANCES["lag_max_s"])
        self.assertEqual(camcheck.tolerances_of(real_route())["position_m"], 0.05)

    def test_each_start_is_judged_against_its_own_line(self):
        for flown, other in (("save", "new_game"), ("new_game", "save")):
            rows = cs.camera_rows(self.straight, start=flown)
            with self.subTest(flown=flown):
                right = camcheck.check_track(self.straight, rows, None, flown)
                self.assertEqual((right["status"], right["reasons"], right["start"]), ("pass", [], flown))
                self.assertLess(right["max_error_m"], 0.01)
                wrong = camcheck.check_track(self.straight, rows, start=other)
                self.assertEqual((wrong["status"], wrong["start"]), ("fail", other))
                self.assertEqual(len(wrong["reasons"]), 1, wrong["reasons"])
                self.assertIn("off the route", wrong["reasons"][0])
                self.assertAlmostEqual(wrong["max_error_m"], 0.0836, places=3)
                # The two lines meet at the end, and they point the same way.
                self.assertLess(wrong["max_yaw_error_deg"], 0.001)
        rows = cs.camera_rows(self.straight)
        self.assertEqual(rows, cs.camera_rows(self.straight, start="save"))
        default = camcheck.check_track(self.straight, rows)
        self.assertEqual(camcheck.check_track(self.straight, rows, None, "save"), default)
        self.assertEqual(default["start"], "save")

    def test_a_way_point_zone_does_not_depend_on_the_start(self):
        rows = cs.camera_rows(self.curve)
        self.assertEqual(cs.camera_rows(self.curve, start="new_game"), rows)
        from_save = camcheck.check_track(self.curve, rows)
        new_game = camcheck.check_track(self.curve, rows, start="new_game")
        self.assertEqual((from_save["status"], new_game["status"], new_game["start"]), ("pass", "pass", "new_game"))
        self.assertEqual(dict(new_game, start="save"), from_save)

    def test_never_judged_against_the_other_starts_line(self):
        # A route file from before the new-game start has no such point: no verdict, never the save-start line.
        old = {"index": 1, "duration_s": 60, "position": {key: value for key, value in self.straight["position"].items()
                                                          if key != "A_new_game"}}
        rows = cs.camera_rows(self.straight, start="new_game")
        self.assertEqual(camcheck.check_track(old, cs.camera_rows(self.straight))["status"], "pass")
        with self.assertRaises(camcheck.RouteError) as caught:
            camcheck.check_track(old, rows, None, "new_game")
        self.assertEqual(str(caught.exception), "zone 1 has no start point for a flight that starts as a new game")
        for word in ("new game", "New_Game", "virage", "", 0, False, ("save",)):
            with self.subTest(word=word):
                for zone in (self.straight, self.curve):
                    with self.assertRaises(camcheck.RouteError):
                        camcheck.Track(zone, word)
                    with self.assertRaises(camcheck.RouteError):
                        camcheck.check_track(zone, rows, None, word)
                with self.assertRaises(camcheck.RouteError):
                    cs.camera_rows(self.straight, start=word)

    def test_a_zone_without_a_model(self):
        with self.assertRaises(camcheck.RouteError):
            camcheck.Track({"index": 9, "position": {"model": "teleport", "T": 10}})
        with self.assertRaises(camcheck.RouteError):
            camcheck.Track({"index": 9, "position": {"model": "linear", "A": [0, 0, 0], "B": [1, 1, 1]}})


class Quarters(unittest.TestCase):

    def test_exact(self):
        hz = 10000000
        result = camcheck.check_quarters(0, [15 * hz, 30 * hz, 45 * hz], 60 * hz, hz, 60)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["quarters_s"], [15.0, 15.0, 15.0, 15.0])

    def test_a_long_quarter_fails(self):
        hz = 10000000
        result = camcheck.check_quarters(0, [15 * hz, int(31.2 * hz), 45 * hz], 60 * hz, hz, 60)
        self.assertEqual(result["status"], "fail")
        self.assertIn("second quarter lasted 16.20 s", result["reasons"][0])

    def test_the_synthetic_runs_twenty_times_too_fast(self):
        hz = 10000000
        result = camcheck.check_quarters(0, [int(0.75 * hz), int(1.5 * hz), int(2.25 * hz)], 3 * hz, hz, 60)
        self.assertEqual(result["status"], "fail")

    def test_a_missing_mark_fails(self):
        # The plugin writes all five marks of every flight it finishes; a flight without one is not
        # the route's flight (review finding F7: it used to answer unknown, so the pass was ranked).
        hz = 10000000
        result = camcheck.check_quarters(0, [15 * hz, None, 45 * hz], 60 * hz, hz, 60)
        self.assertEqual(result["status"], "fail")
        self.assertIn("a mark of the flight is missing", result["reasons"][-1])
        result = camcheck.check_quarters(0, [15 * hz, 30 * hz], 60 * hz, hz, 60)
        self.assertEqual(result["status"], "fail")
        # Without a counter frequency nothing can be timed: that stays unknown.
        self.assertEqual(camcheck.check_quarters(0, [1, 2, 3], 4, None, 60)["status"], "unknown")

    def test_the_whole_flight_is_timed_too(self):
        hz = 10000000
        # Each quarter 0.9 s long (within 1 s), the flight 3.6 s long: the whole flight fails.
        marks = [int(15.9 * hz), int(31.8 * hz), int(47.7 * hz)]
        result = camcheck.check_quarters(0, marks, int(63.6 * hz), hz, 60)
        self.assertEqual(result["status"], "fail")
        self.assertIn("the flight lasted 63.60 s, not 60.00 s", result["reasons"][-1])
        self.assertAlmostEqual(result["total_s"], 63.6)


class CameraFiles(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="rbench-cam-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, text):
        path = os.path.join(self.folder, "p1-flight-camera.csv")
        with open(path, "w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
        return path

    def test_a_torn_last_line(self):
        path = self.write(cs.CAMERA_HEADER + "\n1.0,1,2,3,0,0,10,0\n2.0,1,2,3,0,0,nan,0\n3.0,1,2")
        rows, problems = camcheck.read_camera_csv(path)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(rows[1][2])
        self.assertEqual(len(problems), 1)

    def test_missing_columns(self):
        rows, problems = camcheck.read_camera_csv(self.write("seconds,x,y\n1,2,3\n"))
        self.assertEqual(rows, [])
        self.assertIn("lacks the column(s) z", problems[0])

    def test_a_missing_file(self):
        rows, problems = camcheck.read_camera_csv(os.path.join(self.folder, "none.csv"))
        self.assertEqual(rows, [])
        self.assertIn("cannot be read", problems[0])


if __name__ == "__main__":
    unittest.main()
