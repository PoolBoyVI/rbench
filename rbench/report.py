# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""report.md of one run, and the comparison of several runs (design 7.3.8).

Both are written for a reader who was not there: every figure comes with what
it is, and nothing is called a result unless the run it comes from is valid.
A comparison ranks runner builds, never two runs of one build against each
other: the repeats of a build are aggregated with their median.

The run history and the run page of the app read the same files: list_runs,
run_summary, run_detail, find_run and set_label (design 7.3.9).

The Advanced tab sets rows against a base without ranking them. It takes the
rule from here, so that it stays in one place: summary_of, pair_words,
pair_reading, agreeing, shared_key and capped_zones.
"""
import hashlib
import itertools
import json
import ntpath
import os
import re

from rbench import display, fileio, gamelog, gamesettings, memory, paths, runners, shots, streamline, weather

REPORT_NAME = "report.md"

# A lead below this is not called. Identical runs of one runner differ by a few percent in a zone's mean frame rate
# (more in a zone where one run had a single long freeze), so 3 % is the least noise a lead must clear; a build whose
# repeats spread more widens it (7.3.8).
NOISE_FPS_PERCENT = 3.0
# A lead needs the median frame time as well, so that one long frame cannot make one: a single freeze moves a zone's
# mean by several percent and its median not at all.
NOISE_MEDIAN_PERCENT = 3.0
NOISE_TEXT = ("A lead is called only when the leader's mean of zones is at least %.0f %% above the runner-up's and the "
              "runner-up's median frame time is at least %.0f %% longer than the leader's; when the repeats of a build "
              "spread more than that, their spread is the noise to clear instead. Identical runs differ by a few "
              "percent in a zone's mean frame rate, and a single long freeze moves the mean but not the median. Lows, "
              "high percentiles, stutter counts and the pooled frame rate are shown as information and never decide "
              "who is fastest." % (NOISE_FPS_PERCENT, NOISE_MEDIAN_PERCENT))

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
    # A run that VIrage's flight file starts as a new game has codes of its own: it has no script hook, and the
    # sentences above stay as they are, because the reports of runs already made are written again with them.
    "flight_file_not_loaded": "VIrage's flight file was not loaded into the runner, or did not start there",
    "flight_file_refused": "VIrage's flight file stopped before the flight",
    "game_not_changed": "VIrage's flight file was loaded, but it did not change the game in time",
    # The one older code that has words now: with a flight file every refusal of the preparation has this code,
    # and its sentence for the user stands right behind these words.
    "prepare_failed": "rbench could not prepare the run",
}
# What Compare and a run's own page say of a run that was stopped, for the codes the words above do not have.
STOP_WORDS = dict.fromkeys(("stop_requested", "user_abort", "console_closed", "stopped"),
                           "the run was stopped before its end")
STOP_WORDS["harness_gone"] = "rbench ended before the run was over"
# What a run's page and the top of its report say of a run that failed or was stopped (failure_words): {code: (what
# happened, None for the words above; what to do)}. What the run recorded with the code often quotes a log or names an
# error of the system: that is told apart from these sentences.
_BUG_REPORT = "Run again. If it happens again, send the run's folder with a bug report."
FAILURE_ADVICE = {
    "hook_inert": (None, "In Settings, press \"Verify\" beside \"Hook pack\", then run again. If it happens again, try "
                         "another version of this runner."),
    "hook_timeout": (None, "Run again. If it happens again, press \"Verify\" beside \"Hook pack\" in Settings."),
    "startup_timeout": (None, "Run again and look at the game's window: it shows where the start stops."),
    "scenario_error": (None, _BUG_REPORT),
    "runner_exited": (None, "Run again. If it happens again, try another version of this runner."),
    "runner_stalled": (None, "Run again and look at the game's window: the runner may show a box of its own that waits "
                             "for an answer."),
    "foreign_process": (None, "Close other runners of the game and leave the PC alone while a run flies. Then run "
                              "again."),
    "nothing_recorded": ("not one frame was recorded in the first seconds of a flight",
                         "Windows did not put the game's picture on the screen. Run again, and leave the game alone "
                         "while it starts."),
    "scenario_timeout": ("a flight did not start or end in time", _BUG_REPORT),
    "scenario_mismatch": ("the flight did not go the way rbench planned it", _BUG_REPORT),
    "capture_not_receiving": ("Windows did not hand the frame data to the recorder",
                              "This is a state of the PC, not of the runner. Restart the PC and run again."),
    "capture_failed": ("the frame capture did not start",
                       "Press \"Test capture\" in Setup, step 4: it says what is wrong. Then run again."),
    "elevation_declined": ("the frame capture needs administrator rights, and the request was declined",
                           "Run again and answer Yes when Windows asks."),
    "runner_start_failed": ("the runner could not be started",
                            "Press \"Play\" on the runner's card (Runners) to see whether it starts at all."),
    "harness_error": ("rbench met an error of its own", _BUG_REPORT),
    "missing_module": ("a part of rbench is missing", "Install rbench again, then run again."),
    "harness_interrupted": ("rbench ended before the run was over", "Run again."),
    "harness_gone": (None, "Run again."),
}
# The failures whose detail is written for the user, what to do included, and the places where it quotes a log.
TOLD_BY_DETAIL = ("prepare_failed", "flight_file_not_loaded", "flight_file_refused", "game_not_changed", "host_failed")
LOG_QUOTES = re.compile(r" \(its log says: .*\)(?=\. )| The proxy's log ends: .*\.(?= Run again, or )")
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
    "capture_not_receiving": "Windows did not hand the frame data to the recorder, so the run was stopped early: "
                             "restart the PC and run again (flag capture_not_receiving)",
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
    "window_put_right": "no frame was recorded at first; rbench put the runner's window right before the first flight, "
                        "and frames have been recorded since (flag window_put_right)",
    "lost_foreground": "the runner's window was not in front during a flight (flag lost_foreground)",
    "window_over_game": "a window of another program lay over the game during a flight; harness.log names it "
                        "(flag window_over_game)",
    "build_during_run": "a build (cargo or rustc) ran during the run (flag build_during_run)",
    "stopped_by_command": "the run was ended by the stop command (flag stopped_by_command)",
    "scenario_error": "the flight plugin reported an error (flag scenario_error)",
    "session_ended": "the Windows session ended during the capture (sign-out or shutdown); the run was stopped early "
                     "and the capture broker stopped PresentMon in order (flag session_ended)",
    "nvprofile_unset": "the runner's NVIDIA driver profile was not set (flag nvprofile_unset)",
    "generic_settings_dropped": "the runner does not know some of the preset's settings, so they were not set "
                                "(flag generic_settings_dropped)",
    "runner_elevated": "the runner ran elevated, with the app's rights (flag runner_elevated)",
    "generic_profile": "rbench does not know this runner by name, so a few checks that need a known runner's log "
                       "could not be decided (flag generic_profile)",
    "harness_gone": "the harness ended without its clean-up; the next run found its lock "
                    "(flag harness_gone)",
    "settings_xml_given": "an experiment: a settings.xml of the game was put into the data folder before the "
                          "start (run --settings-xml); not a run to compare (flag settings_xml_given)",
    display.FLAG_NOT_SHOWN: "%s (flag %s)" % (display.FLAG_WORDS[display.FLAG_NOT_SHOWN], display.FLAG_NOT_SHOWN),
    display.FLAG_LID_CHANGED: "%s (flag %s)" % (display.FLAG_WORDS[display.FLAG_LID_CHANGED],
                                                display.FLAG_LID_CHANGED),
}
# The same flag in a run that started as a new game: nothing presses accept there, so the sentence above would tell
# of presses that never happened.
NO_CONTAINER_NEW_GAME = ("the game's settings profile container was not in the run's data folder, so its profile "
                         "options were not those of the other runs (flag no_profile_container)")
# Flags that are among the warnings of the verdict, at the top of the report: the run was not flown as it should be.
WINDOW_FLAGS = ("not_foreground", "lost_foreground", "window_over_game")
VERDICT_FLAGS = ("not_quiet",) + WINDOW_FLAGS
CHECK_GROUPS = {
    "conditions": "rendering conditions", "condition": "rendering conditions",
    "clean": "clean flight", "cleanliness": "clean flight",
    "camera": "camera path", "capture": "frame capture", "cap": "frame-rate cap",
    "title": "the game's own settings", "timed": "timed recording", "lab": "PortWatch Lab standard",
}
FIGURE_HEADER = ["Zone", "Seconds", "Frames", "FPS", "1% low", "0.1% low", "p50 ms", "p95 ms", "p99 ms",
                 "p99.9 ms", "Over 100 ms", "Worst ms"]
# The key fields of a comparison (7.3.8), in three classes. Blocking fields change what is drawn or measured: builds
# are ranked together only when they agree in them. "game settings in force" blocks when two runs prove different
# values and is a caveat when one of them is not proven. A value that a run does not record never blocks by itself,
# and it never brings two recorded values into one ranking. Caveat fields never stop a ranking; they are named
# beside the lead. Information fields are only shown: the runner build is what is compared.
BLOCKING_FIELDS = ("route", "zones", "preset", "title temporal AA", "save", "profile container", "hook",
                   "graphics card", "graphics driver", "display", "power", "lid", "drawn over the picture",
                   "frame source", "weather", "frame generation")
SETTINGS_FIELD = "game settings in force"
RANKING_FIELDS = BLOCKING_FIELDS + (SETTINGS_FIELD,)        # what decides which runs are ranked together
CAVEAT_FIELDS = ("warm state", "frames shown", "hook build", "plugin build", "runner rights",
                 "tool version")
INFORMATION_FIELDS = ("runner build", "save kind", "graphics vendor verified")
KEY_FIELDS = RANKING_FIELDS + CAVEAT_FIELDS + INFORMATION_FIELDS
# A route's fingerprint covers the zones and the warm lap as well. A reader is told of the lap by this name, and not
# of "route", when that is what differs (_differences).
WARM_FIELD, WARM_LAP = "warm state", "the warm lap"
# A caveat that is no field of the key: it is told only when the runners of a comparison differ in it (_caveats).
LEFT_OUT_FIELD = "settings the runner does not know"
FIELD_CLASSES = dict([(field, "blocking") for field in RANKING_FIELDS]
                     + [(field, "caveat") for field in CAVEAT_FIELDS]
                     + [(field, "information") for field in INFORMATION_FIELDS])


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


def run_flags(run):
    """The run's flags as run.json lists them, plus session_ended when its capture record says the Windows session
    ended during the capture (capture.py records it in the capture block)."""
    run = _dict(run)
    flags = [flag for flag in _list(run.get("flags")) if isinstance(flag, str)]
    if _dict(run.get("capture")).get("session_ended") is True and "session_ended" not in flags:
        flags.append("session_ended")
    return flags


def flag_words(flag, run=None):
    """The sentence for a flag of a run. The run counts for two flags: settings that were not set are named, and a
    missing settings profile container is told without the accept presses when the run started as a new game."""
    left_out = _left_out(run) if flag == "generic_settings_dropped" else []
    if left_out:
        return FLAG_WORDS[flag].replace(" (flag", ": %s (flag" % ", ".join(left_out))
    if flag == "no_profile_container" and runners.start_of_run(run) == "new_game":
        return NO_CONTAINER_NEW_GAME
    return FLAG_WORDS.get(flag, "flag %s" % flag)


def load_run(run_dir):
    """The three files of a run folder, each None when absent or unreadable. What an older rbench is known to have
    checked wrongly is put right as it is read (plainwords.put_right)."""
    from rbench import plainwords
    return {
        "dir": run_dir,
        "run": _load_json(os.path.join(run_dir, "run.json")),
        "results": _load_json(os.path.join(run_dir, "results.json")),
        "checks": plainwords.put_right(_load_json(os.path.join(run_dir, "checks.json"))),
    }


def _checks_by_status(checks):
    grouped = {"pass": [], "warn": [], "fail": [], "unknown": []}
    for check in _list(_dict(checks).get("checks")):
        if isinstance(check, dict):
            grouped.setdefault(str(check.get("status")), []).append(check)
    return grouped


def _headlines(failed, passes, most=3):
    """What went wrong, for the top of the report: the failed checks' own sentences, each once."""
    said = _distinct(check_words(check, passes)["headline"] for check in failed)
    left = len(said) - most
    return " ".join(said[:most]) + (" And %d more, under Checks." % left if left > 0 else "")


def _failure_reason(run):
    """Why a run failed or was stopped, with everything it recorded about it, in one line; None for any other run."""
    status, failure = run.get("status"), _dict(run.get("failure"))
    if status not in ("failed", "aborted"):
        return None
    code = failure.get("code")
    words = FAILURE_WORDS.get(code, code or "no reason recorded")
    detail = (" (%s)" % failure.get("detail")) if failure.get("detail") else ""
    return "the run %s: %s%s" % ("was aborted" if status == "aborted" else "failed", words, detail)


