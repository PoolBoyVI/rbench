# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Hawthorn as an optional runner.

Nothing of Hawthorn is needed to install, set up or run rbench: when Hawthorn is installed, detect()
finds it by its files alone (nothing is started) and it can be run and compared like any runner.

Hawthorn needs no hook from us: it flies the route itself with
`hawthorn-cli bench`.  This module runs that command while our frame capture
watches Hawthorn's engine process, follows the command's JSON lines, and then
imports Hawthorn's own run folder into <run>\\hawthorn, so that the analysis,
the checks and the report work on it as on any other run.

How a preset reaches Hawthorn (the preset's "hawthorn" object):

  {"console": "series-x", "profile": NAME or null, "set": {key: value, ...}, "profile_template": {...}}

Three routes, in this order of preference:

- "profile" (the preset names a profile): one game, `bench <game> --zones Z [--warm] --profile NAME
  --console C --json`, a plain benchmark.  The profile must have been saved in Hawthorn once by the
  player (`profile save NAME --from -`, which Hawthorn confirms in its own dialog).  When the preset
  also has `set`, a dry run (`--matrix ... --dry-run`, which plays nothing) first reads the profile's
  settings: if the profile is missing or does not hold the `set` values, the run falls back to the
  matrix route, and says why.  `set` is then also what the applied settings are checked against.
- "matrix" (`set` without a usable profile): `bench <game> --zones Z --console C --set k=v ... --json`.
  docs\\cli.md, "Matrix": the base is the game's settings with each --set applied; a reference (the
  base) opens and closes the job, so the same settings are played at least twice (2 games), and a
  throwaway game comes first when Hawthorn's counter asks for one (the first game after a
  preparation, a driver or an engine change).  Every reference therefore holds the asked values,
  the first one included; a throwaway never counts.  We import the first complete reference whose
  bench-settings.json shows the asked values (the last one when a warm lap was asked for: --warm is
  refused in a matrix, and the earlier game stands in for it, flag hawthorn_warm_by_separate_game),
  and record which step it was and why (runner.hawthorn.step_choice).
- "plain" (neither): `bench`, with whatever Hawthorn applies by itself.

What Hawthorn really applied is read back from its bench-settings.json and recorded under
runner.applied; its game's own settings file (data\\7952987A\\storage\\settings\\settings.xml) is
imported beside it.  Whether the performance panel was drawn over the measured pictures is
bench-settings.json's "pure" (false: drawn, flag hawthorn_panel_shown).  docs\\cli.md promises a
measure without the panels only for an AI agent's job.

Nothing is ever written into Hawthorn's installation or data folders; they are
only read.  A run is stopped (stop_engines, the same steps for the harness's
stop, the app's Stop and `rbench-cli stop`):

  1. `hawthorn-cli stop --json`, then a wait of 5 s;
  2. WM_SYSCOMMAND / SC_CLOSE to every visible top-level window of each engine
     process this run saw start (flag hawthorn_window_closed), a wait of up to 20 s:
     `stop` does not end a job started from the command line (it only asks an
     agent job to stop, and answers status "none" otherwise), and Escape in the
     game does nothing, but closing the game's window ends the engine and the job
     (seen live within about 5 s);
  3. as the last resort, TerminateProcess on those engines only (flag runner_killed);
     hawthorn-cli is ended only when it is our own child.

Hawthorn's launcher is never ended: it puts the player's files back when its job ends.

The adapter drives one series of Hawthorn (SUPPORTED_SERIES): its command line, JSON lines, run
folders and window behaviour.  Another series is reported by detect() as an unsupported version,
and preflight() refuses its runs before anything is started, instead of letting them fail midway.
"""

import ctypes
import hashlib
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta, timezone

from . import datadir, paths, winutil

RUNNER_NAME = "hawthorn"
ENGINE_EXE = "hawthorn-engine.exe"
CLI_EXE = "hawthorn-cli.exe"
# The process name a stand-in run (fake mode, or the tests' hawthorn.cli) watches and may close when the
# configuration names none: no Hawthorn process has it, so a stand-in never touches an engine the player runs.
STAND_IN_ENGINE_EXE = "rbench-fake-engine.exe"
# Hawthorn's launcher and starters: never closed or ended here (the launcher puts the player's files back when
# its job ends); hawthorn-cli is ended only when it is our own child, by the run that started it.
LAUNCHER_EXES = ("hawthorn-desktop.exe", "hawthorn.exe", "hawthorn-cli.exe", "hawthorn-watch.exe")
FOREIGN_EXES = ("alder.exe", "birch.exe", "spruce.exe", "larp.exe")
CONSOLES = ("series-x", "series-s")
# Hawthorn's own default folders, each overridden by the settings hawthorn.install_dir and hawthorn.data_dir.
DEFAULT_INSTALL = ("LOCALAPPDATA", ("Programs", "Hawthorn"))
DEFAULT_DATA = ("APPDATA", ("Hawthorn",))
NOT_FOUND = "launcher runner not found (optional)"
# A run stopped by a stop request (LIVE-RUN.stop): the app's Stop and rbench-cli stop both write it.
STOP_REQUESTED_WORDS = "a stop was requested by the user (Stop in the app, or rbench-cli stop)"
# The (major, minor) series of Hawthorn this adapter was written and checked against: hawthorn-cli's bench, status,
# stop and dry-run forms, its JSON lines, run folders and engine window (0.3.1 test builds). A version of another
# series is an "unsupported version" (design risk R13): detect() says so and preflight() refuses its runs.
SUPPORTED_SERIES = ((0, 3),)
# Below the installation: the engine, and the bundled benchmark save Hawthorn flies with.
ENGINE_RELATIVE = ("native", ENGINE_EXE)
VIRAGE_RELATIVE = ("native", "benchmark", "virage")
SAVE_HASH_METHOD = (
    "SHA-256 of the UTF-8 text made of one line '<path>\\t<size>\\t<sha256>\\n' for every file under "
    "save/, the path relative to save/ with forward slashes, the lines sorted by path"
)

# docs\cli.md, "Exit codes"
EXIT_MEANING = {
    0: "done", 1: "failed", 2: "wrong arguments, or an unknown profile", 3: "not found", 4: "busy",
    5: "interrupted", 6: "refused", 7: "consent missing or refused", 8: "quota reached",
}
EXIT_FAILURE = {
    1: "hawthorn_failed", 2: "hawthorn_arguments", 3: "hawthorn_not_found", 4: "hawthorn_busy",
    5: "hawthorn_interrupted", 6: "hawthorn_refused", 7: "hawthorn_consent", 8: "hawthorn_quota",
}

# The reference route, used only when neither Hawthorn's plan nor its tracks.json can be read.
ZONE_FALLBACK = {1: ("island-road", 60), 2: ("downtown", 60), 3: ("coast", 60),
                 4: ("port-road", 51), 5: ("house", 46), 6: ("fast-drive", 172)}

# Removed from the environment of every hawthorn-cli we start: Hawthorn's own MCP server removes the
# first five and __COMPAT_LAYER before it starts the launcher (docs\mcp.md); the rest are the other
# runners' and our own.
ENV_REMOVE_PREFIXES = ("HAWTHORN_", "BENCHMARK_", "COR_", "CORECLR_", "DOTNET_",
                       "LARP_", "BIRCH_", "SPRUCE_", "VICTORY_", "VISE_", "VKD3D_", "RBENCH_")
ENV_REMOVE_NAMES = ("__COMPAT_LAYER",)

IMPORT_REQUIRED = ("scenario.jsonl", "results.json", "bench-settings.json", "bench-plan.json",
                   "bench-time.json", "presents.csv", "frames.csv", "shvi/shvi.log")
# The game's own settings as Hawthorn's run left them, for the comparison of the title's settings.
TITLE_SETTINGS_XML = "data/7952987A/storage/settings/settings.xml"
IMPORT_OPTIONAL = ("graphics.json", "capabilities.json", "cli-marks.json", "bench-env.json", "bench-end.json",
                   "bench-seen.json", "summary.csv", "pipelines.jsonl", "probe.csv", "gpu-clocks.csv",
                   "memory.csv", "flight-input.txt", "shots/shots.json", "shvi/revision.txt",
                   "data/7952987A/settings.ini", TITLE_SETTINGS_XML, "data/stalls.log")
IMPORT_PATTERNS = (r"p\d+-flight-camera\.csv$", r"p\d+-path\.csv$")
# The engine's stdout, which the launcher keeps in its data folder: the only place with the runners'
# `settings ... options set` and `the title's first settings apply` lines.
# The next start renames session.log to session-previous.log, so both are taken when written during the run.
SESSION_LOGS = ("session.log", "session-previous.log")
STEP_FILES = ("results.json", "bench-settings.json", "bench-plan.json", "bench-time.json", "scenario.jsonl",
              "graphics.json", "cli-marks.json", TITLE_SETTINGS_XML)

ROUTES = ("profile", "matrix", "plain")
BLOCK_KEYS = ("console", "profile", "set", "profile_template", "profile_settings", "expect", "notes")
# The factor of the dry run that reads a profile's settings: a matrix factor leaves the base (the
# profile's own settings) untouched, unlike --set.  Two values, so that one differs from any base.
PROBE_MATRIX = "texture_detail=full,1 level down"
IMPORT_SIZE_LIMIT = 512 * 1024 * 1024

# Seconds.  The time-out must not come before Hawthorn's own limits: its launcher fails a run that
# has not reached the open world in 15 minutes, and it puts the player's files back at the end.
TIMING = {
    "status_timeout_s": 60.0,
    "load_limit_s": 900.0,
    "pass_overhead_s": 40.0,
    "exit_margin_s": 120.0,
    "load_expected_s": 66.0,
    "pass_expected_s": 15.2,
    "exit_expected_s": 17.0,
    # A stop (design 5): hawthorn-cli stop and its time-out, the wait after it, the wait after the window close
    # (an engine still running then is ended), the wait for an ended engine, and the wait for hawthorn-cli
    # to end by itself before our own child is ended.
    "stop_command_timeout_s": 10.0,
    "stop_wait_s": 5.0,
    "close_wait_s": 20.0,
    "kill_wait_s": 10.0,
    "exit_wait_s": 30.0,
    # How often a stop looks again for an engine window that had no close yet (one made after the first look).
    "close_rescan_s": 1.0,
    "poll_s": 0.2,
    "process_poll_s": 2.0,
}

_SET_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# The offline stand-in for hawthorn-cli ("fake": true) is part of the package, so that fake mode also works from an
# installed app (no tests folder there); it is started with paths.python_exe(), never with sys.executable (the
# launcher itself in an installed app).
_FAKE_CLI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_hawthorn_cli.py")


class HawthornError(Exception):
    """Hawthorn cannot be driven as asked; the message says why."""


# ---------------------------------------------------------------- Windows helpers

_WINDOWS = os.name == "nt"
if _WINDOWS:
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _u32 = ctypes.WinDLL("user32", use_last_error=True)

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _k32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_int64)]
    _k32.QueryPerformanceFrequency.argtypes = [ctypes.POINTER(ctypes.c_int64)]
    _k32.GetSystemTimePreciseAsFileTime.argtypes = [ctypes.POINTER(ctypes.c_uint64)]
    _k32.GetSystemTimePreciseAsFileTime.restype = None

    _EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _u32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
    _u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _u32.IsWindowVisible.argtypes = [wintypes.HWND]
    _u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _u32.GetForegroundWindow.restype = wintypes.HWND

_FILETIME_UNIX_EPOCH = 116444736000000000


def qpc():
    """Raw QueryPerformanceCounter ticks, the clock of the plugin's events and of PresentMon."""
    if not _WINDOWS:
        return time.perf_counter_ns() // 100
    value = ctypes.c_int64()
    _k32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_frequency():
    if not _WINDOWS:
        return 10000000
    value = ctypes.c_int64()
    _k32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def clock_pair():
    """(QPC ticks, UTC as Unix seconds) read back to back."""
    if not _WINDOWS:
        return qpc(), time.time()
    stamp = ctypes.c_uint64()
    ticks = qpc()
    _k32.GetSystemTimePreciseAsFileTime(ctypes.byref(stamp))
    return ticks, (stamp.value - _FILETIME_UNIX_EPOCH) / 1e7


def list_processes():
    """[(process id, parent process id, executable name)] of every process now."""
    if not _WINDOWS:
        return []
    snapshot = _k32.CreateToolhelp32Snapshot(0x00000002, 0)
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return []
    found = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        more = _k32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            found.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            more = _k32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        _k32.CloseHandle(snapshot)
    return found


def _windows_of(pid):
    """Visible top-level windows of a process."""
    if not _WINDOWS:
        return []
    handles = []

    def visit(handle, _lparam):
        owner = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and _u32.IsWindowVisible(handle):
            handles.append(handle)
        return True

    _u32.EnumWindows(_EnumProc(visit), 0)
    return handles


def _foreground_pid():
    if not _WINDOWS:
        return None
    handle = _u32.GetForegroundWindow()
    if not handle:
        return None
    owner = wintypes.DWORD()
    _u32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
    return owner.value or None


def _close_windows(pid, done=()):
    """WM_SYSCOMMAND / SC_CLOSE (winutil.post_close) to every visible top-level window of the process that is not
    in done. Returns the window handles the close was posted to."""
    posted = []
    for handle in _windows_of(pid):
        if handle in done:
            continue
        if winutil.post_close(handle):
            posted.append(handle)
    return posted


def _start_time(pid):
    """The process's creation time (FILETIME), or None when it cannot be read; with the id it names one process."""
    if not _WINDOWS or not pid:
        return None
    try:
        return winutil.process_start_time(pid)
    except OSError:
        return None


def _pid_alive(pid):
    if not _WINDOWS or not pid:
        return False
    try:
        return winutil.pid_alive(pid)
    except OSError:
        return False


def _terminate(pid):
    if not _WINDOWS or not pid:
        return False
    try:
        return winutil.terminate_pid(pid)
    except OSError:
        return False


# ---------------------------------------------------------------- where Hawthorn is (files only)

def _environ_upper(environ):
    return {str(name).upper(): value for name, value in (os.environ if environ is None else environ).items()}


def _folder_setting(cfg, key, default, environ=None):
    """A folder from the settings (hawthorn.<key>, %VARIABLES% expanded), else Hawthorn's default; None when
    neither can be known (the variable of the default is not set)."""
    variables = _environ_upper(environ)
    value = (cfg.get("hawthorn") or {}).get(key)
    if isinstance(value, str) and value.strip():
        text = re.sub(r"%([^%]+)%", lambda match: variables.get(match.group(1).upper(), match.group(0)),
                      value.strip())
        return os.path.normpath(text)
    base = variables.get(default[0])
    if not base:
        return None
    return os.path.normpath(os.path.join(base, *default[1]))


def install_folder(cfg, environ=None):
    """Hawthorn's installation folder: the setting hawthorn.install_dir, else %LOCALAPPDATA%\\Programs\\Hawthorn."""
    return _folder_setting(cfg, "install_dir", DEFAULT_INSTALL, environ)


def data_folder(cfg, environ=None):
    """Hawthorn's data folder: the setting hawthorn.data_dir, else %APPDATA%\\Hawthorn."""
    return _folder_setting(cfg, "data_dir", DEFAULT_DATA, environ)


def switched_off(cfg):
    """True when the settings say "Hawthorn: off" (hawthorn.mode); the default is "auto"."""
    return str((cfg.get("hawthorn") or {}).get("mode") or "auto").strip().lower() == "off"


def watched_exe(cfg):
    """The process name a run of this configuration watches as Hawthorn's engine, and closes on a stop."""
    return _Context(cfg).watch_exe


def _fake_speed():
    """How many times faster than the route the offline stand-in flies (RBENCH_FAKE_SPEED, 20 by default), as
    the fake runner reads it."""
    try:
        return max(1.0, float(os.environ.get("RBENCH_FAKE_SPEED") or 20))
    except ValueError:
        return 20.0


class _Context:
    """Where Hawthorn is, for one configuration."""

    def __init__(self, cfg, environ=None):
        section = cfg.get("hawthorn") or {}
        self.fake = bool(cfg.get("fake"))
        self.off = switched_off(cfg)
        self.game = str(section.get("game") or "1")
        self.engine_exe = str(section.get("engine_exe") or ENGINE_EXE)
        self.timeout_s = section.get("timeout_s")
        override = section.get("cli")
        self.override = bool(override)
        self.stand_in = bool(override) or self.fake
        self.save_dir = None             # the stand-in's bundled save (fake mode only)
        self.fake_speed = None           # how many times faster than the route the offline stand-in flies
        # The process name watched, closed on a stop and, as the last resort, ended: a stand-in run without an
        # engine name of its own watches a name no Hawthorn process has.
        self.watch_exe = str(section.get("engine_exe") or (STAND_IN_ENGINE_EXE if self.stand_in else ENGINE_EXE))
        if override:
            self.install_dir = os.path.normpath(section.get("install_dir") or "")
            self.cli = [override] if isinstance(override, str) else [str(part) for part in override]
            self.data_dir = os.path.normpath(section.get("data_dir") or "")
        elif self.fake:
            # The offline stand-in never sees Hawthorn's real folders.
            self.install_dir = os.path.normpath(section.get("install_dir") or "")
            self.data_dir = os.path.join(os.path.normpath(cfg["work_dir"]), "fake", "hawthorn-data")
            self.save_dir = stand_in_save_dir(cfg)
            self.fake_speed = _fake_speed()
            self.cli = [paths.python_exe(), "-I", "-B", _FAKE_CLI, "--fake-data", self.data_dir,
                        "--fake-speed", "%g" % self.fake_speed]
        else:
            self.install_dir = install_folder(cfg, environ) or ""
            self.cli = [os.path.join(self.install_dir, CLI_EXE)]
            self.data_dir = data_folder(cfg, environ) or ""
        self.benchmarks_dir = os.path.join(self.data_dir, "benchmarks")

    def cli_problem(self):
        if self.off:
            return "the launcher runner is switched off in the settings (hawthorn.mode \"off\")"
        program = self.cli[0]
        if self.fake and not self.override and not os.path.isfile(_FAKE_CLI):
            return "the stand-in for hawthorn-cli is missing: %s" % _FAKE_CLI
        if not os.path.isfile(program):
            if self.stand_in:
                return "the stand-in for hawthorn-cli is missing: %s" % program
            if not self.install_dir:
                return NOT_FOUND + ": its installation folder is not known (settings hawthorn.install_dir)"
            return ("%s: %s does not exist (settings hawthorn.install_dir)" % (NOT_FOUND, program))
        return None

    def version_problem(self):
        """The unsupported-version refusal (version_support) of the installed Hawthorn, or None. A stand-in is
        never refused; files are read, nothing is started."""
        if self.stand_in:
            return None
        supported, words = version_support(hawthorn_version(self.install_dir)[0])
        return words if supported is False else None


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_sha256(folder):
    """SHA-256 of a folder by SAVE_HASH_METHOD (the same value for equal trees anywhere); None without files."""
    entries = []
    for base, _dirs, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            relative = os.path.relpath(full, folder).replace("\\", "/")
            entries.append((relative, os.path.getsize(full), _file_sha256(full)))
    if not entries:
        return None
    text = "".join("%s\t%d\t%s\n" % entry for entry in sorted(entries))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _product_version(exe_path):
    """ProductVersion text of an executable's version resource, or None. Reads the file; starts nothing."""
    if not _WINDOWS or not os.path.isfile(exe_path):
        return None
    try:
        api = ctypes.WinDLL("version", use_last_error=True)
        api.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
        api.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
        api.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        api.GetFileVersionInfoW.restype = ctypes.c_int
        api.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32)]
        api.VerQueryValueW.restype = ctypes.c_int
        size = api.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return None
        block = ctypes.create_string_buffer(size)
        if not api.GetFileVersionInfoW(exe_path, 0, size, block):
            return None
        value = ctypes.c_void_p()
        length = ctypes.c_uint32()
        tables = []
        if api.VerQueryValueW(block, "\\VarFileInfo\\Translation", ctypes.byref(value), ctypes.byref(length)) \
                and length.value >= 4:
            language, codepage = struct.unpack("<HH", ctypes.string_at(value.value, 4))
            tables.append("%04x%04x" % (language, codepage))
        tables += ["040904b0", "040904e4", "000004b0"]
        for table in tables:
            query = "\\StringFileInfo\\%s\\ProductVersion" % table
            if api.VerQueryValueW(block, query, ctypes.byref(value), ctypes.byref(length)) and length.value:
                text = ctypes.wstring_at(value.value, length.value).split("\0")[0].strip()
                if text:
                    return text
    except (OSError, AttributeError, ValueError):
        return None
    return None


