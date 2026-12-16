# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Safe unzip: every entry is checked before the first byte is written.

A zip from the internet may try to write outside the target folder or to fill the disk. safe_extract() refuses the
whole archive, before writing anything, when any entry

- is absolute, names a drive ("C:..."), holds a colon (an NTFS alternate data stream) or a ".." part,
- uses a name Windows reserves (CON, PRN, AUX, NUL, COM0-9, LPT0-9, with or without an extension) or a part that
  ends in a dot or a space, or holds a character Windows does not allow in names,
- is a link (a Unix symbolic link or a Windows reparse point), is encrypted, or uses an unknown compression,
- appears twice (names compared without case) or is both a file and a folder,
- or when the archive has more entries than max_entries or would unpack to more than max_bytes (a zip bomb).

While writing, the zip library stops each file at its declared size and checks its CRC, so a header that lies
about a size is caught too. Any failure (or a cancel) removes everything this call wrote.

    safe_extract(zip_path, dest)                     -> ["shader-replace/a.bin", "vodka.exe", ...]
    extract_files(zip_path, {"bin/x64/a.dll": "a.dll"}, dest)   -> {"a.dll": <path>}

Standard library only.
"""

import os
import re
import shutil
import stat
import zipfile

from .fetch import Cancelled, check_cancel

MAX_BYTES = 2 ** 31
MAX_ENTRIES = 20000
MAX_PART = 255
CHUNK = 1 << 16
SUPPORTED = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA)
_DEVICES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$", "CLOCK$"}
_DEVICES |= {"%s%s" % (base, digit) for base in ("COM", "LPT") for digit in "0123456789¹²³"}
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


class ArchiveError(Exception):
    """The archive was refused or could not be unpacked. str() is a plain sentence; .entry names the entry."""

    def __init__(self, message, entry=None):
        super().__init__(message)
        self.entry = entry


class UnsafeArchive(ArchiveError):
    """An entry that could write outside the folder, a link, a reserved name, a zip bomb, ..."""


class BadArchive(ArchiveError):
    """Not a zip file, damaged (CRC), or a format this reader does not handle."""


def entry_problem(name):
    """Why a zip entry name is unsafe on Windows, or None. Backslashes count as separators."""
    if not name:
        return "has an empty name"
    if name.startswith(("/", "\\")):
        return "is an absolute path"
    if re.match(r"^[A-Za-z]:", name):
        return "names a drive"
    trimmed = name.rstrip("/\\")
    if not trimmed:
        return "is an absolute path"
    for part in re.split(r"[\\/]", trimmed):
        if part in ("", "."):
            return "has an empty or '.' part"
        if part == "..":
            return "points outside the folder ('..')"
        if ":" in part:
            return "holds a colon (a drive or an alternate data stream)"
        if _BAD_CHARS.search(part):
            return "holds a character Windows does not allow in names"
        if part.endswith((".", " ")):
            return "has a part that ends in a dot or a space"
        if part.split(".", 1)[0].rstrip(" ").upper() in _DEVICES:
            return "uses a name Windows reserves for a device (%s)" % part
        if len(part) > MAX_PART:
            return "has a part longer than %d characters" % MAX_PART
    return None


def _parts(name):
    return re.split(r"[\\/]", name.rstrip("/\\"))


def _is_link(info):
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        return True
    # A Windows-made entry with FILE_ATTRIBUTE_REPARSE_POINT (junctions, symbolic links).
    return info.create_system == 0 and bool(info.external_attr & 0x400)


def _entry_flags_problem(info):
    if _is_link(info):
        return UnsafeArchive("the archive entry '%s' is a link; links are never unpacked" % info.filename,
                             info.filename)
    if info.flag_bits & 0x1:
        return UnsafeArchive("the archive entry '%s' is encrypted" % info.filename, info.filename)
    if info.compress_type not in SUPPORTED:
        return BadArchive("the archive entry '%s' uses compression method %d, which rbench cannot read"
                          % (info.filename, info.compress_type), info.filename)
    return None


def _open(zip_path):
    try:
        return zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as error:
        raise BadArchive("%s is not a readable zip file: %s" % (os.path.basename(zip_path), error)) from None
    except OSError as error:
        raise BadArchive("%s cannot be opened: %s" % (os.path.basename(zip_path), error)) from None


def check_entries(infos, max_bytes=MAX_BYTES, max_entries=MAX_ENTRIES):
    """Every check of the module docstring over a list of ZipInfo; raises UnsafeArchive or BadArchive. Returns the
    total declared (unpacked) size."""
    if len(infos) > max_entries:
        raise UnsafeArchive("the archive has %d entries, more than the limit of %d" % (len(infos), max_entries))
    seen, files, folders = set(), set(), set()
    total = 0
    for info in infos:
        name = info.filename
        why = entry_problem(name)
        if why:
            raise UnsafeArchive("the archive entry '%s' %s; nothing was unpacked" % (name, why), name)
        flags = _entry_flags_problem(info)
        if flags:
            raise flags
        parts = _parts(name)
        key = "/".join(parts).casefold()
        if key in seen:
            raise UnsafeArchive("the archive lists '%s' twice (names are compared without case)" % name, name)
        seen.add(key)
        for depth in range(1, len(parts)):
            folders.add("/".join(parts[:depth]).casefold())
        if name.endswith(("/", "\\")):
            folders.add(key)
        else:
            files.add(key)
            total += info.file_size
            if total > max_bytes:
                raise UnsafeArchive("the archive would unpack to more than %d bytes (a zip bomb?); nothing was "
                                    "unpacked" % max_bytes, name)
    clash = files & folders
    if clash:
        entry = sorted(clash)[0]
        raise UnsafeArchive("the archive uses '%s' both as a file and as a folder" % entry, entry)
    return total


def _inside(root, path):
    root = os.path.realpath(root)
    path = os.path.realpath(path)
    return os.path.commonpath([root, path]) == root


def _copy_member(archive, info, target, cancel, budget, written, progress=None, total=None):
    """Stream one entry into target (created new); returns the bytes written so far in this call."""
    with archive.open(info) as source, open(target, "xb") as sink:
        while True:
            check_cancel(cancel)
            block = source.read(CHUNK)
            if not block:
                break
            written += len(block)
            if written > budget:
                raise UnsafeArchive("the archive unpacks to more than %d bytes; stopped" % budget, info.filename)
            sink.write(block)
            if progress is not None:
                progress(bytes=written, total=total)
    return written


def _clear(dest, created_dest):
    if created_dest:
        shutil.rmtree(dest, ignore_errors=True)
        return
    for name in os.listdir(dest):
        path = os.path.join(dest, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                os.remove(path)
            except OSError:
                pass


def _prepare_dest(dest):
    """Create dest, or accept it when it exists and is empty. Returns True when this call created it."""
    if os.path.lexists(dest):
        if not os.path.isdir(dest) or os.listdir(dest):
            raise ValueError("the target folder must be new or empty: %s" % dest)
        return False
    os.makedirs(dest)
    return True


def safe_extract(zip_path, dest, max_bytes=MAX_BYTES, max_entries=MAX_ENTRIES, cancel=None, progress=None):
    """Unpack every entry of zip_path into dest (new or empty) after checking all of them. Returns the relative
    paths ("/"-separated) of the files written, in archive order. Raises UnsafeArchive, BadArchive or Cancelled;
    then nothing this call wrote is left."""
    with _open(zip_path) as archive:
        infos = archive.infolist()
        total = check_entries(infos, max_bytes, max_entries)
        check_cancel(cancel)
        created = _prepare_dest(dest)
        written = 0
        done = []
        try:
            for info in infos:
                parts = _parts(info.filename)
                target = os.path.join(dest, *parts)
                if not _inside(dest, os.path.dirname(target) if parts[:-1] else dest):
                    raise UnsafeArchive("the archive entry '%s' would leave the folder" % info.filename, info.filename)
                if info.filename.endswith(("/", "\\")):
                    os.makedirs(target, exist_ok=True)
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                written = _copy_member(archive, info, target, cancel, max_bytes, written, progress, total)
                done.append("/".join(parts))
        except zipfile.BadZipFile as error:
            _clear(dest, created)
            raise BadArchive("the archive is damaged: %s; nothing was kept" % error) from None
        except (ArchiveError, Cancelled):
            _clear(dest, created)
            raise
        except OSError as error:
            _clear(dest, created)
            raise ArchiveError("unpacking failed: %s; nothing was kept" % error) from None
        except BaseException:
            _clear(dest, created)
            raise
    return done


def extract_files(zip_path, wanted, dest, max_bytes=MAX_BYTES, cancel=None):
    """Unpack only the named entries: wanted = {entry name in the archive: plain file name in dest}. The other
    entries are neither checked nor written. Every wanted entry must exist, be a plain file and not a link.
    Returns {file name: path}. Files this call wrote are removed on any failure."""
    names = list(wanted.values())
    for name in names:
        if entry_problem(name) or "/" in name or "\\" in name:
            raise ValueError("not a plain file name: %r" % (name,))
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("two wanted entries share a file name")
    os.makedirs(dest, exist_ok=True)
    written_paths = []
    with _open(zip_path) as archive:
        by_name = {info.filename: info for info in archive.infolist()}
        try:
            infos = []
            for source in wanted:
                info = by_name.get(source)
                if info is None or info.filename.endswith("/"):
                    raise BadArchive("the archive does not contain the file '%s'" % source, source)
                flags = _entry_flags_problem(info)
                if flags:
                    raise flags
                infos.append(info)
            if sum(info.file_size for info in infos) > max_bytes:
                raise UnsafeArchive("the wanted files would unpack to more than %d bytes" % max_bytes)
            written = 0
            result = {}
            for info in infos:
                target = os.path.join(dest, wanted[info.filename])
                if os.path.lexists(target):
                    raise ValueError("%s exists already" % target)
                written_paths.append(target)
                written = _copy_member(archive, info, target, cancel, max_bytes, written)
                result[wanted[info.filename]] = target
            return result
        except zipfile.BadZipFile as error:
            _remove_all(written_paths)
            raise BadArchive("the archive is damaged: %s; nothing was kept" % error) from None
        except OSError as error:
            _remove_all(written_paths)
            raise ArchiveError("unpacking failed: %s; nothing was kept" % error) from None
        except BaseException:
            _remove_all(written_paths)
            raise


def _remove_all(paths):
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass
