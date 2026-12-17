# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import hashlib
import json
import shutil
import subprocess
import tempfile
import types
import unittest
import zipfile
from unittest import mock

import rbench
from rbench import vendor

HERE = os.path.dirname(os.path.abspath(__file__))
# vendor._pinned_hook_pack as written (the test cases patch it out: their pack is not the release's).
ORIGINAL_PINNED = vendor._pinned_hook_pack

# A constructed hook pack in the shape the hook-pack CI writes (design 7.3.6, WP-C): every file of the pack is
# listed, the three files a run stages among them. Every byte is made up.
PACK_FILES = {
    "shvi_core.dll": b"MZ constructed core " * 64,
    "natives/1794606036.json": b'{"natives": {"0x0000000000000001": "CONSTRUCTED"}}\n',
    "plugins/benchmark_flyover.asi": b"MZ constructed flight plugin " * 48,
    "LICENSES/ScriptHookVI-GPL-3.0.txt": b"constructed licence text one\n",
    "LICENSES/VIrage-MIT.txt": b"constructed licence text two\n",
    "NOTICE.md": b"# Constructed notice\n",
}
COMMIT_A = "0123456789abcdef0123456789abcdef01234567"
COMMIT_B = "89abcdef0123456789abcdef0123456789abcdef"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))


def pack_manifest(files=None, **changes):
    files = PACK_FILES if files is None else files
    manifest = {
        "schema": "rbench-hookpack-1", "version": 3,
        "shvi": {"commit": COMMIT_A, "abi": "1.10", "source": "fork snapshot",
                 "deps": {"minhook": COMMIT_B, "imgui": COMMIT_A, "zycore": COMMIT_B, "zydis": COMMIT_A}},
        "plugin": {"project": "VIrage", "commit": COMMIT_B, "file": "plugins/benchmark_flyover.asi"},
        "natives": {"file": "natives/1794606036.json", "entries": 1, "required_present": 1},
        "toolchain": {"runner_image": "local build (not windows-2022)", "vcvars_ver": "14.44",
                      "cl_version": "19.44.0", "generator": "Visual Studio 17 2022",
                      "flags": ["/Brepro"], "core_flags": ["/O2", "/Brepro"]},
        "files": {name: {"sha256": sha(data), "bytes": len(data)} for name, data in files.items()},
        "source_zip": {"name": "hook-pack-3-source.zip", "sha256": "0" * 64},
    }
    manifest.update(changes)
    return manifest


def listing(entries):
    """hook-pack.json text whose "files" are the given entries."""
    manifest = pack_manifest()
    manifest["files"] = entries
    return json.dumps(manifest)


def make_hook_pack(folder, files=None, manifest=None):
    """A constructed hook pack in folder; returns the folder."""
    files = PACK_FILES if files is None else files
    for name, data in files.items():
        write(os.path.join(folder, *name.split("/")), data)
    write(os.path.join(folder, "hook-pack.json"), json.dumps(manifest or pack_manifest(files), indent=1))
    return folder


def no_pins():
    """No release pins (a checkout before WP-J's pins, or tests independent of them)."""
    return mock.patch.object(vendor, "_pinned_hook_pack", return_value=None)


class Case(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="rb-vendor-")
        self.addCleanup(shutil.rmtree, self.work, True)
        self.pack = make_hook_pack(os.path.join(self.work, "hookpack"))
        self.cfg = {"work_dir": self.work, "hook_pack_dir": self.pack}
        patcher = no_pins()
        patcher.start()
        self.addCleanup(patcher.stop)

    def change_one_byte(self, name):
        path = os.path.join(self.pack, *name.split("/"))
        with open(path, "r+b") as handle:
            first = handle.read(1)
            handle.seek(0)
            handle.write(bytes([first[0] ^ 1]))


