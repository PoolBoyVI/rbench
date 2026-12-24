# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Where rbench's files are, found at run time: no machine path is written in the code.

    data root      %LOCALAPPDATA%\rbench (Known Folder LocalAppData); RBENCH_DATA_ROOT overrides it (tests, a
                   portable setup). settings.json, runs\, jobs\, library\, snapshots\, logs\, the lock live here.
    app root       the folder that holds the rbench package, routes\ and presets\: the repository in a source
                   checkout, <install>\app when installed.
    install root   <install> when the launcher (rbench.exe, rbench-cli.exe) started this Python: it sets
                   RBENCH_LAUNCHER to its own full path. None otherwise.

The folders of one configuration (cfg, see config.py): runs_dir and library_dir may be moved in Settings
(settings.json runs_dir / library_dir); the others follow the data root.

Path rules (design 2.5). The flight plugin reads BENCHMARK_RUN_DIR and FLIGHT_PATH with ANSI APIs and MAX_PATH, and
PresentMon and the runners are only known to work with plain short paths, so a run folder must be plain ASCII,
without a space and at most 120 characters long (route.check_run_dir states the same rule); a host folder at most
150 characters, so that the deepest file of a runner's payload stays under MAX_PATH. check_data_paths tests the
configured folders with sample names of the longest form; usable_data_paths falls back to the 8.3 short form of the
data root when that passes, and otherwise names the folder and the rule (the setup wizard then asks for a folder,
proposing propose_data_dir()).

Access rule (design 2.5). A runs or library folder chosen in the settings must be changeable only by this user, SYSTEM
and Administrators (access_problems): check_data_paths lists what such a folder lets others do among its problems.
"""
import os
import sys

DATA_ROOT_ENV = "RBENCH_DATA_ROOT"
LAUNCHER_ENV = "RBENCH_LAUNCHER"
APP_FOLDER = "rbench"
PATH_RULES = {"ascii": True, "space": False, "run_dir_max": 120, "host_dir_max": 150}
# Sample names of the longest form a folder must hold (2.5): a run folder <stamp>-<runner id, 24>-<preset, 12>,
# and a host folder <build key>-<provider> under library\runners\<runner id, 24>\hosts.
SAMPLE_RUN_NAME = "20260101T000000Z-" + "r" * 24 + "-" + "p" * 12
SAMPLE_BUILD_KEY = "rel-" + "t" * 19 + "-" + "a" * 8
SAMPLE_HOST_PARTS = ("runners", "r" * 24, "hosts", SAMPLE_BUILD_KEY + "-shvi")
RULE_WORDS = {
    "ascii": "a path rbench uses must be plain ASCII (the flight plugin reads it with ANSI functions)",
    "space": "a path rbench uses must not contain a space (PresentMon and the runners are only known to work "
             "without)",
    "run": "a run folder path may be at most %d characters long" % PATH_RULES["run_dir_max"],
    "host": "a runner's host folder path may be at most %d characters long (its deepest file must stay under "
            "MAX_PATH)" % PATH_RULES["host_dir_max"],
}
FOLDER_WORDS = {"runs": "runs folder", "library": "library folder", "snapshots": "snapshots folder"}


class PathError(Exception):
    """A data folder breaks the path rules: names the folder, the path and the rule."""

    def __init__(self, folder, path, problems):
        self.folder = folder
        self.path = path
        self.problems = list(problems)
        Exception.__init__(self, "the %s %s cannot hold rbench's files: %s; choose a folder such as %s" % (
            FOLDER_WORDS.get(folder, folder), path, "; ".join(self.problems), propose_data_dir()))


# ---------------------------------------------------------------- roots

def _known_folder_local_appdata():
    """%LOCALAPPDATA% from the Known Folder API (SHGetKnownFolderPath), or None where it is not available."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt
        import uuid

        class GUID(ctypes.Structure):
            _fields_ = [("data1", wt.DWORD), ("data2", wt.WORD), ("data3", wt.WORD), ("data4", ctypes.c_ubyte * 8)]

        value = uuid.UUID("{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}")       # FOLDERID_LocalAppData
        guid = GUID(value.fields[0], value.fields[1], value.fields[2],
                    (ctypes.c_ubyte * 8).from_buffer_copy(value.bytes[8:]))
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wt.DWORD, wt.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        result = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(result)) != 0:
            return None
        try:
            return result.value
        finally:
            ole32.CoTaskMemFree(ctypes.cast(result, ctypes.c_void_p))
    except (OSError, AttributeError, ValueError):
        return None


