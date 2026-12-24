# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""virage.py: VIrage's flight file is downloaded on request, kept only when the zip, its manifest and every kept
file agree with the pin, verified again before use, copied into a run folder, and tried in a test program.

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


if __name__ == "__main__":
    unittest.main()
