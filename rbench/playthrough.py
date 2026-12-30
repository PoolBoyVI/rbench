# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The saves the Play button continues with: one main save for all runners, and a runner's own save beside it.

    <data root>\play\_shared\main.json               which of the folders below is the main save now
    <data root>\play\_shared\<stamp>\data\7952987A\  a main save: what the game keeps, saves\ and storage\
    <data root>\play\<runner id>\data\7952987A\      the runner's own files (settings.ini, controls.ini, temp\, ...)
                                                     and, when it has one, its own save
    <data root>\play\<runner id>\last.json           whether this runner last played the main save or its own
    beside each data\:  session.json                 who played the save last, and the backup from before a session that
                                                     did harm (trouble)
                        backups\<stamp>\             backup.json, a copy of what the game keeps and, for a runner's own
                                                     save, of its settings.ini

What is the game's and what is the runner's: the game keeps its saves in saves\ and its other files in storage\, in
the same form under every runner of the family, and the two belong together. Everything else in a data folder is the
runner's: other runners do not take its settings, and may not even start with them. So a save is only ever copied
without them, and there is one set of settings for each runner, whichever save it plays.

The runner plays on the main save where it lies, so that nothing has to be brought back after it. For that time its
own files are moved beside the save, and back afterwards (_settle). session.json names their owner before the first is
moved. When rbench or the PC died in between, whatever touches a save next puts them back first; files that no record
names the owner of are kept apart, and no runner gets them.

Another save never overwrites the main save: it gets a folder of its own and main.json names that one. The one before
stays whole, with its backups, as an "earlier main save" that can be chosen again and is never removed by rbench. What
a save starts from is copied, the original is only read. All of it belongs to no build and lies outside the library:
updating or removing a runner leaves it alone. Benchmarks never read or write it.

