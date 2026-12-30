# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The benchmark save and the settings profile: the user's own data, snapshotted (design 3.9, 3.10).

Every run starts from the same save and the same settings profile container, copied fresh into the run's data
folder (datadir.prepare). Both come from the user's own data: a runner's data folder (the folder that holds
7952987A) or a "Play once" folder. rbench copies what it needs into its snapshots folder and never writes to the
source:

    <data>\snapshots\saves\<id>\snapshot.json        the record
    <data>\snapshots\saves\<id>\7952987A\saves\<user>\<scid>\SARC000N~<id>\v<N>\{0,1,manifest}
                                                     ...\Player~<id>\v<N>\...
    <data>\snapshots\profiles\<id>\profile.json
    <data>\snapshots\profiles\<id>\SettingsProfileSettings~<id>\v<N>\{0,1,manifest}

The game keeps every container as a folder per version (v<N>) with blob files: "0" the data (it starts with
"ASAV" and the format version 2), "1" the header (the display title as UTF-16 at byte 36, the Unix time of the
write at byte 16), "manifest" the blob names (each a 32-bit length and ASCII; the first two are the container's
name). A save snapshot keeps the newest version of one manual slot (SARC000N) and of Player~. A profile snapshot
keeps the newest version of SettingsProfileSettings~ and records its format version and the two values that can
change what is drawn: motionBlurStrength and sharpenIntensity (keys of the payload are Jenkins one-at-a-time hashes
of the names, "$0x%08x").

A save snapshot's sha256 is rbench's tree hash (HASH_METHOD) over its 7952987A folder: the value a run records as
save_sha256 after copying it. A profile snapshot's sha256 is datadir.digest of its container. The snapshot to use
is the settings' save.active and profile.active (design 7.3.2); active() reads them.
"""
import json
import os
import re
import secrets
import shutil
import stat
import struct
import time
from datetime import datetime, timezone

from . import advtail, config, hosts, runners

TITLE_ID = runners.TITLE_ID
CONTAINER = re.compile(r"^(?P<name>[A-Za-z0-9]+)~(?P<id>[0-9A-Fa-f]{16})$")
VERSION_FOLDER = re.compile(r"^v(\d+)$")
SLOT = re.compile(r"^SARC\d{4}$")
PLAYER = "Player"
PROFILE = "SettingsProfileSettings"
# The game's own autosave slot (written at mission checkpoints): a poor benchmark start.
AUTOSAVE_SLOTS = ("SARC0015",)
AUTOSAVE_TITLE = re.compile(r"^\(\s*auto", re.IGNORECASE)

MAGIC = b"ASAV"
FORMAT_VERSION = 2
BLOBS = ("0", "1", "manifest")
HEADER_TIME_AT = 16
HEADER_TITLE_AT = 36
HEADER_TITLE_CHARS = 130
PAYLOAD_OFFSET_AT = 0x14
# Plausible header times: 2020-01-01 .. 2106-02-07 (the end of an unsigned 32-bit time).
_TIME_RANGE = (1577836800, 4294967296)

SAVE_SCHEMA = "rbench-save-snapshot-1"
PROFILE_SCHEMA = "rbench-profile-snapshot-1"
SAVE_RECORD = "snapshot.json"
PROFILE_RECORD = "profile.json"
KINDS = ("own", "bundled")          # bundled: the ready-made one. It is downloaded; the word stands in kept records
# The ready-made benchmark save (packaging/pins.json "benchmark_save"): one zip with save.json and a 7952987A folder
# that holds one manual slot and the player record, downloaded only when the user asks for it.
BUNDLED_HOSTS = ("github.com", "raw.githubusercontent.com")
BUNDLED_MEMBER = re.compile(r"^7952987A/saves/[0-9A-Za-z-]{1,64}/[0-9A-Za-z-]{1,64}/[A-Za-z0-9]+~[0-9A-Fa-f]{16}/v\d{1,6}/"
                            r"(?:0|1|blobs|manifest)$")
BUNDLED_MANIFEST = "save.json"
BUNDLED_MAX_FILE = 64 * 1024 * 1024
BUNDLED_MAX_FILES = 64
HASH_METHOD = ("SHA-256 of the UTF-8 text made of one line '<path>\\t<size>\\t<sha256>\\n' for every file under the "
               "snapshot's 7952987A folder, the path relative to the snapshot folder with forward slashes "
               "('7952987A/saves/...'), the lines sorted by path")
PROFILE_HASH_METHOD = "datadir.digest: the same lines for the container's files, paths relative to the container"

# Where a runner of an old configuration file keeps its data without <P>_DATA_DIR: <exe dir>\data when it exists,
# else %LOCALAPPDATA%\<folder>\data.
DEFAULT_DATA = {"alder": "larp", "birch": "birch", "spruce": "spruce"}
_BUSY_RETRY_S = 10.0
# The attributes of a file or folder that a cloud drive such as OneDrive only shows: Windows downloads it as soon as it
# is opened or read (FILE_ATTRIBUTE_OFFLINE, _RECALL_ON_OPEN, _RECALL_ON_DATA_ACCESS).
ONLINE_ONLY = 0x1000 | 0x40000 | 0x400000


class SaveError(Exception):
    pass


# ---------------------------------------------------------------- the game's containers

def joaat(text):
    """Jenkins one-at-a-time hash of the name as written (the payload's keys are "$0x%08x" of it)."""
    mask = 0xFFFFFFFF
    value = 0
    for byte in text.encode("utf-8"):
        value = (value + byte) & mask
        value = (value + (value << 10)) & mask
        value ^= value >> 6
    value = (value + (value << 3)) & mask
    value ^= value >> 11
    value = (value + (value << 15)) & mask
    return value


def key_of(name):
    return "$0x%08x" % joaat(name)


def container_name(path):
    """(name, id) of a container folder such as SARC0000~0123456789abcdef, or None."""
    match = CONTAINER.match(os.path.basename(os.path.normpath(path)))
    return (match.group("name"), match.group("id")) if match else None


def versions_of(container):
    """The container's version folders, oldest first (v2 before v10)."""
    try:
        names = os.listdir(container)
    except OSError:
        return []
    found = [(int(match.group(1)), name) for name in names
             for match in [VERSION_FOLDER.match(name)] if match and os.path.isdir(os.path.join(container, name))]
    return [name for _, name in sorted(found)]


def attributes_of(entry):
    """The file attributes of an entry of os.scandir. They come with the list of the folder: the file or folder itself
    is not touched, so nothing is downloaded for them. 0 where there are none (not Windows)."""
    return getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0)


