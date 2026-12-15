import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True

import shutil
import tempfile
import unittest

from rbench import frames

HZ = 10_000_000
HEADER = ",".join(frames.V1_HEADER)
CHAIN_A = "0x0000000288DEA010"
CHAIN_B = "0x00000002AAAA0000"
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REAL_CAPTURES = os.path.join(os.path.dirname(REPO), "scratch", "presentmon")


def line(qpc, between_ms, pid=4242, chain=CHAIN_A, app="vodka.exe", dropped=0, mode="Hardware: Independent Flip",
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
        self.assertEqual(health["applications"], ["vodka.exe"])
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
        rows.append("vodka.exe,4242,0x0000000288DEA010,DXGI,0,512,0,0.2333")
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
        rows[2] = "vodka.exe,4242,0x0000000288DEA010"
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


class RealCaptures(unittest.TestCase):
    """The captures the analysis phase left on this PC; row counts as stated in its notes."""

    def capture(self, *parts):
        path = os.path.join(REAL_CAPTURES, *parts)
        if not os.path.isfile(path):
            self.skipTest("%s is not on this PC" % path)
        return path

    def check(self, parts, rows, application, process_id=None, chains=1):
        data = frames.read_presentmon_csv(self.capture(*parts), process_id, HZ)
        health = data["health"]
        self.assertEqual(health["problems"], [], parts)
        self.assertTrue(health["usable"])
        self.assertEqual(health["rows"], rows)
        self.assertEqual(len(data["qpc"]), rows)
        self.assertEqual(health["applications"], [application])
        self.assertEqual(health["swap_chains"], chains)
        self.assertTrue(health["qpc_monotonic"] and health["ms_between_presents_consistent"])
        self.assertLessEqual(health["ms_between_presents_worst_ms"], 0.001)
        return data

    def test_test_program_captures(self):
        self.check(("t13a-flip-v1-qpc.csv",), 720, "pmtest_present.exe")
        self.check(("t13c-blt400-v1-qpc.csv",), 2389, "pmtest_present.exe")
        data = self.check(("t12-stall-6s.csv",), 957, "pmtest_present.exe")
        longest = max(b - a for a, b in zip(data["qpc"], data["qpc"][1:])) * 1000.0 / HZ
        self.assertAlmostEqual(longest, 6019.4613, places=3)      # the deliberate stall is one long frame

    def test_runner_captures(self):
        self.check(("t17-live-v1.csv",), 775, "kovak.exe")
        self.check(("t19-w1-v1.csv",), 352, "vodka.exe", process_id=24404)
        data = self.check(("wrapper-dryrun", "run-1", "presentmon-frames.csv"), 351, "yotikz.exe", process_id=22060)
        self.assertEqual(data["chosen_swap_chain"], "0x0000000288DEA010")
        self.assertEqual(sum(data["dropped"]), 1)
        self.assertEqual(set(data["present_mode"]), {"Composed: Flip"})

    def test_all_process_capture_is_cut_to_one_process(self):
        data = frames.read_presentmon_csv(self.capture("t16-live-a-v1.csv"), 27396, HZ)
        self.assertEqual(data["health"]["rows"], 435)
        self.assertEqual(data["health"]["rows_total"], 685)
        self.assertEqual(len(data["health"]["process_ids"]), 3)
        self.assertEqual(sum(data["dropped"]), 424)               # a loading screen: flagged, and still counted
        self.assertEqual(frames.read_presentmon_csv(self.capture("t16-live-a-v1.csv"), None, HZ)["health"]["process_id"], 27396)

    def test_other_modes_are_refused(self):
        for name in ("t13a-flip-qpc.csv", "t13a-flip-v2-qpc.csv", "t13b-flip-v1-default.csv", "t21-etwstatus-v1.csv",
                     "t19-w2-default.csv"):
            data = frames.read_presentmon_csv(self.capture(name), None, HZ)
            self.assertFalse(data["health"]["header_ok"], name)
            self.assertFalse(data["health"]["usable"], name)

    def test_capture_with_rows_left_out_is_noticed(self):
        # Made with --exclude_dropped: 1,398 presents are not in the file.
        health = frames.read_presentmon_csv(self.capture("t13c-blt400-v1-excl-dropped.csv"), None, HZ)["health"]
        self.assertFalse(health["ms_between_presents_consistent"])
        self.assertGreater(health["ms_between_presents_bad_rows"], 500)


if __name__ == "__main__":
    unittest.main()
