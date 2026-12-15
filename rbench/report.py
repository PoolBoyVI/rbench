"""report.md of one run, and the side-by-side comparison of several runs.

Both are written for a reader who was not there: every figure comes with what
it is, and nothing is called a result unless the run it comes from is valid.
"""
import hashlib
import json
import os

from rbench import display, gamesettings

REPORT_NAME = "report.md"

# Two identical cold Kelvaroq runs on the PC this tool was built on differed by up to 2.3 % in a
# zone's mean frame rate (8.2 % in a zone where one run had a single long freeze); Kelvaroq states
# up to 3 % between two cold runs. A lead below this is not called.
NOISE_FPS_PERCENT = 3.0
# The median frame time of those identical runs differed by up to 2.1 %; a single freeze does not move it. A lead
# needs the median as well, so that one long frame cannot make one.
NOISE_MEDIAN_PERCENT = 3.0
NOISE_TEXT = ("Two identical runs of the same runner on this PC differed by up to 2.3 %% in a zone's mean frame rate, "
              "and by 8.2 %% in a zone where one of them had a single long freeze; a lead of less than %.0f %% is "
              "therefore not called, and a lead also needs a median frame time at least %.0f %% shorter than the "
              "runner-up's (the medians of those runs differed by up to 2.1 %%, and a freeze does not move them). "
              "Lows, high percentiles and stutter counts moved by tens of percent between those identical runs: they "
              "are shown as information and never decide who is fastest."
              % (NOISE_FPS_PERCENT, NOISE_MEDIAN_PERCENT))

VERDICT_WORDS = {
    "valid": "VALID",
    "valid_with_warnings": "VALID, WITH WARNINGS",
    "invalid": "INVALID",
    "not_checked": "NOT CHECKED",
}
FAILURE_WORDS = {
    "hook_inert": "the script hook stayed inert in the runner",
    "hook_timeout": "the script hook did not come up in time",
    "startup_timeout": "the game did not reach the open world in time",
    "scenario_error": "the flight plugin reported an error",
    "runner_exited": "the runner ended before the flight was over",
    "runner_stalled": "the runner wrote nothing to its log for a minute",
    "foreign_process": "another runner or engine was started on the PC during the run",
}
FLAG_WORDS = {
    "not_quiet": "the PC was busy when the run began (flag not_quiet)",
    "runner_killed": "the runner did not close by itself after the flight and was ended (flag runner_killed)",
    "no_profile_container": "the game's settings profile container was not in the run's data folder, so the game "
                            "may have shown its first-run setup and the accept presses may have clicked through it; "
                            "its profile options were not those of the other runs (flag no_profile_container)",
    "fake": "this run used the fake runner: it tests the tool and measures nothing (flag fake)",
    "dry_run": "a dry run: nothing was started (flag dry_run)",
    "capture_aborted": "the frame capture was ended without its regular stop (flag capture_aborted)",
    "capture_failed": "the frame capture did not stop cleanly (flag capture_failed)",
    "capture_problems": "the frame capture reported problems when it stopped (flag capture_problems)",
    "capture_stop_failed": "the frame capture did not stop cleanly (flag capture_stop_failed)",
    "no_capture": "there is no frame capture of this run (flag no_capture)",
    "cleanup_error": "a step of the clean-up failed; see harness.log (flag cleanup_error)",
    "analysis_failed": "the analysis failed; see harness.log (flag analysis_failed)",
    "checks_failed": "the checks failed to run; see harness.log (flag checks_failed)",
    "report_failed": "an earlier report could not be written (flag report_failed)",
    "analysis_interrupted": "the analysis was interrupted (flag analysis_interrupted)",
    "session_finish_missing": "the flight plugin wrote no end-of-session line after the last flight "
                              "(flag session_finish_missing)",
    "not_foreground": "the runner's window could not be brought to the front (flag not_foreground)",
    "lost_foreground": "the runner's window was not in front during a flight (flag lost_foreground)",
    "engine_not_foreground": "Kelvaroq's engine window was not in front during the run (flag engine_not_foreground)",
    "build_during_run": "a build (cargo or rustc) ran during the run (flag build_during_run)",
    "stopped_by_command": "the run was ended by bench.py stop (flag stopped_by_command)",
    "scenario_error": "the flight plugin reported an error (flag scenario_error)",
    "engine_pid_unknown": "Kelvaroq's engine process could not be identified for the frame capture "
                          "(flag engine_pid_unknown)",
    "kelvaroq_matrix_job": "Kelvaroq ran its settings as a job of several games and one of them was imported "
                           "(flag kelvaroq_matrix_job)",
    "kelvaroq_panel_shown": "Kelvaroq drew its performance panel over the measured pictures; the source runners "
                            "draw nothing (flag kelvaroq_panel_shown)",
    "kelvaroq_profile_absent": "the Kelvaroq profile the preset names is not saved, so its settings went in by --set "
                               "(flag kelvaroq_profile_absent)",
    "kelvaroq_profile_differs": "the Kelvaroq profile the preset names holds other values, so its settings went in "
                                "by --set (flag kelvaroq_profile_differs)",
    "kelvaroq_settings_differ": "Kelvaroq applied other values than asked (flag kelvaroq_settings_differ)",
    "kelvaroq_import_incomplete": "files of Kelvaroq's run folder could not be imported (flag kelvaroq_import_incomplete)",
    "kelvaroq_folder_guessed": "Kelvaroq's run folder was found as the newest new folder, not from its result line "
                               "(flag kelvaroq_folder_guessed)",
    "kelvaroq_plan_unreadable": "Kelvaroq's plan could not be read; the passes come from its events "
                                "(flag kelvaroq_plan_unreadable)",
    "kelvaroq_warm_by_separate_game": "the warm lap was an earlier game of Kelvaroq's job, not a lap of the same game "
                                      "(flag kelvaroq_warm_by_separate_game)",
    "kelvaroq_no_warm_game": "a warm lap was asked for but Kelvaroq's job had no earlier game "
                             "(flag kelvaroq_no_warm_game)",
    "kelvaroq_stop_requested": "Kelvaroq was asked to stop (flag kelvaroq_stop_requested)",
    "kelvaroq_cli_killed": "kelvaroq-cli had to be ended by force (flag kelvaroq_cli_killed)",
    "kelvaroq_after_earlier_game": "the imported Kelvaroq game followed an earlier game of the same job, so it was "
                                   "not flown cold as the source runners' first session is "
                                   "(flag kelvaroq_after_earlier_game)",
    "kelvaroq_game_not_complete": "Kelvaroq itself did not accept the game that was imported "
                                  "(flag kelvaroq_game_not_complete)",
    "harness_gone": "the harness ended without its clean-up; the next run found its lock "
                    "(flag harness_gone)",
    "settings_xml_given": "an experiment: a settings.xml of the game was put into the data folder before the "
                          "start (bench.py run --settings-xml); not a run to compare (flag settings_xml_given)",
    display.FLAG_NOT_SHOWN: "%s (flag %s)" % (display.FLAG_WORDS[display.FLAG_NOT_SHOWN], display.FLAG_NOT_SHOWN),
    display.FLAG_LID_CHANGED: "%s (flag %s)" % (display.FLAG_WORDS[display.FLAG_LID_CHANGED],
                                                display.FLAG_LID_CHANGED),
}
CHECK_GROUPS = {
    "conditions": "rendering conditions", "condition": "rendering conditions",
    "clean": "clean flight", "cleanliness": "clean flight",
    "camera": "camera path", "capture": "frame capture", "cap": "frame-rate cap",
    "title": "the game's own settings",
}
FIGURE_HEADER = ["Zone", "Seconds", "Frames", "FPS", "1% low", "0.1% low", "p50 ms", "p95 ms", "p99 ms",
                 "p99.9 ms", "Over 100 ms", "Worst ms"]