def _online_only(folder, name=None):
    """Whether something in a folder, or what has this name there, is not on this disk."""
    with os.scandir(folder) as entries:
        return any(attributes_of(entry) & ONLINE_ONLY for entry in entries
                   if name is None or entry.name.upper() == name.upper())


def on_disk(saves):
    """Whether the folder saves of a data folder, 7952987A above it and the data folder itself are on this disk.
    Raises OSError when they are not there."""
    title = os.path.dirname(saves)
    return not any(_online_only(*os.path.split(path)) for path in (os.path.dirname(title), title, saves))


def manifest_names(data):
    names = []
    at = 0
    while at + 4 <= len(data):
        (length,) = struct.unpack_from("<I", data, at)
        at += 4
        if length > 256 or at + length > len(data):
            break
        names.append(data[at:at + length].decode("ascii", "replace"))
        at += length
    return names


def read_header(data):
    """{"title", "utc"} from a header blob ("1"); None where it does not say."""
    title = None
    if len(data) >= HEADER_TITLE_AT + 2:
        raw = data[HEADER_TITLE_AT:HEADER_TITLE_AT + 2 * HEADER_TITLE_CHARS]
        raw = raw[:len(raw) - len(raw) % 2]
        text = raw.decode("utf-16-le", "replace")
        title = text.split("\x00", 1)[0].strip() or None
    utc = None
    if len(data) >= HEADER_TIME_AT + 4:
        (seconds,) = struct.unpack_from("<I", data, HEADER_TIME_AT)
        if _TIME_RANGE[0] <= seconds < _TIME_RANGE[1]:
            utc = datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"title": title, "utc": utc}


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def _peek(path, count):
    """The first bytes of a file, through a handle that is in nobody's way: a game may be saving there just now, and
    with a plain one it could not delete or rename the file for that moment."""
    try:
        return advtail.read_shared(path, 0, count)
    except advtail.Unreadable as error:
        raise OSError({"gone": "it is no longer there", "locked": "another program is using it"}.get(
            error.kind, str(error))) from None


def check_container(container, here=False):
    """The newest version of a container, checked: {"container", "name", "id", "version", "versions", "dir",
    "title", "utc", "problems"}. Reads only. here: what is not on this disk is not read but named as a problem."""
    parts = container_name(container)
    info = {"container": os.path.basename(os.path.normpath(container)), "name": parts[0] if parts else None,
            "id": parts[1] if parts else None, "version": None, "versions": [], "dir": None, "title": None,
            "utc": None, "problems": []}
    problems = info["problems"]
    if parts is None:
        problems.append("%s is not a container folder (<name>~<16 hex digits>)" % info["container"])
        return info
    versions = versions_of(container)
    info["versions"] = versions
    if not versions:
        problems.append("%s has no version folder (v<N>)" % info["container"])
        return info
    newest = os.path.join(container, versions[-1])
    info.update(version=versions[-1], dir=newest)
    missing = [name for name in BLOBS if not os.path.isfile(os.path.join(newest, name))]
    if missing:
        problems.append("%s\\%s lacks %s" % (info["container"], versions[-1], ", ".join(missing)))
        return info
    try:
        if here and (_online_only(container) or _online_only(newest)):
            problems.append("%s is not on this disk: a cloud drive such as OneDrive keeps it" % info["container"])
            return info
        head = _peek(os.path.join(newest, "0"), 8)
        names = manifest_names(_peek(os.path.join(newest, "manifest"), 4096))
        header = read_header(_peek(os.path.join(newest, "1"), 4096))
    except OSError as error:
        problems.append("%s cannot be read: %s" % (newest, error))
        return info
    if head[:4] != MAGIC:
        problems.append("%s\\%s\\0 does not start with ASAV: not a save of the game" % (info["container"],
                                                                                       versions[-1]))
    elif len(head) < 8 or struct.unpack_from("<I", head, 4)[0] != FORMAT_VERSION:
        problems.append("%s\\%s\\0 is not format version %d" % (info["container"], versions[-1], FORMAT_VERSION))
    if names[:2] != [parts[0], parts[0]]:
        problems.append("%s\\%s\\manifest does not name the container" % (info["container"], versions[-1]))
    info.update(title=header["title"], utc=header["utc"])
    if not header["title"]:
        problems.append("%s\\%s\\1 holds no display title" % (info["container"], versions[-1]))
    return info


def title_dir(data_folder):
    """The 7952987A folder of a data folder (the folder that holds it, or the folder itself)."""
    folder = os.path.normpath(data_folder)
    if os.path.basename(folder).upper() == TITLE_ID:
        return folder
    return os.path.join(folder, TITLE_ID)


