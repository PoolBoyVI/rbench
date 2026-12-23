# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Assemble rbench's install image (design 2.5, 8.1): what the installer puts into C:\Program Files\rbench.

Release build (CI, from verified pinned inputs only):

    python -I tools/build_dist.py --out dist\rbench --fetched build\fetched --launchers build\launcher
                                  --proxy build\proxy\xinput1_4.dll

Test build of a project that is not published yet (the same verified pinned inputs as a release; the image says
that it is no release, names no release page and its update check has nothing to ask):

    python -I tools/build_dist.py --unpublished --out <folder> --fetched <fetched> --launchers <folder>
                                  --proxy <dll>

Local build (a developer's check; inputs from this PC, each checked as far as a pin exists, bundled.json marked
"release": false):

    python -I tools/build_dist.py --local --out <folder> --launchers <folder> --proxy <dll>
                                  --python-home <CPython home> --presentmon <exe> --hook-pack <zip or folder>
                                  --webview2-loader <dll> --webview2-licence <file> [--bootstrapper <exe>]

The image:

    rbench.exe  rbench-cli.exe  rbench-capture.exe  WebView2Loader.dll       launchers (launcher\build.cmd)
    runtime\    python3XY.dll, python3XY.zip (the standard library without tests, tkinter, IDLE, ensurepip),
                *.pyd and their DLLs, vcruntime140*.dll, python.exe (the Python for child processes), python3XY._pth
    app\rbench\ the package (web\ included), app\routes\, app\presets\, app\bundled.json (the run-time pins)
    hookpack\   the hook pack, as its release zip holds it (hook-pack.json lists and hashes every file)
    proxy\xinput1_4.dll                rbench's proxy (proxy\build.cmd, /Brepro)
    tools\PresentMon-2.6.1-x64.exe     sha256 and signer checked
    LICENSE  NOTICE.md  LICENSES\  SOURCE.txt  install-manifest.json (sha256 of every other file)

Beside it, <out>-setup\ (or --setup-out) holds what only the installer carries: MicrosoftEdgeWebview2Setup.exe (the
pinned WebView2 bootstrapper) and build-info.json for installer\rbench.iss.

Every file of the image belongs to one bundled part of PARTS, and every part needs its licence text: build_dist
fails when a file belongs to no part, when a part's licence text is missing or still pending (the bootstrapper's
terms included), and in a release build when NOTICE.md does not name a part (a local build warns). LICENSES\ is
written anew from the parts actually bundled, with LICENSES\README.txt naming each part, its version, licence and
source.

