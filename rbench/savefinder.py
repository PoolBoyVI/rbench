# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The saves of the game that are on this PC, for the Play menu and the setup's step for the benchmark save.

rbench knows where the runners of its own library keep their data (save.find_data_folders). A save that the user made
with another launcher or a runner rbench never saw lies in a folder nobody told it. folders() therefore also gives

- the folder "data" beside each program that was picked (save.beside_programs),
- the folders the user once chose with Browse (remember), and
- those a search finds: a folder that holds 7952987A with saves in it, a few levels below the places where Windows
  programs keep what belongs to a user (%LOCALAPPDATA%, %APPDATA%, Saved Games, Documents), below the folders of the
  programs that were picked and of the launchers that the user chose, and in rbench's copies of launchers
  (launchers.py).

A menu waits for it, on a PC with a slow disk too. The search goes level by level, so that the likely places come
first, and ends after SEARCH_S or SEARCH_FOLDERS. folders() waits WAIT_S for it at most, AGAIN_S once a search has gone
to its end; what is found later is in the list the next time, because every find is remembered and looked at first.
looking() is for the window to say so.

Any of these folders may lie on a network drive that is off, where each question takes Windows many seconds. So each has
a thread of its own (_ask), the search begins only in those that answer (_there), and none hides what another holds.

It only reads. The search never goes on through a link or a junction (only 7952987A or its saves may be one: some
launchers share one save so, and it is listed once), never into rbench's own folders but for those copies of launchers,
not into caches or what belongs to Windows, browsers and drivers (SKIP), and it opens nothing that a cloud drive such as
OneDrive would have to download first (save.ONLINE_ONLY). Nothing is searched while a benchmark or a game that Play
started runs, and a search that is under way ends when one starts.

    <data root>\save-folders.json   {"schema": "rbench-save-folders-1", "chosen": [paths], "found": [paths]}, the last
                                    one first