def data_root(environ=None):
    """The per-user data root: RBENCH_DATA_ROOT when set, else <LocalAppData>\\rbench."""
    environ = os.environ if environ is None else environ
    override = (environ.get(DATA_ROOT_ENV) or "").strip()
    if override:
        return os.path.normpath(os.path.abspath(override))
    base = _known_folder_local_appdata() or environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.normpath(os.path.join(base, APP_FOLDER))


def app_root():
    """The folder holding the rbench package, routes\\ and presets\\ (the repository, or <install>\\app)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def install_root(environ=None):
    """<install> when the launcher started this Python (RBENCH_LAUNCHER names the launcher's exe), else None."""
    environ = os.environ if environ is None else environ
    launcher = (environ.get(LAUNCHER_ENV) or "").strip()
    if not launcher:
        return None
    if os.path.isabs(launcher) and os.path.splitext(launcher)[1].lower() == ".exe":
        return os.path.dirname(os.path.normpath(launcher))
    # Any other value: the install layout <install>\app\rbench, so <install> is the app root's parent.
    return os.path.dirname(app_root())


def python_exe(environ=None):
    """The Python to start child Python processes with (the fake runner, tools): <install>\\runtime\\python.exe under
    the launcher (sys.executable is then the launcher itself), else sys.executable."""
    root = install_root(environ)
    if root is not None:
        return os.path.join(root, "runtime", "python.exe")
    return sys.executable


def presets_dir():
    return os.path.join(app_root(), "presets")


def routes_dir():
    return os.path.join(app_root(), "routes")


# ---------------------------------------------------------------- folders of a configuration

def _work(cfg):
    work = (cfg or {}).get("work_dir")
    return work if work else data_root()


def library_dir(cfg):
    return (cfg or {}).get("library_dir") or os.path.join(_work(cfg), "library")


def runs_dir(cfg):
    return (cfg or {}).get("runs_dir") or os.path.join(_work(cfg), "runs")


def jobs_dir(cfg):
    return os.path.join(_work(cfg), "jobs")


def snapshots_dir(cfg):
    return os.path.join(_work(cfg), "snapshots")


def own_presets_dir(cfg):
    """The presets made from the user's own settings (mysettings.py)."""
    return os.path.join(_work(cfg), "presets")


def play_dir(cfg):
    """The runners' main saves (playthrough.py), one folder per runner id."""
    return os.path.join(_work(cfg), "play")


def logs_dir(cfg):
    return os.path.join(_work(cfg), "logs")


def vendor_dir(cfg):
    return os.path.join(_work(cfg), "vendor")


def settings_path(cfg=None):
    return os.path.join(_work(cfg), "settings.json")


def cache_dir(cfg=None):
    """What rbench worked out and can work out again at any time (cache\\github, cache\\advanced)."""
    return os.path.join(_work(cfg), "cache")


def advanced_cache_dir(cfg=None):
    """What the Advanced page worked out from the runs: index.jsonl and frames\\<run id>.rbfc. Safe to delete."""
    return os.path.join(cache_dir(cfg), "advanced")


def advanced_page_path(cfg=None):
    """The Advanced page's own settings (rbench-advanced-page-1), beside settings.json."""
    return os.path.join(_work(cfg), "advanced-page.json")


# ---------------------------------------------------------------- the rules

def check_path(path, kind="folder"):
    """The problems of a path as sentences (empty: fine). kind "run" (a run folder: ASCII, no space, at most 120
    characters, route.check_run_dir's rule), "host" (a host folder: ASCII, no space, at most 150) or "folder"
    (ASCII, no space)."""
    if kind not in ("run", "host", "folder"):
        raise ValueError("kind must be run, host or folder, not %r" % (kind,))
    path = str(path)
    problems = []
    if not path.isascii():
        problems.append("the path is not plain ASCII (%s): %r" % (RULE_WORDS["ascii"], path))
    if " " in path:
        problems.append("the path contains a space (%s): %r" % (RULE_WORDS["space"], path))
    limit = {"run": PATH_RULES["run_dir_max"], "host": PATH_RULES["host_dir_max"]}.get(kind)
    if limit is not None and len(path) > limit:
        problems.append("the path is %d characters long (%s): %r" % (len(path), RULE_WORDS[kind], path))
    return problems


def _samples(runs, library, snapshots):
    return [{"folder": "runs", "path": runs, "sample": os.path.join(runs, SAMPLE_RUN_NAME), "kind": "run"},
            {"folder": "library", "path": library, "sample": os.path.join(library, *SAMPLE_HOST_PARTS),
             "kind": "host"},
            {"folder": "snapshots", "path": snapshots, "sample": snapshots, "kind": "folder"}]


def check_data_paths(cfg):
    """[{folder: runs/library/snapshots, path, problems: [...], access: [...]}] for the configured folders, each
    tested with the longest sample name it must hold (a run folder name, a host folder under the library). A runs or
    library folder chosen in the settings (runs_dir, library_dir) must also be changeable by nobody but this user,
    SYSTEM and Administrators (access_problems); what it lets others do is in access and among the problems."""
    found = []
    for item in _samples(runs_dir(cfg), library_dir(cfg), snapshots_dir(cfg)):
        problems = check_path(item["sample"], item["kind"])
        if item["sample"] != item["path"]:
            problems = [text.replace(repr(item["sample"]), repr(item["sample"]) + " (a sample of the longest name "
                                     "the folder must hold)") for text in problems]
        access = []
        if (cfg or {}).get(item["folder"] + "_dir"):
            access = access_problems(item["path"])
        found.append({"folder": item["folder"], "path": item["path"], "problems": problems + access,
                      "access": access})
    return found


def _short_path_name(path):
    """GetShortPathNameW of an existing path, or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetShortPathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        kernel32.GetShortPathNameW.restype = ctypes.c_uint32
        size = kernel32.GetShortPathNameW(path, None, 0)
        if not size:
            return None
        buffer = ctypes.create_unicode_buffer(size + 1)
        if not kernel32.GetShortPathNameW(path, buffer, size + 1):
            return None
        return buffer.value
    except (OSError, AttributeError):
        return None


def short_form(path):
    """The 8.3 short form of a folder when it is usable: the deepest existing part of the path is shortened with
    GetShortPathNameW, the rest (which does not exist yet) is kept; returned only when the result differs and passes
    check_path. None otherwise (8.3 names can be switched off per volume: `fsutil 8dot3name query`)."""
    path = os.path.normpath(os.path.abspath(path))
    existing, rest = path, []
    while not os.path.exists(existing):
        parent = os.path.dirname(existing)
        if parent == existing:
            return None
        rest.insert(0, os.path.basename(existing))
        existing = parent
    short = _short_path_name(existing)
    if not short:
        return None
    candidate = os.path.join(short, *rest) if rest else short
    if os.path.normcase(candidate) == os.path.normcase(path) or check_path(candidate, "folder"):
        return None
    return candidate


def _check_set(runs, library, snapshots):
    for item in _samples(runs, library, snapshots):
        problems = check_path(item["sample"], item["kind"])
        if problems:
            return item["folder"], item["path"], problems
    return None


def usable_data_paths(cfg):
    """{runs_dir, library_dir, snapshots_dir, source: default/short/chosen}: the folders to use. A folder chosen in
    settings.json (runs_dir or library_dir) is used as it is or refused; otherwise the default folders under the data
    root, or their 8.3 short form when only that passes. Raises PathError naming the folder and the rule."""
    work = _work(cfg)
    chosen = bool((cfg or {}).get("runs_dir") or (cfg or {}).get("library_dir"))
    runs, library, snapshots = runs_dir(cfg), library_dir(cfg), snapshots_dir(cfg)
    failed = _check_set(runs, library, snapshots)
    if failed is None:
        return {"runs_dir": runs, "library_dir": library, "snapshots_dir": snapshots,
                "source": "chosen" if chosen else "default"}
    if not chosen:
        short = short_form(work)
        if short is not None:
            short_set = (os.path.join(short, "runs"), os.path.join(short, "library"), os.path.join(short, "snapshots"))
            if _check_set(*short_set) is None:
                return {"runs_dir": short_set[0], "library_dir": short_set[1], "snapshots_dir": short_set[2],
                        "source": "short"}
    raise PathError(*failed)


def propose_data_dir(environ=None):
    """<system drive>\\rbench-data: the folder the wizard proposes when the default does not fit (not created)."""
    environ = os.environ if environ is None else environ
    drive = (environ.get("SystemDrive") or "C:").rstrip("\\/")
    return drive + "\\rbench-data"


# ---------------------------------------------------------------- who may change a data folder

# A data folder outside the user's profile must be changeable by nobody but this user, SYSTEM and Administrators
# (design 2.5): the library holds the runner programs and DLLs rbench starts (also with administrator rights, through
# "Apply NVIDIA profile"), the runs folder the results. A folder made in a drive's root or with Explorer's "New
# folder" takes the drive's permissions, which let every signed-in user (Authenticated Users) change it, and another
# user may have made the proposed <system drive>\rbench-data before this one did.
SID_SYSTEM = "S-1-5-18"
SID_ADMINISTRATORS = "S-1-5-32-544"
SID_TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
SID_CREATOR_OWNER = "S-1-3-0"            # becomes whoever makes an item inside (who must hold the right to)
SID_OWNER_RIGHTS = "S-1-3-4"             # limits the owner, who is checked by itself
# App packages and their capabilities (S-1-15-2-..., S-1-15-3-...): such an entry grants nothing by itself; an app
# container process needs its user's own access as well.
APP_PACKAGE_SID_PREFIX = "S-1-15-"
# Rights by which someone could change what is in a folder: add a file or a folder, write data, extended attributes
# or attributes (a reparse point), delete a child or the folder, change its permissions or its owner, and the
# generic rights that hold them (as the capture broker counts them, broker.loose_access).
CHANGE_RIGHTS = 0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000
# Rights on the folder above by which someone could delete the folder or put another one in its place.
REPLACE_RIGHTS = 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x10000000
DELETE = 0x10000
ALLOWED_ACE_TYPES = (0x0, 0x9)           # ACCESS_ALLOWED_ACE, ACCESS_ALLOWED_CALLBACK_ACE: mask, then the SID
DENIED_ACE_TYPES = (0x1, 0x6, 0xA, 0xC)
OBJECT_INHERIT_ACE, CONTAINER_INHERIT_ACE, INHERIT_ONLY_ACE, INHERITED_ACE = 0x1, 0x2, 0x8, 0x10
_names = {}


def access_findings(info, parent=None, user_sid=None, root=False, parent_root=False):
    """Who other than this user (user_sid), SYSTEM and Administrators may change a folder, from read_access answers
    of the folder (info) and of the folder above (parent, or None): {owner: the owner's SID when it is someone else
    (else None), writers: [SIDs that may change the folder or what is made in it], movers: [SIDs that may delete,
    rename or replace what is in the folder (a folder made in it included)], replacers: [SIDs that may delete or
    replace the folder through the folder above]}. Entries that pass only to what is made inside count for writers
    (a file made there carries them); a folder without an access list (everyone may do everything) gives
    "everyone", an allowing entry of another layout "an entry of type N". The right to delete a drive's root folder
    (root, parent_root) is not counted: a root cannot be deleted or renamed. Pure: tests give constructed
    entries."""
    trusted = {SID_SYSTEM, SID_ADMINISTRATORS} | ({user_sid} if user_sid else set())

    def scan(entries, rights, inheritable):
        if entries is None:
            return ["everyone"]
        found = []
        for kind, flags, mask, sid in entries:
            if kind in DENIED_ACE_TYPES:
                continue
            if flags & INHERIT_ONLY_ACE and not (inheritable and flags & (OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE)):
                continue
            if kind not in ALLOWED_ACE_TYPES:
                name = "an entry of type %d" % kind
            elif not mask & rights or sid in trusted or sid in (SID_CREATOR_OWNER, SID_OWNER_RIGHTS) or \
                    (sid or "").startswith(APP_PACKAGE_SID_PREFIX):
                continue
            else:
                name = sid or "an unreadable SID"
            if name not in found:
                found.append(name)
        return found

    owner = info.get("owner")
    return {"owner": None if owner in trusted or owner == SID_TRUSTED_INSTALLER else (owner or "an unknown owner"),
            "writers": scan(info.get("entries"), CHANGE_RIGHTS, True),
            "movers": scan(info.get("entries"), REPLACE_RIGHTS & ~(DELETE if root else 0), False),
            "replacers": scan(parent.get("entries"), REPLACE_RIGHTS & ~(DELETE if parent_root else 0), False)
            if parent is not None else []}


def read_access(path):
    """{owner: SID, entries: [(ace type, ace flags, access mask, SID)] or None (no access list)} of a file or folder,
    read with GetNamedSecurityInfoW. Windows only; raises OSError when the permissions cannot be read."""
    import ctypes
    import ctypes.wintypes as wt
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [wt.LPCWSTR, ctypes.c_int, wt.DWORD, ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.restype = wt.DWORD
    advapi32.GetAce.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetAce.restype = wt.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wt.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    def sid_text(sid):
        text = wt.LPWSTR()
        if not sid or not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return None
        try:
            return text.value
        finally:
            kernel32.LocalFree(text)

    owner, dacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    code = advapi32.GetNamedSecurityInfoW(path, 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                                          ctypes.byref(descriptor))     # SE_FILE_OBJECT; OWNER and DACL
    if code != 0:
        raise OSError(code, "the permissions of %s cannot be read" % path)
    try:
        if not dacl.value:
            return {"owner": sid_text(owner.value), "entries": None}
        count = ctypes.cast(dacl.value + 4, ctypes.POINTER(wt.WORD))[0]      # ACL: revision, -, size, count
        entries = []
        for index in range(count):
            ace = ctypes.c_void_p()
            if not advapi32.GetAce(dacl.value, index, ctypes.byref(ace)):
                raise OSError(ctypes.get_last_error(), "the permissions of %s cannot be read" % path)
            header = ctypes.cast(ace.value, ctypes.POINTER(ctypes.c_ubyte))
            kind, flags = header[0], header[1]
            mask = ctypes.cast(ace.value + 4, ctypes.POINTER(wt.DWORD))[0]
            sid = sid_text(ace.value + 8) if kind in ALLOWED_ACE_TYPES else None
            entries.append((kind, flags, mask, sid))
        return {"owner": sid_text(owner.value), "entries": entries}
    finally:
        kernel32.LocalFree(descriptor)


def account_name(sid):
    """DOMAIN\\name of a SID for the messages (LookupAccountSidW), else the SID itself."""
    if sid in _names:
        return _names[sid]
    name = sid
    if sys.platform == "win32" and isinstance(sid, str) and sid.startswith("S-"):
        try:
            import ctypes
            import ctypes.wintypes as wt
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            advapi32.ConvertStringSidToSidW.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
            advapi32.LookupAccountSidW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, wt.LPWSTR, ctypes.POINTER(wt.DWORD),
                                                   wt.LPWSTR, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_int)]
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            binary = ctypes.c_void_p()
            if advapi32.ConvertStringSidToSidW(sid, ctypes.byref(binary)):
                try:
                    user, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
                    size_user, size_domain, use = wt.DWORD(256), wt.DWORD(256), ctypes.c_int()
                    if advapi32.LookupAccountSidW(None, binary, user, ctypes.byref(size_user), domain,
                                                  ctypes.byref(size_domain), ctypes.byref(use)) and user.value:
                        name = "%s\\%s" % (domain.value, user.value) if domain.value else user.value
                finally:
                    kernel32.LocalFree(binary)
        except (OSError, AttributeError, ValueError):
            name = sid
    _names[sid] = name
    return name


def current_user_sid():
    """The SID of the user this process runs as (Windows), else None."""
    if sys.platform != "win32":
        return None
    from . import pipe
    return pipe.user_sid()


def access_check(path, user_sid=None):
    """Who other than this user, SYSTEM and Administrators may change folder path: {path, target (path, or the
    nearest folder above that exists when path does not: a folder made there takes its permissions), exists, owner,
    writers, movers, replacers (access_findings of target), problems: sentences (empty: nobody), fixable: True when
    giving target the private permissions would end every problem (nobody else may replace it from above)}.
    Windows only: elsewhere nothing is found."""
    path = os.path.normpath(os.path.abspath(path))
    result = {"path": path, "target": path, "exists": os.path.exists(path), "owner": None, "writers": [],
              "movers": [], "replacers": [], "problems": [], "fixable": True}
    if sys.platform != "win32":
        return result
    target = path
    while not os.path.exists(target):
        above = os.path.dirname(target)
        if above == target:
            return result
        target = above
    above = os.path.dirname(target)
    result["target"] = target
    try:
        user_sid = user_sid or current_user_sid()
        found = access_findings(read_access(target), read_access(above) if above != target else None, user_sid,
                                root=above == target, parent_root=os.path.dirname(above) == above)
    except OSError as error:
        text = "the permissions of %s cannot be read (%s)" % (target, error.strerror or error)
        result.update(problems=[text], fixable=False, error=text)
        return result
    result.update(found)
    problems = result["problems"]
    if found["owner"]:
        problems.append("%s is owned by %s, not by you, Administrators or SYSTEM" % (target,
                                                                                    account_name(found["owner"])))
    if found["writers"]:
        problems.append("%s lets %s add, change or delete what is in it" % (
            target, ", ".join(account_name(sid) for sid in found["writers"])))
    if found["replacers"]:
        problems.append("the folder above it, %s, lets %s delete or replace it" % (
            above, ", ".join(account_name(sid) for sid in found["replacers"])))
        result["fixable"] = False
    if problems and target != path:
        problems.insert(0, "%s does not exist yet and would take the permissions of %s" % (path, target))
    return result


def access_problems(path, user_sid=None):
    """access_check's sentences: who other than this user, SYSTEM and Administrators may change folder path (empty:
    nobody)."""
    return access_check(path, user_sid)["problems"]
