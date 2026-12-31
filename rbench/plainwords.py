# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""A check that did not pass, in one plain sentence, and what to do about it.

checks.json keeps every check as its proof: what was expected, what was found, the line or number it was found in
(checks_api.py). That is what a tool and a maintainer read. A person who ran a benchmark wants to know what went
wrong and what to do next, without the check's name, a variable or a line of the runner's log. This module adds
that: for a check with the status fail, warn or unknown,

    plain(check, warm) -> {"headline": "...", "advice": "..." or ""}

and `short_evidence(text)`, the evidence cut to what a page can show: no colour codes, no folder of the user's
profile, and not longer than EVIDENCE_CHARS. warm says whether the run flew the warm lap: what helps against shaders
that were built in the measured lap depends on it (warm_advice).

The sentences are per check id and status (WORDS); a check without its own gets one from its group and its
status, so that a new check never shows a blank. They name no runner. Standard library only.

A run that started as a new game was flown by VIrage's flight file and copied no save. Two of its checks carry
the ids a run from a save has (hook.pack, save.kind) and mean another thing there, so their words are chosen by
what the check itself says it expected.
"""
import re

EVIDENCE_CHARS = 160
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# (A profile folder's name may hold blanks, and an apostrophe between two letters: any other is a quotation mark. It
# ends at the next folder, or at the end of the word.)
_USERS, _INNER = r"(?i)\b[a-z]:[\\/]+users[\\/]+", r"|(?<=\w)'(?=\w)"
_USER = r"(?:[^\\/\"'`:]%s)+" % _INNER
_PROFILE_LOCAL = re.compile(_USERS + _USER + r"[\\/]+appdata[\\/]+local(?=[\\/]|\b)")
_PROFILE_ROAMING = re.compile(_USERS + _USER + r"[\\/]+appdata[\\/]+roaming(?=[\\/]|\b)")
_PROFILE = re.compile(_USERS + r"(?:%s(?=[\\/])|(?:[^\\/\s\"'`:]%s)+)" % (_USER, _INNER))
_RUN_FOLDER = re.compile(r"(?i)%LOCALAPPDATA%[\\/]+rbench[\\/]+runs[\\/]+[^\\/\s\"'`]+[\\/]+")

NOTHING_TO_DO = "Nothing to do: the runner's log does not say it, so the result stands with this left open."
# The same for a check that reads the run's record or its data folder and never the runner's log, and for one that
# can stay open although the log has its line (runner.nvprofile).
LEFT_OPEN = "Nothing to do: the result stands with this left open."
RUN_AGAIN = "Run again."
# Shaders were still built in the measured lap. The first is for a run without the warm lap; one that flew it, or whose
# record does not say, is told only what helps in either case (warm_advice).
WARM_LAP = "Switch on the warm lap, or run again now that the shaders are built."
WARM_LAP_WAS_ON = "Run again now that the shaders are built."
SAME_SETTINGS = "The result stands, but compare it only with runs made the same way."
# What hook.pack expects of a run flown by VIrage's flight file (checks_api writes it). plain() knows such a check
# by these words, because the sentences of a hook pack name a thing that run never had.
FLIGHT_FILE_WANT = "the flight file rbench pins, copied into the run and checked"
FLIGHT_FILE_WORDS = {
    "fail": ("The flight file in this run was not the VIrage file rbench pins.",
             "Download VIrage's flight file again (run: rbench-cli virage install), then run again."),
    "warn": ("This practice run staged no flight file. Nothing was measured.", ""),
    "unknown": ("This run does not record which flight file it used.", LEFT_OPEN),
}
# What runner.nvprofile finds when the profile is set with less memory than the runner wants (checks_api writes it
# with the two sizes). plain() knows the finding by these words, whole: "not set" would be untrue of it, and a line
# of an older build that only begins like it keeps the sentence it always had.
PROFILE_SMALL = "set to %s MiB, under the %s MiB the runner wants"
_PROFILE_SMALL = re.compile(re.escape(PROFILE_SMALL) % (r"\d+", r"\d+"))
# What a runner's older line says behind "NVIDIA driver profile: " in the words rbench knows: "the shader heap setting
# is set", or "the shader heap and DXCache settings are set" from a build that sets another setting with it; and the
# same with "not set". Any other words are no finding: they say neither.
PROFILE_SAID = r"the shader heap(?: and \w+)? settings? (?:is|are) (not set|set)\b"
# Two flags of a run tell of one thing: the game was not in front (checks_api.FLAG_TEXT).
FRONT_NOT_GIVEN = "Windows did not bring the game to the front before the first flight"
FRONT_LOST = "the game was not the window in front during a flight"

# id -> {status: (headline, advice)}. "{observed}" is the check's own finding, where that is already plain words.
WORDS = {
    "run.passes": {
        "fail": ("No part of the flight finished, so there is nothing to measure.",
                 "Open the run's log to see where it stopped, then run again."),
        "warn": ("Some zones did not finish. The ones that did still count.",
                 "Run again if you need every zone."),
        "unknown": ("The run does not say which zones it planned.", "")},
    "run.flags": {
        "warn": ("Something unusual happened during the run: {observed}.", "")},
    "run.weather": {
        "warn": ("The weather changed during the flight, though a flight has one weather from start to end.",
                 "Compare this run only with runs whose weather changed the same way. If it was made with an older "
                 "rbench, run it again: rbench now switches off a runner's own weather changes where it can.")},
    "run.weather_asked": {
        "warn": ("The game showed another weather than this run asked for: {observed}.",
                 "Compare this run only with runs that showed the same."),
        "unknown": ("rbench does not know the name of the weather the game showed.",
                    "Look at the game's picture during a flight to see whether it fits.")},
    "run.rain": {
        "unknown": ("The runner's log does not say whether rain was falling.",
                    "Some runners show a rainy sky without drops. Look at the picture during a flight; runs with and "
                    "without falling rain are different scenes.")},
    "run.power": {
        "fail": ("The PC ran on battery, which makes it slower than on mains power.",
                 "Plug in the charger and run again.")},
    "run.display": {
        "fail": ("The game's picture could not be seen on any screen, so no frames could be measured properly.",
                 "Open the laptop's lid or switch the display on, then run again."),
        "warn": ("The laptop's lid or the display changed during the run.", SAME_SETTINGS)},
    "run.video_memory": {
        "warn": ("The graphics card's memory was nearly full: {observed}.",
                 "That can make a game stutter. If it does, close other programs that use the graphics card, or try "
                 "lower textures or a smaller output size.")},
    "run.record": {
        "fail": ("The run's record is missing or damaged.", RUN_AGAIN)},
    "conditions.environment_overrides": {
        "fail": ("The runner took a setting from somewhere other than this run's preset: {observed}.",
                 "Close anything that sets the runner's own variables (a launcher or a script), then run again.")},
    "conditions.settings": {
        "fail": ("The runner did not use the settings this run gave it.", RUN_AGAIN),
        "warn": ("This runner's list of settings is longer or shorter than the list rbench was built with.",
                 "The result stands. Settings rbench does not know were left at the runner's own defaults.")},
    "conditions.environment": {
        "fail": ("A setting that changes the picture was set outside this run's preset.",
                 "Close anything that sets the runner's own variables, then run again."),
        "warn": ("A variable of the runner that the preset does not name was set.", SAME_SETTINGS)},
    "conditions.output_size": {
        "fail": ("The game did not draw at the output size the preset asks for.",
                 "Set Windows' display resolution to the preset's output size, or pick a preset that fits this "
                 "screen, then run again.")},
    "conditions.render_size": {
        "fail": ("The game rendered at another size than the preset asks for.", RUN_AGAIN)},
    "conditions.upscaler": {
        "fail": ("The upscaler was not the one the preset asks for.", RUN_AGAIN)},
    "conditions.upscaler_mode": {
        "fail": ("The upscaler was not on the quality setting the preset asks for.", RUN_AGAIN)},
    "conditions.dlss_model": {
        "fail": ("DLSS used another model than the preset asks for.", RUN_AGAIN)},
    "conditions.frame_generation": {
        "fail": ("Frame generation was on. It adds frames the game did not render, so the frame rate cannot be "
                 "compared.", "Switch frame generation off and run again.")},
    "conditions.reflex": {
        "fail": ("Reflex was on, which the preset switches off.", RUN_AGAIN),
        "unknown": ("This runner's log does not say whether Reflex was off.", "")},
    "conditions.no_ultrawide": {
        "fail": ("The picture was set up for an ultrawide screen, which the preset does not use.", RUN_AGAIN),
        "unknown": ("This runner's log does not say whether an ultrawide picture was in use.", "")},
    "conditions.ray_tracing": {
        "fail": ("Ray tracing was not as the preset asks for.", RUN_AGAIN)},
    "conditions.frame_rate": {
        "fail": ("The game ran with another frame-rate limit than the preset asks for.", RUN_AGAIN)},
    "conditions.frame_interval": {
        "fail": ("The game ran with another frame-rate limit than the preset asks for.", RUN_AGAIN)},
    "conditions.frame_rate_cap": {
        "fail": ("The runner limited the frame rate in another way than the preset asks for.", RUN_AGAIN)},
    "conditions.display_mode": {
        "fail": ("The game's window was not in the mode the preset asks for.", RUN_AGAIN),
        "unknown": ("This runner's log does not say which window mode the game used.", "")},
    "conditions.console": {
        "fail": ("The game started with another console's settings than the preset asks for.", RUN_AGAIN)},
    "conditions.presentation": {
        "warn": ("The frames reached the screen in another way than in the other runs.", SAME_SETTINGS)},
    "conditions.streamline": {
        "warn": ("The runner showed its frames without NVIDIA's Streamline layer, which other runs use.",
                 SAME_SETTINGS)},
    "conditions.mods": {
        "warn": ("A mod was loaded during the run.", "Remove it and run again for a result that can be compared.")},
    "conditions.no_refused_setting": {
        "fail": ("The runner refused one of the settings this run gave it.",
                 "Running again does not change that. Try another version of this runner, or another preset.")},
    "conditions.no_menu_change": {
        "fail": ("A setting was changed in the runner's own menu during the run.",
                 "Leave the runner's menu alone during a run, then run again.")},
    "conditions.data_dir": {
        "fail": ("The runner did not use this run's own data folder.", RUN_AGAIN)},
    "conditions.cache_dir": {
        "fail": ("The runner did not use the shader cache folder this run gave it.", RUN_AGAIN)},
    "conditions.shader_replace": {
        "fail": ("The runner did not use the shader folder this run gave it.", RUN_AGAIN)},
    "conditions.preset": {
        "warn": ("The preset has been changed since this run was made.",
                 "Compare this run only with runs made with the same version of the preset."),
        "unknown": ("The preset of this run could not be read.", "")},
    "conditions.runner": {
        "unknown": ("This run does not say enough about its runner, so rbench could not check its settings.", "")},
    "clean.pipelines": {
        "fail": ("The game was still building shaders during the measured lap, which changes the frame times.",
                 WARM_LAP)},
    "clean.dropped_draws": {
        "fail": ("The runner left parts of the picture out during the measured lap, which makes it look faster "
                 "than it is.", WARM_LAP),
        "warn": ("This build of the runner never draws some parts of the picture. It is the same in each of its "
                 "runs.", "")},
    "clean.hitches": {
        "fail": ("The game froze during the measured lap while it waited for shaders.", WARM_LAP),
        "warn": ("The game hitched during the measured lap. Those long frames are part of the figures.", "")},
    "clean.exceptions": {
        "fail": ("The runner reported an error during the measured lap.", RUN_AGAIN)},
    "camera.track": {
        "fail": ("The camera did not stay on the route: {evidence}.",
                 "Run again. If the same numbers come back every time, this runner places the camera a little "
                 "differently from the route, and its result cannot be ranked against other runners."),
        "warn": ("The camera left the route during the warm lap, which is not measured.", ""),
        "unknown": ("The camera's path could not be checked.", "")},
    "camera.timing": {
        "fail": ("The flight ran faster or slower than the route's clock.", RUN_AGAIN),
        "warn": ("The warm lap, which is not measured, ran faster or slower than the route's clock.", "")},
    "capture.session": {
        "fail": ("The frame capture did not end properly.", RUN_AGAIN)},
    "capture.lost_events": {
        "fail": ("The frame capture lost data, so frames may be missing.",
                 "Windows did not hand the frame data to the recorder. This can last for hours on a PC and is "
                 "not caused by you: restart the PC and run again. If it stays, close other tools that record or "
                 "show frame rates (overlays, performance monitors) and send the run's folder with a bug report."),
        "warn": ("The frame capture printed a message while it ran.", "")},
    "capture.frames": {
        "fail": ("The frame capture is incomplete or mixed up, so the figures of this run cannot be trusted.",
                 "Run again, with the game in front and the screen on for the whole flight. If the capture also lost "
                 "data, that is the cause: see that check."),
        "warn": ("The game drew to more than one surface. The one with the most frames was measured.", "")},
    "capture.backend": {
        "warn": ("These frames are made up for a practice run. Nothing was measured.", "")},
    "capture.presentation": {
        "warn": ("The way the frames reached the screen changed during the recording, as it does when you switch "
                 "to another window.", "Keep the game in front for the whole recording.")},
    "cap.frame_interval_share": {
        "warn": ("The game's 60 fps limit held part of the time, so the average says less about the runner's "
                 "speed.", "Use heavier settings if you want to see differences between runners.")},
    "title.settings": {
        "fail": ("A game setting the preset fixes had another value.", RUN_AGAIN)},
    "title.settings_file": {
        "fail": ("The game loaded settings that are neither the preset's nor its own defaults.",
                 "Start from a fresh title profile (Setup, Title profile), then run again.")},
    "title.console_preset": {
        "fail": ("The game started with another console's settings.", RUN_AGAIN)},
    "title.profile_container": {
        "warn": ("The game's profile was missing or changed during the run, so its own options may differ from "
                 "other runs.", "Make the title profile again (Setup, Title profile).")},
    "title.temporal_aa": {
        "warn": ("The game's anti-aliasing setting was not its usual value.", SAME_SETTINGS)},
    "title.error": {
        "unknown": ("The game's own settings could not be read.", "")},
    "hook.pack": {
        "fail": ("The flight was not started by rbench's own verified hook pack.",
                 "Check the hook pack (Settings, Hook), then run again."),
        "warn": ("The flight used another hook than rbench's own.", SAME_SETTINGS)},
    "hook.boot": {
        "fail": ("VIrage's flight file could not change the game the way a flight from a new game needs.",
                 "Fly this runner from the benchmark save instead."),
        "unknown": ("rbench could not see in the run's files that the game was changed in the usual order before "
                    "the flight.", "")},
    "hook.no_capture": {
        "fail": ("Something recorded or counted inside the game during the flight. rbench never does that: it "
                 "measures from outside the game.",
                 "Run again. If it happens again, send the run's folder with a bug report."),
        "unknown": ("rbench could not tell from the run's files whether something recorded inside the game.", "")},
    "save.none": {
        "fail": ("A save was in the game's data folder before the start, so this run could not start as a new "
                 "game.", RUN_AGAIN),
        "warn": ("The game wrote a save during the run, which a flight from a new game should not do.",
                 "The result stands. If it happens again, send the run's folder with a bug report."),
        "unknown": ("rbench could not check that the game's data folder held no save.", LEFT_OPEN)},
    "runner.integrity": {
        "warn": ("The runner ran with administrator rights.", SAME_SETTINGS),
        "fail": ("The runner ran with other rights than the settings ask for.", RUN_AGAIN)},
    "runner.nvprofile": {
        "warn": ("The runner's NVIDIA driver profile is not set, which can cost speed.",
                 "Runners, this runner, Apply NVIDIA profile; then run again."),
        "unknown": ("rbench could not tell whether the runner's NVIDIA driver profile is set.", LEFT_OPEN)},
    "timed.window": {
        "fail": ("The recording did not last as long as asked.", RUN_AGAIN)},
    "timed.program": {
        "fail": ("The game ended before the recording was over.", "Start the game again and record once more.")},
    "timed.foreground": {
        "warn": ("The game was not in front for part of the recording: {observed}.",
                 "Keep the game in front until the second tone.")},
    "timed.stall": {
        "fail": ("The game stood still for several seconds (a loading screen or a pause), so the figures are not "
                 "of one scene.", "Record again once you are in the scene."),
        "warn": ("One frame took more than a second. That hitch is part of the figures.", "")},
    "timed.frame_generation": {
        "warn": ("The frame rate of this run is not the game's own: {observed}.",
                 "Generated pictures count like drawn ones here. Switch frame generation off in the game's menu and "
                 "record again, or compare this run only with runs made the same way.")},
    "timed.tones": {
        "warn": ("No sound could be played on this PC, so you could not hear the recording start and end.",
                 "Watch the clock: the recording starts when the countdown ends.")},
    "lab.output": {
        "warn": ("The game's picture was not the 3840x2160 the PortWatch Lab counts: {observed}.",
                 "Set the game's output to 3840x2160 and record again.")},
    "lab.render": {
        "warn": ("The game was not drawn at the 2560x1440 the PortWatch Lab's standard asks for: {observed}.",
                 "Set the upscaler to Quality in the game's menu and record again.")},
    "lab.log": {
        "warn": ("The recording is too short for the PortWatch Lab's form, which reads a full minute of frames.",
                 "Record 70 seconds or longer.")},
    "evidence.unknown": {
        "warn": ("Some checks could not be decided from the run's files.",
                 "They are listed apart. The result stands with those left open.")},
}

GROUP_TOPICS = {
    "run": "the run itself", "conditions": "the game's rendering settings", "clean": "a clean measured lap",
    "camera": "the camera's path", "capture": "the frame capture", "cap": "the frame-rate limit",
    "title": "the game's own settings", "hook": "the flight hook", "save": "the save", "runner": "the runner",
    "timed": "the recording", "lab": "the PortWatch Lab standard", "evidence": "the checks",
}
GROUP_UNKNOWN = {
    "conditions": "rbench could not tell from the runner's log whether {what} was as the preset asks.",
    "clean": "rbench could not tell from the runner's log whether the measured lap was clean.",
}


def _what(check_id):
    """The check's own item in words: "conditions.render_size" -> "render size"."""
    return check_id.partition(".")[2].replace("_", " ").replace(".", ", ") or check_id