"""
import json
import os
import re
import threading
import time

from . import fileio, lock, paths, save

SCHEMA = "rbench-save-folders-1"
RECORD = "save-folders.json"
CHOSEN, FOUND = "chosen", "found"           # the lists of the record, and the "source" of such a folder
KEEP = {CHOSEN: 8, FOUND: 40}               # of each list so many are remembered
ORDER = ("beside-exe", CHOSEN, FOUND)       # in the list (_others), with those of save.beside_programs first
WAIT_S, AGAIN_S = 2.0, 0.4
ANSWER_S = 0.5                              # so long a folder may take to say whether it is there, or it is left out
SEARCH_S = 8.0
BUSY_S = 0.5                                # so often a search looks whether a benchmark or a game has started
SEARCH_FOLDERS = 10000
LEVELS = 4                                  # below AppData, Saved Games and Documents; "data" counts for none
PROGRAM_LEVELS = 2                          # below the folder of a program that was picked
COPY_LEVELS = 5                             # below rbench's copy of a launcher: win64\runners\<name>\<version>\<user>
WIDE = 500                                  # of one folder so many folders are looked into
LONG = 60                                   # a place longer than this is shortened (_place)

# Folders that hold no save of the user: anywhere, and right below an AppData folder, its Programs or a drive.
SKIP = frozenset("""temp tmp logs crashpad crashdumps node_modules site-packages __pycache__ .git blob_storage indexeddb
    ebwebview webview2 $recycle.bin""".split() + [
        "system volume information", "service worker", "local storage", "session storage"])
SKIP_VENDORS = frozenset("""windows microsoft packages google chromium mozilla bravesoftware vivaldi nvidia amd intel
    adobe apple comms publishers virtualstore history diagnostics elevateddiagnostics connecteddevicesplatform
    peerdistrepub placeholdertilelogofolder identitynexusintegration python pip npm yarn nuget jetbrains docker android
    steam epicgameslauncher discord slack spotify zoom""".split() + [
        "nvidia corporation", "opera software", "apple computer", "application data", "temporary internet files",
        "microsoft vs code"])
# A run, a play or a backup of rbench, also in a data folder that is not in use any more.
_STAMPED = re.compile(r"^\d{8}T\d{6}Z(-.*)?$")
_LINK = 0x20000000                          # in a reparse tag: it names another place (a cloud drive's folder does not)
_ASKING = "rbench-saves-folder"             # the name of a thread that waits for one folder

_record_lock = threading.Lock()
_searching = threading.Lock()               # one search at a time: a second one would only slow the first
_searched = threading.Event()               # a search of this process has gone to its end


# ---------------------------------------------------------------- what is remembered

def _remembered(cfg):
    """{"chosen": [paths], "found": [paths]}; nothing when there is no record or it is no record. OSError when Windows
    does not give it out now: that is not taken for "no record"."""
    try:
        with open(os.path.join(cfg["work_dir"], RECORD), "r", encoding="utf-8") as handle:
            record = json.load(handle)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        record = None
    lists = {kind: record.get(kind) if isinstance(record, dict) else None for kind in (CHOSEN, FOUND)}
    return {kind: [path for path in listed if isinstance(path, str) and os.path.isabs(path)]
            if isinstance(listed, list) else [] for kind, listed in lists.items()}


def remember(cfg, folder, kind=CHOSEN):
    """Keep a data folder for the next list. Not one of rbench's own: those are listed as what they are. A record that
    cannot be read or written now is no reason to refuse what the user is doing, and it stays as it is."""
    folder = os.path.abspath(folder)
    if _inside(_saves(folder), _own_folders(cfg)):
        return
    with _record_lock:
        path = os.path.join(cfg["work_dir"], RECORD)
        try:
            record = _remembered(cfg)
            listed = [folder] + [path for path in record[kind] if _key(path) != _key(folder)]
            if listed == record[kind]:
                return
            record[kind] = listed[:KEEP[kind]]
            with open(path + ".part", "w", encoding="utf-8", newline="\n") as handle:
                json.dump(dict({"schema": SCHEMA}, **record), handle, indent=1)
            fileio.replace(path + ".part", path)
        except OSError:
            pass


# ---------------------------------------------------------------- folders that may not answer

def _ask(what, *arguments):
    """Begin what(*arguments), which touches one folder, in a thread of its own."""
    thread = threading.Thread(target=what, args=arguments, name=_ASKING, daemon=True)
    thread.start()
    return thread


def _wait(threads, seconds):
    end = time.monotonic() + seconds
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))


def _there(folders):
    """Those of the folders that are there, as far as they answer within ANSWER_S."""
    there = set()

    def ask(path):
        if os.path.isdir(path):
            there.add(path)

    _wait([_ask(ask, path) for path in folders], ANSWER_S)
    return [path for path in folders if path in there]


def beside_programs(cfg):
    """Those of save.beside_programs that are there, for the setup's step for the title profile."""
    beside = save.beside_programs(cfg).values()
    there = _there([entry["path"] for entry in beside])
    return [entry for entry in beside if entry["path"] in there]


# ---------------------------------------------------------------- the search

def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _real(path):
    """The key of the folder a path leads to: one folder has one, whatever link or short name leads there."""
    return os.path.normcase(os.path.realpath(path))


def _saves(data_folder):
    return os.path.join(data_folder, save.TITLE_ID, "saves")


def _own_folders(cfg):
    """The keys of rbench's own folders: this data folder and the usual one, what lies elsewhere, and the program."""
    own = [cfg["work_dir"], paths.data_root(), paths.data_root({}), paths.app_root(), paths.install_root()] + [
        paths.folder_dir(cfg, name) for name in paths.FOLDER_WORDS]
    return {key for path in own if path for key in (_key(path), _real(path))}


def _inside(path, folders, but=()):
    """Whether a path, or the place that it leads to, is in one of the folders (their keys) and in none of `but`."""
    def within(key, some):
        return any(key == folder or key.startswith(folder.rstrip(os.sep) + os.sep) for folder in some)

    return any(within(key, folders) and not within(key, but) for key in (_key(path), _real(path)))


def _launchers(cfg):
    """([(runner, folder)] of rbench's copies of launchers, [(runner, program)] of those that the user chose)."""
    from . import launchers                     # large, and it needs this module
    return launchers.folders(cfg)


