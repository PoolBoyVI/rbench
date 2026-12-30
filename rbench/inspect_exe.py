# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""What a runner program is, read from its bytes: the program is never started.

A runner rbench can fly (design 4.2) is a 64-bit Windows console program that

- exports D3D12SDKVersion (the Direct3D 12 Agility runtime it asks for; 620 in the known runners) and usually
  D3D12SDKPath (where that runtime sits, ".\D3D12\" relative to the program),
- imports xinput1_4.dll statically (rbench's proxy beside the program is loaded first: that is how the flight hook
  gets in), or delay-loads it and loads the copy beside itself by its own code before the game starts (a runner
  that keeps a proxy out of its start-up on purpose: recognised by the message it logs when that load fails),
- reads its settings from environment variables with one prefix, found by the strings <P>_DATA_DIR, <P>_CACHE_DIR,
  <P>_SHADER_REPLACE, <P>_DLSS_PATH, <P>_STREAMLINE_DIR and <P>_INPUT_SCRIPT,
- and may carry a build id "<NAME>-BUILD-ID:<id>;" (a release build: <commit12>-<utc>; a local one: dev).

Every such program gets the one profile, larp-generic, with the prefix it uses itself. A program without the
export, without a way for the proxy to get in or without a prefix is refused with the reason.

    inspect(path) -> {ok, reason, machine, subsystem, d3d12_sdk_version, imports_xinput, prefix, build_id,
                      exe_name, profile, sha256, ...}
    refusal_words(detections, one) -> {cause, headline, advice}: the refusal for the user, in plain words
    refusal_text(detections, details, one) -> the same as one text, the technical reasons after "Details: "
    may_be_launcher(data, name)            -> whether a program that came with a runner may be its launcher

The reason of a detection is technical: it is for a report of the problem. What the user reads first is made by
refusal_words from what the programs are, for every way of adding a runner alike (library.py, source_build.py).

Rust string literals are not NUL-terminated, so the text before "-BUILD-ID" runs into the literal before it
("LIMITALDER-BUILD-ID:dev;"): only a name that ends the run and is the program's own (its stem, its prefix or a
known build name) is kept. Stray prefix matches ("YLARP_DATA_DIR") are outvoted by the prefix with the most of
the six variables. Standard library only.
"""
import hashlib
import mmap
import os
import re
import struct

MACHINES = {0x8664: "x64", 0x14C: "x86", 0xAA64: "arm64", 0x1C4: "arm", 0x200: "ia64"}
SUBSYSTEMS = {1: "native", 2: "gui", 3: "console", 9: "windows-ce", 10: "efi"}
# Said of a program that is picked by hand. A release's build is named by its tag and a git checkout's by its commit
# (named_warnings), so there is nothing to type for those.
NO_BUILD_ID = "no build id in the program: type its version when you pick it, so that results can name it"


def named_warnings(detection, named=True):
    """The detection's warnings without NO_BUILD_ID when something else names the build."""
    return [text for text in detection.get("warnings") or [] if not (named and text == NO_BUILD_ID)]


HARNESS_SUFFIXES = ("DATA_DIR", "CACHE_DIR", "SHADER_REPLACE", "DLSS_PATH", "STREAMLINE_DIR", "INPUT_SCRIPT")
MIN_PREFIX_SUFFIXES = 4
KNOWN_BUILD_NAMES = ("ALDER", "BIRCH", "SPRUCE", "LARP")
VC_RUNTIME = re.compile(r"^(msvcp140(_[a-z0-9_]+)?|vcruntime140(_1)?|concrt140|vccorlib140)\.dll$")
MAX_BYTES = 1 << 30            # a runner is 15-30 MB; anything above 1 GiB is not read
IMAGE_FILE_DLL = 0x2000
PE32_PLUS = 0x20B
PE32 = 0x10B

_PREFIXED = re.compile(rb"(?<![A-Z0-9_])([A-Z][A-Z0-9]{1,15})_(%s)" % b"|".join(
    suffix.encode("ascii") for suffix in HARNESS_SUFFIXES))