A backup is made before each session (runone.play_once calls before_session once it holds the run lock) and before a
restore. No state is kept twice: one equal to the newest backup is not stored again, and an older backup of the same
state gives way to the new one. The saves (and settings.ini) make the state; storage\ goes along with it. A folder
without saves makes no backup, so that starts that went wrong do not push the good copies out.
"""
import contextlib
import json
import os
import re
import shutil

from . import fileio, hosts, lock, paths, runners, save, savefinder, winutil

TITLE_ID = runners.TITLE_ID
SCHEMA = "rbench-play-backup-1"
RECORD = "backup.json"
SETTINGS = "settings.ini"
MAIN = "_shared"                        # the main save, wherever a runner's id stands for its own: no id looks like it
POINTER = "main.json"
SESSION = "session.json"
CHOICE = "last.json"
GAMES = ("storage", "saves")            # what the game keeps, in the order it is put in place: a save is there last
KEEP = 5                                # backups kept of a runner's own save
KEEP_MAIN = 15                          # and of a main save: as many for each of three runners that take turns
KEEP_BYTES = 1024 * 1024 * 1024         # KEEP of them together no more than this, but always KEEP_LEAST
KEEP_LEAST = 2
STORAGE_BYTES = 100 * 1024 * 1024       # a larger storage\ is in no backup: it would leave room for only a few
FOUND_LIMIT = 24
_STAMP = re.compile(r"^\d{8}T\d{6}Z(-\d+)?$")
_RUNNER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class PlaythroughError(Exception):
    """code: "not_found", "refused" or "invalid" (the API's error codes)."""

    def __init__(self, code, message):
        self.code = code
        Exception.__init__(self, message)


# ---------------------------------------------------------------- where the saves lie

def main_id(cfg):
    """The folder name of the main save, or None when there is none."""
    root = os.path.join(paths.play_dir(cfg), MAIN)
    name = _read_json(os.path.join(root, POINTER)).get("save")
    if isinstance(name, str) and _STAMP.match(name) and os.path.isdir(os.path.join(root, name, "data")):
        return name
    return None


def folder_of(cfg, who):
    """The folder of the main save (who: MAIN) or of a runner (who: its id)."""
    if who == MAIN:
        name = main_id(cfg)
        if name is None:
            raise PlaythroughError("not_found", "there is no main save yet: choose what it starts from")
        return os.path.join(paths.play_dir(cfg), MAIN, name)
    if not isinstance(who, str) or not _RUNNER.match(who):
        raise PlaythroughError("invalid", "not a runner id: %r" % (who,))
    return os.path.join(paths.play_dir(cfg), who)


def data_dir(cfg, who):
    return os.path.join(folder_of(cfg, who), "data")


def _title(cfg, who):
    return os.path.join(data_dir(cfg, who), TITLE_ID)


def exists(cfg, who):
    """Whether there is a main save (MAIN), or a runner has a save of its own: files, the backups of files that were
    lost, or a game that has only begun (SESSION). Its folder alone can hold no more than its settings."""
    if who == MAIN:
        return main_id(cfg) is not None
    folder, title = folder_of(cfg, who), _title(cfg, who)
    return os.path.isdir(os.path.dirname(title)) and (
        any(_has_files(os.path.join(title, name)) for name in ("saves", "saves.old"))
        or bool(_backups_in(folder)) or os.path.isfile(os.path.join(folder, SESSION)))


def _mains(cfg):
    """The folders of the main save and of the earlier ones, newest first."""
    root = os.path.join(paths.play_dir(cfg), MAIN)
    return [os.path.join(root, name) for name in reversed(_names(root)) if _STAMP.match(name)]


def _names(folder):
    return sorted(os.listdir(folder)) if os.path.isdir(folder) else []


def _has_files(folder):
    return any(names for _base, _dirs, names in os.walk(folder))


def _bytes(folder):
    return sum(os.path.getsize(os.path.join(base, name)) for base, _dirs, names in os.walk(folder) for name in names)


def _newest(folder):
    """{"title", "utc"} of the newest save slot of a data folder, or None."""
    slots = save.list_slots(folder) if os.path.isdir(os.path.join(folder, TITLE_ID, "saves")) else []
    return {"title": slots[0]["title"], "utc": slots[0]["utc"]} if slots else None


def _read_json(path):
    """What a record of this module says, {} when there is none or it is no record. OSError when Windows does not give
    it out now: that is not taken for "no record"."""
    def read():
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)

    try:
        record = save._retry_busy(read)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _write_json(path, record):
    """Write a record in one step: after a power cut it is the old one or the new one."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".part", "w", encoding="utf-8", newline="\n") as handle:
        json.dump(record, handle, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    fileio.replace(path + ".part", path)


def _session(folder):
    """{"runner": who played the save last, "utc": when, "backup": the backup trouble() compares with, "by": the runner
    whose session began with that one, "settings": whose own files lie beside the save now}; what is not known is not
    there or None."""
    return _read_json(os.path.join(folder, SESSION))


def _note(folder, **fields):
    _write_json(os.path.join(folder, SESSION), dict(_session(folder), **fields))


def _unused(root):
    """A name for a new folder in root; names sort in the order they were given out."""
    stamp = name = winutil.utc_stamp()
    number = 1
    while os.path.lexists(os.path.join(root, name)):
        number += 1
        name = "%s-%03d" % (stamp, number)
    return name


# ---------------------------------------------------------------- the runner's own files

def _others(data):
    """What a data folder holds beside the game's own files, as paths below it: the runner's."""
    game = [name + end for name in GAMES for end in ("", ".new", ".old")]       # the last two: of a restore
    return [name for name in _names(data) if name.upper() != TITLE_ID] + [
        os.path.join(TITLE_ID, name) for name in _names(os.path.join(data, TITLE_ID)) if name.lower() not in game]


def _move_others(data, target):
    """Move a runner's own files from one data folder to another. Each is in one of the two at any moment."""
    for name in _others(data):
        place = os.path.join(target, name)
        os.makedirs(os.path.dirname(place), exist_ok=True)
        save._remove_tree(place)                            # a folder of that name; a file is replaced
        save._retry_busy(os.replace, os.path.join(data, name), place)


