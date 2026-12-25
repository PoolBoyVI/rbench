# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""How much memory the game used while it was measured: its video memory and its RAM, the highest value of each.

    run.json memory (a flight)      {"working_set_peak_mb", "private_peak_mb", "vram_peak_mb", "samples",
                                     "card_mb", "card_used_peak_mb"}
    run.json timed.memory           the first four, for a timed run (timed.py)
    <run>\memory.jsonl              every look of a flight's measured lap, one line each (rbench-memory-1)

They are Windows' own counters, which Task Manager's Details page shows as "Dedicated GPU memory" and "Working set
(memory)", so they work with every graphics card and need no rights. (Its first page counts RAM without the parts a
program shares with others, which is a little less.) One look costs a few milliseconds on a thread of its own, outside
the game, and is taken every EVERY_S seconds, only while a measured lap is flown: a warm lap would add what the
building of the graphics needs, and runs with and without one could not be compared. The figures never decide a ranking.

memory.jsonl is for the Advanced page's memory charts. Its first line says what the others hold, every further line
is one look: the counter's ticks read just before it, the game's video memory, the card's memory in use by all
programs, the game's working set and its private bytes (megabytes; null where Windows gave nothing), and how long
the look took (ms). It is written once, when the flights are over: the measured lap sees no write.
"""
import json
import os
import threading

from . import winutil

EVERY_S = 2.0
LOOKS_NAME = "memory.jsonl"
LOOKS_SCHEMA = "rbench-memory-1"
LOOKS_COLUMNS = ("qpc", "vram_mb", "card_used_mb", "ram_mb", "private_mb", "took_ms")
MAX_LOOKS = 5000                # looks kept of one run: nearly three hours of measured flight; more are dropped
# A look's single values by the name of the peak they raise: what Peaks.last, on_look and memory.jsonl call them.
_LOOK_OF = {"vram_peak_mb": "vram_mb", "card_used_peak_mb": "card_used_mb", "working_set_peak_mb": "ram_mb",
            "private_peak_mb": "private_mb"}
FLYING = ("flight", "quarter", "half", "three_quarters")        # the phases of a pass from its first mark to its last
NEARLY_FULL = 0.95
CARD_MIN_MB = 2048              # a chip with less uses the PC's memory, and its own is always full
_REOPEN = 3


def megabytes(value):
    return round(value / 1048576.0, 1)


class Peaks:
    """The highest values seen of one process. Never raises: what cannot be read stays None, as for a program with
    more rights than rbench."""

    def __init__(self, pid):
        self.pid = pid
        self.found = {"working_set_peak_mb": None, "private_peak_mb": None, "vram_peak_mb": None, "samples": 0}
        self.last = {}                  # what the last look read, in megabytes, by column name (absent: not read)
        self.video = None
        self.reopened = 0

    @property
    def measured(self):
        return bool(self.found["samples"] or self.found["vram_peak_mb"] is not None)

    def open(self):
        """Get the counter ready, so that the first look is as quick as the others."""
        try:
            if self.video is None:
                self.video = winutil.GpuMemorySampler().begin()
        except Exception:
            self.video = None

    def higher(self, name, value):
        if isinstance(value, int) and value > 0:
            if name in _LOOK_OF:
                self.last[_LOOK_OF[name]] = megabytes(value)
            if self.found.get(name) is None or megabytes(value) > self.found[name]:
                self.found[name] = megabytes(value)

    def look(self):
        self.open()
        self.last = {}
        try:
            video = self.video.read(self.pid)
        except Exception:
            video = None
        if video is None and self.found["vram_peak_mb"] is None and self.reopened < _REOPEN:
            self.reopened += 1          # opened before the game had used the card: a new query may know it
            self._close_video()
        self.higher("vram_peak_mb", video)
        try:
            memory = winutil.process_memory(self.pid)
        except Exception:
            memory = None
        if memory:
            self.found["samples"] += 1
            self.higher("working_set_peak_mb", memory.get("working_set"))
            self.higher("private_peak_mb", memory.get("private"))

    def _close_video(self):
        try:
            if self.video is not None:
                self.video.close()
        except Exception:
            pass
        self.video = None

    def close(self):
        self._close_video()


class CardPeaks(Peaks):
    """The same, with how full the graphics card was, all programs together."""

    def __init__(self, pid):
        super().__init__(pid)
        self.found.update(card_mb=None, card_used_peak_mb=None)
        self.card = None

    def open(self):
        super().open()
        if self.card is None:
            try:
                info = winutil.gpu_info()
                self.found["card_mb"] = info.get("memory_mb") or None
                self.card = winutil.CardMemorySampler(info.get("luid")).begin()
            except Exception:
                self.card = None

    def look(self):
        super().look()
        try:
            self.higher("card_used_peak_mb", self.card.read())
        except Exception:
            pass

    def close(self):
        super().close()
        try:
            if self.card is not None:
                self.card.close()
        except Exception:
            pass
        self.card = None


class PracticePeaks(CardPeaks):
    """Made-up values for a practice run, whose program is no game."""

    def open(self):
        self.found["card_mb"] = 12288.0

    def look(self):
        self.last = {}
        self.found["samples"] += 1
        for name, size in (("working_set_peak_mb", 9), ("private_peak_mb", 12), ("vram_peak_mb", 7),
                           ("card_used_peak_mb", 8)):
            self.higher(name, (size << 30) + (self.found["samples"] % 9 << 26))


class LooksFile:
    """A run's memory.jsonl. add() keeps a look's row in memory, close() writes the head and every row in one go,
    and only when there is a row. Neither raises: a look must not end a run, so a file that cannot be written is
    given up and the peaks stand."""

    def __init__(self, path, every_s):
        self.path, self.every_s = path, every_s
        self.rows, self.card_mb = [], None

    def add(self, ticks, peaks, took_ms):
        try:
            if len(self.rows) < MAX_LOOKS:
                self.card_mb = peaks.found.get("card_mb")
                self.rows.append([ticks] + [peaks.last.get(name) for name in LOOKS_COLUMNS[1:5]]
                                 + [round(took_ms, 1)])
        except Exception:
            pass

    def close(self):
        """The file's path when it was written now, else None. A second call writes nothing."""
        rows, self.rows = self.rows, []
        if not rows or not self.path:
            return None
        try:
            head = {"schema": LOOKS_SCHEMA, "qpc_hz": winutil.qpc_hz(), "every_s": self.every_s,
                    "card_mb": self.card_mb, "columns": list(LOOKS_COLUMNS)}
            text = "".join(json.dumps(line, separators=(",", ":")) + "\n" for line in [head] + rows)
            with open(self.path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
        except Exception:
            self.path = None
            return None
        return self.path


class Watch:
    """Looks at a run's game on a thread of its own, so that the supervision never waits for it.

    looks_path: where the looks are kept as a file when the watch is closed (LooksFile), or None.
    on_look(look): called on the watch's thread right after each look, or None. look holds "qpc" (the counter's
    ticks read just before the look), "took_ms", and what was read, in megabytes: "vram_mb", "card_used_mb",
    "ram_mb", "private_mb" and "card_mb" (the card's size). A value Windows did not give has no key. An on_look
    that raises is not called again."""

    def __init__(self, pid, practice=False, every_s=EVERY_S, looks_path=None, on_look=None):
        self.peaks = (PracticePeaks if practice else CardPeaks)(pid)
        self.every_s = every_s
        self.looks = LooksFile(looks_path, every_s) if looks_path else None
        self.on_look = on_look
        self.flying, self.ending = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._work, name="rbench-memory", daemon=True)
        self.thread.start()

    def event(self, type, data):
        """The run's own events: a measured pass is on its way, or not any more."""
        if type != "pass":
            return
        if data.get("measured") and data.get("phase") in FLYING:
            self.flying.set()
        else:
            self.flying.clear()

    def _work(self):
        self.peaks.open()
        try:
            while not self.ending.is_set():
                self.flying.wait()
                if self.ending.is_set():
                    return
                began = self._ticks()
                self.peaks.look()
                self._hand_on(began)
                self.ending.wait(self.every_s)
        finally:
            self.peaks.close()

    def _ticks(self):
        try:
            return winutil.qpc()
        except Exception:               # the look counts, its place in time is an extra
            return None

    def _hand_on(self, began):
        """The look just taken: a row for the run's file, then on_look. Never raises into the watch."""
        if began is None or (self.looks is None and self.on_look is None):
            return
        try:
            took_ms = (winutil.qpc() - began) * 1000.0 / winutil.qpc_hz()
            if self.looks is not None:
                self.looks.add(began, self.peaks, took_ms)
            if self.on_look is not None:
                look = dict(self.peaks.last, qpc=began, took_ms=round(took_ms, 1))
                if self.peaks.found.get("card_mb"):
                    look["card_mb"] = self.peaks.found["card_mb"]
                self.on_look(look)
        except Exception:
            self.on_look = None

    def close(self, timeout_s=5.0):
        """The block for run.json, or None when nothing could be read. The file of looks is written here."""
        self.ending.set()
        self.flying.set()
        self.thread.join(timeout_s)
        if self.looks is not None:
            self.looks.close()
        return dict(self.peaks.found) if self.peaks.measured else None


