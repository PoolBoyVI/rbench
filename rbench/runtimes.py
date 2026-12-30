# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The pinned runtimes a runner needs beside the game: the Direct3D 12 Agility runtime (every graphics vendor),
DLSS and Streamline (NVIDIA cards only).

rbench downloads them on the user's yes, never bundles them, and stores each under
<library>\\runtimes\\<name>\\<version>\\ with the same bytes for every runner (fair, and recorded per run). The pins
are in rbench/runtimes.json (schema rbench-runtimes-1): source address, the only hosts each item may use, archive
and file SHA-256 values, and the Authenticode signer of its DLLs. An install downloads (fetch.download, with that
item's hosts), unpacks only the pinned files (unpack.extract_files), checks every file's SHA-256 and every DLL's
signer, and only then moves the folder into place; a failure or a cancel leaves no half-made folder and no .part
file. Runtime archives are not kept after a successful install.

<library>\\runtimes\\runtimes.json records what was installed and verified (relative names only, no paths), so the
status needs no re-hash: a file whose size or modification time changed since its verification counts as not
verified until verify_runtimes() hashes it again.

What is needed follows the graphics vendor of winutil.gpu_info() (WP-D): DLSS and Streamline are skipped on any
card that is not NVIDIA (including when the vendor cannot be told).

A runner works only with the version of the Direct3D 12 runtime that its program asks for (D3D12SDKVersion). The pins'
"items" are what the setup offers and every runner may use. Their "further" versions are pinned and checked the same
way, but only a runner that asks for one makes rbench download it, when it is added (library.take_runtime): no status,
no setup step and no "verify" speaks of them.

    runtimes_status(cfg)                    -> {name: {needed, installed, verified, version, ...}}
    install_runtimes(cfg, names, progress, cancel)   (also "download again" after a failed verify)
    install_task(cfg, names, progress, cancel)       the same as a task, which fails when a runtime fails
    verify_runtimes(cfg)                    -> {name: {installed, verified, problems, ...}}
    runtime_paths(cfg)                      -> {d3d12_dir, dlss_dir, streamline_dir} (None when not needed or absent)
    further(pins)                           -> {D3D12SDKVersion: item}, the further Direct3D 12 runtimes
    further_words(cfg, asked, sure)         what the user reads before one of them is downloaded
    install_further(cfg, sdk, progress, cancel, agreed)      -> (its folder, its item), None: the user has to agree

Before the user's yes (setup step 3, design 3.13): what to show for each item.

    license_text(name)                      -> {texts: {file: text}, ...}: a licence that is a file of its own
                                               (DLSS), read into memory and checked against its pin
    download_sizes(names)                   -> {name: {bytes, source, detail}}: from the pins, else the server (HEAD)

Standard library only.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import urllib.parse
from datetime import datetime, timezone

from . import events, fetch, fileio, paths, unpack

PINS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runtimes.json")
SCHEMA = "rbench-runtimes-1"
STATE_SCHEMA = "rbench-runtimes-state-1"
STATE_FILE = "runtimes.json"
# The hosts any runtime may name (design 3.6-3.8): Microsoft's NuGet feed, GitHub and GitHub's content hosts.
ALLOWED_HOSTS = ("api.nuget.org", "github.com", "raw.githubusercontent.com", "media.githubusercontent.com",
                 "release-assets.githubusercontent.com", "objects.githubusercontent.com")
VENDORS = ("any", "nvidia", "amd", "intel")
PATH_KEYS = {"d3d12": "d3d12_dir", "dlss": "dlss_dir", "streamline": "streamline_dir"}
# Never a source of a runtime (design 3.6-3.8): the unofficial frame-generation packages, and no FidelityFX or XeSS
# runtime at all. check_pins() refuses an item whose name, label, addresses or files mention one of them.
NEVER_SOURCES = ("sdli1995/dlssg_for_sm86", "dashdogy/mfg-unlocker")
_NEVER_WORDS = re.compile(r"(?i)fidelityfx|(?<![a-z])(?:lib)?xess(?![a-z])|amd_fidelity|ffx_")
_HEX64 = re.compile(r"^[0-9A-Fa-f]{64}$")
_PLAIN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
# A further Direct3D 12 runtime. Never a preview ("1.721.0-preview"): it works only in Windows' developer mode.
_SDK_VERSION = re.compile(r"^1\.([0-9]{3})\.[0-9]+$")
_further_lock = threading.Lock()                # two runners that are added at once do not both download it


class PinError(Exception):
    """rbench/runtimes.json breaks a rule; nothing is downloaded with it."""


class RuntimeVerifyError(Exception):
    """A downloaded or installed runtime file is not the pinned one (hash or signer)."""


class InstallError(Exception):
    """A runtime could not be installed; str() says which and why."""


# ---------------------------------------------------------------- pins

def _https_host(address):
    parts = urllib.parse.urlsplit(address)
    return parts.scheme == "https" and (parts.hostname or "").lower()


def check_pins(pins):
    """Raise PinError unless pins follow the rules: known schema; per item a version, known vendors, either an
    archive url (with its sha256) or a base, hosts only from ALLOWED_HOSTS, its addresses HTTPS on its own hosts,
    nothing from NEVER_SOURCES and no FidelityFX or XeSS file, and files with safe relative paths, plain unique
    names and SHA-256 values. A further item is another released version of the Direct3D 12 runtime, named by its
    number, with the hosts, the signer and the licence of the first one."""
    if not isinstance(pins, dict) or pins.get("schema") != SCHEMA:
        raise PinError("runtimes.json: schema must be %s" % SCHEMA)
    items = pins.get("items")
    if not isinstance(items, dict) or not items:
        raise PinError("runtimes.json: no items")
    more, first = pins.get("further") or {}, items.get("d3d12") or {}
    for name, item in more.items():
        where, version = "runtimes.json item %s" % name, _SDK_VERSION.match(str(item.get("version")))
        if not version or name != "d3d12-%s" % version.group(1):
            raise PinError("%s: a further item is a released Direct3D 12 runtime, d3d12-<number>" % where)
        if str(first.get("version")).startswith("1.%s." % version.group(1)):
            raise PinError("%s: the setup has this version already" % where)
        if any(item.get(key) != first.get(key) for key in ("hosts", "vendors", "signer", "license")):
            raise PinError("%s: hosts, vendors, signer and licence must be those of d3d12" % where)
        if not isinstance(item.get("archive_bytes"), int):
            raise PinError("%s: no archive_bytes, which the user reads before the download" % where)
    for name, item in list(items.items()) + list(more.items()):
        where = "runtimes.json item %s" % name
        if not re.match(r"^[a-z0-9-]{1,24}$", name):
            raise PinError("%s: not a plain item name" % where)
        if not isinstance(item.get("version"), str) or not item["version"]:
            raise PinError("%s: no version" % where)
        vendors = item.get("vendors")
        if not vendors or any(vendor not in VENDORS for vendor in vendors):
            raise PinError("%s: vendors must be some of %s" % (where, ", ".join(VENDORS)))
        hosts = item.get("hosts") or []
        if not hosts or any(host not in ALLOWED_HOSTS for host in hosts):
            raise PinError("%s: hosts must be some of %s" % (where, ", ".join(ALLOWED_HOSTS)))
        if bool(item.get("url")) == bool(item.get("base")):
            raise PinError("%s: give either an archive url or a base address" % where)
        source = item.get("url") or item.get("base")
        if _https_host(source) not in hosts:
            raise PinError("%s: %s is not an HTTPS address on the item's own hosts" % (where, source))
        licence = item.get("license") or {}
        for address in (source, licence.get("url")):
            if address and _https_host(address) not in ALLOWED_HOSTS:
                raise PinError("%s: %s is not an HTTPS address on an allowed host" % (where, address))
            if address and any(entry in address.lower() for entry in NEVER_SOURCES):
                raise PinError("%s: %s is a source rbench never uses" % (where, address))
        words = [name, str(item.get("label") or ""), str(source)] + [
            "%s %s" % (entry.get("path"), entry.get("name")) for entry in item.get("files") or []]
        if any(_NEVER_WORDS.search(text) for text in words):
            raise PinError("%s: rbench installs no FidelityFX or XeSS runtime" % where)
        if item.get("url") and not _HEX64.match(str(item.get("archive_sha256") or "")):
            raise PinError("%s: an archive needs its archive_sha256" % where)
        if item.get("base") and not item["base"].endswith("/"):
            raise PinError("%s: the base address must end with /" % where)
        files = item.get("files") or []
        if not files:
            raise PinError("%s: no files" % where)
        seen = set()
        for entry in files:
            path, plain = str(entry.get("path") or ""), str(entry.get("name") or "")
            if unpack.entry_problem(path) or "\\" in path:
                raise PinError("%s: unsafe file path %r" % (where, path))
            if not _PLAIN_NAME.match(plain) or plain.lower() == STATE_FILE or plain.casefold() in seen:
                raise PinError("%s: file name %r is not a plain, unique name" % (where, plain))
            seen.add(plain.casefold())
            if not _HEX64.match(str(entry.get("sha256") or "")):
                raise PinError("%s: %s has no SHA-256" % (where, plain))
    return pins


def load_pins(path=None):
    """The checked pins of rbench/runtimes.json (or another file, for tests)."""
    path = path or PINS_FILE
    try:
        with open(path, encoding="utf-8") as handle:
            pins = json.load(handle)
    except (OSError, ValueError) as error:
        raise PinError("runtimes.json cannot be read: %s" % error) from None
    return check_pins(pins)


# ---------------------------------------------------------------- where things are

def library_dir(cfg):
    """The library folder: paths.library_dir(cfg) (design 7.3.1): settings key library_dir, else
    <work_dir or data root>\\library."""
    return paths.library_dir(cfg)


def runtimes_dir(cfg):
    return os.path.join(library_dir(cfg), "runtimes")


def downloads_dir(cfg):
    return os.path.join(library_dir(cfg), "downloads")


def item_dir(cfg, name, item):
    return os.path.join(runtimes_dir(cfg), name, item["version"])


def gpu_vendor():
    """"nvidia" | "amd" | "intel" | "other" | "unknown" from winutil.gpu_info() (WP-D, design 7.3.5).
    gpu_info() does not raise: when DXGI cannot be read, or lists no hardware adapter, it answers vendor "other"
    with an "error"; that is "unknown" here, not a card known to be another vendor's."""
    try:
        from . import winutil
        info = winutil.gpu_info()
    except Exception:          # no DXGI answer, or winutil without gpu_info: say so, do not guess
        return "unknown"
    if info.get("error"):
        return "unknown"
    vendor = info.get("vendor")
    return vendor if vendor in ("nvidia", "amd", "intel", "other") else "unknown"


def needed(item, vendor):
    return "any" in item["vendors"] or vendor in item["vendors"]


def _not_needed_text(vendor):
    if vendor == "unknown":
        return "not needed: the graphics card's vendor could not be read, and this runtime is for NVIDIA cards only"
    return "not needed: the graphics card is %s, not NVIDIA" % {"amd": "AMD", "intel": "Intel"}.get(vendor, "not NVIDIA")


# ---------------------------------------------------------------- state

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _state_path(cfg):
    return os.path.join(runtimes_dir(cfg), STATE_FILE)


def _read_state(cfg):
    try:
        with open(_state_path(cfg), encoding="utf-8") as handle:
            state = json.load(handle)
        if isinstance(state, dict) and state.get("schema") == STATE_SCHEMA and isinstance(state.get("items"), dict):
            return state
    except (OSError, ValueError):
        pass
    return {"schema": STATE_SCHEMA, "items": {}}


def _write_state(cfg, state):
    path = _state_path(cfg)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = "%s.%s.tmp" % (path, secrets.token_hex(4))
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)
    fileio.replace(temporary, path)         # the page may read the file at this moment


