# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
r"""VIrage's flight file, downloaded on request and kept verified. Only a run asked for with provider "virage"
flies with it (`rbench-cli run <runner> --provider virage`): rbench.providers puts a checked copy into the run
folder and rbench's proxy loads that copy into the runner. No other run touches the file.

VIrage (VIrage-bench/VIrage, GPL-3.0-or-later) publishes releases whose `tools\virage.dll` flies the camera route
from inside the game without a save. rbench bundles none of it. install() downloads the release that
packaging/pins.json pins as "virage", only when the user asks, and keeps five of its files, unchanged, in
`<data>\vendor\virage\<version>\`: the flight file, the two licence texts that cover it, the release's README and
its manifest, beside rbench's own record `rbench-virage.json`. Nothing else of the release is unpacked: not its
program, not the Python runtime that program brings, not its tracks, not its script.

Three statements must agree before anything is kept:

    the zip          its size and SHA-256 are the pinned ones
    the manifest     the one inside the zip names the pinned version and commit, says "modified": false, and gives
                     the flight file the pinned SHA-256
    the kept files   each has the pinned size and SHA-256

The files are read from the zip under names rbench builds itself (the pin's top folder and KEPT), never under a name
the zip gives, and each only up to its pinned size.

    pin()                 the pinned release, or VirageError when this build names none
    install(cfg)          download, check, keep; returns status()
    status(cfg)           installed? verified (every kept file hashed again)? the problems as sentences
    flight_file(cfg)      the verified flight file's path, or VirageError saying what to do
    stage(cfg, run_dir)   a checked copy in <run_dir>\virage\virage.dll
    check_loads(cfg)      without a game: does Windows let a program load the file on this PC?

What the file prints and writes while it starts in a game is kept here too, as one table for each pinned version
(START_RULES), with the functions that read it: start_rules, loaded_by, classify, error_sentence, unwanted. They
judge the text they are given and open no file of a run. Called without a version they look the pinned one up in
the build's pins each time, so a caller that asks often names the version.

Standard library only.
"""
import hashlib
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from datetime import datetime, timezone

from . import fetch, paths, pins, unpack

PIN_NAME = "virage"
FOLDER = "virage"
# Paths inside the release's top folder, with forward slashes. The kept copies have the same relative paths.
FLIGHT_FILE = "tools/virage.dll"
MANIFEST = "manifest.json"
KEPT = (FLIGHT_FILE, "licenses/VIrage.txt", "licenses/windows-sys.txt", "README.txt", MANIFEST)
RECORD = "rbench-virage.json"
RECORD_SCHEMA = "rbench-virage-1"
# The flight file is well under 1 MB and the texts are small: a pin that asks for more than this is a mistake.
MEMBER_LIMIT = 16 << 20
# The whole release unpacks to a few dozen MB. One that declares more than this is refused unread.
ARCHIVE_LIMIT = 1 << 30
# Where a run gets its copy: <run>\virage\virage.dll.
STAGED_FOLDER = "virage"
STAGED_NAME = "virage.dll"
# The flight file starts its work only when it finds its variables, so the test program must have none of them, and
# none of rbench's (the proxy's switches among them).
QUIET_PREFIXES = ("BENCHMARK_", "VIRAGE_", "RBENCH_")
# A protection program that takes a new file often does so a moment after the file was first read.
CHECK_WAIT_S = 5.0
CHILD_TIMEOUT_S = 30.0
_CHILD_REFUSED = 3
# The test program answers in one short line. More than this is not read.
_ANSWER_LIMIT = 4096
# The test program: load the file by its full path and say what Windows answered. It calls nothing in the file.
_CHILD = (
    "import ctypes, sys\n"
    "try:\n"
    "    ctypes.WinDLL(sys.argv[1])\n"
    "except OSError as error:\n"
    "    code = getattr(error, 'winerror', None) or (126 if isinstance(error, FileNotFoundError) else 0)\n"
    "    sys.stdout.write('refused %d %s' % (code, error.strerror or error))\n"
    "    sys.exit(" + str(_CHILD_REFUSED) + ")\n"
    "sys.stdout.write('loaded')\n"
)
_CREATE_NO_WINDOW = 0x08000000
_BUSY_RETRY_S = 10.0
# Windows error codes of a refused load that have a plain meaning. Every other code is shown in Windows' own words.
_STOPPED_BY_PROTECTION = (225, 226)
_BLOCKED_BY_A_RULE = (577, 1260, 4551)
_NOT_FOUND = (2, 3, 126)
NOT_AFFECTED = "Leave your protection on. Flights with the benchmark save are not affected."


