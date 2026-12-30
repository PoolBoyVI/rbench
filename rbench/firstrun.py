# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The first-run setup wizard's backend (design 3.13, 7.3.11).

    STEPS = ("welcome", "game", "runtimes", "capture", "runner", "profile", "save", "flight_check", "done")
    steps(cfg) -> [{id, title, state: done/todo/optional/blocked, detail, required, skip}]
    act(cfg, step, payload, emitter, bridge=None, registry=None) -> dict

Actions by step (payload {"action": ..., ...}; the first action named is the default):

    welcome       check_paths {sizes} | choose_data_dir {path, make_private} | make_private {folder}
                  | open_folder {folder}                       paths.check_data_paths (A)
    game          check {path} | set {path}                      the game file: x64 PE, build stamp, image size
    runtimes      status | download {names} | cancel {task}      runtimes (E1), by the graphics vendor
    capture       status | test                                  capture.status / check_now (D)
    runner        status                                         library (E2)
    profile       scan | use {path} | play {runner, build}       save.find_profile_containers, play_once (A),
                                                                 save.snapshot_profile (B)
    save          scan | use {folder, container} | play {runner, build, data_dir}
                                                                 save.* (B), play_once(purpose="save")
    flight_check  status | run {runner, build} | skip            a zone-1 job labelled "setup check" (A)
    done          finish | reset                                 settings.setup_done

Long actions (downloads, Play once) answer {"task": id} and report through the task registry (tasks.py); the
flight check answers {"job": id}. A step that cannot do what was asked raises SetupError, whose .code is the API's
error code (invalid, busy, refused, not_found, elevation_declined).

Settings are written with config.save_cfg_settings (the settings.json the configuration came from); a
configuration dict made by hand (tests, a configuration file of the old form) changes in memory only.
"""
import contextlib
import copy
import ctypes
import os
import struct
import sys
import threading

from . import config, paths, tasks

STEPS = ("welcome", "game", "runtimes", "capture", "runner", "profile", "save", "flight_check", "done")
TITLES = {"welcome": "Welcome and data folder", "game": "Game file", "runtimes": "Runtimes", "capture": "Frame capture",
          "runner": "First runner", "profile": "Title profile", "save": "Benchmark save",
          "flight_check": "Flight check", "done": "Done"}
REQUIRED = ("welcome", "game", "runtimes", "capture", "runner", "profile", "save")
SKIPPABLE = ("flight_check",)
# Not needed for a fake-mode setup: no game, no capture, no downloads, and the fake runner needs neither a title
# profile nor a save (Home's readiness says the same: one source of truth).
FAKE_OPTIONAL = ("game", "runtimes", "capture", "profile", "save")
FAKE_NOT_NEEDED = "not needed in fake mode"

# The game file rbench supports (design 3.12): its PE header's build stamp and image size.
GAME_EXE_NAME = "game_scarlett_master.exe"
GAME_TIME_DATE_STAMP = 0x6AF783D4
GAME_SIZE_OF_IMAGE = 184995840
IMAGE_FILE_MACHINE_AMD64 = 0x8664
IMAGE_FILE_DLL = 0x2000

FLIGHT_LABEL = "setup check"
FLIGHT_ZONES = "1"
SAVE_HELP = ("rbench needs a manual save made in free roam, outside a mission. If you have none, use \"Play once "
             "to make a save\": rbench starts the runner normally (no benchmark), you play until free roam, save "
             "manually in the pause menu and quit; the new slot is then listed here.")
PROFILE_HELP = ("No settings profile was found. Use \"Play once\": rbench starts the runner normally in a fresh "
                "folder, you accept the terms, set the brightness and quit; rbench then keeps a copy of the profile.")
# Owner-only access for a data folder rbench makes (design 2.5): this user, SYSTEM and Administrators.
PRIVATE_SDDL = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;%s)"

# In a chosen data folder: the copies that are not complete yet (_bring).
MOVING = "rbench-moving"
# How many folders below one of paths.FOLDER_WORDS hold things of their own (each run; what Play keeps for each runner,
# and the main save with the earlier ones; each snapshot and Play once folder, below its kind). The library is one.
_SEPARATE = {"runs": 1, "play": 1, "snapshots": 2, "library": 0}
# The tasks that write into the data folders, and what a refusal says about them.
_WRITING_TASKS = ("download", "unpack", "build", "runtimes", "move", "vise", "play", "launcher")
_TASK_WORDS = {"unpack": "a runner is being added", "build": "a source build is running",
               "move": "a data folder is being moved", "play": "Play is running",
               "updates": "rbench is looking for updates", "launcher": "a launcher is being made ready"}
# What a chosen data folder held already, for the message of _brought, which says of the saves whose they are.
_KEPT_WORDS = (("library", "a runner library"), ("runs", "some of the runs"), ("snapshots", "some of the snapshots"))

_session_lock = threading.Lock()
_session = {}                          # per data root: {"capture": last check_now answer}


class SetupError(Exception):
    """A setup action that cannot be done; .code is the API's error code."""

    def __init__(self, code, message, **extra):
        Exception.__init__(self, message)
        self.code = code
        self.extra = extra


def _module(name):
    import importlib
    return importlib.import_module("rbench." + name)


def _state(cfg):
    key = os.path.normcase(os.path.abspath((cfg or {}).get("work_dir") or paths.data_root()))
    with _session_lock:
        return _session.setdefault(key, {})


def reset_session():
    """Forget what this process saw (tests)."""
    with _session_lock:
        _session.clear()


# ---------------------------------------------------------------- settings

def _merge(base, change):
    for key, value in change.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = copy.deepcopy(value)


def save_settings(cfg, partial):
    """Write a partial settings change where cfg came from; a configuration made by hand changes in memory only.
    Returns True when settings.json was written."""
    if cfg.get("_settings_path"):
        try:
            config.save_cfg_settings(cfg, partial)
        except config.ConfigError as error:
            raise SetupError("invalid", str(error))
        return True
    _merge(cfg, partial)
    return False


# ---------------------------------------------------------------- step 1: the data folder

def check_paths(cfg, sizes=False):
    """The data folder check of step 1: {ok, source, folders, problem, breaks_rule, proposal, data_dir, runs_dir,
    library_dir, snapshots_dir, play_dir, private_offer}. source is default, or chosen when the settings place one of
    the folders. problem is the first problem as a sentence; breaks_rule is true when a folder breaks the path rules:
    the step then offers proposal with one press ("choose_data_dir"), and that ends it.
    private_offer lists the chosen folders that others may change and that "make_private" can fix ([{folder, path}]).
    sizes adds {data, runs, library, snapshots, play: bytes} (Settings)."""
    folders = paths.check_data_paths(cfg)
    failing = [item for item in folders if item["problems"]]
    broken = paths.rule_sentences(folders)
    result = {"ok": not failing, "folders": folders, "problem": None, "breaks_rule": bool(broken),
              "source": "chosen" if any((cfg or {}).get(key) for key in config.FOLDER_KEYS) else "default",
              "proposal": _proposal(cfg) if broken else paths.propose_data_dir(),
              "data_dir": (cfg or {}).get("work_dir") or paths.data_root(), "private_offer": []}
    result.update({item["folder"] + "_dir": item["path"] for item in folders})
    for item in folders:
        if item.get("access"):
            checked = paths.access_check(item["path"])
            if checked["exists"] and checked["problems"] and checked["fixable"]:
                result["private_offer"].append({"folder": item["folder"], "path": item["path"]})
    if sizes:
        result["sizes"] = {key: folder_bytes(result[key + "_dir"]) for key in ("data",) + tuple(paths.FOLDER_WORDS)}
    if broken:
        result["problem"] = broken[0]
    elif failing:
        item = failing[0]
        result["problem"] = "the %s %s: %s" % (item["words"], item["path"], "; ".join(item["problems"]))
    return result