def _stamp(path):
    info = os.stat(path)
    return [info.st_size, info.st_mtime_ns]


# ---------------------------------------------------------------- checks

def check_file(path, entry, signer):
    """Problems of one runtime file (empty list: it is the pinned file): SHA-256, and for a DLL a valid
    Authenticode signature by `signer` when the item names one."""
    if not os.path.isfile(path):
        return ["%s is missing" % entry["name"]]
    problems = []
    got = fetch.sha256_file(path)
    if got != entry["sha256"].lower():
        problems.append("%s has SHA-256 %s, %s was expected" % (entry["name"], got, entry["sha256"].lower()))
    elif signer and entry["name"].lower().endswith(".dll"):
        found = fetch.signer_of(path)
        if found["status"] != "valid":
            problems.append("%s has no valid signature (%s)" % (entry["name"], found["status"]))
        elif found["signer"] != signer:
            problems.append("%s is signed by %s, not by %s" % (entry["name"], found["signer"], signer))
    return problems


def _check_folder(folder, item):
    problems = []
    for entry in item["files"]:
        problems += check_file(os.path.join(folder, entry["name"]), entry, item.get("signer"))
    return problems


def _record(folder, item):
    return {"version": item["version"], "verified_utc": _now(),
            "files": {entry["name"]: {"sha256": entry["sha256"].lower(),
                                      "stamp": _stamp(os.path.join(folder, entry["name"]))}
                      for entry in item["files"]}}


