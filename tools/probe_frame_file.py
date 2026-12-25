# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Can a second program read presentmon-frames.csv while PresentMon records, and in which steps does it grow?

    python tools\probe_frame_file.py <path of presentmon-frames.csv> [seconds, default 30]

Run it on the PC while a run flies, from a second, normal (not elevated) prompt. The frame file lies here:

    direct capture:   <run folder>\presentmon-frames.csv
    capture helper:   %ProgramData%\rbench\capture\<capture id>\presentmon-frames.csv

It only reads, changes nothing and needs no administrator rights. Four times a second it asks for the file's
size (as rbench does already). Once a second it tries to open the file for reading in three ways and reads the
bytes that are new. It never creates the file and never keeps it open: each try opens, reads and closes.

At the end it prints a short account: how the file grew, and for each way to open it YES, NO or SOMETIMES with
Windows' own error number, the whole rows read and the slowest try. The account names the file without its
folder, so it can be pasted anywhere as it is.

What it found on a real PC, during a flight with direct capture: the file grew all the while, and not one try to
open it succeeded in any of the three ways (sharing violation: the writer keeps the file for itself). So rbench
does not read the frame file while it is recorded, and the Advanced tab's Live view shows measured frames
during a run in fake mode only (rbench\advlive.py). This probe stays for a later recorder that may share its file.

