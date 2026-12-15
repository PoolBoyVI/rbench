"""Vendor files: the hook, the flight plugin, the benchmark save and the settings profile.

The three source runners fly Kelvaroq's benchmark route with Kelvaroq's own
script hook (ScriptHook VI, GPL-3.0), flight plugin (VIrage, MIT) and bundled
save.  This module copies them once from the Kelvaroq installation into the
work folder (<work_dir>\\vendor\\kelvaroq) and writes a manifest of sizes,
SHA-256 values, origins and licences, so that every run can prove which files
it used and nothing reads Kelvaroq's own folders during a run.

It also copies the game's settings profile container
(saves\\<user>\\<id>\\SettingsProfileSettings~<hash>\\) from the player's own data
folder (configuration key profile_container) into <work_dir>\\vendor\\profile.
Beside the benchmark save it keeps the game from showing its first-run setup
(terms, brightness) in every run.  It is the player's own data: it stays in
the work folder and never enters the repository.

The installation and the player's data folder are only ever opened for
reading.  Nothing is written outside <work_dir>\\vendor.  Runs copy the
container from there into their own data folder (core's datadir module).
"""

import ctypes
import glob
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import time
from datetime import datetime, timezone

SCHEMA = "rbench-vendor-1"
MANIFEST_NAME = "manifest.json"

HOOK_DLL = "hook/shvi_core.dll"
HOOK_REVISION = "hook/revision.txt"
PLUGIN = "plugins/benchmark_flyover.asi"

SAVE_HASH_METHOD = (
    "SHA-256 of the UTF-8 text made of one line '<path>\\t<size>\\t<sha256>\\n' for every file under "
    "save/, the path relative to save/ with forward slashes, the lines sorted by path"
)

NO_INSTALL_ADVICE = (
    "The hook, the flight plugin and the benchmark save come from Kelvaroq's package: without them "
    "the tool can still analyse and compare existing runs, but it cannot fly."
)

TITLE_ID = "7952987A"
PROFILE_PREFIX = "SettingsProfileSettings~"
# Default of the configuration key profile_container: the player's normal vodka data folder
# (briefs\build\01-continue.md, section 3.1).  The container is looked up by its folder name below it.
PROFILE_ADVICE = (
    "Without the game's settings profile container beside the benchmark save, the game shows its first-run "
    "setup (terms, brightness) in every run. Set the configuration key profile_container to a data folder of "
    "the game that has been played in one of the source runners (the folder that holds 7952987A) or to the "
    "SettingsProfileSettings~... folder itself, then run 'bench.py setup'."
)


class VendorError(Exception):
    """The vendor files could not be collected; the message says why."""


# ---------------------------------------------------------------- places

def install_dir(cfg):
    return os.path.normpath(cfg["kelvaroq"]["install_dir"])


def vendor_root(cfg):
    return os.path.join(os.path.normpath(cfg["work_dir"]), "vendor")


def kelvaroq_vendor_dir(cfg):
    return os.path.join(vendor_root(cfg), "kelvaroq")


def vise_vendor_dir(cfg):
    return os.path.join(vendor_root(cfg), "vise")


def profile_vendor_dir(cfg):
    return os.path.join(vendor_root(cfg), "profile")


def profile_source(cfg):
    """The configured place of the settings profile container: (path, configured explicitly)."""
    value = cfg.get("profile_container")
    if value is None or value == "":
        # No folder of this PC is guessed: the key names it (config.example.json, README.md).
        return None, False
    if not isinstance(value, str) or not os.path.isabs(value):
        raise VendorError("the configuration key profile_container must be an absolute path, not %r" % (value,))
    return os.path.normpath(value), True


def vise_source_dir(cfg):
    override = (cfg.get("vise") or {}).get("runtime_dir")
    if override:
        return os.path.normpath(override)
    return os.path.join(os.path.normpath(cfg["work_dir"]), "vise", "runtime")


def manifest_path(cfg):
    return os.path.join(kelvaroq_vendor_dir(cfg), MANIFEST_NAME)


# ---------------------------------------------------------------- hashing