def _recorded_ok(folder, item, record):
    """True when the state says this folder was verified and no file changed since (size and time)."""
    if not record or record.get("version") != item["version"]:
        return False
    files = record.get("files") or {}
    for entry in item["files"]:
        known = files.get(entry["name"])
        path = os.path.join(folder, entry["name"])
        if not known or known.get("sha256") != entry["sha256"].lower() or not os.path.isfile(path):
            return False
        if known.get("stamp") != _stamp(path):
            return False
    return True


# ---------------------------------------------------------------- public API (design 7.3.5)

def runtimes_status(cfg, pins=None, vendor=None):
    """Per item: {name, label, version, needed (by the graphics vendor), installed (all files present), verified
    (verified and unchanged since), vendor, path, hosts, source, license, bytes (download size when pinned),
    detail (a plain sentence)}. Hashes nothing; verify_runtimes() does."""
    pins = pins or load_pins()
    vendor = vendor or gpu_vendor()
    state = _read_state(cfg)
    result = {}
    for name, item in pins["items"].items():
        folder = item_dir(cfg, name, item)
        installed = all(os.path.isfile(os.path.join(folder, entry["name"])) for entry in item["files"])
        verified = installed and _recorded_ok(folder, item, state["items"].get(name))
        is_needed = needed(item, vendor)
        if not is_needed:
            detail = _not_needed_text(vendor)
        elif verified:
            detail = "verified %s" % events.utc_words(state["items"][name].get("verified_utc", ""))
        elif installed:
            detail = "changed or not verified since it was installed: verify it, or download it again"
        else:
            detail = "not installed"
        size = item.get("archive_bytes") if item.get("url") else (
            sum(entry["bytes"] for entry in item["files"]) if all("bytes" in entry for entry in item["files"]) else None)
        result[name] = {"name": name, "label": item.get("label", name), "version": item["version"],
                        "needed": is_needed, "installed": installed, "verified": bool(verified), "vendor": vendor,
                        "path": folder if installed else None, "hosts": list(item["hosts"]),
                        "source": item.get("url") or item.get("base"), "license": item.get("license"),
                        "bytes": size, "signer": item.get("signer"), "detail": detail}
    return result


