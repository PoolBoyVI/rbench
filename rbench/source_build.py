# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Build a runner from its repository's source with the user's own tools (design 4.1, way 3).

    plan(cfg, repo, ref=None)            -> what would happen, before anything is downloaded: the commit, the package,
                                            the toolchain, the missing tools and the exact commands
    build(cfg, plan, progress, cancel)   -> {runner, build, added, label, warnings, log, seconds}
    preflight(cfg, toolchain=None)       -> git, rustup/cargo, MSVC, dxc.exe, free disk (nothing is installed)
    explain_failure(step, output, code)  -> (kind, plain sentence) for a failed command
    source_words(files)                  -> {cause, headline, advice}: a source rbench cannot build, in plain words
    sdk_asked(files, build_rs)           -> the Direct3D 12 runtime the program will ask for, told by its source
    running(cfg)                         -> runner ids with a source build in progress

The ref is resolved to a commit first (the newest release tag by default, else the default branch head; a typed
tag, branch or full commit), from the git refs advertisement (no API request). The package is the one whose
build.rs exports D3D12SDKVersion (/EXPORT:D3D12SDKVersion), read from the commit's tree before the clone (one API
request plus the files from GitHub's raw host; on another site all of it by its API) and again from the checkout. The
commands, run in this order and shown to the user before (for another site than GitHub the clone address is on that
site, git is told to follow no redirect away from it, and git's helper for large files, Git LFS, to fetch nothing,
because the project says where it fetches from):

    git clone --filter=blob:none --no-checkout -- https://github.com/<o>/<r>.git <runner>\source
    git -C <runner>\source checkout --force --detach <commit>       (then rev-parse HEAD must be <commit>)
    rustup toolchain install <channel> --profile minimal --target x86_64-pc-windows-msvc     (only when missing)
    cargo fetch --locked                                             (in <runner>\source; the network is cargo's)
    cargo build --release --locked --offline -p <package> --target x86_64-pc-windows-msvc
        CARGO_TARGET_DIR=<runner>\target, DXC=<dxc.exe>, RUSTFLAGS=-C target-cpu=x86-64-v3,
        CARGO_PROFILE_RELEASE_LTO=fat, CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1, <NAME>_BUILD_ID=<commit12>-<utc>,
        RUSTUP_AUTO_INSTALL=0, without inherited runner variables

Every command runs unelevated in a Job object, so Cancel ends the whole tree (cargo, rustc, the linker). Output is
streamed to the progress callback (line, compiled, total) and to <runner>\logs\build-<utc>.log, which is kept. A
failure is explained in plain words (explain_failure) and nothing enters builds\ unless the program passed the
detection, carries the build id that was set, and its payload is complete. A program that will ask for a Direct3D 12
runtime rbench does not have is refused before that (runtime_refusal), in the plan and again from the checkout. One that
rbench can download (runtimes.further) is fetched before cargo runs, when the build does not bring it by itself: the
plan's notice names it, and a build without that yes asks (library.RuntimeNeeded). What a build that added nothing
leaves (source\, target\, logs\) stays for the next try, which is much faster with it; the user sees it on the Runners
tab and can remove it there (library.source_leftovers). Standard library only.
"""
import ctypes
import ctypes.wintypes as wt
import glob
import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import threading
import time
import tomllib

from . import fetch, github, inspect_exe, library, runners, runtimes, winutil

PLAN_SCHEMA = "app-source-plan-1"
TARGET = "x86_64-pc-windows-msvc"
FLAGS = {"rustflags": "-C target-cpu=x86-64-v3", "lto": "fat", "codegen_units": 1}
MIN_FREE_BYTES = 5 << 30
MIN_MSVC = (14, 28)
LOG_TAIL_LINES = 50
MAX_REPO_FILE = 4 << 20
MAX_LOOKED = 12                    # source files of each sort that a plan reads to learn the Direct3D 12 version
EXPORT_MARK = "/EXPORT:D3D12SDKVersion"
BUILD_ID_ENV = re.compile(r"rerun-if-env-changed=([A-Z][A-Z0-9_]*_BUILD_ID)\b")
COMPILING = re.compile(r"^\s*Compiling\s+\S+")
FINISHED = re.compile(r"^\s*Finished\b")
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
SHORT_SHA = re.compile(r"^[0-9a-f]{7,39}$")
# What a plan from the page may hold (checked_plan): a ref is a label (git ref names have no space or control
# character), the names are those analyse_sources reads.
PLAN_REF = re.compile(r"^[^\x00-\x20\x7f]{1,255}$")
PLAN_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")
PLAN_TOOLCHAIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$")
PLAN_BUILD_ID_ENV = re.compile(r"^[A-Z][A-Z0-9_]{0,60}_BUILD_ID$")
MAX_WARNINGS = 20
MAX_WARNING = 500
WINGET = {"git": "Git.Git", "rustup": "Rustlang.Rustup", "msvc": "Microsoft.VisualStudio.2022.BuildTools",
          "dxc": "Microsoft.VisualStudio.2022.BuildTools"}
INSTALLERS = {"git": "https://git-scm.com/download/win", "rustup": "https://rustup.rs/",
              "msvc": "https://visualstudio.microsoft.com/visual-cpp-build-tools/",
              "dxc": "https://developer.microsoft.com/windows/downloads/windows-sdk/"}
CREATE_SUSPENDED = 0x00000004
SKIP_FOLDERS = {".git", "target", "node_modules", ".github", "docs"}
OWN_CODE = {"src", "tests", "examples", "benches"}      # a crate's folders whose .rs files do not run while it is built

_lock = threading.RLock()
_running = {}                      # runner id -> repo, builds of this process


class SourceBuildError(library.LibraryError):
    """A source build that failed or cannot start; str() is a plain sentence. kind names the cause, log the kept
    log file, tail its last lines."""
    code = "refused"

    def __init__(self, message, kind="failed", log=None, tail=None, step=None):
        super().__init__(message)
        self.kind = kind
        self.log = log
        self.tail = list(tail or [])
        self.step = step


class NotReady(SourceBuildError):
    """Tools are missing: needs names each with its installer."""

    def __init__(self, message, needs):
        super().__init__(message, kind="missing-tools")
        self.needs = list(needs)


# ---------------------------------------------------------------- running builds

def _lock_file(cfg, runner_id):
    return os.path.join(library.runner_dir(cfg, runner_id), "build.lock")


def running(cfg):
    """The runner ids with a source build in progress: in this process, or in another one whose build.lock names
    a live process."""
    with _lock:
        found = set(_running)
    root = library.runners_root(cfg)
    for name in os.listdir(root) if os.path.isdir(root) else []:
        path = os.path.join(root, name, "build.lock")
        if name in found or not os.path.isfile(path):
            continue
        try:
            pid = int(library.read_json(path).get("pid") or 0)
        except (OSError, ValueError, TypeError):
            continue
        if pid and pid != os.getpid() and winutil.pid_alive(pid):
            found.add(name)
    return found


# ---------------------------------------------------------------- the tools on this PC

def _environ(env):
    return dict(os.environ if env is None else env)


def _which(name, env):
    return shutil.which(name, path=env.get("PATH") or env.get("Path") or os.defpath)


def _cargo_bin(env):
    home = env.get("CARGO_HOME") or os.path.join(env.get("USERPROFILE") or os.path.expanduser("~"), ".cargo")
    return os.path.join(home, "bin")


def _rustup_home(env):
    return env.get("RUSTUP_HOME") or os.path.join(env.get("USERPROFILE") or os.path.expanduser("~"), ".rustup")


def find_tool(name, env):
    """git, rustup or cargo: from PATH, else (rustup, cargo) rustup's default bin folder."""
    found = _which(name, env)
    if found:
        return found
    if name in ("rustup", "cargo"):
        candidate = os.path.join(_cargo_bin(env), name + ".exe")
        if os.path.isfile(candidate):
            return candidate
    return None


def toolchain_installed(channel, env):
    """Whether rustup has the toolchain (its folder under RUSTUP_HOME\\toolchains); nothing is run."""
    if not channel:
        return True
    folder = os.path.join(_rustup_home(env), "toolchains")
    names = os.listdir(folder) if os.path.isdir(folder) else []
    wanted = ("%s-%s" % (channel, TARGET)).lower()
    return any(name.lower() == wanted for name in names)


def _version_tuple(text):
    parts = re.findall(r"\d+", text)
    return tuple(int(part) for part in parts[:3])


def find_msvc(env, run_vswhere=True):
    """{path, version} of the newest MSVC x64 toolset (link.exe), or None: vswhere with the VCTools component when
    it is installed, else the Visual Studio folders under Program Files."""
    roots = []
    x86 = env.get("ProgramFiles(x86)") or env.get("PROGRAMFILES(X86)")
    vswhere = os.path.join(x86, "Microsoft Visual Studio", "Installer", "vswhere.exe") if x86 else None
    if run_vswhere and vswhere and os.path.isfile(vswhere):
        try:
            done = subprocess.run([vswhere, "-latest", "-products", "*", "-requires",
                                   "Microsoft.VisualStudio.Component.VC.Tools.x86.x64", "-property",
                                   "installationPath"], capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                                  creationflags=winutil.CREATE_NO_WINDOW)
            roots += [line.strip() for line in done.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError):
            pass
    for base in (env.get("ProgramFiles") or env.get("PROGRAMFILES"), x86):
        if base:
            roots += glob.glob(os.path.join(base, "Microsoft Visual Studio", "*", "*"))
    best = None
    for root in roots:
        for link in glob.glob(os.path.join(root, "VC", "Tools", "MSVC", "*", "bin", "Hostx64", "x64", "link.exe")):
            version = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(link)))))
            key = _version_tuple(version)
            if best is None or key > best[0]:
                best = (key, {"path": link, "version": version})
    return best[1] if best else None


