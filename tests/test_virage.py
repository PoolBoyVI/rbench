# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""virage.py: VIrage's flight file is downloaded on request, kept only when the zip, its manifest and every kept
file agree with the pin, verified again before use, copied into a run folder, and tried in a test program. What
the file says while it starts in a game is read from one table for each pinned version (StartRulesTest).

Every file here is constructed: release() writes a zip shaped like a VIrage release, with a made-up small "DLL",
and returns the pin that fits it. The pins are replaced by that constructed pin, the download by a copy of the zip,
and the test program by a stand-in. Three tests start a real one, on Windows only: with a system file, with a
constructed file that is no program, and to see which rights it gets."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import copy
import hashlib
import json
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
import warnings
import zipfile
import zlib
from unittest import mock

import rbench
from rbench import fetch, paths, pins, virage

VERSION = "9.9.9"
TOP = "virage-v%s-win-x64" % VERSION
COMMIT_A = "0123456789abcdef0123456789abcdef01234567"
COMMIT_B = "89abcdef0123456789abcdef0123456789abcdef"
URL = "https://github.com/example/VIrage/releases/download/v%s/%s.zip" % (VERSION, TOP)
HOSTS = ["github.com", "release-assets.githubusercontent.com"]
DLL = b"MZ constructed flight file " * 40
# A release in small: the five files rbench keeps, and the kinds of files it never unpacks.
RELEASE_FILES = {
    "tools/virage.dll": DLL,
    "licenses/VIrage.txt": b"constructed licence text of the flight file\n",
    "licenses/windows-sys.txt": b"constructed licence text of a library it is built with\n",
    "licenses/Python.txt": b"constructed licence text of a part rbench does not keep\n",
    "README.txt": b"constructed README\n",
    "virage.exe": b"MZ constructed program, never unpacked",
    "sample-load.ps1": b"# constructed script, never unpacked\n",
    "_internal/base_library.zip": b"PK constructed runtime, never unpacked",
    "tracks/reference.toml": b"# constructed track, never unpacked\n",
}
NEVER_UNPACKED = ("virage.exe", "sample-load.ps1", "base_library.zip", "reference.toml", "Python.txt")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    with open(path, "rb") as handle:
        return handle.read()


def release(path, members=None, extra=(), manifest_text=None, **manifest_changes):
    """Write a zip shaped like a VIrage release to path and return the pin that fits it: the zip's own size and
    hash, and those of the kept files as they are in the zip. members replaces RELEASE_FILES; manifest_changes
    replace keys of the release's manifest (version, commit, modified, files); extra is [(whole member name,
    data)], written as given."""
    files = dict(RELEASE_FILES if members is None else members)
    manifest = {"schema": 1, "version": VERSION, "commit": COMMIT_A, "modified": False,
                "tracks": {"reference": sha(files.get("tracks/reference.toml", b""))},
                "files": {name: sha(data) for name, data in files.items()}}
    manifest.update(manifest_changes)
    files["manifest.json"] = (json.dumps(manifest, indent=2).encode("utf-8") if manifest_text is None
                              else manifest_text)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)        # a constructed zip may list a name twice
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(zipfile.ZipInfo(TOP + "/"), b"")
            for name, data in files.items():
                archive.writestr(zipfile.ZipInfo("%s/%s" % (TOP, name)), data, zipfile.ZIP_DEFLATED)
            for name, data in extra:
                archive.writestr(zipfile.ZipInfo(name), data, zipfile.ZIP_DEFLATED)
    return {"name": "constructed VIrage release", "version": VERSION, "url": URL, "hosts": list(HOSTS),
            "top_folder": TOP, "bytes": os.path.getsize(path), "sha256": sha(read(path)), "commit": COMMIT_A,
            "files": {name: {"sha256": sha(files[name]), "bytes": len(files[name])} for name in virage.KEPT
                      if name in files},
            "licence": "constructed licence words", "source": "https://github.com/example/VIrage"}


def tree(folder):
    """Every file below folder, as relative paths with forward slashes, sorted."""
    return sorted(os.path.relpath(os.path.join(base, name), folder).replace(os.sep, "/")
                  for base, _dirs, names in os.walk(folder) for name in names)


class Case(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="rb-virage-")
        self.addCleanup(shutil.rmtree, self.work, True)
        self.cfg = {"work_dir": self.work}
        self.zip = os.path.join(self.work, "source", "release.zip")
        self.home = os.path.join(self.work, "vendor", "virage")
        self.folder = os.path.join(self.home, VERSION)
        self.calls = []

    def pinned(self, entry):
        """The build's pins hold this "virage" entry while the block runs (None: they hold none)."""
        data = {} if entry is None else {"virage": copy.deepcopy(entry)}
        return mock.patch.object(pins, "load", return_value=data)

    def download(self, url, dest_dir, **options):
        """Stands in for fetch.download: copies the constructed zip (no network in tests)."""
        self.calls.append((url, options))
        target = os.path.join(dest_dir, "release.zip")
        shutil.copyfile(self.zip, target)
        return {"path": target, "sha256": options.get("expected_sha256"), "bytes": os.path.getsize(target)}

    def install(self, entry):
        with self.pinned(entry):
            return virage.install(self.cfg, download=self.download)

    def refused(self, entry, *words):
        """install() raises VirageError holding the words, and keeps nothing."""
        with self.assertRaises(virage.VirageError) as caught:
            self.install(entry)
        for word in words:
            self.assertIn(word, str(caught.exception))
        self.assertEqual(os.listdir(self.home) if os.path.isdir(self.home) else [], [])
        return str(caught.exception)

    def change_one_byte(self, name):
        path = os.path.join(self.folder, *name.split("/"))
        with open(path, "r+b") as handle:
            first = handle.read(1)
            handle.seek(0)
            handle.write(bytes([first[0] ^ 1]))


class PinTest(Case):
    def test_a_complete_pin_is_cut_down_to_what_rbench_keeps(self):
        entry = release(self.zip)
        entry["sha256"] = entry["sha256"].upper()
        entry["files"]["virage.exe"] = {"sha256": sha(b"x"), "bytes": 1}
        found = virage.pin({"virage": entry})
        self.assertEqual(found["sha256"], entry["sha256"].lower())
        self.assertEqual(tuple(found["files"]), virage.KEPT)
        self.assertEqual((found["version"], found["top_folder"], found["commit"]), (VERSION, TOP, COMMIT_A))

    def test_no_pin_no_download(self):
        entry = release(self.zip)
        cases = [({}, "names no VIrage release"), ([], "names no VIrage release"),
                 ({"virage": "0.7"}, "names no VIrage release"),
                 ({"virage": {"pending": "constructed reason"}}, "constructed reason")]
        for key, value, word in (("commit", None, "commit"), ("commit", "abc", "commit"), ("sha256", None, "sha256"),
                                 ("bytes", 0, "bytes"), ("bytes", True, "bytes"), ("hosts", [], "hosts"),
                                 ("url", "http://github.com/x.zip", "url"), ("version", "../9", "version"),
                                 ("top_folder", "a/b", "top_folder"), ("top_folder", "..", "top_folder"),
                                 ("files", {}, virage.FLIGHT_FILE)):
            cases.append(({"virage": dict(entry, **{key: value})}, word))
        large = copy.deepcopy(entry)
        large["files"][virage.FLIGHT_FILE]["bytes"] = virage.MEMBER_LIMIT + 1
        cases.append(({"virage": large}, "larger than"))
        short = copy.deepcopy(entry)
        del short["files"]["licenses/windows-sys.txt"]
        cases.append(({"virage": short}, "licenses/windows-sys.txt"))
        for data, word in cases:
            with self.subTest(word=word):
                with self.assertRaises(virage.VirageError) as caught:
                    virage.pin(data)
                self.assertIn(word, str(caught.exception))
        with mock.patch.object(pins, "load", side_effect=pins.PinError("constructed: cannot be read")):
            with self.assertRaises(virage.VirageError) as caught:
                virage.pin()
        self.assertIn("constructed: cannot be read", str(caught.exception))