class VirageError(Exception):
    """VIrage's file cannot be downloaded, kept or used. str() is a plain sentence."""


# ---------------------------------------------------------------- small helpers

def _utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _retry_busy(action, *arguments):
    """A virus scanner may hold a fresh file open for a moment: try again for a few seconds."""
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

    try:
        _retry_busy(remove)
    except OSError:
        pass                            # a leftover work folder is litter, not a reason to fail the caller


def _plain_name(value):
    return isinstance(value, str) and bool(pins.PLAIN_NAME.match(value)) and ".." not in value


def _whole_number(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _sha(value):
    return isinstance(value, str) and bool(pins.HEX64.match(value))


# ---------------------------------------------------------------- the pin

def _pin_problems(entry):
    """What a "virage" pin lacks, as short words; empty when install() can check a download against it."""
    problems = []
    for key in ("version", "top_folder"):
        if not _plain_name(entry.get(key)):
            problems.append("%s is not a plain name" % key)
    if not isinstance(entry.get("url"), str) or not entry["url"].startswith("https://"):
        problems.append("url is not an https:// address")
    hosts = entry.get("hosts")
    if not isinstance(hosts, list) or not hosts or not all(isinstance(host, str) and host for host in hosts):
        problems.append("hosts does not list the download's hosts")
    if not _sha(entry.get("sha256")):
        problems.append("sha256 is not 64 hex digits")
    if not _whole_number(entry.get("bytes")):
        problems.append("bytes is not the zip's size")
    if not isinstance(entry.get("commit"), str) or not pins.HEX40.match(entry["commit"]):
        problems.append("commit is not 40 hex digits")
    files = entry.get("files") if isinstance(entry.get("files"), dict) else {}
    for name in KEPT:
        item = files.get(name)
        if not isinstance(item, dict) or not _sha(item.get("sha256")) or not _whole_number(item.get("bytes")):
            problems.append("files does not give %s a sha256 and a size" % name)
        elif item["bytes"] > MEMBER_LIMIT:
            problems.append("%s is larger than %d bytes" % (name, MEMBER_LIMIT))
    return problems


def pin(data=None):
    """The pinned VIrage release: the "virage" entry of the build's pins (rbench.pins.load(); `data` replaces them),
    with its hashes in lower case and "files" cut down to KEPT. VirageError when this build names no release or
    its pin is not complete: rbench downloads nothing it cannot check."""
    if data is None:
        try:
            data = pins.load()
        except pins.PinError as error:
            raise VirageError("this build's pins cannot be read, so it offers no VIrage download: %s" % error)
    entry = data.get(PIN_NAME) if isinstance(data, dict) else None
    if not isinstance(entry, dict):
        raise VirageError("this build of rbench names no VIrage release")
    if entry.get("pending"):
        raise VirageError("this build of rbench pins no VIrage release yet (%s)" % entry["pending"])
    problems = _pin_problems(entry)
    if problems:
        raise VirageError("this build's VIrage pin is not complete (%s): rbench downloads nothing it cannot check"
                          % "; ".join(problems))
    found = dict(entry)
    found["sha256"] = entry["sha256"].lower()
    found["files"] = {name: {"sha256": entry["files"][name]["sha256"].lower(), "bytes": entry["files"][name]["bytes"]}
                      for name in KEPT}
    return found


def folder(cfg, version=None):
    """<data>\\vendor\\virage\\<version> (the pinned version when none is given)."""
    return os.path.join(paths.vendor_dir(cfg), FOLDER, version or pin()["version"])


def _kept_path(root, name):
    return os.path.join(root, *name.split("/"))


# ---------------------------------------------------------------- status

def status(cfg):
    """Is VIrage's flight file here, and is every kept file still the pinned one? Reads only.

    Returns {"available" (this build pins a release), "installed", "verified", "version", "dir", "flight_file" (its
    path, also while it is missing), "files": {name: {"sha256", "bytes", "ok"}}, "problems": [sentences], and the
    pin's "url", "sha256", "bytes", "commit", "licence", "source"}."""
    result = {"available": False, "installed": False, "verified": False, "version": None, "dir": None,
              "flight_file": None, "files": {}, "problems": [], "url": None, "sha256": None, "bytes": None,
              "commit": None, "licence": None, "source": None}
    try:
        found = pin()
    except VirageError as error:
        result["problems"].append(str(error))
        return result
    root = folder(cfg, found["version"])
    result.update(available=True, version=found["version"], dir=root, flight_file=_kept_path(root, FLIGHT_FILE),
                  **{key: found.get(key) for key in ("url", "sha256", "bytes", "commit", "licence", "source")})
    if not os.path.isfile(os.path.join(root, RECORD)):
        result["problems"].append("VIrage %s is not downloaded (%s)" % (found["version"], root))
        return result
    result["installed"] = True
    for name in KEPT:
        want = found["files"][name]
        path = _kept_path(root, name)
        entry = {"sha256": None, "bytes": None, "ok": False}
        result["files"][name] = entry
        if not os.path.isfile(path):
            result["problems"].append("VIrage's %s is missing (%s)" % (name, path))
            continue
        try:
            entry["bytes"] = os.path.getsize(path)
            entry["sha256"] = fetch.sha256_file(path)
        except OSError as error:
            result["problems"].append("VIrage's %s cannot be read: %s" % (name, error))
            continue
        entry["ok"] = entry["bytes"] == want["bytes"] and entry["sha256"] == want["sha256"]
        if not entry["ok"]:
            result["problems"].append("VIrage's %s was changed: it is not the file this rbench pins" % name)
    result["verified"] = not result["problems"]
    return result


def _not_ready(found):
    """The sentences for a status that is not verified: what is wrong and what to do."""
    if not found["available"]:
        return found["problems"][0]
    if not found["installed"]:
        return "VIrage's flight file is not downloaded yet. Download it first."
    flight = found["files"].get(FLIGHT_FILE) or {}
    what = ("VIrage's flight file is gone or was changed, for example removed by an antivirus program."
            if not flight.get("ok") else
            "VIrage's files are not as they were downloaded: something changed them, for example an antivirus "
            "program.")
    return "%s Download it again. (%s)" % (what, "; ".join(found["problems"]))


def flight_file(cfg):
    """The path of the verified flight file. VirageError says what to do when it is not downloaded, gone or
    changed (every kept file is hashed again first)."""
    found = status(cfg)
    if not found["verified"]:
        raise VirageError(_not_ready(found))
    return found["flight_file"]


# ---------------------------------------------------------------- install

def _refused(why):
    return VirageError("the VIrage download is not the release this rbench pins: %s. Nothing was kept." % why)


def _kept_bytes(archive, infos, top_folder, name, want):
    """The bytes of one kept file, read from the zip under the name rbench built for it, at most its pinned size,
    and only returned when size and SHA-256 are the pinned ones."""
    member = "%s/%s" % (top_folder, name)
    matching = [info for info in infos if info.filename == member]
    if len(matching) != 1:
        raise _refused("it holds %s" % ("no %s" % name if not matching else "%s more than once" % name))
    info = matching[0]
    if info.file_size != want["bytes"]:
        raise _refused("its %s has %d bytes, the pin says %d" % (name, info.file_size, want["bytes"]))
    try:
        with archive.open(info) as source:
            data = source.read(want["bytes"] + 1)
    except Exception as error:      # whatever the reader raises: a damaged stream's zlib.error is no OSError
        raise VirageError("the VIrage download's %s cannot be read: %s. Nothing was kept." % (name, error))
    if len(data) != want["bytes"] or hashlib.sha256(data).hexdigest() != want["sha256"]:
        raise _refused("its %s is not the pinned file" % name)
    return data


def _check_manifest(data, found):
    """The release's own manifest must say what the pin says: version, commit, built from unchanged source, and the
    flight file's hash (and that of every other kept file it lists)."""
    try:
        manifest = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise VirageError("the VIrage download's %s cannot be read: %s. Nothing was kept." % (MANIFEST, error))
    if not isinstance(manifest, dict):
        raise _refused("its %s is not a manifest" % MANIFEST)
    for key in ("version", "commit"):
        if manifest.get(key) != found[key]:
            raise _refused("its manifest names %s %r, the pin %s" % (key, manifest.get(key), found[key]))
    if manifest.get("modified") is not False:
        raise _refused("its manifest does not say that it was built from unchanged source")
    listed = manifest.get("files") if isinstance(manifest.get("files"), dict) else {}
    for name in KEPT:
        value = listed.get(name)
        if name == MANIFEST or (value is None and name != FLIGHT_FILE):
            continue
        if not isinstance(value, str) or value.lower() != found["files"][name]["sha256"]:
            raise _refused("its manifest gives %s another SHA-256 than the pin" % name)


def install(cfg, progress=None, cancel=None, download=None):
    """Download the pinned VIrage release (only on the user's request), check it, and keep KEPT in
    vendor\\virage\\<version>. download replaces fetch.download (tests). cancel is a threading.Event (or a callable).
    A failure or a cancel leaves no part of it behind. Returns status(); VirageError says what did not fit, also
    when the kept files changed in the moment after they were written (they then stay, for status() to name)."""
    found = pin()
    if download is None:
        download = fetch.download
    final = folder(cfg, found["version"])
    parent = os.path.dirname(final)
    work = os.path.join(parent, ".install-%s" % secrets.token_hex(4))
    staged = os.path.join(work, "files")
    try:
        try:
            os.makedirs(staged)                         # makes vendor\virage as well
        except OSError as error:
            raise VirageError("the folder for VIrage's files could not be made (%s): %s. Nothing was kept."
                              % (parent, error))
        try:
            fetched = download(found["url"], work, expected_size=found["bytes"], expected_sha256=found["sha256"],
                               allowed_hosts=tuple(found["hosts"]), progress=progress, cancel=cancel)
        except fetch.FetchError as error:
            raise VirageError("VIrage could not be downloaded: %s. Nothing was kept." % error)
        except OSError as error:
            # The download hands on what writing its file raises: a full disk, a folder it may not write in.
            raise VirageError("VIrage could not be saved in %s: %s. Nothing was kept." % (parent, error))
        zip_path = fetched["path"] if isinstance(fetched, dict) else fetched
        try:
            pinned_zip = os.path.getsize(zip_path) == found["bytes"] and fetch.sha256_file(zip_path) == found["sha256"]
            archive = zipfile.ZipFile(zip_path) if pinned_zip else None
        except (OSError, zipfile.BadZipFile) as error:
            raise VirageError("the VIrage download cannot be opened: %s. Nothing was kept." % error)
        if archive is None:
            raise _refused("the file is not the pinned zip")
        with archive:
            infos = archive.infolist()
            try:
                unpack.check_entries(infos, max_bytes=ARCHIVE_LIMIT)
            except unpack.ArchiveError as error:
                raise VirageError("the VIrage download was refused: %s" % error)
            kept = {}
            for name in KEPT:
                fetch.check_cancel(cancel)
                kept[name] = _kept_bytes(archive, infos, found["top_folder"], name, found["files"][name])
        _check_manifest(kept[MANIFEST], found)
        record = {"schema": RECORD_SCHEMA, "version": found["version"], "commit": found["commit"],
                  "url": found["url"], "sha256": found["sha256"], "installed_utc": _utc_now(), "kept": list(KEPT),
                  "flight_file": FLIGHT_FILE}
        try:
            for name, data in kept.items():
                target = _kept_path(staged, name)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "xb") as handle:
                    handle.write(data)
            with open(os.path.join(staged, RECORD), "w", encoding="utf-8", newline="\n") as handle:
                json.dump(record, handle, indent=1)
                handle.write("\n")
            fetch.check_cancel(cancel)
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
        except OSError as error:
            # Most often the folder is in use: a program still holds the flight file of an earlier download.
            raise VirageError("VIrage's files could not be put into %s: %s. If a game or a check still uses the "
                              "flight file, close it and download again." % (final, error))
    finally:
        _remove_tree(work)
    result = status(cfg)
    if not result["verified"]:
        # Everything fitted a moment ago, so something on this PC changed the files after they were written.
        raise VirageError("VIrage was downloaded and checked, but its files did not stay as they were. %s"
                          % _not_ready(result))
    return result