def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _walk_files(folder):
    """Relative paths (forward slashes) of every file under folder, sorted."""
    found = []
    for base, _dirs, names in os.walk(folder):
        for name in names:
            full = os.path.join(base, name)
            found.append(os.path.relpath(full, folder).replace("\\", "/"))
    return sorted(found)


def tree_digest(entries):
    """One SHA-256 for a set of files: entries are (relative path, size, sha256)."""
    text = "".join("%s\t%d\t%s\n" % entry for entry in sorted(entries))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tree_sha256(folder):
    """SHA-256 of a folder by SAVE_HASH_METHOD; the same value for equal trees anywhere."""
    entries = []
    for rel in _walk_files(folder):
        full = os.path.join(folder, rel.replace("/", os.sep))
        entries.append((rel, os.path.getsize(full), file_sha256(full)))
    return tree_digest(entries)


# ---------------------------------------------------------------- the Kelvaroq package

def _virage_dir(install):
    return os.path.join(install, "native", "benchmark", "virage")


def _product_version(exe_path):
    """ProductVersion string of an executable's version resource, or None."""
    if os.name != "nt" or not os.path.isfile(exe_path):
        return None
    try:
        api = ctypes.WinDLL("version", use_last_error=True)
        api.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32)]
        api.GetFileVersionInfoSizeW.restype = ctypes.c_uint32
        api.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
        api.GetFileVersionInfoW.restype = ctypes.c_int
        api.VerQueryValueW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p,
                                       ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32)]
        api.VerQueryValueW.restype = ctypes.c_int
        size = api.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return None
        block = ctypes.create_string_buffer(size)
        if not api.GetFileVersionInfoW(exe_path, 0, size, block):
            return None
        value = ctypes.c_void_p()
        length = ctypes.c_uint32()
        tables = []
        if api.VerQueryValueW(block, "\\VarFileInfo\\Translation", ctypes.byref(value), ctypes.byref(length)) \
                and length.value >= 4:
            language, codepage = struct.unpack("<HH", ctypes.string_at(value.value, 4))
            tables.append("%04x%04x" % (language, codepage))
        tables += ["040904b0", "040904e4", "000004b0"]
        for table in tables:
            query = "\\StringFileInfo\\%s\\ProductVersion" % table
            if api.VerQueryValueW(block, query, ctypes.byref(value), ctypes.byref(length)) and length.value:
                text = ctypes.wstring_at(value.value, length.value).split("\0")[0].strip()
                if text:
                    return text
    except (OSError, AttributeError, ValueError):
        return None
    return None


def kelvaroq_version(install):
    """(version, where it was read) of the installed Kelvaroq; (None, reason) when unknown."""
    version = _product_version(os.path.join(install, "Kelvaroq.exe"))
    if version:
        return version, "Kelvaroq.exe product version"
    notes = os.path.join(install, "RELEASE_NOTES.md")
    try:
        with open(notes, "r", encoding="utf-8", errors="replace") as handle:
            for _ in range(20):
                match = re.match(r"\s*#\s*Kelvaroq\s+(\S+)", handle.readline())
                if match:
                    return match.group(1), "RELEASE_NOTES.md heading"
    except OSError:
        pass
    return None, "not found (no version resource in Kelvaroq.exe, no heading in RELEASE_NOTES.md)"


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def _package_facts(install):
    """Version and revision facts of the package, for the manifest."""
    version, version_source = kelvaroq_version(install)
    facts = {
        "version": version,
        "version_source": version_source,
        "install_dir": install,
        "engine_revision": None,
        "hook_revision": None,
        "virage_commit": None,
        "route": None,
        "track_sha256": None,
    }
    build = _read_json(os.path.join(install, "native", "build.json"))
    if isinstance(build, dict) and isinstance(build.get("revision"), str):
        facts["engine_revision"] = build["revision"]
    try:
        with open(os.path.join(_virage_dir(install), "shvi", "revision.txt"), "r", encoding="utf-8",
                  errors="replace") as handle:
            lines = [line.strip() for line in handle.read().splitlines() if line.strip()]
        if lines:
            facts["hook_revision"] = lines[0]
    except OSError:
        pass
    tracks = _read_json(os.path.join(_virage_dir(install), "tracks.json"))
    if isinstance(tracks, dict):
        facts["virage_commit"] = tracks.get("virage_commit")
        routes = tracks.get("routes")
        if isinstance(routes, list) and routes and isinstance(routes[0], dict):
            facts["route"] = routes[0].get("name")
            facts["track_sha256"] = routes[0].get("track_sha256")
    return facts


