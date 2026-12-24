# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Makes the example answers of the Advanced tab's routes (tests/fixtures/advanced/examples/*.json).

    python -I tests/fixtures/advanced/make_examples.py [--routes columns,table,...] [--target <folder>]

Each file is {"request": {"method", "path", "query", "body"}, "status": 200, "answer": {...}}: one question of the
page and what rbench answered. The page's tests and the people who build the page read them; tests/test_advshapes.py
holds every route's answer to the keys of its example.

How they are made: an app session in fake mode over a new data folder that holds the two small runs of
make_runs.write_small; every question of ROUTES is asked through Api.handle, in ROUTES' order (the order matters:
a run is asked for before and after its frames were read). The files of the routes asked for are written; a
route's file is left as it is while a module that answers the route is not built (it says STUB = True) or when the
answer is not 200. Three files cannot be made without a flight and stay as they were written by hand: HAND_MADE.
"""
import io
import json
import os
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(os.path.dirname(HERE))
for _folder in (os.path.dirname(TESTS), TESTS, HERE):
    if _folder not in sys.path:
        sys.path.insert(0, _folder)
sys.dont_write_bytecode = True

import core_support  # noqa: E402
import make_runs  # noqa: E402

EXAMPLES = os.path.join(HERE, "examples")
OLD, NEW = make_runs.SMALL_RUNS[0][0], make_runs.SMALL_RUNS[1][0]
# (route, the modules that answer it, its examples: (file name, method, path, query, body)).
ROUTES = (
    ("columns", ("advindex",), (
        ("columns", "GET", "/api/advanced/columns", None, None),)),
    ("table", ("advindex",), (
        ("table-first", "POST", "/api/advanced/table", None,
         {"rows": "runs", "limit": 3, "base": {"kind": "build_before"}}),)),
    ("run", ("advindex", "advcache"), (
        ("run-not-read", "GET", "/api/advanced/runs/%s" % NEW, None, None),)),
    ("read", ("advindex", "advcache"), (
        ("read", "POST", "/api/advanced/read", None, {}),
        ("read-none", "POST", "/api/advanced/read", None, {}))),
    ("run", ("advindex", "advcache"), (
        ("run", "GET", "/api/advanced/runs/%s" % NEW, None, None),)),
    ("table", ("advindex",), (
        ("table-zones", "POST", "/api/advanced/table", None,
         {"rows": "zones", "columns": ["runner", "build_label", "zone", "fps", "stutters", "stutter_lost_ms",
                                       "unevenness_pct"],
          "filters": [{"key": "stutters", "op": "ge", "value": 1}], "sort": [{"key": "stutters", "dir": "desc"}],
          "limit": 2}),
        ("table-base", "POST", "/api/advanced/table", None,
         {"rows": "runs", "columns": ["runner", "build_label", "preset", "fps", "change_fps_pct", "change_word"],
          "base": {"kind": "run", "id": OLD}, "sort": [{"key": "change_fps_pct", "dir": "desc"}], "limit": 3}))),
    ("candles", ("advcache", "advchart"), (
        ("candles", "GET", "/api/advanced/runs/%s/candles" % NEW, {"pass": ["4"], "step": ["1"]}, None),
        ("candles-warm", "GET", "/api/advanced/runs/%s/candles" % NEW, {"pass": ["2"]}, None),
        ("candles-whole", "GET", "/api/advanced/runs/%s/candles" % NEW, {"whole": ["1"]}, None))),
    ("frames", ("advcache", "advchart"), (
        ("frames", "GET", "/api/advanced/runs/%s/frames" % NEW, {"pass": ["4"], "from": ["2"], "to": ["2.6"]},
         None),)),
    ("marks", ("advcache", "advchart", "advmarks"), (
        ("marks", "GET", "/api/advanced/runs/%s/marks" % NEW, {"pass": ["4"]}, None),)),
    ("overlay", ("advcache", "advchart", "advindex"), (
        ("overlay", "POST", "/api/advanced/overlay", None, {"runs": [OLD, NEW], "zone": 2, "step": 1.0}),)),
    ("page", ("advpage",), (
        ("page-get", "GET", "/api/advanced/page", None, None),
        ("page-put", "PUT", "/api/advanced/page", None, {"watch": [NEW], "base": {"kind": "run", "id": OLD}}))),
    ("live", ("advlive",), (
        ("live-idle", "GET", "/api/advanced/live", {"after": ["0"]}, None),)),
)
HAND_MADE = ("live-flying", "live-measured", "live-ended")
# A task's id is new at every start: the file shows a made-up one, so that making the files twice gives the same.
TASK_ID = "T100000a1b2c3"
WIDTH = 118


def route_names():
    return list(dict.fromkeys(route for route, _modules, _examples in ROUTES))


def stubs(modules):
    """Those of the modules that are not built yet (they say STUB = True)."""
    import importlib
    return [name for name in modules if getattr(importlib.import_module("rbench." + name), "STUB", False)]


class Session:
    """An app session in fake mode over a new data folder that holds the two small runs. close() ends it and
    removes the folder."""

    def __init__(self):
        from rbench import api, config, events, hostbridge, paths, tasks
        self.root = core_support.temp_dir()
        work = os.path.join(self.root, "data")
        os.makedirs(work)
        environ = {"RBENCH_DATA_ROOT": work, "LOCALAPPDATA": os.path.join(self.root, "profile", "Local"),
                   "APPDATA": os.path.join(self.root, "profile", "Roaming")}
        for name in ("LOCALAPPDATA", "APPDATA"):
            os.makedirs(environ[name])
        self._environ = mock.patch.dict(os.environ, environ)
        self._environ.start()
        try:
            os.environ.pop("RBENCH_CONFIG", None)
            self._forget()
            self.cfg = config.load_config(environ=os.environ)
            self.cfg["fake"] = True
            self.runs = make_runs.write_small(paths.runs_dir(self.cfg))
            emitter = events.Emitter()
            self.registry = tasks.Registry(emitter)
            self.api = api.Api(self.cfg, emitter=emitter, bridge=hostbridge.ShellBridge(open_things=False),
                               registry=self.registry)
            self.api.out = io.StringIO()
        except Exception:
            self.close()
            raise

    @staticmethod
    def _forget():
        """What the engine keeps for as long as the app runs belongs to one session only."""
        import importlib
        for name in ("advindex", "advmarks", "advlive"):
            importlib.import_module("rbench." + name).forget()

    def ask(self, method, path, query=None, body=None):
        """(status, answer) of one question. A table is asked again while the list of runs is still being made,
        and a task that reads frames is waited for."""
        for _ in range(50):
            response = self.api.handle(method, path, query or {}, json.loads(json.dumps(body)))
            data = response.data
            building = isinstance(data, dict) and isinstance(data.get("index"), dict) and data["index"].get("building")
            if response.status != 200 or not building:
                break
        if response.status == 200 and isinstance(data, dict) and isinstance(data.get("task"), str):
            self.registry.wait(data["task"], 120)
        return response.status, data

    def close(self):
        try:
            if getattr(self, "registry", None) is not None:
                self.registry.cancel_all(30)
            self._forget()
        finally:
            self._environ.stop()
            core_support.remove_dir(self.root)


def answers():
    """Ask every question of ROUTES in order; a list of (route, modules, file name, request, status, answer)."""
    session = Session()
    try:
        found = []
        for route, modules, examples in ROUTES:
            for name, method, path, query, body in examples:
                status, data = session.ask(method, path, query, body)
                request = {"method": method, "path": path, "query": query, "body": body}
                found.append((route, modules, name, request, status, json.loads(json.dumps(data, default=str))))
        return found
    finally:
        session.close()


# ---------------------------------------------------------------- the files' form

def _line(value):
    return json.dumps(value, ensure_ascii=True, separators=(", ", ": "))


def text_of(value, depth=0, lead=0):
    """JSON that a person can read and compare: what fits on a line stands on one; an object or a list that does
    not is packed line by line, and a part of it that needs lines of its own gets them. lead: the characters that
    stand before the value on its line."""
    whole = _line(value)
    if lead + len(whole) <= WIDTH or not isinstance(value, (dict, list)) or not value:
        return whole
    pad = " " * (depth + 1)
    if isinstance(value, dict):
        names = [json.dumps(key, ensure_ascii=True) + ": " for key in value]
        pieces = [name + text_of(item, depth + 1, len(pad) + len(name)) for name, item in zip(names, value.values())]
    else:
        pieces = [text_of(item, depth + 1, len(pad)) for item in value]
    rows, row = [], ""
    for piece in pieces:
        if "\n" in piece:
            rows += [row, piece] if row else [piece]
            row = ""
        elif row and len(pad) + len(row) + 2 + len(piece) >= WIDTH:
            rows.append(row)
            row = piece
        else:
            row = row + ", " + piece if row else piece
    if row:
        rows.append(row)
    first, last = ("[", "]") if isinstance(value, list) else ("{", "}")
    return first + "\n" + ",\n".join(pad + row for row in rows) + last


def write_file(target, name, request, status, answer):
    os.makedirs(target, exist_ok=True)
    if isinstance(answer, dict) and isinstance(answer.get("task"), str):
        answer = dict(answer, task=TASK_ID)
    with open(os.path.join(target, name + ".json"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text_of({"request": request, "status": status, "answer": answer}) + "\n")


def write(target=EXAMPLES, routes=None):
    """Make the examples of the routes named (all when None) and write them below target. Returns
    [(file name, "written" or the sentence why it was left as it is)]."""
    unknown = [name for name in routes or () if name not in route_names()]
    if unknown:
        raise ValueError("no such route: %s (there are: %s)" % (", ".join(unknown), ", ".join(route_names())))
    report = []
    for route, modules, name, request, status, answer in answers():
        if routes is not None and route not in routes:
            continue
        waiting = stubs(modules)
        if waiting:
            report.append((name, "left as it is: not built yet: %s" % ", ".join(waiting)))
        elif status != 200:
            message = answer.get("error", {}).get("message") if isinstance(answer, dict) else None
            report.append((name, "left as it is: the answer was %s (%s)" % (status, message)))
        else:
            write_file(target, name, request, status, answer)
            report.append((name, "written"))
    return report


def main(argv):
    routes, target = None, EXAMPLES
    rest = list(argv)
    while rest:
        word = rest.pop(0)
        if word == "--routes" and rest:
            routes = [name for name in rest.pop(0).split(",") if name]
        elif word == "--target" and rest:
            target = os.path.abspath(rest.pop(0))
        else:
            print("usage: python -I tests/fixtures/advanced/make_examples.py [--routes columns,table,...] "
                  "[--target <folder>]", file=sys.stderr)
            return 2
    try:
        report = write(target, routes)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    for name, what in report:
        print("%-19s %s" % (name + ".json", what))
    for name in HAND_MADE:
        print("%-19s written by hand: it cannot be made without a flight" % (name + ".json"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