def find_dxc(env):
    """dxc.exe: the DXC variable, else the newest Windows Kits 10 bin\\<version>\\x64, else PATH (the order of
    the runners' own build scripts)."""
    named = env.get("DXC")
    if named and os.path.isfile(named):
        return named
    x86 = env.get("ProgramFiles(x86)") or env.get("PROGRAMFILES(X86)")
    if x86:
        found = glob.glob(os.path.join(x86, "Windows Kits", "10", "bin", "*", "x64", "dxc.exe"))
        if found:
            found.sort(key=lambda path: _version_tuple(os.path.basename(os.path.dirname(os.path.dirname(path)))))
            return found[-1]
    return _which("dxc", env)


def sdk_version(dxc_path):
    """The Windows SDK version a dxc.exe belongs to ("10.0.26100.0" from ...\\Windows Kits\\10\\bin\\<version>\\x64),
    "other" for a dxc.exe elsewhere (the DXC variable or PATH), None without one. The build record keeps this, never
    the path."""
    if not dxc_path:
        return None
    folder = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(dxc_path))))
    return folder if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", folder) else "other"


def _free_bytes(folder):
    probe = os.path.abspath(folder)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            return None
        probe = parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def preflight(cfg, toolchain=None, env=None, run_vswhere=True):
    """What a source build needs on this PC, checked without installing or downloading anything:
    {ok, items: [{name, ok, found, detail}: found and detail are text for the user], needs: [{name, detail, winget, url,
    blocking}], tools: {git, rustup, cargo, dxc, link}, toolchain_installed, free_bytes, msvc_version, sdk_version (of
    the dxc.exe found)}. A missing toolchain is a need but not blocking: the build's own rustup command installs it (the
    user confirms the plan)."""
    env = _environ(env)
    items, needs = [], []
    tools = {name: find_tool(name, env) for name in ("git", "rustup", "cargo")}

    def item(name, ok, found, detail, blocking=True):
        items.append({"name": name, "ok": bool(ok), "found": found, "detail": detail})
        if not ok:
            needs.append({"name": name, "detail": detail, "winget": WINGET.get(name), "url": INSTALLERS.get(name),
                          "blocking": blocking})

    item("git", tools["git"], tools["git"], "git is needed to download the source"
         if not tools["git"] else "git found")
    item("rustup", tools["rustup"] and tools["cargo"], tools["rustup"],
         "Rust (rustup and cargo) is not installed" if not (tools["rustup"] and tools["cargo"]) else "rustup found")
    msvc = find_msvc(env, run_vswhere)
    if msvc and _version_tuple(msvc["version"])[:2] < MIN_MSVC:
        item("msvc", False, msvc["path"], "the Microsoft C++ build tools %s are older than %d.%d"
             % ((msvc["version"],) + MIN_MSVC))
    else:
        item("msvc", msvc, msvc["path"] if msvc else None,
             "the Microsoft C++ build tools (x64, with link.exe) are not installed" if not msvc
             else "MSVC %s" % msvc["version"])
    dxc = find_dxc(env)
    item("dxc", dxc, dxc, "the DirectX shader compiler (dxc.exe, part of the Windows SDK) was not found"
         if not dxc else "dxc.exe found")
    free = _free_bytes(library.library_dir(cfg))
    # As Windows counts, and rounded down: "5.0 GB free, at least 5 GB needed" would be no reason.
    low, room = free is not None and free < MIN_FREE_BYTES, "%.1f GB" % ((free or 0) * 10 // (1 << 30) / 10)
    item("disk", not low, None if low or free is None else room,
         "%s free on the library's drive; a build needs at least %d GB" % (room, MIN_FREE_BYTES >> 30) if low else
         "the free space could not be read" if free is None else "enough free space")
    installed = toolchain_installed(toolchain, env)
    if toolchain:
        items.append({"name": "toolchain", "ok": installed, "found": toolchain,
                      "detail": "Rust %s is installed" % toolchain if installed else
                      "Rust %s is not installed yet: the build installs it with rustup (about 250 MB)" % toolchain})
        if not installed:
            needs.append({"name": "toolchain", "detail": "Rust %s will be installed by rustup" % toolchain,
                          "winget": None, "url": None, "blocking": False})
    tools.update(dxc=dxc, link=msvc["path"] if msvc else None)
    return {"ok": not any(need["blocking"] for need in needs), "items": items, "needs": needs, "tools": tools,
            "toolchain_installed": installed, "free_bytes": free, "msvc_version": msvc["version"] if msvc else None,
            "sdk_version": sdk_version(dxc)}


# ---------------------------------------------------------------- reading the repository

def resolve_ref(repo, ref=None):
    """(ref name, kind: tag | branch | commit, commit sha) from the refs advertisement (no API request): the newest
    release tag by default, else the default branch head, as "HEAD" asks for it."""
    refs = github.ls_remote(repo)
    ref = str(ref or "").strip()
    if ref in ("", "HEAD"):
        tag = None
        try:
            tag = github.latest_tag(repo) if not ref else None
        except github.GitHubError:
            tag = None
        if tag and tag in refs["tags"]:
            return tag, "tag", refs["tags"][tag]
        branch = refs.get("default_branch")
        head = refs.get("head") or refs["branches"].get(branch or "")
        if not head:
            raise library.Refused("%s has no branch to build" % repo)
        return branch or "HEAD", "branch", head
    if ref in refs["tags"]:
        return ref, "tag", refs["tags"][ref]
    if ref in refs["branches"]:
        return ref, "branch", refs["branches"][ref]
    lowered = ref.lower()
    if FULL_SHA.match(lowered):
        return lowered, "commit", lowered
    if SHORT_SHA.match(lowered):
        tips = list(refs["tags"].values()) + list(refs["branches"].values())
        known = {sha for sha in tips if sha.startswith(lowered)}
        if len(known) == 1:
            return lowered, "commit", known.pop()
        raise library.Refused("give the commit in full (40 characters): %s is not the tip of a branch or tag" % ref)
    raise library.Refused("%s has no branch or tag named %s" % (repo, ref))


def _toml_string(text, section, key):
    """The string value of key in [section] of a small TOML file (no full parser: the Cargo.toml lines rbench
    needs)."""
    current = None
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        header = re.match(r"^\[\[?\s*([A-Za-z0-9_.-]+)\s*\]\]?$", line)
        if header:
            current = header.group(1)
            continue
        if current == section:
            match = re.match(r'^%s\s*=\s*["\']([^"\']+)["\']' % re.escape(key), line)
            if match:
                return match.group(1)
    return None


MAIN_RS = "src/main.rs"


def _crate_prefix(build_rs):
    """What the paths of the crate of this build.rs begin with: its folder and a slash, or nothing at the top."""
    return build_rs[:-len("build.rs")]


def _builds_a_program(files, build_rs):
    """Whether the crate of this build.rs builds a program: it has src/main.rs (listed in `files`, read or not),
    or its Cargo.toml names a [[bin]]."""
    prefix = _crate_prefix(build_rs)
    if prefix + MAIN_RS in files:
        return True
    manifest = files.get(prefix + "Cargo.toml") or ""
    return bool(re.search(r"(?m)^\s*\[\[\s*bin\s*\]\]", manifest))


def _exporting(files):
    """The build.rs files that could be the runner's: those that export D3D12SDKVersion."""
    exporting = sorted(path for path, text in files.items()
                       if path.split("/")[-1] == "build.rs" and EXPORT_MARK in text)
    if len(exporting) > 1:
        # A library crate may carry the export for the program that links it: of several, the runner is the one
        # crate that builds a program (it has src/main.rs, or names a [[bin]]).
        programs = [path for path in exporting if _builds_a_program(files, path)]
        if len(programs) == 1:
            exporting = programs
    return exporting


def analyse_sources(files):
    """{package, bin, build_rs, build_id_env, toolchain, crates, problems} from the repository's files
    ({relative path with forward slashes: text}): build.rs files, the Cargo.toml beside them, rust-toolchain(.toml)
    and Cargo.lock."""
    result = {"package": None, "bin": None, "build_rs": None, "build_id_env": None, "toolchain": None,
              "crates": None, "problems": []}
    exporting = _exporting(files)
    if len(exporting) != 1:
        result["problems"].append("no build.rs exports D3D12SDKVersion: this is not a runner of the family"
                                  if not exporting else "several build.rs export D3D12SDKVersion (%s): rbench cannot "
                                  "tell which program is the runner" % ", ".join(exporting))
    else:
        build_rs = exporting[0]
        result["build_rs"] = build_rs
        folder = build_rs.rsplit("/", 1)[0] if "/" in build_rs else ""
        manifest = files.get((folder + "/" if folder else "") + "Cargo.toml")
        if manifest is None:
            result["problems"].append("no Cargo.toml beside %s" % build_rs)
        else:
            package = _toml_string(manifest, "package", "name")
            result["package"] = package
            result["bin"] = _toml_string(manifest, "bin", "name") or package
            if not package:
                result["problems"].append("the Cargo.toml beside %s names no package" % build_rs)
        match = BUILD_ID_ENV.search(files[build_rs])
        result["build_id_env"] = match.group(1) if match else None
    for name in ("rust-toolchain.toml", "rust-toolchain"):
        text = files.get(name)
        if text is None:
            continue
        channel = _toml_string(text, "toolchain", "channel")
        if channel is None and name == "rust-toolchain":
            first = text.strip().splitlines()[0].strip() if text.strip() else ""
            channel = first if re.match(r"^[A-Za-z0-9._-]+$", first) else None
        result["toolchain"] = channel
        break
    lock = files.get("Cargo.lock")
    if lock is not None:
        result["crates"] = lock.count("[[package]]")
    else:
        result["problems"].append("the repository has no Cargo.lock: rbench builds only with --locked")
    return result


# A source rbench cannot build, for the user: what is the case, then what to do. The problems analyse_sources found
# follow as the details (inspect_exe.with_details), as in every refusal on the ways of adding a runner.
NOT_BY_ITSELF = "rbench cannot build this source by itself: "
SOURCE_CAUSES = {
    "several": "it holds more than one program that could be the runner, and rbench cannot tell which one is.",
    "none": "it does not look like the source of a runner rbench can fly.",
    "incomplete": "a file that the build needs is missing or incomplete.",
}
INSTEAD = ("Add a release instead (Download release), or build it yourself and pick the program in your build's folder "
           "(Pick program).")
RIGHT_ADDRESS = ("Check that the address is the runner's own repository. If it is, add a release instead (Download "
                 "release), or build it yourself and pick the program in your build's folder (Pick program).")


def source_words(files):
    """Why rbench cannot build these files, for the user: {"cause", "headline", "advice"}. When several causes
    meet, the question which program is the runner comes first: "several" (more than one program could be the
    runner) or "none" (no program could), then "incomplete" (a file of the one runner's crate or the lock file)."""
    candidates = _exporting(files)
    cause = "several" if len(candidates) > 1 else "incomplete" if candidates else "none"
    return {"cause": cause, "headline": NOT_BY_ITSELF + SOURCE_CAUSES[cause],
            "advice": RIGHT_ADDRESS if cause == "none" else INSTEAD}


def source_refusal(files, problems, repo, ref):
    """The refusal of a source rbench cannot build, as one text: source_words' headline and advice, then the
    problems (analyse_sources) of repo at ref."""
    words = source_words(files)
    return inspect_exe.with_details("%s %s" % (words["headline"], words["advice"]),
                                    "%s at %s: %s" % (repo, ref, "; ".join(problems)))


# ---- which Direct3D 12 runtime the program will ask for
# The line that makes the export build.rs names: #[no_mangle] pub static D3D12SDKVersion: u32 = 621; also with the name
# of a constant, or in an atomic (the same bytes in the program). What stands there is what the built program exports.
SDK_STATIC = re.compile(r"\bstatic\s+(?:mut\s+)?D3D12SDKVersion\s*:[^=;]+=([^;]+);")
SDK_NUMBER = re.compile(r"^(\d[\d_]*?)_?(?:[iu](?:8|16|32|64|size))?$")
SDK_ATOMIC = re.compile(r"^(?:\w+::)*Atomic\w+::new\((.*)\)$", re.S)
SDK_NAME = re.compile(r"^(?:\w+::)*[A-Za-z_]\w*$")
LIKELY = re.compile(r"(?i)(agility|d3d12|sdk|/main\.rs$)[^/]*$")
RUNTIME_FILE = "d3d12core.dll"
SDK_OLDEST = 600                   # a smaller number is hardly a version of the runtime, but another constant
# In a build script: it may put the runtime beside the program (the two exports and a linker's d3d12.dll are none).
RUNTIME_MARK = re.compile(r'(?i)d3d12core|agility|microsoft\.direct3d|["/\\]d3d12["/\\]|\bd3d12\w*::')
# A loop that only tells the linker the names of libraries: "d3d12" among them is Windows' own file.
LINKING = re.compile(r'\bfor\s+\w+\s+in\s+&?\[[^\[\]]*\](?:\.\w+\(\))?\s*'
                     r'\{\s*(?:println!\(\s*"cargo::?rustc-link-[^"]*"(?:\s*,\s*\w+)*\s*,?\s*\);\s*)+\}')
LOCKED_NAME = re.compile(r'(?m)^name\s*=\s*"([^"]+)"')
OWN_PACKAGE = re.compile(r'(?m)^name = "([^"]+)"\r?\nversion = .*\n(?!source)')    # in Cargo.lock: the project's own
COMMENT = re.compile(r"(^|\s)(?://[^\n]*|/\*.*?\*/)", re.M | re.S)
TESTS = re.compile(r"#\[cfg\(test\)\]\s*mod\s+\w+\s*\{.*", re.S)


def _code(text):
    """Rust text without its comments (an address in a string keeps its //) and the tests at its end: what gets into
    the program."""
    return TESTS.sub("", COMMENT.sub(r"\1", text))


def _module(path):
    """The name by which other Rust files know a file: its own, its folder's for a mod.rs, its crate's for a lib.rs."""
    parts = path[:-len(".rs")].split("/")
    above = {"mod": 2, "lib": 3}.get(parts[-1], 1)
    return parts[-above if len(parts) >= above else -1].replace("-", "_")


def _crate_of(path):
    """What the paths of the crate of this Rust file begin with (_crate_prefix): all before its src folder, else the
    file's own folder."""
    before, src, _rest = ("/" + path).rpartition("/src/")
    return ((before if src else ("/" + path).rpartition("/")[0]) + "/")[1:]


def _constant(text, path, files, depth=0):
    """The number that the text of a Rust constant stands for in the file path, or None: the number itself, or the name
    of a constant of the same file, else of the module that it or the file's `use` names. Every module on the way must
    be in the project: a crate from elsewhere can have a name in it that a file here has too."""
    text = re.sub(r"\s+as\s+\w+$", "", text.strip())
    atomic = SDK_ATOMIC.match(text)
    text = atomic.group(1).strip() if atomic else text
    if SDK_NUMBER.match(text):
        return int(SDK_NUMBER.match(text).group(1).replace("_", ""))
    if depth > 3 or not SDK_NAME.match(text):
        return None
    *modules, name = text.split("::")
    defined = re.compile(r"\bconst\s+%s\s*:[^=;]+=([^;]+);" % name)
    code, places = _code(files[path]), [path]
    if set(modules) - {"self"} or not defined.search(code):
        for used in [] if modules else re.findall(r"\buse\s+([^;]+);", code):
            last = re.search(r"(\w+)::(?:\{[^{}]*)?\b%s\b" % name, used)       # use first::last::{OTHER, name};
            modules += [re.search(r"\w+", used).group(), last.group(1)] if last else []
        modules = [module for module in modules if module not in ("crate", "self", "super")]
        rust = {other: _module(other) for other in files if other.endswith(".rs")}
        places = [other for other in rust if modules and rust[other] == modules[-1]]
        if not set(modules) <= set(rust.values()):
            return None
    values = {_constant(value, other, files, depth + 1) for other in places
              for value in defined.findall(_code(files[other]))}
    return values.pop() if len(values) == 1 else None


def sdk_asked(files, build_rs):
    """(number, file) of the Direct3D 12 runtime that the program of this build.rs will ask for: the line of its source
    that makes the export. None when it cannot be told for sure: no such line, two that differ, a value that is worked
    out or is no version, or a line in src/bin/, which may be another program's. The runner's own crate counts first: a
    library beside it may have the line for its own tests. A crate that builds a program has it for that program."""
    own = _crate_prefix(build_rs)
    rust = [path for path in sorted(files) if path.endswith(".rs")]
    for group in ([path for path in rust if path.startswith(own + "src/")],
                  [path for path in rust if not (OWN_CODE - {"src"}) & set(path.split("/")[:-1]) and (
                      _crate_of(path) == own or not _builds_a_program(files, _crate_of(path) + "build.rs"))]):
        found = [(None if "/src/bin/" in "/" + path else _constant(value, path, files), path) for path in group
                 if "D3D12SDKVersion" in files[path] for value in SDK_STATIC.findall(_code(files[path]))]
        if found:
            number = found[0][0]
            return found[0] if {other for other, _path in found} == {number} and (number or 0) >= SDK_OLDEST else None
    return None


def _toml(text):
    """What a Cargo.toml or Cargo.lock says, {} when it is missing or not understood."""
    try:
        return tomllib.loads(text or "")
    except (ValueError, RecursionError):
        return {}


def _manifest_of(path, manifests):
    """The Cargo.toml of the crate that this file belongs to: the nearest one above it, or None. (Git holds no path that
    begins with a slash, but a site can list one, and nothing lies above that.)"""
    folder = posixpath.dirname(path.lstrip("/"))
    while folder and posixpath.join(folder, "Cargo.toml") not in manifests:
        folder = posixpath.dirname(folder)
    found = posixpath.join(folder, "Cargo.toml")
    return found if found in manifests else None


def _outside_code(path, manifests):
    """Whether a Rust file may run while cargo builds: it lies in no folder of a crate's own code, or it is the build.rs
    of a crate (one that lies in such a folder itself)."""
    return not OWN_CODE & set(path.split("/")[:-1]) or (
        path.split("/")[-1] == "build.rs" and _crate_prefix(path) + "Cargo.toml" in manifests)


def _manifests(rust, manifests):
    """Those of the Cargo.toml files that _idle needs: of each crate that may have a build script, and the top one."""
    return {_manifest_of(path, manifests) for path in rust if _outside_code(path, manifests)} - {None} \
        | {"Cargo.toml"} & set(manifests)


def _folder(path):
    """A folder of the project in one way of writing it (Windows does not tell capitals from small letters)."""
    return posixpath.normpath(path).lower()


def _dependencies(manifest, files, kinds=("dependencies", "build-dependencies")):
    """[(name, package, folder)] of what this Cargo.toml says its crate needs, on whatever system; name: what the crate
    calls the package, folder: where it lies in the project, or None. In the top one also what the others refer to."""
    crate, shared, found = _toml(files.get(manifest)), _toml(files.get("Cargo.toml")).get("workspace"), []
    try:
        for table in [crate, crate.get("workspace") or {}, *(crate.get("target") or {}).values()]:
            for name, what in [pair for kind in kinds for pair in table.get(kind, {}).items()]:
                folder = posixpath.dirname(manifest)
                if isinstance(what, dict) and what.get("workspace"):
                    what, folder = shared["dependencies"][name], ""
                what = what if isinstance(what, dict) else {}
                place = posixpath.join(folder, what["path"].replace("\\", "/")) if "path" in what else None
                found.append((name, str(what.get("package", name)), None if place is None else _folder(place)))
    except (AttributeError, KeyError, TypeError):
        pass                                            # not understood: what was read so far
    return found


def _taking_part(files):
    """{name: its entries in Cargo.lock} of the packages that can take part in the build of the runner: its own, the
    first, and all that it needs and these need in turn. cargo is held to that file (--locked), which has them for every
    system and feature, and also what only tests need: rather one too many. None when it cannot be told."""
    runner, packages = _exporting(files), {}
    name = _toml_string(files.get(_crate_prefix(runner[0]) + "Cargo.toml") or "", "package", "name") \
        if len(runner) == 1 else None
    try:
        for package in _toml(files.get("Cargo.lock"))["package"]:
            packages.setdefault(package["name"], []).append(package)
        found, left = {}, [name]
        while left:
            one = left.pop()
            if one not in found:
                found[one] = packages[one]
                left += [text.split()[0] for package in found[one] for text in package.get("dependencies", [])]
        return found
    except (AttributeError, IndexError, KeyError, TypeError):
        return None


def _idle(files):
    """The Cargo.toml files of the crates that surely have no part in the build of the runner, so that their build
    scripts never run: those of other programs. A second workspace in the project may hold crates of the same names;
    these are not meant when Cargo.lock has one such package of the project, and the runner's or the top Cargo.toml
    says that it lies elsewhere."""
    part, idle = _taking_part(files), set()
    if part is None:
        return idle
    runner = _crate_prefix(_exporting(files)[0]) + "Cargo.toml"
    places = {next(iter(part)): {_folder(posixpath.dirname(runner))}}
    for _name, package, folder in _dependencies(runner, files) + _dependencies("Cargo.toml", files):
        if folder is not None:
            places.setdefault(package, set()).add(folder)
    for path in files:
        crate = _toml(files[path]).get("package") if path.split("/")[-1] == "Cargo.toml" else None
        name = crate.get("name") if isinstance(crate, dict) else None
        if not isinstance(name, str):
            continue                                    # not understood, or no crate: not sure
        own = [package for package in part.get(name, []) if "source" not in package]
        elsewhere = name in places and _folder(posixpath.dirname(path)) not in places[name]
        if name not in part or len(own) == 1 and elsewhere:
            idle.add(path)
    return idle


def _own_needs(files):
    """{name: [name]} of the project's own packages in Cargo.lock and those of them that each needs, as Rust writes a
    name. {} when that file is not understood."""
    needs = {}
    try:
        for package in _toml(files.get("Cargo.lock"))["package"]:
            if "source" not in package:
                needs.setdefault(package["name"].replace("-", "_"), []).extend(
                    text.split()[0].replace("-", "_") for text in package.get("dependencies", []))
    except (AttributeError, IndexError, KeyError, TypeError):
        return {}
    return {name: [need for need in wanted if need in needs] for name, wanted in needs.items()}


def _called(paths, files):
    """{name: folder or None} of the crates and modules that these Rust files name (the first word of a::b), as far as
    files has their text, of the crates that are there for a build.rs among them: the name it has for them and their
    own, and of the crates of the project that all these need in turn, which they may call by yet another name."""
    called = {name: None for path in paths for name in re.findall(r"(?<![\w:])(\w+)::", _code(files.get(path) or ""))}
    for path in paths:
        if path.split("/")[-1] == "build.rs":
            for *names, folder in _dependencies(_crate_prefix(path) + "Cargo.toml", files, ("build-dependencies",)):
                called.update({name.replace("-", "_"): folder for name in names})
    needs, left = _own_needs(files), list(called)
    while left:
        more = [name for name in needs.get(left.pop(), []) if name not in called]
        called.update(dict.fromkeys(more))
        left += more
    return called


def _scripts(paths, files):
    """Those of the paths that can run while cargo builds the runner: the .rs files outside the folders of a crate's own
    code, but for the crates that have no part in it, those that a build.rs of the others names, and the crates of the
    project that one of these calls. (A crate whose Cargo.toml says that its build script is a file in the folder of
    another program is not seen: that would take the Cargo.toml of every crate.)"""
    rust, idle = [path for path in paths if path.endswith(".rs")], _idle(files)
    loose = {path: _manifest_of(path, files) for path in rust if _outside_code(path, files)}
    found = {path for path, crate in loose.items() if crate not in idle}
    named = {posixpath.normpath(_crate_prefix(path) + name) for path in found if path.split("/")[-1] == "build.rs"
             for name in re.findall(r'"([^"\n]+\.rs)"', files.get(path) or "")} & set(rust)
    # A file that is taken in from the folder of another program may take in the ones beside it.
    lent = {_manifest_of(path, files) for path in named}
    found |= named | {path for path, crate in loose.items() if crate in lent}
    called = _called(found, files)
    crates = tuple(_crate_of(path) + "src/" for path in rust if path.endswith("src/lib.rs") and (
        _module(path) in called or _folder(_crate_of(path)) in called.values()))
    return [path for path in rust if path in found or path.startswith(crates)]


def _may_bring_runtime(files):
    """Whether the build itself may put a D3D12 folder beside the program (cargo's folder for it is a build script's to
    write into): the project holds the runtime's file, a build script that can run speaks of it, or a crate that the
    runner needs is named after it. A script may also call a crate of the project that is not among _scripts, because
    its folder has another name."""
    lock, scripts = files.get("Cargo.lock") or "", _scripts(files, files)
    own = {name.replace("-", "_") for name in OWN_PACKAGE.findall(lock)}
    crates = [path for path in scripts if path.endswith("src/lib.rs")]
    known = {_module(path) for path in crates} | {_folder(_crate_of(path)) for path in crates}
    return any(path.lower().endswith(RUNTIME_FILE) for path in files) \
        or any("agility" in name.lower() for name in _taking_part(files) or LOCKED_NAME.findall(lock)) \
        or any(name in own and not {name, folder} & known for name, folder in _called(scripts, files).items()) \
        or any(RUNTIME_MARK.search(LINKING.sub("", _code(files[path]))) for path in scripts)


def runtime_missing(files, build_rs, target_dir):
    """(number, file) as sdk_asked tells it, when that runtime will surely not lie beside the program after the build.
    None when the number cannot be told for sure, and when the right runtime may lie there, because
    library.plan_payload then takes that one: a build script may put it there, or it is there from an earlier build."""
    asked = sdk_asked(files, build_rs) if build_rs else None
    beside = os.path.join(target_dir, TARGET, "release", library.D3D12_FOLDER, library.D3D12_CORE)
    if not asked or _may_bring_runtime(files) or inspect_exe.sdk_version_of_runtime(beside) == asked[0]:
        return None
    return asked


def runtime_refusal(files, build_rs, target_dir, repo, ref):
    """The refusal of a source whose program would ask for a Direct3D 12 runtime that rbench does not have, as one text,
    or None. A build takes many minutes, and library.plan_payload would only then refuse the program."""
    asked = runtime_missing(files, build_rs, target_dir)
    problem = library.runtime_problem(asked[0]) if asked else None
    if not problem:
        return None
    return inspect_exe.with_details("rbench does not build this source, because it could not use the program: %s."
                                    % problem, "%s at %s: D3D12SDKVersion is %d in %s" % (repo, ref, *asked))


def _runtime_files(files, listed, build_rs, read):
    """What else of the commit runtime_refusal needs before the clone, {path: text}: the likely files of the runner's
    own crate up to the one with the export's line, and the file of the constant it names. Only when it is another
    runtime than the setup's also the build scripts and the rest of the files with a likely name. {} when that is too
    much to read one by one: the checkout is looked at anyway, before anything is built. listed: the commit's paths;
    read(path): a file's text."""
    rust = [path for path in listed if path.endswith(".rs") and not SKIP_FOLDERS & set(path.split("/")[:-1])]
    own = _crate_prefix(build_rs) + "src/"
    likely = sorted((path for path in rust if path.startswith(own)),
                    key=lambda path: (not LIKELY.search(path), path.count("/"), path))[:MAX_LOOKED]
    more, line = {}, None
    for path in likely:
        more[path] = read(path)
        line = SDK_STATIC.search(_code(more[path]))
        if line:
            break
    if not line:
        return {}
    if sdk_asked(dict(files, **more), build_rs) is None:
        name = ([""] + re.findall(r"\w+", re.sub(r"\sas\s+\w+", "", line.group(1))))[-1]
        if not name:                                    # nothing that names a number, as in a text to be filled in
            return {}
        words = {word for text in _code(more[path]).splitlines() if name in text for word in re.findall(r"\w+", text)}
        for other in [other for other in rust if _module(other) in words and other not in more][:MAX_LOOKED]:
            more[other] = read(other)
    asked = sdk_asked(dict(files, **more), build_rs)
    if not asked:
        return {}
    if asked[0] == library.pinned_d3d12_version():
        return more
    # First what tells which build scripts can run: most of these Cargo.toml files are in `files` already.
    crates = _manifests(rust, {path for path in listed if path.split("/")[-1] == "Cargo.toml"}) - set(files)
    if len(crates) > MAX_LOOKED:
        return {}
    more.update({path: read(path) for path in sorted(crates)})
    scripts = _scripts(rust, dict(files, **more))
    if len(scripts) > 3 * MAX_LOOKED:
        return {}
    for other in [path for path in likely if LIKELY.search(path)] + scripts:
        if other not in more and not files.get(other):
            more[other] = read(other)
    return dict(more, **{path: "" for path in listed if path.lower().endswith(RUNTIME_FILE)})


def _wanted(path):
    name = path.split("/")[-1]
    return name in ("build.rs", "Cargo.toml") or path in ("rust-toolchain.toml", "rust-toolchain", "Cargo.lock")


def remote_files(repo, commit, cancel=None):
    """The files analyse_sources needs, read at the commit before any clone: the tree, then each file, as the
    repository's site gives them (github.Client.tree and file_at). Only build.rs files with a Cargo.toml beside them
    are read."""
    site = github.site(repo)
    listed = [entry.get("path") for entry in site.tree(repo, commit, cancel) if entry.get("type") == "blob"]
    paths = [path for path in listed if path and _wanted(path) and not any(
        part in SKIP_FOLDERS for part in path.split("/")[:-1])]
    folders = {path.rsplit("/", 1)[0] if "/" in path else "" for path in paths if path.endswith("build.rs")}
    paths = [path for path in paths if not path.endswith("Cargo.toml") or (
        path.rsplit("/", 1)[0] if "/" in path else "") in folders]
    # Which crates build a program is told by the tree alone: that src/main.rs is there.
    files = {(folder + "/" if folder else "") + MAIN_RS: "" for folder in folders
             if (folder + "/" if folder else "") + MAIN_RS in listed}

    def read(path):
        fetch.check_cancel(cancel)
        # "-sig": without the mark that some editors put before the first character. cargo skips it too.
        return site.file_at(repo, commit, path, MAX_REPO_FILE, cancel).decode("utf-8-sig", "replace")

    for path in sorted(paths):
        files[path] = read(path)
    runner = _exporting(files)
    if len(runner) == 1:
        try:
            files.update(_runtime_files(files, [path for path in listed if path], runner[0], read))
        except (github.GitHubError, fetch.FetchError):
            pass                                # the plan holds without them, and the checkout has them all
    return files


def local_files(folder):
    """The same files from a checkout, with all of its Rust source (runtime_refusal)."""
    files = {}
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_FOLDERS)
        relative_root = os.path.relpath(root, folder).replace("\\", "/")
        for name in names:
            path = name if relative_root == "." else relative_root + "/" + name
            if name.lower() == RUNTIME_FILE:
                files[path] = ""                                            # listed, not read
            elif _wanted(path) or name.endswith(".rs"):
                try:
                    with open(os.path.join(root, name), "r", encoding="utf-8-sig", errors="replace") as handle:
                        files[path] = handle.read(MAX_REPO_FILE)
                except OSError:
                    continue
    needed = _manifests([path for path in files if path.endswith(".rs")], files)
    return {path: text for path, text in files.items() if not path.endswith("Cargo.toml") or path in needed}


