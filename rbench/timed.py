# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""A timed run: record a game that is already running, for a fixed number of seconds, while the user plays.

rbench starts nothing and puts nothing into the game here: no hook, plugin, settings file or save. The user starts
any runner the way they always do, picks its window in rbench, names the scene they are going to play and presses
Start. rbench then

1. starts the frame capture for that program (the same capture as a route run: capture.open),
2. counts down (time to go back to the game), sounds a tone and marks the start,
3. records `seconds` (60 by default) while the user plays, watching that the game keeps running and stays in front,
4. marks the end, sounds a tone, stops the capture, and analyses, checks and reports the run as any other run.

The run folder is an ordinary one (runs\<UTC stamp>-<runner>-timed) with `"mode": "timed"` in run.json. The marks are
written to scenario.jsonl in the flight plugin's own form (one pass, zone 1, named after the scene), so analyse.py
cuts the capture exactly as it cuts a flight: nothing in the statistics is special to a timed run.

What a timed run is and is not: it works with every runner and needs no hook pack and no route; the scene is played
by hand, so two timed runs repeat each other less well than two flights, and the game's settings are whatever the
user set (nothing checks them). The report says so, and a comparison ranks timed runs only with timed runs of the
same scene and length (their route key, report.comparability_key).

Fake mode ("fake": true): no game; the stand-in program FAKE_EXE "runs" as this process, the capture is synthetic
and every wait is RBENCH_FAKE_SPEED times shorter.
"""
import hashlib
import json
import os
import re
import time

from . import (__version__, config, display, gamelog, hosts, lab, lock, logcheck, memory, runners, runone, stats,
               winutil)
from .events import Progress

MODE = "timed"
PRESET_NAME = "as-played"
ROUTE_NAME = "timed"
FINGERPRINT_SCHEMA = "rbench-timed-1"
DEFAULT_SECONDS = 60
DEFAULT_COUNTDOWN_S = 10
SECONDS_RANGE = (10, 600)
COUNTDOWN_RANGE = (3, 60)
SCENE_MAX_CHARS = 60
# Suggestions for the scene's name; the user may type another. The name is the scene's identity in a comparison.
SCENES = ("Driving through the city", "Walking in the city", "Open country", "Night or rain", "Indoors")
FAKE_EXE = "rbench-fake-game.exe"
# After the end mark the capture runs on for this long, so that its last row is newer than the mark.
TAIL_S = 1.0
# The first seconds of a recording are not looked at for "the game in front": the player is still clicking back in.
FRONT_GRACE_S = 3.0
FRONT_MISSES_KEPT = 60
TAIL_MIN_S = 0.3
POLL_S = 0.25
# Programs with a window that are never the game: the shell's own, and rbench's.
NOT_A_GAME = frozenset((
    "explorer.exe", "applicationframehost.exe", "textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe",
    "startmenuexperiencehost.exe", "systemsettings.exe", "dwm.exe", "lockapp.exe", "taskmgr.exe", "ctfmon.exe",
    "msedgewebview2.exe", "rbench.exe", "rbench-cli.exe", "rbench-capture.exe",
))
# Everyday programs that are seldom what a timed run should record: still offered, but after everything else.
DESKTOP_APPS = frozenset((
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "claude.exe", "code.exe", "notepad.exe",
    "windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe", "conhost.exe", "discord.exe", "slack.exe",
    "teams.exe", "ms-teams.exe", "spotify.exe", "steam.exe", "steamwebhelper.exe", "obs64.exe", "outlook.exe",
))
TARGETS_LIMIT = 40
EXE_NAME = re.compile(r"^[A-Za-z0-9._-]{1,120}\.exe$", re.IGNORECASE)


class TimedRefused(Exception):
    """A timed run cannot start now (wrong arguments, the program is not running, a run or a job is live)."""

    def __init__(self, text, code="refused"):
        Exception.__init__(self, text)
        self.code = code


# ---------------------------------------------------------------- arguments

def _whole(value, name, limits):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value:
        raise TimedRefused("%s must be a whole number of seconds" % name, "invalid")
    value = int(value)
    if not limits[0] <= value <= limits[1]:
        raise TimedRefused("%s must be between %d and %d seconds, not %d" % (name, limits[0], limits[1], value),
                           "invalid")
    return value


def clean_scene(scene):
    """The scene's name as it is recorded: one line, outer blanks removed, inner runs of blanks made one."""
    if scene is None:
        scene = ""
    if not isinstance(scene, str):
        raise TimedRefused("the scene's name must be text", "invalid")
    scene = " ".join(scene.split())
    if not scene:
        raise TimedRefused("name the scene you are going to play (for example %r): it is what makes two timed runs "
                           "the same test" % SCENES[0], "invalid")
    if len(scene) > SCENE_MAX_CHARS or any(ord(char) < 32 or ord(char) == 127 for char in scene):
        raise TimedRefused("the scene's name must be at most %d printable characters" % SCENE_MAX_CHARS, "invalid")
    return scene