class HookPackTest(Case):
    def test_a_fixture_pack_verifies(self):
        result = vendor.verify_hook_pack(self.cfg)
        self.assertTrue(result["ok"], result["problems"])
        self.assertEqual(result["version"], 3)
        self.assertEqual(result["folder"], self.pack)
        self.assertEqual(sorted(result["files"]), sorted(PACK_FILES))
        for name, data in PACK_FILES.items():
            self.assertEqual(result["files"][name], {"sha256": sha(data), "bytes": len(data), "ok": True})
        self.assertEqual(result["commits"], {"shvi": COMMIT_A, "plugin": COMMIT_B})
        self.assertFalse(result["pinned"])

    def test_one_changed_byte_names_the_file(self):
        for name in ("shvi_core.dll", "natives/1794606036.json", "LICENSES/VIrage-MIT.txt", "NOTICE.md"):
            with self.subTest(name=name):
                self.change_one_byte(name)
                result = vendor.verify_hook_pack(self.cfg)
                self.assertFalse(result["ok"])
                self.assertEqual(len(result["problems"]), 1, result["problems"])
                self.assertTrue(result["problems"][0].startswith(name + ": "), result["problems"])
                self.assertIn("sha256 differs", result["problems"][0])
                self.assertFalse(result["files"][name]["ok"])
                self.change_one_byte(name)                                  # back to the original
        self.assertTrue(vendor.verify_hook_pack(self.cfg)["ok"])

    def test_a_changed_size_or_a_missing_file_names_it(self):
        write(os.path.join(self.pack, "plugins", "benchmark_flyover.asi"), b"MZ short")
        os.remove(os.path.join(self.pack, "LICENSES", "ScriptHookVI-GPL-3.0.txt"))
        problems = vendor.verify_hook_pack(self.cfg)["problems"]
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(problems[0].startswith("LICENSES/ScriptHookVI-GPL-3.0.txt: the file is missing"), problems)
        self.assertTrue(problems[1].startswith("plugins/benchmark_flyover.asi: 8 bytes"), problems)

    def test_files_beside_the_listed_ones_do_not_matter(self):
        write(os.path.join(self.pack, "README.txt"), "a note")
        self.assertTrue(vendor.verify_hook_pack(self.cfg)["ok"])

    def test_the_three_staged_files_must_be_listed(self):
        files = {name: data for name, data in PACK_FILES.items() if name != "natives/1794606036.json"}
        make_hook_pack(self.pack, files, pack_manifest(files))
        problems = vendor.verify_hook_pack(self.cfg)["problems"]
        self.assertEqual(problems, ["natives/1794606036.json: hook-pack.json does not list the file a run needs"])

    def test_a_missing_pack_says_where_it_belongs(self):
        self.cfg["hook_pack_dir"] = os.path.join(self.work, "nothing")
        result = vendor.verify_hook_pack(self.cfg)
        self.assertFalse(result["ok"])
        self.assertIn("the hook pack is missing", result["problems"][0])
        self.assertIn("RBENCH_HOOK_PACK", result["problems"][0])

    def test_broken_records_are_refused(self):
        cases = [
            ("not json", "cannot be read"),
            (json.dumps({"schema": "other", "version": 1}), "not a hook-pack record"),
            (json.dumps(pack_manifest(version=0)), "version must be"),
            (json.dumps(pack_manifest(files={})), "lists no files"),
            (listing({"../x.dll": {"sha256": "0" * 64, "bytes": 1}}), "plain relative"),
            (listing({"a\\b.dll": {"sha256": "0" * 64, "bytes": 1}}), "plain relative"),
            (listing({"x.dll": {"sha256": "abc", "bytes": 1}}), "64 hex digits"),
            (listing({"x.dll": {"sha256": "0" * 64, "bytes": -1}}), "64 hex digits"),
            (json.dumps(pack_manifest(plugin={"file": "plugins/other.asi"})), "rbench stages"),
        ]
        for text, expected in cases:
            with self.subTest(expected=expected):
                write(os.path.join(self.pack, "hook-pack.json"), text)
                with self.assertRaises(vendor.HookPackError) as caught:
                    vendor.read_hook_pack_manifest(self.pack)
                self.assertIn(expected, str(caught.exception))
                self.assertFalse(vendor.verify_hook_pack(self.cfg)["ok"])

    def test_the_release_pins_are_compared_when_there(self):
        pinned = {"version": 3, "files": {name: {"sha256": sha(data)} for name, data in PACK_FILES.items()}}
        with mock.patch.object(vendor, "_pinned_hook_pack", return_value=pinned):
            result = vendor.verify_hook_pack(self.cfg)
            self.assertTrue(result["ok"], result["problems"])
            self.assertTrue(result["pinned"])
            # A pack rebuilt with other bytes verifies against its own record, but not against the release.
            files = dict(PACK_FILES, **{"shvi_core.dll": b"MZ another build " * 64})
            make_hook_pack(self.pack, files, pack_manifest(files, version=4))
            problems = vendor.verify_hook_pack(self.cfg)["problems"]
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("version 4", problems[0])
        self.assertTrue(problems[1].startswith("shvi_core.dll: differs from the file this rbench release pinned"))

    def test_pins_from_the_pins_module(self):
        files = {name: sha(data) for name, data in PACK_FILES.items()}
        fake = types.ModuleType("rbench.pins")
        fake.load = lambda: {"hook_pack": {"version": 3, "files": files}}
        broken = types.ModuleType("rbench.pins")
        broken.load = lambda: (_ for _ in ()).throw(ValueError("unreadable pins"))
        for module, expected in ((fake, {"version": 3, "files": files}), (broken, None)):
            with mock.patch.dict(sys.modules, {"rbench.pins": module}), \
                    mock.patch.object(rbench, "pins", module, create=True):
                self.assertEqual(ORIGINAL_PINNED(), expected)

    def test_a_pending_pin_or_one_without_files_is_no_pin(self):
        files = {name: sha(data) for name, data in PACK_FILES.items()}
        entries = ({"version": 1, "files": None, "pending": "waits for the first CI build"},
                   {"version": 1, "files": files, "pending": "waits for the first CI build"},
                   {"version": 1, "files": None},
                   {"version": 1})
        for entry in entries:
            fake = types.ModuleType("rbench.pins")
            fake.load = lambda entry=entry: {"hook_pack": entry}
            with mock.patch.dict(sys.modules, {"rbench.pins": fake}), \
                    mock.patch.object(rbench, "pins", fake, create=True):
                self.assertIsNone(ORIGINAL_PINNED(), entry)
                with mock.patch.object(vendor, "_pinned_hook_pack", ORIGINAL_PINNED):
                    result = vendor.verify_hook_pack(self.cfg)
                self.assertFalse(result["pinned"], entry)
                self.assertTrue(result["ok"], result["problems"])      # version 1 against the pack's 3: no pin

    def test_the_bundled_record_of_a_local_image_is_no_pin(self):
        # build_dist --local writes the pack's own file list with "pinned": false and no "pending" key; a release
        # image writes "pinned": true, which still pins.
        files = {name: {"sha256": sha(data), "bytes": len(data)} for name, data in PACK_FILES.items()}
        local = {"version": 3, "files": files, "toolchain": None, "source_zip": None, "url": None, "sha256": None,
                 "source": None, "pinned": False}
        release = dict(local, pinned=True, sha256="0" * 64)
        for entry, expected in ((local, None), (release, release)):
            fake = types.ModuleType("rbench.pins")
            fake.load = lambda entry=entry: {"hook_pack": entry}
            with mock.patch.dict(sys.modules, {"rbench.pins": fake}), \
                    mock.patch.object(rbench, "pins", fake, create=True):
                self.assertEqual(ORIGINAL_PINNED(), expected)
                with mock.patch.object(vendor, "_pinned_hook_pack", ORIGINAL_PINNED):
                    result = vendor.verify_hook_pack(self.cfg)
            self.assertTrue(result["ok"], result["problems"])
            self.assertEqual(result["pinned"], expected is not None)

    def test_keys_rbench_does_not_read_are_accepted(self):
        manifest = pack_manifest(built_utc="2026-12-01T00:00:00Z", ci={"run": 7, "image": "local"})
        manifest["toolchain"]["core_flags"] = ["/O2", "/GL-", "/Brepro"]
        manifest["shvi"]["deps"]["extra"] = COMMIT_B
        make_hook_pack(self.pack, manifest=manifest)
        result = vendor.verify_hook_pack(self.cfg)
        self.assertTrue(result["ok"], result["problems"])
        self.assertEqual(vendor.read_hook_pack_manifest(self.pack)["toolchain"]["runner_image"],
                         "local build (not windows-2022)")

    def test_where_the_pack_is_looked_for(self):
        app = os.path.dirname(os.path.dirname(os.path.abspath(vendor.__file__)))
        launcher = os.path.join(self.work, "install", "rbench.exe")
        given = os.path.join(self.work, "given")
        self.assertEqual(vendor.hook_pack_dir({"hook_pack_dir": given}, environ={"RBENCH_HOOK_PACK": "x"}), given)
        self.assertEqual(vendor.hook_pack_dir({}, environ={"RBENCH_HOOK_PACK": given, "RBENCH_LAUNCHER": launcher}),
                         given)
        self.assertEqual(vendor.hook_pack_dir({}, environ={"RBENCH_LAUNCHER": launcher}),
                         os.path.join(self.work, "install", "hookpack"))
        self.assertEqual(vendor.hook_pack_dir({}, environ={}), os.path.join(app, "hookpack"))
        # With WP-A's paths module: its install_root and app_root decide.
        paths = types.ModuleType("rbench.paths")
        paths.install_root = lambda environ=None: os.path.join(self.work, "from-paths")
        paths.app_root = lambda: app
        paths.vendor_dir = lambda cfg: os.path.join(self.work, "data-root", "vendor")
        with mock.patch.dict(sys.modules, {"rbench.paths": paths}), \
                mock.patch.object(rbench, "paths", paths, create=True):
            self.assertEqual(vendor.hook_pack_dir({}, environ={}), os.path.join(self.work, "from-paths", "hookpack"))
            self.assertEqual(vendor.vise_dir({"work_dir": self.work}, "0.6.2"),
                             os.path.join(self.work, "data-root", "vendor", "vise", "0.6.2"))
        files = vendor.hook_pack_files(self.cfg)
        self.assertEqual(files, {"hook": os.path.join(self.pack, "shvi_core.dll"),
                                 "natives": os.path.join(self.pack, "natives", "1794606036.json"),
                                 "plugin": os.path.join(self.pack, "plugins", "benchmark_flyover.asi"),
                                 "manifest": os.path.join(self.pack, "hook-pack.json")})


