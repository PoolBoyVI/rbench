# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""updates: the update check (only the release page's redirect and the release's rbench-latest.json, from a local
test server on 127.0.0.1) and the in-app update: refused while no release signer is pinned (nothing downloaded,
nothing started); with a signer pinned, the installer is held open without write or delete sharing from the check
to the start, and a file whose signer, size or hash differs is refused and never started.

The signed installer stand-in is a copy of this Python's own python.exe (its Authenticode signer becomes the pinned
publisher; the signer tests skip when it carries no signature). The real start test starts a hidden copy of cmd.exe
that writes one marker file into the test's temporary folder."""
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from rbench import fetch, pins, updates  # noqa: E402

PROJECT = "/o/rbench"
NEW = "0.3.0"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def temp_folder(case):
    folder = tempfile.mkdtemp(prefix="rbench-updates-")
    case.addCleanup(shutil.rmtree, folder, True)
    return folder


def pins_data(publisher=None, source=None):
    data = {"schema": pins.PINS_SCHEMA, "signing": {"publisher": publisher}, "source": {"url": source}}
    for name in pins.ENTRIES:
        data.setdefault(name, {"pending": "constructed"})
    return data


_SIGNED = {}


def signed_python():
    """(bytes, signer) of this Python's python.exe when validly signed, else None."""
    if "value" not in _SIGNED:
        path = os.path.join(sys.base_prefix, "python.exe")
        found = fetch.signer_of(path) if os.path.isfile(path) else {"status": "missing"}
        value = None
        if found.get("status") == "valid" and found.get("signer"):
            with open(path, "rb") as handle:
                value = (handle.read(), found["signer"])
        _SIGNED["value"] = value
    return _SIGNED["value"]


class ReleaseServer:
    """GitHub's release pages as far as rbench uses them, on 127.0.0.1; records every path asked for."""

    def __init__(self, latest=NEW, manifest=None, installer=b"", latest_status=302, location=None):
        self.asked = []
        self.routes = {}
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.asked.append(self.path)
                status, headers, body = outer.routes.get(self.path, (404, {}, b""))
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host = "127.0.0.1:%d" % self.httpd.server_address[1]
        self.base = "http://%s%s" % (self.host, PROJECT)
        tag = "v" + latest
        target = location or "%s/releases/tag/%s" % (PROJECT, tag)
        self.routes[PROJECT + "/releases/latest"] = (latest_status, {"Location": target}, b"")
        self.installer = installer
        name = "rbench-%s-setup.exe" % latest
        if manifest is None:
            manifest = {"schema": updates.MANIFEST_SCHEMA, "version": latest, "installer": name,
                        "sha256": sha(installer), "size": len(installer),
                        "notes_url": self.base + "/releases/tag/" + tag}
        body = manifest if isinstance(manifest, bytes) else json.dumps(manifest).encode("utf-8")
        self.routes["%s/releases/download/%s/%s" % (PROJECT, tag, updates.MANIFEST_NAME)] = (200, {}, body)
        self.routes["%s/releases/download/%s/%s" % (PROJECT, tag, name)] = (200, {}, installer)
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class _Base(unittest.TestCase):
    def setUp(self):
        updates.forget()
        self.addCleanup(updates.forget)

    def server(self, **options):
        server = ReleaseServer(**options)
        self.addCleanup(server.close)
        return server