def _proposal(cfg):
    """The folder that step 1 offers with one press: the one that holds the chosen runs and library already (never a
    whole drive), else <system drive>\\rbench-data. A folder that is another user's, holds other files or cannot take
    what is taken along (_no_room) is left out: then <system drive>\\rbench-data with a number behind it."""
    chosen, first = os.path.dirname(paths.runs_dir(cfg)), paths.propose_data_dir()
    again = [paths.runs_dir(cfg), paths.library_dir(cfg)] == [os.path.join(chosen, name) for name in
                                                              ("runs", "library")] \
        and os.path.dirname(chosen) != chosen and not folder_problems(chosen) and not _away(chosen)
    for path in ([chosen] if again else []) + [first] + ["%s-%d" % (first, number) for number in range(2, 10)]:
        try:
            if (not os.path.lexists(path) or _fits(cfg, path) and not paths.access_check(path)["owner"]) and \
                    not _no_room(path, _placing(cfg, path)[1]):
                return path
        except (OSError, SetupError):               # another user's private folder; old data that cannot be read
            continue
    return first


def _fits(cfg, path):
    """False when the existing folder path cannot become the data folder because of the other files in it. They do not
    matter where a chosen folder lies already, but for a whole drive, and for a folder that others may change: making
    it private would take those files from them. Raises OSError when path cannot be read."""
    others = _other_files(path)
    holds = [os.path.normcase(os.path.dirname(cfg[key])) for key in config.FOLDER_KEYS if cfg.get(key)]
    return not others or MOVING not in others and os.path.normcase(path) in holds and \
        os.path.dirname(path) != path and not paths.access_problems(path)


def _other_files(folder):
    """The names in a folder that are not a data folder's: MOVING is one only while it holds nothing but copies,
    because _bring removes it. Raises OSError when the folder cannot be read."""
    return [name for name in os.listdir(folder) if name.lower() not in paths.FOLDER_WORDS and (
        name != MOVING or _other_files(os.path.join(folder, name)))]


def folder_bytes(folder):
    """The size of what is in a folder (links and junctions are not followed); 0 when it does not exist."""
    total = 0
    stack = [folder]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink() or _is_reparse_point(entry):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(entry.path)
                else:
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


def _is_reparse_point(entry):
    try:
        return bool(getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def _is_reparse_point_path(path):
    try:
        return bool(getattr(os.lstat(path), "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def folder_problems(path):
    """The path rules for a chosen data folder, tested with the longest names it must hold (2.5)."""
    if not isinstance(path, str) or not path.strip():
        return ["no folder was named"]
    path = path.strip()
    if not os.path.isabs(path):
        return ["the folder must be a full path (for example %s)" % paths.propose_data_dir()]
    problems = list(paths.check_path(path, "folder"))
    for sample, kind in ((os.path.join(path, "runs", paths.SAMPLE_RUN_NAME), "run"),
                         (os.path.join(path, "library", *paths.SAMPLE_HOST_PARTS), "host")):
        for text in paths.check_path(sample, kind):
            if text not in problems and not text.startswith(("the path is not plain ASCII",
                                                             "the path contains a space")):
                problems.append(text.replace(repr(sample), repr(sample) + " (a sample of the longest name the "
                                             "folder must hold)"))
    return problems


def _has_files(folder):
    """True when a folder holds a file or a link to a folder. SetupError when it cannot be read: nobody knows then. A
    folder on a drive that is not connected cannot be used and holds nothing here: the user chooses another one."""
    if _away(folder):
        return False
    library = _module("library")
    try:
        return any(names or any(os.path.islink(os.path.join(root, name)) for name in dirs)
                   for root, dirs, names in library.walk_data(folder))
    except library.LibraryError as error:
        raise SetupError("refused", str(error))


def _same_folder(one, other):
    """True when two paths name the same folder, also by a link or a short name."""
    try:
        return os.path.normcase(os.path.abspath(one)) == os.path.normcase(os.path.abspath(other)) or \
            os.path.samefile(one, other)
    except OSError:                                 # one of them does not exist
        return False


def _inside(path, folder):
    """True when path is folder or lies in it, wherever links lead."""
    path, folder = [os.path.join(os.path.normcase(os.path.realpath(item)), "") for item in (path, folder)]
    return path.startswith(folder)


def _away(path):
    """True when the drive of a path is not there (an external drive that is not connected)."""
    return not os.path.exists(os.path.join(os.path.splitdrive(path)[0], os.sep))


class _Win:
    """The Windows security functions the data folder needs (loaded on first use)."""
    _loaded = None

    @classmethod
    def get(cls):
        if cls._loaded is None:
            import ctypes.wintypes as wt
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
                wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
            advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wt.BOOL
            advapi32.GetSecurityDescriptorDacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.BOOL),
                                                           ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.BOOL)]
            advapi32.GetSecurityDescriptorDacl.restype = wt.BOOL
            advapi32.GetSecurityDescriptorOwner.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                                            ctypes.POINTER(wt.BOOL)]
            advapi32.GetSecurityDescriptorOwner.restype = wt.BOOL
            advapi32.SetNamedSecurityInfoW.argtypes = [wt.LPWSTR, ctypes.c_int, wt.DWORD, ctypes.c_void_p,
                                                       ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            advapi32.SetNamedSecurityInfoW.restype = wt.DWORD
            advapi32.InitializeAcl.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD]
            advapi32.InitializeAcl.restype = wt.BOOL
            kernel32.CreateDirectoryW.argtypes = [wt.LPCWSTR, ctypes.c_void_p]
            kernel32.CreateDirectoryW.restype = wt.BOOL
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            cls._loaded = (advapi32, kernel32, wt)
        return cls._loaded


_OWNER_SECURITY_INFORMATION = 0x1
_DACL_SECURITY_INFORMATION = 0x4
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_UNPROTECTED_DACL_SECURITY_INFORMATION = 0x20000000


def _private_descriptor(user_sid, with_owner=False):
    """A self-relative security descriptor of PRIVATE_SDDL (owner user_sid when with_owner); LocalFree it."""
    advapi32, _kernel32, _wt = _Win.get()
    descriptor = ctypes.c_void_p()
    text = ("O:%s" % user_sid if with_owner else "") + PRIVATE_SDDL % user_sid
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(text, 1, ctypes.byref(descriptor), None):
        raise OSError(ctypes.get_last_error(), "the data folder's access list could not be made")
    return descriptor


def _set_security(path, info, owner=None, dacl=None):
    advapi32, _kernel32, _wt = _Win.get()
    code = advapi32.SetNamedSecurityInfoW(path, 1, info, owner, None, dacl, None)        # SE_FILE_OBJECT
    if code != 0:
        raise OSError(code, ctypes.FormatError(code).strip() if hasattr(ctypes, "FormatError") else
                      "error %d" % code, path)


def _set_private(path, user_sid, set_owner):
    """Give path PRIVATE_SDDL as its own, protected list (Windows passes it on to what inside inherits) and, with
    set_owner, this user as its owner."""
    advapi32, kernel32, wt = _Win.get()
    descriptor = _private_descriptor(user_sid, with_owner=set_owner)
    try:
        present, defaulted = wt.BOOL(), wt.BOOL()
        dacl, owner = ctypes.c_void_p(), ctypes.c_void_p()
        if not advapi32.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present), ctypes.byref(dacl),
                                                  ctypes.byref(defaulted)):
            raise OSError(ctypes.get_last_error(), "the data folder's access list could not be read")
        info = _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION
        if set_owner:
            if not advapi32.GetSecurityDescriptorOwner(descriptor, ctypes.byref(owner), ctypes.byref(defaulted)):
                raise OSError(ctypes.get_last_error(), "the data folder's owner could not be read")
            info |= _OWNER_SECURITY_INFORMATION
        _set_security(path, info, owner.value if set_owner else None, dacl.value)
    finally:
        kernel32.LocalFree(descriptor)


def _set_owner_only(path, user_sid):
    advapi32, kernel32, wt = _Win.get()
    descriptor = _private_descriptor(user_sid, with_owner=True)
    try:
        owner, defaulted = ctypes.c_void_p(), wt.BOOL()
        if not advapi32.GetSecurityDescriptorOwner(descriptor, ctypes.byref(owner), ctypes.byref(defaulted)):
            raise OSError(ctypes.get_last_error(), "the owner could not be read")
        _set_security(path, _OWNER_SECURITY_INFORMATION, owner.value, None)
    finally:
        kernel32.LocalFree(descriptor)


def _inherit_only(path):
    """Drop path's own access entries: it then has only what it inherits from the folder above."""
    advapi32, _kernel32, _wt = _Win.get()
    empty = ctypes.create_string_buffer(64)
    if not advapi32.InitializeAcl(empty, 64, 2):                                     # ACL_REVISION
        raise OSError(ctypes.get_last_error(), "an empty access list could not be made")
    _set_security(path, _DACL_SECURITY_INFORMATION | _UNPROTECTED_DACL_SECURITY_INFORMATION, None,
                  ctypes.addressof(empty))


