# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""The repository must stay publishable: nothing that describes one PC, one person or one run, nothing taken
from a closed product, and every source file under the project's licence.

This file is public, so it names no private string: its rules are generic. A maintainer adds a private deny list
(one literal per line, kept OUTSIDE the repository) with RBENCH_PRIVATE_DENYLIST=<path>; every literal in it must
then be absent from every file. Hits of that list are reported by number, never by their text.

Rules (each one test):
  paths       a drive path (C:\\..., D:/...) only under a documented placeholder root
  users       a profile folder (\\Users\\<name>) only with a documented placeholder name
  hashes      every 64-hex value explained in tests/publishable-allow.txt (by value, or for a whole pin file)
  analysis    no binary-analysis traces: 0x18xxxxxxx code addresses, "disassembl...", "decompil..."
  provenance  no "REAL excerpt" marker and no reference to private notes or briefs
  emails      no e-mail address except no-reply and example addresses
  hardware    no graphics card model (GeForce/RTX/GTX/Radeon RX/Arc with a model number)
  run ids     no run id of another tool's form (date-time-32 hex digits) unless listed in the allow file, in a file or
              in a file's path
  spdx        every source file names SPDX-License-Identifier: GPL-3.0-or-later in its first lines (also the
              Python tools under tests/fixtures; the constructed data there is no source)
  png         no PNG text or Exif chunk (tEXt, iTXt, zTXt, eXIf): a screenshot tool may write the PC, the user or
              the time into them
  license     LICENSE is the verbatim GPL-3.0 text (always enforced)
  private     the maintainer's private deny list, when RBENCH_PRIVATE_DENYLIST is set, in files and in file paths