def verify_runtimes(cfg, pins=None, vendor=None):
    """Hash every installed runtime file and check its DLLs' signer. Per item: {installed, verified, problems,
    version, needed}. The state records each verified folder, so runtimes_status() can trust it until a file
    changes."""
    pins = pins or load_pins()
    vendor = vendor or gpu_vendor()
    state = _read_state(cfg)
    result = {}
    for name, item in pins["items"].items():
        folder = item_dir(cfg, name, item)
        present = [entry for entry in item["files"] if os.path.isfile(os.path.join(folder, entry["name"]))]
        if not present:
            state["items"].pop(name, None)
            result[name] = {"installed": False, "verified": False, "problems": ["not installed"],
                            "version": item["version"], "needed": needed(item, vendor)}
            continue
        problems = _check_folder(folder, item)
        if problems:
            state["items"].pop(name, None)
        else:
            state["items"][name] = _record(folder, item)
        result[name] = {"installed": len(present) == len(item["files"]), "verified": not problems,
                        "problems": problems, "version": item["version"], "needed": needed(item, vendor)}
    _write_state(cfg, state)
    return result


def _item(pins, name):
    try:
        return pins["items"][name]
    except KeyError:
        raise ValueError("unknown runtime %r (known: %s)" % (name, ", ".join(pins["items"]))) from None