def hawthorn_version(install):
    """(version, where it was read) of the installed Hawthorn; (None, reason) when unknown. Reads files only."""
    version = _product_version(os.path.join(install, "Hawthorn.exe"))
    if version:
        return version, "Hawthorn.exe product version"
    notes = os.path.join(install, "RELEASE_NOTES.md")
    try:
        with open(notes, "r", encoding="utf-8", errors="replace") as handle:
            for _ in range(20):
                match = re.match(r"\s*#\s*Hawthorn\s+(\S+)", handle.readline())
                if match:
                    return match.group(1), "RELEASE_NOTES.md heading"
    except OSError:
        pass
    return None, "not found (no version resource in its program, no heading in RELEASE_NOTES.md)"


def _series_text():
    return " or ".join("%d.%d.x" % series for series in SUPPORTED_SERIES)


def version_support(version):
    """(supported, words) for a Hawthorn version text (hawthorn_version): True for a version of a series in
    SUPPORTED_SERIES (and the stand-in), False for a version of another series (an unsupported version), None
    when the version is not known or cannot be read (not checked: the run goes on, and the adapter reports what
    Hawthorn does)."""
    if version == "stand-in":
        return True, "the stand-in for hawthorn-cli"
    if not version:
        return None, "the version of the launcher runner is not known: not checked against the supported %s" % _series_text()
    match = re.match(r"\s*v?(\d+)\.(\d+)(?!\d)", str(version))
    if not match:
        return None, "the version of the launcher runner (%s) cannot be read: not checked against the supported %s" % (
            version, _series_text())
    if (int(match.group(1)), int(match.group(2))) in SUPPORTED_SERIES:
        return True, "the launcher runner %s: a supported version (%s)" % (version, _series_text())
    return False, ("the launcher runner %s is an unsupported version: this rbench drives the launcher runner %s (its command line, run "
                   "folders and game window); its runs are refused until rbench supports that version"
                   % (version, _series_text()))


# rbench knows no runner by name and flies no launcher runner. This adapter is kept for its stand-in alone (practice
# mode, and the tests' own stand-in program): `offered` says whether this configuration has one, and everything the
# app shows or starts asks it first, so a real installation is neither looked for nor flown.
NOT_OFFERED = "rbench flies no launcher runner"


def offered(cfg):
    """True only where the stand-in is in use: practice mode, or a configuration that names its own stand-in."""
    return _Context(cfg, None).stand_in


def detect_offered(cfg):
    """detect(cfg) where the stand-in is in use, else the answer of a switched-off adapter (nothing is looked for)."""
    if offered(cfg):
        return detect(cfg)
    return {"installed": False, "mode": "off", "reason": NOT_OFFERED, "stand_in": False, "version": None,
            "version_source": None, "supported": None, "support": None, "install_dir": None, "cli": None,
            "engine_exe": None, "data_dir": None, "bundled_save": None, "problems": []}


def detect(cfg, environ=None):
    """Is Hawthorn installed, and where? Only files are read: nothing is started.

    Returns {"installed", "mode", "reason", "stand_in", "version", "version_source", "supported", "support",
    "install_dir", "cli", "engine_exe", "data_dir", "bundled_save", "problems"}. installed is true when
    hawthorn-cli.exe is in the installation folder (settings hawthorn.install_dir, else
    %LOCALAPPDATA%\\Programs\\Hawthorn); reason says in words why it is false ("Hawthorn not found (optional)",
    or switched off in the settings). supported and support are version_support(version): false marks an
    unsupported version, whose runs preflight() refuses. data_dir and bundled_save (Hawthorn's benchmark save,
    for save.import_hawthorn_save) are None when absent; problems lists what is missing of an installation that
    was found, and an unsupported version. In fake mode the stand-in's bundled save is a constructed folder in the
    data root (stand_in_save), written on first use. environ replaces os.environ (tests).
    """
    info = {"installed": False, "mode": "off" if switched_off(cfg) else "auto", "reason": None, "stand_in": False,
            "version": None, "version_source": None, "supported": None, "support": None, "install_dir": None,
            "cli": None, "engine_exe": None, "data_dir": None, "bundled_save": None, "problems": []}
    if info["mode"] == "off":
        info["reason"] = "the launcher runner is switched off in the settings (hawthorn.mode \"off\")"
        return info
    context = _Context(cfg, environ)
    if context.stand_in:
        problem = context.cli_problem()
        info.update(stand_in=True, installed=problem is None, reason=problem,
                    version="stand-in" if problem is None else None,
                    version_source="the stand-in for hawthorn-cli (fake mode or the tests' hawthorn.cli)",
                    cli=context.cli[0] if context.override else _FAKE_CLI,
                    data_dir=context.data_dir or None, install_dir=context.install_dir or None)
        if problem is None:
            info["supported"], info["support"] = version_support("stand-in")
            if context.save_dir:
                info["bundled_save"] = stand_in_save(cfg)
        return info
    install = install_folder(cfg, environ)
    info["install_dir"] = install
    cli = os.path.join(install, CLI_EXE) if install else None
    if not cli or not os.path.isfile(cli):
        info["reason"] = NOT_FOUND
        return info
    info.update(installed=True, cli=cli)
    info["version"], info["version_source"] = hawthorn_version(install)
    info["supported"], info["support"] = version_support(info["version"])
    if info["supported"] is False:
        info["problems"].append(info["support"])
    engine = os.path.join(install, *ENGINE_RELATIVE)
    if os.path.isfile(engine):
        info["engine_exe"] = engine
    else:
        info["problems"].append("the launcher runner's engine is missing: %s" % engine)
    data = data_folder(cfg, environ)
    if data and os.path.isdir(data):
        info["data_dir"] = data
    else:
        info["problems"].append("the launcher runner's data folder is missing: %s (settings hawthorn.data_dir)" % data)
    save = os.path.join(install, *(VIRAGE_RELATIVE + ("save",)))
    if os.path.isdir(save) and any(names for _base, _dirs, names in os.walk(save)):
        info["bundled_save"] = save
    return info


STAND_IN_SAVE = (("SARC0000~5a5a5a5a5a5a5a5a", "v3", "Benchmark - Island Road", 1792000000,
                  b"constructed benchmark slot of the Hawthorn stand-in\n" * 16),
                 ("Player~a5a5a5a5a5a5a5a5", "v3", "Player", 1792000000,
                  b"constructed player record of the Hawthorn stand-in\n" * 12))


def stand_in_save_dir(cfg):
    """Where the offline stand-in (fake mode) keeps its "bundled save": <data root>\\fake\\hawthorn-save."""
    return os.path.join(os.path.normpath(cfg["work_dir"]), "fake", "hawthorn-save")


def stand_in_save(cfg):
    """The stand-in's bundled save in fake mode, as Hawthorn's installation holds its own (a folder with only
    7952987A in it): constructed containers (save.write_container), the same bytes on every PC, written on first
    use into the data root's fake folder. Returns the folder, or None when it cannot be written."""
    folder = stand_in_save_dir(cfg)
    if os.path.isdir(os.path.join(folder, "7952987A")):
        return folder
    from . import save
    temporary = "%s.new-%d" % (folder, os.getpid())
    try:
        if os.path.isdir(temporary):
            shutil.rmtree(temporary)
        user = os.path.join(temporary, "7952987A", *save.CONSTRUCTED_USER)
        for container, version, title, seconds, payload in STAND_IN_SAVE:
            save.write_container(os.path.join(user, container), version, title, seconds, payload)
        for attempt in range(40):
            try:
                os.replace(temporary, folder)
                break
            except PermissionError:
                # A virus scanner or the indexer may still hold a file just written; the rename succeeds later.
                if attempt == 39 or os.path.isdir(os.path.join(folder, "7952987A")):
                    raise
                time.sleep(0.25)
    except OSError:
        shutil.rmtree(temporary, ignore_errors=True)
        return folder if os.path.isdir(os.path.join(folder, "7952987A")) else None
    return folder


def install_record(cfg):
    """The hashes of the hook, the flight plugin and the benchmark save Hawthorn flies with, computed from its
    installation: {"hook_sha256", "plugin_sha256", "save_sha256"} (save by SAVE_HASH_METHOD), None where the
    installation lacks the part. Read-only."""
    record = {"hook_sha256": None, "plugin_sha256": None, "save_sha256": None}
    install = install_folder(cfg)
    if not install:
        return record
    virage = os.path.join(install, *VIRAGE_RELATIVE)
    hook = os.path.join(virage, "shvi", "shvi_core.dll")
    plugin = os.path.join(virage, "shvi", "scenarios", "benchmark_flyover.asi")
    save = os.path.join(virage, "save")
    try:
        if os.path.isfile(hook):
            record["hook_sha256"] = _file_sha256(hook)
        if os.path.isfile(plugin):
            record["plugin_sha256"] = _file_sha256(plugin)
        if os.path.isdir(save):
            record["save_sha256"] = _tree_sha256(save)
    except OSError:
        pass
    return record


# ---------------------------------------------------------------- stopping a run's engines

def run_engines(info, processes=None):
    """The engine processes of a run that run now: [{"pid", "started", "why"}].

    info is what the run noted (the adapter's own record, or the run's lock for rbench-cli stop):
      "hawthorn_engine_exe"  the engine's process name (default hawthorn-engine.exe);
      "hawthorn_engines"     [{"pid", "started"}] the engines the run saw start (start time as FILETIME);
      "hawthorn_cli_pid", "hawthorn_cli_started"  the run's hawthorn-cli: while that process still runs, every
                             engine created after it started is the run's (Hawthorn runs one engine at a time,
                             and a run starts only when none runs).
    Nothing else is ever named: not Hawthorn's launcher or starters, not an engine the player started.
    processes replaces list_processes() (tests).
    """
    info = info or {}
    name = str(info.get("hawthorn_engine_exe") or ENGINE_EXE).lower()
    if name in LAUNCHER_EXES:
        return []
    listed = {}
    for entry in info.get("hawthorn_engines") or []:
        if isinstance(entry, dict) and isinstance(entry.get("pid"), int) and entry["pid"] > 0:
            started = entry.get("started")
            listed[entry["pid"]] = started if isinstance(started, int) else None
    cli_pid, cli_started = info.get("hawthorn_cli_pid"), info.get("hawthorn_cli_started")
    cli_runs = (isinstance(cli_pid, int) and isinstance(cli_started, int) and _pid_alive(cli_pid)
                and _start_time(cli_pid) == cli_started)
    found = []
    for pid, _parent, exe in (list_processes() if processes is None else processes):
        if str(exe).lower() != name:
            continue
        started = _start_time(pid)
        if pid in listed and (listed[pid] is None or started is None or started == listed[pid]):
            found.append({"pid": pid, "started": listed[pid] if listed[pid] is not None else started,
                          "why": "seen by the run"})
        elif cli_runs and started is not None and started >= cli_started:
            found.append({"pid": pid, "started": started,
                          "why": "started after the run's hawthorn-cli, which still runs"})
    return found


