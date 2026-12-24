# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""Download and verify the release build's pinned inputs (design 8.1, 8.3 step 2).

    python -I tools/fetch_pinned.py --out FOLDER [--pins FILE] [--only NAME[,NAME...]] [--from FOLDER]
    python -I tools/fetch_pinned.py --record NAME --out FOLDER [--allow-host HOST ...]

For each entry of packaging/pins.json that the release bundles (python_embed, webview2_nuget, webview2_bootstrapper,
presentmon, hook_pack) it downloads the pinned file through the hosts the pin lists (rbench.fetch: HTTPS, every
redirect checked against that list), and checks:

  * size and sha256 against the pin (the file is deleted on a mismatch);
  * the Authenticode signer of programs whose pin names one (PresentMon: Intel, the WebView2 bootstrapper:
    Microsoft) and of the files inside the WebView2 package;
  * webview2_nuget: the pinned files inside the package (WebView2Loader.dll) and its licence file, unpacked beside it
    into <out>\webview2_nuget\;
  * hook_pack: every file the pin lists inside the zip, and the zip's own hook-pack.json against the pin; the pack's
    source zip (GPL 6(d)) too, when its pin is recorded.

A pending pin (packaging/pins.json "pending", or a missing sha256) is refused: exit code 2, naming the entry and why.

The entries that are not bundled are not fetched here: vise, virage and benchmark_save are downloaded by the installed
app, only when its user asks, and checked there against the same pins (rbench/vendor.py, rbench/virage.py,
rbench/save.py). tools/build_dist.py copies their entries into the image's bundled.json.