def _tree(folder):
    """Every file and folder inside folder, folders before what is in them: [(path, is_folder)]. A junction or a
    link inside is refused (changing permissions through it would reach somewhere else)."""
    found, stack = [], [folder]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda entry: entry.name)
        except OSError as error:
            raise SetupError("refused", "%s cannot be read: %s" % (current, error.strerror or error))
        for entry in entries:
            if entry.is_symlink() or _is_reparse_point(entry):
                raise SetupError("refused", "%s holds a junction or link (%s): choose a new folder instead"
                                 % (folder, entry.path))
            is_folder = entry.is_dir(follow_symlinks=False)
            found.append((entry.path, is_folder))
            if is_folder:
                stack.append(entry.path)
    return found


def make_folder_private(path, user_sid=None):
    """Give the existing folder path the private permissions of a data folder (PRIVATE_SDDL: this user, SYSTEM and
    Administrators, nothing inherited), this user as its owner when someone else owns it, and let everything inside
    take them (entries of their own are dropped). Refused before anything changes when the folder above lets others
    delete or replace it, when a junction or link is inside, or when the folder holds files and anything in it is
    owned by someone else (their files may have been put there). Returns {path, items}; raises SetupError."""
    path = os.path.normpath(os.path.abspath(path))
    if not os.path.isdir(path):
        raise SetupError("not_found", "%s is not a folder" % path)
    if os.path.islink(path) or _is_reparse_point_path(path):
        raise SetupError("refused", "%s is a junction or link to another folder: choose a new folder instead" % path)
    if sys.platform != "win32":
        os.chmod(path, 0o700)
        return {"path": path, "items": 0}
    user_sid = user_sid or paths.current_user_sid()
    checked = paths.access_check(path, user_sid)
    if not checked["fixable"]:
        raise SetupError("refused", "%s cannot be made private: %s; choose a folder directly on a drive (such as %s) "
                         "or in your user folder" % (path, "; ".join(checked["problems"]), paths.propose_data_dir()))
    items = _tree(path)
    has_files = any(not is_folder for _item, is_folder in items)
    found = {}
    try:
        for item in [path] + [item for item, _is_folder in items]:
            info = paths.read_access(item)
            found[item] = (info, paths.access_findings(info, None, user_sid))
    except OSError as error:
        raise SetupError("refused", "%s cannot be made private: %s" % (path, error.strerror or error))
    if has_files:
        for item, (_info, findings) in found.items():
            if findings["owner"]:
                raise SetupError("refused", "%s cannot be made private: %s is owned by %s, so someone else put it "
                                 "there; choose a new folder" % (path, item, paths.account_name(findings["owner"])))
    try:
        _set_private(path, user_sid, set_owner=bool(found[path][1]["owner"]))
        for item, _is_folder in items:
            info, findings = found[item]
            if findings["owner"]:
                _set_owner_only(item, user_sid)
            entries = info.get("entries")
            if not entries or any(not flags & paths.INHERITED_ACE for _kind, flags, _mask, _sid in entries):
                _inherit_only(item)
    except OSError as error:
        raise SetupError("refused", "the permissions of %s could not be changed (%s); choose a new folder"
                         % (path, error.strerror or error))
    left = list(paths.access_check(path, user_sid)["problems"])
    for item, _is_folder in items:
        try:
            findings = paths.access_findings(paths.read_access(item), None, user_sid)
        except OSError as error:
            left.append("%s: %s" % (item, error.strerror or error))
            continue
        if findings["owner"] or findings["writers"]:
            left.append("%s still lets %s change it" % (item, ", ".join(
                paths.account_name(sid) for sid in ([findings["owner"]] if findings["owner"] else []) +
                findings["writers"])))
    if left:
        raise SetupError("refused", "%s could not be made private: %s" % (path, "; ".join(left)))
    return {"path": path, "items": len(items)}


def _new_folder_problems(path, user_sid=None):
    """Why a private folder made at path could still be deleted or replaced by someone else: the nearest folder
    above that exists (the one it is made in) is owned by someone else or lets others delete, rename or replace what
    is in it (the check paths.access_check makes of the folder above a chosen one). Sentences; empty when it is
    safe."""
    checked = paths.access_check(path, user_sid)
    above = checked["target"]
    if checked.get("error"):
        return [checked["error"]]
    if sys.platform != "win32" or not checked["exists"] and above == checked["path"]:
        return []
    problems = []
    if checked["owner"]:
        problems.append("%s is owned by %s" % (above, paths.account_name(checked["owner"])))
    if checked["movers"]:
        problems.append("%s lets %s delete, rename or replace what is in it" % (above, ", ".join(
            paths.account_name(sid) for sid in checked["movers"])))
    return problems


def make_private_folder(path):
    """Create the folder path, and its missing parents, each with a protected access list: this user, SYSTEM and
    Administrators only (PRIVATE_SDDL). A folder that exists is left as it is. Returns True when path was made
    here."""
    path = os.path.abspath(path)
    if os.path.isdir(path):
        return False
    parent = os.path.dirname(path)
    if parent and parent != path and not os.path.isdir(parent):
        make_private_folder(parent)
    if sys.platform != "win32":
        os.mkdir(path, 0o700)
        return True
    import ctypes.wintypes as wt
    _advapi32, kernel32, _wt = _Win.get()

    class _SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]

    descriptor = _private_descriptor(paths.current_user_sid())
    try:
        attributes = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), descriptor, False)
        if not kernel32.CreateDirectoryW(path, ctypes.byref(attributes)):
            error = ctypes.get_last_error()
            if error != 183:                        # ERROR_ALREADY_EXISTS
                raise OSError(error, "the data folder could not be made", path)
            return False
    finally:
        kernel32.LocalFree(descriptor)
    return True


def _chosen_access(path):
    """What a chosen data folder, and the data folders in it that exist, let others do (sentences)."""
    problems = []
    for folder in [path] + [os.path.join(path, name) for name in paths.FOLDER_WORDS]:
        if folder == path or os.path.lexists(folder):
            for text in paths.access_problems(folder):
                if text not in problems:
                    problems.append(text)
    return problems


def _refuse_loose(path, problems, fixable):
    raise SetupError(
        "refused", "%s can be changed by other users of this PC: %s. rbench starts the runner programs kept in its "
        "data folder, so only you, SYSTEM and Administrators may change it. %s" % (
            path, "; ".join(problems), "Make it private (rbench gives it new permissions), or choose a new folder."
            if fixable else "Choose a folder directly on a drive (such as %s) or in your user folder."
            % paths.propose_data_dir()),
        access=problems, can_make_private=bool(fixable), path=path, proposal=paths.propose_data_dir())


def _placing(cfg, path):
    """What using path as the data folder changes: ({settings key: folder}, [(name, from, to)] of the folders whose
    files are taken along). Only a folder that breaks the path rules is taken along: one that holds files and can be
    used stays where it is (Settings moves the runs and the library). SetupError when every folder can be used and
    the runs or the library hold files, when others may change such a folder (its files are not trusted), and when a
    folder cannot be read."""
    change, along = {}, []
    folders = paths.check_data_paths(cfg)
    usable = not any(item["problems"] for item in folders)
    for item in folders:
        name, current, target = item["folder"], item["path"], os.path.join(path, item["folder"])
        if not _same_folder(current, target) and _has_files(current):
            if paths.breaks_rule(item) and not item["access"]:
                along.append((name, current, target))
            elif name in ("runs", "library") and (usable or item["access"]):
                raise SetupError("refused", "the %s folder %s already holds files: \"Move\" in Settings, Folders, "
                                 "takes them to another folder" % (name, current))
            else:
                continue
        change[name + "_dir"] = target
    return change, along


def _no_room(path, along):
    """Why path cannot take the folders of along (_placing), as a sentence; None when it can."""
    for name, source, target in along:
        if _inside(path, source) or _inside(source, path):
            return "%s and the old folder %s lie one inside the other" % (path, source)
        if name == "library" and os.path.lexists(target) and (not os.path.isdir(target) or _has_files(target)):
            return "%s holds a runner library already, and the one in %s cannot be mixed with it" % (path, source)
    return None