def _settle(cfg, log=lambda text: None):
    """Every runner's own files back into its own folder. They lie beside a main save during a session, and after it
    only when it was cut off. Files whose owner no record names go to apart\\ in the save's folder, for no runner.
    Raises OSError."""
    for folder in _mains(cfg):
        data = os.path.join(folder, "data")
        if not _others(data):
            continue
        owner = _session(folder).get("settings")
        if isinstance(owner, str) and _RUNNER.match(owner):
            target = data_dir(cfg, owner)
        else:
            target = os.path.join(folder, "apart", _unused(os.path.join(folder, "apart")))
            log("settings beside your main save belong to no runner that rbench knows; they are in %s now" % target)
        _move_others(data, target)
        _note(folder, settings=None)


def settings_file(cfg, runner_id):
    """Where a runner's settings.ini is: in its own folder, or beside the main save while the runner plays it."""
    for data in [os.path.join(folder, "data") for folder in _mains(cfg)
                 if _session(folder).get("settings") == runner_id] + [data_dir(cfg, runner_id)]:
        path = os.path.join(data, TITLE_ID, SETTINGS)
        if os.path.isfile(path):
            break
    return path


# ---------------------------------------------------------------- what the window shows

def _backups_in(folder):
    root = os.path.join(folder, "backups")
    found = []
    for name in reversed(_names(root)):
        try:
            record = _read_json(os.path.join(root, name, RECORD)) if _STAMP.match(name) else {}
        except OSError:
            continue
        if record.get("schema") == SCHEMA:
            found.append(dict({key: record.get(key) for key in ("utc", "bytes", "why", "runner", "newest", "damaged",
                                                                "tree_sha256")}, id=name))
    return found


def backups(cfg, who):
    """The complete backups, newest first: [{"id", "utc", "bytes", "why", "runner" (who had played last), "newest",
    "damaged" (a part that a session had made unreadable), "tree_sha256"}]."""
    return _backups_in(folder_of(cfg, who))


def sources(cfg, runner_id, look=True):
    """Saves that a save can start from: {"runners": [{"runner", "newest"}] of the other runners with a save of their
    own, "earlier": [{"id", "runner", "newest"}] of the earlier main saves, "found": [{"path", "where", "runner",
    "newest", "copy"}] of the data folders on this PC (savefinder.folders), "looking": whether more may be found in a
    moment}. The newest save comes first; in found those come last that are no choice to offer first: what a Play once
    made of another save (copy), a game that has only just begun, and what lies in a folder of backups. look: False
    leaves found empty, for a question about other things."""
    def by_time(item):
        return (item["newest"] or {}).get("utc") or ""

    own = [{"runner": name, "newest": _newest(data_dir(cfg, name))} for name in _names(paths.play_dir(cfg))
           if name != runner_id and _RUNNER.match(name) and _has_files(os.path.join(_title(cfg, name), "saves"))]
    now, earlier, found = main_id(cfg), [], []
    for folder in _mains(cfg):
        newest = _newest(os.path.join(folder, "data"))
        if os.path.basename(folder) != now and (newest or _backups_in(folder)):
            earlier.append({"id": os.path.basename(folder), "runner": _session(folder).get("runner"),
                            "newest": newest})
    for entry in savefinder.folders(cfg) if look else []:
        slots = entry["slots"]
        if slots:
            copy = entry.get("play_start") in ("benchmark", "folder")
            backup = entry["source"] == savefinder.FOUND and "backup" in entry["path"].lower()
            late = copy or backup or all(slot["warning"] or slot["problems"] for slot in slots)
            found.append((not late, {"path": entry["path"], "where": entry["where"], "runner": entry["runner"],
                                     "copy": copy, "newest": {"title": slots[0]["title"], "utc": slots[0]["utc"]}}))
    found.sort(key=lambda item: (item[0], by_time(item[1])), reverse=True)
    return {"runners": sorted(own, key=by_time, reverse=True), "earlier": sorted(earlier, key=by_time, reverse=True),
            "found": [item for _good, item in found[:FOUND_LIMIT]], "looking": look and savefinder.looking()}