def _third_party_components(install):
    """The rows of THIRD_PARTY.md that cover the hook and the plugin.

    Each: {"role": hook|hook-part|natives|plugin, "component": text, "license": text, "texts": [paths]}.
    """
    path = os.path.join(install, "THIRD_PARTY.md")
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return []
    components = []
    for line in lines:
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip("|"))]
        if len(cells) < 3:
            continue
        name = cells[0]
        lowered = name.lower()
        if "scripthook vi" not in lowered and "virage" not in lowered:
            continue
        if "natives" in lowered:
            role = "natives"
        elif "native/benchmark/virage/shvi" in lowered or lowered.startswith("scripthook vi"):
            role = "hook"
        elif "scripthook vi" in lowered:
            role = "hook-part"
        else:
            role = "plugin"
        texts = [t for t in re.findall(r"`([^`]+)`", cells[2]) if t.replace("\\", "/").startswith("licenses/")]
        components.append({"role": role, "component": name.replace("`", ""), "license": cells[1],
                           "texts": [t.replace("\\", "/") for t in texts]})
    return components


def _kelvaroq_plan(install):
    """What to copy: a list of {"dest", "source", "origin", "role"}; raises VendorError when the package lacks a part."""
    if not os.path.isdir(install):
        raise VendorError("Kelvaroq is not installed at %s. %s" % (install, NO_INSTALL_ADVICE))
    virage = _virage_dir(install)
    shvi = os.path.join(virage, "shvi")
    plan = []
    missing = []

    def add_file(source, dest, role):
        if os.path.isfile(source):
            plan.append({"dest": dest, "source": source, "role": role,
                         "origin": os.path.relpath(source, install).replace("\\", "/")})
        else:
            missing.append(os.path.relpath(source, install))

    def add_tree(folder, dest_prefix, role):
        names = _walk_files(folder) if os.path.isdir(folder) else []
        if not names:
            missing.append(os.path.relpath(folder, install) + os.sep)
        for rel in names:
            add_file(os.path.join(folder, rel.replace("/", os.sep)), dest_prefix + "/" + rel, role)

    add_file(os.path.join(shvi, "shvi_core.dll"), HOOK_DLL, "hook")
    add_tree(os.path.join(shvi, "natives"), "hook/natives", "natives")
    add_file(os.path.join(shvi, "revision.txt"), HOOK_REVISION, "hook")
    add_file(os.path.join(shvi, "scenarios", "benchmark_flyover.asi"), PLUGIN, "plugin")
    add_tree(os.path.join(virage, "save"), "save", "save")
    if missing:
        raise VendorError(
            "The Kelvaroq installation at %s lacks the benchmark's files: %s. %s"
            % (install, ", ".join(missing), NO_INSTALL_ADVICE))

    components = _third_party_components(install)
    warnings = []
    if not components:
        warnings.append("THIRD_PARTY.md of the installation names no licence for the hook or the plugin")
    seen = set()
    if os.path.isfile(os.path.join(install, "THIRD_PARTY.md")):
        add_file(os.path.join(install, "THIRD_PARTY.md"), "licenses/THIRD_PARTY.md", "license")
    for component in components:
        for text in component["texts"]:
            if text in seen:
                continue
            seen.add(text)
            source = os.path.join(install, text.replace("/", os.sep))
            tail = text[len("licenses/"):].strip("/")
            if os.path.isdir(source):
                for rel in _walk_files(source):
                    plan.append({"dest": "licenses/%s/%s" % (tail, rel), "role": "license",
                                 "source": os.path.join(source, rel.replace("/", os.sep)),
                                 "origin": "%s/%s" % (text.strip("/"), rel)})
            elif os.path.isfile(source):
                plan.append({"dest": "licenses/" + tail, "source": source, "role": "license", "origin": text})
            else:
                warnings.append("licence text named by THIRD_PARTY.md is not in the installation: " + text)
    return plan, components, warnings


