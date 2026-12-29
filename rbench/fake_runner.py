# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Stand-in for a runner exe, for tests and fake mode without the game.

Started as:  python -I <app>/rbench/fake_runner.py run <game exe> --execute [...]

It lives in the package (not in tests\) so that fake mode also works from an installed app, which has no
tests folder; tests/fake_runner.py re-exports it for the tests that import its helpers.

It behaves like a runner of the family with the flight plugin inside wherever the
harness looks: start-up lines in the runners' log format on stdout and stderr,
a small window that ends the process with code 0 on WM_SYSCOMMAND / SC_CLOSE,
the hook's log line, and the plugin's scenario.jsonl and camera CSV files with
real QueryPerformanceCounter stamps. It reads the same BENCHMARK_* environment
as the plugin and refuses what the plugin refuses.

Environment:
  RBENCH_FAKE_PREFIX    its environment prefix (LARP, JUNIPER, ...); the harness sets it. Without it the prefix
                        is the one of the <PREFIX>_DATA_DIR variable the harness set
  RBENCH_FAKE_PLAY      1: "play once" (runone.play_once): no hook and no plugin; it writes a settings profile
                        container (and, with RBENCH_FAKE_PLAY_SAVE=1, a save slot) into its data folder as a
                        player would, and ends by itself after RBENCH_FAKE_PLAY_S fake seconds (default 60)
  RBENCH_FAKE_SPEED     every duration is divided by this factor (default 20)
  RBENCH_FAKE_FAIL      one of: hook_inert, hook_timeout, startup_timeout,
                        scenario_error, exit, stall, scenario_timeout, mismatch,
                        no_session (empty: a good run); no_save: a Play once for a save
                        quits without saving (no slot is written); unknown_key: a good run of a
                        runner that does not know the setting display_mode, says so and ignores it
  RBENCH_FAKE_HOOK_LOG  where to write the hook's log (default: shvi.log beside
                        the DLL named by RBENCH_HOOK_DLL)
  RBENCH_FAKE_MAX_S     the process ends itself after this many real seconds
                        (default 600), so that a failed test leaves nothing behind
  RBENCH_FAKE_LIVELY    1: the periodic lines move as a real runner's do, so that the Advanced tab's live view
                        has something to show: a frame rate that wanders a little, shaders being built and one
                        draw that waits for a shader in the first flight, one long frame at each change of the
                        game's clock. Without it every line is as it always was
  VIRAGE_FLIGHT         1 (the staging of provider virage sets it): VIrage's flight file is in this runner and
                        starts the game anew. No hook's log is written and nothing waits for a button. In the
                        proxy's place the stand-in writes into RBENCH_PROXY_LOG what the proxy says about the file
                        ("hook: loading <RBENCH_HOOK_DLL>", "hook: loaded at ..."). In the file's place it writes
                        the file's mark virage-loaded.txt into BENCHMARK_RUN_DIR (only with
                        BENCHMARK_BOOT_FALLBACK=1, as the file does) and prints the lines rbench looks for on its
                        output: the pieces of virage.START_RULES in the order of a good start, each with a made-up
                        rest (nothing when BENCHMARK_GAME_EXE is empty: the file finds no game then). The flights
                        begin at the height the game gives the character after a new game.
                        RBENCH_FAKE_FAIL has three more names here: refused_game (the file says the game's code is
                        not what it expects), not_changed (the file is loaded and says nothing), start_error (the
                        game never reaches the world and the file's only event is that error). Three names mean
                        something else here: hook_timeout (the proxy is never loaded, so nothing is written),
                        hook_inert (the proxy says that Windows did not load the file), startup_timeout (the game
                        is changed and never reaches the world). The others are as without the variable
  RBENCH_FAKE_FLIGHT_VERSION  with VIRAGE_FLIGHT=1: the flight file version whose start-up texts are played; the
                        harness names the one its record names. Without it, or when this rbench holds no texts
                        for it, the texts of providers.practice_start_version()

The camera CSV's seconds column counts route seconds (real flight time times
the speed factor), so that the track follows the route's model; the event
stamps are real time.

