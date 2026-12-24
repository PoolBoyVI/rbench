# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The newest seconds of a frame file that is still being written: one candle a second for the live view.

Only advlive.py uses it, on the thread of a request that asked for measured frames. A run whose page never asks
never makes a reader: nothing below runs then. The rules it keeps, so that it can never cost a run its frames:

- It only reads. The file is opened with OPEN_EXISTING and GENERIC_READ: it is never made, cut or changed.
- It shares everything: FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE. Without write sharing Windows would
  refuse the open while the recorder writes; without delete sharing nobody could remove or rename the file while
  the handle is open (Python's own open() cannot ask for that, so it is not used on Windows).
- The handle lives for one look: open, seek, read, close. A look reads at most MAX_LOOK_BYTES and takes at most
  MAX_LOOK_MS; what is left waits for the next look.
- Before any open the size is asked (os.stat, as the supervisor's own looks do). A file that is not there, holds
  only its header or has not grown is not opened. So the file is never touched before its writer has made it: the
  recorder makes it with its first row and says nothing when it cannot.
- A file that cannot be opened GIVE_UP_AFTER times in a row is left alone for the rest of the run (state "locked",
  or "unreadable" for another reason than sharing); so is one whose look took SLOW_LOOK_MS or longer (state
  "slow") and one with another header.
- It never raises.

A flight starts with begin(start ticks): the first look goes to the file's end, BACK_BYTES back, and takes the rows
from the flight's start on. A candle is one second counted from the flight's own start mark, of the swap chain with
the most rows since then, as the analysis chooses it; a frame belongs to the second its present ended in. It is
advchart.candle_of's answer with `s` and `len_s` added:

    {"s": 10.0, "len_s": 1.0, "n": 120, "min_ms": 6.346, "p25_ms": 6.9, "p50_ms": 7.2, "p75_ms": 7.6,
     "max_ms": 44.348, "mean_ms": 8.101, "never_shown": 0, "stutters": 1, "stutter_lost_ms": 37.1}

`stutters` and `stutter_lost_ms` are judged against the middle value so far: the middle of the medians of the
seconds read in this flight (the analysed chart judges by the zone's own median, which is not known before the
flight is over). Standard library only.
"""
import bisect
import ctypes
import os
import time

from . import stats

MAX_LOOK_BYTES = 262144         # a look reads this much at most: three seconds of rows at 300 frames a second
MAX_LOOK_MS = 5.0               # ... and takes this long at most; the time is looked at every ROWS_PER_CHECK rows
ROWS_PER_CHECK = 64
BACK_BYTES = 131072             # at a flight's start: this far back from the file's end (1.6 s at 300 frames a second)
MAX_BEHIND_BYTES = 1048576      # further behind than this (nobody asked for a while): go to the end again
GIVE_UP_AFTER = 3               # failed opens in a row
SLOW_LOOK_MS = 50.0             # a look as slow as this ends the reading for the run (a scanner reads along)
LAST_STRETCH_S = 0.5            # a last stretch shorter than this is left out

GENERIC_READ = 0x80000000
FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_SHARE_DELETE = 0x00000001, 0x00000002, 0x00000004
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
ERROR_FILE_NOT_FOUND, ERROR_PATH_NOT_FOUND = 2, 3
ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION = 32, 33
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_BOM = b"\xef\xbb\xbf"
_FINAL = ("locked", "unreadable", "slow")

_clock = time.perf_counter      # the clock of a look's budget and cost
_kernel32_kept = None


class Unreadable(Exception):
    """The file could not be read now. kind: "gone" (not there), "locked" (its writer shares it with nobody) or
    "other"."""

    def __init__(self, kind, detail=""):
        Exception.__init__(self, detail or kind)
        self.kind = kind


def _kernel32():
    """kernel32 with the four calls of a look, loaded once."""
    global _kernel32_kept
    if _kernel32_kept is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                         ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        kernel32.CreateFileW.restype = ctypes.c_void_p
        kernel32.SetFilePointerEx.argtypes = [ctypes.c_void_p, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetFilePointerEx.restype = ctypes.c_int
        kernel32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                      ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
        kernel32.ReadFile.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        _kernel32_kept = kernel32
    return _kernel32_kept


def read_shared(path, offset, count):
    """`count` bytes of a file from `offset` on (fewer at its end), read through a handle that shares reading,
    writing and deleting and is closed before this returns. Raises Unreadable."""
    if os.name != "nt":
        try:
            with open(path, "rb") as handle:        # no share modes here: a second reader is in nobody's way
                handle.seek(offset)
                return handle.read(count)
        except FileNotFoundError:
            raise Unreadable("gone") from None
        except OSError as error:
            raise Unreadable("other", str(error)) from None
    kernel32 = _kernel32()
    handle = kernel32.CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, None,
                                  OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if handle in (None, _INVALID_HANDLE):
        code = ctypes.get_last_error()
        kind = {ERROR_FILE_NOT_FOUND: "gone", ERROR_PATH_NOT_FOUND: "gone", ERROR_SHARING_VIOLATION: "locked",
                ERROR_LOCK_VIOLATION: "locked"}.get(code, "other")
        raise Unreadable(kind, "Windows error %d" % code)
    try:
        if not kernel32.SetFilePointerEx(handle, offset, None, 0):
            raise Unreadable("other", "Windows error %d" % ctypes.get_last_error())
        buffer = ctypes.create_string_buffer(count)
        done = ctypes.c_uint32(0)
        if not kernel32.ReadFile(handle, buffer, count, ctypes.byref(done), None):
            code = ctypes.get_last_error()
            raise Unreadable("locked" if code == ERROR_LOCK_VIOLATION else "other", "Windows error %d" % code)
        return buffer.raw[:done.value]
    finally:
        kernel32.CloseHandle(handle)


class _Chain:
    """What is kept of one swap chain while a flight is read."""

    __slots__ = ("address", "last", "rows", "second", "stamps", "times", "unseen", "whole_from", "past_end")

    def __init__(self, address):
        self.address = address      # its number: of two chains with as many rows the lower one is taken
        self.rows = 0               # its frames since the flight began
        self.past_end = False       # a row from after the flight's end was read
        self.forget()

    def forget(self):
        self.last = None            # the stamp of its newest row
        self.second = None          # the number of the second that is open
        self.stamps, self.times, self.unseen = [], [], []       # that second's frames: stamp, ms, never shown
        self.whole_from = None      # the first second every row of which was read


class FrameTail:
    """The reader of one run's frame file. state: "waiting" (nothing to read yet), "on", "locked", "unreadable",
    "slow"; the last three are final."""

    def __init__(self, path, pid, qpc_hz, max_bytes=MAX_LOOK_BYTES, max_ms=MAX_LOOK_MS, read=read_shared):
        self.path = path
        self._read = read
        self.state = "waiting"
        self.header_ok = None
        self.failed = 0
        self.stats = {"looks": 0, "opens": 0, "failed_opens": 0, "bytes": 0, "rows": 0, "candles": 0, "wall_ms": 0.0,
                      "cpu_ms": 0.0, "longest_look_ms": 0.0, "cut_short": 0, "jumps": 0}
        self.begin(None)
        try:
            # Loaded here, not with the module: a run whose page never asks for measured frames loads neither.
            from . import advchart, frames
            self._candle_of = advchart.candle_of
            self._header = ",".join(frames.V1_HEADER).encode("ascii")
            self._commas = len(frames.V1_HEADER) - 1
            self.pid = None if pid is None else str(int(pid)).encode("ascii")
            self.hz = float(qpc_hz)
            if not 0.0 < self.hz < float("inf"):
                raise ValueError("the counter's frequency must be a number above 0")
            self.step = max(1, int(round(self.hz)))     # one second in whole counter ticks
            self.max_bytes, self.max_s = int(max_bytes), max_ms / 1000.0
        except Exception:
            self.state = "unreadable"                   # nothing is ever looked at: the reader could not be made

    @property
    def final(self):
        return self.state in _FINAL

    @property
    def flying(self):
        """A flight was begun and its last stretch is not out yet."""
        return self.t0 is not None

    def begin(self, start_qpc):
        """A flight began at start_qpc: its second 0 starts there. Nothing is read here."""
        self.t0 = start_qpc
        self.end = None                     # the flight's end mark, once it is known: later rows are not its frames
        self.offset = None                  # set at the first look: the file's end, BACK_BYTES back
        self.skip_partial = False
        self.chains = {}                    # swap chain as the file names it -> _Chain; None for one left out
        self.medians = []                   # the medians of the seconds closed so far, ascending

    # ------------------------------------------------------------ one look

    def look(self):
        """The candles of the seconds that are complete now."""
        return self._timed(self._look)

    def finish(self, end_qpc):
        """The flight ended at end_qpc: what the file holds of it by now. Its last stretch is given only once a row
        from after the end mark was read, because only then every row of the flight is known to be in the file; until
        then `flying` stays true and finish is called again."""
        self.end = end_qpc
        return self._timed(self._finish)

    def _timed(self, work):
        kept = self.stats
        kept["looks"] += 1
        wall, cpu = _clock(), time.thread_time()
        try:
            found = [] if self.final or self.t0 is None else work(wall)
        except Exception:
            found, self.state = [], "unreadable"
        spent = (_clock() - wall) * 1000.0
        kept["wall_ms"] = round(kept["wall_ms"] + spent, 3)
        kept["cpu_ms"] = round(kept["cpu_ms"] + (time.thread_time() - cpu) * 1000.0, 3)
        if spent > kept["longest_look_ms"]:
            kept["longest_look_ms"] = round(spent, 3)
        if spent >= SLOW_LOOK_MS and not self.final:
            self.state = "slow"
        kept["candles"] += len(found)
        return found

    def _open_and_read(self, offset, count):
        """The bytes, or None when the file cannot be read now (the state says so once that is final)."""
        try:
            data = self._read(self.path, offset, count)
        except Unreadable as error:
            self.stats["failed_opens"] += 1
            if error.kind == "gone":
                self.state = "waiting"      # its writer may still make it
            else:
                self.failed += 1
                if self.failed >= GIVE_UP_AFTER:
                    self.state = "locked" if error.kind == "locked" else "unreadable"
            return None
        self.failed = 0
        self.stats["opens"] += 1
        self.stats["bytes"] += len(data)
        return data

    def _look(self, started):
        try:
            size = os.stat(self.path).st_size
        except OSError:
            return []
        header = self._header
        if size <= len(header) + len(_BOM) + 2:
            return []                       # not there yet, or only its header
        if self.header_ok is None:
            head = self._open_and_read(0, len(header) + len(_BOM))
            if head is None:
                return []
            if head.startswith(_BOM):
                head = head[len(_BOM):]
            self.header_ok = head[:len(header)] == header
            if not self.header_ok:
                self.state = "unreadable"
                return []
        if self.offset is None or size - self.offset > MAX_BEHIND_BYTES:
            if self.offset is not None:
                self.stats["jumps"] += 1
                for chain in self.chains.values():
                    if chain is not None:
                        chain.forget()      # the seconds between are not shown
            # One byte more: when the file ends with a line break just now, that break ends the piece left out.
            self.offset, self.skip_partial = max(len(header), size - 1 - BACK_BYTES), True
        if size <= self.offset:
            return []
        data = self._open_and_read(self.offset, min(size - self.offset, self.max_bytes))
        if not data:
            return []
        self.state = "on"
        if self.skip_partial:
            first = data.find(b"\n")
            if first < 0:
                return []
            self.offset += first + 1
            data = data[first + 1:]
            self.skip_partial = False
        end = data.rfind(b"\n")
        if end < 0:
            return []                       # not one whole row yet
        closed, used = [], 0
        for number, line in enumerate(data[:end].split(b"\n")):
            if number and number % ROWS_PER_CHECK == 0 and _clock() - started > self.max_s:
                self.stats["cut_short"] += 1
                break
            used += len(line) + 1
            self._row(line, closed)
        self.offset += used
        return closed

    def _chain(self, name):
        """The state of the swap chain a row names; None for a row without one, as the analysis leaves it out."""
        try:
            address = int(name, 16)
        except ValueError:
            address = 0
        return _Chain(address) if address else None

    def _row(self, line, closed):
        if line.count(b",") != self._commas:
            return                                  # not a row of 20 fields
        head = line.split(b",", 7)                  # the first seven fields and the last one, nothing between
        if self.pid is not None and head[1] != self.pid:
            return
        try:
            stamp = int(line[line.rindex(b",") + 1:])
        except ValueError:
            return
        chain = self.chains.get(head[2], False)
        if chain is False:
            chain = self.chains[head[2]] = self._chain(head[2])
        if chain is None:
            return
        self.stats["rows"] += 1
        before = chain.last
        if before is not None and stamp <= before:
            return                                  # out of order: no frame time that could be trusted
        chain.last = stamp
        if before is None:
            # The first row read of a swap chain has no frame time. Inside the flight it says that the reading began
            # in the middle of that second.
            if stamp > self.t0:
                chain.whole_from = (stamp - self.t0) // self.step + 1
            return
        if self.end is not None and stamp > self.end:
            chain.past_end = True
            return                                  # after the flight
        if stamp <= self.t0:
            return                                  # before the flight
        if chain.whole_from is None:
            chain.whole_from = 0                    # a row from before the flight was read: second 0 is whole
        second = (stamp - self.t0) // self.step
        if chain.second is not None and second != chain.second:
            self._close(chain, closed, 1.0)
        chain.second = second
        chain.rows += 1
        chain.stamps.append(stamp)
        chain.times.append((stamp - before) * 1000.0 / self.hz)
        chain.unseen.append(0 if head[6] == b"0" else 1)

    def _busiest(self):
        """The swap chain with the most frames since the flight began; None before the first frame."""
        best = None
        for chain in self.chains.values():
            if chain is not None and chain.rows and (
                    best is None or (chain.rows, -chain.address) > (best.rows, -best.address)):
                best = chain
        return best

    def _close(self, chain, closed, len_s):
        """The open second of a swap chain is over. It gives a candle when the chain is the busiest one and every
        row of the second was read."""
        second, times, unseen = chain.second, chain.times, chain.unseen
        chain.second, chain.stamps, chain.times, chain.unseen = None, [], [], []
        if not times or chain.whole_from is None or second < chain.whole_from or chain is not self._busiest():
            return
        bisect.insort(self.medians, stats.nearest_rank(sorted(times), 0.5))
        candle = self._candle_of(times, sum(unseen), self.medians[(len(self.medians) - 1) // 2])
        candle["s"], candle["len_s"] = float(second), round(len_s, 3)
        closed.append(candle)

    def _finish(self, started):
        end = self.end
        if end is None:
            return self._look(started)
        for chain in self.chains.values():
            # Rows that were read before the end mark was known and lie after it are not the flight's.
            while chain is not None and chain.stamps and chain.stamps[-1] > end:
                chain.stamps.pop(), chain.times.pop(), chain.unseen.pop()
                chain.rows -= 1
                chain.past_end = True
        closed = self._look(started)
        if self.final:
            return closed
        chain = self._busiest()
        if chain is None:
            if any(other is not None and other.past_end for other in self.chains.values()):
                self.t0 = None              # rows from after the flight, and none of it
            return closed
        if chain.past_end:
            if chain.second is not None and chain.times:
                left = end - self.t0 - chain.second * self.step     # from the open second's start to the end mark
                if left >= self.step:
                    self._close(chain, closed, 1.0)
                elif left >= LAST_STRETCH_S * self.step:
                    self._close(chain, closed, left / self.hz)
            self.t0 = None
        return closed