A binary file is read as its strings: every run of 4 or more printable ASCII characters and every run of 4 or
more UTF-16LE characters, one per line (a hit's line number is then the number of the string); a PNG's compressed
image data (IDAT) is left out, its bytes are noise. Every rule above reads those strings as it reads a text file.

Mode: the rules report their hits (on stderr) and pass, so that work packages are not blocked by each other's
unfinished files, until the marker file tests/publishable-enforce.txt exists or RBENCH_PUBLISHABLE_ENFORCE=1 is
set (the release workflow); then any hit fails. The licence text check always enforces.

    python -I tests/test_publishable.py            report (or enforce, see above)
    python -I tests/test_publishable.py --report   print every hit, grouped by file, and exit 0
"""
import fnmatch
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOW_FILE = os.path.join(ROOT, "tests", "publishable-allow.txt")
ENFORCE_MARKER = os.path.join(ROOT, "tests", "publishable-enforce.txt")
ENFORCE_ENV = "RBENCH_PUBLISHABLE_ENFORCE"
DENYLIST_ENV = "RBENCH_PRIVATE_DENYLIST"
SELF = "tests/test_publishable.py"
ALLOW = "tests/publishable-allow.txt"

# The verbatim GPL-3.0 text as the FSF publishes it (35,149 bytes with LF line ends).
GPL3_SHA256 = "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986"
SPDX_LINE = "SPDX-License-Identifier: GPL-3.0-or-later"
SPDX_WITHIN_LINES = 5
# Files that are source code and carry the SPDX line (the comment form of their language).
SOURCE_SUFFIXES = (".py", ".pyw", ".c", ".h", ".cpp", ".hpp", ".rc", ".def", ".cmd", ".bat", ".ps1", ".js", ".mjs",
                   ".css", ".html", ".htm", ".iss", ".yml", ".yaml", ".toml", ".spec", ".manifest", ".svg")
# Never source: licence texts of others, constructed data, the files that only list or mark.
NOT_SOURCE = ("LICENSE", "LICENSES/*", "tests/fixtures/*", "tests/publishable-*.txt")
# ... but the Python tools that make the constructed data are source like any other.
FIXTURE_TOOLS = ("tests/fixtures/*.py",)
# Microsoft's licence terms of the WebView2 Runtime, verbatim: their own clause forbids to "decompile or disassemble"
# the software, which is a licence's wording and no trace of an analysis.
THIRD_PARTY_TERMS = "installer/licenses/WebView2-distribution.txt"
SKIP_DIRS = {".git", "__pycache__", "build", "dist", ".venv", "venv", "node_modules"}

DRIVE_PATH = re.compile(r"(?<![A-Za-z0-9_%$\\/])([A-Za-z]:(?:\\\\|\\|/)[^\s\"'`,;|<>*?)\]}]*)")
USER_DIR = re.compile(r"[\\/]Users(?:\\\\|\\|/)([^\\/\s\"'`,;:)\]]+)", re.IGNORECASE)
HEX64 = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{64}(?![0-9A-Fa-f])")
CODE_ADDRESS = re.compile(r"\b0x18[0-9A-Fa-f]{7}\b")
ANALYSIS_WORDS = re.compile(r"(?i)\bdisassembl\w*|\bdecompil\w*")
PROVENANCE = re.compile(r"(?i)REAL excerpt|(?<![\w.])(?:notes|briefs)[\\/][\w.-]+")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
EMAIL_ALLOWED = re.compile(r"(?i)(?:^|[.@])(?:noreply|no-reply)@|@users\.noreply\.github\.com$|@example\.(?:com|org|net)$"
                           r"|^git@github\.com$")  # the SSH clone address form, not a person's address
GPU_MODEL = re.compile(r"\b(?:GeForce|Quadro|TITAN)\b[^\n,;]{0,12}?\d{3,4}|\b(?:RTX|GTX)\s?[A-Z]?\d{3,4}\b"
                       r"|\bRadeon\b[^\n,;]{0,8}?\d{3,4}|\bRX\s?\d{4}\b|\bArc\s[AB]\d{3}\b")
FOREIGN_RUN_ID = re.compile(r"\b\d{8}-\d{6}-[0-9a-f]{32}\b")
ASCII_RUN = re.compile(rb"[\t\x20-\x7e]{4,}")
UTF16_RUN = re.compile(rb"(?:[\t\x20-\x7e]\x00){4,}")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_METADATA = (b"tEXt", b"iTXt", b"zTXt", b"eXIf")


# ---------------------------------------------------------------- the files

def repository_files():
    """Paths (relative, with /) of the files the repository holds or would add: tracked and untracked, not ignored."""
    try:
        done = subprocess.run(["git", "-C", ROOT, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                              capture_output=True, check=True, timeout=60)
        names = sorted(set(name for name in done.stdout.decode("utf-8").split("\0") if name))
        return [name for name in names if os.path.isfile(os.path.join(ROOT, name))]
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        found = []
        for folder, dirs, files in os.walk(ROOT):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            found += [os.path.relpath(os.path.join(folder, name), ROOT).replace("\\", "/") for name in files]
        return sorted(found)


def decode(data):
    """The text of a file, or None for a binary one."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", "replace")


def png_chunks(data):
    """[(type, body)] of a PNG's chunks, in order; [] when data is not a PNG. A cut-off chunk ends the list."""
    if not data.startswith(PNG_SIGNATURE):
        return []
    chunks, at = [], len(PNG_SIGNATURE)
    while at + 8 <= len(data):
        length = int.from_bytes(data[at:at + 4], "big")
        kind = data[at + 4:at + 8]
        body = data[at + 8:at + 8 + length]
        chunks.append((kind, body))
        if kind == b"IEND" or len(body) < length:
            break
        at += 12 + length
    return chunks


def binary_strings(data):
    """The strings of a binary file, one per line: runs of 4 or more printable ASCII characters, then runs of 4 or
    more UTF-16LE characters. A PNG's compressed image data is left out."""
    if data.startswith(PNG_SIGNATURE):
        data = b"\0".join(kind + b"\0" + body for kind, body in png_chunks(data) if kind != b"IDAT")
    runs = [match.group(0).decode("ascii") for match in ASCII_RUN.finditer(data)]
    runs += [match.group(0).decode("utf-16-le") for match in UTF16_RUN.finditer(data)]
    return "\n".join(runs)


def png_metadata(data):
    """The names of the text and Exif chunks of a PNG (none for any other file)."""
    return [kind.decode("ascii", "replace") for kind, _body in png_chunks(data) if kind in PNG_METADATA]


_TEXTS = None
_PNG = None


