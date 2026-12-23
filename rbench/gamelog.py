# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What the game's own log says about a timed run's recording.

A timed run measures from outside: it counts every picture that reaches the screen and cannot see whether the game
drew it or a frame generator made it up from two others. A frame rate with generated pictures in it is about twice
the game's own, and looks just as good. Of a game that rbench's own Play started, rbench has the runner's console
output (runner.log in the play's folder), and there the runners of the family say:

- `frame generation off at the start` or `... by <name> at the start, 1 generated to each frame (2x)`;
- `<name> frame generation: on, 1 generated to each frame of the title (2x)` and `frame generation: off; ...`
  whenever it is switched in the game's menu;
- while it runs, again and again, how many pictures were shown for each one the title drew (`presented_per_real=`,
  `presented_each=`, or presents and pictures shown a second);
- the size the upscaler was made for (`DLSS: feature made render=... output=...`) and the title's output size.

read_facts() turns that into a small block of run.json (timed.game_log), for the time of the recording only; the log
itself is not copied into the run. A game that was started another way has no such log here: nothing is said then, and
"not known" is never taken for "off". Standard library only.
"""
import os
import re
import time

from . import logcheck

HEAD_BYTES = 4 * 1024 * 1024            # the settings and the start-up lines stand at the start
TAIL_BYTES = 32 * 1024 * 1024           # hours of play, at a line a second
GENERATED = 1.05                        # more pictures shown for each one drawn than this: some are generated
RECENT_US = 12 * 1000000                # the lines of a running generator come every ten seconds,
RECENT_STATE_US = 3 * 1000000           # those with the setting in them every second
LINE_CHARS = 200

RX_STATE = re.compile(r"\bfg_state\b.*?\breq_mult=(\d+)\b.*?\bpresented_per_real=(\d+(?:\.\d+)?)")
RX_EACH = re.compile(r"\bframe generation: running\b.*?\bpresented_each=(\d+)")
RX_SHOWN = re.compile(r"\bframe generation: (\d+(?:\.\d+)?) presents a second, (\d+(?:\.\d+)?) pictures shown")
RX_SWITCHED = re.compile(r"\bframe generation(?:: (on|running|generating|off)\b(?! failed)| is (off) for the rest of the run\b)"
                         r"(?:.*?\((\d+)x\))?")
SIZE = re.compile(r"^(\d{3,5}x\d{3,5})\b")


# ---------------------------------------------------------------- reading the log

def read_session(path, start=0, tail=TAIL_BYTES):
    """The log of one play as a logcheck.Log: what was written from byte `start` on (a play that continues in its
    folder writes behind the last one). Of a very long one only the beginning and the end. Raises OSError."""
    with open(path, "rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = start if isinstance(start, int) and 0 <= start <= size else 0
        handle.seek(start)
        if size - start <= HEAD_BYTES + tail:
            raw = handle.read()
        else:
            raw = handle.read(HEAD_BYTES)
            handle.seek(size - tail)
            raw += b"\n" + handle.read()
    return logcheck.parse_log(raw)


def _said(line):
    """What a line says of frame generation: (kind, factor, asked), else None. kind: "start" (the setting the game
    started with), "switched", "measured" (over the time before the line), or "idle" (it is switched on, and at this
    one look it made nothing: that happens to a running generator too, so it is no sign that it was off). factor:
    pictures shown for each one the title drew, 1.0 when it is off, None when the line gives no number. asked: the
    setting, of a line that names it (a generator may pause in a menu)."""
    text = line.text
    if "fg_state" not in text and "frame generation" not in text:
        return None
    match = RX_STATE.search(text)
    if match:
        asked, factor = int(match.group(1)), float(match.group(2))
        return ("idle" if asked > 1 and not _on(factor) else "measured"), factor, asked
    match = RX_EACH.search(text)
    if match:
        factor = float(match.group(1))
        return ("measured", factor, None) if _on(factor) else ("idle", 1.0, None)
    match = RX_SHOWN.search(text)
    if match:
        presents, shown = float(match.group(1)), float(match.group(2))
        if presents <= 0:
            return None
        return ("measured" if _on(shown / presents) else "idle"), shown / presents, None
    match = logcheck.RX_FG_START.search(text)
    if match:
        return "start", float(match.group(4)) if match.group(4) else 1.0, None
    match = RX_SWITCHED.search(text)
    if match:
        if "off" in (match.group(1), match.group(2)):
            return "switched", 1.0, None
        return "switched", float(match.group(3)) if match.group(3) else None, None
    return None


def _on(factor):
    return factor is None or factor > GENERATED


def _events(log):
    """[(microseconds since 1970 or None, kind, factor, asked, line)] of the lines about frame generation."""
    found = []
    for line in log.lines:
        said = _said(line)
        if said is not None:
            at = line.utc_us if line.utc_us is not None else line.before_us
            found.append((at,) + said + (line,))
    return found


def frame_generation(log, start_us, end_us):
    """What the log says of frame generation between two moments: {"state", "factor", "line"}, or None when it says
    nothing. state: "off"; "on"; "part" (on for a part of the time); "unsure" (it was switched on, and no line shows
    whether it made pictures during that time). factor: pictures shown for each one the title drew, or None."""
    before, inside, setting, every_second = None, [], None, False
    for at, kind, factor, asked, line in _events(log):
        if kind in ("measured", "idle") and at is not None:
            at -= 1000000                       # the line tells of the time before it
        if at is not None and at > end_us:
            continue
        if at is not None and at >= start_us:
            inside.append((kind, factor, line))
            continue
        if kind in ("start", "switched"):
            setting = factor
        before = (kind, factor, line, at)
        every_second = asked is not None or (every_second and kind != "switched")
    silent = _silent(before, setting, every_second)
    if not inside:
        return silent
    was_on = silent is not None and (silent["state"] == "on" or (
        before[0] == "measured" and _on(before[1]) and before[3] is not None and start_us - before[3] <= RECENT_US))
    on = [item for item in inside if item[0] != "idle" and _on(item[1])]
    off = [item for item in inside if item[0] != "idle" and not _on(item[1])]
    if on:
        late = inside[0][0] == "switched" and not was_on
        factors = sorted(item[1] for item in on if item[1] is not None)
        return _answer("part" if late or off else "on", factors[len(factors) // 2] if factors else None,
                       on[len(on) // 2][2])
    if off:
        if was_on:
            return _answer("part", before[1], before[2])
        return silent if silent is not None and silent["state"] == "unsure" else _answer("off", 1.0, off[-1][2])
    return _answer("unsure", setting if _on(setting) else None, inside[-1][2])


def _silent(before, setting, every_second):
    """frame_generation() when the log says nothing during the time itself, from the last line before it."""
    if before is None:
        return None
    kind, factor, line, _at = before
    if kind in ("measured", "idle"):
        # Its lines stopped. The one of every second does so when it is switched off; the one of every ten seconds
        # tells less, and switching off has a line of its own, which is not there.
        return _answer("off", 1.0, line) if every_second or not _on(setting) else _answer("unsure", setting, line)
    if not _on(factor):
        return _answer("off", 1.0, line)
    return _answer("unsure" if kind == "start" else "on", factor, line)     # "started with it on" is no proof it ran


def _answer(state, factor, line):
    text = " ".join(line.message.split())
    return {"state": state, "factor": round(factor, 2) if factor is not None else None,
            "line": text if len(text) <= LINE_CHARS else text[:LINE_CHARS - 3] + "..."}


def on_now(log, now_us):
    """(whether the log says that frame generation is switched on at this moment, the factor or None). It may be paused
    in a menu and still counts as on. Only what is certain: a game that merely started with it on is not."""
    events = _events(log)
    if not events:
        return False, None
    at, kind, factor, asked, _line = events[-1]
    recent = RECENT_US if asked is None else RECENT_STATE_US
    if kind == "start" or (kind in ("measured", "idle") and (at is None or now_us - at > recent)):
        return False, None
    if asked is not None and asked > 1:
        return True, float(asked)
    if kind == "idle":
        return True, None
    return (True, factor) if _on(factor) else (False, None)


def sizes(log, start_us, end_us):
    """{"output", "render"}: the size of the game's picture and the size it was drawn at before DLSS, each "WxH" or
    None when the log does not say it or it was not one size for the whole time."""
    before, inside = None, []
    for line in log.lines:
        match = logcheck.RX_FEATURE.search(line.text) if "feature made" in line.text else None
        if not match:
            continue
        at = line.utc_us if line.utc_us is not None else line.before_us
        size = ("%s" % "x".join(match.group(2, 3)), "%s" % "x".join(match.group(4, 5)))
        if at is None or at < start_us:
            before = size
        elif at <= end_us:
            inside.append(size)
    used = ([before] if before else []) + inside
    render, output = {item[0] for item in used}, {item[1] for item in used}
    if not output:
        set_to = log.find(logcheck.RX_RESOLUTION)
        size = SIZE.match(set_to.group(1)) if set_to else None
        output = {size.group(1)} if size else set()
    return {"output": output.pop() if len(output) == 1 else None, "render": render.pop() if len(render) == 1 else None}


# ---------------------------------------------------------------- a play of rbench's own

def _path_of(play):
    folder = (play or {}).get("play_dir")
    return os.path.join(folder, "runner.log") if isinstance(folder, str) and folder else None


def read_facts(play, clock, start_ticks, end_ticks):
    """The block timed.game_log of run.json for a recording between two counter values, from the log of a play that
    rbench started (play: what its run lock says). None when there is no log or it cannot be read: a recording is
    never lost to this."""
    path = _path_of(play)
    if path is None or not clock.usable:
        return None
    try:
        log = read_session(path, play.get("runner_log_from") or 0)
    except (OSError, MemoryError):
        return None
    if not log.lines:
        return None
    start_us, end_us = clock.utc_us(start_ticks), clock.utc_us(end_ticks)
    return dict({"source": "the log of the game that rbench's Play started",
                 "frame_generation": frame_generation(log, start_us, end_us)}, **sizes(log, start_us, end_us))


def generating_now(play):
    """on_now() of a play that rbench started; (False, None) when there is no log or it cannot be read."""
    path = _path_of(play)
    if path is None:
        return False, None
    try:
        return on_now(read_session(path, play.get("runner_log_from") or 0, HEAD_BYTES), int(time.time() * 1000000))
    except (OSError, MemoryError):
        return False, None


# ---------------------------------------------------------------- what a run says

def of_run(run):
    """A run's block timed.game_log, cleaned: {"frame_generation" (None or {"state", "factor", "line"}), "output",
    "render"}; None when the run has none (the game was not started by rbench, or an older run)."""
    timed = run.get("timed") if isinstance(run, dict) and isinstance(run.get("timed"), dict) else {}
    block = timed.get("game_log")
    if not isinstance(block, dict):
        return None
    said = block.get("frame_generation")
    if not isinstance(said, dict) or said.get("state") not in ("off", "on", "part", "unsure"):
        said = None
    else:
        factor = said.get("factor")
        number = isinstance(factor, (int, float)) and not isinstance(factor, bool) and factor >= 1
        said = {"state": said["state"], "factor": float(factor) if number else None, "line": str(said.get("line") or "")}
    size = {key: block[key] if isinstance(block.get(key), str) and SIZE.match(block[key]) else None
            for key in ("output", "render")}
    return dict({"frame_generation": said}, **size)


def words(said):
    """Frame generation as a reader hears it (of_run()["frame_generation"])."""
    if said["state"] == "off":
        return "frame generation was off"
    if said["state"] == "unsure":
        return "the game had frame generation switched on%s, and its log does not show whether it was running" % (
            " (%gx)" % said["factor"] if said["factor"] else "")
    shown = ", with about %.2f pictures shown for each one the game drew" % said["factor"] if said["factor"] else ""
    return "frame generation was on%s%s" % (" for a part of the recording" if said["state"] == "part" else "", shown)