class RunRecordTest(Case):
    def test_run_record_of_a_verified_pack(self):
        record = vendor.run_record(self.cfg)
        self.assertEqual(record, {"hook_pack": 3, "hook_sha256": sha(PACK_FILES["shvi_core.dll"]),
                                  "plugin_sha256": sha(PACK_FILES["plugins/benchmark_flyover.asi"]),
                                  "natives_sha256": sha(PACK_FILES["natives/1794606036.json"]),
                                  "provider": "shvi"})

    def test_run_record_with_vise(self):
        folder = vendor.vise_dir(self.cfg, "0.6.2")
        write(os.path.join(folder, "vise_core.dll"), b"MZ vise core")
        with mock.patch.object(vendor, "vise_pin", return_value=dict(vendor.VISE_PIN)):
            record = vendor.run_record(self.cfg, provider="vise")
        self.assertEqual(record["provider"], "vise")
        self.assertEqual(record["hook_sha256"], sha(b"MZ vise core"))
        self.assertIsNone(record["natives_sha256"])
        self.assertEqual(record["plugin_sha256"], sha(PACK_FILES["plugins/benchmark_flyover.asi"]))

    def test_run_record_refuses_a_broken_pack(self):
        self.change_one_byte("plugins/benchmark_flyover.asi")
        with self.assertRaises(vendor.HookPackError) as caught:
            vendor.run_record(self.cfg)
        self.assertIn("plugins/benchmark_flyover.asi", str(caught.exception))

    def test_the_older_entry_points(self):
        self.assertEqual(vendor.verify_vendor(self.cfg), [])
        result = vendor.setup_vendor(self.cfg, force=True)
        self.assertEqual(result["files"], sorted(PACK_FILES))
        self.assertEqual(result["version"], 3)
        self.change_one_byte("shvi_core.dll")
        self.assertEqual(len(vendor.verify_vendor(self.cfg)), 1)
        with self.assertRaises(vendor.VendorError) as caught:
            vendor.setup_vendor(self.cfg)
        self.assertIn("shvi_core.dll", str(caught.exception))


