# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Whether the game's frames can be seen on a screen: the rules shared by the preflight, the run record, the
checks, the analysis and the report.

winutil.display_state() reads the state from Windows; everything here works on the dict it returns (or on a
stand-in of the same shape), so it needs no Windows call and can be tested anywhere.

The reason this matters (2026-12-15): two runs of one runner with the laptop's lid closed and no other screen flew
the whole route, but PresentMon wrote no capture file, and two more PresentMon sessions for every process recorded
nothing either, not even the desktop compositor. Windows still reported the console display as on. The cause, no
frame shown on any screen, is inferred from those runs; it has not been proven with the lid open. A closed laptop
also cools differently, so such runs are not comparable with lid-open runs in any case.

A display state:

    {"lid": "open" | "closed" | None,                 None: unknown (a desktop has no lid switch)
     "console_display": "on" | "off" | "dimmed" | None,
     "monitor_power": "on" | "off" | None,
     "monitors": [{"technology", "internal", "name", "width", "height", "refresh_hz"}] | None,
                                                       the active display paths; None when they cannot be read
     "shown": True | False | None,                    frames can be seen on some screen; None: cannot be told
     "shown_reason": "...",                           why shown has its value
     "reasons": {field: "..."},                       why a field is None
     "source": "windows" | "stand-in",
     "utc": "..."}