An existing --out folder is replaced only when an earlier build_dist made it (its install-manifest.json); any
other non-empty folder is refused. Exit code 0 on success, 1 on a failed check, 2 on a wrong command line.
Standard library only.
"""
import argparse
import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rbench import __version__, fetch, pins, unpack  # noqa: E402

INSTALL_SCHEMA = "rbench-install-1"
BUILD_INFO_SCHEMA = "rbench-build-info-1"
LAUNCHERS = ("rbench.exe", "rbench-cli.exe", "rbench-capture.exe")
PRESENTMON_NAME = "PresentMon-2.6.1-x64.exe"
LOADER_NAME = "WebView2Loader.dll"
LOADER_IN_PACKAGE = "runtimes/win-x64/native/WebView2Loader.dll"
BOOTSTRAPPER_NAME = "MicrosoftEdgeWebview2Setup.exe"
BOOTSTRAPPER_TERMS = os.path.join("installer", "licenses", "WebView2-distribution.txt")
PENDING_MARK = re.compile(r"^PENDING\b", re.M)
HOOK_MANIFEST = "hook-pack.json"
# The standard library parts an installed rbench never uses (design 8.1): tests, Tk, IDLE, pip's bootstrap, ...
STDLIB_SKIP = ("test", "tkinter", "idlelib", "turtledemo", "ensurepip", "lib2to3", "venv", "site-packages",
               "__pycache__")
STDLIB_SKIP_MODULES = ("turtle.py", "turtle.pyc")
RUNTIME_SKIP_FILES = ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "pyshellext.dll", "py.exe", "pyw.exe")
RUNTIME_SKIP_PREFIXES = ("_test", "xxlimited", "_ctypes_test")
RUNTIME_TOP_FILES = ("python.exe", "pythonw.exe", "python3.dll", "vcruntime140.dll", "vcruntime140_1.dll",
                     "LICENSE.txt")
APP_PACKAGE_SUFFIXES = (".py", ".json")
APP_DATA = (("routes", (".json", ".txt")), ("presets", (".json",)))

# The bundled parts: which files of the image belong to each, its licence texts (LICENSES\<name> from a source),
# and the words NOTICE.md must contain for it. The first part whose pattern matches a file owns it.
PARTS = (
    {"id": "route", "name": "VIrage route data (routes\\)", "files": ("app/routes/*",),
     "licences": (("VIrage-MIT.txt", "repo:LICENSES/VIrage-MIT.txt"),), "notice": ("VIrage",),
     "licence": "MIT", "source": "https://github.com/VIrage-bench/VIrage"},
    {"id": "python", "name": "CPython (embeddable runtime)", "files": ("runtime/*",),
     "licences": (("CPython-LICENSE.txt", "dist:runtime/LICENSE.txt"),), "notice": ("Python",),
     "licence": "PSF-2.0 and the licences of the libraries it bundles", "pin": "python_embed"},
    {"id": "webview2_loader", "name": "WebView2 loader (WebView2Loader.dll)", "files": (LOADER_NAME,),
     "licences": (("WebView2-SDK-LICENSE.txt", "input:webview2_licence"),), "notice": ("WebView2",),
     "licence": "Microsoft WebView2 SDK licence (BSD-3-Clause style)", "pin": "webview2_nuget"},
    {"id": "presentmon", "name": "PresentMon", "files": ("tools/" + PRESENTMON_NAME,),
     "licences": (("PresentMon-MIT.txt", "repo:LICENSES/PresentMon-MIT.txt"),), "notice": ("PresentMon",),
     "licence": "MIT", "pin": "presentmon"},
    {"id": "hook_pack", "name": "Hook pack (ScriptHook VI core, natives table, VIrage flight plugin)",
     "files": ("hookpack/*",), "licences": (("hook-pack", "dist:hookpack/LICENSES"),
                                            ("hook-pack/NOTICE.md", "dist:hookpack/NOTICE.md")),
     "notice": ("ScriptHook VI", "MinHook", "Dear ImGui", "Zydis", "Zycore"),
     "licence": "GPL-3.0-or-later, BSD-2-Clause, MIT, CC BY 4.0", "pin": "hook_pack"},
    {"id": "rbench", "name": "rbench", "files": LAUNCHERS + ("app/*", "proxy/*", "LICENSE", "NOTICE.md",
                                                             "SOURCE.txt", "LICENSES/*", "install-manifest.json"),
     "licences": (), "notice": (), "licence": "GPL-3.0-or-later (LICENSE)"},
)
# The part only the installer carries (not installed): the WebView2 Evergreen bootstrapper.
BOOTSTRAPPER_PART = {"id": "webview2_bootstrapper", "name": "WebView2 Evergreen bootstrapper (inside the installer, "
                     "run only when the WebView2 Runtime is missing)", "licences": (
                         ("WebView2-distribution.txt", "input:bootstrapper_terms"),),
                     "notice": ("WebView2", "bootstrapper"), "licence": "Microsoft WebView2 distribution terms",
                     "pin": "webview2_bootstrapper"}


class BuildError(Exception):
    """A check failed; str() names the part or file and why."""


# ---------------------------------------------------------------- small helpers

def sha256_of(path):
    return fetch.sha256_file(path)


def file_record(path):
    return {"sha256": sha256_of(path), "bytes": os.path.getsize(path)}


def copy_file(source, target):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copyfile(source, target)
    return target


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
        handle.write("\n")


def relative_files(root):
    """Every file below root as a relative path with /, sorted."""
    found = []
    for folder, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            found.append(os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/"))
    return found


def check_signer(path, want, what):
    if not want:
        return None
    found = fetch.signer_of(path)
    if found["status"] != "valid" or (found["signer"] or "") != want:
        raise BuildError("%s: Authenticode %s, signer %r; the pin names %r" % (what, found["status"],
                                                                               found["signer"], want))
    return found["signer"]


def check_file(path, sha256, size, what):
    if not os.path.isfile(path):
        raise BuildError("%s: %s does not exist" % (what, path))
    record = file_record(path)
    if size is not None and record["bytes"] != size:
        raise BuildError("%s: %d bytes, the pin says %d" % (what, record["bytes"], size))
    if sha256 is not None and record["sha256"] != sha256.lower():
        raise BuildError("%s: sha256 %s, the pin says %s" % (what, record["sha256"], sha256.lower()))
    return record


def prepare_out(out):
    """Empty `out` for a new image: refused when it holds files an earlier build_dist did not write."""
    if os.path.lexists(out):
        if not os.path.isdir(out):
            raise BuildError("%s exists and is not a folder" % out)
        if os.listdir(out):
            marker = os.path.join(out, "install-manifest.json")
            try:
                with open(marker, encoding="utf-8") as handle:
                    made_here = json.load(handle).get("schema") == INSTALL_SCHEMA
            except (OSError, ValueError, AttributeError):
                made_here = False
            if not made_here:
                raise BuildError("%s is not empty and was not made by build_dist (no install-manifest.json): "
                                 "choose an empty or new folder" % out)
            shutil.rmtree(out)
    os.makedirs(out, exist_ok=True)


# ---------------------------------------------------------------- the runtime

def python_tag_of(folder):
    """("python314", "3.14") from the python3XY.dll in a runtime or CPython home folder."""
    for name in sorted(os.listdir(folder)):
        match = re.match(r"^python(3)(\d{1,2})\.dll$", name, re.I)
        if match:
            return "python%s%s" % match.groups(), "%s.%s" % match.groups()
    raise BuildError("%s holds no python3XY.dll" % folder)


def _stdlib_member_skipped(name):
    parts = name.replace("\\", "/").split("/")
    if parts[0] in STDLIB_SKIP or any(part == "__pycache__" for part in parts[:-1]):
        return True
    return len(parts) == 1 and parts[0] in STDLIB_SKIP_MODULES


def trim_stdlib_zip(source, target):
    """Copy a stdlib zip without the skipped packages (same entries, same order, same compression)."""
    kept = 0
    with zipfile.ZipFile(source) as reader, zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as writer:
        for info in reader.infolist():
            if _stdlib_member_skipped(info.filename):
                continue
            writer.writestr(info, reader.read(info), compress_type=info.compress_type)
            kept += 1
    return kept


def build_stdlib_zip(lib, target):
    """The standard library of a CPython home as a zip of compiled modules (the build's Python compiles them, so it
    must be the home's version)."""
    count = 0
    with zipfile.PyZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, optimize=0) as archive:
        for name in sorted(os.listdir(lib)):
            path = os.path.join(lib, name)
            if os.path.isdir(path):
                if name in STDLIB_SKIP or not os.path.isfile(os.path.join(path, "__init__.py")):
                    continue
                archive.writepy(path, filterfunc=lambda found: not any(
                    part in STDLIB_SKIP for part in os.path.relpath(found, lib).split(os.sep)))
                count += 1
            elif name.endswith(".py") and name not in STDLIB_SKIP_MODULES:
                archive.writepy(path)
                count += 1
    return count


def _runtime_file_wanted(name):
    lower = name.lower()
    if lower in RUNTIME_SKIP_FILES or lower.startswith(RUNTIME_SKIP_PREFIXES):
        return False
    return lower.endswith((".pyd", ".dll"))


def write_pth(runtime, tag):
    """python3XY._pth for runtime\\python.exe (the launchers set their own path and ignore it): the standard library
    zip, the runtime folder, the app; no site, no user folders."""
    with open(os.path.join(runtime, tag + "._pth"), "w", encoding="ascii", newline="\r\n") as handle:
        handle.write("%s.zip\n.\n..\\app\n" % tag)