def fingerprint(scene, seconds, standard=None):
    """What makes two timed runs the same test: the scene's name (letter case ignored), the seconds, and the
    testing standard the player said they kept (None: none named)."""
    text = "%s\n%s\n%d\n" % (FINGERPRINT_SCHEMA, scene.casefold(), seconds)
    if standard:
        text += "standard %s\n" % standard
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def runner_name(exe_name):
    """The runner id of a program: its file name without .exe, in lower case, other characters made a hyphen."""
    stem = os.path.splitext(os.path.basename(exe_name))[0].lower()
    name = re.sub(r"[^a-z0-9_-]+", "-", stem).strip("-")[:32].strip("-") or "program"
    return name


# ---------------------------------------------------------------- the program to record

def _runner_programs(cfg):
    """The file names, in lower case, of the programs rbench knows as runners: those of its library, and the names
    a flight looks for on the PC before it starts."""
    names = set(runners.FOREIGN_PROCESSES)
    try:
        names.update(definition.exe_name.lower() for definition in runone._all_runners(cfg))
    except Exception:                                   # a damaged library must not take the list away
        pass
    return names


def targets(cfg):
    """The programs a timed run can record now: [{"pid", "exe", "front", "everyday", "known"}], the runners rbench
    knows first, then by the size of the window. A program is listed when it has a visible window and is not one of
    the shell's or rbench's own. The game that rbench's Play started is rbench's child and still a game: it is
    listed, and first."""
    if (cfg or {}).get("fake"):
        return [{"pid": os.getpid(), "exe": FAKE_EXE, "front": True, "everyday": False, "known": True}]
    areas = winutil.window_processes()
    front = winutil.foreground_pid()
    own = {os.getpid(), os.getppid()}
    played = (_play_of_ours(cfg) or {}).get("runner_pid")
    known = _runner_programs(cfg)
    found = []
    for process in winutil.list_processes():
        pid, name = process["pid"], process["name"]
        if pid not in areas or pid in own or (process.get("ppid") == os.getpid() and pid != played):
            continue
        if name.lower() in NOT_A_GAME or not EXE_NAME.match(name):
            continue
        found.append({"pid": pid, "exe": name, "front": pid == front, "area": areas[pid],
                      "known": pid == played or name.lower() in known})
    found.sort(key=lambda item: (item["pid"] != played, not item["known"], item["exe"].lower() in DESKTOP_APPS,
                                 -item["area"], item["exe"].lower(), item["pid"]))
    # "known": a runner, the only kind of program the page picks without being asked: a tool of the PC's maker has a
    # large window too. "everyday": a browser, a chat or a terminal, at the end of the list.
    return [{"pid": item["pid"], "exe": item["exe"], "front": item["front"],
             "everyday": item["exe"].lower() in DESKTOP_APPS, "known": item["known"]}
            for item in found[:TARGETS_LIMIT]]


def resolve_target(cfg, process=None, pid=None):
    """{"pid", "exe"} of the program to record: the one of `targets` with this pid, or the largest window of the
    program named `process`. Raises TimedRefused when it is not running with a window."""
    if process is not None and (not isinstance(process, str) or not EXE_NAME.match(process)):
        raise TimedRefused("the program must be named by its file name, such as game.exe (letters, digits, dot, "
                           "hyphen, underscore), not %r" % (process,), "invalid")
    if pid is not None and (isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0):
        raise TimedRefused("pid must be a process id", "invalid")
    if process is None and pid is None:
        raise TimedRefused("name the program to record (process) or give its process id (pid)", "invalid")
    listed = targets(cfg)
    for item in listed:
        if pid is not None and item["pid"] != pid:
            continue
        if process is not None and item["exe"].lower() != process.lower():
            continue
        return {"pid": item["pid"], "exe": item["exe"]}
    what = process if process is not None else "process %d" % pid
    raise TimedRefused("%s is not running with a window: start the game first, then start the timed run" % what,
                       "not_found")