def texts():
    """[(name, text)] of every file, read once: a text file's text, a binary file's strings (binary_strings)."""
    global _TEXTS, _PNG
    if _TEXTS is None:
        _TEXTS, _PNG = [], []
        for name in repository_files():
            try:
                with open(os.path.join(ROOT, name), "rb") as handle:
                    data = handle.read()
            except OSError:
                continue
            text = decode(data)
            if text is None:
                text = binary_strings(data)
                found = png_metadata(data)
                if found:
                    _PNG.append((name, found))
            _TEXTS.append((name, text))
    return _TEXTS


def png_hits():
    texts()
    return [(name, 1, "PNG chunk %s (text or Exif metadata)" % kind) for name, kinds in _PNG for kind in kinds]


def matches(name, patterns):
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def line_of(text, index):
    return text.count("\n", 0, index) + 1


# ---------------------------------------------------------------- the allow file

def read_allow(path=ALLOW_FILE):
    """{kind: {value: reason}} from the allow file: lines `kind | value | why it is public`, # comments."""
    allowed = {"root": {}, "user": {}, "sha256": {}, "pins": {}, "run-id": {}}
    if not os.path.isfile(path):
        return allowed
    with open(path, encoding="utf-8") as handle:
        for number, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [part.strip() for part in line.split("|")]
            if len(parts) != 3 or parts[0] not in allowed or not parts[1] or not parts[2]:
                raise ValueError("%s line %d: write `kind | value | why it is public` with kind one of %s"
                                 % (ALLOW, number, ", ".join(sorted(allowed))))
            kind, value, reason = parts
            allowed[kind][value.lower() if kind in ("sha256", "run-id") else value] = reason
    return allowed


MADE_UP_DRIVE_PATH = re.compile(r"[A-Za-z]:\\(?:\w(?:\\|(?![\w.~$\\-]))|(?![\w.~$\\-]))")


def _plain_path(text):
    return text.replace("\\\\", "\\").replace("/", "\\")


def path_is_allowed(path, roots):
    """A drive path (the text from its drive letter on) under one of the placeholder roots: case-insensitive, whole
    folder names; a root may hold spaces. A bare drive ("C:\\") and a first folder of one character ("C:\\x\\...",
    plainly made up) are allowed."""
    plain = _plain_path(path)
    if MADE_UP_DRIVE_PATH.match(plain):
        return True
    lowered = plain.lower()
    for root in roots:
        root = _plain_path(root).rstrip("\\").lower()
        if lowered.startswith(root):
            rest = plain[len(root):]
            if not rest or rest[0] == "\\" or not (rest[0].isalnum() or rest[0] in "_-.~$"):
                return True
    return False


# ---------------------------------------------------------------- the rules

def hits_paths(allowed):
    found = []
    for name, text in texts():
        if name in (SELF, ALLOW):
            continue
        for match in DRIVE_PATH.finditer(text):
            if not path_is_allowed(text[match.start():match.start() + 300], allowed["root"]):
                found.append((name, line_of(text, match.start()), match.group(1)[:80]))
    return found


def hits_users(allowed):
    placeholders = {value.lower() for value in allowed["user"]}
    found = []
    for name, text in texts():
        if name in (SELF, ALLOW):
            continue
        for match in USER_DIR.finditer(text):
            user = match.group(1).strip("\\").lower()
            if user not in placeholders:
                found.append((name, line_of(text, match.start()), match.group(0)[:80]))
    return found


def hits_hashes(allowed):
    pins = list(allowed["pins"])
    found = []
    for name, text in texts():
        if name in (SELF, ALLOW) or matches(name, pins):
            continue
        for match in HEX64.finditer(text):
            if match.group(0).lower() not in allowed["sha256"]:
                found.append((name, line_of(text, match.start()), match.group(0)))
    return found


def hits_regex(*patterns, skip=(SELF,)):
    found = []
    for name, text in texts():
        if name in skip:
            continue
        for pattern in patterns:
            for match in pattern.finditer(text):
                found.append((name, line_of(text, match.start()), match.group(0)[:80]))
    return found


def hits_emails():
    found = []
    for name, text in texts():
        if name == SELF:
            continue
        for match in EMAIL.finditer(text):
            if not EMAIL_ALLOWED.search(match.group(0)):
                found.append((name, line_of(text, match.start()), match.group(0)))
    return found


