# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""The pins of everything rbench's release bundles or names (design 3, 7.3.6, 8.1).

Two files hold them:

    packaging/pins.json      in a source checkout: what the release build downloads, each part with its version, URL,
                             the hosts that URL may use, size, sha256 and (for programs) the Authenticode signer.
                             tools/fetch_pinned.py downloads and verifies these; tools/build_dist.py bundles them.
    <install>\app\bundled.json  in an installed rbench: the run-time part, written by tools/build_dist.py from the
                             files it actually bundled (versions, hashes, the hook pack's files, the signing publisher,
                             where the source is).

load() returns the one that applies (bundled.json when the launcher started rbench and the file is there, else
packaging/pins.json, else {}), each entry a dict, for example:

    {"python_embed": {"version", "url", "sha256", ...}, "webview2_nuget": {...}, "webview2_bootstrapper": {...},
     "presentmon": {...}, "hook_pack": {"version", "files", "toolchain", ...}, "vise": {"version", "url", "sha256",
     "bytes"}, "virage": {"version", "url", "sha256", "bytes", "commit", "top_folder", "files", "source_zip"},
     "inno_setup": {...}, "signing": {"publisher"}, "source": {"url"}}

vise and virage are not bundled: the app downloads them only when the user asks and checks them against these pins
itself (rbench/vendor.py, rbench/virage.py). The release build copies their entries into bundled.json without "about".

A pin that is not complete yet (its file is not available to the maintainers, or it is published only later: the
python.org zip, the WebView2 packages, the hook pack before its first CI release, the Inno Setup compiler of the
build image) carries "pending": "<why>" and a null sha256. require() refuses such a pin: the release build cannot use
a file nobody has verified.

Hosts: a pin's "hosts" lists every host its download may use, the redirects included (rbench.fetch refuses any other).
Each must be one of KNOWN_HOSTS, except that an entry of REDIRECT_DOMAINS may also name hosts inside its publisher's
domain: Microsoft's evergreen link for the WebView2 bootstrapper redirects to a download host that Microsoft changes
over time, and the maintainer records the one the verified download came from (tools/fetch_pinned.py --record).