def _license_of(role, components):
    """(component, licence, licence files in the vendor folder) for a file of a role."""
    by_role = {}
    for component in components:
        by_role.setdefault(component["role"], []).append(component)

    def texts(rows):
        out = []
        for row in rows:
            for text in row["texts"]:
                dest = "licenses/" + text[len("licenses/"):].strip("/")
                if dest not in out:
                    out.append(dest)
        return out

    if role == "hook":
        rows = by_role.get("hook", []) + by_role.get("hook-part", [])
        main = by_role.get("hook", [])
    elif role == "natives":
        rows = by_role.get("natives", []) or by_role.get("hook", [])
        main = rows
    elif role == "plugin":
        rows = by_role.get("plugin", [])
        main = rows
    else:
        return None, None, []
    if not main:
        return None, None, texts(rows)
    return main[0]["component"], main[0]["license"], texts(rows)


# ---------------------------------------------------------------- copying

def _copy_verified(source, dest):
    """Copy one file, hashing what was read, then read the copy back. Returns (size, sha256)."""
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    with open(source, "rb") as reader, open(dest, "wb") as writer:
        for chunk in iter(lambda: reader.read(1 << 20), b""):
            writer.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    sha = digest.hexdigest()
    if file_sha256(dest) != sha:
        raise VendorError("the copy of %s does not read back as it was written: %s" % (source, dest))
    return size, sha


# A file that was just written is often held open for a moment by a virus scanner or the indexer:
# renaming or removing its folder then fails with "access denied" or "in use".  Retry for a while.
_BUSY_RETRY_S = 10.0


def _retry_busy(action, *arguments):
    deadline = time.monotonic() + _BUSY_RETRY_S
    delay = 0.05
    while True:
        try:
            return action(*arguments)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
        except OSError as error:
            if getattr(error, "winerror", None) not in (5, 32, 145) or time.monotonic() >= deadline:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 0.5)


def _remove_tree(folder):
    def retry_writable(function, path, _error):
        os.chmod(path, stat.S_IWRITE)
        function(path)

    def remove():
        if os.path.isdir(folder):
            shutil.rmtree(folder, onexc=retry_writable)

    _retry_busy(remove)


def _inside(path, folder):
    path = os.path.normcase(os.path.abspath(path))
    folder = os.path.normcase(os.path.abspath(folder))
    return path == folder or path.startswith(folder.rstrip("\\/") + os.sep)


def _guard_destination(cfg):
    root = vendor_root(cfg)
    for name in ("install_dir", "data_dir"):
        other = (cfg.get("kelvaroq") or {}).get(name)
        if other and _inside(root, other):
            raise VendorError("the vendor folder %s lies inside Kelvaroq's %s (%s): refusing to write there"
                              % (root, name, other))
    source, _explicit = profile_source(cfg)
    if source and _inside(root, source):
        raise VendorError("the vendor folder %s lies inside the player's data folder %s (profile_container): "
                          "refusing to write there" % (root, source))


def _swap_in(staged, final):
    """Put the staged folder in the final place; the old one is removed only after the new one is there."""
    old = None
    if os.path.exists(final):
        old = "%s.old-%d" % (final, os.getpid())
        _remove_tree(old)
        try:
            _retry_busy(os.rename, final, old)
        except OSError as error:
            raise VendorError("cannot replace %s (a file in it is in use?): %s" % (final, error))
    try:
        _retry_busy(os.rename, staged, final)
    except OSError as error:
        if old:
            _retry_busy(os.rename, old, final)
        raise VendorError("cannot put the new vendor files in place at %s: %s" % (final, error))
    if old:
        try:
            _remove_tree(old)
        except OSError:
            pass


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _tool_version():
    try:
        from . import __version__
        return __version__
    except ImportError:
        return None


def _source_state(plan):
    """{dest: (size, sha256)} of the plan's sources, read without copying."""
    return {item["dest"]: (os.path.getsize(item["source"]), file_sha256(item["source"])) for item in plan}


