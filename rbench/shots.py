# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Screenshots of a run, to compare the picture between runs, builds and settings.

    <run>\screenshots\z1-25.jpg         zone 1, 25 % into its flight, as large as the game's window
    <run>\screenshots\z1-25.small.jpg   the same, SMALL_WIDTH pixels wide, for the lists
    run.json screenshots                {"taken": [{file, small, pass, zone, name, at, at_s, hour, late_ms, width, height,
                             bars}],
                                         "missed": [{zone, name, at, reason}]}

They are taken in the warm lap only: copying the screen can hold the game up for a moment, and the measured lap must not
feel that. The camera's position depends on the time since the flight began, so the moment is counted from the flight's
own start mark and not from when rbench reads it: the pictures of two runs show the same place.

The picture is what the screen shows where the game's window is, so that it works with every runner. A window of another
program can lie over the game even while the game is the window in front, and a run's folder may be passed on to others:
so rbench looks before and after it copies the screen, and keeps no picture with such a window on it. A picture that
cannot be taken is noted with its reason; it never ends a run.
"""
import ctypes
import ctypes.wintypes as wt
import os
import queue
import re
import threading
import time
import uuid

from . import winutil

FOLDER = "screenshots"
POINTS = (25, 45, 75)           # per cent of a zone's flight. Not 50: the route changes the clock there, and a picture
                                # could be of the day in one run and of the night in the next
QUALITY = 92                    # of the JPEG files: about 2 to 4 MB for a 4K picture
SMALL_WIDTH = 480
LATE_S = 0.25                   # later than this the camera is somewhere else: better no picture than a wrong one
NAME = re.compile(r"^z([1-9][0-9]?)-(25|45|75)(\.small)?\.jpg$")

NEEDS_WARM = "screenshots are taken in the warm lap, so that the measured lap is not disturbed: switch the warm lap on"
NOT_IN_FRONT = "the game was not in front"
COVERED = "a window of another program lay over the game (%s)"
NO_WINDOW = "the game had no window"
EMPTY = "Windows gave an empty picture"
LATE = "the moment had passed"
ENDED = "the flight ended before it"


class Missed(Exception):
    """This picture cannot be taken; the text is the reason."""


# ---------------------------------------------------------------- what a run holds

def file_name(zone, percent, small=False):
    return "z%d-%d%s.jpg" % (zone, percent, ".small" if small else "")


def path_of(run_dir, name):
    """The full path of a run's screenshot file, or None. Only names this module gives are looked for, so a request
    can never reach another file."""
    if not isinstance(name, str) or not NAME.match(name):
        return None
    path = os.path.join(run_dir, FOLDER, name)
    return path if os.path.isfile(path) else None


def clock_changes(zone):
    """[(seconds into the flight, hour)] of a route's zone, the hour it starts with first (the hook's rules: one change
    half way, and any at moments of their own)."""
    settings, seconds = zone["settings"], int(zone["duration_s"])
    changes = [(0.0, int(settings["FLIGHT_HOUR"])), (seconds / 2.0, int(settings["FLIGHT_HOUR_AFTER_HALF"]))]
    for part in filter(None, (settings.get("FLIGHT_HOUR_CHANGES") or "").split(";")):
        at_ms, hour = part.split(":")
        changes.append((int(at_ms) / 1000.0, int(hour)))
    return sorted(changes)


def hours_of(route):
    """{(zone number, per cent): the game's hour at that moment}: a picture says whether it is of the day or the night."""
    found = {}
    for number, zone in enumerate(route["zones"], 1):
        for percent in POINTS:
            at_s = int(zone["duration_s"]) * percent / 100.0
            found[number, percent] = [hour for moment, hour in clock_changes(zone) if moment <= at_s][-1]
    return found


def _block(run):
    block = run.get("screenshots") if isinstance(run, dict) else None
    return block if isinstance(block, dict) else {}


def of_run(run, run_dir):
    """{"taken", "missed"} of a run's record, with only the pictures whose two files are there; None for a run that
    did not ask for any."""
    block = _block(run)
    if not block:
        return None
    taken = [item for item in block.get("taken") or [] if isinstance(item, dict)
             and path_of(run_dir, item.get("file")) and path_of(run_dir, item.get("small"))]
    return {"taken": with_picture(taken), "missed": [item for item in block.get("missed") or [] if isinstance(item, dict)]}


def words(found):
    """One line for a report, from of_run's block. It does not name the program whose window lay over the game: a
    report may be passed on, and harness.log names it."""
    missed, reasons = found["missed"], []
    for item in missed:
        reason = str(item.get("reason") or "no reason recorded")
        if reason.startswith(COVERED.split(" (")[0]):
            reason = COVERED.split(" (")[0] + " (harness.log names the program)"
        if reason not in reasons:
            reasons.append(reason)
    text = "%d taken" % len(found["taken"])
    return "%s, %d missed: %s" % (text, len(missed), "; ".join(reasons)) if missed else text


def with_picture(taken):
    """The entries with "picture": [left, top, width, height] of the game's own picture inside the file, without the
    black bars a runner draws when its window has another shape than its picture. The bars are those of the whole
    run: the narrowest seen at each side (a dark place looks like a wider bar), and the same at opposite sides (a
    counter drawn on one bar hides it). An entry without "bars" (made before they were looked for) has no "picture"."""
    seen = {}
    for item in taken:
        bars = item.get("bars")
        if isinstance(bars, list) and len(bars) == 4:
            size = item.get("width"), item.get("height")
            seen[size] = [min(pair) for pair in zip(seen.get(size, bars), bars)]
    found = []
    for item in taken:
        bars = seen.get((item.get("width"), item.get("height")))
        if bars is not None:
            side, end = max(bars[0], bars[2]), max(bars[1], bars[3])
            item = dict(item, picture=[side, end, item["width"] - 2 * side, item["height"] - 2 * end])
        found.append(item)
    return found


def passes_with(run):
    """The numbers of the passes in which a screenshot was taken."""
    return {item.get("pass") for item in _block(run).get("taken") or [] if isinstance(item, dict)}


# ---------------------------------------------------------------- the screen and the files (Windows)

class _BitmapInfo(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG), ("planes", wt.WORD), ("bits", wt.WORD),
                ("compression", wt.DWORD), ("image_size", wt.DWORD), ("x_ppm", wt.LONG), ("y_ppm", wt.LONG),
                ("used", wt.DWORD), ("important", wt.DWORD), ("colours", wt.DWORD * 4)]


