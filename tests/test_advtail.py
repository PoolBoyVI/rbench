# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""advtail.py: the live view's look at a frame file that is still being written, its rules and its cost.

GrowingFile: a constructed flight written as its seconds pass; the reader's clock is the test's own, so no result
depends on how fast this PC is. Sharing: what Windows does with a file two programs have open (Windows). Cost: the
looks of a flight against the limit, on the real clock. RealRun: the frame file of a real run is never opened
while it is recorded. Flown: a practice flight whose frame file grows, beside a stand-in for the page (Windows).
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True

import ctypes
import json
import random
import subprocess
import time
import unittest
from unittest import mock

import core_support
from rbench import advcache, advchart, advlive, advtail, frames, paths

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HZ = 10000000
T0 = 70000000000                    # the counter at the flight's start
PID = 4242
CHAIN = "0x0000000123456780"
HEAD = b"\xef\xbb\xbf" + ",".join(frames.V1_HEADER).encode("ascii") + b"\r\n"
# The cost test's limit: the time of the looks for each second of flight, at 144 frames a second.
LIMIT_MS_PER_FLIGHT_S = 5.0


def row(stamp, before, pid=PID, chain=CHAIN, dropped=0):
    between = (stamp - before) * 1000.0 / HZ
    return ("alder.exe,%d,%s,DXGI,0,512,%d,%.14f,%.14f,%.14f,1,Hardware: Independent Flip,%.14f,%.14f,%.14f,%.14f,"
            "%.14f,%.14f,%.14f,%d\r\n" % (pid, chain, dropped, (stamp - T0) / HZ, 0.3, between, 2.0, 3.0, between, 0.0,
                                         -between * 0.9, between * 0.95, 0.0, stamp)).encode("ascii")


def stamps_of(rate, seconds, seed=20261224, lead_s=2.0):
    """The stamps of a constructed flight: `lead_s` seconds before its start mark, then `seconds` of flight, with a
    little jitter and a long frame now and then."""
    generator = random.Random(seed)
    stamp, found = T0 - int(lead_s * HZ), []
    while stamp < T0 + int(seconds * HZ):
        found.append(stamp)
        factor = 1.0 + 0.08 * (2.0 * generator.random() - 1.0)
        if len(found) % 97 == 0:
            factor *= 2.5
        stamp += max(1, int(HZ / rate * factor))
    return found


