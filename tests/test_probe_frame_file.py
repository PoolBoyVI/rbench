# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""tools/probe_frame_file.py: the probe for a real PC only reads, counts what was written while it looked, and
says in one word per way whether a growing frame file can be opened beside its writer."""
import contextlib
import ctypes
import importlib.util
import io
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEAD = b"Application,ProcessID,MsBetweenPresents\r\n"
ROW = b"game.exe,4242,16.667\r\n"
PLAIN = "python open(path, 'rb')"


def load_tool():
    spec = importlib.util.spec_from_file_location("probe_frame_file",
                                                  os.path.join(REPO, "tools", "probe_frame_file.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


probe = load_tool()


def run(argv, **more):
    """(exit code, the lines printed) of one look."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = probe.main(argv, **more)
    return code, out.getvalue().splitlines()


def line_of(lines, start):
    found = [line for line in lines if line.startswith(start)]
    if len(found) != 1:
        raise AssertionError("%d lines begin with %r in %r" % (len(found), start, lines))
    return found[0]


def way_lines(lines):
    return [line for line in lines if line.startswith((PLAIN, "CreateFile"))]


class Clock:
    """A made-up clock in place of the probe's: every wait takes exactly its length and lets the writer write."""

    def __init__(self, on_wait):
        self.now, self.waits, self.on_wait = 100.0, 0, on_wait

    def perf_counter(self):
        return self.now

    def sleep(self, seconds):
        self.waits += 1
        self.now += seconds
        self.on_wait(self.waits)