def _differences(recorded, current):
    """Paths whose size or hash differ between a manifest's files and a {dest: (size, sha)} state."""
    changed = []
    for dest in sorted(set(recorded) | set(current)):
        old = recorded.get(dest)
        new = current.get(dest)
        if old is None or new is None or old.get("size") != new[0] or old.get("sha256") != new[1]:
            changed.append(dest)
    return changed


def _build_kelvaroq(cfg, plan, components, warnings):
    """Copy the plan into a staged folder beside the final one and return (staged folder, manifest)."""
    final = kelvaroq_vendor_dir(cfg)
    staged = "%s.new-%d" % (final, os.getpid())
    _remove_tree(staged)
    files = {}
    try:
        for item in plan:
            size, sha = _copy_verified(item["source"], os.path.join(staged, item["dest"].replace("/", os.sep)))
            entry = {"size": size, "sha256": sha, "source": item["origin"]}
            if item["role"] == "license":
                entry["component"] = "licence text"
            elif item["role"] == "save":
                entry["component"] = "benchmark save"
                entry["license"] = None
                entry["license_note"] = ("THIRD_PARTY.md names no licence for the benchmark save; it ships in "
                                         "native/benchmark/virage with the benchmark")
            else:
                component, licence, texts = _license_of(item["role"], components)
                entry["component"] = component
                entry["license"] = licence
                entry["license_files"] = texts
            files[item["dest"]] = entry
    except (OSError, VendorError):
        _remove_tree(staged)
        raise
    save_entries = [(dest[len("save/"):], entry["size"], entry["sha256"])
                    for dest, entry in files.items() if dest.startswith("save/")]
    manifest = {
        "schema": SCHEMA,
        "created_utc": _utc_now(),
        "tool_version": _tool_version(),
        "kelvaroq": _package_facts(install_dir(cfg)),
        "hook_sha256": files[HOOK_DLL]["sha256"],
        "plugin_sha256": files[PLUGIN]["sha256"],
        "save_sha256": tree_digest(save_entries),
        "save_hash_method": SAVE_HASH_METHOD,
        "components": components,
        "warnings": warnings,
        "files": files,
        "vise": None,
        "profile": None,
    }
    return staged, manifest


def _write_manifest(path, manifest):
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=False)
        handle.write("\n")
    os.replace(temporary, path)


def _sync_vise(cfg, recorded, force):
    """Copy the VISE runtime when it exists. Returns (manifest section, action)."""
    source = vise_source_dir(cfg)
    final = vise_vendor_dir(cfg)
    if not os.path.isdir(source):
        return recorded, ("kept" if recorded else "absent")
    names = _walk_files(source)
    if not names:
        return recorded, ("kept" if recorded else "absent")
    current = {}
    for rel in names:
        full = os.path.join(source, rel.replace("/", os.sep))
        current[rel] = (os.path.getsize(full), file_sha256(full))
    if recorded and not force and not _differences(recorded.get("files") or {}, current) \
            and not _verify_tree(final, recorded.get("files") or {}, "vendor\\vise", ()):
        return recorded, "kept"
    staged = "%s.new-%d" % (final, os.getpid())
    _remove_tree(staged)
    files = {}
    try:
        for rel in names:
            size, sha = _copy_verified(os.path.join(source, rel.replace("/", os.sep)),
                                       os.path.join(staged, rel.replace("/", os.sep)))
            files[rel] = {"size": size, "sha256": sha}
    except (OSError, VendorError):
        _remove_tree(staged)
        raise
    _swap_in(staged, final)
    return {"source": source, "copied_utc": _utc_now(), "files": files}, ("updated" if recorded else "created")


# ---------------------------------------------------------------- the settings profile container

def _profile_destination(container):
    """Where a container belongs below a data folder: '<title>/saves/<user>/<id>/<container>'.

    Read from the container's own place: its parents must be <id>, <user>, saves and the title folder.
    """
    parts = os.path.normpath(container).split(os.sep)
    if len(parts) < 5 or parts[-4].lower() != "saves":
        raise VendorError(
            "the settings profile container %s is not inside a game data folder (its folder must be "
            "...\\<title>\\saves\\<user>\\<id>\\%s...): the tool cannot tell where it belongs. %s"
            % (container, PROFILE_PREFIX, PROFILE_ADVICE))
    title = parts[-5] if re.fullmatch(r"[0-9A-Fa-f]{8}", parts[-5]) else TITLE_ID
    return "/".join([title.upper(), "saves", parts[-3], parts[-2], parts[-1]])


