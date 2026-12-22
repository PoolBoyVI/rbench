# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""A runner's main save: the playthrough and the graphics settings that the Play button continues with.

    <data root>\play\<runner id>\data\7952987A\       what the runner reads and writes: saves\, settings.ini, storage\
    <data root>\play\<runner id>\backups\<stamp>\     backup.json and a copy of 7952987A\saves and settings.ini

One per runner, because the runners do not take the same settings and a faulty one must not reach another's save. The
folder belongs to no build and lies outside the library: updating or removing a build or the runner leaves it alone.
Benchmarks never read or write it. Whatever a main save starts from is copied, the original is only read.

A backup is made before each session (runone.play_once calls it once it holds the run lock) and before a restore. No
state is kept twice: one equal to the newest backup is not stored again, and an older backup of the same state gives way
to the new one. A folder without saves makes no backup, so that starts that went wrong do not push the good copies out.
"""
import json
import os
import re
import shutil

from . import hosts, lock, paths, runners, save, winutil

TITLE_ID = runners.TITLE_ID
SCHEMA = "rbench-play-backup-1"
RECORD = "backup.json"
SETTINGS = "settings.ini"
KEEP = 5                                # backups kept
KEEP_BYTES = 1024 * 1024 * 1024         # and together no more than this, but always KEEP_LEAST of them
KEEP_LEAST = 2
FOUND_LIMIT = 12
_STAMP = re.compile(r"^\d{8}T\d{6}Z(-\d+)?$")
_RUNNER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class PlaythroughError(Exception):
    """code: "not_found", "refused" or "invalid" (the API's error codes)."""

    def __init__(self, code, message):
        self.code = code
        Exception.__init__(self, message)


def folder_of(cfg, runner_id):
    if not isinstance(runner_id, str) or not _RUNNER.match(runner_id):
        raise PlaythroughError("invalid", "not a runner id: %r" % (runner_id,))
    return os.path.join(paths.play_dir(cfg), runner_id)


def data_dir(cfg, runner_id):
    return os.path.join(folder_of(cfg, runner_id), "data")


def _title(cfg, runner_id):
    return os.path.join(data_dir(cfg, runner_id), TITLE_ID)


def exists(cfg, runner_id):
    return os.path.isdir(data_dir(cfg, runner_id))


def _has_files(folder):
    return any(names for _base, _dirs, names in os.walk(folder))


def _bytes(folder):
    return sum(os.path.getsize(os.path.join(base, name)) for base, _dirs, names in os.walk(folder) for name in names)


def _newest(folder):
    """{"title", "utc"} of the newest save slot of a data folder, or None."""
    slots = save.list_slots(folder) if os.path.isdir(os.path.join(folder, TITLE_ID, "saves")) else []
    return {"title": slots[0]["title"], "utc": slots[0]["utc"]} if slots else None


# ---------------------------------------------------------------- what the window shows

def backups(cfg, runner_id):
    """The complete backups, newest first: [{"id", "utc", "bytes", "why", "newest", "tree_sha256"}]."""
    root = os.path.join(folder_of(cfg, runner_id), "backups")
    found = []
    for name in sorted(os.listdir(root), reverse=True) if os.path.isdir(root) else []:
        if not _STAMP.match(name):
            continue
        try:
            with open(os.path.join(root, name, RECORD), "r", encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("schema") == SCHEMA:
            found.append({"id": name, "utc": record.get("utc"), "bytes": record.get("bytes"),
                          "why": record.get("why"), "newest": record.get("newest"),
                          "tree_sha256": record.get("tree_sha256")})
    return found


def sources(cfg, runner_id):
    """Saves a main save can start from: {"runners": [ids of other runners that have one], "found": [{"path",
    "runner", "newest"}] of the game's data folders rbench can see (earlier Play once folders included), newest
    save first}."""
    root = paths.play_dir(cfg)
    others = [name for name in sorted(os.listdir(root)) if name != runner_id and _RUNNER.match(name)
              and _has_files(os.path.join(root, name, "data", TITLE_ID, "saves"))] if os.path.isdir(root) else []
    found = []
    for entry in save.find_data_folders(cfg):
        newest = _newest(entry["path"])
        if newest:
            found.append({"path": entry["path"], "runner": entry["runner"], "newest": newest})
    found.sort(key=lambda item: item["newest"]["utc"] or "", reverse=True)
    return {"runners": others, "found": found[:FOUND_LIMIT]}


def status(cfg, runner_id):
    there = exists(cfg, runner_id)
    return {"exists": there, "folder": folder_of(cfg, runner_id), "newest": _newest(data_dir(cfg, runner_id)) if there
            else None, "backups": backups(cfg, runner_id), "sources": None if there else sources(cfg, runner_id)}


# ---------------------------------------------------------------- changes

class _Held:
    """The run lock for as long as a main save is changed, so that no run and no play is using it."""

    def __init__(self, cfg, runner_id):
        self.lock = lock.RunLock(cfg["work_dir"])
        self.info = {"runner": runner_id, "play": "save"}

    def __enter__(self):
        try:
            self.lock.acquire(self.info)
        except lock.LockHeld as error:
            raise PlaythroughError("refused", "a run or a play is live: %s" % error)

    def __exit__(self, *_error):
        self.lock.release()


def begin(cfg, runner_id, start):
    """Make the runner's main save. start: "new" (a new game), {"runner": id} (the saves of another runner's main
    save, without its settings) or {"folder": a data folder} (its saves and settings). Never replaces one."""
    folder, target = folder_of(cfg, runner_id), data_dir(cfg, runner_id)
    if start == "new":
        source, whole = None, False
    elif isinstance(start, dict) and isinstance(start.get("runner"), str):
        source, whole = _title(cfg, start["runner"]), False
    elif isinstance(start, dict) and isinstance(start.get("folder"), str) and start["folder"]:
        source, whole = os.path.join(os.path.abspath(start["folder"]), TITLE_ID), True
    else:
        raise PlaythroughError("invalid", "start must be new, {runner: id} or {folder: a data folder}")
    if source is not None and not _has_files(os.path.join(source, "saves")):
        raise PlaythroughError("not_found", "no game save is in %s" % source)
    with _Held(cfg, runner_id):
        if os.path.lexists(target):
            raise PlaythroughError("refused", "this runner has a main save already; it is not replaced")
        fresh = os.path.join(folder, "new")
        try:
            save._remove_tree(fresh)                        # left by a copy that was cut short
            os.makedirs(fresh)
            if source is not None:
                into = os.path.join(fresh, TITLE_ID)
                save._copy_tree(source if whole else os.path.join(source, "saves"),
                                into if whole else os.path.join(into, "saves"))
            os.rename(fresh, target)
        except OSError as error:
            raise PlaythroughError("refused", "the main save could not be made: %s" % error)
    return target


def _copy_state(title, into):
    """Copy what a backup holds: saves\\ and settings.ini."""
    save._copy_tree(os.path.join(title, "saves"), os.path.join(into, "saves"))
    if os.path.isfile(os.path.join(title, SETTINGS)):
        shutil.copyfile(os.path.join(title, SETTINGS), os.path.join(into, SETTINGS))


def _put_back(title):
    """Finish what a restore that was cut short between its two renames left: saves\\ goes back to its place."""
    aside = os.path.join(title, "saves.old")
    if os.path.isdir(aside) and not os.path.isdir(os.path.join(title, "saves")):
        os.rename(aside, os.path.join(title, "saves"))


def backup(cfg, runner_id, why="play"):
    """Copy the main save's saves and settings into a new backup and drop the oldest beyond the limits. The caller
    holds the run lock. Returns the backup's id, or None when there is nothing new to keep. Raises OSError."""
    title = _title(cfg, runner_id)
    if not os.path.isdir(title):
        return None
    _put_back(title)
    if not _has_files(os.path.join(title, "saves")):
        return None
    root = os.path.join(folder_of(cfg, runner_id), "backups")
    part = os.path.join(root, "part")
    save._remove_tree(part)
    _copy_state(title, os.path.join(part, TITLE_ID))
    digest = hosts.tree_sha256(part)
    kept = backups(cfg, runner_id)
    if kept and kept[0]["tree_sha256"] == digest:
        save._remove_tree(part)
        return None
    record = {"schema": SCHEMA, "utc": winutil.utc_iso(), "why": why, "bytes": _bytes(part), "tree_sha256": digest,
              "newest": _newest(part)}
    with open(os.path.join(part, RECORD), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=1)
    # The names sort in the order the backups were made, also within one second and after the clock was set back.
    name = winutil.utc_stamp()
    if kept and kept[0]["id"][:16] >= name:
        base, _dash, number = kept[0]["id"].partition("-")
        name = "%s-%03d" % (base, int(number or 1) + 1)
    save._remove_tree(os.path.join(root, name))             # a folder of that name without a record: never finished
    os.rename(part, os.path.join(root, name))
    # After a restore the save is what an older backup holds: that one goes now that the new one is complete, so that
    # the state is the newest again and does not take two of the places.
    for item in kept:
        if item["tree_sha256"] == digest:
            save._remove_tree(os.path.join(root, item["id"]))
    kept = backups(cfg, runner_id)
    while len(kept) > KEEP or (len(kept) > KEEP_LEAST and sum(item["bytes"] or 0 for item in kept) > KEEP_BYTES):
        save._remove_tree(os.path.join(root, kept.pop()["id"]))
    return name


def restore(cfg, runner_id, backup_id):
    """Put a backup's saves and settings back; what is there now becomes a backup first. Returns status()."""
    if not isinstance(backup_id, str) or not _STAMP.match(backup_id):
        raise PlaythroughError("invalid", "not a backup id: %r" % (backup_id,))
    source = os.path.join(folder_of(cfg, runner_id), "backups", backup_id)
    record = next((item for item in backups(cfg, runner_id) if item["id"] == backup_id), None)
    if record is None:
        raise PlaythroughError("not_found", "there is no backup %s" % backup_id)
    title = _title(cfg, runner_id)
    with _Held(cfg, runner_id):
        try:
            os.makedirs(title, exist_ok=True)
            _put_back(title)
            fresh, aside, place = (os.path.join(title, name) for name in ("saves.new", "saves.old", "saves"))
            save._remove_tree(fresh)
            # Copied before the backup below, which may drop the oldest one: this one.
            save._copy_tree(os.path.join(source, TITLE_ID, "saves"), fresh)
            settings = os.path.join(source, TITLE_ID, SETTINGS)
            text = None
            if os.path.isfile(settings):
                with open(settings, "rb") as handle:
                    text = handle.read()
            backup(cfg, runner_id, "restore")
            save._remove_tree(aside)
            if os.path.isdir(place):
                os.rename(place, aside)
            try:
                os.rename(fresh, place)
            except OSError:
                _put_back(title)
                raise
            if text is not None:
                with open(os.path.join(title, SETTINGS), "wb") as handle:
                    handle.write(text)
            save._remove_tree(aside)
        except OSError as error:
            raise PlaythroughError("refused", "the backup could not be put back: %s" % error)
    return status(cfg, runner_id)


def before_session(cfg, runner_id, log):
    """What runone.play_once does before the game starts on a main save, with the run lock held: a backup, and a
    fresh runner.log (the last session's becomes runner.previous.log). Raises OSError: no backup, no start."""
    name = backup(cfg, runner_id)
    log("main save: %s" % ("backed up as %s" % name if name else "nothing new to back up"))
    folder = folder_of(cfg, runner_id)
    if os.path.isfile(os.path.join(folder, "runner.log")):
        os.replace(os.path.join(folder, "runner.log"), os.path.join(folder, "runner.previous.log"))