LFS_POINTER = b"version https://git-lfs.github.com/spec/"


def left_in_lfs(folder):
    """A file of a checkout that is only a pointer to Git LFS (see GIT_LFS_SKIP_SMUDGE in build_env), or None."""
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(name for name in dirs if name not in SKIP_FOLDERS)
        for name in sorted(names):
            path = os.path.join(root, name)
            try:
                if os.path.getsize(path) < 1024:
                    with open(path, "rb") as handle:
                        if handle.read(len(LFS_POINTER)) == LFS_POINTER:
                            return os.path.relpath(path, folder).replace("\\", "/")
            except OSError:
                continue
    return None


# ---------------------------------------------------------------- the plan

def flags_hash(flags, toolchain, package):
    text = json.dumps({"flags": flags, "toolchain": toolchain, "package": package, "target": TARGET}, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]


def runner_for_repo(cfg, repo, sha256=None):
    """The runner id a build of repo goes to: the library's runner of that repository, an unfinished first build's
    folder of the same repository, else a new id. sha256: the program's, when it is there already (a release)."""
    existing = library.find_runner_by_repo(cfg, repo)
    if existing:
        return existing
    root = library.runners_root(cfg)
    for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        pending = os.path.join(root, name, "pending.json")
        if library.RUNNER_ID.match(name) and not os.path.isfile(os.path.join(root, name, "runner.json")) \
                and os.path.isfile(pending):
            try:
                if str(library.read_json(pending).get("repo") or "").casefold() == repo.casefold():
                    return name
            except (OSError, ValueError):
                continue
    return library.new_runner_id(cfg, github.name_of(repo), repo, sha256=sha256)