def find_profile_container(source, save_dir=None):
    """(container folder, destination below a data folder) of the settings profile container.

    source is a data folder (the one that holds 7952987A), its title folder, its saves folder, a user or id folder
    below it, or the container itself.  The container is found by its folder name
    (SettingsProfileSettings~<hash>), whatever version folders (v8, v9, ...) it holds.  When several
    are found, the one in the same <user>\\<id> folder as the benchmark save (save_dir) is taken.
    Raises VendorError when there is none or no single one.
    """
    if not os.path.isdir(source):
        raise VendorError("the settings profile container cannot be found: %s does not exist. %s"
                          % (source, PROFILE_ADVICE))
    if os.path.basename(os.path.normpath(source)).startswith(PROFILE_PREFIX):
        candidates = [os.path.normpath(source)]
    else:
        base = glob.escape(os.path.normpath(source))
        pattern = glob.escape(PROFILE_PREFIX) + "*"
        found = set()
        for middle in ("", "*", os.path.join("*", "*"), os.path.join("saves", "*", "*"),
                       os.path.join("*", "saves", "*", "*")):
            for path in glob.glob(os.path.join(base, middle, pattern)):
                if os.path.isdir(path):
                    found.add(os.path.normpath(path))
        candidates = sorted(found)
    usable = []
    for path in candidates:
        if not _walk_files(path):
            continue
        try:
            usable.append((path, _profile_destination(path)))
        except VendorError:
            if len(candidates) == 1:
                raise
    if not usable:
        raise VendorError("no settings profile container (a folder %s... with files in it, in "
                          "<title>\\saves\\<user>\\<id>\\) was found in %s. %s"
                          % (PROFILE_PREFIX, source, PROFILE_ADVICE))
    if len(usable) > 1 and save_dir and os.path.isdir(save_dir):
        homes = set()
        for rel in _walk_files(save_dir):
            parts = rel.split("/")
            if len(parts) >= 4 and parts[1].lower() == "saves":
                homes.add((parts[2].lower(), parts[3].lower()))
        beside_save = [item for item in usable
                       if tuple(part.lower() for part in item[1].split("/")[2:4]) in homes]
        if beside_save:
            usable = beside_save
    if len(usable) > 1:
        raise VendorError("several settings profile containers were found in %s: %s. Set the configuration "
                          "key profile_container to the one to use." % (source, ", ".join(p for p, _ in usable)))
    return usable[0]


def _profile_state(container, destination):
    """{path below vendor\\profile: (size, sha256)} of a container's files."""
    state = {}
    for rel in _walk_files(container):
        full = os.path.join(container, rel.replace("/", os.sep))
        state[destination + "/" + rel] = (os.path.getsize(full), file_sha256(full))
    return state


def _profile_digest(files):
    """SHA-256 of a container by SAVE_HASH_METHOD, paths relative to the container folder."""
    entries = []
    for rel, entry in files.items():
        parts = rel.split("/")
        entries.append(("/".join(parts[5:]), entry["size"], entry["sha256"]))
    return tree_digest(entries)


