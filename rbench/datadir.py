# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The data folder of one run: a fresh copy of the benchmark save, and the
game's settings profile container beside it.

Both come from the user's snapshots (rbench.save, design 3.9 and 3.10): the
settings' save.active and profile.active. Without the container the game shows
its first-run setup (terms, brightness), and the harness's accept presses would
click through it blindly. They are the user's own data: they never enter the
repository.

    <data>\\snapshots\\saves\\<id>\\7952987A\\saves\\<user>\\<scid>\\{SARC000N~..., Player~...}
    <data>\\snapshots\\profiles\\<id>\\SettingsProfileSettings~<id>\\<version>\\...
    <run>\\data\\7952987A\\saves\\<user>\\<scid>\\SettingsProfileSettings~<id>\\<version>\\...

A run says how it starts (STARTS). "save" is the above. "new_game" is a flight that starts a new game by itself:
no save is read, copied or needed, and the folder holds the container alone, at the place it has beside a save.
Without a container it holds nothing but the title folder, where the caller writes settings.ini.

The save's hash is rbench's tree hash of the copied 7952987A folder (equal to
the snapshot's); the container's hash is digest(): SHA-256 over the lines
"<path>\\t<size>\\t<sha256>\\n" of its files, paths relative to the container
folder ("v8/0"), sorted.

When no profile snapshot is active, an older setup's copy of the container in
<work_dir>\\vendor\\profile is still used (with its manifest when there is one).
"""
import json
import os
import shutil

from . import config, hosts, runners

CONTAINER_PREFIX = "SettingsProfileSettings~"
# Where the benchmark save keeps its containers; used when the copied save
# does not show it by itself.
SAVE_USER_DIR = os.path.join("0009000000000001", "00000000-0000-0000-0000-00007952987a")
_SEARCH_DEPTH = 6
# How a run starts: from a copy of the benchmark save, or as a new game without one.
STARTS = ("save", "new_game")


class DataError(Exception):
    pass


def profile_root(cfg):
    """An older setup's copy of the container: <work_dir>\\vendor\\profile (read when no snapshot is active)."""
    return os.path.join(config.vendor_dir(cfg), "profile")


def find_containers(root):
    """Every SettingsProfileSettings~ folder below root (not inside one another), sorted."""
    found = []
    base_depth = root.rstrip("\\/").count(os.sep)
    for folder, dirs, _ in os.walk(root):
        if folder.count(os.sep) - base_depth >= _SEARCH_DEPTH:
            dirs[:] = []
            continue
        dirs.sort()
        for name in list(dirs):
            if name.startswith(CONTAINER_PREFIX):
                found.append(os.path.join(folder, name))
                dirs.remove(name)
    return sorted(found)


def container_files(container):
    """{path from the container's name on, with forward slashes: (size, sha256)}."""
    parent = os.path.dirname(container)
    files = {}
    for folder, _, names in os.walk(container):
        for name in names:
            full = os.path.join(folder, name)
            files[os.path.relpath(full, parent).replace("\\", "/")] = (
                os.path.getsize(full), hosts.sha256_file(full))
    return files


# The older private names, which other modules and tests still call.
_find_containers = find_containers
_container_files = container_files


def _normalise(relative):
    """A recorded path reduced to the part from the container's name on, or None."""
    text = str(relative).replace("\\", "/")
    at = text.find(CONTAINER_PREFIX)
    return text[at:] if at >= 0 else None


def _recorded_files(cfg):
    """What an older setup recorded about the container in vendor\\profile: {normalised path: {"size",
    "sha256"}}, read loosely from vendor\\profile\\manifest.json: a "profile" section with "files", or entries of
    "files" under "profile/"."""
    recorded = {}

    def take(files):
        if not isinstance(files, dict):
            return
        for name, entry in files.items():
            key = _normalise(name)
            if key and isinstance(entry, dict):
                recorded[key] = entry

    try:
        with open(os.path.join(profile_root(cfg), "manifest.json"), "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError):
        return recorded
    if not isinstance(manifest, dict):
        return recorded
    section = manifest.get("profile") or manifest.get("profile_container")
    if isinstance(section, dict):
        take(section.get("files"))
    files = manifest.get("files")
    if isinstance(files, dict):
        take({name: entry for name, entry in files.items()
              if str(name).replace("\\", "/").startswith("profile/")})
    return recorded


def digest(files):
    """The container's hash from {path from the container's name on: (size, sha256)}."""
    return hosts.tree_digest([(path.partition("/")[2], size, sha) for path, (size, sha) in files.items()])


def _below_title(container, root):
    """Where the container belongs below the run's title folder
    ("saves/<user>/<save>/SettingsProfileSettings~..."), when the vendor folder
    keeps it at that place below a title folder; else None."""
    parts = os.path.relpath(container, root).replace("\\", "/").split("/")
    if len(parts) == 5 and parts[1].lower() == "saves":
        return "/".join(parts[1:])
    return None


def _versions(container):
    """Version folders, oldest first by number (v2 before v10)."""
    names = [name for name in os.listdir(container) if os.path.isdir(os.path.join(container, name))]
    return sorted(names, key=lambda name: (int(name[1:]) if name[:1] == "v" and name[1:].isdigit() else -1, name))


def _chosen_save(cfg, snapshot_id):
    """The record of a save snapshot named by id (not the active one); DataError when it cannot be read."""
    try:
        from . import save
    except ImportError as error:
        raise DataError("the save snapshot %s cannot be used: %s" % (snapshot_id, error))
    try:
        return save.load_snapshot(cfg, "save", snapshot_id)
    except save.SaveError as error:
        raise DataError(str(error))


def _active(cfg, start="save"):
    """save.active(cfg), or ({}, problem) when it cannot be read. For a new game only the active profile is read:
    a save setting that names a missing snapshot must not cost a run that needs no save its container."""
    try:
        from . import save
    except ImportError:
        return {}, None
    try:
        if start == "new_game":
            section = (cfg or {}).get("profile")
            chosen = section.get("active") if isinstance(section, dict) else None
            return {"profile": save.load_snapshot(cfg, "profile", chosen) if chosen else None}, None
        return save.active(cfg) or {}, None
    except Exception as error:          # SaveError: an active id names a missing or broken snapshot
        return {}, str(error)


def _empty_result():
    return {"state": "missing", "detail": "", "dir": None, "name": None, "container": None, "versions": [],
            "files": 0, "sha256": None, "manifest_match": None, "snapshot": None}


def _snapshot_container(record):
    result = _empty_result()
    result["snapshot"] = record.get("id")
    container = os.path.join(record["dir"], str(record.get("container") or ""))
    if not record.get("container") or not os.path.isdir(container):
        result.update(state="bad", detail="the profile snapshot %s lacks its container" % record.get("id"))
        return result
    versions = _versions(container)
    files = container_files(container)
    result.update(dir=container, name=os.path.basename(container), versions=versions, files=len(files))
    if not versions or not files or not os.path.isfile(os.path.join(container, versions[-1], "manifest")):
        result.update(state="bad", detail="the profile snapshot %s holds no complete version folder"
                      % record.get("id"))
        return result
    result["sha256"] = digest(files)
    if result["sha256"] != record.get("sha256"):
        result.update(state="bad", manifest_match=False,
                      detail="the profile snapshot %s was changed after it was taken" % record.get("id"))
        return result
    result.update(state="ok", manifest_match=True, detail="profile snapshot %s: %s, %s, %d files" % (
        record.get("id"), result["name"], "/".join(versions), len(files)))
    return result


def find_container(cfg, start="save"):
    """The settings profile container a run copies: the active profile snapshot (settings profile.active), else an
    older setup's copy in vendor\\profile. {"state": "ok" | "unlisted" | "missing" | "bad", "detail", "dir",
    "name", "container", "versions", "files", "sha256", "manifest_match", "snapshot"}. Reads only.

    start "new_game": the answer for a run that copies no save. It is the same answer, except that an active save
    that cannot be read is not looked at (for a save start it makes the answer "bad")."""
    snapshots, problem = _active(cfg, start)
    if problem:
        result = _empty_result()
        result.update(state="bad", detail=problem)
        return result
    if snapshots.get("profile"):
        return _snapshot_container(snapshots["profile"])
    root = profile_root(cfg)
    result = _empty_result()
    containers = find_containers(root) if os.path.isdir(root) else []
    if not containers:
        result["detail"] = ("no settings profile is chosen: take a snapshot of the profile in rbench's setup "
                            "(the game's %s* folder in a runner's data folder)" % CONTAINER_PREFIX)
        return result
    if len(containers) > 1:
        result.update(state="bad", detail="more than one profile container in %s: %s" % (
            root, ", ".join(os.path.basename(path) for path in containers)))
        return result
    container = containers[0]
    versions = _versions(container)
    files = container_files(container)
    result.update(dir=container, name=os.path.basename(container), versions=versions, files=len(files),
                  container=_below_title(container, root))
    if not versions or not files:
        result.update(state="bad", detail="the profile container %s holds no version folder with files" % container)
        return result
    if not os.path.isfile(os.path.join(container, versions[-1], "manifest")):
        result.update(state="bad", detail="the profile container's newest version %s has no manifest file"
                      % os.path.join(container, versions[-1]))
        return result
    result["sha256"] = digest(files)
    recorded = _recorded_files(cfg)
    if not recorded:
        result.update(state="unlisted", detail="%s (%d files) is not listed in a manifest" % (
            container, len(files)))
        return result
    current = {path: {"size": size, "sha256": sha} for path, (size, sha) in files.items()}
    differ = sorted(path for path in set(recorded) | set(current)
                    if path not in recorded or path not in current
                    or recorded[path].get("size") != current[path]["size"]
                    or str(recorded[path].get("sha256", "")).lower() != current[path]["sha256"])
    if differ:
        result.update(state="bad", manifest_match=False,
                      detail="the profile container differs from its manifest: %s (take a new profile snapshot)"
                      % ", ".join(differ))
        return result
    result.update(state="ok", manifest_match=True, detail="%s, %s, %d files, as in its manifest" % (
        container, "/".join(versions), len(files)))
    return result


def user_dir(title_dir):
    """The folder of the copied save that holds its containers (saves\\<user>\\<save>)."""
    saves = os.path.join(title_dir, "saves")
    found = []
    if os.path.isdir(saves):
        for first in sorted(os.listdir(saves)):
            level = os.path.join(saves, first)
            if os.path.isdir(level):
                found += [os.path.join(level, second) for second in sorted(os.listdir(level))
                          if os.path.isdir(os.path.join(level, second))]
    return found[0] if len(found) == 1 else os.path.join(saves, SAVE_USER_DIR)


def _put_save(record, title, data):
    """Copy a save snapshot's 7952987A tree to the run and check the copy against the snapshot's sha256."""
    source = os.path.join(record["dir"], runners.TITLE_ID)
    if not os.path.isdir(source):
        raise DataError("the save snapshot %s lacks its %s folder" % (record.get("id"), runners.TITLE_ID))
    shutil.copytree(source, title)
    # Hashed as copied, before the container, the settings file or the game touch the folder.
    copied = hosts.tree_sha256(data)
    if copied != record.get("sha256"):
        raise DataError("the copy of the save snapshot %s differs from its record (the snapshot was changed after "
                        "it was taken; take it again)" % record.get("id"))
    return copied


def prepare(cfg, run_dir, fake=False, save_snapshot=None, start="save"):
    """Make <run>\\data\\7952987A for one run.

    start "save" (the default): the active save snapshot, then the profile container. save_snapshot: the id of
    the save snapshot to copy instead of the active one (the settings' save.active stays as it is).

    start "new_game": no save. The active save is not read, none is copied and none is needed, in a real run and
    in a fake one alike; the folder gets the profile container only, and without one only the title folder (no
    empty saves folder). A save_snapshot named with it is refused.

    Returns {"save_sha256", "save", "profile", "start"} for run.json. save is {"snapshot", "kind", "title"} of
    the save used, or None; start is the start as given. profile is the container's record with "in_place" true,
    or {"in_place": false, "reason"} when no container could be put in place. Whether a run goes on without one
    is the caller's rule, not this function's (preflight refuses a real run from a save before it gets here).
    Raises DataError when a real run from a save has no usable save, when the save_snapshot named cannot be read,
    or when one is named for a new game; ValueError for a start that is not in STARTS."""
    if start not in STARTS:
        raise ValueError("unknown start %r" % (start,))
    data = os.path.join(run_dir, "data")
    title = os.path.join(data, runners.TITLE_ID)
    save_sha256 = None
    used = None
    if start == "new_game":
        if save_snapshot is not None:
            raise DataError("a flight that starts a new game uses no save: the save snapshot %s cannot be chosen "
                            "for it" % save_snapshot)
        os.makedirs(title)
    else:
        if save_snapshot is not None:
            record = _chosen_save(cfg, save_snapshot)
        else:
            snapshots, problem = _active(cfg)
            if problem:
                raise DataError(problem)
            record = snapshots.get("save")
        if record:
            save_sha256 = _put_save(record, title, data)
            used = {"snapshot": record.get("id"), "kind": record.get("kind"), "title": record.get("title")}
        elif fake:
            os.makedirs(os.path.join(title, "saves"))
        else:
            raise DataError("no benchmark save is chosen: take a snapshot of a manual save in rbench's setup")
    found = find_container(cfg, start)
    if found["state"] not in ("ok", "unlisted"):
        return {"save_sha256": save_sha256, "save": used, "profile": {"in_place": False, "reason": found["detail"]},
                "start": start}
    if found["container"]:
        target = os.path.join(title, found["container"].replace("/", os.sep))
    else:
        target = os.path.join(user_dir(title), found["name"])
    if os.path.exists(target):
        raise DataError("the benchmark save already holds a profile container: %s" % target)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copytree(found["dir"], target)
    copied = digest(container_files(target))
    if copied != found["sha256"]:
        raise DataError("the copied profile container differs from %s" % found["dir"])
    return {"save_sha256": save_sha256, "save": used, "profile": {
        "in_place": True, "container": os.path.relpath(target, title).replace("\\", "/"),
        "name": found["name"], "versions": found["versions"], "files": found["files"], "sha256": copied,
        "manifest_match": found["manifest_match"], "source": found["dir"], "snapshot": found["snapshot"]},
        "start": start}
