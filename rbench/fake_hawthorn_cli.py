# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Stand-in for hawthorn-cli.exe, for tests and for offline runs ("fake": true).

It answers `status`, `bench` and `stop` the way Hawthorn's documentation (docs\\cli.md), its
published source and the dry runs describe, and for a `bench` it creates a synthetic Hawthorn run
folder with the files of a real one: bench-plan.json, bench-settings.json, bench-time.json,
scenario.jsonl with real QPC stamps, presents.csv, frames.csv, results.json, the camera files,
shvi\\shvi.log.  Every duration is divided by a speed factor.  Without --fake-engine it starts no
engine and opens no window.

    python -I -B rbench\\fake_hawthorn_cli.py --fake-data DIR [--fake-speed N] [--fake-mode MODE]
                                   [--fake-status JSON] [--fake-profiles JSON]
                                   [--fake-engine EXE [--fake-engine-close close|ignore]] <command> ...

--fake-engine EXE plays a benchmark the way Hawthorn's processes do: this command (the starter, the
adapter's child) runs a second copy of itself as the launcher, a process of its own that plays the
game and writes the run folder, and the launcher starts EXE (a copy of the Python interpreter under
another name, made by the tests) running `engine`: the stand-in engine, a process with one visible
top-level window (off screen, never activated).  The game ends early when the engine ends; the
launcher then finishes the run as Hawthorn does ("incomplete", exit code 5) and exits by itself,
noting it in DIR\\cli\\launcher-exit.json.  The engine logs the window messages it gets to
DIR\\engine\\messages.jsonl: Escape (WM_KEYDOWN 0x1B) is logged and does nothing, as in Hawthorn's
engine during a command line's benchmark; WM_SYSCOMMAND / SC_CLOSE closes the window and ends the
engine (--fake-engine-close ignore: logged and ignored, an engine that must be ended by force).
`engine` also ends on DIR\\engine\\quit.flag (the launcher's quit at the end of a complete game) and
after --fake-engine-life seconds (default 120), so that no window stays behind a failed test.

The keys of the `start`, `started`, `progress` and `game` lines are invented: Hawthorn's schema
does not list them.  The `plan`, `result` and `error` lines follow the schema and the dry runs seen
on this PC (a matrix's base is the game's settings, or the profile's, with each --set applied; a
--matrix factor adds "value" games and leaves the base alone; a missing profile is
`no such profile: NAME` [not_found], exit code 2).

--fake-profiles maps profile names to their settings in the catalogue's names; without it every
name is known and holds PROFILE_BASE.

Modes: complete (default), error:<reason_id>, exit:<code>, usage, no-profile, no-folder,
hidden-folder, hang, hang-hard, stop-after:<n>, fail-after:<n>, throwaway (a matrix begins with a
throwaway game), step1-differs (a matrix's first reference applied another resolution), own-failed
(every game flies all its passes, but Hawthorn fails it itself: a freeze; the job still says done),
step1-own-failed (only a matrix's first game is failed that way), ignore-stop (`stop` answers as
Hawthorn's does for a job started from the command line, status "none", and the job goes on; the
call is noted in DIR\\cli\\stop-calls.txt).
"""

import ctypes
import json
import math
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone

ROUTE = "virage-reference"
GAME_TITLE = "Grand Theft Auto VI"
PARTS = [
    ("island-road", 60, (-6322.322, -6898.066, 17.42)),
    ("downtown", 60, (-765.245, -810.482, 15.82)),
    ("coast", 60, (2183.743, 1087.094, 14.36)),
    ("port-road", 51, (-6638.154, 4243.032, 35.35)),
    ("house", 46, (-2351.807, -5524.023, 7.664)),
    ("fast-drive", 172, (-2054.644, -5476.835, 16.679)),
]
# The route's end points of the straight-line zones (route virage-reference, BENCHMARK_P<n>_FLIGHT_END).
LINE_ENDS = {1: (-6031.066, -6969.968, 17.01), 2: (-710.06, -515.601, 15.82), 3: (2108.629, 796.65, 14.36),
             4: (-6567.779, 4000.799, 22.43)}
REASON_EXIT = {"engine_running": 4, "window_busy": 4, "prep_running": 4, "pc_busy": 4,
               "player_busy_fullscreen": 4, "consent_refused": 7, "consent_timeout": 7, "not_found": 3}
# The game's own settings that a base lists when nothing changes them (dry runs on this PC).
GAME_BASE = {"upscaler": "dlss", "upscaler_mode": "quality", "upscaler_sharpening": "0.1", "frame_generation": "off",
             "frame_generator": "dlss", "reflex": "boost", "texture_detail": "full", "draw_distance": "100%",
             "crowd_density": "100%", "traffic_density": "100%", "scaling_mode": "1/1"}
# The title's own start values on Series X of the keys this stand-in may put in (rbench.gamesettings.SERIES_X).
TITLE_OWN = {"resolution": "3840x2160", "frame_rate": "30", "scaling_mode": "1/1", "gamma": "15",
             "decoration_resolution_shift": "0", "grass_lod": "1", "shadow_alpha_tinted_shadows": "on",
             "vehicle_hd_count": "2", "manual_mip_bias": "0"}
PROFILE_CONTAINER = ("saves", "0009000000000001", "00000000-0000-0000-0000-00007952987a",
                     "SettingsProfileSettings~0123456789abcdef", "v1")
PROFILE_BASE = {"resolution": "3840x2160", "frame_rate": "60", "upscaler": "dlss", "upscaler_mode": "quality",
                "upscaler_sharpening": "off", "frame_generation": "off", "frame_generator": "dlss", "reflex": "off",
                "texture_detail": "full", "draw_distance": "100%", "crowd_density": "100%",
                "traffic_density": "100%", "scaling_mode": "1/1"}
USAGE_LINE = "hawthorn-cli <command> --help [--lang en|fr]"


class Stopped(Exception):
    pass


class EngineEnded(Stopped):
    """The engine's process ended during the game (its window was closed, or it was ended)."""


ENGINE_LIFE_S = 120.0
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def qpc():
    if os.name != "nt":
        return time.perf_counter_ns() // 100
    value = ctypes.c_int64()
    ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(value))
    return value.value


def qpc_hz():
    if os.name != "nt":
        return 10000000
    value = ctypes.c_int64()
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(value))
    return value.value