def _sync_profile(cfg, recorded, force):
    """Copy the settings profile container when needed. Returns (manifest section, action, problem)."""
    final = profile_vendor_dir(cfg)
    source, explicit = profile_source(cfg)
    intact = isinstance(recorded, dict) and isinstance(recorded.get("files"), dict) and recorded["files"] \
        and not _verify_tree(final, recorded["files"], "vendor\\profile", ())
    if source is None:
        problem = "the configuration key profile_container is not set. " + PROFILE_ADVICE
        if isinstance(recorded, dict) and isinstance(recorded.get("files"), dict) and recorded["files"]:
            return recorded, ("kept" if intact else "damaged"), problem
        return None, "absent", problem
    try:
        container, destination = find_profile_container(
            source, os.path.join(kelvaroq_vendor_dir(cfg), "save"))
        current = _profile_state(container, destination)
    except (VendorError, OSError) as error:
        if isinstance(recorded, dict) and isinstance(recorded.get("files"), dict) and recorded["files"]:
            # The record stays: an intact copy remains usable, a damaged one is reported against it
            # (verify_vendor), and nothing unrecorded is taken for the container.
            return recorded, ("kept" if intact else "damaged"), str(error)
        return None, "absent", str(error)
    if intact and not force and not _differences(recorded["files"], current):
        return recorded, "kept", None
    staged = "%s.new-%d" % (final, os.getpid())
    _remove_tree(staged)
    files = {}
    try:
        for dest in sorted(current):
            rel = dest[len(destination) + 1:]
            size, sha = _copy_verified(os.path.join(container, rel.replace("/", os.sep)),
                                       os.path.join(staged, dest.replace("/", os.sep)))
            files[dest] = {"size": size, "sha256": sha}
    except (OSError, VendorError):
        _remove_tree(staged)
        raise
    _swap_in(staged, final)
    section = {
        "what": "the game's settings profile container (the player's own data; never in the repository)",
        "configured": source,
        "configured_explicitly": explicit,
        "source": container,
        "container": destination,
        "copied_utc": _utc_now(),
        "sha256": _profile_digest(files),
        "hash_method": "as save_hash_method, with paths relative to the container folder",
        "files": files,
    }
    return section, ("updated" if recorded else "created"), None


# ---------------------------------------------------------------- public

def load_manifest(cfg):
    """The manifest as written by setup_vendor, or None when there is none or it cannot be read."""
    manifest = _read_json(manifest_path(cfg))
    if isinstance(manifest, dict) and manifest.get("schema") == SCHEMA and isinstance(manifest.get("files"), dict):
        return manifest
    return None


def setup_vendor(cfg, force=False):
    """Make <work_dir>\\vendor current and return the manifest (with "action" and "vise_action" added).

    The files are copied when there is no intact copy yet, when the installation's files differ from the
    recorded ones (Kelvaroq was updated), or when force is true.  An intact copy is kept when Kelvaroq
    is no longer installed.  Raises VendorError when there is nothing to copy from.

    The settings profile container is copied the same way into <work_dir>\\vendor\\profile and recorded
    under "profile" ({"source", "container", "sha256", "files", ...}).  A container that cannot be found
    does not raise: "profile" is then None (or the intact copy kept) and "profile_problem" says why;
    verify_vendor() reports a missing container as a problem.
    """
    _guard_destination(cfg)
    install = install_dir(cfg)
    existing = load_manifest(cfg)
    intact = existing is not None and not _verify_tree(
        kelvaroq_vendor_dir(cfg), existing["files"], "vendor\\kelvaroq", (MANIFEST_NAME,))
    action = "kept"
    changed = []
    manifest = existing
    try:
        plan, components, warnings = _kelvaroq_plan(install)
    except VendorError:
        if not intact or force:
            raise
        plan = None
    if plan is not None:
        if intact and not force:
            changed = _differences(existing["files"], _source_state(plan))
        if not intact or force or changed:
            staged, manifest = _build_kelvaroq(cfg, plan, components, warnings)
            manifest["vise"] = existing.get("vise") if existing else None
            manifest["profile"] = existing.get("profile") if existing else None
            _write_manifest(os.path.join(staged, MANIFEST_NAME), manifest)
            _swap_in(staged, kelvaroq_vendor_dir(cfg))
            action = "updated" if existing else "created"
    vise, vise_action = _sync_vise(cfg, manifest.get("vise"), force)
    if vise is not manifest.get("vise"):
        manifest["vise"] = vise
        _write_manifest(manifest_path(cfg), manifest)
    profile, profile_action, profile_problem = _sync_profile(cfg, manifest.get("profile"), force)
    if profile is not manifest.get("profile"):
        manifest["profile"] = profile
        _write_manifest(manifest_path(cfg), manifest)
    result = dict(manifest)
    result["action"] = action
    result["changed"] = changed
    result["vise_action"] = vise_action
    result["profile_action"] = profile_action
    result["profile_problem"] = profile_problem
    result["install_present"] = plan is not None
    return result