# ---------------------------------------------------------------- how smooth a recording was

# A stutter: a frame more than STUTTER_FACTOR times as long as the recording's median frame, and longer than it by
# more than STUTTER_MIN_MS (so that a fast game's small wobble is none). The rule is stats.py's, the same one a
# flight's zones are counted by: the two names stay here for those who read them here.
STUTTER_FACTOR = stats.STUTTER_FACTOR
STUTTER_MIN_MS = stats.STUTTER_MIN_MS
FRAME_BUDGET_60_MS = 1000.0 / 60.0
SMOOTHNESS_LIMITS_MS = (("over_16_67ms", FRAME_BUDGET_60_MS), ("over_33_3ms", 100.0 / 3.0), ("over_50ms", 50.0),
                        ("over_100ms", 100.0))


def smoothness(times_ms):
    """How smooth a list of frame times was: {"frames", "median_ms", "over_16_67ms", "over_33_3ms", "over_50ms",
    "over_100ms" (frames longer than that), "over_60fps_budget_pct" (the share of the recording's time spent in
    the part of frames beyond 16.67 ms), "stutters" (see STUTTER_FACTOR), "longest_ms"}; None when empty."""
    count = len(times_ms)
    if not count:
        return None
    rule = stats.stutter_figures(times_ms)
    total = sum(times_ms)
    found = {"frames": count, "median_ms": round(rule["median_ms"], 3), "longest_ms": round(max(times_ms), 3)}
    for key, limit in SMOOTHNESS_LIMITS_MS:
        found[key] = sum(1 for value in times_ms if value > limit)
    beyond = sum(value - FRAME_BUDGET_60_MS for value in times_ms if value > FRAME_BUDGET_60_MS)
    found["over_60fps_budget_pct"] = round(100.0 * beyond / total, 2) if total > 0 else 0.0
    found["stutters"] = rule["stutters"]
    return found


def recording_extras(run_dir, run):
    """What the run page adds for a timed run: {"smoothness" (smoothness of the measured frames, or None),
    "memory" (run.json timed.memory, or None), "stutter_rule", "problem"}. Never raises."""
    timed_block = run.get("timed") if isinstance(run, dict) and isinstance(run.get("timed"), dict) else {}
    rule = ("a stutter is a frame more than %g times as long as the recording's median frame and more than %g ms "
            "longer than it" % (STUTTER_FACTOR, STUTTER_MIN_MS))
    try:
        rows, problem = lab.measured_frames(run_dir, run)
        figures = smoothness([value for _at, value in rows])
    except Exception as error:
        figures, problem = None, "%s: %s" % (type(error).__name__, error)
    return {"smoothness": figures, "memory": timed_block.get("memory"), "stutter_rule": rule, "problem": problem}


# ---------------------------------------------------------------- the marks

class _Marks:
    """scenario.jsonl of a timed run: the flight plugin's events for one pass, written by rbench itself."""

    def __init__(self, run_dir):
        self.path = os.path.join(run_dir, "scenario.jsonl")
        self.hz = winutil.qpc_hz()

    def write(self, event, name):
        ticks = winutil.qpc()
        with open(self.path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"event": event, "name": name, "qpc_ticks": ticks, "qpc_hz": self.hz,
                                     "source": "rbench-timed"}, separators=(",", ":")) + "\n")
        return ticks


TONE_MS = 250


def tone_wave(frequency, milliseconds=TONE_MS, rate=22050):
    """A short tone as the bytes of a WAV file (16-bit mono, faded in and out so that it does not click)."""
    import array
    import io
    import math
    import wave
    count = int(rate * milliseconds / 1000.0)
    fade = max(1, int(rate * 0.01))
    samples = array.array("h")
    for index in range(count):
        level = min(1.0, index / float(fade), (count - 1 - index) / float(fade))
        samples.append(int(12000 * level * math.sin(2.0 * math.pi * frequency * index / rate)))
    if samples.itemsize != 2 or array.array("h", [1]).tobytes() != b"\x01\x00":
        samples.byteswap()                          # WAV is little-endian
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    return out.getvalue()


