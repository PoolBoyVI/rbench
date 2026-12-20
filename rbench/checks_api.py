# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""run_checks: the proof that a run was fair, written to checks.json with a verdict.

Every check answers one question from the run's own files and records what it expected,
what it saw and the line or number it saw it in. Status values: `pass`, `warn`, `fail`,
and `unknown` when the evidence is not there. No check says `pass` without evidence.

The checks, by group (ids in checks.json):

- run.*          every planned measured pass finished; flags the harness raised (and
                 session_ended when the capture record says the Windows session ended); the PC ran on
                 mains power; the game's frames could be seen on a screen at the start and the end
                 (run.display); for Kelvaroq, Kelvaroq's own verdict on the game it played.
- conditions.*   the rendering conditions of the preset held (logcheck.py). For Kelvaroq
                 they come from the files imported into <run>\kelvaroq\.
- clean.*        per measured pass: no pipeline being made, no dropped draw, no hitch
                 line, no exception report inside the pass (logcheck.py).
- camera.*       per pass: the camera followed the route, and each quarter of the flight
                 took a quarter of the zone's seconds (camcheck.py); a fake run flies
                 RBENCH_FAKE_SPEED times faster, so its quarters are that much shorter.
- capture.*      the frame capture is whole: exit codes, loss counters, coverage.
- cap.*          per measured pass: the share of frames at the title's frame interval.
- title.*        the title's own settings (gamesettings.py): the pins the preset names
                 (expect.title_settings) as the runner put them in; the title's start values
                 are its Series X values; the settings.xml the title could load holds nothing
                 that is neither pinned nor the Series X value; for Kelvaroq, what would change
                 if the title applied the file its launcher put in (`unknown` until a
                 settings-file experiment has answered); the settings profile container
                 was rbench's copy and unchanged; the title's temporal anti-aliasing field
                 (taa) is the title's own value or the preset's pin. What the run's files show
                 is kept in checks.json as `title_settings`, so that runs can be compared.
- capture.backend, runner.integrity, runner.nvprofile, save.kind, hook.pack  (rbench-run-2 runs)
                 how the frames were captured (direct or through the broker; fake measures
                 nothing); the runner's rights against the setting; the runner's NVIDIA
                 driver profile; the save the run started from (Kelvaroq's bundled one for a
                 parity job); the hook pack that hosted the flight.
- evidence.unknown  one entry that lists the checks that answered `unknown`.
- timed.*        a timed run only (run.json "mode": "timed", timed.py): the recording lasted the seconds asked
                 for; the program was still running at the end; it was the window in front; no single frame
                 was so long that the figures are of a load or a pause instead of the scene. A timed run gets
                 these, run.*, capture.* and cap.* and none of the other groups: rbench started nothing and
                 put nothing into the game, so there is no preset, route, hook or settings file to check, and
                 the report says that the game's settings are the player's own.
- lab.*          a timed run started to the PortWatch Lab's testing standard only (lab.py): the desktop
                 was at the standard's 4K output; the recording is long enough to be a frame-time log
                 there. Both warn and never fail: the run's figures stand, it is only not a report for
                 the Lab as it is. What the player says about the game's settings is recorded, not checked.

The checks dispatch on the run's profile (runners.profile_of_run: alder, birch, spruce,
larp-generic, kelvaroq) and its environment prefix, not on the runner's name, so a library
runner such as `my-alder` (profile alder) or a generic one with its own prefix gets the same
checks as alder; an rbench-run-1 run is mapped by its runner's name.

The verdict, and the reasoning for each class, so that the next reader can disagree:

`invalid` (any `fail`): the figures do not describe the run the preset names.
- A condition is proven wrong (another output or render size, upscaler, DLSS model, frame
  rate, frame generation or Reflex on, ray tracing off, a refused or changed setting, a
  variable that changes rendering). The runner did other work than the runs it is
  compared with; no correction can be applied afterwards.
- A title setting that the preset names has another value, the title started with
  another console's values, or a settings.xml the title could load holds a value that is
  neither pinned nor the Series X value. Each changes what is drawn as much as a runner's
  option does.
- The camera left the route, was behind or ahead of the route's clock for a second or
  longer, looked elsewhere, or the flight's quarters were off by more than a second. The
  scene drawn was not the scene of the other runs.
- The capture lost events, ended badly, is not in time order, or does not cover the
  flight. Frames are missing or misplaced, so every figure is suspect.
- Inside a measured pass the runner was still making pipelines (queue not empty, a draw
  waited for a pipeline) or reported dropped draws, or printed an exception report.
  While pipelines are missing a runner either skips draws, and so looks faster than it
  is, or holds frames back for them; an exception report is a stack walk on the
  faulting thread. Each changes frame times in a way the other runners do not see. A
  warm lap (`--warm`) exists to get this out of the measured passes.
- No measured pass finished at all.
- The PC ran on battery: Windows and the graphics driver lower the clocks on battery, so the
  figures describe another machine than the runs on mains.
- The game's frames could not be seen on any screen at the start or at the end of the run (the
  laptop's lid closed with no other screen, or the display off): such a run can fly the whole
  route while PresentMon records nothing, and a closed laptop cools differently from an open one.
- Kelvaroq itself did not accept the game it played (its own results.json status is not
  complete: a freeze, stalled pictures, its timing check), even if every flight finished.
- The frame capture is not healthy by results.json capture_health (another swap chain inside
  a measured window, rows of another exe, a window without frame times ...): the report says
  INVALID for these, and checks.json must say the same.

`valid_with_warnings` (no `fail`, at least one `warn`): the figures stand, with
something the reader should know.
- Hitch lines inside a measured pass. A long frame is the runner's own behaviour and is
  already in the frame-time figures (the route itself causes one at each change of hour);
  only hitches that waited for pipelines fail, under the rule above.
- More than 5 % of a pass's frames at the title's frame interval: the 60 fps limit, not
  the runner, shaped that pass, so its average says little about the runner's speed.
- Indirect draws dropped per frame: what this build of the runner never draws; it is
  the same in each of its runs.
- The settings profile container was missing, not rbench's copy, or rewritten during the
  run: the player's profile options (camera, controls, display) may differ from the other
  runs' a little; the title saved its settings during the run although they stayed right.
- The lid was closed with an external display active (or with displays that could not be read),
  or was opened or closed during the run: the laptop cooled differently from the lid-open runs, so
  compare such a run only with runs made the same way.
- Some planned measured passes did not finish (those that did stay valid), the PC was
  not quiet or ran on battery, the runner had to be terminated after the flight, a mod
  was loaded, Streamline was not in use, a variable of the runner that the preset does
  not name was set, more than one swap chain presented, the preset file has changed
  since the run, a warm-lap pass (not measured) failed its camera check.