_BUILD_ID = re.compile(rb"([A-Z0-9_]{0,32})-BUILD-ID:([\x21-\x3a\x3c-\x7e]{1,80});")
_FEATURES = {
    "execute_flag": (b"--execute",),
    "console_flag": (b"series-x", b"series-s"),
    "frame_capture": (b"--frame-capture",),
    "birch_env_file": (b"birch.env",),
    "pipeline_lists": (b"pipeline-lists",),
    # The command's name, not that of a source file or module (src\\nvprofile.rs, alder::nvprofile): a program keeps
    # those as texts too, also one whose command has another name.
    "nvprofile": (re.compile(rb"nvprofile(?!\.rs|::)(?<![\\/]nvprofile)(?<!::nvprofile)"),),
    # The program's own help says that its command nvprofile has the option --check, whose exit code 4 means "not set"
    # (library.look_nvprofile). "--check" alone would not say that: a program has it for other commands too.
    "nvprofile_check": (b"4 (`--check`) not set",),
    # The program loads <its folder>\\xinput1_4.dll itself (it logs this when that fails): with a delay import, the
    # proxy still gets in, only later than through a static import.
    "xinput_self_load": (b"XInput proxy failed to load",),
    # The program stops at its start without a shader-replace folder and says so with these words. Newer programs of
    # the family make every shader themselves: they have no such words, and their releases may have no such folder.
    "needs_shader_replace": (b"no replacement shaders: none of these folders exists",),
}


# How two of a program's problems begin. refusal_words tells the causes of a refusal apart by them, so they are
# written once.
NO_XINPUT = "xinput1_4.dll is not a static import"
NO_PREFIX = "no environment prefix"


class NotAProgram(ValueError):
    """The bytes are not a Windows program this reader understands."""


# ---------------------------------------------------------------- the PE reader

class PEImage:
    """The parts of a PE image the detection needs: machine, kind, subsystem, sections, exports, imports.
    Every read is bounds-checked; a damaged image raises NotAProgram."""

    def __init__(self, data):
        self.data = data
        try:
            self._parse()
        except (struct.error, IndexError, ValueError) as error:
            if isinstance(error, NotAProgram):
                raise
            raise NotAProgram("the file is damaged or not a Windows program (%s)" % error) from None

    def _u16(self, offset):
        return struct.unpack_from("<H", self.data, offset)[0]

    def _u32(self, offset):
        return struct.unpack_from("<I", self.data, offset)[0]

    def _u64(self, offset):
        return struct.unpack_from("<Q", self.data, offset)[0]

    def _parse(self):
        data = self.data
        if len(data) < 0x40 or data[:2] != b"MZ":
            raise NotAProgram("not a Windows program (no MZ header)")
        pe = self._u32(0x3C)
        if pe + 24 > len(data) or data[pe:pe + 4] != b"PE\0\0":
            raise NotAProgram("not a Windows program (no PE signature)")
        self.machine = self._u16(pe + 4)
        sections = self._u16(pe + 6)
        optional_size = self._u16(pe + 20)
        self.characteristics = self._u16(pe + 22)
        optional = pe + 24
        self.magic = self._u16(optional)
        if self.magic == PE32_PLUS:
            self.image_base = self._u64(optional + 24)
            self.subsystem = self._u16(optional + 68)
            count = self._u32(optional + 108)
            directories = optional + 112
        elif self.magic == PE32:
            self.image_base = self._u32(optional + 28)
            self.subsystem = self._u16(optional + 68)
            count = self._u32(optional + 92)
            directories = optional + 96
        else:
            raise NotAProgram("not a Windows program (unknown optional header 0x%x)" % self.magic)
        self.directories = [(self._u32(directories + 8 * index), self._u32(directories + 8 * index + 4))
                            for index in range(min(count, 16))]
        self.sections = []
        table = optional + optional_size
        for index in range(min(sections, 96)):
            entry = table + 40 * index
            name = data[entry:entry + 8].rstrip(b"\0").decode("latin-1")
            virtual_size, address, raw_size, raw_pointer = struct.unpack_from("<IIII", data, entry + 8)
            self.sections.append((name, address, max(virtual_size, raw_size), raw_pointer, raw_size))

    def offset(self, rva):
        """The file offset of an RVA, or None when it is not backed by bytes of the file."""
        for _name, address, size, pointer, raw_size in self.sections:
            if address <= rva < address + size:
                if rva - address >= raw_size:
                    return None
                at = pointer + rva - address
                return at if at < len(self.data) else None
        return None

    def cstring(self, rva, limit=512):
        at = self.offset(rva)
        if at is None:
            return None
        end = self.data.find(b"\0", at, at + limit)
        if end < 0:
            return None
        return self.data[at:end].decode("latin-1")

    def directory(self, index):
        return self.directories[index] if index < len(self.directories) else (0, 0)

    def exports(self):
        """{name: rva} of the exported names."""
        rva, _size = self.directory(0)
        if not rva:
            return {}
        at = self.offset(rva)
        if at is None:
            return {}
        (_flags, _stamp, _major, _minor, _name, _base, functions, names, address_of_functions, address_of_names,
         address_of_ordinals) = struct.unpack_from("<IIHHIIIIIII", self.data, at)
        functions_at = self.offset(address_of_functions)
        names_at = self.offset(address_of_names)
        ordinals_at = self.offset(address_of_ordinals)
        if None in (functions_at, names_at, ordinals_at):
            return {}
        found = {}
        for index in range(min(names, 65536)):
            name = self.cstring(self._u32(names_at + 4 * index))
            ordinal = self._u16(ordinals_at + 2 * index)
            if name is None or ordinal >= functions:
                continue
            found[name] = self._u32(functions_at + 4 * ordinal)
        return found

    def _descriptor_names(self, index, size, name_at):
        rva, _size = self.directory(index)
        names = []
        if not rva:
            return names
        at = self.offset(rva)
        while at is not None and at + size <= len(self.data) and len(names) < 4096:
            name_rva = self._u32(at + name_at)
            if not name_rva:
                break
            name = self.cstring(name_rva)
            if name:
                names.append(name)
            at += size
        return names

    def imports(self):
        """The DLLs imported statically (the import directory)."""
        return self._descriptor_names(1, 20, 12)

    def delay_imports(self):
        """The DLLs imported on first use (the delay-load directory): the proxy does not get in through these."""
        return self._descriptor_names(13, 32, 4)

    def export_u32(self, exports, name):
        rva = exports.get(name)
        at = self.offset(rva) if rva else None
        return self._u32(at) if at is not None and at + 4 <= len(self.data) else None

    def export_string_pointer(self, exports, name):
        """The text an exported char* points to (D3D12SDKPath)."""
        rva = exports.get(name)
        at = self.offset(rva) if rva else None
        if at is None:
            return None
        pointer = self._u64(at) if self.magic == PE32_PLUS else self._u32(at)
        if pointer < self.image_base:
            return None
        return self.cstring(pointer - self.image_base)


