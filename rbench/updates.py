# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""rbench's own update check and, once the releases are signed, its in-app update (design 8.5).

The check (at most once a day and on "Check now"; api.py decides when, never during a run) makes two requests to
the project's GitHub page and nothing else, so it needs no API and meets no API rate limit:

    1. GET <project>/releases/latest, without following the redirect: the Location header names the newest
       release's tag (.../releases/tag/v<x.y.z>);
    2. only when that version is newer than this one: GET <project>/releases/download/v<x.y.z>/rbench-latest.json,
       the release's manifest {schema, version, installer, sha256, size, notes_url}.

<project> is pins.source.url (https://github.com/<owner>/<repo>); a build without it (before the project is
published) answers "no update check". Every request goes through fetch.request with GitHub's hosts only.

check(current_version) -> {available, version, current, notes_url, installer: {name, url, sha256, size} or None,
                           in_app, detail, checked_utc}
    version is the newest release's when the check was answered, null when it was not (no network, no release, an
    answer that cannot be read): then nothing is known, and nothing that an earlier check found is out of date.

kept_answer(version, notes_url) -> the same for what an earlier check found, as settings.json keeps it from one start
to the next (api.py). It has no installer, so it is never in_app: rbench installs only what a check just answered.

in_app is true only when a release signer is pinned (pins.signing.publisher). While it is not, "Update" opens
notes_url (the release page) in the browser and the user installs the new version as the first one: nothing is
downloaded or started by rbench.

