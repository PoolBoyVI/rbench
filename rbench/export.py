# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Exports of runs and comparisons (Markdown, CSV, JSON) and the text of "Copy diagnostics" (design 7.3.5).

Everything that leaves the program through here is sanitized: an absolute path becomes a placeholder (<runs>,
<data>, <home>, <path>, ...), the user's and the machine's names become <user> and <machine>, a full sha256
becomes its first 12 characters in an export (the builds' and the hook's hashes tell builds apart) and <sha256> in
the diagnostics (whose log lines may name any file's hash), and what identifies the player's game files or profile
(game-file hashes, the settings profile container's id) is dropped.
"""
import csv
import io
import json
import os
import platform
import re
import sys

from rbench import __version__, memory, report

FORMATS = ("md", "csv", "json")
EXPORT_RUN_SCHEMA = "rbench-export-run-1"
EXPORT_COMPARE_SCHEMA = "rbench-export-compare-1"
LOG_LINES = 200
APP_LOG = "app.log"

# A Windows path: a drive letter or a UNC share, up to the next character a path in our files does not hold.
PATH = re.compile(r"(?i)(?<![\w<])(?:[a-z]:[\\/]|\\\\[^\\/\s\"']+[\\/])[^\s\"'<>|;,)]*")
HEX64 = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{12})[0-9A-Fa-f]{52}(?![0-9A-Fa-f])")
CONTAINER_ID = re.compile(r"(?i)(SettingsProfileSettings~)[0-9a-f]+")
SAVE_SLOT = re.compile(r"(?i)(saves[\\/])[0-9a-f]{16}([\\/])[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# JSON keys dropped from exports: hashes of the player's game files and the profile container's name and path.
DROP_KEYS = ("game_sha256", "game_exe_sha256", "title_sha256", "data_sha256", "container", "name_on_disk")
PROFILE_KEYS = ("container", "name", "files")
# Settings that hold no path and no name: shown as they are in diagnostics. Every other setting shows whether it is
# set, never its value.
PLAIN_SETTINGS = ("schema", "version", "capture_backend", "frame_capture", "theme", "language", "advanced",
                  "provider", "input", "zones", "warm", "preset", "repeats", "check_updates", "telemetry")


def _names(environ=None):
    """{name: placeholder} of what identifies the user and the PC: the user's name, the machine's name, the
    folders that carry them (the profile folder and the app data folders)."""
    environ = os.environ if environ is None else environ
    out = {}
    for key, placeholder in (("USERNAME", "<user>"), ("COMPUTERNAME", "<machine>"), ("USERDOMAIN", "<machine>")):
        value = (environ.get(key) or "").strip()
        if len(value) >= 3:
            out[value] = placeholder
    return out


def _roots(cfg=None, environ=None, run_dirs=()):
    """[(folder, placeholder)], the longest first: a path below one keeps its tail behind the placeholder."""
    environ = os.environ if environ is None else environ
    roots = []
    for run_dir in run_dirs:
        roots.append((os.path.abspath(run_dir), "<run>"))
    try:
        from rbench import paths
        for function, placeholder in (("runs_dir", "<runs>"), ("library_dir", "<library>"), ("jobs_dir", "<jobs>"),
                                      ("snapshots_dir", "<snapshots>"), ("play_dir", "<play>"),
                                      ("logs_dir", "<logs>")):
            roots.append((getattr(paths, function)(cfg or {}), placeholder))
        roots.append((paths.data_root(environ), "<data>"))
        roots.append((paths.app_root(), "<app>"))
    except Exception:           # another owner's module: the generic placeholders below still apply
        pass
    for key, placeholder in (("LOCALAPPDATA", "<localappdata>"), ("APPDATA", "<appdata>"), ("TEMP", "<temp>"),
                             ("TMP", "<temp>"), ("USERPROFILE", "<home>"), ("ProgramData", "<programdata>"),
                             ("ProgramFiles", "<programfiles>"), ("SystemRoot", "<windows>")):
        value = (environ.get(key) or "").strip()
        if value and os.path.isabs(value):
            roots.append((value, placeholder))
    cleaned = []
    for folder, placeholder in roots:
        folder = os.path.normpath(str(folder)).rstrip("\\/")
        if folder and len(folder) > 3:
            cleaned.append((folder, placeholder))
    cleaned.sort(key=lambda pair: -len(pair[0]))
    return cleaned


class Sanitizer(object):
    """Replaces what identifies the user, the PC and the player's files in text and in JSON-like data."""

    def __init__(self, cfg=None, environ=None, run_dirs=(), hide_hashes=False):
        self.roots = _roots(cfg, environ, run_dirs)
        self.names = _names(environ)
        self.hide_hashes = hide_hashes

    def _path(self, match):
        """A path below none of the known folders: only a file name is kept."""
        normal = match.group(0).replace("/", "\\").rstrip("\\")
        tail = normal.rsplit("\\", 1)[-1] if "\\" in normal else ""
        return "<path>\\" + tail if tail and "." in tail and not tail.endswith(":") else "<path>"

    def _names_out(self, text):
        for name, placeholder in self.names.items():
            text = re.sub(r"(?i)(?<![\w])%s(?![\w])" % re.escape(name), placeholder, text)
        return text

    def text(self, text):
        text = str(text)
        text = SAVE_SLOT.sub(r"\1<id>\2<id>", text)
        text = CONTAINER_ID.sub(r"\1<id>", text)
        for folder, placeholder in self.roots:
            for form in (folder, folder.replace("\\", "/"), folder.replace("\\", "\\\\")):
                text = re.sub(r"(?i)%s(?=$|[\\/\s\"'<>|;,)])" % re.escape(form), lambda _: placeholder, text)
        text = self._names_out(text)
        text = PATH.sub(self._path, text)
        return HEX64.sub("<sha256>" if self.hide_hashes else r"\1", text)

    def data(self, value, key=None):
        if isinstance(value, dict):
            out = {}
            for name, item in value.items():
                if name in DROP_KEYS or "game" in str(name).lower() and "sha" in str(name).lower():
                    continue
                if key == "profile_container" and name in PROFILE_KEYS:
                    continue
                out[self.text(name)] = self.data(item, name)
            return out
        if isinstance(value, (list, tuple)):
            return [self.data(item, key) for item in value]
        if isinstance(value, str):
            return self.text(value)
        return value


def _destination(dest, stem, fmt):
    """The file to write: dest itself, or <dest>\\<stem>.<fmt> when dest is a folder."""
    if fmt not in FORMATS:
        raise ValueError("the export format must be one of %s, not %r" % (", ".join(FORMATS), fmt))
    dest = os.path.abspath(str(dest))
    if os.path.isdir(dest):
        return os.path.join(dest, "%s.%s" % (stem, fmt))
    parent = os.path.dirname(dest)
    if parent and not os.path.isdir(parent):
        raise ValueError("the folder to export to does not exist: %s" % parent)
    return dest


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def _csv(header, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(["" if value is None else value for value in row])
    return out.getvalue()


def _figure(value, digits=4):
    return round(value, digits) if isinstance(value, float) else value


def run_export_text(run_dir, fmt="md", sanitizer=None):
    """The sanitized text of a run's export in a format (md, csv, json)."""
    sanitizer = sanitizer or Sanitizer(run_dirs=[run_dir])
    loaded = report.load_run(run_dir)
    if fmt == "md":
        return sanitizer.text(report._report_text(loaded))
    run, results, checks = (loaded[name] if isinstance(loaded[name], dict) else {} for name in ("run", "results",
                                                                                                    "checks"))
    summary = report.run_summary(run_dir)
    if fmt == "csv":
        keys = ("samples", "fps_mean", "low_1pct_fps", "low_0_1pct_fps", "frametime_p50_ms", "frametime_p95_ms",
                "frametime_p99_ms", "frames_over_100ms", "worst_frame_ms")
        rows = [[summary["id"], entry.get("zone"), entry.get("name"), _figure(entry.get("window_s"))]
                + [_figure(entry.get(key)) for key in keys]
                for entry in results.get("zones") or [] if isinstance(entry, dict)]
        overall = results.get("overall") if isinstance(results.get("overall"), dict) else {}
        rows.append([summary["id"], "all", "all zones (pooled)", _figure(overall.get("window_s"))]
                    + [_figure(overall.get(key)) for key in keys])
        rows.append([summary["id"], "mean", "mean of zones", None, None, _figure(results.get("fps_mean_of_zones"))]
                    + [None] * (len(keys) - 1))
        return sanitizer.text(_csv(["run", "zone", "name", "seconds"] + list(keys), rows))
    record = {name: run.get(name) for name in ("schema", "tool_version", "id", "created_utc", "label", "runner",
                                               "build", "preset", "route", "provider", "input", "passes", "machine",
                                               "status", "failure", "flags", "capture", "hook_pack", "save", "job",
                                               "profile_container", "memory") if name in run}
    if isinstance(record.get("runner"), dict):
        record["runner"] = {key: value for key, value in record["runner"].items() if key not in ("host_dir",)}
    data = {"schema": EXPORT_RUN_SCHEMA, "exported_by": "rbench %s" % __version__, "summary": summary,
            "run": record, "results": {name: results.get(name) for name in ("frame_source", "zones", "overall",
                                                                           "fps_mean_of_zones", "capture_health")},
            "checks": {"verdict": checks.get("verdict"), "checks": checks.get("checks") or []},
            # Every reading of the memory in the measured lap (memory.jsonl); null for a run that kept none.
            "memory_looks": memory.read_looks(run_dir)}
    return json.dumps(sanitizer.data(data), indent=1, sort_keys=True) + "\n"


def export_run(run_dir, dest, fmt="md"):
    """Write a run's sanitized export (md: its report; csv: its zone figures; json: run, figures, checks and the
    memory readings) to dest (a file, or a folder for <run id>.<fmt>) and return the path written."""
    path = _destination(dest, report.run_summary(run_dir)["id"], fmt)
    return _write(path, run_export_text(run_dir, fmt))


def export_lab_log(run_dir, dest):
    """Write a timed run's frame-time log for the PortWatch Lab's form (lab.lab_log_text: the measured frames in
    PresentMon's column names; it holds the program's file name and process id and nothing else of the PC) to
    dest (a file, or a folder for <run id>-lab-frames.csv) and return the path written. ValueError when the run
    has no measured frames or dest's folder does not exist."""
    from . import lab
    loaded = report.load_run(run_dir)
    run = loaded["run"] if isinstance(loaded["run"], dict) else {}
    text = lab.lab_log_text(run_dir, run)
    dest = os.path.abspath(str(dest))
    if os.path.isdir(dest):
        dest = os.path.join(dest, "%s%s" % (report.run_summary(run_dir)["id"], lab.LOG_SUFFIX))
    elif os.path.dirname(dest) and not os.path.isdir(os.path.dirname(dest)):
        raise ValueError("the folder to export to does not exist: %s" % os.path.dirname(dest))
    return _write(dest, text)


def compare_export_text(run_dirs, fmt="md", include_invalid=False, sanitizer=None):
    run_dirs = list(run_dirs)
    sanitizer = sanitizer or Sanitizer(run_dirs=run_dirs)
    if fmt == "md":
        return sanitizer.text(report.compare(run_dirs, include_invalid=include_invalid))
    data = report.compare_data(run_dirs, include_invalid)
    if fmt == "csv":
        ranked = {(item["runner"], item["build"]): item for item in data["ranking"]}
        rows = []
        for build in data["builds"]:
            item = ranked.get((build["runner"], build["build"]))
            rows.append(["build", item["rank"] if item else None, build["label"], None, None, build["n_used"],
                         build["n_runs"], _figure(build["fps"]), _figure(build["spread_pct"]),
                         _figure(build["p50_ms"]), _figure(build["low_1pct_fps"]), _figure(build["fps_pooled"]),
                         item["delta_pct"] if item else None])
        for run in data["runs"]:
            rows.append(["run", None, "%s %s" % (run["runner"], run["build_label"]), run["id"], run["verdict"],
                         1 if run["used"] else 0, None, _figure(run["fps_mean_of_zones"]), None,
                         _figure(run["frametime_p50_ms"]), _figure(run["low_1pct_fps"]), _figure(run["fps_pooled"]),
                         None])
        rows.append(["lead", None, data["lead"]["text"], None, None, None, None, None, None, None, None, None, None])
        return sanitizer.text(_csv(["row", "rank", "build", "run", "verdict", "used", "runs", "mean_of_zones_fps",
                                    "spread_pct", "median_frame_time_ms", "low_1pct_fps", "pooled_fps",
                                    "vs_leader_pct"], rows))
    data = dict(data, export_schema=EXPORT_COMPARE_SCHEMA, exported_by="rbench %s" % __version__)
    return json.dumps(sanitizer.data(data), indent=1, sort_keys=True) + "\n"


def export_compare(run_dirs, dest, fmt="md", include_invalid=False):
    """Write a comparison's sanitized export to dest (a file, or a folder for comparison.<fmt>); returns the path."""
    path = _destination(dest, "comparison", fmt)
    return _write(path, compare_export_text(run_dirs, fmt, include_invalid))


# ---- "Copy diagnostics"

def _setting_lines(cfg, sanitizer, prefix=""):
    lines = []
    for key in sorted(cfg or {}):
        value = cfg[key]
        name = prefix + str(key)
        if isinstance(value, dict):
            lines.extend(_setting_lines(value, sanitizer, name + "."))
        elif key in PLAIN_SETTINGS or prefix.startswith("advanced.") or isinstance(value, (bool, int, float)) \
                or value is None:
            lines.append("  %s: %s" % (name, sanitizer.text(json.dumps(value))))
        else:
            lines.append("  %s: %s" % (name, "<set>" if value not in ("", [], ()) else "<not set>"))
    return lines


def _probe(name, function, sanitizer):
    try:
        value = function()
    except Exception as error:   # a probe of another owner's module: report it, never fail the whole text
        return ["%s: could not be read (%s)" % (name, type(error).__name__)]
    if isinstance(value, (dict, list)):
        text = json.dumps(sanitizer.data(value), sort_keys=True, default=str)
    else:
        text = sanitizer.text(value)
    return ["%s: %s" % (name, text)]


def _default_probes(cfg):
    def module(name):
        import importlib
        return importlib.import_module("rbench." + name)

    probes = [("capture", lambda: module("capture").status(cfg)),
              ("runtimes", lambda: module("runtimes").runtimes_status(cfg))]
    vendor = None
    try:
        vendor = module("vendor")
    except Exception:
        pass
    if vendor is not None and hasattr(vendor, "verify_hook_pack"):
        probes.append(("hook pack", lambda: vendor.verify_hook_pack(cfg)))
    else:
        probes.append(("hook pack", lambda: "not checked by this build"))
    return probes


def _log_tail(cfg, lines=LOG_LINES):
    try:
        from rbench import paths
        path = os.path.join(paths.logs_dir(cfg or {}), APP_LOG)
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().splitlines()[-lines:]
    except (OSError, ImportError, AttributeError):
        return None


def diagnostics(cfg, probes=None, environ=None, log_lines=None):
    """The sanitized text of "Copy diagnostics": versions, settings without paths, capture, hook pack and runtimes
    status, and the last 200 lines of logs\\app.log with paths replaced. Starts nothing and asks for
    nothing; probes ([(name, function)]) and log_lines replace the real ones in tests."""
    sanitizer = Sanitizer(cfg, environ, hide_hashes=True)
    lines = ["rbench diagnostics", "",
             "rbench %s, Python %s, %s %s (%s)" % (__version__, platform.python_version(), platform.system(),
                                                   platform.version(), platform.machine()),
             "frozen: %s" % bool(getattr(sys, "frozen", False)), "", "settings:"]
    lines.extend(_setting_lines(cfg if isinstance(cfg, dict) else {}, sanitizer) or ["  (none)"])
    lines.extend(["", "status:"])
    for name, function in (probes if probes is not None else _default_probes(cfg)):
        lines.extend("  " + line for line in _probe(name, function, sanitizer))
    tail = log_lines if log_lines is not None else _log_tail(cfg)
    lines.extend(["", "last %d lines of %s:" % (LOG_LINES, APP_LOG)])
    if tail is None:
        lines.append("  (no log yet)")
    else:
        lines.extend("  " + sanitizer.text(line) for line in list(tail)[-LOG_LINES:])
    return "\n".join(lines) + "\n"