class _Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text):
        return cls((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class _EncoderParameter(ctypes.Structure):
    _fields_ = [("guid", _Guid), ("count", wt.ULONG), ("type", wt.ULONG), ("value", ctypes.c_void_p)]


class _EncoderParameters(ctypes.Structure):
    _fields_ = [("count", wt.UINT), ("parameter", _EncoderParameter * 1)]


class _StartupInput(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("callback", ctypes.c_void_p), ("no_thread", wt.BOOL),
                ("no_codecs", wt.BOOL)]


_JPEG_ENCODER = "557cf401-1a04-11d3-9a73-0000f81ef32e"
_QUALITY_PARAMETER = "1d5be4b5-fa4a-452d-9cdd-5db35105e7eb"
_LONG_VALUE = 4
_RGB32 = 0x00022009             # PixelFormat32bppRGB: blue, green, red and an unused byte, as a DIB has them
_BEST_SCALING = 7               # InterpolationModeHighQualityBicubic
_SRCCOPY = 0x00CC0020
_PER_MONITOR_AWARE_V2 = -4


class Camera:
    """Windows' own means: BitBlt from the screen, and GDI+ for the JPEG files. One thread makes it, uses it and
    closes it."""

    def __init__(self):
        self.user32 = u = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = g = ctypes.WinDLL("gdi32", use_last_error=True)
        self.plus = p = ctypes.WinDLL("gdiplus")
        void, out = ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        whole = ctypes.c_int
        for library, name, result, arguments in (
                (u, "GetDC", wt.HDC, (wt.HWND,)),
                (u, "ReleaseDC", whole, (wt.HWND, wt.HDC)),
                (u, "GetClientRect", wt.BOOL, (wt.HWND, ctypes.POINTER(wt.RECT))),
                (u, "ClientToScreen", wt.BOOL, (wt.HWND, ctypes.POINTER(wt.POINT))),
                (u, "GetSystemMetrics", whole, (whole,)),
                (g, "CreateCompatibleDC", wt.HDC, (wt.HDC,)),
                (g, "CreateDIBSection", wt.HBITMAP, (wt.HDC, ctypes.POINTER(_BitmapInfo), wt.UINT, out, wt.HANDLE,
                                                     wt.DWORD)),
                (g, "SelectObject", wt.HGDIOBJ, (wt.HDC, wt.HGDIOBJ)),
                (g, "BitBlt", wt.BOOL, (wt.HDC, whole, whole, whole, whole, wt.HDC, whole, whole, wt.DWORD)),
                (g, "GdiFlush", wt.BOOL, ()),
                (g, "DeleteObject", wt.BOOL, (wt.HGDIOBJ,)),
                (g, "DeleteDC", wt.BOOL, (wt.HDC,)),
                (p, "GdiplusStartup", whole, (ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_StartupInput), void)),
                (p, "GdiplusShutdown", None, (ctypes.c_size_t,)),
                (p, "GdipCreateBitmapFromScan0", whole, (whole, whole, whole, whole, void, out)),
                (p, "GdipGetImageGraphicsContext", whole, (void, out)),
                (p, "GdipSetInterpolationMode", whole, (void, whole)),
                (p, "GdipDrawImageRectI", whole, (void, void, whole, whole, whole, whole)),
                (p, "GdipDeleteGraphics", whole, (void,)),
                (p, "GdipDisposeImage", whole, (void,)),
                (p, "GdipSaveImageToFile", whole, (void, wt.LPCWSTR, ctypes.POINTER(_Guid),
                                                   ctypes.POINTER(_EncoderParameters)))):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
        # The size and place of the window in the screen's own pixels, whatever its scaling is. For this thread only.
        try:
            aware = u.SetThreadDpiAwarenessContext
            aware.restype, aware.argtypes = wt.HANDLE, (wt.HANDLE,)
            aware(wt.HANDLE(_PER_MONITOR_AWARE_V2))
        except AttributeError:                          # before Windows 10 1607
            pass
        self.token = ctypes.c_size_t()
        self._plus("GdiplusStartup", ctypes.byref(self.token), ctypes.byref(_StartupInput(1, None, False, False)), None)

    def close(self):
        if self.token.value:
            self.plus.GdiplusShutdown(self.token)
            self.token = ctypes.c_size_t()

    def _plus(self, name, *arguments):
        status = getattr(self.plus, name)(*arguments)
        if status:
            raise OSError("%s gave status %d" % (name, status))

    def area(self, hwnd):
        """(left, top, width, height) of the part of the window's inside that lies on a screen."""
        rect, corner = wt.RECT(), wt.POINT(0, 0)
        if not self.user32.GetClientRect(hwnd, ctypes.byref(rect)) or not self.user32.ClientToScreen(
                hwnd, ctypes.byref(corner)):
            raise Missed(NO_WINDOW)
        left, top, width, height = (self.user32.GetSystemMetrics(index) for index in (76, 77, 78, 79))
        x, y = max(corner.x, left), max(corner.y, top)
        right, bottom = min(corner.x + rect.right, left + width), min(corner.y + rect.bottom, top + height)
        if right - x < 64 or bottom - y < 64:           # minimised, or outside every screen
            raise Missed(NO_WINDOW)
        return x, y, right - x, bottom - y

    def take(self, hwnd, path, small_path):
        """The game's picture into the two files. Returns (width, height, [left, top, right, bottom] black bars)."""
        if not hwnd or not winutil.is_window(hwnd):
            raise Missed(NO_WINDOW)
        if not winutil.is_foreground(hwnd):
            raise Missed(NOT_IN_FRONT)
        self.nothing_over(hwnd, look_inside=False)      # the quick look: the moment must not pass
        x, y, width, height = self.area(hwnd)
        screen = self.user32.GetDC(None)
        memory = self.gdi32.CreateCompatibleDC(screen)
        bits = ctypes.c_void_p()
        bitmap = self.gdi32.CreateDIBSection(screen, ctypes.byref(_BitmapInfo(40, width, -height, 1, 32)), 0,
                                             ctypes.byref(bits), None, 0)
        try:
            if not screen or not memory or not bitmap:
                raise OSError("no memory for a picture of %d x %d" % (width, height))
            before = self.gdi32.SelectObject(memory, bitmap)
            copied = self.gdi32.BitBlt(memory, 0, 0, width, height, screen, x, y, _SRCCOPY)
            self.gdi32.GdiFlush()
            self.gdi32.SelectObject(memory, before)
            self.nothing_over(hwnd)
            if not copied or one_colour(bits.value, width, height):
                raise Missed(EMPTY)
            bars = black_bars(bits.value, width, height)
            self.save(bits, width, height, path, small_path)
        finally:
            if bitmap:
                self.gdi32.DeleteObject(bitmap)
            if memory:
                self.gdi32.DeleteDC(memory)
            if screen:
                self.user32.ReleaseDC(None, screen)
        return width, height, bars

    @staticmethod
    def nothing_over(hwnd, look_inside=True):
        over = winutil.covering(hwnd, look_inside)
        if over:
            raise Missed(COVERED % ", ".join(over))

    def save(self, bits, width, height, path, small_path):
        """Two JPEG files of 32-bit pixels, top row first: one as large as they are, one SMALL_WIDTH wide."""
        image, small, graphics = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        try:
            self._plus("GdipCreateBitmapFromScan0", width, height, width * 4, _RGB32, bits, ctypes.byref(image))
            self._write(image, path)
            small_width = min(SMALL_WIDTH, width)
            small_height = max(1, round(height * small_width / width))
            self._plus("GdipCreateBitmapFromScan0", small_width, small_height, 0, _RGB32, None, ctypes.byref(small))
            self._plus("GdipGetImageGraphicsContext", small, ctypes.byref(graphics))
            self._plus("GdipSetInterpolationMode", graphics, _BEST_SCALING)
            self._plus("GdipDrawImageRectI", graphics, image, 0, 0, small_width, small_height)
            self._write(small, small_path)
        finally:
            if graphics:
                self.plus.GdipDeleteGraphics(graphics)
            for made in (small, image):
                if made:
                    self.plus.GdipDisposeImage(made)

    def _write(self, image, path):
        quality = wt.LONG(QUALITY)
        parameters = _EncoderParameters(1, (_EncoderParameter * 1)(_EncoderParameter(
            _Guid.of(_QUALITY_PARAMETER), 1, _LONG_VALUE, ctypes.cast(ctypes.byref(quality), ctypes.c_void_p))))
        self._plus("GdipSaveImageToFile", image, path, ctypes.byref(_Guid.of(_JPEG_ENCODER)), ctypes.byref(parameters))


def one_colour(address, width, height):
    """True when every looked-at pixel is the same: what comes back when Windows does not give the picture out."""
    seen = set()
    for step in range(48):
        row = ctypes.string_at(address + (height * step // 48) * width * 4, width * 4)
        seen.update(row[at:at + 3] for at in range(0, len(row) - 3, 4 * 37))
        if len(seen) > 1:
            return False
    return True


def black_bars(address, width, height):
    """[left, top, right, bottom]: how many whole columns and rows at each side are pure black, at most a third of
    the picture."""
    def row(y):
        return ctypes.string_at(address + y * width * 4, width * 4)

    def first_seen(pixels):
        """The first pixel that is not black, or len(pixels) / 4. The fourth byte of a pixel means nothing."""
        return min(len(part) - len(part.lstrip(b"\0")) for part in (pixels[0::4], pixels[1::4], pixels[2::4]))
    top = next((y for y in range(height // 3) if first_seen(row(y)) < width), height // 3)
    bottom = next((y for y in range(height // 3) if first_seen(row(height - 1 - y)) < width), height // 3)
    left = right = width // 3
    for step in range(48):
        pixels = row(top + (height - top - bottom) * step // 48)
        left = min(left, first_seen(pixels))
        right = min(right, first_seen(bytes(pixels[::-1][1:] + b"\0")))
    return [left, top, right, bottom]


class PracticeCamera(Camera):
    """Practice mode has no game: a drawing that differs by zone and moment, never a picture of the user's screen."""

    def take(self, hwnd, path, small_path):
        zone, percent = (int(part) for part in NAME.match(os.path.basename(path)).groups()[:2])
        width, height = 960, 540
        pixels = ctypes.create_string_buffer(practice_picture(zone, percent, width, height), width * height * 4)
        self.save(ctypes.cast(pixels, ctypes.c_void_p), width, height, path, small_path)
        return width, height, [0, 0, 0, 0]


def practice_picture(zone, percent, width, height):
    """32-bit pixels of a sky, a ground and a road that lies further right the later the moment is."""
    horizon = height * (35 + 4 * zone) // 100
    rows = []
    for y in range(height):
        if y < horizon:
            shade = 255 * y // horizon
            rows.append(bytes((230 - shade // 6, 120 + shade // 3, 40 + 20 * zone + shade // 3, 0)) * width)
            continue
        depth = (y - horizon) / float(height - horizon)
        middle = int(width * (percent + (50 - percent) * (1 - depth)) / 100.0)
        half = 4 + int(width * 0.18 * depth)
        left, right = max(0, middle - half), min(width, middle + half)
        ground = bytes((40, 90 + 12 * zone, 60 + int(60 * depth), 0))
        rows.append(ground * left + bytes((70, 70, 70, 0)) * (right - left) + ground * (width - right))
    return b"".join(rows)


# ---------------------------------------------------------------- the moments of a flight

class Shooter:
    """Takes the pictures of one run on a thread of its own, so that the supervision never waits for one."""

    def __init__(self, run_dir, log, speed=1.0, fake=False, camera=None, hours=None):
        self.folder = os.path.join(run_dir, FOLDER)
        self.log = log
        self.hours = hours or {}
        self.speed = float(speed) or 1.0
        self.late_s = None if fake else LATE_S          # a practice flight is too short for that
        self.camera = camera or (PracticeCamera if fake else Camera)
        self.taken, self.missed = [], []
        self.waiting = queue.Queue()
        self.ending = threading.Event()
        self.thread = None

    def flight(self, entry, start_ticks, hwnd):
        """A flight has begun (its start mark in counter ticks). Only a flight that is not measured is photographed."""
        if entry.get("measured", True):
            return
        for percent in POINTS:
            self.waiting.put((entry, percent, start_ticks, hwnd))
        if self.thread is None:
            self.thread = threading.Thread(target=self._work, name="rbench-screenshots", daemon=True)
            self.thread.start()

    def close(self, timeout_s=10.0):
        """No more pictures; the block for run.json. A picture that is being written is waited for."""
        self.ending.set()
        if self.thread is not None:
            self.waiting.put(None)
            self.thread.join(timeout_s)
        if self.taken or self.missed:
            self.log("screenshots: %d taken%s" % (len(self.taken), ", %d missed (%s)" % (
                len(self.missed), "; ".join(sorted({item["reason"] for item in self.missed}))) if self.missed else ""))
        return {"taken": list(self.taken), "missed": list(self.missed)}

    def _miss(self, entry, percent, reason):
        self.missed.append({"zone": entry["zone"], "name": entry["name"], "at": percent, "reason": reason})

    def _work(self):
        camera, problem = None, None
        try:
            os.makedirs(self.folder, exist_ok=True)
            camera = self.camera()
        except Exception as error:
            problem = "%s: %s" % (type(error).__name__, error)
        try:
            while True:
                item = self.waiting.get()
                if item is None:
                    return
                entry, percent, start_ticks, hwnd = item
                try:
                    if problem:
                        raise Missed(problem)
                    self._take(camera, entry, percent, start_ticks, hwnd)
                except Missed as missed:
                    self._miss(entry, percent, str(missed))
                except Exception as error:              # a picture is an extra: the run goes on
                    self._miss(entry, percent, "%s: %s" % (type(error).__name__, error))
        finally:
            if camera is not None:
                camera.close()

    def _wait_until(self, ticks, hz):
        """Until the counter shows ticks. False when the run ended first."""
        while True:
            left = (ticks - winutil.qpc()) / hz
            if left <= 0:
                return True
            if left > 0.03:
                if self.ending.wait(left - 0.02):
                    return False
            else:
                time.sleep(0.001)

    def _take(self, camera, entry, percent, start_ticks, hwnd):
        hz = float(winutil.qpc_hz())
        at_s = entry["seconds"] * percent / 100.0
        target = start_ticks + int(at_s / self.speed * hz)
        if not self._wait_until(target, hz):
            raise Missed(ENDED)
        late_s = (winutil.qpc() - target) / hz
        if self.late_s is not None and late_s > self.late_s:
            raise Missed(LATE)
        names = file_name(entry["zone"], percent), file_name(entry["zone"], percent, small=True)
        width, height, bars = camera.take(hwnd, *(os.path.join(self.folder, name) for name in names))
        self.taken.append({"file": names[0], "small": names[1], "pass": entry["pass"], "zone": entry["zone"],
                           "name": entry["name"], "at": percent, "at_s": round(at_s, 2),
                           "hour": self.hours.get((entry["zone"], percent)),
                           "late_ms": round(late_s * 1000.0, 1), "width": width, "height": height,
                           "bars": bars})