def trouble(cfg, who):
    """What a session left worse than it found it: {"runner": whose session, "backup": the one to go back to, "utc":
    when that was made, "lost" and "damaged": [{"title", "utc", "slot"}]}, or None. slot is false for a part of the save
    that is no save slot. A slot the player deleted in the game is lost too: rbench cannot tell."""
    folder = folder_of(cfg, who)
    session = _session(folder)
    record = next((item for item in _backups_in(folder) if item["id"] == session.get("backup")), None)
    if record is None:
        return None
    titles = [os.path.join(data, TITLE_ID) for data in (os.path.join(folder, "backups", record["id"]),
                                                        os.path.join(folder, "data"))]
    was, now = ({os.path.relpath(path, title).lower(): save.check_container(path)
                 for path in save.containers_in(title)} for title in titles)
    found = {"lost": [], "damaged": []}
    for path, info in was.items():
        if info["problems"] or path in now and not now[path]["problems"]:
            continue
        found["damaged" if path in now else "lost"].append(
            {"title": info["title"], "utc": info["utc"], "slot": bool(save.SLOT.match(info["name"]))})
    if [_has_files(os.path.join(title, "storage")) for title in titles] == [True, False]:
        found["lost"].append({"title": None, "utc": None, "slot": False})
    if not found["lost"] and not found["damaged"]:
        return None
    return dict(found, runner=session.get("by"), backup=record["id"], utc=record["utc"])


def _damage(cfg, who):
    """trouble() when a part cannot be read, else None. No player does that, so it is not over with the next session:
    until the part is whole or gone the comparison is with the same backup, which stays."""
    found = trouble(cfg, who)
    return found if found and found["damaged"] else None


def _described(cfg, who):
    folder = folder_of(cfg, who)
    live = lock.lock_state(lock.lock_path(cfg["work_dir"]))[0] == "live"        # the game may just be writing
    return {"id": os.path.basename(folder), "folder": folder, "newest": _newest(os.path.join(folder, "data")),
            "runner": who if who != MAIN else _session(folder).get("runner"), "backups": _backups_in(folder),
            "trouble": None if live else trouble(cfg, who)}


def status(cfg, runner_id, look=True):
    """What the Play menu of a runner offers: {"main": the main save or None, "own": the runner's own save or None,
    "choice": the one to go on with ("main", "own" or None), "sources"}. The choice is the main save, except when the
    user last chose the runner's own. To go on with it while there was no main save was no choice. look: whether to look
    for saves on this PC, which can take a moment (sources)."""
    main, own = exists(cfg, MAIN), exists(cfg, runner_id)
    last = _read_json(os.path.join(folder_of(cfg, runner_id), CHOICE))
    chosen = own and (not main or last.get("save") == "own" and last.get("chosen") is True)
    return {"main": _described(cfg, MAIN) if main else None, "own": _described(cfg, runner_id) if own else None,
            "choice": "own" if chosen else "main" if main else None, "sources": sources(cfg, runner_id, look)}


# ---------------------------------------------------------------- changes

class _Held:
    """The run lock for as long as a save is changed, so that no run and no play is using it, with every runner's own
    files back in its folder."""

    def __init__(self, cfg, who):
        self.cfg = cfg
        self.lock = lock.RunLock(cfg["work_dir"])
        self.info = {"runner": who if who != MAIN else None, "play": "put"}

    def __enter__(self):
        try:
            self.lock.acquire(self.info)
        except lock.LockHeld as error:
            raise PlaythroughError("refused", lock.words(error.info))
        try:
            _settle(self.cfg)
        except OSError as error:
            self.lock.release()
            raise PlaythroughError("refused", "the settings of the last session could not be put back: %s" % error)

    def __exit__(self, *_error):
        self.lock.release()


