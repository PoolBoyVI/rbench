# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The flight plugin's event file scenario.jsonl: reading it and cutting it into measured windows."""
import json
import os

CHECKPOINTS = ("quarter", "half", "three_quarters")
# The events of one pass after its "pass" event, in the plugin's order (flyover-plugin.md 5.1). The supervisor
# ends a run whose events leave this order; a pass whose events do not follow it gets no figures either.
# The setup event is "teleport", or "spawn" when the player already stands at the zone's start.
PASS_SEQUENCE = (
    ("setup", ("teleport", "spawn")),
    ("phase", ("warmup",)),
    ("phase", ("flight",)),
    ("checkpoint", ("quarter",)),
    ("checkpoint", ("half",)),
    ("checkpoint", ("three_quarters",)),
    ("finish", ("flyover",)),
)


def read_events_ex(path):
    """Return (events, problems). Events are the complete JSON object lines, in file order.

    A missing file gives no events. A line that is not a JSON object is left
    out and named in problems; for a last line without a line end (the writer
    was interrupted) the text says so.
    """
    problems = []
    if not os.path.isfile(path):
        return [], ["%s does not exist" % os.path.basename(path)]
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as error:
        return [], ["%s cannot be read: %s" % (os.path.basename(path), error)]
    text = raw.decode("utf-8-sig", errors="replace")
    lines = text.split("\n")
    ends_with_newline = text.endswith("\n")
    events = []
    last = len(lines) - 1
    for number, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            event = None
        if isinstance(event, dict):
            events.append(event)
        elif number == last and not ends_with_newline:
            problems.append("the last line is cut off and was left out")
        else:
            problems.append("line %d is not a JSON object and was left out" % (number + 1))
    return events, problems


def read_events(path):
    """Every complete JSON line of scenario.jsonl; tolerant of a torn last line and of a missing file."""
    return read_events_ex(path)[0]


def _ticks(event):
    value = event.get("qpc_ticks")
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _collect(events):
    """Group the events by pass. Returns (order of pass numbers, {pass: record}, session record)."""
    session = {"anchor_qpc": None, "finished_qpc": None, "error": None, "first_qpc": None, "last_qpc": None, "qpc_hz": None}
    by_pass = {}
    order = []
    current = None
    for event in events:
        kind = event.get("event")
        name = event.get("name")
        ticks = _ticks(event)
        if ticks is not None:
            if session["first_qpc"] is None:
                session["first_qpc"] = ticks
            session["last_qpc"] = ticks
        hz = event.get("qpc_hz")
        if isinstance(hz, int) and not isinstance(hz, bool) and hz > 0 and session["qpc_hz"] is None:
            session["qpc_hz"] = hz
        if kind == "anchor":
            session["anchor_qpc"] = ticks
            continue
        if kind == "pass":
            try:
                number = int(name)
            except (TypeError, ValueError):
                current = None
                continue
            current = {"pass": number, "pass_qpc": ticks, "start_qpc": None, "end_qpc": None, "qpc_hz": None,
                       "checkpoints": {}, "error": None, "repeated": number in by_pass, "sequence": []}
            if number not in by_pass:
                order.append(number)
            by_pass[number] = current
            continue
        if kind == "finish" and name == "session":
            session["finished_qpc"] = ticks
            continue
        if kind == "error":
            session["error"] = name
            if current is not None:
                current["error"] = name
            continue
        if current is None:
            continue
        if kind in ("setup", "phase", "checkpoint", "finish"):
            current["sequence"].append((kind, name, ticks))
        if kind == "phase" and name == "flight":
            current["start_qpc"] = ticks
            if isinstance(hz, int) and not isinstance(hz, bool) and hz > 0:
                current["qpc_hz"] = hz
        elif kind == "checkpoint" and name in CHECKPOINTS:
            current["checkpoints"][name] = ticks
        elif kind == "finish" and name == "flyover":
            current["end_qpc"] = ticks
    return order, by_pass, session


def sequence_problem(sequence):
    """Why a pass's events (after its "pass" event) are not the plugin's sequence, or None when they are."""
    for index, (kind, names) in enumerate(PASS_SEQUENCE):
        if index >= len(sequence):
            return "the event %s/%s is missing" % (kind, "|".join(names))
        seen_kind, seen_name, _ticks = sequence[index]
        if seen_kind != kind or seen_name not in names:
            if not any(other_kind == kind and other_name in names for other_kind, other_name, _ in sequence[index:]):
                return "the event %s/%s is missing" % (kind, "|".join(names))
            return "%s/%s came where %s/%s belongs" % (seen_kind, seen_name, kind, "|".join(names))
    if len(sequence) > len(PASS_SEQUENCE):
        extra = sequence[len(PASS_SEQUENCE)]
        return "%s/%s came after the finish of the flight" % (extra[0], extra[1])
    stamps = [ticks for _kind, _name, ticks in sequence]
    if any(ticks is None for ticks in stamps):
        return "an event carries no time stamp (qpc_ticks)"
    if any(later < earlier for earlier, later in zip(stamps, stamps[1:])):
        return "the time stamps of its events go backwards"
    return None