def path_hits(pattern, files=None):
    """Matches of pattern in the paths of the files (line 0: the path itself)."""
    return [(name, 0, "in the file's path: %s" % match.group(0)[:80])
            for name, _text in (texts() if files is None else files) for match in pattern.finditer(name)]


def hits_run_ids(allowed, files=None):
    found = [hit for hit in hits_regex(FOREIGN_RUN_ID, skip=(SELF, ALLOW))] if files is None else [
        (name, line_of(text, match.start()), match.group(0)) for name, text in files
        for match in FOREIGN_RUN_ID.finditer(text)]
    found += [(name, line, text) for name, line, text in path_hits(FOREIGN_RUN_ID, files)]
    return [hit for hit in found if FOREIGN_RUN_ID.search(hit[2]).group(0).lower() not in allowed["run-id"]]


def carries_spdx(name):
    """Whether a file is source code, which names the licence in its first lines."""
    if not name.lower().endswith(SOURCE_SUFFIXES):
        return False
    return matches(name, FIXTURE_TOOLS) or not matches(name, NOT_SOURCE)


def hits_spdx(files=None):
    found = []
    for name, text in (texts() if files is None else files):
        if not carries_spdx(name):
            continue
        head = text.lstrip("\ufeff").split("\n", SPDX_WITHIN_LINES)[:SPDX_WITHIN_LINES]
        if not any(SPDX_LINE in line for line in head):
            found.append((name, 1, "no `%s` in the first %d lines" % (SPDX_LINE, SPDX_WITHIN_LINES)))
    return found


def hits_private(path, files=None):
    """Hits of the maintainer's deny list in the files and in their paths, named by entry number only."""
    with open(path, encoding="utf-8") as handle:
        literals = [line.rstrip("\r\n") for line in handle if line.strip() and not line.startswith("#")]
    found = []
    for name, text in (texts() if files is None else files):
        lowered, path_lowered = text.lower(), name.lower()
        for index, literal in enumerate(literals, 1):
            at = lowered.find(literal.lower())
            if at >= 0:
                found.append((name, line_of(text, at), "private deny-list entry %d" % index))
            if literal.lower() in path_lowered:
                found.append((name, 0, "private deny-list entry %d in the file's path" % index))
    return found


def license_problem():
    """None when LICENSE is the verbatim GPL-3.0 text (line ends taken as LF), else what is wrong."""
    path = os.path.join(ROOT, "LICENSE")
    if not os.path.isfile(path):
        return "LICENSE is missing"
    with open(path, "rb") as handle:
        data = handle.read().replace(b"\r\n", b"\n")
    digest = hashlib.sha256(data).hexdigest()
    if digest != GPL3_SHA256:
        return "LICENSE is not the verbatim GPL-3.0 text: sha256 %s, not %s" % (digest, GPL3_SHA256)
    return None


# ---------------------------------------------------------------- the tests

def enforcing():
    return os.path.isfile(ENFORCE_MARKER) or os.environ.get(ENFORCE_ENV, "") not in ("", "0")


def describe(hits):
    return "\n".join("  %s:%d: %s" % hit for hit in hits)


RULES = [
    ("paths", "drive paths outside the placeholder roots (allow file, kind root)", lambda a: hits_paths(a)),
    ("users", "profile folders of a real account (allow file, kind user)", lambda a: hits_users(a)),
    ("hashes", "64-hex values not explained (allow file, kinds sha256 and pins)", lambda a: hits_hashes(a)),
    ("analysis", "binary-analysis traces", lambda a: hits_regex(CODE_ADDRESS, ANALYSIS_WORDS,
                                                               skip=(SELF, THIRD_PARTY_TERMS))),
    ("provenance", "real-excerpt markers or references to private notes", lambda a: hits_regex(PROVENANCE)),
    ("emails", "e-mail addresses", lambda a: hits_emails()),
    ("hardware", "graphics card models", lambda a: hits_regex(GPU_MODEL)),
    ("run ids", "run ids of another tool's form (allow file, kind run-id)", lambda a: hits_run_ids(a)),
    ("spdx", "source files without the SPDX line", lambda a: hits_spdx()),
    ("png", "PNG text or Exif chunks", lambda a: png_hits()),
]