Its window lies outside every screen (it is still a visible top-level window,
so the harness finds it by process id and closes it the runners' way): a test
never draws over a game the user is playing.
"""
import ctypes
import ctypes.wintypes as wt
import datetime
import math
import os
import sys
import threading
import time

SPEED = max(1.0, float(os.environ.get("RBENCH_FAKE_SPEED") or 20))
FAIL = (os.environ.get("RBENCH_FAKE_FAIL") or "").strip()
MAX_S = float(os.environ.get("RBENCH_FAKE_MAX_S") or 600)
PLAY = (os.environ.get("RBENCH_FAKE_PLAY") or "") == "1"
PLAY_S = max(1.0, float(os.environ.get("RBENCH_FAKE_PLAY_S") or 60))
PLAY_SAVE = (os.environ.get("RBENCH_FAKE_PLAY_SAVE") or "") == "1"
# RBENCH_FAKE_LIVELY=1: the lines that tell of frames move (the docstring says how). Off: they are constant.
LIVELY = (os.environ.get("RBENCH_FAKE_LIVELY") or "") == "1"
LIVELY_BUILDS = (14, 9, 4)      # shaders being built in the first three fps lines of the run's first flight
LIVELY_STALL_MS = 54            # the one draw that waits for a shader, 6 route seconds into that flight
LIVELY_HITCH_MS = 83.2          # the long frame at each change of the game's clock
# A constructed value in the place of the game executable's hash (never a real file's hash).
GAME_HASH = "0123456789abcdef" * 4
# Where the window is put: far outside any screen (the coordinates Windows gives a minimized window).
OFF_SCREEN = (-32000, -32000)

HOOK_S = 3.0            # process start to the hook's ready line
MENU_S = 16.0           # process start to the screen that waits for a button
LOAD_S = 20.0           # accepted press to the world
READY_S = 4.0           # world to the plugin's anchor event
TELEPORT_S = 1.1
WARMUP_S = 14.0
PASS_GAP_S = 0.1
FPS_LINE_S = 5.0
ANCHOR = (-2915.1633, -6491.8013, 4.321)
# VIrage's flight file is in the runner and starts the game anew: its own switch, which staging sets for it.
NEW_GAME = (os.environ.get("VIRAGE_FLIGHT") or "") == "1"
# How far above a straight zone's start the game puts the character, as read back when the flight begins: after
# a save, and after a new game. The route file's sources say how both were measured (tests/test_inputs.py keeps
# these two equal to them).
PLAYER_DZ = 1.027
PLAYER_DZ_NEW_GAME = 0.942
START_DZ = PLAYER_DZ_NEW_GAME if NEW_GAME else PLAYER_DZ
CAMERA_DZ = 0.6

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32.QueryPerformanceCounter.argtypes = [ctypes.POINTER(ctypes.c_int64)]
kernel32.QueryPerformanceFrequency.argtypes = [ctypes.POINTER(ctypes.c_int64)]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]

_START = time.perf_counter()
_print_lock = threading.Lock()
# building, longest, lines: only RBENCH_FAKE_LIVELY changes them (shaders being built now, the longest frame since
# the last periodic line, how many periodic lines were printed).
state = {"frozen": False, "closing": False, "world": False, "draws": 11.0, "fps": 60.0, "building": 0, "longest": 0.0,
         "lines": 0}


def qpc():
    value = ctypes.c_int64()
    kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    value = ctypes.c_int64()
    kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def fake_now():
    """Fake seconds since the process started."""
    return (time.perf_counter() - _START) * SPEED


def sleep_until(fake_second):
    while True:
        left = (fake_second - fake_now()) / SPEED
        if left <= 0:
            return
        time.sleep(min(left, 0.02))


def stage(text):
    """An untimed stage line, as the runners print on stdout."""
    if state["frozen"]:
        return
    with _print_lock:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()


def log(level, module, text):
    """A timed line, as the runners' tracing layer prints on stderr (UTC)."""
    if state["frozen"]:
        return
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    with _print_lock:
        sys.stderr.write("%s %5s %s: %s\n" % (stamp, level, module, text))
        sys.stderr.flush()


# ------------------------------------------------------------------ identity

def runner_identity():
    """(prefix, crate) of the runner this process plays: the prefix from RBENCH_FAKE_PREFIX when the harness set
    it, else from the <PREFIX>_DATA_DIR variable it set; the crate, as the log lines spell it, is the prefix in
    lower case."""
    prefix = (os.environ.get("RBENCH_FAKE_PREFIX") or "").strip().upper()
    if not prefix:
        others = sorted(name[:-len("_DATA_DIR")] for name in os.environ
                        if name.upper().endswith("_DATA_DIR") and not name.upper().startswith("RBENCH_"))
        prefix = (others or ["LARP"])[0].upper()
    return prefix, prefix.lower()


PREFIX, CRATE = runner_identity()
# The exe's own name, as its build id and log lines spell it.
STEM = CRATE
# The one profile every runner is flown with: its option table is the one the settings line counts.
PROFILE = "larp-generic"

# The repository, for the option tables and the title's start values the real runners print from.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rbench import gamesettings, save, settings_ini  # noqa: E402
if NEW_GAME:
    # Read now, before the first line is printed: the harness counts the seconds from this runner's line that the
    # game is mapped to the flight file's word that it changed the game, and reading modules takes a moment.
    from rbench import providers, virage  # noqa: E402,F401


# ------------------------------------------------------------------ the window

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


WM_CLOSE = 0x0010
WM_SYSCOMMAND = 0x0112
SC_CLOSE = 0xF060


def window_proc(hwnd, message, wparam, lparam):
    if message == WM_SYSCOMMAND and (wparam & 0xFFF0) == SC_CLOSE:
        # The one close every runner of the family takes. A frozen process takes nothing.
        if not state["frozen"]:
            state["closing"] = True
        return 0
    if message == WM_CLOSE:
        # A runner may pass a bare WM_CLOSE on to the game; a harness must not rely on it.
        return 0
    return user32.DefWindowProcW(hwnd, message, wparam, lparam)


_window_proc = WNDPROC(window_proc)


def make_window():
    """A small ordinary top-level window outside every screen. It is shown
    without being activated, so that it takes nobody's keyboard focus, and it
    is never drawn over another program's window."""
    instance = kernel32.GetModuleHandleW(None)
    window_class = WNDCLASSW()
    window_class.lpfnWndProc = _window_proc
    window_class.hInstance = instance
    window_class.lpszClassName = "RbenchFakeRunner"
    user32.RegisterClassW(ctypes.byref(window_class))
    ws_ex_toolwindow, ws_ex_noactivate = 0x00000080, 0x08000000
    ws_caption, ws_sysmenu = 0x00C00000, 0x00080000
    hwnd = user32.CreateWindowExW(ws_ex_toolwindow | ws_ex_noactivate, "RbenchFakeRunner",
                                  "fake %s" % STEM, ws_caption | ws_sysmenu, OFF_SCREEN[0], OFF_SCREEN[1], 220, 60,
                                  None, None, instance, None)
    if hwnd:
        user32.ShowWindow(hwnd, 4)        # SW_SHOWNOACTIVATE
    return hwnd


def pump_until_closed(hwnd):
    message = wt.MSG()
    last_caption = 0.0
    while not state["closing"]:
        while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        if hwnd and not state["frozen"] and time.perf_counter() - last_caption > 0.5:
            # The real caption changes every few seconds too: find the window by process id.
            last_caption = time.perf_counter()
            user32.SetWindowTextW(hwnd, "fake %s | %s %.0f fps %.0f draws/frame" % (
                STEM, CRATE, state["fps"], state["draws"]))
        time.sleep(0.005)


# ------------------------------------------------------------------ input

PAD_BUTTONS = ("A", "B", "X", "Y", "MENU", "VIEW", "UP", "DOWN", "LEFT", "RIGHT", "LEFT_SHOULDER",
               "RIGHT_SHOULDER", "LEFT_STICK", "RIGHT_STICK")
KEY_NAMES = ("Enter", "Esc", "Backspace", "J", "L", "I", "K")


def parse_pad_script(text):
    """The runners' pad script grammar (gameinput/script.rs). Returns the accept
    moments in seconds since the process start; raises ValueError where the
    runners refuse the whole script."""
    accepts = []
    for number, line in enumerate(text.splitlines(), 1):
        words = line.split("#")[0].split()
        if not words:
            continue
        when = words[0]
        if when.startswith("f") and when[1:].isdigit():
            moment = None
        elif when.endswith("s"):
            try:
                moment = float(when[:-1])
            except ValueError:
                raise ValueError("line %d: bad time `%s`" % (number, when))
            if moment < 0:
                raise ValueError("line %d: bad time `%s`" % (number, when))
        else:
            raise ValueError("line %d: `%s` is no time (`<seconds>s` or `f<frame>`)" % (number, when))
        what = words[1:]

        def level(word, low):
            try:
                value = float(word)
            except ValueError:
                value = None
            if value is None or not low <= value <= 1.0:
                raise ValueError("line %d: `%s` is not a number from %s to 1" % (number, word, low))

        if len(what) in (2, 3) and what[0] == "press":
            if what[1].upper() not in PAD_BUTTONS:
                raise ValueError("line %d: unknown button `%s`" % (number, what[1]))
            if len(what) == 3 and not (what[2].isdigit() and int(what[2]) > 0):
                raise ValueError("line %d: `%s` is no hold in milliseconds" % (number, what[2]))
            if what[1].upper() == "A" and moment is not None:
                accepts.append(moment)
        elif len(what) == 2 and what[0] in ("down", "up"):
            if what[1].upper() not in PAD_BUTTONS:
                raise ValueError("line %d: unknown button `%s`" % (number, what[1]))
        elif len(what) == 4 and what[0] == "stick" and what[1] in ("l", "L", "r", "R"):
            level(what[2], -1.0)
            level(what[3], -1.0)
        elif len(what) == 3 and what[0] == "trigger" and what[1] in ("l", "L", "r", "R"):
            level(what[2], 0.0)
        else:
            raise ValueError("line %d: not a step (press, down, up, stick, trigger)" % number)
    return accepts


def key_line_ok(line):
    """True for a line the proxy's virtual controller plays: <Key> [<hold> [<delay>]]."""
    words = line.split()
    if not words or len(words) > 3 or words[0] not in KEY_NAMES:
        return False
    try:
        return all(float(word) >= 0 for word in words[1:])
    except ValueError:
        return False


class Buttons:
    """Where accepts come from: the proxy's key file or the runner's pad script."""

    def __init__(self):
        self.keys_file = os.environ.get("RBENCH_KEYS_FILE") or ""
        self.keys_offset = 0
        self.script_accepts = []
        script = os.environ.get(PREFIX + "_INPUT_SCRIPT") or ""
        module = "%s_hle::modules::gameinput::script" % CRATE
        if script:
            try:
                with open(script, "r", encoding="utf-8") as handle:
                    self.script_accepts = sorted(parse_pad_script(handle.read()))
                log("INFO", module, "input script: played on pad slot 0, which is connected from now on "
                    "path=%s steps=%d process_age_s=0.4" % (script, len(self.script_accepts)))
            except OSError as error:
                log("WARN", module, "input script: not read, none is played path=%s error=%s" % (script, error))
            except ValueError as error:
                log("WARN", module, "input script: refused, none is played: %s" % error)

    def accepts_between(self, fake_from, fake_to):
        """Number of accept presses that began in (fake_from, fake_to]."""
        count = sum(1 for moment in self.script_accepts if fake_from < moment <= fake_to)
        if not self.keys_file:
            return count
        try:
            with open(self.keys_file, "rb") as handle:
                handle.seek(self.keys_offset)
                data = handle.read()
        except OSError:
            return count
        end = data.rfind(b"\n")
        if end < 0:
            return count
        self.keys_offset += end + 1
        for line in data[:end].decode("ascii", "replace").splitlines():
            if not line.strip():
                continue
            if not key_line_ok(line):
                log("WARN", "fake_proxy", "not a key line, skipped: %r" % line)
            elif line.split()[0] == "Enter":
                count += 1
        return count


# ------------------------------------------------------------------ the hook's log

def hook_log_path():
    explicit = os.environ.get("RBENCH_FAKE_HOOK_LOG")
    if explicit:
        return explicit
    dll = os.environ.get("RBENCH_HOOK_DLL")
    return os.path.join(os.path.dirname(dll), "shvi.log") if dll else ""


def write_hook_log(game_exe):
    path = hook_log_path()
    if not path:
        return
    if os.path.basename(path).lower() == "vise.log":
        lines = [
            "[INFO] vise_core bootstrap started; root=%s" % os.path.dirname(path),
            "[INFO] loaded config from 'vise.ini': tick_hz=60 game_tick=frame enable_plugin_watch=false "
            "poll_interval_ms=25 log_level=INFO enable_luau_watch=true enable_overlay=false "
            "enable_save_blob=false profiles_dir='profiles' plugins_dir='plugins' scripts_dir='scripts'",
            "[INFO] matched target image: build='1.0.2.1' executable='game_scarlett_master.exe'",
            "[INFO] live native handler verification: verified=6829, skipped=0",
            "[INFO] save blob disabled by vise.ini (enable_save_blob = false)",
        ]
        if FAIL == "hook_inert":
            lines.append("[WARN] script-thread inline hook skipped (prologue mismatch); using worker tick loop")
        elif FAIL != "hook_timeout":
            lines += [
                "[INFO] script-thread inline hook installed at 0x00007FFEB5612550 (rva=0x03DE2550, patch_len=19)",
                "[INFO] loaded plugin 'benchmark_flyover.asi'",
                "[INFO] plugin directory load complete: loaded=1, failed=0, plain=0",
                "[INFO] DX12 ImGui overlay disabled by config (enable_overlay=false)",
            ]
    else:
        lines = [
            "ScriptHook VI core, ABI 1.10. Runner %s; looking for the title on its command line" % sys.executable,
            "title %s (build 1794606036); waiting for the runner to map it" % game_exe,
        ]
        if FAIL == "hook_inert":
            lines.append("title not found in memory after 600 s; staying inert")
        elif FAIL != "hook_timeout":
            lines += [
                "title mapped at 00007FFEB1830000 with imports bound, after 412 ms",
                "ready: 1 plugin(s); scripts start after 30 offline ticks",
            ]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        for line in lines:
            handle.write((line + "\n").encode("utf-8"))
            handle.flush()


# ------------------------------------------------------------------ the plugin

class ScenarioError(Exception):
    pass


class Plugin:
    """benchmark_flyover.asi as far as its files go (flyover-plugin notes, sections 4 to 6)."""

    def __init__(self):
        self.run_dir = os.environ.get("BENCHMARK_RUN_DIR") or os.getcwd()
        self.hz = qpc_hz()
        self.events = None
        self.player = ANCHOR
        self.flights_done = 0

    def open(self):
        self.events = open(os.path.join(self.run_dir, "scenario.jsonl"), "wb")

    def emit(self, event, name, position=(0.0, 0.0, 0.0), hour=-1, population=False, weather=0):
        line = '{"event":"%s","name":"%s","qpc_ticks":%d,"qpc_hz":%d,"position":[%.4f,%.4f,%.4f],' \
               '"yaw_deg":%.3f,"hour":%d' % (event, name, qpc(), self.hz, position[0], position[1],
                                             position[2], 0.0, hour)
        if population:
            line += ',"population":{"pedestrians":%d,"vehicles":%d,"radius_m":40}' % (12, 3)
        if weather:
            # The game shows "sunny" as the type of the save's season; any other weather comes back as it was set.
            line += ',"weather_hash":%d' % (1475689573 if weather == 1632247697 else weather)
        self.events.write((line + "}\n").encode("ascii"))
        self.events.flush()

    def fail(self, name, hour=-1):
        self.emit("error", name, hour=hour)
        self.events.close()
        raise ScenarioError(name)

    @staticmethod
    def number(name, default=None, low=None, high=None):
        text = os.environ.get(name, "")
        if not text.isdigit() or len(text) > 15:
            return default
        value = int(text)
        if (low is not None and value < low) or (high is not None and value > high):
            return None
        return value

    @staticmethod
    def point(name):
        parts = (os.environ.get(name) or "").split()
        try:
            values = tuple(float(part) for part in parts)
        except ValueError:
            return None
        if len(values) != 3 or not all(math.isfinite(v) for v in values) or values == (0.0, 0.0, 0.0):
            return None
        return values

    def read_path(self, path, start):
        try:
            with open(path, "rb") as handle:
                lines = handle.read().decode("ascii", "replace").split("\n")
        except OSError:
            self.fail("flight_path_unreadable")
        rows = []
        for line in lines[1:]:
            if not line.strip():
                continue
            try:
                row = tuple(float(part) for part in line.split(","))
            except ValueError:
                self.fail("flight_path_invalid")
            if len(row) != 6 or (rows and row[0] <= rows[-1][0]):
                self.fail("flight_path_invalid")
            rows.append(row)
        if len(rows) < 2:
            self.fail("flight_path_invalid")
        if math.dist(rows[0][1:4], start) > 2.0:
            self.fail("flight_path_start_mismatch")
        return rows

    def settings(self, number):
        prefix = "BENCHMARK_P%d_" % number
        seconds = self.number(prefix + "SCENARIO_SECONDS", low=8, high=3600)
        start = self.point(prefix + "FLIGHT_START")
        end = self.point(prefix + "FLIGHT_END")
        hour = self.number(prefix + "FLIGHT_HOUR", low=0, high=23)
        if seconds is None or start is None or end is None or hour is None:
            self.fail("invalid_flight_route")
        after_half = self.number(prefix + "FLIGHT_HOUR_AFTER_HALF", default=hour, low=0, high=23)
        changes = []
        for part in (os.environ.get(prefix + "FLIGHT_HOUR_CHANGES") or "").rstrip(";").split(";"):
            if part:
                try:
                    at_ms, at_hour = (int(piece) for piece in part.split(":"))
                except ValueError:
                    self.fail("invalid_flight_route")
                changes.append((at_ms / 1000.0, at_hour))
        if after_half is None or (changes and after_half != hour):
            self.fail("invalid_flight_route")
        camera = self.number(prefix + "FLIGHT_CAMERA", default=0) == 1
        path = os.environ.get(prefix + "FLIGHT_PATH") or ""
        if path and not camera:
            self.fail("flight_path_needs_camera")
        if not camera:
            self.fail("invalid_flight_route")       # this stand-in flies camera mode only
        return {"seconds": seconds, "start": start, "end": end, "hour": hour, "after_half": after_half,
                "changes": changes, "weather": self.number(prefix + "FLIGHT_WEATHER", default=0),
                "path": self.read_path(path, start) if path else None}

    @staticmethod
    def camera(setting, t):
        """(position, yaw in degrees) of the camera at route second t."""
        seconds = setting["seconds"]
        fraction = min(max(t / seconds, 0.0), 1.0)
        rows = setting["path"]
        if rows is None:
            a = (setting["start"][0], setting["start"][1], setting["start"][2] + START_DZ)
            b = setting["end"]
            position = tuple(a[i] + (b[i] - a[i]) * fraction for i in range(3))
            yaw = math.degrees(math.atan2(-(b[0] - a[0]), b[1] - a[1]))
            return (position[0], position[1], position[2] + CAMERA_DZ), yaw
        tau = rows[0][0] + fraction * (rows[-1][0] - rows[0][0])
        j = 1
        while j < len(rows) - 1 and rows[j][0] <= tau:
            j += 1
        i = j - 1
        u = (tau - rows[i][0]) / (rows[j][0] - rows[i][0])
        before, after = rows[max(i - 1, 0)], rows[min(j + 1, len(rows) - 1)]
        h00, h10 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u
        h01, h11 = 3 * u ** 2 - 2 * u ** 3, u ** 3 - u ** 2
        position = tuple(
            h00 * rows[i][k] + h10 * 0.5 * (rows[j][k] - before[k]) + h01 * rows[j][k]
            + h11 * 0.5 * (after[k] - rows[i][k]) for k in (1, 2, 3))
        step = math.remainder(rows[j][5] - rows[i][5], 360.0)
        yaw = math.remainder(rows[i][5] + step * u, 360.0)
        return position, yaw

    def run_pass(self, number, first):
        setting = self.settings(number)
        if first:
            self.emit("anchor", "player", ANCHOR, hour=setting["hour"], population=True)
        self.emit("pass", str(number), self.player)
        parked = (setting["start"][0], setting["start"][1], setting["start"][2] + START_DZ)
        if math.dist(self.player, setting["start"]) <= 2.0:
            self.emit("setup", "spawn", self.player)
        else:
            self.emit("setup", "teleport", setting["start"])
            time.sleep(TELEPORT_S / SPEED)
        self.player = parked
        if FAIL == "mismatch" and number == 1:
            self.emit("phase", "flight", parked, hour=setting["hour"], population=True,
                      weather=setting["weather"])
        self.emit("phase", "warmup", setting["start"])
        if FAIL == "stall" and number == 1:
            state["frozen"] = True          # no log line, no event, no reaction to a close
            while True:
                time.sleep(1.0)
        time.sleep(WARMUP_S / SPEED)
        state["draws"], state["fps"] = 3600.0, 30.0
        self.emit("phase", "flight", parked, hour=setting["hour"], population=True, weather=setting["weather"])
        flight_start = time.perf_counter()
        builds = list(LIVELY_BUILDS) if LIVELY and number == 1 else []
        stall_due = bool(builds)
        seconds = setting["seconds"]
        hour = setting["hour"]
        checkpoints = [(seconds * 0.25, "checkpoint", "quarter"), (seconds * 0.5, "checkpoint", "half"),
                       (seconds * 0.75, "checkpoint", "three_quarters"), (float(seconds), "finish", "flyover")]
        changes = list(setting["changes"])
        with open(os.path.join(self.run_dir, "p%d-flight-camera.csv" % number), "wb") as telemetry:
            telemetry.write(b"seconds,x,y,z,route_error_m,route_yaw_deg,camera_yaw,camera_yaw_error\n")
            next_row = 1.0

            def row(t):
                position, yaw = self.camera(setting, t)
                telemetry.write(("%.3f,%.4f,%.4f,%.4f,%.2f,%.2f,%.2f,%.2f\n" % (
                    t, position[0], position[1], position[2], 0.0, yaw, yaw, 0.0)).encode("ascii"))
                telemetry.flush()
                return position

            while checkpoints:
                t = (time.perf_counter() - flight_start) * SPEED
                while changes and t >= changes[0][0]:
                    hour = changes.pop(0)[1]
                    lively_hitch()
                if builds:
                    state["building"] = builds[int(t / FPS_LINE_S)] if t < FPS_LINE_S * len(builds) else 0
                if stall_due and t >= FPS_LINE_S + 1.0:
                    stall_due = False
                    log("INFO", "%s_gpu::pipeline::make" % CRATE, "pipeline: stall on draw/dispatch ms=%d "
                        "kind=\"graphics_no_depth\" rts=1 made_here=true frame=%d being_made=%d shaders=[vertex "
                        "0000000000000001, pixel 0000000000000002]" % (LIVELY_STALL_MS, int(t * 30), state["building"]))
                if number == 1 and t >= seconds * 0.3:
                    if FAIL == "exit":
                        stage("title exited with 3")
                        os._exit(3)
                    if FAIL == "scenario_timeout":
                        while True:             # the log goes on, the flight does not
                            time.sleep(1.0)
                if FAIL == "scenario_error" and self.flights_done >= 1 and t >= seconds * 0.3:
                    self.fail("camera_not_on_route")
                if t >= checkpoints[0][0]:
                    _, event, name = checkpoints.pop(0)
                    position = row(t)
                    if name == "half" and setting["after_half"] != setting["hour"]:
                        hour = setting["after_half"]
                        lively_hitch()
                    self.emit(event, name, position, hour=hour, population=True, weather=setting["weather"])
                    next_row = t + 1.0
                elif t >= next_row:
                    row(t)
                    next_row = t + 1.0
                time.sleep(0.002)
        self.flights_done += 1
        state["draws"], state["building"] = 3400.0, 0

    def run(self):
        count = self.number("BENCHMARK_PASS_COUNT", low=1, high=64)
        if count is None:
            self.fail("invalid_pass_count")
        for number in range(1, count + 1):
            self.run_pass(number, first=number == 1)
            time.sleep(PASS_GAP_S / SPEED)
        if FAIL == "no_session":
            return
        self.emit("finish", "session", self.player)
        self.events.close()


# ------------------------------------------------------------------ the runner

def lively_hitch():
    """One long frame, as a real runner reports it when the game's clock is changed (RBENCH_FAKE_LIVELY only)."""
    if not LIVELY:
        return
    state["longest"] = LIVELY_HITCH_MS
    log("WARN", "%s_gpu::host" % CRATE, "hitch: frame interval exceeded threshold dt_ms=%.1f present_ms=0.4 "
        "dlssfg_ms=0.0 prep_ms=72.1 pre_prep_ms=0.3 gpu_wait_ms=0.0 thin_wait_ms=0.0 reflex_ms=0.0 frame_wait_ms=0.0 "
        "heapfeed_ms=0.4 pso_wait_ms=0.0 copies_ms=0.0 copies_mb=0.00 copyback_ms=0.0 copyback_mb=0.00 draws=16 "
        "making=0" % LIVELY_HITCH_MS)


def fps_lines():
    """The periodic fps line and its interval summary, every five (fake) seconds."""
    module = "%s_gpu::host" % CRATE
    while True:
        time.sleep(FPS_LINE_S / SPEED)
        fps, draws, building, longest = state["fps"], state["draws"], 0, 0.0
        if LIVELY:
            state["lines"] += 1
            fps = round(fps * (1.0 + 0.05 * math.sin(state["lines"] * 0.9)), 1)
            building, longest, state["longest"] = state["building"], state["longest"], 0.0
        log("INFO", module, "times between presents over %d frames: shortest %.1f ms, median %.1f, 95th "
            "percentile %.1f, 99th %.1f, longest %.1f; change from one to the next: median 0.4 ms, 95th "
            "percentile 1.9, largest 4.2; total interval %d us" % (
                int(fps * FPS_LINE_S), 900.0 / fps, 1000.0 / fps, 1100.0 / fps, 1200.0 / fps,
                max(1400.0 / fps, longest), int(FPS_LINE_S * 1e6)))
        log("INFO", module, "%.1f fps, %.1f ms/frame (%.1f ms preparing: copies 0.1 ms 0.9 MB; 0.1 ms on the "
            "GPU; 0.1 ms copying back 0.0 MB), %.0f draws/frame; dropped per frame: 0 without a host pipeline "
            "(%d being made), 0 indirect executions" % (fps, 1000.0 / fps, 400.0 / fps, draws, building))


def settings_lines(data_dir, resolution):
    """Read settings.ini as the runners do and print their `settings` line; returns the keys set."""
    path = os.path.join(data_dir, "7952987A", "settings.ini")
    fixed = "; fixed by the environment: resolution=%s (%s_RESOLUTION)" % (resolution, PREFIX)
    if not os.path.isfile(path):
        stage("settings       %s written with its defaults" % path)
        return {}
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        text = handle.read()
    values = settings_ini.parse(text)[0]
    if FAIL == "unknown_key" and values.pop("display_mode", None) is not None:
        number = [line.startswith("display_mode") for line in text.splitlines()].index(True) + 1
        log("WARN", "%s_hle::settings" % CRATE, "settings: %s line %d: unknown key `display_mode`, ignored" % (
            path, number))
    table = settings_ini.options(PROFILE)
    values = {key: value for key, value in values.items() if key in table and value != "default"}
    shown = ", ".join("%s=%s" % (key, settings_ini.printed_value(PROFILE, key, value)) for key, value in values.items())
    stage("settings       %s: %d of %d options set: %s%s" % (path, len(values), settings_ini.option_count(PROFILE),
                                                            shown, fixed) if values else
          "settings       %s: every option at default (the title's own values)%s" % (path, fixed))
    return values


def first_apply_lines(settings, resolution):
    """The lines of the title's first settings apply: the title's Series X start values, ours put over them."""
    own = gamesettings.SERIES_X
    stage("ui layout      output %s; the title's UI plane as it came: on 0, 0x0" % resolution)
    ours = ["resolution %s (the title's %s)" % (resolution, own["resolution"])]
    ours += ["%s %s (the title's %s)" % (key, value, own[key]) for key, value in settings.items() if key in own]
    stage("settings       the title's first settings apply: ours put in: " + ", ".join(ours))


def startup_lines(game_exe, console):
    data_dir = os.environ.get(PREFIX + "_DATA_DIR") or "data"
    cache_dir = os.environ.get(PREFIX + "_CACHE_DIR") or "cache"
    resolution = os.environ.get(PREFIX + "_RESOLUTION") or "3840x2160"
    width, _, height = resolution.partition("x")
    log("INFO", STEM, '%s build build="%s-BUILD-ID:dev;"' % (STEM, STEM.upper()))
    stage("build          Series X 1.0.2.1 (%s)" % GAME_HASH)
    log("INFO", "%s_hle::modules::dstorage::store" % CRATE, "dstorage store: read dir=%s\\dstorage "
        "entries=3717 mb=336 cap_gb=256 bad_records=0 torn_index_bytes=0 unindexed_data_bytes=0" % cache_dir)
    stage("mapped at      0x7ffeb1830000 (preferred 0x140000000)")
    stage("title          7952987A, storage %s\\7952987A/storage (2048 MB)" % data_dir)
    stage("console        Xbox Series %s" % ("S" if console == "series-s" else "X"))
    stage("bound          %s: 97 hle, 418 host, 72 title, 0 missing" % os.path.basename(game_exe))
    settings = settings_lines(data_dir, resolution)
    stage("resolution     the title's output size this run: %s from %s_RESOLUTION" % (resolution, PREFIX))
    log("INFO", "%s::hooks" % STEM, "pipelines: menu input enabled during startup, waiting at render phases")
    first_apply_lines(settings, resolution)
    log("INFO", "%s_gpu::host" % CRATE, "swap chain: presenting to a window width=%s height=%s format=28 "
        "tearing=true vsync=false sync_interval=0" % (width or "3840", height or "2160"))
    log("INFO", "%s_gpu::pipeline::make" % CRATE, "pipelines: those of the title's creations in earlier "
        "runs are queued listed=88808 queued=88808 ms=1110")
    log("INFO", "%s_gpu::pipeline::make" % CRATE, "pipelines: startup queue drained, switching to steady "
        "workers made=100219 skipped_with_blob=83472")


# Constructed names of what a player's first start leaves in the data folder (no real profile or save id).
PLAY_USER_DIR = ("7952987A",) + save.CONSTRUCTED_USER
PLAY_CONTAINER = "SettingsProfileSettings~0123456789abcdef"   # an invented id
PLAY_SLOT = "SARC0001~00000000000000a1"                       # a manual save slot, invented id
PLAY_PLAYER = "Player~00000000000000b1"                       # the player container beside it, invented id
PLAY_SLOT_TITLE = "Free Roam - Day 1"


def play(data_dir):
    """"Play once": the player accepts the terms and sets the brightness (the title writes its settings
    profile container), with RBENCH_FAKE_PLAY_SAVE=1 plays to free roam and saves manually (a slot), then quits.
    The files are constructed stand-ins in the folders a title uses; they carry no real data."""
    user = os.path.join(data_dir, *PLAY_USER_DIR)
    sleep_until(MENU_S + PLAY_S * 0.4)
    # In the game's container layout (save.write_container), so that rbench's setup accepts them as it accepts a
    # real title's: the profile with the two values rbench reads, a manual slot with a title, its Player~.
    now = int(time.time())
    save.write_container(os.path.join(user, PLAY_CONTAINER), "v8", "Settings", now, save.profile_payload(0, 1.0))
    stage("settings       the title saved its settings profile (fake: %s)" % PLAY_CONTAINER)
    if PLAY_SAVE and FAIL == "no_save":
        stage("save           the player quit without saving (fake: RBENCH_FAKE_FAIL=no_save)")
    elif PLAY_SAVE:
        sleep_until(MENU_S + PLAY_S * 0.7)
        now = int(time.time())
        save.write_container(os.path.join(user, PLAY_SLOT), "v1", PLAY_SLOT_TITLE, now,
                             b"constructed save slot\n" * 16)
        save.write_container(os.path.join(user, PLAY_PLAYER), "v1", "Player", now,
                             b"constructed player record\n" * 12)
        stage("save           a manual save was written (fake: %s, %s)" % (PLAY_SLOT, PLAY_SLOT_TITLE))
    sleep_until(MENU_S + PLAY_S)
    state["closing"] = True                     # the player quits the game


# ------------------------------------------------------------------ VIrage's flight file

# A made-up module base in the proxy's own spelling: the one of this runner's "mapped at" line.
PROXY_BASE = "0x7FFEB1830000"


def proxy_lines(dll, entry="-", fail=""):
    """What rbench's proxy writes into its log about the file it was told to load (proxy/worker.c), in the
    proxy's place: the path as it was given, and that Windows loaded it. fail "hook_inert": Windows refuses it."""
    from rbench import runners
    lines = ["proxy active: pid=%d exe=%s (the practice runner in the proxy's place)" % (os.getpid(), sys.executable)]
    if not dll:
        return lines + ["hook: RBENCH_HOOK_DLL is not set, no hook is started"]
    lines.append(runners.PROXY_LOADING + dll)
    if fail == "hook_inert":
        return lines + ["hook: not loaded, LoadLibraryExW error 126"]
    loaded = runners.PROXY_LOADED + PROXY_BASE
    if entry == "-":
        return lines + [loaded + ", no start call asked"]
    # Asked to call a start function, the proxy finds none in this file and leaves it loaded.
    return lines + [loaded, "hook: not started, no export %s, GetProcAddress error 127" % (entry or "(default)")]


def start_texts():
    """The start-up texts (an entry of virage.START_RULES) this practice run plays: those of the version the
    harness names in RBENCH_FAKE_FLIGHT_VERSION, which is the one its watch and the checks read. This process is a
    child without the launcher's variables, so in an installed rbench it cannot look the pinned version up itself.
    Without a name, or with one this rbench holds no texts for, the texts of providers.practice_start_version(),
    which is where the watch turns then as well."""
    from rbench import providers, virage
    named = virage.start_rules(os.environ.get("RBENCH_FAKE_FLIGHT_VERSION") or "")
    return named or virage.start_rules(providers.practice_start_version())


def flight_file_lines(fail=""):
    """(before, after): the lines VIrage's flight file prints before the game has loaded, and those it prints
    after, as this stand-in says them. Each is the file's marker, the piece rbench looks for (start_texts) and a
    rest made up here: none is a line of the file itself. They stand in the order of a good start. With a
    failure they end where the file would fall silent."""
    rules = start_texts()
    marker = rules["marker"]
    if fail in ("hook_timeout", "hook_inert", "not_changed"):
        return [], []
    # The piece of the last step ends where the file puts a number.
    steps = ["%s %s%s (practice)" % (marker, piece, " 30 ticks" if name == "flyover" else "")
             for name, piece in rules["steps"]]
    if fail == "refused_game":
        return [steps[0], "%s %s (practice: RBENCH_FAKE_FAIL=refused_game)" % (marker, rules["refusals"][0][0])], []
    # The step that proves the game is changed ends the part before the load; the file's word about the game's
    # opening comes from a thread of its own, here right after it.
    cut = [name for name, _piece in rules["steps"]].index(rules["changed"]) + 1
    before = steps[:cut] + ["%s %s (practice)" % (marker, rules["prologue"])]
    return before, ([] if fail == "startup_timeout" else steps[cut:])


def waiting_line(seconds):
    """The line the flight file repeats while it waits for the player to stand in the world."""
    rules = start_texts()
    return "%s %s t=%d (practice)" % (rules["marker"], rules["waiting"], seconds)


def says(text):
    """A line of the flight file: on stderr as it is, without the runners' time stamp."""
    if state["frozen"]:
        return
    with _print_lock:
        sys.stderr.write(text + "\n")
        sys.stderr.flush()


def new_game():
    """The runner's life when VIrage's flight file is in it: the game starts anew and no screen waits for a
    button."""
    rules = start_texts()
    run_dir = os.environ.get("BENCHMARK_RUN_DIR") or os.getcwd()
    before, after = flight_file_lines(FAIL)
    sleep_until(HOOK_S)
    loaded = FAIL not in ("hook_timeout", "hook_inert") and bool(os.environ.get("RBENCH_HOOK_DLL"))
    proxy_log = os.environ.get("RBENCH_PROXY_LOG") or ""
    if proxy_log and FAIL != "hook_timeout":
        with open(proxy_log, "ab") as handle:
            for line in proxy_lines(os.environ.get("RBENCH_HOOK_DLL") or "",
                                    os.environ.get("RBENCH_HOOK_ENTRY") or "", FAIL):
                handle.write(("%d %s\n" % (qpc(), line)).encode("utf-8"))
    # The file starts its own thread only when it is told to, and that thread leaves the mark.
    started = loaded and os.environ.get("BENCHMARK_BOOT_FALLBACK") == "1"
    if started:
        with open(os.path.join(run_dir, rules["loaded_file"]), "ab") as handle:
            handle.write((rules["loaded_text"] + "\n").encode("utf-8"))
    if not started or not os.environ.get("BENCHMARK_GAME_EXE"):
        before, after = [], []              # no thread, or no game to look for: not a word
    for number, line in enumerate(before):
        sleep_until(HOOK_S + 0.5 * (number + 1))
        says(line)
    while not after:                        # the start ends here for good; the runner itself goes on
        time.sleep(1.0)
    state["draws"] = 4.0
    time.sleep(LOAD_S / SPEED)
    log("INFO", "%s_gpu::pipeline::make" % CRATE, "pipelines: the title's render phases are built, it was "
        "held until every queued pipeline was made queued_at_its_start=0 ms=2")
    state["world"], state["draws"], state["fps"] = True, 3800.0, 30.0
    for line in after:
        says(line)
    plugin = Plugin()
    try:
        plugin.open()
    except OSError as error:
        cannot = [piece for piece, _code, _sentence in rules["refusals"] if "scenario.jsonl" in piece]
        says("%s %s (%s)" % (rules["marker"], cannot[0] if cannot else "no event file", error))
        return
    waited = 0.0
    while waited < READY_S:
        time.sleep(2.0 / SPEED)
        waited += 2.0
        says(waiting_line(waited))
    try:
        if FAIL == "start_error":
            plugin.fail("player_or_scene_unavailable")      # what the file reports when its own wait is over
        plugin.run()
    except ScenarioError as error:
        log("INFO", "fake_plugin", "scenario ended with error %s" % error)


def game(game_exe):
    """The runner's life after its start-up lines, on a worker thread."""
    if PLAY:
        play(os.environ.get(PREFIX + "_DATA_DIR") or "data")
        return
    if NEW_GAME:
        new_game()
        return
    buttons = Buttons()
    sleep_until(HOOK_S)
    write_hook_log(game_exe)
    sleep_until(MENU_S)
    seen = MENU_S
    while FAIL in ("startup_timeout", "hook_inert", "hook_timeout"):
        time.sleep(1.0)                     # the first screen stays for good
    while True:
        now = fake_now()
        if buttons.accepts_between(seen, now) > 0:
            break
        seen = now
        time.sleep(0.01)
    state["draws"] = 4.0
    time.sleep(LOAD_S / SPEED)
    log("INFO", "%s_gpu::pipeline::make" % CRATE, "pipelines: the title's render phases are built, it was "
        "held until every queued pipeline was made queued_at_its_start=0 ms=2")
    state["world"], state["draws"], state["fps"] = True, 3800.0, 30.0
    plugin = Plugin()
    try:
        plugin.open()
    except OSError as error:
        log("WARN", "fake_plugin", "benchmark: cannot open scenario.jsonl (%s)" % error)
        return
    time.sleep(READY_S / SPEED)
    try:
        plugin.run()
    except ScenarioError as error:
        log("INFO", "fake_plugin", "scenario ended with error %s" % error)


def main(argv):
    if len(argv) < 2 or argv[0] != "run":
        print("usage: fake_runner.py run <game exe> --execute [--console series-x]")
        return 2
    game_exe = argv[1]
    console = argv[argv.index("--console") + 1] if "--console" in argv[:-1] else "series-x"
    if "--execute" not in argv:
        stage("not executing (pass --execute to start the title)")
        return 0

    def give_up():
        time.sleep(MAX_S)
        os._exit(99)

    threading.Thread(target=give_up, daemon=True).start()
    startup_lines(game_exe, console)
    hwnd = make_window()
    threading.Thread(target=fps_lines, daemon=True).start()
    threading.Thread(target=game, args=(game_exe,), daemon=True).start()
    pump_until_closed(hwnd)
    log("INFO", "%s_hle::modules::lifecycle" % CRATE, "title: suspending (window closed) routines=2")
    time.sleep(1.0 / SPEED)
    log("INFO", "%s_hle::modules::lifecycle" % CRATE, "title: ending (did not finish suspending in time)")
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