def build_env(cfg, plan, base=None):
    """The environment of the cargo commands: the user's, without inherited runner variables, plus the plan's."""
    env = _environ(base)
    for name in list(env):
        if name.upper().startswith(runners.ENV_STRIP_PREFIXES) or name.upper().endswith("_BUILD_ID"):
            del env[name]
    bin_dir = _cargo_bin(env)
    if os.path.isdir(bin_dir) and bin_dir.lower() not in (env.get("PATH") or "").lower():
        env["PATH"] = bin_dir + os.pathsep + (env.get("PATH") or "")
    env.update({
        "CARGO_TARGET_DIR": plan["target_dir"],
        "RUSTFLAGS": plan["flags"]["rustflags"],
        "CARGO_PROFILE_RELEASE_LTO": plan["flags"]["lto"],
        "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": str(plan["flags"]["codegen_units"]),
        "RUSTUP_AUTO_INSTALL": "0",
        "GIT_TERMINAL_PROMPT": "0",
        "GCM_INTERACTIVE": "never",
        "CARGO_TERM_COLOR": "never",
        "CARGO_TERM_PROGRESS_WHEN": "never",
    })
    if github.host_of(plan["repo"]):            # else a project's .lfsconfig has git ask any address it names
        env["GIT_LFS_SKIP_SMUDGE"] = "1"
    if plan.get("dxc"):
        env["DXC"] = plan["dxc"]
    if plan.get("build_id_env") and plan.get("build_id") and PLAN_BUILD_ID_ENV.match(plan["build_id_env"]):
        env[plan["build_id_env"]] = plan["build_id"]
    return env