# ---------------------------------------------------------------- strings

def prefix_candidates(data, exe_stem=""):
    """[(prefix, sorted suffixes, occurrences)] ranked: most of the six variables first; on a tie the program's own
    name, then the most occurrences."""
    found = {}
    for match in _PREFIXED.finditer(data):
        name = match.group(1).decode("ascii")
        entry = found.setdefault(name, [set(), 0])
        entry[0].add(match.group(2).decode("ascii"))
        entry[1] += 1
    stem = exe_stem.upper()
    ranked = sorted(found.items(), key=lambda item: (-len(item[1][0]), item[0] != stem, -item[1][1], item[0]))
    return [(name, sorted(suffixes), count) for name, (suffixes, count) in ranked]


def build_ids(data, exe_stem="", prefix=None):
    """["NAME:value", ...] of the "<NAME>-BUILD-ID:<value>;" strings. The name is kept only when the run of capitals
    before "-BUILD-ID" ends with the program's stem, its prefix or a known build name; else the id is named by the
    program's prefix (a runner that changed its prefix may still write its build id under the earlier name), and
    "?" only when no prefix is known."""
    stem = exe_stem.upper()
    names = [name for name in (stem, prefix or "") + KNOWN_BUILD_NAMES if name]
    found = []
    for match in _BUILD_ID.finditer(data):
        run = match.group(1).decode("ascii")
        name = next((candidate for candidate in sorted(names, key=len, reverse=True) if run.endswith(candidate)), (prefix or "?"))
        text = "%s:%s" % (name, match.group(2).decode("ascii"))
        if text not in found:
            found.append(text)
    order = {}
    for index, name in enumerate([stem, prefix or ""] + list(KNOWN_BUILD_NAMES)):
        order.setdefault(name, index)
    found.sort(key=lambda text: order.get(text.split(":", 1)[0], 99))
    return found


def find_strings(path, words):
    """{word: True/False}: whether each word occurs in the file's bytes (ASCII). For the generic profile's check of
    preset keys against the program's own strings (design 4.2)."""
    with open(path, "rb") as handle:
        data = handle.read(MAX_BYTES)
    return {word: word.encode("utf-8") in data for word in words}


