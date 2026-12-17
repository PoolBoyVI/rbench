# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The flight's own files: the hook pack rbench ships, and VISE on demand.

The hook pack (design 3.2-3.4, 7.3.6) holds ScriptHook VI's core `shvi_core.dll`, its native table
`natives\\1794606036.json` and VIrage's flight plugin `plugins\\benchmark_flyover.asi`, built by the hook-pack
repository's CI, with its licences, its notice and `hook-pack.json`: the sha256 and size of every file. It lives
in `<install>\\hookpack` (installed rbench), or `hookpack\\` beside the rbench package in a checkout; the setting
`hook_pack_dir` or the variable RBENCH_HOOK_PACK names another folder. verify_hook_pack() checks every listed file
before each run, and against the release pins (rbench.pins) when they are there; a run copies only the three
files the hook needs into its own folder (providers.stage).

VISE (letilav0/VISE, MIT) is the optional second provider. install_vise() downloads its pinned Runner Bundle only
when the user asks, checks the zip against the pin and every file it keeps against the bundle's own
SHA256SUMS.txt, and keeps `xinput1_4.dll`, `vise_core.dll`, the two profiles and the licences in
`<data>\\vendor\\vise\\<version>\\`, beside rbench's own `vise.ini` for benchmark runs.

Nothing here reads or copies anything from Kelvaroq.
"""
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import time
import zipfile
from datetime import datetime, timezone

from . import config

HOOK_PACK_ENV = "RBENCH_HOOK_PACK"
LAUNCHER_ENV = "RBENCH_LAUNCHER"
HOOK_PACK_FOLDER = "hookpack"
MANIFEST_NAME = "hook-pack.json"
MANIFEST_SCHEMA = "rbench-hookpack-1"
# The three files a run stages into <run>\shvi (paths inside the pack, forward slashes).
HOOK_FILE = "shvi_core.dll"
NATIVES_FILE = "natives/1794606036.json"
PLUGIN_FILE = "plugins/benchmark_flyover.asi"
STAGED_FILES = {"hook": HOOK_FILE, "natives": NATIVES_FILE, "plugin": PLUGIN_FILE}

VISE_VERSION = "0.6.2"
VISE_ASSET = "VISE-Runner-Bundle-%s-windows-x64.zip" % VISE_VERSION
# The public release asset (design 7.3.6 pins.vise); packaging/pins.json, when present, has the last word.
VISE_PIN = {
    "version": VISE_VERSION,
    "url": "https://github.com/letilav0/VISE/releases/download/v%s/%s" % (VISE_VERSION, VISE_ASSET),
    "sha256": "55b56d9967b983a8c5e0f09a433e051b9914887eb33e6e427603b5f421fc5cb2",
    "bytes": 6045432,
}
VISE_ALLOWED_HOSTS = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")
# Kept from the bundle (paths inside its top folder); nothing else of it is unpacked.
VISE_KEPT = ("xinput1_4.dll", "vise_core.dll", "profiles/1.0.2.1.json", "profiles/natives.1.0.2.1.json",
             "licenses/VISE.txt", "licenses/vicehook.txt", "licenses/Luau.txt")
VISE_SUMS = "SHA256SUMS.txt"
VISE_RECORD = "rbench-vise.json"
VISE_INI_NAME = "vise.ini"
# The largest file rbench keeps from the bundle (vise_core.dll is about 2 MB).
VISE_MEMBER_LIMIT = 64 << 20
# rbench's vise.ini for benchmark runs. VISE's own default switches the DX12 overlay on and wraps the game's save
# interface; providers.hook_state calls a run with either inert. Only [vise] keys VISE documents.
VISE_INI = (
    "; vise.ini written by rbench for benchmark runs (the bundle's own vise.ini is not used).\n"
    "[vise]\n"
    "enable_overlay = false\n"
    "enable_save_blob = false\n"
    "enable_plugin_watch = false\n"
    "enable_luau_watch = false\n"
    "game_tick = frame\n"
    "tick_hz = 60\n"
    "poll_interval_ms = 25\n"
    "log_level = info\n"
    "stop_game_watchdog = false\n"
    "profiles_dir = profiles\n"
    "plugins_dir = plugins\n"
    "scripts_dir = scripts\n"
)

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_BUSY_RETRY_S = 10.0


class VendorError(Exception):
    pass


class HookPackError(VendorError):
    pass


# ---------------------------------------------------------------- small helpers

def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _paths_module():
    try:
        from . import paths
    except ImportError:
        return None
    return paths


def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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


def _safe_relative(name):
    """True for a plain relative path with forward slashes that stays inside its folder."""
    if not isinstance(name, str) or not name or "\\" in name or name.startswith("/") or ":" in name:
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


def vendor_root(cfg):
    """<data>\\vendor: paths.vendor_dir (design 7.3.1) when that module exists, else the work folder's."""
    paths = _paths_module()
    if paths is not None and hasattr(paths, "vendor_dir"):
        return paths.vendor_dir(cfg)
    return config.vendor_dir(cfg)