- The title's temporal anti-aliasing field is not the title's own value (Kelvaroq's engine
  makes it 1 where the title asks 2): what that changes is not known yet.
- Any check answered `unknown`: part of the proof is missing. That is the standing
  state of three things by design: preset b (with the upscaler off no runner logs a
  render size), Kelvaroq's DLSS model (its log prints 0, its own table), and whether the
  title applies the settings.xml Kelvaroq's launcher puts into its runs (title.file_applied).

`valid`: no `fail`, no `warn`, hence also no `unknown`.
"""
import json
import os
import re

from rbench import camcheck, display, fileio, gamesettings, logcheck, plainwords, presets, runners
from rbench.logcheck import entry

SCHEMA = "rbench-checks-1"
CAP_SHARE_LIMIT = 0.05
CAP_HALF_WIDTH_MS = 0.5
RESULTS_FRAME_RATE = 60

FLAG_TEXT = {
    "not_quiet": "the PC was busy when the run started",
    "runner_killed": "the runner did not close when asked and was terminated after the flight",
    "no_profile_container": "the settings profile container was not in the data folder (see title.profile_container)",
    "fake": "the fake runner and a synthetic capture: this run tests the tool and measures nothing",
    "kelvaroq_panel_shown": "the launcher runner drew its performance panel over the measured pictures",
    "kelvaroq_matrix_job": "the launcher runner played the preset as a job of several games; one of them was imported",
    "kelvaroq_after_earlier_game": "the imported launcher-runner game followed an earlier game of the same job, "
                                   "without a warm lap having been asked for",
    "kelvaroq_game_not_complete": "the launcher runner's own verdict on the imported game is not complete "
                                  "(see run.kelvaroq_own_status)",
    "settings_xml_given": "an experiment: a settings.xml was put into the data folder before the start",
    "kelvaroq_window_closed": "the launcher runner's game window was closed to stop the benchmark (its stop command did not end "
                              "the job)",
    "session_ended": "the Windows session ended during the capture (sign-out or shutdown): the run was stopped early "
                     "and the capture broker stopped PresentMon in order",
    "nvprofile_unset": "the runner's NVIDIA driver profile was not set (see runner.nvprofile)",
    "generic_profile": "rbench does not know this runner by name, so a few checks that need a known runner's log "
                       "could not be decided",
    "generic_settings_dropped": "settings this runner does not know were left out of its settings file",
    "capture_problems": "the frame capture reported problems when it stopped (see the frame capture's checks)",
    "capture_not_receiving": "Windows did not hand the frame data to the recorder, so the run was stopped early "
                             "(restart the PC and run again)",
    "capture_failed": "the frame capture did not stop cleanly (see the frame capture's checks)",
    "capture_aborted": "the frame capture was ended without its regular stop",
    "runner_elevated": "the runner ran elevated, with the app's rights (see runner.integrity)",
    display.FLAG_NOT_SHOWN: display.FLAG_WORDS[display.FLAG_NOT_SHOWN] + " (see run.display)",
    display.FLAG_LID_CHANGED: display.FLAG_WORDS[display.FLAG_LID_CHANGED] + " (see run.display)",
}


def run_flags(run):
    """The run's flags as run.json lists them, plus session_ended when the capture record says the Windows session
    ended during the capture (capture.py records it there; the flag is what the reader looks for)."""
    flags = [flag for flag in (run.get("flags") or []) if isinstance(flag, str)] \
        if isinstance(run.get("flags"), list) else []
    capture = run.get("capture") if isinstance(run.get("capture"), dict) else {}
    if capture.get("session_ended") is True and "session_ended" not in flags:
        flags.append("session_ended")
    return flags


def is_fake(run):
    """Whether the run used the fake runner or the synthetic capture (it tests the tool and measures nothing)."""
    capture = run.get("capture") if isinstance(run.get("capture"), dict) else {}
    flags = run.get("flags") if isinstance(run.get("flags"), list) else []
    return "fake" in flags or capture.get("backend") == "fake" or capture.get("fake") is True


def fake_speed(run):
    """How many times faster than the route the fake runner flew (RBENCH_FAKE_SPEED in run.json env); 1.0 for a
    run that is not fake or does not record it."""
    if not is_fake(run):
        return 1.0
    env = run.get("env") if isinstance(run.get("env"), dict) else {}
    try:
        speed = float(env.get("RBENCH_FAKE_SPEED") or 1.0)
    except (TypeError, ValueError):
        return 1.0
    return speed if speed > 1.0 else 1.0


def _load(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            value = json.load(handle)
    except OSError as error:
        return None, "%s cannot be read: %s" % (os.path.basename(path), error.strerror or error)
    except ValueError as error:
        return None, "%s is not valid JSON: %s" % (os.path.basename(path), error)
    if not isinstance(value, dict):
        return None, "%s does not hold a JSON object" % os.path.basename(path)
    return value, None


def _load_route(name):
    """The route dict by rbench.route.load_route, or read from routes\\<name>.route.json; (None, why) if neither works."""
    problem = None
    try:
        from rbench import route as route_module
        loaded = route_module.load_route(name)
        if isinstance(loaded, dict):
            return loaded, None
        problem = "rbench.route.load_route did not return a route"
    except Exception as error:  # the module is another owner's; any failure falls back to the file
        problem = "%s: %s" % (type(error).__name__, error)
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "routes", "%s.route.json" % name)
    loaded, file_problem = _load(path)
    if loaded is not None:
        return loaded, None
    return None, "the route %r is not available (%s; %s)" % (name, problem, file_problem)


def _windows(run_dir, run, runner):
    """(windows, problem) from the events file by rbench.scenario."""
    folder = os.path.join(run_dir, "kelvaroq") if runner == "kelvaroq" else run_dir
    path = os.path.join(folder, "scenario.jsonl")
    if not os.path.isfile(path):
        return [], "%s does not exist" % os.path.relpath(path, run_dir)
    try:
        from rbench import scenario
        events = scenario.read_events(path)
        return list(scenario.windows(events, run.get("passes") or [])), None
    except Exception as error:  # the module is another owner's; a failure must not stop the other checks
        return [], "the events could not be read (%s: %s)" % (type(error).__name__, error)


def _run_entries(run, windows, windows_problem):
    out = []
    planned = [item for item in run.get("passes") or [] if isinstance(item, dict) and item.get("measured", True)]
    done = set(window.get("pass") for window in windows if window.get("measured", True))
    failure = run.get("failure") if isinstance(run.get("failure"), dict) else None
    why = ""
    if failure:
        why = "run.json failure: %s %s" % (failure.get("code"), failure.get("detail") or "")
    want = "every planned measured pass finished"
    if not planned:
        out.append(entry("run.passes", "unknown", want, "", "run.json lists no measured pass"))
    else:
        missing = [item.get("pass") for item in planned if item.get("pass") not in done]
        seen = "%d of %d measured passes finished" % (len(planned) - len(missing), len(planned))
        if not missing:
            out.append(entry("run.passes", "pass", want, seen, ""))
        elif len(missing) < len(planned):
            out.append(entry("run.passes", "warn", want, "%s; missing: %s" % (seen, ", ".join(str(n) for n in missing)),
                             why or windows_problem or ""))
        else:
            out.append(entry("run.passes", "fail", want, seen, why or windows_problem or "no pass has both of its marks"))
    machine = run.get("machine") if isinstance(run.get("machine"), dict) else {}
    if not isinstance(run.get("flags"), list):
        out.append(entry("run.flags", "unknown", "no flag raised by the harness", "", "run.json has no `flags` list"))
    else:
        flags = run_flags(run)
        notes = [FLAG_TEXT.get(flag, "flag `%s`" % flag) for flag in flags]
        if machine.get("quiet") is False and "not_quiet" not in flags:
            notes.append(FLAG_TEXT["not_quiet"])
        listed = [str(flag) for flag in run["flags"]]
        evidence = "run.json flags: %s" % (", ".join(listed) or "none")
        if "session_ended" in flags and "session_ended" not in listed:
            evidence += "; run.json capture.session_ended is true"
        out.append(entry("run.flags", "warn" if notes else "pass", "no flag raised by the harness",
                         "; ".join(notes) or "none", evidence))
    out.append(_power_entry(machine))
    out.append(_display_entry(run))
    return out


def _display_entry(run):
    """run.display: with the lid closed and no other screen (or the display off) the game's frames are never
    shown, PresentMon records nothing, and a closed laptop cools differently (display.py)."""
    status, want, observed, evidence = display.check(run)
    return entry("run.display", status, want, observed, evidence)


def _power_entry(machine):
    """run.power: a PC on battery lowers its clocks, so its figures describe another machine."""
    want = "the PC on mains power"
    plan = machine.get("power_plan") or "not recorded"
    if machine.get("on_battery") is True:
        return entry("run.power", "fail", want, "on battery, power plan %s" % plan,
                     "run.json machine.on_battery: on battery Windows and the graphics driver lower the clocks")
    if machine.get("on_battery") is False:
        return entry("run.power", "pass", want, "on mains, power plan %s" % plan, "run.json machine")
    return entry("run.power", "unknown", want, "", "run.json does not record the power source")


def _kelvaroq_own_entries(run_dir):
    """run.kelvaroq_own_status: Kelvaroq's own verdict on the game that was imported (kelvaroq\\results.json).
    Kelvaroq fails a game for a freeze, stalled pictures or its timing check even when every flight finished;
    such a game is not a measurement for Kelvaroq, so it is none for rbench either."""
    want = "the launcher runner's own status of the imported game: complete"
    own, problem = _load(os.path.join(run_dir, "kelvaroq", "results.json"))
    if own is None:
        return [entry("run.kelvaroq_own_status", "unknown", want, "", problem)]
    status = own.get("status")
    failure = own.get("failure")
    observed = "status %s" % status
    if failure:
        observed += "; failure %s" % (failure if isinstance(failure, str) else json.dumps(failure, sort_keys=True))
    if status == "complete":
        return [entry("run.kelvaroq_own_status", "pass", want, observed, "kelvaroq\\results.json")]
    return [entry("run.kelvaroq_own_status", "fail", want, observed,
                  "kelvaroq\\results.json: the launcher runner did not accept this game itself, so its figures are not a "
                  "measurement even where its flights finished")]


def _camera_entries(run_dir, runner, windows, route, route_problem, speed=1.0):
    """camera.track and camera.timing per pass. speed: how many times faster than the route a fake run flew (its
    quarters are then that many times shorter; a real run has 1.0)."""
    out = []
    limits = camcheck.tolerances_of(route) if route else dict(camcheck.DEFAULT_TOLERANCES)
    for window in windows:
        number = window.get("pass")
        scope = "pass:%s" % number
        measured = bool(window.get("measured", True))
        want_track = "within %.2f m of the route, read-back delay up to %.1f s" % (limits["position_m"], limits["lag_max_s"])
        zone = camcheck.zone_of(route, window.get("zone")) if route else None
        name = "p%s-flight-camera.csv" % number
        candidates = [os.path.join(run_dir, name)]
        if runner == "kelvaroq":
            candidates.insert(0, os.path.join(run_dir, "kelvaroq", name))
        path = next((item for item in candidates if os.path.isfile(item)), None)
        track = None
        if route is None:
            out.append(entry("camera.track", "unknown", want_track, "", route_problem, scope))
        elif zone is None:
            out.append(entry("camera.track", "unknown", want_track, "",
                             "the route has no zone %s for this pass" % window.get("zone"), scope))
        elif path is None:
            out.append(entry("camera.track", "unknown", want_track, "", "%s does not exist" % name, scope))
        else:
            rows, problems = camcheck.read_camera_csv(path)
            try:
                track = camcheck.check_track(zone, rows, limits)
            except camcheck.RouteError as error:
                out.append(entry("camera.track", "unknown", want_track, "", "the route's zone cannot be used: %s" % error, scope))
            if track is not None:
                out.append(_track_entry(track, want_track, name, problems, measured, scope))
        seconds = None
        if zone is not None:
            seconds = (zone.get("position") or {}).get("T", zone.get("duration_s"))
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool):
            seconds = window.get("seconds")
        if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds <= 0:
            out.append(entry("camera.timing", "unknown", "each quarter a quarter of the zone's seconds", "",
                             route_problem or "the zone's seconds are not known", scope))
            continue
        timing = camcheck.check_quarters(window.get("start_qpc"), window.get("checkpoints_qpc"), window.get("end_qpc"),
                                         window.get("qpc_hz"), seconds / speed)
        status = timing["status"]
        evidence = "; ".join(timing["reasons"])
        if status == "fail" and not measured:
            status, evidence = "warn", "warm lap, not measured: " + evidence
        if speed != 1.0:
            evidence = "fake run at %g times the route's speed: %s" % (
                speed, evidence or "scenario.jsonl checkpoint events")
        out.append(entry("camera.timing", status,
                         "each quarter %.2f s within %.1f s" % (timing["expected_s"], timing["tolerance_s"]),
                         ", ".join("?" if value is None else "%.2f" % value for value in timing["quarters_s"]) + " s",
                         evidence or "scenario.jsonl checkpoint events", scope))
    return out


def _track_entry(track, want, name, problems, measured, scope):
    if track["max_error_m"] is None:
        seen = "%d samples" % track["rows"]
    else:
        seen = "largest distance from the route %.4f m at %.1f s; read-back delay median %.3f s, largest %.2f s; %d samples" % (
            track["max_error_m"], track["max_error_at_s"], track["lag_median_s"] or 0.0, abs(track["lag_max_s"] or 0.0),
            track["rows"])
        if track["late_rows"] or track["early_rows"]:
            seen += ", %d late, %d early" % (track["late_rows"], track["early_rows"])
        if track["off_rows"]:
            seen += ", %d off the route" % track["off_rows"]
        if track["max_yaw_error_deg"] is not None:
            seen += "; heading within %.2f degrees (tolerance %.1f)" % (track["max_yaw_error_deg"], track["yaw_tolerance_deg"])
    status = track["status"]
    evidence = "; ".join(track["reasons"] + problems) or name
    if status == "fail" and not measured:
        status, evidence = "warn", "warm lap, not measured: " + evidence
    elif status == "pass" and (track["late_rows"] or track["early_rows"]):
        evidence = "%s: one sample alone outside the delay window is what a single long frame leaves" % name
    return entry("camera.track", status, want, seen, evidence, scope)


def _capture_entries(run, results, results_problem):
    out = []
    record = run.get("capture") if isinstance(run.get("capture"), dict) else None
    want = "capture and stop ended with code 0 and the frame file exists"
    if not record:
        out.append(entry("capture.session", "unknown", want, "", "run.json holds no capture record"))
        out.append(entry("capture.lost_events", "unknown", "no event lost", "", "run.json holds no capture record"))
    else:
        keys = ("capture_exit", "stop_exit", "csv_exists")
        missing = [key for key in keys if key not in record]
        bad = []
        if record.get("capture_exit") not in (None, 0):
            bad.append("the capture ended with code %s" % record.get("capture_exit"))
        if record.get("stop_exit") not in (None, 0):
            bad.append("the stop command ended with code %s" % record.get("stop_exit"))
        if record.get("csv_exists") is False:
            bad.append("there is no frame file")
        shown = ", ".join("%s=%s" % (key, json.dumps(record.get(key))) for key in keys if key in record)
        tool = "%s, session %s" % (record.get("tool", "?"), record.get("session", "?"))
        if bad:
            out.append(entry("capture.session", "fail", want, "; ".join(bad), tool + ": " + shown))
        elif missing:
            out.append(entry("capture.session", "unknown", want, shown, "the capture record lacks %s" % ", ".join(missing)))
        else:
            out.append(entry("capture.session", "pass", want, shown, tool))
        counters = ("events_lost", "buffers_lost", "realtime_buffers_lost")
        missing = [key for key in counters if not isinstance(record.get(key), int) or isinstance(record.get(key), bool)]
        lost = [key for key in counters if key not in missing and record[key] > 0]
        stderr = str(record.get("stderr") or "").strip()
        shown = ", ".join("%s=%s" % (key, record.get(key)) for key in counters if key not in missing)
        if lost or "lost" in stderr.lower() or "overflowed" in stderr.lower():
            out.append(entry("capture.lost_events", "fail", "no event lost", shown or stderr, stderr or "loss counters of the trace session"))
        elif missing:
            out.append(entry("capture.lost_events", "unknown", "no event lost", shown,
                             "the capture record lacks %s" % ", ".join(missing)))
        elif stderr:
            out.append(entry("capture.lost_events", "warn", "no event lost, nothing on the capture's error output", shown, stderr))
        else:
            out.append(entry("capture.lost_events", "pass", "no event lost", shown, "loss counters read before the stop"))
    want = "one swap chain, time stamps in order and consistent, the capture covers the first and the last mark"
    health = results.get("capture_health") if isinstance(results, dict) else None
    if not isinstance(health, dict):
        out.append(entry("capture.frames", "unknown", want, "", results_problem or "results.json has no capture_health"))
        return out
    bad = []
    missing = []
    for key, text in (("qpc_monotonic", "the time stamps are not in order"),
                      ("ms_between_presents_consistent", "the capture's own frame times disagree with its time stamps"),
                      ("covers_first_marker", "the capture starts after the first mark of the flight"),
                      ("covers_last_marker", "the capture ends before the last mark of the flight")):
        if health.get(key) is False:
            bad.append(text)
        elif health.get(key) is not True:
            missing.append(key)
    rows = health.get("rows")
    if isinstance(rows, int) and not isinstance(rows, bool):
        if rows <= 0:
            bad.append("the capture holds no frame")
    else:
        missing.append("rows")
    if isinstance(health.get("events_lost"), int) and health.get("events_lost") > 0:
        bad.append("%d events lost" % health["events_lost"])
    # analyse.py names every defect it found (another swap chain inside a window, rows of another exe, a window
    # without frame times, a torn file, an aborted capture ...) and sets ok false: the report calls such a run
    # INVALID, so this check fails too, with the analysis's own words.
    problems = [str(item) for item in (health.get("problems") or []) if item] \
        if isinstance(health.get("problems"), list) else []
    if health.get("ok") is False:
        bad.extend(problems or ["results.json capture_health is not ok and names no reason"])
    chains = health.get("swap_chains")
    shown = ", ".join("%s=%s" % (key, json.dumps(health.get(key))) for key in
                      ("ok", "rows", "swap_chains", "qpc_monotonic", "ms_between_presents_consistent",
                       "covers_first_marker", "covers_last_marker", "events_lost") if key in health)
    if bad:
        out.append(entry("capture.frames", "fail", want, "; ".join(bad), "results.json capture_health: " + shown))
    elif missing:
        out.append(entry("capture.frames", "unknown", want, shown, "results.json capture_health lacks %s" % ", ".join(missing)))
    elif isinstance(chains, int) and not isinstance(chains, bool) and chains > 1:
        out.append(entry("capture.frames", "warn", want, "%d swap chains presented; the one with the most frames was measured" % chains,
                         "results.json capture_health: " + shown))
    else:
        out.append(entry("capture.frames", "pass", want, shown, "results.json capture_health"))
    return out


def _cap_entries(results, results_problem, frame_rate):
    want = "at most %d %% of frames within %.1f ms of the title's frame interval" % (round(CAP_SHARE_LIMIT * 100), CAP_HALF_WIDTH_MS)
    zones = results.get("zones") if isinstance(results, dict) else None
    if not isinstance(zones, list) or not zones:
        return [entry("cap.frame_interval_share", "unknown", want, "", results_problem or "results.json has no measured zone")]
    out = []
    for zone in zones:
        if not isinstance(zone, dict):
            continue
        scope = "pass:%s" % zone.get("pass")
        share = (zone.get("diagnostics") or {}).get("frame_interval_share") if isinstance(zone.get("diagnostics"), dict) else None
        if frame_rate != RESULTS_FRAME_RATE:
            out.append(entry("cap.frame_interval_share", "unknown", want, "",
                             "results.json counts frames at 16.667 ms, but this preset's frame rate is %s" % frame_rate, scope))
        elif not isinstance(share, (int, float)) or isinstance(share, bool):
            out.append(entry("cap.frame_interval_share", "unknown", want, "",
                             "results.json has no diagnostics.frame_interval_share for this pass", scope))
        elif share > CAP_SHARE_LIMIT:
            out.append(entry("cap.frame_interval_share", "warn", want, "%.1f %% of frames at 16.667 ms" % (share * 100.0),
                             "the title's %d fps limit is shaping this pass" % RESULTS_FRAME_RATE, scope))
        else:
            out.append(entry("cap.frame_interval_share", "pass", want, "%.1f %% of frames at 16.667 ms" % (share * 100.0),
                             "results.json diagnostics.frame_interval_share", scope))
    return out


TIMED_WINDOW_TOLERANCE_S = 0.5
TIMED_FRONT_SHARE = 0.9
TIMED_LONG_FRAME_MS = 1000.0
TIMED_STALL_MS = 8000.0


def is_timed(run):
    return isinstance(run, dict) and run.get("mode") == "timed"


def _away_spans(misses, gap_s=0.8, limit=6):
    """The looks that found another window in front (seconds into the recording), as spans in words:
    ["from 29.3 to 37.8 s (about 8.5 s)", "at 51.0 s"]. Looks less than gap_s apart are one span."""
    times = sorted({float(item) for item in misses or [] if isinstance(item, (int, float))
                    and not isinstance(item, bool)})
    spans = []
    for moment in times:
        if spans and moment - spans[-1][1] <= gap_s:
            spans[-1][1] = moment
        else:
            spans.append([moment, moment])
    words = ["at %.1f s" % first if last == first else "from %.1f to %.1f s (about %.1f s)" % (first, last, last - first)
             for first, last in spans[:limit]]
    if len(spans) > limit:
        words.append("and %d more time(s)" % (len(spans) - limit))
    return words


def _timed_entries(run, results):
    """The checks of a timed run (timed.py): its window, its program, the window in front, a stall."""
    out = []
    timed = run.get("timed") if isinstance(run.get("timed"), dict) else {}
    speed = fake_speed(run)
    zones = results.get("zones") if isinstance(results, dict) else None
    zone = zones[0] if isinstance(zones, list) and zones and isinstance(zones[0], dict) else None
    asked = timed.get("seconds")
    want = "the recording lasted the seconds asked for, within %.1f s" % TIMED_WINDOW_TOLERANCE_S
    if not isinstance(asked, (int, float)) or isinstance(asked, bool) or asked <= 0:
        out.append(entry("timed.window", "unknown", want, "", "run.json timed.seconds is not recorded"))
    elif zone is None or not isinstance(zone.get("window_s"), (int, float)):
        out.append(entry("timed.window", "unknown", want, "", "results.json has no measured window"))
    else:
        expected = asked / speed
        seen = "%.2f s recorded, %.2f s asked for" % (zone["window_s"], expected)
        evidence = "results.json zones[0].window_s, run.json timed.seconds"
        if speed != 1.0:
            evidence = "fake run at %g times the speed: %s" % (speed, evidence)
        status = "pass" if abs(zone["window_s"] - expected) <= TIMED_WINDOW_TOLERANCE_S else "fail"
        out.append(entry("timed.window", status, want, seen, evidence))
    want = "the program was still running when the recording ended"
    alive = timed.get("target_alive_at_end")
    if alive is True:
        out.append(entry("timed.program", "pass", want, "running", "run.json timed.target_alive_at_end"))
    elif alive is False:
        out.append(entry("timed.program", "fail", want, "it had ended", "run.json timed.target_alive_at_end"))
    else:
        out.append(entry("timed.program", "unknown", want, "", "run.json does not record it"))
    want = "the program's window was in front for at least %d %% of the recording" % round(TIMED_FRONT_SHARE * 100)
    front = timed.get("foreground")
    looked = isinstance(front, dict) and isinstance(front.get("polls"), int) and front.get("polls", 0) > 0
    if not looked and "fake" in run_flags(run):
        out.append(entry("timed.foreground", "pass", want, "not looked at", "a fake run has no window"))
    elif not looked:
        out.append(entry("timed.foreground", "unknown", want, "", "run.json timed.foreground has no looks"))
    else:
        share = front.get("hits", 0) / float(front["polls"])
        seen = "in front at %d of %d looks (%.0f %%)" % (front.get("hits", 0), front["polls"], share * 100.0)
        spans = _away_spans(front.get("misses_at_s"))
        when = ("; not in front %s of the recording" % ", ".join(spans)) if spans else ""
        out.append(entry("timed.foreground", "pass" if share >= TIMED_FRONT_SHARE else "warn", want, seen + when,
                         "run.json timed.foreground; a game behind another window may draw fewer or no frames"))
    want = "no frame longer than %.0f s (a load or a pause is not the scene)" % (TIMED_STALL_MS / 1000.0)
    worst = zone.get("worst_frame_ms") if zone is not None else None
    if not isinstance(worst, (int, float)) or isinstance(worst, bool):
        out.append(entry("timed.stall", "unknown", want, "", "results.json has no worst frame for the recording"))
    elif worst > TIMED_STALL_MS:
        out.append(entry("timed.stall", "fail", want, "the longest frame took %.1f s" % (worst / 1000.0),
                         "results.json zones[0].worst_frame_ms: the game stood still, so the figures are not of "
                         "one scene"))
    elif worst > TIMED_LONG_FRAME_MS:
        out.append(entry("timed.stall", "warn", want, "the longest frame took %.1f s" % (worst / 1000.0),
                         "results.json zones[0].worst_frame_ms: a hitch this long is in the figures"))
    else:
        out.append(entry("timed.stall", "pass", want, "the longest frame took %.0f ms" % worst,
                         "results.json zones[0].worst_frame_ms"))
    return out


def _lab_entries(run_dir, run):
    """The checks of a timed run started to the PortWatch Lab's standard (lab.py)."""
    from rbench import lab
    out = []
    want = "the desktop at %dx%d, the standard's output" % lab.OUTPUT
    machine = run.get("machine") if isinstance(run.get("machine"), dict) else {}
    shown = str(machine.get("display") or "")
    if not shown:
        out.append(entry("lab.output", "unknown", want, "", "run.json machine.display is not recorded"))
    else:
        status = "pass" if shown.startswith("%dx%d" % lab.OUTPUT) else "warn"
        evidence = "run.json machine.display (a game may still draw at another size: rbench sees the desktop's)"
        # What to do is part of what was found, where a reader looks, not of the evidence.
        found = shown if status == "pass" else "%s: %s" % (shown, lab.output_advice(shown))
        out.append(entry("lab.output", status, want, found, evidence))
    want = "a frame-time log the Lab reads: %d frames and %d s of frame times or more, no frame of %d s" % (
        lab.LOG_RULE["min_frames"], lab.LOG_RULE["min_seconds"], lab.LOG_RULE["max_frame_ms"] / 1000.0)
    rows, problem = lab.measured_frames(run_dir, run)
    if problem:
        out.append(entry("lab.log", "unknown", want, "", problem))
        return out
    times = [value for _at, value in rows]
    summary = lab.frame_stats(times)
    longest = max(times)
    seen = "%d frames, %.1f s of frame times, longest frame %.2f s" % (summary["frames"], summary["seconds"],
                                                                      longest / 1000.0)
    enough = (summary["frames"] >= lab.LOG_RULE["min_frames"] and summary["seconds"] >= lab.LOG_RULE["min_seconds"]
              and longest < lab.LOG_RULE["max_frame_ms"])
    if "fake" in run_flags(run):
        # A fake run is RBENCH_FAKE_SPEED times shorter: its length says nothing about the real one.
        out.append(entry("lab.log", "pass", want, seen, "a fake run: its length is not judged"))
    else:
        out.append(entry("lab.log", "pass" if enough else "warn", want, seen,
                         "the frames between the recording's marks in presentmon-frames.csv"))
    return out