# ---------------------------------------------------------------- what a run holds

def read_looks(run_dir):
    """A run's memory.jsonl: {"card_mb", "every_s", "qpc_hz", "rows": [[qpc, vram_mb, card_used_mb, ram_mb,
    private_mb, took_ms], ...]} with the rows sorted by qpc. None without the file, or when its first line is not
    this file's head. A line that is not a list of six with a whole number first is left out (a cut-off last line).
    Never raises."""
    try:
        with open(os.path.join(run_dir, LOOKS_NAME), "rb") as handle:
            lines = handle.read().decode("utf-8-sig", errors="replace").split("\n")
        head = json.loads(lines[0])
    except Exception:                   # no file, no text, no JSON: this run has no looks to show
        return None
    if not isinstance(head, dict) or head.get("schema") != LOOKS_SCHEMA or head.get("columns") != list(LOOKS_COLUMNS):
        return None
    rows = []
    for line in lines[1:]:
        try:
            row = json.loads(line) if line.strip() else None
        except Exception:
            continue
        if isinstance(row, list) and len(row) == len(LOOKS_COLUMNS) and isinstance(row[0], int) \
                and not isinstance(row[0], bool):
            rows.append(row)
    rows.sort(key=lambda row: row[0])
    return {"card_mb": head.get("card_mb"), "every_s": head.get("every_s"), "qpc_hz": head.get("qpc_hz"), "rows": rows}


