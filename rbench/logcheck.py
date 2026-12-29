# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What a run's log proves: the rendering conditions, and that the measured passes were clean.

Two kinds of lines are read from runner.log (the runners of the family share the format):
stage lines without a time (`settings       ...`, `console        ...`, `dlss           ...`)
and timed lines (`2026-12-15T06:12:14.053864Z  INFO larp_gpu::host: message key=value`).
Colour codes are removed first. Messages are matched, not module names, so the same
expressions serve every runner of the family, whatever it calls its modules. Every expression
here was compared with the format strings in the family's sources (tests\fixtures holds
constructed logs in their formats).

Every runner gets the same checks, with its own environment prefix. A condition that no line of
every runner of the family proves (the ultrawide module, the borderless window) has no check.

Rules that are easy to get wrong:

- A check that looks for a line says `unknown` when the line is not there. A check that
  requires a line to be absent says `pass` only when the log demonstrably covers the place
  where the line would stand (the start-up for conditions, the pass's time for cleanliness).
- Time. Log stamps are UTC, the flight's marks are QueryPerformanceCounter ticks. Clock
  converts ticks to UTC by a straight line through the first and the last pair of
  `clock_sync` in run.json; with one pair it uses the counter's frequency.
- What an fps line covers. The runner empties its counters once a second and prints a line
  only every five seconds, so `dropped per frame` describes about the last second before
  the line's stamp, not the five seconds since the line before, and `(N being made)` is the
  length of the queue at the moment of printing. So a line counts for a pass when its
  stamp lies in the pass (queue length) or its last FPS_COUNTER_SPAN_S overlap it (dropped
  draws). Four seconds in five are not covered by any dropped-draw counter of a release
  build; the check can find drops, it cannot exclude them.
- A hitch line describes the one frame interval that ended at its stamp; it counts when
  that interval overlaps the pass.
- A `first-chance exception` report has no time of its own. It stands between two timed
  lines and counts for a pass unless both lie on the same side of it.
"""
import calendar
import os
import re
import time

from rbench import presets, runners, settings_ini, streamline, weather

FPS_COUNTER_SPAN_S = 1.1
FPS_LINE_PERIOD_S = 5.0
# A runner's log larger than this is not read for the Advanced page while a benchmark runs: reading costs about
# 30 ms a megabyte, on the PC that measures. It is read when the benchmark has finished.
QUIET_LOG_BYTES = 1_000_000
TITLE_FOLDER = settings_ini.TITLE_FOLDER

CONSOLE_NAMES = {"series-x": "Xbox Series X", "series-s": "Xbox Series S"}
DEFAULT_PREFIX = "LARP"
# The DLSS quality level a runner hands to NGX for each mode (the `perf_quality` field of its
# `DLSS: feature made` line).
PERF_QUALITY = {"native": 5, "ultra quality": 2, "quality": 2, "balanced": 1, "performance": 0,
                "ultra performance": 3}
UPSCALER_NAMES = {"dlss": "DLSS", "fsr": "FSR", "xess": "XeSS", "off": "the title's own"}
REFLEX_MODES = {"off": "Off", "on": "On", "boost": "Boost"}

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_TIMED = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?Z\s+(TRACE|DEBUG|INFO|WARN|ERROR)\s+(.*)$")
_UTC = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?Z$")

RX_CONSOLE = re.compile(r"^console\s+(.+?)\s*$", re.M)
RX_SETTINGS = re.compile(
    r"^settings\s+(\S.*?settings\.ini): (?:(\d+) of (\d+) options set: (.*?)"
    r"|(every option at default \(the title's own values\)))(?:; (?:fixed|seeded) by the environment: (.*))?$", re.M)
RX_SETTINGS_WRITTEN = re.compile(r"^settings\s+(\S.*?) written with its defaults\s*$", re.M)
RX_FIXED = re.compile(r"(\w+)=(.*?) \((\w+)\)(?:, |$)")
RX_TITLE = re.compile(r"^title\s+[0-9A-Fa-f]{8}, storage (.*?) \(\d+ MB\)\s*$", re.M)
RX_DSTORAGE = re.compile(r"dstorage store: read dir=(.*?) entries=\d+")
RX_SHADER_REPLACE = re.compile(r"shader replacements: folder read folder=(.*?) usable=(\d+)")
RX_WARN_SETTINGS = re.compile(r"^.*\bWARN\b.*\bsettings: .*$", re.M)
RX_MENU = re.compile(r"^settings\s+menu: .*$", re.M)
RX_RESOLUTION = re.compile(r"^resolution\s+the title's output size this run: (.*?)\s*$", re.M)
RX_UI_LAYOUT = re.compile(r"^ui layout\s+output (\d+)x(\d+);", re.M)
RX_HOOK = re.compile(
    r"hook: back-buffer block of 0x[0-9a-f]+ bytes for a (\d+)x(\d+) output"
    r"(?: \(the UI plane at (\d+)x(\d+)\))?, (\d) of 2 budgets patched(?: ultrawide_ui=(\S+))?")
RX_FIRST_APPLY = re.compile(r"^settings\s+the title's first settings apply: (.*)$", re.M)
RX_INTERVAL = re.compile(r"frame interval: asked by the title(?:, [^=\n]*)? interval=([0-9.]+)(ms|s)\b")
RX_FRAME_CAP = re.compile(r"^.*frame interval: asked by the title, the clock ticks at the cap.*$", re.M)
RX_LIVE_RATE = re.compile(r"frame interval: applied live frame_rate setting fps=(\d+)")
RX_SWAP = re.compile(
    r"swap chain: presenting to a window width=(\d+) height=(\d+)(?: picture=\[[^\]]*\])? format=(\d+)"
    r"(?: tearing_requested=\w+ tearing_supported=\w+)?(?: tearing=(true|false))?"
    r"(?: chain_flags=\d+)?(?: vsync=(true|false))?(?: sync_interval=(\d+))?")
RX_DLSS_CORE = re.compile(r"^dlss\s+DLSS: NGX core (.*?), model folder (.*?), preset ([^,\s]+)", re.M)
RX_FG_START = re.compile(r"^dlss\s+frame generation (off at the start|by (\w+) at the start, (\d+) generated to each frame \((\d)x[^)]*\))", re.M)
RX_FG_ON = re.compile(r"^.*\b\w+ frame generation: (?:on|running)\b.*$", re.M)
RX_REFLEX_MODE = re.compile(r"Reflex: through Streamline;[^\n]*?\bmode=(\w+)")
# A runner that says the state itself: "Reflex: off through Streamline; no sleep and no markers limit_us=0".
RX_REFLEX_STATE = re.compile(r"Reflex: (off|on|boost) through Streamline\b")
RX_REFLEX_DRIVER = re.compile(r"Reflex: low latency mode (on|off)\b(?:[^\n]*?\bboost=(true|false))?")
RX_STREAMLINE = re.compile(r"Streamline: on;")
# A runner that loads Streamline only for frame generation says why it did not.
RX_STREAMLINE_SKIPPED = re.compile(r"^.*Streamline(?:: not loaded| skipped at startup)\b.*$", re.M)
RX_RT_ON = re.compile(r"host ray tracing: on, the triangles' positions are copied into a pool mb=(\d+)")
RX_RT_OFF = re.compile(r"^.*host ray tracing: (?:off\b|\w+_RT=off|needs tier|the positions' pool or passes could not be made).*$", re.M)
RX_CONTEXT = re.compile(
    r"upscaler: the title made its FidelityFX context upscaler=\"([^\"]+)\" flags=(0x[0-9a-f]+) hdr=(\w+)"
    r" depth_inverted=(\w+) auto_exposure=(\w+) max_render=(\d+)x(\d+) max_upscale=(\d+)x(\d+)")
RX_FEATURE = re.compile(
    r"DLSS: feature made (?:kind=\"([^\"]*)\" )?render=(\d+)x(\d+) output=(\d+)x(\d+) perf_quality=(\d+)"
    r" preset=\"([^\"]+)\" flags=(0x[0-9a-f]+)(?: ray_reconstruction=(\w+))?")
RX_TAKEN = re.compile(
    r"upscaler: the settings' choice taken at the title's frame reset upscaler=\"([^\"]+)\" scale=([0-9.]+)")
# A mod that loaded, one that failed to, and an .asi left to a plugin host.
RX_MOD = re.compile(r"\bmod (?:loaded|failed to load|left to its plugin host) mod_name=(\S+)")

RX_FPS = re.compile(
    r"(?:^|: )([0-9.]+) fps, ([0-9.]+) ms/frame \(.*?\), (\d+) draws/frame; dropped per frame: (\d+) without a host pipeline"
    r" \((\d+) being made\), (\d+) indirect executions")
RX_HITCH = re.compile(r"hitch: frame interval exceeded threshold dt_ms=([0-9.]+)")
RX_HITCH_FIELD = re.compile(r"\b(pso_wait_ms|making)=([0-9.]+)")
# The hitch line in its other form: the time between two presents and what was made meanwhile.
RX_HITCH_PRESENTS = re.compile(
    r"hitch: (\d+) ms between presents; title threads meanwhile: (\d+) ms \(summed over threads\) on (\d+) pipelines\s+"
    r"not made yet, (\d+) made by them; host pipelines made meanwhile: (\d+) from their blobs, (\d+) compiled; (\d+) queued")
RX_PIPELINE_STALL = re.compile(r"pipeline: stall on draw/dispatch ms=(\d+)")
# The runner's other periodic line, printed with the fps line while frames are shown: how long the times between two
# presents were in the seconds since the line before. The groups: frames, shortest, median, 95th, 99th, longest (ms);
# the change from one frame to the next: median, 95th, largest (ms); the time the line covers (microseconds), which
# not every runner prints.
RX_PRESENTS = re.compile(
    r"times between presents over (\d+) frames: shortest ([0-9.]+) ms, median ([0-9.]+), 95th percentile ([0-9.]+),"
    r" 99th ([0-9.]+), longest ([0-9.]+); change from one to the next: median ([0-9.]+) ms, 95th percentile ([0-9.]+),"
    r" largest ([0-9.]+)(?:; total interval (\d+) us)?")
RX_EXCEPTION = re.compile(r"^\w+: (first-chance exception|unhandled exception) (0x[0-9a-fA-F]+) at (.*)$")
RX_PANIC = re.compile(r"^\w+: panic on thread ")


def entry(check_id, status, expected="", observed="", evidence="", scope="run"):
    """One record of checks.json."""
    return {"id": check_id, "scope": scope, "status": status, "expected": _short(expected, 300),
            "observed": _short(observed, 300), "evidence": _short(evidence, 500)}


def _short(value, limit):
    text = "" if value is None else str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def parse_utc(text):
    """Microseconds since 1970 of an ISO stamp like 2026-12-15T06:15:00.123456Z; None if it is not one."""
    match = _UTC.match(str(text).strip()) if text is not None else None
    if not match:
        return None
    return _stamp(match.groups())


def _stamp(parts):
    year, month, day, hour, minute, second, fraction = parts
    whole = calendar.timegm((int(year), int(month), int(day), int(hour), int(minute), int(second)))
    micro = int((fraction or "0").ljust(6, "0")[:6])
    return whole * 1000000 + micro


def format_utc(utc_us):
    if utc_us is None:
        return "?"
    whole, micro = divmod(int(utc_us), 1000000)
    parts = time.gmtime(whole)
    return "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ" % (parts.tm_year, parts.tm_mon, parts.tm_mday, parts.tm_hour,
                                                    parts.tm_min, parts.tm_sec, micro // 1000)


class Line:
    __slots__ = ("number", "text", "utc_us", "level", "message", "before_us", "after_us")

    def __init__(self, number, text):
        self.number = number
        self.text = text
        self.utc_us = None
        self.level = None
        self.message = text
        self.before_us = None
        self.after_us = None


class Log:
    """A log file with its colour codes removed, line by line, each with the time it can be given."""

    def __init__(self, lines, problem=None):
        self.lines = lines
        self.problem = problem
        self.text = "\n".join(line.text for line in lines)
        self._starts = None
        stamps = [line.utc_us for line in lines if line.utc_us is not None]
        self.first_us = stamps[0] if stamps else None
        self.last_us = stamps[-1] if stamps else None

    def line_at(self, offset):
        """The full line of self.text that holds the character at `offset`."""
        start = self.text.rfind("\n", 0, offset) + 1
        end = self.text.find("\n", offset)
        return self.text[start:end if end >= 0 else len(self.text)]

    def find(self, pattern):
        return pattern.search(self.text)

    def find_all(self, pattern):
        return list(pattern.finditer(self.text))


def parse_log(raw):
    """A Log from the bytes (or text) of a log file."""
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    lines = []
    last = None
    for number, text in enumerate(_ANSI.sub("", raw).replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        line = Line(number, text.rstrip())
        match = _TIMED.match(line.text)
        if match:
            line.utc_us = _stamp(match.groups()[:7])
            line.level = match.group(8)
            line.message = match.group(9)
            last = line.utc_us
        line.before_us = last
        lines.append(line)
    following = None
    for line in reversed(lines):
        if line.utc_us is not None:
            following = line.utc_us
        line.after_us = following
    while lines and not lines[-1].text:
        lines.pop()
    return Log(lines)


def read_log(path):
    """The Log of a file; an empty Log with `problem` set when the file cannot be read."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as error:
        return Log([], "%s cannot be read: %s" % (os.path.basename(path), error.strerror or error))
    log = parse_log(raw)
    if not log.lines:
        log.problem = "%s is empty" % os.path.basename(path)
    return log


class Clock:
    """Counter ticks to UTC, from the `clock_sync` pairs and `qpc_hz` of run.json."""

    def __init__(self, run):
        self.problem = None
        self.note = ""
        self._origin = None
        self._us_per_tick = None
        hz = run.get("qpc_hz") if isinstance(run, dict) else None
        hz = hz if isinstance(hz, int) and not isinstance(hz, bool) and hz > 0 else None
        pairs = []
        for pair in (run.get("clock_sync") or []) if isinstance(run, dict) else []:
            if not isinstance(pair, dict):
                continue
            ticks = pair.get("qpc")
            stamp = parse_utc(pair.get("utc"))
            if isinstance(ticks, int) and not isinstance(ticks, bool) and stamp is not None:
                pairs.append((ticks, stamp))
        pairs.sort()
        if not pairs:
            self.problem = "run.json has no usable clock_sync pair, so log times cannot be placed on the flight's clock"
            return
        first, last = pairs[0], pairs[-1]
        self._origin = first
        nominal = 1000000.0 / hz if hz else None
        if last[0] - first[0] >= (hz or 10000000):
            slope = (last[1] - first[1]) / float(last[0] - first[0])
            if nominal is None or abs(slope - nominal) <= nominal * 0.001:
                self._us_per_tick = slope
                self.note = "two clock pairs %.1f s apart" % ((last[1] - first[1]) / 1e6)
                return
            self.note = "the two clock pairs disagree with the counter's frequency; the frequency was used"
        if nominal is None:
            self._origin = None
            self.problem = "run.json has one clock_sync pair and no qpc_hz"
            return
        self._us_per_tick = nominal
        if not self.note:
            self.note = "one clock pair and the counter's frequency"

    @property
    def usable(self):
        return self._origin is not None

    def utc_us(self, ticks):
        return int(round(self._origin[1] + (ticks - self._origin[0]) * self._us_per_tick))

    def ticks(self, utc_us):
        """Counter ticks (a float) of a UTC stamp in microseconds: the other direction of utc_us()."""
        return self._origin[0] + (utc_us - self._origin[1]) / self._us_per_tick


def _norm_path(path):
    text = str(path).strip().strip('"').replace("/", "\\")
    lead = "\\\\" if text.startswith("\\\\") else ""
    text = re.sub(r"\\+", r"\\", text[len(lead):]).rstrip("\\")
    return (lead + text).lower()


def _same_path(a, b):
    return _norm_path(a) == _norm_path(b)


def _is_runner_log(log):
    return bool(log.lines) and (log.find(RX_SETTINGS) or log.find(RX_CONSOLE) or log.find(RX_SETTINGS_WRITTEN))


def _size(text):
    match = re.match(r"^(\d+)x(\d+)$", str(text))
    return (int(match.group(1)), int(match.group(2))) if match else None


def _interval_ms(frame_rate):
    return round(1000000.0 / frame_rate) / 1000.0


def _asked_ms(match):
    return float(match.group(1)) * (1000.0 if match.group(2) == "s" else 1.0)


def profile_prefix(profile, prefix=None):
    """The environment prefix the checks read a run with: the run's own, else LARP."""
    return prefix or DEFAULT_PREFIX


def _dropped_keys(run):
    """The preset's settings that the runner does not know (run.json settings_generic.dropped, written by the
    harness): left out of its file, or in it for the last time and ignored by the runner."""
    block = run.get("settings_generic") if isinstance(run.get("settings_generic"), dict) else {}
    return block["dropped"] if isinstance(block.get("dropped"), list) else []


def _written_keys(run, preset, runner):
    """The settings the runner got: the preset's, without those it does not know, so that its settings line is
    compared with what it could take."""
    dropped = _dropped_keys(run)
    return [key for key in settings_ini.runner_settings(preset, runner) if key not in dropped]


def source_conditions(log, runner, preset, run, prefix=None):
    """The condition entries of a run of the runner family, from its log and the `env` of run.json.

    runner: the run's profile (runners.profile_of_run); every run has the same. prefix: the run's
    environment prefix."""
    prefix = profile_prefix(runner, prefix)
    expect = presets.runner_expect(preset, runner, prefix)
    env = run.get("env") if isinstance(run.get("env"), dict) else {}
    generic = run.get("settings_generic") if isinstance(run.get("settings_generic"), dict) else {}
    instead = generic.get("variables") if isinstance(generic.get("variables"), dict) else {}
    instead = dict(instead, **dict(streamline.variables_of_run(run), **weather.variables_of_run(run)))
    covered = _is_runner_log(log)
    nothing = log.problem or "runner.log has no line of a runner's start-up"
    out = []

    def absent(check_id, pattern, expected, wrong):
        found = log.find(pattern)
        if found:
            out.append(entry(check_id, "fail", expected, wrong, log.line_at(found.start())))
        elif covered:
            out.append(entry(check_id, "pass", expected, "no such line", ""))
        else:
            out.append(entry(check_id, "unknown", expected, "", nothing))

    # console profile
    want = CONSOLE_NAMES.get(expect.get("console"), str(expect.get("console")))
    found = log.find(RX_CONSOLE)
    if not found:
        out.append(entry("conditions.console", "unknown", want, "", nothing if not covered else "no `console` line"))
    else:
        out.append(entry("conditions.console", "pass" if found.group(1) == want else "fail", want, found.group(1),
                         found.group(0)))

    # the settings line: the file's options, and what the environment fixed
    wanted_settings = {key: settings_ini.printed_value(runner, key, value)
                       for key, value in settings_ini.runner_settings(preset, runner).items()
                       if key in _written_keys(run, preset, runner)}
    wanted_text = ", ".join("%s=%s" % item for item in wanted_settings.items()) or "every option at default"
    table = settings_ini.options(runner)
    by_variable = {"%s_%s" % (prefix, option.env): option.key for option in table.values() if option.env}
    wanted_fixed = {by_variable[name]: (value, name)
                    for name, value in presets.runner_env(preset, runner, prefix).items() if name in by_variable}
    wanted_fixed_text = ", ".join("%s=%s (%s)" % (key, pair[0], pair[1]) for key, pair in wanted_fixed.items()) or "nothing"
    settings = log.find(RX_SETTINGS)
    written = log.find(RX_SETTINGS_WRITTEN)
    settings_path = None
    if settings:
        settings_path = settings.group(1)
        seen = dict(item.split("=", 1) for item in settings.group(4).split(", ") if "=" in item) if settings.group(4) else {}
        seen_text = ", ".join("%s=%s" % item for item in seen.items()) or "every option at default"
        problems = ["%s not set" % key for key in wanted_settings if key not in seen]
        problems += ["%s=%s, not %s" % (key, seen[key], wanted_settings[key]) for key in wanted_settings
                     if key in seen and seen[key] != wanted_settings[key]]
        problems += ["%s=%s set but not by the preset" % (key, seen[key]) for key in seen if key not in wanted_settings]
        total = int(settings.group(3)) if settings.group(3) else None
        if problems:
            out.append(entry("conditions.settings", "fail", wanted_text, "%s (%s)" % ("; ".join(problems), seen_text),
                             settings.group(0)))
        elif total is not None and total != settings_ini.option_count(runner):
            out.append(entry("conditions.settings", "warn", wanted_text, seen_text,
                             "the runner has %d options, rbench's table of them %d: the runner's version differs from "
                             "the one the table was taken from; %s" % (total, settings_ini.option_count(runner),
                                                                       settings.group(0))))
        else:
            out.append(entry("conditions.settings", "pass", wanted_text, seen_text, settings.group(0)))
        fixed = {key: (value, name) for key, value, name in RX_FIXED.findall(settings.group(6) or "")}
        # What the runner says its environment fixed must be what this run's preset set, and nothing else. The
        # preset's variables are the measure (presets.runner_env), not only those rbench's table of the runner's
        # options knows by name: a runner of the family with an option the table lacks names it here all the
        # same, and it was the harness that set it.
        given = dict(presets.runner_env(preset, runner, prefix), **instead)
        # A runner that says its output size on a line of its own ("... 3840x2160 from LARP_RESOLUTION") need not
        # name the variable in the settings line as well.
        said = log.find(RX_RESOLUTION)
        if said and "resolution" in wanted_fixed and "resolution" not in fixed \
                and said.group(1) == "%s from %s" % wanted_fixed["resolution"]:
            fixed["resolution"] = wanted_fixed["resolution"]
        differences = ["%s is missing (%s=%s)" % (key, pair[1], pair[0]) for key, pair in wanted_fixed.items()
                       if key not in fixed]
        for key, (value, name) in fixed.items():
            if name not in given:
                differences.append("%s=%s comes from %s, which this run did not set" % (key, value, name))
            elif key in wanted_fixed and value != wanted_fixed[key][0]:
                differences.append("%s=%s, not %s (%s)" % (key, value, wanted_fixed[key][0], name))
        found_text = ", ".join("%s=%s (%s)" % (key, pair[0], pair[1]) for key, pair in fixed.items()) or "nothing"
        out.append(entry("conditions.environment_overrides", "fail" if differences else "pass", wanted_fixed_text,
                         "; ".join(differences) if differences else found_text,
                         settings.group(0) if not differences else "the runner's settings line names as fixed by "
                         "the environment: %s" % found_text))
    elif written:
        text = "the runner found no settings.ini and wrote its defaults"
        out.append(entry("conditions.settings", "fail", wanted_text, text, written.group(0)))
        out.append(entry("conditions.environment_overrides", "unknown", wanted_fixed_text, "", written.group(0)))
        settings_path = written.group(1)
    else:
        out.append(entry("conditions.settings", "unknown", wanted_text, "", nothing if not covered else "no `settings` line"))
        out.append(entry("conditions.environment_overrides", "unknown", wanted_fixed_text, "",
                         nothing if not covered else "no `settings` line"))

    # the variables the harness set
    if env:
        findings = presets.environment_findings(preset, runner, env, prefix, instead)
        levels = [level for level, _text in findings]
        status = "fail" if "fail" in levels else "warn" if levels else "pass"
        out.append(entry("conditions.environment", status,
                         "the preset's variables and the harness's folders, nothing else of the runner",
                         "; ".join(text for _level, text in findings) or "as expected",
                         "run.json env: " + ", ".join("%s=%s" % (name, env[name]) for name in sorted(env)
                                                      if name.startswith(prefix + "_"))))
    else:
        out.append(entry("conditions.environment", "unknown", "the preset's variables", "",
                         "run.json holds no `env`"))

    # folders
    data_dir = env.get(prefix + "_DATA_DIR")
    storage = log.find(RX_TITLE)
    if settings_path is None and storage is None:
        out.append(entry("conditions.data_dir", "unknown", data_dir or "", "", nothing if not covered else "no line names the data folder"))
    elif not data_dir:
        out.append(entry("conditions.data_dir", "unknown", "the run's data folder", settings_path or storage.group(1),
                         "run.json env has no %s_DATA_DIR to compare with" % prefix))
    else:
        problems = []
        if settings_path is not None and not _same_path(settings_path, os.path.join(data_dir, TITLE_FOLDER, "settings.ini")):
            problems.append("settings file %s" % settings_path)
        if storage is not None and not _same_path(storage.group(1), os.path.join(data_dir, TITLE_FOLDER, "storage")):
            problems.append("storage %s" % storage.group(1))
        out.append(entry("conditions.data_dir", "fail" if problems else "pass", data_dir,
                         "; ".join(problems) or data_dir,
                         (settings.group(0) if settings else written.group(0) if written else storage.group(0))))
    for check_id, pattern, variable, tail in (
            ("conditions.cache_dir", RX_DSTORAGE, prefix + "_CACHE_DIR", "dstorage"),
            ("conditions.shader_replace", RX_SHADER_REPLACE, prefix + "_SHADER_REPLACE", "")):
        found = log.find(pattern)
        given = env.get(variable)
        if not found and not given and check_id == "conditions.shader_replace" and data_dir and covered:
            # rbench names the folder of every build that has one: this build came without, and used none.
            out.append(entry(check_id, "pass", "no folder: this build has none", "none", "the log names no folder"))
        elif not found:
            out.append(entry(check_id, "unknown", given or "", "", nothing if not covered else "no line names the folder"))
        elif not given:
            out.append(entry(check_id, "unknown", "", found.group(1), "run.json env has no %s to compare with" % variable))
        else:
            want_path = os.path.join(given, tail) if tail else given
            out.append(entry(check_id, "pass" if _same_path(found.group(1), want_path) else "fail", want_path,
                             found.group(1), log.line_at(found.start())))

    # A key the runner does not know, and that the run's record counts as left out, is no refusal: the runner flew
    # without it, as in its next runs, whose file has no such line. The run's flag says it in both (run.flags).
    warned = [match.group(0) for match in log.find_all(RX_WARN_SETTINGS)]
    refused = [text for text in warned if not settings_ini.refused_keys(text) & set(_dropped_keys(run))]
    want = "no setting refused by the runner"
    if refused:
        out.append(entry("conditions.no_refused_setting", "fail", want, "the runner refused a key or a value",
                         refused[0]))
    elif covered:
        ignored = ", ".join(sorted(settings_ini.refused_keys("\n".join(warned))))
        out.append(entry("conditions.no_refused_setting", "pass", want,
                         "it only ignored what it does not know: %s" % ignored if ignored else "no such line",
                         warned[0] if warned else ""))
    else:
        out.append(entry("conditions.no_refused_setting", "unknown", want, "", nothing))
    absent("conditions.no_menu_change", RX_MENU, "no change in the runner's own menu during the run",
           "a setting was changed in the runner's menu")

    # output size
    output = _size(expect.get("output"))
    want = "%s from %s_RESOLUTION" % (expect.get("output"), prefix)
    resolution = log.find(RX_RESOLUTION)
    layout = log.find(RX_UI_LAYOUT)
    hook = log.find(RX_HOOK)
    seen = []
    wrong = []
    if resolution:
        seen.append(resolution.group(1))
        if resolution.group(1) != want:
            wrong.append("the output size is `%s`" % resolution.group(1))
    if layout:
        seen.append("ui layout %sx%s" % layout.group(1, 2))
        if (int(layout.group(1)), int(layout.group(2))) != output:
            wrong.append("the ui layout line says %sx%s" % layout.group(1, 2))
    if hook:
        seen.append("back-buffer block for %sx%s, %s of 2 budgets" % hook.group(1, 2, 5))
        if (int(hook.group(1)), int(hook.group(2))) != output or hook.group(5) != "2":
            wrong.append("the back-buffer hook says %sx%s, %s of 2 budgets patched" % hook.group(1, 2, 5))
    if wrong:
        out.append(entry("conditions.output_size", "fail", want, "; ".join(wrong),
                         (resolution or layout or hook).group(0)))
    elif resolution:
        out.append(entry("conditions.output_size", "pass", want, "; ".join(seen), resolution.group(0)))
    else:
        out.append(entry("conditions.output_size", "unknown", want, "; ".join(seen),
                         nothing if not covered else "no `resolution` line"))

    # the title's frame rate and the interval it asks for
    rate = expect.get("frame_rate")
    apply = log.find(RX_FIRST_APPLY)
    if not apply:
        out.append(entry("conditions.frame_rate", "unknown", "frame_rate %s put into the title's settings" % rate, "",
                         nothing if not covered else "no `first settings apply` line (the title did not get that far)"))
    else:
        put = re.search(r"\bframe_rate (\d+)\b", apply.group(1))
        status = "pass" if put and int(put.group(1)) == rate else "fail"
        out.append(entry("conditions.frame_rate", status, "frame_rate %s put into the title's settings" % rate,
                         ("frame_rate %s" % put.group(1)) if put else "frame_rate not among the values put in",
                         apply.group(0)))
    want_ms = _interval_ms(rate)
    intervals = log.find_all(RX_INTERVAL)
    capped = log.find(RX_FRAME_CAP)
    live = [m for m in log.find_all(RX_LIVE_RATE) if int(m.group(1)) != rate]
    values = sorted(set(_asked_ms(m) for m in intervals))
    off = [m for m in intervals if abs(_asked_ms(m) - want_ms) > 0.002]
    if capped:
        out.append(entry("conditions.frame_interval", "fail", "%.3f ms, no extra cap" % want_ms,
                         "the runner's clock ticks at an extra cap", capped.group(0)))
    elif off or live:
        seen_text = "intervals asked: %s ms" % (", ".join("%.3f" % value for value in values) or "none")
        if live:
            seen_text += "; frame rate changed during the run to %s" % ", ".join(sorted(set(m.group(1) for m in live)))
        out.append(entry("conditions.frame_interval", "fail", "%.3f ms" % want_ms, seen_text,
                         log.line_at((off or live)[0].start())))
    elif intervals:
        out.append(entry("conditions.frame_interval", "pass", "%.3f ms" % want_ms,
                         "%.3f ms in %d lines" % (values[0], len(intervals)), log.line_at(intervals[0].start())))
    else:
        out.append(entry("conditions.frame_interval", "unknown", "%.3f ms" % want_ms, "",
                         nothing if not covered else "no `frame interval` line"))

    # presentation
    swaps = log.find_all(RX_SWAP)
    if not swaps:
        out.append(entry("conditions.presentation", "unknown", "format 28 (SDR), vsync off", "",
                         nothing if not covered else "no `swap chain` line"))
    else:
        bad = [m for m in swaps if m.group(3) != "28" or m.group(5) == "true" or m.group(6) not in (None, "0")]
        shown = "; ".join(sorted(set("%sx%s format=%s tearing=%s" % (m.group(1, 2, 3) + (m.group(4) or "not said",))
                                     for m in swaps)))
        out.append(entry("conditions.presentation", "fail" if bad else "pass", "format 28 (SDR), vsync off", shown,
                         log.line_at((bad or swaps)[0].start())))
    contexts = log.find_all(RX_CONTEXT)
    features = log.find_all(RX_FEATURE)
    taken = log.find_all(RX_TAKEN)
    out.extend(_upscaler_entries(log, expect, contexts, features, taken, covered, nothing))

    # DLSS model
    letter = expect.get("dlss_preset")
    if letter:
        core = log.find(RX_DLSS_CORE)
        if not core:
            out.append(entry("conditions.dlss_model", "unknown", "preset %s" % letter, "",
                             nothing if not covered else "no `DLSS: NGX core` line (DLSS not there?)"))
        else:
            problems = []
            if core.group(3) != letter:
                problems.append("the runner's model is %s" % core.group(3))
            for m in features:
                if m.group(7) != letter:
                    problems.append("a feature was made with preset %s" % m.group(7))
                if m.group(9) == "true":
                    problems.append("ray reconstruction is on")
            folder = env.get(prefix + "_DLSS_PATH")
            if folder and not _same_path(core.group(2), folder):
                problems.append("the model folder is %s, not %s" % (core.group(2), folder))
            seen_text = "preset %s; %d feature line(s); model folder %s" % (core.group(3), len(features), core.group(2))
            out.append(entry("conditions.dlss_model", "fail" if problems else "pass", "preset %s" % letter,
                             "; ".join(sorted(set(problems))) or seen_text, core.group(0)))

    # frame generation
    want = str(expect.get("frame_generation", "off"))
    start = log.find(RX_FG_START)
    running = log.find(RX_FG_ON)
    if want == "off":
        if running or (start and start.group(1) != "off at the start"):
            out.append(entry("conditions.frame_generation", "fail", "off", "frame generation was on",
                             (running or start).group(0)))
        elif start:
            out.append(entry("conditions.frame_generation", "pass", "off", "off at the start, no line of it running",
                             start.group(0)))
        else:
            out.append(entry("conditions.frame_generation", "unknown", "off", "",
                             nothing if not covered else "no `frame generation ... at the start` line"))
    else:
        factor = (start.group(4) + "x") if start and start.group(4) else None
        if not start:
            out.append(entry("conditions.frame_generation", "unknown", want, "", "no `frame generation ... at the start` line"))
        else:
            out.append(entry("conditions.frame_generation", "pass" if factor == want else "fail", want,
                             factor or "off", start.group(0)))

    # Reflex
    want = str(expect.get("reflex", "off"))
    modes = [m.group(1) for m in log.find_all(RX_REFLEX_MODE)]
    for m in log.find_all(RX_REFLEX_DRIVER):
        modes.append("Off" if m.group(1) == "off" else "Boost" if m.group(2) == "true" else "On")
    modes += [REFLEX_MODES[m.group(1)] for m in log.find_all(RX_REFLEX_STATE)]
    if not modes:
        out.append(entry("conditions.reflex", "unknown", want, "", nothing if not covered else "no `Reflex:` line with a mode"))
    else:
        first = log.find(RX_REFLEX_MODE) or log.find(RX_REFLEX_DRIVER) or log.find(RX_REFLEX_STATE)
        status = "pass" if set(modes) == {REFLEX_MODES.get(want, want)} else "fail"
        out.append(entry("conditions.reflex", status, want, ", ".join(sorted(set(modes))).lower(),
                         log.line_at(first.start())))

    # ray tracing
    want = str(expect.get("ray_tracing", "on"))
    rt_on = log.find(RX_RT_ON)
    rt_off = log.find(RX_RT_OFF)
    if rt_off:
        out.append(entry("conditions.ray_tracing", "pass" if want == "off" else "fail", want, "off", rt_off.group(0)))
    elif rt_on:
        out.append(entry("conditions.ray_tracing", "pass" if want == "on" else "fail", want, "on, %s MB pool" % rt_on.group(1),
                         log.line_at(rt_on.start())))
    else:
        out.append(entry("conditions.ray_tracing", "unknown", want, "", nothing if not covered else "no `host ray tracing: on` line"))

    # Streamline and mods: not preset keys, but they change how frames are presented or what code runs
    found = log.find(RX_STREAMLINE)
    skipped = log.find(RX_STREAMLINE_SKIPPED)
    if found:
        out.append(entry("conditions.streamline", "pass", "on", "on", log.line_at(found.start())))
    elif covered and (swaps or skipped):
        out.append(entry("conditions.streamline", "warn", "on", "no `Streamline: on` line",
                         skipped.group(0) if skipped else
                         "the swap chain was made without Streamline's proxy; the other runs present through it"))
    else:
        out.append(entry("conditions.streamline", "unknown", "on", "", nothing if not covered else "no swap chain was made"))
    mods = [m.group(1) for m in log.find_all(RX_MOD)]
    if mods:
        out.append(entry("conditions.mods", "warn", "no mod loaded by the runner", ", ".join(mods),
                         log.line_at(log.find(RX_MOD).start())))
    elif covered:
        out.append(entry("conditions.mods", "pass", "no mod loaded by the runner", "none", ""))
    else:
        out.append(entry("conditions.mods", "unknown", "no mod loaded by the runner", "", nothing))
    return out


def _upscaler_entries(log, expect, contexts, features, taken, covered, nothing):
    """conditions.upscaler, .upscaler_mode and .render_size from the upscaler lines of any runner's log."""
    out = []
    upscaler = str(expect.get("upscaler", "off"))
    mode = expect.get("upscaler_mode")
    output = _size(expect.get("output"))
    render = _size(expect.get("render")) if expect.get("render") else None
    name = UPSCALER_NAMES.get(upscaler, upscaler)
    if upscaler == "off":
        active = contexts or features or [m for m in taken if m.group(1) != UPSCALER_NAMES["off"]]
        if active:
            out.append(entry("conditions.upscaler", "fail", "off (the title's own upscaler)",
                             "%d FidelityFX context and %d DLSS feature line(s)" % (len(contexts), len(features)),
                             log.line_at(active[0].start())))
        elif covered:
            out.append(entry("conditions.upscaler", "pass", "off (the title's own upscaler)",
                             "no upscaler context was made",
                             "absence of a line is all a log can show in this mode"))
        else:
            out.append(entry("conditions.upscaler", "unknown", "off (the title's own upscaler)", "", nothing))
        out.append(entry("conditions.render_size", "unknown", expect.get("render") or "not provable", "",
                         "with the upscaler off no runner writes a render size into its log"))
        return out
    wrong = [m for m in contexts if m.group(1).lower() != name.lower()] + \
            [m for m in taken if m.group(1).lower() != name.lower()]
    if wrong:
        out.append(entry("conditions.upscaler", "fail", name, wrong[0].group(1), log.line_at(wrong[0].start())))
    elif contexts:
        out.append(entry("conditions.upscaler", "pass", name, "%s in %d context line(s)" % (contexts[0].group(1), len(contexts)),
                         log.line_at(contexts[0].start())))
    else:
        out.append(entry("conditions.upscaler", "unknown", name, "",
                         nothing if not covered else "no `FidelityFX context` line (the title did not get that far)"))
    if mode is not None:
        level = PERF_QUALITY.get(str(mode))
        scale_wrong = [m for m in taken if str(mode) == "quality" and abs(float(m.group(2)) - 2.0 / 3.0) > 1e-3]
        level_wrong = [m for m in features if level is not None and int(m.group(6)) != level]
        want = "%s (perf_quality %s)" % (mode, level)
        if level_wrong or scale_wrong:
            first = (level_wrong or scale_wrong)[0]
            out.append(entry("conditions.upscaler_mode", "fail", want,
                             "perf_quality %s" % ", ".join(sorted(set(m.group(6) for m in features))) if features else "scale %s" % first.group(2),
                             log.line_at(first.start())))
        elif features and level is not None:
            out.append(entry("conditions.upscaler_mode", "pass", want, "perf_quality %s in %d feature line(s)" % (features[0].group(6), len(features)),
                             log.line_at(features[0].start())))
        else:
            out.append(entry("conditions.upscaler_mode", "unknown", want, "",
                             nothing if not covered else "no `DLSS: feature made` line (it appears when the world first renders)"))
    if render is None:
        out.append(entry("conditions.render_size", "unknown", "not stated by the preset", "", "the preset expects no render size"))
        return out
    want = "%dx%d -> %dx%d" % (render + output)
    bad = [m for m in contexts if (int(m.group(6)), int(m.group(7))) != render or (int(m.group(8)), int(m.group(9))) != output]
    bad += [m for m in features if (int(m.group(2)), int(m.group(3))) != render or (int(m.group(4)), int(m.group(5))) != output]
    if bad:
        first = bad[0]
        seen = "%sx%s -> %sx%s" % (first.group(6, 7, 8, 9) if first.re is RX_CONTEXT else first.group(2, 3, 4, 5))
        out.append(entry("conditions.render_size", "fail", want, seen, log.line_at(first.start())))
    elif features:
        out.append(entry("conditions.render_size", "pass", want,
                         "%sx%s -> %sx%s in %d feature and %d context line(s)" % (features[0].group(2, 3, 4, 5) + (len(features), len(contexts))),
                         log.line_at(features[0].start())))
    elif contexts:
        out.append(entry("conditions.render_size", "unknown", want,
                         "the context's capacity is %sx%s -> %sx%s" % contexts[0].group(6, 7, 8, 9),
                         "no `DLSS: feature made` line, which gives the size really evaluated"))
    else:
        out.append(entry("conditions.render_size", "unknown", want, "",
                         nothing if not covered else "no `FidelityFX context` and no `DLSS: feature made` line"))
    return out


# What a line must hold before any expression is tried: read_line is called for every line of a run as it flies.
LINE_CUES = (" fps, ", "times between presents", "hitch: ", "stall on draw")


def read_line(text):
    """What one line of the runner's log says about the frames, or None: for every other line, and for a line
    without a time. One of

        {"kind": "fps", "utc_us", "fps", "frame_ms", "draws", "draws_dropped", "being_made", "indirect"}
        {"kind": "presents", "utc_us", "frames", "min_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "step_p50_ms",
         "step_p95_ms", "step_max_ms", "span_us"}           span_us None when the line does not say it
        {"kind": "hitch", "utc_us", "ms", "shaders"}        shaders: it waited for, or made, pipelines
        {"kind": "stall", "utc_us", "ms"}                   a draw waited for a pipeline

    The same expressions, in the same order, as the checks of a finished run use (_events_of), so that a line means
    the same while a run flies and afterwards."""
    for cue in LINE_CUES:
        if cue in text:
            break
    else:
        return None
    match = _TIMED.match(_ANSI.sub("", text).strip())
    if not match:
        return None
    utc_us, message = _stamp(match.groups()[:7]), match.group(9)
    found = RX_FPS.search(message)
    if found:
        return {"kind": "fps", "utc_us": utc_us, "fps": float(found.group(1)), "frame_ms": float(found.group(2)),
                "draws": int(found.group(3)), "draws_dropped": int(found.group(4)),
                "being_made": int(found.group(5)), "indirect": int(found.group(6))}
    found = RX_PRESENTS.search(message)
    if found:
        numbers = [float(found.group(index)) for index in range(2, 10)]
        return dict(zip(("min_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "step_p50_ms", "step_p95_ms",
                         "step_max_ms"), numbers), kind="presents", utc_us=utc_us, frames=int(found.group(1)),
                    span_us=int(found.group(10)) if found.group(10) else None)
    found = RX_HITCH.search(message)
    if found:
        fields = dict((name, float(value)) for name, value in RX_HITCH_FIELD.findall(message))
        return {"kind": "hitch", "utc_us": utc_us, "ms": float(found.group(1)),
                "shaders": fields.get("pso_wait_ms", 0.0) > 0.0 or fields.get("making", 0.0) > 0.0}
    found = RX_HITCH_PRESENTS.search(message)
    if found:
        return {"kind": "hitch", "utc_us": utc_us, "ms": float(found.group(1)),
                "shaders": any(int(found.group(index)) > 0 for index in (3, 4, 5, 6, 7))}
    found = RX_PIPELINE_STALL.search(message)
    if found:
        return {"kind": "stall", "utc_us": utc_us, "ms": float(found.group(1))}
    return None


def _events_of(log, runner):
    """The timed and untimed lines the cleanliness checks read, as plain tuples."""
    fps, hitches, stalls, exceptions = [], [], [], []
    for line in log.lines:
        if line.utc_us is None:
            if RX_EXCEPTION.match(line.text) or RX_PANIC.match(line.text):
                exceptions.append((line.before_us, line.after_us, line.text))
            continue
        found = RX_FPS.search(line.message)
        if found:
            fps.append((line.utc_us, int(found.group(4)), int(found.group(5)), int(found.group(6)), line.text))
            continue
        found = RX_HITCH.search(line.message)
        if found:
            fields = dict((name, float(value)) for name, value in RX_HITCH_FIELD.findall(line.message))
            making = fields.get("pso_wait_ms", 0.0) > 0.0 or fields.get("making", 0.0) > 0.0
            hitches.append((line.utc_us, float(found.group(1)), making, line.text))
            continue
        found = RX_HITCH_PRESENTS.search(line.message)
        if found:
            making = any(int(found.group(index)) > 0 for index in (3, 4, 5, 6, 7))
            hitches.append((line.utc_us, float(found.group(1)), making, line.text))
            continue
        found = RX_PIPELINE_STALL.search(line.message)
        if found:
            stalls.append((line.utc_us, float(found.group(1)), line.text))
    return fps, hitches, stalls, exceptions


def cleanliness(log, runner, windows, clock):
    """Four entries for every measured pass: pipelines, dropped draws, hitches, exception reports.

    `windows` are the dicts of scenario.windows (pass, measured, start_qpc, end_qpc).
    """
    out = []
    measured = [window for window in windows if window.get("measured", True)]
    if not measured:
        return out
    ids = ("clean.pipelines", "clean.dropped_draws", "clean.hitches", "clean.exceptions")
    wanted = ("no pipeline being made", "no draw dropped", "no hitch line", "no exception report")
    reason = None
    if log.problem or not log.lines:
        reason = log.problem or "the log is empty"
    elif log.first_us is None:
        reason = "the log has no timed line"
    elif not clock.usable:
        reason = clock.problem
    fps, hitches, stalls, exceptions = ([], [], [], []) if reason else _events_of(log, runner)
    for window in measured:
        scope = "pass:%s" % window.get("pass")
        if reason:
            out.extend(entry(check_id, "unknown", want, "", reason, scope) for check_id, want in zip(ids, wanted))
            continue
        start = clock.utc_us(window["start_qpc"])
        end = clock.utc_us(window["end_qpc"])
        span = int(FPS_COUNTER_SPAN_S * 1e6)
        inside = [item for item in fps if start <= item[0] <= end]
        counted = [item for item in fps if start < item[0] < end + span]
        covered = any(start <= item[0] <= end + int((FPS_LINE_PERIOD_S + 0.5) * 1e6) for item in fps) \
            and log.last_us is not None and log.last_us >= end
        where = "%s to %s" % (format_utc(start), format_utc(end))
        not_covered = "no fps line of the runner between %s (the log runs from %s to %s)" % (
            where, format_utc(log.first_us), format_utc(log.last_us))
        hits = [item for item in hitches if item[0] > start and item[0] - int(item[1] * 1000) < end]
        waits = [item for item in stalls if item[0] > start and item[0] - int(item[1] * 1000) < end]

        making = [item for item in inside if item[2] > 0]
        making_hits = [item for item in hits if item[2]]
        if making or making_hits or waits:
            first = (making or making_hits or waits)[0]
            seen = []
            if making:
                seen.append("%d fps line(s) with pipelines being made (most %d)" % (len(making), max(item[2] for item in making)))
            if making_hits:
                seen.append("%d hitch line(s) that waited for or made pipelines" % len(making_hits))
            if waits:
                seen.append("%d draw(s) waited for a pipeline (longest %d ms)" % (len(waits), max(item[1] for item in waits)))
            out.append(entry(ids[0], "fail", wanted[0], "; ".join(seen), first[-1], scope))
        elif inside or covered:
            out.append(entry(ids[0], "pass", wanted[0], "%d fps line(s) in the pass, all with 0 being made" % len(inside), "", scope))
        else:
            out.append(entry(ids[0], "unknown", wanted[0], "", not_covered, scope))

        dropped = [item for item in counted if item[1] > 0]
        indirect = [item for item in counted if item[3] > 0]
        note = "the runner counts drops for about one second in five"
        if dropped:
            out.append(entry(ids[1], "fail", wanted[1], "%d fps line(s) with draws dropped (most %d per frame)"
                             % (len(dropped), max(item[1] for item in dropped)), dropped[0][-1], scope))
        elif indirect:
            out.append(entry(ids[1], "warn", wanted[1], "%d fps line(s) with indirect executions dropped (most %d per frame)"
                             % (len(indirect), max(item[3] for item in indirect)), indirect[0][-1], scope))
        elif counted or covered:
            out.append(entry(ids[1], "pass", wanted[1], "0 in %d fps line(s)" % len(counted), note, scope))
        else:
            out.append(entry(ids[1], "unknown", wanted[1], "", not_covered, scope))

        if hits:
            worst = max(hits, key=lambda item: item[1])
            out.append(entry(ids[2], "warn", wanted[2], "%d hitch line(s), longest %.0f ms" % (len(hits), worst[1]), worst[-1], scope))
        elif covered:
            out.append(entry(ids[2], "pass", wanted[2], "none", "", scope))
        else:
            out.append(entry(ids[2], "unknown", wanted[2], "", not_covered, scope))

        reports = [item for item in exceptions
                   if (item[0] is None or item[0] <= end) and (item[1] is None or item[1] >= start)]
        if reports:
            out.append(entry(ids[3], "fail", wanted[3], "%d exception report(s)" % len(reports),
                             "%s (between %s and %s)" % (reports[0][2], format_utc(reports[0][0]), format_utc(reports[0][1])), scope))
        elif covered:
            out.append(entry(ids[3], "pass", wanted[3], "none", "", scope))
        else:
            out.append(entry(ids[3], "unknown", wanted[3], "", not_covered, scope))
    return out


# ---------------------------------------------------------------- the game's own account, for the Advanced page

def reports(log):
    """What the game's own log says, each entry with its line's UTC microseconds:

        {"reports": [{utc_us, fps, frame_ms, draws, draws_dropped, being_made, indirect}],   the fps lines
         "hitches": [{utc_us, ms, shaders}], "stalls": [{utc_us, ms}],                       as the checks read them
         "errors": [{before_us, after_us, text}],            exception and panic reports, which have no time
         "steps": [{utc_us, text, warning}],                 the lines of runners.LOG_MARKERS, with the marker's text
         "warnings": [{utc_us, text}]}                       other WARN and ERROR lines, their first 160 characters

    The first three are read by read_line, so a line says the same here, in the checks and while a run flies."""
    out = {"reports": [], "hitches": [], "stalls": [], "errors": [], "steps": [], "warnings": []}
    lists = {"fps": out["reports"], "hitch": out["hitches"], "stall": out["stalls"]}
    for line in log.lines:
        if line.utc_us is None:
            if RX_EXCEPTION.match(line.text) or RX_PANIC.match(line.text):
                out["errors"].append({"before_us": line.before_us, "after_us": line.after_us, "text": line.text[:160]})
            continue
        found = read_line(line.text)
        if found is not None:
            kind = found.pop("kind")
            if kind in lists:
                lists[kind].append(found)
            continue                    # the percentile line belongs to its fps line and is no entry of its own
        marker = runners.progress_marker(line.text)
        if marker is not None:
            out["steps"].append({"utc_us": line.utc_us, "text": marker[1], "warning": marker[1].startswith("WARNING")})
        elif line.level in ("WARN", "ERROR"):
            out["warnings"].append({"utc_us": line.utc_us, "text": line.message[:160]})
    return out


def pass_figures(found, clock, window):
    """The game's own account of one pass, counted exactly as cleanliness counts it. found: reports(log). window:
    {"start_qpc", "end_qpc"}. With start and end the UTC of the two marks:

        reports             the game's reports (fps lines) with start <= stamp <= end
        shader_reports      those of them that said shaders were being built (being_made above 0)
        shader_most         the largest number being built at once among them
        hitch_lines         hitch lines whose long interval overlaps the pass (stamp > start and stamp - ms < end)
        hitch_longest_ms    the longest of them
        hitch_shader_lines  those of them that waited for, or made, shaders
        stall_lines         lines of a draw that waited for a shader, counted like the hitch lines
        stall_longest_ms    the longest of them

    Without a report inside the pass nobody knows what was built: shader_reports and shader_most are None, and the
    counts of hitch and stall lines are None unless such a line is there."""
    start, end = clock.utc_us(window["start_qpc"]), clock.utc_us(window["end_qpc"])
    inside = [item for item in found["reports"] if start <= item["utc_us"] <= end]

    def overlaps(item):                 # the long interval ended at the line's stamp and began `ms` before it
        return item["utc_us"] > start and item["utc_us"] - int(item["ms"] * 1000) < end
    hits = [item for item in found["hitches"] if overlaps(item)]
    waits = [item for item in found["stalls"] if overlaps(item)]
    known = bool(inside)
    return {"reports": len(inside),
            "shader_reports": sum(1 for item in inside if item["being_made"] > 0) if known else None,
            "shader_most": max(item["being_made"] for item in inside) if known else None,
            "hitch_lines": len(hits) if known or hits else None,
            "hitch_longest_ms": max((item["ms"] for item in hits), default=None),
            "hitch_shader_lines": sum(1 for item in hits if item["shaders"]) if known or hits else None,
            "stall_lines": len(waits) if known or waits else None,
            "stall_longest_ms": max((item["ms"] for item in waits), default=None)}