TIMED_CAP_SHARE_LIMIT = 0.5


def _timed_capture_warnings(results):
    """capture.presentation: what the analysis warned about in the frames of the recording (results.json
    capture_health.warnings), as a check, so that the checks and the report's verdict say the same."""
    health = results.get("capture_health") if isinstance(results, dict) else None
    warnings = [str(item) for item in (health.get("warnings") or []) if item] if isinstance(health, dict) else []
    want = "the frames reached the screen the same way for the whole recording"
    if not isinstance(health, dict):
        return []
    if not warnings:
        return [entry("capture.presentation", "pass", want, "nothing to remark", "results.json capture_health")]
    hint = ""
    if any("not displayed" in item or "present mode" in item for item in warnings) \
            and not any("another window" in item for item in warnings):
        hint = " (this is what switching to another window, or a window over the game, does)"
    return [entry("capture.presentation", "warn", want, "; ".join(warnings) + hint,
                  "results.json capture_health.warnings")]


def _timed_tone_entry(run):
    """timed.tones: whether the player could hear when the recording started and ended."""
    timed = run.get("timed") if isinstance(run.get("timed"), dict) else {}
    tones = timed.get("tones")
    want = "a tone at the start and at the end of the recording"
    if "fake" in run_flags(run):
        return [entry("timed.tones", "pass", want, "not played", "a fake run plays no tone")]
    if not isinstance(tones, dict):
        return []                               # a run made before tones were recorded
    silent = [name for name in ("start", "end") if tones.get(name) in (None, "none")]
    seen = "start: %s, end: %s" % (tones.get("start") or "not played", tones.get("end") or "not played")
    if silent:
        return [entry("timed.tones", "warn", want, seen,
                      "run.json timed.tones: no way to play a sound worked on this PC, so the player could not "
                      "hear the %s of the recording" % " and the ".join(silent))]
    return [entry("timed.tones", "pass", want, seen, "run.json timed.tones")]


