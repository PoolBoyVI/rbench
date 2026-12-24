# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""pins (packaging/pins.json and an installed bundled.json) and tools/fetch_pinned.py, which downloads and verifies
the pinned release inputs. Every file here is constructed in a temporary folder; downloads go to a server on
127.0.0.1; the signer checks use a copy of this Python's own python.exe (skipped when it carries no signature)."""
import hashlib
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from rbench import fetch, paths, pins, presentmon, vendor, virage  # noqa: E402
import fetch_pinned  # noqa: E402

REPO_PINS = os.path.join(ROOT, "packaging", "pins.json")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def temp_folder(case):
    folder = tempfile.mkdtemp(prefix="rbench-pins-")
    case.addCleanup(shutil.rmtree, folder, True)
    return folder


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    return path


def minimal_pins(**entries):
    """A valid rbench-pins-1 with every entry pending, then `entries` on top."""
    data = {"schema": pins.PINS_SCHEMA}
    for name in pins.ENTRIES:
        data[name] = {"pending": "constructed for a test"}
    data["signing"] = {"publisher": None}
    data["source"] = {"url": None}
    data.update(entries)
    return data


_SIGNED = {}


def signed_python():
    """(path, signer) of this Python's python.exe when it carries a valid Authenticode signature, else None."""
    if "value" not in _SIGNED:
        path = os.path.join(sys.base_prefix, "python.exe")
        found = fetch.signer_of(path) if os.path.isfile(path) else {"status": "missing"}
        _SIGNED["value"] = (path, found["signer"]) if found.get("status") == "valid" and found.get("signer") else None
    return _SIGNED["value"]