def commands(plan):
    """The commands of a plan, in order: [{step, argv, cwd, network, text}]."""
    source, git = plan["source_dir"], [plan["tools"].get("git") or "git"]
    if github.host_of(plan.get("repo")):        # the user has read this site's name, and no other
        git += ["-c", "http.followRedirects=false"]
    rustup, cargo = plan["tools"].get("rustup") or "rustup", plan["tools"].get("cargo") or "cargo"
    steps = []
    if plan.get("checkout_exists"):
        steps.append(("fetch", git + ["-C", source, "fetch", "--filter=blob:none", "--tags", "--force", "origin"],
                      None, True))
    else:
        steps.append(("clone", git + ["clone", "--filter=blob:none", "--no-checkout", "--", plan["clone_url"],
                                      source], None, True))
    steps.append(("checkout", git + ["-C", source, "checkout", "--force", "--detach", plan["commit"]], None, True))
    steps.append(("verify", git + ["-C", source, "rev-parse", "HEAD"], None, False))
    if plan.get("toolchain") and not plan.get("toolchain_installed"):
        steps.append(("toolchain", [rustup, "toolchain", "install", plan["toolchain"], "--profile", "minimal",
                                    "--target", TARGET], source, True))
    steps.append(("fetch-crates", [cargo, "fetch", "--locked"], source, True))
    steps.append(("build", [cargo, "build", "--release", "--locked", "--offline", "-p",
                            plan.get("package") or "<package>", "--target", TARGET], source, False))
    return [{"step": step, "argv": argv, "cwd": cwd, "network": network, "text": subprocess.list2cmdline(argv)}
            for step, argv, cwd, network in steps]