def _timed_cap_entries(results, results_problem):
    """cap.frame_interval_share of a timed run. A played scene has easy moments in which a game reaches its 60 fps
    limit, so a share of frames at that limit is expected and only told; it warns when most frames were held at
    the limit, because then the limit and not the runner set the average."""
    want = "less than %d %% of the frames held at 60 fps (16.667 ms)" % round(TIMED_CAP_SHARE_LIMIT * 100)
    zones = results.get("zones") if isinstance(results, dict) else None
    zone = zones[0] if isinstance(zones, list) and zones and isinstance(zones[0], dict) else None
    share = (zone.get("diagnostics") or {}).get("frame_interval_share") if zone is not None and isinstance(
        zone.get("diagnostics"), dict) else None
    if not isinstance(share, (int, float)) or isinstance(share, bool):
        return [entry("cap.frame_interval_share", "unknown", want, "",
                      results_problem or "results.json has no diagnostics.frame_interval_share for the recording")]
    seen = "%.1f %% of frames at 16.667 ms" % (share * 100.0)
    if share >= TIMED_CAP_SHARE_LIMIT:
        return [entry("cap.frame_interval_share", "warn", want, seen,
                      "a 60 fps limit held most of the recording: its average says little about the runner's speed")]
    return [entry("cap.frame_interval_share", "pass", want, seen,
                  "results.json diagnostics.frame_interval_share: moments at a 60 fps limit are part of a played scene")]