def _said_to_the_user(code, detail):
    """The part of a failure's detail that is written for the user, "" when it has none."""
    if code in TOLD_BY_DETAIL:
        return LOG_QUOTES.sub("", detail)
    if code == "startup_timeout":           # (an older rbench quoted the hook's log here and said nothing else)
        return detail if "run again" in detail.lower() and "log ends: " not in detail else ""
    if code == "runner_stalled":
        return re.sub(r"^no new line in runner\.log for \d+ s(?:, and|\.)? ?", "", detail)
    if code == "scenario_error":            # the error's name and place, and a sentence for it when there is one
        return detail.partition(": ")[2]
    return ""


def failure_words(run):
    """Why a run failed or was stopped, for a reader: {"reason": the line that validity gives for it, "headline": what
    happened, in one sentence, "advice": what to do, or "", "details": what the run recorded word for word, or "" when
    the sentences say it all}. None for a run that did not fail and was not stopped. An older run reads the same."""
    from rbench import plainwords
    run = _dict(run)
    reason = _failure_reason(run)
    if reason is None:
        return None
    failure, stopped = _dict(run.get("failure")), run.get("status") == "aborted"
    code, detail = failure.get("code"), " ".join(str(failure.get("detail") or "").split())
    code = code if isinstance(code, str) else ""
    words, advice = FAILURE_ADVICE.get(code, (None, ""))
    if code == "runner_exited" and is_timed_run(run):
        words, advice = "the game ended before the recording was over", "Start the game again and record once more."
    said = _said_to_the_user(code, detail)
    if stopped and code in STOP_WORDS:
        headline = STOP_WORDS[code]
    else:
        headline = "the run %s: %s" % ("was stopped" if stopped else "failed", words or FAILURE_WORDS.get(code)
                                       or code.replace("_", " ") or "no reason recorded")

    def sentence(text):
        if not text.startswith("rbench"):       # the program's own name is written small, also as a first word
            text = text[:1].upper() + text[1:]
        return text + "." if text and text[-1] not in ".!?" else text
    whole = not detail or said == detail
    return {"reason": reason, "headline": sentence(headline), "advice": sentence(said) or advice,
            "details": "" if whole else "%s [%s]" % (plainwords.short_evidence(detail, 2000), code or "no code")}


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
    if not run:
        reasons.append("run.json is missing or unreadable: what was run is not known")
    ended = _failure_reason(run)
    if ended:
        reasons.append(ended)
    warnings.extend(FLAG_WORDS[flag] for flag in VERDICT_FLAGS if flag in _list(run.get("flags")))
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
        # When the capture's own checks failed they say it, in plain words (capture.lost_events, capture.frames):
        # the raw health record is then not told a second time here; the Frame capture section lists it.
        told = any(str(_dict(check).get("id") or "").startswith("capture.") and _dict(check).get("status") == "fail"
                   for check in _list(_dict(checks).get("checks")))
        if health.get("ok") is not True and not told:
            problems = _list(health.get("problems"))
            reasons.append("the frame capture is not healthy: %s"
                           % ("; ".join(str(item) for item in problems) if problems else "no health record"))
        if health.get("fake"):
            warnings.append("the frames are synthetic (FakeCapture): this run tests the tool and measures nothing")
        # A timed run's checks hold what the capture warned about (capture.presentation, with its likely cause):
        # it is named once, by that check, and listed in the Frame capture section.
        covered = any(_dict(check).get("id") == "capture.presentation"
                      for check in _list(_dict(checks).get("checks")))
        if not covered:
            warnings.extend(str(item) for item in _list(health.get("warnings")))
        warnings.extend("the run's files: %s" % item for item in _list(results.get("problems")))
    complete = bool(planned) and len(zones) >= len(planned) and status == "complete"
    if zones and not complete and status not in ("failed", "aborted"):
        warnings.append("the run is not complete: %d of %d measured passes have figures" % (len(zones), len(planned)))
    if checks is not None:
        grouped = _checks_by_status(checks)
        checks_verdict = checks.get("verdict")
        if checks_verdict not in ("valid", "valid_with_warnings", "invalid"):
            checks_verdict = "invalid" if grouped["fail"] else ("valid_with_warnings" if grouped["warn"] else "valid")
        if checks_verdict == "invalid":
            reasons.append("%d check(s) failed: %s" % (
                len(grouped["fail"]), _headlines(grouped["fail"], _list(run.get("passes")))) if grouped["fail"]
                           else "checks.json gives the verdict invalid")
        elif checks_verdict == "valid_with_warnings":
            warnings.append("%d check(s) gave a warning: %s" % (len(grouped["warn"]), ", ".join(
                _distinct(str(check.get("id")) for check in grouped["warn"]))) if grouped["warn"]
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


def _run_preset(preset):
    """The preset a run's block names: the whole one it recorded, else the file of that name; None when neither can
    be read."""
    if not isinstance(preset.get("definition"), dict):
        return _load_preset(preset.get("name"))
    try:
        from rbench import presets
        return presets.of_run(preset)
    except Exception:
        return None


def _left_out(run):
    """The preset's settings that this runner does not know and did not get as a variable either."""
    block = _dict(_dict(run).get("settings_generic"))
    if not block.get("dropped"):
        return []
    from rbench import settings_ini
    table = settings_ini.options()
    given = _dict(block.get("variables"))
    return sorted(key for key in _list(block.get("dropped")) if isinstance(key, str) and key in table
                  and not (table[key].env and any(name.endswith("_" + table[key].env) for name in given)))


def _left_out_words(run):
    """The settings of the user's own preset that this runner did not get, as words for the preset field: such a run
    did not have the conditions of one that got them all. Empty for rbench's presets, whose left-out keys are a
    warning of the run (generic_settings_dropped) and a caveat of a comparison (LEFT_OUT_FIELD)."""
    gone = _left_out(run) if isinstance(_dict(run.get("preset")).get("definition"), dict) else []
    return " without %s" % ", ".join(gone) if gone else ""


def _safe_preset_name(name):
    return isinstance(name, str) and bool(name) and name.replace("-", "").replace("_", "").isalnum()


def _preset_content(preset, loaded=None):
    """The content_sha256 a run's preset block ran with (presets.recorded_content), or None when not known."""
    try:
        from rbench import presets
    except Exception:
        return None
    if loaded is None and _safe_preset_name(preset.get("name")):
        loaded = _load_preset(preset["name"])
    if isinstance(loaded, dict) and not loaded.get("content_sha256"):
        loaded = dict(loaded, content_sha256=presets.content_sha256(loaded))
    return presets.recorded_content(preset, loaded)


def _preset_words(run):
    """(text, note): the preset in words, from the preset file when it can be read."""
    preset = _dict(_dict(run).get("preset"))
    name = preset.get("name")
    if is_timed_run(run):
        standard = _dict(_dict(_dict(run).get("timed")).get("standard"))
        if standard.get("name"):
            return ("none set by rbench. The player says they played to the %s standard, with %s (said, not "
                    "checked)" % (standard.get("title") or standard["name"],
                                  standard.get("upscaler_words") or "an upscaler"),
                    "the %s standard reads: %s" % (standard.get("title") or standard["name"],
                                                    str(standard.get("rule") or "").rstrip(".")))
        return ("none: the game ran with the settings the player chose; a timed run sets and checks none of "
                "them"), None
    if not _safe_preset_name(name):
        return ("not recorded" if not name else str(name)), None
    loaded = _run_preset(preset)
    if loaded is None:
        return "%s (its description could not be read from the presets folder)" % name, None
    text = "%s: %s" % (name, loaded.get("title") or "no title")
    expect = _dict(loaded.get("expect"))
    if expect:
        text += " (%s)" % ", ".join("%s %s" % (str(key).replace("_", " "), expect[key]) for key in expect)
    recorded = str(preset.get("sha256") or "").lower()
    current = str(loaded.get("sha256") or "").lower()
    if recorded and current and recorded != current:
        content = _preset_content(preset, loaded)
        if content and content == _preset_content({"name": name, "sha256": current}, loaded):
            return text, ("the preset file's notes or title have changed since this run, not what it sets; the words "
                          "above describe today's file")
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


def is_timed_run(run):
    """Whether a run is a timed run (timed.py): a game already running, recorded for a fixed time while played."""
    return _dict(run).get("mode") == "timed"


def _route_words(run):
    if is_timed_run(run):
        timed = _dict(_dict(run).get("timed"))
        return ("no route: the scene %r, played by hand for %s s (a timed run; compare it only with timed runs of "
                "the same scene and length)" % (timed.get("scene") or "not recorded", timed.get("seconds") or "?"))
    route = _dict(_dict(run).get("route"))
    zones = _list(route.get("zones"))
    text = str(route.get("name") or "not recorded")
    if zones:
        text += ", zone%s %s" % ("" if len(zones) == 1 else "s", ", ".join(str(zone) for zone in zones))
    if weather.choice_of_run(run):
        text += ", in %s" % weather.choice_of_run(run)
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


def check_words(check, passes):
    """A check that did not pass, for a reader: {"headline" (what went wrong, in one plain sentence), "advice"
    (what to do, or ""), "where" (whole run, or the pass and zone), "details" (the proof in one line: expected,
    found, the evidence cut short, the check's id)}. The headline and advice are those of checks.json when it
    holds them (plainwords.plain), else they are made here, so an older run reads the same. The advice of a run that
    flew the warm lap, which its passes tell, is put right in either case (plainwords.warm_advice)."""
    from rbench import plainwords
    warm = any(entry.get("measured") is False for entry in _dicts(passes)) if _dicts(passes) else None
    words = {"headline": check.get("headline"), "advice": plainwords.warm_advice(check.get("advice"), warm)}
    if not isinstance(words["headline"], str) or not words["headline"]:
        words = plainwords.plain(check, warm)
    scope = str(check.get("scope") or "run")
    where = "whole run"
    if scope.startswith("pass:"):
        number = scope[5:]
        where = "pass %s" % number
        for entry in passes:
            if isinstance(entry, dict) and str(entry.get("pass")) == number:
                where = ("zone %s %s" % (entry.get("zone"), entry.get("name") or "")).strip()
                if entry.get("measured") is False:
                    where += " (warm lap)"
    identifier = str(check.get("id") or "check without a name")
    parts = []
    expected, observed = check.get("expected"), check.get("observed")
    if expected not in (None, ""):
        parts.append("expected %s" % plainwords.short_evidence(expected))
    if observed not in (None, ""):
        parts.append("found %s" % plainwords.short_evidence(observed, 300))
    if check.get("evidence"):
        parts.append("evidence `%s`" % plainwords.short_evidence(check["evidence"]).replace("`", "'"))
    return {"headline": words["headline"] or identifier, "advice": words.get("advice") or "", "where": where,
            "details": "%s [%s]" % ("; ".join(parts) if parts else "no details recorded", identifier)}


def _check_lines(check, passes):
    """The lines of one check in report.md: its headline with what to do, then its proof, indented."""
    words = check_words(check, passes)
    first = "- **%s**" % words["headline"]
    if words["where"] != "whole run":
        first += " (%s)" % words["where"]
    if words["advice"]:
        first += " %s" % words["advice"]
    return [first, "  - Details: %s" % words["details"]]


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
        text += ". Evidence: `%s`" % str(check["evidence"]).replace("`", "'")[:600]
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
            for check in grouped[status]:
                lines.extend(_check_lines(check, passes))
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
    if record.get("backend"):
        backend = {"direct": "PresentMon in the app's own process", "broker": "PresentMon through the capture broker",
                   "fake": "synthetic frames (fake mode)"}.get(record["backend"], str(record["backend"]))
        if record.get("broker_version"):
            backend += " %s" % record["broker_version"]
        lines.append("- Capture backend: %s." % backend)
    lines.append("- Lost by the trace session: %s events, %s buffers, %s real-time buffers (- means not read)."
                 % (_fmt(health.get("events_lost")), _fmt(health.get("buffers_lost")),
                    _fmt(health.get("realtime_buffers_lost"))))
    lines.append("- Rows used: %s of %s in the file, from process %s (%s), on %s swap chain(s)."
                 % (_fmt(health.get("rows")), _fmt(health.get("rows_total")), health.get("process_id"),
                    ", ".join(str(item) for item in _list(health.get("applications"))) or "no application name",
                    _fmt(health.get("swap_chains"))))
    lines.append("- Time stamps strictly increasing: %s; stamps agree with msBetweenPresents: %s."
                 % (_yes_no(health.get("qpc_monotonic")), _yes_no(health.get("ms_between_presents_consistent"))))
    covers = ("- Covers the recording: first row %s s before its start mark (%s), last row %s s after its end "
              "mark (%s).") if is_timed_run(run) else (
        "- Covers the flight: first row %s s before the first flight mark (%s), "
        "last row %s s after the last finish mark (%s).")
    lines.append(covers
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
                  "%s ms means the title's 60 fps limit, not the runner, set the frame rate. Present mode and "
                  "'Tearing allowed' list every value seen: more than one (for example 'no, yes') means the way "
                  "the frames reached the screen changed during the run, which is what switching to another window, "
                  "or a window over the game, does." % interval])
    return lines


