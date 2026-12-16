# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""unpack: every unsafe entry refuses the whole archive before anything is written, and a failure in the middle
leaves nothing. The archives are built in the test."""
import io
import os
import shutil
import struct
import sys
import tempfile
import threading
import unittest
import warnings
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from rbench import fetch, unpack  # noqa: E402


def build_zip(path, entries, compression=zipfile.ZIP_DEFLATED):
    """entries: [(name or ZipInfo, bytes)]; written as given, duplicates included."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with zipfile.ZipFile(path, "w", compression) as archive:
            for name, data in entries:
                archive.writestr(name, data)
    return path


def tree(folder):
    found = []
    for root, dirs, names in os.walk(folder):
        for name in names:
            found.append(os.path.relpath(os.path.join(root, name), folder).replace("\\", "/"))
    return sorted(found)


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-unpack-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.dest = os.path.join(self.root, "out")

    def zip(self, entries, name="a.zip", compression=zipfile.ZIP_DEFLATED):
        return build_zip(os.path.join(self.root, name), entries, compression)

    def assert_refused(self, entries, kind=unpack.UnsafeArchive, **limits):
        path = self.zip(entries)
        with self.assertRaises(kind) as caught:
            unpack.safe_extract(path, self.dest, **limits)
        self.assertFalse(os.path.exists(self.dest) and os.listdir(self.dest), "something was written")
        return caught.exception


class GoodArchives(Base):
    def test_unpacks_files_and_folders(self):
        path = self.zip([("runner.exe", b"MZ exe"), ("shader-replace/", b""), ("shader-replace/a.bin", b"A" * 1000),
                         ("shader-replace/nvidia-od/b.bin", b"B"), ("licenses/LICENSE", b"text")])
        done = unpack.safe_extract(path, self.dest)
        self.assertEqual(done, ["runner.exe", "shader-replace/a.bin", "shader-replace/nvidia-od/b.bin",
                                "licenses/LICENSE"])
        self.assertEqual(tree(self.dest), sorted(done))
        with open(os.path.join(self.dest, "shader-replace", "a.bin"), "rb") as handle:
            self.assertEqual(handle.read(), b"A" * 1000)

    def test_stored_and_compressed_entries(self):
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            dest = os.path.join(self.root, "m%d" % method)
            path = self.zip([("x.txt", b"hello" * 100)], name="m%d.zip" % method, compression=method)
            self.assertEqual(unpack.safe_extract(path, dest), ["x.txt"])

    def test_existing_empty_folder_is_accepted_but_not_a_full_one(self):
        os.makedirs(self.dest)
        path = self.zip([("a.txt", b"a")])
        unpack.safe_extract(path, self.dest)
        with self.assertRaises(ValueError):
            unpack.safe_extract(path, self.dest)

    def test_progress_is_reported(self):
        seen = []
        path = self.zip([("a.bin", b"a" * 200000)])
        unpack.safe_extract(path, self.dest, progress=lambda **fields: seen.append(fields))
        self.assertEqual(seen[-1], {"bytes": 200000, "total": 200000})


class UnsafeNames(Base):
    NAMES = ["../evil.txt", "a/../../evil.txt", "/abs.txt", "C:/Windows/evil.dll", "C:evil.txt", "file.txt:stream",
             "CON", "con.txt", "x/aux.dll", "LPT1.log", "COM\u00b9.txt", "nul .txt", "trailing.", "trailing ",
             "a/b /c.txt", "bad<name>.txt", "pipe|name", "a/./b.txt", "a//b.txt", "tab\tname"]

    def test_each_unsafe_name_refuses_the_whole_archive(self):
        for name in self.NAMES:
            with self.subTest(name=name):
                error = self.assert_refused([("ok-first.txt", b"fine"), (name, b"x")])
                self.assertIn(name.replace("\\", "/"), str(error))
                self.assertEqual(error.entry, name)

    def test_backslash_parts_are_separators(self):
        self.assertIsNotNone(unpack.entry_problem("a\\..\\..\\evil.txt"))
        self.assertIsNotNone(unpack.entry_problem("\\abs.txt"))
        self.assertIsNone(unpack.entry_problem("bin\\x64\\a.dll"))

    def test_plain_names_pass(self):
        for name in ("a.txt", "shader-replace/nvidia-od/b.bin", "bin/x64/sl.interposer.dll", "3rd-party-licenses.md",
                     "COM10.txt", "console.txt", "LPT.txt", "folder/"):
            self.assertIsNone(unpack.entry_problem(name), name)