"""

LID_VALUES = {0: "closed", 1: "open"}
CONSOLE_VALUES = {0: "off", 1: "on", 2: "dimmed"}
MONITOR_POWER_VALUES = {0: "off", 1: "on"}
# The output technologies of a built-in panel (DISPLAYCONFIG_VIDEO_OUTPUT_TECHNOLOGY).
INTERNAL_TECHNOLOGIES = ("internal", "displayport_embedded", "udi_embedded", "lvds")

NOT_SHOWN_LID = "the lid was closed and no other screen was active, so no frame was shown"
NOT_SHOWN_OFF = "Windows had switched the display off, so no frame was shown"
NOT_SHOWN_RECORDED = "run.json records that the game's frames could not be seen on any screen"
COOLING = "a closed laptop cools differently from an open one"
DOCS = "docs\\user-guide.md, section \"The game must be on a screen\""

FLAG_NOT_SHOWN = "display_not_shown"
FLAG_LID_CHANGED = "lid_changed"
FLAG_WORDS = {
    FLAG_NOT_SHOWN: "the game's frames could not be seen on any screen at the start or at the end of the run (the lid "
                    "closed with no other screen, or the display off): PresentMon records nothing then, and a closed "
                    "laptop cools differently; not a run to compare",
    FLAG_LID_CHANGED: "the laptop's lid was opened or closed during the run: the cooling changed during the "
                      "measurement",
}

# RBENCH_FAKE_DISPLAY: the stand-in a run with "fake": true uses instead of this PC's real display state, so that
# tests never depend on the PC's lid.
FAKE_VARIANTS = ("open", "lid_closed", "lid_closed_external", "off", "dimmed", "unknown", "lid_closes")


def is_internal(technology):
    return technology in INTERNAL_TECHNOLOGIES


def _lid(sample):
    """The lid of a display state: "open", "closed", or None (not reported, not read, or a value run.json should
    not hold)."""
    lid = sample.get("lid") if isinstance(sample, dict) else None
    return lid if isinstance(lid, str) and lid in ("open", "closed") else None


def _monitor_list(monitors):
    """The active displays as a list of dicts; None when they were not read (or run.json holds something else)."""
    if not isinstance(monitors, list):
        return None
    return [monitor for monitor in monitors if isinstance(monitor, dict)]


def _externals(monitors):
    """The active displays that are not the built-in panel."""
    return [monitor for monitor in _monitor_list(monitors) or [] if not monitor.get("internal")]


def _value(raw, table, field, reasons):
    if raw is None:
        return None
    if raw in table:
        return table[raw]
    reasons.setdefault(field, "Windows reported the value %r, which has no known meaning" % (raw,))
    return None


def monitor_words(monitor):
    """internal panel 1920x1200@120 Hz, or hdmi display "Name" 3840x2160@60 Hz."""
    if not isinstance(monitor, dict):
        return "a display"
    if monitor.get("internal"):
        text = "internal panel"
    else:
        text = "%s display" % str(monitor.get("technology") or "external").replace("_", " ")
    if monitor.get("name"):
        text += " \"%s\"" % monitor["name"]
    if monitor.get("width") and monitor.get("height"):
        text += " %sx%s" % (monitor["width"], monitor["height"])
        if monitor.get("refresh_hz"):
            text += "@%s Hz" % _number(monitor["refresh_hz"])
    return text


def _number(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def monitors_words(monitors):
    monitors = _monitor_list(monitors)
    if monitors is None:
        return "the active displays cannot be read"
    if not monitors:
        return "no active display"
    return ", ".join(monitor_words(monitor) for monitor in monitors)


def judge(lid, console_display, monitors):
    """(shown, reason): whether the game's frames can be seen on some screen.

    False when Windows has switched the console display off, or when the lid is closed and every active display is
    the internal panel (the case of 2026-12-15). True when the lid is closed but an external display is active (the
    picture goes there), and when the display is on with the lid open or without a lid. None otherwise."""
    monitors = _monitor_list(monitors)
    externals = _externals(monitors)
    if console_display == "off":
        if lid == "closed":
            return False, "Windows has switched the console display off, and the lid is closed (active: %s)" % (
                monitors_words(monitors))
        return False, "Windows has switched the console display off"
    if lid == "closed":
        if monitors is None:
            return None, "the lid is closed, and whether another screen is active cannot be read"
        if externals:
            return True, "the lid is closed; the picture goes to the external display (%s)" % monitors_words(externals)
        return False, "the lid is closed and no other screen is active (%s)" % monitors_words(monitors)
    if monitors == []:
        return None, "Windows reports no active display"
    if console_display in ("on", "dimmed"):
        if lid == "open":
            return True, "the lid is open and the display is %s" % console_display
        return True, "the display is %s" % console_display
    return None, "whether Windows has the display on cannot be read"


def make_state(lid_raw, console_raw, monitor_raw, monitors, reasons=None, source="windows", utc=None):
    """A display state from the raw values Windows reported (None for each one it did not report)."""
    reasons = dict(reasons or {})
    lid = _value(lid_raw, LID_VALUES, "lid", reasons)
    console_display = _value(console_raw, CONSOLE_VALUES, "console_display", reasons)
    monitor_power = _value(monitor_raw, MONITOR_POWER_VALUES, "monitor_power", reasons)
    shown, why = judge(lid, console_display, monitors)
    for field, value in (("lid", lid), ("console_display", console_display), ("monitor_power", monitor_power),
                         ("monitors", monitors)):
        if value is not None:
            reasons.pop(field, None)
    return {"lid": lid, "console_display": console_display, "monitor_power": monitor_power,
            "monitors": monitors, "shown": shown, "shown_reason": why, "reasons": reasons,
            "source": source, "utc": utc}


def describe(state):
    """One line: lid open, display on, internal panel 1920x1200@120 Hz; frames can be seen."""
    if not isinstance(state, dict):
        return "not recorded"
    parts = []
    lid = _lid(state)
    parts.append("lid %s" % lid if lid else "lid state unknown")
    console = state.get("console_display")
    console = console if isinstance(console, str) and console in CONSOLE_VALUES.values() else None
    parts.append("display %s" % console if console else "display state unknown")
    parts.append(monitors_words(state.get("monitors")))
    shown = state.get("shown")
    tail = {True: "frames can be seen", False: "frames CANNOT be seen",
            None: "whether frames can be seen cannot be told"}.get(shown, "shown not recorded") \
        if shown is None or isinstance(shown, bool) else "shown not recorded"
    return "%s%s; %s" % ("stand-in: " if state.get("source") == "stand-in" else "", ", ".join(parts), tail)


def _reasons_words(state):
    reasons = state.get("reasons") if isinstance(state.get("reasons"), dict) else {}
    return "; ".join("%s: %s" % (str(field).replace("_", " "), text)
                     for field, text in sorted(reasons.items(), key=str))


def preflight_level(state):
    """(level, detail) of the preflight check "display": fail, warn, note or ok."""
    if not isinstance(state, dict):
        return "note", "the display state was not read"
    shown = state.get("shown")
    monitors = _monitor_list(state.get("monitors"))
    externals = _externals(monitors)
    lid = _lid(state)
    off = state.get("console_display") == "off"
    if shown is False:
        if lid == "closed" and not externals:
            # The lid is the cause even when Windows has also switched the display off: waking it shows nothing.
            screens = ("no other screen is active (%s)" % monitors_words(monitors) if monitors is not None
                       else "whether another screen is active cannot be read")
            return "fail", ("the lid is closed and %s%s. With the lid closed and no other screen the game's frames are "
                            "never shown, PresentMon records nothing, and a closed laptop cools differently: open the "
                            "lid (or connect a screen)%s; see %s"
                            % (screens, ", and Windows has switched the display off" if off else "",
                               " and keep the display on" if off else "", DOCS))
        text = ("Windows has switched the display off: the game's frames are never shown and PresentMon records "
                "nothing. Wake the display (move the mouse) and keep it on")
        if lid == "closed":
            text += ("; the lid is closed too (the picture goes to %s): %s, so keep the lid the same for every run you "
                     "compare" % (monitors_words(externals), COOLING))
        return "fail", "%s; see %s" % (text, DOCS)
    if shown is not True:
        text = "whether the game's frames can be seen on a screen cannot be told: %s" % (
            state.get("shown_reason") or "no reason recorded")
        extra = _reasons_words(state)
        text += "; " + extra if extra else ""
        if lid == "closed":
            # Whatever the screens, a closed laptop cools differently from the lid-open runs.
            return "warn", ("%s. With the lid closed and no other screen the game's frames are never shown and "
                            "PresentMon records nothing, and %s: open the lid (or connect a screen), and keep the lid "
                            "the same for every run you compare; see %s" % (text, COOLING, DOCS))
        return "note", text
    warnings = []
    if lid == "closed":
        warnings.append("the lid is closed and the picture goes to %s; %s, so keep the lid the same for every run you "
                        "compare" % (monitors_words(externals), COOLING))
    if state.get("console_display") == "dimmed":
        warnings.append("Windows has dimmed the display and is about to switch it off: wake it (move the mouse) "
                        "before the run")
    if warnings:
        return "warn", "; ".join(warnings)
    return "ok", "%s: %s" % ("lid open, display on" if lid == "open" else "display on", monitors_words(monitors))


def fake_state(variant, moment="start"):
    """The stand-in display state of a run with "fake": true (RBENCH_FAKE_DISPLAY); moment is start or end."""
    internal = {"technology": "internal", "internal": True, "name": None, "width": 1920, "height": 1080,
                "refresh_hz": 60.0}
    external = {"technology": "hdmi", "internal": False, "name": None, "width": 3840, "height": 2160,
                "refresh_hz": 60.0}
    variant = variant or "open"
    if variant == "lid_closes":
        variant = "open" if moment == "start" else "lid_closed"
    if variant == "open":
        return make_state(1, 1, 1, [internal], source="stand-in")
    if variant == "lid_closed":
        return make_state(0, 1, 1, [internal], source="stand-in")
    if variant == "lid_closed_external":
        return make_state(0, 1, 1, [external], source="stand-in")
    if variant == "off":
        return make_state(1, 0, 0, [internal], source="stand-in")
    if variant == "dimmed":
        return make_state(1, 2, 1, [internal], source="stand-in")
    reason = ("the stand-in reads nothing" if variant == "unknown"
              else "RBENCH_FAKE_DISPLAY=%s is not one of %s" % (variant, ", ".join(FAKE_VARIANTS)))
    return make_state(None, None, None, None, {"lid": reason, "console_display": reason, "monitor_power": reason,
                                               "monitors": reason}, source="stand-in")


# ---------------------------------------------------------------- the run record

def _samples(record):
    """(start, end) of a run.json display_state, each a dict or None."""
    if not isinstance(record, dict):
        return None, None
    start, end = record.get("start"), record.get("end")
    return (start if isinstance(start, dict) else None), (end if isinstance(end, dict) else None)


def run_flags(start, end):
    """The run flags the display states at the start and at the end of a run raise."""
    flags = []
    if any(isinstance(sample, dict) and sample.get("shown") is False for sample in (start, end)):
        flags.append(FLAG_NOT_SHOWN)
    if _lid(start) and _lid(end) and _lid(start) != _lid(end):
        flags.append(FLAG_LID_CHANGED)
    return flags


def not_shown_text(sample):
    """Why no frame was shown, for a sample whose shown is False; None otherwise."""
    if not isinstance(sample, dict) or sample.get("shown") is not False:
        return None
    off = sample.get("console_display") == "off"
    lid = _lid(sample)
    monitors = _monitor_list(sample.get("monitors"))
    if lid == "closed" and monitors is not None and not _externals(monitors):
        # The lid is the cause even when Windows had also switched the display off.
        return NOT_SHOWN_LID + (" (Windows had also switched the display off)" if off else "")
    if off:
        return NOT_SHOWN_OFF + ("; the lid was closed as well" if lid == "closed" else "")
    return NOT_SHOWN_RECORDED


def not_shown_explanation(run):
    """Why no frame could be shown, from a run's display_state (start or end), or None when nothing says so. It
    explains a capture without a file."""
    record = run.get("display_state") if isinstance(run, dict) else None
    for sample in _samples(record):
        text = not_shown_text(sample)
        if text:
            return text
    return None


def _closed_note(start, end):
    """"the lid was closed (where the picture went)" for the samples with the lid closed; None when there is none.
    Only a display that was recorded is named: an unread list of displays says so."""
    words = {}
    for moment, sample in (("start", start), ("end", end)):
        if _lid(sample) != "closed":
            continue
        monitors = _monitor_list(sample.get("monitors"))
        if _externals(monitors):
            text = "the picture went to an external display"
        elif monitors is None:
            text = "whether another screen was active could not be read"
        else:
            text = "no other screen was active"
        words.setdefault(text, []).append(moment)
    if not words:
        return None
    if len(words) == 1:
        return "the lid was closed (%s)" % next(iter(words))
    return "the lid was closed (%s)" % "; ".join("at the %s %s" % (" and the ".join(moments), text)
                                                 for text, moments in words.items())


def _closed_any(start, end):
    return any(_lid(sample) == "closed" for sample in (start, end))


def check(run):
    """(status, expected, observed, evidence) of the check run.display."""
    want = ("the game's frames could be seen on a screen at the start and at the end of the run, and the lid stayed "
            "as it was")
    record = run.get("display_state") if isinstance(run, dict) else None
    start, end = _samples(record)
    if start is None and end is None:
        return "unknown", want, "", "run.json does not record the display state (rbench records it since 2026-12-15)"
    observed = "start: %s; end: %s" % (describe(start) if start else "not recorded",
                                       describe(end) if end else "not recorded")
    dark = [moment for moment, sample in (("start", start), ("end", end)) if not_shown_text(sample)]
    if dark:
        texts = sorted({not_shown_text(sample) for sample in (start, end) if not_shown_text(sample)})
        return "fail", want, observed, ("run.json display_state at the %s: %s. PresentMon then records nothing%s"
                                        % (" and the ".join(dark), "; ".join(texts),
                                           ", and a closed laptop cools differently" if _closed_any(start, end)
                                           else ""))
    if FLAG_LID_CHANGED in run_flags(start, end):
        return "warn", want, observed, ("run.json display_state: the lid was %s at the start and %s at the end; %s, "
                                        "so the measurement does not describe one condition"
                                        % (_lid(start), _lid(end), COOLING))
    closed = _closed_note(start, end)
    if closed:
        return "warn", want, observed, ("run.json display_state: %s; %s, so compare this run only with runs made the "
                                        "same way" % (closed, COOLING))
    if start is None or end is None:
        return "unknown", want, observed, "run.json records the display state at the %s only" % (
            "start" if start else "end")
    if (_lid(start) is None) != (_lid(end) is None):
        # A laptop (the lid was open at one moment) whose lid was not read at the other: Windows reports the display
        # on even with the lid closed, so the display alone does not show that the frames could be seen then.
        known, missing, sample = (("start", "end", end) if _lid(start) else ("end", "start", start))
        reasons = sample.get("reasons") if isinstance(sample.get("reasons"), dict) else {}
        return "unknown", want, observed, ("run.json display_state: the lid was open at the %s but was not read at "
                                           "the %s (%s), so whether it was open for the whole run is not known"
                                           % (known, missing, reasons.get("lid") or "no reason recorded"))
    if start.get("shown") is not True or end.get("shown") is not True:
        return "unknown", want, observed, "; ".join(
            "%s: %s" % (moment, sample.get("shown_reason") or "cannot be told")
            for moment, sample in (("start", start), ("end", end)) if sample.get("shown") is not True)
    return "pass", want, observed, "run.json display_state"


def verdict_notes(run):
    """(reasons, warnings) the report adds to a run's verdict from its display state."""
    record = run.get("display_state") if isinstance(run, dict) else None
    start, end = _samples(record)
    reasons, warnings = [], []
    flags = run.get("flags") if isinstance(run, dict) and isinstance(run.get("flags"), list) else []
    text = not_shown_explanation(run)
    if text:
        reasons.append("the game's frames could not be seen on any screen: %s; PresentMon records nothing then%s"
                       % (text, (", and %s" % COOLING) if _closed_any(start, end) else ""))
    elif FLAG_NOT_SHOWN in flags:
        reasons.append(FLAG_WORDS[FLAG_NOT_SHOWN])
    closed = None if text else _closed_note(start, end)
    if FLAG_LID_CHANGED in run_flags(start, end) or FLAG_LID_CHANGED in flags:
        warnings.append(FLAG_WORDS[FLAG_LID_CHANGED])
    elif closed:
        warnings.append("%s; %s" % (closed, COOLING))
    return reasons, warnings


def lid_words(run):
    """The lid for the comparability key: open, closed, "no lid reported", or how it changed; None when the run
    did not record its display state. A lid read at one moment and not at the other counts as the one read (the
    check run.display says what is not known), so that one failed reading does not split a group of equal runs;
    "no lid reported" is left for runs where no moment had a lid (a desktop)."""
    record = run.get("display_state") if isinstance(run, dict) else None
    start, end = _samples(record)
    if start is None and end is None:
        return None
    lids = [_lid(sample) for sample in (start, end) if sample is not None and _lid(sample)]
    if not lids:
        return "no lid reported"
    if len(set(lids)) == 1:
        return lids[0]
    return "%s at the start, %s at the end" % (lids[0], lids[1])


def report_words(run):
    """The display state of a run for the report's table of what was run."""
    record = run.get("display_state") if isinstance(run, dict) else None
    start, end = _samples(record)
    if start is None and end is None:
        return "lid and screen not recorded"
    if start is not None and end is not None and describe(start) == describe(end):
        return "at the start and at the end: %s" % describe(start)
    return "at the start: %s; at the end: %s" % (describe(start) if start else "not recorded",
                                                  describe(end) if end else "not recorded")