def _facts(run, results, pictures=None):
    run, results = _dict(run), _dict(results)
    machine = _dict(run.get("machine"))
    planned = [item for item in _list(run.get("passes")) if isinstance(item, dict) and item.get("measured", True)]
    outcome = "%s: %d of %d measured passes have figures" % (run.get("status") or "status not recorded",
                                                             len(_dicts(results.get("zones"))), len(planned))
    failure = _dict(run.get("failure"))
    if failure:
        outcome += "; %s" % FAILURE_WORDS.get(failure.get("code"), failure.get("code") or "failure without a code")
        if failure.get("detail") and failure_words(run) is None:        # else the top of the report tells it
            outcome += " (%s)" % failure["detail"]
    preset_text, preset_note = _preset_words(run)
    # A run flown by VIrage's flight file names the file's version here: the provider's name alone does not say it.
    flight = _flight_file(run)
    flown_by = " (VIrage's flight file %s)" % flight["version"] if flight.get("version") else ""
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
        ["Hook and input", "none: rbench recorded a game that was already running and put nothing into it"
         if is_timed_run(run) else "provider %s%s, input %s" % (run.get("provider") or "not recorded", flown_by,
                                                               run.get("input") or "not recorded")],
        ["Graphics card", "%s, driver %s" % (machine.get("gpu") or "not recorded", machine.get("driver") or "not recorded")],
        ["Display and power", "%s; %s; power plan %s; PC quiet at the start: %s"
         % (machine.get("display") or "display not recorded", power, machine.get("power_plan") or "not recorded",
            machine.get("quiet_note") or _yes_no(machine.get("quiet")).lower())],
        ["Lid and screen", display.report_words(run)],
        ["Memory", memory.words(memory.of_run(run))],
    ]
    if pictures:
        facts.append(["Screenshots", shots.words(pictures)])
    facts += [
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
    failed = failure_words(run)
    for reason in verdict["reasons"]:
        if failed is None or reason != failed["reason"]:
            lines.append("- %s" % reason)
            continue
        lines.append("- **%s**%s" % (failed["headline"], " " + failed["advice"] if failed["advice"] else ""))
        if failed["details"]:
            lines.append("  - Details: %s" % failed["details"])
    lines.extend("- Warning: %s" % warning for warning in verdict["warnings"])
    lines.append("")

    facts, preset_note = _facts(run, results, shots.of_run(run_d, loaded["dir"]))
    lines.extend(["## What was run", ""])
    lines.extend(_table(["", ""], facts))
    if preset_note:
        lines.extend(["", "Note: %s." % preset_note])
    if is_timed_run(run_d):
        lines.extend(["", "Note: this is a timed run. rbench started nothing and put nothing into the game: it "
                      "recorded a game that was already running while it was played by hand. It works with every "
                      "runner, but the scene is not repeated exactly from run to run, and the game's settings were "
                      "not set or checked. A valid verdict means the recording is whole, not that two timed runs "
                      "showed the same pictures."])
    for flag in run_flags(run_d):
        if flag not in VERDICT_FLAGS:
            lines.extend(["", "Note: %s." % flag_words(flag, run_d)])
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
                     "The definitions are the same for every runner, so their figures are the same kind of number.")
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
    for section in (_presentation_section(results), _checks_section(checks, run)):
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


# ---- comparison of several runs (design 7.3.8)

COMPARE_SCHEMA = "rbench-compare-1"
COMPARE_METRIC = "fps_mean_of_zones"
# A build whose repeats spread more than this gets a warning, and its spread widens the noise a lead must clear.
SPREAD_WARNING_PERCENT = 3.0
# The route key: the flight-input fingerprint of route.fingerprint (7.3.13), recomputed here for runs that predate it.
ROUTE_FINGERPRINT_SCHEMA = "rbench-route-fingerprint-1"
# The same for a flight that starts as a new game (route.STARTS): another first word, and a second line that names
# the flight file that flew, or the practice word for a practice run, which stages none. A test compares these
# with route.py's, as it does for the word above.
ROUTE_FINGERPRINT_SCHEMA_NEW_GAME = "rbench-route-fingerprint-new-game-1"
ROUTE_PRACTICE_FLIGHT_FILE = "practice"
ROUTE_PLACEHOLDER = "<run>"
ROUTE_BLOCK = ("BENCHMARK_PASS_COUNT", "BENCHMARK_RUN_DIR", "BENCHMARK_SCENARIO_STARTUP_TIMEOUT")
PASS_VARIABLE = re.compile(r"^BENCHMARK_P\d+_[A-Z0-9_]+$")
NOT_PROVEN = "not proven"
PROVEN_SETTINGS = "the pins and the Series X values"


def _flight_file(run):
    """hook_pack.flight_file of a run: what a run flown by VIrage's flight file records about that file (version,
    sha256 of the run's copy, the pinned sha256). {} for every other run."""
    return _dict(_dict(_dict(run).get("hook_pack")).get("flight_file"))


def _fingerprint_flight_file(run):
    """What the fingerprint of a new-game flight names as its flight file: the recorded SHA-256 of the run's copy,
    the practice word for a practice run, None when the record holds neither."""
    block = _flight_file(run)
    digest = block.get("sha256")
    if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
        return digest
    return ROUTE_PRACTICE_FLIGHT_FILE if block.get("fake") is True else None


def route_fingerprint(run, run_dir=None):
    """The route key of a run: run.json route.fingerprint when recorded (rbench-run-2); for an older run the same
    sha256 recomputed from what it gave the flight code: run.json env (BENCHMARK_PASS_COUNT, BENCHMARK_RUN_DIR,
    BENCHMARK_SCENARIO_STARTUP_TIMEOUT and every BENCHMARK_P<n>_ variable, the run folder replaced by "<run>") and
    the bytes of its p<n>-path.csv files. None when the run gave no such block or a path file is missing.

    A run that started as a new game is recomputed with the new-game word and its flight file's hash, as
    route.fingerprint does it. Without that hash there is no key: such a run never gets the key of a flight from a
    save."""
    run = _dict(run)
    given = _dict(run.get("route")).get("fingerprint")
    if isinstance(given, str) and given:
        return given
    new_game = runners.start_of_run(run) == "new_game"
    flight_file = _fingerprint_flight_file(run) if new_game else None
    if new_game and flight_file is None:
        return None
    env = _dict(run.get("env"))
    folder, count = env.get("BENCHMARK_RUN_DIR"), env.get("BENCHMARK_PASS_COUNT")
    if not isinstance(folder, str) or not folder or not isinstance(count, str) or not count.isdigit():
        return None
    block = {name: value for name, value in env.items()
             if isinstance(name, str) and isinstance(value, str) and (name in ROUTE_BLOCK or PASS_VARIABLE.match(name))}
    block["BENCHMARK_RUN_DIR"] = ROUTE_PLACEHOLDER
    files = []
    for number in range(1, int(count) + 1):
        name = "BENCHMARK_P%d_FLIGHT_PATH" % number
        if name not in block:
            continue
        file_name = ntpath.basename(block[name]) or "p%d-path.csv" % number
        block[name] = ROUTE_PLACEHOLDER + "\\" + file_name
        if run_dir is None:
            return None
        try:
            with open(os.path.join(run_dir, file_name), "rb") as handle:
                files.append((block[name], handle.read()))
        except OSError:
            return None
    digest = hashlib.sha256()
    if new_game:
        digest.update(("%s\nflight_file=%s\n" % (ROUTE_FINGERPRINT_SCHEMA_NEW_GAME, flight_file)).encode("ascii"))
    else:
        digest.update(("%s\n" % ROUTE_FINGERPRINT_SCHEMA).encode("ascii"))
    for name in sorted(block):
        digest.update(("%s=%s\n" % (name, block[name])).encode("utf-8"))
    for target, data in files:
        digest.update(("%s %d\n" % (target, len(data))).encode("ascii"))
        digest.update(data)
    return digest.hexdigest()


def build_of(run):
    """{"runner", "display", "key", "label"}: the runner build a run belongs to (the unit of a comparison).
    rbench-run-2 records build.key and build.label; an older run is keyed by its exe's sha256."""
    run = _dict(run)
    runner, build = _dict(run.get("runner")), _dict(run.get("build"))
    name = str(runner.get("name") or "unknown")
    display_name = str(runner.get("display_name") or name)
    version = runner.get("version")
    sha = str(runner.get("exe_sha256") or build.get("exe_sha256") or "")
    key = build.get("key") if isinstance(build.get("key"), str) and build.get("key") else None
    label = build.get("label") if isinstance(build.get("label"), str) and build.get("label") else None
    if key is None:
        key = "exe-%s" % sha[:12] if sha else ("version-%s" % version if version else "unknown")
    if label is None:
        parts = [str(version)] if version else []
        if sha:
            parts.append("(exe %s)" % sha[:8])
        label = " ".join(parts) or "build not recorded"
    return {"runner": name, "display": display_name, "key": key, "label": label}


def _warm_words(route):
    if not _list(route.get("zones")):
        return None
    return "warm lap" if route.get("warm_lap") else "none"


def _build_part(pack, digest, word):
    if pack.get("fake"):
        return "fake"
    if pack.get("version") is not None:
        return "hook pack %s" % pack["version"]
    return "%s %s" % (word, str(digest)[:12]) if digest else None


# The save value of a run that copied no save. It is a value, not "not recorded": it blocks, so that such a run is
# never ranked with a flight from a save.
NO_SAVE_NEW_GAME = "none (new game)"
FLIGHT_FILE_PLUGIN = "part of the flight file"


def _flight_file_hook(block):
    """The hook value of a run flown by VIrage's flight file, from its hook_pack.flight_file: the version and the
    first digits of the hash of the run's own copy, so that every version (and every other file) is a ranking group
    of its own. A practice run has no file and says so."""
    version = block.get("version") or "version not recorded"
    if block.get("fake") is True:
        return "virage %s (practice)" % version
    digest = block.get("sha256")
    return "virage %s (sha256 %s)" % (version, str(digest)[:12] if digest else "not recorded")


def _flight_file_build(block):
    """The "hook build" value of such a run. Its "plugin build" is FLIGHT_FILE_PLUGIN: the file is both."""
    if block.get("fake") is True:
        return "fake"
    digest = block.get("sha256")
    return "VIrage %s (sha256 %s)" % (block.get("version") or "version not recorded",
                                      str(digest)[:12] if digest else "not recorded")


def comparability_key(run, results, checks=None, run_dir=None):
    """The key fields of a run (KEY_FIELDS, 7.3.8): one printable value per field, None when the run does not
    record it. run_dir lets an older run's route key be computed from its path files."""
    run, results = _dict(run), _dict(results)
    route, preset = _dict(run.get("route")), _dict(run.get("preset"))
    machine, vendor = _dict(run.get("machine")), _dict(run.get("vendor"))
    pack, save = _dict(run.get("hook_pack")), _dict(run.get("save"))
    runner = _dict(run.get("runner"))
    # Only a run flown by VIrage's flight file records this block, and only a run that started as a new game says
    # so: every other record gets the values it always got.
    flight = _flight_file(run)
    new_game = runners.start_of_run(run) == "new_game"

    def named(name, digest):
        if not name and not digest:
            return None
        return "%s (sha256 %s)" % (name or "no name", str(digest)[:12] if digest else "not recorded")

    def preset_key():
        # What the preset sets, not the bytes of its file (review contracts-2): a run made with an earlier wording
        # of the same preset ranks against a new one. A file hash rbench cannot place stays as it is.
        content = _preset_content(preset)
        if content:
            return "%s (content sha256 %s)%s%s" % (
                preset.get("name") or "no name", content[:12], _left_out_words(run),
                # Asked of every runner of the job, whether it has the switch or not: a condition like the preset's.
                ", Streamline at every start" if streamline.asked_always(run) else "")
        return named(preset.get("name"), preset.get("sha256"))

    timed = is_timed_run(run)
    fingerprint = route_fingerprint(run, run_dir)
    # The zone set is the zones that have figures (a run that ended early flew fewer), else the planned ones.
    zones = []
    for entry in _dicts(results.get("zones")):
        if entry.get("zone") is not None and entry["zone"] not in zones:
            zones.append(entry["zone"])
    zones = zones or _list(route.get("zones"))
    hook = pack.get("provider") or run.get("provider")
    power = None
    if isinstance(machine.get("on_battery"), bool) or machine.get("power_plan"):
        power = "%s, power plan %s" % ({True: "on battery", False: "on mains"}.get(machine.get("on_battery"),
                                                                                 "power source not recorded"),
                                       machine.get("power_plan") or "not recorded")
    save_sha = save.get("sha256") or vendor.get("save_sha256")
    rights = runner.get("rights_setting")
    if rights and runner.get("integrity"):
        rights = "%s (%s integrity)" % (rights, runner["integrity"])
    gpu_vendor = machine.get("gpu_vendor")
    if gpu_vendor and machine.get("gpu_vendor_verified") is True:
        gpu_vendor = "%s (verified)" % gpu_vendor
    return {
        "route": "%s%s (fingerprint %s)" % (
            route.get("name") or "no name", ", %s" % weather.choice_of_run(run) if weather.choice_of_run(run) else "",
            fingerprint[:12]) if fingerprint else None,
        "zones": ", ".join(str(zone) for zone in zones) if zones else None,
        "preset": preset_key(),
        "title temporal AA": _dict(_dict(_dict(checks).get("title_settings")).get("temporal_aa")).get("value"),
        # A hash that a new-game record holds all the same is shown: a record that is wrong must not hide a save.
        "save": str(save_sha)[:12] if save_sha else NO_SAVE_NEW_GAME if new_game else None,
        "profile container": _container_words(run),
        "hook": "none (timed run)" if timed else _flight_file_hook(flight) if flight
        else hook if hook in ("shvi", "vise") else None,
        "graphics card": machine.get("gpu") or None,
        "graphics driver": machine.get("driver") or None,
        "display": machine.get("display") or None,
        "power": power,
        "lid": display.lid_words(run),
        "drawn over the picture": "not known" if timed else _overlay_words(run),
        "frame source": results.get("frame_source") or None,
        "weather": None if timed else _weather_words(run_dir, run),
        "frame generation": _generation_words(run) if timed else "as the preset sets it" if run else None,
        SETTINGS_FIELD: NOT_PROVEN + ": a timed run does not check the game's settings" if timed
        else _settings_in_force_words(checks),
        "warm state": "not known (the game was already running)" if timed else _warm_words(route),
        "frames shown": None if timed else _streamline_words(checks),
        "hook build": _flight_file_build(flight) if flight
        else _build_part(pack, pack.get("hook_sha256") or vendor.get("hook_sha256"), "hook"),
        "plugin build": ("fake" if flight.get("fake") is True else FLIGHT_FILE_PLUGIN) if flight
        else _build_part(pack, pack.get("plugin_sha256") or vendor.get("plugin_sha256"), "plugin"),
        "runner rights": rights or None,
        "tool version": run.get("tool_version") or None,
        "runner build": build_of(run)["label"] if run else None,
        "save kind": save.get("kind") or None,
        "graphics vendor verified": gpu_vendor or None,
    }


