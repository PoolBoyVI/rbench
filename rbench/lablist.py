# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The builds the PortWatch Lab is testing now, for the Lab testing screen.

The Lab (a community tracker of players' test reports) publishes its figures as one file, LIST_URL, which its own
pages read as well. rbench reads that file when the user opens the screen or presses Refresh, and at no other time;
nothing is sent. The answer is kept in memory for FRESH_S, and Refresh asks again only after AGAIN_S (the site renews
the file every few minutes, so asking more often would only cost it traffic).

rbench has no list of runners of its own: every name on the screen comes from this file, at the moment it is read.
The file is other people's text. read() takes from it only what it knows, checks every value's type and range, cleans
the text and accepts a repository only when github.parse_url does, so that a wrong or hostile entry is left out or
shown as plain text and never becomes an address to open or to download from.

A failure is an answer, not an exception: builds() then gives the last list it read, if any, with "problem".
"""
import datetime
import json
import math
import re
import threading
import time
import unicodedata
import urllib.parse

from . import fetch, github, lab

HOST = "portwatch-vi.xyz"
SITE_URL = "https://%s/lab/" % HOST
LIST_URL = "https://%s/data/community.json" % HOST
MAX_BYTES = 8 << 20
TIMEOUT_S = 20.0
FRESH_S = 15 * 60
AGAIN_S = 60
MAX_BUILDS = 500
NAME_CHARS = 60
ADDRESS_CHARS = 200

BUILD_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
# How far testers get with a build, in the Lab's order. The last two are builds a benchmark can measure.
REACHED = ("groundwork", "loads", "boots", "menu", "world", "playable", "complete")
PLAYABLE = ("playable", "complete")
# A build stands on the site's main list with this many testers in one ray-tracing mode and every part of its score
# measured (the Lab's own rule); until then the Lab asks for more testers.
TESTERS_WANTED = 25
SCORE_PARTS = {"perf": ("fps",), "render": ("render",), "memory": ("vramGb", "ramGb")}
VENDORS = {"nvidia": "NVIDIA", "amd": "AMD", "intel": "Intel"}

_lock = threading.Lock()
_known = {"at": None, "answer": None}


def forget():
    """Drop the list that is kept (tests)."""
    with _lock:
        _known.update(at=None, answer=None)


# ---------------------------------------------------------------- reading other people's text

def _dict(value):
    return value if isinstance(value, dict) else {}


def _number(value, low=0.0, high=1e6):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value if low <= value <= high else None


def _count(value):
    found = _number(value)
    return int(found) if found is not None else 0


def _text(value, limit):
    """One line of plain text: control, format (among them the marks that turn the writing direction) and
    unassigned characters taken out, white space made single spaces, at most limit characters. "" for no text."""
    if not isinstance(value, str):
        return ""
    kept = "".join(" " if char.isspace() else char for char in value[:limit * 4]
                   if char.isspace() or unicodedata.category(char)[0] != "C")
    return " ".join(kept.split())[:limit].strip()


def _repo(value):
    """(the repository as github.parse_repo writes it or None, the address as text or None). The list writes GitHub's
    as owner/name and others with their host. Whether rbench can ask that host is not known here: nothing is asked
    of it before the user does."""
    address = _text(value, ADDRESS_CHARS)
    if not address:
        return None, None
    try:
        return github.parse_repo(address), address
    except ValueError:
        return None, address


def _reached(value):
    return value if value in REACHED else None


def _mode_wanted(entry, mode):
    """How many more testers or reports one ray-tracing mode needs before the Lab counts it."""
    found = _dict(_dict(entry.get("modes")).get(mode))
    if not isinstance(found.get("lab"), dict) and entry.get("rt") == mode:
        found = dict(entry, **found)          # an older file gives the shown mode at the top only
    missing = [TESTERS_WANTED - _count(found.get("testers"))]
    if _dict(found.get("lab")).get("playable") is True:
        figures, need = _dict(found.get("gta")), _dict(found.get("need"))
        for part, names in SCORE_PARTS.items():
            if need.get(part) != 0 and all(_number(figures.get(name)) is None for name in names):
                missing.append(_count(need.get(part)) or 1)
    return max(0, *missing)


def _on_cards_of(entry, vendor):
    """What testers with this PC's kind of graphics card report, or None."""
    name = VENDORS.get(vendor)
    row = _dict(_dict(entry.get("byVendor")).get(name)) if name else {}
    reports = _count(row.get("reports"))
    if not reports:
        return None
    part = _dict(_dict(entry.get("filters")).get(name))
    return {"vendor": name, "reports": reports, "fps": _number(row.get("fps"), 0, 2000),
            "reached": _reached(_dict(part.get("lab")).get("reached"))}


def _build(identifier, entry, vendor):
    name = _text(entry.get("name"), NAME_CHARS)
    if not name or not isinstance(identifier, str) or not BUILD_ID.match(identifier):
        return None
    scored = _dict(entry.get("lab"))
    reached = _reached(scored.get("reached"))
    repo, address = _repo(entry.get("repo"))
    systems = _dict(entry.get("byOs"))
    return {
        "id": identifier, "name": name, "repo": repo, "address": address,
        "page": "%s#report/%s" % (SITE_URL, urllib.parse.quote(identifier, safe="")),
        "score": _number(scored.get("score"), 0, 100), "reached": reached, "playable": reached in PLAYABLE,
        "fps": _number(_dict(entry.get("gta")).get("fps"), 0, 2000),
        "testers": _count(entry.get("testers")), "reports": _count(entry.get("reports")),
        "wanted": min(_mode_wanted(entry, mode) for mode in ("on", "off")),
        "crashes_per_hour": _number(entry.get("crashesPerHour"), 0, 10000),
        "under_review": entry.get("burst") is True,
        "windows_reports": _count(_dict(systems.get("Windows")).get("reports")),
        "yours": _on_cards_of(entry, vendor),
    }


def _utc(value):
    """The time as rbench writes times (2026-01-31T12:00:00Z), or None."""
    if not isinstance(value, str):
        return None
    try:
        found = datetime.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        if found.tzinfo is None:
            return None
        return found.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError):
        return None