install_update(found, progress=None, cancel=None) (only with in_app; run as a "download" task):
    downloads the installer to <data root>\updates\ (size and sha256 of the manifest, GitHub's hosts only); opens it
    with share mode FILE_SHARE_READ only (no other process can write, rename or delete it from then on) and keeps that
    handle; checks the size, the sha256 and the Authenticode signer (the pinned publisher) through the handle; starts
    the installer with ShellExecuteEx (/SILENT /CLOSEAPPLICATIONS /NORESTART) by the handle's final path while the
    handle is still open; then closes the handle and asks the app to exit (set_exit_hook; the installer's
    /CLOSEAPPLICATIONS closes it otherwise). Any failed check removes the file and starts nothing.

Standard library only.
"""
import ctypes
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse

from . import __version__, fetch, paths, pins

MANIFEST_NAME = "rbench-latest.json"
MANIFEST_SCHEMA = "rbench-latest-1"
UPDATES_FOLDER = "updates"
# The project's page and its release downloads (design 4.1's GitHub hosts; the asset redirect targets).
CHECK_HOSTS = ("github.com",)
DOWNLOAD_HOSTS = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")
INSTALLER_ARGUMENTS = "/SILENT /CLOSEAPPLICATIONS /NORESTART"
INSTALLER_NAME = re.compile(r"^rbench-(\d+\.\d+\.\d+)-setup\.exe$")
VERSION = re.compile(r"^v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
# What may follow <project>/releases/ in a release page's address. No "%": the address is kept in settings.json,
# where %NAME% stands for a variable of Windows (config.py; rbench 0.4.0 refuses the file over an unknown one).
RELEASE_PAGE = re.compile(r"[A-Za-z0-9._/+-]+")
MANIFEST_MAX_BYTES = 64 * 1024
INSTALLER_MAX_BYTES = 512 * 1024 * 1024
CHECK_EVERY_S = 24 * 3600


class UpdateError(Exception):
    """The update cannot be checked or installed. str() is a plain sentence for the user."""


class UpdateRefused(UpdateError):
    """install_update refused the file (no signer pinned, wrong size, hash or signer); nothing was started."""


_lock = threading.Lock()
_last = {"at": None, "key": None, "result": None}
_exit_hook = None


def set_exit_hook(function):
    """The function install_update calls after the installer started (the app ends itself); None: no call."""
    global _exit_hook
    _exit_hook = function


# ---------------------------------------------------------------- versions and the project page

def parse_version(text):
    """(major, minor, patch) of "1.2.3" or "v1.2.3"; None for anything else (pre-release tags included)."""
    match = VERSION.match(str(text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def project_url(data=None):
    """https://github.com/<owner>/<repo> from the pins, or None (not published yet)."""
    return pins.source_url(data)


def _is_release_page(address, base):
    """True for a page of the project's releases, the only address that is shown as "the release page". Not one that
    climbs out of them again ("/releases/../"): the window would not open it (hostbridge.allowed_url)."""
    page = base.rstrip("/") + "/releases/"
    return isinstance(address, str) and address.startswith(page) \
        and RELEASE_PAGE.fullmatch(address[len(page):]) is not None \
        and not any(part in ("..", ".") for part in address[len(page):].split("/"))


def _hosts_of(base, defaults):
    """The hosts of a request: GitHub's in a release; a loopback test server's own host:port when base is one."""
    parts = urllib.parse.urlsplit(base)
    if parts.scheme == "http" and parts.hostname in fetch.LOOPBACK:
        return ("%s:%d" % (parts.hostname, parts.port or 80),)
    return defaults


def latest_tag(base, hosts=None, timeout=fetch.TIMEOUT_S):
    """The tag <base>/releases/latest redirects to (the redirect is read, not followed). UpdateError otherwise."""
    hosts = hosts or _hosts_of(base, CHECK_HOSTS)
    url = base.rstrip("/") + "/releases/latest"
    try:
        response = fetch.request(url, hosts, method="GET", follow=False, timeout=timeout)
    except fetch.FetchError as error:
        raise UpdateError("the update check could not reach the release page: %s" % error) from None
    try:
        location = response.header("location")
        status = response.status
    finally:
        response.close()
    if status not in fetch.REDIRECTS or not location:
        raise UpdateError("the release page %s answered %d instead of naming the latest release (no release yet?)"
                          % (fetch.strip_query(url), status))
    target = urllib.parse.urlsplit(urllib.parse.urljoin(url, location.strip()))
    prefix = urllib.parse.urlsplit(base.rstrip("/") + "/releases/tag/").path
    if not target.path.startswith(prefix):
        raise UpdateError("the release page redirected to %s, not to a release of this project"
                          % fetch.strip_query(urllib.parse.urlunsplit(target)))
    return urllib.parse.unquote(target.path[len(prefix):]).strip("/")


def _manifest_installer(manifest, base, tag):
    name = manifest.get("installer")
    if not isinstance(name, str):
        raise UpdateError("%s names no installer" % MANIFEST_NAME)
    download = base.rstrip("/") + "/releases/download/%s/" % urllib.parse.quote(tag)
    if name.startswith(("https://", "http://")):
        if not name.startswith(download):
            raise UpdateError("%s names an installer outside the release %s" % (MANIFEST_NAME, tag))
        name = urllib.parse.unquote(name[len(download):])
    match = INSTALLER_NAME.match(name)
    if not match:
        raise UpdateError("%s names the installer %r, not rbench-<version>-setup.exe" % (MANIFEST_NAME, name))
    if parse_version(match.group(1)) != parse_version(manifest.get("version")):
        raise UpdateError("%s: the installer's name and the version differ" % MANIFEST_NAME)
    try:
        sha256 = fetch.normalize_sha256(manifest.get("sha256"))
    except ValueError:
        raise UpdateError("%s has no valid sha256 for the installer" % MANIFEST_NAME) from None
    size = manifest.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= INSTALLER_MAX_BYTES:
        raise UpdateError("%s has no valid size for the installer" % MANIFEST_NAME)
    return {"name": name, "url": download + urllib.parse.quote(name), "sha256": sha256, "size": size}


def make_manifest(installer_path, base, version=__version__):
    """The rbench-latest.json of a release, as read_manifest reads it (tools/build_dist.py --release-files)."""
    name = os.path.basename(installer_path)
    match = INSTALLER_NAME.match(name)
    if not match or parse_version(match.group(1)) != parse_version(version):
        raise ValueError("%s is not rbench-%s-setup.exe" % (name, version))
    if not (isinstance(base, str) and base.startswith("https://")):
        raise ValueError("a release manifest needs the project's https page, not %r" % (base,))
    return {"schema": MANIFEST_SCHEMA, "version": version, "installer": name,
            "sha256": fetch.sha256_file(installer_path), "size": os.path.getsize(installer_path),
            "notes_url": base.rstrip("/") + "/releases/tag/v" + version}


def read_manifest(base, tag, hosts=None, timeout=fetch.TIMEOUT_S):
    """The release's rbench-latest.json, checked: {version, notes_url, installer: {name, url, sha256, size}}."""
    hosts = hosts or _hosts_of(base, DOWNLOAD_HOSTS)
    url = base.rstrip("/") + "/releases/download/%s/%s" % (urllib.parse.quote(tag), MANIFEST_NAME)
    try:
        raw = fetch.get_bytes(url, hosts, max_bytes=MANIFEST_MAX_BYTES, timeout=timeout)
    except fetch.FetchError as error:
        raise UpdateError("the release %s has no readable %s: %s" % (tag, MANIFEST_NAME, error)) from None
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise UpdateError("%s of the release %s is not JSON" % (MANIFEST_NAME, tag)) from None
    if not isinstance(manifest, dict):
        raise UpdateError("%s of the release %s is not a JSON object" % (MANIFEST_NAME, tag))
    if manifest.get("schema") not in (None, MANIFEST_SCHEMA):
        raise UpdateError("%s has schema %r, expected %r" % (MANIFEST_NAME, manifest.get("schema"), MANIFEST_SCHEMA))
    version = parse_version(manifest.get("version"))
    if version is None or version != parse_version(tag):
        raise UpdateError("%s of the release %s names version %r" % (MANIFEST_NAME, tag, manifest.get("version")))
    notes = manifest.get("notes_url")
    if not _is_release_page(notes, base):
        notes = base.rstrip("/") + "/releases/tag/" + urllib.parse.quote(tag)
    return {"version": "%d.%d.%d" % version, "notes_url": notes,
            "installer": _manifest_installer(manifest, base, tag)}


# ---------------------------------------------------------------- the check

def _answer(current, available=False, version=None, notes_url=None, installer=None, in_app=False, detail=""):
    return {"available": bool(available), "version": version, "current": current, "notes_url": notes_url,
            "installer": installer, "in_app": bool(in_app), "detail": detail,
            "checked_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def check(current_version=__version__, force=False, base=None, data=None, hosts=None, timeout=fetch.TIMEOUT_S):
    """Is a newer rbench released? (design 8.5). The answer of the last check is reused for a day unless force.
    base and hosts replace the project page and GitHub's hosts (tests: a loopback server); data replaces the pins.
    Network failures are answers ("detail"), not exceptions."""
    if data is None:
        try:
            data = pins.load()
        except pins.PinError as error:
            return _answer(current_version, detail="the update check cannot read this build's pins: %s" % error)
    base = base or project_url(data)
    key = (current_version, base)
    with _lock:
        if not force and _last["key"] == key and _last["at"] is not None \
                and time.monotonic() - _last["at"] < CHECK_EVERY_S:
            return dict(_last["result"])
    current = parse_version(current_version)
    if base is None:
        result = _answer(current_version, detail="this build names no release page (the project is not published "
                                                 "yet), so there is nothing to check")
    elif current is None:
        result = _answer(current_version, detail="this build's version %r is not MAJOR.MINOR.PATCH" % current_version)
    else:
        try:
            tag = latest_tag(base, hosts, timeout)
            latest = parse_version(tag)
            if latest is None:
                result = _answer(current_version, detail="the latest release's tag %r is not a version" % tag)
            elif latest <= current:
                newest = "%d.%d.%d" % latest
                # Say what was found, not what is installed: a build newer than every published release is not
                # "the newest release".
                result = _answer(current_version, version=newest,
                                 detail="rbench %s is the newest release" % newest if latest == current
                                 else "nothing newer is published (the newest release is %s; this is %s)"
                                      % (newest, current_version))
            else:
                found = read_manifest(base, tag, hosts, timeout)
                signed = pins.signing_publisher(data) is not None
                result = _answer(current_version, True, found["version"], found["notes_url"], found["installer"],
                                 in_app=signed,
                                 detail="rbench %s is available" % found["version"] + (
                                     "" if signed else "; install it from its release page (the releases are not "
                                                       "signed yet, so rbench does not run installers itself)"))
        except UpdateError as error:
            result = _answer(current_version, detail=str(error))
    with _lock:
        _last.update(at=time.monotonic(), key=key, result=dict(result))
    return result


def kept_answer(version, notes_url, current_version=__version__, data=None):
    """The answer an earlier check gave, from what settings.json keeps of it, or None: this rbench is that version
    or a later one, or the values are none that a check would have kept (the file can be edited by hand)."""
    if data is None:
        try:
            data = pins.load()
        except pins.PinError:
            return None
    base, found, current = project_url(data), parse_version(version), parse_version(current_version)
    if base is None or found is None or current is None or found <= current or not _is_release_page(notes_url, base):
        return None
    newer = "%d.%d.%d" % found
    return dict(_answer(current_version, True, newer, notes_url, detail="rbench %s is available" % newer),
                checked_utc=None)               # nothing was asked now


def forget():
    """Drop the remembered answer (tests; Settings > Check now passes force instead)."""
    with _lock:
        _last.update(at=None, key=None, result=None)


# ---------------------------------------------------------------- Windows: the held file, its signer, the start

GENERIC_READ = 0x80000000
FILE_SHARE_READ = 0x00000001
OPEN_EXISTING = 3
FILE_ATTRIBUTE_NORMAL = 0x80
INVALID_HANDLE = ctypes.c_void_p(-1).value
ERROR_SHARING_VIOLATION = 32
SEE_MASK_NOCLOSEPROCESS = 0x00000040
SEE_MASK_NOASYNC = 0x00000100
SEE_MASK_FLAG_NO_UI = 0x00000400
SW_SHOWNORMAL = 1


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint32), ("fMask", ctypes.c_uint32), ("hwnd", ctypes.c_void_p),
                ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                ("dwHotKey", ctypes.c_uint32), ("hIconOrMonitor", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]


class _Guid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


class _WintrustFileInfo(ctypes.Structure):
    _fields_ = [("cbStruct", ctypes.c_uint32), ("pcwszFilePath", ctypes.c_wchar_p), ("hFile", ctypes.c_void_p),
                ("pgKnownSubject", ctypes.c_void_p)]


class _WintrustData(ctypes.Structure):
    _fields_ = [("cbStruct", ctypes.c_uint32), ("pPolicyCallbackData", ctypes.c_void_p),
                ("pSIPClientData", ctypes.c_void_p), ("dwUIChoice", ctypes.c_uint32),
                ("fdwRevocationChecks", ctypes.c_uint32), ("dwUnionChoice", ctypes.c_uint32),
                ("pFile", ctypes.POINTER(_WintrustFileInfo)), ("dwStateAction", ctypes.c_uint32),
                ("hWVTStateData", ctypes.c_void_p), ("pwszURLReference", ctypes.c_wchar_p),
                ("dwProvFlags", ctypes.c_uint32), ("dwUIContext", ctypes.c_uint32),
                ("pSignatureSettings", ctypes.c_void_p)]


class _ProviderCert(ctypes.Structure):
    _fields_ = [("cbStruct", ctypes.c_uint32), ("pCert", ctypes.c_void_p)]


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                     ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                  ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
    kernel32.ReadFile.restype = ctypes.c_int
    kernel32.SetFilePointerEx.argtypes = [ctypes.c_void_p, ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetFilePointerEx.restype = ctypes.c_int
    kernel32.GetFileSizeEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong)]
    kernel32.GetFileSizeEx.restype = ctypes.c_int
    kernel32.GetFinalPathNameByHandleW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32,
                                                   ctypes.c_uint32]
    kernel32.GetFinalPathNameByHandleW.restype = ctypes.c_uint32
    kernel32.GetProcessId.argtypes = [ctypes.c_void_p]
    kernel32.GetProcessId.restype = ctypes.c_uint32
    return kernel32