class RepositoryPins(unittest.TestCase):
    """The committed packaging/pins.json."""

    @classmethod
    def setUpClass(cls):
        cls.data = pins.read(REPO_PINS)

    def test_valid_and_complete(self):
        self.assertEqual(pins.validate(self.data), [])
        for name in pins.ENTRIES:
            self.assertIn(name, self.data)

    def test_every_url_is_on_its_own_hosts_and_hosts_are_the_publishers(self):
        for name in pins.ENTRIES:
            entry = self.data[name]
            for host in entry.get("hosts") or ():
                self.assertTrue(pins.host_allowed(name, host), "%s: %s" % (name, host))
            if entry.get("url"):
                self.assertTrue(entry["url"].startswith("https://"), name)
                host = entry["url"].split("/")[2]
                self.assertIn(host, entry["hosts"], name)

    def test_pending_pins_are_refused_and_say_why(self):
        pending = pins.pending_entries(self.data)
        # The files that are not on the maintainers' PC (design 8.1) stay pending until recorded.
        for name in ("python_embed", "webview2_nuget", "webview2_bootstrapper", "hook_pack"):
            if self.data[name].get("sha256") is None and not pins.by_signer(name, self.data[name]):
                self.assertIn(name, pending)
        for name, why in pending.items():
            self.assertTrue(why.strip(), name)
            with self.assertRaises(pins.PinPending) as caught:
                pins.require(self.data, name)
            self.assertIn(name, str(caught.exception))
            self.assertEqual(caught.exception.name, name)

    def test_presentmon_pin_is_the_brokers_pin(self):
        entry = pins.require(self.data, "presentmon")
        self.assertEqual(entry["sha256"].lower(), presentmon.PINNED_SHA256.lower())
        self.assertEqual(entry["signer"], "Intel Corporation")
        self.assertTrue(entry["url"].endswith("/" + entry["file"]))

    def test_vise_pin_is_vendors_pin(self):
        entry = self.data["vise"]
        for key in ("version", "url", "sha256", "bytes"):
            self.assertEqual(entry[key], vendor.VISE_PIN[key], key)

    def test_virage_pin_is_complete_and_is_what_the_app_reads(self):
        # Downloaded by the app on the user's request, never by the release build: the app checks the zip, the
        # manifest inside it and every kept file against this entry, so it must hold all of them.
        entry = self.data["virage"]
        self.assertNotIn("virage", pins.FETCHED)
        self.assertNotIn("pending", entry)
        for key in pins.ON_REQUEST["virage"]:
            self.assertTrue(entry.get(key), key)
        found = virage.pin(self.data)
        self.assertEqual(sorted(entry["files"]), sorted(virage.KEPT))
        self.assertEqual(sorted(found["files"]), sorted(virage.KEPT))
        for name, item in entry["files"].items():
            self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$", name)
            self.assertLessEqual(item["bytes"], virage.MEMBER_LIMIT, name)
        self.assertRegex(entry["commit"], r"^[0-9a-f]{40}$")
        self.assertEqual(entry["url"].rsplit("/", 1)[1], entry["file"])
        self.assertEqual(entry["file"], entry["top_folder"] + ".zip")
        self.assertIn("/v%s/" % entry["version"], entry["url"])
        self.assertIn(entry["version"], entry["top_folder"])
        # GPL: the source of exactly this release is pinned beside it, on the same hosts.
        source_zip = entry["source_zip"]
        self.assertRegex(source_zip["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(source_zip["url"].rsplit("/", 1)[0], entry["url"].rsplit("/", 1)[0])
        self.assertEqual(source_zip["url"].rsplit("/", 1)[1], source_zip["file"])
        self.assertIn("GPL-3.0-or-later", entry["licence"])
        self.assertTrue(entry["source"].startswith("https://github.com/"))

    def test_notice_names_the_pinned_virage_release_its_licences_and_its_source(self):
        entry = self.data["virage"]
        with open(os.path.join(ROOT, "NOTICE.md"), encoding="utf-8") as handle:
            notice = handle.read()
        on_request = notice.split("## Downloaded on your request", 1)[1].split("\n## ", 1)[0]
        rows = [line for line in on_request.splitlines() if line.startswith("| VIrage")]
        self.assertEqual(len(rows), 1, rows)
        cells = [cell.strip() for cell in rows[0].strip("|").split("|")]
        self.assertEqual(len(cells), 4, cells)
        self.assertEqual(cells[1], entry["version"])
        self.assertIn(entry["source"], cells[2])
        for words in ("GPL-3.0-or-later", "MIT", "CC BY 4.0", entry["source_zip"]["url"]):
            self.assertIn(words, cells[3])

    def test_programs_name_their_signer(self):
        self.assertEqual(self.data["webview2_bootstrapper"]["signer"], "Microsoft Corporation")
        loader = self.data["webview2_nuget"]["files"]["runtimes/win-x64/native/WebView2Loader.dll"]
        self.assertEqual(loader["signer"], "Microsoft Corporation")
        self.assertRegex(loader["sha256"], r"^[0-9a-f]{64}$")

    def test_hook_pack_waits_for_its_ci_release(self):
        hook = self.data["hook_pack"]
        if hook.get("pending"):
            # Its hashes may be recorded from the draft release; the download address waits for the published one.
            self.assertIsNone(hook.get("url"))
            self.assertIn("SHA256SUMS", hook["pending"])
        self.assertEqual(hook["version"], 1)

    def test_only_the_bootstrapper_is_pinned_by_its_signer_alone(self):
        # Trial release build: the hash recorded the day before no longer fitted, because Microsoft had replaced the
        # file behind its evergreen link.
        boot = self.data["webview2_bootstrapper"]
        self.assertTrue(pins.by_signer("webview2_bootstrapper", boot))
        self.assertEqual(boot["signer"], "Microsoft Corporation")
        self.assertNotIn("sha256", boot)
        self.assertNotIn("webview2_bootstrapper", pins.pending_entries(self.data))
        self.assertIs(pins.require(self.data, "webview2_bootstrapper"), boot)        # no sha256 is asked of it
        self.assertFalse(pins.by_signer("webview2_bootstrapper", dict(boot, signer=None)))
        self.assertFalse(pins.by_signer("presentmon", {"by_signer": True, "signer": "Intel Corporation"}))
        other = dict(self.data, presentmon=dict(self.data["presentmon"], by_signer=True))
        self.assertTrue(any("by_signer" in text for text in pins.validate(other)))

    def test_bootstrapper_pending_text_is_a_way_the_pins_accept(self):
        boot = self.data["webview2_bootstrapper"]
        if boot.get("pending"):
            for words in ("--record webview2_bootstrapper", "--allow-host", "microsoft.com", "hosts"):
                self.assertIn(words, boot["pending"])
        self.assertEqual(pins.REDIRECT_DOMAINS, {"webview2_bootstrapper": ("microsoft.com",)})

    def test_inno_setup_is_pinned_by_version_and_hash(self):
        inno = self.data["inno_setup"]
        self.assertRegex(inno["version"], r"^\d+\.\d+\.\d+$")
        if inno.get("pending"):
            self.assertIsNone(inno.get("sha256"))
            self.assertIn("--check-inno", inno["pending"])
            self.assertIn("inno_setup", pins.pending_entries(self.data))
        else:
            self.assertRegex(inno["sha256"], r"^[0-9a-f]{64}$")

    def test_python_runtime_is_314(self):
        self.assertTrue(self.data["python_embed"]["version"].startswith("3.14."))
        self.assertIn("embed-amd64.zip", self.data["python_embed"]["url"])

    def test_unsigned_and_published_at_the_projects_page(self):
        self.assertIsNone(pins.signing_publisher(self.data))
        # The project's page on GitHub: About, SOURCE.txt and the update check name it.
        self.assertRegex(pins.source_url(self.data), r"^https://github\.com/[A-Za-z0-9-]+/rbench$")


class Validate(unittest.TestCase):
    def test_minimal_pins_are_valid(self):
        self.assertEqual(pins.validate(minimal_pins()), [])

    def test_problems_are_named(self):
        cases = [
            ({"schema": "other"}, "schema"),
            ({"schema": pins.PINS_SCHEMA}, "missing entries"),
            (minimal_pins(presentmon={"url": "https://evil.example.net/a.exe", "hosts": ["evil.example.net"],
                                      "sha256": "a" * 64}), "evil.example.net"),
            (minimal_pins(presentmon={"url": "https://github.com/a/b", "hosts": ["api.nuget.org"],
                                      "sha256": "a" * 64}), "does not list"),
            (minimal_pins(presentmon={"url": "http://github.com/a", "hosts": ["github.com"], "sha256": "a" * 64}),
             "https"),
            (minimal_pins(presentmon={"url": "https://github.com/a", "hosts": ["github.com"], "sha256": "xyz"}),
             "64 hex"),
            (minimal_pins(presentmon={"url": "https://github.com/a", "hosts": ["github.com"], "sha256": "a" * 64,
                                      "bytes": -1}), "bytes"),
            (minimal_pins(presentmon={"url": "https://github.com/a", "hosts": ["github.com"], "sha256": "a" * 64,
                                      "bytes": True}), "bytes"),
            (minimal_pins(hook_pack={"pending": "x", "files": {"../x.dll": {"sha256": "a" * 64}}}), "relative"),
            (minimal_pins(hook_pack={"pending": "x", "files": {"C:x.dll": {"sha256": "a" * 64}}}), "relative"),
            (minimal_pins(presentmon={"pending": "  "}), "why"),
            (minimal_pins(presentmon={"url": "https://github.com/a", "hosts": ["github.com"]}), "presentmon.sha256"),
            (minimal_pins(source={"url": "https://example.com/o/r"}), "source.url"),
            (minimal_pins(signing={"publisher": " "}), "signing.publisher"),
            (minimal_pins(hook_pack={"pending": "x", "version": True}), "hook_pack.version"),
            (minimal_pins(hook_pack={"pending": "x", "source_zip": "nope"}), "source_zip"),
            (minimal_pins(presentmon={"pending": "x", "signer": ""}), "signer"),
            (minimal_pins(virage={"pending": "x", "commit": "abc"}), "virage.commit"),
            (minimal_pins(virage={"pending": "x", "version": "../1"}), "virage.version"),
            (minimal_pins(virage={"pending": "x", "top_folder": "a/b"}), "virage.top_folder"),
            (minimal_pins(virage={"pending": "x", "source_zip": "nope"}), "virage.source_zip"),
            (minimal_pins(virage={"pending": "x", "hosts": ["github.com"],
                                  "source_zip": {"url": "https://example.net/s.zip"}}), "virage.source_zip.url"),
            (minimal_pins(virage={"pending": "x", "files": {"tools/virage.dll": {"sha256": "xyz"}}}), "64 hex"),
            (minimal_pins(virage={"pending": "x", "hosts": ["evil.example.net"]}), "evil.example.net"),
        ]
        for data, word in cases:
            problems = pins.validate(data)
            self.assertTrue(problems, word)
            self.assertIn(word, " ".join(problems), problems)

    def test_a_complete_virage_pin_needs_everything_the_app_checks(self):
        complete = {"version": "9.9.9", "url": "https://github.com/o/v/releases/download/v9.9.9/v.zip",
                    "hosts": ["github.com"], "bytes": 10, "sha256": "a" * 64, "commit": "b" * 40, "top_folder": "v",
                    "files": {name: {"sha256": "c" * 64, "bytes": 1} for name in virage.KEPT}}
        self.assertEqual(pins.validate(minimal_pins(virage=complete)), [])
        self.assertEqual(virage.pin(minimal_pins(virage=complete))["version"], "9.9.9")
        for key in pins.ON_REQUEST["virage"]:
            lacking = {name: value for name, value in complete.items() if name != key}
            problems = pins.validate(minimal_pins(virage=lacking))
            self.assertTrue(any("virage.%s is empty" % key in problem for problem in problems), (key, problems))
        # A pending entry may lack them, and the app then offers no download.
        self.assertEqual(pins.validate(minimal_pins(virage={"pending": "constructed"})), [])
        with self.assertRaises(virage.VirageError):
            virage.pin(minimal_pins(virage={"pending": "constructed"}))
        # An installed rbench reads the entry from bundled.json, where the same rules hold.
        bundled = {"schema": pins.BUNDLED_SCHEMA, "virage": dict(complete, commit="abc")}
        self.assertTrue(any("virage.commit" in problem for problem in pins.validate(bundled)))
        self.assertEqual(pins.validate({"schema": pins.BUNDLED_SCHEMA, "virage": complete}), [])

    def test_completed_bootstrapper_pin_names_its_microsoft_download_host(self):
        # The pin completed the way its pending text says: the redirect host the record named is added to hosts.
        completed = {"name": "Microsoft Edge WebView2 Evergreen bootstrapper", "version": None,
                     "url": "https://go.microsoft.com/fwlink/p/?LinkId=2124703",
                     "hosts": ["go.microsoft.com", "cdn-example.dl.delivery.mp.microsoft.com"],
                     "file": "MicrosoftEdgeWebview2Setup.exe", "bytes": 1234567, "sha256": "e" * 64,
                     "signer": "Microsoft Corporation", "fetched_utc": "2026-12-01T00:00:00Z"}
        self.assertEqual(pins.validate(minimal_pins(webview2_bootstrapper=completed)), [])
        self.assertEqual(pins.require(minimal_pins(webview2_bootstrapper=completed), "webview2_bootstrapper")["sha256"],
                         "e" * 64)
        # the repository's pins.json with that entry still reads (pins.read refused the whole file before)
        folder = temp_folder(self)
        data = pins.read(REPO_PINS)
        data["webview2_bootstrapper"] = completed
        self.assertEqual(pins.read(write_json(os.path.join(folder, "pins.json"), data))["webview2_bootstrapper"]
                         ["hosts"][1], "cdn-example.dl.delivery.mp.microsoft.com")

    def test_redirect_hosts_only_inside_the_publishers_domain_and_only_for_that_entry(self):
        good = "cdn-example.dl.delivery.mp.microsoft.com"
        self.assertTrue(pins.host_allowed("webview2_bootstrapper", good))
        self.assertTrue(pins.host_allowed("webview2_bootstrapper", "Download.Microsoft.com"))
        self.assertTrue(pins.host_allowed("presentmon", "github.com"))
        for host in ("microsoft.com", "microsoft.com.example.net", "evilmicrosoft.com", "cdn..microsoft.com",
                     "*.microsoft.com", "cdn.microsoft.com:443", "cdn.microsoft.com/x", "-cdn.microsoft.com",
                     "", None, "example.net"):
            self.assertFalse(pins.host_allowed("webview2_bootstrapper", host), host)
        for name in ("presentmon", "python_embed", "webview2_nuget", "hook_pack", "vise", "virage"):
            self.assertFalse(pins.host_allowed(name, good), name)
        problems = pins.validate(minimal_pins(presentmon={"pending": "x", "hosts": ["github.com", good]}))
        self.assertTrue(any(good in problem for problem in problems), problems)
        problems = pins.validate(minimal_pins(webview2_bootstrapper={"pending": "x",
                                                                     "hosts": ["microsoft.com.example.net"]}))
        self.assertTrue(any("inside microsoft.com" in problem for problem in problems), problems)

    def test_a_complete_inno_setup_pin_needs_version_and_sha256(self):
        self.assertEqual(pins.validate(minimal_pins(inno_setup={"version": "6.7.1", "sha256": "f" * 64})), [])
        for entry, word in (({"version": "6.7.1", "sha256": None}, "inno_setup.sha256 is empty"),
                            ({"sha256": "f" * 64}, "inno_setup.version is empty")):
            problems = pins.validate(minimal_pins(inno_setup=entry))
            self.assertTrue(any(word in problem for problem in problems), problems)
        with self.assertRaises(pins.PinPending):
            pins.require(minimal_pins(), "inno_setup", pins.CHECKED["inno_setup"])

    def test_bundled_file_may_leave_entries_out(self):
        self.assertEqual(pins.validate({"schema": pins.BUNDLED_SCHEMA, "presentmon": {"sha256": "b" * 64}}), [])


class RequireAndLoad(unittest.TestCase):
    def test_require(self):
        data = minimal_pins(presentmon={"url": "https://github.com/a", "hosts": ["github.com"], "sha256": "c" * 64})
        self.assertEqual(pins.require(data, "presentmon")["sha256"], "c" * 64)
        with self.assertRaises(pins.PinPending):
            pins.require(data, "python_embed")
        with self.assertRaises(pins.PinPending) as caught:
            pins.require({"x": {"url": "https://github.com/a"}}, "x")
        self.assertIn("sha256 is not recorded", str(caught.exception))
        with self.assertRaises(pins.PinPending):
            pins.require({"x": {"url": "https://github.com/a", "sha256": "short"}}, "x")
        with self.assertRaises(pins.PinError) as caught:
            pins.require(data, "nothing")
        self.assertNotIsInstance(caught.exception, pins.PinPending)

    def test_publisher_and_source(self):
        data = minimal_pins(signing={"publisher": " The rbench contributors "},
                            source={"url": "https://github.com/example/rbench"})
        self.assertEqual(pins.signing_publisher(data), "The rbench contributors")
        self.assertEqual(pins.source_url(data), "https://github.com/example/rbench")
        self.assertIsNone(pins.source_url({"source": {"url": "https://github.com/x"}}))

    def test_load_prefers_the_installed_bundled_file(self):
        folder = temp_folder(self)
        os.makedirs(os.path.join(folder, "app"))
        bundled = write_json(os.path.join(folder, "app", "bundled.json"),
                             {"schema": pins.BUNDLED_SCHEMA, "presentmon": {"version": "9.9.9"}})
        launcher = os.path.join(folder, "rbench.exe")
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: launcher}):
            self.assertEqual(pins.bundled_path(), bundled)
            self.assertEqual(pins.load()["presentmon"]["version"], "9.9.9")
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: ""}):
            self.assertIsNone(pins.bundled_path())
            self.assertEqual(pins.load()["schema"], pins.PINS_SCHEMA)     # this checkout's packaging/pins.json

    def test_load_raises_on_a_malformed_file(self):
        folder = temp_folder(self)
        path = os.path.join(folder, "pins.json")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        with self.assertRaises(pins.PinError):
            pins.load(path)
        write_json(path, {"schema": pins.PINS_SCHEMA})
        with self.assertRaises(pins.PinError) as caught:
            pins.load(path)
        self.assertIn("missing entries", str(caught.exception))
        with self.assertRaises(pins.PinError):
            pins.load(os.path.join(folder, "absent.json"))

    def test_is_pending(self):
        self.assertTrue(pins.is_pending({"pending": "why"}))
        self.assertTrue(pins.is_pending({"sha256": None}))
        self.assertTrue(pins.is_pending(None))
        self.assertFalse(pins.is_pending({"sha256": "d" * 64}))
        self.assertFalse(pins.is_pending({"publisher": None}))