def containers_in(title, here=False):
    """Every container folder below <title>\\saves\\<user>\\<scid>\\; here: of those on this disk."""
    found = []
    saves = os.path.join(title, "saves")
    try:
        if here and not on_disk(saves):
            return []
    except OSError:
        return []
    for user in _subfolders(saves, here):
        for scid in _subfolders(user, here):
            found += [path for path in _subfolders(scid, here) if container_name(path)]
    return sorted(found)


def _subfolders(folder, here=False):
    try:
        with os.scandir(folder) as entries:
            # here: for a list to pick from. A symbolic link is left out, because no copy of a save follows it.
            names = [entry.name for entry in entries
                     if not (here and (entry.is_symlink() or attributes_of(entry) & ONLINE_ONLY))]
    except OSError:
        return []
    return [os.path.join(folder, name) for name in sorted(names) if os.path.isdir(os.path.join(folder, name))]


def is_autosave(name, title):
    return name in AUTOSAVE_SLOTS or bool(title and AUTOSAVE_TITLE.match(title))


_EARLY_TITLE = re.compile(r"prologue", re.IGNORECASE)
NEW_SAVE_WARNING = ("Do not use this save: it looks brand new (%s). A save this early may not load into the open "
                    "world, may start at a mission checkpoint, or may leave the world in an early state. Import "
                    "a save from a folder or use the ready-made save instead.")


def new_save_warning(name, title):
    """Why a slot is a poor benchmark start, as a warning for the page, or None: the game's own autosave, or a
    save still in the game's opening chapter. The slot's header tells no play time, so its name and title decide."""
    early = bool(title and _EARLY_TITLE.search(title))
    if is_autosave(name, title):
        return NEW_SAVE_WARNING % ("an autosave from the game's opening" if early else "the game's own autosave")
    if early:
        return NEW_SAVE_WARNING % "still in the game's opening chapter"
    return None


def list_slots(data_folder, here=False):
    """The save slots of a data folder, newest first: [{"container", "title", "utc", "version", "autosave",
    "path", "problems"}]. Profile and player containers are not slots. Reads only. here: for a list that nobody asked
    this folder for: nothing is read that a cloud drive would have to download first (check_container)."""
    slots = []
    for path in containers_in(title_dir(data_folder), here):
        name = container_name(path)[0]
        if not SLOT.match(name):
            continue
        info = check_container(path, here)
        slots.append({"container": info["container"], "title": info["title"], "utc": info["utc"],
                      "version": info["version"], "autosave": is_autosave(name, info["title"]),
                      "warning": new_save_warning(name, info["title"]), "path": path,
                      "problems": info["problems"]})
    slots.sort(key=lambda slot: (slot["utc"] or "", slot["container"]), reverse=True)
    return slots


def check_save_tree(root, kind="own"):
    """Problems of a save tree (the folder that holds 7952987A): every container well formed, one Player~, and
    exactly one manual slot for an own snapshot (at least one for any other kind)."""
    title = title_dir(root)
    problems = []
    containers = containers_in(title)
    if not containers:
        return ["no save container under %s\\saves\\<user>\\<scid>" % title]
    slots = [path for path in containers if SLOT.match(container_name(path)[0])]
    players = [path for path in containers if container_name(path)[0] == PLAYER]
    for path in containers:
        problems += check_container(path)["problems"]
    if kind == "own" and len(slots) != 1:
        problems.append("a snapshot holds exactly one save slot, this tree has %d" % len(slots))
    elif not slots:
        problems.append("the tree has no save slot (SARC000N~...)")
    if len(players) != 1:
        problems.append("the tree needs one Player~ container, it has %d" % len(players))
    return problems


# ---------------------------------------------------------------- the settings profile

def read_profile(container):
    """The newest version of a SettingsProfileSettings~ container: {"version", "format", "motion_blur",
    "sharpen", "utc", "problems"}. Reads only."""
    info = check_container(container)
    result = {"version": info["version"], "format": None, "motion_blur": None, "sharpen": None,
              "utc": info["utc"], "problems": list(info["problems"])}
    if info["name"] != PROFILE:
        result["problems"].append("%s is not a settings profile container" % info["container"])
        return result
    if info["problems"]:
        return result
    try:
        data = _read(os.path.join(info["dir"], "0"))
        (offset,) = struct.unpack_from("<I", data, PAYLOAD_OFFSET_AT)
        payload = json.loads(data[offset:].decode("utf-8").rstrip("\x00 \r\n\t"))
    except (OSError, struct.error, UnicodeDecodeError, ValueError) as error:
        result["problems"].append("the profile's payload cannot be read: %s" % error)
        return result
    roots = list(payload.values()) if isinstance(payload, dict) else []
    root = roots[0] if len(roots) == 1 and isinstance(roots[0], dict) else None
    if root is None:
        result["problems"].append("the profile's payload has no single top-level object")
        return result
    major, minor = root.get(key_of("versionMajor")), root.get(key_of("versionMinor"))
    if isinstance(major, int) and isinstance(minor, int):
        result["format"] = "%d.%d" % (major, minor)

    def value(*names):
        node = root
        for name in names:
            node = node.get(key_of(name)) if isinstance(node, dict) else None
        return node if isinstance(node, (int, float)) and not isinstance(node, bool) else None

    result["motion_blur"] = value("camera", "accessibility", "motionBlurStrength")
    result["sharpen"] = value("display", "sharpenIntensity")
    for field, label in (("motion_blur", "motionBlurStrength"), ("sharpen", "sharpenIntensity")):
        if result[field] is None:
            result["problems"].append("the profile's payload has no %s" % label)
    return result


