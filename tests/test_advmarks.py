# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""rbench.advmarks: the marks on a chart's time axis of the Advanced tab and the series of its lower charts.

Two kinds of run are used. The two small runs of tests/fixtures/advanced/make_runs.py, whose log of the game is
written from their own frames: a mark must sit on the frame it tells of. And flights this file makes itself
(Flight): a frame every 20 ms, passes one after the other, two clock pairs, and only the files a test writes, so
that every second can be said exactly. Every value is made up.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import importlib.util
import json
import shutil
import unittest
from unittest import mock

import core_support
from rbench import advcache, advchart, advmarks, logcheck, report, runners

TESTS = os.path.dirname(os.path.abspath(__file__))
CREATED = "2026-12-01T10:00:00Z"
LOG_WAITS = "rbench reads the game's log of this run when no benchmark or game runs any more."
NO_LOG = "This run has no log of the game that could be placed in time."
PEAKS_ONLY = ("This run kept only the highest values of its memory. Runs made with this version of rbench keep a "
              "reading every 2 seconds of the measured lap.")
NOT_READ_HERE = "Memory is read in the measured lap only: there is no reading in this part."


def load_maker():
    """tests/fixtures/advanced/make_runs.py as a module (the maker of the constructed runs)."""
    if "rbench_advanced_runs" in sys.modules:
        return sys.modules["rbench_advanced_runs"]
    spec = importlib.util.spec_from_file_location(
        "rbench_advanced_runs", os.path.join(TESTS, "fixtures", "advanced", "make_runs.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules["rbench_advanced_runs"] = module
    spec.loader.exec_module(module)
    return module


def load_json(path):
    with open(path, "rb") as handle:
        return json.loads(handle.read().decode("utf-8-sig"))


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def of_kind(answer, *kinds):
    return [mark for mark in answer["marks"] if mark["kind"] in kinds]


class Flight:
    """A run folder made by a test. zones: (zone, planned seconds) of each pass; warm: a warm lap of the same zones
    first; speed: a practice run flies that many times faster than planned. The folder gets run.json and
    scenario.jsonl; a test writes the other files it needs. Frames: one every 20 ms, none of them long."""

    def __init__(self, root, zones=((1, 60),), warm=False, run_id="20261201T100000Z-alder-a", speed=1.0):
        maker = self.maker = load_maker()
        self.hz = maker.HZ
        self.folder = os.path.join(root, run_id)
        os.makedirs(self.folder)
        numbers = [zone for zone, _seconds in zones]
        planned = {zone: ("zone-%d" % zone, seconds) for zone, seconds in zones}
        flown = {zone: ("zone-%d" % zone, seconds / speed) for zone, seconds in zones}
        self.passes = maker.plan(numbers, warm, planned)
        self.events, self.windows = maker.events_of(maker.plan(numbers, warm, flown), maker.SMALL_TIMES)
        self.start = maker.CAPTURE_START
        self.end = self.events[-1]["qpc_ticks"] + 3 * self.hz
        entries = []
        for entry in self.passes:
            begin, _finish = self.windows[entry["pass"]]
            length = int(entry["seconds"] / speed * self.hz)
            entries.append(dict(entry, start_qpc=begin, end_qpc=self.windows[entry["pass"]][1],
                                checkpoints_qpc=[begin + length // 4, begin + length // 2, begin + 3 * length // 4]))
        self.frames = maker.frames_of(entries, range(self.start + 200_000, self.end, 200_000))
        first, last = self.start - self.hz, self.end + self.hz
        self.run = {"schema": "rbench-run-2", "id": run_id, "status": "complete", "qpc_hz": self.hz,
                    "passes": self.passes, "env": {},
                    "runner": {"name": "alder", "exe_name": "alder.exe", "process_id": maker.PROCESS_ID},
                    "clock_sync": [{"qpc": first, "utc": self.utc(first)}, {"qpc": last, "utc": self.utc(last)}],
                    "timeline_qpc": {"capture_started": self.start, "runner_started": self.start + 20_000,
                                     "hook_ready": self.start + 2 * self.hz,
                                     "first_event": self.events[0]["qpc_ticks"],
                                     "finished": self.events[-1]["qpc_ticks"],
                                     "runner_exited": self.events[-1]["qpc_ticks"] + self.hz}}
        if speed != 1.0:
            self.run["fake"] = {"speed": speed, "fail": ""}
        self.write("scenario.jsonl", "".join(json.dumps(event, separators=(",", ":")) + "\n" for event in self.events))
        self.save()

    def save(self):
        """Write run.json again after a test changed the record."""
        self.write("run.json", json.dumps(self.run, indent=1) + "\n")

    def write(self, name, text):
        write_text(os.path.join(self.folder, name), text)

    def utc(self, ticks):
        """The UTC stamp of a counter value on this run's clock, as a log line and a clock pair carry it."""
        return self.maker.utc_of(CREATED, (ticks - (self.start - self.hz)) / self.hz)

    def at(self, number, seconds):
        """The counter value `seconds` into the flight of a pass."""
        return self.windows[number][0] + int(round(seconds * self.hz))

    def report(self, ticks, fps=60.0, being_made=0, dropped=0):
        return ("%s  INFO alder_gpu::host: %.1f fps, %.1f ms/frame (6.7 ms preparing: copies 0.0 ms 0.0 MB; 0.0 ms on "
                "the GPU; 0.0 ms copying back 0.0 MB), 11 draws/frame; dropped per frame: %d without a host pipeline "
                "(%d being made), 0 indirect executions" % (self.utc(ticks), fps, 1000.0 / fps, dropped, being_made))

    def hitch(self, ticks, ms, waited=0.0):
        return ("%s  WARN alder_gpu::host: hitch: frame interval exceeded threshold dt_ms=%.1f present_ms=0.4 "
                "prep_ms=1.0 pso_wait_ms=%.1f draws=16 making=%d" % (self.utc(ticks), ms, waited, 1 if waited else 0))

    def stall(self, ticks, ms):
        return ("%s  INFO alder_gpu::pipeline::make: pipeline: stall on draw/dispatch ms=%d kind=\"graphics\" rts=1 "
                "made_here=true" % (self.utc(ticks), ms))

    def line(self, ticks, level, text):
        return "%s  %s alder_gpu::host: %s" % (self.utc(ticks), level, text)

    def log(self, *lines):
        self.write("runner.log", "".join(line + "\n" for line in lines))

    def marks(self, scope=("pass", 1), *window, **more):
        return advmarks.marks(self.folder, self.run, self.frames, scope, *window, **more)


class Made(unittest.TestCase):
    """A folder for the flights a test makes; what advmarks keeps in memory is dropped after every test."""

    def setUp(self):
        self.maker = load_maker()
        self.root = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.root)
        advmarks.forget()
        self.addCleanup(advmarks.forget)

    def flight(self, *args, **more):
        return Flight(self.root, *args, **more)


class SmallRuns(Made):
    """The maker's two small runs (two zones of 6 s, a warm lap), made once for the class."""

    @classmethod
    def setUpClass(cls):
        cls.maker = load_maker()
        cls.made = core_support.temp_dir()
        cls.addClassCleanup(core_support.remove_dir, cls.made)
        cls.runs = os.path.join(cls.made, "runs")
        cls.old, cls.new = cls.maker.write_small(cls.runs)
        cls.loaded = {}

    def of(self, run_id):
        """(folder, run.json, Frames) of one of the two runs."""
        if run_id not in self.loaded:
            folder = os.path.join(self.runs, run_id)
            run = load_json(os.path.join(folder, "run.json"))
            self.loaded[run_id] = (folder, run, advcache.frames_from(folder, run))
        return self.loaded[run_id]

    def marks(self, run_id, scope, *window, **more):
        folder, run, frames = self.of(run_id)
        return advmarks.marks(folder, run, frames, scope, *window, **more)

    def copy(self, run_id):
        """(folder, run.json, Frames) of a copy a test may change."""
        folder = os.path.join(self.root, run_id)
        shutil.copytree(os.path.join(self.runs, run_id), folder)
        return folder, self.of(run_id)[1], self.of(run_id)[2]


class OnTheFrames(SmallRuns):
    """The marks of a run whose log was written from its own frames."""

    def test_the_answer(self):
        answer = self.marks(self.new, ("pass", 4))
        self.assertEqual(list(answer), ["schema", "run", "scope", "origin", "from_s", "to_s", "left_out", "marks",
                                        "sources", "series"])
        self.assertEqual((answer["schema"], answer["run"], answer["scope"], answer["origin"], answer["from_s"],
                          answer["to_s"], answer["left_out"]),
                         ("rbench-advanced-marks-1", self.new, "pass", "pass_start", 0.0, 6.04, 0))
        self.assertEqual((advmarks.MAX_MARKS, advmarks.ABOUT_FROM_S, advmarks.JOIN_S, advmarks.KEPT_RUNS),
                         (400, 0.05, 7.5, 4))
        for mark in answer["marks"]:
            self.assertEqual(list(mark)[:1], ["kind"])
            for name in ("kind", "source", "at_s", "within_s", "about", "text"):
                self.assertIn(name, mark)
            self.assertIn(mark["source"], ("route", "game", "rbench"))
            self.assertEqual(mark["about"], mark["within_s"] >= 0.05, mark)
        self.assertEqual([mark["at_s"] for mark in answer["marks"]], sorted(mark["at_s"] for mark in answer["marks"]))
        self.assertEqual(list(answer["sources"]), ["route", "game", "rbench"])
        self.assertEqual(answer["sources"]["route"], {"known": True, "text": ""})
        game = answer["sources"]["game"]
        self.assertEqual((game["known"], game["text"], game["clock"][:15]), (True, "", "two clock pairs"))
        self.assertGreater(game["lines"], game["reports"])
        self.assertEqual(answer["sources"]["rbench"]["known"], True)
        self.assertRegex(answer["sources"]["rbench"]["from"], r"^harness\.log, placed by \d+ of its lines$")
        self.assertEqual(list(answer["series"]), ["game", "memory"])
        self.assertEqual(self.marks(self.new, ("lap", "measured"))["origin"], "lap_start")
        self.assertEqual(self.marks(self.new, ("run",))["origin"], "capture_start")
        json.dumps(answer, allow_nan=False)

    def test_a_hitch_mark_sits_on_its_long_frame(self):
        _folder, _run, frames = self.of(self.new)
        entry = frames.pass_entry(4)
        long_frames = []                # (began, ended, ms) of every frame of 50 ms and more in the measured zone 2
        for index in range(entry["lo"] + 1, entry["hi"]):
            took = (frames.qpc[index] - frames.qpc[index - 1]) * 1000.0 / frames.hz
            if took >= 50.0:
                long_frames.append(((frames.qpc[index - 1] - entry["start_qpc"]) / frames.hz,
                                    (frames.qpc[index] - entry["start_qpc"]) / frames.hz, took))
        # Two while shaders were built, in a stretch that was 25 % slower as a whole, and the route's clock change.
        self.assertEqual([round(took) for _began, _ended, took in long_frames], [150, 175, 88])
        hitches = of_kind(self.marks(self.new, ("pass", 4)), "hitch")
        self.assertEqual(len(hitches), len(long_frames))
        for mark, (began, ended, _took) in zip(hitches, long_frames):
            # The game writes its line when the long frame ends: the mark ends where the frame ends, and reaches
            # back as far as the game says the frame took (the maker's game says less than the stretch made of it).
            self.assertLess(abs(mark["at_s"] - ended), 0.001, mark)
            self.assertLess(abs(mark["from_s"] - (mark["at_s"] - mark["ms"] / 1000.0)), 0.001, mark)
            self.assertGreater(mark["from_s"], began - 0.001, mark)
            self.assertEqual((mark["source"], mark["within_s"], mark["about"]), ("game", 0.001, False))
        self.assertEqual([mark["ms"] for mark in hitches], [120.0, 140.0, 88.0])
        self.assertEqual([(mark["text"], mark["shaders"]) for mark in hitches], [
            ("the game reported a hitch of 120 ms; it waited for shaders", True),
            ("the game reported a hitch of 140 ms; it waited for shaders", True),
            ("the game reported a hitch of 88 ms", False)])
        stalls = of_kind(self.marks(self.new, ("pass", 4)), "stall")
        self.assertEqual([(mark["at_s"], mark["from_s"], mark["ms"], mark["text"]) for mark in stalls],
                         [(1.8, 1.746, 54.0, "a draw waited 54 ms for a shader")])
        # The run that built no shader has the one long frame of the route's clock change and nothing else.
        self.assertEqual([mark["text"] for mark in of_kind(self.marks(self.old, ("pass", 4)), "hitch", "stall",
                                                           "shaders")], ["the game reported a hitch of 92 ms"])

    def test_checkpoints_are_exact(self):
        folder, _run, frames = self.of(self.new)
        entry = frames.pass_entry(4)
        found = of_kind(self.marks(self.new, ("pass", 4)), "checkpoint")
        self.assertEqual(found, [
            {"kind": "checkpoint", "source": "route", "at_s": at_s, "within_s": 0.0, "about": False, "text": text,
             "pass": 4}
            for at_s, text in ((1.5, "a quarter of the flight"), (3.0, "half of the flight"),
                               (4.5, "three quarters of the flight"))])
        self.assertEqual([entry["start_qpc"] + int(round(mark["at_s"] * frames.hz)) for mark in found],
                         entry["checkpoints_qpc"], "the events' own ticks")
        # In a lap every flight has its three, on the lap's axis: seconds since its first flight began.
        lap = of_kind(self.marks(self.new, ("lap", "measured")), "checkpoint")
        self.assertEqual([mark["pass"] for mark in lap], [3, 3, 3, 4, 4, 4])
        first = frames.pass_entry(3)["start_qpc"]
        self.assertEqual([mark["at_s"] for mark in lap[3:]],
                         [round((ticks - first) / frames.hz, 3) for ticks in entry["checkpoints_qpc"]])

    def test_the_clock_change_at_half_way_of_a_real_plan(self):
        marks = self.marks(self.new, ("pass", 4))["marks"]
        change = of_kind({"marks": marks}, "clock_change")
        self.assertEqual(change, [{"kind": "clock_change", "source": "route", "at_s": 3.0, "within_s": 0.0,
                                   "about": False, "hour": 22, "pass": 4, "text":
                                   "the route sets the game's clock to 22:00 here: one long frame is expected"}])
        # The long frame it costs begins right there: the game's own hitch line follows the mark.
        after = [mark for mark in marks if mark["kind"] == "hitch" and mark["at_s"] > 3.0]
        self.assertLess(after[0]["from_s"] - 3.0, 0.03)

    def test_the_start_and_the_end_in_the_whole_flight(self):
        answer = self.marks(self.new, ("run",))
        own = {mark["text"]: mark for mark in of_kind(answer, "start_step", "end_step") if mark["source"] == "rbench"}
        self.assertEqual(list(own), ["the frame capture started", "the game was started", "the flight code was ready",
                                     "the last flight was over", "the game had closed"])
        self.assertEqual((own["the frame capture started"]["at_s"], own["the frame capture started"]["kind"]),
                         (0.0, "start_step"))
        self.assertEqual((own["the flight code was ready"]["within_s"], own["the flight code was ready"]["about"]),
                         (0.25, True))
        self.assertEqual((own["the game had closed"]["kind"], own["the game had closed"]["about"]), ("end_step", False))
        self.assertEqual([mark["text"] for mark in of_kind(answer, "in_world", "session_end")],
                         ["the game is in the world", "the last flight is over"])
        self.assertEqual([(mark["pass"], mark["text"]) for mark in of_kind(answer, "teleport", "warmup")][:4], [
            (1, "pass 1: the camera is put at the zone's start"), (1, "pass 1: the wait before the flight begins"),
            (2, "pass 2: the camera is put at the zone's start"), (2, "pass 2: the wait before the flight begins")])
        self.assertEqual([mark["pass"] for mark in of_kind(answer, "checkpoint")],
                         [1] * 3 + [2] * 3 + [3] * 3 + [4] * 3)
        # One zone shows the flight and nothing of the time around it.
        between = ("start_step", "end_step", "in_world", "teleport", "warmup", "session_end", "note")
        self.assertEqual(of_kind(self.marks(self.new, ("pass", 4)), *between), [])
        self.assertEqual(of_kind(self.marks(self.new, ("lap", "measured")), "start_step", "end_step", "in_world",
                                 "session_end"), [])
        self.assertEqual([mark["pass"] for mark in of_kind(self.marks(self.new, ("lap", "measured")), "teleport")], [4])

    def test_memory_of_a_new_and_of_an_old_run(self):
        folder, _run, frames = self.of(self.new)
        entry = frames.pass_entry(4)
        with open(os.path.join(folder, "memory.jsonl"), "rb") as handle:
            rows = [json.loads(line) for line in handle.read().decode("utf-8").split("\n")[1:] if line]
        inside = [row for row in rows if entry["start_qpc"] <= row[0] <= entry["end_qpc"]]
        self.assertGreater(len(inside), 3)
        memory = self.marks(self.new, ("pass", 4))["series"]["memory"]
        self.assertEqual(list(memory), ["known", "card_mb", "every_s", "looks", "t_s", "text", "vram_mb",
                                        "card_used_mb", "ram_mb", "private_mb"])
        self.assertEqual((memory["known"], memory["card_mb"], memory["every_s"], memory["looks"], memory["text"]),
                         (True, 12288.0, 1.0, len(inside), ""))
        self.assertEqual(memory["t_s"], [round((row[0] - entry["start_qpc"]) / frames.hz, 3) for row in inside])
        self.assertEqual(memory["t_s"][0], 0.005)
        for place, name in enumerate(("vram_mb", "card_used_mb", "ram_mb", "private_mb"), 1):
            self.assertEqual(memory[name], [row[place] for row in inside], name)
        whole = self.marks(self.new, ("run",))["series"]["memory"]
        self.assertEqual(whole["looks"], len(rows), "every reading of the run lies in its whole flight")
        # A part in which nothing is read: the warm lap.
        warm = self.marks(self.new, ("pass", 2))["series"]["memory"]
        self.assertEqual((warm["known"], warm["looks"], warm["t_s"], warm["vram_mb"], warm["text"]),
                         (True, 0, [], [], NOT_READ_HERE))
        # A run made before the readings were kept has its highest values and says what newer runs have.
        self.assertEqual(self.marks(self.old, ("pass", 4))["series"]["memory"], {
            "known": False, "text": PEAKS_ONLY,
            "peaks": {"vram_mb": 7350.0, "ram_mb": 9420.0, "card_mb": 12288.0, "card_used_mb": 8420.0}})

    def test_a_run_without_a_log_says_so(self):
        folder, run, frames = self.copy(self.new)
        nothing = {"known": False, "text": NO_LOG}
        for what in ("no timed line", "empty", "missing"):
            with self.subTest(log=what):
                if what == "missing":
                    os.remove(os.path.join(folder, "runner.log"))
                else:
                    write_text(os.path.join(folder, "runner.log"), "" if what == "empty" else "started\nno time\n")
                answer = advmarks.marks(folder, run, frames, ("pass", 4))
                self.assertEqual((answer["sources"]["game"], answer["series"]["game"]), (nothing, nothing))
                self.assertEqual(sorted({mark["source"] for mark in answer["marks"]}), ["route"])
                self.assertEqual(len(of_kind(answer, "checkpoint")), 3)
                self.assertTrue(answer["series"]["memory"]["known"])
        os.remove(os.path.join(folder, "harness.log"))
        os.remove(os.path.join(folder, "scenario.jsonl"))
        sources = advmarks.marks(folder, run, frames, ("run",))["sources"]
        self.assertEqual(sources["rbench"], {"known": False, "text": "This run has no harness.log."})
        self.assertEqual(sources["route"], {"known": False, "text": "This run has no events of the route."})

    def test_twenty_requests_read_the_log_once(self):
        folder, run, frames = self.copy(self.new)
        scopes = [("pass", 4), ("pass", 3), ("pass", 1), ("lap", "measured"), ("lap", "warm"), ("run",)]
        with mock.patch.object(logcheck, "read_log", wraps=logcheck.read_log) as read_log, \
                mock.patch.object(logcheck, "reports", wraps=logcheck.reports) as reports:
            answers = []
            for number in range(20):
                window = () if number < 6 else (0.25 * number, 0.25 * number + 1.5)
                answers.append(advmarks.marks(folder, run, frames, scopes[number % 6], *window))
            self.assertEqual((read_log.call_count, reports.call_count), (1, 1))
            self.assertEqual(len({json.dumps(answer, sort_keys=True) for answer in answers}), 20)
            # A file that changed is read again: here the log got one line more.
            before = advmarks.marks(folder, run, frames, ("pass", 4))
            with open(os.path.join(folder, "runner.log"), "ab") as handle:
                handle.write(b"2026-12-03T10:10:59.000000Z  WARN alder_gpu::host: one more line\n")
            after = advmarks.marks(folder, run, frames, ("pass", 4))
            self.assertEqual((read_log.call_count, reports.call_count), (2, 2))
            self.assertEqual(after["sources"]["game"]["lines"], before["sources"]["game"]["lines"] + 1)
            advmarks.marks(folder, run, frames, ("run",))
            self.assertEqual(read_log.call_count, 2)
        # What is kept gives the same answer as a first reading.
        advmarks.forget()
        self.assertEqual(advmarks.marks(folder, run, frames, ("pass", 4)), after)

    def test_a_large_log_is_not_read_beside_a_job(self):
        folder, run, frames = self.copy(self.new)
        waits = {"known": False, "text": LOG_WAITS}
        with mock.patch.object(logcheck, "read_log", wraps=logcheck.read_log) as read_log:
            # The log as it is is small: it is read whether a benchmark runs or not.
            small = advmarks.marks(folder, run, frames, ("pass", 4), may_read=False)
            self.assertEqual((read_log.call_count, small["sources"]["game"]["known"]), (1, True))
            with open(os.path.join(folder, "runner.log"), "ab") as handle:
                line = b"2026-12-03T10:10:59.000000Z DEBUG alder_gpu::host: " + b"a line that says nothing " * 4
                handle.write((line + b"\n") * (logcheck.QUIET_LOG_BYTES // len(line) + 1))
            self.assertGreater(os.path.getsize(os.path.join(folder, "runner.log")), logcheck.QUIET_LOG_BYTES)
            for _ in range(2):          # nothing is kept of it: the second request does not read it either
                held = advmarks.marks(folder, run, frames, ("pass", 4), may_read=False)
                self.assertEqual(read_log.call_count, 1)
                self.assertEqual((held["sources"]["game"], held["series"]["game"]), (waits, waits))
                self.assertEqual(of_kind(held, "hitch", "stall", "shaders"), [])
                # Everything else of the run is there.
                self.assertEqual(len(of_kind(held, "checkpoint")), 3)
                self.assertEqual(held["sources"]["rbench"]["known"], True)
                self.assertEqual(held["series"]["memory"], small["series"]["memory"])
            # When the benchmark is over the log is read, once, and from then on it is in memory.
            read = advmarks.marks(folder, run, frames, ("pass", 4))
            self.assertEqual(read_log.call_count, 2)
            self.assertEqual(read["marks"], small["marks"])
            self.assertEqual(read["series"]["game"], small["series"]["game"])
            again = advmarks.marks(folder, run, frames, ("pass", 4), may_read=False)
            self.assertEqual((read_log.call_count, again), (2, read))


class Constructed(Made):
    """Flights of this file: every second is the test's own."""

    def test_reports_in_a_row_are_one_mark(self):
        flight = self.flight()
        made = {5: 14, 10: 9, 15: 3, 24: 5, 29: 0, 34: 7, 39: 0}       # second of the pass: shaders being built
        flight.log(*[flight.report(flight.at(1, second), being_made=count) for second, count in made.items()])
        answer = flight.marks()
        self.assertEqual(of_kind(answer, "shaders"), [
            {"kind": "shaders", "source": "game", "from_s": 0.0, "at_s": 15.0, "within_s": 0.001, "about": False,
             "count": 3, "most": 14,
             "text": "the game reported shaders being built in 3 reports in a row, up to 14 at once"},
            # 9 s after the report before it: more than JOIN_S, so a stretch of its own, which is 7.5 s long.
            {"kind": "shaders", "source": "game", "from_s": 16.5, "at_s": 24.0, "within_s": 0.001, "about": False,
             "count": 1, "most": 5, "text": "the game reported 5 shaders being built"},
            # A report without shaders parts two that have some.
            {"kind": "shaders", "source": "game", "from_s": 29.0, "at_s": 34.0, "within_s": 0.001, "about": False,
             "count": 1, "most": 7, "text": "the game reported 7 shaders being built"}])
        # A window cuts first: its marks tell of the reports inside it.
        cut = of_kind(flight.marks(("pass", 1), 8.0, 20.0), "shaders")
        self.assertEqual([(mark["from_s"], mark["at_s"], mark["count"], mark["most"]) for mark in cut],
                         [(5.0, 15.0, 2, 9)])
        self.assertEqual(cut[0]["text"], "the game reported shaders being built in 2 reports in a row, up to 9 at once")

    def test_the_games_reports_as_a_series(self):
        flight = self.flight()
        seconds = (-3.0, 2.0, 7.0, 16.0, 21.0, 59.5, 61.0)
        flight.log(*[flight.report(flight.at(1, second), fps=50.0 + place, being_made=place % 2, dropped=place // 5)
                     for place, second in enumerate(seconds)])
        answer = flight.marks()
        self.assertEqual(answer["series"]["game"], {
            "known": True, "text": "as the game reports it, about every 5 seconds",
            # The reports whose stamp lies in the pass. Each covers the time back to the one before it, at most 7.5 s.
            "t_s": [2.0, 7.0, 16.0, 21.0, 59.5], "len_s": [5.0, 5.0, 7.5, 5.0, 7.5],
            "fps": [51.0, 52.0, 53.0, 54.0, 55.0], "frame_ms": [19.6, 19.2, 18.9, 18.5, 18.2],
            "being_made": [1, 0, 1, 0, 1], "draws_dropped": [0, 0, 0, 0, 1]})
        self.assertEqual(answer["sources"]["game"], {"known": True, "text": "", "clock": answer["sources"]["game"][
            "clock"], "lines": 7, "reports": 7})
        # The first report of a run has none before it: the 5 seconds the game reports in.
        whole = flight.marks(("run",))["series"]["game"]
        self.assertEqual((len(whole["t_s"]), whole["len_s"][:2]), (7, [5.0, 5.0]))
        fast = self.flight(run_id="20261201T101000Z-alder-a", speed=4.0)
        fast.log(fast.report(fast.at(1, 1.0)), fast.report(fast.at(1, 2.25)))
        self.assertEqual(fast.marks()["series"]["game"]["len_s"], [1.25, 1.25], "a practice run, four times as fast")
        # A window of the pass holds the reports of the window.
        self.assertEqual(flight.marks(("pass", 1), 5.0, 20.0)["series"]["game"]["t_s"], [7.0, 16.0])

    def test_an_error_report_and_draws_left_out(self):
        flight = self.flight()
        flight.log(flight.report(flight.at(1, 5.0), dropped=3),
                   flight.line(flight.at(1, 8.0), "INFO", "before the report"),
                   "alder: unhandled exception 0xC0000005 at 0x0000000140001000",
                   flight.line(flight.at(1, 8.2), "INFO", "after the report"),
                   flight.report(flight.at(1, 10.0)),
                   flight.line(flight.at(1, 12.0), "WARN", "the swap chain was made again"),
                   flight.line(flight.at(1, 13.0), "INFO", "input script: refused by the title"),
                   flight.line(flight.at(1, 14.0), "INFO", "render phases are built"),
                   flight.line(flight.at(1, 15.0), "INFO", "title: suspending"),
                   "alder: panic on thread 7")
        answer = flight.marks()
        self.assertEqual(of_kind(answer, "left_out"), [
            {"kind": "left_out", "source": "game", "at_s": 5.0, "within_s": 0.001, "about": False,
             "text": "the game reported that it left parts of the picture out", "draws_dropped": 3}])
        self.assertEqual(of_kind(answer, "error"), [
            # Its line has no time: it lies between its two neighbours that have one.
            {"kind": "error", "source": "game", "at_s": 8.2, "within_s": 0.2, "about": True,
             "text": "the game's log holds an error report", "from_s": 8.0},
            # The report at the log's very end has one such neighbour and stands there.
            {"kind": "error", "source": "game", "at_s": 15.0, "within_s": 0.05, "about": True,
             "text": "the game's log holds an error report", "from_s": 15.0}])
        self.assertEqual([(mark["at_s"], mark["source"], mark["text"]) for mark in of_kind(answer, "warning")], [
            (12.0, "game", "a warning of the game: alder_gpu::host: the swap chain was made again"),
            (13.0, "game", "a warning of the game: input script refused")])
        # A step of the game's start or end is shown where the time between flights is, not in one zone.
        self.assertEqual(of_kind(answer, "start_step", "end_step"), [])
        self.assertEqual([(mark["kind"], mark["source"], mark["text"]) for mark in
                          of_kind(flight.marks(("lap", "measured")), "start_step", "end_step")],
                         [("start_step", "game", "render phases built"), ("end_step", "game", "runner is closing")])
        steps = [words for _needle, words, _repeat in runners.LOG_MARKERS]
        self.assertEqual([words for words in advmarks.END_STEPS if words not in steps], [])

    def test_marks_outside_the_window_are_left_out(self):
        flight = self.flight()
        flight.log(*([flight.report(flight.at(1, second), being_made=2 if second == 20 else 0)
                      for second in range(5, 60, 5)]
                     + [flight.hitch(flight.at(1, 20.05), 120.0), flight.hitch(flight.at(1, 40.0), 90.0),
                        flight.stall(flight.at(1, 44.0), 60), flight.hitch(flight.at(1, 60.08), 100.0)]))
        whole = flight.marks()
        self.assertEqual((whole["from_s"], whole["to_s"]), (0.0, 60.04))
        self.assertEqual([(mark["kind"], mark["at_s"]) for mark in whole["marks"]], [
            ("checkpoint", 15.0), ("shaders", 20.0), ("hitch", 20.05), ("checkpoint", 30.0), ("hitch", 40.0),
            ("stall", 44.0), ("checkpoint", 45.0),
            # Its long frame began inside the flight and ended after it: it is the flight's, as the checks count it.
            ("hitch", 60.08)])
        part = flight.marks(("pass", 1), 19.5, 39.95)
        self.assertEqual((part["from_s"], part["to_s"], part["left_out"]), (19.5, 39.95, 0))
        self.assertEqual([(mark["kind"], mark["at_s"]) for mark in part["marks"]], [
            ("shaders", 20.0), ("hitch", 20.05), ("checkpoint", 30.0),
            # The hitch that ended at second 40 began at 39.91: a part of it lies in the window.
            ("hitch", 40.0)])
        self.assertEqual(part["series"]["game"]["t_s"], [20.0, 25.0, 30.0, 35.0])
        # The hitch that ended at 20.05 began at 19.93: a window that ends before that does not hold it.
        self.assertEqual([mark["kind"] for mark in flight.marks(("pass", 1), 10.0, 19.9)["marks"]], ["checkpoint"])
        self.assertEqual([(mark["kind"], mark["from_s"]) for mark in flight.marks(("pass", 1), 10.0, 19.96)["marks"]
                          if mark["kind"] == "hitch"], [("hitch", 19.93)])
        # A window is cut to the part it is of, and it must have a length.
        wide = flight.marks(("pass", 1), -5.0, 500.0)
        self.assertEqual((wide["from_s"], wide["to_s"], wide["marks"]), (0.0, 60.04, whole["marks"]))
        self.assertEqual(flight.marks(("pass", 1), 50.0)["from_s"], 50.0)
        # ... however far outside it is asked for: a number that no counter holds is held at the part's end.
        for window in ((-1e308, 1e308), (0.0, 1e308), (-1e308, 30.0)):
            far = flight.marks(("pass", 1), *window)
            self.assertEqual((far["from_s"], far["to_s"]), (0.0, 30.0 if window[1] == 30.0 else 60.04), window)
        self.assertEqual(flight.marks(("pass", 1), 1e300, 1e308)["marks"], [], "a window after the flight is empty")
        self.assertEqual(flight.marks(("pass", 1), None, 10.0)["to_s"], 10.0)
        for window in ((30.0, 30.0), (30.0, 12.0)):
            with self.assertRaises(advchart.UsageError) as refused:
                flight.marks(("pass", 1), *window)
            self.assertEqual(str(refused.exception), "to_s must be later than from_s")
        with self.assertRaises(advchart.NotFound):
            flight.marks(("pass", 9))

    def test_the_clock_changes_of_the_plan(self):
        half_way = {"BENCHMARK_P1_FLIGHT_HOUR": "12", "BENCHMARK_P1_FLIGHT_HOUR_AFTER_HALF": "22"}
        three = {"BENCHMARK_P2_FLIGHT_HOUR": "12", "BENCHMARK_P2_FLIGHT_HOUR_AFTER_HALF": "12",
                 "BENCHMARK_P2_FLIGHT_HOUR_CHANGES": "30000:22;60000:12;90000:22"}
        run = {"env": dict(half_way, **three)}
        self.assertEqual(advmarks.clock_changes(run, 1, 60, 1.0), [(30.0, 22, True)])
        # Zone 6: the entry half way (86 s) sets the hour it already is and is no change.
        self.assertEqual(advmarks.clock_changes(run, 2, 172, 1.0), [(30.0, 22, False), (60.0, 12, False),
                                                                    (90.0, 22, False)])
        self.assertEqual(advmarks.clock_changes(run, 2, 172, 4.0), [(7.5, 22, False), (15.0, 12, False),
                                                                    (22.5, 22, False)])
        self.assertEqual(advmarks.clock_changes(run, 1, 60.0, 2.0), [(15.0, 22, True)])
        # Without the second setting the hour stays; a change that sets the same hour again is none. Half way the
        # route sets the hour of its second setting, which is the first one's when it is left out.
        self.assertEqual(advmarks.clock_changes({"env": {"BENCHMARK_P1_FLIGHT_HOUR": "9"}}, 1, 60, 1.0), [])
        again = {"env": {"BENCHMARK_P1_FLIGHT_HOUR": "9", "BENCHMARK_P1_FLIGHT_HOUR_CHANGES": "10000:9;20000:15;"}}
        self.assertEqual(advmarks.clock_changes(again, 1, 60, 1.0), [(20.0, 15, False), (30.0, 9, True)])
        for nothing in ({}, {"env": None}, {"env": {}}, {"env": {"BENCHMARK_P1_FLIGHT_HOUR": "noon"}},
                        {"env": dict(half_way, BENCHMARK_P1_FLIGHT_HOUR_CHANGES="soon")},
                        {"env": dict(half_way, BENCHMARK_P1_FLIGHT_HOUR_CHANGES=30000)}, None):
            self.assertEqual(advmarks.clock_changes(nothing, 1, 60, 1.0), [], nothing)
        self.assertEqual(advmarks.clock_changes(run, 1, None, 1.0), [])
        self.assertEqual(advmarks.clock_changes(run, 3, 60, 1.0), [], "a pass the settings do not name")

        flight = self.flight(zones=((1, 60), (6, 172)))
        flight.run["env"] = dict(run["env"])
        flight.save()
        first = of_kind(flight.marks(("pass", 1)), "clock_change")
        self.assertEqual(first, [{"kind": "clock_change", "source": "route", "at_s": 30.0, "within_s": 0.0,
                                  "about": False, "hour": 22, "pass": 1, "text":
                                  "the route sets the game's clock to 22:00 here: one long frame is expected"}])
        second = of_kind(flight.marks(("pass", 2)), "clock_change")
        self.assertEqual([(mark["at_s"], mark["hour"], mark["within_s"], mark["about"], mark["pass"])
                          for mark in second],
                         [(30.0, 22, 0.1, True, 2), (60.0, 12, 0.1, True, 2), (90.0, 22, 0.1, True, 2)])
        self.assertEqual(second[1]["text"], "the route sets the game's clock to 12:00 here: one long frame is expected")
        # The change half way sits on the flight's own half mark, wherever that came: here 0.3 s late.
        late = flight.frames.pass_entry(1)["checkpoints_qpc"]
        late[1] += 3_000_000
        self.assertEqual([(mark["at_s"], mark["about"]) for mark in of_kind(flight.marks(("pass", 1)),
                                                                            "clock_change")], [(30.3, False)])
        # A practice run flies faster: the plan's seconds are divided by its speed.
        fast = self.flight(zones=((6, 172),), run_id="20261201T101000Z-alder-a", speed=4.0)
        fast.run["env"] = {key.replace("_P2_", "_P1_"): value for key, value in three.items()}
        fast.save()
        self.assertEqual([(mark["at_s"], mark["hour"]) for mark in of_kind(fast.marks(), "clock_change")],
                         [(7.5, 22), (15.0, 12), (22.5, 22)])

    def test_rbench_lines_from_the_jobs_events_and_from_harness_log(self):
        flight = self.flight(zones=((1, 60), (2, 60)))
        flight.run["job"] = {"id": "J20261201T100000Z", "index": 1, "of": 1}
        flight.save()
        warning = "WARNING pass 1 zone 1 zone-1: a window of another program lies over the game: Notepad"
        text = self.maker.harness_text(flight.run, flight.passes, flight.windows, (1, 40.2, warning.split(": ", 1)[1]))
        self.assertIn("] %s\n" % warning, text)
        flight.write("harness.log", text)
        jobs = os.path.join(self.root, "jobs")
        os.makedirs(os.path.join(jobs, "J20261201T100000Z"))
        events = []
        for line in text.splitlines():
            seconds, words = float(line[1:8]), line[10:]
            # The job's events carry the time to the millisecond; rbench sends a line 30 ms after the thing.
            ticks = flight.start - 1_000_000 + int(seconds * flight.hz)
            events.append({"v": 1, "seq": len(events) + 1, "utc": flight.utc(ticks)[:23] + "Z", "t": seconds,
                           "job": "J20261201T100000Z", "run": flight.run["id"], "type": "stage",
                           "data": {"text": words}})
        events.insert(3, dict(events[2], type="loading", data={"stage": "title image mapped"}))
        events.append(dict(events[0], run="20261201T110000Z-birch-a", data={"text": "WARNING of another run"}))
        write_text(os.path.join(jobs, "J20261201T100000Z", "events.jsonl"),
                   "".join(json.dumps(event) + "\n" for event in events) + '{"type": "stage", "cut off')

        by_job = flight.marks(("pass", 1), jobs_dir=jobs)
        by_harness = flight.marks(("pass", 1))
        self.assertEqual(by_job["sources"]["rbench"], {"known": True, "text": "", "from": "the job's events"})
        self.assertEqual(by_harness["sources"]["rbench"], {"known": True, "text": "",
                                                           "from": "harness.log, placed by 12 of its lines"})
        first, second = of_kind(by_job, "warning"), of_kind(by_harness, "warning")
        # The other program's name stays in harness.log: people pass pictures of this page on. The older tabs
        # keep it out the same way, with these words.
        said = "WARNING pass 1 zone 1 zone-1: a window of another program lies over the game; harness.log names it"
        self.assertIn("; harness.log names it", report.FLAG_WORDS["window_over_game"])
        self.assertEqual([(mark["source"], mark["text"]) for mark in first], [("rbench", said)])
        self.assertEqual([(mark["source"], mark["text"]) for mark in second], [("rbench", said)])
        self.assertNotIn("Notepad", json.dumps([by_job, by_harness]))
        # The mark's rule knows the line by the words rbench writes it with.
        with open(os.path.join(os.path.dirname(TESTS), "rbench", "supervise.py"), encoding="utf-8") as handle:
            self.assertIn('"WARNING %s: a window of another program lies over the game: %s"', handle.read())
        for several in ("Notepad, Another Program", "a name: with a colon"):
            line = "WARNING pass 3 zone 1 island-road: a window of another program lies over the game: " + several
            self.assertEqual(advmarks._shown(flight.folder, None)(line), "WARNING pass 3 zone 1 island-road: a "
                             "window of another program lies over the game; harness.log names it")
        # The same for what was in front in the game's place, in each line rbench says it with.
        for line in ("WARNING pass 1 zone 1 zone-1: the runner's window is not the foreground window",
                     "WARNING Windows did not bring the runner's window to the front before the first flight",
                     "the runner's window: not in front, 2560 x 1440 at 0, 0, above it: nothing"):
            self.assertEqual(advmarks._shown(flight.folder, None)(line + "; in front: Notepad.exe"),
                             line + "; harness.log says what was in front")
        with open(os.path.join(os.path.dirname(TESTS), "rbench", "supervise.py"), encoding="utf-8") as handle:
            self.assertIn('"WARNING %s; in front: %s"', handle.read())
        # Another warning of rbench is shown as it is.
        other = "WARNING pass 1 zone 1 zone-1: the runner's window is not the foreground window"
        self.assertEqual(advmarks._shown(flight.folder, None)(other), other)
        self.assertLess(abs(first[0]["at_s"] - 40.2), 0.05)
        self.assertLess(abs(second[0]["at_s"] - 40.2), 0.1)
        self.assertLess(abs(first[0]["at_s"] - second[0]["at_s"]), 0.15)
        self.assertEqual([(mark["within_s"], mark["about"]) for mark in first + second], [(0.05, True), (0.1, True)])
        # One zone shows rbench's warnings; its other lines stand where the time between flights is shown, but
        # those that only repeat an event of the route.
        self.assertEqual(of_kind(by_job, "note") + of_kind(by_harness, "note"), [])
        for answer in (flight.marks(("run",), jobs_dir=jobs), flight.marks(("run",))):
            # (The two lines of the very start lie at the edge of the capture: they are not looked at here.)
            notes = [mark["text"] for mark in of_kind(answer, "note") if mark["at_s"] > 1.0]
            self.assertEqual(notes, ["hook ready (shvi)", "plugin anchored: the game is in the world (6 accept(s) "
                                     "sent)", "session finished"])
            self.assertEqual([mark["text"] for mark in of_kind(answer, "warning")], [said])
        # A run that no job flew, or a job whose events are gone, is placed by harness.log.
        self.assertEqual(flight.marks(("pass", 1), jobs_dir=os.path.join(self.root, "no-jobs"))["sources"]["rbench"],
                         by_harness["sources"]["rbench"])
        flight.write("harness.log", "[    1.0] a line\n[    2.0] another line\n")
        self.assertEqual(flight.marks(("pass", 1))["sources"]["rbench"], {
            "known": False,
            "text": "The lines of harness.log cannot be placed in time: none of them has a known moment."})

    def test_no_mark_shows_the_users_folders(self):
        """People share pictures of the page. The line of a runner's start loses its command line; in every other
        line of rbench's own and of the game's log, a folder of the user and the names of the user and of the PC
        are replaced as rbench's exports replace them."""
        flight = self.flight(zones=((1, 60),))
        data = os.path.join(self.root, "data")             # the data folder: its jobs and its hosts lie in it
        jobs, host = os.path.join(data, "jobs"), os.path.join(data, "hosts", "alder-shvi")
        own = "the settings of someone on TEST-PC could not be read: D:\\Games\\alder\\saves\\alder.ini"
        text = self.maker.harness_text(flight.run, flight.passes, flight.windows, (1, 20.0, own))
        self.assertIn("] runner started: process %d, C:\\work\\hosts\\" % self.maker.PROCESS_ID, text)
        # Three lines in the middle of the flight, so that each is inside the capture whatever the rounding.
        text += ("[   30.0] runner started: process 4242, D:\\Games\\alder\\alder.exe run game.exe --execute\n"
                 "[   31.0] run folder %s\n[   32.0] this is the first start of the host %s; a first start is slow\n"
                 % (flight.folder, host))
        flight.write("harness.log", text)
        flight.log(flight.line(flight.at(1, 40.0), "WARN", "could not open D:\\Games\\alder\\data\\world.pak"))
        with mock.patch.dict(os.environ, {"USERNAME": "someone", "COMPUTERNAME": "TEST-PC"}):
            answer = flight.marks(("run",), jobs_dir=jobs)
        self.assertEqual(answer["sources"]["rbench"]["known"], True)
        said = [mark["text"] for mark in answer["marks"] if mark["kind"] in ("note", "warning")]
        for words in ("runner started: process 4242", "run folder <run>",
                      "this is the first start of the host <data>%shosts%salder-shvi; a first start is slow"
                      % (os.sep, os.sep),
                      "WARNING pass 1 zone 1 zone-1: the settings of <user> on <machine> could not be read: "
                      "<path>\\alder.ini",
                      "a warning of the game: alder_gpu::host: could not open <path>\\world.pak"):
            self.assertIn(words, said)
        for mark in answer["marks"]:
            for secret in ("C:\\", "D:\\", "someone", "TEST-PC", self.root, "--execute"):
                self.assertNotIn(secret, mark["text"])
        # A line without a path or a name is shown as it was written.
        self.assertIn("hook ready (shvi)", said)

    def test_a_name_alone_is_replaced_too(self):
        """A line that names the user or the PC and holds no path at all: it takes the same way as a line with one."""
        flight = self.flight(zones=((1, 60),))
        own = "the settings were last saved by Someone on test-pc"
        flight.write("harness.log", self.maker.harness_text(flight.run, flight.passes, flight.windows, (1, 20.0, own)))
        flight.log(flight.line(flight.at(1, 40.0), "WARN", "profile of SOMEONE is in use"))
        for sign in "\\/~":
            self.assertNotIn(sign, own)
        with mock.patch.dict(os.environ, {"USERNAME": "someone", "COMPUTERNAME": "TEST-PC"}):
            answer = flight.marks(("run",))
        said = [mark["text"] for mark in of_kind(answer, "warning")]
        self.assertEqual(said, ["WARNING pass 1 zone 1 zone-1: the settings were last saved by <user> on <machine>",
                                "a warning of the game: alder_gpu::host: profile of <user> is in use"])

    def test_a_job_id_that_is_no_folders_name_reads_no_file(self):
        """The job's id of run.json becomes a folder's name below the jobs folder. An id that is none (it would lead
        out of that folder) is no job: nothing outside is opened, and the run's own log is used."""
        flight = self.flight(zones=((1, 60),))
        data = os.path.join(self.root, "data")
        jobs = os.path.join(data, "jobs")
        outside = os.path.join(self.root, "elsewhere")
        stage = {"type": "stage", "run": flight.run["id"], "utc": flight.utc(flight.at(1, 20.0)),
                 "data": {"text": "WARNING a line of a file outside the jobs folder"}}
        for folder in (os.path.join(jobs, "J20261201T095900Z"), outside):
            os.makedirs(folder)
            write_text(os.path.join(folder, "events.jsonl"), json.dumps(stage) + "\n")
        flight.write("harness.log", self.maker.harness_text(flight.run, flight.passes, flight.windows,
                                                            (1, 20.0, "the runner's window is not in front")))
        opened = []
        real = open

        def counted(path, *args, **more):
            opened.append(os.path.normcase(os.path.abspath(str(path))))
            return real(path, *args, **more)
        for job in (os.path.join("..", "..", "elsewhere"), "..\\..\\elsewhere", "..", "J2026/../../elsewhere",
                    "J20261201T095900Z/..", ["J20261201T095900Z"], 7):
            flight.run["job"] = {"id": job}
            flight.save()
            advmarks.forget()
            with self.subTest(job=job), mock.patch("builtins.open", counted):
                answer = flight.marks(("run",), jobs_dir=jobs)
                self.assertTrue(answer["sources"]["rbench"]["from"].startswith("harness.log, placed by"))
                self.assertEqual([mark["text"] for mark in of_kind(answer, "warning")],
                                 ["WARNING pass 1 zone 1 zone-1: the runner's window is not in front"])
        self.assertEqual([path for path in opened if not path.startswith(os.path.normcase(flight.folder))], [],
                         "no file outside the run folder was opened")
        # The job the run names by a plain id is read.
        flight.run["job"] = {"id": "J20261201T095900Z"}
        flight.save()
        advmarks.forget()
        answer = flight.marks(("run",), jobs_dir=jobs)
        self.assertEqual((answer["sources"]["rbench"]["from"], [mark["text"] for mark in of_kind(answer, "warning")]),
                         ("the job's events", ["WARNING a line of a file outside the jobs folder"]))

    def test_no_usable_clock_says_so(self):
        flight = self.flight()
        flight.log(flight.report(flight.at(1, 5.0), being_made=4), flight.hitch(flight.at(1, 9.0), 80.0))
        flight.write("harness.log", self.maker.harness_text(flight.run, flight.passes, flight.windows,
                                                            (1, 20.0, "the runner's window is not in front")))
        pairs = flight.run["clock_sync"]
        flight.run["clock_sync"] = pairs[:1]
        flight.save()
        one = flight.marks()
        self.assertEqual(one["sources"]["game"]["clock"], "one clock pair and the counter's frequency")
        self.assertEqual([(mark["kind"], mark["at_s"], mark["within_s"], mark["about"]) for mark in
                          of_kind(one, "shaders", "hitch")],
                         [("shaders", 5.0, 0.02, False), ("hitch", 9.0, 0.02, False)])
        del flight.run["clock_sync"]
        flight.save()
        none = flight.marks()
        problem = {"known": False, "text": "The game's log cannot be placed on the flight's clock: run.json has no "
                                           "usable clock_sync pair, so log times cannot be placed on the flight's "
                                           "clock."}
        self.assertEqual((none["sources"]["game"], none["series"]["game"]), (problem, problem))
        self.assertEqual(of_kind(none, "shaders", "hitch"), [])
        # The route's events and harness.log need no clock pair: they are counted in the run's own ticks.
        self.assertEqual(len(of_kind(none, "checkpoint")), 3)
        self.assertEqual([mark["text"] for mark in of_kind(none, "warning")],
                         ["WARNING pass 1 zone 1 zone-1: the runner's window is not in front"])

    def test_screenshots_in_their_pass_and_on_the_measured_pass(self):
        flight = self.flight(zones=((1, 60), (2, 60)), warm=True)
        flight.run["screenshots"] = {"missed": [], "taken": [
            {"file": "z1-25.jpg", "small": "z1-25.small.jpg", "pass": 1, "zone": 1, "name": "zone-1", "at": 25,
             "at_s": 15.0, "hour": 12, "late_ms": 12.0},
            {"file": "z1-75.jpg", "small": "z1-75.small.jpg", "pass": 1, "zone": 1, "name": "zone-1", "at": 75,
             "at_s": 45.0, "hour": 22, "late_ms": 3.0},
            {"file": "z2-25.jpg", "small": "z2-25.small.jpg", "pass": 2, "zone": 2, "name": "zone-2", "at": 25,
             "at_s": 15.0, "hour": 12, "late_ms": 0.0}]}
        flight.save()
        own = of_kind(flight.marks(("pass", 1)), "screenshot")
        self.assertEqual(own, [
            {"kind": "screenshot", "source": "rbench", "at_s": 15.012, "within_s": 0.0, "about": False,
             "text": "a screenshot was taken here", "file": "z1-25.jpg", "pass": 1},
            {"kind": "screenshot", "source": "rbench", "at_s": 45.003, "within_s": 0.0, "about": False,
             "text": "a screenshot was taken here", "file": "z1-75.jpg", "pass": 1}])
        # The measured flight of the same zone (pass 3) passes the same place at the same second, about.
        same_place = of_kind(flight.marks(("pass", 3)), "screenshot")
        self.assertEqual(same_place, [
            {"kind": "screenshot", "source": "rbench", "at_s": 15.0, "within_s": 0.5, "about": True,
             "text": "a screenshot of the warm lap shows this place", "file": "z1-25.jpg", "pass": 3},
            {"kind": "screenshot", "source": "rbench", "at_s": 45.0, "within_s": 0.5, "about": True,
             "text": "a screenshot of the warm lap shows this place", "file": "z1-75.jpg", "pass": 3}])
        self.assertEqual([(mark["file"], mark["pass"]) for mark in of_kind(flight.marks(("pass", 4)), "screenshot")],
                         [("z2-25.jpg", 4)])
        self.assertEqual([(mark["file"], mark["pass"]) for mark in of_kind(flight.marks(("run",)), "screenshot")], [
            ("z1-25.jpg", 1), ("z1-75.jpg", 1), ("z2-25.jpg", 2), ("z1-25.jpg", 3), ("z1-75.jpg", 3), ("z2-25.jpg", 4)])
        # A practice run flies faster: the picture's second of the route comes sooner.
        fast = self.flight(warm=True, run_id="20261201T101000Z-alder-a", speed=4.0)
        fast.run["screenshots"] = {"taken": [flight.run["screenshots"]["taken"][0]]}
        fast.save()
        self.assertEqual([mark["at_s"] for mark in of_kind(fast.marks(("pass", 1)), "screenshot")], [3.762])
        self.assertEqual([mark["at_s"] for mark in of_kind(fast.marks(("pass", 2)), "screenshot")], [3.75])

    def test_the_weather_and_what_the_flight_code_reports(self):
        flight = self.flight()
        for event in flight.events:
            if event["event"] in ("phase", "checkpoint", "finish"):
                event["weather_hash"] = 1475689573 if event["name"] in ("half", "three_quarters") else 2082303573
        flight.events.insert(-1, dict(flight.events[-2], event="wait", name="streaming",
                                      qpc_ticks=flight.at(1, 50.0)))
        flight.events.insert(-1, dict(flight.events[-2], event="error", name="flight_path_lost",
                                      qpc_ticks=flight.at(1, 52.0)))
        flight.write("scenario.jsonl", "".join(json.dumps(event) + "\n" for event in flight.events))
        found = [(mark["kind"], mark["at_s"], mark["text"]) for mark in flight.marks()["marks"]
                 if mark["kind"] != "checkpoint"]
        self.assertEqual(found, [
            # At every mark of the flight at which it was another one; not where it was the first one again.
            ("weather", 30.0, "the weather is not the one the flight began with"),
            ("weather", 45.0, "the weather is not the one the flight began with"),
            ("route_wait", 50.0, "the flight code waits: streaming"),
            ("route_error", 52.0, "the flight code reported an error: flight_path_lost")])

    def test_a_timed_run_says_so(self):
        flight = self.flight()
        peaks = {"working_set_peak_mb": 9420.0, "private_peak_mb": 12310.0, "vram_peak_mb": 7350.0,
                 "card_mb": 12288.0, "card_used_peak_mb": 8420.0, "samples": 60}
        flight.run.update(mode="timed", timed={"memory": peaks})
        flight.save()
        self.assertEqual(flight.marks(("run",))["series"]["memory"], {
            "known": False, "text": "A timed run keeps only the highest values of its memory.",
            "peaks": {"vram_mb": 7350.0, "ram_mb": 9420.0, "card_mb": 12288.0, "card_used_mb": 8420.0}})
        # A flown run of an older rbench says what newer runs keep; a run without any figure says that.
        del flight.run["mode"], flight.run["timed"]
        flight.run["memory"] = peaks
        flight.save()
        self.assertEqual(flight.marks()["series"]["memory"]["text"], PEAKS_ONLY)
        flight.run["memory"] = None
        flight.save()
        self.assertEqual(flight.marks()["series"]["memory"],
                         {"known": False, "peaks": None, "text": "This run has no memory figures."})
        flight.run.update(mode="timed", timed={"memory": None})
        flight.save()
        self.assertEqual(flight.marks()["series"]["memory"],
                         {"known": False, "peaks": None, "text": "This run has no memory figures."})

    def test_a_timed_run_is_told_as_a_recording(self):
        """A timed run records a game somebody started and played. rbench started no game, put no camera anywhere
        and flew nothing: its marks are those of a recording, and what it has no marks of is said in its own words."""
        flight = self.flight()
        flight.run.update(mode="timed", timed={"scene": "Beach"})
        stamps = flight.run["timeline_qpc"]
        stamps["runner_started"] = stamps["capture_started"]        # as a timed run writes it
        flight.save()
        flight.write("harness.log", "[    0.0] countdown: 5 s to go back to the game; a tone marks the start\n"
                                    "[    5.0] recording: play 'Beach' for 60 s; a second tone marks the end\n")
        whole = flight.marks(("run",))
        self.assertEqual([(mark["kind"], mark["source"], mark["text"]) for mark in whole["marks"]], [
            ("start_step", "rbench", "the frame capture started"), ("start_step", "route", "the countdown began"),
            ("checkpoint", "route", "a quarter of the recording"), ("checkpoint", "route", "half of the recording"),
            ("checkpoint", "route", "three quarters of the recording"), ("end_step", "route", "the recording ended")])
        self.assertEqual([mark["text"] for mark in flight.marks(("pass", 1))["marks"]],
                         ["a quarter of the recording", "half of the recording", "three quarters of the recording"])
        for answer in (whole, flight.marks(("pass", 1))):
            said = " ".join(mark["text"] for mark in answer["marks"])
            for word in ("flight", "game was started", "world", "camera", "zone"):
                self.assertNotIn(word, said)
            no_log = {"known": False, "text": "A timed run keeps no log of the game: the game's own reports and "
                                              "hitches are not marked."}
            self.assertEqual((answer["sources"]["game"], answer["series"]["game"]), (no_log, no_log))
            self.assertEqual(answer["sources"]["rbench"], {
                "known": False, "text": "rbench's own notes of a timed run cannot be placed in time: they are not "
                                        "marked."})
        # The same files as a flight of the route are told as before, word for word.
        del flight.run["mode"], flight.run["timed"]
        flight.save()
        route = flight.marks(("run",))
        self.assertEqual([mark["text"] for mark in route["marks"]][:5], [
            "the frame capture started", "the game was started", "the flight code was ready",
            "the game is in the world", "pass 1: the camera is put at the zone's start"])
        self.assertEqual(route["sources"]["game"]["text"], "This run has no log of the game that could be placed in "
                                                           "time.")
        self.assertEqual(route["sources"]["rbench"]["text"], "The lines of harness.log cannot be placed in time: none "
                                                             "of them has a known moment.")

    def test_at_most_four_hundred_marks(self):
        flight = self.flight()
        flight.log(*[flight.line(flight.at(1, 1.0 + 0.125 * number), "WARN", "warning %d" % number)
                     for number in range(450)])
        answer = flight.marks()
        self.assertEqual((len(answer["marks"]), answer["left_out"]), (400, 53))     # 450 and the three checkpoints
        seconds = [mark["at_s"] for mark in answer["marks"]]
        self.assertEqual(seconds, sorted(seconds), "the earliest, in time order")
        self.assertEqual(answer["marks"][0]["text"], "a warning of the game: alder_gpu::host: warning 0")
        self.assertEqual(seconds[-1], 50.5)
        # The page asks for the window it shows when marks were left out.
        rest = flight.marks(("pass", 1), 50.45, 60.0)
        self.assertEqual((len(rest["marks"]), rest["left_out"], rest["marks"][0]["at_s"]), (54, 0, 50.5))
        self.assertEqual(rest["marks"][-1]["text"], "a warning of the game: alder_gpu::host: warning 449")

    def test_the_four_runs_used_last_are_kept(self):
        flights = []
        for number in range(5):
            flight = self.flight(run_id="2026120%dT100000Z-alder-a" % (number + 1))
            flight.log(flight.report(flight.at(1, 5.0)))
            flights.append(flight)
        with mock.patch.object(logcheck, "read_log", wraps=logcheck.read_log) as read_log:
            for flight in flights[:4]:
                flight.marks()
            flights[0].marks(("run",))          # used again: the second one is now the one used longest ago
            self.assertEqual(read_log.call_count, 4)
            flights[4].marks()
            self.assertEqual(read_log.call_count, 5)
            for flight in (flights[0], flights[2], flights[3], flights[4]):
                flight.marks()
            self.assertEqual(read_log.call_count, 5)
            flights[1].marks()
            self.assertEqual(read_log.call_count, 6, "the fifth run took the place of the one used longest ago")
            advmarks.forget()
            flights[1].marks()
            self.assertEqual(read_log.call_count, 7)
            # A record that says another clock for the same files is not answered from what was kept.
            flights[1].run["clock_sync"] = flights[1].run["clock_sync"][:1]
            self.assertEqual(flights[1].marks()["sources"]["game"]["clock"],
                             "one clock pair and the counter's frequency")
            self.assertEqual(read_log.call_count, 8)


if __name__ == "__main__":
    unittest.main()