def _put(source, target, separate, placed, kept):
    """Rename source, a complete copy, to target. What target holds already is kept: then only what it lacks goes in,
    down to separate folders below it. placed lists what was put there, kept what was there."""
    save = _module("save")
    if not os.path.lexists(target) or os.path.isdir(target) and not _has_files(target):
        save._remove_tree(target)
        save._retry_busy(os.rename, source, target)
        placed.append(target)
    elif not separate or not os.path.isdir(source):
        kept.append(target)
    else:
        for name in sorted(os.listdir(source)):
            _put(os.path.join(source, name), os.path.join(target, name), separate - 1, placed, kept)


def _bring(cfg, path, change, along, progress=None, cancel=None):
    """The task of choose_data_dir: copy the folders of along into path, checked by their SHA-256, then switch the
    settings (change) in one write. The old folders are only read: they are in use until the switch, and stay as they
    are after it, but for settings of a play that was cut short, which first go back to their runner. A cancelled or
    failed copy leaves nothing. What path holds already is kept. message says where the data is now, what was kept, and
    that the old folders are still there."""
    library, lock, save = _module("library"), _module("lock"), _module("save")
    config.ensure_data_root(cfg)
    held = lock.RunLock(cfg["work_dir"])            # no run and no play while the main saves are copied
    try:
        held.acquire({"runner": None, "play": "move"})
    except lock.LockHeld as error:
        raise SetupError("busy", lock.words(error.info))
    moving, placed, kept = os.path.join(path, MOVING), [], {name: [] for name in paths.FOLDER_WORDS}
    try:
        with contextlib.suppress(OSError):
            _module("playthrough")._settle(cfg)
        save._remove_tree(moving)                   # of a copy that was cut short
        files, size = library.copy_folders([(source, os.path.join(moving, name)) for name, source, _to in along],
                                           progress, cancel)
        for name, _source, target in along:
            _put(os.path.join(moving, name), target, _SEPARATE[name], placed, kept[name])
        save_settings(cfg, change)
    except BaseException:
        for item in placed:
            with contextlib.suppress(OSError):
                save._remove_tree(item)
        raise
    finally:
        with contextlib.suppress(OSError):
            save._remove_tree(moving)
        held.release()
    return {"chosen": path, "files": files, "bytes": size, "message": _brought(path, along, kept)}


def _brought(path, along, kept):
    """What the user reads at the end of _bring. The old folders may be deleted, but not when path held something of the
    same name: then the old one is only there."""
    listed, places = _module("report")._and, {}
    for _name, source, _target in along:
        above, name = os.path.split(source)
        places.setdefault(above, {})[name] = True
    old = listed("%s in %s" % (listed(names), above) for above, names in places.items())
    saves = [os.path.basename(folder) for folder in kept["play"]]
    main = _module("playthrough").MAIN
    own = [name for name in saves if name != main]
    words = ["a main save"] * (main in saves) + (["the save or settings of %s" % listed(own)] if own else []) + [
        text for name, text in _KEPT_WORDS if kept[name]]
    if words:
        return "%s already held %s, and rbench uses what was there. Keep the old data (%s): what was not taken along " \
            "is only there." % (path, listed(words), old)
    one = sum(map(len, places.values())) == 1
    return "%s now holds what was in the old %s %s. The old %s: you can delete %s once you see that everything is " \
        "there." % (path, "folder" if one else "folders", old, "folder was left as it was" if one else
                    "folders were left as they were", "it" if one else "them")


def choose_data_dir(cfg, path, make_private=False, registry=None):
    """Use path as the data folder: runs, library, snapshots and main saves lie in it, each in a folder of its name
    (settings runs_dir, library_dir, snapshots_dir, play_dir). A folder that breaks the path rules is refused with the
    rule named. What the present folders hold is taken along when they break the rules (_placing): the answer then has
    a task (_bring), and the settings change at its end. A new folder is made with the private permissions; a folder
    that exists (the folder picker makes one with Explorer's permissions) is used only when nobody but this user,
    SYSTEM and Administrators may change it, or, with make_private (the user said yes), after make_folder_private gave
    it those permissions."""
    problems = folder_problems(path)
    if problems:
        full = isinstance(path, str) and os.path.isabs(path.strip())
        offered = check_paths(cfg)["proposal"]
        raise SetupError("invalid", "%s. Choose another folder, such as %s" % (
            paths.rule_sentence(path.strip()), offered) if full else
            "%s cannot be rbench's data folder: %s" % (path, "; ".join(problems)), problems=problems, proposal=offered)
    path = os.path.normpath(os.path.abspath(path.strip()))
    change, along = _placing(cfg, path)
    full = _no_room(path, along)
    if full:
        raise SetupError("refused", "%s. Choose another folder, such as %s" % (full, _proposal(cfg)))
    if along:
        library = _module("library")
        if library._old_form(cfg):
            raise SetupError("refused", "rbench never writes this configuration file: set the folders in it instead")
        try:
            library.refuse_while_building(cfg, "Changing the data folder")
        except library.Busy as error:
            raise SetupError("busy", str(error))
    if os.path.isfile(path):
        raise SetupError("invalid", "%s is a file, not a folder" % path)
    try:
        fits = not os.path.isdir(path) or _fits(cfg, path)
    except OSError as error:
        raise SetupError("refused", "%s cannot be opened (%s): it may belong to another user of this PC. Choose "
                         "another folder, such as %s" % (path, error.strerror or error, _proposal(cfg)))
    if not fits:
        raise SetupError("refused", "%s is not empty: choose a new or empty folder" % path)
    made = privatized = False
    if not os.path.isdir(path):
        unsafe = _new_folder_problems(path)
        if unsafe:
            raise SetupError("refused", "%s cannot be rbench's data folder: others could replace it (%s). Choose a "
                             "folder directly on a drive (such as %s) or in your user folder."
                             % (path, "; ".join(unsafe), paths.propose_data_dir()), access=unsafe,
                             can_make_private=False, path=path, proposal=paths.propose_data_dir())
        try:
            made = make_private_folder(path)
        except OSError as error:
            raise SetupError("refused", "%s cannot be made: %s" % (path, error.strerror or error))
    access = _chosen_access(path)
    if access and not made:
        if not make_private:
            _refuse_loose(path, access, paths.access_check(path)["fixable"])
        make_folder_private(path)
        privatized = True
        access = _chosen_access(path)
    if access:
        _refuse_loose(path, access, False)
    if along:
        return {"chosen": path, "made": made, "made_private": privatized,
                "task": _registry(registry).start_task("move", _bring, cfg, path, change, along)}
    saved = save_settings(cfg, change)
    result = check_paths(cfg)
    result.update(chosen=path, made=made, made_private=privatized, saved=saved)
    return result


def make_private(cfg, folder):
    """The step-1 fix for a chosen folder of paths.FOLDER_WORDS (settings <folder>_dir) that exists and that others
    may change: make_folder_private on it. Returns check_paths with made_private."""
    if folder not in paths.FOLDER_WORDS:
        raise SetupError("invalid", "folder must be one of %s" % ", ".join(paths.FOLDER_WORDS))
    if not (cfg or {}).get(folder + "_dir"):
        raise SetupError("refused", "the %s folder is rbench's default one in your user folder; only a folder you "
                         "chose is checked" % folder)
    path = os.path.normpath(os.path.abspath(paths.folder_dir(cfg, folder)))
    if not os.path.isdir(path):
        raise SetupError("not_found", "the %s folder %s does not exist; choose a new data folder instead"
                         % (folder, path))
    make_folder_private(path)
    result = check_paths(cfg)
    result["made_private"] = folder
    return result


def open_folder(cfg, folder, bridge):
    """Show one of rbench's folders (data, or one of paths.FOLDER_WORDS) in Explorer through the host bridge."""
    places = {name: paths.folder_dir(cfg, name) for name in paths.FOLDER_WORDS}
    places["data"] = (cfg or {}).get("work_dir") or paths.data_root()
    if folder not in places:
        raise SetupError("invalid", "folder must be one of %s" % ", ".join(sorted(places)))
    if not os.path.isdir(places[folder]):
        raise SetupError("not_found", "the %s folder %s does not exist yet" % (folder, places[folder]))
    if bridge is None:
        raise SetupError("refused", "no window here can show a folder")
    bridge.open_path(places[folder])
    return {"opened": folder, "path": places[folder]}