def _timed_checks(run_dir, run, run_id, runner, preset_name):
    checks = []
    windows, windows_problem = _windows(run_dir, run, runner)
    checks.extend(_guarded("run", _run_entries, run, windows, windows_problem))
    results, results_problem = _load(os.path.join(run_dir, "results.json"))
    checks.extend(_guarded("timed", _timed_entries, run, results))
    standard = (run.get("timed") or {}).get("standard") if isinstance(run.get("timed"), dict) else None
    if isinstance(standard, dict) and standard.get("name") == "portwatch-lab":
        checks.extend(_guarded("lab", _lab_entries, run_dir, run))
    checks.extend(_guarded("capture", _capture_entries, run, results, results_problem))
    checks.extend(_guarded("capture", _timed_capture_warnings, results))
    checks.extend(_guarded("timed", _timed_tone_entry, run))
    checks.extend(_guarded("cap", _timed_cap_entries, results, results_problem))
    return _finish(run_dir, run_id, runner, preset_name, checks)


def _guarded(group, function, *arguments):
    """The entries of one group; a defect in a check becomes an `unknown` entry instead of stopping the others."""
    try:
        return list(function(*arguments))
    except Exception as error:  # a damaged input must never stop the report of the other groups
        return [entry("%s.error" % group, "unknown", "", "",
                      "the %s checks could not run: %s: %s" % (group, type(error).__name__, error))]