--from FOLDER  takes each file from FOLDER (by the pin's file name) instead of the network, with the same checks
               (a maintainer's cache; offline builds).
--local NAME=FOLDER  takes one entry's files from FOLDER and the others as usual, with the same checks (the hook
               pack of a repository that is still private, downloaded by a step that has a token for it).
--record NAME  for a maintainer renewing a pin (the WebView2 bootstrapper's evergreen link serves a new file from
               time to time): downloads NAME without a sha256 pin, checks its signer, and prints the values to record
               (sha256, bytes, fetched_utc, the hosts the download went through, the redirect chain). The hosts must
               still be named (the pin's own and --allow-host); a redirect to another host is refused and named.
               An --allow-host the pin could not name in packaging/pins.json (rbench/pins.py host_allowed: the
               publishers' hosts, and for the bootstrapper a host inside microsoft.com) is refused before the
               download. The release workflow never uses it.

Writes <out>\fetched.json (rbench-fetched-1): {entry: {file, path, sha256, bytes, signer, url, final_url}}, which
tools/build_dist.py --fetched reads. Exit codes: 0 every entry verified, 1 a download or a check failed, 2 a pin is
pending or the command line is wrong.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from rbench import fetch, pins, unpack  # noqa: E402

FETCHED_SCHEMA = "rbench-fetched-1"
FETCHED_NAME = "fetched.json"
EXIT_OK, EXIT_FAILED, EXIT_PENDING = 0, 1, 2
BY_SIGNER_MAX_BYTES = 16 * 1024 * 1024      # a file pinned by its signer alone is a small bootstrapper


class CheckFailed(Exception):
    """A fetched file failed a check; str() says which and why."""


def _say(text):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def _signer_check(path, want, what):
    if not want:
        return None
    found = fetch.signer_of(path)
    if found["status"] != "valid":
        raise CheckFailed("%s: the Authenticode signature is %s (code %s), a valid one by %s is pinned"
                          % (what, found["status"], found["code"], want))
    if (found["signer"] or "") != want:
        raise CheckFailed("%s is signed by %r, the pin names %r" % (what, found["signer"], want))
    return found["signer"]


def _file_checks(path, sha256, size, what):
    got_size = os.path.getsize(path)
    if size is not None and got_size != size:
        raise CheckFailed("%s: %d bytes, the pin says %d" % (what, got_size, size))
    got = fetch.sha256_file(path)
    if sha256 is not None and got != sha256.lower():
        raise CheckFailed("%s: sha256 %s, the pin says %s" % (what, got, sha256.lower()))
    return got, got_size


def obtain(name, entry, out, source_folder=None, url_key="url", sha_key="sha256", file_key="file", size_key="bytes",
           hosts=None):
    """The pinned file of one entry in `out`: downloaded (or copied from source_folder), size and sha256 checked.
    Returns {file, path, sha256, bytes, url, final_url}."""
    file_name = entry.get(file_key) or os.path.basename(entry[url_key].split("?", 1)[0])
    sha256 = entry.get(sha_key)
    size = entry.get(size_key)
    os.makedirs(out, exist_ok=True)
    target = os.path.join(out, file_name)
    if os.path.exists(target):
        os.remove(target)
    if source_folder is not None:
        source = os.path.join(source_folder, file_name)
        if not os.path.isfile(source):
            raise CheckFailed("%s: %s is not in %s" % (name, file_name, source_folder))
        with open(source, "rb") as reader, open(target, "xb") as writer:
            for block in iter(lambda: reader.read(1 << 20), b""):
                writer.write(block)
        got, got_size = _file_checks(target, sha256, size, "%s (%s)" % (name, file_name))
        return {"file": file_name, "path": target, "sha256": got, "bytes": got_size, "url": entry.get(url_key),
                "final_url": None, "from": "folder"}
    allowed = list(hosts or entry.get("hosts") or ())
    if not allowed:
        raise CheckFailed("%s names no hosts its download may use" % name)
    done = fetch.download(entry[url_key], out, expected_size=size, expected_sha256=sha256, allowed_hosts=allowed,
                          name=file_name)
    return {"file": file_name, "path": done["path"], "sha256": done["sha256"], "bytes": done["bytes"],
            "url": done["url"], "final_url": done["final_url"], "chain": done["chain"], "from": "download"}


def _inner_files(name, archive_path, files, out_folder):
    """Unpack and check the pinned files inside an archive (webview2_nuget)."""
    wanted = {}
    for relative in files:
        wanted[relative] = relative.replace("/", "_")
    os.makedirs(out_folder, exist_ok=True)
    for path in (os.path.join(out_folder, plain) for plain in wanted.values()):
        if os.path.exists(path):
            os.remove(path)
    try:
        written = unpack.extract_files(archive_path, wanted, out_folder)
    except (unpack.ArchiveError, ValueError) as error:
        raise CheckFailed("%s: %s" % (name, error)) from None
    found = {}
    for relative, item in files.items():
        path = written[wanted[relative]]
        sha, size = _file_checks(path, item.get("sha256"), item.get("bytes"), "%s: %s" % (name, relative))
        signer = _signer_check(path, item.get("signer"), "%s: %s" % (name, relative))
        found[relative] = {"path": path, "sha256": sha, "bytes": size, "signer": signer}
    return found


def _licence_file(name, archive_path, member, out_folder):
    if not member:
        return None
    try:
        written = unpack.extract_files(archive_path, {member: "LICENSE-" + os.path.basename(member)}, out_folder)
    except (unpack.ArchiveError, ValueError) as error:
        raise CheckFailed("%s: the licence file %s: %s" % (name, member, error)) from None
    return next(iter(written.values()))


def _hook_pack_checks(entry, zip_path):
    """The zip holds every pinned file with its pinned sha256 and size, and its hook-pack.json lists the same."""
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = {info.filename: info for info in archive.infolist()}
            manifest = json.loads(archive.read("hook-pack.json").decode("utf-8"))
            for relative, item in sorted((entry.get("files") or {}).items()):
                info = names.get(relative)
                if info is None:
                    raise CheckFailed("hook_pack: %s is pinned but not in the zip" % relative)
                data = archive.read(info)
                if item.get("bytes") is not None and len(data) != item["bytes"]:
                    raise CheckFailed("hook_pack: %s has %d bytes, the pin says %d" % (relative, len(data),
                                                                                       item["bytes"]))
                if hashlib.sha256(data).hexdigest() != str(item.get("sha256")).lower():
                    raise CheckFailed("hook_pack: %s differs from the pinned file" % relative)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as error:
        raise CheckFailed("hook_pack: the zip cannot be read: %s" % error) from None
    if manifest.get("version") != entry.get("version"):
        raise CheckFailed("hook_pack: the zip is hook pack %r, the pin is %r" % (manifest.get("version"),
                                                                                entry.get("version")))
    listed = {key: (value.get("sha256", "").lower(), value.get("bytes"))
              for key, value in (manifest.get("files") or {}).items()}
    pinned = {key: (str(value.get("sha256")).lower(), value.get("bytes"))
              for key, value in (entry.get("files") or {}).items()}
    if listed != pinned:
        raise CheckFailed("hook_pack: the zip's hook-pack.json does not list the pinned files")
    if entry.get("toolchain") is not None and manifest.get("toolchain") != entry["toolchain"]:
        raise CheckFailed("hook_pack: the zip's toolchain differs from the pinned one")


def fetch_entry(name, entry, out, source_folder=None):
    """Download and check one pinned entry; returns its fetched.json record."""
    keys = ("url", "sha256", "files") if name == "hook_pack" else ("url", "sha256")
    if source_folder is not None:
        keys = tuple(key for key in keys if key != "url")
    moving = pins.by_signer(name, entry)
    if moving:
        # The publisher replaces this file behind its link: its signer is the pin, not a sha256 (rbench/pins.py).
        keys = tuple(key for key in keys if key != "sha256")
    pins.require({name: entry}, name, keys)
    record = obtain(name, dict(entry, sha256=None, bytes=None) if moving else entry, out, source_folder)
    record["signer"] = _signer_check(record["path"], entry.get("signer"), "%s (%s)" % (name, record["file"]))
    if moving and (not record["signer"] or record["bytes"] > BY_SIGNER_MAX_BYTES):
        os.remove(record["path"])
        raise CheckFailed("%s: pinned by its signer alone, and %s" % (
            name, "no signer was checked" if not record["signer"] else "%d bytes is more than such a file may have"
            % record["bytes"]))
    record["version"] = entry.get("version")
    if name == "webview2_nuget":
        folder = os.path.join(out, name)
        record["inner"] = _inner_files(name, record["path"], entry.get("files") or {}, folder)
        record["licence_path"] = _licence_file(name, record["path"], entry.get("licence_file"), folder)
    elif name == "hook_pack":
        _hook_pack_checks(entry, record["path"])
        source_zip = entry.get("source_zip") or {}
        if source_zip.get("sha256") and (source_zip.get("url") or source_folder is not None):
            # The source zip is an asset of the same release as the pack: it comes through the pack's hosts.
            record["source_zip"] = obtain(name + ".source_zip", source_zip, out, source_folder,
                                          hosts=source_zip.get("hosts") or entry.get("hosts"))
        else:
            record["source_zip"] = None
            _say("hook_pack: the pack's source zip is not pinned; the release must link to the hook-pack release")
    return record


def _host_of(url):
    return (url or "").split("://", 1)[-1].split("/", 1)[0].split("?", 1)[0].lower()


def record_entry(name, entry, out, extra_hosts):
    """--record: download without a sha256 pin, check the signer, print what to record (with "hosts": the pin's own
    and every host the download went through, in order). An --allow-host the pin could not name (pins.host_allowed)
    is refused before anything is downloaded: packaging/pins.json could not store it."""
    refused = [host for host in (extra_hosts or ()) if not pins.host_allowed(name, host)]
    if refused:
        raise CheckFailed("--allow-host %s: the pin %s may only name %s" % (", ".join(refused), name,
                                                                          pins.allowed_hosts_text(name)))
    hosts = list(entry.get("hosts") or ()) + [host.strip().lower() for host in extra_hosts or ()]
    loose = dict(entry, sha256=None, bytes=None)
    record = obtain(name, loose, out, hosts=hosts)
    record["signer"] = _signer_check(record["path"], entry.get("signer"), "%s (%s)" % (name, record["file"]))
    used = list(entry.get("hosts") or ())
    for step in list(record.get("chain") or ()) + [{"url": record.get("final_url")}]:
        host = _host_of(step.get("url"))
        if host and host not in [item.lower() for item in used]:
            used.append(host)
    values = {"sha256": record["sha256"], "bytes": record["bytes"],
              "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "signer": record["signer"], "hosts": used, "chain": record.get("chain")}
    _say(json.dumps({name: values}, indent=1))
    return values


def main(argv=None):
    parser = argparse.ArgumentParser(prog="fetch_pinned.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, help="folder for the verified files and fetched.json")
    parser.add_argument("--pins", default=None, help="pins file (default: packaging/pins.json)")
    parser.add_argument("--only", default=None, help="comma-separated entries (default: all bundled ones)")
    parser.add_argument("--from", dest="source", default=None, help="take the files from this folder")
    parser.add_argument("--local", action="append", default=[], metavar="NAME=FOLDER",
                        help="take this one entry's files from FOLDER, the others as usual (same checks)")
    parser.add_argument("--record", default=None, help="maintainers: renew one pin (see the module's text)")
    parser.add_argument("--allow-host", action="append", default=[], help="with --record: one more host")
    try:
        options = parser.parse_args(argv)
    except SystemExit as stop:
        return EXIT_PENDING if stop.code else EXIT_OK
    try:
        data = pins.read(options.pins or pins.pins_path(ROOT))
    except pins.PinError as error:
        _say("fetch_pinned: %s" % error)
        return EXIT_FAILED
    out = os.path.abspath(options.out)
    os.makedirs(out, exist_ok=True)
    if options.record:
        if options.record not in pins.FETCHED:
            _say("fetch_pinned: --record takes one of %s" % ", ".join(pins.FETCHED))
            return EXIT_PENDING
        try:
            record_entry(options.record, data[options.record], out, options.allow_host)
        except (CheckFailed, fetch.FetchError) as error:
            _say("fetch_pinned: %s" % error)
            return EXIT_FAILED
        return EXIT_OK
    names = [name.strip() for name in options.only.split(",")] if options.only else list(pins.FETCHED)
    unknown = [name for name in names if name not in pins.FETCHED]
    if unknown:
        _say("fetch_pinned: unknown entries %s (known: %s)" % (", ".join(unknown), ", ".join(pins.FETCHED)))
        return EXIT_PENDING
    pending = {}
    for name in names:
        try:
            pins.require(data, name, () if pins.by_signer(name, data.get(name)) else ("sha256",))
        except pins.PinPending as error:
            pending[name] = str(error)
    if pending:
        for message in pending.values():
            _say("fetch_pinned: refused: %s" % message)
        return EXIT_PENDING
    local = {}
    for item in options.local:
        entry_name, _, folder = item.partition("=")
        if entry_name not in pins.FETCHED or not folder:
            _say("fetch_pinned: --local takes NAME=FOLDER with NAME one of %s" % ", ".join(pins.FETCHED))
            return EXIT_PENDING
        local[entry_name] = folder
    fetched = {"schema": FETCHED_SCHEMA, "pins": os.path.abspath(options.pins or pins.pins_path(ROOT)),
               "entries": {}}
    status = EXIT_OK
    for name in names:
        try:
            record = fetch_entry(name, data[name], out, local.get(name, options.source))
        except (CheckFailed, fetch.FetchError, pins.PinError) as error:
            _say("fetch_pinned: %s: FAILED: %s" % (name, error))
            status = EXIT_FAILED
            continue
        fetched["entries"][name] = record
        _say("fetch_pinned: %s %s: ok (%d bytes, sha256 %s%s)" % (
            name, record.get("version") or "", record["bytes"], record["sha256"],
            ", signed by %s" % record["signer"] if record.get("signer") else ""))
    with open(os.path.join(out, FETCHED_NAME), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(fetched, handle, indent=1, sort_keys=True)
        handle.write("\n")
    return status


if __name__ == "__main__":
    sys.exit(main())