def license_text(name, pins=None, cancel=None, timeout=fetch.TIMEOUT_S):
    """The licence of runtime `name`, to show before its download (design 3.7: the DLSS licence is shown before the
    download; 3.13 step 3).

    Returns {name, label, license (the pin's licence record), texts: {file name: text}, detail}. When the item is
    downloaded file by file (DLSS) and its licence files are among its pinned files, each is read into memory from
    the item's own hosts and must have its pinned SHA-256 (nothing is written to disk). When the licence comes
    inside the item's archive (D3D12, Streamline), nothing is downloaded: texts is empty and detail says where the
    licence is. Raises fetch's errors (HostRefused, HttpError, NetworkError, Cancelled) and RuntimeVerifyError for a
    licence file that is not the pinned one."""
    pins = pins or load_pins()
    item = _item(pins, name)
    licence = dict(item.get("license") or {})
    named = [str(file_name) for file_name in licence.get("files") or []]
    entries = [entry for entry in item["files"] if entry["name"] in named]
    result = {"name": name, "label": item.get("label", name), "license": licence, "texts": {}, "detail": None}
    if not item.get("base") or not entries:
        where = (" and online at %s" % licence["url"]) if licence.get("url") else ""
        result["detail"] = ("the licence (%s) comes inside the download; it is kept beside the runtime%s"
                            % (", ".join(named) or "no file named", where))
        return result
    for entry in entries:
        address = item["base"] + urllib.parse.quote(entry["path"])
        limit = int(entry["bytes"]) if entry.get("bytes") else 1 << 20
        data = fetch.get_bytes(address, item["hosts"], max_bytes=limit, timeout=timeout, cancel=cancel)
        got = hashlib.sha256(data).hexdigest()
        if got != entry["sha256"].lower():
            raise RuntimeVerifyError("%s from %s has SHA-256 %s, %s was expected; it is not shown"
                                     % (entry["name"], fetch.strip_query(address), got, entry["sha256"].lower()))
        result["texts"][entry["name"]] = data.decode("utf-8", "replace").lstrip("\ufeff")
    result["detail"] = "read from %s and checked against its pinned SHA-256" % item["hosts"][0]
    return result


def _head_size(address, hosts, timeout, cancel):
    """(bytes, problem): the Content-Length a HEAD request gets for address under hosts, redirects included."""
    try:
        response = fetch.request(address, hosts, method="HEAD", timeout=timeout, cancel=cancel)
    except fetch.Cancelled:
        raise
    except fetch.FetchError as error:
        return None, str(error)
    try:
        length = response.header("content-length", "")
        if response.status != 200:
            return None, "the server answered %d for %s" % (response.status, fetch.strip_query(address))
        if not str(length).strip().isdigit():
            return None, "the server does not say how large %s is" % fetch.strip_query(address)
        return int(length), None
    finally:
        response.close()


def download_sizes(names=None, pins=None, cancel=None, timeout=fetch.TIMEOUT_S):
    """What each runtime's download weighs, for the confirm of setup step 3 (design 3.13: "size from the server"):
    {name: {bytes, source: "pins" | "server" | None, detail}}. A size the pins carry is used as it is (the download
    is checked against it); otherwise one HEAD request per address, under the item's own hosts, so nothing is
    downloaded. A failed request gives bytes None and the reason; only a cancel raises (fetch.Cancelled).
    names None: every item."""
    pins = pins or load_pins()
    names = list(names) if names else list(pins["items"])
    result = {}
    for name in names:
        item = _item(pins, name)
        fetch.check_cancel(cancel)
        if item.get("url"):
            if item.get("archive_bytes"):
                result[name] = {"bytes": int(item["archive_bytes"]), "source": "pins", "detail": None}
                continue
            size, problem = _head_size(item["url"], item["hosts"], timeout, cancel)
        else:
            if all(entry.get("bytes") for entry in item["files"]):
                result[name] = {"bytes": sum(int(entry["bytes"]) for entry in item["files"]), "source": "pins",
                                "detail": None}
                continue
            size, problem = 0, None
            for entry in item["files"]:
                if entry.get("bytes"):
                    size += int(entry["bytes"])
                    continue
                part, problem = _head_size(item["base"] + urllib.parse.quote(entry["path"]), item["hosts"], timeout,
                                           cancel)
                if part is None:
                    size = None
                    break
                size += part
        result[name] = {"bytes": size, "source": "server" if size is not None else None, "detail": problem}
    return result