class HeldFile:
    """A file opened for reading with share mode FILE_SHARE_READ only: while this object is open no process can
    write, rename or delete the file (nor can it be opened that way while another handle writes to it)."""

    def __init__(self, path, attempts=20):
        self.path = os.path.abspath(path)
        self._k = _kernel32()
        handle = None
        for attempt in range(attempts):
            handle = self._k.CreateFileW(self.path, GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING,
                                         FILE_ATTRIBUTE_NORMAL, None)
            if handle not in (None, INVALID_HANDLE):
                break
            error = ctypes.get_last_error()
            handle = None
            if error != ERROR_SHARING_VIOLATION or attempt + 1 == attempts:   # a scanner may look at it briefly
                raise UpdateRefused("the downloaded installer cannot be opened for checking (error %d)" % error)
            time.sleep(0.1)
        self.handle = handle

    def size(self):
        size = ctypes.c_longlong()
        if not self._k.GetFileSizeEx(self.handle, ctypes.byref(size)):
            raise UpdateRefused("the size of the downloaded installer cannot be read")
        return size.value

    def sha256(self):
        if not self._k.SetFilePointerEx(self.handle, 0, None, 0):
            raise UpdateRefused("the downloaded installer cannot be read")
        digest = hashlib.sha256()
        buffer = ctypes.create_string_buffer(1 << 20)
        got = ctypes.c_uint32()
        while True:
            if not self._k.ReadFile(self.handle, buffer, len(buffer), ctypes.byref(got), None):
                raise UpdateRefused("the downloaded installer cannot be read (error %d)" % ctypes.get_last_error())
            if got.value == 0:
                return digest.hexdigest()
            digest.update(buffer.raw[:got.value])

    def final_path(self):
        """The file's path as Windows resolved it for this handle (no junctions), without the \\\\?\\ prefix when
        it is a plain drive path."""
        buffer = ctypes.create_unicode_buffer(32768)
        length = self._k.GetFinalPathNameByHandleW(self.handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise UpdateRefused("the path of the downloaded installer cannot be read")
        path = buffer.value
        if path.startswith("\\\\?\\") and re.match(r"^[A-Za-z]:\\", path[4:]) and len(path) - 4 < 260:
            path = path[4:]
        return path

    def signer(self):
        """Authenticode check of the embedded signature through this handle (no window, no network):
        {"status": "valid" | "unsigned" | "invalid" | "unavailable", "code", "signer"}."""
        return signer_of_handle(self.handle, self.path)

    def close(self):
        handle, self.handle = self.handle, None
        if handle:
            self._k.CloseHandle(handle)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


_UNSIGNED = {0x800B0100, 0x800B0003, 0x800B0001}   # TRUST_E_NOSIGNATURE, _SUBJECT_FORM_UNKNOWN, _PROVIDER_UNKNOWN


def signer_of_handle(handle, path):
    """WinVerifyTrust (WINTRUST_ACTION_GENERIC_VERIFY_V2) of an open file: the provider reads through `handle`."""
    try:
        wintrust = ctypes.WinDLL("wintrust")
        crypt32 = ctypes.WinDLL("crypt32")
    except OSError:
        return {"status": "unavailable", "code": None, "signer": None}
    wintrust.WinVerifyTrust.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Guid), ctypes.POINTER(_WintrustData)]
    wintrust.WinVerifyTrust.restype = ctypes.c_long
    wintrust.WTHelperProvDataFromStateData.argtypes = [ctypes.c_void_p]
    wintrust.WTHelperProvDataFromStateData.restype = ctypes.c_void_p
    wintrust.WTHelperGetProvSignerFromChain.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int,
                                                        ctypes.c_uint32]
    wintrust.WTHelperGetProvSignerFromChain.restype = ctypes.c_void_p
    wintrust.WTHelperGetProvCertFromChain.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    wintrust.WTHelperGetProvCertFromChain.restype = ctypes.POINTER(_ProviderCert)
    crypt32.CertGetNameStringW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                           ctypes.c_wchar_p, ctypes.c_uint32]
    crypt32.CertGetNameStringW.restype = ctypes.c_uint32
    action = _Guid(0x00AAC56B, 0xCD44, 0x11D0, (ctypes.c_ubyte * 8)(0x8C, 0xC2, 0x00, 0xC0, 0x4F, 0xC2, 0x95, 0xEE))
    info = _WintrustFileInfo(ctypes.sizeof(_WintrustFileInfo), os.path.abspath(path), handle, None)
    data = _WintrustData()
    data.cbStruct = ctypes.sizeof(_WintrustData)
    data.dwUIChoice = 2                  # WTD_UI_NONE
    data.fdwRevocationChecks = 0         # WTD_REVOKE_NONE
    data.dwUnionChoice = 1               # WTD_CHOICE_FILE
    data.pFile = ctypes.pointer(info)
    data.dwStateAction = 1               # WTD_STATEACTION_VERIFY
    data.dwProvFlags = 0x1000 | 0x10     # WTD_CACHE_ONLY_URL_RETRIEVAL | WTD_REVOCATION_CHECK_NONE
    code = wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data)) & 0xFFFFFFFF
    signer = None
    try:
        if code == 0 and data.hWVTStateData:
            provider = wintrust.WTHelperProvDataFromStateData(data.hWVTStateData)
            first = wintrust.WTHelperGetProvSignerFromChain(provider, 0, 0, 0) if provider else None
            cert = wintrust.WTHelperGetProvCertFromChain(first, 0) if first else None
            if cert and cert.contents.pCert:
                oid = ctypes.c_char_p(b"2.5.4.3")      # szOID_COMMON_NAME
                size = crypt32.CertGetNameStringW(cert.contents.pCert, 3, 0, oid, None, 0)   # CERT_NAME_ATTR_TYPE
                if size > 1:
                    buffer = ctypes.create_unicode_buffer(size)
                    crypt32.CertGetNameStringW(cert.contents.pCert, 3, 0, oid, buffer, size)
                    signer = buffer.value or None
    finally:
        data.dwStateAction = 2           # WTD_STATEACTION_CLOSE
        wintrust.WinVerifyTrust(None, ctypes.byref(action), ctypes.byref(data))
    status = "valid" if code == 0 else "unsigned" if code in _UNSIGNED else "invalid"
    return {"status": status, "code": code, "signer": signer}