# ---------------------------------------------------------------- profile

def profile_name(prefix, build_id=None, exe_name=None):
    """The profile of a program with this prefix: always larp-generic (None without a prefix). It is
    runners.profile_for that says so, so that detection and runs never disagree."""
    if not prefix:
        return None
    from . import runners
    return runners.profile_for({"prefix": prefix, "build_id": build_id, "exe_name": exe_name}).name


def _profile(result):
    return profile_name(result.get("prefix"), result.get("build_id"), result.get("exe_name"))


# ---------------------------------------------------------------- the inspection

def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def inspect_bytes(data, exe_name="program.exe"):
    """inspect() on bytes already read; exe_name is the file name the program would have."""
    stem = os.path.splitext(os.path.basename(exe_name))[0]
    result = {"ok": False, "reason": None, "problems": [], "warnings": [], "exe_name": os.path.basename(exe_name),
              "sha256": _sha256(data), "bytes": len(data), "machine": None, "subsystem": None, "is_dll": None,
              "d3d12_sdk_version": None, "d3d12_sdk_path": None, "imports_xinput": False,
              "xinput_delay_loaded": False, "imports": [], "vc_runtime": [], "prefix": None, "prefix_candidates": [],
              "build_id": None, "build_ids": [], "features": {}, "profile": None, "family": None}
    try:
        image = PEImage(data)
    except NotAProgram as error:
        result["reason"] = "not a runner rbench can fly: %s" % error
        result["problems"] = [str(error)]
        return result
    exports = image.exports()
    imports = [name.lower() for name in image.imports()]
    delayed = [name.lower() for name in image.delay_imports()]
    result.update(
        machine=MACHINES.get(image.machine, "0x%04x" % image.machine),
        subsystem=SUBSYSTEMS.get(image.subsystem, str(image.subsystem)),
        is_dll=bool(image.characteristics & IMAGE_FILE_DLL),
        d3d12_sdk_version=image.export_u32(exports, "D3D12SDKVersion") if "D3D12SDKVersion" in exports else None,
        d3d12_sdk_path=image.export_string_pointer(exports, "D3D12SDKPath") if "D3D12SDKPath" in exports else None,
        imports_xinput="xinput1_4.dll" in imports,
        xinput_delay_loaded="xinput1_4.dll" in delayed,
        imports=sorted(set(imports)),
        vc_runtime=sorted({name for name in imports if VC_RUNTIME.match(name)}),
        exports=sorted(exports))
    candidates = prefix_candidates(data, stem)
    result["prefix_candidates"] = [{"prefix": name, "suffixes": suffixes, "count": count}
                                   for name, suffixes, count in candidates[:5]]
    if candidates and len(candidates[0][1]) >= MIN_PREFIX_SUFFIXES:
        result["prefix"] = candidates[0][0]
    ids = build_ids(data, stem, result["prefix"])
    result["build_ids"] = ids
    result["build_id"] = ids[0] if ids else None
    result["features"] = {key: _has(data, key) for key in _FEATURES}
    if result["prefix"]:
        result["features"]["mods_loader"] = (result["prefix"] + "_MODS_DIR").encode("ascii") in data

    problems = []
    if image.magic != PE32_PLUS or image.machine != 0x8664:
        problems.append("not a 64-bit x64 program (machine %s)" % result["machine"])
    if result["is_dll"]:
        problems.append("a DLL, not a program")
    if result["d3d12_sdk_version"] is None:
        problems.append("no D3D12SDKVersion export (a launcher or an installer, or not a runner of this family)")
    self_loaded = bool(result["xinput_delay_loaded"] and result["features"].get("xinput_self_load"))
    if not result["imports_xinput"] and not self_loaded:
        problems.append(NO_XINPUT + "%s: rbench's flight hook cannot load" % (
            " (only delay-loaded, and nothing shows that the program loads the copy beside it)"
            if result["xinput_delay_loaded"] else ""))
    if not result["prefix"]:
        problems.append(NO_PREFIX + " (<P>_DATA_DIR, <P>_CACHE_DIR, <P>_SHADER_REPLACE, ...)")
    result["problems"] = problems
    warnings = []
    if result["subsystem"] != "console":
        warnings.append("not a console program (subsystem %s)" % result["subsystem"])
    if not result["features"].get("execute_flag"):
        warnings.append("no --execute option found in the program")
    if not result["build_id"]:
        warnings.append(NO_BUILD_ID)
    if self_loaded and not result["imports_xinput"]:
        warnings.append("this runner loads xinput1_4.dll by its own code, after its start: the flight hook gets in "
                        "later than in other runners; the first flight shows whether it starts in time")
    if problems:
        result["reason"] = "not a runner rbench can fly: %s" % "; ".join(problems)
        result["warnings"] = warnings
        return result
    result["ok"] = True
    result["family"] = "larp"
    result["profile"] = _profile(result)
    result["warnings"] = warnings
    return result


