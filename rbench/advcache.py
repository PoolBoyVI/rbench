# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The frames of a run in a compact file of the cache folder, for the Advanced tab.

    <data root>\cache\advanced\frames\<run id>.rbfc
        8 bytes   b"RBFRAME1"     the 1 is the file form's version; another start means "no cache"
        4 bytes   n, the head's length, little-endian unsigned
        n bytes   the head: one JSON object, ASCII (schema rbench-frame-cache-1)
        8 x F     the counter stamp of every present of the chosen swap chain, in file order, ascending:
                  little-endian signed 64-bit
        F bytes   one byte per present: 1 = never shown (PresentMon's Dropped is not 0), 0 = shown
        4 bytes   zlib.crc32 of everything before, little-endian unsigned

The file holds every frame of the capture: loading, the waits between flights, both laps. Its head carries the
figures of every pass that need every frame (stutters, time lost to stutters, unevenness, the longest frames).
Everything under cache\advanced is safe to delete and is made again on demand; nothing is added to a run folder.

    get(cache folder, run folder)    the run's Frames: from its cache file, else by a first reading of its frame
                                     file (build), which writes the cache file
    load(...)                        only from the cache: None when the run was not read, or when its frame file,
                                     its events or its plan in run.json are no longer what the cache was made from
    keep(cfg, run folder)            for the end of a run's analysis, so that the page can show the run at once

A first reading is the one heavy thing here (about half a second for a long flight). There is one at a time, a run
that still flies is never read, and the page's routes ask get(..., may_read=False) while a benchmark runs: Busy
then says in a sentence why there is nothing to show yet. A cache file that is damaged or was made by another
version of the figures is as good as none and is written anew. Standard library only.
"""
import array
import json
import os
import struct
import sys
import threading
import zlib

from . import __version__, fileio, frames, lock, paths, report, scenario, stats

SCHEMA = "rbench-frame-cache-1"
MAGIC = b"RBFRAME1"
SUFFIX = ".rbfc"
FIGURES = 1                         # raised when a figure of a pass changes its formula: older files are stale then
MAX_BYTES = 300 * 1024 * 1024       # of the folder frames\; the files used longest ago go first
TRIM_TO = 0.9                       # a trim goes down to this share of MAX_BYTES, so that not every build trims
SPARK_POINTS = 12                   # the tiny line of a pass: the median frame time of each twelfth of its window
WORST_KEPT = 10                     # the longest frames of a pass that the head keeps
FRAMES_NAME = "presentmon-frames.csv"
EVENTS_NAME = "scenario.jsonl"
NO_FRAME_FILE = "This run has no frame file, so there are no frames to show."
NO_CLOCK = "This run's files do not say how fast its clock ran, so its frames cannot be placed in time."
STILL_FLOWN = "This run is still being flown. Its frames can be shown when it has ended."
STAMP_TOO_LARGE = "a time stamp of the capture file is too large"
READING_ANOTHER = "rbench is reading the frames of another run"
HELD_BACK = ("rbench has not read this run's frames yet, and it does not read them while a benchmark runs. They can "
             "be shown when the benchmark has finished.")

# One first reading at a time: two would fight for the disk and each hold a whole frame file's rows in memory.
_reading = threading.Lock()
# (the cache file's path, Frames) of the last reading whose cache file could not be written. One run, until the
# next reading: without it every request for that run would read its frame file again.
_unwritten = None


class Busy(Exception):
    """A frame file would have to be read now and may not be (api.translate answers 409 by the class's name)."""


class NotFound(Exception):
    """The run has no frames that could be shown (404 by the class's name)."""


class Frames:
    """The frames of one run: header (the file's head, a dict), qpc (array "q": every present's stamp), never
    (bytes: 1 where the present was never shown), hz, passes (the head's list), usable."""

    def __init__(self, header, qpc, never):
        self.header, self.qpc, self.never = header, qpc, never
        self.hz = header["qpc_hz"]
        self.passes = header["passes"]
        self.usable = bool(header["usable"])

    def pass_entry(self, number):
        """The head's entry of a pass, or None."""
        for entry in self.passes:
            if entry["pass"] == number:
                return entry
        return None


# ---------------------------------------------------------------- what a cache is made from

def _stat(path):
    try:
        found = os.stat(path)
    except OSError:
        return None
    return [found.st_size, found.st_mtime_ns]


def _load_json(path):
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _positive(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _run_passes(run):
    found = run.get("passes")
    return [entry for entry in found if isinstance(entry, dict)] if isinstance(found, list) else []


def plan_of(run):
    """What a cache takes from run.json and nothing else of it, so that a new label leaves the cache fresh: the
    runner's process id, the counter's frequency and of each pass [pass, zone, name, seconds, measured]."""
    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    passes = [[entry.get("pass"), entry.get("zone"), entry.get("name"), entry.get("seconds"),
               bool(entry.get("measured", True))] for entry in _run_passes(run)]
    return {"process_id": _positive(runner.get("process_id")), "qpc_hz": _positive(run.get("qpc_hz")),
            "passes": passes}


def made_from(run_dir, run):
    """The key of a cache: [size, st_mtime_ns] of the frame file and of scenario.jsonl (None for one that is not
    there), read with os.stat, and the plan of run.json."""
    return {"frames": _stat(os.path.join(run_dir, FRAMES_NAME)), "events": _stat(os.path.join(run_dir, EVENTS_NAME)),
            "plan": plan_of(run)}


def path_of(cache_dir, run_id):
    return os.path.join(cache_dir, "frames", run_id + SUFFIX)


# ---------------------------------------------------------------- the file

def _head_of(data):
    """(head, where the stamps begin) of a file's first bytes, or None when they are not this version's head."""
    if len(data) < 12 or data[:8] != MAGIC:
        return None
    (length,) = struct.unpack("<I", data[8:12])
    if len(data) < 12 + length:
        return None
    try:
        header = json.loads(data[12:12 + length].decode("ascii"))
    except ValueError:
        return None
    if not isinstance(header, dict) or header.get("schema") != SCHEMA or header.get("figures") != FIGURES:
        return None
    return header, 12 + length


def read_header(path):
    """Only the head of a cache file (the first 12 bytes, then the head), or None when the file is not there or
    its start is not this version's. The check sum is not looked at: read_file does that."""
    try:
        with open(path, "rb") as handle:
            start = handle.read(12)
            if len(start) < 12 or start[:8] != MAGIC:
                return None
            start += handle.read(struct.unpack("<I", start[8:12])[0])
    except OSError:
        return None
    found = _head_of(start)
    return found[0] if found else None


def read_file(path):
    """The Frames of a cache file, or None when it is not there or not whole: a wrong start, a wrong length, a
    wrong check sum, another schema or another FIGURES. Such a file is as good as none. Never raises."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    if len(data) < 16 or zlib.crc32(data[:-4]) != struct.unpack("<I", data[-4:])[0]:
        return None
    found = _head_of(data)
    if found is None:
        return None
    header, begin = found
    count = header.get("frames")
    if not isinstance(count, int) or isinstance(count, bool) or count < 0 or len(data) != begin + 9 * count + 4:
        return None
    qpc = array.array("q")
    qpc.frombytes(data[begin:begin + 8 * count])
    if sys.byteorder == "big":
        qpc.byteswap()
    try:
        return Frames(header, qpc, data[begin + 8 * count:-4])
    except (KeyError, TypeError):
        return None


def write_file(path, header, qpc, never):
    """Write a cache file in one step (a .tmp file beside it, then fileio.replace); its folder is made when it is
    not there. header["frames"] must be the number of stamps: read_file checks the file's length with it."""
    text = json.dumps(header, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    stamps = array.array("q", qpc)
    if sys.byteorder == "big":
        stamps.byteswap()
    body = MAGIC + struct.pack("<I", len(text)) + text + stamps.tobytes() + bytes(never)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temporary = path + ".tmp"
    with open(temporary, "wb") as handle:
        handle.write(body + struct.pack("<I", zlib.crc32(body)))
    fileio.replace(temporary, path)


# ---------------------------------------------------------------- reading a run's frames

def _pass_figures(qpc, never, entry, hz):
    """The figures of one pass that need every frame. Its frames are the presents lo + 1 to hi - 1 (both presents
    inside the window, as stats.zone_figures counts them); presents and never_shown count lo to hi - 1, so that
    never_shown / presents is results.json's dropped_share."""
    lo, hi = entry["lo"], entry["hi"]
    start, end = entry["start_qpc"], entry["end_qpc"]
    times = [(qpc[index] - qpc[index - 1]) * 1000.0 / hz for index in range(lo + 1, hi)]
    out = {"frames": len(times), "presents": hi - lo, "never_shown": sum(never[lo:hi]), "median_ms": None,
           "p25_ms": None, "p50_ms": None, "p75_ms": None, "unevenness_pct": None, "stutters": None,
           "stutter_lost_ms": None, "stutter_longest_ms": None, "stutter_over_ms": None,
           "spark_ms": [None] * SPARK_POINTS, "worst": []}
    if not times:
        return out
    ordered = sorted(times)
    found = stats.stutter_figures(times)
    out.update(found)
    out.update(p25_ms=stats.nearest_rank(ordered, 0.25), p50_ms=stats.nearest_rank(ordered, 0.5),
               p75_ms=stats.nearest_rank(ordered, 0.75), unevenness_pct=stats.unevenness_pct(ordered),
               stutter_over_ms=stats.stutter_over_ms(found["median_ms"]))
    slices = [[] for _ in range(SPARK_POINTS)]
    length = max(1, end - start)
    for index, value in zip(range(lo + 1, hi), times):
        slices[min(SPARK_POINTS - 1, (qpc[index] - start) * SPARK_POINTS // length)].append(value)
    out["spark_ms"] = [round(stats.nearest_rank(sorted(values), 0.5), 2) if values else None for values in slices]
    longest = sorted(range(len(times)), key=lambda place: (-times[place], place))[:WORST_KEPT]
    out["worst"] = [[round((qpc[lo + 1 + place] - start) / hz, 3), round(times[place], 3)] for place in longest]
    return out


def _without_folder(text, path):
    """A problem of the reader with the capture file called by its name alone. The reader's own text can hold the
    file's whole path (a system error names it), and so the user's folders: the page shows this sentence."""
    folder = os.path.dirname(os.path.abspath(path))
    for form in (folder.replace("\\", "\\\\"), folder):      # as an error's text writes a path, and as it is
        for end in ("\\\\", "\\", "/"):
            text = text.replace(form + end, "")
    return text


def _stamps(path, process_id, hz, needed_from):
    """(qpc, never, usable, problems, reader): by the lean reader; when that gives up, by the full reader, whose
    health record names what is wrong with the file."""
    found = frames.read_stamps(path, process_id, needed_from)
    if found is not None:
        return array.array("q", found[0]), bytes(found[1]), True, [], "lean"
    capture = frames.read_presentmon_csv(path, process_id, hz, needed_from=needed_from)
    health = capture["health"]
    if not health.get("file_exists", True):
        raise NotFound(NO_FRAME_FILE)
    problems = [_without_folder(str(item), path) for item in health.get("problems") or []]
    try:
        qpc = array.array("q", capture["qpc"])
    except OverflowError:
        # A damaged row can hold a stamp that no 64 bits hold. The file is one that cannot be used, said in a
        # sentence and kept as that: no request reads it again, and none ends as an error of rbench.
        return array.array("q"), b"", False, [STAMP_TOO_LARGE] + problems, "full"
    never = bytes(bytearray(1 if value else 0 for value in capture["dropped"]))
    return qpc, never, bool(health.get("usable") and len(qpc)), problems, "full"


def frames_from(run_dir, run=None):
    """The Frames of a run read from its own files, with the whole head a cache file gets: the reading and the
    figures of build(), without the cache folder, its lock and the rule for a run that still flies.

    The files are read as the analysis reads them (the runner's process, the run's own counter frequency, rows out
    of order before the first flight cut off), so that the figures agree with results.json. NotFound when the run
    has no frame file, or when neither run.json nor the events say how fast the clock ran: this PC's counter is
    never asked."""
    run = run if run is not None else _load_json(os.path.join(run_dir, "run.json"))
    key = made_from(run_dir, run)
    if key["frames"] is None:
        raise NotFound(NO_FRAME_FILE)
    events = scenario.read_events(os.path.join(run_dir, EVENTS_NAME))
    windows = scenario.windows(events, _run_passes(run))
    hz = key["plan"]["qpc_hz"] or _positive(scenario.session_marks(events).get("qpc_hz"))
    if not hz:
        raise NotFound(NO_CLOCK)
    needed_from = min((window["start_qpc"] for window in windows), default=None)
    qpc, never, usable, problems, reader = _stamps(os.path.join(run_dir, FRAMES_NAME), key["plan"]["process_id"],
                                                   hz, needed_from)
    seconds = {entry.get("pass"): entry.get("seconds") for entry in _run_passes(run)}
    passes = []
    for window in windows:
        entry = {"pass": window["pass"], "zone": window["zone"], "name": window["name"] or "",
                 "measured": bool(window["measured"]), "seconds": seconds.get(window["pass"]),
                 "start_qpc": window["start_qpc"], "end_qpc": window["end_qpc"],
                 "checkpoints_qpc": window["checkpoints_qpc"]}
        if usable:          # a frame file that cannot be used: the stamps are kept, no pass has a place or figures
            entry["lo"], entry["hi"] = stats.window_bounds(qpc, window["start_qpc"], window["end_qpc"])
            entry.update(_pass_figures(qpc, never, entry, hz))
        passes.append(entry)
    header = {"schema": SCHEMA, "run": os.path.basename(os.path.normpath(run_dir)), "made_by": __version__,
              "made_from": key, "figures": FIGURES, "reader": reader, "usable": usable, "problems": problems,
              "qpc_hz": hz, "frames": len(qpc), "first_qpc": qpc[0] if len(qpc) else None,
              "last_qpc": qpc[-1] if len(qpc) else None, "passes": passes}
    return Frames(header, qpc, never)


# ---------------------------------------------------------------- the cache folder

def _run_of(run_dir, run):
    return run if run is not None else _load_json(os.path.join(run_dir, "run.json"))


def _file_of(cache_dir, run_dir):
    return path_of(cache_dir, os.path.basename(os.path.normpath(run_dir)))


def _same_path(path):
    return os.path.normcase(os.path.abspath(path))


def lock_of(cache_dir):
    """LIVE-RUN.lock of the data folder a cache folder lies in (<data root>\\cache\\advanced): the file that names
    the run that is live there."""
    return lock.lock_path(os.path.dirname(os.path.dirname(os.path.abspath(cache_dir))))


def flies(cache_dir, run_dir, run):
    """Whether a run is being flown now: its record says so, and the live run of its data folder is this run. A
    record that still says "running" with no live run behind it is of a run whose rbench was ended hard (killed, a
    crash of the PC): that run has ended, and what it recorded can be read. The data folder is the one this cache
    lies in (<data root>\\cache\\advanced); a run's lock names the run before its record is first written."""
    if _dict_of(run).get("status") not in report.LIVE_STATUSES:
        return False
    try:
        state, info = lock.lock_state(lock_of(cache_dir))
    except Exception:                   # the lock cannot be judged: the record's word stands
        return True
    if state != "live":
        return False
    named = (info or {}).get("run_id")
    # A lock that is being written, or whose run has no name yet, hides nothing: the record's word stands.
    return named is None or named == os.path.basename(os.path.normpath(run_dir))


def _dict_of(value):
    return value if isinstance(value, dict) else {}


def load(cache_dir, run_dir, run=None):
    """The run's cache when it is there, whole and made from the files as they are now; else None. Never a
    reading of the frame file. A file that is used is marked as used now: trim() removes the files used longest
    ago."""
    run = _run_of(run_dir, run)
    path = _file_of(cache_dir, run_dir)
    key = made_from(run_dir, run)
    found = read_file(path)
    if found is not None and found.header.get("made_from") == key:
        try:
            os.utime(path)
        except OSError:
            pass
        return found
    kept = _unwritten
    if kept is not None and kept[0] == _same_path(path) and kept[1].header.get("made_from") == key:
        return kept[1]
    return None


def build(cache_dir, run_dir, run=None, wait=True):
    """The first reading of a run's frame file: reads it, writes the cache file and trims the folder. Busy for a
    run that still flies, NotFound for one without a frame file (or without a clock: frames_from).

    One reading at a time. A request that waited for another one's reading takes what that one wrote; with wait
    False nothing is waited for, and None says that another reading is on. A cache file that cannot be written is
    not the caller's error: the Frames are returned all the same and kept in memory, so that load() can give them
    until the next reading."""
    global _unwritten
    run = _run_of(run_dir, run)
    if flies(cache_dir, run_dir, run):
        raise Busy(STILL_FLOWN)
    if not os.path.isfile(os.path.join(run_dir, FRAMES_NAME)):
        raise NotFound(NO_FRAME_FILE)
    path = _file_of(cache_dir, run_dir)
    if not _reading.acquire(blocking=wait):
        return None
    try:
        found = load(cache_dir, run_dir, run)
        if found is not None:
            return found
        _unwritten = None
        found = frames_from(run_dir, run)
        try:
            write_file(path, found.header, found.qpc, found.never)
        except OSError:
            _unwritten = (_same_path(path), found)
            try:
                os.remove(path + ".tmp")
            except OSError:
                pass
            return found
        trim(os.path.dirname(path), MAX_BYTES, keep=(path,))
        return found
    finally:
        _reading.release()


def get(cache_dir, run_dir, may_read=True, run=None):
    """The run's frames: from the cache, else by a first reading when may_read, else Busy with the sentence the
    page shows. Busy also for a run that still flies, NotFound for a run without a frame file."""
    run = _run_of(run_dir, run)
    if flies(cache_dir, run_dir, run):
        raise Busy(STILL_FLOWN)
    found = load(cache_dir, run_dir, run)
    if found is not None:
        return found
    if not os.path.isfile(os.path.join(run_dir, FRAMES_NAME)):
        raise NotFound(NO_FRAME_FILE)
    if not may_read:
        raise Busy(HELD_BACK)
    return build(cache_dir, run_dir, run)


def state(cache_dir, run_dir, run=None):
    """"ready" (no first reading is needed), "not_read", "none" (no frame file) or "live"."""
    run = _run_of(run_dir, run)
    if flies(cache_dir, run_dir, run):
        return "live"
    if not os.path.isfile(os.path.join(run_dir, FRAMES_NAME)):
        return "none"
    return "ready" if load(cache_dir, run_dir, run) is not None else "not_read"


def keep(cfg, run_dir):
    """For the end of a run's analysis: keep its frames in the cache, so that the page can show the run while the
    job's next run flies. The number of frames; None for a run that has no frames to keep (no frame file, or no
    clock to place them with). A run's end never waits behind a reading the page began: Busy then, and the page
    reads this run when it is opened."""
    try:
        found = build(paths.advanced_cache_dir(cfg), run_dir, wait=False)
    except NotFound:
        return None
    if found is None:
        raise Busy(READING_ANOTHER)
    return found.header["frames"]


def trim(folder, limit=MAX_BYTES, keep=()):
    """Keep the folder under limit bytes: when it holds more, the files used longest ago are removed until it is
    under TRIM_TO of the limit. The paths in keep stay; a file that cannot be removed now (it is open elsewhere)
    is passed over. Returns the names removed."""
    found, total = [], 0
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    if not entry.is_file():
                        continue
                    size = entry.stat().st_size
                except OSError:
                    continue
                found.append((entry.name, size, entry.path))
                total += size
    except OSError:
        return []
    if total <= limit:
        return []
    # Something has to go. The listing was enough to add up the sizes; when a file was last used is asked of the
    # file itself, because a folder's listing can lag behind on Windows.
    staying = {_same_path(path) for path in keep}
    aged = []
    for name, size, path in found:
        if _same_path(path) in staying:
            continue
        try:
            aged.append((os.stat(path).st_mtime_ns, name, size, path))
        except OSError:
            continue
    removed = []
    for _used, name, size, path in sorted(aged):
        if total <= limit * TRIM_TO:
            break
        try:
            os.remove(path)
        except OSError:
            continue
        total -= size
        removed.append(name)
    return removed


def pass_times(frames, entry):
    """[(second since the pass began, frame time in ms, never shown)] of the frames of a pass, in time order: the
    presents inside its window without the first, as stats.zone_figures counts them. `frames` is a Frames, entry
    one of its passes; [] for a pass without a place (a frame file that cannot be used)."""
    if "lo" not in entry or "hi" not in entry:
        return []
    qpc, never, hz, start = frames.qpc, frames.never, frames.hz, entry["start_qpc"]
    return [((qpc[index] - start) / hz, (qpc[index] - qpc[index - 1]) * 1000.0 / hz, never[index])
            for index in range(entry["lo"] + 1, entry["hi"])]