def _engine_runs(entry):
    """True while the engine still runs (the same process: its start time, when it can be read)."""
    if not _pid_alive(entry["pid"]):
        return False
    now = _start_time(entry["pid"])
    return entry.get("started") is None or now is None or now == entry["started"]


def _end_engine(entry, name):
    """TerminateProcess on one engine of the run, after checking again that the process id still names it (its
    file name and start time). Never anything else."""
    current = [exe for pid, _parent, exe in list_processes() if pid == entry["pid"]]
    if not current or current[0].lower() != name or current[0].lower() in LAUNCHER_EXES:
        return False
    if entry.get("started") is not None and _start_time(entry["pid"]) != entry["started"]:
        return False
    return _terminate(entry["pid"])


def stop_engines(info, log, wait_s=20, tick=None, done=None, report=None, hurry=None):
    """Steps 2 to 4 of a Hawthorn stop (design 5) for the engines of one run (run_engines(info)).

    WM_SYSCOMMAND / SC_CLOSE to every visible top-level window of each engine, a wait of up to wait_s seconds
    for them to end (a window that appears meanwhile gets its close too), then, as the last resort,
    TerminateProcess on those engines only. Escape is not sent: it did not end a job. Hawthorn's launcher and
    starters are never closed or ended.

    log takes one line. tick(), when given, is called while waiting (the adapter reads hawthorn-cli's output
    there). done(), when given, must also be true before the wait ends early (the adapter: its hawthorn-cli has
    ended); it lets a stop wait for an engine that has not started yet. hurry(), when given and true during the
    wait (a forced stop, a second Ctrl+C, a closing console), cuts the wait short: the last resort follows at
    once. report, when a dict, receives {"engines", "windows", "window_closed", "ended", "killed", "left",
    "seconds", "hurried"}: window_closed is true when a close was posted to at least one window (flag
    hawthorn_window_closed), killed lists the engines ended by force (flag runner_killed).

    Returns what still runs of the run's engines: [{"pid", "started", "why"}].
    """
    report = report if isinstance(report, dict) else {}
    report.update(engines=[], windows=0, window_closed=False, ended=[], killed=[], left=[], seconds=None,
                  hurried=False)
    info = info or {}
    name = str(info.get("hawthorn_engine_exe") or ENGINE_EXE).lower()
    began = time.monotonic()
    known = {}
    posted = {}

    def look():
        for entry in run_engines(info):
            if entry["pid"] not in known:
                known[entry["pid"]] = entry
                report["engines"].append(entry["pid"])
        for pid, entry in known.items():
            if not _engine_runs(entry):
                continue
            handles = _close_windows(pid, posted.setdefault(pid, set()))
            if handles:
                posted[pid].update(handles)
                report["windows"] += len(handles)
                report["window_closed"] = True
                log("close sent to %d window(s) of the engine, process %d (WM_SYSCOMMAND/SC_CLOSE)"
                    % (len(handles), pid))

    def running():
        return [entry for entry in known.values() if _engine_runs(entry)]

    look()
    if not known and done is None:
        report["seconds"] = round(time.monotonic() - began, 1)
        return []
    if known and not report["window_closed"]:
        log("the engine has no visible window yet: waiting for one to close")
    end = began + max(0.0, float(wait_s))
    next_look = time.monotonic() + TIMING["close_rescan_s"]
    while True:
        if tick is not None:
            tick()
        if not running() and (done is None or done()):
            break
        now = time.monotonic()
        if now >= end:
            break
        if hurry is not None and hurry():
            report["hurried"] = True
            break
        if now >= next_look:
            look()
            next_look = now + TIMING["close_rescan_s"]
        time.sleep(TIMING["poll_s"])
    left = running()
    if left:
        for entry in left:
            if _end_engine(entry, name):
                report["killed"].append(entry["pid"])
                if report["hurried"]:
                    log("the stop cannot wait any longer: the engine, process %d, ended by force (last resort)"
                        % entry["pid"])
                else:
                    log("the engine, process %d, did not end within %d s of the close: ended by force (last "
                        "resort)" % (entry["pid"], round(float(wait_s))))
            else:
                log("WARNING the engine, process %d, could not be ended" % entry["pid"])
        end = time.monotonic() + (min(1.0, TIMING["kill_wait_s"]) if report["hurried"] else TIMING["kill_wait_s"])
        while running() and time.monotonic() < end:
            if tick is not None:
                tick()
            time.sleep(TIMING["poll_s"])
        left = running()
    still = {entry["pid"] for entry in left}
    report["ended"] = [pid for pid in report["engines"] if pid not in still]
    report["left"] = sorted(still)
    report["seconds"] = round(time.monotonic() - began, 1)
    for entry in left:
        log("WARNING the engine, process %d, still runs" % entry["pid"])
    return [dict(entry) for entry in left]


# ---------------------------------------------------------------- configuration and preset

def hawthorn_block(preset):
    """console, profile and set of a preset's "hawthorn" object, checked and normalised.

    Returns {"console", "profile", "set" (ordered, values as text), "notes", "ignored"}.
    Raises HawthornError for a block that hawthorn-cli would refuse.
    """
    preset = preset or {}
    block = preset.get("hawthorn")
    if block is None:
        block = {}
    if not isinstance(block, dict):
        raise HawthornError("the preset's 'hawthorn' entry must be an object with console, profile and set")
    console = block.get("console") or preset.get("console") or "series-x"
    if console not in CONSOLES:
        raise HawthornError("the preset's launcher-runner console must be one of %s, not %r" % (", ".join(CONSOLES), console))
    profile = block.get("profile")
    if profile is not None:
        if not isinstance(profile, str) or not profile.strip():
            raise HawthornError("the preset's launcher-runner profile must be a name or null")
        profile = profile.strip()
    raw = block.get("set")
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise HawthornError("the preset's launcher-runner 'set' must be an object of setting names and values")
    settings = {}
    notes = []
    for key, value in raw.items():
        if not isinstance(key, str) or not _SET_KEY.match(key):
            raise HawthornError("not a launcher-runner setting name: %r" % (key,))
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise HawthornError("launcher-runner setting %s: the value must be text or a number, not %r" % (key, value))
        text = str(value).strip()
        if not 1 <= len(text) <= 64:
            raise HawthornError("launcher-runner setting %s: the value must have 1 to 64 characters" % key)
        settings[key] = text
    if "frame_rate_cap" in settings:
        # hawthorn-cli takes frame_rate_cap as another name of frame_rate and refuses both together
        # ("--set frame_rate_cap: given twice"; seen with --dry-run).
        cap = settings.pop("frame_rate_cap")
        if cap == "0":
            cap = "unlocked"
        if "frame_rate" in settings and settings["frame_rate"] != cap:
            raise HawthornError("the preset sets frame_rate=%s and frame_rate_cap=%s: for hawthorn-cli they are "
                                "one setting; keep one" % (settings["frame_rate"], cap))
        if "frame_rate" in settings:
            notes.append("frame_rate_cap dropped: hawthorn-cli takes it as another name of frame_rate")
        else:
            settings["frame_rate"] = cap
            notes.append("frame_rate_cap passed as frame_rate=%s" % cap)
    ignored = sorted(key for key in block if key not in BLOCK_KEYS)
    return {"console": console, "profile": profile, "set": settings, "notes": notes, "ignored": ignored}


def default_route(block):
    """The route a block asks for when nothing is known about the profile: the profile first."""
    if block["profile"]:
        return "profile"
    if block["set"]:
        return "matrix"
    return "plain"


def profile_document(preset):
    """The Hawthorn preset document to save once as a profile, or None.

    From the preset's hawthorn object: "profile_template" (a whole hawthorn-preset document), or
    "profile_settings" (its "settings" object) with "profile" as the name.  The name is "profile"
    when given, else the template's own.  The player saves it once with
        hawthorn-cli profile save NAME --from - < NAME.json     (Hawthorn asks in its own dialog)
    """
    block = (preset or {}).get("hawthorn") or {}
    if not isinstance(block, dict):
        return None
    template = block.get("profile_template")
    if isinstance(template, dict) and isinstance(template.get("settings"), dict):
        document = dict(template)
        name = block.get("profile") or template.get("name")
        if not isinstance(name, str) or not name.strip():
            return None
        document["name"] = name.strip()
        document.setdefault("format", "hawthorn-preset")
        document.setdefault("version", 1)
        document.setdefault("graphics_version", 1)
        return document
    if block.get("profile") and isinstance(block.get("profile_settings"), dict):
        return {"format": "hawthorn-preset", "version": 1, "name": block["profile"], "graphics_version": 1,
                "settings": block["profile_settings"]}
    return None


def profile_save_command(cfg, name, path):
    """The command line the player runs once, in cmd.exe, to save a profile from its file."""
    program = os.path.join(install_folder(cfg) or "", CLI_EXE)
    return '"%s" profile save "%s" --from - < "%s"' % (program, name, path)


def write_profile_document(cfg, preset):
    """Write profile_document() to <work_dir>\\hawthorn-profiles\\NAME.json and return the path, or None."""
    document = profile_document(preset)
    if document is None:
        return None
    folder = os.path.join(os.path.normpath(cfg["work_dir"]), "hawthorn-profiles")
    os.makedirs(folder, exist_ok=True)
    name = re.sub(r"[^A-Za-z0-9._-]", "_", document["name"])
    path = os.path.join(folder, name + ".json")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(document, handle)
        handle.write("\n")
    return path


def _zone_list(zones):
    if zones is None:
        zones = sorted(ZONE_FALLBACK)
    try:
        cleaned = sorted({int(zone) for zone in zones})
    except (TypeError, ValueError):
        raise HawthornError("zones must be a list of zone numbers, not %r" % (zones,))
    if not cleaned or cleaned[0] < 1:
        raise HawthornError("zones must name at least one zone, counted from 1")
    return cleaned


def _check_route(block, route):
    route = route or default_route(block)
    if route not in ROUTES:
        raise HawthornError("unknown route %r (known: %s)" % (route, ", ".join(ROUTES)))
    if route == "profile" and not block["profile"]:
        raise HawthornError("the profile route needs the preset's hawthorn.profile")
    if route == "matrix" and not block["set"]:
        raise HawthornError("the matrix route needs the preset's hawthorn.set")
    return route


def build_command(cfg, preset, zones, warm, route=None):
    """The exact hawthorn-cli command line of a run (docs\\cli.md, the two `bench` forms).

    route "profile": the plain form with --profile (one game; --warm allowed); "matrix": the matrix
    form with one --set a key (--warm refused by Hawthorn, so left out) and --shots off; "plain":
    neither.  Without a route, the profile is preferred when the preset names one.

    --shots off: Hawthorn's captures (up to 12, read back from the card) are taken inside the measured
    windows at the quarter marks; the source runners take none.  docs\\cli.md lists --shots among the
    matrix options only, so the plain and profile forms are left as they are.
    """
    context = _Context(cfg)
    block = hawthorn_block(preset)
    route = _check_route(block, route)
    command = list(context.cli) + ["bench", context.game, "--zones", ",".join(str(z) for z in _zone_list(zones))]
    if warm and route != "matrix":
        command.append("--warm")
    if route == "profile":
        command += ["--profile", block["profile"]]
    command += ["--console", block["console"]]
    if route == "matrix":
        for key, value in block["set"].items():
            command += ["--set", "%s=%s" % (key, value)]
        command += ["--shots", "off"]
    command.append("--json")
    return command


def clean_environment(base=None):
    """(environment for hawthorn-cli, names removed): the caller's, without engine, benchmark and runner variables."""
    source = os.environ if base is None else base
    env = {}
    removed = []
    for name, value in source.items():
        upper = name.upper()
        if upper in ENV_REMOVE_NAMES or upper.startswith(ENV_REMOVE_PREFIXES):
            removed.append(name)
        else:
            env[name] = value
    return env, sorted(removed)


def _bench_switched_off(base=None):
    source = os.environ if base is None else base
    for name, value in source.items():
        if name.upper() == "HAWTHORN_CLI_BENCH_OUTPUT" and value.strip() == "0":
            return True
    return False


def _route_parts(context):
    """[(name, seconds)] of the route's zones from Hawthorn's own tracks.json; the built-in table otherwise."""
    if not context.stand_in:
        tracks = _read_json(os.path.join(context.install_dir, "native", "benchmark", "virage", "tracks.json"))
        try:
            parts = [(str(zone["part"]), float(zone["seconds"])) for zone in tracks["routes"][0]["zones"]]
            if parts:
                return parts
        except (TypeError, KeyError, IndexError, ValueError):
            pass
    return [ZONE_FALLBACK[number] for number in sorted(ZONE_FALLBACK)]


def _zone_info(parts, zone):
    if 1 <= zone <= len(parts):
        return parts[zone - 1]
    return ("zone-%d" % zone, 180.0)


def _whole(number):
    return int(number) if float(number) == int(number) else number


def plan_passes(cfg, preset, zones, warm, route=None):
    """The passes a run is expected to have, before Hawthorn's own plan is known."""
    context = _Context(cfg)
    block = hawthorn_block(preset)
    route = _check_route(block, route)
    parts = _route_parts(context)
    laps = [False, True] if (warm and route != "matrix") else [True]
    passes = []
    for measured in laps:
        for zone in _zone_list(zones):
            name, seconds = _zone_info(parts, zone)
            passes.append({"pass": len(passes) + 1, "zone": zone, "name": name,
                           "seconds": _whole(seconds), "measured": measured})
    return passes


def estimate_seconds(cfg, preset, zones, warm, games=None, route=None):
    """{"games", "expected_s", "timeout_s", "per_game_timeout_s"} for a run.

    Expected: load about 66 s, 15.2 s before each flight, the flights, 17 s to end (measured on both
    existing runs).  A matrix job plays the base at least twice (two references), and a throwaway
    game first when Hawthorn's counter asks for one: games is then the plan line's count.
    """
    context = _Context(cfg)
    block = hawthorn_block(preset)
    route = _check_route(block, route)
    parts = _route_parts(context)
    seconds = [_zone_info(parts, zone)[1] for zone in _zone_list(zones)]
    laps = 2 if (warm and route != "matrix") else 1
    if games is None:
        games = 2 if route == "matrix" else 1
    expected = TIMING["load_expected_s"] + laps * sum(TIMING["pass_expected_s"] + s for s in seconds) \
        + TIMING["exit_expected_s"]
    limit = TIMING["load_limit_s"] + laps * sum(TIMING["pass_overhead_s"] + s for s in seconds) \
        + TIMING["exit_margin_s"]
    total = games * limit
    if context.timeout_s:
        total = float(context.timeout_s)
    return {"games": games, "expected_s": round(games * expected), "timeout_s": total,
            "per_game_timeout_s": limit}