# ---------------------------------------------------------------- step 2: the game file

def check_game(path):
    """The checks of step 2 on a picked game file, reading only its headers: {ok, path, name, problems, warnings,
    machine, time_date_stamp, size_of_image}. Each failure has its own sentence."""
    result = {"ok": False, "path": path, "name": None, "problems": [], "warnings": [], "machine": None,
              "time_date_stamp": None, "size_of_image": None}
    if not isinstance(path, str) or not path.strip():
        result["problems"].append("no game file was picked")
        return result
    path = os.path.normpath(path.strip())
    result["path"] = path
    result["name"] = os.path.basename(path)
    if not os.path.isabs(path):
        result["problems"].append("the game file must be named by its full path")
        return result
    if not os.path.isfile(path):
        result["problems"].append("the file does not exist: %s" % path)
        return result
    if result["name"].lower() != GAME_EXE_NAME:
        result["warnings"].append("the title's program is called %s; this file is called %s"
                                  % (GAME_EXE_NAME, result["name"]))
    try:
        with open(path, "rb") as handle:
            head = handle.read(4096)
    except OSError as error:
        result["problems"].append("the file cannot be read: %s" % (error.strerror or error))
        return result
    if len(head) < 64 or head[:2] != b"MZ":
        result["problems"].append("this is not a Windows program (no MZ header)")
        return result
    offset = struct.unpack_from("<I", head, 0x3C)[0]
    if offset + 24 + 60 > len(head) or head[offset:offset + 4] != b"PE\0\0":
        result["problems"].append("this is not a Windows program (no PE header)")
        return result
    machine, _sections, stamp = struct.unpack_from("<HHI", head, offset + 4)
    characteristics = struct.unpack_from("<H", head, offset + 22)[0]
    size_of_image = struct.unpack_from("<I", head, offset + 24 + 56)[0]
    result.update(machine="0x%04X" % machine, time_date_stamp="0x%08X" % stamp, size_of_image=size_of_image)
    if machine != IMAGE_FILE_MACHINE_AMD64:
        result["problems"].append("this is not a 64-bit (x64) program (machine 0x%04X)" % machine)
    if characteristics & IMAGE_FILE_DLL:
        result["problems"].append("this is a DLL, not the game's program")
    if stamp != GAME_TIME_DATE_STAMP:
        result["problems"].append("the program's build stamp is 0x%08X; rbench supports the title build with "
                                  "stamp 0x%08X (the one the runners run)" % (stamp, GAME_TIME_DATE_STAMP))
    if size_of_image != GAME_SIZE_OF_IMAGE:
        result["problems"].append("the program's image size is %s bytes; the supported build has %s"
                                  % (format(size_of_image, ","), format(GAME_SIZE_OF_IMAGE, ",")))
    result["ok"] = not result["problems"]
    return result


# ---------------------------------------------------------------- what is running

def busy_reason(cfg, registry=None):
    """Why a long setup action cannot start now (a job, a run or a play is live), or None."""
    from . import lock
    jobs = sys.modules.get("rbench.jobs")
    if jobs is not None:
        try:
            current = jobs.current()
        except Exception:
            current = None
        if current is not None and current.get("status") == "running":
            return "job %s is running" % current["job"]
    registry = registry or tasks.registry()
    if registry.running(kinds=("move",)):
        return _TASK_WORDS["move"]
    work = (cfg or {}).get("work_dir") or paths.data_root()
    held = lock.busy(work)
    if held is not None:
        return lock.words(held["info"])
    state, info = lock.lock_state(lock.lock_path(work))
    if state == "live":
        return lock.words(info)
    return lock.GAME_RUNS if registry.running(kinds=("play",)) else None


def _refuse_if_busy(cfg, registry, what):
    reason = busy_reason(cfg, registry)
    if reason:
        raise SetupError("busy", "%s is not possible now: %s" % (what, reason))


def _refuse_while_writing(registry, what, kinds):
    live = registry.running(kinds=kinds)
    if live:
        raise SetupError("busy", "%s is not possible now: %s. Try again when that is done" % (
            what, _TASK_WORDS.get(live[0]["kind"], "a download is running")))


# ---------------------------------------------------------------- the steps

def _runner_entries(cfg):
    """[{id, display_name, kind, builds}] of the runners setup may use (library, and in fake mode or with a
    configuration file of the old form its runners)."""
    from . import runners
    entries = []
    try:
        library = _module("library")
        for item in library.list_runners(cfg):
            entries.append({"id": item["id"], "display_name": item.get("display_name") or item["id"],
                            "kind": "library", "builds": [build["key"] for build in item.get("builds") or []],
                            "default_build": item.get("default_build")})
    except Exception:
        pass
    known = {entry["id"] for entry in entries}
    for name in runners.runner_ids(cfg):
        if name in known:
            continue
        try:
            definition = runners.resolve(cfg, name)
        except KeyError:
            continue
        entries.append({"id": name, "display_name": definition.display_name, "kind": definition.kind,
                        "builds": [definition.build_key] if definition.build_key else [],
                        "default_build": definition.build_key})
    return entries


def _active(cfg, what):
    """The active save or profile snapshot and its problems: (record or None, problems)."""
    try:
        save = _module("save")
        record = save.active(cfg)[what]
    except Exception as error:
        return None, ["%s" % error]
    if record is None:
        return None, []
    try:
        return record, save.verify_snapshot(record)
    except Exception as error:
        return record, [str(error)]


def _flight_runs(cfg):
    try:
        report = _module("report")
        # A flight that started a new game does not show that the flight from the save works on this PC.
        return [row for row in report.list_runs(paths.runs_dir(cfg), q=FLIGHT_LABEL)
                if (row.get("label") or "") == FLIGHT_LABEL and row.get("start") != "new_game"]
    except Exception:
        return []


def _gpu(cfg):
    try:
        info = _module("winutil").gpu_info()
    except Exception as error:
        return {"vendor": "unknown", "name": None, "driver": None, "error": str(error)}
    vendor = info.get("vendor") if not info.get("error") else "unknown"
    return {"vendor": vendor, "name": info.get("name"), "driver": info.get("driver"), "error": info.get("error"),
            "verified": vendor == "nvidia"}


def _step_welcome(cfg):
    checked = check_paths(cfg)
    if checked["ok"]:
        return "done", "the data folders can be used (%s)" % checked["source"]
    return "todo", checked["problem"] or "a data folder breaks the path rules"


def _step_game(cfg):
    fake = bool(cfg.get("fake"))
    game = cfg.get("game_exe") or ""
    if not game:
        return ("optional", "not needed in fake mode") if fake else ("todo", "pick %s" % GAME_EXE_NAME)
    checked = check_game(game)
    if checked["ok"]:
        return "done", "%s (build stamp and image size match)" % checked["name"]
    return ("optional" if fake else "todo"), "; ".join(checked["problems"])


def _step_runtimes(cfg):
    if cfg.get("fake"):
        return "optional", "not needed in fake mode"
    try:
        status = _module("runtimes").runtimes_status(cfg)
    except Exception as error:
        return "todo", "the runtimes cannot be checked: %s" % error
    missing = [item.get("label") or name for name, item in status.items() if item["needed"] and not item["verified"]]
    if missing:
        return "todo", "to download or verify: %s" % ", ".join(missing)
    return "done", "every runtime this graphics card needs is verified"


def _step_capture(cfg):
    if cfg.get("fake"):
        return "done", "fake mode: synthetic frames, nothing is measured"
    tested = _state(cfg).get("capture")
    if tested is not None and tested.get("ok"):
        return "done", tested.get("detail") or "PresentMon can capture"
    if cfg.get("setup_done"):
        return "done", "tested during an earlier setup"
    if tested is not None:
        return "todo", tested.get("detail") or "the test did not pass"
    return "todo", "test the frame capture (one administrator prompt)"


def _step_runner(cfg):
    entries = [entry for entry in _runner_entries(cfg) if entry["builds"]]
    if entries:
        return "done", ", ".join(entry["display_name"] for entry in entries)
    return "todo", "add a runner: pick its program, download a release, or build it from source"


