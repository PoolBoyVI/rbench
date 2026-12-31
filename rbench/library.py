# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The runner library: the runners the user added and their builds, side by side.

A runner is one entry the user added (a repository or a picked program) with one or more builds: releases, source
builds and picked programs. A repository is on GitHub ("owner/name") or on another site ("host/owner/name", see
github.py). A benchmark picks a build; results name the exact build (design 4, 7.3.6).

    <library>\                                   paths.library_dir(cfg): <data root>\library, movable in Settings
      library.json                               app-library-1: also the runners that were removed
      runners\<runner id>\
        runner.json                              app-runner-1: display name, profile, colour, source, default build
        builds\<build key>\build.json            app-build-1: never changed once written
        builds\<build key>\payload\              the program, shader-replace\, pipeline-lists\, D3D12\, DLLs, licences
        hosts\<build key>-<provider>\            the run copies (rbench.hosts)
        cache\                                   <P>_CACHE_DIR, shared by the runner's builds
        source\  target\  logs\                  source builds: checkout, cargo's target folder, build logs
      downloads\<sha256>.zip                     verified release archives
      staging\<random>\                          work in progress; nothing enters builds\ until it is complete

A runner's own launcher is not in here: it changes what lies beside it, so its copy lies under play\ (launchers.py).

Runner ids are ASCII slugs [a-z0-9-]{1,24} made from the repository's or the program folder's name, unique, and
independent of the display name (which the user may change freely). Build keys: exe-<exe sha256[:12]> (picked),
rel-<tag>-<asset sha256[:8]> (release), src-<commit[:12]>-<flags hash[:6]> (source).

The three ways to add a runner (design 4.1): add_picked (the original folder is only read), list_releases +
add_release (a repository's release: download from GitHub's hosts, or for another site from the hosts the user agreed
to, and from no other; checked against GitHub's SHA-256 and the release's checksum file, unpacked safely, only the
runner's files kept), plan_source + add_source (rbench.source_build). Every
long action takes progress= (called with task_progress fields: bytes, total, compiled, line) and cancel= (a
threading.Event); a cancelled or failed add leaves nothing in builds\.

Removing builds, runners, caches, what a failed source build left (source_leftovers) and moved data folders uses the
Recycle Bin (least destructive), never a plain delete, and never anything outside the library but the launcher that goes
with its runner. Errors are LibraryError subclasses whose str() is a plain sentence and whose .code is the API's error
code (refused, busy, not_found, invalid). Standard library only.
"""
import contextlib
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import threading
import time

from . import elevate, events, fetch, fileio, github, inspect_exe, paths, runtimes, unpack, winutil

LIBRARY_SCHEMA = "app-library-1"
RUNNER_SCHEMA = "app-runner-1"
BUILD_SCHEMA = "app-build-1"
RUNNER_ID = re.compile(r"^[a-z0-9-]{1,24}$")
BUILD_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
SHADER_REPLACE = "shader-replace"
PIPELINE_LISTS = "pipeline-lists"
D3D12_FOLDER = "D3D12"
D3D12_CORE = "D3D12Core.dll"
# Runner identity colours (design 6): validated for colour-vision deficiency on the dark surface, assigned once in
# this order and kept.
PALETTE = ("#338ced", "#e76624", "#00a888")
EXTRA_COLORS = ("#c46fd6", "#c9a227", "#e05d8b")        # beyond three runners; not validated for CVD
# Folder names that say nothing about the runner (a picked program in a cargo output folder).
GENERIC_FOLDERS = {"release", "debug", "bin", "target", "x86_64-pc-windows-msvc", "build", "dist", "out", "x64",
                   "win64", "windows", "program files", "downloads", "desktop", "documents"}
# A folder that only names a version ("v1.0.1", "versions", "current") names no runner: the next one up does.
VERSION_FOLDER = re.compile(r"(?i)^(v?\d+([._-]\d+)*|versions?|current|latest|app)$")
DLL_NAMES = re.compile(r"(?i)^(sdl3|msvcp140(_[a-z0-9_]+)?|vcruntime140(_1)?|concrt140|vccorlib140)\.dll$")
LICENCE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|credits|notice|third[-_]party[-_]notices)([-_.][^\\/]*)?$")
LICENCE_FOLDERS = ("licenses", "licences", "LICENSES")
# Beside a picked program, these change what the runner does; they are never copied (design 6.2).
STRAY_ITEMS = ("mods", "data", "cache", "birch.env", "xinput1_4.dll")
VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"
UPDATE_EVERY_S = 6 * 3600
# A look at a runner from a release when its site names no newest one: whether there is an update is not known then.
# The site's name stands before it.
NO_NEWEST = (" names no newest release, which happens when an author publishes only pre-releases. To see those, "
             "use Add runner, Download release, and switch on Include pre-releases")
MAX_DISPLAY_NAME = 80
NVPROFILE_TIMEOUT_S = 120
# 2 has two meanings that rbench cannot tell apart: the runner's own "needs administrator rights", and the answer
# of a build whose command line does not know the command at all. Its sentence must be true of both.
NVPROFILE_TEXT = {
    0: ("set", "The NVIDIA profile for this build is set; its next start uses it."),
    1: ("failed", "The runner could not set the NVIDIA profile (it reported a failure). You can go on without it, but "
                  "the runner may be slower or crash."),
    2: ("needs_admin", "The runner did not set the NVIDIA profile: it says it needs administrator rights, or this "
                       "build does not know the command; nothing was changed."),
    3: ("nothing_to_do", "Nothing to do: the NVIDIA profile was already set, or this PC has no NVIDIA driver."),
}
# "<runner> nvprofile --check", for a program whose own help names it: whether the profile is set. Any other exit code
# is no answer.
NVPROFILE_LOOK_TIMEOUT_S = 15
NVPROFILE_LOOK = {
    0: ("set", "The runner says that its NVIDIA profile is set already: nothing was changed, and no administrator "
               "rights were needed."),
    3: ("nothing_to_do", "Nothing to do: the runner finds no NVIDIA driver settings on this PC."),
    4: ("unset", "The runner says that its NVIDIA profile is not set."),
}

_lock = threading.RLock()
_nvprofile_lock = threading.Lock()      # held while "Apply NVIDIA profile" runs
_active = {}                   # additions in progress in this process: {token: what}


# ---------------------------------------------------------------- errors

class LibraryError(Exception):
    """A library action that cannot be done. str() is a plain sentence; .code is the API's error code."""
    code = "invalid"

    def __str__(self):
        return str(self.args[0]) if self.args else self.__class__.__name__


class Refused(LibraryError):
    code = "refused"


class Busy(LibraryError):
    code = "busy"


class Ambiguous(LibraryError):
    """Several equally good choices (assets of a release, runner programs in a zip): the user picks one."""
    code = "invalid"

    def __init__(self, message, choices):
        super().__init__(message)
        self.choices = list(choices)


class FilesElsewhere(Refused):
    """A release without files whose text links to them on another site. question: what the page offers, one press to
    look there."""

    def __init__(self, message, there):
        super().__init__(message)
        self.question = {"elsewhere": there}


class RuntimeNeeded(Refused):
    """A build needs a further Direct3D 12 runtime (runtimes.further) whose download the user has not agreed to: its
    card started it without a word about that. question: what the page asks with, and what it then sends again."""

    def __init__(self, words, again):
        super().__init__("%s You have not agreed to that yet, so nothing was added. Start it again and rbench asks you"
                         % words)
        self.question = {"runtime": words, "again": again}


class UnknownRunner(LibraryError, KeyError):
    code = "not_found"


class UnknownBuild(LibraryError, KeyError):
    code = "not_found"


Cancelled = fetch.Cancelled


def _report(progress, **fields):
    if progress is not None:
        progress(**{key: value for key, value in fields.items() if value is not None})


def _check_cancel(cancel):
    fetch.check_cancel(cancel)


# ---------------------------------------------------------------- where things are

def library_dir(cfg):
    """The library folder: the settings key library_dir, else <data root>\\library (paths.library_dir, design
    7.3.1)."""
    return paths.library_dir(cfg)


def runs_dir(cfg):
    return paths.runs_dir(cfg)


def data_root(cfg):
    """The data root of cfg (its work_dir, else paths.data_root()): where the live-run locks and settings.json are,
    also when the library or the runs folder was moved elsewhere."""
    return (cfg or {}).get("work_dir") or paths.data_root()


def runners_root(cfg):
    return os.path.join(library_dir(cfg), "runners")


def check_runner_id(runner_id):
    if not isinstance(runner_id, str) or not RUNNER_ID.match(runner_id):
        raise UnknownRunner("no runner %r in the library (runner ids are a-z, 0-9 and -)" % (runner_id,))
    return runner_id


def check_build_key(key):
    if not isinstance(key, str) or not BUILD_KEY.match(key) or key in (".", ".."):
        raise UnknownBuild("no build %r (build keys are A-Z, a-z, 0-9, ., _ and -)" % (key,))
    return key


def runner_dir(cfg, runner_id):
    """<library>\\runners\\<id> (for "Open folder")."""
    return os.path.join(runners_root(cfg), check_runner_id(runner_id))


def builds_dir(cfg, runner_id):
    return os.path.join(runner_dir(cfg, runner_id), "builds")


def build_dir(cfg, runner_id, key):
    return os.path.join(builds_dir(cfg, runner_id), check_build_key(key))


def payload_dir(cfg, runner_id, key):
    return os.path.join(build_dir(cfg, runner_id, key), "payload")


def hosts_dir(cfg, runner_id):
    return os.path.join(runner_dir(cfg, runner_id), "hosts")


def cache_dir(cfg, runner_id):
    return os.path.join(runner_dir(cfg, runner_id), "cache")


def source_dir(cfg, runner_id):
    return os.path.join(runner_dir(cfg, runner_id), "source")


def target_dir(cfg, runner_id):
    return os.path.join(runner_dir(cfg, runner_id), "target")


def logs_dir(cfg, runner_id):
    return os.path.join(runner_dir(cfg, runner_id), "logs")


def downloads_dir(cfg):
    return os.path.join(library_dir(cfg), "downloads")


def staging_dir(cfg):
    return os.path.join(library_dir(cfg), "staging")


def new_staging(cfg):
    """A fresh folder under <library>\\staging for work in progress."""
    folder = os.path.join(staging_dir(cfg), secrets.token_hex(6))
    os.makedirs(folder)
    return folder


def remove_staging(cfg, folder):
    """Remove a staging folder (only one inside <library>\\staging), retrying briefly for a virus scanner."""
    if not folder or not winutil.path_is_under(folder, staging_dir(cfg)):
        return
    for _attempt in range(20):
        try:
            shutil.rmtree(folder, onexc=_clear_readonly)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.1)
    shutil.rmtree(folder, ignore_errors=True)


def _clear_readonly(function, path, _info):
    try:
        os.chmod(path, stat.S_IWRITE)
        function(path)
    except OSError:
        pass


# ---------------------------------------------------------------- records

def _now():
    return winutil.utc_iso()


def read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("%s does not hold a JSON object" % path)
    return data


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = "%s.%s.tmp" % (path, secrets.token_hex(4))
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1, sort_keys=False)
    fileio.replace(temporary, path)


def ensure_library(cfg):
    """Create the library folder and its library.json on first use."""
    root = library_dir(cfg)
    record = os.path.join(root, "library.json")
    if not os.path.isfile(record):
        from . import __version__
        write_json(record, {"schema": LIBRARY_SCHEMA, "app_version": __version__, "created_utc": _now()})
    return root


def removed_runners(cfg):
    """{id: {"name", "repo", "path", "programs", "nvprofile"}} of the runners that were removed (library.json);
    programs: the SHA-256 of the program of each build. Their runs, saves and settings stay and name them by the id: it
    stays theirs (new_runner_id), and the name they had is still known."""
    try:
        found = read_json(os.path.join(library_dir(cfg), "library.json")).get("removed")
    except (OSError, ValueError):
        return {}
    return {runner_id: was for runner_id, was in found.items() if isinstance(was, dict)} \
        if isinstance(found, dict) else {}


def _keep_removed(cfg, record):
    path = os.path.join(ensure_library(cfg), "library.json")
    try:
        found = read_json(path)
    except ValueError:
        found = {"schema": LIBRARY_SCHEMA}
    source, removed = record.get("source") or {}, removed_runners(cfg)
    before = removed.get(record["id"]) or {}            # its address stays known when its program was picked since
    for build in list_builds(cfg, record["id"]):
        _name_nvprofile(record, build)
    found["removed"] = dict(removed, **{record["id"]: {
        "name": record.get("display_name") or record.get("name") or record["id"],
        "repo": source.get("repo") or before.get("repo"), "path": source.get("original_path") or before.get("path"),
        "nvprofile": record.get("nvprofile"),           # NVIDIA's driver keeps the profiles too
        "programs": [(build.get("exe") or {}).get("sha256") for build in list_builds(cfg, record["id"])]}})
    write_json(path, found)


def _same_project(was, repo, path=None, sha256=None):
    """Whether a removed runner (removed_runners) was made from this repository; where one of the two has none, whether
    it is this program: the one at this path, or the same file in another place (sha256)."""
    if was.get("repo") and repo:
        return str(was["repo"]).casefold() == str(repo).casefold()
    if path and was.get("path") and os.path.normcase(was["path"]) == os.path.normcase(path):
        return True
    return bool(sha256) and sha256 in (was.get("programs") or [])


def get_runner(cfg, runner_id):
    """runner.json of a runner (app-runner-1); UnknownRunner (a KeyError) when there is none."""
    path = os.path.join(runner_dir(cfg, runner_id), "runner.json")
    try:
        record = read_json(path)
    except FileNotFoundError:
        raise UnknownRunner("no runner %r in the library" % runner_id) from None
    except (OSError, ValueError) as error:
        raise UnknownRunner("the record of runner %r cannot be read: %s" % (runner_id, error)) from None
    record["id"] = runner_id
    return record