# ---------------------------------------------------------------- a run's copy

def stage(cfg, run_dir):
    """Copy the verified flight file to <run_dir>\\virage\\virage.dll and check the copy against the pin. Returns the
    copy's path. VirageError when the file is not ready, the run has such a folder already, or the copy differs."""
    if not os.path.isdir(run_dir):
        raise VirageError("the run folder is missing: %s" % run_dir)
    source = flight_file(cfg)
    want = pin()["files"][FLIGHT_FILE]
    root = os.path.join(run_dir, STAGED_FOLDER)
    if os.path.lexists(root):
        raise VirageError("the run already has a VIrage folder: %s" % root)
    target = os.path.join(root, STAGED_NAME)
    try:
        os.makedirs(root)                   # not removed when it fails: a folder that is there now is not ours
    except OSError as error:
        raise VirageError("VIrage's flight file could not be copied into the run folder: %s" % error)
    try:
        shutil.copyfile(source, target)
        fits = os.path.getsize(target) == want["bytes"] and fetch.sha256_file(target) == want["sha256"]
    except OSError as error:
        _remove_tree(root)
        raise VirageError("VIrage's flight file could not be copied into the run folder: %s" % error)
    if not fits:
        _remove_tree(root)
        raise VirageError("the run's copy of VIrage's flight file is not the pinned file: something changed it "
                          "while it was copied (%s)" % target)
    return target