class UnsafeEntries(Base):
    def test_unix_symbolic_link(self):
        info = zipfile.ZipInfo("link")
        info.create_system = 3
        info.external_attr = (0o120777 << 16)
        error = self.assert_refused([("a.txt", b"a"), (info, b"/etc/passwd")])
        self.assertIn("link", str(error))

    def test_windows_reparse_point(self):
        info = zipfile.ZipInfo("junction")
        info.create_system = 0
        info.external_attr = 0x400 | 0x10
        self.assert_refused([(info, b"")])

    def test_encrypted_entry(self):
        path = self.zip([("secret.txt", b"cipher")], compression=zipfile.ZIP_STORED)
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        for at, offset in ((data.find(b"PK\x03\x04"), 6), (data.rfind(b"PK\x01\x02"), 8)):
            flags = struct.unpack_from("<H", data, at + offset)[0]
            struct.pack_into("<H", data, at + offset, flags | 0x1)    # bit 0: the entry is encrypted
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(unpack.UnsafeArchive) as caught:
            unpack.safe_extract(path, self.dest)
        self.assertIn("encrypted", str(caught.exception))
        self.assertFalse(os.path.exists(self.dest))

    def test_duplicate_names_without_case(self):
        error = self.assert_refused([("Runner.exe", b"1"), ("runner.EXE", b"2")])
        self.assertIn("twice", str(error))

    def test_file_and_folder_of_one_name(self):
        error = self.assert_refused([("shaders", b"file"), ("shaders/a.bin", b"a")])
        self.assertIn("both as a file and as a folder", str(error))

    def test_unknown_compression_method(self):
        path = self.zip([("a.txt", b"abc")], compression=zipfile.ZIP_STORED)
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        central = data.rfind(b"PK\x01\x02")
        struct.pack_into("<H", data, central + 10, 99)
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(unpack.BadArchive) as caught:
            unpack.safe_extract(path, self.dest)
        self.assertIn("compression method 99", str(caught.exception))
        self.assertFalse(os.path.exists(self.dest))


class Bombs(Base):
    def test_declared_size_over_the_limit(self):
        error = self.assert_refused([("zeros.bin", b"\0" * (12 << 20))], max_bytes=10 << 20)
        self.assertIn("zip bomb", str(error))

    def test_sum_of_many_entries_over_the_limit(self):
        entries = [("part%02d.bin" % index, b"\0" * (1 << 20)) for index in range(12)]
        self.assert_refused(entries, max_bytes=10 << 20)

    def test_too_many_entries(self):
        error = self.assert_refused([("f%d.txt" % index, b"x") for index in range(6)], max_entries=5)
        self.assertIn("6 entries", str(error))

    def test_a_header_that_lies_about_its_size_is_caught_and_nothing_is_kept(self):
        path = self.zip([("first.txt", b"kept until the fault"), ("zeros.bin", b"\0" * (1 << 20))])
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        # Declare 1,000 bytes for the second entry in its local header and its central directory record.
        local = data.find(b"PK\x03\x04", 1)
        central = data.rfind(b"PK\x01\x02")
        struct.pack_into("<I", data, local + 22, 1000)
        struct.pack_into("<I", data, central + 24, 1000)
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(unpack.BadArchive):
            unpack.safe_extract(path, self.dest)
        self.assertFalse(os.path.exists(self.dest))

    def test_crc_fault_in_a_later_entry_removes_the_earlier_ones(self):
        path = self.zip([("first.txt", b"first"), ("second.txt", b"second entry data")],
                        compression=zipfile.ZIP_STORED)
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        at = data.find(b"second entry data")
        data[at] ^= 0xFF
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(unpack.BadArchive) as caught:
            unpack.safe_extract(path, self.dest)
        self.assertIn("damaged", str(caught.exception))
        self.assertFalse(os.path.exists(self.dest))

    def test_not_a_zip(self):
        path = os.path.join(self.root, "not.zip")
        with open(path, "wb") as handle:
            handle.write(b"this is not a zip file")
        with self.assertRaises(unpack.BadArchive):
            unpack.safe_extract(path, self.dest)