def inspect(path):
    """The detection of design 4.2 for the program at path, read as bytes (never started):
    {ok, reason, machine, subsystem, d3d12_sdk_version, imports_xinput, prefix, build_id, exe_name, profile,
    sha256, bytes, problems, warnings, build_ids, prefix_candidates, imports, vc_runtime, d3d12_sdk_path, features,
    family, is_dll}. ok is False with reason (the technical reasons; refusal_words says it in plain words) for
    anything rbench cannot fly."""
    name = os.path.basename(path)
    try:
        size = os.path.getsize(path)
        if size > MAX_BYTES:
            return _refused(name, "the file is %d bytes long; a runner is far smaller" % size)
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as error:
        return _refused(name, "the file cannot be read: %s" % (error.strerror or error))
    return inspect_bytes(data, name)


def _refused(name, why):
    return {"ok": False, "reason": "not a runner rbench can fly: %s" % why, "problems": [why], "warnings": [],
            "exe_name": name, "sha256": None, "bytes": None, "machine": None, "subsystem": None, "is_dll": None,
            "d3d12_sdk_version": None, "d3d12_sdk_path": None, "imports_xinput": False, "prefix": None,
            "build_id": None, "build_ids": [], "features": {}, "profile": None, "family": None}


def _has(data, feature):
    return any(needle in data if isinstance(needle, bytes) else bool(needle.search(data))
               for needle in _FEATURES[feature])