def _user_folders(cfg, environ):
    """(the AppData folders, the user's other folders). Those are where Windows has them and, when OneDrive took them
    over, where they were before. Practice mode is given AppData folders of its own and looks at no other."""
    appdata, others, home = [environ.get("LOCALAPPDATA"), environ.get("APPDATA")], [], environ.get("USERPROFILE")
    if not cfg.get("fake"):
        others = [paths.known_folder("SavedGames"), paths.known_folder("Documents")] + [
            os.path.join(home, name) for name in ("Saved Games", "Documents") if home]
    return tuple([path for path in some if path and os.path.isabs(path)] for some in (appdata, others))


def _below(folder):
    """The folders in a folder that are on this disk, by name: [os.DirEntry]. No links, but 7952987A may be one."""
    found = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                try:
                    link = entry.is_symlink() or getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0) & _LINK
                    if (not link or entry.name.upper() == save.TITLE_ID) and entry.is_dir() \
                            and not save.attributes_of(entry) & save.ONLINE_ONLY:
                        found.append(entry)
                except OSError:
                    continue
    except OSError:
        pass
    return sorted(found, key=lambda entry: entry.name)


def search(cfg, environ, ended=lambda: False):
    """The folders that hold 7952987A, one after the other as the search comes to them, the nearest first. ended: asked
    before each folder, True ends the search."""
    appdata, others = _user_folders(cfg, environ)
    copies, chosen = _launchers(cfg)
    copies = [folder for _runner, folder in copies]
    programs = [os.path.dirname(path) for _runner, path in save.picked_programs(cfg) + chosen]
    vendors_in = {_key(path) for top in appdata for path in (top, os.path.join(top, "Programs"))} | {
        _key(path) for path in programs if os.path.dirname(path) == path}
    own, seen, there = _own_folders(cfg), set(), _there(copies + appdata + others + programs)
    level = [(path, levels) for places, levels in ((copies, COPY_LEVELS), (appdata + others, LEVELS),
                                                   (programs, PROGRAM_LEVELS)) for path in places if path in there]
    while level:
        below = []
        for folder, levels in level:            # grows while it is gone through: a folder "data" belongs to its parent
            key, taken = _key(folder), 0
            if key in seen or key in own:
                continue
            if len(seen) >= SEARCH_FOLDERS or ended():
                return
            seen.add(key)
            for entry in _below(folder):
                name = entry.name.lower()
                if name.upper() == save.TITLE_ID:
                    yield folder
                elif name == "data":
                    level.append((entry.path, levels))
                elif levels and taken < WIDE and name not in SKIP and "cache" not in name \
                        and not _STAMPED.match(entry.name) and not (name in SKIP_VENDORS and key in vendors_in):
                    taken += 1
                    below.append((entry.path, levels - 1))
        level = below


def _busy(cfg):
    return any(lock.lock_state(path(cfg["work_dir"]))[0] == "live" for path in (lock.lock_path, lock.job_lock_path))


# ---------------------------------------------------------------- the list

