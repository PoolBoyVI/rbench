# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""tools/build_dist.py (the install image from pinned, verified inputs), installer/rbench.iss (structure; Inno Setup
itself runs only in the release workflow) and the two workflows (actions pinned by commit, read-only token except
the release job). Every input is constructed in a temporary folder: an "embeddable zip", a WebView2 loader and
licence, PresentMon, a hook pack, launchers and a proxy that are just bytes. Authenticode checks are replaced by a
stand-in in the build tests and exercised on a copy of this Python's python.exe (skipped when it is unsigned). The
installer's icacls commands run on a temporary folder only, and only in an elevated test process; so does the
check that a standard-rights process cannot change the protected program folder."""
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, HERE)

from rbench import __version__, broker, elevate, fetch, pins, presentmon, updates, virage, winutil  # noqa: E402
import build_dist  # noqa: E402
import core_support  # noqa: E402

ISS = os.path.join(ROOT, "installer", "rbench.iss")
CI = os.path.join(ROOT, ".github", "workflows", "ci.yml")
RELEASE = os.path.join(ROOT, ".github", "workflows", "release.yml")
PROJECT = "https://github.com/example/rbench"
TAG = "python314"
LOADER = "runtimes/win-x64/native/WebView2Loader.dll"
NOTICE_TEXT = ("rbench NOTICE (constructed): VIrage route data; Python; the WebView2 loader and the WebView2 Evergreen "
               "bootstrapper; PresentMon; the hook pack with ScriptHook VI, MinHook, Dear ImGui, Zydis, Zycore.\n")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def zip_bytes(members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def stdlib_zip():
    return zip_bytes({"os.pyc": b"os", "json/__init__.pyc": b"json", "test/test_os.pyc": b"t",
                      "tkinter/__init__.pyc": b"tk", "idlelib/run.pyc": b"idle", "ensurepip/__init__.pyc": b"pip",
                      "turtle.pyc": b"turtle", "encodings/utf_8.pyc": b"enc"})


def embeddable_zip():
    return zip_bytes({TAG + ".dll": b"constructed python dll", "python3.dll": b"stable abi", "python.exe": b"MZ py",
                      "pythonw.exe": b"MZ pyw", "vcruntime140.dll": b"crt", "vcruntime140_1.dll": b"crt1",
                      "LICENSE.txt": b"constructed PSF licence text", "_socket.pyd": b"sock", "_ssl.pyd": b"ssl",
                      "libssl-3.dll": b"ssl dll", "_tkinter.pyd": b"tk", "_testcapi.pyd": b"test",
                      TAG + "._pth": b"%s.zip\r\n.\r\n" % TAG.encode(), TAG + ".zip": stdlib_zip()})


def hook_pack_zip(extra=None, change=None):
    files = {"shvi_core.dll": b"constructed core", "natives/1794606036.json": b"{}",
             "plugins/benchmark_flyover.asi": b"constructed plugin", "LICENSES/GPL-3.0-or-later.txt": b"gpl text",
             "LICENSES/MinHook-BSD-2-Clause.txt": b"bsd text", "NOTICE.md": b"hook pack notice"}
    listed = {name: {"sha256": sha(data), "bytes": len(data)} for name, data in files.items()}
    members = dict(files)
    if change:
        members[change] = members[change] + b"!"
    members.update(extra or {})
    members["hook-pack.json"] = json.dumps({"schema": "rbench-hookpack-1", "version": 1, "files": listed,
                                            "toolchain": {"cl_version": "constructed"},
                                            "source_zip": {"name": "hook-pack-1-source.zip"}}).encode()
    return zip_bytes(members), listed


class Inputs:
    """The constructed inputs of one release build: pins, fetched folder, launchers, proxy, notice, terms."""

    def __init__(self, folder, launcher_tag=TAG, terms=b"constructed WebView2 distribution terms\n",
                 notice=NOTICE_TEXT, source=PROJECT, licence=b"constructed WebView2 SDK licence"):
        self.folder = folder
        fetched = os.path.join(folder, "fetched")
        files = {
            "python_embed": ("python-3.14.10-embed-amd64.zip", embeddable_zip()),
            "webview2_nuget": ("microsoft.web.webview2.1.0.0.nupkg", b"constructed package"),
            "webview2_bootstrapper": ("MicrosoftEdgeWebview2Setup.exe", b"MZ constructed bootstrapper"),
            "presentmon": ("PresentMon-2.6.1-x64.exe", b"MZ constructed presentmon"),
        }
        hook, listed = hook_pack_zip()
        files["hook_pack"] = ("hook-pack-1.zip", hook)
        self.presentmon_sha = sha(files["presentmon"][1])
        entries = {}
        data = {"schema": pins.PINS_SCHEMA}
        for name, (file_name, body) in files.items():
            write(os.path.join(fetched, file_name), body)
            entries[name] = {"file": file_name, "path": os.path.join(fetched, file_name), "sha256": sha(body),
                             "bytes": len(body)}
            data[name] = {"version": "1", "url": "https://github.com/o/r/releases/download/v1/" + file_name,
                          "hosts": ["github.com"], "file": file_name, "sha256": sha(body), "bytes": len(body)}
        data["python_embed"]["version"] = "3.14.10"
        data["hook_pack"].update(version=1, files=listed)
        loader = b"MZ constructed loader"
        self.loader_path = write(os.path.join(fetched, "webview2_nuget", "WebView2Loader.dll"), loader)
        self.licence_path = write(os.path.join(fetched, "webview2_nuget", "LICENSE-LICENSE.txt"), licence)
        data["webview2_nuget"]["files"] = {LOADER: {"sha256": sha(loader), "bytes": len(loader),
                                                    "signer": "Microsoft Corporation"}}
        entries["webview2_nuget"]["inner"] = {LOADER: {"path": self.loader_path}}
        entries["webview2_nuget"]["licence_path"] = self.licence_path
        source_zip = write(os.path.join(fetched, "hook-pack-1-source.zip"), b"constructed source")
        entries["hook_pack"]["source_zip"] = {"path": source_zip}
        data["presentmon"]["signer"] = "Intel Corporation"
        data["webview2_bootstrapper"]["signer"] = "Microsoft Corporation"
        data["inno_setup"] = {"version": "6.7.1", "sha256": None, "pending": "constructed"}
        data["vise"] = {"version": "0", "url": "https://github.com/o/v/releases/download/v0/v.zip",
                        "hosts": ["github.com"], "sha256": "e" * 64, "bytes": 1}
        # Downloaded by the installed app on request, never bundled: the entry reaches bundled.json as pinned.
        data["virage"] = {"version": "9.9.9", "url": "https://github.com/o/f/releases/download/v9.9.9/f.zip",
                          "hosts": ["github.com"], "sha256": "d" * 64, "bytes": 2, "commit": "c" * 40,
                          "top_folder": "f", "about": "constructed, left out of bundled.json",
                          "files": {name: {"sha256": "b" * 64, "bytes": 1} for name in virage.KEPT}}
        data["signing"] = {"publisher": None}
        data["source"] = {"url": source}
        self.data = data
        self.pins = write(os.path.join(folder, "pins.json"), json.dumps(data))
        write(os.path.join(fetched, "fetched.json"), json.dumps({"schema": "rbench-fetched-1", "entries": entries}))
        self.fetched = fetched
        self.launchers = os.path.join(folder, "launchers")
        for name in build_dist.LAUNCHERS:
            write(os.path.join(self.launchers, name), b"MZ launcher delay-loads " + launcher_tag.encode() + b".dll")
        self.proxy = write(os.path.join(folder, "proxy", "xinput1_4.dll"), b"MZ constructed proxy")
        self.notice = write(os.path.join(folder, "NOTICE.md"), notice)
        self.terms = write(os.path.join(folder, "terms.txt"), terms)
        self.out = os.path.join(folder, "dist", "rbench")

    def argv(self, *extra):
        return ["--out", self.out, "--pins", self.pins, "--fetched", self.fetched, "--launchers", self.launchers,
                "--proxy", self.proxy, "--notice", self.notice, "--bootstrapper-terms", self.terms] + list(extra)

    def options(self, *extra):
        return build_dist.make_parser().parse_args(self.argv(*extra))


def no_authenticode(path, want, what):
    """Stand-in for build_dist.check_signer: the constructed programs carry no signature."""
    return want


class _Build(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="rbench-dist-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def build(self, inputs, *extra, warn=None):
        with mock.patch.object(build_dist, "check_signer", no_authenticode), \
                mock.patch.object(presentmon, "PINNED_SHA256", inputs.presentmon_sha.upper()):
            return build_dist.build(inputs.options(*extra), warn=warn)


class ReleaseBuild(_Build):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.mkdtemp(prefix="rbench-dist-")
        cls.inputs = Inputs(cls.shared)
        with mock.patch.object(build_dist, "check_signer", no_authenticode), \
                mock.patch.object(presentmon, "PINNED_SHA256", cls.inputs.presentmon_sha.upper()):
            cls.report = build_dist.build(cls.inputs.options())
        cls.out = cls.inputs.out

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.shared, True)

    def test_layout(self):
        top = sorted(os.listdir(self.out))
        self.assertEqual(top, sorted(["rbench.exe", "rbench-cli.exe", "rbench-capture.exe", "WebView2Loader.dll",
                                      "runtime", "app", "hookpack", "proxy", "tools", "LICENSE", "NOTICE.md",
                                      "LICENSES", "SOURCE.txt", "install-manifest.json"]))
        for relative in ("proxy/xinput1_4.dll", "tools/PresentMon-2.6.1-x64.exe", "hookpack/shvi_core.dll",
                         "hookpack/hook-pack.json", "app/rbench/__init__.py", "app/rbench/web/index.html",
                         "app/rbench/runtimes.json", "app/routes/virage-reference.route.json", "app/presets/a.json",
                         "app/bundled.json"):
            self.assertTrue(os.path.isfile(os.path.join(self.out, *relative.split("/"))), relative)
        self.assertFalse(any("__pycache__" in name for name in build_dist.relative_files(self.out)))
        self.assertFalse(os.path.exists(os.path.join(self.out, "app", "tests")))

    def test_runtime_is_trimmed_and_has_our_pth(self):
        runtime = os.path.join(self.out, "runtime")
        names = sorted(os.listdir(runtime))
        for wanted in (TAG + ".dll", TAG + ".zip", TAG + "._pth", "python.exe", "python3.dll", "vcruntime140.dll",
                       "_socket.pyd", "libssl-3.dll", "LICENSE.txt"):
            self.assertIn(wanted, names)
        for unwanted in ("_tkinter.pyd", "_testcapi.pyd"):
            self.assertNotIn(unwanted, names)
        with zipfile.ZipFile(os.path.join(runtime, TAG + ".zip")) as archive:
            members = archive.namelist()
        self.assertEqual(sorted(members), ["encodings/utf_8.pyc", "json/__init__.pyc", "os.pyc"])
        self.assertEqual(read(os.path.join(runtime, TAG + "._pth")).splitlines(), [TAG + ".zip", ".", "..\\app"])

    def test_bootstrapper_goes_to_the_setup_folder_only(self):
        setup = self.report["setup_out"]
        self.assertTrue(os.path.isfile(os.path.join(setup, build_dist.BOOTSTRAPPER_NAME)))
        self.assertNotIn(build_dist.BOOTSTRAPPER_NAME, build_dist.relative_files(self.out))
        info = json.loads(read(os.path.join(setup, "build-info.json")))
        self.assertTrue(info["release"])
        self.assertTrue(info["bootstrapper"])
        self.assertEqual(info["python_tag"], TAG)
        self.assertTrue(info["hook_pack_source_zip"].endswith("hook-pack-1-source.zip"))
        self.assertIn("webview2_bootstrapper", info["parts"])

    def test_bundled_json(self):
        bundled = pins.read(os.path.join(self.out, "app", "bundled.json"))
        self.assertEqual(bundled["schema"], pins.BUNDLED_SCHEMA)
        self.assertTrue(bundled["release"])
        self.assertEqual(bundled["stand_ins"], [])
        self.assertEqual(bundled["version"], __version__)
        # First real install: About showed "Version 0.2.0" and nothing to tell two builds of it apart.
        self.assertEqual(bundled.get("commit"), build_dist.source_commit())
        with mock.patch.dict(os.environ, {"GITHUB_SHA": "ab" * 20}):
            self.assertEqual(build_dist.source_commit(), "ab" * 20)
        self.assertEqual(bundled["python_embed"]["version"], "3.14.10")
        self.assertEqual(bundled["presentmon"]["sha256"], self.inputs.presentmon_sha)
        self.assertEqual(set(bundled["hook_pack"]["files"]), set(self.inputs.data["hook_pack"]["files"]))
        self.assertTrue(bundled["hook_pack"]["pinned"])
        self.assertEqual(bundled["source"]["url"], PROJECT)
        self.assertEqual(bundled["vise"], self.inputs.data["vise"])
        # The installed app reads its VIrage pin from here: every key it checks a download against is carried over.
        pinned = {key: value for key, value in self.inputs.data["virage"].items() if key != "about"}
        self.assertEqual(bundled["virage"], pinned)
        self.assertEqual(virage.pin(bundled)["files"], pinned["files"])
        self.assertEqual(build_dist.relative_files(os.path.join(self.out, "app", "rbench")).count("virage.py"), 1)
        self.assertIn("WebView2Loader.dll", bundled["webview2_nuget"]["files"])
        self.assertEqual(pins.source_url(bundled), PROJECT)          # the update check and About read it

    def test_install_manifest_covers_every_file(self):
        manifest = json.loads(read(os.path.join(self.out, "install-manifest.json")))
        self.assertEqual(manifest["schema"], build_dist.INSTALL_SCHEMA)
        listed = set(manifest["files"])
        present = set(build_dist.relative_files(self.out)) - {"install-manifest.json"}
        self.assertEqual(listed, present)
        for relative in ("rbench.exe", "LICENSES/README.txt", "app/bundled.json"):
            self.assertEqual(manifest["files"][relative]["sha256"],
                             fetch.sha256_file(os.path.join(self.out, *relative.split("/"))))
        self.assertEqual(build_dist.verify_install(self.out), [])

    def test_licences_of_every_part(self):
        licences = os.path.join(self.out, "LICENSES")
        names = set(build_dist.relative_files(licences))
        for wanted in ("README.txt", "VIrage-MIT.txt", "CPython-LICENSE.txt", "WebView2-SDK-LICENSE.txt",
                       "PresentMon-MIT.txt", "hook-pack/GPL-3.0-or-later.txt", "hook-pack/NOTICE.md",
                       "WebView2-distribution.txt"):
            self.assertIn(wanted, names)
        readme = read(os.path.join(licences, "README.txt"))
        for part in build_dist.PARTS + (build_dist.BOOTSTRAPPER_PART,):
            self.assertIn(part["name"], readme)
        self.assertIn("CPython (embeddable runtime) 3.14.10", readme)
        source = read(os.path.join(self.out, "SOURCE.txt"))
        self.assertIn(PROJECT + "/releases/tag/v" + __version__, source)
        self.assertIn("hook-pack-1-source.zip", source)

    def test_every_file_belongs_to_a_part(self):
        for relative in build_dist.relative_files(self.out):
            self.assertIsNotNone(build_dist.part_of(relative), relative)


class Refusals(_Build):
    def test_pending_pins_refuse_a_release(self):
        inputs = Inputs(self.folder)
        argv = inputs.argv()
        argv[argv.index("--pins") + 1] = os.path.join(ROOT, "packaging", "pins.json")
        repo = pins.read(os.path.join(ROOT, "packaging", "pins.json"))
        if not any(pins.is_pending(repo[name]) for name in pins.FETCHED):
            self.skipTest("no fetched pin is pending any more")
        with self.assertRaises(pins.PinPending):
            build_dist.build(build_dist.make_parser().parse_args(argv))
        self.assertFalse(os.path.exists(inputs.out))

    def test_a_release_names_the_project(self):
        with self.assertRaises(build_dist.BuildError) as caught:
            self.build(Inputs(self.folder, source=None))
        self.assertIn("source.url", str(caught.exception))
        self.assertIn("--unpublished", str(caught.exception))

    def test_a_test_image_of_a_project_that_is_not_published(self):
        # Live test: a tester could not assemble the image at all while the project had no page yet.
        inputs = Inputs(self.folder, source=None)
        report = self.build(inputs, "--unpublished")
        out = report["out"] if "out" in report else inputs.out
        bundled = pins.read(os.path.join(out, "app", "bundled.json"))
        self.assertFalse(bundled["release"])
        self.assertTrue(any("not published" in item for item in bundled["stand_ins"]), bundled["stand_ins"])
        self.assertIsNone(pins.source_url(bundled))
        text = read(os.path.join(out, "SOURCE.txt"))
        self.assertIn("a test image of a project that is not published yet", text)
        self.assertNotIn("https://github.com/", text)
        # The inputs are a release's all the same: the embeddable runtime, the pinned loader, the hook pack.
        self.assertTrue(os.path.isfile(os.path.join(out, "runtime", "python.exe")))
        self.assertTrue(os.path.isfile(os.path.join(out, build_dist.LOADER_NAME)))
        self.assertEqual(build_dist.verify_install(out), [])

    def test_a_part_without_its_licence_fails(self):
        inputs = Inputs(self.folder)
        os.remove(inputs.licence_path)
        with self.assertRaises(build_dist.BuildError) as caught:
            self.build(inputs)
        self.assertIn("WebView2 loader", str(caught.exception))
        self.assertIn("no licence text", str(caught.exception))

    def test_the_bootstrapper_needs_its_terms(self):
        inputs = Inputs(self.folder, terms=b"PENDING: not recorded yet\n")
        with self.assertRaises(build_dist.BuildError) as caught:
            self.build(inputs)
        self.assertIn("bootstrapper", str(caught.exception))
        self.assertIn("PENDING", str(caught.exception))

    def test_a_release_needs_notice_entries(self):
        inputs = Inputs(self.folder, notice="rbench, nothing else named\n")
        with self.assertRaises(build_dist.BuildError) as caught:
            self.build(inputs)
        self.assertIn("NOTICE.md does not name", str(caught.exception))

    def test_launchers_for_another_python_are_refused(self):
        with self.assertRaises(build_dist.BuildError) as caught:
            self.build(Inputs(self.folder, launcher_tag="python312"))
        self.assertIn("python314.dll", str(caught.exception))

    def test_presentmon_pin_must_be_the_brokers(self):
        inputs = Inputs(self.folder)
        with mock.patch.object(build_dist, "check_signer", no_authenticode):
            with self.assertRaises(build_dist.BuildError) as caught:
                build_dist.build(inputs.options())
        self.assertIn("rbench/presentmon.py", str(caught.exception))

    def test_a_changed_input_is_refused(self):
        inputs = Inputs(self.folder)
        with open(inputs.proxy, "ab"):
            pass
        write(inputs.loader_path, b"MZ another loader")
        with self.assertRaises(build_dist.BuildError) as caught:
            self.build(inputs)
        self.assertIn("WebView2Loader.dll", str(caught.exception))

    def test_unknown_files_have_no_licence_entry(self):
        folder = os.path.join(self.folder, "image")
        write(os.path.join(folder, "rbench.exe"), b"MZ")
        write(os.path.join(folder, "stray", "thing.dll"), b"MZ")
        with self.assertRaises(build_dist.BuildError) as caught:
            build_dist.write_licences(folder, {}, NOTICE_TEXT, {}, True, lambda text: None)
        self.assertIn("stray/thing.dll", str(caught.exception))

    def test_a_local_build_only_warns_about_notice(self):
        folder = os.path.join(self.folder, "image")
        write(os.path.join(folder, "WebView2Loader.dll"), b"MZ")
        licence = write(os.path.join(self.folder, "licence.txt"), b"text")
        warnings = []
        build_dist.write_licences(folder, {"webview2_licence": licence}, "nothing", {}, False, warnings.append)
        self.assertTrue(any("WebView2" in text for text in warnings), warnings)
        with self.assertRaises(build_dist.BuildError):
            build_dist.write_licences(folder, {"webview2_licence": licence}, "nothing", {}, True, warnings.append)

    def test_an_out_folder_build_dist_did_not_make_is_kept(self):
        out = os.path.join(self.folder, "mine")
        write(os.path.join(out, "precious.txt"), b"keep me")
        with self.assertRaises(build_dist.BuildError):
            build_dist.prepare_out(out)
        self.assertTrue(os.path.isfile(os.path.join(out, "precious.txt")))
        ours = os.path.join(self.folder, "ours")
        write(os.path.join(ours, "install-manifest.json"), json.dumps({"schema": build_dist.INSTALL_SCHEMA}))
        write(os.path.join(ours, "old.txt"), b"old")
        build_dist.prepare_out(ours)
        self.assertEqual(os.listdir(ours), [])

    def test_hook_pack_with_an_unlisted_or_changed_file(self):
        for extra, change, word in (({"plugins/extra.asi": b"x"}, None, "does not list"),
                                    (None, "shvi_core.dll", "shvi_core.dll")):
            package, listed = hook_pack_zip(extra=extra, change=change)
            path = write(os.path.join(self.folder, "pack.zip"), package)
            target = os.path.join(self.folder, "hookpack-%s" % word.replace(" ", "-"))
            with self.assertRaises(build_dist.BuildError) as caught:
                build_dist.install_hook_pack(path, target, {"version": 1, "files": listed})
            self.assertIn(word, str(caught.exception))

    def test_hook_pack_differing_from_its_pin(self):
        package, listed = hook_pack_zip()
        path = write(os.path.join(self.folder, "pack.zip"), package)
        pin = {"version": 1, "files": dict(listed, **{"shvi_core.dll": {"sha256": "f" * 64, "bytes": 3}})}
        with self.assertRaises(build_dist.BuildError) as caught:
            build_dist.install_hook_pack(path, os.path.join(self.folder, "hp"), pin)
        self.assertIn("differ from the pinned", str(caught.exception))
        with self.assertRaises(build_dist.BuildError):
            build_dist.install_hook_pack(path, os.path.join(self.folder, "hp2"), {"version": 2})

    def test_python_home_of_another_version_is_refused(self):
        home = os.path.join(self.folder, "home")
        other = "python3%d.dll" % (sys.version_info[1] - 1)
        write(os.path.join(home, other), b"x")
        with self.assertRaises(build_dist.BuildError) as caught:
            build_dist.runtime_from_home(home, os.path.join(self.folder, "runtime"))
        self.assertIn("run build_dist with that Python", str(caught.exception))


class Verify(_Build):
    def test_changes_are_named(self):
        inputs = Inputs(self.folder)
        self.build(inputs)
        out = inputs.out
        self.assertEqual(build_dist.verify_install(out), [])
        write(os.path.join(out, "unins000.exe"), b"MZ the uninstaller Inno adds")
        write(os.path.join(out, "unins000.dat"), b"data")
        self.assertEqual(build_dist.verify_install(out), [])
        write(os.path.join(out, "app", "rbench", "__pycache__", "x.pyc"), b"x")
        write(os.path.join(out, "proxy", "xinput1_4.dll"), b"MZ changed")
        os.remove(os.path.join(out, "tools", "PresentMon-2.6.1-x64.exe"))
        problems = build_dist.verify_install(out)
        self.assertIn("not in the image: app/rbench/__pycache__/x.pyc", problems)
        self.assertIn("changed: proxy/xinput1_4.dll", problems)
        self.assertIn("missing: tools/PresentMon-2.6.1-x64.exe", problems)
        self.assertEqual(build_dist.verify_install(self.folder), [
            "install-manifest.json cannot be read: [Errno 2] No such file or directory: %r"
            % os.path.join(self.folder, "install-manifest.json")])


class ReleaseFiles(_Build):
    def test_manifest_and_sums(self):
        folder = os.path.join(self.folder, "release")
        setup = write(os.path.join(folder, "rbench-%s-setup.exe" % __version__), b"constructed setup")
        write(os.path.join(folder, "rbench-%s-source.zip" % __version__), b"constructed source")
        data = Inputs(os.path.join(self.folder, "inputs")).data
        manifest = build_dist.release_files(folder, setup, data)
        self.assertEqual(manifest, json.loads(read(os.path.join(folder, updates.MANIFEST_NAME))))
        self.assertEqual(manifest["sha256"], sha(b"constructed setup"))
        self.assertEqual(manifest["notes_url"], PROJECT + "/releases/tag/v" + __version__)
        lines = read(os.path.join(folder, "SHA256SUMS.txt")).splitlines()
        names = [line.split("  ", 1)[1] for line in lines]
        self.assertEqual(names, sorted(["rbench-%s-setup.exe" % __version__, "rbench-%s-source.zip" % __version__,
                                        updates.MANIFEST_NAME]))
        for line in lines:
            digest, name = line.split("  ", 1)
            self.assertEqual(digest, fetch.sha256_file(os.path.join(folder, name)))
        with self.assertRaises(build_dist.BuildError):
            build_dist.release_files(folder, setup, dict(data, source={"url": None}))

    def test_release_preconditions(self):
        data = Inputs(self.folder).data
        self.assertEqual(build_dist.check_release(PROJECT, data, (3, 14, 0)), [])
        problems = build_dist.check_release("https://github.com/other/rbench", data, (3, 12, 10))
        self.assertEqual(len(problems), 2, problems)

    def test_signed_checks(self):
        data = Inputs(self.folder).data
        self.assertIn("unsigned", " ".join(build_dist.check_signed(sys.executable, data)))
        python = os.path.join(sys.base_prefix, "python.exe")
        found = fetch.signer_of(python)
        if found["status"] != "valid":
            self.skipTest("this Python's python.exe carries no Authenticode signature")
        signed = dict(data, signing={"publisher": found["signer"]})
        self.assertEqual(build_dist.check_signed(python, signed), [])
        self.assertTrue(build_dist.check_signed(python, dict(data, signing={"publisher": "Someone Else"})))
        self.assertEqual(build_dist.check_signer(python, found["signer"], "python"), found["signer"])
        with self.assertRaises(build_dist.BuildError):
            build_dist.check_signer(python, "Someone Else", "python")

    def test_inno_setup_is_checked_against_its_pin(self):
        iscc = write(os.path.join(self.folder, "ISCC.exe"), b"MZ constructed compiler")
        data = Inputs(os.path.join(self.folder, "inputs")).data
        said = []
        # pending: refused, and the hash to record is printed first
        problems = build_dist.check_inno(iscc, data, said.append)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("inno_setup is pending", problems[0])
        self.assertEqual(said, ["inno_setup: %s: sha256 %s, %d bytes" % (iscc, sha(b"MZ constructed compiler"),
                                                                         len(b"MZ constructed compiler"))])
        pinned = dict(data, inno_setup={"version": "6.7.1", "sha256": sha(b"MZ constructed compiler").upper()})
        self.assertEqual(build_dist.check_inno(iscc, pinned, said.append), [])
        other = dict(data, inno_setup={"version": "6.7.1", "sha256": sha(b"another compiler")})
        self.assertIn(sha(b"another compiler"), build_dist.check_inno(iscc, other, said.append)[0])
        no_hash = dict(data, inno_setup={"version": "6.7.1", "sha256": None})
        self.assertIn("sha256 is not recorded", build_dist.check_inno(iscc, no_hash, said.append)[0])
        self.assertIn("does not exist", build_dist.check_inno(iscc + ".missing", pinned, said.append)[0])
        # the command line the release workflow uses
        pins_file = write(os.path.join(self.folder, "pins.json"), json.dumps(pinned))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(build_dist.main(["--check-inno", iscc, "--pins", pins_file]), 0)
            write(pins_file, json.dumps(data))
            self.assertEqual(build_dist.main(["--check-inno", iscc, "--pins", pins_file]), 1)
        self.assertIn(sha(b"MZ constructed compiler"), out.getvalue())
        self.assertIn("pending", err.getvalue())

    def test_the_repository_refuses_a_release_while_inno_setup_is_pending(self):
        data = pins.read(os.path.join(ROOT, "packaging", "pins.json"))
        iscc = write(os.path.join(self.folder, "ISCC.exe"), b"MZ constructed compiler")
        if pins.is_pending(data["inno_setup"]):
            self.assertTrue(build_dist.check_inno(iscc, data, lambda text: None))

    def test_print_and_usage(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(build_dist.main(["--print", "inno_setup"]), 0)
            self.assertEqual(build_dist.main(["--bogus"]), 2)
            self.assertEqual(build_dist.main([]), 1)
        self.assertEqual(out.getvalue().split()[0], pins.read(os.path.join(ROOT, "packaging", "pins.json"))
                         ["inno_setup"]["version"])
        self.assertIn("--out is required", err.getvalue())


class Stdlib(unittest.TestCase):
    def test_skipped_members(self):
        for name in ("test/x.pyc", "tkinter/__init__.pyc", "idlelib/a.pyc", "ensurepip/x.pyc", "turtle.pyc",
                     "venv/__init__.pyc", "json/__pycache__/x.pyc"):
            self.assertTrue(build_dist._stdlib_member_skipped(name), name)
        for name in ("os.pyc", "json/__init__.pyc", "unittest/main.pyc", "encodings/cp1252.pyc"):
            self.assertFalse(build_dist._stdlib_member_skipped(name), name)

    def test_runtime_files(self):
        for name in ("_socket.pyd", "libcrypto-3.dll", "sqlite3.dll"):
            self.assertTrue(build_dist._runtime_file_wanted(name), name)
        for name in ("_tkinter.pyd", "tcl86t.dll", "_testcapi.pyd", "xxlimited.pyd", "py.exe", "readme.txt"):
            self.assertFalse(build_dist._runtime_file_wanted(name), name)


# ---------------------------------------------------------------- installer/rbench.iss

def iss_sections():
    sections, current = {}, None
    for line in read(ISS).splitlines():
        match = re.match(r"^\[(\w+)\]\s*$", line)
        if match:
            current = match.group(1)
            sections.setdefault(current, [])
        elif current:
            sections[current].append(line)
    return sections


def pascal_without_strings_and_comments(code):
    """Pascal source with every 'string' replaced by '' and every { } or // comment by a space (read in order, as
    the compiler reads it: an apostrophe inside a comment starts no string)."""
    out, index = [], 0
    while index < len(code):
        char = code[index]
        if char == "'":
            end = index + 1
            while end < len(code):
                if code[end] == "'" and code[end + 1:end + 2] == "'":
                    end += 2
                elif code[end] == "'":
                    break
                else:
                    end += 1
            out.append("''")
            index = end + 1
        elif char == "{":
            end = code.find("}", index)
            out.append(" ")
            index = len(code) if end < 0 else end + 1
        elif code.startswith("//", index):
            end = code.find("\n", index)
            index = len(code) if end < 0 else end
        else:
            out.append(char)
            index += 1
    return "".join(out)


def pascal_constant(code, name):
    match = re.search(r"^\s*%s\s*=\s*'((?:[^']|'')*)';" % name, code, re.M)
    return match.group(1).replace("''", "'") if match else None


class InstallerScript(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(ISS)
        cls.sections = iss_sections()
        cls.code = "\n".join(cls.sections["Code"])
        cls.setup = {}
        for line in cls.sections["Setup"]:
            match = re.match(r"^(\w+)=(.*)$", line)
            if match:
                cls.setup[match.group(1)] = match.group(2)

    def test_header_and_sections(self):
        self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", "\n".join(self.text.splitlines()[:3]))
        for section in ("Setup", "Languages", "Tasks", "InstallDelete", "Dirs", "Files", "Icons", "Run",
                        "UninstallDelete", "Code"):
            self.assertIn(section, self.sections)

    def test_setup_directives(self):
        want = {"PrivilegesRequired": "admin", "DefaultDirName": "{autopf}\\rbench", "DisableDirPage": "yes",
                "ArchitecturesAllowed": "x64compatible", "ArchitecturesInstallIn64BitMode": "x64compatible",
                "CloseApplications": "yes", "OutputBaseFilename": "rbench-{#AppVersion}-setup",
                "AppVersion": "{#AppVersion}", "UninstallDisplayIcon": "{app}\\rbench.exe"}
        for key, value in want.items():
            self.assertEqual(self.setup.get(key), value, key)
        self.assertRegex(self.setup["AppId"], r"^\{\{[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}\}$")
        # signing only once it exists
        self.assertRegex(self.text, r"#ifdef SignTool\n(?:;[^\n]*\n)?SignTool=\{#SignTool\}\nSignedUninstaller=yes\n#endif")
        self.assertIn('GetStringFileInfo(AddBackslash(Dist) + "rbench.exe", "ProductVersion")', self.text)

    def test_preprocessor_blocks_balance(self):
        opened = len(re.findall(r"^\s*#if(?:def|ndef)?\b", self.text, re.M))
        closed = len(re.findall(r"^\s*#endif\b", self.text, re.M))
        self.assertEqual(opened, closed)
        self.assertIn("#ifdef Release", self.text)

    def test_pascal_blocks_balance(self):
        code = pascal_without_strings_and_comments(self.code)
        code = "\n".join(line for line in code.splitlines() if not line.lstrip().startswith("#"))
        begins = len(re.findall(r"\bbegin\b", code, re.I))
        ends = len(re.findall(r"\bend\b", code, re.I))
        self.assertEqual(begins, ends)
        for routine in ("CurStepChanged", "CurPageChanged", "CurUninstallStepChanged"):
            self.assertRegex(code, r"procedure %s\(" % routine)

    def test_files_come_from_the_image_and_the_bootstrapper_is_not_installed(self):
        files = [line for line in self.sections["Files"] if line.startswith("Source:")]
        self.assertEqual(len(files), 2)
        self.assertTrue(files[0].startswith('Source: "{#Dist}\\*"; DestDir: "{app}"'))
        self.assertIn("recursesubdirs", files[0])
        self.assertIn("MicrosoftEdgeWebview2Setup.exe", files[1])
        self.assertIn("dontcopy", files[1])
        self.assertIn("ExtractTemporaryFile(BootstrapperName)", self.code)

    def test_webview2_check_and_message(self):
        self.assertEqual(pascal_constant(self.code, "WebView2Guid"), "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")
        self.assertEqual(pascal_constant(self.code, "WebView2MachineKey"),
                         "SOFTWARE\\WOW6432Node\\Microsoft\\EdgeUpdate\\Clients\\")
        self.assertEqual(pascal_constant(self.code, "WebView2UserKey"), "Software\\Microsoft\\EdgeUpdate\\Clients\\")
        self.assertIn("RegQueryStringValue(HKCU, WebView2UserKey", self.code)
        self.assertIn("'/silent /install'", self.code)
        message = pascal_constant(self.code, "WebView2Missing")
        self.assertEqual(message, "rbench needs the Microsoft Edge WebView2 Runtime. Install it from Microsoft's "
                                  "WebView2 page (Evergreen Standalone Installer works offline), or start rbench "
                                  "with --browser to use your web browser.")
        # the release workflow looks for exactly this message in the setup log
        quoted = re.search(r"\$message = '((?:[^']|'')*)'", read(RELEASE))
        self.assertEqual(quoted.group(1).replace("''", "'"), message)
        # the message never fails the setup: no Abort, no exception, no non-zero exit
        self.assertNotRegex(self.code, r"\bAbort\b|RaiseException|ExitProcess")

    def test_no_comment_is_cut_short_by_a_brace_inside_it(self):
        # Trial release build: "{ ... ({autopf}) ... }" ended at the constant's own brace, and the compiler read the
        # rest of the sentence as code ("'BEGIN' expected").
        code, index, cut = self.code, 0, []
        while index < len(code):
            char = code[index]
            if char == "'":
                index = code.find("'", index + 1)
                if index < 0:
                    break
            elif code.startswith("//", index):
                index = code.find("\n", index)
                if index < 0:
                    break
            elif char == "{":
                end = code.index("}", index)
                if "{" in code[index + 1:end]:
                    cut.append(code[index:end + 1][:80])
                index = end
            index += 1
        self.assertEqual(cut, [])

    def test_capture_folders(self):
        dirs = "\n".join(self.sections["Dirs"])
        for folder in ("{commonappdata}\\rbench\\capture", "{commonappdata}\\rbench\\logs"):
            self.assertIn('Name: "%s"' % folder, dirs)
        self.assertNotIn("Permissions:", dirs)      # protected lists come from icacls, not added entries
        access = pascal_constant(self.code, "ProtectedAccess")
        self.assertEqual(access.split(), ["/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F",
                                          "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-32-545:(OI)(CI)RX"])
        for folder in ("{commonappdata}\\rbench", "{commonappdata}\\rbench\\capture",
                       "{commonappdata}\\rbench\\logs"):
            self.assertIn("ProtectFolder(ExpandConstant('%s'))" % folder, self.code)
        self.assertIn('Type: filesandordirs; Name: "{commonappdata}\\rbench"', "\n".join(self.sections["UninstallDelete"]))

    def test_shortcuts_no_autostart_and_not_elevated_start(self):
        self.assertIn("Flags: unchecked", "\n".join(self.sections["Tasks"]))
        self.assertIn("{autoprograms}\\rbench", "\n".join(self.sections["Icons"]))
        run = "\n".join(self.sections["Run"])
        self.assertIn("runasoriginaluser", run)
        self.assertIn("skipifsilent", run)
        self.assertNotIn("[Registry]", self.text)
        self.assertNotRegex(self.text, r"(?i)CurrentVersion\\Run|netsh|firewall|{commonstartup}|{userstartup}")

    def test_per_user_data_is_kept_by_default(self):
        self.assertIn("{localappdata}\\rbench", self.code)
        self.assertIn("MB_YESNO, IDYES) = IDNO", self.code)          # silent: keep; asked: Yes keeps
        self.assertIn("the launchers that rbench took from releases, with the game files", self.code)

    def icacls_commands(self):
        access = pascal_constant(self.code, "ProtectedAccess")
        commands = []
        for expression in re.findall(r"RunIcacls\(Quoted \+ (.*?)\)(?= and| then|;)", self.code):
            text = ""
            for literal, name in re.findall(r"'((?:[^']|'')*)'|(\w+)", expression):
                text += literal.replace("''", "'") if not name else access if name == "ProtectedAccess" else ""
            commands.append(text.split())
        return commands

    def test_icacls_gives_the_brokers_access_list(self):
        commands = self.icacls_commands()
        self.assertEqual([command[0] for command in commands], ["/setowner", "/reset", "/inheritance:r"])
        if not ctypes.windll.shell32.IsUserAnAdmin():
            self.skipTest("setting the owner to Administrators needs an elevated test process")
        folder = tempfile.mkdtemp(prefix="rbench-acl-")
        self.addCleanup(shutil.rmtree, folder, True)
        target = os.path.join(folder, "capture")
        os.mkdir(target)
        # a folder that exists with a looser list (someone made it before setup) gets the protected one too
        subprocess.run(["icacls", target, "/grant", "*S-1-5-11:(OI)(CI)M", "/Q"], check=True, capture_output=True)
        self.assertTrue(broker.loose_access(target))
        for _ in range(2):                                            # setup run twice (an update) gives the same
            for command in commands:
                done = subprocess.run(["icacls", target] + command, capture_output=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(broker.owner_sid(target), "S-1-5-32-544")
        self.assertEqual(broker.loose_access(target), [])
        self.assertEqual(sddl_parts(security_descriptor(target)), sddl_parts(broker.STAGING_SDDL))

    def test_program_folder_only_inside_program_files(self):
        # No folder page, and a folder from /DIR= outside Program Files stops setup before anything is installed.
        self.assertEqual(self.setup.get("DisableDirPage"), "yes")
        self.assertNotIn("DisableDirPage=no", self.text)
        code = pascal_without_strings_and_comments(self.code)
        self.assertRegex(code, r"function PrepareToInstall\(var NeedsRestart: Boolean\): String;")
        self.assertRegex(code, r"function InsideProgramFiles\(const Folder: String\): Boolean;")
        inside = self.code[self.code.index("function InsideProgramFiles"):self.code.index("function ProtectProgramFolder")]
        self.assertIn("ExpandFileName(ExpandConstant('{autopf}'))", inside)
        self.assertIn("ExpandFileName(Folder)", inside)
        prepare = self.code[self.code.index("function PrepareToInstall"):self.code.index("procedure CurStepChanged")]
        self.assertLess(prepare.index("InsideProgramFiles(Folder)"), prepare.index("ProtectProgramFolder(Folder)"))
        self.assertIn("FmtMessage(OutsideProgramFiles, [ExpandConstant('{autopf}'), Folder])", prepare)
        self.assertIn("Result := ProtectProgramFolder(Folder)", prepare)
        protect = self.code[self.code.index("function ProtectProgramFolder"):self.code.index("procedure OwnProgramFolder")]
        self.assertEqual(protect.count("FmtMessage(ProgramFolderUnprotected, [Folder])"), 2)
        self.assertIn("RemoveDir(Folder)", protect)                     # a folder setup made is removed again
        # the release workflow looks for the refusal in the setup log
        refusal = pascal_constant(self.code, "OutsideProgramFiles")
        quoted = re.search(r"-SimpleMatch '(rbench installs only into a folder inside)'", read(RELEASE))
        self.assertTrue(refusal.startswith(quoted.group(1)), refusal)
        self.assertIn("/DIR=", refusal)

    def program_commands(self):
        """(the icacls commands that protect the program folder before the install, those after it): the arguments
        after the folder of every RunIcacls(Target + ...) in ProtectProgramFolder and RunIcacls(Tree + ...) in
        OwnProgramFolder, ProgramAccess filled in."""
        access = pascal_constant(self.code, "ProgramAccess")

        def commands(variable):
            found = []
            for expression in re.findall(r"RunIcacls\(%s \+ (.*?)\)(?= and| then|;)" % variable, self.code):
                text = ""
                for literal, name in re.findall(r"'((?:[^']|'')*)'|(\w+)", expression):
                    text += literal.replace("''", "'") if not name else access if name == "ProgramAccess" else ""
                found.append(text.split())
            return found
        return commands("Target"), commands("Tree")

    def test_program_folder_access_list(self):
        self.assertEqual(pascal_constant(self.code, "ProgramAccess").split(), [
            "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
            "*S-1-5-32-545:(OI)(CI)RX", "*S-1-15-2-1:(OI)(CI)RX", "*S-1-15-2-2:(OI)(CI)RX", "*S-1-3-4:(OI)(CI)RX"])
        before, after = self.program_commands()
        self.assertEqual(before, [["/setowner", "*S-1-5-32-544", "/Q"], ["/reset", "/T", "/L", "/Q"],
                                  pascal_constant(self.code, "ProgramAccess").split() + ["/Q"]])
        # a change of owner turns OWNER RIGHTS entries off: the access list is given again after it
        self.assertEqual(after, [["/setowner", "*S-1-5-32-544", "/T", "/L", "/Q"],
                                 pascal_constant(self.code, "ProgramAccess").split() + ["/Q"]])
        # /T would follow a junction out of the folder: a folder with one in it is refused before any icacls runs
        protect = self.code[self.code.index("function ProtectProgramFolder"):self.code.index("procedure OwnProgramFolder")]
        self.assertLess(protect.index("LinkInside(Folder)"), protect.index("RunIcacls"))
        self.assertIn("FmtMessage(ProgramFolderLink, [Folder, Link])", protect)
        link = self.code[self.code.index("function LinkInside"):self.code.index("function ProtectProgramFolder")]
        self.assertIn("ReparsePointAttribute", link)
        self.assertEqual(re.search(r"ReparsePointAttribute = (\$\w+);", self.code).group(1), "$400")
        self.assertEqual(re.search(r"DirectoryAttribute = (\$\w+);", self.code).group(1), "$10")
        steps = self.code[self.code.index("procedure CurStepChanged"):]
        self.assertLess(steps.index("ssPostInstall"), steps.index("OwnProgramFolder(ExpandConstant('{app}'))"))

    def test_icacls_protect_the_program_folder_from_standard_rights(self):
        before, after = self.program_commands()
        if not ctypes.windll.shell32.IsUserAnAdmin():
            self.skipTest("setting the owner to Administrators needs an elevated test process")
        root = tempfile.mkdtemp(prefix="rbench-app-")
        self.addCleanup(shutil.rmtree, root, True)
        # the parent stands in for Program Files: only SYSTEM and Administrators may change it
        for command in (["/setowner", "*S-1-5-32-544", "/Q"], ["/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F",
                                                               "*S-1-5-32-544:(OI)(CI)F", "*S-1-5-32-545:(OI)(CI)RX",
                                                               "/Q"]):
            subprocess.run(["icacls", root] + command, check=True, capture_output=True)
        app = os.path.join(root, "rbench")
        os.mkdir(app)
        # an earlier, looser state: the folder and a file in it that others may change
        broker_py = write(os.path.join(app, "app", "rbench", "broker.py"), "# constructed\n")
        write(os.path.join(app, "runtime", "python314.dll"), b"MZ constructed")
        for path, grant in ((app, "*S-1-5-11:(OI)(CI)M"), (broker_py, "*S-1-1-0:F")):
            subprocess.run(["icacls", path, "/grant", grant, "/Q"], check=True, capture_output=True)
        loose = " ".join(build_dist.check_install_folder(app))
        self.assertIn("S-1-5-11", loose)
        self.assertIn("S-1-1-0", loose)
        for _ in range(2):                                            # setup run twice (an update) gives the same
            for command in before:
                done = subprocess.run(["icacls", app] + command, capture_output=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            write(os.path.join(app, "rbench-capture.exe"), b"MZ installed by setup")
            for command in after:
                done = subprocess.run(["icacls", app] + command, capture_output=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(build_dist.check_install_folder(app), [])
        self.assertEqual(sddl_parts(security_descriptor(app)), sddl_parts(PROGRAM_SDDL))
        # the owner step alone (no access list after it) leaves folders that pass no OWNER RIGHTS entry on
        subprocess.run(["icacls", app] + after[0], check=True, capture_output=True)
        self.assertFalse(build_dist.passes_owner_rights(build_dist._access_list(app)))
        self.assertIn("passes no OWNER RIGHTS entry", " ".join(build_dist.check_install_folder(app)))
        for command in after:
            subprocess.run(["icacls", app] + command, check=True, capture_output=True)
        self.assertEqual(build_dist.check_install_folder(app), [])
        # A file made after setup's owner step belongs to whoever made it (on some PCs an administrator's own
        # account): OWNER RIGHTS keeps that owner from changing its permissions. A process of this user with
        # standard rights (Administrators deny-only, Medium) can change nothing in the folder.
        late = write(os.path.join(app, "app", "rbench", "late.py"), "# constructed\n")
        self.assertEqual(broker.loose_access(late), [])
        # the probe writes where this user (with standard rights too) may: a folder that names the user's SID, whoever
        # owns it. In a copy there that the user may change, the same probe changes everything (it can see a change),
        # in the program folder nothing.
        probe_folder = core_support.temp_dir_for_this_user("rbench-probe-")
        self.addCleanup(shutil.rmtree, probe_folder, True)
        control = os.path.join(probe_folder, "rbench")
        for name in ("app/rbench/broker.py", "app/rbench/late.py", "runtime/python314.dll"):
            write(os.path.join(control, name), "# constructed\n")
        done = standard_rights_probe(control, probe_folder)
        self.assertEqual(done.pop("admin"), 0)
        self.assertEqual(set(done.values()), {"changed"}, done)
        done = standard_rights_probe(app, probe_folder)
        self.assertEqual(done.pop("admin"), 0)                        # Administrators deny-only, Medium
        self.assertEqual(len(done), 9, done)
        self.assertEqual({key: value for key, value in done.items() if value != "refused"}, {})
        problems = build_dist.check_install_folder(app)
        if broker.owner_sid(late) in broker.TRUSTED_OWNERS:
            self.assertEqual(problems, [])
        else:                                                         # the late file's owner is named, nothing else
            self.assertEqual(problems, ["%s is owned by %s, not by Administrators or SYSTEM"
                                        % (late, broker.owner_sid(late))])


PROBE = (
    "import ctypes, json, os, subprocess, sys\n"
    "app, report = sys.argv[1], sys.argv[2]\n"
    "files = [os.path.join(app, 'app', 'rbench', name) for name in ('broker.py', 'late.py')]\n"
    "done = {'admin': ctypes.windll.shell32.IsUserAnAdmin()}\n"
    "def attempt(key, action):\n"
    "    try:\n"
    "        action()\n"
    "        done[key] = 'changed'\n"
    "    except OSError:\n"
    "        done[key] = 'refused'\n"
    "for path in files:\n"
    "    name = os.path.basename(path)\n"
    "    attempt('append ' + name, lambda: open(path, 'a').close())\n"
    "    granted = subprocess.run(['icacls', path, '/grant', '*S-1-1-0:F', '/Q'], capture_output=True)\n"
    "    done['permissions ' + name] = 'changed' if granted.returncode == 0 else 'refused'\n"
    "    attempt('rename ' + name, lambda: os.rename(path, path + '.old'))\n"
    "attempt('add a file', lambda: open(os.path.join(app, 'version.dll'), 'x').close())\n"
    "attempt('add a folder', lambda: os.mkdir(os.path.join(app, 'runtime', 'planted')))\n"
    "attempt('replace the runtime', lambda: os.rename(os.path.join(app, 'runtime'), os.path.join(app, 'old')))\n"
    "with open(report, 'w') as handle:\n"
    "    json.dump(done, handle)\n")


def standard_rights_probe(app, folder):
    """From this elevated test: what a process of this user with standard rights (elevate.spawn, rights "standard")
    could do to the program folder app: {attempt: "changed" or "refused", "admin": IsUserAnAdmin() there}."""
    report = os.path.join(folder, "probe.json")
    errors = os.path.join(folder, "probe.err")
    for path in (report, errors):
        if os.path.exists(path):
            os.remove(path)
    job = winutil.kill_on_close_job()
    try:
        with open(errors, "wb") as error_file:
            process = elevate.spawn([sys.executable, "-I", "-c", PROBE, app, report], None, folder, rights="standard",
                                    job=job, stdin=subprocess.DEVNULL, stdout=error_file, stderr=error_file,
                                    creationflags=winutil.CREATE_NO_WINDOW)
            with process:
                code = process.wait(60)
    finally:
        winutil.close_handle(job)
    if code != 0:
        with open(errors, encoding="utf-8", errors="replace") as handle:
            raise AssertionError("the probe ended with %r: %s" % (code, handle.read()))
    with open(report, encoding="utf-8") as handle:
        return json.load(handle)

# Owner Administrators, nothing inherited; SYSTEM and Administrators full; Users, app containers and OWNER RIGHTS read
# and execute (installer/rbench.iss ProgramAccess).
PROGRAM_SDDL = ("O:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)(A;OICI;0x1200a9;;;AC)"
                "(A;OICI;0x1200a9;;;S-1-15-2-2)(A;OICI;0x1200a9;;;OW)")


class InstallFolderCheck(unittest.TestCase):
    """build_dist.check_install_folder on folders made here (no elevation needed to find problems)."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="rbench-install-check-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_a_folder_the_user_may_change_and_a_link_in_it_are_named(self):
        app = os.path.join(self.folder, "rbench")
        write(os.path.join(app, "app", "rbench", "broker.py"), "# constructed\n")
        outside = os.path.join(self.folder, "outside")
        write(os.path.join(outside, "victim.txt"), "constructed")
        made = subprocess.run(["cmd", "/d", "/c", "mklink", "/J", os.path.join(app, "linked"), outside],
                              capture_output=True)
        self.assertEqual(made.returncode, 0, made.stdout + made.stderr)
        problems = build_dist.check_install_folder(app)
        text = "\n".join(problems)
        if broker.owner_sid(app) not in broker.TRUSTED_OWNERS or broker.loose_access(app):
            self.assertIn(app, text)
        self.assertIn("%s is a junction or link" % os.path.join(app, "linked"), text)
        self.assertNotIn("victim.txt", text)                          # a link is named, never followed
        self.assertLessEqual(len(problems), build_dist.INSTALL_CHECK_MAX_PROBLEMS + 1)

    def test_not_a_folder_and_the_command_line(self):
        missing = os.path.join(self.folder, "absent")
        self.assertEqual(build_dist.check_install_folder(missing), ["%s is not a folder" % missing])
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            self.assertEqual(build_dist.main(["--check-install-folder", missing]), 1)
        self.assertIn("is not a folder", err.getvalue())

    def test_owner_rights_entry_that_passes_on(self):
        passes = build_dist.passes_owner_rights
        self.assertTrue(passes(PROGRAM_SDDL))
        self.assertTrue(passes("D:AI(A;OICIID;0x1200a9;;;OW)(A;OICIID;FA;;;BA)"))
        for sddl in ("D:PAI(A;IO;0x1200a9;;;OW)(A;OICI;FA;;;BA)", "D:AI(A;IOID;0x1200a9;;;OW)",
                     "D:P(A;OI;0x1200a9;;;OW)", "D:P(A;OICIIO;0x1200a9;;;OW)", "D:P(D;OICI;0x1200a9;;;OW)",
                     "D:P(A;OICI;FA;;;BA)", "D:NO_ACCESS_CONTROL"):
            self.assertFalse(passes(sddl), sddl)
        self.assertTrue(build_dist._access_list(self.folder).startswith("D:"))
        with self.assertRaises(OSError):
            build_dist._access_list(os.path.join(self.folder, "absent"))

    def test_problems_are_capped(self):
        app = os.path.join(self.folder, "rbench")
        for index in range(build_dist.INSTALL_CHECK_MAX_PROBLEMS + 5):
            write(os.path.join(app, "file%02d.txt" % index), "x")
        with mock.patch.object(broker, "loose_access", lambda path, rights=0: ["S-1-5-11"]):
            problems = build_dist.check_install_folder(app)
        self.assertEqual(len(problems), build_dist.INSTALL_CHECK_MAX_PROBLEMS + 1)
        self.assertEqual(problems[-1], "(more problems not listed)")