def _generation_words(run):
    """Whether a timed run's frame rate counts generated pictures, as the game's own log says; None when nobody can
    tell. (A flight's preset switches frame generation off, and its checks say so.)"""
    said = (gamelog.of_run(run) or {}).get("frame_generation")
    if said is None or said["state"] == "unsure":
        return None
    return {"off": "off", "part": "on for a part of the recording"}.get(
        said["state"], "on (%.0fx)" % said["factor"] if said["factor"] else "on")


def _overlay_words(run):
    """What is drawn over the measured pictures: nothing (the hook's overlay is switched off, and VIrage's flight
    file draws none and hides the game's own)."""
    return "nothing" if run else None


def _weather_words(run_dir, run=None):
    """Whether the game kept the flight's weather, from the flight's events (runs made before the check included):
    two runs under different weather draw different scenes. None when the events do not tell. For a rainy flight also
    whether rbench could switch the falling rain on: without it the sky is grey and the drops are missing."""
    if not run_dir:
        return None
    from rbench import scenario
    held, hashes = scenario.weather_seen(scenario.read_events(os.path.join(str(run_dir), "scenario.jsonl")))
    if held is None:
        return None
    choice = weather.choice_of_run(run)
    rain = "" if choice not in weather.WET else ", falling rain switched on" if weather.rain_switched_on(run) \
        else ", the runner has no switch for falling rain"
    if not held:
        return "changed during the flight (%s)%s" % (", ".join(map(str, hashes)), rain)
    return "%s for the whole flight%s" % (choice, rain) if choice else "as the route sets it"


def _streamline_words(checks):
    """How the run's frames reached the screen, from its check conditions.streamline: through NVIDIA's Streamline
    layer or without it. Two runs that differ in this are compared with that said (each run's own check already
    advises it); None when the run does not tell."""
    if not isinstance(checks, dict):
        return None
    status = {str(item.get("id")): item.get("status") for item in _dicts(checks.get("checks"))}
    found = status.get("conditions.streamline")
    return {"pass": "through Streamline", "warn": "without Streamline"}.get(found)


def _settings_in_force_words(checks):
    """Whether the run's files prove that only the pins and the Series X values were in force (check
    title.settings_file)."""
    if not isinstance(checks, dict):
        return None
    status = {str(item.get("id")): item.get("status") for item in _dicts(checks.get("checks"))}
    found = status.get("title.settings_file")
    if found in ("pass", "warn"):
        return PROVEN_SETTINGS
    if found == "fail":
        return "other values"
    return None if found is None else NOT_PROVEN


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


def capped_zones(item):
    """The zones of one loaded run (load_run) in which the title's 60 fps limit shaped the measured pass: the rule
    a comparison names no lead by, for callers that set runs against each other without ranking them."""
    return _capped_zones([item])[0]


def _number(value):
    return value if _is_number(value) and value > 0 else None


def _median(values):
    """The median of the numbers among values (the mean of the middle two for an even count), None when none."""
    numbers = sorted(value for value in values if _is_number(value))
    if not numbers:
        return None
    middle = len(numbers) // 2
    return numbers[middle] if len(numbers) % 2 else (numbers[middle - 1] + numbers[middle]) / 2.0


def _spread(values):
    """100 x (max - min) / median of the numbers among values; None with fewer than two."""
    numbers = [value for value in values if _is_number(value)]
    middle = _median(numbers)
    if len(numbers) < 2 or not middle:
        return None
    return 100.0 * (max(numbers) - min(numbers)) / middle


def _round(value, digits):
    return round(value, digits) if _is_number(value) else None


def _pass_words(passes):
    numbers = sorted(passes, key=lambda item: (len(item), item))
    if not numbers:
        return ""
    if len(numbers) == 1:
        return " in pass %s" % numbers[0]
    return " in passes %s and %s" % (", ".join(numbers[:-1]), numbers[-1])


def _ending_words(run):
    """Why a run that failed or was stopped has no result, in plain words. The detail of a known reason, which quotes
    logs, stays on the run's own page."""
    failure = _dict(run.get("failure"))
    code, detail = failure.get("code"), str(failure.get("detail") or "").strip().rstrip(".")
    if run.get("status") == "aborted" and code in STOP_WORDS:
        return STOP_WORDS[code]
    words = detail if detail and code == "prepare_failed" else FAILURE_WORDS.get(code) or detail or code
    return "the run %s: %s" % ("was stopped" if run.get("status") == "aborted" else "failed",
                               words or "no reason recorded")


def _exclusion_reason(item, verdict):
    """Why a run is left out of a comparison, in one line: what ended a run that failed or was stopped, else the
    failed checks with their passes, else the first reason of its verdict."""
    failed = {}
    for check in _dicts(_dict(item["checks"]).get("checks")):
        if check.get("status") == "fail":
            scope = str(check.get("scope") or "run")
            passes = failed.setdefault(str(check.get("id")), [])
            if scope.startswith("pass:") and scope[5:] not in passes:
                passes.append(scope[5:])
    if verdict["verdict"] == "not_checked":
        return "not checked: checks.json is absent"
    # The checks of such a run only say that nothing was flown. (A failed run without a failed check is told by its
    # verdict below, as it always was.)
    run = _dict(item["run"])
    if run.get("status") == "aborted" or run.get("status") == "failed" and failed:
        return _ending_words(run)
    if failed:
        return "invalid: " + "; ".join("%s failed%s" % (name, _pass_words(passes)) for name, passes in failed.items())
    return "invalid: " + (verdict["reasons"][0] if verdict["reasons"] else "no reason recorded")


def _run_entry(item):
    run, results = _dict(item["run"]), _dict(item["results"])
    verdict = validity(item["run"], item["results"], item["checks"])
    build = build_of(run)
    overall = _dict(results.get("overall"))
    zones = []
    for entry in _dicts(results.get("zones")):
        if entry.get("zone") is None:
            continue
        zones.append({"zone": entry.get("zone"), "name": entry.get("name") or "", "fps": _number(entry.get("fps_mean")),
                      "p50_ms": _number(entry.get("frametime_p50_ms")),
                      "low_1pct_fps": _number(entry.get("low_1pct_fps"))})
    job = _dict(run.get("job"))
    return {
        "id": _run_id(item), "runner": build["runner"], "build": build["key"], "build_label": build["label"],
        "repeat": job.get("repeat") if isinstance(job.get("repeat"), int) else None,
        "verdict": verdict["verdict"], "used": False,
        "fps_mean_of_zones": _number(results.get("fps_mean_of_zones")), "fps_pooled": _number(overall.get("fps_mean")),
        "frametime_p50_ms": _number(overall.get("frametime_p50_ms")),
        "low_1pct_fps": _number(overall.get("low_1pct_fps")), "zones": zones,
        "memory": memory.of_run(run),
        "screenshots": (shots.of_run(run, item["dir"]) or {"taken": []})["taken"],
        "_display": build["display"], "_created": str(run.get("created_utc") or ""), "_verdict": verdict,
        "_key": comparability_key(item["run"], item["results"], item["checks"], item["dir"]),
        "_capped": _capped_zones([item])[0], "_item": item,
    }


def _told(field, value):
    """A key value, or None where it tells nothing: not recorded, or game settings that are not proven."""
    return None if field == SETTINGS_FIELD and str(value).startswith(NOT_PROVEN) else value


def _comparable(field, first, second):
    """Whether two key values of a blocking field let the runs be ranked together."""
    if field == "save" and NO_SAVE_NEW_GAME in (first, second):
        # A run that does not say it started as a new game flew from a save (runners.start_of_run), also when nobody
        # recorded that save's hash: "not recorded" is no bridge between the two starts.
        return first == second
    first, second = _told(field, first), _told(field, second)
    # "is": NaN from a damaged file is not equal to itself, but no run may be kept apart from itself.
    return first is None or second is None or first is second or first == second


def _blocking_differences(first, second):
    return [field for field in RANKING_FIELDS if not _comparable(field, first.get(field), second.get(field))]


def _apart(field, values):
    """Whether two of these key values of a field keep their runs from being ranked together."""
    seen = _distinct(values) + ([None] if None in values else [])
    return any(not _comparable(field, first, second) for first in seen for second in seen)


def shared_key(keys):
    """What runs that may be ranked together record between them: the one value of each field that decides a
    ranking, None where no run tells it; and of the warm lap, which says more than the route it is a part of."""
    return {field: next(iter(_distinct(_told(field, key.get(field)) for key in keys)), None)
            for field in RANKING_FIELDS + (WARM_FIELD,)}


def _differences(fields, keys):
    """The blocking fields in which runs with these keys differ, by the names a reader is told. "route" goes where
    it differs only because the zones or the warm lap do; the warm lap, no blocking field itself, takes its place."""
    laps = False
    seen = _distinct((key.get("route"), key.get("zones"), key.get(WARM_FIELD)) for key in keys)
    for (route, zones, lap), (other, other_zones, other_lap) in itertools.combinations(seen, 2):
        if route is None or other is None or route == other:
            continue
        other_laps = None not in (lap, other_lap) and lap != other_lap
        other_part = other_laps or None not in (zones, other_zones) and zones != other_zones
        if not other_part or route.split(" (fingerprint ")[0] != other.split(" (fingerprint ")[0]:
            return list(fields)
        laps = laps or other_laps
    return ([WARM_LAP] if laps else []) + [field for field in fields if field != "route"] or list(fields)


def _places(marks):
    """The places of the bits that are set in a number, the smallest first."""
    while marks:
        yield (marks & -marks).bit_length() - 1
        marks &= marks - 1


def _rivals(keys):
    """For each key the keys it must not be ranked with, as a number with one bit for each place in keys."""
    rivals = [0] * len(keys)
    for field in RANKING_FIELDS:
        # Asked once for each pair of values, not of runs: many runs have a handful of values between them.
        values, holders = [], []
        for place, key in enumerate(keys):
            value = key.get(field)
            if value not in values:
                values.append(value)
                holders.append(0)
            holders[values.index(value)] |= 1 << place
        for value, mine in zip(values, holders):
            others = 0
            for other, theirs in zip(values, holders):
                if not _comparable(field, value, other):
                    others |= theirs
            if others:
                for place in _places(mine):
                    rivals[place] |= others
    return rivals


def _kinds(rivals):
    """The places, those with the same rivals in one list: such runs always go together."""
    kinds = {}
    for place, others in enumerate(rivals):
        kinds.setdefault(others, []).append(place)
    return list(kinds.values())