def emit(obj):
    sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def utc_text(fmt="%Y-%m-%dT%H:%M:%SZ"):
    return datetime.now(timezone.utc).strftime(fmt)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(obj, handle, separators=(",", ":"))


def append_line(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(text + "\n")


# ---------------------------------------------------------------- figures, by Hawthorn's definitions

def nearest_rank(ordered, share):
    return ordered[max(0, min(len(ordered) - 1, math.ceil(share * len(ordered)) - 1))]


def plain_sum(values):
    total = 0.0
    for value in values:
        total += value
    return total


def figures(frametimes, rows, window_ticks, hz):
    ordered = sorted(frametimes)
    count = len(ordered)
    out = {"samples": count, "fps_mean": None, "frametime_p50_ms": None, "frametime_p95_ms": None,
           "frametime_p99_ms": None, "displayed_fps": None, "generated_fps": 0.0, "frames_over_100ms": 0,
           "worst_frame_ms": None, "low_1pct_fps": None, "low_0_1pct_fps": None, "frametime_p99_9_ms": None}
    if window_ticks:
        out["displayed_fps"] = rows / (window_ticks / hz)
    if not count:
        return out
    slow_1 = math.ceil(count * 0.01)
    slow_01 = math.ceil(count * 0.001)
    out.update({
        "fps_mean": 1000.0 * count / plain_sum(ordered),
        "frametime_p50_ms": nearest_rank(ordered, 0.5), "frametime_p95_ms": nearest_rank(ordered, 0.95),
        "frametime_p99_ms": nearest_rank(ordered, 0.99), "frametime_p99_9_ms": nearest_rank(ordered, 0.999),
        "frames_over_100ms": sum(1 for value in ordered if value > 100.0), "worst_frame_ms": ordered[-1],
        "low_1pct_fps": 1000.0 / (plain_sum(ordered[count - slow_1:]) / slow_1),
        "low_0_1pct_fps": 1000.0 * slow_01 / plain_sum(ordered[count - slow_01:]),
    })
    return out


def short_figures(zone, part, full):
    def two(value):
        return None if value is None else round(value, 2)

    out = {"fps": two(full["fps_mean"]), "low1": two(full["low_1pct_fps"]), "p50": two(full["frametime_p50_ms"]),
           "p95": two(full["frametime_p95_ms"]), "p99": two(full["frametime_p99_ms"]),
           "over100": full["frames_over_100ms"], "worst": two(full["worst_frame_ms"]),
           "samples": full["samples"], "displayed": None}
    if zone is not None:
        out = dict({"zone": zone, "part": part}, **out)
    return out


# ---------------------------------------------------------------- one simulated game

class Game:
    def __init__(self, options, folder, zones, warm, settings, mode):
        self.options = options
        self.folder = folder
        self.zones = zones
        self.settings = settings
        self.mode = mode
        self.hz = qpc_hz()
        self.speed = options["speed"]
        self.passes = [{"zone": zone, "warmup": True, "round": 1} for zone in zones] if warm else []
        self.passes += [{"zone": zone, "warmup": False, "round": 1} for zone in zones]
        self.windows = []
        self.base = None
        self.start_qpc = None
        self.end_qpc = None
        self.finished = 0
        self.status = "failed"
        self.failure = None
        self.origin = {}
        self.engine = None

    def nap(self, nominal_seconds):
        end = time.monotonic() + nominal_seconds / self.speed
        while True:
            if self.mode != "hang-hard" and os.path.exists(self.options["stop_flag"]):
                raise Stopped()
            if self.engine is not None and self.engine.poll() is not None:
                raise EngineEnded()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.02, left))

    def mark(self, event, name, position, hour=-1, flying=False):
        line = {"event": event, "name": name, "qpc_ticks": qpc(), "qpc_hz": self.hz,
                "position": [round(value, 4) for value in position], "yaw_deg": 0.0, "hour": hour}
        if flying:
            line["population"] = {"pedestrians": 7, "vehicles": 3, "radius_m": 40}
            line["weather_hash"] = 1475689573
        append_line(os.path.join(self.folder, "scenario.jsonl"), json.dumps(line, separators=(",", ":")))
        return line["qpc_ticks"]

    def prepare(self):
        os.makedirs(os.path.join(self.folder, "shvi"), exist_ok=True)
        write_json(os.path.join(self.folder, "bench-plan.json"), {
            "format": "hawthorn-virage-plan", "version": 1, "rounds": 1, "passes": self.passes,
            "route": {"name": ROUTE, "track": ROUTE, "virage_commit": "0" * 40, "track_sha256": "0" * 64,
                      "parts": [{"part": name, "seconds": seconds, "start": "%s %s %s" % start, "motion": "camera"}
                                for name, seconds, start in PARTS]}})
        write_json(os.path.join(self.folder, "bench-settings.json"), self.settings)
        write_json(os.path.join(self.folder, "graphics.json"), {
            "format": "hawthorn-graphics", "version": 1, "upscaler": self.settings["upscaler"],
            "dlss_mode": self.settings["upscaler_mode"] or "quality",
            "frame_generation": self.settings["frame_generation"], "frame_rate_cap": self.settings["frame_rate_cap"],
            "reflex": self.settings["reflex"], "texture_detail": 0, "sharpen": 0, "draw_distance": 100,
            "crowd_density": 100, "traffic_density": 100, "ray_tracing": "console", "ray_tracing_mode": "dxr",
            "title_settings": {"scaling_mode": "1/1", "resolution": self.settings["resolution"]}})
        write_json(os.path.join(self.folder, "cli-marks.json"), {"origin": "cli", "automated": True})
        xml = os.path.join(self.folder, "data", "7952987A", "storage", "settings", "settings.xml")
        append_line(xml, '<?xml version="1.0" encoding="UTF-8"?>\n<settings><graphics><fsrQuality value="0" />'
                    '</graphics><video><resolutionFullscreen>%s'
                    '</resolutionFullscreen></video><advancedGraphics><grassLod>0.8</grassLod></advancedGraphics>'
                    '<videoCardDescription>Xbox Series S</videoCardDescription></settings>' % self.settings["resolution"])
        # The player's settings profile container, copied in by the launcher (synthetic bytes here).
        container = os.path.join(self.folder, "data", "7952987A", *PROFILE_CONTAINER)
        os.makedirs(container, exist_ok=True)
        for name, data in (("0", b"fake profile payload"), ("1", b"fake header"), ("manifest", b"fake manifest")):
            with open(os.path.join(container, name), "wb") as handle:
                handle.write(data)
        write_json(os.path.join(self.folder, "capabilities.json"), {
            "format": "hawthorn-capabilities", "version": 1,
            "title_own": {"console": self.settings["console"], "values": dict(TITLE_OWN)}})
        self.session_log()

    def session_log(self):
        """The engine's stdout as the launcher keeps it: session.log, the earlier one renamed."""
        data = self.options["data"]
        current = os.path.join(data, "session.log")
        if os.path.exists(current):
            os.replace(current, os.path.join(data, "session-previous.log"))
        base = dict(self.base or {})
        put = [(key, value) for key, value in base.items() if key in TITLE_OWN]
        lines = ["console        Xbox Series %s" % ("S" if self.settings["console"] == "series-s" else "X")]
        if base:
            lines.append("settings       %s\\data\\7952987A\\settings.ini: %d of 101 options set: %s" % (
                self.folder, len(base), ", ".join("%s=%s" % pair for pair in base.items())))
        lines.append("settings       the title's first settings apply: %s" % (
            "ours put in: " + ", ".join("%s %s (the title's %s)" % (key, value, TITLE_OWN[key]) for key, value in put)
            if put else "nothing of ours in it"))
        # Hawthorn's engine makes the title's temporal anti-aliasing field 1 where the title asks 2 (its real logs).
        lines.append("%s  INFO hawthorn_hle::settings: settings: title temporal AA requested=2.0 effective=1.0"
                     % utc_text())
        with open(current, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines) + "\n")

    def hook_log(self):
        log = os.path.join(self.folder, "shvi", "shvi.log")

        def line(text):
            now = datetime.now()
            append_line(log, "[%s.%03d] %s" % (now.strftime("%H:%M:%S"), now.microsecond // 1000, text))

        line("ScriptHook VI core, ABI 1.10. Host game_scarlett_master.exe 0.0.0.0 (hosted start)")
        line("overlay: off (shvi\\overlay.off)")
        line("plugin benchmark_flyover.asi: load returned 0")
        line("ready: 1 plugin(s); scripts start after 30 offline ticks")

    def camera_file(self, number, zone):
        """The plugin's camera file: zones 1 to 4 on the route's straight line (the player parked 1.027 m above
        the start, the camera 0.6 m above the line, as in the real runs); zones 5 and 6, whose way-points this
        stand-in does not carry, on a made-up line."""
        _name, seconds, start = PARTS[zone - 1]
        end = LINE_ENDS.get(zone)
        path = os.path.join(self.folder, "p%d-flight-camera.csv" % number)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("seconds,x,y,z,route_error_m,route_yaw_deg,camera_yaw,camera_yaw_error\n")
            for second in range(1, int(seconds) + 1):
                t = second + 0.001
                if end is None:
                    point, yaw = (start[0] + 5.0 * second, start[1], start[2]), 90.0
                else:
                    a = (start[0], start[1], start[2] + 1.027)
                    share = min(t / seconds, 1.0)
                    point = tuple(a[i] + (end[i] - a[i]) * share for i in range(3))
                    point = (point[0], point[1], point[2] + 0.6)
                    yaw = math.degrees(math.atan2(-(end[0] - a[0]), end[1] - a[1]))
                handle.write("%.3f,%.4f,%.4f,%.4f,0.00,%.2f,%.2f,0.00\n" % (t, point[0], point[1], point[2], yaw, yaw))

    def start_engine(self):
        """--fake-engine: start the stand-in engine and wait until its window exists."""
        if not self.options.get("engine"):
            return
        paths = engine_paths(self.options)
        os.makedirs(paths["folder"], exist_ok=True)
        for key in ("ready", "quit", "exit"):
            if os.path.exists(paths[key]):
                os.remove(paths[key])
        # -I: this file lives in the rbench package; its folder must not shadow the standard library's modules.
        command = [self.options["engine"], "-I", "-B", os.path.abspath(__file__), "--fake-data", self.options["data"],
                   "--fake-engine-close", self.options["engine_close"],
                   "--fake-engine-life", str(self.options["engine_life"]), "engine"]
        self.engine = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        end = time.monotonic() + 30.0
        while not os.path.exists(paths["ready"]):
            if self.engine.poll() is not None or time.monotonic() > end:
                raise RuntimeError("the engine did not start (exit code %s)" % self.engine.poll())
            time.sleep(0.02)

    def end_engine(self):
        """Ask the engine to quit (the launcher's quit event) and wait a little for it."""
        if self.engine is None or self.engine.poll() is not None:
            return
        with open(engine_paths(self.options)["quit"], "w", encoding="utf-8") as handle:
            handle.write("quit\n")
        try:
            self.engine.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass

    def fly(self):
        """Play the game's time line. Returns normally at the end, raises Stopped when stopped."""
        self.start_engine()
        self.start_qpc = qpc()
        engine_log = os.path.join(self.options["data"], "engine.log")
        append_line(engine_log, "%s  INFO scripted keys (HAWTHORN_KEYS, HAWTHORN_KEYS_FILE) keys=1 file=Some(\"%s\")"
                    % (utc_text(), os.path.join(self.folder, "flight-input.txt").replace("\\", "\\\\")))
        append_line(engine_log, "%s  INFO applied: output=- render=%s upscaler=%s mode=%s rt=dxr frame_cap=%s "
                    "fg=%s console=%s" % (utc_text(), "2560x1440" if self.settings["upscaler"] == "dlss" else "-",
                                          self.settings["upscaler"], self.settings["upscaler_mode"] or "-",
                                          self.settings["frame_rate_cap"] or "unlocked",
                                          self.settings["frame_generation"], self.settings["console"]))
        emit({"event": "progress", "stage": "loading"})
        self.nap(5.0)
        self.hook_log()
        self.nap(55.0)
        spawn = (-2915.1633, -6491.8013, 4.321)
        self.mark("anchor", "player", spawn, 12, True)
        limit = None
        if self.mode.startswith(("stop-after:", "fail-after:")):
            limit = int(self.mode.partition(":")[2])
        for number, entry in enumerate(self.passes, 1):
            if limit is not None and self.finished >= limit:
                if self.mode.startswith("stop-after:"):
                    raise Stopped()
                raise RuntimeError("crashed")
            zone = entry["zone"]
            name, seconds, start = PARTS[zone - 1]
            emit({"event": "progress", "stage": "warmup" if entry["warmup"] else "flight", "pass": number,
                  "passes": len(self.passes), "zone": zone, "part": name})
            self.mark("pass", str(number), spawn)
            self.mark("setup", "teleport", start)
            self.nap(1.1)
            self.mark("phase", "warmup", start)
            self.nap(14.0)
            begin = self.mark("phase", "flight", start, 12, True)
            checkpoints = []
            for label, hour in (("quarter", 12), ("half", 22), ("three_quarters", 22)):
                self.nap(seconds / 4.0)
                checkpoints.append(self.mark("checkpoint", label, start, hour, True))
            self.nap(seconds / 4.0)
            end = self.mark("finish", "flyover", start, 22, True)
            self.camera_file(number, zone)
            self.windows.append({"pass": number, "zone": zone, "warmup": entry["warmup"], "start": begin,
                                 "end": end, "checkpoints": checkpoints})
            self.finished += 1
            if self.mode == "hang" and self.finished == 1:
                emit({"event": "progress", "stage": "waiting"})
                self.nap(120.0 * self.speed)
            if self.mode == "hang-hard" and self.finished == 1:
                emit({"event": "progress", "stage": "waiting"})
                self.nap(60.0 * self.speed)
                raise RuntimeError("stalled_flight")
            self.nap(0.15)
        self.mark("finish", "session", spawn)
        emit({"event": "progress", "stage": "results"})
        self.nap(17.0)

    def finish(self, status, failure):
        """Write what the launcher writes after the engine has ended."""
        self.status = status
        self.failure = failure
        self.end_qpc = qpc()
        hz = self.hz
        presents = []
        tick = self.start_qpc + int(0.02 * hz)
        step = 0
        while tick < self.end_qpc:
            presents.append(tick)
            tick += int(hz / 30.0 * (1.0 + 0.1 * ((step * 7) % 5 - 2) / 2.0))
            step += 1
        chain = "0000012345678000"
        with open(os.path.join(self.folder, "presents.csv"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write("qpc_ticks,qpc_hz,swap_chain,generated,gpu_busy_ms,cpu_busy_ms,card_wait_unsent_ms,"
                         "card_wait_sent_ms\n")
            for value in presents:
                handle.write("%d,%d,%s,0,30.000,8.000,0.500,0.500\n" % (value, hz, chain))
        zones = []
        pooled = []
        pooled_rows = 0
        pooled_ticks = 0
        first_flight = self.windows[0]["start"] if self.windows else self.start_qpc
        with open(os.path.join(self.folder, "frames.csv"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write("elapsed_seconds,qpc_ticks,qpc_hz,swap_chain,frametime_ms,pass,phase,generated\n")
            for window in self.windows:
                inside = [value for value in presents if window["start"] <= value <= window["end"]]
                times = []
                for index, value in enumerate(inside):
                    frametime = ""
                    if index:
                        times.append((value - inside[index - 1]) * 1000.0 / hz)
                        frametime = "%.4f" % times[-1]
                    phase = 1 + sum(1 for mark in window["checkpoints"] if mark <= value)
                    handle.write("%.6f,%d,%d,%s,%s,%d,flight_%d,0\n" % (
                        (value - first_flight) / hz, value, hz, chain, frametime, window["pass"], phase))
                if not window["warmup"]:
                    full = figures(times, len(inside), window["end"] - window["start"], hz)
                    zones.append((window["zone"], full))
                    pooled += times
                    pooled_rows += len(inside)
                    pooled_ticks += window["end"] - window["start"]
        summary = figures(pooled, pooled_rows, pooled_ticks, hz) if zones else None
        means = [full["fps_mean"] for _zone, full in zones if full["fps_mean"]]
        write_json(os.path.join(self.folder, "bench-time.json"), {
            "format": "hawthorn-virage-time", "version": 1, "start_qpc_ns": self.start_qpc * 100,
            "load_seconds": 84.0, "pass_seconds": 20.6, "exit_seconds": 12.0, "end_qpc_ns": self.end_qpc * 100})
        write_json(os.path.join(self.folder, "results.json"), {
            "format": "hawthorn-virage-results", "version": 2,
            "frame_source": "engine presents (generated frames left out of frame times)",
            "frame_file": "presents.csv", "track": ROUTE, "route": ROUTE, "track_sha256": "0" * 64,
            "virage_commit": "0" * 40, "launcher": self.settings["launcher"], "status": status,
            "failure": failure, "warmup_pass": any(entry["warmup"] for entry in self.passes), "quiet": True,
            "settings": self.settings,
            "timing": {"duration_seconds": (self.end_qpc - self.start_qpc) / hz},
            "summary": summary, "fps_mean_of_zones": plain_sum(means) / len(means) if means else None,
            "zones": [full for _zone, full in zones],
            "origin": dict({"kind": "cli", "automated": True, "sweep": None, "step": None, "job_id": None,
                            "throwaway": None, "first_after_prep": None}, **self.origin)})
        data = self.options["data"]
        with open(os.path.join(data, "exit-origin.txt"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write("v=1 unix=%d pid=%d phase=before origin=unknown\norigin=other_quit code=0\n"
                         % (int(time.time()), os.getpid()))
        log = os.path.join(data, "launcher.log")
        engine_pid = self.engine.pid if self.engine is not None else os.getpid()
        append_line(log, "%s Session: Asked the engine (process %d) to quit: quit event" % (utc_text(), engine_pid))
        append_line(log, "%s Benchmark run: %s" % (utc_text(), status))
        return zones, summary

    def play(self):
        """Run the whole game. Returns (status, failure text, exit code, zones, summary)."""
        self.prepare()
        append_line(os.path.join(self.options["data"], "launcher.log"),
                    "%s Benchmark run: %s, %d passes" % (utc_text(), mask(self.options, self.folder), len(self.passes)))
        try:
            self.fly()
            status, failure, code = "complete", None, 0
            if self.mode in ("own-failed", "step1-own-failed"):
                status, failure = "failed", {"kind": "freeze", "detail": "the picture froze for 6 s"}
        except EngineEnded:
            status, failure, code = "incomplete", {"kind": "exited", "detail": "the game was closed"}, 5
        except Stopped:
            status, failure, code = "incomplete", {"kind": "stop", "detail": "Run stopped before the end"}, 5
        except RuntimeError as error:
            status, failure, code = "failed", {"kind": str(error), "detail": "exit code 3"}, 1
        finally:
            self.end_engine()
        if self.start_qpc is None:
            self.start_qpc = qpc()
        zones, summary = self.finish(status, failure)
        return status, failure, code, zones, summary


def mask(options, path):
    data = options["data"]
    if os.path.normcase(path).startswith(os.path.normcase(data)):
        return "%HAWTHORN%" + path[len(data):]
    return path


# ---------------------------------------------------------------- commands

def error_line(message, reason=None):
    line = {"event": "error", "message": message}
    if reason:
        line["reason_id"] = reason
    emit(line)


def command_status(options, arguments):
    game = next((arg for arg in arguments if not arg.startswith("--")), None)
    if game not in (None, "1", GAME_TITLE):
        error_line("no such game in the library: %s (see \"list\")" % game, "not_found")
        return 3
    entry = {"number": 1, "title": GAME_TITLE, "console": "series-s", "shaders": "ready", "prepared": 4,
             "pipelines": 48, "complete_left": 0, "prep_incomplete": False, "first_screens": True}
    status = {"event": "status", "schema": 1, "command": "status", "engine_running": False, "engines": 0,
              "window": "closed", "window_state": None, "job": None,
              "agent": {"available": True, "enabled": False}, "games": [entry]}
    for key, value in options["status"].items():
        if key in entry:
            entry[key] = value
        else:
            status[key] = value
    emit(status)
    emit({"event": "result", "schema": 1, "command": "status"})
    return 0


def command_stop(options, _arguments):
    """`stop` as Hawthorn's published source has it: it only asks an agent job to stop and, with none under
    way, answers status "none" ("No agent job under way.") with exit code 0. A benchmark started from the
    command line is never an agent job, so Hawthorn's stop leaves it running: mode ignore-stop. In the other
    modes the stand-in's stop reaches its benchmark (status "requested"), which keeps the tests of the other
    stop paths short."""
    running = os.path.exists(options["bench_pid"])
    if options["mode"] == "ignore-stop" or not running:
        if options["mode"] == "ignore-stop":
            append_line(os.path.join(options["data"], "cli", "stop-calls.txt"), "%s stop" % utc_text())
        emit({"event": "result", "schema": 1, "command": "stop", "status": "none", "job_id": None})
        return 0
    os.makedirs(os.path.dirname(options["stop_flag"]), exist_ok=True)
    with open(options["stop_flag"], "w", encoding="utf-8") as handle:
        handle.write("stop\n")
    emit({"event": "result", "schema": 1, "command": "stop", "status": "requested", "job_id": "stand-in-job"})
    return 0


def parse_bench(arguments):
    parsed = {"game": None, "zones": None, "warm": False, "profile": None, "console": "series-s", "set": [],
              "json": False, "dry_run": False, "matrix": None, "throwaway": "auto", "shots": "default",
              "max-games": None}
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("--zones", "--profile", "--console", "--set", "--matrix", "--throwaway", "--shots",
                        "--max-games"):
            if index + 1 >= len(arguments):
                raise ValueError("%s: a value is missing" % argument)
            value = arguments[index + 1]
            index += 2
            if argument == "--set":
                parsed["set"].append(value)
            else:
                parsed[argument[2:]] = value
        elif argument == "--warm":
            parsed["warm"] = True
            index += 1
        elif argument == "--json":
            parsed["json"] = True
            index += 1
        elif argument == "--dry-run":
            parsed["dry_run"] = True
            index += 1
        elif argument.startswith("--"):
            raise ValueError("%s: unknown option" % argument)
        else:
            if parsed["game"] is not None:
                raise ValueError("bench: one game")
            parsed["game"] = argument
            index += 1
    if parsed["game"] is None:
        raise ValueError("bench: which game?")
    return parsed


def bench_settings(parsed, base):
    """bench-settings.json of a game: the window's "gpu" standard for a plain bench, else the base."""
    settings = {"started_utc": utc_text("%Y-%m-%dT%H:%M:%S.%f0Z"), "launcher": "0.0.0-fake", "engine": "fake00000000",
                "console": parsed["console"], "resolution": "3840x2160", "upscaler": "off", "upscaler_mode": None,
                "frame_generation": "off", "frame_multiplier": None, "ray_tracing": "dxr", "reflex": "off",
                "frame_rate_cap": 0, "pure": False, "save": "bundled", "save_sha256": "0" * 64,
                "warmup_pass": parsed["warm"], "gpu": "Fake GPU", "gpu_driver": "0.0", "shaders": "ready",
                "pipelines_total": 48, "pipelines_prepared": 4, "pipelines_waiting": 44, "route": ROUTE,
                "standard": "gpu"}
    if base is not None:
        settings["standard"] = None
        for key, value in base.items():
            if key == "frame_rate":
                settings["frame_rate_cap"] = 0 if value == "unlocked" else int(value)
            elif key in ("resolution", "upscaler", "upscaler_mode", "frame_generation", "reflex"):
                settings[key] = value
    if settings["upscaler"] == "off":
        settings["upscaler_mode"] = None
    return settings


def matrix_games(parsed, mode, base):
    """The plan's games: [throwaway], reference, the --matrix values, reference."""
    games = []
    if mode == "throwaway" or parsed["throwaway"] == "on":
        games.append({"role": "throwaway", "changes": {}, "combination": 0, "repeat": 1})
    games.append({"role": "reference", "changes": {}, "combination": 0, "repeat": 1})
    combination = 0
    for factor in (parsed["matrix"] or "").split(";"):
        key, _equals, values = factor.partition("=")
        for value in values.split(","):
            if key and value and base.get(key) != value:
                combination += 1
                games.append({"role": "value", "changes": {key: value}, "combination": combination, "repeat": 1})
    games.append({"role": "reference", "changes": {}, "combination": 0, "repeat": 1})
    for index, game in enumerate(games, 1):
        game["index"] = index
    return games


def run_launcher(options, arguments):
    """--fake-engine: the starter's part of a `bench`. The launcher is a process of its own that writes to the
    same output; the starter waits for it and ends with its exit code."""
    command = [sys.executable, "-I", "-B", os.path.abspath(__file__)] + options["fake_args"] + \
        ["--fake-role", "launcher", "bench"] + list(arguments)
    sys.stdout.flush()
    finished = os.path.join(options["data"], "cli", "launcher-exit.json")
    if os.path.exists(finished):
        os.remove(finished)
    launcher = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr,
                                creationflags=NO_WINDOW)
    write_json(os.path.join(options["data"], "cli", "launcher.json"), {"pid": launcher.pid})
    return launcher.wait()


def command_bench(options, arguments):
    if options["engine"] and options["role"] != "launcher":
        return run_launcher(options, arguments)
    mode = options["mode"]
    try:
        parsed = parse_bench(arguments)
        if parsed["warm"] and (parsed["set"] or parsed["matrix"]):
            raise ValueError("--warm: bench without --sweep or a matrix only")
        if parsed["dry_run"] and not (parsed["set"] or parsed["matrix"]):
            raise ValueError("--dry-run: a matrix only")
    except ValueError as error:
        print(USAGE_LINE)
        sys.stderr.write("hawthorn: %s\n" % error)
        return 2
    if mode == "usage":
        print(USAGE_LINE)
        sys.stderr.write("hawthorn: bench: which game?\n")
        return 2
    sets = {}
    for item in parsed["set"]:
        key, _equals, value = item.partition("=")
        key = "frame_rate" if key == "frame_rate_cap" else key
        if key in sets:
            error_line("--set %s: given twice" % item.partition("=")[0])
            return 2
        sets[key] = value
    if parsed["game"] not in ("1", GAME_TITLE):
        error_line("no such game in the library: %s (see \"list\")" % parsed["game"], "not_found")
        return 3
    profile_base = None
    if parsed["profile"]:
        profiles = options["profiles"]
        if mode == "no-profile" or (profiles is not None and parsed["profile"] not in profiles):
            error_line("no such profile: %s" % parsed["profile"], "not_found")
            return 2
        profile_base = dict(PROFILE_BASE if profiles is None else profiles[parsed["profile"]])
    try:
        zones = list(range(1, len(PARTS) + 1)) if parsed["zones"] in (None, "all") else \
            sorted({int(part) for part in parsed["zones"].split(",")})
    except ValueError:
        zones = [0]
    if not zones or zones[0] < 1 or zones[-1] > len(PARTS):
        error_line("--zones: the route %s has %d zones" % (ROUTE, len(PARTS)))
        return 2
    matrix = bool(sets) or bool(parsed["matrix"])
    base = None
    if matrix:
        base = dict(GAME_BASE if profile_base is None else profile_base)
        base.update(sets)
    elif profile_base is not None:
        base = profile_base
    games = matrix_games(parsed, mode, base) if matrix else []
    if matrix:
        emit({"event": "plan", "schema": 1, "command": "bench", "mode": "matrix", "game": GAME_TITLE,
              "console": parsed["console"], "profile": parsed["profile"], "origin": "cli", "strategy": "oat",
              "order": "interleaved", "seed": None, "repeat": 1,
              "throwaway": any(game["role"] == "throwaway" for game in games), "base": base, "games": games,
              "references": sum(1 for game in games if game["role"] == "reference"),
              "combinations": sum(1 for game in games if game["role"] == "value"), "skipped": [],
              "estimated_s": 240 * len(games), "bounds": {"max_games": 24, "max_minutes": 90},
              "dry_run": parsed["dry_run"]})
    if base and base.get("upscaler") == "off" and "upscaler_sharpening" in sets:
        error_line("the base: upscaler_sharpening: applies only while DLSS or FSR upscales (upscaler is off)",
                   "value_not_offered")
        return 6
    if parsed["dry_run"]:
        emit({"event": "result", "schema": 1, "command": "bench", "mode": "matrix", "dry_run": True,
              "games": len(games), "estimated_s": 240 * len(games)})
        return 0
    if mode.startswith("error:"):
        reason = mode.partition(":")[2]
        error_line("the benchmark cannot run here (%s)" % reason, reason)
        return REASON_EXIT.get(reason, 6)

    emit({"event": "start", "schema": 1, "command": "bench", "game": GAME_TITLE, "console": parsed["console"],
          "profile": parsed["profile"], "zones": zones, "warmup_pass": parsed["warm"]})
    if mode.startswith("exit:"):
        sys.stderr.write("hawthorn: the game did not start (see launcher.log)\n")
        return int(mode.partition(":")[2])
    benchmarks = os.path.join(options["data"], "benchmarks")
    stamp = utc_text("%Y%m%d-%H%M%S")
    if mode == "no-folder":
        emit({"event": "result", "schema": 1, "command": "bench", "mode": "run", "game": GAME_TITLE,
              "console": parsed["console"], "profile": parsed["profile"], "status": "complete", "failure": None,
              "failure_cause": None, "folder": "%HAWTHORN%\\benchmarks\\" + stamp + "-" + "f" * 32,
              "route": ROUTE, "warmup_pass": parsed["warm"], "zones": [], "overall": None})
        return 0

    os.makedirs(os.path.dirname(options["bench_pid"]), exist_ok=True)
    if os.path.exists(options["stop_flag"]):
        os.remove(options["stop_flag"])
    with open(options["bench_pid"], "w", encoding="utf-8") as handle:
        handle.write("%d\n" % os.getpid())
    try:
        if not matrix:
            folder = os.path.join(benchmarks, "%s-%s" % (stamp, uuid.uuid4().hex))
            emit({"event": "started", "folder": None if mode == "hidden-folder" else mask(options, folder),
                  "passes": len(zones) * (2 if parsed["warm"] else 1)})
            game = Game(options, folder, zones, parsed["warm"], bench_settings(parsed, base), mode)
            game.base = base
            status, failure, code, zone_figures, summary = game.play()
            emit({"event": "result", "schema": 1, "command": "bench", "mode": "run", "game": GAME_TITLE,
                  "console": parsed["console"], "profile": parsed["profile"], "status": status,
                  "failure": failure["kind"] if failure else None,
                  "failure_cause": failure["detail"] if failure else None,
                  "folder": None if mode == "hidden-folder" else mask(options, folder), "route": ROUTE,
                  "warmup_pass": parsed["warm"],
                  "zones": [short_figures(zone, PARTS[zone - 1][0], full) for zone, full in zone_figures],
                  "overall": short_figures(None, None, summary) if summary else None})
            return code
        job = os.path.join(benchmarks, stamp + "-sweep")
        played = []
        code = 0
        first_reference = True
        for entry in games:
            folder = os.path.join(job, "step-%d" % entry["index"])
            emit({"event": "game", "index": entry["index"], "games": len(games), "role": entry["role"],
                  "changes": entry["changes"], "combination": entry["combination"], "repeat": 1,
                  "folder": mask(options, folder)})
            game_base = dict(base, **entry["changes"])
            if mode == "step1-differs" and entry["role"] == "reference" and first_reference:
                game_base["resolution"] = "2560x1440"
            if entry["role"] == "reference":
                first_reference = False
            game_mode = mode if (entry["index"] == 1 and mode not in ("throwaway", "step1-differs")) \
                or mode == "own-failed" else "complete"
            game = Game(options, folder, zones, False, bench_settings(parsed, game_base), game_mode)
            game.base = game_base
            game.origin = {"sweep": os.path.basename(job), "step": entry["index"],
                           "throwaway": entry["role"] == "throwaway"}
            status, failure, code, zone_figures, summary = game.play()
            played.append({"index": entry["index"], "role": entry["role"], "status": status,
                           "fps": round(summary["fps_mean"], 2) if summary and summary["fps_mean"] else None})
            write_json(os.path.join(job, "matrix.json"), {"format": "hawthorn-cli-matrix", "version": 1,
                                                           "base": base, "games": played})
            if code:
                break
        references = [game for game in played if game["role"] == "reference"]
        emit({"event": "result", "schema": 1, "command": "bench", "mode": "matrix", "game": GAME_TITLE,
              "console": parsed["console"], "profile": parsed["profile"], "origin": "cli", "automated": True,
              "job_id": None, "id": "sweep:" + os.path.basename(job), "folder": mask(options, job),
              "status": {0: "done", 5: "interrupted"}.get(code, "failed"), "reason": None,
              "games_played": len(played),
              "reference": {"runs": len(references),
                            "complete": sum(1 for game in references if game["status"] == "complete")},
              "drift": None, "comparable": True, "values": [], "possibly_placebo": None})
        return code
    finally:
        for path in (options["bench_pid"], options["stop_flag"]):
            if os.path.exists(path):
                os.remove(path)


# ---------------------------------------------------------------- the stand-in engine

WM_DESTROY, WM_CLOSE, WM_KEYDOWN, WM_KEYUP, WM_SYSCOMMAND, WM_TIMER = 0x0002, 0x0010, 0x0100, 0x0101, 0x0112, 0x0113
SC_CLOSE = 0xF060


def engine_paths(options):
    folder = os.path.join(options["data"], "engine")
    return {"folder": folder, "ready": os.path.join(folder, "ready.json"),
            "messages": os.path.join(folder, "messages.jsonl"), "quit": os.path.join(folder, "quit.flag"),
            "exit": os.path.join(folder, "exit.json")}


def command_engine(options, _arguments):
    """The stand-in engine: one visible top-level window, off screen and never activated, until it is closed
    (see the module text). Writes ready.json (pid, hwnd) once the window exists and exit.json at the end."""
    if os.name != "nt":
        sys.stderr.write("fake hawthorn-cli: engine: Windows only\n")
        return 2
    from ctypes import wintypes
    paths = engine_paths(options)
    os.makedirs(paths["folder"], exist_ok=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    lresult = ctypes.c_ssize_t
    procedure_type = ctypes.WINFUNCTYPE(lresult, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", procedure_type), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = lresult
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WindowClass)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = lresult
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

    ignore_close = options["engine_close"] == "ignore"
    deadline = time.monotonic() + options["engine_life"]
    state = {"how": None}

    def note(kind, **fields):
        line = dict({"utc": utc_text("%Y-%m-%dT%H:%M:%S.%fZ"), "message": kind}, **fields)
        append_line(paths["messages"], json.dumps(line, separators=(",", ":")))

    def end(hwnd, how):
        state["how"] = state["how"] or how
        user32.DestroyWindow(hwnd)

    def procedure(hwnd, message, wparam, lparam):
        if message in (WM_KEYDOWN, WM_KEYUP):
            # Escape (0x1B) and every other key: noted, and nothing happens.
            note("keydown" if message == WM_KEYDOWN else "keyup", key=int(wparam))
            return 0
        if message == WM_SYSCOMMAND:
            command = int(wparam) & 0xFFF0
            note("syscommand", command=command)
            if command == SC_CLOSE and ignore_close:
                return 0
        elif message == WM_CLOSE:
            note("close")
            if not ignore_close:
                end(hwnd, "window closed")
            return 0
        elif message == WM_TIMER:
            if os.path.exists(paths["quit"]):
                end(hwnd, "quit event")
            elif time.monotonic() > deadline:
                end(hwnd, "lifetime over")
            return 0
        elif message == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    callback = procedure_type(procedure)
    instance = kernel32.GetModuleHandleW(None)
    window_class = WindowClass(lpfnWndProc=callback, hInstance=instance, lpszClassName="RbenchStandInEngine")
    if not user32.RegisterClassW(ctypes.byref(window_class)):
        sys.stderr.write("fake engine: RegisterClassW failed (%d)\n" % ctypes.get_last_error())
        return 1
    # WS_CAPTION | WS_SYSMENU like a game's window; WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE: no taskbar button, never
    # activated; far off screen, shown without activation (SW_SHOWNOACTIVATE), so that nobody sees or uses it.
    hwnd = user32.CreateWindowExW(0x00000080 | 0x08000000, "RbenchStandInEngine", "rbench stand-in engine",
                                  0x00C00000 | 0x00080000, -32000, -32000, 160, 90, None, None, instance, None)
    if not hwnd:
        sys.stderr.write("fake engine: CreateWindowExW failed (%d)\n" % ctypes.get_last_error())
        return 1
    user32.ShowWindow(hwnd, 4)
    user32.SetTimer(hwnd, 1, 100, None)
    write_json(paths["ready"], {"pid": os.getpid(), "hwnd": hwnd})
    message = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(message))
        user32.DispatchMessageW(ctypes.byref(message))
    write_json(paths["exit"], {"pid": os.getpid(), "how": state["how"] or "window destroyed", "utc": utc_text()})
    return 0


def main(argv):
    options = {"data": None, "speed": 20.0, "mode": "complete", "status": {}, "profiles": None, "engine": None,
               "engine_close": "close", "engine_life": ENGINE_LIFE_S, "role": "starter", "fake_args": []}
    arguments = list(argv)
    while arguments and arguments[0].startswith("--fake-"):
        name = arguments.pop(0)
        if not arguments:
            sys.stderr.write("fake hawthorn-cli: %s needs a value\n" % name)
            return 2
        value = arguments.pop(0)
        if name != "--fake-role":
            options["fake_args"] += [name, value]
        if name == "--fake-data":
            options["data"] = os.path.normpath(value)
        elif name == "--fake-speed":
            options["speed"] = max(0.01, float(value))
        elif name == "--fake-mode":
            options["mode"] = value
        elif name == "--fake-status":
            options["status"] = json.loads(value)
        elif name == "--fake-profiles":
            options["profiles"] = json.loads(value)
        elif name == "--fake-engine":
            options["engine"] = os.path.normpath(value)
        elif name == "--fake-engine-close":
            if value not in ("close", "ignore"):
                sys.stderr.write("fake hawthorn-cli: --fake-engine-close is close or ignore\n")
                return 2
            options["engine_close"] = value
        elif name == "--fake-engine-life":
            options["engine_life"] = max(1.0, float(value))
        elif name == "--fake-role":
            options["role"] = value
        else:
            sys.stderr.write("fake hawthorn-cli: unknown option %s\n" % name)
            return 2
    if not options["data"]:
        sys.stderr.write("fake hawthorn-cli: --fake-data DIR is required\n")
        return 2
    options["stop_flag"] = os.path.join(options["data"], "cli", "stop.flag")
    options["bench_pid"] = os.path.join(options["data"], "cli", "bench.pid")
    if not arguments:
        print(USAGE_LINE)
        return 2
    command, rest = arguments[0], arguments[1:]
    if command == "status":
        return command_status(options, rest)
    if command == "stop":
        return command_stop(options, rest)
    if command == "bench" and options["role"] == "launcher":
        code = None
        try:
            code = command_bench(options, rest)
            return code
        finally:
            # Only a launcher that ends by itself writes this: one that was ended by force leaves none.
            write_json(os.path.join(options["data"], "cli", "launcher-exit.json"),
                       {"pid": os.getpid(), "code": code, "by_itself": True, "utc": utc_text()})
    if command == "bench":
        return command_bench(options, rest)
    if command == "engine":
        return command_engine(options, rest)
    print(USAGE_LINE)
    sys.stderr.write("hawthorn: %s: not a command of this stand-in\n" % command)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