def _save_runner(cfg, record):
    record = dict(record)
    write_json(os.path.join(runner_dir(cfg, record["id"]), "runner.json"), record)
    return record


def get_build(cfg, runner_id, key):
    """build.json of a build (app-build-1); UnknownBuild (a KeyError) when there is none."""
    path = os.path.join(build_dir(cfg, runner_id, key), "build.json")
    try:
        return read_json(path)
    except FileNotFoundError:
        if not os.path.isdir(runner_dir(cfg, runner_id)):
            raise UnknownRunner("no runner %r in the library" % runner_id) from None
        raise UnknownBuild("runner %s has no build %s" % (runner_id, key)) from None
    except (OSError, ValueError) as error:
        raise UnknownBuild("the record of build %s of %s cannot be read: %s" % (key, runner_id, error)) from None


def list_builds(cfg, runner_id):
    """The builds of a runner, newest first."""
    folder = builds_dir(cfg, runner_id)
    found = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not BUILD_KEY.match(name):
            continue
        try:
            found.append(get_build(cfg, runner_id, name))
        except LibraryError:
            continue
    found.sort(key=lambda build: (build.get("added_utc") or "", build.get("key") or ""), reverse=True)
    return found


def default_build(cfg, runner_id):
    """The runner's default build key: the one the user set, else the newest; None without builds."""
    record = get_runner(cfg, runner_id)
    keys = [build["key"] for build in list_builds(cfg, runner_id)]
    chosen = record.get("default_build")
    if chosen in keys:
        return chosen
    return keys[0] if keys else None


def runner_ids(cfg):
    root = runners_root(cfg)
    if not os.path.isdir(root):
        return []
    return sorted(name for name in os.listdir(root)
                  if RUNNER_ID.match(name) and os.path.isfile(os.path.join(root, name, "runner.json")))


def program_names(cfg):
    """The file names, in lower case, of the programs of all builds. Every benchmark asks for them (runone.
    blocking_names), so a library that is damaged raises nothing here: what cannot be read is left out."""
    names = set()
    try:
        ids = runner_ids(cfg)
    except Exception:
        ids = []
    for runner_id in ids:
        try:
            names.update(build["exe"]["name"].lower() for build in list_builds(cfg, runner_id))
        except Exception:                               # takes no other runner's names away
            continue
    return names


def find_runner_by_repo(cfg, repo):
    """The id of the runner made from this repository (compared without case), or None."""
    wanted = str(repo or "").casefold()
    for runner_id in runner_ids(cfg):
        try:
            record = get_runner(cfg, runner_id)
        except LibraryError:
            continue
        if str((record.get("source") or {}).get("repo") or "").casefold() == wanted and wanted:
            return runner_id
    return None


def _folder_bytes(folder):
    total = 0
    stack = [folder]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _nvprofile_entry(record, key):
    """What runner.json holds of a build's NVIDIA profile; {} for nothing, and for what is no entry."""
    known = record.get("nvprofile")
    entry = known.get(key) if isinstance(known, dict) else None
    return entry if isinstance(entry, dict) else {}


def _nvprofile_last(record, build, builds):
    """What is known of a build's NVIDIA profile now: its own entry, or a newer one that says otherwise, of another
    build of the runner whose program has the same file name, also of one that was removed (_name_nvprofile); "with" is
    that build's label then. The driver keeps the profile under the program's file name, whatever its folder, so the
    newest answer for the name counts."""
    def name(item):
        return str((item.get("exe") or {}).get("exe_name") or "").casefold()

    own = _nvprofile_entry(record, build["key"])
    found, kept, there = [own], record.get("nvprofile"), {other["key"] for other in builds}
    for other in builds + [dict(_nvprofile_entry(record, key), key=key) for key in (
            kept if isinstance(kept, dict) else ()) if key not in there]:
        entry = _nvprofile_entry(record, other["key"])
        if other["key"] != build["key"] and name(other) and name(other) == name(build) \
                and entry.get("state") in ("set", "unset"):
            found.append(dict(entry, **{"with": other.get("label") or other["key"]}))
    def when(entry):
        return "" if entry.get("state") in (None, "declined") else str(entry.get("utc") or "")

    last = max(found, key=when)
    return own if last.get("state") == own.get("state") else last


def _name_nvprofile(record, build):
    """Keep the label and the program's name of a build that is removed with what is known of its NVIDIA profile: the
    driver has the profile under that name still, also for the builds that stay."""
    _nvprofile_entry(record, build["key"]).update(
        label=build.get("label"), exe={"exe_name": (build.get("exe") or {}).get("exe_name")})


def _nvprofile_command(cfg, record, build):
    """Whether the build's program has the command nvprofile. The record of a build that was added before rbench looked
    for nvprofile_check also counts a source file's name, and build.json never changes: its program is read once, and
    runner.json nvprofile_command keeps the answer."""
    exe, key = build.get("exe") or {}, build["key"]
    features, known = exe.get("features") or {}, record.get("nvprofile_command")
    if not features.get("nvprofile") or "nvprofile_check" in features:
        return bool(features.get("nvprofile"))
    if isinstance(known, dict) and key in known:
        return bool(known[key])
    found = inspect_exe.says(os.path.join(payload_dir(cfg, record["id"], key), str(exe.get("exe_name"))), "nvprofile")
    if found is not None:
        with _lock, contextlib.suppress(LibraryError, OSError):         # else it is read again the next time
            now = get_runner(cfg, record["id"])
            known = now.get("nvprofile_command")
            now["nvprofile_command"] = dict(known if isinstance(known, dict) else {}, **{key: found})
            _save_runner(cfg, now)
    return bool(found)


def _nvprofile_hint(cfg, record, build, builds):
    """What to say before a start of this build on an NVIDIA card, or None: its program has the command nvprofile, and
    the profile was never applied for the build or the runner said last that it was not set. After another answer
    nothing is said again: the runner's card has it."""
    own, last = _nvprofile_entry(record, build["key"]), _nvprofile_last(record, build, builds)
    if last.get("state") != "unset" and own.get("state") not in (None, "declined", "unset") \
            or not _nvprofile_command(cfg, record, build):
        return None
    if last.get("state") == "set":
        first = ("The runner's NVIDIA profile was last set with %s. NVIDIA's driver keeps it under the program's file "
                 "name, which is the same here: it should still hold, but another build can ask for more."
                 % last["with"])
    else:
        first = " ".join([
            "When rbench last asked the runner, it said that its NVIDIA profile was not set."
            if last.get("state") == "unset" else "rbench has not set the runner's NVIDIA profile for this build.",
            "It gives the runner more of the driver's memory for shaders. Without it a runner can be slower or crash, "
            "and some open a box about it at their first start."])
    return first + " \"Apply NVIDIA profile\" sets it: Windows asks once for administrator rights."


def nvprofile_hint(cfg, runner_id, key):
    return _nvprofile_hint(cfg, get_runner(cfg, runner_id), get_build(cfg, runner_id, key),
                           list_builds(cfg, runner_id))


def build_summary(build):
    exe = build.get("exe") or {}
    source = build.get("source") or {}
    return {"key": build.get("key"), "label": build.get("label"), "kind": source.get("kind"),
            "exe_sha256": exe.get("sha256"), "added_utc": build.get("added_utc"), "profile": build.get("profile"),
            "tag": source.get("tag"), "commit": source.get("commit"), "prerelease": source.get("prerelease")}


def _public_source(source):
    """The runner's source without local paths (what the API shows), with its repository's address."""
    shown = {key: value for key, value in (source or {}).items() if not key.startswith("original_")}
    return dict(shown, address=github.address(shown["repo"])) if shown.get("repo") else shown


def list_runners(cfg):
    """The library's runners for the Runners screen (design 7.3.9): [{id, display_name, kind: "library", profile,
    color, source, builds: [{key, label, kind, exe_sha256, added_utc, ..., nvprofile_hint}], default_build, update,
    nvprofile: {build key: what is known of its NVIDIA profile}, launcher (launchers.public), unavailable_since}]. How
    large the caches are is asked apart (cache_sizes): that takes time."""
    from . import launchers
    found = []
    for runner_id in runner_ids(cfg):
        try:
            record = get_runner(cfg, runner_id)
        except LibraryError:
            continue
        builds = list_builds(cfg, runner_id)
        keys = [build["key"] for build in builds]
        chosen = record.get("default_build") if record.get("default_build") in keys else (keys[0] if keys else None)
        found.append({
            "id": runner_id, "display_name": record.get("display_name") or record.get("name") or runner_id,
            "name": record.get("display_name") or record.get("name") or runner_id,
            "kind": "library", "profile": record.get("profile"), "color": record.get("color"),
            "source": _public_source(record.get("source")), "detected": record.get("detected") or {},
            "builds": [dict(build_summary(build), nvprofile_hint=_nvprofile_hint(cfg, record, build, builds))
                       for build in builds],
            "default_build": chosen, "update": record.get("update"),
            "nvprofile": {build["key"]: _nvprofile_last(record, build, builds) for build in builds},
            "launcher": launchers.public(cfg, runner_id), "unavailable_since": record.get("unavailable_since"),
            "added_utc": record.get("added_utc")})
    return found


def cache_sizes(cfg):
    """{runner id: the bytes of its shader cache}. Counted file by file, and a cache can hold a hundred thousand."""
    return {runner_id: _folder_bytes(cache_dir(cfg, runner_id)) for runner_id in runner_ids(cfg)}


# ---------------------------------------------------------------- ids, names and colours

def slug(text, limit=24):
    """An ASCII slug [a-z0-9-] of at most `limit` characters ("" when nothing is left)."""
    text = str(text or "").lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return text[:limit].strip("-")


def new_runner_id(cfg, seed, repo=None, path=None, sha256=None):
    """The id of a new runner made from repo, or from the program at path (sha256: the program's): the one it had when
    it was removed before, else the slug of seed (a repository or folder name), made unique with -2, -3 ... The id of
    another runner that was removed is never given again: its runs, saves and settings would seem to be the new
    one's."""
    base = slug(seed) or "runner"
    root = runners_root(cfg)
    taken = set(runner_ids(cfg))
    if os.path.isdir(root):
        taken |= {name for name in os.listdir(root)}
    removed = removed_runners(cfg)
    for program in (None, sha256):              # its own address or place first, then the same program from elsewhere
        for runner_id, was in removed.items():
            if runner_id not in taken and RUNNER_ID.match(runner_id) and _same_project(was, repo, path, program):
                return runner_id
    taken |= set(removed)
    if base not in taken:
        return base
    for number in range(2, 1000):
        suffix = "-%d" % number
        candidate = base[:24 - len(suffix)].rstrip("-") + suffix
        if candidate not in taken:
            return candidate
    raise LibraryError("no free runner id for %r" % seed)


def _seed_of_program(exe_path):
    """The folder name that names a picked program: the first folder above it that is not a generic build or
    download folder, else the program's own name. Never the user's folder: ids go into runs and reports."""
    folder = os.path.dirname(os.path.abspath(exe_path))
    home = os.path.normcase(os.path.abspath(os.path.expanduser("~")))
    for _level in range(6):
        name = os.path.basename(folder)
        if not name or folder == os.path.dirname(folder) or os.path.normcase(folder) == home:
            break
        if name.lower() not in GENERIC_FOLDERS and not VERSION_FOLDER.match(name) and slug(name):
            return name
        folder = os.path.dirname(folder)
    return os.path.splitext(os.path.basename(exe_path))[0]


def next_color(used):
    """The first identity colour no runner has yet (used: the colours taken); past the last one they repeat."""
    colors = PALETTE + EXTRA_COLORS
    for color in colors:
        if color not in used:
            return color
    return colors[len(used) % len(colors)]


def _color_for(cfg):
    used = set()
    for runner_id in runner_ids(cfg):
        try:
            used.add(get_runner(cfg, runner_id).get("color"))
        except LibraryError:
            continue
    return next_color(used)


def clean_display_name(text, fallback):
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).strip()
    return (text or fallback)[:MAX_DISPLAY_NAME]


def name_for(cfg, repo, sha256=None):
    """The name of a repository's new runner (sha256: its program's): the repository's own. When another runner has that
    name already, or had it when it was removed, and one of the two is from another site than GitHub, its site is with
    it, because results and saves are told apart by the name."""
    name, ids, others = github.name_of(repo), runner_ids(cfg), []
    for runner_id in ids:
        try:
            other = get_runner(cfg, runner_id)
        except LibraryError:
            continue
        others.append((other.get("display_name"), (other.get("source") or {}).get("repo")))
    others += [(was.get("name"), was.get("repo")) for runner_id, was in removed_runners(cfg).items()
               if runner_id not in ids and not _same_project(was, repo, sha256=sha256)]
    if any(str(other).casefold() == name.casefold() and (github.host_of(repo) or github.host_of(its_repo))
           for other, its_repo in others):
        return "%s (%s)" % (name, github.site_name(repo))
    return name


def build_label(source, exe):
    """How results and lists name a build (design 4.4): "v0.7.6 (release, exe 7424562e)", "main@0f331e0 (built
    here)", "alder.exe (picked, exe 03501e89)"."""
    sha8 = str((exe or {}).get("sha256") or "")[:8]
    kind = (source or {}).get("kind")
    if kind == "release":
        return "%s (release, exe %s)" % (source.get("tag") or "release", sha8)
    if kind == "source":
        commit = str(source.get("commit") or "")[:7]
        return "%s@%s (built here)" % (source.get("ref") or "source", commit)
    name = (source or {}).get("file_name") or (exe or {}).get("name") or "program"
    version = (source or {}).get("version")
    return "%s%s (picked, exe %s)" % (name, " %s" % version if version else "", sha8)