# ---------------------------------------------------------------- can the file load on this PC?

def quiet_environ(environ=None):
    """A copy of the environment without the variables of QUIET_PREFIXES (names compared without case)."""
    environ = os.environ if environ is None else environ
    return {name: value for name, value in environ.items() if not name.upper().startswith(QUIET_PREFIXES)}


def _run_as_a_runner(command, env, timeout_s):
    """The Windows side of _run_child: start the test program as a runner is started (elevate.spawn), wait for its
    end and read what it wrote."""
    from . import elevate, winutil          # Windows only: both load Windows' libraries when they are imported
    job = winutil.kill_on_close_job()
    if not job:
        raise OSError("Windows gave no job object for it")
    # It starts in its own program's folder: rbench's current folder may be one that standard rights do not open.
    cwd = os.path.dirname(command[0]) or None
    try:
        with tempfile.TemporaryFile() as answer:    # spawn() writes a child's output to files, not to pipes
            process = elevate.spawn(command, env, cwd, rights="standard", job=job, stdin=subprocess.DEVNULL,
                                    stdout=answer, stderr=subprocess.DEVNULL, creationflags=_CREATE_NO_WINDOW)
            try:
                code = process.wait(timeout_s)
            except subprocess.TimeoutExpired:
                process.kill()
                raise
            finally:
                process.close()
            answer.seek(0)
            return code, answer.read(_ANSWER_LIMIT)
    finally:
        winutil.close_handle(job)           # ends whatever the test program left running