def _verify_tree(folder, recorded, label, ignore):
    """Compare a folder with its recorded files; problems in words."""
    problems = []
    for rel in sorted(recorded):
        entry = recorded[rel]
        full = os.path.join(folder, rel.replace("/", os.sep))
        if not os.path.isfile(full):
            problems.append("missing: %s (listed in the manifest)" % full)
            continue
        try:
            size = os.path.getsize(full)
            sha = file_sha256(full)
        except OSError as error:
            problems.append("unreadable: %s (%s)" % (full, error))
            continue
        if sha != entry.get("sha256") or size != entry.get("size"):
            problems.append(
                "changed: %s is not the file that was copied (%d bytes, SHA-256 %s; the manifest says %s bytes, %s)"
                % (full, size, sha, entry.get("size"), entry.get("sha256")))
    if os.path.isdir(folder):
        for rel in _walk_files(folder):
            if rel not in recorded and rel not in ignore:
                problems.append("not in the manifest: %s (%s must hold only the copied files)"
                                % (os.path.join(folder, rel.replace("/", os.sep)), label))
    return problems


def verify_vendor(cfg):
    """Problems of the vendor files, in words; an empty list when they are ready.

    Re-hashes every copy against the manifest.  Reads only <work_dir>\\vendor, never the installation.
    """
    path = manifest_path(cfg)
    if not os.path.isfile(path):
        return ["the vendor files are not set up: %s does not exist; run 'bench.py setup' on a PC where "
                "Kelvaroq is installed. %s" % (path, NO_INSTALL_ADVICE)]
    manifest = load_manifest(cfg)
    if manifest is None:
        return ["the vendor manifest %s cannot be read or is not of schema %s; run 'bench.py setup --force'"
                % (path, SCHEMA)]
    files = manifest["files"]
    problems = []
    for needed, what in ((HOOK_DLL, "the hook"), (HOOK_REVISION, "the hook's revision file"),
                         (PLUGIN, "the flight plugin")):
        if needed not in files:
            problems.append("the manifest does not list %s (%s)" % (what, needed))
    if not any(name.startswith("hook/natives/") for name in files):
        problems.append("the manifest does not list the hook's natives table (hook/natives/)")
    if not any(name.startswith("save/") for name in files):
        problems.append("the manifest does not list the benchmark save (save/)")
    problems += _verify_tree(kelvaroq_vendor_dir(cfg), files, "vendor\\kelvaroq", (MANIFEST_NAME,))
    vise = manifest.get("vise")
    if isinstance(vise, dict) and isinstance(vise.get("files"), dict):
        problems += _verify_tree(vise_vendor_dir(cfg), vise["files"], "vendor\\vise", ())
    profile = manifest.get("profile")
    if not isinstance(profile, dict) or not isinstance(profile.get("files"), dict) or not profile["files"]:
        problems.append("the game's settings profile container is not set up in %s. %s"
                        % (profile_vendor_dir(cfg), PROFILE_ADVICE))
    else:
        problems += _verify_tree(profile_vendor_dir(cfg), profile["files"], "vendor\\profile", ())
    return problems


def run_record(cfg):
    """The three hashes run.json keeps under "vendor", from the manifest; {} when there is none."""
    manifest = load_manifest(cfg)
    if manifest is None:
        return {}
    return {key: manifest.get(key) for key in ("hook_sha256", "plugin_sha256", "save_sha256")}


def install_record(cfg):
    """The same three hashes computed from the Kelvaroq installation itself (what Kelvaroq flies with).

    Read-only.  Values are None where the installation lacks the part.
    """
    virage = _virage_dir(install_dir(cfg))
    record = {"hook_sha256": None, "plugin_sha256": None, "save_sha256": None}
    hook = os.path.join(virage, "shvi", "shvi_core.dll")
    plugin = os.path.join(virage, "shvi", "scenarios", "benchmark_flyover.asi")
    save = os.path.join(virage, "save")
    try:
        if os.path.isfile(hook):
            record["hook_sha256"] = file_sha256(hook)
        if os.path.isfile(plugin):
            record["plugin_sha256"] = file_sha256(plugin)
        if os.path.isdir(save) and _walk_files(save):
            record["save_sha256"] = tree_sha256(save)
    except OSError:
        pass
    return record