# ---------------------------------------------------------------- reading files

def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def read_jsonl(path):
    """Every complete JSON object line of a file; a torn or foreign line is skipped."""
    objects = []
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if isinstance(value, dict):
                    objects.append(value)
    except OSError:
        pass
    return objects


def scenario_summary(path):
    """What a scenario.jsonl says happened: passes started and finished, first and last marks."""
    summary = {"events": 0, "qpc_hz": None, "first_qpc": None, "last_qpc": None, "session_finish_qpc": None,
               "passes_started": [], "passes_finished": [], "errors": []}
    current = None
    flying = False
    for event in read_jsonl(path):
        kind, name, ticks = event.get("event"), event.get("name"), event.get("qpc_ticks")
        summary["events"] += 1
        if isinstance(ticks, int):
            if summary["first_qpc"] is None:
                summary["first_qpc"] = ticks
            summary["last_qpc"] = ticks
        if summary["qpc_hz"] is None and isinstance(event.get("qpc_hz"), int):
            summary["qpc_hz"] = event["qpc_hz"]
        if kind == "pass":
            try:
                current = int(name)
            except (TypeError, ValueError):
                current = None
            flying = False
            if current is not None:
                summary["passes_started"].append(current)
        elif kind == "phase" and name == "flight":
            flying = True
        elif kind == "finish" and name == "flyover":
            if current is not None and flying and current not in summary["passes_finished"]:
                summary["passes_finished"].append(current)
            flying = False
        elif kind == "finish" and name == "session":
            summary["session_finish_qpc"] = ticks
        elif kind == "error":
            summary["errors"].append(str(name))
    return summary


def passes_from_plan(plan, parts=None):
    """run.json passes from Hawthorn's bench-plan.json: pass numbers as in its scenario.jsonl."""
    route_parts = ((plan.get("route") or {}).get("parts")) or []
    rounds = plan.get("rounds") or 1
    passes = []
    for index, entry in enumerate(plan.get("passes") or [], 1):
        zone = int(entry["zone"])
        if 1 <= zone <= len(route_parts) and isinstance(route_parts[zone - 1], dict):
            name = route_parts[zone - 1].get("part")
            seconds = route_parts[zone - 1].get("seconds")
        else:
            name, seconds = _zone_info(parts or [ZONE_FALLBACK[n] for n in sorted(ZONE_FALLBACK)], zone)
            seconds = _whole(seconds)
        item = {"pass": index, "zone": zone, "name": name, "seconds": seconds,
                "measured": not bool(entry.get("warmup"))}
        if rounds != 1:
            item["round"] = entry.get("round")
        passes.append(item)
    return passes


def expand_folder(text, data_dir):
    """A folder as Hawthorn prints it (masked, or relative to its benchmarks folder) as a real path.

    Hawthorn hides the player's folders as %HAWTHORN%, %APPDATA%, %LOCALAPPDATA%, %USERPROFILE%.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    path = text.strip()
    replacements = {"%HAWTHORN%": data_dir}
    for name in ("APPDATA", "LOCALAPPDATA", "USERPROFILE"):
        if os.environ.get(name):
            replacements["%" + name + "%"] = os.environ[name]
    for mask, real in replacements.items():
        position = path.upper().find(mask)
        if position >= 0 and real:
            path = path[:position] + real + path[position + len(mask):]
    if not os.path.isabs(path):
        path = os.path.join(data_dir, "benchmarks", path)
    return os.path.normpath(path)


def _folder_names(folder):
    try:
        return {name for name in os.listdir(folder) if os.path.isdir(os.path.join(folder, name))}
    except OSError:
        return set()


def newest_new_folder(benchmarks_dir, before, sweep):
    """The newest run folder that was not there before the start; names begin with the UTC time."""
    fresh = sorted(_folder_names(benchmarks_dir) - set(before))
    preferred = [name for name in fresh if name.endswith("-sweep") == bool(sweep)]
    chosen = preferred or fresh
    return os.path.join(benchmarks_dir, chosen[-1]) if chosen else None


def step_folders(job_dir):
    """[(n, path)] of a sweep or matrix folder's step-<n> folders, in order."""
    steps = []
    try:
        names = os.listdir(job_dir)
    except OSError:
        return steps
    for name in names:
        match = re.match(r"step-(\d+)$", name)
        if match and os.path.isdir(os.path.join(job_dir, name)):
            steps.append((int(match.group(1)), os.path.join(job_dir, name)))
    return sorted(steps)


def select_step(job_dir, games, warm, block=None):
    """The game of a matrix job to import: (n, path, info) or None.

    docs\\cli.md, "Matrix": the base is the game's settings with each --set applied, and every
    reference plays the base; a throwaway game (first, when Hawthorn's counter asks for one) is never
    measured.  So the game to import is a complete reference that is not the throwaway, whose
    bench-settings.json shows the asked values (block: hawthorn_block()), preferably not marked
    first_after_prep; of those the first, or the last when a warm lap was asked for.
    `games` is the plan line's list ({"index", "role", ...}); step-<n> is taken as its game n, and a
    step's own results.json (origin.throwaway) overrides the plan.  info["reason"] says why.
    """
    roles = {}
    for game in games or []:
        if isinstance(game, dict) and isinstance(game.get("index"), int):
            roles[game["index"]] = game.get("role")
    steps = []
    for number, path in step_folders(job_dir):
        results = _read_json(os.path.join(path, "results.json")) or {}
        origin = results.get("origin") if isinstance(results.get("origin"), dict) else {}
        settings = _read_json(os.path.join(path, "bench-settings.json"))
        role = roles.get(number) or "reference"
        if origin.get("throwaway"):
            role = "throwaway"
        differs = None
        if block is not None and isinstance(settings, dict):
            differs = [row["key"] for row in compare_applied(block, settings) if row["match"] is False]
        steps.append({"step": number, "path": path, "role": role, "status": results.get("status"),
                      "complete": results.get("status") == "complete",
                      "first_after_prep": bool(origin.get("first_after_prep")),
                      "pure": settings.get("pure") if isinstance(settings, dict) else None,
                      "settings_differ": differs,
                      "has_scenario": os.path.isfile(os.path.join(path, "scenario.jsonl"))})
    references = [step for step in steps if step["role"] == "reference"]
    complete = [step for step in references if step["complete"]]
    reasons = []
    if complete:
        pool = [step for step in complete if not step["settings_differ"]]
        if not pool:
            pool = complete
            reasons.append("no complete reference shows every asked value in its bench-settings.json")
        fresh = [step for step in pool if not step["first_after_prep"]]
        if fresh:
            if len(fresh) < len(pool):
                reasons.append("a reference marked first_after_prep (about 3 % slower) was passed over")
            pool = fresh
        chosen = pool[-1] if warm else pool[0]
        reasons.insert(0, "the %s complete reference (the base: the game's settings with every --set applied)"
                       % ("last" if warm else "first"))
    else:
        with_marks = [s for s in references if s["has_scenario"]] or \
            [s for s in steps if s["has_scenario"] and s["role"] != "throwaway"]
        chosen = with_marks[0] if with_marks else None
        reasons.append("no reference is complete: the first game with flight marks, for what it flew")
    if chosen is None:
        return None
    throwaways = [step["step"] for step in steps if step["role"] == "throwaway"]
    if throwaways:
        reasons.append("throwaway game(s) not measured: step-%s" % ", step-".join(str(n) for n in throwaways))
    earlier = [step for step in steps if step["step"] < chosen["step"] and step["has_scenario"]]
    info = {"steps": [{k: v for k, v in step.items() if k != "path"} for step in steps],
            "games_before": len(earlier), "role": chosen["role"], "complete": chosen["complete"],
            "settings_match": None if chosen["settings_differ"] is None else not chosen["settings_differ"],
            "reason": "; ".join(reasons)}
    return chosen["step"], chosen["path"], info


def find_engine_log(data_dir, run_dir, started_unix):
    """Hawthorn's engine log of a run: the one of engine.log, engine.1.log ... that names the run folder."""
    name = os.path.basename(os.path.normpath(run_dir))
    parent = os.path.basename(os.path.dirname(os.path.normpath(run_dir)))
    if re.match(r"step-\d+$", name):
        pattern = re.compile(re.escape(parent.encode("ascii", "replace")) + rb"[\\/]+"
                             + name.encode("ascii") + rb"(?!\d)")
    else:
        pattern = re.compile(re.escape(name.encode("ascii", "replace")))
    for candidate in ["engine.log"] + ["engine.%d.log" % n for n in range(1, 5)]:
        path = os.path.join(data_dir, candidate)
        try:
            if os.path.getmtime(path) < started_unix - 60 or os.path.getsize(path) > IMPORT_SIZE_LIMIT:
                continue
            with open(path, "rb") as handle:
                if pattern.search(handle.read()):
                    return path
        except OSError:
            continue
    return None