def start_held(held, arguments=INSTALLER_ARGUMENTS, owner=None, show=SW_SHOWNORMAL):
    """Start the held file with ShellExecuteEx by the handle's final path, while the handle stays open.
    Returns {"pid", "path"}; UpdateError when Windows refuses."""
    if held.handle is None:
        raise UpdateRefused("the installer is no longer held open; it is not started")
    path = held.final_path()
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    shell32.ShellExecuteExW.restype = ctypes.c_int
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(_ShellExecuteInfo)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC | SEE_MASK_FLAG_NO_UI
    info.hwnd = owner
    info.lpVerb = "open"
    info.lpFile = path
    info.lpParameters = arguments
    info.lpDirectory = os.path.dirname(path)
    info.nShow = show
    # ShellExecuteEx may hand the start to shell extensions, which need COM on the calling thread.
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    ole32.CoInitializeEx.restype = ctypes.c_long
    initialised = ole32.CoInitializeEx(None, 0x2 | 0x4) >= 0      # APARTMENTTHREADED | DISABLE_OLE1DDE
    try:
        ok = shell32.ShellExecuteExW(ctypes.byref(info))
        error = ctypes.get_last_error()
    finally:
        if initialised:
            ole32.CoUninitialize()
    if not ok:
        if error == 1223:
            raise UpdateError("the update was not started: the administrator prompt was declined")
        raise UpdateError("the installer could not be started (error %d)" % error)
    kernel32 = _kernel32()
    pid = kernel32.GetProcessId(info.hProcess) if info.hProcess else None
    if info.hProcess:
        kernel32.CloseHandle(info.hProcess)
    return {"pid": pid or None, "path": path}