def _tone(fake, frequency):
    """A short tone the player hears in the game (the countdown is on rbench's window, which is not in front).
    Returns how it was played: "wave" (through the sound device, as any program's sound), "beep" (the system's
    beep, where there is one), "system" (Windows' default sound), "none" when no way worked, None in a fake run.
    Never raises: the run goes on without a tone, and its record says so."""
    if fake:
        return None
    try:
        import winsound
    except Exception:
        return "none"
    for how, play in (("wave", lambda: winsound.PlaySound(tone_wave(frequency), winsound.SND_MEMORY)),
                      ("beep", lambda: winsound.Beep(frequency, TONE_MS)),
                      ("system", lambda: winsound.MessageBeep(winsound.MB_OK))):
        try:
            play()
            return how
        except Exception:                           # that way is not there on this PC: the next one
            continue
    return "none"


class _Stop(Exception):
    def __init__(self, status, code, detail):
        Exception.__init__(self, detail)
        self.status, self.code, self.detail = status, code, detail


class _Watch:
    """What is looked at while waiting: a stop request, the program still running, the program in front."""

    def __init__(self, state, cancel, target, fake):
        self.state, self.cancel, self.target, self.fake = state, cancel, target, fake
        self.polls = self.hits = 0
        self.counting = False
        self.count_from = 0.0           # looks before this moment are not counted (the player is clicking back in)
        self.recording_from = 0.0
        self.misses = []                # seconds into the recording of the looks that found another window in front
        self.memory = memory.Peaks(target["pid"] if target else 0)
        self.next_memory = 0.0

    def look(self):
        if self.cancel is not None and self.cancel.is_set():
            raise _Stop("aborted", "user_abort", "stopped by the user")
        reason = self.state.should_abort()
        if reason:
            raise _Stop("aborted", reason[0], reason[1])
        if self.fake:
            return
        if not winutil.pid_alive(self.target["pid"]):
            raise _Stop("failed", "runner_exited", "%s (process %d) ended before the recording was over"
                        % (self.target["exe"], self.target["pid"]))
        if self.counting:
            now = time.perf_counter()
            if now >= self.count_from:
                self.polls += 1
                if winutil.foreground_pid() == self.target["pid"]:
                    self.hits += 1
                elif len(self.misses) < FRONT_MISSES_KEPT:
                    self.misses.append(round(now - self.recording_from, 1))
            self.look_at_memory()

    def look_at_memory(self):
        """Once a second during the recording: the program's memory, for its peak."""
        now = time.perf_counter()
        if now >= self.next_memory:
            self.next_memory = now + 1.0
            self.memory.look()

    def close(self):
        self.memory.close()

    def wait(self, seconds):
        until = time.perf_counter() + seconds
        while True:
            self.look()
            left = until - time.perf_counter()
            if left <= 0:
                return
            time.sleep(min(POLL_S, left))


# ---------------------------------------------------------------- the run

def run(cfg, process=None, pid=None, scene=None, label="", seconds=None, countdown=DEFAULT_COUNTDOWN_S,
        emit=None, cancel=None, out=None, capture_factory=None, quiet_sample_s=2.0, owner_hwnd=None,
        standard=None, upscaler=None):
    """One timed run. Returns {"run", "run_dir", "status", "verdict", "fps", "exit_code"}; raises TimedRefused when
    nothing was started (wrong arguments, the program is not running, a run or job is live).

    process / pid: the program to record (resolve_target). scene: its name in the results. standard: None, or
    lab.NAME for a run the player says they play to the PortWatch Lab's testing standard, with `upscaler` (one of
    lab.UPSCALERS); the run then records that and is at least lab.MIN_RUN_SECONDS long. emit, out: as
    runone.run. cancel: a threading.Event that stops the run (it ends as aborted). capture_factory(cfg, run_dir,
    process_name): the capture to use instead of the configured one. owner_hwnd: the window an administrator
    prompt for the capture belongs to."""
    log = Progress(out, emit)
    try:
        return _run(log, cfg, process, pid, scene, label, seconds, countdown, cancel, capture_factory,
                    quiet_sample_s, owner_hwnd, standard, upscaler)
    finally:
        log.detach()