Standard library only.
"""
import json
import os
import re

PINS_SCHEMA = "rbench-pins-1"
BUNDLED_SCHEMA = "rbench-bundled-1"
PINS_RELATIVE = ("packaging", "pins.json")
BUNDLED_NAME = "bundled.json"
# Every entry of design 7.3.6, in the order the About screen lists them.
ENTRIES = ("python_embed", "webview2_nuget", "webview2_bootstrapper", "presentmon", "hook_pack", "inno_setup", "vise",
           "virage", "signing", "source")
# The entries tools/fetch_pinned.py downloads for a release.
FETCHED = ("python_embed", "webview2_nuget", "webview2_bootstrapper", "presentmon", "hook_pack")
# The entries pinned by version and sha256 but not downloaded: the release workflow checks the tool on the build image
# against the pin (tools/build_dist.py --check-inno), so a complete pin needs these keys.
CHECKED = {"inno_setup": ("version", "sha256")}
# The entries the app itself downloads on the user's request and checks file by file (rbench/virage.py): nothing of
# such a download is kept unless all of these keys fit, so a complete pin needs every one of them.
ON_REQUEST = {"virage": ("version", "url", "hosts", "bytes", "sha256", "commit", "top_folder", "files")}
# The entries whose release carries its source as a second pinned file (GPL 6(d)).
WITH_SOURCE_ZIP = ("hook_pack", "virage")
HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
PLAIN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
GITHUB_PAGE = re.compile(r"^https://github\.com/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")
# Hosts a pin may name: each file comes from its publisher's own site (python.org, NuGet, Microsoft) or GitHub.
KNOWN_HOSTS = ("www.python.org", "api.nuget.org", "go.microsoft.com", "github.com",
               "release-assets.githubusercontent.com", "objects.githubusercontent.com")
# Entries whose link only redirects to a download host the publisher changes over time: such an entry may also name
# hosts inside these domains (never the domain itself, never another entry's).
REDIRECT_DOMAINS = {"webview2_bootstrapper": ("microsoft.com",)}
# Entries whose publisher replaces the file behind one fixed link every few days (the WebView2 bootstrapper's
# evergreen link): a sha256 pin of such a file breaks the build again and again without telling anything. With
# "by_signer": true the entry is pinned by its Authenticode signer alone, which must then be named; the file's own
# sha256 is recorded in what the build bundles. No other entry may be pinned this way.
BY_SIGNER = ("webview2_bootstrapper",)
HOST_NAME = re.compile(r"^(?=.{4,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


class PinError(Exception):
    """The pins cannot be read or are malformed. str() names the file and the problem."""


class PinPending(PinError):
    """A pin that is not complete yet was asked for. str() names the entry and why it is pending."""

    def __init__(self, name, why):
        PinError.__init__(self, "the pin %s is pending (%s): the release build refuses to use it until a maintainer "
                                "records its sha256 in packaging/pins.json" % (name, why))
        self.name = name
        self.why = why


# ---------------------------------------------------------------- where

def _paths():
    try:
        from . import paths
        return paths
    except ImportError:              # never: paths.py is part of the package; kept for a partial copy
        return None


def pins_path(root=None):
    """packaging/pins.json of a source tree (default: the tree this package is in)."""
    if root is None:
        paths = _paths()
        root = paths.app_root() if paths is not None else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, *PINS_RELATIVE)


def bundled_path(install=None):
    """<install>\\app\\bundled.json, or None when rbench was not started by its launcher."""
    if install is None:
        paths = _paths()
        install = paths.install_root() if paths is not None else None
    return os.path.join(install, "app", BUNDLED_NAME) if install else None


# ---------------------------------------------------------------- reading

def read(path):
    """A pins or bundled file, checked (validate()); raises PinError naming the file."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        raise PinError("%s does not exist" % path) from None
    except (OSError, ValueError) as error:
        raise PinError("%s cannot be read: %s" % (path, error)) from None
    problems = validate(data)
    if problems:
        raise PinError("%s: %s" % (path, "; ".join(problems)))
    return data


def load(path=None):
    """The pins that apply here: `path` when given; else <install>\\app\\bundled.json of an installed rbench; else
    packaging/pins.json of a source checkout; else {} (a copy of the package without either). Raises PinError
    when the file is there but malformed."""
    if path is not None:
        return read(path)
    bundled = bundled_path()
    if bundled and os.path.isfile(bundled):
        return read(bundled)
    checkout = pins_path()
    if os.path.isfile(checkout):
        return read(checkout)
    return {}


# ---------------------------------------------------------------- the rules

def by_signer(name, entry):
    """True when this entry is pinned by its signer alone (BY_SIGNER, "by_signer": true and a signer named)."""
    return (name in BY_SIGNER and isinstance(entry, dict) and entry.get("by_signer") is True
            and isinstance(entry.get("signer"), str) and bool(entry["signer"].strip()))


def is_pending(entry):
    """True when the entry says it is pending, or has no usable sha256 where one belongs."""
    if not isinstance(entry, dict):
        return True
    if entry.get("pending"):
        return True
    if entry.get("by_signer") is True and isinstance(entry.get("signer"), str) and entry["signer"].strip():
        return False
    return "sha256" in entry and not (isinstance(entry.get("sha256"), str) and HEX64.match(entry["sha256"]))


def host_allowed(name, host):
    """Whether the pin `name` may name `host` in its hosts: one of KNOWN_HOSTS, or for an entry of REDIRECT_DOMAINS
    a plain host name inside one of its domains (for example a Microsoft download host for the WebView2
    bootstrapper's evergreen link)."""
    if not isinstance(host, str):
        return False
    host = host.strip().lower()
    if host in KNOWN_HOSTS:
        return True
    if not HOST_NAME.match(host):
        return False
    return any(host.endswith("." + domain) for domain in REDIRECT_DOMAINS.get(name, ()))


def allowed_hosts_text(name):
    """The hosts the pin `name` may name, in words (for messages)."""
    text = ", ".join(KNOWN_HOSTS)
    domains = REDIRECT_DOMAINS.get(name, ())
    if domains:
        text += ", or a download host inside %s" % " or ".join(domains)
    return text