def _step_snapshot(cfg, what):
    record, problems = _active(cfg, what)
    if record is not None and not problems:
        if what == "profile":
            return "done", "profile %s (motion blur %s, sharpening %s)" % (record.get("version"),
                                                                         record.get("motion_blur"),
                                                                         record.get("sharpen"))
        return "done", "save \"%s\" (%s)" % (record.get("title") or record.get("id"),
                                             _module("save").kind_words(record.get("kind")))
    fake = bool(cfg.get("fake"))
    if problems:
        return ("optional" if fake else "todo"), "; ".join(problems)
    if fake:
        return "optional", "%s: the fake runner needs no %s" % (FAKE_NOT_NEEDED, "title profile" if what ==
                                                                 "profile" else "save")
    return "todo", PROFILE_HELP if what == "profile" else SAVE_HELP


def _step_flight(cfg):
    found = _flight_runs(cfg)
    if found:
        status, verdict = found[0].get("status"), found[0].get("verdict")
        if status == "complete" and verdict in ("valid", "valid_with_warnings"):
            return "done", "zone 1 flown (%s, verdict %s)" % (found[0].get("id"), verdict)
        return "optional", "the last flight check does not count (%s): open its run to see why, then run it again or " \
                           "skip it" % (verdict if status == "complete" else status)
    return "optional", "not checked: a zone-1 run with the first runner (about 3 minutes)"


def steps(cfg):
    """The nine steps with their state: done, todo, optional (not required: may be skipped) or blocked (needs an
    earlier step)."""
    found = []
    states = {}
    for step in STEPS:
        if step == "done":
            continue
        try:
            state, detail = {"welcome": _step_welcome, "game": _step_game, "runtimes": _step_runtimes,
                             "capture": _step_capture, "runner": _step_runner,
                             "profile": lambda c: _step_snapshot(c, "profile"),
                             "save": lambda c: _step_snapshot(c, "save"), "flight_check": _step_flight}[step](cfg)
        except Exception as error:                  # one step's check must not take the wizard down
            state, detail = "todo", "this step could not be checked: %s: %s" % (type(error).__name__, error)
        states[step] = state
        found.append({"id": step, "title": TITLES[step], "state": state, "detail": detail,
                      "required": step in REQUIRED and not (cfg.get("fake") and step in FAKE_OPTIONAL),
                      "skip": step in SKIPPABLE})
    missing = missing_steps(cfg, states)
    if cfg.get("setup_done"):
        done = ("done", "setup is complete")
    elif missing:
        done = ("blocked", "still to do: %s" % ", ".join(TITLES[step] for step in missing))
    else:
        done = ("todo", "everything needed is in place: finish the setup")
    found.append({"id": "done", "title": TITLES["done"], "state": done[0], "detail": done[1], "required": False,
                  "skip": False})
    return found


def missing_steps(cfg, states=None):
    """The required steps that are not done."""
    if states is None:
        states = {item["id"]: item["state"] for item in steps(cfg) if item["id"] != "done"}
    required = [step for step in REQUIRED if not (cfg.get("fake") and step in FAKE_OPTIONAL)]
    return [step for step in required if states.get(step) != "done"]


# ---------------------------------------------------------------- actions

def _action(payload, default):
    payload = payload if isinstance(payload, dict) else {}
    action = payload.get("action") or default
    if not isinstance(action, str):
        raise SetupError("invalid", "action must be text")
    return action, payload


def _unknown(step, action, known):
    raise SetupError("invalid", "step %s has no action %r (known: %s)" % (step, action, ", ".join(known)))


def _registry(registry):
    return registry or tasks.registry()


def _owner(bridge):
    try:
        return int(bridge.window_handle() or 0) if bridge is not None else 0
    except Exception:
        return 0


def act(cfg, step, payload, emitter, bridge=None, registry=None):
    """Do one step's action (see the module's text); returns its result. Raises SetupError."""
    if step not in STEPS:
        raise SetupError("not_found", "no setup step %r (steps: %s)" % (step, ", ".join(STEPS)))
    handler = {"welcome": _act_welcome, "game": _act_game, "runtimes": _act_runtimes, "capture": _act_capture,
               "runner": _act_runner, "profile": _act_profile, "save": _act_save, "flight_check": _act_flight,
               "done": _act_done}[step]
    return handler(cfg, payload, emitter, bridge, _registry(registry))


def _act_welcome(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "check_paths")
    if action == "check_paths":
        return check_paths(cfg, sizes=payload.get("sizes") is True)
    if action == "choose_data_dir":
        _refuse_if_busy(cfg, registry, "Changing the data folder")
        _refuse_while_writing(registry, "Changing the data folder", _WRITING_TASKS + ("updates",))
        launchers = _module("launchers")
        for program in launchers.running(cfg, chosen=False)[:1]:            # it writes into the main saves folder
            raise SetupError("busy", "Changing the data folder is not possible now: the launcher of %s, or a game from "
                             "its folder, is open. Close it first" % launchers.name_of(cfg, program["runner"]))
        return choose_data_dir(cfg, payload.get("path"), make_private=payload.get("make_private") is True,
                               registry=registry)
    if action == "make_private":
        _refuse_if_busy(cfg, registry, "Changing the data folder's permissions")
        return make_private(cfg, payload.get("folder"))
    if action == "open_folder":
        return open_folder(cfg, payload.get("folder"), bridge)
    _unknown("welcome", action, ("check_paths", "choose_data_dir", "make_private", "open_folder"))


def _act_game(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "check")
    path = payload.get("path") if payload.get("path") is not None else cfg.get("game_exe")
    if action == "check":
        return check_game(path)
    if action == "set":
        checked = check_game(path)
        if not checked["ok"]:
            raise SetupError("invalid", "this file cannot be used as the game file: %s" % "; ".join(
                checked["problems"]), check=checked)
        checked["saved"] = save_settings(cfg, {"game_exe": checked["path"]})
        return checked
    _unknown("game", action, ("check", "set"))


def preset_for_vendor(vendor):
    from . import presets
    return presets.default_preset_name(vendor)


def _write_default_preset(cfg, vendor):
    """Step 3 writes settings defaults.preset (a on NVIDIA, b otherwise) when the user has not chosen one."""
    if ((cfg.get("defaults") or {}).get("preset")) or vendor in (None, "unknown"):
        return None
    preset = preset_for_vendor(vendor)
    save_settings(cfg, {"defaults": {"preset": preset}})
    return preset


def _act_runtimes(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "status")
    if action == "status":
        gpu = _gpu(cfg)
        status = None if cfg.get("fake") else _module("runtimes").runtimes_status(cfg)
        written = None
        if status is not None and all(item["verified"] for item in status.values() if item["needed"]):
            written = _write_default_preset(cfg, gpu["vendor"])
        return {"gpu": gpu, "items": status, "fake": bool(cfg.get("fake")),
                "preset": (cfg.get("defaults") or {}).get("preset") or preset_for_vendor(gpu["vendor"]),
                "preset_written": written,
                "note": None if gpu["vendor"] == "nvidia" else "rbench is verified on NVIDIA cards; on this card "
                "the default preset is b (the title's own upscaler) and results are marked not verified"}
    if action == "download":
        _refuse_if_busy(cfg, registry, "Downloading runtimes")
        names = payload.get("names") or None
        if names is not None and (not isinstance(names, list) or not all(isinstance(name, str) for name in names)):
            raise SetupError("invalid", "names must be a list of runtime names")
        if cfg.get("fake"):
            fn = tasks.simulated(what="runtimes %s" % ", ".join(names or ["(all needed)"]),
                                 result={"simulated": True, "names": names or []})
            return {"task": registry.start_task("runtimes", fn)}

        def install(progress=None, cancel=None):
            runtimes = _module("runtimes")
            result = runtimes.install_task(cfg, names, progress=progress, cancel=cancel)
            _write_default_preset(cfg, runtimes.gpu_vendor())
            return {"items": result}

        return {"task": registry.start_task("runtimes", install)}
    if action == "cancel":
        task = payload.get("task")
        return {"cancelled": registry.cancel_task(task) if isinstance(task, str) else False}
    _unknown("runtimes", action, ("status", "download", "cancel"))