def _run_child(command, env, timeout_s):
    """Run the test program to its end. Returns (exit code, the first bytes it wrote).

    On Windows it gets standard rights also when rbench itself runs elevated (a PC with UAC off, a console started
    as administrator), and it runs inside a job that ends with this call. The file it loads is a third party's and
    lies in a folder that other programs of the user can write to, so its start code must never get administrator
    rights from rbench. A load with the rights a runner gets by default also says more about a flight than one with
    rbench's own. subprocess.TimeoutExpired when it does not end in time (it is ended first), OSError when it cannot
    be started."""
    if os.name == "nt":
        return _run_as_a_runner(command, env, timeout_s)
    done = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout_s)
    return done.returncode, done.stdout[:_ANSWER_LIMIT]


def _load_in_child(path, timeout_s=CHILD_TIMEOUT_S):
    """Load the file in a short-lived Python of rbench's own, in an environment without the file's variables.
    Returns (loaded, Windows' error code or None, words about a failure)."""
    command = [paths.python_exe(), "-I", "-X", "utf8", "-c", _CHILD, path]
    try:
        ended, output = _run_child(command, quiet_environ(), timeout_s)
    except subprocess.TimeoutExpired:
        return False, None, "the test program did not end within %d seconds" % timeout_s
    except OSError as error:
        # Only the error's own words: its text form also quotes the whole command line, the test program included.
        return False, None, "the test program did not run: %s" % (error.strerror or error)
    said = output.decode("utf-8", "replace").strip()
    if ended == 0 and said == "loaded":
        return True, None, ""
    if ended == _CHILD_REFUSED and said.startswith("refused "):
        code, _, words = said[len("refused "):].partition(" ")
        return False, int(code) if code.isdigit() and int(code) else None, " ".join(words.split()).rstrip(".")
    return False, None, "the test program ended with exit code %s" % ended


def _refusal_text(code, words, gone):
    """The sentence for a load that did not happen: what Windows answered, what it means, what still works."""
    detail = "Windows error %d: %s" % (code, words or "no text") if code else words or "no reason given"
    if gone:
        reason = ", and the file is gone now: a protection program on this PC most likely removed it"
    elif not code:
        # No answer from Windows at all (the test program crashed, hung or could not start): nothing is known.
        return ("The test program that loads VIrage's flight file did not finish as expected (%s). rbench cannot "
                "tell whether the file loads on this PC. Check again." % detail)
    elif code in _STOPPED_BY_PROTECTION:
        reason = ", because a protection program on this PC stopped it"
    elif code in _BLOCKED_BY_A_RULE:
        reason = ", because a rule on this PC blocks files like it"
    elif code in _NOT_FOUND:
        reason = ", because Windows could not find it or a file it needs"
    else:
        reason = ""
    return ("Windows did not load VIrage's flight file in a test program%s (%s). Flying without a save will not "
            "work on this PC as it is. %s" % (reason, detail, NOT_AFFECTED))