def safe_key(text):
    """A build key part sanitised to [A-Za-z0-9._-]."""
    return re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or "")).strip("-.") or "x"


# ---------------------------------------------------------------- busy checks

def run_live(cfg):
    """True while a benchmark run or a game that Play started (LIVE-RUN.lock) or a job (LIVE-JOB.lock) is live."""
    from . import lock
    work = data_root(cfg)
    for path in (lock.lock_path(work), lock.job_lock_path(work)):
        try:
            if lock.lock_state(path)[0] == "live":
                return True
        except OSError:
            continue
    return False


def refuse_while_running(cfg, what):
    from . import lock
    if run_live(cfg):
        state, info = lock.lock_state(lock.lock_path(data_root(cfg)))
        raise Busy("%s is not possible while %s; try again when it has ended" % (
            what, lock.words(info if state == "live" else None)))


@contextlib.contextmanager
def activity(what):
    """Mark an addition in progress (a data-folder move waits for none)."""
    token = secrets.token_hex(6)
    with _lock:
        _active[token] = what
    try:
        yield
    finally:
        with _lock:
            _active.pop(token, None)


def activities():
    with _lock:
        return sorted(_active.values())


def build_running(cfg):
    """The runner ids with a source build in progress (this process, or another one that holds a build lock)."""
    from . import source_build
    return source_build.running(cfg)


def refuse_while_building(cfg, what, runner_id=None):
    busy = build_running(cfg)
    if busy and (runner_id is None or runner_id in busy):
        raise Busy("%s is not possible while a source build runs, or what one left is being removed (%s); wait for it "
                   "to finish, or cancel the build" % (what, ", ".join(sorted(busy))))


# ---------------------------------------------------------------- the Recycle Bin

class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("wFunc", wt.UINT), ("pFrom", wt.LPCWSTR), ("pTo", wt.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wt.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wt.LPCWSTR)]


_FO_DELETE = 3
_FOF_SILENT = 0x0004
_FOF_NOCONFIRMATION = 0x0010
_FOF_ALLOWUNDO = 0x0040
_FOF_NOERRORUI = 0x0400
_FOF_WANTNUKEWARNING = 0x4000


def recycle(path):
    """Move a file or folder to the Recycle Bin (SHFileOperationW with FOF_ALLOWUNDO). Where it cannot be recycled
    (too large for the bin, a drive without one), Windows asks before deleting it for good
    (FOF_WANTNUKEWARNING); a No leaves it in place and raises LibraryError."""
    full = os.path.abspath(path)
    if not os.path.lexists(full):
        return False
    operation = _SHFILEOPSTRUCTW()
    operation.wFunc = _FO_DELETE
    operation.pFrom = full + "\0"
    operation.fFlags = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI | _FOF_WANTNUKEWARNING
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
    shell32.SHFileOperationW.restype = ctypes.c_int
    code = shell32.SHFileOperationW(ctypes.byref(operation))
    if code != 0:
        raise LibraryError("%s could not be moved to the Recycle Bin (error 0x%x); it is still there" % (full, code))
    if operation.fAnyOperationsAborted or os.path.lexists(full):
        raise LibraryError("%s was not moved to the Recycle Bin; it is still there" % full)
    return True


# Tests replace this with a stand-in that moves into a folder of their own.
trash = recycle


def _trash_inside(path, root):
    """Recycle path, which must lie inside root (never anything outside the library)."""
    if not winutil.path_is_under(path, root):
        raise LibraryError("refusing to remove %s: it is not inside %s" % (path, root))
    if os.path.lexists(path):
        trash(path)
        return True
    return False


# ---------------------------------------------------------------- payloads

def find_shader_replace(exe_dir):
    """The runner's own rule (design 4.1): shader-replace beside the program, else two folders up."""
    for folder in (exe_dir, os.path.dirname(os.path.dirname(exe_dir))):
        candidate = os.path.join(folder, SHADER_REPLACE)
        if os.path.isdir(candidate):
            return candidate
    return None


def find_pipeline_lists(exe_dir):
    for folder in (exe_dir, os.path.dirname(os.path.dirname(exe_dir))):
        candidate = os.path.join(folder, PIPELINE_LISTS)
        if os.path.isdir(candidate):
            return candidate
    return None


def has_files(folder):
    for _root, _dirs, files in os.walk(folder):
        if files:
            return True
    return False


def pinned_d3d12_version():
    """The D3D12SDKVersion of the pinned Agility runtime (1.620.2 -> 620), or None."""
    try:
        from . import runtimes
        version = runtimes.load_pins()["items"]["d3d12"]["version"]
        return int(str(version).split(".")[1])
    except Exception:
        return None


def runtime_problem(wanted):
    """Why a program that asks for this version of the Direct3D 12 runtime cannot be used without a D3D12 folder of that
    version beside it, with what to do; None when rbench has the runtime or can download it (take_runtime). One wording
    for a picked program, a release and a build from source, which is refused with it before it is built
    (source_build.runtime_refusal)."""
    pinned = pinned_d3d12_version()
    if wanted is None or pinned is None or wanted == pinned or wanted in runtimes.further():
        return None
    return ("the program asks for version %s of the Direct3D 12 runtime, and rbench has only %s. If a release holds "
            "the program with its D3D12 folder, add that (Download release). If not, set the runner up with its own "
            "launcher or installer, then add the program from that folder with Pick program: rbench uses the D3D12 "
            "folder that lies beside it there"
            % (wanted, " and ".join(str(sdk) for sdk in sorted([pinned, *runtimes.further()]))))


def further_runtime(cfg, sdk, again=None, progress=None, cancel=None):
    """(version, [(file, its name in the payload)]) of the further Direct3D 12 runtime that a program asks for with
    this D3D12SDKVersion. When it is not here yet it is downloaded and checked. again: what the runner's card sends to
    start the same once more, when the user has not read of that download (RuntimeNeeded asks him); None: he has."""
    try:
        got = runtimes.install_further(cfg, sdk, progress, cancel, agreed=again is None)
    except runtimes.InstallError as error:
        raise Refused(inspect_exe.with_details(
            "Nothing was added: the program needs version %d of Microsoft's Direct3D 12 runtime, and rbench could not "
            "download it. Try again later." % sdk, str(error))) from None
    if got is None:
        raise RuntimeNeeded(runtimes.further_words(cfg, sdk, sure=True), again)
    folder, item = got
    return item["version"], [(os.path.join(folder, entry["name"]), os.path.join(D3D12_FOLDER, entry["name"]))
                             for entry in item["files"]]


def take_runtime(cfg, plan, again=None, progress=None, cancel=None):
    """What build.json says of a payload plan's runtimes. A further runtime that the program needs (plan["fetch"]) is
    put into the payload as its D3D12 folder, as a release brings it: the same files for every runner that asks for that
    version, and nothing else in rbench has to know of it. again: see further_runtime."""
    if plan["fetch"] is None:
        return {"d3d12": plan["d3d12"]}
    version, files = further_runtime(cfg, plan["fetch"], again, progress, cancel)
    plan["items"] += files
    return {"d3d12": "payload", "d3d12_version": version}


def _system_dll(name):
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or ""
    return bool(root) and os.path.isfile(os.path.join(root, "System32", name))


def _git_commit(start):
    """The commit of the git checkout above a picked program, read from .git without running git; None when
    there is none or it cannot be read."""
    folder = os.path.abspath(start)
    for _level in range(8):
        git = os.path.join(folder, ".git")
        if os.path.isdir(git):
            try:
                with open(os.path.join(git, "HEAD"), encoding="utf-8") as handle:
                    head = handle.read().strip()
                if re.fullmatch(r"[0-9a-f]{40}", head):
                    return head
                if head.startswith("ref: "):
                    ref = head[5:].strip()
                    loose = os.path.join(git, *ref.split("/"))
                    if os.path.isfile(loose):
                        with open(loose, encoding="utf-8") as handle:
                            value = handle.read().strip()
                        return value if re.fullmatch(r"[0-9a-f]{40}", value) else None
                    packed = os.path.join(git, "packed-refs")
                    if os.path.isfile(packed):
                        with open(packed, encoding="utf-8") as handle:
                            for line in handle:
                                parts = line.split()
                                if len(parts) == 2 and parts[1] == ref and re.fullmatch(r"[0-9a-f]{40}", parts[0]):
                                    return parts[0]
            except (OSError, UnicodeDecodeError):
                return None
            return None
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    return None


def plan_payload(exe_path, detection, shader_dir=None, extra_roots=(), pipeline_dir=None):
    """What a build's payload is made of, from the folder of a runner program: {items: [(source, name in the
    payload)], warnings, problems, d3d12: "payload" | "runtime", fetch: the D3D12SDKVersion of a further runtime that
    the payload needs (take_runtime), or None}. The original files are only read.

    Copied: the program, shader-replace (beside it or two folders up, or shader_dir; newer programs start without
    one, so only one that says it needs it is refused for it), pipeline-lists, D3D12\\ (when its D3D12Core.dll is the
    version the program asks for), SDL3 and Visual C++ runtime DLLs beside the program, and licence files beside it
    or in extra_roots (a release's top folder). Never copied: anything else, among it mods\\, data\\, cache\\,
    birch.env and another xinput1_4.dll (a warning names them)."""
    exe_dir = os.path.dirname(os.path.abspath(exe_path))
    items = [(os.path.abspath(exe_path), os.path.basename(exe_path))]
    warnings, problems = [], []
    shader = os.path.abspath(shader_dir) if shader_dir else find_shader_replace(exe_dir)
    needed = bool((detection.get("features") or {}).get("needs_shader_replace"))
    if shader_dir and not os.path.isdir(shader):
        problems.append("the shader folder %s does not exist" % shader_dir)
    elif not shader:
        if needed:
            problems.append("no shader-replace folder beside the program or two folders above it, and this program "
                            "does not start without one; choose the folder (a source checkout's "
                            "target\\shader-replace)")
    elif not has_files(shader):
        if needed or shader_dir:
            problems.append("the shader folder %s is empty" % shader)
        shader = None
    else:
        items.append((shader, SHADER_REPLACE))
    lists = pipeline_dir if pipeline_dir and os.path.isdir(pipeline_dir) else find_pipeline_lists(exe_dir)
    if lists:
        items.append((lists, PIPELINE_LISTS))
    elif (detection.get("features") or {}).get("pipeline_lists"):
        warnings.append("no pipeline-lists folder beside the program: its first start makes every pipeline anew")

    wanted, pinned = detection.get("d3d12_sdk_version"), pinned_d3d12_version()
    problem = runtime_problem(wanted)
    d3d12 = fetch = None
    shipped = os.path.join(exe_dir, D3D12_FOLDER)
    if os.path.isfile(os.path.join(shipped, D3D12_CORE)):
        version = inspect_exe.sdk_version_of_runtime(os.path.join(shipped, D3D12_CORE))
        if version == wanted:
            items.append((shipped, D3D12_FOLDER))
            d3d12 = "payload"
        else:
            warnings.append("the D3D12 folder beside the program holds runtime %s, but the program asks for %s%s"
                            % (version, wanted, "" if problem else ": rbench uses its own runtime instead"))
    if d3d12 is None:
        if problem:
            problems.append(problem)
        elif pinned and wanted in runtimes.further():
            fetch = wanted
        d3d12 = "runtime"

    for name in sorted(os.listdir(exe_dir)):
        path = os.path.join(exe_dir, name)
        if os.path.isfile(path) and DLL_NAMES.match(name):
            items.append((path, name))
    beside = {name.lower() for _source, name in items}
    for name in detection.get("vc_runtime") or []:
        if name.lower() not in beside and not _system_dll(name):
            problems.append("the Microsoft Visual C++ runtime is missing (%s): install the x64 redistributable "
                            "from Microsoft (%s), then add the runner again" % (name, VC_REDIST_URL))
    for root in (exe_dir,) + tuple(extra_roots):
        for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            path = os.path.join(root, name)
            target = name if root == exe_dir else os.path.join("licenses", name)
            if os.path.isfile(path) and LICENCE_FILE.match(name) and name.lower() not in beside:
                items.append((path, target))
                beside.add(target.lower())
            elif os.path.isdir(path) and name in LICENCE_FOLDERS and "licenses" not in beside:
                items.append((path, "licenses"))
                beside.add("licenses")
    stray = [name for name in STRAY_ITEMS if os.path.exists(os.path.join(exe_dir, name))]
    if stray:
        warnings.append("not copied from beside the program: %s (they change what the runner does)"
                        % ", ".join(stray))
    return {"items": items, "warnings": warnings, "problems": problems, "d3d12": d3d12, "fetch": fetch,
            "shader_dir": shader}