def _act_capture(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "status")
    capture = _module("capture")
    if action == "status":
        return capture.status(cfg)
    if action == "test":
        reason = busy_reason(cfg, registry)
        if reason:
            raise SetupError("busy", "the capture test waits: %s" % reason)
        try:
            result = capture.check_now(cfg, _owner(bridge))
        except capture.ElevationDeclined:
            _state(cfg)["capture"] = {"ok": False, "declined": True,
                                      "detail": "the administrator prompt was declined"}
            raise SetupError("elevation_declined", "The administrator prompt was declined. PresentMon needs "
                             "administrator rights while it records; without them no frame can be measured. "
                             "Test again and answer Yes to the prompt.")
        _state(cfg)["capture"] = result
        return result
    _unknown("capture", action, ("status", "test"))


def _act_runner(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "status")
    if action != "status":
        _unknown("runner", action, ("status",))
    return {"runners": _runner_entries(cfg)}


def _play_runner(cfg, payload):
    """(runner id, build key) for a Play once: the payload's, else the first runner setup knows."""
    runner = payload.get("runner")
    build = payload.get("build")
    if runner is None:
        entries = [entry for entry in _runner_entries(cfg) if entry["builds"]]
        if not entries:
            raise SetupError("refused", "add a runner first (step 5): Play once starts one")
        runner = entries[0]["id"]
    if not isinstance(runner, str) or (build is not None and not isinstance(build, str)):
        raise SetupError("invalid", "runner and build must be text")
    from . import runners
    try:
        runners.resolve(cfg, runner, build)
    except KeyError as error:
        raise SetupError("not_found", str(error.args[0] if error.args else error))
    return runner, build


def start_play(cfg, runner, build, purpose, emitter, registry, data_dir=None, after=None, start=None):
    """Start runone.play_once as a task (kind "play"); after(result) adds to its result (the snapshot). start:
    what the game starts with (runone.play_once): None for a new game, "benchmark", or {"folder": a folder the
    user picked, with a save at or just below it}."""
    if isinstance(start, dict) and start.get("folder"):
        found = save_folder_in(str(start["folder"]))
        if found is None:
            raise SetupError("invalid", "no game save was found in %s (rbench looks for a folder that holds "
                                        "7952987A\\saves, there or up to three folders below)" % start["folder"])
        start = {"folder": found}
    _refuse_if_busy(cfg, registry, "Play once")
    if data_dir is not None and not os.path.isdir(data_dir):
        raise SetupError("not_found", "the data folder to continue in does not exist: %s" % data_dir)

    def play(progress=None, cancel=None):
        runone = _module("runone")
        result = runone.play_once(cfg, runner, build, purpose=purpose, data_dir=data_dir, emit=emitter,
                                  cancel=cancel, out=tasks.LineWriter(progress), start=start)
        if progress is not None:
            progress(line="the runner ended (exit code %s) after %s s" % (result.get("exit_code"),
                                                                         result.get("seconds")))
        answer = {"play": result, "runner": runner, "build": build}
        if cancel is not None and cancel.is_set():
            answer.update(cancelled=True, message="cancelled: the runner was closed")
            return answer
        if after is not None:
            answer.update(after(result))
        if answer.get("problem"):
            answer["message"] = answer["problem"]
        elif answer.get("help"):
            answer["message"] = "no usable save slot was found in the folder of this play"
        return answer

    return {"task": registry.start_task("play", play, runner=runner), "runner": runner, "purpose": purpose}


def start_main_play(cfg, runner, build, emitter, registry, which="main", start=None):
    """Play on a save that goes on from one session to the next (playthrough.py) as a task (kind "play"). which: "main",
    the save all runners share, or "own", this runner's own. start: None goes on with it; {"backup": id} goes back to
    that backup first; anything else makes the save first (playthrough.begin), and a folder may lie above the save's.
    The result says what the session left worse than it found it (trouble, playthrough.trouble)."""
    playthrough = _module("playthrough")
    who = playthrough.MAIN if which == "main" else runner
    _refuse_if_busy(cfg, registry, "Play")
    there = playthrough.exists(cfg, who)
    back = start["backup"] if isinstance(start, dict) and "backup" in start else None
    if not there and (start is None or back is not None):
        raise SetupError("not_found", "there is no main save yet: choose what it starts from" if which == "main" else
                         "this runner has no save of its own yet: choose what it starts from")
    if there and which == "own" and start is not None and back is None:
        raise SetupError("refused", "this runner has a save of its own already; it is not replaced")
    if isinstance(start, dict) and start.get("folder"):
        found = save_folder_in(str(start["folder"]))
        if found is None:
            raise SetupError("invalid", "no game save was found in %s (rbench looks for a folder that holds "
                                        "7952987A\\saves, there or up to three folders below)" % start["folder"])
        start = {"folder": found}

    def play(progress=None, cancel=None):
        def say(line):
            if progress is not None:
                progress(line=line)

        runone = _module("runone")
        if start is not None:                   # what would not start takes no main save's place
            runone.refuse_play(cfg, runner, build, os.path.join(paths.play_dir(cfg), who))
        if back is not None:
            say("going back to the backup")
            playthrough.restore(cfg, who, back)
        elif start is not None:
            say("making the save ready")
            playthrough.begin(cfg, who, start)
        data = playthrough.data_dir(cfg, who)
        result = runone.play_once(
            cfg, runner, build, data_dir=data, emit=emitter, cancel=cancel, out=tasks.LineWriter(progress),
            before=lambda log: playthrough.before_session(cfg, who, runner, log, data),
            after=lambda log: playthrough.after_session(cfg, log))
        answer = {"play": result, "runner": runner, "build": build, "save": which,
                  "trouble": playthrough.trouble(cfg, who)}
        if cancel is not None and cancel.is_set():
            answer.update(cancelled=True, message="cancelled: the runner was closed")
        return answer

    return {"task": registry.start_task("play", play, runner=runner), "runner": runner}


def _snapshot_profile_from(cfg, data_dir):
    save = _module("save")
    try:
        record = save.snapshot_profile(cfg, data_dir)
    except save.SaveError as error:
        return {"snapshot": None, "problem": str(error)}
    save.set_active(cfg, "profile", record["id"])
    return {"snapshot": _public_snapshot(record), "problem": None}


def _public_snapshot(record):
    if not isinstance(record, dict):
        return record
    return {key: value for key, value in record.items() if key not in ("dir",)}


def _act_profile(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "scan")
    save = _module("save")
    if action == "scan":
        record, problems = _active(cfg, "profile")
        found = save.find_profile_containers(cfg, beside=_module("savefinder").beside_programs(cfg))
        return {"containers": found, "active": _public_snapshot(record), "active_problems": problems,
                "help": None if found else PROFILE_HELP,
                "runners": [entry for entry in _runner_entries(cfg) if entry["builds"]]}
    if action == "use":
        path = payload.get("path") or payload.get("folder")
        if not isinstance(path, str) or not os.path.isabs(path) or not os.path.exists(path):
            raise SetupError("invalid", "name a container or data folder that exists (path)")
        _refuse_while_writing(registry, "Taking the profile", ("move",))
        try:
            record = save.snapshot_profile(cfg, path)
        except save.SaveError as error:
            raise SetupError("invalid", str(error))
        save.set_active(cfg, "profile", record["id"])
        return {"snapshot": _public_snapshot(record)}
    if action == "play":
        runner, build = _play_runner(cfg, payload)
        return start_play(cfg, runner, build, "profile", emitter, registry,
                          after=lambda result: _snapshot_profile_from(cfg, result["data_dir"]))
    _unknown("profile", action, ("scan", "use", "play"))


def scan_slots(cfg, folders=None):
    """The save slots on this PC: {slots: [...], usable, help, looking: whether more may be found in a moment}; folders
    limits the scan to these data folders. Of the folders that are only remembered or found (savefinder) a slot is left
    out when it is listed already: launchers keep copies and backups of one save, and the benchmark needs it once. A
    play's copy does not count for that: it may stand where its original was, and is never suggested."""
    save, savefinder = _module("save"), _module("savefinder")
    entries = savefinder.folders(cfg) if folders is None else [
        {"path": folder, "runner": None, "source": "play", "slots": save.list_slots(folder)} for folder in folders]
    slots, listed = [], set()
    for entry in entries:
        for slot in entry["slots"]:
            same = (slot["container"], slot["version"], slot["title"], slot["utc"])
            if same in listed and entry["source"] in (savefinder.CHOSEN, savefinder.FOUND):
                continue
            # A slot of a play that started from a save is a played-on copy of that save: listed, never suggested.
            played_copy = entry.get("play_start") in ("benchmark", "folder")
            if not slot["problems"] and not played_copy:
                listed.add(same)
            slots.append(dict(slot, folder=entry["path"], runner=entry.get("runner"), source=entry.get("source"),
                              play_start=entry.get("play_start"), played_copy=played_copy,
                              poor_choice=bool(slot.get("autosave") or slot.get("warning") or played_copy)))
    slots.sort(key=lambda slot: (slot.get("utc") or "", slot.get("container") or ""), reverse=True)
    usable = any(not slot["poor_choice"] and not slot.get("problems") for slot in slots)
    return {"slots": slots, "usable": usable, "help": None if usable else SAVE_HELP,
            "looking": folders is None and savefinder.looking()}