def env_text(plan):
    """The variables the build sets, as shown in the confirm dialog."""
    shown = {"CARGO_TARGET_DIR": plan["target_dir"], "RUSTFLAGS": plan["flags"]["rustflags"],
             "CARGO_PROFILE_RELEASE_LTO": plan["flags"]["lto"],
             "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": str(plan["flags"]["codegen_units"]), "RUSTUP_AUTO_INSTALL": "0"}
    if plan.get("dxc"):
        shown["DXC"] = plan["dxc"]
    if plan.get("build_id_env"):
        shown[plan["build_id_env"]] = "%s-<yyyyMMddHHmmss>" % plan["commit"][:12]
    return shown


def notice(repo, runtime=None):
    """What the user reads before he agrees to a build of this repository. runtime: what runtimes.further_words says of
    the Direct3D 12 runtime that rbench may download for it."""
    host = github.host_of(repo)
    return ("Building runs this project's own build scripts on this PC with your rights; build only projects you "
            "trust.%s git downloads from %s, rustup from static.rust-lang.org and cargo from crates.io.%s"
            % (" rbench does not check who is behind %s." % host if host else "", github.site_name(repo),
               " " + runtime if runtime else ""))


def plan(cfg, repo, ref=None, env=None, run_vswhere=True, cancel=None):
    """What a source build of repo at ref would do, before anything is downloaded (POST /api/runners/source/plan):
    {schema, repo, ref, ref_kind, commit, package, bin, build_id_env, toolchain, toolchain_installed, crates, flags,
    flags_hash, key, runner, runner_exists, source_dir, target_dir, log_dir, clone_url, commands, env, needs,
    preflight, ready, warnings, already, notice, runtime: what the notice says of a further Direct3D 12 runtime, or
    None, made_epoch: the time at which the ref was read}."""
    repo, made = github.parse_repo(repo), time.time()
    github.site(repo).meet()
    github.site(repo).refuse_moved(repo)
    ref_name, ref_kind, commit = resolve_ref(repo, ref)
    warnings = []
    files = {}
    try:
        files = remote_files(repo, commit, cancel)
        found = analyse_sources(files)
    except github.GitHubError as error:
        found = {"package": None, "bin": None, "build_rs": None, "build_id_env": None, "toolchain": None,
                 "crates": None, "problems": []}
        warnings.append("the repository's files could not be read before the download (%s): the package is found "
                        "after the clone" % error)
    except fetch.FetchError as error:
        found = {"package": None, "bin": None, "build_rs": None, "build_id_env": None, "toolchain": None,
                 "crates": None, "problems": []}
        warnings.append("the repository's files could not be read before the download (%s): the package is found "
                        "after the clone" % error)
    if found["problems"]:
        raise library.Refused(source_refusal(files, found["problems"], repo, ref_name))
    if found["build_rs"] and not found["build_id_env"]:
        warnings.append("its build script sets no build id: results name the build by its commit only")
    checks = preflight(cfg, found["toolchain"], env, run_vswhere)
    runner_id = runner_for_repo(cfg, repo)
    folder = os.path.join(library.runners_root(cfg), runner_id)
    refusal = runtime_refusal(files, found["build_rs"], os.path.join(folder, "target"), repo, ref_name)
    if refusal:
        raise library.Refused(refusal)
    asked = sdk_asked(files, found["build_rs"]) if found["build_rs"] else None
    runtime = runtimes.further_words(cfg, asked and asked[0], sure=bool(
        runtime_missing(files, found["build_rs"], os.path.join(folder, "target"))))
    source = os.path.join(folder, "source")
    fhash = flags_hash(FLAGS, found["toolchain"], found["package"])
    key = "src-%s-%s" % (commit[:12], fhash)
    result = {
        "schema": PLAN_SCHEMA, "repo": repo, "ref": ref_name, "ref_kind": ref_kind, "commit": commit,
        "package": found["package"], "bin": found["bin"], "build_rs": found["build_rs"],
        "build_id_env": found["build_id_env"], "toolchain": found["toolchain"],
        "toolchain_installed": checks["toolchain_installed"], "crates": found["crates"], "flags": dict(FLAGS),
        "flags_hash": fhash, "key": key, "runner": runner_id,
        "runner_exists": os.path.isfile(os.path.join(folder, "runner.json")),
        "source_dir": source, "target_dir": os.path.join(folder, "target"), "log_dir": os.path.join(folder, "logs"),
        "clone_url": github.site(repo).clone_url(repo),
        "checkout_exists": os.path.isdir(os.path.join(source, ".git")), "tools": checks["tools"],
        "dxc": checks["tools"].get("dxc"), "needs": checks["needs"], "preflight": checks["items"],
        "ready": checks["ok"], "warnings": warnings, "made_epoch": made,
        "already": os.path.isdir(os.path.join(folder, "builds", key)),
        "notice": notice(repo, runtime), "runtime": runtime,
    }
    result["commands"] = commands(result)
    result["env"] = env_text(result)
    return result


# ---------------------------------------------------------------- running a command in a Job object

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
_kernel32.TerminateJobObject.restype = wt.BOOL
_ntdll = ctypes.WinDLL("ntdll")
_ntdll.NtResumeProcess.argtypes = [wt.HANDLE]
_ntdll.NtResumeProcess.restype = ctypes.c_long


def run_command(argv, cwd, env, on_line, cancel=None, poll_s=0.1):
    """Run argv in a Job object that ends the whole tree when cancelled or when this process dies; on_line(text)
    gets each line of its output (stdout and stderr merged). Returns the exit code; fetch.Cancelled when cancel was
    set (the tree is ended first)."""
    fetch.check_cancel(cancel)
    job = winutil.kill_on_close_job()
    if job is None:
        raise SourceBuildError("Windows refused a job object for the build, so it could not be stopped safely")
    try:
        try:
            process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT,
                                       creationflags=CREATE_SUSPENDED | winutil.CREATE_NO_WINDOW)
        except OSError as error:
            raise SourceBuildError("%s could not be started: %s" % (os.path.basename(argv[0]),
                                                                     error.strerror or error), kind="not-started")
        assigned = winutil.assign_to_job(job, process._handle)
        _ntdll.NtResumeProcess(wt.HANDLE(int(process._handle)))
        if not assigned:
            process.kill()
            process.wait()
            raise SourceBuildError("the build could not be put into a job object, so it was stopped")

        def reader():
            for raw in iter(process.stdout.readline, b""):
                on_line(raw.decode("utf-8", "replace").rstrip("\r\n"))
            process.stdout.close()

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        while True:
            try:
                code = process.wait(poll_s)
                break
            except subprocess.TimeoutExpired:
                if fetch.is_cancelled(cancel):
                    _kernel32.TerminateJobObject(job, 1)
                    try:
                        process.wait(10)
                    except subprocess.TimeoutExpired:
                        pass
                    thread.join(5)
                    raise fetch.Cancelled("cancelled")
        thread.join(30)
        return code
    finally:
        winutil.close_handle(job)


# ---------------------------------------------------------------- failures in plain words

def _channel(context):
    return (context or {}).get("toolchain") or "<channel>"


FAILURES = (
    ("disk-full", re.compile(r"(?i)os error 112\b|not enough space on the disk|no space left on device"),
     "The disk is full. Free at least 5 GB on the drive of the library folder, then build again."),
    ("blocked", re.compile(r"(?i)os error (5|32|225)\b|access is denied|being used by another process|"
                           r"contains a virus|potentially unwanted software"),
     "A file was blocked while building (access denied, in use or removed), most likely by antivirus software. "
     "Let the antivirus allow the library folder, or wait for its scan to finish, then build again."),
    ("msvc", re.compile(r"(?i)linker `link\.exe` not found|link\.exe.{0,40}not found|msvc targets depend on the msvc "
                        r"linker"),
     "The Microsoft C++ build tools are missing (link.exe was not found). Install the Visual Studio 2022 Build Tools "
     "with the C++ workload (winget install Microsoft.VisualStudio.2022.BuildTools), then build again."),
    ("locked", re.compile(r"(?i)needs to be updated but --locked was passed|cannot update the lock file .* because "
                          r"--locked was passed|--locked was passed to prevent this"),
     "The project's Cargo.lock does not match its Cargo.toml at this commit, so the build was refused (--locked keeps "
     "the dependencies exactly as published). Choose another tag or commit, or ask the project's authors."),
    ("toolchain", re.compile(r"(?i)toolchain '[^']+' is not installed|toolchain .{1,60} is not installed|"
                             r"rustup could not choose a version|no default toolchain is configured"),
     "The Rust toolchain {channel} is not installed. Install it with: rustup toolchain install {channel} --profile "
     "minimal --target x86_64-pc-windows-msvc, then build again."),
    ("dxc", re.compile(r"(?i)dxc(\.exe)? (could not be found|was not found|not found)|could not find dxc|"
                       r"failed to (run|spawn|execute|start) [^\n]{0,80}dxc"),
     "The DirectX shader compiler (dxc.exe) was not found. Install the Windows SDK (part of the Visual Studio "
     "Build Tools), or set DXC to the path of dxc.exe, then build again."),
    ("shader", re.compile(r"(?i)panicked at [^\n]*build\.rs[^\n]*\n?[^\n]*shader|shader [^\n]{0,60}failed to compile|"
                          r"failed to compile shader"),
     "A shader of the project did not compile at this commit, so its build script stopped. This is a problem in the "
     "project or in the Windows SDK's dxc.exe; choose another tag or commit, or update the Windows SDK."),
    ("repo-missing", re.compile(r"(?i)repository not found|repository '[^']*' not found|authentication failed|"
                                r"could not read username"),
     "{site} says the repository does not exist or is private, so its source could not be downloaded."),
    ("commit-missing", re.compile(r"(?i)reference is not a tree|did not match any file\(s\) known to git|"
                                  r"not our ref|unable to read tree|couldn't find remote ref|bad object|"
                                  r"could not parse object"),
     "The commit {commit} is no longer in the repository (deleted or force-pushed). Plan the build again."),
    ("sent-on", re.compile(r"(?i)returned error: 30[1278]"),
     "{site} sends git to another address, and rbench does not let git follow. If the project has a new address, build "
     "it from there."),
    ("too-many", re.compile(r"(?i)returned error: 429"),
     "{site} sends git nothing for now (429): it was asked too often. Try again later."),
    ("network", re.compile(r"(?i)could not resolve host|couldn't resolve host|failed to download|spurious network "
                           r"error|failed to get .{1,80} as a dependency|operation timed out|timed out|"
                           r"connection (refused|reset)|ssl connect error|unable to access 'http"),
     "The network failed while downloading {what}. Check the internet connection, then build again."),
    ("compile", re.compile(r"error\[E\d{4}\]|error: could not compile"),
     "The project's code does not compile at this commit ({first}). This is a problem in the project, not on this "
     "PC; choose another tag or commit. The last 50 lines of the log are below."),
)
WHAT = {"clone": "the source", "fetch": "the source", "checkout": "the source", "toolchain": "the Rust toolchain",
        "fetch-crates": "the crates (cargo fetch)", "build": "the crates"}