# ---------------------------------------------------------------- the hook pack

def hook_pack_dir(cfg=None, environ=None):
    """The hook pack's folder: the setting hook_pack_dir, else RBENCH_HOOK_PACK, else <install>\\hookpack when the
    launcher started rbench, else hookpack\\ beside the rbench package (a checkout)."""
    environ = os.environ if environ is None else environ
    configured = (cfg or {}).get("hook_pack_dir")
    if isinstance(configured, str) and configured.strip():
        return os.path.normpath(configured.strip())
    override = (environ.get(HOOK_PACK_ENV) or "").strip()
    if override:
        return os.path.normpath(os.path.abspath(override))
    paths = _paths_module()
    install = None
    if paths is not None and hasattr(paths, "install_root"):
        try:
            install = paths.install_root(environ)
        except TypeError:
            install = paths.install_root()
    else:
        launcher = (environ.get(LAUNCHER_ENV) or "").strip()
        if launcher and os.path.isabs(launcher) and launcher.lower().endswith(".exe"):
            install = os.path.dirname(os.path.normpath(launcher))
    if install:
        return os.path.join(install, HOOK_PACK_FOLDER)
    root = paths.app_root() if paths is not None and hasattr(paths, "app_root") else config.repo_dir()
    return os.path.join(root, HOOK_PACK_FOLDER)


def hook_pack_files(cfg=None):
    """{"hook", "natives", "plugin", "manifest"}: absolute paths of the files a run uses."""
    folder = hook_pack_dir(cfg)
    files = {role: os.path.join(folder, *name.split("/")) for role, name in STAGED_FILES.items()}
    files["manifest"] = os.path.join(folder, MANIFEST_NAME)
    return files


def read_hook_pack_manifest(folder):
    """hook-pack.json of a pack folder, checked for shape (design 7.3.6). Raises HookPackError."""
    path = os.path.join(folder, MANIFEST_NAME)
    if not os.path.isfile(path):
        raise HookPackError("the hook pack is missing: %s does not exist (it comes with rbench's installer; in a "
                            "checkout unpack hook-pack-<n>.zip into %s, or name its folder with %s)"
                            % (path, folder, HOOK_PACK_ENV))
    try:
        with open(path, "r", encoding="utf-8") as handle:
            manifest = json.load(handle)
    except (OSError, ValueError) as error:
        raise HookPackError("%s cannot be read: %s" % (path, error))
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        raise HookPackError("%s is not a hook-pack record (schema %r, expected %r)" % (
            path, manifest.get("schema") if isinstance(manifest, dict) else None, MANIFEST_SCHEMA))
    version = manifest.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise HookPackError("%s: version must be a positive whole number, not %r" % (path, version))
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise HookPackError("%s lists no files" % path)
    for name, entry in files.items():
        if not _safe_relative(name):
            raise HookPackError("%s: %r is not a plain relative path inside the pack" % (path, name))
        if (not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str)
                or not _HEX64.match(entry["sha256"].lower())
                or not isinstance(entry.get("bytes"), int) or isinstance(entry.get("bytes"), bool)
                or entry["bytes"] < 0):
            raise HookPackError("%s: the entry of %s needs sha256 (64 hex digits) and bytes" % (path, name))
    for section, key, expected in (("natives", "file", NATIVES_FILE), ("plugin", "file", PLUGIN_FILE)):
        given = (manifest.get(section) or {}).get(key) if isinstance(manifest.get(section), dict) else None
        if given is not None and given != expected:
            raise HookPackError("%s: %s.%s is %r; rbench stages %r" % (path, section, key, given, expected))
    return manifest