class Publishable(unittest.TestCase):
    """One test per rule; see the module text for the report and enforce modes."""

    @classmethod
    def setUpClass(cls):
        cls.allowed = read_allow()
        cls.enforce = enforcing()

    def check(self, rule):
        key, what, finder = next(item for item in RULES if item[0] == rule)
        hits = finder(self.allowed)
        if not hits:
            return
        text = "%d %s:\n%s" % (len(hits), what, describe(hits))
        if self.enforce:
            self.fail(text)
        sys.stderr.write("\n[publishable report, rule %s] %s\n" % (key, text))

    def test_paths(self):
        self.check("paths")

    def test_users(self):
        self.check("users")

    def test_hashes(self):
        self.check("hashes")

    def test_analysis(self):
        self.check("analysis")

    def test_provenance(self):
        self.check("provenance")

    def test_emails(self):
        self.check("emails")

    def test_hardware(self):
        self.check("hardware")

    def test_run_ids(self):
        self.check("run ids")

    def test_spdx(self):
        self.check("spdx")

    def test_png_metadata(self):
        self.check("png")

    def test_license_is_the_verbatim_gpl3_text(self):
        self.assertIsNone(license_problem())

    def test_private_deny_list(self):
        path = os.environ.get(DENYLIST_ENV)
        if not path:
            self.skipTest("%s is not set (a maintainer's own list, kept outside the repository)" % DENYLIST_ENV)
        full = os.path.abspath(path)
        self.assertFalse(os.path.normcase(full).startswith(os.path.normcase(ROOT + os.sep)),
                         "the private deny list must be kept outside the repository")
        hits = hits_private(full)
        if hits and self.enforce:
            self.fail("%d hit(s) of the private deny list:\n%s" % (len(hits), describe(hits)))
        if hits:
            sys.stderr.write("\n[publishable report, private deny list] %d hit(s):\n%s\n" % (len(hits), describe(hits)))