def _largest_group(rivals):
    """(places, only): the largest set of runs of which no two are rivals, and whether it is the only one that
    large. Of several it is the one with the earliest run that they do not share.

    Where every run records everything, the kinds are the sets and the largest kind is the answer. A run with a
    missing value can fit into several sets, so the largest is searched for: a run is taken, then left out, and a
    way that can no longer win is given up. Taking a run that has rivals settles a field, so the search stays about
    as shallow as there are fields."""
    kinds = _kinds(rivals)
    size = {kind[0]: len(kind) for kind in kinds}
    best = {"size": 0, "places": 0, "only": True}

    def most(free):
        """A size no set within free can exceed: of runs that are all rivals of each other it holds one kind."""
        total = 0
        while free:
            rest, top = free, 0
            while rest:
                place = next(_places(rest))
                top = max(top, size[place])
                free &= ~(1 << place)
                rest &= rivals[place]
            total += top
        return total

    def search(free, taken, count):
        while True:
            for place in _places(free):
                if not rivals[place] & free:            # nothing left speaks against it
                    free &= ~(1 << place)
                    taken |= 1 << place
                    count += size[place]
            if not free:
                if count > best["size"]:
                    best.update(size=count, places=taken, only=True)
                elif count == best["size"] and taken != best["places"]:
                    best["only"] = False
                return
            limit = count + most(free)
            if limit < best["size"] or limit == best["size"] and not best["only"]:
                return
            place = next(_places(free))
            free &= ~(1 << place)
            search(free & ~rivals[place], taken | 1 << place, count + size[place])

    search(sum(1 << place for place in size), 0, 0)
    return sorted(place for kind in kinds if best["places"] >> kind[0] & 1 for place in kind), best["only"]


def agreeing(keys):
    """Which repeats of a build are kept, as places in keys (their comparability keys in the order they were
    flown): the largest set in which every two agree in the blocking fields, of several the one with the run flown
    first. A repeat that does not record a field agrees with any value of it, but it keeps no two values together."""
    return _largest_group(_rivals(keys))[0]


def _distinct(values):
    out = []
    for value in values:
        if value is not None and value not in out:
            out.append(value)
    return out


def _aggregate(runner, key, runs, not_flown=0):
    """A build's figures: the medians of its used repeats (7.3.8 rule 3) and their spread (rule 4). not_flown: how
    many more repeats its job had planned (_not_flown); n_runs counts them."""
    used = [entry for entry in runs if entry["used"]]
    fps_runs = [entry["fps_mean_of_zones"] for entry in used]
    zones = []
    for number in sorted({zone["zone"] for entry in used for zone in entry["zones"]}, key=str):
        found = [zone for entry in used for zone in entry["zones"] if zone["zone"] == number]
        fps = [zone["fps"] for zone in found]
        p50 = [zone["p50_ms"] for zone in found]
        zones.append({"zone": number, "name": found[0]["name"], "fps": _median(fps), "p50_ms": _median(p50),
                      "low_1pct_fps": _median([zone["low_1pct_fps"] for zone in found]),
                      "spread_pct": _spread(fps), "p50_spread_pct": _spread(p50), "n": len(found)})
    first = runs[0]
    return {
        "runner": runner, "build": key, "label": "%s %s" % (first["_display"], first["build_label"]),
        "runs": [entry["id"] for entry in runs], "n_valid": sum(1 for entry in used
                                                                if entry["verdict"] in ("valid", "valid_with_warnings")),
        "n_used": len(used), "n_runs": len(runs) + not_flown,
        "fps": _median(fps_runs), "fps_runs": fps_runs, "spread_pct": _spread(fps_runs),
        "p50_ms": _median([entry["frametime_p50_ms"] for entry in used]),
        "p50_spread_pct": _spread([entry["frametime_p50_ms"] for entry in used]),
        "low_1pct_fps": _median([entry["low_1pct_fps"] for entry in used]),
        "fps_pooled": _median([entry["fps_pooled"] for entry in used]),
        "vram_mb": _median([_dict(entry["memory"]).get("vram_mb") for entry in used]),
        "ram_mb": _median([_dict(entry["memory"]).get("ram_mb") for entry in used]),
        "zones": zones,
        "_display": first["_display"],
        "_capped": sorted({zone for entry in used for zone in entry["_capped"]}, key=str),
    }


def _public_build(build):
    out = {key: value for key, value in build.items() if not key.startswith("_")}
    for name in ("spread_pct", "p50_spread_pct"):
        out[name] = _round(out[name], 2)
    out["zones"] = [dict(zone, spread_pct=_round(zone["spread_pct"], 2),
                         p50_spread_pct=_round(zone["p50_spread_pct"], 2)) for zone in build["zones"]]
    return out


def _names(builds):
    """How the lead names each build: the runner's display name, or with its build label when the selection holds
    two builds of one runner."""
    runners = [build["runner"] for build in builds]
    return {(build["runner"], build["build"]): (build["_display"] if runners.count(build["runner"]) == 1
                                                else build["label"]) for build in builds}


def _noise_words(noise_mean, noise_median):
    if noise_mean == NOISE_FPS_PERCENT and noise_median == NOISE_MEDIAN_PERCENT:
        return "the %.0f %% noise rule" % NOISE_FPS_PERCENT
    return "the noise of the repeats (%.1f %% in the mean, %.1f %% in the median)" % (noise_mean, noise_median)


def _lead_between(first, second, name1, name2, zone=False):
    """The 7.3.8 rule 5 between the first two builds (or one zone's figures of them): a dict with winner, margin,
    p50 longer, both noises, the text, and the kind of answer: "lead", "noise" (the two "no lead" answers) or
    "unclear" (the three "no clear lead" answers)."""
    fps1, fps2 = first["fps"], second["fps"]
    p1, p2 = first["p50_ms"], second["p50_ms"]
    margin = 100.0 * (fps1 - fps2) / fps2
    longer = 100.0 * (p2 - p1) / p1 if _is_number(p1) and _is_number(p2) and p1 > 0 else None
    noise_mean = max([NOISE_FPS_PERCENT] + [value for value in (first["spread_pct"], second["spread_pct"])
                                            if _is_number(value)])
    noise_median = max([NOISE_MEDIAN_PERCENT] + [value for value in (first["p50_spread_pct"], second["p50_spread_pct"])
                                                 if _is_number(value)])
    where = "" if zone else " in the mean of zones"
    winner = None
    kind = "unclear"
    if margin < NOISE_FPS_PERCENT:
        kind = "noise"
        text = "no lead: %s and %s are %.1f %% apart%s, within the noise" % (name1, name2, margin, where)
    elif longer is None:
        text = ("no clear lead: %s has the higher mean (+%.1f %% over %s) but the median frame times are not known"
                % (name1, margin, name2))
    elif longer <= 0:
        text = ("no clear lead: %s has the higher mean (+%.1f %% over %s) but not the shorter median frame time, so a "
                "few long frames decide the mean" % (name1, margin, name2))
    elif longer < NOISE_MEDIAN_PERCENT:
        text = ("no clear lead: %s has the higher mean (+%.1f %% over %s) but %s's median frame time is only %.1f %% "
                "longer, within the noise" % (name1, margin, name2, name2, longer))
    elif margin < noise_mean or longer < noise_median:
        parts = []
        for entry, name in ((first, name1), (second, name2)):
            if _is_number(entry["spread_pct"]) and entry["spread_pct"] > margin:
                parts.append("repeats of %s spread %.1f %%" % (name, entry["spread_pct"]))
        for entry, name in ((first, name1), (second, name2)):
            if _is_number(entry["p50_spread_pct"]) and entry["p50_spread_pct"] > longer:
                parts.append("repeats of %s spread %.1f %% in the median frame time" % (name, entry["p50_spread_pct"]))
        kind = "noise"
        text = "no lead: " + "; ".join(parts)
    else:
        winner = first
        kind = "lead"
        if zone:
            text = "%s, +%.1f %% over %s" % (name1, margin, name2)
        else:
            text = ("%s leads %s by %.1f %% in the mean of zones; %s's median frame time is %.1f %% longer: beyond %s"
                    % (name1, name2, margin, name2, longer, _noise_words(noise_mean, noise_median)))
    return {"winner": winner, "margin_pct": _round(margin, 1), "p50_longer_pct": _round(longer, 1),
            "noise_mean_pct": _round(noise_mean, 1), "noise_median_pct": _round(noise_median, 1), "text": text,
            "kind": kind}


def pair_words(first_key, second_key):
    """Whether Compare would rank two runs together, from their comparability keys (comparability_key):
    {"together": bool, "fields": [the blocking fields that differ], "text": "" or one sentence that names them}."""
    fields = _blocking_differences(first_key, second_key)
    words = _differences(fields, [first_key, second_key])
    others = [word for word in words if word != WARM_LAP]
    text = "Compare would not rank these two together." if fields else ""
    if WARM_LAP in words:
        text += " One was flown with the warm lap, the other without it."
    if others:
        text += " They %s in: %s." % ("also differ" if WARM_LAP in words else "differ", _and(others))
    return {"together": not fields, "fields": fields, "text": text}


_PAIR_WORDS = {"noise": "within the noise", "unclear": "no clear change"}


def pair_reading(base, other, spread_pct=None, p50_spread_pct=None):
    """How `other` stands against `base` ({"fps", "p50_ms"} each), by the rule a lead is called with:
    {"fps_pct", "p50_pct", "word"}. The two spreads are those of the base's repeats, when it has repeats.

    fps_pct and p50_pct are 100 x (other - base) / base; a figure that is missing or not above 0 gives None for its
    percentage. word is "faster", "slower", "within the noise" or "no clear change", and None when a frame rate is
    missing or not above 0. The word follows Compare's rule, which measures the faster of the two against the slower:
    100 x (faster - slower) / slower for the frame rate, and the same for the median frame time. The percentages are
    against the base, so a row that shows between -2.92 % and -3 % can be called slower."""
    fps_base, fps_other = _number(_dict(base).get("fps")), _number(_dict(other).get("fps"))
    p50_base, p50_other = _number(_dict(base).get("p50_ms")), _number(_dict(other).get("p50_ms"))
    out = {"fps_pct": 100.0 * (fps_other - fps_base) / fps_base if fps_base and fps_other else None,
           "p50_pct": 100.0 * (p50_other - p50_base) / p50_base if p50_base and p50_other else None, "word": None}
    if not fps_base or not fps_other:
        return out
    ahead = fps_other >= fps_base
    there = {"fps": fps_base, "p50_ms": p50_base, "spread_pct": spread_pct, "p50_spread_pct": p50_spread_pct}
    here = {"fps": fps_other, "p50_ms": p50_other, "spread_pct": None, "p50_spread_pct": None}
    leader, behind = (here, there) if ahead else (there, here)
    kind = _lead_between(leader, behind, "the first", "the second", zone=True)["kind"]
    out["word"] = _PAIR_WORDS.get(kind) or ("faster" if ahead else "slower")
    return out


def rank(entries, caveats=()):
    """The 7.3.8 rules on per-build aggregates: {"ranking", "lead", "zone_leads"}.

    entries: builds as compare_data gives them (runner, build, label, fps, spread_pct, p50_ms, p50_spread_pct,
    n_used or n_valid, zones); the caller passes only builds that may be ranked together. caveats: sentences to
    append to the lead (caveat fields that differ, 7.3.8 rule 6)."""
    builds = []
    for entry in entries:
        build = dict(entry)
        build.setdefault("_display", build.get("runner"))
        build.setdefault("label", "%s %s" % (build["_display"], build.get("build")))
        for name in ("spread_pct", "p50_spread_pct", "p50_ms"):
            build.setdefault(name, None)
        build.setdefault("zones", [])
        build.setdefault("_capped", [])
        if _is_number(build.get("fps")) and build["fps"] > 0:
            builds.append(build)
    builds.sort(key=lambda build: -build["fps"])
    names = _names(builds)
    ranking = []
    for index, build in enumerate(builds):
        ranking.append({"rank": index + 1, "runner": build["runner"], "build": build["build"], "label": build["label"],
                        "fps": build["fps"], "delta_pct": _round(100.0 * (build["fps"] - builds[0]["fps"])
                                                                 / builds[0]["fps"], 1)})
    warnings = []
    for build in builds[:2]:
        if _is_number(build["spread_pct"]) and build["spread_pct"] > SPREAD_WARNING_PERCENT:
            warnings.append("repeats of %s spread %.1f %%" % (names[(build["runner"], build["build"])],
                                                             build["spread_pct"]))
    single = [build for build in builds[:2] if build.get("n_used", build.get("n_valid", 1)) == 1] \
        if len(builds) > 1 else []
    if len(single) == 2:
        warnings.append("one valid run each: the repeat spread is not known")
    else:
        warnings.extend("%s: one valid run: its spread is not known" % names[(build["runner"], build["build"])]
                        for build in single)
    caveats = list(caveats)
    if len(builds) < 2:
        text = ("no lead: only one build has figures, so there is nothing to rank it against" if builds
                else "no lead: no build has figures")
        return {"ranking": ranking, "zone_leads": [],
                "lead": {"winner": None, "margin_pct": None, "p50_longer_pct": None, "noise_mean_pct": None,
                         "noise_median_pct": None, "caveats": caveats, "warnings": warnings, "text": text}}
    first, second = builds[0], builds[1]
    name1, name2 = names[(first["runner"], first["build"])], names[(second["runner"], second["build"])]
    held = [names[(build["runner"], build["build"])] for build in builds if build["_capped"]]
    found = _lead_between(first, second, name1, name2)
    if held:
        found.update(winner=None, text="no lead: the title's 60 fps limit shaped part of the flight in %s "
                                       "(check cap.frame_interval_share)" % ", ".join(held))
    lead_record = {"winner": first["runner"] if found["winner"] else None, "winner_build": first["build"]
                   if found["winner"] else None}
    lead_record.update({key: found[key] for key in ("margin_pct", "p50_longer_pct", "noise_mean_pct",
                                                    "noise_median_pct")})
    lead_record.update(caveats=caveats, warnings=warnings,
                       text=found["text"] + ("; caveat: %s" % "; ".join(caveats) if caveats else ""))
    zone_leads = []
    for zone in first["zones"]:
        number = zone["zone"]
        others = [next((item for item in build["zones"] if item["zone"] == number), None) for build in builds]
        if any(item is None or not _is_number(item["fps"]) for item in others):
            zone_leads.append({"zone": number, "winner": None,
                               "text": "no lead: the zone was not flown in every ranked build"})
            continue
        capped = [names[(build["runner"], build["build"])] for build in builds if number in build["_capped"]]
        if capped:
            zone_leads.append({"zone": number, "winner": None,
                               "text": "no lead: the title's 60 fps limit shaped this zone in %s" % ", ".join(capped)})
            continue
        order = sorted(range(len(builds)), key=lambda index: -others[index]["fps"])
        top, runner_up = order[0], order[1]
        result = _lead_between(others[top], others[runner_up], names[(builds[top]["runner"], builds[top]["build"])],
                               names[(builds[runner_up]["runner"], builds[runner_up]["build"])], zone=True)
        zone_leads.append({"zone": number, "winner": builds[top]["runner"] if result["winner"] else None,
                           "text": result["text"]})
    return {"ranking": ranking, "lead": lead_record, "zone_leads": zone_leads}