# ---------------------------------------------------------------- VISE

BUNDLE_TOP = "VISE-Runner-Bundle-0.6.2-windows-x64/"
BUNDLE_FILES = {
    "xinput1_4.dll": b"MZ constructed proxy " * 32,
    "vise_core.dll": b"MZ constructed vise core " * 64,
    "ViceHook.dll": b"MZ constructed bridge",
    "vise.ini": b"[vise]\nenable_overlay = true\n",
    "profiles/1.0.2.1.json": b'{"constructed": "profile"}\n',
    "profiles/natives.1.0.2.1.json": b'{"constructed": "natives"}\n',
    "licenses/VISE.txt": b"constructed VISE licence\n",
    "licenses/vicehook.txt": b"constructed bridge licence\n",
    "licenses/Luau.txt": b"constructed Luau licence\n",
    "plugins/example.lua": b"-- constructed\n",
}


def make_bundle(path, files=None, sums=None):
    files = BUNDLE_FILES if files is None else files
    sums = {name: sha(data) for name, data in files.items()} if sums is None else sums
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(BUNDLE_TOP + name, data)
        archive.writestr(BUNDLE_TOP + "SHA256SUMS.txt",
                         "".join("%s  %s\n" % (value, name) for name, value in sorted(sums.items())))
    with open(path, "rb") as handle:
        return sha(handle.read())