def _check_hosts(name, entry, problems):
    hosts = entry.get("hosts")
    if hosts is None:
        return
    if not isinstance(hosts, list) or not hosts or not all(isinstance(host, str) and host for host in hosts):
        problems.append("%s.hosts must be a list of host names" % name)
        return
    for host in hosts:
        if not host_allowed(name, host):
            problems.append("%s.hosts names %s, which is not one of the publishers' hosts (%s)"
                            % (name, host, allowed_hosts_text(name)))


def _check_url(name, key, value, problems, hosts=None):
    if value is None:
        return
    if not isinstance(value, str) or not value.startswith("https://"):
        problems.append("%s.%s must be an https:// address" % (name, key))
        return
    if hosts:
        host = value[len("https://"):].split("/", 1)[0].split("?", 1)[0].lower()
        if host not in [item.lower() for item in hosts]:
            problems.append("%s.%s is on %s, which %s.hosts does not list" % (name, key, host, name))


def _check_sha(name, key, value, problems):
    if value is not None and not (isinstance(value, str) and HEX64.match(value)):
        problems.append("%s.%s must be 64 hex digits or null" % (name, key))


def _check_bytes(name, key, value, problems):
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
        problems.append("%s.%s must be a whole number of bytes or null" % (name, key))


def _check_files(name, files, problems):
    if files is None:
        return
    if not isinstance(files, dict):
        problems.append("%s.files must be an object {relative name: {sha256, bytes}}" % name)
        return
    for relative, item in files.items():
        if not isinstance(relative, str) or not relative or relative.startswith(("/", "\\")) or ".." in \
                relative.replace("\\", "/").split("/") or ":" in relative:
            problems.append("%s.files: %r is not a plain relative name" % (name, relative))
            continue
        if not isinstance(item, dict):
            problems.append("%s.files[%s] must be an object" % (name, relative))
            continue
        _check_sha(name, "files[%s].sha256" % relative, item.get("sha256"), problems)
        _check_bytes(name, "files[%s].bytes" % relative, item.get("bytes"), problems)