def _job_record(run_dir, job_id):
    """job.json of the job a run belongs to: beside the runs folder, or in the data folder when the runs lie
    elsewhere. {} when there is none."""
    if not RUN_ID.match(job_id) or ".." in job_id:
        return {}
    beside = os.path.dirname(os.path.dirname(os.path.abspath(str(run_dir))))
    for root in _distinct((beside, paths.data_root())):
        record = _load_json(os.path.join(root, "jobs", job_id, "job.json"))
        if record is not None:
            return record
    return {}


def _not_flown(entries):
    """(items of `excluded`, {(runner, build): count}) for the runs of the compared jobs that were never flown: a job
    that is stopped skips the rest of its runs, and those leave no run folder. They are told of a build when every
    run it did fly in the job is compared (a few runs picked by hand are not the job), and of a build the job never
    came to when all that the job did fly is compared, unless a later run of that build is. The counts are of the
    first kind: repeats beside flown ones."""
    chosen, records, items, counts = {entry["id"] for entry in entries}, {}, [], {}
    for entry in entries:
        job = _dict(_dict(entry["_item"]["run"]).get("job")).get("id")
        if isinstance(job, str) and job not in records:
            records[job] = (os.path.dirname(os.path.abspath(entry["_item"]["dir"])),
                            _job_record(entry["_item"]["dir"], job))
    for folder, record in records.values():
        planned = _dicts(record.get("runs"))
        done = [item for item in planned if item.get("run_id") and find_run(folder, item["run_id"])]
        for item in planned:
            build = (item.get("runner"), item.get("build"))
            if item.get("run_id") or item.get("status") in ("planned", "running") \
                    or not all(isinstance(part, str) for part in build):
                continue
            flown = [other["run_id"] for other in done if (other.get("runner"), other.get("build")) == build]
            if not chosen.issuperset(flown or [other["run_id"] for other in done]) or not flown and any(
                    (entry["runner"], entry["build"]) == build
                    and entry["_created"] > str(record.get("started_utc") or "") for entry in entries):
                continue
            if flown:
                counts[build] = counts.get(build, 0) + 1
            items.append({
                "run": None, "runner": build[0], "build": build[1], "repeat": item.get("repeat"),
                "label": "%s %s" % (item.get("display_name") or build[0], item.get("build_label") or build[1]),
                "reason": "not flown: " + ("rbench did not start it" if item.get("status") != "skipped" else
                                           "the job was stopped before it" if record.get("status") == "stopped"
                                           else "the job ended before it")})
    return items, counts


def _compare(run_dirs, include_invalid=False):
    """(compare_data dict, the run entries in selection order)."""
    seen, loaded = set(), []
    for run_dir in run_dirs:
        normal = os.path.normcase(os.path.abspath(str(run_dir)))
        if normal not in seen:
            seen.add(normal)
            loaded.append(load_run(run_dir))
    entries = [_run_entry(item) for item in loaded]
    excluded = []
    for entry in entries:
        valid = entry["verdict"] in ("valid", "valid_with_warnings")
        if entry["fps_mean_of_zones"] is None:
            excluded.append({"run": entry["id"], "reason": "no mean of zones: the run has no figures"
                             if valid else _exclusion_reason(entry["_item"], entry["_verdict"])})
        elif not valid and not include_invalid:
            excluded.append({"run": entry["id"], "reason": _exclusion_reason(entry["_item"], entry["_verdict"])})
        else:
            entry["used"] = True
    # Runs of one build are repeats: numbered by the job when it recorded them, else by their start.
    groups = {}
    for entry in entries:
        groups.setdefault((entry["runner"], entry["build"]), []).append(entry)
    for runs in groups.values():
        ordered = sorted(runs, key=lambda entry: entry["_created"])
        for index, entry in enumerate(ordered):
            if entry["repeat"] is None:
                entry["repeat"] = index + 1
        used = [entry for entry in ordered if entry["used"]]
        if len(used) > 1:
            # A repeat whose blocking fields differ from its build's other repeats is left out with the field named.
            # The id decides between runs of the same second, so that the order of the selection never does.
            used.sort(key=lambda entry: (entry["_created"], entry["id"]))
            keys = [entry["_key"] for entry in used]
            kept = shared_key([keys[place] for place in agreeing(keys)])
            for entry in used:
                fields = _blocking_differences(kept, entry["_key"])
                if fields:
                    entry["used"] = False
                    excluded.append({"run": entry["id"], "reason": "its conditions differ from the other repeats of "
                                     "its build: %s" % ", ".join(_differences(fields, [kept, entry["_key"]]))})
    skipped, not_flown = _not_flown(entries)
    excluded += skipped
    builds = [_aggregate(runner, key, runs, not_flown.get((runner, key), 0))
              for (runner, key), runs in groups.items()]
    usable = [build for build in builds if build["n_used"]]
    used_runs = [entry for entry in entries if entry["used"]]

    # Rule 6: the largest group of builds in which every two may be ranked together is ranked, when there is only one
    # that large. A build that does not record a field fits every value of it, but the group never holds two.
    keys = [shared_key([entry["_key"] for entry in groups[(build["runner"], build["build"])] if entry["used"]])
            for build in usable]
    rivals = _rivals(keys)
    members, only = _largest_group(rivals)
    not_ranked, ranked = [], []

    def leave_out(place, fields, reason):
        build = usable[place]
        not_ranked.append({"runner": build["runner"], "build": build["build"], "label": build["label"],
                           "fields": fields, "reason": reason})

    if only:
        ranked = [usable[place] for place in members]
        reference = shared_key([keys[place] for place in members])
        for kind in sorted(_kinds(rivals), key=len, reverse=True):
            for place in kind:
                fields = _blocking_differences(reference, keys[place])
                if fields:
                    leave_out(place, fields, "not ranked: %s" % _differ(
                        _differences(fields, [reference, keys[place]])))
    else:
        fields = [field for field in RANKING_FIELDS if _apart(field, [key[field] for key in keys])]
        reason = ("not ranked: the builds differ in %s, and no group of builds with equal conditions is the largest%s"
                  % (_and(_differences(fields, keys)), _between_groups(usable, keys, rivals)))
        for place in range(len(usable)):
            leave_out(place, fields, reason)
    for build in builds:
        if not build["n_used"]:
            not_ranked.append({"runner": build["runner"], "build": build["build"], "label": build["label"],
                               "fields": [], "reason": "not ranked: none of its runs is usable (see excluded)"})

    key = _key_summary(used_runs, ranked)
    caveats = _caveats(key, ranked, used_runs)
    result = rank(ranked, caveats)
    if not ranked and len(usable) > 1:
        fields = _differences(not_ranked[0]["fields"], keys) if not_ranked else []
        result["lead"]["text"] = ("no lead: the builds were not made under the same conditions (%s)"
                                  % _differ(fields) if fields
                                  else "no lead: no group of builds was made under the same conditions")
    if include_invalid and any(entry["verdict"] not in ("valid", "valid_with_warnings") for entry in used_runs):
        result["lead"]["warnings"].insert(0, "invalid runs are included: this is no result")
    if any("fake" in run_flags(entry["_item"]["run"]) for entry in used_runs):
        result["lead"]["warnings"].insert(0, "fake runs are included: they test the tool and measure nothing")
    runs = [{name: value for name, value in entry.items() if not name.startswith("_")} for entry in entries]
    data = {
        "schema": COMPARE_SCHEMA, "metric": COMPARE_METRIC, "include_invalid": bool(include_invalid),
        "runs": runs, "builds": [_public_build(build) for build in builds], "key": key,
        "ranking": result["ranking"], "lead": result["lead"], "zone_leads": result["zone_leads"],
        "pooled": [{"build": build["build"], "runner": build["runner"], "fps": build["fps_pooled"]} for build in usable],
        "not_ranked": not_ranked, "excluded": excluded,
    }
    return data, entries


def _between_groups(builds, keys, rivals):
    """The end of the sentence for builds of which no group is the largest: which of them fit more than one group,
    because they do not tell a field in which the others differ; "" when none does."""
    between, unknown = [], set()
    for place, key in enumerate(keys):
        fitting = [other for index, other in enumerate(keys) if not rivals[place] >> index & 1]
        fields = [field for field in RANKING_FIELDS
                  if key[field] is None and len(_distinct(other[field] for other in fitting)) > 1]
        if fields:
            between.append(place)
            unknown.update(fields)
    if not between:
        return ""
    names = _names(builds)
    who = _and(sorted(names[(builds[place]["runner"], builds[place]["build"])] for place in between)) \
        if len(between) <= 3 else "%d builds" % len(between)
    return "; %s more than one group, because not all of %s conditions are known (%s)" % (
        who + (" fits" if len(between) == 1 else " fit"), "its" if len(between) == 1 else "their",
        _and(field for field in RANKING_FIELDS if field in unknown))


def _and(items):
    items = list(items)
    if len(items) < 2:
        return "".join(items)
    return "%s and %s" % (", ".join(items[:-1]), items[-1])


def _differ(words):
    """The differing fields with their verb: "power differs", "zones differ", "route and hook differ"."""
    return "%s differ%s" % (_and(words), "s" if len(words) == 1 and words[0] != "zones" else "")


def _key_summary(used_runs, ranked):
    """The key block of compare_data: each field in its class, over the runs that are used."""
    key = {"blocking": {"same": [], "different": []}, "caveat": {"same": [], "different": [], "not_recorded": []},
           "information": [], "unknown": []}
    for field in KEY_FIELDS:
        values = [entry["_key"].get(field) for entry in used_runs]
        recorded = _distinct(values)
        if not used_runs or not recorded:
            key["unknown"].append(field)
            continue
        missing = [entry["id"] for entry, value in zip(used_runs, values) if value is None]
        kind = FIELD_CLASSES[field]
        apart = kind == "blocking" and _apart(field, values)
        if field == SETTINGS_FIELD and not apart and any(_told(field, value) is None for value in recorded):
            kind = "caveat"
        if missing and kind != "information":
            key["caveat"]["not_recorded"].append([field, missing])
        if apart and len(recorded) == 1:
            recorded.append("not recorded")         # a new game, and a run that records no save (_comparable)
        if kind == "information":
            key["information"].append([field, recorded])
        elif len(recorded) == 1:
            key[kind]["same"].append([field, recorded[0]])
        else:
            key[kind]["different"].append([field, recorded])
    different = key["blocking"]["different"]
    words = _differences([field for field, _values in different], [entry["_key"] for entry in used_runs])
    key["blocking"]["different"] = [item for item in different if item[0] in words]
    if WARM_LAP in words:
        laps = next(item for item in key["caveat"]["different"] if item[0] == WARM_FIELD)
        key["caveat"]["different"].remove(laps)
        key["blocking"]["different"].insert(0, ["warm lap", ["no" if lap == "none" else "yes" for lap in laps[1]]])
    left_out = _distinct(", ".join(_left_out(entry["_item"]["run"])) or "none" for entry in used_runs)
    if len(left_out) > 1 and "preset" not in words:     # a preset of the user's names them itself (_left_out_words)
        key["caveat"]["different"].append([LEFT_OUT_FIELD, left_out])
    return key