class ViseTest(Case):
    def setUp(self):
        super().setUp()
        self.zip = os.path.join(self.work, "source", "bundle.zip")
        self.calls = []

    def pin(self, zip_sha):
        return mock.patch.object(vendor, "vise_pin", return_value={
            "version": "0.6.2", "url": "https://github.com/example/VISE/releases/download/v0.6.2/bundle.zip",
            "sha256": zip_sha, "bytes": os.path.getsize(self.zip)})

    def download(self, url, dest_dir, **options):
        """Stands in for fetch.download: copies the constructed zip (no network in tests)."""
        self.calls.append((url, options))
        target = os.path.join(dest_dir, "bundle.zip")
        shutil.copyfile(self.zip, target)
        return {"path": target, "sha256": options.get("expected_sha256"), "bytes": os.path.getsize(target)}

    def test_install_from_a_constructed_bundle(self):
        with self.pin(make_bundle(self.zip)):
            status = vendor.install_vise(self.cfg, download=self.download)
            self.assertEqual(vendor.vise_status(self.cfg)["verified"], True)
        self.assertTrue(status["verified"], status["problems"])
        folder = os.path.join(self.work, "vendor", "vise", "0.6.2")
        self.assertEqual(status["dir"], folder)
        kept = sorted(os.path.relpath(os.path.join(base, name), folder).replace("\\", "/")
                      for base, _, names in os.walk(folder) for name in names)
        self.assertEqual(kept, sorted(list(vendor.VISE_KEPT) + ["SHA256SUMS.txt", "vise.ini", "rbench-vise.json"]))
        for name in vendor.VISE_KEPT:
            with open(os.path.join(folder, *name.split("/")), "rb") as handle:
                self.assertEqual(handle.read(), BUNDLE_FILES[name], name)
        with open(os.path.join(folder, "vise.ini"), "r", encoding="utf-8") as handle:
            ini = handle.read()
        self.assertIn("enable_overlay = false", ini)
        self.assertIn("enable_save_blob = false", ini)
        self.assertEqual(len(self.calls), 1)
        url, options = self.calls[0]
        self.assertTrue(url.startswith("https://github.com/"))
        self.assertIn("github.com", options["allowed_hosts"])
        self.assertEqual(os.listdir(os.path.join(self.work, "vendor", "vise")), ["0.6.2"])

    def test_a_file_that_differs_from_the_bundles_sums_is_refused(self):
        sums = {name: sha(data) for name, data in BUNDLE_FILES.items()}
        sums["vise_core.dll"] = sha(b"another core")
        with self.pin(make_bundle(self.zip, sums=sums)):
            with self.assertRaises(vendor.VendorError) as caught:
                vendor.install_vise(self.cfg, download=self.download)
            self.assertFalse(vendor.vise_status(self.cfg)["installed"])
        self.assertIn("vise_core.dll", str(caught.exception))
        self.assertEqual(os.listdir(os.path.join(self.work, "vendor", "vise")), [])

    def test_a_download_that_differs_from_the_pin_is_refused(self):
        make_bundle(self.zip)
        with self.pin("0" * 64):
            with self.assertRaises(vendor.VendorError):
                vendor.install_vise(self.cfg, download=self.download)
        self.assertEqual(os.listdir(os.path.join(self.work, "vendor", "vise")), [])
        with mock.patch.object(vendor, "vise_pin", return_value={"version": "0.6.2", "url": "x", "sha256": ""}):
            with self.assertRaises(vendor.VendorError):
                vendor.install_vise(self.cfg, download=self.download)
        self.assertEqual(len(self.calls), 1)

    def test_status_finds_a_changed_file_and_a_reinstall_repairs_it(self):
        with self.pin(make_bundle(self.zip)):
            self.assertFalse(vendor.vise_status(self.cfg)["installed"])
            vendor.install_vise(self.cfg, download=self.download)
            folder = vendor.vise_dir(self.cfg)
            write(os.path.join(folder, "vise.ini"), "[vise]\nenable_overlay = true\n")
            status = vendor.vise_status(self.cfg)
            self.assertFalse(status["verified"])
            self.assertEqual(status["problems"], ["VISE's vise.ini differs from the bundle's SHA256SUMS.txt"])
            self.assertTrue(vendor.install_vise(self.cfg, download=self.download)["verified"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.work, "vendor", "vise"))), ["0.6.2"])

    def test_status_without_an_install_says_so(self):
        with self.pin(make_bundle(self.zip)):
            status = vendor.vise_status(self.cfg)
        self.assertEqual((status["installed"], status["verified"], status["version"]), (False, False, "0.6.2"))
        self.assertEqual(status["dir"], os.path.join(self.work, "vendor", "vise", "0.6.2"))
        self.assertIn("VISE 0.6.2 is not installed", status["problems"][0])

    def test_the_packaging_pins_have_the_last_word(self):
        pinned = {"version": "0.6.3", "url": "https://github.com/example/VISE/b.zip", "sha256": "1" * 64}
        fake = types.ModuleType("rbench.pins")
        fake.load = lambda: {"vise": pinned}
        with mock.patch.dict(sys.modules, {"rbench.pins": fake}), mock.patch.object(rbench, "pins", fake, create=True):
            pin = vendor.vise_pin()
        self.assertEqual(pin, dict(vendor.VISE_PIN, **pinned))
        fake.load = lambda: {"vise": {"version": "0.6.3", "url": None, "sha256": None}}
        with mock.patch.dict(sys.modules, {"rbench.pins": fake}), mock.patch.object(rbench, "pins", fake, create=True):
            self.assertEqual(vendor.vise_pin(), vendor.VISE_PIN)

    def test_the_pin(self):
        pin = vendor.VISE_PIN
        self.assertEqual(pin["version"], "0.6.2")
        self.assertTrue(pin["url"].startswith("https://github.com/letilav0/VISE/releases/download/v0.6.2/"))
        self.assertRegex(pin["sha256"], "^[0-9a-f]{64}$")
        self.assertGreater(pin["bytes"], 0)
        self.assertEqual(vendor._parse_sums("%s  a/b.txt\n%s *c.dll\n\nnoise\n" % ("A" * 64, "b" * 64)),
                         {"a/b.txt": "a" * 64, "c.dll": "b" * 64})
        self.assertEqual(vendor._bundle_prefix([BUNDLE_TOP + "x", BUNDLE_TOP + "y/z"]), BUNDLE_TOP)
        self.assertEqual(vendor._bundle_prefix(["x", "y/z"]), "")