def runtime_paths(cfg, pins=None, vendor=None):
    """{d3d12_dir, dlss_dir, streamline_dir}: the folder of each runtime when it is needed by this PC's graphics
    vendor and installed, else None. (The preflight says what is missing; runtimes_status() has the detail.)"""
    status = runtimes_status(cfg, pins, vendor)
    paths = {key: None for key in PATH_KEYS.values()}
    for name, info in status.items():
        key = PATH_KEYS.get(name, "%s_dir" % name)
        paths[key] = info["path"] if info["needed"] and info["installed"] else None
    return paths


class _Progress:
    """Forwards download and unpack progress as task_progress fields, with a line naming the item."""

    def __init__(self, progress, name, label):
        self.progress = progress
        self.line = "%s: %s" % (name, label)

    def say(self, text):
        if self.progress is not None:
            self.progress(line="%s: %s" % (self.line, text))

    def __call__(self, **fields):
        if self.progress is not None:
            self.progress(**fields)


def _swap_in(staging, folder):
    """Move the checked staging folder into place; an older folder of the same version goes first."""
    old = None
    if os.path.lexists(folder):
        old = "%s.old-%s" % (folder, secrets.token_hex(4))
        os.replace(folder, old)
    try:
        os.replace(staging, folder)
    except OSError:
        if old:
            os.replace(old, folder)
        raise
    if old:
        shutil.rmtree(old, ignore_errors=True)


def _install_item(cfg, name, item, progress=None, cancel=None):
    folder = item_dir(cfg, name, item)
    parent = os.path.dirname(folder)
    os.makedirs(parent, exist_ok=True)
    staging = os.path.join(parent, ".staging-%s" % secrets.token_hex(6))
    os.makedirs(staging)
    archive = None
    chains = []
    report = _Progress(progress, name, item.get("label", name))
    try:
        if item.get("url"):
            report.say("downloading %s" % item["url"])
            got = fetch.download(item["url"], downloads_dir(cfg), expected_size=item.get("archive_bytes"),
                                 expected_sha256=item["archive_sha256"], allowed_hosts=item["hosts"],
                                 progress=report, cancel=cancel)
            chains.append(got["chain"])
            archive = got["path"]
            report.say("unpacking %d file(s)" % len(item["files"]))
            unpack.extract_files(archive, {entry["path"]: entry["name"] for entry in item["files"]}, staging,
                                 cancel=cancel)
        else:
            for entry in item["files"]:
                address = item["base"] + urllib.parse.quote(entry["path"])
                report.say("downloading %s" % address)
                got = fetch.download(address, staging, expected_size=entry.get("bytes"),
                                     expected_sha256=entry["sha256"], allowed_hosts=item["hosts"], progress=report,
                                     cancel=cancel, name=entry["name"])
                chains.append(got["chain"])
        fetch.check_cancel(cancel)
        report.say("checking hashes and signatures")
        problems = _check_folder(staging, item)
        if problems:
            raise RuntimeVerifyError("; ".join(problems))
        record = _record(staging, item)
        fetch.check_cancel(cancel)
        _swap_in(staging, folder)
        # The stamps were taken in the staging folder; a folder rename keeps sizes and times.
        state = _read_state(cfg)
        state["items"][name] = record
        _write_state(cfg, state)
        report.say("installed and verified")
        return {"status": "installed", "version": item["version"], "path": folder, "chains": chains,
                "message": "%s %s installed and verified" % (item.get("label", name), item["version"])}
    finally:
        if archive:
            fetch.remove_quietly(archive)
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)


def install_task(cfg, names=None, progress=None, cancel=None):
    """install_runtimes for the window's download: when a runtime could not be installed the whole download has failed,
    with the reasons (InstallError). The others are installed all the same."""
    result = install_runtimes(cfg, names, progress=progress, cancel=cancel)
    failed = [item["message"] for item in result.values() if item["status"] == "failed"]
    if failed:
        raise InstallError("; ".join(failed))
    return result


