# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import json
import shutil
import tempfile
import unittest

from rbench import frames

HZ = 10_000_000
HEADER = ",".join(frames.V1_HEADER)
CHAIN_A = "0x0000000288DEA010"
CHAIN_B = "0x00000002AAAA0000"
REAL_DATA = "RBENCH_REAL_DATA"


def line(qpc, between_ms, pid=4242, chain=CHAIN_A, app="alder.exe", dropped=0, mode="Hardware: Independent Flip",
         tearing=1, in_present=0.25, gpu=12.5):
    return ("%s,%d,%s,DXGI,0,512,%d,%.14f,%.14f,%.14f,%d,%s,2.00000000000000,3.00000000000000,%.14f,"
            "0.00000000000000,-1.00000000000000,%.14f,0.00000000000000,%d"
            % (app, pid, chain, dropped, qpc / HZ, in_present, between_ms, tearing, mode, between_ms, gpu, qpc))


def steady(first_qpc, count, step=333_333, hz=HZ, **keywords):
    """count rows `step` ticks apart, each with the matching msBetweenPresents."""
    return [line(first_qpc + index * step, step * 1000.0 / hz, **keywords) for index in range(count)]


class Fixtures(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rbench-frames-")
        self.path = os.path.join(self.dir, "presentmon-frames.csv")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, lines, header=HEADER, end="\r\n", bom=True):
        text = "\r\n".join([header] + lines) + end
        with open(self.path, "wb") as handle:
            handle.write((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))

    def read(self, process_id=4242, hz=HZ):
        return frames.read_presentmon_csv(self.path, process_id, hz)

    def test_good_file(self):
        rows = steady(1_000_000, 5)
        rows[2] = line(1_000_000 + 2 * 333_333, 33.3333, dropped=1, mode="Composed: Flip", tearing=0, in_present=0.5, gpu=20.0)
        self.write(rows)
        data = self.read()
        health = data["health"]
        self.assertEqual(data["qpc"], [1_000_000, 1_333_333, 1_666_666, 1_999_999, 2_333_332])
        self.assertEqual(data["dropped"], [0, 0, 1, 0, 0])
        self.assertEqual(data["allows_tearing"], [1, 1, 0, 1, 1])
        self.assertEqual(data["present_mode"][2], "Composed: Flip")
        self.assertEqual(data["ms_in_present"], [0.25, 0.25, 0.5, 0.25, 0.25])
        self.assertEqual(data["ms_gpu_active"], [12.5, 12.5, 20.0, 12.5, 12.5])
        self.assertEqual(data["swap_chains"], {CHAIN_A: 5})
        self.assertEqual(data["chosen_swap_chain"], CHAIN_A)
        self.assertEqual(data["other_swap_chain_qpc"], [])
        self.assertEqual(health["problems"], [])
        self.assertTrue(health["usable"] and health["header_ok"] and health["qpc_monotonic"]
                        and health["ms_between_presents_consistent"])
        self.assertEqual((health["rows"], health["rows_total"], health["swap_chains"], health["process_id"]), (5, 5, 1, 4242))
        self.assertEqual(health["applications"], ["alder.exe"])
        self.assertEqual((health["first_qpc"], health["last_qpc"]), (1_000_000, 2_333_332))

    def test_first_row_is_not_cross_checked(self):
        # The first row's msBetweenPresents refers to a present that is not in the file.
        rows = steady(1_000_000, 4)
        rows[0] = line(1_000_000, 987.654)
        self.write(rows)
        self.assertTrue(self.read()["health"]["ms_between_presents_consistent"])

    def test_wrong_header(self):
        default_metrics = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,"
                           "PresentMode,TimeInQPC,MsBetweenSimulationStart,MsBetweenPresents")
        for header in (default_metrics, HEADER.replace("msBetweenPresents", "MsBetweenPresents"),
                       HEADER + ",EtwBufferFillPct", HEADER.rsplit(",", 1)[0]):
            self.write(steady(1_000_000, 3), header=header)
            data = self.read()
            self.assertFalse(data["health"]["header_ok"], header)
            self.assertFalse(data["health"]["usable"])
            self.assertEqual(data["qpc"], [])
            self.assertIn("header", data["health"]["problems"][0])

    def test_short_last_row_means_presentmon_was_killed(self):
        rows = steady(1_000_000, 4)
        rows.append("alder.exe,4242,0x0000000288DEA010,DXGI,0,512,0,0.2333")
        self.write(rows, end="")
        data = self.read()
        self.assertEqual(len(data["qpc"]), 4)
        self.assertTrue(data["health"]["truncated_last_row"])
        self.assertEqual(data["health"]["short_rows"], 0)
        self.assertTrue(any("killed" in item for item in data["health"]["problems"]))

    def test_last_row_cut_inside_its_last_field(self):
        # 20 fields, but the stamp lost its last digits: only the missing line break gives it away.
        rows = steady(3_000_000_000, 4)
        rows.append(line(3_001_333_332, 33.3333)[:-4])
        self.write(rows, end="")
        data = self.read()
        self.assertEqual(len(data["qpc"]), 4)
        self.assertTrue(data["health"]["truncated_last_row"])
        self.assertTrue(data["health"]["qpc_monotonic"])

    def test_short_row_in_the_middle(self):
        rows = steady(1_000_000, 5)
        rows[2] = "alder.exe,4242,0x0000000288DEA010"
        self.write(rows)
        data = self.read()
        self.assertEqual(len(data["qpc"]), 4)
        self.assertEqual(data["health"]["short_rows"], 1)
        self.assertFalse(data["health"]["truncated_last_row"])
        self.assertTrue(any("20 fields" in item for item in data["health"]["problems"]))
        # The gap it leaves shows as a disagreement between the stamps and msBetweenPresents.
        self.assertFalse(data["health"]["ms_between_presents_consistent"])

    def test_value_that_is_not_a_number(self):
        rows = steady(1_000_000, 4)
        rows[1] = rows[1].replace("1333333", "13x3333")
        self.write(rows)
        data = self.read()
        self.assertEqual(data["health"]["bad_rows"], 1)
        self.assertEqual(len(data["qpc"]), 3)

    def test_two_swap_chains(self):
        rows = steady(1_000_000, 6) + steady(1_100_000, 3, chain=CHAIN_B)
        rows.append(line(900_000, 0.0, chain="0x0000000000000000"))
        rows.sort(key=lambda text: int(text.rsplit(",", 1)[1]))
        self.write(rows)
        data = self.read()
        self.assertEqual(data["chosen_swap_chain"], CHAIN_A)
        self.assertEqual(data["swap_chains"], {CHAIN_A: 6, CHAIN_B: 3})
        self.assertEqual(len(data["qpc"]), 6)
        self.assertEqual(data["other_swap_chain_qpc"], [1_100_000, 1_433_333, 1_766_666])
        health = data["health"]
        self.assertEqual((health["swap_chains"], health["rows_other_swap_chains"], health["rows_without_swap_chain"]), (2, 3, 1))
        self.assertTrue(health["usable"] and health["ms_between_presents_consistent"])

    def test_two_process_ids(self):
        rows = steady(1_000_000, 4, pid=4242) + steady(1_050_000, 7, pid=999, chain=CHAIN_B)
        rows.sort(key=lambda text: int(text.rsplit(",", 1)[1]))
        self.write(rows)
        mine = self.read(4242)
        self.assertEqual(len(mine["qpc"]), 4)
        self.assertEqual(mine["health"]["process_ids"], {"999": 7, "4242": 4})
        self.assertTrue(mine["health"]["process_id_given"])
        self.assertEqual(mine["swap_chains"], {CHAIN_A: 4})
        # Without a process id the process with the most rows is taken, and the record says it was a choice.
        chosen = self.read(None)
        self.assertEqual(len(chosen["qpc"]), 7)
        self.assertEqual(chosen["health"]["process_id"], 999)
        self.assertFalse(chosen["health"]["process_id_given"])

    def test_process_id_that_is_not_in_the_file(self):
        self.write(steady(1_000_000, 4, pid=999))
        data = self.read(4242)
        self.assertFalse(data["health"]["usable"])
        self.assertEqual(data["qpc"], [])
        self.assertTrue(any("no row of process 4242" in item and "999" in item for item in data["health"]["problems"]))

    def test_stamp_that_does_not_increase(self):
        rows = steady(1_000_000, 6)
        rows[3], rows[4] = rows[4], rows[3]
        self.write(rows)
        data = self.read()
        health = data["health"]
        self.assertFalse(health["qpc_monotonic"])
        self.assertFalse(health["usable"])
        self.assertEqual(health["qpc_first_not_increasing_row"], 5)
        # The rows are not re-sorted behind the caller's back.
        self.assertEqual(data["qpc"][3:5], [1_000_000 + 4 * 333_333, 1_000_000 + 3 * 333_333])
        self.write(steady(1_000_000, 3) + [line(1_666_666, 0.0)])      # the same stamp twice
        self.assertFalse(self.read()["health"]["qpc_monotonic"])

    def test_disorder_before_the_first_flight_costs_only_the_rows_before_it(self):
        rows = steady(1_000_000, 12)
        rows[3], rows[4] = rows[4], rows[3]
        self.write(rows)
        stamp = lambda index: 1_000_000 + index * 333_333
        data = frames.read_presentmon_csv(self.path, 4242, HZ, needed_from=stamp(6))
        health = data["health"]
        self.assertTrue(health["usable"], health["problems"])
        self.assertTrue(health["ms_between_presents_consistent"])
        self.assertEqual((health["rows_left_out_before_flights"], health["rows"]), (5, 7))
        self.assertEqual(data["qpc"], [stamp(index) for index in range(5, 12)])
        self.assertEqual({len(data[key]) for key in frames._ROW_LISTS}, {7})
        for start in (stamp(5), stamp(4), stamp(2)):    # a flight has begun by then: nothing is taken from the file
            self.assertFalse(frames.read_presentmon_csv(self.path, 4242, HZ, needed_from=start)["health"]["usable"])

    def test_missing_present_shows_in_the_cross_check(self):
        rows = steady(1_000_000, 8)
        del rows[4]
        self.write(rows)
        health = self.read()["health"]
        self.assertTrue(health["usable"])
        self.assertFalse(health["ms_between_presents_consistent"])
        self.assertEqual(health["ms_between_presents_bad_rows"], 1)
        self.assertAlmostEqual(health["ms_between_presents_worst_ms"], 33.3333, places=3)

    def test_cross_check_tolerance(self):
        rows = steady(1_000_000, 3)
        rows[1] = line(1_333_333, 33.3333 + 0.0009)
        rows[2] = line(1_666_666, 33.3333 + 0.0011)
        self.write(rows)
        self.assertEqual(self.read()["health"]["ms_between_presents_bad_rows"], 1)

    def test_counter_frequency_is_a_parameter(self):
        hz = 3_000_000
        self.write(steady(1_000_000, 5, step=100_000, hz=hz))
        self.assertTrue(self.read(hz=hz)["health"]["ms_between_presents_consistent"])
        self.assertFalse(self.read(hz=HZ)["health"]["ms_between_presents_consistent"])
        self.assertEqual(self.read(hz=hz)["health"]["qpc_hz"], hz)

    def test_missing_empty_and_header_only(self):
        data = self.read()
        self.assertFalse(data["health"]["file_exists"])
        self.assertFalse(data["health"]["usable"])
        self.assertIn("does not exist", data["health"]["problems"][0])
        with open(self.path, "wb"):
            pass
        self.assertIn("empty", self.read()["health"]["problems"][0])
        self.write([])
        data = self.read()
        self.assertTrue(data["health"]["header_ok"])
        self.assertFalse(data["health"]["usable"])
        self.assertIn("no usable row", data["health"]["problems"][0])

    def test_without_byte_order_mark_and_with_unix_line_ends(self):
        with open(self.path, "wb") as handle:
            handle.write(("\n".join([HEADER] + steady(1_000_000, 3)) + "\n").encode("utf-8"))
        self.assertEqual(len(self.read()["qpc"]), 3)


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