def _record(run_id, label, target, scene, seconds, countdown, machine, display_start, exe_sha256, standard):
    name = runner_name(target["exe"])
    stem = os.path.splitext(target["exe"])[0]
    build = {"key": "exe-%s" % exe_sha256[:12] if exe_sha256 else None, "kind": "attached",
             "label": "attached (exe %s)" % exe_sha256[:8] if exe_sha256 else "attached (exe not read)",
             "repo": None, "tag": None, "commit": None, "exe_sha256": exe_sha256, "toolchain": None}
    machine = dict(machine or {})
    machine.setdefault("gpu_vendor", runone.gpu_vendor(machine))
    return {
        "schema": runone.RUN_SCHEMA,
        "tool_version": __version__,
        "id": run_id,
        "mode": MODE,
        "created_utc": winutil.utc_iso(),
        "label": label or "",
        "runner": {"name": name, "display_name": stem, "profile": None, "prefix": None, "generic": None,
                   "exe_name": target["exe"], "integrity": None, "rights_setting": None, "nvprofile": None,
                   "version": None, "source_commit": None, "exe_sha256": exe_sha256, "host_dir": None,
                   "process_id": target["pid"]},
        "build": build,
        "preset": {"name": PRESET_NAME, "sha256": None, "content_sha256": None},
        "route": {"name": ROUTE_NAME, "sha256": None, "fingerprint": fingerprint(scene, seconds, (standard or {}).get("name")), "zones": [1],
                  "warm_lap": False, "scene": scene, "seconds": seconds},
        "timed": {"scene": scene, "seconds": seconds, "countdown_s": countdown, "foreground": None, "tones": None,
                  "memory": None, "standard": standard, "game_log": None,
                  "started_by": "rbench did not start the program: it was already running"},
        "provider": None,
        "input": None,
        "passes": [{"pass": 1, "zone": 1, "name": scene, "seconds": seconds, "measured": True}],
        "qpc_hz": winutil.qpc_hz(),
        "clock_sync": [winutil.clock_pair()],
        "command": [],
        "env": {},
        "vendor": {},
        "hook_pack": {},
        "save": {},
        "machine": machine,
        "job": None,
        "display_state": {"start": display_start, "end": None},
        "timeline_qpc": dict.fromkeys(runone.TIMELINE_KEYS, 0),
        "status": "preparing",
        "failure": None,
        "flags": [],
        "capture": {},
    }


def _play_of_ours(cfg):
    """What the run lock says while a play this rbench started runs (runone.play_once), else None."""
    if not (cfg or {}).get("work_dir"):
        return None
    state, info = lock.lock_state(lock.lock_path(cfg["work_dir"]))
    info = info or {}
    return info if state == "live" and info.get("play") and info.get("pid") == os.getpid() else None


def _game_of_our_play(cfg, target):
    """True when target is the game that rbench's own Play started. It is recorded under the play's lock, which
    lasts as long as the game does; a recording never outlives its game (it then fails with runner_exited)."""
    play = _play_of_ours(cfg)
    return play is not None and (bool(cfg.get("fake")) or play.get("runner_pid") == target["pid"])


def _refuse_if_live(cfg, target):
    if runone._job_in_this_process() is not None:
        raise TimedRefused("a job is running: a timed run waits until it has finished", "busy")
    held = lock.busy(cfg["work_dir"])
    if held is not None:
        raise TimedRefused(lock.words(held["info"], "a %s is live (process %s)" % (
            held["what"], held["info"].get("pid", "?"))) + ": a timed run waits until it has finished", "busy")
    if _play_of_ours(cfg) is not None and not _game_of_our_play(cfg, target):
        raise TimedRefused("rbench's Play is running: pick the game it started, or quit that game first", "busy")