def _pinned_hook_pack():
    """The release's hook-pack pin from rbench.pins (WP-J), or None in a checkout without it. A pin that is still
    pending, names no files, or says "pinned": false is no pin either (packaging/pins.json before the hook pack's
    first CI release; the bundled.json of a local build_dist image, which lists the pack's own files)."""
    try:
        from . import pins
    except ImportError:
        return None
    try:
        loaded = pins.load()
    except Exception:                   # another owner's module: no pins is "not pinned", not a crash
        return None
    entry = loaded.get("hook_pack") if isinstance(loaded, dict) else None
    if not isinstance(entry, dict) or entry.get("pending") or not isinstance(entry.get("files"), dict):
        return None
    if entry.get("pinned") is False:
        return None
    return entry


def verify_hook_pack(cfg=None):
    """Check the hook pack: every file hook-pack.json lists (sha256 and size), the three files a run stages, and
    the release pins when rbench.pins has them.

    Returns {"ok", "version", "folder", "files": {name: {"sha256", "bytes", "ok"}}, "problems": [sentences],
    "pinned", "commits": {"shvi", "plugin"}}. Problems name the file."""
    folder = hook_pack_dir(cfg)
    result = {"ok": False, "version": None, "folder": folder, "files": {}, "problems": [], "pinned": False,
              "commits": {"shvi": None, "plugin": None}}
    try:
        manifest = read_hook_pack_manifest(folder)
    except HookPackError as error:
        result["problems"].append(str(error))
        return result
    result["version"] = manifest["version"]
    for section in ("shvi", "plugin"):
        block = manifest.get(section)
        if isinstance(block, dict) and isinstance(block.get("commit"), str):
            result["commits"][section] = block["commit"]
    problems = result["problems"]
    for name in sorted(manifest["files"]):
        listed = manifest["files"][name]
        path = os.path.join(folder, *name.split("/"))
        entry = {"sha256": None, "bytes": None, "ok": False}
        result["files"][name] = entry
        if not os.path.isfile(path):
            problems.append("%s: the file is missing from the hook pack (%s)" % (name, path))
            continue
        entry["bytes"] = os.path.getsize(path)
        entry["sha256"] = file_sha256(path)
        if entry["bytes"] != listed["bytes"]:
            problems.append("%s: %d bytes, hook-pack.json says %d (the file was changed)"
                            % (name, entry["bytes"], listed["bytes"]))
        elif entry["sha256"] != listed["sha256"].lower():
            problems.append("%s: its sha256 differs from hook-pack.json (the file was changed)" % name)
        else:
            entry["ok"] = True
    for name in STAGED_FILES.values():
        if name not in manifest["files"]:
            problems.append("%s: hook-pack.json does not list the file a run needs" % name)
    pinned = _pinned_hook_pack()
    if pinned is not None:
        result["pinned"] = True
        if pinned.get("version") is not None and pinned.get("version") != manifest["version"]:
            problems.append("the hook pack is version %s; this rbench was released with version %s"
                            % (manifest["version"], pinned.get("version")))
        pinned_files = pinned.get("files") if isinstance(pinned.get("files"), dict) else {}
        for name, entry in sorted(pinned_files.items()):
            want = entry.get("sha256") if isinstance(entry, dict) else entry
            have = result["files"].get(name, {}).get("sha256")
            if not isinstance(want, str):
                continue
            if have is None:
                problems.append("%s: the release pins it, but the hook pack does not have it" % name)
            elif have != want.lower():
                problems.append("%s: differs from the file this rbench release pinned" % name)
    result["ok"] = not problems
    return result


# ---------------------------------------------------------------- VISE on demand

def vise_pin(cfg=None):
    """{version, url, sha256, bytes} of the VISE Runner Bundle: packaging pins (rbench.pins "vise") when they are
    there, else the built-in pin."""
    pin = dict(VISE_PIN)
    try:
        from . import pins
        loaded = pins.load()
        entry = loaded.get("vise") if isinstance(loaded, dict) else None
        if isinstance(entry, dict) and entry.get("sha256") and entry.get("url"):
            pin.update({key: entry[key] for key in ("version", "url", "sha256", "bytes") if key in entry})
    except Exception:                   # no pins module, or no usable entry: the built-in pin
        pass
    return pin