def first_line(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as handle:
            return handle.readline().rstrip("\r\n")
    except OSError:
        return ""


def presentmon_files():
    """{"v1": [...], "other": [...]}: the PresentMon capture files under RBENCH_REAL_DATA, told by their header
    (the first column of every PresentMon mode is Application)."""
    found = real_data_files(lambda path: path.lower().endswith(".csv") and first_line(path).startswith("Application,"))
    v1 = [path for path in found if first_line(path).split(",") == frames.V1_HEADER]
    return {"v1": v1, "other": [path for path in found if path not in v1]}


def run_of(path):
    """run.json of the run folder that holds a capture, or {}."""
    try:
        with open(os.path.join(os.path.dirname(path), "run.json"), encoding="utf-8-sig") as handle:
            run = json.load(handle)
    except (OSError, ValueError):
        return {}
    return run if isinstance(run, dict) else {}


def frequency_of(path):
    run = run_of(path)
    return run.get("qpc_hz") if isinstance(run.get("qpc_hz"), int) and run.get("qpc_hz") > 0 else frames.local_qpc_hz()


class RealCaptures(unittest.TestCase):
    """Opt-in: RBENCH_REAL_DATA=<folder> with PresentMon capture files (any name; found by their header). The
    checks hold for every capture, so no file name, row count or process id of one PC is written here."""

    _files = None

    def files(self, kind):
        if not os.environ.get(REAL_DATA):
            self.skipTest("set %s=<folder> to check real PresentMon captures" % REAL_DATA)
        if RealCaptures._files is None:
            RealCaptures._files = presentmon_files()
        if not RealCaptures._files[kind]:
            self.skipTest("no %s PresentMon capture under %s" % ("--v1_metrics" if kind == "v1" else "other-mode", REAL_DATA))
        return RealCaptures._files[kind]

    def test_every_v1_capture_reads(self):
        for index, path in enumerate(self.files("v1"), 1):
            with self.subTest(capture=index):
                data = frames.read_presentmon_csv(path, None, frequency_of(path))
                health = data["health"]
                self.assertTrue(health["header_ok"])
                self.assertEqual(health["rows"], len(data["qpc"]))
                self.assertLessEqual(health["rows"] + health["rows_other_swap_chains"], health["process_rows"])
                self.assertLessEqual(health["process_rows"], health["rows_total"])
                if health["usable"]:
                    self.assertTrue(all(b > a for a, b in zip(data["qpc"], data["qpc"][1:])))
                    self.assertEqual((health["first_qpc"], health["last_qpc"]), (data["qpc"][0], data["qpc"][-1]))

    def test_run_folder_captures(self):
        found = 0
        for index, path in enumerate(self.files("v1"), 1):
            run = run_of(path)
            runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
            if not isinstance(runner.get("process_id"), int) or run.get("status") != "complete":
                continue
            found += 1
            with self.subTest(capture=index):
                data = frames.read_presentmon_csv(path, runner["process_id"], frequency_of(path))
                health = data["health"]
                self.assertTrue(health["usable"], health["problems"])
                self.assertEqual(health["process_id"], runner["process_id"])
                self.assertTrue(health["process_id_given"])
                self.assertEqual(data["swap_chains"][data["chosen_swap_chain"]], max(data["swap_chains"].values()))
        if not found:
            self.skipTest("no capture of a complete rbench run (presentmon-frames.csv beside run.json) under %s" % REAL_DATA)

    def test_all_process_capture_is_cut_to_one_process(self):
        found = 0
        for index, path in enumerate(self.files("v1"), 1):
            data = frames.read_presentmon_csv(path, None, frequency_of(path))
            counts = data["health"]["process_ids"]
            if len(counts) < 2:
                continue
            found += 1
            with self.subTest(capture=index):
                busiest = max(sorted(counts, key=int), key=lambda pid: counts[pid])
                self.assertEqual(str(data["health"]["process_id"]), busiest)
                again = frames.read_presentmon_csv(path, int(busiest), frequency_of(path))
                self.assertEqual(again["health"]["process_rows"], counts[busiest])
                self.assertEqual(again["qpc"], data["qpc"])
                self.assertLess(again["health"]["process_rows"], again["health"]["rows_total"])
        if not found:
            self.skipTest("no capture of more than one process under %s" % REAL_DATA)

    def test_other_modes_are_refused(self):
        for index, path in enumerate(self.files("other"), 1):
            with self.subTest(capture=index):
                data = frames.read_presentmon_csv(path, None, HZ)
                self.assertFalse(data["health"]["header_ok"])
                self.assertFalse(data["health"]["usable"])

    def test_between_presents_check_agrees_with_the_stamps(self):
        # A capture made with --exclude_dropped, or one whose rows were lost, has gaps msBetweenPresents shows.
        for index, path in enumerate(self.files("v1"), 1):
            hz = frequency_of(path)
            data = frames.read_presentmon_csv(path, None, hz)
            health = data["health"]
            if not health["qpc_monotonic"] or not data["qpc"]:
                continue
            with self.subTest(capture=index):
                stamps, between = data["qpc"], data["ms_between_presents"]
                bad = sum(1 for i in range(1, len(stamps))
                          if abs(between[i] - (stamps[i] - stamps[i - 1]) * 1000.0 / hz) > frames.CONSISTENCY_TOLERANCE_MS)
                self.assertEqual(health["ms_between_presents_bad_rows"], bad)
                self.assertEqual(health["ms_between_presents_consistent"], bad == 0)


if __name__ == "__main__":
    unittest.main()