def verdict_of(checks):
    statuses = [item.get("status") for item in checks]
    if "fail" in statuses:
        return "invalid"
    if "warn" in statuses:
        return "valid_with_warnings"
    return "valid"


RX_NVPROFILE = re.compile(r"NVIDIA driver profile: (the shader heap setting is (not set|set)\b[^\n]*|[^\n]*)")
# advanced.runner_rights (design 2.4): "standard" starts the runner at Medium integrity; "inherit" gives it the app's
# own token, so any level is what the setting asked for (the level is still shown and compared as "runner rights").
EXPECTED_INTEGRITY = {"standard": ("medium", "low"), "inherit": ("low", "medium", "high", "system")}


def _record_entries(run, profile, log, kelvaroq):
    """The checks of the fields rbench-run-2 records: capture.backend, runner.integrity, runner.nvprofile,
    save.kind and hook.pack. An older run records none of them and gets none of these entries."""
    if run.get("schema") != "rbench-run-2":
        return []
    out = []
    capture = run.get("capture") if isinstance(run.get("capture"), dict) else {}
    backend = capture.get("backend")
    want = "PresentMon in this process (direct) or through the capture broker"
    if backend in ("direct", "broker"):
        seen = backend + (" %s" % capture["broker_version"] if backend == "broker" and capture.get("broker_version")
                          else "")
        out.append(entry("capture.backend", "pass", want, seen, "run.json capture.backend"))
    elif backend == "fake":
        out.append(entry("capture.backend", "warn", want, "fake", "synthetic frames: the run measures nothing"))
    else:
        out.append(entry("capture.backend", "unknown", want, str(backend or ""), "run.json records no capture backend"))

    runner = run.get("runner") if isinstance(run.get("runner"), dict) else {}
    machine = run.get("machine") if isinstance(run.get("machine"), dict) else {}
    if not kelvaroq:
        setting = runner.get("rights_setting") or "standard"
        integrity = runner.get("integrity")
        wanted = EXPECTED_INTEGRITY.get(setting, ())
        want = "the runner's rights as the setting asks (%s: %s integrity)" % (
            setting, "the app's" if setting == "inherit" else " or ".join(wanted) or "?")
        if not integrity:
            out.append(entry("runner.integrity", "unknown", want, "", "the runner's integrity level was not read"))
        else:
            evidence = "run.json runner.integrity, rights_setting %s" % setting
            if integrity not in wanted and is_fake(run):
                evidence += "; a fake run starts its stand-in runner with the app's own rights"
            out.append(entry("runner.integrity", "pass" if integrity in wanted else "warn", want,
                             "%s integrity" % integrity, evidence))
        want = "the runner's NVIDIA driver profile set (the shader heap setting)"
        found = log.find(RX_NVPROFILE) if log is not None and not log.problem else None
        recorded = runner.get("nvprofile")
        vendor = machine.get("gpu_vendor")
        if found and found.group(2) == "set":
            out.append(entry("runner.nvprofile", "pass", want, "set", log.line_at(found.start())))
        elif found:
            out.append(entry("runner.nvprofile", "warn", want, found.group(1), log.line_at(found.start())))
        elif recorded == "set":
            out.append(entry("runner.nvprofile", "pass", want, "set", "run.json runner.nvprofile"))
        elif recorded == "unset":
            out.append(entry("runner.nvprofile", "warn", want, "not set", "run.json runner.nvprofile"))
        elif vendor in ("amd", "intel"):
            out.append(entry("runner.nvprofile", "pass", "no NVIDIA driver profile on this card", vendor,
                             "run.json machine.gpu_vendor"))
        else:
            out.append(entry("runner.nvprofile", "unknown", want, str(recorded or ""),
                             "neither the log nor run.json says whether it is set"))

    save = run.get("save") if isinstance(run.get("save"), dict) else {}
    job = run.get("job") if isinstance(run.get("job"), dict) else {}
    parity = job.get("parity") == "kelvaroq"
    want = "the launcher runner's bundled save (the parity job with the launcher runner)" if parity else "a recorded save"
    kind, digest = save.get("kind"), save.get("sha256")
    if not kind:
        out.append(entry("save.kind", "unknown", want, "", "run.json records no save kind"))
    elif parity and kind != "kelvaroq-bundled":
        out.append(entry("save.kind", "fail", want, "%s save" % kind,
                         "the parity job ranks the runners against the launcher runner only from its bundled save"))
    else:
        out.append(entry("save.kind", "pass" if digest or kelvaroq else "warn", want,
                         "%s save%s" % (kind, ", sha256 %s" % str(digest)[:12] if digest else ""),
                         "run.json save" if digest or kelvaroq else "run.json records no hash of the save"))

    pack = run.get("hook_pack") if isinstance(run.get("hook_pack"), dict) else {}
    vendor_block = run.get("vendor") if isinstance(run.get("vendor"), dict) else {}
    want = "the verified hook pack hosted the flight"
    hook = pack.get("hook_sha256") or vendor_block.get("hook_sha256")
    plugin = pack.get("plugin_sha256") or vendor_block.get("plugin_sha256")
    if kelvaroq or pack.get("kelvaroq_own"):
        out.append(entry("hook.pack", "pass", "the launcher runner's own hook and plugin", "the launcher runner's own",
                         "a comparison names this as a caveat"))
    elif pack.get("fake") or backend == "fake" or "fake" in (run.get("flags") or []):
        out.append(entry("hook.pack", "warn", want, "none (fake run)", "a fake run stages no hook pack"))
    elif hook and plugin:
        seen = "hook pack %s" % pack["version"] if pack.get("version") is not None else "hook pack"
        out.append(entry("hook.pack", "pass", want, "%s (%s), hook %s, plugin %s" % (
            seen, pack.get("provider") or run.get("provider") or "?", str(hook)[:12], str(plugin)[:12]),
            "run.json hook_pack"))
    else:
        out.append(entry("hook.pack", "unknown", want, "", "run.json records no hook or plugin hash"))
    return out


