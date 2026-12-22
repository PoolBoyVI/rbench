# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The memory a game used while it was measured (rbench/memory.py): when rbench looks, what it keeps, and the way to
the checks, the report, the run's page and Compare."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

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


if __name__ == "__main__":
    unittest.main()