class TempDir(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="rbench-probe-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "presentmon-frames.csv")

    def write(self, data, mode="wb"):
        with open(self.path, mode) as handle:
            handle.write(data)

    def content(self):
        with open(self.path, "rb") as handle:
            return handle.read()


class OnePc(TempDir):

    def test_a_path_that_is_not_there(self):
        code, lines = run([self.path, "0.1"], pause=0.02)
        self.assertEqual(code, 1)
        self.assertTrue(line_of(lines, "the file was never there"), lines)
        self.assertEqual(os.listdir(self.dir), [], "the probe makes no file")

    def test_a_file_that_grows_while_it_is_read(self):
        self.write(HEAD)
        written, stop = [HEAD], threading.Event()

        def writer():
            with open(self.path, "ab", buffering=0) as handle:
                while not stop.is_set():
                    handle.write(ROW)
                    written.append(ROW)
                    stop.wait(0.005)

        thread = threading.Thread(target=writer, daemon=True)
        thread.start()
        try:
            code, lines = run([self.path, "0.5"], pause=0.02)
        finally:
            stop.set()
            thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertEqual(code, 0, lines)
        self.assertTrue(line_of(lines, "size: "), lines)
        self.assertIn(" YES: ", line_of(lines, PLAIN))
        if os.name == "nt":                          # the two ways that show Windows' own error number
            self.assertEqual(len(way_lines(lines)), 3, lines)
        for line in way_lines(lines):
            self.assertIn(" YES: ", line)
        self.assertEqual(self.content(), b"".join(written), "the probe only reads")
        self.assertEqual(os.listdir(self.dir), ["presentmon-frames.csv"])
        self.assertEqual(line_of(lines, "file: "), "file: presentmon-frames.csv")
        self.assertNotIn(self.dir, "\n".join(lines), "the account can be pasted anywhere: it names no folder")

    def test_a_file_that_does_not_change(self):
        self.write(HEAD + ROW)
        code, lines = run([self.path, "0.1"], pause=0.02)
        self.assertEqual(code, 0, lines)
        self.assertTrue(line_of(lines, "the size did not change"), lines)
        for line in way_lines(lines):                # it was opened all the same: that is the question
            self.assertIn(" YES: ", line)
            self.assertIn("0 bytes and 0 whole rows read", line)
        self.assertEqual(self.content(), HEAD + ROW)

    def test_a_size_that_cannot_be_asked(self):
        """A folder the prompt may not look into: the account says so and still shows whether the file opens."""
        self.write(HEAD + ROW)
        refusal = PermissionError(13, "Permission denied")
        with mock.patch.object(probe.os, "stat", side_effect=refusal):
            code, lines = run([self.path, "0"])
        self.assertEqual(code, 0, lines)
        self.assertEqual(line_of(lines, "the size could not be asked"),
                         "the size could not be asked at 1 of 1 looks: PermissionError (errno 13, winerror %s)"
                         % getattr(refusal, "winerror", None))
        self.assertEqual([line for line in lines if line.startswith(("size: ", "the file was never there"))], [])
        self.assertIn(" YES: opened 1 of 1 tries, 0 bytes and 0 whole rows read", line_of(lines, PLAIN))
        self.assertEqual(self.content(), HEAD + ROW)

    def test_one_look_without_a_wait(self):
        self.write(b"")
        clock = Clock(lambda number: None)
        with mock.patch.object(probe, "time", clock):
            code, lines = run([self.path, "0"])
        self.assertEqual(clock.waits, 0)
        self.assertEqual(code, 0, lines)
        self.assertIn(" YES: opened 1 of 1 tries, 0 bytes and 0 whole rows read", line_of(lines, PLAIN))

    def test_the_command_is_not_understood(self):
        code, lines = run([])
        self.assertEqual(code, 2)
        self.assertIn("probe_frame_file.py <path of presentmon-frames.csv>", "\n".join(lines))
        code, lines = run([self.path, "soon"])
        self.assertEqual((code, lines), (2, ["the seconds must be a number, not 'soon'"]))
        self.assertEqual(os.listdir(self.dir), [])

    def test_asked_for_help_it_prints_its_text_and_looks_at_nothing(self):
        """--help is no file: before, it was looked at for 30 seconds and then called "never there"."""
        for word in ("--help", "-h", "/?", "-?", "/h", "help"):
            with self.subTest(word=word), mock.patch.object(probe.time, "sleep",
                                                            side_effect=AssertionError("it waits")):
                code, lines = run([word])
                self.assertEqual(code, 0)
                self.assertEqual("\n".join(lines).strip(), probe.__doc__.strip())
                self.assertEqual(run([word, "30"])[0], 0)
        self.assertIn("python tools\\probe_frame_file.py <path of presentmon-frames.csv> [seconds, default 30]",
                      probe.__doc__)

    @unittest.skipUnless(os.name == "nt", "Windows' file sharing")
    def test_a_file_its_writer_keeps_for_itself(self):
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = ctypes.c_void_p
        # opened for writing, shared with nobody, always a new file
        handle = ctypes.c_void_p(kernel32.CreateFileW(self.path, 0x40000000, 0, None, 2, 0x80, None))
        self.assertNotEqual(handle.value, ctypes.c_void_p(-1).value)
        try:
            done = ctypes.c_uint32()
            self.assertTrue(kernel32.WriteFile(handle, HEAD + ROW, len(HEAD + ROW), ctypes.byref(done), None))
            code, lines = run([self.path, "0"])
        finally:
            kernel32.CloseHandle(handle)
        self.assertEqual(code, 0, lines)
        self.assertEqual(len(way_lines(lines)), 3, lines)
        for line in way_lines(lines):
            self.assertIn(" NO: opened 0 of 1 tries, 0 bytes and 0 whole rows read", line)
        for line in way_lines(lines)[1:]:
            self.assertIn("; 1 x error 32: sharing violation: the writer keeps the file for itself", line)
        self.assertEqual(self.content(), HEAD + ROW)


class Counted(TempDir):
    """Ten looks on a made-up clock (a quarter of a second each, to 2.25 s for the 2.1 s asked), a try at the
    first, the fifth and the ninth; the writer writes in every wait."""

    def look(self, on_wait):
        clock = Clock(on_wait)
        with mock.patch.object(probe, "time", clock):
            code, lines = run([self.path, "2.1"], pause=0.25)
        self.assertEqual((code, clock.waits), (0, 9), lines)
        return lines

    def test_rows_written_after_a_whole_row(self):
        self.write(HEAD)
        lines = self.look(lambda number: self.write(ROW, "ab"))
        for line in way_lines(lines):
            self.assertIn(" YES: opened 3 of 3 tries, 176 bytes and 8 whole rows read", line)
        self.assertTrue(line_of(lines, "size: %d -> %d bytes in " % (len(HEAD), len(HEAD) + 9 * len(ROW))), lines)
        self.assertTrue(line_of(lines, "it grew 9 times: by 22 bytes at least, 22 in the middle, 22 at most; "
                                       "0.25 s in the middle, 0.25 s at most between two growths"), lines)
        self.assertTrue(line_of(lines, "  the steps share no block size (largest common part 22 bytes)"), lines)
        self.assertEqual(self.content(), HEAD + 9 * ROW)

    def test_the_rest_of_a_row_that_began_before_the_look_is_no_whole_row(self):
        self.write(HEAD + ROW[:-4])
        lines = self.look(lambda number: self.write((ROW[-4:] if number == 1 else b"") + ROW, "ab"))
        for line in way_lines(lines):                # 4 + 8 x 22 bytes were new at the ninth look; 8 rows were whole
            self.assertIn(" YES: opened 3 of 3 tries, 180 bytes and 8 whole rows read", line)
        self.assertTrue(line_of(lines, "it grew 9 times: by 22 bytes at least, 22 in the middle, 26 at most; "), lines)

    def test_a_row_that_is_not_ended_yet_is_left_for_the_next_try(self):
        self.write(HEAD)
        thirds = [ROW[:7], ROW[7:15], ROW[15:]]
        lines = self.look(lambda number: self.write(thirds[(number - 1) % 3], "ab"))
        for line in way_lines(lines):                # at each later try one row is whole and the next has begun
            self.assertIn(" YES: opened 3 of 3 tries, 44 bytes and 2 whole rows read", line)
        self.assertEqual(self.content(), HEAD + 3 * ROW)

    def test_a_file_that_comes_during_the_look(self):
        def writer(number):
            if number >= 2:
                self.write(HEAD if number == 2 else ROW, "ab")

        lines = self.look(writer)
        for line in way_lines(lines):                # there at the fifth look, with its head and two rows
            self.assertIn(" YES: opened 2 of 2 tries, 88 bytes and 4 whole rows read", line)
        self.assertTrue(line_of(lines, "size: %d -> " % len(HEAD)), lines)


class Words(unittest.TestCase):

    def record(self, **changed):
        return dict(probe.fresh_record(), **changed)

    def test_the_word_for_each_way(self):
        refused = {"error 32: sharing violation: the writer keeps the file for itself": 3}
        self.assertEqual(probe.verdict(self.record()), "NOT TRIED")
        self.assertEqual(probe.verdict(self.record(tries=3, opened=3)), "YES")
        self.assertEqual(probe.verdict(self.record(tries=3, errors=refused)), "NO")
        self.assertEqual(probe.verdict(self.record(tries=4, opened=1, errors=refused)), "SOMETIMES")
        self.assertEqual(
            probe.way_line("CreateFile, share read+write", self.record(tries=4, opened=1, bytes=4096, rows=17,
                                                                       worst_ms=0.26, errors=refused)),
            "CreateFile, share read+write           SOMETIMES: opened 1 of 4 tries, 4096 bytes and 17 whole rows "
            "read, slowest try 0.3 ms; 3 x error 32: sharing violation: the writer keeps the file for itself")

    def test_the_steps(self):
        blocks = probe.growth_lines([(0.0, 4096), (1.0, 20480)], [(4096, None), (8192, 0.25), (4096, 0.5)])
        self.assertEqual(blocks[0], "size: 4096 -> 20480 bytes in 1.0 s (16.4 kB a second)")
        self.assertEqual(blocks[1], "it grew 3 times: by 4096 bytes at least, 4096 in the middle, 8192 at most; "
                                    "0.50 s in the middle, 0.50 s at most between two growths")
        self.assertEqual(blocks[2], "  every step is a multiple of 4096 bytes: the writer hands over whole blocks, "
                                    "so the file's end can stand inside a row")
        once = probe.growth_lines([(0.0, 0), (1.0, 4096)], [(4096, None)])
        self.assertEqual(once[1:], ["it grew once, by 4096 bytes",
                                    "  too few steps to say whether the writer hands over whole blocks"])
        self.assertEqual(probe.growth_lines([(0.0, 10), (1.0, 10)], []),
                         ["size: 10 -> 10 bytes in 1.0 s (0.0 kB a second)",
                          "the size did not change: nothing was written to the file during the look"])

    def test_an_error_names_no_path(self):
        try:
            open(os.path.join(REPO, "tests", "no-such-folder", "frames.csv"), "rb")
        except OSError as error:
            words = probe.why(error)
        self.assertTrue(words.startswith("FileNotFoundError (errno 2, winerror "), words)
        self.assertNotIn("no-such-folder", words)


if __name__ == "__main__":
    unittest.main()