# What must be equal for runs to be ranked against each other. Each field is a condition that changes the work a
# runner does or the speed of the PC: the hook that hosts the flight, the display mode, the power source and plan,
# the laptop's lid (a closed laptop cools differently), anything drawn over the measured pictures, whether the
# game's own settings in force are proven to be the pins and the Series X values, and the title's temporal
# anti-aliasing field.
KEY_FIELDS = ("route", "zones", "preset", "save", "profile container", "hook", "graphics card", "graphics driver",
              "display", "power", "lid", "drawn over the picture", "game settings in force", "title temporal AA",
              "tool version", "frame source")


def _load_json(path):
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _dicts(value):
    return [item for item in _list(value) if isinstance(item, dict)]


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fmt(value, digits=2):
    if not _is_number(value):
        return "-"
    if isinstance(value, int):
        return str(value)
    return "%.*f" % (digits, value)


def _percent(value, digits=1):
    return "-" if not _is_number(value) else "%.*f %%" % (digits, 100.0 * value)


def _signed_percent(value, digits=2):
    if not _is_number(value):
        return "-"
    text = "%+.*f" % (digits, 100.0 * value)
    if float(text) == 0.0:
        text = text[1:]
    return text + " %"


def _yes_no(value):
    return "yes" if value is True else ("NO" if value is False else "not known")


def _cell(text):
    return str(text).replace("|", "/").replace("\r", " ").replace("\n", " ")


def _table(header, rows):
    lines = ["| " + " | ".join(_cell(item) for item in header) + " |",
             "|" + "|".join(" --- " for _ in header) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(_cell(item) for item in row) + " |")
    return lines


def _zone_label(entry):
    name = entry.get("name") or ""
    if entry.get("zone") is not None:
        return ("%s %s" % (entry["zone"], name)).strip()
    return ("pass %s %s" % (entry.get("pass"), name)).strip()


def _run_id(item):
    return str(_dict(item["run"]).get("id") or _dict(item["results"]).get("run")
               or os.path.basename(os.path.normpath(item["dir"])))


def _date_words(run):
    return str(_dict(run).get("created_utc") or "not recorded").replace("T", " ").replace("Z", " UTC")


def load_run(run_dir):
    """The three files of a run folder, each None when absent or unreadable."""
    return {
        "dir": run_dir,
        "run": _load_json(os.path.join(run_dir, "run.json")),
        "results": _load_json(os.path.join(run_dir, "results.json")),
        "checks": _load_json(os.path.join(run_dir, "checks.json")),
    }


def _checks_by_status(checks):
    grouped = {"pass": [], "warn": [], "fail": [], "unknown": []}
    for check in _list(_dict(checks).get("checks")):
        if isinstance(check, dict):
            grouped.setdefault(str(check.get("status")), []).append(check)
    return grouped


def validity(run, results, checks):
    """The verdict on one run and the reasons for it.

    {"verdict": "valid" | "valid_with_warnings" | "invalid" | "not_checked",
     "reasons": [...], "warnings": [...], "complete": bool}

    invalid: a check failed, the capture is not healthy, or the run has no figures.
    not_checked: nothing is known to be wrong, but checks.json is absent.
    complete says whether the run ended as complete and every planned measured pass has figures.
    """
    reasons, warnings = [], []
    run = _dict(run)
    status = run.get("status")
    failure = _dict(run.get("failure"))
    if not run:
        reasons.append("run.json is missing or unreadable: what was run is not known")
    if status in ("failed", "aborted"):
        code = failure.get("code")
        words = FAILURE_WORDS.get(code, code or "no reason recorded")
        detail = (" (%s)" % failure.get("detail")) if failure.get("detail") else ""
        reasons.append("the run %s: %s%s" % ("was aborted" if status == "aborted" else "failed", words, detail))
    if "not_quiet" in _list(run.get("flags")):
        warnings.append(FLAG_WORDS["not_quiet"])
    shown_reasons, shown_warnings = display.verdict_notes(run)
    reasons.extend(shown_reasons)
    warnings.extend(shown_warnings)
    planned = [item for item in _list(run.get("passes")) if isinstance(item, dict) and item.get("measured", True)]
    zones = []
    if results is None:
        reasons.append("results.json is missing or unreadable: the run has not been analysed")
    else:
        zones = _dicts(results.get("zones"))
        health = _dict(results.get("capture_health"))
        if not zones:
            reasons.append("no measured pass has figures")
        if health.get("ok") is not True:
            problems = _list(health.get("problems"))
            reasons.append("the frame capture is not healthy: %s"
                           % ("; ".join(str(item) for item in problems) if problems else "no health record"))
        if health.get("fake"):
            warnings.append("the frames are synthetic (FakeCapture): this run tests the tool and measures nothing")
        warnings.extend(str(item) for item in _list(health.get("warnings")))
        warnings.extend("the run's files: %s" % item for item in _list(results.get("problems")))
        if _dict(results.get("cross_check")).get("agree") is False:
            warnings.append("the outside capture and Kelvaroq's own frame count do not agree")
        if _dict(_dict(results.get("kelvaroq_own")).get("stats_check")).get("exact") is False:
            warnings.append("our statistics do not reproduce Kelvaroq's own figures from its own frame file")
        own_status = _dict(results.get("kelvaroq_own")).get("status")
        if own_status not in (None, "complete"):
            failure_text = _dict(results.get("kelvaroq_own")).get("failure")
            reasons.append("Kelvaroq itself did not accept the game it played (its status %s%s): its figures are no "
                           "measurement" % (own_status, (", failure %s" % json.dumps(failure_text, sort_keys=True))
                                            if failure_text else ""))
    complete = bool(planned) and len(zones) >= len(planned) and status == "complete"
    if zones and not complete and status not in ("failed", "aborted"):
        warnings.append("the run is not complete: %d of %d measured passes have figures" % (len(zones), len(planned)))
    if checks is not None:
        grouped = _checks_by_status(checks)
        checks_verdict = checks.get("verdict")
        if checks_verdict not in ("valid", "valid_with_warnings", "invalid"):
            checks_verdict = "invalid" if grouped["fail"] else ("valid_with_warnings" if grouped["warn"] else "valid")
        if checks_verdict == "invalid":
            reasons.append("%d check(s) failed" % len(grouped["fail"]) if grouped["fail"]
                           else "checks.json gives the verdict invalid")
        elif checks_verdict == "valid_with_warnings":
            warnings.append("%d check(s) gave a warning" % len(grouped["warn"]) if grouped["warn"]
                            else "checks.json gives the verdict valid_with_warnings")
    if reasons:
        verdict = "invalid"
    elif checks is None:
        verdict = "not_checked"
        reasons.append("checks.json is absent: the checks that prove the run was fair have not been run")
    elif warnings:
        verdict = "valid_with_warnings"
    else:
        verdict = "valid"
    return {"verdict": verdict, "reasons": reasons, "warnings": warnings, "complete": complete}


