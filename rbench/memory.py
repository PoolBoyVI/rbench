# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""How much memory the game used while it was measured: its video memory and its RAM, the highest value of each.

    run.json memory (a flight)      {"working_set_peak_mb", "private_peak_mb", "vram_peak_mb", "samples",
                                     "card_mb", "card_used_peak_mb"}
    run.json timed.memory           the first four, for a timed run (timed.py)

They are Windows' own counters, which Task Manager's Details page shows as "Dedicated GPU memory" and "Working set
(memory)", so they work with every graphics card and need no rights. (Its first page counts RAM without the parts a
program shares with others, which is a little less.) One look costs a few milliseconds on a thread of its own, outside
the game, and is taken every EVERY_S seconds, only while a measured lap is flown: a warm lap would add what the
building of the graphics needs, and runs with and without one could not be compared. The figures never decide a ranking.
"""
import threading

from . import winutil

EVERY_S = 2.0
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
        if isinstance(value, int) and value > 0 and (self.found.get(name) is None
                                                     or megabytes(value) > self.found[name]):
            self.found[name] = megabytes(value)

    def look(self):
        self.open()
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
        self.found["samples"] += 1
        for name, size in (("working_set_peak_mb", 9), ("private_peak_mb", 12), ("vram_peak_mb", 7),
                           ("card_used_peak_mb", 8)):
            self.higher(name, (size << 30) + (self.found["samples"] % 9 << 26))


class Watch:
    """Looks at a run's game on a thread of its own, so that the supervision never waits for it."""

    def __init__(self, pid, practice=False, every_s=EVERY_S):
        self.peaks = (PracticePeaks if practice else CardPeaks)(pid)
        self.every_s = every_s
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
                self.peaks.look()
                self.ending.wait(self.every_s)
        finally:
            self.peaks.close()

    def close(self, timeout_s=5.0):
        """The block for run.json, or None when nothing could be read."""
        self.ending.set()
        self.flying.set()
        self.thread.join(timeout_s)
        return dict(self.peaks.found) if self.peaks.measured else None


# ---------------------------------------------------------------- what a run holds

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
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None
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