def prepare(cfg, process=None, pid=None, scene=None, label="", seconds=None,
            countdown=DEFAULT_COUNTDOWN_S, standard=None, upscaler=None):
    """What a timed run with these arguments would record: {"target": {"pid", "exe"}, "runner", "scene", "label",
    "seconds", "countdown", "standard" (the record of lab.standard_record, or None)}. Raises TimedRefused (code invalid, not_found, busy or refused) when it cannot start;
    nothing is started or written."""
    scene = clean_scene(scene)
    record = None
    if standard not in (None, ""):
        if standard != lab.NAME:
            raise TimedRefused("the only testing standard known is %r, not %r" % (lab.NAME, standard), "invalid")
        if upscaler not in lab.UPSCALERS:
            raise TimedRefused("for a run to the %s standard, name the upscaler you play with: %s" % (
                lab.TITLE, ", ".join("%s (%s)" % (key, lab.UPSCALERS[key]) for key in sorted(lab.UPSCALERS))),
                "invalid")
        record = lab.standard_record(upscaler)
    elif upscaler not in (None, ""):
        raise TimedRefused("an upscaler is named only with a testing standard", "invalid")
    if seconds is None:
        seconds = lab.DEFAULT_RUN_SECONDS if record else DEFAULT_SECONDS
    seconds = _whole(seconds, "seconds", SECONDS_RANGE)
    if record and seconds < lab.MIN_RUN_SECONDS:
        raise TimedRefused("a run to the %s standard records %d s or more (its log must hold a full minute of "
                           "frames), not %d s" % (lab.TITLE, lab.MIN_RUN_SECONDS, seconds), "invalid")
    countdown = _whole(DEFAULT_COUNTDOWN_S if countdown is None else countdown, "countdown", COUNTDOWN_RANGE)
    label = "" if label is None else label
    if not isinstance(label, str) or len(label) > 200:
        raise TimedRefused("the label must be text of at most 200 characters", "invalid")
    target = resolve_target(cfg, process, pid)
    _refuse_if_live(cfg, target)
    generating, factor = gamelog.generating_now(_play_of_ours(cfg)) if record else (False, None)
    if generating:
        times = " (%gx)" % factor if factor else ""
        raise TimedRefused("the game's log says that frame generation is on%s, and the %s's standard allows none. "
                           "Switch it off in the game's menu and start again; to record it as it is, switch off \"I "
                           "play to the %s's testing standard\"" % (times, lab.TITLE, lab.TITLE), "invalid")
    return {"target": target, "runner": runner_name(target["exe"]), "scene": scene, "label": label.strip(),
            "seconds": seconds, "countdown": countdown, "standard": record}