# ---------------------------------------------------------------- tools/fetch_pinned.py

class _Server:
    """A file server on 127.0.0.1 that records every path asked for."""

    def __init__(self, files):
        self.files = files
        self.asked = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append(self.path)
                body = outer.files.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def url(self, path):
        return "http://%s%s" % (self.host, path)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def nupkg(loader, licence):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("runtimes/win-x64/native/WebView2Loader.dll", loader)
        archive.writestr("runtimes/win-x86/native/WebView2Loader.dll", b"x86 loader, not wanted")
        archive.writestr("LICENSE.txt", licence)
    return buffer.getvalue()


def hook_zip(files, version=1, manifest_files=None):
    buffer = io.BytesIO()
    listed = {name: {"sha256": sha(data), "bytes": len(data)} for name, data in files.items()}
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
        archive.writestr("hook-pack.json", json.dumps({"schema": "rbench-hookpack-1", "version": version,
                                                       "files": manifest_files or listed, "toolchain": None}))
    return buffer.getvalue(), listed


class FetchPinned(unittest.TestCase):
    def setUp(self):
        self.folder = temp_folder(self)
        self.out = os.path.join(self.folder, "out")
        self.source = os.path.join(self.folder, "source")
        os.makedirs(self.source)

    def run_main(self, argv):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = fetch_pinned.main(argv)
        return code, buffer.getvalue()

    def put(self, name, data):
        with open(os.path.join(self.source, name), "wb") as handle:
            handle.write(data)

    def pins_file(self, **entries):
        return write_json(os.path.join(self.folder, "pins.json"), minimal_pins(**entries))

    def test_pending_pins_are_refused_before_any_download(self):
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file()])
        self.assertEqual(code, fetch_pinned.EXIT_PENDING)
        for name in pins.FETCHED:
            self.assertIn("the pin %s is pending" % name, text)
        self.assertEqual(os.listdir(self.out), [])

    def test_the_repository_pins_refuse_a_release_while_pending(self):
        # A copy of packaging/pins.json with python_embed pending again, as it was until its sha256 was recorded
        # (the file itself is complete now, and a run against it would download from python.org). Asked for alone
        # or with the whole release, the pending pin is refused and named, and no download is started, of the
        # complete pins either.
        data = pins.read(REPO_PINS)
        data["python_embed"] = dict(data["python_embed"], sha256=None, bytes=None, pending="constructed for a test")
        path = write_json(os.path.join(self.folder, "pins.json"), data)
        with mock.patch.object(fetch, "download", side_effect=AssertionError("a download was started")) as download:
            for only in (["--only", "python_embed"], []):
                code, text = self.run_main(["--out", self.out, "--pins", path] + only)
                self.assertEqual(code, fetch_pinned.EXIT_PENDING, text)
                self.assertIn("the pin python_embed is pending (constructed for a test)", text)
        download.assert_not_called()
        self.assertEqual(os.listdir(self.out), [])

    def test_unknown_entry_is_a_usage_error(self):
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(), "--only", "game"])
        self.assertEqual(code, fetch_pinned.EXIT_PENDING)
        self.assertIn("unknown entries game", text)

    def test_what_the_app_downloads_on_request_is_not_fetched_for_a_release(self):
        # vise and virage are never bundled: the release build downloads neither, and says so when asked.
        for name in ("vise", "virage"):
            self.assertIn(name, pins.ENTRIES)
            self.assertNotIn(name, pins.FETCHED)
            code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(), "--only", name])
            self.assertEqual(code, fetch_pinned.EXIT_PENDING, name)
            self.assertIn("unknown entries %s" % name, text)
            code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(), "--record", name])
            self.assertEqual(code, fetch_pinned.EXIT_PENDING, name)
        self.assertEqual(os.listdir(self.out), [])

    def test_from_folder_verifies_size_and_hash_and_writes_fetched_json(self):
        data = b"constructed PresentMon stand-in" * 10
        self.put("PresentMon-x.exe", data)
        entry = {"version": "1", "url": "https://github.com/o/r/releases/download/v1/PresentMon-x.exe",
                 "hosts": ["github.com"], "file": "PresentMon-x.exe", "bytes": len(data), "sha256": sha(data)}
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(presentmon=entry),
                                    "--only", "presentmon", "--from", self.source])
        self.assertEqual(code, 0, text)
        with open(os.path.join(self.out, "fetched.json"), encoding="utf-8") as handle:
            fetched = json.load(handle)
        self.assertEqual(fetched["schema"], fetch_pinned.FETCHED_SCHEMA)
        record = fetched["entries"]["presentmon"]
        self.assertEqual((record["sha256"], record["bytes"]), (sha(data), len(data)))
        self.assertTrue(os.path.isfile(os.path.join(self.out, "PresentMon-x.exe")))

    def test_a_changed_file_fails_and_is_named(self):
        data = b"constructed file"
        self.put("PresentMon-x.exe", data + b"!")
        entry = {"version": "1", "url": "https://github.com/o/r/a/PresentMon-x.exe", "hosts": ["github.com"],
                 "file": "PresentMon-x.exe", "sha256": sha(data)}
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(presentmon=entry),
                                    "--only", "presentmon", "--from", self.source])
        self.assertEqual(code, fetch_pinned.EXIT_FAILED)
        self.assertIn("presentmon: FAILED", text)
        self.assertIn("sha256", text)

    def test_signer_is_checked(self):
        found = signed_python()
        if found is None:
            self.skipTest("this Python's python.exe carries no Authenticode signature")
        path, signer = found
        with open(path, "rb") as handle:
            data = handle.read()
        self.put("python-copy.exe", data)
        entry = {"version": "1", "url": "https://github.com/o/r/a/python-copy.exe", "hosts": ["github.com"],
                 "file": "python-copy.exe", "sha256": sha(data), "signer": signer}
        pins_path = self.pins_file(presentmon=entry)
        code, text = self.run_main(["--out", self.out, "--pins", pins_path, "--only", "presentmon",
                                    "--from", self.source])
        self.assertEqual(code, 0, text)
        self.assertIn("signed by %s" % signer, text)
        entry["signer"] = "Someone Else"
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(presentmon=entry),
                                    "--only", "presentmon", "--from", self.source])
        self.assertEqual(code, fetch_pinned.EXIT_FAILED)
        self.assertIn("'Someone Else'", text)

    def test_unsigned_file_with_a_pinned_signer_fails(self):
        data = b"MZ not really signed"
        self.put("tool.exe", data)
        entry = {"version": "1", "url": "https://github.com/o/r/a/tool.exe", "hosts": ["github.com"],
                 "file": "tool.exe", "sha256": sha(data), "signer": "Intel Corporation"}
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(presentmon=entry),
                                    "--only", "presentmon", "--from", self.source])
        self.assertEqual(code, fetch_pinned.EXIT_FAILED)
        self.assertIn("Authenticode", text)

    def test_nuget_package_inner_files_and_licence(self):
        loader, licence = b"constructed loader", b"constructed licence text"
        package = nupkg(loader, licence)
        self.put("microsoft.web.webview2.1.0.0.nupkg", package)
        entry = {"version": "1.0.0", "url": "https://api.nuget.org/v3-flatcontainer/x/microsoft.web.webview2.1.0.0.nupkg",
                 "hosts": ["api.nuget.org"], "file": "microsoft.web.webview2.1.0.0.nupkg", "sha256": sha(package),
                 "bytes": len(package), "licence_file": "LICENSE.txt",
                 "files": {"runtimes/win-x64/native/WebView2Loader.dll": {"sha256": sha(loader),
                                                                          "bytes": len(loader)}}}
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(webview2_nuget=entry),
                                    "--only", "webview2_nuget", "--from", self.source])
        self.assertEqual(code, 0, text)
        with open(os.path.join(self.out, "fetched.json"), encoding="utf-8") as handle:
            record = json.load(handle)["entries"]["webview2_nuget"]
        inner = record["inner"]["runtimes/win-x64/native/WebView2Loader.dll"]
        with open(inner["path"], "rb") as handle:
            self.assertEqual(handle.read(), loader)
        with open(record["licence_path"], "rb") as handle:
            self.assertEqual(handle.read(), licence)
        # the loader inside differs from its pin: refused, named
        entry["files"]["runtimes/win-x64/native/WebView2Loader.dll"]["sha256"] = sha(b"other")
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(webview2_nuget=entry),
                                    "--only", "webview2_nuget", "--from", self.source])
        self.assertEqual(code, fetch_pinned.EXIT_FAILED)
        self.assertIn("WebView2Loader.dll", text)

    def test_hook_pack_members_and_manifest(self):
        files = {"shvi_core.dll": b"core", "plugins/benchmark_flyover.asi": b"plugin", "NOTICE.md": b"notice"}
        package, listed = hook_zip(files)
        self.put("hook-pack-1.zip", package)
        source = b"constructed source zip"
        self.put("hook-pack-1-source.zip", source)
        entry = {"version": 1, "url": "https://github.com/o/hook/releases/download/hook-pack-1/hook-pack-1.zip",
                 "hosts": ["github.com"], "file": "hook-pack-1.zip", "sha256": sha(package), "files": listed,
                 "source_zip": {"file": "hook-pack-1-source.zip", "sha256": sha(source),
                                "url": "https://github.com/o/hook/releases/download/hook-pack-1/hook-pack-1-source.zip"}}
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(hook_pack=entry),
                                    "--only", "hook_pack", "--from", self.source])
        self.assertEqual(code, 0, text)
        with open(os.path.join(self.out, "fetched.json"), encoding="utf-8") as handle:
            record = json.load(handle)["entries"]["hook_pack"]
        self.assertEqual(record["source_zip"]["sha256"], sha(source))
        # a pinned member that differs from the zip's
        changed = dict(listed)
        changed["shvi_core.dll"] = {"sha256": sha(b"other core"), "bytes": 10}
        entry["files"] = changed
        code, text = self.run_main(["--out", self.out, "--pins", self.pins_file(hook_pack=entry),
                                    "--only", "hook_pack", "--from", self.source])
        self.assertEqual(code, fetch_pinned.EXIT_FAILED)
        self.assertIn("shvi_core.dll", text)

    def test_hook_pack_whose_own_manifest_differs_is_refused(self):
        files = {"shvi_core.dll": b"core"}
        _, listed = hook_zip(files)
        package, _ = hook_zip(files, manifest_files={"shvi_core.dll": {"sha256": sha(b"x"), "bytes": 1}})
        self.put("hook-pack-1.zip", package)
        entry = {"version": 1, "url": "https://github.com/o/h/releases/download/hook-pack-1/hook-pack-1.zip",
                 "hosts": ["github.com"], "file": "hook-pack-1.zip", "sha256": sha(package), "files": listed}
        with self.assertRaises(fetch_pinned.CheckFailed) as caught:
            fetch_pinned.fetch_entry("hook_pack", entry, self.out, self.source)
        self.assertIn("hook-pack.json", str(caught.exception))

    def test_record_refuses_a_host_the_pin_could_not_name_before_any_download(self):
        server = _Server({"/boot.exe": b"never asked"})
        self.addCleanup(server.close)
        entry = {"url": server.url("/boot.exe"), "hosts": [server.host], "file": "boot.exe"}
        path = self.pins_file()
        data = pins.read(path)
        data["webview2_bootstrapper"] = dict(data["webview2_bootstrapper"], **entry)
        with self.assertRaises(fetch_pinned.CheckFailed) as caught:
            fetch_pinned.record_entry("webview2_bootstrapper", data["webview2_bootstrapper"], self.out,
                                      ["cdn.example.net"])
        self.assertIn("cdn.example.net", str(caught.exception))
        self.assertIn("microsoft.com", str(caught.exception))
        self.assertEqual(server.asked, [])
        code, text = self.run_main(["--out", self.out, "--pins", path, "--record", "webview2_bootstrapper",
                                    "--allow-host", "microsoft.com.example.net"])
        self.assertEqual(code, fetch_pinned.EXIT_FAILED)
        self.assertIn("may only name", text)
        self.assertEqual(server.asked, [])

    def test_record_prints_the_hosts_to_pin(self):
        data = b"constructed bootstrapper stand-in" * 50
        server = _Server({"/boot.exe": data})
        self.addCleanup(server.close)
        os.makedirs(self.out)
        entry = {"url": server.url("/boot.exe"), "hosts": [server.host], "file": "MicrosoftEdgeWebview2Setup.exe"}
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            values = fetch_pinned.record_entry("webview2_bootstrapper", entry, self.out,
                                               ["cdn-example.dl.delivery.mp.microsoft.com"])
        self.assertEqual((values["sha256"], values["bytes"]), (sha(data), len(data)))
        self.assertEqual(values["hosts"], [server.host])
        self.assertRegex(values["fetched_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(json.loads(buffer.getvalue())["webview2_bootstrapper"]["sha256"], sha(data))

    def test_download_through_the_pins_hosts_only(self):
        data = b"served bytes" * 100
        server = _Server({"/files/tool.exe": data})
        self.addCleanup(server.close)
        os.makedirs(self.out)
        entry = {"url": server.url("/files/tool.exe"), "file": "tool.exe", "sha256": sha(data),
                 "bytes": len(data)}
        record = fetch_pinned.obtain("presentmon", entry, self.out, hosts=[server.host])
        self.assertEqual(record["sha256"], sha(data))
        self.assertEqual(server.asked, ["/files/tool.exe"])
        # the same file through hosts that do not include the server: refused, nothing asked
        with self.assertRaises(fetch.FetchError):
            fetch_pinned.obtain("presentmon", entry, self.out, hosts=["github.com"])
        self.assertEqual(server.asked, ["/files/tool.exe"])
        # a hash mismatch leaves no file behind
        bad = dict(entry, sha256=sha(b"other"))
        with self.assertRaises(fetch.FetchError):
            fetch_pinned.obtain("presentmon", bad, self.out, hosts=[server.host])
        self.assertFalse(os.path.exists(os.path.join(self.out, "tool.exe")))


if __name__ == "__main__":
    unittest.main()