def sddl_parts(sddl):
    """(owner, protected, set of access entries) of an owner-and-DACL SDDL string: the order of allowing entries and
    the auto-inherited flag do not change what the list allows."""
    match = re.match(r"^O:(\w+)D:([A-Z]*)((?:\([^)]*\))*)$", sddl)
    if not match:
        raise ValueError(sddl)
    return match.group(1), "P" in match.group(2), frozenset(re.findall(r"\([^)]*\)", match.group(3)))


def security_descriptor(path):
    """Owner and DACL of path as SDDL."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    advapi32.GetNamedSecurityInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_uint32, ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.restype = ctypes.c_uint32
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_wchar_p), ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    descriptor = ctypes.c_void_p()
    information = 0x1 | 0x4                                        # OWNER, DACL
    code = advapi32.GetNamedSecurityInfoW(path, 1, information, None, None, None, None, ctypes.byref(descriptor))
    if code:
        raise OSError(code, "GetNamedSecurityInfoW")
    text = ctypes.c_wchar_p()
    try:
        if not advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, information,
                                                                             ctypes.byref(text), None):
            raise OSError(ctypes.get_last_error(), "ConvertSecurityDescriptorToStringSecurityDescriptorW")
        value = text.value
        kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        return value
    finally:
        kernel32.LocalFree(descriptor)


# ---------------------------------------------------------------- the workflows

class Workflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ci = read(CI)
        cls.release = read(RELEASE)

    def test_headers_and_read_only_token(self):
        for text in (self.ci, self.release):
            self.assertTrue(text.startswith("# SPDX-License-Identifier: GPL-3.0-or-later\n"))
            self.assertRegex(text, r"\npermissions:\n  contents: read\n")
        def lines(text):
            return [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        self.assertNotIn("contents: write", "\n".join(lines(self.ci)))
        self.assertEqual(sum("contents: write" in line for line in lines(self.release)), 1)
        release_job = self.release[self.release.index("\n  release:\n"):]
        self.assertIn("contents: write", release_job)
        self.assertNotIn("actions/checkout", release_job)            # the writing job runs no repository code

    def test_actions_are_pinned_by_commit(self):
        for text in (self.ci, self.release):
            for line in re.findall(r"uses:\s*(\S+.*)", text):
                if line.startswith("./.github/workflows/"):
                    continue
                self.assertRegex(line, r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}\s+#\s*v\d+(\.\d+)*$", line)

    def test_checkouts_keep_no_credentials(self):
        for text in (self.ci, self.release):
            for match in re.finditer(r"uses: actions/checkout@\w+.*\n(?:\s+with:\n((?:\s{10}.*\n)+))?", text):
                self.assertIn("persist-credentials: false", match.group(0))

    def test_secrets_only_through_the_environment(self):
        for text in (self.ci, self.release):
            for line in text.splitlines():
                if "secrets." in line:
                    self.assertRegex(line, r"^\s+[A-Z0-9_]+: \$\{\{ secrets\.[A-Z0-9_]+(?: != '')? \}\}$", line)

    def test_ci(self):
        self.assertIn('python: ["3.12", "3.14"]', self.ci)
        self.assertEqual(set(re.findall(r"runs-on: (\S+)", self.ci)), {"windows-2025"})
        for wanted in ("tools/run_tests.py", "tests/test_publishable.py", "tests/test_proxy.py",
                       "proxy\\build.cmd /out", "launcher\\build.cmd", "git config --global core.autocrlf false",
                       "if: failure()", "workflow_call:"):
            self.assertIn(wanted, self.ci)

    def test_release(self):
        self.assertIn('tags: ["v*.*.*"]', self.release)
        self.assertIn("uses: ./.github/workflows/ci.yml", self.release)
        for wanted in ("tools/fetch_pinned.py --out", "tools/build_dist.py --out", "--check-release",
                       "--verify", "ISCC.exe", "/DRelease", "/VERYSILENT", "/WEBVIEW2=offline", "--selftest",
                       "unins000.exe", "--check-capture-folders", "git archive", "--release-files",
                       "gh release create", "--draft", "--fake doctor", "--check-inno", "--check-install-folder",
                       "/DIR=", "-ne 7"):
            self.assertIn(wanted, self.release)
        self.assertRegex(self.release, r'gh release create "\$TAG" --draft ')
        self.assertNotIn("python -I -c", self.release)              # -I: no repository on the path for -c
        # the pinned compiler is checked before anything is downloaded or built, and the installer uses that one
        self.assertLess(self.release.index("--check-inno"), self.release.index("tools/fetch_pinned.py --out"))
        self.assertIn("$iscc = $env:ISCC", self.release)
        # setup is refused outside Program Files before the first install; the installed folder is checked
        self.assertLess(self.release.index("/DIR=$elsewhere"), self.release.index("/WEBVIEW2=offline"))
        self.assertLess(self.release.index("--check-install-folder $app"), self.release.index("Silent uninstall"))


if __name__ == "__main__":
    unittest.main()