def runtime_from_embeddable(zip_path, runtime):
    """Unpack python.org's embeddable zip, trim its standard library zip, write our ._pth."""
    try:
        unpack.safe_extract(zip_path, runtime)
    except unpack.ArchiveError as error:
        raise BuildError("python_embed: %s" % error) from None
    tag, version = python_tag_of(runtime)
    stdlib = os.path.join(runtime, tag + ".zip")
    if not os.path.isfile(stdlib):
        raise BuildError("python_embed: the package has no %s.zip" % tag)
    trimmed = stdlib + ".trimmed"
    trim_stdlib_zip(stdlib, trimmed)
    os.replace(trimmed, stdlib)
    for name in os.listdir(runtime):
        if name.lower().endswith("._pth") or (os.path.isfile(os.path.join(runtime, name))
                                             and not _keep_embeddable(name)):
            os.remove(os.path.join(runtime, name))
    write_pth(runtime, tag)
    return {"tag": tag, "version": version, "from": "embeddable"}


def _keep_embeddable(name):
    lower = name.lower()
    return lower in {name.lower() for name in RUNTIME_TOP_FILES} or lower.endswith((".zip", ".cat")) \
        or _runtime_file_wanted(lower)


def runtime_from_home(home, runtime):
    """A stand-in for the embeddable package from an installed CPython of the same version as this Python (the
    packaging proof's way): its DLLs, extension modules and a compiled stdlib zip."""
    tag, version = python_tag_of(home)
    if version != "%d.%d" % sys.version_info[:2]:
        raise BuildError("--python-home is CPython %s; run build_dist with that Python (this is %d.%d): the standard "
                         "library zip is compiled by the running Python" % ((version,) + sys.version_info[:2]))
    os.makedirs(runtime, exist_ok=True)
    for name in (tag + ".dll",) + RUNTIME_TOP_FILES:
        source = os.path.join(home, name)
        if os.path.isfile(source):
            copy_file(source, os.path.join(runtime, name))
        elif name in (tag + ".dll", "python.exe", "LICENSE.txt"):
            raise BuildError("--python-home %s has no %s" % (home, name))
    dlls = os.path.join(home, "DLLs")
    for name in sorted(os.listdir(dlls)):
        if _runtime_file_wanted(name):
            copy_file(os.path.join(dlls, name), os.path.join(runtime, name))
    build_stdlib_zip(os.path.join(home, "Lib"), os.path.join(runtime, tag + ".zip"))
    write_pth(runtime, tag)
    return {"tag": tag, "version": "%d.%d.%d" % sys.version_info[:3], "from": "python home (stand-in)"}


# ---------------------------------------------------------------- the app, the hook pack, the rest

def copy_app(app):
    """app\\rbench (the package and its data, web\\ included), app\\routes, app\\presets: no caches, no tests."""
    package = os.path.join(ROOT, "rbench")
    count = 0
    for folder, dirs, names in os.walk(package):
        dirs[:] = sorted(name for name in dirs if name != "__pycache__")
        relative = os.path.relpath(folder, package)
        in_web = relative.split(os.sep)[0] == "web"
        for name in sorted(names):
            if in_web or name.endswith(APP_PACKAGE_SUFFIXES):
                copy_file(os.path.join(folder, name), os.path.join(app, "rbench", relative, name))
                count += 1
    for name, suffixes in APP_DATA:
        source = os.path.join(ROOT, name)
        for item in sorted(os.listdir(source)):
            if item.endswith(suffixes) and os.path.isfile(os.path.join(source, item)):
                copy_file(os.path.join(source, item), os.path.join(app, name, item))
                count += 1
    return count