def check_loads(cfg, wait_s=CHECK_WAIT_S, sleep=time.sleep):
    """The check without a game: can VIrage's flight file load on this PC?

    The kept files are verified, then verified again after wait_s seconds (a protection program may take a new file
    a moment after it was first read), then the flight file is loaded once in a short-lived Python of rbench's own
    whose environment has none of the file's or rbench's variables, so that the file starts nothing (_run_child
    says with which rights). The files are verified once more after the load, because a protection program may
    take a file only then.

    Returns {"ok", "verified", "still_there", "loaded", "simulated", "windows_error", "text"}. It proves that the file
    is the pinned one and that Windows lets a program load it here. It does not prove that the file can change the
    game while the game runs: only a flight shows that, and the text says so. With "fake": true nothing is
    checked or loaded."""
    result = {"ok": False, "verified": False, "still_there": False, "loaded": False, "simulated": False,
              "windows_error": None, "text": ""}
    if cfg.get("fake"):
        result.update(ok=True, verified=True, still_there=True, loaded=True, simulated=True,
                      text="Practice mode: nothing was checked and nothing was loaded.")
        return result
    first = status(cfg)
    if not first["verified"]:
        result["text"] = _not_ready(first)
        return result
    result["verified"] = True
    sleep(max(0.0, float(wait_s)))
    second = status(cfg)
    if not second["verified"]:
        result["text"] = ("VIrage's flight file was removed or changed within %g seconds after rbench read it. A "
                          "protection program on this PC most likely took it. Flying without a save will not work "
                          "here while that happens. %s" % (wait_s, NOT_AFFECTED))
        return result
    result["still_there"] = True
    loaded, code, words = _load_in_child(second["flight_file"])
    result["windows_error"] = code
    if not loaded:
        result["text"] = _refusal_text(code, words, gone=not os.path.isfile(second["flight_file"]))
        return result
    result["loaded"] = True
    if not status(cfg)["verified"]:
        # Some protection programs take a file only once a program has loaded it.
        result["text"] = ("Windows loaded VIrage's flight file in a test program, but the file was removed or "
                          "changed right after. A protection program on this PC most likely took it. Flying "
                          "without a save will not work here while that happens. %s" % NOT_AFFECTED)
        return result
    result.update(ok=True,
                  text="VIrage's flight file is the pinned one, and Windows loaded it in a test program on this PC. "
                       "This does not show that the file can change the game while it runs. Only a flight shows "
                       "that.")
    return result


# ---------------------------------------------------------------- what the flight file says while it starts

# The flight file tells what it does in short lines on the runner's output, and in one small file in the run
# folder. START_RULES holds what rbench looks for in them, for each flight file version it has pinned: the texts
# are data of that version, read in its source (tests/test_virage.py names the file and line of each). A new pin
# gets a table of its own and the old one stays, because runs flown with the old file are still checked.
#
# Every text is a piece, never a whole line: the runner and the flight file write to the same output, so a line
# may hold more than the file's own words. A piece counts only on a line that holds the marker, and only from
# the marker on, so that the runner's own words on that line (a path, for example) are never read as the file's.
#
# The failure code of a run that ends because the file itself says it cannot go on.
FLIGHT_FILE_REFUSED = "flight_file_refused"
UNKNOWN_VERSION = "this rbench does not know that flight file version"
_FROM_A_SAVE = "Fly this runner from the benchmark save instead."
_RUN_AGAIN = "Run again."
# The file refused what rbench itself gave it. The user can do nothing about that.
_NOT_YOUR_SETUP = ("This is a fault in rbench or its route, not in your set-up, and running again will not help. "
                   "Send the run's folder with a bug report.")
_UNKNOWN_ERROR = "The flight file reported an error this rbench does not know (%s). The run counts as failed."