def pass_status(events, passes):
    """One dict for every planned pass and every pass seen in the events, in pass order.

    Keys: pass, zone, name, seconds, measured, planned, complete, reason, notes,
    start_qpc, end_qpc, qpc_hz, checkpoints_qpc. reason says in plain words why a
    pass has no window; it is None for a complete pass. notes holds remarks that
    do not take the window away.
    """
    order, by_pass, session = _collect(events)
    plan = {}
    for entry in passes or []:
        if isinstance(entry, dict) and isinstance(entry.get("pass"), int):
            plan[entry["pass"]] = entry
    numbers = sorted(set(plan) | set(order))
    out = []
    for number in numbers:
        planned = plan.get(number)
        seen = by_pass.get(number)
        row = {
            "pass": number,
            "zone": planned.get("zone") if planned else None,
            "name": (planned.get("name") or "") if planned else "",
            "seconds": planned.get("seconds") if planned else None,
            "measured": bool(planned.get("measured", True)) if planned else True,
            "planned": planned is not None,
            "complete": False,
            "reason": None,
            "notes": [],
            "start_qpc": seen["start_qpc"] if seen else None,
            "end_qpc": seen["end_qpc"] if seen else None,
            "qpc_hz": (seen["qpc_hz"] if seen else None) or session["qpc_hz"],
            "checkpoints_qpc": [seen["checkpoints"].get(name) if seen else None for name in CHECKPOINTS],
        }
        if seen is None:
            if session["error"]:
                row["reason"] = "the pass never started: the flight ended before it with the error '%s'" % session["error"]
            else:
                row["reason"] = "the pass never started: the event file has no event of it"
        elif seen["start_qpc"] is None:
            row["reason"] = "the flight of this pass never started (no phase/flight event)"
        elif seen["end_qpc"] is None:
            row["reason"] = "the flight of this pass started but did not finish (no finish/flyover event)"
        elif seen["end_qpc"] <= seen["start_qpc"]:
            row["reason"] = "the finish mark of this pass is not later than its start mark"
        elif not row["qpc_hz"]:
            row["reason"] = "the events of this pass carry no counter frequency (qpc_hz)"
        elif sequence_problem(seen["sequence"]):
            # The supervisor ends such a run (scenario_mismatch): what was flown is not the route's pass.
            row["reason"] = ("the events of this pass are not in the plugin's order: %s"
                             % sequence_problem(seen["sequence"]))
        else:
            row["complete"] = True
        if seen is not None and seen["error"] and not row["complete"]:
            row["reason"] += "; the plugin reported the error '%s'" % seen["error"]
        if seen is not None and seen["repeated"]:
            row["notes"].append("the event file holds this pass number more than once; the last one was used")
        if not row["planned"]:
            row["notes"].append("the pass is not in the run's plan, so its zone is not known and it is taken as measured")
        out.append(row)
    return out


def windows(events, passes):
    """One dict per pass that has both marks (phase/flight and finish/flyover):

    {"pass": n, "zone": z, "name": ..., "measured": bool, "start_qpc": ..., "end_qpc": ...,
     "qpc_hz": ..., "checkpoints_qpc": [quarter, half, three_quarters]}

    passes is the pass list of run.json. A pass that is not in it is taken as measured, with zone None.
    """
    out = []
    for row in pass_status(events, passes):
        if row["complete"]:
            out.append({key: row[key] for key in
                        ("pass", "zone", "name", "measured", "start_qpc", "end_qpc", "qpc_hz", "checkpoints_qpc")})
    return out


def weather_seen(events):
    """(held, hashes): whether the game kept the weather a pass started with, in every pass, by the weather_hash of
    the flight's events, and the different hashes in the order seen. The route sets one weather for the whole
    flight; a runner that lets the game change it draws another scene. (None, []) when the events do not tell."""
    start, compared, held, hashes = None, False, True, []
    for event in events:
        value = event.get("weather_hash")
        if event.get("event") == "phase" and event.get("name") == "flight":
            start = value if isinstance(value, int) and value else None
        elif event.get("event") not in ("checkpoint", "finish") or start is None or not (
                isinstance(value, int) and value):
            continue
        else:
            compared = True
            held = held and value == start
        if start is not None and value not in hashes:
            hashes.append(value)
    return (held, hashes) if compared else (None, [])


def session_marks(events):
    """Marks of the whole session: anchor_qpc, finished_qpc (finish/session), error (the plugin's error name), first_qpc, last_qpc, qpc_hz."""
    return _collect(events)[2]