def _load_preset(name):
    try:
        from rbench import presets
        loaded = presets.load_preset(name)
        if isinstance(loaded, dict):
            return loaded
    except Exception:
        pass
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "presets", "%s.json" % name)
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
        loaded = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(loaded, dict):
        return None
    loaded.setdefault("sha256", hashlib.sha256(raw).hexdigest())
    return loaded


def _preset_words(run):
    """(text, note): the preset in words, from the preset file when it can be read."""
    preset = _dict(_dict(run).get("preset"))
    name = preset.get("name")
    if not isinstance(name, str) or not name or not name.replace("-", "").replace("_", "").isalnum():
        return ("not recorded" if not name else str(name)), None
    loaded = _load_preset(name)
    if loaded is None:
        return "%s (its description could not be read from the presets folder)" % name, None
    text = "%s: %s" % (name, loaded.get("title") or "no title")
    expect = _dict(loaded.get("expect"))
    if expect:
        text += " (%s)" % ", ".join("%s %s" % (str(key).replace("_", " "), expect[key]) for key in expect)
    recorded = str(preset.get("sha256") or "").lower()
    current = str(loaded.get("sha256") or "").lower()
    if recorded and current and recorded != current:
        return text, "the preset file has changed since this run; the words above describe today's file"
    return text, None


def _runner_words(run):
    runner = _dict(_dict(run).get("runner"))
    text = str(runner.get("name") or "not recorded")
    if runner.get("version"):
        text += " %s" % runner["version"]
    if runner.get("source_commit"):
        text += " (source commit %s)" % runner["source_commit"]
    return text


def _route_words(run):
    route = _dict(_dict(run).get("route"))
    zones = _list(route.get("zones"))
    text = str(route.get("name") or "not recorded")
    if zones:
        text += ", zone%s %s" % ("" if len(zones) == 1 else "s", ", ".join(str(zone) for zone in zones))
    return text + "; warm lap before the measured lap: %s" % ("yes" if route.get("warm_lap") else "no")


def _figure_rows(zones):
    rows = []
    for entry in zones:
        rows.append([_zone_label(entry), _fmt(entry.get("window_s")), _fmt(entry.get("samples")),
                     _fmt(entry.get("fps_mean")), _fmt(entry.get("low_1pct_fps")), _fmt(entry.get("low_0_1pct_fps")),
                     _fmt(entry.get("frametime_p50_ms")), _fmt(entry.get("frametime_p95_ms")),
                     _fmt(entry.get("frametime_p99_ms")), _fmt(entry.get("frametime_p99_9_ms")),
                     _fmt(entry.get("frames_over_100ms")), _fmt(entry.get("worst_frame_ms"))])
    return rows


def _check_sentence(check, passes):
    identifier = str(check.get("id") or "check without a name")
    group, _, item = identifier.partition(".")
    words = CHECK_GROUPS.get(group)
    if words and item:
        subject = "%s: %s" % (words, item.replace("_", " ").replace(".", ", "))
    else:
        subject = words or identifier
    scope = str(check.get("scope") or "run")
    where = "whole run"
    if scope.startswith("pass:"):
        number = scope[5:]
        where = "pass %s" % number
        for entry in passes:
            if isinstance(entry, dict) and str(entry.get("pass")) == number:
                where = "pass %s (%s)" % (number, ("zone %s %s" % (entry.get("zone"), entry.get("name") or "")).strip())
    text = "%s, %s" % (subject[:1].upper() + subject[1:], where)
    expected, observed = check.get("expected"), check.get("observed")
    if expected not in (None, "") or observed not in (None, ""):
        text += ": expected %s, found %s" % (expected if expected not in (None, "") else "(nothing stated)",
                                             observed if observed not in (None, "") else "(nothing)")
    if check.get("evidence"):
        text += ". Evidence: `%s`" % str(check["evidence"]).replace("`", "'")[:300]
    return "%s [%s]" % (text, identifier)


def _checks_section(checks, run):
    lines = ["## Checks", ""]
    if checks is None:
        lines.append("There is no checks.json in the run folder, so this section is left out: "
                     "the checks that prove the rendering conditions, the clean flight and the camera path "
                     "have not been run for this run.")
        return lines
    grouped = _checks_by_status(checks)
    total = sum(len(items) for items in grouped.values())
    lines.append("%d check(s): %d passed, %d warning(s), %d failed, %d could not be decided."
                 % (total, len(grouped["pass"]), len(grouped["warn"]), len(grouped["fail"]), len(grouped["unknown"])))
    passes = _list(_dict(run).get("passes"))
    titles = [("fail", "Failed"), ("warn", "Warnings"),
              ("unknown", "Could not be decided (the log has no line that could tell)")]
    titles += [(key, "With the unexpected status '%s'" % key) for key in grouped
               if key not in ("pass", "warn", "fail", "unknown")]
    for status, title in titles:
        if grouped[status]:
            lines.extend(["", "%s:" % title, ""])
            lines.extend("- %s" % _check_sentence(check, passes) for check in grouped[status])
    return lines


def _capture_section(results, run):
    health = _dict(_dict(results).get("capture_health"))
    record = _dict(_dict(run).get("capture"))
    lines = ["## Frame capture", ""]
    if not health:
        lines.append("No health record: the run has not been analysed.")
        return lines
    lines.extend(["Health: **%s**." % ("good" if health.get("ok") is True else "NOT GOOD"), ""])
    lines.append("- Tool: %s; exit code %s, stop command %s."
                 % (record.get("tool") or "not recorded", _fmt(health.get("capture_exit")), _fmt(health.get("stop_exit"))))
    lines.append("- Lost by the trace session: %s events, %s buffers, %s real-time buffers (- means not read)."
                 % (_fmt(health.get("events_lost")), _fmt(health.get("buffers_lost")),
                    _fmt(health.get("realtime_buffers_lost"))))
    lines.append("- Rows used: %s of %s in the file, from process %s (%s), on %s swap chain(s)."
                 % (_fmt(health.get("rows")), _fmt(health.get("rows_total")), health.get("process_id"),
                    ", ".join(str(item) for item in _list(health.get("applications"))) or "no application name",
                    _fmt(health.get("swap_chains"))))
    lines.append("- Time stamps strictly increasing: %s; stamps agree with msBetweenPresents: %s."
                 % (_yes_no(health.get("qpc_monotonic")), _yes_no(health.get("ms_between_presents_consistent"))))
    lines.append("- Covers the flight: first row %s s before the first flight mark (%s), "
                 "last row %s s after the last finish mark (%s)."
                 % (_fmt(health.get("first_row_before_first_marker_s"), 1), _yes_no(health.get("covers_first_marker")),
                    _fmt(health.get("last_row_after_last_marker_s"), 1), _yes_no(health.get("covers_last_marker"))))
    for title, key in (("Problems", "problems"), ("Warnings", "warnings"), ("Notes", "notes")):
        items = _list(health.get(key))
        if items:
            lines.extend(["", "%s:" % title, ""])
            lines.extend("- %s" % item for item in items)
    return lines