def truth(stamps, seconds, dropped=(), known=None):
    """The candles of whole seconds worked out from all the stamps in one go. known: the seconds the reader read
    whole (it judges a stutter by the middle of their medians so far); None: every second."""
    by_second, never = {}, {}
    for before, stamp in zip(stamps, stamps[1:]):
        if T0 < stamp < T0 + int(seconds * HZ):
            second = (stamp - T0) // HZ
            by_second.setdefault(second, []).append((stamp - before) * 1000.0 / HZ)
            never[second] = never.get(second, 0) + (1 if stamp in dropped else 0)
    found, medians = [], []
    for second, times in sorted(by_second.items()):
        if known is not None and second not in known:
            continue
        medians.append(sorted(times)[(len(times) + 1) // 2 - 1])        # the second's own median, by nearest rank
        middle = sorted(medians)[(len(medians) - 1) // 2]               # the middle value so far
        found.append(dict(advchart.candle_of(times, never[second], middle), s=float(second), len_s=1.0))
    return found


class Clock:
    """The reader's clock in the test's hands: every look at it is a millionth of a second later, and a test can
    let more time pass. No budget is met and no look is slow unless the test says so."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        self.now += 0.000001
        return self.now


class Temp(unittest.TestCase):
    def setUp(self):
        self.dir = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.dir)
        self.path = os.path.join(self.dir, "presentmon-frames.csv")

    def write(self, data, mode="wb"):
        with open(self.path, mode) as handle:
            handle.write(data)

    def fly(self, rate, seconds, block=4096, dropped=()):
        """Write a flight's rows as its seconds pass, in whole blocks as a C stream hands them over, with one look
        after each second. Returns (reader, candles, stamps, bytes the file grew by in the flight)."""
        stamps = stamps_of(rate, seconds)
        tail = advtail.FrameTail(self.path, PID, HZ)
        pending, candles, written, at_start = bytearray(), [], 0, None
        with open(self.path, "wb", buffering=0) as handle:
            handle.write(HEAD)
            index, second = 1, -1
            while index < len(stamps):
                while index < len(stamps) and stamps[index] <= T0 + second * HZ:
                    pending += row(stamps[index], stamps[index - 1], dropped=1 if stamps[index] in dropped else 0)
                    index += 1
                out = len(pending) - (len(pending) % block if block else 0)
                handle.write(bytes(pending[:out]))
                del pending[:out]
                written += out
                if second >= 0:
                    if at_start is None:
                        at_start = written - out
                        tail.begin(T0)
                    candles += tail.look()
                second += 1
            end = T0 + int(seconds * HZ)
            candles += tail.finish(end)                 # at the end mark the last block is still on its way
            self.assertTrue(tail.flying or tail.final, "no row from after the flight yet")
            handle.write(bytes(pending) + row(stamps[-1] + HZ // 10, stamps[-1]))   # ... and a frame after the flight
            written += len(pending)
        for _ in range(100):                # one look, unless this PC stopped for longer than a look may take
            candles += tail.finish(end)
            if not tail.flying or tail.final:
                break
        return tail, candles, stamps, written - at_start


class OwnClock(Temp):
    """The reader's clock is the test's: how fast this PC is decides nothing."""

    def setUp(self):
        super().setUp()
        self.clock = Clock()
        patch = mock.patch.object(advtail, "_clock", self.clock)
        patch.start()
        self.addCleanup(patch.stop)


class GrowingFile(OwnClock):
    def test_the_candles_equal_the_finished_file(self):
        for rate, block in ((57, 0), (57, 4096), (144, 4096), (300, 4096), (300, 65536)):
            with self.subTest(rate=rate, block=block):
                if os.path.exists(self.path):
                    os.remove(self.path)
                tail, candles, stamps, grew = self.fly(rate, 60.0, block)
                self.assertEqual(candles, truth(stamps, 60.0))
                self.assertEqual((len(candles), tail.state, tail.flying), (60, "on", False))
                self.assertEqual(sorted(candles[0]), sorted(
                    ["s", "len_s", "n", "min_ms", "p25_ms", "p50_ms", "p75_ms", "max_ms", "mean_ms", "never_shown",
                     "stutters", "stutter_lost_ms"]), "advchart.candle_of's ten figures, with s and len_s")
                looks = tail.stats["looks"]
                # Each byte once: the header once, the step back at the start, and no row twice.
                self.assertLessEqual(tail.stats["opens"], looks + 1)
                self.assertLessEqual(tail.stats["bytes"], grew + advtail.BACK_BYTES + len(HEAD) + 400)
                self.assertEqual((tail.stats["cut_short"], tail.stats["jumps"], tail.stats["failed_opens"]), (0, 0, 0))
                self.assertEqual(tail.stats["candles"], 60)

    def test_a_frame_that_never_reached_the_screen_is_counted(self):
        stamps = stamps_of(60, 5.0)
        dropped = {stamp for stamp in stamps if T0 + 2 * HZ < stamp <= T0 + 3 * HZ}
        _tail, candles, stamps, _grew = self.fly(60, 5.0, dropped=dropped)
        self.assertEqual([candle["never_shown"] for candle in candles], [0, 0, len(dropped), 0, 0])
        self.assertEqual(candles, truth(stamps, 5.0, dropped))

    def test_a_long_frame_is_a_stutter_by_the_middle_so_far(self):
        stamps = [T0 - HZ + index * HZ // 100 for index in range(100)]              # 10 ms a frame before the flight
        stamps += [T0 + index * HZ // 100 for index in range(150)]                  # ... and for a second and a half
        stamps += [stamps[-1] + HZ // 20 + index * HZ // 100 for index in range(200)]   # one frame of 50 ms, then on
        self.write(HEAD + b"".join(row(stamp, before) for before, stamp in zip(stamps, stamps[1:])))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        found = tail.finish(T0 + 3 * HZ)
        self.assertEqual([(candle["s"], candle["stutters"], candle["stutter_lost_ms"], candle["max_ms"])
                          for candle in found], [(0.0, 0, 0.0, 10.0), (1.0, 1, 40.0, 50.0), (2.0, 0, 0.0, 10.0)])
        self.assertEqual(found, truth(stamps, 3.0))

    def test_nothing_is_opened_without_need(self):
        opened = []

        def read(path, offset, count):
            opened.append((offset, count))
            return advtail.read_shared(path, offset, count)
        tail = advtail.FrameTail(self.path, PID, HZ, read=read)
        self.assertEqual((tail.look(), opened), ([], []), "no flight began")
        tail.begin(T0)
        self.assertEqual((tail.look(), opened, tail.state), ([], [], "waiting"), "the file is not there")
        self.write(b"")
        self.assertEqual((tail.look(), opened), ([], []), "the file is empty")
        self.write(HEAD)
        self.assertEqual((tail.look(), opened, tail.state), ([], [], "waiting"), "the file holds only its header")
        self.write(HEAD + row(T0 - HZ, T0 - 2 * HZ) + row(T0 + 1000, T0 - HZ))
        tail.look()
        self.assertEqual(len(opened), 2, "the header once, then the rows")
        tail.look()
        tail.look()
        self.assertEqual((len(opened), tail.stats["looks"], tail.state), (2, 7, "on"), "the file did not grow")
        with open(self.path, "rb") as handle:
            self.assertEqual(handle.read(), HEAD + row(T0 - HZ, T0 - 2 * HZ) + row(T0 + 1000, T0 - HZ),
                             "the reader only reads")

    def test_a_file_its_writer_keeps_or_that_is_not_a_frame_file(self):
        self.write(HEAD + row(T0 + 1000, T0 - HZ) * 3)
        for kind, state, tries in (("locked", "locked", 3), ("other", "unreadable", 3), ("gone", "waiting", 5)):
            calls = []

            def read(path, offset, count, kind=kind):
                calls.append(offset)
                raise advtail.Unreadable(kind)
            tail = advtail.FrameTail(self.path, PID, HZ, read=read)
            tail.begin(T0)
            for _ in range(5):
                self.assertEqual(tail.look(), [])
            self.assertEqual((tail.state, len(calls), tail.final), (state, tries, state != "waiting"), kind)
            self.assertEqual((tail.stats["failed_opens"], tail.stats["opens"]), (tries, 0))
        self.write(b"Application,ProcessID,another,format\r\n" + b"x" * 400)
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        self.assertEqual((tail.look(), tail.state, tail.stats["opens"]), ([], "unreadable", 1))
        self.assertEqual((tail.look(), tail.stats["opens"]), ([], 1), "it is left alone for the rest of the run")

    def test_refused_opens_end_it_only_three_in_a_row(self):
        stamps = stamps_of(60, 4.0)
        rows = [row(stamp, before) for before, stamp in zip(stamps, stamps[1:])]
        refuse = []

        def read(path, offset, count):
            if refuse:
                raise advtail.Unreadable(refuse.pop())
            return advtail.read_shared(path, offset, count)
        self.write(HEAD + b"".join(rows[:150]))
        tail = advtail.FrameTail(self.path, PID, HZ, read=read)
        tail.begin(T0)
        found = tail.look()
        for part in (rows[150:200], rows[200:250]):
            self.write(b"".join(part), "ab")            # the file grew: the next look opens it
            refuse[:] = ["locked", "other"]
            self.assertEqual((tail.look(), tail.look()), ([], []), "two opens refused")
            found += tail.look()
        self.assertEqual((tail.state, tail.stats["failed_opens"]), ("on", 4), "three in a row end it, not four in all")
        self.write(b"".join(rows[250:]) + row(stamps[-1] + HZ // 10, stamps[-1]), "ab")
        found += tail.finish(T0 + 4 * HZ)
        self.assertEqual(found, truth(stamps, 4.0))

    def test_a_look_that_takes_too_long(self):
        self.write(HEAD + row(T0 + 1000, T0 - HZ) * 3)
        took = [0.02]

        def read(path, offset, count):
            self.clock.now += took[0]               # a scanner reads along
            return advtail.read_shared(path, offset, count)
        tail = advtail.FrameTail(self.path, PID, HZ, read=read)
        tail.begin(T0)
        tail.look()
        self.assertEqual((tail.state, tail.stats["opens"]), ("on", 2), "two opens of 20 ms: under the limit")
        took[0] = 0.08
        self.write(row(T0 + 2000, T0 + 1000), "ab")
        tail.look()
        opens = tail.stats["opens"]
        self.write(row(T0 + 3000, T0 + 2000), "ab")
        tail.look()
        self.assertEqual((tail.state, tail.final, tail.stats["opens"], opens), ("slow", True, 3, 3))
        self.assertGreaterEqual(tail.stats["longest_look_ms"], advtail.SLOW_LOOK_MS)

    def test_the_budget_of_a_look(self):
        stamps = stamps_of(300, 20.0)
        rows = [row(stamp, before) for before, stamp in zip(stamps, stamps[1:])]
        self.write(HEAD + b"".join(rows[:600]))
        tail = advtail.FrameTail(self.path, PID, HZ, max_bytes=20000)
        tail.begin(T0)
        tail.look()
        self.assertEqual((tail.stats["jumps"], tail.stats["bytes"] <= 20000 + len(HEAD)), (0, True))
        self.write(b"".join(rows[600:]), "ab")              # nobody asked for a while: more than 1 MiB came
        self.assertGreater(os.path.getsize(self.path) - tail.offset, advtail.MAX_BEHIND_BYTES)
        before = tail.stats["bytes"]
        tail.look()
        self.assertEqual((tail.stats["jumps"], tail.stats["bytes"] - before <= 20000), (1, True),
                         "too far behind: to the end again, and never more than the budget in one look")
        slow = advtail.FrameTail(self.path, PID, HZ, max_ms=0.0)
        slow.begin(T0)
        slow.look()
        self.assertEqual((slow.stats["cut_short"], slow.stats["rows"], slow.state),
                         (1, advtail.ROWS_PER_CHECK, "on"), "no time left: one batch of rows, the rest waits")
        rows_before = slow.stats["rows"]
        slow.look()
        self.assertEqual(slow.stats["rows"], rows_before + advtail.ROWS_PER_CHECK, "the next look goes on from there")

    def test_the_seconds_after_a_jump_are_whole_or_left_out(self):
        stamps = stamps_of(300, 20.0)
        rows = [(stamp, row(stamp, before)) for before, stamp in zip(stamps, stamps[1:])]
        self.write(HEAD + b"".join(text for stamp, text in rows if stamp <= T0 + 15 * HZ // 10))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        found = tail.look()
        # The page was hidden: 16 s of rows come before the next look, far more than a look goes back for.
        self.write(b"".join(text for stamp, text in rows if T0 + 15 * HZ // 10 < stamp <= T0 + 175 * HZ // 10), "ab")
        self.assertGreater(os.path.getsize(self.path) - tail.offset, advtail.MAX_BEHIND_BYTES)
        found += tail.look()
        self.assertEqual((tail.stats["jumps"], tail.stats["bytes"] < 3 * advtail.BACK_BYTES), (1, True),
                         "the rows between were not read")
        self.write(b"".join(text for stamp, text in rows if stamp > T0 + 175 * HZ // 10)
                   + row(stamps[-1] + HZ // 10, stamps[-1]), "ab")
        found += tail.finish(T0 + 20 * HZ)
        # Second 15 was read from its middle on and is left out, as the seconds between are.
        self.assertEqual([candle["s"] for candle in found], [0.0, 16.0, 17.0, 18.0, 19.0])
        self.assertEqual(found, truth(stamps, 20.0, known=(0, 16, 17, 18, 19)))
        self.assertFalse(tail.flying)

    def test_a_reading_that_begins_inside_the_flight(self):
        stamps = stamps_of(300, 6.0)
        rows = [(stamp, row(stamp, before)) for before, stamp in zip(stamps, stamps[1:])]
        self.write(HEAD + b"".join(text for stamp, text in rows if stamp <= T0 + 45 * HZ // 10))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)                                  # the page came 4.5 s into the flight
        wanted = truth(stamps, 6.0, known=(3, 4, 5))
        self.assertEqual(tail.look(), wanted[:1], "second 2 was not read whole and is left out, as 0 and 1 are")
        self.write(b"".join(text for stamp, text in rows if stamp > T0 + 45 * HZ // 10), "ab")
        found = tail.look() + tail.finish(T0 + 6 * HZ)
        self.assertEqual(found, wanted[1:2])
        self.assertTrue(tail.flying, "no row from after the flight yet: its last second may still be on its way")
        self.write(row(stamps[-1] + HZ // 60, stamps[-1]), "ab")
        self.assertEqual((tail.finish(T0 + 6 * HZ), tail.flying), (wanted[2:], False))
        self.assertEqual((tail.finish(T0 + 6 * HZ), tail.look()), ([], []), "the flight is closed")

    def test_two_swap_chains_another_process_and_the_flights_end(self):
        stamps = stamps_of(60, 3.5)
        text = bytearray(HEAD)
        for index, (before, stamp) in enumerate(zip(stamps, stamps[1:])):
            text += row(stamp, before)
            if index % 10 == 0:
                text += row(stamp + 5, before + 5, chain="0x0000000000000999")       # a helper window's swap chain
            if index % 7 == 0:
                text += row(stamp + 9, before + 9, pid=PID + 1)                      # another program of that name
            if index % 13 == 0:
                text += row(stamp + 3, before + 3, chain="0x0000000000000000")       # a row without a swap chain
        after = stamps[-1]
        for index in range(1, 40):                                                   # the wait after the flight
            text += row(after + index * HZ // 60, after + (index - 1) * HZ // 60)
        self.write(bytes(text))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        found = tail.finish(T0 + int(3.5 * HZ))
        wanted = truth(stamps, 3.5)
        self.assertEqual(found[:3], wanted[:3])
        self.assertEqual((found[3]["s"], found[3]["len_s"], found[3]["n"]), (3.0, 0.5, wanted[3]["n"]))
        self.assertEqual((len(found), tail.flying), (4, False))
        short = advtail.FrameTail(self.path, PID, HZ)
        short.begin(T0)
        self.assertEqual(len(short.finish(T0 + int(3.04 * HZ))), 3, "a last stretch of 0.04 s is left out")

    def test_rows_of_two_swap_chains_that_cross_at_a_seconds_edge(self):
        """A second chain's rows can stand a little late in the file. No second is given twice or cut short."""
        stamps = stamps_of(60, 4.0)
        helper = [stamp + 7 for stamp in stamps[::6]]
        rows = sorted([(stamp, row(stamp, before)) for before, stamp in zip(stamps, stamps[1:])]
                      # ... each of the helper's rows 30 ms late in the file: after the main chain's next rows
                      + [(stamp + 3 * HZ // 100, row(stamp, before, chain="0x0000000000000999"))
                         for before, stamp in zip(helper, helper[1:])])
        self.write(HEAD + b"".join(text for _place, text in rows) + row(stamps[-1] + HZ // 10, stamps[-1]))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        found = tail.finish(T0 + 4 * HZ)
        self.assertEqual([candle["s"] for candle in found], [0.0, 1.0, 2.0, 3.0])
        self.assertEqual(found, truth(stamps, 4.0))

    def test_rows_read_before_the_end_was_known(self):
        """The flight's end reaches the feed a moment after its last frames reached the file: a look in between has
        read rows from after the end. They are not the flight's."""
        stamps = stamps_of(60, 5.0)
        rows = b"".join(row(stamp, before) for before, stamp in zip(stamps, stamps[1:]))
        self.write(HEAD + rows)
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        found = tail.look()                             # the flight really ended at 4.6 s; nobody has said so yet
        self.assertEqual(found, truth(stamps, 5.0)[:4])
        found += tail.finish(T0 + 46 * HZ // 10)
        last = [(stamp - before) * 1000.0 / HZ for before, stamp in zip(stamps, stamps[1:])
                if T0 + 4 * HZ <= stamp <= T0 + 46 * HZ // 10]
        self.assertEqual((len(found), found[4]["s"], found[4]["len_s"], found[4]["n"], found[4]["max_ms"]),
                         (5, 4.0, 0.6, len(last), round(max(last), 3)))
        self.assertFalse(tail.flying, "a row from after the end was read already: the flight is closed")

    def test_rows_that_are_no_rows_are_left_out(self):
        stamps = stamps_of(60, 3.0)
        text = bytearray(HEAD)
        for index, (before, stamp) in enumerate(zip(stamps, stamps[1:])):
            text += row(stamp, before)
            if index % 9 == 0:
                text += b"alder.exe,%d,%s,DXGI,0,512\r\n" % (PID, CHAIN.encode("ascii"))            # a short row
                text += row(stamp, before).replace(b"%d\r\n" % stamp, b"soon\r\n")                   # no stamp
                text += row(stamp - 3, before)                                                       # out of order
                text += b"\x00\xff\xfe," * 19 + b"\r\n" + b"\r\n"                                    # no text at all
        self.write(bytes(text) + row(stamps[-1] + HZ // 10, stamps[-1]))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        self.assertEqual(tail.finish(T0 + 3 * HZ), truth(stamps, 3.0))
        self.assertEqual(tail.state, "on")

    def test_it_never_raises(self):
        self.write(HEAD + row(T0 - HZ, T0 - 2 * HZ) + row(T0 + 1000, T0 - HZ))

        def read(path, offset, count):
            raise RuntimeError("anything unforeseen")
        tail = advtail.FrameTail(self.path, PID, HZ, read=read)
        tail.begin(T0)
        self.assertEqual((tail.look(), tail.state, tail.final), ([], "unreadable", True))
        self.assertEqual((tail.finish(T0 + HZ), tail.look()), ([], []))
        for pid, hz in (("no number", HZ), (PID, None), (PID, 0), (PID, float("nan"))):
            tail = advtail.FrameTail(self.path, pid, hz)
            tail.begin(T0)
            self.assertEqual((tail.look(), tail.finish(T0 + HZ), tail.state, tail.stats["opens"]),
                             ([], [], "unreadable", 0), (pid, hz))
        tail = advtail.FrameTail(os.path.join(self.dir, "no", "such", "folder", "frames.csv"), PID, HZ)
        tail.begin(T0)
        self.assertEqual((tail.look(), tail.finish(None), tail.state), ([], [], "waiting"))
        with self.assertRaises(advtail.Unreadable) as raised:
            advtail.read_shared(os.path.join(self.dir, "not-there.csv"), 0, 10)
        self.assertEqual(raised.exception.kind, "gone")
        self.assertEqual(advtail.read_shared(self.path, 3, 11), b"Application")
        self.assertEqual(advtail.read_shared(self.path, 10 ** 9, 10), b"", "past the end: nothing, and no error")

    def test_a_run_whose_page_never_asks_loads_no_reader(self):
        """advlive looks for this module whenever a run opens its feed. Until a reader is made that costs one small
        module: the frame reader and the chart module are loaded with the first reader only."""
        code = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, %r)\n"
                "from rbench import advtail\n"
                "before = sorted(name for name in sys.modules if name.startswith('rbench.'))\n"
                "tail = advtail.FrameTail('frames.csv', 1, 10000000)\n"
                "print(before, tail.state, 'rbench.frames' in sys.modules, 'rbench.advchart' in sys.modules)\n" % REPO)
        done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual((done.returncode, done.stdout.strip()),
                         (0, "['rbench.advtail', 'rbench.stats'] waiting True True"), done.stderr)


class Sharing(OwnClock):
    """What Windows does with a file that two programs have open: the reasons for the reader's share mode."""

    def create(self, share):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel32.CreateFileW(self.path, 0x40000000, share, None, 2, 0x80, None))
        self.assertNotEqual(handle.value, ctypes.c_void_p(-1).value)
        self.addCleanup(kernel32.CloseHandle, handle)
        return kernel32, handle

    def put(self, kernel32, handle, data):
        done = ctypes.c_uint32()
        self.assertTrue(kernel32.WriteFile(handle, data, len(data), ctypes.byref(done), None))
        self.assertEqual(done.value, len(data))

    @unittest.skipUnless(os.name == "nt", "Windows' file sharing")
    def test_a_writer_that_shares_with_nobody(self):
        kernel32, handle = self.create(0)
        self.put(kernel32, handle, HEAD + row(T0 - HZ, T0 - 2 * HZ) + row(T0 + 1000, T0 - HZ))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        for _ in range(5):
            self.assertEqual(tail.look(), [])
            self.put(kernel32, handle, row(T0 + 2000, T0 + 1000))               # the writer is never in the way
        self.assertEqual((tail.state, tail.stats["failed_opens"], tail.stats["opens"]), ("locked", 3, 0))

    @unittest.skipUnless(os.name == "nt", "Windows' file sharing")
    def test_a_writer_that_lets_others_read(self):
        kernel32, handle = self.create(advtail.FILE_SHARE_READ)
        first = HEAD + row(T0 - HZ, T0 - 2 * HZ) + row(T0 + 1000, T0 - HZ)
        self.put(kernel32, handle, first)
        with self.assertRaises(OSError):
            open(self.path, "ab").close()           # a second writer is refused: the reader must not ask to write
        self.assertEqual(advtail.read_shared(self.path, 0, 3), b"\xef\xbb\xbf")
        self.put(kernel32, handle, row(T0 + 2000, T0 + 1000))
        tail = advtail.FrameTail(self.path, PID, HZ)
        tail.begin(T0)
        tail.look()
        self.put(kernel32, handle, row(T0 + 3000, T0 + 2000))                   # ... and the writer goes on writing
        tail.look()
        self.assertEqual((tail.state, tail.stats["rows"]), ("on", 4))

    @unittest.skipUnless(os.name == "nt", "Windows' file sharing")
    def test_the_file_can_be_removed_while_it_is_read(self):
        self.write(HEAD)
        kernel32 = advtail._kernel32()
        share = advtail.FILE_SHARE_READ | advtail.FILE_SHARE_WRITE | advtail.FILE_SHARE_DELETE
        held = kernel32.CreateFileW(self.path, advtail.GENERIC_READ, share, None, advtail.OPEN_EXISTING, 0x80, None)
        self.assertNotIn(held, (None, ctypes.c_void_p(-1).value))
        try:
            os.rename(self.path, self.path + ".moved")
            os.remove(self.path + ".moved")
        finally:
            kernel32.CloseHandle(held)
        self.assertFalse(os.path.exists(self.path + ".moved"))


    @unittest.skipUnless(os.name == "nt", "Windows' file sharing")
    def test_the_readers_own_handle_lets_the_file_be_renamed_and_removed(self):
        """The test above shows why the share mode holds FILE_SHARE_DELETE; this one holds the reader to it. The
        file is renamed and removed while read_shared's own handle is open: just before the reader closes it."""
        self.write(HEAD)
        kernel32 = advtail._kernel32()
        close, moved = kernel32.CloseHandle, []

        def move_then_close(handle):
            if not moved:
                moved.append(handle)
                os.rename(self.path, self.path + ".moved")
                os.remove(self.path + ".moved")
            return close(handle)
        with mock.patch.object(kernel32, "CloseHandle", move_then_close):
            self.assertEqual(advtail.read_shared(self.path, 0, 3), b"\xef\xbb\xbf")
        self.assertEqual(len(moved), 1)
        self.assertFalse(os.path.exists(self.path) or os.path.exists(self.path + ".moved"))


class ShareMode(unittest.TestCase):
    def test_what_the_reader_asks_windows_for(self):
        """Seen on a stand-in for kernel32, so that it is held on every system (the real calls: class Sharing, on
        Windows): read access and nothing more, a file that exists, and a share mode that lets the recorder write
        to the file, rename it and remove it while a look has it open."""
        asked = []

        class Kernel32:
            @staticmethod
            def CreateFileW(path, access, share, _security, disposition, _flags, _template):
                asked.append((path, access, share, disposition))
                return 77

            @staticmethod
            def SetFilePointerEx(handle, offset, _new, _whence):
                asked.append(("moved to", handle, offset))
                return 1

            @staticmethod
            def ReadFile(_handle, _buffer, _count, _done, _overlapped):
                return 1

            @staticmethod
            def CloseHandle(handle):
                asked.append(("closed", handle))
                return 1
        with mock.patch.object(advtail, "_kernel32", lambda: Kernel32), mock.patch.object(advtail.os, "name", "nt"):
            self.assertEqual(advtail.read_shared("frames.csv", 40, 16), b"")
        self.assertEqual(asked, [("frames.csv", 0x80000000, 7, 3), ("moved to", 77, 40), ("closed", 77)])
        self.assertEqual((advtail.GENERIC_READ, advtail.OPEN_EXISTING), (0x80000000, 3))
        self.assertEqual((advtail.FILE_SHARE_READ, advtail.FILE_SHARE_WRITE, advtail.FILE_SHARE_DELETE), (1, 2, 4))


class Cost(Temp):
    def test_the_looks_of_a_flight_stay_under_the_limit(self):
        """One look a second for 60 s of flight at 144 frames a second. The best of three flights counts, so that a
        busy test machine does not fail it; the limit is far above what the reader needs."""
        best = None
        for _ in range(3):
            if os.path.exists(self.path):
                os.remove(self.path)
            tail, candles, _stamps, _grew = self.fly(144, 60.0)
            if tail.state != "on":
                continue                    # this PC stopped for longer than a look may take: the reader gave up
            self.assertEqual(len(candles), 60)
            spent = min(tail.stats["wall_ms"], tail.stats["cpu_ms"] or tail.stats["wall_ms"]) / 60.0
            best = spent if best is None else min(best, spent)
        self.assertIsNotNone(best, "the reader gave up in all three flights")
        print("the reader's looks: %.3f ms for each second of flight (limit %.1f)" % (best, LIMIT_MS_PER_FLIGHT_S),
              file=sys.stderr)
        self.assertLess(best, LIMIT_MS_PER_FLIGHT_S)


class RealRun(Temp):
    """The recorder of a real run keeps its frame file for itself while it writes (found on a real PC with
    tools/probe_frame_file.py), so the live view's feed leaves that file alone: the opens are counted."""

    def test_the_feed_of_a_real_run_never_opens_the_frame_file(self):
        stamps = stamps_of(60, 3.0)
        self.write(HEAD + b"".join(row(stamp, before) for before, stamp in zip(stamps, stamps[1:])))
        self.addCleanup(advlive.forget)
        opened, reader, path = [], advtail.FrameTail, self.path

        def counted(name, offset, count):
            opened.append(name)
            return advtail.read_shared(name, offset, count)

        class Growing:
            backend, grows, csv_path = "fake", True, path

        class Direct:
            backend, csv_path = "direct", path

        class Helper:
            backend, csv_path = "broker", path

        entry = {"pass": 1, "zone": 1, "name": "island-road", "seconds": 60, "measured": True}
        answers = {}
        for capture in (Growing, Direct, Helper):
            del opened[:]
            feed = advlive.open("20261224T080000Z-alder-a", None, {"qpc_hz": HZ}, capture=capture(), pid=PID,
                                now=lambda: T0 + 3 * HZ)
            feed.flight(entry, T0)
            # A count, not a wait: with a second of no length every request may look, and on the test's own clock
            # no look is ever too slow, however busy this PC is.
            with mock.patch.object(advtail, "FrameTail", lambda name, pid, hz: reader(name, pid, hz, read=counted)), \
                    mock.patch.object(advlive, "LOOK_EVERY_S", 0.0), mock.patch.object(advtail, "_clock", Clock()):
                for _ in range(5):
                    answer = advlive.answer(measured=True)
            feed.end()
            answers[capture.__name__] = (len(opened), answer["frames"], feed.account()["frames"] is None)
        # The reader itself works on this file: a fake-mode run whose frame file grows is read as before.
        self.assertGreaterEqual(answers["Growing"][0], 1, answers)
        self.assertEqual(answers["Growing"][1:], ({"state": "on", "note": None}, False), answers)
        locked = {"state": "locked", "note": advlive.FRAME_NOTES["locked"]}
        self.assertEqual((answers["Direct"], answers["Helper"]), ((0, locked, True), (0, locked, True)), answers)
        self.assertEqual(locked["note"], "The frame file cannot be read while the recorder writes it. Measured frames "
                                         "come when the run ends.")


class Flown(unittest.TestCase):
    """A practice flight whose frame file grows (presentmon.GrowingFakeCapture), with a stand-in for the page."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)
        self.addCleanup(advlive.forget)
        advlive.forget()
        self.points, self.notes = [], set()

    def page(self, measured):
        def ask(_work_dir):
            after = 0
            for _ in range(4000):
                answer = advlive.answer(after, measured=measured)
                self.points += answer["points"]
                self.notes.add(answer["frames"]["note"])
                # As the page does: on from the highest number it got; without a point, never back.
                after = max([point["seq"] for point in answer["points"]] or [after, answer["last"] or 0])
                if answer["state"] == "ended":
                    return
                time.sleep(0.05)
        return ask

    def fly(self, measured):
        from rbench import presentmon
        return core_support.run_fake(
            self.work, zones="1", warm=True, speed=10, during=self.page(measured), stubs=False,
            capture_factory=lambda cfg, run_dir, name: presentmon.GrowingFakeCapture("", "", run_dir, name))

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_the_candles_of_a_practice_flight_and_what_they_cost(self):
        # One look that is held up (a stall of the test machine, a scanner on the growing file) must not fail this
        # flight: the rule that ends the reading after a slow look has its own test, on a clock of its own
        # (GrowingFile.test_a_look_that_takes_too_long). Here every candle of the flight is wanted.
        slow_from_ms = advtail.SLOW_LOOK_MS
        # (A look five times a second: the flight is ten times shorter than the route.)
        with mock.patch.object(advlive, "LOOK_EVERY_S", 0.2), mock.patch.object(advtail, "SLOW_LOOK_MS", 3_600_000.0):
            result = self.fly(measured=True)
        self.assertEqual(result["code"], 0, result["output"])
        record, run_dir = result["record"], result["run_dir"]
        read = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"),
                                          record["runner"]["process_id"], record["qpc_hz"])
        with open(os.path.join(run_dir, "scenario.jsonl"), encoding="utf-8") as handle:
            marks = [json.loads(line) for line in handle if line.strip()]
        starts = [mark["qpc_ticks"] for mark in marks if (mark["event"], mark["name"]) == ("phase", "flight")]
        candles = {(point["pass"], point["s"]): point for point in self.points if point["source"] == "measured"}
        self.assertEqual({point["kind"] for point in candles.values()}, {"stretch"})
        self.assertGreaterEqual(len(candles), 6, "two flights of 6 s")
        self.assertEqual(len(candles), len([point for point in self.points if point["source"] == "measured"]),
                         "no second twice")
        hz, stamps = record["qpc_hz"], read["qpc"]
        whole = {key: point for key, point in candles.items() if point["len_s"] == 1.0}
        self.assertGreaterEqual(len(whole), 6)
        for (number, second), point in whole.items():
            start = starts[number - 1] + int(second) * hz
            # A frame belongs to the second its present ended in; the flight's first frame ends after its start mark.
            times = [(stamps[index] - stamps[index - 1]) * 1000.0 / hz for index in range(1, len(stamps))
                     if max(start, starts[number - 1] + 1) <= stamps[index] < start + hz]
            self.assertEqual((point["n"], point["min_ms"], point["max_ms"], point["fps"]),
                             (len(times), round(min(times), 3), round(max(times), 3), float(len(times))),
                             (number, second))
        cost = record["live"]["frames"]
        self.assertEqual((cost["state"], cost["jumps"], cost["candles"]), ("ended", 0, len(candles)))
        self.assertLessEqual(cost["opens"], cost["looks"] + 1)
        flown = sum(mark["qpc_ticks"] for mark in marks if (mark["event"], mark["name"]) == ("finish", "flyover")) \
            - sum(starts)
        # What the reader costs is counted without its one longest look when that look was held up: the reader
        # itself would have given up there. A reader that is slow at every look is still found.
        held_up = cost["longest_look_ms"] if cost["longest_look_ms"] >= slow_from_ms else 0.0
        per_second = (cost["wall_ms"] - held_up) / (flown / float(hz))
        print("the reader in a practice flight: %.3f ms for each second of flight (limit %.1f)%s"
              % (per_second, LIMIT_MS_PER_FLIGHT_S,
                 "; one look of %.0f ms was held up and is not counted" % held_up if held_up else ""), file=sys.stderr)
        self.assertLess(per_second, LIMIT_MS_PER_FLIGHT_S)
        self.assertIn("the frame file was looked at", result["output"])

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_a_frame_file_its_writer_keeps_for_itself(self):
        """What a PC shows whose recorder lets nobody read along: three tries, one quiet sentence for the page, and
        the run is flown and recorded as ever."""
        tries = []

        def refused(path, offset, count):
            tries.append(offset)
            raise advtail.Unreadable("locked")
        reader = advtail.FrameTail
        with mock.patch.object(advtail, "FrameTail", lambda path, pid, hz: reader(path, pid, hz, read=refused)), \
                mock.patch.object(advlive, "LOOK_EVERY_S", 0.2):
            result = self.fly(measured=True)
        self.assertEqual(result["code"], 0, result["output"])
        cost = result["record"]["live"]["frames"]
        self.assertEqual((cost["state"], cost["failed_opens"], cost["opens"], cost["bytes"], cost["candles"]),
                         ("locked", 3, 0, 0, 0))
        self.assertEqual(len(tries), 3, "after three refusals the file is left alone for the rest of the run")
        self.assertEqual([point for point in self.points if point["source"] == "measured"], [])
        self.assertTrue(self.points, "the game's own figures come all the same")
        self.assertIn(advlive.FRAME_NOTES["locked"], self.notes)
        self.assertIn("(locked)", result["output"])

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_no_page_asks_for_measured_frames(self):
        result = self.fly(measured=False)
        self.assertEqual(result["code"], 0, result["output"])
        self.assertIsNone(result["record"]["live"]["frames"], "the reader was never made: nothing was opened")
        self.assertEqual([point for point in self.points if point["source"] == "measured"], [])
        self.assertTrue(self.points, "the game's own figures come all the same")
        self.assertNotIn("the frame file was looked at", result["output"])

    @unittest.skipUnless(os.name == "nt", "the practice runner is a Windows program")
    def test_a_run_keeps_its_frames_for_the_page_at_its_end(self):
        """What lets the page show the run that has just flown while the job's next run flies, when no frame file
        may be read for the first time: at its end a run keeps its frames in the cache folder, and says so."""
        # ... as the last thing it does: behind its clean-up, when its record is saved for the last time, its lock
        # is free and the PC is no longer kept awake. Nothing of the run waits for this second reading.
        from rbench import runone, winutil
        asked = runone.module("advcache")           # the module a run asks
        seen, awake, keep = {}, [], asked.keep

        def looking(cfg, run_dir):
            with open(os.path.join(run_dir, "run.json"), "rb") as handle:
                seen.update(lock=core_support.lock_exists(self.work), record=handle.read(), awake=list(awake))
            return keep(cfg, run_dir)

        with mock.patch.object(asked, "keep", looking), mock.patch.object(winutil, "keep_awake", awake.append):
            result = self.fly(measured=False)
        self.assertEqual(result["code"], 0, result["output"])
        self.assertEqual((seen["lock"], seen["awake"][-1:]), (False, [False]), "the lock free, the PC not kept awake")
        with open(os.path.join(result["run_dir"], "run.json"), "rb") as handle:
            self.assertEqual(handle.read(), seen["record"], "the record had been saved for the last time")
        self.assertIn("frames kept for the Advanced page (", result["output"])
        self.assertNotIn("the frames were not kept", result["output"])
        with open(os.path.join(result["run_dir"], "harness.log"), encoding="utf-8") as handle:
            lines = [line.split("] ", 1)[1] for line in handle.read().splitlines() if "] " in line]
        self.assertTrue(lines[-3].startswith("frames kept for the Advanced page ("), lines[-3:])
        self.assertTrue(lines[-2].startswith("run %s: complete" % result["record"]["id"]), lines[-3:])
        cache = paths.advanced_cache_dir({"work_dir": self.work})
        self.assertEqual(advcache.state(cache, result["run_dir"]), "ready")
        kept = advcache.load(cache, result["run_dir"])
        self.assertTrue(kept.usable)
        self.assertEqual([entry["pass"] for entry in kept.passes], [1, 2], "the warm lap and the measured one")


if __name__ == "__main__":
    unittest.main()