def _who_has(runs, field, values):
    """The differing values of a field, each with the runners that have it ("Some Runner: without Streamline"),
    when every runner has one value only; else the values alone (two runs of one runner differ)."""
    owners = {}
    for entry in runs:
        owners.setdefault(entry["_display"], set()).add(entry["_key"].get(field))
    if any(len(found) > 1 for found in owners.values()):
        return [str(value) for value in values]
    return ["%s: %s" % (_and(sorted(name for name, found in owners.items() if value in found)), value)
            for value in values]


def _caveats(key, ranked, used_runs):
    """The sentences appended to the lead: the caveat fields that differ among the ranked builds and the fields
    some of their runs do not record."""
    members = {(build["runner"], build["build"]) for build in ranked}
    runs = [entry for entry in used_runs if (entry["runner"], entry["build"]) in members]
    out = []
    for field in CAVEAT_FIELDS + (SETTINGS_FIELD,):
        values = _distinct(entry["_key"].get(field) for entry in runs)
        if field == SETTINGS_FIELD:
            if any(str(value).startswith(NOT_PROVEN) for value in values) and len(ranked) > 1:
                out.append("game settings in force not proven in %s" % _and(sorted({
                    entry["_display"] for entry in runs if str(entry["_key"].get(field)).startswith(NOT_PROVEN)})))
            continue
        if len(values) > 1:
            out.append("%s differs (%s)" % (field, "; ".join(_who_has(runs, field, values))))
    unfront = [entry for entry in runs if set(WINDOW_FLAGS) & set(run_flags(entry["_item"]["run"]))]
    if unfront:
        out.append("in %d run%s the game was not in front, or another window lay over it" % (
            len(unfront), "" if len(unfront) == 1 else "s"))
    if len(ranked) > 1:
        left_out = {build: _distinct(key for entry in runs if (entry["runner"], entry["build"]) == build
                                     for key in _left_out(entry["_item"]["run"])) for build in members}
        if len(_distinct(map(sorted, left_out.values()))) > 1:
            out.extend("%s flew without the preset's %s, which it does not know" % (name, _and(left_out[build]))
                       for build, name in _names(ranked).items() if left_out[build])
        for field in KEY_FIELDS:
            missing = [entry for entry in runs if entry["_key"].get(field) is None]
            if missing and len(missing) < len(runs) and FIELD_CLASSES[field] != "information":
                out.append("%s not recorded in %d run%s" % (field, len(missing), "" if len(missing) == 1 else "s"))
    return out


def compare_data(run_dirs, include_invalid=False):
    """The comparison of run folders as data (rbench-compare-1, design 7.3.8). Never raises on a missing or
    damaged folder: such a run is listed under excluded."""
    return _compare(list(run_dirs), include_invalid)[0]


def shown_condition(field, value):
    """A key value as a reader gets it (the pages, the report): the kind of save in the setup's word for it. The key
    itself, which the JSON export holds, keeps the record's word."""
    from rbench import save
    return save.kind_words(value) if field == "save kind" else value


def compare_page(run_dirs, include_invalid=False):
    """compare_data for the window (Compare and Home), with what only a reader needs: each run's "status", because a
    run that failed is called that and not invalid, and the information in words (shown_condition)."""
    data, entries = _compare(list(run_dirs), include_invalid)
    for run, entry in zip(data["runs"], entries):
        run["status"] = _dict(entry["_item"]["run"]).get("status")
    data["key"]["information"] = [[field, [shown_condition(field, value) for value in values]]
                                  for field, values in data["key"]["information"]]
    return data


def shown_mean(results):
    """The run's mean of zones for a page, or None when a measured pass holds too few frames to be a figure at all
    (a capture that lost its frames: one frame is no frame rate)."""
    results = _dict(results)
    for zone in _list(results.get("zones")):
        zone = _dict(zone)
        share = _dict(zone.get("diagnostics")).get("frames_cover_share")
        if not isinstance(share, (int, float)) or isinstance(share, bool):
            # A run analysed before the share was recorded: the same figure from what it does hold (frames at
            # their mean rate against the length of the window).
            frames, rate, window = _number(zone.get("samples")), _number(zone.get("fps_mean")), _number(
                zone.get("window_s"))
            share = frames / rate / window if frames and rate and window else None
        if isinstance(share, (int, float)) and share < 0.5:
            return None
    return _number(results.get("fps_mean_of_zones"))


def summary_of(item):
    """(run_summary's row, the verdict it was made with) for a run whose three files are loaded already (load_run):
    a caller that needs more of the same files reads them once. It may raise on a record of an unexpected shape;
    run_summary catches that."""
    run, results = _dict(item["run"]), _dict(item["results"])
    verdict = validity(item["run"], item["results"], item["checks"])
    grouped = _checks_by_status(item["checks"])
    build = build_of(run)
    route = _dict(run.get("route"))
    created = run.get("created_utc") if isinstance(run.get("created_utc"), str) else None
    return {
        "id": _run_id(item), "schema": run.get("schema"), "created_utc": created,
        "date": created[:10] if created else None, "runner": build["runner"] if run else None,
        "runner_name": build["display"] if run else None, "build": build["key"] if run else None,
        "build_label": build["label"] if run else None, "version": _dict(run.get("runner")).get("version"),
        "preset": _dict(run.get("preset")).get("name"), "zones": _list(route.get("zones")),
        "weather": weather.choice_of_run(run),
        "warm_lap": route.get("warm_lap"), "label": run.get("label") or "", "status": run.get("status"),
        "verdict": verdict["verdict"], "fps_mean_of_zones": shown_mean(results),
        "counts": {status: len(grouped.get(status, [])) for status in ("pass", "warn", "fail", "unknown")},
        "fails": sorted({str(check.get("id")) for check in grouped.get("fail", [])}),
        "job": _dict(run.get("job")).get("id"),
        "mode": "timed" if is_timed_run(run) else "route",
        "start": runners.start_of_run(run) if run else None,
        "scene": _dict(run.get("timed")).get("scene") if is_timed_run(run) else None,
        "standard": _dict(_dict(run.get("timed")).get("standard")).get("name") if is_timed_run(run) else None,
    }, verdict


def run_summary(run_dir):
    """One row of the run history: id, date, runner, build, preset, zones, label, verdict, mean of zones and the
    check counts. Never raises; an unreadable folder gives a row whose fields are None."""
    try:
        return summary_of(load_run(run_dir))[0]
    except Exception as error:   # one damaged folder must not take the history down
        return {"id": os.path.basename(os.path.normpath(str(run_dir))), "verdict": "invalid", "fps_mean_of_zones": None,
                "problem": "%s: %s" % (type(error).__name__, error)}


# ---- the run history and the run page (design 7.3.9: GET /api/runs, GET and PUT /api/runs/<id>)

RUN_DETAIL_SCHEMA = "rbench-run-detail-1"
# run.json statuses while the harness still writes the file: its label is not changed then.
LIVE_STATUSES = ("preparing", "prepared", "running")
RUN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
LABEL_MAX_CHARS = 200
FIGURE_KEYS = (("seconds", "window_s"), ("frames", "samples"), ("fps", "fps_mean"), ("low_1pct_fps", "low_1pct_fps"),
               ("low_0_1pct_fps", "low_0_1pct_fps"), ("p50_ms", "frametime_p50_ms"), ("p95_ms", "frametime_p95_ms"),
               ("p99_ms", "frametime_p99_ms"), ("p99_9_ms", "frametime_p99_9_ms"),
               ("frames_over_100ms", "frames_over_100ms"), ("worst_ms", "worst_frame_ms"))


class LabelError(ValueError):
    """A label that cannot be set: not text, too long, a control character, or the run is still being written."""


def find_run(runs_dir, run_id):
    """The folder of the run run_id below runs_dir, or None. The id must be a plain folder name (letters, digits,
    '.', '_' and '-', no '..'), so a request can never reach outside the runs folder."""
    if not isinstance(run_id, str) or not RUN_ID.match(run_id) or ".." in run_id:
        return None
    folder = os.path.join(str(runs_dir), run_id)
    return folder if os.path.isfile(os.path.join(folder, "run.json")) else None


def list_runs(runs_dir, runner=None, preset=None, verdict=None, q=None, limit=None):
    """The run history (GET /api/runs): run_summary of each run folder below runs_dir, newest first, kept when it
    matches runner (id), preset (name), verdict and q (text found in the label, the id, the build or the runner's
    name, any case); at most limit rows. A folder without run.json is no run; an unreadable runs_dir gives []."""
    try:
        names = os.listdir(str(runs_dir))
    except OSError:
        return []
    needle = str(q).strip().lower() if q else ""
    rows = []
    for name in names:
        folder = os.path.join(str(runs_dir), name)
        if not os.path.isfile(os.path.join(folder, "run.json")):
            continue
        row = run_summary(folder)
        if (runner and row.get("runner") != runner) or (preset and row.get("preset") != preset) \
                or (verdict and row.get("verdict") != verdict):
            continue
        if needle and needle not in " ".join(str(row.get(key) or "") for key in
                                             ("label", "id", "build_label", "runner_name", "runner")).lower():
            continue
        rows.append(row)
    rows.sort(key=lambda row: (str(row.get("created_utc") or ""), str(row.get("id"))), reverse=True)
    if limit is not None:
        rows = rows[:max(0, int(limit))]
    return rows


def latest_repeats(rows):
    """The ids to compare when nothing is chosen, from list_runs' rows (newest first): for each runner its newest
    valid run together with that runner's other finished runs of the same job, so that every repeat counts. An invalid
    repeat comes along: the comparison leaves it out and says so. So does an invalid run in one of these jobs of a
    runner that has flown no valid one since. Timed runs are a different measurement and are
    taken only when there is no valid flight at all. In the same way a flight that started a new game, which is never
    ranked with flights from a save, is taken only when there is no valid flight from a save: one such run from the
    command line does not change what the window compares."""
    valid = [row for row in rows if row.get("verdict") in ("valid", "valid_with_warnings")]
    mode = "route" if any(row.get("mode") == "route" for row in valid) else "timed"
    valid = [row for row in valid if row.get("mode") == mode]
    from_a_save = [row for row in valid if row.get("start") != runners.START_NEW_GAME]
    newest = {}
    for row in from_a_save or valid:
        newest.setdefault(row.get("runner"), row)
    jobs = {row["job"] for row in newest.values() if row.get("job")}
    taken, passed = [], set()           # passed: the runners whose newest valid run has been met, going back in time
    for row in rows:
        runner = row.get("runner")
        first = newest.get(runner)
        if first is not None and row["id"] == first["id"]:
            passed.add(runner)
        if row.get("mode") != mode or row.get("status") in LIVE_STATUSES:
            continue
        own = first is not None and (row["id"] == first["id"]
                                     or bool(first.get("job")) and row.get("job") == first["job"])
        if own or row.get("job") in jobs and runner not in passed \
                and row.get("verdict") not in ("valid", "valid_with_warnings"):
            taken.append(row["id"])
    return taken


def _zone_figures(entry):
    figures = {"zone": entry.get("zone"), "pass": entry.get("pass"), "name": entry.get("name") or ""}
    for name, key in FIGURE_KEYS:
        value = entry.get(key)
        figures[name] = value if _is_number(value) else None
    return figures


def _seconds_between(run, first, second):
    timeline, hz = _dict(run.get("timeline_qpc")), run.get("qpc_hz")
    start, end = timeline.get(first), timeline.get(second)
    if not (_is_number(start) and _is_number(end) and _is_number(hz)) or not start or not end or hz <= 0 \
            or end < start:
        return None
    return round((end - start) / float(hz), 1)