def install_hook_pack(source, target, pin=None):
    """The hook pack from its release zip (or an unpacked folder), checked against its own hook-pack.json (every
    listed file, nothing unlisted) and, when the pin lists files, against the pin. Returns the manifest."""
    if os.path.isdir(source):
        shutil.copytree(source, target)
    else:
        try:
            unpack.safe_extract(source, target)
        except unpack.ArchiveError as error:
            raise BuildError("hook pack: %s" % error) from None
    try:
        with open(os.path.join(target, HOOK_MANIFEST), encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as error:
        raise BuildError("hook pack: %s cannot be read: %s" % (HOOK_MANIFEST, error)) from None
    if manifest.get("schema") != "rbench-hookpack-1" or not isinstance(manifest.get("files"), dict):
        raise BuildError("hook pack: %s is not an rbench-hookpack-1 record" % HOOK_MANIFEST)
    listed = manifest["files"]
    present = set(relative_files(target)) - {HOOK_MANIFEST}
    unlisted = sorted(present - set(listed))
    if unlisted:
        raise BuildError("hook pack: files hook-pack.json does not list: %s" % ", ".join(unlisted))
    for name, entry in sorted(listed.items()):
        check_file(os.path.join(target, *name.split("/")), entry.get("sha256"), entry.get("bytes"),
                   "hook pack: %s" % name)
    if pin is not None:
        if pin.get("version") is not None and manifest.get("version") != pin["version"]:
            raise BuildError("hook pack: the pack is version %r, the pin %r" % (manifest.get("version"),
                                                                              pin["version"]))
        pinned = pin.get("files")
        if pinned:
            want = {key: (str(value.get("sha256")).lower(), value.get("bytes")) for key, value in pinned.items()}
            have = {key: (str(value.get("sha256")).lower(), value.get("bytes")) for key, value in listed.items()}
            if want != have:
                differing = sorted(name for name in set(want) | set(have) if want.get(name) != have.get(name))
                raise BuildError("hook pack: its files differ from the pinned ones (%s)" % ", ".join(differing[:5]))
    return manifest


def check_launchers(folder, tag):
    found = {}
    for name in LAUNCHERS:
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            raise BuildError("launchers: %s is missing in %s (launcher\\build.cmd <python home> <folder>)"
                             % (name, folder))
        with open(path, "rb") as handle:
            data = handle.read()
        if data[:2] != b"MZ" or (tag + ".dll").encode("ascii") not in data.lower():
            raise BuildError("launchers: %s was not built for %s.dll (the runtime's Python): build it with "
                             "launcher\\build.cmd and a CPython of the runtime's version" % (name, tag))
        found[name] = path
    return found


def licence_source(spec, inputs, out):
    """The path of a licence text from its spec: repo:<path>, dist:<path in the image>, input:<name>."""
    kind, _, value = spec.partition(":")
    if kind == "repo":
        return os.path.join(ROOT, *value.split("/"))
    if kind == "dist":
        return os.path.join(out, *value.split("/"))
    if kind == "input":
        return inputs.get(value)
    raise ValueError(spec)


def _readable_licence(path):
    if not path or not os.path.exists(path):
        return False
    if os.path.isdir(path):
        return any(os.path.getsize(os.path.join(path, name)) > 0 for name in os.listdir(path))
    if os.path.getsize(path) == 0:
        return False
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return not PENDING_MARK.search(handle.read())


def part_of(relative):
    for part in PARTS:
        if any(fnmatch.fnmatchcase(relative, pattern) for pattern in part["files"]):
            return part
    return None


def write_licences(out, inputs, notice_text, bundled, release, warn, extra_parts=()):
    """Assign every file to a part, copy each part's licence texts into LICENSES\\, write LICENSES\\README.txt, and
    check NOTICE.md names each part. BuildError on a file without a part or a part without its licence."""
    files = relative_files(out)
    used = {}
    orphans = []
    for relative in files:
        part = part_of(relative)
        if part is None:
            orphans.append(relative)
        else:
            used.setdefault(part["id"], part)
    if orphans:
        raise BuildError("bundled files no part of build_dist.PARTS names, so they have no licence entry: %s"
                         % ", ".join(orphans[:10]))
    parts = [part for part in PARTS if part["id"] in used] + list(extra_parts)
    licences = os.path.join(out, "LICENSES")
    if os.path.isdir(licences):
        shutil.rmtree(licences)
    os.makedirs(licences)
    lines = ["Licences of the parts this installation of rbench %s bundles. rbench itself: ..\\LICENSE "
             "(GPL-3.0-or-later). Written by tools/build_dist.py from what the build actually bundled." % __version__,
             ""]
    for part in parts:
        copied = []
        for target, spec in part["licences"]:
            source = licence_source(spec, inputs, out)
            if not _readable_licence(source):
                raise BuildError("%s is bundled but has no licence text (%s): %s" % (
                    part["name"], spec, "missing" if not source or not os.path.exists(source)
                    else "still marked PENDING"))
            destination = os.path.join(licences, *target.split("/"))
            if os.path.isdir(source):
                shutil.copytree(source, destination)
                copied += ["%s/%s" % (target, name) for name in sorted(os.listdir(source))]
            else:
                copy_file(source, destination)
                copied.append(target)
        missing_words = [word for word in part["notice"] if word.lower() not in notice_text.lower()]
        if missing_words:
            message = "NOTICE.md does not name the bundled part %s (%s)" % (part["name"], ", ".join(missing_words))
            if release:
                raise BuildError(message)
            warn(message)
        record = bundled.get(part.get("pin") or part["id"]) or {}
        version = record.get("version")
        source_url = record.get("source") or part.get("source")
        lines.append("%s%s" % (part["name"], " %s" % version if version else ""))
        lines.append("    licence: %s" % part["licence"])
        if source_url:
            lines.append("    source: %s" % source_url)
        if copied:
            lines.append("    text: %s" % ", ".join(copied))
        lines.append("")
    with open(os.path.join(licences, "README.txt"), "w", encoding="utf-8", newline="\r\n") as handle:
        handle.write("\n".join(lines))
    return [part["id"] for part in parts]


def write_source_txt(out, data, hook_manifest):
    url = pins.source_url(data)
    lines = ["rbench %s is free software: you can redistribute it and/or modify it under the terms of the GNU "
             "General Public License, version 3 or (at your option) any later version (LICENSE)." % __version__, "",
             "The corresponding source of this build:",
             "  rbench %s: rbench-%s-source.zip, published with this installer on the release page%s" % (
                 __version__, __version__, (" " + url + "/releases/tag/v" + __version__) if url else ""),
             ]
    if hook_manifest:
        number = hook_manifest.get("version")
        source_zip = (hook_manifest.get("source_zip") or {}).get("name") or "hook-pack-%s-source.zip" % number
        lines.append("  hook pack %s: %s, published with the hook-pack release and with this installer" % (
            number, source_zip))
    if not url:
        lines.append("  (This build is a test image of a project that is not published yet: it has no release "
                     "page, and it is not for distribution.)")
    lines += ["", "Every third-party part, its licence and where its source is: LICENSES\\README.txt and NOTICE.md."]
    with open(os.path.join(out, "SOURCE.txt"), "w", encoding="utf-8", newline="\r\n") as handle:
        handle.write("\n".join(lines) + "\n")


def write_install_manifest(out, release):
    files = {}
    for relative in relative_files(out):
        if relative == "install-manifest.json":
            continue
        files[relative] = file_record(os.path.join(out, *relative.split("/")))
    write_json(os.path.join(out, "install-manifest.json"), {"schema": INSTALL_SCHEMA, "version": __version__,
                                                            "release": bool(release), "files": files})
    return files


# ---------------------------------------------------------------- inputs

def inputs_from_fetched(folder, data):
    """The verified inputs tools/fetch_pinned.py left in `folder` (fetched.json), each checked again."""
    try:
        with open(os.path.join(folder, "fetched.json"), encoding="utf-8") as handle:
            fetched = json.load(handle)
    except (OSError, ValueError) as error:
        raise BuildError("--fetched: fetched.json cannot be read: %s" % error) from None
    entries = fetched.get("entries") or {}
    inputs = {}
    for name in pins.FETCHED:
        pin = pins.require(data, name, ("sha256",))
        record = entries.get(name)
        if not record:
            raise BuildError("--fetched: %s was not fetched (tools/fetch_pinned.py)" % name)
        path = os.path.join(folder, record["file"])
        if pins.by_signer(name, pin):
            # Pinned by its signer (checked where the file is bundled): here, the very file fetch_pinned verified.
            check_file(path, record.get("sha256"), record.get("bytes"), name)
        else:
            check_file(path, pin["sha256"], pin.get("bytes"), name)
        inputs[name] = path
    nuget = entries["webview2_nuget"]
    inputs["webview2_loader"] = (nuget.get("inner") or {}).get(LOADER_IN_PACKAGE, {}).get("path")
    inputs["webview2_licence"] = nuget.get("licence_path")
    inputs["bootstrapper"] = inputs["webview2_bootstrapper"]
    source_zip = entries["hook_pack"].get("source_zip")
    inputs["hook_pack_source"] = source_zip.get("path") if source_zip else None
    return inputs


def build(options, warn=None):
    """Assemble the image; returns a report dict. BuildError on any failed check."""
    warn = warn or (lambda text: sys.stderr.write("build_dist: warning: %s\n" % text))
    release = not options.local
    data = pins.read(options.pins or pins.pins_path(ROOT))
    out = os.path.abspath(options.out)
    setup_out = os.path.abspath(options.setup_out or out.rstrip("\\/") + "-setup")
    if release:
        for name in pins.FETCHED:
            pins.require(data, name, ("sha256",))
        if not options.fetched:
            raise BuildError("a release build needs --fetched (tools/fetch_pinned.py); use --local for a local build")
        if not pins.source_url(data) and not options.unpublished:
            raise BuildError("a release build needs the project's page in packaging/pins.json (source.url): the "
                             "About page, SOURCE.txt and the update check name it. For a test image of a project "
                             "that is not published yet, add --unpublished")
        inputs = inputs_from_fetched(os.path.abspath(options.fetched), data)
        inputs["bootstrapper_terms"] = options.bootstrapper_terms
    else:
        inputs = {"python_home": options.python_home, "presentmon": options.presentmon,
                  "hook_pack": options.hook_pack, "webview2_loader": options.webview2_loader,
                  "webview2_licence": options.webview2_licence, "bootstrapper": options.bootstrapper,
                  "bootstrapper_terms": options.bootstrapper_terms}
        for key in ("python_home", "presentmon", "hook_pack", "webview2_loader", "webview2_licence"):
            if not inputs[key]:
                raise BuildError("a local build needs --%s" % key.replace("_", "-"))
    for key in ("launchers", "proxy"):
        if not getattr(options, key):
            raise BuildError("--%s is required" % key)
    notice_path = options.notice or os.path.join(ROOT, "NOTICE.md")
    with open(notice_path, encoding="utf-8") as handle:
        notice_text = handle.read()

    prepare_out(out)
    unpublished = bool(release and getattr(options, "unpublished", False))
    is_release = release and not unpublished    # the inputs are a release's; an unpublished image is none
    bundled = {"schema": pins.BUNDLED_SCHEMA, "version": __version__, "release": is_release, "stand_ins": []}
    commit = source_commit()
    if commit:
        bundled["commit"] = commit      # About shows it, so that two builds of one version can be told apart
    if unpublished:
        bundled["stand_ins"].append("a test build of a project that is not published: no release page, no "
                                    "update check, not for distribution")
    # runtime
    runtime = os.path.join(out, "runtime")
    if release:
        made = runtime_from_embeddable(inputs["python_embed"], runtime)
        python_pin = data["python_embed"]
        bundled["python_embed"] = {"version": python_pin["version"], "url": python_pin["url"],
                                   "sha256": python_pin["sha256"], "source": python_pin.get("source")}
        if not python_pin["version"].startswith(made["version"] + "."):
            raise BuildError("python_embed: the package holds Python %s, the pin says %s" % (made["version"],
                                                                                           python_pin["version"]))
    else:
        made = runtime_from_home(os.path.abspath(inputs["python_home"]), runtime)
        bundled["python_embed"] = {"version": made["version"], "url": None, "sha256": None,
                                   "source": "https://github.com/python/cpython/tree/v%s" % made["version"]}
        bundled["stand_ins"].append("runtime: an installed CPython %s instead of python.org's embeddable %s"
                                    % (made["version"], data["python_embed"].get("version")))
    tag = made["tag"]
    # launchers and the WebView2 loader
    for name, path in check_launchers(os.path.abspath(options.launchers), tag).items():
        copy_file(path, os.path.join(out, name))
    loader_pin = ((data.get("webview2_nuget") or {}).get("files") or {}).get(LOADER_IN_PACKAGE) or {}
    loader = check_file(inputs["webview2_loader"] or "", loader_pin.get("sha256"), loader_pin.get("bytes"),
                        "WebView2Loader.dll")
    loader["signer"] = check_signer(inputs["webview2_loader"], loader_pin.get("signer") or "Microsoft Corporation",
                                    "WebView2Loader.dll")
    copy_file(inputs["webview2_loader"], os.path.join(out, LOADER_NAME))
    nuget_pin = data["webview2_nuget"]
    bundled["webview2_nuget"] = {"version": nuget_pin.get("version"), "url": nuget_pin.get("url"),
                                 "sha256": nuget_pin.get("sha256") if release else None,
                                 "source": nuget_pin.get("source"), "files": {LOADER_NAME: loader}}
    if not release:
        bundled["stand_ins"].append("WebView2Loader.dll: a Microsoft-signed copy checked against the loader's pin, "
                                    "not taken from the pinned NuGet package")
    # PresentMon: the release pin, and the broker's compiled pin must agree
    presentmon_pin = pins.require(data, "presentmon", ("sha256",))
    from rbench import presentmon
    if presentmon.PINNED_SHA256.lower() != presentmon_pin["sha256"].lower():
        raise BuildError("presentmon: packaging/pins.json and rbench/presentmon.py pin different files; the broker "
                         "would refuse the bundled one")
    record = check_file(inputs["presentmon"], presentmon_pin["sha256"], presentmon_pin.get("bytes"), "PresentMon")
    record["signer"] = check_signer(inputs["presentmon"], presentmon_pin.get("signer"), "PresentMon")
    copy_file(inputs["presentmon"], os.path.join(out, "tools", PRESENTMON_NAME))
    bundled["presentmon"] = dict(record, version=presentmon_pin["version"], url=presentmon_pin["url"],
                                 source=presentmon_pin.get("source"))
    # the hook pack
    hook_pin = data["hook_pack"]
    pinned_pack = not pins.is_pending(hook_pin)
    manifest = install_hook_pack(os.path.abspath(inputs["hook_pack"]), os.path.join(out, "hookpack"),
                                 hook_pin if pinned_pack else None)
    bundled["hook_pack"] = {"version": manifest.get("version"), "files": manifest["files"],
                            "toolchain": manifest.get("toolchain"), "source_zip": manifest.get("source_zip"),
                            "url": hook_pin.get("url"), "sha256": hook_pin.get("sha256") if pinned_pack else None,
                            "source": hook_pin.get("source"), "pinned": pinned_pack}
    if not pinned_pack:
        if release:
            raise BuildError("hook_pack: the pin is pending")
        bundled["stand_ins"].append("hook pack: a local build checked against its own hook-pack.json; its pin is "
                                    "pending")
    # the proxy and the app
    proxy = os.path.abspath(options.proxy)
    with open(proxy, "rb") as handle:
        head = handle.read(4096)
    if head[:2] != b"MZ":
        raise BuildError("--proxy %s is not a DLL" % proxy)
    copy_file(proxy, os.path.join(out, "proxy", "xinput1_4.dll"))
    bundled["proxy"] = file_record(proxy)
    copy_app(os.path.join(out, "app"))
    # Carried over as pinned: vise, virage and benchmark_save are not bundled, the installed app downloads them on
    # the user's request and checks them against these entries (rbench/vendor.py, virage.py, save.py).
    for name in ("vise", "virage", "benchmark_save", "signing", "source", "inno_setup"):
        if isinstance(data.get(name), dict):
            bundled[name] = {key: value for key, value in data[name].items() if key not in ("about", "pending")}
    # the installer-only part
    extra_parts = []
    if os.path.isdir(setup_out):
        for name in os.listdir(setup_out):
            if name in (BOOTSTRAPPER_NAME, "build-info.json"):
                os.remove(os.path.join(setup_out, name))
    os.makedirs(setup_out, exist_ok=True)
    if inputs.get("bootstrapper"):
        boot_pin = data["webview2_bootstrapper"]
        record = check_file(inputs["bootstrapper"], boot_pin.get("sha256") if release else None,
                            boot_pin.get("bytes") if release else None, "WebView2 bootstrapper")
        record["signer"] = check_signer(inputs["bootstrapper"], boot_pin.get("signer") or "Microsoft Corporation",
                                        "WebView2 bootstrapper")
        copy_file(inputs["bootstrapper"], os.path.join(setup_out, BOOTSTRAPPER_NAME))
        bundled["webview2_bootstrapper"] = dict(record, version=boot_pin.get("version"), url=boot_pin.get("url"),
                                                source=boot_pin.get("source"),
                                                fetched_utc=boot_pin.get("fetched_utc"))
        extra_parts.append(BOOTSTRAPPER_PART)
    elif release:
        raise BuildError("the WebView2 bootstrapper is missing")
    else:
        bundled["stand_ins"].append("no WebView2 bootstrapper: an installer built from this image cannot install "
                                    "the WebView2 Runtime")
    write_json(os.path.join(out, "app", pins.BUNDLED_NAME), bundled)
    problems = pins.validate(bundled)
    if problems:
        raise BuildError("bundled.json: %s" % "; ".join(problems))
    copy_file(os.path.join(ROOT, "LICENSE"), os.path.join(out, "LICENSE"))
    copy_file(notice_path, os.path.join(out, "NOTICE.md"))
    write_source_txt(out, data, manifest)
    # a first manifest so that every file is assigned to a part (the licence step counts it), then the final one
    write_install_manifest(out, is_release)
    parts = write_licences(out, inputs, notice_text, bundled, release, warn, extra_parts)
    files = write_install_manifest(out, is_release)
    info = {"schema": BUILD_INFO_SCHEMA, "version": __version__, "release": is_release, "python_tag": tag,
            "python_version": made["version"], "bootstrapper": bool(inputs.get("bootstrapper")),
            "dist": out, "parts": parts, "stand_ins": bundled["stand_ins"],
            "hook_pack_source_zip": inputs.get("hook_pack_source")}
    write_json(os.path.join(setup_out, "build-info.json"), info)
    total = sum(entry["bytes"] for entry in files.values())
    return dict(info, files=len(files) + 1, bytes=total, setup_out=setup_out)


def source_commit():
    """The commit this image is built from, as 40 hex digits: GitHub's GITHUB_SHA in a workflow, else git's HEAD of
    this checkout; None where neither tells (a source zip without git)."""
    found = os.environ.get("GITHUB_SHA") or ""
    if not re.fullmatch(r"[0-9a-f]{40}", found):
        try:
            done = subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True, text=True,
                                  timeout=20)
            found = done.stdout.strip() if done.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            found = ""
    return found if re.fullmatch(r"[0-9a-f]{40}", found) else None