def _presentation_section(results):
    zones = _dicts(_dict(results).get("zones"))
    if not zones:
        return []
    rows = []
    for entry in zones:
        diagnostics = _dict(entry.get("diagnostics"))
        rows.append([_zone_label(entry), _percent(diagnostics.get("dropped_share")),
                     "; ".join(str(item) for item in _list(diagnostics.get("present_modes"))) or "-",
                     ", ".join("yes" if item else "no" for item in _list(diagnostics.get("allows_tearing"))) or "-",
                     _percent(diagnostics.get("frame_interval_share")),
                     _fmt(diagnostics.get("gpu_active_p50_ms")), _fmt(diagnostics.get("in_present_p50_ms"))])
    interval = _fmt(_dict(results).get("frame_interval_ms"), 3)
    lines = ["## How the frames reached the screen", ""]
    lines.extend(_table(["Zone", "Flagged not displayed", "Present mode", "Tearing allowed",
                         "Frames at %s ms" % interval, "GPU active p50 ms", "In Present call p50 ms"], rows))
    lines.extend(["", "These columns are information, never a filter: every present counts as a frame. A large share "
                  "flagged as not displayed means the picture may not have been on screen. A large share of frames at "
                  "%s ms means the title's 60 fps limit, not the runner, set the frame rate." % interval])
    return lines


def _kelvaroq_section(results):
    own = _dict(_dict(results).get("kelvaroq_own"))
    cross = _dict(_dict(results).get("cross_check"))
    if not own and not cross:
        return []
    lines = ["## Our figures beside Kelvaroq's own", ""]
    if own:
        lines.extend(["Ours come from PresentMon, an outside capture. Kelvaroq's come from the engine's own count of "
                      "its presents (Kelvaroq %s, its result status: %s)."
                      % (own.get("launcher") or "version not recorded", own.get("status") or "not recorded"), ""])
        rows = []
        for item in _dicts(own.get("zones")) + [dict(_dict(own.get("overall")), zone="All zones", name="(pooled)")]:
            ours, theirs = _dict(item.get("ours")), _dict(item.get("kelvaroq"))
            relative = _dict(item.get("relative_difference"))
            rows.append([_zone_label(item), _fmt(ours.get("fps_mean")), _fmt(theirs.get("fps_mean")),
                         _signed_percent(relative.get("fps_mean")),
                         _fmt(ours.get("frametime_p50_ms")), _fmt(theirs.get("frametime_p50_ms")),
                         _signed_percent(relative.get("frametime_p50_ms")),
                         _fmt(ours.get("low_1pct_fps")), _fmt(theirs.get("low_1pct_fps")),
                         _signed_percent(relative.get("low_1pct_fps")),
                         _fmt(ours.get("samples")), _fmt(theirs.get("samples"))])
        lines.extend(_table(["Zone", "FPS ours", "FPS Kelvaroq", "Difference", "p50 ms ours", "p50 ms Kelvaroq",
                             "Difference", "1% low ours", "1% low Kelvaroq", "Difference", "Frames ours",
                             "Frames Kelvaroq"], rows))
        mean = _dict(own.get("fps_mean_of_zones"))
        lines.extend(["", "Mean of the zones' FPS: ours %s, Kelvaroq's %s (%s)."
                      % (_fmt(mean.get("ours")), _fmt(mean.get("kelvaroq")),
                         _signed_percent(mean.get("relative_difference")))])
        check = _dict(own.get("stats_check"))
        if check.get("exact") is True:
            lines.append("Same arithmetic: our statistics applied to Kelvaroq's own frame file give Kelvaroq's own "
                         "figures exactly (%s values compared, largest deviation 0)." % _fmt(check.get("values_compared")))
        elif check.get("exact") is False:
            lines.append("**Our statistics applied to Kelvaroq's own frame file do NOT give Kelvaroq's figures** "
                         "(%s values compared, largest relative deviation %s): the two sets of figures are not "
                         "the same kind of number."
                         % (_fmt(check.get("values_compared")), _fmt(check.get("largest_relative_error"), 6)))
        if check.get("note"):
            lines.append("Note: %s." % check["note"])
        for note in _list(own.get("notes")):
            lines.append("Note: %s." % note)
    if cross:
        lines.extend(["", "Cross-check of the outside capture against the engine's own frame file, inside each "
                      "measured window:", ""])
        rows = []
        for item in _dicts(cross.get("zones")):
            offset = _dict(item.get("stamp_offset_ms"))
            difference = _dict(item.get("frametime_difference_ms"))
            rows.append([_zone_label(item), _fmt(item.get("presentmon_presents")), _fmt(item.get("kelvaroq_presents")),
                         _fmt(item.get("matched")),
                         "%s / %s" % (_fmt(item.get("only_presentmon")), _fmt(item.get("only_kelvaroq"))),
                         _fmt(offset.get("median"), 3),
                         "%s / %s" % (_fmt(difference.get("median_abs"), 3), _fmt(difference.get("max_abs"), 3)),
                         _signed_percent(_dict(item.get("fps_mean")).get("relative_difference"), 3),
                         "yes" if item.get("agree") else "NO"])
        if rows:
            lines.extend(_table(["Zone", "Presents PresentMon", "Presents engine", "Paired",
                                 "Only PresentMon / only engine", "Stamp offset ms (median)",
                                 "Frame-time difference ms (median / largest)", "FPS difference", "Agree"], rows))
            lines.append("")
        if cross.get("agree") is True:
            lines.append("The outside capture and the engine's own count agree (%s)." % cross.get("criteria"))
        elif cross.get("agree") is False:
            lines.append("**The outside capture and the engine's own count do NOT agree** (%s)." % cross.get("criteria"))
        for note in _list(cross.get("notes")):
            lines.append("Note: %s." % note)
    return lines