class Cancel(Base):
    def test_cancel_before_and_during(self):
        path = self.zip([("a.bin", os.urandom(300000)), ("b.bin", os.urandom(300000))])
        stop = threading.Event()
        stop.set()
        with self.assertRaises(fetch.Cancelled):
            unpack.safe_extract(path, self.dest, cancel=stop)
        self.assertFalse(os.path.exists(self.dest))
        later = threading.Event()
        with self.assertRaises(fetch.Cancelled):
            unpack.safe_extract(path, self.dest, cancel=later, progress=lambda **fields: later.set())
        self.assertFalse(os.path.exists(self.dest))

    def test_cancel_keeps_an_existing_empty_folder_empty(self):
        os.makedirs(self.dest)
        path = self.zip([("a.bin", os.urandom(200000))])
        later = threading.Event()
        with self.assertRaises(fetch.Cancelled):
            unpack.safe_extract(path, self.dest, cancel=later, progress=lambda **fields: later.set())
        self.assertEqual(os.listdir(self.dest), [])


class ExtractFiles(Base):
    def test_only_the_wanted_files(self):
        path = self.zip([("build/native/bin/x64/D3D12Core.dll", b"core"), ("LICENSE.txt", b"licence"),
                         ("../ignored-unsafe-entry", b"never read"), ("other.txt", b"not wanted")])
        done = unpack.extract_files(path, {"build/native/bin/x64/D3D12Core.dll": "D3D12Core.dll",
                                           "LICENSE.txt": "LICENSE.txt"}, self.dest)
        self.assertEqual(sorted(done), ["D3D12Core.dll", "LICENSE.txt"])
        self.assertEqual(tree(self.dest), ["D3D12Core.dll", "LICENSE.txt"])

    def test_a_missing_wanted_file_writes_nothing(self):
        path = self.zip([("a.txt", b"a")])
        with self.assertRaises(unpack.BadArchive):
            unpack.extract_files(path, {"a.txt": "a.txt", "b.txt": "b.txt"}, self.dest)
        self.assertEqual(tree(self.dest), [])

    def test_a_wanted_link_is_refused(self):
        info = zipfile.ZipInfo("lib/a.dll")
        info.create_system = 3
        info.external_attr = (0o120777 << 16)
        path = self.zip([(info, b"target")])
        with self.assertRaises(unpack.UnsafeArchive):
            unpack.extract_files(path, {"lib/a.dll": "a.dll"}, self.dest)

    def test_output_names_must_be_plain(self):
        path = self.zip([("a.txt", b"a")])
        for bad in ("..\\a.txt", "sub/a.txt", "CON", "a.txt:x"):
            with self.assertRaises(ValueError, msg=bad):
                unpack.extract_files(path, {"a.txt": bad}, self.dest)

    def test_a_damaged_wanted_file_removes_what_was_written(self):
        path = self.zip([("one.txt", b"one"), ("two.txt", b"two two two")], compression=zipfile.ZIP_STORED)
        with open(path, "rb") as handle:
            data = bytearray(handle.read())
        data[data.find(b"two two two")] ^= 0xFF
        with open(path, "wb") as handle:
            handle.write(data)
        with self.assertRaises(unpack.BadArchive):
            unpack.extract_files(path, {"one.txt": "one.txt", "two.txt": "two.txt"}, self.dest)
        self.assertEqual(tree(self.dest), [])

    def test_in_memory_zip_names_are_compared_exactly(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("License.txt", b"x")
        path = os.path.join(self.root, "case.zip")
        with open(path, "wb") as handle:
            handle.write(buffer.getvalue())
        with self.assertRaises(unpack.BadArchive):
            unpack.extract_files(path, {"LICENSE.txt": "LICENSE.txt"}, self.dest)


if __name__ == "__main__":
    unittest.main()
