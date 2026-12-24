# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The memory a game used while it was measured (rbench/memory.py): when rbench looks, what it keeps, and the way to
the checks, the report, the run's page and Compare."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import itertools
import json
import time
import unittest
from unittest import mock

import core_support
from rbench import checks_api, memory, plainwords, report, winutil

GB = 1 << 30


class Sampler:
    """Stands in for the two counters of winutil: one value per read, and whether it was closed."""

    def __init__(self, *values):
        self.values, self.begun, self.closed = list(values), 0, 0

    def begin(self):
        self.begun += 1
        return self

    def read(self, pid=None):
        value = self.values.pop(0) if self.values else None
        if isinstance(value, Exception):
            raise value
        return value

    def close(self):
        self.closed += 1


class Case(unittest.TestCase):
    def pretend(self, video, card, ram, card_mb=8192):
        """Windows' counters give these values, one after the other."""
        self.video, self.card, ram = Sampler(*video), Sampler(*card), list(ram)
        for name, stand_in in (("GpuMemorySampler", lambda: self.video), ("CardMemorySampler", lambda luid: self.card),
                               ("gpu_info", lambda: {"luid": "0x0_0x1", "memory_mb": card_mb}),
                               ("process_memory", lambda pid: ram.pop(0) if ram else None)):
            patch = mock.patch.object(winutil, name, side_effect=stand_in, create=True)
            patch.start()
            self.addCleanup(patch.stop)


class Looks(Case):
    def test_the_highest_value_of_each(self):
        self.pretend([5 * GB, 7 * GB, OSError("gone"), 6 * GB], [6 * GB, 8 * GB, 7 * GB],
                     [{"working_set": 9 * GB, "private": 11 * GB}, {"working_set": 8 * GB, "private": 12 * GB}])
        peaks = memory.CardPeaks(7)
        self.assertFalse(peaks.measured)
        for _ in range(4):
            peaks.look()
        peaks.close()
        self.assertEqual(peaks.found, {"working_set_peak_mb": 9216.0, "private_peak_mb": 12288.0,
                                       "vram_peak_mb": 7168.0, "samples": 2, "card_mb": 8192,
                                       "card_used_peak_mb": 8192.0})
        self.assertTrue(peaks.measured and self.video.closed and self.card.closed)

    def test_a_counter_opened_before_the_game_used_the_card_is_opened_again(self):
        self.pretend([None, None, 3 * GB, None, None], [], [])
        peaks = memory.Peaks(7)
        for _ in range(5):
            peaks.look()
        self.assertEqual((self.video.begun, peaks.found["vram_peak_mb"]), (3, 3072.0), "and not again once it has read")
        self.pretend([], [], [])
        peaks = memory.Peaks(7)
        for _ in range(10):
            peaks.look()
        self.assertEqual(self.video.begun, 4, "a PC without the counter is not asked for ever")

    def test_nothing_to_read_is_no_block(self):
        self.pretend([], [], [], card_mb=None)
        with mock.patch.object(winutil, "gpu_info", side_effect=OSError("no DXGI")):
            watch = memory.Watch(7, every_s=0.01)
            watch.event("pass", {"measured": True, "phase": "flight"})
            time.sleep(0.1)
            self.assertIsNone(watch.close())

    def test_only_while_a_measured_lap_is_flown(self):
        self.pretend([GB] * 5000, [GB] * 5000, [])
        watch = memory.Watch(7, every_s=0.005)
        self.addCleanup(watch.close)

        def looks_after(type, **data):
            watch.event(type, data)
            time.sleep(0.05)
            before = len(self.video.values)
            time.sleep(0.1)
            return before - len(self.video.values)
        for measured, phase in ((False, "flight"), (False, "half"), (True, "started"), (True, "warm-up")):
            self.assertEqual(looks_after("pass", measured=measured, phase=phase), 0, (measured, phase))
        for phase in ("flight", "quarter", "three_quarters"):
            self.assertGreater(looks_after("pass", measured=True, phase=phase), 0, phase)
        self.assertGreater(looks_after("capture_ready", backend="fake"), 0, "another event changes nothing")
        self.assertEqual(looks_after("pass", measured=True, phase="finished"), 0)
        self.assertEqual(looks_after("pass", measured=True, phase="failed"), 0)
        self.assertEqual(watch.close()["vram_peak_mb"], 1024.0)
        self.assertFalse(watch.thread.is_alive())

    def test_the_cards_memory_from_the_counters_names(self):
        samples = [("luid_0x00000000_0x0000AAAA_phys_0", 3.0 * GB), ("luid_0x00000000_0x0000BBBB_phys_0", 9.0 * GB)]
        self.assertEqual(winutil.card_gpu_memory(samples, "0x00000000_0x0000aaaa"), 3 * GB)
        self.assertIsNone(winutil.card_gpu_memory(samples, "0x00000000_0x0000AAA"))
        self.assertIsNone(winutil.card_gpu_memory(samples, None))
        sampler = winutil.CardMemorySampler("0x00000000_0x0000AAAA")
        self.assertIsNone(sampler.read(), "without a query it answers None")
        sampler.close()

    @unittest.skipUnless(os.name == "nt", "Windows' own counters")
    def test_this_programs_own_memory(self):
        watch = memory.Watch(os.getpid(), every_s=0.05)
        watch.event("pass", {"measured": True, "phase": "flight"})
        until = time.monotonic() + 30
        while not watch.peaks.found["samples"] and time.monotonic() < until:
            time.sleep(0.05)
        found = watch.close(30)
        self.assertGreater(found["samples"], 0)
        self.assertTrue(5 < found["working_set_peak_mb"] < 4096, found)