# ---------------------------------------------------------------- constructed containers (fake mode)

CONSTRUCTED_USER = ("saves", "0009000000000001", "00000000-0000-0000-0000-00007952987a")
_CONSTRUCTED_PAYLOAD_AT = 0x170
_CONSTRUCTED_KINDS = {"SARC": 1, PROFILE: 2, PLAYER: 3}


def profile_payload(motion_blur=0, sharpen=1.0):
    """A constructed settings-profile payload: only the keys rbench reads (read_profile)."""
    root = {key_of("versionMajor"): 6, key_of("versionMinor"): 0,
            key_of("camera"): {key_of("accessibility"): {key_of("motionBlurStrength"): motion_blur}},
            key_of("display"): {key_of("sharpenIntensity"): sharpen}}
    return (json.dumps({key_of("root"): root}, indent=4).replace("\n", "\r\n")).encode("utf-8") + b"\x00\x00"


def write_container(container_dir, version, title, seconds, payload):
    """Write one version of a container in the game's layout, from constructed values: "0" (ASAV, format
    version 2, the payload at PAYLOAD_OFFSET_AT's offset), "1" (the header: Unix time at HEADER_TIME_AT, the
    title as UTF-16 at HEADER_TITLE_AT) and "manifest" (the container's name twice, then the blob names). For
    the stand-ins of fake mode (the fake runner's Play once, the ready-made save) and tests:
    check_container accepts what it writes. Returns the version folder."""
    parts = container_name(container_dir)
    if parts is None:
        raise SaveError("%s is not a container folder (<name>~<16 hex digits>)" % container_dir)
    prefix = parts[0]
    head = bytearray(_CONSTRUCTED_PAYLOAD_AT)
    head[0:4] = MAGIC
    kind = _CONSTRUCTED_KINDS["SARC"] if SLOT.match(prefix) else _CONSTRUCTED_KINDS.get(prefix, 0)
    struct.pack_into("<IIII", head, 4, FORMAT_VERSION, kind, 0, 0)
    struct.pack_into("<I", head, PAYLOAD_OFFSET_AT, _CONSTRUCTED_PAYLOAD_AT)
    struct.pack_into("<I", head, 0x20, int(seconds))
    shown = title.encode("utf-16-le")[:250]
    head[40:40 + len(shown)] = shown
    named = prefix.encode("ascii")[:60]
    head[296:296 + len(named)] = named
    data = bytes(head) + payload
    header = bytearray(296)
    struct.pack_into("<IIQI", header, 0, 6, len(data), 0x0102030405060708, int(seconds))
    text = title.encode("utf-16-le")[:2 * (HEADER_TITLE_CHARS - 1)]
    header[HEADER_TITLE_AT:HEADER_TITLE_AT + len(text)] = text
    manifest = b"".join(struct.pack("<I", len(name)) + name.encode("ascii")
                        for name in (prefix, prefix, "Save Game Data", "Save Game Header"))
    target = os.path.join(container_dir, version)
    os.makedirs(target, exist_ok=True)
    for name, content in (("0", data), ("1", bytes(header)), ("manifest", manifest)):
        with open(os.path.join(target, name), "wb") as handle:
            handle.write(content)
    return target


# ---------------------------------------------------------------- where the user's data is

def snapshots_dir(cfg):
    try:
        from . import paths
    except ImportError:
        paths = None
    if paths is not None and hasattr(paths, "snapshots_dir"):
        return paths.snapshots_dir(cfg)
    return os.path.join(cfg["work_dir"], "snapshots")


def _folder_of(path):
    """The data folder (the one that holds 7952987A) above a path given as a data folder or a container."""
    path = os.path.normpath(path)
    probe = path
    for _ in range(8):
        if os.path.isdir(os.path.join(probe, TITLE_ID)):
            return probe
        if os.path.basename(probe).upper() == TITLE_ID:
            return os.path.dirname(probe)
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return None


def picked_programs(cfg):
    """[(runner id, path)] of the programs that runners of the library were made from, those of removed runners last: a
    game that was played before the program came here has its data beside that one and not beside rbench's copy."""
    if not (cfg or {}).get("work_dir"):
        return []
    from . import library                       # large, and nothing else here needs it
    found = []
    for runner in library.runner_ids(cfg):
        try:
            found.append((runner, (library.get_runner(cfg, runner).get("source") or {}).get("original_path")))
        except library.LibraryError:
            continue
    found += [(runner, was.get("path")) for runner, was in library.removed_runners(cfg).items()]
    return [(runner, path) for runner, path in found if isinstance(path, str) and os.path.isabs(path)]


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def beside_programs(cfg):
    """{key of its path: {"path", "runner", "source"}} of the folder "data" beside each picked program, there or not.
    Such a program may lie on a network drive that is off, and who asks that waits: savefinder does so in threads."""
    found = {}
    for runner, program in picked_programs(cfg):
        path = os.path.normpath(os.path.join(os.path.dirname(program), "data"))
        found.setdefault(_key(path), {"path": path, "runner": runner, "source": "beside-exe"})
    return found