class InstallTest(Case):
    def test_install_keeps_the_five_files_and_nothing_else(self):
        entry = release(self.zip)
        status = self.install(entry)
        self.assertTrue(status["verified"], status["problems"])
        self.assertEqual((status["available"], status["installed"], status["version"], status["dir"]),
                         (True, True, VERSION, self.folder))
        self.assertEqual(tree(self.folder), sorted(list(virage.KEPT) + [virage.RECORD]))
        for name in virage.KEPT:
            self.assertEqual(sha(read(os.path.join(self.folder, *name.split("/")))), entry["files"][name]["sha256"])
        self.assertEqual(read(status["flight_file"]), DLL)
        self.assertEqual(os.listdir(self.home), [VERSION])
        # Nothing else of the release is anywhere in the data folder: not its program, runtime, tracks or script.
        kept_names = {os.path.basename(name) for name in tree(os.path.join(self.work, "vendor"))}
        self.assertEqual(kept_names & set(NEVER_UNPACKED), set())
        self.assertEqual(tree(self.work), sorted(["source/release.zip"] + ["vendor/virage/%s/%s" % (VERSION, name)
                                                                           for name in tree(self.folder)]))
        with open(os.path.join(self.folder, virage.RECORD), encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual((record["schema"], record["version"], record["commit"], record["sha256"], record["kept"]),
                         (virage.RECORD_SCHEMA, VERSION, COMMIT_A, entry["sha256"], list(virage.KEPT)))
        self.assertEqual(len(self.calls), 1)
        url, options = self.calls[0]
        self.assertEqual(url, URL)
        self.assertEqual((options["expected_size"], options["expected_sha256"], tuple(options["allowed_hosts"])),
                         (entry["bytes"], entry["sha256"], tuple(HOSTS)))

    def test_a_zip_that_is_not_the_pinned_one_is_refused(self):
        entry = release(self.zip)
        self.refused(dict(entry, sha256=sha(b"another zip")), "not the pinned zip", "Nothing was kept")
        self.refused(dict(entry, bytes=entry["bytes"] + 1), "not the pinned zip")
        junk = b"not a zip at all"
        with open(self.zip, "wb") as handle:
            handle.write(junk)
        self.refused(dict(entry, sha256=sha(junk), bytes=len(junk)), "cannot be opened")

    def test_the_manifest_must_say_what_the_pin_says(self):
        other = dict({name: sha(data) for name, data in RELEASE_FILES.items()})
        cases = (({"version": "9.9.8"}, "version"), ({"commit": COMMIT_B}, "commit"),
                 ({"modified": True}, "unchanged source"), ({"modified": None}, "unchanged source"),
                 ({"modified": "false"}, "unchanged source"),
                 ({"files": dict(other, **{"tools/virage.dll": sha(b"another flight file")})}, "tools/virage.dll"),
                 ({"files": {name: value for name, value in other.items() if name != "tools/virage.dll"}},
                  "tools/virage.dll"),
                 ({"files": dict(other, **{"licenses/VIrage.txt": sha(b"another text")})}, "licenses/VIrage.txt"),
                 ({"files": "none"}, "tools/virage.dll"))
        for changes, word in cases:
            with self.subTest(changes=sorted(changes)):
                self.refused(release(self.zip, **changes), "manifest", word, "Nothing was kept")
        for text in (b"{not json", b"[1, 2]", b"\xff\xfe\x00"):
            with self.subTest(text=text):
                self.refused(release(self.zip, manifest_text=text), "manifest.json")
        # A manifest that does not list a licence text is no disagreement: the pin still checks that text.
        listed = {name: value for name, value in other.items() if not name.startswith("licenses/")}
        self.assertTrue(self.install(release(self.zip, files=listed))["verified"])

    def test_a_kept_file_that_differs_from_its_pin_is_refused(self):
        for name in virage.KEPT:
            with self.subTest(name=name, what="hash"):
                entry = release(self.zip)
                entry["files"][name]["sha256"] = sha(b"another file")
                self.refused(entry, name, "not the pinned file")
            with self.subTest(name=name, what="size"):
                entry = release(self.zip)
                entry["files"][name]["bytes"] += 1
                self.refused(entry, name, "bytes")
        members = {name: data for name, data in RELEASE_FILES.items() if name != "licenses/windows-sys.txt"}
        entry = release(self.zip, members=members)
        entry["files"]["licenses/windows-sys.txt"] = {"sha256": sha(b"x"), "bytes": 1}
        self.refused(entry, "no licenses/windows-sys.txt")
        # The flight file under another top folder than the pinned one is not the pinned release.
        self.refused(dict(release(self.zip), top_folder="virage-v0.0.0-win-x64"), "no tools/virage.dll")

    def test_a_file_the_zip_cannot_give_is_said_in_words(self):
        # A damaged stream in a zip that has the pinned hash: the reader's own error is neither OSError nor ValueError.
        entry = release(self.zip)
        with mock.patch.object(zipfile.ZipExtFile, "read", side_effect=zlib.error("constructed: invalid stream")):
            self.refused(entry, "tools/virage.dll cannot be read", "constructed: invalid stream", "Nothing was kept")

    def test_a_folder_that_cannot_be_made_is_said_in_words(self):
        entry = release(self.zip)
        with open(os.path.join(self.work, "vendor"), "wb") as handle:
            handle.write(b"constructed: a file where the folder belongs")
        self.refused(entry, "could not be made", os.path.join(self.work, "vendor", "virage"), "Nothing was kept")
        self.assertEqual(self.calls, [])                        # nothing was downloaded for it

    def test_dangerous_names_are_refused_and_never_written(self):
        outside = os.path.join(os.path.dirname(self.work), "rb-virage-outside.dll")
        self.addCleanup(lambda: os.path.exists(outside) and os.remove(outside))
        for name, word in (("../rb-virage-outside.dll", "outside the folder"),
                           (TOP + "/tools/../../../rb-virage-outside.dll", "outside the folder"),
                           ("/rb-virage-outside.dll", "absolute path"),
                           ("C:rb-virage-outside.dll", "drive"),
                           (TOP + "/tools/virage.dll:stream", "colon"),
                           (TOP + "/tools/virage.dll", "twice"),
                           (TOP + "/TOOLS/VIRAGE.DLL", "twice")):
            with self.subTest(name=name):
                self.refused(release(self.zip, extra=[(name, b"MZ constructed, must never be written")]),
                             "refused", word)
                self.assertFalse(os.path.exists(outside))

    def test_huge_files_are_refused_unread(self):
        huge = b"\0" * (virage.MEMBER_LIMIT + 1)
        entry = release(self.zip, members=dict(RELEASE_FILES, **{"tools/virage.dll": huge}))
        self.assertLess(entry["bytes"], 1 << 20)                # it compresses to almost nothing
        self.refused(entry, "pin is not complete", "larger than")
        self.assertEqual(self.calls, [])                        # such a pin downloads nothing
        entry["files"]["tools/virage.dll"] = {"sha256": sha(DLL), "bytes": len(DLL)}
        with mock.patch.object(zipfile.ZipFile, "open", side_effect=AssertionError("the file was opened")) as opened:
            self.refused(entry, "tools/virage.dll", "bytes")
        self.assertEqual(opened.call_count, 0)
        # A file rbench does not keep counts too: a release that declares more than the limit is refused whole.
        entry = release(self.zip, extra=[(TOP + "/_internal/huge.bin", b"\0" * (3 << 20))])
        with mock.patch.object(virage, "ARCHIVE_LIMIT", 1 << 20):
            self.refused(entry, "refused", "more than")
        self.assertTrue(self.install(entry)["verified"])        # with the real limit it is only an extra file
        self.assertNotIn("huge.bin", " ".join(tree(self.work)))

    def test_a_failed_or_cancelled_download_leaves_nothing(self):
        entry = release(self.zip)

        def broken(url, dest_dir, **options):
            with open(os.path.join(dest_dir, "half.part"), "wb") as handle:
                handle.write(b"half a download")
            raise fetch.NetworkError("the download broke off (constructed)", url)

        def cancelled(url, dest_dir, **options):
            raise fetch.Cancelled()

        with self.pinned(entry):
            with self.assertRaises(virage.VirageError) as caught:
                virage.install(self.cfg, download=broken)
            self.assertIn("could not be downloaded", str(caught.exception))
            self.assertIn("the download broke off (constructed)", str(caught.exception))
            self.assertEqual(os.listdir(self.home), [])
            # What writing the download raises (a full disk) is no error of the download code, and is still a sentence.
            with self.assertRaises(virage.VirageError) as caught:
                virage.install(self.cfg, download=mock.Mock(side_effect=OSError(28, "constructed: no space left")))
            self.assertIn("could not be saved in %s" % self.home, str(caught.exception))
            self.assertIn("constructed: no space left", str(caught.exception))
            self.assertEqual(os.listdir(self.home), [])
            with self.assertRaises(fetch.Cancelled):
                virage.install(self.cfg, download=cancelled)
            self.assertEqual(os.listdir(self.home), [])
            # A cancel that arrives after the download, while the files are checked.
            asked = []
            with self.assertRaises(fetch.Cancelled):
                virage.install(self.cfg, download=self.download, cancel=lambda: bool(asked.append(1)) or len(asked) > 2)
            self.assertEqual(os.listdir(self.home), [])
            # The task's own cancel event (tasks.py hands install a threading.Event).
            stop = threading.Event()
            stop.set()
            with self.assertRaises(fetch.Cancelled):
                virage.install(self.cfg, download=self.download, cancel=stop)
            self.assertEqual(os.listdir(self.home), [])
            self.assertFalse(virage.status(self.cfg)["installed"])

    def test_a_failed_install_leaves_an_earlier_one_as_it_was(self):
        entry = release(self.zip)
        self.install(entry)
        before = {name: read(os.path.join(self.folder, name)) for name in tree(self.folder)}
        with self.pinned(entry):
            with self.assertRaises(virage.VirageError):
                virage.install(self.cfg, download=mock.Mock(side_effect=fetch.NetworkError("constructed")))
            self.assertTrue(virage.status(self.cfg)["verified"])
        self.assertEqual({name: read(os.path.join(self.folder, name)) for name in tree(self.folder)}, before)
        self.assertEqual(os.listdir(self.home), [VERSION])

    def test_a_folder_that_cannot_be_replaced_is_said_in_words_and_stays_as_it_was(self):
        entry = release(self.zip)
        self.install(entry)
        real_rename = os.rename

        def in_use(source, target):
            if source == self.folder:
                raise PermissionError(13, "constructed: the folder is in use")
            return real_rename(source, target)

        with self.pinned(entry), mock.patch.object(virage, "_BUSY_RETRY_S", 0.0), \
                mock.patch.object(os, "rename", side_effect=in_use):
            with self.assertRaises(virage.VirageError) as caught:
                virage.install(self.cfg, download=self.download)
        self.assertIn("could not be put into %s" % self.folder, str(caught.exception))
        self.assertIn("close it and download again", str(caught.exception))
        with self.pinned(entry):
            self.assertTrue(virage.status(self.cfg)["verified"])
        self.assertEqual(os.listdir(self.home), [VERSION])

    def test_files_that_change_right_after_the_install_fail_it_and_are_named(self):
        entry = release(self.zip)
        real_status = virage.status

        def taken(cfg):
            flight = os.path.join(self.folder, "tools", "virage.dll")
            if os.path.isfile(flight):
                os.remove(flight)                               # as a protection program would
            return real_status(cfg)

        with self.pinned(entry), mock.patch.object(virage, "status", side_effect=taken):
            with self.assertRaises(virage.VirageError) as caught:
                virage.install(self.cfg, download=self.download)
        self.assertIn("did not stay as they were", str(caught.exception))
        self.assertIn("antivirus", str(caught.exception))
        with self.pinned(entry):
            status = virage.status(self.cfg)
        self.assertEqual((status["installed"], status["verified"]), (True, False))


class StatusTest(Case):
    def test_status_before_and_after_and_without_a_pin(self):
        entry = release(self.zip)
        with self.pinned(entry):
            status = virage.status(self.cfg)
            self.assertEqual((status["available"], status["installed"], status["verified"], status["version"]),
                             (True, False, False, VERSION))
            self.assertEqual(status["problems"], ["VIrage %s is not downloaded (%s)" % (VERSION, self.folder)])
            self.assertEqual((status["dir"], status["bytes"], status["commit"], status["licence"]),
                             (self.folder, entry["bytes"], COMMIT_A, "constructed licence words"))
            self.assertEqual(virage.folder(self.cfg), self.folder)
        self.assertFalse(os.path.exists(self.home))             # status reads only
        with self.pinned(None):
            status = virage.status(self.cfg)
        self.assertEqual((status["available"], status["installed"], status["verified"], status["dir"]),
                         (False, False, False, None))
        self.assertEqual(status["problems"], ["this build of rbench names no VIrage release"])

    def test_status_names_a_deleted_or_changed_file_and_a_new_download_repairs_it(self):
        entry = release(self.zip)
        self.install(entry)
        flight = os.path.join(self.folder, "tools", "virage.dll")
        with self.pinned(entry):
            os.remove(flight)
            status = virage.status(self.cfg)
            self.assertEqual((status["installed"], status["verified"]), (True, False))
            self.assertEqual(status["problems"], ["VIrage's tools/virage.dll is missing (%s)" % flight])
            self.assertFalse(status["files"]["tools/virage.dll"]["ok"])
            self.assertTrue(status["files"]["manifest.json"]["ok"])
            self.assertTrue(virage.install(self.cfg, download=self.download)["verified"])
            self.change_one_byte("tools/virage.dll")
            status = virage.status(self.cfg)
            self.assertFalse(status["verified"])
            self.assertEqual(status["problems"],
                             ["VIrage's tools/virage.dll was changed: it is not the file this rbench pins"])
            self.assertEqual(status["files"]["tools/virage.dll"]["bytes"], len(DLL))
            with open(flight, "ab") as handle:
                handle.write(b"one more byte")
            self.assertIn("was changed", virage.status(self.cfg)["problems"][0])
            self.assertTrue(virage.install(self.cfg, download=self.download)["verified"])
        self.assertEqual(os.listdir(self.home), [VERSION])

    def test_flight_file_gives_the_path_or_says_what_to_do(self):
        entry = release(self.zip)
        with self.pinned(entry):
            with self.assertRaises(virage.VirageError) as caught:
                virage.flight_file(self.cfg)
            self.assertEqual(str(caught.exception), "VIrage's flight file is not downloaded yet. Download it first.")
            virage.install(self.cfg, download=self.download)
            flight = virage.flight_file(self.cfg)
            self.assertEqual(flight, os.path.join(self.folder, "tools", "virage.dll"))
            self.assertEqual(read(flight), DLL)
            self.change_one_byte("licenses/VIrage.txt")
            with self.assertRaises(virage.VirageError) as caught:
                virage.flight_file(self.cfg)
            self.assertIn("VIrage's files are not as they were downloaded", str(caught.exception))
            self.assertIn("licenses/VIrage.txt", str(caught.exception))
            os.remove(flight)
            with self.assertRaises(virage.VirageError) as caught:
                virage.flight_file(self.cfg)
        text = str(caught.exception)
        self.assertTrue(text.startswith("VIrage's flight file is gone or was changed, for example removed by an "
                                        "antivirus program. Download it again."), text)
        self.assertIn("tools/virage.dll is missing", text)
        with self.pinned(None), self.assertRaises(virage.VirageError) as caught:
            virage.flight_file(self.cfg)
        self.assertEqual(str(caught.exception), "this build of rbench names no VIrage release")


class StageTest(Case):
    def setUp(self):
        super().setUp()
        self.entry = release(self.zip)
        self.install(self.entry)
        self.run_dir = os.path.join(self.work, "runs", "constructed-run")
        os.makedirs(self.run_dir)

    def test_stage_copies_the_verified_file_and_checks_the_copy(self):
        with self.pinned(self.entry):
            staged = virage.stage(self.cfg, self.run_dir)
            self.assertEqual(staged, os.path.join(self.run_dir, "virage", "virage.dll"))
            self.assertEqual(read(staged), DLL)
            self.assertEqual(tree(self.run_dir), ["virage/virage.dll"])
            with self.assertRaises(virage.VirageError) as caught:
                virage.stage(self.cfg, self.run_dir)
            self.assertIn("already has a VIrage folder", str(caught.exception))
            self.assertEqual(read(staged), DLL)

    def test_a_copy_that_differs_is_refused_and_removed(self):
        def spoiled(source, target):
            with open(target, "wb") as handle:
                handle.write(b"MZ something else " + read(source)[18:])
            return target

        with self.pinned(self.entry), mock.patch.object(shutil, "copyfile", side_effect=spoiled):
            with self.assertRaises(virage.VirageError) as caught:
                virage.stage(self.cfg, self.run_dir)
        self.assertIn("is not the pinned file", str(caught.exception))
        self.assertEqual(tree(self.run_dir), [])
        with self.pinned(self.entry), mock.patch.object(shutil, "copyfile", side_effect=OSError("constructed")):
            with self.assertRaises(virage.VirageError) as caught:
                virage.stage(self.cfg, self.run_dir)
        self.assertIn("could not be copied", str(caught.exception))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "virage")))
        with self.pinned(self.entry), mock.patch.object(os, "makedirs", side_effect=OSError("constructed: no folder")):
            with self.assertRaises(virage.VirageError) as caught:
                virage.stage(self.cfg, self.run_dir)
        self.assertIn("could not be copied into the run folder: constructed: no folder", str(caught.exception))

    def test_nothing_is_staged_from_a_file_that_does_not_verify(self):
        self.change_one_byte("tools/virage.dll")
        with self.pinned(self.entry), self.assertRaises(virage.VirageError) as caught:
            virage.stage(self.cfg, self.run_dir)
        self.assertIn("Download it again", str(caught.exception))
        self.assertEqual(tree(self.run_dir), [])
        absent = os.path.join(self.work, "runs", "no-such-run")
        with self.pinned(self.entry), self.assertRaises(virage.VirageError) as caught:
            virage.stage(self.cfg, absent)
        self.assertIn("the run folder is missing", str(caught.exception))
        self.assertFalse(os.path.exists(absent))


