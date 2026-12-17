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


def logs_dir(cfg):
    return os.path.join(_work(cfg), "logs")


def vendor_dir(cfg):
    return os.path.join(_work(cfg), "vendor")


def settings_path(cfg=None):
    return os.path.join(_work(cfg), "settings.json")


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
    """[{folder: runs/library/snapshots, path, problems: [...]}] for the configured folders, each tested with the
    longest sample name it must hold (a run folder name, a host folder under the library)."""
    found = []
    for item in _samples(runs_dir(cfg), library_dir(cfg), snapshots_dir(cfg)):
        problems = check_path(item["sample"], item["kind"])
        if item["sample"] != item["path"]:
            problems = [text.replace(repr(item["sample"]), repr(item["sample"]) + " (a sample of the longest name "
                                     "the folder must hold)") for text in problems]
        found.append({"folder": item["folder"], "path": item["path"], "problems": problems})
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
