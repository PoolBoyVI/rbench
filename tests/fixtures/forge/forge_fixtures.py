# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 The rbench contributors
"""Test support for sites that run Forgejo or Gitea: made-up hosts, answered from a table.

Sites is a fetch transport (tests/fixtures/github's ReplayTransport): the program asks https://forge.example.org and
gets a constructed answer in the shape such a site gives, so that its rules about hosts run on real host names and
nothing reaches a network. SITE and HUB run Forgejo; STORE keeps files for HUB, which sends a download on to it.

    sites = Sites().use(test)                            # until the test ends
    sites.publish(SITE, "example-owner/alder", [release("v1.0.0", {"alder-win64.zip": data})])
    sites.publish(HUB, ..., store=STORE)
    sites.lists(SITE, "limit=50&page=1&sort=updated&order=desc", [project("o/alder")], total=1551, more=True)
    sites.hosts()                                        # the hosts that were asked, in order

Standard library only.
"""
import base64
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "github"))

from github_fixtures import ReplayTransport  # noqa: E402
from rbench import fetch, github  # noqa: E402

SITE, HUB, STORE = "forge.example.org", "hub.example.net", "files.example.com"
VERSION = "17.0.5+gitea-1.22.0"
JSON = {"Content-Type": "application/json;charset=utf-8", "Cache-Control": "max-age=0, private, must-revalidate"}
MISSING = b'{"message":"The target couldn\'t be found.","url":"https://forge.example.org/api/swagger","errors":[]}'
# What a site answers when a project has used up its downloads of the month: a web page.
QUOTA_PAGE = (429, {"Content-Type": "text/html"}, b"<!DOCTYPE html><title>Download quota reached</title>")


def release(tag, files=None, prerelease=False, published="2026-03-01T10:00:00Z", body="", number=100):
    """One release: files is {name: bytes}, published at its own address by Sites.publish."""
    return {"tag": tag, "files": dict(files or {}), "prerelease": prerelease, "published": published, "body": body,
            "number": number}


def project(name, **more):
    """One project of a site's list."""
    return dict({"id": 7, "full_name": name, "name": name.split("/")[1], "owner": {"login": name.split("/")[0]},
                 "description": "A constructed project.", "stars_count": 3, "release_counter": 2, "has_releases": True,
                 "updated_at": "2026-03-01T10:00:00Z", "fork": False, "mirror": False, "archived": False,
                 "private": False, "topics": [], "avatar_url": "https://forge.example.org/avatars/7"}, **more)


class Sites(ReplayTransport):
    def use(self, test):
        """Take the network's place until the test ends."""
        previous = fetch.set_transport(self)
        test.addCleanup(fetch.set_transport, previous)
        test.addCleanup(github.configure, github.configure(None))       # what is remembered of a site
        return self

    def json(self, url, data, status=200):
        self.add(url, status, JSON, json.dumps(data).encode("utf-8"))

    def hosts(self):
        """The hosts that were asked, each time one was."""
        return [re.match(r"https://([^/]+)/", url).group(1) for _method, url, _headers in self.asked]

    def paths(self):
        return [re.sub(r"^https://", "", url) for _method, url, _headers in self.asked]

    def answer(self, host, repo, item):
        web = "https://%s/%s" % (host, repo)
        return {"id": item["number"], "tag_name": item["tag"], "target_commitish": "main", "name": item["tag"],
                "body": item["body"], "html_url": "%s/releases/tag/%s" % (web, item["tag"]), "draft": False,
                "prerelease": item["prerelease"], "created_at": item["published"], "published_at": item["published"],
                "assets": [{"id": item["number"] + index, "name": name, "size": len(data), "download_count": 3,
                            "created_at": item["published"], "type": "attachment",
                            "browser_download_url": "%s/releases/download/%s/%s" % (web, item["tag"], name)}
                           for index, (name, data) in enumerate(item["files"].items(), 1)]}

    def publish(self, host, repo, releases, store=None, latest=None, version=VERSION):
        """A site with one repository and its releases, the newest first. latest: the tag it calls the latest (the
        first stable one by default). store: the host its files lie on, to which it sends every download."""
        api = "https://%s/api/v1" % host
        at = "%s/repos/%s" % (api, repo)
        self.json(api + "/version", {"version": version})
        self.json(at, {"id": 7, "owner": {"login": repo.split("/")[0]}, "name": repo.split("/")[1],
                       "full_name": repo, "description": "A constructed project.", "private": False, "fork": False,
                       "html_url": "https://%s/%s" % (host, repo), "default_branch": "main", "archived": False})
        answers = [self.answer(host, repo, item) for item in releases]
        self.json("%s/releases?limit=%d" % (at, github.PER_PAGE), answers)
        latest = latest or next((item["tag"] for item in releases if not item["prerelease"]), None)
        for item, answer in zip(releases, answers):
            self.json("%s/releases/tags/%s" % (at, item["tag"]), answer)
            if item["tag"] == latest:
                self.json("%s/releases/latest" % at, answer)
            for asset in answer["assets"]:
                self.serve(asset["browser_download_url"], item["files"][asset["name"]], store)
        if latest is None:
            self.add("%s/releases/latest" % at, 404, JSON, MISSING)
        return answers

    def serve(self, url, data, store=None):
        """A file at its address, or behind it on the host `store`."""
        if store:
            there = "https://%s/git/%s?signature=constructed" % (store, url.split("://", 1)[1].split("/", 1)[1])
            self.add(url, 302, {"Location": there, "Content-Length": "0"})
            url = there
        self.add(url, 200, {"Content-Type": "application/octet-stream", "Content-Length": str(len(data)),
                            "ETag": '"constructed"'}, data)

    def lists(self, host, asked, projects, total=None, more=False):
        """One page of the list of a site's projects, for exactly these words of the request."""
        at = "https://%s/api/v1" % host
        self.json(at + "/version", {"version": VERSION})
        headers = dict(JSON, **{"X-Total-Count": str(len(projects) if total is None else total)})
        if more:
            headers["Link"] = '<%s/repos/search?page=2>; rel="next",<%s/repos/search?page=9>; rel="last"' % (at, at)
        self.add("%s/repos/search?%s" % (at, asked), 200, headers,
                 json.dumps({"ok": True, "data": projects}).encode("utf-8"))

    def refs(self, host, repo, body):
        self.add("https://%s/%s.git/info/refs?service=git-upload-pack" % (host, repo), 200,
                 {"Content-Type": "application/x-git-upload-pack-advertisement"}, body)

    def tree(self, host, repo, commit, files, page=1000):
        """The files of a commit ({path: text}), as the API gives them: the tree in pages, each file by itself."""
        at = "https://%s/api/v1/repos/%s" % (host, repo)
        entries = [{"path": path, "type": "blob", "mode": "100644", "size": len(text)}
                   for path, text in sorted(files.items())]
        for number in range(1, len(entries) // page + 2):
            part = entries[(number - 1) * page:number * page]
            self.json("%s/git/trees/%s?recursive=true&per_page=1000&page=%d" % (at, commit, number), {
                "sha": commit, "tree": part, "truncated": number * page < len(entries), "page": number,
                "total_count": len(entries)})
        for path, text in files.items():
            self.json("%s/contents/%s?ref=%s" % (at, path, commit), {
                "name": path.split("/")[-1], "path": path, "type": "file", "encoding": "base64", "size": len(text),
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii")})
