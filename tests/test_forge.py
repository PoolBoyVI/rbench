# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Repositories on another site than GitHub: which addresses are taken, how a site that runs Forgejo or Gitea is asked,
which hosts a release's file may come from, and what is said when something is in the way. The sites are made up and
answered from a table (tests/fixtures/forge); nothing reaches a network."""
import hashlib
import io
import os
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "forge"))

from forge_fixtures import HUB, JSON, MISSING, QUOTA_PAGE, SITE, STORE, Sites, project, release  # noqa: E402
from rbench import fetch, forge, github  # noqa: E402

PATH = "example-owner/alder"
REPO = "%s/%s" % (SITE, PATH)
ON_HUB = "%s/%s" % (HUB, PATH)
API = "https://%s/api/v1" % SITE
_packed = io.BytesIO()
with zipfile.ZipFile(_packed, "w") as _zip:
    _zip.writestr("alder.exe", b"constructed program")
ZIP = _packed.getvalue()
SUMS = ("%s  alder-win64.zip\n" % hashlib.sha256(ZIP).hexdigest()).encode()
WAY_OUT = "Download the runner's Windows zip yourself, unpack it, and add its program with Pick program."


class Addresses(unittest.TestCase):
    def test_a_repository_on_another_site_carries_its_host(self):
        for text, tag, ref in (
                ("https://forge.example.org/example-owner/alder", None, None),
                ("HTTPS://Forge.Example.org/example-owner/alder.git/", None, None),
                ("forge.example.org/example-owner/alder", None, None),
                (" https://forge.example.org/example-owner/alder/releases?q=1#top ", None, None),
                ("https://forge.example.org/example-owner/alder/releases/tag/v1.0%2Bbuild", "v1.0+build", None),
                ("https://forge.example.org/example-owner/alder/commit/0123abc", None, "0123abc")):
            with self.subTest(text=text):
                self.assertEqual(github.parse_url(text), {"repo": REPO, "tag": tag, "ref": ref})
        self.assertEqual(github.parse_repo(REPO), REPO, "what is kept is read again as the same")
        self.assertEqual(github.parse_repo("https://forge.example.org/Some_One.else/my.repo_2"),
                         "forge.example.org/Some_One.else/my.repo_2")
        self.assertEqual((github.host_of(REPO), github.path_of(REPO), github.name_of(REPO), github.site_name(REPO),
                          github.address(REPO)), (SITE, PATH, "alder", SITE, "https://" + REPO))
        self.assertEqual((github.host_of(PATH), github.path_of(PATH), github.name_of(PATH), github.site_name(PATH),
                          github.address(PATH)), (None, PATH, "alder", "GitHub", "https://github.com/" + PATH))

    def test_only_a_plain_public_name_with_https_is_a_site(self):
        for host in ("http://forge.example.org", "ssh://forge.example.org", "https://forge.example.org:443",
                     "https://forge.example.org:8443", "https://someone" + "@forge.example.org", "https://192.0.2.7",
                     "https://0x7f.1", "https://2130706433", "https://[2001:db8::1]", "https://localhost",
                     "https://alder.localhost", "https://intranet", "https://alder.local", "https://alder.internal",
                     "https://alder.lan", "https://alder.home.arpa", "https://forge.example.org.",
                     "https://-a.example.org", "https://f\u00f6rge.example.org", "https://forge_1.example.org",
                     "https://a..example.org", "192.0.2.7", "alder.local"):
            with self.subTest(host=host):
                with self.assertRaises(github.BadRepo) as caught:
                    github.parse_repo(host + "/example-owner/alder")
                self.assertIn("https://codefloe.com/owner/name", str(caught.exception))

    def test_githubs_other_hosts_are_no_site_of_this_kind(self):
        for text in ("https://gist.github.com/example-owner/alder", "https://api.github.com/repos/example-owner/alder",
                     "raw.githubusercontent.com/example-owner/alder/main/x"):
            with self.subTest(text=text), self.assertRaises(github.BadRepo) as caught:
                github.parse_url(text)
            self.assertEqual(str(caught.exception), "not a GitHub repository address (expected "
                                                    "https://github.com/owner/name): " + text)

    def test_a_sites_list_of_projects_is_told_as_such(self):
        for text in ("https://forge.example.org/explore/repos", "https://forge.example.org/Explore/repos?q=alder",
                     "forge.example.org/example-owner"):
            with self.subTest(text=text), self.assertRaises(github.BadRepo) as caught:
                github.parse_repo(text)
            self.assertEqual(str(caught.exception), "this is not the page of a project: %s. Open the project on "
                             "forge.example.org and paste the address of its page, which looks like "
                             "https://forge.example.org/owner/name" % text)
        self.assertEqual(github.parse_repo("explore/repos"), "explore/repos", "an owner on GitHub may be called so")

    def test_an_address_there_must_name_a_repository(self):
        for path in ("", "/", "/example-owner", "/example-owner/..", "/a b/alder", "/example-owner/al%2fder"):
            with self.subTest(path=path):
                with self.assertRaises(github.BadRepo) as caught:
                    github.parse_repo("https://forge.example.org" + path)
                self.assertIn("forge.example.org", str(caught.exception))

    def test_a_site_by_its_name_or_by_any_address_on_it(self):
        for text in ("forge.example.org", " https://Forge.Example.org/ ", "https://forge.example.org/explore/repos?q=x",
                     "forge.example.org/example-owner/alder", "HTTP://forge.example.org", "http://forge.example.org/x"):
            with self.subTest(text=text):
                self.assertEqual(github.parse_site(text), SITE)
        for text, said in (("", "type the name of a site, such as codefloe.com"), (None, "type the name of a site"),
                           ("ftp://forge.example.org", "this is not the address of a public site: ftp://forge."),
                           ("192.0.2.7", "without a port or a user name"), ("nas.local", "not the address of a public"),
                           ("forge.example.org:8443", "without a port"), ("alder birch", "not the address of a public"),
                           ("github.com", "rbench does not search GitHub"), ("https://www.github.com/x", "under Downl"),
                           ("gist.github.com", "rbench does not search GitHub")):
            with self.subTest(text=text), self.assertRaises(github.BadRepo) as caught:
                github.parse_site(text)
            self.assertIn(said, str(caught.exception))

    def test_where_the_files_of_a_release_without_files_are(self):
        link = "https://%s/releases/download/v1.0.0/%s"
        there = {"host": HUB, "repo": ON_HUB, "address": "https://" + ON_HUB}
        for body, repo, found in (
                ("Files: [Windows](%s)." % link % (ON_HUB, "alder-win64.zip"), REPO, there),
                ("- **[a](%s)**" % link % ("hub.example.net/Example-Owner/Alder", "a.zip"), REPO, dict(
                    there, repo="hub.example.net/Example-Owner/Alder",
                    address="https://hub.example.net/Example-Owner/Alder")),
                ("They are at %s." % link % (ON_HUB, "alder.zip"), REPO, there),
                (link % ("github.com/" + PATH, "alder.zip"), REPO, {
                    "host": "github.com", "repo": PATH, "address": "https://github.com/" + PATH}),
                (link % (ON_HUB, "alder.zip"), PATH, there),
                (link % (REPO, "alder.zip"), REPO, None),                       # here
                (link % (HUB + "/someone-else/alder", "alder.zip"), REPO, None),
                (link % (ON_HUB, "alder.tar.gz"), REPO, None),
                ("https://%s/releases/tag/v1.0.0" % ON_HUB, REPO, None),
                ((link % (ON_HUB, "alder.zip")).replace("https", "http"), REPO, None),
                (link % ("192.0.2.7/" + PATH, "alder.zip"), REPO, None),
                ("https://" * 3000 + "x" * 2000, REPO, None), ("", REPO, None), (None, REPO, None)):
            with self.subTest(body=str(body)[:80], repo=repo):
                self.assertEqual(github.elsewhere({"body": body, "assets": []}, repo), found)
        self.assertIsNone(github.elsewhere({"body": link % (ON_HUB, "a.zip"), "assets": [{"name": "a.zip"}]}, REPO),
                          "a release with files has them")


class Case(unittest.TestCase):
    def setUp(self):
        self.sites = Sites().use(self)
        self.site = github.site(REPO)

    def refused(self, kind, call, *args, **options):
        """The sentence of the error, which is exactly of this kind."""
        with self.assertRaises(github.GitHubError) as caught:
            call(*args, **options)
        self.assertIs(type(caught.exception), kind, caught.exception)
        return str(caught.exception)


class Asking(Case):
    def test_one_client_for_each_site(self):
        self.assertIs(github.site(REPO), self.site)
        self.assertIsNot(github.site(ON_HUB), self.site)
        self.assertIs(github.site(PATH), github.client())
        self.assertEqual((self.site.name, github.site(PATH).name), (SITE, "GitHub"))

    def test_a_site_that_runs_forgejo_or_gitea_is_known_by_its_version(self):
        for version in ("17.0.5+gitea-1.22.0", "1.22.3", "7.0.0-dev-123"):
            github.configure(None)
            self.sites.json(API + "/version", {"version": version})
            github.site(REPO).meet()
        self.sites.asked.clear()
        github.site(REPO).meet()
        self.assertEqual(self.sites.asked, [], "it is asked once")

    def test_a_site_of_another_kind_is_refused_with_the_way_out(self):
        page = {"Content-Type": "text/html"}
        for status, headers, body in ((200, page, b"<html>"), (404, page, b"<html>"), (410, page, b""),
                                      (200, JSON, b"[]"), (200, JSON, b'{"version": 3}'),
                                      (200, JSON, b'{"version": "soon"}'), (200, JSON, b'{"name": "x"}')):
            with self.subTest(status=status, body=body):
                self.sites.add(API + "/version", status, headers, body)
                said = self.refused(forge.NotForge, self.site.meet)
                self.assertEqual(said, "forge.example.org does not answer as a site that runs Forgejo or Gitea. rbench "
                                       "can look only into those and into GitHub. " + WAY_OUT)
        for status in (401, 403):
            self.sites.add(API + "/version", status, page, b"<html>")
            self.assertEqual(self.refused(forge.NotForge, self.site.meet), "forge.example.org does not show its projects "
                             "to rbench, which has no account there (%d). %s" % (status, WAY_OUT))

    def test_a_site_that_is_down_or_moved_is_not_called_one_of_another_kind(self):
        self.sites.add(API + "/version", 502, {}, b"<html>")
        self.assertEqual(self.refused(github.ApiError, self.site.meet),
                         "forge.example.org answered 502 for its projects; try again later")
        self.sites.add(API + "/version", 301, {"Location": "https://%s/api/v1/version" % HUB})
        self.assertIn("forge.example.org sends rbench on to another place (https://hub.example.net/api/v1/version)",
                      self.refused(github.ApiError, self.site.meet))
        self.assertNotIn(HUB, self.sites.hosts())
        with mock.patch.object(self.sites, "open", side_effect=fetch.NetworkError("could not reach it: timed out")):
            self.assertEqual(self.refused(github.Unreachable, self.site.meet),
                             "forge.example.org cannot be reached: could not reach it: timed out")

    def test_a_site_that_answers_slowly_is_waited_for_only_so_long(self):
        end = threading.Event()
        self.addCleanup(end.set)

        class Drops(io.BytesIO):
            def read1(self, _size=-1):
                return b"" if end.wait(0.01) else super().read1(1)

        def head(url, *_args):
            end.wait(10)
            raise fetch.NetworkError("nobody waits for this any more")

        def body(url, *_args):
            return fetch.Response(200, JSON, url, Drops(b" " * 1000))
        for answer in (head, body):
            with self.subTest(answer.__name__), mock.patch.object(self.sites, "open", side_effect=answer), \
                    mock.patch.object(forge, "ANSWER_S", 1):
                self.assertEqual(self.refused(github.Unreachable, github.latest_tag, REPO), "forge.example.org takes "
                                 "too long to answer: rbench stopped waiting after 1 seconds. Try again later")

    def test_what_cannot_be_read_is_one_plain_sentence(self):
        at, said = "%s/repos/%s" % (API, PATH), "forge.example.org sent an answer that rbench cannot read"
        one = {"tag_name": "v1.0.0", "assets": []}
        self.sites.json(at + "/releases?limit=30", [])
        for path, call, answers in (
                ("/releases?limit=30", github.releases, ([dict(one, assets=["a.zip"])], [dict(one, assets=5)])),
                ("/releases/tags/v1", lambda repo: github.release(repo, "v1"), ({"tag_name": "v1\n"}, {"assets": [1]})),
                ("", github.repo_info, ({"full_name": PATH, "owner": "example-owner"},)),
                ("/git/trees/abc?recursive=true&per_page=1000&page=1", lambda repo: self.site.tree(repo, "abc"),
                 ({"tree": ["src"]}, {"tree": 5}, {"tree": [{"type": "blob"}]}))):
            for answer in answers:
                with self.subTest(answer=answer):
                    self.sites.json(at + path, answer)
                    self.assertEqual(self.refused(github.ApiError, call, REPO), said)
        self.sites.add(at, 200, JSON, b"[" * 200000)
        self.assertIn("is not JSON", self.refused(github.ApiError, github.repo_info, REPO))

    def test_releases_come_from_the_sites_api_alone(self):
        self.sites.publish(SITE, PATH, [
            release("v1.1.0-beta", {"a.zip": ZIP}, prerelease=True, published="2026-04-01T10:00:00Z"),
            release("v1.0.0", {"alder-win64.zip": ZIP, "SHA256SUMS.txt": SUMS})])
        [stable] = github.releases("https://%s" % REPO)
        self.assertEqual([one["tag"] for one in github.releases(REPO, include_pre=True)], ["v1.1.0-beta", "v1.0.0"])
        self.assertEqual((stable["tag"], stable["prerelease"], stable["html_url"]),
                         ("v1.0.0", False, "https://%s/releases/tag/v1.0.0" % REPO))
        asset = github.pick_asset(stable)
        self.assertEqual((asset["name"], asset["size"], asset["sha256"]), ("alder-win64.zip", len(ZIP), None))
        self.assertEqual(github.checksum_sources(stable, asset), ["SHA256SUMS.txt"])
        info = github.repo_info(REPO)
        self.assertEqual((info["repo"], info["description"], info["license"]), (REPO, "A constructed project.", None))
        self.assertEqual(github.release(REPO, "v1.0.0")["tag"], "v1.0.0")
        self.assertEqual(self.sites.paths(), [
            "%s/api/v1/repos/%s%s" % (SITE, PATH, rest) for rest in
            ("/releases?limit=30", "/releases?limit=30", "", "/releases/tags/v1.0.0")])
        self.assertNotIn("X-GitHub-Api-Version", self.sites.asked[0][2])

    def test_a_release_is_dated_in_utc_and_the_newest_comes_first_whatever_zone_the_site_writes(self):
        # The night the clocks go back: by its text the older of the two would come first.
        self.sites.publish(SITE, PATH, [
            release("v1.0.0", {"a.zip": ZIP}, published="2026-10-25T02:50:00+02:00"),
            release("v1.1.0", {"a.zip": ZIP}, published="2026-10-25T02:10:00+01:00")])
        self.assertEqual([(one["tag"], one["published_utc"]) for one in github.releases(REPO)],
                         [("v1.1.0", "2026-10-25T01:10:00Z"), ("v1.0.0", "2026-10-25T00:50:00Z")])
        # A release that names no day of its own is sorted by the day it was made.
        kept = self.site.record({"tag_name": "v1", "assets": [], "created_at": "2026-10-25T02:50:00+02:00"})
        self.assertEqual((kept["published_utc"], kept["created_utc"]), (None, "2026-10-25T00:50:00Z"))
        for damaged in (5, "2026", None):       # a date that cannot be read is no date, and hides no release
            kept = self.site.record({"tag_name": "v1", "assets": [], "published_at": damaged, "created_at": damaged})
            self.assertEqual((kept["published_utc"], kept["created_utc"]), (None, None))

    def test_a_digest_the_site_names_is_no_check_and_a_size_of_nothing_is_not_known(self):
        kept = self.site.record({"tag_name": "v1", "assets": [
            {"name": "alder.zip", "size": 0, "digest": "sha256:" + "0" * 64, "type": "external"}]})
        self.assertEqual((kept["assets"][0]["size"], kept["assets"][0]["digest"], kept["assets"][0]["sha256"]),
                         (None, None, None))
        self.assertEqual(github.checksum_sources(kept, kept["assets"][0]), [])

    def test_a_name_that_could_turn_the_sentence_about_the_hosts_is_left_out(self):
        self.sites.publish(SITE, PATH, [release("v2.0.0\u202e", {"a.zip": ZIP}), release("v1.0.0", {
            "alder\u202e-win64.zip": ZIP, "f\u00f6hre-win64.zip": ZIP, "alder\n.zip": ZIP})])
        self.assertEqual([(one["tag"], [asset["name"] for asset in one["assets"]]) for one in github.releases(REPO)],
                         [("v1.0.0", ["f\u00f6hre-win64.zip"])])
        # Nor is a name without end shown, and the newest release's tag has the same rule.
        long = {"a" * 116 + ".zip": ZIP, "a" * 117 + ".zip": ZIP}
        self.sites.publish(SITE, PATH, [release("v" * 121, {"a.zip": ZIP}), release("v" * 120, long)])
        [one] = github.releases(REPO)
        self.assertEqual((len(one["tag"]), [len(asset["name"]) for asset in one["assets"]]), (120, [120]))
        for tag in ("v" * 120, "v" * 121, "v2\u202e", "v2\nv3", ["v2"]):
            self.sites.json("%s/repos/%s/releases/latest" % (API, PATH), {"tag_name": tag})
            self.assertEqual(github.latest_tag(REPO), tag if tag == "v" * 120 else None)

    def test_a_site_cannot_name_releases_and_files_without_end(self):
        many = [{"tag_name": "v%d" % number} for number in range(100)]
        self.sites.json("%s/repos/%s/releases?limit=30" % (API, PATH), many)
        self.assertEqual(len(github.releases(REPO)), 30)
        # Of files with one name the first counts, so that a file has a handful of checksum files at most.
        sums = [{"name": name, "browser_download_url": "https://%s/%d" % (SITE, number)} for number, name in
                enumerate(["SHA256SUMS.txt", "SHA256SUMS.txt", "sha256sums.TXT"] * 100)]
        kept = self.site.record({"tag_name": "v1", "assets": [{"name": "alder.zip"}] + sums})
        self.assertEqual([(asset["name"], asset["url"][-2:]) for asset in kept["assets"][1:]],
                         [("SHA256SUMS.txt", "/0")])

    def test_the_newest_release_costs_one_request(self):
        self.sites.publish(SITE, PATH, [release("v1.0.0")])
        self.assertEqual(github.latest_tag(REPO), "v1.0.0")
        self.assertEqual(self.sites.paths(), ["%s/api/v1/repos/%s/releases/latest" % (SITE, PATH)])

    def test_no_release_and_no_repository_are_told_apart(self):
        self.sites.publish(SITE, PATH, [release("v1.0.0-beta", prerelease=True)])
        self.assertIsNone(github.latest_tag(REPO))
        self.sites.add("%s/repos/%s" % (API, PATH), 404, JSON, MISSING)
        self.assertEqual(self.refused(github.NotFound, github.latest_tag, REPO),
                         "example-owner/alder was not found on forge.example.org, or it is private")

    def test_a_page_of_the_sites_projects(self):
        self.sites.lists(SITE, "limit=50&page=1&sort=updated&order=desc", [
            project(PATH, description="Mods\n and \u202emore", avatar_url="https://hub.example.net/x.png"),
            project("someone/Birch.2", description=None, stars_count=0, release_counter=0, fork=True, archived=True),
            project("copies/spruce", mirror=True, updated_at="2026-03-01T01:30:00+02:00"),
            project("copies/rowan", description="Read-only copy of example.com/x/rowan", topics=None),
            project("copies/juniper", description="Frozen read-only copy of example.com/x", has_releases=False),
            project("copies/alder", description="For Windows. Mirror of example.com/x/alder (full history there)"),
            project("copies/birch", description="Runs a mirror of the game's menu, and/or a read-only copy of it")],
            total=1551, more=True)
        found = github.projects("https://forge.example.org/explore")
        self.assertEqual((found["site"], found["word"], found["read"], found["total"], found["more"]),
                         (SITE, "", 7, 1551, True))
        self.assertEqual(found["projects"][0], {
            "repo": REPO, "address": "https://" + REPO, "name": PATH, "about": "Mods and more", "stars": 3,
            "updated_utc": "2026-03-01T10:00:00Z", "releases": 2, "fork": False, "copy": False, "archived": False})
        shown = [[one[key] for key in ("name", "about", "stars", "updated_utc", "releases", "fork", "copy", "archived")]
                 for one in found["projects"][1:5]]
        self.assertEqual(shown, [
            ["someone/Birch.2", "", 0, "2026-03-01T10:00:00Z", 0, True, False, True],
            ["copies/spruce", "A constructed project.", 3, "2026-02-28T23:30:00Z", 2, False, True, False],
            ["copies/rowan", "Read-only copy of example.com/x/rowan", 3, "2026-03-01T10:00:00Z", 2, False, True, False],
            # its page of releases is switched off
            ["copies/juniper", "Frozen read-only copy of example.com/x", 3, "2026-03-01T10:00:00Z", 0, False, True,
             False]])
        self.assertEqual([one["copy"] for one in found["projects"][5:]], [True, False], "a copy of a project says so")
        self.assertEqual(self.sites.hosts(), [SITE, SITE], "its kind and its list, and no picture")

    def test_the_order_and_the_word_that_a_site_is_asked_for(self):
        for sort, asked in (("updated", "sort=updated&order=desc"), ("stars", "sort=stars&order=desc"),
                            ("name", "sort=alpha&order=asc")):
            self.sites.lists(SITE, "limit=50&page=3&" + asked, [project(PATH)])
            found = github.projects(SITE, " , ", sort, 3)
            self.assertEqual((len(found["projects"]), found["total"], found["more"]), (1, 1, False))
        # The site takes several words for one text with a space in it, and a comma for "or".
        asked = "limit=50&page=1&sort=updated&order=desc&q=%s&includeDesc=true"
        self.sites.lists(SITE, asked % "windows", [
            project("example-owner/alder", description="Runs on Windows."),
            project("example-owner/birch", description="For Windows, a fork of ALDER."),
            project("example-owner/spruce", description="For Windows.", topics=["alder-mod"]),
            project("example-owner/rowan", description="For Windows." + " " * 3000 + "Not alder."),
            project("example-owner/juniper", description="For Windows.")], total=77)
        for words in ("Alder windows", "windows,alder ", "alder  Windows alder"):
            found = github.projects(SITE, words)
            self.assertEqual([one["name"][14:] for one in found["projects"]], ["alder", "birch", "spruce", "rowan"])
            self.assertEqual((found["word"], found["read"], found["total"]), ("windows", 5, 77), "what the site sent")
        self.sites.lists(SITE, asked % "f%C3%B6hre%26q%3D", [])
        self.assertEqual(github.projects(SITE, "F\u00f6hre&q=")["projects"], [])
        self.sites.json(API + "/repos/search?" + asked % "alder", {"ok": True, "data": None})
        found = github.projects(SITE, "alder")
        self.assertEqual((found["projects"], found["read"], found["total"], found["more"]), ([], 0, None, False))
        self.sites.lists(SITE, "limit=50&page=9&sort=updated&order=desc", [], total=1551, more=True)
        self.assertFalse(github.projects(SITE, page=9)["more"], "a part with nothing in it is the end")

    def test_a_word_that_is_an_owners_name_does_not_hide_the_project(self):
        # The site does not look at who owns a project, and it is asked for the longest word first.
        def lists(word, *found, page=1, **more):
            self.sites.lists(SITE, "limit=50&page=%d&sort=updated&order=desc&q=%s&includeDesc=true" % (page, word),
                             list(found), **more)

        def words_of(text, **asked):
            self.sites.asked.clear()
            found = github.projects(SITE, text, **asked)
            sent = [path.split("&q=")[1].split("&")[0] for path in self.sites.paths() if "&q=" in path]
            return sent, found["word"], [one["name"] for one in found["projects"]]
        lists("alder", project(PATH), project("someone/alder"), project("someone/alder-2"), total=70, more=True)
        lists("alder", project("someone/alder-3"), page=2, total=70)
        lists("someone", total=0)
        lists("example-owner", project("another/rowan", description="Thanks to example-owner."), total=1)
        both = ["alder"], "alder", ["someone/alder", "someone/alder-2"]
        self.assertEqual(words_of("someone alder"), (["someone"] + both[0],) + both[1:])
        self.assertEqual(words_of("alder example-owner"), (["example-owner", "alder"], "alder", [PATH]),
                         "also when the longest word finds others")
        self.assertEqual(words_of("someone alder", page=2, word="alder"), (["alder"], "alder", ["someone/alder-3"]))
        # Two words are tried and no more; and a list that goes on may still have what is looked for.
        self.assertEqual(words_of("someone example-owner at"), (["example-owner", "someone"], "someone", []))
        lists("example-owner", project("another/rowan"), total=99, more=True)
        self.assertEqual(words_of("alder example-owner"), (["example-owner"], "example-owner", []))
        self.assertEqual(words_of("someone someone"), (["someone"], "someone", []), "one word, asked for once")

    def test_a_project_that_rbench_could_not_look_up_is_left_out(self):
        asked, long = "limit=50&page=1&sort=updated&order=desc", "a" * 60
        self.sites.lists(SITE, asked, [project(name) for name in (
            "example-owner/al\u202eder", "example-owner/alder\n", "example-owner/alder.git", "explore/repos",
            "example-owner/a b", "../alder", "example-owner/alder/x", long + "/" + long, PATH)])
        found = github.projects(SITE)
        self.assertEqual(([one["name"] for one in found["projects"]], found["read"]), ([PATH], 9))
        # Nor does a site fill the page: 50 projects at a time, and a short line of what each says of itself.
        self.sites.lists(SITE, asked, [project("o/p%d" % number, description="word " * 9999) for number in range(300)])
        found = github.projects(SITE)
        self.assertEqual((len(found["projects"]), found["read"], len(found["projects"][0]["about"])), (50, 50, 202))
        self.assertTrue(found["projects"][0]["about"].endswith("word word..."))

    def test_a_list_of_projects_that_cannot_be_read_is_one_plain_sentence(self):
        asked = "limit=50&page=1&sort=updated&order=desc"
        self.sites.lists(SITE, asked, [])
        for data in ([1], ["x"], 5, "text", {"a": 1}, [project(PATH, stars_count="3")],
                     [project(PATH, stars_count=True)], [project(PATH, stars_count=10 ** 400)],
                     [project(PATH, release_counter=-1)], [{"full_name": PATH}],
                     [project(PATH, updated_at=5)], [project(PATH, updated_at="2026-03-01T10:00:00")],
                     [project(PATH, updated_at="0001-01-01T00:00:00+02:00")], [project(PATH, description=5)]):
            with self.subTest(data=str(data)[:80]):
                self.sites.json("%s/repos/search?%s" % (API, asked), {"ok": True, "data": data})
                self.assertEqual(self.refused(github.ApiError, github.projects, SITE),
                                 "forge.example.org sent an answer that rbench cannot read")
        self.sites.json("%s/repos/search?%s" % (API, asked), [])
        self.assertIn("rbench cannot read", self.refused(github.ApiError, github.projects, SITE))
        self.sites.add("%s/repos/search?%s" % (API, asked), 403, {}, b"")
        self.assertIn("does not show its projects to rbench", self.refused(forge.NotForge, github.projects, SITE))

    def test_only_a_site_of_this_kind_is_asked_for_its_projects(self):
        self.sites.add(API + "/version", 200, {"Content-Type": "text/html"}, b"<html>")
        self.assertIn("does not answer as a site that runs Forgejo or Gitea",
                      self.refused(forge.NotForge, github.projects, SITE))
        self.assertEqual(self.sites.paths(), [SITE + "/api/v1/version"])
        self.sites.lists(SITE, "limit=50&page=1&sort=updated&order=desc", [])
        self.sites.add(API + "/repos/search?limit=50&page=2&sort=updated&order=desc", 429, {"Retry-After": "90"}, b"")
        github.projects(SITE)
        self.sites.asked.clear()
        for _press in range(3):
            self.assertIn("request limit", self.refused(github.RateLimited, github.projects, SITE, "", "updated", 2))
        self.assertEqual(len(self.sites.asked), 1, "it is left alone for as long as it asks for")

    def test_branches_and_tags_by_git(self):
        sha = "0123456789abcdef0123456789abcdef01234567"
        line = ("%s HEAD\0symref=HEAD:refs/heads/main\n" % sha).encode()
        self.sites.refs(SITE, PATH, b"%04x%s0000" % (len(line) + 4, line))
        found = github.ls_remote(REPO)
        self.assertEqual((found["repo"], found["head"], found["default_branch"]), (REPO, sha, "main"))
        self.sites.add("https://%s.git/info/refs?service=git-upload-pack" % REPO, 401, {}, b"Unauthorized")
        self.assertIn("was not found on forge.example.org, or it is private",
                      self.refused(github.NotFound, github.ls_remote, REPO))

    def test_the_files_of_a_commit_by_the_api(self):
        files = {"src/%04d.rs" % number: "" for number in range(2300)}
        files["crates/a b/Cargo.toml"] = "[package]\nname = \"f\u00f6hre\"\n"
        self.sites.tree(SITE, PATH, "0" * 40, {path.replace(" ", "%20"): text for path, text in files.items()})
        listed = {entry["path"].replace("%20", " ") for entry in self.site.tree(REPO, "0" * 40)}
        self.assertEqual(listed, set(files))
        self.assertEqual(len(self.sites.asked), 3, "a page holds a thousand")
        self.assertEqual(self.site.file_at(REPO, "0" * 40, "crates/a b/Cargo.toml", 1 << 20).decode("utf-8"),
                         files["crates/a b/Cargo.toml"])
        self.assertIn("is larger than 5 bytes", self.refused(
            github.ApiError, self.site.file_at, REPO, "0" * 40, "crates/a b/Cargo.toml", 5))
        self.assertEqual(set(self.sites.hosts()), {SITE})

    def test_a_site_that_says_too_many_requests_is_left_alone(self):
        clock = mock.Mock(monotonic=lambda: self.now, time=lambda: 1767225600.0 + self.now)     # 2026-01-01 00:00 UTC
        self.now = 0.0
        for asks, says, quiet in (({}, "for now; try again later", 60),
                                  ({"Retry-After": "600"}, "until 2026-01-01 00:10 UTC; try again then", 600),
                                  ({"Retry-After": "5"}, "until 2026-01-01 00:01 UTC; try again then", 60),
                                  ({"Retry-After": "\u00b2"}, "for now; try again later", 60),
                                  ({"Retry-After": "200000"}, "for now; try again later", 3600)):
            with self.subTest(asks=asks), mock.patch.object(forge, "time", clock):
                github.configure(None)
                self.now = 0.0
                self.sites.publish(SITE, PATH, [release("v1.0.0")])
                self.sites.add("%s/repos/%s/releases/latest" % (API, PATH), 429, asks, b"")
                said = self.refused(github.RateLimited, github.latest_tag, REPO)
                self.assertEqual(said, "forge.example.org's request limit for this network is used up %s" % says)
                self.sites.asked.clear()
                self.now = quiet - 0.1
                for call in (github.latest_tag, github.releases, github.ls_remote):
                    self.assertEqual(self.refused(github.RateLimited, call, REPO), said)
                self.assertEqual(self.sites.asked, [])
                self.now = quiet + 0.1
                self.assertEqual([one["tag"] for one in github.releases(REPO)], ["v1.0.0"])


class Files(Case):
    """Where a release's file may come from."""

    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="rb-forge-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def publish(self, files=None, store=None):
        self.sites.publish(SITE, PATH, [release("v1.0.0", files or {"alder-win64.zip": ZIP, "SHA256SUMS.txt": SUMS})],
                           store=store)
        [self.release] = github.releases(REPO)
        self.asset = github.pick_asset(self.release)
        self.sites.asked.clear()

    def at(self, name="alder-win64.zip"):
        return "https://%s/releases/download/v1.0.0/%s" % (REPO, name)

    def hosts(self):
        return self.site.file_hosts(self.release, self.asset)

    def download(self, *hosts, sha256=None):
        return self.site.download(self.release, self.asset, self.folder, sha256, hosts)

    def test_the_hosts_are_known_before_anything_is_downloaded(self):
        self.publish()
        self.assertEqual(self.hosts(), [SITE])
        self.publish(store=STORE)
        self.assertEqual(self.hosts(), [SITE, STORE])
        self.assertEqual(self.sites.hosts(), [SITE, SITE], "the file and the checksum file: the store is not asked")

    def test_the_checksum_file_may_lie_on_a_host_of_its_own(self):
        self.publish(store=STORE)
        self.sites.add(self.at("SHA256SUMS.txt"), 302, {"Location": "https://sums.example.com/x"})
        self.assertEqual(self.hosts(), [SITE, STORE, "sums.example.com"])

    def test_a_cancel_ends_the_wait_for_the_site_at_once(self):
        self.publish()
        end, cancel, over = threading.Event(), threading.Event(), []
        self.addCleanup(end.set)

        def late(*_args):
            cancel.set()
            end.wait(10)
            over.append(True)
            raise fetch.NetworkError("nobody waits for this any more")
        with mock.patch.object(self.sites, "open", side_effect=late), self.assertRaises(fetch.Cancelled):
            self.site.file_hosts(self.release, self.asset, cancel)
        self.assertEqual(over, [], "the site has still not answered")

    def test_a_way_round_on_the_site_itself_is_followed(self):
        self.publish(files={"alder-win64.zip": ZIP})
        self.sites.add(self.at(), 303, {"Location": "/attachments/0123"})
        self.sites.add("https://%s/attachments/0123" % SITE, 302, {"Location": "https://%s/0123" % STORE})
        self.assertEqual(self.hosts(), [SITE, STORE])

    def test_an_address_that_is_no_public_one_is_refused(self):
        for location in ("http://%s/x" % STORE, "https://192.0.2.7/x", "https://%s:8443/x" % STORE,
                         "https://localhost/x", "https://someone" + "@files.example.com/x", "ftp://%s/x" % STORE,
                         "https://[::1"):
            self.publish()
            self.sites.add(self.at(), 302, {"Location": location})
            with self.subTest(location=location):
                said = self.refused(github.ApiError, self.hosts)
                self.assertIn("forge.example.org gives an address for alder-win64.zip that rbench does not use", said)
                said = self.refused(github.ApiError, self.download, SITE, STORE)
                self.assertIn("It takes files only by https from a host with a public name", said)
                self.assertEqual(os.listdir(self.folder), [])
        self.assertEqual(set(self.sites.hosts()), {SITE})

    def test_a_download_uses_exactly_the_hosts_that_were_agreed_to(self):
        self.publish(store=STORE)
        self.assertEqual(self.site.download_hosts(self.release, self.asset, [SITE, STORE]), (SITE, STORE))
        info = self.download(SITE, STORE)
        self.assertEqual((info["bytes"], info["sha256"]), (len(ZIP), hashlib.sha256(ZIP).hexdigest()))
        self.sites.asked.clear()
        for agreed, needed in (((SITE,), [SITE, STORE]), ((SITE, "old.example.com"), [SITE, STORE])):
            with self.assertRaises(forge.HostsNeeded) as caught:
                self.download(*agreed)
            self.assertEqual(caught.exception.question, {"hosts": needed, "tag": "v1.0.0", "asset": "alder-win64.zip",
                                                         "site": SITE})
        with self.assertRaises(forge.HostsNeeded) as caught:
            self.site.download_hosts(self.release, self.asset, None)
        self.assertEqual(caught.exception.question["hosts"], [SITE, STORE])
        self.assertIn("alder-win64.zip of v1.0.0 comes from forge.example.org and files.example.com, and you have not "
                      "agreed to that yet, so nothing was downloaded", str(caught.exception))
        self.assertNotIn(STORE, self.sites.hosts())

    def test_a_store_that_sends_on_to_another_host_is_asked_about_too(self):
        self.publish(files={"alder-win64.zip": ZIP}, store=STORE)
        there = self.sites.routes[self.at()][1]["Location"]
        self.sites.add(there, 302, {"Location": "https://more.example.com/x"})
        with self.assertRaises(forge.HostsNeeded) as caught:
            self.download(SITE, STORE)
        self.assertEqual(caught.exception.question["hosts"], [SITE, STORE, "more.example.com"])
        self.assertNotIn("more.example.com", self.sites.hosts())
        # And that one on to a further one: the hosts agreed to before stay, or the question would never end.
        self.sites.add("https://more.example.com/x", 302, {"Location": "https://last.example.com/x"})
        with self.assertRaises(forge.HostsNeeded) as caught:
            self.download(SITE, STORE, "more.example.com")
        self.assertEqual(sorted(caught.exception.question["hosts"]),
                         sorted([SITE, STORE, "more.example.com", "last.example.com"]))
        self.assertEqual(caught.exception.question["hosts"][0], SITE)

    def test_only_a_list_of_public_hosts_is_an_agreement(self):
        self.publish(store=STORE)
        for agreed in (5, "forge.example.org", {SITE: 1}, [SITE, "127.0.0.1"], [SITE, "router.lan"], [SITE + "\n"],
                       [None]):
            with self.subTest(agreed=agreed), self.assertRaises(forge.HostsNeeded):
                self.site.download_hosts(self.release, self.asset, agreed)

    def test_a_file_that_rbench_could_not_unpack_is_not_downloaded(self):
        self.publish(files={"alder-win64.zip": ZIP})
        said = "alder-win64.zip has more than 2.1 GB, and rbench takes no larger file"
        self.asset["size"] = 2 ** 31 + 1
        for call in (self.hosts, lambda: self.download(SITE)):
            self.assertEqual(self.refused(github.ApiError, call), said)
        self.assertEqual(self.sites.asked, [])
        self.asset["size"] = None
        with mock.patch.object(forge, "MAX_FILE_BYTES", len(ZIP) - 1):
            self.assertIn("rbench takes no larger file", self.refused(github.ApiError, self.download, SITE))
        self.assertEqual(os.listdir(self.folder), [])

    def test_the_checksum_file_is_read_from_the_same_hosts_and_must_name_the_file(self):
        self.publish(store=STORE)
        found = github.expected_sha256(REPO, self.release, self.asset, None, (SITE, STORE))
        self.assertEqual((found["sha256"], found["checked_by"]), (hashlib.sha256(ZIP).hexdigest(), ["SHA256SUMS.txt"]))
        with self.assertRaises(forge.HostsNeeded):
            github.expected_sha256(REPO, self.release, self.asset, None, (SITE,))
        self.publish(files={"alder-win64.zip": ZIP, "SHA256SUMS.txt": b"%s  another.zip\n" % (b"0" * 64)})
        said = self.refused(github.ApiError, github.expected_sha256, REPO, self.release, self.asset, None, (SITE,))
        self.assertEqual(said, "SHA256SUMS.txt of v1.0.0 gives no SHA-256 for alder-win64.zip, so the file could not be "
                               "checked and was not downloaded. " + WAY_OUT)
        self.sites.add(self.at("SHA256SUMS.txt"), *QUOTA_PAGE)
        self.assertIn("gives no more downloads for now (429)", self.refused(
            github.ApiError, github.expected_sha256, REPO, self.release, self.asset, None, (SITE,)))

    def test_what_was_not_checked_is_said(self):
        self.assertEqual(self.site.unchecked({"name": "a.zip", "size": 5}), "the release on forge.example.org gives "
                         "no SHA-256 for a.zip: rbench can check only its size")
        self.assertEqual(self.site.unchecked({"name": "a.zip", "size": None}), "the release on forge.example.org "
                         "gives no SHA-256 for a.zip and no size: rbench cannot check the file")

    def test_a_file_that_does_not_come_is_said_plainly(self):
        self.publish(files={"alder-win64.zip": ZIP}, store=STORE)
        there = self.sites.routes[self.at()][1]["Location"]
        page = {"Content-Type": "text/html; charset=utf-8", "Content-Length": "6"}
        for at, answer, says in (
                (self.at(), QUOTA_PAGE, "forge.example.org gives no more downloads for now (429): it was asked too "
                                        "often, or the project's downloads there are used up for this month. Try "
                                        "again later"),
                (there, (403, {}, b""), "files.example.com does not let rbench download alder-win64.zip (403)"),
                (there, (404, {}, b""), "files.example.com does not have alder-win64.zip any more (404)"),
                (there, (503, {}, b""), "files.example.com answered 503 instead of sending alder-win64.zip; try again "
                                        "later"),
                (there, (200, page, b"<html>"), "a web page came instead of alder-win64.zip, so nothing was added; try "
                                                "again later"),
                (there, (200, {"Content-Length": "3"}, b"PK "), "alder-win64.zip has 3 bytes, and forge.example.org "
                                                                "says it has %d: it was not used" % len(ZIP)),
                (there, (200, {}, b"<html>".ljust(len(ZIP))), "what came as alder-win64.zip is not a zip file, so "
                                                              "nothing was added; try again later")):
            self.publish(files={"alder-win64.zip": ZIP}, store=STORE)
            self.sites.add(at, *answer)
            with self.subTest(says=says):
                self.assertEqual(self.refused(github.ApiError, self.download, SITE, STORE), says)
                self.assertEqual(len(self.sites.asked), 1 if at == self.at() else 2, "it is not asked again")
                self.assertEqual(os.listdir(self.folder), [])
        self.publish(files={"alder-win64.zip": ZIP})
        self.sites.add(self.at(), *QUOTA_PAGE)
        self.assertIn("gives no more downloads for now (429)", self.refused(github.ApiError, self.hosts))

    def test_a_launcher_is_no_zip_and_needs_not_be_one(self):
        self.publish(files={"alder-launcher.exe": b"MZ constructed"}, store=STORE)
        self.asset = self.release["assets"][0]
        got = self.download(SITE, STORE)
        with open(got["path"], "rb") as handle:
            self.assertEqual(handle.read(), b"MZ constructed")
        self.assertTrue(got["path"].endswith(".exe"))

    def test_a_length_that_is_no_number_is_not_known(self):
        self.publish(files={"alder-win64.zip": ZIP})
        self.sites.add(self.at(), 200, {"Content-Length": "\u00b2"}, ZIP)
        self.assertEqual(self.download(SITE)["bytes"], len(ZIP))

    def test_a_download_goes_on_after_a_break_unless_the_site_stops_it(self):
        self.publish(files={"alder-win64.zip": ZIP})
        whole = {"Content-Length": str(len(ZIP)), "ETag": '"a"'}
        answers = [(200, whole, ZIP[:5]), (503, {}, b""), (200, whole, ZIP), (200, whole, ZIP[:5]), QUOTA_PAGE]

        def open_(url, headers, timeout, method="GET"):
            self.sites.asked.append((method, url, dict(headers)))
            status, given, body = answers.pop(0)
            return fetch.Response(status, given, url, io.BytesIO(body))
        with mock.patch.object(self.sites, "open", open_), mock.patch.object(fetch, "RETRY_PAUSES_S", (0,) * 5):
            os.remove(self.download(SITE)["path"])              # a server that is only busy is asked again
            self.sites.asked.clear()
            self.assertIn("(429)", self.refused(github.ApiError, self.download, SITE))
        self.assertEqual((len(self.sites.asked), answers, os.listdir(self.folder)), (2, [], []))


if __name__ == "__main__":
    unittest.main()