def _clean(text):
    return " ".join(str(text or "").split()).rstrip(".")


def short_evidence(text, limit=EVIDENCE_CHARS):
    """An evidence text for a page: colour codes out, the user's folders as %LOCALAPPDATA%, %APPDATA% or
    %USERPROFILE%, a run's own folder as <run>\\, one line, at most `limit` characters."""
    text = _ANSI.sub("", str(text or ""))
    text = _PROFILE_LOCAL.sub("%LOCALAPPDATA%", text)
    text = _PROFILE_ROAMING.sub("%APPDATA%", text)
    text = _PROFILE.sub("%USERPROFILE%", text)
    text = _RUN_FOLDER.sub(lambda _match: "<run>\\", text)
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit - 3]
    if " " in cut[limit // 2:]:                     # end at a word, not in the middle of one
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip(" ,;:(") + "..."


def _only_short_of_the_end(evidence):
    """True when a camera.track finding names the route's end point and nothing else (the camera did not leave the
    route: its last sample was taken before the end)."""
    text = _clean(evidence)
    text = text.split(": ", 1)[1] if text.startswith("warm lap, not measured: ") else text
    parts = [part for part in text.split("; ") if part.strip()]
    return bool(parts) and all("from the route's end point" in part for part in parts)


def _only_unseen(observed):
    """True when a capture.frames finding holds nothing but flights whose frames never reached the screen."""
    parts = [part for part in str(observed or "").split("; ") if part.strip()]
    return bool(parts) and all("of the frames never reached the screen" in part for part in parts)


def warm_advice(advice, warm):
    """An advice as it fits the run: nobody is told to switch on a warm lap that was on. warm is True, False or None
    (not known). Every other advice comes back as it is, also one that an older rbench kept with a run."""
    return WARM_LAP_WAS_ON if advice == WARM_LAP and warm is not False else advice


def put_right(document):
    """checks.json as it is read again. An older rbench took every line of a runner about its NVIDIA profile whose
    words it did not know for "not set", also one that says that the settings are set: such a check says here what the
    line says, or stays a warning that says that it cannot be told. The file stays as it is; the verdict changes only
    when nothing else was amiss. Everything else comes back untouched."""
    checks = document.get("checks") if isinstance(document, dict) else None
    if not isinstance(checks, list):
        return document
    out = []
    for check in checks:
        found = str(check.get("observed") or "") if isinstance(check, dict) and check.get("status") == "warn" \
            and check.get("id") == "runner.nvprofile" else "not set"
        said = re.match(PROFILE_SAID, found)
        if found == "not set" or _PROFILE_SMALL.fullmatch(found) or said and said.group(1) == "not set":
            out.append(check)
            continue
        check = dict(check, status="pass", observed="set") if said else check
        out.append(dict(check, **plain(check if said else dict(check, status="unknown"))))
    if out == checks:
        return document
    document = dict(document, checks=out)
    if document.get("verdict") == "valid_with_warnings" and all(
            isinstance(check, dict) and check.get("status") == "pass" for check in out):
        document["verdict"] = "valid"
    return document


def plain(check, warm=None):
    """{"headline", "advice"} for a check dict (id, status, expected, observed, evidence). A passed check has the
    headline "" (there is nothing to say). warm: whether its run flew the warm lap (warm_advice)."""
    check = check if isinstance(check, dict) else {}
    check_id = str(check.get("id") or "")
    status = str(check.get("status") or "")
    if status == "pass" or not check_id:
        return {"headline": "", "advice": ""}
    group = check_id.partition(".")[0]
    own = WORDS.get(check_id, {}).get(status)
    if own is None and group == "clean" and status in ("fail", "warn"):
        own = ("The measured lap was not clean (%s)%s." % (
            _what(check_id), "; that is already in the frame times" if status == "warn" else ""),
               RUN_AGAIN if status == "fail" else "")
    if own is None:
        what = _what(check_id)
        topic = GROUP_TOPICS.get(group, "this run")
        if status == "unknown":
            own = (GROUP_UNKNOWN.get(group, "rbench could not check {what} ({topic}).").format(what=what, topic=topic),
                   NOTHING_TO_DO)
        elif status == "fail":
            own = ("%s was not as this run needs it (%s)." % (what[:1].upper() + what[1:], topic), RUN_AGAIN)
        else:
            own = ("%s differs from what other runs have (%s)." % (what[:1].upper() + what[1:], topic),
                   SAME_SETTINGS)
    headline, advice = own
    if check_id == "hook.pack" and str(check.get("expected") or "") == FLIGHT_FILE_WANT:
        headline, advice = FLIGHT_FILE_WORDS.get(status, own)
    if check_id == "conditions.no_refused_setting" and status == "fail" and "unknown key" in str(
            check.get("evidence") or ""):
        advice = ("Run again: rbench now knows that this runner does not take that setting from its settings file, "
                  "and allows for it.")
    if check_id == "save.kind" and status == "unknown" and "new game" in str(check.get("expected") or ""):
        headline, advice = "This run says it started a new game, but it also records a save.", LEFT_OPEN
    if check_id == "hook.boot" and status == "fail":
        # The finding is the flight file's own refusal in the sentences rbench keeps for it (virage.START_RULES):
        # the first says what happened, the rest what to do. They are whole sentences, so they are not cut.
        first, _, rest = " ".join(str(check.get("observed") or "").split()).partition(". ")
        if first and rest:
            return {"headline": first + ".", "advice": rest}
    if check_id == "camera.track" and status in ("fail", "warn") and _only_short_of_the_end(check.get("evidence")):
        # The camera stayed on the route; only its last recorded position was not yet at the end. That is another
        # finding than leaving the route, and reads as one.
        if status == "warn":
            headline = ("The camera's last recorded position on the warm lap, which is not measured, was short of "
                        "the route's end.")
            advice = "Nothing to do: the camera stayed on the route, and the measured lap is not affected."
        else:
            headline = "The camera's last recorded position was short of the route's end: {evidence}."
            advice = RUN_AGAIN
    if check_id == "conditions.environment_overrides" and status == "fail":
        found = str(check.get("observed") or "")
        if "which this run did not set" not in found and ", not " not in found and "is missing" not in found:
            # A run checked before rbench learnt to tell its own variables apart: the finding lists every value,
            # the run's own included, so it cannot say that something else set them.
            headline = ("An older rbench checked this run and counted settings that rbench itself may have set: "
                        "{observed}.")
            advice = "Run again: the check now tells this run's own settings from others."
    if check_id == "timed.frame_generation" and status == "warn" and "does not show whether" in str(
            check.get("observed") or ""):
        headline = "The frame rate of this run may not be the game's own: {observed}."
    if check_id == "runner.nvprofile" and status == "warn" and _PROFILE_SMALL.fullmatch(
            str(check.get("observed") or "")):
        # Set, only too small. The advice stays: a build that has the command writes the size it wants with it.
        headline = "The runner's NVIDIA driver profile is {observed}, which can cost speed."
    size, found, what = str(check.get("observed") or "").partition(": ")
    if check_id == "lab.output" and status == "warn" and found:
        # Only the desktop was seen: its size is the finding, and what to do about it the advice.
        headline = ("The desktop was not at the 3840x2160 output the PortWatch Lab counts, but at %s."
                    % size.partition("@")[0])
        advice = "%s%s." % (what[:1].upper(), what[1:].rstrip("."))
    if check_id == "run.flags" and status == "warn":
        notes = [part for part in str(check.get("observed") or "").split("; ") if part.strip()]
        if FRONT_LOST in notes and set(notes) <= {FRONT_LOST, FRONT_NOT_GIVEN}:
            # (A window over the game is a flag of its own. A run that failed gets these words too: no word of its
            # result.)
            headline = "The game was not the window in front during a flight. rbench saw no other window over it."
            advice = ("A game that is not in front can show its frames in another way. Leave the PC alone while a run "
                      "flies.")
        elif len(notes) > 1:            # too much for one line: the list is under Details, whole
            headline = "%d unusual things happened during the run. They are listed under Details." % len(notes)
    if check_id == "capture.frames" and status == "fail" and _only_unseen(check.get("observed")):
        headline = ("The game could not be seen on the screen during a measured flight, most likely because another "
                    "window lay over it, so the figures of this run do not count.")
        advice = "Close or minimise other windows, leave the PC alone while the route is flown, and run again."
    values = {"observed": short_evidence(_clean(check.get("observed")), 140),
              "evidence": short_evidence(_clean(check.get("evidence")), 140),
              "expected": short_evidence(_clean(check.get("expected")), 140)}
    try:
        headline = headline.format(**values)
    except (KeyError, IndexError, ValueError):
        pass
    headline = re.sub(r"\.{4,}$", "...", headline.replace(": .", "."))      # a finding cut short ends with three
    headline = re.sub(r"(?<!\.)\.\.(?!\.)", ".", headline)
    if status == "unknown" and not advice:
        advice = NOTHING_TO_DO
    return {"headline": headline, "advice": warm_advice(advice, warm)}