def of_run(run):
    """{"vram_mb", "ram_mb", "card_mb", "card_used_mb"} of a run's record (each None when not recorded), or None when
    the run has no memory figures: one made before rbench read them, or one in which Windows gave none."""
    run = run if isinstance(run, dict) else {}
    timed = run.get("timed")
    block = timed.get("memory") if isinstance(timed, dict) else run.get("memory")
    if not isinstance(block, dict):
        return None

    def number(name):
        value = block.get(name)
        # (A damaged record can hold an infinity: Python's reader takes 1e999. It is no figure.)
        usable = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < float("inf")
        return value if usable else None
    found = {"vram_mb": number("vram_peak_mb"), "ram_mb": number("working_set_peak_mb"), "card_mb": number("card_mb"),
             "card_used_mb": number("card_used_peak_mb")}
    return found if found["vram_mb"] or found["ram_mb"] else None


def card_share(found):
    """How full the card was (0 to 1) by of_run's figures, or None when that is not known or says nothing."""
    if not found or not found["card_mb"] or not found["card_used_mb"] or found["card_mb"] < CARD_MIN_MB:
        return None
    return min(1.0, found["card_used_mb"] / found["card_mb"])


def gigabytes(value):
    return "%.1f GB" % (value / 1024.0)


def words(found):
    """One line for a report."""
    if not found:
        return "not measured"
    parts = ["%s of %s" % (gigabytes(value), name) for value, name in (
        (found["vram_mb"], "video memory"), (found["ram_mb"], "RAM")) if value]
    text = "the game used up to %s" % " and ".join(parts)
    if found["card_mb"] and found["card_used_mb"]:
        text += "; all programs together up to %s of the graphics card's %s" % (
            gigabytes(found["card_used_mb"]), gigabytes(found["card_mb"]))
    return text