def says(path, feature):
    """Whether the program at path has a text of that feature: for a build whose record is older than the feature. None
    when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(MAX_BYTES)
    except OSError:
        return None
    return _has(data, feature)


def has_runner_mark(path):
    """Whether the program at path exports D3D12SDKVersion, as every runner does (inspect_bytes) and hardly another
    program. Only these pages of it are read: it is asked of a program that runs, also during a flight. False when it
    cannot be read."""
    try:
        with open(path, "rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return "D3D12SDKVersion" in PEImage(data).exports()
    except (OSError, ValueError, struct.error):         # NotAProgram and mmap's word for an empty file are ValueErrors
        return False


def sdk_version_of_runtime(path):
    """The D3D12SDKVersion a D3D12Core.dll exports (the Agility runtime declares the version it is), or None."""
    try:
        with open(path, "rb") as handle:
            image = PEImage(handle.read(MAX_BYTES))
    except (OSError, NotAProgram):
        return None
    return image.export_u32(image.exports(), "D3D12SDKVersion")


# ---------------------------------------------------------------- a runner's launcher

HEAD_BYTES = 1 << 16            # so much of a program is enough for program_kind
_VERSION_KEY = "FileDescription\0".encode("utf-16-le")
# What installers and updaters are called (Microsoft's: vc_redist), and what the installer makers that most projects use
# leave in theirs: Inno Setup, NSIS, and WiX, whose bundles have a section of this name.
_SETUP_WORDS = ("unins", "install", "setup", "updat", "redist")
_SETUP_MARKS = (b"JR.Inno.Setup", b"Nullsoft.NSIS", b".wixburn")
# Programs with a window that come with runners and are no launchers.
_HELPER_WORDS = ("crash", "report", "python")


def program_kind(data):
    """"gui" or "console" for a program that a 64-bit PC can start, told by its first HEAD_BYTES; None for a DLL, a
    program for another processor, and what is no program."""
    try:
        image = PEImage(data)
    except NotAProgram:
        return None
    kind = SUBSYSTEMS.get(image.subsystem)
    fits = MACHINES.get(image.machine) in ("x64", "x86") and not image.characteristics & IMAGE_FILE_DLL
    return kind if fits and kind in ("gui", "console") else None


def description(data):
    """What a program says of itself in its version resource (FileDescription), "" when it says nothing."""
    at = data.find(_VERSION_KEY)
    while at >= 0:
        # Before the key stand the entry's length, the length of its text and 1 for "text"; a program that only asks
        # Windows for such an entry has the word without them.
        length, chars, kind = struct.unpack_from("<HHH", data, at - 6) if at >= 6 else (0, 0, 0)
        if kind == 1 and length >= 6 + len(_VERSION_KEY):
            start = at + len(_VERSION_KEY)
            start += 2 * (data[start:start + 2] == b"\0\0")          # the text begins at a multiple of 4
            text = data[start:min(start + 2 * chars, at - 6 + length)]
            return text.decode("utf-16-le", "replace").split("\0", 1)[0].strip()
        at = data.find(_VERSION_KEY, at + 2)
    return ""


def names_launcher(name):
    """Whether a file name says that the program is a launcher."""
    return any(word in name.lower() for word, one, _several in _KINDS if one == _LAUNCHER[0])


def installer(data, name, described=True):
    """Whether a program is an installer or an updater, by its file name, by what an installer maker leaves in it, or,
    with described, by what it says of itself: a launcher too may say that it installs or updates."""
    said = name.lower() + (" " + description(data).lower() if described else "")
    return any(word in said for word in _SETUP_WORDS) or any(mark in data for mark in _SETUP_MARKS)


def may_be_launcher(data, name):
    """Whether a program that came with a runner may be the runner's launcher: it has a window, and it is no runner, no
    installer and no helper."""
    said = name.lower() + " " + description(data).lower()
    if program_kind(data) != "gui" or installer(data, name) or any(word in said for word in _HELPER_WORDS):
        return False
    try:
        return "D3D12SDKVersion" not in PEImage(data).exports()
    except struct.error:                        # a damaged table
        return False


# ---------------------------------------------------------------- a refusal in plain words

# A refusal is one text: what is the case for the user, what to do, then DETAILS and the technical reasons (they
# help when a problem is reported). The window shows the details in a line of their own (web/views/runners.js).
DETAILS = " Details: "
# The heading of the timed run's card on the Run tab (web/views/run.js) and of its part of the user guide.
TIMED_CARD = "Timed run: any runner, played by hand"
LATE = ("This runner loads its controller file too late for rbench's flight, so rbench cannot fly it on the camera "
        "route.")
NO_SETTINGS = ("This program does not read the settings rbench gives a runner, so rbench cannot fly it on the camera "
               "route.")
# A timed run records any program that is running with a window (timed.py): it needs no runner in the library.
TIMED_RUN = ('You can still measure it: start the game yourself and record a timed run on the Run tab, under "%s".'
             % TIMED_CARD)
# The ways to the runner's own program, the nearer one first: for a program that was picked; for a zip, which may well
# be the release's main one, so nobody is told to take that; and where a launcher was found, picked or in a zip: some
# releases hold only that, and it makes the runner's program on the user's PC.
OWN_PROGRAM = ("Pick the runner's own program in the folder where it is installed (Pick program), or add the "
               "release's main Windows zip (Download release).")
OTHER_ZIP = ("Add another Windows zip of the release if it has one (Download release), or pick the runner's own "
             "program in the folder where it is installed (Pick program).")
RUN_LAUNCHER = ("Start the launcher yourself: it may set the runner up on this PC. Then add the runner's own program "
                "with Pick program. An older release may still hold that program.")
ZIP_LAUNCHER = ("Add another Windows zip of the release if it has one (Download release). If not, start the launcher "
                "yourself: it may set the runner up on this PC. Then add the runner's own program with Pick program. "
                "An older release may still hold that program.")
# What a program that is no runner is, told by a word in its file name: (the word, one of them, several of them).
# No runner is known by its name here; these are the words publishers use for what comes with a runner. Where the
# name tells nothing, the processor the program is made for may.
_LAUNCHER = ("a launcher", "launchers")
_KINDS = (("unins", "an uninstaller", "uninstallers"), ("install", "an installer", "installers"),
          ("setup", "an installer", "installers"), ("updat", "an updater", "updaters"),
          ("launch",) + _LAUNCHER, ("lanceur",) + _LAUNCHER)
_32_BIT = ("a 32-bit program", "32-bit programs")
_OTHER_PROCESSOR = ("a program for another kind of processor", "programs for another kind of processor")


def _cause(detection):
    """Why one program was refused: "late" (a runner in every respect but the controller file: its only problem is
    the one about xinput1_4.dll), "settings" (it has the export, as every Direct3D 12 game of this kind, but not a
    runner's settings, and its name does not say that it is something else) or "none" (no runner at all: a
    launcher, an installer, a 32-bit program, a damaged file)."""
    problems = detection.get("problems") or []
    others = [text for text in problems if not text.startswith(NO_XINPUT)]
    if problems and not others:
        return "late"
    if others and all(text.startswith(NO_PREFIX) for text in others) and not _named_kind(detection):
        return "settings"
    return "none"


def _named_kind(detection):
    """(one of them, several of them) for a program whose file name says what it is, or None."""
    stem = os.path.splitext(str(detection.get("exe_name") or ""))[0].lower()
    return next(((one, several) for word, one, several in _KINDS if word in stem), None)


def _processor_kind(detection):
    """(one of them, several of them) for a program that is not made for 64-bit x64 processors, or None."""
    machine = detection.get("machine")
    return _32_BIT if machine == "x86" else _OTHER_PROCESSOR if machine not in (None, "x64") else None


def _kind(detection):
    """What the program's name tells, else what its processor tells; None when nothing tells what the program is."""
    return _named_kind(detection) or _processor_kind(detection)