def _title_entries(run_dir, run, record, preset, runner, prefix=None):
    """The title's own settings (gamesettings.py): the pins the preset names, the title's start values,
    the settings.xml it could load, and the settings profile container. runner: the run's profile."""
    expect = presets.runner_expect(preset, runner, prefix)
    expected = expect.get("title_settings") or {}
    out = []
    if expected:
        want = ", ".join("%s=%s" % item for item in expected.items())
        status, observed, evidence = gamesettings.check_expected(record, expected)
        out.append(entry("title.settings", status, want, observed, evidence))
    console = str(expect.get("console") or preset.get("console") or "")
    status, observed, evidence = gamesettings.check_console_preset(record, console)
    out.append(entry("title.console_preset", status, "the title's own start values of %s" % console, observed,
                     evidence))
    status, observed, evidence = gamesettings.check_settings_file(record, expected)
    want = ("every field of the settings.xml the title could load that a runner option sets is pinned or at its "
            "Series X value" if runner == "kelvaroq" else "no settings.xml written by the title during the run")
    out.append(entry("title.settings_file", status, want, observed, evidence))
    applied = gamesettings.check_file_applied(record, expected)
    if applied is not None:
        status, observed, evidence = applied
        out.append(entry("title.file_applied", status, "the settings.xml in the data folder changes nothing in force",
                         observed, evidence))
    status, observed, evidence = gamesettings.check_profile_container(run_dir, run)
    out.append(entry("title.profile_container", status, gamesettings.PROFILE_WANT, observed, evidence))
    status, want, observed, evidence = gamesettings.check_temporal_aa(gamesettings.temporal_aa(run_dir, record),
                                                                      expected)
    out.append(entry("title.temporal_aa", status, want, observed, evidence))
    return out