def _source(cfg, start):
    """(the 7952987A folder a save starts from, the runner that played it last) of begin()'s start; (None, None) for a
    new game."""
    if start == "new":
        return None, None
    kind, value = next(iter(start.items())) if isinstance(start, dict) and len(start) == 1 else (None, None)
    if kind == "folder" and isinstance(value, str) and value:
        folder = os.path.abspath(value)
        return os.path.join(folder, TITLE_ID), save._runner_of(cfg, folder)[0]
    if kind == "main" and value is True:
        folder = folder_of(cfg, MAIN)
    elif kind == "earlier" and isinstance(value, str) and _STAMP.match(value):
        folder = os.path.join(paths.play_dir(cfg), MAIN, value)
    elif kind == "runner":
        folder = folder_of(cfg, value)
    else:
        raise PlaythroughError("invalid", "start must be new, {main: true}, {runner: id}, {earlier: id} or {folder: a "
                                          "data folder}")
    title = os.path.join(folder, "data", TITLE_ID)
    _put_back(title)
    return title, value if kind == "runner" else _session(folder).get("runner")


@contextlib.contextmanager
def _unfinished(folder):
    """An empty folder for a copy that is moved from there once it is complete. Nothing stays in it: not of this copy
    when it fails (the disk may be full), and not of one that was cut short before."""
    save._remove_tree(folder)
    os.makedirs(folder)
    try:
        yield folder
    finally:
        with contextlib.suppress(OSError):
            save._remove_tree(folder)


def begin(cfg, who, start):
    """Make a save to play on and return its data folder. who: MAIN, the main save, whose place is taken when there is
    one: that one is then an earlier main save; or a runner's id: a save of its own, which is never replaced. start:
    "new" (a new game), {"main": True}, {"runner": id} (that runner's own save), {"earlier": id} or {"folder": a data
    folder}. An earlier main save becomes the main save again as it is; everything else is copied, without the
    settings of the runner that played it."""
    root = os.path.join(paths.play_dir(cfg), MAIN) if who == MAIN else folder_of(cfg, who)
    with _Held(cfg, who):
        if who != MAIN and exists(cfg, who):
            raise PlaythroughError("refused", "this runner has a save of its own already; it is not replaced")
        try:
            source, player = _source(cfg, start)
            if who == MAIN and "earlier" in start and os.path.isdir(os.path.join(root, start["earlier"])):
                os.makedirs(source, exist_ok=True)          # its files may be gone, and its backups still there
                _write_json(os.path.join(root, POINTER), {"save": start["earlier"]})
                return data_dir(cfg, MAIN)
            with _unfinished(os.path.join(root, "new")) as fresh:
                if source is not None and not _has_files(os.path.join(source, "saves")):
                    raise PlaythroughError("not_found", "no game save is in %s" % source)
                title = os.path.join(fresh, "data", TITLE_ID)
                os.makedirs(title)
                for name in GAMES:
                    if source is not None and os.path.isdir(os.path.join(source, name)):
                        save._copy_tree(os.path.join(source, name), os.path.join(title, name))
                if who == MAIN:
                    _note(fresh, runner=player)
                    name = _unused(root)
                    save._retry_busy(os.rename, fresh, os.path.join(root, name))
                    _write_json(os.path.join(root, POINTER), {"save": name})
                else:
                    place = _title(cfg, who)
                    os.makedirs(place, exist_ok=True)       # the runner's settings may be there already
                    for name in GAMES:                      # and what a game left that was never saved: that goes
                        save._remove_tree(os.path.join(place, name))
                        if os.path.isdir(os.path.join(title, name)):
                            save._retry_busy(os.rename, os.path.join(title, name), os.path.join(place, name))
                    _note(root, runner=who)
                    _write_json(os.path.join(root, CHOICE), {"save": "own", "chosen": True})
        except OSError as error:
            raise PlaythroughError("refused", "the save could not be made: %s" % error)
        return data_dir(cfg, who)