START_RULES = {
    "0.7.3": {
        "marker": "virage:",
        # The file's own mark in the run folder. The wanted text is written by the thread the file starts when
        # it is loaded, the other one when the runner calls into the file. rbench asks for the first kind of
        # start and cannot judge the second.
        "loaded_file": "virage-loaded.txt",
        "loaded_text": "load-time thread",
        "loaded_other_text": "mapped-title call",
        # In the order they must come. "tick" is the step that proves the game was changed in memory.
        "steps": (("patching", "patching from the load-time thread"),
                  ("boot", "startup screens, script fade-outs"),
                  ("tick", "tick after script_call"),
                  # Up to the number only: the file writes that number by itself, so a line of the runner can
                  # land between the two and cut a longer piece.
                  ("flyover", "story mode for")),
        "changed": "tick",
        # Printed by a thread of its own: it comes after the patching line, at no fixed place among the others.
        "prologue": "prologue scripts refused",
        # Repeated while the file waits for the player to stand in the world.
        "waiting": "ready-check",
        # (piece, failure code, sentence), tried in this order: a line can hold two of the pieces, and the first
        # one found says more than the second.
        "refusals": (
            ("unexpected code", FLIGHT_FILE_REFUSED,
             "VIrage's flight file stopped: the game's code in this runner is not what the file expects. The game "
             "may be another version than the file knows. " + _FROM_A_SAVE),
            ("never appeared in memory", FLIGHT_FILE_REFUSED,
             "VIrage's flight file did not find the game's code in the runner's memory, so it changed nothing. "
             "This runner may load the game in another way than the file knows, or the game may be another "
             "version. " + _FROM_A_SAVE),
            ("nothing patched", FLIGHT_FILE_REFUSED,
             "VIrage's flight file changed nothing in the game. " + _FROM_A_SAVE),
            ("no tick", FLIGHT_FILE_REFUSED,
             "VIrage's flight file could not attach its flight to the game, so no flight can start. "
             + _FROM_A_SAVE),
            ("prologue not refused", FLIGHT_FILE_REFUSED,
             "VIrage's flight file could not skip the game's opening, so its flight cannot start. Run again. If "
             "it happens again, fly this runner from the benchmark save instead."),
            ("cannot open scenario.jsonl", FLIGHT_FILE_REFUSED,
             "VIrage's flight file could not write its event file into the run folder, so the flight did not "
             "start. " + _RUN_AGAIN),
        ),
        # The file measuring or recording from inside the game, or scouting a route instead of flying. rbench
        # never asks for any of it (runners.FORBIDDEN_VARIABLES), so a flight that shows one was not flown the
        # way rbench flies.
        "unwanted": ("frame capture on", "cannot create the frame file", "cannot open metrics", "scout:"),
        # What VIrage's own program lets the file write into a run folder for that: its frame file, and the
        # folder of its counters.
        "unwanted_files": ("presents.csv", "metrics"),
        # The names of the error events in scenario.jsonl. The first six are about what rbench gave the file.
        "errors": {
            "invalid_pass_count": "The flight file did not accept the number of flights rbench asked for. "
                                  + _NOT_YOUR_SETUP,
            "invalid_flight_route": "The flight file did not accept a zone of the route as rbench gave it. "
                                    + _NOT_YOUR_SETUP,
            "flight_path_unreadable": "The flight file could not open the camera path rbench wrote for a zone. "
                                      + _NOT_YOUR_SETUP,
            "flight_path_invalid": "The flight file could not use the camera path rbench wrote for a zone. "
                                   + _NOT_YOUR_SETUP,
            "flight_path_start_mismatch": "The camera path rbench wrote for a zone does not begin at the zone's "
                                          "start. " + _NOT_YOUR_SETUP,
            "invalid_flight_waypoint": "The flight file could not read a way-point of the route. " + _NOT_YOUR_SETUP,
            "player_or_scene_unavailable": "The game did not reach the open world before the flight file gave up "
                                           "waiting. " + _RUN_AGAIN,
            "player_unavailable": "The game had no player character when the flight was to begin. " + _RUN_AGAIN,
            "flight_position_mismatch": "The player character was not at the start of the zone when the flight "
                                        "began. " + _RUN_AGAIN,
            "camera_telemetry_unavailable": "The flight file could not write the camera's track into the run "
                                            "folder. " + _RUN_AGAIN,
            "camera_not_on_route": "The camera did not stay on the route during the flight. " + _RUN_AGAIN,
            "flight_clock_readback_mismatch": "The game's clock did not show the hour the route asks for. "
                                              + _RUN_AGAIN,
            "script_camera_no_owner_tick": "The game was not ready to give the flight its camera. " + _RUN_AGAIN,
            "script_camera_not_created": "The game did not make the flight's camera. " + _RUN_AGAIN,
        },
    },
}


def start_rules(version=None):
    """The start-up texts of one flight file version (an entry of START_RULES), or None when this rbench has no
    table for it. version None: the pinned version; None as well when this build pins no release."""
    if version is None:
        try:
            version = pin()["version"]
        except VirageError:
            return None
    return START_RULES.get(version) if isinstance(version, str) else None