def read(data, vendor=None):
    """{"updated_utc", "builds"} of the Lab's file: the builds open for testing, best score first. vendor: this PC's
    kind of graphics card ("nvidia", "amd", "intel"), whose testers' figures are given apart. ValueError when the
    file is not of the known form; a single entry that is not is left out."""
    entries = data.get("builds") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        raise ValueError("it holds no list of builds")
    found = []
    for identifier, entry in entries.items():
        if isinstance(entry, dict) and entry.get("status") == "testing":
            build = _build(identifier, entry, vendor)
            if build is not None:
                found.append(build)
    found.sort(key=lambda build: (-(build["score"] or 0), -build["testers"], build["name"].casefold(), build["id"]))
    return {"updated_utc": _utc(data.get("updated")), "builds": found[:MAX_BUILDS]}


# ---------------------------------------------------------------- asking the site

def _fetch(url, hosts):
    parts = urllib.parse.urlsplit(url)
    if hosts is None:
        loopback = parts.scheme == "http" and parts.hostname in fetch.LOOPBACK       # a test's own server
        hosts = ("%s:%d" % (parts.hostname, parts.port or 80),) if loopback else (HOST,)
    body = fetch.get_bytes(url, hosts, MAX_BYTES, headers={"Accept": "application/json"}, timeout=TIMEOUT_S)
    return json.loads(body.decode("utf-8-sig"))


def _answer(found, problem=None, kept_s=None):
    return dict({"site": SITE_URL, "source": LIST_URL, "title": lab.TITLE, "problem": problem, "fake": False,
                 "kept_s": kept_s}, **found)


def builds(vendor=None, refresh=False, ask=True, url=LIST_URL, hosts=None):
    """The Lab screen's answer: {"site", "source", "title", "fetched_utc", "updated_utc", "builds", "problem",
    "kept_s", "fake"}. The list is asked for when none is kept, when the kept one is older than FRESH_S, or with
    refresh when it is older than AGAIN_S; ask=False (a run is live) never asks. kept_s: how many seconds ago
    the list was read, when the kept one was given, else None. problem: why the list is missing or old, as a plain
    sentence, else None."""
    with _lock:
        known, at = _known["answer"], _known["at"]
        age = None if at is None else time.monotonic() - at
        if known is not None and known["vendor"] == vendor and (
                age < (AGAIN_S if refresh else FRESH_S) or not ask):
            return _answer(known["found"], kept_s=int(age))
        old = known["found"] if known is not None else {"fetched_utc": None, "updated_utc": None, "builds": []}
        if not ask:
            return _answer(old, "the list is not asked for while a benchmark or a recording runs")
        try:
            found = read(_fetch(url, hosts), vendor)
        except fetch.FetchError as error:
            return _answer(old, "the Lab's list could not be read: %s" % error)
        except (ValueError, RecursionError) as error:
            return _answer(old, "the Lab's list has a form this rbench does not know (%s)" % error)
        found["fetched_utc"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _known.update(at=time.monotonic(), answer={"vendor": vendor, "found": found})
        return _answer(found)


# ---------------------------------------------------------------- fake mode

def fake_builds(vendor=None):
    """A constructed list for fake mode: nothing is asked for."""
    def entry(name, repo, score, reached, testers, fps=None, need=None, **more):
        playable = reached in PLAYABLE
        figures = {"fps": fps, "render": 0.9, "vramGb": 9, "ramGb": 12} if playable else {}
        mode = {"testers": testers, "gta": figures, "need": need or {"perf": 0, "render": 0, "memory": 0},
                "lab": {"score": score, "reached": reached, "playable": playable}}
        cards = {"NVIDIA": {"reports": testers, "fps": fps}} if fps else {}
        return dict({"name": name, "repo": repo, "status": "testing", "rt": "on", "reports": testers + 3,
                     "modes": {"on": mode}, "byVendor": cards,
                     "byOs": {"Windows": {"reports": testers}}}, **dict(mode, **more))

    data = {"updated": "2026-02-01T09:00:00Z", "builds": {
        "alder": entry("Alder", "example/alder", 91.5, "playable", 140, 31.2, crashesPerHour=0.3),
        "birch": entry("Birch", "example/birch", 84.0, "playable", 18, 27.5),
        "cedar": entry("Cedar", "rad:zconstructed@example.org", 71.0, "playable", 40, 24.0, burst=True),
        "spruce": entry("Spruce", "example/spruce", 12.0, "menu", 6),
        "willow": entry("Willow", None, 0, "groundwork", 2),
    }}
    found = dict(read(data, vendor), fetched_utc=data["updated"])
    return dict(_answer(found), fake=True)
