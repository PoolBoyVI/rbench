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
  run ids     no run id in Kelvaroq's form (date-time-32 hex digits) unless listed in the allow file
  spdx        every source file names SPDX-License-Identifier: GPL-3.0-or-later in its first lines
  license     LICENSE is the verbatim GPL-3.0 text (always enforced)
  private     the maintainer's private deny list, when RBENCH_PRIVATE_DENYLIST is set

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
KELVAROQ_RUN_ID = re.compile(r"\b\d{8}-\d{6}-[0-9a-f]{32}\b")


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


_TEXTS = None


def texts():
    """[(name, text)] of every text file, read once."""
    global _TEXTS
    if _TEXTS is None:
        _TEXTS = []
        for name in repository_files():
            try:
                with open(os.path.join(ROOT, name), "rb") as handle:
                    text = decode(handle.read())
            except OSError:
                continue
            if text is not None:
                _TEXTS.append((name, text))
    return _TEXTS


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


def hits_run_ids(allowed):
    return [hit for hit in hits_regex(KELVAROQ_RUN_ID, skip=(SELF, ALLOW)) if hit[2].lower() not in allowed["run-id"]]


def hits_spdx():
    found = []
    for name, text in texts():
        if not name.lower().endswith(SOURCE_SUFFIXES) or matches(name, NOT_SOURCE):
            continue
        head = text.lstrip("\ufeff").split("\n", SPDX_WITHIN_LINES)[:SPDX_WITHIN_LINES]
        if not any(SPDX_LINE in line for line in head):
            found.append((name, 1, "no `%s` in the first %d lines" % (SPDX_LINE, SPDX_WITHIN_LINES)))
    return found


def hits_private(path):
    """Hits of the maintainer's deny list, named by entry number only."""
    with open(path, encoding="utf-8") as handle:
        literals = [line.rstrip("\r\n") for line in handle if line.strip() and not line.startswith("#")]
    found = []
    for name, text in texts():
        lowered = text.lower()
        for index, literal in enumerate(literals, 1):
            at = lowered.find(literal.lower())
            if at >= 0:
                found.append((name, line_of(text, at), "private deny-list entry %d" % index))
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
    ("analysis", "binary-analysis traces", lambda a: hits_regex(CODE_ADDRESS, ANALYSIS_WORDS)),
    ("provenance", "real-excerpt markers or references to private notes", lambda a: hits_regex(PROVENANCE)),
    ("emails", "e-mail addresses", lambda a: hits_emails()),
    ("hardware", "graphics card models", lambda a: hits_regex(GPU_MODEL)),
    ("run ids", "run ids in Kelvaroq's form (allow file, kind run-id)", lambda a: hits_run_ids(a)),
    ("spdx", "source files without the SPDX line", lambda a: hits_spdx()),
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
        self.assertTrue(KELVAROQ_RUN_ID.search("runs\\20260101-000000-" + "0" * 32))
        self.assertFalse(KELVAROQ_RUN_ID.search("20261215T061500Z-vodka-a"))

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