class Check(_Base):
    def test_newer_release_asks_the_redirect_and_the_manifest_only(self):
        server = self.server(installer=b"setup bytes")
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        self.assertTrue(found["available"], found)
        self.assertEqual(found["version"], NEW)
        self.assertEqual(found["notes_url"], server.base + "/releases/tag/v" + NEW)
        self.assertEqual(found["installer"]["url"],
                         server.base + "/releases/download/v%s/rbench-%s-setup.exe" % (NEW, NEW))
        self.assertEqual(found["installer"]["sha256"], sha(b"setup bytes"))
        self.assertFalse(found["in_app"])                         # no signer pinned: the release page only
        self.assertIn("release page", found["detail"])
        # exactly two requests; the redirect was read, not followed; no installer download
        self.assertEqual(server.asked, [PROJECT + "/releases/latest",
                                        PROJECT + "/releases/download/v%s/rbench-latest.json" % NEW])

    def test_the_answer_has_the_fields_the_api_uses(self):
        server = self.server(installer=b"x")
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        for key in ("available", "version", "notes_url", "installer", "in_app", "detail", "current"):
            self.assertIn(key, found)

    def test_in_app_only_with_a_pinned_signer(self):
        server = self.server(installer=b"x")
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data(publisher="The Publisher"))
        self.assertTrue(found["in_app"])

    def test_same_or_older_asks_only_the_redirect(self):
        server = self.server(installer=b"x")
        for current in (NEW, "0.4.0", "v1.0.0"):
            server.asked.clear()
            found = updates.check(current, force=True, base=server.base, data=pins_data())
            self.assertFalse(found["available"], current)
            self.assertEqual(server.asked, [PROJECT + "/releases/latest"])
            # Live: a build newer than every published release was told that it "is the newest release".
            if updates.parse_version(current) == updates.parse_version(NEW):
                self.assertEqual(found["detail"], "rbench %s is the newest release" % NEW)
            else:
                self.assertIn("nothing newer is published (the newest release is %s" % NEW, found["detail"])

    def test_once_a_day_unless_forced(self):
        server = self.server(installer=b"x")
        first = updates.check("0.2.0", base=server.base, data=pins_data())
        asked = len(server.asked)
        second = updates.check("0.2.0", base=server.base, data=pins_data())
        self.assertEqual(len(server.asked), asked)
        self.assertEqual(first["version"], second["version"])
        updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        self.assertGreater(len(server.asked), asked)

    def test_no_project_page_means_no_check(self):
        found = updates.check("0.2.0", force=True, data=pins_data())
        self.assertFalse(found["available"])
        self.assertIn("names no release page", found["detail"])

    def test_redirect_to_another_project_is_refused(self):
        server = self.server(installer=b"x", location="/someone/else/releases/tag/v9.9.9")
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        self.assertFalse(found["available"])
        self.assertIn("not to a release of this project", found["detail"])
        self.assertEqual(server.asked, [PROJECT + "/releases/latest"])

    def test_no_redirect_no_release(self):
        server = self.server(installer=b"x", latest_status=200)
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        self.assertFalse(found["available"])
        self.assertIn("answered 200", found["detail"])

    def test_tag_that_is_not_a_version(self):
        server = self.server(installer=b"x", location=PROJECT + "/releases/tag/nightly")
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        self.assertFalse(found["available"])
        self.assertIn("not a version", found["detail"])

    def test_bad_manifests_are_no_update(self):
        name = "rbench-%s-setup.exe" % NEW
        good = {"schema": updates.MANIFEST_SCHEMA, "version": NEW, "installer": name, "sha256": "a" * 64,
                "size": 10}
        cases = [
            (dict(good, version="0.3.1"), "names version"),
            (dict(good, installer="https://evil.example.net/" + name), "outside the release"),
            (dict(good, installer="setup.exe"), "not rbench-<version>-setup.exe"),
            (dict(good, installer="rbench-0.3.1-setup.exe"), "differ"),
            (dict(good, sha256="xyz"), "sha256"),
            (dict(good, size=0), "size"),
            (dict(good, size=True), "size"),
            (dict(good, schema="other-1"), "schema"),
            (b"not json", "not JSON"),
            ([1, 2], "not a JSON object"),
        ]
        for manifest, words in cases:
            updates.forget()
            server = self.server(installer=b"x", manifest=manifest)
            found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
            self.assertFalse(found["available"], manifest)
            self.assertIn(words, found["detail"], manifest)
            self.assertFalse(any(path.endswith(".exe") for path in server.asked))

    def test_notes_outside_the_project_are_replaced_by_the_tag_page(self):
        server = self.server(installer=b"x", manifest={
            "version": NEW, "installer": "rbench-%s-setup.exe" % NEW, "sha256": sha(b"x"), "size": 1,
            "notes_url": "https://evil.example.net/notes"})
        found = updates.check("0.2.0", force=True, base=server.base, data=pins_data())
        self.assertEqual(found["notes_url"], server.base + "/releases/tag/v" + NEW)

    def test_a_notes_address_that_settings_cannot_keep_is_replaced_by_the_tag_page(self):
        # The address is kept in settings.json, where rbench 0.4.0 reads %NAME% as a variable of Windows and refuses
        # the file when there is none of that name.
        for rest in ("tag/v0.3.0%E2%9C%85", "tag/v0.3.0 beta", "tag/v0.3.0\u2705", "", "../../other/tag/v0.3.0"):
            with self.subTest(rest=rest):
                server = self.server(installer=b"x")
                good = "%s/releases/tag/v%s" % (server.base, NEW)
                path = "%s/releases/download/v%s/%s" % (PROJECT, NEW, updates.MANIFEST_NAME)
                manifest = dict(json.loads(server.routes[path][2]), notes_url=server.base + "/releases/" + rest)
                server.routes[path] = (200, {}, json.dumps(manifest).encode("utf-8"))
                self.assertEqual(updates.read_manifest(server.base, "v" + NEW)["notes_url"], good)

    def test_what_an_earlier_check_found_holds_until_it_is_installed(self):
        project = "https://github.com/example/rbench"
        page = project + "/releases/tag/v" + NEW
        signed = pins_data(publisher="The Publisher", source=project)
        found = updates.kept_answer(NEW, page, "0.2.0", data=signed)
        self.assertEqual({key: found[key] for key in ("available", "version", "notes_url", "installer", "in_app")},
                         {"available": True, "version": NEW, "notes_url": page, "installer": None, "in_app": False})
        self.assertEqual(set(found), set(updates.check("0.2.0", force=True, data=pins_data())),
                         "the fields of a check's answer")
        self.assertIsNone(found["checked_utc"], "nothing was asked now")
        for current in (NEW, "v" + NEW, "9.0.0", "", None):
            self.assertIsNone(updates.kept_answer(NEW, page, current, data=signed), current)
        self.assertIsNone(updates.kept_answer(NEW, page, "0.2.0", data=pins_data()), "a build that names no project")

    def test_a_kept_value_that_no_check_would_have_kept_is_no_answer(self):
        project = "https://github.com/example/rbench"
        page = project + "/releases/tag/v" + NEW
        data = pins_data(source=project)
        for version in (None, "", "soon", "0.3", 3, True, [NEW], {"version": NEW}, NEW + "-rc1"):
            self.assertIsNone(updates.kept_answer(version, page, "0.2.0", data=data), version)
        for address in (None, "", 5, [page], {"url": page}, "javascript:alert(1)", page.replace("https", "http"),
                        "https://github.com/someone/else/releases/tag/v" + NEW, "https://evil.example.net/" + page,
                        project + ".evil.example.net/releases/tag/v" + NEW, project, project + "/releases/",
                        project + "/releases/../../../evil/thing/releases/tag/v" + NEW, project + "/releases/tag/..",
                        project + "/releases/./tag/v" + NEW,
                        page + "%HOME%", page + "\ud800", page + "\nx", " " + page):
            self.assertIsNone(updates.kept_answer(NEW, address, "0.2.0", data=data), repr(address))

    def test_no_api_and_no_other_host(self):
        with open(updates.__file__, encoding="utf-8") as handle:
            source = handle.read()
        self.assertNotIn("api.github.com", source)
        self.assertEqual(updates.CHECK_HOSTS, ("github.com",))

    def test_versions(self):
        self.assertEqual(updates.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updates.parse_version("0.10.0"), (0, 10, 0))
        for bad in ("1.2", "v1.2.3-rc1", "", None, "latest"):
            self.assertIsNone(updates.parse_version(bad))

    def test_make_manifest_round_trip(self):
        folder = temp_folder(self)
        path = os.path.join(folder, "rbench-%s-setup.exe" % NEW)
        with open(path, "wb") as handle:
            handle.write(b"constructed setup")
        manifest = updates.make_manifest(path, "https://github.com/example/rbench", NEW)
        self.assertEqual(manifest["notes_url"], "https://github.com/example/rbench/releases/tag/v" + NEW)
        server = self.server(installer=b"constructed setup", manifest=manifest)
        found = updates.read_manifest(server.base, "v" + NEW)
        self.assertEqual((found["installer"]["sha256"], found["installer"]["size"]),
                         (sha(b"constructed setup"), len(b"constructed setup")))
        with self.assertRaises(ValueError):
            updates.make_manifest(path, "https://github.com/example/rbench", "0.3.1")
        with self.assertRaises(ValueError):
            updates.make_manifest(path, None, NEW)