def explain_failure(step, output, code, context=None):
    """(kind, plain sentence) for a failed command: step is the plan step (clone, checkout, toolchain,
    fetch-crates, build, ...), output its text, code its exit code."""
    text = output if isinstance(output, str) else "\n".join(output)
    for kind, pattern, message in FAILURES:
        if pattern.search(text):
            first = ""
            if kind == "compile":
                match = re.search(r"^(error(\[E\d{4}\])?:[^\n]*)", text, re.M)
                first = match.group(1).strip() if match else "error"
            return kind, message.format(channel=_channel(context), site=github.site_name((context or {}).get("repo")),
                                        commit=(context or {}).get("commit", "?")[:12],
                                        what=WHAT.get(step, "files"), first=first)
    return "failed", ("%s failed (exit code %s). The log has the details."
                      % ({"clone": "Downloading the source", "fetch": "Updating the source",
                          "checkout": "Checking out the commit", "verify": "Checking the commit",
                          "toolchain": "Installing the Rust toolchain", "fetch-crates": "Downloading the crates",
                          "build": "The build"}.get(step, step), code))


# ---------------------------------------------------------------- the build

class _Log:
    def __init__(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        self.handle = open(path, "a", encoding="utf-8", newline="\n")
        self.tail = []
        self.lock = threading.Lock()

    def write(self, line):
        with self.lock:
            self.handle.write(line + "\n")
            self.handle.flush()
            self.tail.append(line)
            if len(self.tail) > 4 * LOG_TAIL_LINES:
                del self.tail[:-2 * LOG_TAIL_LINES]

    def close(self):
        with self.lock:
            self.handle.close()


def _register(runner_id, repo):
    with _lock:
        if runner_id in _running:
            raise library.Busy("a source build of %s is already running, or what one left is being removed" % runner_id)
        _running[runner_id] = repo


def _unregister(runner_id):
    with _lock:
        _running.pop(runner_id, None)


def _payload_dirs(plan, exe_path):
    source, target = plan["source_dir"], plan["target_dir"]
    shader = None
    for candidate in (os.path.join(source, "target", library.SHADER_REPLACE),
                      os.path.join(os.path.dirname(exe_path), library.SHADER_REPLACE),
                      os.path.join(target, library.SHADER_REPLACE)):
        if os.path.isdir(candidate) and library.has_files(candidate):
            shader = candidate
            break
    lists = os.path.join(source, library.PIPELINE_LISTS)
    return shader, lists if os.path.isdir(lists) else None


def _plan_text(plan, name, pattern):
    """A plan's text field: None, or a string that matches pattern (else LibraryError)."""
    value = plan.get(name)
    if value is None:
        return None
    if not isinstance(value, str) or not pattern.match(value):
        raise library.LibraryError("the plan's %s %r is not one rbench makes: make a new plan" % (name, value))
    return value


def checked_plan(plan):
    """The part of a plan (from the page, POST /api/runners) that build() may use, checked; everything that reaches
    a command line or the environment is rbench's own (design 4.1: the commands shown are the commands run). The
    repository must parse as one on GitHub or on another public host, and the commit must be a full one; the clone
    address, always https, is made here from the repository by its site's client, the flags are FLAGS, the runner is
    the repository's (runner_for_repo at build time); the package, program, toolchain and build-id variable must look
    like what analyse_sources reads (they are read again from the checkout before cargo runs); a plan's clone_url,
    flags, runner, folders and tools are never used. LibraryError when a field is not one plan() makes."""
    repo = github.parse_repo(plan.get("repo"))
    commit = str(plan.get("commit") or "").lower()
    if not FULL_SHA.match(commit):
        raise library.LibraryError("the plan names no full commit")
    ref_kind = plan.get("ref_kind")
    if ref_kind not in (None, "tag", "branch", "commit"):
        raise library.LibraryError("the plan's ref kind %r is not one rbench makes: make a new plan" % (ref_kind,))
    ref = _plan_text(plan, "ref", PLAN_REF) or commit
    if ref_kind == "commit" and not commit.startswith(ref.lower()):
        raise library.LibraryError("the plan's ref %s is not its commit %s: make a new plan" % (ref, commit))
    crates = plan.get("crates")
    if crates is not None and (not isinstance(crates, int) or isinstance(crates, bool) or crates < 0):
        raise library.LibraryError("the plan's crate count %r is not a number: make a new plan" % (crates,))
    warnings = plan.get("warnings") or []
    if not isinstance(warnings, list) or not all(isinstance(text, str) for text in warnings):
        raise library.LibraryError("the plan's warnings are not a list of sentences: make a new plan")
    return {"schema": PLAN_SCHEMA, "repo": repo, "ref": ref, "ref_kind": ref_kind, "commit": commit,
            "package": _plan_text(plan, "package", PLAN_NAME), "bin": _plan_text(plan, "bin", PLAN_NAME),
            "toolchain": _plan_text(plan, "toolchain", PLAN_TOOLCHAIN),
            "build_id_env": _plan_text(plan, "build_id_env", PLAN_BUILD_ID_ENV), "crates": crates,
            "warnings": [text[:MAX_WARNING] for text in warnings[:MAX_WARNINGS]], "flags": dict(FLAGS),
            "clone_url": github.site(repo).clone_url(repo)}


def build(cfg, plan, progress=None, cancel=None, execute=None, env=None, run_vswhere=True, runtime=False):
    """Run a plan (from plan(), confirmed by the user) and add the result as build src-<commit12>-<flags6> of the
    repository's runner. execute(argv, cwd, env, on_line, cancel) -> exit code runs one command (run_command, a
    Job object, by default; tests replay recorded outputs). A failure raises SourceBuildError with a plain sentence,
    the kept log and its last lines; Cancel raises fetch.Cancelled. Nothing enters builds\\ unless everything
    passed. runtime: the user has read the notice's words on a further Direct3D 12 runtime (library.add_picked)."""
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise library.LibraryError("not a source build plan (make one with plan_source first)")
    execute = execute or run_command
    work = checked_plan(plan)
    repo, commit = work["repo"], work["commit"]
    library.refuse_while_running(cfg, "Building a runner")
    checks = preflight(cfg, work["toolchain"], env, run_vswhere)
    if not checks["ok"]:
        missing = [need for need in checks["needs"] if need["blocking"]]
        raise NotReady("tools are missing for a source build: %s" % "; ".join(
            "%s (winget install %s)" % (need["detail"], need["winget"]) if need["winget"] else need["detail"]
            for need in missing), missing)
    runner_id = library.check_runner_id(runner_for_repo(cfg, repo))
    folder = library.runner_dir(cfg, runner_id)
    work.update(runner=runner_id, source_dir=os.path.join(folder, "source"), target_dir=os.path.join(folder, "target"),
                tools=checks["tools"], dxc=checks["tools"].get("dxc"), toolchain_installed=checks["toolchain_installed"],
                msvc_version=checks["msvc_version"], sdk_version=checks["sdk_version"])
    key = "src-%s-%s" % (commit[:12], flags_hash(FLAGS, work.get("toolchain"), work.get("package")))
    if os.path.isdir(os.path.join(folder, "builds", key)) and work.get("package"):
        build_record = library.get_build(cfg, runner_id, key)
        return {"runner": runner_id, "build": key, "added": False, "label": build_record.get("label"),
                "warnings": [], "log": None, "seconds": 0.0}
    with library.activity("building %s" % repo):
        _register(runner_id, repo)
        try:
            return _build(cfg, work, runner_id, folder, progress, cancel, execute, env, runtime)
        finally:
            _unregister(runner_id)


def _build(cfg, work, runner_id, folder, progress, cancel, execute, base_env, runtime):
    started = time.monotonic()
    os.makedirs(folder, exist_ok=True)
    if not os.path.isfile(os.path.join(folder, "runner.json")):
        library.write_json(os.path.join(folder, "pending.json"), {"repo": work["repo"], "utc": winutil.utc_iso()})
    lock_path = _lock_file(cfg, runner_id)
    library.write_json(lock_path, {"pid": os.getpid(), "repo": work["repo"], "commit": work["commit"],
                                   "started_utc": winutil.utc_iso()})
    log = _Log(os.path.join(folder, "logs", "build-%s.log" % winutil.utc_stamp()))
    stage = None
    counter = {"compiled": 0}
    work["build_id"] = "%s-%s" % (work["commit"][:12], time.strftime("%Y%m%d%H%M%S", time.gmtime()))
    try:
        log.write("rbench source build of %s at %s (%s)" % (work["repo"], work["ref"], work["commit"]))
        work["checkout_exists"] = os.path.isdir(os.path.join(work["source_dir"], ".git"))

        def run(step):
            argv, cwd = step["argv"], step["cwd"]
            env = build_env(cfg, work, base_env)
            log.write("> %s" % subprocess.list2cmdline(argv))
            _report(progress, line="> %s" % subprocess.list2cmdline(argv))
            lines = []

            def on_line(text):
                lines.append(text)
                log.write(text)
                compiled = None
                if step["step"] == "build" and COMPILING.match(text):
                    counter["compiled"] += 1
                    compiled = counter["compiled"]
                _report(progress, line=text, compiled=compiled, total=work.get("crates") if compiled else None)

            try:
                code = execute(argv, cwd, env, on_line, cancel)
            except fetch.Cancelled:
                log.write("cancelled by the user")
                raise
            except SourceBuildError as error:
                log.write(str(error))
                raise SourceBuildError(str(error), kind=error.kind, log=log.path, tail=log.tail[-LOG_TAIL_LINES:],
                                       step=step["step"])
            fetch.check_cancel(cancel)
            if code != 0:
                kind, message = explain_failure(step["step"], lines, code, work)
                log.write("failed: %s" % message)
                raise SourceBuildError(message, kind=kind, log=log.path, tail=log.tail[-LOG_TAIL_LINES:],
                                       step=step["step"])
            return lines

        def fetched(take, wanted):
            """take: library.further_runtime or library.take_runtime, for what is wanted. The box gets its lines and not
            its bytes, because the box's bar counts the crates."""
            def lines_of(line=None, **_bytes):
                if line:
                    log.write(line)
                    _report(progress, line=line)

            try:
                return take(cfg, wanted, None if runtime else {"kind": "rebuild", "ref": work["ref"]}, lines_of, cancel)
            except fetch.Cancelled:
                log.write("cancelled by the user")
                raise
            except library.LibraryError as error:
                log.write("failed: %s" % error)
                raise

        for step in commands(work):
            if step["step"] in ("fetch-crates", "build", "toolchain"):
                continue
            output = run(step)
            if step["step"] == "verify":
                head = next((line.strip().lower() for line in output if FULL_SHA.match(line.strip().lower())), None)
                if head != work["commit"]:
                    message = "The checkout is at %s instead of %s; nothing was built." % (head, work["commit"])
                    log.write("failed: %s" % message)
                    raise SourceBuildError(message, kind="commit-mismatch", log=log.path,
                                           tail=log.tail[-LOG_TAIL_LINES:], step="verify")
        left = left_in_lfs(work["source_dir"]) if github.host_of(work["repo"]) else None
        if left:
            message = ("This project keeps files in Git LFS, a separate store for large files (%s is one), and rbench "
                       "does not fetch those from %s. %s" % (left, github.site_name(work["repo"]), INSTEAD))
            log.write("failed: %s" % message)
            raise SourceBuildError(message, kind="lfs", log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        files = local_files(work["source_dir"])
        found = analyse_sources(files)
        if found["problems"]:
            message = source_refusal(files, found["problems"], work["repo"], work["ref"])
            log.write("failed: %s" % message)
            raise SourceBuildError(message, kind="not-a-runner", log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        message = runtime_refusal(files, found["build_rs"], work["target_dir"], work["repo"], work["ref"])
        if message:
            log.write("failed: %s" % message)
            raise SourceBuildError(message, kind="runtime", log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        missing = runtime_missing(files, found["build_rs"], work["target_dir"])
        if missing and missing[0] in runtimes.further():
            fetched(library.further_runtime, missing[0])        # before the build: it may fail, or need the user's yes
        warnings = list(work.get("warnings") or [])
        for name in ("package", "bin", "build_id_env", "toolchain"):
            if work.get(name) and found[name] != work[name]:
                warnings.append("the checkout names %s %s, the plan %s; the checkout is used"
                                % (name, found[name], work[name]))
            work[name] = found[name]
        work["crates"] = found["crates"]
        work["toolchain_installed"] = toolchain_installed(work["toolchain"], _environ(base_env))
        key = "src-%s-%s" % (work["commit"][:12], flags_hash(FLAGS, work["toolchain"], work["package"]))
        for step in commands(work):
            if step["step"] in ("toolchain", "fetch-crates", "build"):
                run(step)
        exe_path = os.path.join(work["target_dir"], TARGET, "release", "%s.exe" % work["bin"])
        if not os.path.isfile(exe_path):
            message = inspect_exe.with_details(
                "The build ran to its end, but rbench did not find the program it should have made. " + INSTEAD,
                "cargo finished, but %s.exe is not where it should be (%s)." % (work["bin"], exe_path))
            log.write("failed: %s" % message)
            raise SourceBuildError(message, kind="no-program", log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        detection = inspect_exe.inspect(exe_path)
        if not detection["ok"]:
            log.write("failed: %s" % detection["reason"])
            raise SourceBuildError(inspect_exe.refusal_text([detection], "the program built is %s"
                                                            % detection["reason"], one=True), kind="not-a-runner",
                                   log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        if work.get("build_id_env"):
            values = [text.split(":", 1)[1] for text in detection.get("build_ids") or []]
            if work["build_id"] not in values:
                message = ("The program built does not carry the build id that was set (%s); it is not the result "
                           "of this build." % work["build_id"])
                log.write("failed: %s" % message)
                raise SourceBuildError(message, kind="build-id", log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        shader, lists = _payload_dirs(work, exe_path)
        payload_plan = library.plan_payload(exe_path, detection, shader_dir=shader, pipeline_dir=lists)
        if payload_plan["problems"]:
            message = "The program built cannot be used: %s." % "; ".join(payload_plan["problems"])
            log.write("failed: %s" % message)
            raise SourceBuildError(message, kind="payload", log=log.path, tail=log.tail[-LOG_TAIL_LINES:])
        brought = fetched(library.take_runtime, payload_plan)
        fetch.check_cancel(cancel)
        stage = library.new_staging(cfg)
        payload = os.path.join(stage, "payload")
        library.copy_payload(payload_plan["items"], payload, cancel)
        tree, shaders = library.payload_record(payload, detection["exe_name"])
        seconds = round(time.monotonic() - started, 1)
        source = {"kind": "source", "repo": work["repo"], "ref": work["ref"], "ref_kind": work.get("ref_kind"),
                  "commit": work["commit"], "toolchain": work["toolchain"], "package": work["package"],
                  "bin": work["bin"], "target": TARGET, "flags": dict(FLAGS),
                  "flags_hash": key.rsplit("-", 1)[1], "build_id_env": work.get("build_id_env"),
                  "build_id": work["build_id"] if work.get("build_id_env") else None, "msvc": work.get("msvc_version"),
                  "windows_sdk": work.get("sdk_version"), "duration_s": seconds, "compiled": counter["compiled"],
                  "log": "logs/%s" % os.path.basename(log.path)}
        exe = library.exe_record(detection, detection["exe_name"])
        warnings += inspect_exe.named_warnings(detection) + payload_plan["warnings"]
        record = {"schema": library.BUILD_SCHEMA, "runner": None, "key": key, "label": library.build_label(source, exe),
                  "profile": detection["profile"], "source": source, "exe": exe, "payload": tree,
                  "payload_tree_sha256": tree["tree_sha256"], "shader_replace": shaders,
                  "runtimes": brought, "warnings": warnings, "added_utc": library._now()}
        runner_source = {"kind": "github-source", "repo": work["repo"], "ref": work["ref"]}
        fetch.check_cancel(cancel)
        existing = os.path.isfile(os.path.join(folder, "runner.json"))
        result = library.commit_build(cfg, runner_id if existing else None, runner_id, payload, record,
                                      runner_source, detection, display_name=library.name_for(cfg, work["repo"]),
                                      new_id=None if existing else runner_id)
        try:
            os.remove(os.path.join(folder, "pending.json"))
        except OSError:
            pass
        log.write("added build %s (%s) in %.0f s" % (result["build"], result.get("label"), seconds))
        result.update(warnings=warnings, log=log.path, seconds=seconds)
        return result
    finally:
        if stage:
            library.remove_staging(cfg, stage)
        log.close()
        try:
            os.remove(lock_path)
        except OSError:
            pass


def _report(progress, **fields):
    if progress is not None:
        progress(**{key: value for key, value in fields.items() if value is not None})