def find_data_folders(cfg, environ=None):
    """The game's data folders at the places where a runner that rbench knows keeps its data, each once: [{"path",
    "runner", "source"}], source "configured" (the configuration's runners and profile_container), "play" (a "Play
    once" folder), "beside-exe" (<exe dir>\\data) or "default" (%LOCALAPPDATA%\\<runner>\\data). Only folders that
    hold 7952987A. savefinder.folders has others as well, and those of beside_programs."""
    environ = os.environ if environ is None else environ
    found, beside = [], beside_programs(cfg)
    seen = set()

    def add(path, runner, source):
        if not isinstance(path, str) or not path:
            return
        path = os.path.normpath(path)
        key = _key(path)
        if key in seen or not os.path.isdir(os.path.join(path, TITLE_ID)):
            return
        seen.add(key)
        found.append({"path": path, "runner": runner, "source": source})

    def add_play(path, runner, start):
        before = len(found)
        add(path, runner, "play")
        if len(found) > before:
            # What the play started with ("new", "benchmark", "folder"; None for an earlier play): a play that
            # started from a save holds a played-on copy of it, which is no save to offer by itself.
            found[-1]["play_start"] = start if isinstance(start, str) else None

    configured = (cfg or {}).get("runners") or {}
    for runner, entry in configured.items():
        if isinstance(entry, dict):
            add(entry.get("data_dir"), runner, "configured")
    legacy = (cfg or {}).get("profile_container")
    if isinstance(legacy, str) and legacy:
        add(_folder_of(legacy), None, "configured")
    if (cfg or {}).get("work_dir"):
        play = os.path.join(snapshots_dir(cfg), "play")
        for folder in _subfolders(play):
            runner = start = None
            try:
                with open(os.path.join(folder, "play.json"), "r", encoding="utf-8") as handle:
                    record = json.load(handle)
                runner = record.get("runner") if isinstance(record, dict) else None
                start = record.get("start") if isinstance(record, dict) else None
            except (OSError, ValueError):
                pass
            add_play(os.path.join(folder, "data"), runner if isinstance(runner, str) else None, start)
    for runner, entry in configured.items():
        exe = entry.get("exe") if isinstance(entry, dict) else None
        if isinstance(exe, str) and exe:
            add(os.path.join(os.path.dirname(exe), "data"), runner, "beside-exe")
    local = environ.get("LOCALAPPDATA")
    if local:
        for runner, folder in DEFAULT_DATA.items():
            path = os.path.join(local, folder, "data")
            there = beside.get(_key(path)) or {"runner": runner, "source": "default"}
            add(path, there["runner"], there["source"])
    return found


def _runner_of(cfg, data_folder, environ=None):
    key = _key(data_folder)
    for entry in find_data_folders(cfg, environ):
        if _key(entry["path"]) == key:
            return entry["runner"], entry["source"]
    there = beside_programs(cfg).get(key) or {"runner": None, "source": "chosen"}
    return there["runner"], there["source"]


def find_profile_containers(cfg, environ=None, beside=()):
    """Settings profile containers in the data folders rbench sees, newest first: [{"path", "data_folder",
    "runner", "source", "version", "utc"}]. beside: more of such folders (savefinder.beside_programs). Reads only, and
    nothing that a cloud drive would have to download first (check_container)."""
    found, known = [], find_data_folders(cfg, environ)
    keys = {_key(entry["path"]) for entry in known}
    for entry in known + [entry for entry in beside if _key(entry["path"]) not in keys]:
        for path in containers_in(title_dir(entry["path"]), here=True):
            if container_name(path)[0] != PROFILE:
                continue
            info = check_container(path, here=True)
            found.append({"path": path, "data_folder": entry["path"], "runner": entry["runner"],
                          "source": entry["source"], "version": info["version"], "utc": info["utc"],
                          "problems": info["problems"]})
    found.sort(key=lambda item: (item["utc"] or "", int(item["version"][1:]) if item["version"] else -1),
               reverse=True)
    return found


# ---------------------------------------------------------------- snapshots

def tree_sha256(snapshot_dir):
    """rbench's hash of a save snapshot (HASH_METHOD): its 7952987A folder, paths from the snapshot folder."""
    return hosts.tree_sha256(snapshot_dir, only=TITLE_ID + "/")


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _retry_busy(action, *arguments):
    deadline = time.monotonic() + _BUSY_RETRY_S
    delay = 0.05
    while True:
        try:
            return action(*arguments)
        except OSError as error:
            if getattr(error, "winerror", None) not in (5, 32, 145) or time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.5)


def _remove_tree(folder):
    def retry_writable(function, path, _error):
        os.chmod(path, stat.S_IWRITE)
        function(path)

    if os.path.isdir(folder):
        _retry_busy(lambda: shutil.rmtree(folder, onexc=retry_writable))


def _copy_tree(source, target):
    """Copy a folder's files (contents only, no times or attributes); the source is only read."""
    for base, dirs, names in os.walk(source):
        dirs.sort()
        relative = os.path.relpath(base, source)
        destination = target if relative == "." else os.path.join(target, relative)
        os.makedirs(destination, exist_ok=True)
        for name in sorted(names):
            shutil.copyfile(os.path.join(base, name), os.path.join(destination, name))


def _kind_dir(cfg, what):
    if what not in ("save", "profile"):
        raise ValueError("what must be save or profile, not %r" % what)
    return os.path.join(snapshots_dir(cfg), "saves" if what == "save" else "profiles")


def _record_name(what):
    return SAVE_RECORD if what == "save" else PROFILE_RECORD


