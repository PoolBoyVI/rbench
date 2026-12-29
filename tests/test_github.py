# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""github: pasted addresses, the asset picker on the five known Windows zips, typed errors with the reset time,
the ETag cache, the latest-tag redirect, git refs, and checksums. Answers come from constructed fixtures
(tests/fixtures/github) served on 127.0.0.1; nothing reaches GitHub."""
import hashlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(HERE, "fixtures", "github"))

import github_fixtures as fx  # noqa: E402
from rbench import fetch, github  # noqa: E402

SSH_USER = "git" + "@"          # kept apart so that no file holds something that reads like an e-mail address


def pkt(text):
    data = text.encode("utf-8")
    return b"%04x" % (len(data) + 4) + data


class ParseRepo(unittest.TestCase):
    def test_accepted_forms(self):
        forms = {
            "https://github.com/owner-a/alder": ("owner-a/alder", None, None),
            "https://github.com/owner-a/alder/": ("owner-a/alder", None, None),
            "http://www.github.com/owner-a/alder.git": ("owner-a/alder", None, None),
            "https://github.com/owner-a/alder/releases": ("owner-a/alder", None, None),
            "https://github.com/owner-a/alder/releases/latest": ("owner-a/alder", None, None),
            "https://github.com/owner-a/alder/releases/tag/v0.7.6": ("owner-a/alder", "v0.7.6", None),
            "https://github.com/owner-a/alder/releases/tag/v1.0%2Bbuild": ("owner-a/alder", "v1.0+build", None),
            "https://github.com/owner-a/alder/tree/feature/x?tab=readme#top": ("owner-a/alder", None, "feature/x"),
            "https://github.com/owner-a/alder/commit/0123abc": ("owner-a/alder", None, "0123abc"),
            "github.com/owner-a/alder": ("owner-a/alder", None, None),
            "  owner-a/alder  ": ("owner-a/alder", None, None),
            "owner-a/alder.git": ("owner-a/alder", None, None),
            SSH_USER + "github.com:owner-a/alder.git": ("owner-a/alder", None, None),
            "ssh://" + SSH_USER + "github.com/owner-a/alder.git": ("owner-a/alder", None, None),
            "https://github.com/Owner-9/my.repo_2": ("Owner-9/my.repo_2", None, None),
        }
        for text, expected in forms.items():
            with self.subTest(text=text):
                parsed = github.parse_url(text)
                self.assertEqual((parsed["repo"], parsed["tag"], parsed["ref"]), expected)
                self.assertEqual(github.parse_repo(text), expected[0])

    def test_refused_forms(self):
        for text in ("", "   ", "alder", "owner-a/alder/releases", "https://github.com/owner-a",
                     "https://github.com/-bad/alder", "https://github.com/owner-a/..", "ftp://github.com/a/b",
                     "https://github.com/owner a/alder", "a" * 40 + "/alder", "Owner_9/alder"):
            with self.subTest(text=text):
                with self.assertRaises(github.BadRepo):
                    github.parse_repo(text)

    def test_bad_repo_is_a_value_error_with_plain_words(self):
        with self.assertRaises(ValueError) as caught:
            github.parse_repo("https://192.0.2.7/o/r")
        self.assertIn("from GitHub or from a public site that runs Forgejo or Gitea", str(caught.exception))


class PickAsset(unittest.TestCase):
    KNOWN = {"alder": "alder-win64.zip", "birch": "birch-win64.zip", "spruce": "spruce-v2.9-windows-x64.zip",
             "alder-rdna": "alder-rdna-win64.zip", "juniper": "juniper-win64.zip"}

    def test_the_five_known_windows_zips(self):
        for label, expected in self.KNOWN.items():
            with self.subTest(label=label):
                newest = github.release_record(fx.releases(label)[0])
                chosen = github.pick_asset(newest)
                self.assertIsInstance(chosen, dict)
                self.assertEqual(chosen["name"], expected)
                self.assertIsNone(github.no_asset_reason(newest))
                self.assertEqual(github.pick_asset(fx.releases(label)[0])["name"], expected)   # raw answer too

    def test_installers_linux_builds_and_checksums_are_never_picked(self):
        for label in self.KNOWN:
            for release in fx.releases(label):
                chosen = github.pick_asset(release)
                self.assertIsInstance(chosen, dict, (label, release["tag_name"]))
                self.assertTrue(chosen["name"].endswith(".zip"))
                self.assertNotRegex(chosen["name"].lower(), r"setup|linux|sha256|sums")

    def test_installer_only_release_is_refused(self):
        release = fx.special("installer-only")
        self.assertIsNone(github.pick_asset(release))
        reason = github.no_asset_reason(release)
        self.assertIn("never runs installers", reason)
        self.assertIn("Example-Setup.exe", reason)

    def test_other_refusals(self):
        self.assertIn("no Windows .zip", github.no_asset_reason(fx.special("bare-exe")))
        self.assertIn("no files", github.no_asset_reason(fx.special("no-assets")))
        self.assertIsNone(github.pick_asset(fx.special("other-systems")))
        self.assertIsNone(github.pick_asset(fx.special("not-uploaded")))

    def test_ambiguous_zips_are_returned_for_the_user_to_choose(self):
        release = fx.special("ambiguous")
        chosen = github.pick_asset(release)
        self.assertIsInstance(chosen, list)
        self.assertEqual(sorted(asset["name"] for asset in chosen),
                         ["example-runner-windows-x64-amd.zip", "example-runner-windows-x64-nvidia.zip"])
        pattern = github.asset_pattern("example-runner-windows-x64-amd.zip", "v0.9.0")
        self.assertEqual(github.pick_asset(release, pattern=pattern)["name"], "example-runner-windows-x64-amd.zip")

    def test_asset_pattern_follows_the_tag(self):
        import re
        pattern = github.asset_pattern("spruce-v2.9-windows-x64.zip", "v2.9")
        self.assertTrue(re.fullmatch(pattern, "spruce-v3.0-windows-x64.zip"))
        self.assertFalse(re.fullmatch(pattern, "spruce-v3.0-windows-x64.zip.sha256"))
        self.assertEqual(github.asset_pattern("alder-win64.zip", "v0.7.6"), "alder\\-win64\\.zip")
        newer = fx.releases("spruce")[1]                 # an older tag form (date tag), same pattern
        self.assertEqual(github.pick_asset(newer, pattern=pattern)["name"], newer["assets"][0]["name"])
        # A tag and a name made for it give a pattern that would take minutes to compare: it is not used.
        pattern = github.asset_pattern("aaaaaaa-win64.zip", "a")
        started = time.process_time()
        github.pick_asset({"assets": [{"name": "b" * 110 + "-win64.zipp.zip"}]}, pattern=pattern)
        self.assertLess(time.process_time() - started, 2)

    def test_checksum_sources(self):
        alder = github.release_record(fx.releases("alder")[0])
        asset = github.pick_asset(alder)
        self.assertEqual(github.checksum_sources(alder, asset), ["github-digest", "SHA256SUMS.txt"])
        spruce = github.release_record(fx.releases("spruce")[0])
        asset = github.pick_asset(spruce)
        self.assertEqual(github.checksum_sources(spruce, asset), ["github-digest", "spruce-v2.9-windows-x64.zip.sha256"])
        asset = dict(asset, digest=None)
        self.assertEqual(github.checksum_sources(spruce, asset), ["spruce-v2.9-windows-x64.zip.sha256"])


class Checksums(unittest.TestCase):
    A = "ab" * 32
    B = "cd" * 32

    def test_formats(self):
        self.assertEqual(github.parse_checksums("%s  alder-win64.zip\n%s  other.zip\n" % (self.A, self.B),
                                                "alder-win64.zip"), self.A)
        self.assertEqual(github.parse_checksums("%s *dist/alder-win64.zip" % self.A.upper(), "alder-win64.zip"),
                         self.A)
        self.assertEqual(github.parse_checksums("SHA256 (alder-win64.zip) = %s" % self.A, "alder-win64.zip"), self.A)
        self.assertEqual(github.parse_checksums("﻿%s\r\n" % self.A.upper(), "x.zip", bare_ok=True), self.A)
        self.assertIsNone(github.parse_checksums("%s\r\n" % self.A, "x.zip"))
        self.assertIsNone(github.parse_checksums("%s  other.zip" % self.A, "alder-win64.zip"))
        self.assertIsNone(github.parse_checksums("", "alder-win64.zip", bare_ok=True))
        # A line made to be slow to read takes no longer than any other: rbench stands still meanwhile.
        started = time.process_time()
        self.assertIsNone(github.parse_checksums("%s x%sy" % (self.A, " " * 60000), "alder-win64.zip"))
        self.assertLess(time.process_time() - started, 2)
        with self.assertRaises(ValueError):
            github.parse_checksums("%s  a.zip\n%s  a.zip" % (self.A, self.B), "a.zip")


class Records(unittest.TestCase):
    def test_release_record(self):
        record = github.release_record(fx.releases("alder")[0])
        self.assertEqual(record["tag"], "v0.7.6")
        self.assertFalse(record["prerelease"])
        zip_asset = [asset for asset in record["assets"] if asset["name"] == "alder-win64.zip"][0]
        self.assertEqual(zip_asset["sha256"], fx.constructed_sha256("example-owner/alder v0.7.6 alder-win64.zip"))
        self.assertEqual(zip_asset["url"],
                         "https://github.com/example-owner/alder/releases/download/v0.7.6/alder-win64.zip")
        self.assertEqual(zip_asset["size"], 20368307)

    def test_repo_record(self):
        record = github.repo_record(fx.load("repo"))
        self.assertEqual(record["repo"], "example-owner/alder")
        self.assertEqual(record["license"], "GPL-3.0")
        self.assertEqual(record["default_branch"], "main")
        self.assertFalse(record["archived"])


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.server = fx.FixtureServer().start()
        self.addCleanup(self.server.stop)
        self.cache = tempfile.mkdtemp(prefix="rbench-github-cache-")
        self.addCleanup(shutil.rmtree, self.cache, True)
        self.client = self.server.client(cache_dir=self.cache)

    def add_answer(self, path, name):
        answer = fx.answer(name)
        self.server.add(path, answer["status"], answer["headers"], answer.get("body", b""))

    def api_paths(self):
        return [path for _m, path, _h in self.server.requests if path.startswith("/api/")]


class Api(ServerCase):
    def test_repo_info_and_releases(self):
        self.server.add("/api/repos/example-owner/alder", 200, {}, fx.load("repo"))
        info = self.client.repo_info("https://github.com/example-owner/alder")
        self.assertEqual(info["repo"], "example-owner/alder")
        listing = fx.releases("alder-rdna")
        self.server.add("/api/repos/example-owner/alder-rdna/releases?per_page=30", 200, {}, listing)
        stable = self.client.releases("example-owner/alder-rdna")
        self.assertEqual([release["tag"] for release in stable], ["v1.4.0"])
        everything = self.client.releases("example-owner/alder-rdna", include_pre=True)
        self.assertEqual([release["tag"] for release in everything], ["v1.4.1-pre.4", "v1.4.0"])

    def test_one_release_by_its_tag(self):
        path = "/api/repos/example-owner/alder/releases/tags/"
        self.server.add(path + "win%2Fv1.4.0", 200, {}, dict(fx.releases("alder-rdna")[0], tag_name="win/v1.4.0"))
        found = self.client.release("example-owner/alder", "win/v1.4.0")
        self.assertEqual((found["tag"], len(found["assets"]) > 0), ("win/v1.4.0", True))
        self.server.add(path + "v1.5.0", 200, {}, [])
        with self.assertRaises(github.ApiError):
            self.client.release("example-owner/alder", "v1.5.0")
        with self.assertRaises(github.NotFound):
            self.client.release("example-owner/alder", "v1.6.0")

    def test_drafts_are_dropped_and_the_newest_comes_first(self):
        listing = [fx.special("ambiguous"), fx.special("draft"), fx.special("checksums")]
        self.server.add("/api/repos/example-owner/example-runner/releases?per_page=30", 200, {}, listing)
        found = self.client.releases("example-owner/example-runner")
        self.assertEqual([release["tag"] for release in found], ["v2.0.0", "v1.0.0"])

    def test_fresh_answers_are_reused_and_etags_revalidate(self):
        self.server.add("/api/repos/example-owner/alder", 200, {"Cache-Control": "public, max-age=60"},
                        fx.load("repo"), etag='W/"constructed-etag-1"')
        self.client.repo_info("example-owner/alder")
        self.client.repo_info("example-owner/alder")
        self.assertEqual(len(self.api_paths()), 1)          # the second answer came from the cache
        self.server.add("/api/repos/example-owner/alder", 200, {"Cache-Control": "max-age=0"}, fx.load("repo"),
                        etag='W/"constructed-etag-1"')
        other = self.server.client(cache_dir=self.cache)
        cached = other._cache_read(other.api + "/repos/example-owner/alder")
        cached["fetched"] = time.time() - 3600
        other._cache_write(other.api + "/repos/example-owner/alder", cached)
        info = other.repo_info("example-owner/alder")
        self.assertEqual(info["repo"], "example-owner/alder")
        last = self.server.requests[-1]
        self.assertEqual(last[2].get("If-None-Match"), 'W/"constructed-etag-1"')
        self.assertEqual(len(self.api_paths()), 2)

    def test_no_cache_folder_works_too(self):
        self.server.add("/api/repos/example-owner/alder", 200, {}, fx.load("repo"))
        client = self.server.client(cache_dir=None)
        client.repo_info("example-owner/alder")
        client.repo_info("example-owner/alder")
        self.assertEqual(len(self.api_paths()), 2)

    def test_not_found(self):
        self.add_answer("/api/repos/example-owner/gone", "not-found")
        with self.assertRaises(github.NotFound) as caught:
            self.client.repo_info("example-owner/gone")
        self.assertIn("not found on GitHub, or it is private", str(caught.exception))
        self.assertEqual(caught.exception.status, 404)

    def test_dmca_block_names_reason_date_and_notice(self):
        self.add_answer("/api/repos/example-owner/blocked", "blocked-dmca")
        with self.assertRaises(github.Blocked) as caught:
            self.client.repo_info("example-owner/blocked")
        error = caught.exception
        self.assertEqual(error.reason, "dmca")
        self.assertEqual(error.created_at, "2026-01-15T00:04:48Z")
        self.assertIn("DMCA takedown notice since 2026-01-15 00:04 UTC", str(error))
        self.assertIn("https://github.com/github/dmca/blob/master/2026/01/2026-01-14-example.md", str(error))

    def test_a_block_with_a_time_of_another_zone_says_it_in_utc(self):
        said = str(github.Blocked("example-owner/blocked", "dmca", "2026-01-14T17:04:48-07:00"))
        self.assertTrue(said.endswith(" since 2026-01-15 00:04 UTC"), said)

    def test_rate_limit_says_until_when(self):
        for name in ("rate-limited", "rate-limited-429"):
            with self.subTest(name=name):
                self.add_answer("/api/repos/example-owner/%s" % name, name)
                with self.assertRaises(github.RateLimited) as caught:
                    self.client.repo_info("example-owner/%s" % name)
                error = caught.exception
                self.assertEqual(error.reset_epoch, 1767225600)
                self.assertEqual(error.reset_utc, "2026-01-01T00:00:00Z")
                self.assertIn("used up until 2026-01-01 00:00 UTC; try again then", str(error))
                self.assertIn("60 requests per hour", str(error))

    def test_secondary_rate_limit_uses_retry_after(self):
        self.add_answer("/api/repos/example-owner/busy", "secondary-limit")
        before = time.time()
        with self.assertRaises(github.RateLimited) as caught:
            self.client.repo_info("example-owner/busy")
        self.assertAlmostEqual(caught.exception.reset_epoch, before + 120, delta=10)

    def test_server_error_and_bad_json(self):
        self.add_answer("/api/repos/example-owner/broken", "server-error")
        with self.assertRaises(github.ApiError) as caught:
            self.client.repo_info("example-owner/broken")
        self.assertIn("try again later", str(caught.exception))
        self.server.add("/api/repos/example-owner/garbled", 200, {}, b"<html>")
        with self.assertRaises(github.ApiError):
            self.client.repo_info("example-owner/garbled")

    def test_unreachable(self):
        server = fx.FixtureServer()
        port = server.port
        server.httpd.server_close()
        client = github.Client(api="http://127.0.0.1:%d/api" % port, web="http://127.0.0.1:%d" % port,
                               cache_dir=None, timeout=5)
        with self.assertRaises(github.Unreachable):
            client.repo_info("example-owner/alder")

    def test_api_redirect_elsewhere_is_refused(self):
        self.server.add("/api/repos/example-owner/moved", 301,
                        {"Location": "http://localhost:%d/api/repositories/1" % self.server.port})
        with self.assertRaises(github.ApiError) as caught:
            self.client.repo_info("example-owner/moved")
        self.assertIn("pointed somewhere else", str(caught.exception))

    def test_module_functions_use_the_configured_client(self):
        self.server.add("/api/repos/example-owner/alder", 200, {}, fx.load("repo"))
        previous = github.configure(self.client)
        self.addCleanup(github.configure, previous)
        self.assertEqual(github.repo_info("example-owner/alder")["repo"], "example-owner/alder")
        allowed = github.site("example-owner/alder").download_hosts({}, {}, ["files.example.net"])
        self.assertEqual(set(allowed), {self.server.host} | set(github.RELEASE_HOSTS), "GitHub's hosts, whoever asks")


class LatestTagAndRefs(ServerCase):
    def test_latest_tag_from_the_redirect_without_an_api_request(self):
        self.server.add("/example-owner/spruce/releases/latest", 302,
                        {"Location": self.server.base + "/example-owner/spruce/releases/tag/v2.9"})
        self.assertEqual(self.client.latest_tag("example-owner/spruce"), "v2.9")
        self.assertEqual(self.api_paths(), [])

    def test_no_release_renamed_and_missing(self):
        self.server.add("/example-owner/empty/releases/latest", 302,
                        {"Location": self.server.base + "/example-owner/empty/releases"})
        self.assertIsNone(self.client.latest_tag("example-owner/empty"))
        self.server.add("/old-owner/alder/releases/latest", 301, {"Location": "/example-owner/alder/releases/latest"})
        self.server.add("/example-owner/alder/releases/latest", 302,
                        {"Location": "/example-owner/alder/releases/tag/v0.7.6"})
        self.assertEqual(self.client.latest_tag("old-owner/alder"), "v0.7.6")
        with self.assertRaises(github.NotFound):
            self.client.latest_tag("example-owner/missing")
        self.server.add("/example-owner/away/releases/latest", 302,
                        {"Location": "https://elsewhere.example.net/example-owner/away/releases/tag/v1"})
        with self.assertRaises(github.ApiError):
            self.client.latest_tag("example-owner/away")

    def test_ls_remote_reads_branches_and_peeled_tags(self):
        head, dev, tag_object, tag_commit, light = "1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40
        body = (pkt("# service=git-upload-pack\n") + b"0000"
                + pkt("%s HEAD\0multi_ack side-band-64k symref=HEAD:refs/heads/main agent=git/constructed\n" % head)
                + pkt("%s refs/heads/main\n" % head) + pkt("%s refs/heads/dev\n" % dev)
                + pkt("%s refs/pull/7/head\n" % dev)
                + pkt("%s refs/tags/v1.0\n" % tag_object) + pkt("%s refs/tags/v1.0^{}\n" % tag_commit)
                + pkt("%s refs/tags/v0.9\n" % light) + b"0000")
        self.server.add("/example-owner/alder.git/info/refs?service=git-upload-pack", 200,
                        {"Content-Type": "application/x-git-upload-pack-advertisement"}, body)
        refs = self.client.ls_remote("https://github.com/example-owner/alder")
        self.assertEqual(refs["repo"], "example-owner/alder")
        self.assertEqual(refs["head"], head)
        self.assertEqual(refs["default_branch"], "main")
        self.assertEqual(refs["branches"], {"main": head, "dev": dev})
        self.assertEqual(refs["tags"], {"v1.0": tag_commit, "v0.9": light})
        agent = self.server.requests[-1][2].get("User-Agent")
        self.assertTrue(agent.startswith("git/"), agent)
        self.assertEqual(self.api_paths(), [])

    def test_ls_remote_failures(self):
        self.server.add("/example-owner/private.git/info/refs?service=git-upload-pack", 401, {}, b"")
        with self.assertRaises(github.NotFound):
            self.client.ls_remote("example-owner/private")
        self.server.add("/example-owner/dumb.git/info/refs?service=git-upload-pack", 200,
                        {"Content-Type": "text/plain"}, b"1111 refs/heads/main\n")
        with self.assertRaises(github.ApiError):
            self.client.ls_remote("example-owner/dumb")
        with self.assertRaises(github.ApiError):
            github.parse_refs_advertisement(b"00zzbroken")
        self.assertEqual(github.parse_refs_advertisement(b"0000")["tags"], {})

    def test_an_answer_that_breaks_off_is_an_error_of_github_too(self):
        # Every caller waits for the errors of this module: one of fetch's went past them.
        self.server.add("/example-owner/alder.git/info/refs?service=git-upload-pack", 200,
                        {"Content-Type": "application/x-git-upload-pack-advertisement"}, b"0000")
        self.server.add("/example-owner/alder/releases/latest", 500, {}, b"sorry")
        self.server.add("/api/repos/example-owner/alder", 200, {}, fx.load("repo"))
        with mock.patch.object(fetch.Response, "read", side_effect=ConnectionResetError("reset by the other side")):
            for ask in (self.client.ls_remote, self.client.latest_tag, self.client.repo_info):
                with self.subTest(ask=ask.__name__), self.assertRaises(github.Unreachable) as caught:
                    ask("example-owner/alder")
                self.assertIn("GitHub's answer could not be read", str(caught.exception))
                self.assertIn("reset by the other side", str(caught.exception))


class ReleaseFlow(ServerCase):
    """The pieces E2's add_release uses, end to end on the local server: list, pick, expected hash, download."""

    def publish(self, files, sums=None, single=None, label="checksums"):
        release = fx.special(label)
        all_files = dict(files)
        if sums is not None:
            all_files["SHA256SUMS.txt"] = sums.encode("utf-8")
        if single is not None:
            all_files["example-runner-win64.zip.sha256"] = single.encode("utf-8")
        published = fx.serve_releases(self.server, "example-owner/example-runner", [release], all_files)
        return github.release_record(published[0])

    def test_release_download_checked_three_ways(self):
        payload = b"PK constructed runner zip" * 2000
        sha = hashlib.sha256(payload).hexdigest()
        release = self.publish({"example-runner-win64.zip": payload},
                               sums="%s  example-runner-win64.zip\n" % sha, single="%s\r\n" % sha.upper())
        found = self.client.releases("example-owner/example-runner")
        self.assertEqual(found[0]["tag"], "v2.0.0")
        asset = github.pick_asset(found[0])
        self.assertEqual(asset["name"], "example-runner-win64.zip")
        expected = self.client.expected_sha256(found[0], asset)
        self.assertEqual(expected["sha256"], sha)
        self.assertEqual(expected["checked_by"], ["github-digest", "SHA256SUMS.txt", "example-runner-win64.zip.sha256"])
        self.assertEqual(expected["problems"], [])
        folder = tempfile.mkdtemp(prefix="rbench-github-dl-")
        self.addCleanup(shutil.rmtree, folder, True)
        info = fetch.download(asset["url"], folder, expected_size=asset["size"], expected_sha256=expected["sha256"],
                              allowed_hosts=self.client.release_hosts())
        self.assertEqual(info["sha256"], sha)
        self.assertEqual([hop["status"] for hop in info["chain"]], [302, 200])
        self.assertEqual(release["tag"], "v2.0.0")

    def test_disagreeing_checksums_refuse_the_asset(self):
        payload = b"constructed zip"
        self.publish({"example-runner-win64.zip": payload}, sums="%s  example-runner-win64.zip\n" % ("0" * 64))
        found = self.client.releases("example-owner/example-runner")
        asset = github.pick_asset(found[0])
        with self.assertRaises(github.ChecksumConflict) as caught:
            self.client.expected_sha256(found[0], asset)
        self.assertIn("not used", str(caught.exception))

    def test_checksum_file_without_the_asset_or_unreadable(self):
        payload = b"constructed zip"
        self.publish({"example-runner-win64.zip": payload}, sums="%s  something-else.zip\n" % ("0" * 64))
        found = self.client.releases("example-owner/example-runner")
        asset = github.pick_asset(found[0])
        expected = self.client.expected_sha256(found[0], asset)
        self.assertEqual(expected["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(expected["checked_by"], ["github-digest"])
        self.assertEqual(len(expected["problems"]), 2)       # SHA256SUMS.txt lacks it; the .sha256 file is absent
        self.assertIn("does not list", expected["problems"][0])


class TheWholeRunner(unittest.TestCase):
    def test_parts_and_sources_in_another_language_are_not_offered_beside_the_whole(self):
        # Live: a release offered "<name>-NVIDIA.zip" beside "-NVIDIA-fuentes.zip" (Spanish for sources), "-Engine.zip"
        # and "-Runtime.zip"; the user could not tell which to take, and Update failed on the choice.
        from rbench import github
        names = ["Some-Runner-v1.2.0-NVIDIA.zip", "Some-Runner-v1.2.0-NVIDIA-fuentes.zip",
                 "Some-Runner-v1.2.0-Engine.zip", "Some-Runner-v1.2.0-Runtime.zip"]
        release = {"assets": [{"name": name, "state": "uploaded"} for name in names]}
        picked = github.pick_asset(release, None, "Some-Runner")
        self.assertIsInstance(picked, dict)
        self.assertEqual(picked["name"], "Some-Runner-v1.2.0-NVIDIA.zip")
        # Live: an archive to unpack over the version before was offered as an equal choice.
        dropin = {"assets": [{"name": "Some-Runner-0.8.1-dropin-from-0.8.0.zip", "state": "uploaded"},
                             {"name": "Some-Runner-0.8.1.zip", "state": "uploaded"}]}
        self.assertEqual(github.pick_asset(dropin, None, "Some-Runner")["name"], "Some-Runner-0.8.1.zip")
        # Two whole builds are still a choice for the user, without the parts.
        release["assets"].append({"name": "Some-Runner-v1.2.0-AMD.zip", "state": "uploaded"})
        picked = github.pick_asset(release, None, "Some-Runner")
        self.assertEqual(sorted(item["name"] for item in picked),
                         ["Some-Runner-v1.2.0-AMD.zip", "Some-Runner-v1.2.0-NVIDIA.zip"])
        # A release of parts only still offers them: nothing looks whole.
        parts = {"assets": [{"name": "Some-Runner-Engine.zip", "state": "uploaded"},
                            {"name": "Some-Runner-Runtime.zip", "state": "uploaded"}]}
        self.assertEqual(len(github.pick_asset(parts, None, "Some-Runner")), 2)


class NotABuild(unittest.TestCase):
    def test_a_licences_archive_is_not_offered_as_a_build(self):
        # Live: a release with "<name>-v1.1.0.zip" and "<name>-v1.1.0-licenses.zip" offered both as builds to pick.
        from rbench import github
        release = {"assets": [{"name": "Some-Runner-v1.1.0.zip", "state": "uploaded"},
                              {"name": "Some-Runner-v1.1.0-licenses.zip", "state": "uploaded"},
                              {"name": "Some-Runner-v1.1.0-docs.zip", "state": "uploaded"}]}
        picked = github.pick_asset(release, None, "Some-Runner")
        self.assertIsInstance(picked, dict)
        self.assertEqual(picked["name"], "Some-Runner-v1.1.0.zip")


if __name__ == "__main__":
    unittest.main()
