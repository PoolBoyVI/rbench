# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""runtimes: the pins equal design 3.6-3.8 file by file and name only the allowed hosts; installs download, unpack,
check and move into place, skip DLSS and Streamline without an NVIDIA card, and leave nothing behind on a failure
or a cancel.

Installs replay constructed answers on the real host names (fetch's replay transport) with constructed files and
pins of the same shape; nothing reaches the network. The graphics vendor is a stub of winutil.gpu_info (WP-D).
One opt-in test downloads the real runtimes into a temporary folder: RBENCH_LIVE_RUNTIMES=1 (about 350 MB, only
with the user's yes)."""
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
from rbench import fetch, runtimes, winutil  # noqa: E402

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
        self.files = {"d3d12": {}, "dlss": {}, "streamline": {}}
        real = runtimes.load_pins()
        for name, item in real["items"].items():
            for entry in item["files"]:
                kind = "MZ" if entry["name"].endswith(".dll") else "text"
                self.files[name][entry["path"]] = ("%s constructed %s %s\n" % (kind, name, entry["path"])).encode() * 50
        self.nupkg = zip_bytes(dict(self.files["d3d12"], **{
            "[Content_Types].xml": b"<Types/>", "microsoft.direct3d.d3d12.nuspec": b"<package/>",
            "build/native/bin/x64/d3d12SDKLayers.dll": b"MZ not wanted"}))
        self.streamline_zip = zip_bytes(dict(self.files["streamline"], **{
            "bin/x64/sl.nis.dll": b"MZ not wanted", "docs/ProgrammingGuide.md": b"not wanted",
            "../outside-but-never-read.txt": b"extract_files reads only the pinned entries"}))
        pins = copy.deepcopy(real)
        for name, item in pins["items"].items():
            item["signer"] = None
            for entry in item["files"]:
                data = self.files[name][entry["path"]]
                entry["sha256"] = sha(data)
                if "bytes" in entry:
                    entry["bytes"] = len(data)
        pins["items"]["d3d12"]["archive_sha256"] = sha(self.nupkg)
        pins["items"]["d3d12"]["archive_bytes"] = len(self.nupkg)
        pins["items"]["streamline"]["archive_sha256"] = sha(self.streamline_zip)
        pins["items"]["streamline"]["archive_bytes"] = len(self.streamline_zip)
        self.pins_path = os.path.join(folder, "pins.json")
        with open(self.pins_path, "w", encoding="utf-8") as handle:
            json.dump(pins, handle)
        self.pins = runtimes.load_pins(self.pins_path)

    def routes(self, replay):
        replay.add_chain(fx.chain("nuget-d3d12"), self.nupkg)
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

    def test_without_paths_module_the_data_root_rule(self):
        try:
            from rbench import paths  # noqa: F401
            self.skipTest("rbench.paths (WP-A) exists: it decides")
        except ImportError:
            pass
        work = os.path.join(tempfile.gettempdir(), "rbench-test-root")
        self.assertEqual(runtimes.library_dir({"work_dir": work}), os.path.join(work, "library"))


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


if __name__ == "__main__":
    unittest.main()