def check_release(project, data=None, version_info=None):
    """A release build's preconditions beyond the pins' own checks: [problems]. The build Python is the pinned
    runtime's minor version (the launchers link against its python3XY.lib) and packaging/pins.json names this
    repository as the project (About, SOURCE.txt, the update check)."""
    data = data if data is not None else pins.read(pins.pins_path(ROOT))
    version_info = version_info or sys.version_info
    problems = []
    embed = str((data.get("python_embed") or {}).get("version") or "").split(".")[:2]
    if embed != [str(part) for part in version_info[:2]]:
        problems.append("the runtime pin is Python %s, the build Python is %d.%d" % (
            ".".join(embed) or "?", version_info[0], version_info[1]))
    url = pins.source_url(data)
    if (url or "").rstrip("/").lower() != (project or "").rstrip("/").lower():
        problems.append("packaging/pins.json source.url is %r, this repository is %r" % (url, project))
    return problems


def check_signed(path, data=None):
    """[problems] unless path carries a valid Authenticode signature by pins.signing.publisher."""
    data = data if data is not None else pins.read(pins.pins_path(ROOT))
    want = pins.signing_publisher(data)
    if not want:
        return ["pins.signing.publisher is empty: this release is unsigned"]
    found = fetch.signer_of(path)
    if found["status"] != "valid" or found["signer"] != want:
        return ["%s: signature %s, signer %r; pins.signing.publisher is %r" % (
            os.path.basename(path), found["status"], found["signer"], want)]
    return []