def _store(cfg, what, fill, prefix):
    """Make a snapshot: fill(temporary folder) copies the files and returns the record (without id); the folder is
    named <prefix>-<first 12 hex digits of its sha256>. An equal snapshot that exists already is kept."""
    root = _kind_dir(cfg, what)
    os.makedirs(root, exist_ok=True)
    temporary = os.path.join(root, ".new-%s" % secrets.token_hex(4))
    try:
        os.makedirs(temporary)
        record = fill(temporary)
        snapshot_id = "%s-%s" % (prefix, record["sha256"][:12])
        record["id"] = snapshot_id
        final = os.path.join(root, snapshot_id)
        if os.path.isdir(final):
            existing = load_snapshot(cfg, what, snapshot_id)
            if existing.get("sha256") == record["sha256"] and not verify_snapshot(existing):
                return existing
            _remove_tree(final)
        with open(os.path.join(temporary, _record_name(what)), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(record, handle, indent=1)
            handle.write("\n")
        _retry_busy(os.rename, temporary, final)
        record["dir"] = final
        return record
    finally:
        if os.path.isdir(temporary):
            _remove_tree(temporary)


def snapshot_save(cfg, data_folder, container):
    """Snapshot one manual slot (container: its folder name or path) and the Player~ container beside it, each
    in its newest version. The source is only read. Returns the record {"id", "kind": "own", "title", "utc",
    "sha256", ...}; SaveError when the slot or the copy is not a usable save (no ASAV, no title, ...)."""
    title = title_dir(data_folder)
    name = os.path.basename(os.path.normpath(container))
    matches = [path for path in containers_in(title) if os.path.basename(path).lower() == name.lower()]
    if len(matches) != 1:
        raise SaveError("%s has no save slot %s" % (title, name))
    slot = matches[0]
    if not SLOT.match(container_name(slot)[0]):
        raise SaveError("%s is not a save slot (SARC000N~...)" % name)
    slot_info = check_container(slot)
    players = [path for path in _subfolders(os.path.dirname(slot))
               if container_name(path) and container_name(path)[0] == PLAYER]
    if len(players) != 1:
        raise SaveError("the slot's folder %s holds %d Player~ containers; a save needs exactly one"
                        % (os.path.dirname(slot), len(players)))
    player_info = check_container(players[0])
    problems = slot_info["problems"] + player_info["problems"]
    if problems:
        raise SaveError("not a usable save: %s" % "; ".join(problems))
    runner, source = _runner_of(cfg, os.path.dirname(title))
    below = os.path.relpath(os.path.dirname(slot), title)

    def fill(temporary):
        for info in (slot_info, player_info):
            _copy_tree(info["dir"], os.path.join(temporary, TITLE_ID, below, info["container"], info["version"]))
        found = check_save_tree(temporary, "own")
        if found:
            raise SaveError("the copy is not a usable save: %s" % "; ".join(found))
        return {"schema": SAVE_SCHEMA, "kind": "own", "title": slot_info["title"], "utc": slot_info["utc"],
                "autosave": is_autosave(slot_info["name"], slot_info["title"]),
                "slot": {"container": slot_info["container"], "version": slot_info["version"]},
                "player": {"container": player_info["container"], "version": player_info["version"]},
                "source": {"data_folder": os.path.dirname(title), "runner": runner, "kind": source},
                "created_utc": _utc_now(), "sha256": tree_sha256(temporary), "hash_method": HASH_METHOD}

    return _store(cfg, "save", fill, "own")


def kind_words(kind):
    """The kind of a save snapshot as the pages say it."""
    return "ready-made" if kind == "bundled" else kind


def bundled_pin(data=None):
    """The pin of the ready-made benchmark save ({version, url, sha256, bytes, tree_sha256, title}), or None when
    this build names none or its pin is not complete."""
    try:
        if data is None:
            from . import pins
            data = pins.load()
        entry = data.get("benchmark_save") if isinstance(data, dict) else None
    except Exception:                   # no pins in this build: there is no ready-made save to offer
        return None
    if not isinstance(entry, dict):
        return None
    for key in ("url", "sha256", "tree_sha256"):
        if not isinstance(entry.get(key), str) or not entry[key]:
            return None
    if not str(entry["url"]).startswith("https://github.com/"):
        return None
    return dict(entry)


def bundled_status(cfg, data=None):
    """What the setup shows about the ready-made save: {"available", "version", "title", "bytes", "installed"
    (the id of the snapshot made from it, or None), "reason"}."""
    pin = bundled_pin(data)
    if pin is None:
        return {"available": False, "version": None, "title": None, "bytes": None, "installed": None,
                "reason": "this build of rbench names no ready-made save"}
    installed = None
    try:
        for record in list_snapshots(cfg, "save"):
            if record.get("kind") == "bundled" and record.get("sha256") == pin["tree_sha256"]:
                installed = record.get("id")
    except Exception:
        installed = None
    return {"available": True, "version": pin.get("version"), "title": pin.get("title"), "bytes": pin.get("bytes"),
            "installed": installed, "reason": None}


def unpack_bundled_save(zip_path, target, tree_sha256):
    """Unpack the ready-made save's zip into `target` (which then holds 7952987A) and check it: only the files of
    a save tree, each of a sane size, and the tree's hash the pinned one. SaveError says what is wrong."""
    import zipfile
    try:
        archive = zipfile.ZipFile(zip_path)
    except (OSError, zipfile.BadZipFile) as error:
        raise SaveError("the ready-made save cannot be opened: %s" % error)
    with archive:
        members = [info for info in archive.infolist() if not info.filename.endswith("/")]
        if len(members) > BUNDLED_MAX_FILES:
            raise SaveError("the ready-made save holds %d files; a save holds a handful" % len(members))
        kept = 0
        for info in members:
            name = info.filename
            if name == BUNDLED_MANIFEST:
                continue
            if not BUNDLED_MEMBER.match(name):
                raise SaveError("the ready-made save holds %r, which is no file of a save" % name)
            if info.file_size > BUNDLED_MAX_FILE:
                raise SaveError("the ready-made save's %s is %d bytes; no save file is that large" % (
                    name, info.file_size))
            path = os.path.join(target, *name.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with archive.open(info) as reader, open(path, "xb") as writer:
                shutil.copyfileobj(reader, writer)
            kept += 1
    if not kept:
        raise SaveError("the ready-made save holds no save file")
    found = tree_sha256_of(target)
    if found != str(tree_sha256).lower():
        raise SaveError("the ready-made save is not the one this rbench pins (its files hash to %s, the pin says "
                        "%s)" % (found[:12], str(tree_sha256)[:12]))
    problems = check_save_tree(target, "own")
    if problems:
        raise SaveError("the ready-made save is not a usable save: %s" % "; ".join(problems))


def tree_sha256_of(folder):
    """tree_sha256 of a folder that holds 7952987A (the name the callers of the bundled save read better)."""
    return tree_sha256(folder)


def install_bundled_save(cfg, progress=None, cancel=None, download=None, pin=None):
    """Download the pinned ready-made benchmark save (only on the user's request), check the zip and its files
    against the pin, and keep it as a snapshot of kind "bundled". download replaces fetch.download (tests, fake
    mode); pin replaces the build's own. Returns the snapshot's record; SaveError when anything does not fit."""
    pin = pin if pin is not None else bundled_pin()
    if pin is None:
        raise SaveError("this build of rbench names no ready-made save")
    if download is None:
        from . import fetch
        download = fetch.download
    root = _kind_dir(cfg, "save")
    os.makedirs(root, exist_ok=True)
    work = os.path.join(root, ".download-%s" % secrets.token_hex(4))
    try:
        os.makedirs(work)
        try:
            fetched = download(pin["url"], work, expected_size=pin.get("bytes"), expected_sha256=pin["sha256"],
                               allowed_hosts=BUNDLED_HOSTS, progress=progress, cancel=cancel)
        except SaveError:
            raise
        except Exception as error:
            if type(error).__name__ in ("Cancelled", "KeyboardInterrupt"):
                raise
            raise SaveError("the ready-made save could not be downloaded: %s" % error)
        zip_path = fetched["path"] if isinstance(fetched, dict) else fetched
        if hosts.sha256_file(zip_path) != str(pin["sha256"]).lower():
            raise SaveError("the downloaded save does not match its pin")

        def fill(temporary):
            unpack_bundled_save(zip_path, temporary, pin["tree_sha256"])
            slot = [path for path in containers_in(title_dir(temporary)) if SLOT.match(container_name(path)[0])][0]
            player = [path for path in containers_in(title_dir(temporary)) if container_name(path)[0] == PLAYER][0]
            slot_info, player_info = check_container(slot), check_container(player)
            return {"schema": SAVE_SCHEMA, "kind": "bundled", "title": slot_info["title"], "utc": slot_info["utc"],
                    "autosave": False,
                    "slot": {"container": slot_info["container"], "version": slot_info["version"]},
                    "player": {"container": player_info["container"], "version": player_info["version"]},
                    "source": {"kind": "bundled", "version": pin.get("version"), "url": pin["url"]},
                    "created_utc": _utc_now(), "sha256": tree_sha256(temporary), "hash_method": HASH_METHOD}

        return _store(cfg, "save", fill, "bundled")
    finally:
        if os.path.isdir(work):
            _remove_tree(work)


CONSTRUCTED_PACK = (("SARC0000~0c0c0c0c0c0c0c0c", "v1", "Ready-made - Open World", 1792000000,
                     b"constructed slot of the ready-made save's stand-in\n" * 16),
                    ("Player~0d0d0d0d0d0d0d0d", "v1", "Player", 1792000000,
                     b"constructed player record of the ready-made save's stand-in\n" * 12))


def constructed_pack(folder):
    """A stand-in for the ready-made save's download, for fake mode and tests: a zip in `folder` with constructed
    containers (write_container), and the pin that fits it. Returns (pin, download), where download has
    fetch.download's shape and "downloads" that zip. Nothing of a real save or of the network is used."""
    import zipfile
    os.makedirs(folder, exist_ok=True)
    tree = os.path.join(folder, "tree")
    if os.path.isdir(tree):
        _remove_tree(tree)
    user = os.path.join(tree, TITLE_ID, *CONSTRUCTED_USER)
    for container, version, title, seconds, payload in CONSTRUCTED_PACK:
        write_container(os.path.join(user, container), version, title, seconds, payload)
    zip_path = os.path.join(folder, "constructed-save.zip")
    names = []
    for parent, _folders, files in os.walk(os.path.join(tree, TITLE_ID)):
        names += [os.path.join(parent, name) for name in files]
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(zipfile.ZipInfo(BUNDLED_MANIFEST, (2026, 1, 1, 0, 0, 0)), "{}\n")
        for path in sorted(names):
            member = os.path.relpath(path, tree).replace(os.sep, "/")
            with open(path, "rb") as handle:
                archive.writestr(zipfile.ZipInfo(member, (2026, 1, 1, 0, 0, 0)), handle.read())
    pin = {"version": 0, "title": CONSTRUCTED_PACK[0][2], "bytes": os.path.getsize(zip_path),
           "url": "https://github.com/example/constructed/raw/0/constructed-save.zip",
           "sha256": hosts.sha256_file(zip_path), "tree_sha256": tree_sha256(tree)}

    def download(url, dest_dir, expected_size=None, expected_sha256=None, allowed_hosts=(), progress=None,
                 cancel=None, **_more):
        target = os.path.join(dest_dir, os.path.basename(zip_path))
        shutil.copyfile(zip_path, target)
        if progress is not None:
            progress(bytes=os.path.getsize(target), total=os.path.getsize(target))
        return {"path": target, "sha256": hosts.sha256_file(target), "bytes": os.path.getsize(target), "url": url,
                "final_url": url, "chain": []}

    return pin, download


def snapshot_profile(cfg, data_folder):
    """Snapshot the settings profile container of a data folder (data_folder may also name the container), its
    newest version. Returns {"id", "sha256", "version", "format", "motion_blur", "sharpen", ...}."""
    from . import datadir
    if container_name(data_folder) and container_name(data_folder)[0] == PROFILE:
        candidates = [os.path.normpath(data_folder)]
    else:
        candidates = [path for path in containers_in(title_dir(data_folder)) if container_name(path)[0] == PROFILE]
    if not candidates:
        raise SaveError("no %s~ container in %s: start the game once in a runner (\"Play once\") and accept its "
                        "first screens" % (PROFILE, title_dir(data_folder)))
    infos = sorted(((check_container(path), path) for path in candidates),
                   key=lambda pair: (pair[0]["utc"] or "", int(pair[0]["version"][1:]) if pair[0]["version"]
                                     else -1), reverse=True)
    info, container = infos[0]
    profile = read_profile(container)
    if profile["problems"]:
        raise SaveError("the settings profile %s is not usable: %s" % (container, "; ".join(profile["problems"])))
    runner, source = _runner_of(cfg, _folder_of(container) or data_folder)

    def fill(temporary):
        target = os.path.join(temporary, info["container"])
        _copy_tree(info["dir"], os.path.join(target, info["version"]))
        copied = read_profile(target)
        if copied["problems"]:
            raise SaveError("the copy is not a usable profile: %s" % "; ".join(copied["problems"]))
        return {"schema": PROFILE_SCHEMA, "kind": "profile", "container": info["container"],
                "version": info["version"], "format": profile["format"], "motion_blur": profile["motion_blur"],
                "sharpen": profile["sharpen"], "utc": info["utc"],
                "source": {"data_folder": _folder_of(container), "runner": runner, "kind": source},
                "created_utc": _utc_now(), "sha256": datadir.digest(datadir.container_files(target)),
                "hash_method": PROFILE_HASH_METHOD}

    return _store(cfg, "profile", fill, "profile")


def load_snapshot(cfg, what, snapshot_id):
    """The record of a snapshot with "dir" added. SaveError when it does not exist or cannot be read."""
    if not isinstance(snapshot_id, str) or not re.fullmatch(r"[a-z]+-[0-9a-f]{12}", snapshot_id):
        raise SaveError("not a snapshot id: %r" % (snapshot_id,))
    folder = os.path.join(_kind_dir(cfg, what), snapshot_id)
    try:
        with open(os.path.join(folder, _record_name(what)), "r", encoding="utf-8") as handle:
            record = json.load(handle)
    except (OSError, ValueError) as error:
        raise SaveError("the %s snapshot %s cannot be read: %s" % (what, snapshot_id, error))
    if not isinstance(record, dict) or record.get("id") != snapshot_id:
        raise SaveError("the %s snapshot %s has a broken record" % (what, snapshot_id))
    record["dir"] = folder
    return record


def snapshot_container(record):
    """The container folder of a profile snapshot."""
    return os.path.join(record["dir"], record["container"])


def verify_snapshot(record):
    """Problems of a snapshot against its record (its files hashed again); empty when intact."""
    folder = record.get("dir")
    if not folder or not os.path.isdir(folder):
        return ["the snapshot's folder is missing: %s" % folder]
    if record.get("schema") == PROFILE_SCHEMA:
        from . import datadir
        container = snapshot_container(record)
        if not os.path.isdir(container):
            return ["the profile snapshot lacks its container %s" % container]
        now = datadir.digest(datadir.container_files(container))
    else:
        now = tree_sha256(folder)
    if now != record.get("sha256"):
        return ["the snapshot %s was changed after it was taken (its sha256 differs from its record)"
                % record.get("id")]
    return []


def list_snapshots(cfg, what):
    """Every readable snapshot of one kind ("save" or "profile"), newest first."""
    found = []
    for folder in _subfolders(_kind_dir(cfg, what)):
        name = os.path.basename(folder)
        if name.startswith("."):
            continue
        try:
            found.append(load_snapshot(cfg, what, name))
        except SaveError:
            continue
    found.sort(key=lambda record: record.get("created_utc") or "", reverse=True)
    return found


def active(cfg):
    """The snapshots in use: {"save": record or None, "profile": record or None}, from the settings' save.active
    and profile.active. SaveError when an active id names a snapshot that is missing or broken."""
    result = {}
    for what in ("save", "profile"):
        section = (cfg or {}).get(what)
        snapshot_id = section.get("active") if isinstance(section, dict) else None
        result[what] = load_snapshot(cfg, what, snapshot_id) if snapshot_id else None
    return result


def set_active(cfg, what, snapshot_id, persist=True):
    """Make a snapshot (or None) the active one in cfg; with persist, also in the settings file when cfg came from
    one (config.save_cfg_settings, WP-A). Returns True when it was saved to the file."""
    if snapshot_id is not None:
        load_snapshot(cfg, what, snapshot_id)
    section = cfg.get(what) if isinstance(cfg.get(what), dict) else {}
    section["active"] = snapshot_id
    cfg[what] = section
    saver = getattr(config, "save_cfg_settings", None)
    if persist and saver is not None and cfg.get("_settings_path"):
        saver(cfg, {what: {"active": snapshot_id}})
        return True
    return False
