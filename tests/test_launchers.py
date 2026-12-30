# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""launchers: which programs of a release are offered as the runner's launcher, how one is made ready without a change
to the library, what is refused, how one is started, and that a folder with a save in it is never moved. Every program
is a constructed one (tests/fixtures/pe) and none is started: elevate._shell_execute is replaced."""
import datetime
import json
import os
import shutil
import sys
import threading
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import test_library as lib  # noqa: E402
from rbench import (elevate, github, launchers, library, paths, save, savefinder, source_build, tasks,  # noqa: E402
                    winutil)

ff, fx, pe = lib.ff, lib.fx, lib.pe_builder
REPO, TOP, ZIP = lib.REPO, "alder-win64/", "alder-win64.zip"
LAUNCHER = pe.launcher_pe("Alder launcher")
PROCESSES = launchers._processes


class Case(lib.ServerBase):
    """The runner alder from release v0.7.6 of GitHub's stand-in. Nothing starts: self.started has what would have."""

    def setUp(self):
        super().setUp()
        github.configure(self.server.client(cache_dir=None))
        self.started, self.answer, self.open = [], (True, 0), []

        def shell_execute(info):
            self.started.append(info.lpFile)
            return self.answer
        for target, name, value in (
                (elevate, "_shell_execute", shell_execute), (elevate, "spawn", None), (savefinder, "ANSWER_S", 60.0),
                (winutil, "is_elevated", lambda: False), (launchers, "_processes", lambda: list(self.open))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def release(self, *files, tag="v0.7.6"):
        """The zip of a release: the runner's files, no program but the runner, and these."""
        entries = [("alder.exe", pe.runner_pe("LARP", lib.ALDER_ID)), ("shader-replace/a.bin", b"constructed"),
                   ("LICENSE", tag.encode())] + list(files)
        return lib.zip_bytes([(TOP + name, data) for name, data in entries])

    def add(self, *files, tag="v0.7.6", beside=None):
        """Publish such a release, with the files `beside` its zip, and add it. Returns the build's key."""
        data = self.release(*files, tag=tag)
        self.publish([lib.release_answer(tag, [ZIP] + list(beside or ()))], dict({ZIP: data}, **beside or {}))
        return library.add_release(self.cfg, REPO)["build"]

    def record(self, **fields):
        """A runner without a build, or with the builds in `builds`: {key: source}."""
        builds = fields.pop("builds", {})
        library._save_runner(self.cfg, dict({"id": "alder", "display_name": "Alder", "source": {}}, **fields))
        for key, source in builds.items():
            library.write_json(os.path.join(library.build_dir(self.cfg, "alder", key), "build.json"),
                               {"key": key, "source": source, "added_utc": "2026-03-01T10:00:00Z"})

    def look(self, **more):
        return launchers.look(self.cfg, "alder", **more)

    def take(self, ask=None, number=0, **more):
        ask = ask or self.look()
        offer = ask["offer"]
        return launchers.take(self.cfg, "alder", offer["programs"][number]["program"], offer["take"],
                              told=[key for key in ("copy", "older") if ask[key]], **more)

    def folder(self, *below):
        return os.path.join(self.cfg["work_dir"], "play", "alder", "launcher", *below)

    def kept(self):
        with open(self.folder("launcher.json"), encoding="utf-8") as handle:
            return json.load(handle)

    def put_save(self, *below):
        return pe.write_file(self.folder(*below, save.TITLE_ID, "saves", "user", "SARC0001~00000000000000a1", "v1",
                                         "0"), b"constructed save")

    def link(self, target, link):
        """A junction, as launchers make them; a symbolic link where there are none."""
        os.makedirs(os.path.dirname(link), exist_ok=True)
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(target, link)
        else:
            os.symlink(target, link)

    def refused(self, code, call, *args, **options):
        with self.assertRaises(library.LibraryError) as caught:
            call(*args, **options)
        self.assertEqual(caught.exception.code, code, caught.exception)
        self.assertNotIn(os.path.basename(self.root), str(caught.exception), "a path for the page")
        return str(caught.exception)

    def nothing_was_made(self):
        self.assertEqual(lib.tree(self.folder()), [])
        self.assertIsNone(launchers.known(self.cfg, "alder"))


# ---------------------------------------------------------------- looking for one

class Look(Case):
    def programs(self, ask):
        return [item["program"] for item in (ask["offer"] or {"programs": []})["programs"]]

    def test_the_launcher_in_the_zip_of_the_build_is_offered_without_a_request(self):
        key = self.add(("alder-launcher.exe", LAUNCHER))
        asked = len(self.server.requests)
        self.assertEqual(self.look(), {
            "offer": {"kind": "zip", "tag": "v0.7.6", "bytes": sum(len(data) for data in (
                LAUNCHER, pe.runner_pe("LARP", lib.ALDER_ID), b"constructed", b"v0.7.6")), "hosts": None,
                      "checked": True, "sized": True, "take": {"build": key}, "programs": [
                          {"program": TOP + "alder-launcher.exe", "name": "alder-launcher.exe", "bytes": len(LAUNCHER),
                           "named": True}]},
            "why": "found", "detail": None, "tag": "v0.7.6", "gone": None, "renamed": False, "copy": False,
            "older": False})
        self.assertEqual(len(self.server.requests), asked)
        self.assertEqual((self.trash.items, self.started), ([], []))

    def test_several_come_with_those_first_that_say_launcher_and_then_the_nearest(self):
        self.add(("tools/deep/alder launcher.exe", LAUNCHER), ("bin/settings.exe", LAUNCHER),
                 ("alder-app.exe", LAUNCHER), ("Lanceur.exe", LAUNCHER))
        ask = self.look()
        self.assertEqual(self.programs(ask), [TOP + name for name in (
            "Lanceur.exe", "tools/deep/alder launcher.exe", "alder-app.exe", "bin/settings.exe")])
        self.assertEqual([item["named"] for item in ask["offer"]["programs"]], [True, True, False, False])

    def test_what_is_no_launcher_is_not_offered(self):
        game = pe.build_pe(exports={"D3D12SDKVersion": 620}, subsystem=2)
        self.add(("launcher-game.exe", game), ("launcher-cli.exe", pe.build_pe(subsystem=3)),
                 ("alder-setup.exe", LAUNCHER), ("launcher-a.exe", pe.launcher_pe(extra=[b"JR.Inno.Setup.1"])),
                 ("launcher-b.exe", pe.launcher_pe("Alder updater")), ("crashpad.exe", LAUNCHER),
                 ("launcher-c.exe", pe.launcher_pe(extra=[b"x" * 100000, b"Nullsoft.NSIS"])),
                 ("pythonw.exe", LAUNCHER), ("launcher.dll", LAUNCHER), ("launcher-d.exe", pe.launcher_pe(dll=True)),
                 ("launcher-arm.exe", pe.launcher_pe(machine=0xAA64)), ("launcher.exe", b"no program"),
                 ("vc_redist.x64.exe", LAUNCHER), ("launcher.cmd", b"start alder.exe"))
        ask = self.look()
        self.assertEqual((ask["offer"], ask["why"], ask["tag"]), (None, "none", "v0.7.6"))

    def test_the_build_that_the_runner_uses_counts_before_the_newest(self):
        first = self.add(("alder-launcher.exe", LAUNCHER))
        self.add(tag="v0.7.7")
        self.assertEqual((self.look()["offer"], self.look()["tag"]), (None, "v0.7.7"))
        library.set_default_build(self.cfg, "alder", first)
        self.assertEqual(self.look()["offer"]["take"], {"build": first})

    def test_a_zip_whose_names_have_backslashes(self):
        class Backslashes(zipfile.ZipInfo):
            def __init__(self, name, *rest):
                super().__init__(name, *rest)
                self.filename = name.replace("/", "\\")
        with mock.patch.object(zipfile, "ZipInfo", Backslashes):
            data = self.release(("bin/alder-launcher.exe", LAUNCHER))
        self.publish([lib.release_answer("v0.7.6", [ZIP])], {ZIP: data})
        library.add_release(self.cfg, REPO)
        self.assertEqual(self.programs(self.look()), [TOP + "bin/alder-launcher.exe"])
        self.take()
        self.assertEqual(self.kept()["program"], TOP + "bin/alder-launcher.exe")
        self.assertTrue(launchers.known(self.cfg, "alder")["there"])

    def test_the_reasons_when_there_is_none(self):
        self.record()
        self.assertEqual(self.look()["why"], "unknown", "without a build")
        self.record(builds={"exe-1": {"kind": "picked"}})
        self.assertEqual(self.look()["why"], "unknown")
        self.publish([lib.release_answer("v0.7.6", [ZIP])], {})
        self.record(source={"repo": REPO}, builds={"exe-1": {"kind": "picked"}, "src-1": {"kind": "source"}})
        self.assertEqual((self.look()["why"], self.look()["tag"]), ("source", None))
        self.record(id="birch", source={"repo": REPO})
        self.assertEqual(launchers.look(self.cfg, "birch")["why"], "source", "its builds were removed")
        for what in ("damaged", "gone"):
            with self.subTest(what):
                key = self.add(("alder-launcher.exe", LAUNCHER))
                name = "%s.zip" % library.get_build(self.cfg, "alder", key)["source"]["asset_sha256"]
                path = os.path.join(library.downloads_dir(self.cfg), name)
                if what == "damaged":
                    pe.write_file(path, b"other bytes")
                else:
                    os.remove(path)
                self.assertEqual((self.look()["why"], self.look()["tag"]), ("no-zip", "v0.7.6"))
        self.assertEqual(self.started, [])

    def test_a_site_that_does_not_answer_is_a_reason_and_no_failure(self):
        self.add(beside={"alder-launcher.exe": LAUNCHER})
        offered = self.look()
        self.server.add("/api/repos/%s/releases?per_page=30" % REPO, 500, {}, b"")
        ask = self.look()
        self.assertEqual((ask["offer"], ask["why"]), (None, "site"))
        self.assertTrue(ask["detail"].startswith("GitHub answered 500") and not ask["detail"].endswith("."), ask)
        self.assertEqual(self.refused("refused", self.take, offered),
                         "rbench could not look for the launcher again: %s." % ask["detail"])

    def test_a_launcher_that_is_a_file_of_its_own(self):
        self.add(beside={"alder-launcher.exe": LAUNCHER})
        ask = self.look()
        self.assertEqual((ask["why"], ask["tag"]), ("found", "v0.7.6"))
        self.assertEqual(ask["offer"], {
            "kind": "file", "tag": "v0.7.6", "bytes": None, "hosts": None, "checked": True, "sized": True,
            "take": {"tag": "v0.7.6"}, "programs": [{
                "program": "alder-launcher.exe", "name": "alder-launcher.exe", "bytes": len(LAUNCHER), "named": True}]})

    def test_a_launcher_in_a_release_of_its_own(self):
        self.add()

        def published(*releases):
            answers = [lib.release_answer(tag, ["alder-launcher.exe"] if there else [ZIP], pre,
                                          "2026-03-%02dT10:00:00Z" % (20 - index), 300100 + 10 * index)
                       for index, (tag, there, pre) in enumerate(releases)]
            self.publish(answers, {"alder-launcher.exe": LAUNCHER})
            return (self.look()["offer"] or {}).get("tag")
        self.assertIsNone(published(("launcher-v3-beta", True, True), ("v0.7.6", False, False)))
        self.assertEqual(published(("launcher-v3-beta", True, True), ("launcher-v2", True, False),
                                   ("launcher-v1", True, False), ("v0.7.6", False, False)), "launcher-v2")
        self.assertEqual(published(("launcher-v2", True, False), ("v0.7.6", True, False)), "v0.7.6", "the build's own")
        self.assertEqual(published(("launcher-v2", True, False), ("v0.7.6", True, True)), "v0.7.6", "a pre-release too")

    def test_one_file_under_two_names_counts_once_and_other_files_not_at_all(self):
        self.add()
        names = ("alder-launcher-v0.7.6-x64.exe", "alder-launcher.exe", "alder-launcher-setup.exe",
                 "alder-launcher-linux.exe", "alder-launcher-arm64.exe", "alder-launcher-updater.exe", "launcher.exe",
                 "launcher:x.exe", "x/launcher.exe", "alder.exe")
        files = {name: LAUNCHER + b"x" * index for index, name in enumerate(names)}
        files[names[0]] = files[names[1]]
        answer = lib.release_answer("v0.7.6", names)
        answer["assets"][6]["state"] = "starter"                # an upload that did not end
        for digests in (True, False):
            with self.subTest(digests=digests):
                published = self.publish([answer], files)
                if not digests:
                    for asset in published[0]["assets"]:
                        asset["digest"] = None
                    self.server.add("/api/repos/%s/releases?per_page=30" % REPO, 200, {}, published)
                offer = self.look()["offer"]
                self.assertEqual([item["name"] for item in offer["programs"]], ["alder-launcher.exe"])
                self.assertEqual((offer["checked"], offer["sized"]), (digests, True))

    def test_practice_mode_asks_no_site_and_shows_a_made_up_launcher(self):
        self.record(source={"repo": "forge.example.org/example-owner/alder"})
        self.cfg["fake"] = True
        with mock.patch("rbench.fetch.request", side_effect=AssertionError("practice mode asks nobody")):
            offer = self.look()["offer"]
            self.assertEqual((offer["programs"][0]["name"], offer["hosts"], offer["checked"]),
                             ("alder-launcher.exe", ["forge.example.org", "files.example.net"], False))
            with mock.patch.dict(os.environ, {"RBENCH_FAKE_TASK_S": "0"}):
                self.assertEqual(self.take(progress=lambda **_fields: None, cancel=threading.Event()),
                                 "alder-launcher.exe")
        self.nothing_was_made()


# ---------------------------------------------------------------- making one ready

class Take(Case):
    def test_the_whole_release_is_unpacked_once_more_and_the_library_stays_as_it_is(self):
        key = self.add(("alder-launcher.exe", LAUNCHER), ("scripts/get-runtimes.ps1", b"# constructed"))
        pe.write_file(os.path.join(library.hosts_dir(self.cfg, "alder"), key + "-shvi", "alder.exe"), b"a run's copy")
        before = lib.snapshot(self.lib)
        pe.write_file(self.folder("new", "left over", "half.bin"), b"of one that was cut short")
        lines = []
        self.assertEqual(self.take(progress=lambda **fields: lines.append(fields.get("line"))), "alder-launcher.exe")
        self.assertEqual(lib.snapshot(self.lib), before)
        self.assertEqual(lib.tree(self.folder()), ["1/" + TOP + name for name in (
            "LICENSE", "alder-launcher.exe", "alder.exe", "scripts/get-runtimes.ps1", "shader-replace/a.bin")]
            + ["launcher.json"])
        record = self.kept()
        self.assertTrue(record.pop("taken_utc"))
        self.assertEqual(record, {"schema": "rbench-launcher-1", "kind": "release", "folder": "1", "repo": REPO,
                                  "program": TOP + "alder-launcher.exe", "tag": "v0.7.6", "asset": ZIP})
        self.assertEqual([line for line in lines if line], ["looking for the launcher", "unpacking " + ZIP])
        self.assertEqual((self.started, self.trash.items), ([], []), "to start it is another step")
        self.assertEqual(library.list_runners(self.cfg)[0]["launcher"],
                         {"name": "alder-launcher.exe", "tag": "v0.7.6", "copy": True})
        self.assertEqual(library.activities(), [])

    @unittest.skipUnless(os.name == "nt", "only a drive of Windows keeps such a mark")
    def test_only_the_launcher_has_the_mark_of_a_downloaded_file(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        with open(self.folder("1", "alder-win64", "alder-launcher.exe:Zone.Identifier"), encoding="ascii") as handle:
            self.assertEqual(handle.read().split(), ["[ZoneTransfer]", "ZoneId=3"])
        with self.assertRaises(OSError):
            open(self.folder("1", "alder-win64", "alder.exe:Zone.Identifier"), encoding="ascii")
        with open(self.folder("1", "alder-win64", "alder-launcher.exe"), "rb") as handle:
            self.assertEqual(handle.read(), LAUNCHER)

    def test_a_drive_that_keeps_no_mark_is_no_reason_to_stop(self):
        real = open

        def opened(path, *args, **options):
            if str(path).endswith("Zone.Identifier"):
                raise OSError(22, "constructed: a drive without streams")
            return real(path, *args, **options)
        self.add(("alder-launcher.exe", LAUNCHER))
        with mock.patch.object(launchers, "open", opened, create=True):
            self.take()
        self.assertTrue(launchers.known(self.cfg, "alder")["there"])

    def test_a_file_of_its_own_is_downloaded_checked_and_named_as_published(self):
        self.add(beside={"alder-launcher.exe": LAUNCHER})
        lines = []
        self.take(progress=lambda **fields: lines.append(fields.get("line")))
        self.assertEqual(lib.tree(self.folder()), ["1/alder-launcher.exe", "launcher.json"])
        self.assertEqual((self.kept()["program"], self.kept()["asset"]), ("alder-launcher.exe", "alder-launcher.exe"))
        self.assertEqual([line for line in lines if line],
                         ["looking for the launcher", "downloading alder-launcher.exe"])

    def test_a_cancelled_or_failed_one_leaves_nothing(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        ask, stop = self.look(), threading.Event()

        def cancel_at_the_first_bytes(**fields):
            if fields.get("bytes"):
                stop.set()
        with self.assertRaises(library.Cancelled):
            self.take(ask, progress=cancel_at_the_first_bytes, cancel=stop)
        self.nothing_was_made()
        with mock.patch.object(launchers.unpack, "_copy_member", side_effect=OSError(28, "No space left", self.root)), \
                self.assertRaises(library.LibraryError) as caught, launchers.plain_errors():
            self.take(ask)
        self.assertEqual(str(caught.exception), "Windows did not let rbench use the launcher's files: No space left")
        self.nothing_was_made()
        with mock.patch.object(launchers.unpack, "_copy_member", side_effect=launchers.unpack.UnsafeArchive("odd")):
            self.assertEqual(self.refused("refused", self.take, ask), "the release's zip was refused: odd")
        self.nothing_was_made()
        with mock.patch.object(launchers, "_write", side_effect=OSError(5, "constructed")), self.assertRaises(OSError):
            self.take(ask)
        self.nothing_was_made()
        self.assertEqual(library.activities(), [])

    def test_only_what_is_offered_now_is_taken(self):
        key = self.add(("alder-launcher.exe", LAUNCHER))
        for program, source in ((TOP + "alder.exe", {"build": key}), (TOP + "alder-launcher.exe", {"build": "rel-x"}),
                                (TOP + "alder-launcher.exe", {"tag": "v0.7.6"}), ("../../x.exe", {"build": key})):
            with self.subTest(program=program, source=source):
                self.assertEqual(self.refused("refused", launchers.take, self.cfg, "alder", program, source),
                                 "What rbench found has changed since. Press Open launcher again.")
        self.nothing_was_made()
        self.take()                                 # from now on "Open launcher" starts it and asks nothing
        self.assertEqual(self.refused("refused", self.take, dict(self.look(), offer={
            "programs": [{"program": "gone.exe"}], "take": {"build": key}})),
            "What rbench found has changed since. Press \"Launcher\" under \"More\", then \"Use another\".")

    def test_room_is_needed_for_the_release_and_some_to_spare(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        ask = self.look()
        needs = ask["offer"]["bytes"] + launchers.SPARE_BYTES
        with mock.patch.object(source_build, "_free_bytes", return_value=needs - 1):
            self.assertRegex(self.refused("refused", self.take, ask), r"^There is not enough room for the launcher on "
                             r"drive \S+: it needs 0 MB and some to spare, and 200 MB are free\.$")
        self.nothing_was_made()
        with mock.patch.object(source_build, "_free_bytes", return_value=needs):
            self.take(ask)

    def test_a_folder_that_the_runner_could_not_start_from_is_refused_as_play_does(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.cfg["play_dir"] = os.path.join(self.root, "my saves")
        with self.assertRaises(library.LibraryError) as caught:
            self.take()
        self.assertIn("has a space in it. Step 1 of the setup offers a folder that works", str(caught.exception))
        self.assertFalse(os.path.exists(self.cfg["play_dir"]))

    def test_a_program_that_a_virus_scanner_takes_away_at_once(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        real = launchers.unpack.safe_extract

        def scanned(archive, folder, **options):
            real(archive, folder, **options)
            os.remove(os.path.join(folder, "alder-win64", "alder-launcher.exe"))
        with mock.patch.object(launchers.unpack, "safe_extract", scanned):
            self.assertEqual(self.refused("refused", self.take), "alder-launcher.exe was gone as soon as it was "
                             "unpacked. A virus scanner may have removed it; what it found stands in its own window.")
        self.nothing_was_made()

    def test_what_is_downloaded_and_is_no_launcher_is_not_kept(self):
        self.add()
        for data, words in (
                (b"<html>", "What came as alder-launcher.exe is not a Windows program, so nothing was kept. Try again "
                            "later."),
                (pe.launcher_pe(dll=True), "What came as alder-launcher.exe is not a Windows program"),
                (pe.launcher_pe(extra=[b"Nullsoft.NSIS.exehead"]),
                 "alder-launcher.exe looks like an installer, and rbench starts none. It was not kept."),
                (pe.launcher_pe("Alder Installer"), "alder-launcher.exe looks like an installer")):
            with self.subTest(words):
                self.publish([lib.release_answer("v0.7.6", ["alder-launcher.exe"])], {"alder-launcher.exe": data})
                self.assertIn(words, self.refused("refused", self.take))
                self.nothing_was_made()

    def test_a_file_with_another_sha256_is_not_kept(self):
        self.add()
        published = self.publish([lib.release_answer("v0.7.6", ["alder-launcher.exe"])],
                                 {"alder-launcher.exe": LAUNCHER})
        published[0]["assets"][0]["digest"] = "sha256:" + lib.sha256(b"another file")
        self.server.add("/api/repos/%s/releases?per_page=30" % REPO, 200, {}, published)
        with self.assertRaises(lib.fetch.HashMismatch):
            self.take()
        self.nothing_was_made()

    def test_a_file_that_cannot_be_checked_as_it_was_said_is_not_downloaded(self):
        self.add()
        there = "SHA256SUMS.txt"
        published = self.publish([lib.release_answer("v0.7.6", ["alder-launcher.exe", there])], {
            "alder-launcher.exe": LAUNCHER, there: ("%s  %s\n" % ("0" * 64, ZIP)).encode()})
        published[0]["assets"][0]["digest"] = None              # GitHub has none for files of some years ago
        self.server.add("/api/repos/%s/releases?per_page=30" % REPO, 200, {}, published)
        self.assertIs(self.look()["offer"]["checked"], True)
        words = ("SHA256SUMS.txt does not list alder-launcher.exe. So alder-launcher.exe could not be checked, and it "
                 "was not downloaded. If you trust it, download it with your browser. Then press %s, and \"Use the one "
                 "I have\".")
        self.assertEqual(self.refused("refused", self.take), words % "Open launcher again")
        self.assertEqual(self.asset_requests("alder-launcher.exe"), [])
        self.nothing_was_made()
        # Nobody is sent round the check because a site did not answer for a moment.
        with mock.patch.object(lib.fetch, "get_bytes", side_effect=lib.fetch.FetchError("constructed: timed out")):
            self.assertEqual(self.refused("refused", self.take), "SHA256SUMS.txt could not be read: constructed: timed "
                             "out. So alder-launcher.exe could not be checked, and it was not downloaded. Try again "
                             "later.")
        launchers.choose(self.cfg, "alder", pe.write_file(os.path.join(self.root, "src", "launcher.exe"), LAUNCHER))
        self.assertEqual(self.refused("refused", self.take),
                         words % "\"Launcher\" under \"More\", then \"Use another\"")

    def test_the_last_one_stays_when_the_next_cannot_be_remembered(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        with mock.patch.object(launchers, "_write", side_effect=OSError(5, "constructed")), self.assertRaises(OSError):
            self.take()
        self.assertEqual((sorted(os.listdir(self.folder())), self.kept()["folder"], self.trash.items),
                         (["1", "launcher.json"], "1", []))

    def test_nothing_of_it_is_removed_while_it_is_made_ready(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        real, seen = launchers.unpack.safe_extract, []

        def meanwhile(*args, **options):
            self.refused("busy", launchers.refuse_while_open, self.cfg, "alder")
            self.refused("busy", library.remove_runner, self.cfg, "alder")
            seen.append(1)
            return real(*args, **options)
        with mock.patch.object(launchers.unpack, "safe_extract", meanwhile):
            self.take()
        self.assertEqual((seen, self.trash.items), ([1], []))

    def test_a_copy_that_the_user_was_not_told_of_is_not_replaced(self):
        """The dialog of another window, which was open before this one made the launcher ready."""
        self.add(("alder-launcher.exe", LAUNCHER))
        ask = self.look()
        self.take(ask)
        pe.write_file(self.folder("1", "settings.toml"), b"mine")
        mine = pe.write_file(os.path.join(self.root, "src", "launcher.exe"), LAUNCHER)
        for call in (lambda: self.take(ask), lambda: launchers.choose(self.cfg, "alder", mine)):
            self.assertEqual(self.refused("refused", call), "This runner has got a launcher since you were asked. "
                             "Press Open launcher to start it.")
        self.assertEqual((self.kept()["folder"], self.trash.items), ("1", []))
        self.assertTrue(os.path.isfile(self.folder("1", "settings.toml")))
        self.take()
        self.assertEqual(self.trash.items, [self.folder("1")])

    def test_the_next_one_takes_the_place_of_the_last_which_goes_to_the_bin(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        self.assertIs(self.look()["copy"], True)
        self.take()
        self.assertEqual((self.kept()["folder"], self.trash.items), ("2", [self.folder("1")]))
        self.assertEqual(sorted(os.listdir(self.folder())), ["2", "launcher.json"])

    def test_a_folder_with_a_save_or_an_open_program_stays(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        self.put_save("1", "alder-win64", "data")
        self.take()
        self.open = [(4711, self.folder("2", "alder-win64", "alder.exe"))]
        self.take()
        self.assertEqual((self.kept()["folder"], self.trash.items), ("3", []))
        self.open = []
        self.take()
        self.assertEqual((self.kept()["folder"], self.trash.items), ("4", [self.folder("2"), self.folder("3")]),
                         "what could not be moved then goes now")
        self.assertTrue(os.path.isdir(self.folder("1")))

    def test_a_bin_that_takes_nothing_is_no_failure(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        with mock.patch.object(library, "trash", side_effect=library.LibraryError("constructed")):
            self.take()
        self.assertEqual(self.kept()["folder"], "2")
        self.assertTrue(os.path.isdir(self.folder("1")))


class OtherSite(Case):
    """A launcher from a site that runs Forgejo or Gitea: which hosts are used, and who agreed to them."""

    THERE = "%s/%s" % (ff.SITE, REPO)

    def setUp(self):
        super().setUp()
        self.sites = ff.Sites().use(self)
        self.record(source={"repo": self.THERE})

    def there(self, store=ff.STORE, **files):
        self.sites.publish(ff.SITE, REPO, [ff.release("v1.0.0", dict({"alder-launcher.exe": LAUNCHER}, **files))],
                           store=store)
        self.sites.asked.clear()

    def test_the_offer_names_the_hosts_and_only_those_are_used(self):
        self.there()
        ask = self.look()
        self.assertEqual((ask["offer"]["hosts"], ask["offer"]["checked"], ask["offer"]["sized"]),
                         ([ff.SITE, ff.STORE], False, True))
        self.assertEqual(set(self.sites.hosts()), {ff.SITE}, "nothing of the file is read before the user agreed")
        self.take(ask, hosts=ask["offer"]["hosts"])
        self.assertEqual(lib.tree(self.folder()), ["1/alder-launcher.exe", "launcher.json"])

    def test_another_host_than_agreed_to_is_a_refusal_and_no_question(self):
        self.there()
        ask = self.look()
        self.there(store="files2.example.net")
        registry = tasks.Registry()
        for hosts_, named in ((ask["offer"]["hosts"], "files2.example.net"),
                              (None, "forge.example.org and files2.example.net")):
            with self.subTest(hosts=hosts_):
                task = registry.wait(registry.start_task("launcher", self.take, ask, hosts=hosts_))
                self.assertEqual((task["status"], task["result"], task["message"]), (
                    "failed", None, "alder-launcher.exe comes from %s now, which you were not asked about. Nothing was "
                    "downloaded. Press Open launcher again: rbench then names it." % named))
        self.assertNotIn("files2.example.net", self.sites.hosts())
        self.nothing_was_made()
        launchers.choose(self.cfg, "alder", pe.write_file(os.path.join(self.root, "src", "launcher.exe"), LAUNCHER))
        self.assertTrue(self.refused("refused", self.take, ask, hosts=ask["offer"]["hosts"]).endswith(
            " Press \"Launcher\" under \"More\", then \"Use another\": rbench then names it."))


# ---------------------------------------------------------------- the one the user has

class Choose(Case):
    def program(self, *place, data=LAUNCHER):
        return pe.write_file(os.path.join(self.root, "src", *place), data)

    def test_it_stays_where_it_is_and_is_started_there(self):
        self.record()
        for name, data in (("alder-launcher.exe", LAUNCHER), ("alder.exe", pe.runner_pe("LARP")),
                           ("launcher.exe", pe.launcher_pe("Alder launcher and updater"))):
            with self.subTest(name):
                path = self.program("alder", name, data=data)
                before = lib.snapshot(os.path.join(self.root, "src"))
                launchers.choose(self.cfg, "alder", path)
                self.assertEqual(launchers.start(self.cfg, "alder"), {"opened": name, "again": False})
                self.assertEqual(self.started.pop(), path)
                self.assertEqual(lib.snapshot(os.path.join(self.root, "src")), before)
                self.assertEqual(launchers.public(self.cfg, "alder"), {"name": name, "tag": None, "copy": False})
                self.assertEqual(lib.tree(self.folder()), ["launcher.json"])

    def test_what_is_refused(self):
        self.record(display_name="Alder")
        no_program = "%s is not a program that this PC can start."
        installer = ("%s looks like an installer or updater, and rbench starts none. Run it yourself, then choose the "
                     "launcher that it puts on this PC.")
        for name, data, words in (
                ("x.exe", b"text", no_program), ("x.dll", LAUNCHER, no_program),
                ("d.exe", pe.launcher_pe(dll=True), no_program),
                ("arm.exe", pe.launcher_pe(machine=0xAA64), no_program),
                ("alder-setup.exe", LAUNCHER, installer), ("Uninstall.exe", LAUNCHER, installer),
                ("alder-launcher.exe", pe.launcher_pe(extra=[b"JR.Inno.Setup"]), installer)):
            with self.subTest(name):
                path = self.program(name, data=data)
                self.assertEqual(self.refused("refused", launchers.choose, self.cfg, "alder", path), words % name)
        own = [os.path.join(library.library_dir(self.cfg), "runners", "alder", "builds", "x", "payload", "alder.exe"),
               os.path.join(self.cfg["work_dir"], "play", "birch", "launcher", "1", "launcher.exe"),
               self.folder("new", "launcher.exe")]
        for path in own:
            pe.write_file(path, LAUNCHER)
        installed = self.program("rbench", "rbench.exe")
        with mock.patch.dict(os.environ, {paths.LAUNCHER_ENV: installed}):
            for path in own + [installed]:
                with self.subTest(path):
                    self.assertTrue(self.refused("refused", launchers.choose, self.cfg, "alder", path).startswith(
                        "This is one of rbench's own files, which nothing else may use."))
        self.assertIsNone(launchers.known(self.cfg, "alder"))

    def test_a_name_that_is_no_text_does_not_reach_the_page(self):
        self.record()
        path = os.path.join(self.root, "src", "launcher\udc80.exe")
        with mock.patch.object(launchers, "open", mock.mock_open(read_data=LAUNCHER), create=True):
            words = self.refused("refused", launchers.choose, self.cfg, "alder", path)
        self.assertEqual(words, "launcher?.exe is not a program that this PC can start.")

    def test_a_program_in_rbenchs_copy_is_that_copys(self):
        self.add(("alder-launcher.exe", LAUNCHER), ("bin/alder-app.exe", LAUNCHER))
        self.take()
        launchers.choose(self.cfg, "alder", self.folder("1", "alder-win64", "bin", "alder-app.exe"))
        record = self.kept()
        self.assertEqual([record[key] for key in ("kind", "folder", "program", "tag")],
                         ["release", "1", TOP + "bin/alder-app.exe", "v0.7.6"])
        self.assertEqual(self.trash.items, [])

    def test_the_copy_it_replaces_goes_to_the_bin(self):
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        launchers.choose(self.cfg, "alder", self.program("alder-launcher.exe"), told=["copy"])
        self.assertEqual((self.kept()["kind"], self.trash.items), ("chosen", [self.folder("1")]))
        self.assertIs(self.look()["copy"], False)

    def test_where_windows_dialog_opens(self):
        self.record()
        self.assertIsNone(launchers.start_folder(self.cfg, "alder"))
        picked = self.program("alder", "alder.exe")
        self.record(source={"original_path": picked})
        self.assertEqual(launchers.start_folder(self.cfg, "alder"), os.path.dirname(picked))
        other = self.program("juniper", "launcher.exe")
        launchers.choose(self.cfg, "alder", other)
        self.assertEqual(launchers.start_folder(self.cfg, "alder"), os.path.dirname(other))
        shutil.rmtree(os.path.dirname(other))
        self.assertEqual(launchers.start_folder(self.cfg, "alder"), os.path.dirname(picked))
        # Its drive is off: who asks for that folder waits, which must not be the one that answers the window.
        real, answers, window = os.path.isdir, threading.Event(), threading.current_thread()

        def asks(path):
            if path == os.path.dirname(other):
                self.assertIsNot(threading.current_thread(), window)
                answers.wait(60)
            return real(path)
        with mock.patch.object(savefinder, "ANSWER_S", 2.0), mock.patch.object(os.path, "isdir", asks):
            self.assertEqual(launchers.start_folder(self.cfg, "alder"), os.path.dirname(picked))
        answers.set()


# ---------------------------------------------------------------- starting it

class Start(Case):
    def setUp(self):
        super().setUp()
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()
        self.path = self.folder("1", "alder-win64", "alder-launcher.exe")

    def start(self):
        return launchers.start(self.cfg, "alder")

    def test_nothing_is_started_without_a_known_launcher(self):
        os.remove(self.folder("launcher.json"))
        self.assertIsNone(self.start())
        self.assertEqual(self.started, [])

    def test_practice_mode_starts_nothing(self):
        self.cfg["fake"] = True
        self.assertEqual(self.start(), {"opened": "alder-launcher.exe", "simulated": True})
        self.assertEqual(self.started, [])

    def test_a_second_press_while_windows_asks_starts_no_second_one(self):
        def while_it_asks(info):
            self.assertEqual(self.refused("busy", self.start), "rbench is starting a launcher already: answer Windows' "
                             "question, or wait a moment.")
            return True, 0
        with mock.patch.object(elevate, "_shell_execute", while_it_asks):
            self.assertEqual(self.start()["again"], False)
        self.assertEqual(self.start()["again"], False, "the next press starts it")

    def test_one_that_is_open_comes_to_the_front_and_is_not_started_again(self):
        self.open = [(1, os.path.join(self.root, "alder-launcher.exe")),
                     (2, self.path.upper() if os.name == "nt" else self.path)]
        now = winutil.utc_now()
        for window, age, again in ((77, 3600, True), (None, 5, True), (None, 3600, False), (None, None, False)):
            with self.subTest(window=window, age=age), \
                    mock.patch.object(winutil, "find_main_window", lambda pid: window if pid == 2 else 99), \
                    mock.patch.object(winutil, "bring_back") as front, \
                    mock.patch.object(winutil, "process_start_time", lambda pid: age), \
                    mock.patch.object(winutil, "filetime_to_datetime", lambda age: now - datetime.timedelta(0, age)), \
                    mock.patch.object(winutil, "utc_now", lambda: now):
                self.started.clear()
                self.assertEqual(self.start(), {"opened": "alder-launcher.exe", "again": again})
                self.assertEqual(self.started, [] if again else [self.path])
                self.assertEqual([call.args for call in front.call_args_list], [(77,)] if window else [])

    def test_what_is_said_when_windows_does_not_start_it(self):
        for number, code, words in (
                (1223, "elevation_declined", "Windows did not start alder-launcher.exe, because its question was "
                                             "answered with no. Press Open launcher to try again."),
                (740, "refused", "alder-launcher.exe asks for administrator rights, and rbench does not pass on its "
                                 "own."),
                (225, "refused", "Windows' virus protection stopped alder-launcher.exe."),
                (226, "refused", "Windows' virus protection stopped alder-launcher.exe."),
                (5, "refused", "Windows did not let alder-launcher.exe start. A virus scanner or a rule of this PC"),
                (193, "refused", "Windows could not start alder-launcher.exe: ")):
            with self.subTest(number):
                self.answer = (False, number)
                self.assertTrue(self.refused(code, self.start).startswith(words))
        for number in (2, 3):
            self.answer = (False, number)
            self.assertIsNone(self.start(), "gone since it was looked for")

    def test_one_that_replaced_itself_is_started_as_it_is_now(self):
        os.rename(self.path, self.path + ".old")
        pe.write_file(self.path, pe.launcher_pe("Alder launcher 2"))
        self.assertEqual(self.start(), {"opened": "alder-launcher.exe", "again": False})
        self.assertEqual(self.started, [self.path])

    def test_one_with_another_name_since_its_update_is_found_again(self):
        renamed = os.path.join(os.path.dirname(self.path), "alder-launcher-2.exe")
        os.rename(self.path, renamed)
        self.assertEqual(self.start()["opened"], "alder-launcher-2.exe")
        self.assertEqual((self.started, self.kept()["program"], self.kept()["tag"]),
                         ([renamed], TOP + "alder-launcher-2.exe", "v0.7.6"))

    def test_no_other_program_takes_the_place_of_one_that_is_gone(self):
        """A virus scanner may have taken it away. What it left starts only after the user has chosen it."""
        away, before = os.path.join(self.root, "quarantine.exe"), self.kept()
        shutil.move(self.path, away)
        for below, data in ((("alder-options.exe",), LAUNCHER), (("vc_redist.x64.exe",), LAUNCHER),
                            (("launcher-help.exe",), pe.launcher_pe("Visual C++ Redistributable")),
                            (("launcher-cli.exe",), pe.build_pe(subsystem=3)), (("tools", "launcher.exe"), LAUNCHER)):
            with self.subTest(below):
                other = pe.write_file(os.path.join(os.path.dirname(self.path), *below), data)
                self.assertIsNone(self.start())
                self.assertIs(self.look(opening=True)["renamed"], True)
                os.remove(other)
        self.assertEqual((self.started, self.kept()), ([], before))
        shutil.move(away, self.path)
        self.assertEqual(self.start()["opened"], "alder-launcher.exe", "it was put back")

    def test_when_two_could_be_it_nothing_is_started_or_offered(self):
        """One press would take the settings of rbench's copy away: the user is asked, or looks again himself."""
        for name in ("launcher-1.exe", "launcher-2.exe"):
            shutil.copy(self.path, os.path.join(os.path.dirname(self.path), name))
        os.remove(self.path)
        self.assertIsNone(self.start())

        def asked(**more):
            ask = self.look(**more)
            self.assertEqual((ask["gone"], ask["offer"] is None), ("alder-launcher.exe", ask["why"] == "none"))
            return ask["renamed"], ask["why"], ask["copy"]
        self.assertEqual(asked(opening=True), (True, "none", True))
        self.assertEqual(asked(), (False, "found", True))
        shutil.rmtree(self.folder("1"))
        self.assertEqual(asked(opening=True), (False, "found", False))

    def test_a_record_that_is_none_is_no_launcher(self):
        good = self.kept()
        for change in ({"schema": "rbench-launcher-2"}, {"kind": "other"}, {"program": "../../../x.exe"},
                       {"program": 7}, {"program": "C:/work/x.exe"}, {"folder": "new"}, {"folder": ".."},
                       {"folder": 1}, {"kind": "chosen"}, {"program": "a\udc80.exe"}, {"tag": "\udc80"}):
            with self.subTest(change):
                library.write_json(self.folder("launcher.json"), dict(good, **change))
                self.assertIsNone(launchers.known(self.cfg, "alder"))
                self.assertIsNone(library.list_runners(self.cfg)[0]["launcher"])
        for text in ("{", "[]", ""):
            pe.write_file(self.folder("launcher.json"), text)
            self.assertIsNone(launchers.known(self.cfg, "alder"))
        self.assertEqual([self.look()[key] for key in ("copy", "older")], [False, True],
                         "its folder goes to the bin all the same, and the user is told")

    def test_a_record_that_cannot_be_read_now_stops_neither_the_list_nor_a_benchmark(self):
        denied = PermissionError(13, "constructed")
        with mock.patch.object(launchers.playthrough, "_read_json", side_effect=denied):
            self.assertIsNone(library.list_runners(self.cfg)[0]["launcher"])
            self.assertEqual(launchers.running(self.cfg), [])
            self.assertEqual(launchers.remove(self.cfg, "alder"), "kept")
        self.assertEqual(self.trash.items, [])
        # Nor does it hide the launcher of another runner.
        other = os.path.join(self.cfg["work_dir"], "play", "birch", "launcher", "1", "launcher.exe")
        pe.write_file(other, LAUNCHER)
        self.open = [(3, other)]
        with mock.patch.object(launchers, "_read", side_effect=[denied, {}]):
            self.assertEqual([item["pid"] for item in launchers.running(self.cfg)], [3])

    def test_it_is_found_after_its_folder_moved(self):
        self.cfg["play_dir"] = os.path.join(self.root, "moved")
        shutil.move(os.path.join(self.cfg["work_dir"], "play"), self.cfg["play_dir"])
        self.assertEqual(self.start()["again"], False)
        self.assertTrue(self.started[0].startswith(self.cfg["play_dir"]))


class Running(Case):
    def test_what_counts_as_the_launchers(self):
        self.record()
        birch = os.path.join(self.cfg["work_dir"], "play", "birch", "launcher", "2")
        game, mine = pe.write_file(os.path.join(birch, "bin", "birch.exe"), LAUNCHER), pe.write_file(
            os.path.join(self.root, "Downloads", "launcher.exe"), LAUNCHER)
        self.open = [(1, mine), (2, os.path.join(self.root, "Downloads", "browser.exe")), (3, game),
                     (4, birch + "0" + os.sep + "other.exe"), (5, os.path.join(self.root, "x", "launcher.exe"))]
        self.assertEqual([item["pid"] for item in launchers.running(self.cfg)], [3], "also of a removed runner")
        launchers.choose(self.cfg, "alder", mine)
        self.assertEqual(launchers.running(self.cfg), [{"pid": 1, "name": "launcher.exe", "runner": "alder"},
                                                       {"pid": 3, "name": "birch.exe", "runner": "birch"}])
        self.assertEqual([item["pid"] for item in launchers.running(self.cfg, "alder")], [1])
        self.assertEqual(launchers.running(self.cfg, "alder", chosen=False), [])
        self.cfg["fake"] = True
        self.assertEqual(launchers.running(self.cfg), [])

    def test_windows_names_a_program_by_the_folder_that_a_link_leads_to(self):
        self.record()
        real = os.path.join(self.root, "another drive", "play")
        program = pe.write_file(os.path.join(real, "alder", "launcher", "1", "launcher.exe"), LAUNCHER)
        self.cfg["play_dir"] = os.path.join(self.root, "linked", "play")
        self.link(real, self.cfg["play_dir"])
        self.open = [(1, os.path.realpath(program))]
        self.assertEqual([item["pid"] for item in launchers.running(self.cfg)], [1])

    def test_windows_is_asked_only_when_there_is_a_launcher(self):
        with mock.patch.object(launchers, "_processes", side_effect=AssertionError("asked for nothing")):
            self.assertEqual(launchers.running(self.cfg), [])

    def test_the_programs_of_this_pc(self):
        if os.name != "nt":
            self.skipTest("a list of programs with their paths is Windows'")
        with mock.patch.object(launchers, "_processes", PROCESSES), mock.patch.object(
                launchers, "folders", lambda cfg: ([], [("alder", winutil.process_image(os.getpid()))])):
            self.assertIn(os.getpid(), [item["pid"] for item in launchers.running(self.cfg)])


# ---------------------------------------------------------------- removing it

class Remove(Case):
    def setUp(self):
        super().setUp()
        self.add(("alder-launcher.exe", LAUNCHER))
        self.take()

    def remove(self, **more):
        return launchers.remove(self.cfg, "alder", **more)

    def test_rbenchs_copy_goes_to_the_bin(self):
        self.assertEqual({key: value for key, value in launchers.info(self.cfg, "alder").items() if key != "bytes"},
                         {"name": "alder-launcher.exe", "tag": "v0.7.6", "copy": True, "holds": None, "older": False})
        self.assertGreater(launchers.info(self.cfg, "alder")["bytes"], len(LAUNCHER))
        self.assertEqual(self.remove(), "gone")
        self.assertEqual(self.trash.items, [self.folder("1")])
        self.assertFalse(os.path.exists(self.folder()))
        self.refused("not_found", launchers.info, self.cfg, "alder")
        self.refused("not_found", launchers.program_folder, self.cfg, "alder")

    def test_a_save_keeps_the_folder_wherever_it_lies_in_it(self):
        elsewhere = os.path.join(self.root, "shared", "7952987a")
        shared = pe.write_file(os.path.join(elsewhere, "saves", "user", "slot", "0"), b"save")
        kinds = {
            "deep": lambda: self.put_save("1", "alder-win64", "runners", "alder", "v1", "data"),
            "at the top": lambda: self.put_save("1"),
            "7952987A is a link": lambda: self.link(elsewhere, self.folder("1", "data", save.TITLE_ID)),
            "saves is a link": lambda: self.link(os.path.join(elsewhere, "saves"),
                                                 self.folder("1", "data", save.TITLE_ID, "saves"))}
        for what, make in kinds.items():
            with self.subTest(what):
                make()
                self.assertEqual(launchers.info(self.cfg, "alder")["holds"], "save")
                self.assertEqual(self.remove(), "save")
                self.assertIsNone(launchers.known(self.cfg, "alder"), "it is forgotten")
                self.assertIs(self.look()["older"], False, "it stays, whatever launcher comes next")
                self.assertTrue(os.path.isfile(self.folder("1", "alder-win64", "alder-launcher.exe")))
                self.assertEqual(self.trash.items, [])
                shutil.rmtree(self.folder("1"))
                self.take()
        self.assertTrue(os.path.isfile(shared))

    def test_what_is_no_save_does_not_keep_the_folder(self):
        pe.write_file(self.folder("1", "data", save.TITLE_ID, "settings.ini"), b"constructed")
        os.makedirs(self.folder("1", "data", save.TITLE_ID, "saves", "user"))
        self.put_save("elsewhere")
        self.link(self.folder("elsewhere"), self.folder("1", "a link"))
        self.assertIsNone(launchers.info(self.cfg, "alder")["holds"])
        self.assertEqual(self.remove(), "gone")

    def test_the_game_file_that_rbench_uses_keeps_the_folder(self):
        """Some launchers unpack the game beside themselves, and setup step 2 takes a game file from anywhere."""
        game = pe.write_file(self.folder("1", "alder-win64", "game", "game.exe"), b"constructed")
        self.assertIsNone(launchers.info(self.cfg, "alder")["holds"])
        self.cfg["game_exe"] = game
        self.assertEqual(launchers.info(self.cfg, "alder")["holds"], "game")
        self.link(self.folder("1"), os.path.join(self.root, "short"))
        self.cfg["game_exe"] = os.path.join(self.root, "short", "alder-win64", "game", "game.exe")
        self.assertEqual(launchers.info(self.cfg, "alder")["holds"], "game", "picked by a way that a link shortens")
        self.take()                                             # the next one takes its place, and it stays
        self.assertEqual((self.kept()["folder"], self.trash.items), ("2", []))
        launchers.choose(self.cfg, "alder", self.folder("1", "alder-win64", "alder-launcher.exe"), told=["copy"])
        self.assertEqual(self.trash.items, [self.folder("2")])
        self.assertEqual(self.remove(), "game")
        self.assertIsNone(launchers.known(self.cfg, "alder"), "it is forgotten")
        self.assertTrue(os.path.isfile(game))

    def test_what_was_said_to_stay_does_not_go(self):
        """The user moved the save out while the question was open, or another window made a launcher ready."""
        self.put_save("1", "data")
        self.assertEqual(launchers.info(self.cfg, "alder")["holds"], "save")
        shutil.rmtree(self.folder("1", "data"))
        self.assertEqual(self.refused("refused", self.remove, told=[]), "This launcher, or what is in its folder, has "
                         "changed since you were asked. Press Remove again.")
        self.assertEqual((launchers.known(self.cfg, "alder")["there"], self.trash.items), (True, []))
        self.put_save("1", "data")
        self.assertEqual(self.remove(told=[]), "save")

    def test_a_copy_that_stayed_goes_later_only_when_the_user_was_told(self):
        """It had the game file that rbench uses. Then the user picks another game file in the setup."""
        def goes():
            ask = self.look()
            return ask["copy"], ask["older"], launchers.info(self.cfg, "alder")["older"]
        self.cfg["game_exe"] = pe.write_file(self.folder("1", "game", "game.exe"), b"constructed")
        mine = pe.write_file(os.path.join(self.root, "src", "launcher.exe"), LAUNCHER)
        launchers.choose(self.cfg, "alder", mine, told=["copy"])
        self.assertEqual(goes(), (False, False, False), "one that stays is not said to go")
        ask = self.look()
        self.cfg["game_exe"] = os.path.join(self.root, "elsewhere", "game.exe")
        self.assertEqual(goes(), (False, True, True))
        self.assertIs(launchers.public(self.cfg, "alder")["copy"], True, "for the question of \"Remove runner\"")
        for call in (lambda: self.take(ask), lambda: launchers.choose(self.cfg, "alder", mine)):
            self.assertEqual(self.refused("refused", call), "What is in the folder of an older launcher has changed "
                             "since you were asked. Press \"Launcher\" under \"More\", then \"Use another\".")
        self.assertIn("Press Remove again.", self.refused("refused", self.remove, told=[]))
        self.assertEqual(self.trash.items, [])
        launchers.choose(self.cfg, "alder", self.folder("1", "alder-win64", "alder-launcher.exe"))
        self.assertEqual((goes(), self.trash.items), ((True, False, False), []), "it is the launcher again")
        launchers.choose(self.cfg, "alder", mine, told=["copy"])
        self.assertEqual(self.trash.items, [self.folder("1")])

    def test_a_folder_that_was_moved_away_and_linked_stays_linked(self):
        """Windows takes a junction away whatever is in the folder that it leads to."""
        self.put_save("1", "data")
        elsewhere = os.path.join(self.root, "another drive")
        shutil.move(self.folder(), elsewhere)
        self.link(elsewhere, self.folder())
        with mock.patch.object(os, "rmdir") as rmdir:
            self.assertEqual(self.remove(), "save")
        self.assertEqual(rmdir.call_args_list, [])
        self.assertEqual(launchers.folders(self.cfg)[0], [("alder", self.folder("1"))])

    def test_a_folder_that_cannot_be_read_may_hold_a_save(self):
        with mock.patch.object(launchers.os, "scandir", side_effect=PermissionError(13, "constructed")):
            self.assertIs(launchers._has_save(self.folder("1")), True)

    def test_a_copy_that_cannot_be_moved_stays_the_launcher(self):
        with mock.patch.object(library, "trash", side_effect=library.LibraryError("constructed")):
            self.assertEqual(self.remove(), "kept")
        self.assertTrue(launchers.known(self.cfg, "alder")["there"])

    def test_one_that_the_user_chose_is_only_forgotten(self):
        mine = pe.write_file(os.path.join(self.root, "src", "launcher.exe"), LAUNCHER)
        launchers.choose(self.cfg, "alder", mine, told=["copy"])
        self.trash.items.clear()
        self.assertEqual(launchers.info(self.cfg, "alder"),
                         {"name": "launcher.exe", "tag": None, "copy": False, "bytes": None, "holds": None,
                          "older": False})
        self.assertEqual(launchers.program_folder(self.cfg, "alder"), os.path.dirname(mine))
        self.assertEqual(self.remove(), "gone")
        self.assertEqual((os.path.isfile(mine), self.trash.items), (True, []))
        self.assertIsNone(launchers.known(self.cfg, "alder"))

    def test_a_runner_goes_with_its_launcher_unless_that_cannot_go(self):
        """The runner first: a launcher that stays never keeps it, and is its launcher again when it is added again."""
        folder, real = library.runner_dir(self.cfg, "alder"), library.trash

        def removed():
            before = len(self.trash.items)
            left = library.remove_runner(self.cfg, "alder")["launcher"]
            return left, self.trash.items[before:]

        def again():
            self.assertEqual(library.add_release(self.cfg, REPO)["runner"], "alder")
            return library.list_runners(self.cfg)[0]["launcher"]
        self.assertEqual(removed(), ("gone", [folder, self.folder("1")]))
        self.assertIsNone(again())
        self.assertEqual(removed(), (None, [folder]))
        again()
        self.take()

        def not_the_launcher(path):
            if "launcher" in path:
                raise library.LibraryError("constructed")
            return real(path)
        with mock.patch.object(library, "trash", not_the_launcher):
            self.assertEqual(removed(), ("kept", [folder]))
        self.assertEqual(again()["name"], "alder-launcher.exe")
        self.put_save("1", "data")
        self.assertEqual(removed(), ("save", [folder]))
        self.assertEqual(again()["name"], "alder-launcher.exe")
        self.assertEqual(launchers.start(self.cfg, "alder")["opened"], "alder-launcher.exe")
        self.take()                                         # the one with the save stays beside the next one
        self.assertEqual(removed(), ("save", [folder, self.folder("2")]), "the user hears of what is left")
        self.assertIsNone(again())

    def test_a_removed_runner_keeps_the_launcher_that_the_user_chose(self):
        launchers.choose(self.cfg, "alder", pe.write_file(os.path.join(self.root, "src", "launcher.exe"), LAUNCHER),
                         told=["copy"])
        self.assertEqual(library.remove_runner(self.cfg, "alder"), {"launcher": None})
        library.add_release(self.cfg, REPO)
        self.assertEqual(library.list_runners(self.cfg)[0]["launcher"]["name"], "launcher.exe")

    def test_none_is_removed_while_it_is_open_or_made_ready(self):
        self.open = [(4711, self.folder("1", "alder-win64", "alder.exe"))]
        self.assertEqual(self.refused("busy", launchers.refuse_while_open, self.cfg, "alder"),
                         "The launcher of alder, or a game from its folder, is still open. Close it first.")
        self.open = []
        launchers.refuse_while_open(self.cfg, "alder")
        with library.activity(launchers.WORK):
            self.refused("busy", launchers.refuse_while_open, self.cfg, "alder")
            self.refused("busy", library.remove_runner, self.cfg, "alder")
        self.assertEqual(self.trash.items, [])


if __name__ == "__main__":
    unittest.main()