def run_detail(run_dir):
    """Everything the run page shows (GET /api/runs/<id>), as data: {"schema": "rbench-run-detail-1", "summary"
    (run_summary), "verdict" ({verdict, reasons, warnings, complete}), "failure" (failure_words: the plain words for
    the one of the reasons that says how the run ended, None for a run that came to its end), "overall" and "zones"
    and "warm_lap_zones" (figures: seconds, frames, fps, low_1pct_fps, low_0_1pct_fps, p50_ms, p95_ms, p99_ms, p99_9_ms,
    frames_over_100ms, worst_ms), "fps_mean_of_zones", "timing" ({world_reached_s, run_s}), "checks" ({counts,
    issues: the checks that did not pass, each with its sentence}), "flags" ([{flag, text}]), "conditions"
    ([{field, class, value}], value None = not recorded), "capture" ({backend, broker_version, tool}), "files"
    ([{name, bytes}] of the folder's top level), "memory" (memory.of_run, None when not recorded),
    "screenshots" ({taken, missed} of shots.of_run, None when the run was not asked for any)}.
    Never raises for a damaged folder: what is missing is None or [].
    For the local page only: an export goes through export.py, which sanitizes."""
    item = load_run(run_dir)
    run, results, checks = _dict(item["run"]), _dict(item["results"]), item["checks"]
    verdict = validity(item["run"], item["results"], checks)
    passes = _list(run.get("passes"))
    grouped = _checks_by_status(checks)
    issues = []
    for status in ("fail", "warn", "unknown"):
        for check in grouped.get(status, []):
            words = check_words(check, passes)
            issues.append({"id": check.get("id"), "scope": check.get("scope") or "run", "status": status,
                           "expected": check.get("expected"), "observed": check.get("observed"),
                           "evidence": check.get("evidence"), "text": _check_sentence(check, passes),
                           "headline": words["headline"], "advice": words["advice"], "where": words["where"],
                           "details": words["details"]})
    key = comparability_key(item["run"], item["results"], checks, run_dir)
    capture = _dict(run.get("capture"))
    files = []
    try:
        for name in sorted(os.listdir(run_dir)):
            path = os.path.join(run_dir, name)
            if os.path.isfile(path):
                files.append({"name": name, "bytes": os.path.getsize(path)})
            elif name == shots.FOLDER:
                with os.scandir(path) as pictures:
                    sizes = [picture.stat().st_size for picture in pictures if picture.is_file()]
                files.append({"name": "%s (%d files)" % (name, len(sizes)), "bytes": sum(sizes)})
    except OSError:
        pass
    overall = _dict(results.get("overall"))
    lab_part = extras = None
    if is_timed_run(run):
        try:
            from rbench import timed
            extras = timed.recording_extras(run_dir, run)
        except Exception as error:   # an extra of the run page: it stands without it
            extras = {"smoothness": None, "memory": None, "stutter_rule": "",
                      "problem": "%s: %s" % (type(error).__name__, error)}
        try:
            from rbench import lab
            lab_part = lab.lab_report(run_dir, run, verdict["verdict"])
        except Exception as error:   # the Lab card is an extra: the run page stands without it
            lab_part = {"title": "PortWatch Lab", "usable": False, "numbers": {}, "notes": [], "standard": None,
                        "rule": "", "problems": ["%s: %s" % (type(error).__name__, error)], "log_name": None}
    return {
        "schema": RUN_DETAIL_SCHEMA, "summary": run_summary(run_dir), "lab": lab_part, "timed": extras,
        "verdict": verdict, "failure": failure_words(run),
        "overall": dict(_zone_figures(overall), zone=None, name="all zones (pooled)") if overall else None,
        "fps_mean_of_zones": shown_mean(results),
        "zones": [_zone_figures(entry) for entry in _dicts(results.get("zones"))],
        "warm_lap_zones": [_zone_figures(entry) for entry in _dicts(results.get("warm_lap_zones"))],
        "timing": {"world_reached_s": _seconds_between(run, "runner_started", "first_event"),
                   "run_s": _seconds_between(run, "runner_started", "runner_exited")},
        "checks": {"counts": {status: len(grouped.get(status, [])) for status in ("pass", "warn", "fail", "unknown")},
                   "issues": issues, "present": checks is not None},
        "flags": [{"flag": flag, "text": flag_words(flag, run)} for flag in run_flags(run)],
        "conditions": [{"field": field, "class": FIELD_CLASSES[field], "value": shown_condition(field, key.get(field))}
                       for field in KEY_FIELDS],
        "capture": {"backend": capture.get("backend"), "broker_version": capture.get("broker_version"),
                    "tool": capture.get("tool")},
        "files": files, "memory": memory.of_run(run), "screenshots": shots.of_run(run, run_dir),
    }


def set_label(run_dir, label):
    """Set a finished run's label (PUT /api/runs/<id>) in its run.json, rewrite its report.md when it has one, and
    return its run_summary. Raises LabelError for a label that is not text, longer than LABEL_MAX_CHARS or holds a
    control character, and while the harness still writes the run (status preparing, prepared or running);
    OSError when the folder cannot be read or written."""
    if not isinstance(label, str):
        raise LabelError("the label must be text")
    label = label.strip()
    if len(label) > LABEL_MAX_CHARS:
        raise LabelError("the label is longer than %d characters" % LABEL_MAX_CHARS)
    if any(ord(char) < 32 or ord(char) == 127 for char in label):
        raise LabelError("the label holds a control character")
    path = os.path.join(run_dir, "run.json")
    with open(path, "r", encoding="utf-8-sig") as handle:
        record = json.load(handle)
    if not isinstance(record, dict):
        raise LabelError("run.json does not hold a run record")
    if record.get("status") in LIVE_STATUSES:
        raise LabelError("the run is still being written (status %s): its label can be changed when it has ended"
                         % record.get("status"))
    record["label"] = label
    temporary = path + ".label.tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=1)            # as runone.write_run writes it
        handle.write("\n")
    fileio.replace(temporary, path)
    if os.path.isfile(os.path.join(run_dir, REPORT_NAME)):
        write_report(run_dir)
    return run_summary(run_dir)


def _spread_words(value):
    return "not known (one run)" if value is None else "%.2f %%" % value


def _value_words(field, value):
    if isinstance(value, list):
        return "; ".join(str(shown_condition(field, item)) for item in value)
    return str(value)


def _compare_markdown(data, entries):
    lines = ["# Comparison of %d run%s" % (len(entries), "" if len(entries) == 1 else "s"), ""]
    if not entries:
        lines.append("No run folder was given.")
        return "\n".join(lines) + "\n"
    builds = data["builds"]
    by_key = {(build["runner"], build["build"]): build for build in builds}
    lead_record = data["lead"]
    lines.extend(["## Result", "", "Lead: %s." % lead_record["text"], ""])
    lines.extend("- Warning: %s." % warning for warning in lead_record["warnings"])
    for item in data["zone_leads"]:
        name = next((zone["name"] for build in builds for zone in build["zones"] if zone["zone"] == item["zone"]), "")
        lines.append("- Zone %s: %s." % (("%s %s" % (item["zone"], name)).strip(), item["text"]))
    for item in data["not_ranked"]:
        lines.append("- %s: %s." % (item["label"], item["reason"]))
    for item in data["excluded"]:
        lines.append("- Left out, %s: %s." % ("run %s" % item["run"] if item["run"] else
                                              "%s, repeat %s" % (item["label"], item["repeat"]), item["reason"]))
    lines.extend(["", "The unit is the runner build: the repeats of a build are summed up by their median and never "
                  "ranked against each other. The metric is the mean of the zones' frame rates (each zone the same "
                  "weight).", "", NOISE_TEXT, ""])

    lines.extend(["## Ranking", ""])
    rows = []
    ranked = set()
    for item in data["ranking"]:
        build = by_key[(item["runner"], item["build"])]
        ranked.add((item["runner"], item["build"]))
        rows.append([str(item["rank"]), build["label"], _fmt(build["fps"]), "%d of %d" % (build["n_used"], build["n_runs"]),
                     _spread_words(build["spread_pct"]),
                     "leader" if item["rank"] == 1 else "%+.1f %%" % item["delta_pct"],
                     _fmt(build["p50_ms"]), _fmt(build["low_1pct_fps"]), _fmt(build["fps_pooled"])])
    for build in builds:
        if (build["runner"], build["build"]) not in ranked:
            rows.append(["-", build["label"], _fmt(build["fps"]), "%d of %d" % (build["n_used"], build["n_runs"]),
                         _spread_words(build["spread_pct"]), "not ranked",
                         _fmt(build["p50_ms"]), _fmt(build["low_1pct_fps"]), _fmt(build["fps_pooled"])])
    lines.extend(_table(["#", "Runner build", "Mean of zones (fps)", "Runs used", "Spread", "vs leader",
                         "Median frame time (ms)", "1 % low (fps)", "Pooled fps (information)"], rows))
    lines.append("")

    if any(build["vram_mb"] or build["ram_mb"] for build in builds):
        lines.extend(["## Memory", "", "The most the game used in the measured flights, the median of the build's "
                      "repeats. Information: it never decides the ranking.", ""])
        lines.extend(_table(["Runner build", "Video memory", "RAM"],
                            [[build["label"]] + [memory.gigabytes(value) if value else "not measured"
                                                 for value in (build["vram_mb"], build["ram_mb"])] for build in builds]))
        lines.append("")

    numbers = []
    for build in builds:
        for zone in build["zones"]:
            if (zone["zone"], zone["name"]) not in numbers:
                numbers.append((zone["zone"], zone["name"]))
    if numbers:
        leads = {item["zone"]: item["text"] for item in data["zone_leads"]}
        lines.extend(["## Zones", "", "Mean FPS of each zone, the median of the build's repeats; higher is better.", ""])
        rows = []
        for number, name in sorted(numbers, key=lambda pair: str(pair[0])):
            cells = []
            for build in builds:
                zone = next((item for item in build["zones"] if item["zone"] == number), None)
                cells.append(_fmt(zone["fps"]) if zone else "-")
            rows.append([("%s %s" % (number, name)).strip()] + cells + [leads.get(number, "-")])
        lines.extend(_table(["Zone"] + [build["label"] for build in builds] + ["Lead"], rows))
        lines.append("")

    key = data["key"]
    lines.extend(["## Can these builds be compared?", ""])
    for title, pairs in (("The same in every run (blocking)", key["blocking"]["same"]),
                         ("Different (blocking: builds that differ are not ranked together)", key["blocking"]["different"]),
                         ("The same in every run (caveat)", key["caveat"]["same"]),
                         ("Different (caveat: named beside the lead, never a block)", key["caveat"]["different"]),
                         ("Not recorded in some runs (caveat)", key["caveat"]["not_recorded"]),
                         ("Information", key["information"])):
        if pairs:
            lines.append("- %s: %s." % (title, "; ".join("%s: %s" % (field, _value_words(field, value))
                                                         for field, value in pairs)))
    if key["unknown"]:
        lines.append("- Not recorded in any run, so not compared: %s." % ", ".join(key["unknown"]))
    lines.append("")

    loaded = [entry["_item"] for entry in entries]
    labels = _columns(loaded)
    lines.extend(["## Runs", ""])
    lines.extend(_table(["Run", "Column", "Runner build", "Repeat", "Verdict", "Used", "Mean of zones", "Pooled fps",
                         "Median frame time (ms)", "1 % low"],
                        [[entry["id"], label, "%s %s" % (entry["_display"], entry["build_label"]), str(entry["repeat"]),
                          VERDICT_WORDS[entry["verdict"]], "yes" if entry["used"] else "no",
                          _fmt(entry["fps_mean_of_zones"]), _fmt(entry["fps_pooled"]), _fmt(entry["frametime_p50_ms"]),
                          _fmt(entry["low_1pct_fps"])] for entry, label in zip(entries, labels)]))
    lines.append("")

    modes = []
    for item in loaded:
        seen = set()
        for zone in _list(_dict(item["results"]).get("zones")):
            seen.update(str(mode) for mode in _list(_dict(_dict(zone).get("diagnostics")).get("present_modes")))
        modes.append("; ".join(sorted(seen)) or "-")
    title_rows, title_differing = _title_rows(loaded, labels)
    lines.extend(["## The game's own settings", "",
                  "The settings the presets pin in the game itself, the game's start values, the game's settings file "
                  "the run could load, and the settings profile container. 'unproven' means the run's files do not "
                  "show the value.", ""])
    lines.extend(_table([""] + labels, title_rows))
    if title_differing:
        lines.extend(["", "**These settings of the game differ between the runs:** %s." % ", ".join(title_differing)])
    lines.append("")
    lines.extend(["## How the frames reached the screen", ""])
    lines.extend(_table([""] + labels, [["Present mode"] + modes]))
    if len({mode for mode in modes if mode != "-"}) > 1:
        lines.extend(["", "The present mode differs between the runs. Frames that go through the desktop compositor "
                      "wait for it, which can change frame pacing; keep that in mind when reading the figures."])
    lines.append("")
    lines.extend(["## Validity of each run", ""])
    for label, entry in zip(labels, entries):
        verdict = entry["_verdict"]
        lines.append("- **%s** (%s): %s" % (label, entry["id"], VERDICT_WORDS[verdict["verdict"]]))
        lines.extend("  - %s" % reason for reason in verdict["reasons"])
        lines.extend("  - Warning: %s" % warning for warning in verdict["warnings"])
    return "\n".join(lines).rstrip("\n") + "\n"


def compare(run_dirs, include_invalid=False):
    """Markdown rendering of compare_data (the CLI and exports). Never raises on a missing or damaged folder."""
    try:
        data, entries = _compare(list(run_dirs), include_invalid)
        return _compare_markdown(data, entries)
    except Exception as error:   # the caller prints or stores the text; a damaged folder must not take it down
        return "# Comparison\n\nThe comparison could not be made (%s: %s).\n" % (type(error).__name__, error)