class InstallUpdate(_Base):
    def setUp(self):
        _Base.setUp(self)
        self.folder = temp_folder(self)
        self.started = []
        self.exits = []
        updates.set_exit_hook(lambda: self.exits.append(True))
        self.addCleanup(updates.set_exit_hook, None)

    def signed(self):
        found = signed_python()
        if found is None:
            self.skipTest("this Python's python.exe carries no Authenticode signature")
        return found

    def found_for(self, server, data):
        found = updates.check("0.2.0", force=True, base=server.base, data=data)
        self.assertTrue(found["available"], found)
        return found

    def install(self, found, data, server, **options):
        options.setdefault("starter", self.fake_start)
        return updates.install_update(found, data=data, folder=self.folder, hosts=(server.host,), **options)

    def fake_start(self, held):
        """The start, as tests see it: the file is held, nobody can change, rename or delete it, readers can."""
        path = held.path
        self.assertIsNotNone(held.handle)
        with self.assertRaises(OSError):
            open(path, "r+b").close()
        with self.assertRaises(OSError):
            os.rename(path, path + ".moved")
        with self.assertRaises(OSError):
            os.remove(path)
        with open(path, "rb") as reader:
            self.assertEqual(sha(reader.read()), held.sha256())
        self.assertEqual(os.path.normcase(held.final_path()), os.path.normcase(os.path.realpath(path)))
        self.started.append(path)
        return {"pid": 4242, "path": path}

    def downloads(self, server):
        return [path for path in server.asked if path.endswith(".exe")]

    def test_unsigned_releases_download_and_start_nothing(self):
        server = self.server(installer=b"constructed setup")
        data = pins_data()
        found = self.found_for(server, data)
        with self.assertRaises(updates.UpdateRefused) as caught:
            self.install(found, data, server)
        self.assertIn("not signed yet", str(caught.exception))
        self.assertIn("nothing was downloaded", str(caught.exception))
        self.assertEqual(self.downloads(server), [])
        self.assertEqual(os.listdir(self.folder), [])
        self.assertEqual(self.started, [])
        self.assertEqual(self.exits, [])

    def test_signed_installer_is_held_checked_and_started(self):
        installer, signer = self.signed()
        server = self.server(installer=installer)
        data = pins_data(publisher=signer)
        found = self.found_for(server, data)
        result = self.install(found, data, server)
        self.assertTrue(result["started"])
        self.assertEqual(result["pid"], 4242)
        self.assertEqual(result["version"], NEW)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.exits, [True])
        self.assertEqual(len(self.downloads(server)), 1)
        # after the start the handle is closed: the file can be removed again
        os.remove(self.started[0])

    def test_a_different_signer_is_refused_and_not_started(self):
        installer, _ = self.signed()
        server = self.server(installer=installer)
        data = pins_data(publisher="Someone Else")
        found = self.found_for(server, data)
        with self.assertRaises(updates.UpdateRefused) as caught:
            self.install(found, data, server)
        self.assertIn("'Someone Else'", str(caught.exception))
        self.assertEqual(self.started, [])
        self.assertEqual(self.exits, [])
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_file_changed_after_the_download_is_refused(self):
        installer, signer = self.signed()
        server = self.server(installer=installer)
        data = pins_data(publisher=signer)
        found = self.found_for(server, data)

        def replace(path):
            with open(path, "r+b") as handle:
                handle.seek(len(installer) // 2)
                handle.write(b"\0changed\0")

        with self.assertRaises(updates.UpdateRefused) as caught:
            self.install(found, data, server, after_download=replace)
        self.assertIn("sha256", str(caught.exception))
        self.assertEqual(self.started, [])
        self.assertEqual(os.listdir(self.folder), [])

    def test_an_unsigned_file_is_refused(self):
        installer = b"MZ" + b"\0" * 4000
        server = self.server(installer=installer)
        data = pins_data(publisher="The Publisher")
        found = self.found_for(server, data)
        with self.assertRaises(updates.UpdateRefused) as caught:
            self.install(found, data, server)
        self.assertIn("signature is unsigned", str(caught.exception))
        self.assertEqual(self.started, [])
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_download_whose_hash_differs_is_not_kept(self):
        installer = b"constructed setup"
        manifest = {"version": NEW, "installer": "rbench-%s-setup.exe" % NEW, "sha256": sha(b"another file"),
                    "size": len(installer)}
        server = self.server(installer=installer, manifest=manifest)
        data = pins_data(publisher="The Publisher")
        found = self.found_for(server, data)
        with self.assertRaises(fetch.FetchError):
            self.install(found, data, server)
        self.assertEqual(self.started, [])
        self.assertEqual(os.listdir(self.folder), [])

    def test_only_downloads_of_this_project(self):
        server = self.server(installer=b"x")
        data = pins_data(publisher="The Publisher", source="https://github.com/example/rbench")
        found = self.found_for(server, data)
        with self.assertRaises(updates.UpdateRefused) as caught:
            updates.install_update(found, data=data, folder=self.folder, starter=self.fake_start)
        self.assertIn("not a release download of this project", str(caught.exception))
        self.assertEqual(self.downloads(server), [])

    def test_nothing_available_nothing_done(self):
        with self.assertRaises(updates.UpdateRefused):
            updates.install_update({"available": False}, data=pins_data(publisher="P"), folder=self.folder,
                                   starter=self.fake_start)
        self.assertEqual(self.started, [])


class HeldStart(_Base):
    def test_start_held_starts_the_held_file(self):
        system = os.environ.get("SystemRoot") or os.environ.get("windir")
        source = os.path.join(system or "", "System32", "cmd.exe")
        if not os.path.isfile(source):
            self.skipTest("no cmd.exe on this system")
        folder = temp_folder(self)
        copy = os.path.join(folder, "rbench-%s-setup.exe" % NEW)
        shutil.copyfile(source, copy)
        marker = os.path.join(folder, "started.txt")
        with updates.HeldFile(copy) as held:
            with self.assertRaises(OSError):
                os.remove(copy)
            result = updates.start_held(held, arguments='/d /c echo started>"%s"' % marker, show=0)
            self.assertEqual(os.path.normcase(result["path"]), os.path.normcase(os.path.realpath(copy)))
            self.assertTrue(result["pid"])
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and not os.path.exists(marker):
            time.sleep(0.1)
        self.assertTrue(os.path.exists(marker), "the held file was not started")
        held.close()
        with self.assertRaises(updates.UpdateRefused):
            updates.start_held(held)

    def test_held_file_reports_size_hash_and_signer(self):
        folder = temp_folder(self)
        path = os.path.join(folder, "plain.bin")
        with open(path, "wb") as handle:
            handle.write(b"plain bytes")
        with updates.HeldFile(path) as held:
            self.assertEqual(held.size(), len(b"plain bytes"))
            self.assertEqual(held.sha256(), sha(b"plain bytes"))
            self.assertEqual(held.signer()["status"], "unsigned")
        found = signed_python()
        if found is not None:
            signed = os.path.join(folder, "signed.exe")
            with open(signed, "wb") as handle:
                handle.write(found[0])
            with updates.HeldFile(signed) as held:
                self.assertEqual(held.signer(), {"status": "valid", "code": 0, "signer": found[1]})

    def test_missing_file_is_refused(self):
        with self.assertRaises(updates.UpdateRefused):
            updates.HeldFile(os.path.join(temp_folder(self), "absent.exe"), attempts=1)


if __name__ == "__main__":
    unittest.main()