def copy_payload(items, dest, cancel=None, progress=None):
    """Copy [(source, name)] into dest (new), checking cancel between files. Returns (files, bytes)."""
    os.makedirs(dest)
    files = []
    for source, name in items:
        target = os.path.join(dest, name)
        if os.path.isdir(source):
            for root, dirs, names in os.walk(source):
                dirs.sort()
                for item in sorted(names):
                    path = os.path.join(root, item)
                    files.append((path, os.path.join(target, os.path.relpath(path, source))))
        else:
            files.append((source, target))
    total = sum(os.path.getsize(source) for source, _ in files)
    done = 0
    for source, target in files:
        _check_cancel(cancel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(source, target)
        done += os.path.getsize(target)
        _report(progress, bytes=done, total=total)
    return len(files), done


def payload_record(folder, exe_name):
    """{files, bytes, tree_sha256} of a payload and {files, tree_sha256} of its shader-replace."""
    entries, shader = [], []
    for root, _dirs, names in os.walk(folder):
        for name in names:
            path = os.path.join(root, name)
            relative = os.path.relpath(path, folder).replace("\\", "/")
            entry = (relative, os.path.getsize(path), fetch.sha256_file(path))
            entries.append(entry)
            if relative.startswith(SHADER_REPLACE + "/"):
                shader.append(entry)
    from .hosts import tree_digest
    return ({"files": len(entries), "bytes": sum(entry[1] for entry in entries), "tree_sha256": tree_digest(entries)},
            {"files": len(shader), "tree_sha256": tree_digest(shader)})


def exe_record(detection, relative_path):
    return {"name": detection["exe_name"], "exe_name": detection["exe_name"], "path": relative_path.replace("\\", "/"),
            "sha256": detection["sha256"], "bytes": detection["bytes"], "build_id": detection.get("build_id"),
            "d3d12_sdk_version": detection.get("d3d12_sdk_version"), "prefix": detection.get("prefix"),
            "machine": detection.get("machine"), "subsystem": detection.get("subsystem"),
            "imports_xinput": detection.get("imports_xinput"), "vc_runtime": detection.get("vc_runtime") or [],
            "features": detection.get("features") or {}}


def commit_build(cfg, runner_id, seed, payload, build, runner_source, detection, display_name=None,
                 make_default=True, new_id=None):
    """Put a complete payload (a staging folder) into the library as build build["key"] of runner_id (a new runner
    made from seed when None, or new_id when given) and write build.json and runner.json. A build that exists
    already is kept as it is (builds never change). Returns {runner, build, added}."""
    key = check_build_key(build["key"])
    release = build.get("source") or {}         # as it was asked for: a build that is there may be of another one
    with _lock:
        ensure_library(cfg)
        record = None
        if runner_id is not None:
            record = get_runner(cfg, runner_id)
        elif new_id is not None:
            # A folder reserved before (a source build's checkout), or the runner that another task made meanwhile.
            runner_id = check_runner_id(new_id)
            if os.path.isfile(os.path.join(runner_dir(cfg, runner_id), "runner.json")):
                record = get_runner(cfg, runner_id)
        else:
            runner_id = new_runner_id(cfg, seed, runner_source.get("repo"), runner_source.get("original_path"),
                                      detection.get("sha256"))
        folder = build_dir(cfg, runner_id, key)
        build = dict(build, runner=runner_id)
        added = not os.path.isdir(folder)
        if added:
            # The build is completed in staging and enters builds\ in one rename. A freshly unpacked folder can be
            # held for a moment by another process (a virus scanner, the search indexer): the renames retry briefly.
            holder = new_staging(cfg)
            try:
                fileio.replace(payload, os.path.join(holder, "payload"))
                write_json(os.path.join(holder, "build.json"), build)
                os.makedirs(os.path.dirname(folder), exist_ok=True)
                fileio.replace(holder, folder)
            except BaseException:
                remove_staging(cfg, holder)
                raise
        else:
            build = get_build(cfg, runner_id, key)
        profile = build.get("profile") or detection.get("profile")
        if record is None:
            record = {"schema": RUNNER_SCHEMA, "id": runner_id,
                      "name": clean_display_name(display_name, runner_id),
                      "display_name": clean_display_name(display_name, runner_id), "profile": profile,
                      "source": dict(runner_source),
                      "detected": {"prefix": detection.get("prefix"), "exe_name": detection.get("exe_name"),
                                   "family": detection.get("family") or "larp", "build_id": detection.get("build_id")},
                      "color": _color_for(cfg), "default_build": key, "added_utc": _now(),
                      "update": None, "nvprofile": removed_runners(cfg).get(runner_id, {}).get("nvprofile") or {},
                      "unavailable_since": None}
        else:
            merged = dict(record.get("source") or {})
            for name, value in runner_source.items():
                if value is not None and (name not in merged or name not in ("kind", "repo")):
                    merged[name] = value
            record["source"] = merged
            if added and make_default:
                record["default_build"] = key
                record["profile"] = profile
                record["detected"] = {"prefix": detection.get("prefix"), "exe_name": detection.get("exe_name"),
                                      "family": detection.get("family") or "larp",
                                      "build_id": detection.get("build_id")}
        if release.get("kind") == "release":
            record["release_files"] = dict(record.get("release_files") or {},
                                           **{release["tag"]: release.get("asset_sha256")})
        _save_runner(cfg, record)
        # Also of the runner whose repository led the user to this one: its card no longer offers what came from here.
        for one in (runner_id, find_runner_by_repo(cfg, record["source"].get("named_by"))):
            if one:
                _settle(cfg, one)
        return {"runner": runner_id, "build": key, "added": added, "label": build.get("label")}


# ---------------------------------------------------------------- way 1: pick the program

def inspect_program(cfg, exe_path, shader_dir=None):
    """What "Pick program" shows before adding: the detection, the folders found, warnings and problems
    (POST /api/runners/inspect); runtime: what add_picked would download too (runtimes.further_words), or None. The
    reason of a program rbench cannot fly is the refusal as add_picked words it: what is the case and what to do, then
    the detection's own reason as the details."""
    detection = inspect_exe.inspect(exe_path)
    result = dict(detection)
    if not detection["ok"]:
        result["reason"] = inspect_exe.refusal_text([detection], detection["reason"], one=True)
        result["payload"] = None
        return result
    plan = plan_payload(exe_path, detection, shader_dir)
    result["shader_dir"] = plan["shader_dir"]
    result["pipeline_lists"] = any(name == PIPELINE_LISTS for _source, name in plan["items"])
    result["d3d12"] = plan["d3d12"]
    result["runtime"] = plan["fetch"] and runtimes.further_words(cfg, plan["fetch"], sure=True)
    result["git_commit"] = _git_commit(os.path.dirname(os.path.abspath(exe_path)))
    result["warnings"] = inspect_exe.named_warnings(detection, bool(result["git_commit"])) + plan["warnings"]
    result["problems"] = plan["problems"]
    result["ok"] = not plan["problems"]
    if plan["problems"]:
        result["reason"] = "; ".join(plan["problems"])
    result["suggested_name"] = os.path.splitext(detection["exe_name"])[0]
    result["in_library"] = runners_with_program(cfg, detection.get("sha256"))
    if result["in_library"]:
        result["warnings"].append("this exact program is already in your library as %s: you can fly that runner "
                                  "without adding it again" % ", ".join(result["in_library"]))
    return result


def runners_with_program(cfg, sha256):
    """The display names of the library's runners that have a build of exactly this program (by its SHA-256)."""
    found = []
    if not sha256:
        return found
    for runner_id in runner_ids(cfg):
        try:
            record = get_runner(cfg, runner_id)
        except LibraryError:
            continue
        for build in list_builds(cfg, runner_id):
            if isinstance(build, dict) and str((build.get("exe") or {}).get("sha256") or "").lower() == str(sha256).lower():
                found.append(record.get("display_name") or record.get("name") or runner_id)
                break
    return found


def _picked_runner(cfg, exe_path):
    """The runner that was made from this program's path before (to add a changed program as a new build)."""
    wanted = os.path.normcase(os.path.abspath(exe_path))
    for runner_id in runner_ids(cfg):
        try:
            source = get_runner(cfg, runner_id).get("source") or {}
        except LibraryError:
            continue
        original = source.get("original_path")
        if source.get("kind") == "picked" and original and os.path.normcase(original) == wanted:
            return runner_id
    return None


def add_picked(cfg, exe_path, name=None, shader_dir=None, runner_id=None, version=None, progress=None, cancel=None,
               runtime=False):
    """Add a program the user picked: inspect it (never started), copy it and the items found beside it into
    builds\\exe-<sha12>\\payload; the original folder is only read. runner_id adds it as a new build of that runner
    (a program that changed since it was added); the same path as an earlier pick does the same. runtime: the user has
    read that a further Direct3D 12 runtime is downloaded when the program needs it (else RuntimeNeeded; add_release and
    add_source take it too). Returns {runner, build, added, label, warnings}."""
    asked = time.time()
    with activity("adding %s" % os.path.basename(str(exe_path or ""))):
        result = _add_picked(cfg, exe_path, name, shader_dir, runner_id, version, progress, cancel, runtime)
    _settle(cfg, result["runner"], asked, {"kind": "picked"})
    return result


def _add_picked(cfg, exe_path, name, shader_dir, runner_id, version, progress, cancel, runtime):
    exe_path = os.path.abspath(str(exe_path or ""))
    if not exe_path.lower().endswith(".exe") or not os.path.isfile(exe_path):
        raise Refused("pick a runner program (.exe): %s is not one" % exe_path)
    refuse_while_running(cfg, "Adding a runner")
    detection = inspect_exe.inspect(exe_path)
    if not detection["ok"]:
        raise Refused(inspect_exe.refusal_text([detection], detection["reason"], one=True))
    plan = plan_payload(exe_path, detection, shader_dir)
    if plan["problems"]:
        raise Refused("this program cannot be added: %s" % "; ".join(plan["problems"]))
    if runner_id is not None:
        get_runner(cfg, runner_id)
    else:
        runner_id = _picked_runner(cfg, exe_path)
    key = "exe-%s" % detection["sha256"][:12]
    if runner_id is not None and os.path.isdir(build_dir(cfg, runner_id, key)):
        return {"runner": runner_id, "build": key, "added": False, "label": get_build(cfg, runner_id, key).get("label"),
                "warnings": []}
    brought = take_runtime(cfg, plan, None if runtime else {"kind": "picked", "version": version}, progress, cancel)
    stage = new_staging(cfg)
    try:
        payload = os.path.join(stage, "payload")
        _report(progress, line="copying %s" % detection["exe_name"])
        copy_payload(plan["items"], payload, cancel, progress)
        copied = fetch.sha256_file(os.path.join(payload, detection["exe_name"]))
        if copied != detection["sha256"]:
            raise Refused("the program changed while it was copied; pick it again")
        tree, shader = payload_record(payload, detection["exe_name"])
        git_commit = _git_commit(os.path.dirname(exe_path))
        source = {"kind": "picked", "file_name": detection["exe_name"], "git_commit": git_commit,
                  "version": clean_display_name(version, "") or None}
        exe = exe_record(detection, detection["exe_name"])
        warnings = inspect_exe.named_warnings(detection, bool(source["version"] or git_commit)) + plan["warnings"]
        build = {"schema": BUILD_SCHEMA, "runner": None, "key": key, "label": build_label(source, exe),
                 "profile": detection["profile"], "source": source, "exe": exe, "payload": tree,
                 "payload_tree_sha256": tree["tree_sha256"], "shader_replace": shader,
                 "runtimes": brought, "warnings": warnings, "added_utc": _now()}
        stat_result = os.stat(exe_path)
        runner_source = {"kind": "picked", "file_name": detection["exe_name"], "original_path": exe_path,
                         "original_bytes": stat_result.st_size, "original_mtime_ns": stat_result.st_mtime_ns,
                         "original_sha256": detection["sha256"]}
        _check_cancel(cancel)
        # The runner then follows this program for "changed since it was added"; its kind and repository stay.
        result = commit_build(cfg, runner_id, _seed_of_program(exe_path), payload, build, runner_source, detection,
                              display_name=name or os.path.splitext(detection["exe_name"])[0])
        result["warnings"] = warnings
        return result
    finally:
        remove_staging(cfg, stage)


# ---------------------------------------------------------------- way 2: a release

def list_releases(cfg, repo, include_pre=False):
    """A repository's releases for the Download release tab: {repo, repo_info, runner (the library's runner of this
    repository or None), releases: [{tag, name, date, prerelease, asset: {name, size, checks} or None, choices,
    reason, elsewhere, in_library, replaced, note}], runtime}. replaced is True when the library has a build of that tag
    and GitHub now publishes another file under it (design 4.5: the publisher replaced the release; adding it gives a
    new build). elsewhere: where the files of a release without files are (github.elsewhere). runtime: what add_release
    may download too, or None (runtimes.further_words): which Direct3D 12 runtime the program asks for nobody knows
    before the download. The site's typed errors (NotFound, Blocked, RateLimited, Unreachable, ...) pass through."""
    repo = github.parse_repo(repo)
    github.site(repo).meet()
    info = github.repo_info(repo)
    releases = github.releases(repo, include_pre=include_pre)
    runner_id = find_runner_by_repo(cfg, repo)
    pattern = None
    in_library = {}
    if runner_id:
        pattern = (get_runner(cfg, runner_id).get("source") or {}).get("asset_pattern")
        in_library = _release_builds(cfg, runner_id)
    entries = []
    for release in releases:
        picked = github.pick_asset(release, pattern, github.name_of(repo))
        builds = in_library.get(release["tag"], [])
        entry = {"tag": release["tag"], "name": release.get("name"), "date": release.get("published_utc"),
                 "prerelease": release["prerelease"], "asset": None, "choices": [], "reason": None, "elsewhere": None,
                 "in_library": [key for key, _sha in builds], "html_url": release.get("html_url"),
                 "replaced": False, "note": None}
        if isinstance(picked, dict):
            entry["asset"] = {"name": picked["name"], "size": picked.get("size"),
                              "checks": github.checksum_sources(release, picked)}
            published = picked.get("sha256")
            same = next((tag for tag, there in in_library.items() if tag != release["tag"]
                         and published and published in {sha for _key, sha in there}), None)
            if builds and published and published not in {sha for _key, sha in builds}:
                entry["replaced"] = True
                entry["note"] = replaced_text(release["tag"], [key for key, _sha in builds], same=same)
            elif same:
                entry["note"] = same_file_text(release["tag"], same) + ", which is in your library"
        elif isinstance(picked, list):
            entry["choices"] = [{"name": asset["name"], "size": asset.get("size"),
                                 "checks": github.checksum_sources(release, asset)} for asset in picked]
        else:
            entry["reason"], entry["elsewhere"] = _nothing_to_take(repo, release)
        entries.append(entry)
    note = None
    if not entries:
        note = "this repository has no releases; build it from source instead" if include_pre else \
            "this repository has no stable releases: switch on \"Include pre-releases\" to see whether it has " \
            "others, or build it from source"
    return {"repo": repo, "repo_info": info, "runner": runner_id, "releases": entries, "note": note,
            "runtime": runtimes.further_words(cfg)}


def _nothing_to_take(repo, release):
    """(why nothing of this release can be added, where its files are when its text says so)."""
    there = github.elsewhere(release, repo)
    if there is None:
        return github.no_asset_reason(release) or "release %s has nothing to download" % release["tag"], None
    return ("release %s has no files on %s: its text says that they are on %s"
            % (release["tag"], github.site_name(repo), there["host"])), there


def file_hosts(cfg, repo, tag, asset):
    """The hosts that a download of a release's file would use, for the user to read before he agrees to them. The site
    is asked; no byte of a file is read."""
    repo = github.parse_repo(repo)
    release = github.release(repo, tag)
    return {"hosts": github.site(repo).file_hosts(release, _asset_named(release, asset))}


def _asset_named(release, name):
    chosen = next((item for item in release["assets"] if item["name"] == name), None)
    if chosen is None:
        raise Refused("release %s has no file %s" % (release["tag"], name))
    if github.pick_asset({"assets": [chosen]}) is None:
        raise Refused("%s is not a Windows zip of a runner; rbench never runs installers" % name)
    return chosen


def _release_builds(cfg, runner_id):
    """{tag: [(build key, asset sha256)]} of a runner's release builds."""
    found = {}
    for build in list_builds(cfg, runner_id):
        source = build.get("source") or {}
        if source.get("kind") == "release" and source.get("tag"):
            found.setdefault(source["tag"], []).append((build["key"], source.get("asset_sha256")))
    return found


def replaced_text(tag, keys, site="GitHub", same=None):
    """same: the release in the library whose file is the one that is there now."""
    return ("the publisher replaced release %s after rbench added it (%s now serves another file under that tag): "
            "adding it gives %s, and %s %s stays"
            % (tag, site, "no new build, because %s" % same_file_text(tag, same) if same else "a new build",
               "build" if len(keys) == 1 else "builds", ", ".join(keys)))


def same_file_text(tag, other):
    return "%s has the same file as %s" % (tag, other)


def _newest_release(repo, releases):
    """The stable release that its site calls the latest, as the badge names it (_check_one): an author may publish a
    fix of an older version after it, or a page full of pre-releases. Where the site does not answer, its error is the
    answer: the one with the newest date would be a guess."""
    stable = [release for release in releases if not release["prerelease"]]
    try:
        latest = github.latest_tag(repo)
    except github.NotFound:                     # it has just listed its releases, and names none of them
        latest = None
    if latest:
        there = next((release for release in stable if release["tag"] == latest), None)
        try:
            return there or github.release(repo, latest)
        except github.NotFound:                 # the release, not the repository
            raise Refused("%s names %s as the newest release and does not find it; try again later"
                          % (github.site_name(repo), latest)) from None
    if stable:
        return stable[0]
    if not releases:
        raise Refused("This repository has no release. To build it yourself, use Add runner, Build from source.")
    raise Refused("%s lists only pre-releases of this runner. To add one, use Add runner, Download release, and "
                  "switch on Include pre-releases." % github.site_name(repo))


def _tag_commit(repo, tag):
    """The commit a tag points to (annotated tags peeled), from the refs advertisement (no API request)."""
    try:
        return github.ls_remote(repo)["tags"].get(tag)
    except (github.GitHubError, KeyError, ValueError):
        return None


def _cached_download(cfg, sha256):
    if not sha256:
        return None
    path = os.path.join(downloads_dir(cfg), "%s.zip" % sha256)
    if os.path.isfile(path):
        if fetch.sha256_file(path) == sha256:
            return path
        fetch.remove_quietly(path)
    return None


def find_runner_programs(folder):
    """[(relative path, detection)] of every .exe under folder, the runners first."""
    found = []
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            if name.lower().endswith(".exe"):
                path = os.path.join(root, name)
                found.append((os.path.relpath(path, folder).replace("\\", "/"), inspect_exe.inspect(path)))
    found.sort(key=lambda item: (not item[1]["ok"], item[0].count("/"), item[0]))
    return found


def add_release(cfg, repo, tag=None, asset=None, progress=None, cancel=None, runner_id=None, exe=None, hosts=None,
                named_by=None, runtime=False):
    """Add a repository's release as a build: the newest stable release when tag is None, its Windows zip (asset names
    another one). Download from GitHub's hosts only, checked against GitHub's SHA-256 and the release's checksum
    file (a conflict refuses the file), unpacked safely, the one runner program found by its detection (exe names
    it when there are several), only the runner's files kept. Key rel-<tag>-<asset sha256[:8]>. The repository's
    runner gets the build (a new runner when there is none). When the same program out of the same file is there as
    another release, none is added: that build is the answer, and `same` in it says so. For another site than GitHub,
    hosts are those the user has agreed to for this download; an update (runner_id) without them uses those of the
    runner's last download, and forge.HostsNeeded says when that is not enough. named_by: the repository whose release
    text led the user here; the Lab testing screen knows the runner by it too. Returns {runner, build, added, label,
    warnings}."""
    with activity("downloading %s" % repo):
        try:
            return _add_release(cfg, repo, tag, asset, progress, cancel, runner_id, exe, hosts, named_by, runtime)
        except (github.NotFound, github.Blocked) as error:
            if runner_id is not None and tag is None:
                _mark_unavailable(cfg, runner_id, error)
            raise


def _mark_unavailable(cfg, runner_id, error):
    """An update found the runner's repository gone or blocked: its card must no longer offer the update."""
    try:
        record = get_runner(cfg, runner_id)
        record["unavailable_since"] = record.get("unavailable_since") or _now()
        record["update"] = {"checked_utc": _now(), "checked_epoch": time.time(), "available": None, "kind": None,
                            "results": [_unavailable_result(runner_id, "release", error, record)]}
        with _lock:
            _save_runner(cfg, record)
    except (LibraryError, OSError):
        pass                                    # the error of the update itself is what counts


def _unavailable_result(runner_id, kind, error, record):
    return {"runner": runner_id, "kind": kind, "current": None, "available": None,
            "error": "%s; its builds stay usable (unavailable since %s)" % (
                error, events.utc_words(record["unavailable_since"]))}


def _add_release(cfg, repo, tag, asset, progress, cancel, runner_id, exe, hosts, named_by, runtime):
    from . import source_build
    repo = github.parse_repo(repo)
    site = github.site(repo)
    refuse_while_running(cfg, "Downloading a runner")
    updating = runner_id is not None        # else the user is adding: several programs are always a question
    _report(progress, line="reading the releases of %s" % repo)
    asked = time.time()
    releases = github.releases(repo, include_pre=True)
    if tag:
        release = next((one for one in releases if one["tag"] == tag), None)
        if release is None:
            raise Refused("the repository has no release %s" % tag)
        try:
            newest = github.latest_tag(repo)
        except github.GitHubError:              # only what the card offers then depends on it
            newest = None
    else:
        release = _newest_release(repo, releases)
        newest = release["tag"]
    if runner_id is None:
        runner_id = find_runner_by_repo(cfg, repo)
    else:
        get_runner(cfg, runner_id)
        builds = list_builds(cfg, runner_id)
        if not tag and _held_back(release["tag"], [build.get("source") or {} for build in builds]):
            _settle(cfg, runner_id, asked, newest=newest)
            return {"runner": runner_id, "build": builds[0]["key"], "added": False, "label": builds[0].get("label"),
                    "warnings": [], "message": "There is nothing newer. The newest release is %s, and you have a "
                    "pre-release of a later version. To add %s too, use Add runner, Download release."
                    % (release["tag"], release["tag"])}
    known = (get_runner(cfg, runner_id).get("source") or {}) if runner_id else {}
    if asset:
        chosen = _asset_named(release, asset)
    else:
        chosen = github.pick_asset(release, known.get("asset_pattern"), github.name_of(repo))
        if chosen is None:
            why, there = _nothing_to_take(repo, release)
            if there:
                raise FilesElsewhere("%s. To look there, use Add runner, Download release, with the address %s"
                                     % (why, there["address"]), there)
            raise Refused(why)
        if isinstance(chosen, list):
            raise Ambiguous("release %s offers several Windows builds and rbench cannot tell which one this runner "
                            "uses: open Add runner, Download release, look the repository up and pick the build "
                            "(it is added to this runner)" % release["tag"],
                            [item["name"] for item in chosen])
    _check_cancel(cancel)
    hosts = site.download_hosts(release, chosen, hosts or (known.get("hosts") if updating else None))
    try:
        expected = github.expected_sha256(repo, release, chosen, cancel, hosts)
    except github.ChecksumConflict as error:
        raise Refused("the release's checksums disagree, so the file is not used: %s" % error) from None
    warnings = list(expected.get("problems") or [])
    unchecked = None if expected.get("sha256") else site.unchecked(chosen)
    if unchecked:
        warnings.append(unchecked)
        if github.host_of(repo):                # before the download too: the last one may have been checked
            _report(progress, line=unchecked)
    archive = _cached_download(cfg, expected.get("sha256"))
    if archive is None:
        _report(progress, line="downloading %s" % chosen["name"], bytes=0, total=chosen.get("size"))
        info = site.download(release, chosen, downloads_dir(cfg), expected.get("sha256"), hosts, progress, cancel)
        archive, archive_sha = info["path"], info["sha256"]
        if not archive.lower().endswith(".zip"):
            final = os.path.join(downloads_dir(cfg), "%s.zip" % archive_sha)
            os.replace(archive, final)
            archive = final
    else:
        archive_sha = expected["sha256"]
    _check_cancel(cancel)
    stage = new_staging(cfg)
    try:
        unpacked = os.path.join(stage, "unpacked")
        _report(progress, line="unpacking %s" % chosen["name"])
        try:
            unpack.safe_extract(archive, unpacked, cancel=cancel, progress=progress)
        except unpack.ArchiveError as error:
            raise Refused("the release's zip was refused: %s" % error) from None
        _check_cancel(cancel)
        _report(progress, line="looking for the runner program")
        programs = find_runner_programs(unpacked)
        usable = [(path, detection) for path, detection in programs if detection["ok"]]
        if exe:
            usable = [(path, detection) for path, detection in usable if path.lower() == str(exe).replace(
                "\\", "/").lower() or detection["exe_name"].lower() == str(exe).lower()]
        elif len(usable) > 1 and updating:
            # An update takes the program this runner uses now, without asking again.
            before = str((get_runner(cfg, runner_id).get("detected") or {}).get("exe_name") or "").lower()
            same = [(path, detection) for path, detection in usable if detection["exe_name"].lower() == before]
            if len(same) == 1:
                usable = same
        if not usable:
            flyable = [path for path, detection in programs if detection["ok"]]
            if flyable:                         # exe names none of the zip's runner programs
                raise Refused("This release holds no runner program named %s. Add the release again and pick one "
                              "of its runner programs: %s." % (exe, ", ".join(flyable)))
            found = [detection for _path, detection in programs]
            cause = inspect_exe.refusal_words(found)["cause"]
            # The reasons of the first six programs, as ever. The first sentence is chosen from all of them: when it
            # is about a program further down (a runner that loads its controller file late, in a zip with many
            # programs), that program's reason follows the six, because a report of the problem needs it.
            about = next((index for index, detection in enumerate(found)
                          if inspect_exe.refusal_words([detection])["cause"] == cause), 0)
            listed = programs[:6] + (programs[about:about + 1] if about >= 6 else [])
            reasons = "; ".join("%s: %s" % (path, detection["reason"]) for path, detection in listed)
            raise Refused(inspect_exe.refusal_text(found, reasons or "it holds no .exe"))
        if len(usable) > 1:
            raise Ambiguous("this release holds several runner programs: pick one under Add runner, Download release",
                            [path for path, _detection in usable])
        relative, detection = usable[0]
        exe_path = os.path.join(unpacked, *relative.split("/"))
        plan = plan_payload(exe_path, detection, extra_roots=(unpacked,) if os.path.dirname(exe_path) != unpacked
                            else ())
        if plan["problems"]:
            raise Refused("the runner in this release cannot be used: %s" % "; ".join(plan["problems"]))
        _check_cancel(cancel)
        again = dict({"kind": "release", "tag": release["tag"]},
                     **({"hosts": list(hosts)} if github.host_of(repo) else {}))
        # The same program out of the same file is there (below), with the runtime it needs: none is fetched again.
        here = plan["fetch"] and runner_id and any(
            (one.get("exe") or {}).get("sha256") == detection["sha256"]
            for one in _same_file(archive_sha, list_builds(cfg, runner_id)))
        brought = None if here else take_runtime(cfg, plan, None if runtime else again, progress, cancel)
        payload = os.path.join(stage, "payload")
        _report(progress, line="keeping the runner's files")
        copy_payload(plan["items"], payload, cancel)
        tree, shader = payload_record(payload, detection["exe_name"])
        safe_tag = safe_key(release["tag"])
        key = "rel-%s-%s" % (safe_tag[:48], archive_sha[:8])
        if runner_id and key in {build["key"] for build in list_builds(cfg, runner_id)}:
            # Another program of the same zip is a build of its own, not the one that is there already.
            there = (get_build(cfg, runner_id, key).get("exe") or {}).get("sha256")
            if there and str(there).lower() != str(detection["sha256"]).lower():
                key = "%s-%s" % (key, detection["sha256"][:6].lower())
        earlier = _release_builds(cfg, runner_id).get(release["tag"], []) if runner_id else []
        if earlier and archive_sha not in {sha for _key, sha in earlier}:
            warnings.append(replaced_text(release["tag"], [other for other, _sha in earlier], site.name))
        source = {"kind": "release", "repo": repo, "tag": release["tag"], "commit": _tag_commit(repo, release["tag"]),
                  "target_commitish": release.get("target_commitish"), "release_id": release.get("id"),
                  "published_utc": release.get("published_utc"), "prerelease": release["prerelease"],
                  "asset": chosen["name"], "asset_bytes": chosen.get("size"), "asset_sha256": archive_sha,
                  "checked_by": expected.get("checked_by") or [], "release_url": release.get("html_url")}
        exe_block = exe_record(detection, detection["exe_name"])
        warnings += inspect_exe.named_warnings(detection) + plan["warnings"]
        build = {"schema": BUILD_SCHEMA, "runner": None, "key": key, "label": build_label(source, exe_block),
                 "profile": detection["profile"], "source": source, "exe": exe_block, "payload": tree,
                 "payload_tree_sha256": tree["tree_sha256"], "shader_replace": shader,
                 "runtimes": brought, "warnings": warnings, "added_utc": _now()}
        runner_source = {"kind": "github-release", "repo": repo,
                         "channel": "pre" if release["prerelease"] else "stable",
                         "asset_pattern": github.asset_pattern(chosen["name"], release["tag"])}
        if github.host_of(repo):
            runner_source["hosts"] = list(hosts)        # what the next update may use without a question
        if named_by:
            runner_source["named_by"] = named_by
        _check_cancel(cancel)
        with _lock:
            # A new repository: another task may have added its runner meanwhile, or be building it.
            new_id = None if runner_id else source_build.runner_for_repo(cfg, repo, detection["sha256"])
            # The same program out of the same file is there, under the name of another release: that build is it.
            there = list_builds(cfg, runner_id or new_id)
            same = None if key in {one["key"] for one in there} else next(
                (one for one in _same_file(archive_sha, there)
                 if str((one.get("exe") or {}).get("sha256")).lower() == str(detection["sha256"]).lower()), None)
            if here and not os.path.isdir(build_dir(cfg, runner_id, same["key"] if same else key)):
                raise Refused("the build that came in this file was removed meanwhile: add the release again")
            result = commit_build(cfg, runner_id, github.name_of(repo), payload,
                                  dict(build, key=same["key"]) if same else build, runner_source, detection,
                                  display_name=name_for(cfg, repo, detection["sha256"]), new_id=new_id)
        _settle(cfg, result["runner"], asked, newest=newest)
        result["warnings"] = [] if same else warnings
        # The page says these at the end, of the dialog and of an update.
        if same and same["source"].get("tag") != release["tag"]:
            result["same"] = result["message"] = "%s, which is in your library: nothing was added." \
                % same_file_text(release["tag"], same["source"].get("tag"))
        elif github.host_of(repo) and unchecked:
            result["unchecked"] = result["message"] = unchecked[0].upper() + unchecked[1:]
        return result
    finally:
        remove_staging(cfg, stage)


# ---------------------------------------------------------------- way 3: build from source

def plan_source(cfg, repo, ref=None):
    """What a source build would do, before anything is downloaded: {repo, ref, commit, package, bin,
    toolchain, commands: [...], needs: [...], ...} (rbench.source_build.plan)."""
    from . import source_build
    return source_build.plan(cfg, repo, ref)


def add_source(cfg, plan, progress=None, cancel=None, runtime=False):
    """Build the plan's commit with the user's own tools and add it as build src-<commit12>-<flags6>
    (rbench.source_build.build). A failure is explained in plain words; its log is kept; nothing enters builds\\."""
    from . import source_build
    asked = time.time()
    result = source_build.build(cfg, plan, progress=progress, cancel=cancel, runtime=runtime)
    _settle(cfg, result["runner"], plan.get("made_epoch") or asked, {"kind": "source", "ref": plan.get("ref")})
    return result


# ---------------------------------------------------------------- updates

def _newest_release_build(builds):
    releases = [build for build in builds if (build.get("source") or {}).get("kind") == "release"]
    releases.sort(key=lambda build: ((build.get("source") or {}).get("published_utc") or "",
                                     build.get("added_utc") or ""), reverse=True)
    return releases[0] if releases else None


def _newest_source_build(builds):
    sources = [build for build in builds if (build.get("source") or {}).get("kind") == "source"]
    return sources[0] if sources else None


def _same_file(sha256, builds):
    """The release builds among these that came in the file with this SHA-256."""
    return [build for build in builds if sha256 and (build.get("source") or {}).get("asset_sha256") == sha256]


def _builds_there(cfg, record):
    """What an update of a runner (its record) is measured by: its builds, and the releases of a runner that its
    repository led the user to (source.named_by). What was added from there is no update any more. A release that is
    not there and has the same file as one that is (release_files) comes as that build too, with same_as: the release
    the build is from. It counts as long as the build is there."""
    repo = str((record.get("source") or {}).get("repo") or "").casefold()
    found, files = list_builds(cfg, record["id"]), list((record.get("release_files") or {}).items())
    for other in runner_ids(cfg) if repo else []:
        try:
            its = get_runner(cfg, other)
        except LibraryError:
            continue
        if other != record["id"] and str((its.get("source") or {}).get("named_by") or "").casefold() == repo:
            found += [build for build in list_builds(cfg, other)
                      if (build.get("source") or {}).get("kind") == "release"]
            files += (its.get("release_files") or {}).items()
    tags = {(build.get("source") or {}).get("tag") for build in found}
    return found + [dict(build, same_as=build["source"].get("tag"), source=dict(build["source"], tag=tag))
                    for tag, sha256 in files if tag not in tags for build in _same_file(sha256, found)[:1]]


def _held_back(tag, sources):
    """Whether the newest release (its tag) is no update for a runner whose builds come from these sources: every
    version there is a pre-release of a later one, added by hand. A version is a number with a dot: v1.2.0, 2026.12."""
    def version(name):
        found = re.search(r"\d+(?:\.\d+)+", str(name or ""))
        numbers = [int(part) for part in found.group().split(".")] if found else []
        while numbers and not numbers[-1]:              # v1.2 and v1.2.0 are one version
            numbers.pop()
        return numbers, bool(found) and found.end() < len(name)
    newest = version(tag)[0]
    there = [(numbers, source.get("prerelease", more)) for source in sources
             for numbers, more in [version(source.get("tag") or source.get("ref"))] if numbers]
    return bool(newest and there) and all(early and numbers > newest for numbers, early in there)


def _commits(sources):
    """The commits that were built here."""
    return [one["commit"] for one in sources if one.get("kind") == "source" and one.get("commit")]


def _is_new(tag, commit, sources):
    """Whether a release (its tag, and its commit where that is known) is an update for a runner whose builds come from
    these sources: it is not in the library, whichever way it came in, also when an older one was added after it, and
    no pre-release alone holds it back."""
    there = {name for one in sources for name in (one.get("tag"), one.get("ref"))}
    return tag not in there and commit not in _commits(sources) and not _held_back(tag, sources)


def offered_ref(item):
    """What Rebuild builds for an offer: the newer tag that it names, or the ref that has moved ("main@0123abc")."""
    moved = re.fullmatch(r"(.+)@[0-9a-f]{7}", item["available"])                # a look of 0.5.0 kept no ref
    return item.get("ref") or (moved.group(1) if moved else item["available"])


def _still_open(update, builds, came=None, newest=None):
    """What a runner's update entry still offers, from what the last look found and the builds that are there now;
    GitHub is not asked. An offer has ended when what it names is in the library, when it was taken, and one to rebuild
    also when no build made here is left that it could follow: came is the source of the build that was just asked for,
    the newest of its ref or of the picked program; newest is the newest release that was read with it, in the place
    of the one an offer names, and of an answer that the look did not get. The badge is the first offer left. A release
    that is no offer because it has the same file as a build stays in the entry (same, and text for the card), and is
    one again when that build is gone."""
    sources, came = [build.get("source") or {} for build in builds], came or {}
    refs = {source.get("ref") or "HEAD" for source in sources if source.get("kind") == "source"}
    results = []
    for item in update.get("results") or []:
        if item["kind"] == "release" and (newest or item.get("same")):
            # The look's question is answered anew. One that failed did not get to the builds made here: that stays.
            item = dict(item, available=newest or item["same"], error=item.get("error") if refs else None,
                        same=None, text=None)
        name = item.get("available")
        if name and item["kind"] == "picked-changed":
            programs = [str((build.get("exe") or {}).get("sha256")) for build in builds]
            if came.get("kind") == "picked" or any(name == "exe %s" % sha[:8] for sha in programs):
                item = dict(item, available=None)
        elif name and item["kind"] == "rebuild" and offered_ref(item) != name:
            ref = offered_ref(item)
            taken = came.get("kind") == "source" and ref in (came.get("ref"), "HEAD")
            if taken or ref not in refs or any(commit[:7] == name[-7:] for commit in _commits(sources)):
                item = dict(item, available=None)
        elif name:
            tag = newest or name
            taken = item["kind"] == "rebuild" and came.get("kind") == "source" and came.get("ref") == name
            if taken or not _is_new(tag, item.get("commit") if tag == name else None, sources) \
                    or (item["kind"] == "rebuild" and not refs):
                item = dict(item, available=None)
                same = next((build["same_as"] for build in builds
                             if build.get("same_as") and build["source"]["tag"] == tag), None)
                if same and item["kind"] == "release":
                    item.update(same=tag, text=same_file_text(tag, same))
            elif tag != name:
                item = dict(item, available=tag, **({"ref": tag, "commit": None} if item["kind"] == "rebuild" else {}))
        results.append(item)
    first = next((item for item in results if item.get("available")), {})
    return dict(update, available=first.get("available"), kind=first.get("kind"), results=results)


def _settle(cfg, runner_id, asked=None, came=None, newest=None):
    """After its builds have changed, the runner's record offers what is still open (_still_open). A look that ended
    after the time `asked` knows better than came and newest; a time to come is that of a clock that was wrong. No
    trouble here fails an addition: its build is there."""
    try:
        with _lock:
            record = get_runner(cfg, runner_id)
            update = record.get("update") or {}
            if update.get("results"):
                if asked is None or asked < (update.get("checked_epoch") or 0) <= time.time():
                    came = newest = None
                if newest or (came or {}).get("kind") == "source":
                    record["unavailable_since"] = None          # what was added came from there just now
                record["update"] = _still_open(update, _builds_there(cfg, record), came, newest)
                _save_runner(cfg, record)
    except Exception:
        pass


def _learn_file(record, repo, tag, sources):
    """Ask GitHub which file an update to its newest release would take, and keep the SHA-256 in the runner's record
    (release_files): when a build came in the same file, the release is no update (_builds_there). That is an API
    request, of which GitHub allows few: it is made only where there is such a build to compare with, and once for a
    file that turns out to be another one. A file that is the same is asked for at every look, because a publisher who
    uploaded the old one by mistake replaces it. Without an answer what is known stays, and a release of which nothing
    is known is an update. Nothing is known any more when the file is gone from the release, or when rbench cannot tell
    which one of several an update takes, unless the known one is there under the name that the runner's file has.
    Another site than GitHub gives no SHA-256."""
    files, pattern = record.get("release_files") or {}, record["source"].get("asset_pattern")
    known = files.get(tag)
    there = {source["asset_sha256"] for source in sources if source.get("asset_sha256")}
    if github.host_of(repo) or not there or known and known not in there:
        return
    try:
        release = github.release(repo, tag)
        picked = github.pick_asset(release, pattern, github.name_of(repo))
    except Exception:
        return
    if isinstance(picked, dict):
        known = picked.get("sha256") or known
    elif not any(asset.get("sha256") in (None, known) and github.asset_pattern(asset["name"], tag) == pattern
                 for asset in release["assets"]):
        known = None
    record["release_files"] = dict(files, **{tag: known})


def _check_one(cfg, runner_id):
    record = get_runner(cfg, runner_id)
    builds = list_builds(cfg, runner_id)
    source = record.get("source") or {}
    found = []
    repo = source.get("repo")
    site = github.site_name(repo)
    release_build = _newest_release_build(builds)
    source_build_record = _newest_source_build(builds)
    sources = [build.get("source") or {} for build in _builds_there(cfg, record) if not build.get("same_as")]
    try:
        if repo and (release_build or source.get("kind") == "github-release"):
            current = (release_build.get("source") or {}).get("tag") if release_build else None
            latest = github.latest_tag(repo)
            available = latest if latest and _is_new(latest, None, sources) else None
            if available:                               # with a file that is there it is none any more (_still_open)
                _learn_file(record, repo, available, sources)
            found.append({"runner": runner_id, "kind": "release", "current": current, "available": available})
            if release_build and not latest:
                found[-1]["error"] = site + NO_NEWEST
        if repo and source_build_record:
            built = source_build_record.get("source") or {}
            ref, ref_kind = built.get("ref"), built.get("ref_kind")
            refs = github.ls_remote(repo)
            head = refs["tags"].get(ref) or refs["branches"].get(ref) if ref not in (None, "", "HEAD") \
                else refs.get("head")
            sources = [build.get("source") or {} for build in _builds_there(cfg, record)]
            newest_tag = problem = None
            if ref in refs["tags"] or ref_kind == "tag":
                try:
                    newest_tag = github.latest_tag(repo)
                except github.NotFound:                 # tags, and no page of releases
                    pass
                except github.GitHubError as error:
                    problem = str(error)
            available = wanted = None
            if newest_tag and _is_new(newest_tag, refs["tags"].get(newest_tag), sources):
                available = wanted = newest_tag
            elif head and head not in _commits(sources):
                wanted = ref or "HEAD"
                available = "%s@%s" % (wanted, head[:7])
            elif not (head or newest_tag or problem) and ref_kind != "commit":      # a commit never changes
                problem = "its %s %s is no longer on %s" % (ref_kind or "branch or tag", ref or "HEAD", site)
            found.append({"runner": runner_id, "kind": "rebuild", "current": "%s@%s" % (
                ref or "source", str(built.get("commit") or "")[:7]), "available": available})
            if available:                               # what Rebuild asks for, and the commit where it is a tag
                found[-1].update(ref=wanted, commit=refs["tags"].get(wanted))
            if problem:
                found[-1]["error"] = problem
        if source.get("original_path"):
            path = source["original_path"]
            changed = problem = None
            if os.path.isfile(path):
                try:
                    info = os.stat(path)
                    if info.st_size != source.get("original_bytes") \
                            or info.st_mtime_ns != source.get("original_mtime_ns"):
                        sha = fetch.sha256_file(path)
                        known = {(build.get("exe") or {}).get("sha256") for build in builds}
                        changed = None if sha in known else "exe %s" % sha[:8]
                except OSError as error:
                    problem = "its program cannot be read (%s)" % (error.strerror or type(error).__name__)
            elif not repo:                              # one from a repository was asked for there
                problem = "the program it was picked from is no longer there"
            found.append({"runner": runner_id, "kind": "picked-changed", "current": source.get("file_name"),
                          "available": changed,
                          "text": ("%s changed since it was added: add it as a new build?" % source.get("file_name"))
                          if changed else None, "missing": not os.path.isfile(path)})
            if problem:
                found[-1]["error"] = problem
        if repo:
            record["unavailable_since"] = None
    except (github.NotFound, github.Blocked) as error:
        record["unavailable_since"] = record.get("unavailable_since") or _now()
        found.append(_unavailable_result(runner_id, "release" if release_build else "rebuild", error, record))
    except Exception as error:                          # no answer, or other trouble: the next runner is still asked
        found.append({"runner": runner_id, "kind": "release" if release_build else "rebuild", "current": None,
                      "available": None, "error": str(error) or type(error).__name__})
    return record, found


def _ask_now(cfg, runner_id):
    """Look for one runner's update now and keep the answer in its record: the results of _check_one. What changed in
    the record while its site was asked (a new name, a new build) stays, and no build that came in meanwhile is offered;
    UnknownRunner when the runner is gone."""
    asked, results = _check_one(cfg, runner_id)
    with _lock:
        record = get_runner(cfg, runner_id)
        record["unavailable_since"] = asked.get("unavailable_since")
        record["release_files"] = dict(record.get("release_files") or {}, **asked.get("release_files") or {})
        record["update"] = _still_open({"checked_utc": _now(), "checked_epoch": time.time(), "results": results},
                                       _builds_there(cfg, record))
        _save_runner(cfg, record)
    return record["update"]["results"]


def check_updates(cfg, runner_id=None, max_age_s=None):
    """[{runner, kind: release/rebuild/picked-changed, current, available, error}] for one runner or all; a rebuild that
    is available also names its ref. Releases from the web redirect of releases/latest (no API request; on another site
    than GitHub one) and, for one that is not there, its file (_learn_file: one API request), source builds from the
    refs advertisement (no API request), picked programs from their file.
    Never installs anything. max_age_s skips runners checked more recently and answers their last result (the app's
    start-up check uses 6 h). Never during a run (design 4.5): while a benchmark or a job is live, nothing is asked or
    hashed and each runner's last result is answered."""
    found = []
    live = run_live(cfg)
    for identifier in ([runner_id] if runner_id else runner_ids(cfg)):
        try:
            record = get_runner(cfg, identifier)
        except LibraryError:
            if runner_id:
                raise
            continue
        update = record.get("update") or {}
        recent = max_age_s is not None and update.get("checked_epoch") and \
            time.time() - update["checked_epoch"] < max_age_s
        if live or recent:
            found += update.get("results") or []
            continue
        try:
            found += _ask_now(cfg, identifier)
        except UnknownRunner:                           # removed meanwhile
            if runner_id:
                raise
    return found


def look_for_updates(cfg, progress=None, cancel=None):
    """"Check for updates" on the Runners tab, as a task: every runner of the library is asked now, whenever the last
    look was. {asked, of, updates, message}: the message is the line the page shows (_looked_words). Never during a
    run: a benchmark that starts meanwhile ends the look before the next runner. Never installs anything. A look that
    learned nothing of any runner has failed: LibraryError with the same line."""
    ids = runner_ids(cfg)
    asked, stopped = [], False
    for number, runner_id in enumerate(ids, 1):
        _check_cancel(cancel)
        stopped = run_live(cfg)
        if stopped:
            break
        try:
            record = get_runner(cfg, runner_id)
            name = record.get("display_name") or record.get("name") or runner_id
            _report(progress, line="looking for updates of %s (%d of %d)" % (name, number, len(ids)))
            asked.append((name, _ask_now(cfg, runner_id)))
        except UnknownRunner:                           # removed meanwhile
            continue
        except Exception as error:                      # one runner's trouble does not end the look
            asked.append((name, [{"error": str(error) or type(error).__name__}]))
    words, updates, learned = _looked_words(asked)
    if stopped:
        words.insert(0, "Stopped, because a benchmark or Play started: %d of %d runners were checked."
                     % (len(asked), len(ids)))
    message = " ".join(words) or "There is no runner in your library yet."
    if words and not learned:
        raise LibraryError(message)
    return {"asked": len(asked), "of": len(ids), "updates": updates, "message": message}


def _looked_words(asked):
    """(what a look found, as sentences; how many runners have an update; of how many there was an answer, also one that
    names no newest release). The sentences: the updates; else that there are none, naming the runners this is true of
    when others could not be asked; then those, with the reason. asked: [(name, results of _check_one)]."""
    updates, same, failed = [], [], {}
    for name, results in asked:
        newer = next((item for item in results if item.get("available")), None)
        problem = next((item["error"] for item in results if item.get("error")), None)
        if newer:
            updates.append("%s (%s)" % (name, "its program has changed" if newer["kind"] == "picked-changed"
                                        else newer["available"]))
        elif problem or not results:
            failed.setdefault(problem or "rbench has no build of it to compare with", []).append(name)
        else:
            same.append(name)
    words = []
    if updates:
        words.append("%d update%s found: %s." % (len(updates), "" if len(updates) == 1 else "s", ", ".join(updates)))
    elif same:
        words.append("No updates found%s." % (" for " + ", ".join(same) if failed else ""))
    for problem, names in failed.items():
        words.append("%s could not be checked: %s." % (", ".join(names), problem.rstrip(".")))
    answered = sum(len(names) for problem, names in failed.items() if problem.endswith(NO_NEWEST))
    return words, len(updates), len(updates) + len(same) + answered


# ---------------------------------------------------------------- remove, rename, default, caches

def remove_build(cfg, runner_id, key):
    """Move a build and its hosts to the Recycle Bin (results keep their build records, and runner.json what is known of
    its NVIDIA profile: the driver keeps the profile, and the build can be added again). Refused during a run."""
    refuse_while_running(cfg, "Removing a build")
    refuse_while_building(cfg, "Removing a build", runner_id)
    build = get_build(cfg, runner_id, key)
    with _lock:
        root = runner_dir(cfg, runner_id)
        hosts = hosts_dir(cfg, runner_id)
        for name in sorted(os.listdir(hosts)) if os.path.isdir(hosts) else []:
            if name.startswith(key + "-"):
                _trash_inside(os.path.join(hosts, name), root)
        _trash_inside(build_dir(cfg, runner_id, key), root)
        record = get_runner(cfg, runner_id)
        _name_nvprofile(record, build)
        if record.get("default_build") == key:
            remaining = [build["key"] for build in list_builds(cfg, runner_id)]
            record["default_build"] = remaining[0] if remaining else None
        _save_runner(cfg, record)
        _settle(cfg, runner_id)                         # a pre-release that is left alone holds an older release back
    return None


def remove_runner(cfg, runner_id):
    """Move a runner's folder (builds, hosts, cache, source) to the Recycle Bin, and after it rbench's copies of its
    launcher. Results and saves stay, and so does what tells whose they are (removed_runners). Returns {launcher}: None
    without such a copy, else what became of it (launchers.remove)."""
    from . import launchers
    refuse_while_running(cfg, "Removing a runner")
    refuse_while_building(cfg, "Removing a runner", runner_id)
    record = get_runner(cfg, runner_id)
    launchers.refuse_while_open(cfg, runner_id)
    copied = bool(launchers.copies(cfg, runner_id))
    with _lock:
        _keep_removed(cfg, record)
        _trash_inside(runner_dir(cfg, runner_id), runners_root(cfg))
    return {"launcher": launchers.remove(cfg, runner_id, forget=False) if copied else None}


# What a build from source puts into its runner's folder before there is a runner.
SOURCE_ITEMS = {"source", "target", "logs", "pending.json", "build.lock"}


def _leftover(cfg, runner_id):
    """(what source_leftovers says of this folder, the paths that go when the user removes it), or None."""
    folder = runner_dir(cfg, runner_id)
    paths = [path for path in (source_dir(cfg, runner_id), target_dir(cfg, runner_id)) if os.path.isdir(path)]
    if not paths:
        return None
    try:
        if os.path.isfile(os.path.join(folder, "runner.json")):
            builds = builds_dir(cfg, runner_id)
            if any(name.startswith("src-") for name in (os.listdir(builds) if os.path.isdir(builds) else [])):
                return None
            repo, runner = (get_runner(cfg, runner_id).get("source") or {}).get("repo"), True
        elif set(os.listdir(folder)) <= SOURCE_ITEMS:
            repo, runner, paths = read_json(os.path.join(folder, "pending.json")).get("repo"), False, [folder]
        else:
            return None
    except (LibraryError, OSError, ValueError):
        return None
    return {"id": runner_id, "repo": repo, "name": github.name_of(str(repo or "")) or runner_id,
            "in_library": runner}, paths


def source_leftovers(cfg):
    """What builds from source left behind without adding anything, because they failed or were cancelled, under this
    rbench or an earlier one: [{id, repo, name, in_library, bytes}]. It is kept, because the next try is much faster
    with the checkout and cargo's target folder, but it can be over a gigabyte and no card shows it. Not in the list: a
    build that runs, a runner that has a build made here (its Rebuild uses the folders), and a folder without a runner
    that holds anything a source build does not put there."""
    root, busy, found = runners_root(cfg), build_running(cfg), []
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        left = _leftover(cfg, name) if RUNNER_ID.match(name) and name not in busy else None
        if left:
            found.append(dict(left[0], bytes=sum(_folder_bytes(path) for path in left[1])))
    return found


def remove_leftover(cfg, runner_id):
    """Move what source_leftovers lists for this id to the Recycle Bin: the whole folder when there is no runner, else
    only source\\ and target\\ of the runner. No build of the project can begin meanwhile."""
    from . import source_build
    what = "Removing what a source build left"
    refuse_while_running(cfg, what)
    refuse_while_building(cfg, what, check_runner_id(runner_id))
    source_build._register(runner_id, None)
    try:
        with _lock:
            left = _leftover(cfg, runner_id)
            if left is None:
                raise UnknownRunner("nothing of a source build is left there")
            for path in left[1]:
                _trash_inside(path, runners_root(cfg))
    finally:
        source_build._unregister(runner_id)


def rename_runner(cfg, runner_id, display_name=None, default_build=None):
    """Change the display name (the id never changes) and/or the default build; returns runner.json."""
    with _lock:
        record = get_runner(cfg, runner_id)
        if display_name is not None:
            text = clean_display_name(display_name, "")
            if not text:
                raise LibraryError("a runner needs a name")
            record["display_name"] = record["name"] = text
        if default_build is not None:
            get_build(cfg, runner_id, default_build)
            record["default_build"] = default_build
        return _save_runner(cfg, record)


def set_default_build(cfg, runner_id, key):
    return rename_runner(cfg, runner_id, default_build=key)


def clear_cache(cfg, runner_id):
    """Move the runner's cache\\ to the Recycle Bin (the next start of each build is slow); {bytes_freed}: what the
    drive has back once the bin is emptied, not before. Refused during a run."""
    refuse_while_running(cfg, "Clearing a cache")
    get_runner(cfg, runner_id)
    folder = cache_dir(cfg, runner_id)
    size = _folder_bytes(folder) if os.path.isdir(folder) else 0
    with _lock:
        _trash_inside(folder, runner_dir(cfg, runner_id))
    return {"bytes_freed": size}


# ---------------------------------------------------------------- moving the data folders

def _dest_problems(what, dest):
    """The path rules (paths.check_path) for a new runs or library folder, tested with the longest name it must hold
    (paths.SAMPLE_RUN_NAME, a host folder of paths.SAMPLE_HOST_PARTS), as paths.check_data_paths does."""
    problems = list(paths.check_path(dest, "folder"))
    if what == "runs":
        sample, kind = os.path.join(dest, paths.SAMPLE_RUN_NAME), "run"
    else:
        sample, kind = os.path.join(dest, *paths.SAMPLE_HOST_PARTS), "host"
    for problem in paths.check_path(sample, kind):
        if not problem.startswith(("the path is not plain ASCII", "the path contains a space")):
            problems.append(problem.replace(repr(sample), repr(sample) + " (a sample of the longest name the folder "
                                            "must hold)"))
    return problems


def _old_form(cfg):
    """True when cfg came from a configuration file of the old form (config.load_config sets _settings_path None):
    its settings are never written, so its folders cannot be moved here."""
    return "_settings_path" in cfg and not cfg["_settings_path"]


def _save_setting(cfg, key, value):
    """Write one settings.json key: config.save_cfg_settings of WP-A for a configuration that config.load_config
    made from settings.json (it has _settings_path); else (a configuration dict made by hand) a read, merge and
    atomic replace of <data root>\\settings.json (paths.settings_path)."""
    from . import config
    if cfg.get("_settings_path"):
        config.save_cfg_settings(cfg, {key: value})
    else:
        path = paths.settings_path(cfg)
        try:
            settings = read_json(path)
        except FileNotFoundError:
            settings = {"schema": "rbench-settings-1"}
        settings[key] = value
        write_json(path, settings)
    cfg[key] = value


def _missing_folders(path):
    """The folders of path that do not exist yet, deepest first."""
    missing = []
    while not os.path.exists(path):
        missing.append(path)
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return missing


def _unsafe(what, dest, problems):
    return Refused("%s cannot hold the %s safely, because other accounts on this PC could change what is in it: %s. "
                   "Choose a folder that only you and administrators can change, such as a new folder directly on a "
                   "drive" % (dest, what, "; ".join(problems)))


@contextlib.contextmanager
def _reading(path):
    """Say which file or folder of the user's data cannot be read (one that another program holds open, say)."""
    try:
        yield
    except OSError as error:
        raise LibraryError("%s cannot be read (%s). Nothing was changed: rbench still uses the old folder" % (
            error.filename or path, error.strerror or error)) from error


def walk_data(folder):
    """os.walk of a folder of the user's data; nothing when it does not exist, LibraryError when it or a folder in it
    cannot be read (os.walk by itself leaves that one out without a word)."""
    def stop(error):
        if error.filename != folder or not isinstance(error, FileNotFoundError):
            raise error

    with _reading(folder):
        yield from os.walk(folder, onerror=stop)


def copy_folders(pairs, progress=None, cancel=None):
    """Copy the folders of pairs ([(source, dest)]) with all that is in them and check each copy by its SHA-256;
    returns (files, bytes). Nothing is written over and nothing removed: that is the caller's. LibraryError names what
    cannot be read, and a link to a folder: what it leads to would be missing in the copy."""
    files, folders, total, done = [], [], 0, 0
    for source, dest in pairs:
        for root, dirs, names in walk_data(source):
            dirs.sort()
            for path in [os.path.join(root, name) for name in dirs]:
                if os.path.islink(path) or os.path.isjunction(path):
                    raise LibraryError("%s is a link to another folder, and rbench does not copy links. Nothing was "
                                       "changed. Put the folder itself in its place, or remove the link" % path)
            inside = os.path.normpath(os.path.join(dest, os.path.relpath(root, source)))
            folders += [os.path.join(inside, name) for name in dirs]
            files += [(os.path.join(root, name), os.path.join(inside, name)) for name in sorted(names)]
    for path, _target in files:
        with _reading(path):
            total += os.path.getsize(path)
    for path, target in files:
        _check_cancel(cancel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        digest = hashlib.sha256()
        with _reading(path):
            reader = open(path, "rb")
        with reader, open(target, "xb") as writer:
            while True:
                _check_cancel(cancel)
                with _reading(path):
                    block = reader.read(1 << 20)
                if not block:
                    break
                digest.update(block)
                writer.write(block)
                done += len(block)
                _report(progress, bytes=done, total=total)
        shutil.copystat(path, target)
        if fetch.sha256_file(target) != digest.hexdigest():
            raise LibraryError("the copy of %s does not match the original; nothing was moved" % path)
    for folder in folders:
        os.makedirs(folder, exist_ok=True)
    _check_cancel(cancel)
    return len(files), done


def move_data(cfg, what, dest, progress=None, cancel=None):
    """Move the library or the runs folder to dest: copy every file, verify each copy by its SHA-256, switch the
    setting (library_dir or runs_dir), and only then move the old folder to the Recycle Bin. A cancelled or failed
    move removes the copy and changes nothing else. Refused during a run or a source build. Returns {what, from, to,
    files, bytes, recycled}.

    The new folder is private (design 2.5), because the library holds programs and DLLs that the user's runners load
    and that apply_nvprofile starts with administrator rights: every folder the move makes gets the access list of
    winutil.make_private_folder (this user, SYSTEM, Administrators; nothing inherited), and an empty dest of the user's
    own that others could write into gets it too (its old list comes back when the move fails). Refused when someone
    else owns dest or could put another folder in its place on the way (winutil.private_path_problems)."""
    from . import save
    if what not in ("library", "runs"):
        raise LibraryError("what must be library or runs, not %r" % (what,))
    if _old_form(cfg):
        raise Refused("this configuration comes from a file of the old form (%s), which rbench never writes: set "
                      "%s_dir in that file instead" % (cfg.get("_path") or "unknown file", what))
    refuse_while_running(cfg, "Moving a data folder")
    refuse_while_building(cfg, "Moving a data folder")
    if activities():
        raise Busy("Moving a data folder is not possible while rbench is %s; wait for it or cancel it"
                   % ", ".join(activities()))
    source = os.path.abspath(library_dir(cfg) if what == "library" else runs_dir(cfg))
    dest = os.path.abspath(str(dest or ""))
    problems = _dest_problems(what, dest)
    if problems:
        raise Refused("%s cannot hold the %s: %s" % (dest, what, "; ".join(problems)))
    if os.path.normcase(source) == os.path.normcase(dest):
        raise Refused("the %s are already in %s" % (what, dest))
    if winutil.path_is_under(dest, source) or winutil.path_is_under(source, dest):
        raise Refused("the new folder must not lie inside the old one, nor the old one inside the new one")
    if os.path.exists(dest) and (not os.path.isdir(dest) or os.listdir(dest)):
        raise Refused("%s is not empty: choose a new or empty folder" % dest)
    trusted = winutil.trusted_sids()
    problems = winutil.private_path_problems(dest, leaf_rights=0, trusted=trusted)
    if problems:
        raise _unsafe(what, dest, problems)
    missing = _missing_folders(dest)
    made, old_dacl, copying = [], None, False
    try:
        for folder in reversed(missing):
            if winutil.make_private_folder(folder):
                made.append(folder)
        if dest not in made and winutil.folder_owner(dest) in trusted \
                and winutil.folder_access(dest, winutil.FOLDER_WRITE_RIGHTS, trusted):
            old_dacl = winutil.folder_dacl(dest)
            winutil.protect_private_folder(dest)
        # Checked again now that every folder exists: one made by someone else meanwhile is refused here.
        problems = winutil.private_path_problems(dest, trusted=trusted)
        if problems:
            raise _unsafe(what, dest, problems)
        if os.listdir(dest):
            raise Refused("%s is not empty: choose a new or empty folder" % dest)
        copying = True
        files, done = copy_folders([(source, dest)], progress, cancel)
        _save_setting(cfg, "library_dir" if what == "library" else "runs_dir", dest)
    except BaseException:
        copied = [dest] if dest in made else []
        if copying and not copied and os.path.isdir(dest):
            copied = [os.path.join(dest, name) for name in os.listdir(dest)]
        for target in copied:
            if os.path.isdir(target):
                with contextlib.suppress(OSError):
                    save._remove_tree(target)               # read-only files too (git's own)
            else:
                fetch.remove_quietly(target)
        if old_dacl is not None:
            with contextlib.suppress(OSError):
                winutil.set_folder_dacl(dest, old_dacl)
        for folder in reversed(made):
            if folder != dest:
                with contextlib.suppress(OSError):
                    os.rmdir(folder)
        raise
    recycled = False
    if os.path.isdir(source):
        try:
            recycled = bool(trash(source))
        except LibraryError:
            recycled = False
    return {"what": what, "from": source, "to": dest, "files": files, "bytes": done, "recycled": recycled}


# ---------------------------------------------------------------- NVIDIA profile

def nvprofile_text(code):
    """(state, plain sentence) for an exit code of "<runner> nvprofile" (0 set, 1 failed, 2 needs administrator,
    3 nothing to do)."""
    if code in NVPROFILE_TEXT:
        return NVPROFILE_TEXT[code]
    return "unknown", "The runner ended with exit code %s; the NVIDIA profile state is not known." % code


def _keep_nvprofile(cfg, runner_id, key, **found):
    with _lock:
        record = get_runner(cfg, runner_id)
        known, entry = record.get("nvprofile"), dict(found, utc=_now())
        record["nvprofile"] = dict(known if isinstance(known, dict) else {}, **{key: entry})
        _save_runner(cfg, record)
    return entry


def _run_look(exe, environ):
    """The exit code of "<exe> nvprofile --check", None when it does not start or end. It gets standard rights also
    when rbench has administrator rights: then it could not write the profile, whatever it does."""
    job = winutil.kill_on_close_job()
    try:
        process = elevate.spawn([exe, "nvprofile", "--check"], environ, os.path.dirname(exe), rights="standard",
                                job=job, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=winutil.CREATE_NO_WINDOW)
        with process:
            return process.wait(NVPROFILE_LOOK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        winutil.close_handle(job)               # ends a program that did not end by itself


def look_nvprofile(cfg, runner_id, key, exe):
    """Ask a build's program (exe: that of its host) whether its NVIDIA profile is set, and keep the answer: the entry
    of runner.json nvprofile, with "by": "runner". None when it does not tell; what was known then stays. Only for a
    start that the user asked for: "Apply NVIDIA profile", Play and a run.

    Only a program whose own help names the option is asked. What another does with it is not known: one that reads
    its command line in full ends with an error, but one that looks at the first word alone would set the profile,
    and one that does not know the command could start the game."""
    exe_record = get_build(cfg, runner_id, key).get("exe") or {}
    features = exe_record.get("features") or {}
    known = features.get("nvprofile_check")
    if known is None:                           # a build that was added before rbench looked for this
        known = features.get("nvprofile") and inspect_exe.says(exe, "nvprofile_check")
    if not known:
        return None
    from . import runners
    strip = runners.strip_prefixes(runners.resolve(cfg, runner_id, key))
    code = _run_look(exe, {name: value for name, value in os.environ.items() if not name.upper().startswith(strip)})
    if code not in NVPROFILE_LOOK:
        return None
    return _keep_nvprofile(cfg, runner_id, key, state=NVPROFILE_LOOK[code][0], code=code, by="runner")


def apply_nvprofile(cfg, runner_id, key, owner_hwnd=None):
    """_apply_nvprofile, once at a time: a second press would ask for administrator rights a second time."""
    if not _nvprofile_lock.acquire(blocking=False):
        raise Refused("rbench is setting an NVIDIA profile already: answer Windows' prompt for administrator rights, "
                      "or wait a moment")
    try:
        return _apply_nvprofile(cfg, runner_id, key, owner_hwnd)
    finally:
        _nvprofile_lock.release()


def _apply_nvprofile(cfg, runner_id, key, owner_hwnd):
    """Run "<host exe> nvprofile" of a build with administrator rights (one prompt: elevate.run_elevated, design
    2.4) and say what happened: {code, state, text}. A program that can tell is asked first (look_nvprofile): when
    the profile is set already, there is no prompt. code is the runner's exit code (0 set, 1 failed, 2 needs
    administrator, 3 nothing to do), None when the prompt was declined, the start failed or the runner did not end
    within NVPROFILE_TIMEOUT_S. The host is synced first, so the program started is the build's own (checked by its
    SHA-256), and so is every file beside it: the payload must still match its record's tree hash (else Refused), and
    a host that is not an exact copy of it (a file added, missing or changed) is copied again before the start. When
    nothing was started, nothing was changed: what an exit code said before stays."""
    refuse_while_running(cfg, "Setting the NVIDIA profile")
    build = get_build(cfg, runner_id, key)
    features = (build.get("exe") or {}).get("features") or {}
    unknown = "this build has no nvprofile command, so rbench cannot set its NVIDIA profile"
    if features and not features.get("nvprofile"):
        raise Refused(unknown)
    from . import hosts

    def host_now(**options):
        try:
            return hosts.sync_host(cfg, runner_id, key, "shvi", **options)
        except hosts.HostError as error:                # its sentence says what to do
            raise Refused(str(error)) from None

    problem = hosts.payload_problem(cfg, runner_id, key)
    if problem:
        raise Refused("rbench will not start this build with administrator rights: %s; remove the build and add it "
                      "again" % problem)
    host = host_now()
    # The record of a build that was added before rbench looked for nvprofile_check also counts a source file's name.
    if "nvprofile_check" not in features and not inspect_exe.says(host["exe"], "nvprofile"):
        raise Refused(unknown)
    there = look_nvprofile(cfg, runner_id, key, host["exe"])
    if there and there["state"] != "unset":
        return {"code": there["code"], "state": there["state"], "text": NVPROFILE_LOOK[there["code"]][1]}
    if hosts.host_problem(cfg, runner_id, key, "shvi"):
        host = host_now(force=True)
        problem = hosts.host_problem(cfg, runner_id, key, "shvi")
        if problem:
            raise Refused("rbench will not start this build with administrator rights: %s" % problem)
    refuse_while_running(cfg, "Setting the NVIDIA profile")     # one can have begun since: the program was asked first
    handle = None
    try:
        handle = elevate.run_elevated(host["exe"], ["nvprofile"], owner_hwnd)
    except elevate.ElevationDeclined:
        result = {"code": None, "state": "declined",
                  "text": "The administrator prompt was declined: nothing was changed."}
    except OSError as error:
        result = {"code": None, "state": "failed", "text": "The runner could not be started with administrator "
                  "rights: %s" % (error.strerror or error)}
    if handle is not None:
        try:
            code = elevate.wait_handle(handle, NVPROFILE_TIMEOUT_S)
        finally:
            winutil.close_handle(handle)
        if code is None:
            result = {"code": None, "state": "timeout", "text": "The runner did not finish setting the NVIDIA "
                      "profile within %d s; its state is not known." % NVPROFILE_TIMEOUT_S}
        else:
            state, text = nvprofile_text(code)
            result = {"code": code, "state": state, "text": text}
    if handle is not None or _nvprofile_entry(get_runner(cfg, runner_id), key).get("code") is None:
        _keep_nvprofile(cfg, runner_id, key, state=result["state"], code=result["code"])
    return result
