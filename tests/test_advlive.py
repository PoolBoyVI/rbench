# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""advlive.py: what the Advanced tab's live view is told while a run flies, and that it costs next to nothing.

Points: the points a feed makes of the runner's lines, the flights' marks and the memory looks, and the answer the
page gets. Light: nothing the feed is handed can raise into a run, and a line that says nothing meets no
expression. Measured: when the frame file is looked at (the reader itself is advtail's; here a stand-in counts
what it is asked to do). Examples: the answers made by hand for the page's builders have the feed's keys. Flown: a
practice run flown by the real harness beside a stand-in for the page (Windows; every clock in the others is the
test's own).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import json
import threading
import time
import unittest
from unittest import mock

import core_support
from rbench import advlive, logcheck

TESTS = os.path.dirname(os.path.abspath(__file__))
EXAMPLES = os.path.join(TESTS, "fixtures", "advanced", "examples")
HZ = 10000000
T0 = 5000000000                                         # the counter when the run's clock pair was read
UTC0 = logcheck.parse_utc("2026-12-24T08:00:00.000000Z")
RUN = "20261224T080000Z-alder-a"
JOB = "J20261224T080000Z"
PASS_1 = {"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": False}
PASS_2 = {"pass": 2, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}
FPS = ("%s  INFO alder_gpu::host: %.1f fps, %.1f ms/frame (13.3 ms preparing: copies 0.1 ms 0.9 MB; 0.1 ms on the "
       "GPU; 0.1 ms copying back 0.0 MB), 3600 draws/frame; dropped per frame: 0 without a host pipeline "
       "(%d being made), 0 indirect executions")
PRESENTS = ("%s  INFO alder_gpu::host: times between presents over %d frames: shortest %.1f ms, median %.1f, 95th "
            "percentile %.1f, 99th %.1f, longest %.1f; change from one to the next: median 0.4 ms, 95th percentile "
            "1.9, largest 4.2; total interval 5000000 us")
HITCH = ("%s  WARN alder_gpu::host: hitch: frame interval exceeded threshold dt_ms=%.1f present_ms=0.4 prep_ms=144.8 "
         "pso_wait_ms=%.1f copies_ms=0.0 draws=16 making=0")
STALL = "%s  INFO alder_gpu::pipeline::make: pipeline: stall on draw/dispatch ms=%d kind=\"graphics_no_depth\" rts=1"
HEAD_KEYS = ("seq", "kind", "source", "pass", "s", "run_s", "len_s")
ANSWER_KEYS = ["schema", "state", "job", "run", "practice", "speed", "capture", "estimate_left_s", "run_s", "pass",
               "passes", "game", "memory", "frames", "first", "last", "dropped", "more", "points", "next_s", "cost"]
LOOK = {"vram_mb": 7232.0, "card_used_mb": 8256.0, "ram_mb": 9280.0, "private_mb": 12352.0, "card_mb": 12288.0,
        "took_ms": 0.1}


def stamp(seconds):
    """The log stamp of a moment, given in seconds since the clock pair."""
    return logcheck.format_utc(UTC0 + int(round(seconds * 1e6))).replace("Z", "000Z")


class Clock:
    """A counter the test moves."""

    def __init__(self):
        self.ticks = T0

    def __call__(self):
        return self.ticks

    def at(self, seconds):
        self.ticks = T0 + int(seconds * HZ)
        return self.ticks


def new_feed(clock, **more):
    record = {"id": RUN, "qpc_hz": HZ, "clock_sync": [{"qpc": T0, "utc": "2026-12-24T08:00:00.000000Z"}]}
    return advlive.open(RUN, JOB, record, now=clock, **more)


def flight_event(entry, phase="flight", flight_s=None):
    return {"pass": entry["pass"], "zone": entry["zone"], "name": entry["name"], "phase": phase,
            "planned_s": entry["seconds"], "flight_s": flight_s, "measured": entry["measured"]}


class Tail:
    """Stands in for advtail.FrameTail and writes down what it is asked to do."""

    made = []

    def __init__(self, path, pid, hz):
        self.path, self.calls, self.state, self.flying = path, [], "waiting", False
        self.stats = {"looks": 0, "opens": 0, "failed_opens": 0, "bytes": 0, "rows": 0, "candles": 0, "wall_ms": 0.0,
                      "cpu_ms": 0.0, "longest_look_ms": 0.0, "cut_short": 0, "jumps": 0}
        Tail.made.append(self)

    def begin(self, start):
        self.calls.append(("begin", start))
        self.flying = True

    def look(self):
        self.calls.append("look")
        self.state = "on"
        self.stats["looks"] += 1
        return [{"s": 0.0, "len_s": 1.0, "n": 30, "min_ms": 30.9, "p25_ms": 32.6, "p50_ms": 33.9, "p75_ms": 34.9,
                 "max_ms": 86.7, "mean_ms": 34.9, "never_shown": 0, "stutters": 1, "stutter_lost_ms": 52.8}]

    def finish(self, end):
        self.calls.append(("finish", end))
        self.flying = False
        return []


class GrowingCapture:
    """A capture whose frame file can be read while it is written."""
    backend, grows, csv_path = "fake", True, "frames.csv"


def with_a_reader(test):
    """This build has a reader of the growing frame file: the stand-in above."""
    Tail.made = []
    patch = mock.patch.object(advlive, "_frame_reader", lambda: mock.Mock(FrameTail=Tail))
    patch.start()
    test.addCleanup(patch.stop)


class Points(unittest.TestCase):
    def setUp(self):
        self.addCleanup(advlive.forget)
        self.clock = Clock()
        self.feed = new_feed(self.clock)

    def fly(self, entry, at):
        self.feed.event("pass", flight_event(entry))
        self.feed.flight(entry, self.clock.at(at))

    def test_nothing_flies(self):
        advlive.forget()
        answer = advlive.answer()
        self.assertEqual((answer["schema"], answer["state"], answer["run"], answer["points"], answer["next_s"]),
                         ("rbench-advanced-live-1", "idle", None, [], None))
        self.assertEqual(list(answer), ANSWER_KEYS)
        # A real rbench: a run started now would not show measured frames, so the page offers no switch for them.
        self.assertEqual(answer["frames"], {"state": "absent" if advlive._frame_reader() is None else "locked",
                                            "note": None}, answer)
        json.dumps(answer)
        # The job's time left is the caller's to say (the route asks the job); the keys are the same with a feed.
        self.assertEqual(advlive.answer(estimate_left_s=1460)["estimate_left_s"], 1460)
        new_feed(self.clock)
        self.assertEqual(list(advlive.answer(estimate_left_s=7)), ANSWER_KEYS)
        self.assertEqual((advlive.answer(estimate_left_s=7)["estimate_left_s"], advlive.answer()["estimate_left_s"]),
                         (7, None))
        self.assertIs(advlive.current().answer()["estimate_left_s"], None)
        # What the route answers while a timed run or Play once is on: the idle answer, whatever flew last.
        self.assertEqual((advlive.idle()["state"], advlive.idle()["run"], advlive.idle()["points"],
                          list(advlive.idle())), ("idle", None, [], ANSWER_KEYS))
        self.assertEqual(advlive.answer()["run"], RUN)

    def test_the_two_periodic_lines_are_one_stretch_of_the_pass(self):
        feed = self.feed
        self.assertEqual(advlive.answer()["state"], "starting")
        feed.event("world_reached", {"seconds": 41.9, "accepts": 6})
        self.assertEqual(advlive.answer()["state"], "between")
        self.fly(PASS_2, 100.0)
        self.clock.at(105.01)
        feed.line(PRESENTS % (stamp(105.0), 150, 30.0, 33.3, 36.7, 40.0, 46.7))
        feed.line(FPS % (stamp(105.0001), 30.0, 33.3, 0))
        answer = advlive.answer()
        self.assertEqual((answer["state"], answer["run"], answer["job"], answer["next_s"]), ("flying", RUN, JOB, 2.0))
        self.assertEqual(answer["pass"], {"pass": 2, "zone": 1, "name": "island-road", "measured": True,
                                          "planned_s": 60, "window_s": 60.0, "phase": "flight", "flight_s": None,
                                          "elapsed_s": 5.01})
        self.assertEqual(len(answer["points"]), 1)
        point = answer["points"][0]
        self.assertEqual(point, {
            "seq": point["seq"], "kind": "stretch", "source": "game", "pass": 2, "s": 0.0, "run_s": 100.0,
            "len_s": 5.0, "n": 150, "fps": 30.0, "mean_ms": 33.3, "min_ms": 30.0, "p25_ms": None, "p50_ms": 33.3,
            "p75_ms": None, "p95_ms": 36.7, "p99_ms": 40.0, "max_ms": 46.7, "never_shown": None, "stutters": 0,
            "stutter_lost_ms": None, "draws": 3600, "being_made": 0, "draws_dropped": 0})
        self.assertEqual((answer["first"], answer["last"], answer["dropped"], answer["more"]),
                         (point["seq"], point["seq"], 0, False))
        self.assertEqual(advlive.answer(after=point["seq"])["points"], [])

    def test_a_stretch_belongs_to_the_pass_that_holds_its_middle(self):
        self.fly(PASS_1, 100.0)
        for at in (102.0, 103.0, 163.0):                # 3 of 5 s before the flight; in it; 3 of 5 s after its end
            if at == 163.0:
                self.feed.event("pass", flight_event(PASS_1, "finished", 60.04))
            self.feed.line(PRESENTS % (stamp(at), 150, 30.0, 33.3, 36.7, 40.0, 46.7))
            self.feed.line(FPS % (stamp(at), 30.0, 33.3, 0))
        places = [(point["pass"], point["s"]) for point in advlive.answer()["points"]]
        self.assertEqual(places, [(None, None), (1, -2.0), (None, None)])
        # The pass's own count follows the finished run's rule instead (logcheck.pass_figures): a report belongs to
        # the pass that holds its stamp. Two of the three stamps lie in the flight (100.0 to 160.04).
        self.assertEqual(advlive.answer()["passes"][0]["game_reports"], 2)

    def test_a_hitch_counts_for_the_pass_its_long_frame_overlaps(self):
        self.fly(PASS_1, 100.0)
        self.feed.line(HITCH % (stamp(100.1), 155.0, 0.0))          # began before the flight, ended in it
        self.feed.event("pass", flight_event(PASS_1, "finished", 60.0))
        self.feed.line(HITCH % (stamp(160.1), 155.0, 0.0))          # began in the flight, ended after it
        self.feed.line(HITCH % (stamp(161.0), 155.0, 0.0))          # after the flight
        self.feed.line(FPS % (stamp(161.0), 30.0, 33.3, 5))         # ... as is this report
        row = advlive.answer()["passes"][0]
        self.assertEqual((row["hitch_lines"], row["game_reports"], row["shader_reports"]), (2, 0, None))

    def test_hitches_stalls_and_shaders_being_built(self):
        self.fly(PASS_1, 100.0)
        self.feed.line(HITCH % (stamp(121.448), 155.0, 97.0))
        self.feed.line(HITCH % (stamp(127.0), 83.2, 0.0))
        self.feed.line(STALL % (stamp(125.6), 54))
        self.feed.line(FPS % (stamp(125.0), 51.1, 19.6, 14))        # an fps line by itself: no range, 5 s assumed
        points = advlive.answer()["points"]
        self.assertEqual([(p["kind"], p["s"], p["len_s"], p.get("ms"), p.get("shaders")) for p in points[:3]],
                         [("hitch", 21.293, 0.155, 155.0, True), ("hitch", 26.917, 0.083, 83.2, False),
                          ("stall", 25.546, 0.054, 54.0, True)])
        self.assertEqual(sorted(points[0]), sorted(HEAD_KEYS + ("ms", "shaders")))
        self.assertEqual((points[3]["kind"], points[3]["s"], points[3]["len_s"], points[3]["being_made"],
                          points[3]["min_ms"], points[3]["stutters"]), ("stretch", 20.0, 5.0, 14, None, None))
        # ... and the game's own account of the pass so far, under the names a finished run's columns have
        self.assertEqual(advlive.answer()["passes"], [
            {"pass": 1, "zone": 1, "name": "island-road", "measured": False, "planned_s": 60, "window_s": 60.0,
             "phase": "flight",
             "flight_s": None, "game_reports": 1, "game_fps": 51.1, "shader_reports": 1, "shader_most": 14,
             "hitch_lines": 2, "hitch_longest_ms": 155.0, "stall_lines": 1}])

    def test_the_passes_to_come_are_in_the_answer(self):
        advlive.forget()
        plan = [dict(PASS_1), dict(PASS_2), {"pass": "x"}, "no pass", {"zone": 3}]
        feed = advlive.open(RUN, JOB, {"qpc_hz": HZ, "passes": plan}, speed=5.0, now=self.clock)
        answer = advlive.answer()
        self.assertEqual((answer["state"], answer["pass"]), ("starting", None))
        self.assertEqual([(p["pass"], p["zone"], p["measured"], p["window_s"], p["phase"], p["game_reports"],
                           p["game_fps"], p["shader_reports"], p["hitch_lines"], p["hitch_longest_ms"])
                          for p in answer["passes"]],
                         [(1, 1, False, 12.0, None, 0, None, None, 0, None),
                          (2, 1, True, 12.0, None, 0, None, None, 0, None)], "what is no pass of a plan is left out")
        feed.event("pass", flight_event(PASS_1, "teleport"))
        self.assertEqual([p["phase"] for p in advlive.answer()["passes"]], ["teleport", None])
        self.assertEqual(advlive.answer()["state"], "starting")

    def test_a_long_frame_in_the_games_own_figures_marks_the_stretch(self):
        self.fly(PASS_2, 100.0)
        self.feed.line(PRESENTS % (stamp(110.0), 214, 10.8, 23.5, 34.4, 40.0, 57.7))
        self.feed.line(PRESENTS % (stamp(115.0), 230, 6.8, 17.8, 45.4, 70.7, 133.5))
        self.feed.end()
        points = advlive.answer()["points"]
        self.assertEqual([p["stutters"] for p in points], [1, 1], "a percentile line alone goes out by itself")
        self.assertEqual((points[0]["fps"], points[0]["stutter_lost_ms"]), (None, None),
                         "the game does not say what its long frames cost")
        self.feed.line(PRESENTS % (stamp(120.0), 150, 30.0, 33.3, 36.7, 40.0, 46.7))
        self.assertEqual(advlive.answer()["points"][-1]["stutters"], 1, "it waits for its fps line")
        self.feed.line(FPS % (stamp(120.0001), 30.0, 33.3, 0))
        self.assertEqual(advlive.answer()["points"][-1]["stutters"], 0, "46.7 ms is no stutter beside 33.3 ms")

    def test_memory_looks_and_the_practice_speed(self):
        advlive.forget()
        feed = new_feed(self.clock, speed=10.0, practice=True)
        feed.event("pass", flight_event(PASS_2))
        feed.flight(PASS_2, self.clock.at(10.0))
        feed.memory(dict(LOOK, qpc=self.clock.at(10.005)))
        feed.memory({"qpc": self.clock.at(10.205), "ram_mb": 9281.5, "took_ms": 0.1})   # Windows gave one value only
        feed.line(PRESENTS % (stamp(10.5), 150, 30.0, 33.3, 36.7, 40.0, 46.7))
        feed.line(FPS % (stamp(10.5), 30.0, 33.3, 0))
        answer = advlive.answer()
        self.assertEqual((answer["practice"], answer["speed"], answer["pass"]["window_s"]), (True, 10.0, 6.0))
        # A practice job's plan is counted at a real job's speed (13 minutes for a job of two): the view says
        # nothing of the time left then. A real run is told what the job says: test_nothing_flies.
        self.assertIsNone(advlive.answer(estimate_left_s=780)["estimate_left_s"])
        self.assertEqual(answer["memory"], {"card_mb": 12288.0})
        look, bare, stretch = answer["points"]
        self.assertEqual({key: look[key] for key in look if key not in ("seq", "run_s")},
                         {"kind": "memory", "source": "counters", "pass": 2, "s": 0.005, "len_s": 0.0,
                          "vram_mb": 7232.0, "card_used_mb": 8256.0, "ram_mb": 9280.0, "private_mb": 12352.0})
        self.assertEqual((bare["s"], bare["vram_mb"], bare["ram_mb"]), (0.205, None, 9281.5))
        self.assertEqual((stretch["s"], stretch["len_s"]), (0.0, 0.5))

    def test_a_look_that_comes_before_the_flights_own_mark(self):
        # The pass event reaches the feed a moment before the flight's own start mark; a memory look can come
        # between the two. It is placed by the moment the event was read and put right when the mark is there.
        self.clock.at(100.2)
        self.feed.event("pass", flight_event(PASS_2))
        self.feed.memory(dict(LOOK, qpc=self.clock.at(100.3)))
        self.assertEqual([(p["pass"], p["s"]) for p in advlive.answer()["points"]], [(2, 0.1)])
        self.feed.flight(PASS_2, T0 + 100 * HZ)
        self.assertEqual([(p["pass"], p["s"]) for p in advlive.answer()["points"]], [(2, 0.3)])
        self.assertEqual(advlive.answer()["pass"]["elapsed_s"], 0.3)

    def test_the_end_and_the_next_run(self):
        self.fly(PASS_2, 100.0)
        self.feed.line(FPS % (stamp(105.0), 30.0, 33.3, 0))
        first = advlive.answer()["points"][-1]["seq"]
        self.feed.event("pass", flight_event(PASS_2, "finished", 60.04))
        between = advlive.answer()
        self.assertEqual((between["state"], between["next_s"], between["pass"]["flight_s"],
                          between["pass"]["elapsed_s"]), ("between", 5.0, 60.04, None))
        self.feed.end()
        ended = advlive.answer(after=first)
        self.assertEqual((ended["state"], ended["next_s"], ended["points"]), ("ended", None, []))
        self.assertEqual(ended["pass"]["pass"], 2, "the pass that flew last stays in the answer")
        other = advlive.open("20261224T082000Z-birch-a", JOB, {}, now=self.clock)
        other.line(FPS % (stamp(700.0), 60.0, 16.7, 4))
        answer = advlive.answer(after=first)
        self.assertEqual((answer["run"], answer["state"], len(answer["points"])),
                         ("20261224T082000Z-birch-a", "starting", 1))
        self.assertGreater(answer["points"][0]["seq"], first)

    def test_the_end_does_not_wait_for_a_look_that_hangs(self):
        """A look at the frame file that does not come back (a disk that hangs) must not hold a run's end: end()
        gives it half a second, then the run goes on to its analysis."""
        self.fly(PASS_1, 10.0)
        looking = self.feed._looking
        self.assertTrue(looking.acquire(timeout=5), "a look is under way and stays so")
        over = threading.Event()
        ending = threading.Thread(target=lambda: (self.feed.end(), over.set()), daemon=True)
        ending.start()
        try:
            self.assertTrue(over.wait(30), "end() waited for the look for ever")
        finally:
            looking.release()
            ending.join(30)
        self.assertEqual(advlive.answer()["state"], "ended")

    def test_what_is_kept_is_bounded(self):
        self.fly(PASS_1, 100.0)
        for index in range(advlive.MAX_MARKS_PER_PASS + 50):
            self.feed.line(HITCH % (stamp(101.0 + index * 0.1), 83.2, 0.0))
        with mock.patch.object(advlive, "MAX_ANSWER_POINTS", 150):
            answer = advlive.answer()
        self.assertEqual((len(self.feed.points), answer["dropped"], len(answer["points"]), answer["more"],
                          answer["next_s"]), (advlive.MAX_MARKS_PER_PASS, 50, 150, True, 0.0))
        self.assertEqual((answer["passes"][0]["hitch_lines"], answer["passes"][0]["hitch_longest_ms"]),
                         (advlive.MAX_MARKS_PER_PASS + 50, 83.2), "a mark that is no longer kept is still counted")
        self.assertEqual(self.feed.points.maxlen, advlive.MAX_POINTS)

    def test_a_cut_answer_is_followed_by_the_rest(self):
        # 3,000 points wait. The first answer holds the oldest 2,000 and says that more wait; the page asks again
        # from the highest number it GOT (not from `last`, the newest the feed keeps): every point comes once.
        for index in range(3000):
            self.feed.memory(dict(LOOK, qpc=self.clock.at(1.0 + index * 0.001)))
        first = advlive.answer()
        self.assertEqual((len(first["points"]), first["more"], first["next_s"]),
                         (advlive.MAX_ANSWER_POINTS, True, 0.0))
        got = max(point["seq"] for point in first["points"])
        self.assertEqual((first["points"][0]["seq"], got, first["last"]),
                         (first["first"], first["first"] + 1999, first["first"] + 2999))
        second = advlive.answer(after=got)
        self.assertEqual((len(second["points"]), second["more"], second["next_s"]), (1000, False, 5.0))
        numbers = [point["seq"] for point in first["points"] + second["points"]]
        self.assertEqual(numbers, list(range(first["first"], first["first"] + 3000)))
        self.assertEqual(advlive.answer(after=first["last"])["points"], [])

    def test_the_account_of_a_run(self):
        self.fly(PASS_2, 100.0)
        self.feed.line("2026-12-24T08:01:45.000000Z  INFO alder_gpu::host: swap chain: presenting to a window")
        self.feed.line(FPS % (stamp(105.0), 30.0, 33.3, 0))
        advlive.answer()
        account = self.feed.account()
        self.assertEqual(sorted(account), sorted(advlive.EMPTY_ACCOUNT))
        self.assertEqual({key: account[key] for key in ("asked", "lines", "read", "points", "frames")},
                         {"asked": 1, "lines": 2, "read": 1, "points": 1, "frames": None})
        self.assertIn("the page asked 1 time(s); 1 of the runner's 2 line(s) were read in", advlive.words(account))
        self.assertEqual(advlive.answer()["cost"]["asked"], 2)
        json.dumps(account)


class Light(unittest.TestCase):
    def setUp(self):
        self.addCleanup(advlive.forget)

    def test_a_line_without_a_cue_meets_no_expression(self):
        feed = new_feed(Clock())
        with mock.patch.object(logcheck, "read_line", side_effect=AssertionError("read")) as reader:
            for text in ("", "settings       menu: nothing", "2026-12-24T08:01:45.000000Z  INFO x: title: ending",
                         "2026-12-24T08:01:45.000000Z  WARN x: stall: no progress", "console        series-x"):
                feed.line(text)
        self.assertEqual((reader.call_count, feed.stats["lines"], feed.stats["read"], len(feed.points)), (0, 5, 0, 0))
        self.assertEqual((feed.stats["errors"], feed.stats["parse_ms"]), (0, 0.0))

    def test_nothing_it_is_handed_can_raise(self):
        feed = new_feed(Clock())
        wrong = (lambda: feed.line(None), lambda: feed.line(b"60.0 fps, 16.7 ms/frame"), lambda: feed.line(7),
                 lambda: feed.event("pass", None), lambda: feed.flight({}, "x"), lambda: feed.flight(None, 5),
                 lambda: feed.memory(None), lambda: feed.memory({"qpc": "x"}))
        harmless = (lambda: feed.line(FPS % ("x", 1.0, 1.0, 0)), lambda: feed.line(" fps, hitch: stall on draw"),
                    lambda: feed.event("pass", {}), lambda: feed.event("pass", {"pass": "x", "phase": "flight"}),
                    lambda: feed.event(None, None), lambda: feed.event("world_reached", None), feed.end, feed.end)
        for call in wrong + harmless:
            call()
        answer = advlive.answer()
        self.assertEqual((answer["state"], answer["passes"], answer["points"]), ("ended", [], []))
        self.assertEqual((feed.stats["errors"], len(feed.points)), (len(wrong), 0))
        self.assertEqual(sorted(feed.account()), sorted(advlive.EMPTY_ACCOUNT))
        json.dumps(feed.account())

    def test_open_never_raises(self):
        def broken():
            raise OSError("no counter")

        records = (None, "text", 5, [], {"qpc_hz": "fast"}, {"qpc_hz": 0}, {"clock_sync": 5},
                   {"clock_sync": [5, {"qpc": "x", "utc": 7}, {"qpc": True, "utc": "2026-12-24T08:00:00.000000Z"}]},
                   {"passes": 5}, {"passes": [None, {"pass": 1, "seconds": "long"}, {"pass": 2, "seconds": -1}]})
        for record in records:
            with self.subTest(record=record):
                feed = advlive.open(RUN, None, record, speed="quick", practice=None, capture=object(), pid="x",
                                    now=broken)
                self.assertIs(advlive.current(), feed)
                feed.line(FPS % (stamp(5.0), 30.0, 33.3, 0))
                feed.event("pass", flight_event(PASS_1))
                feed.flight(PASS_1, 1)
                feed.memory(dict(LOOK, qpc=2))
                feed.end()
                account = feed.account()
                self.assertEqual(sorted(account), sorted(advlive.EMPTY_ACCOUNT))
                self.assertEqual((account["lines"], account["read"], feed.stats["errors"]), (1, 1, 0))
                answer = advlive.answer(measured=True)
                self.assertEqual((answer["state"], answer["speed"], len(answer["points"])), ("ended", 1.0, 2))
                json.dumps(answer)
        self.assertEqual([p["window_s"] for p in advlive.answer()["passes"]], [60.0, None],
                         "a length that is no number is not known")
        # Whatever goes wrong while a feed is made: the run gets one that does nothing, and the page hears "idle".
        with mock.patch.object(advlive, "Feed", side_effect=RuntimeError("no feed")):
            feed = advlive.open(RUN, JOB, {"qpc_hz": HZ}, now=Clock())
        for call in (lambda: feed.line(FPS % (stamp(5.0), 30.0, 33.3, 0)), lambda: feed.event("pass", None),
                     lambda: feed.flight(PASS_1, 1), lambda: feed.memory(None), feed.end):
            call()
        self.assertEqual(feed.account(), advlive.EMPTY_ACCOUNT)
        self.assertIsNot(feed.account(), advlive.EMPTY_ACCOUNT)
        self.assertEqual((advlive.current(), advlive.answer()["state"], feed.answer()["state"]), (None, "idle", "idle"))

    def test_words_on_every_account(self):
        self.assertEqual(advlive.words(advlive.EMPTY_ACCOUNT),
                         "the page asked 0 time(s); 0 of the runner's 0 line(s) were read in 0.0 ms")
        nobody = {"asked": 0, "lines": 93, "read": 77, "points": 67, "parse_ms": 5.56, "frames": None,
                  "lag_ms": {"mean": 10, "max": 20}}
        self.assertEqual(advlive.words(nobody), "the page asked 0 time(s); 77 of the runner's 93 line(s) were read in "
                         "5.6 ms; a line reached rbench 20 ms after its own time at most")
        frames = {"looks": 19, "opens": 20, "failed_opens": 0, "bytes": 383542, "rows": 1427, "candles": 21,
                  "wall_ms": 6.495, "cpu_ms": 5.988, "longest_look_ms": 1.209, "cut_short": 0, "jumps": 0,
                  "state": "ended"}
        self.assertEqual(advlive.words(dict(nobody, asked=22, frames=frames)),
                         "the page asked 22 time(s); 77 of the runner's 93 line(s) were read in 5.6 ms; a line "
                         "reached rbench 20 ms after its own time at most; the frame file was looked at 19 time(s) "
                         "and opened 20 time(s): 383542 bytes read in 6.5 ms, longest look 1.2 ms (ended)")
        for lag in (None, {}, {"mean": None, "max": None}, {"mean": 3}):
            self.assertEqual(advlive.words(dict(nobody, lag_ms=lag)),
                             "the page asked 0 time(s); 77 of the runner's 93 line(s) were read in 5.6 ms")
        # What no feed of this build makes still gets a sentence: the line is written after a run that flew.
        for account in (None, {}, [], "text", {"asked": "often"}, dict(nobody, lag_ms=7), dict(nobody, frames=7),
                        dict(nobody, frames={"looks": 1})):
            with self.subTest(account=account):
                self.assertIsInstance(advlive.words(account), str)
                self.assertTrue(advlive.words(account))

    def test_every_line_of_the_constructed_logs(self):
        """Each line of every constructed log goes through the feed as it would in a flight: nothing is lost."""
        folder = os.path.join(TESTS, "fixtures")
        logs = [name for name in sorted(os.listdir(folder)) if name.endswith(".log")]
        self.assertGreaterEqual(len(logs), 14)
        for name in logs:
            with open(os.path.join(folder, name), "rb") as handle:
                lines = handle.read().decode("utf-8", "replace").replace("\r\n", "\n").split("\n")
            wanted = [logcheck.read_line(line) for line in lines]
            wanted = [found for found in wanted if found]
            with mock.patch.object(advlive, "MAX_MARKS_PER_PASS", 10 ** 6), \
                    mock.patch.object(advlive, "MAX_POINTS", 10 ** 6):
                feed = new_feed(Clock())
                for line in lines:
                    feed.line(line)
                feed.end()
            kinds = [point["kind"] for point in feed.points]
            with self.subTest(log=name):
                self.assertEqual(feed.stats["read"], len(wanted))
                self.assertEqual(kinds.count("hitch"), sum(1 for found in wanted if found["kind"] == "hitch"))
                self.assertEqual(kinds.count("stall"), sum(1 for found in wanted if found["kind"] == "stall"))
                # An fps line with its "presents" line is one stretch; each of them alone is one too.
                self.assertEqual(kinds.count("stretch"), sum(1 for found in wanted if found["kind"] == "fps") + sum(
                    1 for index, found in enumerate(wanted) if found["kind"] == "presents"
                    and not (index + 1 < len(wanted) and wanted[index + 1]["kind"] == "fps"
                             and abs(wanted[index + 1]["utc_us"] - found["utc_us"]) <= advlive.PAIR_S * 1e6)))
                self.assertEqual(feed.stats["errors"], 0)


class Measured(unittest.TestCase):
    """When the frame file is looked at: only for a request that asks, only in a flight, once a second at most, and
    never after the end. The reader itself is advtail's; here a stand-in counts what it is asked to do."""

    def setUp(self):
        self.addCleanup(advlive.forget)
        with_a_reader(self)
        self.clock = Clock()

    def feed(self, capture):
        return new_feed(self.clock, capture=capture, pid=4242)

    def test_only_for_a_request_that_asks_in_a_flight(self):
        feed = self.feed(GrowingCapture())
        self.assertEqual(advlive.answer()["frames"], {"state": "off", "note": None})
        self.assertEqual(advlive.answer(measured=True)["frames"]["state"], "waiting", "no flight is on its way")
        feed.event("pass", flight_event(PASS_2))
        self.assertEqual((advlive.answer(measured=True)["points"], Tail.made), ([], []),
                         "the flight's own start mark has not come yet")
        feed.flight(PASS_2, self.clock.at(100.0))
        for _ in range(3):
            advlive.answer()
        self.assertEqual(Tail.made, [], "nobody asked for measured frames: no reader, no look")
        # A count, not a wait: with a second as long as an hour, six requests fall into one of them.
        with mock.patch.object(advlive, "LOOK_EVERY_S", 3600.0):
            first = advlive.answer(measured=True)
            tail = Tail.made[0]
            self.assertEqual((tail.path, tail.calls, first["frames"]["state"], first["next_s"]),
                             ("frames.csv", [("begin", T0 + 100 * HZ), "look"], "on", 1.0))
            point = first["points"][-1]
            self.assertEqual((point["kind"], point["source"], point["pass"], point["s"], point["len_s"], point["n"],
                              point["fps"], point["p25_ms"], point["p95_ms"], point["stutters"],
                              point["stutter_lost_ms"], point["being_made"]),
                             ("stretch", "measured", 2, 0.0, 1.0, 30, 30.0, 32.6, None, 1, 52.8, None))
            for _ in range(5):
                advlive.answer(measured=True)
            self.assertEqual(tail.calls.count("look"), 1, "asked six times in one second: one look")
            self.assertEqual(advlive.answer()["frames"]["state"], "off", "a request that does not ask is told off")
        with mock.patch.object(advlive, "LOOK_EVERY_S", 0.0):
            feed._next_look = 0.0                           # the second is over
            advlive.answer(measured=True)
            self.assertEqual(tail.calls.count("look"), 2)
            feed.event("pass", flight_event(PASS_2, "finished", 60.04))
            advlive.answer(measured=True)
            self.assertEqual(tail.calls[-1], ("finish", T0 + 100 * HZ + int(60.04 * HZ)), "the flight's last seconds")
            advlive.answer(measured=True)
            self.assertEqual(len(tail.calls), 4, "the flight is closed: nothing more to look at")
            feed.flight(PASS_1, self.clock.at(200.0))
            feed.end()
            self.assertEqual((advlive.answer(measured=True)["frames"]["state"], len(tail.calls)), ("ended", 4),
                             "after the end nothing is looked at, whatever is asked")
        frames = feed.account()["frames"]
        self.assertEqual((frames["looks"], frames["state"]), (2, "ended"))
        self.assertIn("the frame file was looked at 2 time(s)", advlive.words(feed.account()))

    def test_what_the_capture_allows(self):
        class Helper:
            backend, csv_path = "broker", "frames.csv"

        class Direct:
            backend, csv_path = "direct", "frames.csv"

        class Plain:
            backend, csv_path = "fake", "frames.csv"

        class Nowhere:
            backend, grows, csv_path = "fake", True, None

        class Odd:
            backend, grows, csv_path = "direct", "yes", "frames.csv"         # only a plain True counts

        for capture, state in ((Helper(), "locked"), (Direct(), "locked"), (Odd(), "locked"), (None, "locked"),
                               (Plain(), "practice"), (Nowhere(), "unreadable")):
            feed = self.feed(capture)
            feed.flight(PASS_2, self.clock.at(100.0))
            answer = advlive.answer(measured=True)
            self.assertEqual((answer["frames"]["state"], answer["frames"]["note"], answer["next_s"], Tail.made),
                             (state, advlive.FRAME_NOTES[state], 2.0, []), answer["frames"])
            self.assertIs(feed.account()["frames"], None)
        with mock.patch.object(advlive, "_frame_reader", lambda: None):
            feed = self.feed(GrowingCapture())
            feed.flight(PASS_2, self.clock.at(100.0))
            self.assertEqual(feed.answer(measured=True)["frames"], {"state": "absent", "note": None})
            self.assertEqual(advlive.answer(measured=True)["next_s"], 2.0)
        self.assertEqual(sorted(advlive.FRAME_NOTES), ["locked", "practice", "slow", "unreadable"])
        self.assertTrue(set(advlive.FRAME_NOTES) < set(advlive.FRAME_STATES))
        for note in advlive.FRAME_NOTES.values():
            self.assertNotIn("is locked", note, "the page never says that the file is locked")
            # No setting lets a real run show measured frames: no sentence may send the user to look for one.
            for word in ("this PC", "Settings", "Direct", "administrator", "helper"):
                self.assertNotIn(word, note)

    def test_a_real_run_never_gets_a_reader(self):
        """The recorder of a real run shares its frame file with nobody while it writes, so the file is not looked
        at while it is recorded: not once a second, not once, whatever the page asks and whatever its settings
        still say from a fake-mode session. One quiet sentence says when measured frames come."""
        class Direct:
            backend, csv_path = "direct", "frames.csv"

        class Helper:
            backend, csv_path = "broker", "frames.csv"

        sentence = "The frame file cannot be read while the recorder writes it. Measured frames come when the run ends."
        self.assertEqual(advlive.FRAME_NOTES["locked"], sentence)
        for capture in (Direct(), Helper()):
            feed = self.feed(capture)
            self.assertEqual(advlive.answer()["frames"], {"state": "locked", "note": sentence})
            feed.event("pass", flight_event(PASS_2))
            feed.flight(PASS_2, self.clock.at(100.0))
            with mock.patch.object(advlive, "LOOK_EVERY_S", 0.0):
                for _ in range(5):
                    answer = advlive.answer(measured=True)
                    self.assertEqual((answer["state"], answer["frames"], answer["next_s"]),
                                     ("flying", {"state": "locked", "note": sentence}, 2.0), answer["frames"])
                feed.event("pass", flight_event(PASS_2, "finished", 60.04))
                advlive.answer(measured=True)
            feed.end()
            self.assertEqual(advlive.answer(measured=True)["frames"], {"state": "locked", "note": sentence})
            self.assertEqual(Tail.made, [], "no reader was made: nothing looked at the frame file")
            self.assertIs(feed.account()["frames"], None, "run.json tells of no look")
            self.assertNotIn("frame file", advlive.words(feed.account()))

    def test_what_a_run_started_now_would_begin_with(self):
        """The idle answer's state of measured frames is what the page's switch goes by: it is offered only where a
        run can show measured frames, which is fake mode with a frame file that grows."""
        advlive.forget()
        rest = lambda **more: advlive.answer(measured=True, **more)["frames"]       # noqa: E731
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_GROW": "1"}):
            self.assertEqual((rest(), rest(practice=True)),
                             ({"state": "locked", "note": None}, {"state": "off", "note": None}))
            self.assertEqual((advlive.idle()["frames"], advlive.idle(practice=True)["frames"]),
                             ({"state": "locked", "note": None}, {"state": "off", "note": None}))
        for value in (None, "0", "", "yes"):
            kept = {key: text for key, text in os.environ.items() if key != "RBENCH_FAKE_GROW"}
            if value is not None:
                kept["RBENCH_FAKE_GROW"] = value
            with mock.patch.dict(os.environ, kept, clear=True):
                self.assertEqual((rest(), rest(practice=True)),
                                 ({"state": "locked", "note": None}, {"state": "practice", "note": None}), value)
        with mock.patch.object(advlive, "_frame_reader", lambda: None), \
                mock.patch.dict(os.environ, {"RBENCH_FAKE_GROW": "1"}):
            self.assertEqual(rest(practice=True), {"state": "absent", "note": None})

    def test_a_reader_that_fails_is_left_alone(self):
        feed = self.feed(GrowingCapture())
        feed.flight(PASS_2, self.clock.at(100.0))
        with mock.patch.object(Tail, "look", side_effect=OSError("no file")):
            answer = advlive.answer(measured=True)
        self.assertEqual((answer["frames"]["state"], answer["frames"]["note"], answer["points"]),
                         ("unreadable", advlive.FRAME_NOTES["unreadable"], []))
        advlive.answer(measured=True)
        self.assertEqual(Tail.made[0].calls, [("begin", T0 + 100 * HZ)], "it is not asked again in this run")

    def test_every_stretch_has_the_same_keys(self):
        feed = self.feed(GrowingCapture())
        feed.flight(PASS_2, self.clock.at(100.0))
        feed.line(PRESENTS % (stamp(105.0), 150, 30.0, 33.3, 36.7, 40.0, 46.7))
        feed.line(FPS % (stamp(105.0001), 30.0, 33.3, 0))
        game, measured = advlive.answer(measured=True)["points"]
        self.assertEqual((game["source"], measured["source"], sorted(game)), ("game", "measured", sorted(measured)))
        self.assertEqual(sorted(game), sorted(HEAD_KEYS + advlive.STRETCH_KEYS))
        self.assertEqual(len(advlive.STRETCH_KEYS), 16)


class Examples(unittest.TestCase):
    """The three live answers of a flying run cannot be made without a flight: they are written by hand, for the
    people and the tests that build the page. Their keys are held against a feed that is handed a little of
    everything. Values are not compared."""

    def setUp(self):
        self.addCleanup(advlive.forget)
        with_a_reader(self)

    def answers(self):
        """A constructed run in three moments: the warm lap with measured frames, the measured lap, the end."""
        clock = Clock()
        record = {"id": RUN, "qpc_hz": HZ, "clock_sync": [{"qpc": T0, "utc": "2026-12-24T08:00:00.000000Z"}],
                  "passes": [dict(PASS_1), dict(PASS_2)]}
        feed = advlive.open(RUN, JOB, record, speed=5.0, practice=True, capture=GrowingCapture(), pid=4242, now=clock)
        feed.line(FPS % (stamp(5.0), 62.3, 16.1, 0))
        feed.event("world_reached", {"seconds": 8.0, "accepts": 6})
        feed.event("pass", flight_event(PASS_1))
        feed.flight(PASS_1, clock.at(10.0))
        feed.line(PRESENTS % (stamp(11.0), 146, 30.8, 34.2, 37.7, 41.1, 47.9))
        feed.line(FPS % (stamp(11.0001), 29.2, 34.2, 14))
        feed.line(STALL % (stamp(11.2), 54))
        clock.at(11.5)
        warm = advlive.answer(measured=True, estimate_left_s=23)
        feed.line(HITCH % (stamp(16.0), 83.2, 0.0))
        feed.event("pass", flight_event(PASS_1, "finished", 12.0))
        feed.event("pass", flight_event(PASS_2))
        feed.flight(PASS_2, clock.at(24.0))
        feed.memory(dict(LOOK, qpc=clock.at(24.01)))
        feed.line(PRESENTS % (stamp(25.0), 150, 30.0, 33.3, 36.7, 40.0, 83.2))
        feed.line(FPS % (stamp(25.0001), 30.0, 33.3, 0))
        feed.event("pass", flight_event(PASS_2, "half"))
        clock.at(31.0)
        flying = advlive.answer(estimate_left_s=5)
        feed.event("pass", flight_event(PASS_2, "finished", 12.001))
        feed.end()
        return {"live-measured": warm, "live-flying": flying, "live-ended": advlive.answer(after=flying["last"])}

    def test_the_examples_have_the_answers_keys(self):
        made = self.answers()
        self.assertEqual([made[name]["state"] for name in ("live-measured", "live-flying", "live-ended")],
                         ["flying", "flying", "ended"])
        advlive.forget()
        made["live-idle"] = advlive.answer()
        # Every kind of point the feed makes, by what it is and where it comes from.
        keys_of = {}
        for answer in made.values():
            for point in answer["points"]:
                keys_of[(point["kind"], point["source"])] = sorted(point)
        self.assertEqual(sorted(keys_of), [("hitch", "game"), ("memory", "counters"), ("stall", "game"),
                                           ("stretch", "game"), ("stretch", "measured")])
        seen = set()
        for name, answer in sorted(made.items()):
            with open(os.path.join(EXAMPLES, name + ".json"), "rb") as handle:
                example = json.loads(handle.read().decode("utf-8"))["answer"]
            with self.subTest(example=name):
                self.assertEqual(list(example), list(answer), "the 21 keys, in their order")
                self.assertEqual(list(example), ANSWER_KEYS)
                for key in ("pass", "game", "memory", "frames", "cost"):
                    self.assertEqual(sorted(example[key] or {}), sorted(answer[key] or {}), key)
                for row in example["passes"]:
                    self.assertEqual(sorted(row), sorted(answer["passes"][0]))
                for point in example["points"]:
                    seen.add((point["kind"], point["source"]))
                    self.assertEqual(sorted(point), keys_of[(point["kind"], point["source"])], point["seq"])
                self.assertIn(example["state"], advlive.STATES)
                self.assertIn(example["frames"]["state"], advlive.FRAME_STATES)
        self.assertIn(("stretch", "game"), seen)
        self.assertIn(("stretch", "measured"), seen)


class Flown(unittest.TestCase):
    """A practice run flown by the real harness, with a stand-in for the page that asks as the live view does."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.addCleanup(advlive.forget)
        advlive.forget()
        self.answers, self.events = [], []

    def page(self, _work_dir, measured=False):
        after = 0
        for _ in range(4000):
            answer = advlive.answer(after, measured=measured)
            self.answers.append(answer)
            # As the page does: on from the highest number it got; without a point, never back.
            after = max([point["seq"] for point in answer["points"]] or [after, answer["last"] or 0])
            if answer["state"] == "ended":
                return
            time.sleep(0.02)

    def emit(self, type, run=None, **data):
        self.events.append((type, run, data))

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_a_practice_run_feeds_the_live_view(self):
        result = core_support.run_fake(self.work, zones="1", warm=True, speed=20, during=self.page, emit=self.emit)
        self.assertEqual(result["code"], 0, result["output"])
        run_id = next(run for type, run, _data in self.events if type == "run_created")
        states = [answer["state"] for answer in self.answers]
        order = [state for index, state in enumerate(states) if index == 0 or state != states[index - 1]]
        if order[-2:] == ["between", "ended"]:
            # The moment between the last flight's end and the run's can be shorter than the page's own look.
            order[-2:] = ["ended"]
        self.assertEqual(order, ["idle", "starting", "between", "flying", "between", "flying", "ended"])
        self.assertEqual({answer["run"] for answer in self.answers if answer["state"] != "idle"}, {run_id},
                         "the answer names the run that flies")
        named = [answer for answer in self.answers if answer["state"] != "idle"]
        self.assertEqual({tuple((row["pass"], row["zone"], row["measured"]) for row in answer["passes"])
                          for answer in named}, {((1, 1, False), (2, 1, True))},
                         "both passes of the run's plan are in every answer, flown or still to come")
        self.assertEqual([row["phase"] for row in named[0]["passes"]], [None, None])
        flown = named[-1]["passes"]
        self.assertEqual([(row["phase"], row["game_fps"], row["shader_reports"], row["hitch_lines"])
                          for row in flown], [("finished", 30.0, 0, 0)] * 2)
        # A 60 s zone and a pair of lines every 5 s of the route: 12 reports a flight, give or take a slow PC.
        self.assertTrue(all(8 <= row["game_reports"] <= 16 for row in flown), flown)
        points = [point for answer in self.answers for point in answer["points"]]
        self.assertEqual([point["seq"] for point in points], sorted({point["seq"] for point in points}),
                         "every point once, in order")
        game = [point for point in points if point["kind"] == "stretch" and point["pass"] is not None]
        self.assertGreaterEqual(len(game), 16)
        self.assertEqual({(point["source"], point["fps"], point["p50_ms"], point["being_made"], point["len_s"])
                          for point in game}, {("game", 30.0, 33.3, 0, 0.25)}, "the practice runner's own figures")
        self.assertTrue(all(point["s"] >= -0.126 for point in game), "a stretch belongs to the pass of its middle")
        looks = {point["pass"] for point in points if point["kind"] == "memory"}
        self.assertIn(2, looks)
        self.assertNotIn(1, looks, "memory is looked at in the measured lap only")
        live = result["record"]["live"]
        self.assertEqual(sorted(live), sorted(advlive.EMPTY_ACCOUNT))
        self.assertEqual((live["asked"] > 0, live["read"] >= 2 * len(game), live["frames"]), (True, True, None))
        self.assertIn("live view: the page asked", result["output"])
        with open(os.path.join(result["run_dir"], "memory.jsonl"), "rb") as handle:
            lines = handle.read().decode("utf-8").splitlines()
        self.assertEqual(json.loads(lines[0])["schema"], "rbench-memory-1")
        self.assertGreaterEqual(len(lines) - 1, result["record"]["memory"]["samples"])

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_the_lively_practice_runner(self):
        """RBENCH_FAKE_LIVELY=1: the practice runner's lines move, so that the live view has something to show."""
        with mock.patch.dict(os.environ, {"RBENCH_FAKE_LIVELY": "1"}):
            result = core_support.run_fake(self.work, zones="1", warm=True, speed=20, during=self.page)
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual(result["record"]["env"].get("RBENCH_FAKE_LIVELY"), "1")
        points = [point for answer in self.answers for point in answer["points"]]
        by_pass = {number: [point for point in points if point["pass"] == number] for number in (1, 2)}
        self.assertTrue({point.get("being_made") for point in by_pass[1]} & {14, 9, 4}, "shaders in the first flight")
        self.assertEqual({point.get("being_made") for point in by_pass[2] if point["kind"] == "stretch"}, {0})
        self.assertEqual([(point["kind"], point["ms"], point["shaders"]) for point in by_pass[1]
                          if point["kind"] in ("hitch", "stall")], [("stall", 54.0, True), ("hitch", 83.2, False)])
        self.assertEqual([(point["kind"], point["ms"]) for point in by_pass[2] if point["kind"] == "hitch"],
                         [("hitch", 83.2)], "one long frame where the route changes the game's clock")
        self.assertTrue(any(point["stutters"] == 1 and point["max_ms"] == 83.2 for point in by_pass[2]
                            if point["kind"] == "stretch"))
        self.assertGreater(len({point["fps"] for point in by_pass[2] if point["kind"] == "stretch"}), 3)
        rows = self.answers[-1]["passes"]
        self.assertEqual([(row["hitch_lines"], row["hitch_longest_ms"], row["stall_lines"]) for row in rows],
                         [(1, 83.2, 1), (1, 83.2, 0)])
        self.assertEqual((rows[0]["shader_most"] in (14, 9, 4), rows[1]["shader_most"]), (True, 0))

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_nobody_asks(self):
        result = core_support.run_fake(self.work, zones="1", speed=40)
        self.assertEqual(result["code"], 0, result["output"])
        live = result["record"]["live"]
        self.assertEqual((live["asked"], live["frames"], live["points"] > 0), (0, None, True))
        self.assertIn("live view: the page asked 0 time(s)", result["output"])


if __name__ == "__main__":
    unittest.main()
