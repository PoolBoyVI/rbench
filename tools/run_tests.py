# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Run every tests/test_*.py on its own, as the project requires (python -I <file>), and add up.

    python -I tools/run_tests.py [--only NAME[,NAME...]] [--skip NAME[,NAME...]] [--out FOLDER]
                                 [--timeout SECONDS] [--clean-machine] [--min-tests N] [--quiet]

Each file runs in a process of its own with the repository as the working folder, so one file's
imports, stand-ins and environment never leak into another's. One line per file, then the total:

    test_stats.py         ok        30 tests     0 skipped     0 failed     0.4 s
    ...
    TOTAL 30 files: 590 tests, 0 failed, 27 skipped; 0 files failed

A file fails when its process exits with a code other than 0, prints no unittest summary, or runs
no test. The exit code is 0 when no file failed (and the total reaches --min-tests), else 1.

--only          the files to run, with or without "test_" and ".py" (comma separated)
--skip          files not to run, named the same way: for a file another job runs where its tools are
                (CI's tests job skips test_proxy, which its MSVC job runs after building the proxy)
--out           a folder for one log per file (stdout and stderr as the file printed them)
--timeout       seconds one file may take (default 1800); a file that takes longer is ended and failed
--clean-machine run each file as on a PC without rbench or runners: LOCALAPPDATA, APPDATA and
                RBENCH_DATA_ROOT point to fresh empty folders, RBENCH_CONFIG and the other RBENCH_*
                variables are removed (except RBENCH_REAL_DATA, RBENCH_PRIVATE_DENYLIST,
                RBENCH_TEST_SCRATCH and RBENCH_PUBLISHABLE_ENFORCE)
--min-tests     fail when fewer tests ran in total (the suite's count must never go down)
--quiet         print a failed file's output only in its log (--out); the console names the tests that failed

Standard library only; runs on Python 3.12 and later.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, "tests")
DEFAULT_TIMEOUT_S = 1800.0
# Variables a clean-machine run keeps: opt-in real data, the maintainer's own deny list, scratch and gate mode.
KEEP_RBENCH = ("RBENCH_REAL_DATA", "RBENCH_PRIVATE_DENYLIST", "RBENCH_TEST_SCRATCH", "RBENCH_PUBLISHABLE_ENFORCE")
TAIL_LINES = 40
CREATE_NO_WINDOW = 0x08000000

RX_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
RX_RAN = re.compile(r"^Ran (\d+) tests? in [0-9.]+s\s*$", re.M)
RX_FAILED = re.compile(r"^(?:FAIL|ERROR|UNEXPECTED SUCCESS): .+$", re.M)
RX_STATUS = re.compile(r"^(OK|FAILED|NO TESTS RAN)(?: \(([^)]*)\))?\s*$", re.M)


class UsageError(Exception):
    pass


def parse_args(argv):
    options = {"only": None, "skip": [], "out": None, "timeout": DEFAULT_TIMEOUT_S, "clean": False,
               "min_tests": 0, "quiet": False}
    index = 0
    while index < len(argv):
        name = argv[index]
        if name in ("-h", "--help"):
            raise UsageError(__doc__)
        if name == "--clean-machine":
            options["clean"] = True
        elif name == "--quiet":
            options["quiet"] = True
        elif name in ("--only", "--skip", "--out", "--timeout", "--min-tests"):
            if index + 1 >= len(argv):
                raise UsageError("%s needs a value" % name)
            value = argv[index + 1]
            index += 1
            if name in ("--only", "--skip"):
                options[name[2:]] = [part.strip() for part in value.split(",") if part.strip()]
            elif name == "--out":
                options["out"] = os.path.abspath(value)
            else:
                try:
                    number = float(value) if name == "--timeout" else int(value)
                except ValueError:
                    raise UsageError("%s needs a number, not %r" % (name, value))
                if number <= 0 and name == "--timeout":
                    raise UsageError("--timeout must be above 0")
                options["timeout" if name == "--timeout" else "min_tests"] = number
        else:
            raise UsageError("unknown argument %r (see --help)" % name)
        index += 1
    return options


def normalise(name):
    """'stats', 'test_stats' and 'test_stats.py' all name tests/test_stats.py."""
    name = os.path.basename(name.replace("\\", "/"))
    if not name.endswith(".py"):
        name += ".py"
    if not name.startswith("test_"):
        name = "test_" + name
    return name


def discover(only=None):
    found = sorted(name for name in os.listdir(TESTS) if name.startswith("test_") and name.endswith(".py"))
    if not only:
        return found
    wanted = [normalise(name) for name in only]
    missing = [name for name in wanted if name not in found]
    if missing:
        raise UsageError("no such test file: %s" % ", ".join(missing))
    return [name for name in found if name in wanted]


def parse_summary(text):
    """unittest's summary of one file: {ran, failures, errors, skipped, status} or None without one."""
    text = RX_ANSI.sub("", text)
    ran = RX_RAN.findall(text)
    statuses = RX_STATUS.findall(text)
    if not statuses:
        return None
    status, detail = statuses[-1]
    counts = {"failures": 0, "errors": 0, "skipped": 0, "expected failures": 0, "unexpected successes": 0}
    for part in detail.split(","):
        key, _sep, value = part.strip().partition("=")
        if key in counts and value.strip().isdigit():
            counts[key] = int(value)
    return {"ran": int(ran[-1]) if ran else 0, "status": status, "failures": counts["failures"],
            "errors": counts["errors"] + counts["unexpected successes"], "skipped": counts["skipped"]}


def windows_tool(name):
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", name)


def user_sid():
    """This account's SID (S-1-5-...) from whoami, or None (not Windows, or whoami failed)."""
    if os.name != "nt":
        return None
    try:
        done = subprocess.run([windows_tool("whoami.exe"), "/user", "/fo", "csv", "/nh"], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, errors="replace", timeout=60,
                              creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    sid = done.stdout.strip().rsplit(",", 1)[-1].strip().strip('"')
    return sid if done.returncode == 0 and sid.startswith("S-1-") else None


def clean_scratch(sid):
    """The scratch folder of one clean-machine run, and whether this account's SID was given full control of it.

    tempfile.mkdtemp lets in only SYSTEM, Administrators and OWNER RIGHTS (Python 3.12.4 and later). Where what an
    administrator makes belongs to the Administrators group (Windows Server, the CI runner), a test's child with a
    filtered token (Administrators deny-only) could then not use the LOCALAPPDATA, APPDATA and data root that point
    into it, while the same test passes on a Windows client. So the folder also names this account's own SID, as
    tests/core_support.temp_dir_for_this_user does."""
    scratch = tempfile.mkdtemp(prefix="rbench-clean-")
    if not sid:
        return scratch, False
    try:
        done = subprocess.run([windows_tool("icacls.exe"), scratch, "/grant", "*%s:(OI)(CI)F" % sid, "/Q"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                              creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return scratch, False
    return scratch, done.returncode == 0


def clean_environment(base, scratch):
    """The environment of a PC without rbench data or runners, with empty profile folders."""
    env = {name: value for name, value in base.items()
           if not name.upper().startswith("RBENCH_") or name.upper() in KEEP_RBENCH}
    for name in ("LOCALAPPDATA", "APPDATA", "RBENCH_DATA_ROOT"):
        folder = os.path.join(scratch, name.lower())
        os.makedirs(folder, exist_ok=True)
        env[name] = folder
    return env


def run_file(name, options, env):
    """Run one test file; returns (summary dict, output text, seconds, exit code or None on timeout)."""
    start = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-I", os.path.join(TESTS, name)], cwd=ROOT, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=options["timeout"])
        code, output = done.returncode, done.stdout
    except subprocess.TimeoutExpired as expired:
        code, output = None, expired.output or b""
    seconds = time.monotonic() - start
    text = output.decode("utf-8", "replace")
    return parse_summary(text), text, seconds, code


def verdict(summary, code):
    """'ok' or the reason the file failed."""
    if code is None:
        return "TIMEOUT"
    if summary is None:
        return "CRASHED"
    if summary["status"] == "NO TESTS RAN" or summary["ran"] == 0:
        return "NO TESTS"
    if code != 0 or summary["status"] != "OK":
        return "FAILED"
    return "ok"


def main(argv, out=None):
    out = out or sys.stdout
    try:
        options = parse_args(argv)
        names = discover(options["only"])
        skipped_files = discover(options["skip"]) if options["skip"] else []
        names = [name for name in names if name not in skipped_files]
    except UsageError as error:
        print(str(error).strip(), file=out)
        return 2
    if options["out"]:
        os.makedirs(options["out"], exist_ok=True)
    print("python %s, %d test file(s) in %s%s" % (
        sys.version.split()[0], len(names), TESTS, ", clean machine" if options["clean"] else ""), file=out, flush=True)
    totals = {"files": 0, "ran": 0, "failed": 0, "skipped": 0}
    sid = user_sid() if options["clean"] else None
    warned = False
    failed_files = []
    width = max([len(name) for name in names] + [10])
    for name in names:
        scratch = None
        if options["clean"]:
            scratch, granted = clean_scratch(sid)
            if not granted and not warned:
                warned = True
                print("note: the clean-machine folders do not name this account's SID; a test child with a filtered "
                      "token may not be able to use them where Administrators own what an administrator makes",
                      file=out, flush=True)
        try:
            env = clean_environment(os.environ, scratch) if scratch else dict(os.environ)
            summary, text, seconds, code = run_file(name, options, env)
        finally:
            if scratch:
                shutil.rmtree(scratch, ignore_errors=True)
        state = verdict(summary, code)
        ran = summary["ran"] if summary else 0
        bad = (summary["failures"] + summary["errors"]) if summary else 0
        skipped = summary["skipped"] if summary else 0
        totals["files"] += 1
        totals["ran"] += ran
        totals["failed"] += bad
        totals["skipped"] += skipped
        print("%-*s  %-8s %5d tests  %5d skipped  %5d failed  %7.1f s%s" % (
            width, name, state, ran, skipped, bad, seconds,
            "" if code in (0, None) else "  (exit %d)" % code), file=out, flush=True)
        if options["out"]:
            with open(os.path.join(options["out"], name[:-3] + ".log"), "w", encoding="utf-8",
                      newline="\n") as handle:
                handle.write(text)
        if state != "ok":
            failed_files.append(name)
            lines = RX_FAILED.findall(RX_ANSI.sub("", text)) if options["quiet"] else \
                text.rstrip().splitlines()[-TAIL_LINES:]
            for line in lines:
                print("    | " + line.rstrip(), file=out)
    short = totals["ran"] < options["min_tests"]
    print("TOTAL %d files: %d tests, %d failed, %d skipped; %d file(s) failed%s%s" % (
        totals["files"], totals["ran"], totals["failed"], totals["skipped"], len(failed_files),
        (": " + ", ".join(failed_files)) if failed_files else "",
        ("; fewer tests than --min-tests %d" % options["min_tests"]) if short else ""), file=out, flush=True)
    return 1 if failed_files or short else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
