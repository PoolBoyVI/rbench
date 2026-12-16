# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import json
import shutil
import tempfile
import unittest

from rbench import scenario

HZ = 10_000_000
REAL_DATA = "RBENCH_REAL_DATA"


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


def finished_event_file(path):
    """A scenario.jsonl of a flight that ended in order: a finish/session event and no error event."""
    if os.path.basename(path) != "scenario.jsonl":
        return False
    events, _problems = scenario.read_events_ex(path)
    marks = scenario.session_marks(events)
    return bool(events) and marks["finished_qpc"] is not None and marks["error"] is None


def event(kind, name, ticks, hz=HZ):
    return {"event": kind, "name": name, "qpc_ticks": ticks, "qpc_hz": hz, "position": [0.0, 0.0, 0.0],
            "yaw_deg": 0.0, "hour": -1}


def pass_events(number, start, seconds=3.0, finished=True, flight=True):
    """The plugin's eight events of one pass; the flight starts at `start` ticks."""
    length = int(seconds * HZ)
    out = [event("pass", str(number), start - 151_000_000), event("setup", "teleport", start - 150_999_000),
           event("phase", "warmup", start - 140_000_000)]
    if flight:
        out.append(event("phase", "flight", start))
        out.append(event("checkpoint", "quarter", start + length // 4))
        out.append(event("checkpoint", "half", start + length // 2))
        out.append(event("checkpoint", "three_quarters", start + 3 * length // 4))
        if finished:
            out.append(event("finish", "flyover", start + length + 400_000))
    return out


def plan(*zones, warm=False):
    """run.json's pass list for the given (zone, name, seconds) tuples."""
    passes = []
    laps = [False, True] if warm else [True]
    for measured in laps:
        for zone, name, seconds in zones:
            passes.append({"pass": len(passes) + 1, "zone": zone, "name": name, "seconds": seconds, "measured": measured})
    return passes


class ReadEvents(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rbench-scenario-")
        self.path = os.path.join(self.dir, "scenario.jsonl")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, data):
        with open(self.path, "wb") as handle:
            handle.write(data)

    def test_complete_lines(self):
        lines = [json.dumps(item) for item in [event("anchor", "player", 1)] + pass_events(1, 200_000_000)]
        self.write(("\n".join(lines) + "\n").encode("utf-8"))
        events, problems = scenario.read_events_ex(self.path)
        self.assertEqual(len(events), 9)
        self.assertEqual(problems, [])
        self.assertEqual(scenario.read_events(self.path), events)
        self.assertEqual(events[0]["event"], "anchor")
        self.assertEqual(events[-1]["name"], "flyover")

    def test_torn_last_line_is_left_out(self):
        good = json.dumps(event("anchor", "player", 1))
        self.write((good + "\n" + '{"event":"pass","name":"1","qpc_ti').encode("utf-8"))
        events, problems = scenario.read_events_ex(self.path)
        self.assertEqual(len(events), 1)
        self.assertEqual(len(problems), 1)
        self.assertIn("cut off", problems[0])

    def test_last_line_without_line_end_but_complete_is_kept(self):
        self.write((json.dumps(event("anchor", "player", 1)) + "\n" + json.dumps(event("pass", "1", 2))).encode("utf-8"))
        self.assertEqual(len(scenario.read_events(self.path)), 2)

    def test_damaged_line_in_the_middle_is_reported(self):
        lines = [json.dumps(event("anchor", "player", 1)), "garbage {", "[1, 2]", json.dumps(event("pass", "1", 2))]
        self.write(("\n".join(lines) + "\n").encode("utf-8"))
        events, problems = scenario.read_events_ex(self.path)
        self.assertEqual([item["event"] for item in events], ["anchor", "pass"])
        self.assertEqual(len(problems), 2)
        self.assertIn("line 2", problems[0])
        self.assertIn("line 3", problems[1])

    def test_crlf_byte_order_mark_and_blank_lines(self):
        text = "\ufeff" + json.dumps(event("anchor", "player", 1)) + "\r\n\r\n" + json.dumps(event("pass", "1", 2)) + "\r\n"
        self.write(text.encode("utf-8"))
        events, problems = scenario.read_events_ex(self.path)
        self.assertEqual(len(events), 2)
        self.assertEqual(problems, [])

    def test_missing_and_empty_file(self):
        self.assertEqual(scenario.read_events(self.path), [])
        self.assertIn("does not exist", scenario.read_events_ex(self.path)[1][0])
        self.write(b"")
        self.assertEqual(scenario.read_events_ex(self.path), ([], []))


class Windows(unittest.TestCase):
    def test_two_complete_passes(self):
        events = [event("anchor", "player", 1_000)]
        events += pass_events(1, 200_000_000) + pass_events(2, 500_000_000)
        events.append(event("finish", "session", 530_500_000))
        windows = scenario.windows(events, plan((1, "island-road", 60), (2, "downtown", 60)))
        self.assertEqual(len(windows), 2)
        self.assertEqual(windows[0], {
            "pass": 1, "zone": 1, "name": "island-road", "measured": True,
            "start_qpc": 200_000_000, "end_qpc": 230_400_000, "qpc_hz": HZ,
            "checkpoints_qpc": [207_500_000, 215_000_000, 222_500_000]})
        self.assertEqual((windows[1]["pass"], windows[1]["zone"], windows[1]["name"]), (2, 2, "downtown"))
        marks = scenario.session_marks(events)
        self.assertEqual((marks["anchor_qpc"], marks["finished_qpc"], marks["error"], marks["qpc_hz"]),
                         (1_000, 530_500_000, None, HZ))

    def test_zone_subset_and_warm_lap_map_pass_to_zone(self):
        # --zones 2,5 --warm: passes 1 and 2 are the warm lap, 3 and 4 are measured.
        passes = plan((2, "downtown", 60), (5, "house", 46), warm=True)
        events = []
        for number in range(1, 5):
            events += pass_events(number, number * 300_000_000)
        windows = scenario.windows(events, passes)
        self.assertEqual([(w["pass"], w["zone"], w["measured"]) for w in windows],
                         [(1, 2, False), (2, 5, False), (3, 2, True), (4, 5, True)])

    def test_pass_that_did_not_finish_has_no_window_and_a_reason(self):
        events = pass_events(1, 200_000_000) + pass_events(2, 500_000_000, finished=False)
        passes = plan((1, "island-road", 60), (2, "downtown", 60), (3, "coast", 60))
        self.assertEqual([w["pass"] for w in scenario.windows(events, passes)], [1])
        status = scenario.pass_status(events, passes)
        self.assertEqual([row["complete"] for row in status], [True, False, False])
        self.assertIsNone(status[0]["reason"])
        self.assertIn("did not finish", status[1]["reason"])
        self.assertEqual(status[1]["start_qpc"], 500_000_000)
        self.assertEqual(status[1]["checkpoints_qpc"][0], 507_500_000)
        self.assertIn("never started", status[2]["reason"])

    def test_error_event_ends_the_flight(self):
        events = pass_events(1, 200_000_000) + pass_events(2, 500_000_000, flight=False)
        events.append(event("error", "camera_not_on_route", 501_000_000))
        passes = plan((1, "island-road", 60), (2, "downtown", 60), (3, "coast", 60))
        status = scenario.pass_status(events, passes)
        self.assertTrue(status[0]["complete"])
        self.assertIn("no phase/flight", status[1]["reason"])
        self.assertIn("camera_not_on_route", status[1]["reason"])
        self.assertIn("camera_not_on_route", status[2]["reason"])
        self.assertEqual(scenario.session_marks(events)["error"], "camera_not_on_route")

    def test_pass_outside_the_plan_is_kept_and_noted(self):
        events = pass_events(1, 200_000_000) + pass_events(2, 500_000_000)
        windows = scenario.windows(events, plan((1, "island-road", 60)))
        self.assertEqual([(w["pass"], w["zone"], w["measured"]) for w in windows], [(1, 1, True), (2, None, True)])
        status = scenario.pass_status(events, plan((1, "island-road", 60)))
        self.assertFalse(status[1]["planned"])
        self.assertTrue(status[1]["notes"])

    def test_no_plan_at_all(self):
        events = pass_events(1, 200_000_000)
        for passes in (None, [], ["nonsense"], [{"zone": 1}]):
            windows = scenario.windows(events, passes)
            self.assertEqual([(w["pass"], w["zone"]) for w in windows], [(1, None)])

    def test_marks_in_the_wrong_order_or_without_frequency(self):
        events = [event("pass", "1", 10), event("phase", "flight", 300), event("finish", "flyover", 200)]
        self.assertEqual(scenario.windows(events, plan((1, "a", 1))), [])
        self.assertIn("not later", scenario.pass_status(events, plan((1, "a", 1)))[0]["reason"])
        events = [{"event": "pass", "name": "1", "qpc_ticks": 10}, {"event": "phase", "name": "flight", "qpc_ticks": 20},
                  {"event": "finish", "name": "flyover", "qpc_ticks": 30}]
        self.assertEqual(scenario.windows(events, plan((1, "a", 1))), [])
        self.assertIn("frequency", scenario.pass_status(events, plan((1, "a", 1)))[0]["reason"])

    def test_a_pass_with_a_missing_or_misplaced_event_has_no_window(self):
        # Review finding F7: the supervisor ends such a run (scenario_mismatch), so its figures must not
        # count either. A pass without its half mark used to get figures and be ranked.
        good = pass_events(2, 600_000_000)
        no_half = [item for item in pass_events(1, 200_000_000) if item["name"] != "half"]
        rows = scenario.pass_status(no_half + good, plan((1, "a", 3), (2, "b", 3)))
        self.assertFalse(rows[0]["complete"])
        self.assertIn("checkpoint/half is missing", rows[0]["reason"])
        self.assertTrue(rows[1]["complete"])
        self.assertEqual([w["pass"] for w in scenario.windows(no_half + good, plan((1, "a", 3), (2, "b", 3)))], [2])
        swapped = pass_events(1, 200_000_000)
        swapped[4], swapped[5] = swapped[5], swapped[4]
        self.assertIn("came where", scenario.pass_status(swapped, plan((1, "a", 3)))[0]["reason"])
        no_setup = [item for item in pass_events(1, 200_000_000) if item["event"] != "setup"]
        self.assertEqual(scenario.windows(no_setup, plan((1, "a", 3))), [])
        backwards = pass_events(1, 200_000_000)
        backwards[5] = dict(backwards[5], qpc_ticks=backwards[3]["qpc_ticks"] - 1)
        self.assertIn("backwards", scenario.pass_status(backwards, plan((1, "a", 3)))[0]["reason"])
        spawn = pass_events(1, 200_000_000)
        spawn[1] = event("setup", "spawn", spawn[1]["qpc_ticks"])
        self.assertEqual(len(scenario.windows(spawn, plan((1, "a", 3)))), 1)

    def test_events_before_the_first_pass_and_odd_values_do_no_harm(self):
        events = [event("phase", "flight", 5), event("finish", "flyover", 6), {"event": "pass", "name": "x"},
                  {"no": "event"}, event("wait", "first_screens", 7)]
        events += pass_events(1, 200_000_000)
        self.assertEqual(len(scenario.windows(events, plan((1, "a", 3)))), 1)

    def test_real_event_files(self):
        """Opt-in: every finished event file under RBENCH_REAL_DATA cuts into complete, ordered windows."""
        if not os.environ.get(REAL_DATA):
            self.skipTest("set %s=<folder> to check the event files of real runs" % REAL_DATA)
        paths = real_data_files(finished_event_file)
        if not paths:
            self.skipTest("no finished scenario.jsonl under %s" % REAL_DATA)
        for index, path in enumerate(paths, 1):
            with self.subTest(file=index):
                events, problems = scenario.read_events_ex(path)
                self.assertEqual(problems, [])
                numbers = sorted({int(item["name"]) for item in events
                                  if item.get("event") == "pass" and str(item.get("name", "")).isdigit()})
                self.assertTrue(numbers, "a finished flight has passes")
                passes = [{"pass": n, "zone": n, "name": "", "seconds": 0, "measured": True} for n in numbers]
                status = scenario.pass_status(events, passes)
                self.assertEqual([row["reason"] for row in status], [None] * len(numbers))
                windows = scenario.windows(events, passes)
                self.assertEqual([w["pass"] for w in windows], numbers)
                hz = scenario.session_marks(events)["qpc_hz"]
                self.assertTrue(hz and hz > 0)
                previous_end = None
                for window in windows:
                    marks = [window["start_qpc"]] + window["checkpoints_qpc"] + [window["end_qpc"]]
                    self.assertNotIn(None, marks)
                    self.assertEqual(marks, sorted(marks))
                    self.assertLess(window["start_qpc"], window["end_qpc"])
                    self.assertEqual(window["qpc_hz"], hz)
                    if previous_end is not None:
                        self.assertGreater(window["start_qpc"], previous_end, "the passes follow each other")
                    previous_end = window["end_qpc"]


if __name__ == "__main__":
    unittest.main()