def _finish(run_dir, run_id, runner, preset_name, checks, title_settings=None):
    unknown = [item for item in checks if item["status"] == "unknown"]
    if unknown:
        names = ["%s (%s)" % (item["id"], item["scope"]) if item["scope"] != "run" else item["id"] for item in unknown]
        checks.append(entry("evidence.unknown", "warn", "every check finds its evidence",
                            "%d check(s) could not find their evidence" % len(unknown), ", ".join(names)))
    # Every check that did not pass also says so in plain words (plainwords.py); the proof stays as it is.
    for item in checks:
        if item.get("status") != "pass":
            try:
                item.update(plainwords.plain(item))
            except Exception:                           # words are an extra: the check stands without them
                pass
    counts = dict((status, sum(1 for item in checks if item["status"] == status))
                  for status in ("pass", "warn", "fail", "unknown"))
    result = {"schema": SCHEMA, "run": run_id, "runner": runner, "preset": preset_name, "checks": checks,
              "counts": counts, "verdict": verdict_of(checks)}
    if title_settings is not None:
        result["title_settings"] = title_settings
    path = os.path.join(run_dir, "checks.json")
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=1, ensure_ascii=True)
        handle.write("\n")
    fileio.replace(temporary, path)
    return result


def run_checks(run_dir):
    """Check the run in `run_dir`, write its checks.json and return the same dict.

    Reads run.json, results.json, the events file, runner.log (the files of <run>\\kelvaroq\\
    for Kelvaroq) and the camera CSVs. A missing or damaged input never raises: the checks
    that needed it answer `unknown`. Only a run folder that cannot be written raises OSError.
    """
    run_dir = os.path.abspath(run_dir)
    run, problem = _load(os.path.join(run_dir, "run.json"))
    if run is None:
        return _finish(run_dir, os.path.basename(run_dir), None, None,
                       [entry("run.record", "fail", "a readable run.json", "", problem)])
    run_id = run.get("id") or os.path.basename(run_dir)
    runner = (run.get("runner") or {}).get("name") if isinstance(run.get("runner"), dict) else None
    preset_name = (run.get("preset") or {}).get("name") if isinstance(run.get("preset"), dict) else None
    if is_timed(run):
        return _timed_checks(run_dir, run, run_id, runner, preset_name)
    # Dispatch on the profile (and the prefix), not the name: my-alder is a alder, tequila a larp-generic.
    profile, prefix = runners.profile_of_run(run)
    kelvaroq = profile == "kelvaroq" or runner == "kelvaroq"
    family = not kelvaroq and profile in presets.PROFILE_NAMES
    place = "kelvaroq" if kelvaroq else runner          # where the run's files are (Kelvaroq's own folder)
    checks = []
    windows, windows_problem = _windows(run_dir, run, place)
    checks.extend(_guarded("run", _run_entries, run, windows, windows_problem))
    if kelvaroq:
        checks.extend(_guarded("run", _kelvaroq_own_entries, run_dir))

    log = logcheck.read_log(os.path.join(run_dir, "runner.log")) if family else None
    checks.extend(_guarded("run", _record_entries, run, profile, log, kelvaroq))
    preset = None
    try:
        preset = presets.load_preset(preset_name)
    except presets.PresetError as error:
        checks.append(entry("conditions.preset", "unknown", "the preset of the run", "", str(error)))
    if preset is not None:
        record = run.get("preset") if isinstance(run.get("preset"), dict) else {}
        recorded = record.get("sha256")
        if recorded and str(recorded).lower() != preset["sha256"].lower():
            # What counts is what the preset sets, not the wording of its notes or title (review contracts-2).
            content = presets.recorded_content(record, preset)
            now = preset.get("content_sha256") or presets.content_sha256(preset)
            if content is None:
                checks.append(entry("conditions.preset", "warn", "the preset as it was at the run",
                                    "the file has changed since; whether what it sets changed is not known",
                                    "run.json preset sha256 %s, file now %s" % (str(recorded)[:12],
                                                                                 preset["sha256"][:12])))
            elif content != now:
                checks.append(entry("conditions.preset", "warn", "the preset as it was at the run",
                                    "what the preset sets has changed since",
                                    "run.json preset content sha256 %s, file now %s (file sha256 %s, now %s)"
                                    % (content[:12], now[:12], str(recorded)[:12], preset["sha256"][:12])))
        if kelvaroq:
            checks.extend(_guarded("conditions", logcheck.kelvaroq_conditions, run_dir, preset, run))
        elif log is not None:
            checks.extend(_guarded("conditions", logcheck.source_conditions, log, profile, preset, run, prefix))
        else:
            checks.append(entry("conditions.runner", "unknown", "a runner of a known profile", str(runner),
                                "run.json names no runner profile rbench knows"))

    title_settings = None
    expect_as = "kelvaroq" if kelvaroq else profile if family else None
    try:
        record = gamesettings.run_record(run_dir, place, log)
        pins = presets.runner_expect(preset, expect_as, prefix).get("title_settings") \
            if preset is not None and expect_as else (preset or {}).get("expect", {}).get("title_settings")
        title_settings = gamesettings.summary(record, pins)
        title_settings["temporal_aa"] = gamesettings.temporal_aa(run_dir, record)
        if preset is not None and expect_as:
            checks.extend(_guarded("title", _title_entries, run_dir, run, record, preset, expect_as, prefix))
    except Exception as error:  # a damaged settings file must not stop the other checks
        checks.append(entry("title.error", "unknown", "", "",
                            "the title's settings could not be read: %s: %s" % (type(error).__name__, error)))

    clock = logcheck.Clock(run)
    if kelvaroq:
        checks.extend(_guarded("clean", logcheck.kelvaroq_cleanliness, run_dir, windows, clock))
    elif log is not None:
        checks.extend(_guarded("clean", logcheck.cleanliness, log, profile, windows, clock))

    route_name = (run.get("route") or {}).get("name") if isinstance(run.get("route"), dict) else None
    route, route_problem = _load_route(route_name or "virage-reference")
    checks.extend(_guarded("camera", _camera_entries, run_dir, place, windows, route, route_problem,
                           fake_speed(run)))

    results, results_problem = _load(os.path.join(run_dir, "results.json"))
    checks.extend(_guarded("capture", _capture_entries, run, results, results_problem))
    frame_rate = RESULTS_FRAME_RATE
    if preset is not None:
        frame_rate = (presets.runner_expect(preset, expect_as, prefix) if expect_as
                      else preset.get("expect") or {}).get("frame_rate", RESULTS_FRAME_RATE)
    checks.extend(_guarded("cap", _cap_entries, results, results_problem, frame_rate))
    return _finish(run_dir, run_id, runner, preset_name, checks, title_settings)
