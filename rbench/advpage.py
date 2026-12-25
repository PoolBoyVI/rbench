# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The Advanced tab's own settings: columns, sorting, filters, filter sets, the chart, watched runs, the base, the
layout, the colours of a change and the two switches of the live view, kept in <data root>\advanced-page.json
(rbench-advanced-page-1), beside settings.json and written like it.

    defaults()            the page's first state
    checked(document)     the document as it is saved; ConfigError names every problem at once
    load(cfg)             {"settings", "problem", "saved"}; never raises
    save(cfg, document)   checked(), then the file in one step; what was saved

Python checks the form and the size and nothing else: which column, chart or colour ids exist is the page's
business, and the page drops what it does not know when it reads. A save holds the whole document; a key left
out gets its first value. A file that cannot be used (damaged, or written by a newer rbench) gives the first state
and one sentence, and the next save keeps it beside the new file under another name. Nothing here changes how a
run is flown. Standard library only.
"""
import json
import math
import os
import re

from . import fileio, library, paths, report

SCHEMA = "rbench-advanced-page-1"
FILE_NAME = "advanced-page.json"
MAX_BYTES = 64 * 1024               # of the whole document as it is written
MAX_SCREENS = 30                    # saved filter sets ("screens" is the file's word for them)
MAX_COLUMNS = 100
MAX_FILTERS = 30
MAX_SORT = 3
MAX_WATCH = 50
MAX_PANES = 12
MAX_MARKS = 40                      # kinds of mark that can be switched off
MAX_VALUES = 200                    # entries of a filter value that is a list
MAX_COLOURS = 8
NAME_CHARS = 60
VALUE_CHARS = 200
IDENT = re.compile(r"^[a-z][a-z0-9_.-]{0,39}$")
KEYS = ("schema", "table", "screens", "chart", "watch", "base", "layout", "colours", "live")
TABLE_KEYS = ("rows", "columns", "sort", "filters", "q")
CHART_KEYS = ("type", "scale", "scope", "step_s", "panes", "marks")
LIVE_KEYS = ("open_on_start", "measured")
ROWS = ("runs", "zones")
BASES = ("run", "build", "previous", "build_before")
NEWER = ("Your settings for this page were saved by a newer rbench, so the page starts as new. If you save now, "
         "the newer file is kept beside the new one as %s.")
DAMAGED = ("Your settings for this page could not be read, so the page starts as new. If you save now, the old "
           "file is kept beside the new one as %s.")
UNREADABLE = "Your settings for this page could not be read (%s), so the page starts as new."
NOT_WRITTEN = "the file %s in rbench's data folder could not be written (%%s)" % FILE_NAME


class ConfigError(ValueError):
    """A settings document that is not kept (api.translate answers 400 by the class's name)."""


def defaults():
    """The page's first state. Empty columns mean the columns shown at first, an empty sort newest first, no base
    "the build before". Python holds the ids of chart, layout and colours as text it does not understand: they
    stand here once so that the page needs no second list."""
    return {"schema": SCHEMA,
            "table": {"rows": "runs", "columns": [], "sort": [], "filters": [], "q": ""},
            "screens": [],
            "chart": {"type": "candles", "scale": "usual", "scope": "zone", "step_s": None, "panes": ["stutters"],
                      "marks": []},
            "watch": [],
            "base": None,
            "layout": {"panes": [{"id": "chart", "size": None, "open": True},
                                 {"id": "table", "size": None, "open": True}]},
            "colours": {"change": "blue-orange"},
            "live": {"open_on_start": False, "measured": False}}


# ---------------------------------------------------------------- the form of each part

def _number(value):
    """A whole number or a finite one (true and false are no numbers here)."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _line(value, what, problems, limit):
    """Text of one line: no control character, at most `limit` characters. It is kept as it is."""
    if not isinstance(value, str):
        problems.append("%s must be text" % what)
        return ""
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        problems.append("%s holds a control character" % what)
        return ""
    if len(value) > limit:
        problems.append("%s is longer than %d characters" % (what, limit))
    return value


def _name(value, what, problems):
    """A name a person typed: outer blanks cut, inner runs of blanks made one."""
    text = " ".join(_line(value, what, problems, 10 ** 6).split())
    if len(text) > NAME_CHARS:
        problems.append("%s is longer than %d characters" % (what, NAME_CHARS))
    return text


def _ident(value, what, problems):
    if not isinstance(value, str) or not IDENT.match(value):
        problems.append("%s must be a short name of lower-case letters, digits, _ . and -" % what)
        return None
    return value


def _idents(value, what, problems, limit):
    if not isinstance(value, list) or len(value) > limit:
        problems.append("%s must be a list of at most %d names" % (what, limit))
        return []
    found = [_ident(item, "an entry of %s" % what, problems) for item in value]
    return [item for item in found if item]


def _unknown(value, known, what, problems):
    names = sorted(str(key) for key in set(value) - set(known))
    if names:
        problems.append("unknown key(s) of %s: %s" % (what, ", ".join(names)))


def _scalar(value, problems):
    """One value a filter compares with: text, a finite number, true, false or null."""
    if value is None or isinstance(value, bool) or _number(value):
        return value
    if isinstance(value, float):
        problems.append("a filter's value must be a finite number")
        return None
    if isinstance(value, str):
        return _line(value, "a filter's value", problems, VALUE_CHARS)
    problems.append("a filter's value must be text, a number, true, false or a list of those")
    return None


def _filters(value, what, problems):
    if not isinstance(value, list) or len(value) > MAX_FILTERS:
        problems.append("%s: filters must be a list of at most %d filters" % (what, MAX_FILTERS))
        return []
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) - {"key", "op", "value"}:
            problems.append("a filter of %s must be an object with key, op and value" % what)
            continue
        wanted = item.get("value")
        if isinstance(wanted, list):
            if len(wanted) > MAX_VALUES:
                problems.append("a filter's value holds more than %d entries" % MAX_VALUES)
                wanted = []
            if any(isinstance(single, (list, dict)) for single in wanted):
                problems.append("a filter's value must be text, a number, true, false or a list of those")
                wanted = []
            wanted = [_scalar(single, problems) for single in wanted]
        else:
            wanted = _scalar(wanted, problems)
        out.append({"key": _ident(item.get("key"), "a filter's key", problems),
                    "op": _ident(item.get("op"), "a filter's op", problems), "value": wanted})
    return out


def _sort(value, what, problems):
    if not isinstance(value, list) or len(value) > MAX_SORT:
        problems.append("%s: sort must be a list of at most %d entries" % (what, MAX_SORT))
        return []
    out = []
    for item in value:
        if not isinstance(item, dict) or item.get("dir") not in ("asc", "desc"):
            problems.append("an entry of %s: sort must be an object with key and dir (asc or desc)" % what)
            continue
        out.append({"key": _ident(item.get("key"), "a sort key", problems), "dir": item["dir"]})
    return out


def _table(value, what, problems, extra=()):
    """The table as it was left, or one saved filter set (extra: its name's key)."""
    first = defaults()["table"]
    if not isinstance(value, dict):
        problems.append("%s must be an object" % what)
        return first
    _unknown(value, TABLE_KEYS + tuple(extra), what, problems)
    rows = value.get("rows", first["rows"])
    if rows not in ROWS:
        problems.append("%s: rows must be runs or zones" % what)
        rows = first["rows"]
    return {"rows": rows, "columns": _idents(value.get("columns", []), "%s: columns" % what, problems, MAX_COLUMNS),
            "sort": _sort(value.get("sort", []), what, problems),
            "filters": _filters(value.get("filters", []), what, problems),
            "q": _line(value.get("q", ""), "%s: the search text" % what, problems, VALUE_CHARS)}


def _screens(value, problems):
    if not isinstance(value, list) or len(value) > MAX_SCREENS:
        problems.append("screens must be a list of at most %d saved filter sets" % MAX_SCREENS)
        return []
    out, taken = [], set()
    for item in value:
        if not isinstance(item, dict):
            problems.append("a saved filter set must be an object")
            continue
        said = len(problems)
        name = _name(item.get("name", ""), "a saved filter set's name", problems)
        if not name and len(problems) == said:
            problems.append("a saved filter set needs a name")
        elif name.lower() in taken:
            problems.append("two saved filter sets are called %r" % name)
        taken.add(name.lower())
        found = {"name": name}
        found.update(_table(item, "the saved filter set %r" % name, problems, extra=("name",)))
        out.append(found)
    return out


def _chart(value, problems):
    first = defaults()["chart"]
    if not isinstance(value, dict):
        problems.append("chart must be an object")
        return first
    _unknown(value, CHART_KEYS, "chart", problems)
    step = value.get("step_s")
    if step is not None and not (_number(step) and 0 < step <= 600):
        problems.append("chart: step_s must be a number of seconds above 0 and up to 600, or null")
        step = None
    out = {name: _ident(value.get(name, first[name]), "chart: %s" % name, problems)
           for name in ("type", "scale", "scope")}
    out.update(step_s=step,
               panes=_idents(value.get("panes", first["panes"]), "chart: panes", problems, MAX_PANES),
               marks=_idents(value.get("marks", first["marks"]), "chart: marks", problems, MAX_MARKS))
    return out


def _watch(value, problems):
    if not isinstance(value, list) or len(value) > MAX_WATCH \
            or not all(isinstance(item, str) and report.RUN_ID.match(item) for item in value):
        problems.append("watch must be a list of at most %d run ids" % MAX_WATCH)
        return []
    return list(dict.fromkeys(value))           # each run once, in the order given


def _base(value, problems):
    """What a change is set against: only the fields that name it are kept."""
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("kind") not in BASES:
        problems.append("base must be null, a run, a build, previous or build_before")
        return None
    kind = value["kind"]
    if kind == "run":
        if not isinstance(value.get("id"), str) or not report.RUN_ID.match(value["id"]):
            problems.append("base: id must be a run id")
            return None
        return {"kind": kind, "id": value["id"]}
    if kind == "build":
        runner, build = value.get("runner"), value.get("build")
        if not isinstance(runner, str) or not library.RUNNER_ID.match(runner) or not isinstance(build, str) \
                or not library.BUILD_KEY.match(build):
            problems.append("base: runner and build must be a runner id and a build key")
            return None
        return {"kind": kind, "runner": runner, "build": build}
    return {"kind": kind}


def _layout(value, problems):
    panes = value.get("panes", defaults()["layout"]["panes"]) if isinstance(value, dict) else None
    if not isinstance(panes, list) or len(panes) > MAX_PANES:
        problems.append("layout must be an object with panes: a list of at most %d panes" % MAX_PANES)
        return defaults()["layout"]
    _unknown(value, ("panes",), "layout", problems)
    out = []
    for pane in panes:
        if not isinstance(pane, dict) or set(pane) - {"id", "size", "open"}:
            problems.append("a pane of the layout must be an object with id, size and open")
            continue
        size, shown = pane.get("size"), pane.get("open", True)
        if size is not None and not (_number(size) and 0 <= size <= 100):
            problems.append("a pane's size must be a number from 0 to 100, or null")
            size = None
        if not isinstance(shown, bool):
            problems.append("a pane's open must be true or false")
            shown = True
        out.append({"id": _ident(pane.get("id"), "a pane's id", problems), "size": size, "open": shown})
    return {"panes": out}


def _colours(value, problems):
    if not isinstance(value, dict) or len(value) > MAX_COLOURS:
        problems.append("colours must be an object of at most %d choices" % MAX_COLOURS)
        return {}
    out = {}
    for key, scheme in value.items():
        if _ident(key, "a colour choice", problems) and _ident(scheme, "the scheme of %s" % key, problems):
            out[key] = scheme
    return out


def _live(value, problems):
    """The two switches of the live view. A key left out is off."""
    out = dict.fromkeys(LIVE_KEYS, False)
    if not isinstance(value, dict):
        problems.append("live must be an object with %s" % " and ".join(LIVE_KEYS))
        return out
    _unknown(value, LIVE_KEYS, "live", problems)
    for name in LIVE_KEYS:
        if name in value and not isinstance(value[name], bool):
            problems.append("live: %s must be true or false" % name)
        elif name in value:
            out[name] = value[name]
    return out


def _text(document):
    return json.dumps(document, indent=1, ensure_ascii=False) + "\n"


def checked(document):
    """The document as it is saved: every key in its form, a key left out with its first value, names cleaned.
    ConfigError names every problem at once."""
    if not isinstance(document, dict):
        raise ConfigError("the page's settings must be a JSON object")
    problems = []
    if document.get("schema", SCHEMA) != SCHEMA:
        problems.append("schema must be %s, not %r" % (SCHEMA, document.get("schema")))
    unknown = sorted(str(key) for key in set(document) - set(KEYS))
    if unknown:
        problems.append("unknown key(s): %s" % ", ".join(unknown))
    first = defaults()
    out = {"schema": SCHEMA,
           "table": _table(document.get("table", first["table"]), "table", problems),
           "screens": _screens(document.get("screens", first["screens"]), problems),
           "chart": _chart(document.get("chart", first["chart"]), problems),
           "watch": _watch(document.get("watch", first["watch"]), problems),
           "base": _base(document.get("base"), problems),
           "layout": _layout(document.get("layout", first["layout"]), problems),
           "colours": _colours(document.get("colours", first["colours"]), problems),
           "live": _live(document.get("live", first["live"]), problems)}
    if problems:
        raise ConfigError("the page's settings: " + "; ".join(dict.fromkeys(problems)))
    try:
        size = len(_text(out).encode("utf-8"))
    except UnicodeEncodeError:
        raise ConfigError("the page's settings: a text holds a character that cannot be written")
    if size > MAX_BYTES:
        raise ConfigError("the page's settings are %d bytes, more than the %d that are kept" % (size, MAX_BYTES))
    return out


# ---------------------------------------------------------------- the file

def _aside(word):
    return FILE_NAME.replace(".json", ".%s.json" % word)


def _look(path):
    """(the document or None, the problem's sentence or None, what the file is: "none", "good", "damaged",
    "newer" or "unreadable"). Never raises."""
    try:
        with open(path, "rb") as handle:
            raw = handle.read(MAX_BYTES * 4 + 1)
    except FileNotFoundError:
        return None, None, "none"
    except OSError as error:
        return None, UNREADABLE % (error.strerror or error), "unreadable"
    try:
        document = json.loads(raw.decode("utf-8-sig"))
        schema = document.get("schema") if isinstance(document, dict) else None
        if isinstance(schema, str) and schema != SCHEMA and schema.startswith("rbench-advanced-page-"):
            return None, NEWER % _aside("newer"), "newer"
        return checked(document), None, "good"
    except Exception:                   # no JSON, no object, a form this version refuses: all one to the user
        return None, DAMAGED % _aside("damaged"), "damaged"


def load(cfg):
    """{"settings", "problem", "saved"}: the kept document, else the first state; problem is one plain sentence
    when the file is there and cannot be used. Never raises."""
    document, problem, _kind = _look(paths.advanced_page_path(cfg))
    return {"settings": document if document is not None else defaults(), "problem": problem,
            "saved": document is not None}


def save(cfg, document):
    """Check the document and write the file in one step; what was saved. A file that load() could not use is
    put beside it under another name (the last one of its kind is kept). ConfigError when the document is refused:
    nothing is touched then. OSError when the file cannot be written (no rights, a full disk): the file that was
    there is still whole and no half of a new one is left; not_written(error) is the sentence for the page."""
    saved = checked(document)
    path = paths.advanced_page_path(cfg)
    folder = os.path.dirname(os.path.abspath(path))
    kind = _look(path)[2]
    temporary = path + ".tmp"
    try:
        os.makedirs(folder, exist_ok=True)
        # The new file is whole before anything that is there is moved.
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(_text(saved))
        if kind in ("damaged", "newer"):
            fileio.replace(path, os.path.join(folder, _aside(kind)))
        fileio.replace(temporary, path)
    except OSError:
        try:
            os.remove(temporary)        # leave no half of a save behind
        except OSError:
            pass
        raise
    return saved


def not_written(error):
    """The plain sentence for a save that failed with an OSError: the file's name and the system's own reason, not
    the error's text, which would name the folder too."""
    return NOT_WRITTEN % (getattr(error, "strerror", None) or type(error).__name__)