class Rules(unittest.TestCase):
    """The rules themselves, on constructed text."""

    def test_drive_paths(self):
        roots = ["C:\\work", "D:\\cache", "C:\\Program Files"]
        found = [m.group(1) for m in DRIVE_PATH.finditer(
            'a C:\\work\\runs\\x b "D:\\\\cache\\\\y" E:\\elsewhere\\z http://host/p C:/Program Files/q %X%\\C:\\no')]
        self.assertEqual(found, ["C:\\work\\runs\\x", "D:\\\\cache\\\\y", "E:\\elsewhere\\z", "C:/Program"])
        self.assertTrue(path_is_allowed("C:\\work\\runs\\x b", roots))
        self.assertTrue(path_is_allowed('D:\\\\cache\\\\y" E:', roots))
        self.assertTrue(path_is_allowed("c:/WORK/x", roots))
        self.assertTrue(path_is_allowed("C:/Program Files/q %X%", roots))
        self.assertTrue(path_is_allowed("C:\\ and", roots))
        self.assertTrue(path_is_allowed("C:\\work", roots))
        self.assertTrue(path_is_allowed("C:\\x\\data and", roots))
        self.assertTrue(path_is_allowed('D:\\\\d" b', roots))
        self.assertFalse(path_is_allowed("C:\\xy\\data", roots))
        self.assertFalse(path_is_allowed("C:\\x.exe", roots))
        self.assertFalse(path_is_allowed("C:\\workshop\\x", roots))
        self.assertFalse(path_is_allowed("C:\\Program Filesx\\y", roots))
        self.assertFalse(path_is_allowed("E:\\elsewhere\\z", roots))

    def test_user_folders(self):
        names = [m.group(1) for m in USER_DIR.finditer("C:\\Users\\someone\\AppData x /Users/pat/y C:\\\\Users\\\\kim\\\\z")]
        self.assertEqual(names, ["someone", "pat", "kim"])

    def test_hashes(self):
        value = "ab" * 32
        self.assertEqual(HEX64.findall("x %s y %s0 z" % (value, value)), [value])

    def test_analysis_and_provenance(self):
        self.assertTrue(CODE_ADDRESS.search("at 0x1800112D0"))
        self.assertFalse(CODE_ADDRESS.search("at 0x7ff6c2400000"))
        self.assertTrue(ANALYSIS_WORDS.search("from the Disassembly of"))
        self.assertTrue(PROVENANCE.search("see notes\\route-spec.md"))
        self.assertTrue(PROVENANCE.search("# REAL excerpt: a log"))
        self.assertFalse(PROVENANCE.search("verdict_notes(run)"))

    def test_emails(self):
        found = [m.group(0) for m in EMAIL.finditer("a@b.org 1+x@users.noreply.github.com noreply@github.com q@example.com"
                                                    " git@github.com:o/r.git agit@github.com")]
        self.assertEqual([item for item in found if not EMAIL_ALLOWED.search(item)], ["a@b.org", "agit@github.com"])

    def test_hardware(self):
        for text in ("NVIDIA GeForce RTX 3070 Ti", "RTX 2060", "GTX1660", "AMD Radeon RX 6700 XT", "RX 5700",
                     "Intel Arc A380"):
            self.assertTrue(GPU_MODEL.search(text), text)
        for text in ("NVIDIA", "the RTX path", "Test GPU", "Radeon", "frame=8742"):
            self.assertFalse(GPU_MODEL.search(text), text)

    def test_run_ids(self):
        self.assertTrue(FOREIGN_RUN_ID.search("runs\\20260101-000000-" + "0" * 32))
        self.assertFalse(FOREIGN_RUN_ID.search("20261215T061500Z-alder-a"))

    def test_spdx_also_reads_the_tools_that_make_the_fixtures(self):
        tools = ["tests/fixtures/advanced/make_runs.py", "tests/fixtures/advanced/make_examples.py",
                 "tests/fixtures/compare/make_fixtures.py"]
        data = ["tests/fixtures/virage/tracks/virage-reference.toml", "tests/fixtures/advanced/examples/run.json",
                "LICENSES/a-licence.py", "tests/publishable-allow.txt"]
        for name in tools + ["rbench/api.py", "rbench/web/app.js"]:
            self.assertTrue(carries_spdx(name), name)
        for name in data:
            self.assertFalse(carries_spdx(name), name)
        # A tool without the line is a hit; constructed data never is; a tool that has it is none.
        bare = "import json\n"
        found = hits_spdx([(name, bare) for name in tools + data] + [("tests/fixtures/pe/pe_builder.py",
                                                                      "# %s\n%s" % (SPDX_LINE, bare))])
        self.assertEqual([hit[0] for hit in found], tools)
        # Every Python file the repository holds under tests/fixtures is read by the rule.
        held = [name for name in repository_files() if name.startswith("tests/fixtures/") and name.endswith(".py")]
        self.assertIn("tests/fixtures/advanced/make_runs.py", held)
        self.assertTrue(all(carries_spdx(name) for name in held))

    def test_binary_files_are_read_as_their_strings(self):
        # Review KF-3: a binary file is no hiding place; its ASCII and UTF-16LE strings of 4 or more characters are
        # read by every rule.
        data = (b"\x00\x01abc\x00" + b"C:\\Users\\kim\\x" + b"\x00\xff" + "D:\\data\\y".encode("utf-16-le")
                + b"\x00\x00" + "abc".encode("utf-16-le") + b"\x02\x03")
        self.assertIsNone(decode(data))
        strings = binary_strings(data).split("\n")
        self.assertEqual(strings, ["C:\\Users\\kim\\x", "D:\\data\\y"])
        self.assertEqual([m.group(1) for m in USER_DIR.finditer("\n".join(strings))], ["kim"])

    @staticmethod
    def png(*chunks):
        def chunk(kind, body):
            return (len(body).to_bytes(4, "big") + kind + body
                    + (zlib.crc32(kind + body) & 0xFFFFFFFF).to_bytes(4, "big"))
        header = (1).to_bytes(4, "big") * 2 + bytes([8, 0, 0, 0, 0])
        return PNG_SIGNATURE + chunk(b"IHDR", header) + b"".join(chunk(kind, body) for kind, body in chunks) \
            + chunk(b"IEND", b"")

    def test_png_text_and_exif_chunks_are_refused(self):
        plain = self.png((b"IDAT", zlib.compress(b"\x00\x00")))
        self.assertEqual(png_metadata(plain), [])
        self.assertEqual([kind for kind, _body in png_chunks(plain)], [b"IHDR", b"IDAT", b"IEND"])
        tagged = self.png((b"tEXt", b"Software\x00a tool"), (b"IDAT", zlib.compress(b"\x00\x00")),
                          (b"iTXt", b"Comment\x00\x00\x00\x00\x00text"),
                          (b"zTXt", b"Author\x00\x00" + zlib.compress(b"x")), (b"eXIf", b"MM\x00*"))
        self.assertEqual(png_metadata(tagged), ["tEXt", "iTXt", "zTXt", "eXIf"])
        self.assertIn("Software", binary_strings(tagged))
        # The compressed image data is not read as strings (its bytes are noise); every other chunk is.
        noisy = self.png((b"IDAT", b"C:\\Users\\zz\\random bytes"), (b"iCCP", b"C:\\Users\\kim\\icc\x00\x00"))
        self.assertEqual([m.group(1) for m in USER_DIR.finditer(binary_strings(noisy))], ["kim"])
        self.assertEqual(png_metadata(b"not a png"), [])

    def test_file_paths_are_read_by_the_run_id_and_private_rules(self):
        folder = tempfile.mkdtemp(prefix="rbench-deny-")
        self.addCleanup(shutil.rmtree, folder, True)
        deny = os.path.join(folder, "deny.txt")
        with open(deny, "w", encoding="utf-8") as handle:
            handle.write("# a comment\nsecret-name\n")
        files = [("tests/fixtures/Secret-Name/run.json", "{}"), ("docs/plain.md", "nothing"),
                 ("docs/inside.md", "a secret-name here")]
        self.assertEqual(hits_private(deny, files),
                         [("tests/fixtures/Secret-Name/run.json", 0, "private deny-list entry 1 in the file's path"),
                          ("docs/inside.md", 1, "private deny-list entry 1")])
        run_id = "20260101-000000-" + "0" * 32
        files = [("tests/fixtures/%s/result.json" % run_id, "{}"), ("docs/a.md", "x")]
        self.assertEqual(hits_run_ids({"run-id": {}}, files),
                         [("tests/fixtures/%s/result.json" % run_id, 0, "in the file's path: %s" % run_id)])
        self.assertEqual(hits_run_ids({"run-id": {run_id: "a test value"}}, files), [])

    def test_allow_file_lines(self):
        folder = tempfile.mkdtemp(prefix="rbench-allow-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "allow.txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("# comment\nroot | C:\\work | neutral\nsha256 | %s | a test value\n" % ("AB" * 32))
        allowed = read_allow(path)
        self.assertEqual(allowed["root"], {"C:\\work": "neutral"})
        self.assertIn("ab" * 32, allowed["sha256"])
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("sha256 | %s\n" % ("cd" * 32))
        with self.assertRaises(ValueError):
            read_allow(path)

    def test_the_allow_file_reads(self):
        allowed = read_allow()
        self.assertTrue(allowed["root"], "the placeholder roots are documented in the allow file")


def report():
    """Every hit of every rule, grouped by file."""
    allowed = read_allow()
    by_file = {}
    for key, _what, finder in RULES:
        for name, line, text in finder(allowed):
            by_file.setdefault(name, []).append((line, key, text))
    problem = license_problem()
    if problem:
        by_file.setdefault("LICENSE", []).append((1, "license", problem))
    path = os.environ.get(DENYLIST_ENV)
    if path:
        for name, line, text in hits_private(os.path.abspath(path)):
            by_file.setdefault(name, []).append((line, "private", text))
    total = 0
    for name in sorted(by_file):
        print(name)
        for line, key, text in sorted(by_file[name]):
            print("  %5d  %-10s %s" % (line, key, text))
            total += 1
    print("%d hit(s) in %d file(s); mode: %s" % (total, len(by_file), "enforce" if enforcing() else "report"))
    return 0


if __name__ == "__main__":
    if "--report" in sys.argv[1:]:
        sys.exit(report())
    unittest.main()
