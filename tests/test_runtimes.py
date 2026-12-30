# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""runtimes: the pins equal design 3.6-3.8 file by file and name only the allowed hosts; installs download, unpack,
check and move into place, skip DLSS and Streamline without an NVIDIA card, and leave nothing behind on a failure
or a cancel.

Installs replay constructed answers on the real host names (fetch's replay transport) with constructed files and
pins of the same shape; nothing reaches the network. The graphics vendor is a stub of winutil.gpu_info (WP-D).
Two opt-in tests download the real runtimes into a temporary folder: RBENCH_LIVE_RUNTIMES=1 (about 350 MB, and the
further Direct3D 12 runtimes; only with the user's yes). Another compares every pin with a runner's own get-runtimes
script, read only: RBENCH_REAL_DATA=<folder>[;<folder>...] holding that script (any name ending in .ps1 or .txt; found
by its content)."""
import copy
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "github"))

import github_fixtures as fx  # noqa: E402
from rbench import fetch, github, inspect_exe, runtimes, winutil  # noqa: E402

# Design 3.6-3.8 and 7.3.12 abbreviate the pins as first and last hex digits; the full values are in
# rbench/runtimes.json (a pin file of tests/publishable-allow.txt). (item, file path): (first, last).
DESIGN_FILES = {
    ("d3d12", "build/native/bin/x64/D3D12Core.dll"): ("70A6D47D", "AEAA0"),
    ("d3d12", "LICENSE.txt"): ("C30B0548", "50AF"),
    ("d3d12", "LICENSE-CODE.txt"): ("903DF551", "9A3C"),
    ("dlss", "lib/Windows_x86_64/rel/nvngx_dlss.dll"): ("D00B5B0AB29C3CA101B70C3A5ECB3A01B7EF33766A3383A28A18623083E6",
                                                        "123E"),
    ("dlss", "LICENSE.txt"): ("D4216E39EBEF5F9B50A6712EBB37BEEB5379862A67733A9999C651F21592", "AAF0"),
    ("streamline", "bin/x64/sl.interposer.dll"): ("B1D7395A", "2EDF"),
    ("streamline", "bin/x64/sl.common.dll"): ("38EEA3B4", "8F75"),
    ("streamline", "bin/x64/sl.dlss_g.dll"): ("3ED9538D", "E90F"),
    ("streamline", "bin/x64/sl.reflex.dll"): ("443577E8", "8122"),
    ("streamline", "bin/x64/sl.pcl.dll"): ("5698C38E", "7770"),
    ("streamline", "bin/x64/nvngx_dlssg.dll"): ("8D59D49B", "50C7"),
    # The four Streamline licence files: "full hashes as in the runners' script" (design 3.8).
    ("streamline", "license.txt"): ("7B6F23E7", "D43D"),
    ("streamline", "3rd-party-licenses.md"): ("CB251639", "1DCA"),
    ("streamline", "bin/x64/nvngx_dlss.license.txt"): ("3027F23C", "F294"),
    ("streamline", "bin/x64/reflex.license.txt"): ("EBF83C07", "DABE"),
}
DESIGN_ARCHIVES = {"d3d12": ("70489669", "20bfcc"), "streamline": ("32041E51", "3956B")}
DLSS_COMMIT = "9981c6350dc58c0ce21f024fd65e31e851c31689"
GITHUB_CONTENT_HOSTS = {"raw.githubusercontent.com", "media.githubusercontent.com",
                        "release-assets.githubusercontent.com", "objects.githubusercontent.com"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


class RealPins(unittest.TestCase):
    def setUp(self):
        self.pins = runtimes.load_pins()
        self.items = self.pins["items"]

    def test_items_versions_and_vendors(self):
        self.assertEqual(sorted(self.items), ["d3d12", "dlss", "streamline"])
        self.assertEqual({name: item["version"] for name, item in self.items.items()},
                         {"d3d12": "1.620.2", "dlss": "310.9.16", "streamline": "2.14.16"})
        self.assertEqual(self.items["d3d12"]["vendors"], ["any"])
        self.assertEqual(self.items["dlss"]["vendors"], ["nvidia"])
        self.assertEqual(self.items["streamline"]["vendors"], ["nvidia"])
        self.assertEqual(self.items["d3d12"]["signer"], "Microsoft Corporation")
        self.assertEqual(self.items["dlss"]["signer"], "NVIDIA Corporation")
        self.assertEqual(self.items["streamline"]["signer"], "NVIDIA Corporation")

    def test_sources_equal_the_design(self):
        self.assertEqual(self.items["d3d12"]["url"], "https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/"
                                                     "1.620.2/microsoft.direct3d.d3d12.1.620.2.nupkg")
        self.assertEqual(self.items["dlss"]["base"], "https://github.com/NVIDIA/DLSS/raw/%s/" % DLSS_COMMIT)
        self.assertEqual(self.items["streamline"]["url"], "https://github.com/NVIDIA-RTX/Streamline/releases/download/"
                                                          "v2.14.16/streamline-sdk-v2.14.16.zip")

    def test_file_pins_equal_the_design_file_by_file(self):
        pinned = {(name, entry["path"]): entry["sha256"] for name, item in self.items.items()
                  for entry in item["files"]}
        self.assertEqual(sorted(pinned), sorted(DESIGN_FILES))
        for key, (first, last) in DESIGN_FILES.items():
            value = pinned[key].upper()
            self.assertEqual(len(value), 64, key)
            self.assertTrue(value.startswith(first.upper()) and value.endswith(last.upper()), key)
        for name, (first, last) in DESIGN_ARCHIVES.items():
            value = self.items[name]["archive_sha256"].upper()
            self.assertTrue(value.startswith(first.upper()) and value.endswith(last.upper()), name)
        self.assertNotIn("archive_sha256", self.items["dlss"])

    def test_the_further_direct3d_12_runtime(self):
        # Read from the package on NuGet, whose size and SHA-512 are those of NuGet's catalogue. Its two licence texts
        # are those of the setup's version, byte for byte.
        self.assertEqual(list(self.pins["further"]), ["d3d12-621"])
        item = self.pins["further"]["d3d12-621"]
        self.assertEqual((item["version"], item["hosts"], item["signer"], item["archive_bytes"]),
                         ("1.621.0", ["api.nuget.org"], "Microsoft Corporation", 35577910))
        self.assertEqual(item["url"], "https://api.nuget.org/v3-flatcontainer/microsoft.direct3d.d3d12/1.621.0/"
                                      "microsoft.direct3d.d3d12.1.621.0.nupkg")
        for value, (first, last) in ((item["archive_sha256"], ("560FB6B1", "F0141")),
                                     (item["files"][0]["sha256"], ("156098A8", "048DF"))):
            self.assertTrue(value.startswith(first) and value.endswith(last), value)
        core, *licences = self.items["d3d12"]["files"]
        self.assertEqual(({key: item["files"][0][key] for key in ("path", "name")}, item["files"][1:]),
                         ({key: core[key] for key in ("path", "name")}, licences))
        self.assertEqual({sdk: found["version"] for sdk, found in runtimes.further(self.pins).items()},
                         {621: "1.621.0"})

    def test_the_notices_and_the_guide_name_every_version(self):
        for name in ("NOTICE.md", os.path.join("docs", "user-guide.md")):
            with open(os.path.join(os.path.dirname(HERE), name), encoding="utf-8") as handle:
                text = handle.read()
            for item in list(self.items.values()) + list(self.pins["further"].values()):
                self.assertIn(item["version"], text, name)

    def test_installed_names_are_the_runners_names(self):
        names = {name: [entry["name"] for entry in item["files"]] for name, item in self.items.items()}
        self.assertEqual(names["d3d12"], ["D3D12Core.dll", "LICENSE.txt", "LICENSE-CODE.txt"])
        self.assertEqual(names["dlss"], ["nvngx_dlss.dll", "LICENSE.txt"])
        self.assertEqual(names["streamline"], ["sl.interposer.dll", "sl.common.dll", "sl.dlss_g.dll", "sl.reflex.dll",
                                               "sl.pcl.dll", "nvngx_dlssg.dll", "license.txt", "3rd-party-licenses.md",
                                               "nvngx_dlss.license.txt", "reflex.license.txt"])

    def test_only_nuget_github_and_github_content_hosts(self):
        allowed = {"api.nuget.org", "github.com"} | GITHUB_CONTENT_HOSTS
        for name, item in self.items.items():
            self.assertTrue(set(item["hosts"]) <= allowed, name)
        with open(runtimes.PINS_FILE, encoding="utf-8") as handle:
            text = handle.read()
        hosts = {urllib.parse.urlsplit(url).hostname for url in re.findall(r"https?://[^\s\"']+", text)}
        self.assertTrue(hosts <= allowed, hosts - allowed)
        self.assertNotIn("http://", text)

    def test_no_entry_from_the_excluded_sources_or_runtimes(self):
        with open(runtimes.PINS_FILE, encoding="utf-8") as handle:
            text = handle.read().lower()
        for word in ("sdli1995", "dlssg_for_sm86", "mfg-unlocker", "dashdogy", "fidelityfx", "gpuopen", "xess",
                     "libxess", "amd_fidelityfx", "ffx_", "nvngx_dlssd", "version.dll"):
            self.assertNotIn(word, text, word)
        self.assertNotIn("fsr", self.items)
        self.assertEqual(runtimes.NEVER_SOURCES, ("sdli1995/dlssg_for_sm86", "dashdogy/mfg-unlocker"))

    def test_dlss_hosts_were_narrowed_to_what_github_serves(self):
        self.assertEqual(self.items["dlss"]["hosts"], ["github.com", "raw.githubusercontent.com"])
        self.assertEqual(self.items["d3d12"]["hosts"], ["api.nuget.org"])

    def test_dlss_and_streamline_sizes_come_from_the_pins_without_a_request(self):
        replay = fx.ReplayTransport()
        previous = fetch.set_transport(replay)
        self.addCleanup(fetch.set_transport, previous)
        sizes = runtimes.download_sizes(["dlss", "streamline"])
        self.assertEqual(sizes, {"dlss": {"bytes": 58956912 + 26620, "source": "pins", "detail": None},
                                 "streamline": {"bytes": 276016170, "source": "pins", "detail": None}})
        self.assertEqual(replay.asked, [])

    def test_the_pin_file_passes_its_own_rules_and_the_never_rules_bite(self):
        runtimes.check_pins(copy.deepcopy(self.pins))
        for change in (lambda items: items["dlss"].update(base="https://github.com/sdli1995/dlssg_for_sm86/raw/x/"),
                       lambda items: items["dlss"].update(base="https://github.com/dashdogy/MFG-Unlocker/raw/x/"),
                       lambda items: items["streamline"]["files"].append(
                           {"path": "bin/x64/amd_fidelityfx_dx12.dll", "name": "amd_fidelityfx_dx12.dll",
                            "sha256": "1" * 64}),
                       lambda items: items["dlss"]["files"].append(
                           {"path": "bin/libxess.dll", "name": "libxess.dll", "sha256": "2" * 64}),
                       lambda items: items.update(xess=dict(items["dlss"], label="XeSS"))):
            bad = copy.deepcopy(self.pins)
            change(bad["items"])
            with self.assertRaises(runtimes.PinError):
                runtimes.check_pins(bad)


class CheckPins(unittest.TestCase):
    def setUp(self):
        self.pins = runtimes.load_pins()

    def broken(self, change):
        pins = copy.deepcopy(self.pins)
        change(pins["items"])
        with self.assertRaises(runtimes.PinError):
            runtimes.check_pins(pins)

    def test_rules(self):
        self.broken(lambda items: items["d3d12"].update(hosts=["api.nuget.org", "www.example.com"]))
        self.broken(lambda items: items["d3d12"].update(url="http://api.nuget.org/x.nupkg"))
        self.broken(lambda items: items["d3d12"].update(url="https://github.com/x.nupkg"))
        self.broken(lambda items: items["d3d12"].update(base="https://api.nuget.org/"))
        self.broken(lambda items: items["d3d12"].pop("archive_sha256"))
        self.broken(lambda items: items["d3d12"].update(vendors=["nvidia", "matrox"]))
        self.broken(lambda items: items["dlss"]["files"][0].update(path="../nvngx_dlss.dll"))
        self.broken(lambda items: items["dlss"]["files"][0].update(name="LICENSE.txt"))
        self.broken(lambda items: items["dlss"]["files"][0].update(name="sub/nvngx_dlss.dll"))
        self.broken(lambda items: items["dlss"]["files"][0].update(sha256="abc"))
        self.broken(lambda items: items["dlss"].update(base=items["dlss"]["base"].rstrip("/")))
        self.broken(lambda items: items["dlss"]["license"].update(url="https://www.example.com/licence"))
        self.broken(lambda items: items.update({"Bad Name": items["dlss"]}))
        with self.assertRaises(runtimes.PinError):
            runtimes.check_pins({"schema": "other"})


    def test_a_further_runtime_is_one_more_entry_and_as_strict_as_the_first(self):
        def entry(version="1.622.0", **changes):
            return dict(copy.deepcopy(self.pins["further"]["d3d12-621"]), version=version, **changes)

        pins = copy.deepcopy(self.pins)
        pins["further"]["d3d12-622"] = entry()
        self.assertEqual(sorted(runtimes.further(runtimes.check_pins(pins))), [621, 622])
        for name, item, why in (
                ("d3d12-722", entry("1.722.1-preview"), "a released"), ("d3d12-622", entry("1.623.0"), "a released"),
                ("d3d12-620", entry("1.620.3"), "the setup has"), ("dlss-622", entry(), "a released"),
                ("d3d12-622", entry(hosts=["api.nuget.org", "github.com"]), "must be those of d3d12"),
                ("d3d12-622", entry(signer=None), "must be those of d3d12"),
                ("d3d12-622", entry(license={"name": "another"}), "must be those of d3d12"),
                ("d3d12-622", entry(archive_bytes=None), "no archive_bytes"),
                ("d3d12-622", entry(archive_sha256=None), "archive_sha256"),
                ("d3d12-622", entry(url="https://api.nuget.example/x.nupkg"), "not an HTTPS address"),
                ("d3d12-622", entry(files=[]), "no files")):
            with self.subTest(name=name, why=why):
                pins = copy.deepcopy(self.pins)
                pins["further"][name] = item
                with self.assertRaisesRegex(runtimes.PinError, why):
                    runtimes.check_pins(pins)


# ---------------------------------------------------------------- constructed runtimes

def zip_bytes(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class Constructed:
    """Constructed runtime files and archives, pins of the real shape for them, and replayed answers on the real
    addresses: the D3D12 package without a redirect, the DLSS files through GitHub's /raw/ redirect, Streamline
    through a release redirect (the chain fixtures)."""

    def __init__(self, folder):
        self.files = {"d3d12": {}, "dlss": {}, "streamline": {}, "d3d12-621": {}}
        real = runtimes.load_pins()
        for name, item in dict(real["items"], **real["further"]).items():
            for entry in item["files"]:
                kind = "MZ" if entry["name"].endswith(".dll") else "text"
                self.files[name][entry["path"]] = ("%s constructed %s %s\n" % (kind, name, entry["path"])).encode() * 50
        self.nupkg, self.nupkg_621 = (zip_bytes(dict(self.files[name], **{
            "[Content_Types].xml": b"<Types/>", "microsoft.direct3d.d3d12.nuspec": b"<package/>",
            "build/native/bin/x64/d3d12SDKLayers.dll": b"MZ not wanted"})) for name in ("d3d12", "d3d12-621"))
        self.streamline_zip = zip_bytes(dict(self.files["streamline"], **{
            "bin/x64/sl.nis.dll": b"MZ not wanted", "docs/ProgrammingGuide.md": b"not wanted",
            "../outside-but-never-read.txt": b"extract_files reads only the pinned entries"}))
        pins = copy.deepcopy(real)
        for name, item in dict(pins["items"], **pins["further"]).items():
            item["signer"] = None
            for entry in item["files"]:
                data = self.files[name][entry["path"]]
                entry["sha256"] = sha(data)
                if "bytes" in entry:
                    entry["bytes"] = len(data)
        pins["items"]["d3d12"]["archive_sha256"] = sha(self.nupkg)
        pins["items"]["d3d12"]["archive_bytes"] = len(self.nupkg)
        pins["further"]["d3d12-621"].update(archive_sha256=sha(self.nupkg_621), archive_bytes=len(self.nupkg_621))
        pins["items"]["streamline"]["archive_sha256"] = sha(self.streamline_zip)
        pins["items"]["streamline"]["archive_bytes"] = len(self.streamline_zip)
        self.pins_path = os.path.join(folder, "pins.json")
        with open(self.pins_path, "w", encoding="utf-8") as handle:
            json.dump(pins, handle)
        self.pins = runtimes.load_pins(self.pins_path)

    def routes(self, replay):
        replay.add_chain(fx.chain("nuget-d3d12"), self.nupkg)
        replay.add(self.pins["further"]["d3d12-621"]["url"], 200, {"Content-Length": str(len(self.nupkg_621))},
                   self.nupkg_621)
        replay.add_chain(fx.chain("streamline-release"), self.streamline_zip)
        base = self.pins["items"]["dlss"]["base"]
        for path, data in self.files["dlss"].items():
            raw = "https://raw.githubusercontent.com/NVIDIA/DLSS/%s/%s" % (DLSS_COMMIT, path)
            replay.add(base + path, 302, {"Location": raw})
            replay.add(raw, 200, {"Content-Length": str(len(data))}, data)
        dll = fx.chain("dlss-raw")["hops"]
        assert dll[0]["url"] == base + "lib/Windows_x86_64/rel/nvngx_dlss.dll" and dll[0]["location"] in replay.routes


def leftovers(root):
    """Every .part file and staging folder under root."""
    found = []
    for folder, dirs, names in os.walk(root):
        found += [os.path.join(folder, name) for name in names if name.endswith(".part") or name.endswith(".tmp")]
        found += [os.path.join(folder, name) for name in dirs if name.startswith((".staging-", ))
                  or ".old-" in name]
    return found


class InstallBase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rbench-runtimes-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.cfg = {"library_dir": os.path.join(self.root, "library")}
        self.made = Constructed(self.root)
        self.pins = self.made.pins
        self.replay = fx.ReplayTransport()
        self.made.routes(self.replay)
        previous = fetch.set_transport(self.replay)
        self.addCleanup(fetch.set_transport, previous)

    def install(self, names=None, vendor="nvidia", **options):
        return runtimes.install_runtimes(self.cfg, names, pins=self.pins, vendor=vendor, **options)

    def asked_hosts(self):
        return {urllib.parse.urlsplit(url).hostname for _m, url, _h in self.replay.asked}

    def folder(self, name):
        return runtimes.item_dir(self.cfg, name, self.pins["items"][name])

    def assert_clean(self):
        self.assertEqual(leftovers(self.root), [])
        downloads = runtimes.downloads_dir(self.cfg)
        self.assertEqual(os.listdir(downloads) if os.path.isdir(downloads) else [], [])


class Install(InstallBase):
    def test_nvidia_installs_all_three(self):
        seen = []
        result = self.install(progress=lambda **fields: seen.append(fields))
        self.assertEqual({name: entry["status"] for name, entry in result.items()},
                         {"d3d12": "installed", "dlss": "installed", "streamline": "installed"})
        for name, item in self.pins["items"].items():
            folder = self.folder(name)
            self.assertEqual(sorted(os.listdir(folder)), sorted(entry["name"] for entry in item["files"]), name)
            for entry in item["files"]:
                with open(os.path.join(folder, entry["name"]), "rb") as handle:
                    self.assertEqual(handle.read(), self.made.files[name][entry["path"]])
        self.assertTrue(self.folder("d3d12").endswith(os.path.join("library", "runtimes", "d3d12", "1.620.2")))
        status = runtimes.runtimes_status(self.cfg, self.pins, "nvidia")
        self.assertTrue(all(info["needed"] and info["installed"] and info["verified"] for info in status.values()))
        paths = runtimes.runtime_paths(self.cfg, self.pins, "nvidia")
        self.assertEqual(paths, {"d3d12_dir": self.folder("d3d12"), "dlss_dir": self.folder("dlss"),
                                 "streamline_dir": self.folder("streamline")})
        self.assert_clean()
        self.assertTrue(any("bytes" in fields for fields in seen))
        self.assertTrue(any("line" in fields and "installed and verified" in fields["line"] for fields in seen))
        self.assertEqual([[hop["status"] for hop in chain] for chain in result["dlss"]["chains"]], [[302, 200]] * 2)
        self.assertEqual(self.asked_hosts(), {"api.nuget.org", "github.com", "raw.githubusercontent.com",
                                              "release-assets.githubusercontent.com"})

    def test_the_page_reads_the_state_at_the_moment_it_is_written(self):
        # Windows refuses to replace a file that is open: the installed runtime must not count as failed for it.
        real, refused = os.replace, []

        def replace(source, target):
            if os.path.basename(target) == runtimes.STATE_FILE and len(refused) < 2:
                refused.append(target)
                raise PermissionError(13, "in use", target)
            return real(source, target)
        with mock.patch.object(os, "replace", replace):
            result = self.install()
        self.assertEqual((len(refused), {item["status"] for item in result.values()}), (2, {"installed"}))

    def test_state_file_holds_no_paths(self):
        self.install()
        with open(os.path.join(runtimes.runtimes_dir(self.cfg), "runtimes.json"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn(self.root, text)
        self.assertNotIn(self.root.replace("\\", "\\\\"), text)
        state = json.loads(text)
        self.assertEqual(sorted(state["items"]), ["d3d12", "dlss", "streamline"])

    def test_other_vendors_skip_dlss_and_streamline(self):
        for vendor, words in (("amd", "AMD, not NVIDIA"), ("intel", "Intel, not NVIDIA"),
                              ("other", "not NVIDIA"), ("unknown", "could not be read")):
            with self.subTest(vendor=vendor):
                asked = len(self.replay.asked)
                result = self.install(["d3d12", "dlss", "streamline"], vendor=vendor)
                self.assertIn(result["d3d12"]["status"], ("installed", "already"))
                for name in ("dlss", "streamline"):
                    self.assertEqual(result[name]["status"], "skipped")
                    self.assertIn(words, result[name]["message"])
                hosts = {urllib.parse.urlsplit(url).hostname for _m, url, _h in self.replay.asked[asked:]}
                self.assertTrue(hosts <= {"api.nuget.org"}, hosts)
                self.assertFalse(os.path.exists(self.folder("dlss")))
                status = runtimes.runtimes_status(self.cfg, self.pins, vendor)
                self.assertFalse(status["dlss"]["needed"])
                self.assertTrue(status["d3d12"]["needed"])
                paths = runtimes.runtime_paths(self.cfg, self.pins, vendor)
                self.assertEqual((paths["dlss_dir"], paths["streamline_dir"]), (None, None))
                self.assertEqual(paths["d3d12_dir"], self.folder("d3d12"))

    def test_no_names_means_what_this_pc_needs(self):
        result = self.install(vendor="amd")
        self.assertEqual(sorted(result), ["d3d12"])
        with self.assertRaises(ValueError):
            self.install(["d3d12", "fsr"])

    def test_already_installed_is_left_alone_without_network(self):
        self.install(["d3d12"])
        asked = len(self.replay.asked)
        result = self.install(["d3d12"])
        self.assertEqual(result["d3d12"]["status"], "already")
        self.assertEqual(len(self.replay.asked), asked)
        result = self.install(["d3d12"], force=True)
        self.assertEqual(result["d3d12"]["status"], "installed")
        self.assert_clean()

    def test_a_changed_file_fails_verification_and_downloads_again(self):
        self.install(["d3d12", "dlss"])
        status = runtimes.runtimes_status(self.cfg, self.pins, "nvidia")
        self.assertRegex(status["dlss"]["detail"], r"^verified \d{4}-\d\d-\d\d \d\d:\d\d UTC$")
        target = os.path.join(self.folder("dlss"), "nvngx_dlss.dll")
        before = os.stat(target)
        with open(target, "r+b") as handle:
            handle.write(b"XX")
        # A change made at another time than the install: a write within the same clock tick as the install keeps
        # the file's time and size, so the state's (size, time) stamp could not tell (seen 2 runs in 10).
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns - 2_000_000_000))
        status = runtimes.runtimes_status(self.cfg, self.pins, "nvidia")
        self.assertTrue(status["dlss"]["installed"])
        self.assertFalse(status["dlss"]["verified"])
        self.assertIn("verify it, or download it again", status["dlss"]["detail"])
        checked = runtimes.verify_runtimes(self.cfg, self.pins, "nvidia")
        self.assertFalse(checked["dlss"]["verified"])
        self.assertIn("nvngx_dlss.dll has SHA-256", checked["dlss"]["problems"][0])
        self.assertTrue(checked["d3d12"]["verified"])
        self.assertEqual(checked["streamline"]["problems"], ["not installed"])
        result = self.install(["dlss"])
        self.assertEqual(result["dlss"]["status"], "installed")
        self.assertTrue(runtimes.verify_runtimes(self.cfg, self.pins, "nvidia")["dlss"]["verified"])
        self.assertTrue(runtimes.runtimes_status(self.cfg, self.pins, "nvidia")["dlss"]["verified"])
        self.assert_clean()

    def test_a_missing_file_is_not_installed(self):
        self.install(["d3d12"])
        os.remove(os.path.join(self.folder("d3d12"), "LICENSE.txt"))
        status = runtimes.runtimes_status(self.cfg, self.pins, "nvidia")["d3d12"]
        self.assertFalse(status["installed"])
        self.assertIsNone(runtimes.runtime_paths(self.cfg, self.pins, "nvidia")["d3d12_dir"])
        self.assertEqual(self.install(["d3d12"])["d3d12"]["status"], "installed")


class Failures(InstallBase):
    def test_archive_hash_mismatch(self):
        url = self.pins["items"]["d3d12"]["url"]
        self.replay.add(url, 200, {"Content-Length": str(len(self.made.nupkg))}, b"x" * len(self.made.nupkg))
        result = self.install(["d3d12"])
        self.assertEqual(result["d3d12"]["status"], "failed")
        self.assertIn("SHA-256", result["d3d12"]["message"])
        self.assertFalse(os.path.exists(self.folder("d3d12")))
        self.assert_clean()

    def test_a_file_inside_the_archive_that_is_not_the_pinned_one(self):
        pins = copy.deepcopy(self.pins)
        pins["items"]["d3d12"]["files"][0]["sha256"] = "0" * 64
        result = runtimes.install_runtimes(self.cfg, ["d3d12"], pins=pins, vendor="nvidia")
        self.assertEqual(result["d3d12"]["status"], "failed")
        self.assertIn("D3D12Core.dll has SHA-256", result["d3d12"]["message"])
        self.assertFalse(os.path.exists(self.folder("d3d12")))
        self.assert_clean()

    def test_a_redirect_outside_the_items_hosts(self):
        base = self.pins["items"]["dlss"]["base"]
        self.replay.add(base + "lib/Windows_x86_64/rel/nvngx_dlss.dll", 302,
                        {"Location": "https://media.githubusercontent.com/media/NVIDIA/DLSS/x/nvngx_dlss.dll"})
        result = self.install(["dlss"])
        self.assertEqual(result["dlss"]["status"], "failed")
        self.assertIn("refused", result["dlss"]["message"])
        self.assertIn("media.githubusercontent.com", result["dlss"]["message"])
        self.assertNotIn("media.githubusercontent.com", self.asked_hosts())
        self.assertFalse(os.path.exists(self.folder("dlss")))
        self.assert_clean()

    def test_a_missing_file_in_the_archive(self):
        broken = zip_bytes({"LICENSE.txt": self.made.files["d3d12"]["LICENSE.txt"]})
        pins = copy.deepcopy(self.pins)
        pins["items"]["d3d12"]["archive_sha256"] = sha(broken)
        pins["items"]["d3d12"]["archive_bytes"] = len(broken)
        self.replay.add(pins["items"]["d3d12"]["url"], 200, {"Content-Length": str(len(broken))}, broken)
        result = runtimes.install_runtimes(self.cfg, ["d3d12"], pins=pins, vendor="nvidia")
        self.assertEqual(result["d3d12"]["status"], "failed")
        self.assertIn("does not contain", result["d3d12"]["message"])
        self.assert_clean()

    def test_cancel_during_a_download_leaves_nothing(self):
        cancel = threading.Event()

        def progress(**fields):
            if "bytes" in fields:
                cancel.set()
        with self.assertRaises(fetch.Cancelled):
            self.install(["streamline"], progress=progress, cancel=cancel)
        self.assertFalse(os.path.exists(self.folder("streamline")))
        self.assert_clean()

    def test_cancel_before_start(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(fetch.Cancelled):
            self.install(cancel=cancel)
        self.assertEqual(self.replay.asked, [])

    def test_a_reinstall_replaces_a_broken_folder_in_one_step(self):
        self.install(["dlss"])
        with open(os.path.join(self.folder("dlss"), "LICENSE.txt"), "wb") as handle:
            handle.write(b"changed")
        with open(os.path.join(self.folder("dlss"), "stray.txt"), "wb") as handle:
            handle.write(b"left by someone")
        self.assertEqual(self.install(["dlss"])["dlss"]["status"], "installed")
        self.assertEqual(sorted(os.listdir(self.folder("dlss"))), ["LICENSE.txt", "nvngx_dlss.dll"])
        self.assert_clean()


class Further(InstallBase):
    """Another version of the Direct3D 12 runtime, which only a runner that asks for it makes rbench download."""

    def bring(self, **options):
        return runtimes.install_further(self.cfg, 621, pins=self.pins, **options)

    def words(self, asked=None, sure=False, pins=None):
        return runtimes.further_words(self.cfg, asked, sure, pins or runtimes.load_pins())

    def test_it_is_downloaded_once_and_checked_as_the_first_is(self):
        lines = []
        folder, item = self.bring(progress=lambda **fields: lines.append(fields.get("line") or ""))
        self.assertEqual(folder, os.path.join(self.cfg["library_dir"], "runtimes", "d3d12-621", "1.621.0"))
        self.assertEqual((item["version"], sorted(os.listdir(folder))),
                         ("1.621.0", ["D3D12Core.dll", "LICENSE-CODE.txt", "LICENSE.txt"]))
        with open(os.path.join(folder, "D3D12Core.dll"), "rb") as handle:
            self.assertEqual(handle.read(), self.made.files["d3d12-621"]["build/native/bin/x64/D3D12Core.dll"])
        self.assertIn("installed and verified", lines[-1])
        self.assertEqual(self.asked_hosts(), {"api.nuget.org"})
        asked = len(self.replay.asked)
        self.assertEqual(self.bring()[0], folder)
        self.assertEqual(len(self.replay.asked), asked, "the one that is there is taken")
        with open(os.path.join(folder, "D3D12Core.dll"), "ab") as handle:
            handle.write(b"changed")
        self.bring()
        self.assertEqual(len(self.replay.asked), asked + 1, "one that was changed is not")
        self.assert_clean()

    def test_the_setup_and_the_checks_do_not_speak_of_it(self):
        self.install(["d3d12"])
        self.bring()
        for found in (runtimes.runtimes_status(self.cfg, self.pins, "amd"),
                      runtimes.verify_runtimes(self.cfg, self.pins, "amd")):
            self.assertEqual(sorted(found), ["d3d12", "dlss", "streamline"])
            self.assertTrue(found["d3d12"]["verified"])
        self.assertEqual(runtimes.runtime_paths(self.cfg, self.pins, "amd")["d3d12_dir"], self.folder("d3d12"))
        self.assertIsNone(self.words(621, pins=self.pins), "and what was verified stays known")
        with self.assertRaises(ValueError):
            self.install(["d3d12-621"])

    def test_what_is_wrong_with_the_download_leaves_nothing(self):
        url = self.pins["further"]["d3d12-621"]["url"]
        for body, words in ((b"x" * len(self.made.nupkg_621), "SHA-256"), (b"short", "bytes")):
            self.replay.add(url, 200, {"Content-Length": str(len(body))}, body)
            with self.subTest(words=words), self.assertRaisesRegex(runtimes.InstallError, words):
                self.bring()
        self.replay.add(url, 200, {}, self.made.nupkg_621)
        signed = dict(self.pins, further={"d3d12-621": dict(self.pins["further"]["d3d12-621"], signer="Example")})
        with mock.patch.object(fetch, "signer_of", return_value={"status": "valid", "code": 0, "signer": "Other"}), \
                self.assertRaisesRegex(runtimes.InstallError, "is signed by Other, not by Example"):
            runtimes.install_further(self.cfg, 621, pins=signed)
        cancel = threading.Event()
        with self.assertRaises(fetch.Cancelled):
            self.bring(cancel=cancel, progress=lambda **fields: cancel.set())
        self.assertEqual(os.listdir(os.path.join(self.cfg["library_dir"], "runtimes", "d3d12-621")), [])
        self.assert_clean()

    def test_two_runners_at_once_download_it_once(self):
        ends, cancel = {}, threading.Event()
        cancel.set()

        def another(name, **options):
            try:
                ends[name] = self.bring(**options)[0]
            except fetch.Cancelled:
                ends[name] = "cancelled"

        second = threading.Thread(target=another, args=("second",), kwargs={"agreed": False}, daemon=True)
        third = threading.Thread(target=another, args=("third",), kwargs={"cancel": cancel}, daemon=True)

        def while_the_first_runs(**_fields):
            if second.ident is None:
                second.start()
                third.start()
                third.join(30)
                ends["then"] = dict(ends)

        first = self.bring(progress=while_the_first_runs)[0]
        second.join(30)
        self.assertEqual(ends, {"third": "cancelled", "then": {"third": "cancelled"}, "second": first},
                         "the second waits and is asked nothing, and a cancel ends the waiting")
        self.assertEqual(len(self.replay.asked), 1)

    def test_what_the_user_reads_before_it(self):
        rest = ("version 1.621.0 (35.6 MB) from api.nuget.org. Licence: Microsoft DirectX Agility SDK licence "
                "(LICENSE.txt and LICENSE-CODE.txt in the package).")
        needs = "The program needs version 621 of Microsoft's Direct3D 12 runtime"
        self.assertEqual(self.words(621, sure=True), needs + " and does not bring it. rbench downloads it too: " + rest)
        self.assertEqual(self.words(621), needs + ". If it does not bring it, rbench downloads it too: " + rest)
        self.assertEqual(self.words(), "If the program needs another version of Microsoft's Direct3D 12 runtime than "
                                       "the setup's and does not bring it, rbench downloads it too: " + rest)
        self.assertEqual([self.words(620), self.words(640)], [None, None], "the setup's, and one rbench cannot get")
        pins = runtimes.load_pins()
        pins["further"]["d3d12-622"] = dict(pins["further"]["d3d12-621"], version="1.622.0", archive_bytes=36000000)
        self.assertIn(": version 1.621.0 (35.6 MB) or 1.622.0 (36.0 MB) from api.nuget.org. ", self.words(pins=pins))
        folder = self.bring()[0]
        self.assertEqual([self.words(621, pins=self.pins), self.words(pins=self.pins)], [None, None],
                         "nothing is downloaded any more")
        with open(os.path.join(folder, "D3D12Core.dll"), "ab") as handle:
            handle.write(b"changed")
        self.assertIn(needs, self.words(621, pins=self.pins), "a file that was changed is downloaded again")

    def test_without_his_yes_nothing_is_downloaded(self):
        self.assertIsNone(self.bring(agreed=False))
        folder = self.bring()[0]
        self.assertEqual(self.bring(agreed=False)[0], folder)
        # Damaged, and yet of the same size and time: only its hash tells.
        path = os.path.join(folder, "D3D12Core.dll")
        with open(path, "rb") as handle:
            data = handle.read()
        stamp = os.stat(path)
        with open(path, "wb") as handle:
            handle.write(data[:-1] + bytes([data[-1] ^ 1]))
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertIsNone(self.words(621, pins=self.pins))
        self.assertIsNone(self.bring(agreed=False))
        self.assertIn("rbench downloads it too", self.words(621, pins=self.pins), "from now on it says so")
        self.assertEqual(len(self.replay.asked), 1)
        self.bring()
        self.assertEqual((len(self.replay.asked), self.words(621, pins=self.pins)), (2, None))


class Signers(InstallBase):
    def signed_pins(self, signer):
        pins = copy.deepcopy(self.pins)
        pins["items"]["d3d12"]["signer"] = signer
        return pins

    def test_wrong_signer_is_refused(self):
        pins = self.signed_pins("Example Signer")
        with mock.patch.object(fetch, "signer_of", return_value={"status": "valid", "code": 0,
                                                                 "signer": "Someone Else"}):
            result = runtimes.install_runtimes(self.cfg, ["d3d12"], pins=pins, vendor="nvidia")
        self.assertEqual(result["d3d12"]["status"], "failed")
        self.assertIn("D3D12Core.dll is signed by Someone Else, not by Example Signer", result["d3d12"]["message"])
        self.assert_clean()

    def test_unsigned_dll_is_refused_and_licences_are_not_checked(self):
        pins = self.signed_pins("Example Signer")
        calls = []

        def unsigned(path):
            calls.append(os.path.basename(path))
            return {"status": "unsigned", "code": 0x800B0100, "signer": None}
        with mock.patch.object(fetch, "signer_of", side_effect=unsigned):
            result = runtimes.install_runtimes(self.cfg, ["d3d12"], pins=pins, vendor="nvidia")
        self.assertIn("no valid signature (unsigned)", result["d3d12"]["message"])
        self.assertEqual(calls, ["D3D12Core.dll"])

    def test_right_signer_installs(self):
        pins = self.signed_pins("Example Signer")
        with mock.patch.object(fetch, "signer_of", return_value={"status": "valid", "code": 0,
                                                                 "signer": "Example Signer"}):
            result = runtimes.install_runtimes(self.cfg, ["d3d12"], pins=pins, vendor="nvidia")
            self.assertEqual(result["d3d12"]["status"], "installed")
            self.assertTrue(runtimes.verify_runtimes(self.cfg, pins, "nvidia")["d3d12"]["verified"])


class BeforeTheYes(InstallBase):
    """What setup step 3 shows before the user's yes: the DLSS licence text (read into memory, checked against its
    pin) and each download's size (from the pins, else a HEAD request). Nothing is written."""

    def assert_nothing_written(self):
        self.assertFalse(os.path.exists(runtimes.library_dir(self.cfg)))
        self.assertEqual(leftovers(self.root), [])

    def methods_and_hosts(self):
        return [(method, urllib.parse.urlsplit(url).hostname) for method, url, _h in self.replay.asked]

    def test_the_dlss_licence_is_read_through_raw_and_checked(self):
        found = runtimes.license_text("dlss", pins=self.pins)
        self.assertEqual(found["texts"], {"LICENSE.txt": self.made.files["dlss"]["LICENSE.txt"].decode("utf-8")})
        self.assertEqual(found["license"]["files"], ["LICENSE.txt"])
        self.assertIn("checked against its pinned SHA-256", found["detail"])
        self.assertEqual(self.methods_and_hosts(), [("GET", "github.com"), ("GET", "raw.githubusercontent.com")])
        self.assert_nothing_written()

    def test_a_licence_that_is_not_the_pinned_one_is_not_shown(self):
        raw = "https://raw.githubusercontent.com/NVIDIA/DLSS/%s/LICENSE.txt" % DLSS_COMMIT
        size = len(self.made.files["dlss"]["LICENSE.txt"])
        self.replay.add(raw, 200, {"Content-Length": str(size)}, b"x" * size)
        with self.assertRaises(runtimes.RuntimeVerifyError) as caught:
            runtimes.license_text("dlss", pins=self.pins)
        self.assertIn("LICENSE.txt", str(caught.exception))
        self.replay.add(raw, 200, {}, b"x" * (size + 1))        # longer than its pinned size: not even read whole
        with self.assertRaises(fetch.FetchError):
            runtimes.license_text("dlss", pins=self.pins)
        self.assert_nothing_written()

    def test_a_licence_inside_the_archive_downloads_nothing(self):
        d3d12 = runtimes.license_text("d3d12", pins=self.pins)
        streamline = runtimes.license_text("streamline", pins=self.pins)
        self.assertEqual((d3d12["texts"], streamline["texts"]), ({}, {}))
        self.assertIn("LICENSE.txt, LICENSE-CODE.txt", d3d12["detail"])
        self.assertIn("comes inside the download", d3d12["detail"])
        self.assertIn("https://github.com/NVIDIA-RTX/Streamline/blob/v2.14.16/license.txt", streamline["detail"])
        self.assertEqual(self.replay.asked, [])

    def test_a_licence_redirect_outside_the_items_hosts_is_refused(self):
        self.replay.add(self.pins["items"]["dlss"]["base"] + "LICENSE.txt", 302,
                        {"Location": "https://cdn.example.org/LICENSE.txt"})
        with self.assertRaises(fetch.HostRefused):
            runtimes.license_text("dlss", pins=self.pins)
        self.assertNotIn("cdn.example.org", self.asked_hosts())

    def test_unknown_runtimes_are_refused(self):
        with self.assertRaises(ValueError):
            runtimes.license_text("fsr", pins=self.pins)
        with self.assertRaises(ValueError):
            runtimes.download_sizes(["d3d12", "xess"], pins=self.pins)

    def test_sizes_the_pins_carry_need_no_request(self):
        sizes = runtimes.download_sizes(pins=self.pins)
        dlss = sum(len(data) for data in self.made.files["dlss"].values())
        self.assertEqual(sizes, {"d3d12": {"bytes": len(self.made.nupkg), "source": "pins", "detail": None},
                                 "dlss": {"bytes": dlss, "source": "pins", "detail": None},
                                 "streamline": {"bytes": len(self.made.streamline_zip), "source": "pins",
                                                "detail": None}})
        self.assertEqual(self.replay.asked, [])

    def test_a_size_the_pins_lack_comes_from_a_head_request(self):
        pins = copy.deepcopy(self.pins)
        pins["items"]["d3d12"]["archive_bytes"] = None          # as in the real pins: NuGet's size is not pinned
        pins["items"]["dlss"]["files"][0].pop("bytes")
        sizes = runtimes.download_sizes(["d3d12", "dlss"], pins=pins)
        self.assertEqual(sizes["d3d12"], {"bytes": len(self.made.nupkg), "source": "server", "detail": None})
        self.assertEqual(sizes["dlss"], {"bytes": sum(len(data) for data in self.made.files["dlss"].values()),
                                         "source": "server", "detail": None})
        self.assertEqual(self.methods_and_hosts(), [("HEAD", "api.nuget.org"), ("HEAD", "github.com"),
                                                    ("HEAD", "raw.githubusercontent.com")])
        self.assert_nothing_written()

    def test_a_failed_size_request_says_why_and_does_not_raise(self):
        pins = copy.deepcopy(self.pins)
        pins["items"]["d3d12"]["archive_bytes"] = None
        url = pins["items"]["d3d12"]["url"]
        for answer, words in (((404, {}, b""), "answered 404"),
                              ((200, {}, b""), "does not say how large"),
                              ((302, {"Location": "https://cdn.example.org/x.nupkg"}, b""), "refused")):
            with self.subTest(words=words):
                self.replay.add(url, *answer)
                sizes = runtimes.download_sizes(["d3d12"], pins=pins)
                self.assertEqual((sizes["d3d12"]["bytes"], sizes["d3d12"]["source"]), (None, None))
                self.assertIn(words, sizes["d3d12"]["detail"])
        self.assertNotIn("cdn.example.org", self.asked_hosts())

    def test_cancel_stops_the_size_requests(self):
        pins = copy.deepcopy(self.pins)
        pins["items"]["d3d12"]["archive_bytes"] = None
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(fetch.Cancelled):
            runtimes.download_sizes(pins=pins, cancel=cancel)
        with self.assertRaises(fetch.Cancelled):
            runtimes.license_text("dlss", pins=pins, cancel=cancel)
        self.assertEqual(self.replay.asked, [])


class Vendor(unittest.TestCase):
    """gpu_vendor() reads winutil.gpu_info() (WP-D). gpu_info is stubbed here, so the tests do not depend on this
    PC's graphics card."""

    def test_vendor_from_gpu_info(self):
        for vendor in ("nvidia", "amd", "intel", "other"):
            with mock.patch.object(winutil, "gpu_info", create=True,
                                   return_value={"vendor": vendor, "vendor_id": 0, "name": "Test GPU"}):
                self.assertEqual(runtimes.gpu_vendor(), vendor)

    def test_unknown_when_gpu_info_fails_or_is_missing(self):
        with mock.patch.object(winutil, "gpu_info", create=True, side_effect=OSError("no DXGI")):
            self.assertEqual(runtimes.gpu_vendor(), "unknown")
        with mock.patch.object(winutil, "gpu_info", create=True, return_value={"vendor": "matrox"}):
            self.assertEqual(runtimes.gpu_vendor(), "unknown")
        if not hasattr(winutil, "gpu_info"):
            self.assertEqual(runtimes.gpu_vendor(), "unknown")

    def test_unknown_when_gpu_info_reports_an_error(self):
        # winutil.gpu_info() never raises: an unreadable DXGI comes back as vendor "other" with "error"
        with mock.patch.object(winutil, "_dxgi_adapters", side_effect=OSError("no DXGI")):
            info = winutil.gpu_info()
            self.assertEqual((info["vendor"], info["vendor_id"]), ("other", None))
            self.assertIn("error", info)
            self.assertEqual(runtimes.gpu_vendor(), "unknown")
        with mock.patch.object(winutil, "_dxgi_adapters", return_value=([], None)):
            self.assertIn("error", winutil.gpu_info())
            self.assertEqual(runtimes.gpu_vendor(), "unknown")
        with mock.patch.object(winutil, "gpu_info",
                               return_value={"vendor": "other", "vendor_id": "0x1234", "name": "Test GPU"}):
            self.assertEqual(runtimes.gpu_vendor(), "other")

    def test_status_follows_the_vendor_by_default(self):
        folder = tempfile.mkdtemp(prefix="rbench-runtimes-vendor-")
        self.addCleanup(shutil.rmtree, folder, True)
        cfg = {"library_dir": folder}
        with mock.patch.object(winutil, "gpu_info", create=True, return_value={"vendor": "nvidia"}):
            self.assertTrue(runtimes.runtimes_status(cfg)["dlss"]["needed"])
        with mock.patch.object(winutil, "gpu_info", create=True, return_value={"vendor": "amd"}):
            status = runtimes.runtimes_status(cfg)
            self.assertFalse(status["dlss"]["needed"])
            self.assertFalse(status["streamline"]["needed"])
            self.assertTrue(status["d3d12"]["needed"])
            self.assertEqual(status["d3d12"]["detail"], "not installed")
            self.assertEqual(os.listdir(folder), [])          # a status writes nothing


class Folders(unittest.TestCase):
    def test_library_folder_from_the_settings(self):
        folder = os.path.join(tempfile.gettempdir(), "rbench-test-library")
        self.assertEqual(runtimes.library_dir({"library_dir": folder}), folder)
        self.assertEqual(runtimes.runtimes_dir({"library_dir": folder}), os.path.join(folder, "runtimes"))
        self.assertEqual(runtimes.downloads_dir({"library_dir": folder}), os.path.join(folder, "downloads"))

    def test_without_a_library_setting_the_data_root_rule(self):
        # paths.py (design 7.3.1) decides: <work_dir or data root>\library; the GitHub answer cache sits in
        # <data root>\cache\github (design 2.5). The data root comes from the RBENCH_DATA_ROOT override here.
        work = os.path.join(tempfile.gettempdir(), "rbench-test-root")
        self.assertEqual(runtimes.library_dir({"work_dir": work}), os.path.join(work, "library"))
        root = tempfile.mkdtemp(prefix="rbench-runtimes-root-")
        self.addCleanup(shutil.rmtree, root, True)
        with mock.patch.dict(os.environ, {"RBENCH_DATA_ROOT": root}):
            self.assertEqual(runtimes.library_dir({}), os.path.join(root, "library"))
            self.assertEqual(github.Client().cache_dir, os.path.join(root, "cache", "github"))
        self.assertEqual(os.listdir(root), [])             # naming the folders creates nothing


# ---------------------------------------------------------------- the runners' own pins (opt-in, read only)

REAL_DATA = "RBENCH_REAL_DATA"
SCRIPT_BLOCK = re.compile(r"(?m)^[ \t]*([A-Za-z]\w*)[ \t]*=[ \t]*@\{[ \t]*\r?$")
SCRIPT_FILE = re.compile(r"New-RuntimeFile\s+'([^']+)'\s+'([0-9A-Fa-f]{64})'(?:\s+'([^']+)')?")
SCRIPT_VARIABLE = re.compile(r"(?m)^\$(\w+)[ \t]*=[ \t]*'([^']*)'")


def runner_scripts(depth=6):
    """[(path, text)]: the runners' get-runtimes scripts under the RBENCH_REAL_DATA folders (separated by
    os.pathsep), told by their content; only .ps1 and .txt files of at most 256 KiB are read."""
    found = []
    for root in os.environ.get(REAL_DATA, "").split(os.pathsep):
        if not root.strip() or not os.path.isdir(root):
            continue
        top = os.path.abspath(root).rstrip(os.sep).count(os.sep)
        for folder, dirs, files in os.walk(os.path.abspath(root)):
            dirs.sort()
            if folder.count(os.sep) - top >= depth:
                dirs[:] = []
            for name in sorted(files):
                path = os.path.join(folder, name)
                if not name.lower().endswith((".ps1", ".txt")):
                    continue
                try:
                    if os.path.getsize(path) > 256 << 10:
                        continue
                    with open(path, encoding="utf-8-sig", errors="replace") as handle:
                        text = handle.read()
                except OSError:
                    continue
                if "function New-RuntimeFile" in text and "ArchiveSha256" in text:
                    found.append((path, text))
    return found


def script_blocks(text):
    """The runtime blocks of a get-runtimes script: [{name, signer, archive, archive_sha256, base, files}], files
    as {(installed name, path in the archive or below the base, SHA-256 in upper case)}; $variables resolved."""
    variables = dict(SCRIPT_VARIABLE.findall(text))
    heads = list(SCRIPT_BLOCK.finditer(text))
    blocks = []
    for index, head in enumerate(heads):
        chunk = text[head.end():heads[index + 1].start() if index + 1 < len(heads) else len(text)]

        def value(key):
            match = re.search(r"(?m)^[ \t]*%s[ \t]*=[ \t]*(?:'([^']*)'|\$(\w+))" % key, chunk)
            if not match:
                return None
            return match.group(1) if match.group(1) is not None else variables.get(match.group(2))
        files = {(name, source or name, sha256.upper()) for name, sha256, source in SCRIPT_FILE.findall(chunk)}
        if files:
            blocks.append({"name": head.group(1), "signer": value("Signer"), "archive": value("Archive"),
                           "archive_sha256": (value("ArchiveSha256") or "").upper() or None,
                           "base": value("Base"), "files": files})
    return blocks


class RunnerScript(unittest.TestCase):
    """Opt-in (RBENCH_REAL_DATA): rbench/runtimes.json equals a runner's own get-runtimes script for every item it
    pins (design 3.6-3.8: "full hashes as in the runners' script"): archive address and SHA-256, the DLSS base
    address, the signer, and per file the installed name, the path in the archive or below the base and the full
    SHA-256. The script is only read, never run."""

    def test_parser_on_a_constructed_script(self):
        text = ("$base = 'https://example.org/raw/abc'\n$runtimes = @{\n    One = @{\n        Signer = 'Example'\n"
                "        Archive = 'https://example.org/one.zip'\n        ArchiveSha256 = '%s'\n        Files = @(\n"
                "            (New-RuntimeFile 'a.dll' '%s' 'bin/a.dll')\n            (New-RuntimeFile 'b.txt' '%s')\n"
                "        )\n    }\n    Two = @{\n        Base = $base\n        Files = @(\n"
                "            (New-RuntimeFile 'c.dll' '%s' 'lib/c.dll')\n        )\n    }\n}\n"
                "function New-RuntimeFile { }\n") % ("a" * 64, "b" * 64, "c" * 64, "d" * 64)
        self.assertEqual(script_blocks(text), [
            {"name": "One", "signer": "Example", "archive": "https://example.org/one.zip", "archive_sha256": "A" * 64,
             "base": None, "files": {("a.dll", "bin/a.dll", "B" * 64), ("b.txt", "b.txt", "C" * 64)}},
            {"name": "Two", "signer": None, "archive": None, "archive_sha256": None,
             "base": "https://example.org/raw/abc", "files": {("c.dll", "lib/c.dll", "D" * 64)}}])

    def test_pins_equal_the_runners_script(self):
        scripts = runner_scripts()
        if not scripts:
            self.skipTest("opt-in: set RBENCH_REAL_DATA to a folder that holds a runner's get-runtimes script "
                          "(read only)")
        pins = runtimes.load_pins()
        for path, text in scripts:
            blocks = script_blocks(text)
            for name, item in pins["items"].items():
                with self.subTest(script=os.path.basename(path), item=name):
                    if item.get("url"):
                        same = [block for block in blocks if block["archive"] == item["url"]]
                    else:
                        base = item["base"].rstrip("/")
                        same = [block for block in blocks if (block["base"] or "").rstrip("/") == base
                                and not block["archive"]
                                and any(source == entry["path"] for entry in item["files"]
                                        for _n, source, _s in block["files"])]
                    self.assertEqual(len(same), 1, "the script has no single block for %s" % name)
                    block = same[0]
                    self.assertEqual(block["signer"], item["signer"])
                    self.assertEqual(block["archive_sha256"], (item.get("archive_sha256") or "").upper() or None)
                    self.assertEqual(block["files"], {(entry["name"], entry["path"], entry["sha256"].upper())
                                                      for entry in item["files"]})


@unittest.skipUnless(os.environ.get("RBENCH_LIVE_RUNTIMES") == "1",
                     "downloads the real runtimes (about 350 MB from NuGet and NVIDIA's GitHub); set "
                     "RBENCH_LIVE_RUNTIMES=1 only with the user's yes")
class LiveDownload(unittest.TestCase):
    def test_real_runtimes_install_and_verify(self):
        folder = tempfile.mkdtemp(prefix="rbench-live-runtimes-")
        self.addCleanup(shutil.rmtree, folder, True)
        cfg = {"library_dir": folder}
        previous = fetch.set_transport(None)
        self.addCleanup(fetch.set_transport, previous)
        result = runtimes.install_runtimes(cfg, ["d3d12", "dlss", "streamline"], vendor="nvidia")
        sys.stderr.write("\nredirect chains seen (copy into tests/fixtures/github/chains.json):\n%s\n"
                         % json.dumps({name: entry.get("chains") for name, entry in result.items()}, indent=1))
        self.assertEqual({name: entry["status"] for name, entry in result.items()},
                         {"d3d12": "installed", "dlss": "installed", "streamline": "installed"}, result)
        checked = runtimes.verify_runtimes(cfg, vendor="nvidia")
        self.assertTrue(all(entry["verified"] for entry in checked.values()), checked)

    def test_the_real_further_runtimes_are_what_the_pins_say(self):
        # Also the signature of each D3D12Core.dll, which only Windows can check: python -I tests/test_runtimes.py
        # LiveDownload.test_the_real_further_runtimes_are_what_the_pins_say (about 40 MB each, from NuGet alone).
        folder = tempfile.mkdtemp(prefix="rbench-live-further-")
        self.addCleanup(shutil.rmtree, folder, True)
        self.addCleanup(fetch.set_transport, fetch.set_transport(None))
        for sdk in runtimes.further():
            with self.subTest(sdk=sdk):
                path, _item = runtimes.install_further({"library_dir": folder}, sdk)
                self.assertEqual(inspect_exe.sdk_version_of_runtime(os.path.join(path, "D3D12Core.dll")), sdk)
                self.assertIsNone(runtimes.further_words({"library_dir": folder}, sdk))


if __name__ == "__main__":
    unittest.main()