def vise_dir(cfg, version=None):
    """<data>\\vendor\\vise\\<version>."""
    return os.path.join(vendor_root(cfg), "vise", version or vise_pin(cfg)["version"])


def _parse_sums(text):
    """{path: sha256} from SHA256SUMS.txt lines "<sha256>  <path>" (or "<sha256> *<path>")."""
    sums = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.match(r"^([0-9A-Fa-f]{64}) [ *]?(.+)$", line)
        if match:
            sums[match.group(2).strip().replace("\\", "/")] = match.group(1).lower()
    return sums


def vise_status(cfg):
    """Is the VISE fallback installed and intact? Reads only.

    Returns {"installed", "verified", "version", "dir", "files": {name: {"sha256", "ok"}}, "problems",
    "url", "sha256"} (the pin of the bundle the install came from)."""
    pin = vise_pin(cfg)
    folder = vise_dir(cfg, pin["version"])
    status = {"installed": False, "verified": False, "version": pin["version"], "dir": folder, "files": {},
              "problems": [], "url": pin["url"], "sha256": pin["sha256"]}
    record_path = os.path.join(folder, VISE_RECORD)
    if not os.path.isfile(record_path):
        status["problems"].append("VISE %s is not installed (%s)" % (pin["version"], folder))
        return status
    status["installed"] = True
    try:
        with open(os.path.join(folder, VISE_SUMS), "r", encoding="utf-8") as handle:
            sums = _parse_sums(handle.read())
    except OSError as error:
        status["problems"].append("VISE's %s cannot be read: %s" % (VISE_SUMS, error))
        return status
    expected = {name: sums.get(name) for name in VISE_KEPT}
    expected[VISE_INI_NAME] = hashlib.sha256(VISE_INI.encode("utf-8")).hexdigest()
    for name, want in sorted(expected.items()):
        path = os.path.join(folder, *name.split("/"))
        entry = {"sha256": None, "ok": False}
        status["files"][name] = entry
        if want is None:
            status["problems"].append("VISE's %s lists no %s" % (VISE_SUMS, name))
            continue
        if not os.path.isfile(path):
            status["problems"].append("VISE's %s is missing (%s)" % (name, path))
            continue
        entry["sha256"] = file_sha256(path)
        entry["ok"] = entry["sha256"] == want
        if not entry["ok"]:
            status["problems"].append("VISE's %s differs from the bundle's %s" % (name, VISE_SUMS))
    status["verified"] = not status["problems"]
    return status


def _bundle_prefix(names):
    """The bundle's top folder ("VISE-Runner-Bundle-<version>-windows-x64/"), or "" for a flat zip."""
    tops = {name.split("/", 1)[0] + "/" for name in names if "/" in name}
    if len(tops) == 1 and all(name.startswith(next(iter(tops))) for name in names):
        return next(iter(tops))
    return ""


def _cancelled(cancel):
    if cancel is None:
        return False
    is_set = getattr(cancel, "is_set", None)
    return bool(is_set() if is_set is not None else cancel())


def _extract(archive, member, target, limit=VISE_MEMBER_LIMIT):
    """Write one zip member (a name rbench chose, never one read from the zip) to target, at most limit bytes."""
    try:
        info = archive.getinfo(member)
    except KeyError:
        raise VendorError("the VISE bundle has no %s" % member)
    if info.file_size > limit:
        raise VendorError("the VISE bundle's %s is larger than %d bytes" % (member, limit))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with archive.open(info) as source, open(target, "wb") as handle:
        data = source.read(limit + 1)
        if len(data) > limit:
            raise VendorError("the VISE bundle's %s is larger than %d bytes" % (member, limit))
        handle.write(data)