def check_capture_folders():
    """[problems] unless %ProgramData%\\rbench\\capture and \\logs are as the capture broker requires (owner
    Administrators or SYSTEM, no junction on the way, nobody else may change them or replace them)."""
    from rbench import broker
    root = os.path.join(broker.program_data(), "rbench")
    problems = []
    if broker.loose_access(root, broker._REPLACE_RIGHTS):
        problems.append("%s lets others delete or re-permission what is in it" % root)
    for folder in (os.path.join(root, "capture"), os.path.join(root, "logs")):
        reason = broker.untrusted_reason(folder)
        loose = broker.loose_access(folder)
        if reason or loose:
            problems.append("%s: %s" % (folder, reason or "others may change it (%s)" % ", ".join(loose)))
    return problems


def check_inno(path, data=None, say=print):
    """[problems] unless path (ISCC.exe of the build image) is the pinned Inno Setup compiler: pins.inno_setup is
    complete (not pending) and its sha256 is the file's. The file's sha256 and size are printed first either way, so
    that a maintainer can record the pin from the release log."""
    data = data if data is not None else pins.read(pins.pins_path(ROOT))
    if not os.path.isfile(path):
        return ["%s does not exist" % path]
    found, size = sha256_of(path), os.path.getsize(path)
    say("inno_setup: %s: sha256 %s, %d bytes" % (path, found, size))
    try:
        entry = pins.require(data, "inno_setup", pins.CHECKED["inno_setup"])
    except pins.PinError as error:
        return [str(error)]
    if found != entry["sha256"].lower():
        return ["%s has sha256 %s, packaging/pins.json inno_setup (version %s) names %s" % (
            path, found, entry.get("version"), entry["sha256"].lower())]
    return []