def _put_back(title):
    """Undo a restore that was cut short while it changed places: it does storage\\ first, and is done when saves.new
    has become saves\\."""
    storage, saves = (os.path.join(title, name) for name in GAMES)
    for place, cut in ((storage, os.path.isdir(saves + ".new")), (saves, not os.path.isdir(saves))):
        if cut and os.path.isdir(place + ".old"):
            save._remove_tree(place)
            save._retry_busy(os.rename, place + ".old", place)


def backup(cfg, who, why="play"):
    """Copy a save into a new backup and drop the oldest beyond the limits. The caller holds the run lock. Returns the
    backup's id, or None when there is nothing new to keep. Raises OSError."""
    title = _title(cfg, who)
    if not os.path.isdir(title):
        return None
    _put_back(title)
    if not _has_files(os.path.join(title, "saves")):
        return None
    folder = folder_of(cfg, who)
    root = os.path.join(folder, "backups")
    kept = _backups_in(folder)
    with _unfinished(os.path.join(root, "part")) as part:
        into = os.path.join(part, TITLE_ID)
        save._copy_tree(os.path.join(title, "saves"), os.path.join(into, "saves"))
        if os.path.isfile(os.path.join(title, SETTINGS)):       # where a runner's own save is
            shutil.copyfile(os.path.join(title, SETTINGS), os.path.join(into, SETTINGS))
        digest = hosts.tree_sha256(part)
        if kept and kept[0]["tree_sha256"] == digest:
            return None
        if _bytes(os.path.join(title, "storage")) <= STORAGE_BYTES:
            save._copy_tree(os.path.join(title, "storage"), os.path.join(into, "storage"))
        record = {"schema": SCHEMA, "utc": winutil.utc_iso(), "why": why, "bytes": _bytes(part), "tree_sha256": digest,
                  "newest": _newest(part), "runner": who if who != MAIN else _session(folder).get("runner"),
                  "damaged": _damage(cfg, who) is not None}
        with open(os.path.join(part, RECORD), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(record, handle, indent=1)
        # The names sort in the order the backups were made, also within one second and after the clock was set back.
        name = winutil.utc_stamp()
        if kept and kept[0]["id"][:16] >= name:
            base, _dash, number = kept[0]["id"].partition("-")
            name = "%s-%03d" % (base, int(number or 1) + 1)
        save._remove_tree(os.path.join(root, name))             # a folder of that name without a record: never finished
        save._retry_busy(os.rename, part, os.path.join(root, name))
    # After a restore the save is what an older backup holds: that one goes now that the new one is complete, so that
    # the state is the newest again and does not take two of the places.
    for item in kept:
        if item["tree_sha256"] == digest:
            save._remove_tree(os.path.join(root, item["id"]))
    kept = _backups_in(folder)
    spare = [item for item in kept if item["id"] != _session(folder).get("backup")]
    keep = KEEP_MAIN if who == MAIN else KEEP
    most = KEEP_BYTES * keep // KEEP
    while spare and (len(kept) > keep or (len(kept) > KEEP_LEAST and sum(item["bytes"] or 0 for item in kept) > most)):
        save._remove_tree(os.path.join(root, spare[-1]["id"]))
        kept.remove(spare.pop())
    return name


def restore(cfg, who, backup_id):
    """Put a backup back; what is there now becomes a backup first. With a runner's own save its settings go back too,
    with the main save every runner's stay as they are. storage\\ stays when the backup has none."""
    if not isinstance(backup_id, str) or not _STAMP.match(backup_id):
        raise PlaythroughError("invalid", "not a backup id: %r" % (backup_id,))
    folder = folder_of(cfg, who)
    source = os.path.join(folder, "backups", backup_id, TITLE_ID)
    record = next((item for item in _backups_in(folder) if item["id"] == backup_id), None)
    if record is None:
        raise PlaythroughError("not_found", "there is no backup %s" % backup_id)
    title = _title(cfg, who)
    places = [os.path.join(title, name) for name in GAMES]
    settings, theirs = os.path.join(title, SETTINGS), os.path.join(source, SETTINGS)
    with _Held(cfg, who):
        try:
            os.makedirs(title, exist_ok=True)
            _put_back(title)
            for place in places:
                save._remove_tree(place + ".old")
            for place in places:
                save._remove_tree(place + ".new")
            try:
                # Copied before the backup below, which may drop the oldest one: this one.
                for place in places:
                    save._copy_tree(os.path.join(source, os.path.basename(place)), place + ".new")
                with_settings = os.path.isfile(theirs)
                if with_settings:
                    shutil.copyfile(theirs, settings + ".part")
                backup(cfg, who, "restore")
                if with_settings:
                    fileio.replace(settings + ".part", settings)
                for place in places:
                    if os.path.isdir(place + ".new"):
                        if os.path.isdir(place):
                            save._retry_busy(os.rename, place, place + ".old")
                        save._retry_busy(os.rename, place + ".new", place)
            except OSError:
                _put_back(title)
                for place in places:
                    with contextlib.suppress(OSError):
                        save._remove_tree(place + ".new")
                raise
            for place in places:
                save._remove_tree(place + ".old")
            _note(folder, runner=record["runner"] or (who if who != MAIN else None))
            if _damage(cfg, who) is None:
                _note(folder, backup=None)
        except OSError as error:
            raise PlaythroughError("refused", "the backup could not be put back: %s" % error)


# ---------------------------------------------------------------- a session

def before_session(cfg, who, runner_id, log, data=None):
    """What runone.play_once does before the game starts on a save (who: MAIN or the runner's id), with the run lock
    held: a backup, the runner's own files beside the main save, and a fresh runner.log (the last session's becomes
    runner.previous.log). data: the data folder the game gets, looked up before the lock was held. Raises OSError: the
    game is not started then."""
    folder, there = folder_of(cfg, who), data_dir(cfg, who)
    if data not in (None, there):
        raise OSError("your main save is another one by now. Press Play again")
    _settle(cfg, log)
    since = _damage(cfg, who)
    name = backup(cfg, who)
    log("your save: %s" % ("backed up as %s" % name if name else "nothing new to back up"))
    if since is None:
        kept = _backups_in(folder) if _has_files(os.path.join(there, TITLE_ID, "saves")) else []
        since = {"backup": kept[0]["id"] if kept else None, "runner": runner_id}
    if who == MAIN:
        _note(folder, settings=runner_id)                   # before the first is moved: whose they are
        _move_others(data_dir(cfg, runner_id), there)
    choice = os.path.join(folder_of(cfg, runner_id), CHOICE)
    _write_json(choice, {"save": "main"} if who == MAIN else {
        "save": "own", "chosen": main_id(cfg) is not None or _read_json(choice).get("chosen") is True})
    if os.path.isfile(os.path.join(folder, "runner.log")):
        os.replace(os.path.join(folder, "runner.log"), os.path.join(folder, "runner.previous.log"))
    _note(folder, runner=runner_id, utc=winutil.utc_iso(), backup=since["backup"], by=since["runner"])


def after_session(cfg, log):
    """What runone.play_once does when the game has ended, with the run lock still held: the runner's own files go back
    to its folder. Never raises: what could not be moved now is moved before anything uses a save again."""
    try:
        _settle(cfg, log)
    except OSError as error:
        log("WARNING the runner's settings could not be put back yet; rbench does it before the next session: %s"
            % error)