def _run(log, cfg, process, pid, scene, label, seconds, countdown, cancel, capture_factory, quiet_sample_s,
         owner_hwnd, standard=None, upscaler=None):
    asked = prepare(cfg, process, pid, scene, label, seconds, countdown, standard, upscaler)
    scene, label, seconds, countdown = asked["scene"], asked["label"], asked["seconds"], asked["countdown"]
    target = asked["target"]
    fake = bool(cfg.get("fake"))
    try:
        config.ensure_data_root(cfg)
    except OSError as error:
        raise TimedRefused("the data folder cannot be made: %s" % error)
    speed = runone.fake_speed() if fake else 1.0
    name = runner_name(target["exe"])

    state = runone._Run(cfg, log)
    state.capture_factory = capture_factory
    try:
        # (A lock that was not taken is neither changed nor released below: it stays the play's.)
        if not _game_of_our_play(cfg, target):
            state.lock.acquire({"runner": name, "timed": True, "fake": fake}, notice=log,
                               on_stale=lambda found: runone._finish_stale_run(found, log))
    except lock.LockHeld as error:
        raise TimedRefused(lock.words(error.info, "a run is live: %s" % error), "busy")
    except OSError as error:
        raise TimedRefused("%s cannot be created: %s" % (lock.LOCK_NAME, error))
    state.lock_taken = time.time()
    status, failure = "failed", None
    play = _play_of_ours(cfg)                   # the game is one that rbench's Play started (its log can be read)
    watch = _Watch(state, cancel, target, fake)
    try:
        try:
            runone._clear_stop_request(state)
            run_id, state.run_dir = runone._new_run_dir(cfg, name, MODE)
            log.run = run_id
            log.attach(os.path.join(state.run_dir, "harness.log"))
            exe_sha256 = None
            if not fake:
                image = winutil.process_image(target["pid"])
                try:
                    exe_sha256 = hosts.sha256_file(image) if image else None
                except OSError:
                    exe_sha256 = None
            log.event("run_created", index=1, of=1, runner=name, display_name=os.path.splitext(target["exe"])[0],
                      profile=None, build="exe-%s" % exe_sha256[:12] if exe_sha256 else None,
                      build_label=None, preset=PRESET_NAME, zones=[1], warm=False, dry_run=False, mode=MODE,
                      scene=scene, seconds=seconds, standard=(asked["standard"] or {}).get("name"))
            log("rbench %s: timed run of %s (process %d), scene %r, %d s after a countdown of %d s%s" % (
                __version__, target["exe"], target["pid"], scene, seconds, countdown,
                ", FAKE at speed %g" % speed if fake else ""))
            log("run folder %s" % state.run_dir)
            state.lock.update(run_id=run_id, run_dir=state.run_dir)
            machine = winutil.machine_state(quiet_sample_s)
            # Whether the PC was "quiet" is asked of a run that starts its own runner. Here the game is already
            # running, so the load measured is the game's: it is kept as it was read and not judged.
            machine["quiet"] = None
            machine["quiet_note"] = "not judged: the game was already running"
            state.display_start = runone.display_state_now(cfg, "start")
            log("display: %s" % display.describe(state.display_start))
            state.record = _record(run_id, label, target, scene, seconds, countdown, machine, state.display_start,
                                   exe_sha256, asked["standard"])
            if play is not None:
                state.record["timed"]["started_by"] = "rbench's Play started the program, as a normal game"
            if asked["standard"]:
                log("to the %s standard, as the player says: %s" % (lab.TITLE, asked["standard"]["upscaler_words"]))
            if display.FLAG_NOT_SHOWN in display.run_flags(state.display_start, None):
                log("WARNING %s (flag %s)" % (display.FLAG_WORDS[display.FLAG_NOT_SHOWN], display.FLAG_NOT_SHOWN))
                state.flags.append(display.FLAG_NOT_SHOWN)
            if fake:
                state.record["fake"] = {"speed": speed, "fail": ""}
                state.record["env"] = {"RBENCH_FAKE_SPEED": "%g" % speed}
                state.flags.append("fake")
            state.record["status"] = "prepared"
            state.save()
            watch.look()

            # ---- capture: it runs from before the countdown, so its first row is older than the start mark
            if not fake and owner_hwnd and capture_factory is None:
                try:
                    from . import capture
                    if capture.choose_backend(cfg)[0] == "broker":
                        capture.ensure_broker(owner_hwnd)
                except Exception:                   # the capture's own start says what is wrong, below
                    pass
            winutil.keep_awake(True)
            runone._start_capture(state, target["exe"])
            state.capture.set_process_id(target["pid"])
            state.record["timeline_qpc"]["runner_started"] = state.record["timeline_qpc"]["capture_started"]
            state.record["status"] = "running"
            state.save()

            # ---- countdown, the recording, the tail
            marks = _Marks(state.run_dir)
            state.record["timeline_qpc"]["first_event"] = marks.write("anchor", "timed")
            marks.write("pass", "1")
            marks.write("setup", "spawn")
            marks.write("phase", "warmup")
            log.event("pass", **{"pass": 1, "zone": 1, "name": scene, "phase": "started", "planned_s": seconds,
                                 "flight_s": None, "measured": True})
            log.event("pass", **{"pass": 1, "zone": 1, "name": scene, "phase": "warm-up", "planned_s": seconds,
                                 "flight_s": None, "measured": True, "countdown_s": countdown})
            log("countdown: %d s to go back to the game; a tone marks the start" % countdown)
            for left in range(countdown, 0, -1):
                log("recording starts in %d s" % left)
                watch.wait(1.0 / speed)
            tones = {"start": _tone(fake, 880), "end": None}
            began = marks.write("phase", "flight")
            watch.recording_from = time.perf_counter()
            watch.count_from = watch.recording_from + FRONT_GRACE_S / speed
            watch.counting = True
            if tones["start"] == "none":
                log("WARNING no tone could be played on this PC: watch the clock, the recording has started")
            log("recording: play %r for %d s; a second tone marks the end" % (scene, seconds))
            log.event("pass", **{"pass": 1, "zone": 1, "name": scene, "phase": "flight", "planned_s": seconds,
                                 "flight_s": 0.0, "measured": True})
            started = time.perf_counter()
            quarter = seconds / 4.0 / speed
            for index, checkpoint in enumerate(("quarter", "half", "three_quarters")):
                watch.wait(max(0.0, started + quarter * (index + 1) - time.perf_counter()))
                marks.write("checkpoint", checkpoint)
                log.event("pass", **{"pass": 1, "zone": 1, "name": scene, "phase": checkpoint,
                                     "planned_s": seconds, "flight_s": round(seconds * (index + 1) / 4.0, 1),
                                     "measured": True})
            watch.wait(max(0.0, started + quarter * 4 - time.perf_counter()))
            marks.write("finish", "flyover")
            watch.counting = False
            state.record["timeline_qpc"]["finished"] = marks.write("finish", "session")
            tones["end"] = _tone(fake, 660)
            state.record["timed"]["tones"] = tones
            log("recorded %d s; the capture is being stopped" % seconds)
            log.event("pass", **{"pass": 1, "zone": 1, "name": scene, "phase": "finished", "planned_s": seconds,
                                 "flight_s": float(seconds), "measured": True})
            # (A fake run's waits are shorter, but its synthetic frames come at their own pace: the tail stays
            # long enough for a few of them.)
            watch.wait(max(TAIL_S / speed, TAIL_MIN_S))
            status = "complete"
        except _Stop as stop:
            status, failure = stop.status, {"code": stop.code, "detail": stop.detail}
            log("%s: %s: %s" % ("ABORTED" if stop.status == "aborted" else "FAILED", stop.code, stop.detail))
        except runone._Abort as stop:
            status, failure = "aborted", {"code": stop.code, "detail": stop.detail}
            log("ABORTED: %s: %s" % (stop.code, stop.detail))
        except runone._Failure as error:
            failure = {"code": error.code, "detail": error.detail}
            log("FAILED: %s: %s" % (error.code, error.detail))
            log.event("error", code=error.code, message=error.detail)
        except KeyboardInterrupt:
            status, failure = "aborted", {"code": "user_abort", "detail": "stopped by the user (Ctrl+C)"}
            log("ABORTED: stopped by the user")
        except Exception as error:
            failure = {"code": "harness_error", "detail": "%s: %s" % (type(error).__name__, error)}
            log("FAILED: %s: %s" % (type(error).__name__, error))
            log.event("error", code="harness_error", message=failure["detail"])
        if state.record is None:
            runone._finished_event(log, status, runone.EXIT_CODES.get(status, 1))
            return {"run": None, "run_dir": state.run_dir, "status": status, "verdict": None, "fps": None,
                    "exit_code": runone.EXIT_CODES.get(status, 1), "failure": failure}
        if state.record.get("timed") is not None:
            state.record["timed"]["foreground"] = None if fake else {
                "polls": watch.polls, "hits": watch.hits, "grace_s": FRONT_GRACE_S, "misses_at_s": watch.misses}
            state.record["timed"]["target_alive_at_end"] = True if fake else winutil.pid_alive(target["pid"])
            state.record["timed"]["memory"] = dict(watch.memory.found) if watch.memory.measured and not fake else None
        runone._stop_capture(state)
        if status == "complete" and play is not None:
            _read_game_log(log, state.record, play, began)
        runone._finish_record(state, status, failure)
        state.flags += runone.summarize(state.run_dir, log)
        state.save()
    finally:
        watch.close()
        _cleanup(state)
    # For the Advanced page, behind the last save and the clean-up (the lock is free, the PC no longer kept awake).
    runone._keep_frames_at_the_end(state, status, log)
    figures = runone.result_line(state.run_dir)
    log("timed run %s: %s%s%s" % (state.record["id"], status,
                                 (" (%s: %s)" % (failure["code"], failure["detail"])) if failure else "",
                                 ("; " + figures) if figures else ""))
    log("folder: %s" % state.run_dir)
    code = runone._finished_event(log, status, runone.EXIT_CODES.get(status, 1), state.run_dir)
    return {"run": state.record["id"], "run_dir": state.run_dir, "status": status,
            "verdict": runone.run_verdict(state.run_dir), "fps": runone.fps_mean(state.run_dir),
            "exit_code": code, "failure": failure}


def _read_game_log(log, record, play, began):
    """What the game's own log says of the time of the recording (gamelog.py), into the run's record."""
    found = gamelog.read_facts(play, logcheck.Clock(record), began, record["timeline_qpc"]["finished"])
    record["timed"]["game_log"] = found
    said = (found or {}).get("frame_generation")
    if said is None:
        log("the game's log says nothing about frame generation")
    elif said["state"] == "off":
        log("the game's log: %s" % gamelog.words(said))
    else:
        log("WARNING the game's log: %s; the frame rates of this recording %s not the game's own" % (
            gamelog.words(said), "may be" if said["state"] == "unsure" else "are"))


def _cleanup(state):
    """Always: nothing of ours stays behind (the capture, the awake request, the lock)."""
    try:
        if state.capture is not None and state.capture_started and not state.capture_stopped:
            state.capture.abort()
            state.capture_stopped = True
    except Exception:
        pass
    try:
        winutil.keep_awake(False)
    except Exception:
        pass
    try:
        os.remove(lock.stop_path(state.cfg["work_dir"]))
    except OSError:
        pass
    try:
        state.lock.release()
    except Exception:
        pass
    state.cleanup_done.set()