class WithoutKelvaroqTest(unittest.TestCase):
    def test_nothing_of_kelvaroq_is_left(self):
        for name in ("kelvaroq_version", "install_record", "load_manifest", "kelvaroq_vendor_dir", "install_dir",
                     "find_profile_container", "SAVE_HASH_METHOD"):
            self.assertFalse(hasattr(vendor, name), name)
        with open(vendor.__file__, "r", encoding="utf-8") as handle:
            source = handle.read()
        self.assertNotIn('"kelvaroq"', source)
        self.assertNotIn("vendor\\\\kelvaroq", source)

    def test_this_file_imports_on_a_pc_without_kelvaroq(self):
        empty = tempfile.mkdtemp(prefix="rb-nokv-")
        self.addCleanup(shutil.rmtree, empty, True)
        env = {key: value for key, value in os.environ.items() if not key.startswith("RBENCH_")}
        env.update({"LOCALAPPDATA": empty, "APPDATA": empty, "USERPROFILE": empty})
        code = "import sys; sys.path.insert(0, sys.argv[1]); import test_vendor; print('imported')"
        done = subprocess.run([sys.executable, "-I", "-c", code, HERE], env=env, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("imported", done.stdout)


@unittest.skipUnless(os.path.isfile(os.path.join(vendor.hook_pack_dir({}, environ={}), "hook-pack.json")),
                     "no hook pack beside this checkout (hookpack\\hook-pack.json; it comes with the installer)")
class RealHookPackTest(unittest.TestCase):
    def test_the_hook_pack_beside_rbench(self):
        result = vendor.verify_hook_pack({})
        self.assertTrue(result["ok"], result["problems"])


if __name__ == "__main__":
    unittest.main()