def install_vise(cfg, progress=None, cancel=None, download=None):
    """Download the pinned VISE Runner Bundle (only on the user's request), check it, and keep the files rbench
    stages in vendor\\vise\\<version>. download replaces fetch.download (tests). cancel is a threading.Event
    (or a callable). Returns vise_status()."""
    pin = vise_pin(cfg)
    if not pin.get("sha256"):
        raise VendorError("the VISE pin has no sha256: refusing to download an unchecked file")
    if download is None:
        from . import fetch
        download = fetch.download
    final = vise_dir(cfg, pin["version"])
    parent = os.path.dirname(final)
    os.makedirs(parent, exist_ok=True)
    work = os.path.join(parent, ".install-%s" % secrets.token_hex(4))
    staged = os.path.join(work, "files")
    try:
        os.makedirs(staged)
        fetched = download(pin["url"], work, expected_size=pin.get("bytes"), expected_sha256=pin["sha256"],
                           allowed_hosts=VISE_ALLOWED_HOSTS, progress=progress, cancel=cancel)
        zip_path = fetched["path"] if isinstance(fetched, dict) else fetched
        if file_sha256(zip_path) != pin["sha256"].lower():
            raise VendorError("the downloaded VISE bundle does not match its pin")
        try:
            archive = zipfile.ZipFile(zip_path)
        except (OSError, zipfile.BadZipFile) as error:
            raise VendorError("the VISE bundle cannot be opened: %s" % error)
        with archive:
            names = [info.filename for info in archive.infolist() if not info.filename.endswith("/")]
            prefix = _bundle_prefix(names)
            _extract(archive, prefix + VISE_SUMS, os.path.join(staged, VISE_SUMS), 1 << 20)
            with open(os.path.join(staged, VISE_SUMS), "r", encoding="utf-8") as handle:
                sums = _parse_sums(handle.read())
            for name in VISE_KEPT:
                if _cancelled(cancel):
                    raise VendorError("cancelled")
                if name not in sums:
                    raise VendorError("the VISE bundle's %s lists no %s" % (VISE_SUMS, name))
                target = os.path.join(staged, *name.split("/"))
                _extract(archive, prefix + name, target)
                if file_sha256(target) != sums[name]:
                    raise VendorError("VISE's %s differs from the bundle's %s" % (name, VISE_SUMS))
        with open(os.path.join(staged, VISE_INI_NAME), "w", encoding="utf-8", newline="\n") as handle:
            handle.write(VISE_INI)
        record = {"schema": "rbench-vise-1", "version": pin["version"], "url": pin["url"], "sha256": pin["sha256"],
                  "installed_utc": _utc_now(), "kept": list(VISE_KEPT), "vise_ini": "written by rbench"}
        with open(os.path.join(staged, VISE_RECORD), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(record, handle, indent=1)
            handle.write("\n")
        if os.path.isdir(final):
            old = final + ".old-%s" % secrets.token_hex(4)
            _retry_busy(os.rename, final, old)
            try:
                _retry_busy(os.rename, staged, final)
            except OSError:
                _retry_busy(os.rename, old, final)
                raise
            _remove_tree(old)
        else:
            _retry_busy(os.rename, staged, final)
    finally:
        _remove_tree(work)
    return vise_status(cfg)


# ---------------------------------------------------------------- what a run records

def run_record(cfg, provider="shvi"):
    """The hook-pack part of run.json (design 7.3.3b): {"hook_pack": version, "hook_sha256", "plugin_sha256",
    "natives_sha256", "provider"}, from the verified files. Raises HookPackError when the pack does not verify."""
    checked = verify_hook_pack(cfg)
    if not checked["ok"]:
        raise HookPackError("; ".join(checked["problems"]))
    files = checked["files"]
    record = {"hook_pack": checked["version"], "hook_sha256": files[HOOK_FILE]["sha256"],
              "plugin_sha256": files[PLUGIN_FILE]["sha256"], "natives_sha256": files[NATIVES_FILE]["sha256"],
              "provider": provider}
    if provider == "vise":
        core = os.path.join(vise_dir(cfg), "vise_core.dll")
        natives = os.path.join(vise_dir(cfg), "profiles", "natives.1.0.2.1.json")
        record["hook_sha256"] = file_sha256(core) if os.path.isfile(core) else None
        record["natives_sha256"] = file_sha256(natives) if os.path.isfile(natives) else None
    return record


# ---------------------------------------------------------------- the older entry points

def verify_vendor(cfg):
    """The older check's form (a list of problems), for callers that predate verify_hook_pack."""
    return list(verify_hook_pack(cfg)["problems"])


def setup_vendor(cfg, force=False):
    """The older setup step: there is nothing to copy any more; the hook pack is checked. Returns
    {"files": [names], "version"}; raises VendorError with the problems when the pack does not verify."""
    checked = verify_hook_pack(cfg)
    if not checked["ok"]:
        raise VendorError("; ".join(checked["problems"]))
    return {"files": sorted(checked["files"]), "version": checked["version"], "hook_pack": checked}
