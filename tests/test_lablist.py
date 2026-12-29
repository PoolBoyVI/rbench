# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""lablist.py: the PortWatch Lab's public list of builds, read from a stand-in server on this PC (constructed
entries with invented names). What is taken from it, what a wrong or hostile entry becomes, how often the site is
asked, and what the screen gets when the site cannot be reached."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import http.server
import json
import threading
import unittest
from unittest import mock

from rbench import hostbridge, lablist


def mode(testers, reached="playable", fps=30.0, need=None, **more):
    playable = reached in lablist.PLAYABLE
    return dict({"testers": testers, "lab": {"score": 90 if playable else 5, "reached": reached, "playable": playable},
                 "gta": {"fps": fps, "render": 0.9, "vramGb": 10} if playable else {},
                 "need": need if need is not None else {"perf": 0, "cards": 0, "render": 0, "memory": 0}}, **more)


def entry(name="Alder", repo="example/alder", testers=40, reached="playable", **more):
    shown = mode(testers, reached)
    return dict({"name": name, "repo": repo, "status": "testing", "rt": "on", "reports": testers + 2, "burst": False,
                 "modes": {"on": shown}}, **dict(shown, **more))


def listed(builds, **more):
    return dict({"updated": "2026-02-01T09:00:00.123Z", "builds": builds}, **more)


def only(build, vendor=None):
    found = lablist.read(listed({"alder": build}), vendor)["builds"]
    return found[0] if found else None


class Read(unittest.TestCase):
    def test_what_is_taken(self):
        found = lablist.read(listed({
            "alder": entry(crashesPerHour=0.4, byOs={"Windows": {"reports": 30, "fps": 29}, "Linux": {"reports": 9}},
                           byVendor={"NVIDIA": {"reports": 12, "fps": 25.5}},
                           filters={"NVIDIA": {"lab": {"reached": "world"}}}),
            "birch": entry("Birch", "example/birch", testers=3, reached="menu"),
            "gone": dict(entry("Gone"), status="retired"), "waiting": dict(entry("Waiting"), status="nominated"),
        }), "nvidia")
        self.assertEqual(found["updated_utc"], "2026-02-01T09:00:00Z")
        self.assertEqual([build["id"] for build in found["builds"]], ["alder", "birch"], "open builds, best first")
        alder, birch = found["builds"]
        self.assertEqual(alder, {
            "id": "alder", "name": "Alder", "repo": "example/alder", "address": "example/alder",
            "page": "https://portwatch-vi.xyz/lab/#report/alder", "score": 90, "reached": "playable", "playable": True,
            "fps": 30.0, "testers": 40, "reports": 42, "wanted": 0, "crashes_per_hour": 0.4, "under_review": False,
            "windows_reports": 30, "yours": {"vendor": "NVIDIA", "reports": 12, "fps": 25.5, "reached": "world"}})
        self.assertEqual((birch["playable"], birch["fps"], birch["wanted"], birch["yours"]), (False, None, 22, None))
        self.assertTrue(hostbridge.allowed_url(alder["page"]), "the window can open the Lab's form")

    def test_how_many_testers_are_wanted(self):
        # The Lab counts a build with 25 testers in one ray-tracing mode and every part of its score measured.
        cases = ((mode(24), None, 1), (mode(25), None, 0), (mode(3), mode(30), 0), (mode(3), mode(20), 5),
                 (mode(60, gta={"fps": 30, "render": 0.9}, need={"perf": 0, "render": 0, "memory": 4}), None, 4),
                 (mode(60, gta={"fps": 30, "render": 0.9}, need={}), None, 1),
                 (mode(60, "world", need={"perf": 4}), None, 0), (None, None, 25))
        for on, off, wanted in cases:
            build = entry(modes={"on": on, "off": off}, testers=0, lab={}, rt="none")
            self.assertEqual(only(build)["wanted"], wanted, (on, off))

    def test_an_address_is_a_repository_or_plain_text(self):
        for given, repo, address in (
                ("https://github.com/example/alder/releases", "example/alder",
                 "https://github.com/example/alder/releases"),
                ("forge.example.org/example/alder",) * 3,
                ("https://Forge.example.org/example/alder.git", "forge.example.org/example/alder",
                 "https://Forge.example.org/example/alder.git"),
                ("http://forge.example.org/example/alder", None, "http://forge.example.org/example/alder"),
                ("https://192.0.2.7/example/alder", None, "https://192.0.2.7/example/alder"),
                ("https://alder.local/example/alder", None, "https://alder.local/example/alder"),
                ("rad:zconstructed@example.org", None, "rad:zconstructed@example.org"),
                ("https://github.com.example.org/a/b", "github.com.example.org/a/b",
                 "https://github.com.example.org/a/b"),
                ("example/../alder", None, "example/../alder"), ("javascript:alert(1)", None, "javascript:alert(1)"),
                (None, None, None), (5, None, None), ("", None, None)):
            build = only(entry(repo=given))
            self.assertEqual((build["repo"], build["address"]), (repo, address), given)

    def test_other_peoples_text_is_cleaned(self):
        name = only(entry(name="  Al\u202eder\u200b\n\tof \x00the  <b>wood</b> " + "x" * 500))["name"]
        self.assertTrue(name.startswith("Alder of the <b>wood</b> xxx"), name)
        self.assertLessEqual(len(name), lablist.NAME_CHARS)

    def test_a_wrong_entry_is_left_out_or_loses_the_wrong_part(self):
        for wrong in (None, 5, [], {}, {"status": "testing"}, entry(name=""), entry(name="\u200b"), entry(name=7)):
            self.assertIsNone(only(wrong), wrong)
        for identifier in ("", "../x", "A B", "x" * 81, "a/b"):
            self.assertEqual(lablist.read(listed({identifier: entry()}))["builds"], [], identifier)
        odd = only(entry(testers=True, reports="many", crashesPerHour=float("inf"), lab={"score": 4000, "reached": "moon"},
                         gta={"fps": "30"}, byVendor=[], byOs=5, burst="yes", modes=[], need=3), "amd")
        self.assertEqual((odd["testers"], odd["reports"], odd["crashes_per_hour"], odd["score"], odd["reached"],
                          odd["playable"], odd["fps"], odd["yours"], odd["windows_reports"], odd["under_review"]),
                         (0, 0, None, None, None, False, None, None, 0, False))
        for data in (None, [], {}, {"builds": []}, {"builds": None}):
            with self.assertRaises(ValueError):
                lablist.read(data)
        self.assertIsNone(lablist.read(listed({}, updated="soon"))["updated_utc"])
        many = {"b%d" % index: entry() for index in range(lablist.MAX_BUILDS + 5)}
        self.assertEqual(len(lablist.read(listed(many))["builds"]), lablist.MAX_BUILDS)

    def test_the_list_of_fake_mode(self):
        found = lablist.fake_builds("nvidia")
        self.assertTrue(found["fake"])
        self.assertEqual({build["playable"] for build in found["builds"]}, {True, False})
        self.assertTrue(any(build["wanted"] for build in found["builds"]))
        self.assertTrue(any(build["repo"] is None and build["address"] for build in found["builds"]))