def launcher_log_since(data_dir, started_unix):
    """The lines Hawthorn's launcher logged from the start of the run on (its stamps are UTC)."""
    lines = []
    floor = datetime.fromtimestamp(started_unix - 2, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        with open(os.path.join(data_dir, "launcher.log"), "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                stamp = line[:20]
                if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", stamp) and stamp >= floor:
                    lines.append(line.rstrip("\r\n"))
    except OSError:
        pass
    return lines


def _exit_origin_pid(data_dir, started_unix):
    """The engine's process id as it wrote it at its end (exit-origin.txt), when written during this run."""
    try:
        with open(os.path.join(data_dir, "exit-origin.txt"), "r", encoding="utf-8", errors="replace") as handle:
            first = handle.readline()
    except OSError:
        return None
    pid = re.search(r"\bpid=(\d+)", first)
    stamp = re.search(r"\bunix=(\d+)", first)
    if pid and stamp and int(stamp.group(1)) >= started_unix - 5:
        return int(pid.group(1))
    return None


def hook_ready_qpc(shvi_log, pair, not_before_qpc, hz):
    """QPC of the hook's 'ready:' line.  The log stamps local time of day; pair is a (qpc, unix) pair."""
    stamp = None
    try:
        with open(shvi_log, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                match = re.match(r"\[(\d{2}):(\d{2}):(\d{2})\.(\d{3})\]\s+ready: ", line)
                if match:
                    stamp = [int(part) for part in match.groups()]
                    break
    except OSError:
        return None
    if stamp is None or not_before_qpc is None:
        return None
    floor_unix = pair[1] + (not_before_qpc - pair[0]) / hz
    floor_local = datetime.fromtimestamp(floor_unix).astimezone()
    candidate = floor_local.replace(hour=stamp[0], minute=stamp[1], second=stamp[2], microsecond=stamp[3] * 1000)
    if candidate < floor_local - timedelta(hours=1):
        candidate += timedelta(days=1)
    ticks = pair[0] + int(round((candidate.timestamp() - pair[1]) * hz))
    if ticks < not_before_qpc - hz or ticks > not_before_qpc + 3600 * hz:
        return None
    return ticks


def import_run(source_dir, run_dir, data_dir=None, started_unix=None):
    """Copy Hawthorn's run folder into <run_dir>\\hawthorn. Returns {"files", "missing", "engine_log"}.

    Hawthorn's folder is only read.  The engine's log is not in its run folder; it is taken from
    Hawthorn's data folder when one of the logs there names this run.
    """
    target = os.path.join(run_dir, "hawthorn")
    os.makedirs(target, exist_ok=True)
    copied = []
    missing = []

    def take(relative, required):
        source = os.path.join(source_dir, relative.replace("/", os.sep))
        if not os.path.isfile(source):
            if required:
                missing.append(relative)
            return
        if os.path.getsize(source) > IMPORT_SIZE_LIMIT:
            missing.append(relative + " (too large)")
            return
        dest = os.path.join(target, relative.replace("/", os.sep))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(source, dest)
        copied.append(relative)

    for relative in IMPORT_REQUIRED:
        take(relative, True)
    for relative in IMPORT_OPTIONAL:
        take(relative, False)
    try:
        names = sorted(os.listdir(source_dir))
    except OSError:
        names = []
    for name in names:
        if any(re.match(pattern, name) for pattern in IMPORT_PATTERNS):
            take(name, False)
    result = {"files": copied, "missing": missing, "engine_log": None}
    if data_dir and started_unix is not None:
        log_path = find_engine_log(data_dir, source_dir, started_unix)
        if log_path:
            shutil.copyfile(log_path, os.path.join(target, "engine.log"))
            copied.append("engine.log")
            result["engine_log"] = os.path.basename(log_path)
        lines = launcher_log_since(data_dir, started_unix)
        if lines:
            with open(os.path.join(target, "launcher.log"), "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(lines) + "\n")
            copied.append("launcher.log")
        for name in SESSION_LOGS:
            source = os.path.join(data_dir, name)
            try:
                if os.path.getmtime(source) < started_unix - 5 or os.path.getsize(source) > IMPORT_SIZE_LIMIT:
                    continue
                shutil.copyfile(source, os.path.join(target, name))
            except OSError:
                continue
            copied.append(name)
    return result


def rbench_profile_sha256(cfg):
    """The hash of rbench's own copy of the settings profile container, the one a source runner's run copies
    (datadir.find_container: the active profile snapshot, else an older setup's copy), or None when there is
    none, it is broken, or cfg names no work folder. Reads only; never fails a run."""
    if not (cfg or {}).get("work_dir"):
        return None
    try:
        found = datadir.find_container(cfg)
    except Exception:  # a broken setup must not fail a Hawthorn run: this record is information only
        return None
    return found.get("sha256") if found.get("state") in ("ok", "unlisted") else None


def profile_container_record(game_dir, cfg):
    """The settings profile container in a Hawthorn run's data folder, hashed as rbench's own copy is
    (datadir.digest over datadir.container_files), for run.json profile_container. Hawthorn's folder is only read.
    vendor_sha256 and same_as_vendor (names kept for the readers of rbench-run-1 records) compare it with
    rbench's own copy (rbench_profile_sha256)."""
    find_containers, container_files = datadir.find_containers, datadir.container_files
    title = os.path.join(game_dir, "data", "7952987A")
    found = find_containers(title) if os.path.isdir(title) else []
    own_sha = rbench_profile_sha256(cfg)
    if len(found) != 1:
        return {"in_place": False, "source": "the launcher runner's run folder",
                "reason": "the launcher runner's run folder holds %s settings profile container(s) under data\\7952987A"
                % len(found), "vendor_sha256": own_sha}
    container = found[0]
    files = container_files(container)
    sha = datadir.digest(files)
    versions = sorted(name for name in os.listdir(container) if os.path.isdir(os.path.join(container, name)))
    return {"in_place": True, "source": "the launcher runner's run folder", "name": os.path.basename(container),
            "container": os.path.relpath(container, title).replace("\\", "/"), "versions": versions,
            "files": len(files), "sha256": sha, "vendor_sha256": own_sha,
            "same_as_vendor": (sha == own_sha) if own_sha else None}


# ---------------------------------------------------------------- what Hawthorn applied

def _same(asked, applied):
    if applied is None:
        return None
    return str(asked).strip().lower() == str(applied).strip().lower()


def compare_applied(block, settings, graphics=None):
    """Rows {"key", "asked", "applied", "match"} for the console and every `set` key Hawthorn records.

    settings is its bench-settings.json, graphics its graphics.json of the run.  match is None where
    the run's files do not record the setting.
    """
    settings = settings or {}
    graphics = graphics or {}
    title = graphics.get("title_settings") or {}
    rows = [{"key": "console", "asked": block["console"], "applied": settings.get("console"),
             "match": _same(block["console"], settings.get("console"))}]
    for key, asked in block["set"].items():
        applied = None
        match = None
        if key == "frame_rate":
            cap = settings.get("frame_rate_cap", graphics.get("frame_rate_cap"))
            if cap is not None:
                applied = "unlocked" if cap in (0, "0") else str(cap)
                match = _same(asked, applied)
        elif key in ("resolution", "upscaler", "upscaler_mode", "frame_generation", "reflex"):
            applied = settings.get(key)
            if applied is None and key == "resolution":
                applied = title.get("resolution")
            match = _same(asked, applied)
        elif key == "texture_detail" and "texture_detail" in graphics:
            names = {0: "full", 1: "1 level down", 2: "2 levels down"}
            applied = names.get(graphics["texture_detail"], graphics["texture_detail"])
            match = _same(asked, applied)
        elif key in ("draw_distance", "crowd_density", "traffic_density") and key in graphics:
            applied = "%s%%" % graphics[key]
            match = _same(asked, applied)
        elif key == "upscaler_sharpening" and "sharpen" in graphics:
            applied = "off" if graphics["sharpen"] in (0, 0.0) else str(graphics["sharpen"])
            match = _same(asked, applied)
        elif key in title:
            applied = title[key]
            match = _same(asked, applied)
        rows.append({"key": key, "asked": asked, "applied": applied, "match": match})
    return rows


# ---------------------------------------------------------------- outcome

def _failure_text(result):
    parts = []
    for key in ("failure", "failure_cause", "reason"):
        value = (result or {}).get(key)
        if value:
            parts.append("%s %s" % (key, value if isinstance(value, str) else json.dumps(value, sort_keys=True)))
    return "; ".join(parts)


def map_outcome(exit_code, result, error, passes_planned, passes_finished, folder_found, stop_reason=None):
    """(status, failure) of our run from what Hawthorn said and what its scenario file shows.

    status is complete when every planned pass finished and Hawthorn calls the run complete,
    incomplete when at least one pass finished, failed when none did, aborted when the run was
    stopped: by us for the user or a foreign process, or in Hawthorn (exit code 5).
    stop_reason is None, "timeout", "user_abort" or "foreign_process:<name>".
    """
    result = result if isinstance(result, dict) else None
    error = error if isinstance(error, dict) else None
    hawthorn_status = (result or {}).get("status")
    details = []
    if exit_code is not None:
        details.append("hawthorn-cli exit code %s (%s)" % (exit_code, EXIT_MEANING.get(exit_code, "not documented")))
    else:
        details.append("hawthorn-cli did not end")
    if error:
        reason = error.get("reason_id")
        details.append("error%s: %s" % (" [%s]" % reason if reason else "", error.get("message")))
    if result:
        details.append("launcher-runner status %s" % hawthorn_status)
        text = _failure_text(result)
        if text:
            details.append(text)
    details.append("%d of %d passes finished" % (passes_finished, passes_planned))
    detail = "; ".join(details)
    by_passes = "incomplete" if passes_finished >= 1 else "failed"

    if stop_reason == "user_abort":
        return "aborted", {"code": "user_abort", "detail": "stopped by the user; " + detail}
    if stop_reason in ("stop_requested", "console_closed"):
        words = (STOP_REQUESTED_WORDS if stop_reason == "stop_requested" else "the console window was closed")
        return "aborted", {"code": stop_reason, "detail": "%s; %s" % (words, detail)}
    if stop_reason and stop_reason.startswith("foreign_process"):
        return "aborted", {"code": "foreign_process",
                           "detail": "%s appeared; %s" % (stop_reason.partition(":")[2] or "another runner", detail)}
    if stop_reason == "timeout":
        return by_passes, {"code": "hawthorn_timeout", "detail": "no end within the time allowed; " + detail}

    said_complete = exit_code == 0 and error is None and hawthorn_status in ("complete", "done")
    if said_complete:
        if not folder_found:
            return "failed", {"code": "hawthorn_folder_missing",
                              "detail": "the launcher runner's run folder was not found; " + detail}
        if passes_planned and passes_finished >= passes_planned:
            return "complete", None
        return by_passes, {"code": "hawthorn_passes_missing", "detail": detail}
    if exit_code == 5:
        return "aborted", {"code": "hawthorn_interrupted", "detail": detail}
    if error and error.get("reason_id") == "not_found" and "profile" in str(error.get("message", "")).lower():
        code = "hawthorn_profile_missing"
    elif exit_code in EXIT_FAILURE:
        code = EXIT_FAILURE[exit_code]
    elif exit_code == 0 and result is None:
        code = "hawthorn_no_result"
    elif exit_code == 0:
        code = "hawthorn_" + str(hawthorn_status or "failed")
    else:
        code = "hawthorn_exit"
    return by_passes, {"code": code, "detail": detail}


# ---------------------------------------------------------------- reads through the command line

def _run_cli(context, arguments, timeout_s):
    """Run a short hawthorn-cli command. Returns (exit code, JSON objects, other stdout lines, stderr text)."""
    env, _removed = clean_environment()
    try:
        done = subprocess.run(list(context.cli) + list(arguments), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=timeout_s,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise HawthornError("hawthorn-cli %s gave no answer within %d s" % (" ".join(arguments), timeout_s))
    except OSError as error:
        raise HawthornError("hawthorn-cli could not be started (%s): %s" % (context.cli[0], error))
    objects, other = [], []
    for line in done.stdout.decode("utf-8-sig", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except ValueError:
            value = None
        if isinstance(value, dict):
            objects.append(value)
        else:
            other.append(line)
    return done.returncode, objects, other, done.stderr.decode("utf-8", "replace").strip()


def read_status(cfg):
    """The `status` line of `hawthorn-cli status <game> --json`.  A read: it starts no engine."""
    context = _Context(cfg)
    problem = context.cli_problem()
    if problem:
        raise HawthornError(problem)
    code, objects, other, errors = _run_cli(context, ["status", context.game, "--json"], TIMING["status_timeout_s"])
    for value in objects:
        if value.get("event") == "status":
            return value
    for value in objects:
        if value.get("event") == "error":
            raise HawthornError("hawthorn-cli status: %s [%s] (exit code %s)"
                                % (value.get("message"), value.get("reason_id"), code))
    raise HawthornError("hawthorn-cli status gave no status line (exit code %s): %s"
                        % (code, errors or "; ".join(other) or "no output"))


def status_problems(status, game):
    """Why a benchmark must not start now, from a status line; empty when Hawthorn is ready."""
    problems = []
    if status.get("engine_running") or status.get("engines"):
        problems.append("a launcher-runner engine is running")
    if status.get("window") != "closed":
        state = " (%s)" % status["window_state"] if status.get("window_state") else ""
        problems.append("the launcher runner's window is %s%s: close the launcher runner first" % (status.get("window"), state))
    if status.get("job"):
        problems.append("a launcher-runner job is under way")
    games = [entry for entry in status.get("games") or [] if isinstance(entry, dict)]
    entry = None
    for candidate in games:
        if str(candidate.get("number")) == str(game) or str(candidate.get("title", "")).lower() == str(game).lower():
            entry = candidate
    if entry is None and len(games) == 1 and not str(game).isdigit():
        entry = games[0]
    if entry is None:
        problems.append("the launcher runner's status does not list game %s" % game)
        return problems
    if entry.get("shaders") != "ready" or entry.get("prep_incomplete"):
        problems.append("the game's shaders are not prepared (shaders %s, prep_incomplete %s): run "
                        "'hawthorn-cli warmup %s' first" % (entry.get("shaders"), entry.get("prep_incomplete"), game))
    if entry.get("first_screens") is False:
        problems.append("the game was never launched past its welcome screens: start it once by hand in the launcher runner")
    return problems


def preflight(cfg, preset=None, zones=None, warm=False):
    """Everything that stands in the way of a Hawthorn run, in words; empty when it may start.

    Runs only the read `hawthorn-cli status`, and not even that for an unsupported version (version_support),
    which is refused before anything is started.  Changes nothing.
    """
    context = _Context(cfg)
    problem = context.cli_problem() or context.version_problem()
    if problem:
        return [problem]
    problems = []
    if _bench_switched_off():
        problems.append("HAWTHORN_CLI_BENCH_OUTPUT=0 is set: the player has switched the launcher runner's bench command off")
    try:
        hawthorn_block(preset)
        _zone_list(zones)
    except HawthornError as error:
        problems.append(str(error))
    try:
        problems += status_problems(read_status(cfg), context.game)
    except HawthornError as error:
        problems.append(str(error))
    return problems


def dry_run(cfg, preset, zones):
    """The plan of a `set` job, from `bench ... --dry-run --json`, which plays nothing.

    docs\\cli.md documents --dry-run for the matrix form only, so a preset without `set` is refused here.
    Returns {"exit_code", "plan", "result", "error", "stderr"}.
    """
    block = hawthorn_block(preset)
    if not block["set"]:
        raise HawthornError("--dry-run is documented for a bench with --set only; this preset has no 'set'")
    context = _Context(cfg)
    problem = context.cli_problem()
    if problem:
        raise HawthornError(problem)
    command = build_command(cfg, preset, zones, False, route="matrix")
    arguments = command[len(context.cli):-1] + ["--dry-run", "--json"]
    code, objects, other, errors = _run_cli(context, arguments, TIMING["status_timeout_s"])
    answer = {"exit_code": code, "plan": None, "result": None, "error": None, "stderr": errors or "; ".join(other)}
    for value in objects:
        if value.get("event") in ("plan", "result", "error"):
            answer[value["event"]] = value
    return answer


def probe_command(cfg, preset, zones):
    """The dry run that reads the settings of the profile a preset names (plays nothing).

    `bench <game> --zones Z --profile P --console C --matrix "texture_detail=full,1 level down"
    --dry-run --json`: the matrix form, for which docs\\cli.md documents --dry-run; its plan line's
    base is the profile's own settings, untouched by the factor.
    """
    context = _Context(cfg)
    block = hawthorn_block(preset)
    if not block["profile"]:
        raise HawthornError("the preset names no profile")
    return list(context.cli) + ["bench", context.game, "--zones", ",".join(str(z) for z in _zone_list(zones)),
                                "--profile", block["profile"], "--console", block["console"],
                                "--matrix", PROBE_MATRIX, "--dry-run", "--json"]


def probe_profile(cfg, preset, zones):
    """Does the profile the preset names exist, and does it hold the preset's `set` values?

    Returns {"state", "detail", "differences", "base", "exit_code"}; state is "matches", "differs"
    (differences: [{"key", "asked", "profile"}]; a key the profile leaves to the game counts as
    differing), "absent", "unknown" (the dry run did not tell) or "not_checked" (no profile, or no
    `set` to compare with).
    """
    block = hawthorn_block(preset)
    answer = {"state": "not_checked", "detail": None, "differences": [], "base": None, "exit_code": None}
    if not block["profile"]:
        answer["detail"] = "the preset names no profile"
        return answer
    if not block["set"]:
        answer["detail"] = "the preset's hawthorn.set is empty: nothing to compare the profile with"
        return answer
    context = _Context(cfg)
    problem = context.cli_problem()
    if problem:
        answer.update(state="unknown", detail=problem)
        return answer
    command = probe_command(cfg, preset, zones)
    try:
        code, objects, other, errors = _run_cli(context, command[len(context.cli):], TIMING["status_timeout_s"])
    except HawthornError as error:
        answer.update(state="unknown", detail=str(error))
        return answer
    answer["exit_code"] = code
    plan = next((value for value in objects if value.get("event") == "plan"), None)
    error = next((value for value in objects if value.get("event") == "error"), None)
    if error is None and not objects and errors:
        match = re.search(r"hawthorn:\s*(.*?)(?:\s*\[([a-z_]+)\])?\s*$", errors.splitlines()[-1])
        if match:
            error = {"message": match.group(1), "reason_id": match.group(2)}
    if error and error.get("reason_id") == "not_found" and "profile" in str(error.get("message", "")).lower():
        answer.update(state="absent", detail=str(error.get("message")))
        return answer
    base = plan.get("base") if isinstance(plan, dict) else None
    if not isinstance(base, dict):
        text = (error or {}).get("message") or errors or "; ".join(other) or "no plan line"
        answer.update(state="unknown", detail="the dry run gave no plan (exit code %s): %s" % (code, text))
        return answer
    answer["base"] = base
    for key, asked in block["set"].items():
        found = base.get(key)
        if found is None or not _same(asked, found):
            answer["differences"].append({"key": key, "asked": asked, "profile": found})
    if answer["differences"]:
        answer.update(state="differs", detail="; ".join(
            "%s: asked %s, the profile has %s" % (row["key"], row["asked"],
                                                  "the game's own value" if row["profile"] is None else row["profile"])
            for row in answer["differences"]))
    else:
        answer.update(state="matches", detail="the profile holds every value of the preset's hawthorn.set")
    return answer


def choose_route(cfg, preset, zones):
    """The route of a run and why: {"route", "why", "probe", "flags", "notes"}.

    The profile is preferred when the preset names one (one game, no matrix).  With `set` beside it,
    the profile is read first by a dry run; a missing profile, or one without the asked values, falls
    back to the matrix with `set`.
    """
    block = hawthorn_block(preset)
    route = default_route(block)
    answer = {"route": route, "why": None, "probe": None, "flags": [], "notes": []}
    if route == "matrix":
        answer["why"] = "the preset names no profile: its hawthorn.set goes in as --set, a matrix job"
        return answer
    if route == "plain":
        answer["why"] = "the preset names neither a profile nor settings: the launcher runner's own choice"
        return answer
    probe = probe_profile(cfg, preset, zones)
    answer["probe"] = probe
    if probe["state"] in ("absent", "differs"):
        answer["route"] = "matrix"
        answer["flags"].append("hawthorn_profile_" + probe["state"])
        answer["why"] = ("profile %s %s: the matrix with --set is used instead (two games or more)"
                         % (block["profile"], "is not saved in the launcher runner" if probe["state"] == "absent"
                            else "does not hold the asked values (%s)" % probe["detail"]))
        document = profile_document(preset)
        if document is not None:
            path = write_profile_document(cfg, preset)
            answer["notes"].append("to use the profile, save it once (the launcher runner asks in its own dialog), in cmd.exe: "
                                   + profile_save_command(cfg, document["name"], path))
    elif probe["state"] == "matches":
        answer["why"] = "profile %s holds every asked value: one plain game" % block["profile"]
    elif probe["state"] == "unknown":
        answer["why"] = "profile %s could not be read beforehand (%s): it is used as asked" % (
            block["profile"], probe["detail"])
    else:
        answer["why"] = "profile %s, as asked (%s)" % (block["profile"], probe["detail"])
    return answer


def stop_answer(objects):
    """The status of `hawthorn-cli stop --json`'s result line: "requested" (an agent job was asked to stop),
    "none" (no agent job under way: a benchmark started from the command line goes on, Hawthorn's own answer
    "No agent job under way."), another text, or None without a result line."""
    for value in objects or []:
        if isinstance(value, dict) and value.get("event") == "result" and value.get("command") == "stop":
            status = value.get("status")
            return str(status) if status is not None else None
    return None


def emergency_stop(cfg, log=None):
    """`hawthorn-cli stop --json`: asks Hawthorn to stop its agent job under way (a benchmark started from its
    command line goes on: stop_engines closes its game window). Returns {"exit_code", "lines"}."""
    context = _Context(cfg)
    problem = context.cli_problem()
    if problem:
        return {"exit_code": None, "lines": [problem]}
    try:
        code, objects, other, errors = _run_cli(context, ["stop", "--json"], TIMING["stop_command_timeout_s"])
    except HawthornError as error:
        return {"exit_code": None, "lines": [str(error)]}
    lines = [describe_event(value) for value in objects] + other + ([errors] if errors else [])
    if log:
        for line in lines:
            log("hawthorn stop: " + line)
    return {"exit_code": code, "lines": lines}


# ---------------------------------------------------------------- the JSON stream

def describe_event(event):
    """One readable line for a JSON line of hawthorn-cli."""
    kind = event.get("event")
    if kind == "error":
        reason = event.get("reason_id")
        return "error%s: %s" % (" [%s]" % reason if reason else "", event.get("message"))
    if kind in ("notice", "warning") and event.get("message"):
        return "%s: %s" % (kind, event["message"])
    if kind == "plan":
        roles = [str(game.get("role")) for game in event.get("games") or [] if isinstance(game, dict)]
        return "plan: %d game(s) (%s), about %s s by the launcher runner's estimate" % (
            len(roles), ", ".join(roles) or "none", event.get("estimated_s"))
    if kind == "result":
        parts = ["result:"]
        for key in ("mode", "status", "failure", "failure_cause", "reason", "games_played", "folder"):
            if event.get(key) not in (None, "", [], {}):
                value = event[key]
                parts.append("%s=%s" % (key, value if isinstance(value, (str, int, float)) else json.dumps(value)))
        overall = event.get("overall")
        if isinstance(overall, dict) and overall.get("fps") is not None:
            parts.append("fps=%s low1=%s" % (overall.get("fps"), overall.get("low1")))
        return " ".join(parts)
    parts = [str(kind)]
    for key, value in event.items():
        if key in ("event", "schema", "command"):
            continue
        if isinstance(value, bool):
            parts.append("%s=%s" % (key, "true" if value else "false"))
        elif isinstance(value, (str, int, float)):
            parts.append("%s=%s" % (key, value))
        elif isinstance(value, list):
            if len(value) <= 8 and all(isinstance(item, (str, int, float)) for item in value):
                parts.append("%s=[%s]" % (key, ",".join(str(item) for item in value)))
            else:
                parts.append("%s=(%d items)" % (key, len(value)))
    text = " ".join(parts)
    return text if len(text) <= 240 else text[:237] + "..."


class _Stream:
    """What the command has said so far."""

    def __init__(self):
        self.result = None
        self.error = None
        self.plan = None
        self.folders = []
        self.warnings = []
        self.lines = 0
        self.other = []

    def take(self, text):
        self.lines += 1
        try:
            event = json.loads(text)
        except ValueError:
            event = None
        if not isinstance(event, dict):
            self.other.append(text)
            return None
        kind = event.get("event")
        if kind == "result":
            self.result = event
        elif kind == "error":
            self.error = event
        elif kind == "plan":
            self.plan = event
        elif kind == "warning":
            self.warnings.append(event.get("message") or describe_event(event))
        if isinstance(event.get("folder"), str) and event["folder"] not in self.folders:
            self.folders.append(event["folder"])
        return event


def _pump(stream, sink):
    try:
        for raw in iter(stream.readline, b""):
            sink.put(raw)
    finally:
        sink.put(None)


# ---------------------------------------------------------------- one run

def record_parts(vendor_record, applied):
    """The rbench-run-2 blocks a Hawthorn run fills itself (design 7.3.3b): "hook_pack" (Hawthorn's own hook and
    plugin, hawthorn_own true) and "save" (kind "hawthorn-bundled" when Hawthorn flew its bundled save; sha256
    by SAVE_HASH_METHOD over the installation's save folder, the folder detect() calls bundled_save, so that a
    snapshot of that folder hashed the same way has the same value; Hawthorn's own hash beside it)."""
    vendor_record = vendor_record or {}
    applied = applied or {}
    used = applied.get("save")
    bundled = used in (None, "bundled")
    return {
        "hook_pack": {"version": None, "hook_sha256": vendor_record.get("hook_sha256"),
                      "plugin_sha256": vendor_record.get("plugin_sha256"), "natives_sha256": None,
                      "provider": RUNNER_NAME, "hawthorn_own": True},
        "save": {"kind": "hawthorn-bundled" if bundled else "hawthorn-%s" % used,
                 "sha256": vendor_record.get("save_sha256") if bundled else None,
                 "hawthorn_sha256": applied.get("save_sha256"), "snapshot": None},
    }


class _Run:
    def __init__(self, cfg, preset, zones, warm, run_dir, capture, log, should_abort=None, hurry=None,
                 on_started=None, on_engine=None, on_event=None):
        self.cfg = cfg
        # on_event(type, **data): the typed progress events of design 7.3.4 (capture_ready, runner_started,
        # loading, world_reached, pass, runner_stopped), mapped from Hawthorn's stream and the processes seen.
        self.on_event = on_event
        self.events_said = set()
        self.open_pass = None
        self.passes = []
        # The harness's stop requests (bench.py stop's marker file, a closing console): a function that returns
        # (code, detail) or None. hurry() is true when Windows is about to end the process. on_started(pid) is
        # told hawthorn-cli's process id, so that the lock names it for bench.py stop. on_engine(fields) is
        # told the lock fields that name the engines this run saw start (for stop_engines from rbench-cli stop).
        self.should_abort = should_abort if should_abort is not None else (lambda: None)
        self.in_hurry = hurry if hurry is not None else (lambda: False)
        self.on_started = on_started
        self.on_engine = on_engine
        self.cli_started = None
        self.preset = preset or {}
        self.zones = zones
        self.warm = bool(warm)
        self.run_dir = os.path.normpath(run_dir)
        self.capture = capture
        self.log = log if log is not None else (lambda _line: None)
        self.context = _Context(cfg)
        self.route = None
        self.hz = qpc_frequency()
        self.flags = []
        self.timeline = {"capture_started": None, "runner_started": None, "hook_ready": None, "first_event": None,
                         "finished": None, "runner_exited": None, "cli_started": None, "cli_exited": None}
        self.info = {"mode": None, "cli": self.context.cli[0], "exit_code": None, "result": None, "error": None,
                     "plan": None, "run_folder": None, "job_folder": None, "step": None, "engines": [],
                     "imported": [], "missing": [], "engine_log": None, "own": None, "asked": None,
                     "applied_vs_asked": [], "env_removed": [], "expected_s": None, "timeout_s": None,
                     "stream_lines": 0, "other_output": [], "warnings": [], "foreground": None,
                     "stand_in": self.context.stand_in, "route": None, "step_choice": None,
                     "applied_file": None, "graphics": None, "title_settings_xml": None, "pure": None,
                     "stop": None}
        self.capture_record = {}
        self.capture_started = False
        self.capture_stopped = False
        self.process = None
        self.lines = queue.Queue()
        self.stream = _Stream()
        self.raw_log = None
        self.engines = {}
        self.baseline_pids = set()
        self.foreign_at_start = set()
        self.foreground_polls = 0
        self.foreground_hits = 0
        self.foreground_lost = 0
        self.pair = clock_pair()
        self.started_unix = self.pair[1]
        self.started_monotonic = time.monotonic()
        self.deadline = self.started_monotonic

    # -- small helpers

    def say(self, text):
        self.log("hawthorn: " + text)

    def flag(self, name):
        if name not in self.flags:
            self.flags.append(name)

    # -- typed events (design 7.3.4) for the app's stage timeline

    def event(self, type, **data):
        if self.on_event is None:
            return
        try:
            self.on_event(type, **data)
        except Exception:  # a listener's failure is not the run's
            pass

    def since_start(self):
        return round(time.monotonic() - self.started_monotonic, 1)

    def say_started(self):
        """runner_started once: the engine's process id when one was seen, else hawthorn-cli's (a stand-in
        without an engine)."""
        if "runner_started" in self.events_said or "runner_stopped" in self.events_said:
            return
        if not self.engines:
            self.poll_processes()
        engines = sorted(self.engines.values(), key=lambda entry: entry["first_seen_qpc"])
        pid = engines[0]["pid"] if engines else (self.process.pid if self.process is not None else None)
        self.events_said.add("runner_started")
        self.event("runner_started", pid=pid, first_start=None,
                   deadline_s=round(self.deadline - self.started_monotonic) if self.deadline else None)

    def planned_pass(self, number, zone):
        for entry in getattr(self, "passes", None) or []:
            if entry.get("pass") == number and (zone is None or entry.get("zone") == zone):
                return entry
        return {}

    def end_pass(self, phase):
        """The pass under way ends (phase finished or failed)."""
        current, self.open_pass = self.open_pass, None
        if current is None:
            return
        self.event("pass", **{"pass": current["pass"], "zone": current["zone"], "name": current["name"],
                              "phase": phase, "planned_s": current["planned_s"],
                              "flight_s": round(time.monotonic() - current["at"], 1), "measured": current["measured"]})

    def on_progress(self, event):
        """Hawthorn's progress lines (stage loading, warmup or flight with pass and zone, results) as typed events.
        Their keys are not in Hawthorn's published schema: a line without them is only logged."""
        stage = event.get("stage")
        if stage == "loading":
            self.say_started()
            if "world_reached" not in self.events_said:
                self.event("loading", seconds=self.since_start(),
                           deadline_s=round(self.deadline - self.started_monotonic) if self.deadline else None,
                           accepts=None, pipelines=None)
        elif stage in ("warmup", "flight"):
            self.say_started()
            if "world_reached" not in self.events_said:
                self.events_said.add("world_reached")
                self.event("world_reached", seconds=self.since_start(), accepts=None)
            number = event.get("pass")
            zone = event.get("zone")
            if not isinstance(number, int) or isinstance(number, bool):
                return
            if self.open_pass is not None and self.open_pass["pass"] == number:
                return
            self.end_pass("finished")
            planned = self.planned_pass(number, zone if isinstance(zone, int) else None)
            name = event.get("part") if isinstance(event.get("part"), str) else planned.get("name")
            self.open_pass = {"pass": number, "zone": zone if isinstance(zone, int) else planned.get("zone"),
                              "name": name, "planned_s": planned.get("seconds"), "at": time.monotonic(),
                              "measured": stage == "flight"}
            self.event("pass", **{"pass": number, "zone": self.open_pass["zone"], "name": name, "phase": "started",
                                  "planned_s": self.open_pass["planned_s"], "flight_s": None,
                                  "measured": stage == "flight"})
        elif stage == "results":
            self.end_pass("finished")

    def say_stopped(self, exit_code, stop_reason):
        """The pass under way and the engine's end: runner_stopped {how: ended, closed or killed}."""
        self.end_pass("failed" if stop_reason or exit_code not in (0, None) else "finished")
        said = "runner_started" in self.events_said
        self.events_said.add("runner_stopped")
        if not said:
            return
        how = "killed" if ("runner_killed" in self.flags or "hawthorn_cli_killed" in self.flags) else (
            "closed" if "hawthorn_window_closed" in self.flags else "ended")
        self.event("runner_stopped", how=how, exit_code=exit_code)

    def runner_record(self, applied=None, process_id=None):
        context = self.context
        record = {"name": RUNNER_NAME, "exe_name": context.engine_exe, "version": None, "source_commit": None,
                  "exe_sha256": None, "host_dir": context.install_dir or None, "process_id": process_id,
                  "applied": applied or {}, "hawthorn": self.info}
        if not context.stand_in:
            record["version"] = hawthorn_version(context.install_dir)[0]
            build = _read_json(os.path.join(context.install_dir, "native", "build.json")) or {}
            if isinstance(build.get("revision"), str):
                record["source_commit"] = build["revision"][:12]
            try:
                record["exe_sha256"] = _file_sha256(os.path.join(context.install_dir, "native", context.engine_exe))
            except OSError:
                pass
        if applied:
            record["version"] = applied.get("launcher") or record["version"]
            record["source_commit"] = applied.get("engine") or record["source_commit"]
        return record

    def answer(self, status, failure, passes, command, applied=None, process_id=None, vendor_record=None):
        fields = {
            "runner": self.runner_record(applied, process_id),
            "provider": RUNNER_NAME,
            "input": RUNNER_NAME,
            "passes": passes,
            "command": command,
            "env": {},
            "timeline_qpc": self.timeline,
            "status": status,
            "failure": failure,
            "flags": self.flags,
            "capture": self.capture_record,
        }
        if self.context.fake_speed is not None:
            # The offline stand-in flew faster than the route: the record says so, as a fake runner's does, so that
            # the checks judge its quarters by that speed (checks_api.fake_speed) and nothing takes it for a result.
            fields["env"] = {"RBENCH_FAKE_SPEED": "%g" % self.context.fake_speed}
            fields["fake"] = {"speed": self.context.fake_speed, "fail": ""}
            fields["flags"] = self.flags + [name for name in ("fake",) if name not in self.flags]
        if vendor_record:
            fields["vendor"] = vendor_record
        fields.update(getattr(self, "record_parts", None) or {})
        if getattr(self, "profile_container", None) is not None:
            fields["profile_container"] = self.profile_container
        return fields

    # -- the stream

    def drain(self):
        """Handle every line that has arrived."""
        while True:
            try:
                raw = self.lines.get_nowait()
            except queue.Empty:
                return
            if raw is None:
                return
            if self.raw_log:
                self.raw_log.write(raw if raw.endswith(b"\n") else raw + b"\n")
                self.raw_log.flush()
            text = raw.decode("utf-8", "replace").lstrip("\ufeff").strip()
            if not text:
                continue
            event = self.stream.take(text)
            if event is None:
                self.say("output: " + text[:240])
                continue
            self.say(describe_event(event))
            if event.get("event") == "plan":
                self.on_plan(event)
            elif event.get("event") == "progress":
                self.on_progress(event)

    def on_plan(self, plan):
        games = [game for game in plan.get("games") or [] if isinstance(game, dict)]
        throwaway = [game.get("index") for game in games if game.get("role") == "throwaway"]
        if throwaway:
            self.say("the plan begins with a throwaway game (game %s): one more game, never measured"
                     % ", ".join(str(index) for index in throwaway))
        if games and not self.context.timeout_s:
            estimate = estimate_seconds(self.cfg, self.preset, self.zones, self.warm, games=len(games),
                                        route=self.route)
            self.deadline = self.started_monotonic + estimate["timeout_s"]
            self.info["timeout_s"] = estimate["timeout_s"]
            self.info["expected_s"] = estimate["expected_s"]

    # -- processes

    def poll_processes(self):
        """Note the engine's process and look for another runner. Returns the foreign process's name or None."""
        now = qpc()
        foreign = None
        engine_name = self.context.watch_exe.lower()
        alive = set()
        for pid, _parent, name in list_processes():
            lowered = name.lower()
            if lowered == engine_name and pid not in self.baseline_pids:
                alive.add(pid)
                if pid not in self.engines:
                    self.engines[pid] = {"pid": pid, "first_seen_qpc": now, "last_seen_qpc": now,
                                         "started": _start_time(pid)}
                    self.say("engine process %d" % pid)
                    self.tell_capture(pid)
                    self.tell_lock()
                    if self.process is not None:
                        self.say_started()
                self.engines[pid]["last_seen_qpc"] = now
            elif lowered in FOREIGN_EXES and pid not in self.foreign_at_start:
                foreign = name
        if alive:
            self.foreground_polls += 1
            if _foreground_pid() in alive:
                self.foreground_hits += 1
            elif self.foreground_hits:
                self.foreground_lost += 1
        return foreign

    def stop_info(self):
        """What stop_engines needs to name this run's engines, and no other process (run_engines)."""
        info = {"hawthorn_engine_exe": self.context.watch_exe,
                "hawthorn_engines": [{"pid": entry["pid"], "started": entry.get("started")}
                                     for entry in sorted(self.engines.values(), key=lambda e: e["first_seen_qpc"])]}
        if self.process is not None and self.cli_started is not None:
            info["hawthorn_cli_pid"] = self.process.pid
            info["hawthorn_cli_started"] = self.cli_started
        return info

    def tell_lock(self):
        if self.on_engine is None:
            return
        info = self.stop_info()
        try:
            self.on_engine({"hawthorn_engine_exe": info["hawthorn_engine_exe"],
                            "hawthorn_engines": info["hawthorn_engines"]})
        except Exception as error:  # the lock note helps rbench-cli stop; it is not a condition of the run
            self.say("WARNING the engine's process id could not be noted in the lock: %s" % error)

    def live_engines(self):
        """Process ids of this run's engines that still run."""
        return [entry["pid"] for entry in run_engines(self.stop_info())]

    def tell_capture(self, pid):
        setter = getattr(self.capture, "set_process_id", None)
        if callable(setter) and pid:
            try:
                setter(pid)
            except Exception:  # a capture stand-in must not break the run
                pass

    # -- stopping

    def wait_gone(self, seconds):
        """Wait for our hawthorn-cli to end. Another Ctrl+C cuts the wait short."""
        end = time.monotonic() + seconds
        try:
            while time.monotonic() < end and not self.in_hurry():
                self.drain()
                if self.process.poll() is not None:
                    return True
                time.sleep(TIMING["poll_s"])
        except KeyboardInterrupt:
            self.say("interrupted again: next step")
        return self.process.poll() is not None

    def stop_quickly(self, reason):
        """The console is closing and Windows ends this process within seconds: close the engine's game window
        (it ends the engine and Hawthorn's job) and Hawthorn's own stop command, without waiting."""
        self.say("stopping the benchmark at once (%s): close to the engine's window, hawthorn-cli stop" % reason)
        windows = 0
        for pid in self.live_engines():
            windows += len(_close_windows(pid))
        if windows:
            self.flag("hawthorn_window_closed")
        try:
            subprocess.Popen(list(self.context.cli) + ["stop", "--json"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=clean_environment()[0],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            pass

    def stop(self, reason):
        """End the benchmark (design 5): Hawthorn's own stop command; then, while the job goes on, close the game
        window of the engines this run saw start, and end those engines by force as the last resort; our own
        hawthorn-cli is ended last if it does not end by itself. Hawthorn's launcher is never ended. Already in
        a hurry: stop_quickly; a hurry that comes during the waits (a forced stop, a second Ctrl+C) cuts them
        short."""
        self.flag("hawthorn_stop_requested")
        if self.in_hurry():
            self.stop_quickly(reason)
            return
        try:
            self.poll_processes()  # an engine that started since the last look is this run's too
        except OSError:
            pass
        self.say("stopping the benchmark (%s): hawthorn-cli stop" % reason)
        try:
            code, objects, other, errors = _run_cli(self.context, ["stop", "--json"], TIMING["stop_command_timeout_s"])
            for value in objects:
                self.say("stop: " + describe_event(value))
            if other or errors:
                self.say("stop: " + "; ".join(other + ([errors] if errors else [])))
            self.info["stop_exit_code"] = code
            answer = stop_answer(objects)
            self.info["stop_answer"] = answer
            if answer == "none":
                self.say("the launcher runner's stop reached no job: it asks only an agent job to stop, not a benchmark "
                         "started from its command line")
        except HawthornError as error:
            self.say("stop: " + str(error))
        except KeyboardInterrupt:
            self.say("interrupted again: next step")
        if self.wait_gone(TIMING["stop_wait_s"]) and not self.live_engines():
            return
        self.say("the job goes on: closing the game window of the engine")
        report = {}

        def tick():
            self.drain()

        try:
            stop_engines(self.stop_info(), self.say, wait_s=TIMING["close_wait_s"], tick=tick,
                         done=lambda: self.process.poll() is not None, report=report, hurry=self.in_hurry)
        except KeyboardInterrupt:
            self.say("interrupted again: next step")
        self.info["stop"] = {key: report.get(key) for key in
                             ("engines", "windows", "window_closed", "ended", "killed", "left", "seconds",
                              "hurried")}
        if report.get("window_closed"):
            self.flag("hawthorn_window_closed")
        if report.get("killed"):
            self.flag("runner_killed")
        if self.wait_gone(TIMING["exit_wait_s"]):
            return
        if self.process.poll() is None:
            # Our own child, the small starter; Hawthorn's launcher behind it is left to finish by itself.
            self.flag("hawthorn_cli_killed")
            self.say("hawthorn-cli did not end: ended by force")
            try:
                self.process.kill()
                self.process.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass

    # -- the capture

    def stop_capture(self):
        if not self.capture_started or self.capture_stopped:
            return
        self.capture_stopped = True
        try:
            record = self.capture.stop()
            self.capture_record = record if isinstance(record, dict) else {"record": record}
        except Exception as error:
            self.flag("capture_stop_failed")
            self.capture_record = {"error": "%s: %s" % (type(error).__name__, error)}
            self.abort_capture()

    def abort_capture(self):
        try:
            self.capture.abort()
        except Exception:
            pass

    # -- the run

    def execute(self):
        context = self.context
        command = []
        passes = []
        try:
            block = hawthorn_block(self.preset)
            self.route = default_route(block)
            command = build_command(self.cfg, self.preset, self.zones, self.warm, self.route)
            passes = plan_passes(self.cfg, self.preset, self.zones, self.warm, self.route)
        except HawthornError as error:
            return self.answer("failed", {"code": "hawthorn_preset", "detail": str(error)}, passes, command)
        self.info["asked"] = {"console": block["console"], "profile": block["profile"], "set": block["set"],
                              "zones": _zone_list(self.zones), "warm": self.warm}
        for note in block["notes"]:
            self.say("preset: " + note)
        if block["ignored"]:
            self.say("preset: keys of the hawthorn object not used: " + ", ".join(block["ignored"]))

        problem = context.cli_problem()
        if problem:
            return self.answer("failed", {"code": "hawthorn_not_installed", "detail": problem}, passes, command)
        problem = context.version_problem()
        if problem:
            return self.answer("failed", {"code": "hawthorn_unsupported_version", "detail": problem}, passes, command)
        if _bench_switched_off():
            detail = "HAWTHORN_CLI_BENCH_OUTPUT=0 is set: the player has switched the launcher runner's bench command off"
            return self.answer("failed", {"code": "hawthorn_not_ready", "detail": detail}, passes, command)
        try:
            problems = status_problems(read_status(self.cfg), context.game)
        except HawthornError as error:
            problems = [str(error)]
        if problems:
            return self.answer("failed", {"code": "hawthorn_not_ready", "detail": "; ".join(problems)},
                               passes, command)

        try:
            choice = choose_route(self.cfg, self.preset, self.zones)
        except Exception as error:  # the run goes on with the route the preset asks for
            choice = {"route": self.route, "why": "the route could not be checked (%s: %s): the preset's own"
                      % (type(error).__name__, error), "probe": None, "flags": [], "notes": []}
        self.route = choice["route"]
        self.info["route"] = {"route": choice["route"], "why": choice["why"], "probe": choice["probe"]}
        self.info["mode"] = "matrix" if self.route == "matrix" else "run"
        for name in choice["flags"]:
            self.flag(name)
        self.say("route %s: %s" % (self.route, choice["why"]))
        for note in choice["notes"]:
            self.say(note)
        command = build_command(self.cfg, self.preset, self.zones, self.warm, self.route)
        passes = plan_passes(self.cfg, self.preset, self.zones, self.warm, self.route)
        self.passes = passes
        if self.route == "matrix":
            self.flag("hawthorn_matrix_job")
            self.say("a matrix job plays the base at least twice (a reference opens and closes it), and a "
                     "throwaway game first when the launcher runner's counter asks for one; one reference is imported")
            if self.warm:
                self.flag("hawthorn_warm_by_separate_game")
                self.say("a job with --set cannot fly a warm lap (--warm is refused): the game before the "
                         "measured one stands in for it")

        estimate = estimate_seconds(self.cfg, self.preset, self.zones, self.warm, route=self.route)
        self.info["expected_s"] = estimate["expected_s"]
        self.info["timeout_s"] = estimate["timeout_s"]
        self.say("%s: %d game(s), about %d min expected, time-out %d min"
                 % (" ".join(command[len(context.cli):]), estimate["games"],
                    round(estimate["expected_s"] / 60.0), round(estimate["timeout_s"] / 60.0)))
        try:
            return self.supervised(block, command, passes, estimate)
        except KeyboardInterrupt:
            # Ctrl+C again while the run was being stopped or imported: leave at once.
            self.leave_now()
            detail = "interrupted while the run was being stopped or imported"
            return self.answer("aborted", {"code": "user_abort", "detail": detail}, passes, command)
        except Exception as error:  # the run must end in a record whatever happens
            self.say("adapter error: %s: %s" % (type(error).__name__, error))
            detail = "%s: %s\n%s" % (type(error).__name__, error, traceback.format_exc(limit=6))
            if self.process is not None and self.process.poll() is None:
                try:
                    self.stop("adapter error")
                except (Exception, KeyboardInterrupt):
                    pass
            self.leave_now()
            return self.answer("failed", {"code": "adapter_error", "detail": detail}, passes, command)
        finally:
            if self.raw_log:
                self.raw_log.close()
                self.raw_log = None

    def leave_now(self):
        """Last line of defence: no child of ours and no capture of ours stays behind."""
        if self.process is not None and self.process.poll() is None:
            self.flag("hawthorn_cli_killed")
            self.log("hawthorn: hawthorn-cli ended by force; if the game still runs, close its window "
                     "(or run 'rbench-cli stop')")
            try:
                self.process.kill()
                self.process.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                pass
        if self.capture_started and not self.capture_stopped:
            self.capture_stopped = True
            self.abort_capture()

    def supervised(self, block, command, passes, estimate):
        context = self.context
        os.makedirs(self.run_dir, exist_ok=True)
        env, removed = clean_environment()
        self.info["env_removed"] = removed
        before = _folder_names(context.benchmarks_dir)
        engine_name = context.watch_exe.lower()
        for pid, _parent, name in list_processes():
            if name.lower() == engine_name:
                self.baseline_pids.add(pid)
            elif name.lower() in FOREIGN_EXES:
                self.foreign_at_start.add(pid)

        if self.capture is None:
            self.flag("no_capture")
        else:
            try:
                self.capture.start()
            except Exception as error:
                self.abort_capture()
                detail = "%s: %s" % (type(error).__name__, error)
                return self.answer("failed", {"code": "capture_failed", "detail": detail}, passes, command)
            self.capture_started = True
            self.timeline["capture_started"] = qpc()
            self.event("capture_ready")

        self.raw_log = open(os.path.join(self.run_dir, "hawthorn-cli.jsonl"), "ab")
        stderr_path = os.path.join(self.run_dir, "hawthorn-cli.stderr.txt")
        try:
            with open(stderr_path, "ab") as stderr_file:
                self.process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr_file, env=env,
                    cwd=self.run_dir, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as error:
            self.stop_capture()
            return self.answer("failed", {"code": "hawthorn_start_failed", "detail": str(error)}, passes, command)
        self.pair = clock_pair()
        self.started_unix = self.pair[1]
        self.timeline["cli_started"] = self.pair[0]
        self.started_monotonic = time.monotonic()
        self.deadline = self.started_monotonic + estimate["timeout_s"]
        self.info["cli_process_id"] = self.process.pid
        self.cli_started = _start_time(self.process.pid)
        if self.on_started is not None:
            try:
                self.on_started(self.process.pid)
            except Exception as error:  # the lock note is a help for bench.py stop, not a condition of the run
                self.say("WARNING hawthorn-cli's process id could not be noted in the lock: %s" % error)
        if context.stand_in:
            self.tell_capture(self.process.pid)
        reader = threading.Thread(target=_pump, args=(self.process.stdout, self.lines), daemon=True)
        reader.start()

        stop_reason = None
        next_poll = 0.0
        try:
            while True:
                self.drain()
                if self.process.poll() is not None:
                    break
                now = time.monotonic()
                if now >= next_poll:
                    next_poll = now + TIMING["process_poll_s"]
                    foreign = self.poll_processes()
                    if foreign:
                        stop_reason = "foreign_process:" + foreign
                        break
                if now >= self.deadline:
                    stop_reason = "timeout"
                    break
                asked = self.should_abort()
                if asked:
                    # bench.py stop (its marker file) or a closing console: the adapter ends the benchmark
                    # itself, since Hawthorn's stop command may not end a player's script.
                    stop_reason = asked[0] if asked[0] in ("stop_requested", "console_closed") else "user_abort"
                    self.say("asked to stop: %s" % asked[1])
                    break
                time.sleep(TIMING["poll_s"])
        except KeyboardInterrupt:
            stop_reason = "user_abort"
        if stop_reason:
            self.stop(stop_reason)
        hurry = self.in_hurry()
        try:
            exit_code = self.process.wait(timeout=0.5 if hurry else 5)
        except subprocess.TimeoutExpired:
            exit_code = None
        self.timeline["cli_exited"] = qpc()
        if hurry:
            # Windows ends this process in a moment: no import, the capture aborted, a record of what is known.
            self.say_stopped(exit_code, stop_reason)
            self.abort_capture()
            self.capture_stopped = True
            self.capture_record = {"aborted": True}
            self.flag("capture_aborted")
            status, failure = map_outcome(exit_code, None, None, len(passes), 0, False, stop_reason)
            return self.answer(status, failure, passes, command)
        reader.join(timeout=5)
        self.drain()
        self.say_stopped(exit_code, stop_reason)
        if not reader.is_alive():
            # The pipe is at its end; while a grandchild still holds it open, closing could block.
            try:
                self.process.stdout.close()
            except OSError:
                pass
        self.poll_processes()
        self.info["exit_code"] = exit_code
        self.info["stream_lines"] = self.stream.lines
        self.info["other_output"] = self.stream.other[:20]
        self.info["warnings"] = self.stream.warnings[:20]
        stderr_text = ""
        try:
            with open(stderr_path, "r", encoding="utf-8", errors="replace") as handle:
                stderr_text = handle.read().strip()
        except OSError:
            pass
        if stderr_text:
            self.say("stderr: " + stderr_text.splitlines()[-1][:240])

        self.tell_capture(self.best_pid(None, None))
        self.stop_capture()
        return self.conclude(block, command, passes, exit_code, stop_reason, before, stderr_text)

    def best_pid(self, start_qpc, end_qpc):
        """The engine's process id: the one seen alive during the imported game, else what Hawthorn logged."""
        engines = sorted(self.engines.values(), key=lambda entry: entry["first_seen_qpc"])
        if engines and start_qpc is not None and end_qpc is not None:
            overlapping = [entry for entry in engines
                           if entry["first_seen_qpc"] <= end_qpc and entry["last_seen_qpc"] >= start_qpc]
            if overlapping:
                return overlapping[0]["pid"]
        if engines:
            return engines[-1]["pid"]
        for line in reversed(launcher_log_since(self.context.data_dir, self.started_unix)):
            match = re.search(r"Asked the engine \(process (\d+)\) to quit", line)
            if match:
                return int(match.group(1))
        pid = _exit_origin_pid(self.context.data_dir, self.started_unix)
        if pid:
            return pid
        if self.context.fake and self.process is not None:
            return self.process.pid
        return None

    def conclude(self, block, command, passes, exit_code, stop_reason, before, stderr_text):
        context = self.context
        result = self.stream.result
        error = self.stream.error
        if error is None and result is None and stderr_text:
            # without a JSON line the refusal is on standard error: "hawthorn: <message> [<reason_id>]"
            match = re.search(r"hawthorn:\s*(.*?)(?:\s*\[([a-z_]+)\])?\s*$", stderr_text.splitlines()[-1])
            if match:
                error = {"event": "error", "message": match.group(1), "reason_id": match.group(2)}
        if result:
            self.info["result"] = {key: result.get(key) for key in
                                   ("mode", "status", "failure", "failure_cause", "reason", "folder", "console",
                                    "profile", "route", "warmup_pass", "games_played", "id") if key in result}
        if error:
            self.info["error"] = {"message": error.get("message"), "reason_id": error.get("reason_id")}
        if self.stream.plan:
            self.info["plan"] = {key: self.stream.plan.get(key) for key in
                                 ("mode", "base", "games", "references", "throwaway", "estimated_s", "origin")
                                 if key in self.stream.plan}
        self.info["engines"] = sorted(self.engines.values(), key=lambda entry: entry["first_seen_qpc"])
        if self.foreground_polls:
            self.info["foreground"] = {"polls": self.foreground_polls, "engine_in_front": self.foreground_hits,
                                       "lost_after_gained": self.foreground_lost}
            if not self.foreground_hits or self.foreground_lost >= 3:
                self.flag("engine_not_foreground")

        matrix = self.route == "matrix" or (result or {}).get("mode") in ("matrix", "sweep")
        folder = None
        candidates = []
        if result and result.get("folder"):
            candidates.append(result["folder"])
        candidates += [text for text in reversed(self.stream.folders) if text not in candidates]
        for text in candidates:
            path = expand_folder(text, context.data_dir)
            if path and os.path.isdir(path):
                folder = path
                break
        if folder is None:
            folder = newest_new_folder(context.benchmarks_dir, before, matrix)
            if folder:
                self.flag("hawthorn_folder_guessed")
                self.say("the result names no folder that exists: taking the newest new one, %s"
                         % os.path.basename(folder))
        if folder and re.match(r"step-\d+$", os.path.basename(folder)) and step_folders(os.path.dirname(folder)):
            # A game line named one game of a job (no result line): choose among all of the job's games.
            folder = os.path.dirname(folder)
        game_dir = folder
        if folder and step_folders(folder):
            self.info["job_folder"] = os.path.basename(folder)
            chosen = select_step(folder, (self.stream.plan or {}).get("games"), self.warm, block)
            if chosen:
                number, game_dir, step_info = chosen
                self.info["step"] = number
                self.info["steps"] = step_info["steps"]
                self.info["step_choice"] = {"step": number, "folder": "%s/step-%d" % (os.path.basename(folder), number),
                                            "role": step_info["role"], "settings_match": step_info["settings_match"],
                                            "reason": step_info["reason"]}
                self.info["step_choice"]["games_before"] = step_info["games_before"]
                self.say("imported game: step-%d, %s" % (number, step_info["reason"]))
                if step_info["settings_match"] is False:
                    self.flag("hawthorn_settings_differ")
                if self.warm and not step_info["games_before"]:
                    self.flag("hawthorn_no_warm_game")
                if not self.warm and step_info["games_before"]:
                    # A game played before it in the same job warmed what the source runners meet cold in
                    # their only session (Hawthorn: the first game after a preparation is about 3 % slower).
                    self.flag("hawthorn_after_earlier_game")
                    self.say("WARNING the imported game followed %d earlier game(s) of the job; the source "
                             "runners fly theirs in their first session" % step_info["games_before"])
                if step_info.get("complete") is False:
                    self.flag("hawthorn_game_not_complete")
            else:
                game_dir = None
        elif folder and re.match(r"step-\d+$", os.path.basename(folder)):
            self.info["job_folder"] = os.path.basename(os.path.dirname(folder))
            self.info["step"] = int(os.path.basename(folder)[5:])

        applied = {}
        summary = scenario_summary("")
        vendor_record = {}
        process_id = self.best_pid(None, None)
        if game_dir:
            self.info["run_folder"] = os.path.basename(game_dir)
            imported = import_run(game_dir, self.run_dir, context.data_dir, self.started_unix)
            self.info["imported"] = imported["files"]
            self.info["missing"] = imported["missing"]
            self.info["engine_log"] = imported["engine_log"]
            if imported["missing"]:
                self.flag("hawthorn_import_incomplete")
            self.say("imported %d file(s) of %s%s" % (
                len(imported["files"]), os.path.basename(game_dir),
                "; missing: " + ", ".join(imported["missing"]) if imported["missing"] else ""))
            if folder != game_dir:
                self.import_job(folder, game_dir)
            target = os.path.join(self.run_dir, "hawthorn")
            plan = _read_json(os.path.join(target, "bench-plan.json"))
            if isinstance(plan, dict) and plan.get("passes"):
                try:
                    passes = passes_from_plan(plan, _route_parts(context))
                except (KeyError, TypeError, ValueError):
                    self.flag("hawthorn_plan_unreadable")
            applied = _read_json(os.path.join(target, "bench-settings.json")) or {}
            graphics = _read_json(os.path.join(target, "graphics.json")) or {}
            if applied:
                self.info["applied_file"] = "hawthorn/bench-settings.json"
            if graphics:
                self.info["graphics"] = {key: value for key, value in graphics.items()
                                         if key not in ("recommended", "updated_at", "updated_by")}
            self.info["applied_vs_asked"] = compare_applied(block, applied, graphics) if applied else []
            differing = [row for row in self.info["applied_vs_asked"] if row["match"] is False]
            if differing:
                self.flag("hawthorn_settings_differ")
                self.say("the launcher runner applied other values than asked: " + ", ".join(
                    "%s=%s (asked %s)" % (row["key"], row["applied"], row["asked"]) for row in differing))
            if applied.get("standard"):
                self.say("the launcher runner applied its built-in standard '%s'" % applied["standard"])
            self.info["pure"] = applied.get("pure") if applied else None
            if applied and applied.get("pure") is not True:
                self.flag("hawthorn_panel_shown")
                self.say("pure measure was %s: the launcher runner drew its performance panel over the measured pictures "
                         "(the source runners draw nothing); the launcher runner's benchmark setting 'Pure measure (no "
                         "performance panel)' switches it off" % ("off" if applied.get("pure") is False
                                                                 else "not recorded"))
            self.profile_container = profile_container_record(game_dir, self.cfg)
            if not self.profile_container["in_place"]:
                self.say("WARNING " + self.profile_container["reason"])
            elif self.profile_container.get("same_as_vendor") is False:
                self.say("WARNING the settings profile container of the launcher runner's run (%s) is not the one rbench's "
                         "own runs use (its profile snapshot)" % "/".join(self.profile_container["versions"]))
            if not [name for name in SESSION_LOGS if name in imported["files"]]:
                self.say("the launcher runner's session.log of this run was not found: its title settings lines cannot be checked")
            xml = os.path.join(target, TITLE_SETTINGS_XML.replace("/", os.sep))
            if os.path.isfile(xml):
                self.info["title_settings_xml"] = {"file": "hawthorn/" + TITLE_SETTINGS_XML,
                                                   "sha256": _file_sha256(xml), "bytes": os.path.getsize(xml)}
            else:
                self.say("the launcher runner's run folder has no %s: the game's own settings of this run are unknown"
                         % TITLE_SETTINGS_XML)
            own = _read_json(os.path.join(target, "results.json")) or {}
            marks = _read_json(os.path.join(target, "cli-marks.json"))
            if own or marks:
                self.info["own"] = {"status": own.get("status"), "failure": own.get("failure"),
                                    "fps_mean_of_zones": own.get("fps_mean_of_zones"),
                                    "fps_mean": (own.get("summary") or {}).get("fps_mean"),
                                    "warmup_pass": own.get("warmup_pass"), "origin": own.get("origin"),
                                    "marks": marks, "standard": applied.get("standard")}
            summary = scenario_summary(os.path.join(target, "scenario.jsonl"))
            times = _read_json(os.path.join(target, "bench-time.json")) or {}
            start_qpc = times["start_qpc_ns"] // 100 if isinstance(times.get("start_qpc_ns"), int) else None
            end_qpc = times["end_qpc_ns"] // 100 if isinstance(times.get("end_qpc_ns"), int) else None
            process_id = self.best_pid(start_qpc if start_qpc is not None else summary["first_qpc"],
                                       end_qpc if end_qpc is not None else summary["last_qpc"])
            seen = self.engines.get(process_id) if process_id else None
            self.timeline["runner_started"] = start_qpc or (seen["first_seen_qpc"] if seen else None) \
                or self.timeline["cli_started"]
            self.timeline["runner_exited"] = end_qpc or (seen["last_seen_qpc"] if seen else None) \
                or self.timeline["cli_exited"]
            self.timeline["first_event"] = summary["first_qpc"]
            self.timeline["finished"] = summary["session_finish_qpc"] or summary["last_qpc"]
            self.timeline["hook_ready"] = hook_ready_qpc(os.path.join(target, "shvi", "shvi.log"), self.pair,
                                                         self.timeline["runner_started"], self.hz)
            if not context.stand_in:
                vendor_record = install_record(self.cfg)
                if applied.get("save_sha256"):
                    vendor_record["hawthorn_save_sha256"] = applied["save_sha256"]
                self.record_parts = record_parts(vendor_record, applied)
            elif context.save_dir and os.path.isdir(context.save_dir):
                # Fake mode: the stand-in "flies" its constructed bundled save, hashed as an installation's is,
                # so that a parity job's library runs (which copy a snapshot of it) record the same save.
                self.record_parts = record_parts({"hook_sha256": None, "plugin_sha256": None,
                                                  "save_sha256": _tree_sha256(context.save_dir)}, applied)
        else:
            self.timeline["runner_started"] = self.timeline["cli_started"]
            self.timeline["runner_exited"] = self.timeline["cli_exited"]
        if process_id is None:
            self.flag("engine_pid_unknown")

        finished = [number for number in summary["passes_finished"] if number <= len(passes)]
        status, failure = map_outcome(exit_code, result, error, len(passes), len(finished), bool(game_dir), stop_reason)
        own_status = (self.info.get("own") or {}).get("status")
        if game_dir and own_status is not None and own_status != "complete":
            # Hawthorn failed the game itself (a freeze, stalled pictures, its timing check), even where the job
            # as a whole and every flight completed: not a measurement (check run.hawthorn_own_status).
            self.flag("hawthorn_game_not_complete")
            if status == "complete":
                status = "incomplete"
                failure = {"code": "hawthorn_game_not_complete",
                           "detail": "the launcher runner's own status of the imported game is %s (failure %s)"
                                     % (own_status, json.dumps((self.info.get("own") or {}).get("failure")))}
        if failure and failure["code"] == "hawthorn_profile_missing":
            path = write_profile_document(self.cfg, self.preset)
            if path:
                failure["detail"] += ("; save the profile once, in cmd.exe (the launcher runner asks in its own dialog): "
                                      + profile_save_command(self.cfg, block["profile"], path))
            else:
                failure["detail"] += "; save a profile of that name in the launcher runner once"
        if summary["errors"]:
            self.flag("scenario_error")
        self.say(status + (": %s (%s)" % (failure["code"], failure["detail"]) if failure else ""))
        return self.answer(status, failure, passes, command, applied, process_id, vendor_record)

    def import_job(self, job_dir, chosen_dir):
        """Keep the job's own record and the other games' small files beside the imported game."""
        target = os.path.join(self.run_dir, "hawthorn")
        for name in ("matrix.json", "sweep.json"):
            source = os.path.join(job_dir, name)
            if os.path.isfile(source):
                shutil.copyfile(source, os.path.join(target, name))
                self.info["imported"].append(name)
        for number, path in step_folders(job_dir):
            if os.path.normcase(path) == os.path.normcase(chosen_dir):
                continue
            for name in STEP_FILES:
                source = os.path.join(path, name.replace("/", os.sep))
                if os.path.isfile(source) and os.path.getsize(source) <= IMPORT_SIZE_LIMIT:
                    dest = os.path.join(target, "steps", "step-%d" % number, name.replace("/", os.sep))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copyfile(source, dest)
                    self.info["imported"].append("steps/step-%d/%s" % (number, name))


def run_hawthorn(cfg, preset, zones, warm, run_dir, capture, log, should_abort=None, hurry=None, on_started=None,
                 on_engine=None, on_event=None):
    """Fly the route in Hawthorn under our capture and import its run folder.

    capture is a presentmon.Capture (or FakeCapture) for hawthorn-engine.exe, not started yet; this
    function starts and stops it.  log takes one text line.  Returns the run.json fields that differ
    from a source runner's run: runner (with process_id, applied, and the adapter's own record under
    runner.hawthorn), provider, input, passes, command, env, vendor, timeline_qpc, status, failure,
    flags, capture.  Never raises for anything Hawthorn does; Ctrl+C stops the benchmark in the
    documented way and returns status "aborted".

    should_abort() returns (code, detail) when the harness was asked to stop (bench.py stop, a closing
    console) and None otherwise; it is polled during the run and leads to the same stop as Ctrl+C.
    hurry() is true when Windows is about to end the process. on_started(pid) gets hawthorn-cli's
    process id as soon as it runs. on_engine(fields), when given, gets the lock fields that name the engines the
    run saw start ({"hawthorn_engine_exe", "hawthorn_engines"}) each time one more is seen, so that
    `rbench-cli stop` can give stop_engines() the same engines. on_event(type, **data), when given, gets the
    typed events of design 7.3.4 that the app's stage timeline is built from: capture_ready (data filled in by
    the caller), runner_started, loading, world_reached, pass (phase started, then finished or failed) and
    runner_stopped, mapped from Hawthorn's progress lines and the engine processes seen.
    """
    return _Run(cfg, preset, zones, warm, run_dir, capture, log, should_abort=should_abort, hurry=hurry,
                on_started=on_started, on_engine=on_engine, on_event=on_event).execute()