def _facts(run, results):
    run, results = _dict(run), _dict(results)
    machine = _dict(run.get("machine"))
    planned = [item for item in _list(run.get("passes")) if isinstance(item, dict) and item.get("measured", True)]
    outcome = "%s: %d of %d measured passes have figures" % (run.get("status") or "status not recorded",
                                                             len(_dicts(results.get("zones"))), len(planned))
    failure = _dict(run.get("failure"))
    if failure:
        outcome += "; %s" % FAILURE_WORDS.get(failure.get("code"), failure.get("code") or "failure without a code")
        if failure.get("detail"):
            outcome += " (%s)" % failure["detail"]
    preset_text, preset_note = _preset_words(run)
    if machine.get("on_battery") is True:
        power = "on battery"
    elif machine.get("on_battery") is False:
        power = "on mains"
    else:
        power = "power source not recorded"
    facts = [
        ["Runner", _runner_words(run)],
        ["Preset", preset_text],
        ["Route", _route_words(run)],
        ["Date", _date_words(run)],
    ]
    if run.get("label"):
        facts.append(["Label", run["label"]])
    facts += [
        ["Outcome", outcome],
        ["Hook and input", "provider %s, input %s" % (run.get("provider") or "not recorded",
                                                       run.get("input") or "not recorded")],
        ["Graphics card", "%s, driver %s" % (machine.get("gpu") or "not recorded", machine.get("driver") or "not recorded")],
        ["Display and power", "%s; %s; power plan %s; PC quiet at the start: %s"
         % (machine.get("display") or "display not recorded", power, machine.get("power_plan") or "not recorded",
            _yes_no(machine.get("quiet")).lower())],
        ["Lid and screen", display.report_words(run)],
        ["Frame source", results.get("frame_source") or "not recorded"],
        ["Tool", "rbench %s" % (run.get("tool_version") or "version not recorded")],
    ]
    return facts, preset_note


def _report_text(loaded):
    run, results, checks = loaded["run"], loaded["results"], loaded["checks"]
    run_d, results_d = _dict(run), _dict(results)
    verdict = validity(run, results, checks)
    lines = ["# Benchmark run %s" % _run_id(loaded), "", "Verdict: **%s**" % VERDICT_WORDS[verdict["verdict"]], ""]
    if verdict["verdict"] == "valid":
        lines.append("Every check passed and the frame capture is healthy.")
    lines.extend("- %s" % reason for reason in verdict["reasons"])
    lines.extend("- Warning: %s" % warning for warning in verdict["warnings"])
    lines.append("")

    facts, preset_note = _facts(run, results)
    lines.extend(["## What was run", ""])
    lines.extend(_table(["", ""], facts))
    if preset_note:
        lines.extend(["", "Note: %s." % preset_note])
    for flag in _list(run_d.get("flags")):
        if flag != "not_quiet":
            lines.extend(["", "Note: %s." % FLAG_WORDS.get(flag, "flag %s" % flag)])
    lines.append("")

    lines.extend(["## Figures", ""])
    zones = _dicts(results_d.get("zones"))
    if results is None:
        lines.append("There is no results.json in the run folder: the run has not been analysed.")
    elif not zones:
        lines.append("No measured pass has figures. The reasons are listed below.")
    else:
        rows = _figure_rows(zones)
        pooled = _figure_rows([dict(_dict(results_d.get("overall")), zone=None, name="")])[0]
        rows.append(["**All zones (pooled)**"] + pooled[1:])
        lines.extend(_table(FIGURE_HEADER, rows))
        lines.extend(["", "Mean of the zones' FPS (each zone the same weight): %s."
                      % _fmt(results_d.get("fps_mean_of_zones")), ""])
        lines.append("How to read it: a frame is one present of the runner, and its frame time is the time since the "
                     "previous present inside the same zone. FPS is frames divided by the time they took. "
                     "1% low and 0.1% low are the frame rate over the slowest 1 % and 0.1 % of the frames. "
                     "p50 to p99.9 are frame-time percentiles (p50 is the median). "
                     "'Over 100 ms' counts frames longer than 100 ms; 'Worst' is the longest frame. "
                     "The definitions are Kelvaroq's, so the figures of all four runners are the same kind of number.")
    lines.append("")

    missing = [row for row in _list(results_d.get("passes")) if isinstance(row, dict) and not row.get("has_figures")]
    if missing:
        lines.extend(["## Passes without figures", ""])
        for row in missing:
            lines.append("- Pass %s (%s, %s): %s." % (
                row.get("pass"), ("zone %s %s" % (row.get("zone"), row.get("name") or "")).strip(),
                "measured" if row.get("measured") else "warm lap", row.get("reason") or "no reason recorded"))
        lines.append("")
    warm = _dicts(results_d.get("warm_lap_zones"))
    if warm:
        lines.extend(["## Warm lap (flown first, not measured)", ""])
        lines.extend(_table(FIGURE_HEADER, _figure_rows(warm)))
        lines.extend(["", "The warm lap lets the runner compile what the route needs. Its figures are shown only "
                      "to see what the measured lap was spared; they are not part of the result.", ""])
    problems = _list(results_d.get("problems"))
    if problems:
        lines.extend(["## Problems with the run's files", ""])
        lines.extend("- %s" % problem for problem in problems)
        lines.append("")

    lines.extend(_capture_section(results, run))
    lines.append("")
    for section in (_presentation_section(results), _checks_section(checks, run), _kelvaroq_section(results)):
        if section:
            lines.extend(section)
            lines.append("")
    return "\n".join(lines).rstrip("\n") + "\n"


