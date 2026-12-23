# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""A timed run as a test report for the PortWatch Lab (a community tracker that collects players' test reports).

rbench sends nothing anywhere. This module only prepares, from a timed run's own files, what a tester needs for the
Lab's "Report a test" form, which the tester fills in and sends themselves:

- the numbers the form asks for (average, lowest and highest frame rate, the game's RAM), worked out from the
  recording, with the Lab's own definitions where it publishes them (frame_stats is its frameStats);
- a frame-time log the form accepts: the recording's frames, cut to the measured window, in PresentMon's column
  names (lab_log_text); the Lab's server works every number out again from that file;
- a list of what makes the recording usable there or not (LOG_RULE: at least 300 frames and 60 seconds of frame
  times; frames of 5 seconds or more are not read by the Lab).

The Lab's testing standard (STANDARD) is a rule the tester follows, not something rbench can set: a 3840x2160
output rendered at 2560x1440 through an upscaler on its Quality setting, ray tracing on, no frame generation and no
driver upscaling. A timed run started "to the Lab's standard" records that the tester said so, with the upscaler
they named; rbench checks what it can see from outside (the desktop's size, the recording's length) and, of a game
that its own Play started, what the game's log says (frame generation, the sizes; gamelog.py). The rule
and the limits below are the Lab's as published on its page on 2026-12-18; they are the Lab's to change.
"""
import csv
import io
import os

from . import frames, gamelog, scenario, stats

NAME = "portwatch-lab"
TITLE = "PortWatch Lab"
OUTPUT = (3840, 2160)
RENDER = (2560, 1440)
# The upscalers a report can name, each at the setting that renders 2560x1440 for a 3840x2160 output.
UPSCALERS = {
    "dlss": "DLSS, on Quality",
    "fsr": "FSR, on Quality",
    "xess": "XeSS, on Ultra Quality",
    "game": "the game's own upscaler, at a 67 % render scale",
}
STANDARD = ("Ray tracing on; a 4K output (3840x2160), rendered at 1440p (2560x1440) and upscaled: DLSS or FSR on "
            "Quality, XeSS on Ultra Quality, or the game's own upscaler at a 67 % render scale. Driver supersampling "
            "to reach 4K on a smaller screen is fine. No driver upscaling and no frame generation of any kind.")
SIZE_SLACK = 8                          # pixels: a runner may round the size it draws at
LOG_RULE = {"min_frames": 300, "min_seconds": 60.0, "max_frames": 200000, "max_frame_ms": 5000.0}
# A recording of exactly 60 s holds a little less than 60 s of frame times (the frame across the start mark is not
# counted), which the Lab may or may not round up to its minute, so a run to its standard is this long at least.
MIN_RUN_SECONDS = 70
DEFAULT_RUN_SECONDS = 120
LOG_HEADER = ("Application", "ProcessID", "TimeInSeconds", "MsBetweenPresents")
LOG_SUFFIX = "-lab-frames.csv"


def output_advice(display):
    """What to do about a desktop that is not the standard's output, in words; display is "3840x2400@120"."""
    size = str(display or "").split("@")[0]
    try:
        width, height = (int(part) for part in size.split("x"))
    except ValueError:
        return "set the desktop to %dx%d for the test" % OUTPUT
    if width >= OUTPUT[0] and height >= OUTPUT[1]:
        # (Short enough to stand whole in a check's "found" text, which holds 300 characters.)
        return ("a borderless game draws at the desktop's size, so its output was most likely %s. Set Windows' "
                "display resolution to %dx%d for the test (exclusive fullscreen at %dx%d also meets the rule, but "
                "rbench reads only the desktop and still says this)" % (size, OUTPUT[0], OUTPUT[1], OUTPUT[0],
                                                                       OUTPUT[1]))
    return ("this screen is smaller than the standard's output: switch on the driver's supersampling so that "
            "Windows can be set to %dx%d, which the standard allows" % OUTPUT)


def _is_size(size, wanted):
    """Whether "2561x1440" is the size asked for, give or take SIZE_SLACK."""
    try:
        found = [int(part) for part in str(size).split("x")]
    except ValueError:
        return False
    return len(found) == 2 and all(abs(a - b) <= SIZE_SLACK for a, b in zip(found, wanted))


def is_output(size):
    return _is_size(size, OUTPUT)


def is_render(size):
    return _is_size(size, RENDER)


def render_said(run):
    """The size the game was drawn at before upscaling, as its own log says it, of a run to the standard with DLSS;
    None for another upscaler (the log's size is DLSS's) and when the log does not say."""
    standard = run["timed"]["standard"] if is_standard_run(run) else {}
    return (gamelog.of_run(run) or {}).get("render") if standard.get("upscaler") == "dlss" else None


def _against_the_rule(run, average):
    """What the game's own log says that the Lab's standard does not allow, as sentences for the tester."""
    logged = gamelog.of_run(run) or {}
    found = []
    said = logged.get("frame_generation")
    if said is not None and said["state"] != "off":
        own = " (the game itself drew about %.0f a second)" % (average / said["factor"]) \
            if average and said["factor"] and said["state"] == "on" else ""
        may = "may count" if said["state"] == "unsure" else "count"
        found.append("%s: these frame rates %s generated pictures%s. The standard allows none: switch it off in the "
                     "game's menu and record again" % (gamelog.words(said), may, own))
    if logged.get("output") and not is_output(logged["output"]):
        found.append("the game's log says its picture was %s; the standard asks for %dx%d"
                     % ((logged["output"],) + OUTPUT))
    render = render_said(run)
    if render and not is_render(render):
        found.append("the game's log says it was drawn at %s before upscaling; the standard asks for %dx%d, which is "
                     "%s" % ((render,) + RENDER + (UPSCALERS["dlss"],)))
    return found


def is_standard_run(run):
    """Whether a run was started as a timed run to the Lab's standard."""
    timed = run.get("timed") if isinstance(run, dict) and isinstance(run.get("timed"), dict) else {}
    standard = timed.get("standard")
    return isinstance(standard, dict) and standard.get("name") == NAME


def standard_record(upscaler):
    """What a timed run to the Lab's standard records: the rule and what the tester said (the upscaler)."""
    if upscaler not in UPSCALERS:
        raise ValueError("name the upscaler you play with: %s" % ", ".join(sorted(UPSCALERS)))
    return {"name": NAME, "title": TITLE, "rule": STANDARD, "upscaler": upscaler,
            "upscaler_words": UPSCALERS[upscaler], "declared_by": "the tester; rbench does not check the game's settings"}


def frame_stats(times_ms):
    """The Lab's own summary of a list of frame times (its frameStats, rounding included): frames, seconds, avg,
    low1 (the frame rate over the slowest 1 % of the frames, at least one frame) and cov (spread). None when empty."""
    count = len(times_ms)
    if not count:
        return None
    total = stats.naive_sum(times_ms)
    worst = sorted(times_ms, reverse=True)[:max(1, count // 100)]
    mean = total / count
    deviation = (stats.naive_sum([(value - mean) ** 2 for value in times_ms]) / count) ** 0.5
    return {"frames": count, "seconds": _half_up(total / 100.0, 0) / 10.0,
            "avg": _half_up(1000.0 * count / total, 1),
            "low1": _half_up(1000.0 * len(worst) / stats.naive_sum(worst), 1),
            "cov": _half_up(deviation / mean, 3)}


def _half_up(value, digits):
    """Rounded as JavaScript's Math.round does (halves up), since the Lab's page and server round that way."""
    scale = 10 ** digits
    whole = int(value * scale + 0.5) if value >= 0 else -int(-value * scale + 0.5)
    return whole / float(scale)


def second_rates(times_ms):
    """(lowest, highest) frames per second over the whole seconds of the recording, as an overlay's frame-rate
    counter would have shown them; (None, None) when the recording is shorter than two seconds."""
    counts, elapsed, second, inside = [], 0.0, 0, 0
    for value in times_ms:
        elapsed += value
        while elapsed > (second + 1) * 1000.0:
            counts.append(inside)
            inside = 0
            second += 1
        inside += 1
    if len(counts) < 2:
        return None, None
    return min(counts), max(counts)


def measured_frames(run_dir, run):
    """The frames of a run's measured windows: ([(seconds since the first one, frame time in ms)], problem).
    The frame times are those of the analysis (stats.zone_figures): inside a window, each present's distance to
    the one before it."""
    run = run if isinstance(run, dict) else {}
    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    events = scenario.read_events(os.path.join(run_dir, "scenario.jsonl"))
    windows = [window for window in scenario.windows(events, run.get("passes") or []) if window["measured"]]
    if not windows:
        return [], "the run has no finished recording (no start and end mark)"
    pid = runner.get("process_id") if isinstance(runner.get("process_id"), int) else None
    hz = run.get("qpc_hz") if isinstance(run.get("qpc_hz"), int) and run.get("qpc_hz") > 0 else None
    capture = frames.read_presentmon_csv(os.path.join(run_dir, "presentmon-frames.csv"), pid, hz,
                                         needed_from=min(window["start_qpc"] for window in windows))
    if not capture["health"]["usable"] or not capture["qpc"]:
        return [], "the run has no usable frame capture"
    rows, elapsed = [], 0.0
    for window in windows:
        figures = stats.zone_figures(capture["qpc"], window["start_qpc"], window["end_qpc"], window["qpc_hz"])
        for value in figures["frametimes_ms"]:
            elapsed += value
            rows.append((elapsed / 1000.0, value))
    return rows, None


def lab_report(run_dir, run, detail_verdict=None):
    """What the run page shows for the Lab: {"title", "standard" (the record, or None), "rule", "numbers" ({avg_fps,
    low_1pct_fps, lowest_fps, highest_fps, frames, seconds, ram_gb, vram_gb}), "usable" (the log meets the Lab's
    limits, the run is not invalid or fake and the game's log says nothing against the rule), "problems" (why not),
    "notes" (what the tester has to see to themselves), "seen" ({"frame_generation": a state of gamelog.py, "output",
    "render"}, each None when rbench could not see it), "log_name"}. Never raises for a damaged folder."""
    run = run if isinstance(run, dict) else {}
    timed = run.get("timed") if isinstance(run.get("timed"), dict) else {}
    problems, notes = [], []
    try:
        rows, problem = measured_frames(run_dir, run)
    except Exception as error:                      # a damaged capture is a reason, not a crash of the run page
        rows, problem = [], "the frames could not be read: %s: %s" % (type(error).__name__, error)
    if problem:
        problems.append(problem)
    times = [value for _at, value in rows]
    summary = frame_stats(times) or {"frames": 0, "seconds": 0.0, "avg": None, "low1": None, "cov": None}
    lowest, highest = second_rates(times)
    if rows:
        if summary["frames"] < LOG_RULE["min_frames"]:
            problems.append("the recording holds %d frames; the Lab reads a log from %d frames"
                            % (summary["frames"], LOG_RULE["min_frames"]))
        if summary["seconds"] < LOG_RULE["min_seconds"]:
            problems.append("the recording holds %.1f s of frame times; the Lab asks for %d s or more (record %d s "
                            "or longer)" % (summary["seconds"], LOG_RULE["min_seconds"], MIN_RUN_SECONDS))
        long_frames = sum(1 for value in times if value >= LOG_RULE["max_frame_ms"])
        if long_frames:
            problems.append("%d frame(s) of %d s or longer: the Lab leaves such frames out of a log"
                            % (long_frames, LOG_RULE["max_frame_ms"] / 1000.0))
        if summary["frames"] > LOG_RULE["max_frames"]:
            notes.append("the Lab reads the first %d frames of a log" % LOG_RULE["max_frames"])
    flags = run.get("flags") if isinstance(run.get("flags"), list) else []
    if "fake" in flags:
        problems.append("a fake run: its frames are synthetic and measure nothing")
    if detail_verdict == "invalid":
        problems.append("the run's verdict is invalid (see its checks)")
    if run.get("mode") != "timed":
        problems.append("not a timed run: the Lab asks for frame rates from normal play")
    problems.extend(_against_the_rule(run, summary["avg"]))
    logged = gamelog.of_run(run) or {}
    generated = logged.get("frame_generation")
    standard = timed.get("standard") if is_standard_run(run) else None
    if standard is None:
        notes.append("this run was not started to the Lab's standard: send it only if you played by the rule below")
    else:
        notes.append("you said you played by the rule below, with %s; rbench cannot see all of the game's settings"
                     % standard.get("upscaler_words"))
    if generated is None:
        notes.append("rbench could not see whether frame generation was off: it reads that only from the log of a "
                     "game that its own Play started. With it on, these frame rates count generated pictures and are "
                     "not for the Lab")
    display = str((run.get("machine") or {}).get("display") or "") if isinstance(run.get("machine"), dict) else ""
    if display and not logged.get("output") and not display.startswith("%dx%d" % OUTPUT):
        notes.append("the desktop was %s, not %dx%d: %s" % (
            display.split("@")[0], OUTPUT[0], OUTPUT[1], output_advice(display)))
    memory = timed.get("memory") if isinstance(timed.get("memory"), dict) else {}
    ram = memory.get("working_set_peak_mb")
    vram = memory.get("vram_peak_mb")
    if not isinstance(vram, (int, float)) or vram <= 0:
        notes.append("video memory could not be read for this run: read it from an overlay or Task Manager")
    notes.append("the Lab also asks for a 4K screenshot with a frame-rate overlay, posted where its form says")
    return {
        "title": TITLE, "standard": standard, "rule": STANDARD,
        "numbers": {"avg_fps": summary["avg"], "low_1pct_fps": summary["low1"], "lowest_fps": lowest,
                    "highest_fps": highest, "frames": summary["frames"], "seconds": summary["seconds"],
                    "ram_gb": round(ram / 1024.0, 1) if isinstance(ram, (int, float)) and ram > 0 else None,
                    "vram_gb": round(vram / 1024.0, 1) if isinstance(vram, (int, float)) and vram > 0 else None},
        "usable": bool(rows) and not problems, "problems": problems, "notes": notes,
        "seen": {"frame_generation": generated["state"] if generated else None, "output": logged.get("output"),
                 "render": render_said(run)},
        "log_name": "%s%s" % (run.get("id") or os.path.basename(os.path.normpath(run_dir)), LOG_SUFFIX),
    }


def lab_log_text(run_dir, run):
    """The frame-time log for the Lab's form: one row per frame of the measured recording, in PresentMon's column
    names (the Lab reads Application and MsBetweenPresents). Raises ValueError when the run has no such frames."""
    rows, problem = measured_frames(run_dir, run)
    if problem or not rows:
        raise ValueError(problem or "the run has no frames to export")
    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    application = str(runner.get("exe_name") or runner.get("name") or "game.exe")
    pid = runner.get("process_id") if isinstance(runner.get("process_id"), int) else 0
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(LOG_HEADER)
    for at, value in rows:
        writer.writerow([application, pid, "%.6f" % at, "%.4f" % value])
    return out.getvalue()