class CheckLoadsTest(Case):
    """check_loads with the test program replaced by a stand-in that answers as Windows would."""

    def setUp(self):
        super().setUp()
        self.entry = release(self.zip)
        self.flight = os.path.join(self.folder, "tools", "virage.dll")
        self.slept = []

    def check(self, answer=(True, None, ""), during_wait=None, cfg=None):
        """(result, the paths the stand-in was asked to load)."""
        loaded = []

        def sleep(seconds):
            self.slept.append(seconds)
            if during_wait:
                during_wait()

        def child(path, *more):
            loaded.append(path)
            return answer(path) if callable(answer) else answer

        with self.pinned(self.entry), mock.patch.object(virage, "_load_in_child", side_effect=child):
            result = virage.check_loads(cfg or self.cfg, wait_s=2, sleep=sleep)
        self.assertEqual(sorted(result), ["loaded", "ok", "simulated", "still_there", "text", "verified",
                                          "windows_error"])
        # rbench never asks anyone to weaken their PC's protection.
        for words in ("switch off", "turn off", "switch it off", "turn it off", "disable", "exclusion", "exception"):
            self.assertNotIn(words, result["text"].lower())
        return result, loaded

    def flags(self, result):
        return result["ok"], result["verified"], result["still_there"], result["loaded"]

    def test_practice_mode_checks_and_loads_nothing(self):
        result, loaded = self.check(cfg=dict(self.cfg, fake=True))
        self.assertEqual(self.flags(result), (True, True, True, True))
        self.assertTrue(result["simulated"])
        self.assertIn("Practice mode", result["text"])
        self.assertEqual((loaded, self.slept), ([], []))
        self.assertFalse(os.path.exists(self.home))

    def test_a_file_that_is_not_ready_is_not_loaded(self):
        result, loaded = self.check()
        self.assertEqual(self.flags(result), (False, False, False, False))
        self.assertEqual(result["text"], "VIrage's flight file is not downloaded yet. Download it first.")
        self.install(self.entry)
        self.change_one_byte("tools/virage.dll")
        result, more = self.check()
        self.assertEqual(self.flags(result), (False, False, False, False))
        self.assertIn("gone or was changed", result["text"])
        self.assertEqual((loaded, more, self.slept), ([], [], []))

    def test_a_verified_file_is_waited_for_verified_again_and_loaded(self):
        self.install(self.entry)
        result, loaded = self.check()
        self.assertEqual(self.flags(result), (True, True, True, True))
        self.assertFalse(result["simulated"])
        self.assertIsNone(result["windows_error"])
        self.assertEqual((loaded, self.slept), ([self.flight], [2.0]))
        # What it shows, and honestly what it does not.
        self.assertIn("Windows loaded it in a test program", result["text"])
        self.assertIn("does not show that the file can change the game", result["text"])
        self.assertIn("Only a flight shows that", result["text"])

    def test_a_file_taken_during_the_wait_is_not_loaded(self):
        self.install(self.entry)
        result, loaded = self.check(during_wait=lambda: os.remove(self.flight))
        self.assertEqual(self.flags(result), (False, True, False, False))
        self.assertEqual(loaded, [])
        self.assertIn("removed or changed within 2 seconds", result["text"])
        self.assertIn("protection program", result["text"])
        self.assertIn("Flights with the benchmark save are not affected", result["text"])

    def test_a_load_windows_refuses_says_why_in_plain_words(self):
        self.install(self.entry)
        for code, words in ((225, "a protection program on this PC stopped it"),
                            (226, "a protection program on this PC stopped it"),
                            (4551, "a rule on this PC blocks files like it"),
                            (1260, "a rule on this PC blocks files like it"),
                            (126, "Windows could not find it or a file it needs"),
                            (193, "Windows error 193: constructed words of Windows")):
            with self.subTest(code=code):
                result, loaded = self.check(answer=(False, code, "constructed words of Windows"))
                self.assertEqual(self.flags(result), (False, True, True, False))
                self.assertEqual((result["windows_error"], loaded), (code, [self.flight]))
                self.assertIn(words, result["text"])
                self.assertIn("Windows error %d: constructed words of Windows" % code, result["text"])
                self.assertIn("Flying without a save will not work on this PC as it is", result["text"])
                self.assertIn("Leave your protection on", result["text"])

    def test_a_file_that_is_gone_after_the_load_is_said_to_be_gone(self):
        self.install(self.entry)

        def taken(path):
            os.remove(path)
            return False, 225, "constructed words of Windows"

        result, _loaded = self.check(answer=taken)
        self.assertEqual(self.flags(result), (False, True, True, False))
        self.assertIn("the file is gone now", result["text"])
        self.assertIn("most likely removed it", result["text"])

    def test_a_file_that_is_taken_right_after_the_load_fails_the_check(self):
        # Some protection programs take a file only once a program has loaded it: the load alone proves too little.
        self.install(self.entry)

        def taken(path):
            os.remove(path)
            return True, None, ""

        result, loaded = self.check(answer=taken)
        self.assertEqual(self.flags(result), (False, True, True, True))
        self.assertEqual(loaded, [self.flight])
        self.assertIn("removed or changed right after", result["text"])
        self.assertIn("protection program", result["text"])
        self.assertIn("Flights with the benchmark save are not affected", result["text"])

    def test_a_test_program_that_gives_no_answer_proves_nothing_either_way(self):
        self.install(self.entry)
        result, _loaded = self.check(answer=(False, None, "the test program ended with exit code 9"))
        self.assertEqual(self.flags(result), (False, True, True, False))
        self.assertIn("rbench cannot tell whether the file loads on this PC", result["text"])
        self.assertIn("exit code 9", result["text"])
        self.assertNotIn("will not work", result["text"])