Standard library only; runs on Python 3.12 and later. The exit code is 0 when the file was looked at, 1 when it
was never there, 2 when the command was not understood.
"""
import ctypes
import math
import os
import sys
import time

WINDOWS = os.name == "nt"
GENERIC_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL = 0x80000000, 3, 0x80
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
INVALID_HANDLE = ctypes.c_void_p(-1).value
ERRORS = {2: "the file does not exist", 3: "the folder does not exist", 5: "access denied (rights)",
          32: "sharing violation: the writer keeps the file for itself",
          33: "lock violation: the writer has locked this part of the file"}
DEFAULT_SECONDS = 30.0
TRY_EVERY = 4               # looks: with the usual pause that is one try a second
MOST_BYTES = 1 << 20        # read in one try at most
BLOCK_BYTES = 512           # a common part of all steps from this size on is taken for a block size
BLOCK_STEPS = 3             # ... but only when the file grew at least this often: one step proves nothing

_kernel = None


def _kernel32():
    global _kernel
    if _kernel is None:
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
        _kernel = kernel32
    return _kernel


def why(error):
    """An OSError in words that hold no path."""
    return "%s (errno %s, winerror %s)" % (type(error).__name__, error.errno, getattr(error, "winerror", None))


def open_like_python(path, offset, most):
    """The plain way: (the bytes read, None) or (None, why not)."""
    try:
        with open(path, "rb") as handle:
            handle.seek(offset)
            return handle.read(most), None
    except OSError as error:
        return None, why(error)


def open_with_share(path, share, offset, most):
    """CreateFileW with the share mode given: the only way to see Windows' own error number."""
    kernel32 = _kernel32()
    handle = kernel32.CreateFileW(path, GENERIC_READ, share, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
    if handle in (None, INVALID_HANDLE):
        code = ctypes.get_last_error()
        return None, "error %d: %s" % (code, ERRORS.get(code, "see Windows' list of error codes"))
    try:
        if not most:
            return b"", None
        if not kernel32.SetFilePointerEx(handle, offset, None, 0):
            return None, "opened, but the place to read from was refused with error %d" % ctypes.get_last_error()
        buffer = ctypes.create_string_buffer(most)
        done = ctypes.c_uint32()
        if not kernel32.ReadFile(handle, buffer, most, ctypes.byref(done), None):
            code = ctypes.get_last_error()
            return None, "opened, but reading failed with error %d%s" % (
                code, ": " + ERRORS[code] if code in ERRORS else "")
        return buffer.raw[:done.value], None
    finally:
        kernel32.CloseHandle(handle)


def ways_for(path):
    """The ways to open the file on this PC: [(name, function(offset, most))]."""
    ways = [("python open(path, 'rb')", lambda offset, most: open_like_python(path, offset, most))]
    if WINDOWS:
        every = SHARE_READ | SHARE_WRITE | SHARE_DELETE
        ways += [("CreateFile, share read+write+delete",
                  lambda offset, most: open_with_share(path, every, offset, most)),
                 ("CreateFile, share read+write",
                  lambda offset, most: open_with_share(path, SHARE_READ | SHARE_WRITE, offset, most))]
    return ways


def fresh_record():
    return {"tries": 0, "opened": 0, "bytes": 0, "rows": 0, "errors": {}, "worst_ms": 0.0}


def verdict(record):
    """One word for one way to open: every try opened, none did, or some did."""
    if not record["tries"]:
        return "NOT TRIED"
    if record["opened"] and not record["errors"]:
        return "YES"
    if record["errors"] and not record["opened"]:
        return "NO"
    return "SOMETIMES"


def growth_lines(sizes, steps):
    """The account of the file's size: sizes is [(second, bytes)], steps [(bytes grown, seconds since the growth
    before or None for the first)]."""
    took = sizes[-1][0] - sizes[0][0]
    grew = sizes[-1][1] - sizes[0][1]
    lines = ["size: %d -> %d bytes in %.1f s (%.1f kB a second)"
             % (sizes[0][1], sizes[-1][1], took, grew / 1000.0 / max(0.001, took))]
    if not steps:
        return lines + ["the size did not change: nothing was written to the file during the look"]
    amounts = sorted(step for step, _ in steps)
    waits = sorted(wait for _, wait in steps if wait)
    if len(steps) == 1:
        lines.append("it grew once, by %d bytes" % amounts[0])
    else:
        between = "%.2f s in the middle, %.2f s at most" % (waits[len(waits) // 2], waits[-1]) if waits else "-"
        lines.append("it grew %d times: by %d bytes at least, %d in the middle, %d at most; %s between two growths"
                     % (len(steps), amounts[0], amounts[len(amounts) // 2], amounts[-1], between))
    common = 0
    for amount in amounts:
        common = math.gcd(common, amount)
    if len(amounts) < BLOCK_STEPS:
        lines.append("  too few steps to say whether the writer hands over whole blocks")
    elif common >= BLOCK_BYTES:
        lines.append("  every step is a multiple of %d bytes: the writer hands over whole blocks, so the file's end "
                     "can stand inside a row" % common)
    else:
        lines.append("  the steps share no block size (largest common part %d bytes): rows are written as they come"
                     % common)
    return lines


def way_line(name, record):
    return ("%-38s %s: opened %d of %d tries, %d bytes and %d whole rows read, slowest try %.1f ms%s"
            % (name, verdict(record), record["opened"], record["tries"], record["bytes"], record["rows"],
               record["worst_ms"], "".join("; %d x %s" % (count, text) for text, count in record["errors"].items())))


def main(argv, pause=0.25):
    """Look at the file for the seconds asked and print the account. `pause` is the wait between two looks."""
    if not argv:
        print(__doc__)
        return 2
    if argv[0] in ("--help", "-h", "-?", "/?", "/h", "help"):
        # Asked for by name, the text is the answer: no file of that name is looked at for half a minute.
        print(__doc__)
        return 0
    path = argv[0]
    try:
        seconds = float(argv[1]) if len(argv) > 1 else DEFAULT_SECONDS
    except ValueError:
        print("the seconds must be a number, not %r" % argv[1])
        return 2
    name = os.path.basename(path) or path
    ways = ways_for(path)
    results = {way_name: fresh_record() for way_name, _ in ways}
    offsets = {way_name: None for way_name, _ in ways}
    cut = {way_name: False for way_name, _ in ways}
    sizes, steps, last_size, grown_at = [], [], None, None
    refused = {}                # why the size could not be asked -> at how many looks
    print("looking at %s for %g seconds ..." % (name, seconds), flush=True)
    started = time.perf_counter()
    look = 0
    while True:
        now = time.perf_counter() - started
        size, there = None, True
        try:
            size = os.stat(path).st_size
        except FileNotFoundError:
            there = False
        except OSError as error:
            refused[why(error)] = refused.get(why(error), 0) + 1
        if size is not None:
            sizes.append((now, size))
            if last_size is not None and size != last_size:
                steps.append((size - last_size, now - grown_at if grown_at is not None else None))
                grown_at = now
            last_size = size
        if look % TRY_EVERY == 0 and there:
            for way_name, way in ways:
                record = results[way_name]
                if size is None:
                    offset, most = 0, 0             # the size is not known: the try shows only whether it opens
                else:
                    if offsets[way_name] is None or size < offsets[way_name]:
                        # Begin at the file's end, so that only what is new is read; one byte back, because that
                        # byte tells whether the end is a row's end.
                        offsets[way_name], cut[way_name] = max(0, size - 1), size > 0
                    offset, most = offsets[way_name], min(size - offsets[way_name], MOST_BYTES)
                record["tries"] += 1
                began = time.perf_counter()
                data, problem = way(offset, most)
                record["worst_ms"] = max(record["worst_ms"], (time.perf_counter() - began) * 1000.0)
                if problem:
                    record["errors"][problem] = record["errors"].get(problem, 0) + 1
                    continue
                record["opened"] += 1
                if size is None:
                    continue
                whole = data.rfind(b"\n") + 1
                rows = data[:whole].count(b"\n")
                if cut[way_name] and whole:
                    # The first row end closes a row that began before the look: neither that byte from before
                    # nor that row is counted.
                    cut[way_name] = False
                    record["bytes"] -= 1
                    rows -= 1
                record["bytes"] += whole
                record["rows"] += rows
                offsets[way_name] += whole
        look += 1
        if time.perf_counter() - started >= seconds:
            break
        time.sleep(pause)
    print("file: %s" % name)
    if not sizes and not refused:
        print("the file was never there: no frame has reached PresentMon yet, or the path is wrong")
        return 1
    for words, count in refused.items():
        print("the size could not be asked at %d of %d looks: %s" % (count, look, words))
    for line in growth_lines(sizes, steps) if sizes else ():
        print(line)
    for way_name, _ in ways:
        print(way_line(way_name, results[way_name]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