def _others(cfg, environ, known):
    """The folders beside picked programs, and those that are remembered or found, beside those known (their paths):
    [{"path", "runner", "source", "slots"}]. Of the remembered and found ones only the slots that can be read; a folder
    without one is no choice. What did not answer in time is not there."""
    try:
        record = _remembered(cfg)
    except OSError:
        record = {CHOSEN: [], FOUND: []}
    own, listed = _own_folders(cfg), {_real(_saves(path)) for path in known}
    copies = {key: runner for runner, folder in _launchers(cfg)[0] for key in (_key(folder), _real(folder))}
    asked = save.beside_programs(cfg)           # by the key of its path, so that each is asked once
    for kind in (CHOSEN, FOUND):
        for path in sorted(record[kind], key=len):
            asked.setdefault(_key(path), {"path": path, "runner": None, "source": kind})
    found, guard = [], threading.Lock()

    def read(entry):
        """Whether the folder has a save that is not listed yet."""
        saves = _saves(entry["path"])
        try:
            entry["path"].encode("utf-8")       # a name that is no text could not be sent to the window
            if not save.on_disk(saves) or not os.path.isdir(saves) or _inside(saves, own, copies):
                return False
            real = _real(saves)
            if real in listed:
                return False
            slots = [slot for slot in save.list_slots(entry["path"], here=True)
                     if not slot["problems"] or entry["source"] not in (CHOSEN, FOUND)]
        except (OSError, ValueError):
            return False
        if not slots:
            return False
        with guard:
            new = all(real != other for other, _entry in found)
            found.append((real, dict(entry, slots=slots)))
        return new

    def look():
        _wait(asking, ANSWER_S)                 # what is remembered comes first, as far as it answers
        if _busy(cfg) or not _searching.acquire(blocking=False):
            return
        now, new, busy = time.monotonic(), 0, False
        end, again = now + SEARCH_S, now + BUSY_S

        def ended():
            nonlocal again, busy
            now = time.monotonic()
            if now >= again:
                again, busy = now + BUSY_S, _busy(cfg)
            return busy or now >= end or new >= KEEP[FOUND]

        try:
            for path in search(cfg, environ, ended):
                runner = next((copies[key] for key in copies if (_key(path) + os.sep).startswith(key + os.sep)), None)
                if _key(path) not in asked and read({"path": path, "runner": runner, "source": FOUND}):
                    new += 1
                    remember(cfg, path, FOUND)
            if not busy:
                _searched.set()
        except OSError:                         # rbench's own library could not be read just now
            pass
        finally:
            _searching.release()

    asking = [_ask(read, entry) for entry in asked.values()]
    looker = threading.Thread(target=look, name="rbench-saves", daemon=True)
    looker.start()
    _wait(asking + [looker], AGAIN_S if _searched.is_set() else WAIT_S)
    once = {}                                   # a save that two folders lead to is listed once
    with guard:
        for real, entry in sorted(found, key=lambda item: (
                ORDER.index(item[1]["source"]), len(item[1]["path"]), item[1]["path"])):
            once.setdefault(real, entry)
    return list(once.values())


def looking():
    """Whether a save may be missing in the list that was just made: the first search is still under way, or a folder
    has not answered yet."""
    return _searching.locked() and not _searched.is_set() or any(
        thread.name == _ASKING for thread in threading.enumerate())


def _place(path, below):
    """Where a data folder lies, in words that tell two launchers apart: the way to it from the user's folder it is in,
    without that folder and without a last "data"; else its path."""
    place = os.path.dirname(path) if os.path.basename(path).lower() == "data" else path
    for folder in below:
        if _key(place).startswith(_key(folder) + os.sep):
            place = os.path.relpath(place, folder)
            break
    parts = place.split(os.sep)
    if len(place) <= LONG or len(parts) < 4:
        return place
    return os.sep.join([os.path.splitdrive(place)[0] or parts[0], "\u2026"] + parts[-2:])


def folders(cfg, environ=None):
    """The data folders with saves on this PC, those rbench knows first (save.find_data_folders): [{"path", "runner",
    "source", "slots", "where"}]. source is one of find_data_folders' or "chosen" (with Browse, once) or "found".
    where: in words where it lies; the whole path when two would read the same. A found one has a runner when it lies
    in rbench's copy of that runner's launcher."""
    environ = os.environ if environ is None else environ
    known = [dict(entry, slots=save.list_slots(entry["path"], here=True))
             for entry in save.find_data_folders(cfg, environ)]
    entries = known + _others(cfg, environ, [entry["path"] for entry in known if entry["slots"]])
    below = [path for some in _user_folders(cfg, environ) for path in some]
    places = [("a Play once folder", None) if entry["source"] == "play" else ("its launcher", entry["runner"])
              if entry["source"] == FOUND and entry["runner"] else (_place(entry["path"], below), None)
              for entry in entries]
    for entry, place in zip(entries, places):
        entry["where"] = place[0] if entry["source"] == "play" or places.count(place) == 1 else entry["path"]
    return entries