class TestProgramTest(Case):
    """The short-lived Python that loads the file: its command line, its environment, and how its answer is read."""

    def run_child(self, answer):
        with mock.patch.object(virage, "_run_child", side_effect=[answer]) as run:
            found = virage._load_in_child(os.path.join(self.work, "virage.dll"), 7)
        return found, run

    def done(self, code, output=b""):
        return code, output

    def as_a_runner(self, code=0, wrote=b"loaded", job=0x1234, spawn_error=None):
        """virage._run_as_a_runner with stand-ins for the two Windows modules. Returns (what it returned or raised,
        what the stand-ins saw): the test program "writes" wrote and ends with code (None: it never ends)."""
        seen = {"spawned": [], "closed": [], "process": None}
        self.program = os.path.join(self.work, "python")

        class Started:
            killed = closed = False

            def wait(self, timeout):
                seen["waited"] = timeout
                if code is None:
                    raise subprocess.TimeoutExpired(["python"], timeout)
                return code

            def kill(self):
                self.killed = True

            def close(self):
                self.closed = True

        def spawn(command, env, cwd, **options):
            seen["spawned"].append((command, env, cwd, dict(options)))
            if spawn_error is not None:
                raise spawn_error
            options["stdout"].write(wrote)                      # the real one hands the file's handle to the child
            options["stdout"].flush()
            seen["process"] = Started()
            return seen["process"]

        elevate = types.SimpleNamespace(spawn=spawn)
        winutil = types.SimpleNamespace(kill_on_close_job=lambda: job, close_handle=seen["closed"].append)
        with mock.patch.object(rbench, "elevate", elevate, create=True), \
                mock.patch.object(rbench, "winutil", winutil, create=True):
            try:
                found = virage._run_as_a_runner([self.program, "-c", "pass"], {"KEEP_THIS": "kept"}, 7)
            except (OSError, subprocess.TimeoutExpired) as error:
                found = error
        return found, seen

    def test_the_environment_has_none_of_the_files_or_rbenchs_variables(self):
        given = {"BENCHMARK_BOOT_FALLBACK": "1", "BENCHMARK_PASS_COUNT": "6", "VIRAGE_FLIGHT": "1",
                 "RBENCH_PROXY": "1", "RBENCH_HOOK_DLL": "x", "benchmark_run_dir": "x", "Virage_Flight": "1",
                 "KEEP_THIS": "kept", "PATH": "kept too", "MY_BENCHMARK_NOTE": "kept as well"}
        self.assertEqual(virage.quiet_environ(given),
                         {"KEEP_THIS": "kept", "PATH": "kept too", "MY_BENCHMARK_NOTE": "kept as well"})
        with mock.patch.dict(os.environ, {"BENCHMARK_BOOT_FALLBACK": "1", "VIRAGE_FLIGHT": "1", "RBENCH_PROXY": "1",
                                          "KEEP_THIS": "kept"}):
            found, run = self.run_child(self.done(0, b"loaded"))
        self.assertEqual(found, (True, None, ""))
        command, environment, timeout = run.call_args.args
        self.assertEqual(command[0], paths.python_exe())
        self.assertEqual(command[1], "-I")                      # nothing of the user's Python setup is read
        self.assertEqual(command[-1], os.path.join(self.work, "virage.dll"))
        self.assertIn("ctypes.WinDLL(sys.argv[1])", command[command.index("-c") + 1])
        self.assertEqual(environment.get("KEEP_THIS"), "kept")
        self.assertEqual([name for name in environment
                          if name.upper().startswith(("BENCHMARK_", "VIRAGE_", "RBENCH_"))], [])
        self.assertEqual(timeout, 7)
        compile(command[command.index("-c") + 1], "the test program", "exec")

    def test_it_starts_as_a_runner_does_with_standard_rights_and_inside_a_job(self):
        # The file is a third party's: its start code never gets the rights of an elevated rbench, and whatever it
        # leaves running ends with the check.
        found, seen = self.as_a_runner(code=3, wrote=b"refused 5 constructed words")
        self.assertEqual(found, (3, b"refused 5 constructed words"))
        (command, env, cwd, options), = seen["spawned"]
        self.assertEqual((command, env), ([self.program, "-c", "pass"], {"KEEP_THIS": "kept"}))
        self.assertEqual(cwd, self.work)                        # its own program's folder, not rbench's current one
        self.assertEqual((options["rights"], options["job"]), ("standard", 0x1234))
        self.assertEqual((options["stdin"], options["stderr"]), (subprocess.DEVNULL, subprocess.DEVNULL))
        self.assertTrue(hasattr(options["stdout"], "fileno"))   # a file: the start refuses a pipe
        self.assertEqual(options["creationflags"], 0x08000000)  # no console window
        self.assertEqual((seen["waited"], seen["process"].killed, seen["process"].closed), (7, False, True))
        self.assertEqual(seen["closed"], [0x1234])              # the job is closed, which ends what is left in it
        # Only the start of a long answer is read.
        found, _seen = self.as_a_runner(wrote=b"x" * (virage._ANSWER_LIMIT + 100))
        self.assertEqual(found, (0, b"x" * virage._ANSWER_LIMIT))

    def test_a_test_program_that_hangs_is_ended_and_one_without_a_job_never_starts(self):
        found, seen = self.as_a_runner(code=None)
        self.assertIsInstance(found, subprocess.TimeoutExpired)
        self.assertEqual((seen["process"].killed, seen["process"].closed, seen["closed"]), (True, True, [0x1234]))
        found, seen = self.as_a_runner(job=None)
        self.assertIsInstance(found, OSError)
        self.assertIn("no job object", str(found))
        self.assertEqual((seen["spawned"], seen["closed"]), ([], []))
        found, seen = self.as_a_runner(spawn_error=OSError("constructed: not let run"))
        self.assertEqual((str(found), len(seen["spawned"]), seen["closed"]), ("constructed: not let run", 1, [0x1234]))

    def test_windows_gives_the_test_program_a_runners_rights_and_no_other_way_is_taken_there(self):
        plain = subprocess.CompletedProcess(["python"], 0, b"x" * (virage._ANSWER_LIMIT + 100), b"")
        with mock.patch.object(virage, "_run_as_a_runner", return_value=(0, b"loaded")) as as_a_runner, \
                mock.patch.object(subprocess, "run", return_value=plain) as run:
            found = virage._run_child(["python"], {"KEEP_THIS": "kept"}, 7)
        if os.name == "nt":
            self.assertEqual((found, run.call_count), ((0, b"loaded"), 0))
            self.assertEqual(as_a_runner.call_args.args, (["python"], {"KEEP_THIS": "kept"}, 7))
        else:
            self.assertEqual((found, as_a_runner.call_count), ((0, b"x" * virage._ANSWER_LIMIT), 0))
            self.assertEqual((run.call_args.kwargs["env"], run.call_args.kwargs["timeout"]), ({"KEEP_THIS": "kept"}, 7))

    def test_the_answer_of_the_test_program_is_read(self):
        cases = ((self.done(0, b"loaded"), (True, None, "")),
                 (self.done(3, b"refused 225 constructed words\r\nof Windows.\r\n"),
                  (False, 225, "constructed words of Windows")),
                 (self.done(3, b"refused 0 constructed words without a code"),
                  (False, None, "constructed words without a code")),
                 (self.done(3, b"something else"), (False, None, "the test program ended with exit code 3")),
                 (self.done(0, b""), (False, None, "the test program ended with exit code 0")),
                 (self.done(1, b"Traceback"), (False, None, "the test program ended with exit code 1")),
                 (subprocess.TimeoutExpired(["python"], 7), (False, None, "the test program did not end within 7 "
                                                                          "seconds")),
                 (OSError("constructed"), (False, None, "the test program did not run: constructed")),
                 # As the start raises it: the command line it names (the test program's own lines) is left out.
                 (OSError(5, "constructed words of the start", "python -c import ctypes"),
                  (False, None, "the test program did not run: constructed words of the start")))
        for answer, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(self.run_child(answer)[0], expected)

    @unittest.skipUnless(os.name == "nt", "loads a file with Windows' own loader")
    def test_windows_loads_a_system_file_in_the_test_program(self):
        system_file = os.path.join(os.environ["SystemRoot"], "System32", "version.dll")
        with mock.patch.dict(os.environ, {"BENCHMARK_BOOT_FALLBACK": "1", "RBENCH_PROXY": "1"}):
            self.assertEqual(virage._load_in_child(system_file), (True, None, ""))

    @unittest.skipUnless(os.name == "nt", "loads a file with Windows' own loader")
    def test_windows_refuses_a_file_that_is_no_program_and_a_missing_one(self):
        import core_support
        # The test program has standard rights also when this test runs elevated, and a plain mkdtemp folder does
        # not let such a program in everywhere (core_support.temp_dir_for_this_user says where and why).
        folder = core_support.temp_dir_for_this_user("rb-virage-load-")
        self.addCleanup(shutil.rmtree, folder, True)
        fake_dll = os.path.join(folder, "constructed.dll")
        with open(fake_dll, "wb") as handle:
            handle.write(b"MZ constructed bytes that are no program\n" * 20)
        loaded, code, words = virage._load_in_child(fake_dll)
        self.assertFalse(loaded)
        self.assertIsInstance(code, int)
        self.assertNotEqual(code, 5)                            # refused as a program, not for want of access
        self.assertTrue(words)
        loaded, code, _words = virage._load_in_child(os.path.join(folder, "absent.dll"))
        self.assertEqual((loaded, code in (2, 3, 126)), (False, True))

    @unittest.skipUnless(os.name == "nt", "starts a program with Windows' own calls")
    def test_windows_gives_the_test_program_no_administrator_rights(self):
        # Where this test runs elevated (the CI runner), the test program still has standard rights; elsewhere it
        # has them anyway. Its answer comes back through the file it was given, cut to the limit.
        asks = "import ctypes, sys; sys.stdout.write(str(ctypes.windll.shell32.IsUserAnAdmin()) + 'x' * 5000)"
        ended, wrote = virage._run_child([sys.executable, "-I", "-c", asks], virage.quiet_environ(), 30)
        self.assertEqual((ended, wrote), (0, b"0" + b"x" * (virage._ANSWER_LIMIT - 1)))
        with self.assertRaises(subprocess.TimeoutExpired):
            virage._run_child([sys.executable, "-I", "-c", "import time; time.sleep(30)"], virage.quiet_environ(), 0.5)