def write_report(run_dir):
    """Read run.json, results.json and checks.json of a run folder; write report.md; return its text."""
    try:
        text = _report_text(load_run(run_dir))
    except Exception as error:   # a report must exist for every run folder, whatever is in it
        text = ("# Benchmark run %s\n\nVerdict: **INVALID**\n\n- The report could not be written from the run's "
                "files (%s: %s).\n" % (os.path.basename(os.path.normpath(run_dir)), type(error).__name__, error))
    try:
        with open(os.path.join(run_dir, REPORT_NAME), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
    except OSError:
        pass
    return text


# ---- comparison of several runs

def comparability_key(run, results, checks=None):
    """What must be equal for two runs to be compared: one printable value (or None) per field of KEY_FIELDS."""
    run, results = _dict(run), _dict(results)
    route, preset = _dict(run.get("route")), _dict(run.get("preset"))
    machine, vendor = _dict(run.get("machine")), _dict(run.get("vendor"))
    flags = _list(run.get("flags"))
    runner = _dict(run.get("runner"))
    kelvaroq = runner.get("name") == "kelvaroq"

    def named(name, digest):
        if not name and not digest:
            return None
        return "%s (sha256 %s)" % (name or "no name", str(digest)[:12] if digest else "not recorded")

    zones = _list(route.get("zones"))
    zone_words = None
    if zones:
        if "kelvaroq_warm_by_separate_game" in flags:
            lap = "with a warm lap by an earlier game of Kelvaroq's job"
        elif route.get("warm_lap"):
            lap = "with a warm lap"
        elif "kelvaroq_after_earlier_game" in flags:
            before = _dict(_dict(runner.get("kelvaroq")).get("step_choice")).get("games_before")
            lap = "no warm lap, but %s earlier game(s) of Kelvaroq's job before it" % (before or "one or more")
        else:
            lap = "no warm lap"
        zone_words = "%s; %s" % (", ".join(str(zone) for zone in zones), lap)
    hook = run.get("provider")
    if kelvaroq:
        hook = "shvi"           # Kelvaroq's engine starts the same hook (shvi_core.dll) with the same plugin
    power = None
    if isinstance(machine.get("on_battery"), bool) or machine.get("power_plan"):
        power = "%s, power plan %s" % ({True: "on battery", False: "on mains"}.get(machine.get("on_battery"),
                                                                                 "power source not recorded"),
                                       machine.get("power_plan") or "not recorded")
    return {
        "route": named(route.get("name"), route.get("sha256")),
        "zones": zone_words,
        "preset": named(preset.get("name"), preset.get("sha256")),
        "save": str(vendor.get("save_sha256"))[:12] if vendor.get("save_sha256") else None,
        "profile container": _container_words(run),
        "hook": hook if hook in ("shvi", "vise") else None,
        "graphics card": machine.get("gpu") or None,
        "graphics driver": machine.get("driver") or None,
        "display": machine.get("display") or None,
        "power": power,
        "lid": display.lid_words(run),
        "drawn over the picture": _overlay_words(run, kelvaroq, flags),
        "game settings in force": _settings_in_force_words(checks, kelvaroq),
        "title temporal AA": _dict(_dict(_dict(checks).get("title_settings")).get("temporal_aa")).get("value"),
        "tool version": run.get("tool_version") or None,
        "frame source": results.get("frame_source") or None,
    }


def _overlay_words(run, kelvaroq, flags):
    """What is drawn over the measured pictures: nothing in the source runners (the hook's overlay is switched off),
    Kelvaroq's performance panel unless its 'Pure measure' was on."""
    if not run:
        return None
    if "kelvaroq_panel_shown" in flags:
        return "Kelvaroq's performance panel"
    if not kelvaroq:
        return "nothing"
    return "nothing" if _dict(_dict(run.get("runner")).get("kelvaroq")).get("pure") is True else "not known"


def _settings_in_force_words(checks, kelvaroq):
    """Whether the run's files prove that only the pins and the Series X values were in force (checks
    title.settings_file, and title.file_applied for the settings.xml Kelvaroq's launcher puts into its runs)."""
    if not isinstance(checks, dict):
        return None
    status = {str(item.get("id")): item.get("status") for item in _dicts(checks.get("checks"))}
    if kelvaroq and "title.file_applied" in status:
        found = status["title.file_applied"]
        if found == "unknown":
            return "not proven: whether the game applies the settings.xml Kelvaroq's launcher put in is not known"
    else:
        found = status.get("title.settings_file")
    if found in ("pass", "warn"):
        return "the pins and the Series X values"
    if found == "fail":
        return "other values"
    return None if found is None else "not proven"


def _container_words(run):
    """The settings profile container of a run for the comparability key: its hash, or why there is none."""
    record = _dict(_dict(run).get("profile_container"))
    if not record:
        return None
    if not record.get("in_place"):
        return "none in the data folder"
    return "%s (sha256 %s)" % ("/".join(str(item) for item in _list(record.get("versions"))) or "?",
                               str(record.get("sha256") or "not recorded")[:12])


def _title_rows(loaded, labels):
    """Rows of the comparison's table of the game's own settings, from each run's checks.json title_settings
    and title.* checks: (rows, differing) where differing names the rows whose known values differ."""
    records = [_dict(_dict(item["checks"]).get("title_settings")) for item in loaded]
    checks = [{str(check.get("id")): check for check in _dicts(_dict(item["checks"]).get("checks"))} for item in loaded]
    rows, differing = [], []

    def status_of(index, identifier):
        check = checks[index].get(identifier)
        return str(check.get("status")) if isinstance(check, dict) else "-"

    start = []
    for index, record in enumerate(records):
        info = _dict(record.get("start"))
        if not record:
            start.append("-")
        elif _dict(info.get("off_series_x")):
            start.append("off Series X: " + ", ".join("%s=%s" % pair for pair in sorted(_dict(info["off_series_x"]).items())))
        elif info.get("values"):
            start.append("Series X (%s values shown)" % info["values"])
        else:
            start.append("not shown")
    rows.append(["Title's start values"] + start)
    keys = []
    for record in records:
        for key in _dict(record.get("in_force")):
            if key not in keys:
                keys.append(key)
    for key in keys:
        values = [_dict(record.get("in_force")).get(key) for record in records]
        cells = ["%s" % value if value is not None else ("unproven" if record else "-")
                 for value, record in zip(values, records)]
        rows.append([key] + cells)
        known = set(gamesettings.normal_value(value) for value in values if value is not None)
        if len(known) > 1:
            differing.append(key)
    files = []
    for record in records:
        found = _dict(record.get("file"))
        if not record:
            files.append("-")
        elif not record.get("xml_file"):
            files.append("none")
        else:
            parts = [str(found.get("console") or "no console named")]
            if _dict(found.get("unpinned_off")):
                parts.append("unpinned off Series X: " + ", ".join(sorted(_dict(found["unpinned_off"]))))
            if _dict(found.get("unkeyed_off")):
                parts.append("unpinnable off Series X: " + ", ".join(sorted(_dict(found["unkeyed_off"]))))
            files.append("%s (%s)" % (record.get("xml_file"), "; ".join(parts)))
    rows.append(["settings.xml the title could load"] + files)
    rows.append(["Applied by the title?"] + [status_of(index, "title.file_applied") if records[index].get("xml_file")
                                             else "-" for index in range(len(records))])
    rows.append(["Settings profile container"] + [_container_words(item["run"]) or "-" for item in loaded])
    for identifier in ("title.settings", "title.console_preset", "title.settings_file", "title.profile_container"):
        rows.append(["check %s" % identifier] + [status_of(index, identifier) for index in range(len(records))])
    return rows, differing


def key_differences(keys):
    """(differences, unknown): the fields whose values differ between the runs, as (field, [value per run]),
    and the fields that no run recorded, which therefore cannot be said to be equal."""
    differences, unknown = [], []
    for field in KEY_FIELDS:
        values = [key.get(field) for key in keys]
        if all(value is None for value in values):
            unknown.append(field)
        elif any(value != values[0] for value in values):
            differences.append((field, values))
    return differences, unknown


def lead(values, medians):
    """Who has the highest mean frame rate, and whether that may be called a lead.

    values: {column: fps_mean}; medians: {column: frametime_p50_ms}. Returns (winner or None, text).
    A lead needs more than NOISE_FPS_PERCENT over the runner-up in the mean, and a median frame time at least
    NOISE_MEDIAN_PERCENT shorter than the runner-up's: a single freeze moves a zone's mean by several percent
    and its median not at all, so a mean that leads without the median is decided by a few long frames.
    """
    ranked = sorted(((value, column) for column, value in values.items() if _is_number(value) and value > 0),
                    key=lambda pair: -pair[0])
    if len(ranked) < 2:
        return None, "-"
    (best, first), (second, runner_up) = ranked[0], ranked[1]
    margin = 100.0 * (best - second) / second
    if margin < NOISE_FPS_PERCENT:
        return None, "no lead: %s and %s are %.1f %% apart, within the noise" % (first, runner_up, margin)
    p_first, p_second = medians.get(first), medians.get(runner_up)
    if not medians:
        return first, "%s, +%.1f %% over %s" % (first, margin, runner_up)
    if not (_is_number(p_first) and _is_number(p_second)) or p_first <= 0:
        return None, ("no clear lead: %s has the higher mean (+%.1f %% over %s) but the median frame times are not "
                      "known" % (first, margin, runner_up))
    shorter = 100.0 * (p_second - p_first) / p_first
    if shorter <= 0:
        return None, ("no clear lead: %s has the higher mean (+%.1f %% over %s) but not the shorter median "
                      "frame time, so a few long frames decide the mean" % (first, margin, runner_up))
    if shorter < NOISE_MEDIAN_PERCENT:
        return None, ("no clear lead: %s has the higher mean (+%.1f %% over %s) but its median frame time is only "
                      "%.1f %% shorter, within the noise, so a few long frames may decide the mean"
                      % (first, margin, runner_up, shorter))
    return first, "%s, +%.1f %% over %s" % (first, margin, runner_up)


def _columns(loaded):
    names = [str(_dict(_dict(item["run"]).get("runner")).get("name") or "run") for item in loaded]
    labels = []
    for index, name in enumerate(names):
        labels.append("%s #%d" % (name, names[:index + 1].count(name)) if names.count(name) > 1 else name)
    return labels


def _zone_key(entry):
    return entry.get("zone") if entry.get("zone") is not None else "pass %s" % entry.get("pass")


def _zone_rows(loaded):
    """Zones in route order over all runs: [(zone, name, [zone entry or None per run])]."""
    names = {}
    for item in loaded:
        for entry in _list(_dict(item["results"]).get("zones")):
            if isinstance(entry, dict):
                names.setdefault(_zone_key(entry), entry.get("name") or "")
    rows = []
    for key in sorted(names, key=lambda value: (isinstance(value, str), value)):
        entries = []
        for item in loaded:
            found = None
            for entry in _list(_dict(item["results"]).get("zones")):
                if isinstance(entry, dict) and _zone_key(entry) == key:
                    found = entry
            entries.append(found)
        rows.append((key, names[key], entries))
    return rows


def _group_table(keys, digits, zone_rows, loaded, labels, lead_column=None, mean_row=False):
    def cell(entry):
        if not isinstance(entry, dict) or not entry:
            return "-"
        return " / ".join(_fmt(entry.get(key), digits) for key in keys)

    header = ["Zone"] + labels + (["Lead"] if lead_column else [])
    rows = []
    for index, (zone, name, entries) in enumerate(zone_rows):
        rows.append([("%s %s" % (zone, name)).strip()] + [cell(entry) for entry in entries]
                    + ([lead_column[0][index]] if lead_column else []))
    rows.append(["**All zones (pooled)**"] + [cell(_dict(item["results"]).get("overall")) for item in loaded]
                + ([lead_column[1]] if lead_column else []))
    if mean_row:
        rows.append(["**Mean of the zones**"] + [_fmt(_dict(item["results"]).get("fps_mean_of_zones")) for item in loaded]
                    + (["-"] if lead_column else []))
    return _table(header, rows)


def _overall(item):
    return _dict(_dict(item["results"]).get("overall"))


def _capped_zones(loaded):
    """[set of zones per run] whose measured pass got a warning from cap.frame_interval_share: there the title's
    60 fps limit, not the runner, set the frame rate, so no lead is named in them."""
    out = []
    for item in loaded:
        zone_of_pass = {str(entry.get("pass")): _zone_key(entry) for entry in _dicts(_dict(item["results"]).get("zones"))}
        zones = set()
        for check in _dicts(_dict(item["checks"]).get("checks")):
            scope = str(check.get("scope") or "")
            if check.get("id") == "cap.frame_interval_share" and check.get("status") == "warn" \
                    and scope.startswith("pass:") and scope[5:] in zone_of_pass:
                zones.add(zone_of_pass[scope[5:]])
        out.append(zones)
    return out


def _compare_text(run_dirs):
    loaded = [load_run(run_dir) for run_dir in run_dirs]
    lines = ["# Comparison of %d run%s" % (len(loaded), "" if len(loaded) == 1 else "s"), ""]
    if not loaded:
        lines.append("No run folder was given.")
        return "\n".join(lines) + "\n"
    labels = _columns(loaded)
    verdicts = [validity(item["run"], item["results"], item["checks"]) for item in loaded]
    keys = [comparability_key(item["run"], item["results"], item["checks"]) for item in loaded]
    differences, unknown = key_differences(keys) if len(loaded) > 1 else ([], [])

    lines.extend(_table([""] + labels, [
        ["Run"] + [_run_id(item) for item in loaded],
        ["Runner"] + [_runner_words(item["run"]) for item in loaded],
        ["Date"] + [_date_words(item["run"]) for item in loaded],
        ["Preset"] + [str(_dict(_dict(item["run"]).get("preset")).get("name") or "-") for item in loaded],
        ["Route"] + [_route_words(item["run"]) for item in loaded],
        ["Outcome"] + [str(_dict(item["run"]).get("status") or "-") for item in loaded],
        ["Verdict"] + [VERDICT_WORDS[verdict["verdict"]] for verdict in verdicts],
    ]))
    lines.append("")

    zone_rows = _zone_rows(loaded)
    usable = [verdict["verdict"] in ("valid", "valid_with_warnings") for verdict in verdicts]
    valid = [index for index, good in enumerate(usable) if good]
    # A run that is not valid is not ranked, so only the valid runs have to agree in their conditions. When they
    # do not all agree, the largest group of valid runs with one key is ranked (if one group is the largest) and
    # the others are named with the fields in which they differ from it.
    groups = []
    for index in valid:
        for group in groups:
            if keys[group[0]] == keys[index]:
                group.append(index)
                break
        else:
            groups.append([index])
    groups.sort(key=len, reverse=True)
    ranked, apart = list(valid), []
    obstacles = []
    if len(loaded) < 2:
        obstacles.append("there is only one run")
    elif len(valid) < 2:
        obstacles.append("fewer than two of the runs are valid")
    elif len(groups) > 1:
        if len(groups[0]) >= 2 and len(groups[0]) > len(groups[1]):
            ranked = sorted(groups[0])
            apart = [index for index in valid if index not in ranked]
        else:
            obstacles.append("the valid runs were not made under the same conditions (%s differ)"
                             % ", ".join(field for field, _ in key_differences([keys[index] for index in valid])[0]))
    may_rank = not obstacles
    capped = _capped_zones(loaded)

    excluded = [labels[index] for index, good in enumerate(usable) if not good]
    excluded_apart = [labels[index] for index in apart]
    # In the tables the columns of runs that are not ranked stand beside the lead: say so in the cell.
    suffix = " (not ranked: %s)" % ", ".join(excluded + excluded_apart) if excluded + excluded_apart else ""
    zone_leads, statements = [], []
    for zone, name, entries in zone_rows:
        label = ("%s %s" % (zone, name)).strip()
        held = [labels[index] for index in ranked if zone in capped[index]]
        if not may_rank:
            zone_leads.append("-")
        elif any(not isinstance(entries[index], dict) for index in ranked):
            zone_leads.append("-")
            statements.append("Zone %s: not flown in every valid run, so no lead is named." % label)
        elif held:
            zone_leads.append("-")
            statements.append("Zone %s: no lead is named, because the title's 60 fps limit shaped this zone in %s "
                              "(check cap.frame_interval_share): there the frame rate says little about the runner."
                              % (label, ", ".join(held)))
        else:
            winner, text = lead({labels[index]: entries[index].get("fps_mean") for index in ranked},
                                {labels[index]: entries[index].get("frametime_p50_ms") for index in ranked})
            zone_leads.append(text + suffix)
            statements.append("Zone %s: %s." % (label, ("fastest is " + text) if winner else text))
    overall_lead = "-"
    if may_rank:
        same_zones = len({tuple(_list(_overall(loaded[index]).get("zones"))) for index in ranked}) == 1
        held = ["%s (zone %s)" % (labels[index], ", ".join(str(zone) for zone in sorted(capped[index], key=str)))
                for index in ranked if capped[index]]
        if not same_zones or not all(verdicts[index]["complete"] for index in ranked):
            statements.append("All zones: no overall lead is named, because not every valid run is complete "
                              "with figures for the same zones.")
        elif held:
            statements.append("All zones: no overall lead is named, because the title's 60 fps limit shaped part of "
                              "the flight in %s." % "; ".join(held))
        else:
            winner, text = lead(
                {labels[index]: _overall(loaded[index]).get("fps_mean") for index in ranked},
                {labels[index]: _overall(loaded[index]).get("frametime_p50_ms") for index in ranked})
            overall_lead = text + suffix
            statements.append("All zones (pooled): %s." % (("fastest is " + text) if winner else text))

    lines.extend(["## Result", ""])
    if may_rank:
        if excluded:
            lines.extend(["Not ranked, because the run is not valid: %s. The leads below are among the other runs only."
                          % ", ".join(excluded), ""])
        for index in apart:
            fields = [field for field in KEY_FIELDS if keys[index].get(field) != keys[ranked[0]].get(field)]
            lines.extend(["Not ranked, because it was not made under the same conditions as %s: %s (%s differ). "
                          "The leads below are among the other runs only."
                          % (", ".join(labels[item] for item in ranked), labels[index], ", ".join(fields)), ""])
        lines.extend("- %s" % statement for statement in statements)
    else:
        lines.append("No runner is named fastest, because %s. The figures below are shown as they are."
                     % "; and because ".join(obstacles))
    lines.extend(["", NOISE_TEXT, ""])

    lines.extend(["## Can these runs be compared?", ""])
    if len(loaded) < 2:
        lines.append("Only one run was given.")
    elif not differences:
        same = [field for field in KEY_FIELDS if field not in unknown]
        lines.append("Yes: %s are the same in all runs." % ", ".join(same) if same
                     else "It cannot be said: none of the conditions was recorded.")
    else:
        lines.extend(["**Not as equals.** These conditions differ between the runs:", ""])
        for field, values in differences:
            lines.append("- %s: %s" % (field, "; ".join(
                "%s: %s" % (label, value if value is not None else "not recorded") for label, value in zip(labels, values))))
        if may_rank and not key_differences([keys[index] for index in ranked])[0]:
            lines.extend(["", "The runs that are ranked (%s) do not differ in any of these."
                          % ", ".join(labels[index] for index in ranked)])
    if unknown and len(loaded) >= 2:
        lines.extend(["", "Not recorded in any of the runs, so not compared: %s." % ", ".join(unknown)])
    lines.append("")

    lines.extend(["## Frame rate", "", "Mean FPS of each zone (frames divided by the time they took); higher is better.", ""])
    lines.extend(_group_table(("fps_mean",), 2, zone_rows, loaded, labels, (zone_leads, overall_lead), mean_row=True))
    lines.extend(["", "## Lows", "",
                  "1% low / 0.1% low: the frame rate over the slowest 1 % and 0.1 % of the frames; higher is better.", ""])
    lines.extend(_group_table(("low_1pct_fps", "low_0_1pct_fps"), 2, zone_rows, loaded, labels))
    lines.extend(["", "## Frame-time percentiles", "", "p50 / p95 / p99 / p99.9 of the frame time in ms; lower is better.", ""])
    lines.extend(_group_table(("frametime_p50_ms", "frametime_p95_ms", "frametime_p99_ms", "frametime_p99_9_ms"),
                              2, zone_rows, loaded, labels))
    lines.extend(["", "## Stutter", "", "Frames longer than 100 ms / the longest frame in ms; lower is better.", ""])
    lines.extend(_group_table(("frames_over_100ms", "worst_frame_ms"), 1, zone_rows, loaded, labels))
    lines.append("")

    modes = []
    for item in loaded:
        seen = set()
        for entry in _list(_dict(item["results"]).get("zones")):
            seen.update(str(mode) for mode in _list(_dict(_dict(entry).get("diagnostics")).get("present_modes")))
        modes.append("; ".join(sorted(seen)) or "-")
    title_rows, title_differing = _title_rows(loaded, labels)
    lines.extend(["## The game's own settings", "",
                  "The settings the presets pin in the game itself (each runner puts them into every settings block "
                  "the game applies), the game's start values, the game's settings file the run could load, and the "
                  "settings profile container. 'unproven' means the run's files do not show the value.", ""])
    lines.extend(_table([""] + labels, title_rows))
    if title_differing:
        lines.extend(["", "**These settings of the game differ between the runs:** %s." % ", ".join(title_differing)])
    if any(row[0] == "Applied by the title?" and "unknown" in row[1:] for row in title_rows):
        lines.extend(["", "Whether the game applies the settings.xml in Kelvaroq's data folder is not known yet "
                      "(docs\\first-runs.md says how to find out); the row above says what would then differ. Until "
                      "then such a run is not ranked against the others (key field 'game settings in force')."])
    lines.append("")

    lines.extend(["## How the frames reached the screen", ""])
    lines.extend(_table([""] + labels, [["Present mode"] + modes]))
    if len({mode for mode in modes if mode != "-"}) > 1:
        lines.extend(["", "The present mode differs between the runs. Frames that go through the desktop compositor "
                      "wait for it, which can change frame pacing; keep that in mind when reading the figures."])
    lines.append("")

    lines.extend(["## Validity of each run", ""])
    for label, item, verdict in zip(labels, loaded, verdicts):
        lines.append("- **%s** (%s): %s" % (label, _run_id(item), VERDICT_WORDS[verdict["verdict"]]))
        lines.extend("  - %s" % reason for reason in verdict["reasons"])
        lines.extend("  - Warning: %s" % warning for warning in verdict["warnings"])
    return "\n".join(lines).rstrip("\n") + "\n"


def compare(run_dirs):
    """Markdown comparison of several run folders. Never raises on a missing or damaged folder."""
    try:
        return _compare_text(list(run_dirs))
    except Exception as error:   # the caller prints or stores the text; a damaged folder must not take it down
        return "# Comparison\n\nThe comparison could not be made (%s: %s).\n" % (type(error).__name__, error)