def install_runtimes(cfg, names=None, progress=None, cancel=None, force=False, pins=None, vendor=None):
    """Download, check and install the named runtimes (None or empty: every one this PC needs). An item that is
    installed and verifies is left alone ("already") unless force; one that fails its verification is downloaded
    again. DLSS and Streamline are skipped when the graphics card is not NVIDIA.

    Returns {name: {status: installed | already | skipped | failed, message, version, path}}; an installed item
    also lists the redirect chains its downloads took ("chains", addresses without their query), so a supervised
    download can record them. A cancel stops at once, removes what the running item had written, and raises
    fetch.Cancelled."""
    pins = pins or load_pins()
    vendor = vendor or gpu_vendor()
    items = pins["items"]
    if not names:
        names = [name for name, item in items.items() if needed(item, vendor)]
    unknown = [name for name in names if name not in items]
    if unknown:
        raise ValueError("unknown runtime(s): %s (known: %s)" % (", ".join(unknown), ", ".join(items)))
    result = {}
    for name in names:
        item = items[name]
        fetch.check_cancel(cancel)
        if not needed(item, vendor):
            result[name] = {"status": "skipped", "message": _not_needed_text(vendor), "version": item["version"],
                            "path": None}
            continue
        folder = item_dir(cfg, name, item)
        if not force and os.path.isdir(folder) and not _check_folder(folder, item):
            state = _read_state(cfg)
            state["items"][name] = _record(folder, item)
            _write_state(cfg, state)
            result[name] = {"status": "already", "message": "%s %s is installed and verified"
                            % (item.get("label", name), item["version"]), "version": item["version"], "path": folder}
            continue
        try:
            result[name] = _install_item(cfg, name, item, progress, cancel)
        except fetch.Cancelled:
            raise
        except (fetch.FetchError, unpack.ArchiveError, RuntimeVerifyError, OSError, ValueError) as error:
            result[name] = {"status": "failed", "message": "%s: %s" % (item.get("label", name), error),
                            "version": item["version"], "path": None}
    return result


# ---------------------------------------------------------------- further Direct3D 12 runtimes

def further(pins=None):
    """{D3D12SDKVersion: item} of the further Direct3D 12 runtimes that rbench has pins for (1.621.0 is 621)."""
    return {int(name.rsplit("-", 1)[1]): item for name, item in ((pins or load_pins()).get("further") or {}).items()}


def further_words(cfg, asked=None, sure=False, pins=None):
    """What the user reads before he agrees to a further Direct3D 12 runtime: which, how large, from where and under
    which licence. asked: the version that the program asks for, None when nobody knows yet. sure: the program does not
    bring it. None when rbench would download nothing: it has what is asked for, or has no pins for it."""
    wanted = {"d3d12-%d" % sdk: item for sdk, item in sorted(further(pins).items()) if asked in (None, sdk)}
    missing = [item for item in runtimes_status(cfg, {"items": wanted}, "unknown").values() if not item["verified"]]
    if not missing:
        return None
    if asked is None:
        first = ("If the program needs another version of Microsoft's Direct3D 12 runtime than the setup's and does "
                 "not bring it, rbench downloads it too")
    else:
        first = "The program needs version %d of Microsoft's Direct3D 12 runtime%s rbench downloads it too" % (
            asked, " and does not bring it." if sure else ". If it does not bring it,")
    which = " or ".join("%s (%.1f MB)" % (item["version"], item["bytes"] / 1e6) for item in missing)
    return "%s: version %s from %s. Licence: %s." % (first, which, " and ".join(missing[0]["hosts"]),
                                                     missing[0]["license"]["name"])


def install_further(cfg, sdk, progress=None, cancel=None, pins=None, agreed=True):
    """(folder, item) of the Direct3D 12 runtime with this D3D12SDKVersion: downloaded and checked as the setup's
    runtimes are, or the one that is there, whose files are checked again. agreed: False when the user has not read of
    the download (further_words): then None is the answer where one is needed. InstallError says why it cannot be had;
    a cancel raises fetch.Cancelled and leaves nothing."""
    pins, name = pins or load_pins(), "d3d12-%d" % sdk
    mine = {"items": {name: pins["further"][name]}}
    while not _further_lock.acquire(timeout=0.2):
        fetch.check_cancel(cancel)
    try:
        # The words go by size and time. A file that is damaged all the same is forgotten here, and they come again.
        if not agreed and not (runtimes_status(cfg, mine, "unknown")[name]["installed"]
                               and verify_runtimes(cfg, mine, "unknown")[name]["verified"]):
            return None
        result = install_runtimes(cfg, [name], progress, cancel, pins=mine, vendor="unknown")[name]
    finally:
        _further_lock.release()
    if result["status"] == "failed":
        raise InstallError(result["message"])
    return result["path"], pins["further"][name]