# What a good start printed in the trial flights, in that order: each line is the marker, the table's piece, and a
# constructed rest (the file's own lines are longer).
GOOD_START = (
    "virage: patching from the load-time thread (constructed rest)",
    "virage: startup screens, script fade-outs and more, constructed",
    "virage: tick after script_call",
    "virage: prologue scripts refused",
    "virage: story mode for 30 ticks, constructed rest",
)
WAITING = "virage: ready-check constructed=%d"


class StartRulesTest(Case):
    """The table of what the flight file says while it starts, and the functions that read it."""

    def test_the_texts_of_0_7_3(self):
        # Every text below is a piece of a message of VIrage 0.7.3, read in VIrage's source at its commit 9e2e6ad
        # ("Version 0.7.3"). The comments name file and line there; a file without a folder lies in
        # crates/virage/src/. A change here means: read the pinned release's source again.
        rules = virage.START_RULES["0.7.3"]
        self.assertEqual(sorted(rules), ["changed", "errors", "loaded_file", "loaded_other_text", "loaded_text",
                                         "marker", "prologue", "refusals", "steps", "unwanted", "unwanted_files",
                                         "waiting"])
        # Each message begins with it: lib.rs:80, 135, 159; boot.rs:150, 155, 177, 195; tick.rs:53, 64;
        # script.rs:141; flight.rs:846, 868; present.rs:222, 248; stats.rs:150; scout.rs:87.
        self.assertEqual(rules["marker"], "virage:")
        self.assertEqual(rules["loaded_file"], "virage-loaded.txt")             # lib.rs:54
        self.assertEqual(rules["loaded_text"], "load-time thread")              # lib.rs:125
        self.assertEqual(rules["loaded_other_text"], "mapped-title call")       # lib.rs:66
        self.assertEqual(rules["steps"], (
            ("patching", "patching from the load-time thread"),                 # lib.rs:159
            ("boot", "startup screens, script fade-outs"),                      # boot.rs:195
            ("tick", "tick after script_call"),                                 # tick.rs:64
            ("flyover", "story mode for"),                                      # script.rs:141, up to its number
        ))
        self.assertEqual(rules["changed"], "tick")
        # boot.rs:150, printed by a thread that is started at boot.rs:194, one line before the boot line.
        self.assertEqual(rules["prologue"], "prologue scripts refused")
        self.assertEqual(rules["waiting"], "ready-check")                       # flight.rs:846, every 2 s (843)
        self.assertEqual([(piece, code) for piece, code, _sentence in rules["refusals"]], [
            ("unexpected code", "flight_file_refused"),                         # boot.rs:177 and tick.rs:53
            ("never appeared in memory", "flight_file_refused"),                # lib.rs:135, after 900 s (lib.rs:134)
            ("nothing patched", "flight_file_refused"),                         # boot.rs:177 and lib.rs:135
            ("no tick", "flight_file_refused"),                                 # tick.rs:53
            ("prologue not refused", "flight_file_refused"),                    # boot.rs:155
            ("cannot open scenario.jsonl", "flight_file_refused"),              # flight.rs:868
        ])
        self.assertEqual(rules["unwanted"], (
            "frame capture on",                                                 # present.rs:248
            "cannot create the frame file",                                     # present.rs:222
            "cannot open metrics",                                              # stats.rs:150
            "scout:",                                                           # scout.rs:87
        ))
        # The names VIrage's own program gives the file to write to: virage/record.py:505 and 954 (the frame
        # file), virage/record.py:922 (the folder of the counters, filled at stats.rs:145).
        self.assertEqual(rules["unwanted_files"], ("presents.csv", "metrics"))
        self.assertEqual(sorted(rules["errors"]), sorted([
            "invalid_pass_count",                                               # docs/failures.md:58
            "invalid_flight_route",                                             # docs/failures.md:59
            "flight_path_unreadable", "flight_path_invalid",                    # docs/failures.md:60
            "flight_path_start_mismatch",                                       # docs/failures.md:61
            "invalid_flight_waypoint",                                          # docs/failures.md:62
            "player_or_scene_unavailable",                                      # docs/failures.md:68
            "player_unavailable",                                               # docs/failures.md:69
            "flight_position_mismatch",                                         # docs/failures.md:75
            "camera_telemetry_unavailable",                                     # docs/failures.md:76
            "camera_not_on_route",                                              # docs/failures.md:77
            "flight_clock_readback_mismatch",                                   # docs/failures.md:78
            # The document does not list these two, the file can write them: flight.rs:282 and 293.
            "script_camera_no_owner_tick", "script_camera_not_created",
        ]))

    def test_every_table_has_the_same_shape_and_plain_sentences(self):
        for version, rules in virage.START_RULES.items():
            with self.subTest(version=version):
                self.assertEqual(sorted(rules), sorted(virage.START_RULES["0.7.3"]))
                names = [name for name, _piece in rules["steps"]]
                self.assertEqual(len(set(names)), len(names))
                self.assertIn(rules["changed"], names)
                pieces = ([piece for _name, piece in rules["steps"]] + [rules["prologue"], rules["waiting"]]
                          + [piece for piece, _code, _sentence in rules["refusals"]] + list(rules["unwanted"]))
                self.assertEqual(len(set(pieces)), len(pieces))
                for piece in pieces:
                    # A piece is matched behind the marker, so it never holds the marker itself.
                    self.assertTrue(piece and piece == piece.strip() and rules["marker"] not in piece, piece)
                # No refusal or unwanted piece is part of a line of a good start, and the other way round.
                good = [piece for _name, piece in rules["steps"]] + [rules["prologue"], rules["waiting"]]
                for bad in pieces[len(good):]:
                    self.assertEqual([piece for piece in good if bad in piece or piece in bad], [], bad)
                sentences = ([sentence for _piece, _code, sentence in rules["refusals"]]
                             + list(rules["errors"].values()) + [virage.error_sentence("constructed_name", version)])
                for sentence in sentences:
                    self.assertTrue(sentence[0].isupper() and sentence.endswith("."), sentence)
                    self.assertLess(len(sentence), 260, sentence)
                    # Plain words: no variable, no file type, no word of the trade, and never "weaken your PC".
                    for word in ("BENCHMARK_", "VIRAGE_", "RBENCH_", "dll", "hook", "patch", "inject", "--",
                                 "switch off", "turn off", "disable", "exclusion", "antivirus"):
                        self.assertNotIn(word, sentence.lower() if word.islower() else sentence, sentence)
                for _piece, code, sentence in rules["refusals"]:
                    self.assertEqual(code, virage.FLIGHT_FILE_REFUSED)
                    self.assertIn("VIrage's flight file", sentence)
                    self.assertTrue("benchmark save" in sentence or "Run again." in sentence, sentence)

    def test_the_pinned_version_has_a_table(self):
        # This checkout's pin. A new pin fails here until that release's source was read and its table added:
        # without one a run could not be watched, and its checks could only answer "unknown".
        pinned = virage.pin(pins.load(pins.pins_path()))["version"]
        self.assertIn(pinned, virage.START_RULES)
        self.assertIs(virage.start_rules(pinned), virage.START_RULES[pinned])
        entry = release(self.zip)
        with self.pinned(dict(entry, version="0.7.3")):
            self.assertIs(virage.start_rules(), virage.START_RULES["0.7.3"])
            self.assertEqual(virage.classify(GOOD_START)["state"], "changed")
        # A version without a table, and a build that pins nothing: no table, said without an error.
        for entry in (entry, None):
            with self.pinned(entry):
                self.assertIsNone(virage.start_rules())
                self.assertIsNone(virage.unwanted())
                self.assertIsNone(virage.loaded_by("load-time thread\n"))
                found = virage.classify(GOOD_START)
                self.assertEqual((found["known"], found["state"], found["steps"], found["refusal"]),
                                 (False, "unknown", {}, None))
                self.assertIs(virage.start_rules("0.7.3"), virage.START_RULES["0.7.3"])
        for unknown in ("9.9.9", "0.7", "", "practice", 7, ("0.7.3",)):
            self.assertIsNone(virage.start_rules(unknown))
        self.assertEqual(virage.UNKNOWN_VERSION, "this rbench does not know that flight file version")

    def classify(self, lines):
        found = virage.classify(list(lines), "0.7.3")
        self.assertEqual(sorted(found), ["in_order", "known", "last_waiting", "missing", "prologue", "refusal",
                                         "state", "steps", "unwanted", "waiting"])
        self.assertTrue(found["known"])
        return found

    def test_a_good_start_is_read_step_by_step(self):
        states = [self.classify(GOOD_START[:count])["state"] for count in range(len(GOOD_START) + 1)]
        self.assertEqual(states, ["silent", "started", "started", "changed", "changed", "changed"])
        found = self.classify(GOOD_START)
        self.assertEqual(found["steps"], {"patching": 0, "boot": 1, "tick": 2, "flyover": 4})
        self.assertEqual((found["missing"], found["in_order"], found["prologue"]), ([], True, 3))
        self.assertEqual((found["refusal"], found["unwanted"], found["waiting"], found["last_waiting"]),
                         (None, [], 0, None))
        # Among the runner's own lines, as bytes or text, with the runner's words glued in front of a line.
        # What is no text at all is passed over.
        log = ["constructed runner line", b"mapped at 0x7ffeb1830000", "INFO constructed: " + GOOD_START[0],
               "", GOOD_START[1].encode("ascii"), None] + list(GOOD_START[2:])
        found = self.classify(log)
        self.assertEqual(found["steps"], {"patching": 2, "boot": 4, "tick": 6, "flyover": 8})
        self.assertEqual((found["state"], found["missing"], found["in_order"], found["prologue"]),
                         ("changed", [], True, 7))
        # The lines are only read: what was given is as it was.
        self.assertEqual(log[4:6], [GOOD_START[1].encode("ascii"), None])
        # The waiting lines are counted and only the last one is kept.
        found = self.classify(list(GOOD_START) + [WAITING % number for number in range(40)])
        self.assertEqual((found["waiting"], found["last_waiting"], found["state"]), (40, WAITING % 39, "changed"))

    def test_the_prologue_line_has_no_fixed_place_after_the_patching_line(self):
        patching, boot, tick, prologue, flyover = GOOD_START
        for order in ((patching, prologue, boot, tick, flyover), (patching, boot, prologue, tick, flyover),
                      (patching, boot, tick, flyover, prologue)):
            found = self.classify(order)
            self.assertEqual((found["state"], found["missing"], found["in_order"]), ("changed", [], True))
            self.assertEqual(found["prologue"], order.index(prologue))
        # Not seen, or only before the patching line: it does not count.
        self.assertIsNone(self.classify((patching, boot, tick, flyover))["prologue"])
        self.assertIsNone(self.classify((prologue, patching, boot, tick, flyover))["prologue"])
        self.assertEqual(self.classify((prologue, patching, prologue))["prologue"], 2)

    def test_steps_that_are_missing_or_out_of_order_are_said(self):
        patching, boot, tick, prologue, flyover = GOOD_START
        found = self.classify((patching, tick, boot, prologue, flyover))
        self.assertEqual((found["state"], found["missing"], found["in_order"]), ("changed", [], False))
        found = self.classify((boot, tick))
        self.assertEqual((found["state"], found["missing"], found["in_order"]), ("changed", ["patching", "flyover"],
                                                                                 True))
        # A later sign of the file proves the earlier steps to a watcher, also when their lines were lost.
        self.assertEqual(self.classify((flyover,))["state"], "changed")
        self.assertEqual(self.classify((WAITING % 1,))["state"], "changed")
        self.assertEqual(self.classify((patching, boot))["state"], "started")
        # The other start (the runner called into the file) is not the patching step rbench waits for.
        found = self.classify(("virage: patching from the constructed other mapped-title call",))
        self.assertEqual((found["state"], found["steps"]["patching"]), ("started", None))
        self.assertEqual(self.classify(())["state"], "silent")
        self.assertEqual(self.classify(("constructed runner line", "tick after script_call"))["state"], "silent")

    def test_each_refusal_is_found_with_its_code_and_sentence(self):
        rules = virage.START_RULES["0.7.3"]
        for piece, code, sentence in rules["refusals"]:
            with self.subTest(piece=piece):
                line = "virage: constructed site: %s (constructed)" % piece
                found = self.classify([GOOD_START[0], "constructed runner line", "WARN glued in front " + line])
                self.assertEqual(found["state"], "refused")
                self.assertEqual(found["refusal"], {"piece": piece, "code": code, "sentence": sentence, "index": 2,
                                                    "line": line})
                self.assertEqual(found["steps"]["patching"], 0)
        # A refusal that comes late still ends a start that had looked good.
        found = self.classify(list(GOOD_START) + ["virage: constructed: prologue not refused"])
        self.assertEqual((found["state"], found["refusal"]["piece"], found["refusal"]["index"]),
                         ("refused", "prologue not refused", 5))
        self.assertEqual(found["missing"], [])
        # A line with two pieces is read as the one that is tried first, and the first refusing line decides.
        for line, piece in (("virage: constructed: unexpected code, nothing patched (constructed)", "unexpected code"),
                            ("virage: constructed: unexpected code, no tick", "unexpected code"),
                            ("virage: constructed never appeared in memory; nothing patched",
                             "never appeared in memory")):
            found = self.classify([line, "virage: cannot open scenario.jsonl"])
            self.assertEqual((found["refusal"]["piece"], found["refusal"]["index"]), (piece, 0))

    def test_a_piece_counts_only_behind_the_marker(self):
        rules = virage.START_RULES["0.7.3"]
        every = ([piece for _name, piece in rules["steps"]] + [rules["prologue"], rules["waiting"]]
                 + [piece for piece, _code, _sentence in rules["refusals"]] + list(rules["unwanted"]))
        # On lines of the runner alone (the last one names the flight file, not its marker).
        found = self.classify(["constructed runner line: %s" % piece for piece in every]
                              + ["loading D:\\data\\runs\\r\\virage\\virage.dll: unexpected code"])
        self.assertEqual((found["state"], found["refusal"], found["unwanted"], found["waiting"]),
                         ("silent", None, [], 0))
        self.assertEqual(found["missing"], ["patching", "boot", "tick", "flyover"])
        # In the runner's words in front of the marker: a folder named like a refusal refuses nothing.
        found = self.classify(["D:\\Games\\no tick\\unexpected code\\scout: " + GOOD_START[2]])
        self.assertEqual((found["state"], found["refusal"], found["unwanted"]), ("changed", None, []))

    def test_unwanted_pieces_and_files(self):
        self.assertEqual(virage.unwanted("0.7.3"), {
            "pieces": ("frame capture on", "cannot create the frame file", "cannot open metrics", "scout:"),
            "files": ("presents.csv", "metrics")})
        self.assertEqual(self.classify(GOOD_START)["unwanted"], [])
        lines = list(GOOD_START) + ["virage: frame capture on (constructed)", "virage: scout: constructed words",
                                    "virage: cannot open metrics, constructed", WAITING % 1,
                                    "virage: cannot create the frame file"]
        found = self.classify(lines)
        self.assertEqual([(entry["piece"], entry["index"], entry["line"]) for entry in found["unwanted"]],
                         [("frame capture on", 5, lines[5]), ("scout:", 6, lines[6]),
                          ("cannot open metrics", 7, lines[7]), ("cannot create the frame file", 9, lines[9])])
        # Unwanted is not refused: the flight goes on, and the checks say afterwards what it was.
        self.assertEqual((found["state"], found["refusal"]), ("changed", None))
        # None of the names is one rbench writes into a run folder itself.
        for name in virage.unwanted("0.7.3")["files"]:
            self.assertNotIn(name, ("runner.log", "scenario.jsonl", "proxy.log", "virage", "data", "run.json",
                                    virage.START_RULES["0.7.3"]["loaded_file"]))

    def test_the_mark_in_the_run_folder(self):
        self.assertEqual(virage.loaded_by("load-time thread\n", "0.7.3"), "thread")
        self.assertEqual(virage.loaded_by("load-time thread\nload-time thread\n", "0.7.3"), "thread")
        # The file appends: when the runner called into it as well, both texts are there, and it is that start.
        self.assertEqual(virage.loaded_by("mapped-title call\n", "0.7.3"), "call")
        self.assertEqual(virage.loaded_by("load-time thread\nmapped-title call\n", "0.7.3"), "call")
        self.assertEqual(virage.loaded_by(b"load-time thread\r\n", "0.7.3"), "thread")     # as read from the file
        for text in ("", "constructed other words\n", None, b"", 7):
            self.assertIsNone(virage.loaded_by(text, "0.7.3"))
        self.assertIsNone(virage.loaded_by("load-time thread\n", "9.9.9"))

    def test_error_names_get_a_sentence(self):
        rules = virage.START_RULES["0.7.3"]
        for name, sentence in rules["errors"].items():
            self.assertEqual(virage.error_sentence(name, "0.7.3"), sentence)
        self.assertEqual(virage.error_sentence("camera_not_on_route", "0.7.3"),
                         "The camera did not stay on the route during the flight. Run again.")
        # What rbench itself gave the file is not the user's to repair.
        for name in ("invalid_pass_count", "invalid_flight_route", "flight_path_unreadable", "flight_path_invalid",
                     "flight_path_start_mismatch", "invalid_flight_waypoint"):
            self.assertIn("not in your set-up", rules["errors"][name])
            self.assertNotIn("Run again.", rules["errors"][name])
        # An unknown name is a failed flight all the same, and is said in a sentence, not as an error of rbench.
        unknown = "The flight file reported an error this rbench does not know (%s). The run counts as failed."
        self.assertEqual(virage.error_sentence("constructed_new_name", "0.7.3"), unknown % "constructed_new_name")
        self.assertEqual(virage.error_sentence("camera_not_on_route", "9.9.9"), unknown % "camera_not_on_route")
        self.assertEqual(virage.error_sentence(None, "0.7.3"), unknown % "None")
        self.assertEqual(virage.error_sentence("a\nlong name " + "x" * 200, "0.7.3"),
                         unknown % ("a long name " + "x" * 48))


if __name__ == "__main__":
    unittest.main()