def _listed(words):
    return words[0] if len(words) == 1 else "%s and %s" % (", ".join(words[:-1]), words[-1])


def _no_runner(refused, one):
    """The sentence for programs none of which is a runner: what they are, where their names or processors tell.
    rbench knows no runner by name, so a program that nothing is known of is only said not to be of a kind rbench
    can fly; a launcher beside such programs is named, because the advice is about it. A program for another
    processor may be a build of a runner: it is said to be that, not to be none."""
    if one:
        if not refused or refused[0].get("machine") is None:
            return "This file is not a program rbench can read."
        named, made_for = _named_kind(refused[0]), _processor_kind(refused[0])
        if named:
            return "This program is %s, not a runner." % named[0]
        if made_for:
            return "This is %s, so rbench cannot fly it." % made_for[0]
        return "This program is not a runner of a kind rbench can fly."
    if not refused:
        return "This file holds no program at all."
    kinds = [_kind(found) for found in refused]
    if not all(kinds):
        launchers = kinds.count(_LAUNCHER)
        return "This file holds %sno runner program of a kind rbench can fly." % (
            "%s, but " % _LAUNCHER[launchers > 1] if launchers else "")
    counts = {}
    for kind in kinds:
        counts[kind] = counts.get(kind, 0) + 1
    return "This file holds no runner program, only %s." % _listed(
        [kind[0] if count == 1 else kind[1] for kind, count in counts.items()])


def refusal_words(detections, one=False):
    """Why rbench can fly none of these programs, for the user: {"cause", "headline", "advice"}. detections are
    those of every program of a release's zip, or of the one program that was picked or built (one=True). The
    headline is one plain sentence that says what is the case, the advice what to do; both are chosen from what
    the programs are, so every way of adding a runner says the same for the same cause.

    When several causes meet, the one nearest to a runner counts: "late" (a program that is a runner but for its
    controller file) before "settings" before "none" (a file with such a runner and a launcher is about the
    runner). Programs rbench can fly are left out: this is about a refusal."""
    refused = [found for found in detections if not found.get("ok")]
    causes = {_cause(found) for found in refused}
    if "late" in causes:
        return {"cause": "late", "headline": LATE, "advice": TIMED_RUN}
    if "settings" in causes:
        return {"cause": "settings", "headline": NO_SETTINGS, "advice": TIMED_RUN}
    # Only a launcher that starts on this PC (a 32-bit one does) is one to start.
    starts = any(_named_kind(found) == _LAUNCHER and found.get("machine") in ("x64", "x86") for found in refused)
    picked, zipped = (RUN_LAUNCHER, ZIP_LAUNCHER) if starts else (OWN_PROGRAM, OTHER_ZIP)
    return {"cause": "none", "headline": _no_runner(refused, one), "advice": picked if one else zipped}


def with_details(plain, details):
    """A refusal's text: the plain sentences, then DETAILS and the technical reasons (none: the sentences alone)."""
    return plain + DETAILS + details if details else plain


def refusal_text(detections, details, one=False):
    """The refusal of these programs as one text: refusal_words' headline and advice, then the technical reasons."""
    words = refusal_words(detections, one)
    return with_details("%s %s" % (words["headline"], words["advice"]), details)