# Owns Program Files and may change it (Windows' own service SID, the same on every PC).
TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
INSTALL_CHECK_MAX_PROBLEMS = 20


def _install_tree(folder):
    """folder, then every folder and file in it (paths); junctions and links are yielded, never entered."""
    from rbench import broker
    pending = [folder]
    while pending:
        current = pending.pop()
        yield current
        if current != folder and broker.is_reparse_point(current):
            continue
        if os.path.isdir(current):
            with os.scandir(current) as entries:
                for entry in sorted(entries, key=lambda item: item.name, reverse=True):
                    pending.append(entry.path)


def _access_list(path):
    """The access list (DACL) of path as SDDL text; raises OSError when it cannot be read."""
    import ctypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    advapi32.GetNamedSecurityInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.restype = ctypes.c_uint32
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_wchar_p), ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    code = advapi32.GetNamedSecurityInfoW(path, 1, 0x4, None, None, None, None, ctypes.byref(descriptor))
    if code:
        raise OSError(code, "the permissions of %s cannot be read" % path)
    text = ctypes.c_wchar_p()
    try:
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 0x4, ctypes.byref(text),
                                                                            None):
            raise OSError(ctypes.get_last_error(), "the permissions of %s cannot be read" % path)
        try:
            return text.value
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.LocalFree(descriptor)


def passes_owner_rights(sddl):
    """Whether an access list (SDDL) holds an OWNER RIGHTS entry that passes on to the files and folders made in the
    folder (OI and CI, not inherit-only). Such an entry (read and execute) takes from whoever makes a file there the
    right an owner otherwise always has: to change its permissions. Windows turns these entries off (inherit-only,
    passed to nothing) when the folder's owner changes, so setup gives the folder its list again after that."""
    for flags in re.findall(r"\(A;([A-Z]*);[^;()]*;;;OW\)", sddl):
        pairs = set(re.findall("..", flags))
        if {"OI", "CI"} <= pairs and "IO" not in pairs:
            return True
    return False


def check_install_folder(folder):
    """[problems] unless the installed program folder is as the elevated capture broker (rbench-capture.exe runs
    from it as administrator) needs it (design 2.1, 2.5): no junction or link on its way or in it; it and everything
    in it owned by Administrators or SYSTEM, and nobody else may change, add, delete or re-permission anything in
    it; every folder in it passes OWNER RIGHTS on (passes_owner_rights); through its parent nobody else
    (TrustedInstaller aside, which owns Program Files) may delete or replace it."""
    from rbench import broker
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        return ["%s is not a folder" % folder]
    problems = []
    links = broker.reparse_points_on(folder)
    if links:
        problems.append("%s has a junction or link on its way (%s)" % (folder, ", ".join(links)))
    parent = os.path.dirname(folder)
    others = [sid for sid in broker.loose_access(parent, broker._REPLACE_RIGHTS) if sid != TRUSTED_INSTALLER]
    if others:
        problems.append("%s lets %s delete or replace the program folder" % (parent, ", ".join(others)))
    for path in _install_tree(folder):
        if len(problems) > INSTALL_CHECK_MAX_PROBLEMS:
            break
        if path != folder and broker.is_reparse_point(path):
            problems.append("%s is a junction or link" % path)
            continue
        try:
            owner = broker.owner_sid(path)
            loose = broker.loose_access(path)
        except OSError as error:
            problems.append(str(error))
            continue
        if owner not in broker.TRUSTED_OWNERS:
            problems.append("%s is owned by %s, not by Administrators or SYSTEM" % (path, owner))
        if loose:
            problems.append("%s may be changed by %s" % (path, ", ".join(loose)))
        if os.path.isdir(path):
            try:
                passed = passes_owner_rights(_access_list(path))
            except OSError as error:
                problems.append(str(error))
                continue
            if not passed:
                problems.append("%s passes no OWNER RIGHTS entry to what is made in it: whoever makes a file there "
                                "later could change its permissions" % path)
    if len(problems) > INSTALL_CHECK_MAX_PROBLEMS:
        problems = problems[:INSTALL_CHECK_MAX_PROBLEMS] + ["(more problems not listed)"]
    return problems