def loaded_by(text, version=None):
    """How the flight file says it was started, from what its mark in the run folder holds (the table's
    loaded_file, as text or bytes): "thread" when only its own load-time thread wrote there, which is the start
    rbench asks for; "call" when the runner called into the file (the file appends, so both texts can be there);
    None when it holds neither, or the version has no table."""
    rules = start_rules(version)
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if rules is None or not isinstance(text, str):
        return None
    if rules["loaded_other_text"] in text:
        return "call"
    return "thread" if rules["loaded_text"] in text else None


def classify(lines, version=None):
    """What the flight file's own lines say about its start. lines: the lines of the runner's output collected so
    far, oldest first; a line without the marker is skipped, so the whole output may be given as well.

    Returns a dict that always has these keys:
      known         False when the version has no table (state is then "unknown" and nothing was looked at)
      state         "refused"  a refusal piece was found; refusal says which
                    "changed"  the step that proves the game was changed was seen, or a later sign of the file
                    "started"  the file wrote something, and not yet that the game is changed
                    "silent"   no line of the file at all
      steps         {step name: index in lines of the first line with its piece, or None}
      missing       the names of the steps not seen, in the table's order
      in_order      True when the steps that were seen came in the table's order (also true when none was seen)
      prologue      index of the first line with the prologue piece that stands after the patching line, or None
      waiting       how many waiting lines there were; last_waiting is the last one, or None
      refusal       None, or {"piece", "code", "sentence", "index", "line"} of the first line that refuses
      unwanted      [{"piece", "index", "line"}] for every line that holds an unwanted piece

    A start is the one rbench expects when state is "changed", missing is empty, in_order is true and prologue is
    not None. A watcher that follows a start needs less: a later step proves the earlier ones, so "changed" alone
    ends its wait and a line that was lost never ends a run."""
    rules = start_rules(version)
    result = {"known": rules is not None, "state": "unknown", "steps": {}, "missing": [], "in_order": False,
              "prologue": None, "waiting": 0, "last_waiting": None, "refusal": None, "unwanted": []}
    if rules is None:
        return result
    steps = result["steps"]
    steps.update((name, None) for name, _piece in rules["steps"])
    patching = rules["steps"][0][0]
    spoke = False
    for index, line in enumerate(lines):
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        at = line.find(rules["marker"]) if isinstance(line, str) else -1
        if at < 0:
            continue
        spoke = True
        said = line[at:].strip()
        if result["refusal"] is None:
            for piece, code, sentence in rules["refusals"]:
                if piece in said:
                    result["refusal"] = {"piece": piece, "code": code, "sentence": sentence, "index": index,
                                         "line": said}
                    break
        result["unwanted"] += [{"piece": piece, "index": index, "line": said} for piece in rules["unwanted"]
                               if piece in said]
        for name, piece in rules["steps"]:
            if steps[name] is None and piece in said:
                steps[name] = index
        if (result["prologue"] is None and rules["prologue"] in said and steps[patching] is not None
                and index > steps[patching]):
            result["prologue"] = index
        if rules["waiting"] in said:
            result["waiting"] += 1
            result["last_waiting"] = said
    names = [name for name, _piece in rules["steps"]]
    seen = [steps[name] for name in names if steps[name] is not None]
    result["missing"] = [name for name in names if steps[name] is None]
    result["in_order"] = seen == sorted(seen)
    later = names[names.index(rules["changed"]):]
    if result["refusal"] is not None:
        result["state"] = "refused"
    elif result["waiting"] or any(steps[name] is not None for name in later):
        result["state"] = "changed"
    else:
        result["state"] = "started" if spoke else "silent"
    return result


def error_sentence(name, version=None):
    """The plain sentence for the name of an error event the flight file wrote into scenario.jsonl. A name this
    rbench does not know (or a version without a table) gets a sentence that says so: an unknown name is a failed
    flight all the same."""
    rules = start_rules(version)
    known = rules["errors"] if rules is not None else {}
    if isinstance(name, str) and name in known:
        return known[name]
    return _UNKNOWN_ERROR % " ".join(str(name).split())[:60]


def unwanted(version=None):
    """What must not be found after a flight: {"pieces": the pieces that must stand on none of the file's lines,
    "files": the names that must not exist in the run folder (a file or a folder)}. None when the version has no
    table."""
    rules = start_rules(version)
    if rules is None:
        return None
    return {"pieces": tuple(rules["unwanted"]), "files": tuple(rules["unwanted_files"])}