class LooksKept(Case):
    """The looks themselves: a run's memory.jsonl, written when the watch is closed, and each look handed on."""

    BLOCK_KEYS = ["card_mb", "card_used_peak_mb", "private_peak_mb", "samples", "vram_peak_mb", "working_set_peak_mb"]

    def setUp(self):
        self.folder = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.folder)
        self.path = os.path.join(self.folder, memory.LOOKS_NAME)
        ticks = itertools.count(5000000000, 1000)           # a made-up counter: every reading 0.1 ms after the last
        for name, stand_in in (("qpc", lambda: next(ticks)), ("qpc_hz", lambda: 10000000)):
            patch = mock.patch.object(winutil, name, side_effect=stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def fly(self, watch, looks=3, measured=True):
        """A flight that lasts until the watch has looked `looks` times (a warm-lap flight: a moment)."""
        watch.event("pass", {"measured": measured, "phase": "flight"})
        if measured:
            self.assertTrue(core_support.wait_for(lambda: watch.peaks.found["samples"] >= looks, 30, 0.005))
        else:
            time.sleep(0.1)

    def lines(self):
        with open(self.path, "rb") as handle:
            raw = handle.read()
        self.assertNotIn(b"\r", raw)
        self.assertTrue(raw.endswith(b"\n"))
        return [json.loads(line) for line in raw.decode("utf-8").split("\n")[:-1]]

    def test_a_line_for_every_look(self):
        watch = memory.Watch(7, practice=True, every_s=0.01, looks_path=self.path)
        self.addCleanup(watch.close)
        self.fly(watch, measured=False)
        self.fly(watch)
        self.assertFalse(os.path.exists(self.path), "nothing is written while the flight is on its way")
        watch.event("pass", {"measured": True, "phase": "finished"})
        self.assertFalse(os.path.exists(self.path), "and nothing before the watch is closed")
        block = watch.close()
        self.assertFalse(watch.thread.is_alive())
        self.assertEqual(sorted(block), self.BLOCK_KEYS, "the block for run.json keeps its six keys")
        lines = self.lines()
        self.assertEqual(lines[0], {"schema": "rbench-memory-1", "qpc_hz": 10000000, "every_s": 0.01,
                                    "card_mb": 12288.0, "columns": ["qpc", "vram_mb", "card_used_mb", "ram_mb",
                                                                    "private_mb", "took_ms"]})
        rows = lines[1:]
        self.assertEqual(len(rows), block["samples"])
        self.assertGreaterEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(len(row), 6)
            self.assertIsInstance(row[0], int)
            self.assertEqual(row[5], 0.1, "between the counter's two readings of a look")
            self.assertTrue(7168.0 <= row[1] <= 7680.0 and 8192.0 <= row[2] and 9216.0 <= row[3] and 12288.0 <= row[4],
                            row)
        self.assertEqual([row[0] for row in rows], sorted(row[0] for row in rows))
        self.assertEqual(max(row[1] for row in rows), block["vram_peak_mb"])
        self.assertEqual(memory.read_looks(self.folder)["rows"], rows)

    def test_no_file_after_a_warm_lap_flight_only(self):
        watch = memory.Watch(7, practice=True, every_s=0.01, looks_path=self.path)
        self.fly(watch, measured=False)
        watch.event("pass", {"measured": False, "phase": "finished"})
        self.assertIsNone(watch.close())
        self.assertFalse(os.path.exists(self.path))
        self.assertIsNone(memory.read_looks(self.folder))

    def test_a_look_in_which_windows_gave_nothing_is_a_line_too(self):
        # The process's memory is read twice and then no more; the card's counters go on.
        self.pretend([GB] * 5000, [2 * GB] * 5000, [{"working_set": 9 * GB, "private": 11 * GB}] * 2)
        handed = []
        watch = memory.Watch(7, every_s=0.005, looks_path=self.path, on_look=handed.append)
        self.addCleanup(watch.close)
        watch.event("pass", {"measured": True, "phase": "flight"})
        self.assertTrue(core_support.wait_for(lambda: len(handed) >= 5, 30, 0.005))
        block = watch.close()
        rows = self.lines()[1:]
        self.assertEqual(block["samples"], 2, "samples counts the looks that read the process's memory")
        self.assertEqual(len(rows), len(handed))
        self.assertGreater(len(rows), block["samples"])
        self.assertEqual(rows[0][1:5], [1024.0, 2048.0, 9216.0, 11264.0])
        self.assertEqual(rows[-1][1:5], [1024.0, 2048.0, None, None])
        self.assertEqual(self.lines()[0]["card_mb"], 8192)
        self.assertNotIn("ram_mb", handed[-1], "a value Windows did not give has no key")
        self.assertEqual(sorted(block), self.BLOCK_KEYS)

    def test_every_look_is_handed_on(self):
        handed = []
        watch = memory.Watch(7, practice=True, every_s=0.01, on_look=handed.append)
        self.addCleanup(watch.close)
        self.fly(watch)
        block = watch.close()
        self.assertEqual(len(handed), block["samples"])
        for look in handed:
            self.assertEqual(sorted(look), ["card_mb", "card_used_mb", "private_mb", "qpc", "ram_mb", "took_ms",
                                            "vram_mb"])
            self.assertEqual((look["card_mb"], look["took_ms"]), (12288.0, 0.1))
        self.assertEqual(max(look["vram_mb"] for look in handed), block["vram_peak_mb"])
        self.assertFalse(os.path.exists(self.path), "without looks_path no file is made")

        # A callback that raises is dropped; the watch looks on and the block stands.
        calls = []

        def broken(look):
            calls.append(look)
            raise RuntimeError("the page's feed is gone")
        watch = memory.Watch(7, practice=True, every_s=0.01, looks_path=self.path, on_look=broken)
        self.addCleanup(watch.close)
        self.fly(watch, looks=4)
        block = watch.close()
        self.assertEqual(len(calls), 1)
        self.assertIsNone(watch.on_look)
        self.assertGreaterEqual(block["samples"], 4)
        self.assertEqual(len(self.lines()) - 1, block["samples"], "the file still has every look")

    def test_a_file_that_cannot_be_written_never_ends_the_watch(self):
        missing = os.path.join(self.folder, "no-such-folder", memory.LOOKS_NAME)
        watch = memory.Watch(7, practice=True, every_s=0.01, looks_path=missing)
        self.addCleanup(watch.close)
        self.fly(watch)
        block = watch.close()
        self.assertFalse(watch.thread.is_alive())
        self.assertGreaterEqual(block["samples"], 3)
        self.assertEqual(sorted(block), self.BLOCK_KEYS)
        self.assertFalse(os.path.exists(os.path.dirname(missing)))
        self.assertIsNone(watch.looks.path, "the file is given up")
        # Whatever add is handed, it keeps or drops it without raising; no more than MAX_LOOKS rows are kept.
        looks = memory.LooksFile(self.path, 2.0)
        looks.add(1, None, 0.5)
        looks.add(2, watch.peaks, "soon")
        self.assertEqual(looks.rows, [])
        with mock.patch.object(memory, "MAX_LOOKS", 3):
            for ticks in range(5):
                looks.add(ticks, watch.peaks, 0.25)
        self.assertEqual(len(looks.rows), 3)
        self.assertEqual(looks.close(), self.path)
        self.assertIsNone(looks.close(), "a second close writes nothing")
        self.assertEqual(len(self.lines()), 4)

    def test_read_looks_passes_over_a_cut_off_line(self):
        head = {"schema": memory.LOOKS_SCHEMA, "qpc_hz": 10000000, "every_s": 2.0, "card_mb": 12288.0,
                "columns": list(memory.LOOKS_COLUMNS)}
        rows = [[502070891000, 7426.1, 8486.1, 9366.5, 12199.0, 2.3],
                [502050870000, 7412.1, 8472.1, 9358.3, 12189.6, 2.1], [502090912000, None, None, None, None, 1.9]]

        def write(lines):
            with open(self.path, "wb") as handle:
                handle.write("\n".join(lines).encode("utf-8"))
        # After the rows: too short, no list, no whole number first (twice), an empty line, and a line cut off.
        write([json.dumps(head)] + [json.dumps(row) for row in rows]
              + ["[1, 2, 3]", '{"qpc": 5}', "[true, 1, 2, 3, 4, 5]", "[7.5, 1, 2, 3, 4, 5]", "",
                 "[502110933000,7440.2,85"])
        found = memory.read_looks(self.folder)
        self.assertEqual(found, {"card_mb": 12288.0, "every_s": 2.0, "qpc_hz": 10000000,
                                 "rows": [rows[1], rows[0], rows[2]]})
        for other in (dict(head, schema="rbench-memory-2"), dict(head, columns=["qpc"]), ["a", "list"]):
            write([json.dumps(other), json.dumps(rows[0])])
            self.assertIsNone(memory.read_looks(self.folder), other)
        for raw in (b"", b"\xff\xfe\x00 not text", b"{"):
            with open(self.path, "wb") as handle:
                handle.write(raw)
            self.assertIsNone(memory.read_looks(self.folder), raw)
        os.remove(self.path)
        self.assertIsNone(memory.read_looks(self.folder))
        self.assertIsNone(memory.read_looks(os.path.join(self.folder, "no-such-run")))


class Words(unittest.TestCase):
    RUN = {"memory": {"working_set_peak_mb": 9216.0, "private_peak_mb": 1.0, "vram_peak_mb": 7168.0, "samples": 9,
                      "card_mb": 8192, "card_used_peak_mb": 7950.0}}

    def run_with(self, **changes):
        return {"memory": dict(self.RUN["memory"], **changes)}

    def test_what_a_run_holds(self):
        self.assertEqual(memory.of_run(self.RUN), {"vram_mb": 7168.0, "ram_mb": 9216.0, "card_mb": 8192,
                                                   "card_used_mb": 7950.0})
        self.assertEqual(memory.words(memory.of_run(self.RUN)),
                         "the game used up to 7.0 GB of video memory and 9.0 GB of RAM; all programs together up to "
                         "7.8 GB of the graphics card's 8.0 GB")
        timed = {"timed": {"memory": {"working_set_peak_mb": 2048.0, "vram_peak_mb": None, "samples": 3}}}
        self.assertEqual(memory.words(memory.of_run(timed)), "the game used up to 2.0 GB of RAM")
        for nothing in (None, {}, {"memory": None}, {"memory": {"samples": 0}}, {"timed": {"memory": None}},
                        self.run_with(vram_peak_mb="7", working_set_peak_mb=True)):
            self.assertIsNone(memory.of_run(nothing), nothing)
        self.assertEqual(memory.words(None), "not measured")

    def test_a_card_that_is_nearly_full_is_a_warning(self):
        def found(run):
            return [(item["id"], item["status"]) for item in checks_api._memory_entries(run)]
        self.assertEqual(found(self.RUN), [("run.video_memory", "warn")])
        self.assertEqual(found(self.run_with(card_used_peak_mb=7000.0)), [("run.video_memory", "pass")])
        self.assertEqual(found(self.run_with(card_mb=512, card_used_peak_mb=510.0)), [],
                         "a chip that uses the PC's memory")
        for unknown in (self.run_with(card_mb=None), self.run_with(card_used_peak_mb=None), {}):
            self.assertEqual(found(unknown), [])
        self.assertEqual(plainwords.plain(checks_api._memory_entries(self.RUN)[0])["headline"],
                         "The graphics card's memory was nearly full: 7.8 GB of 8.0 GB in use, all programs together.")


class Way(unittest.TestCase):
    """From a run to its record, its page and Compare."""

    def setUp(self):
        self.work = core_support.temp_dir()
        self.addCleanup(core_support.remove_dir, self.work)

    def test_a_practice_run(self):
        result = core_support.run_fake(self.work, zones="4", warm=True, stubs=False)
        self.assertEqual(result["code"], 0, result["output"])
        block = result["record"]["memory"]
        self.assertGreater(block["samples"], 0)
        self.assertIn("memory in the measured lap: the game used up to 7.", result["output"])
        shown = report.run_detail(result["run_dir"])["memory"]
        self.assertEqual((shown["vram_mb"], shown["card_mb"]), (block["vram_peak_mb"], 12288.0))
        with open(os.path.join(result["run_dir"], "report.md"), encoding="utf-8") as handle:
            self.assertIn("| Memory | the game used up to 7.", handle.read())
        data = report.compare_data([result["run_dir"]], include_invalid=True)
        self.assertEqual((data["runs"][0]["memory"], data["builds"][0]["vram_mb"]), (shown, shown["vram_mb"]))
        # The looks of the measured lap are kept beside the record, whose block has the six keys it always had.
        self.assertEqual(sorted(block), LooksKept.BLOCK_KEYS)
        looks = memory.read_looks(result["run_dir"])
        self.assertEqual(len(looks["rows"]), block["samples"])
        self.assertEqual((looks["card_mb"], looks["every_s"], looks["qpc_hz"]),
                         (12288.0, memory.EVERY_S, result["record"]["qpc_hz"]))
        self.assertEqual(max(row[1] for row in looks["rows"]), block["vram_peak_mb"])


if __name__ == "__main__":
    unittest.main()