class Site(unittest.TestCase):
    """builds() against a stand-in server."""

    def setUp(self):
        test = self
        self.body, self.status, self.asked = json.dumps(listed({"alder": entry()})).encode("utf-8"), 200, []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                test.asked.append((self.path, dict(self.headers)))
                self.send_response(test.status)
                self.send_header("Content-Length", str(len(test.body)))
                self.end_headers()
                self.wfile.write(test.body)

            def log_message(self, *arguments):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = "http://127.0.0.1:%d/data/community.json" % self.httpd.server_address[1]
        self.now = 1000.0
        clock = mock.patch.object(lablist, "time", mock.Mock(monotonic=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)
        lablist.forget()
        self.addCleanup(lablist.forget)

    def ask(self, **options):
        return lablist.builds(url=self.url, **options)

    def test_the_site_is_asked_seldom(self):
        first = self.ask()
        self.assertEqual(([build["id"] for build in first["builds"]], first["problem"], first["fake"]),
                         (["alder"], None, False))
        self.assertRegex(first["fetched_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual((first["site"], first["title"]), ("https://portwatch-vi.xyz/lab/", "PortWatch Lab"))
        self.now += lablist.FRESH_S - 1
        self.assertIsNone(first["kept_s"])
        self.assertEqual(self.ask(), dict(first, kept_s=lablist.FRESH_S - 1))
        self.assertEqual(len(self.asked), 1, "the kept list was shown")
        self.ask(refresh=True)
        self.assertEqual(len(self.asked), 2)
        self.now += lablist.AGAIN_S - 1
        self.assertEqual(self.ask(refresh=True)["kept_s"], lablist.AGAIN_S - 1, "the screen can say why nothing is new")
        self.assertEqual(len(self.asked), 2, "Refresh asks at most once a minute")
        self.now += lablist.FRESH_S
        self.ask()
        self.assertEqual(len(self.asked), 3)

    def test_nothing_is_told_to_the_site(self):
        self.ask(vendor="nvidia")
        path, headers = self.asked[0]
        self.assertEqual(path, "/data/community.json")
        self.assertEqual({name.lower() for name in headers} - {"host", "connection", "accept-encoding"},
                         {"user-agent", "accept"})

    def test_never_during_a_run(self):
        empty = self.ask(ask=False)
        self.assertEqual((empty["builds"], self.asked), ([], []))
        self.assertIn("while a benchmark", empty["problem"])
        self.ask()
        self.now += 10 * lablist.FRESH_S
        kept = self.ask(ask=False, refresh=True)
        self.assertEqual((len(kept["builds"]), kept["problem"], len(self.asked)), (1, None, 1))

    def test_a_failure_shows_the_last_list_and_says_why(self):
        self.status = 503
        failed = self.ask()
        self.assertEqual(failed["builds"], [])
        self.assertIn("could not be read", failed["problem"])
        self.status = 200
        good = self.ask()
        self.assertIsNone(good["problem"], "a failure is not kept")
        self.now += 2 * lablist.FRESH_S
        for body in (b"<html>", b"[]", b'{"builds": 3}', b"\xff\xfe", b"[" * 200000):
            self.body = body
            again = self.ask()
            self.assertEqual((again["builds"], again["fetched_utc"]), (good["builds"], good["fetched_utc"]), body[:20])
            self.assertIn("a form this rbench does not know", again["problem"])
        self.httpd.shutdown()
        self.httpd.server_close()
        self.assertIn("could not be read", self.ask()["problem"])

    def test_only_the_labs_own_host_is_asked(self):
        found = lablist.builds(url="https://example.org/data/community.json")
        self.assertEqual(found["builds"], [])
        self.assertIn("could not be read", found["problem"])


if __name__ == "__main__":
    unittest.main()