def validate(data):
    """Problems of a pins.json (rbench-pins-1) or bundled.json (rbench-bundled-1) as sentences; empty = fine."""
    problems = []
    if not isinstance(data, dict):
        return ["the pins must be a JSON object"]
    schema = data.get("schema")
    if schema not in (PINS_SCHEMA, BUNDLED_SCHEMA):
        return ["schema is %r, expected %r or %r" % (schema, PINS_SCHEMA, BUNDLED_SCHEMA)]
    if schema == PINS_SCHEMA:
        missing = [name for name in ENTRIES if name not in data]
        if missing:
            problems.append("missing entries: %s" % ", ".join(missing))
    for name in ENTRIES:
        entry = data.get(name)
        if entry is None and schema == BUNDLED_SCHEMA:
            continue
        if not isinstance(entry, dict):
            problems.append("%s must be an object" % name)
            continue
        _check_hosts(name, entry, problems)
        hosts = entry.get("hosts") if isinstance(entry.get("hosts"), list) else None
        for key in ("url",):
            _check_url(name, key, entry.get(key), problems, hosts)
        _check_sha(name, "sha256", entry.get("sha256"), problems)
        _check_bytes(name, "bytes", entry.get("bytes"), problems)
        _check_files(name, entry.get("files"), problems)
        pending = entry.get("pending")
        if pending is not None and not (isinstance(pending, str) and pending.strip()):
            problems.append("%s.pending must say why the pin is pending" % name)
        if "signer" in entry and entry["signer"] is not None and not (isinstance(entry["signer"], str)
                                                                       and entry["signer"].strip()):
            problems.append("%s.signer must name the signing certificate's holder or be null" % name)
        if "by_signer" in entry and not by_signer(name, entry):
            problems.append("%s.by_signer: only %s may be pinned by its signer alone, with \"by_signer\": true and "
                            "a signer named" % (name, ", ".join(BY_SIGNER)))
        if schema == PINS_SCHEMA and not pending:
            needed = ("url", "sha256") if name in FETCHED else CHECKED.get(name) or ON_REQUEST.get(name, ())
            if by_signer(name, entry):
                needed = tuple(key for key in needed if key != "sha256")
            for key in needed:
                if not entry.get(key):
                    problems.append("%s.%s is empty, and the pin does not say it is pending" % (name, key))
    source = data.get("source")
    if isinstance(source, dict) and source.get("url") is not None and not (
            isinstance(source["url"], str) and GITHUB_PAGE.match(source["url"])):
        problems.append("source.url must be the project's https://github.com/<owner>/<repo> page or null")
    signing = data.get("signing")
    if isinstance(signing, dict):
        publisher = signing.get("publisher")
        if publisher is not None and not (isinstance(publisher, str) and publisher.strip()):
            problems.append("signing.publisher must name the publisher of the signed releases or be null")
    hook = data.get("hook_pack")
    if isinstance(hook, dict):
        version = hook.get("version")
        if version is not None and (not isinstance(version, int) or isinstance(version, bool) or version < 1):
            problems.append("hook_pack.version must be a positive whole number")
    virage = data.get("virage")
    if isinstance(virage, dict):
        # Both become part of what the app compares or of a folder's name (rbench/virage.py).
        commit = virage.get("commit")
        if commit is not None and not (isinstance(commit, str) and HEX40.match(commit)):
            problems.append("virage.commit must be the 40 hex digits of the release's commit or null")
        for key in ("version", "top_folder"):
            value = virage.get(key)
            if value is not None and not (isinstance(value, str) and PLAIN_NAME.match(value) and ".." not in value):
                problems.append("virage.%s must be a plain name (letters, digits, dot, dash, underscore) or null"
                                % key)
    for name in WITH_SOURCE_ZIP:
        entry = data.get(name)
        source_zip = entry.get("source_zip") if isinstance(entry, dict) else None
        if source_zip is not None:
            if not isinstance(source_zip, dict):
                problems.append("%s.source_zip must be an object" % name)
            else:
                _check_url(name, "source_zip.url", source_zip.get("url"), problems, entry.get("hosts"))
                _check_sha(name, "source_zip.sha256", source_zip.get("sha256"), problems)
    return problems


def require(data, name, keys=("url", "sha256")):
    """The entry `name` of loaded pins, refused (PinPending) when it is pending or lacks one of `keys`. PinError when
    there is no such entry."""
    entry = (data or {}).get(name)
    if not isinstance(entry, dict):
        raise PinError("the pins have no entry %s" % name)
    if entry.get("pending"):
        raise PinPending(name, entry["pending"])
    if by_signer(name, entry):
        keys = tuple(key for key in keys if key != "sha256")     # its signer is the pin (BY_SIGNER)
    for key in keys:
        value = entry.get(key)
        if value in (None, "", [], {}):
            raise PinPending(name, "%s is not recorded" % key)
        if key == "sha256" and not (isinstance(value, str) and HEX64.match(value)):
            raise PinPending(name, "sha256 is not 64 hex digits")
    return entry


def signing_publisher(data=None):
    """The publisher name the releases are signed with (pins.signing.publisher), or None while they are unsigned."""
    data = load() if data is None else data
    signing = (data or {}).get("signing")
    publisher = signing.get("publisher") if isinstance(signing, dict) else None
    return publisher.strip() if isinstance(publisher, str) and publisher.strip() else None


def source_url(data=None):
    """The project's https://github.com/<owner>/<repo> page (pins.source.url), or None before it is published."""
    data = load() if data is None else data
    source = (data or {}).get("source")
    url = source.get("url") if isinstance(source, dict) else None
    return url if isinstance(url, str) and GITHUB_PAGE.match(url) else None


def pending_entries(data):
    """{name: why} of the entries that are pending (in ENTRIES order)."""
    found = {}
    for name in ENTRIES:
        entry = (data or {}).get(name)
        if isinstance(entry, dict) and entry.get("pending"):
            found[name] = entry["pending"]
    return found