def verify_install(folder):
    """The files of an installed (or assembled) image against its install-manifest.json: [problems], [] when every
    listed file is there with its sha256 and no other file is."""
    try:
        with open(os.path.join(folder, "install-manifest.json"), encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as error:
        return ["install-manifest.json cannot be read: %s" % error]
    if manifest.get("schema") != INSTALL_SCHEMA:
        return ["install-manifest.json is not %s" % INSTALL_SCHEMA]
    listed = manifest.get("files") or {}
    problems = []
    present = set(relative_files(folder)) - {"install-manifest.json"}
    for relative in sorted(present - set(listed)):
        if not relative.lower().startswith("unins"):            # the uninstaller Inno Setup adds
            problems.append("not in the image: %s" % relative)
    for relative, entry in sorted(listed.items()):
        path = os.path.join(folder, *relative.split("/"))
        if not os.path.isfile(path):
            problems.append("missing: %s" % relative)
        elif sha256_of(path) != entry.get("sha256"):
            problems.append("changed: %s" % relative)
    return problems


def release_files(folder, setup, data=None):
    """rbench-latest.json for the setup in folder, then SHA256SUMS.txt over every file in folder."""
    data = data if data is not None else pins.read(pins.pins_path(ROOT))
    from rbench import updates
    base = pins.source_url(data)
    setup = os.path.abspath(setup)
    if os.path.dirname(setup) != os.path.abspath(folder):
        raise BuildError("--setup must be in the --release-files folder")
    try:
        manifest = updates.make_manifest(setup, base)
    except ValueError as error:
        raise BuildError(str(error)) from None
    write_json(os.path.join(folder, updates.MANIFEST_NAME), manifest)
    lines = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if os.path.isfile(path) and name != "SHA256SUMS.txt":
            lines.append("%s  %s\n" % (sha256_of(path), name))
    with open(os.path.join(folder, "SHA256SUMS.txt"), "w", encoding="ascii", newline="\n") as handle:
        handle.writelines(lines)
    return manifest


def make_parser():
    parser = argparse.ArgumentParser(prog="build_dist.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", default=None)
    parser.add_argument("--verify", default=None, help="check an installed image against its install-manifest.json")
    parser.add_argument("--release-files", default=None, help="write rbench-latest.json and SHA256SUMS.txt here")
    parser.add_argument("--setup", default=None, help="with --release-files: the setup program in that folder")
    parser.add_argument("--check-release", default=None, metavar="PROJECT_URL",
                        help="the release preconditions for this repository's page")
    parser.add_argument("--check-signed", default=None, metavar="FILE",
                        help="FILE is signed by pins.signing.publisher")
    parser.add_argument("--print", default=None, choices=("version", "project", "inno_setup"), dest="show",
                        help="print rbench's version, the project page or the pinned Inno Setup version")
    parser.add_argument("--check-capture-folders", action="store_true",
                        help="the installed capture folders are as the capture broker requires")
    parser.add_argument("--check-install-folder", default=None, metavar="FOLDER",
                        help="the installed program folder may be changed by SYSTEM and Administrators only")
    parser.add_argument("--check-inno", default=None, metavar="ISCC",
                        help="ISCC.exe is the Inno Setup compiler packaging/pins.json pins (prints its sha256)")
    parser.add_argument("--setup-out", default=None)
    parser.add_argument("--pins", default=None)
    parser.add_argument("--notice", default=None, help="NOTICE.md to bundle (default: the repository's)")
    parser.add_argument("--fetched", default=None)
    parser.add_argument("--launchers", default=None)
    parser.add_argument("--proxy", default=None)
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--unpublished", action="store_true",
                        help="a test image from the pinned inputs of a project without a published page yet")
    parser.add_argument("--python-home", default=None)
    parser.add_argument("--presentmon", default=None)
    parser.add_argument("--hook-pack", default=None)
    parser.add_argument("--webview2-loader", default=None)
    parser.add_argument("--webview2-licence", default=None)
    parser.add_argument("--bootstrapper", default=None)
    parser.add_argument("--bootstrapper-terms", default=os.path.join(ROOT, BOOTSTRAPPER_TERMS),
                        help="the bootstrapper's distribution terms (default: installer/licenses/...)")
    return parser


def main(argv=None):
    parser = make_parser()
    try:
        options = parser.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0
    try:
        if options.show:
            data = pins.read(options.pins or pins.pins_path(ROOT))
            value = {"version": __version__, "project": pins.source_url(data),
                     "inno_setup": (data.get("inno_setup") or {}).get("version")}[options.show]
            if not value:
                raise BuildError("packaging/pins.json names no %s" % options.show)
            print(value)
            return 0
        checks = None
        if options.check_release is not None:
            checks = check_release(options.check_release, pins.read(options.pins or pins.pins_path(ROOT)))
        elif options.check_signed:
            checks = check_signed(options.check_signed, pins.read(options.pins or pins.pins_path(ROOT)))
        elif options.check_capture_folders:
            checks = check_capture_folders()
        elif options.check_install_folder:
            checks = check_install_folder(options.check_install_folder)
        elif options.check_inno:
            checks = check_inno(os.path.abspath(options.check_inno), pins.read(options.pins or pins.pins_path(ROOT)))
        if checks is not None:
            for problem in checks:
                sys.stderr.write("build_dist: %s\n" % problem)
            print("ok" if not checks else "%d problem(s)" % len(checks))
            return 1 if checks else 0
        if options.verify:
            problems = verify_install(os.path.abspath(options.verify))
            for problem in problems:
                sys.stderr.write("build_dist: %s\n" % problem)
            print("%s: %s" % (options.verify, "matches its install-manifest.json" if not problems
                              else "%d problem(s)" % len(problems)))
            return 1 if problems else 0
        if options.release_files:
            if not options.setup:
                raise BuildError("--release-files needs --setup")
            report = release_files(os.path.abspath(options.release_files), options.setup,
                                   pins.read(options.pins or pins.pins_path(ROOT)))
        elif not options.out:
            raise BuildError("--out is required")
        else:
            report = build(options)
    except (BuildError, pins.PinError) as error:
        sys.stderr.write("build_dist: FAILED: %s\n" % error)
        return 1
    print(json.dumps(report, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