def _ready_made_status(cfg):
    """save.bundled_status for the setup's save step; in fake mode a constructed stand-in is always on offer."""
    save = _module("save")
    if cfg.get("fake"):
        return {"available": True, "version": 0, "title": save.CONSTRUCTED_PACK[0][2], "bytes": None,
                "installed": None, "reason": None}
    try:
        return save.bundled_status(cfg)
    except Exception as error:
        return {"available": False, "version": None, "title": None, "bytes": None, "installed": None,
                "reason": "%s: %s" % (type(error).__name__, error)}


def save_folder_in(folder, depth=3):
    """The data folder (the folder that holds 7952987A\\saves) at or just below a folder the user picked: the
    folder itself, 7952987A itself, or the one data folder found up to `depth` levels below (an unpacked download
    often has a folder or two around it). None when there is none. SetupError when there is more than one."""
    save = _module("save")
    folder = os.path.normpath(folder)
    if os.path.isdir(os.path.join(save.title_dir(folder), "saves")):
        return os.path.dirname(save.title_dir(folder)) if os.path.basename(folder).upper() == save.TITLE_ID \
            else folder
    found, level = [], [folder]
    for _ in range(depth):
        below = []
        for parent in level:
            try:
                names = sorted(os.listdir(parent))[:200]
            except OSError:
                continue
            for name in names:
                path = os.path.join(parent, name)
                if not os.path.isdir(path):
                    continue
                if name.upper() == save.TITLE_ID and os.path.isdir(os.path.join(path, "saves")):
                    found.append(parent)
                else:
                    below.append(path)
        if found:
            break
        level = below
    if len(found) > 1:
        raise SetupError("refused", "there is more than one save in %s. Pick the folder of one of them" % folder)
    return found[0] if found else None


def _latest_play_folder(cfg, runner):
    """The newest Play once data folder of a runner (to continue in it: the profile is already there)."""
    root = os.path.join(paths.snapshots_dir(cfg), "play")
    try:
        names = sorted((name for name in os.listdir(root) if name.endswith("-" + runner)), reverse=True)
    except OSError:
        return None
    for name in names:
        folder = os.path.join(root, name, "data")
        if os.path.isdir(folder):
            return folder
    return None


def _act_save(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "scan")
    save = _module("save")
    if action == "scan":
        result = scan_slots(cfg)
        record, problems = _active(cfg, "save")
        result["ready_made"] = _ready_made_status(cfg)
        result.update(active=_public_snapshot(record), active_problems=problems,
                      runners=[entry for entry in _runner_entries(cfg) if entry["builds"]])
        return result
    if action == "ready_made":
        # The ready-made save of this build (save.install_bundled_save): one download on the user's request, as a
        # task; its snapshot becomes the save in use. Fake mode "downloads" a constructed stand-in.
        status = _ready_made_status(cfg)
        if not status["available"]:
            raise SetupError("not_found", status["reason"] or "no ready-made save is offered")
        _refuse_if_busy(cfg, registry, "Downloading the ready-made save")

        def fetch_save(progress=None, cancel=None):
            if cfg.get("fake"):
                pin, download = save.constructed_pack(os.path.join(paths.snapshots_dir(cfg), ".constructed-pack"))
                record = save.install_bundled_save(cfg, progress, cancel, download=download, pin=pin)
            else:
                record = save.install_bundled_save(cfg, progress, cancel)
            save.set_active(cfg, "save", record["id"])
            return {"snapshot": _public_snapshot(record), "message": "the ready-made save is in use: %s" % (
                record.get("title") or record["id"])}

        return {"task": registry.start_task("download", fetch_save)}
    if action == "import":
        # A save the user got from somewhere else (a friend's, a download, a backup): the slots of the folder they
        # picked. Nothing is copied yet; "use" then snapshots the slot they choose, as for any other folder.
        folder = payload.get("folder")
        if not isinstance(folder, str) or not os.path.isabs(folder) or not os.path.isdir(folder):
            raise SetupError("invalid", "pick the folder that holds the save: a runner's data folder, the folder "
                                        "%s in it, or a folder that holds one of them" % save.TITLE_ID)
        found = save_folder_in(folder)
        if found is None:
            raise SetupError("not_found", "no save was found in %s: the folder must hold %s\\saves (a runner's data "
                                          "folder), be %s itself, or hold one such folder" % (folder, save.TITLE_ID,
                                                                                            save.TITLE_ID))
        result = scan_slots(cfg, [found])
        for slot in result["slots"]:
            slot["source"] = "import"
        result["folder"] = found
        if not result["slots"]:
            raise SetupError("not_found", "%s holds no save slot" % found)
        _module("savefinder").remember(cfg, found)      # every Browse for a save asks here: it is listed from now on
        return result
    if action == "use":
        folder, container = payload.get("folder"), payload.get("container")
        if not isinstance(folder, str) or not os.path.isdir(folder) or not isinstance(container, str) or \
                not container:
            raise SetupError("invalid", "name the data folder (folder) and the save slot (container)")
        _refuse_while_writing(registry, "Taking the save", ("move",))
        try:
            record = save.snapshot_save(cfg, folder, container)
        except save.SaveError as error:
            raise SetupError("invalid", str(error))
        save.set_active(cfg, "save", record["id"])
        return {"snapshot": _public_snapshot(record)}
    if action == "play":
        runner, build = _play_runner(cfg, payload)
        data_dir = payload.get("data_dir")
        if data_dir is None:
            data_dir = _latest_play_folder(cfg, runner)
        return start_play(cfg, runner, build, "save", emitter, registry, data_dir=data_dir,
                          after=lambda result: scan_slots(cfg, [result["data_dir"]]))
    _unknown("save", action, ("scan", "ready_made", "import", "use", "play"))


def _act_flight(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "status")
    if action == "status":
        found = _flight_runs(cfg)
        return {"runs": found[:5], "state": _step_flight(cfg)[0]}
    if action == "skip":
        return {"state": "optional", "detail": "not checked"}
    if action == "run":
        jobs = _module("jobs")
        runner, build = _play_runner(cfg, payload)
        reason = busy_reason(cfg, registry)
        busy_tasks = registry.running(kinds=_WRITING_TASKS)
        if reason or busy_tasks:
            raise SetupError("busy", "the flight check waits: %s" % (reason or "task %s is running" %
                                                                      busy_tasks[0]["id"]))
        request = {"schema": jobs.SCHEMA, "runs": [{"runner": runner, "build": build}], "zones": FLIGHT_ZONES,
                   "repeats": 1, "warm": False, "label": FLIGHT_LABEL}
        try:
            job_id = jobs.start(cfg, request, emitter, owner_hwnd=_owner(bridge))
        except jobs.UsageError as error:
            raise SetupError("invalid", str(error))
        except jobs.Busy as error:
            raise SetupError("busy", str(error))
        except jobs.Refused as error:
            raise SetupError("refused", str(error), plan=error.plan)
        return {"job": job_id, "runner": runner, "build": build, "zones": FLIGHT_ZONES}
    _unknown("flight_check", action, ("status", "run", "skip"))


def _act_done(cfg, payload, emitter, bridge, registry):
    action, payload = _action(payload, "finish")
    if action == "finish":
        missing = missing_steps(cfg)
        if missing:
            raise SetupError("refused", "these steps are not done yet: %s" % ", ".join(
                TITLES[step] for step in missing), missing=missing)
        saved = save_settings(cfg, {"setup_done": True})
        return {"setup_done": True, "saved": saved}
    if action == "reset":
        saved = save_settings(cfg, {"setup_done": False})
        return {"setup_done": False, "saved": saved}
    _unknown("done", action, ("finish", "reset"))