# ---------------------------------------------------------------- the in-app update

def updates_dir():
    return os.path.join(paths.data_root(), UPDATES_FOLDER)


def _checked_installer(found):
    installer = (found or {}).get("installer")
    if not isinstance(installer, dict):
        raise UpdateRefused("the update check found no installer")
    name = installer.get("name")
    if not isinstance(name, str) or not INSTALLER_NAME.match(name):
        raise UpdateRefused("the update names no rbench installer")
    try:
        sha256 = fetch.normalize_sha256(installer.get("sha256"))
    except ValueError:
        raise UpdateRefused("the update names no valid sha256") from None
    size = installer.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= INSTALLER_MAX_BYTES:
        raise UpdateRefused("the update names no valid size")
    url = installer.get("url")
    if not isinstance(url, str):
        raise UpdateRefused("the update names no download address")
    return {"name": name, "url": url, "sha256": sha256, "size": size}


def install_update(found, progress=None, cancel=None, data=None, folder=None, hosts=None, starter=None,
                   after_download=None):
    """Download, hold, verify and start the installer of `found` (check()'s answer). Refused (UpdateRefused, nothing
    downloaded or started) unless a release signer is pinned. data, folder, hosts, starter and after_download
    replace the pins, the updates folder, GitHub's hosts, the start (start_held) and a step between the download and
    the opening (tests). Returns {"started", "version", "pid", "path"}."""
    data = pins.load() if data is None else data
    publisher = pins.signing_publisher(data)
    if publisher is None:
        raise UpdateRefused("rbench's releases are not signed yet: open the release page and install the new "
                            "version from there (nothing was downloaded)")
    if not (found or {}).get("available"):
        raise UpdateRefused("no update is available")
    installer = _checked_installer(found)
    if hosts is None:
        base = project_url(data)
        if base is None or not installer["url"].startswith(base.rstrip("/") + "/releases/download/"):
            raise UpdateRefused("the installer's address is not a release download of this project")
        hosts = DOWNLOAD_HOSTS
    folder = folder or updates_dir()
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, installer["name"])
    fetch.remove_quietly(target)
    got = fetch.download(installer["url"], folder, expected_size=installer["size"],
                         expected_sha256=installer["sha256"], allowed_hosts=hosts, progress=progress,
                         cancel=cancel, name=installer["name"])
    if after_download is not None:
        after_download(got["path"])
    fetch.check_cancel(cancel)
    started = None
    try:
        with HeldFile(got["path"]) as held:
            if held.size() != installer["size"]:
                raise UpdateRefused("the installer changed after its download (size); it was not started")
            if held.sha256() != installer["sha256"]:
                raise UpdateRefused("the installer changed after its download (sha256); it was not started")
            signature = held.signer()
            if signature["status"] != "valid":
                raise UpdateRefused("the installer's signature is %s (code %s); it was not started"
                                    % (signature["status"], signature["code"]))
            if (signature["signer"] or "").strip() != publisher:
                raise UpdateRefused("the installer is signed by %r, not by %r; it was not started"
                                    % (signature["signer"], publisher))
            fetch.check_cancel(cancel)
            if progress is not None:
                progress(line="starting the rbench %s installer" % found.get("version"))
            started = (starter or start_held)(held)
    except BaseException:
        if started is None:
            fetch.remove_quietly(got["path"])
        raise
    hook = _exit_hook
    if hook is not None:
        hook()
    return {"started": True, "version": found.get("version"), "pid": (started or {}).get("pid"),
            "path": (started or {}).get("path")}
